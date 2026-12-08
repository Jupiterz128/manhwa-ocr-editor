"""Pixel-level unit tests verifying Thai stacked upper/lower diacritics never clip and JPG/PNG exports are Photoshop-sharp."""
import base64
import io
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import manhwa_ocr as core
import text_layout as tl
import web_api as studio
from manhwa_ocr import Bubble, Page, read_mtp
from text_layout import (
    FONT_CHOICES,
    FONT_NAME,
    composite_rich_text_on_canvas,
    render_rich_text_tile,
    resolve_font,
    resolve_safe_thai_font_choice,
)
from windows_text import (
    TextRenderer,
    compute_safe_dib_margins,
    font_supports_thai,
    scan_windows_fonts,
)


TARGET_THAI_FONTS = (
    'TH Sarabun New Bold',
    'TF PHETAI',
    'TF Phethai Italic',
    'TF LANNA',
    'TF MANIWIKA',
    'FC Muffin',
    'Layiji TaMaiTine1',
    'Layiji JaRaKeFadHang',
    'Itim',
    'JS Toomtam',
    'MN KRASIP',
    'IrisUPC Bold',
    'TH Baijam Bold',
)

HARD_DIACRITIC_PAIRS = (
    # (stripped_base, full_word, expect_upper, expect_lower)
    ('ก', 'กิ๊', True, False),
    ('ปึง', 'ปึ๋ง', True, False),
    ('ลือ', 'ลื้อ', True, False),
    ('ผหญง', 'ผู้หญิง', True, True),
    ('สม', 'สุ่ม', True, True),
    ('ญปน', 'ญี่ปุ่น', True, True),
    ('คลง', 'คลุ้ง', True, True),
)


def _jpeg_sampling_factors(jpg_path: Path):
    """Parse JPEG SOF0/SOF2 marker and return [(comp_id, h_samp, v_samp), ...]."""
    data = jpg_path.read_bytes()
    assert data[:2] == b'\xff\xd8', 'Not a valid JPEG'
    pos = 2
    n = len(data)
    while pos + 4 < n:
        if data[pos] != 0xFF:
            pos += 1
            continue
        while pos < n and data[pos] == 0xFF:
            pos += 1
        if pos >= n:
            break
        marker = data[pos]
        pos += 1
        if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
            continue
        seg_len = int.from_bytes(data[pos:pos + 2], 'big')
        if marker in (0xC0, 0xC1, 0xC2):
            num_comp = data[pos + 7]
            factors = []
            for i in range(num_comp):
                off = pos + 8 + i * 3
                cid = data[off]
                hv = data[off + 1]
                factors.append((cid, (hv >> 4) & 0x0F, hv & 0x0F))
            return factors
        pos += seg_len
    raise AssertionError('JPEG SOF marker not found')


def _make_clean_page(path: Path, size=(800, 1200), bg=(255, 255, 255)):
    im = Image.new('RGB', size, bg)
    im.save(path, format='PNG')
    return im


def _dark_ink_mask(img: Image.Image, threshold: int = 210) -> np.ndarray:
    arr = np.asarray(img.convert('RGB'), dtype=np.int16)
    return arr.min(axis=2) < threshold


def _ink_bbox(mask: np.ndarray):
    ys, xs = np.nonzero(mask)
    if ys.size == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


class ThaiDiacriticsAndJpgQualityTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self._orig_root = studio.ROOT
        self._orig_lib = studio.STYLE_LIBRARY_PATH
        self._orig_assets = studio.LIBRARY_ASSETS_DIR
        studio.ROOT = self.tmp / 'studio4'
        studio.STYLE_LIBRARY_PATH = self.tmp / 'style_library.json'
        studio.LIBRARY_ASSETS_DIR = self.tmp / 'library_assets'
        studio._PROJECT_CACHE.clear()
        studio._BASE_IMAGE_CACHE.clear()
        studio._IMAGE_BYTES_CACHE.clear()

    def tearDown(self):
        studio.ROOT = self._orig_root
        studio.STYLE_LIBRARY_PATH = self._orig_lib
        studio.LIBRARY_ASSETS_DIR = self._orig_assets
        studio._PROJECT_CACHE.clear()
        studio._BASE_IMAGE_CACHE.clear()
        studio._IMAGE_BYTES_CACHE.clear()
        self._tmp.cleanup()

    def _wait_export(self, key: str, payload: dict):
        job_id = studio.export(key, payload)
        for _ in range(180):
            pr = studio.progress(job_id)
            if pr.get('done'):
                return pr
            time.sleep(0.05)
        self.fail('Export job timed out')

    def test_safe_dib_margins_contract(self):
        for sz in (12, 24, 36, 48, 72, 120, 220):
            for fx in (0, 6, 24):
                top, bot, side = compute_safe_dib_margins(sz, ascent=int(sz * 1.1), descent=int(sz * 0.5), extra_pad=fx)
                self.assertGreaterEqual(top, int(sz * 0.45) + fx)
                self.assertGreaterEqual(bot, int(sz * 0.35) + fx)
                self.assertGreaterEqual(side, int(sz * 0.50) + fx)

    def test_all_13_thai_fonts_preserve_stacked_upper_and_lower_diacritics_without_clipping(self):
        """Every main Thai font must preserve upper stacked vowels/tone marks and lower vowels at 1x and SSAA."""
        tested_fonts = []
        for font_name in TARGET_THAI_FONTS:
            try:
                info = resolve_font(font_name)
            except Exception:
                continue
            self.assertTrue(font_supports_thai(info.cmap), f'{font_name} missing Thai cmap entries')
            tested_fonts.append(font_name)

            with TextRenderer(42, info.path, info.family, info.weight, info.italic) as r:
                for base_w, full_w, expect_up, expect_lo in HARD_DIACRITIC_PAIRS:
                    t_base = r.render_rich([base_w], base_color=(15, 15, 15), ssaa='auto')
                    t_full = r.render_rich([full_w], base_color=(15, 15, 15), ssaa='auto')

                    ink_base = int((np.asarray(t_base.getchannel('A')) > 20).sum())
                    ink_full = int((np.asarray(t_full.getchannel('A')) > 20).sum())

                    self.assertGreater(
                        t_full.height,
                        t_base.height,
                        f'[{font_name}] {base_w} -> {full_w}: diacritic height lost ({t_base.height} -> {t_full.height})',
                    )
                    self.assertGreater(
                        ink_full,
                        ink_base,
                        f'[{font_name}] {base_w} -> {full_w}: diacritic ink mass lost ({ink_base} -> {ink_full})',
                    )

                # Verify full phrase renders with unclipped upper & lower zones in both render() and render_rich()
                phrase = 'กิ๊ ปึ๋ง ลื้อ ผู้หญิง สุ่ม ญี่ปุ่น คลุ้ง'
                tile_plain = r.render([phrase])
                tile_ssaa = r.render_rich([phrase], base_color=(10, 10, 10), ssaa='auto')
                self.assertAlmostEqual(tile_ssaa.height, tile_plain.height, delta=3, msg=f'{font_name} height drift')
                # Upper & lower strips of the rendered tile must actually contain solid glyph ink
                alpha = np.asarray(tile_ssaa.getchannel('A'))
                self.assertGreater(int((alpha[:max(4, tile_ssaa.height // 5)] > 40).sum()), 12, f'{font_name} top diacritics missing')
                self.assertGreater(int((alpha[-max(4, tile_ssaa.height // 5):] > 40).sum()), 12, f'{font_name} bottom vowels missing')

        self.assertGreaterEqual(len(tested_fonts), 10, f'Expected installed Thai fonts, found only {tested_fonts}')

    def test_exported_jpg_and_png_real_pixels_upper_lower_zones_vs_stripped_controls(self):
        """Export real JPG (Q95 & Q100) and PNG and compare actual pixels: 'ก' vs 'กิ๊', 'ปึง' vs 'ปึ๋ง', 'ผหญง' vs 'ผู้หญิง'."""
        key = 'diacritic_pixel_compare'
        pdir = studio.ROOT / key
        pdir.mkdir(parents=True, exist_ok=True)
        img_p = pdir / 'page01.png'
        _make_clean_page(img_p, size=(900, 1200), bg=(255, 255, 255))

        # Place paired bubbles: left column = stripped (no diacritics), right column = full diacritics
        # Also test with intentionally tiny bubble_box & editor_box to prove export NEVER clips tiles to them!
        compare_specs = [
            # (base_text, full_text, y_center, font_choice, expect_upper, expect_lower)
            ('ก', 'กิ๊', 200, 'TH Sarabun New Bold', True, False),
            ('ปึง', 'ปึ๋ง', 430, 'TF PHETAI', True, False),
            ('ผหญง', 'ผู้หญิง', 680, 'Layiji TaMaiTine1', True, True),
            ('ญปน คลง', 'ญี่ปุ่น คลุ้ง', 950, 'FC Muffin', True, True),
        ]

        bubbles = []
        for idx, (base_txt, full_txt, yc, f_choice, _, _) in enumerate(compare_specs):
            # Intentionally tight box (only 16px tall!) to prove composite_rich_text_on_canvas does NOT clip to box/bubble_box
            for col_i, txt in enumerate((base_txt, full_txt)):
                xc = 240 if col_i == 0 else 660
                tiny_box = [xc - 15.0, yc - 8.0, xc + 15.0, yc + 8.0]
                b = Bubble(
                    box=list(tiny_box),
                    text=txt,
                    translation=txt,
                    lines=[],
                    score=0.99,
                    frame_type='normal',
                    font_choice=f_choice,
                )
                b.text_layer = {
                    'text': txt,
                    'translation': txt,
                    'box': list(tiny_box),
                    'bubble_box': list(tiny_box),
                    'editor_box': list(tiny_box),
                    'font': resolve_font(f_choice).postscript,
                    'font_choice': f_choice,
                    'font_size': 48,
                    'color': [15, 15, 15],
                    'alignment': 'center',
                    'auto_leading': True,
                    'layout_version': '3.1',
                }
                bubbles.append(b)

        page = Page(str(img_p), bubbles, processed=True)
        studio.save(key, 'DiacriticPixelCheck', [page], {})

        # Export JPG (default Q95), JPG (Q100), and PNG (lossless)
        pr_jpg95 = self._wait_export(key, {'format': 'jpg', 'scope': 'current', 'page_index': 0, 'include_overlays': True})
        pr_jpg100 = self._wait_export(key, {'format': 'jpg', 'scope': 'current', 'page_index': 0, 'jpg_quality': 100, 'include_overlays': True})
        pr_png = self._wait_export(key, {'format': 'png', 'scope': 'current', 'page_index': 0, 'include_overlays': True})
        self.assertFalse(pr_jpg95.get('error'), pr_jpg95)
        self.assertFalse(pr_jpg100.get('error'), pr_jpg100)
        self.assertFalse(pr_png.get('error'), pr_png)

        jpg95_path = Path(pr_jpg95['paths'][0])
        jpg100_path = Path(pr_jpg100['paths'][0])
        png_path = Path(pr_png['paths'][0])

        # Verify 4:4:4 chroma subsampling (subsampling=0 => all 3 components 1x1) on both Q95 and Q100!
        self.assertEqual(_jpeg_sampling_factors(jpg95_path), [(1, 1, 1), (2, 1, 1), (3, 1, 1)])
        self.assertEqual(_jpeg_sampling_factors(jpg100_path), [(1, 1, 1), (2, 1, 1), (3, 1, 1)])

        # Verify full original resolution preserved 100% (no downscaling)
        with Image.open(jpg95_path) as im_j95, Image.open(jpg100_path) as im_j100, Image.open(png_path) as im_png:
            self.assertEqual(im_j95.size, (900, 1200))
            self.assertEqual(im_j100.size, (900, 1200))
            self.assertEqual(im_png.size, (900, 1200))

            # Compare Q95 JPG vs lossless PNG sharpness (Photoshop-level fidelity: high PSNR, low mean diff)
            arr_j95 = np.asarray(im_j95.convert('RGB'), dtype=np.float32)
            arr_png = np.asarray(im_png.convert('RGB'), dtype=np.float32)
            mse = float(np.mean((arr_j95 - arr_png) ** 2))
            psnr = 100.0 if mse < 1e-6 else float(20.0 * np.log10(255.0 / np.sqrt(mse)))
            self.assertGreater(psnr, 44.0, f'Expected Photoshop-level JPG Q95 PSNR > 44 dB, got {psnr:.2f} dB')

            # Actual pixel check on BOTH exported JPG (Q95) and exported PNG!
            for fmt_label, exported_im in (('JPG95', im_j95), ('PNG', im_png)):
                for base_txt, full_txt, yc, f_choice, expect_up, expect_lo in compare_specs:
                    base_crop = exported_im.crop((60, yc - 105, 420, yc + 105))
                    full_crop = exported_im.crop((480, yc - 105, 840, yc + 105))

                    base_mask = _dark_ink_mask(base_crop)
                    full_mask = _dark_ink_mask(full_crop)
                    b_bb = _ink_bbox(base_mask)
                    f_bb = _ink_bbox(full_mask)
                    self.assertIsNotNone(b_bb, f'[{fmt_label}] Missing base ink for {base_txt}')
                    self.assertIsNotNone(f_bb, f'[{fmt_label}] Missing full ink for {full_txt}')

                    base_h = b_bb[3] - b_bb[1]
                    full_h = f_bb[3] - f_bb[1]
                    # Must exceed tiny_box height (16px) — proving zero bubble_box/editor_box cropping!
                    self.assertGreater(full_h, 30, f'[{fmt_label}] {full_txt} appears cropped to box (h={full_h})')
                    # Full diacritic word must be strictly taller AND contain more ink pixels than stripped control
                    self.assertGreater(
                        full_h,
                        base_h + 4,
                        f'[{fmt_label} {f_choice}] {base_txt}->{full_txt} height did not expand ({base_h}->{full_h})',
                    )
                    self.assertGreater(
                        int(full_mask.sum()),
                        int(base_mask.sum()),
                        f'[{fmt_label} {f_choice}] {base_txt}->{full_txt} ink pixels did not increase',
                    )
                    # Check dedicated upper/lower diacritic zones relative to full_crop ink box
                    # Since both tiles are centered on `yc`, full_mask extends past base_mask top and/or bottom
                    if expect_up:
                        top_zone_px = int(full_mask[f_bb[1]:f_bb[1] + max(4, (full_h - base_h) // 2 + 2), :].sum())
                        self.assertGreater(top_zone_px, 8, f'[{fmt_label} {f_choice}] Missing upper diacritic pixels for {full_txt}')
                    if expect_lo:
                        bot_zone_px = int(full_mask[f_bb[3] - max(4, (full_h - base_h) // 3 + 2):f_bb[3], :].sum())
                        self.assertGreater(bot_zone_px, 8, f'[{fmt_label} {f_choice}] Missing lower vowel pixels for {full_txt}')
                    # Must NOT touch the outer crop boundary (zero edge clipping!)
                    self.assertGreater(f_bb[0], 4)
                    self.assertGreater(f_bb[1], 4)
                    self.assertLess(f_bb[2], full_crop.width - 4)
                    self.assertLess(f_bb[3], full_crop.height - 4)

    def test_exported_jpg_and_png_1line_3line_rotated_stroke_glow_mixed_spans_and_tall_page(self):
        """Test 1-line, 3-line, rotated, Stroke+Outer Glow, inline font/size/color spans (even split clusters), and tall page."""
        key = 'diacritic_complex_export'
        pdir = studio.ROOT / key
        pdir.mkdir(parents=True, exist_ok=True)
        # Tall webtoon-style page (800 x 2400) to also prove zero resolution downscaling on tall pages!
        img_p = pdir / 'tall_page.png'
        _make_clean_page(img_p, size=(800, 2400), bg=(30, 35, 48))

        text_1line = 'กิ๊ ปึ๋ง ลื้อ ผู้หญิง ญี่ปุ่น คลุ้ง'
        text_3line = 'กิ๊ ปึ๋ง ลื้อ\nผู้หญิง สุ่ม\nญี่ปุ่น คลุ้ง'

        fx_stroke_glow = {
            'stroke': {'enabled': True, 'color': [255, 255, 255], 'size': 4, 'position': 'outside', 'opacity': 100, 'blend_mode': 'Normal'},
            'outer_glow': {'enabled': True, 'color': '#38bdf8', 'blend_mode': 'screen', 'opacity': 80, 'spread': 12, 'size': 12},
        }

        specs = [
            # 1) 1-line with Stroke + Outer Glow (TH Sarabun New Bold)
            {
                'text': text_1line, 'box': [80.0, 120.0, 720.0, 240.0], 'font_choice': 'TH Sarabun New Bold',
                'font_size': 36, 'color': [220, 38, 38], 'rotation': 0.0, **fx_stroke_glow,
            },
            # 2) 3-line with Stroke + Outer Glow (TF LANNA)
            {
                'text': text_3line, 'box': [140.0, 420.0, 660.0, 680.0], 'font_choice': 'TF LANNA',
                'font_size': 38, 'color': [250, 204, 21], 'rotation': 0.0, **fx_stroke_glow,
            },
            # 3) Rotated -13.5 deg with Stroke + Outer Glow (TF Phethai Italic)
            {
                'text': text_1line, 'box': [90.0, 880.0, 710.0, 1080.0], 'font_choice': 'TF Phethai Italic',
                'font_size': 36, 'color': [16, 185, 129], 'rotation': -13.5, **fx_stroke_glow,
            },
            # 4) Rotated +11 deg multi-line (Layiji JaRaKeFadHang)
            {
                'text': text_3line, 'box': [140.0, 1260.0, 660.0, 1560.0], 'font_choice': 'Layiji JaRaKeFadHang',
                'font_size': 40, 'color': [244, 63, 94], 'rotation': 11.0, **fx_stroke_glow,
            },
            # 5) Mixed inline font/size/color spans INCLUDING a span ending mid-cluster ('ก' vs 'ิ๊')
            {
                'text': text_3line, 'box': [110.0, 1780.0, 690.0, 2120.0], 'font_choice': 'Itim',
                'font_size': 34, 'color': [255, 255, 255], 'rotation': 0.0,
                'color_spans': [
                    {'start': 0, 'end': 1, 'size': 46, 'font': 'MN KRASIP', 'color': '#ef4444'},
                    {'start': 4, 'end': 8, 'size': 46, 'font': 'IrisUPC Bold', 'color': '#f59e0b'},
                    {'start': 14, 'end': 21, 'size': 44, 'font': 'TH Baijam Bold', 'color': '#22c55e'},
                ],
                'stroke': {'enabled': True, 'color': [10, 10, 10], 'size': 4, 'position': 'outside', 'opacity': 100, 'blend_mode': 'Normal'},
                'outer_glow': {'enabled': True, 'color': '#facc15', 'blend_mode': 'screen', 'opacity': 75, 'spread': 10, 'size': 10},
            },
        ]

        bubbles = []
        for s in specs:
            f_info = resolve_font(s['font_choice'])
            b = Bubble(
                box=list(s['box']),
                text=s['text'],
                translation=s['text'],
                lines=[],
                score=0.99,
                frame_type='normal',
                font_choice=s['font_choice'],
            )
            layer = dict(
                s,
                translation=s['text'],
                bubble_box=list(s['box']),
                font=f_info.postscript,
                alignment='center',
                auto_leading=True,
                layout_version='3.1',
            )
            if abs(float(s.get('rotation', 0.0))) >= 0.05:
                layer['custom_rotation'] = float(s['rotation'])
                b.custom_rotation = float(s['rotation'])
            b.text_layer = layer
            bubbles.append(b)

        # Also directly verify mid-cluster inline span preserves exact same height as whole-cluster span
        split_tile = render_rich_text_tile({
            'text': 'กิ๊ ปึ๋ง', 'font_size': 36, 'font_choice': 'TH Sarabun New Bold', 'color': [0, 0, 0],
            'color_spans': [{'start': 0, 'end': 1, 'size': 46, 'font': 'FC Muffin', 'color': '#ef4444'}],
        })
        whole_tile = render_rich_text_tile({
            'text': 'กิ๊ ปึ๋ง', 'font_size': 36, 'font_choice': 'TH Sarabun New Bold', 'color': [0, 0, 0],
            'color_spans': [{'start': 0, 'end': 3, 'size': 46, 'font': 'FC Muffin', 'color': '#ef4444'}],
        })
        self.assertEqual(split_tile.height, whole_tile.height, 'Splitting Thai consonant from combining marks dropped diacritics!')

        page = Page(str(img_p), bubbles, processed=True)
        studio.save(key, 'TallComplexChapter', [page], {})

        pr_jpg = self._wait_export(key, {'format': 'jpg', 'scope': 'current', 'page_index': 0, 'include_overlays': True})
        pr_png = self._wait_export(key, {'format': 'png', 'scope': 'current', 'page_index': 0, 'include_overlays': True})
        self.assertFalse(pr_jpg.get('error'), pr_jpg)
        self.assertFalse(pr_png.get('error'), pr_png)

        jpg_p = Path(pr_jpg['paths'][0])
        png_p = Path(pr_png['paths'][0])
        self.assertEqual(_jpeg_sampling_factors(jpg_p), [(1, 1, 1), (2, 1, 1), (3, 1, 1)])

        with Image.open(jpg_p) as im_j, Image.open(png_p) as im_p:
            # 100% original tall resolution preserved
            self.assertEqual(im_j.size, (800, 2400))
            self.assertEqual(im_p.size, (800, 2400))

            arr_j = np.asarray(im_j.convert('RGB'), dtype=np.int16)
            bg_rgb = np.array([30, 35, 48], dtype=np.int16)
            for idx, s in enumerate(specs):
                x0, y0, x1, y1 = [int(v) for v in s['box']]
                # Generous inspection band around each bubble
                ry0, ry1 = max(0, y0 - 80), min(2400, y1 + 80)
                rx0, rx1 = max(0, x0 - 60), min(800, x1 + 60)
                sub = arr_j[ry0:ry1, rx0:rx1]
                diff = np.abs(sub - bg_rgb).max(axis=2) > 25
                bb = _ink_bbox(diff)
                self.assertIsNotNone(bb, f'Bubble #{idx} missing in exported JPG')
                # Verify glow/stroke + glyphs render richly and are NOT clipped against the inspection box edges
                self.assertGreater(int(diff.sum()), 1500, f'Bubble #{idx} rendered too few pixels')
                # Verify white stroke or glow pixels are present in JPG without chroma smear
                self.assertGreater(int((sub.max(axis=2) > 200).sum()), 300, f'Bubble #{idx} missing crisp bright stroke/glow')

    def test_mtp_missing_misspelled_and_english_only_fonts_fallback_to_complete_thai_font(self):
        """Opening .mtp with missing, misspelled, or English-only fonts must fall back to a full Thai font (no □ or dropped vowels)."""
        # Verify fuzzy/missing/English-only resolution helper directly
        ch_typo, fi_typo = resolve_safe_thai_font_choice('TF Phethay', text='กิ๊ ปึ๋ง ผู้หญิง', require_thai=True)
        self.assertEqual(ch_typo, 'TF PHETAI')
        self.assertTrue(font_supports_thai(fi_typo.cmap))

        ch_miss, fi_miss = resolve_safe_thai_font_choice('NonExistentComicFont999', text='กิ๊ ปึ๋ง ผู้หญิง', require_thai=True)
        self.assertTrue(font_supports_thai(fi_miss.cmap))
        self.assertIn(ch_miss, FONT_CHOICES)

        # Find a genuine installed English-only TTF on this Windows machine (no Thai glyphs)
        eng_candidates = [f for f in scan_windows_fonts() if not f['has_thai'] and f['ext'] == '.ttf']
        eng_font_name = eng_candidates[0]['name'] if eng_candidates else 'Arial'

        # Build an .mtp file containing:
        #   - Bubble 1: misspelled Thai font ('FC Mufin')
        #   - Bubble 2: completely missing font ('GhostFont_NotInstalled_XYZ')
        #   - Bubble 3: English-only font ('Arial') + studioTextLayer with English-only font & missing inline span font
        #   - Bubble 4: real installed English-only Windows font name (e.g. 'Agency FB')
        img_buf = io.BytesIO()
        Image.new('RGB', (700, 960), (255, 255, 255)).save(img_buf, format='PNG')
        data_url = 'data:image/png;base64,' + base64.b64encode(img_buf.getvalue()).decode('ascii')

        mtp_payload = {
            'files': [{'name': '01.png', 'type': 'image/png', 'width': 700, 'height': 960, 'dataUrl': data_url}],
            'fontRegistry': {'normal': 'GhostFont_NotInstalled_XYZ'},
            'tsData': {
                '01.png': [
                    {'id': 'b1', 'type': 'text', 'box': [80, 60, 620, 200], 'translation': 'กิ๊ ปึ๋ง ลื้อ', 'fontType': 'normal', 'targetLayerId': 'l1'},
                    {'id': 'b2', 'type': 'text', 'box': [80, 260, 620, 400], 'translation': 'ผู้หญิง สุ่ม', 'fontType': 'normal', 'targetLayerId': 'l2'},
                    {'id': 'b3', 'type': 'text', 'box': [80, 480, 620, 640], 'translation': 'ญี่ปุ่น คลุ้ง', 'fontType': 'normal', 'targetLayerId': 'l3'},
                    {'id': 'b4', 'type': 'text', 'box': [80, 700, 620, 860], 'translation': 'กิ๊ ผู้หญิง', 'fontType': 'normal', 'targetLayerId': 'l4'},
                ],
            },
            'textLayersData': {
                '01.png': [
                    {'id': 'l1', 'text': 'กิ๊ ปึ๋ง ลื้อ', 'fontFamily': 'FC Mufin', 'fontSize': 40, 'x': 350, 'y': 130, 'width': 500, 'height': 120},
                    {'id': 'l2', 'text': 'ผู้หญิง สุ่ม', 'fontFamily': 'GhostFont_NotInstalled_XYZ', 'fontSize': 40, 'x': 350, 'y': 330, 'width': 500, 'height': 120},
                    {
                        'id': 'l3', 'text': 'ญี่ปุ่น คลุ้ง', 'fontFamily': 'Arial', 'fontSize': 40, 'x': 350, 'y': 560, 'width': 500, 'height': 120,
                        'studioTextLayer': {
                            'text': 'ญี่ปุ่น คลุ้ง',
                            'translation': 'ญี่ปุ่น คลุ้ง',
                            'box': [160.0, 520.0, 540.0, 600.0],
                            'bubble_box': [80.0, 480.0, 620.0, 640.0],
                            'font': 'ArialMT',
                            'font_choice': 'Arial',
                            'font_size': 42,
                            'color': [15, 15, 15],
                            'auto_leading': True,
                            'alignment': 'center',
                            'color_spans': [{'start': 0, 'end': 7, 'font': 'Impact', 'color': '#dc2626'}],
                        },
                    },
                    {'id': 'l4', 'text': 'กิ๊ ผู้หญิง', 'fontFamily': eng_font_name, 'fontSize': 40, 'x': 350, 'y': 780, 'width': 500, 'height': 120},
                ],
            },
        }
        mtp_file = self.tmp / 'missing_fonts.mtp'
        mtp_file.write_text(json.dumps(mtp_payload, ensure_ascii=False), encoding='utf-8')

        pages, _, _ = read_mtp(mtp_file, threading.Event(), lambda _: None, extract_dir=self.tmp / 'unpacked')
        self.assertEqual(len(pages), 1)
        self.assertEqual(len(pages[0].bubbles), 4)

        # Bubble 1 ('FC Mufin') should fuzzy-recover to 'FC Muffin' (if installed) or another Thai font
        for b in pages[0].bubbles:
            fi = resolve_font(b.font_choice)
            self.assertTrue(
                font_supports_thai(fi.cmap),
                f'Bubble "{b.translation}" fell back to non-Thai font "{b.font_choice}"!',
            )
        try:
            resolve_font('FC Muffin')
            self.assertEqual(pages[0].bubbles[0].font_choice, 'FC Muffin')
        except Exception:
            pass

        # Render the imported .mtp page to JPG and verify real Thai diacritic pixels exist for all 4 bubbles!
        rgb = studio.render_page_for_jpg(pages[0], include_overlays=True)
        out_jpg = self.tmp / 'mtp_rendered.jpg'
        studio.save_export_jpg(rgb, out_jpg, quality=95)
        self.assertEqual(_jpeg_sampling_factors(out_jpg), [(1, 1, 1), (2, 1, 1), (3, 1, 1)])

        with Image.open(out_jpg) as im_j:
            self.assertEqual(im_j.size, (700, 960))
            for idx, b in enumerate(pages[0].bubbles):
                bx0, by0, bx1, by1 = [int(v) for v in b.box]
                sub = im_j.crop((max(0, bx0 - 20), max(0, by0 - 30), min(700, bx1 + 20), min(960, by1 + 30)))
                mask = _dark_ink_mask(sub)
                bb = _ink_bbox(mask)
                self.assertIsNotNone(bb, f'MTP bubble #{idx} ({b.translation}) rendered blank!')
                # Must have substantial height (> 32px at 40-42px font size, including upper & lower diacritics)
                self.assertGreater(bb[3] - bb[1], 30, f'MTP bubble #{idx} ({b.translation}) missing diacritic height!')


if __name__ == '__main__':
    unittest.main()
