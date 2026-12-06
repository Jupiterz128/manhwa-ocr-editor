import io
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
import text_layout as tl
import web_api as studio
from manhwa_ocr import Bubble, Page


class _FakeDetector:
    def __init__(self, rows):
        self._rows = list(rows)
        self.last_error = None
        self.calls = 0

    def scan(self, image, gpu=False):
        self.calls += 1
        return list(self._rows)


class _FakeLamaCleaner:
    """Deterministic stub simulating lama_large_512px inpainting (fills masked area with dark bg)."""
    def __init__(self, fill_rgb=(32, 38, 48)):
        self.fill_rgb = np.array(fill_rgb, dtype=np.uint8)
        self.methods_seen = []
        self.boxes_seen = []

    def clean(self, region, method='auto', color=None, cancel=None):
        self.methods_seen.append(method)
        self.boxes_seen.append(list(region.box))
        arr = np.asarray(region.image.convert('RGB')).copy()
        mask = ((region.mask > 0) & (region.safe > 0)).astype(np.uint8) * 255
        arr[mask > 0] = self.fill_rgb
        return Image.fromarray(arr), mask, method


class SfxCleanUnitTests(unittest.TestCase):
    def test_static_ui_contracts_and_clean_floating_mask_bar(self):
        root = Path(__file__).resolve().parent.parent / 'web'
        html = (root / 'index.html').read_text(encoding='utf-8')
        css = (root / 'studio.css').read_text(encoding='utf-8')
        js = (root / 'studio.js').read_text(encoding='utf-8')

        # Floating Mask Bar (#cleanPanel) MUST NOT have any SFX buttons/sliders added
        cp_start = html.index('id="cleanPanel"')
        cp_end = html.index('id="cropBar"', cp_start)
        clean_panel_html = html[cp_start:cp_end]
        self.assertNotIn('sfx', clean_panel_html.lower())
        self.assertNotIn('SFX', clean_panel_html)
        self.assertNotIn('glow', clean_panel_html.lower())

        # Single Top Bar button + dropdown menu + localStorage + Command Palette
        self.assertIn('id="sfxMenu"', html)
        self.assertIn('id="sfxGlowRange"', html)
        self.assertIn('id="sfxIncludeFloating"', html)
        self.assertIn('id="sfxScanPageBtn"', html)
        self.assertIn('id="sfxCleanAllBtn"', html)
        self.assertIn('.btn-sfx{', css)
        self.assertIn('.sfx-menu{', css)
        self.assertIn("SFX_GLOW_STORAGE_KEY='manhwa_sfx_glow_px'", js)
        self.assertIn("sfxBtn.id='sfxMenuBtn'", js)
        self.assertIn('✨ คลีน SFX ▾', js)
        self.assertIn('sfxMaskPage:', js)
        self.assertIn('sfxCleanAll:', js)

    def test_detect_sfx_filters_classes_and_skips_speech_bubbles(self):
        im = Image.new('RGB', (800, 1200), (28, 32, 42))
        speech_bubble = Bubble(
            box=[100, 100, 320, 260],
            text='Hello',
            translation='สวัสดี',
            frame_type='normal',
        )
        fake = _FakeDetector([
            ([420, 140, 140, 80], 0.88, 'SFX'),           # valid SFX
            ([115, 115, 160, 110], 0.91, 'SFX'),          # overlaps existing speech bubble -> MUST SKIP
            ([420, 360, 130, 70], 0.85, 'OT'),            # floating OT (included only if include_floating=True)
            ([420, 500, 120, 65], 0.82, 'ST'),            # floating ST (included only if include_floating=True)
            ([120, 700, 200, 120], 0.95, 'Speech bubble'),# non-SFX class -> MUST SKIP
            ([500, 800, 100, 60], 0.20, 'SFX'),           # below threshold -> MUST SKIP
        ])

        only_sfx = tl.detect_sfx_boxes(im, [speech_bubble], include_floating=False, detector=fake)
        self.assertEqual(len(only_sfx), 1)
        self.assertEqual(only_sfx[0]['label'], 'SFX')
        self.assertEqual(only_sfx[0]['box'], [420, 140, 560, 220])

        with_floating = tl.detect_sfx_boxes(im, [speech_bubble], include_floating=True, detector=fake)
        self.assertEqual([h['label'] for h in with_floating], ['SFX', 'OT', 'ST'])

    def test_build_sfx_mask_glow_expansion_and_bubble_protection(self):
        im = Image.new('RGB', (500, 400), (30, 34, 44))
        dr = ImageDraw.Draw(im)
        # Bright glowing SFX strokes inside [140, 120, 260, 200]
        dr.rectangle((165, 140, 235, 180), fill=(255, 240, 210))
        # Adjacent speech bubble right beside SFX
        protected = [[255, 110, 380, 230]]

        mask0 = bc.build_sfx_mask(im, [[140, 120, 260, 200]], glow_expand_px=0, protected_boxes=protected)
        mask10 = bc.build_sfx_mask(im, [[140, 120, 260, 200]], glow_expand_px=10, protected_boxes=protected)
        mask24 = bc.build_sfx_mask(im, [[140, 120, 260, 200]], glow_expand_px=24, protected_boxes=protected)

        c0 = int(np.count_nonzero(mask0))
        c10 = int(np.count_nonzero(mask10))
        c24 = int(np.count_nonzero(mask24))
        self.assertGreater(c0, 500)
        self.assertGreater(c10, c0 * 1.35, f'Expected +10px glow expansion to enlarge mask: c0={c0}, c10={c10}')
        self.assertGreater(c24, c10)

        # Verify mask10 expands outward beyond original glyph on the non-protected left side
        ys0, xs0 = np.nonzero(mask0)
        ys10, xs10 = np.nonzero(mask10)
        self.assertLessEqual(int(xs10.min()), int(xs0.min()) - 8)
        self.assertLessEqual(int(ys10.min()), int(ys0.min()) - 8)

        # Protected speech bubble region MUST remain 100% unmasked even at glow_expand_px=24
        self.assertEqual(int(np.count_nonzero(mask24[110:230, 255:380])), 0)

    def test_split_mask_cluster_boxes_separates_distant_sfx_on_tall_strip(self):
        mask = np.zeros((2800, 720), dtype=np.uint8)
        mask[120:210, 150:290] = 255
        mask[2400:2520, 340:500] = 255
        clusters = bc.split_mask_cluster_boxes(mask)
        self.assertEqual(len(clusters), 2)
        self.assertEqual(clusters[0], [150, 120, 290, 210])
        self.assertEqual(clusters[1], [340, 2400, 500, 2520])

    def test_api_sfx_mask_and_sfx_clean_all_on_psd_like_project(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'studio'):
            orig_path = Path(tmp) / '01_orig.png'
            clean_path = Path(tmp) / '01_inpaint.png'
            im = Image.new('RGB', (600, 700), (32, 38, 48))
            dr = ImageDraw.Draw(im)
            # Speech bubble on top-left
            dr.rounded_rectangle((40, 40, 220, 160), radius=16, fill=(255, 255, 255))
            # Red/yellow SFX on lower-right
            dr.rectangle((340, 380, 490, 470), fill=(255, 64, 64))
            im.save(orig_path)
            im.save(clean_path)

            b = Bubble(box=[40, 40, 220, 160], text='Hi', translation='สวัสดี', frame_type='normal')
            p = Page(str(orig_path), [b], clean_path=str(clean_path), source_psd_path=str(Path(tmp) / 'ep01.psd'), inpaint_layer_name='inpaint')
            key = 'psdsfx'
            studio.save(key, 'ep01.psd', [p], {})

            # 1) No SFX case -> count=0 with clear Thai message
            with patch.object(studio, 'detect_sfx_boxes', return_value=[]):
                empty_res = studio.sfx_mask_page(key, 0, {'glow_expand_px': 10, 'include_floating': False})
            self.assertEqual(empty_res['count'], 0)
            self.assertFalse(empty_res['has_mask'])
            self.assertIn('ไม่พบ', empty_res['note'])

            # 2) SFX detected -> creates freehand mask session & serves purple mask_alpha
            hits = [{'box': [320, 360, 510, 490], 'score': 0.92, 'label': 'SFX'}]
            with patch.object(studio, 'detect_sfx_boxes', return_value=hits):
                mask_res = studio.sfx_mask_page(key, 0, {'glow_expand_px': 10, 'include_floating': False, 'session_token': 7})
            self.assertEqual(mask_res['count'], 1)
            self.assertTrue(mask_res['has_mask'])
            self.assertTrue(mask_res['freehand'])
            sess = studio.mask_sessions.get((key, 0, studio.FREEHAND_MASK_ID))
            self.assertIsNotNone(sess)
            self.assertTrue(sess['has_strokes'])
            self.assertGreater(int(np.count_nonzero(sess['region'].mask)), 0)

            alpha_resp = studio.image(key, 0, view='mask_alpha', bid=studio.FREEHAND_MASK_ID)
            alpha_im = Image.open(io.BytesIO(alpha_resp.body)).convert('RGBA')
            alpha_arr = np.asarray(alpha_im)[:, :, 3]
            self.assertGreater(int(np.count_nonzero(alpha_arr[370:480, 330:500])), 5000)

            # 3) sfx-clean-all cleans with lama onto clean_patches (bubble_id='') without adding empty bubbles
            fake_cleaner = _FakeLamaCleaner(fill_rgb=(32, 38, 48))
            with patch.object(studio, 'detect_sfx_boxes', return_value=hits), \
                 patch.object(studio, 'get_cleaner', return_value=fake_cleaner):
                clean_res = studio.sfx_clean_all(key, {'glow_expand_px': 10, 'include_floating': False})
            self.assertEqual(clean_res['total_sfx'], 1)
            self.assertEqual(clean_res['cleaned_pages'], 1)
            self.assertEqual(fake_cleaner.methods_seen, ['lama'])

            pages_after, _ = studio.load(key)
            self.assertEqual(len(pages_after[0].bubbles), 1, 'SFX clean must NOT create any new empty bubble!')
            self.assertEqual(len(pages_after[0].clean_patches), 1)
            self.assertEqual(pages_after[0].clean_patches[0].get('bubble_id'), '')

            cleaned_im = studio._page_clean_image(pages_after[0])
            cleaned_arr = np.asarray(cleaned_im)
            # Red SFX pixel (255,64,64) was cleaned to dark background (32,38,48)
            self.assertLess(int(cleaned_arr[420, 415, 0]), 60)
            # Speech bubble white pixel remains completely untouched
            self.assertGreater(int(cleaned_arr[100, 120, 0]), 245)


@unittest.skipUnless(os.getenv('TEST_STUDIO_BROWSER') == '1', 'requires Chromium')
class SfxCleanBrowserTests(unittest.TestCase):
    def test_sfx_topbar_dropdown_glow_slider_freehand_review_clean_all_and_responsive(self):
        import uvicorn
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'studio'):
            img_path = Path(tmp) / 'sfx_page.png'
            im = Image.new('RGB', (720, 900), (32, 38, 48))
            dr = ImageDraw.Draw(im)
            dr.rounded_rectangle((60, 70, 280, 190), radius=18, fill=(255, 255, 255))
            dr.rectangle((380, 420, 560, 520), fill=(255, 70, 70))
            im.save(img_path)

            b = Bubble(box=[60, 70, 280, 190], text='HI', translation='สวัสดีครับ', frame_type='normal')
            b.text_layer = tl.layout_text(im, b)
            p = Page(str(img_path), [b], clean_path=str(img_path), source_psd_path=str(Path(tmp) / 'ep01.psd'), inpaint_layer_name='inpaint')
            key = 'sfxbrowser'
            studio.save(key, 'ep01.psd', [p], {})

            hits = [{'box': [360, 400, 580, 540], 'score': 0.94, 'label': 'SFX'}]
            fake_cleaner = _FakeLamaCleaner(fill_rgb=(32, 38, 48))

            with patch.object(studio, 'detect_sfx_boxes', return_value=hits), \
                 patch.object(studio, 'get_cleaner', return_value=fake_cleaner):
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
                        port = sock.getsockname()[1]

                        with sync_playwright() as pw:
                            browser = pw.chromium.launch()
                            ctx = browser.new_context(viewport={'width': 1920, 'height': 1080}, device_scale_factor=1)
                            tab = ctx.new_page()
                            errors = []
                            tab.on('pageerror', lambda err: errors.append(str(err)))
                            tab.add_init_script(f"localStorage.setItem('studio-project', '{key}');")
                            tab.goto(f'http://127.0.0.1:{port}/', wait_until='networkidle')
                            tab.locator('#sfxMenuBtn').wait_for(state='visible', timeout=15000)

                            # 1) Verify Top Bar placement right next to 3 Clean & zero SFX clutter in Floating Mask Bar
                            placement = tab.evaluate(
                                """() => {
                                  const modes = Array.from(document.querySelectorAll('#modes button')).map(b => b.textContent.trim());
                                  const cleanPanelHtml = document.getElementById('cleanPanel').innerHTML.toLowerCase();
                                  return { modes, hasSfxInCleanPanel: cleanPanelHtml.includes('sfx') || cleanPanelHtml.includes('glow') };
                                }"""
                            )
                            self.assertFalse(placement['hasSfxInCleanPanel'])
                            self.assertTrue(placement['modes'][-1].startswith('✨ คลีน SFX'))
                            self.assertTrue(placement['modes'][-2].startswith('3 Clean'))

                            # 2) Open dropdown, adjust glow slider -> persists in localStorage across reload
                            tab.locator('#sfxMenuBtn').click()
                            tab.locator('#sfxMenu').wait_for(state='visible')
                            self.assertEqual(tab.locator('#sfxGlowVal').text_content(), '+14 px')
                            self.assertFalse(tab.locator('#sfxIncludeFloating').is_checked())

                            tab.evaluate(
                                """() => {
                                  const r = document.getElementById('sfxGlowRange');
                                  r.value = '16';
                                  r.dispatchEvent(new Event('input', { bubbles: true }));
                                }"""
                            )
                            self.assertEqual(tab.locator('#sfxGlowVal').text_content(), '+16 px')
                            self.assertEqual(tab.evaluate("() => localStorage.getItem('manhwa_sfx_glow_px')"), '16')

                            tab.reload(wait_until='networkidle')
                            tab.locator('#sfxMenuBtn').wait_for(state='visible', timeout=15000)
                            tab.locator('#sfxMenuBtn').click()
                            tab.locator('#sfxMenu').wait_for(state='visible')
                            self.assertEqual(tab.locator('#sfxGlowVal').text_content(), '+16 px')

                            # 3) Option 1: Scan SFX Mask on current page -> enters Freehand (J) mode with purple mask -> Enter applies!
                            tab.locator('#sfxScanPageBtn').click()
                            tab.locator('#cleanPanel.visible').wait_for(state='visible', timeout=15000)
                            self.assertIn('active', tab.locator('.t-remove').get_attribute('class') or '')

                            # Wait for mask_alpha bitmap to render onto #paint canvas
                            tab.wait_for_function(
                                """() => {
                                  const c = document.getElementById('paint');
                                  if (!c || c.width < 100 || c.dataset.ready !== 'yes') return false;
                                  const d = c.getContext('2d').getImageData(380, 420, 140, 80).data;
                                  let nonZero = 0;
                                  for (let i = 3; i < d.length; i += 4) if (d[i] > 20) nonZero++;
                                  return nonZero > 1000;
                                }""",
                                timeout=10000,
                            )

                            # Press Enter to apply freehand SFX clean directly onto inpaint layer
                            tab.keyboard.press('Enter')
                            tab.locator('#cleanPanel').wait_for(state='hidden', timeout=15000)
                            self.assertEqual(tab.locator('.bubble').count(), 1, 'Apply SFX mask must not create new bubbles')

                            # 4) Option 2: Auto scan & clean all pages -> green success toast & refreshes Text view
                            tab.locator('#sfxMenuBtn').click()
                            tab.locator('#sfxMenu').wait_for(state='visible')
                            tab.locator('#sfxCleanAllBtn').click()
                            tab.wait_for_function(
                                "() => document.getElementById('notice').classList.contains('notice-success') && document.getElementById('notice').textContent.includes('คลีนเอฟเฟกต์ (SFX) สำเร็จ')",
                                timeout=15000,
                            )
                            self.assertEqual(tab.locator('.bubble').count(), 1)

                            # 5) Command Palette (Ctrl+K) includes SFX commands
                            tab.keyboard.press('Control+k')
                            tab.locator('#modal .pal-item').first.wait_for(state='visible')
                            pal_txt = tab.locator('#modal').inner_text()
                            self.assertIn('สแกน Mask SFX หน้านี้', pal_txt)
                            self.assertIn('คลีน SFX ทั้งตอนอัตโนมัติ', pal_txt)
                            tab.locator('#close').click()
                            tab.locator('#dialog').wait_for(state='hidden')

                            # 6) Responsive check: Top Bar + #sfxMenu dropdown never overflow at 1280x720, 1366x768, 1920x1080
                            for vw, vh in ((1280, 720), (1366, 768), (1920, 1080)):
                                tab.set_viewport_size({'width': vw, 'height': vh})
                                tab.wait_for_timeout(80)
                                tab.locator('#sfxMenuBtn').click()
                                tab.locator('#sfxMenu').wait_for(state='visible')
                                tab.wait_for_timeout(50)
                                fit = tab.evaluate(
                                    """() => {
                                      const hdr = document.querySelector('header');
                                      const btn = document.getElementById('sfxMenuBtn').getBoundingClientRect();
                                      const menu = document.getElementById('sfxMenu').getBoundingClientRect();
                                      return {
                                        hdrOverflow: hdr.scrollWidth - hdr.clientWidth,
                                        btnRight: btn.right,
                                        menuLeft: menu.left,
                                        menuRight: menu.right,
                                        menuBottom: menu.bottom,
                                        vw: window.innerWidth,
                                        vh: window.innerHeight,
                                      };
                                    }"""
                                )
                                self.assertLessEqual(fit['hdrOverflow'], 1, f'{vw}x{vh} header overflow: {fit}')
                                self.assertLessEqual(fit['btnRight'], vw + 1, f'{vw}x{vh} sfxBtn clipped: {fit}')
                                self.assertGreaterEqual(fit['menuLeft'], 0, f'{vw}x{vh} sfxMenu left clip: {fit}')
                                self.assertLessEqual(fit['menuRight'], vw + 1, f'{vw}x{vh} sfxMenu right clip: {fit}')
                                self.assertLessEqual(fit['menuBottom'], vh + 1, f'{vw}x{vh} sfxMenu bottom clip: {fit}')
                                tab.keyboard.press('Escape')
                                tab.locator('#sfxMenu').wait_for(state='hidden')

                            self.assertEqual(errors, [], f'Unexpected JS page errors: {errors}')
                            ctx.close()
                            browser.close()
                    finally:
                        server.should_exit = True
                        thread.join(10)


if __name__ == '__main__':
    unittest.main()
