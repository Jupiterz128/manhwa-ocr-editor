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

        # 3. Targeted DOM updates, GPU translate3d drag, deferred bulk text placement, and low-VRAM CSS
        self.assertIn('function reconcileEditedPageInPlace(', js)
        self.assertIn('function updateSidebarBubbleRow(', js)
        self.assertIn('function rescaleOverlayInPlace(', js)
        self.assertIn('function commitDragTranslate(', js)
        self.assertIn('function scheduleFontLoadedRedraw(', js)
        self.assertIn('function scheduleRotNearProximity(', js)
        self.assertIn('function flushDeferredTextPlacementBatch(', js)
        self.assertNotIn('.bubble.has-glow>.txt-glow{will-change:filter,opacity}', css)
        self.assertIn('body.mask-editing #overlay .bubble>.txt-fill,body.mask-editing #overlay .bubble>.txt-stroke,body.mask-editing #overlay .bubble>.txt-glow{visibility:hidden}', css)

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

    def test_font_caching_and_5page_720x12000_30bubble_backend_budgets(self):
        import text_layout as tl_mod
        from windows_text import compute_font_fallback_spans, font_supports_thai, get_font_cmap

        # 1. Warm fontTools / cmap / resolve_safe_thai_font_choice / compute_font_fallback_spans caches
        for fn in tl_mod.FONT_CHOICES[:6]:
            tl_mod.resolve_safe_thai_font_choice(fn, text='ทดสอบภาษาไทย ♥', require_thai=True)
        for fn in ('Arial', 'WildWords', 'SeoulNamsan', 'UnknownFontXYZ'):
            tl_mod.resolve_safe_thai_font_choice(fn, text='ทดสอบภาษาไทย ♥', require_thai=True)
        finfo0 = tl_mod.resolve_font(tl_mod.FONT_NAME)
        get_font_cmap(finfo0.path)
        compute_font_fallback_spans('ทดสอบภาษาไทย ♥ ♪ ★ 123', finfo0.path, finfo0.postscript)

        # Warm hits must NEVER reopen TTFont and must finish 30 calls in < 10 ms
        with patch('fontTools.ttLib.TTFont', side_effect=AssertionError('TTFont must not be reopened on cached hits')):
            t0 = time.perf_counter()
            for i in range(30):
                ch, info = tl_mod.resolve_safe_thai_font_choice(
                    tl_mod.FONT_CHOICES[i % 6] if i % 2 == 0 else ('Arial', 'WildWords', 'UnknownFontXYZ')[i % 3],
                    text='ทดสอบภาษาไทย ♥',
                    require_thai=True,
                )
                self.assertTrue(font_supports_thai(info.cmap))
                self.assertTrue(ch)
            safe_ms = (time.perf_counter() - t0) * 1000.0
            self.assertLess(safe_ms, 10.0, f'Cached resolve_safe_thai_font_choice 30x too slow: {safe_ms:.2f}ms')

            t0 = time.perf_counter()
            for _ in range(30):
                compute_font_fallback_spans('ทดสอบภาษาไทย ♥ ♪ ★ 123', finfo0.path, finfo0.postscript)
            fb_ms = (time.perf_counter() - t0) * 1000.0
            self.assertLess(fb_ms, 10.0, f'Cached compute_font_fallback_spans 30x too slow: {fb_ms:.2f}ms')

        # 2. Large 5-page x 720x12000 x 30-bubble project with fx + image_overlays + color_spans
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            ov_path = tdir / 'ov.png'
            Image.new('RGBA', (160, 64), (255, 200, 60, 220)).save(ov_path)
            pages = []
            step_y = (12000 - 400) // 30
            fonts_cycle = list(tl_mod.FONT_CHOICES[:6])
            for pi in range(5):
                im = Image.new('RGB', (720, 12000), (235, 238, 244))
                img_path = tdir / f'p{pi + 1:02d}.png'
                im.save(img_path, compress_level=1)
                bubbles = []
                for bi in range(30):
                    y0 = 100 + bi * step_y
                    x0 = 70 if bi % 2 == 0 else 220
                    x1, y1 = x0 + 360, y0 + 210
                    fc = fonts_cycle[bi % len(fonts_cycle)]
                    fi = tl_mod.resolve_font(fc)
                    txt = f'หน้า {pi + 1} ช่อง {bi + 1} ทดสอบ ♥'
                    tl = {
                        'text': txt,
                        'translation': txt,
                        'wrapped': txt,
                        'font': fi.postscript,
                        'font_choice': fi.choice,
                        'font_size': 28,
                        'leading': 34,
                        'auto_leading': True,
                        'color': [20, 20, 20],
                        'alignment': 'center',
                        'rotation': 0.0,
                        'box': [x0 + 24, y0 + 24, x1 - 24, y1 - 24],
                        'editor_box': [x0 + 24, y0 + 24, x1 - 24, y1 - 24],
                        'bubble_box': [x0, y0, x1, y1],
                        'text_size': [312, 162],
                        'stroke': {'enabled': True, 'size': 3, 'color': [255, 255, 255], 'position': 'outside', 'opacity': 100},
                        'outer_glow': {'enabled': (bi % 2 == 0), 'color': [255, 220, 90], 'opacity': 75, 'spread': 12, 'size': 14, 'blend': 'screen'},
                        'manual_effects': True,
                        'color_spans': [{'start': 0, 'end': 5, 'color': [220, 38, 38]}],
                    }
                    bubbles.append(core.Bubble(
                        box=[x0, y0, x1, y1],
                        text=f'SRC {bi}',
                        translation=txt,
                        score=0.96,
                        frame_type='normal',
                        font_choice=fc,
                        text_layer=tl,
                        visual_center=[round((x0 + x1) * 0.5, 1), round((y0 + y1) * 0.5, 1)],
                    ))
                pg = core.Page(path=str(img_path), bubbles=bubbles, processed=True)
                pg.image_overlays = [{'id': f'ov_{pi}', 'name': 'Credit', 'image_path': str(ov_path), 'x': 20, 'y': 40, 'width': 160, 'height': 64, 'opacity': 95, 'rotation': 0.0}]
                pages.append(pg)

            jpath = tdir / 'large5p.json'
            key = 'perf5p30b'
            with patch.object(studio, 'ROOT', tdir / 'studio_root'), \
                 patch.object(tl_mod, 'presets_config_path', return_value=tdir / 'fp.json'), \
                 patch.object(tl_mod, 'custom_fonts_config_path', return_value=tdir / 'cf.json'), \
                 patch.dict(os.environ, {'MANHWA_DISABLE_BUBBLE_SEG': '1'}):
                studio.save(key, 'Large 5p 30b', pages, {}, json_path=str(jpath))
                bid0 = pages[0].bubbles[0].id
                bid1 = pages[0].bubbles[1].id

                # Edit existing positioned/styled text MUST NOT load 720x12000 page images!
                with patch.object(studio, '_page_original_image_ro', side_effect=AssertionError('edit text must not load 720x12000 original')), \
                     patch.object(studio, '_page_clean_image_ro', side_effect=AssertionError('edit text must not load 720x12000 clean')):
                    t0 = time.perf_counter()
                    studio.action(key, 0, 'edit', {'id': bid0, 'translation': 'แก้คำเร็วๆ ทดสอบ ♥'})
                    edit_txt_ms = (time.perf_counter() - t0) * 1000.0
                self.assertLess(edit_txt_ms, 80.0, f'edit_text too slow: {edit_txt_ms:.1f}ms')

                # Brush stroke MUST NOT load 720x12000 base image just to read dimensions!
                with patch.object(studio, '_page_clean_base_image_ro', side_effect=AssertionError('brush-stroke must not load 720x12000 image')):
                    t0 = time.perf_counter()
                    studio.brush_stroke_page(key, 0, {'points': [[100, 200], [220, 210]], 'size': 24, 'color': '#ffffff'})
                    brush_ms = (time.perf_counter() - t0) * 1000.0
                self.assertLess(brush_ms, 60.0, f'brush_stroke too slow: {brush_ms:.1f}ms')

                # Targeted mutations (size, fx, move, batch_edit, add, delete, overlay, Ctrl+S) must all be fast
                for label, fn, budget in (
                    ('edit_size', lambda: studio.action(key, 0, 'edit', {'id': bid0, 'font_size': 32}), 40.0),
                    ('edit_fx', lambda: studio.action(key, 0, 'edit', {'id': bid0, 'style': {'stroke': {'enabled': True, 'size': 4, 'color': [255, 255, 255]}}}), 40.0),
                    ('move', lambda: studio.action(key, 0, 'edit', {'id': bid0, 'box': [110, 130, 422, 292]}), 40.0),
                    ('batch_edit', lambda: studio.action(key, 0, 'batch_edit', {'items': [{'id': bid0, 'box': [115, 130, 427, 292]}, {'id': bid1, 'box': [245, 520, 557, 682]}]}), 40.0),
                    ('overlays_patch', lambda: studio.api_patch_page_overlay_body(key, 0, {'id': 'ov_0', 'x': 35, 'y': 50}), 40.0),
                    ('ctrl_s', lambda: studio.save_json_project(key, {'save_as': False}), 50.0),
                ):
                    t0 = time.perf_counter()
                    fn()
                    dt = (time.perf_counter() - t0) * 1000.0
                    self.assertLess(dt, budget, f'{label} exceeded {budget}ms: {dt:.1f}ms')

                t0 = time.perf_counter()
                added = studio.action(key, 0, 'add_bubble', {'box': [120, 260, 340, 360]})
                add_ms = (time.perf_counter() - t0) * 1000.0
                self.assertLess(add_ms, 40.0, f'add_bubble too slow: {add_ms:.1f}ms')
                new_bid = added['page']['bubbles'][-1]['id']

                t0 = time.perf_counter()
                studio.action(key, 0, 'delete_bubbles', {'ids': [new_bid]})
                del_ms = (time.perf_counter() - t0) * 1000.0
                self.assertLess(del_ms, 40.0, f'delete_bubbles too slow: {del_ms:.1f}ms')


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

    def test_chromium_5page_720x12000_30bubble_all_tools_latency(self):
        import text_layout as tl_mod
        import uvicorn
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            ov_path = tdir / 'ov.png'
            Image.new('RGBA', (160, 64), (255, 200, 60, 220)).save(ov_path)
            pages = []
            step_y = (12000 - 400) // 30
            fonts_cycle = list(tl_mod.FONT_CHOICES[:6])
            for pi in range(5):
                im = Image.new('RGB', (720, 12000), (235, 238, 244))
                dr = ImageDraw.Draw(im)
                bubbles = []
                for bi in range(30):
                    y0 = 100 + bi * step_y
                    x0 = 70 if bi % 2 == 0 else 220
                    x1, y1 = x0 + 360, y0 + 210
                    if bi < 4:
                        dr.ellipse((x0, y0, x1, y1), fill=(255, 255, 255), outline=(18, 18, 18), width=4)
                    fc = fonts_cycle[bi % len(fonts_cycle)]
                    fi = tl_mod.resolve_font(fc)
                    txt = f'หน้า {pi + 1} ข้อความ {bi + 1} ♥'
                    tl = {
                        'text': txt,
                        'translation': txt,
                        'wrapped': txt,
                        'font': fi.postscript,
                        'font_choice': fi.choice,
                        'font_size': 28,
                        'leading': 34,
                        'auto_leading': True,
                        'color': [20, 20, 20],
                        'alignment': 'center',
                        'rotation': 0.0,
                        'box': [x0 + 24, y0 + 24, x1 - 24, y1 - 24],
                        'editor_box': [x0 + 24, y0 + 24, x1 - 24, y1 - 24],
                        'bubble_box': [x0, y0, x1, y1],
                        'text_size': [312, 162],
                        'stroke': {'enabled': True, 'size': 3, 'color': [255, 255, 255], 'position': 'outside', 'opacity': 100},
                        'outer_glow': {'enabled': (bi % 2 == 0), 'color': [255, 220, 90], 'opacity': 75, 'spread': 12, 'size': 14, 'blend': 'screen'},
                        'manual_effects': True,
                        'color_spans': [{'start': 0, 'end': 5, 'color': [220, 38, 38]}],
                    }
                    bubbles.append(core.Bubble(
                        box=[x0, y0, x1, y1],
                        text=f'SRC {bi}',
                        translation=txt,
                        score=0.96,
                        frame_type='normal',
                        font_choice=fc,
                        text_layer=tl,
                        visual_center=[round((x0 + x1) * 0.5, 1), round((y0 + y1) * 0.5, 1)],
                    ))
                img_path = tdir / f'p{pi + 1:02d}.png'
                im.save(img_path, compress_level=1)
                pg = core.Page(path=str(img_path), bubbles=bubbles, processed=True)
                pg.image_overlays = [{'id': f'ov_{pi}', 'name': 'Credit', 'image_path': str(ov_path), 'x': 20, 'y': 40, 'width': 160, 'height': 64, 'opacity': 95, 'rotation': 0.0}]
                pages.append(pg)

            jpath = tdir / 'browser5p.json'
            key = 'perfbr5p'
            with patch.object(studio, 'ROOT', tdir / 'studio_root'), \
                 patch.object(studio, 'get_cleaner', return_value=object()), \
                 patch.object(studio, 'clean_checked', side_effect=_fake_clean_checked), \
                 patch.object(tl_mod, 'presets_config_path', return_value=tdir / 'fp.json'), \
                 patch.object(tl_mod, 'custom_fonts_config_path', return_value=tdir / 'cf.json'), \
                 patch.dict(os.environ, {'MANHWA_DISABLE_BUBBLE_SEG': '1'}):
                studio.save(key, 'Browser 5p 30b', pages, {}, json_path=str(jpath))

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
                try:
                    with sync_playwright() as p:
                        browser = p.chromium.launch(headless=True)
                        ctx = browser.new_context(viewport={'width': 1366, 'height': 768})
                        tab = ctx.new_page()
                        tab.on('console', lambda m: console_errors.append(m.text) if m.type == 'error' else None)
                        tab.on('pageerror', lambda e: page_errors.append(str(e)))

                        tab.goto(f'http://127.0.0.1:{port}/', wait_until='domcontentloaded')
                        tab.evaluate(f"() => project({key!r}, 'Browser 5p 30b')")
                        tab.wait_for_function(
                            "() => !!page() && document.getElementById('art')?.complete && document.querySelectorAll('#overlay .bubble').length === 30",
                            timeout=20000,
                        )

                        # 1. Tool switches (M, V, J, B, C, N, Tab): first original->thai draw < 45ms, all subsequent tool switches < 25ms
                        for idx_t, (code, key_ch) in enumerate((
                            ('KeyM', 'm'), ('KeyV', 'v'), ('KeyJ', 'j'), ('KeyV', 'v'),
                            ('KeyB', 'b'), ('KeyV', 'v'), ('KeyC', 'c'), ('Escape', 'Escape'),
                            ('KeyN', 'n'), ('KeyV', 'v'), ('Tab', 'Tab'), ('Tab', 'Tab'),
                        )):
                            sync_ms = tab.evaluate(f"""() => {{
                              const t0 = performance.now();
                              document.dispatchEvent(new KeyboardEvent('keydown', {{ code: {code!r}, key: {key_ch!r}, bubbles: true }}));
                              return +(performance.now() - t0).toFixed(2);
                            }}""")
                            budget = 45.0 if idx_t == 1 else 25.0
                            self.assertLess(sync_ms, budget, f'Tool switch {code} (#{idx_t}) sync stalled: {sync_ms}ms')
                            tab.wait_for_timeout(40)

                        # 2. Rapid typing in #thai: < 5ms sync per keystroke and debounced to 1 HTTP /edit call
                        tab.evaluate("""() => {
                          selectBubble(page().bubbles[0].id);
                          window.__editCalls = 0;
                          const orig = window.fetch;
                          window.fetch = function(u, o) {
                            if (String(u).includes('/edit')) window.__editCalls++;
                            return orig.apply(this, arguments);
                          };
                        }""")
                        sync_times = []
                        for ch in list('ทดสอบพิมพ์เร็ว'):
                            dt = tab.evaluate(f"""() => {{
                              const ta = document.getElementById('thai');
                              const t0 = performance.now();
                              ta.value += {ch!r};
                              ta.dispatchEvent(new Event('input', {{ bubbles: true }}));
                              return performance.now() - t0;
                            }}""")
                            sync_times.append(dt)
                        self.assertLess(max(sync_times), 8.0, f'#thai oninput sync too slow: {sync_times}')
                        tab.wait_for_timeout(450)
                        self.assertEqual(tab.evaluate("() => window.__editCalls"), 1)

                        # 3. Rapid +/- size clicks (5x) must debounce into 1 HTTP /edit call
                        tab.evaluate("() => { window.__editCalls = 0; }")
                        for i in range(5):
                            sel = '#tbSizeInc' if i % 2 == 0 else '#tbSizeDec'
                            tab.evaluate(f"() => document.querySelector({sel!r}).click()")
                        tab.wait_for_timeout(450)
                        self.assertEqual(tab.evaluate("() => window.__editCalls"), 1)

                        # 4. Drag move bubble (V + Smart Guides) uses translate3d during drag and clears transform at rest
                        tab.evaluate("""() => {
                          scale(0.85);
                          selectBubble(page().bubbles[0].id);
                          if (!move) { move = true; bars(); syncSelectionHandlesOnly(); }
                          document.querySelector('#overlay .bubble')?.scrollIntoView({ block: 'center', inline: 'center' });
                          window.__sawT3d = false;
                          window.__probeOn = true;
                          function tick() {
                            if (!window.__probeOn) return;
                            if (drag && drag.kind === 'moveText' && !drag.handle && (drag.node?.style?.transform || '').includes('translate3d(')) {
                              window.__sawT3d = true;
                            }
                            requestAnimationFrame(tick);
                          }
                          requestAnimationFrame(tick);
                        }""")
                        tab.wait_for_timeout(60)
                        bb = tab.locator('#overlay .bubble').first.bounding_box()
                        sx, sy = bb['x'] + bb['width'] * 0.5, bb['y'] + bb['height'] * 0.5
                        tab.mouse.move(sx, sy)
                        tab.mouse.down()
                        for st in range(1, 8):
                            tab.mouse.move(sx + st * 6, sy + st * 2)
                            tab.wait_for_timeout(16)
                        tab.mouse.up()
                        drag_res = tab.evaluate("""() => {
                          window.__probeOn = false;
                          return {
                            sawT3d: !!window.__sawT3d,
                            restTransform: document.querySelector('#overlay .bubble')?.style?.transform || '',
                          };
                        }""")
                        self.assertTrue(drag_res['sawT3d'], 'Bubble drag must use GPU translate3d(...)')
                        self.assertEqual(drag_res['restTransform'], '', 'Unrotated bubble must clear transform at rest for mix-blend-mode')

                        # 5. VRAM guard: active will-change count on 30-bubble page with glow must stay <= 12
                        wc_count = tab.evaluate("""() => Array.from(document.querySelectorAll('*')).filter(el => {
                          const wc = getComputedStyle(el).willChange;
                          return wc && wc !== 'auto';
                        }).length""")
                        self.assertLessEqual(wc_count, 12, f'Too many active will-change layers: {wc_count}')

                        browser.close()
                finally:
                    server.should_exit = True
                    th.join(timeout=5)

                self.assertEqual(console_errors, [], f'Console errors: {console_errors}')
                self.assertEqual(page_errors, [], f'Page errors: {page_errors}')


if __name__ == '__main__':
    unittest.main()
