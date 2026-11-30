import io
import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

import web_api as studio
from bubble_cleaner import CleanRegion, compose_page, decode_region, encode_patch, encode_region
from manhwa_ocr import Bubble, Page
from text_layout import layout_text, validate_layer


ROOT_DIR = Path(__file__).resolve().parent.parent


class CropToolBackendTests(unittest.TestCase):
    def test_crop_frontend_contracts(self):
        html = (ROOT_DIR / 'web' / 'index.html').read_text(encoding='utf-8')
        css = (ROOT_DIR / 'web' / 'studio.css').read_text(encoding='utf-8')
        js = (ROOT_DIR / 'web' / 'studio.js').read_text(encoding='utf-8')

        for token in (
            'data-cmd="cropMode"',
            'Crop <kbd>C</kbd>',
            'id="cropOverlay"',
            'id="cropBox"',
            'class="crop-grid"',
            'data-crop-handle="nw"',
            'data-crop-handle="se"',
            'id="cropBar"',
            'id="cropSize"',
            'data-cmd="cropReset"',
            'data-cmd="cropApply"',
            'data-cmd="cropCancel"',
        ):
            self.assertIn(token, html, f'Missing HTML token: {token}')

        for token in ('#cropOverlay', '.crop-shade', '.crop-box.dragging .crop-grid', '.crop-handle', '#cropBar', '.t-crop'):
            self.assertIn(token, css, f'Missing CSS token: {token}')

        for token in (
            "KeyC:'cropMode'",
            "c:'KeyC'",
            'async function startCropMode(',
            'function cancelCropMode(',
            'async function applyCropMode(',
            'function resetCropRect(',
            'function renderCropOverlay(',
            'snap.cropSnapId',
            "code==='Enter'||code==='NumpadEnter'",
        ):
            self.assertIn(token, js, f'Missing JS token: {token}')

    def test_crop_layers_bubbles_masks_clamping_and_undo_restore(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp)):
            W, H = 600, 800
            im = Image.new('RGB', (W, H), '#203040')
            d = ImageDraw.Draw(im)
            # Distinct colored markers inside crop region (x: 100..500, y: 150..650)
            d.ellipse((160, 220, 380, 420), fill='white', outline='#111111', width=4)
            d.rectangle((220, 290, 320, 350), fill='#dc2626')
            # Marker for outside bubble (top-left corner, outside crop)
            d.ellipse((10, 10, 80, 90), fill='white', outline='#111111', width=2)
            src = Path(tmp) / 'page01.png'
            im.save(src)

            b_in = Bubble(
                box=[160, 220, 380, 420],
                text='HELLO',
                translation='สวัสดี',
                lines=[{'box': [220, 290, 320, 350], 'quad': [[220, 290], [320, 290], [320, 350], [220, 350]]}],
                quad=[[160, 220], [380, 220], [380, 420], [160, 420]],
                score=0.97,
            )
            b_in.text_layer = layout_text(im, b_in)
            b_in.text_layer['editor_box'] = [180.0, 240.0, 360.0, 400.0]
            b_in.text_layer['bubble_quad'] = [[160, 220], [380, 220], [380, 420], [160, 420]]

            b_out = Bubble(
                box=[10, 10, 80, 90],
                text='OUT',
                translation='นอกกรอบ',
                lines=[{'box': [20, 20, 70, 80]}],
                score=0.95,
            )

            # Create clean patches for both bubbles (green clean fill inside b_in, blue inside b_out)
            patch_in = encode_patch(
                [200, 260, 340, 380],
                Image.new('RGB', (140, 120), '#22c55e'),
                np.full((120, 140), 255, dtype=np.uint8),
                method='solid',
                bubble_id=b_in.id,
            )
            patch_out = encode_patch(
                [10, 10, 80, 90],
                Image.new('RGB', (70, 80), '#3b82f6'),
                np.full((80, 70), 255, dtype=np.uint8),
                method='solid',
                bubble_id=b_out.id,
            )
            # Create masks for both bubbles
            mask_in = encode_region(CleanRegion(
                box=[180, 240, 360, 400],
                image=im.crop((180, 240, 360, 400)),
                mask=np.full((160, 180), 255, dtype=np.uint8),
                safe=np.full((160, 180), 255, dtype=np.uint8),
                boundary_found=True,
                manual_edited=True,
            ))
            mask_out = encode_region(CleanRegion(
                box=[10, 10, 80, 90],
                image=im.crop((10, 10, 80, 90)),
                mask=np.full((80, 70), 255, dtype=np.uint8),
                safe=np.full((80, 70), 255, dtype=np.uint8),
                boundary_found=True,
            ))

            pg = Page(str(src), [b_in, b_out], clean_patches=[patch_in, patch_out])
            studio.save('cropjob', 'page01.png', [pg], {b_in.id: mask_in, b_out.id: mask_out})

            orig_layer_box = list(b_in.text_layer['box'])
            client = TestClient(studio.app)
            headers = {'x-studio': 'editor'}

            # Test alias endpoint POST /api/pages/{page_id}/crop with out-of-bounds clamp check
            r = client.post(
                f'/api/pages/{pg.id}/crop',
                json={'key': 'cropjob', 'x': 100, 'y': 150, 'width': 400, 'height': 500},
                headers=headers,
            )
            self.assertEqual(r.status_code, 200, r.text)
            res = r.json()
            self.assertTrue(res['cropped'])
            self.assertEqual(res['crop_box'], [100, 150, 500, 650])
            self.assertEqual(res['removed_bubbles'], 1)
            self.assertEqual(res['page']['width'], 400)
            self.assertEqual(res['page']['height'], 500)
            self.assertEqual(len(res['page']['bubbles']), 1)

            # Verify original & clean views have exact cropped size & Cache-Control: no-store
            for view_name in ('original', 'clean', 'thai'):
                resp = client.get(f'/api/cropjob/image/0?view={view_name}')
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(resp.headers.get('cache-control'), 'no-store')
                img_v = Image.open(io.BytesIO(resp.content)).convert('RGB')
                self.assertEqual(img_v.size, (400, 500))
                if view_name in ('clean', 'thai'):
                    # Green clean patch was at (200..340, 260..380) -> now at (100..240, 110..230)
                    px = img_v.getpixel((170, 170))
                    self.assertGreater(px[1], 170)
                    self.assertLess(px[0], 70)

            # Verify surviving bubble coordinates shifted by exactly (-100, -150)
            pages_after, masks_after = studio.load('cropjob')
            p_after = pages_after[0]
            self.assertEqual(len(p_after.bubbles), 1)
            b_shifted = p_after.bubbles[0]
            self.assertEqual(b_shifted.id, b_in.id)
            self.assertEqual(b_shifted.box, [60, 70, 280, 270])
            self.assertEqual(b_shifted.quad, [[60.0, 70.0], [280.0, 70.0], [280.0, 270.0], [60.0, 270.0]])
            self.assertEqual(b_shifted.lines[0]['box'], [120, 140, 220, 200])
            self.assertEqual(b_shifted.text_layer['bubble_box'], [60, 70, 280, 270])
            self.assertEqual(b_shifted.text_layer['editor_box'], [80.0, 90.0, 260.0, 250.0])
            self.assertEqual(
                [round(v, 2) for v in b_shifted.text_layer['box']],
                [round(orig_layer_box[0] - 100, 2), round(orig_layer_box[1] - 150, 2),
                 round(orig_layer_box[2] - 100, 2), round(orig_layer_box[3] - 150, 2)],
            )
            validate_layer(b_shifted.text_layer)

            # Verify mask shifted & outside bubble mask removed
            self.assertIn(b_in.id, masks_after)
            self.assertNotIn(b_out.id, masks_after)
            reg_after = decode_region(masks_after[b_in.id])
            self.assertEqual(reg_after.box, [80, 90, 260, 250])

            # Verify compose_page succeeds on cropped image + patches
            composed = compose_page(Image.open(p_after.path), p_after.clean_patches)
            self.assertEqual(composed.size, (400, 500))

            # Verify clamp to >= 16x16 and within image bounds
            r_small = client.post(
                '/api/cropjob/page/0/crop',
                json={'x': -50, 'y': -20, 'width': 5, 'height': 5},
                headers=headers,
            )
            self.assertEqual(r_small.status_code, 200)
            self.assertEqual(r_small.json()['crop_box'], [0, 0, 16, 16])

            # Verify crop_restore (Undo via snapshot_id) restores FULL 600x800 image, clean patches, masks, and BOTH bubbles!
            r_undo = client.post(
                '/api/cropjob/page/0/crop_restore',
                json={'snapshot_id': res['before_id']},
                headers=headers,
            )
            self.assertEqual(r_undo.status_code, 200)
            self.assertEqual(r_undo.json()['page']['width'], 600)
            self.assertEqual(r_undo.json()['page']['height'], 800)
            self.assertEqual(len(r_undo.json()['page']['bubbles']), 2)

            pages_restored, masks_restored = studio.load('cropjob')
            self.assertEqual(len(pages_restored[0].bubbles), 2)
            self.assertEqual(pages_restored[0].bubbles[0].box, [160, 220, 380, 420])
            self.assertEqual(pages_restored[0].bubbles[1].box, [10, 10, 80, 90])
            self.assertIn(b_in.id, masks_restored)
            self.assertIn(b_out.id, masks_restored)
            self.assertEqual(len(pages_restored[0].clean_patches), 2)


@unittest.skipUnless(os.getenv('TEST_STUDIO_BROWSER') == '1', 'requires Chromium')
class CropToolBrowserTests(unittest.TestCase):
    def test_crop_shortcut_thai_drag_esc_enter_undo_psd_and_responsive(self):
        from playwright.sync_api import sync_playwright
        import uvicorn

        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'studio'):
            W, H = 720, 960
            im = Image.new('RGB', (W, H), '#334155')
            d = ImageDraw.Draw(im)
            # Inside bubble (x: 180..520, y: 220..440)
            d.ellipse((180, 220, 520, 440), fill='white', outline='#111111', width=4)
            d.rectangle((260, 290, 440, 370), fill='#dc2626')
            # Outside bubble near bottom (y: 780..910) -> will be cropped out!
            d.ellipse((180, 780, 520, 910), fill='white', outline='#111111', width=4)
            src = Path(tmp) / 'crop_test.png'
            im.save(src)

            b_keep = Bubble(
                box=[180, 220, 520, 440],
                text='KEEP',
                translation='อยู่ด้านใน',
                lines=[{'box': [260, 290, 440, 370]}],
                score=0.98,
            )
            b_keep.text_layer = layout_text(im, b_keep)
            b_drop = Bubble(
                box=[180, 780, 520, 910],
                text='DROP',
                translation='อยู่นอกกรอบ',
                lines=[{'box': [240, 810, 460, 880]}],
                score=0.95,
            )
            b_drop.text_layer = layout_text(im, b_drop)

            clean_patch = encode_patch(
                [240, 270, 460, 390],
                Image.new('RGB', (220, 120), '#22c55e'),
                np.full((120, 220), 255, dtype=np.uint8),
                method='solid',
                bubble_id=b_keep.id,
            )
            key = 'cropbrowser'
            studio.save(key, 'crop_test.png', [Page(str(src), [b_keep, b_drop], clean_patches=[clean_patch])], {})

            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
                server = uvicorn.Server(uvicorn.Config(studio.app, log_level='warning'))
                thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]})
                thread.start()
                try:
                    with sync_playwright() as pw:
                        browser = pw.chromium.launch()
                        ctx = browser.new_context(viewport={'width': 1920, 'height': 1080})
                        tab = ctx.new_page()
                        tab.add_init_script(f"localStorage.setItem('studio-project','{key}')")
                        tab.goto(f'http://127.0.0.1:{port}')
                        tab.locator('#ink').wait_for()
                        tab.locator('#percent').click()

                        # 1) Responsive check at 1280x720, 1366x768, 1920x1080 (both normal & Crop mode)
                        for vw, vh in ((1280, 720), (1366, 768), (1920, 1080)):
                            tab.set_viewport_size({'width': vw, 'height': vh})
                            tab.wait_for_timeout(80)
                            # Enter Crop mode via button
                            tab.locator('[data-cmd=cropMode]').click()
                            tab.locator('#cropBar').wait_for(state='visible')
                            tab.wait_for_timeout(60)
                            layout = tab.evaluate("""() => {
                              const art = document.querySelector('article').getBoundingClientRect();
                              const tools = document.querySelector('.float.tools').getBoundingClientRect();
                              const cropBar = document.getElementById('cropBar').getBoundingClientRect();
                              const cropBtn = document.querySelector('[data-cmd=cropMode]').getBoundingClientRect();
                              return {
                                artW: art.width,
                                toolsLeft: tools.left, toolsRight: tools.right, toolsOverflow: tools.right > art.right + 1 || tools.left < art.left - 1,
                                cropBarOverflow: cropBar.right > art.right + 1 || cropBar.left < art.left - 1 || cropBar.bottom > art.bottom,
                                cropBtnVisible: cropBtn.width > 10 && cropBtn.height > 10
                              };
                            }""")
                            self.assertFalse(layout['toolsOverflow'], f'Tools overflow at {vw}x{vh}: {layout}')
                            self.assertFalse(layout['cropBarOverflow'], f'CropBar overflow at {vw}x{vh}: {layout}')
                            self.assertTrue(layout['cropBtnVisible'], f'Crop button not visible at {vw}x{vh}')
                            tab.keyboard.press('Escape')
                            tab.locator('#cropBar').wait_for(state='hidden')

                        tab.set_viewport_size({'width': 1920, 'height': 1080})
                        tab.locator('#percent').click()

                        # 2) Typing 'c' in textarea must NOT enter crop mode
                        tab.locator('#thai').focus()
                        tab.keyboard.press('c')
                        self.assertFalse(tab.locator('#cropBar').is_visible())
                        tab.locator('#thai').blur()

                        # 3) Thai layout 'แ' with code='KeyC' enters Crop mode, and pressing again exits
                        tab.evaluate("""() => {
                          document.dispatchEvent(new KeyboardEvent('keydown', { key: 'แ', code: 'KeyC', bubbles: true, cancelable: true }));
                        }""")
                        tab.locator('#cropBar').wait_for(state='visible')
                        self.assertEqual(tab.locator('#cropSize').inner_text().strip(), '720 × 960 px')
                        tab.evaluate("""() => {
                          document.dispatchEvent(new KeyboardEvent('keydown', { key: 'แ', code: 'KeyC', bubbles: true, cancelable: true }));
                        }""")
                        tab.locator('#cropBar').wait_for(state='hidden')

                        # 4) English 'c' enters Crop mode -> drag SE handle -> Esc cancels without changing image
                        tab.keyboard.press('c')
                        tab.locator('#cropBar').wait_for(state='visible')
                        tab.evaluate("document.getElementById('viewport').scrollTop = document.getElementById('viewport').scrollHeight")
                        tab.wait_for_timeout(40)
                        se = tab.locator('.crop-handle.ch-se').bounding_box()
                        tab.mouse.move(se['x'] + se['width'] / 2, se['y'] + se['height'] / 2)
                        tab.mouse.down()
                        self.assertIn('dragging', tab.locator('#cropBox').get_attribute('class') or '')
                        tab.mouse.move(se['x'] - 100, se['y'] - 200, steps=6)
                        tab.mouse.up()
                        self.assertNotEqual(tab.locator('#cropSize').inner_text().strip(), '720 × 960 px')

                        # Reset button restores 720 x 960
                        tab.locator('#cropResetBtn').click()
                        self.assertEqual(tab.locator('#cropSize').inner_text().strip(), '720 × 960 px')

                        # Drag again then press Escape -> cancels, image stays 720x960
                        se = tab.locator('.crop-handle.ch-se').bounding_box()
                        tab.mouse.move(se['x'] + se['width'] / 2, se['y'] + se['height'] / 2)
                        tab.mouse.down()
                        tab.mouse.move(se['x'] - 120, se['y'] - 300, steps=4)
                        tab.mouse.up()
                        tab.keyboard.press('Escape')
                        tab.locator('#cropBar').wait_for(state='hidden')
                        self.assertEqual(tab.evaluate("page().width"), 720)
                        self.assertEqual(tab.evaluate("page().height"), 960)
                        self.assertEqual(len(tab.evaluate("page().bubbles")), 2)

                        # 5) Enter Crop -> drag NW (+100,+120) and SE (-120,-340) -> confirm with Enter
                        tab.keyboard.press('c')
                        tab.locator('#cropBar').wait_for(state='visible')
                        tab.evaluate("document.getElementById('viewport').scrollTop = 0")
                        tab.wait_for_timeout(40)
                        nw = tab.locator('.crop-handle.ch-nw').bounding_box()
                        tab.mouse.move(nw['x'] + nw['width'] / 2, nw['y'] + nw['height'] / 2)
                        tab.mouse.down()
                        tab.mouse.move(nw['x'] + nw['width'] / 2 + 100, nw['y'] + nw['height'] / 2 + 120, steps=6)
                        tab.mouse.up()

                        tab.evaluate("document.getElementById('viewport').scrollTop = document.getElementById('viewport').scrollHeight")
                        tab.wait_for_timeout(40)
                        se = tab.locator('.crop-handle.ch-se').bounding_box()
                        tab.mouse.move(se['x'] + se['width'] / 2, se['y'] + se['height'] / 2)
                        tab.mouse.down()
                        tab.mouse.move(se['x'] + se['width'] / 2 - 120, se['y'] + se['height'] / 2 - 340, steps=6)
                        tab.mouse.up()

                        # Crop box is now (100, 120, 600, 620) => 500 x 500 px
                        self.assertEqual(tab.locator('#cropSize').inner_text().strip(), '500 × 500 px')

                        # Confirm with Enter key
                        with tab.expect_response(lambda r: r.url.endswith('/crop') and r.ok):
                            tab.keyboard.press('Enter')
                        tab.locator('#cropBar').wait_for(state='hidden')
                        tab.wait_for_function("document.getElementById('art').complete && document.getElementById('art').naturalWidth === 500 && document.getElementById('art').naturalHeight === 500")

                        # Verify page dimensions, shifted bubble box, removed outside bubble
                        self.assertEqual(tab.evaluate("page().width"), 500)
                        self.assertEqual(tab.evaluate("page().height"), 500)
                        bubbles_after = tab.evaluate("page().bubbles")
                        self.assertEqual(len(bubbles_after), 1)
                        self.assertEqual(bubbles_after[0]['box'], [80, 100, 420, 320])

                        # Switch to clean view and verify cropped clean image has exact 500x500 dimensions and green clean patch
                        tab.locator('#views button', has_text='คลีน').click()
                        tab.wait_for_function("document.getElementById('art').complete && document.getElementById('art').naturalWidth === 500 && document.getElementById('art').naturalHeight === 500")
                        px_clean = tab.evaluate("""() => {
                          const img = document.getElementById('art');
                          const c = document.createElement('canvas');
                          c.width = img.naturalWidth; c.height = img.naturalHeight;
                          const ctx = c.getContext('2d');
                          ctx.drawImage(img, 0, 0);
                          const p = ctx.getImageData(250, 210, 1, 1).data;
                          return [p[0], p[1], p[2]];
                        }""")
                        self.assertGreater(px_clean[1], 170, f'Expected green clean patch after crop, got {px_clean}')

                        # 6) Export PSD on the cropped page via Export dialog -> must succeed!
                        tab.locator('[data-cmd=export]').click()
                        tab.locator('#modal button.primary').click()
                        tab.locator('#exportStatus.export-ok').wait_for(timeout=120000)
                        self.assertIn('100%', tab.locator('#exportStatus').inner_text())
                        tab.locator('#close').click()

                        # 7) Ctrl+Z Undo restores full 720x960 image AND both original bubbles!
                        with tab.expect_response(lambda r: r.url.endswith('/crop_restore') and r.ok):
                            tab.keyboard.press('Control+z')
                        tab.wait_for_function("document.getElementById('art').complete && document.getElementById('art').naturalWidth === 720 && document.getElementById('art').naturalHeight === 960")
                        self.assertEqual(tab.evaluate("page().width"), 720)
                        self.assertEqual(tab.evaluate("page().height"), 960)
                        bubbles_restored = tab.evaluate("page().bubbles")
                        self.assertEqual(len(bubbles_restored), 2)
                        self.assertEqual(bubbles_restored[0]['box'], [180, 220, 520, 440])
                        self.assertEqual(bubbles_restored[1]['box'], [180, 780, 520, 910])

                        ctx.close()
                        browser.close()
                finally:
                    server.should_exit = True
                    thread.join(10)


if __name__ == '__main__':
    unittest.main()
