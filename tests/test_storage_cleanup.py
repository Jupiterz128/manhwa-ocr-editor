"""Storage stats & safe cleanup + SQLite VACUUM tests (Unit + Chromium)."""
import os
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import manhwa_ocr as core
import web_api as studio


def _set_tree_mtime(folder: Path, ts: float):
    for p in list(folder.rglob('*')) + [folder]:
        try:
            os.utime(p, (ts, ts))
        except OSError:
            pass


def _make_sample_page(img_path: Path, text: str = 'hello', pad_kb: int = 0) -> core.Page:
    im = Image.new('RGB', (320, 240), (245, 246, 250))
    im.save(img_path)
    extra = ('X' * (pad_kb * 1024)) if pad_kb > 0 else ''
    b = core.Bubble(box=[20, 20, 280, 120], text=text, translation=text + extra, score=0.98)
    return core.Page(path=str(img_path), bubbles=[b], processed=True)


class StorageCleanupUnitTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.data_dir = self.tmp / 'ManhwaOCREditor'
        self.studio_root = self.data_dir / 'studio4'
        self.studio_root.mkdir(parents=True, exist_ok=True)
        self.user_src_dir = self.tmp / 'user_originals'
        self.user_src_dir.mkdir(parents=True, exist_ok=True)
        # Protected user files outside studio4
        self.style_lib = self.data_dir / 'style_library.json'
        self.style_lib.write_text('{"folders":[{"id":"f1","name":"KeepMe","styles":[],"swatches":[]}]}', encoding='utf-8')
        self.lib_assets = self.data_dir / 'library_assets'
        self.lib_assets.mkdir(parents=True, exist_ok=True)
        self.credit_file = self.lib_assets / 'credit.png'
        self.credit_file.write_bytes(b'PNG_KEEP_ME')
        self.font_presets = self.data_dir / 'font_presets.json'
        self.font_presets.write_text('{"1. keep":{}}', encoding='utf-8')
        self.api_key_file = self.data_dir / 'gemini_api_key.txt'
        self.api_key_file.write_text('AIza_KEEP_ME', encoding='utf-8')
        self.webhook_file = self.data_dir / 'discord_release_webhook.txt'
        self.webhook_file.write_text('https://discord.com/api/webhooks/keep', encoding='utf-8')
        self.user_orig = self.user_src_dir / 'chapter01_page01.png'
        Image.new('RGB', (200, 200), (255, 255, 255)).save(self.user_orig)

        self._orig_root = studio.ROOT
        self._orig_lib = studio.STYLE_LIBRARY_PATH
        self._orig_assets = studio.LIBRARY_ASSETS_DIR
        studio.ROOT = self.studio_root
        studio.STYLE_LIBRARY_PATH = self.style_lib
        studio.LIBRARY_ASSETS_DIR = self.lib_assets
        studio._PROJECT_CACHE.clear()
        studio._BASE_IMAGE_CACHE.clear()
        studio._IMAGE_BYTES_CACHE.clear()

    def tearDown(self):
        studio.ROOT = self._orig_root
        studio.STYLE_LIBRARY_PATH = self._orig_lib
        studio.LIBRARY_ASSETS_DIR = self._orig_assets
        studio._PROJECT_CACHE.clear()
        studio._BASE_IMAGE_CACHE.clear()
        studio._IMAGE_BYTES_CACHE.clear()
        self._tmp.cleanup()

    def _assert_protected_files_intact(self):
        self.assertTrue(self.style_lib.is_file())
        self.assertIn('KeepMe', self.style_lib.read_text(encoding='utf-8'))
        self.assertTrue(self.credit_file.is_file())
        self.assertEqual(self.credit_file.read_bytes(), b'PNG_KEEP_ME')
        self.assertTrue(self.font_presets.is_file())
        self.assertTrue(self.api_key_file.is_file())
        self.assertTrue(self.webhook_file.is_file())
        self.assertTrue(self.user_orig.is_file())

    def test_storage_stats_and_cleanup_7d_and_all_with_real_vacuum_shrink(self):
        now = time.time()
        old_ts = now - 12 * 86400.0
        recent_ts = now - 2 * 86400.0

        # 1. Active open project (uses original image outside studio4 + cache folder inside studio4)
        cur_dir = self.studio_root / 'proj_current'
        cur_dir.mkdir(parents=True, exist_ok=True)
        cur_cache = cur_dir / 'cached_preview.bin'
        cur_cache.write_bytes(b'C' * 64_000)
        p_cur = core.Page(path=str(self.user_orig), bubbles=[core.Bubble(box=[10, 10, 120, 80], text='cur', translation='งานปัจจุบัน')], processed=True)
        studio.save('proj_current', 'Current Project', [p_cur], {})

        # 2. Large old project (> 7 days old) with ~2.5 MB JSON state + ~400 KB cache folder
        old_dir = self.studio_root / 'proj_old_huge'
        old_dir.mkdir(parents=True, exist_ok=True)
        (old_dir / 'blob.bin').write_bytes(b'O' * 400_000)
        p_old = _make_sample_page(old_dir / 'p1.png', text='old', pad_kb=2200)
        studio.save('proj_old_huge', 'Old Huge Project', [p_old], {})

        # 3. Recent project (2 days old) with ~300 KB cache folder
        rec_dir = self.studio_root / 'proj_recent'
        rec_dir.mkdir(parents=True, exist_ok=True)
        (rec_dir / 'recent.bin').write_bytes(b'R' * 300_000)
        p_rec = _make_sample_page(rec_dir / 'p1.png', text='recent', pad_kb=400)
        studio.save('proj_recent', 'Recent Project', [p_rec], {})

        # 4. Orphaned old cache folder (not in DB, > 7 days old)
        orphan_dir = self.studio_root / 'orphan_old_cache'
        orphan_dir.mkdir(parents=True, exist_ok=True)
        (orphan_dir / 'tmp.bin').write_bytes(b'Z' * 250_000)

        # Backdate timestamps in SQLite and filesystem
        db_path = self.studio_root / 'projects.sqlite3'
        with closing(sqlite3.connect(db_path)) as conn, conn:
            conn.execute('UPDATE projects SET updated_at=? WHERE id=?', (old_ts, 'proj_old_huge'))
            conn.execute('UPDATE projects SET updated_at=? WHERE id=?', (recent_ts, 'proj_recent'))
            conn.execute('UPDATE projects SET updated_at=? WHERE id=?', (old_ts, 'proj_current'))
        _set_tree_mtime(old_dir, old_ts)
        _set_tree_mtime(orphan_dir, old_ts)
        _set_tree_mtime(rec_dir, recent_ts)

        # Checkpoint before measuring baseline so DB size reflects actual data cleanly
        core.vacuum_sqlite_database(db_path)
        stats_before = studio.api_storage_stats()
        self.assertTrue(stats_before['ok'])
        self.assertEqual(stats_before['project_count'], 3)
        self.assertEqual(stats_before['folder_count'], 4)
        self.assertGreater(stats_before['db_bytes'], 2_000_000)
        self.assertGreater(stats_before['cache_bytes'], 900_000)

        # --- Cleanup Mode 1: older_than_7d (protects proj_current even though its updated_at was backdated!) ---
        res_7d = studio.api_storage_cleanup({'mode': 'older_than_7d', 'current_key': 'proj_current'})
        self.assertTrue(res_7d['ok'])
        self.assertTrue(res_7d['vacuumed'])
        self.assertEqual(res_7d['deleted_projects'], 1)  # proj_old_huge only
        self.assertEqual(res_7d['deleted_folders'], 2)   # proj_old_huge + orphan_old_cache
        self.assertGreater(res_7d['freed_bytes'], 2_000_000)
        self.assertLess(res_7d['stats']['db_bytes'], stats_before['db_bytes'] * 0.4, 'projects.sqlite3 must shrink significantly after VACUUM')
        self.assertEqual(res_7d['stats']['db_wal_bytes'], 0)
        self.assertEqual(res_7d['stats']['project_count'], 2)  # proj_current + proj_recent
        self.assertEqual(res_7d['stats']['folder_count'], 2)   # proj_current + proj_recent
        self.assertTrue(cur_dir.is_dir())
        self.assertTrue(rec_dir.is_dir())
        self.assertFalse(old_dir.exists())
        self.assertFalse(orphan_dir.exists())
        self._assert_protected_files_intact()

        # Verify current & recent projects still load cleanly
        loaded_cur, _ = studio.load('proj_current')
        self.assertEqual(loaded_cur[0].bubbles[0].translation, 'งานปัจจุบัน')
        loaded_rec, _ = studio.load('proj_recent')
        self.assertEqual(loaded_rec[0].bubbles[0].text, 'recent')

        # --- Cleanup Mode 2: all_except_current ---
        db_before_all = res_7d['stats']['db_bytes']
        res_all = studio.api_storage_cleanup({'mode': 'all_except_current', 'current_key': 'proj_current'})
        self.assertTrue(res_all['ok'])
        self.assertTrue(res_all['vacuumed'])
        self.assertEqual(res_all['deleted_projects'], 1)  # proj_recent
        self.assertEqual(res_all['deleted_folders'], 1)   # proj_recent
        self.assertEqual(res_all['stats']['project_count'], 1)
        self.assertEqual(res_all['stats']['folder_count'], 1)
        self.assertLess(res_all['stats']['db_bytes'], db_before_all * 0.3, 'VACUUM must reclaim space after deleting recent project')
        self.assertTrue(cur_dir.is_dir())
        self.assertFalse(rec_dir.exists())
        self._assert_protected_files_intact()

        # Current project still loads 100% intact
        loaded_cur2, _ = studio.load('proj_current')
        self.assertEqual(loaded_cur2[0].bubbles[0].translation, 'งานปัจจุบัน')

    def test_frontend_storage_settings_contracts(self):
        root = Path(__file__).resolve().parents[1]
        js = (root / 'web' / 'studio.js').read_text(encoding='utf-8')
        html = (root / 'web' / 'index.html').read_text(encoding='utf-8')
        self.assertIn("api('storage/stats')", js)
        self.assertIn("api('storage/cleanup'", js)
        self.assertIn('cleanStorage7dBtn', js)
        self.assertIn('cleanStorageAllBtn', js)
        self.assertIn('storageCleanResult', js)
        self.assertIn('ไม่ลบคลังสไตล์', js)
        # Must NOT add any storage button to top or bottom bar in index.html
        self.assertNotIn('cleanStorage', html)


@unittest.skipUnless(os.getenv('TEST_STUDIO_BROWSER') == '1', 'requires Chromium')
class StorageCleanupChromiumTests(unittest.TestCase):
    def test_chromium_settings_storage_cleanup_vacuum_and_responsive_modal(self):
        import uvicorn
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            data_dir = tdir / 'ManhwaOCREditor'
            studio_root = data_dir / 'studio4'
            studio_root.mkdir(parents=True, exist_ok=True)
            style_lib = data_dir / 'style_library.json'
            style_lib.write_text('{"folders":[{"id":"f1","name":"KeepBrowser","styles":[],"swatches":[]}]}', encoding='utf-8')
            lib_assets = data_dir / 'library_assets'
            lib_assets.mkdir(parents=True, exist_ok=True)

            now = time.time()
            old_ts = now - 10 * 86400.0

            with patch.object(studio, 'ROOT', studio_root), \
                 patch.object(studio, 'STYLE_LIBRARY_PATH', style_lib), \
                 patch.object(studio, 'LIBRARY_ASSETS_DIR', lib_assets):
                studio._PROJECT_CACHE.clear()

                cur_dir = studio_root / 'open_proj'
                cur_dir.mkdir(parents=True, exist_ok=True)
                p_cur = _make_sample_page(cur_dir / 'p01.png', text='active')
                studio.save('open_proj', 'Active Browser Project', [p_cur], {})

                old_dir = studio_root / 'bloated_old_proj'
                old_dir.mkdir(parents=True, exist_ok=True)
                (old_dir / 'big_cache.bin').write_bytes(b'A' * 600_000)
                p_old = _make_sample_page(old_dir / 'p01.png', text='bloated', pad_kb=2400)
                studio.save('bloated_old_proj', 'Bloated Old Project', [p_old], {})

                rec_dir = studio_root / 'other_recent_proj'
                rec_dir.mkdir(parents=True, exist_ok=True)
                (rec_dir / 'rec_cache.bin').write_bytes(b'B' * 350_000)
                p_rec = _make_sample_page(rec_dir / 'p01.png', text='recent', pad_kb=300)
                studio.save('other_recent_proj', 'Other Recent Project', [p_rec], {})

                db_path = studio_root / 'projects.sqlite3'
                with closing(sqlite3.connect(db_path)) as conn, conn:
                    conn.execute('UPDATE projects SET updated_at=? WHERE id=?', (old_ts, 'bloated_old_proj'))
                _set_tree_mtime(old_dir, old_ts)
                core.vacuum_sqlite_database(db_path)
                db_size_before = db_path.stat().st_size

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
                storage_reqs = []
                try:
                    with sync_playwright() as p:
                        browser = p.chromium.launch(headless=True)
                        ctx = browser.new_context(viewport={'width': 1366, 'height': 768})
                        tab = ctx.new_page()
                        tab.on('console', lambda m: console_errors.append(m.text) if m.type == 'error' else None)
                        tab.on('request', lambda req: storage_reqs.append(req.url) if '/api/storage/' in req.url else None)

                        tab.goto(f'http://127.0.0.1:{port}/', wait_until='domcontentloaded')
                        tab.evaluate("() => project('open_proj', 'Active Browser Project')")
                        tab.wait_for_function("() => !!page() && key === 'open_proj'", timeout=15000)
                        tab.wait_for_timeout(120)

                        # Lazy load check: /api/storage/stats MUST NOT be called before opening Settings!
                        self.assertEqual(storage_reqs, [], f'Storage stats should not run on app startup: {storage_reqs}')

                        # Open Settings modal -> loads storage stats
                        tab.locator('#settingsBtn').click()
                        tab.locator('#settingsStorageSection').wait_for(state='visible')
                        tab.wait_for_function("() => (document.getElementById('storageDbCount')?.textContent || '').includes('3')", timeout=5000)
                        self.assertTrue(any('/api/storage/stats' in u for u in storage_reqs))

                        # Responsive check across 1280x720, 1366x768, 1920x1080
                        for vw, vh in ((1280, 720), (1366, 768), (1920, 1080)):
                            tab.set_viewport_size({'width': vw, 'height': vh})
                            tab.wait_for_timeout(60)
                            geo = tab.evaluate("""() => {
                                const dlg = document.getElementById('dialog');
                                const r = dlg.getBoundingClientRect();
                                return {
                                    left: r.left, top: r.top, right: r.right, bottom: r.bottom,
                                    scrollOverflowX: dlg.scrollWidth > dlg.clientWidth + 2,
                                    docOverflowX: document.documentElement.scrollWidth > window.innerWidth + 1,
                                };
                            }""")
                            self.assertGreaterEqual(geo['left'], 0, f'Dialog clipped left at {vw}x{vh}: {geo}')
                            self.assertGreaterEqual(geo['top'], 0, f'Dialog clipped top at {vw}x{vh}: {geo}')
                            self.assertLessEqual(geo['right'], vw + 2, f'Dialog overflowed right at {vw}x{vh}: {geo}')
                            self.assertLessEqual(geo['bottom'], vh + 2, f'Dialog overflowed bottom at {vw}x{vh}: {geo}')
                            self.assertFalse(geo['scrollOverflowX'], f'Dialog horizontal scrollbar at {vw}x{vh}: {geo}')
                            self.assertFalse(geo['docOverflowX'], f'Page horizontal overflow at {vw}x{vh}: {geo}')

                        tab.set_viewport_size({'width': 1366, 'height': 768})
                        tab.wait_for_timeout(50)

                        # 1. Click "ล้างงานเก่า (> 7 วัน) + บีบอัด (VACUUM)"
                        tab.locator('#cleanStorage7dBtn').click()
                        tab.locator('#storageCleanResult').wait_for(state='visible', timeout=10000)
                        msg7 = tab.locator('#storageCleanResult').text_content() or ''
                        self.assertIn('คืนพื้นที่ไดรฟ์', msg7)
                        self.assertTrue(tab.locator('#storageCleanResult').evaluate("el => el.classList.contains('ok')"))
                        db_size_after_7d = db_path.stat().st_size
                        self.assertLess(db_size_after_7d, db_size_before * 0.4, f'DB did not shrink: {db_size_before} -> {db_size_after_7d}')
                        self.assertFalse(old_dir.exists())
                        self.assertTrue(cur_dir.is_dir())
                        self.assertTrue(style_lib.is_file())

                        # 2. Click "ล้างแคชทั้งหมด (เว้นงานที่เปิดอยู่)" -> confirm -> verify only open_proj remains
                        tab.locator('#cleanStorageAllBtn').click()
                        tab.locator('#storageConfirmBar').wait_for(state='visible')
                        self.assertIn('ไม่ลบคลังสไตล์', tab.locator('#storageConfirmBar').text_content() or '')
                        tab.locator('#confirmCleanStorageAllBtn').click()
                        tab.wait_for_function("() => (document.getElementById('storageDbCount')?.textContent || '').includes('1')", timeout=10000)
                        self.assertFalse(rec_dir.exists())
                        self.assertTrue(cur_dir.is_dir())
                        self.assertIn('KeepBrowser', style_lib.read_text(encoding='utf-8'))
                        self.assertEqual(console_errors, [], f'Console errors: {console_errors}')

                        browser.close()
                finally:
                    server.should_exit = True
                    th.join(timeout=5)


if __name__ == '__main__':
    unittest.main()
