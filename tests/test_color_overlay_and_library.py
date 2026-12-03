import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from fastapi import HTTPException
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import photopea_export as ppa
import psd_import
import web_api as studio
from manhwa_ocr import Bubble, Page, read_mtp, write_mtp
from text_layout import all_font_choices, layout_text
from text_style_sampler import effects, styled_tile


class ColorOverlayUnitTests(unittest.TestCase):
    def test_effects_color_overlay_defaults_normalization_and_clamping(self):
        default_co = effects()['color_overlay']
        self.assertEqual(default_co, {
            'enabled': False,
            'color': '#ef4444',
            'blend_mode': 'normal',
            'opacity': 100,
        })

        # Legacy layer without color_overlay gets safe disabled defaults
        legacy = effects({'stroke': {'enabled': True, 'color': [0, 0, 0], 'size': 4}})
        self.assertFalse(legacy['color_overlay']['enabled'])
        self.assertEqual(legacy['color_overlay']['color'], '#ef4444')
        self.assertEqual(legacy['color_overlay']['opacity'], 100)

        # Rich payload with RGB list and multiply blend mode
        rich = effects({
            'color_overlay': {
                'enabled': True,
                'color': [34, 197, 94],
                'blend_mode': 'multiply',
                'opacity': 72,
            }
        })['color_overlay']
        self.assertEqual(rich, {
            'enabled': True,
            'color': '#22c55e',
            'blend_mode': 'multiply',
            'opacity': 72,
        })

        # Clamping and invalid blend_mode fallback
        clamped = effects({
            'color_overlay': {
                'enabled': True,
                'color': '#00FF88',
                'blend_mode': 'invalid_mode',
                'opacity': 250,
            }
        })['color_overlay']
        self.assertEqual(clamped['color'], '#00ff88')
        self.assertEqual(clamped['blend_mode'], 'normal')
        self.assertEqual(clamped['opacity'], 100)

        neg = effects({
            'color_overlay': {
                'enabled': True,
                'color': '#123456',
                'blend_mode': 'overlay',
                'opacity': -20,
            }
        })['color_overlay']
        self.assertEqual(neg['opacity'], 0)
        self.assertEqual(neg['blend_mode'], 'overlay')

    def test_styled_tile_color_overlay_stacking_over_gradient_and_all_4_fx(self):
        tile = Image.new('RGBA', (60, 60), (0, 0, 0, 0))
        dr = ImageDraw.Draw(tile)
        dr.rectangle((20, 20, 40, 40), fill=(10, 20, 30, 255))

        # 100% Normal Color Overlay must cover Gradient Overlay completely
        covered = styled_tile(tile, {
            'gradient': {
                'enabled': True,
                'stops': [{'pos': 0, 'color': '#0000FF'}, {'pos': 100, 'color': '#00FF00'}],
                'angle': 90,
                'scale': 100,
                'opacity': 100,
                'reverse': False,
                'style': 'linear',
                'blend_mode': 'normal',
                'align_with_layer': True,
            },
            'color_overlay': {
                'enabled': True,
                'color': '#ef4444',
                'blend_mode': 'normal',
                'opacity': 100,
            },
        })
        center_px = np.asarray(covered)[30, 30]
        self.assertEqual(tuple(int(v) for v in center_px), (239, 68, 68, 255))

        # 50% Normal Color Overlay over solid red/blue gradient blends proportionally
        half = styled_tile(tile, {
            'gradient': {
                'enabled': True,
                'stops': [{'pos': 0, 'color': '#0000FF'}, {'pos': 100, 'color': '#0000FF'}],
                'angle': 90,
                'scale': 100,
                'opacity': 100,
                'reverse': False,
                'style': 'linear',
                'blend_mode': 'normal',
                'align_with_layer': True,
            },
            'color_overlay': {
                'enabled': True,
                'color': '#ff0000',
                'blend_mode': 'normal',
                'opacity': 50,
            },
            'stroke': {'enabled': True, 'color': [255, 255, 255], 'size': 2, 'position': 'outside', 'opacity': 100, 'blend_mode': 'Normal'},
            'outer_glow': {'enabled': True, 'color': '#00e5ff', 'blend_mode': 'screen', 'opacity': 80, 'spread': 15, 'size': 12},
        })
        arr = np.asarray(half)
        cy, cx = half.height // 2, half.width // 2
        px = arr[cy, cx]
        self.assertAlmostEqual(int(px[0]), 128, delta=3)
        self.assertAlmostEqual(int(px[2]), 128, delta=3)
        self.assertEqual(int(px[3]), 255)

    def test_psd_import_extracts_sofi_color_overlay(self):
        fake_eff = SimpleNamespace(
            name='ColorOverlay',
            enabled=True,
            blend_mode=b'Mltp',
            opacity=68.0,
            color={b'Rd  ': 24.0, b'Grn ': 200.0, b'Bl  ': 120.0},
        )
        class _FakeEffects:
            enabled = True
            def __iter__(self):
                return iter([fake_eff])

        fake_layer = SimpleNamespace(
            has_effects=lambda: True,
            effects=_FakeEffects(),
        )
        fx, has_any = psd_import._extract_layer_effects(fake_layer)
        self.assertTrue(has_any)
        self.assertEqual(fx['color_overlay'], {
            'enabled': True,
            'color': '#18c878',
            'blend_mode': 'multiply',
            'opacity': 68,
        })

    def test_contracts_for_color_overlay_and_library(self):
        root = Path(__file__).resolve().parent.parent
        jsx = (root / 'text_layer_fx.jsx').read_text(encoding='utf-8')
        for token in ('SoFi', 'data.color_overlay', 'coBlendKey', 'coOpct', 'FrFX', 'GrFl', 'OrGl'):
            self.assertIn(token, jsx, f'Missing token in text_layer_fx.jsx: {token}')

        html = (root / 'web' / 'index.html').read_text(encoding='utf-8')
        for token in (
            'id="colorOverlay"',
            'id="openColorOverlayBtn"',
            'id="colorOverlayModal"',
            'id="coBlend"',
            'id="coColor"',
            'id="coOpacity"',
            'data-eyedrop="color_overlay"',
            'id="leftTabBubbles"',
            'id="leftTabLibrary"',
            'id="libFolderSelect"',
            'id="libAddFolderBtn"',
            'id="libSaveStyleBtn"',
            'id="libAddSwatchBtn"',
        ):
            self.assertIn(token, html, f'Missing token in web/index.html: {token}')

        js = (root / 'web' / 'studio.js').read_text(encoding='utf-8')
        for token in (
            "LAST_FX_COLOR_OVERLAY_KEY='manhwa_last_fx_color_overlay'",
            'function normalizeColorOverlay(',
            'function cloneColorOverlay(',
            'function loadLastFxColorOverlay(',
            'function saveLastFxColorOverlay(',
            'function openColorOverlayModal(',
            'function closeColorOverlayModal(',
            'function loadStyleLibrary(',
            'function applyLibraryStyle(',
            'function applyLibrarySwatch(',
            'function buildStyleTooltip(',
            "tile.className='lib-style-tile'",
        ):
            self.assertIn(token, js, f'Missing token in web/studio.js: {token}')
        self.assertNotIn("'กข!'", js, 'Old text preview กข! should be replaced by Color Swatch Tile')

        css = (root / 'web' / 'studio.css').read_text(encoding='utf-8')
        for token in ('.lib-style-tile', 'background:#0b0e15', 'border-radius:6px'):
            self.assertIn(token, css, f'Missing token in web/studio.css: {token}')
        self.assertNotIn('.lib-style-preview>.txt-fill', css)

    def test_sqlite_json_mtp_and_batch_edit_persistence_for_color_overlay(self):
        im = Image.new('RGB', (480, 320), 'white')
        b1 = Bubble(box=[30, 30, 220, 150], text='CO1', translation='ทดสอบซ้อนสีหนึ่ง', score=0.99)
        b2 = Bubble(box=[250, 30, 450, 150], text='CO2', translation='ทดสอบซ้อนสีสอง', score=0.99)
        b1.text_layer = layout_text(im, b1)
        b2.text_layer = layout_text(im, b2)

        co_cfg = {
            'enabled': True,
            'color': '#22c55e',
            'blend_mode': 'overlay',
            'opacity': 78,
        }
        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'store'):
            src = Path(tmp) / '01.png'
            im.save(src)
            studio.save('co_unit', '01.png', [Page(str(src), [b1, b2])], {})
            studio.action('co_unit', 0, 'batch_edit', {
                'items': [
                    {'id': b1.id, 'style': {'color_overlay': co_cfg}},
                    {'id': b2.id, 'style': {'color_overlay': co_cfg}},
                ]
            })

            loaded, _ = studio.load('co_unit')
            self.assertEqual(loaded[0].bubbles[0].text_layer['color_overlay'], co_cfg)
            self.assertEqual(loaded[0].bubbles[1].text_layer['color_overlay'], co_cfg)

            json_dest = Path(tmp) / 'co_project.json'
            studio.save_json_project('co_unit', {'path': str(json_dest)})
            j_pages, _, _, _ = studio._load_json_project_file(json_dest)
            self.assertEqual(j_pages[0].bubbles[0].text_layer['color_overlay'], co_cfg)

            mtp_dest = Path(tmp) / 'co_project.mtp'
            write_mtp(mtp_dest, loaded, {}, threading.Event(), lambda _: None)
            m_pages, _, _ = read_mtp(mtp_dest, threading.Event(), lambda _: None)
            self.assertEqual(m_pages[0].bubbles[0].text_layer['color_overlay'], co_cfg)


class StyleLibraryApiUnitTests(unittest.TestCase):
    def test_library_crud_atomic_persistence_and_preserve_font(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib_file = Path(tmp) / 'ManhwaOCREditor' / 'style_library.json'
            with patch.object(studio, 'STYLE_LIBRARY_PATH', lib_file), \
                 patch.object(studio, 'ROOT', Path(tmp) / 'studio'):
                # Initial empty library
                lib0 = studio.api_get_library()
                self.assertEqual(lib0['folders'], [])
                self.assertEqual(lib0['styles'], [])
                self.assertEqual(lib0['swatches'], [])

                # Create folder
                rf = studio.api_create_library_folder({'name': 'Solo Leveling'})
                fid = rf['folder']['id']
                self.assertTrue(lib_file.is_file())

                # Duplicate folder rejected
                with self.assertRaises(HTTPException) as ctx_dup:
                    studio.api_create_library_folder({'name': 'solo leveling'})
                self.assertEqual(ctx_dup.exception.status_code, 400)

                # Save style without font (fx only)
                rs1 = studio.api_save_library_style({
                    'name': 'เอฟเฟกต์ไฟแดง',
                    'folder_id': fid,
                    'include_fx': True,
                    'include_font': False,
                    'include_frame_type': False,
                    'color': [255, 255, 255],
                    'color_overlay': {'enabled': True, 'color': '#ef4444', 'blend_mode': 'normal', 'opacity': 90},
                    'stroke': {'enabled': True, 'color': [0, 0, 0], 'size': 4, 'position': 'outside', 'opacity': 100, 'blend_mode': 'Normal'},
                    'font_choice': 'IgnoredFont',
                    'frame_type': 'shout',
                })
                st1 = rs1['style']
                self.assertTrue(st1['include_fx'])
                self.assertFalse(st1['include_font'])
                self.assertEqual(st1['font_choice'], '')
                self.assertEqual(st1['frame_type'], '')
                self.assertEqual(st1['color_overlay']['color'], '#ef4444')

                # Save style creating a new folder inline + include font + frame_type
                rs2 = studio.api_save_library_style({
                    'name': 'ตะโกนครบชุด',
                    'new_folder_name': 'ORV',
                    'include_fx': True,
                    'include_font': True,
                    'include_frame_type': True,
                    'color': [255, 230, 0],
                    'font_choice': 'FC Iconic',
                    'frame_type': 'shout',
                })
                st2 = rs2['style']
                self.assertEqual(st2['font_choice'], 'FC Iconic')
                self.assertEqual(st2['frame_type'], 'shout')
                self.assertEqual(len(rs2['library']['folders']), 2)

                # Add & dedupe swatches, then delete swatch via query & JSON body
                rsw1 = studio.api_add_library_swatch({'color': '#38BDF8', 'folder_id': fid})
                self.assertFalse(rsw1['duplicate'])
                sw_id = rsw1['swatch']['id']

                rsw_dup = studio.api_add_library_swatch({'color': '#38bdf8', 'folder_id': fid})
                self.assertTrue(rsw_dup['duplicate'])
                self.assertEqual(len(rsw_dup['library']['swatches']), 1)

                rsw_del = studio.api_delete_library_swatch(id=sw_id, d=None)
                self.assertEqual(rsw_del['library']['swatches'], [])

                rsw2 = studio.api_add_library_swatch({'color': '#A855F7', 'folder_id': fid})
                self.assertEqual(len(rsw2['library']['swatches']), 1)
                rsw_del2 = studio.api_delete_library_swatch(d={'color': '#a855f7', 'folder_id': fid})
                self.assertEqual(rsw_del2['library']['swatches'], [])

                # Delete style & folder
                rdel_s = studio.api_delete_library_style(st1['id'])
                self.assertEqual(len(rdel_s['library']['styles']), 1)
                rdel_f = studio.api_delete_library_folder(fid)
                self.assertEqual(len(rdel_f['library']['folders']), 1)

                # Verify preserve_font flag in text_update keeps original font when frame_type changes
                fonts = all_font_choices()
                if len(fonts) >= 2:
                    im = Image.new('RGB', (400, 300), 'white')
                    img_p = Path(tmp) / 'p1.png'
                    im.save(img_p)
                    b = Bubble(box=[30, 30, 360, 200], text='HI', translation='สวัสดีครับ', score=0.99, font_choice=fonts[-1])
                    b.text_layer = layout_text(im, b, font_choice=fonts[-1])
                    studio.save('pf_test', 'p1.png', [Page(str(img_p), [b])], {})
                    studio.action('pf_test', 0, 'edit', {
                        'id': b.id,
                        'frame_type': 'shout',
                        'preserve_font': True,
                    })
                    reloaded, _ = studio.load('pf_test')
                    self.assertEqual(reloaded[0].bubbles[0].frame_type, 'shout')
                    self.assertEqual(reloaded[0].bubbles[0].font_choice, fonts[-1])


@unittest.skipUnless(os.getenv('TEST_STUDIO_BROWSER') == '1', 'requires Chromium and Photopea')
class ColorOverlayAndLibraryBrowserTests(unittest.TestCase):
    def test_color_overlay_60fps_eyedropper_memory_undo_photopea_psd_and_style_library(self):
        import uvicorn
        from playwright.sync_api import sync_playwright
        from psd_tools import PSDImage

        fonts = all_font_choices()
        font_a = fonts[0]
        font_b = fonts[1] if len(fonts) > 1 else fonts[0]
        font_c = fonts[2] if len(fonts) > 2 else font_b

        with tempfile.TemporaryDirectory() as tmp:
            lib_file = Path(tmp) / 'ManhwaOCREditor' / 'style_library.json'
            with patch.object(studio, 'ROOT', Path(tmp) / 'studio'), \
                 patch.object(studio, 'STYLE_LIBRARY_PATH', lib_file):
                im = Image.new('RGB', (800, 760), '#111827')
                dr = ImageDraw.Draw(im)
                # Bright vivid green swatch on canvas for Alt+Click Eyedropper test
                dr.rectangle((20, 520, 180, 680), fill=(32, 224, 96))  # #20E060
                boxes = [
                    [40, 40, 360, 180],
                    [420, 40, 760, 180],
                    [40, 230, 360, 370],
                    [420, 230, 760, 370],
                ]
                for bx in boxes:
                    dr.rounded_rectangle(bx, radius=18, fill='#1e293b', outline='#e2e8f0', width=3)
                img_path = Path(tmp) / 'co_lib_page.png'
                im.save(img_path)

                b1 = Bubble(box=boxes[0], text='B1', translation='บับเบิลเก่าซ้อนสี', score=0.99, font_choice=font_a, frame_type='normal')
                b2 = Bubble(box=boxes[1], text='B2', translation='ซ้อนสีครบสี่เอฟเฟกต์', score=0.99, font_choice=font_a, frame_type='shout')
                b3 = Bubble(box=boxes[2], text='B3', translation='ทดสอบคงฟอนต์เดิม', score=0.99, font_choice=font_b, frame_type='thought')
                b4 = Bubble(box=boxes[3], text='B4', translation='ทดสอบมัลติซีเลกต์', score=0.99, font_choice=font_c, frame_type='narration')
                for b in (b1, b2, b3, b4):
                    b.text_layer = layout_text(im, b, font_choice=b.font_choice)
                    b.text_layer['font_size'] = 34

                # B01 already has its own distinct Color Overlay — must NEVER be overwritten!
                b1.text_layer['color_overlay'] = {
                    'enabled': True,
                    'color': '#ff8800',
                    'blend_mode': 'multiply',
                    'opacity': 60,
                }
                b1.text_layer['manual_effects'] = True

                # B02 has Stroke + Gradient Overlay + Outer Glow ready so adding Color Overlay tests ALL 4 simultaneously!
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
                    'start_color': [255, 240, 0],
                    'end_color': [255, 60, 0],
                    'stops': [{'pos': 0, 'color': '#FFF000'}, {'pos': 100, 'color': '#FF3C00'}],
                    'angle': 90,
                    'scale': 100,
                    'opacity': 100,
                    'reverse': False,
                    'style': 'linear',
                    'blend_mode': 'normal',
                    'align_with_layer': True,
                }
                b2.text_layer['outer_glow'] = {
                    'enabled': True,
                    'color': '#00e5ff',
                    'blend_mode': 'screen',
                    'opacity': 80,
                    'spread': 18,
                    'size': 20,
                }
                b2.text_layer['manual_effects'] = True

                key = 'colib1'
                studio.save(key, 'co_lib_page.png', [Page(str(img_path), [b1, b2, b3, b4])], {})

                with socket.socket() as sock:
                    sock.bind(('127.0.0.1', 0))
                    port = sock.getsockname()[1]
                    server = uvicorn.Server(uvicorn.Config(studio.app, log_level='warning'))
                    thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]})
                    thread.start()
                    try:
                        while not server.started:
                            time.sleep(0.02)

                        with sync_playwright() as pw:
                            browser = pw.chromium.launch(headless=True)
                            ctx = browser.new_context(viewport={'width': 1366, 'height': 768})
                            page = ctx.new_page()
                            errors = []
                            page.on('pageerror', lambda err: errors.append(str(err)))

                            page.goto(f'http://127.0.0.1:{port}/', wait_until='networkidle')
                            page.evaluate(f"localStorage.clear(); localStorage.setItem('studio-project', {json.dumps(key)})")
                            page.reload(wait_until='networkidle')
                            page.wait_for_selector('.layer-main')
                            page.locator('#views button', has_text='Text').click()
                            page.wait_for_timeout(120)

                            # 1) Responsive check at 1280x720, 1366x768, 1920x1080 for BOTH Color Overlay row and ★ คลังสไตล์ tab!
                            for vw, vh in ((1280, 720), (1366, 768), (1920, 1080)):
                                page.set_viewport_size({'width': vw, 'height': vh})
                                page.wait_for_timeout(80)
                                m_bub = page.evaluate("""() => {
                                    const docOverflow = document.documentElement.scrollWidth > window.innerWidth + 1;
                                    const right = document.getElementById('right');
                                    const row = document.querySelector('.fx-overlay-row');
                                    const left = document.getElementById('left');
                                    const tabs = document.querySelector('.left-tabs');
                                    const rRect = right.getBoundingClientRect();
                                    const rowRect = row.getBoundingClientRect();
                                    const lRect = left.getBoundingClientRect();
                                    const tRect = tabs.getBoundingClientRect();
                                    return {
                                        docOverflow,
                                        rowRightOk: rowRect.right <= rRect.right + 2,
                                        rowVisible: rowRect.width > 80 && rowRect.height >= 24,
                                        tabsOk: tRect.right <= lRect.right + 2 && tabs.scrollWidth <= tabs.clientWidth + 1,
                                    };
                                }""")
                                self.assertFalse(m_bub['docOverflow'], f'Horizontal overflow at {vw}x{vh}')
                                self.assertTrue(m_bub['rowRightOk'], f'.fx-overlay-row overflowed #right at {vw}x{vh}')
                                self.assertTrue(m_bub['rowVisible'], f'.fx-overlay-row not visible at {vw}x{vh}')
                                self.assertTrue(m_bub['tabsOk'], f'.left-tabs overflowed #left at {vw}x{vh}')

                            page.set_viewport_size({'width': 1366, 'height': 768})
                            page.wait_for_timeout(80)

                            # =====================================================================
                            # PART A: Color Overlay (SoFi) modal, 60fps preview, Alt+Click, memory, Undo/Redo
                            # =====================================================================
                            page.locator(f'.layer[data-id="{b2.id}"] .layer-main').click()
                            page.wait_for_timeout(80)
                            page.locator('#openColorOverlayBtn').click()
                            page.wait_for_selector('#colorOverlayModal.visible')

                            # Adjust Blend Mode = overlay, Opacity = 72%
                            page.select_option('#coBlend', 'overlay')
                            page.evaluate("""() => {
                                const el = document.getElementById('coOpacity');
                                el.value = '72';
                                el.dispatchEvent(new Event('input', { bubbles: true }));
                            }""")
                            page.wait_for_timeout(60)

                            # Alt+Click on the vivid green swatch (x=100, y=600)
                            art_box = page.locator('#art').bounding_box()
                            click_x = art_box['x'] + (100.0 / 800.0) * art_box['width']
                            click_y = art_box['y'] + (600.0 / 760.0) * art_box['height']
                            page.keyboard.down('Alt')
                            page.mouse.move(click_x, click_y)
                            page.wait_for_timeout(50)
                            page.mouse.click(click_x, click_y)
                            page.keyboard.up('Alt')
                            page.wait_for_timeout(80)

                            self.assertEqual(page.locator('#coColorHex').text_content().strip().upper(), '#20E060')

                            # Verify 60fps live preview shows Color Overlay layered on top of Gradient + Stroke + Outer Glow
                            live_co = page.evaluate(f"""() => {{
                                const b = document.querySelector('.bubble[data-id="{b2.id}"]');
                                const fill = b.querySelector('.txt-fill');
                                const stroke = b.querySelector('.txt-stroke');
                                const glow = b.querySelector('.txt-glow');
                                return {{
                                    coColor: fill.dataset.colorOverlay,
                                    coOpct: fill.dataset.colorOverlayOpacity,
                                    coBlend: fill.dataset.colorOverlayBlend,
                                    fillBg: fill.style.backgroundImage,
                                    strokeHidden: stroke.hidden,
                                    glowHidden: glow.hidden,
                                }};
                            }}""")
                            self.assertEqual(live_co['coColor'], '#20e060')
                            self.assertEqual(live_co['coOpct'], '72')
                            self.assertEqual(live_co['coBlend'], 'overlay')
                            self.assertIn('gradient(', live_co['fillBg'])
                            self.assertFalse(live_co['strokeHidden'])
                            self.assertFalse(live_co['glowHidden'])

                            # Commit OK -> persists manhwa_last_fx_color_overlay
                            with page.expect_response(lambda r: '/edit' in r.url and r.ok):
                                page.locator('#coOk').click()
                            page.wait_for_timeout(120)
                            saved_co_mem = page.evaluate("JSON.parse(localStorage.getItem('manhwa_last_fx_color_overlay') || 'null')")
                            self.assertEqual(saved_co_mem, {
                                'color': '#20e060',
                                'blend_mode': 'overlay',
                                'opacity': 72,
                            })

                            # Cancel on B03 must NOT overwrite memory or enable Color Overlay
                            page.locator(f'.layer[data-id="{b3.id}"] .layer-main').click()
                            page.wait_for_timeout(60)
                            page.locator('#openColorOverlayBtn').click()
                            page.wait_for_selector('#colorOverlayModal.visible')
                            page.evaluate("""() => {
                                const c = document.getElementById('coColor');
                                c.value = '#111111';
                                c.dispatchEvent(new Event('input', { bubbles: true }));
                            }""")
                            page.locator('#coCancel').click()
                            page.wait_for_timeout(80)
                            self.assertFalse(page.locator('#colorOverlay').is_checked())
                            mem_after_cancel = page.evaluate("JSON.parse(localStorage.getItem('manhwa_last_fx_color_overlay') || 'null')")
                            self.assertEqual(mem_after_cancel['color'], '#20e060')

                            # Reload -> B01 keeps its own (#ff8800, multiply, 60%), B03 inherits last memory on check + Undo/Redo!
                            page.reload(wait_until='networkidle')
                            page.wait_for_selector('.layer-main')
                            page.locator('#views button', has_text='Text').click()
                            page.wait_for_timeout(80)

                            page.locator(f'.layer[data-id="{b1.id}"] .layer-main').click()
                            page.wait_for_timeout(60)
                            self.assertTrue(page.locator('#colorOverlay').is_checked())
                            self.assertEqual(page.locator('#overlayColor').input_value().lower(), '#ff8800')
                            self.assertEqual(page.locator('#inspColorOverlayMeta').text_content().strip(), '60% · Multiply')

                            page.locator(f'.layer[data-id="{b3.id}"] .layer-main').click()
                            page.wait_for_timeout(60)
                            with page.expect_response(lambda r: '/edit' in r.url and r.ok):
                                page.locator('#colorOverlay').check()
                            self.assertEqual(page.locator('#overlayColor').input_value().lower(), '#20e060')
                            self.assertEqual(page.locator('#inspColorOverlayMeta').text_content().strip(), '72% · Overlay')

                            # Undo (Ctrl+Z) & Redo (Ctrl+Y)
                            page.locator('#viewport').click(position={'x': 10, 'y': 10})
                            with page.expect_response(lambda r: '/edit' in r.url and r.ok):
                                page.keyboard.press('Control+z')
                            page.wait_for_function("() => !document.getElementById('colorOverlay').checked")

                            with page.expect_response(lambda r: '/edit' in r.url and r.ok):
                                page.keyboard.press('Control+y')
                            page.wait_for_function("() => document.getElementById('colorOverlay').checked")
                            # Undo back so B03 is clean before Library tests
                            with page.expect_response(lambda r: '/edit' in r.url and r.ok):
                                page.keyboard.press('Control+z')
                            page.wait_for_function("() => !document.getElementById('colorOverlay').checked")

                            # =====================================================================
                            # PART B: ★ คลังสไตล์ (Library) — Folder, FX-only vs Full style, Multi-Select, Swatches, Reload, Responsive
                            # =====================================================================
                            # Switch to ★ คลังสไตล์ tab
                            page.locator('#leftTabLibrary').click()
                            page.wait_for_selector('#leftPaneLibrary:not([hidden])')

                            # Create series folder "Solo Test"
                            page.locator('#libAddFolderBtn').click()
                            page.wait_for_selector('#libFolderNameInput')
                            page.locator('#libFolderNameInput').fill('Solo Test')
                            with page.expect_response(lambda r: '/api/library/folders' in r.url and r.ok):
                                page.locator('#libFolderCreateConfirm').click()
                            page.wait_for_timeout(100)

                            # Select B02 via canvas bubble (so we stay on Library tab or switch temporarily)
                            page.locator('#leftTabBubbles').click()
                            page.locator(f'.layer[data-id="{b2.id}"] .layer-main').click()
                            page.wait_for_timeout(60)
                            page.locator('#leftTabLibrary').click()
                            page.wait_for_timeout(60)

                            # Save Style #1: FX ONLY (include_font=False, include_frame_type=False)
                            page.locator('#libSaveStyleBtn').click()
                            page.wait_for_selector('#libSaveName')
                            page.locator('#libSaveName').fill('สไตล์ไฟไม่รวมฟอนต์')
                            self.assertTrue(page.locator('#libOptFx').is_checked())
                            self.assertFalse(page.locator('#libOptFont').is_checked())
                            self.assertFalse(page.locator('#libOptFrame').is_checked())
                            with page.expect_response(lambda r: '/api/library/styles' in r.url and r.ok):
                                page.locator('#libSaveConfirm').click()
                            page.wait_for_timeout(100)

                            # Save Style #2: FX + Font + Frame Type
                            page.locator('#libSaveStyleBtn').click()
                            page.wait_for_selector('#libSaveName')
                            page.locator('#libSaveName').fill('สไตล์ครบฟอนต์และกรอบ')
                            page.locator('#libOptFont').check()
                            page.locator('#libOptFrame').check()
                            with page.expect_response(lambda r: '/api/library/styles' in r.url and r.ok):
                                page.locator('#libSaveConfirm').click()
                            page.wait_for_timeout(100)

                            self.assertEqual(page.locator('#libStyleGrid .lib-style-card').count(), 2)

                            # Verify Photoshop-style Color Swatch Tile replaces 'กข!' on saved cards + tooltip shows hex codes
                            swatch_check = page.evaluate("""() => {
                                const cards = Array.from(document.querySelectorAll('#libStyleGrid .lib-style-card'));
                                const c0 = cards[0];
                                const pv = c0.querySelector('.lib-style-preview');
                                const tile = c0.querySelector('.lib-style-tile');
                                const pvStyle = getComputedStyle(pv);
                                const tileStyle = getComputedStyle(tile);

                                // Also verify all 4 Photoshop stacking modes directly via renderStylePreviewBox + buildStyleTooltip
                                const probe = (st) => {
                                    const box = document.createElement('div');
                                    box.className = 'lib-style-preview';
                                    document.body.appendChild(box);
                                    renderStylePreviewBox(box, st);
                                    const t = box.querySelector('.lib-style-tile');
                                    const cs = getComputedStyle(t);
                                    const res = {
                                        text: box.textContent,
                                        fillMode: t.dataset.fillMode,
                                        bgColor: cs.backgroundColor,
                                        bgImage: cs.backgroundImage,
                                        borderWidth: cs.borderTopWidth,
                                        borderColor: cs.borderTopColor,
                                        boxShadow: cs.boxShadow,
                                        animationName: cs.animationName,
                                        tooltip: buildStyleTooltip(st, 'Demo'),
                                    };
                                    box.remove();
                                    return res;
                                };

                                return {
                                    anyOldText: cards.some(c => c.querySelector('.lib-style-preview').textContent.includes('กข!')),
                                    card0PreviewText: pv.textContent.trim(),
                                    card0Title: c0.title,
                                    stageBg: pvStyle.backgroundColor,
                                    stagePad: parseFloat(pvStyle.paddingTop),
                                    tileHeight: tile.getBoundingClientRect().height,
                                    tileRadius: parseFloat(tileStyle.borderTopLeftRadius),
                                    tileFillMode: tile.dataset.fillMode,
                                    tileBgImage: tileStyle.backgroundImage,
                                    tileBorderWidth: tileStyle.borderTopWidth,
                                    tileBorderColor: tileStyle.borderTopColor,
                                    tileBoxShadow: tileStyle.boxShadow,
                                    tileAnim: tileStyle.animationName,
                                    probeCo100: probe({
                                        name: 'CO100',
                                        include_fx: true,
                                        color: [255, 255, 255],
                                        color_overlay: { enabled: true, color: '#ef4444', blend_mode: 'normal', opacity: 100 },
                                        gradient: { enabled: true, stops: [{ pos: 0, color: '#0000FF' }, { pos: 100, color: '#00FF00' }], angle: 90, reverse: false },
                                        stroke: { enabled: true, color: [255, 255, 0], size: 4, opacity: 100 },
                                        outer_glow: { enabled: true, color: '#38bdf8', opacity: 100, spread: 10, size: 12 },
                                    }),
                                    probeGradOnly: probe({
                                        name: 'GradOnly',
                                        include_fx: true,
                                        color: [255, 255, 255],
                                        color_overlay: { enabled: false },
                                        gradient: { enabled: true, stops: [{ pos: 0, color: '#FF0000' }, { pos: 100, color: '#0000FF' }], angle: 45, reverse: true, scale: 100, opacity: 100, style: 'linear', blend_mode: 'normal' },
                                        stroke: { enabled: false },
                                        outer_glow: { enabled: false },
                                    }),
                                    probeSolidOnly: probe({
                                        name: 'SolidOnly',
                                        include_fx: true,
                                        color: [250, 204, 21],
                                        color_overlay: { enabled: false },
                                        gradient: { enabled: false },
                                        stroke: { enabled: false },
                                        outer_glow: { enabled: false },
                                    }),
                                };
                            }""")
                            self.assertFalse(swatch_check['anyOldText'], 'Old กข! preview must not appear')
                            self.assertEqual(swatch_check['card0PreviewText'], '')
                            self.assertEqual(swatch_check['stageBg'], 'rgb(11, 14, 21)')
                            self.assertGreaterEqual(swatch_check['stagePad'], 5.0)
                            self.assertGreaterEqual(swatch_check['tileHeight'], 36.0)
                            self.assertAlmostEqual(swatch_check['tileRadius'], 6.0, delta=0.5)
                            self.assertEqual(swatch_check['tileFillMode'], 'color-overlay-gradient')
                            self.assertIn('linear-gradient(', swatch_check['tileBgImage'])
                            self.assertEqual(swatch_check['tileBorderWidth'], '2px')
                            self.assertEqual(swatch_check['tileBorderColor'], 'rgb(15, 23, 42)')
                            self.assertIn('0, 229, 255', swatch_check['tileBoxShadow'])
                            self.assertIn('10px', swatch_check['tileBoxShadow'])
                            self.assertEqual(swatch_check['tileAnim'], 'none')
                            self.assertIn('#20E060', swatch_check['card0Title'])
                            self.assertIn('#FFF000→#FF3C00', swatch_check['card0Title'])
                            self.assertIn('#0F172A', swatch_check['card0Title'])
                            self.assertIn('#00E5FF', swatch_check['card0Title'])

                            # Verify 100% Normal Color Overlay covers Gradient with solid Color Overlay + Stroke + Outer Glow
                            p_co = swatch_check['probeCo100']
                            self.assertEqual(p_co['text'], '')
                            self.assertEqual(p_co['fillMode'], 'color-overlay')
                            self.assertEqual(p_co['bgColor'], 'rgb(239, 68, 68)')
                            self.assertEqual(p_co['bgImage'], 'none')
                            self.assertEqual(p_co['borderWidth'], '2px')
                            self.assertEqual(p_co['borderColor'], 'rgb(255, 255, 0)')
                            self.assertIn('56, 189, 248', p_co['boxShadow'])
                            self.assertEqual(p_co['animationName'], 'none')
                            self.assertIn('#EF4444', p_co['tooltip'])
                            self.assertIn('#FFFF00', p_co['tooltip'])
                            self.assertIn('#38BDF8', p_co['tooltip'])

                            # Verify Gradient-only tile uses linear-gradient with angle & reverse
                            p_gr = swatch_check['probeGradOnly']
                            self.assertEqual(p_gr['fillMode'], 'gradient')
                            self.assertIn('linear-gradient(45deg,', p_gr['bgImage'])
                            self.assertLess(p_gr['bgImage'].index('rgb(0, 0, 255)'), p_gr['bgImage'].index('rgb(255, 0, 0)'))
                            self.assertEqual(p_gr['boxShadow'], 'none')
                            self.assertIn('#0000FF→#FF0000', p_gr['tooltip'])

                            # Verify Solid base text color tile
                            p_so = swatch_check['probeSolidOnly']
                            self.assertEqual(p_so['fillMode'], 'solid')
                            self.assertEqual(p_so['bgColor'], 'rgb(250, 204, 21)')
                            self.assertEqual(p_so['bgImage'], 'none')
                            self.assertEqual(p_so['boxShadow'], 'none')
                            self.assertIn('#FACC15', p_so['tooltip'])

                            # Save a swatch from B02 (Color Overlay #20E060)
                            with page.expect_response(lambda r: '/api/library/swatches' in r.url and r.ok):
                                page.locator('#libAddSwatchBtn').click()
                            page.wait_for_timeout(80)
                            self.assertEqual(page.locator('#libSwatchGrid .lib-swatch-chip').count(), 1)

                            # Check responsive overflow on ★ คลังสไตล์ tab at 1280x720, 1366x768, 1920x1080
                            for vw, vh in ((1280, 720), (1366, 768), (1920, 1080)):
                                page.set_viewport_size({'width': vw, 'height': vh})
                                page.wait_for_timeout(80)
                                m_lib = page.evaluate("""() => {
                                    const left = document.getElementById('left');
                                    const pane = document.getElementById('leftPaneLibrary');
                                    const lRect = left.getBoundingClientRect();
                                    const cards = Array.from(document.querySelectorAll('.lib-style-card'));
                                    return {
                                        docOverflow: document.documentElement.scrollWidth > window.innerWidth + 1,
                                        leftOverflow: left.scrollWidth > left.clientWidth + 1,
                                        paneOverflow: pane.scrollWidth > pane.clientWidth + 1,
                                        cardsFit: cards.every(c => c.getBoundingClientRect().right <= lRect.right + 2),
                                    };
                                }""")
                                self.assertFalse(m_lib['docOverflow'], f'Library doc overflow at {vw}x{vh}')
                                self.assertFalse(m_lib['leftOverflow'], f'Library #left overflow at {vw}x{vh}')
                                self.assertFalse(m_lib['paneOverflow'], f'Library pane overflow at {vw}x{vh}')
                                self.assertTrue(m_lib['cardsFit'], f'Library style cards overflowed at {vw}x{vh}')

                            page.set_viewport_size({'width': 1366, 'height': 768})
                            page.wait_for_timeout(80)

                            # Apply Style #1 (NO FONT) to single bubble B03 -> FX applied, font MUST remain font_b, frame_type MUST remain thought!
                            page.locator('#leftTabBubbles').click()
                            page.locator(f'.layer[data-id="{b3.id}"] .layer-main').click()
                            page.wait_for_timeout(60)
                            page.locator('#leftTabLibrary').click()
                            with page.expect_response(lambda r: '/edit' in r.url and r.ok):
                                page.locator('#libStyleGrid .lib-style-card', has_text='สไตล์ไฟไม่รวมฟอนต์').click()
                            page.wait_for_timeout(120)

                            self.assertTrue(page.locator('#colorOverlay').is_checked())
                            self.assertEqual(page.locator('#overlayColor').input_value().lower(), '#20e060')
                            self.assertEqual(page.locator('#font').input_value(), font_b)
                            self.assertEqual(page.locator('#frame').input_value(), 'thought')

                            # Ctrl+Z reverts B03 in 1 Undo step!
                            page.locator('#viewport').click(position={'x': 10, 'y': 10})
                            with page.expect_response(lambda r: '/batch_edit' in r.url and r.ok):
                                page.keyboard.press('Control+z')
                            page.wait_for_function("() => !document.getElementById('colorOverlay').checked")

                            # Multi-Select (Ctrl+Click B03 + B04) -> Apply Style #1 (NO FONT) -> BOTH get FX, BOTH keep their original fonts!
                            page.locator('#leftTabBubbles').click()
                            page.locator(f'.layer[data-id="{b3.id}"] .layer-main').click()
                            page.locator(f'.layer[data-id="{b4.id}"] .layer-main').click(modifiers=['Control'])
                            page.wait_for_timeout(80)
                            page.locator('#leftTabLibrary').click()
                            with page.expect_response(lambda r: '/batch_edit' in r.url and r.ok):
                                page.locator('#libStyleGrid .lib-style-card', has_text='สไตล์ไฟไม่รวมฟอนต์').click()
                            page.wait_for_timeout(120)

                            loaded_mid, _ = studio.load(key)
                            mb3 = next(x for x in loaded_mid[0].bubbles if x.id == b3.id)
                            mb4 = next(x for x in loaded_mid[0].bubbles if x.id == b4.id)
                            self.assertTrue(mb3.text_layer['color_overlay']['enabled'])
                            self.assertTrue(mb4.text_layer['color_overlay']['enabled'])
                            self.assertEqual(mb3.font_choice, font_b)
                            self.assertEqual(mb4.font_choice, font_c)
                            self.assertEqual(mb3.frame_type, 'thought')
                            self.assertEqual(mb4.frame_type, 'narration')

                            # 1-step Undo reverts BOTH B03 and B04!
                            page.locator('#viewport').click(position={'x': 10, 'y': 10})
                            with page.expect_response(lambda r: '/batch_edit' in r.url and r.ok):
                                page.keyboard.press('Control+z')
                            page.wait_for_timeout(150)
                            loaded_undo, _ = studio.load(key)
                            ub3 = next(x for x in loaded_undo[0].bubbles if x.id == b3.id)
                            ub4 = next(x for x in loaded_undo[0].bubbles if x.id == b4.id)
                            self.assertFalse(ub3.text_layer['color_overlay']['enabled'])
                            self.assertFalse(ub4.text_layer['color_overlay']['enabled'])

                            # Apply Style #2 (WITH FONT + FRAME_TYPE) to B03 -> font becomes font_a, frame_type becomes shout!
                            page.locator('#leftTabBubbles').click()
                            page.locator(f'.layer[data-id="{b3.id}"] .layer-main').click()
                            page.wait_for_timeout(60)
                            page.locator('#leftTabLibrary').click()
                            with page.expect_response(lambda r: '/edit' in r.url and r.ok):
                                page.locator('#libStyleGrid .lib-style-card', has_text='สไตล์ครบฟอนต์และกรอบ').click()
                            page.wait_for_timeout(120)
                            self.assertEqual(page.locator('#font').input_value(), font_a)
                            self.assertEqual(page.locator('#frame').input_value(), 'shout')

                            # Click swatch chip on B04 (plain text color) -> updates text color + supports Ctrl+Z!
                            page.locator('#leftTabBubbles').click()
                            page.locator(f'.layer[data-id="{b4.id}"] .layer-main').click()
                            page.wait_for_timeout(60)
                            page.locator('#leftTabLibrary').click()
                            with page.expect_response(lambda r: '/edit' in r.url and r.ok):
                                page.locator('#libSwatchGrid .lib-swatch-chip').first.click()
                            page.wait_for_timeout(100)
                            self.assertEqual(page.locator('#ink').input_value().lower(), '#20e060')

                            page.locator('#viewport').click(position={'x': 10, 'y': 10})
                            with page.expect_response(lambda r: '/batch_edit' in r.url and r.ok):
                                page.keyboard.press('Control+z')
                            page.wait_for_timeout(120)
                            self.assertNotEqual(page.locator('#ink').input_value().lower(), '#20e060')

                            # Reload page -> ★ คลังสไตล์ loads folder, 2 styles, and 1 swatch persistently!
                            page.reload(wait_until='networkidle')
                            page.wait_for_selector('#leftPaneLibrary:not([hidden])')
                            page.wait_for_function("() => document.querySelectorAll('#libStyleGrid .lib-style-card').length === 2")
                            self.assertEqual(page.locator('#libSwatchGrid .lib-swatch-chip').count(), 1)
                            self.assertTrue(lib_file.is_file())

                            self.assertEqual(errors, [], f'Browser JS errors: {errors}')
                            browser.close()

                        # =====================================================================
                        # PART C: Real Photopea PSD Export -> Verify SoFi + FrFX + GrFl + OrGl with psd-tools + Re-Import!
                        # =====================================================================
                        loaded_pages, _ = studio.load(key)
                        out_psd_path = Path(tmp) / 'color_overlay_4fx_photopea.psd'
                        rep = ppa.export_psd_photopea(im, loaded_pages[0], out_psd_path, timeout_ms=120_000)
                        self.assertTrue(rep.get('ok'))
                        self.assertTrue(out_psd_path.is_file())

                        psd = PSDImage.open(str(out_psd_path))
                        b2_layer = next(
                            l for l in psd.descendants()
                            if l.kind == 'type' and b2.id in l.name
                        )
                        eff_by_name = {e.name: e for e in b2_layer.effects if e.enabled}
                        self.assertIn('ColorOverlay', eff_by_name, f'Missing live SoFi effect! Found: {list(eff_by_name)}')
                        self.assertIn('Stroke', eff_by_name, f'Missing live FrFX effect! Found: {list(eff_by_name)}')
                        self.assertIn('GradientOverlay', eff_by_name, f'Missing live GrFl effect! Found: {list(eff_by_name)}')
                        self.assertIn('OuterGlow', eff_by_name, f'Missing live OrGl effect! Found: {list(eff_by_name)}')

                        co_eff = eff_by_name['ColorOverlay']
                        self.assertAlmostEqual(co_eff.opacity, 72.0, delta=2.0)
                        self.assertEqual(co_eff.blend_mode, b'Ovrl')

                        # Re-import with psd_import and verify all 4 live effects round-trip cleanly!
                        reimp = psd_import.import_psd_file(out_psd_path, Path(tmp) / 'reimp')
                        rb2 = next(b for b in reimp.bubbles if 'ซ้อนสีครบสี่เอฟเฟกต์' in ''.join(b.translation.split()))
                        self.assertTrue(rb2.text_layer['color_overlay']['enabled'])
                        self.assertEqual(rb2.text_layer['color_overlay']['color'], '#20e060')
                        self.assertEqual(rb2.text_layer['color_overlay']['blend_mode'], 'overlay')
                        self.assertEqual(rb2.text_layer['color_overlay']['opacity'], 72)
                        self.assertTrue(rb2.text_layer['stroke']['enabled'])
                        self.assertTrue(rb2.text_layer['gradient']['enabled'])
                        self.assertTrue(rb2.text_layer['outer_glow']['enabled'])
                    finally:
                        server.should_exit = True
                        thread.join(timeout=5)


if __name__ == '__main__':
    unittest.main()
