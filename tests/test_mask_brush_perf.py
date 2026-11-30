import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

import web_api as studio
from manhwa_ocr import Bubble, Page
from text_layout import layout_text


ROOT_DIR = Path(__file__).resolve().parent.parent


class MaskBrushPerfStaticTests(unittest.TestCase):
    def test_studio_js_and_css_use_raf_incremental_paint_and_gpu_cursor(self):
        js = (ROOT_DIR / 'web' / 'studio.js').read_text(encoding='utf-8')
        css = (ROOT_DIR / 'web' / 'studio.css').read_text(encoding='utf-8')

        # 1. Incremental rAF painting with round cap/join and source-over / destination-out
        for token in (
            'pendingPoints',
            'scheduleMaskPaintFrame',
            'flushPendingMaskPoints',
            'drawMaskStrokePath',
            "ctx.lineCap='round'",
            "ctx.lineJoin='round'",
            "remove?'destination-out':'source-over'",
            'requestAnimationFrame',
        ):
            self.assertIn(token, js, f'Missing mask painting token: {token}')

        # 2. Vector stroke undo stack (no getImageData snapshot on #paint)
        self.assertIn('maskStrokes', js)
        self.assertIn('replayMaskCanvas', js)
        self.assertIn('restoreLocalMaskDraft', js)
        mask_fn_block = js[js.index('function drawMaskStrokePath'):js.index('function fit(')]
        self.assertNotIn('getImageData', mask_fn_block)
        self.assertNotIn('toDataURL', mask_fn_block)
        self.assertNotIn('toBlob', mask_fn_block)

        # 3. GPU translate3d brush cursor (no cursor.style.left / top updates)
        cursor_block = js[js.index('function syncCursorTransform'):js.index('function preloadOriginalImage')]
        self.assertIn("cursor.style.transform='translate3d('", cursor_block)
        self.assertNotIn('left:', cursor_block)
        self.assertNotIn('top:', cursor_block)
        self.assertNotIn('cursor.style.left', js)
        self.assertNotIn('cursor.style.top', js)

        # 4. [ and ] adjust brush size while in maskEdit mode
        self.assertIn("maskEdit&&!mod&&!e.altKey&&(code==='BracketLeft'||code==='BracketRight')", js)

        # 5. CSS GPU cursor + disable backdrop-filter during mask edit/paint
        self.assertIn('#brushCursor{', css)
        self.assertIn('will-change:transform', css)
        self.assertIn('pointer-events:none', css)
        self.assertIn('body.mask-painting #cleanPanel{backdrop-filter:none', css)

    def test_backend_mask_undo_depth_supports_many_strokes(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp)):
            im = Image.new('RGB', (400, 400), 'white')
            src = Path(tmp) / 'p.png'
            im.save(src)
            b = Bubble([60, 60, 220, 220], text='HELLO', translation='สวัสดี', lines=[{'box': [80, 100, 200, 160]}])
            studio.save('undojob', 'p.png', [Page(str(src), [b])], {})
            studio.action('undojob', 0, 'mask_start', {'id': b.id})
            for i in range(20):
                studio.action('undojob', 0, 'mask_paint', {
                    'id': b.id,
                    'points': [[100 + i * 3, 120], [100 + i * 3, 150]],
                    'radius': 6,
                    'erase': False,
                })
            sess = studio.mask_sessions[('undojob', 0, b.id)]
            self.assertEqual(len(sess['undo']), 20)
            for _ in range(20):
                res = studio.action('undojob', 0, 'mask_undo', {'id': b.id})
                self.assertEqual(res['note'], 'ย้อน Mask แล้ว')
            self.assertEqual(len(sess['undo']), 0)


@unittest.skipUnless(os.getenv('TEST_STUDIO_BROWSER') == '1', 'requires Chromium')
class MaskBrushPerfBrowserTests(unittest.TestCase):
    def test_60pt_mask_paint_erase_undo_preview_apply_on_tall_webtoon_strip(self):
        from playwright.sync_api import sync_playwright
        import uvicorn

        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'studio'):
            # Tall 720x8000 webtoon strip
            W, H = 720, 8000
            im = Image.new('RGB', (W, H), '#e2e8f0')
            d = ImageDraw.Draw(im)
            # Draw distinct vertical bands along the strip
            for y in range(0, H, 1000):
                d.rectangle((0, y, W, y + 8), fill='#94a3b8')
            # Speech bubble near top (y=120..360) with red text patch in center
            d.ellipse((100, 120, 440, 360), fill='white', outline='#111111', width=4)
            d.rectangle((200, 210, 340, 270), fill='#dc2626')
            img_path = Path(tmp) / 'tall_strip.png'
            im.save(img_path)

            b = Bubble(
                box=[100, 120, 440, 360],
                text='BOOM',
                translation='ทดสอบมาสก์',
                lines=[{'box': [200, 210, 340, 270], 'text': 'BOOM'}],
                score=0.98,
            )
            b.text_layer = layout_text(im, b)
            key = 'tallmask'
            studio.save(key, 'tall_strip.png', [Page(str(img_path), [b])], {})

            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
                server = uvicorn.Server(uvicorn.Config(studio.app, log_level='warning'))
                thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]})
                thread.start()
                try:
                    with sync_playwright() as pw:
                        browser = pw.chromium.launch()
                        ctx = browser.new_context(viewport={'width': 1440, 'height': 900})
                        tab = ctx.new_page()
                        tab.add_init_script(f"localStorage.setItem('studio-project','{key}')")
                        tab.goto(f'http://127.0.0.1:{port}')
                        tab.locator('#ink').wait_for()

                        # Zoom to 100% and enter Mask mode (M)
                        tab.locator('#percent').click()
                        tab.keyboard.press('m')
                        tab.locator('#cleanPanel').wait_for(state='visible')
                        tab.wait_for_function("document.querySelector('#paint').dataset.ready==='yes'")

                        # Verify backdrop-filter disabled in mask-editing mode
                        bp_filter = tab.evaluate("getComputedStyle(document.getElementById('cleanPanel')).backdropFilter")
                        self.assertIn(bp_filter, ('none', ''))

                        # Verify [ and ] brush size shortcuts work in Mask mode
                        r0 = int(tab.locator('#radius').input_value())
                        tab.keyboard.press(']')
                        r_inc = int(tab.locator('#radius').input_value())
                        self.assertGreater(r_inc, r0)
                        tab.keyboard.press('[')
                        r_dec = int(tab.locator('#radius').input_value())
                        self.assertEqual(r_dec, r0)

                        # Verify Ctrl+Wheel changes brush size too
                        stage_bb = tab.locator('#stage').bounding_box()
                        tab.mouse.move(stage_bb['x'] + 520, stage_bb['y'] + 240)
                        tab.keyboard.down('Control')
                        tab.mouse.wheel(0, -100)
                        tab.keyboard.up('Control')
                        tab.wait_for_function(f"Number(document.querySelector('#radius').value)>{r0}")
                        tab.locator('#radius').fill('16')
                        tab.locator('#radius').dispatch_event('input')

                        # Verify brush cursor uses GPU transform, not left/top
                        cursor_info = tab.evaluate("""() => {
                          const c = document.getElementById('brushCursor');
                          const cs = getComputedStyle(c);
                          return {
                            inlineLeft: c.style.left,
                            inlineTop: c.style.top,
                            transform: c.style.transform,
                            willChange: cs.willChange,
                            pointerEvents: cs.pointerEvents,
                            hidden: c.hidden
                          };
                        }""")
                        self.assertFalse(cursor_info['hidden'])
                        self.assertEqual(cursor_info['inlineLeft'], '')
                        self.assertEqual(cursor_info['inlineTop'], '')
                        self.assertIn('translate3d(', cursor_info['transform'])
                        self.assertEqual(cursor_info['willChange'], 'transform')
                        self.assertEqual(cursor_info['pointerEvents'], 'none')

                        # Track all API requests during 60-point add-mask drag outside bubble (x: 470..620, y: 240)
                        requests_during_move = []
                        capturing_move = False

                        def on_req(req):
                            if capturing_move and '/api/' in req.url:
                                requests_during_move.append(req.url)

                        tab.on('request', on_req)

                        # 1) 60-point ADD mask drag outside original bubble frame
                        capturing_move = True
                        add_perf = tab.evaluate("""() => new Promise(resolve => {
                          const vp = document.getElementById('viewport');
                          const st = document.getElementById('stage').getBoundingClientRect();
                          const startX = st.left + 470, startY = st.top + 240;

                          const tDown0 = performance.now();
                          vp.dispatchEvent(new PointerEvent('pointerdown', {
                            bubbles: true, cancelable: true, button: 0, buttons: 1,
                            pointerId: 1, clientX: startX, clientY: startY
                          }));
                          const pointerDownMs = performance.now() - tDown0;

                          const frameDeltas = [];
                          const moveHandlerMs = [];
                          let lastFrameTs = 0;
                          let i = 0;
                          const total = 60;

                          function step(ts) {
                            if (lastFrameTs) frameDeltas.push(ts - lastFrameTs);
                            lastFrameTs = ts;
                            const cx = startX + (i / total) * 150;
                            const cy = startY + Math.sin(i * 0.25) * 12;
                            const tm0 = performance.now();
                            vp.dispatchEvent(new PointerEvent('pointermove', {
                              bubbles: true, cancelable: true, button: 0, buttons: 1,
                              pointerId: 1, clientX: cx, clientY: cy
                            }));
                            moveHandlerMs.push(performance.now() - tm0);
                            i++;
                            if (i < total) {
                              requestAnimationFrame(step);
                            } else {
                              // Wait one final rAF so incremental draw completes before checking canvas
                              requestAnimationFrame(() => {
                                const c = document.getElementById('brushCursor');
                                const inlineLeft = c.style.left;
                                const inlineTop = c.style.top;
                                const tr = c.style.transform;
                                const paintCanvas = document.getElementById('paint');
                                const alphaMid = paintCanvas.getContext('2d').getImageData(545, 240, 1, 1).data[3];
                                resolve({ pointerDownMs, frameDeltas, moveHandlerMs, inlineLeft, inlineTop, tr, alphaMid });
                              });
                            }
                          }
                          requestAnimationFrame(step);
                        })""")
                        capturing_move = False

                        # Assert ZERO API requests happened during all 60 pointermoves
                        self.assertEqual(requests_during_move, [], f'Unexpected API calls during pointermove: {requests_during_move}')
                        self.assertEqual(add_perf['inlineLeft'], '')
                        self.assertEqual(add_perf['inlineTop'], '')
                        self.assertIn('translate3d(', add_perf['tr'])
                        # Painted pixel outside bubble frame is visible on #paint immediately
                        self.assertGreater(add_perf['alphaMid'], 0)

                        avg_move_ms = sum(add_perf['moveHandlerMs']) / len(add_perf['moveHandlerMs'])
                        sorted_deltas = sorted(add_perf['frameDeltas'])
                        median_frame_ms = sorted_deltas[len(sorted_deltas) // 2]
                        print(
                            f"[720x8000 Add-Mask 60pt] pointerdown={add_perf['pointerDownMs']:.2f}ms "
                            f"avg_move={avg_move_ms:.3f}ms median_frame={median_frame_ms:.2f}ms",
                            flush=True,
                        )
                        self.assertLess(add_perf['pointerDownMs'], 15.0)
                        self.assertLess(avg_move_ms, 3.0)
                        self.assertLess(median_frame_ms, 35.0)

                        # Release pointer -> MUST fire exactly 1 /mask_paint request
                        with tab.expect_response(lambda r: r.url.endswith('/mask_paint') and r.ok):
                            tab.evaluate("""() => {
                              const vp = document.getElementById('viewport');
                              const st = document.getElementById('stage').getBoundingClientRect();
                              vp.dispatchEvent(new PointerEvent('pointerup', {
                                bubbles: true, cancelable: true, button: 0, buttons: 0,
                                pointerId: 1, clientX: st.left + 620, clientY: st.top + 240
                              }));
                            }""")
                        tab.wait_for_function("strokeWrites.then(()=>true)")

                        # Verify backend region expanded outside bubble and painted mask=255
                        reg = studio.mask_sessions[(key, 0, b.id)]['region']
                        self.assertGreater(reg.box[2], 600)
                        self.assertEqual(int(reg.mask[240 - reg.box[1], 545 - reg.box[0]]), 255)

                        # 2) 60-point ERASE mask drag across the painted strip (x: 520..580, y: 240)
                        tab.locator('#eraser').click()
                        self.assertIn('active', tab.locator('#eraser').get_attribute('class') or '')
                        requests_during_move.clear()
                        capturing_move = True
                        erase_perf = tab.evaluate("""() => new Promise(resolve => {
                          const vp = document.getElementById('viewport');
                          const st = document.getElementById('stage').getBoundingClientRect();
                          const startX = st.left + 520, startY = st.top + 240;
                          vp.dispatchEvent(new PointerEvent('pointerdown', {
                            bubbles: true, cancelable: true, button: 0, buttons: 1,
                            pointerId: 2, clientX: startX, clientY: startY
                          }));
                          let i = 0;
                          const total = 60;
                          function step() {
                            const cx = startX + (i / total) * 60;
                            vp.dispatchEvent(new PointerEvent('pointermove', {
                              bubbles: true, cancelable: true, button: 0, buttons: 1,
                              pointerId: 2, clientX: cx, clientY: startY
                            }));
                            i++;
                            if (i < total) requestAnimationFrame(step);
                            else requestAnimationFrame(() => {
                              const alphaErased = document.getElementById('paint').getContext('2d').getImageData(545, 240, 1, 1).data[3];
                              resolve({ alphaErased });
                            });
                          }
                          requestAnimationFrame(step);
                        })""")
                        capturing_move = False
                        self.assertEqual(requests_during_move, [], f'Unexpected API calls during erase move: {requests_during_move}')
                        self.assertEqual(erase_perf['alphaErased'], 0)

                        with tab.expect_response(lambda r: r.url.endswith('/mask_paint') and r.ok):
                            tab.evaluate("""() => {
                              const vp = document.getElementById('viewport');
                              const st = document.getElementById('stage').getBoundingClientRect();
                              vp.dispatchEvent(new PointerEvent('pointerup', {
                                bubbles: true, cancelable: true, button: 0, buttons: 0,
                                pointerId: 2, clientX: st.left + 580, clientY: st.top + 240
                              }));
                            }""")
                        tab.wait_for_function("strokeWrites.then(()=>true)")
                        reg = studio.mask_sessions[(key, 0, b.id)]['region']
                        self.assertEqual(int(reg.mask[240 - reg.box[1], 545 - reg.box[0]]), 0)

                        # 3) Lightweight Vector Undo: undoing erase restores pixel WITHOUT re-downloading mask_alpha/mask_base
                        img_fetches_during_undo = []
                        tab.on('request', lambda r: img_fetches_during_undo.append(r.url) if '/image/' in r.url else None)
                        with tab.expect_response(lambda r: r.url.endswith('/mask_undo') and r.ok):
                            tab.locator('[data-cmd=maskUndo]').click()
                        tab.wait_for_function("strokeWrites.then(()=>true)")
                        self.assertEqual(img_fetches_during_undo, [], f'Vector undo should not re-fetch full strip PNGs: {img_fetches_during_undo}')
                        alpha_after_undo_erase = tab.locator('#paint').evaluate("e=>e.getContext('2d').getImageData(545,240,1,1).data[3]")
                        self.assertGreater(alpha_after_undo_erase, 0)

                        # Undo again (Ctrl+Z) undoes the add stroke
                        with tab.expect_response(lambda r: r.url.endswith('/mask_undo') and r.ok):
                            tab.keyboard.press('Control+z')
                        tab.wait_for_function("strokeWrites.then(()=>true)")
                        alpha_after_undo_add = tab.locator('#paint').evaluate("e=>e.getContext('2d').getImageData(545,240,1,1).data[3]")
                        self.assertEqual(alpha_after_undo_add, 0)

                        # 4) Paint inside bubble over red text -> Preview -> Apply -> returns to Text view with white cleaned bg
                        tab.locator('#brush').click()
                        tab.locator('#maskOptions details summary').click()
                        tab.locator('#maskMethod').select_option('solid')
                        tab.locator('#solidColor').fill('#ffffff')
                        tab.locator('#radius').fill('32')
                        tab.locator('#radius').dispatch_event('input')
                        st = tab.locator('#stage').bounding_box()
                        tab.mouse.move(st['x'] + 210, st['y'] + 240)
                        tab.mouse.down()
                        tab.mouse.move(st['x'] + 330, st['y'] + 240, steps=6)
                        tab.mouse.up()
                        tab.wait_for_function("strokeWrites.then(()=>true)")

                        # Preview button works
                        with tab.expect_response(lambda r: r.url.endswith('/mask_preview') and r.ok):
                            tab.locator('[data-cmd=maskPreview]').click()
                        tab.locator('#maskToggle').wait_for(state='visible')
                        self.assertIn('view=mask_preview', tab.locator('#art').get_attribute('src') or '')

                        # AI วาดซ่อม button is present and enabled in cleanPanel
                        self.assertTrue(tab.locator('[data-cmd=diffusionRepair]').is_visible())

                        # Apply (ตกลง) exits to Text view with newly cleaned image
                        with tab.expect_response(lambda r: '/image/' in r.url and 'view=thai' in r.url and r.ok):
                            tab.locator('[data-cmd=maskApply]').click()
                        tab.locator('#cleanPanel').wait_for(state='hidden')
                        self.assertEqual(tab.locator('#views button.active').inner_text().strip(), 'Text')
                        tab.wait_for_function("document.getElementById('art').complete && document.getElementById('art').naturalWidth === 720")
                        rgb_clean = tab.evaluate("""() => {
                          const img = document.getElementById('art');
                          const c = document.createElement('canvas');
                          c.width = img.naturalWidth; c.height = img.naturalHeight;
                          const ctx = c.getContext('2d');
                          ctx.drawImage(img, 0, 0);
                          const p = ctx.getImageData(270, 240, 1, 1).data;
                          return [p[0], p[1], p[2]];
                        }""")
                        self.assertGreater(min(rgb_clean), 240, f'Expected cleaned white pixels, got {rgb_clean}')

                        # 5) Escape cancels mask edit cleanly
                        tab.keyboard.press('m')
                        tab.locator('#cleanPanel').wait_for(state='visible')
                        tab.wait_for_function("document.querySelector('#paint').dataset.ready==='yes'")
                        tab.keyboard.press('Escape')
                        tab.locator('#cleanPanel').wait_for(state='hidden')
                        self.assertEqual(tab.locator('#views button.active').inner_text().strip(), 'Text')

                        ctx.close()
                        browser.close()
                finally:
                    server.should_exit = True
                    thread.join(10)


if __name__ == '__main__':
    unittest.main()
