"""Tests for bubble visual center (distanceTransform), Bubble-Center Snap (+), Shift+C, and 30-bubble UI perf."""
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

import numpy as np
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import manhwa_ocr as core
import web_api as studio
from text_layout import FONT_NAME, compute_bubble_visual_center, layout_text


def _make_long_tail_bubble_image(size=(600, 500)):
    im = Image.new('RGB', size, (205, 210, 218))
    d = ImageDraw.Draw(im)
    # Oval body centered at (180, 160), rx=100, ry=80
    d.ellipse((80, 80, 280, 240), fill=(255, 255, 255), outline=(12, 12, 12), width=4)
    # Long pointed tail reaching far down-right to (440, 380)
    d.polygon([(245, 198), (440, 380), (208, 226)], fill=(255, 255, 255), outline=(12, 12, 12))
    d.line([(245, 198), (440, 380), (208, 226)], fill=(12, 12, 12), width=4)
    # Open the tail root cleanly into the oval interior
    d.ellipse((85, 85, 275, 235), fill=(255, 255, 255))
    return im, [80, 80, 440, 380], (180.0, 160.0)


def _make_spiky_shout_bubble_image(size=(600, 500)):
    im = Image.new('RGB', size, (190, 195, 205))
    d = ImageDraw.Draw(im)
    cx, cy = 270.0, 235.0
    pts = []
    for k in range(24):
        ang = k * (2.0 * math.pi / 24.0)
        if k % 2 == 0:
            # Asymmetric long shout spikes on the right / lower-right
            r = 185.0 if (-0.45 < ang < 1.25) else 102.0
        else:
            r = 72.0
        pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    d.polygon(pts, fill=(255, 255, 255), outline=(12, 12, 12))
    d.line(pts + [pts[0]], fill=(12, 12, 12), width=4)
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    box = [int(math.floor(min(xs))), int(math.floor(min(ys))), int(math.ceil(max(xs))), int(math.ceil(max(ys)))]
    return im, box, (cx, cy)


def _make_crooked_bubble_image(size=(520, 460)):
    im = Image.new('RGB', size, (198, 200, 206))
    d = ImageDraw.Draw(im)
    poly = [(125, 125), (295, 95), (355, 185), (320, 300), (175, 310), (100, 225)]
    d.polygon(poly, fill=(255, 255, 255), outline=(15, 15, 15))
    d.line(poly + [poly[0]], fill=(15, 15, 15), width=4)
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    box = [min(xs), min(ys), max(xs), max(ys)]
    return im, box, poly


class VisualCenterAlgorithmTests(unittest.TestCase):
    def test_visual_center_four_bubble_shapes_and_seg_mask(self):
        # 1. Oval bubble with long pointed speech tail -> ignores tail!
        im1, box1, (tx1, ty1) = _make_long_tail_bubble_image()
        b1 = core.Bubble(box=box1, frame_type='normal')
        vc1 = compute_bubble_visual_center(im1, b1, use_segmenter=False)
        bbox_cx1 = (box1[0] + box1[2]) * 0.5
        bbox_cy1 = (box1[1] + box1[3]) * 0.5
        self.assertGreater(math.hypot(bbox_cx1 - tx1, bbox_cy1 - ty1), 60.0)
        self.assertLess(math.hypot(vc1[0] - tx1, vc1[1] - ty1), 5.0, f'Tail pulled center: {vc1}')

        # 2. Asymmetric spiky shout bubble -> ignores asymmetric jagged spikes!
        im2, box2, (tx2, ty2) = _make_spiky_shout_bubble_image()
        b2 = core.Bubble(box=box2, frame_type='shout')
        vc2 = compute_bubble_visual_center(im2, b2, use_segmenter=False)
        bbox_cx2 = (box2[0] + box2[2]) * 0.5
        bbox_cy2 = (box2[1] + box2[3]) * 0.5
        self.assertGreater(math.hypot(bbox_cx2 - tx2, bbox_cy2 - ty2), 25.0)
        self.assertLess(math.hypot(vc2[0] - tx2, vc2[1] - ty2), 6.0, f'Spikes pulled center: {vc2}')

        # 3. Crooked / irregular hand-drawn bubble -> stays smoothly centered inside the core
        im3, box3, _ = _make_crooked_bubble_image()
        b3 = core.Bubble(box=box3, frame_type='normal')
        vc3 = compute_bubble_visual_center(im3, b3, use_segmenter=False)
        self.assertGreater(vc3[0], 195.0)
        self.assertLess(vc3[0], 260.0)
        self.assertGreater(vc3[1], 175.0)
        self.assertLess(vc3[1], 235.0)
        # Pixel at visual center must be pure white bubble interior
        px = im3.getpixel((int(round(vc3[0])), int(round(vc3[1]))))
        self.assertGreater(min(px), 240)

        # 4. Floating / borderless text -> safe fallback to exact geometric center of bubble.box
        im4 = Image.new('RGB', (500, 400), (235, 238, 242))
        b4_explicit = core.Bubble(box=[120, 110, 300, 190], frame_type='floating')
        b4_open = core.Bubble(box=[120, 110, 300, 190], frame_type='normal')
        self.assertEqual(compute_bubble_visual_center(im4, b4_explicit, use_segmenter=False), [210.0, 150.0])
        self.assertEqual(compute_bubble_visual_center(im4, b4_open, use_segmenter=False), [210.0, 150.0])

        # 5. Explicit YOLO / segment mask support with long tail
        seg = np.zeros((500, 600), dtype=np.uint8)
        seg_im = Image.fromarray(seg)
        sd = ImageDraw.Draw(seg_im)
        sd.ellipse((80, 80, 280, 240), fill=255)
        sd.polygon([(245, 198), (440, 380), (208, 226)], fill=255)
        vc_seg = compute_bubble_visual_center(im1, b1, seg_mask=np.asarray(seg_im), use_segmenter=False)
        self.assertLess(math.hypot(vc_seg[0] - tx1, vc_seg[1] - ty1), 5.0)

    def test_apply_font_preset_uses_and_caches_visual_center(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            im, tail_box, (tx, ty) = _make_long_tail_bubble_image()
            img_path = tdir / 'tailed.png'
            im.save(img_path)

            b = core.Bubble(
                box=tail_box,
                text='HELLO',
                translation='สวัสดีครับ',
                score=0.98,
                frame_type='normal',
                frame_type_locked=True,
                font_choice=FONT_NAME,
            )
            pg = core.Page(path=str(img_path), bubbles=[b], processed=True)

            with patch.object(studio, 'ROOT', tdir / 'root'), patch.dict(
                os.environ, {'MANHWA_DISABLE_BUBBLE_SEG': '1'}
            ):
                studio.save('vcjob', 'VC Test', [pg], {})
                client = TestClient(studio.app)
                resp = client.post(
                    '/api/vcjob/apply-font-preset',
                    json={'preset': '1. มังฮวาเกาหลี', 'all_pages': True},
                    headers={'x-studio': 'editor'},
                )
                self.assertEqual(resp.status_code, 200, resp.text)
                data = resp.json()
                b_out = data['pages'][0]['bubbles'][0]
                vc = b_out.get('visual_center')
                self.assertIsInstance(vc, list)
                self.assertEqual(len(vc), 2)
                self.assertLess(math.hypot(vc[0] - tx, vc[1] - ty), 6.0)

                # Text layer must be centered around visual_center (NOT pulled toward tail!)
                lbox = b_out['text_layer']['box']
                lcx = (lbox[0] + lbox[2]) * 0.5
                lcy = (lbox[1] + lbox[3]) * 0.5
                self.assertLess(math.hypot(lcx - tx, lcy - ty), 12.0, f'Layout center {lcx},{lcy} vs {tx},{ty}')

                # Reload state() -> visual_center is persisted & sent to Frontend
                st = client.get('/api/vcjob/state').json()
                self.assertEqual(st['pages'][0]['bubbles'][0]['visual_center'], vc)

    def test_frontend_contracts_for_bubble_center_snap_shift_c_and_perf(self):
        root = Path(__file__).resolve().parents[1]
        html = (root / 'web' / 'index.html').read_text(encoding='utf-8')
        css = (root / 'web' / 'studio.css').read_text(encoding='utf-8')
        js = (root / 'web' / 'studio.js').read_text(encoding='utf-8')

        self.assertIn('id="sgBubbleCross"', html)
        self.assertIn('.sg-bubble-cross', css)
        self.assertIn('const SG_BUBBLE_CENTER_SNAP_PX=8;', js)
        self.assertIn('function getBubbleVisualCenter(', js)
        self.assertIn('async function centerSelectedBubblesInVisualCenter(', js)
        self.assertIn("centerInBubble:[", js)
        self.assertIn("'Shift+C'", js)
        self.assertIn("'ฉ':'KeyC'", js)
        self.assertIn('function syncOverlayModeState(', js)
        self.assertIn('fillLabel.dataset.fxSig===fxSig', js)
        self.assertIn('/visual-centers', js)
        self.assertIn('function schedulePageVisualCentersPrecompute(', js)

    def test_summary_never_computes_visual_center_and_long_page_perf_budgets(self):
        """Verify 720x10000px 30-bubble budgets: summary <10ms (no sync compute), 30x VC <80ms, add_bubble <50ms, mask_apply no full-page VC."""
        W, H = 720, 10000
        im = Image.new('RGB', (W, H), (205, 210, 218))
        dr = ImageDraw.Draw(im)
        bubbles = []
        step_y = (H - 300) // 30
        for i in range(30):
            y0 = 80 + i * step_y
            if i % 3 == 0:
                # Oval with long speech tail
                x0 = 70
                dr.ellipse((x0, y0, x0 + 200, y0 + 140), fill=(255, 255, 255), outline=(12, 12, 12), width=4)
                dr.polygon([(x0 + 165, y0 + 108), (x0 + 320, y0 + 235), (x0 + 130, y0 + 132)], fill=(255, 255, 255), outline=(12, 12, 12))
                dr.line([(x0 + 165, y0 + 108), (x0 + 320, y0 + 235), (x0 + 130, y0 + 132)], fill=(12, 12, 12), width=4)
                dr.ellipse((x0 + 5, y0 + 5, x0 + 195, y0 + 135), fill=(255, 255, 255))
                box = [x0, y0, x0 + 320, y0 + 235]
            elif i % 3 == 1:
                # Open floating text
                box = [160, y0 + 30, 380, y0 + 120]
            else:
                # Standard oval
                box = [200, y0 + 20, 450, y0 + 160]
                dr.ellipse(box, fill=(255, 255, 255), outline=(18, 18, 18), width=4)
            bubbles.append(core.Bubble(box=box, text=f'T{i}', translation=f'คำแปล {i}', score=0.98, frame_type='normal', font_choice=FONT_NAME))

        # 1. 30-bubble compute_bubble_visual_center strictly on ROI must finish in < 80 ms
        t0 = time.perf_counter()
        vcs = [compute_bubble_visual_center(im, b, page_bubbles=bubbles, use_segmenter=False) for b in bubbles]
        vc_total_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(vc_total_ms, 80.0, f'30-bubble visual_center too slow: {vc_total_ms:.2f} ms')
        # First bubble (long-tail oval centered at 170, 150) must ignore the tail
        self.assertLess(math.hypot(vcs[0][0] - 170.0, vcs[0][1] - 150.0), 6.0)

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            img_path = tdir / 'long10k.png'
            im.save(img_path, compress_level=1)
            pg = core.Page(path=str(img_path), bubbles=bubbles, processed=True)

            with patch.object(studio, 'ROOT', tdir / 'root'), patch.dict(
                os.environ, {'MANHWA_DISABLE_BUBBLE_SEG': '1'}
            ):
                studio._VISUAL_CENTER_CACHE.clear()
                studio._IMAGE_SIZE_CACHE.clear()
                studio.save('longperf', 'Long 10k', [pg], {})

                # 2. summary(page) MUST NOT load images or compute visual_center; returns None when uncached & < 10 ms
                p_loaded, _ = studio.load('longperf')
                with patch.object(studio, 'compute_bubble_visual_center', side_effect=AssertionError('summary() must not compute visual_center')), \
                     patch.object(studio, '_page_clean_image', side_effect=AssertionError('summary() must not load clean image')):
                    t0 = time.perf_counter()
                    s_out = studio.summary(p_loaded[0])
                    sum_ms = (time.perf_counter() - t0) * 1000.0
                self.assertLess(sum_ms, 10.0, f'summary(page) too slow: {sum_ms:.2f} ms')
                self.assertTrue(all(b['visual_center'] is None for b in s_out['bubbles']))

                # 3. add_bubble (+ กรอบ [N]) must finish in < 50 ms without computing visual_center
                with patch.object(studio, 'compute_bubble_visual_center', side_effect=AssertionError('add_bubble must not compute visual_center')):
                    t0 = time.perf_counter()
                    r_add = studio.action('longperf', 0, 'add_bubble', {'box': [100, 500, 280, 600]})
                    add_ms = (time.perf_counter() - t0) * 1000.0
                self.assertLess(add_ms, 50.0, f'add_bubble too slow: {add_ms:.2f} ms')
                self.assertEqual(len(r_add['page']['bubbles']), 31)

                # 4. mask_apply (J freehand & M bubble) must NOT recompute visual_center across the page
                studio.action('longperf', 0, 'mask_stroke', {'freehand': True, 'points': [[150, 140], [190, 150]], 'radius': 10})
                with patch.object(studio, 'compute_bubble_visual_center', side_effect=AssertionError('mask_apply must not compute visual_center')):
                    r_ma = studio.action('longperf', 0, 'mask_apply', {'freehand': True, 'method': 'inpaint'})
                self.assertTrue(r_ma.get('applied'))

                bid0 = r_ma['page']['bubbles'][0]['id']
                studio.action('longperf', 0, 'mask_start', {'id': bid0})
                studio.action('longperf', 0, 'mask_stroke', {'id': bid0, 'points': [[140, 140], [180, 155]], 'radius': 10})
                with patch.object(studio, 'compute_bubble_visual_center', side_effect=AssertionError('mask_apply(M) must not compute visual_center')):
                    r_ma_b = studio.action('longperf', 0, 'mask_apply', {'id': bid0, 'method': 'inpaint'})
                self.assertTrue(r_ma_b.get('applied'))

                # 5. On-demand visual-centers endpoint (Shift+C) computes selected bubble and caches by clean image signature
                r_vc = studio.page_visual_centers('longperf', 0, {'ids': [bid0]})
                vc0 = r_vc['visual_centers'][bid0]
                self.assertLess(math.hypot(vc0[0] - 170.0, vc0[1] - 150.0), 6.0)
                # Second call with same clean image signature must hit cache (0 calls to compute_bubble_visual_center!)
                with patch.object(studio, 'compute_bubble_visual_center', side_effect=AssertionError('should reuse cached visual_center')):
                    r_vc2 = studio.page_visual_centers('longperf', 0, {'ids': [bid0]})
                self.assertEqual(r_vc2['visual_centers'][bid0], vc0)


@unittest.skipUnless(os.getenv('TEST_STUDIO_BROWSER') == '1', 'requires Chromium')
class VisualCenterAndPerfChromiumTests(unittest.TestCase):
    def test_chromium_bubble_center_snap_shift_c_undo_and_30_bubble_perf(self):
        import uvicorn
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            # Build a 900x1600 page with 30 bubbles (first 2 have long tails with distinct visual_center!)
            W, H = 900, 1600
            im = Image.new('RGB', (W, H), (210, 214, 222))
            dr = ImageDraw.Draw(im)

            bubbles = []
            # Bubble 0: oval at (80..280, 80..240) [true center 180,160] + tail to (420, 350)
            dr.ellipse((80, 80, 280, 240), fill=(255, 255, 255), outline=(15, 15, 15), width=4)
            dr.polygon([(245, 198), (420, 350), (208, 226)], fill=(255, 255, 255), outline=(15, 15, 15))
            dr.line([(245, 198), (420, 350), (208, 226)], fill=(15, 15, 15), width=4)
            dr.ellipse((85, 85, 275, 235), fill=(255, 255, 255))

            # Bubble 1: oval at (520..720, 80..240) [true center 620,160] + tail to (840, 340)
            dr.ellipse((520, 80, 720, 240), fill=(255, 255, 255), outline=(15, 15, 15), width=4)
            dr.polygon([(685, 198), (840, 340), (648, 226)], fill=(255, 255, 255), outline=(15, 15, 15))
            dr.line([(685, 198), (840, 340), (648, 226)], fill=(15, 15, 15), width=4)
            dr.ellipse((525, 85, 715, 235), fill=(255, 255, 255))

            def _make_b(box, txt, ed_box, vc, with_glow=False, fsize=28):
                b = core.Bubble(
                    box=list(box),
                    text='SRC',
                    translation=txt,
                    score=0.98,
                    frame_type='normal',
                    font_choice=FONT_NAME,
                    visual_center=list(vc),
                )
                b.text_layer = {
                    'text': txt,
                    'translation': txt,
                    'box': [float(v) for v in ed_box],
                    'editor_box': [float(v) for v in ed_box],
                    'bubble_box': list(box),
                    'font': 'THSarabunNew-Bold',
                    'font_size': fsize,
                    'color': [0, 0, 0],
                    'auto_leading': True,
                    'alignment': 'center',
                    'rotation': 0,
                    'visual_center': list(vc),
                    'outer_glow': {
                        'enabled': bool(with_glow),
                        'blend_mode': 'screen',
                        'opacity': 75,
                        'color': '#ffffff',
                        'spread': 15,
                        'size': 12,
                    },
                    'stroke': {
                        'enabled': bool(with_glow),
                        'color': [255, 255, 255],
                        'size': 3,
                        'position': 'outside',
                        'opacity': 100,
                        'blend_mode': 'Normal',
                    },
                }
                return b

            # Start B0 and B1 deliberately OFF their visual_center (so Shift+C and Snap clearly move them!)
            bubbles.append(_make_b([80, 80, 420, 350], 'บรรทัดหนึ่ง\nบรรทัดสอง', [210, 170, 350, 250], [180.0, 160.0], with_glow=True, fsize=30))
            bubbles.append(_make_b([520, 80, 840, 340], 'กรอบสอง\nสองบรรทัด', [660, 180, 800, 260], [620.0, 160.0], with_glow=True, fsize=26))

            # Add 28 more bubbles (total 30 bubbles on page, several with Outer Glow FX!)
            for idx in range(28):
                col = idx % 4
                row = idx // 4
                x0 = 40 + col * 210
                y0 = 410 + row * 165
                bx = [x0, y0, x0 + 170, y0 + 115]
                dr.ellipse(bx, fill=(255, 255, 255), outline=(20, 20, 20), width=3)
                vc = [x0 + 85.0, y0 + 57.5]
                ed = [x0 + 25.0, y0 + 25.0, x0 + 145.0, y0 + 90.0]
                bubbles.append(_make_b(bx, f'บับเบิล {idx + 3}', ed, vc, with_glow=(idx % 3 == 0), fsize=24))

            img_path = tdir / 'perf30.png'
            im.save(img_path, compress_level=1)
            pg = core.Page(path=str(img_path), bubbles=bubbles, processed=True)

            key = 'vcperf30'
            with patch.object(studio, 'ROOT', tdir / 'studio_root'), patch.dict(
                os.environ, {'MANHWA_DISABLE_BUBBLE_SEG': '1'}
            ):
                studio.save(key, 'VC & 30-Bubble Perf', [pg], {})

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
                        tab.on('console', lambda msg: console_errors.append(msg.text) if msg.type == 'error' else None)
                        tab.on('pageerror', lambda err: page_errors.append(str(err)))

                        tab.goto(f'http://127.0.0.1:{port}/', wait_until='domcontentloaded')
                        tab.evaluate(f"() => project({key!r}, 'VC & 30-Bubble Perf')")
                        tab.wait_for_function(
                            "() => !!page() && page().bubbles.length === 30 && document.getElementById('art')?.complete",
                            timeout=15000,
                        )
                        tab.evaluate("""() => {
                            view = 'thai'; move = true; zoom = 1; draw(); bars();
                            const vp = document.getElementById('viewport');
                            const st = document.getElementById('stage');
                            const vr = vp.getBoundingClientRect();
                            const sr = st.getBoundingClientRect();
                            vp.scrollTop += (sr.top - vr.top - 56);
                            vp.scrollLeft += (sr.left - vr.left - 32);
                        }""")
                        tab.wait_for_timeout(80)

                        # ------------------------------------------------------------------
                        # 1. Smart Guides Bubble-Center Snap (+) on B0 (visual_center=[180,160])
                        #    B0 starts at editor_box [210,170,350,250] (cx=280, cy=210, w=140, h=80)
                        #    Drag by (-96, -46) -> raw center (184, 164), within 8px of (180,160) -> SNAPS!
                        # ------------------------------------------------------------------
                        b0_id = tab.evaluate("() => page().bubbles[0].id")
                        b1_id = tab.evaluate("() => page().bubbles[1].id")
                        tab.evaluate(f"() => selectBubble({b0_id!r}, false)")
                        tab.wait_for_timeout(40)
                        orig = tab.evaluate("() => { const r = document.getElementById('stage').getBoundingClientRect(); return {left:r.left, top:r.top}; }")

                        tab.mouse.move(orig['left'] + 280, orig['top'] + 210)
                        tab.mouse.down()
                        tab.mouse.move(orig['left'] + 280 - 96, orig['top'] + 210 - 46, steps=6)
                        tab.wait_for_timeout(60)

                        snap_info = tab.evaluate("""() => {
                            const root = document.getElementById('smartGuides');
                            const cross = document.getElementById('sgBubbleCross');
                            const b0 = bounds(page().bubbles[0]);
                            return {
                                cx: (b0[0] + b0[2]) / 2,
                                cy: (b0[1] + b0[3]) / 2,
                                crossAttr: root?.dataset?.bubbleCenterSnap,
                                crossVis: !!cross && getComputedStyle(cross).display !== 'none',
                                vVis: ['sgV0','sgV1'].filter(k => getComputedStyle(document.getElementById(k)).display !== 'none').length,
                                hVis: ['sgH0','sgH1'].filter(k => getComputedStyle(document.getElementById(k)).display !== 'none').length,
                            };
                        }""")
                        self.assertAlmostEqual(snap_info['cx'], 180.0, delta=0.6)
                        self.assertAlmostEqual(snap_info['cy'], 160.0, delta=0.6)
                        self.assertEqual(snap_info['crossAttr'], '1')
                        self.assertTrue(snap_info['crossVis'])
                        self.assertGreaterEqual(snap_info['vVis'], 1)
                        self.assertGreaterEqual(snap_info['hVis'], 1)

                        # Hold Ctrl -> disables bubble-center snap & hides crosshair
                        tab.keyboard.down('Control')
                        tab.wait_for_timeout(50)
                        ctrl_info = tab.evaluate("""() => {
                            const b0 = bounds(page().bubbles[0]);
                            return {
                                cx: (b0[0] + b0[2]) / 2,
                                cy: (b0[1] + b0[3]) / 2,
                                crossAttr: document.getElementById('smartGuides')?.dataset?.bubbleCenterSnap,
                            };
                        }""")
                        self.assertAlmostEqual(ctrl_info['cx'], 184.0, delta=0.9)
                        self.assertAlmostEqual(ctrl_info['cy'], 164.0, delta=0.9)
                        self.assertEqual(ctrl_info['crossAttr'], '0')
                        tab.keyboard.up('Control')
                        tab.mouse.up()
                        tab.wait_for_timeout(60)

                        # ------------------------------------------------------------------
                        # 2. Shift+C (Thai 'ฉ' + Multi-Select + Undo Ctrl+Z) preserves font/size/line breaks
                        # ------------------------------------------------------------------
                        # Move B0 back off-center first, select BOTH B0 & B1 via Multi-Select
                        tab.evaluate("""() => {
                            const b0 = page().bubbles[0], b1 = page().bubbles[1];
                            b0.text_layer.editor_box = [220, 180, 360, 260];
                            b0.text_layer.box = [220, 180, 360, 260];
                            b1.text_layer.editor_box = [670, 190, 810, 270];
                            b1.text_layer.box = [670, 190, 810, 270];
                            applyLiveBubblesStyle([b0, b1]);
                            selectedIds.clear();
                            selectedIds.add(b0.id);
                            selectedIds.add(b1.id);
                            id = b0.id;
                            syncSelectionVisuals([b0.id, b1.id]);
                        }""")
                        tab.wait_for_timeout(50)

                        # Dispatch Shift+C with Thai key 'ฉ' and code 'KeyC'
                        tab.evaluate("""() => {
                            document.dispatchEvent(new KeyboardEvent('keydown', {
                                key: 'ฉ', code: 'KeyC', shiftKey: true, bubbles: true, cancelable: true
                            }));
                        }""")
                        tab.wait_for_timeout(120)

                        after_sc = tab.evaluate("""() => {
                            const b0 = page().bubbles[0], b1 = page().bubbles[1];
                            const r0 = bounds(b0), r1 = bounds(b1);
                            return {
                                cropMode,
                                b0: { cx: (r0[0]+r0[2])/2, cy: (r0[1]+r0[3])/2, w: r0[2]-r0[0], h: r0[3]-r0[1], fs: b0.text_layer.font_size, txt: b0.text_layer.text, fc: b0.font_choice },
                                b1: { cx: (r1[0]+r1[2])/2, cy: (r1[1]+r1[3])/2, w: r1[2]-r1[0], h: r1[3]-r1[1], fs: b1.text_layer.font_size, txt: b1.text_layer.text, fc: b1.font_choice },
                            };
                        }""")
                        self.assertFalse(after_sc['cropMode'], 'Shift+C must NOT open Crop mode!')
                        self.assertAlmostEqual(after_sc['b0']['cx'], 180.0, delta=0.5)
                        self.assertAlmostEqual(after_sc['b0']['cy'], 160.0, delta=0.5)
                        self.assertEqual(after_sc['b0']['fs'], 30)
                        self.assertEqual(after_sc['b0']['txt'], 'บรรทัดหนึ่ง\nบรรทัดสอง')
                        self.assertEqual(after_sc['b0']['fc'], FONT_NAME)
                        self.assertAlmostEqual(after_sc['b1']['cx'], 620.0, delta=0.5)
                        self.assertAlmostEqual(after_sc['b1']['cy'], 160.0, delta=0.5)
                        self.assertEqual(after_sc['b1']['fs'], 26)
                        self.assertEqual(after_sc['b1']['txt'], 'กรอบสอง\nสองบรรทัด')

                        # Verify Backend persisted the Shift+C update
                        pages_disk, _ = studio.load(key)
                        r0_disk = pages_disk[0].bubbles[0].text_layer['editor_box']
                        self.assertAlmostEqual((r0_disk[0] + r0_disk[2]) * 0.5, 180.0, delta=0.8)

                        # Single Ctrl+Z undoes BOTH multi-selected bubbles in 1 step!
                        tab.evaluate("""() => {
                            document.dispatchEvent(new KeyboardEvent('keydown', {
                                key: 'z', code: 'KeyZ', ctrlKey: true, bubbles: true, cancelable: true
                            }));
                        }""")
                        tab.wait_for_timeout(120)
                        after_undo = tab.evaluate("""() => {
                            const r0 = bounds(page().bubbles[0]), r1 = bounds(page().bubbles[1]);
                            return {
                                cx0: (r0[0]+r0[2])/2, cy0: (r0[1]+r0[3])/2,
                                cx1: (r1[0]+r1[2])/2, cy1: (r1[1]+r1[3])/2,
                            };
                        }""")
                        self.assertAlmostEqual(after_undo['cx0'], 290.0, delta=0.8)
                        self.assertAlmostEqual(after_undo['cx1'], 740.0, delta=0.8)

                        # Command Palette (Ctrl+K) lists Shift+C command
                        tab.evaluate("() => palette()")
                        tab.wait_for_timeout(40)
                        pal_text = tab.locator('#modal').inner_text()
                        self.assertIn('Shift+C', pal_text)
                        tab.locator('#close').click()

                        # ------------------------------------------------------------------
                        # 3. 30-Bubble Performance: Click selection & Tool switches < 16ms,
                        #    ZERO full #overlay DOM rebuild, ZERO redundant SVG filter writes, 60fps drag
                        # ------------------------------------------------------------------
                        perf = tab.evaluate("""() => {
                            const ov = document.getElementById('overlay');
                            const firstNodeBefore = ov.children[0];
                            const svgDefs = document.getElementById('strokeSvgDefs')?.querySelector('defs');
                            let svgMutCount = 0;
                            const svgObs = svgDefs ? new MutationObserver(ms => { svgMutCount += ms.length; }) : null;
                            if (svgObs) svgObs.observe(svgDefs, { childList: true, subtree: true, attributes: true });

                            // Measure 10 bubble click selections across 30 bubbles
                            const selTimes = [];
                            for (let k = 0; k < 10; k++) {
                                const bid = page().bubbles[(k * 3) % 30].id;
                                const t0 = performance.now();
                                selectBubble(bid, false);
                                selTimes.push(performance.now() - t0);
                            }

                            // Measure tool switching: V -> M -> J -> V -> B -> V -> C -> V
                            const toolTimes = {};
                            const measureKey = (label, code, k) => {
                                const t0 = performance.now();
                                document.dispatchEvent(new KeyboardEvent('keydown', { key: k, code, bubbles: true, cancelable: true }));
                                toolTimes[label] = performance.now() - t0;
                            };
                            measureKey('toM', 'KeyM', 'm');
                            measureKey('toJ', 'KeyJ', 'j');
                            measureKey('toV1', 'KeyV', 'v');
                            measureKey('toB', 'KeyB', 'b');
                            measureKey('toV2', 'KeyV', 'v');
                            measureKey('toC', 'KeyC', 'c');
                            measureKey('toV3', 'KeyV', 'v');

                            const sameDomNode = (ov.children[0] === firstNodeBefore);
                            if (svgObs) svgObs.disconnect();

                            // Measure 60fps Smart Guides move drag math + DOM translate across 45 steps
                            const b0 = page().bubbles[0];
                            selectBubble(b0.id, false);
                            const sg = buildSmartGuideSession(new Set([b0.id]), null, b0);
                            const node0 = ov.querySelector('.bubble[data-id="' + CSS.escape(b0.id) + '"]');
                            const dragTimes = [];
                            for (let step = 0; step < 45; step++) {
                                const t0 = performance.now();
                                const sn = solveSmartGuides(100 + step * 2, 110 + step, 140, 80, sg, false);
                                node0.style.left = (sn.x * zoom) + 'px';
                                node0.style.top = (sn.y * zoom) + 'px';
                                dragTimes.push(performance.now() - t0);
                            }
                            hideSmartGuides();

                            const avg = arr => arr.reduce((a, b) => a + b, 0) / arr.length;
                            const max = arr => Math.max(...arr);
                            return {
                                selAvgMs: avg(selTimes),
                                selMaxMs: max(selTimes),
                                toolTimes,
                                sameDomNode,
                                svgMutCount,
                                dragAvgMs: avg(dragTimes),
                                dragMaxMs: max(dragTimes),
                            };
                        }""")
                        self.assertTrue(perf['sameDomNode'], 'Tool switches & clicks must reuse #overlay .bubble DOM nodes!')
                        self.assertEqual(perf['svgMutCount'], 0, 'Clicking/switching tools must NOT recreate SVG filters!')
                        self.assertLess(perf['selAvgMs'], 16.0, f"Bubble click selection too slow: {perf}")
                        self.assertLess(perf['selMaxMs'], 16.0, f"Bubble click selection spike: {perf}")
                        for tname, tms in perf['toolTimes'].items():
                            self.assertLess(tms, 16.0, f"Tool switch {tname} exceeded 16ms: {tms:.2f}ms ({perf})")
                        self.assertLess(perf['dragAvgMs'], 4.0, f"Drag frame avg too slow for 60fps: {perf}")
                        self.assertLess(perf['dragMaxMs'], 16.0, f"Drag frame spike exceeded 16ms: {perf}")

                        self.assertEqual(console_errors, [], f'Console errors: {console_errors}')
                        self.assertEqual(page_errors, [], f'Page errors: {page_errors}')
                        browser.close()
                finally:
                    srv.should_exit = True
                    th.join(timeout=5)


if __name__ == '__main__':
    unittest.main()
