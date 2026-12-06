"""Unit & Chromium browser tests for SSAA 2x-3x + Premultiplied LANCZOS text rendering and lossless PNG export."""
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

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import web_api as studio
from manhwa_ocr import Bubble, Page
from text_layout import (
    FONT_NAME,
    composite_rich_text_on_canvas,
    layout_text,
    render_rich_text_tile,
    resolve_font,
)
from windows_text import (
    TextRenderer,
    choose_ssaa_scale,
    downsample_rgba_premultiplied,
    rotate_rgba_premultiplied,
)


def _make_page_image(path: Path, size=(640, 960), bg=(235, 240, 248)):
    im = Image.new('RGB', size, bg)
    dr = ImageDraw.Draw(im)
    dr.ellipse((80, 100, 560, 340), fill=(255, 255, 255), outline=(25, 25, 25), width=4)
    im.save(path, format='PNG')
    return im


def _make_credit_png(size=(200, 76), color=(220, 20, 120, 255)) -> bytes:
    im = Image.new('RGBA', size, (0, 0, 0, 0))
    dr = ImageDraw.Draw(im)
    dr.rounded_rectangle((14, 10, size[0] - 14, size[1] - 10), radius=16, fill=color)
    dr.rectangle((44, 24, size[0] - 44, size[1] - 24), fill=(255, 255, 255, 255))
    buf = io.BytesIO()
    im.save(buf, format='PNG')
    return buf.getvalue()


class SsaaTextAndPngExportUnitTests(unittest.TestCase):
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

    def tearDown(self):
        studio.ROOT = self._orig_root
        studio.STYLE_LIBRARY_PATH = self._orig_lib
        studio.LIBRARY_ASSETS_DIR = self._orig_assets
        studio._PROJECT_CACHE.clear()
        studio._BASE_IMAGE_CACHE.clear()
        studio._IMAGE_BYTES_CACHE.clear()
        self._tmp.cleanup()

    def test_choose_ssaa_scale_small_vs_large_fonts(self):
        for sz in (12, 28, 36, 42, 59, 59.9):
            self.assertEqual(choose_ssaa_scale(sz), 3, f'Expected 3x SSAA for {sz}px')
        for sz in (60, 64, 72, 120, 220):
            self.assertEqual(choose_ssaa_scale(sz), 2, f'Expected 2x SSAA for {sz}px')

    def test_ssaa_thai_28_to_42px_anti_aliasing_smoothness_and_1to1_layout(self):
        sample = 'ทำยังไงดีล่ะ หัวหน้าเหลยหมิง'
        multiline = 'ทำยังไงดีล่ะ\nหัวหน้าเหลยหมิง'
        info = resolve_font(FONT_NAME)

        for sz in (28, 36, 42):
            with TextRenderer(sz, info.path, info.family, info.weight, info.italic) as r:
                t1 = r.render_rich([sample], base_color=(20, 20, 20), ssaa=1)
                ts = r.render_rich([sample], base_color=(20, 20, 20), ssaa='auto')

            a1 = np.asarray(t1.getchannel('A'))
            as_ = np.asarray(ts.getchannel('A'))
            # GDI 1x ANTIALIASED_QUALITY has only 16 grayscale alpha levels; 3x SSAA + LANCZOS yields near full 256 levels
            uniq_1x = len(np.unique(a1))
            uniq_ssaa = len(np.unique(as_))
            self.assertLessEqual(uniq_1x, 20)
            self.assertGreater(uniq_ssaa, 120, f'Expected smooth anti-aliased curve gradation at {sz}px, got {uniq_ssaa}')

            # Height must stay 1:1 (within ±2px)
            self.assertAlmostEqual(ts.height, t1.height, delta=2, msg=f'Height mismatch at {sz}px')
            # Width stays closely proportional (3x reduces 1x integer hinting drift)
            self.assertLess(abs(ts.width - t1.width) / max(1, t1.width), 0.14)

            # Multi-line Auto Leading 120% must match 1:1
            with TextRenderer(sz, info.path, info.family, info.weight, info.italic) as r:
                m1 = r.render_rich(multiline.split('\n'), base_color=(20, 20, 20), ssaa=1)
                ms = r.render_rich(multiline.split('\n'), base_color=(20, 20, 20), ssaa='auto')
            self.assertAlmostEqual(ms.height, m1.height, delta=3, msg=f'Auto Leading 120% height mismatch at {sz}px')

        # Verify canvas center alignment matches 1:1 between 1x and SSAA
        c_1x = Image.new('RGBA', (560, 220), (255, 255, 255, 255))
        c_ss = Image.new('RGBA', (560, 220), (255, 255, 255, 255))
        layer = {
            'text': sample,
            'font_size': 36,
            'font_choice': FONT_NAME,
            'alignment': 'center',
            'color': [15, 15, 15],
            'box': [60.0, 60.0, 500.0, 160.0],
        }
        self.assertTrue(composite_rich_text_on_canvas(c_1x, layer, ssaa=1))
        self.assertTrue(composite_rich_text_on_canvas(c_ss, layer, ssaa='auto'))
        ink_1x = np.asarray(c_1x.convert('RGB')).mean(axis=2) < 200
        ink_ss = np.asarray(c_ss.convert('RGB')).mean(axis=2) < 200
        ys1, xs1 = np.nonzero(ink_1x)
        yss, xss = np.nonzero(ink_ss)
        self.assertAlmostEqual(float(xs1.mean()), float(xss.mean()), delta=2.0)
        self.assertAlmostEqual(float(ys1.mean()), float(yss.mean()), delta=2.0)

    def test_premultiplied_alpha_eliminates_black_and_white_halo_artifacts(self):
        sample = 'ทำยังไงดีล่ะ หัวหน้าเหลยหมิง'
        for rot in (0.0, 14.5):
            # 1) Pure WHITE text -> zero dark fringe on edge pixels & zero darkening on white background
            white_layer = {
                'text': sample,
                'font_size': 34,
                'font_choice': FONT_NAME,
                'alignment': 'center',
                'color': [255, 255, 255],
                'rotation': rot,
                'box': [40.0, 60.0, 520.0, 200.0],
            }
            wtile = render_rich_text_tile(white_layer)
            self.assertIsNotNone(wtile)
            warr = np.asarray(wtile)
            edge_mask = (warr[:, :, 3] > 0) & (warr[:, :, 3] < 255)
            self.assertTrue(edge_mask.any())
            self.assertGreaterEqual(int(warr[edge_mask, :3].min()), 253, f'Dark fringe detected on white text (rot={rot})')

            white_bg = Image.new('RGBA', (560, 260), (255, 255, 255, 255))
            composite_rich_text_on_canvas(white_bg, white_layer)
            self.assertEqual(int(np.asarray(white_bg.convert('RGB')).min()), 255)

            # 2) Pure BLACK text -> zero white fringe on edge pixels & zero brightening on black background
            black_layer = dict(white_layer, color=[0, 0, 0])
            btile = render_rich_text_tile(black_layer)
            barr = np.asarray(btile)
            bedge = (barr[:, :, 3] > 0) & (barr[:, :, 3] < 255)
            self.assertTrue(bedge.any())
            self.assertLessEqual(int(barr[bedge, :3].max()), 2, f'White fringe detected on black text (rot={rot})')

            black_bg = Image.new('RGBA', (560, 260), (0, 0, 0, 255))
            composite_rich_text_on_canvas(black_bg, black_layer)
            self.assertEqual(int(np.asarray(black_bg.convert('RGB')).max()), 0)

            # 3) Vivid RED text -> edge pixels retain pure red without gray/black premultiply contamination
            red_layer = dict(white_layer, color=[239, 68, 68])
            rtile = render_rich_text_tile(red_layer)
            rarr = np.asarray(rtile)
            redge = (rarr[:, :, 3] > 0) & (rarr[:, :, 3] < 255)
            self.assertTrue(redge.any())
            self.assertGreaterEqual(int(rarr[redge, 0].min()), 236)
            self.assertLessEqual(int(rarr[redge, 1].max()), 71)
            self.assertLessEqual(int(rarr[redge, 2].max()), 71)

        # Direct unit check of downsample_rgba_premultiplied & rotate_rgba_premultiplied
        sq = Image.new('RGBA', (90, 90), (0, 0, 0, 0))
        ImageDraw.Draw(sq).ellipse((15, 15, 75, 75), fill=(255, 255, 255, 255))
        rot_sq = rotate_rgba_premultiplied(sq, 22.5)
        down_sq = downsample_rgba_premultiplied(rot_sq, (30, 30))
        darr = np.asarray(down_sq)
        dm = darr[:, :, 3] > 0
        self.assertTrue(dm.any())
        self.assertGreaterEqual(int(darr[dm, :3].min()), 253)

    def test_ssaa_all_4_fx_inline_spans_hearts_rotation_and_speed(self):
        txt = 'ทำยังไงดีล่ะ หัวหน้าเหลยหมิง ♥ ♡'
        idx_name = txt.index('หัวหน้าเหลยหมิง')
        idx_heart = txt.index('♥')
        layer = {
            'text': txt,
            'font_size': 36,
            'font_choice': FONT_NAME,
            'alignment': 'center',
            'color': [25, 25, 25],
            'rotation': -6.0,
            'box': [40.0, 80.0, 620.0, 220.0],
            'color_spans': [
                {'start': idx_name, 'end': idx_name + len('หัวหน้าเหลยหมิง'), 'size': 44, 'color': '#ef4444'},
                {'start': idx_heart, 'end': idx_heart + 1, 'color': '#ec4899'},
            ],
            'stroke': {'enabled': True, 'color': [255, 255, 255], 'size': 3, 'position': 'outside', 'opacity': 100, 'blend_mode': 'Normal'},
            'color_overlay': {'enabled': True, 'color': '#f59e0b', 'blend_mode': 'normal', 'opacity': 20},
            'gradient': {
                'enabled': True,
                'start_color': [255, 240, 120],
                'end_color': [230, 60, 40],
                'stops': [{'pos': 0, 'color': '#FFF078'}, {'pos': 100, 'color': '#E63C28'}],
                'angle': 90,
                'scale': 100,
                'opacity': 50,
                'reverse': False,
                'style': 'linear',
                'blend_mode': 'normal',
                'align_with_layer': True,
            },
            'outer_glow': {'enabled': True, 'color': '#38bdf8', 'blend_mode': 'screen', 'opacity': 75, 'spread': 10, 'size': 10},
        }
        # Compare stroke smoothness: 3x SSAA produces much smoother stroke alpha than 1x
        stroke_only = dict(layer, rotation=0.0, color_overlay={'enabled': False}, gradient={'enabled': False}, outer_glow={'enabled': False})
        st_1x = render_rich_text_tile(stroke_only, ssaa=1)
        st_ss = render_rich_text_tile(stroke_only, ssaa='auto')
        self.assertGreater(
            len(np.unique(np.asarray(st_ss.getchannel('A')))),
            len(np.unique(np.asarray(st_1x.getchannel('A')))) * 3,
        )

        # Full 4-FX composite speed check
        canvas = Image.new('RGBA', (660, 300), (40, 45, 60, 255))
        t0 = time.perf_counter()
        ok = composite_rich_text_on_canvas(canvas, layer)
        elapsed = time.perf_counter() - t0
        self.assertTrue(ok)
        self.assertLess(elapsed, 0.5, f'SSAA 4-FX composite too slow: {elapsed:.3f}s')

    def test_png_export_lossless_scope_current_all_and_overlay_toggle(self):
        key = 'png_export_test'
        pdir = studio.ROOT / key
        pdir.mkdir(parents=True, exist_ok=True)
        pages = []
        for idx in range(2):
            img_p = pdir / f'p{idx + 1:02d}.png'
            im = _make_page_image(img_p)
            b = Bubble(
                box=[90, 120, 550, 320],
                text='어떡하지',
                translation='ทำยังไงดีล่ะ หัวหน้าเหลยหมิง',
                lines=[],
                score=0.99,
                frame_type='normal',
                font_choice=FONT_NAME,
            )
            layer = layout_text(im, b, b.translation, font_choice=FONT_NAME)
            layer['font_size'] = 34
            layer['color'] = [25, 35, 160]
            layer['color_spans'] = [{'start': 0, 'end': 12, 'color': '#dc2626'}]
            layer['stroke'] = {'enabled': True, 'color': [255, 255, 255], 'size': 3, 'position': 'outside', 'blend_mode': 'Normal', 'opacity': 100}
            layer['outer_glow'] = {'enabled': True, 'color': '#facc15', 'opacity': 70, 'spread': 10, 'size': 8, 'blend_mode': 'screen'}
            b.text_layer = layer
            pages.append(Page(str(img_p), [b], processed=True))
        studio.save(key, 'png_chapter', pages, {})

        # Add credit overlay on page 0
        studio._add_page_overlay_impl(
            key, 0,
            raw_bytes=_make_credit_png((200, 76), color=(220, 20, 120, 255)),
            meta={'name': 'Credit_Logo', 'x': 60, 'y': 740, 'width': 200, 'height': 76, 'opacity': 100},
        )

        def _wait_export(payload):
            job_id = studio.export(key, payload)
            for _ in range(120):
                pr = studio.progress(job_id)
                if pr.get('done'):
                    return pr
                time.sleep(0.05)
            self.fail('PNG export job timed out')

        # 1) scope='current' with overlays + SSAA Thai text + fx -> lossless bit-exact PNG!
        out_cur = self.tmp / 'png_cur'
        pr_cur = _wait_export({
            'format': 'png',
            'scope': 'current',
            'page_index': 0,
            'include_overlays': True,
            'destination': str(out_cur),
        })
        self.assertFalse(pr_cur.get('error'), pr_cur)
        self.assertEqual(pr_cur['files'], ['01.png'])
        png0 = Path(pr_cur['paths'][0])
        self.assertTrue(png0.is_file())

        reloaded_pages, _ = studio.load(key)
        expected_rgb = studio.render_page_for_jpg(reloaded_pages[0], include_overlays=True)
        with Image.open(png0) as im_p:
            self.assertEqual(im_p.format, 'PNG')
            self.assertEqual(im_p.mode, 'RGB')
            self.assertEqual(im_p.size, (640, 960))
            arr = np.asarray(im_p)
            # 100% lossless bit-for-bit match against rendered SSAA output!
            self.assertTrue(np.array_equal(arr, np.asarray(expected_rgb)), 'PNG export must be 100% lossless')
            # Credit overlay badge pixel at (85, 760) is vivid magenta
            px_ov = arr[760, 85]
            self.assertGreater(int(px_ov[0]), 200)
            self.assertLess(int(px_ov[1]), 40)
            # Transparent corner at (62, 742) remains exact clean background (235, 240, 248)
            self.assertEqual(tuple(int(v) for v in arr[742, 62]), (235, 240, 248))
            # Thai text ink exists inside bubble
            bubble_crop = arr[130:310, 100:540]
            self.assertLess(int(bubble_crop.min()), 80)

        # 2) scope='current' with include_overlays=False (clean image only)
        out_clean = self.tmp / 'png_clean_only'
        pr_clean = _wait_export({
            'format': 'png',
            'scope': 'current',
            'page_index': 0,
            'include_overlays': False,
            'destination': str(out_clean),
        })
        self.assertFalse(pr_clean.get('error'), pr_clean)
        with Image.open(pr_clean['paths'][0]) as im_c:
            self.assertEqual(im_c.format, 'PNG')
            arr_c = np.asarray(im_c)
            self.assertEqual(tuple(int(v) for v in arr_c[760, 85]), (235, 240, 248))

        # 3) scope='all' exports both pages as PNG
        out_all = self.tmp / 'png_all'
        pr_all = _wait_export({
            'format': 'png',
            'scope': 'all',
            'include_overlays': True,
            'destination': str(out_all),
        })
        self.assertFalse(pr_all.get('error'), pr_all)
        self.assertEqual(pr_all['files'], ['01.png', '02.png'])
        for p_str in pr_all['paths']:
            with Image.open(p_str) as im_a:
                self.assertEqual(im_a.format, 'PNG')
                self.assertEqual(im_a.size, (640, 960))


@unittest.skipUnless(os.environ.get('TEST_STUDIO_BROWSER') == '1', 'requires TEST_STUDIO_BROWSER=1')
class PngExportBrowserTests(unittest.TestCase):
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

        cls.proj_key = 'browser_png_proj'
        pdir = studio.ROOT / cls.proj_key
        pdir.mkdir(parents=True, exist_ok=True)
        pages = []
        for idx in range(2):
            img_p = pdir / f'page_{idx + 1:02d}.png'
            im = _make_page_image(img_p, size=(640, 960))
            b = Bubble(
                box=[90, 120, 550, 320],
                text='어떡하지',
                translation='ทำยังไงดีล่ะ หัวหน้าเหลยหมิง',
                lines=[],
                score=0.99,
                frame_type='normal',
                font_choice=FONT_NAME,
            )
            layer = layout_text(im, b, b.translation, font_choice=FONT_NAME)
            layer['font_size'] = 34
            layer['stroke'] = {'enabled': True, 'color': [255, 255, 255], 'size': 3, 'position': 'outside', 'blend_mode': 'Normal', 'opacity': 100}
            b.text_layer = layer
            pages.append(Page(str(img_p), [b], processed=True))
        studio.save(cls.proj_key, 'BrowserPngChapter', pages, {})
        studio._add_page_overlay_impl(
            cls.proj_key, 0,
            raw_bytes=_make_credit_png((200, 76), color=(220, 20, 120, 255)),
            meta={'name': 'Credit_Logo', 'x': 60, 'y': 740, 'width': 200, 'height': 76, 'opacity': 100},
        )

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
        cls._tmp.cleanup()

    def test_browser_export_png_modal_command_palette_and_downloads(self):
        ctx = self.browser.new_context(viewport={'width': 1366, 'height': 768})
        pg = ctx.new_page()
        try:
            pg.add_init_script(f"localStorage.setItem('studio-project', {json.dumps(self.proj_key)});")
            pg.goto(self.base_url, wait_until='networkidle')
            pg.wait_for_selector('#stage img#art', timeout=15000)
            pg.wait_for_function("() => document.querySelectorAll('#overlay .bubble').length > 0", timeout=15000)

            # 1) Open Command Palette (Ctrl+K) and pick ส่งออก PNG
            pg.keyboard.press('Control+k')
            pg.wait_for_selector('#dialog[open]', timeout=5000)
            pg.fill('#modal input', 'PNG')
            pal_text = pg.locator('#modal .pal-item').first.text_content()
            self.assertIn('PNG', pal_text)
            pg.click('#modal .pal-item')
            pg.wait_for_selector('#format', timeout=5000)

            # 2) Verify PNG modal state: Backend & JPG Quality hidden, overlays checkbox visible & checked
            self.assertEqual(pg.input_value('#format'), 'png')
            self.assertTrue(pg.is_hidden('#exportBackendRow'))
            self.assertTrue(pg.is_hidden('#exportFxRow'))
            self.assertTrue(pg.is_hidden('#exportJpgQualityWrap'))
            self.assertTrue(pg.is_hidden('#jpgQuality'))
            self.assertTrue(pg.is_visible('#exportJpgOpts'))
            self.assertTrue(pg.is_visible('#jpgIncludeOverlays'))
            self.assertTrue(pg.is_checked('#jpgIncludeOverlays'))

            # Toggle to JPG and back to PNG to verify dynamic visibility
            pg.select_option('#format', 'jpg')
            self.assertTrue(pg.is_visible('#jpgQuality'))
            pg.select_option('#format', 'png')
            self.assertTrue(pg.is_hidden('#jpgQuality'))
            self.assertTrue(pg.is_visible('#jpgIncludeOverlays'))

            # 3) Export scope='current' -> 01.png and verify downloaded PNG pixels!
            pg.select_option('#exportScope', 'current')
            pg.click('#exportSubmitBtn')
            pg.wait_for_selector('#exportStatus.export-ok', timeout=15000)
            links_cur = pg.locator('#exportResult a').all_text_contents()
            self.assertEqual(links_cur, ['01.png'])
            href0 = pg.locator('#exportResult a').first.get_attribute('href')
            resp0 = pg.request.get(self.base_url + href0)
            self.assertEqual(resp0.status, 200)
            with Image.open(io.BytesIO(resp0.body())) as im0:
                self.assertEqual(im0.format, 'PNG')
                self.assertEqual(im0.size, (640, 960))
                arr0 = np.asarray(im0)
                # Credit overlay magenta badge present
                self.assertGreater(int(arr0[760, 85, 0]), 200)
                self.assertLess(int(arr0[760, 85, 1]), 40)
                # Thai text rendered inside bubble
                self.assertLess(int(arr0[130:310, 100:540].min()), 80)

            # 4) Export scope='all' -> 01.png, 02.png
            pg.select_option('#exportScope', 'all')
            pg.click('#exportSubmitBtn')
            pg.wait_for_function("() => document.querySelectorAll('#exportResult a').length === 2", timeout=15000)
            links_all = pg.locator('#exportResult a').all_text_contents()
            self.assertEqual(links_all, ['01.png', '02.png'])
            for idx in range(2):
                href = pg.locator('#exportResult a').nth(idx).get_attribute('href')
                resp = pg.request.get(self.base_url + href)
                self.assertEqual(resp.status, 200)
                with Image.open(io.BytesIO(resp.body())) as im_a:
                    self.assertEqual(im_a.format, 'PNG')
                    self.assertEqual(im_a.size, (640, 960))
        finally:
            ctx.close()


if __name__ == '__main__':
    unittest.main()
