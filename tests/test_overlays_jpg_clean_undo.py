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

import numpy as np
from PIL import Image, ImageDraw
from psd_tools import PSDImage
from psd_tools.api.layers import PixelLayer, TypeLayer
from psd_tools.constants import Tag

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import manhwa_ocr as core
import photopea_export as ppa
import photoshop_export as pe
import psd_import
import web_api as studio
from manhwa_ocr import Bubble, Page, normalize_image_overlay, read_mtp, write_mtp
from text_layout import FONT_NAME, layout_text


def _make_page_image(path: Path, size=(640, 960), bg=(235, 240, 248)):
    im = Image.new('RGB', size, bg)
    dr = ImageDraw.Draw(im)
    # White speech bubble + dark fake text inside
    dr.ellipse((120, 120, 520, 340), fill=(255, 255, 255), outline=(25, 25, 25), width=4)
    dr.rectangle((220, 200, 420, 260), fill=(20, 20, 20))
    # Dark mark on lower region for freehand J clean testing
    dr.rectangle((180, 520, 360, 620), fill=(18, 22, 30))
    im.save(path, format='PNG')
    return im


def _make_transparent_credit_png(size=(240, 90), color=(220, 38, 127, 255)) -> bytes:
    im = Image.new('RGBA', size, (0, 0, 0, 0))
    dr = ImageDraw.Draw(im)
    # Rounded opaque badge with transparent corners & margin
    dr.rounded_rectangle((16, 12, size[0] - 16, size[1] - 12), radius=18, fill=color)
    dr.rectangle((48, 30, size[0] - 48, size[1] - 30), fill=(255, 255, 255, 255))
    buf = io.BytesIO()
    im.save(buf, format='PNG')
    return buf.getvalue()


def _make_roundtrip_source_psd(path: Path, size=(600, 800)) -> Path:
    """Create a valid 2-layer PSD (ต้นฉบับ hidden at bottom, inpaint visible above)."""
    psd = PSDImage.new('RGB', size)
    orig_im = Image.new('RGB', size, (240, 232, 220))
    ImageDraw.Draw(orig_im).rectangle((100, 100, 500, 300), fill=(30, 30, 30))
    orig_lyr = PixelLayer.frompil(orig_im, psd, name='Original', top=0, left=0)
    orig_lyr._record.tagged_blocks.set_data(Tag.UNICODE_LAYER_NAME, 'ต้นฉบับ')
    orig_lyr.visible = False
    psd.append(orig_lyr)

    inp_im = Image.new('RGB', size, (245, 245, 245))
    ImageDraw.Draw(inp_im).ellipse((110, 110, 490, 290), fill=(255, 255, 255), outline=(20, 20, 20), width=3)
    inp_lyr = PixelLayer.frompil(inp_im, psd, name='inpaint', top=0, left=0)
    inp_lyr.visible = True
    psd.append(inp_lyr)

    psd.save(str(path))
    return path


class OverlaysJpgCleanUndoUnitTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self._orig_root = studio.ROOT
        self._orig_lib = studio.STYLE_LIBRARY_PATH
        self._orig_assets = studio.LIBRARY_ASSETS_DIR
        studio.ROOT = self.tmp / 'studio4'
        studio.STYLE_LIBRARY_PATH = self.tmp / 'style_library.json'
        studio.LIBRARY_ASSETS_DIR = self.tmp / 'library_assets'
        studio._PROJECT_CACHE.clear()
        studio._BASE_IMAGE_CACHE.clear()
        studio._IMAGE_BYTES_CACHE.clear()
        studio.clean_snapshots.clear()

    def tearDown(self):
        studio.ROOT = self._orig_root
        studio.STYLE_LIBRARY_PATH = self._orig_lib
        studio.LIBRARY_ASSETS_DIR = self._orig_assets
        studio._PROJECT_CACHE.clear()
        studio._BASE_IMAGE_CACHE.clear()
        studio._IMAGE_BYTES_CACHE.clear()
        studio.clean_snapshots.clear()
        self._tmp.cleanup()

    def _create_sample_project(self, num_pages=2):
        key = 'proj_' + str(int(time.time() * 1000))
        pdir = studio.ROOT / key
        pdir.mkdir(parents=True, exist_ok=True)
        pages = []
        for idx in range(num_pages):
            img_p = pdir / f'p{idx + 1:02d}.png'
            im = _make_page_image(img_p)
            b = Bubble(
                box=[140, 140, 500, 320],
                text='안녕하세요',
                translation='สวัสดีครับ ทดสอบข้อความไทย!',
                lines=[],
                score=0.98,
                frame_type='normal',
                font_choice=FONT_NAME,
            )
            layer = layout_text(im, b, b.translation, font_choice=FONT_NAME)
            layer['color'] = [20, 40, 180]
            layer['color_spans'] = [{'start': 0, 'end': 6, 'color': '#ef4444'}]
            layer['stroke'] = {'enabled': True, 'color': [255, 255, 255], 'size': 3, 'position': 'outside', 'blend_mode': 'Normal', 'opacity': 100}
            layer['outer_glow'] = {'enabled': True, 'color': '#facc15', 'opacity': 70, 'spread': 10, 'size': 8, 'blend_mode': 'screen'}
            b.text_layer = layer
            pages.append(Page(str(img_p), [b], processed=True))
        studio.save(key, 'sample_chapter', pages, {})
        return key, pages

    def test_overlay_persistence_sqlite_json_and_mtp_roundtrip(self):
        key, pages = self._create_sample_project(num_pages=1)
        ov_png = self.tmp / 'Credit_Banner.png'
        ov_png.write_bytes(_make_transparent_credit_png((200, 80)))
        ov = normalize_image_overlay({
            'id': 'ov_test01',
            'name': 'Credit_Banner',
            'image_path': str(ov_png),
            'x': 42.5,
            'y': 680.0,
            'width': 220.0,
            'height': 88.0,
            'rotation': -12.5,
            'opacity': 82,
            'visible': True,
        })
        pages[0].image_overlays = [ov]
        studio.save(key, 'sample_chapter', pages, {})

        # 1) SQLite reload (bypassing cache)
        studio._PROJECT_CACHE.clear()
        reloaded_pages, _ = studio.load(key)
        self.assertEqual(len(reloaded_pages[0].image_overlays), 1)
        ov_sql = reloaded_pages[0].image_overlays[0]
        self.assertEqual(ov_sql['name'], 'Credit_Banner')
        self.assertEqual(ov_sql['x'], 42.5)
        self.assertEqual(ov_sql['y'], 680.0)
        self.assertEqual(ov_sql['width'], 220.0)
        self.assertEqual(ov_sql['height'], 88.0)
        self.assertEqual(ov_sql['rotation'], -12.5)
        self.assertEqual(ov_sql['opacity'], 82)
        self.assertTrue(ov_sql['visible'])

        # 2) JSON round-trip
        json_file = self.tmp / 'chapter.json'
        studio._write_json_project_file(json_file, reloaded_pages, {}, 'sample_chapter')
        j_pages, _, _, _ = studio._load_json_project_file(json_file)
        self.assertEqual(len(j_pages[0].image_overlays), 1)
        self.assertEqual(j_pages[0].image_overlays[0]['name'], 'Credit_Banner')
        self.assertEqual(j_pages[0].image_overlays[0]['opacity'], 82)

        # 3) MTP round-trip (self-contained PNG dataUrl)
        mtp_file = self.tmp / 'chapter.mtp'
        cancel_ev = threading.Event()
        write_mtp(mtp_file, reloaded_pages, {}, cancel_ev, lambda _: None)
        mtp_pages, _, _ = read_mtp(mtp_file, cancel_ev, lambda _: None, extract_dir=self.tmp / 'mtp_ext')
        self.assertEqual(len(mtp_pages[0].image_overlays), 1)
        ov_mtp = mtp_pages[0].image_overlays[0]
        self.assertEqual(ov_mtp['name'], 'Credit_Banner')
        self.assertEqual(ov_mtp['opacity'], 82)
        self.assertTrue(Path(ov_mtp['image_path']).is_file())
        with Image.open(ov_mtp['image_path']) as im_check:
            self.assertIn('A', im_check.getbands())
            self.assertEqual(im_check.getpixel((0, 0))[3], 0)

    def test_library_assets_and_page_overlay_api_endpoints(self):
        key, _ = self._create_sample_project(num_pages=1)
        png_bytes = _make_transparent_credit_png((240, 90))

        # Upload to library assets
        up_data = studio._save_library_asset_bytes(png_bytes, name='Credit_Banner')
        self.assertTrue(up_data['ok'])
        aid = up_data['asset']['id']
        self.assertEqual(up_data['asset']['name'], 'Credit_Banner')
        self.assertTrue(up_data['asset']['has_alpha'])

        # List library assets
        list_data = studio.api_get_library_assets()
        self.assertEqual(len(list_data['assets']), 1)

        # Serve asset file with alpha intact
        fresp = studio.api_get_library_asset_file(aid)
        with Image.open(fresp.path) as aim:
            self.assertEqual(aim.size, (240, 90))
            self.assertEqual(aim.getpixel((0, 0))[3], 0)

        # Place onto page via asset_id
        add_data = studio._add_page_overlay_impl(
            key, 0, meta={'asset_id': aid, 'x': 80, 'y': 700, 'opacity': 85}
        )
        ov = add_data['overlay']
        oid = ov['id']
        self.assertEqual(ov['name'], 'Credit_Banner')
        self.assertEqual(ov['x'], 80)
        self.assertEqual(ov['y'], 700)
        self.assertEqual(ov['opacity'], 85)

        # Serve page overlay image
        iresp = studio.api_get_page_overlay_image(key, 0, oid)
        self.assertTrue(Path(iresp.path).is_file())
        self.assertEqual(iresp.media_type, 'image/png')

        # PATCH overlay transform & opacity
        patch_data = studio.api_patch_page_overlay_by_id(
            key, 0, oid,
            {'x': 120, 'y': 740, 'width': 300, 'height': 112.5, 'rotation': 15, 'opacity': 65},
        )
        patched = patch_data['overlay']
        self.assertEqual(patched['x'], 120)
        self.assertEqual(patched['rotation'], 15)
        self.assertEqual(patched['opacity'], 65)

        # DELETE overlay then restore (Undo)
        del_data = studio.api_delete_page_overlay_by_id(key, 0, oid)
        deleted_rec = del_data['deleted']
        self.assertEqual(len(del_data['page']['image_overlays']), 0)

        res_data = studio._add_page_overlay_impl(key, 0, meta={'restore': deleted_rec, 'index': 0})
        self.assertEqual(len(res_data['page']['image_overlays']), 1)
        self.assertEqual(res_data['overlay']['id'], oid)

        # DELETE library asset (page overlay remains intact!)
        adel_data = studio.api_delete_library_asset(aid)
        self.assertEqual(len(adel_data['library']['assets']), 0)
        iresp2 = studio.api_get_page_overlay_image(key, 0, oid)
        self.assertTrue(Path(iresp2.path).is_file())

    def test_jpg_export_scope_current_all_and_overlay_toggle(self):
        key, pages = self._create_sample_project(num_pages=2)
        # Add bright magenta credit overlay on page 0 at (60, 740)
        png_bytes = _make_transparent_credit_png((200, 80), color=(220, 20, 120, 255))
        studio._add_page_overlay_impl(
            key, 0,
            raw_bytes=png_bytes,
            meta={'name': 'Credit_Logo', 'x': 60, 'y': 740, 'width': 200, 'height': 80, 'opacity': 100},
        )

        def _wait_export(payload):
            t0 = time.perf_counter()
            job_id = studio.export(key, payload)
            for _ in range(100):
                pr = studio.progress(job_id)
                if pr.get('done'):
                    return pr, time.perf_counter() - t0
                time.sleep(0.05)
            self.fail('JPG export job timed out')

        # 1) scope='current' with overlays + text
        out_cur = self.tmp / 'jpg_cur'
        pr_cur, elapsed_cur = _wait_export({
            'format': 'jpg',
            'scope': 'current',
            'page_index': 0,
            'jpg_quality': 95,
            'include_overlays': True,
            'destination': str(out_cur),
        })
        self.assertFalse(pr_cur.get('error'), pr_cur)
        self.assertEqual(pr_cur['files'], ['01.jpg'])
        self.assertLess(elapsed_cur, 10.0)
        jpg0 = Path(pr_cur['paths'][0])
        self.assertTrue(jpg0.is_file())
        with Image.open(jpg0) as im_j:
            self.assertEqual(im_j.format, 'JPEG')
            self.assertEqual(im_j.mode, 'RGB')
            self.assertEqual(im_j.size, (640, 960))
            arr = np.asarray(im_j)
            # Overlay badge edge around (85, 760) must be magenta (high R, low G)
            px_ov = arr[760, 85]
            self.assertGreater(int(px_ov[0]), 170)
            self.assertLess(int(px_ov[1]), 80)
            # Transparent corner at (62, 742) must still be background (~235, 240, 248)
            px_bg = arr[742, 62]
            self.assertGreater(int(px_bg[2]), 210)
            # Bubble area must contain rendered Thai text pixels (not uniform white)
            bubble_crop = arr[160:300, 150:490]
            self.assertLess(int(bubble_crop.min()), 120)

        # 2) scope='current' with include_overlays=False (clean image only!)
        out_clean = self.tmp / 'jpg_clean_only'
        pr_clean, _ = _wait_export({
            'format': 'jpg',
            'scope': 'current',
            'page_index': 0,
            'jpg_quality': 90,
            'include_overlays': False,
            'destination': str(out_clean),
        })
        self.assertFalse(pr_clean.get('error'), pr_clean)
        with Image.open(pr_clean['paths'][0]) as im_c:
            arr_c = np.asarray(im_c)
            # Overlay badge area must now be plain background, NOT magenta
            px_no_ov = arr_c[760, 85]
            self.assertGreater(int(px_no_ov[1]), 210)
            self.assertGreater(int(px_no_ov[2]), 220)

        # 3) scope='all' exports both pages
        out_all = self.tmp / 'jpg_all'
        pr_all, _ = _wait_export({
            'format': 'jpg',
            'scope': 'all',
            'jpg_quality': 95,
            'include_overlays': True,
            'destination': str(out_all),
        })
        self.assertFalse(pr_all.get('error'), pr_all)
        self.assertEqual(pr_all['files'], ['01.jpg', '02.jpg'])
        for p_str in pr_all['paths']:
            with Image.open(p_str) as im_a:
                self.assertEqual(im_a.format, 'JPEG')

    def test_clean_j_and_m_undo_redo_snapshots_restore_exact_pixels(self):
        key, pages = self._create_sample_project(num_pages=1)
        bid = pages[0].bubbles[0].id

        def _read_clean_arr():
            resp = studio.image(key, 0, view='clean')
            return np.asarray(Image.open(io.BytesIO(resp.body)).convert('RGB'))

        # Capture clean image BEFORE freehand J
        before_arr = _read_clean_arr()

        # Start J, paint over dark mark (180..360, 520..620), apply with solid white
        studio.action(key, 0, 'mask_start', {'id': '__freehand__', 'freehand': True, 'session_token': 1})
        studio.action(
            key, 0, 'mask_paint',
            {
                'id': '__freehand__',
                'freehand': True,
                'points': [[200, 560], [270, 560], [340, 560]],
                'radius': 45,
                'erase': False,
                'session_token': 1,
            },
        )
        apply_data = studio.action(
            key, 0, 'mask_apply',
            {
                'id': '__freehand__',
                'freehand': True,
                'method': 'solid',
                'color': [255, 255, 255],
                'session_token': 1,
            },
        )
        before_snap_id = apply_data.get('before_clean_snap_id')
        after_snap_id = apply_data.get('after_clean_snap_id')
        self.assertTrue(before_snap_id)
        self.assertTrue(after_snap_id)

        after_arr = _read_clean_arr()
        # Dark mark center (270, 560) is now cleaned white!
        self.assertLess(int(before_arr[560, 270].mean()), 60)
        self.assertGreater(int(after_arr[560, 270].mean()), 220)

        # Undo via clean_restore(before_snap_id) -> 100% identical to before_arr!
        r_undo = studio.action(key, 0, 'clean_restore', {'snapshot_id': before_snap_id})
        self.assertTrue(r_undo.get('restored'))
        undone_arr = _read_clean_arr()
        self.assertTrue(np.array_equal(before_arr, undone_arr))

        # Redo via clean_restore(after_snap_id) -> 100% identical to after_arr!
        r_redo = studio.action(key, 0, 'clean_restore', {'snapshot_id': after_snap_id})
        self.assertTrue(r_redo.get('restored'))
        redone_arr = _read_clean_arr()
        self.assertTrue(np.array_equal(after_arr, redone_arr))

        # Also test per-bubble M (mask_apply with bubble_id) Undo/Redo
        studio.action(key, 0, 'mask_start', {'id': bid, 'freehand': False, 'session_token': 2})
        m_data = studio.action(
            key, 0, 'mask_apply',
            {'id': bid, 'freehand': False, 'method': 'solid', 'color': [255, 255, 255], 'session_token': 2},
        )
        self.assertTrue(m_data.get('before_clean_snap_id'))
        self.assertTrue(m_data.get('after_clean_snap_id'))
        r_m_undo = studio.action(key, 0, 'clean_restore', {'snapshot_id': m_data['before_clean_snap_id']})
        self.assertTrue(r_m_undo.get('restored'))
        m_undone_arr = _read_clean_arr()
        self.assertTrue(np.array_equal(redone_arr, m_undone_arr))

    def test_no_extra_buttons_on_top_or_bottom_bars(self):
        html = (Path(__file__).resolve().parents[1] / 'web' / 'index.html').read_text(encoding='utf-8')
        header_part = html.split('<header')[1].split('</header>')[0]
        tools_part = html.split('<div class="float tools">')[1].split('</div></article>')[0]
        # No overlay or JPG button added to top bar or bottom bar
        self.assertNotIn('รูปภาพ', header_part)
        self.assertNotIn('เครดิต', header_part)
        self.assertNotIn('Export JPG', header_part)
        self.assertNotIn('รูปภาพ', tools_part)
        self.assertNotIn('เครดิต', tools_part)
        self.assertNotIn('JPG', tools_part)
        # Library assets section & stage z-order elements exist
        self.assertIn('id="libAssetGrid"', html)
        self.assertIn('id="libAddAssetBtn"', html)
        self.assertIn('<img id="artOrig" draggable="false" alt=""><div id="imageOverlays"></div><div id="overlay"></div>', html)
        self.assertIn('id="overlayBar"', html)


@unittest.skipUnless(os.environ.get('TEST_STUDIO_BROWSER') == '1', 'requires TEST_STUDIO_BROWSER=1')
class OverlaysJpgCleanUndoBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import uvicorn
        from playwright.sync_api import sync_playwright

        cls._tmp = tempfile.TemporaryDirectory()
        cls.tmp = Path(cls._tmp.name)
        cls._orig_root = studio.ROOT
        cls._orig_lib = studio.STYLE_LIBRARY_PATH
        cls._orig_assets = studio.LIBRARY_ASSETS_DIR
        studio.ROOT = cls.tmp / 'studio4'
        studio.STYLE_LIBRARY_PATH = cls.tmp / 'style_library.json'
        studio.LIBRARY_ASSETS_DIR = cls.tmp / 'library_assets'
        studio._PROJECT_CACHE.clear()
        studio._BASE_IMAGE_CACHE.clear()
        studio._IMAGE_BYTES_CACHE.clear()
        studio.clean_snapshots.clear()

        # Prepare a 2-page project
        cls.proj_key = 'browser_test_proj'
        pdir = studio.ROOT / cls.proj_key
        pdir.mkdir(parents=True, exist_ok=True)
        pages = []
        for idx in range(2):
            img_p = pdir / f'page_{idx + 1:02d}.png'
            im = _make_page_image(img_p, size=(640, 960))
            b = Bubble(
                box=[140, 140, 500, 320],
                text='테스트',
                translation='ทดสอบข้อความไทย!',
                lines=[],
                score=0.99,
                frame_type='normal',
                font_choice=FONT_NAME,
            )
            b.text_layer = layout_text(im, b, b.translation, font_choice=FONT_NAME)
            pages.append(Page(str(img_p), [b], processed=True))
        studio.save(cls.proj_key, 'BrowserTestChapter', pages, {})

        # Find free port & start uvicorn
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            cls.port = s.getsockname()[1]
        cls.base_url = f'http://127.0.0.1:{cls.port}'
        cfg = uvicorn.Config(studio.app, host='127.0.0.1', port=cls.port, log_level='warning')
        cls.server = uvicorn.Server(cfg)
        cls.server_thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.server_thread.start()
        for _ in range(60):
            try:
                with socket.create_connection(('127.0.0.1', cls.port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.1)

        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.browser.close()
        except Exception:
            pass
        try:
            cls.pw.stop()
        except Exception:
            pass
        cls.server.should_exit = True
        cls.server_thread.join(timeout=3.0)
        studio.ROOT = cls._orig_root
        studio.STYLE_LIBRARY_PATH = cls._orig_lib
        studio.LIBRARY_ASSETS_DIR = cls._orig_assets
        studio._PROJECT_CACHE.clear()
        studio._BASE_IMAGE_CACHE.clear()
        studio._IMAGE_BYTES_CACHE.clear()
        studio.clean_snapshots.clear()
        cls._tmp.cleanup()

    def _open_studio_page(self, viewport=(1366, 768)):
        ctx = self.browser.new_context(viewport={'width': viewport[0], 'height': viewport[1]})
        pg = ctx.new_page()
        pg.add_init_script(f"localStorage.setItem('studio-project', {json.dumps(self.proj_key)});")
        pg.goto(self.base_url, wait_until='networkidle')
        pg.wait_for_selector('#stage img#art', timeout=15000)
        pg.wait_for_function("() => document.querySelectorAll('#overlay .bubble').length > 0", timeout=15000)
        return ctx, pg

    def test_browser_image_overlays_drag_drop_library_and_z_order(self):
        ctx, pg = self._open_studio_page((1366, 768))
        try:
            # 1) Open ★ คลังสไตล์ tab and upload PNG asset
            pg.click('#leftTabLibrary')
            pg.wait_for_selector('#libAssetGrid', state='visible')
            credit_png = self.tmp / 'Credit_Banner.png'
            credit_png.write_bytes(_make_transparent_credit_png((240, 80)))
            pg.set_input_files('#libAssetFile', str(credit_png))
            pg.wait_for_selector('#libAssetGrid .lib-asset-card', timeout=10000)

            # 2) Click thumbnail once -> places overlay onto current page
            pg.click('#libAssetGrid .lib-asset-card')
            pg.wait_for_selector('#imageOverlays .img-overlay.selected', timeout=10000)
            pg.wait_for_selector('#overlayBar.visible', timeout=5000)

            # Verify Z-order: #art < #imageOverlays < #overlay
            z_info = pg.evaluate("""() => {
                const z = id => parseInt(getComputedStyle(document.getElementById(id)).zIndex || '0', 10);
                return {art: z('art'), ov: z('imageOverlays'), txt: z('overlay')};
            }""")
            self.assertLess(z_info['art'], z_info['ov'])
            self.assertLess(z_info['ov'], z_info['txt'])

            # 3) Adjust opacity via #overlayBar slider & click จัดกึ่งกลาง
            pg.eval_on_selector('#ovOpacity', """el => {
                el.value = '75';
                el.dispatchEvent(new Event('input', {bubbles: true}));
                el.dispatchEvent(new Event('change', {bubbles: true}));
            }""")
            self.assertEqual(pg.text_content('#ovOpacityVal'), '75%')
            pg.click('#ovCenterBtn')
            pg.wait_for_timeout(200)

            # 4) Drag-and-drop a second PNG onto #viewport
            drop_b64 = base64.b64encode(_make_transparent_credit_png((160, 60), color=(34, 197, 94, 255))).decode('ascii')
            drop_dbg = pg.evaluate("""(b64) => {
                const bin = atob(b64);
                const bytes = new Uint8Array(bin.length);
                for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
                const file = new File([bytes], 'Dropped_Logo.png', {type: 'image/png'});
                const dt = new DataTransfer();
                dt.items.add(file);
                const vp = document.getElementById('viewport');
                const r = vp.getBoundingClientRect();
                const ev = new DragEvent('drop', {bubbles: true, cancelable: true, clientX: r.left + r.width / 2, clientY: r.top + r.height / 2, dataTransfer: dt});
                const dispatched = vp.dispatchEvent(ev);
                return {dispatched, defaultPrevented: ev.defaultPrevented, filesLen: dt.files.length, parentTag: vp.parentElement?.tagName};
            }""", drop_b64)
            try:
                pg.wait_for_function("() => document.querySelectorAll('#imageOverlays .img-overlay').length === 2", timeout=10000)
            except Exception:
                dbg = pg.evaluate("() => ({cnt: document.querySelectorAll('#imageOverlays .img-overlay').length, notice: document.getElementById('notice')?.textContent, view: document.querySelector('#views .active')?.textContent, hostHidden: document.getElementById('imageOverlays')?.hidden})")
                raise AssertionError(f'Drop did not produce 2 overlays: drop_dbg={drop_dbg} dbg={dbg}')

            # 5) Delete with Delete key, then Ctrl+Z to restore, then Ctrl+Y to re-delete
            pg.keyboard.press('Delete')
            pg.wait_for_function("() => document.querySelectorAll('#imageOverlays .img-overlay').length === 1", timeout=10000)
            pg.keyboard.press('Control+z')
            pg.wait_for_function("() => document.querySelectorAll('#imageOverlays .img-overlay').length === 2", timeout=10000)
            pg.keyboard.press('Control+y')
            pg.wait_for_function("() => document.querySelectorAll('#imageOverlays .img-overlay').length === 1", timeout=10000)
        finally:
            ctx.close()

    def test_browser_export_jpg_modal_and_command_palette(self):
        ctx, pg = self._open_studio_page((1366, 768))
        try:
            # Open Command Palette (Ctrl+K) and pick ส่งออก JPG
            pg.keyboard.press('Control+k')
            pg.wait_for_selector('#dialog[open]', timeout=5000)
            pg.fill('#modal input', 'JPG')
            pg.click('#modal .pal-item')
            pg.wait_for_selector('#format', timeout=5000)
            self.assertEqual(pg.input_value('#format'), 'jpg')
            self.assertTrue(pg.is_hidden('#exportBackendRow'))
            self.assertTrue(pg.is_hidden('#exportFxRow'))
            self.assertTrue(pg.is_visible('#exportJpgOpts'))
            self.assertEqual(pg.input_value('#jpgQuality'), '95')
            self.assertTrue(pg.is_checked('#jpgIncludeOverlays'))

            # Export scope='current'
            pg.select_option('#exportScope', 'current')
            pg.click('#exportSubmitBtn')
            pg.wait_for_selector('#exportStatus.export-ok', timeout=15000)
            links_cur = pg.locator('#exportResult a').all_text_contents()
            self.assertEqual(links_cur, ['01.jpg'])

            # Export scope='all'
            pg.select_option('#exportScope', 'all')
            pg.click('#exportSubmitBtn')
            pg.wait_for_function("() => document.querySelectorAll('#exportResult a').length === 2", timeout=15000)
            links_all = pg.locator('#exportResult a').all_text_contents()
            self.assertEqual(links_all, ['01.jpg', '02.jpg'])
        finally:
            ctx.close()

    def test_browser_undo_redo_after_clean_j(self):
        ctx, pg = self._open_studio_page((1366, 768))
        try:
            # Helper to fetch raw clean image RGB pixel average at dark mark (270, 560)
            def get_mark_luma():
                resp = pg.request.get(f'{self.base_url}/api/{self.proj_key}/image/0?view=clean&t={time.time_ns()}')
                im = Image.open(io.BytesIO(resp.body())).convert('RGB')
                return float(np.asarray(im)[560, 270].mean())

            luma_before = get_mark_luma()
            self.assertLess(luma_before, 60.0)

            # Press J to enter Freehand Clean mode
            pg.keyboard.press('j')
            pg.wait_for_selector('#cleanPanel.visible', timeout=5000)
            # Switch method to solid white so test is deterministic & fast without needing GPU LaMa weights
            pg.evaluate("""() => {
                document.getElementById('maskMethod').value = 'solid';
                document.getElementById('solidColor').value = '#ffffff';
                document.getElementById('radius').value = '48';
                document.getElementById('radius').dispatchEvent(new Event('input'));
            }""")
            pg.wait_for_timeout(150)

            # Paint over dark mark (270, 560) in stage coordinates
            pt = pg.evaluate("""() => {
                const st = document.getElementById('stage').getBoundingClientRect();
                const z = st.width / 640;
                return {x1: st.left + 210 * z, y1: st.top + 560 * z, x2: st.left + 330 * z, y2: st.top + 560 * z};
            }""")
            pg.mouse.move(pt['x1'], pt['y1'])
            pg.mouse.down()
            pg.mouse.move(pt['x2'], pt['y2'], steps=8)
            pg.mouse.up()
            pg.wait_for_timeout(150)

            # Confirm Clean J with Enter -> returns to Text view
            pg.keyboard.press('Enter')
            pg.wait_for_function("() => !document.body.classList.contains('mask-editing')", timeout=15000)
            luma_after = get_mark_luma()
            self.assertGreater(luma_after, 220.0)

            # Press Ctrl+Z on Text view -> must revert clean image 100% to before!
            pg.keyboard.press('Control+z')
            pg.wait_for_timeout(450)
            luma_undone = get_mark_luma()
            self.assertAlmostEqual(luma_undone, luma_before, delta=1.0)

            # Press Ctrl+Y -> must redo clean J 100% back!
            pg.keyboard.press('Control+y')
            pg.wait_for_timeout(450)
            luma_redone = get_mark_luma()
            self.assertAlmostEqual(luma_redone, luma_after, delta=1.0)
        finally:
            ctx.close()

    def test_browser_responsive_viewports_no_overflow(self):
        for w, h in [(1280, 720), (1366, 768), (1920, 1080)]:
            ctx, pg = self._open_studio_page((w, h))
            try:
                pg.click('#leftTabLibrary')
                pg.wait_for_selector('#libAssetGrid', state='visible')
                metrics = pg.evaluate("""() => {
                    const hdr = document.querySelector('header');
                    const tools = document.querySelector('.float.tools');
                    const tr = tools.getBoundingClientRect();
                    return {
                        docOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
                        hdrOverflow: hdr.scrollWidth - hdr.clientWidth,
                        toolsRight: tr.right,
                        winW: window.innerWidth,
                        toolsBottom: tr.bottom,
                        winH: window.innerHeight,
                    };
                }""")
                self.assertLessEqual(metrics['docOverflow'], 1, f'doc overflow at {w}x{h}: {metrics}')
                self.assertLessEqual(metrics['hdrOverflow'], 2, f'header overflow at {w}x{h}: {metrics}')
                self.assertLessEqual(metrics['toolsRight'], metrics['winW'] + 1, f'tools overflow at {w}x{h}: {metrics}')
                self.assertLessEqual(metrics['toolsBottom'], metrics['winH'] + 1, f'tools bottom at {w}x{h}: {metrics}')
            finally:
                ctx.close()


@unittest.skipUnless(os.environ.get('TEST_PHOTOPEA_LIVE') == '1', 'requires TEST_PHOTOPEA_LIVE=1')
class ImageOverlayLivePhotopeaTest(unittest.TestCase):
    def test_live_photopea_psd_roundtrip_layer_order_alpha_and_opacity(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src_psd = _make_roundtrip_source_psd(tmp / 'ep01_src.psd', size=(600, 800))
            page = psd_import.import_psd_file(src_psd, tmp / 'extracted')

            # Add transparent PNG Credit_Banner overlay
            ov_path = tmp / 'Credit_Banner.png'
            ov_path.write_bytes(_make_transparent_credit_png((240, 90), color=(220, 38, 127, 255)))
            page.image_overlays = [
                normalize_image_overlay({
                    'id': 'ov_live_1',
                    'name': 'Credit_Banner',
                    'image_path': str(ov_path),
                    'x': 180.0,
                    'y': 640.0,
                    'width': 240.0,
                    'height': 90.0,
                    'rotation': 0.0,
                    'opacity': 78,
                    'visible': True,
                })
            ]

            # Add Thai text bubble
            orig_im = core.load_image(page.path)
            b = Bubble(
                box=[120, 120, 480, 280],
                text='안녕',
                translation='สวัสดีจาก Photopea!',
                lines=[],
                score=0.99,
                frame_type='normal',
                font_choice=FONT_NAME,
            )
            b.text_layer = layout_text(orig_im, b, b.translation, font_choice=FONT_NAME)
            page.bubbles = [b]

            out_psd = tmp / 'ep01_out.psd'
            rep = pe.export_psd(orig_im, page, out_psd, backend='photopea')
            self.assertTrue(rep.get('ok'), rep)
            self.assertTrue(out_psd.is_file())

            # Inspect exported PSD with psd-tools (iterates BOTTOM -> TOP!)
            psd = PSDImage.open(out_psd)
            top_layers = list(psd)
            names = [l.name for l in top_layers]
            self.assertGreaterEqual(len(top_layers), 4, f'Unexpected layers: {names}')

            idx_orig = next((i for i, l in enumerate(top_layers) if l.name == 'ต้นฉบับ'), -1)
            idx_inpaint = next((i for i, l in enumerate(top_layers) if l.name.lower() == 'inpaint'), -1)
            idx_credit = next((i for i, l in enumerate(top_layers) if l.name == 'Credit_Banner'), -1)
            idx_text_grp = next((i for i, l in enumerate(top_layers) if l.name == 'TEXT - Thai'), -1)

            self.assertGreaterEqual(idx_orig, 0, f'Missing ต้นฉบับ in {names}')
            self.assertGreaterEqual(idx_inpaint, 0, f'Missing inpaint in {names}')
            self.assertGreaterEqual(idx_credit, 0, f'Missing Credit_Banner in {names}')
            self.assertGreaterEqual(idx_text_grp, 0, f'Missing TEXT - Thai in {names}')

            # Mandatory strict bottom-to-top Z-order: ต้นฉบับ (hidden) < inpaint < Credit_Banner < TEXT - Thai
            self.assertLess(idx_orig, idx_inpaint, f'Order mismatch: {names}')
            self.assertEqual(idx_credit, idx_inpaint + 1, f'Credit_Banner must be immediately above inpaint: {names}')
            self.assertGreater(idx_text_grp, idx_credit, f'TEXT - Thai must be above Credit_Banner: {names}')

            self.assertFalse(top_layers[idx_orig].visible)
            self.assertTrue(top_layers[idx_inpaint].visible)

            credit_lyr = top_layers[idx_credit]
            self.assertTrue(credit_lyr.visible)
            # Opacity 78% -> ~199/255
            expected_op = round(78 * 255 / 100)
            self.assertAlmostEqual(credit_lyr.opacity, expected_op, delta=3)
            # Cropped rounded rect inside (240, 90) has 16px left/right margin & 12px top/bottom margin
            # So visible non-transparent bounds should be around left=196, top=652, width=208, height=66
            self.assertAlmostEqual(credit_lyr.left, 180 + 16, delta=3)
            self.assertAlmostEqual(credit_lyr.top, 640 + 12, delta=3)
            self.assertAlmostEqual(credit_lyr.width, 240 - 32, delta=3)
            self.assertAlmostEqual(credit_lyr.height, 90 - 24, delta=3)
            # Verify real PNG alpha transparency on rounded corners of Credit_Banner!
            c_rgba = credit_lyr.topil().convert('RGBA')
            alpha_arr = np.asarray(c_rgba.getchannel('A'))
            self.assertEqual(int(alpha_arr[0, 0]), 0, 'Corner pixel must remain transparent (PNG alpha preserved)')
            self.assertGreater(int(alpha_arr[c_rgba.height // 2, c_rgba.width // 2]), 240)

            # Verify editable TypeLayer inside TEXT - Thai
            text_children = list(top_layers[idx_text_grp])
            self.assertTrue(any(isinstance(ch, TypeLayer) for ch in text_children))


if __name__ == '__main__':
    unittest.main()
