import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_friend_release as bfr
import photopea_export as ppa
import photoshop_export as pse
import web_api as studio
from manhwa_ocr import Bubble, Page
from text_layout import layout_text


def _wait_job(job_id: str, timeout: float = 30.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = studio.progress(job_id)
        if st.get('done'):
            return st
        time.sleep(0.05)
    raise TimeoutError(f'Export job {job_id} did not finish within {timeout}s')


class SinglePageExportAndShutdownUnitTests(unittest.TestCase):
    def test_contracts_for_single_page_export_and_clean_shutdown(self):
        root = Path(__file__).resolve().parent.parent
        js = (root / 'web' / 'studio.js').read_text(encoding='utf-8')
        for token in (
            'id="exportScope"',
            'เฉพาะหน้านี้ (หน้า ',
            'ทุกหน้าในโปรเจกต์',
            'scope:scopeVal',
            'page_index:curIdx',
            "exportCurrentPage:['ส่งออก PSD เฉพาะหน้านี้'",
        ):
            self.assertIn(token, js, f'Missing token in web/studio.js: {token}')

        api_src = (root / 'web_api.py').read_text(encoding='utf-8')
        for token in (
            "scope = str(d.get('scope') or 'all')",
            'def _shutdown_desktop_app(',
            'events.closed += _on_window_closed',
            'close_all_sessions()',
            'exit_fn=os._exit',
        ):
            self.assertIn(token, api_src, f'Missing token in web_api.py: {token}')

        ppa_src = (root / 'photopea_export.py').read_text(encoding='utf-8')
        for token in (
            'def close_all_sessions(',
            'def _terminate_process_tree(',
            'atexit.register(close_all_sessions)',
        ):
            self.assertIn(token, ppa_src, f'Missing token in photopea_export.py: {token}')

        for name, content in (
            ('START.bat', (root / 'START.bat').read_text(encoding='utf-8')),
            ('OPEN_APP_BAT', bfr.OPEN_APP_BAT),
        ):
            lines = [ln.strip().lower() for ln in content.splitlines() if ln.strip()]
            self.assertEqual(lines[-1], 'exit /b 0', f'{name} must end with exit /b 0 without unconditional pause')
            self.assertIn('if errorlevel 1 (', lines, f'{name} must guard pause with errorlevel 1')

    def test_export_scope_current_exports_only_selected_page_for_both_backends_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root_dir = Path(tmp) / 'studio_root'
            out_dir_cur = Path(tmp) / 'out_current'
            out_dir_ps = Path(tmp) / 'out_photoshop'
            out_dir_rt = Path(tmp) / 'out_roundtrip'
            out_dir_all = Path(tmp) / 'out_all'

            pages = []
            for idx in range(1, 4):
                im = Image.new('RGB', (320, 220), 'white')
                img_p = Path(tmp) / f'page_{idx:02}.png'
                im.save(img_p)
                b = Bubble(box=[20, 20, 280, 120], text=f'P{idx}', translation=f'หน้า {idx}', score=0.99)
                b.text_layer = layout_text(im, b)
                pg = Page(str(img_p), [b])
                if idx == 3:
                    pg.source_psd_path = str(Path(tmp) / 'episode05_p03.psd')
                pages.append(pg)

            exported_calls = []

            def fake_export_psd(image, page, destination, include_text=True, cancel=None, backend='photoshop', session=None):
                dest = Path(destination)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(b'8BPS_FAKE_PSD')
                exported_calls.append((backend, dest.name, page.bubbles[0].translation))
                return {'ok': True, 'backend': backend, 'text_layers': []}

            with patch.object(studio, 'ROOT', root_dir), \
                 patch.object(pse, 'export_psd', side_effect=fake_export_psd), \
                 patch.object(pse, 'PhotopeaSession', side_effect=lambda **kw: nullcontext(SimpleNamespace(close=lambda: None))), \
                 patch.object(studio.sounds, 'play', return_value=None):
                key = 'scope3p'
                studio.save(key, 'ThreePageProj', pages, {})

                # 1) Photopea scope="current" on Page 2 (index 1) -> ONLY 02.psd!
                exported_calls.clear()
                job1 = studio.export(key, {
                    'backend': 'photopea',
                    'format': 'psd',
                    'scope': 'current',
                    'page_index': 1,
                    'fx': True,
                    'destination': str(out_dir_cur),
                })
                st1 = _wait_job(job1)
                self.assertNotIn('error', st1)
                self.assertEqual(st1['value'], 100)
                self.assertEqual(st1['files'], ['02.psd'])
                self.assertIn('02.psd', st1['status'])
                self.assertEqual(sorted(p.name for p in out_dir_cur.glob('*.psd')), ['02.psd'])
                self.assertEqual(exported_calls, [('photopea', '02.psd', 'หน้า 2')])

                # 2) Photoshop scope="current" on Page 1 (index 0) -> ONLY 01.psd!
                exported_calls.clear()
                job2 = studio.export(key, {
                    'backend': 'photoshop',
                    'format': 'psd',
                    'scope': 'current',
                    'page_index': 0,
                    'fx': True,
                    'destination': str(out_dir_ps),
                })
                st2 = _wait_job(job2)
                self.assertNotIn('error', st2)
                self.assertEqual(st2['files'], ['01.psd'])
                self.assertEqual(sorted(p.name for p in out_dir_ps.glob('*.psd')), ['01.psd'])
                self.assertEqual(exported_calls, [('photoshop', '01.psd', 'หน้า 1')])

                # 3) Round-trip PSD page (Page 3, index 2) -> ONLY episode05_p03.psd!
                exported_calls.clear()
                job3 = studio.export(key, {
                    'backend': 'photopea',
                    'format': 'psd',
                    'scope': 'current',
                    'page_index': 2,
                    'fx': True,
                    'destination': str(out_dir_rt),
                })
                st3 = _wait_job(job3)
                self.assertNotIn('error', st3)
                self.assertEqual(st3['files'], ['episode05_p03.psd'])
                self.assertIn('episode05_p03.psd', st3['status'])
                self.assertEqual(sorted(p.name for p in out_dir_rt.glob('*.psd')), ['episode05_p03.psd'])

                # 4) scope="all" -> exports all 3 pages
                exported_calls.clear()
                job4 = studio.export(key, {
                    'backend': 'photopea',
                    'format': 'psd',
                    'scope': 'all',
                    'fx': True,
                    'destination': str(out_dir_all),
                })
                st4 = _wait_job(job4)
                self.assertNotIn('error', st4)
                self.assertEqual(st4['files'], ['01.psd', '02.psd', 'episode05_p03.psd'])
                self.assertEqual(len(exported_calls), 3)

                # 5) Invalid scope & out-of-range page_index rejected
                with self.assertRaises(ValueError):
                    studio.export(key, {'backend': 'photopea', 'format': 'psd', 'scope': 'bogus'})
                with self.assertRaises(ValueError):
                    studio.export(key, {'backend': 'photopea', 'format': 'psd', 'scope': 'current', 'page_index': 99})

    def test_photopea_close_all_sessions_kills_stray_driver_process_and_leaves_no_non_daemon_threads(self):
        # Launch a harmless dummy subprocess to simulate a lingering Playwright Node driver
        proc = subprocess.Popen(
            [sys.executable, '-c', 'import time; time.sleep(60)'],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        sess = ppa.PhotopeaSession()
        sess._driver_proc = proc
        # Simulate that session was started on a different worker thread
        sess._owner_thread_id = -1
        with ppa._SESSIONS_LOCK:
            ppa._ACTIVE_SESSIONS.add(sess)

        try:
            self.assertTrue(ppa._proc_is_alive(proc))
            closed = ppa.close_all_sessions()
            self.assertGreaterEqual(closed, 1)
            proc.wait(timeout=5)
            self.assertIsNotNone(proc.poll(), 'Stray driver subprocess must be terminated cleanly')
            with ppa._SESSIONS_LOCK:
                self.assertNotIn(sess, ppa._ACTIVE_SESSIONS)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)

    def test_shutdown_desktop_app_closes_sessions_stops_server_and_calls_exit_zero(self):
        events = []

        class _FakeServer:
            should_exit = False
            force_exit = False

        class _FakeThread:
            def is_alive(self):
                return True

            def join(self, timeout=None):
                events.append(('join', timeout))

        srv = _FakeServer()
        th = _FakeThread()

        studio._shutdown_desktop_app(
            server=srv,
            server_thread=th,
            close_sessions=lambda: events.append(('close_sessions', True)),
            exit_fn=lambda code: events.append(('exit', code)),
            join_timeout=0.5,
        )
        self.assertTrue(srv.should_exit)
        self.assertTrue(srv.force_exit)
        self.assertEqual(events, [
            ('close_sessions', True),
            ('join', 0.5),
            ('exit', 0),
        ])

    def test_main_hooks_window_closed_and_calls_os_exit_zero_after_webview_start(self):
        class _FakeEventSlot:
            def __init__(self):
                self.handlers = []

            def __iadd__(self, fn):
                self.handlers.append(fn)
                return self

        class _FakeWindow:
            def __init__(self):
                self.events = SimpleNamespace(closed=_FakeEventSlot())

        fake_win = _FakeWindow()
        exit_codes = []
        closed_sessions_calls = []

        class _FakeServer:
            def __init__(self, config):
                self.started = False
                self.should_exit = False
                self.force_exit = False

            def run(self, sockets=None):
                self.started = True
                while not self.should_exit:
                    time.sleep(0.01)

        def fake_start():
            # Simulate user clicking the window close button (X)
            for h in list(fake_win.events.closed.handlers):
                h()

        fake_webview = SimpleNamespace(
            create_window=lambda *a, **kw: fake_win,
            start=fake_start,
        )

        before_non_daemon = {t.ident for t in threading.enumerate() if not t.daemon}
        with patch.dict(sys.modules, {'webview': fake_webview}), \
             patch.object(studio.uvicorn, 'Server', _FakeServer), \
             patch.object(ppa, 'close_all_sessions', side_effect=lambda: closed_sessions_calls.append(1)), \
             patch.object(studio.os, '_exit', side_effect=lambda code: exit_codes.append(code)):
            studio.main()

        after_non_daemon = {t.ident for t in threading.enumerate() if not t.daemon}
        self.assertTrue(fake_win.events.closed.handlers, 'main() must register window.events.closed handler')
        self.assertGreaterEqual(len(closed_sessions_calls), 1, 'Photopea sessions must be closed on exit')
        self.assertEqual(exit_codes, [0], 'main() must terminate with os._exit(0) after desktop window closes')
        self.assertEqual(after_non_daemon - before_non_daemon, set(), 'No extra non-daemon threads may remain')

    @unittest.skipUnless(sys.platform == 'win32', 'Windows cmd.exe batch behavior test')
    def test_launcher_bat_does_not_pause_on_exit_zero_and_pauses_only_on_error(self):
        # Exercise the exact exit logic from START.bat and OPEN_APP_BAT in a real cmd.exe process.
        with tempfile.TemporaryDirectory() as tmp:
            ok_bat = Path(tmp) / 'ok_exit.bat'
            ok_bat.write_text(
                '@echo off\r\n'
                'cmd /c exit /b 0\r\n'
                'set "APP_EXIT=%ERRORLEVEL%"\r\n'
                'if errorlevel 1 (\r\n'
                '  pause\r\n'
                '  exit /b %APP_EXIT%\r\n'
                ')\r\n'
                'exit /b 0\r\n',
                encoding='utf-8',
            )
            res_ok = subprocess.run(
                ['cmd.exe', '/c', str(ok_bat)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(res_ok.returncode, 0)
            self.assertNotIn('press any key', (res_ok.stdout + res_ok.stderr).lower())

            err_bat = Path(tmp) / 'err_exit.bat'
            err_bat.write_text(
                '@echo off\r\n'
                'cmd /c exit /b 1\r\n'
                'set "APP_EXIT=%ERRORLEVEL%"\r\n'
                'if errorlevel 1 (\r\n'
                '  pause\r\n'
                '  exit /b %APP_EXIT%\r\n'
                ')\r\n'
                'exit /b 0\r\n',
                encoding='utf-8',
            )
            res_err = subprocess.run(
                ['cmd.exe', '/c', str(err_bat)],
                input='\r\n',
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(res_err.returncode, 1)


@unittest.skipUnless(os.getenv('TEST_STUDIO_BROWSER') == '1', 'requires Chromium and Photopea')
class SinglePageExportBrowserTests(unittest.TestCase):
    def test_browser_command_palette_and_modal_single_page_psd_export_and_clean_session_shutdown(self):
        import uvicorn
        from playwright.sync_api import sync_playwright
        from psd_tools import PSDImage

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / 'single_export_out'
            out_dir.mkdir(parents=True, exist_ok=True)
            with patch.object(studio, 'ROOT', Path(tmp) / 'studio'):
                pages = []
                for idx, bg in enumerate(('#f8fafc', '#fef3c7', '#e0f2fe'), 1):
                    im = Image.new('RGB', (420, 300), bg)
                    dr = ImageDraw.Draw(im)
                    dr.rounded_rectangle((30, 40, 390, 220), radius=16, fill='#ffffff', outline='#0f172a', width=3)
                    img_p = Path(tmp) / f'p{idx:02}.png'
                    im.save(img_p)
                    b = Bubble(box=[40, 50, 380, 210], text=f'SRC{idx}', translation=f'คำแปลหน้า {idx}', score=0.99)
                    b.text_layer = layout_text(im, b)
                    pages.append(Page(str(img_p), [b]))

                key = 'exp1p'
                studio.save(key, 'ThreePageBrowserProj', pages, {})

                with socket.socket() as sock:
                    sock.bind(('127.0.0.1', 0))
                    port = sock.getsockname()[1]
                    server = uvicorn.Server(uvicorn.Config(studio.app, log_level='warning'))
                    thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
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

                            page.goto(f'http://127.0.0.1:{port}/', wait_until='networkidle')
                            page.evaluate(
                                f"localStorage.clear();"
                                f"localStorage.setItem('studio-project', {json.dumps(key)});"
                                f"localStorage.setItem('studio-export-dir', {json.dumps(str(out_dir))});"
                            )
                            page.reload(wait_until='networkidle')
                            page.wait_for_selector('#pages button')

                            # Switch to Page 3 (index 2)
                            page.locator('#pages button').nth(2).click()
                            page.wait_for_timeout(120)

                            # Open Command Palette (Ctrl+K) and run "ส่งออก PSD เฉพาะหน้านี้"
                            page.keyboard.press('Control+k')
                            page.wait_for_selector('#modal input')
                            page.locator('#modal input').fill('ส่งออก PSD เฉพาะหน้านี้')
                            page.locator('.pal-item', has_text='ส่งออก PSD เฉพาะหน้านี้').click()
                            page.wait_for_selector('#exportScope')

                            scope_val = page.locator('#exportScope').input_value()
                            self.assertEqual(scope_val, 'current')
                            cur_opt_text = page.locator('#exportScope option[value="current"]').text_content()
                            self.assertIn('เฉพาะหน้านี้ (หน้า 3)', cur_opt_text)
                            self.assertEqual(page.locator('#format').input_value(), 'psd')

                            # Run real Photopea export for ONLY Page 3!
                            page.locator('#exportSubmitBtn').click()
                            page.wait_for_selector('#exportStatus.export-ok', timeout=120_000)
                            status_txt = page.locator('#exportStatus').text_content()
                            self.assertIn('03.psd', status_txt)

                            # Verify ONLY 03.psd was created (NOT 01.psd or 02.psd)!
                            psds = sorted(p.name for p in out_dir.glob('*.psd'))
                            self.assertEqual(psds, ['03.psd'], f'Expected only 03.psd, got {psds}')

                            psd = PSDImage.open(str(out_dir / '03.psd'))
                            type_layers = [l for l in psd.descendants() if l.kind == 'type']
                            self.assertEqual(len(type_layers), 1)
                            self.assertIn('คำแปลหน้า', type_layers[0].text)

                            # Verify PhotopeaSession cleaned up completely after export
                            with ppa._SESSIONS_LOCK:
                                self.assertEqual(len(ppa._ACTIVE_SESSIONS), 0, 'Active PhotopeaSession leaked after export!')

                            self.assertEqual(errors, [], f'Browser JS errors: {errors}')
                            browser.close()
                    finally:
                        server.should_exit = True
                        thread.join(timeout=5)


if __name__ == '__main__':
    unittest.main()
