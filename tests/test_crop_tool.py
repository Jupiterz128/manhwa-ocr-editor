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
            'id="cropExtendBg"',
            'id="cropOrigFrame"',
            'id="cropFillGroup"',
            'data-crop-fill="white"',
            'data-crop-fill="black"',
            'data-crop-fill="edge"',
            'data-cmd="cropReset"',
            'data-cmd="cropApply"',
            'data-cmd="cropCancel"',
        ):
            self.assertIn(token, html, f'Missing HTML token: {token}')

        for token in ('#cropOverlay', '.crop-extend-bg', '.crop-orig-frame', '.crop-shade', '.crop-box.dragging .crop-grid', '.crop-handle', '#cropBar', '.crop-fill-btn', '.t-crop'):
            self.assertIn(token, css, f'Missing CSS token: {token}')

        for token in (
            "KeyC:'cropMode'",
            "c:'KeyC'",
            'MAX_CROP_PX=30000',
            'function setCropFillMode(',
            'function sampleCropEdgeColors(',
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

            # Verify clamp to >= 16x16 while allowing negative/out-of-bounds expansion coords
            r_small = client.post(
                '/api/cropjob/page/0/crop',
                json={'x': -50, 'y': -20, 'width': 5, 'height': 5},
                headers=headers,
            )
            self.assertEqual(r_small.status_code, 200)
            self.assertEqual(r_small.json()['crop_box'], [-50, -20, -34, -4])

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

    def test_crop_expand_white_black_edge_overlays_jpg_and_undo_redo(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp)):
            W, H = 600, 800
            im = Image.new('RGB', (W, H), (240, 240, 240))
            d = ImageDraw.Draw(im)
            # Top border = red (200, 40, 40), bottom border = blue (30, 80, 210)
            d.rectangle((0, 0, W - 1, 60), fill=(200, 40, 40))
            d.rectangle((0, H - 60, W - 1, H - 1), fill=(30, 80, 210))
            d.ellipse((150, 200, 420, 400), fill=(255, 255, 255), outline=(15, 15, 15), width=4)
            src = Path(tmp) / 'expand_src.png'
            im.save(src)

            ov_path = Path(tmp) / 'badge.png'
            Image.new('RGBA', (100, 60), (245, 158, 11, 255)).save(ov_path)

            b = Bubble(
                box=[150, 200, 420, 400],
                text='HELLO',
                translation='ขยายขอบภาพ',
                lines=[{'box': [190, 260, 380, 340], 'quad': [[190, 260], [380, 260], [380, 340], [190, 340]]}],
                quad=[[150, 200], [420, 200], [420, 400], [150, 400]],
                score=0.99,
            )
            b.visual_center = [285.0, 300.0]
            b.text_layer = layout_text(im, b)
            b.text_layer['editor_box'] = [170.0, 220.0, 400.0, 380.0]
            orig_layer_box = list(b.text_layer['box'])

            ov_keep = {
                'id': 'ov_keep',
                'name': 'Credit',
                'image_path': str(ov_path),
                'x': 120.0,
                'y': 500.0,
                'width': 100.0,
                'height': 60.0,
                'rotation': 0.0,
                'opacity': 100,
                'visible': True,
            }
            ov_drop = {
                'id': 'ov_drop',
                'name': 'Outside',
                'image_path': str(ov_path),
                'x': 10.0,
                'y': 720.0,
                'width': 50.0,
                'height': 50.0,
                'rotation': 0.0,
                'opacity': 100,
                'visible': True,
            }

            clean_patch = encode_patch(
                [180, 240, 380, 360],
                Image.new('RGB', (200, 120), (34, 197, 94)),
                np.full((120, 200), 255, dtype=np.uint8),
                method='solid',
                bubble_id=b.id,
            )
            mask_reg = encode_region(CleanRegion(
                box=[180, 240, 380, 360],
                image=im.crop((180, 240, 380, 360)),
                mask=np.full((120, 200), 255, dtype=np.uint8),
                safe=np.full((120, 200), 255, dtype=np.uint8),
                boundary_found=True,
                manual_edited=True,
            ))

            pg = Page(str(src), [b], clean_patches=[clean_patch], image_overlays=[ov_keep, ov_drop])
            studio.save('expjob', 'expand_src.png', [pg], {b.id: mask_reg})
            client = TestClient(studio.app)
            headers = {'x-studio': 'editor'}

            # Test all 3 fill modes with top -50px and bottom +200px => (0, -50, 600, 1000) -> 600x1050
            expected_fills = {
                'white': ((255, 255, 255), (255, 255, 255)),
                'black': ((0, 0, 0), (0, 0, 0)),
                'edge': ((200, 40, 40), (30, 80, 210)),
            }
            for mode, (exp_top, exp_bot) in expected_fills.items():
                r = client.post(
                    '/api/expjob/page/0/crop',
                    json={'x': 0, 'y': -50, 'width': 600, 'height': 1050, 'fill_mode': mode},
                    headers=headers,
                )
                self.assertEqual(r.status_code, 200, r.text)
                res = r.json()
                self.assertTrue(res['cropped'])
                self.assertTrue(res['expanded'])
                self.assertEqual(res['fill_mode'], mode)
                self.assertEqual(res['crop_box'], [0, -50, 600, 1000])
                self.assertEqual(res['page']['width'], 600)
                self.assertEqual(res['page']['height'], 1050)

                # Verify expanded original image pixels & untouched original file
                with Image.open(src) as orig_check:
                    self.assertEqual(orig_check.size, (600, 800))
                pages_cur, masks_cur = studio.load('expjob')
                p_cur = pages_cur[0]
                with Image.open(p_cur.path) as expanded_im:
                    self.assertEqual(expanded_im.size, (600, 1050))
                    self.assertEqual(expanded_im.getpixel((300, 20)), exp_top)
                    self.assertEqual(expanded_im.getpixel((300, 950)), exp_bot)
                    # Original top red strip shifted down by +50 (now y=50..110)
                    self.assertEqual(expanded_im.getpixel((300, 75)), (200, 40, 40))
                    # Original bottom blue strip shifted down by +50 (now y=790..850)
                    self.assertEqual(expanded_im.getpixel((300, 820)), (30, 80, 210))

                # Verify all coordinates shifted by (-x1, -y1) = (0, +50)
                b_cur = p_cur.bubbles[0]
                self.assertEqual(b_cur.box, [150, 250, 420, 450])
                self.assertEqual(b_cur.quad, [[150.0, 250.0], [420.0, 250.0], [420.0, 450.0], [150.0, 450.0]])
                self.assertEqual(b_cur.lines[0]['box'], [190, 310, 380, 390])
                self.assertEqual(b_cur.visual_center, [285.0, 350.0])
                self.assertEqual(b_cur.text_layer['editor_box'], [170.0, 270.0, 400.0, 430.0])
                self.assertEqual(
                    [round(v, 2) for v in b_cur.text_layer['box']],
                    [round(orig_layer_box[0], 2), round(orig_layer_box[1] + 50, 2),
                     round(orig_layer_box[2], 2), round(orig_layer_box[3] + 50, 2)],
                )
                self.assertEqual(p_cur.clean_patches[0]['box'], [180, 290, 380, 410])
                self.assertEqual(decode_region(masks_cur[b.id]).box, [180, 290, 380, 410])
                self.assertEqual(len(p_cur.image_overlays), 2)
                self.assertEqual((p_cur.image_overlays[0]['x'], p_cur.image_overlays[0]['y']), (120.0, 550.0))
                self.assertEqual((p_cur.image_overlays[1]['x'], p_cur.image_overlays[1]['y']), (10.0, 770.0))

                # Verify Export JPG renders full expanded canvas + shifted overlay + expanded fill color
                jpg_im = studio.render_page_for_jpg(p_cur, include_overlays=True)
                self.assertEqual(jpg_im.size, (600, 1050))
                self.assertEqual(jpg_im.getpixel((300, 20)), exp_top)
                self.assertEqual(jpg_im.getpixel((300, 950)), exp_bot)
                # Shifted orange overlay at (120..220, 550..610)
                ov_px = jpg_im.getpixel((170, 580))
                self.assertGreater(ov_px[0], 220)
                self.assertGreater(ov_px[1], 130)
                self.assertLess(ov_px[2], 40)

                # Undo via before_id -> restores exact 600x800 and original coords
                r_undo = client.post(
                    '/api/expjob/page/0/crop_restore',
                    json={'snapshot_id': res['before_id']},
                    headers=headers,
                )
                self.assertEqual(r_undo.status_code, 200)
                self.assertEqual(r_undo.json()['page']['width'], 600)
                self.assertEqual(r_undo.json()['page']['height'], 800)
                pages_u, _ = studio.load('expjob')
                self.assertEqual(pages_u[0].bubbles[0].box, [150, 200, 420, 400])
                self.assertEqual((pages_u[0].image_overlays[0]['x'], pages_u[0].image_overlays[0]['y']), (120.0, 500.0))

                # Redo via after_id -> back to 600x1050, then undo again for next fill mode
                r_redo = client.post(
                    '/api/expjob/page/0/crop_restore',
                    json={'snapshot_id': res['after_id']},
                    headers=headers,
                )
                self.assertEqual(r_redo.status_code, 200)
                self.assertEqual(r_redo.json()['page']['height'], 1050)
                client.post('/api/expjob/page/0/crop_restore', json={'snapshot_id': res['before_id']}, headers=headers)

            # Verify overlays completely outside crop box are removed while inside overlays survive
            r_trim = client.post(
                '/api/expjob/page/0/crop',
                json={'x': 0, 'y': 0, 'width': 600, 'height': 650, 'fill_mode': 'white'},
                headers=headers,
            )
            self.assertEqual(r_trim.status_code, 200)
            self.assertEqual(r_trim.json()['removed_overlays'], 1)
            self.assertEqual(len(r_trim.json()['page']['image_overlays']), 1)
            self.assertEqual(r_trim.json()['page']['image_overlays'][0]['id'], 'ov_keep')

            # Verify PSD 30,000 px ceiling clamp
            cx1, cy1, cx2, cy2 = studio._clamp_crop_rect(
                {'x1': -5000, 'y1': -2000, 'x2': 40000, 'y2': 38000}, 600, 800
            )
            self.assertLessEqual(cx2 - cx1, 30000)
            self.assertLessEqual(cy2 - cy1, 30000)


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
                        tab.wait_for_function("lastArtCacheKey.endsWith(':clean') && document.getElementById('art').complete && document.getElementById('art').naturalWidth === 500 && document.getElementById('art').naturalHeight === 500")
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

    def test_crop_expand_drag_top_bottom_fill_modes_overlays_and_undo(self):
        from playwright.sync_api import sync_playwright
        import uvicorn

        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'studio'):
            W, H = 600, 600
            im = Image.new('RGB', (W, H), (240, 244, 248))
            d = ImageDraw.Draw(im)
            # Top border = red (220, 38, 38), bottom border = blue (37, 99, 235)
            d.rectangle((0, 0, W - 1, 60), fill=(220, 38, 38))
            d.rectangle((0, H - 60, W - 1, H - 1), fill=(37, 99, 235))
            d.ellipse((150, 180, 450, 360), fill=(255, 255, 255), outline=(15, 15, 15), width=4)
            src = Path(tmp) / 'expand_browser.png'
            im.save(src)

            ov_path = Path(tmp) / 'logo.png'
            Image.new('RGBA', (100, 60), (245, 158, 11, 255)).save(ov_path)

            b = Bubble(
                box=[150, 180, 450, 360],
                text='EXPAND',
                translation='ขยายขอบได้เหมือน Photoshop',
                lines=[{'box': [190, 220, 410, 310]}],
                score=0.99,
            )
            b.text_layer = layout_text(im, b)
            ov = {
                'id': 'ov_b1',
                'name': 'Logo',
                'image_path': str(ov_path),
                'x': 120.0,
                'y': 400.0,
                'width': 100.0,
                'height': 60.0,
                'rotation': 0.0,
                'opacity': 100,
                'visible': True,
            }
            key = 'cropexpandbrowser'
            studio.save(key, 'expand_browser.png', [Page(str(src), [b], image_overlays=[ov])], {})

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
                        errors = []
                        tab.on('pageerror', lambda err: errors.append(str(err)))
                        tab.add_init_script(f"localStorage.setItem('studio-project','{key}')")
                        tab.goto(f'http://127.0.0.1:{port}')
                        tab.locator('#ink').wait_for()

                        # 1) Verify updated #cropBar (with พื้นขยาย selector) fits cleanly at 1280x720, 1366x768, 1920x1080
                        for vw, vh in ((1280, 720), (1366, 768), (1920, 1080)):
                            tab.set_viewport_size({'width': vw, 'height': vh})
                            tab.wait_for_timeout(80)
                            tab.locator('[data-cmd=cropMode]').click()
                            tab.locator('#cropBar').wait_for(state='visible')
                            tab.wait_for_timeout(60)
                            layout = tab.evaluate("""() => {
                              const art = document.querySelector('article').getBoundingClientRect();
                              const bar = document.getElementById('cropBar').getBoundingClientRect();
                              return {
                                overflow: bar.right > art.right + 1 || bar.left < art.left - 1 || bar.bottom > art.bottom,
                                fillBtns: document.querySelectorAll('#cropFillGroup [data-crop-fill]').length,
                                barW: Math.round(bar.width), artW: Math.round(art.width)
                              };
                            }""")
                            self.assertFalse(layout['overflow'], f'CropBar overflow at {vw}x{vh}: {layout}')
                            self.assertEqual(layout['fillBtns'], 3)
                            tab.keyboard.press('Escape')
                            tab.locator('#cropBar').wait_for(state='hidden')

                        tab.set_viewport_size({'width': 1920, 'height': 1080})
                        tab.locator('#percent').click()  # 100% zoom -> 1px mouse = 1px image
                        tab.wait_for_timeout(80)

                        # Helper: sample pixel from #art at (px, py)
                        sample_art_px = """([px, py]) => {
                          const img = document.getElementById('art');
                          const c = document.createElement('canvas');
                          c.width = img.naturalWidth; c.height = img.naturalHeight;
                          const ctx = c.getContext('2d');
                          ctx.drawImage(img, 0, 0);
                          const p = ctx.getImageData(px, py, 1, 1).data;
                          return [p[0], p[1], p[2]];
                        }"""

                        # 2) Test dragging TOP handle -50px AND BOTTOM handle +200px for white, black, and edge!
                        expected_modes = [
                            ('white', (255, 255, 255), (255, 255, 255)),
                            ('black', (0, 0, 0), (0, 0, 0)),
                            ('edge', (220, 38, 38), (37, 99, 235)),
                        ]
                        for mode, exp_top, exp_bot in expected_modes:
                            tab.keyboard.press('c')
                            tab.locator('#cropBar').wait_for(state='visible')
                            tab.locator(f'#cropFillGroup [data-crop-fill="{mode}"]').click()
                            # Center stage in viewport so both top-50 and bottom+200 are comfortably reachable
                            tab.evaluate("""() => {
                              const vp = document.getElementById('viewport');
                              const st = document.getElementById('stage');
                              vp.scrollTop = Math.max(0, st.offsetTop - 140);
                            }""")
                            tab.wait_for_timeout(40)

                            nh = tab.locator('.crop-handle.ch-n').bounding_box()
                            tab.mouse.move(nh['x'] + nh['width'] / 2, nh['y'] + nh['height'] / 2)
                            tab.mouse.down()
                            tab.mouse.move(nh['x'] + nh['width'] / 2, nh['y'] + nh['height'] / 2 - 50, steps=5)
                            tab.mouse.up()

                            sh = tab.locator('.crop-handle.ch-s').bounding_box()
                            tab.mouse.move(sh['x'] + sh['width'] / 2, sh['y'] + sh['height'] / 2)
                            tab.mouse.down()
                            tab.mouse.move(sh['x'] + sh['width'] / 2, sh['y'] + sh['height'] / 2 + 200, steps=6)
                            tab.mouse.up()

                            # Live preview size must read 600 x 850 px and show original boundary + extended backdrop
                            self.assertEqual(tab.locator('#cropSize').inner_text().strip(), '600 × 850 px')
                            self.assertTrue(tab.locator('#cropExtendBg').is_visible())
                            self.assertTrue(tab.locator('#cropOrigFrame').is_visible())

                            # Confirm with Enter
                            with tab.expect_response(lambda r: r.url.endswith('/crop') and r.ok):
                                tab.keyboard.press('Enter')
                            tab.locator('#cropBar').wait_for(state='hidden')
                            tab.wait_for_function("document.getElementById('art').complete && document.getElementById('art').naturalWidth === 600 && document.getElementById('art').naturalHeight === 850")

                            # Verify new dimensions, bubble & overlay coordinates shifted by (0, +50)
                            self.assertEqual(tab.evaluate("page().width"), 600)
                            self.assertEqual(tab.evaluate("page().height"), 850)
                            self.assertEqual(tab.evaluate("page().bubbles[0].box"), [150, 230, 450, 410])
                            ov_after = tab.evaluate("page().image_overlays[0]")
                            self.assertEqual((ov_after['x'], ov_after['y']), (120.0, 450.0))

                            # Verify extended fill pixels on actual rendered #art image
                            top_px = tuple(tab.evaluate(sample_art_px, [300, 20]))
                            bot_px = tuple(tab.evaluate(sample_art_px, [300, 750]))
                            for ch in range(3):
                                self.assertLessEqual(abs(top_px[ch] - exp_top[ch]), 3, f'{mode} top pixel {top_px} != {exp_top}')
                                self.assertLessEqual(abs(bot_px[ch] - exp_bot[ch]), 3, f'{mode} bot pixel {bot_px} != {exp_bot}')

                            # Ctrl+Z Undo restores exact 600x600 size & original bubble/overlay positions!
                            with tab.expect_response(lambda r: r.url.endswith('/crop_restore') and r.ok):
                                tab.keyboard.press('Control+z')
                            tab.wait_for_function("document.getElementById('art').complete && document.getElementById('art').naturalWidth === 600 && document.getElementById('art').naturalHeight === 600")
                            self.assertEqual(tab.evaluate("page().width"), 600)
                            self.assertEqual(tab.evaluate("page().height"), 600)
                            self.assertEqual(tab.evaluate("page().bubbles[0].box"), [150, 180, 450, 360])
                            ov_restored = tab.evaluate("page().image_overlays[0]")
                            self.assertEqual((ov_restored['x'], ov_restored['y']), (120.0, 400.0))

                        self.assertEqual(errors, [])
                        ctx.close()
                        browser.close()
                finally:
                    server.should_exit = True
                    thread.join(10)


if __name__ == '__main__':
    unittest.main()
