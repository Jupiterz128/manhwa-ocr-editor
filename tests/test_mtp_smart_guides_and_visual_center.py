"""Tests for external .mtp Smart Guides on first drag, visual_center Leak Guard, and Shift+C safety."""
import base64
import io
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

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import manhwa_ocr as core
import web_api as studio
from text_layout import FONT_NAME, compute_bubble_visual_center


def _png_data_url(im: Image.Image) -> str:
    buf = io.BytesIO()
    im.save(buf, format='PNG', compress_level=1)
    return 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode('ascii')


def _build_external_mtp_fixture(tmp_dir: Path, width: int = 720, height: int = 1600):
    """Build a realistic external .mtp file (already cleaned & typeset, NO studioTextLayer)
    containing:
      - B0: Closed oval bubble with long speech tail (center 170, 180; tail to 340, 320)
      - B1: Open-bordered bubble sitting on pure white page background (prone to flood-fill leak!)
      - B2: External .mtp bubble where textLayersData (x, y) was moved away from raw tsData OCR box
      - B3: Closed standard oval bubble on right side for alignment & Smart Guides reference
    """
    im = Image.new('RGB', (width, height), (255, 255, 255))
    dr = ImageDraw.Draw(im)

    # Top gray panel background around B0 & B3 so B0 and B3 are genuinely enclosed bubbles,
    # while lower half (y >= 460) is pure white page background for the open-border leak test!
    dr.rectangle((0, 0, width, 450), fill=(205, 210, 218))

    # B0: Closed oval at (70..270, 100..260) -> true center (170, 180), long tail to (345, 325)
    dr.ellipse((70, 100, 270, 260), fill=(255, 255, 255), outline=(14, 14, 14), width=4)
    dr.polygon([(235, 215), (345, 325), (198, 245)], fill=(255, 255, 255), outline=(14, 14, 14))
    dr.line([(235, 215), (345, 325), (198, 245)], fill=(14, 14, 14), width=4)
    dr.ellipse((75, 105, 265, 255), fill=(255, 255, 255))

    # B3: Closed oval on right at (440..640, 130..270) -> true center (540, 200)
    dr.ellipse((440, 130, 640, 270), fill=(255, 255, 255), outline=(14, 14, 14), width=4)

    # B1: Open-bordered bubble on pure white page background at [80, 560, 260, 680]
    # (Partial arc only — wide gap open into the entire pure white bottom of the page!)
    dr.arc((80, 560, 260, 680), start=190, end=350, fill=(20, 20, 20), width=4)

    # B2: Closed oval at (420..620, 560..690) -> true center (520, 625)
    # In external .mtp, tsData had a stale/shifted OCR box at [100, 950, 220, 1030],
    # while textLayersData placed the typeset text at (520, 625) inside the real oval!
    dr.rectangle((390, 530, 650, 720), fill=(205, 210, 218))
    dr.ellipse((420, 560, 620, 690), fill=(255, 255, 255), outline=(14, 14, 14), width=4)

    # Simulate an inpaint clean patch over B0 (already cleaned in external tool)
    patch_im = Image.new('RGBA', (90, 50), (255, 255, 255, 255))

    page_name = '01_ext.png'
    mtp_payload = {
        'version': '1.0.0',
        'currentMode': 'ts',
        'currentFileIndex': 0,
        'files': [{
            'name': page_name,
            'type': 'image/png',
            'width': width,
            'height': height,
            'dataUrl': _png_data_url(im),
        }],
        'fontRegistry': {'normal': FONT_NAME},
        'ocrData': {page_name: []},
        'tsData': {
            page_name: [
                {
                    'id': 'inp_1',
                    'type': 'inpaint',
                    'targetLayerId': 'ts_0',
                    'inpaintModel': 'lama',
                    'patchUrl': _png_data_url(patch_im),
                    'patchRect': [125, 155, 215, 205],
                    'inpaintVisible': True,
                    'visible': True,
                },
                {
                    'id': 'ts_0',
                    'type': 'text',
                    'box': [[70, 100], [345, 100], [345, 325], [70, 325]],
                    'originalText': '안녕',
                    'translation': 'บับเบิลมีหาง',
                    'fontType': 'normal',
                    'targetLayerId': 'tl_0',
                    'visible': True,
                },
                {
                    'id': 'ts_1',
                    'type': 'text',
                    'box': [80, 560, 260, 680],
                    'originalText': '오픈',
                    'translation': 'บับเบิลขอบเปิด',
                    'fontType': 'normal',
                    'targetLayerId': 'tl_1',
                    'visible': True,
                },
                {
                    'id': 'ts_2',
                    'type': 'text',
                    'box': [100, 950, 220, 1030],  # stale/shifted OCR box in external .mtp
                    'originalText': '이동',
                    'translation': 'ข้อความย้ายแล้ว',
                    'fontType': 'normal',
                    'targetLayerId': 'tl_2',
                    'visible': True,
                },
                {
                    'id': 'ts_3',
                    'type': 'text',
                    'box': [440, 130, 640, 270],
                    'originalText': '오른쪽',
                    'translation': 'กรอบอ้างอิงขวา',
                    'fontType': 'normal',
                    'targetLayerId': 'tl_3',
                    'visible': True,
                },
            ],
        },
        'textLayersData': {
            page_name: [
                {
                    'id': 'tl_0',
                    'type': 'text',
                    'text': 'บับเบิลมีหาง',
                    'x': 230,  # deliberately off visual center (170, 180) so Shift+C visibly centers it
                    'y': 220,
                    'boxWidth': 275,
                    'boxHeight': 225,
                    'fontSize': 24,
                    'fontType': 'normal',
                    'fontFamily': FONT_NAME,
                    'visible': True,
                },
                {
                    'id': 'tl_1',
                    'type': 'text',
                    'text': 'บับเบิลขอบเปิด',
                    'x': 170,
                    'y': 620,
                    'boxWidth': 180,
                    'boxHeight': 120,
                    'fontSize': 24,
                    'fontType': 'normal',
                    'fontFamily': FONT_NAME,
                    'visible': True,
                },
                {
                    'id': 'tl_2',
                    'type': 'text',
                    'text': 'ข้อความย้ายแล้ว',
                    'x': 520,
                    'y': 625,
                    'boxWidth': 200,
                    'boxHeight': 130,
                    'fontSize': 24,
                    'fontType': 'normal',
                    'fontFamily': FONT_NAME,
                    'visible': True,
                },
                {
                    'id': 'tl_3',
                    'type': 'text',
                    'text': 'กรอบอ้างอิงขวา',
                    'x': 540,
                    'y': 200,
                    'boxWidth': 200,
                    'boxHeight': 140,
                    'fontSize': 24,
                    'fontType': 'normal',
                    'fontFamily': FONT_NAME,
                    'visible': True,
                },
            ],
        },
    }
    mtp_path = tmp_dir / 'external_clean.mtp'
    mtp_path.write_text(json.dumps(mtp_payload, ensure_ascii=False), encoding='utf-8')
    return mtp_path, im


class MtpLeakGuardAndNormalizationTests(unittest.TestCase):
    def test_leak_guard_prevents_floodfill_escape_while_preserving_closed_bubbles(self):
        # 1. Open bubble leaking into pure white page background -> exact geometric center fallback
        im_open = Image.new('RGB', (720, 1200), (255, 255, 255))
        dr = ImageDraw.Draw(im_open)
        dr.arc((90, 200, 250, 310), start=185, end=355, fill=(15, 15, 15), width=4)
        b_open = core.Bubble(box=[90, 200, 250, 310], frame_type='normal')
        vc_open = compute_bubble_visual_center(im_open, b_open, use_segmenter=False)
        self.assertEqual(vc_open, [170.0, 255.0])

        # 2. Corner/edge open bubble touching 2 ROI borders (top + left page edges) -> fallback
        im_corner = Image.new('RGB', (500, 500), (255, 255, 255))
        dr_c = ImageDraw.Draw(im_corner)
        dr_c.rectangle((260, 0, 500, 500), fill=(40, 40, 40))
        dr_c.rectangle((0, 260, 500, 500), fill=(40, 40, 40))
        b_corner = core.Bubble(box=[10, 10, 110, 90], frame_type='normal')
        vc_corner = compute_bubble_visual_center(im_corner, b_corner, use_segmenter=False)
        self.assertEqual(vc_corner, [60.0, 50.0])

        # 3. Enclosed leak (> 2.2x bubble_box area and centroid outside bubble_box) -> fallback
        im_giant = Image.new('RGB', (720, 720), (30, 30, 30))
        dr_g = ImageDraw.Draw(im_giant)
        # Small bubble box at [100, 200, 180, 270] connected by an open side to a giant enclosed white cavity [180..400, 140..360]
        dr_g.rectangle((95, 195, 185, 275), fill=(255, 255, 255))
        dr_g.rectangle((175, 130, 420, 370), fill=(255, 255, 255))
        b_leak = core.Bubble(box=[100, 200, 180, 270], frame_type='normal')
        vc_leak = compute_bubble_visual_center(im_giant, b_leak, use_segmenter=False)
        self.assertEqual(vc_leak, [140.0, 235.0])
        self.assertTrue(100.0 <= vc_leak[0] <= 180.0 and 200.0 <= vc_leak[1] <= 270.0)

        # 4. Closed oval bubble with long tail -> distanceTransform STILL centers accurately!
        im_closed = Image.new('RGB', (600, 500), (205, 210, 218))
        dr_o = ImageDraw.Draw(im_closed)
        dr_o.ellipse((80, 80, 280, 240), fill=(255, 255, 255), outline=(12, 12, 12), width=4)
        dr_o.polygon([(245, 198), (440, 380), (208, 226)], fill=(255, 255, 255), outline=(12, 12, 12))
        dr_o.line([(245, 198), (440, 380), (208, 226)], fill=(12, 12, 12), width=4)
        dr_o.ellipse((85, 85, 275, 235), fill=(255, 255, 255))
        b_closed = core.Bubble(box=[80, 80, 440, 380], frame_type='normal')
        vc_closed = compute_bubble_visual_center(im_closed, b_closed, use_segmenter=False)
        self.assertLess(math.hypot(vc_closed[0] - 180.0, vc_closed[1] - 160.0), 5.0)

    def test_external_mtp_normalization_smartstitch_and_apply_font_preset(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            mtp_path, _ = _build_external_mtp_fixture(tdir)
            pages, _, _ = core.read_mtp(mtp_path, threading.Event(), lambda _: None, tdir / 'ext_unpack')
            self.assertEqual(len(pages), 1)
            bubbles = pages[0].bubbles
            self.assertEqual(len(bubbles), 4)

            by_trn = {b.translation: b for b in bubbles}
            # Every bubble from external .mtp must have normalized box, bubble_box, text_layer.box, and editor_box!
            for b in bubbles:
                self.assertEqual(len(b.box), 4)
                self.assertLess(b.box[0], b.box[2])
                self.assertLess(b.box[1], b.box[3])
                self.assertIsInstance(b.text_layer, dict)
                self.assertEqual(len(b.text_layer.get('box', [])), 4)
                self.assertEqual(len(b.text_layer.get('bubble_box', [])), 4)
                self.assertEqual(len(b.text_layer.get('editor_box', [])), 4)
                self.assertEqual(b.text_layer['bubble_box'], [float(v) for v in b.box])

            # Moved external .mtp bubble (B2) must be reconciled around textLayersData (520, 625), NOT stale (100, 950)!
            b_moved = by_trn['ข้อความย้ายแล้ว']
            mcx = (b_moved.box[0] + b_moved.box[2]) * 0.5
            mcy = (b_moved.box[1] + b_moved.box[3]) * 0.5
            self.assertAlmostEqual(mcx, 520.0, delta=2.0)
            self.assertAlmostEqual(mcy, 625.0, delta=2.0)

            with patch.object(studio, 'ROOT', tdir / 'studio_root'), patch.dict(
                os.environ, {'MANHWA_DISABLE_BUBBLE_SEG': '1'}
            ):
                studio._VISUAL_CENTER_CACHE.clear()
                studio.save('mtp_norm', 'External MTP', pages, {})
                client = TestClient(studio.app)

                # On-demand visual-centers must keep open bubble strictly inside box & center closed oval accurately!
                vc_resp = client.post(
                    '/api/mtp_norm/page/0/visual-centers',
                    json={},
                    headers={'x-studio': 'editor'},
                )
                self.assertEqual(vc_resp.status_code, 200, vc_resp.text)
                vc_map = vc_resp.json()['visual_centers']

                vc_tail = vc_map[by_trn['บับเบิลมีหาง'].id]
                self.assertLess(math.hypot(vc_tail[0] - 170.0, vc_tail[1] - 180.0), 6.0)

                b_open = by_trn['บับเบิลขอบเปิด']
                vc_open = vc_map[b_open.id]
                self.assertEqual(vc_open, [170.0, 620.0])
                self.assertTrue(b_open.box[0] <= vc_open[0] <= b_open.box[2])
                self.assertTrue(b_open.box[1] <= vc_open[1] <= b_open.box[3])

                vc_moved = vc_map[b_moved.id]
                self.assertLess(math.hypot(vc_moved[0] - 520.0, vc_moved[1] - 625.0), 8.0)

                # SmartStitch + Apply Font Preset must continue to work 100% cleanly!
                st_res = studio.stitch_project('mtp_norm', {'height': 3000, 'width': 720})
                st_key = st_res['key']
                st_pages, _ = studio.load(st_key)
                self.assertEqual(len(st_pages), 1)
                self.assertEqual(len(st_pages[0].bubbles), 4)

                ap_res = studio.apply_font_preset(st_key, {'preset': '1. มังฮวาเกาหลี', 'all_pages': True})
                self.assertEqual(ap_res['laid_out'], 4, ap_res)
                self.assertEqual(ap_res['failed'], 0, ap_res)


@unittest.skipUnless(os.getenv('TEST_STUDIO_BROWSER') == '1', 'requires Chromium')
class MtpSmartGuidesAndShiftCChromiumTests(unittest.TestCase):
    def test_chromium_external_mtp_first_drag_smart_guides_and_safe_shift_c(self):
        import uvicorn
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            mtp_path, _ = _build_external_mtp_fixture(tdir, width=720, height=1600)

            with patch.object(studio, 'ROOT', tdir / 'studio_root'), patch.dict(
                os.environ, {'MANHWA_DISABLE_BUBBLE_SEG': '1'}
            ):
                studio._VISUAL_CENTER_CACHE.clear()
                client = TestClient(studio.app)
                with mtp_path.open('rb') as fh:
                    up = client.post(
                        '/api/projects',
                        files=[('files', ('external_clean.mtp', fh, 'application/octet-stream'))],
                        headers={'x-studio': 'editor'},
                    )
                self.assertEqual(up.status_code, 200, up.text)
                proj_key = up.json()

                sock = socket.socket()
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
                sock.close()

                srv = uvicorn.Server(uvicorn.Config(studio.app, host='127.0.0.1', port=port, log_level='error'))
                th = threading.Thread(target=srv.run, daemon=True)
                th.start()
                deadline = time.time() + 10
                while not srv.started and time.time() < deadline:
                    time.sleep(0.05)

                console_errors = []
                page_errors = []
                try:
                    with sync_playwright() as p:
                        browser = p.chromium.launch(headless=True)
                        ctx = browser.new_context(viewport={'width': 1366, 'height': 860})
                        tab = ctx.new_page()
                        tab.on('console', lambda m: console_errors.append(m.text) if m.type == 'error' else None)
                        tab.on('pageerror', lambda e: page_errors.append(str(e)))

                        # Delay /visual-centers slightly during first drag check so we prove Smart Guides
                        # work IMMEDIATELY even while visual_center is still null!
                        vc_gate = {'delay': True}

                        def _route_vc(route):
                            if vc_gate['delay']:
                                time.sleep(0.6)
                            route.continue_()

                        tab.route('**/visual-centers', _route_vc)

                        tab.goto(f'http://127.0.0.1:{port}/', wait_until='domcontentloaded')
                        tab.evaluate(f"() => project({proj_key!r}, 'external_clean.mtp')")
                        tab.wait_for_function(
                            "() => !!page() && page().bubbles.length === 4 && document.getElementById('art')?.complete && document.getElementById('art')?.naturalWidth === 720",
                            timeout=15000,
                        )

                        # 1. Verify #smartGuides dimensions synced to #stage immediately on .mtp open
                        sg_dims = tab.evaluate("""() => {
                            const st = document.getElementById('stage');
                            const sg = document.getElementById('smartGuides');
                            return {
                                stW: parseFloat(st.style.width || '0'),
                                stH: parseFloat(st.style.height || '0'),
                                sgW: parseFloat(sg.style.width || '0'),
                                sgH: parseFloat(sg.style.height || '0'),
                                nullVcCount: page().bubbles.filter(b => b.visual_center == null).length,
                            };
                        }""")
                        self.assertGreater(sg_dims['stW'], 0)
                        self.assertAlmostEqual(sg_dims['sgW'], sg_dims['stW'], delta=1.0)
                        self.assertAlmostEqual(sg_dims['sgH'], sg_dims['stH'], delta=1.0)

                        # 2. Enter Move mode (V) WITHOUT pressing Shift+C first, force visual_center=null
                        #    to simulate precompute still in flight, and drag B3 toward page center (360)!
                        tab.evaluate("""() => {
                            for (const b of page().bubbles) {
                                b.visual_center = null;
                                if (b.text_layer) delete b.text_layer.visual_center;
                            }
                            view = 'thai';
                            move = true;
                            zoom = 1;
                            draw();
                            bars();
                            const vp = document.getElementById('viewport');
                            const st = document.getElementById('stage');
                            const vr = vp.getBoundingClientRect();
                            const sr = st.getBoundingClientRect();
                            vp.scrollTop += (sr.top - vr.top - 56);
                            vp.scrollLeft += (sr.left + 360 - (vr.left + vr.width / 2));
                        }""")
                        tab.wait_for_timeout(60)

                        b_right_id = tab.evaluate("() => page().bubbles.find(b => b.translation === 'กรอบอ้างอิงขวา').id")
                        tab.evaluate(f"() => selectBubble({b_right_id!r}, false)")
                        tab.wait_for_timeout(40)

                        b_right_rect = tab.evaluate(f"() => bounds(page().bubbles.find(b => b.id === {b_right_id!r}))")
                        start_cx = (b_right_rect[0] + b_right_rect[2]) * 0.5
                        start_cy = (b_right_rect[1] + b_right_rect[3]) * 0.5
                        orig = tab.evaluate("() => { const r = document.getElementById('stage').getBoundingClientRect(); return { left: r.left, top: r.top }; }")

                        # Drag B3 from cx=540 to raw cx=363 (within 6px of pageCenterX=360) on VERY FIRST drag!
                        tab.mouse.move(orig['left'] + start_cx, orig['top'] + start_cy)
                        tab.mouse.down()
                        tab.mouse.move(orig['left'] + 363, orig['top'] + start_cy, steps=6)
                        tab.wait_for_timeout(60)

                        first_drag_sg = tab.evaluate(f"""() => {{
                            const vis = el => !!el && getComputedStyle(el).display !== 'none';
                            const b = page().bubbles.find(x => x.id === {b_right_id!r});
                            const r = bounds(b);
                            return {{
                                rootVisible: vis(document.getElementById('smartGuides')),
                                centerVisible: vis(document.getElementById('sgCenterBadge')),
                                vCount: [0, 1].map(i => document.getElementById('sgV' + i)).filter(vis).length,
                                cx: (r[0] + r[2]) / 2,
                            }};
                        }}""")
                        self.assertTrue(first_drag_sg['rootVisible'], 'Smart Guides MUST appear on first drag after opening .mtp!')
                        self.assertTrue(first_drag_sg['centerVisible'], 'Page center guide MUST appear even when visual_center is null!')
                        self.assertGreaterEqual(first_drag_sg['vCount'], 1)
                        self.assertAlmostEqual(first_drag_sg['cx'], 360.0, delta=0.8)

                        tab.mouse.up()
                        tab.wait_for_timeout(50)

                        # 3. Allow precompute to finish and verify Shift+C on:
                        #    (a) open-bordered bubble on white page background -> MUST NOT fly outside its box!
                        #    (b) moved external .mtp bubble -> MUST stay inside its normalized bubble!
                        #    (c) closed oval bubble with long tail -> MUST center accurately at ~(170, 180)!
                        vc_gate['delay'] = False
                        tab.evaluate("() => schedulePageVisualCentersPrecompute(n, 0)")
                        tab.wait_for_function(
                            "() => page().bubbles.every(b => Array.isArray(b.visual_center) && b.visual_center.length === 2)",
                            timeout=10000,
                        )

                        # (a) Shift+C on open-bordered bubble on white background
                        b_open_id = tab.evaluate("() => page().bubbles.find(b => b.translation === 'บับเบิลขอบเปิด').id")
                        tab.evaluate(f"() => selectBubble({b_open_id!r}, false)")
                        tab.wait_for_timeout(40)
                        tab.keyboard.press('Shift+C')
                        tab.wait_for_timeout(160)
                        open_after = tab.evaluate(f"""() => {{
                            const b = page().bubbles.find(x => x.id === {b_open_id!r});
                            const r = bounds(b);
                            return {{ box: b.box, cx: (r[0] + r[2]) / 2, cy: (r[1] + r[3]) / 2 }};
                        }}""")
                        self.assertTrue(open_after['box'][0] <= open_after['cx'] <= open_after['box'][2], open_after)
                        self.assertTrue(open_after['box'][1] <= open_after['cy'] <= open_after['box'][3], open_after)
                        self.assertAlmostEqual(open_after['cx'], 170.0, delta=2.0)
                        self.assertAlmostEqual(open_after['cy'], 620.0, delta=2.0)

                        # (b) Shift+C on moved external .mtp bubble
                        b_moved_id = tab.evaluate("() => page().bubbles.find(b => b.translation === 'ข้อความย้ายแล้ว').id")
                        tab.evaluate(f"() => selectBubble({b_moved_id!r}, false)")
                        tab.wait_for_timeout(40)
                        tab.keyboard.press('Shift+C')
                        tab.wait_for_timeout(160)
                        moved_after = tab.evaluate(f"""() => {{
                            const b = page().bubbles.find(x => x.id === {b_moved_id!r});
                            const r = bounds(b);
                            return {{ box: b.box, cx: (r[0] + r[2]) / 2, cy: (r[1] + r[3]) / 2 }};
                        }}""")
                        self.assertLess(math.hypot(moved_after['cx'] - 520.0, moved_after['cy'] - 625.0), 10.0, moved_after)

                        # (c) Shift+C on closed oval bubble with long tail
                        b_tail_id = tab.evaluate("() => page().bubbles.find(b => b.translation === 'บับเบิลมีหาง').id")
                        tab.evaluate(f"() => selectBubble({b_tail_id!r}, false)")
                        tab.wait_for_timeout(40)
                        tab.keyboard.press('Shift+C')
                        tab.wait_for_timeout(160)
                        tail_after = tab.evaluate(f"""() => {{
                            const b = page().bubbles.find(x => x.id === {b_tail_id!r});
                            const r = bounds(b);
                            return {{ box: b.box, cx: (r[0] + r[2]) / 2, cy: (r[1] + r[3]) / 2 }};
                        }}""")
                        self.assertLess(math.hypot(tail_after['cx'] - 170.0, tail_after['cy'] - 180.0), 6.0, tail_after)

                        browser.close()
                finally:
                    srv.should_exit = True
                    th.join(timeout=5)

                self.assertEqual(console_errors, [], f'Console errors: {console_errors}')
                self.assertEqual(page_errors, [], f'Page errors: {page_errors}')


if __name__ == '__main__':
    unittest.main()
