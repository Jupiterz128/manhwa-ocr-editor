"""1:1 Visual Parity tests for FX (Outer Glow, Stroke, Gradient, Color Overlay) across Studio UI, PSD, and JPG."""
import io
import os
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw
from psd_tools import PSDImage
from psd_tools.api.layers import PixelLayer
from psd_tools.constants import Resource
from psd_tools.psd.image_resources import ImageResource

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import manhwa_ocr as core
import photopea_export as ppa
import web_api as studio
from text_layout import FONT_NAME, composite_rich_text_on_canvas, layout_text
from text_style_sampler import composite_styled_tile


def _make_split_bg(w=500, h=260, dark_rgb=(110, 75, 65)):
    im = Image.new('RGB', (w, h), (255, 255, 255))
    dr = ImageDraw.Draw(im)
    dr.rectangle((w // 2, 0, w, h), fill=dark_rgb)
    return im


def _make_dpi_source_psd(path: Path, im: Image.Image, dpi: int) -> Path:
    psd = PSDImage.new('RGB', im.size)
    h_fixed = int(dpi * 65536)
    res_bytes = struct.pack('>IHHIHH', h_fixed, 1, 2, h_fixed, 1, 2)
    psd.image_resources[Resource.RESOLUTION_INFO] = ImageResource(
        key=Resource.RESOLUTION_INFO, name='', data=res_bytes
    )
    lyr = PixelLayer.frompil(im, psd, name='inpaint', top=0, left=0)
    lyr.visible = True
    psd.append(lyr)
    psd.save(str(path))
    return path


def _measure_split_glow(arr: np.ndarray, dark_rgb=(110, 75, 65)):
    """Measure pink glow intensity & halo pixel count on white left half vs dark/skin right half."""
    left = arr[40:220, 40:244].astype(np.int16)
    right = arr[40:220, 256:460].astype(np.int16)
    # On pure white (255,255,255): pink glow lowers G relative to R (R - G > 0)
    w_pink = np.maximum(0, left[:, :, 0] - left[:, :, 1])
    # On dark/skin background: exclude white text body (G >= 210)
    d_base = np.array(dark_rgb, dtype=np.int16)
    d_diff = np.max(np.abs(right - d_base), axis=2)
    is_halo = (right[:, :, 1] < 210) & (d_diff > 10)
    d_pink = np.maximum(0, (right[:, :, 0] - dark_rgb[0]) - (right[:, :, 1] - dark_rgb[1]))
    return {
        'white_max_pink': int(w_pink.max()),
        'white_pink_px': int((w_pink > 10).sum()),
        'dark_max_pink': int(d_pink[is_halo].max()) if is_halo.any() else 0,
        'dark_halo_px': int(is_halo.sum()),
        'dark_pink_px': int(((d_pink > 15) & is_halo).sum()),
    }


class FxParityUnitTests(unittest.TestCase):
    def test_blend_mode_stacking_context_and_jsx_scale_contracts(self):
        root = Path(__file__).resolve().parents[1]
        css = (root / 'web' / 'studio.css').read_text(encoding='utf-8')
        js = (root / 'web' / 'studio.js').read_text(encoding='utf-8')
        jsx = (root / 'text_layer_fx.jsx').read_text(encoding='utf-8')

        # 1. CSS must not isolate #overlay or .bubble.selected so mix-blend-mode blends with #art
        self.assertIn('#stage{isolation:isolate}', css)
        self.assertIn('#overlay{position:static;width:100%;height:100%;z-index:3}', css)
        self.assertNotIn('.bubble.selected{border:2.5px solid var(--blue);background:rgba(59,130,246,.12);z-index:5}', css)
        self.assertIn('.bubble.view-thai.has-glow{background:transparent}', css)

        # 2. Studio JS must avoid rotate(0deg) stacking context and use calibrated SVG alpha-gain filter
        self.assertIn('function ensureOuterGlowGainFilter(', js)
        self.assertNotIn("transform:'rotate('+(textMode?l.rotation||0:0)+'deg)'", js)
        self.assertIn("og.blend_mode==='linear_dodge'?'plus-lighter':og.blend_mode", js)

        # 3. JSX must always lock Lefx Scl=100% and use #Pxl for OrGl blur & FrFX Sz
        self.assertIn('fx.putUnitDouble(c("Scl "), c("#Prc"), 100);', jsx)
        self.assertIn('og.putUnitDouble(c("blur"), c("#Pxl"), ogSize);', jsx)
        self.assertIn('s.putUnitDouble(c("Sz  "), c("#Pxl"), sSize);', jsx)
        self.assertIn('var blendMap = { normal: "Nrml", multiply: "Mltp", screen: "Scrn", overlay: "Ovrl" };', jsx)
        self.assertIn('stringIDToTypeID("linearDodge")', jsx)

    def test_jpg_export_respects_all_outer_glow_and_stroke_blend_modes(self):
        bg = _make_split_bg(500, 260, dark_rgb=(110, 75, 65))
        results = {}
        for mode in ('screen', 'normal', 'linear_dodge', 'multiply'):
            canvas = bg.convert('RGBA')
            layer = {
                'text': 'ทดสอบแสงฟุ้ง',
                'font_size': 44,
                'font_choice': FONT_NAME,
                'alignment': 'center',
                'color': [255, 255, 255],
                'box': [60.0, 70.0, 440.0, 190.0],
                'outer_glow': {
                    'enabled': True,
                    'color': '#ff3399',
                    'blend_mode': mode,
                    'opacity': 75,
                    'spread': 10,
                    'size': 12,
                },
            }
            self.assertTrue(composite_rich_text_on_canvas(canvas, layer))
            results[mode] = _measure_split_glow(np.asarray(canvas.convert('RGB')))

        # Screen & Linear Dodge MUST NOT stain pure white background
        self.assertEqual(results['screen']['white_max_pink'], 0)
        self.assertEqual(results['screen']['white_pink_px'], 0)
        self.assertEqual(results['linear_dodge']['white_max_pink'], 0)
        self.assertEqual(results['linear_dodge']['white_pink_px'], 0)
        # Normal & Multiply MUST show pink glow on pure white (exact 75% of 204 = 153)
        self.assertAlmostEqual(results['normal']['white_max_pink'], 153, delta=3)
        self.assertAlmostEqual(results['multiply']['white_max_pink'], 153, delta=3)
        # On dark/skin (110, 75, 65): Linear Dodge > Normal > Screen > Multiply
        self.assertAlmostEqual(results['screen']['dark_max_pink'], 82, delta=3)
        self.assertAlmostEqual(results['normal']['dark_max_pink'], 127, delta=3)
        self.assertAlmostEqual(results['linear_dodge']['dark_max_pink'], 116, delta=5)
        self.assertAlmostEqual(results['multiply']['dark_max_pink'], 45, delta=3)

        # Outside Stroke blend_mode='screen' on white must also stay invisible on white & visible on dark
        tile = Image.new('RGBA', (160, 40), (0, 0, 0, 0))
        ImageDraw.Draw(tile).rectangle((10, 10, 150, 30), fill=(255, 255, 255, 255))
        canvas_st = bg.convert('RGBA')
        composite_styled_tile(
            canvas_st,
            tile,
            {'stroke': {'enabled': True, 'color': [255, 51, 153], 'size': 6, 'position': 'outside', 'opacity': 80, 'blend_mode': 'Screen'}},
            center_xy=(250.0, 130.0),
        )
        st_arr = np.asarray(canvas_st.convert('RGB'))
        # Tile spans x=170..330, glyph spans x=180..320 -> 6px outside stroke spans x=174..179 (white) and x=321..326 (dark)
        self.assertEqual(int(st_arr[130, 176, 0]) - int(st_arr[130, 176, 1]), 0)
        # Dark half outside stroke must show bright pink Screen stroke (vs background R-G=35)
        self.assertGreater(int(st_arr[130, 323, 0]) - int(st_arr[130, 323, 1]), 100)


@unittest.skipUnless(
    os.getenv('TEST_PHOTOPEA_LIVE') == '1' and os.getenv('TEST_STUDIO_BROWSER') == '1',
    'requires live Photopea and Chromium',
)
class FxVisualParityLiveTests(unittest.TestCase):
    def test_1to1_visual_parity_studio_ui_vs_photopea_psd_vs_jpg_at_72_and_300_dpi(self):
        import uvicorn
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            bg = _make_split_bg(500, 260, dark_rgb=(110, 75, 65))
            img_p = tdir / 'split_bg.png'
            bg.save(img_p)
            src_72 = _make_dpi_source_psd(tdir / 'src_72.psd', bg, 72)
            src_300 = _make_dpi_source_psd(tdir / 'src_300.psd', bg, 300)

            def _build_page(mode: str, src_psd: Path) -> core.Page:
                b = core.Bubble(
                    box=[60, 70, 440, 190],
                    text='GLOW',
                    translation='ทดสอบแสงฟุ้ง',
                    score=0.99,
                    frame_type='normal',
                    font_choice=FONT_NAME,
                )
                lyr = layout_text(bg, b, 'ทดสอบแสงฟุ้ง', font_choice=FONT_NAME)
                lyr['font_size'] = 44
                lyr['color'] = [255, 255, 255]
                lyr['editor_box'] = [60.0, 70.0, 440.0, 190.0]
                lyr['box'] = [60.0, 70.0, 440.0, 190.0]
                lyr['outer_glow'] = {
                    'enabled': True,
                    'color': '#ff3399',
                    'blend_mode': mode,
                    'opacity': 75,
                    'spread': 10,
                    'size': 12,
                }
                lyr['manual_effects'] = True
                b.text_layer = lyr
                return core.Page(
                    path=str(img_p),
                    bubbles=[b],
                    processed=True,
                    source_psd_path=str(src_psd),
                    inpaint_layer_name='inpaint',
                )

            # ------------------------------------------------------------------
            # Part A: Photopea PSD Export (72 DPI & 300 DPI) vs JPG Export
            # ------------------------------------------------------------------
            psd_metrics = {}
            jpg_metrics = {}
            with ppa.PhotopeaSession() as sess:
                for dpi, src_psd in ((72, src_72), (300, src_300)):
                    for mode in ('screen', 'normal', 'linear_dodge', 'multiply'):
                        pg_obj = _build_page(mode, src_psd)
                        out_psd = tdir / f'parity_{dpi}_{mode}.psd'
                        rep = ppa.export_psd_photopea(bg, pg_obj, out_psd, session=sess)
                        self.assertEqual(int(round(rep['resolution'])), dpi)

                        psd = PSDImage.open(str(out_psd))
                        rendered = psd.topil()
                        self.assertIsNotNone(rendered, 'Photopea PSD must contain merged preview image')

                        # Verify OrGl descriptor fields & Scl=100% (unscaled by 300 DPI!)
                        found_orgl = False
                        for lyr in psd.descendants():
                            if lyr.kind == 'type' and lyr.effects:
                                self.assertAlmostEqual(float(lyr.effects.scale), 100.0, delta=0.1)
                                for ef in lyr.effects:
                                    if type(ef).__name__ == 'OuterGlow':
                                        found_orgl = True
                                        self.assertAlmostEqual(float(ef.opacity), 75.0, delta=0.5)
                                        self.assertAlmostEqual(float(ef.size), 12.0, delta=0.5)
                                        self.assertAlmostEqual(float(ef.choke), 10.0, delta=0.5)
                                        expected_bm = {
                                            'screen': b'Scrn',
                                            'normal': b'Nrml',
                                            'linear_dodge': b'linearDodge',
                                            'multiply': b'Mltp',
                                        }[mode]
                                        self.assertEqual(ef.blend_mode, expected_bm)
                        self.assertTrue(found_orgl, f'Missing OrGl effect in {dpi} DPI {mode} PSD')

                        psd_m = _measure_split_glow(np.asarray(rendered.convert('RGB')))
                        psd_metrics[(dpi, mode)] = psd_m

                        if dpi == 72:
                            jpg_im = studio.render_page_for_jpg(pg_obj, include_overlays=True)
                            jpg_metrics[mode] = _measure_split_glow(np.asarray(jpg_im.convert('RGB')))

            # 72 DPI and 300 DPI PSDs must be identical in glow intensity & radius
            for mode in ('screen', 'normal', 'linear_dodge', 'multiply'):
                self.assertEqual(psd_metrics[(72, mode)], psd_metrics[(300, mode)], f'300 DPI diverged from 72 DPI for {mode}')

            # ------------------------------------------------------------------
            # Part B: Real Studio UI (Chromium) screenshot parity (selected + unselected)
            # ------------------------------------------------------------------
            ui_metrics = {}
            with patch.object(studio, 'ROOT', tdir / 'studio_root'):
                pg_screen = _build_page('screen', src_72)
                key = 'fxparityui'
                studio.save(key, 'FX Parity UI', [pg_screen], {})

                sock = socket.socket()
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
                sock.close()
                server = uvicorn.Server(uvicorn.Config(studio.app, host='127.0.0.1', port=port, log_level='error'))
                th = threading.Thread(target=server.run, daemon=True)
                th.start()
                deadline = time.time() + 10
                while not server.started and time.time() < deadline:
                    time.sleep(0.05)

                console_errors = []
                try:
                    with sync_playwright() as p:
                        browser = p.chromium.launch(headless=True)
                        ctx = browser.new_context(viewport={'width': 1366, 'height': 820})
                        tab = ctx.new_page()
                        tab.on('console', lambda m: console_errors.append(m.text) if m.type == 'error' else None)
                        tab.goto(f'http://127.0.0.1:{port}/', wait_until='domcontentloaded')
                        tab.evaluate(f"() => project({key!r}, 'FX Parity UI')")
                        tab.wait_for_function(
                            "() => !!page() && document.getElementById('art')?.complete && document.getElementById('art')?.naturalWidth === 500",
                            timeout=15000,
                        )
                        # Test BOTH while bubble is SELECTED (Move mode + Thai view) so stacking context is verified live!
                        tab.evaluate("""() => {
                            view = 'thai';
                            move = true;
                            zoom = 1;
                            selectBubble(page().bubbles[0].id, false);
                            draw();
                            bars();
                        }""")
                        tab.wait_for_timeout(150)

                        for mode in ('screen', 'normal', 'linear_dodge', 'multiply'):
                            tab.evaluate(f"""() => {{
                                const b = page().bubbles[0];
                                b.text_layer.outer_glow.blend_mode = {mode!r};
                                applyLiveBubbleStyle();
                            }}""")
                            tab.wait_for_timeout(80)
                            # Hide floating toolbars/handles just during stage crop capture? No — #stage screenshot excludes fixed bars,
                            # and we sample strictly inside [40:220, 40:244] and [40:220, 256:460] away from bubble border!
                            # Hide bubble border temporarily via compare-mode so border pixels don't skew white_pink_px count
                            tab.evaluate("() => document.getElementById('overlay').classList.add('compare-mode')")
                            tab.wait_for_timeout(40)
                            shot = tab.locator('#stage').screenshot()
                            tab.evaluate("() => document.getElementById('overlay').classList.remove('compare-mode')")
                            ui_arr = np.asarray(Image.open(io.BytesIO(shot)).convert('RGB'))
                            ui_metrics[mode] = _measure_split_glow(ui_arr)

                        browser.close()
                finally:
                    server.should_exit = True
                    th.join(timeout=5)

                self.assertEqual(console_errors, [], f'Console errors in Studio UI: {console_errors}')

            # ------------------------------------------------------------------
            # Part C: Assert 1:1 Parity across Studio UI <-> Photopea PSD <-> JPG
            # ------------------------------------------------------------------
            for mode in ('screen', 'normal', 'linear_dodge', 'multiply'):
                p_m = psd_metrics[(72, mode)]
                j_m = jpg_metrics[mode]
                u_m = ui_metrics[mode]
                # 1. White background behavior must match across ALL 3
                if mode in ('screen', 'linear_dodge'):
                    self.assertEqual(p_m['white_max_pink'], 0, f'PSD {mode} stained white: {p_m}')
                    self.assertEqual(j_m['white_max_pink'], 0, f'JPG {mode} stained white: {j_m}')
                    self.assertLessEqual(u_m['white_max_pink'], 2, f'Studio UI {mode} stained white: {u_m}')
                else:
                    self.assertAlmostEqual(j_m['white_max_pink'], p_m['white_max_pink'], delta=6, msg=f'JPG vs PSD white ({mode}): {j_m} vs {p_m}')
                    self.assertAlmostEqual(u_m['white_max_pink'], p_m['white_max_pink'], delta=10, msg=f'UI vs PSD white ({mode}): {u_m} vs {p_m}')
                    self.assertAlmostEqual(j_m['white_pink_px'], p_m['white_pink_px'], delta=p_m['white_pink_px'] * 0.25)
                    self.assertAlmostEqual(u_m['white_pink_px'], p_m['white_pink_px'], delta=p_m['white_pink_px'] * 0.30)

                # 2. Dark/skin background glow intensity & halo area must match closely across ALL 3
                self.assertAlmostEqual(j_m['dark_max_pink'], p_m['dark_max_pink'], delta=8, msg=f'JPG vs PSD dark ({mode}): {j_m} vs {p_m}')
                self.assertAlmostEqual(u_m['dark_max_pink'], p_m['dark_max_pink'], delta=28, msg=f'UI vs PSD dark ({mode}): {u_m} vs {p_m}')
                self.assertAlmostEqual(j_m['dark_halo_px'], p_m['dark_halo_px'], delta=p_m['dark_halo_px'] * 0.25, msg=f'JPG vs PSD halo ({mode}): {j_m} vs {p_m}')
                self.assertAlmostEqual(u_m['dark_halo_px'], p_m['dark_halo_px'], delta=p_m['dark_halo_px'] * 0.30, msg=f'UI vs PSD halo ({mode}): {u_m} vs {p_m}')


if __name__ == '__main__':
    unittest.main()
