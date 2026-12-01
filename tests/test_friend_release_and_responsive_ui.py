import json
import os
import py_compile
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_friend_release as bfr
import check_installation
import gemini_translator as gt
import photopea_export as pe
import text_layout as tl
import web_api as studio
from manhwa_ocr import Bubble, Page


class PhotopeaEdgeLaunchTests(unittest.TestCase):
    def test_prefers_msedge_channel_before_chromium_fallback(self):
        fake_browser = MagicMock(name='edge_browser')
        fake_chromium = MagicMock()
        fake_chromium.launch.return_value = fake_browser
        sess = pe.PhotopeaSession(headless=True)
        sess._playwright = MagicMock(chromium=fake_chromium)

        with patch.dict(os.environ, {'MANHWA_PHOTOPEA_CHANNEL': ''}, clear=False):
            browser = sess._launch_browser()

        self.assertIs(browser, fake_browser)
        self.assertEqual(sess.browser_channel, 'msedge')
        fake_chromium.launch.assert_called_once_with(channel='msedge', headless=True)

    def test_falls_back_to_playwright_chromium_when_msedge_unavailable(self):
        fake_fallback = MagicMock(name='chromium_browser')
        fake_chromium = MagicMock()
        fake_chromium.launch.side_effect = [RuntimeError('msedge not installed'), fake_fallback]
        sess = pe.PhotopeaSession(headless=True)
        sess._playwright = MagicMock(chromium=fake_chromium)

        with patch.dict(os.environ, {'MANHWA_PHOTOPEA_CHANNEL': ''}, clear=False):
            browser = sess._launch_browser()

        self.assertIs(browser, fake_fallback)
        self.assertEqual(sess.browser_channel, 'chromium')
        self.assertEqual(fake_chromium.launch.call_count, 2)
        self.assertEqual(fake_chromium.launch.call_args_list[0].kwargs, {'channel': 'msedge', 'headless': True})
        self.assertEqual(fake_chromium.launch.call_args_list[1].kwargs, {'headless': True})


class SettingsAndOptionalKeyTests(unittest.TestCase):
    def test_gemini_key_save_mask_delete_and_missing_key_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            key_file = root / 'gemini_api_key.txt'
            img_path = root / '01.png'
            Image.new('RGB', (320, 240), 'white').save(img_path)
            bubble = Bubble(box=[40, 40, 200, 120], text='Hello', translation='', score=0.98)

            clean_env = {k: v for k, v in os.environ.items() if k not in ('GEMINI_API_KEY', 'GOOGLE_API_KEY')}
            with patch.dict(os.environ, clean_env, clear=True), \
                 patch.object(studio, 'ROOT', root / 'store'), \
                 patch.object(studio, 'gemini_key_file_path', return_value=key_file), \
                 patch.object(gt, 'gemini_key_file_path', return_value=key_file), \
                 patch.object(gt, '_read_dotenv_key', return_value=''):

                # 1) Initially unconfigured
                st0 = studio.get_gemini_settings()
                self.assertFalse(st0['configured'])
                self.assertFalse(st0['file_configured'])
                self.assertEqual(st0['source'], 'none')
                self.assertEqual(st0['masked'], '')

                # 2) App works without API key: save project, edit text, and translate returns structured 400 (no crash)
                studio.save('nokey', 'NoKeyChapter', [Page(str(img_path), [bubble])], {})
                resp = studio.action('nokey', 0, 'translate', {})
                self.assertEqual(resp.status_code, 400)
                payload = json.loads(resp.body.decode('utf-8'))
                self.assertEqual(payload['code'], 'MISSING_GEMINI_KEY')
                self.assertIn('Gemini API Key', payload['detail'])

                # 3) Save API key -> atomic file created, masked output returned (plaintext never leaked)
                st1 = studio.update_gemini_settings({'api_key': 'AIzaSyTestSecretKey9876', 'save': True})
                self.assertTrue(st1['configured'])
                self.assertTrue(st1['file_configured'])
                self.assertEqual(st1['source'], 'file')
                self.assertEqual(st1['masked'], 'AIza••••••9876')
                self.assertNotIn('AIzaSyTestSecretKey9876', json.dumps(st1))
                self.assertEqual(key_file.read_text(encoding='utf-8'), 'AIzaSyTestSecretKey9876')
                self.assertEqual(gt.resolve_api_key(), 'AIzaSyTestSecretKey9876')

                # 4) Delete API key -> file removed cleanly
                st2 = studio.update_gemini_settings({'delete': True})
                self.assertFalse(st2['configured'])
                self.assertFalse(st2['file_configured'])
                self.assertFalse(key_file.exists())

    def test_pywebview_main_creates_maximized_window(self):
        src = (Path(__file__).resolve().parents[1] / 'web_api.py').read_text(encoding='utf-8')
        self.assertIn('webview.create_window(', src)
        self.assertIn('maximized=True', src)

    def test_desktop_modules_work_without_diffusers_installed(self):
        with patch.dict(sys.modules, {'diffusers': None}):
            import diffusion_cleaner
            import bubble_cleaner
            import manhwa_ocr
            self.assertTrue(callable(diffusion_cleaner.repair))
            self.assertTrue(callable(bubble_cleaner.auto_region))
            self.assertEqual(manhwa_ocr.APP_VERSION, '5.0')


class FriendReleaseBuilderTests(unittest.TestCase):
    def test_build_friend_release_zip_is_clean_complete_and_lightweight(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_zip = Path(tmp) / 'ManhwaOCREditor_Friend.zip'
            report = bfr.build_friend_release(output_zip=out_zip)
            self.assertTrue(out_zip.is_file())
            self.assertLess(report['size_mb'], 15.0)
            self.assertGreater(report['file_count'], 25)

            names = set(report['names'])
            for req in (
                'ติดตั้งครั้งแรก.bat',
                'เปิดโปรแกรม.bat',
                'วิธีใช้งานเบื้องต้น.txt',
                'requirements_friend.txt',
                'prepare_friend_models.py',
                'web_api.py',
                'manhwa_ocr.py',
                'photopea_export.py',
                'web/index.html',
                'web/studio.css',
                'web/studio.js',
            ):
                self.assertIn(req, names, f'Missing {req} in friend ZIP')

            # Ensure zero forbidden/secret/runner/dev entries
            for name in names:
                low = name.lower()
                for forbidden in (
                    '.git/', '.venv/', '.github/', 'tests/', 'runner_cache/',
                    'runner_jobs/', 'dist/', 'cli_pipeline.py', 'gdrive_sync.py',
                    'gemini_api_key.txt', '.env', 'client_secret', 'gdrive_token',
                ):
                    self.assertFalse(
                        low == forbidden or low.startswith(forbidden) or f'/{forbidden}' in low,
                        f'Forbidden entry leaked into friend ZIP: {name}',
                    )

            # Extract into temp dir and verify component check + script contents + py_compile
            extracted = Path(tmp) / 'extracted'
            with zipfile.ZipFile(out_zip, 'r') as zf:
                zf.extractall(extracted)

            self.assertEqual(check_installation.check(extracted), [])

            install_bat = (extracted / 'ติดตั้งครั้งแรก.bat').read_text(encoding='utf-8')
            self.assertIn('chcp 65001', install_bat)
            self.assertIn('PYTHONUTF8=1', install_bat)
            self.assertIn('nvidia-smi', install_bat)
            self.assertIn('cu124', install_bat)
            self.assertIn('msedge.exe', install_bat)
            self.assertIn('uv', install_bat)
            self.assertIn('prepare_friend_models.py', install_bat)
            self.assertIn(r'D:\ManhwaOCR', install_bat)
            self.assertIn(r'.\.venv\Scripts\python.exe -c "import cv2, fastapi, webview"', install_bat)

            req_txt = (extracted / 'requirements_friend.txt').read_text(encoding='utf-8')
            req_low = req_txt.lower()
            self.assertNotIn('diffusers', req_low)
            for pkg in (
                'opencv-python==',
                'opencv-python-headless==',
                'pillow',
                'numpy',
                'fastapi',
                'uvicorn',
                'python-multipart',
                'pywebview',
                'requests',
                'rapidocr',
                'onnxruntime',
                'easyocr',
                'fonttools',
                'pythainlp',
                'transformers',
                'safetensors',
                'ultralytics',
                'playwright',
                'google-genai',
            ):
                self.assertIn(pkg, req_low, f'Missing {pkg} in requirements_friend.txt')

            open_bat = (extracted / 'เปิดโปรแกรม.bat').read_text(encoding='utf-8')
            self.assertIn('chcp 65001', open_bat)
            self.assertIn('PYTHONUTF8=1', open_bat)
            self.assertIn('Manhwa OCR Editor 5.0', open_bat)
            self.assertIn('web_api.py', open_bat)
            self.assertIn(r'.\.venv\Scripts\python.exe', open_bat)
            self.assertIn('ยังไม่ได้ติดตั้ง หรือติดตั้งไม่สมบูรณ์ กรุณารัน ติดตั้งครั้งแรก.bat ก่อน', open_bat)
            # Must NEVER fall back to bare system `python` or `py`
            for line in open_bat.splitlines():
                stripped = line.strip()
                if not stripped or stripped.lower().startswith(('echo', 'rem', '::')):
                    continue
                self.assertIsNone(
                    re.match(r'^(python|py)(\.exe)?\b', stripped, flags=re.IGNORECASE),
                    f'เปิดโปรแกรม.bat must not fall back to system python: {line}',
                )

            guide_txt = (extracted / 'วิธีใช้งานเบื้องต้น.txt').read_text(encoding='utf-8')
            self.assertIn('Manhwa OCR Editor 5.0', guide_txt)
            guide = guide_txt.strip().splitlines()
            self.assertEqual(len(guide), 5)

            py_compile.compile(str(extracted / 'prepare_friend_models.py'), doraise=True)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows batch execution test')
    def test_batch_scripts_handle_thai_folder_and_missing_venv_safely(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_zip = Path(tmp) / 'ManhwaOCREditor_Friend.zip'
            bfr.build_friend_release(output_zip=out_zip)
            thai_dir = Path(tmp) / 'ตูน_ManhwaOCR'
            with zipfile.ZipFile(out_zip, 'r') as zf:
                zf.extractall(thai_dir)

            # 1) เปิดโปรแกรม.bat without .venv must NOT fall back to system python and must print Thai warning
            open_bat = thai_dir / 'เปิดโปรแกรม.bat'
            res_open = subprocess.run(
                ['cmd.exe', '/c', str(open_bat)],
                input='\r\n',
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='replace',
                timeout=20,
            )
            self.assertNotEqual(res_open.returncode, 0)
            self.assertIn('ยังไม่ได้ติดตั้ง หรือติดตั้งไม่สมบูรณ์ กรุณารัน ติดตั้งครั้งแรก.bat ก่อน', res_open.stdout)
            self.assertNotIn('ModuleNotFoundError', res_open.stdout + res_open.stderr)

            # 2) ติดตั้งครั้งแรก.bat inside Thai folder must warn and recommend D:\ManhwaOCR (pressing Enter aborts safely)
            install_bat = thai_dir / 'ติดตั้งครั้งแรก.bat'
            res_install = subprocess.run(
                ['cmd.exe', '/c', str(install_bat)],
                input='\r\n\r\n',
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='replace',
                timeout=20,
            )
            self.assertNotEqual(res_install.returncode, 0)
            self.assertIn('คำเตือน', res_install.stdout)
            self.assertIn(r'D:\ManhwaOCR', res_install.stdout)

    def test_dist_is_gitignored_and_real_dist_zip_is_verified(self):
        gitignore = (Path(__file__).resolve().parents[1] / '.gitignore').read_text(encoding='utf-8')
        self.assertIn('dist/', gitignore)

        real_zip = Path(__file__).resolve().parents[1] / 'dist' / 'ManhwaOCREditor_Friend.zip'
        if real_zip.is_file():
            rep = bfr.verify_release_zip(real_zip)
            self.assertLess(rep['size_mb'], 15.0)


@unittest.skipUnless(os.environ.get('TEST_STUDIO_BROWSER') == '1', 'opt-in Chromium browser test')
class ResponsiveLaptopAndSettingsBrowserTests(unittest.TestCase):
    def _measure_layout(self, tab):
        return tab.evaluate(
            """() => {
              const vw = window.innerWidth, vh = window.innerHeight;
              const rect = el => {
                if (!el) return null;
                const r = el.getBoundingClientRect();
                return {left: r.left, right: r.right, top: r.top, bottom: r.bottom, width: r.width, height: r.height};
              };
              const header = document.querySelector('header');
              const hdrButtons = Array.from(header.querySelectorAll('button')).map(b => ({
                text: (b.textContent || '').trim(),
                rect: rect(b),
              }));
              return {
                vw, vh,
                uiScale: document.documentElement.dataset.uiScale || '100',
                header: rect(header),
                headerOverflow: header.scrollWidth - header.clientWidth,
                hdrButtons,
                leftHidden: document.getElementById('left').hidden,
                rightHidden: document.getElementById('right').hidden,
                left: rect(document.getElementById('left')),
                right: rect(document.getElementById('right')),
                article: rect(document.querySelector('article')),
                topBar: rect(document.getElementById('topBar')),
                tools: rect(document.querySelector('.float.tools')),
                bodyScrollW: document.documentElement.scrollWidth,
                bodyScrollH: document.documentElement.scrollHeight,
              };
            }"""
        )

    def test_responsive_1280x720_1366x768_1920x1080_panels_scale_and_settings_modal(self):
        import uvicorn
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / 'font_presets.json'
            key_file = root / 'gemini_api_key.txt'
            img_path = root / '01.png'
            Image.new('RGB', (600, 900), 'white').save(img_path)
            b = Bubble(box=[80, 120, 320, 240], text='Hello!', translation='', score=0.96)

            clean_env = {k: v for k, v in os.environ.items() if k not in ('GEMINI_API_KEY', 'GOOGLE_API_KEY')}
            with patch.dict(os.environ, clean_env, clear=True), \
                 patch.object(studio, 'ROOT', root / 'store'), \
                 patch.object(tl, 'presets_config_path', return_value=cfg), \
                 patch.object(studio, 'gemini_key_file_path', return_value=key_file), \
                 patch.object(gt, 'gemini_key_file_path', return_value=key_file), \
                 patch.object(gt, '_read_dotenv_key', return_value=''):
                studio.save('demo', 'DemoEp', [Page(str(img_path), [b])], {})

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
                        url = f'http://127.0.0.1:{sock.getsockname()[1]}'

                        with sync_playwright() as pw:
                            browser = pw.chromium.launch()
                            context = browser.new_context(viewport={'width': 1920, 'height': 1080})
                            tab = context.new_page()
                            errors = []
                            tab.on('pageerror', lambda err: errors.append(str(err)))
                            tab.goto(url)
                            tab.wait_for_function("() => document.querySelectorAll('#presetSelect option').length >= 2")

                            # 1) 1920x1080 keeps exact original layout dimensions
                            m1080 = self._measure_layout(tab)
                            self.assertAlmostEqual(m1080['header']['height'], 44.0, delta=1.5)
                            self.assertAlmostEqual(m1080['left']['width'], 268.0, delta=2.0)
                            self.assertAlmostEqual(m1080['right']['width'], 320.0, delta=2.0)
                            self.assertLessEqual(m1080['headerOverflow'], 1)
                            self.assertGreaterEqual(m1080['topBar']['left'], m1080['article']['left'] - 1)
                            self.assertLessEqual(m1080['topBar']['right'], m1080['article']['right'] + 1)
                            self.assertGreaterEqual(m1080['tools']['left'], m1080['article']['left'] - 1)
                            self.assertLessEqual(m1080['tools']['right'], m1080['article']['right'] + 1)

                            # 2) 1366x768 compact laptop mode: no clipping, no overlap
                            tab.set_viewport_size({'width': 1366, 'height': 768})
                            tab.wait_for_timeout(120)
                            m768 = self._measure_layout(tab)
                            self.assertAlmostEqual(m768['header']['height'], 38.0, delta=1.5)
                            self.assertAlmostEqual(m768['left']['width'], 210.0, delta=2.0)
                            self.assertAlmostEqual(m768['right']['width'], 260.0, delta=2.0)
                            self.assertLessEqual(m768['headerOverflow'], 1)
                            self.assertGreaterEqual(m768['article']['width'], 880.0)
                            self.assertGreaterEqual(m768['tools']['left'], m768['article']['left'] - 1)
                            self.assertLessEqual(m768['tools']['right'], m768['article']['right'] + 1)
                            self.assertGreater(m768['tools']['top'], m768['topBar']['bottom'])

                            # 3) 1280x720 (1920x1080 @ 150% DPI): no overflow, no overlap
                            tab.set_viewport_size({'width': 1280, 'height': 720})
                            tab.wait_for_timeout(120)
                            m720 = self._measure_layout(tab)
                            self.assertAlmostEqual(m720['header']['height'], 38.0, delta=1.5)
                            self.assertAlmostEqual(m720['left']['width'], 210.0, delta=2.0)
                            self.assertAlmostEqual(m720['right']['width'], 260.0, delta=2.0)
                            self.assertLessEqual(m720['headerOverflow'], 1)
                            self.assertGreaterEqual(m720['article']['width'], 800.0)
                            self.assertGreaterEqual(m720['topBar']['left'], m720['article']['left'] - 1)
                            self.assertLessEqual(m720['topBar']['right'], m720['article']['right'] + 1)
                            self.assertGreaterEqual(m720['tools']['left'], m720['article']['left'] - 1)
                            self.assertLessEqual(m720['tools']['right'], m720['article']['right'] + 1)
                            self.assertGreater(m720['tools']['top'], m720['topBar']['bottom'])

                            # 4) Collapse Left & Right panels -> canvas expands to full 1280px & persists across reload
                            tab.locator('#railToggleLeft').click()
                            tab.locator('#railToggleRight').click()
                            tab.wait_for_timeout(80)
                            m_collapsed = self._measure_layout(tab)
                            self.assertTrue(m_collapsed['leftHidden'])
                            self.assertTrue(m_collapsed['rightHidden'])
                            self.assertGreaterEqual(m_collapsed['article']['width'], 1278.0)

                            tab.reload()
                            tab.wait_for_function("() => document.querySelectorAll('#presetSelect option').length >= 2")
                            m_reloaded = self._measure_layout(tab)
                            self.assertTrue(m_reloaded['leftHidden'])
                            self.assertTrue(m_reloaded['rightHidden'])

                            # Re-expand both panels
                            tab.locator('#toggleLeftBtn').click()
                            tab.locator('#toggleRightBtn').click()
                            tab.wait_for_timeout(80)
                            m_expanded = self._measure_layout(tab)
                            self.assertFalse(m_expanded['leftHidden'])
                            self.assertFalse(m_expanded['rightHidden'])

                            # 5) Settings Modal: UI Scale 85% -> persists across reload -> restore 100%
                            tab.locator('#settingsBtn').click()
                            tab.locator('#settingsGeminiKey').wait_for(state='visible')
                            tab.locator('[data-ui-scale-btn="85"]').click()
                            self.assertEqual(tab.evaluate("() => document.documentElement.dataset.uiScale"), '85')
                            tab.locator('#close').click()
                            tab.locator('#dialog').wait_for(state='hidden')

                            tab.reload()
                            tab.wait_for_function("() => document.querySelectorAll('#presetSelect option').length >= 2")
                            self.assertEqual(tab.evaluate("() => document.documentElement.dataset.uiScale"), '85')

                            # 6) Open Demo project & click Gemini without API Key -> friendly Thai warning modal + Settings button
                            tab.evaluate("() => localStorage.setItem('studio-project', 'demo')")
                            tab.reload()
                            tab.locator('#bid').wait_for(state='visible')
                            tab.locator('.t-gemini').click()
                            tab.locator('#openSettingsFromGeminiWarn').wait_for(state='visible')
                            tab.locator('#openSettingsFromGeminiWarn').click()
                            tab.locator('#settingsGeminiKey').wait_for(state='visible')

                            # 7) Save Gemini API Key in Settings modal -> masked badge -> reload -> delete
                            tab.locator('#settingsGeminiKey').fill('AIzaSyBrowserKey1234')
                            tab.locator('#saveGeminiKeyBtn').click()
                            tab.wait_for_function(
                                "() => document.getElementById('settingsGeminiStatus')?.textContent.includes('AIza••••••1234')"
                            )
                            self.assertEqual(key_file.read_text(encoding='utf-8'), 'AIzaSyBrowserKey1234')
                            self.assertNotIn('AIzaSyBrowserKey1234', tab.locator('#modal').text_content())

                            tab.locator('#deleteGeminiKeyBtn').click()
                            tab.wait_for_function(
                                "() => document.getElementById('settingsGeminiStatus')?.textContent.includes('ยังไม่ได้ตั้งค่า')"
                            )
                            self.assertFalse(key_file.exists())

                            # Restore 100% UI scale cleanly
                            tab.locator('[data-ui-scale-btn="100"]').click()
                            self.assertEqual(tab.evaluate("() => document.documentElement.dataset.uiScale"), '100')

                            self.assertEqual(errors, [])
                            context.close()
                            browser.close()
                    finally:
                        server.should_exit = True
                        thread.join(10)


if __name__ == '__main__':
    unittest.main()
