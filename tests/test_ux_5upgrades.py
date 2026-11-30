"""Unit and Chromium browser tests for the 5 Manhwa OCR Editor 4.0 upgrades:
1. Freehand J tool race-condition fix (0 bubbles, slow mask_start, M->Esc->J, no 'ไม่พบกรอบ')
2. Enter / NumpadEnter confirm in M and J mask modes (+ 'ตกลง Enter' label)
3. Soft Neon Glow Pulse status pill (GPU-accelerated LED dot + outer glow, loading yellow 1.35s / success green 1.6s / error red 1.05s, 6s auto-hide, anti-stacking, never stuck loading, pointer-events:none)
4. Photoshop-style Free Pan / Overscroll unlocking top & bottom edges past viewport center across 1280x720 / 1366x768 / 1920x1080
5. Zero-perceived-delay tool switching (<30ms for V/M/J/C/N/Tab) + idle ImageBitmap clean cache pre-warming
"""
import io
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
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import text_layout as tl
import web_api as studio
from manhwa_ocr import Bubble, Page


def _fake_clean_checked(cleaner, reg, method='lama', color=None, cancel=None, reader=None):
    """Fast deterministic clean stub that fills masked region with cyan (#38bdf8)."""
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


def _fake_diffusion_repair(reg, cleaner, source):
    w, h = reg.image.size
    return Image.new('RGB', (w, h), '#a855f7'), reg.mask.copy()


class FiveUpgradesBackendTests(unittest.TestCase):
    def test_frontend_contracts_for_all_5_upgrades(self):
        html = (ROOT_DIR / 'web' / 'index.html').read_text(encoding='utf-8')
        css = (ROOT_DIR / 'web' / 'studio.css').read_text(encoding='utf-8')
        js = (ROOT_DIR / 'web' / 'studio.js').read_text(encoding='utf-8')

        # 2. Enter confirm label on maskApply button
        self.assertIn('data-cmd="maskApply"', html)
        self.assertIn('ตกลง <kbd>Enter</kbd>', html)

        # 3. Soft Neon Glow Pulse status pill + LED dot + pointer-events: none + 3 states
        for css_token in (
            'pointer-events:none',
            '#notice button,#notice a{pointer-events:auto',
            'border-radius:9999px',
            '#notice.notice-loading',
            '#notice.notice-success',
            '#notice.notice-error',
            '#notice.notice-fade-out',
            '@keyframes noticeGlowPulse',
            '@keyframes noticeLedPulse',
            'animation-duration:1.35s',
            'animation-duration:1.6s',
            'animation-duration:1.05s',
            '#fde68a',
            '#a7f3d0',
            '#fecaca',
            '--overscroll-x',
            '--overscroll-y',
        ):
            self.assertIn(css_token, css, f'Missing CSS token: {css_token}')

        # 1, 2, 3, 4, 5 JS contracts
        for js_token in (
            'maskStartPromise',
            'maskSessionToken',
            "bubble_id:''",
            'function previewMask(',
            'function aiInpaintMask(',
            'STATUS_AUTO_HIDE_MS=6000',
            'function clearLoadingNotice(',
            'clearTimeout(noticeTimer)',
            'updateOverscrollPadding',
            'centerViewport',
            'prewarmPageCleanBitmap',
            'getViewportRect',
            'syncSelectionHandlesOnly',
            'syncOverlayMaskClasses',
        ):
            self.assertIn(js_token, js, f'Missing JS token: {js_token}')

    def test_freehand_mask_routes_never_raise_bubble_not_found_with_zero_bubbles(self):
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(studio, 'ROOT', Path(tmp)), \
             patch.object(studio, 'get_cleaner', return_value=object()), \
             patch.object(studio, 'clean_checked', side_effect=_fake_clean_checked), \
             patch('diffusion_cleaner.repair', side_effect=_fake_diffusion_repair):
            im = Image.new('RGB', (400, 400), '#ffffff')
            d = ImageDraw.Draw(im)
            d.rectangle((140, 140, 240, 240), fill='#dc2626')
            src = Path(tmp) / 'zero.png'
            im.save(src)

            key = 'zero_bubbles_fh'
            studio.save(key, 'zero.png', [Page(str(src), [])], {})
            client = TestClient(studio.app)
            headers = {'x-studio': 'editor'}

            # 1) Call mask_stroke WITHOUT calling mask_start first, with bubble_id="" and freehand=True
            r_stroke = client.post(
                f'/api/{key}/page/0/mask_stroke',
                json={'freehand': True, 'bubble_id': '', 'points': [[160, 190], [220, 190]], 'radius': 20, 'erase': False},
                headers=headers,
            )
            self.assertEqual(r_stroke.status_code, 200, r_stroke.text)

            # 2) Call mask_preview with bubble_id="" (even without freehand flag!)
            r_prev = client.post(
                f'/api/{key}/page/0/mask_preview',
                json={'bubble_id': '', 'method': 'lama'},
                headers=headers,
            )
            self.assertEqual(r_prev.status_code, 200, r_prev.text)
            self.assertTrue(r_prev.json()['has_preview'])

            # 3) Call mask_inpaint with freehand=True, bubble_id=""
            r_inp = client.post(
                f'/api/{key}/page/0/mask_inpaint',
                json={'freehand': True, 'bubble_id': ''},
                headers=headers,
            )
            self.assertEqual(r_inp.status_code, 200, r_inp.text)
            self.assertTrue(r_inp.json()['has_preview'])
            self.assertEqual(r_inp.json()['method'], 'diffusion')

            # 4) Verify image endpoint with empty bid never raises 404
            for view_name in ('mask_base', 'mask_alpha', 'mask_draft', 'mask_preview'):
                r_img = client.get(f'/api/{key}/image/0?view={view_name}&bid=')
                self.assertEqual(r_img.status_code, 200, f'view={view_name} failed: {r_img.text}')

            # 5) Stale mask_cancel from older session_token MUST NOT clear newer freehand session
            r_start = client.post(
                f'/api/{key}/page/0/mask_start',
                json={'freehand': True, 'bubble_id': '', 'session_token': 5},
                headers=headers,
            )
            self.assertEqual(r_start.status_code, 200, r_start.text)
            r_paint = client.post(
                f'/api/{key}/page/0/mask_paint',
                json={'freehand': True, 'bubble_id': '', 'session_token': 5, 'points': [[160, 190], [220, 190]], 'radius': 20, 'erase': False},
                headers=headers,
            )
            self.assertEqual(r_paint.status_code, 200, r_paint.text)
            # Delayed cancel from old token=4 arrives!
            r_stale_cancel = client.post(
                f'/api/{key}/page/0/mask_cancel',
                json={'freehand': True, 'bubble_id': '', 'session_token': 4},
                headers=headers,
            )
            self.assertEqual(r_stale_cancel.status_code, 200, r_stale_cancel.text)
            self.assertTrue(r_stale_cancel.json().get('ignored'))

            # 6) Apply clean with freehand=True, bubble_id="" (even if stale id somehow sent? freehand=True must ignore id!)
            r_apply = client.post(
                f'/api/{key}/page/0/mask_apply',
                json={'id': 'nonexistent_old_id', 'freehand': True, 'bubble_id': '', 'session_token': 5, 'method': 'lama'},
                headers=headers,
            )
            self.assertEqual(r_apply.status_code, 200, r_apply.text)
            self.assertEqual(len(r_apply.json()['page']['bubbles']), 0)
            self.assertTrue(r_apply.json()['page']['clean'])

            pages_after, _ = studio.load(key)
            cleaned = studio._page_clean_image(pages_after[0])
            r, g, b = cleaned.getpixel((190, 190))
            self.assertGreater(b, 200)
            self.assertLess(r, 100)

            # 7) mask_cancel with missing/nonexistent bubble id never raises 404
            r_cancel_missing = client.post(
                f'/api/{key}/page/0/mask_cancel',
                json={'id': 'deleted_bubble_xyz'},
                headers=headers,
            )
            self.assertEqual(r_cancel_missing.status_code, 200, r_cancel_missing.text)


@unittest.skipUnless(os.getenv('TEST_STUDIO_BROWSER') == '1', 'requires Chromium')
class FiveUpgradesBrowserTests(unittest.TestCase):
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

    def test_all_5_upgrades_end_to_end_in_chromium(self):
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(studio, 'ROOT', Path(tmp) / 'studio'), \
             patch.object(studio, 'get_cleaner', return_value=object()), \
             patch.object(studio, 'clean_checked', side_effect=_fake_clean_checked):
            # Page 0: ZERO bubbles with red SFX mark (for freehand J + Enter + slow mask_start test)
            im0 = Image.new('RGB', (720, 1600), '#e2e8f0')
            d0 = ImageDraw.Draw(im0)
            d0.rectangle((220, 220, 380, 320), fill='#dc2626')
            d0.rectangle((0, 0, 720, 40), fill='#0f172a')
            d0.rectangle((0, 1560, 720, 1600), fill='#0f172a')
            p0_path = Path(tmp) / 'zero_bubbles.png'
            im0.save(p0_path)

            # Page 1: 8 bubbles for M->Esc->J race, tool speed <30ms, and overscroll tests
            im1 = Image.new('RGB', (720, 1600), '#e2e8f0')
            d1 = ImageDraw.Draw(im1)
            bubbles1 = []
            for idx in range(8):
                y0 = 60 + idx * 180
                box = [80 if idx % 2 == 0 else 360, y0, 320 if idx % 2 == 0 else 640, y0 + 130]
                d1.ellipse(box, fill='white', outline='#111111', width=3)
                b = Bubble(box, text=f'TXT {idx+1}', translation=f'คำแปลกรอบ {idx+1}')
                b.text_layer = tl.layout_text(im1, b)
                bubbles1.append(b)
            d1.rectangle((240, 280, 360, 360), fill='#dc2626')
            p1_path = Path(tmp) / 'multi_bubbles.png'
            im1.save(p1_path)

            key = 'ux5_browser'
            studio.save(
                key,
                'ux5_project',
                [Page(str(p0_path), []), Page(str(p1_path), bubbles1)],
                {},
            )

            sock, server, thread, base_url = self._launch_server()
            try:
                with sync_playwright() as pw:
                    browser = pw.chromium.launch()
                    ctx = browser.new_context(viewport={'width': 1920, 'height': 1080}, device_scale_factor=1)
                    tab = ctx.new_page()
                    errors = []
                    tab.on('pageerror', lambda err: errors.append(str(err)))
                    tab.add_init_script(f"localStorage.setItem('studio-project','{key}')")
                    tab.goto(base_url)
                    tab.locator('#pages button').first.wait_for(state='visible')
                    tab.wait_for_timeout(120)

                    # =====================================================================
                    # TEST 1 & 2: Freehand J on 0-bubble page + slow mask_start + fast paint + Enter confirm
                    # =====================================================================
                    apply_payloads = []
                    def slow_mask_start(route):
                        time.sleep(0.35)
                        route.continue_()

                    def capture_apply(route):
                        try:
                            apply_payloads.append(route.request.post_data_json)
                        except Exception:
                            pass
                        route.continue_()

                    tab.route('**/mask_start', slow_mask_start)
                    tab.route('**/mask_apply', capture_apply)

                    tab.locator('#percent').click()
                    tab.wait_for_timeout(60)
                    # Press J on 0-bubble page!
                    t_j = tab.evaluate("""() => {
                      const t0 = performance.now();
                      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'j', code: 'KeyJ', bubbles: true }));
                      return {
                        ms: performance.now() - t0,
                        visible: document.getElementById('cleanPanel').classList.contains('visible'),
                        applyText: document.querySelector('[data-cmd="maskApply"]').textContent.trim()
                      };
                    }""")
                    self.assertTrue(t_j['visible'], f'J mode panel did not open immediately: {t_j}')
                    self.assertLess(t_j['ms'], 30.0, f'J mode took {t_j["ms"]:.2f}ms (>30ms)')
                    self.assertIn('ตกลง', t_j['applyText'])
                    self.assertIn('Enter', t_j['applyText'])

                    # Paint rapidly BEFORE slow mask_start completes!
                    stage_bb = tab.locator('#stage').bounding_box()
                    px0 = stage_bb['x'] + 240
                    py0 = stage_bb['y'] + 270
                    tab.mouse.move(px0, py0)
                    tab.mouse.down()
                    tab.mouse.move(px0 + 110, py0, steps=6)
                    tab.mouse.up()

                    # Press Enter IMMEDIATELY to confirm cleaning!
                    tab.keyboard.press('Enter')
                    tab.locator('#cleanPanel').wait_for(state='hidden', timeout=15000)

                    notice_after_j = tab.locator('#notice').inner_text()
                    self.assertNotIn('ไม่พบกรอบ', notice_after_j)
                    self.assertEqual(tab.locator('#notice').get_attribute('data-status'), 'success')
                    self.assertEqual(len(apply_payloads), 1)
                    self.assertTrue(apply_payloads[0].get('freehand'))
                    self.assertEqual(apply_payloads[0].get('bubble_id'), '')

                    # Verify pixels cleaned & still 0 bubbles!
                    pages_now, _ = studio.load(key)
                    self.assertEqual(len(pages_now[0].bubbles), 0)
                    cleaned0 = studio._page_clean_image(pages_now[0])
                    r0, g0, b0 = cleaned0.getpixel((295, 270))
                    self.assertGreater(b0, 200, f'Expected cyan cleaned pixel, got {(r0, g0, b0)}')
                    self.assertLess(r0, 100)

                    # =====================================================================
                    # TEST 1B: Rapid M -> Esc -> J race with delayed mask_cancel & mask_start + NumpadEnter
                    # =====================================================================
                    tab.locator('#pages button').nth(1).click()
                    tab.locator('#bid').wait_for(state='visible')
                    tab.wait_for_timeout(120)

                    def slow_mask_cancel(route):
                        time.sleep(0.4)
                        route.continue_()

                    tab.route('**/mask_cancel', slow_mask_cancel)
                    apply_payloads.clear()

                    tab.locator('#percent').click()
                    tab.wait_for_timeout(50)
                    # Press M -> immediately Esc -> immediately J!
                    tab.keyboard.press('m')
                    tab.wait_for_timeout(15)
                    tab.keyboard.press('Escape')
                    tab.wait_for_timeout(15)
                    tab.keyboard.press('j')
                    tab.locator('#cleanPanel').wait_for(state='visible')

                    st1 = tab.locator('#stage').bounding_box()
                    tab.mouse.move(st1['x'] + 260, st1['y'] + 320)
                    tab.mouse.down()
                    tab.mouse.move(st1['x'] + 340, st1['y'] + 320, steps=6)
                    tab.mouse.up()

                    # Confirm with NumpadEnter!
                    tab.keyboard.press('NumpadEnter')
                    tab.locator('#cleanPanel').wait_for(state='hidden', timeout=15000)

                    notice_after_race = tab.locator('#notice').inner_text()
                    self.assertNotIn('ไม่พบกรอบ', notice_after_race)
                    self.assertEqual(len(apply_payloads), 1)
                    self.assertTrue(apply_payloads[0].get('freehand'))
                    self.assertEqual(apply_payloads[0].get('bubble_id'), '')

                    pages_after_race, _ = studio.load(key)
                    cleaned1 = studio._page_clean_image(pages_after_race[1])
                    r1, g1, b1 = cleaned1.getpixel((300, 320))
                    self.assertGreater(b1, 200, f'Expected cyan cleaned pixel after M->Esc->J race, got {(r1, g1, b1)}')

                    tab.unroute('**/mask_start')
                    tab.unroute('**/mask_cancel')
                    tab.unroute('**/mask_apply')

                    # Verify Enter inside textarea does NOT confirm mask mode
                    tab.keyboard.press('j')
                    tab.locator('#cleanPanel').wait_for(state='visible')
                    tab.locator('#thai').click()
                    tab.keyboard.press('Enter')
                    tab.wait_for_timeout(60)
                    self.assertTrue(tab.locator('#cleanPanel').is_visible(), 'Enter inside textarea should not close mask mode')
                    tab.locator('#thai').blur()
                    tab.keyboard.press('Escape')
                    tab.locator('#cleanPanel').wait_for(state='hidden')

                    # =====================================================================
                    # TEST 3: Soft Neon Glow Pulse + LED dot + 6s Auto-Hide + Anti-Stacking + Never-Stuck Loading
                    # =====================================================================
                    pill_check = tab.evaluate("""async () => {
                      const origSetTimeout = window.setTimeout;
                      const origClearTimeout = window.clearTimeout;
                      const capturedTimers = [];
                      const clearedIds = [];
                      let fakeId = 90000;
                      window.setTimeout = (fn, delay, ...args) => {
                        const tid = ++fakeId;
                        capturedTimers.push({ id: tid, delay, fn });
                        return tid;
                      };
                      window.clearTimeout = (tid) => {
                        if (tid) clearedIds.push(tid);
                        return origClearTimeout(tid);
                      };
                      try {
                        const n = document.getElementById('notice');
                        info('กำลังคลีนอิสระด้วย LaMa…', '', 'loading');
                        const loadingDot = n.querySelector('.notice-dot');
                        const loadingState = {
                          autoHideConst: STATUS_AUTO_HIDE_MS,
                          cls: n.className,
                          status: n.dataset.status,
                          autoHide: n.dataset.autoHideMs || null,
                          pe: getComputedStyle(n).pointerEvents,
                          radius: getComputedStyle(n).borderRadius,
                          glowAnim: getComputedStyle(n, '::before').animationName,
                          glowDur: getComputedStyle(n, '::before').animationDuration,
                          ledAnim: loadingDot ? getComputedStyle(loadingDot).animationName : null,
                          ledDur: loadingDot ? getComputedStyle(loadingDot).animationDuration : null,
                          timersAfterLoading: capturedTimers.length
                        };

                        info('คลีนอิสระเรียบร้อย', 'D:/ManhwaOCR', 'success');
                        const successDot = n.querySelector('.notice-dot');
                        const successBtn = n.querySelector('.btn-reveal');
                        const successTimer = capturedTimers[capturedTimers.length - 1];
                        const successState = {
                          cls: n.className,
                          status: n.dataset.status,
                          autoHide: n.dataset.autoHideMs || null,
                          pe: getComputedStyle(n).pointerEvents,
                          btnPe: successBtn ? getComputedStyle(successBtn).pointerEvents : null,
                          glowAnim: getComputedStyle(n, '::before').animationName,
                          glowDur: getComputedStyle(n, '::before').animationDuration,
                          ledAnim: successDot ? getComputedStyle(successDot).animationName : null,
                          ledDur: successDot ? getComputedStyle(successDot).animationDuration : null,
                          delay: successTimer?.delay
                        };

                        // Replace with error immediately: must cancel previous timer & never stack DOM nodes
                        info('เกิดข้อผิดพลาดจำลอง', '', 'error');
                        const errorDot = n.querySelector('.notice-dot');
                        const errorTimer = capturedTimers[capturedTimers.length - 1];
                        const prevTimerCleared = clearedIds.includes(successTimer.id);
                        // Even if a stale timer callback fires late, it must not clear the newer notice
                        successTimer.fn();
                        const errorState = {
                          cls: n.className,
                          status: n.dataset.status,
                          autoHide: n.dataset.autoHideMs || null,
                          glowAnim: getComputedStyle(n, '::before').animationName,
                          glowDur: getComputedStyle(n, '::before').animationDuration,
                          ledAnim: errorDot ? getComputedStyle(errorDot).animationName : null,
                          ledDur: errorDot ? getComputedStyle(errorDot).animationDuration : null,
                          delay: errorTimer?.delay,
                          prevTimerCleared,
                          noticeCount: document.querySelectorAll('#notice').length,
                          dotCount: n.querySelectorAll('.notice-dot').length,
                          spanCount: n.querySelectorAll('span').length,
                          text: n.textContent
                        };

                        // Trigger the 6s auto-hide callback immediately to verify fade-out & clear!
                        errorTimer.fn();
                        const fadingCls = n.className;
                        const fadeTimer = capturedTimers[capturedTimers.length - 1];
                        fadeTimer.fn();
                        const clearedText = n.textContent;

                        // Verify withBusy NEVER leaves loading stuck when:
                        // (a) job finishes silently without calling info()
                        await withBusy(async () => { return 'silent-done'; }, 'กำลังประมวลผลเงียบ…');
                        const afterSilentBusy = {
                          status: n.dataset.status || null,
                          text: n.textContent,
                          busy
                        };

                        // (b) job throws a regular error
                        await withBusy(async () => { throw new Error('จำลองล้มเหลว'); }, 'กำลังทดสอบ Error…').catch(() => {});
                        const afterErrBusy = {
                          status: n.dataset.status || null,
                          autoHide: n.dataset.autoHideMs || null,
                          text: n.textContent,
                          busy
                        };

                        // (c) job throws MISSING_GEMINI_KEY
                        await withBusy(async () => {
                          const err = new Error('missing gemini key');
                          err.code = 'MISSING_GEMINI_KEY';
                          throw err;
                        }, 'กำลังแปลภาษา…').catch(() => {});
                        const afterMissingKeyBusy = {
                          status: n.dataset.status || null,
                          text: n.textContent,
                          busy
                        };

                        return {
                          loadingState,
                          successState,
                          errorState,
                          fadingCls,
                          clearedText,
                          afterSilentBusy,
                          afterErrBusy,
                          afterMissingKeyBusy
                        };
                      } finally {
                        window.setTimeout = origSetTimeout;
                        window.clearTimeout = origClearTimeout;
                      }
                    }""")
                    self.assertEqual(pill_check['loadingState']['autoHideConst'], 6000)
                    self.assertIn('notice-loading', pill_check['loadingState']['cls'])
                    self.assertEqual(pill_check['loadingState']['status'], 'loading')
                    self.assertIsNone(pill_check['loadingState']['autoHide'])
                    self.assertEqual(pill_check['loadingState']['pe'], 'none')
                    self.assertEqual(pill_check['loadingState']['radius'], '9999px')
                    self.assertEqual(pill_check['loadingState']['glowAnim'], 'noticeGlowPulse')
                    self.assertEqual(pill_check['loadingState']['glowDur'], '1.35s')
                    self.assertEqual(pill_check['loadingState']['ledAnim'], 'noticeLedPulse')
                    self.assertEqual(pill_check['loadingState']['ledDur'], '1.35s')
                    self.assertEqual(pill_check['loadingState']['timersAfterLoading'], 0)

                    self.assertIn('notice-success', pill_check['successState']['cls'])
                    self.assertEqual(pill_check['successState']['status'], 'success')
                    self.assertEqual(pill_check['successState']['autoHide'], '6000')
                    self.assertEqual(pill_check['successState']['pe'], 'none')
                    self.assertEqual(pill_check['successState']['btnPe'], 'auto')
                    self.assertEqual(pill_check['successState']['glowAnim'], 'noticeGlowPulse')
                    self.assertEqual(pill_check['successState']['glowDur'], '1.6s')
                    self.assertEqual(pill_check['successState']['ledAnim'], 'noticeLedPulse')
                    self.assertEqual(pill_check['successState']['ledDur'], '1.6s')
                    self.assertEqual(pill_check['successState']['delay'], 6000)

                    self.assertIn('notice-error', pill_check['errorState']['cls'])
                    self.assertEqual(pill_check['errorState']['status'], 'error')
                    self.assertEqual(pill_check['errorState']['autoHide'], '6000')
                    self.assertEqual(pill_check['errorState']['glowAnim'], 'noticeGlowPulse')
                    self.assertEqual(pill_check['errorState']['glowDur'], '1.05s')
                    self.assertEqual(pill_check['errorState']['ledAnim'], 'noticeLedPulse')
                    self.assertEqual(pill_check['errorState']['ledDur'], '1.05s')
                    self.assertEqual(pill_check['errorState']['delay'], 6000)
                    self.assertTrue(pill_check['errorState']['prevTimerCleared'])
                    self.assertEqual(pill_check['errorState']['noticeCount'], 1)
                    self.assertEqual(pill_check['errorState']['dotCount'], 1)
                    self.assertEqual(pill_check['errorState']['spanCount'], 1)
                    self.assertEqual(pill_check['errorState']['text'], 'เกิดข้อผิดพลาดจำลอง')
                    self.assertNotIn('คลีนอิสระเรียบร้อย', pill_check['errorState']['text'])
                    self.assertIn('notice-fade-out', pill_check['fadingCls'])
                    self.assertEqual(pill_check['clearedText'], '')

                    self.assertIsNone(pill_check['afterSilentBusy']['status'])
                    self.assertEqual(pill_check['afterSilentBusy']['text'], '')
                    self.assertFalse(pill_check['afterSilentBusy']['busy'])
                    self.assertEqual(pill_check['afterErrBusy']['status'], 'error')
                    self.assertEqual(pill_check['afterErrBusy']['autoHide'], '6000')
                    self.assertFalse(pill_check['afterErrBusy']['busy'])
                    self.assertIsNone(pill_check['afterMissingKeyBusy']['status'])
                    self.assertEqual(pill_check['afterMissingKeyBusy']['text'], '')
                    self.assertFalse(pill_check['afterMissingKeyBusy']['busy'])

                    # =====================================================================
                    # TEST 4: Photoshop-Style Overscroll Pan across 1280x720, 1366x768, 1920x1080
                    # =====================================================================
                    for vw, vh in ((1280, 720), (1366, 768), (1920, 1080)):
                        tab.set_viewport_size({'width': vw, 'height': vh})
                        tab.wait_for_timeout(80)
                        tab.locator('#percent').click()
                        tab.wait_for_timeout(60)

                        # Drag DOWN via Space+Drag to pull top edge (y=0) down to middle of viewport
                        vp_bb = tab.locator('#viewport').bounding_box()
                        cx = vp_bb['x'] + vp_bb['width'] * 0.5
                        cy = vp_bb['y'] + vp_bb['height'] * 0.25
                        tab.mouse.move(cx, cy)
                        tab.keyboard.down('Space')
                        tab.mouse.down()
                        tab.mouse.move(cx, cy + 500, steps=6)
                        tab.mouse.up()
                        tab.keyboard.up('Space')
                        # Also scroll to 0 and check top edge clears topBar & reaches >= 50% of viewport
                        overscroll_top = tab.evaluate("""() => {
                          const vp = document.getElementById('viewport');
                          vp.scrollTop = 0;
                          const vr = vp.getBoundingClientRect();
                          const sr = document.getElementById('stage').getBoundingClientRect();
                          const tb = document.getElementById('topBar').getBoundingClientRect();
                          return {
                            vpTop: vr.top, vpH: vr.height, vpMidY: vr.top + vr.height * 0.5,
                            stageTop: sr.top, topBarBottom: tb.bottom
                          };
                        }""")
                        self.assertGreaterEqual(
                            overscroll_top['stageTop'],
                            overscroll_top['vpMidY'] - 2,
                            f'Top edge y=0 could not reach viewport center at {vw}x{vh}: {overscroll_top}',
                        )
                        self.assertGreater(overscroll_top['stageTop'], overscroll_top['topBarBottom'] + 40)

                        # Scroll to bottom max and check bottom edge (y=imgH) reaches <= 50% of viewport & clears bottom tools
                        overscroll_bot = tab.evaluate("""() => {
                          const vp = document.getElementById('viewport');
                          vp.scrollTop = vp.scrollHeight;
                          const vr = vp.getBoundingClientRect();
                          const sr = document.getElementById('stage').getBoundingClientRect();
                          const tools = document.querySelector('.float.tools').getBoundingClientRect();
                          return {
                            vpTop: vr.top, vpH: vr.height, vpMidY: vr.top + vr.height * 0.5,
                            stageBottom: sr.bottom, toolsTop: tools.top
                          };
                        }""")
                        self.assertLessEqual(
                            overscroll_bot['stageBottom'],
                            overscroll_bot['vpMidY'] + 2,
                            f'Bottom edge y=imgH could not reach viewport center at {vw}x{vh}: {overscroll_bot}',
                        )
                        self.assertLess(overscroll_bot['stageBottom'], overscroll_bot['toolsTop'] - 40)

                    # =====================================================================
                    # TEST 5: Pre-warmed ImageBitmap clean cache + <30ms tool switching (V/M/J/C/N/Tab)
                    # =====================================================================
                    tab.set_viewport_size({'width': 1920, 'height': 1080})
                    tab.wait_for_timeout(200)
                    # Wait for idle pre-warm of clean ImageBitmap
                    tab.wait_for_function(
                        "() => { const k = key+':'+n+':'+revision+':clean'; return !!(bitmapCache.get(k)?.bitmap); }",
                        timeout=8000,
                    )
                    perf = tab.evaluate("""() => {
                      const measure = (code, keyStr) => {
                        const t0 = performance.now();
                        document.dispatchEvent(new KeyboardEvent('keydown', { key: keyStr, code, bubbles: true }));
                        return performance.now() - t0;
                      };
                      const results = {};
                      results.V = measure('KeyV', 'v');
                      results.M = measure('KeyM', 'm');
                      results.M_esc = measure('Escape', 'Escape');
                      results.J = measure('KeyJ', 'j');
                      results.J_esc = measure('Escape', 'Escape');
                      results.C = measure('KeyC', 'c');
                      results.C_esc = measure('Escape', 'Escape');
                      results.N = measure('KeyN', 'n');
                      results.N_esc = measure('Escape', 'Escape');
                      results.Tab = measure('Tab', 'Tab');
                      return results;
                    }""")
                    for k_name, elapsed_ms in perf.items():
                        self.assertLess(
                            elapsed_ms,
                            30.0,
                            f'Tool switch {k_name} exceeded 30ms: {elapsed_ms:.2f}ms (all={perf})',
                        )

                    self.assertEqual(errors, [], f'Unexpected JS errors: {errors}')
                    browser.close()
            finally:
                server.should_exit = True
                thread.join(timeout=5)
                sock.close()


if __name__ == '__main__':
    unittest.main()
