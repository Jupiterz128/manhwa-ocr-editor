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
import web_api as studio
from bubble_cleaner import encode_patch
from manhwa_ocr import Bubble, Page, read_mtp, write_mtp
from text_layout import layout_text
from text_style_sampler import effects, extract_auto_gradient, sample_gradient_line, styled_tile


class GradientOverlayUnitTests(unittest.TestCase):
    def test_effects_multi_stop_and_legacy_backwards_compatibility(self):
        # Legacy 2-color payload auto-populates stops + Photoshop Classic defaults
        legacy = effects({
            'gradient': {
                'enabled': True,
                'start_color': [10, 20, 30],
                'end_color': [200, 210, 220],
                'angle': 45,
            }
        })['gradient']
        self.assertTrue(legacy['enabled'])
        self.assertEqual(legacy['stops'], [
            {'pos': 0, 'color': '#0A141E'},
            {'pos': 100, 'color': '#C8D2DC'},
        ])
        self.assertEqual(legacy['angle'], 45)
        self.assertEqual(legacy['scale'], 100)
        self.assertEqual(legacy['opacity'], 100)
        self.assertFalse(legacy['reverse'])
        self.assertEqual(legacy['style'], 'linear')
        self.assertEqual(legacy['blend_mode'], 'normal')
        self.assertTrue(legacy['align_with_layer'])

        # Full 3-stop Photoshop Classic payload normalizes, sorts stops, and syncs start/end_color
        rich = effects({
            'gradient': {
                'enabled': True,
                'stops': [
                    {'pos': 100, 'color': '#b4ba97'},
                    {'pos': 0, 'color': '#000000'},
                    {'pos': 50, 'color': '#556644'},
                ],
                'angle': -135,
                'scale': 125,
                'opacity': 80,
                'reverse': True,
                'style': 'reflected',
                'blend_mode': 'multiply',
                'align_with_layer': False,
            }
        })['gradient']
        self.assertEqual(rich['stops'], [
            {'pos': 0, 'color': '#000000'},
            {'pos': 50, 'color': '#556644'},
            {'pos': 100, 'color': '#B4BA97'},
        ])
        self.assertEqual(rich['start_color'], [0, 0, 0])
        self.assertEqual(rich['end_color'], [180, 186, 151])
        self.assertEqual(rich['angle'], -135)
        self.assertEqual(rich['scale'], 125)
        self.assertEqual(rich['opacity'], 80)
        self.assertTrue(rich['reverse'])
        self.assertEqual(rich['style'], 'reflected')
        self.assertEqual(rich['blend_mode'], 'multiply')
        self.assertFalse(rich['align_with_layer'])

    def test_styled_tile_and_persistence_roundtrip_sqlite_json_mtp(self):
        im = Image.new('RGB', (480, 320), 'white')
        b = Bubble(box=[40, 40, 440, 260], text='GRAD', translation='ไล่สีสามจุดทดสอบ', score=0.98)
        b.text_layer = layout_text(im, b)
        grad_cfg = {
            'enabled': True,
            'stops': [
                {'pos': 0, 'color': '#000000'},
                {'pos': 50, 'color': '#556644'},
                {'pos': 100, 'color': '#B4BA97'},
            ],
            'angle': -45,
            'scale': 120,
            'opacity': 90,
            'reverse': True,
            'style': 'radial',
            'blend_mode': 'overlay',
            'align_with_layer': False,
        }
        # PNG preview tile renders cleanly for all 3 gradient styles
        tile = Image.new('RGBA', (120, 60), (20, 20, 20, 255))
        for st in ('linear', 'radial', 'reflected'):
            out = styled_tile(tile, {'gradient': {**grad_cfg, 'style': st}})
            arr = np.asarray(out)
            self.assertEqual(arr.shape, (60, 120, 4))
            self.assertGreater(int(np.ptp(arr[:, :, :3])), 20)

        # Roundtrip across SQLite, JSON, and MTP
        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'store'):
            root = Path(tmp)
            src = root / '01.png'
            im.save(src)
            studio.save('gjob', '01.png', [Page(str(src), [b])], {})
            studio.action('gjob', 0, 'edit', {'id': b.id, 'style': {'gradient': grad_cfg}})
            pages_sql, _ = studio.load('gjob')
            saved_g = pages_sql[0].bubbles[0].text_layer['gradient']
            self.assertEqual(len(saved_g['stops']), 3)
            self.assertEqual(saved_g['stops'][1], {'pos': 50, 'color': '#556644'})
            self.assertEqual(saved_g['angle'], -45)
            self.assertEqual(saved_g['scale'], 120)
            self.assertEqual(saved_g['opacity'], 90)
            self.assertTrue(saved_g['reverse'])
            self.assertEqual(saved_g['style'], 'radial')
            self.assertEqual(saved_g['blend_mode'], 'overlay')
            self.assertFalse(saved_g['align_with_layer'])

            # JSON roundtrip
            jpath = root / 'gproj.json'
            studio.save_json_project('gjob', {'path': str(jpath)})
            opened = studio.open_json_project({'path': str(jpath)})
            pages_json, _ = studio.load(opened['key'])
            self.assertEqual(pages_json[0].bubbles[0].text_layer['gradient'], saved_g)

            # MTP roundtrip
            mtp = root / 'gproj.mtp'
            write_mtp(mtp, pages_sql, {}, threading.Event(), lambda _: None)
            pages_mtp, _, _ = read_mtp(mtp, threading.Event(), lambda _: None, root / 'unpacked')
            self.assertEqual(pages_mtp[0].bubbles[0].text_layer['gradient'], saved_g)

    def _make_stroked_gradient_patch(self, w=260, h=140, axis='vertical', stops=None, noise_seed=None):
        """Render a synthetic bubble interior: white background + thick black outline + gradient fill."""
        stops = stops or [(240, 35, 35), (250, 210, 30), (30, 120, 245)]
        arr = np.full((h, w, 3), 255, dtype=np.float32)
        # Lettering block inside box with generous white perimeter + 5px dark black outline
        x0, y0, x1, y1 = 26, 20, w - 26, h - 20
        arr[y0 - 5:y1 + 5, x0 - 5:x1 + 5] = (12, 12, 14)
        yy, xx = np.mgrid[y0:y1, x0:x1]
        if axis == 'vertical':
            t = (yy - y0) / max(1.0, float(y1 - y0 - 1))
        elif axis == 'horizontal':
            t = (xx - x0) / max(1.0, float(x1 - x0 - 1))
        elif axis == 'diagonal':
            t = ((xx - x0) / max(1.0, float(x1 - x0 - 1)) + (yy - y0) / max(1.0, float(y1 - y0 - 1))) * 0.5
        else:
            t = np.zeros_like(xx, dtype=np.float32)
        if len(stops) == 3:
            c0 = np.array(stops[0], dtype=np.float32)
            c1 = np.array(stops[1], dtype=np.float32)
            c2 = np.array(stops[2], dtype=np.float32)
            fill = np.where(
                t[:, :, None] <= 0.5,
                c0 + (t[:, :, None] * 2.0) * (c1 - c0),
                c1 + ((t[:, :, None] - 0.5) * 2.0) * (c2 - c1),
            )
        else:
            c0 = np.array(stops[0], dtype=np.float32)
            c1 = np.array(stops[-1], dtype=np.float32)
            fill = c0 + t[:, :, None] * (c1 - c0)
        arr[y0:y1, x0:x1] = fill
        if noise_seed is not None:
            rng = np.random.default_rng(noise_seed)
            arr += rng.normal(0.0, 4.0, arr.shape)
        return Image.fromarray(np.clip(np.round(arr), 0, 255).astype(np.uint8), mode='RGB')

    @staticmethod
    def _hex_to_rgb(hx):
        s = hx.lstrip('#')
        return np.array([int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)], dtype=np.float32)

    def test_auto_gradient_extraction_vertical_horizontal_diagonal_and_solid(self):
        # 1) Vertical 3-stop (Red -> Yellow -> Blue) with black stroke on white background
        im_v = self._make_stroked_gradient_patch(axis='vertical', stops=[(235, 30, 30), (245, 220, 25), (25, 110, 240)])
        res_v = extract_auto_gradient(im_v, [0, 0, im_v.width, im_v.height])
        self.assertTrue(res_v['found'], res_v)
        gv = res_v['gradient']
        self.assertTrue(gv['enabled'])
        self.assertEqual(gv['angle'], -90)
        self.assertEqual(len(gv['stops']), 3)
        self.assertEqual([s['pos'] for s in gv['stops']], [0, 50, 100])
        self.assertLess(np.linalg.norm(self._hex_to_rgb(gv['stops'][0]['color']) - [235, 30, 30]), 40)
        self.assertLess(np.linalg.norm(self._hex_to_rgb(gv['stops'][1]['color']) - [245, 220, 25]), 40)
        self.assertLess(np.linalg.norm(self._hex_to_rgb(gv['stops'][2]['color']) - [25, 110, 240]), 40)

        # 2) Horizontal 2-stop (Magenta -> Cyan) with black stroke
        im_h = self._make_stroked_gradient_patch(axis='horizontal', stops=[(230, 30, 180), (20, 210, 235)])
        res_h = extract_auto_gradient(im_h, [0, 0, im_h.width, im_h.height])
        self.assertTrue(res_h['found'], res_h)
        gh = res_h['gradient']
        self.assertEqual(gh['angle'], 0)
        self.assertGreaterEqual(len(gh['stops']), 2)
        self.assertLess(np.linalg.norm(self._hex_to_rgb(gh['stops'][0]['color']) - [230, 30, 180]), 40)
        self.assertLess(np.linalg.norm(self._hex_to_rgb(gh['stops'][-1]['color']) - [20, 210, 235]), 40)

        # 3) Diagonal gradient (top-left -> bottom-right, angle ~ -45 deg)
        im_d = self._make_stroked_gradient_patch(w=220, h=220, axis='diagonal', stops=[(240, 50, 40), (30, 210, 90)])
        res_d = extract_auto_gradient(im_d, [0, 0, im_d.width, im_d.height])
        self.assertTrue(res_d['found'], res_d)
        self.assertAlmostEqual(res_d['gradient']['angle'], -45, delta=8)

        # 4) Solid color with black outline -> must NOT falsely detect gradient
        im_s = self._make_stroked_gradient_patch(axis='solid', stops=[(220, 45, 45), (220, 45, 45)])
        res_s = extract_auto_gradient(im_s, [0, 0, im_s.width, im_s.height])
        self.assertFalse(res_s['found'])
        self.assertTrue(res_s.get('is_solid'))
        self.assertLess(np.linalg.norm(np.array(res_s['solid_color'], dtype=np.float32) - [220, 45, 45]), 15)

    def test_line_sampling_filters_bg_and_dark_stroke_and_computes_angle(self):
        # Vertical 3-stop gradient with JPEG-like noise + black outline + white BG at both ends
        im = self._make_stroked_gradient_patch(
            w=260, h=180, axis='vertical',
            stops=[(240, 35, 35), (250, 215, 25), (30, 115, 245)],
            noise_seed=42,
        )
        # Drag from white top BG (y=4) through black stroke & gradient to white bottom BG (y=175)
        res = sample_gradient_line(im, 130, 4, 130, 175)
        self.assertTrue(res['found'], res)
        g = res['gradient']
        self.assertTrue(g['enabled'])
        self.assertEqual(g['angle'], -90)
        self.assertEqual([s['pos'] for s in g['stops']], [0, 50, 100])
        # Verify white BG & black stroke were filtered out -> stops match Red, Gold, Blue!
        self.assertLess(np.linalg.norm(self._hex_to_rgb(g['stops'][0]['color']) - [240, 35, 35]), 45)
        self.assertLess(np.linalg.norm(self._hex_to_rgb(g['stops'][1]['color']) - [250, 215, 25]), 45)
        self.assertLess(np.linalg.norm(self._hex_to_rgb(g['stops'][2]['color']) - [30, 115, 245]), 45)
        self.assertLess(res['kept_samples'], res['total_samples'])

        # Bottom-to-top drag reverses stops & yields angle +90 deg
        res_up = sample_gradient_line(im, 130, 175, 130, 4)
        self.assertTrue(res_up['found'])
        self.assertEqual(res_up['gradient']['angle'], 90)
        self.assertLess(np.linalg.norm(self._hex_to_rgb(res_up['gradient']['stops'][0]['color']) - [30, 115, 245]), 45)
        self.assertLess(np.linalg.norm(self._hex_to_rgb(res_up['gradient']['stops'][2]['color']) - [240, 35, 35]), 45)

        # Diagonal left->right down drag yields -45 deg
        res_diag = sample_gradient_line(im, 40, 30, 140, 130)
        self.assertTrue(res_diag['found'])
        self.assertEqual(res_diag['gradient']['angle'], -45)

        # Too-short drag is rejected safely
        res_short = sample_gradient_line(im, 50, 50, 51, 51)
        self.assertFalse(res_short['found'])
        self.assertEqual(res_short['reason'], 'line_too_short')

        # Style library persistence roundtrip with extracted 3-stop gradient
        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'STYLE_LIBRARY_PATH', Path(tmp) / 'style_library.json'):
            created = studio.api_save_library_style({
                'name': 'Auto Extracted Grad',
                'include_fx': True,
                'gradient': g,
            })
            lib = studio.load_style_library()
            saved_st = next(s for s in lib['styles'] if s['id'] == created['style']['id'])
            self.assertEqual(saved_st['gradient']['stops'], g['stops'])
            self.assertEqual(saved_st['gradient']['angle'], g['angle'])

        # Verify JSX PSD GrFl builder contract for extracted multi-stop gradient
        jsx = (Path(__file__).resolve().parents[1] / 'text_layer_fx.jsx').read_text(encoding='utf-8')
        self.assertIn('c("GrFl")', jsx)
        self.assertIn('c("Clrs")', jsx)
        self.assertIn('c("Angl")', jsx)


@unittest.skipUnless(os.getenv('TEST_STUDIO_BROWSER') == '1', 'requires Chromium and Photopea')
class GradientOverlayBrowserTests(unittest.TestCase):
    def test_photoshop_gradient_modal_60fps_multistop_del_and_photopea_psd_export(self):
        import uvicorn
        from playwright.sync_api import sync_playwright
        from psd_tools import PSDImage

        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'studio'):
            im = Image.new('RGB', (640, 480), '#f8fafc')
            dr = ImageDraw.Draw(im)
            dr.rounded_rectangle((60, 60, 560, 240), radius=24, fill='white', outline='#111111', width=4)
            path = Path(tmp) / 'grad_page.png'
            im.save(path)

            b1 = Bubble(box=[60, 60, 560, 240], text='MAGIC!', translation='พลังเวทย์สามสี!', score=0.98)
            b1.text_layer = layout_text(im, b1)
            b2 = Bubble(box=[80, 290, 420, 410], text='SECOND', translation='บอลลูนสำรอง', score=0.96)
            b2.text_layer = layout_text(im, b2)

            key = 'gradfx'
            studio.save(key, 'grad_page.png', [Page(str(path), [b1, b2])], {})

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

                    with sync_playwright() as pw:
                        browser = pw.chromium.launch()
                        ctx = browser.new_context(viewport={'width': 1920, 'height': 1080}, device_scale_factor=1)
                        tab = ctx.new_page()
                        errors = []
                        tab.on('pageerror', lambda err: errors.append(str(err)))
                        tab.add_init_script(f"localStorage.setItem('studio-project','{key}')")
                        tab.goto(f'http://127.0.0.1:{sock.getsockname()[1]}')
                        tab.locator('#bid').wait_for()

                        # Open Photoshop Classic Gradient Overlay window from Inspector
                        tab.locator('#openGradBtn').click()
                        modal = tab.locator('#gradModal')
                        modal.wait_for(state='visible')

                        # 1) Drag window header smoothly with translate3d at 60fps
                        head_bb = tab.locator('#gradHeader').bounding_box()
                        before_modal = modal.bounding_box()
                        tab.mouse.move(head_bb['x'] + 40, head_bb['y'] + 12)
                        tab.mouse.down()
                        win_fps = tab.evaluate("""() => new Promise(resolve => {
                          let first = 0, count = 0;
                          function step(t) {
                            first ||= t;
                            gradHeader.dispatchEvent(new PointerEvent('pointermove', {
                              pointerId: gradWinDrag.id, clientX: gradWinDrag.dx + 420 + count, clientY: gradWinDrag.dy + 90, buttons: 1
                            }));
                            if (++count === 61) resolve(60000 / (t - first)); else requestAnimationFrame(step);
                          }
                          requestAnimationFrame(step);
                        })""")
                        tab.mouse.up()
                        after_modal = modal.bounding_box()
                        self.assertGreater(abs(after_modal['x'] - before_modal['x']), 20)

                        # 2) Verify 60fps smooth drag with ZERO DOM recreation on Opacity, Angle, Scale, Angle Dial, and Color Stop pin
                        drag_metrics = tab.evaluate("""() => new Promise(resolve => {
                          const opEl = document.getElementById('gmOpacity');
                          const angEl = document.getElementById('gmAngle');
                          const sclEl = document.getElementById('gmScale');
                          const dial = document.getElementById('gmDial');
                          const pin0 = document.querySelector('#gmStops .gm-stop');
                          const dialRect = dial.getBoundingClientRect();
                          const cx = dialRect.left + dialRect.width / 2, cy = dialRect.top + dialRect.height / 2;

                          dial.dispatchEvent(new PointerEvent('pointerdown', { pointerId: 7, button: 0, clientX: cx + 15, clientY: cy }));
                          let first = 0, count = 0;
                          function step(t) {
                            first ||= t;
                            opEl.value = String(40 + (count % 60)); opEl.dispatchEvent(new Event('input'));
                            sclEl.value = String(60 + (count % 80)); sclEl.dispatchEvent(new Event('input'));
                            angEl.value = String(-180 + count * 6); angEl.dispatchEvent(new Event('input'));
                            const rad = (count * 6) * Math.PI / 180;
                            dial.dispatchEvent(new PointerEvent('pointermove', { pointerId: 7, clientX: cx + Math.cos(rad) * 16, clientY: cy - Math.sin(rad) * 16, buttons: 1 }));
                            if (++count === 61) {
                              dial.dispatchEvent(new PointerEvent('pointerup', { pointerId: 7 }));
                              resolve({
                                fps: 60000 / (t - first),
                                sameOpacityNode: opEl === document.getElementById('gmOpacity'),
                                sameAngleNode: angEl === document.getElementById('gmAngle'),
                                sameScaleNode: sclEl === document.getElementById('gmScale'),
                                samePinNode: pin0 === document.querySelector('#gmStops .gm-stop'),
                                liveBg: document.querySelector('.bubble.selected span').style.backgroundImage,
                              });
                            } else requestAnimationFrame(step);
                          }
                          requestAnimationFrame(step);
                        })""")
                        self.assertTrue(drag_metrics['sameOpacityNode'])
                        self.assertTrue(drag_metrics['sameAngleNode'])
                        self.assertTrue(drag_metrics['sameScaleNode'])
                        self.assertTrue(drag_metrics['samePinNode'])
                        self.assertIn('gradient(', drag_metrics['liveBg'])

                        # Test Cancel restores original state (gradient disabled) without backend save
                        tab.locator('#gmCancel').click()
                        modal.wait_for(state='hidden')
                        self.assertFalse(tab.locator('#gradient').is_checked())

                        # 3) Re-open, add 3rd color stop by clicking bar, drag stop smoothly without DOM recreation, then delete via Delete key (without deleting balloon!)
                        tab.locator('#openGradBtn').click()
                        modal.wait_for(state='visible')
                        self.assertEqual(tab.locator('#gmStops .gm-stop').count(), 2)
                        bar_bb = tab.locator('#gmBar').bounding_box()
                        tab.mouse.click(bar_bb['x'] + bar_bb['width'] * 0.5, bar_bb['y'] + bar_bb['height'] * 0.5)
                        self.assertEqual(tab.locator('#gmStops .gm-stop').count(), 3)

                        # Drag middle stop from ~50% to ~70% and verify pin stays mounted during drag
                        mid_pin = tab.locator('#gmStops .gm-stop').nth(1)
                        mid_bb = mid_pin.bounding_box()
                        tab.mouse.move(mid_bb['x'] + mid_bb['width'] / 2, mid_bb['y'] + mid_bb['height'] / 2)
                        tab.mouse.down()
                        tab.mouse.move(bar_bb['x'] + bar_bb['width'] * 0.72, mid_bb['y'] + mid_bb['height'] / 2, steps=6)
                        moved_pos = int(tab.locator('#gmStopPos').input_value())
                        self.assertGreaterEqual(moved_pos, 66)
                        tab.mouse.up()

                        # Press Delete key -> deletes 3rd stop, NEVER deletes balloon behind modal!
                        bubbles_before = tab.locator('.bubble').count()
                        tab.keyboard.press('Delete')
                        self.assertEqual(tab.locator('#gmStops .gm-stop').count(), 2)
                        self.assertEqual(tab.locator('.bubble').count(), bubbles_before)

                        # Pressing Delete again with only 2 stops must keep 2 stops & keep all balloons!
                        tab.keyboard.press('Delete')
                        self.assertEqual(tab.locator('#gmStops .gm-stop').count(), 2)
                        self.assertEqual(tab.locator('.bubble').count(), bubbles_before)

                        # 4) Configure exact 3-stop Photoshop Classic gradient & click OK
                        tab.locator('#gmStops .gm-stop').nth(0).click()
                        tab.locator('#gmStopColor').fill('#000000')
                        tab.locator('#gmStops .gm-stop').nth(1).click()
                        tab.locator('#gmStopColor').fill('#b4ba97')
                        tab.mouse.click(bar_bb['x'] + bar_bb['width'] * 0.5, bar_bb['y'] + bar_bb['height'] * 0.5)
                        self.assertEqual(tab.locator('#gmStops .gm-stop').count(), 3)
                        tab.locator('#gmStopColor').fill('#556644')
                        tab.locator('#gmStopPos').fill('50')
                        tab.locator('#gmStopPos').dispatch_event('change')

                        tab.locator('#gmBlend').select_option('multiply')
                        tab.locator('#gmOpacity').fill('85')
                        tab.locator('#gmOpacity').dispatch_event('input')
                        tab.locator('#gmReverse').check()
                        tab.locator('#gmStyle').select_option('linear')
                        tab.locator('#gmAngleNum').fill('30')
                        tab.locator('#gmAngleNum').dispatch_event('input')
                        tab.locator('#gmScaleNum').fill('120')
                        tab.locator('#gmScaleNum').dispatch_event('input')
                        tab.locator('#gmAlign').uncheck()

                        with tab.expect_response(lambda r: '/edit' in r.url and r.ok):
                            tab.locator('#gmOk').click()
                        modal.wait_for(state='hidden')
                        self.assertTrue(tab.locator('#gradient').is_checked())

                        # Verify persisted in SQLite
                        saved_pages, _ = studio.load(key)
                        g_saved = saved_pages[0].bubbles[0].text_layer['gradient']
                        self.assertTrue(g_saved['enabled'])
                        self.assertEqual(len(g_saved['stops']), 3)
                        self.assertEqual(g_saved['angle'], 30)
                        self.assertEqual(g_saved['scale'], 120)
                        self.assertEqual(g_saved['opacity'], 85)
                        self.assertTrue(g_saved['reverse'])
                        self.assertEqual(g_saved['blend_mode'], 'multiply')
                        self.assertFalse(g_saved['align_with_layer'])

                        # 5) Export PSD via Photopea from Studio UI and inspect binary GrFl descriptor
                        tab.locator('[data-cmd=export]').click()
                        tab.locator('#format').select_option('psd')
                        tab.locator('#modal button.primary').click()
                        tab.locator('#exportStatus.export-ok').wait_for(timeout=120000)

                        psd_path = next((studio.ROOT / key / 'exports').glob('*/*.psd'))
                        doc = PSDImage.open(psd_path)
                        type_layer = next(l for l in doc.descendants() if l.kind == 'type' and b1.id in l.name)
                        self.assertIn('GradientOverlay', {e.name for e in type_layer.effects if e.enabled})
                        fx = type_layer.tagged_blocks.get_data(b'lfx2')
                        grfl = fx[b'GrFl']
                        clrs = grfl[b'Grad'][b'Clrs']
                        self.assertEqual(len(clrs), 3, f'Expected 3 gradient stops in PSD GrFl, got {len(clrs)}')
                        locs = [int(s[b'Lctn']) for s in clrs]
                        self.assertEqual(locs[0], 0)
                        self.assertAlmostEqual(locs[1], 2048, delta=60)
                        self.assertEqual(locs[2], 4096)
                        self.assertAlmostEqual(float(grfl[b'Angl']), 30.0, delta=0.5)
                        self.assertAlmostEqual(float(grfl[b'Scl ']), 120.0, delta=0.5)
                        self.assertAlmostEqual(float(grfl[b'Opct']), 85.0, delta=0.5)
                        self.assertTrue(bool(grfl[b'Rvrs']))
                        self.assertFalse(bool(grfl[b'Algn']))

                        print(
                            f'Gradient Overlay verified: win_drag={win_fps:.1f}fps, sliders_dial={drag_metrics["fps"]:.1f}fps, PSD GrFl stops={len(clrs)}',
                            flush=True,
                        )
                        self.assertEqual(errors, [], f'Browser JS errors: {errors}')
                        ctx.close()
                        browser.close()
                finally:
                    server.should_exit = True
                    thread.join(10)

    def test_auto_and_drag_gradient_eyedropper_e2e_responsive_undo_and_psd_grfl(self):
        import uvicorn
        from playwright.sync_api import sync_playwright
        from psd_tools import PSDImage

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(studio, 'ROOT', Path(tmp) / 'studio'), \
             patch.object(studio, 'STYLE_LIBRARY_PATH', Path(tmp) / 'style_library.json'):
            im = Image.new('RGB', (720, 620), '#f8fafc')
            dr = ImageDraw.Draw(im)

            # Bubble 1: original artwork has vertical Red -> Gold -> Blue gradient with thick black outline
            b1_box = [60, 40, 420, 220]
            dr.rounded_rectangle(b1_box, radius=18, fill='#FFFFFF', outline='#111111', width=3)
            arr = np.asarray(im, dtype=np.uint8).copy()
            # Paint stroked gradient block inside b1_box
            arr[68:192, 96:384] = (10, 10, 12)
            for yy in range(74, 186):
                t = (yy - 74) / float(185 - 74)
                if t <= 0.5:
                    u = t * 2.0
                    col = (240 + (250 - 240) * u, 30 + (215 - 30) * u, 30 + (25 - 30) * u)
                else:
                    u = (t - 0.5) * 2.0
                    col = (250 + (25 - 250) * u, 215 + (115 - 215) * u, 25 + (245 - 25) * u)
                arr[yy, 102:378] = np.clip(np.round(col), 0, 255).astype(np.uint8)

            # Bubble 2: solid crimson lettering with black outline (Auto should report solid, no gradient)
            b2_box = [60, 260, 420, 400]
            arr[260:400, 60:420] = (255, 255, 255)
            arr[284:376, 100:380] = (10, 10, 12)
            arr[290:370, 106:374] = (220, 40, 50)

            # Bubble 3: horizontal Magenta -> Cyan gradient with black outline (for drag-pick test)
            b3_box = [60, 430, 420, 580]
            arr[430:580, 60:420] = (255, 255, 255)
            arr[456:554, 96:384] = (10, 10, 12)
            for xx in range(102, 378):
                t = (xx - 102) / float(377 - 102)
                col = (230 + (20 - 230) * t, 30 + (210 - 30) * t, 180 + (235 - 180) * t)
                arr[462:548, xx] = np.clip(np.round(col), 0, 255).astype(np.uint8)

            orig_im = Image.fromarray(arr, mode='RGB')
            path = Path(tmp) / 'grad_extract_page.png'
            orig_im.save(path)

            b1 = Bubble(box=b1_box, text='FIRE', translation='พลังเปลวเพลิง!', score=0.99)
            b1.text_layer = layout_text(orig_im, b1)
            b2 = Bubble(box=b2_box, text='FLAT', translation='ข้อความสีเดียว', score=0.98)
            b2.text_layer = layout_text(orig_im, b2)
            b3 = Bubble(box=b3_box, text='CYBER', translation='คลื่นพลังไซเบอร์', score=0.98)
            b3.text_layer = layout_text(orig_im, b3)

            page_obj = Page(str(path), [b1, b2, b3])
            # Clean all 3 bubbles to pure white so original lettering is ONLY visible when #artOrig is shown!
            patches = []
            for bb in (b1, b2, b3):
                x0, y0, x1, y1 = bb.box
                clean_patch = Image.new('RGB', (x1 - x0, y1 - y0), '#FFFFFF')
                mask = np.full((y1 - y0, x1 - x0), 255, dtype=np.uint8)
                patches.append(encode_patch(bb.box, clean_patch, mask, method='solid', bubble_id=bb.id))
            page_obj.clean_patches = patches

            key = 'gradauto'
            studio.save(key, 'grad_extract_page.png', [page_obj], {})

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

                    with sync_playwright() as pw:
                        browser = pw.chromium.launch()
                        ctx = browser.new_context(viewport={'width': 1920, 'height': 1080}, device_scale_factor=1)
                        tab = ctx.new_page()
                        page_errors = []
                        console_errors = []
                        tab.on('pageerror', lambda err: page_errors.append(str(err)))
                        tab.on('console', lambda msg: console_errors.append(msg.text) if msg.type == 'error' else None)
                        tab.add_init_script(f"localStorage.setItem('studio-project','{key}')")
                        tab.goto(f'http://127.0.0.1:{sock.getsockname()[1]}')
                        tab.locator('#bid').wait_for()
                        tab.wait_for_function("document.getElementById('art').complete && document.getElementById('art').naturalWidth === 720")

                        # 1) Verify UI placement & responsive safety across 1920x1080, 1366x768, 1280x720
                        # Zero gradient-picker buttons in header, topBar, bottom float tools, or floating textBar
                        leaked = tab.evaluate("""() => ({
                          header: document.querySelectorAll('header #gradAutoBtn, header #gradDragPickBtn').length,
                          topBar: document.querySelectorAll('#topBar #gradAutoBtn, #topBar #gradDragPickBtn').length,
                          tools: document.querySelectorAll('.float.tools #gradAutoBtn, .float.tools #gradDragPickBtn').length,
                          textBar: document.querySelectorAll('#textBar #gradAutoBtn, #textBar #gradDragPickBtn').length,
                          inRightFx: !!document.querySelector('#right .fx-grad-block #gradAutoBtn') && !!document.querySelector('#right .fx-grad-block #gradDragPickBtn'),
                        })""")
                        self.assertEqual(leaked['header'], 0)
                        self.assertEqual(leaked['topBar'], 0)
                        self.assertEqual(leaked['tools'], 0)
                        self.assertEqual(leaked['textBar'], 0)
                        self.assertTrue(leaked['inRightFx'])

                        for vw, vh in ((1920, 1080), (1366, 768), (1280, 720)):
                            tab.set_viewport_size({'width': vw, 'height': vh})
                            tab.wait_for_timeout(80)
                            geom = tab.evaluate("""() => {
                              const r = document.getElementById('right').getBoundingClientRect();
                              const a = document.getElementById('gradAutoBtn').getBoundingClientRect();
                              const d = document.getElementById('gradDragPickBtn').getBoundingClientRect();
                              const ob = document.getElementById('openGradBtn').getBoundingClientRect();
                              return {
                                rLeft: r.left, rRight: r.right,
                                a: {left: a.left, right: a.right, top: a.top, bottom: a.bottom, w: a.width, h: a.height},
                                d: {left: d.left, right: d.right, top: d.top, bottom: d.bottom, w: d.width, h: d.height},
                                obBottom: ob.bottom,
                              };
                            }""")
                            self.assertGreaterEqual(geom['a']['left'], geom['rLeft'] - 1)
                            self.assertLessEqual(geom['d']['right'], geom['rRight'] + 1)
                            self.assertLessEqual(geom['a']['right'], geom['d']['left'] + 0.5)
                            self.assertGreaterEqual(geom['a']['top'], geom['obBottom'] - 0.5)
                            self.assertGreater(geom['a']['w'], 50)
                            self.assertGreater(geom['d']['w'], 50)

                        tab.set_viewport_size({'width': 1920, 'height': 1080})
                        tab.wait_for_timeout(80)

                        # 2) Test "✨ Auto" on Bubble 1 (cleaned bubble -> reads original image!)
                        with tab.expect_response(lambda r: '/edit' in r.url and r.ok):
                            tab.locator('#gradAutoBtn').click()
                        tab.wait_for_function("document.getElementById('gradient').checked === true")
                        live_bg = tab.locator('.bubble.selected .txt-fill').evaluate('e => e.style.backgroundImage')
                        self.assertIn('linear-gradient(', live_bg)
                        saved_pages, _ = studio.load(key)
                        g1 = saved_pages[0].bubbles[0].text_layer['gradient']
                        self.assertTrue(g1['enabled'])
                        self.assertEqual(g1['angle'], -90)
                        self.assertEqual(len(g1['stops']), 3)

                        # Verify Undo (Ctrl+Z) & Redo (Ctrl+Y) work cleanly for Auto Gradient
                        tab.locator('#viewport').click(position={'x': 12, 'y': 12})
                        with tab.expect_response(lambda r: '/edit' in r.url and r.ok):
                            tab.keyboard.press('Control+z')
                        tab.wait_for_function("document.getElementById('gradient').checked === false")
                        with tab.expect_response(lambda r: '/edit' in r.url and r.ok):
                            tab.keyboard.press('Control+y')
                        tab.wait_for_function("document.getElementById('gradient').checked === true")

                        # 3) Test "✨ Auto" on Bubble 2 (solid crimson -> Toast says no gradient, gradient stays OFF)
                        tab.locator('#layers .layer-main').nth(1).click()
                        tab.wait_for_function("document.getElementById('bid').textContent === 'B02'")
                        tab.locator('#gradAutoBtn').click()
                        tab.wait_for_function("document.getElementById('notice').textContent.includes('ไม่พบการไล่สี')")
                        self.assertFalse(tab.locator('#gradient').is_checked())

                        # 4) Test "🪄 ลากดูด" on Bubble 3 (horizontal Magenta -> Cyan gradient)
                        tab.locator('#layers .layer-main').nth(2).click()
                        tab.wait_for_function("document.getElementById('bid').textContent === 'B03'")
                        self.assertFalse(tab.locator('#gradient').is_checked())

                        # Enter drag-pick mode -> crosshair cursor + original image temporarily shown above clean layer
                        tab.locator('#gradDragPickBtn').click()
                        tab.wait_for_function("document.getElementById('artOrig').classList.contains('grad-pick-orig')")
                        self.assertIn('grad-drag-picking', tab.locator('#viewport').get_attribute('class') or '')
                        self.assertEqual(tab.locator('#gradDragPickBtn').get_attribute('aria-pressed'), 'true')

                        # Esc cancels cleanly and restores canvas immediately
                        tab.keyboard.press('Escape')
                        self.assertNotIn('grad-drag-picking', tab.locator('#viewport').get_attribute('class') or '')
                        self.assertNotIn('grad-pick-orig', tab.locator('#artOrig').get_attribute('class') or '')

                        # Right-click also cancels cleanly and restores canvas immediately
                        tab.locator('#gradDragPickBtn').click()
                        tab.wait_for_function("document.getElementById('artOrig').classList.contains('grad-pick-orig')")
                        vp_bb = tab.locator('#viewport').bounding_box()
                        tab.mouse.click(vp_bb['x'] + 100, vp_bb['y'] + 100, button='right')
                        self.assertNotIn('grad-drag-picking', tab.locator('#viewport').get_attribute('class') or '')
                        self.assertNotIn('grad-pick-orig', tab.locator('#artOrig').get_attribute('class') or '')

                        # Re-enter drag-pick mode and drag across Bubble 3 original horizontal gradient (left BG -> right BG)
                        tab.locator('#gradDragPickBtn').click()
                        tab.wait_for_function("document.getElementById('artOrig').complete && document.getElementById('artOrig').naturalWidth === 720")

                        def img_to_client(ix, iy):
                            return tab.evaluate(
                                """([ix, iy]) => {
                                  const r = document.getElementById('stage').getBoundingClientRect();
                                  return [r.left + (ix / 720) * r.width, r.top + (iy / 620) * r.height];
                                }""",
                                [ix, iy],
                            )

                        sx, sy = img_to_client(70, 505)   # Left white BG outside black stroke
                        ex, ey = img_to_client(410, 505)  # Right white BG outside black stroke

                        # Verify ZERO getBoundingClientRect() calls during pointermove + guide visible
                        tab.evaluate("""() => {
                          window.__gradBcrCalls = 0;
                          const origBcr = Element.prototype.getBoundingClientRect;
                          window.__origBcr = origBcr;
                          Element.prototype.getBoundingClientRect = function() {
                            if (window.__countingGradMove) window.__gradBcrCalls++;
                            return origBcr.apply(this, arguments);
                          };
                        }""")
                        tab.mouse.move(sx, sy)
                        tab.mouse.down()
                        tab.evaluate("() => { window.__countingGradMove = true; }")
                        tab.mouse.move((sx + ex) * 0.5, sy, steps=8)
                        tab.wait_for_timeout(30)
                        guide_visible_during_drag = tab.evaluate("() => !document.getElementById('gradPickGuide').hidden")
                        tab.mouse.move(ex, ey, steps=8)
                        bcr_during_move = tab.evaluate("""() => {
                          window.__countingGradMove = false;
                          Element.prototype.getBoundingClientRect = window.__origBcr;
                          return window.__gradBcrCalls;
                        }""")
                        self.assertTrue(guide_visible_during_drag, 'Guide line must be visible during drag')
                        self.assertEqual(bcr_during_move, 0, f'Expected 0 getBoundingClientRect calls during pointermove, got {bcr_during_move}')

                        with tab.expect_response(lambda r: '/edit' in r.url and r.ok):
                            tab.mouse.up()

                        # Canvas must immediately restore after mouse release!
                        self.assertNotIn('grad-drag-picking', tab.locator('#viewport').get_attribute('class') or '')
                        self.assertNotIn('grad-pick-orig', tab.locator('#artOrig').get_attribute('class') or '')
                        self.assertTrue(tab.evaluate("() => document.getElementById('gradPickGuide').hidden"))
                        self.assertTrue(tab.locator('#gradient').is_checked())

                        # Verify extracted 3-stop horizontal gradient saved in SQLite
                        saved_pages2, _ = studio.load(key)
                        g3 = saved_pages2[0].bubbles[2].text_layer['gradient']
                        self.assertTrue(g3['enabled'])
                        self.assertEqual(g3['angle'], 0)
                        self.assertEqual([s['pos'] for s in g3['stops']], [0, 50, 100])
                        self.assertLess(np.linalg.norm(GradientOverlayUnitTests._hex_to_rgb(g3['stops'][0]['color']) - [230, 30, 180]), 50)
                        self.assertLess(np.linalg.norm(GradientOverlayUnitTests._hex_to_rgb(g3['stops'][2]['color']) - [20, 210, 235]), 50)

                        # Verify Undo/Redo on drag-picked gradient
                        tab.locator('#viewport').click(position={'x': 12, 'y': 12})
                        with tab.expect_response(lambda r: '/edit' in r.url and r.ok):
                            tab.keyboard.press('Control+z')
                        tab.wait_for_function("document.getElementById('gradient').checked === false")
                        with tab.expect_response(lambda r: '/edit' in r.url and r.ok):
                            tab.keyboard.press('Control+y')
                        tab.wait_for_function("document.getElementById('gradient').checked === true")

                        # Verify Style Library save & reload for extracted drag gradient
                        created_lib = studio.api_save_library_style({
                            'name': 'Drag Extracted Grad',
                            'include_fx': True,
                            'gradient': g3,
                        })
                        lib_data = studio.load_style_library()
                        lib_item = next(s for s in lib_data['styles'] if s['id'] == created_lib['style']['id'])
                        self.assertEqual(lib_item['gradient']['stops'], g3['stops'])
                        self.assertEqual(lib_item['gradient']['angle'], 0)

                        # Verify MTP roundtrip of BOTH Auto (b1) and Drag-Picked (b3) gradients
                        saved_pages3, _ = studio.load(key)
                        mtp_out = Path(tmp) / 'grad_extracted.mtp'
                        write_mtp(mtp_out, saved_pages3, {}, threading.Event(), lambda _: None)
                        pages_mtp, _, _ = read_mtp(mtp_out, threading.Event(), lambda _: None, Path(tmp) / 'unpacked_e2e')
                        self.assertEqual(pages_mtp[0].bubbles[0].text_layer['gradient'], g1)
                        self.assertEqual(pages_mtp[0].bubbles[2].text_layer['gradient'], g3)

                        self.assertEqual(page_errors, [], f'Browser page errors: {page_errors}')
                        self.assertEqual(console_errors, [], f'Browser console errors: {console_errors}')
                        print(
                            f'Gradient Auto + Drag E2E verified: b1_auto={g1["angle"]}deg ({len(g1["stops"])} stops), '
                            f'b3_drag={g3["angle"]}deg ({len(g3["stops"])} stops), bcr_during_move={bcr_during_move}, 0 errors',
                            flush=True,
                        )
                        ctx.close()
                        browser.close()
                finally:
                    server.should_exit = True
                    thread.join(10)

    def test_extracted_gradient_photopea_psd_grfl_export(self):
        from psd_tools import PSDImage
        from photopea_export import export_psd_photopea

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            im = GradientOverlayUnitTests()._make_stroked_gradient_patch(
                w=400, h=220, axis='vertical',
                stops=[(240, 35, 35), (250, 215, 25), (30, 115, 245)],
            )
            img_path = root / 'orig.png'
            im.save(img_path)

            res_auto = extract_auto_gradient(im, [0, 0, im.width, im.height])
            res_line = sample_gradient_line(im, 200, 4, 200, 215)
            self.assertTrue(res_auto['found'])
            self.assertTrue(res_line['found'])

            b_auto = Bubble(box=[20, 20, 380, 100], text='AUTO', translation='ออโต้ไล่สี', score=0.99)
            b_auto.text_layer = layout_text(im, b_auto)
            b_auto.text_layer['gradient'] = res_auto['gradient']

            b_drag = Bubble(box=[20, 110, 380, 200], text='DRAG', translation='ลากดูดไล่สี', score=0.99)
            b_drag.text_layer = layout_text(im, b_drag)
            b_drag.text_layer['gradient'] = res_line['gradient']

            psd_out = root / 'extracted_grad.psd'
            export_psd_photopea(im, Page(str(img_path), [b_auto, b_drag]), psd_out)
            self.assertTrue(psd_out.is_file())
            doc = PSDImage.open(psd_out)
            for b_obj in (b_auto, b_drag):
                tl = next(l for l in doc.descendants() if l.kind == 'type' and b_obj.id in l.name)
                self.assertIn('GradientOverlay', {e.name for e in tl.effects if e.enabled})
                grfl = tl.tagged_blocks.get_data(b'lfx2')[b'GrFl']
                clrs = grfl[b'Grad'][b'Clrs']
                self.assertEqual(len(clrs), len(b_obj.text_layer['gradient']['stops']))
                self.assertAlmostEqual(float(grfl[b'Angl']), float(b_obj.text_layer['gradient']['angle']), delta=1.0)


if __name__ == '__main__':
    unittest.main()
