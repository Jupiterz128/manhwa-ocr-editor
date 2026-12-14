"""Unit and Chromium E2E tests for Deskewed Oriented OCR, Local Multi-Pass Retry,
Korean Sanity Cleanup, and Sidebar Low-Confidence Amber Indicator."""
import json
import math
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import frame_geometry as fg
import manhwa_ocr as core
import text_layout as tl
import web_api as studio


def _make_tilted_korean_phone_image(text='오늘 만나요', angle_deg=26.0, size=(720, 720)):
    """Create a realistic tilted phone-screen image with crisp Korean text rotated clockwise by `angle_deg`."""
    page = Image.new('RGB', size, (210, 215, 224))
    card_w, card_h = 340, 110
    card = Image.new('RGBA', (card_w, card_h), (255, 255, 255, 255))
    dr = ImageDraw.Draw(card)
    dr.rectangle((2, 2, card_w - 3, card_h - 3), outline=(170, 175, 185, 255), width=2)
    font_path = Path(r'C:\Windows\Fonts\malgun.ttf')
    font = ImageFont.truetype(str(font_path), 40) if font_path.is_file() else ImageFont.load_default()
    bbox = dr.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    dr.text(((card_w - tw) / 2 - bbox[0], (card_h - th) / 2 - bbox[1]), text, fill=(15, 15, 20, 255), font=font)

    # PIL rotate uses counter-clockwise positive angles, so -angle_deg rotates clockwise (matching CSS rotate(+angle_deg))
    rotated = card.rotate(-angle_deg, resample=Image.Resampling.BICUBIC, expand=True)
    cx, cy = size[0] // 2, size[1] // 2
    px = cx - rotated.width // 2
    py = cy - rotated.height // 2
    page.paste(rotated, (px, py), rotated)

    # Unrotated box centered on the phone screen matching the card dimensions (like drawing with N then rotating to +angle_deg)
    box = [cx - card_w / 2, cy - card_h / 2, cx + card_w / 2, cy + card_h / 2]
    return page, box


def _ink_row_span(pil_im: Image.Image) -> int:
    """Vertical span (px) of dark text ink rows inside a crop (smaller = better horizontal alignment)."""
    gray = np.asarray(pil_im.convert('L'))
    h, w = gray.shape
    ink = gray < 95
    rows = np.flatnonzero(ink.any(axis=1))
    return int(rows[-1] - rows[0] + 1) if rows.size >= 2 else h


class DeskewAndRetryUnitTests(unittest.TestCase):
    def test_oriented_deskew_crop_straightens_26deg_korean_text_and_maps_coords(self):
        page, box = _make_tilted_korean_phone_image('오늘 만나요', angle_deg=26.0)
        b_rot = core.Bubble(box=list(box), custom_rotation=26.0)
        b_flat = core.Bubble(box=list(box), custom_rotation=0.0)

        crop_deskewed, to_page = fg.ocr_crop(page, b_rot, pad=16)
        crop_unrotated, _ = fg.ocr_crop(page, b_flat, pad=16)

        # Output dimensions include >= 16px padding on each side
        self.assertGreaterEqual(crop_deskewed.width, int(box[2] - box[0]) + 32)
        self.assertGreaterEqual(crop_deskewed.height, int(box[3] - box[1]) + 32)

        # Deskewed crop aligns text horizontally -> strictly tighter vertical ink span than unrotated 26° crop
        span_deskewed = _ink_row_span(crop_deskewed)
        span_unrotated = _ink_row_span(crop_unrotated)
        self.assertLess(
            span_deskewed,
            span_unrotated * 0.70,
            f'Expected deskewed span ({span_deskewed}px) << unrotated ({span_unrotated}px)',
        )

        # Center point of deskewed crop maps back to true center of bubble box on original page
        mapped_center = fg.map_points([[crop_deskewed.width * 0.5, crop_deskewed.height * 0.5]], to_page)[0]
        true_cx = (box[0] + box[2]) * 0.5
        true_cy = (box[1] + box[3]) * 0.5
        self.assertLess(math.hypot(mapped_center[0] - true_cx, mapped_center[1] - true_cy), 1.0)

        # Orientation-aware OCR engine simulation: reads accurately ONLY when crop text is horizontal!
        class OrientationSensitiveEngine:
            name = 'FakeRapid'
            signature = 'fake-orient-v1'

            def __init__(self, *args, **kwargs):
                pass

            def read(self, img):
                span = _ink_row_span(img)
                if span <= 58:
                    return [core.Line('오늘 만나요', [20, 20, img.width - 20, img.height - 20], 0.94, self.name)]
                return [core.Line('NCID', [20, 20, img.width - 20, img.height - 20], 0.42, self.name)]

        with tempfile.TemporaryDirectory() as tmp:
            cache = core.OCRCache(Path(tmp) / 'ocr.sqlite3')
            with patch.object(core, 'RapidEngine', OrientationSensitiveEngine):
                pipe = core.LocalPipeline(cache, mode='rapid', lang='ko+en', neural=False)
                txt_rot, conf_rot, low_rot = pipe.ocr_bubble_smart(page, b_rot)
                txt_flat, conf_flat, low_flat = pipe.ocr_bubble_smart(page, b_flat)

        self.assertEqual(txt_rot, '오늘 만나요')
        self.assertGreaterEqual(conf_rot, 0.90)
        self.assertFalse(low_rot)
        self.assertGreater(conf_rot, conf_flat)
        self.assertTrue(low_flat)

    def test_korean_sanity_cleanup_and_suspicious_trigger(self):
        # Cleanup removes stray single Latin/symbol glued onto Hangul
        self.assertEqual(core.clean_korean_ocr_text('네가L...', 'ko+en'), '네가...')
        self.assertEqual(core.clean_korean_ocr_text('우%!', 'ko+en'), '우!')
        self.assertEqual(core.clean_korean_ocr_text('하A아...', 'ko+en'), '하아...')

        # Must NEVER strip valid English words or rank grades!
        for valid in ('ระดับ B', 'OK', 'VIP', 'B', 'S', 'NPC', 'S급 헌터', '네가 OK'):
            self.assertEqual(core.clean_korean_ocr_text(valid, 'ko+en'), valid)

        # Suspicious triggers
        self.assertTrue(core.is_suspicious_ocr('안녕하세요', 0.79, 'ko+en'))
        self.assertTrue(core.is_suspicious_ocr('', 0.95, 'ko+en'))
        self.assertTrue(core.is_suspicious_ocr('!!', 0.92, 'ko+en'))
        self.assertTrue(core.is_suspicious_ocr('NCID', 0.91, 'ko+en'))
        self.assertTrue(core.is_suspicious_ocr('우%!', 0.90, 'ko+en'))
        self.assertTrue(core.is_suspicious_ocr('네가L...', 0.88, 'ko+en'))

        # Clean high-confidence text must NOT trigger retry
        self.assertFalse(core.is_suspicious_ocr('안녕하세요', 0.85, 'ko+en'))
        self.assertFalse(core.is_suspicious_ocr('OK', 0.95, 'ko+en'))
        self.assertFalse(core.is_suspicious_ocr('VIP', 0.93, 'ko+en'))
        self.assertFalse(core.is_suspicious_ocr('NPC', 0.92, 'ko+en'))

    def test_local_multipass_retry_fast_path_retry_passes_and_persistence(self):
        im = Image.new('RGB', (400, 300), (245, 245, 245))

        # 1) Normal high-conf bubble skips Pass A/B/C (engine called exactly once!)
        class CountingGoodEngine:
            name = 'GoodRapid'
            signature = 'good-v1'
            calls = 0

            def __init__(self, *args, **kwargs):
                pass

            def read(self, img):
                CountingGoodEngine.calls += 1
                return [core.Line('괜찮아', [10, 10, 100, 50], 0.95, self.name)]

        # 2) Suspicious bubble where Pass 0 returns garbage 'NCID', Pass B binarized returns '하아...'
        class RetryWinningEngine:
            name = 'RetryRapid'
            signature = 'retry-v1'
            seen_tags = []

            def __init__(self, *args, **kwargs):
                pass

            def read(self, img):
                arr = np.asarray(img.convert('L'))
                # Detect binarized Pass B (only ~0 and ~255 pixels)
                unique_ratio = float(np.mean((arr < 15) | (arr > 240)))
                if unique_ratio > 0.98 and img.width > 200:
                    return [core.Line('하아...', [10, 10, 120, 60], 0.89, self.name)]
                return [core.Line('NCID', [10, 10, 120, 60], 0.54, self.name)]

        # 3) Always-low-conf bubble -> ocr_low_conf=True and ocr_conf=0.62 persisted in SQLite & JSON
        class AlwaysLowEngine:
            name = 'LowRapid'
            signature = 'low-v1'

            def __init__(self, *args, **kwargs):
                pass

            def read(self, img):
                return [core.Line('하융!!', [10, 10, 120, 60], 0.62, self.name)]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            img_path = root / 'p1.png'
            # Draw subtle non-binary gray box so Pass 0 & Pass A aren't binary, while Pass B IS binary
            dr = ImageDraw.Draw(im)
            dr.rectangle((60, 60, 220, 140), fill=(180, 185, 195))
            dr.text((90, 90), 'TEST', fill=(60, 60, 70))
            im.save(img_path)

            # Fast path test
            with patch.object(core, 'RapidEngine', CountingGoodEngine):
                pipe = core.LocalPipeline(core.OCRCache(root / 'c1.sqlite3'), mode='rapid', lang='ko+en', neural=False)
                b1 = core.Bubble(box=[60, 60, 220, 140])
                txt, conf, low = pipe.ocr_bubble_smart(im, b1)
            self.assertEqual(txt, '괜찮아')
            self.assertEqual(CountingGoodEngine.calls, 1)
            self.assertFalse(low)
            self.assertAlmostEqual(conf, 0.95, places=2)

            # Retry pass B recovery test
            with patch.object(core, 'RapidEngine', RetryWinningEngine):
                pipe = core.LocalPipeline(core.OCRCache(root / 'c2.sqlite3'), mode='rapid', lang='ko+en', neural=False)
                b2 = core.Bubble(box=[60, 60, 220, 140])
                txt, conf, low = pipe.ocr_bubble_smart(im, b2)
            self.assertEqual(txt, '하아...')
            self.assertAlmostEqual(conf, 0.89, places=2)
            self.assertFalse(low)

            # Persistence in SQLite & JSON + legacy JSON compatibility + auto-clear on edit + rotation inheritance
            cfg = root / 'font_presets.json'
            tmp_cache = core.OCRCache(root / 'ocr_cache.sqlite3')
            with patch.object(studio, 'ROOT', root / 'store'), \
                 patch.object(studio, 'get_ocr_cache', return_value=tmp_cache), \
                 patch.object(tl, 'presets_config_path', return_value=cfg), \
                 patch.object(core, 'RapidEngine', AlwaysLowEngine):
                studio.pipelines.clear()
                client = TestClient(studio.app)
                hdr = {'x-studio': 'editor'}
                with img_path.open('rb') as fh:
                    up = client.post('/api/projects', files=[('files', ('p1.png', fh, 'image/png'))], headers=hdr)
                self.assertEqual(up.status_code, 200, up.text)
                key = up.json()

                # Add frame -> rotate to 24° -> run ocr_bubble with rotation=24
                r_add = client.post(f'/api/{key}/page/0/add_bubble', json={'box': [60, 60, 220, 140]}, headers=hdr)
                self.assertEqual(r_add.status_code, 200, r_add.text)
                bid = r_add.json()['id']

                r_rot = client.post(f'/api/{key}/page/0/edit', json={'id': bid, 'rotation': 24}, headers=hdr)
                self.assertEqual(r_rot.status_code, 200, r_rot.text)

                r_ocr = client.post(
                    f'/api/{key}/page/0/ocr_bubble',
                    json={'id': bid, 'lang': 'ko+en', 'rotation': 24},
                    headers=hdr,
                )
                self.assertEqual(r_ocr.status_code, 200, r_ocr.text)
                ocr_json = r_ocr.json()
                self.assertAlmostEqual(ocr_json['ocr_conf'], 0.62, places=2)
                self.assertTrue(ocr_json['ocr_low_conf'])

                # Verify SQLite persistence
                ps_sql, ms_sql = studio.load(key)
                b_sql = ps_sql[0].bubbles[0]
                self.assertAlmostEqual(b_sql.custom_rotation, 24.0, places=1)
                self.assertAlmostEqual(b_sql.ocr_conf, 0.62, places=2)
                self.assertTrue(b_sql.ocr_low_conf)

                # Verify JSON persistence + legacy JSON without ocr_conf/ocr_low_conf
                jp = root / 'proj.json'
                studio._write_json_project_file(jp, ps_sql, ms_sql, 'test', '1. มังฮวาเกาหลี')
                data = json.loads(jp.read_text(encoding='utf-8'))
                ps_json, _, _ = core.read_project_pages(data, jp)
                self.assertTrue(ps_json[0].bubbles[0].ocr_low_conf)
                self.assertAlmostEqual(ps_json[0].bubbles[0].ocr_conf, 0.62, places=2)

                # Strip fields to simulate legacy project.json
                data['pages'][0]['bubbles'][0].pop('ocr_conf', None)
                data['pages'][0]['bubbles'][0].pop('ocr_low_conf', None)
                ps_legacy, _, _ = core.read_project_pages(data, jp)
                self.assertFalse(ps_legacy[0].bubbles[0].ocr_low_conf)

                # Typing Thai translation clears ocr_low_conf AND inherits rotation=24°!
                r_tr = client.post(
                    f'/api/{key}/page/0/edit',
                    json={'id': bid, 'translation': 'ข้อความเอียงทดสอบ'},
                    headers=hdr,
                )
                self.assertEqual(r_tr.status_code, 200, r_tr.text)
                ps_after, _ = studio.load(key)
                b_after = ps_after[0].bubbles[0]
                self.assertFalse(b_after.ocr_low_conf)
                self.assertAlmostEqual(float(b_after.text_layer.get('rotation', 0)), 24.0, places=1)
                studio.pipelines.clear()


@unittest.skipUnless(os.environ.get('TEST_STUDIO_BROWSER') == '1', 'opt-in Chromium browser test')
class DeskewOcrAndSidebarIndicatorBrowserTests(unittest.TestCase):
    def test_browser_n_frame_rotate_deskew_ocr_and_amber_indicator(self):
        import uvicorn
        from playwright.sync_api import sync_playwright

        class LowConfMockEngine:
            name = 'MockRapid'
            signature = 'mock-browser-low-v1'

            def __init__(self, *args, **kwargs):
                pass

            def read(self, img):
                return [core.Line('하융!!', [12, 12, max(40, img.width - 12), max(30, img.height - 12)], 0.62, self.name)]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / 'font_presets.json'
            img_path = root / 'tilted.png'
            page_im, _ = _make_tilted_korean_phone_image('오늘 만나요', angle_deg=25.0)
            page_im.save(img_path)

            tmp_cache = core.OCRCache(root / 'ocr_cache.sqlite3')
            with patch.object(studio, 'ROOT', root / 'store'), \
                 patch.object(studio, 'get_ocr_cache', return_value=tmp_cache), \
                 patch.object(tl, 'presets_config_path', return_value=cfg), \
                 patch.object(core, 'RapidEngine', LowConfMockEngine):
                studio.pipelines.clear()
                client = TestClient(studio.app)
                hdr = {'x-studio': 'editor'}
                with img_path.open('rb') as fh:
                    up = client.post('/api/projects', files=[('files', ('tilted.png', fh, 'image/png'))], headers=hdr)
                self.assertEqual(up.status_code, 200, up.text)
                key = up.json()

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
                        url = f'http://127.0.0.1:{sock.getsockname()[1]}/'

                        with sync_playwright() as pw:
                            browser = pw.chromium.launch()
                            context = browser.new_context(viewport={'width': 1366, 'height': 768})
                            tab = context.new_page()
                            errors = []
                            ocr_payloads = []
                            tab.on('pageerror', lambda err: errors.append(f'pageerror: {err}'))
                            tab.on('console', lambda msg: errors.append(f'console.{msg.type}: {msg.text}') if msg.type == 'error' else None)

                            def capture_ocr_req(req):
                                if req.method == 'POST' and req.url.endswith('/ocr_bubble'):
                                    try:
                                        ocr_payloads.append(json.loads(req.post_data or '{}'))
                                    except Exception:
                                        ocr_payloads.append({})

                            tab.on('request', capture_ocr_req)

                            tab.goto(url, wait_until='domcontentloaded')
                            tab.wait_for_function("() => document.querySelectorAll('#presetSelect option').length >= 2")
                            tab.evaluate(f"() => project({key!r}, 'Deskew E2E')")
                            tab.wait_for_function(
                                "() => !!page() && document.getElementById('art')?.complete && document.getElementById('art')?.naturalWidth === 720",
                                timeout=15000,
                            )

                            # 1) Press N to enter draw-frame mode and drag to create a new frame
                            tab.keyboard.press('n')
                            tab.wait_for_function("() => drawFrame === true", timeout=5000)
                            st_box = tab.locator('#stage').bounding_box()
                            self.assertIsNotNone(st_box)
                            sx0 = st_box['x'] + st_box['width'] * 0.25
                            sy0 = st_box['y'] + st_box['height'] * 0.35
                            sx1 = st_box['x'] + st_box['width'] * 0.75
                            sy1 = st_box['y'] + st_box['height'] * 0.65
                            tab.mouse.move(sx0, sy0)
                            tab.mouse.down()
                            tab.mouse.move(sx1, sy1, steps=6)
                            tab.mouse.up()

                            # Wait for newly created frame to appear & have .rot-zone handles immediately!
                            tab.locator('#overlay .bubble.selected .rot-zone').first.wait_for(state='visible', timeout=10000)
                            self.assertEqual(tab.locator('#overlay .bubble.selected .rot-zone').count(), 4)

                            # 2) Rotate the frame to 25° via inspector angle input (and verify live CSS transform!)
                            tab.locator('#rotation').fill('25')
                            tab.locator('#rotation').dispatch_event('change')
                            tab.wait_for_function(
                                "() => (document.querySelector('#overlay .bubble.selected')?.style.transform || '').includes('rotate(25deg)')",
                                timeout=5000,
                            )

                            # 3) Click RapidOCR on the rotated frame -> verify rotation=25 sent to Backend & amber dot shown!
                            tab.locator('[data-cmd=rapidBubble]').click()
                            tab.locator('#layers .ocr-warn-dot').first.wait_for(state='visible', timeout=10000)

                            self.assertGreaterEqual(len(ocr_payloads), 1)
                            self.assertAlmostEqual(float(ocr_payloads[-1].get('rotation', 0)), 25.0, places=1)

                            tip = tab.locator('#layers .ocr-warn-dot').first.get_attribute('title') or ''
                            self.assertIn('OCR ความมั่นใจต่ำ', tip)
                            self.assertIn('62%', tip)

                            # 4) Edit text in #source -> amber indicator disappears immediately!
                            tab.locator('#source').fill('오늘 만나요')
                            tab.locator('#source').dispatch_event('input')
                            tab.wait_for_function("() => document.querySelectorAll('#layers .ocr-warn-dot').length === 0", timeout=5000)

                            # 5) Type Thai text into #thai -> Thai text inherits rotation=25° automatically!
                            tab.locator('#thai').fill('วันนี้เจอกันนะ')
                            tab.locator('#thai').dispatch_event('input')
                            tab.wait_for_timeout(450)
                            tab.evaluate("() => flush()")
                            tab.wait_for_timeout(200)
                            ps_end, _ = studio.load(key)
                            self.assertEqual(len(ps_end[0].bubbles), 1)
                            self.assertFalse(ps_end[0].bubbles[0].ocr_low_conf)
                            self.assertAlmostEqual(float(ps_end[0].bubbles[0].text_layer.get('rotation', 0)), 25.0, places=1)

                            self.assertEqual(errors, [])
                            context.close()
                            browser.close()
                    finally:
                        server.should_exit = True
                        thread.join(10)
                        studio.pipelines.clear()


if __name__ == '__main__':
    unittest.main()
