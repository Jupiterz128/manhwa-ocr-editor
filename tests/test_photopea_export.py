"""Unit tests and live Photopea PSD verification tests for exact font size & DPI fidelity."""
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw
from psd_tools import PSDImage
from psd_tools.api.layers import PixelLayer
from psd_tools.constants import Resource
from psd_tools.psd.image_resources import ImageResource, ResoulutionInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import manhwa_ocr as core
import photopea_export as ppa
import photoshop_export as pe
import psd_import
from text_layout import CHARACTER_STYLE, FONT_NAME, FONT_POSTSCRIPT, validate_layer


def _make_dpi_source_psd(dest: Path, dpi: int, width: int = 900, height: int = 700) -> Image.Image:
    im = Image.new('RGB', (width, height), (235, 240, 245))
    draw = ImageDraw.Draw(im)
    draw.ellipse((40, 40, 460, 260), fill=(255, 255, 255), outline=(20, 20, 20), width=4)
    draw.ellipse((440, 320, 860, 650), fill=(255, 255, 255), outline=(20, 20, 20), width=4)

    psd = PSDImage.new('RGB', (width, height), color=(255, 255, 255))
    bg = PixelLayer.frompil(im, psd, name='Background')
    bg.visible = False
    psd.append(bg)
    inpaint = PixelLayer.frompil(im, psd, name='inpaint')
    inpaint.visible = True
    psd.append(inpaint)

    fixed_dpi = int(round(float(dpi) * 65536))
    ri = ResoulutionInfo(
        horizontal=fixed_dpi,
        horizontal_unit=1,
        width_unit=2,
        vertical=fixed_dpi,
        vertical_unit=1,
        height_unit=2,
    )
    psd.image_resources[Resource.RESOLUTION_INFO] = ImageResource(key=Resource.RESOLUTION_INFO, data=ri)
    psd.save(str(dest))
    return im


def _make_bubble_with_text_layer(
    *,
    bid: str,
    text: str,
    font_size: float,
    small_box: list[float],
    alignment: str = 'center',
) -> core.Bubble:
    bx = [int(round(v)) for v in small_box]
    b = core.Bubble(
        id=bid,
        box=bx,
        text=text,
        translation=text,
        score=1.0,
        engine='PSD',
        font_choice=FONT_NAME,
        custom_size=round(font_size),
    )
    layer = {
        'text': text,
        'translation': text.strip(),
        'box': [float(v) for v in small_box],
        'editor_box': [float(v) for v in small_box],
        'text_size': [float(small_box[2] - small_box[0]), float(small_box[3] - small_box[1])],
        'bubble_box': list(bx),
        'bubble_quad': [],
        'font': FONT_POSTSCRIPT,
        'font_choice': FONT_NAME,
        'font_size': float(font_size),
        'custom_size': round(font_size),
        'custom_width': 0,
        'text_offset': [],
        'rotation': 0.0,
        'custom_rotation': None,
        'color': [0, 0, 0],
        'alignment': alignment,
        'auto_leading': True,
        'manual_position': True,
        'manual_size': True,
        'psd_imported': True,
        **CHARACTER_STYLE,
    }
    validate_layer(layer)
    b.text_layer = layer
    return b


def _read_effective_font_size_px(type_layer) -> float:
    ss = type_layer.engine_dict['StyleRun']['RunArray'][0]['StyleSheet']['StyleSheetData']
    raw_fs = float(ss.get('FontSize', 0.0) or 0.0)
    tr = tuple(float(v) for v in (getattr(type_layer, 'transform', None) or (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)))
    scale_y = math.hypot(tr[2], tr[3]) if len(tr) >= 4 else 1.0
    if not math.isfinite(scale_y) or scale_y <= 1e-4:
        scale_y = 1.0
    return raw_fs * scale_y


class PhotopeaScriptUnitTests(unittest.TestCase):
    def test_pass1_and_pass2_scripts_preserve_exact_font_size_and_center(self):
        payload = {
            'font': FONT_POSTSCRIPT,
            'source_psd': True,
            'inpaint_layer_name': 'inpaint',
            'has_inpaint_replace': False,
            'patches': [],
            'texts': [
                {
                    'id': 'big89',
                    'name': 'TEXT 001 - big89',
                    'text': 'คำขยายใหญ่!',
                    'font': FONT_POSTSCRIPT,
                    'font_size': 89.0,
                    'box': [150.0, 120.0, 270.0, 180.0],
                    'center': [210.0, 150.0],
                    'color': [0, 0, 0],
                    'alignment': 'center',
                    'rotation': 0.0,
                },
                {
                    'id': 'lines46',
                    'name': 'TEXT 002 - lines46',
                    'text': 'บรรทัดหนึ่ง\nบรรทัดสอง\nบรรทัดสาม',
                    'font': FONT_POSTSCRIPT,
                    'font_size': 46.0,
                    'box': [540.0, 420.0, 680.0, 480.0],
                    'center': [610.0, 450.0],
                    'color': [0, 0, 0],
                    'alignment': 'center',
                    'rotation': 0.0,
                },
            ],
        }
        pass1 = ppa._photopea_build_pass1_script(payload)
        pass2 = ppa._photopea_build_pass2_script(payload)

        self.assertIn('mainDoc.resolution', pass1)
        self.assertIn("new UnitValue(sizePx, 'px')", pass1)
        self.assertIn('doc.resolution', pass2)
        self.assertIn('size * (72.0 / docRes)', pass2)
        self.assertIn('targetCx - (b[0] + b[2]) / 2', pass2)
        self.assertIn('targetCy - (b[1] + b[3]) / 2', pass2)
        # Ensure all auto-shrink heuristics are gone
        for forbidden in ('fitW', 'fitH', 'bestBounds', 'var low = 8'):
            self.assertNotIn(forbidden, pass2)

    def test_prepare_job_never_shrinks_89px_or_3line_46px_when_larger_than_old_box(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_psd = root / 'sample_300dpi.psd'
            im = _make_dpi_source_psd(src_psd, dpi=300)
            img_path = root / 'orig.png'
            im.save(img_path)

            b_89 = _make_bubble_with_text_layer(
                bid='big89',
                text='คำขยาย 89px!',
                font_size=89.0,
                small_box=[160.0, 110.0, 280.0, 170.0],  # intentionally small 120x60 box
            )
            b_46 = _make_bubble_with_text_layer(
                bid='lines46',
                text='บรรทัดที่หนึ่ง\nบรรทัดที่สอง\nบรรทัดที่สาม',
                font_size=46.0,
                small_box=[550.0, 430.0, 680.0, 485.0],  # intentionally small 130x55 box
            )
            page = core.Page(
                path=str(img_path),
                bubbles=[b_89, b_46],
                processed=True,
                clean_path=str(img_path),
                source_psd_path=str(src_psd),
                inpaint_layer_name='inpaint',
            )
            job = pe.prepare_job(root / 'stage', im, page, include_text=True)
            self.assertEqual(len(job['texts']), 2)
            t89 = next(t for t in job['texts'] if t['id'] == 'big89')
            t46 = next(t for t in job['texts'] if t['id'] == 'lines46')
            self.assertEqual(t89['font_size'], 89.0)
            self.assertEqual(t89['center'], [220.0, 140.0])
            self.assertEqual(t46['font_size'], 46.0)
            self.assertEqual(t46['text'], 'บรรทัดที่หนึ่ง\nบรรทัดที่สอง\nบรรทัดที่สาม')
            self.assertEqual(t46['center'], [615.0, 457.5])


@unittest.skipUnless(
    os.name == 'nt' and os.environ.get('TEST_PHOTOPEA_LIVE') == '1',
    'Live Photopea verification test (set TEST_PHOTOPEA_LIVE=1 to run against Photopea)',
)
class PhotopeaLiveDpiFontSizeTests(unittest.TestCase):
    def test_live_photopea_export_72_96_300_dpi_exact_89px_and_3line_46px(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bbox_heights_89 = {}
            bbox_heights_46 = {}

            with ppa.PhotopeaSession(timeout_ms=120000) as session:
                for dpi in (72, 96, 300):
                    with self.subTest(dpi=dpi):
                        src_psd = root / f'source_{dpi}dpi.psd'
                        out_psd = root / f'exported_{dpi}dpi.psd'
                        im = _make_dpi_source_psd(src_psd, dpi=dpi)
                        img_path = root / f'orig_{dpi}.png'
                        im.save(img_path)

                        # Intentionally give small boxes smaller than actual rendered 89px & 3-line 46px text
                        b_89 = _make_bubble_with_text_layer(
                            bid='big89',
                            text='คำขยาย 89px!',
                            font_size=89.0,
                            small_box=[190.0, 120.0, 310.0, 180.0],  # center = (250, 150)
                        )
                        b_46 = _make_bubble_with_text_layer(
                            bid='lines46',
                            text='บรรทัดที่หนึ่ง\nบรรทัดที่สอง\nบรรทัดที่สาม',
                            font_size=46.0,
                            small_box=[560.0, 450.0, 700.0, 510.0],  # center = (630, 480)
                        )
                        page = core.Page(
                            path=str(img_path),
                            bubbles=[b_89, b_46],
                            processed=True,
                            clean_path=str(img_path),
                            source_psd_path=str(src_psd),
                            inpaint_layer_name='inpaint',
                        )

                        report = pe.export_psd(
                            im,
                            page,
                            out_psd,
                            include_text=True,
                            backend='photopea',
                            session=session,
                        )
                        self.assertTrue(out_psd.is_file())
                        self.assertAlmostEqual(float(report.get('resolution', 0)), float(dpi), delta=0.5)

                        # Inspect binary PSD with psd-tools
                        psd = PSDImage.open(str(out_psd))
                        self.assertAlmostEqual(psd_import._extract_psd_dpi(psd), float(dpi), delta=0.5)
                        type_layers = [l for l in psd.descendants() if l.kind == 'type' and l.is_visible()]
                        self.assertEqual(len(type_layers), 2)

                        lyr_89 = next(l for l in type_layers if 'big89' in l.name)
                        lyr_46 = next(l for l in type_layers if 'lines46' in l.name)

                        actual_px_89 = _read_effective_font_size_px(lyr_89)
                        actual_px_46 = _read_effective_font_size_px(lyr_46)

                        # Must match 89px and 46px within ±1px (NEVER shrunk to ~60pt or ~27pt!)
                        self.assertAlmostEqual(actual_px_89, 89.0, delta=1.0, msg=f'DPI={dpi} 89px shrunk to {actual_px_89}')
                        self.assertAlmostEqual(actual_px_46, 46.0, delta=1.0, msg=f'DPI={dpi} 46px shrunk to {actual_px_46}')

                        # All 3 lines must survive intact
                        txt_46 = lyr_46.text.replace('\r\n', '\n').replace('\r', '\n').strip()
                        self.assertEqual(txt_46.count('\n'), 2, msg=f'Expected 3 lines, got: {txt_46!r}')

                        # Center placement must match Studio UI target centers (250, 150) & (630, 480)
                        b89 = lyr_89.bbox
                        b46 = lyr_46.bbox
                        self.assertGreater(b89[2] - b89[0], 100)
                        self.assertGreater(b89[3] - b89[1], 30)
                        self.assertGreater(b46[3] - b46[1], 80)
                        self.assertAlmostEqual((b89[0] + b89[2]) * 0.5, 250.0, delta=3.0)
                        self.assertAlmostEqual((b89[1] + b89[3]) * 0.5, 150.0, delta=3.0)
                        self.assertAlmostEqual((b46[0] + b46[2]) * 0.5, 630.0, delta=3.0)
                        self.assertAlmostEqual((b46[1] + b46[3]) * 0.5, 480.0, delta=3.0)

                        bbox_heights_89[dpi] = b89[3] - b89[1]
                        bbox_heights_46[dpi] = b46[3] - b46[1]

                        # Re-import exported PSD with psd_import -> 1:1 round-trip size!
                        reimported = psd_import.import_psd_file(out_psd, root / f'reimp_{dpi}')
                        self.assertEqual(len(reimported.bubbles), 2)
                        rb_89 = next(b for b in reimported.bubbles if '89px' in b.translation)
                        rb_46 = next(b for b in reimported.bubbles if 'บรรทัดที่สาม' in b.translation)
                        self.assertAlmostEqual(rb_89.text_layer['font_size'], 89.0, delta=1.0)
                        self.assertAlmostEqual(rb_46.text_layer['font_size'], 46.0, delta=1.0)
                        self.assertAlmostEqual(rb_89.text_layer['psd_dpi'], float(dpi), delta=0.5)

            # Rendered pixel heights must be identical across 72, 96, and 300 DPI (within ±2px)!
            self.assertLessEqual(max(bbox_heights_89.values()) - min(bbox_heights_89.values()), 2)
            self.assertLessEqual(max(bbox_heights_46.values()) - min(bbox_heights_46.values()), 2)


if __name__ == '__main__':
    unittest.main()
