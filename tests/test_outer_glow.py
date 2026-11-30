import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import photopea_export as ppa
import psd_import
import web_api as studio
from manhwa_ocr import Bubble, Page, read_mtp, write_mtp
from text_layout import layout_text
from text_style_sampler import effects, styled_tile


class OuterGlowUnitTests(unittest.TestCase):
    def test_effects_outer_glow_defaults_normalization_and_clamping(self):
        default_og = effects()['outer_glow']
        self.assertEqual(default_og, {
            'enabled': False,
            'color': '#ffffff',
            'blend_mode': 'screen',
            'opacity': 75,
            'spread': 10,
            'size': 12,
        })

        # Legacy layer without outer_glow gets safe disabled defaults
        legacy = effects({'stroke': {'enabled': True, 'color': [0, 0, 0], 'size': 4}})
        self.assertFalse(legacy['outer_glow']['enabled'])
        self.assertEqual(legacy['outer_glow']['size'], 12)

        # Rich valid payload with RGB color and linear_dodge
        rich = effects({
            'outer_glow': {
                'enabled': True,
                'color': [0, 229, 255],
                'blend_mode': 'linear_dodge',
                'opacity': 88,
                'spread': 35,
                'size': 42,
            }
        })['outer_glow']
        self.assertEqual(rich, {
            'enabled': True,
            'color': '#00e5ff',
            'blend_mode': 'linear_dodge',
            'opacity': 88,
            'spread': 35,
            'size': 42,
        })

        # Clamping & invalid fallbacks
        clamped = effects({
            'outer_glow': {
                'enabled': True,
                'color': '#FF00AA',
                'blend_mode': 'bogus',
                'opacity': 180,
                'spread': -15,
                'size': 999,
            }
        })['outer_glow']
        self.assertEqual(clamped['color'], '#ff00aa')
        self.assertEqual(clamped['blend_mode'], 'screen')
        self.assertEqual(clamped['opacity'], 100)
        self.assertEqual(clamped['spread'], 0)
        self.assertEqual(clamped['size'], 250)

    def test_styled_tile_renders_outer_glow_with_stroke_and_gradient(self):
        tile = Image.new('RGBA', (60, 60), (0, 0, 0, 0))
        dr = ImageDraw.Draw(tile)
        dr.rectangle((20, 20, 40, 40), fill=(10, 20, 30, 255))

        out = styled_tile(tile, {
            'stroke': {'enabled': True, 'color': [255, 255, 255], 'size': 3, 'position': 'outside', 'opacity': 100, 'blend_mode': 'Normal'},
            'gradient': {
                'enabled': True,
                'stops': [{'pos': 0, 'color': '#FF0000'}, {'pos': 100, 'color': '#0000FF'}],
                'angle': 90,
                'scale': 100,
                'opacity': 100,
                'reverse': False,
                'style': 'linear',
                'blend_mode': 'normal',
                'align_with_layer': True,
            },
            'outer_glow': {
                'enabled': True,
                'color': '#00ff88',
                'blend_mode': 'screen',
                'opacity': 90,
                'spread': 20,
                'size': 16,
            },
        })
        arr = np.asarray(out)
        # Expanded canvas must be larger than tile + stroke alone due to outer glow
        self.assertGreater(out.width, 66)
        self.assertGreater(out.height, 66)
        # Glow halo outside stroke should carry green glow color with non-zero alpha
        cx = out.width // 2
        halo_px = arr[out.height // 2 - 20, cx]
        self.assertGreater(int(halo_px[3]), 15)
        self.assertGreater(int(halo_px[1]), int(halo_px[0]))

    def test_jsx_and_frontend_contracts_for_outer_glow(self):
        root = Path(__file__).resolve().parent.parent
        jsx = (root / 'text_layer_fx.jsx').read_text(encoding='utf-8')
        for token in ('OrGl', 'Ckmt', 'blur', 'GlwT', 'SfBL', 'Nose', 'linearDodge', 'data.outer_glow'):
            self.assertIn(token, jsx, f'Missing token in text_layer_fx.jsx: {token}')

        html = (root / 'web' / 'index.html').read_text(encoding='utf-8')
        for token in ('id="outerGlow"', 'id="openOuterGlowBtn"', 'id="outerGlowModal"', 'id="ogBlend"', 'id="ogOpacity"', 'id="ogSpread"', 'id="ogSize"', 'id="ogColor"', 'data-eyedrop="outer_glow"'):
            self.assertIn(token, html, f'Missing token in web/index.html: {token}')

        js = (root / 'web' / 'studio.js').read_text(encoding='utf-8')
        for token in (
            "LAST_FX_OUTER_GLOW_KEY='manhwa_last_fx_outer_glow'",
            'function normalizeOuterGlow(',
            'function cloneOuterGlow(',
            'function hasOwnOuterGlow(',
            'function loadLastFxOuterGlow(',
            'function saveLastFxOuterGlow(',
            'function resolveOuterGlowForEnable(',
            'function openOuterGlowModal(',
            'function closeOuterGlowModal(',
            'function applyOuterGlowModalColor(',
            'function applyLiveOuterGlowOnly(',
        ):
            self.assertIn(token, js, f'Missing token in web/studio.js: {token}')

    def test_sqlite_json_and_mtp_persistence_for_outer_glow(self):
        im = Image.new('RGB', (480, 320), 'white')
        b = Bubble(box=[40, 40, 440, 260], text='GLOW', translation='ทดสอบแสงฟุ้ง', score=0.99)
        b.text_layer = layout_text(im, b)
        og_cfg = {
            'enabled': True,
            'color': '#00e5ff',
            'blend_mode': 'linear_dodge',
            'opacity': 84,
            'spread': 22,
            'size': 28,
        }
        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'store'):
            src = Path(tmp) / '01.png'
            im.save(src)
            studio.save('og_unit', '01.png', [Page(str(src), [b])], {})
            studio.action('og_unit', 0, 'edit', {'id': b.id, 'style': {'outer_glow': og_cfg}})

            loaded, _ = studio.load('og_unit')
            self.assertEqual(loaded[0].bubbles[0].text_layer['outer_glow'], og_cfg)

            json_dest = Path(tmp) / 'og_project.json'
            studio.save_json_project('og_unit', {'path': str(json_dest)})
            j_pages, _, _, _ = studio._load_json_project_file(json_dest)
            self.assertEqual(j_pages[0].bubbles[0].text_layer['outer_glow'], og_cfg)

            mtp_dest = Path(tmp) / 'og_project.mtp'
            write_mtp(mtp_dest, loaded, {}, threading.Event(), lambda _: None)
            m_pages, _, _ = read_mtp(mtp_dest, threading.Event(), lambda _: None)
            self.assertEqual(m_pages[0].bubbles[0].text_layer['outer_glow'], og_cfg)


@unittest.skipUnless(os.getenv('TEST_STUDIO_BROWSER') == '1', 'requires Chromium and Photopea')
class OuterGlowBrowserTests(unittest.TestCase):
    def test_outer_glow_modal_60fps_eyedropper_memory_undo_redo_responsive_and_photopea_psd(self):
        import uvicorn
        from playwright.sync_api import sync_playwright
        from psd_tools import PSDImage

        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'studio'):
            im = Image.new('RGB', (800, 760), '#111827')
            dr = ImageDraw.Draw(im)
            # Distinctive bright cyan swatch on canvas for Alt+Click Eyedropper test
            dr.rectangle((20, 520, 180, 680), fill=(0, 224, 255))
            boxes = [
                [40, 40, 360, 200],
                [420, 40, 760, 200],
                [40, 260, 360, 420],
            ]
            for bx in boxes:
                dr.rounded_rectangle(bx, radius=20, fill='#1e293b', outline='#e2e8f0', width=3)
            img_path = Path(tmp) / 'outer_glow_page.png'
            im.save(img_path)

            b1 = Bubble(box=boxes[0], text='EXISTING', translation='บับเบิลเก่ามีแสง', score=0.99)
            b2 = Bubble(box=boxes[1], text='GLOW TWO', translation='บับเบิลแสงใหม่', score=0.99)
            b3 = Bubble(box=boxes[2], text='GLOW THREE', translation='บับเบิลรับค่าจำ', score=0.99)
            for b in (b1, b2, b3):
                b.text_layer = layout_text(im, b)
                b.text_layer['font_size'] = 36

            # B01 already has its own distinct Outer Glow — must NEVER be overwritten!
            b1.text_layer['outer_glow'] = {
                'enabled': True,
                'color': '#ff2266',
                'blend_mode': 'multiply',
                'opacity': 66,
                'spread': 15,
                'size': 18,
            }
            b1.text_layer['manual_effects'] = True

            # B02 also gets Stroke + Gradient Overlay so we test all 3 effects simultaneously
            b2.text_layer['stroke'] = {
                'enabled': True,
                'color': [15, 23, 42],
                'size': 4,
                'position': 'outside',
                'opacity': 100,
                'blend_mode': 'Normal',
            }
            b2.text_layer['gradient'] = {
                'enabled': True,
                'start_color': [255, 230, 0],
                'end_color': [255, 80, 0],
                'stops': [{'pos': 0, 'color': '#FFE600'}, {'pos': 100, 'color': '#FF5000'}],
                'angle': 90,
                'scale': 100,
                'opacity': 100,
                'reverse': False,
                'style': 'linear',
                'blend_mode': 'normal',
                'align_with_layer': True,
            }
            b2.text_layer['manual_effects'] = True

            key = 'ogbrowser1'
            studio.save(key, 'outer_glow_page.png', [Page(str(img_path), [b1, b2, b3])], {})

            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
                server = uvicorn.Server(uvicorn.Config(studio.app, log_level='warning'))
                thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]})
                thread.start()
                try:
                    while not server.started:
                        time.sleep(0.02)

                    with sync_playwright() as p:
                        browser = p.chromium.launch(headless=True)
                        ctx = browser.new_context(viewport={'width': 1366, 'height': 768})
                        page = ctx.new_page()
                        page.goto(f'http://127.0.0.1:{port}/', wait_until='networkidle')
                        page.evaluate(f"localStorage.clear(); localStorage.setItem('studio-project', {json.dumps(key)})")
                        page.reload(wait_until='networkidle')
                        page.wait_for_selector('.layer-main')

                        # Switch to Text view
                        page.locator('#views button', has_text='Text').click()
                        page.wait_for_timeout(120)

                        # 1) Responsive overflow check at 1280x720, 1366x768, 1920x1080
                        for vw, vh in ((1280, 720), (1366, 768), (1920, 1080)):
                            page.set_viewport_size({'width': vw, 'height': vh})
                            page.wait_for_timeout(80)
                            metrics = page.evaluate("""() => {
                                const docOverflow = document.documentElement.scrollWidth > window.innerWidth + 1;
                                const right = document.getElementById('right');
                                const row = document.querySelector('.fx-glow-row');
                                const rRect = right.getBoundingClientRect();
                                const rowRect = row.getBoundingClientRect();
                                return {
                                    docOverflow,
                                    rowRightOk: rowRect.right <= rRect.right + 2,
                                    rowVisible: rowRect.width > 80 && rowRect.height >= 24,
                                };
                            }""")
                            self.assertFalse(metrics['docOverflow'], f'Horizontal overflow at {vw}x{vh}')
                            self.assertTrue(metrics['rowRightOk'], f'.fx-glow-row overflowed #right at {vw}x{vh}')
                            self.assertTrue(metrics['rowVisible'], f'.fx-glow-row not visible at {vw}x{vh}')

                        page.set_viewport_size({'width': 1366, 'height': 768})
                        page.wait_for_timeout(80)

                        # 2) Select B02, open Outer Glow modal, adjust sliders (60fps) + Alt+Click Eyedropper
                        page.locator(f'.layer[data-id="{b2.id}"] .layer-main').click()
                        page.wait_for_timeout(80)
                        page.locator('#openOuterGlowBtn').click()
                        page.wait_for_selector('#outerGlowModal.visible')

                        # Verify modal fits inside viewport
                        modal_box = page.locator('#outerGlowModal').bounding_box()
                        self.assertGreaterEqual(modal_box['x'], 0)
                        self.assertLessEqual(modal_box['x'] + modal_box['width'], 1366 + 1)
                        self.assertLessEqual(modal_box['y'] + modal_box['height'], 768 + 1)

                        # Adjust Blend Mode, Opacity, Spread, Size
                        page.select_option('#ogBlend', 'linear_dodge')
                        page.evaluate("""() => {
                            for (const [id, val] of [['ogOpacity', 85], ['ogSpread', 25], ['ogSize', 28]]) {
                                const el = document.getElementById(id);
                                el.value = String(val);
                                el.dispatchEvent(new Event('input', { bubbles: true }));
                            }
                        }""")
                        page.wait_for_timeout(60)

                        # Alt+Click on the bright cyan swatch (x=100, y=600 in image coordinates)
                        art_box = page.locator('#art').bounding_box()
                        click_x = art_box['x'] + (100.0 / 800.0) * art_box['width']
                        click_y = art_box['y'] + (600.0 / 760.0) * art_box['height']
                        page.keyboard.down('Alt')
                        page.mouse.move(click_x, click_y)
                        page.wait_for_timeout(50)
                        page.mouse.click(click_x, click_y)
                        page.keyboard.up('Alt')
                        page.wait_for_timeout(80)

                        og_hex = page.locator('#ogColorHex').text_content().strip().upper()
                        self.assertEqual(og_hex, '#00E0FF')

                        # Live 60fps preview check: .txt-glow is visible with blur filter alongside .txt-stroke & gradient .txt-fill
                        live_fx = page.evaluate(f"""() => {{
                            const b = document.querySelector('.bubble[data-id="{b2.id}"]');
                            const glow = b.querySelector('.txt-glow');
                            const stroke = b.querySelector('.txt-stroke');
                            const fill = b.querySelector('.txt-fill');
                            return {{
                                glowHidden: glow.hidden,
                                glowFilter: glow.style.filter,
                                glowOpacity: glow.style.opacity,
                                glowBlend: glow.style.mixBlendMode,
                                strokeHidden: stroke.hidden,
                                fillBg: fill.style.backgroundImage,
                            }};
                        }}""")
                        self.assertFalse(live_fx['glowHidden'])
                        self.assertIn('blur(', live_fx['glowFilter'])
                        self.assertEqual(live_fx['glowOpacity'], '0.85')
                        self.assertEqual(live_fx['glowBlend'], 'plus-lighter')
                        self.assertFalse(live_fx['strokeHidden'])
                        self.assertIn('gradient(', live_fx['fillBg'])

                        # Commit OK -> saves manhwa_last_fx_outer_glow
                        page.locator('#ogOk').click()
                        page.wait_for_timeout(450)
                        saved_mem = page.evaluate("JSON.parse(localStorage.getItem('manhwa_last_fx_outer_glow') || 'null')")
                        self.assertEqual(saved_mem, {
                            'color': '#00e0ff',
                            'blend_mode': 'linear_dodge',
                            'opacity': 85,
                            'spread': 25,
                            'size': 28,
                        })

                        # 3) Cancel on B03 must NOT overwrite memory or enable Outer Glow
                        page.locator(f'.layer[data-id="{b3.id}"] .layer-main').click()
                        page.wait_for_timeout(80)
                        page.locator('#openOuterGlowBtn').click()
                        page.wait_for_selector('#outerGlowModal.visible')
                        page.evaluate("""() => {
                            const c = document.getElementById('ogColor');
                            c.value = '#112233';
                            c.dispatchEvent(new Event('input', { bubbles: true }));
                        }""")
                        page.locator('#ogCancel').click()
                        page.wait_for_timeout(120)
                        self.assertFalse(page.locator('#outerGlow').is_checked())
                        mem_after_cancel = page.evaluate("JSON.parse(localStorage.getItem('manhwa_last_fx_outer_glow') || 'null')")
                        self.assertEqual(mem_after_cancel['color'], '#00e0ff')

                        # 4) Reload page -> B03 toggling Outer Glow checkbox inherits last saved settings; B01 keeps its own!
                        page.reload(wait_until='networkidle')
                        page.wait_for_selector('.layer-main')
                        page.locator('#views button', has_text='Text').click()
                        page.wait_for_timeout(80)

                        # Check B01 still has its own distinct Outer Glow (#ff2266, multiply, 66%, 15%, 18px)
                        page.locator(f'.layer[data-id="{b1.id}"] .layer-main').click()
                        page.wait_for_timeout(80)
                        page.locator('#openOuterGlowBtn').click()
                        page.wait_for_selector('#outerGlowModal.visible')
                        self.assertEqual(page.locator('#ogColorHex').text_content().strip().upper(), '#FF2266')
                        self.assertEqual(page.locator('#ogBlend').input_value(), 'multiply')
                        self.assertEqual(page.locator('#ogSizeNum').input_value(), '18')
                        page.locator('#ogCancel').click()
                        page.wait_for_timeout(80)

                        # Check B03 inherits last memory when checkbox enabled
                        page.locator(f'.layer[data-id="{b3.id}"] .layer-main').click()
                        page.wait_for_timeout(80)
                        page.locator('#outerGlow').check()
                        page.wait_for_timeout(450)
                        self.assertEqual(page.locator('#inspOuterGlowMeta').text_content().strip(), '28px · 85%')

                        # 5) Undo (Ctrl+Z) disables B03 Outer Glow; Redo (Ctrl+Y) restores it!
                        page.locator('#viewport').click(position={'x': 10, 'y': 10})
                        page.keyboard.press('Control+z')
                        page.wait_for_timeout(350)
                        self.assertFalse(page.locator('#outerGlow').is_checked())

                        page.keyboard.press('Control+y')
                        page.wait_for_timeout(350)
                        self.assertTrue(page.locator('#outerGlow').is_checked())
                        self.assertEqual(page.locator('#inspOuterGlowMeta').text_content().strip(), '28px · 85%')

                        browser.close()

                    # 6) Export real PSD via Photopea Headless and verify live OrGl + FrFX + GrFl on B02!
                    loaded_pages, _ = studio.load(key)
                    out_psd_path = Path(tmp) / 'outer_glow_photopea.psd'
                    rep = ppa.export_psd_photopea(im, loaded_pages[0], out_psd_path, timeout_ms=120_000)
                    self.assertTrue(rep.get('ok'))
                    self.assertTrue(out_psd_path.is_file())

                    psd = PSDImage.open(str(out_psd_path))
                    b2_layer = next(
                        l for l in psd.descendants()
                        if l.kind == 'type' and b2.id in l.name
                    )
                    eff_by_name = {e.name: e for e in b2_layer.effects if e.enabled}
                    self.assertIn('OuterGlow', eff_by_name, f'Missing live OrGl effect! Found: {list(eff_by_name)}')
                    self.assertIn('Stroke', eff_by_name, f'Missing live FrFX effect! Found: {list(eff_by_name)}')
                    self.assertIn('GradientOverlay', eff_by_name, f'Missing live GrFl effect! Found: {list(eff_by_name)}')

                    og_eff = eff_by_name['OuterGlow']
                    self.assertAlmostEqual(og_eff.opacity, 85.0, delta=2.0)
                    self.assertAlmostEqual(og_eff.size, 28.0, delta=2.0)
                    self.assertAlmostEqual(og_eff.choke, 25.0, delta=2.0)

                    # Re-import with psd_import and verify OrGl + FrFX + GrFl all round-trip cleanly!
                    reimp = psd_import.import_psd_file(out_psd_path, Path(tmp) / 'reimp')
                    rb2 = next(b for b in reimp.bubbles if 'บับเบิลแสงใหม่' in b.translation)
                    self.assertTrue(rb2.text_layer['outer_glow']['enabled'])
                    self.assertEqual(rb2.text_layer['outer_glow']['color'], '#00e0ff')
                    self.assertEqual(rb2.text_layer['outer_glow']['blend_mode'], 'linear_dodge')
                    self.assertEqual(rb2.text_layer['outer_glow']['opacity'], 85)
                    self.assertEqual(rb2.text_layer['outer_glow']['spread'], 25)
                    self.assertEqual(rb2.text_layer['outer_glow']['size'], 28)
                    self.assertTrue(rb2.text_layer['stroke']['enabled'])
                    self.assertTrue(rb2.text_layer['gradient']['enabled'])
                finally:
                    server.should_exit = True
                    thread.join(timeout=5)


if __name__ == '__main__':
    unittest.main()
