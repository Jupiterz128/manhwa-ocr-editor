"""Unit, V8/JSX, Chromium E2E, 60fps perf, responsive, and Photopea visual parity tests for Motion Blur FX & Unlocked Text Size."""
import io
import json
import math
import os
import socket
import struct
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
from psd_tools.api.layers import PixelLayer
from psd_tools.constants import Resource
from psd_tools.psd.image_resources import ImageResource

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import manhwa_ocr as core
import photopea_export as ppa
import psd_import
import web_api as studio
from manhwa_ocr import Bubble, Page, read_mtp, write_mtp
from text_layout import (
    FONT_NAME,
    composite_rich_text_on_canvas,
    fast_wrap_existing_text,
    layout_text,
    render_rich_text_tile,
    validate_layer,
)
from text_style_sampler import (
    apply_motion_blur_rgba,
    build_motion_blur_kernel,
    composite_styled_tile,
    effects,
    styled_tile,
)
from windows_text import compute_safe_dib_margins


def _make_dpi_source_psd(path: Path, im: Image.Image, dpi: int) -> Path:
    psd = PSDImage.new('RGB', im.size)
    h_fixed = int(dpi * 65536)
    res_bytes = struct.pack('>IHHIHH', h_fixed, 1, 2, h_fixed, 1, 2)
    psd.image_resources[Resource.RESOLUTION_INFO] = ImageResource(
        key=Resource.RESOLUTION_INFO, name='', data=res_bytes
    )
    lyr = PixelLayer.frompil(im, psd, name='inpaint', top=0, left=0)
    lyr.visible = True
    psd.append(lyr)
    psd.save(str(path))
    return path


def _measure_directional_spread(alpha_u8: np.ndarray):
    """Measure center-of-mass and directional spread (std along x, y, / diag, \\ diag)."""
    ys, xs = np.nonzero(alpha_u8 > 5)
    if len(xs) == 0:
        return None
    w = alpha_u8[ys, xs].astype(np.float64)
    w /= w.sum()
    cx = float((xs * w).sum())
    cy = float((ys * w).sum())
    dx = xs - cx
    dy = ys - cy
    sx = float(math.sqrt(float((dx * dx * w).sum())))
    sy = float(math.sqrt(float((dy * dy * w).sum())))
    # Photoshop +45° axis: u = (dx - dy)/sqrt(2) (bottom-left to top-right `/`)
    # Photoshop -45° axis: v = (dx + dy)/sqrt(2) (top-left to bottom-right `\`)
    u = (dx - dy) * (1.0 / math.sqrt(2.0))
    v = (dx + dy) * (1.0 / math.sqrt(2.0))
    su = float(math.sqrt(float((u * u * w).sum())))
    sv = float(math.sqrt(float((v * v * w).sum())))
    return {
        'cx': cx,
        'cy': cy,
        'sx': sx,
        'sy': sy,
        's_pos45': su,
        's_neg45': sv,
        'bbox': (int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())),
    }


class MotionBlurUnitTests(unittest.TestCase):
    def test_effects_motion_blur_defaults_normalization_and_angle_folding(self):
        default_mb = effects()['motion_blur']
        self.assertEqual(default_mb, {'enabled': False, 'angle': 0, 'distance': 16})

        legacy = effects({'stroke': {'enabled': True, 'color': [0, 0, 0], 'size': 3}})
        self.assertFalse(legacy['motion_blur']['enabled'])
        self.assertEqual(legacy['motion_blur']['angle'], 0)
        self.assertEqual(legacy['motion_blur']['distance'], 16)

        cases = [
            (0, 0),
            (45, 45),
            (90, 90),
            (-45, -45),
            (-90, -90),
            (135, -45),
            (-135, 45),
            (180, 0),
            (-180, 0),
        ]
        for raw_ang, expected_ang in cases:
            mb = effects({'motion_blur': {'enabled': True, 'angle': raw_ang, 'distance': 32}})['motion_blur']
            self.assertEqual(mb['angle'], expected_ang, f'angle {raw_ang} -> {expected_ang}')
            self.assertEqual(mb['distance'], 32)
            self.assertTrue(mb['enabled'])

        clamped_hi = effects({'motion_blur': {'enabled': True, 'angle': 30, 'distance': 999}})['motion_blur']
        self.assertEqual(clamped_hi['distance'], 150)
        clamped_lo = effects({'motion_blur': {'enabled': True, 'angle': 30, 'distance': -5}})['motion_blur']
        self.assertEqual(clamped_lo['distance'], 1)

    def test_directional_motion_blur_angles_padding_and_premultiplied_no_dark_halo(self):
        # White 11x11 square centered in a 31x31 transparent tile
        tile = Image.new('RGBA', (31, 31), (0, 0, 0, 0))
        ImageDraw.Draw(tile).rectangle((10, 10, 20, 20), fill=(255, 255, 255, 255))
        dist = 40

        for angle in (0, 90, 45, -45):
            out = apply_motion_blur_rgba(tile, angle_deg=angle, distance=dist)
            # Padding >= ceil(distance) + 8 on all four sides -> min expansion 2 * (40 + 8) = 96
            self.assertGreaterEqual(out.width, tile.width + 2 * (dist + 8))
            self.assertGreaterEqual(out.height, tile.height + 2 * (dist + 8))

            arr = np.asarray(out)
            alpha = arr[:, :, 3]
            # Border pixels must remain strictly transparent (never clipped!)
            self.assertEqual(int(alpha[0, :].max()), 0, f'top clipped at angle={angle}')
            self.assertEqual(int(alpha[-1, :].max()), 0, f'bottom clipped at angle={angle}')
            self.assertEqual(int(alpha[:, 0].max()), 0, f'left clipped at angle={angle}')
            self.assertEqual(int(alpha[:, -1].max()), 0, f'right clipped at angle={angle}')

            # Premultiplied RGBA check: every visible blurred pixel of pure white must stay pure white (no dark halo)
            vis = alpha > 4
            self.assertTrue(vis.any())
            self.assertGreaterEqual(int(arr[:, :, 0][vis].min()), 250, f'dark halo detected at angle={angle}')
            self.assertGreaterEqual(int(arr[:, :, 1][vis].min()), 250, f'dark halo detected at angle={angle}')
            self.assertGreaterEqual(int(arr[:, :, 2][vis].min()), 250, f'dark halo detected at angle={angle}')

            # Center of mass must stay centered symmetrically
            sp = _measure_directional_spread(alpha)
            self.assertAlmostEqual(sp['cx'], (out.width - 1) / 2.0, delta=0.6)
            self.assertAlmostEqual(sp['cy'], (out.height - 1) / 2.0, delta=0.6)

            if angle == 0:
                self.assertGreater(sp['sx'], sp['sy'] * 2.5)
            elif angle == 90:
                self.assertGreater(sp['sy'], sp['sx'] * 2.5)
            elif angle == 45:
                # +45° Photoshop = bottom-left to top-right `/`
                self.assertGreater(sp['s_pos45'], sp['s_neg45'] * 2.5)
            elif angle == -45:
                # -45° Photoshop = top-left to bottom-right `\`
                self.assertGreater(sp['s_neg45'], sp['s_pos45'] * 2.5)

    def test_composite_styled_tile_with_motion_blur_and_thai_diacritics(self):
        bg = Image.new('RGBA', (700, 360), (245, 245, 245, 255))
        layer = {
            'text': 'เปรี้ยง!! กี๊ดดด',
            'font_size': 64,
            'font_choice': FONT_NAME,
            'alignment': 'center',
            'color': [220, 20, 20],
            'box': [120.0, 110.0, 580.0, 250.0],
            'stroke': {'enabled': True, 'color': [255, 255, 255], 'size': 4, 'position': 'outside', 'opacity': 100, 'blend_mode': 'Normal'},
            'motion_blur': {'enabled': True, 'angle': 0, 'distance': 36},
        }
        tile_no_mb = render_rich_text_tile({**layer, 'motion_blur': {'enabled': False, 'angle': 0, 'distance': 36}})
        tile_mb = render_rich_text_tile(layer)
        self.assertIsNotNone(tile_no_mb)
        self.assertIsNotNone(tile_mb)
        # Blurred tile must spread horizontally wider than unblurred tile and never clip at edges
        a_mb = np.asarray(tile_mb)[:, :, 3]
        self.assertEqual(int(a_mb[0, :].max()), 0)
        self.assertEqual(int(a_mb[-1, :].max()), 0)
        self.assertEqual(int(a_mb[:, 0].max()), 0)
        self.assertEqual(int(a_mb[:, -1].max()), 0)
        bb_no = tile_no_mb.getchannel('A').getbbox()
        bb_mb = tile_mb.getchannel('A').getbbox()
        self.assertGreater((bb_mb[2] - bb_mb[0]), (bb_no[2] - bb_no[0]) + 20)

        self.assertTrue(composite_rich_text_on_canvas(bg, layer))
        arr = np.asarray(bg.convert('RGB'))
        # Red pixels must be present on canvas
        red_excess = arr[:, :, 0].astype(np.int16) - arr[:, :, 2].astype(np.int16)
        self.assertGreater(int((red_excess > 25).sum()), 300)

    def test_persistence_sqlite_json_mtp_and_style_library(self):
        im = Image.new('RGB', (500, 320), 'white')
        b = Bubble(box=[40, 40, 460, 260], text='SHAKE', translation='สั่นสะเทือน!!', score=0.99)
        b.text_layer = layout_text(im, b)
        mb_cfg = {'enabled': True, 'angle': 45, 'distance': 42}
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            with patch.object(studio, 'ROOT', tdir / 'store'), patch.object(
                studio, 'STYLE_LIBRARY_PATH', tdir / 'style_library.json'
            ):
                src = tdir / '01.png'
                im.save(src)
                studio.save('mb_unit', '01.png', [Page(str(src), [b])], {})
                studio.action('mb_unit', 0, 'edit', {'id': b.id, 'style': {'motion_blur': mb_cfg}})

                # SQLite reload
                loaded, _ = studio.load('mb_unit')
                self.assertEqual(loaded[0].bubbles[0].text_layer['motion_blur'], mb_cfg)

                # JSON project round-trip
                json_dest = tdir / 'mb_project.json'
                studio.save_json_project('mb_unit', {'path': str(json_dest)})
                j_pages, _, _, _ = studio._load_json_project_file(json_dest)
                self.assertEqual(j_pages[0].bubbles[0].text_layer['motion_blur'], mb_cfg)

                # .mtp round-trip
                mtp_dest = tdir / 'mb_project.mtp'
                write_mtp(mtp_dest, loaded, {}, threading.Event(), lambda _: None)
                m_pages, _, _ = read_mtp(mtp_dest, threading.Event(), lambda _: None)
                self.assertEqual(m_pages[0].bubbles[0].text_layer['motion_blur'], mb_cfg)

                # style_library.json save & load
                saved = studio.api_save_library_style({
                    'name': 'SFX สั่นแรง',
                    'include_fx': True,
                    'color': [255, 40, 40],
                    'motion_blur': mb_cfg,
                })
                self.assertTrue(saved['ok'])
                self.assertEqual(saved['style']['motion_blur'], mb_cfg)
                reloaded_lib = studio.load_style_library()
                self.assertEqual(reloaded_lib['styles'][0]['motion_blur'], mb_cfg)


class UnlockedFontSizeUnitTests(unittest.TestCase):
    def test_backend_accepts_large_font_sizes_up_to_1000_without_auto_shrink(self):
        im = Image.new('RGB', (800, 1200), 'white')
        b = Bubble(box=[40, 40, 760, 600], text='SFX', translation='เปรี้ยง!! กี๊ดดด', score=0.99)
        for sz in (250, 500):
            lyr = layout_text(im, b, 'เปรี้ยง!! กี๊ดดด', custom_size=sz)
            self.assertEqual(int(round(lyr['font_size'])), sz, f'font_size {sz} must not clamp or auto-shrink')
            validate_layer(lyr)

            wrapped = fast_wrap_existing_text('เปรี้ยง!! กี๊ดดด', FONT_NAME, sz, 2000)
            self.assertEqual(wrapped['font_size'], sz)

        # Validation upper/lower bounds
        valid_1000 = dict(lyr, font_size=1000)
        validate_layer(valid_1000)
        with self.assertRaises(ValueError):
            validate_layer(dict(lyr, font_size=1001))
        with self.assertRaises(ValueError):
            validate_layer(dict(lyr, font_size=5))

    def test_large_thai_diacritics_render_without_clipping_at_250_and_500px(self):
        for sz in (250, 500):
            top_pad, bot_pad, side_pad = compute_safe_dib_margins(sz)
            self.assertGreaterEqual(top_pad, sz)
            self.assertGreaterEqual(bot_pad, sz)

            plain_tile = render_rich_text_tile({
                'text': 'เปรง กด',
                'font_size': sz,
                'font_choice': FONT_NAME,
                'alignment': 'center',
                'color': [0, 0, 0],
            })
            diac_tile = render_rich_text_tile({
                'text': 'เปรี้ยง!! กี๊ดดด กู๊ด',
                'font_size': sz,
                'font_choice': FONT_NAME,
                'alignment': 'center',
                'color': [0, 0, 0],
            })
            self.assertIsNotNone(plain_tile)
            self.assertIsNotNone(diac_tile)
            # Thai upper/lower vowels & tone marks must increase ink height significantly beyond plain consonants
            self.assertGreater(diac_tile.height, plain_tile.height * 1.12, f'Thai diacritics clipped at {sz}px')
            # Height should scale proportionally to font size
            self.assertGreater(diac_tile.height, sz * 0.55)

    def test_web_api_and_psd_dpi_scale_parity_for_large_fonts(self):
        im = Image.new('RGB', (800, 1000), 'white')
        b = Bubble(box=[50, 50, 750, 400], text='BOOM', translation='เปรี้ยง!!', score=0.99)
        b.text_layer = layout_text(im, b)
        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'store'):
            src = Path(tmp) / 'big.png'
            im.save(src)
            studio.save('big_sz', 'big.png', [Page(str(src), [b])], {})
            for sz in (250, 500, 1000):
                studio.action('big_sz', 0, 'edit', {'id': b.id, 'font_size': sz, 'box': [-400, -100, 1200, 900]})
                loaded, _ = studio.load('big_sz')
                self.assertEqual(float(loaded[0].bubbles[0].text_layer['font_size']), float(sz))
            with self.assertRaises(Exception):
                studio.action('big_sz', 0, 'edit', {'id': b.id, 'font_size': 1001})

        # 72 DPI & 300 DPI conversion parity for 150, 300, 500, 1000px
        for dpi in (72.0, 96.0, 150.0, 300.0):
            for px in (150.0, 300.0, 500.0, 1000.0):
                pt = psd_import.font_size_px_to_pt(px, dpi)
                back_px = psd_import.font_size_pt_to_px(pt, dpi)
                self.assertAlmostEqual(back_px, px, delta=1e-4)
                # Verify Photoshop <= 1296pt native limit is respected at standard DPIs
                self.assertLessEqual(pt, 1296.0)


@unittest.skipUnless(os.getenv('TEST_STUDIO_BROWSER') == '1', 'requires Chromium (V8 + Playwright)')
class MotionBlurAndSizeUnlockBrowserTests(unittest.TestCase):
    def test_v8_jsx_smart_object_motion_blur_and_large_font_contracts(self):
        """Execute real text_layer_fx.jsx & Photopea Pass 2 script in V8 against an Action Manager mock."""
        from playwright.sync_api import sync_playwright

        root = Path(__file__).resolve().parents[1]
        fx_jsx = (root / 'text_layer_fx.jsx').read_text(encoding='utf-8')
        ps_jsx = (root / 'photoshop_export.jsx').read_text(encoding='utf-8')
        # Verify static contracts in photoshop_export.jsx
        self.assertIn('applyTextMotionBlurSmartFilter(document,layer,data,false)', ps_jsx)
        self.assertIn('sizePt>1296.0', ps_jsx)

        payload = {
            'font': 'THSarabunNew-Bold',
            'source_psd': False,
            'has_inpaint_replace': False,
            'patches': [],
            'overlays': [],
            'texts': [
                {
                    'id': 'b_plain',
                    'name': 'TEXT 001 - b_plain',
                    'text': 'เปรี้ยง!!',
                    'font': 'THSarabunNew-Bold',
                    'font_size': 500,
                    'color': [0, 0, 0],
                    'alignment': 'center',
                    'box': [50, 50, 750, 550],
                    'center': [400, 300],
                    'rotation': 0,
                    'stroke': {'enabled': True, 'color': [255, 255, 255], 'size': 4, 'position': 'outside', 'opacity': 100, 'blend_mode': 'Normal'},
                    'motion_blur': {'enabled': False, 'angle': 0, 'distance': 16},
                },
                {
                    'id': 'b_shake',
                    'name': 'TEXT 002 - b_shake',
                    'text': 'กี๊ดดด!!',
                    'font': 'THSarabunNew-Bold',
                    'font_size': 300,
                    'color': [255, 0, 0],
                    'alignment': 'center',
                    'box': [50, 600, 750, 950],
                    'center': [400, 775],
                    'rotation': 0,
                    'stroke': {'enabled': True, 'color': [255, 255, 255], 'size': 5, 'position': 'outside', 'opacity': 100, 'blend_mode': 'Normal'},
                    'motion_blur': {'enabled': True, 'angle': 45, 'distance': 38},
                },
            ],
        }
        pass2_script = ppa._photopea_build_pass2_script(payload)

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            tab = browser.new_page()
            try:
                res = tab.evaluate(
                    """(code) => {
                        const actions = [];
                        const echoes = [];
                        globalThis.DialogModes = { NO: 'NO' };
                        globalThis.AnchorPosition = { MIDDLECENTER: 'MC' };
                        globalThis.charIDToTypeID = (k) => 'C:' + k;
                        globalThis.stringIDToTypeID = (k) => 'S:' + k;
                        globalThis.ActionReference = class {
                            constructor() { this.ops = []; }
                            putProperty(a, b) { this.ops.push(['prop', a, b]); }
                            putEnumerated(a, b, c) { this.ops.push(['enum', a, b, c]); }
                        };
                        globalThis.ActionList = class {
                            constructor() { this.items = []; }
                            putObject(t, v) { this.items.push([t, v]); }
                        };
                        globalThis.ActionDescriptor = class {
                            constructor() { this.map = {}; }
                            putBoolean(k, v) { this.map[k] = v; }
                            putDouble(k, v) { this.map[k] = v; }
                            putInteger(k, v) { this.map[k] = v; }
                            putString(k, v) { this.map[k] = v; }
                            putEnumerated(k, t, v) { this.map[k] = { t, v }; }
                            putUnitDouble(k, u, v) { this.map[k] = { u, v }; }
                            putObject(k, t, v) { this.map[k] = { t, v: v.map }; }
                            putList(k, v) { this.map[k] = v.items; }
                            putReference(k, v) { this.map[k] = v.ops; }
                        };
                        const makeLayer = (name, txt, font) => ({
                            name,
                            kind: 'TEXT',
                            bounds: [{value: 50}, {value: 50}, {value: 350}, {value: 200}],
                            textItem: { contents: txt, font },
                            translate() {},
                            rotate() {},
                        });
                        const layersByName = {
                            'TEXT 001 - b_plain': makeLayer('TEXT 001 - b_plain', 'เปรี้ยง!!', 'THSarabunNew-Bold'),
                            'TEXT 002 - b_shake': makeLayer('TEXT 002 - b_shake', 'กี๊ดดด!!', 'THSarabunNew-Bold'),
                        };
                        const doc = {
                            resolution: 300,
                            activeLayer: null,
                            layerSets: {
                                getByName: () => ({
                                    artLayers: { getByName: (nm) => layersByName[nm] }
                                })
                            },
                            saveToOE() {},
                        };
                        globalThis.executeAction = (id, desc) => {
                            const activeName = doc.activeLayer ? doc.activeLayer.name : '';
                            actions.push({ id, layer: activeName, desc: desc ? desc.map : null });
                            if (id === 'S:newPlacedLayer' && doc.activeLayer) {
                                doc.activeLayer = { name: doc.activeLayer.name, kind: 'SMARTOBJECT' };
                            }
                        };
                        globalThis.app = {
                            activeDocument: doc,
                            echoToOE: (s) => echoes.push(String(s)),
                        };
                        eval(code);
                        return { actions, echoes };
                    }""",
                    pass2_script,
                )
            finally:
                browser.close()

        rep_line = next(e[7:] for e in res['echoes'] if e.startswith('REPORT:'))
        rep = json.loads(rep_line)
        self.assertTrue(rep['ok'], rep.get('error'))
        self.assertEqual(len(rep['text_layers']), 2)
        self.assertEqual(rep['text_layers'][0]['font_size'], 500)
        self.assertAlmostEqual(rep['text_layers'][0]['font_size_pt'], 500 * 72.0 / 300.0, delta=0.01)
        self.assertFalse(rep['text_layers'][0]['smart_object'])
        self.assertIsNone(rep['text_layers'][0]['motion_blur'])

        self.assertEqual(rep['text_layers'][1]['font_size'], 300)
        self.assertTrue(rep['text_layers'][1]['smart_object'])
        self.assertEqual(rep['text_layers'][1]['motion_blur']['angle'], 45)
        self.assertEqual(rep['text_layers'][1]['motion_blur']['distance'], 38)

        # Verify exact Action Manager sequence:
        # Plain layer gets ONLY Lefx (no newPlacedLayer, no MtnB)
        plain_acts = [a for a in res['actions'] if a['layer'] == 'TEXT 001 - b_plain']
        self.assertEqual([a['id'] for a in plain_acts], ['S:setd'])
        # Motion Blur layer gets: 1) Lefx (Stroke), 2) newPlacedLayer (Smart Object), 3) MtnB (Angle=45, Dstn=38 #Pxl)
        shake_acts = [a for a in res['actions'] if a['layer'] == 'TEXT 002 - b_shake']
        self.assertEqual([a['id'] for a in shake_acts], ['S:setd', 'S:newPlacedLayer', 'S:MtnB'])
        self.assertEqual(shake_acts[2]['desc']['S:Angl'], 45)
        self.assertEqual(shake_acts[2]['desc']['S:Dstn'], {'u': 'S:#Pxl', 'v': 38})

    def test_studio_e2e_motion_blur_60fps_size_unlock_resize_library_and_responsive(self):
        import uvicorn
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            with patch.object(studio, 'ROOT', tdir / 'studio_root'), patch.object(
                studio, 'STYLE_LIBRARY_PATH', tdir / 'style_library.json'
            ):
                im = Image.new('RGB', (900, 1100), (255, 255, 255))
                img_path = tdir / 'sfx_page.png'
                im.save(img_path)

                b1 = Bubble(box=[150, 120, 750, 320], text='SFX1', translation='เปรี้ยง!! กี๊ดดด', score=0.99)
                b2 = Bubble(box=[150, 480, 750, 680], text='SFX2', translation='สั่นสะเทือน', score=0.99)
                for b in (b1, b2):
                    b.text_layer = layout_text(im, b)
                    b.text_layer['font_size'] = 48
                    b.text_layer['color'] = [220, 20, 20]
                    b.text_layer['editor_box'] = [float(v) for v in b.box]
                    b.text_layer['box'] = [float(v) for v in b.box]
                key = 'mb_sz_e2e'
                studio.save(key, 'MB Size E2E', [Page(str(img_path), [b1, b2], processed=True)], {})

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
                page_errors = []
                try:
                    with sync_playwright() as p:
                        browser = p.chromium.launch(headless=True)
                        ctx = browser.new_context(viewport={'width': 1366, 'height': 768})
                        tab = ctx.new_page()
                        tab.on('console', lambda m: console_errors.append(m.text) if m.type == 'error' else None)
                        tab.on('pageerror', lambda e: page_errors.append(str(e)))
                        tab.goto(f'http://127.0.0.1:{port}/', wait_until='domcontentloaded')
                        tab.evaluate(f"() => project({key!r}, 'MB Size E2E')")
                        tab.wait_for_function(
                            "() => !!page() && document.getElementById('art')?.complete && document.getElementById('art')?.naturalWidth === 900",
                            timeout=15000,
                        )
                        tab.evaluate("""() => {
                            view = 'thai';
                            move = true;
                            zoom = 0.7;
                            selectBubble(page().bubbles[0].id, false);
                            draw();
                            bars();
                        }""")
                        tab.wait_for_timeout(120)

                        # ----------------------------------------------------------
                        # 1) Motion Blur compact 1-row + Floating Modal UI, 60fps drag perf, no full draw(), visual direction
                        # ----------------------------------------------------------
                        # Verify Motion Blur is collapsed to a single compact row in #inspector (no inline sliders!)
                        insp_mb = tab.evaluate("""() => {
                            const insp = document.getElementById('inspector');
                            const row = insp.querySelector('.fx-mb-row');
                            const btn = document.getElementById('openMotionBlurBtn');
                            return {
                                hasRow: !!row,
                                hasBtn: !!btn,
                                rowHeight: row ? row.getBoundingClientRect().height : 0,
                                inlineSliders: insp.querySelectorAll('#mbAngle, #mbDistance').length,
                                modalHidden: !document.getElementById('motionBlurModal').classList.contains('visible'),
                            };
                        }""")
                        self.assertTrue(insp_mb['hasRow'])
                        self.assertTrue(insp_mb['hasBtn'])
                        self.assertLessEqual(insp_mb['rowHeight'], 44, f'Motion Blur row not compact: {insp_mb}')
                        self.assertEqual(insp_mb['inlineSliders'], 0, 'Angle/Distance sliders must live inside Modal, not #inspector')
                        self.assertTrue(insp_mb['modalHidden'])

                        # Click Motion Blur row -> opens floating #motionBlurModal
                        tab.locator('#openMotionBlurBtn').click()
                        tab.locator('#motionBlurModal.visible').wait_for(state='visible', timeout=5000)
                        self.assertEqual(tab.locator('#inspMotionBlurMeta').text_content(), '0° · 16px')

                        # Measure 60fps while dragging Angle & Distance sliders inside Modal and verify draw() is NOT called
                        perf = tab.evaluate("""async () => {
                            const origDraw = window.draw;
                            let drawCalls = 0;
                            window.draw = function(...a) { drawCalls++; return origDraw.apply(this, a); };
                            const angEl = document.getElementById('mbAngle');
                            const dstEl = document.getElementById('mbDistance');
                            const frames = [];
                            let last = performance.now();
                            angEl.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true}));
                            for (let i = 0; i < 24; i++) {
                                angEl.value = String(-90 + Math.round(i * (180 / 23)));
                                angEl.dispatchEvent(new Event('input', {bubbles: true}));
                                dstEl.value = String(10 + i * 3);
                                dstEl.dispatchEvent(new Event('input', {bubbles: true}));
                                await new Promise(r => requestAnimationFrame(r));
                                const now = performance.now();
                                frames.push(now - last);
                                last = now;
                            }
                            angEl.value = '45';
                            angEl.dispatchEvent(new Event('input', {bubbles: true}));
                            dstEl.value = '40';
                            dstEl.dispatchEvent(new Event('input', {bubbles: true}));
                            document.getElementById('mbOk').click();
                            window.draw = origDraw;
                            const avg = frames.reduce((a, b) => a + b, 0) / Math.max(1, frames.length);
                            const mbFilter = document.querySelector('#strokeSvgDefs filter[id^="mb_"]');
                            const fill = document.querySelector('.bubble.selected .txt-fill');
                            return {
                                drawCalls,
                                avgFrameMs: avg,
                                hasSvgFilter: !!mbFilter,
                                feOffsets: mbFilter ? mbFilter.querySelectorAll('feOffset').length : 0,
                                fillFilter: fill ? fill.style.filter : '',
                                dataMb: fill ? fill.dataset.motionBlur : '',
                                modalClosed: !document.getElementById('motionBlurModal').classList.contains('visible'),
                            };
                        }""")
                        self.assertEqual(perf['drawCalls'], 0, 'Motion Blur drag must not trigger full-page draw()')
                        self.assertLess(perf['avgFrameMs'], 16.6 + 8.0, f"avgFrameMs too high: {perf['avgFrameMs']:.2f}ms")
                        self.assertTrue(perf['hasSvgFilter'])
                        self.assertGreaterEqual(perf['feOffsets'], 8)
                        self.assertIn('#mb_', perf['fillFilter'])
                        self.assertEqual(perf['dataMb'], '45:40')
                        self.assertTrue(perf['modalClosed'])

                        # Also verify Cancel restores previous values without persisting changes
                        tab.locator('#openMotionBlurBtn').click()
                        tab.locator('#motionBlurModal.visible').wait_for(state='visible', timeout=5000)
                        tab.evaluate("""() => {
                            const angEl = document.getElementById('mbAngle');
                            angEl.value = '-60';
                            angEl.dispatchEvent(new Event('input', {bubbles: true}));
                        }""")
                        self.assertEqual(tab.locator('#inspMotionBlurMeta').text_content(), '-60° · 40px')
                        tab.locator('#mbCancel').click()
                        tab.wait_for_timeout(80)
                        self.assertEqual(tab.locator('#inspMotionBlurMeta').text_content(), '45° · 40px')

                        # Wait for debounced flush & verify SQLite persistence
                        tab.wait_for_timeout(350)
                        loaded_p, _ = studio.load(key)
                        self.assertEqual(loaded_p[0].bubbles[0].text_layer['motion_blur'], {'enabled': True, 'angle': 45, 'distance': 40})

                        # Visual check in Chromium: capture bubble at 0°, 90°, +45°, -45° and verify directional smear pixels!
                        tab.evaluate("""async () => {
                            await flush();
                            zoom = 1;
                            const b = page().bubbles[0];
                            b.text_layer.font_size = 44;
                            b.text_layer.text = 'ก';
                            b.translation = 'ก';
                            b.text_layer.motion_blur = {enabled: true, angle: 0, distance: 60};
                            draw();
                            document.querySelector('.bubble.selected')?.classList.remove('selected');
                            document.getElementById('textBar').style.visibility = 'hidden';
                        }""")
                        tab.wait_for_timeout(120)
                        shot_0 = Image.open(io.BytesIO(tab.locator('#stage').screenshot())).convert('RGB')
                        arr_0 = np.asarray(shot_0)[80:360, 100:800]
                        mask_0 = ((arr_0[:, :, 0].astype(np.int16) - arr_0[:, :, 2].astype(np.int16)) > 10).astype(np.uint8) * 255
                        sp_0 = _measure_directional_spread(mask_0)

                        tab.evaluate("""() => {
                            const b = page().bubbles[0];
                            b.text_layer.motion_blur = {enabled: true, angle: 90, distance: 60};
                            applyLiveMotionBlurOnly(b.text_layer.motion_blur, [b]);
                        }""")
                        tab.wait_for_timeout(120)
                        shot_90 = Image.open(io.BytesIO(tab.locator('#stage').screenshot())).convert('RGB')
                        arr_90 = np.asarray(shot_90)[80:360, 100:800]
                        mask_90 = ((arr_90[:, :, 0].astype(np.int16) - arr_90[:, :, 2].astype(np.int16)) > 10).astype(np.uint8) * 255
                        sp_90 = _measure_directional_spread(mask_90)

                        self.assertIsNotNone(sp_0)
                        self.assertIsNotNone(sp_90)
                        self.assertGreater(sp_0['sx'], sp_90['sx'] * 2.0, 'Angle=0° must smear horizontally wider than 90°')
                        self.assertGreater(sp_90['sy'], sp_0['sy'] * 2.0, 'Angle=90° must smear vertically taller than 0°')

                        # Also verify +45° (/) vs -45° (\) diagonal directional parity in Chromium live preview!
                        tab.evaluate("""() => {
                            const b = page().bubbles[0];
                            b.text_layer.motion_blur = {enabled: true, angle: 45, distance: 60};
                            applyLiveMotionBlurOnly(b.text_layer.motion_blur, [b]);
                        }""")
                        tab.wait_for_timeout(120)
                        shot_p45 = Image.open(io.BytesIO(tab.locator('#stage').screenshot())).convert('RGB')
                        arr_p45 = np.asarray(shot_p45)[80:360, 100:800]
                        mask_p45 = ((arr_p45[:, :, 0].astype(np.int16) - arr_p45[:, :, 2].astype(np.int16)) > 10).astype(np.uint8) * 255
                        sp_p45 = _measure_directional_spread(mask_p45)

                        tab.evaluate("""() => {
                            const b = page().bubbles[0];
                            b.text_layer.motion_blur = {enabled: true, angle: -45, distance: 60};
                            applyLiveMotionBlurOnly(b.text_layer.motion_blur, [b]);
                        }""")
                        tab.wait_for_timeout(120)
                        shot_n45 = Image.open(io.BytesIO(tab.locator('#stage').screenshot())).convert('RGB')
                        arr_n45 = np.asarray(shot_n45)[80:360, 100:800]
                        mask_n45 = ((arr_n45[:, :, 0].astype(np.int16) - arr_n45[:, :, 2].astype(np.int16)) > 10).astype(np.uint8) * 255
                        sp_n45 = _measure_directional_spread(mask_n45)

                        self.assertIsNotNone(sp_p45)
                        self.assertIsNotNone(sp_n45)
                        self.assertGreater(sp_p45['s_pos45'], sp_p45['s_neg45'] * 2.0, 'Angle=+45° must smear along `/` axis')
                        self.assertGreater(sp_n45['s_neg45'], sp_n45['s_pos45'] * 2.0, 'Angle=-45° must smear along `\\` axis')

                        # Restore bubble 0 selection + test Undo/Redo & manhwa_last_fx_motion_blur memory
                        tab.evaluate("""() => {
                            document.getElementById('textBar').style.visibility = '';
                            const b = page().bubbles[0];
                            b.text_layer.text = 'เปรี้ยง!! กี๊ดดด';
                            b.translation = 'เปรี้ยง!! กี๊ดดด';
                            b.text_layer.motion_blur = {enabled: true, angle: 45, distance: 40};
                            selectBubble(b.id, false);
                            draw();
                        }""")
                        tab.wait_for_timeout(80)

                        # Select bubble 2 and enable Motion Blur -> must recall last_fx (45°, 40px)
                        tab.evaluate("() => selectBubble(page().bubbles[1].id, false)")
                        tab.wait_for_timeout(60)
                        tab.locator('#motionBlur').check()
                        tab.wait_for_timeout(120)
                        self.assertEqual(tab.locator('#inspMotionBlurMeta').text_content(), '45° · 40px')
                        # Undo should turn off Motion Blur on bubble 2, Redo turns it back on
                        tab.evaluate("() => performUndo()")
                        tab.wait_for_timeout(200)
                        self.assertFalse(tab.locator('#motionBlur').is_checked())
                        tab.evaluate("() => performRedo()")
                        tab.wait_for_timeout(200)
                        self.assertTrue(tab.locator('#motionBlur').is_checked())
                        self.assertEqual(tab.locator('#inspMotionBlurMeta').text_content(), '45° · 40px')

                        # Save style to Library (★ คลังสไตล์) and verify motion_blur persists in style_library.json
                        tab.locator('#leftTabLibrary').click()
                        tab.locator('#libSaveStyleBtn').click()
                        tab.locator('#libSaveName').fill('MotionShake45')
                        tab.locator('#libSaveConfirm').click()
                        tab.wait_for_timeout(250)
                        lib_data = json.loads((tdir / 'style_library.json').read_text(encoding='utf-8'))
                        self.assertEqual(lib_data['styles'][0]['motion_blur'], {'enabled': True, 'angle': 45, 'distance': 40})

                        # ----------------------------------------------------------
                        # 2) Unlocked Text Size: type 250 / 500 + resize corner > 220px
                        # ----------------------------------------------------------
                        tab.evaluate("() => { selectBubble(page().bubbles[0].id, false); zoom = 0.5; draw(); }")
                        tab.wait_for_timeout(80)
                        # Type 250 directly into #sizeValue
                        tab.locator('#sizeValue').focus()
                        tab.locator('#sizeValue').fill('250')
                        tab.locator('#sizeValue').dispatch_event('change')
                        tab.wait_for_timeout(200)
                        self.assertEqual(int(tab.locator('#sizeValue').input_value()), 250)
                        self.assertEqual(int(tab.locator('#size').input_value()), 250)

                        # Type 500 directly into #sizeValue -> slider max must auto-expand >= 500!
                        tab.locator('#sizeValue').focus()
                        tab.locator('#sizeValue').fill('500')
                        tab.locator('#sizeValue').dispatch_event('change')
                        tab.wait_for_timeout(250)
                        self.assertEqual(int(tab.locator('#sizeValue').input_value()), 500)
                        self.assertGreaterEqual(int(tab.locator('#size').get_attribute('max')), 500)
                        self.assertEqual(int(tab.locator('#size').input_value()), 500)
                        loaded_big, _ = studio.load(key)
                        self.assertEqual(float(loaded_big[0].bubbles[0].text_layer['font_size']), 500.0)

                        # Select bubble 2 at 160px and drag SE corner handle outward to exceed 220px!
                        tab.evaluate("() => { selectBubble(page().bubbles[1].id, false); zoom = 0.45; draw(); }")
                        tab.wait_for_timeout(80)
                        tab.locator('#sizeValue').focus()
                        tab.locator('#sizeValue').fill('160')
                        tab.locator('#sizeValue').dispatch_event('change')
                        tab.wait_for_timeout(200)
                        se_box = tab.locator('.bubble.selected .handle[data-handle="se"]').bounding_box()
                        self.assertIsNotNone(se_box)
                        sx0 = se_box['x'] + se_box['width'] / 2
                        sy0 = se_box['y'] + se_box['height'] / 2
                        tab.mouse.move(sx0, sy0)
                        tab.mouse.down()
                        tab.mouse.move(sx0 + 280, sy0 + 220, steps=10)
                        tab.mouse.up()
                        tab.wait_for_timeout(250)
                        resized_sz = int(tab.locator('#sizeValue').input_value())
                        self.assertGreater(resized_sz, 220, f'Corner resize must exceed 220px, got {resized_sz}')

                        # ----------------------------------------------------------
                        # 3) Responsive check across 1280x720, 1366x768, 1920x1080 (including Motion Blur Modal)
                        # ----------------------------------------------------------
                        tab.locator('#openMotionBlurBtn').click()
                        tab.locator('#motionBlurModal.visible').wait_for(state='visible', timeout=5000)
                        for vw, vh in ((1280, 720), (1366, 768), (1920, 1080)):
                            tab.set_viewport_size({'width': vw, 'height': vh})
                            tab.wait_for_timeout(100)
                            geom = tab.evaluate("""() => {
                                const right = document.getElementById('right');
                                const mb = document.querySelector('.fx-mb-row');
                                const mbModal = document.getElementById('motionBlurModal').getBoundingClientRect();
                                const sz = document.getElementById('sizeValue');
                                return {
                                    overflowX: right.scrollWidth > right.clientWidth + 2,
                                    mbVisible: !!mb && mb.getBoundingClientRect().width > 120 && mb.getBoundingClientRect().height <= 44,
                                    modalInBounds: mbModal.left >= 0 && mbModal.top >= 0 && mbModal.right <= window.innerWidth + 1 && mbModal.bottom <= window.innerHeight + 1,
                                    szVisible: !!sz && sz.getBoundingClientRect().width >= 36,
                                };
                            }""")
                            self.assertFalse(geom['overflowX'], f'Inspector horizontal overflow at {vw}x{vh}')
                            self.assertTrue(geom['mbVisible'], f'Motion Blur compact row missing at {vw}x{vh}')
                            self.assertTrue(geom['modalInBounds'], f'Motion Blur modal clipped out of viewport at {vw}x{vh}')
                            self.assertTrue(geom['szVisible'], f'Inline size input missing at {vw}x{vh}')
                        tab.locator('#mbClose').click()

                        browser.close()
                finally:
                    server.should_exit = True
                    th.join(timeout=5)

                self.assertEqual(console_errors, [], f'Console errors: {console_errors}')
                self.assertEqual(page_errors, [], f'Page errors: {page_errors}')


@unittest.skipUnless(
    os.getenv('TEST_PHOTOPEA_LIVE') == '1' and os.getenv('TEST_STUDIO_BROWSER') == '1',
    'requires live Photopea and Chromium',
)
class MotionBlurAndLargeFontPhotopeaLiveTests(unittest.TestCase):
    def test_photopea_live_smart_object_mtnb_and_large_font_parity(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            bg = Image.new('RGB', (900, 700), (255, 255, 255))
            img_p = tdir / 'pp_mb.png'
            bg.save(img_p)
            src_300 = _make_dpi_source_psd(tdir / 'src_300.psd', bg, 300)

            b_big = Bubble(box=[40, 40, 860, 340], text='BIG', translation='เปรี้ยง!!', score=0.99, font_choice=FONT_NAME, custom_size=260)
            l_big = layout_text(bg, b_big, 'เปรี้ยง!!', font_choice=FONT_NAME, custom_size=260)
            l_big['font_size'] = 260
            l_big['custom_size'] = 260
            l_big['manual_size'] = True
            l_big['color'] = [0, 0, 0]
            l_big['editor_box'] = [40.0, 40.0, 860.0, 340.0]
            l_big['box'] = [40.0, 40.0, 860.0, 340.0]
            l_big['motion_blur'] = {'enabled': False, 'angle': 0, 'distance': 16}
            b_big.text_layer = l_big

            b_mb = Bubble(box=[120, 380, 780, 620], text='SHAKE', translation='กี๊ดดด!!', score=0.99, font_choice=FONT_NAME, custom_size=72)
            l_mb = layout_text(bg, b_mb, 'กี๊ดดด!!', font_choice=FONT_NAME, custom_size=72)
            l_mb['font_size'] = 72
            l_mb['custom_size'] = 72
            l_mb['manual_size'] = True
            l_mb['color'] = [220, 20, 20]
            l_mb['editor_box'] = [120.0, 380.0, 780.0, 620.0]
            l_mb['box'] = [120.0, 380.0, 780.0, 620.0]
            l_mb['stroke'] = {'enabled': True, 'color': [255, 255, 255], 'size': 4, 'position': 'outside', 'opacity': 100, 'blend_mode': 'Normal'}
            l_mb['motion_blur'] = {'enabled': True, 'angle': 45, 'distance': 32}
            l_mb['manual_effects'] = True
            b_mb.text_layer = l_mb

            pg_obj = Page(
                path=str(img_p),
                bubbles=[b_big, b_mb],
                processed=True,
                source_psd_path=str(src_300),
                inpaint_layer_name='inpaint',
            )
            out_psd = tdir / 'out_mb_300dpi.psd'
            rep = ppa.export_psd_photopea(bg, pg_obj, out_psd)
            self.assertEqual(int(round(rep['resolution'])), 300)

            psd = PSDImage.open(str(out_psd))
            by_name = {lyr.name: lyr for lyr in psd.descendants() if not lyr.is_group()}
            big_lyr = next(v for k, v in by_name.items() if 'TEXT 001' in k)
            mb_lyr = next(v for k, v in by_name.items() if 'TEXT 002' in k)

            # Layer 1 (no motion blur) stays a normal editable Type Layer at exact 260px
            self.assertEqual(big_lyr.kind, 'type')
            reimported = psd_import._extract_type_layers(psd)
            self.assertTrue(reimported)
            self.assertAlmostEqual(float(reimported[0].text_layer['font_size']), 260.0, delta=1.5)

            # Layer 2 (with motion blur) is converted to Smart Object with MtnB Smart Filter
            self.assertEqual(mb_lyr.kind, 'smartobject')
            raw_bytes = out_psd.read_bytes()
            self.assertIn(b'MtnB', raw_bytes, 'Exported PSD must contain MtnB Motion Blur Smart Filter descriptor')

            # Visual parity: rendered PSD composite must match Python JPG/PNG directional blur spread 1:1
            comp = psd.topil().convert('RGB')
            crop_psd = np.asarray(comp)[340:660, 80:820]
            psd_mask = ((crop_psd[:, :, 0].astype(np.int16) - crop_psd[:, :, 2].astype(np.int16)) > 15).astype(np.uint8) * 255
            sp_psd = _measure_directional_spread(psd_mask)
            self.assertIsNotNone(sp_psd)
            self.assertGreater(int((psd_mask > 0).sum()), 300)

            py_canvas = bg.convert('RGBA')
            self.assertTrue(composite_rich_text_on_canvas(py_canvas, l_mb))
            crop_py = np.asarray(py_canvas.convert('RGB'))[340:660, 80:820]
            py_mask = ((crop_py[:, :, 0].astype(np.int16) - crop_py[:, :, 2].astype(np.int16)) > 15).astype(np.uint8) * 255
            sp_py = _measure_directional_spread(py_mask)
            self.assertIsNotNone(sp_py)
            self.assertAlmostEqual(sp_psd['cx'], sp_py['cx'], delta=8.0)
            self.assertAlmostEqual(sp_psd['cy'], sp_py['cy'], delta=8.0)
            self.assertAlmostEqual(sp_psd['s_pos45'], sp_py['s_pos45'], delta=max(4.0, sp_py['s_pos45'] * 0.20))
            self.assertAlmostEqual(sp_psd['s_neg45'], sp_py['s_neg45'], delta=max(4.0, sp_py['s_neg45'] * 0.20))


if __name__ == '__main__':
    unittest.main()
