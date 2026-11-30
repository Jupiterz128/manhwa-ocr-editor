"""Unit and Chromium browser tests for the 6 speed & UX upgrades:
1. Instant mode switching (<50ms UI response) + ImageBitmap cache
2. Ctrl+Click Multi-Select (drag, arrow nudge, font/style/fx, Delete, 1-step Undo)
3. Freehand Remove Tool (KeyJ / Thai '่') without creating bubbles
4. Alt+Drag Deep-Clone Duplicate (preserves all FX, original untouched, no Alt+Wheel/Eyedropper conflict)
5. Diamond Auto-Wrap preservation + 2-lines -> 1-line merge fix
6. Calibrated ~2-3px calmer auto font sizing
"""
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

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import text_layout as tl
import web_api as studio
from manhwa_ocr import Bubble, Page


def _fake_clean_checked(cleaner, reg, method='lama', color=None, cancel=None, reader=None):
    """Fast deterministic clean stub that fills masked area with bright cyan so pixel change is verifiable."""
    w, h = reg.image.size
    repaired = Image.new('RGB', (w, h), '#38bdf8')
    report = {
        'passes': 1,
        'manual_locked': True,
        'remaining': [],
        'verification_error': '',
        'visual_residual_pixels': 0,
        'visual_checked': True,
        'boundary_found': True,
        'needs_review': False,
        'method': method or 'lama',
    }
    return repaired, reg.mask.copy(), (method or 'lama'), report


class SixUpgradesBackendTests(unittest.TestCase):
    def test_frontend_contracts_for_all_upgrades(self):
        html = (ROOT_DIR / 'web' / 'index.html').read_text(encoding='utf-8')
        css = (ROOT_DIR / 'web' / 'studio.css').read_text(encoding='utf-8')
        js = (ROOT_DIR / 'web' / 'studio.js').read_text(encoding='utf-8')

        self.assertIn('data-cmd="freehandClean"', html)
        self.assertIn('คลีนอิสระ <kbd>J</kbd>', html)
        self.assertIn('.t-remove', css)
        self.assertIn('body.alt-dup-ready #overlay .bubble{cursor:copy!important}', css)
        for token in (
            "KeyJ:'freehandClean'",
            "'่':'KeyJ'",
            'bitmapCache',
            'createImageBitmap',
            'enterMaskModeInstant',
            'startFreehandClean',
            'selectedIds',
            'canUseAltDuplicate',
            "drag.kind==='altDuplicate'",
            "drag.kind==='moveGroup'",
            'duplicate_bubbles',
            'delete_bubbles',
            'restore_bubbles',
            'batch_edit',
            'prefer_single_line',
        ):
            self.assertIn(token, js, f'Missing token in studio.js: {token}')

    def test_freehand_remove_tool_cleans_pixels_without_creating_bubble(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp)), \
             patch.object(studio, 'get_cleaner', return_value=object()), \
             patch.object(studio, 'clean_checked', side_effect=_fake_clean_checked):
            im = Image.new('RGB', (400, 400), '#ffffff')
            d = ImageDraw.Draw(im)
            d.rectangle((140, 140, 220, 220), fill='#dc2626')
            src = Path(tmp) / 'page.png'
            im.save(src)

            key = 'fh_test'
            studio.save(key, 'page.png', [Page(str(src), [])], {})

            res_start = studio.action(key, 0, 'mask_start', {'id': studio.FREEHAND_MASK_ID, 'freehand': True})
            self.assertTrue(res_start.get('freehand'))
            self.assertEqual(len(res_start['page']['bubbles']), 0)

            studio.action(key, 0, 'mask_paint', {
                'id': studio.FREEHAND_MASK_ID,
                'freehand': True,
                'points': [[160, 180], [200, 180]],
                'radius': 18,
                'erase': False,
            })

            res_prev = studio.action(key, 0, 'mask_preview', {
                'id': studio.FREEHAND_MASK_ID,
                'freehand': True,
                'method': 'lama',
            })
            self.assertTrue(res_prev['has_preview'])

            res_apply = studio.action(key, 0, 'mask_apply', {
                'id': studio.FREEHAND_MASK_ID,
                'freehand': True,
                'method': 'lama',
            })
            # Must NOT create any bubble or layer!
            self.assertEqual(len(res_apply['page']['bubbles']), 0)
            self.assertTrue(res_apply['page']['clean'])

            pages, _ = studio.load(key)
            self.assertEqual(len(pages[0].bubbles), 0)
            self.assertEqual(len(pages[0].clean_patches), 1)
            self.assertEqual(pages[0].clean_patches[0].get('bubble_id'), '')

            cleaned_im = studio._page_clean_image(pages[0])
            r, g, b = cleaned_im.getpixel((180, 180))
            # Replaced red (#dc2626) with cyan (#38bdf8)
            self.assertGreater(b, 200)
            self.assertLess(r, 100)

    def test_batch_edit_duplicate_delete_and_restore_bubbles(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp)):
            im = Image.new('RGB', (720, 900), '#e5e7eb')
            d = ImageDraw.Draw(im)
            d.ellipse((60, 60, 280, 200), fill='white', outline='black', width=3)
            d.ellipse((360, 60, 580, 200), fill='white', outline='black', width=3)
            src = Path(tmp) / 'p.png'
            im.save(src)

            b1 = Bubble([60, 60, 280, 200], text='HI', translation='สวัสดี')
            b2 = Bubble([360, 60, 580, 200], text='YO', translation='ไงเพื่อน')
            b1.text_layer = tl.layout_text(im, b1)
            b2.text_layer = tl.layout_text(im, b2)
            b1.text_layer['stroke'] = {'enabled': True, 'size': 4, 'color': [255, 0, 128], 'position': 'outside', 'blend_mode': 'Normal', 'opacity': 100}
            b1.text_layer['outer_glow'] = {'enabled': True, 'size': 15, 'spread': 20, 'opacity': 80, 'color': '#22d3ee', 'blend_mode': 'screen'}
            b1.text_layer['manual_effects'] = True
            b1.text_layer['color'] = [255, 51, 102]
            b1.text_layer['alignment'] = 'right'
            b1.text_layer['rotation'] = 12.0

            key = 'batch_test'
            studio.save(key, 'p.png', [Page(str(src), [b1, b2])], {})

            # 1) Batch edit color + font_size on both bubbles at once
            res_batch = studio.action(key, 0, 'batch_edit', {
                'items': [
                    {'id': b1.id, 'color': [10, 20, 30], 'font_size': 30},
                    {'id': b2.id, 'color': [10, 20, 30], 'font_size': 30},
                ]
            })
            self.assertEqual(res_batch['page']['bubbles'][0]['text_layer']['color'], [10, 20, 30])
            self.assertEqual(res_batch['page']['bubbles'][1]['text_layer']['color'], [10, 20, 30])
            self.assertEqual(res_batch['page']['bubbles'][0]['text_layer']['font_size'], 30.0)
            self.assertEqual(res_batch['page']['bubbles'][1]['text_layer']['font_size'], 30.0)

            # 2) Duplicate b1 with offset; original stays untouched and clone preserves all FX
            orig_box = list(res_batch['page']['bubbles'][0]['text_layer']['editor_box'])
            shifted_box = [orig_box[0] + 100, orig_box[1] + 240, orig_box[2] + 100, orig_box[3] + 240]
            res_dup = studio.action(key, 0, 'duplicate_bubbles', {
                'items': [{
                    'source_id': b1.id,
                    'bubble_box': [160, 300, 380, 440],
                    'box': shifted_box,
                }]
            })
            self.assertEqual(len(res_dup['created_ids']), 1)
            self.assertEqual(len(res_dup['page']['bubbles']), 3)
            orig_after = next(x for x in res_dup['page']['bubbles'] if x['id'] == b1.id)
            clone_after = next(x for x in res_dup['page']['bubbles'] if x['id'] == res_dup['created_ids'][0])
            self.assertEqual(orig_after['text_layer']['editor_box'], orig_box)
            self.assertEqual(clone_after['text_layer']['editor_box'], shifted_box)
            self.assertEqual(clone_after['translation'], 'สวัสดี')
            self.assertEqual(clone_after['text_layer']['alignment'], 'right')
            self.assertEqual(clone_after['text_layer']['rotation'], 12.0)
            self.assertTrue(clone_after['text_layer']['stroke']['enabled'])
            self.assertEqual(clone_after['text_layer']['stroke']['color'], [255, 0, 128])
            self.assertTrue(clone_after['text_layer']['outer_glow']['enabled'])
            self.assertEqual(clone_after['text_layer']['outer_glow']['color'], '#22d3ee')

            # 3) Delete multiple bubbles at once, then restore in 1 step
            res_del = studio.action(key, 0, 'delete_bubbles', {'ids': [b1.id, b2.id]})
            self.assertEqual(len(res_del['page']['bubbles']), 1)
            self.assertEqual(len(res_del['deleted']), 2)

            res_restore = studio.action(key, 0, 'restore_bubbles', {'items': res_del['deleted']})
            self.assertEqual(len(res_restore['page']['bubbles']), 3)
            restored_ids = {x['id'] for x in res_restore['page']['bubbles']}
            self.assertIn(b1.id, restored_ids)
            self.assertIn(b2.id, restored_ids)

    @unittest.skipUnless(os.name == 'nt', 'Windows Thai shaping required')
    def test_merge_two_lines_to_one_line_and_preserve_diamond_and_calmer_font_size(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp)):
            im = Image.new('RGB', (760, 1000), '#cfd4dc')
            d = ImageDraw.Draw(im)
            # Wide oval bubble + tall dialogue bubble
            d.ellipse((60, 60, 420, 220), fill='white', outline='black', width=3)
            d.ellipse((60, 280, 320, 520), fill='white', outline='black', width=3)
            d.ellipse((400, 280, 600, 430), fill='white', outline='black', width=3)
            src = Path(tmp) / 'merge.png'
            im.save(src)

            # Case 1: User starts with 2 explicit lines, has manual_position / custom_size, then removes \n -> MUST stay 1 line!
            b_merge = Bubble([60, 60, 420, 220], text='STOP', translation='หยุดก่อน\nฉันมาแล้ว')
            key = 'merge_test'
            studio.save(key, 'merge.png', [Page(str(src), [b_merge])], {})
            studio.action(key, 0, 'edit', {
                'id': b_merge.id,
                'translation': 'หยุดก่อน\nฉันมาแล้ว',
                'box': [60.0, 60.0, 420.0, 220.0],
                'font_size': 26,
            })
            pages, _ = studio.load(key)
            self.assertIn('\n', pages[0].bubbles[0].text_layer['text'])

            # Now user deletes '\n' to merge into 1 line!
            res_one = studio.action(key, 0, 'edit', {
                'id': b_merge.id,
                'translation': 'หยุดก่อน ฉันมาแล้ว',
                'prefer_single_line': True,
            })
            merged_text = res_one['page']['bubbles'][0]['text_layer']['text']
            self.assertNotIn('\n', merged_text, f'Expected 1 line after deleting newline, got {merged_text!r}')
            self.assertEqual(merged_text, 'หยุดก่อน ฉันมาแล้ว')

            # Case 2: Multi-line text still preserves diamond-shaped balanced wrapping
            with patch.dict(os.environ, {'MANHWA_DISABLE_BUBBLE_SEG': '1'}):
                b_multi = Bubble([60, 280, 320, 520], translation='ฉันรอเธอมาตั้งนานแล้วนะ ทำไมเพิ่งมาล่ะ?')
                l_multi = tl.layout_text(im, b_multi)
                lines = l_multi['text'].splitlines()
                self.assertGreaterEqual(len(lines), 2)
                # Auto font size calibrated ~2-3px calmer than previous 41px while still very readable
                self.assertLessEqual(l_multi['font_size'], 40)
                self.assertGreaterEqual(l_multi['font_size'], 28)

                b_short = Bubble([400, 280, 600, 430], translation='มาแล้วเหรอ?')
                l_short = tl.layout_text(im, b_short)
                self.assertEqual(l_short['text'], 'มาแล้วเหรอ?')
                self.assertLessEqual(l_short['font_size'], 42)
                self.assertGreaterEqual(l_short['font_size'], 28)


@unittest.skipUnless(os.getenv('TEST_STUDIO_BROWSER') == '1', 'requires Chromium')
class SixUpgradesBrowserTests(unittest.TestCase):
    def _launch_server(self):
        import uvicorn
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(studio.app, log_level='warning'))
        thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
        thread.start()
        for _ in range(300):
            if server.started:
                break
            time.sleep(0.02)
        self.assertTrue(server.started)
        return sock, server, thread, f'http://127.0.0.1:{port}'

    def test_all_6_ux_upgrades_end_to_end_in_chromium(self):
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(studio, 'ROOT', Path(tmp) / 'studio'), \
             patch.object(studio, 'get_cleaner', return_value=object()), \
             patch.object(studio, 'clean_checked', side_effect=_fake_clean_checked):
            W, H = 760, 960
            im = Image.new('RGB', (W, H), '#e2e8f0')
            d = ImageDraw.Draw(im)
            # Colored swatch in top-right for eyedropper test (#22c55e)
            d.rectangle((620, 40, 720, 140), fill='#22c55e')
            # 3 speech bubbles
            d.ellipse((60, 80, 320, 220), fill='white', outline='#111111', width=3)
            d.ellipse((380, 80, 600, 220), fill='white', outline='#111111', width=3)
            d.ellipse((60, 320, 420, 460), fill='white', outline='#111111', width=3)
            # Stray red SFX mark at bottom for Freehand Remove Tool (J)
            d.rectangle((260, 620, 380, 700), fill='#dc2626')
            img_path = Path(tmp) / 'ux6.png'
            im.save(img_path)

            b1 = Bubble([60, 80, 320, 220], text='ONE', translation='กรอบหนึ่ง')
            b2 = Bubble([380, 80, 600, 220], text='TWO', translation='กรอบสอง')
            b3 = Bubble([60, 320, 420, 460], text='THREE', translation='หยุดก่อน\nฉันมาแล้ว')
            for b in (b1, b2, b3):
                b.text_layer = tl.layout_text(im, b)
                b.text_layer['editor_box'] = [float(v) for v in b.box]
                b.text_layer['manual_position'] = True

            # Give b1 rich FX + color + rotation for Alt+Drag deep-clone test
            b1.text_layer['color'] = [255, 51, 102]
            b1.text_layer['rotation'] = 10.0
            b1.text_layer['alignment'] = 'left'
            b1.text_layer['stroke'] = {'enabled': True, 'size': 4, 'color': [0, 128, 255], 'position': 'outside', 'blend_mode': 'Normal', 'opacity': 100}
            b1.text_layer['gradient'] = {'enabled': True, 'style': 'linear', 'angle': 90, 'scale': 100, 'opacity': 100, 'blend_mode': 'normal', 'reverse': False, 'align_with_layer': True, 'stops': [{'pos': 0, 'color': '#FF0000'}, {'pos': 100, 'color': '#0000FF'}]}
            b1.text_layer['outer_glow'] = {'enabled': True, 'size': 14, 'spread': 15, 'opacity': 80, 'color': '#facc15', 'blend_mode': 'screen'}
            b1.text_layer['manual_effects'] = True

            key = 'ux6job'
            studio.save(key, 'ux6.png', [Page(str(img_path), [b1, b2, b3])], {})

            sock, server, thread, url = self._launch_server()
            try:
                with sync_playwright() as pw:
                    browser = pw.chromium.launch()
                    context = browser.new_context(viewport={'width': 1440, 'height': 900})
                    tab = context.new_page()
                    errors = []
                    tab.on('pageerror', lambda err: errors.append(str(err)))

                    tab.goto(url)
                    tab.wait_for_function("() => document.querySelectorAll('#presetSelect option').length >= 2")
                    tab.evaluate(f"() => project({key!r}, 'ux6.png')")
                    tab.wait_for_function("() => document.querySelectorAll('#overlay .bubble').length === 3")

                    # Switch to Text view + Move mode (V)
                    tab.locator('#views button', has_text='Text').click()
                    tab.keyboard.press('KeyV')
                    tab.wait_for_function("() => move === true")

                    # === TEST 1: Instant M mode (< 50ms even when /mask_start is delayed 600ms!) ===
                    def slow_mask_start(route):
                        time.sleep(0.6)
                        route.continue_()

                    tab.route('**/mask_start', slow_mask_start)
                    t_mask_ms = tab.evaluate(
                        """() => {
                          const t0 = performance.now();
                          document.dispatchEvent(new KeyboardEvent('keydown', {code: 'KeyM', key: 'm', bubbles: true, cancelable: true}));
                          const visible = document.getElementById('cleanPanel').classList.contains('visible');
                          const editing = document.body.classList.contains('mask-editing');
                          const ready = document.getElementById('paint').dataset.ready;
                          return {dt: performance.now() - t0, visible, editing, ready};
                        }"""
                    )
                    self.assertTrue(t_mask_ms['visible'], 'Floating mask bar must open synchronously')
                    self.assertTrue(t_mask_ms['editing'], 'body.mask-editing must activate synchronously')
                    self.assertIn(t_mask_ms['ready'], ('yes', 'loading'), '#paint must be sized and interactive immediately')
                    self.assertLess(t_mask_ms['dt'], 50.0, f'M mode took too long: {t_mask_ms["dt"]:.1f}ms')

                    # Wait briefly for delayed mask_start + mask_alpha cache, exit with Esc, then re-enter M (must hit ImageBitmap cache synchronously!)
                    tab.wait_for_function("() => document.getElementById('paint').dataset.ready === 'yes'", timeout=5000)
                    tab.unroute('**/mask_start')
                    tab.keyboard.press('Escape')
                    tab.wait_for_function("() => !maskEdit")
                    t_mask_cached = tab.evaluate(
                        """() => {
                          const t0 = performance.now();
                          document.dispatchEvent(new KeyboardEvent('keydown', {code: 'KeyM', key: 'm', bubbles: true, cancelable: true}));
                          return {dt: performance.now() - t0, ready: document.getElementById('paint').dataset.ready};
                        }"""
                    )
                    self.assertEqual(t_mask_cached['ready'], 'yes', 'Second M entry must hit in-memory ImageBitmap cache immediately')
                    self.assertLess(t_mask_cached['dt'], 50.0)
                    tab.keyboard.press('Escape')
                    tab.wait_for_function("() => !maskEdit")

                    # === TEST 3: Freehand Remove Tool via Thai key '่' (code: KeyJ) ===
                    t_freehand = tab.evaluate(
                        """() => {
                          const t0 = performance.now();
                          document.dispatchEvent(new KeyboardEvent('keydown', {code: 'KeyJ', key: '่', bubbles: true, cancelable: true}));
                          return {
                            dt: performance.now() - t0,
                            maskEdit,
                            maskFreehand,
                            visible: document.getElementById('cleanPanel').classList.contains('visible'),
                            targetText: document.getElementById('maskTarget').textContent,
                            ready: document.getElementById('paint').dataset.ready === 'yes',
                          };
                        }"""
                    )
                    self.assertLess(t_freehand['dt'], 50.0)
                    self.assertTrue(t_freehand['maskEdit'])
                    self.assertTrue(t_freehand['maskFreehand'])
                    self.assertTrue(t_freehand['visible'])
                    self.assertTrue(t_freehand['ready'])
                    self.assertIn('คลีนอิสระ', t_freehand['targetText'])

                    # Paint freehand stroke over the red SFX area at (280, 650) -> (360, 650)
                    stage_rect = tab.locator('#stage').bounding_box()
                    cur_zoom = tab.evaluate('() => zoom')
                    sx1 = stage_rect['x'] + 280 * cur_zoom
                    sy1 = stage_rect['y'] + 650 * cur_zoom
                    sx2 = stage_rect['x'] + 360 * cur_zoom
                    tab.mouse.move(sx1, sy1)
                    tab.mouse.down()
                    tab.mouse.move(sx2, sy1, steps=6)
                    tab.mouse.up()

                    # Click ตกลง -> should clean with LaMa, return to Text view, and NOT create any new bubble!
                    tab.locator('#cleanPanel [data-cmd="maskApply"]').click()
                    try:
                        tab.wait_for_function("() => !maskEdit && !maskFreehand && view === 'thai'", timeout=8000)
                    except Exception:
                        diag = tab.evaluate(
                            "() => ({maskEdit, maskFreehand, view, busy, notice: document.getElementById('notice')?.textContent, strokes: maskStrokes.length, cleanPanelInert: document.getElementById('cleanPanel')?.inert})"
                        )
                        raise AssertionError(f'maskApply did not exit freehand mode: diag={diag!r} errors={errors!r}')
                    self.assertEqual(tab.locator('#overlay .bubble').count(), 3)

                    # === TEST 2: Multi-Select (Ctrl + Click) move, font, delete + 1-step Undo ===
                    # Ensure Move mode is ON and b1 is selected
                    if not tab.evaluate('() => move'):
                        tab.keyboard.press('KeyV')
                    tab.evaluate(f"() => selectBubble({b1.id!r}, false)")
                    # Ctrl + Click b2 in left Layers list
                    tab.locator(f'#layers .layer[data-id="{b2.id}"] .layer-main').click(modifiers=['Control'])
                    sel_count = tab.locator('#overlay .bubble.selected').count()
                    self.assertEqual(sel_count, 2, 'Both B01 and B02 must be highlighted as selected')

                    # Drag b1 by (+40, +30) -> BOTH b1 and b2 move together!
                    before_pos = tab.evaluate(
                        f"() => [pages[n].bubbles.find(x=>x.id==={b1.id!r}).text_layer.editor_box[0], pages[n].bubbles.find(x=>x.id==={b2.id!r}).text_layer.editor_box[0], pages[n].bubbles.find(x=>x.id==={b3.id!r}).text_layer.editor_box[0]]"
                    )
                    b1_box = tab.locator(f'#overlay .bubble[data-id="{b1.id}"]').bounding_box()
                    mx = b1_box['x'] + b1_box['width'] / 2
                    my = b1_box['y'] + b1_box['height'] / 2
                    tab.mouse.move(mx, my)
                    tab.mouse.down()
                    tab.mouse.move(mx + 40 * cur_zoom, my + 30 * cur_zoom, steps=5)
                    tab.mouse.up()
                    tab.wait_for_timeout(350)

                    after_pos = tab.evaluate(
                        f"() => [pages[n].bubbles.find(x=>x.id==={b1.id!r}).text_layer.editor_box[0], pages[n].bubbles.find(x=>x.id==={b2.id!r}).text_layer.editor_box[0], pages[n].bubbles.find(x=>x.id==={b3.id!r}).text_layer.editor_box[0]]"
                    )
                    self.assertGreater(after_pos[0], before_pos[0] + 25)
                    self.assertGreater(after_pos[1], before_pos[1] + 25)
                    self.assertAlmostEqual(after_pos[2], before_pos[2], delta=1.0)

                    # Ctrl+Z reverts BOTH in 1 Undo step!
                    tab.keyboard.press('Control+KeyZ')
                    tab.wait_for_timeout(350)
                    undone_pos = tab.evaluate(
                        f"() => [pages[n].bubbles.find(x=>x.id==={b1.id!r}).text_layer.editor_box[0], pages[n].bubbles.find(x=>x.id==={b2.id!r}).text_layer.editor_box[0]]"
                    )
                    self.assertAlmostEqual(undone_pos[0], before_pos[0], delta=2.0)
                    self.assertAlmostEqual(undone_pos[1], before_pos[1], delta=2.0)

                    # Change font on multi-selected group (b1 + b2)
                    font_opts = tab.evaluate("() => Array.from(document.querySelectorAll('#font option')).map(o => o.value).filter(Boolean)")
                    alt_font = next((f for f in font_opts if f != tab.evaluate('() => bubble().font_choice')), font_opts[0])
                    tab.locator('#font').select_option(alt_font)
                    tab.wait_for_timeout(350)
                    grp_fonts = tab.evaluate(
                        f"() => [pages[n].bubbles.find(x=>x.id==={b1.id!r}).font_choice, pages[n].bubbles.find(x=>x.id==={b2.id!r}).font_choice]"
                    )
                    self.assertEqual(grp_fonts, [alt_font, alt_font])

                    # Delete both selected bubbles at once, then Ctrl+Z restores both in 1 step!
                    tab.keyboard.press('Delete')
                    tab.wait_for_function("() => document.querySelectorAll('#overlay .bubble').length === 1")
                    tab.keyboard.press('Control+KeyZ')
                    tab.wait_for_function("() => document.querySelectorAll('#overlay .bubble').length === 3")

                    # === TEST 4: Alt+Drag Deep-Clone Duplicate + no conflict with Alt+Wheel or Eyedropper ===
                    tab.evaluate(f"() => selectBubble({b1.id!r}, false)")
                    tab.keyboard.down('Alt')
                    has_copy_cls = tab.evaluate("() => document.body.classList.contains('alt-dup-ready')")
                    bubble_cursor = tab.evaluate(f"() => getComputedStyle(document.querySelector('#overlay .bubble[data-id=\"{b1.id}\"]')).cursor")
                    self.assertTrue(has_copy_cls)
                    self.assertEqual(bubble_cursor, 'copy')

                    orig_b1_rect = tab.evaluate(f"() => [...pages[n].bubbles.find(x=>x.id==={b1.id!r}).text_layer.editor_box]")
                    b1_dom = tab.locator(f'#overlay .bubble[data-id="{b1.id}"]').bounding_box()
                    dx_px = b1_dom['x'] + b1_dom['width'] / 2
                    dy_px = b1_dom['y'] + b1_dom['height'] / 2
                    tab.mouse.move(dx_px, dy_px)
                    tab.mouse.down()
                    tab.mouse.move(dx_px + 70 * cur_zoom, dy_px + 90 * cur_zoom, steps=6)
                    tab.mouse.up()
                    tab.keyboard.up('Alt')

                    tab.wait_for_function("() => document.querySelectorAll('#overlay .bubble').length === 4")
                    dup_check = tab.evaluate(
                        f"""() => {{
                          const orig = pages[n].bubbles.find(x => x.id === {b1.id!r});
                          const cloned = pages[n].bubbles.find(x => x.id === id);
                          return {{
                            origBox: orig.text_layer.editor_box,
                            cloneId: cloned.id,
                            cloneBox: cloned.text_layer.editor_box,
                            cloneTrans: cloned.translation,
                            cloneRot: cloned.text_layer.rotation,
                            cloneStroke: cloned.text_layer.stroke?.enabled,
                            cloneGrad: cloned.text_layer.gradient?.enabled,
                            cloneGlow: cloned.text_layer.outer_glow?.enabled,
                          }};
                        }}"""
                    )
                    self.assertNotEqual(dup_check['cloneId'], b1.id)
                    self.assertAlmostEqual(dup_check['origBox'][0], orig_b1_rect[0], delta=1.5)
                    self.assertAlmostEqual(dup_check['origBox'][1], orig_b1_rect[1], delta=1.5)
                    self.assertGreater(dup_check['cloneBox'][0], orig_b1_rect[0] + 45)
                    self.assertGreater(dup_check['cloneBox'][1], orig_b1_rect[1] + 60)
                    self.assertEqual(dup_check['cloneTrans'], 'กรอบหนึ่ง')
                    self.assertEqual(dup_check['cloneRot'], 10.0)
                    self.assertTrue(dup_check['cloneStroke'])
                    self.assertTrue(dup_check['cloneGrad'])
                    self.assertTrue(dup_check['cloneGlow'])

                    # Ctrl+Z removes duplicated bubble in 1 Undo step!
                    tab.keyboard.press('Control+KeyZ')
                    tab.wait_for_function("() => document.querySelectorAll('#overlay .bubble').length === 3")

                    # Alt+Wheel still zooms cleanly!
                    z_before = tab.evaluate('() => zoom')
                    tab.keyboard.down('Alt')
                    tab.mouse.move(dx_px, dy_px)
                    tab.mouse.wheel(0, -120)
                    tab.keyboard.up('Alt')
                    z_after = tab.evaluate('() => zoom')
                    self.assertGreater(z_after, z_before)

                    # Alt+Click inside Stroke modal still triggers eyedropper (NOT duplicate)!
                    tab.evaluate(f"() => selectBubble({b1.id!r}, false)")
                    tab.locator('#openStrokeBtn').click()
                    tab.wait_for_function("() => strokeModalOpen === true")
                    tab.keyboard.down('Alt')
                    self.assertFalse(tab.evaluate("() => document.body.classList.contains('alt-dup-ready')"))
                    self.assertTrue(tab.evaluate("() => altHeld === true"))
                    st_box = tab.locator('#stage').bounding_box()
                    z_now = tab.evaluate('() => zoom')
                    tab.mouse.click(st_box['x'] + 670 * z_now, st_box['y'] + 90 * z_now)
                    tab.keyboard.up('Alt')
                    tab.wait_for_timeout(150)
                    # Bubble count stayed 3 (no duplicate created) and stroke modal stayed intact
                    self.assertEqual(tab.locator('#overlay .bubble').count(), 3)
                    tab.locator('#smCancel').click()

                    # === TEST 5: Merge 2 lines -> 1 line in #thai textarea ===
                    tab.evaluate(f"() => selectBubble({b3.id!r}, false)")
                    self.assertIn('\n', tab.locator('#thai').input_value())
                    tab.locator('#thai').fill('หยุดก่อน ฉันมาแล้ว')
                    # Wait past 320ms debounce + backend roundtrip
                    tab.wait_for_timeout(700)
                    final_b3_text = tab.evaluate(
                        f"() => pages[n].bubbles.find(x => x.id === {b3.id!r}).text_layer.text"
                    )
                    self.assertEqual(final_b3_text, 'หยุดก่อน ฉันมาแล้ว')
                    self.assertNotIn('\n', final_b3_text)

                    self.assertEqual(errors, [], f'Unexpected JS page errors: {errors}')
                    context.close()
                    browser.close()
            finally:
                server.should_exit = True
                thread.join(10)
                sock.close()


if __name__ == '__main__':
    unittest.main()
