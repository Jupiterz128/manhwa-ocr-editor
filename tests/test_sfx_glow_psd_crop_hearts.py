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

import cv2
import numpy as np
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFilter
from psd_tools import PSDImage

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bubble_cleaner as bc
import photopea_export as ppa
import photoshop_export as pe
import psd_import
import text_layout as tl
import web_api as studio
import windows_text as wt
from manhwa_ocr import Bubble, Page
from test_psd_roundtrip import _make_customer_psd


def _make_cyan_glow_on_red_sfx_image(w=480, h=420):
    """Create a realistic SFX scene: strong cyan Outer Glow halo on a vivid red background."""
    bg_rgb = (210, 32, 42)
    base = np.zeros((h, w, 3), dtype=np.float32)
    base[:, :, 0] = bg_rgb[0]
    base[:, :, 1] = bg_rgb[1]
    base[:, :, 2] = bg_rgb[2]

    # Sharp SFX strokes centered at (160..320, 160..240)
    glyph_mask = Image.new('L', (w, h), 0)
    dr = ImageDraw.Draw(glyph_mask)
    dr.rectangle((185, 178, 295, 222), fill=255)
    dr.line((172, 165, 308, 235), fill=255, width=16)

    # Strong Outer Glow (radius ~14px cyan neon halo)
    glow_blur = np.asarray(glyph_mask.filter(ImageFilter.GaussianBlur(radius=12)), dtype=np.float32) / 255.0
    glow_alpha = np.clip(glow_blur * 1.45, 0.0, 0.95)
    cyan = np.array([30.0, 240.0, 255.0], dtype=np.float32)
    comp = base * (1.0 - glow_alpha[:, :, None]) + cyan[None, None, :] * glow_alpha[:, :, None]

    # Crisp white-cyan core strokes on top
    g_arr = (np.asarray(glyph_mask) > 128)
    comp[g_arr] = np.array([245.0, 255.0, 255.0], dtype=np.float32)

    img = Image.fromarray(np.clip(np.rint(comp), 0, 255).astype(np.uint8), mode='RGB')
    return img, [160, 155, 320, 245], bg_rgb


class SfxOuterGlowCleaningTests(unittest.TestCase):
    def test_glow_halo_auto_expand_covers_neon_cyan_on_red_halo_and_ignores_clean_edges(self):
        img, sfx_box, bg_rgb = _make_cyan_glow_on_red_sfx_image()
        arr = np.asarray(img)

        # 1) Tight mask around only the core glyph (leaving strong cyan halo outside!)
        tight_mask = np.zeros((img.height, img.width), dtype=np.uint8)
        tight_mask[174:226, 180:300] = 255
        expanded = bc.expand_glow_halo_mask(img, tight_mask, min_expand_px=6, max_expand_px=14)
        self.assertGreater(int(np.count_nonzero(expanded)), int(np.count_nonzero(tight_mask)) * 1.35)

        # Every pixel outside `expanded` near the SFX should have much lower cyan contamination than outside `tight_mask`
        ring_before = (cv2.dilate(tight_mask, np.ones((7, 7), np.uint8)) > 0) & (tight_mask == 0)
        ring_after = (cv2.dilate(expanded, np.ones((7, 7), np.uint8)) > 0) & (expanded == 0)
        cyan_before = float(np.mean(arr[ring_before, 2].astype(np.float32) - arr[ring_before, 0].astype(np.float32)))
        cyan_after = float(np.mean(arr[ring_after, 2].astype(np.float32) - arr[ring_after, 0].astype(np.float32)))
        self.assertLess(cyan_after, cyan_before - 40.0)

        # 2) Clean sharp rectangle with ZERO glow halo -> expand_glow_halo_mask must NOT expand unnecessarily
        clean_scene = Image.new('RGB', (300, 240), bg_rgb)
        ImageDraw.Draw(clean_scene).rectangle((100, 80, 200, 140), fill=(255, 255, 255))
        exact_mask = np.zeros((240, 300), dtype=np.uint8)
        exact_mask[80:141, 100:201] = 255
        unchanged = bc.expand_glow_halo_mask(clean_scene, exact_mask, min_expand_px=6, max_expand_px=14)
        self.assertEqual(int(np.count_nonzero(unchanged)), int(np.count_nonzero(exact_mask)))

    def test_build_sfx_mask_default_14px_and_lama_outer_glow_clean_leaves_no_halo(self):
        img, sfx_box, bg_rgb = _make_cyan_glow_on_red_sfx_image()
        # Default glow_expand_px=14 + auto_expand_glow=True
        full_mask = bc.build_sfx_mask(img, [sfx_box])
        arr = np.asarray(img)
        outside = (full_mask == 0)
        # All pixels outside the generated mask must be clean red (no cyan glow residual!)
        max_blue_outside = int(arr[outside, 2].max())
        self.assertLess(max_blue_outside, bg_rgb[2] + 22, f'Cyan glow leaked outside SFX mask: max_blue={max_blue_outside}')

        # Verify _make_region_from_full_mask carries >= 128px context & 5px feather
        reg = studio._make_region_from_full_mask(img, full_mask)
        self.assertIsNotNone(reg)
        self.assertGreaterEqual(reg.context_pad, 128)
        self.assertGreaterEqual(reg.feather_px, 4)
        self.assertLessEqual(reg.feather_px, 6)

        # If real LaMa model weights exist on this machine, verify real LaMa cleans cyan-on-red with ZERO halo!
        cleaner = bc.Cleaner()
        status = cleaner.check_lama()
        if status.get('ready'):
            patches, chosen, _ = studio._clean_freehand_clusters(cleaner, img, reg, method='lama')
            self.assertEqual(chosen, 'lama')
            cleaned = bc.compose_page(img, patches)
            c_arr = np.asarray(cleaned)
            # Check entire SFX + halo zone [130..350, 125..275] is pure red with no cyan stain
            roi = c_arr[125:275, 130:350].astype(np.float32)
            diff_from_red = np.max(np.abs(roi - np.array(bg_rgb, dtype=np.float32)), axis=2)
            self.assertLess(float(np.percentile(diff_from_red, 98)), 22.0,
                            f'Glow stain remained after LaMa clean: p98 diff={float(np.percentile(diff_from_red, 98)):.1f}')
        else:
            # Verify feathering + 128px context_pad using deterministic stub predictor
            seen_ctx = []

            class _StubLama(bc.LamaModel):
                def __init__(self):
                    self.large = True
                    self.device = 'cpu'
                    self.fallback_reason = ''

                def __call__(self, image, mask, context_pad=None):
                    seen_ctx.append(context_pad)
                    out = np.asarray(image.convert('RGB')).copy()
                    out[np.asarray(mask) > 0] = np.array(bg_rgb, dtype=np.uint8)
                    return Image.fromarray(out)

            cleaner.lama = _StubLama()
            patches, chosen, _ = studio._clean_freehand_clusters(cleaner, img, reg, method='lama')
            self.assertEqual(chosen, 'lama')
            self.assertEqual(seen_ctx, [128])
            cleaned = bc.compose_page(img, patches)
            c_arr = np.asarray(cleaned)
            roi = c_arr[125:275, 130:350].astype(np.float32)
            diff_from_red = np.max(np.abs(roi - np.array(bg_rgb, dtype=np.float32)), axis=2)
            self.assertLess(float(np.percentile(diff_from_red, 98)), 20.0)

    def test_white_bubble_surrounded_by_black_hair_speedlines_normal_j_mode_stays_clean_white(self):
        """Mode J (auto_expand_glow=False) must NOT expand mask into black hair/borders or pull dark lines into a white bubble."""
        w, h = 440, 420
        img = Image.new('RGB', (w, h), (235, 235, 238))
        dr = ImageDraw.Draw(img)
        # Dense vertical black hair strands & speedlines surrounding the white speech bubble
        for x in range(10, w - 10, 9):
            thick = 4 if (x // 9) % 2 == 0 else 3
            dr.line((x, 0, x, h), fill=(15, 15, 18), width=thick)

        # White speech bubble with crisp dark outline centered at (110..330, 95..325)
        bubble_bbox = (110, 95, 330, 325)
        dr.ellipse(bubble_bbox, fill=(255, 255, 255), outline=(18, 18, 18), width=4)
        # Black dialogue text inside the white bubble
        dr.rectangle((188, 185, 252, 235), fill=(20, 20, 20))

        # 1) Gradient edge barrier in expand_glow_halo_mask must NEVER eat dark bubble border or black hair
        arr = np.asarray(img)
        # Mask painted near the right bubble border (10px away from dark outline) with faint gray smudge inside
        near_border_img = img.copy()
        nb_arr = np.asarray(near_border_img).copy()
        # Add subtle cyan tint inside the bubble right next to the mask, but dark border + black hair outside
        nb_arr[190:230, 282:308] = (210, 245, 255)
        near_border_img = Image.fromarray(nb_arr)
        near_mask = np.zeros((h, w), dtype=np.uint8)
        near_mask[192:228, 250:290] = 255
        expanded_near = bc.expand_glow_halo_mask(near_border_img, near_mask, min_expand_px=6, max_expand_px=14)
        # Identify dark border + black hair pixels outside the original mask
        dark_art = (np.max(arr, axis=2) <= 95) & (near_mask == 0)
        self.assertEqual(
            int(np.count_nonzero((expanded_near > 0) & dark_art)),
            0,
            'expand_glow_halo_mask crossed gradient edge barrier into dark bubble border or black hair!',
        )

        # 2) UI contract: #maskAutoHalo defaults to unchecked for M/J and auto-enables only for SFX
        root = Path(__file__).resolve().parent.parent
        html = (root / 'web' / 'index.html').read_text(encoding='utf-8')
        js = (root / 'web' / 'studio.js').read_text(encoding='utf-8')
        self.assertIn('<input id="maskAutoHalo" type="checkbox">', html)
        self.assertNotIn('id="maskAutoHalo" type="checkbox" checked', html)
        self.assertIn("$('maskAutoHalo').checked=false;", js)
        self.assertIn("$('maskAutoHalo').checked=true;", js)

        # 3) Dynamic context pad helper: normal cleaning uses 32-64 px, SFX/auto-halo uses 96-128 px
        self.assertEqual(bc.dynamic_lama_context_pad(30, sfx_glow=False), 32)
        self.assertGreaterEqual(bc.dynamic_lama_context_pad(100, sfx_glow=False), 32)
        self.assertLessEqual(bc.dynamic_lama_context_pad(100, sfx_glow=False), 64)
        self.assertEqual(bc.dynamic_lama_context_pad(240, sfx_glow=False), 64)
        self.assertGreaterEqual(bc.dynamic_lama_context_pad(100, sfx_glow=True), 96)
        self.assertLessEqual(bc.dynamic_lama_context_pad(240, sfx_glow=True), 128)

        # 4) Mode J (freehand paint inside white bubble with auto_expand_glow=False default):
        #    Confirm mask is NOT expanded into hair, context_pad is 32-64 px, feather_px is 2,
        #    and the cleaned bubble interior stays pure white with zero dark vertical lines!
        j_mask = np.zeros((h, w), dtype=np.uint8)
        j_mask[180:240, 182:258] = 255  # 76x60 mask inside the white bubble
        j_reg = bc.CleanRegion(
            box=[0, 0, w, h],
            image=img.copy(),
            mask=j_mask.copy(),
            safe=np.full((h, w), 255, dtype=np.uint8),
            boundary_found=False,
            manual_edited=True,
            context_pad=0,
            feather_px=0,
        )

        # Verify exact parameters passed to LaMa via deterministic spy
        seen_ctx = []
        seen_masks = []
        spy_cleaner = bc.Cleaner()

        class _SpyLama(bc.LamaModel):
            def __init__(self):
                self.large = True
                self.device = 'cpu'
                self.fallback_reason = ''

            def __call__(self, image, mask, context_pad=None):
                seen_ctx.append(context_pad)
                m_arr = np.asarray(mask) > 0
                seen_masks.append(int(np.count_nonzero(m_arr)))
                out = np.asarray(image.convert('RGB')).copy()
                out[m_arr] = np.array([255, 255, 255], dtype=np.uint8)
                return Image.fromarray(out)

        spy_cleaner.lama = _SpyLama()
        spy_patches, spy_chosen, _ = studio._clean_freehand_clusters(
            spy_cleaner, img, j_reg, method='lama', auto_expand_glow=False
        )
        self.assertEqual(spy_chosen, 'lama')
        self.assertEqual(len(seen_ctx), 1)
        self.assertGreaterEqual(seen_ctx[0], 32)
        self.assertLessEqual(seen_ctx[0], 64)
        # Mask area must match user's painted J mask 1:1 (zero auto halo expansion)
        self.assertEqual(seen_masks[0], int(np.count_nonzero(j_mask)))
        self.assertEqual(len(spy_patches), 1)

        # Also test full API route default (mask_start -> mask_stroke -> mask_apply without passing auto_expand_glow)
        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'studio'):
            img_path = Path(tmp) / 'bubble_hair.png'
            img.save(img_path)
            key = 'j_hair_clean'
            studio.save(key, 'bubble_hair.png', [Page(str(img_path), [])], {})
            studio.action(key, 0, 'mask_start', {'freehand': True, 'session_token': 1})
            studio.action(key, 0, 'mask_stroke', {
                'freehand': True,
                'points': [[192, 210], [248, 210]],
                'radius': 24,
                'erase': False,
            })
            sess = studio.mask_sessions[(key, 0, studio.FREEHAND_MASK_ID)]
            self.assertEqual(sess['region'].context_pad, 0)
            self.assertEqual(sess['region'].feather_px, 0)

            real_cleaner = bc.Cleaner()
            lama_ready = real_cleaner.check_lama().get('ready')
            active_cleaner = real_cleaner if lama_ready else spy_cleaner
            with patch.object(studio, 'get_cleaner', return_value=active_cleaner):
                res = studio.action(key, 0, 'mask_apply', {'freehand': True, 'method': 'lama'})
            self.assertTrue(res.get('applied'))
            pages_after, _ = studio.load(key)
            cleaned_im = studio._page_clean_image(pages_after[0])
            c_arr = np.asarray(cleaned_im)
            # Interior of the cleaned white bubble [192..228, 190..250] must stay bright clean white (no dark hair streaks!)
            center_roi = c_arr[192:228, 190:250]
            self.assertGreater(float(np.mean(center_roi)), 240.0, f'Bubble interior darkened: mean={float(np.mean(center_roi)):.1f}')
            self.assertGreater(int(np.min(center_roi)), 200, f'Dark hair/speedline leaked into bubble: min={int(np.min(center_roi))}')
            # Surrounding black hair & dark bubble outline outside the painted mask must stay 100% untouched!
            self.assertTrue(np.array_equal(c_arr[:80, :], arr[:80, :]))
            self.assertTrue(np.array_equal(c_arr[:, :95], arr[:, :95]))

    def test_tight_j_mask_1_to_2px_from_black_glyph_leaves_zero_dark_ghost(self):
        """Painting J tightly (1-2px) around a black glyph like 'ㅓ' must replace 100% inside the mask with ZERO dark ghost."""
        w, h = 280, 260
        img = Image.new('RGB', (w, h), (255, 255, 255))
        dr = ImageDraw.Draw(img)
        # Draw a crisp black Korean 'ㅓ'-shaped glyph: vertical stem + left horizontal bar
        dr.rectangle((144, 96, 152, 164), fill=(10, 10, 10))
        dr.rectangle((124, 126, 144, 134), fill=(10, 10, 10))
        arr = np.asarray(img)

        # User paints a tight J mask only 1-2px beyond the black glyph edges!
        tight_mask = np.zeros((h, w), dtype=np.uint8)
        tight_mask[94:166, 122:154] = 255
        glyph_pixels = (arr[:, :, 0] < 50)
        self.assertTrue(np.all(tight_mask[glyph_pixels] > 0))

        # 1) _feather_lama_output must NEVER blend original black glyph pixels back into `tight_mask` (alpha=1.0 inside mask!)
        pure_white = np.full_like(arr, 255)
        feathered_direct = bc._feather_lama_output(arr, pure_white, tight_mask, feather_px=5)
        self.assertTrue(
            np.all(feathered_direct[tight_mask > 0] == 255),
            f'Dark ghost bled inside painted mask! min={int(feathered_direct[tight_mask > 0].min())}',
        )

        # 2) Cleaner.clean with feather_px=4 (SFX/outer-ring feather) still keeps 100% opaque LaMa output inside painted mask
        class _WhiteLama(bc.LamaModel):
            def __init__(self):
                self.large = True
                self.device = 'cpu'
                self.fallback_reason = ''

            def __call__(self, image, mask, context_pad=None):
                out = np.asarray(image.convert('RGB')).copy()
                out[np.asarray(mask) > 0] = 255
                return Image.fromarray(out)

        stub_cleaner = bc.Cleaner()
        stub_cleaner.lama = _WhiteLama()
        reg_f4 = bc.CleanRegion(
            box=[0, 0, w, h],
            image=img.copy(),
            mask=tight_mask.copy(),
            safe=np.full((h, w), 255, dtype=np.uint8),
            boundary_found=False,
            manual_edited=True,
            context_pad=0,
            feather_px=4,
        )
        out_f4, used_f4, chosen_f4 = stub_cleaner.clean(reg_f4, method='lama')
        self.assertEqual(chosen_f4, 'lama')
        out_f4_arr = np.asarray(out_f4)
        self.assertTrue(
            np.all(out_f4_arr[tight_mask > 0] == 255),
            f'Dark ghost bled inside painted mask with feather_px=4! min={int(out_f4_arr[tight_mask > 0].min())}',
        )
        # Outer feather ring extends at most 2px beyond painted mask
        dist_out = cv2.distanceTransform((tight_mask == 0).astype(np.uint8), cv2.DIST_L2, 5)
        self.assertEqual(int(np.count_nonzero((used_f4 > 0) & (dist_out > 2.5))), 0)

        # 3) Full Mode J (_clean_freehand_clusters, auto_expand_glow=False) with real LaMa (if available) or deterministic stub
        reg_j = bc.CleanRegion(
            box=[0, 0, w, h],
            image=img.copy(),
            mask=tight_mask.copy(),
            safe=np.full((h, w), 255, dtype=np.uint8),
            boundary_found=False,
            manual_edited=True,
            context_pad=0,
            feather_px=0,
        )
        real_cleaner = bc.Cleaner()
        lama_ready = real_cleaner.check_lama().get('ready')
        active_cleaner = real_cleaner if lama_ready else stub_cleaner
        patches, chosen_j, _ = studio._clean_freehand_clusters(
            active_cleaner, img, reg_j, method='lama', auto_expand_glow=False
        )
        self.assertEqual(chosen_j, 'lama')
        cleaned_j = bc.compose_page(img, patches)
        cj_arr = np.asarray(cleaned_j)
        # Every pixel inside the tightly painted J mask (including 1-2px border on 'ㅓ') must be clean white, ZERO dark ghost!
        masked_pixels = cj_arr[tight_mask > 0]
        self.assertGreaterEqual(
            int(masked_pixels.min()),
            240 if lama_ready else 255,
            f'Dark ghost remained on tight J edge of glyph: min={int(masked_pixels.min())}, mean={float(masked_pixels.mean()):.1f}',
        )
        self.assertGreater(float(masked_pixels.mean()), 250.0)


class PsdRoundTripCropUnitTests(unittest.TestCase):
    def test_psd_crop_rect_accumulates_persists_and_undoes_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'studio'):
            src_psd = Path(tmp) / 'ep01.psd'
            _make_customer_psd(src_psd, include_inpaint=True, inpaint_name='inpaint')
            page = psd_import.import_psd_file(src_psd, Path(tmp) / 'imported')
            self.assertEqual(page.psd_crop_rect, [])
            key = 'psdcrop_u'
            studio.save(key, 'ep01.psd', [page], {})

            # Crop #1: [40, 30, 560, 450] (520x420)
            res1 = studio.action(key, 0, 'crop', {'x1': 40, 'y1': 30, 'x2': 560, 'y2': 450})
            self.assertEqual(res1['page']['width'], 520)
            self.assertEqual(res1['page']['height'], 420)
            self.assertEqual(res1['page']['psd_crop_rect'], [40, 30, 560, 450])

            # Crop #2 (cumulative!): [20, 15, 420, 335] on 520x420 -> [60, 45, 460, 365] in original PSD coords!
            res2 = studio.action(key, 0, 'crop', {'x1': 20, 'y1': 15, 'x2': 420, 'y2': 335})
            self.assertEqual(res2['page']['width'], 400)
            self.assertEqual(res2['page']['height'], 320)
            self.assertEqual(res2['page']['psd_crop_rect'], [60, 45, 460, 365])

            # Verify JSON project persistence preserves psd_crop_rect
            jpath = Path(tmp) / 'proj.json'
            studio.save_json_project(key, {'path': str(jpath)})
            loaded_j, _, _, _ = studio._load_json_project_file(jpath)
            self.assertEqual(loaded_j[0].psd_crop_rect, [60, 45, 460, 365])

            # Verify prepare_job includes psd_crop_rect
            pages_cur, _ = studio.load(key)
            job = pe.prepare_job(Path(tmp) / 'job1', studio._page_original_image(pages_cur[0]), pages_cur[0])
            self.assertEqual(job['psd_crop_rect'], [60, 45, 460, 365])
            self.assertEqual(job['doc_width'], 400)
            self.assertEqual(job['doc_height'], 320)

            # Undo Crop #2 -> back to [40, 30, 560, 450]
            u2 = studio.action(key, 0, 'crop_restore', {'snapshot_id': res2['before_id']})
            self.assertEqual(u2['page']['width'], 520)
            self.assertEqual(u2['page']['height'], 420)
            self.assertEqual(u2['page']['psd_crop_rect'], [40, 30, 560, 450])

            # Undo Crop #1 -> back to full 640x480 and empty psd_crop_rect
            u1 = studio.action(key, 0, 'crop_restore', {'snapshot_id': res1['before_id']})
            self.assertEqual(u1['page']['width'], 640)
            self.assertEqual(u1['page']['height'], 480)
            self.assertEqual(u1['page']['psd_crop_rect'], [])

    def test_photoshop_jsx_and_photopea_export_contain_crop_command(self):
        root = Path(__file__).resolve().parent.parent
        jsx = (root / 'photoshop_export.jsx').read_text(encoding='utf-8')
        ppa_src = (root / 'photopea_export.py').read_text(encoding='utf-8')
        self.assertIn('job.psd_crop_rect', jsx)
        self.assertIn('document.crop(', jsx)
        self.assertIn('document.resizeCanvas(', jsx)
        self.assertIn("job.get('psd_crop_rect')", ppa_src)
        self.assertIn('d.crop([x1,y1,x2,y2]);', ppa_src)
        self.assertIn('d.resizeCanvas(', ppa_src)

    def test_psd_crop_rect_expand_negative_persists_and_forces_inpaint_replace(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'studio'):
            src_psd = Path(tmp) / 'expand_ep01.psd'
            _make_customer_psd(src_psd, include_inpaint=True, inpaint_name='inpaint')
            page = psd_import.import_psd_file(src_psd, Path(tmp) / 'imported')
            key = 'psdcrop_exp'
            studio.save(key, 'expand_ep01.psd', [page], {})

            # Expand top -50px and bottom +200px => [0, -50, 640, 680] (640x730)
            res1 = studio.action(key, 0, 'crop', {'x1': 0, 'y1': -50, 'x2': 640, 'y2': 680, 'fill_mode': 'white'})
            self.assertTrue(res1['cropped'])
            self.assertTrue(res1['expanded'])
            self.assertEqual(res1['page']['width'], 640)
            self.assertEqual(res1['page']['height'], 730)
            self.assertEqual(res1['page']['psd_crop_rect'], [0, -50, 640, 680])

            # Cumulative shrink left +40 and expand right +60 => [40, -50, 700, 680] (660x730)
            res2 = studio.action(key, 0, 'crop', {'x1': 40, 'y1': 0, 'x2': 700, 'y2': 730, 'fill_mode': 'black'})
            self.assertEqual(res2['page']['width'], 660)
            self.assertEqual(res2['page']['height'], 730)
            self.assertEqual(res2['page']['psd_crop_rect'], [40, -50, 700, 680])

            # Verify JSON project persistence preserves negative psd_crop_rect!
            jpath = Path(tmp) / 'proj_exp.json'
            studio.save_json_project(key, {'path': str(jpath)})
            loaded_j, _, _, _ = studio._load_json_project_file(jpath)
            self.assertEqual(loaded_j[0].psd_crop_rect, [40, -50, 700, 680])

            # Verify prepare_job includes negative psd_crop_rect AND generates inpaint_replace_path!
            pages_cur, _ = studio.load(key)
            job = pe.prepare_job(Path(tmp) / 'job_exp', studio._page_original_image(pages_cur[0]), pages_cur[0])
            self.assertEqual(job['psd_crop_rect'], [40, -50, 700, 680])
            self.assertTrue(job['inpaint_replace_path'])
            with Image.open(job['inpaint_replace_path']) as inp_upd:
                self.assertEqual(inp_upd.size, (660, 730))

            # Undo back to 640x480
            studio.action(key, 0, 'crop_restore', {'snapshot_id': res2['before_id']})
            u1 = studio.action(key, 0, 'crop_restore', {'snapshot_id': res1['before_id']})
            self.assertEqual(u1['page']['width'], 640)
            self.assertEqual(u1['page']['height'], 480)
            self.assertEqual(u1['page']['psd_crop_rect'], [])


class HeartSymbolAndFontFallbackUnitTests(unittest.TestCase):
    def test_ui_symbol_buttons_and_font_fallback_contracts(self):
        root = Path(__file__).resolve().parent.parent
        html = (root / 'web' / 'index.html').read_text(encoding='utf-8')
        css = (root / 'web' / 'studio.css').read_text(encoding='utf-8')
        js = (root / 'web' / 'studio.js').read_text(encoding='utf-8')
        fx_jsx = (root / 'text_layer_fx.jsx').read_text(encoding='utf-8')

        for sym in ('data-sym="♥"', 'data-sym="♡"', 'data-sym="♪"', 'data-sym="★"'):
            self.assertIn(sym, html)
        self.assertIn('Segoe UI Symbol', css)
        self.assertIn('.sym-btn{', css)
        self.assertIn("'Segoe UI Symbol', 'Arial Unicode MS', 'Noto Sans Symbols 2', sans-serif", js)
        self.assertIn('data.font_spans', fx_jsx)

    def test_export_jpg_renders_real_hearts_not_tofu_with_thai_font_and_fx(self):
        # TH Sarabun New Bold has NO ♥ / ♡ glyphs — verify fallback renders real filled & outline hearts!
        info = tl.resolve_font('TH Sarabun New Bold')
        self.assertNotIn(ord('♥'), info.cmap)
        self.assertNotIn(ord('♡'), info.cmap)

        # Verify glyph fallback span calculation
        text = 'รักนะ ♥ ♡'
        fb_spans = wt.compute_font_fallback_spans(
            text, primary_path=info.path, primary_postscript=info.postscript, primary_cmap=info.cmap
        )
        self.assertEqual(len(fb_spans), 2)
        self.assertEqual((fb_spans[0]['start'], fb_spans[0]['end']), (6, 7))
        self.assertEqual((fb_spans[1]['start'], fb_spans[1]['end']), (8, 9))
        self.assertIn(fb_spans[0]['font'], ('SegoeUISymbol', 'ArialMT'))
        self.assertEqual(fb_spans[1]['font'], 'SegoeUISymbol')

        # Render individual ♥ and ♡ via TextRenderer with TH Sarabun New Bold
        with wt.TextRenderer(48, info.path, info.family, info.weight, info.italic) as r:
            solid_tile = r.render_rich(['♥'], base_color=(220, 20, 60))
            outline_tile = r.render_rich(['♡'], base_color=(220, 20, 60))
            # Compare against raw tofu box (U+FFFD / private use) to prove real glyphs were drawn
            a_solid = np.asarray(solid_tile.getchannel('A'))
            a_outline = np.asarray(outline_tile.getchannel('A'))
            sh, sw = a_solid.shape
            oh, ow = a_outline.shape
            # Filled heart ♥ has solid center ink (255), outline heart ♡ has hollow center (0) and distinct stroke pixels
            self.assertGreater(int(a_solid[sh // 2, sw // 2]), 200)
            self.assertLess(int(a_outline[oh // 2, ow // 2]), 20)
            self.assertGreater(int(np.count_nonzero(a_solid > 128)), int(np.count_nonzero(a_outline > 128)) * 1.8)

        # Full Export JPG pipeline via render_page_for_jpg with Stroke + Outer Glow + inline color on ♥
        with tempfile.TemporaryDirectory() as tmp:
            bg_path = Path(tmp) / 'bg.png'
            bg = Image.new('RGB', (500, 300), (255, 255, 255))
            bg.save(bg_path)
            b = Bubble(box=[40, 60, 460, 220], text='LOVE', translation='รักนะ ♥ ♡', score=0.99)
            b.text_layer = tl.layout_text(bg, b, font_choice='TH Sarabun New Bold')
            self.assertIn('♥', b.text_layer['text'])
            self.assertIn('♡', b.text_layer['text'])
            b.text_layer['text'] = 'รักนะ ♥ ♡'
            b.text_layer['font_size'] = 44
            b.text_layer['color'] = [15, 15, 15]
            b.text_layer['color_spans'] = [{'start': 6, 'end': 7, 'color': '#ef4444'}]
            b.text_layer['stroke'] = {'enabled': True, 'color': [255, 230, 0], 'size': 3, 'position': 'outside', 'opacity': 100, 'blend_mode': 'normal'}
            page = Page(str(bg_path), [b])

            jpg_im = studio.render_page_for_jpg(page, include_overlays=True)
            jpg_arr = np.asarray(jpg_im)
            # Red pixels from colored ♥ must appear on the rendered JPG!
            red_px = int(np.count_nonzero((jpg_arr[:, :, 0] > 190) & (jpg_arr[:, :, 1] < 90) & (jpg_arr[:, :, 2] < 90)))
            self.assertGreater(red_px, 150, f'Expected red ♥ pixels in Export JPG, got {red_px}')
            # Yellow stroke pixels must also appear
            yellow_px = int(np.count_nonzero((jpg_arr[:, :, 0] > 210) & (jpg_arr[:, :, 1] > 190) & (jpg_arr[:, :, 2] < 60)))
            self.assertGreater(yellow_px, 200)

            # Verify prepare_job attaches font_spans for PSD export
            job = pe.prepare_job(Path(tmp) / 'psd_job', bg, page)
            self.assertEqual(len(job['texts']), 1)
            self.assertEqual(len(job['texts'][0].get('font_spans') or []), 2)
            self.assertEqual(job['texts'][0]['font_spans'][0]['font'], 'SegoeUISymbol')


@unittest.skipUnless(os.getenv('TEST_PHOTOPEA_LIVE') == '1', 'requires live Photopea')
class LivePhotopeaCropAndHeartsTests(unittest.TestCase):
    def test_live_photopea_psd_crop_roundtrip_and_hearts_txtt(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'studio'):
            src_psd = Path(tmp) / 'customer.psd'
            # Build a genuine Photopea-compatible customer PSD: hidden Background + visible inpaint + visible TypeLayer
            w, h = 640, 480
            orig_im = Image.new('RGB', (w, h), (180, 70, 70))
            do = ImageDraw.Draw(orig_im)
            do.ellipse((40, 30, 310, 210), fill=(255, 255, 255), outline=(15, 15, 15), width=4)
            do.rectangle((110, 95, 240, 145), fill=(20, 20, 20))
            do.rectangle((480, 340, 620, 460), fill=(40, 200, 90))  # distinctive corner marker outside crop

            clean_im = Image.new('RGB', (w, h), (90, 140, 190))
            dc = ImageDraw.Draw(clean_im)
            dc.ellipse((40, 30, 310, 210), fill=(255, 255, 255), outline=(15, 15, 15), width=4)
            dc.rectangle((340, 220, 470, 320), fill=(250, 210, 40))  # distinctive marker inside crop

            from psd_tools.api.layers import PixelLayer
            src_psd_obj = PSDImage.new('RGB', (w, h), color=(255, 255, 255))
            bg_l = PixelLayer.frompil(orig_im, src_psd_obj, name='Background')
            bg_l.visible = False
            src_psd_obj.append(bg_l)
            inp_l = PixelLayer.frompil(clean_im, src_psd_obj, name='inpaint')
            inp_l.visible = True
            src_psd_obj.append(inp_l)
            src_psd_obj.save(str(src_psd))

            page = psd_import.import_psd_file(src_psd, Path(tmp) / 'imported')
            # Add a bubble with heart text inside the bubble at (80..270, 70..170)
            b0 = Bubble(box=[80, 70, 270, 170], text='LOVE', translation='รักนะ ♥ ♡', score=0.99)
            b0.text_layer = tl.layout_text(clean_im, b0, font_choice='TH Sarabun New Bold')
            page.bubbles = [b0]
            key = 'live_crop_hearts'
            studio.save(key, 'customer.psd', [page], {})

            # Put heart text + red inline color on ♥ in Bubble 1 before cropping
            b0_id = page.bubbles[0].id
            studio.action(key, 0, 'edit', {
                'id': b0_id,
                'translation': 'รักนะ ♥ ♡',
                'font_choice': 'TH Sarabun New Bold',
                'font_size': 32,
                'color': [20, 20, 20],
                'color_spans': [{'start': 6, 'end': 7, 'color': '#ee2244'}],
            })

            # Crop the PSD from 640x480 to [40, 30, 520, 390] -> 480x360!
            r = studio.action(key, 0, 'crop', {'x1': 40, 'y1': 30, 'x2': 520, 'y2': 390})
            self.assertTrue(r.get('cropped'))
            pages_cropped, _ = studio.load(key)
            p_crop = pages_cropped[0]
            self.assertEqual(p_crop.psd_crop_rect, [40, 30, 520, 390])
            expected_box = list(p_crop.bubbles[0].text_layer['box'])
            expected_cx = (expected_box[0] + expected_box[2]) / 2.0
            expected_cy = (expected_box[1] + expected_box[3]) / 2.0

            out_psd_path = Path(tmp) / 'exported_cropped_hearts.psd'
            report = ppa.export_psd_photopea(studio._page_original_image(p_crop), p_crop, out_psd_path)
            self.assertTrue(report.get('ok'))
            self.assertTrue(out_psd_path.is_file())
            self.assertIn('seguisym.ttf', [fn.lower() for fn in report.get('loaded_fonts', [])])

            # Inspect exported PSD via psd-tools
            out_psd = PSDImage.open(str(out_psd_path))
            # 1) Document dimensions MUST match exact cropped size 480x360!
            self.assertEqual((out_psd.width, out_psd.height), (480, 360))

            # 2) Hidden original 'Background' layer + visible 'inpaint' layer MUST both be cropped to 480x360!
            layers_by_name = {l.name.strip().lower(): l for l in out_psd.descendants() if l.kind != 'group'}
            self.assertIn('background', layers_by_name)
            self.assertIn('inpaint', layers_by_name)
            bg_lyr = layers_by_name['background']
            inp_lyr = layers_by_name['inpaint']
            self.assertFalse(bg_lyr.visible)
            self.assertTrue(inp_lyr.visible)
            self.assertEqual((bg_lyr.width, bg_lyr.height), (480, 360))
            self.assertEqual((inp_lyr.width, inp_lyr.height), (480, 360))
            self.assertEqual((bg_lyr.left, bg_lyr.top), (0, 0))
            self.assertEqual((inp_lyr.left, inp_lyr.top), (0, 0))

            # Verify cropped pixels of hidden Background layer match orig_im.crop((40,30,520,390))!
            bg_pil = bg_lyr.topil().convert('RGB')
            exp_bg_pil = orig_im.crop((40, 30, 520, 390)).convert('RGB')
            bg_diff = float(np.mean(np.abs(np.asarray(bg_pil, dtype=np.float32) - np.asarray(exp_bg_pil, dtype=np.float32))))
            self.assertLess(bg_diff, 4.0, f'Hidden Background pixels do not match cropped original: mean diff={bg_diff}')

            # Verify cropped pixels of inpaint layer match clean_im.crop((40,30,520,390))!
            inp_pil = inp_lyr.topil().convert('RGB')
            exp_inp_pil = clean_im.crop((40, 30, 520, 390)).convert('RGB')
            inp_diff = float(np.mean(np.abs(np.asarray(inp_pil, dtype=np.float32) - np.asarray(exp_inp_pil, dtype=np.float32))))
            self.assertLess(inp_diff, 4.0, f'Inpaint pixels do not match cropped clean image: mean diff={inp_diff}')

            # 3) Text Layer position matches cropped coordinates 1:1 AND Txtt switches font to SegoeUISymbol on ♥ / ♡!
            type_layers = [l for l in out_psd.descendants() if l.kind == 'type']
            self.assertGreaterEqual(len(type_layers), 1)
            heart_tl = next(l for l in type_layers if '♥' in str(l.text))
            tl_cx = (heart_tl.left + heart_tl.right) / 2.0
            tl_cy = (heart_tl.top + heart_tl.bottom) / 2.0
            self.assertAlmostEqual(tl_cx, expected_cx, delta=6.0)
            self.assertAlmostEqual(tl_cy, expected_cy, delta=6.0)

            ed = heart_tl.engine_dict
            font_set = [str(f.get('Name', '')) for f in heart_tl.resource_dict.get('FontSet', [])]
            self.assertTrue(any('THSarabunNew' in fn for fn in font_set), f'Primary font missing from FontSet: {font_set}')
            self.assertTrue(any('SegoeUISymbol' in fn for fn in font_set), f'SegoeUISymbol missing from FontSet: {font_set}')

            # Verify StyleRun assigns SegoeUISymbol to ♥ and ♡
            run_lens = [int(v) for v in ed['StyleRun']['RunLengthArray']]
            run_arr = ed['StyleRun']['RunArray']
            raw_ed_text = ed['Editor']['Text']
            full_str = str(getattr(raw_ed_text, 'value', raw_ed_text))
            pos = 0
            font_by_char = {}
            for rlen, rdata in zip(run_lens, run_arr):
                f_idx = int(rdata['StyleSheet']['StyleSheetData'].get('Font', 0))
                f_name = font_set[f_idx] if 0 <= f_idx < len(font_set) else ''
                for ci in range(pos, min(len(full_str), pos + rlen)):
                    font_by_char[ci] = f_name
                pos += rlen
            idx_solid = full_str.index('♥')
            idx_outline = full_str.index('♡')
            self.assertIn('SegoeUISymbol', font_by_char.get(idx_solid, ''))
            self.assertIn('SegoeUISymbol', font_by_char.get(idx_outline, ''))
            self.assertIn('THSarabunNew', font_by_char.get(0, ''))

            # Verify rendered Text Layer bitmap in PSD has red pixels for ♥ (not empty/tofu)
            tl_rgba = heart_tl.topil().convert('RGBA')
            tl_arr = np.asarray(tl_rgba)
            red_heart_px = int(np.count_nonzero((tl_arr[:, :, 3] > 100) & (tl_arr[:, :, 0] > 180) & (tl_arr[:, :, 1] < 90)))
            self.assertGreater(red_heart_px, 40, f'Expected rendered red ♥ pixels in PSD type layer, got {red_heart_px}')

    def test_live_photopea_psd_expand_canvas_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'studio'):
            src_psd = Path(tmp) / 'customer_expand.psd'
            w, h = 640, 480
            orig_im = Image.new('RGB', (w, h), (180, 70, 70))
            do = ImageDraw.Draw(orig_im)
            do.ellipse((60, 50, 340, 220), fill=(255, 255, 255), outline=(15, 15, 15), width=4)
            do.rectangle((460, 320, 610, 450), fill=(40, 200, 90))

            clean_im = Image.new('RGB', (w, h), (90, 140, 190))
            dc = ImageDraw.Draw(clean_im)
            dc.ellipse((60, 50, 340, 220), fill=(255, 255, 255), outline=(15, 15, 15), width=4)
            dc.rectangle((360, 240, 500, 340), fill=(250, 210, 40))

            from psd_tools.api.layers import PixelLayer
            src_psd_obj = PSDImage.new('RGB', (w, h), color=(255, 255, 255))
            bg_l = PixelLayer.frompil(orig_im, src_psd_obj, name='Background')
            bg_l.visible = False
            src_psd_obj.append(bg_l)
            inp_l = PixelLayer.frompil(clean_im, src_psd_obj, name='inpaint')
            inp_l.visible = True
            src_psd_obj.append(inp_l)
            src_psd_obj.save(str(src_psd))

            page = psd_import.import_psd_file(src_psd, Path(tmp) / 'imported')
            ov_path = Path(tmp) / 'credit_badge.png'
            Image.new('RGBA', (120, 50), (245, 158, 11, 255)).save(ov_path)
            page.image_overlays = [{
                'id': 'ov_live_1',
                'name': 'Credit',
                'image_path': str(ov_path),
                'x': 260.0,
                'y': 380.0,
                'width': 120.0,
                'height': 50.0,
                'rotation': 0.0,
                'opacity': 100,
                'visible': True,
            }]
            b0 = Bubble(box=[80, 70, 320, 190], text='EXPAND', translation='ทดสอบขยายขอบ', score=0.99)
            b0.text_layer = tl.layout_text(clean_im, b0, font_choice='TH Sarabun New Bold')
            page.bubbles = [b0]
            key = 'live_expand_psd'
            studio.save(key, 'customer_expand.psd', [page], {})

            # Expand Crop bottom +200px (and top -50px) with white fill => [0, -50, 640, 680] -> 640x730!
            r = studio.action(key, 0, 'crop', {'x1': 0, 'y1': -50, 'x2': 640, 'y2': 680, 'fill_mode': 'white'})
            self.assertTrue(r.get('cropped'))
            self.assertTrue(r.get('expanded'))
            pages_exp, _ = studio.load(key)
            p_exp = pages_exp[0]
            self.assertEqual(p_exp.psd_crop_rect, [0, -50, 640, 680])
            expected_box = list(p_exp.bubbles[0].text_layer['box'])
            expected_cx = (expected_box[0] + expected_box[2]) / 2.0
            expected_cy = (expected_box[1] + expected_box[3]) / 2.0

            out_psd_path = Path(tmp) / 'exported_expanded.psd'
            report = ppa.export_psd_photopea(studio._page_original_image(p_exp), p_exp, out_psd_path)
            self.assertTrue(report.get('ok'))
            self.assertTrue(out_psd_path.is_file())

            out_psd = PSDImage.open(str(out_psd_path))
            # 1) Exported PSD dimensions MUST match exact expanded size 640x730!
            self.assertEqual((out_psd.width, out_psd.height), (640, 730))

            # 2) Hidden original 'Background' layer MUST still exist, stay hidden, and be shifted to top=50!
            layers_by_name = {l.name.strip().lower(): l for l in out_psd.descendants() if l.kind != 'group'}
            self.assertIn('background', layers_by_name)
            self.assertIn('inpaint', layers_by_name)
            self.assertIn('credit', layers_by_name)
            bg_lyr = layers_by_name['background']
            inp_lyr = layers_by_name['inpaint']
            ov_lyr = layers_by_name['credit']
            self.assertFalse(bg_lyr.visible)
            self.assertTrue(inp_lyr.visible)
            self.assertEqual((bg_lyr.left, bg_lyr.top), (0, 50))
            self.assertEqual((bg_lyr.width, bg_lyr.height), (640, 480))
            bg_diff = float(np.mean(np.abs(np.asarray(bg_lyr.topil().convert('RGB'), dtype=np.float32) - np.asarray(orig_im, dtype=np.float32))))
            self.assertLess(bg_diff, 4.0, f'Hidden Background pixels drifted: mean diff={bg_diff}')

            # 3) Visible 'inpaint' layer MUST cover full 640x730 with white fill on top 50px and bottom 200px!
            self.assertEqual((inp_lyr.left, inp_lyr.top, inp_lyr.width, inp_lyr.height), (0, 0, 640, 730))
            inp_pil = inp_lyr.topil().convert('RGB')
            self.assertEqual(inp_pil.getpixel((320, 20)), (255, 255, 255))
            self.assertEqual(inp_pil.getpixel((320, 650)), (255, 255, 255))
            # Yellow marker inside clean_im at (360..500, 240..340) -> shifted to (360..500, 290..390)
            ym = inp_pil.getpixel((420, 340))
            self.assertGreater(ym[0], 220)
            self.assertGreater(ym[1], 190)
            self.assertLess(ym[2], 70)

            # 4) Image overlay shifted by (0, +50) -> (260, 430)
            self.assertAlmostEqual(ov_lyr.left, 260, delta=2)
            self.assertAlmostEqual(ov_lyr.top, 430, delta=2)

            # 5) Text Layer position matches shifted coordinates 1:1!
            type_layers = [l for l in out_psd.descendants() if l.kind == 'type']
            self.assertGreaterEqual(len(type_layers), 1)
            tl_lyr = type_layers[0]
            tl_cx = (tl_lyr.left + tl_lyr.right) / 2.0
            tl_cy = (tl_lyr.top + tl_lyr.bottom) / 2.0
            self.assertAlmostEqual(tl_cx, expected_cx, delta=6.0)
            self.assertAlmostEqual(tl_cy, expected_cy, delta=6.0)


@unittest.skipUnless(os.getenv('TEST_STUDIO_BROWSER') == '1', 'requires Chromium')
class HeartButtonsBrowserTests(unittest.TestCase):
    def test_quick_insert_symbol_buttons_and_responsive_1280x720(self):
        import uvicorn
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'studio'):
            img_path = Path(tmp) / 'heart_page.png'
            im = Image.new('RGB', (720, 900), (248, 250, 252))
            ImageDraw.Draw(im).ellipse((120, 120, 480, 320), fill=(255, 255, 255), outline=(20, 20, 20), width=4)
            im.save(img_path)

            b = Bubble(box=[120, 120, 480, 320], text='LOVE', translation='รักนะ', score=0.99)
            b.text_layer = tl.layout_text(im, b, font_choice='TH Sarabun New Bold')
            key = 'heartbrowser'
            studio.save(key, 'heart_page.png', [Page(str(img_path), [b])], {})

            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
                server = uvicorn.Server(uvicorn.Config(studio.app, log_level='warning'))
                thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]})
                thread.start()
                try:
                    for _ in range(300):
                        if server.started:
                            break
                        time.sleep(0.02)
                    self.assertTrue(server.started)

                    with sync_playwright() as pw:
                        browser = pw.chromium.launch(headless=True)
                        ctx = browser.new_context(viewport={'width': 1280, 'height': 720})
                        tab = ctx.new_page()
                        errors = []
                        tab.on('pageerror', lambda err: errors.append(str(err)))
                        tab.add_init_script(f"localStorage.setItem('studio-project', '{key}');")
                        tab.goto(f'http://127.0.0.1:{port}/', wait_until='networkidle')
                        tab.locator('#thai').wait_for(state='visible', timeout=15000)

                        # Verify symbol buttons fit cleanly inside #right panel at 1280x720 with no overflow!
                        fit = tab.evaluate("""() => {
                          const right = document.getElementById('right').getBoundingClientRect();
                          const btns = Array.from(document.querySelectorAll('.sym-btn')).map(b => {
                            const r = b.getBoundingClientRect();
                            return { sym: b.dataset.sym, left: r.left, right: r.right, top: r.top, bottom: r.bottom, w: r.width, h: r.height };
                          });
                          return { rightEdge: right.right, leftEdge: right.left, btns };
                        }""")
                        self.assertEqual([x['sym'] for x in fit['btns']], ['♥', '♡', '♪', '★'])
                        for x in fit['btns']:
                            self.assertGreater(x['w'], 15)
                            self.assertLessEqual(x['right'], fit['rightEdge'] + 1)
                            self.assertGreaterEqual(x['left'], fit['leftEdge'] - 1)

                        # Place cursor in middle of "รักนะ" (after "รัก" = index 3) and click ♥, then end and click ♡
                        tab.evaluate("""() => {
                          const ta = document.getElementById('thai');
                          ta.focus();
                          ta.setSelectionRange(3, 3);
                        }""")
                        tab.locator('.sym-btn[data-sym="♥"]').click()
                        self.assertEqual(tab.locator('#thai').input_value(), 'รัก♥นะ')

                        tab.evaluate("""() => {
                          const ta = document.getElementById('thai');
                          ta.focus();
                          ta.setSelectionRange(ta.value.length, ta.value.length);
                        }""")
                        tab.locator('.sym-btn[data-sym="♡"]').click()
                        self.assertEqual(tab.locator('#thai').input_value(), 'รัก♥นะ♡')

                        # Verify canvas text box uses Segoe UI Symbol fallback in font-family
                        tab.locator('#views button', has_text='Text').click()
                        tab.wait_for_timeout(120)
                        canvas_info = tab.evaluate(f"""() => {{
                          const el = document.querySelector('.bubble[data-id="{b.id}"]');
                          return {{
                            ff: el ? el.style.fontFamily : '',
                            txt: el ? el.querySelector('.txt-fill')?.textContent : '',
                          }};
                        }}""")
                        self.assertIn('Segoe UI Symbol', canvas_info['ff'])
                        self.assertEqual(canvas_info['txt'], 'รัก♥นะ♡')
                        self.assertEqual(errors, [])
                        browser.close()
                finally:
                    server.should_exit = True
                    thread.join(timeout=5)


if __name__ == '__main__':
    unittest.main()
