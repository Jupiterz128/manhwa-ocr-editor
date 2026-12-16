"""Unit, HTTP 400, and Chromium E2E tests for:
1) Smart Import TXT (truncated 30/32 ID recovery, tolerant skip of deleted IDs, clean HTTP 400 without traceback)
2) Clean HTTP 400 on Auto color picker ('ดูดสี Auto') without 500 traceback
3) Image+OCR 720x12,000 workflow E2E + Benchmark (fast path parity with PSD/MTP, 0 warp, 0 runaway timers,
   0 full-page /image refetches on edit/brush/clean, avgFrame < 16.6ms)
"""
import contextlib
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

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import manhwa_ocr as core
import text_layout as tl_mod
import web_api as studio
from bubble_cleaner import auto_region, encode_patch, encode_region


def _fake_clean_checked(cleaner, reg, method='lama', color=None, cancel=None, reader=None):
    out = np.asarray(reg.image.convert('RGB')).copy()
    mask = np.asarray(reg.mask, dtype=np.uint8)
    fill = tuple(int(c) for c in color) if color else (255, 255, 255)
    out[mask > 0] = fill
    return (
        Image.fromarray(out),
        mask,
        method or 'lama',
        {
            'passes': 1,
            'remaining': [],
            'verification_error': '',
            'visual_checked': True,
            'visual_residual_pixels': 0,
            'needs_review': False,
        },
    )


def _make_720x12000_ocr_image(path: Path, n_bubbles: int = 30):
    im = Image.new('RGB', (720, 12000), (235, 238, 244))
    dr = ImageDraw.Draw(im)
    step_y = (12000 - 400) // n_bubbles
    boxes = []
    for bi in range(n_bubbles):
        y0 = 100 + bi * step_y
        x0 = 70 if bi % 2 == 0 else 220
        x1, y1 = x0 + 360, y0 + 210
        dr.ellipse((x0, y0, x1, y1), fill=(255, 255, 255), outline=(18, 18, 18), width=4)
        dr.rectangle((x0 + 80, y0 + 70, x1 - 80, y1 - 70), fill=(25, 25, 25))
        boxes.append([x0, y0, x1, y1])
    im.save(path, compress_level=1)
    return im, boxes


class SmartImportTxtAndCleanHttp400Tests(unittest.TestCase):
    def _make_32char_pages(self, img_path: Path):
        im = Image.new('RGB', (600, 600), 'white')
        dr = ImageDraw.Draw(im)
        for y in (40, 220, 400):
            dr.ellipse((60, y, 520, y + 140), fill=(255, 255, 255), outline=(20, 20, 20), width=4)
        im.save(img_path, compress_level=1)
        b1 = core.Bubble(
            box=[60, 40, 520, 180],
            text='안녕',
            translation='',
            score=0.98,
            id='3e2291e7a5ce450fa80f402be81295ab',
        )
        b2 = core.Bubble(
            box=[60, 220, 520, 360],
            text='고마워',
            translation='',
            score=0.98,
            id='9a44b2c1d8ef3412bc7701aa5544cc88',
        )
        b3 = core.Bubble(
            box=[60, 400, 520, 540],
            text='잘가',
            translation='',
            score=0.98,
            id='7f11002233445566778899aabbccdd11',
        )
        return [core.Page(path=str(img_path), bubbles=[b1, b2, b3], processed=True)]

    def test_truncated_id_prefix_substring_and_deleted_id_skip_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            pages = self._make_32char_pages(tdir / 'p1.png')

            # 1) 30/32 truncated prefix ID + 29/32 truncated substring ID + 1 deleted ID + 1 exact ID
            txt = (
                'รหัส: 3e2291e7a5ce450fa80f402be81295\n'
                'คำต้นฉบับ: 안녕\n'
                'คำแปลไทย: สวัสดีครับ\n\n'
                'รหัส: deadbeef000011112222333344445555\n'
                'คำต้นฉบับ: ลบไปแล้ว\n'
                'คำแปลไทย: ช่องนี้ถูกลบ\n\n'
                'รหัส: 44b2c1d8ef3412bc7701aa5544cc88\n'
                'คำต้นฉบับ: 고마워\n'
                'คำแปลไทย: ขอบคุณนะ\n\n'
                'รหัส: 7f11002233445566778899aabbccdd11\n'
                'คำต้นฉบับ: 잘가\n'
                'คำแปลไทย: ลาก่อน'
            )
            changes, report = tl_mod.detect_and_parse_translations(txt, pages)
            self.assertEqual(changes['3e2291e7a5ce450fa80f402be81295ab'], 'สวัสดีครับ')
            self.assertEqual(changes['9a44b2c1d8ef3412bc7701aa5544cc88'], 'ขอบคุณนะ')
            self.assertEqual(changes['7f11002233445566778899aabbccdd11'], 'ลาก่อน')
            self.assertEqual(len(changes), 3)
            self.assertEqual(report['truncated_count'], 2)
            self.assertEqual(report['skipped_missing_count'], 1)
            self.assertEqual(report['skipped_missing_ids'][0]['line'], 5)

            # 2) Ambiguous truncated prefix (matches 2 bubbles) must NOT mis-assign
            b_dup1 = core.Bubble(box=[10, 10, 100, 80], text='A', id='abcdef1234567890abcdef12345678aa')
            b_dup2 = core.Bubble(box=[10, 90, 100, 160], text='B', id='abcdef1234567890abcdef12345678bb')
            amb_pages = [core.Page(path=str(tdir / 'p1.png'), bubbles=[b_dup1, b_dup2])]
            amb_txt = (
                'รหัส: abcdef1234567890abcdef12345678\n'
                'คำแปลไทย: ไม่ควรจับคู่ผิด\n\n'
                'รหัส: abcdef1234567890abcdef12345678bb\n'
                'คำแปลไทย: ช่องที่สองถูกต้อง'
            )
            amb_changes, amb_rep = tl_mod.detect_and_parse_translations(amb_txt, amb_pages)
            self.assertEqual(amb_changes, {'abcdef1234567890abcdef12345678bb': 'ช่องที่สองถูกต้อง'})
            self.assertEqual(amb_rep['skipped_missing_count'], 1)

    def test_http_import_txt_and_auto_fx_return_clean_400_without_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            pages = self._make_32char_pages(tdir / 'p1.png')
            pages[0].bubbles[0].translation = 'ทดสอบ'
            key = 'http400test'
            with patch.object(studio, 'ROOT', tdir / 'studio_root'), \
                 patch.object(tl_mod, 'presets_config_path', return_value=tdir / 'fp.json'), \
                 patch.object(tl_mod, 'custom_fonts_config_path', return_value=tdir / 'cf.json'), \
                 patch.dict(os.environ, {'MANHWA_DISABLE_BUBBLE_SEG': '1'}):
                studio.save(key, 'HTTP400 Test', pages, {})
                client = TestClient(studio.app, raise_server_exceptions=False)
                hdr = {'x-studio': 'editor'}

                # 1) Mixed truncated + deleted ID -> HTTP 200 with clear Thai summary note
                mixed_txt = (
                    'รหัส: 3e2291e7a5ce450fa80f402be81295\n'
                    'คำต้นฉบับ: 안녕\n'
                    'คำแปลไทย: หวัดดี\n\n'
                    'รหัส: deletedbubbleid1234567890abcdef0\n'
                    'คำต้นฉบับ: หายไปแล้ว\n'
                    'คำแปลไทย: ข้ามช่องนี้\n\n'
                    'รหัส: 9a44b2c1d8ef3412bc7701aa5544cc88\n'
                    'คำต้นฉบับ: 고마워\n'
                    'คำแปลไทย: ขอบคุณ'
                )
                err_buf = io.StringIO()
                with contextlib.redirect_stderr(err_buf):
                    r_ok = client.post(f'/api/{key}/txt/import', headers=hdr, json={'text': mixed_txt})
                self.assertEqual(r_ok.status_code, 200, r_ok.text)
                j_ok = r_ok.json()
                self.assertEqual(j_ok['applied'], 2)
                self.assertEqual(j_ok['truncated_count'], 1)
                self.assertEqual(j_ok['skipped_missing_count'], 1)
                self.assertIn('นำเข้าสำเร็จ 2 ช่อง', j_ok['note'])
                self.assertIn('จับคู่รหัสแหว่ง 1 ช่อง', j_ok['note'])
                self.assertIn('ข้าม 1 ช่องที่ไม่พบรหัสกรอบ', j_ok['note'])
                self.assertEqual(err_buf.getvalue(), '')

                # 2) All missing IDs -> clean HTTP 400, ZERO Traceback on stderr!
                bad_txt = 'รหัส: nonexistent00001111222233334444\nคำแปลไทย: ไม่พบกรอบ'
                err_buf = io.StringIO()
                with contextlib.redirect_stderr(err_buf):
                    r_400 = client.post(f'/api/{key}/txt/import', headers=hdr, json={'text': bad_txt})
                self.assertEqual(r_400.status_code, 400, r_400.text)
                self.assertIn('detail', r_400.json())
                self.assertNotIn('Traceback', err_buf.getvalue())

                # 3) Auto color picker ('fx') unable to separate text from background -> clean HTTP 400, ZERO Traceback!
                err_buf = io.StringIO()
                with patch.object(studio, 'sample_style', return_value={'stroke': {'enabled': False}}), \
                     contextlib.redirect_stderr(err_buf):
                    r_fx = client.post(
                        f'/api/{key}/page/0/fx',
                        headers=hdr,
                        json={'id': pages[0].bubbles[0].id},
                    )
                self.assertEqual(r_fx.status_code, 400, r_fx.text)
                self.assertIn('ดูดสี Auto: แยกเนื้อตัวอักษรจากพื้นหลังไม่ได้', r_fx.json()['detail'])
                self.assertNotIn('Traceback', err_buf.getvalue())


class ImageOcrFastPathAndStorageTests(unittest.TestCase):
    def test_ocr_bubble_hits_fast_path_zero_warp_and_sqlite_v2_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            img_path = tdir / 'tall_ocr.png'
            im, boxes = _make_720x12000_ocr_image(img_path, n_bubbles=30)
            bubbles = []
            masks = {}
            patches = []
            for bi, bx in enumerate(boxes):
                b = core.Bubble(
                    box=bx,
                    text=f'한국어 {bi+1}',
                    translation='',
                    score=0.95,
                    engine='rapid',
                    frame_type='normal',
                    font_choice=tl_mod.FONT_NAME,
                )
                bubbles.append(b)
                reg = auto_region(im, b)
                if reg is not None:
                    masks[b.id] = encode_region(reg)
                    rep, msk, meth, qual = _fake_clean_checked(None, reg)
                    pt = encode_patch(reg.box, rep, msk, meth, b.id)
                    pt['quality'] = qual
                    patches.append(pt)
            page = core.Page(path=str(img_path), bubbles=bubbles, processed=True, clean_patches=patches)
            key = 'ocrfastv2'

            with patch.object(studio, 'ROOT', tdir / 'studio_root'), \
                 patch.object(studio, 'get_cleaner', return_value=object()), \
                 patch.object(studio, 'clean_checked', side_effect=_fake_clean_checked), \
                 patch.object(tl_mod, 'presets_config_path', return_value=tdir / 'fp.json'), \
                 patch.object(tl_mod, 'custom_fonts_config_path', return_value=tdir / 'cf.json'), \
                 patch.dict(os.environ, {'MANHWA_DISABLE_BUBBLE_SEG': '1'}):
                studio.save(key, 'OCR Fast V2', [page], masks)
                b0 = bubbles[0]

                # Initial TXT import creates OCR bubble's text_layer (no psd_imported, no manual_position)
                studio.import_txt(key, {'text': f'รหัส: {b0.id}\nคำต้นฉบับ: {b0.text}\nคำแปลไทย: ทดสอบโอซีอาร์'})
                loaded_pages, loaded_masks = studio.load(key)
                b0_loaded = loaded_pages[0].bubbles[0]
                self.assertFalse(b0_loaded.text_layer.get('psd_imported'))
                self.assertTrue(
                    studio._can_fast_update_existing_text_layer(b0_loaded, {'translation': 'แก้ไขใหม่'}),
                    'OCR bubble with laid-out text_layer must hit fast path like PSD/MTP!',
                )

                # Subsequent text edit MUST NOT load 720x12000 original or clean images, and MUST NOT warp center!
                before_ed = list(b0_loaded.text_layer['editor_box'])
                before_cx = (before_ed[0] + before_ed[2]) * 0.5
                before_cy = (before_ed[1] + before_ed[3]) * 0.5
                before_fs = float(b0_loaded.text_layer['font_size'])
                with patch.object(studio, '_page_original_image_ro', side_effect=AssertionError('must not load original')), \
                     patch.object(studio, '_page_clean_image_ro', side_effect=AssertionError('must not load clean')):
                    t0 = time.perf_counter()
                    res = studio.action(key, 0, 'edit', {'id': b0.id, 'translation': 'แก้ข้อความไม่หน่วงไม่วาป'})
                    edit_ms = (time.perf_counter() - t0) * 1000.0
                self.assertLess(edit_ms, 50.0, f'OCR edit_text too slow: {edit_ms:.1f}ms')
                after_tl = res['page']['bubbles'][0]['text_layer']
                after_ed = after_tl['editor_box']
                self.assertAlmostEqual((after_ed[0] + after_ed[2]) * 0.5, before_cx, delta=0.5)
                self.assertAlmostEqual((after_ed[1] + after_ed[3]) * 0.5, before_cy, delta=0.5)
                self.assertEqual(float(after_tl['font_size']), before_fs)

                # Single-bubble clean returns dirty_patches for zero-refetch #artPatches commit
                res_cl = studio.action(key, 0, 'clean', {'id': b0.id})
                self.assertTrue(res_cl.get('dirty_patches'), 'action=clean must return dirty_patches')

                # Cold reload from SQLite v2 preserves all masks and clean_patches intact
                with studio._cache_lock:
                    studio._PROJECT_CACHE.clear()
                reloaded_pages, reloaded_masks = studio.load(key)
                self.assertEqual(len(reloaded_pages[0].clean_patches), len(patches))
                self.assertEqual(len(reloaded_masks), len(masks))
                self.assertEqual(reloaded_pages[0].bubbles[0].translation, 'แก้ข้อความไม่หน่วงไม่วาป')


@unittest.skipUnless(os.getenv('TEST_STUDIO_BROWSER') == '1', 'requires Chromium')
class ImageOcrAndImportTxtChromiumE2ETests(unittest.TestCase):
    def test_chromium_import_txt_400_toast_and_720x12000_image_ocr_60fps_workflow(self):
        import uvicorn
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            raw_img = tdir / 'webtoon_720x12000.png'
            _, raw_boxes = _make_720x12000_ocr_image(raw_img, n_bubbles=30)

            fixed_id_0 = '3e2291e7a5ce450fa80f402be81295ab'
            fixed_id_1 = '9a44b2c1d8ef3412bc7701aa5544cc88'

            class _FakeOcrPipe:
                def scan(self, im):
                    out = []
                    for i, bx in enumerate(raw_boxes):
                        bid = fixed_id_0 if i == 0 else (fixed_id_1 if i == 1 else f'ocr{i:02d}aabbccddeeff00112233445566'[:32])
                        out.append(core.Bubble(
                            box=list(bx),
                            text=f'한국어 대사 {i+1}',
                            translation='',
                            score=0.95,
                            engine='rapid',
                            frame_type='normal',
                            font_choice=tl_mod.FONT_NAME,
                            id=bid,
                        ))
                    return out

            with patch.object(studio, 'ROOT', tdir / 'studio_root'), \
                 patch.object(studio, 'reader', return_value=_FakeOcrPipe()), \
                 patch.object(studio, 'get_cleaner', return_value=object()), \
                 patch.object(studio, 'clean_checked', side_effect=_fake_clean_checked), \
                 patch.object(tl_mod, 'presets_config_path', return_value=tdir / 'fp.json'), \
                 patch.object(tl_mod, 'custom_fonts_config_path', return_value=tdir / 'cf.json'), \
                 patch.dict(os.environ, {'MANHWA_DISABLE_BUBBLE_SEG': '1'}):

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
                server_500s = []
                err_buf = io.StringIO()
                try:
                    with contextlib.redirect_stderr(err_buf), sync_playwright() as p:
                        browser = p.chromium.launch(headless=True)
                        ctx = browser.new_context(viewport={'width': 1366, 'height': 768})
                        tab = ctx.new_page()
                        tab.on('console', lambda m: console_errors.append(m.text) if m.type == 'error' else None)
                        tab.on('pageerror', lambda e: page_errors.append(str(e)))
                        tab.on('response', lambda r: server_500s.append((r.status, r.url)) if r.status >= 500 else None)

                        # 1) Create project from raw 720x12,000 PNG via /api/projects (real Image workflow!)
                        with open(raw_img, 'rb') as fh:
                            resp = TestClient(studio.app).post(
                                '/api/projects',
                                headers={'x-studio': 'editor'},
                                files=[('files', ('webtoon_720x12000.png', fh, 'image/png'))],
                            )
                        self.assertEqual(resp.status_code, 200)
                        proj_key = resp.json()

                        tab.goto(f'http://127.0.0.1:{port}/', wait_until='domcontentloaded')

                        # Instrument timers, fetches, DOM mutations
                        tab.evaluate("""() => {
                          window.__e2e = {
                            intervals: new Set(),
                            imageFetches: [],
                            overlayMutations: 0,
                          };
                          const _si = window.setInterval, _ci = window.clearInterval;
                          window.setInterval = function(...a) { const id = _si.apply(this, a); window.__e2e.intervals.add(id); return id; };
                          window.clearInterval = function(id) { window.__e2e.intervals.delete(id); return _ci.apply(this, arguments); };
                          const _fetch = window.fetch;
                          window.fetch = function(u, o) {
                            const url = String(u);
                            if (url.includes('/image/')) window.__e2e.imageFetches.push(url);
                            return _fetch.apply(this, arguments);
                          };
                        }""")

                        tab.evaluate(f"() => project({proj_key!r}, 'webtoon_720x12000.png')")
                        tab.wait_for_function("() => !!page() && document.getElementById('art')?.complete && document.getElementById('art')?.naturalWidth === 720", timeout=15000)

                        # 2) Run OCR on the raw image project -> verify 0 runaway timers!
                        tab.evaluate("() => batch('ocr', {replace:true, lang:'ko+en', engine:'rapid'}, 'original')")
                        tab.wait_for_function("() => !busy && page()?.bubbles?.length === 30", timeout=15000)
                        tab.wait_for_timeout(300)
                        self.assertEqual(tab.evaluate("() => window.__e2e.intervals.size"), 0, 'Runaway setInterval after OCR!')

                        # 3) Test Import TXT in real UI: invalid TXT -> HTTP 400 + polite Toast (0 HTTP 500)
                        tab.evaluate("() => openTxtModal()")
                        tab.wait_for_selector('#txtArea', timeout=5000)
                        tab.fill('#txtArea', 'รหัส: totallymissingid0000111122223333\nคำแปลไทย: ไม่มีกรอบ')
                        tab.click('#txtImportBtn')
                        tab.wait_for_function("() => document.getElementById('notice')?.dataset.status === 'error'", timeout=5000)
                        self.assertEqual(server_500s, [], f'Unexpected HTTP 500 on invalid Import TXT: {server_500s}')

                        # 4) Import TXT with 30/32 truncated prefix ID + 1 deleted ID + 1 exact ID -> succeeds with summary Toast!
                        mixed_txt = (
                            'รหัส: 3e2291e7a5ce450fa80f402be81295\n'
                            'คำต้นฉบับ: 한국어 대사 1\n'
                            'คำแปลไทย: สวัสดีช่องหนึ่ง\n\n'
                            'รหัส: deletedbubble0000111122223333444\n'
                            'คำต้นฉบับ: ลบแล้ว\n'
                            'คำแปลไทย: ข้ามช่องนี้\n\n'
                            f'รหัส: {fixed_id_1}\n'
                            'คำต้นฉบับ: 한국어 대사 2\n'
                            'คำแปลไทย: ช่องสองครบถ้วน'
                        )
                        tab.fill('#txtArea', mixed_txt)
                        tab.click('#txtImportBtn')
                        tab.wait_for_function("() => !document.getElementById('dialog')?.open && document.getElementById('notice')?.dataset.status === 'success'", timeout=10000)
                        toast_txt = tab.evaluate("() => document.getElementById('notice')?.textContent || ''")
                        self.assertIn('นำเข้าสำเร็จ 2 ช่อง', toast_txt)
                        self.assertIn('จับคู่รหัสแหว่ง 1 ช่อง', toast_txt)
                        self.assertIn('ข้าม 1 ช่องที่ไม่พบรหัสกรอบ', toast_txt)

                        # 5) Test Auto color picker ('fx') failure -> HTTP 400 + polite Toast (0 HTTP 500)
                        with patch.object(studio, 'sample_style', return_value={'stroke': {'enabled': False}}):
                            tab.evaluate("() => command('fx').catch(() => {})")
                            tab.wait_for_function("() => !busy && document.getElementById('notice')?.dataset.status === 'error'", timeout=5000)
                        fx_toast = tab.evaluate("() => document.getElementById('notice')?.textContent || ''")
                        self.assertIn('ดูดสี Auto: แยกเนื้อตัวอักษรจากพื้นหลังไม่ได้', fx_toast)
                        self.assertEqual(server_500s, [], f'Unexpected HTTP 500 on Auto fx: {server_500s}')

                        # 6) Attach DOM MutationObserver on #overlay, reset image fetch counter
                        tab.wait_for_timeout(300)
                        tab.evaluate("""() => {
                          window.__e2e.imageFetches = [];
                          window.__e2e.overlayMutations = 0;
                          new MutationObserver((ms) => {
                            for (const m of ms) if (m.type === 'childList') window.__e2e.overlayMutations += m.addedNodes.length + m.removedNodes.length;
                          }).observe(document.getElementById('overlay'), { childList: true });
                        }""")

                        # 7) Type into fresh untranslated OCR bubble #2 (index 2) -> 0 overlay rebuilds, 0 warp, 0 /image refetch!
                        tab.evaluate("() => selectBubble(page().bubbles[2].id)")
                        for ch in list('พิมพ์สดลื่น'):
                            tab.evaluate(f"""() => {{
                              const ta = document.getElementById('thai');
                              ta.value += {ch!r};
                              ta.dispatchEvent(new Event('input', {{ bubbles: true }}));
                            }}""")
                        pre_style = tab.evaluate("() => { const el = document.querySelectorAll('#overlay .bubble')[2]; return {l: el.style.left, t: el.style.top, w: el.style.width, h: el.style.height, fs: el.style.fontSize}; }")
                        tab.wait_for_timeout(550)
                        post_style = tab.evaluate("() => { const el = document.querySelectorAll('#overlay .bubble')[2]; return {l: el.style.left, t: el.style.top, w: el.style.width, h: el.style.height, fs: el.style.fontSize}; }")
                        self.assertEqual(pre_style, post_style, f'OCR bubble warped after 1st edit: {pre_style} -> {post_style}')
                        self.assertEqual(tab.evaluate("() => window.__e2e.overlayMutations"), 0, 'Fresh OCR typing triggered full overlay DOM rebuild!')
                        self.assertEqual(tab.evaluate("() => window.__e2e.imageFetches.length"), 0, 'Text edit triggered /image refetch!')

                        # 8) Change font & size -> 0 /image refetch!
                        tab.evaluate("""() => {
                          const b = bubble();
                          applyTypographySize(b, 30, true);
                          const fSel = document.getElementById('font');
                          if (fSel && fSel.options.length > 1) {
                            applyTypographyFont(b, fSel.options[1].value);
                          }
                        }""")
                        tab.wait_for_timeout(450)
                        self.assertEqual(tab.evaluate("() => window.__e2e.imageFetches.length"), 0, 'Font/size edit triggered /image refetch!')

                        # 9) Mode J clean (mask_apply) on 720x12,000 -> 0 full-page /image refetch (#artPatches)!
                        tab.keyboard.press('KeyJ')
                        tab.wait_for_function("() => maskEdit === true && maskFreehand === true", timeout=5000)
                        pb = tab.locator('#paint').bounding_box()
                        jx = pb['x'] + pb['width'] * 0.35
                        jy = pb['y'] + 120
                        tab.mouse.move(jx, jy)
                        tab.mouse.down()
                        tab.mouse.move(jx + min(18, pb['width'] * 0.3), jy + 15, steps=4)
                        tab.mouse.up()
                        tab.locator('[data-cmd="maskApply"]').click()
                        tab.wait_for_function("() => !maskEdit && !busy", timeout=10000)
                        tab.wait_for_timeout(250)
                        self.assertEqual(
                            tab.evaluate("() => window.__e2e.imageFetches"),
                            [],
                            'Mode J mask_apply triggered redundant full-page /image refetch!',
                        )
                        self.assertTrue(tab.evaluate("() => !document.getElementById('artPatches').hidden"))

                        # 10) Single-bubble clean on 720x12,000 -> 0 full-page /image refetch (#artPatches)!
                        tab.evaluate("() => selectBubble(page().bubbles[3].id)")
                        tab.evaluate("() => command('clean')")
                        tab.wait_for_function("() => !busy && page()?.cleaned_ids?.includes(page().bubbles[3].id)", timeout=10000)
                        tab.wait_for_timeout(150)
                        self.assertEqual(
                            tab.evaluate("() => window.__e2e.imageFetches"),
                            [],
                            'Single-bubble clean triggered redundant full-page /image refetch!',
                        )

                        # 11) Brush stroke on 720x12,000 with real mouse input + 60fps avgFrame benchmark (< 16.6ms)!
                        tab.keyboard.press('KeyB')
                        tab.wait_for_function("() => brushMode === true", timeout=5000)
                        pb = tab.locator('#paint').bounding_box()
                        sx = pb['x'] + pb['width'] * 0.3
                        sy = pb['y'] + 180
                        ex = pb['x'] + min(pb['width'] * 0.75, pb['width'] * 0.3 + 18)
                        tab.evaluate("""() => {
                          window.__brushFrames = [];
                          window.__brushProbe = true;
                          let lastT = performance.now();
                          function tick(now) {
                            if (!window.__brushProbe) return;
                            const dt = now - lastT;
                            lastT = now;
                            if (dt > 0 && dt < 200) window.__brushFrames.push(dt);
                            requestAnimationFrame(tick);
                          }
                          requestAnimationFrame(tick);
                        }""")
                        tab.mouse.move(sx, sy)
                        tab.mouse.down()
                        for step_i in range(1, 21):
                            cx = sx + (ex - sx) * (step_i / 20.0)
                            cy = sy + step_i * 0.5
                            tab.mouse.move(cx, cy)
                            tab.wait_for_timeout(16)
                        tab.mouse.up()
                        tab.wait_for_timeout(450)
                        perf = tab.evaluate("""() => {
                          window.__brushProbe = false;
                          const fs = window.__brushFrames || [];
                          const avgFrame = fs.length ? (fs.reduce((a, b) => a + b, 0) / fs.length) : 999;
                          const maxFrame = fs.length ? Math.max(...fs) : 999;
                          return { count: fs.length, avgFrame: +avgFrame.toFixed(2), maxFrame: +maxFrame.toFixed(2) };
                        }""")
                        print('IMAGE+OCR 720x12000 E2E PERF:', perf, flush=True)
                        self.assertGreaterEqual(perf['count'], 10)
                        self.assertLess(perf['avgFrame'], 16.6, f'Image+OCR avgFrame exceeded 16.6ms (60fps): {perf}')
                        self.assertEqual(
                            tab.evaluate("() => window.__e2e.imageFetches"),
                            [],
                            'Brush stroke triggered redundant full-page /image refetch!',
                        )
                        self.assertEqual(tab.evaluate("() => window.__e2e.intervals.size"), 0, 'Runaway setInterval timers!')

                        browser.close()
                finally:
                    server.should_exit = True
                    th.join(timeout=5)

                # Verify ZERO HTTP 500s, ZERO tracebacks, ZERO console errors (ignoring expected 400 fetch log if any? Check!)
                self.assertEqual(server_500s, [], f'Server 500 errors: {server_500s}')
                self.assertNotIn('Traceback', err_buf.getvalue(), f'Unexpected server traceback:\n{err_buf.getvalue()}')
                self.assertEqual(page_errors, [], f'Page errors: {page_errors}')
                non_400_console = [m for m in console_errors if 'status of 400' not in m]
                self.assertEqual(non_400_console, [], f'Unexpected console errors: {non_400_console}')


if __name__ == '__main__':
    unittest.main()
