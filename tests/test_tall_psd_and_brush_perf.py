import asyncio
import json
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

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import photopea_export as ppa
import photoshop_export as pe
import web_api as studio
from manhwa_ocr import Bubble, Page
from text_layout import layout_text


class TallPsdAndExportSpeedUnitTests(unittest.TestCase):
    def test_psd_roundtrip_skips_inpaint_png_when_no_clean_patches(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            im = Image.new('RGB', (400, 600), 'white')
            src_psd = root / 'ep01.psd'
            src_psd.write_bytes(b'8BPS' + b'\x00' * 32)
            clean_png = root / 'clean.png'
            im.save(clean_png)

            b = Bubble(box=[40, 40, 260, 140], text='HI', translation='สวัสดีครับ', score=0.99)
            b.text_layer = layout_text(im, b)
            base_hash = pe._clean_file_sha256(clean_png)
            page = Page(
                path=str(clean_png),
                bubbles=[b],
                clean_path=str(clean_png),
                source_psd_path=str(src_psd),
                inpaint_layer_name='inpaint',
                inpaint_base_hash=base_hash,
            )
            # Case A: Clean image hash matches & no clean_patches -> skips inpaint PNG completely
            job = pe.prepare_job(root / 'stage1', im, page, include_text=True)
            self.assertTrue(job['source_psd'])
            self.assertEqual(job['inpaint_replace_path'], '')
            self.assertEqual(job['patches'], [])
            self.assertFalse((root / 'stage1' / 'inpaint_updated.png').exists())
            self.assertFalse((root / 'stage1' / 'background.png').exists())

            # Case B: Clean image modified on disk (hash mismatch) -> MUST send inpaint_updated.png!
            im_mod = im.copy()
            im_mod.putpixel((10, 10), (255, 0, 0))
            im_mod.save(clean_png, compress_level=1)
            job2 = pe.prepare_job(root / 'stage2', im, page, include_text=True)
            self.assertTrue(job2['inpaint_replace_path'])
            self.assertTrue(Path(job2['inpaint_replace_path']).is_file())

    def test_slice_image_chunks_720x16991_single_doc_assembly(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            im = Image.new('RGB', (720, 16991), (20, 30, 40))
            src = root / 'tall.png'
            im.save(src, compress_level=1)
            info = ppa._slice_image_chunks(src, root / 'chunks', 'bg')
            self.assertEqual(info['width'], 720)
            self.assertEqual(info['height'], 16991)
            self.assertEqual(len(info['chunks']), 2)
            self.assertEqual((info['chunks'][0]['left'], info['chunks'][0]['top'], info['chunks'][0]['height']), (0, 0, 10000))
            self.assertEqual((info['chunks'][1]['left'], info['chunks'][1]['top'], info['chunks'][1]['height']), (0, 10000, 6991))
            for ch in info['chunks']:
                self.assertLessEqual(ch['width'], ppa.TALL_CHUNK_MAX_PX)
                self.assertLessEqual(ch['height'], ppa.TALL_CHUNK_MAX_PX)
                self.assertTrue(Path(ch['path']).is_file())

    def test_tall_page_fallback_to_photoshop_or_clear_thai_error_with_dimensions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            im = Image.new('RGB', (720, 16991), 'white')
            src = root / 'tall.png'
            im.save(src, compress_level=1)
            page = Page(path=str(src), bubbles=[])

            # Case 1: Photopea fails + Photoshop installed -> automatic fallback to Photoshop Desktop!
            dest1 = root / 'out_fallback.psd'
            fake_ps_report = {'ok': True, 'backend': 'photoshop', 'text_layers': [], 'destination': str(dest1)}
            with patch.object(pe, '_export_psd_photopea', side_effect=RuntimeError('WebGL OOM')), \
                 patch.object(pe, 'photoshop_progid', return_value='Photoshop.Application'), \
                 patch.object(pe, '_export_psd_photoshop', return_value=fake_ps_report) as mock_ps:
                rep = pe.export_psd(im, page, dest1, include_text=False, backend='photopea')
                mock_ps.assert_called_once()
                self.assertEqual(rep['backend'], 'photoshop')
                self.assertEqual(rep['fallback_from'], 'photopea')
                self.assertTrue(any('16,991' in w for w in rep.get('warnings', [])))

            # Case 2: Photopea fails + Photoshop NOT installed -> clear Thai error with exact 720 x 16,991 px!
            dest2 = root / 'out_err.psd'
            with patch.object(pe, '_export_psd_photopea', side_effect=RuntimeError('Photopea timeout')), \
                 patch.object(pe, 'photoshop_progid', side_effect=RuntimeError('No Photoshop')):
                with self.assertRaises(RuntimeError) as ctx:
                    pe.export_psd(im, page, dest2, include_text=False, backend='photopea')
                msg = str(ctx.exception)
                self.assertIn('720', msg)
                self.assertIn('16,991', msg)
                self.assertIn('Photoshop Desktop', msg)

    def test_frontend_tall_canvas_gpu_cap_contracts(self):
        js = (Path(__file__).resolve().parent.parent / 'web' / 'studio.js').read_text(encoding='utf-8')
        for token in (
            'const MAX_PAINT_CANVAS_DIM=16000;',
            'function computePaintCanvasSize(',
            'function ensurePaintCanvasSize(',
            'ctx.scale(paintScaleX,paintScaleY)',
            'ctx.drawImage(maskBaseBitmap,0,0,c.width,c.height)',
        ):
            self.assertIn(token, js, f'Missing tall-canvas GPU cap token in web/studio.js: {token}')

    def test_tall_isolated_session_runs_on_clean_thread_propagates_errors_and_cleans_up(self):
        caller_tid = threading.get_ident()
        observed = []

        class _FakeTallSession:
            def __init__(self, **kwargs):
                self.kwargs = kwargs
                self._driver_proc = None
                self._pw_cm = None
                self._playwright = None
                self.closed_tids = []

            def __enter__(self):
                observed.append(('enter', threading.get_ident(), ppa._has_running_asyncio_loop(), self.kwargs))
                return self

            def __exit__(self, exc_type, exc, tb):
                self.close()
                return False

            def export_job(self, job, cancel=None):
                observed.append(('export', threading.get_ident(), ppa._has_running_asyncio_loop(), job['doc_height']))
                if job.get('should_fail'):
                    raise RuntimeError('simulated tall export failure')
                return {'ok': True, 'text_layers': [], 'worker_tid': threading.get_ident()}

            def close(self):
                self.closed_tids.append(threading.get_ident())
                observed.append(('close', threading.get_ident(), ppa._has_running_asyncio_loop()))

        # Run inside an active asyncio event loop (mirrors outer Playwright Sync API / FastAPI loop)
        async def _run_inside_loop():
            self.assertTrue(ppa._has_running_asyncio_loop())
            outer = ppa.PhotopeaSession(disable_webgl=False)
            tall_job = {'doc_width': 720, 'doc_height': 16145, 'output': 'dummy.psd'}

            with patch.object(ppa, 'PhotopeaSession', _FakeTallSession):
                res = outer.export_job(tall_job)
                self.assertTrue(res['ok'])
                self.assertNotEqual(res['worker_tid'], caller_tid)

                # Verify real exceptions propagate cleanly AND close() still runs on the worker thread
                fail_job = {'doc_width': 720, 'doc_height': 16145, 'output': 'dummy.psd', 'should_fail': True}
                with self.assertRaisesRegex(RuntimeError, 'simulated tall export failure'):
                    outer.export_job(fail_job)

        asyncio.run(_run_inside_loop())

        enter_events = [e for e in observed if e[0] == 'enter']
        close_events = [e for e in observed if e[0] == 'close']
        self.assertEqual(len(enter_events), 2)
        self.assertGreaterEqual(len(close_events), 2)
        for ev in observed:
            self.assertNotEqual(ev[1], caller_tid, f'Tall session ran on caller thread: {ev}')
            self.assertFalse(ev[2], f'Tall session worker thread unexpectedly had a running asyncio loop: {ev}')
        self.assertTrue(enter_events[0][3].get('disable_webgl'))

    def test_photopea_session_inside_running_asyncio_loop_offloads_to_clean_worker_thread(self):
        caller_tid = threading.get_ident()
        events = []

        def fake_start_direct(self_sess):
            events.append(('start', threading.get_ident(), ppa._has_running_asyncio_loop()))
            self_sess._page = object()
            return self_sess

        def fake_export_once(self_sess, job, cancel, is_tall=False, doc_size=(0, 0)):
            events.append(('export', threading.get_ident(), ppa._has_running_asyncio_loop(), doc_size))
            return {'ok': True, 'text_layers': []}

        def fake_close_direct(self_sess):
            events.append(('close', threading.get_ident(), ppa._has_running_asyncio_loop()))
            self_sess._page = None

        async def _run_inside_loop():
            self.assertTrue(ppa._has_running_asyncio_loop())
            with patch.object(ppa.PhotopeaSession, '_start_direct', fake_start_direct), \
                 patch.object(ppa.PhotopeaSession, '_export_once', fake_export_once), \
                 patch.object(ppa.PhotopeaSession, '_close_direct', fake_close_direct):
                with ppa.PhotopeaSession() as sess:
                    rep = sess.export_job({'doc_width': 720, 'doc_height': 2000, 'output': 'dummy.psd'})
                    self.assertTrue(rep['ok'])
                    self.assertIsNotNone(sess._worker)
                    worker_ref = sess._worker
                self.assertIsNone(sess._worker)
                self.assertFalse(worker_ref.is_alive())

        asyncio.run(_run_inside_loop())

        start_ev = next(e for e in events if e[0] == 'start')
        export_ev = next(e for e in events if e[0] == 'export')
        self.assertNotEqual(start_ev[1], caller_tid)
        self.assertEqual(start_ev[1], export_ev[1])
        self.assertFalse(start_ev[2])
        self.assertFalse(export_ev[2])


@unittest.skipUnless(os.getenv('TEST_PHOTOPEA_LIVE') == '1', 'requires live Photopea access')
class TallPsdLivePhotopeaTests(unittest.TestCase):
    def test_live_photopea_single_psd_720x16991_full_size_no_split(self):
        from psd_tools import PSDImage
        import psd_import

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            w, h = 720, 16991
            im = Image.new('RGB', (w, h), (245, 247, 250))
            dr = ImageDraw.Draw(im)
            # Crisp colored bands + continuous diagonal & checkerboard crossing the exact y=10,000 chunk seam!
            dr.rectangle((0, 0, w, 650), fill=(240, 244, 255))
            dr.rectangle((60, 220, 660, 380), fill=(255, 255, 255), outline=(20, 20, 20), width=4)
            dr.rectangle((60, 8420, 660, 8580), fill=(255, 255, 255), outline=(20, 20, 20), width=4)
            # Seam test pattern from y=9980..10020 (crosses 10,000px chunk seam)
            for sy in range(9980, 10020):
                for sx in range(0, w, 20):
                    col = (30, 140, 230) if ((sx // 20 + sy) % 2 == 0) else (240, 100, 40)
                    dr.line((sx, sy, sx + 19, sy), fill=col)
            dr.line((100, 9980, 300, 10020), fill=(20, 220, 80), width=3)
            dr.rectangle((0, 16150, w, 16991), fill=(255, 220, 60))
            dr.rectangle((60, 16320, 660, 16480), fill=(255, 255, 255), outline=(20, 20, 20), width=4)

            img_path = root / 'webtoon_720x16991.png'
            im.save(img_path, compress_level=1)

            # 3 Text Layers at Top (y≈300), Middle (y≈8500), Bottom (y≈16400) with distinct FX & font sizes
            b_top = Bubble(box=[60, 220, 660, 380], text='TOP', translation='ข้อความบนสุด', score=0.99)
            b_mid = Bubble(box=[60, 8420, 660, 8580], text='MID', translation='ข้อความตรงกลาง', score=0.99)
            b_bot = Bubble(box=[60, 16320, 660, 16480], text='BOT', translation='ข้อความด้านล่างสุด', score=0.99)
            targets = [
                (b_top, 360.0, 300.0, 34.0, 'บนสุด'),
                (b_mid, 360.0, 8500.0, 40.0, 'ตรงกลาง'),
                (b_bot, 360.0, 16400.0, 32.0, 'ด้านล่างสุด'),
            ]
            for b, cx, cy, fsz, _ in targets:
                b.text_layer = layout_text(im, b)
                b.text_layer['font_size'] = fsz
                b.text_layer['box'] = [cx - 260.0, cy - 60.0, cx + 260.0, cy + 60.0]
                b.text_layer['editor_box'] = list(b.text_layer['box'])
                b.text_layer['manual_position'] = True
                b.text_layer['manual_size'] = True
                b.text_layer['manual_effects'] = True

            # FX on Top: Stroke + Color Overlay
            b_top.text_layer['stroke'] = {'enabled': True, 'color': [0, 0, 0], 'size': 4, 'position': 'outside', 'opacity': 100, 'blend_mode': 'Normal'}
            b_top.text_layer['color_overlay'] = {'enabled': True, 'color': '#ef4444', 'blend_mode': 'normal', 'opacity': 100}
            # FX on Mid: Gradient Overlay + Outer Glow
            b_mid.text_layer['gradient'] = {
                'enabled': True,
                'start_color': [255, 220, 0],
                'end_color': [255, 60, 0],
                'stops': [{'pos': 0, 'color': '#FFDC00'}, {'pos': 100, 'color': '#FF3C00'}],
                'angle': 90, 'scale': 100, 'opacity': 100, 'reverse': False,
                'style': 'linear', 'blend_mode': 'normal', 'align_with_layer': True,
            }
            b_mid.text_layer['outer_glow'] = {'enabled': True, 'color': '#00e5ff', 'blend_mode': 'screen', 'opacity': 80, 'spread': 15, 'size': 16}
            # FX on Bottom (>16,384 px!): all 4 FX simultaneously
            b_bot.text_layer['stroke'] = {'enabled': True, 'color': [15, 23, 42], 'size': 3, 'position': 'outside', 'opacity': 100, 'blend_mode': 'Normal'}
            b_bot.text_layer['gradient'] = dict(b_mid.text_layer['gradient'])
            b_bot.text_layer['color_overlay'] = {'enabled': True, 'color': '#20e060', 'blend_mode': 'overlay', 'opacity': 70}
            b_bot.text_layer['outer_glow'] = {'enabled': True, 'color': '#ffffff', 'blend_mode': 'screen', 'opacity': 85, 'spread': 10, 'size': 14}

            page = Page(path=str(img_path), bubbles=[b_top, b_mid, b_bot])
            out_dir = root / 'exports'
            out_dir.mkdir()
            out_psd = out_dir / 'tall_720x16991.psd'

            t0 = time.perf_counter()
            rep = ppa.export_psd_photopea(im, page, out_psd, include_text=True, timeout_ms=240_000)
            elapsed = time.perf_counter() - t0
            print(f'[LIVE 720x16991 PSD] exported in {elapsed:.2f}s -> {out_psd.stat().st_size:,} bytes', flush=True)

            self.assertTrue(rep.get('ok'))
            # Must be EXACTLY 1 single PSD file (never split into _part1/_part2!)
            exported_psds = list(out_dir.glob('*.psd'))
            self.assertEqual(len(exported_psds), 1, f'Expected 1 single PSD file, got: {exported_psds}')
            self.assertEqual(exported_psds[0].name, 'tall_720x16991.psd')

            with out_psd.open('rb') as f:
                self.assertEqual(f.read(4), b'8BPS')

            psd = PSDImage.open(str(out_psd))
            self.assertEqual((psd.width, psd.height), (720, 16991))

            # Verify no extra leftover chunk layers (only Background raster layer + TEXT layers)
            raster_layers = [l for l in psd.descendants() if not l.is_group() and l.kind != 'type']
            self.assertEqual(len(raster_layers), 1, f'Expected 1 merged Background layer, got {[l.name for l in raster_layers]}')
            self.assertEqual(raster_layers[0].name, 'Background')

            # Verify ZERO seam break / 0px shift across the exact y=10,000 chunk seam!
            bg_pil = raster_layers[0].topil().convert('RGB')
            self.assertEqual(bg_pil.size, (720, 16991))
            src_seam = np.asarray(im.crop((0, 9980, 720, 10020)), dtype=np.int16)
            out_seam = np.asarray(bg_pil.crop((0, 9980, 720, 10020)), dtype=np.int16)
            max_seam_diff = int(np.max(np.abs(src_seam - out_seam)))
            self.assertLessEqual(max_seam_diff, 1, f'Chunk seam at y=10000 shifted/corrupted! max_diff={max_seam_diff}')

            # Verify bottom pixel region > 16,384 px preserved cleanly
            bot_px = bg_pil.getpixel((360, 16700))
            self.assertGreater(bot_px[0], 230)
            self.assertGreater(bot_px[1], 200)
            self.assertLess(bot_px[2], 90)

            # Verify ALL 3 text layers (y≈300, y≈8500, y≈16400) match target centers (±2px), 1:1 font size, and live FX!
            type_layers = [l for l in psd.descendants() if l.kind == 'type']
            self.assertEqual(len(type_layers), 3)
            for b, exp_cx, exp_cy, exp_fsz, keyword in targets:
                lyr = next((l for l in type_layers if keyword in str(l.text or '')), None)
                self.assertIsNotNone(lyr, f'Missing text layer containing "{keyword}"')
                l_cx = (lyr.left + lyr.right) / 2.0
                l_cy = (lyr.top + lyr.bottom) / 2.0
                self.assertAlmostEqual(l_cx, exp_cx, delta=2.0, msg=f'{keyword} cx drift: got {l_cx} vs {exp_cx}')
                self.assertAlmostEqual(l_cy, exp_cy, delta=2.0, msg=f'{keyword} cy drift: got {l_cy} vs {exp_cy}')
                effs = {e.name for e in lyr.effects if e.enabled}
                if keyword == 'บนสุด':
                    self.assertTrue({'Stroke', 'ColorOverlay'}.issubset(effs), f'Top FX missing: {effs}')
                elif keyword == 'ตรงกลาง':
                    self.assertTrue({'GradientOverlay', 'OuterGlow'}.issubset(effs), f'Mid FX missing: {effs}')
                else:
                    self.assertTrue({'Stroke', 'GradientOverlay', 'ColorOverlay', 'OuterGlow'}.issubset(effs), f'Bot FX missing: {effs}')

            # Re-import with psd_import and verify 1:1 font sizes preserved!
            reimp = psd_import.import_psd_file(out_psd, root / 'reimp')
            self.assertEqual(len(reimp.bubbles), 3)
            for _, _, _, exp_fsz, keyword in targets:
                rb = next(x for x in reimp.bubbles if keyword in x.translation)
                self.assertAlmostEqual(float(rb.text_layer['font_size']), exp_fsz, delta=0.5, msg=f'{keyword} font_size drift')

    def test_live_web_api_batch_3_pages_normal_tall_720x16145_normal_no_asyncio_error(self):
        from psd_tools import PSDImage

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            studio_root = root / 'studio_root'
            out_dir = root / 'batch_out'
            out_dir.mkdir(parents=True, exist_ok=True)

            specs = [
                (1, 720, 2000, [(60, 220, 660, 380, 'P1', 'หน้าปกติที่หนึ่ง')]),
                (2, 720, 16145, [
                    (60, 220, 660, 380, 'P2_TOP', 'หน้ายาวส่วนบน'),
                    (60, 15600, 660, 15780, 'P2_BOT', 'หน้ายาวส่วนล่าง'),
                ]),
                (3, 720, 2000, [(60, 320, 660, 480, 'P3', 'หน้าปกติที่สาม')]),
            ]
            pages = []
            for idx, w, h, bubble_specs in specs:
                im = Image.new('RGB', (w, h), (244, 246, 250))
                dr = ImageDraw.Draw(im)
                bubbles = []
                for x0, y0, x1, y1, src_txt, th_txt in bubble_specs:
                    dr.rectangle((x0, y0, x1, y1), fill=(255, 255, 255), outline=(25, 25, 25), width=3)
                    b = Bubble(box=[x0, y0, x1, y1], text=src_txt, translation=th_txt, score=0.99)
                    b.text_layer = layout_text(im, b)
                    bubbles.append(b)
                img_path = root / f'page_{idx:02}_{w}x{h}.png'
                im.save(img_path, compress_level=1)
                pages.append(Page(path=str(img_path), bubbles=bubbles))

            with patch.object(studio, 'ROOT', studio_root), \
                 patch.object(studio.sounds, 'play', return_value=None):
                key = 'batch3tall'
                studio.save(key, 'MixedTall3Pages', pages, {})

                t0 = time.perf_counter()
                job_id = studio.export(key, {
                    'backend': 'photopea',
                    'format': 'psd',
                    'scope': 'all',
                    'fx': True,
                    'destination': str(out_dir),
                })

                deadline = time.monotonic() + 360.0
                status = None
                while time.monotonic() < deadline:
                    status = studio.progress(job_id)
                    if status.get('done'):
                        break
                    time.sleep(0.25)
                elapsed = time.perf_counter() - t0
                self.assertIsNotNone(status)
                self.assertTrue(status.get('done'), f'Batch export timed out after {elapsed:.1f}s: {status}')
                self.assertNotIn(
                    'error',
                    status,
                    f'Batch export failed (must never raise Playwright Sync API inside asyncio loop): {status.get("error")}',
                )
                self.assertEqual(status.get('value'), 100)
                self.assertEqual(status.get('files'), ['01.psd', '02.psd', '03.psd'])
                print(f'[LIVE 3-PAGE BATCH 720x2000 -> 720x16145 -> 720x2000] succeeded in {elapsed:.2f}s', flush=True)

            expected_dims = [
                ('01.psd', (720, 2000), ['หน้าปกติที่หนึ่ง']),
                ('02.psd', (720, 16145), ['หน้ายาวส่วนบน', 'หน้ายาวส่วนล่าง']),
                ('03.psd', (720, 2000), ['หน้าปกติที่สาม']),
            ]
            for fname, exp_size, exp_keywords in expected_dims:
                psd_path = out_dir / fname
                self.assertTrue(psd_path.is_file(), f'Missing exported PSD: {fname}')
                with psd_path.open('rb') as f:
                    self.assertEqual(f.read(4), b'8BPS')
                psd = PSDImage.open(str(psd_path))
                self.assertEqual((psd.width, psd.height), exp_size, f'{fname} dimension mismatch')
                type_layers = [l for l in psd.descendants() if l.kind == 'type']
                self.assertEqual(len(type_layers), len(exp_keywords), f'{fname} text layer count mismatch')
                joined = '\n'.join(str(l.text or '') for l in type_layers)
                for kw in exp_keywords:
                    self.assertIn(kw, joined, f'{fname} missing expected text "{kw}"')

            with ppa._SESSIONS_LOCK:
                self.assertEqual(len(ppa._ACTIVE_SESSIONS), 0, 'PhotopeaSession leaked after 3-page batch export!')


@unittest.skipUnless(os.getenv('TEST_STUDIO_BROWSER') == '1', 'requires Chromium')
class TallPageBrushPerfBrowserTests(unittest.TestCase):
    def test_tall_720x16991_freehand_j_and_brush_b_60fps_gpu_cap_and_full_res_coords(self):
        import uvicorn
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'studio'):
            w, h = 720, 16991
            im = Image.new('RGB', (w, h), (250, 250, 252))
            dr = ImageDraw.Draw(im)
            dr.rectangle((80, 16050, 640, 16600), fill=(255, 255, 255), outline=(30, 30, 30), width=4)
            img_path = Path(tmp) / 'tall_perf.png'
            im.save(img_path, compress_level=1)

            b = Bubble(box=[100, 16100, 600, 16500], text='TALL', translation='ทดสอบแปรงหน้ายาว', score=0.99)
            b.text_layer = layout_text(im, b)
            key = 'tallperf1'
            studio.save(key, 'tall_perf.png', [Page(str(img_path), [b])], {})

            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
                server = uvicorn.Server(uvicorn.Config(studio.app, log_level='warning'))
                thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]})
                thread.start()
                try:
                    while not server.started:
                        time.sleep(0.02)

                    with sync_playwright() as pw:
                        browser = pw.chromium.launch(headless=True)
                        ctx = browser.new_context(viewport={'width': 1366, 'height': 768})
                        page = ctx.new_page()
                        errors = []
                        page.on('pageerror', lambda err: errors.append(str(err)))

                        captured_mask_payloads = []
                        captured_brush_payloads = []

                        def on_request(req):
                            if '/mask_paint' in req.url and req.method == 'POST':
                                try:
                                    captured_mask_payloads.append(req.post_data_json)
                                except Exception:
                                    pass
                            elif '/brush-stroke' in req.url and req.method == 'POST':
                                try:
                                    captured_brush_payloads.append(req.post_data_json)
                                except Exception:
                                    pass

                        page.on('request', on_request)
                        page.goto(f'http://127.0.0.1:{port}/', wait_until='networkidle')
                        page.evaluate(f"localStorage.clear(); localStorage.setItem('studio-project', {json.dumps(key)})")
                        page.reload(wait_until='networkidle')
                        page.wait_for_selector('.layer-main')
                        page.wait_for_function("() => document.getElementById('art').complete && document.getElementById('art').naturalHeight === 16991")

                        # 1) Enter Freehand Remove mode (J) on 720x16991 page
                        page.keyboard.press('j')
                        page.wait_for_selector('#cleanPanel.visible')
                        paint_dims_j = page.evaluate("""() => {
                            const c = document.getElementById('paint');
                            return { w: c.width, h: c.height, scale: Number(c.dataset.paintScale || 1) };
                        }""")
                        self.assertLessEqual(paint_dims_j['h'], 16000, f'#paint height exceeded GPU cap: {paint_dims_j}')
                        self.assertEqual(paint_dims_j['h'], 16000)
                        self.assertLess(paint_dims_j['scale'], 1.0)

                        # Zoom to 100% and scroll down so y=16,500 is centered in the viewport!
                        page.evaluate("""() => {
                            document.getElementById('percent').click();
                            const vp = document.getElementById('viewport');
                            const st = document.getElementById('stage');
                            vp.scrollTop = st.offsetTop + 16500 - Math.round(vp.clientHeight / 2);
                        }""")
                        page.wait_for_timeout(120)

                        # Compute EXACT client pixel for image coordinate (300, 16500)
                        target_img_x, target_img_y = 300.0, 16500.0
                        client_pt = page.evaluate("""([ix, iy]) => {
                            const r = document.getElementById('stage').getBoundingClientRect();
                            return { cx: r.left + ix, cy: r.top + iy };
                        }""", [target_img_x, target_img_y])
                        sx, sy = client_pt['cx'], client_pt['cy']

                        # Paint a smooth 25-step stroke in J mode starting at EXACT (300, 16500) -> (400, 16500)
                        t_start = time.perf_counter()
                        page.mouse.move(sx, sy)
                        page.mouse.down()
                        for step in range(1, 26):
                            page.mouse.move(sx + step * 4, sy)
                        page.mouse.up()
                        stroke_ms = (time.perf_counter() - t_start) * 1000.0
                        page.wait_for_timeout(350)

                        print(f'[PERF 720x16991 J-brush] 25-step stroke completed in {stroke_ms:.1f}ms (canvas={paint_dims_j["w"]}x{paint_dims_j["h"]})', flush=True)
                        self.assertLess(stroke_ms, 1500.0)
                        self.assertGreaterEqual(len(captured_mask_payloads), 1)
                        # Verify backend received EXACT full-res image coordinates (±1px!) uncorrupted by 16000px canvas scale!
                        pts = captured_mask_payloads[-1].get('points') or (captured_mask_payloads[-1].get('strokes', [{}])[0].get('points', []))
                        self.assertAlmostEqual(pts[0][0], target_img_x, delta=1.0, msg=f'J-brush X drift: {pts[0]} vs {target_img_x}')
                        self.assertAlmostEqual(pts[0][1], target_img_y, delta=1.0, msg=f'J-brush Y drift: {pts[0]} vs {target_img_y}')
                        self.assertAlmostEqual(pts[-1][0], target_img_x + 100.0, delta=1.0)
                        self.assertAlmostEqual(pts[-1][1], target_img_y, delta=1.0)

                        # Exit J mode
                        page.keyboard.press('Escape')
                        page.wait_for_timeout(120)

                        # 2) Enter Brush mode (B) and verify backing canvas capped <= 16000 + EXACT ±1px coords at y=16500!
                        page.keyboard.press('b')
                        page.wait_for_selector('#brushBar.visible')
                        paint_dims_b = page.evaluate("""() => {
                            const c = document.getElementById('paint');
                            return { w: c.width, h: c.height };
                        }""")
                        self.assertLessEqual(paint_dims_b['h'], 16000)

                        with page.expect_response(lambda r: '/brush-stroke' in r.url and r.ok):
                            page.mouse.move(sx, sy)
                            page.mouse.down()
                            for step in range(1, 11):
                                page.mouse.move(sx + step * 5, sy + 20)
                            page.mouse.up()
                        page.wait_for_timeout(150)
                        self.assertGreaterEqual(len(captured_brush_payloads), 1)
                        b_pts = captured_brush_payloads[-1].get('points') or []
                        self.assertAlmostEqual(b_pts[0][0], target_img_x, delta=1.0, msg=f'B-brush X drift: {b_pts[0]}')
                        self.assertAlmostEqual(b_pts[0][1], target_img_y, delta=1.0, msg=f'B-brush Y drift: {b_pts[0]}')
                        self.assertAlmostEqual(b_pts[-1][0], target_img_x + 50.0, delta=1.0)
                        self.assertAlmostEqual(b_pts[-1][1], target_img_y + 20.0, delta=1.0)

                        self.assertEqual(errors, [], f'Browser JS errors: {errors}')
                        browser.close()
                finally:
                    server.should_exit = True
                    thread.join(timeout=5)


if __name__ == '__main__':
    unittest.main()
