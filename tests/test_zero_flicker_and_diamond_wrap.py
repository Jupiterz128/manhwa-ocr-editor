"""Comprehensive unit, benchmark, and Chromium E2E tests for:
1) Zero-Flicker font_size / font_choice edits & Instant Dirty-Rect Commit on 720x12,000 Brush/Eraser/Clean
2) Motion Blur compact row + Modal
3) Thai Smart Diamond/Oval DP Line-Wrapping across PSD Import, Apply Font Preset, and MTP Import
"""
import io
import json
import os
import re
import socket
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import manhwa_ocr as core
import psd_import
import text_layout as tl
import web_api as studio
from manhwa_ocr import Bubble, Page, read_mtp, write_mtp
from windows_text import TextRenderer


@unittest.skipUnless(os.name == 'nt', 'Windows Thai shaping required')
class ThaiSmartDiamondWrapTests(unittest.TestCase):
    def test_four_real_sentences_diamond_and_semantic_rules(self):
        font = tl.find_font()[0]
        with TextRenderer(32, font) as r:
            # 1) "น่าจะต้องให้เข้ากะดึกนะ จะโอเคหรือเปล่า?" -> no dangling "จะ", middle widest in 3-line diamond
            s1 = 'น่าจะต้องให้เข้ากะดึกนะ จะโอเคหรือเปล่า?'
            lines1_3 = tl.smart_thai_wrap(s1, 210, r, shape='oval')
            self.assertEqual(len(lines1_3), 3, f'Expected 3-line diamond: {lines1_3}')
            w1_3 = [r.measure(ln)[0] for ln in lines1_3]
            self.assertGreater(w1_3[1], max(w1_3[0], w1_3[2]), f'Middle line must be widest: {lines1_3} {w1_3}')
            for ln in lines1_3[:-1]:
                self.assertFalse(ln.rstrip().endswith('จะ'), f'Dangling "จะ" at end of line: {lines1_3}')
            # Also at wider width -> clean 2-line split right before "จะ"
            lines1_2 = tl.smart_thai_wrap(s1, 250, r, shape='oval')
            self.assertEqual(len(lines1_2), 2, f'Expected 2 balanced lines: {lines1_2}')
            self.assertFalse(lines1_2[0].rstrip().endswith('จะ'), f'Dangling "จะ": {lines1_2}')
            self.assertTrue(lines1_2[1].startswith('จะ'), f'Clause should start with "จะ": {lines1_2}')

            # 2) "ตั้งแต่ 5 โมงเย็นถึง 5 ทุ่มน่ะ" -> never tear "5 โมงเย็น" or "5 ทุ่มน่ะ", 2 balanced lines
            s2 = 'ตั้งแต่ 5 โมงเย็นถึง 5 ทุ่มน่ะ'
            for w in (170, 210):
                lines2 = tl.smart_thai_wrap(s2, w, r, shape='oval')
                self.assertEqual(len(lines2), 2, f'Must prefer 2 balanced lines over 3 narrow at w={w}: {lines2}')
                joined2 = '\n'.join(lines2)
                self.assertIn('5 โมงเย็น', joined2)
                self.assertIn('5 ทุ่มน่ะ', joined2)
                self.assertFalse(lines2[0].rstrip().endswith('ถึง'), f'Dangling "ถึง": {lines2}')

            # 3) "จริงเหรอ? งั้นวันนี้เข้ามาสัมภาษณ์เลยได้ไหม?" -> 3-line diamond
            s3 = 'จริงเหรอ? งั้นวันนี้เข้ามาสัมภาษณ์เลยได้ไหม?'
            lines3 = tl.smart_thai_wrap(s3, 210, r, shape='oval')
            self.assertEqual(len(lines3), 3, f'Expected 3-line diamond: {lines3}')
            w3 = [r.measure(ln)[0] for ln in lines3]
            self.assertGreater(w3[1], max(w3[0], w3[2]), f'Middle line must be widest: {lines3} {w3}')
            self.assertEqual(lines3[0], 'จริงเหรอ?')

            # 4) "เดี๋ยวหนูบอกให้พี่เขารีบมาเดี๋ยวนี้เลยค่ะ!" -> diamond middle widest
            s4 = 'เดี๋ยวหนูบอกให้พี่เขารีบมาเดี๋ยวนี้เลยค่ะ!'
            lines4 = tl.smart_thai_wrap(s4, 175, r, shape='oval')
            self.assertEqual(len(lines4), 3, f'Expected 3-line diamond: {lines4}')
            w4 = [r.measure(ln)[0] for ln in lines4]
            self.assertGreater(w4[1], max(w4[0], w4[2]), f'Middle line must be widest: {lines4} {w4}')
            for ln in lines4[:-1]:
                self.assertFalse(ln.rstrip().endswith('ให้'), f'Dangling "ให้": {lines4}')

            # Semantic glue pairs must NEVER be torn across lines
            glue_sent = 'เรามีมอนสเตอร์ 2 ตัว ที่ต้องสู้ 3 วัน ใน 10 นาที แลก 100 บาท สำหรับ ระดับ B เท่านั้น'
            for w in (150, 190, 230):
                glines = tl.smart_thai_wrap(glue_sent, w, r, shape='oval')
                gtxt = '\n'.join(glines)
                for phrase in ('2 ตัว', '3 วัน', '10 นาที', '100 บาท', 'ระดับ B'):
                    self.assertIn(phrase, gtxt, f'Tore glued phrase {phrase!r} at w={w}: {glines}')

            # Box/Narration shape balances widths without forcing diamond taper
            box_sent = 'ในที่สุดพวกเขาก็เดินทางมาถึงเมืองหลวงหลังจากผ่านอุปสรรคมากมายมาตลอดทาง'
            blines = tl.manga_wrap(box_sent, 290, r, 3, shape='box')
            self.assertIsNotNone(blines)
            self.assertEqual(len(blines), 3)
            bw = [r.measure(ln)[0] for ln in blines]
            self.assertLess(max(bw) / max(1, min(bw)), 1.45, f'Box wrap not balanced: {blines} {bw}')

            # 4+ line oval chord profile: interior middle lines wider than outer caps
            long_sent = 'ฉันรอเธอมาตั้งนานแล้วนะ ทำไมเพิ่งมาถึงตอนนี้ล่ะ รู้ไหมว่าทุกคนเป็นห่วงมากแค่ไหนกันเนี่ย!'
            oval4 = tl.manga_wrap(long_sent, 260, r, 4, shape='oval')
            self.assertIsNotNone(oval4)
            self.assertEqual(len(oval4), 4)
            w4_lines = [r.measure(ln)[0] for ln in oval4]
            self.assertGreater(max(w4_lines[1], w4_lines[2]), max(w4_lines[0], w4_lines[3]), f'4-line oval failed: {oval4} {w4_lines}')

            # Speed benchmark: 30 bubbles < 30 ms
            samples = [s1, s2, s3, s4, glue_sent, box_sent]
            # Warm tokenizer once
            for s in samples:
                tl.smart_thai_wrap(s, 210, r, shape='oval')
            t0 = time.perf_counter()
            for i in range(30):
                tl.smart_thai_wrap(samples[i % len(samples)], 210, r, shape='oval')
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            print(f'[BENCHMARK Thai Diamond DP] 30 bubbles wrapped in {elapsed_ms:.2f} ms ({elapsed_ms/30:.3f} ms/bubble)', flush=True)
            self.assertLess(elapsed_ms, 30.0, f'30 bubbles took {elapsed_ms:.2f}ms (must be < 30ms)')

    def test_entry_points_external_psd_apply_preset_mtp_and_manual_enter_protection(self):
        tests_dir = str(Path(__file__).resolve().parent)
        if tests_dir not in sys.path:
            sys.path.insert(0, tests_dir)
        from test_psd_roundtrip import TEMPLATE_PSD, _make_type_layer
        from psd_tools import PSDImage
        from psd_tools.api.layers import PixelLayer

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tpl_psd = PSDImage.open(str(TEMPLATE_PSD))
            template_tl = next(lyr for lyr in tpl_psd.descendants() if lyr.kind == 'type')
            # 1) External .psd with badly wrapped Thai text (dangling 'จะ' & split '5\nโมงเย็น')
            bg = Image.new('RGB', (720, 960), (230, 235, 240))
            d = ImageDraw.Draw(bg)
            d.ellipse((60, 60, 360, 280), fill='white', outline='black', width=3)
            d.ellipse((380, 60, 660, 260), fill='white', outline='black', width=3)
            d.ellipse((60, 340, 360, 560), fill='white', outline='black', width=3)

            psd_path = root / 'external_work.psd'
            psd = PSDImage.new('RGB', bg.size)
            bg_lyr = PixelLayer.frompil(bg, psd, name='inpaint', top=0, left=0)
            bg_lyr.visible = True
            psd.append(bg_lyr)
            t1 = _make_type_layer(
                psd, template_tl, name='Layer 1', text='น่าจะต้องให้เข้ากะดึกนะ จะ\nโอเคหรือเปล่า?',
                font_ps='THSarabunNew-Bold', font_size=28.0, color=(0, 0, 0),
                justification=2, bbox=(90, 110, 310, 220),
            )
            t2 = _make_type_layer(
                psd, template_tl, name='Layer 2', text='ตั้งแต่ 5\nโมงเย็นถึง 5\nทุ่มน่ะ',
                font_ps='THSarabunNew-Bold', font_size=28.0, color=(0, 0, 0),
                justification=2, bbox=(410, 100, 610, 210),
            )
            t3 = _make_type_layer(
                psd, template_tl, name='Layer 3', text='จริงเหรอ? งั้นวันนี้เข้ามาสัมภาษณ์เลยได้ไหม?',
                font_ps='THSarabunNew-Bold', font_size=28.0, color=(0, 0, 0),
                justification=2, bbox=(90, 390, 310, 500),
            )
            for lyr in (t1, t2, t3):
                psd.append(lyr)
            psd.save(str(psd_path))

            imp_page = psd_import.import_psd_file(psd_path, root / 'extracted')
            by_sub = {b.text_layer['psd_layer_name']: b for b in imp_page.bubbles}
            # 1) On initial external .psd import: original line breaks MUST be preserved 100% untouched!
            self.assertEqual(
                by_sub['Layer 1'].text_layer['text'],
                'น่าจะต้องให้เข้ากะดึกนะ จะ\nโอเคหรือเปล่า?',
                'PSD import must preserve original line breaks verbatim',
            )
            self.assertEqual(
                by_sub['Layer 2'].text_layer['text'],
                'ตั้งแต่ 5\nโมงเย็นถึง 5\nทุ่มน่ะ',
                'PSD import must preserve original line breaks verbatim',
            )
            self.assertEqual(
                by_sub['Layer 3'].text_layer['text'],
                'จริงเหรอ? งั้นวันนี้เข้ามาสัมภาษณ์เลยได้ไหม?',
                'PSD import must not auto-wrap single-line text on import',
            )

            # 2) Clicking [จัดฟอนต์ตามโปรไฟล์] (apply_font_preset) on that .psd runs Thai Smart Diamond/Oval wrapping!
            with patch.object(studio, 'ROOT', root / 'studio_store'), patch.object(tl, 'presets_config_path', return_value=root / 'font_presets.json'):
                res = studio.open_psd_project({'path': str(psd_path)})
                key = res['key']
                # Verify open_psd_project also keeps original PSD breaks before apply_font_preset
                opened_pages, _ = studio.load(key)
                opened_by_name = {b.text_layer['psd_layer_name']: b for b in opened_pages[0].bubbles}
                self.assertEqual(opened_by_name['Layer 1'].text_layer['text'], 'น่าจะต้องให้เข้ากะดึกนะ จะ\nโอเคหรือเปล่า?')
                self.assertEqual(opened_by_name['Layer 2'].text_layer['text'], 'ตั้งแต่ 5\nโมงเย็นถึง 5\nทุ่มน่ะ')
                self.assertEqual(opened_by_name['Layer 3'].text_layer['text'], 'จริงเหรอ? งั้นวันนี้เข้ามาสัมภาษณ์เลยได้ไหม?')

                apply_res = studio.apply_font_preset(key, {'preset': '1. มังฮวาเกาหลี', 'all_pages': True})
                self.assertEqual(apply_res['laid_out'], 3)
                loaded, _ = studio.load(key)
                for b in loaded[0].bubbles:
                    t = b.text_layer['text']
                    lines = t.splitlines()
                    if '5 โมงเย็น' in b.translation.replace('\n', ' '):
                        self.assertIn('5 โมงเย็น', t, f'Preset apply tore 5 โมงเย็น: {t!r}')
                        self.assertIn('5 ทุ่มน่ะ', t, f'Preset apply tore 5 ทุ่มน่ะ: {t!r}')
                        self.assertLessEqual(len(lines), 2, f'Expected <=2 balanced lines for time phrase: {lines}')
                    elif 'เข้ากะดึก' in b.translation:
                        self.assertGreaterEqual(len(lines), 2, f'Expected wrapped lines for Layer 1: {lines}')
                        for ln in lines[:-1]:
                            self.assertFalse(ln.rstrip().endswith('จะ'), f'Preset apply left dangling จะ: {t!r}')
                    elif 'สัมภาษณ์' in b.translation:
                        self.assertGreaterEqual(len(lines), 2, f'Preset apply must wrap long Layer 3 into diamond lines: {lines}')
                        if len(lines) == 3:
                            with TextRenderer(int(round(b.text_layer['font_size'])), tl.find_font()[0]) as rr:
                                ws = [rr.measure(ln)[0] for ln in lines]
                            self.assertGreater(ws[1], max(ws[0], ws[2]), f'Layer 3 3-line diamond middle not widest: {lines} {ws}')

                # User manually presses Enter in #thai / Mode T -> manual_newlines=True MUST be respected!
                target_b = loaded[0].bubbles[0]
                manual_txt = 'บรรทัดแรกของฉัน\nบรรทัดสองที่กดเอนเทอร์เอง'
                studio.action(key, 0, 'edit', {'id': target_b.id, 'translation': manual_txt, 'wrapped': manual_txt, 'manual_newlines': True})
                studio.apply_font_preset(key, {'preset': '1. มังฮวาเกาหลี', 'all_pages': True})
                loaded2, _ = studio.load(key)
                b_after = next(x for x in loaded2[0].bubbles if x.id == target_b.id)
                self.assertEqual(b_after.text_layer['text'].splitlines(), manual_txt.splitlines())
                self.assertTrue(b_after.text_layer.get('manual_newlines'))

            # 3) .mtp Import (read_mtp -> fast_direct_layer) applies Thai Smart Diamond/Oval wrapping
            img_mtp = root / 'p01.png'
            bg.save(img_mtp)
            b_mtp = Bubble(
                box=[60, 60, 225, 260],
                text='SRC',
                translation='ตั้งแต่ 5 โมงเย็นถึง 5 ทุ่มน่ะ',
                score=0.99,
            )
            mtp_file = root / 'chapter.mtp'
            # Build minimal external-style .mtp without studioTextLayer
            write_mtp(mtp_file, [Page(str(img_mtp), [b_mtp])], {}, threading.Event(), lambda _: None)
            m_pages, _, _ = read_mtp(mtp_file, threading.Event(), lambda _: None)
            mtp_txt = m_pages[0].bubbles[0].text_layer['text']
            self.assertIn('5 โมงเย็น', mtp_txt)
            self.assertIn('5 ทุ่มน่ะ', mtp_txt)
            self.assertEqual(len(mtp_txt.splitlines()), 2, f'MTP wrap should produce 2 balanced lines: {mtp_txt!r}')


class DirtyRectAndAnchorBackendTests(unittest.TestCase):
    def test_dirty_rect_speedup_on_720x12000_and_text_anchor_preservation(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            rng = np.random.default_rng(42)
            arr = rng.integers(210, 250, (12000, 720, 3), dtype=np.uint8)
            arr[::40, :] = 60
            orig_im = Image.fromarray(arr, mode='RGB')
            clean_arr = arr.copy()
            clean_arr[2000:2400, 100:600] = (245, 242, 235)
            clean_im = Image.fromarray(clean_arr, mode='RGB')
            orig_p = tdir / 'tall_orig.png'
            clean_p = tdir / 'tall_clean.png'
            orig_im.save(orig_p)
            clean_im.save(clean_p)

            # Baseline: full-page 720x12000 PNG encode (old path on every brush/eraser stroke!)
            t_png0 = time.perf_counter()
            buf = io.BytesIO()
            clean_im.save(buf, 'PNG', compress_level=1)
            full_png_ms = (time.perf_counter() - t_png0) * 1000.0

            b = Bubble(box=[120, 2040, 560, 2320], text='HELLO', translation='ทดสอบล็อกตำแหน่งข้อความ', score=0.99)
            b.text_layer = {
                'text': 'ทดสอบล็อกตำแหน่งข้อความ',
                'translation': 'ทดสอบล็อกตำแหน่งข้อความ',
                'box': [140.0, 2060.0, 520.0, 2260.0],          # center (330, 2160)
                'editor_box': [120.0, 2040.0, 560.0, 2320.0],   # center (340, 2180) -> offset (-10, -20)
                'bubble_box': [120, 2040, 560, 2320],
                'font': tl.FONT_POSTSCRIPT,
                'font_size': 30,
                'color': [0, 0, 0],
                'auto_leading': True,
                'alignment': 'center',
                **tl.CHARACTER_STYLE,
            }

            with patch.object(studio, 'ROOT', tdir / 'store'), patch.object(tl, 'presets_config_path', return_value=tdir / 'font_presets.json'):
                studio.save('tall_perf', 'tall.png', [Page(str(orig_p), [b], clean_path=str(clean_p), processed=True)], {})
                # Pre-warm base image cache as happens when page is open in Studio
                studio._load_cached_pil_image_ro(str(orig_p))
                studio._load_cached_pil_image_ro(str(clean_p))

                # Brush stroke dirty-rect commit timing
                t_b0 = time.perf_counter()
                bres = studio.brush_stroke_page('tall_perf', 0, {
                    'points': [[180, 2150], [260, 2150], [340, 2180]],
                    'size': 24,
                    'color': '#12AB34',
                })
                brush_ms = (time.perf_counter() - t_b0) * 1000.0
                self.assertTrue(bres['applied'])
                self.assertIsNotNone(bres.get('dirty_patch'))
                self.assertEqual(len(bres['dirty_patch']['box']), 4)
                self.assertTrue(bres['dirty_patch']['png'])

                # Eraser stroke dirty-rect commit timing
                t_e0 = time.perf_counter()
                eres = studio.eraser_stroke_page('tall_perf', 0, {
                    'points': [[180, 2150], [260, 2150]],
                    'size': 24,
                })
                eraser_ms = (time.perf_counter() - t_e0) * 1000.0
                self.assertTrue(eres['applied'])
                self.assertIsNotNone(eres.get('dirty_patch'))

                # Fast preview JPEG on 720x12000
                t_j0 = time.perf_counter()
                resp_prev = studio.image('tall_perf', 0, view='clean', preview=1)
                preview_ms = (time.perf_counter() - t_j0) * 1000.0
                self.assertEqual(resp_prev.media_type, 'image/jpeg')

                print(
                    f'[BENCHMARK 720x12000] Full PNG encode (BEFORE): {full_png_ms:.1f}ms | '
                    f'Brush dirty-rect (AFTER): {brush_ms:.1f}ms | Eraser dirty-rect (AFTER): {eraser_ms:.1f}ms | '
                    f'Fast preview JPEG: {preview_ms:.1f}ms',
                    flush=True,
                )
                self.assertLess(brush_ms, full_png_ms * 0.5, 'Dirty-rect brush must be dramatically faster than full 720x12000 PNG encode')
                self.assertLess(eraser_ms, full_png_ms * 0.5, 'Dirty-rect eraser must be dramatically faster than full 720x12000 PNG encode')

                # Verify text_update preserves visual box center offset on font_choice & font_size edits (zero warp!)
                studio.action('tall_perf', 0, 'edit', {'id': b.id, 'font_choice': 'Itim'})
                loaded_f, _ = studio.load('tall_perf')
                tl_f = loaded_f[0].bubbles[0].text_layer
                cx_f = (tl_f['box'][0] + tl_f['box'][2]) / 2.0
                cy_f = (tl_f['box'][1] + tl_f['box'][3]) / 2.0
                self.assertAlmostEqual(cx_f, 330.0, delta=0.5, msg='font_choice edit must NOT jump text visual center')
                self.assertAlmostEqual(cy_f, 2160.0, delta=0.5, msg='font_choice edit must NOT jump text visual center')

                studio.action('tall_perf', 0, 'edit', {'id': b.id, 'font_size': 42, 'box': [100.0, 2020.0, 580.0, 2340.0]})
                loaded_s, _ = studio.load('tall_perf')
                tl_s = loaded_s[0].bubbles[0].text_layer
                cx_s = (tl_s['box'][0] + tl_s['box'][2]) / 2.0
                cy_s = (tl_s['box'][1] + tl_s['box'][3]) / 2.0
                self.assertAlmostEqual(cx_s, 330.0, delta=0.5, msg='font_size edit must NOT jump text visual center')
                self.assertAlmostEqual(cy_s, 2160.0, delta=0.5, msg='font_size edit must NOT jump text visual center')


@unittest.skipUnless(os.getenv('TEST_STUDIO_BROWSER') == '1', 'requires Chromium Playwright')
class ZeroFlickerAndInstantCommitBrowserTests(unittest.TestCase):
    def test_zero_flicker_font_size_and_instant_720x12000_brush_eraser_clean(self):
        import uvicorn
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            rng = np.random.default_rng(7)
            arr = rng.integers(220, 245, (12000, 720, 3), dtype=np.uint8)
            arr[100:600, 100:620] = (40, 160, 90)   # green Original area for Eraser restore test
            orig_im = Image.fromarray(arr, mode='RGB')
            clean_arr = arr.copy()
            clean_arr[100:600, 100:620] = (240, 240, 240)  # white cleaned area
            clean_im = Image.fromarray(clean_arr, mode='RGB')

            orig_p = tdir / 'big_orig.png'
            clean_p = tdir / 'big_clean.png'
            orig_im.save(orig_p)
            clean_im.save(clean_p)

            b1 = Bubble(box=[120, 140, 560, 320], text='T1', translation='ทดสอบเปลี่ยนฟอนต์ไม่วาป', score=0.99)
            b1.text_layer = {
                'text': 'ทดสอบเปลี่ยนฟอนต์ไม่วาป',
                'translation': 'ทดสอบเปลี่ยนฟอนต์ไม่วาป',
                'box': [150.0, 160.0, 510.0, 280.0],        # center (330, 220)
                'editor_box': [120.0, 140.0, 560.0, 320.0], # center (340, 230) -> intentional offset (-10, -10)
                'bubble_box': [120, 140, 560, 320],
                'font': tl.FONT_POSTSCRIPT,
                'font_size': 32,
                'color': [0, 0, 0],
                'auto_leading': True,
                'alignment': 'center',
                **tl.CHARACTER_STYLE,
            }

            with patch.object(studio, 'ROOT', tdir / 'studio_root'), patch.object(tl, 'presets_config_path', return_value=tdir / 'font_presets.json'):
                key = 'zf_tall_e2e'
                studio.save(key, 'ZF Tall E2E', [Page(str(orig_p), [b1], clean_path=str(clean_p), processed=True)], {})

                sock = socket.socket()
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
                sock.close()
                server = uvicorn.Server(uvicorn.Config(studio.app, host='127.0.0.1', port=port, log_level='error'))
                th = threading.Thread(target=server.run, daemon=True)
                th.start()
                deadline = time.time() + 10
                while not server.started and time.time() < deadline:
                    time.sleep(0.05)

                console_errors = []
                page_errors = []
                image_requests = []
                try:
                    with sync_playwright() as p:
                        browser = p.chromium.launch(headless=True)
                        ctx = browser.new_context(viewport={'width': 1366, 'height': 768})
                        tab = ctx.new_page()
                        tab.on('console', lambda m: console_errors.append(m.text) if m.type == 'error' else None)
                        tab.on('pageerror', lambda e: page_errors.append(str(e)))
                        tab.on('request', lambda req: image_requests.append(req.url) if '/image/' in req.url else None)

                        tab.goto(f'http://127.0.0.1:{port}/', wait_until='domcontentloaded')
                        tab.evaluate(f"() => project({key!r}, 'ZF Tall E2E')")
                        tab.wait_for_function(
                            "() => !!page() && document.getElementById('art')?.complete && document.getElementById('art')?.naturalHeight === 12000",
                            timeout=20000,
                        )
                        tab.evaluate("""() => {
                            view = 'thai';
                            move = true;
                            zoom = 1.0;
                            selectBubble(page().bubbles[0].id, false);
                            draw();
                            bars();
                            const vp = document.getElementById('viewport');
                            const st = document.getElementById('stage');
                            vp.scrollTop = st.offsetTop;
                        }""")
                        tab.wait_for_timeout(150)

                        # ----------------------------------------------------------
                        # 1) Zero-Flicker on font_size & font_choice: 0 draw() calls, same DOM node, no blank frame, no center jump
                        # ----------------------------------------------------------
                        zf_res = tab.evaluate("""async () => {
                            const origDraw = window.draw;
                            let drawCalls = 0;
                            window.draw = function(...a) { drawCalls++; return origDraw.apply(this, a); };
                            const nodeBefore = document.querySelector('#overlay .bubble');
                            const fillBefore = nodeBefore.querySelector('.txt-fill');
                            const rBefore = fillBefore.getBoundingClientRect();
                            const cxBefore = rBefore.left + rBefore.width / 2;
                            const cyBefore = rBefore.top + rBefore.height / 2;

                            let blankFrames = 0;
                            let running = true;
                            const monitor = () => {
                                const f = document.querySelector('#overlay .bubble .txt-fill');
                                if (!f || !f.textContent.trim() || getComputedStyle(f).visibility === 'hidden') blankFrames++;
                                if (running) requestAnimationFrame(monitor);
                            };
                            requestAnimationFrame(monitor);

                            // Change font_size 32 -> 46 and compare live position BEFORE /edit vs AFTER /edit response!
                            const szEl = document.getElementById('sizeValue');
                            szEl.focus();
                            szEl.value = '46';
                            szEl.dispatchEvent(new Event('input', {bubbles: true}));
                            await new Promise(r => requestAnimationFrame(r));
                            const rLiveSize = fillBefore.getBoundingClientRect();
                            const cxLiveSize = rLiveSize.left + rLiveSize.width / 2;
                            const cyLiveSize = rLiveSize.top + rLiveSize.height / 2;

                            szEl.dispatchEvent(new Event('change', {bubbles: true}));
                            await flush();
                            await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));

                            const rAfterSize = fillBefore.getBoundingClientRect();
                            const cxAfterSize = rAfterSize.left + rAfterSize.width / 2;
                            const cyAfterSize = rAfterSize.top + rAfterSize.height / 2;

                            // Change font_choice to 'Itim' (freshly loaded font!) and flush /edit
                            const fEl = document.getElementById('font');
                            fEl.value = 'Itim';
                            fEl.dispatchEvent(new Event('change', {bubbles: true}));
                            await ensureFontLoaded('Itim');
                            await flush();
                            await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
                            const rAfterFont = fillBefore.getBoundingClientRect();
                            const cxAfterFont = rAfterFont.left + rAfterFont.width / 2;
                            const cyAfterFont = rAfterFont.top + rAfterFont.height / 2;

                            running = false;
                            const nodeAfter = document.querySelector('#overlay .bubble');
                            window.draw = origDraw;
                            return {
                                drawCalls,
                                sameDomNode: nodeBefore === nodeAfter,
                                blankFrames,
                                dxJumpOnEditResp: Math.abs(cxAfterSize - cxLiveSize),
                                dyJumpOnEditResp: Math.abs(cyAfterSize - cyLiveSize),
                                dxAfterSizeVsOrig: Math.abs(cxAfterSize - cxBefore),
                                dyAfterSizeVsOrig: Math.abs(cyAfterSize - cyBefore),
                                dxFontCenterDrift: Math.abs(cxAfterFont - cxAfterSize),
                            };
                        }""")
                        self.assertEqual(zf_res['drawCalls'], 0, f'font_size/font_choice must NOT trigger full draw(): {zf_res}')
                        self.assertTrue(zf_res['sameDomNode'], 'Bubble DOM node must be updated in place (never recreated)')
                        self.assertEqual(zf_res['blankFrames'], 0, f'Blank frame detected during font/size edit: {zf_res}')
                        self.assertLess(zf_res['dxJumpOnEditResp'], 1.0, f'X position jumped when /edit responded: {zf_res}')
                        self.assertLess(zf_res['dyJumpOnEditResp'], 1.0, f'Y position jumped when /edit responded: {zf_res}')
                        self.assertLess(zf_res['dxAfterSizeVsOrig'], 2.0, f'Horizontal drift on font_size edit: {zf_res}')
                        self.assertLess(zf_res['dxFontCenterDrift'], 3.0, f'Horizontal jump on font_choice edit: {zf_res}')

                        # ----------------------------------------------------------
                        # 2) Brush (B) & Eraser (E) on 720x12,000 px: instant dirty-rect commit, 0 full /image reload, #paint NEVER cleared early
                        # ----------------------------------------------------------
                        tab.evaluate("() => document.activeElement?.blur?.()")
                        tab.keyboard.press('b')
                        tab.locator('#brushBar.visible').wait_for(state='visible', timeout=5000)
                        tab.evaluate("() => setBrushColor('#12AB34', false)")

                        img_reqs_before_brush = len(image_requests)
                        stage_bb = tab.locator('#stage').bounding_box()
                        bx0, by0 = stage_bb['x'] + 220, stage_bb['y'] + 420
                        bx1, by1 = stage_bb['x'] + 340, stage_bb['y'] + 420

                        # Install frame-level guard checking #paint never clears while #artPatches lacks pixels
                        tab.evaluate("""() => {
                            window.__earlyPaintClear = false;
                            const cPaint = document.getElementById('paint');
                            const cPatch = document.getElementById('artPatches');
                            const pCtx = cPaint.getContext('2d');
                            const origClear = pCtx.clearRect.bind(pCtx);
                            pCtx.clearRect = function(...args) {
                                if (window.__watchBrushCommit && (!cPatch || cPatch.hidden || cPatch.width <= 1)) {
                                    window.__earlyPaintClear = true;
                                }
                                return origClear(...args);
                            };
                        }""")
                        tab.mouse.move(bx0, by0)
                        tab.mouse.down()
                        tab.mouse.move(bx1, by1, steps=8)
                        tab.evaluate("() => { window.__watchBrushCommit = true; }")
                        t_b_up = time.perf_counter()
                        tab.mouse.up()
                        tab.evaluate("() => brushWriteChain")
                        brush_e2e_ms = (time.perf_counter() - t_b_up) * 1000.0
                        tab.evaluate("() => { window.__watchBrushCommit = false; }")

                        brush_state = tab.evaluate("""() => {
                            const cPatch = document.getElementById('artPatches');
                            const ctx = cPatch.getContext('2d');
                            const d = ctx.getImageData(280, 420, 1, 1).data;
                            return {
                                earlyClear: window.__earlyPaintClear,
                                patchHidden: cPatch.hidden,
                                rgb: [d[0], d[1], d[2], d[3]],
                            };
                        }""")
                        full_img_reqs_during_brush = len(image_requests) - img_reqs_before_brush
                        self.assertFalse(brush_state['earlyClear'], '#paint must NEVER be cleared before #artPatches has pixels!')
                        self.assertFalse(brush_state['patchHidden'], '#artPatches must be visible after dirty-rect commit')
                        self.assertEqual(full_img_reqs_during_brush, 0, f'Brush commit must NOT re-download full 720x12000 /image! Got {full_img_reqs_during_brush}')
                        self.assertGreater(brush_state['rgb'][3], 200)
                        self.assertAlmostEqual(brush_state['rgb'][0], 18, delta=8)
                        self.assertAlmostEqual(brush_state['rgb'][1], 171, delta=8)
                        self.assertAlmostEqual(brush_state['rgb'][2], 52, delta=8)

                        # Eraser (E) on 720x12,000 px
                        tab.keyboard.press('e')
                        tab.locator('#eraserBadge.visible').wait_for(state='visible', timeout=5000)
                        img_reqs_before_eraser = len(image_requests)
                        tab.mouse.move(bx0, by0)
                        tab.mouse.down()
                        tab.mouse.move(bx1, by1, steps=8)
                        tab.evaluate("() => { window.__watchBrushCommit = true; window.__earlyPaintClear = false; }")
                        t_e_up = time.perf_counter()
                        tab.mouse.up()
                        tab.evaluate("() => brushWriteChain")
                        eraser_e2e_ms = (time.perf_counter() - t_e_up) * 1000.0
                        tab.evaluate("() => { window.__watchBrushCommit = false; }")

                        eraser_state = tab.evaluate("""() => {
                            const cPatch = document.getElementById('artPatches');
                            const ctx = cPatch.getContext('2d');
                            const d = ctx.getImageData(280, 420, 1, 1).data;
                            return { earlyClear: window.__earlyPaintClear, rgb: [d[0], d[1], d[2], d[3]] };
                        }""")
                        full_img_reqs_during_eraser = len(image_requests) - img_reqs_before_eraser
                        self.assertFalse(eraser_state['earlyClear'], '#paint must NEVER clear before eraser dirty patch renders')
                        self.assertEqual(full_img_reqs_during_eraser, 0, 'Eraser commit must NOT re-download full 720x12000 /image')
                        self.assertAlmostEqual(eraser_state['rgb'][0], 40, delta=10)
                        self.assertAlmostEqual(eraser_state['rgb'][1], 160, delta=10)
                        self.assertAlmostEqual(eraser_state['rgb'][2], 90, delta=10)

                        # Freehand Clean (J) on 720x12,000 px using solid method (fast deterministic clean)
                        tab.keyboard.press('Escape')
                        tab.wait_for_timeout(60)
                        tab.keyboard.press('j')
                        tab.locator('#cleanPanel.visible').wait_for(state='visible', timeout=5000)
                        tab.evaluate("() => { document.getElementById('maskMethod').value = 'solid'; document.getElementById('solidColor').value = '#ffffff'; }")
                        tab.mouse.move(bx0, by0)
                        tab.mouse.down()
                        tab.mouse.move(bx1, by1, steps=6)
                        tab.mouse.up()
                        tab.evaluate("() => flushPendingMaskStrokes()")
                        t_c0 = time.perf_counter()
                        tab.locator('[data-cmd=maskApply]').click()
                        tab.locator('#cleanPanel').wait_for(state='hidden', timeout=10000)
                        clean_e2e_ms = (time.perf_counter() - t_c0) * 1000.0

                        print(
                            f'[E2E 720x12000] Brush commit: {brush_e2e_ms:.1f}ms | '
                            f'Eraser commit: {eraser_e2e_ms:.1f}ms | '
                            f'Clean(J) commit: {clean_e2e_ms:.1f}ms',
                            flush=True,
                        )
                        self.assertLess(brush_e2e_ms, 250.0, f'Brush E2E commit too slow: {brush_e2e_ms:.1f}ms')
                        self.assertLess(eraser_e2e_ms, 250.0, f'Eraser E2E commit too slow: {eraser_e2e_ms:.1f}ms')

                        browser.close()
                finally:
                    server.should_exit = True
                    th.join(timeout=5)

                self.assertEqual(console_errors, [], f'Console errors: {console_errors}')
                self.assertEqual(page_errors, [], f'Page errors: {page_errors}')


if __name__ == '__main__':
    unittest.main()
