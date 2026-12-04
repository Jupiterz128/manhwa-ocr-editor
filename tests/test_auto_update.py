import hashlib
import http.server
import json
import os
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import requests

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

import app_updater
import app_version
import build_friend_release as bfr
import web_api as studio


class _SilentHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        return


def _start_static_server(directory: Path):
    handler = lambda *args, **kwargs: _SilentHandler(*args, directory=str(directory), **kwargs)
    httpd = socketserver.TCPServer(('127.0.0.1', 0), handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    port = httpd.server_address[1]
    return httpd, thread, f'http://127.0.0.1:{port}'


class AppVersionTests(unittest.TestCase):
    def test_semver_comparison_and_prerelease(self):
        self.assertEqual(app_version.APP_VERSION, '5.0.0')
        self.assertTrue(app_version.is_newer_version('5.0.1', '5.0.0'))
        self.assertTrue(app_version.is_newer_version('v5.1.0', '5.0.9'))
        self.assertTrue(app_version.is_newer_version('6.0.0', '5.99.99'))
        self.assertTrue(app_version.is_newer_version('5.0.0', '4.99.99'))
        self.assertTrue(app_version.is_newer_version('5.0.1', '5.0.1-rc.1'))
        self.assertTrue(app_version.is_newer_version('5.0.1-rc.2', '5.0.1-rc.1'))
        self.assertTrue(app_version.is_newer_version('5.0.1-beta.1', '5.0.0'))

        self.assertFalse(app_version.is_newer_version('5.0.0', '5.0.0'))
        self.assertFalse(app_version.is_newer_version('5.0', '5.0.0'))
        self.assertFalse(app_version.is_newer_version('4.9.9', '5.0.0'))
        self.assertFalse(app_version.is_newer_version('5.0.0-alpha.1', '5.0.0'))
        self.assertFalse(app_version.is_newer_version('not-a-version', '5.0.0'))
        self.assertFalse(app_version.is_newer_version('', '5.0.0'))

    def test_manifest_url_resolution_priority(self):
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp)
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop('MANHWA_UPDATE_URL', None)
                self.assertEqual(app_version.resolve_update_manifest_url(app_dir), '')

                (app_dir / 'update_config.json').write_text(
                    json.dumps({'manifest_url': 'https://cdn.example.com/version.json'}),
                    encoding='utf-8',
                )
                self.assertEqual(
                    app_version.resolve_update_manifest_url(app_dir),
                    'https://cdn.example.com/version.json',
                )

            with patch.dict(
                os.environ,
                {'MANHWA_UPDATE_URL': 'https://env.example.com/version.json'},
                clear=False,
            ):
                self.assertEqual(
                    app_version.resolve_update_manifest_url(app_dir),
                    'https://env.example.com/version.json',
                )


class UpdateCheckSafetyTests(unittest.TestCase):
    def test_unconfigured_url_returns_safely_without_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            clean_env = {k: v for k, v in os.environ.items() if k != 'MANHWA_UPDATE_URL'}
            with patch.dict(os.environ, clean_env, clear=True):
                res = app_updater.check_for_update(app_dir=Path(tmp))
            self.assertTrue(res['ok'])
            self.assertFalse(res['configured'])
            self.assertFalse(res['has_update'])
            self.assertEqual(res['status'], 'unconfigured')
            self.assertEqual(res['current_version'], app_version.APP_VERSION)
            self.assertFalse(res['is_git_repo'])

    def test_offline_or_timeout_returns_safely_without_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(
                app_updater.requests,
                'get',
                side_effect=requests.ConnectionError('network down'),
            ):
                res = app_updater.check_for_update(
                    app_dir=Path(tmp),
                    manifest_url='https://example.invalid/version.json',
                )
            self.assertFalse(res['ok'])
            self.assertTrue(res['configured'])
            self.assertFalse(res['has_update'])
            self.assertEqual(res['status'], 'offline')
            self.assertTrue(res['message'])

    def test_check_against_local_http_manifest_up_to_date_and_newer(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            serve_dir = root / 'serve'
            serve_dir.mkdir()
            app_dir = root / 'app'
            app_dir.mkdir()

            manifest_file = serve_dir / 'version.json'
            fake_sha = 'a' * 64

            # 1) Same version -> up_to_date
            manifest_file.write_text(
                json.dumps({
                    'version': '4.0.0',
                    'download_url': 'https://example.com/ManhwaOCREditor_Update_4.0.0.zip',
                    'sha256': fake_sha,
                    'size_bytes': 512000,
                    'changelog': ['รุ่นพื้นฐาน'],
                }),
                encoding='utf-8',
            )
            httpd, thread, base_url = _start_static_server(serve_dir)
            try:
                res0 = app_updater.check_for_update(
                    app_dir=app_dir,
                    manifest_url=f'{base_url}/version.json',
                    current_version='4.0.0',
                )
                self.assertTrue(res0['ok'])
                self.assertFalse(res0['has_update'])
                self.assertEqual(res0['status'], 'up_to_date')

                # 2) Newer version -> update_available
                manifest_file.write_text(
                    json.dumps({
                        'version': '4.0.2',
                        'download_url': f'{base_url}/ManhwaOCREditor_Update_4.0.2.zip',
                        'sha256': fake_sha,
                        'size_bytes': 524288,
                        'changelog': ['ปรับปรุงความเร็ว OCR', 'แก้บั๊กจัดบรรทัด'],
                    }),
                    encoding='utf-8',
                )
                res1 = app_updater.check_for_update(
                    app_dir=app_dir,
                    manifest_url=f'{base_url}/version.json',
                    current_version='4.0.0',
                )
                self.assertTrue(res1['ok'])
                self.assertTrue(res1['has_update'])
                self.assertEqual(res1['status'], 'update_available')
                self.assertEqual(res1['latest_version'], '4.0.2')
                self.assertEqual(res1['size_mb'], 0.5)
                self.assertEqual(res1['changelog'], ['ปรับปรุงความเร็ว OCR', 'แก้บั๊กจัดบรรทัด'])
            finally:
                httpd.shutdown()
                httpd.server_close()
                thread.join(5)


class UpdateSecurityAndBackupTests(unittest.TestCase):
    def test_whitelist_rules_strictly_protect_venv_models_secrets_and_user_data(self):
        # Allowed code files
        for ok_path in (
            'app_version.py',
            'app_updater.py',
            'web_api.py',
            'manhwa_ocr.py',
            'photoshop_export.jsx',
            'requirements_friend.txt',
            'update_config.json',
            'web/index.html',
            'web/studio.css',
            'web/studio.js',
        ):
            self.assertTrue(app_updater.is_whitelisted_update_path(ok_path), f'Should allow {ok_path}')

        # Forbidden paths
        for bad_path in (
            '.venv/Scripts/python.exe',
            '.venv/Lib/site-packages/evil.py',
            'models/lama_large_512px.ckpt',
            'models/evil.py',
            'seg_models/bubble_type_v11/weights.onnx',
            'gemini_api_key.txt',
            '.env',
            '.env.local',
            'font_presets.json',
            'custom_fonts.json',
            'chapter01.mtp',
            'page01.psd',
            'studio.sqlite3',
            '.git/config',
            'tests/test_core.py',
            'cli_pipeline.py',
            'gdrive_sync.py',
            '../ManhwaOCREditor/font_presets.json',
            '../../AppData/Local/ManhwaOCREditor/studio4/db.sqlite3',
            'C:/Users/User/AppData/Local/ManhwaOCREditor/font_presets.json',
            'web/__pycache__/x.pyc',
            'web/evil.exe',
        ):
            self.assertFalse(app_updater.is_whitelisted_update_path(bad_path), f'Should block {bad_path}')

    def test_sha256_mismatch_aborts_immediately_without_extract_or_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            serve_dir = root / 'serve'
            serve_dir.mkdir()
            app_dir = root / 'app'
            app_dir.mkdir()
            (app_dir / 'app_version.py').write_text("APP_VERSION = '4.0.0'\n", encoding='utf-8')

            zip_path = serve_dir / 'ManhwaOCREditor_Update_4.0.1.zip'
            with zipfile.ZipFile(zip_path, 'w') as zf:
                zf.writestr('app_version.py', "APP_VERSION = '4.0.1'\n")

            httpd, thread, base_url = _start_static_server(serve_dir)
            try:
                manifest = {
                    'version': '4.0.1',
                    'download_url': f'{base_url}/{zip_path.name}',
                    'sha256': '0' * 64,  # deliberately wrong
                    'size_bytes': zip_path.stat().st_size,
                }
                with self.assertRaises(app_updater.UpdateError) as ctx:
                    app_updater.download_and_prepare_update(
                        manifest,
                        app_dir=app_dir,
                        current_version='4.0.0',
                        launch_helper=False,
                    )
                self.assertEqual(ctx.exception.code, 'SHA256_MISMATCH')
                self.assertFalse((app_dir / '.update_backup').exists())
                self.assertEqual((app_dir / 'app_version.py').read_text(encoding='utf-8'), "APP_VERSION = '4.0.0'\n")
            finally:
                httpd.shutdown()
                httpd.server_close()
                thread.join(5)

    def test_path_traversal_in_zip_aborts_immediately(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            serve_dir = root / 'serve'
            serve_dir.mkdir()
            app_dir = root / 'app'
            app_dir.mkdir()

            zip_path = serve_dir / 'ManhwaOCREditor_Update_4.0.1.zip'
            with zipfile.ZipFile(zip_path, 'w') as zf:
                zf.writestr('../ManhwaOCREditor/font_presets.json', '{"hacked": true}')
                zf.writestr('app_version.py', "APP_VERSION = '4.0.1'\n")
            sha = app_updater.compute_file_sha256(zip_path)

            httpd, thread, base_url = _start_static_server(serve_dir)
            try:
                manifest = {
                    'version': '4.0.1',
                    'download_url': f'{base_url}/{zip_path.name}',
                    'sha256': sha,
                    'size_bytes': zip_path.stat().st_size,
                }
                with self.assertRaises(app_updater.UpdateError) as ctx:
                    app_updater.download_and_prepare_update(
                        manifest,
                        app_dir=app_dir,
                        current_version='4.0.0',
                        launch_helper=False,
                    )
                self.assertEqual(ctx.exception.code, 'PATH_TRAVERSAL')
                self.assertFalse((root / 'ManhwaOCREditor').exists())
                self.assertFalse((app_dir / '.update_backup').exists())
            finally:
                httpd.shutdown()
                httpd.server_close()
                thread.join(5)

    def test_download_verify_whitelist_extract_backup_and_helper_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            serve_dir = root / 'serve'
            serve_dir.mkdir()
            app_dir = root / 'app'
            (app_dir / 'web').mkdir(parents=True)
            (app_dir / '.venv' / 'Scripts').mkdir(parents=True)
            (app_dir / 'models').mkdir(parents=True)
            (app_dir / 'seg_models' / 'bubble_type_v11').mkdir(parents=True)
            local_appdata_dir = root / 'LocalAppData' / 'ManhwaOCREditor'
            local_appdata_dir.mkdir(parents=True)

            # Existing code files
            (app_dir / 'app_version.py').write_text("APP_VERSION = '4.0.0'\n", encoding='utf-8')
            (app_dir / 'web' / 'studio.js').write_text('// old studio.js\n', encoding='utf-8')
            (app_dir / 'photoshop_export.jsx').write_text('// old jsx\n', encoding='utf-8')

            # Protected files that MUST remain untouched
            protected = {
                app_dir / '.venv' / 'Scripts' / 'python.exe': 'ORIGINAL_VENV_PY',
                app_dir / 'models' / 'lama_large_512px.ckpt': 'ORIGINAL_LAMA_MODEL',
                app_dir / 'seg_models' / 'bubble_type_v11' / 'weights.onnx': 'ORIGINAL_SEG_MODEL',
                app_dir / 'gemini_api_key.txt': 'AIzaSyKeepMyKeySafe',
                app_dir / 'font_presets.json': '{"custom":"keep"}',
                app_dir / 'my_work.mtp': 'USER_PROJECT_DATA',
                local_appdata_dir / 'font_presets.json': '{"appdata":"keep"}',
            }
            for p, content in protected.items():
                p.write_text(content, encoding='utf-8')

            # Build update ZIP containing BOTH valid whitelisted code files and forbidden files
            zip_path = serve_dir / 'ManhwaOCREditor_Update_4.0.1.zip'
            with zipfile.ZipFile(zip_path, 'w') as zf:
                zf.writestr('app_version.py', "APP_VERSION = '4.0.1'\n")
                zf.writestr('web/studio.js', '// new studio.js v4.0.1\n')
                zf.writestr('photoshop_export.jsx', '// new jsx v4.0.1\n')
                zf.writestr('requirements_friend.txt', 'Pillow>=10.4\n')
                zf.writestr('update_config.json', '{"manifest_url":"https://example.com/version.json"}\n')
                # Forbidden entries that must be strictly ignored
                zf.writestr('.venv/Scripts/python.exe', 'POISON_VENV')
                zf.writestr('models/lama_large_512px.ckpt', 'POISON_MODEL')
                zf.writestr('seg_models/bubble_type_v11/weights.onnx', 'POISON_SEG')
                zf.writestr('gemini_api_key.txt', 'POISON_KEY')
                zf.writestr('font_presets.json', 'POISON_FONT')
                zf.writestr('my_work.mtp', 'POISON_WORK')

            sha = app_updater.compute_file_sha256(zip_path)
            events = []
            httpd, thread, base_url = _start_static_server(serve_dir)
            try:
                manifest = {
                    'version': '4.0.1',
                    'download_url': f'{base_url}/{zip_path.name}',
                    'sha256': sha,
                    'size_bytes': zip_path.stat().st_size,
                }
                result = app_updater.download_and_prepare_update(
                    manifest,
                    app_dir=app_dir,
                    current_version='4.0.0',
                    progress_cb=lambda ev: events.append(dict(ev)),
                    launch_helper=False,
                )

                self.assertTrue(result['ok'])
                self.assertEqual(result['target_version'], '4.0.1')
                self.assertEqual(result['sha256'], sha)
                self.assertEqual(
                    set(result['extracted_files']),
                    {'app_version.py', 'web/studio.js', 'photoshop_export.jsx', 'requirements_friend.txt', 'update_config.json'},
                )
                self.assertIn('.venv/Scripts/python.exe', result['skipped_files'])
                self.assertIn('models/lama_large_512px.ckpt', result['skipped_files'])
                self.assertIn('seg_models/bubble_type_v11/weights.onnx', result['skipped_files'])
                self.assertIn('gemini_api_key.txt', result['skipped_files'])
                self.assertIn('font_presets.json', result['skipped_files'])
                self.assertIn('my_work.mtp', result['skipped_files'])

                # Verify staged folder has ONLY whitelisted files
                stage_dir = Path(result['stage_dir'])
                staged_rel = {p.relative_to(stage_dir).as_posix() for p in stage_dir.rglob('*') if p.is_file()}
                self.assertEqual(
                    staged_rel,
                    {'app_version.py', 'web/studio.js', 'photoshop_export.jsx', 'requirements_friend.txt', 'update_config.json'},
                )

                # Verify backup folder contains old code files and backup_meta.json
                backup_dir = Path(result['backup_dir'])
                self.assertTrue(backup_dir.is_dir())
                self.assertEqual((backup_dir / 'app_version.py').read_text(encoding='utf-8'), "APP_VERSION = '4.0.0'\n")
                self.assertEqual((backup_dir / 'web' / 'studio.js').read_text(encoding='utf-8'), '// old studio.js\n')
                self.assertTrue((backup_dir / 'backup_meta.json').is_file())

                # Verify apply_update.bat contents
                script_path = Path(result['script_path'])
                self.assertTrue(script_path.is_file())
                bat_text = script_path.read_text(encoding='utf-8')
                bat_low = bat_text.lower()
                self.assertIn('chcp 65001', bat_low)
                self.assertIn('กำลังปิดโปรแกรมเดิมและติดตั้งอัปเดต', bat_text)
                self.assertIn('xcopy', bat_low)
                self.assertIn('web_api.py', bat_text)
                self.assertIn('เปิดโปรแกรม.bat', bat_text)
                self.assertIn('get-process -id %wait_pid%', bat_low)
                self.assertIn('taskkill /pid %wait_pid% /t /f', bat_low)
                self.assertNotIn('find /i', bat_low)

                # Verify progress steps covered 0% -> 100%
                states = [e.get('state') for e in events if e.get('state')]
                self.assertIn('downloading', states)
                self.assertIn('verifying', states)
                self.assertIn('extracting', states)
                self.assertIn('backing_up', states)
                self.assertEqual(states[-1], 'restarting')
                self.assertEqual(events[-1]['progress'], 100)

                # Verify ZERO protected files were touched
                for p, expected_content in protected.items():
                    self.assertEqual(p.read_text(encoding='utf-8'), expected_content)
            finally:
                httpd.shutdown()
                httpd.server_close()
                thread.join(5)


class ApplyUpdateBatchExecutionTests(unittest.TestCase):
    def test_apply_update_bat_has_thai_status_timeout_and_taskkill_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app_dir = root / 'app'
            stage_dir = root / 'stage'
            app_dir.mkdir()
            stage_dir.mkdir()

            bat = app_updater._build_apply_update_bat(
                app_dir=app_dir,
                stage_dir=stage_dir,
                wait_pid=12345,
                python_exe=Path(sys.executable),
            )
            bat_low = bat.lower()
            self.assertIn('chcp 65001', bat_low)
            self.assertIn('กำลังปิดโปรแกรมเดิมและติดตั้งอัปเดต...', bat)
            self.assertIn('for /l %%i in (1,1,5) do (', bat_low)
            self.assertIn('get-process -id %wait_pid%', bat_low)
            self.assertIn('taskkill /pid %wait_pid% /t /f', bat_low)
            self.assertIn('stop-process -id %wait_pid% -force', bat_low)
            self.assertIn('เปิดโปรแกรม.bat', bat)
            self.assertNotIn('find /i', bat_low)
            self.assertNotIn('tasklist', bat_low)

    @unittest.skipUnless(os.name == 'nt', 'Windows batch execution test')
    def test_apply_update_bat_terminates_stubborn_dummy_process_without_hanging(self):
        with tempfile.TemporaryDirectory(prefix='manhwa-upd-stubborn-') as tmp:
            root = Path(tmp)
            app_dir = root / 'app'
            stage_dir = root / 'stage'
            app_dir.mkdir()
            stage_dir.mkdir()

            (app_dir / 'app_version.py').write_text("APP_VERSION = '4.0.0'\n", encoding='utf-8')
            (stage_dir / 'app_version.py').write_text("APP_VERSION = '4.0.9'\n", encoding='utf-8')

            restarted_marker = app_dir / 'restarted_ok.txt'
            (app_dir / 'เปิดโปรแกรม.bat').write_bytes(
                (
                    '@echo off\r\n'
                    'chcp 65001 >nul\r\n'
                    f'echo RESTARTED > "{restarted_marker}"\r\n'
                    'exit /b 0\r\n'
                ).encode('utf-8')
            )

            dummy = subprocess.Popen(
                [sys.executable, '-c', 'import time; time.sleep(60)'],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                script_path = root / 'apply_update.bat'
                bat_content = app_updater._build_apply_update_bat(
                    app_dir=app_dir,
                    stage_dir=stage_dir,
                    wait_pid=dummy.pid,
                    python_exe=Path(sys.executable),
                )
                script_path.write_bytes(bat_content.encode('utf-8'))

                t0 = time.monotonic()
                proc = subprocess.run(
                    ['cmd.exe', '/c', str(script_path)],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding='utf-8',
                    errors='replace',
                    timeout=20,
                )
                elapsed = time.monotonic() - t0

                self.assertEqual(proc.returncode, 0, msg=f'stderr={proc.stderr!r} stdout={proc.stdout!r}')
                self.assertIn('กำลังปิดโปรแกรมเดิมและติดตั้งอัปเดต...', proc.stdout)
                self.assertGreaterEqual(elapsed, 4.0)
                self.assertLess(elapsed, 18.0)

                # Dummy process MUST have been force-terminated
                dummy.wait(timeout=5)
                self.assertIsNotNone(dummy.poll())

                # Staged files copied over and stage cleaned up
                self.assertEqual((app_dir / 'app_version.py').read_text(encoding='utf-8'), "APP_VERSION = '4.0.9'\n")
                self.assertFalse(stage_dir.exists())
                self.assertFalse(script_path.exists())

                # เปิดโปรแกรม.bat launched automatically
                for _ in range(40):
                    if restarted_marker.is_file():
                        break
                    time.sleep(0.1)
                self.assertTrue(restarted_marker.is_file(), 'เปิดโปรแกรม.bat was not launched after update')
            finally:
                if dummy.poll() is None:
                    dummy.kill()
                    dummy.wait(timeout=5)

    @unittest.skipUnless(os.name == 'nt', 'Windows batch execution test')
    def test_apply_update_bat_fast_path_when_dummy_process_exits_quickly(self):
        with tempfile.TemporaryDirectory(prefix='manhwa-upd-fast-') as tmp:
            root = Path(tmp)
            app_dir = root / 'app'
            stage_dir = root / 'stage'
            app_dir.mkdir()
            stage_dir.mkdir()

            (app_dir / 'app_version.py').write_text("APP_VERSION = '4.0.0'\n", encoding='utf-8')
            (stage_dir / 'app_version.py').write_text("APP_VERSION = '4.0.8'\n", encoding='utf-8')

            restarted_marker = app_dir / 'restarted_fast.txt'
            (app_dir / 'เปิดโปรแกรม.bat').write_bytes(
                (
                    '@echo off\r\n'
                    'chcp 65001 >nul\r\n'
                    f'echo FAST_OK > "{restarted_marker}"\r\n'
                    'exit /b 0\r\n'
                ).encode('utf-8')
            )

            dummy = subprocess.Popen(
                [sys.executable, '-c', 'import time; time.sleep(0.3)'],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                script_path = root / 'apply_update.bat'
                bat_content = app_updater._build_apply_update_bat(
                    app_dir=app_dir,
                    stage_dir=stage_dir,
                    wait_pid=dummy.pid,
                    python_exe=Path(sys.executable),
                )
                script_path.write_bytes(bat_content.encode('utf-8'))

                t0 = time.monotonic()
                proc = subprocess.run(
                    ['cmd.exe', '/c', str(script_path)],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding='utf-8',
                    errors='replace',
                    timeout=15,
                )
                elapsed = time.monotonic() - t0

                self.assertEqual(proc.returncode, 0, msg=f'stderr={proc.stderr!r} stdout={proc.stdout!r}')
                self.assertLess(elapsed, 6.0)
                self.assertEqual((app_dir / 'app_version.py').read_text(encoding='utf-8'), "APP_VERSION = '4.0.8'\n")
                for _ in range(40):
                    if restarted_marker.is_file():
                        break
                    time.sleep(0.1)
                self.assertTrue(restarted_marker.is_file())
            finally:
                if dummy.poll() is None:
                    dummy.kill()
                    dummy.wait(timeout=5)

    def test_web_api_schedule_graceful_shutdown_closes_window_and_calls_os_exit(self):
        destroyed = threading.Event()
        exited = threading.Event()
        exit_codes = []

        class _FakeWindow:
            def destroy(self):
                destroyed.set()

        class _FakeServer:
            should_exit = False

        fake_win = _FakeWindow()
        fake_srv = _FakeServer()

        def _fake_os_exit(code):
            exit_codes.append(code)
            exited.set()

        with patch.object(studio, 'main_window', fake_win), \
             patch.object(studio, '_active_server', fake_srv), \
             patch.object(studio.os, '_exit', side_effect=_fake_os_exit):
            studio._schedule_graceful_shutdown_for_update(window_delay=0.0, exit_delay=0.05)
            self.assertTrue(destroyed.wait(timeout=2.0), 'pywebview window.destroy() was not called')
            self.assertTrue(exited.wait(timeout=2.0), 'os._exit(0) timer did not fire')
            self.assertTrue(fake_srv.should_exit)
            self.assertEqual(exit_codes, [0])

    def test_web_api_schedule_graceful_shutdown_forces_exit_even_if_window_destroy_hangs(self):
        release_destroy = threading.Event()
        exited = threading.Event()
        exit_codes = []

        class _HungWindow:
            def destroy(self):
                release_destroy.wait(timeout=3.0)

        def _fake_os_exit(code):
            exit_codes.append(code)
            exited.set()

        with patch.object(studio, 'main_window', _HungWindow()), \
             patch.object(studio, '_active_server', None), \
             patch.object(studio.os, '_exit', side_effect=_fake_os_exit):
            studio._schedule_graceful_shutdown_for_update(window_delay=0.0, exit_delay=0.05)
            try:
                self.assertTrue(exited.wait(timeout=1.5), 'os._exit(0) must still fire if win.destroy() hangs')
                self.assertEqual(exit_codes, [0])
            finally:
                release_destroy.set()


class GitRepoGuardTests(unittest.TestCase):
    def test_dev_git_repo_guard_blocks_overwrite(self):
        # Actual dev repo D:\ManhwaOCR has .git
        self.assertTrue(app_updater.is_git_repo(REPO_ROOT))

        clean_env = {k: v for k, v in os.environ.items() if k != 'MANHWA_UPDATE_URL'}
        with patch.dict(os.environ, clean_env, clear=True):
            chk = app_updater.check_for_update(app_dir=REPO_ROOT)
        self.assertTrue(chk['is_git_repo'])

        with self.assertRaises(app_updater.UpdateError) as ctx:
            app_updater.download_and_prepare_update(
                {
                    'version': '5.0.9',
                    'download_url': 'https://example.com/ManhwaOCREditor_Update_5.0.9.zip',
                    'sha256': 'b' * 64,
                    'size_bytes': 1024,
                },
                app_dir=REPO_ROOT,
                launch_helper=False,
            )
        self.assertEqual(ctx.exception.code, 'DEV_GIT_REPO')

        # API POST /api/update/apply also blocks with 400 DEV_GIT_REPO
        resp = studio.api_update_apply({})
        self.assertEqual(resp.status_code, 400)
        payload = json.loads(resp.body.decode('utf-8'))
        self.assertEqual(payload['code'], 'DEV_GIT_REPO')


class ReleaseBuilderUpdateArtifactsTests(unittest.TestCase):
    def test_build_friend_release_creates_friend_zip_update_zip_and_version_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / 'dist'
            friend_zip = out_dir / 'ManhwaOCREditor_Friend.zip'
            manifest_url = 'https://cdn.example.com/manhwa/version.json'
            changelog = ['เพิ่มระบบอัปเดตเฉพาะไฟล์โค้ด', 'ปรับปรุงปุ่มแจ้งเตือนมุมบนขวา']

            report = bfr.build_friend_release(
                output_zip=friend_zip,
                version='5.0.1',
                changelog=changelog,
                manifest_url=manifest_url,
            )

            update_zip = out_dir / 'ManhwaOCREditor_Update_5.0.1.zip'
            version_json = out_dir / 'version.json'

            self.assertTrue(friend_zip.is_file())
            self.assertTrue(update_zip.is_file())
            self.assertTrue(version_json.is_file())

            # 1) Friend ZIP embeds update_config.json and stamped app_version.py
            with zipfile.ZipFile(friend_zip, 'r') as zf:
                f_names = set(zf.namelist())
                self.assertIn('update_config.json', f_names)
                self.assertIn('app_version.py', f_names)
                self.assertIn('app_updater.py', f_names)
                cfg = json.loads(zf.read('update_config.json').decode('utf-8'))
                self.assertEqual(cfg['manifest_url'], manifest_url)
                self.assertIn("APP_VERSION = '5.0.1'", zf.read('app_version.py').decode('utf-8'))

            # 2) Update ZIP is lightweight code-only (~0.3-0.8 MB) and 100% whitelisted
            self.assertLess(report['update_size_mb'], 2.0)
            with zipfile.ZipFile(update_zip, 'r') as uzf:
                u_names = sorted(uzf.namelist())
                for name in u_names:
                    self.assertTrue(
                        app_updater.is_whitelisted_update_path(name),
                        f'Update ZIP contains non-whitelisted entry: {name}',
                    )
                self.assertIn("APP_VERSION = '5.0.1'", uzf.read('app_version.py').decode('utf-8'))
                # Heavy assets and installer .bat must NOT be inside code-only update ZIP
                self.assertFalse(any(n.startswith('assets/') for n in u_names))
                self.assertFalse(any(n.endswith('.bat') for n in u_names))

            # 3) version.json matches exact sha256, size_bytes, download_url, changelog
            manifest = json.loads(version_json.read_text(encoding='utf-8'))
            actual_sha = hashlib.sha256(update_zip.read_bytes()).hexdigest().lower()
            self.assertEqual(manifest['version'], '5.0.1')
            self.assertEqual(
                manifest['download_url'],
                'https://cdn.example.com/manhwa/ManhwaOCREditor_Update_5.0.1.zip',
            )
            self.assertEqual(manifest['sha256'], actual_sha)
            self.assertEqual(manifest['size_bytes'], update_zip.stat().st_size)
            self.assertEqual(manifest['changelog'], changelog)

            # Ensure working tree app_version.py was NOT mutated
            self.assertEqual(app_version.APP_VERSION, '5.0.0')


class DiscordReleaseWebhookTests(unittest.TestCase):
    def test_webhook_url_resolution_precedence_flag_env_and_local_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            local_app = Path(tmp)
            cfg_file = local_app / 'ManhwaOCREditor' / 'discord_release_webhook.txt'
            cfg_file.parent.mkdir(parents=True, exist_ok=True)
            cfg_file.write_bytes(
                b'\xef\xbb\xbf# private webhook\nhttps://discord.com/api/webhooks/file/token\n'
            )

            base_env = {
                k: v for k, v in os.environ.items()
                if k not in ('DISCORD_RELEASE_WEBHOOK_URL', 'DISCORD_WEBHOOK_URL', 'LOCALAPPDATA')
            }
            base_env['LOCALAPPDATA'] = str(local_app)

            # 3) Local file fallback
            with patch.dict(os.environ, base_env, clear=True):
                self.assertEqual(
                    bfr.resolve_discord_webhook_url(),
                    'https://discord.com/api/webhooks/file/token',
                )

            # 2b) DISCORD_WEBHOOK_URL overrides local file
            env_generic = dict(base_env, DISCORD_WEBHOOK_URL='https://discord.com/api/webhooks/env2/token')
            with patch.dict(os.environ, env_generic, clear=True):
                self.assertEqual(
                    bfr.resolve_discord_webhook_url(),
                    'https://discord.com/api/webhooks/env2/token',
                )

            # 2a) DISCORD_RELEASE_WEBHOOK_URL overrides DISCORD_WEBHOOK_URL
            env_release = dict(
                env_generic,
                DISCORD_RELEASE_WEBHOOK_URL='https://discord.com/api/webhooks/env1/token',
            )
            with patch.dict(os.environ, env_release, clear=True):
                self.assertEqual(
                    bfr.resolve_discord_webhook_url(),
                    'https://discord.com/api/webhooks/env1/token',
                )
                # 1) Explicit --discord-webhook flag overrides everything
                self.assertEqual(
                    bfr.resolve_discord_webhook_url('https://discord.com/api/webhooks/flag/token'),
                    'https://discord.com/api/webhooks/flag/token',
                )

    def test_build_release_discord_payload_emerald_thai_embed_and_pipe_multiline_changelog(self):
        payload = bfr.build_release_discord_payload(
            version='5.1.0',
            changelog='แก้บั๊ก Export PSD ไฟล์ใหญ่ | เพิ่มแจ้งเตือน Discord\nปรับความเร็วหน้ายาว',
            size_bytes=int(round(0.31 * 1024 * 1024)),
            manifest_url='https://github.com/Jupiterz128/manhwa-ocr-releases/releases/latest/download/version.json',
        )
        self.assertIn('embeds', payload)
        self.assertEqual(len(payload['embeds']), 1)
        embed = payload['embeds'][0]
        self.assertEqual(embed['color'], 0x10B981)
        self.assertEqual(embed['title'], '🚀 อัปเดตใหม่ Manhwa OCR Editor v5.1.0')
        self.assertEqual(
            embed['description'],
            '• แก้บั๊ก Export PSD ไฟล์ใหญ่\n• เพิ่มแจ้งเตือน Discord\n• ปรับความเร็วหน้ายาว',
        )
        fields = {f['name']: f['value'] for f in embed['fields']}
        self.assertEqual(fields['📦 ขนาดไฟล์อัปเดต'], '0.31 MB')
        self.assertEqual(
            fields['⚡ วิธีอัปเดต'],
            'เปิดโปรแกรม Manhwa OCR Editor → กดปุ่มสีเขียว ↑ อัปเดต v5.1.0 มุมบนขวาได้เลย!',
        )
        self.assertEqual(
            fields['🔗 หน้า Release'],
            'https://github.com/Jupiterz128/manhwa-ocr-releases/releases/tag/v5.1.0',
        )

    def test_send_release_discord_notice_mock_http_and_notify_only_cli(self):
        captured = {}

        class _FakeResp:
            status = 204

            def read(self):
                return b''

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def _fake_urlopen(req, timeout=15.0):
            captured['url'] = req.full_url
            captured['method'] = req.get_method()
            captured['headers'] = dict(req.header_items())
            captured['body'] = json.loads(req.data.decode('utf-8'))
            captured['timeout'] = timeout
            return _FakeResp()

        with patch.object(bfr, 'urlopen', side_effect=_fake_urlopen):
            res = bfr.send_release_discord_notice(
                version='5.2.0',
                changelog=['เพิ่มระบบแบ่ง Chunk 8 MB', 'รองรับ PSD ขนาดใหญ่'],
                size_bytes=325058,
                repo='Jupiterz128/manhwa-ocr-releases',
                webhook_url='https://discord.com/api/webhooks/123/abc',
            )
        self.assertTrue(res['sent'])
        self.assertFalse(res['skipped'])
        self.assertEqual(res['status_code'], 204)
        self.assertEqual(captured['url'], 'https://discord.com/api/webhooks/123/abc')
        self.assertEqual(captured['method'], 'POST')
        self.assertEqual(captured['body']['embeds'][0]['color'], 0x10B981)
        self.assertIn('v5.2.0', captured['body']['embeds'][0]['title'])

        # Also test CLI --notify-only reading dist/version.json without rebuilding ZIPs
        captured.clear()
        with tempfile.TemporaryDirectory() as tmp:
            dist = Path(tmp) / 'dist'
            dist.mkdir()
            (dist / 'version.json').write_text(
                json.dumps({
                    'version': '5.2.1',
                    'download_url': 'https://github.com/Jupiterz128/manhwa-ocr-releases/releases/download/v5.2.1/ManhwaOCREditor_Update_5.2.1.zip',
                    'sha256': 'a' * 64,
                    'size_bytes': 330000,
                    'changelog': ['รายการจาก manifest'],
                }, ensure_ascii=False),
                encoding='utf-8',
            )
            with patch.object(bfr, 'urlopen', side_effect=_fake_urlopen), \
                 patch.object(bfr, 'build_friend_release', side_effect=AssertionError('Must not rebuild in --notify-only')):
                rc = bfr.main([
                    '--notify-only',
                    '--output', str(dist / 'ManhwaOCREditor_Friend.zip'),
                    '--discord-webhook', 'https://discord.com/api/webhooks/999/xyz',
                ])
            self.assertEqual(rc, 0)
            self.assertEqual(captured['url'], 'https://discord.com/api/webhooks/999/xyz')
            emb = captured['body']['embeds'][0]
            self.assertEqual(emb['title'], '🚀 อัปเดตใหม่ Manhwa OCR Editor v5.2.1')
            self.assertIn('รายการจาก manifest', emb['description'])
            fields = {f['name']: f['value'] for f in emb['fields']}
            self.assertEqual(fields['📦 ขนาดไฟล์อัปเดต'], '0.31 MB')
            self.assertEqual(
                fields['🔗 หน้า Release'],
                'https://github.com/Jupiterz128/manhwa-ocr-releases/releases/tag/v5.2.1',
            )

    def test_send_release_discord_notice_missing_webhook_skips_safely_without_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            clean_env = {
                k: v for k, v in os.environ.items()
                if k not in ('DISCORD_RELEASE_WEBHOOK_URL', 'DISCORD_WEBHOOK_URL', 'LOCALAPPDATA')
            }
            clean_env['LOCALAPPDATA'] = tmp
            with patch.dict(os.environ, clean_env, clear=True), \
                 patch.object(bfr, 'urlopen', side_effect=AssertionError('Must not call HTTP when webhook missing')):
                res = bfr.send_release_discord_notice(
                    version='5.3.0',
                    changelog='ทดสอบไม่มี webhook',
                    size_bytes=320000,
                )
                self.assertFalse(res['sent'])
                self.assertTrue(res['skipped'])
                self.assertEqual(res['reason'], 'missing_webhook_url')

                rc = bfr.main(['--notify-only', '--output', str(Path(tmp) / 'dist' / 'ManhwaOCREditor_Friend.zip'), '--version', '5.3.0'])
                self.assertEqual(rc, 0)

    def test_release_friend_bat_is_pure_ascii_no_bom_and_prompts_discord_after_publish(self):
        bat_path = REPO_ROOT / 'release_friend.bat'
        self.assertTrue(bat_path.is_file())
        raw = bat_path.read_bytes()
        self.assertFalse(raw.startswith(b'\xef\xbb\xbf'), 'release_friend.bat must be UTF-8 without BOM')
        self.assertTrue(all(b < 128 for b in raw), 'release_friend.bat must be Pure ASCII')
        text = raw.decode('ascii')
        self.assertIn("After clicking 'Publish release' on GitHub, press [Y] to send Discord notification (or [N] to skip)", text)
        self.assertIn('--notify-only', text)


@unittest.skipUnless(os.environ.get('TEST_STUDIO_BROWSER') == '1', 'opt-in Chromium browser test')
class AutoUpdateBrowserTests(unittest.TestCase):
    def _measure_header(self, tab):
        return tab.evaluate(
            """() => {
              const header = document.querySelector('header');
              const rect = el => {
                if (!el) return null;
                const r = el.getBoundingClientRect();
                return {left: r.left, right: r.right, top: r.top, bottom: r.bottom, width: r.width, height: r.height};
              };
              const badge = document.getElementById('updateBadgeBtn');
              const settings = document.getElementById('settingsBtn');
              return {
                vw: window.innerWidth,
                vh: window.innerHeight,
                header: rect(header),
                headerOverflow: header.scrollWidth - header.clientWidth,
                badgeHidden: badge.hidden,
                badgeRect: rect(badge),
                settingsRect: rect(settings),
                badgeText: (badge.textContent || '').trim(),
              };
            }"""
        )

    def test_update_badge_hidden_when_latest_shown_when_newer_modal_settings_and_responsive(self):
        import uvicorn
        from playwright.sync_api import sync_playwright

        state = {
            'check_resp': {
                'ok': True,
                'configured': True,
                'has_update': False,
                'update_available': False,
                'current_version': '4.0.0',
                'latest_version': '4.0.0',
                'download_url': '',
                'sha256': '',
                'size_bytes': 0,
                'size_mb': 0.0,
                'changelog': [],
                'is_git_repo': False,
                'status': 'up_to_date',
                'message': 'คุณกำลังใช้เวอร์ชันล่าสุดแล้ว (v4.0.0)',
            },
            'status_seq': [
                {'state': 'downloading', 'step': 'download', 'progress': 35, 'message': 'กำลังดาวน์โหลดอัปเดต v4.0.2 (50%)…', 'restarting': False, 'error': ''},
                {'state': 'verifying', 'step': 'verify', 'progress': 78, 'message': 'กำลังตรวจสอบความถูกต้องของไฟล์ (SHA-256)…', 'restarting': False, 'error': ''},
                {'state': 'backing_up', 'step': 'backup', 'progress': 92, 'message': 'กำลังสำรองไฟล์โค้ดเดิมไว้ใน .update_backup/…', 'restarting': False, 'error': ''},
                {'state': 'restarting', 'step': 'restart', 'progress': 100, 'message': 'อัปเดตพร้อมแล้ว — กำลังรีสตาร์ทเป็น v4.0.2…', 'restarting': True, 'error': ''},
            ],
            'status_idx': 0,
        }

        def fake_check():
            return dict(state['check_resp'])

        def fake_start_apply(**kwargs):
            state['status_idx'] = 0
            return {'started': True, 'already_running': False, 'status': state['status_seq'][0]}

        def fake_status():
            idx = min(state['status_idx'], len(state['status_seq']) - 1)
            state['status_idx'] += 1
            return dict(state['status_seq'][idx])

        with patch.object(app_updater.updater, 'check', side_effect=fake_check), \
             patch.object(app_updater.updater, 'start_apply', side_effect=fake_start_apply), \
             patch.object(app_updater.updater, 'status', side_effect=fake_status):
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

                        # Wait past the 1.5s non-blocking startup check
                        tab.wait_for_timeout(1800)

                        # 1) Up-to-date: top-bar update pill MUST stay hidden
                        m0 = self._measure_header(tab)
                        self.assertTrue(m0['badgeHidden'])
                        self.assertLessEqual(m0['headerOverflow'], 1)

                        # 2) Settings Section 3: shows current version & up-to-date status
                        tab.locator('#settingsBtn').click()
                        tab.locator('#settingsAppVersion').wait_for(state='visible')
                        self.assertIn('v4.0.0', tab.locator('#settingsAppVersion').text_content())
                        self.assertIn('เป็นรุ่นล่าสุดแล้ว', tab.locator('#settingsUpdateStatus').text_content())
                        self.assertTrue(tab.locator('#openUpdateModalFromSettingsBtn').is_hidden())

                        # 3) Switch server response to newer version v4.0.2 and click "เช็คอัปเดตตอนนี้"
                        state['check_resp'] = {
                            'ok': True,
                            'configured': True,
                            'has_update': True,
                            'update_available': True,
                            'current_version': '4.0.0',
                            'latest_version': '4.0.2',
                            'download_url': 'https://cdn.example.com/ManhwaOCREditor_Update_4.0.2.zip',
                            'sha256': 'c' * 64,
                            'size_bytes': 503316,
                            'size_mb': 0.48,
                            'changelog': ['เพิ่มระบบแจ้งเตือนและอัปเดตเฉพาะไฟล์โค้ด', 'แก้ปัญหาหน้าต่างไม่พอดีจอโน้ตบุ๊ก'],
                            'is_git_repo': False,
                            'status': 'update_available',
                            'message': 'พบเวอร์ชันใหม่ v4.0.2',
                        }
                        tab.locator('#checkUpdateNowBtn').click()
                        tab.wait_for_function(
                            "() => document.getElementById('settingsUpdateStatus')?.textContent.includes('v4.0.2')"
                        )
                        self.assertTrue(tab.locator('#openUpdateModalFromSettingsBtn').is_visible())

                        # Close settings and verify top-bar pill is visible right next to ⚙ at 1920x1080 & 1280x720
                        tab.locator('#close').click()
                        tab.locator('#dialog').wait_for(state='hidden')

                        for vw, vh in ((1920, 1080), (1366, 768), (1280, 720)):
                            tab.set_viewport_size({'width': vw, 'height': vh})
                            tab.wait_for_timeout(120)
                            m = self._measure_header(tab)
                            self.assertFalse(m['badgeHidden'], f'Badge should be visible at {vw}x{vh}')
                            self.assertIn('↑ อัปเดต v4.0.2', m['badgeText'])
                            self.assertLessEqual(
                                m['headerOverflow'],
                                1,
                                f'Header overflowed at {vw}x{vh} with update badge visible (overflow={m["headerOverflow"]})',
                            )
                            self.assertLessEqual(
                                m['badgeRect']['right'],
                                m['settingsRect']['left'] + 2,
                                f'Update pill should sit right next to ⚙ Settings button at {vw}x{vh}',
                            )
                            self.assertLessEqual(m['badgeRect']['right'], vw)

                        # 4) Open Update Modal by clicking top-bar pill -> verify changelog, safety note, progress
                        tab.locator('#updateBadgeBtn').click()
                        tab.locator('#updateVersionTransition').wait_for(state='visible')
                        self.assertEqual(tab.locator('#updateVersionTransition').text_content(), 'v4.0.0 → v4.0.2')
                        self.assertIn('0.48 MB', tab.locator('#updateSizeBadge').text_content())
                        modal_text = tab.locator('#modal').text_content()
                        self.assertIn('เพิ่มระบบแจ้งเตือนและอัปเดตเฉพาะไฟล์โค้ด', modal_text)
                        self.assertIn('โหลดทับเฉพาะไฟล์โค้ด ไม่ลบโมเดล AI, ฟอนต์โปรไฟล์ และงานเก่า', modal_text)
                        self.assertTrue(tab.locator('#updateApplyBtn').is_enabled())

                        # Test "ไว้ทีหลัง" closes modal cleanly
                        tab.locator('#updateLaterBtn').click()
                        tab.locator('#dialog').wait_for(state='hidden')

                        # 5) Re-open from Settings ("ดูรายละเอียด & อัปเดต") and click "อัปเดตและรีสตาร์ทเลย"
                        tab.locator('#settingsBtn').click()
                        tab.locator('#openUpdateModalFromSettingsBtn').click()
                        tab.locator('#updateApplyBtn').click()
                        tab.wait_for_function(
                            "() => Number(document.getElementById('updateProgressBar')?.value) === 100",
                            timeout=5000,
                        )
                        self.assertIn('กำลังปิดและเปิดโปรแกรมใหม่', tab.locator('#updateProgressText').text_content())

                        self.assertEqual(errors, [])
                        context.close()
                        browser.close()
                finally:
                    server.should_exit = True
                    thread.join(10)


if __name__ == '__main__':
    unittest.main()
