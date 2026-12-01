"""Performance & responsiveness regression tests for Studio 5.0 (Backend + Chromium)."""
import os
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
import manhwa_ocr as core
import web_api as studio


def _fake_clean_checked(cleaner, reg, method='lama', color=None, cancel=None, reader=None):
    out = np.asarray(reg.image.convert('RGB')).copy()
    mask = np.asarray(reg.mask, dtype=np.uint8)
    fill = tuple(int(c) for c in color) if color else (255, 255, 255)
    out[mask > 0] = fill
    return (
        Image.fromarray(out),
        mask,
        method or 'lama',
        {'passes': 1, 'remaining': [], 'verification_error': '', 'visual_checked': True,
         'visual_residual_pixels': 0, 'needs_review': False},
    )


def _build_tall_multipage_project(tdir: Path, n_pages: int = 3, width: int = 720, height: int = 8000):
    imgs = []
    for idx in range(n_pages):
        bg = (242 - idx * 6, 244 - idx * 4, 248)
        im = Image.new('RGB', (width, height), bg)
        d = ImageDraw.Draw(im)
        for y in (160, 1400, 3200, 5600):
            d.ellipse((120, y, 560, y + 260), fill=(255, 255, 255), outline=(15, 15, 15), width=4)
            d.rectangle((220, y + 85, 460, y + 175), fill=(25, 25, 25))
        # Red spot for freehand J-mode cleaning test
        d.rectangle((180, 520, 300, 620), fill=(220, 38, 38))
        p = tdir / f'strip_{idx + 1:02d}.png'
        im.save(p, compress_level=1)
        imgs.append(p)
    pages = []
    for idx, p in enumerate(imgs):
        b1 = core.Bubble(box=[120, 160, 560, 420], text=f'P{idx+1} 자기야...', translation=f'หน้า {idx+1} ที่รัก...')
        b2 = core.Bubble(box=[120, 1400, 560, 1660], text=f'P{idx+1} Hello', translation=f'สวัสดี {idx+1}')
        pages.append(core.Page(path=str(p), bubbles=[b1, b2]))
    return pages


class StudioPerfBackendTests(unittest.TestCase):
    def test_css_and_js_gpu_cache_and_abort_contracts(self):
        root = Path(__file__).resolve().parents[1]
        css = (root / 'web' / 'studio.css').read_text(encoding='utf-8')
        js = (root / 'web' / 'studio.js').read_text(encoding='utf-8')

        # 1. Notice stops animations when hidden/fading, uses opacity-only GPU keyframes, no backdrop-filter blur
        notice_line = next(line for line in css.splitlines() if line.startswith('#notice{'))
        self.assertIn('display:none;', notice_line)
        self.assertNotIn('backdrop-filter', notice_line)
        self.assertIn('#notice.notice-visible{display:flex}', css)
        self.assertIn('#notice.notice-fade-out::before,#notice.notice-hidden::before,#notice:empty::before{animation:none}', css)
        self.assertIn('@keyframes noticeGlowPulse{0%,100%{opacity:.22}50%{opacity:1}}', css)

        # 2. Small bitmapCache (<=3), AbortController cancellation, coalesced mask strokes, immediate loading notice
        self.assertIn('const MAX_BITMAP_CACHE=3;', js)
        self.assertIn('bitmapAbortControllers', js)
        self.assertIn('abortStaleImageFetches', js)
        self.assertIn('pruneBitmapCacheForPage', js)
        self.assertIn('enqueueMaskStroke', js)
        self.assertIn('flushPendingMaskStrokes', js)
        self.assertIn('withTimeout(', js)

    def test_fast_ctrl_s_cached_images_and_batched_strokes_on_720x8000_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            pages = _build_tall_multipage_project(tdir, n_pages=3)
            jpath = tdir / 'tall_project.json'
            key = 'perfjob'
            with patch.object(studio, 'ROOT', tdir / 'studio_root'), \
                 patch.object(studio, 'get_cleaner', return_value=object()), \
                 patch.object(studio, 'clean_checked', side_effect=_fake_clean_checked):
                studio.save(key, 'Tall Strip', pages, {}, json_path=str(jpath))

                # 1. Ctrl+S (/save-json) must complete well under 150ms
                t0 = time.perf_counter()
                saved = studio.save_json_project(key, {'save_as': False})
                save_ms = (time.perf_counter() - t0) * 1000
                self.assertFalse(saved['cancelled'])
                self.assertTrue(jpath.is_file())
                self.assertLess(save_ms, 150.0, f'save_json too slow: {save_ms:.1f}ms')

                # 2. /image/{n} caches encoded PNG on revisit and invalidates on mask_apply
                r1 = studio.image(key, 0, view='thai')
                t0 = time.perf_counter()
                r2 = studio.image(key, 0, view='thai')
                cached_ms = (time.perf_counter() - t0) * 1000
                self.assertEqual(r1.body, r2.body)
                self.assertLess(cached_ms, 30.0, f'cached /image hit too slow: {cached_ms:.1f}ms')

                # 3. Batched strokes on mask_paint + mask_apply updates clean image immediately
                bid = pages[0].bubbles[0].id
                studio.action(key, 0, 'mask_start', {'id': bid, 'session_token': 1})
                studio.action(key, 0, 'mask_paint', {
                    'id': bid,
                    'session_token': 1,
                    'strokes': [
                        {'points': [[240, 260], [320, 260]], 'radius': 24, 'erase': False},
                        {'points': [[320, 260], [400, 260]], 'radius': 24, 'erase': False},
                    ],
                })
                res_apply = studio.action(key, 0, 'mask_apply', {
                    'id': bid, 'method': 'solid', 'color': [255, 255, 255], 'session_token': 1,
                })
                self.assertIn('page', res_apply)
                r3 = studio.image(key, 0, view='thai')
                self.assertNotEqual(r1.body, r3.body)


@unittest.skipUnless(os.getenv('TEST_STUDIO_BROWSER') == '1', 'requires Chromium')
class StudioPerfChromiumTests(unittest.TestCase):
    def test_chromium_720x8000_ctrl_s_mask_m_j_and_rapid_page_switching(self):
        import uvicorn
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            pages = _build_tall_multipage_project(tdir, n_pages=3, width=720, height=8000)
            jpath = tdir / 'browser_tall.json'
            key = 'perfbrowser'

            with patch.object(studio, 'ROOT', tdir / 'studio_root'), \
                 patch.object(studio, 'get_cleaner', return_value=object()), \
                 patch.object(studio, 'clean_checked', side_effect=_fake_clean_checked):
                studio.save(key, 'Tall Browser Test', pages, {}, json_path=str(jpath))

                import socket
                sock = socket.socket()
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
                sock.close()

                config = uvicorn.Config(studio.app, host='127.0.0.1', port=port, log_level='error')
                server = uvicorn.Server(config)
                th = threading.Thread(target=server.run, daemon=True)
                th.start()
                deadline = time.time() + 10
                while not server.started and time.time() < deadline:
                    time.sleep(0.05)

                console_errors = []
                page_errors = []
                timings = {}
                try:
                    with sync_playwright() as p:
                        browser = p.chromium.launch(headless=True)
                        ctx = browser.new_context(viewport={'width': 1366, 'height': 768})
                        tab = ctx.new_page()
                        tab.on('console', lambda m: console_errors.append(m.text) if m.type == 'error' else None)
                        tab.on('pageerror', lambda e: page_errors.append(str(e)))

                        tab.goto(f'http://127.0.0.1:{port}/', wait_until='domcontentloaded')
                        tab.evaluate(f"() => project({key!r}, 'Tall Browser Test')")
                        tab.wait_for_function("() => !!page() && document.getElementById('art')?.complete && document.getElementById('art')?.naturalWidth === 720", timeout=15000)

                        # ----------------------------------------------------------
                        # 1. Ctrl+S timing (< 300ms) + immediate notice
                        # ----------------------------------------------------------
                        t0 = time.perf_counter()
                        with tab.expect_response(lambda r: r.url.endswith('/save-json') and r.ok, timeout=10000):
                            tab.keyboard.press('Control+KeyS')
                        ctrl_s_ms = (time.perf_counter() - t0) * 1000
                        tab.wait_for_function("() => document.getElementById('notice')?.dataset.status === 'success'", timeout=5000)
                        timings['ctrl_s_ms'] = round(ctrl_s_ms, 1)
                        self.assertLess(ctrl_s_ms, 300.0, f'Ctrl+S exceeded 300ms: {ctrl_s_ms:.1f}ms')

                        # ----------------------------------------------------------
                        # 2. Mode M -> paint -> click ตกลง: instant loading notice + clean + return to Text
                        # ----------------------------------------------------------
                        tab.keyboard.press('KeyM')
                        tab.wait_for_function("() => maskEdit === true && maskFreehand === false", timeout=5000)
                        paint_box = tab.locator('#paint').bounding_box()
                        sx = paint_box['x'] + paint_box['width'] * 0.45
                        sy = paint_box['y'] + 120
                        tab.mouse.move(sx, sy)
                        tab.mouse.down()
                        tab.mouse.move(sx + 60, sy + 10, steps=4)
                        tab.mouse.up()

                        t0 = time.perf_counter()
                        with tab.expect_response(lambda r: r.url.endswith('/mask_apply') and r.ok, timeout=10000):
                            tab.locator('[data-cmd="maskApply"]').click()
                            # Loading notice must appear synchronously on click before apply completes!
                        m_apply_ms = (time.perf_counter() - t0) * 1000
                        tab.wait_for_function("() => maskEdit === false && view === 'thai' && !busy", timeout=10000)
                        timings['m_apply_ms'] = round(m_apply_ms, 1)

                        # ----------------------------------------------------------
                        # 3. Mode J (freehand) -> paint -> click ตกลง: instant loading + clean + return to Text
                        # ----------------------------------------------------------
                        tab.keyboard.press('KeyJ')
                        tab.wait_for_function("() => maskEdit === true && maskFreehand === true", timeout=5000)
                        paint_box = tab.locator('#paint').bounding_box()
                        jx = paint_box['x'] + paint_box['width'] * 0.35
                        jy = paint_box['y'] + 220
                        tab.mouse.move(jx, jy)
                        tab.mouse.down()
                        tab.mouse.move(jx + 50, jy + 15, steps=4)
                        tab.mouse.up()

                        t0 = time.perf_counter()
                        with tab.expect_response(lambda r: r.url.endswith('/mask_apply') and r.ok, timeout=10000):
                            tab.locator('[data-cmd="maskApply"]').click()
                        j_apply_ms = (time.perf_counter() - t0) * 1000
                        tab.wait_for_function("() => maskEdit === false && view === 'thai' && !busy", timeout=10000)
                        timings['j_apply_ms'] = round(j_apply_ms, 1)

                        # Verify immediate synchronous loading state in applyMaskEdit()
                        sync_loading = tab.evaluate("""() => {
                          enterMaskModeInstant(true);
                          const origApi = window.api;
                          let sawLoading = false, sawBusy = false;
                          // Kick off applyMaskEdit and synchronously inspect DOM before microtask settles!
                          const p = applyMaskEdit();
                          const box = document.getElementById('notice');
                          sawLoading = box && box.dataset.status === 'loading' && box.classList.contains('notice-loading');
                          sawBusy = !!busy;
                          return p.catch(() => {}).then(() => ({ sawLoading, sawBusy, busyAfter: !!busy }));
                        }""")
                        self.assertTrue(sync_loading['sawLoading'])
                        self.assertTrue(sync_loading['sawBusy'])
                        self.assertFalse(sync_loading['busyAfter'])

                        # ----------------------------------------------------------
                        # 4. Rapidly switch pages 5 times back-and-forth + verify #notice animation stops when hidden
                        # ----------------------------------------------------------
                        switch_times = []
                        for target_idx in (1, 2, 0, 1, 2):
                            t0 = time.perf_counter()
                            tab.evaluate(f"() => selectPage({target_idx})")
                            tab.wait_for_function(
                                f"() => n === {target_idx} && document.getElementById('art')?.complete && document.getElementById('art')?.naturalWidth === 720",
                                timeout=10000,
                            )
                            switch_times.append(round((time.perf_counter() - t0) * 1000, 1))
                        timings['page_switches_ms'] = switch_times

                        cache_size = tab.evaluate("() => bitmapCache.size")
                        self.assertLessEqual(cache_size, 3, f'bitmapCache exceeded 3: {cache_size}')

                        # Hide #notice and verify display:none & animation:none
                        hidden_notice = tab.evaluate("""() => {
                          info('');
                          const box = document.getElementById('notice');
                          const cs = getComputedStyle(box);
                          const bs = getComputedStyle(box, '::before');
                          return {
                            display: cs.display,
                            beforeAnim: bs.animationName,
                            hasHidden: box.classList.contains('notice-hidden'),
                            text: box.textContent
                          };
                        }""")
                        self.assertEqual(hidden_notice['display'], 'none')
                        self.assertEqual(hidden_notice['beforeAnim'], 'none')
                        self.assertTrue(hidden_notice['hasHidden'])
                        self.assertEqual(hidden_notice['text'], '')

                        browser.close()
                finally:
                    server.should_exit = True
                    th.join(timeout=5)

                print('CHROMIUM TIMINGS:', timings, flush=True)
                self.assertEqual(console_errors, [], f'Console errors: {console_errors}')
                self.assertEqual(page_errors, [], f'Page errors: {page_errors}')


if __name__ == '__main__':
    unittest.main()
