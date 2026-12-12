"""Unit & Chromium E2E tests for:
(1) Consolidating `inpaint` + `Inpainted` into a single `inpaint` layer with strict bottom-to-top PSD Z-order.
(2) Eraser tool (Shortcut E / Thai 'ำ') restoring Original Image pixels at 60fps without cluttering the bottom bar.
"""
import copy
import hashlib
import io
import json
import os
import re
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
from psd_tools.api.layers import PixelLayer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import manhwa_ocr as core
import photopea_export as ppa
import photoshop_export as pe
import psd_import
import text_layout as tl
import web_api as studio
from test_psd_roundtrip import TEMPLATE_PSD, _make_type_layer


def _make_dual_inpaint_psd(
    dest: Path,
    *,
    include_inpainted: bool = True,
    include_inpaint: bool = True,
    put_inpaint_on_top: bool = False,
    original_name: str = 'Original Image',
) -> dict:
    """Build a real binary PSD containing hidden Original Image, Inpainted, inpaint, and visible Thai TypeLayer."""
    ex = PSDImage.open(str(TEMPLATE_PSD))
    template_tl = next(l for l in ex.descendants() if l.kind == 'type')

    w, h = 640, 480
    # Original Image (hidden): vivid red background (220, 40, 40) + dark Korean glyph marks
    orig = Image.new('RGB', (w, h), (220, 40, 40))
    do = ImageDraw.Draw(orig)
    do.rectangle((60, 60, 260, 200), fill=(255, 255, 255), outline=(10, 10, 10), width=3)
    do.rectangle((110, 105, 210, 155), fill=(15, 15, 15))
    do.rectangle((340, 60, 560, 220), fill=(40, 180, 90))  # green patch in Original

    # `Inpainted` layer (RGBA): cleans the left bubble -> blue-tinted clean fill (80, 140, 220) on left half, transparent on right
    inpainted_rgba = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    di = ImageDraw.Draw(inpainted_rgba)
    di.rectangle((0, 0, 320, h), fill=(80, 140, 220, 255))
    di.rectangle((60, 60, 260, 200), fill=(245, 248, 255, 255), outline=(10, 10, 10), width=3)

    # `inpaint` layer (RGBA): cleans the right half -> warm cream (242, 236, 218), transparent on left
    inpaint_rgba = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    dn = ImageDraw.Draw(inpaint_rgba)
    dn.rectangle((320, 0, w, h), fill=(242, 236, 218, 255))
    # Also draw a small brush dot at (150, 300) overlapping `Inpainted`
    dn.ellipse((130, 280, 170, 320), fill=(250, 210, 40, 255))

    psd = PSDImage.new('RGBA', (w, h), color=(255, 255, 255, 255))
    orig_lyr = PixelLayer.frompil(orig.convert('RGBA'), psd, name=original_name)
    orig_lyr.visible = False
    psd.append(orig_lyr)

    if include_inpainted:
        l_inpainted = PixelLayer.frompil(inpainted_rgba, psd, name='Inpainted')
        l_inpainted.visible = True
        psd.append(l_inpainted)

    if include_inpaint and not put_inpaint_on_top:
        l_inpaint = PixelLayer.frompil(inpaint_rgba, psd, name='inpaint')
        l_inpaint.visible = True
        psd.append(l_inpaint)

    tl1 = _make_type_layer(
        psd,
        template_tl,
        name='Thai Text 1',
        text='สวัสดีครับ',
        bbox=(80, 90, 240, 165),
        font_ps='THSarabunNew-Bold',
        font_size=28.0,
        scale=1.0,
        rotation_deg=0.0,
        color=(20, 20, 20),
        justification=2,
        visible=True,
    )
    psd.append(tl1)

    if include_inpaint and put_inpaint_on_top:
        # Reproduce the bug where `inpaint` sat on TOP of text layers in the source PSD
        l_inpaint = PixelLayer.frompil(inpaint_rgba, psd, name='inpaint')
        l_inpaint.visible = True
        psd.append(l_inpaint)

    psd.save(str(dest))
    return {'orig': orig, 'size': (w, h)}


def _simulate_consolidated_psd_writer(job: dict) -> dict:
    """Faithful psd-tools writer mirroring the consolidated inpaint + strict Z-order export."""
    ex = PSDImage.open(str(TEMPLATE_PSD))
    template_tl = next(l for l in ex.descendants() if l.kind == 'type')

    psd = PSDImage.open(job['source_psd'])
    # Remove visible type layers
    for idx in range(len(psd) - 1, -1, -1):
        if psd[idx].kind == 'type' and psd[idx].visible:
            psd.pop(idx)

    # Remove ALL existing inpaint / Inpainted layers
    for idx in range(len(psd) - 1, -1, -1):
        lyr = psd[idx]
        if lyr.kind != 'type' and (lyr.name or '').strip().casefold() in ('inpaint', 'inpainted'):
            psd.pop(idx)

    # Find original base layer (stays at bottom, visibility preserved)
    orig_idx = 0
    for idx, lyr in enumerate(psd):
        if lyr.kind != 'type' and (lyr.name or '').strip().casefold() in (
            'original image', 'background', 'original', 'ต้นฉบับ'
        ):
            orig_idx = idx
            break
    orig_lyr = psd.pop(orig_idx)
    psd.insert(0, orig_lyr)

    insert_pos = 1
    clean_count = 0
    if job.get('inpaint_replace_path'):
        with Image.open(job['inpaint_replace_path']) as upd:
            upd_rgb = upd.convert('RGB')
        inp_lyr = PixelLayer.frompil(upd_rgb, psd, name='inpaint')
        inp_lyr.visible = True
        if inp_lyr in psd:
            psd.remove(inp_lyr)
        psd.insert(insert_pos, inp_lyr)
        insert_pos += 1
        clean_count = 1

    # Add overlays strictly above `inpaint`
    for ov in job.get('overlays', []):
        with Image.open(ov['path']) as oim:
            o_rgba = oim.convert('RGBA')
        ov_lyr = PixelLayer.frompil(o_rgba, psd, name=ov['name'], top=int(ov['top']), left=int(ov['left']))
        ov_lyr.visible = True
        if ov_lyr in psd:
            psd.remove(ov_lyr)
        psd.insert(insert_pos, ov_lyr)
        insert_pos += 1

    # Add text layers strictly on TOP
    text_reports = []
    for item in job.get('texts', []):
        if not str(item.get('text') or '').strip():
            continue
        box = item['box']
        t_lyr = _make_type_layer(
            psd,
            template_tl,
            name=item['name'],
            text=item['text'],
            bbox=(int(round(box[0])), int(round(box[1])), int(round(box[2])), int(round(box[3]))),
            font_ps=item.get('font') or 'THSarabunNew-Bold',
            font_size=float(item.get('font_size', 24.0)),
            scale=1.0,
            rotation_deg=float(item.get('rotation', 0.0) or 0.0),
            color=tuple(item.get('color', [0, 0, 0])),
            justification=2,
            visible=True,
        )
        psd.append(t_lyr)
        text_reports.append({'id': item['id'], 'name': item['name'], 'text': item['text']})

    psd.save(job['output'])
    return {'ok': True, 'backend': 'photopea', 'clean_layers': clean_count, 'text_layers': text_reports}


class InpaintMergeAndEraserUnitTests(unittest.TestCase):
    def test_psd_import_merges_inpaint_and_inpainted_and_prepare_job_consolidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Case A: Both `Inpainted` and `inpaint` exist
            dual_psd = root / 'dual_clean.psd'
            _make_dual_inpaint_psd(dual_psd, include_inpainted=True, include_inpaint=True)
            before_sha = hashlib.sha256(dual_psd.read_bytes()).hexdigest()

            page = psd_import.import_psd_file(dual_psd, root / 'ext_dual')
            self.assertEqual(hashlib.sha256(dual_psd.read_bytes()).hexdigest(), before_sha)
            self.assertEqual(page.inpaint_layer_name, 'inpaint')

            orig_im = Image.open(page.path).convert('RGB')
            clean_im = Image.open(page.clean_path).convert('RGB')
            # Original Image preserved from hidden bottom layer
            self.assertEqual(orig_im.getpixel((10, 10)), (220, 40, 40))
            self.assertEqual(orig_im.getpixel((450, 120)), (40, 180, 90))
            # Clean image merges BOTH Inpainted (left) + inpaint (right & overlapping dot at 150,300)
            self.assertEqual(clean_im.getpixel((20, 20)), (80, 140, 220))       # from `Inpainted`
            self.assertEqual(clean_im.getpixel((450, 120)), (242, 236, 218))   # from `inpaint`
            self.assertEqual(clean_im.getpixel((150, 300)), (250, 210, 40))    # `inpaint` composited above `Inpainted`

            # Even without new clean edits, prepare_job MUST consolidate dual layers into `inpaint_replace_path`
            job_dir = root / 'job_dual'
            job = pe.prepare_job(job_dir, orig_im, page, include_text=True)
            self.assertEqual(job['inpaint_layer_name'], 'inpaint')
            self.assertTrue(Path(job['inpaint_replace_path']).is_file())
            self.assertEqual(job['patches'], [])
            merged_im = Image.open(job['inpaint_replace_path']).convert('RGB')
            self.assertEqual(merged_im.getpixel((20, 20)), (80, 140, 220))
            self.assertEqual(merged_im.getpixel((450, 120)), (242, 236, 218))
            self.assertEqual(merged_im.getpixel((150, 300)), (250, 210, 40))

            # Case B: Only `Inpainted` exists (no `inpaint` layer)
            only_inpainted_psd = root / 'only_inpainted.psd'
            _make_dual_inpaint_psd(only_inpainted_psd, include_inpainted=True, include_inpaint=False)
            page_b = psd_import.import_psd_file(only_inpainted_psd, root / 'ext_only_inp')
            self.assertEqual(page_b.inpaint_layer_name, 'inpaint')
            clean_b = Image.open(page_b.clean_path).convert('RGB')
            self.assertEqual(clean_b.getpixel((20, 20)), (80, 140, 220))
            self.assertEqual(clean_b.getpixel((450, 120)), (40, 180, 90))  # transparent part of Inpainted reveals Original
            job_b = pe.prepare_job(root / 'job_only', Image.open(page_b.path).convert('RGB'), page_b, include_text=True)
            self.assertEqual(job_b['inpaint_layer_name'], 'inpaint')
            self.assertTrue(Path(job_b['inpaint_replace_path']).is_file())

    def test_backend_eraser_restore_original_undo_redo_and_exports_jpg_png_psd(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'studio'):
            root = Path(tmp)
            # 1) Page with NO separate clean image -> polite no_original response, zero crash
            plain_path = root / 'plain.png'
            plain_im = Image.new('RGB', (400, 300), (100, 120, 140))
            plain_im.save(plain_path)
            p_plain = core.Page(str(plain_path), [])
            studio.save('plain_proj', 'plain.png', [p_plain], {})
            st_plain = studio.state('plain_proj')
            self.assertFalse(st_plain['pages'][0]['has_original_restore'])
            res_no_orig = studio.eraser_stroke_page('plain_proj', 0, {'points': [[100, 100], [150, 100]], 'size': 24})
            self.assertFalse(res_no_orig['applied'])
            self.assertTrue(res_no_orig['no_original'])
            self.assertTrue(res_no_orig['note'])

            # 2) PSD Round-Trip page with Original Image + Inpainted + inpaint + overlay
            src_psd = root / 'ep_dual.psd'
            _make_dual_inpaint_psd(src_psd, include_inpainted=True, include_inpaint=True, put_inpaint_on_top=True)
            open_res = studio.open_psd_project({'path': str(src_psd)})
            key = open_res['key']
            st = studio.state(key)
            self.assertTrue(st['pages'][0]['has_original_restore'])
            self.assertEqual(st['pages'][0]['inpaint_layer_name'], 'inpaint')

            # Before erase: right green area (450, 120) is covered by clean cream (242, 236, 218)
            pages0, _ = studio.load(key)
            self.assertEqual(studio._page_clean_image(pages0[0]).getpixel((450, 120)), (242, 236, 218))

            # Erase stroke across (420..480, 120) via /eraser-stroke -> restores Original Image green (40, 180, 90)
            er_res = studio.eraser_stroke_page(key, 0, {'points': [[420, 120], [480, 120]], 'size': 30})
            self.assertTrue(er_res['applied'])
            self.assertEqual(er_res['mode'], 'restore_original')
            patch_id_1 = er_res['patch_id']
            self.assertTrue(patch_id_1)

            pages1, _ = studio.load(key)
            clean1 = studio._page_clean_image(pages1[0])
            self.assertEqual(clean1.getpixel((450, 120)), (40, 180, 90))       # restored Original Image!
            self.assertEqual(clean1.getpixel((580, 400)), (242, 236, 218))    # untouched clean region!
            self.assertEqual(clean1.getpixel((20, 20)), (80, 140, 220))       # untouched Inpainted region!

            # Also verify /brush-stroke with mode='restore_original' works identically
            er_res2 = studio.brush_stroke_page(
                key, 0, {'points': [[20, 400], [60, 400]], 'size': 24, 'mode': 'restore_original'}
            )
            self.assertTrue(er_res2['applied'])
            patch_id_2 = er_res2['patch_id']
            pages2, _ = studio.load(key)
            self.assertEqual(studio._page_clean_image(pages2[0]).getpixel((40, 400)), (220, 40, 40))

            # Undo second stroke -> reverts (40, 400) back to Inpainted blue (80, 140, 220)
            u2 = studio.brush_undo_page(key, 0, {'patch_id': patch_id_2})
            self.assertTrue(u2['removed'])
            pages_u2, _ = studio.load(key)
            self.assertEqual(studio._page_clean_image(pages_u2[0]).getpixel((40, 400)), (80, 140, 220))
            # Redo second stroke -> restores Original red (220, 40, 40)
            r2 = studio.brush_redo_page(key, 0, {'patch_id': patch_id_2})
            self.assertTrue(r2['restored'])
            pages_r2, _ = studio.load(key)
            self.assertEqual(studio._page_clean_image(pages_r2[0]).getpixel((40, 400)), (220, 40, 40))

            # Add an image overlay so we verify PSD Z-order: Original Image < inpaint < Credit_Banner < TEXT
            ov_path = root / 'credit.png'
            Image.new('RGBA', (100, 40), (15, 25, 200, 255)).save(ov_path)
            pages_r2[0].image_overlays = [{
                'id': 'ov_1',
                'name': 'Credit_Banner',
                'image_path': str(ov_path),
                'x': 20.0,
                'y': 420.0,
                'width': 100.0,
                'height': 40.0,
                'rotation': 0.0,
                'opacity': 100,
                'visible': True,
            }]
            studio.save(key, 'ep_dual.psd', pages_r2, {})

            # Export JPG & PNG: erased areas must show restored Original pixels (opaque, no holes)
            jpg_rgb = studio.render_page_for_jpg(pages_r2[0], include_overlays=True)
            self.assertEqual(jpg_rgb.getpixel((450, 120)), (40, 180, 90))
            self.assertEqual(jpg_rgb.getpixel((40, 400)), (220, 40, 40))
            jpg_out = root / 'out.jpg'
            png_out = root / 'out.png'
            studio.save_export_jpg(jpg_rgb, jpg_out, quality=98)
            jpg_rgb.save(png_out, format='PNG')
            self.assertTrue(jpg_out.is_file() and png_out.is_file())
            png_loaded = Image.open(png_out).convert('RGB')
            self.assertEqual(png_loaded.getpixel((450, 120)), (40, 180, 90))
            self.assertEqual(png_loaded.getpixel((40, 400)), (220, 40, 40))

            # Export PSD (simulated writer) -> single `inpaint` layer with opaque restored Original pixels + strict Z-order
            psd_out = root / 'ep_dual_out.psd'
            with patch.object(pe.PhotopeaSession, 'start', return_value=None), \
                 patch.object(pe.PhotopeaSession, 'close', return_value=None), \
                 patch.object(pe.PhotopeaSession, 'export_job', new=lambda self_s, job, cancel=None: _simulate_consolidated_psd_writer(job)):
                pe.export_psd(studio._page_original_image(pages_r2[0]), pages_r2[0], psd_out, backend='photopea')

            out_psd = PSDImage.open(str(psd_out))
            names = [l.name for l in out_psd]
            inpaint_layers = [l for l in out_psd.descendants() if l.kind != 'type' and l.name.lower() in ('inpaint', 'inpainted')]
            self.assertEqual([l.name for l in inpaint_layers], ['inpaint'])
            idx_orig = names.index('Original Image')
            idx_inp = names.index('inpaint')
            idx_ov = names.index('Credit_Banner')
            idx_txt = next(i for i, l in enumerate(out_psd) if l.kind == 'type')
            self.assertLess(idx_orig, idx_inp)
            self.assertLess(idx_inp, idx_ov)
            self.assertLess(idx_ov, idx_txt)
            self.assertFalse(out_psd[idx_orig].visible)
            # Even with Original Image hidden, `inpaint` layer itself is opaque RGB with restored Original pixels!
            inp_rgba = out_psd[idx_inp].topil().convert('RGBA')
            self.assertEqual(inp_rgba.getpixel((450, 120)), (40, 180, 90, 255))
            self.assertEqual(inp_rgba.getpixel((40, 400)), (220, 40, 40, 255))

    def test_ui_contracts_no_bottom_bar_button_shortcuts_and_no_extra_will_change(self):
        root = Path(__file__).resolve().parents[1] / 'web'
        html = (root / 'index.html').read_text(encoding='utf-8')
        css = (root / 'studio.css').read_text(encoding='utf-8')
        js = (root / 'studio.js').read_text(encoding='utf-8')

        # 1. Bottom bar (.float.tools) MUST NOT contain an Eraser button
        tools_slice = html[html.index('class="float tools"'):html.index('</article>')]
        self.assertNotIn('eraserMode', tools_slice)
        self.assertNotIn('Eraser', tools_slice)
        self.assertNotIn('<kbd>E</kbd>', tools_slice)

        # 2. Compact floating status badge & dashed cursor exist, with ZERO `will-change` added
        self.assertIn('id="eraserBadge"', html)
        self.assertIn('id="eraserSize"', html)
        eraser_css = css[css.index('#eraserBadge{'):css.index('.thai-field-head{')]
        self.assertIn('#brushCursor.eraser-brush{border:1.5px dashed', eraser_css)
        self.assertNotIn('will-change', eraser_css)

        # 3. Shortcut KeyE + Thai 'ำ' fallback, zero collisions in SINGLE_KEY_COMMANDS
        sk_block = js[js.index('const SINGLE_KEY_COMMANDS={'):js.index('};', js.index('const SINGLE_KEY_COMMANDS={'))]
        keys = re.findall(r'([A-Za-z0-9_]+)\s*:', sk_block)
        self.assertEqual(len(keys), len(set(keys)), f'Duplicate SINGLE_KEY_COMMANDS keys: {keys}')
        self.assertIn("KeyE:'eraserMode'", sk_block)
        self.assertIn("e:'KeyE','ำ':'KeyE'", js)
        self.assertIn("eraserMode:['ยางลบคืนภาพต้นฉบับ Eraser", js)
        self.assertIn('function openShortcutsModal()', js)

        # 4. Both Photopea pass1 script and Photoshop export.jsx enforce inpaint merge & Z-order
        p1 = ppa._photopea_build_pass1_script({
            'font': 'THSarabunNew-Bold',
            'source_psd': True,
            'inpaint_layer_name': 'inpaint',
            'has_inpaint_replace': True,
            'patches': [],
            'overlays': [],
            'texts': [],
        })
        ps_jsx = (Path(__file__).resolve().parents[1] / 'photoshop_export.jsx').read_text(encoding='utf-8')
        for script_src in (p1, ps_jsx):
            self.assertIn('collectInpaintLayers', script_src)
            self.assertIn("lc === 'inpaint' || lc === 'inpainted'", script_src)
            self.assertIn('findOriginalBaseLayer', script_src)
            self.assertIn('moveLayerAbove', script_src)
            self.assertIn("repl.name = 'inpaint'", script_src)


@unittest.skipUnless(os.getenv('TEST_STUDIO_BROWSER') == '1', 'requires Chromium')
class InpaintMergeAndEraserBrowserTests(unittest.TestCase):
    def test_jsx_pass1_and_photoshop_jsx_enforce_single_inpaint_and_z_order_in_v8(self):
        """Execute BOTH generated Photopea Pass-1 JS and Photoshop export.jsx against a real Photoshop DOM mock in Chromium."""
        from playwright.sync_api import sync_playwright

        pass1_js = ppa._photopea_build_pass1_script({
            'font': 'THSarabunNew-Bold',
            'source_psd': True,
            'inpaint_layer_name': 'inpaint',
            'has_inpaint_replace': True,
            'inpaint_premerged_name': '',
            'patches': [],
            'overlays': [{'name': 'Credit_Banner', 'left': 10, 'top': 20, 'opacity': 80, 'premerged_name': ''}],
            'texts': [{
                'id': 'b1',
                'name': 'TEXT 001 - b1',
                'text': 'สวัสดี',
                'font': 'THSarabunNew-Bold',
                'font_size': 28,
                'box': [40, 40, 200, 120],
                'center': [120, 80],
                'color': [0, 0, 0],
                'alignment': 'center',
                'rotation': 0,
            }],
        })
        ps_jsx_body = (
            Path(__file__).resolve().parents[1].joinpath('text_layer_fx.jsx').read_text(encoding='utf-8')
            + '\n'
            + Path(__file__).resolve().parents[1].joinpath('photoshop_export.jsx').read_text(encoding='utf-8')
        )

        harness_js = r'''
        (args) => {
            function makeDomEnv(mode) {
                const ElementPlacement = { PLACEATBEGINNING: 1, PLACEATEND: 2, PLACEBEFORE: 3, PLACEAFTER: 4 };
                const LayerKind = { NORMAL: 1, TEXT: 2 };
                const BlendMode = { NORMAL: 1 };
                const SaveOptions = { DONOTSAVECHANGES: 2 };
                const DialogModes = { NO: 3 };
                const Units = { PIXELS: 1 };
                const TypeUnits = { POINTS: 1 };
                const TextType = { POINTTEXT: 1 };
                const Justification = { LEFT: 1, CENTER: 2, RIGHT: 3 };
                const AutoKernType = { METRICS: 1 };
                const AntiAlias = { SHARP: 1 };
                const Language = { ENGLISHUK: 1 };
                const AnchorPosition = { MIDDLECENTER: 1, TOPLEFT: 2, BOTTOMRIGHT: 3 };
                const Extension = { LOWERCASE: 1 };
                const ResampleMethod = { NONE: 1 };

                function UnitValue(v, u) { this.value = Number(v); this.unit = u || 'px'; }
                UnitValue.prototype.as = function() { return this.value; };
                function SolidColor() { this.rgb = { red: 0, green: 0, blue: 0, hexValue: '000000' }; }
                function PhotoshopSaveOptions() {}
                const writtenFiles = {};
                function File(p) { this.path = p; this.exists = false; }
                File.prototype.open = function() {};
                File.prototype.write = function(s) { writtenFiles[this.path] = s; };
                File.prototype.close = function() {};

                function makeLayer(name, kind, visible, doc, parentArr) {
                    let _baseline = new UnitValue(0, 'pt');
                    const lyr = {
                        name, kind, visible, opacity: 100, blendMode: BlendMode.NORMAL,
                        typename: 'ArtLayer', allLocked: false, pixelsLocked: false, positionLocked: false,
                        isBackgroundLayer: false,
                        bounds: [new UnitValue(0), new UnitValue(0), new UnitValue(640), new UnitValue(480)],
                        textItem: {
                            contents: '', font: 'THSarabunNew-Bold', size: new UnitValue(24, 'pt'),
                            color: new SolidColor(), useAutoLeading: true, autoLeadingAmount: 120,
                            justification: Justification.CENTER, position: [0, 0],
                            tracking: 0, autoKerning: AutoKernType.METRICS, antiAliasMethod: AntiAlias.SHARP,
                            horizontalScale: 100, verticalScale: 100,
                            get baselineShift() { return _baseline; },
                            set baselineShift(v) { _baseline = (v && typeof v.as === 'function') ? v : new UnitValue(Number(v || 0), 'pt'); },
                            language: Language.ENGLISHUK, fauxBold: false, fauxItalic: false, kind: TextType.POINTTEXT,
                        },
                        translate(dx, dy) {
                            const x = (dx && dx.value !== undefined) ? dx.value : Number(dx || 0);
                            const y = (dy && dy.value !== undefined) ? dy.value : Number(dy || 0);
                            this.bounds = [
                                new UnitValue(this.bounds[0].value + x),
                                new UnitValue(this.bounds[1].value + y),
                                new UnitValue(this.bounds[2].value + x),
                                new UnitValue(this.bounds[3].value + y),
                            ];
                        },
                        rotate() {},
                        remove() {
                            const arr = this._parent;
                            const idx = arr.indexOf(this);
                            if (idx >= 0) arr.splice(idx, 1);
                        },
                        move(target, placement) {
                            const srcArr = this._parent;
                            const sIdx = srcArr.indexOf(this);
                            if (sIdx >= 0) srcArr.splice(sIdx, 1);
                            const dstArr = target.layers || target._parent;
                            if (placement === ElementPlacement.PLACEATBEGINNING) {
                                dstArr.unshift(this);
                            } else if (placement === ElementPlacement.PLACEATEND) {
                                dstArr.push(this);
                            } else if (placement === ElementPlacement.PLACEBEFORE) {
                                const tIdx = dstArr.indexOf(target);
                                dstArr.splice(tIdx >= 0 ? tIdx : 0, 0, this);
                            } else if (placement === ElementPlacement.PLACEAFTER) {
                                const tIdx = dstArr.indexOf(target);
                                dstArr.splice(tIdx >= 0 ? tIdx + 1 : dstArr.length, 0, this);
                            }
                            this._parent = dstArr;
                        },
                        duplicate(target, placement) {
                            const copy = makeLayer(this.name, this.kind, this.visible, doc, target.layers || target._parent);
                            copy.bounds = this.bounds.slice();
                            const dstArr = target.layers || target._parent;
                            if (placement === ElementPlacement.PLACEATBEGINNING) dstArr.unshift(copy);
                            else if (placement === ElementPlacement.PLACEBEFORE) {
                                const tIdx = dstArr.indexOf(target);
                                dstArr.splice(tIdx >= 0 ? tIdx : 0, 0, copy);
                            } else dstArr.push(copy);
                            copy._parent = dstArr;
                            return copy;
                        },
                        _parent: parentArr,
                    };
                    return lyr;
                }

                function makeLayerSet(name, doc) {
                    const grp = {
                        name, visible: true, typename: 'LayerSet', allLocked: false,
                        layers: [],
                        artLayers: null,
                        remove() {
                            const idx = this._parent.indexOf(this);
                            if (idx >= 0) this._parent.splice(idx, 1);
                        },
                        move(target, placement) {
                            const idx = this._parent.indexOf(this);
                            if (idx >= 0) this._parent.splice(idx, 1);
                            const dstArr = target.layers || target._parent;
                            const tIdx = dstArr.indexOf(target);
                            if (placement === ElementPlacement.PLACEBEFORE) dstArr.splice(tIdx >= 0 ? tIdx : 0, 0, this);
                            else dstArr.push(this);
                            this._parent = dstArr;
                        },
                        _parent: doc.layers,
                    };
                    grp.artLayers = {
                        add() {
                            const l = makeLayer('Layer', LayerKind.NORMAL, true, doc, grp.layers);
                            grp.layers.unshift(l);
                            return l;
                        }
                    };
                    return grp;
                }

                function makeDoc(layersSpec) {
                    const doc = {
                        width: new UnitValue(640), height: new UnitValue(480), resolution: 72,
                        layers: [], activeLayer: null,
                        close() {
                            const i = app.documents.indexOf(this);
                            if (i >= 0) app.documents.splice(i, 1);
                        },
                        saveAs() {},
                    };
                    doc.layerSets = {
                        add() {
                            const g = makeLayerSet('Group', doc);
                            // Simulate activeLayer insertion quirk: insert right after activeLayer instead of top!
                            const aIdx = doc.layers.indexOf(doc.activeLayer);
                            if (aIdx >= 0) doc.layers.splice(aIdx, 0, g);
                            else doc.layers.unshift(g);
                            return g;
                        }
                    };
                    // layersSpec is TOP -> BOTTOM (Photoshop order)
                    for (const spec of layersSpec) {
                        const l = makeLayer(spec.name, spec.kind, spec.visible, doc, doc.layers);
                        doc.layers.push(l);
                    }
                    doc.activeLayer = doc.layers[0] || null;
                    return doc;
                }

                // Intentionally broken source PSD stack (TOP -> BOTTOM):
                // [inpaint (topmost bug!), Old Visible Text, Inpainted, Hidden Note, Original Image (hidden)]
                const mainDoc = makeDoc([
                    { name: 'inpaint', kind: LayerKind.NORMAL, visible: true },
                    { name: 'Old Text', kind: LayerKind.TEXT, visible: true },
                    { name: 'Inpainted', kind: LayerKind.NORMAL, visible: true },
                    { name: 'Hidden Note', kind: LayerKind.TEXT, visible: false },
                    { name: 'Original Image', kind: LayerKind.NORMAL, visible: false },
                ]);
                const inpPatchDoc = makeDoc([{ name: 'inpaint_updated', kind: LayerKind.NORMAL, visible: true }]);
                const ovDoc = makeDoc([{ name: 'credit_src', kind: LayerKind.NORMAL, visible: true }]);

                const echoes = [];
                const app = {
                    version: '25.0',
                    displayDialogs: DialogModes.NO,
                    preferences: { rulerUnits: Units.PIXELS, typeUnits: TypeUnits.POINTS },
                    fonts: [{ postScriptName: 'THSarabunNew-Bold' }],
                    documents: mode === 'photopea' ? [mainDoc, inpPatchDoc, ovDoc] : [],
                    activeDocument: mainDoc,
                    echoToOE(msg) { echoes.push(msg); },
                    open(fileObj) {
                        if (String(fileObj.path).includes('source.psd')) { app.documents.push(mainDoc); app.activeDocument = mainDoc; return mainDoc; }
                        if (String(fileObj.path).includes('inpaint_updated')) { app.documents.push(inpPatchDoc); app.activeDocument = inpPatchDoc; return inpPatchDoc; }
                        app.documents.push(ovDoc); app.activeDocument = ovDoc; return ovDoc;
                    },
                };

                const fn = new Function(
                    'app','ElementPlacement','LayerKind','BlendMode','SaveOptions','DialogModes',
                    'Units','TypeUnits','TextType','Justification','AutoKernType','AntiAlias',
                    'Language','AnchorPosition','Extension','ResampleMethod','UnitValue','SolidColor',
                    'PhotoshopSaveOptions','File','applyTextFX','applyTextColorSpans','job',
                    args.code
                );
                fn(
                    app, ElementPlacement, LayerKind, BlendMode, SaveOptions, DialogModes,
                    Units, TypeUnits, TextType, Justification, AutoKernType, AntiAlias,
                    Language, AnchorPosition, Extension, ResampleMethod, UnitValue, SolidColor,
                    PhotoshopSaveOptions, File, () => {}, () => {}, args.psJob || null
                );

                // Return TOP -> BOTTOM layer summary
                return {
                    echoes,
                    writtenFiles,
                    layersTopToBottom: mainDoc.layers.map(l => ({ name: l.name, typename: l.typename, visible: l.visible })),
                };
            }
            return makeDomEnv(args.mode);
        }
        '''

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page()
            try:
                # 1) Test Photopea Pass 1 script
                res_pp = page.evaluate(harness_js, {'mode': 'photopea', 'code': pass1_js})
                pass1_echo = next(e[6:] for e in res_pp['echoes'] if e.startswith('PASS1:'))
                self.assertTrue(json.loads(pass1_echo)['ok'], pass1_echo)
                pp_names_top_down = [l['name'] for l in res_pp['layersTopToBottom']]
                # Top-to-bottom MUST be: TEXT - Thai (index 0) ... Credit_Banner ... inpaint ... Original Image (last!)
                self.assertEqual(pp_names_top_down[0], 'TEXT - Thai', pp_names_top_down)
                self.assertEqual(pp_names_top_down[-1], 'Original Image', pp_names_top_down)
                self.assertFalse(res_pp['layersTopToBottom'][-1]['visible'])
                self.assertEqual(pp_names_top_down[-2], 'inpaint', pp_names_top_down)
                self.assertEqual(pp_names_top_down[-3], 'Credit_Banner', pp_names_top_down)
                self.assertNotIn('Inpainted', pp_names_top_down)
                self.assertEqual(sum(1 for nm in pp_names_top_down if nm.lower() in ('inpaint', 'inpainted')), 1)

                # 2) Test Photoshop export.jsx script
                ps_job = {
                    'source_psd': 'C:/tmp/source.psd',
                    'inpaint_layer_name': 'inpaint',
                    'inpaint_replace_path': 'C:/tmp/inpaint_updated.png',
                    'font': 'THSarabunNew-Bold',
                    'patches': [],
                    'overlays': [{'name': 'Credit_Banner', 'path': 'C:/tmp/credit.png', 'left': 10, 'top': 20, 'opacity': 80}],
                    'texts': [{
                        'id': 'b1',
                        'name': 'TEXT 001 - b1',
                        'text': 'สวัสดี',
                        'font': 'THSarabunNew-Bold',
                        'font_size': 28,
                        'box': [40, 40, 200, 120],
                        'center': [120, 80],
                        'color': [0, 0, 0],
                        'alignment': 'center',
                        'rotation': 0,
                    }],
                    'output': 'C:/tmp/out.psd',
                    'report': 'C:/tmp/report.json',
                    'cancel_file': 'C:/tmp/cancel.flag',
                }
                res_ps = page.evaluate(harness_js, {'mode': 'photoshop', 'code': ps_jsx_body, 'psJob': ps_job})
                ps_report_raw = res_ps['writtenFiles'].get('C:/tmp/report.json', '{}')
                ps_report = json.loads(ps_report_raw)
                self.assertTrue(ps_report.get('ok'), f'photoshop_export.jsx failed: {ps_report}')
                ps_names_top_down = [l['name'] for l in res_ps['layersTopToBottom']]
                self.assertEqual(ps_names_top_down[0], 'TEXT - Thai', ps_names_top_down)
                self.assertEqual(ps_names_top_down[-1], 'Original Image', ps_names_top_down)
                self.assertFalse(res_ps['layersTopToBottom'][-1]['visible'])
                self.assertEqual(ps_names_top_down[-2], 'inpaint', ps_names_top_down)
                self.assertEqual(ps_names_top_down[-3], 'Credit_Banner', ps_names_top_down)
                self.assertNotIn('Inpainted', ps_names_top_down)
                self.assertEqual(sum(1 for nm in ps_names_top_down if nm.lower() in ('inpaint', 'inpainted')), 1)
            finally:
                browser.close()

    def test_e2e_eraser_en_th_shortcuts_60fps_perf_typing_guard_undo_redo_and_exports(self):
        import uvicorn
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'studio'):
            root = Path(tmp)
            src_psd = root / 'ep_e2e.psd'
            _make_dual_inpaint_psd(src_psd, include_inpainted=True, include_inpaint=True, put_inpaint_on_top=True)
            open_res = studio.open_psd_project({'path': str(src_psd)})
            key = open_res['key']

            # Also create an uncleaned plain project to verify polite Toast when no Original Image separate from clean
            plain_img = root / 'plain_only.png'
            Image.new('RGB', (480, 360), (90, 100, 110)).save(plain_img)
            studio.save('plain_e2e', 'plain_only.png', [core.Page(str(plain_img), [])], {})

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
                        page_errors = []
                        console_errors = []
                        tab.on('pageerror', lambda err: page_errors.append(str(err)))
                        tab.on('console', lambda msg: console_errors.append(msg.text) if msg.type == 'error' else None)

                        tab.add_init_script(f"localStorage.setItem('studio-project', '{key}');")
                        tab.goto(f'http://127.0.0.1:{port}/', wait_until='networkidle')
                        tab.locator('#bid').wait_for(state='visible', timeout=15000)

                        # 1. Verify NO Eraser button on bottom bar (.float.tools)
                        bottom_has_eraser = tab.evaluate(
                            "() => !!document.querySelector('.float.tools [data-cmd=\"eraserMode\"], .float.tools .t-eraser')"
                        )
                        self.assertFalse(bottom_has_eraser, 'Bottom bar must NOT have an Eraser button!')

                        # 2. Verify Command Palette (Ctrl+K) & Shortcuts Modal (?) both include Eraser (E / ำ)
                        tab.keyboard.press('Control+k')
                        tab.locator('#dialog[open]').wait_for(state='visible', timeout=5000)
                        pal_text = tab.locator('#modal').inner_text()
                        self.assertIn('ยางลบคืนภาพต้นฉบับ', pal_text)
                        tab.keyboard.press('Escape')
                        tab.locator('#dialog').wait_for(state='hidden', timeout=5000)

                        tab.keyboard.press('Shift+Slash')
                        tab.locator('#shortcutsModal').wait_for(state='visible', timeout=5000)
                        sc_text = tab.locator('#shortcutsModal').inner_text()
                        self.assertIn('ยางลบคืนภาพต้นฉบับ', sc_text)
                        self.assertIn('ำ', sc_text)
                        tab.keyboard.press('Escape')
                        tab.locator('#dialog').wait_for(state='hidden', timeout=5000)

                        # 3. Typing guard: 'e' and 'ำ' inside Inspector #thai & Type Tool inline editor MUST NOT enter Eraser mode
                        tab.locator('#thai').click()
                        tab.keyboard.type('eำ')
                        self.assertFalse(tab.evaluate("() => document.body.classList.contains('eraser-editing')"))
                        tab.locator('#thai').evaluate("el => el.blur()")

                        # Enter Type Tool (T), click bubble to open inline editor, type 'e' and 'ำ'
                        tab.keyboard.press('KeyT')
                        tab.locator('#overlay .bubble').first.click()
                        ta = tab.locator('.type-inline-editor')
                        ta.wait_for(state='visible', timeout=5000)
                        ta.type('eำ')
                        self.assertFalse(tab.evaluate("() => document.body.classList.contains('eraser-editing')"))
                        self.assertIn('eำ', ta.input_value())
                        # Commit inline edit & exit Type Tool
                        tab.keyboard.press('Escape')
                        tab.keyboard.press('Escape')
                        tab.wait_for_timeout(120)

                        # 4. Press EN KeyE -> enters Eraser mode, dashed cursor & compact badge visible
                        tab.keyboard.press('KeyE')
                        tab.wait_for_function("() => document.body.classList.contains('eraser-editing')", timeout=5000)
                        self.assertTrue(tab.evaluate("() => document.getElementById('eraserBadge').classList.contains('visible')"))
                        self.assertTrue(tab.evaluate("() => document.getElementById('brushCursor').classList.contains('eraser-brush')"))
                        # Verify [ / ] resizes brush/eraser size
                        before_sz = int(tab.locator('#eraserSizeVal').inner_text())
                        tab.keyboard.press('BracketRight')
                        after_sz = int(tab.locator('#eraserSizeVal').inner_text())
                        self.assertGreater(after_sz, before_sz)
                        # Exit with KeyE
                        tab.keyboard.press('KeyE')
                        tab.wait_for_function("() => !document.body.classList.contains('eraser-editing')", timeout=5000)

                        # 5. Press Thai 'ำ' fallback (empty code) -> enters Eraser mode!
                        tab.evaluate("() => document.dispatchEvent(new KeyboardEvent('keydown', {key:'ำ', code:'', bubbles:true}))")
                        tab.wait_for_function("() => document.body.classList.contains('eraser-editing')", timeout=5000)
                        # Wait until original image preloaded for crisp 60fps pattern preview
                        tab.wait_for_function(
                            "() => { const o = document.getElementById('artOrig'); return !!(o && o.complete && o.naturalWidth > 0); }",
                            timeout=10000,
                        )
                        tab.evaluate("() => setBrushSize(32, false)")

                        # 6. Drag across right green area (image coords 410..490, y=120) while measuring 60fps & getBoundingClientRect calls
                        stage_box = tab.evaluate("() => { const r = document.getElementById('stage').getBoundingClientRect(); return {left:r.left, top:r.top, width:r.width, height:r.height}; }")
                        scale_x = stage_box['width'] / 640.0
                        scale_y = stage_box['height'] / 480.0
                        sx0 = stage_box['left'] + 410 * scale_x
                        sy0 = stage_box['top'] + 120 * scale_y
                        sx1 = stage_box['left'] + 490 * scale_x

                        tab.evaluate("""() => {
                            window.__gbcrMoveCount = 0;
                            window.__measuringMove = false;
                            const origGbcr = Element.prototype.getBoundingClientRect;
                            window.__origGbcr = origGbcr;
                            Element.prototype.getBoundingClientRect = function() {
                                if (window.__measuringMove) window.__gbcrMoveCount++;
                                return origGbcr.apply(this, arguments);
                            };
                            window.__frameTimes = [];
                            window.__rafActive = true;
                            let prev = performance.now();
                            function tick(now) {
                                window.__frameTimes.push(now - prev);
                                prev = now;
                                if (window.__rafActive) requestAnimationFrame(tick);
                            }
                            requestAnimationFrame(tick);
                        }""")

                        tab.mouse.move(sx0, sy0)
                        tab.mouse.down()
                        tab.evaluate("() => { window.__measuringMove = true; window.__gbcrMoveCount = 0; }")
                        for step in range(1, 26):
                            t = step / 25.0
                            tab.mouse.move(sx0 + (sx1 - sx0) * t, sy0)
                        tab.evaluate("() => { window.__measuringMove = false; window.__rafActive = false; }")

                        # Verify live preview painted Original Image green pixel onto #paint canvas BEFORE pointerup!
                        preview_px = tab.evaluate("""() => {
                            const c = document.getElementById('paint');
                            const ctx = c.getContext('2d');
                            const d = ctx.getImageData(450, 120, 1, 1).data;
                            return [d[0], d[1], d[2], d[3]];
                        }""")
                        self.assertGreater(preview_px[3], 200, f'Live eraser preview must draw onto #paint: {preview_px}')
                        self.assertAlmostEqual(preview_px[0], 40, delta=15)
                        self.assertAlmostEqual(preview_px[1], 180, delta=15)
                        self.assertAlmostEqual(preview_px[2], 90, delta=15)

                        perf = tab.evaluate("""() => {
                            Element.prototype.getBoundingClientRect = window.__origGbcr;
                            const arr = window.__frameTimes.slice(1);
                            const avg = arr.length ? arr.reduce((a, b) => a + b, 0) / arr.length : 0;
                            return { gbcrCount: window.__gbcrMoveCount, frames: arr.length, avgFrameMs: avg };
                        }""")
                        self.assertEqual(perf['gbcrCount'], 0, f'Must NOT call getBoundingClientRect during pointermove: {perf}')
                        # Wait for /eraser-stroke POST after pointerup
                        with tab.expect_response(lambda r: '/eraser-stroke' in r.url and r.status == 200, timeout=10000):
                            tab.mouse.up()
                        tab.wait_for_timeout(120)

                        # Verify backend clean image now has Original Image green (40, 180, 90) at (450, 120)!
                        pages_after, _ = studio.load(key)
                        self.assertEqual(studio._page_clean_image(pages_after[0]).getpixel((450, 120)), (40, 180, 90))

                        # 7. Undo (Ctrl+Z) -> reverts (450, 120) back to clean cream (242, 236, 218)
                        with tab.expect_response(lambda r: '/brush-undo' in r.url and r.status == 200, timeout=10000):
                            tab.keyboard.press('Control+z')
                        tab.wait_for_timeout(120)
                        pages_undo, _ = studio.load(key)
                        self.assertEqual(studio._page_clean_image(pages_undo[0]).getpixel((450, 120)), (242, 236, 218))

                        # 8. Redo (Ctrl+Y) -> restores Original Image green (40, 180, 90)
                        with tab.expect_response(lambda r: '/brush-redo' in r.url and r.status == 200, timeout=10000):
                            tab.keyboard.press('Control+y')
                        tab.wait_for_timeout(120)
                        pages_redo, _ = studio.load(key)
                        self.assertEqual(studio._page_clean_image(pages_redo[0]).getpixel((450, 120)), (40, 180, 90))

                        # 9. Verify 60fps performance gate (<16.6ms avgFrame, 0 draw() calls, no will-change bloat, no extra global listeners)
                        tab.evaluate("""() => {
                            window.__origAddEL = EventTarget.prototype.addEventListener;
                            window.__globalAddsOutsideEraser = 0;
                            EventTarget.prototype.addEventListener = function(type) {
                                if ((this === window || this === document) && !document.body.classList.contains('eraser-editing')) {
                                    window.__globalAddsOutsideEraser++;
                                }
                                return window.__origAddEL.apply(this, arguments);
                            };
                        }""")
                        # Measure 20 rAF-paced eraser stroke segments in Eraser mode -> avgFrame < 16.6ms & 0 draw() calls
                        perf_gate = tab.evaluate("""async (box) => {
                            const origDraw = window.draw;
                            let drawCalls = 0;
                            if (typeof origDraw === 'function') {
                                window.draw = function() { drawCalls++; return origDraw.apply(this, arguments); };
                            }
                            const vp = document.getElementById('viewport');
                            const sx = box.left + 410 * (box.width / 640);
                            const sy = box.top + 135 * (box.height / 480);
                            const ex = box.left + 490 * (box.width / 640);
                            const frameTimes = [];
                            const moveTimes = [];
                            vp.dispatchEvent(new PointerEvent('pointerdown', {clientX: sx, clientY: sy, button: 0, pointerId: 9, bubbles: true}));
                            for (let i = 1; i <= 20; i++) {
                                const cx = sx + (ex - sx) * (i / 20);
                                const t0 = performance.now();
                                vp.dispatchEvent(new PointerEvent('pointermove', {clientX: cx, clientY: sy, button: 0, pointerId: 9, bubbles: true}));
                                moveTimes.push(performance.now() - t0);
                                const fDt = await new Promise(resolve => requestAnimationFrame(() => resolve(performance.now() - t0)));
                                frameTimes.push(fDt);
                            }
                            vp.dispatchEvent(new PointerEvent('pointercancel', {pointerId: 9, bubbles: true}));
                            if (typeof origDraw === 'function') window.draw = origDraw;
                            const wcCount = Array.from(document.querySelectorAll('*')).filter(el => {
                                const wc = getComputedStyle(el).willChange;
                                return wc && wc !== 'auto';
                            }).length;
                            const avgFrame = frameTimes.reduce((a, b) => a + b, 0) / frameTimes.length;
                            const avgMove = moveTimes.reduce((a, b) => a + b, 0) / moveTimes.length;
                            return { avgFrame: +avgFrame.toFixed(2), avgMove: +avgMove.toFixed(2), drawCalls, wcCount };
                        }""", stage_box)
                        self.assertEqual(perf_gate['drawCalls'], 0, f'Zero full-page draw() allowed during eraser drag: {perf_gate}')
                        self.assertLess(perf_gate['avgMove'], 5.0, f'Eraser pointermove too slow: {perf_gate}')
                        self.assertLess(perf_gate['avgFrame'], 16.6, f'Eraser avgFrame exceeded 16.6ms (60fps): {perf_gate}')
                        self.assertLessEqual(perf_gate['wcCount'], 12, f'Excessive will-change elements: {perf_gate}')
                        # Exit Eraser mode and verify 0 global listeners added outside Eraser mode
                        tab.keyboard.press('Escape')
                        tab.wait_for_function("() => !document.body.classList.contains('eraser-editing')", timeout=5000)
                        global_adds = tab.evaluate("""() => {
                            EventTarget.prototype.addEventListener = window.__origAddEL;
                            return window.__globalAddsOutsideEraser;
                        }""")
                        self.assertEqual(global_adds, 0, 'Must not add extra global listeners outside Eraser mode')

                        # 10. Verify polite Toast when pressing E on a plain page with no separate Original Image
                        tab2 = ctx.new_page()
                        tab2.on('pageerror', lambda err: page_errors.append(str(err)))
                        tab2.on('console', lambda msg: console_errors.append(msg.text) if msg.type == 'error' else None)
                        tab2.add_init_script("localStorage.setItem('studio-project', 'plain_e2e');")
                        tab2.goto(f'http://127.0.0.1:{port}/', wait_until='networkidle')
                        tab2.locator('#art').wait_for(state='visible', timeout=15000)
                        tab2.keyboard.press('KeyE')
                        tab2.wait_for_timeout(120)
                        self.assertFalse(tab2.evaluate("() => document.body.classList.contains('eraser-editing')"))
                        notice_txt = tab2.locator('#notice').inner_text()
                        self.assertIn('ยังไม่มีภาพต้นฉบับแยกจากภาพคลีน', notice_txt)
                        tab2.close()

                        self.assertEqual(page_errors, [], f'Unexpected page errors: {page_errors}')
                        self.assertEqual(console_errors, [], f'Unexpected console errors: {console_errors}')
                        ctx.close()
                        browser.close()
                finally:
                    server.should_exit = True
                    thread.join(timeout=5)


if __name__ == '__main__':
    unittest.main()
