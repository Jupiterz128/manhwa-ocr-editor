import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import web_api as studio
from test_psd_roundtrip import _make_customer_psd


class OpenPsdDialogUnitTests(unittest.TestCase):
    def test_open_psd_browser_fallback_flag_when_no_pywebview(self):
        with patch.object(studio, 'main_window', None):
            r_file = studio.open_psd_project({'allow_browser_fallback': True})
            self.assertFalse(r_file.get('cancelled'))
            self.assertTrue(r_file.get('use_browser_picker'))

            r_dir = studio.open_psd_folder_project({'allow_browser_fallback': True})
            self.assertFalse(r_dir.get('cancelled'))
            self.assertTrue(r_dir.get('use_browser_picker'))

            rt = studio.runtime_info()
            self.assertFalse(rt['desktop'])

    def test_open_psd_thai_folder_and_filename_with_spaces_and_corrupt_error(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'store'):
            thai_dir = Path(tmp) / 'โฟลเดอร์ การ์ตูน ตอนที่ 01'
            thai_dir.mkdir(parents=True)
            psd_path = thai_dir / 'หน้า 01 ทดสอบเปิด.psd'
            _make_customer_psd(psd_path, dpi=72)

            res = studio.open_psd_project({'path': str(psd_path)})
            self.assertFalse(res['cancelled'])
            self.assertEqual(res['count'], 1)
            self.assertTrue(res['is_psd'])
            pages, _ = studio.load(res['key'])
            self.assertEqual(len(pages), 1)
            self.assertGreaterEqual(len(pages[0].bubbles), 1)
            self.assertEqual(Path(pages[0].source_psd_path).resolve(), psd_path.resolve())

            # Folder open with Thai directory name
            res_dir = studio.open_psd_folder_project({'folder': str(thai_dir)})
            self.assertEqual(res_dir['count'], 1)

            # Corrupt PSD must raise clear Thai RuntimeError (never silent!)
            bad_psd = thai_dir / 'ไฟล์เสีย.psd'
            bad_psd.write_bytes(b'NOT_A_VALID_PSD_FILE')
            with self.assertRaises(RuntimeError) as ctx:
                studio.open_psd_project({'path': str(bad_psd)})
            self.assertIn('เปิดไฟล์ .psd ไม่สำเร็จ', str(ctx.exception))
            self.assertIn('ไฟล์เสีย.psd', str(ctx.exception))

    def test_pywebview_dialog_helper_uses_file_types_and_returns_paths(self):
        calls = []

        class _FakeWin:
            uid = 'fake-uid'
            def create_file_dialog(self, dialog_type, **kwargs):
                calls.append((dialog_type, kwargs))
                return (r'D:\การ์ตูน\ตอน 01.psd',)

        with patch.object(studio, 'main_window', _FakeWin()):
            picked = studio._pick_open_paths([('Photoshop Document', '*.psd')], title='เปิดไฟล์ .psd')
            self.assertEqual(picked, [Path(r'D:\การ์ตูน\ตอน 01.psd')])
            self.assertEqual(len(calls), 1)
            self.assertIn('Photoshop Document (*.psd)', calls[0][1]['file_types'])
            self.assertTrue(calls[0][1]['allow_multiple'])


@unittest.skipUnless(os.getenv('TEST_STUDIO_BROWSER') == '1', 'requires Chromium')
class OpenPsdButtonBrowserTests(unittest.TestCase):
    def test_click_open_psd_button_browser_mode_desktop_mode_and_corrupt_error_notice(self):
        import uvicorn
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'studio'):
            thai_dir = Path(tmp) / 'ตอนที่ 01 ภาษาไทย'
            thai_dir.mkdir(parents=True)
            psd_path = thai_dir / 'หน้า 01 ทดสอบเปิด.psd'
            _make_customer_psd(psd_path, dpi=72)

            bad_psd = thai_dir / 'เสียทดสอบ.psd'
            bad_psd.write_bytes(b'BROKEN_PSD')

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
                        console_errors = []
                        page_errors = []
                        page.on('pageerror', lambda err: page_errors.append(str(err)))
                        page.on('console', lambda msg: console_errors.append(msg.text) if msg.type == 'error' else None)

                        # 1) Browser Mode (main_window is None): Click #pickPsd on empty screen -> select Thai .psd!
                        with patch.object(studio, 'main_window', None):
                            page.goto(f'http://127.0.0.1:{port}/', wait_until='networkidle')
                            page.wait_for_selector('#pickPsd')
                            page.wait_for_timeout(120)

                            with page.expect_file_chooser() as fc_info:
                                page.locator('#pickPsd').click()
                            fc_info.value.set_files(str(psd_path))

                            page.wait_for_selector('.layer-main', timeout=15000)
                            page.wait_for_function("() => document.getElementById('art').complete && document.getElementById('art').naturalWidth > 0")
                            # Must automatically switch to Text view & show editable Thai text layers!
                            active_view = page.locator('#views button.active').text_content().strip()
                            self.assertEqual(active_view, 'Text')
                            self.assertGreaterEqual(page.locator('#layers .layer').count(), 1)
                            self.assertGreaterEqual(page.locator('#overlay .bubble').count(), 1)

                        self.assertEqual(page_errors, [], f'Page errors in browser mode: {page_errors}')
                        self.assertEqual(console_errors, [], f'Console errors in browser mode: {console_errors}')

                        # 2) Desktop pywebview Mode (main_window active): Click "เปิดไฟล์ .psd" inside "เปิดโปรเจกต์" modal!
                        fake_win = SimpleNamespace(uid='test-desktop')
                        with patch.object(studio, 'main_window', fake_win), \
                             patch.object(studio, '_pick_open_paths', return_value=[psd_path]):
                            page.reload(wait_until='networkidle')
                            page.wait_for_timeout(120)
                            page.locator('#open').click()
                            page.wait_for_selector('#dialog[open]')
                            with page.expect_response(lambda r: '/api/open-psd' in r.url and r.ok):
                                page.locator('#modal button', has_text='เปิดไฟล์ .psd').click()
                            page.wait_for_selector('.layer-main', timeout=15000)
                            page.wait_for_function("() => document.getElementById('art').complete && document.getElementById('art').naturalWidth > 0")
                            self.assertEqual(page.locator('#views button.active').text_content().strip(), 'Text')
                            self.assertGreaterEqual(page.locator('#layers .layer').count(), 1)

                        # 3) Corrupt PSD shows red Thai error toast on #notice immediately (never silent!)
                        with patch.object(studio, 'main_window', None):
                            page.reload(wait_until='networkidle')
                            page.wait_for_timeout(120)
                            page.locator('#open').click()
                            page.wait_for_selector('#dialog[open]')
                            with page.expect_file_chooser() as fc_bad:
                                page.locator('#modal button', has_text='เปิดไฟล์ .psd').click()
                            fc_bad.value.set_files(str(bad_psd))
                            page.wait_for_selector('#notice.notice-error', timeout=10000)
                            notice_txt = page.locator('#notice').text_content() or ''
                            self.assertIn('เปิดไฟล์ .psd ไม่สำเร็จ', notice_txt)

                        self.assertEqual(page_errors, [], f'Page errors: {page_errors}')
                        browser.close()
                finally:
                    server.should_exit = True
                    thread.join(timeout=5)


if __name__ == '__main__':
    unittest.main()
