"""Unit and Chromium E2E tests for separating 'floating' (คำลอย) vs 'sfx' (เสียงประกอบ)."""
import base64
import io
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

from fastapi.testclient import TestClient
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import manhwa_ocr as core
import text_layout as tl
import web_api as studio


def _png_data_url(im: Image.Image) -> str:
    buf = io.BytesIO()
    im.save(buf, format='PNG', compress_level=1)
    return 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode('ascii')


def _make_outside_bubble_scene(path: Path, size=(720, 1200)):
    """Create a clean gray background panel so boxes have no enclosing speech-bubble contour."""
    im = Image.new('RGB', size, (200, 204, 210))
    im.save(path)
    return im


class FloatingVsSfxClassifierUnitTests(unittest.TestCase):
    def test_real_thai_and_korean_cases_and_speed(self):
        floating_cases = [
            ('เฮ้อ..', ''),
            ('เห้อ...', ''),
            ('หึ...', ''),
            ('ฮึ', ''),
            ('เอ๊ะ?', ''),
            ('อ๊ะ', ''),
            ('อึก', ''),
            ('ฮ่าๆ', ''),
            ("ในเมื่อรู้แล้วว่าแอปนี้\nมันเป็น 'ของจริง'", ''),
            ('นี่น่ะเหรอชีวิตโค้ช\nที่ฉันใฝ่ฝัน?', ''),
            ('ฉันไม่อยากจะเชื่อเลย', ''),
            ('ไม่จริงน่า...', ''),
            ('', '하아'),
            ('', '흥'),
            ('', '어라'),
            ('สวัสดีครับ', '슥'),
        ]
        sfx_cases = [
            ('ฟึ่บ', ''),
            ('ฟึ่บบ', ''),
            ('พรึ่บ', ''),
            ('ปัง!!', ''),
            ('เปรี้ยง', ''),
            ('ครืนนน', ''),
            ('ตึกตัก', ''),
            ('แกร๊ก', ''),
            ('กร๊อบ', ''),
            ('โครม', ''),
            ('หมับ', ''),
            ('วูบ', ''),
            ('ตุบ', ''),
            ('พลั่ก', ''),
            ('ผัวะ', ''),
            ('ซ่า', ''),
            ('กึก', ''),
            ('ฉับ', ''),
            ('ชวิ้ง', ''),
            ('แปะ', ''),
            ('ก๊อก', ''),
            ('ติ๊ง', ''),
            ('ตึ้ง', ''),
            ('ตึง', ''),
            ('ฉึก', ''),
            ('ฉัวะ', ''),
            ('ฟิ้ว', ''),
            ('วิ้ง', ''),
            ('กริ๊ง', ''),
            ('บรื้น', ''),
            ('ปึ้ง', ''),
            ('วืด', ''),
            ('เปรี๊ยะ', ''),
        ]
        korean_sfx = [
            '슥', '탁', '쾅', '쿵', '두둥', '툭', '척', '팍', '휘익',
            '부스럭', '달칵', '철컥', '찌릿', '덜컹', '쨍그랑', '우르릉', '두근',
        ]
        for trn, src in floating_cases:
            self.assertEqual(
                tl.classify_floating_vs_sfx(trn, src),
                'floating',
                f'Expected floating for ({trn!r}, {src!r})',
            )
        for trn, src in sfx_cases:
            self.assertEqual(
                tl.classify_floating_vs_sfx(trn, src),
                'sfx',
                f'Expected sfx for ({trn!r}, {src!r})',
            )
        for ko in korean_sfx:
            self.assertEqual(
                tl.classify_floating_vs_sfx('', ko),
                'sfx',
                f'Expected sfx for Korean source {ko!r}',
            )

        # Speed benchmark: must be well under 1 ms / bubble
        all_cases = floating_cases + sfx_cases + [('', ko) for ko in korean_sfx]
        t0 = time.perf_counter()
        rounds = 50
        for _ in range(rounds):
            for trn, src in all_cases:
                tl.classify_floating_vs_sfx(trn, src)
        avg_ms = (time.perf_counter() - t0) * 1000.0 / (rounds * len(all_cases))
        self.assertLess(avg_ms, 1.0, f'Classifier too slow: {avg_ms:.4f} ms/bubble')

    def test_legacy_presets_backward_compatibility(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / 'font_presets.json'
            # Legacy file: one profile missing 'sfx', another missing 'floating' (only has 'small'), another empty
            cfg.write_text(json.dumps({
                'LegacyNoSfx': {'normal': 'Itim', 'floating': 'JS Toomtam'},
                'LegacyNoFloating': {'normal': 'Itim', 'small': 'TF MANIWIKA', 'sfx': 'EDMuzazhi'},
                'LegacyMinimal': {'normal': 'Itim'},
            }, ensure_ascii=False), encoding='utf-8')
            with patch.object(tl, 'presets_config_path', return_value=cfg):
                loaded = tl.load_font_presets()
            self.assertEqual(loaded['LegacyNoSfx']['floating'], 'JS Toomtam')
            self.assertEqual(loaded['LegacyNoSfx']['sfx'], tl.DEFAULT_FONT_PRESETS['1. มังฮวาเกาหลี']['sfx'])
            self.assertEqual(loaded['LegacyNoFloating']['floating'], 'TF MANIWIKA')
            self.assertEqual(loaded['LegacyNoFloating']['sfx'], 'EDMuzazhi')
            self.assertEqual(loaded['LegacyMinimal']['floating'], tl.DEFAULT_FONT_PRESETS['1. มังฮวาเกาหลี']['floating'])
            self.assertEqual(loaded['LegacyMinimal']['sfx'], tl.DEFAULT_FONT_PRESETS['1. มังฮวาเกาหลี']['sfx'])

    def test_apply_font_preset_separates_floating_and_sfx_fonts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / 'font_presets.json'
            img_path = root / 'panel.png'
            _make_outside_bubble_scene(img_path)

            custom_korean = dict(tl.DEFAULT_FONT_PRESETS['1. มังฮวาเกาหลี'])
            custom_korean['floating'] = 'Itim'
            custom_korean['sfx'] = 'iannnnn-TIGER'

            with patch.object(studio, 'ROOT', root / 'store'), \
                 patch.object(tl, 'presets_config_path', return_value=cfg), \
                 patch.object(tl._BUBBLE_TYPE_DETECTOR, 'match', return_value=None):
                tl.save_font_presets({'1. มังฮวาเกาหลี': custom_korean})

                client = TestClient(studio.app)
                hdr = {'x-studio': 'editor'}
                with img_path.open('rb') as fh:
                    up = client.post('/api/projects', files=[('files', ('panel.png', fh, 'image/png'))], headers=hdr)
                self.assertEqual(up.status_code, 200, up.text)
                key = up.json()

                pages, masks = studio.load(key)
                pages[0].bubbles = [
                    core.Bubble(id='b_sigh', box=[60, 60, 220, 130], text='하아..', translation='เฮ้อ..', detector_class=1),
                    core.Bubble(id='b_swoosh', box=[420, 60, 580, 140], text='슥', translation='ฟึ่บ', detector_class=1),
                    core.Bubble(id='b_thought', box=[60, 220, 380, 340], text='', translation="ในเมื่อรู้แล้วว่าแอปนี้\nมันเป็น 'ของจริง'", detector_class=1),
                    core.Bubble(id='b_coach', box=[60, 400, 380, 520], text='', translation='นี่น่ะเหรอชีวิตโค้ช\nที่ฉันใฝ่ฝัน?', detector_class=1),
                    core.Bubble(id='b_bang', box=[420, 220, 620, 310], text='쾅!!', translation='ปัง!!', detector_class=1),
                    core.Bubble(id='b_rumble', box=[420, 360, 620, 440], text='우르릉', translation='ครืนนน', detector_class=1),
                    core.Bubble(id='b_heart', box=[420, 480, 620, 560], text='두근', translation='ตึกตัก', detector_class=1),
                    core.Bubble(id='b_click', box=[420, 600, 620, 680], text='달칵', translation='แกร๊ก', detector_class=1),
                ]
                studio.save(key, '', pages, masks)

                res = client.post(
                    f'/api/{key}/apply-font-preset',
                    json={'preset': '1. มังฮวาเกาหลี', 'all_pages': True},
                    headers=hdr,
                )
                self.assertEqual(res.status_code, 200, res.text)

                reloaded_pages, _ = studio.load(key)
                by_id = {b.id: b for b in reloaded_pages[0].bubbles}

                for bid in ('b_sigh', 'b_thought', 'b_coach'):
                    self.assertEqual(by_id[bid].frame_type, 'floating', bid)
                    self.assertEqual(by_id[bid].font_choice, 'Itim', bid)
                    self.assertEqual(by_id[bid].text_layer.get('font_choice'), 'Itim', bid)
                for bid in ('b_swoosh', 'b_bang', 'b_rumble', 'b_heart', 'b_click'):
                    self.assertEqual(by_id[bid].frame_type, 'sfx', bid)
                    self.assertEqual(by_id[bid].font_choice, 'iannnnn-TIGER', bid)
                    self.assertEqual(by_id[bid].text_layer.get('font_choice'), 'iannnnn-TIGER', bid)

    def test_mtp_sqlite_json_and_style_library_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / 'font_presets.json'
            lib_path = root / 'style_library.json'
            img_path = root / '01.png'
            im = _make_outside_bubble_scene(img_path, (640, 800))

            preset_map = dict(tl.DEFAULT_FONT_PRESETS['1. มังฮวาเกาหลี'])
            preset_map['floating'] = 'Itim'
            preset_map['sfx'] = 'iannnnn-TIGER'

            with patch.object(studio, 'ROOT', root / 'store'), \
                 patch.object(studio, 'STYLE_LIBRARY_PATH', lib_path), \
                 patch.object(tl, 'presets_config_path', return_value=cfg):
                tl.save_font_presets({'1. มังฮวาเกาหลี': preset_map})

                # 1) External .mtp marking both outside-bubble texts as fontType='sfx' must auto-separate
                ext_mtp = root / 'external_mixed.mtp'
                ext_mtp.write_text(json.dumps({
                    'version': '1.0.0',
                    'files': [{'name': '01.png', 'type': 'image/png', 'width': 640, 'height': 800, 'dataUrl': _png_data_url(im)}],
                    'fontRegistry': {'normal': 'TH Sarabun New Bold', 'sfx': 'iannnnn-TIGER'},
                    'ocrData': {'01.png': []},
                    'tsData': {
                        '01.png': [
                            {'id': 't1', 'type': 'text', 'box': [40, 40, 220, 120], 'originalText': '하아..', 'translation': 'เฮ้อ..', 'fontType': 'sfx', 'targetLayerId': 'l1', 'visible': True},
                            {'id': 't2', 'type': 'text', 'box': [320, 40, 500, 120], 'originalText': '슥', 'translation': 'ฟึ่บ', 'fontType': 'sfx', 'targetLayerId': 'l2', 'visible': True},
                            {'id': 't3', 'type': 'text', 'box': [40, 200, 320, 320], 'originalText': '', 'translation': "ในเมื่อรู้แล้วว่าแอปนี้\nมันเป็น 'ของจริง'", 'fontType': 'sfx', 'targetLayerId': 'l3', 'visible': True},
                            {'id': 't4', 'type': 'text', 'box': [340, 200, 540, 300], 'originalText': '쾅!!', 'translation': 'ปัง!!', 'fontType': 'small', 'targetLayerId': 'l4', 'visible': True},
                        ],
                    },
                    'textLayersData': {
                        '01.png': [
                            {'id': 'l1', 'type': 'text', 'text': 'เฮ้อ..', 'x': 130, 'y': 80, 'boxWidth': 180, 'boxHeight': 80, 'fontSize': 24, 'fontType': 'sfx', 'visible': True},
                            {'id': 'l2', 'type': 'text', 'text': 'ฟึ่บ', 'x': 410, 'y': 80, 'boxWidth': 180, 'boxHeight': 80, 'fontSize': 28, 'fontType': 'sfx', 'visible': True},
                            {'id': 'l3', 'type': 'text', 'text': "ในเมื่อรู้แล้วว่าแอปนี้\nมันเป็น 'ของจริง'", 'x': 180, 'y': 260, 'boxWidth': 280, 'boxHeight': 120, 'fontSize': 22, 'fontType': 'sfx', 'visible': True},
                            {'id': 'l4', 'type': 'text', 'text': 'ปัง!!', 'x': 440, 'y': 250, 'boxWidth': 200, 'boxHeight': 100, 'fontSize': 32, 'fontType': 'small', 'visible': True},
                        ],
                    },
                }, ensure_ascii=False), encoding='utf-8')

                pages_ext, _, _ = core.read_mtp(ext_mtp, threading.Event(), lambda _: None, root / 'unpack_ext')
                by_tr = {b.translation: b for b in pages_ext[0].bubbles}
                self.assertEqual(by_tr['เฮ้อ..'].frame_type, 'floating')
                self.assertEqual(by_tr['เฮ้อ..'].font_choice, 'Itim')
                self.assertEqual(by_tr["ในเมื่อรู้แล้วว่าแอปนี้\nมันเป็น 'ของจริง'"].frame_type, 'floating')
                self.assertEqual(by_tr["ในเมื่อรู้แล้วว่าแอปนี้\nมันเป็น 'ของจริง'"].font_choice, 'Itim')
                self.assertEqual(by_tr['ฟึ่บ'].frame_type, 'sfx')
                self.assertEqual(by_tr['ฟึ่บ'].font_choice, 'iannnnn-TIGER')
                self.assertEqual(by_tr['ปัง!!'].frame_type, 'sfx')
                self.assertEqual(by_tr['ปัง!!'].font_choice, 'iannnnn-TIGER')

                # 2) Own write_mtp -> read_mtp roundtrip preserves both types + locked override
                out_mtp = root / 'roundtrip.mtp'
                b_fl = core.Bubble(box=[40, 40, 220, 120], text='하아..', translation='เฮ้อ..', frame_type='floating', font_choice='JS Toomtam')
                b_sx = core.Bubble(box=[320, 40, 500, 120], text='슥', translation='ฟึ่บ', frame_type='sfx', font_choice='Layiji JaRaKeFadHang')
                b_lk = core.Bubble(box=[40, 220, 220, 300], text='하아', translation='เฮ้อ..', frame_type='sfx', frame_type_locked=True, font_choice='EDMuzazhi')
                core.write_mtp(out_mtp, [core.Page(str(img_path), [b_fl, b_sx, b_lk])], preset_map, threading.Event(), lambda _: None)
                pages_rt, _, _ = core.read_mtp(out_mtp, threading.Event(), lambda _: None, root / 'unpack_rt')
                rt_list = pages_rt[0].bubbles
                self.assertEqual([(b.frame_type, b.frame_type_locked, b.font_choice) for b in rt_list], [
                    ('floating', False, 'JS Toomtam'),
                    ('sfx', False, 'Layiji JaRaKeFadHang'),
                    ('sfx', True, 'EDMuzazhi'),
                ])

                # 3) SQLite + JSON project save/load roundtrip
                client = TestClient(studio.app)
                hdr = {'x-studio': 'editor'}
                with img_path.open('rb') as fh:
                    up = client.post('/api/projects', files=[('files', ('01.png', fh, 'image/png'))], headers=hdr)
                self.assertEqual(up.status_code, 200, up.text)
                key = up.json()
                ps, ms = studio.load(key)
                ps[0].bubbles = [b_fl, b_sx]
                studio.save(key, '', ps, ms)

                # SQLite reload
                ps_sql, _ = studio.load(key)
                self.assertEqual([b.frame_type for b in ps_sql[0].bubbles], ['floating', 'sfx'])

                # JSON save & reload
                json_proj = root / 'project.json'
                studio._write_json_project_file(json_proj, ps_sql, ms, 'test_proj', '1. มังฮวาเกาหลี')
                ps_json, _, _ = core.read_project_pages(json.loads(json_proj.read_text(encoding='utf-8')), json_proj)
                self.assertEqual([b.frame_type for b in ps_json[0].bubbles], ['floating', 'sfx'])

                # 4) style_library.json supports both 'floating' and 'sfx'
                for ftype, name, font_name in (('floating', 'สไตล์คำลอย', 'Itim'), ('sfx', 'สไตล์เสียงประกอบ', 'iannnnn-TIGER')):
                    resp = client.post('/api/library/styles', json={
                        'name': name,
                        'include_font': True,
                        'font_choice': font_name,
                        'include_frame_type': True,
                        'frame_type': ftype,
                    }, headers=hdr)
                    self.assertEqual(resp.status_code, 200, resp.text)
                lib_saved = studio.load_style_library()
                types_in_lib = {p['name']: p['frame_type'] for p in lib_saved['styles']}
                self.assertEqual(types_in_lib['สไตล์คำลอย'], 'floating')
                self.assertEqual(types_in_lib['สไตล์เสียงประกอบ'], 'sfx')


@unittest.skipUnless(os.environ.get('TEST_STUDIO_BROWSER') == '1', 'opt-in Chromium browser test')
class FloatingVsSfxBrowserTests(unittest.TestCase):
    def test_browser_floating_vs_sfx_profile_dropdown_apply_and_responsive(self):
        import uvicorn
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / 'font_presets.json'
            lib_path = root / 'style_library.json'
            img_path = root / '01.png'
            _make_outside_bubble_scene(img_path, (720, 1000))

            with patch.object(studio, 'ROOT', root / 'store'), \
                 patch.object(studio, 'STYLE_LIBRARY_PATH', lib_path), \
                 patch.object(tl, 'presets_config_path', return_value=cfg), \
                 patch.object(tl._BUBBLE_TYPE_DETECTOR, 'match', return_value=None):
                # Create project with both floating and SFX outside-bubble items
                client = TestClient(studio.app)
                hdr = {'x-studio': 'editor'}
                with img_path.open('rb') as fh:
                    up = client.post('/api/projects', files=[('files', ('01.png', fh, 'image/png'))], headers=hdr)
                self.assertEqual(up.status_code, 200, up.text)
                key = up.json()

                pages, masks = studio.load(key)
                pages[0].bubbles = [
                    core.Bubble(id='b_float_1', box=[60, 80, 240, 150], text='하아..', translation='เฮ้อ..', detector_class=1, frame_type='normal'),
                    core.Bubble(id='b_sfx_1', box=[420, 80, 600, 160], text='슥', translation='ฟึ่บ', detector_class=1, frame_type='normal'),
                    core.Bubble(id='b_float_2', box=[60, 260, 380, 380], text='', translation='นี่น่ะเหรอชีวิตโค้ช\nที่ฉันใฝ่ฝัน?', detector_class=1, frame_type='normal'),
                    core.Bubble(id='b_sfx_2', box=[420, 260, 620, 350], text='쾅!!', translation='ปัง!!', detector_class=1, frame_type='normal'),
                ]
                studio.save(key, '', pages, masks)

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
                            tab.on('pageerror', lambda err: errors.append(f'pageerror: {err}'))
                            tab.on('console', lambda msg: errors.append(f'console.{msg.type}: {msg.text}') if msg.type == 'error' else None)

                            tab.goto(url, wait_until='domcontentloaded')
                            tab.wait_for_function("() => document.querySelectorAll('#presetSelect option').length >= 2")
                            tab.evaluate(f"() => project({key!r}, 'Floating vs SFX E2E')")
                            tab.locator('#bid').wait_for(state='visible', timeout=15000)

                            # 1) Preset editor exposes separate floating vs sfx slots -> customize to distinct fonts & save
                            tab.locator('#presetSelect').select_option('1. มังฮวาเกาหลี')
                            tab.locator('[data-cmd=editPreset]').click()
                            tab.locator('#modal .preset-grid select[data-ftype="floating"]').wait_for(state='visible')
                            tab.locator('#modal .preset-grid select[data-ftype="sfx"]').wait_for(state='visible')
                            tab.locator('#modal .preset-grid select[data-ftype="floating"]').select_option('JS Toomtam')
                            tab.locator('#modal .preset-grid select[data-ftype="sfx"]').select_option('iannnnn-TIGER')
                            tab.locator('#savePresetBtn').click()
                            tab.locator('#dialog').wait_for(state='hidden')

                            # 2) Click [จัดฟอนต์ตามโปรไฟล์] -> verify distinct fonts applied to floating vs sfx
                            tab.locator('[data-cmd=applyPreset]').click()
                            tab.wait_for_function(
                                """() => {
                                  const f = document.querySelector('#frame');
                                  const fn = document.querySelector('#font');
                                  return f && f.value === 'floating' && fn && fn.value === 'JS Toomtam';
                                }""",
                                timeout=15000,
                            )

                            # Verify backend state after UI [จัดฟอนต์ตามโปรไฟล์]
                            ps_after, _ = studio.load(key)
                            by_id = {b.id: b for b in ps_after[0].bubbles}
                            self.assertEqual(by_id['b_float_1'].frame_type, 'floating')
                            self.assertEqual(by_id['b_float_1'].font_choice, 'JS Toomtam')
                            self.assertEqual(by_id['b_float_2'].frame_type, 'floating')
                            self.assertEqual(by_id['b_float_2'].font_choice, 'JS Toomtam')
                            self.assertEqual(by_id['b_sfx_1'].frame_type, 'sfx')
                            self.assertEqual(by_id['b_sfx_1'].font_choice, 'iannnnn-TIGER')
                            self.assertEqual(by_id['b_sfx_2'].frame_type, 'sfx')
                            self.assertEqual(by_id['b_sfx_2'].font_choice, 'iannnnn-TIGER')

                            # 3) #frame dropdown has floating and sfx separately and switches in 1 click
                            opts = tab.evaluate("() => [...document.querySelectorAll('#frame option')].map(o => o.value)")
                            self.assertIn('floating', opts)
                            self.assertIn('sfx', opts)
                            self.assertEqual(len(opts), 10)

                            tab.locator('#frame').select_option('sfx')
                            tab.wait_for_function("() => document.querySelector('#frameBadge').textContent.includes('เสียงประกอบ')", timeout=8000)
                            tab.wait_for_function("() => document.querySelector('#font').value === 'iannnnn-TIGER'", timeout=8000)

                            tab.locator('#frame').select_option('floating')
                            tab.wait_for_function("() => document.querySelector('#frameBadge').textContent.includes('คำลอย')", timeout=8000)
                            tab.wait_for_function("() => document.querySelector('#font').value === 'JS Toomtam'", timeout=8000)

                            # 4) Responsive check across 1280x720, 1366x768, 1920x1080
                            for vw, vh in ((1280, 720), (1366, 768), (1920, 1080)):
                                tab.set_viewport_size({'width': vw, 'height': vh})
                                tab.wait_for_timeout(120)
                                metrics = tab.evaluate(
                                    """() => {
                                      const doc = document.documentElement;
                                      const frameRect = document.querySelector('#frame').getBoundingClientRect();
                                      const barRect = document.querySelector('header, .topbar')?.getBoundingClientRect();
                                      return {
                                        overflowX: doc.scrollWidth - doc.clientWidth,
                                        frameW: frameRect.width,
                                        frameH: frameRect.height,
                                        barH: barRect ? barRect.height : 0,
                                      };
                                    }"""
                                )
                                self.assertLessEqual(metrics['overflowX'], 2, f'Horizontal overflow at {vw}x{vh}: {metrics}')
                                self.assertGreater(metrics['frameW'], 100, f'#frame collapsed at {vw}x{vh}: {metrics}')
                                self.assertGreater(metrics['frameH'], 20, f'#frame hidden at {vw}x{vh}: {metrics}')

                            self.assertEqual(errors, [])
                            context.close()
                            browser.close()
                    finally:
                        server.should_exit = True
                        thread.join(10)


if __name__ == '__main__':
    unittest.main()
