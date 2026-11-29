import json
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

import bubble_cleaner as bc
import frame_geometry as fg
import manhwa_ocr as core
import photopea_export as pe
import photoshop_export as ps
import text_layout as tl
import text_style_sampler as tss
import web_api as studio
import windows_text as wt
from manhwa_ocr import Bubble, Page


def _pick_non_builtin_windows_font():
    """Find a real installed Windows font not in built-in FONT_CHOICES (preferring Thai)."""
    builtin_cf = {n.strip().casefold() for n in tl.FONT_CHOICES}
    scanned = wt.scan_windows_fonts()
    for item in scanned:
        if item['name'].casefold() not in builtin_cf and item.get('has_thai'):
            return item
    for item in scanned:
        if item['name'].casefold() not in builtin_cf:
            return item
    return None


class UX4FeaturesUnitTests(unittest.TestCase):
    def test_windows_font_scan_add_persist_resolve_export_and_remove(self):
        scanned = wt.scan_windows_fonts()
        self.assertGreater(len(scanned), 0, 'Expected at least one installed Windows font')
        sample = _pick_non_builtin_windows_font()
        self.assertIsNotNone(sample, 'Expected at least one non-builtin Windows font')
        for key in ('name', 'family', 'postscript', 'path', 'font_index', 'has_thai', 'ext'):
            self.assertIn(key, sample)

        # Path traversal outside Windows font folders must be rejected
        self.assertFalse(wt.is_allowed_windows_font_path(Path(__file__).resolve()))
        self.assertTrue(wt.is_allowed_windows_font_path(sample['path']))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_fonts = root / 'custom_fonts.json'
            cfg_presets = root / 'font_presets.json'
            cache_dir = root / 'extracted_fonts'
            with patch.object(tl, 'custom_fonts_config_path', return_value=cfg_fonts), \
                 patch.object(tl, 'presets_config_path', return_value=cfg_presets), \
                 patch.object(wt, 'extracted_fonts_cache_dir', return_value=cache_dir), \
                 patch.object(studio, 'ROOT', root / 'store'):
                # Initially not in all_font_choices
                self.assertNotIn(sample['name'], tl.all_font_choices())

                # Add via web_api endpoint
                add_res = studio.add_windows_font({
                    'path': sample['path'],
                    'font_index': sample['font_index'],
                    'name': sample['name'],
                })
                self.assertTrue(add_res['ok'])
                self.assertIn(sample['name'], add_res['fonts'])
                self.assertTrue(cfg_fonts.is_file())

                # Persistence check (reload from disk + clear caches)
                tl.resolve_font.cache_clear()
                self.assertIn(sample['name'], tl.all_font_choices())
                self.assertEqual(tl.normalize_font_choice(sample['name']), sample['name'])
                self.assertEqual(tl.normalize_font_choice(sample['postscript']), sample['name'])

                # Resolve gives exact PostScript name and playable .ttf/.otf file
                info = tl.resolve_font(sample['name'])
                self.assertEqual(info.choice, sample['name'])
                self.assertEqual(info.postscript, sample['postscript'])
                self.assertTrue(Path(info.path).is_file())
                self.assertIn(Path(info.path).suffix.lower(), ('.ttf', '.otf'))

                # /api/windows-fonts reflects added=True
                listed = studio.list_windows_fonts()
                matched = [f for f in listed['fonts'] if f['name'] == sample['name']]
                self.assertTrue(matched and matched[0]['added'] and matched[0]['custom'])

                # /api/font/{font} serves the newly added Windows font for @font-face
                resp = studio.font_file(sample['name'])
                self.assertEqual(Path(resp.path).resolve(), Path(info.path).resolve())

                # /api/windows-fonts/file serves preview font file
                prev_resp = studio.windows_font_file(sample['path'], sample['font_index'])
                self.assertTrue(Path(prev_resp.path).is_file())

                # validate_layer + Photoshop prepare_job + Photopea ensure_font accept custom font 1:1
                im = Image.new('RGB', (400, 300), 'white')
                src = root / 'p1.png'
                im.save(src)
                b = Bubble(
                    box=[40, 40, 340, 220],
                    text='HELLO',
                    translation='สวัสดี',
                    font_choice=sample['name'],
                    score=0.98,
                )
                page = Page(str(src), [b])
                studio.save('wfjob', 'wf', [page], {})
                studio.action('wfjob', 0, 'edit', {
                    'id': b.id,
                    'translation': 'ทดสอบ 123',
                    'font_choice': sample['name'],
                })
                pages_after, _ = studio.load('wfjob')
                b_after = pages_after[0].bubbles[0]
                self.assertEqual(b_after.font_choice, sample['name'])
                self.assertEqual(b_after.text_layer['font'], sample['postscript'])
                tl.validate_layer(b_after.text_layer)

                job = ps.prepare_job(root / 'psd_stage', im, pages_after[0], include_text=True)
                self.assertEqual(len(job['texts']), 1)
                self.assertEqual(job['texts'][0]['font'], sample['postscript'])
                self.assertEqual(job['texts'][0]['font_choice'], sample['name'])

                # PhotopeaSession.ensure_font sends the font file & returns exact PostScript name
                sess = pe.PhotopeaSession()
                sent = []
                sess._page = type('DummyPage', (), {'wait_for_timeout': lambda self, ms: None})()
                with patch.object(sess, '_send_asset', side_effect=lambda k, p, ct: sent.append((k, p, ct))):
                    ps_name, warn = sess.ensure_font(sample['name'])
                self.assertIsNone(warn)
                self.assertEqual(ps_name, sample['postscript'])
                self.assertEqual(len(sent), 1)
                self.assertEqual(Path(sent[0][1]).resolve(), Path(info.path).resolve())

                # Built-in font cannot be deleted
                with self.assertRaises(ValueError):
                    studio.remove_windows_font({'name': tl.FONT_NAME})

                # Remove custom font -> gone immediately and persisted
                rem_res = studio.remove_windows_font({'name': sample['name']})
                self.assertTrue(rem_res['ok'])
                self.assertNotIn(sample['name'], rem_res['fonts'])
                self.assertNotIn(sample['name'], tl.all_font_choices())

    def test_ttc_collection_extraction_if_present(self):
        scanned = wt.scan_windows_fonts()
        ttc_items = [it for it in scanned if it['ext'] == '.ttc']
        if not ttc_items:
            self.skipTest('No .ttc font installed in Windows Fonts on this machine')
        item = ttc_items[0]
        with tempfile.TemporaryDirectory() as tmp:
            extracted = wt.extract_font_face_ttf(item['path'], item['font_index'], cache_dir=Path(tmp))
            self.assertTrue(extracted.is_file())
            self.assertEqual(extracted.suffix.lower(), '.ttf')
            self.assertGreater(extracted.stat().st_size, 1024)

    def test_out_of_bounds_boxes_never_crash_backend_and_auto_layout_stays_inside(self):
        im = Image.new('RGB', (400, 300), 'white')
        dr = ImageDraw.Draw(im)
        dr.ellipse((10, 40, 150, 180), fill='white', outline='#111111', width=4)
        dr.rectangle((35, 95, 115, 125), fill='black')

        edge_boxes = [
            [-60, 40, 120, 180],     # protrudes past left edge (x < 0)
            [300, -40, 460, 140],    # protrudes past top + right edges
            [280, 220, 450, 360],    # protrudes past bottom + right edges
            [-140, -100, -20, -20],  # 100% outside top-left
            [450, 350, 560, 430],    # 100% outside bottom-right
        ]
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(studio, 'ROOT', Path(tmp) / 'store'), \
             patch.object(tl, 'presets_config_path', return_value=Path(tmp) / 'font_presets.json'), \
             patch.object(tl, 'custom_fonts_config_path', return_value=Path(tmp) / 'custom_fonts.json'):
            src = Path(tmp) / 'page.png'
            im.save(src)

            for idx, box in enumerate(edge_boxes):
                with self.subTest(idx=idx, box=box):
                    b = Bubble(
                        box=list(box),
                        text='HELLO',
                        translation='ทดสอบขอบภาพ',
                        score=0.95,
                        lines=[{'box': [box[0] + 10, box[1] + 10, box[2] - 10, box[3] - 10], 'text': 'HELLO'}],
                    )
                    # 1. Auto Text Placement MUST stay strictly within [0, imgW] x [0, imgH]
                    auto_layer = tl.layout_text(im, b)
                    tl.validate_layer(auto_layer)
                    ab = auto_layer['box']
                    self.assertGreaterEqual(ab[0], 0, f'Auto-layout pushed x0 < 0: {ab}')
                    self.assertGreaterEqual(ab[1], 0, f'Auto-layout pushed y0 < 0: {ab}')
                    self.assertLessEqual(ab[2], im.width, f'Auto-layout pushed x1 > W: {ab}')
                    self.assertLessEqual(ab[3], im.height, f'Auto-layout pushed y1 > H: {ab}')

                    # 2. Classification, color sampling, style sampling, OCR crop, mask/clean MUST NOT crash
                    ftype = tl.classify_bubble_type(im, b, refresh=True)
                    self.assertIn(ftype, tl.FRAME_TYPE_LABELS)
                    col = tl._sample_text_color(im, box)
                    self.assertEqual(len(col), 3)
                    style = tss.sample_style(im, None, b, include_color=True)
                    self.assertIn('stroke', style)
                    crop, _ = fg.ocr_crop(im, b, pad=10)
                    self.assertGreaterEqual(crop.width, 0)
                    self.assertGreaterEqual(crop.height, 0)
                    cb = core.clip_box(box, im.width, im.height)
                    self.assertTrue(0 <= cb[0] <= cb[2] <= im.width and 0 <= cb[1] <= cb[3] <= im.height)

                    bb = bc.bounded_box(box, im.size)
                    self.assertTrue(0 <= bb[0] <= bb[2] <= im.width and 0 <= bb[1] <= bb[3] <= im.height)
                    reg = bc.prepare_region(im, b)
                    self.assertIsNotNone(reg)
                    areg = bc.auto_region(im, b)
                    if idx >= 3:
                        self.assertIsNone(areg, 'Completely outside box should be skipped cleanly by auto_region')

            # 3. Manual drag outside image via web_api.text_update preserves exact out-of-bounds coords + exports PSD
            b_manual = Bubble(box=[20, 50, 160, 170], text='EDGE', translation='ข้อความชิดขอบ', score=0.96)
            page = Page(str(src), [b_manual])
            studio.save('oobjob', 'oob', [page], {})
            studio.action('oobjob', 0, 'edit', {
                'id': b_manual.id,
                'box': [-48.5, -18.0, 131.5, 102.0],
                'font_size': 30,
                'rotation': 0,
            })
            pages_saved, _ = studio.load('oobjob')
            saved_b = pages_saved[0].bubbles[0]
            self.assertEqual(saved_b.text_layer['editor_box'], [-48.5, -18.0, 131.5, 102.0])
            self.assertEqual(saved_b.text_layer['box'], [-48.5, -18.0, 131.5, 102.0])
            tl.validate_layer(saved_b.text_layer)

            # Composite text crop with negative box must NOT crash Pillow alpha_composite
            comp = tl.composite_text_crop(im, [saved_b], (0, 0))
            self.assertEqual(comp.size, im.size)

            # Export PSD prepare_job must preserve real out-of-bounds coordinates without error
            job = ps.prepare_job(Path(tmp) / 'psd_oob', im, pages_saved[0], include_text=True)
            self.assertEqual(len(job['texts']), 1)
            self.assertEqual(job['texts'][0]['box'], [-48.5, -18.0, 131.5, 102.0])

            # Also test right/bottom protrusion with rotation
            studio.action('oobjob', 0, 'edit', {
                'id': b_manual.id,
                'box': [310.0, 230.0, 470.0, 340.0],
                'font_size': 28,
                'rotation': 15,
            })
            pages_rot, _ = studio.load('oobjob')
            rot_b = pages_rot[0].bubbles[0]
            self.assertEqual(rot_b.text_layer['editor_box'], [310.0, 230.0, 470.0, 340.0])
            self.assertGreater(rot_b.text_layer['box'][2], im.width)
            self.assertGreater(rot_b.text_layer['box'][3], im.height)
            tl.validate_layer(rot_b.text_layer)
            job_rot = ps.prepare_job(Path(tmp) / 'psd_oob_rot', im, pages_rot[0], include_text=True)
            self.assertGreater(job_rot['texts'][0]['box'][2], im.width)

    def test_frontend_contracts_for_all_4_features(self):
        web = Path(__file__).resolve().parent.parent / 'web'
        html = (web / 'index.html').read_text(encoding='utf-8')
        js = (web / 'studio.js').read_text(encoding='utf-8')
        css = (web / 'studio.css').read_text(encoding='utf-8')

        # Feature 1
        self.assertIn('data-cmd="windowsFonts"', html)
        self.assertIn('+ เพิ่มฟอนต์จาก Windows', html)
        self.assertIn('async function openWindowsFontsModal(', js)
        self.assertIn('presetAddWinFontBtn', js)
        # Feature 2
        self.assertIn('function fillGroupedFontSelect(', js)
        self.assertIn(' (ใช้อยู่)', js)
        self.assertIn("grp.label='ฟอนต์อื่นๆ'", js)
        self.assertNotIn('ฟอนต์อื่นๆ ทั้งหมด', js)
        self.assertNotIn('for(const pid of profileIds)', js)
        # Feature 3
        self.assertIn('const SOFT_KEEP_PX=16;', js)
        self.assertIn('function softClampTranslate(', js)
        self.assertIn('#stage{position:relative;margin:0 auto;transform-origin:0 0;overflow:visible}', css)
        self.assertIn('#overlay{pointer-events:none;overflow:visible}', css)
        # Feature 4
        for token in (
            'const TB_SIZE_HOLD_DELAY_MS=250;',
            'function applyTypographySizeLive(',
            'function stopTbSizeHold(',
            'function bindTbSizeRepeatButton(',
            'pointerdown',
            'pointerup',
            'pointercancel',
            'pointerleave',
        ):
            self.assertIn(token, js)


@unittest.skipUnless(os.getenv('TEST_STUDIO_BROWSER') == '1', 'requires Chromium')
class UX4FeaturesBrowserTests(unittest.TestCase):
    def _launch_server(self):
        import uvicorn
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        server = uvicorn.Server(uvicorn.Config(studio.app, log_level='warning'))
        thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]})
        thread.start()
        for _ in range(300):
            if server.started:
                break
            time.sleep(0.02)
        self.assertTrue(server.started)
        return sock, server, thread, f'http://127.0.0.1:{sock.getsockname()[1]}'

    def _stop_server(self, sock, server, thread):
        server.should_exit = True
        thread.join(timeout=5)
        sock.close()

    def test_all_4_ux_features_and_100_125_scaling_in_chromium(self):
        from playwright.sync_api import sync_playwright

        sample_win_font = _pick_non_builtin_windows_font()
        self.assertIsNotNone(sample_win_font, 'Need at least one non-builtin Windows font for browser test')

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_presets = root / 'font_presets.json'
            cfg_fonts = root / 'custom_fonts.json'
            cache_dir = root / 'extracted_fonts'

            im = Image.new('RGB', (720, 960), '#1f2937')
            dr = ImageDraw.Draw(im)
            dr.rounded_rectangle((30, 80, 290, 220), radius=24, fill='white', outline='#111111', width=4)
            dr.rounded_rectangle((430, 260, 690, 400), radius=24, fill='white', outline='#111111', width=4)
            b1 = Bubble(box=[30, 80, 290, 220], text='LEFT EDGE', translation='ข้อความชิดซ้ายทดสอบ', score=0.97)
            b1.text_layer = tl.layout_text(im, b1)
            b2 = Bubble(box=[430, 260, 690, 400], text='RIGHT EDGE', translation='ข้อความฝั่งขวา', score=0.96)
            b2.text_layer = tl.layout_text(im, b2)
            b3 = Bubble(box=[180, 460, 520, 600], text='LEGACY FONT', translation='ทดสอบฟอนต์ที่ไม่อยู่ในรายการ', score=0.95)
            b3.text_layer = tl.layout_text(im, b3)
            b3.font_choice = 'LegacyUninstalledFont'
            b3.text_layer['font_choice'] = 'LegacyUninstalledFont'
            img_path = root / '01.png'
            im.save(img_path)

            with patch.object(studio, 'ROOT', root / 'store'), \
                 patch.object(tl, 'presets_config_path', return_value=cfg_presets), \
                 patch.object(tl, 'custom_fonts_config_path', return_value=cfg_fonts), \
                 patch.object(wt, 'extracted_fonts_cache_dir', return_value=cache_dir):
                key = 'ux4job'
                studio.save(key, '01.png', [Page(str(img_path), [b1, b2, b3])], {})
                sock, server, thread, url = self._launch_server()
                try:
                    with sync_playwright() as pw:
                        browser = pw.chromium.launch()
                        ctx = browser.new_context(viewport={'width': 1920, 'height': 1080}, device_scale_factor=1)
                        tab = ctx.new_page()
                        errors = []
                        tab.on('pageerror', lambda err: errors.append(str(err)))
                        tab.add_init_script(f"localStorage.setItem('studio-project','{key}')")
                        tab.goto(url)
                        tab.locator('#bid').wait_for()
                        tab.wait_for_function("() => document.querySelectorAll('#font optgroup').length === 2")

                        # === FEATURE 2: Strictly 2 <optgroup> Groups in Inspector & Task Bar ===
                        tab.keyboard.press('v')
                        tab.locator('#textBar').wait_for(state='visible')

                        def read_groups(sel_id):
                            return tab.evaluate(
                                """(sid) => {
                                  const s = document.getElementById(sid);
                                  return Array.from(s.querySelectorAll('optgroup')).map(g => ({
                                    label: g.label,
                                    values: Array.from(g.querySelectorAll('option')).map(o => o.value),
                                  }));
                                }""",
                                sel_id,
                            )

                        def assert_two_groups(sid, expected_active_profile):
                            grps = read_groups(sid)
                            self.assertEqual(len(grps), 2, f'Expected exactly 2 optgroups in #{sid}: {grps}')
                            self.assertEqual(grps[0]['label'], f'★ {expected_active_profile} (ใช้อยู่)', grps[0])
                            self.assertEqual(grps[1]['label'], 'ฟอนต์อื่นๆ', grps[1])
                            self.assertGreater(len(grps[0]['values']), 0)
                            self.assertGreater(len(grps[1]['values']), 0)
                            self.assertEqual(len(grps[0]['values']), len(set(grps[0]['values'])), 'Duplicate fonts in active group')
                            self.assertEqual(len(grps[1]['values']), len(set(grps[1]['values'])), 'Duplicate fonts in other group')
                            self.assertEqual(
                                set(grps[0]['values']) & set(grps[1]['values']),
                                set(),
                                f'Overlap between active and other groups in #{sid}',
                            )
                            return grps

                        b1_font_before = tab.locator('#tbFont').input_value()
                        for sid in ('tbFont', 'font'):
                            grps = assert_two_groups(sid, '1. มังฮวาเกาหลี')
                            self.assertNotIn('2. การ์ตูนต่อสู้', [g['label'] for g in grps])

                        # Switching active profile immediately updates Group 1 & Group 2 without jumping selected font
                        tab.locator('#presetSelect').select_option('2. การ์ตูนต่อสู้')
                        tab.wait_for_timeout(120)
                        for sid in ('tbFont', 'font'):
                            grps_after = assert_two_groups(sid, '2. การ์ตูนต่อสู้')
                            self.assertNotIn('1. มังฮวาเกาหลี', [g['label'] for g in grps_after])
                            self.assertEqual(tab.locator(f'#{sid}').input_value(), b1_font_before)

                        # Select bubble 3 with an uninstalled/missing font -> preserved across profile switch
                        tab.locator('.layer-main').nth(2).click()
                        tab.wait_for_timeout(120)
                        for sid in ('tbFont', 'font'):
                            assert_two_groups(sid, '2. การ์ตูนต่อสู้')
                            self.assertEqual(tab.locator(f'#{sid}').input_value(), 'LegacyUninstalledFont')

                        tab.locator('#presetSelect').select_option('1. มังฮวาเกาหลี')
                        tab.wait_for_timeout(120)
                        for sid in ('tbFont', 'font'):
                            assert_two_groups(sid, '1. มังฮวาเกาหลี')
                            self.assertEqual(tab.locator(f'#{sid}').input_value(), 'LegacyUninstalledFont')

                        # Switch back to bubble 1 -> preserved missing option is cleaned up
                        tab.locator('.layer-main').nth(0).click()
                        tab.wait_for_timeout(120)
                        for sid in ('tbFont', 'font'):
                            grps_clean = assert_two_groups(sid, '1. มังฮวาเกาหลี')
                            self.assertNotIn('LegacyUninstalledFont', grps_clean[1]['values'])

                        # === FEATURE 1: Add Windows Font Modal (Search + Thai Preview + Instant Refresh + Persist) ===
                        tab.locator('#profilePanel [data-cmd="windowsFonts"]').click()
                        tab.locator('#wfSearch').wait_for(state='visible')
                        tab.wait_for_function("() => document.querySelectorAll('#wfList .wf-item').length > 0")
                        tab.locator('#wfSearch').fill(sample_win_font['name'])
                        target_row = tab.locator('#wfList .wf-item').first
                        target_row.wait_for(state='visible')
                        self.assertIn('ตัวอย่างข้อความภาษาไทย', target_row.locator('.wf-preview').inner_text())
                        target_row.locator('button.wf-act.add').click()
                        tab.wait_for_function(
                            "(fname) => Array.from(document.getElementById('tbFont').options).some(o => o.value === fname)",
                            arg=sample_win_font['name'],
                        )
                        # Verify added font is immediately in BOTH #tbFont and #font under ฟอนต์อื่นๆ
                        for sid in ('tbFont', 'font'):
                            grps = assert_two_groups(sid, '1. มังฮวาเกาหลี')
                            self.assertEqual(grps[1]['label'], 'ฟอนต์อื่นๆ')
                            self.assertIn(sample_win_font['name'], grps[1]['values'])
                        tab.locator('#wfCloseBtn').click()

                        # Also verify "+ เพิ่มฟอนต์จาก Windows" button exists inside ตั้งค่าฟอนต์ modal
                        tab.locator('[data-cmd="editPreset"]').click()
                        tab.locator('#presetAddWinFontBtn').wait_for(state='visible')
                        tab.locator('#close').click()

                        # Reload page -> verify custom Windows font persisted across reload!
                        tab.reload()
                        tab.locator('#bid').wait_for()
                        tab.wait_for_function(
                            "(fname) => Array.from(document.getElementById('font').options).some(o => o.value === fname)",
                            arg=sample_win_font['name'],
                        )

                        # Select newly added Windows font via Inspector and verify exact value
                        tab.locator('#font').select_option(sample_win_font['name'])
                        tab.wait_for_timeout(200)
                        self.assertEqual(tab.locator('#font').input_value(), sample_win_font['name'])

                        # === FEATURE 3: Drag text frame OUTSIDE image boundaries (x < 0 and x + w > imgW) ===
                        tab.locator('#percent').click()  # 100% zoom
                        tab.keyboard.press('v')
                        tab.locator('#textBar').wait_for(state='visible')
                        # Verify overflow: visible on #stage and #overlay
                        ov_styles = tab.evaluate(
                            """() => ({
                              stage: getComputedStyle(document.getElementById('stage')).overflow,
                              overlay: getComputedStyle(document.getElementById('overlay')).overflow,
                            })"""
                        )
                        self.assertEqual(ov_styles['stage'], 'visible')
                        self.assertEqual(ov_styles['overlay'], 'visible')

                        # Drag selected bubble strongly to the LEFT so x < 0
                        sel_bb = tab.locator('.bubble.selected').bounding_box()
                        start_x = sel_bb['x'] + sel_bb['width'] / 2
                        start_y = sel_bb['y'] + sel_bb['height'] / 2
                        tab.mouse.move(start_x, start_y)
                        tab.mouse.down()
                        tab.mouse.move(start_x - 240, start_y, steps=10)
                        tab.mouse.up()
                        tab.wait_for_timeout(450)

                        # Verify backend saved x < 0 and soft guard kept >= 15px inside image
                        pages_oob, _ = studio.load(key)
                        eb_left = pages_oob[0].bubbles[0].text_layer['editor_box']
                        self.assertLess(eb_left[0], -5, f'Expected x < 0 after dragging left past edge, got {eb_left}')
                        self.assertGreaterEqual(eb_left[2], 15, f'Soft guard should keep >=16px inside left edge, got {eb_left}')

                        # Drag strongly to the RIGHT so x + w > imgW (720)
                        sel_bb2 = tab.locator('.bubble.selected').bounding_box()
                        sx2 = sel_bb2['x'] + sel_bb2['width'] / 2
                        sy2 = sel_bb2['y'] + sel_bb2['height'] / 2
                        tab.mouse.move(sx2, sy2)
                        tab.mouse.down()
                        tab.mouse.move(sx2 + 900, sy2, steps=12)
                        tab.mouse.up()
                        tab.wait_for_timeout(450)

                        pages_oob2, _ = studio.load(key)
                        eb_right = pages_oob2[0].bubbles[0].text_layer['editor_box']
                        self.assertGreater(eb_right[2], 725, f'Expected x+w > 720 after dragging right past edge, got {eb_right}')
                        self.assertLessEqual(eb_right[0], 720 - 15, f'Soft guard should keep >=16px inside right edge, got {eb_right}')

                        # === FEATURE 4: Press & Hold '+' / '-' Auto-Repeat + Single Undo + Single Save ===
                        # Select bubble 2 cleanly in center
                        tab.locator('.layer-main').nth(1).click()
                        tab.locator('#textBar').wait_for(state='visible')
                        tab.wait_for_timeout(100)
                        initial_sz = int(tab.locator('#tbSize').input_value())

                        edit_calls = []
                        tab.on('request', lambda req: edit_calls.append(req.url) if '/edit' in req.url and req.method == 'POST' else None)

                        inc_bb = tab.locator('#tbSizeInc').bounding_box()
                        tab.mouse.move(inc_bb['x'] + inc_bb['width'] / 2, inc_bb['y'] + inc_bb['height'] / 2)
                        tab.mouse.down()
                        # Hold for 700ms (250ms delay + 450ms smooth 60fps auto-repeat)
                        tab.wait_for_timeout(700)
                        during_hold_sz = int(tab.locator('#tbSize').input_value())
                        during_hold_edits = len(edit_calls)
                        self.assertGreaterEqual(during_hold_sz, initial_sz + 5, f'Expected continuous size increase during hold: {initial_sz} -> {during_hold_sz}')
                        self.assertEqual(during_hold_edits, 0, f'Must NOT fire /edit API during hold! Got {during_hold_edits}')

                        # Release -> triggers exactly ONE /edit save!
                        tab.mouse.up()
                        tab.wait_for_timeout(450)
                        self.assertEqual(len(edit_calls), 1, f'Expected exactly 1 /edit call on release, got {len(edit_calls)}')

                        # Single Ctrl+Z reverts ALL the way back to initial_sz in ONE undo step!
                        tab.keyboard.press('Control+z')
                        tab.wait_for_timeout(350)
                        after_undo_sz = int(tab.locator('#tbSize').input_value())
                        self.assertEqual(after_undo_sz, initial_sz, f'Single Ctrl+Z must revert whole hold ({during_hold_sz} -> {initial_sz}), got {after_undo_sz}')

                        # Test pointerleave stops '-' hold immediately
                        dec_bb = tab.locator('#tbSizeDec').bounding_box()
                        tab.mouse.move(dec_bb['x'] + dec_bb['width'] / 2, dec_bb['y'] + dec_bb['height'] / 2)
                        tab.mouse.down()
                        tab.wait_for_timeout(550)
                        sz_before_leave = int(tab.locator('#tbSize').input_value())
                        self.assertLess(sz_before_leave, initial_sz)
                        tab.mouse.move(dec_bb['x'] - 60, dec_bb['y'] - 60)
                        tab.wait_for_timeout(300)
                        sz_after_leave = int(tab.locator('#tbSize').input_value())
                        tab.mouse.up()
                        self.assertEqual(sz_after_leave, sz_before_leave, 'Hold must stop immediately on pointerleave')

                        # === LAYOUT CHECK: 1920x1080 at 100% AND 125% scaling (1536x864 CSS px) ===
                        for vw, vh, dpr in ((1920, 1080, 1), (1536, 864, 1.25)):
                            tab.set_viewport_size({'width': vw, 'height': vh})
                            tab.wait_for_timeout(120)
                            geom = tab.evaluate(
                                """() => {
                                  const hdr = document.querySelector('header').getBoundingClientRect();
                                  const left = document.getElementById('left').getBoundingClientRect();
                                  const winBtn = document.querySelector('#profilePanel [data-cmd="windowsFonts"]').getBoundingClientRect();
                                  const tb = document.getElementById('textBar').getBoundingClientRect();
                                  return {
                                    docOverflowX: document.documentElement.scrollWidth > window.innerWidth,
                                    docOverflowY: document.documentElement.scrollHeight > window.innerHeight,
                                    hdrRight: hdr.right,
                                    leftBottom: left.bottom,
                                    winBtnBottom: winBtn.bottom,
                                    winBtnVisible: winBtn.width > 0 && winBtn.height > 0,
                                    tbRight: tb.right,
                                    tbBottom: tb.bottom,
                                    vw: window.innerWidth,
                                    vh: window.innerHeight,
                                  };
                                }"""
                            )
                            self.assertFalse(geom['docOverflowX'], f'Horizontal overflow at {vw}x{vh}@{dpr}: {geom}')
                            self.assertFalse(geom['docOverflowY'], f'Vertical overflow at {vw}x{vh}@{dpr}: {geom}')
                            self.assertTrue(geom['winBtnVisible'], f'Windows font button hidden at {vw}x{vh}@{dpr}: {geom}')
                            self.assertLessEqual(geom['winBtnBottom'], vh, f'Windows font button clipped at {vw}x{vh}@{dpr}: {geom}')
                            self.assertLessEqual(geom['tbRight'], vw, f'textBar overflows right at {vw}x{vh}@{dpr}: {geom}')
                            self.assertLessEqual(geom['tbBottom'], vh, f'textBar overflows bottom at {vw}x{vh}@{dpr}: {geom}')

                        self.assertEqual(errors, [], f'Unexpected JS page errors: {errors}')
                        browser.close()
                finally:
                    self._stop_server(sock, server, thread)


if __name__ == '__main__':
    unittest.main()
