import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw

import photoshop_export as pe
import text_layout as tl
import web_api as studio
from manhwa_ocr import Bubble, Page


class BrushToolUnitTests(unittest.TestCase):
    def test_static_ui_contracts_button_replacement_and_inspector_preserved(self):
        root = Path(__file__).resolve().parent.parent / 'web'
        html = (root / 'index.html').read_text(encoding='utf-8')
        css = (root / 'studio.css').read_text(encoding='utf-8')
        js = (root / 'studio.js').read_text(encoding='utf-8')

        # Bottom toolbar replaces RapidOCR with Brush [B]
        tools_slice = html[html.index('class="float tools"'):html.index('</article>')]
        self.assertNotIn('data-cmd="rapidBubble"', tools_slice)
        self.assertIn('class="t-brush"', tools_slice)
        self.assertIn('data-cmd="brushMode"', tools_slice)
        self.assertIn('Brush <kbd>B</kbd>', tools_slice)

        # Inspector (right panel template) MUST STILL keep RapidOCR button intact
        fields_slice = html[html.index('<template id="fields">'):html.index('</template>')]
        self.assertIn('data-cmd="rapidBubble"', fields_slice)
        self.assertIn('RapidOCR ช่องนี้', fields_slice)

        # Compact Floating Brush Bar markup
        bar_slice = html[html.index('id="brushBar"'):html.index('id="textBar"')]
        self.assertIn('id="brushColor"', bar_slice)
        self.assertIn('Alt+คลิก ดูดสี', bar_slice)
        self.assertIn('id="brushSize"', bar_slice)
        self.assertIn('max="200"', bar_slice)
        self.assertIn('Hardness 100%', bar_slice)
        self.assertIn('id="brushUndoBtn"', bar_slice)
        self.assertIn('id="brushDoneBtn"', bar_slice)

        # CSS & JS contracts
        self.assertIn('#brushBar{', css)
        self.assertIn('body.brush-editing #overlay .bubble{pointer-events:none!important;', css)
        self.assertIn("BRUSH_COLOR_KEY='manhwa_brush_color'", js)
        self.assertIn("BRUSH_SIZE_KEY='manhwa_brush_size'", js)
        self.assertIn("KeyB:'brushMode'", js)
        self.assertIn("'ิ':'KeyB'", js)
        self.assertIn("brushMode:['แปรงระบายสี Brush", js)

    def test_backend_brush_stroke_hardness_100_undo_redo_and_psd_roundtrip_no_extra_layers(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'studio'):
            orig_path = Path(tmp) / '01_orig.png'
            clean_path = Path(tmp) / '01_inpaint.png'
            src_psd = Path(tmp) / 'client_ep01.psd'
            src_psd.write_bytes(b'8BPS')  # dummy placeholder for _prepare_job staging

            im = Image.new('RGB', (400, 400), (24, 30, 40))
            im.save(orig_path)
            im.save(clean_path)

            b = Bubble(box=[30, 30, 150, 110], text='Hi', translation='สวัสดี', frame_type='normal')
            b.text_layer = tl.layout_text(im, b)
            p = Page(
                str(orig_path),
                [b],
                clean_path=str(clean_path),
                source_psd_path=str(src_psd),
                inpaint_layer_name='inpaint',
            )
            key = 'brushunit'
            studio.save(key, 'client_ep01.psd', [p], {})

            # 1) Paint a horizontal Hardness 100% stroke in pure #12AB34 (18, 171, 52), diameter=20px
            res = studio.brush_stroke_page(
                key,
                0,
                {
                    'points': [[180, 220], [260, 220]],
                    'size': 20,
                    'color': '#12AB34',
                    'hardness': 100,
                },
            )
            self.assertTrue(res['applied'])
            patch_id = res['patch_id']
            self.assertTrue(patch_id)

            pages1, _ = studio.load(key)
            self.assertEqual(len(pages1[0].bubbles), 1, 'Brush stroke must NOT create any new bubble!')
            self.assertEqual(len(pages1[0].clean_patches), 1)
            self.assertEqual(pages1[0].clean_patches[0].get('bubble_id'), '')
            self.assertEqual(pages1[0].clean_patches[0].get('hardness'), 100)

            arr1 = np.asarray(studio._page_clean_image(pages1[0]))
            # Inside stroke -> exact solid RGB (18, 171, 52)
            self.assertEqual(tuple(int(v) for v in arr1[220, 220]), (18, 171, 52))
            self.assertEqual(tuple(int(v) for v in arr1[220, 180]), (18, 171, 52))
            # Outside stroke radius (10px -> check y=205, 15px away) -> untouched exact background (24, 30, 40)
            self.assertEqual(tuple(int(v) for v in arr1[205, 220]), (24, 30, 40))

            # Verify PSD round-trip job writes directly into inpaint_replace_path with ZERO extra patches/layers
            job_dir = Path(tmp) / 'psd_job'
            job_dir.mkdir()
            job = pe.prepare_job(job_dir, im, pages1[0], include_text=True)
            self.assertEqual(job['inpaint_layer_name'], 'inpaint')
            self.assertTrue(Path(job['inpaint_replace_path']).is_file())
            self.assertEqual(job['patches'], [], 'PSD round-trip must NOT add extra patch layers!')
            self.assertEqual(len(job['texts']), 1, 'PSD round-trip must NOT add extra text layers!')
            inpaint_arr = np.asarray(Image.open(job['inpaint_replace_path']).convert('RGB'))
            self.assertEqual(tuple(int(v) for v in inpaint_arr[220, 220]), (18, 171, 52))

            # 2) Undo stroke -> restores background color cleanly
            u_res = studio.brush_undo_page(key, 0, {'patch_id': patch_id})
            self.assertTrue(u_res['removed'])
            pages2, _ = studio.load(key)
            self.assertEqual(len(pages2[0].clean_patches), 0)
            arr2 = np.asarray(studio._page_clean_image(pages2[0]))
            self.assertEqual(tuple(int(v) for v in arr2[220, 220]), (24, 30, 40))

            # 3) Redo stroke -> restores exact painted pixel
            r_res = studio.brush_redo_page(key, 0, {'patch_id': patch_id})
            self.assertTrue(r_res['restored'])
            pages3, _ = studio.load(key)
            self.assertEqual(len(pages3[0].clean_patches), 1)
            arr3 = np.asarray(studio._page_clean_image(pages3[0]))
            self.assertEqual(tuple(int(v) for v in arr3[220, 220]), (18, 171, 52))


@unittest.skipUnless(os.getenv('TEST_STUDIO_BROWSER') == '1', 'requires Chromium')
class BrushToolBrowserTests(unittest.TestCase):
    def test_brush_mode_shortcuts_alt_eyedropper_60fps_paint_undo_redo_and_responsive(self):
        import uvicorn
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'studio'):
            img_path = Path(tmp) / 'brush_page.png'
            im = Image.new('RGB', (720, 900), (28, 34, 46))
            dr = ImageDraw.Draw(im)
            # Distinct green color swatch at [440, 120, 560, 240] for Alt+Click Eyedropper test
            dr.rectangle((440, 120, 560, 240), fill=(18, 171, 52))
            # Speech bubble on left
            dr.rounded_rectangle((80, 140, 300, 260), radius=18, fill=(255, 255, 255))
            im.save(img_path)

            b = Bubble(box=[80, 140, 300, 260], text='HELLO', translation='ทดสอบแปรงระบายสี', frame_type='normal')
            b.text_layer = tl.layout_text(im, b)
            p = Page(str(img_path), [b], clean_path=str(img_path), source_psd_path=str(Path(tmp) / 'ep.psd'), inpaint_layer_name='inpaint')
            key = 'brushbrowser'
            studio.save(key, 'ep.psd', [p], {})

            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                server = uvicorn.Server(uvicorn.Config(studio.app, log_level='warning'))
                thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]})
                thread.start()
                try:
                    for _ in range(300):
                        if server.started:
                            break
                        time.sleep(0.02)
                    self.assertTrue(server.started)
                    port = sock.getsockname()[1]

                    with sync_playwright() as pw:
                        browser = pw.chromium.launch()
                        ctx = browser.new_context(viewport={'width': 1920, 'height': 1080}, device_scale_factor=1)
                        tab = ctx.new_page()
                        errors = []
                        tab.on('pageerror', lambda err: errors.append(str(err)))
                        tab.add_init_script(f"localStorage.setItem('studio-project', '{key}');")
                        tab.goto(f'http://127.0.0.1:{port}/', wait_until='networkidle')
                        tab.locator('#bid').wait_for(state='visible', timeout=15000)

                        # 1) Verify bottom toolbar has Brush [B] instead of RapidOCR, while right Inspector keeps RapidOCR
                        self.assertEqual(tab.locator('.float.tools [data-cmd=brushMode]').count(), 1)
                        self.assertEqual(tab.locator('.float.tools [data-cmd=rapidBubble]').count(), 0)
                        self.assertEqual(tab.locator('#inspector [data-cmd=rapidBubble]').count(), 1)
                        self.assertFalse(tab.locator('#brushBar').is_visible())

                        # 2) KeyB blocked while typing inside #thai textarea
                        tab.locator('#thai').click()
                        tab.keyboard.press('b')
                        self.assertFalse(tab.locator('#brushBar').is_visible(), 'KeyB must be blocked while editing textarea')
                        tab.locator('#thai').evaluate('e => e.blur()')

                        # 3) Press KeyB -> enters Brush mode; press KeyB again -> exits back to Move (V)
                        tab.keyboard.press('b')
                        tab.locator('#brushBar.visible').wait_for(state='visible', timeout=5000)
                        self.assertEqual(tab.locator('#brushColorHex').text_content(), '#FFFFFF')
                        self.assertEqual(tab.locator('#brushSizeVal').text_content(), '24')
                        self.assertIn('Hardness 100%', tab.locator('#brushBar').inner_text())
                        self.assertEqual(
                            tab.locator('.bubble').first.evaluate('e => getComputedStyle(e).pointerEvents'),
                            'none',
                        )

                        tab.keyboard.press('b')
                        tab.locator('#brushBar').wait_for(state='hidden', timeout=5000)
                        self.assertIn('active', tab.locator('.t-move').get_attribute('class') or '')

                        # 4) Re-enter via Thai key 'ิ' (with empty code fallback)
                        tab.evaluate("() => document.dispatchEvent(new KeyboardEvent('keydown', { key: 'ิ', code: '', bubbles: true }))")
                        tab.locator('#brushBar.visible').wait_for(state='visible', timeout=5000)

                        # 5) Resize with ']' and Ctrl+Wheel -> persists to localStorage
                        tab.keyboard.press(']')
                        self.assertEqual(tab.locator('#brushSizeVal').text_content(), '26')
                        self.assertEqual(tab.evaluate("() => localStorage.getItem('manhwa_brush_size')"), '26')

                        # Reset zoom to 100% so image coordinates map cleanly
                        tab.locator('#percent').click()
                        tab.wait_for_timeout(80)

                        # 6) Alt+Wheel zooms cleanly AND Alt+Click samples real green pixel (#12AB34) into Brush color
                        stage_bb = tab.locator('#stage').bounding_box()
                        swatch_x = stage_bb['x'] + 500
                        swatch_y = stage_bb['y'] + 180
                        tab.mouse.move(swatch_x, swatch_y)
                        tab.keyboard.down('Alt')
                        tab.wait_for_timeout(50)
                        self.assertIn('eyedropper', tab.locator('#viewport').get_attribute('class') or '')
                        self.assertTrue(tab.evaluate("() => document.getElementById('brushCursor').hidden"))
                        # Verify Alt+Wheel still zooms
                        z_before = tab.evaluate("() => document.getElementById('stage').getBoundingClientRect().width")
                        tab.mouse.wheel(0, -120)
                        tab.wait_for_timeout(60)
                        z_after = tab.evaluate("() => document.getElementById('stage').getBoundingClientRect().width")
                        self.assertGreater(z_after, z_before * 1.05, 'Alt+Wheel must still zoom in Brush mode')

                        # Re-compute swatch screen position after zoom and Alt+Click to pick #12AB34
                        stage_bb2 = tab.locator('#stage').bounding_box()
                        z_cur = stage_bb2['width'] / 720.0
                        sx2 = stage_bb2['x'] + 500 * z_cur
                        sy2 = stage_bb2['y'] + 180 * z_cur
                        tab.mouse.move(sx2, sy2)
                        tab.mouse.down()
                        tab.mouse.up()
                        tab.keyboard.up('Alt')
                        tab.wait_for_timeout(80)
                        self.assertEqual(tab.locator('#brushColorHex').text_content(), '#12AB34')
                        self.assertEqual(tab.evaluate("() => localStorage.getItem('manhwa_brush_color')"), '#12AB34')

                        # 7) Paint a 60fps stroke onto the dark region at (200..360, 420) -> persists immediately to clean_patches
                        tab.locator('#percent').click()
                        tab.wait_for_timeout(80)
                        st3 = tab.locator('#stage').bounding_box()
                        bubble_before = tab.locator('.bubble').first.bounding_box()
                        p1x, p1y = st3['x'] + 200, st3['y'] + 420
                        p2x, p2y = st3['x'] + 340, st3['y'] + 420
                        with tab.expect_response(lambda r: '/brush-stroke' in r.url, timeout=5000) as resp_info:
                            tab.mouse.move(p1x, p1y)
                            tab.mouse.down()
                            tab.mouse.move(p2x, p2y, steps=10)
                            tab.mouse.up()
                        self.assertEqual(resp_info.value.status, 200, resp_info.value.text())
                        tab.wait_for_timeout(150)

                        # Verify persisted directly on clean/inpaint with 0 new bubbles and bubble didn't move
                        pages_after, _ = studio.load(key)
                        self.assertEqual(len(pages_after[0].bubbles), 1)
                        self.assertEqual(len(pages_after[0].clean_patches), 1)
                        self.assertEqual(pages_after[0].clean_patches[0].get('bubble_id'), '')
                        arr_painted = np.asarray(studio._page_clean_image(pages_after[0]))
                        self.assertEqual(tuple(int(v) for v in arr_painted[420, 270]), (18, 171, 52))
                        bubble_after = tab.locator('.bubble').first.bounding_box()
                        self.assertAlmostEqual(bubble_after['x'], bubble_before['x'], delta=1.5)

                        # 8) Ctrl+Z Undo removes stroke; Ctrl+Y Redo restores stroke
                        tab.keyboard.press('Control+z')
                        tab.wait_for_function("() => document.getElementById('notice').textContent.includes('Undo:')", timeout=10000)
                        tab.wait_for_timeout(120)
                        pages_undone, _ = studio.load(key)
                        self.assertEqual(len(pages_undone[0].clean_patches), 0)
                        arr_undone = np.asarray(studio._page_clean_image(pages_undone[0]))
                        self.assertEqual(tuple(int(v) for v in arr_undone[420, 270]), (28, 34, 46))

                        tab.keyboard.press('Control+y')
                        tab.wait_for_function("() => document.getElementById('notice').textContent.includes('Redo:')", timeout=10000)
                        tab.wait_for_timeout(120)
                        pages_redone, _ = studio.load(key)
                        self.assertEqual(len(pages_redone[0].clean_patches), 1)
                        arr_redone = np.asarray(studio._page_clean_image(pages_redone[0]))
                        self.assertEqual(tuple(int(v) for v in arr_redone[420, 270]), (18, 171, 52))

                        # 9) Responsive check: Floating Brush Bar + bottom tools never overflow at 1280x720, 1366x768, 1920x1080
                        for vw, vh in ((1280, 720), (1366, 768), (1920, 1080)):
                            tab.set_viewport_size({'width': vw, 'height': vh})
                            tab.wait_for_timeout(90)
                            fit = tab.evaluate(
                                """() => {
                                  const bb = document.getElementById('brushBar').getBoundingClientRect();
                                  const tb = document.querySelector('.float.tools').getBoundingClientRect();
                                  const art = document.querySelector('article').getBoundingClientRect();
                                  const topBar = document.getElementById('topBar').getBoundingClientRect();
                                  return {
                                    bbLeft: bb.left, bbRight: bb.right, bbTop: bb.top, bbBottom: bb.bottom,
                                    artLeft: art.left, artRight: art.right,
                                    tbLeft: tb.left, tbRight: tb.right, tbTop: tb.top,
                                    topBarBottom: topBar.bottom,
                                  };
                                }"""
                            )
                            self.assertGreaterEqual(fit['bbLeft'], fit['artLeft'] - 1, f'{vw}x{vh} brushBar left overflow: {fit}')
                            self.assertLessEqual(fit['bbRight'], fit['artRight'] + 1, f'{vw}x{vh} brushBar right overflow: {fit}')
                            self.assertGreaterEqual(fit['bbTop'], fit['topBarBottom'] - 1, f'{vw}x{vh} brushBar overlaps topBar: {fit}')
                            self.assertLess(fit['bbBottom'], fit['tbTop'], f'{vw}x{vh} brushBar overlaps tools: {fit}')
                            self.assertGreaterEqual(fit['tbLeft'], fit['artLeft'] - 1, f'{vw}x{vh} tools left overflow: {fit}')
                            self.assertLessEqual(fit['tbRight'], fit['artRight'] + 1, f'{vw}x{vh} tools right overflow: {fit}')

                        # 10) Esc exits Brush mode back to Move (V) + Command Palette lists Brush
                        tab.keyboard.press('Escape')
                        tab.locator('#brushBar').wait_for(state='hidden', timeout=5000)
                        self.assertIn('active', tab.locator('.t-move').get_attribute('class') or '')

                        tab.keyboard.press('Control+k')
                        tab.locator('#modal .pal-item').first.wait_for(state='visible')
                        self.assertIn('แปรงระบายสี Brush', tab.locator('#modal').inner_text())
                        tab.locator('#close').click()

                        self.assertEqual(errors, [], f'Unexpected JS page errors: {errors}')
                        ctx.close()
                        browser.close()
                finally:
                    server.should_exit = True
                    thread.join(10)


if __name__ == '__main__':
    unittest.main()
