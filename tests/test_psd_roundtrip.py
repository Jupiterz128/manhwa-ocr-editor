import copy
import hashlib
import io
import json
import math
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw
from psd_tools import PSDImage
from psd_tools.api.layers import PixelLayer, TypeLayer
from psd_tools.constants import Compression, Resource, Tag
from psd_tools.psd.image_resources import ImageResource, ResoulutionInfo
from psd_tools.psd.descriptor import (
    Bool,
    Descriptor,
    DescriptorBlock,
    Double,
    Enumerated,
    Integer,
    List as DescList,
    String as DescString,
    UnitFloat,
)
from psd_tools.psd.engine_data import (
    Float as EdFloat,
    Integer as EdInt,
    List as EdList,
    String as EdString,
)
from psd_tools.terminology import Key, Klass, Unit as UF

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_friend_release as bfr
import photopea_export as ppa
import photoshop_export as pe
import psd_import
import web_api as studio
from text_layout import FONT_CHOICES, FONT_NAME, is_current, resolve_font, validate_layer

TEMPLATE_PSD = Path(__file__).resolve().parents[1] / 'examples' / 'v3_0' / 'Manhwa_3_0_example.psd'


def _rgb_desc(r: int, g: int, b: int) -> Descriptor:
    d = Descriptor(classID=Klass.RGBColor.value)
    d[Key.Red] = Double(float(r))
    d[Key.Green] = Double(float(g))
    d[Key.Blue] = Double(float(b))
    return d


def _build_fx_block(
    stroke: dict | None = None,
    gradient: dict | None = None,
    outer_glow: dict | None = None,
) -> DescriptorBlock | None:
    has_stroke = bool(stroke and stroke.get('enabled'))
    has_grad = bool(gradient and gradient.get('enabled'))
    has_glow = bool(outer_glow and outer_glow.get('enabled'))
    if not has_stroke and not has_grad and not has_glow:
        return None
    fx = DescriptorBlock(classID=b'Lefx')
    fx[Key.Scale] = UnitFloat(unit=UF.Percent, value=100.0)
    fx[b'masterFXSwitch'] = Bool(True)
    if has_stroke:
        pos_map = {'outside': b'OutF', 'center': b'CtrF', 'inside': b'InsF'}
        blend_map = {'normal': b'Nrml', 'multiply': b'Mltp', 'screen': b'Scrn', 'overlay': b'Ovrl'}
        st = Descriptor(classID=b'FrFX')
        st[Key.Enabled] = Bool(True)
        st[b'present'] = Bool(True)
        st[b'showInDialog'] = Bool(True)
        st[Key.Style] = Enumerated(typeID=b'FStl', enum=pos_map.get(str(stroke.get('position', 'outside')).lower(), b'OutF'))
        st[Key.PaintType] = Enumerated(typeID=b'FrFl', enum=b'SClr')
        st[Key.Mode] = Enumerated(typeID=b'BlnM', enum=blend_map.get(str(stroke.get('blend_mode', 'normal')).lower(), b'Nrml'))
        st[Key.Opacity] = UnitFloat(unit=UF.Percent, value=float(stroke.get('opacity', 100)))
        st[Key.SizeKey] = UnitFloat(unit=UF.Pixels, value=float(stroke.get('size', 3)))
        col = stroke.get('color', [255, 255, 255])
        st[Key.Color] = _rgb_desc(col[0], col[1], col[2])
        fx[b'FrFX'] = st
    if has_grad:
        style_map = {'linear': b'Lnr ', 'radial': b'Rdl ', 'reflected': b'Rflc'}
        blend_map = {'normal': b'Nrml', 'multiply': b'Mltp', 'screen': b'Scrn', 'overlay': b'Ovrl'}
        gr = Descriptor(classID=b'GrFl')
        gr[Key.Enabled] = Bool(True)
        gr[b'present'] = Bool(True)
        gr[b'showInDialog'] = Bool(True)
        gr[Key.Mode] = Enumerated(typeID=b'BlnM', enum=blend_map.get(str(gradient.get('blend_mode', 'normal')).lower(), b'Nrml'))
        gr[Key.Opacity] = UnitFloat(unit=UF.Percent, value=float(gradient.get('opacity', 100)))
        gr[Key.Angle] = UnitFloat(unit=UF.Angle, value=float(gradient.get('angle', 90)))
        gr[Key.Type] = Enumerated(typeID=b'GrdT', enum=style_map.get(str(gradient.get('style', 'linear')).lower(), b'Lnr '))
        gr[Key.Reverse] = Bool(bool(gradient.get('reverse', False)))
        gr[Key.Alignment] = Bool(gradient.get('align_with_layer', True) is not False)
        gr[Key.Scale] = UnitFloat(unit=UF.Percent, value=float(gradient.get('scale', 100)))
        ramp = Descriptor(classID=b'Grdn')
        ramp[b'Nm  '] = DescString('Text gradient')
        ramp[b'GrdF'] = Enumerated(typeID=b'GrdF', enum=b'CstS')
        ramp[b'Intr'] = Double(4096.0)
        clrs = DescList()
        raw_stops = gradient.get('stops') or [
            {'pos': 0, 'color': gradient.get('start_color', [255, 255, 255])},
            {'pos': 100, 'color': gradient.get('end_color', [200, 200, 200])},
        ]
        for s_item in raw_stops:
            cval = s_item['color']
            if isinstance(cval, str):
                hx = cval.lstrip('#')
                cval = [int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)]
            stop = Descriptor(classID=b'Clrt')
            stop[Key.Color] = _rgb_desc(cval[0], cval[1], cval[2])
            stop[b'Type'] = Enumerated(typeID=b'Clry', enum=b'UsrS')
            stop[Key.Location] = Integer(int(round((float(s_item['pos']) / 100.0) * 4096)))
            stop[b'Mdpn'] = Integer(50)
            clrs.append(stop)
        trns = DescList()
        for loc in (0, 4096):
            ts = Descriptor(classID=b'TrnS')
            ts[Key.Opacity] = UnitFloat(unit=UF.Percent, value=100.0)
            ts[Key.Location] = Integer(loc)
            ts[b'Mdpn'] = Integer(50)
            trns.append(ts)
        ramp[b'Clrs'] = clrs
        ramp[b'Trns'] = trns
        gr[Key.Gradient] = ramp
        fx[b'GrFl'] = gr
    if has_glow:
        blend_map = {'normal': b'Nrml', 'multiply': b'Mltp', 'screen': b'Scrn', 'linear_dodge': b'linearDodge'}
        og = Descriptor(classID=b'OrGl')
        og[Key.Enabled] = Bool(True)
        og[b'present'] = Bool(True)
        og[b'showInDialog'] = Bool(True)
        og[Key.Mode] = Enumerated(
            typeID=b'BlnM',
            enum=blend_map.get(str(outer_glow.get('blend_mode', 'screen')).lower(), b'Scrn'),
        )
        og[Key.Opacity] = UnitFloat(unit=UF.Percent, value=float(outer_glow.get('opacity', 75)))
        cval = outer_glow.get('color', '#ffffff')
        if isinstance(cval, str):
            hx = cval.lstrip('#')
            cval = [int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)]
        og[Key.Color] = _rgb_desc(cval[0], cval[1], cval[2])
        og[b'GlwT'] = Enumerated(typeID=b'BETE', enum=b'SfBL')
        og[b'Ckmt'] = UnitFloat(unit=UF.Percent, value=float(outer_glow.get('spread', 10)))
        og[b'blur'] = UnitFloat(unit=UF.Pixels, value=float(outer_glow.get('size', 12)))
        og[b'Nose'] = UnitFloat(unit=UF.Percent, value=0.0)
        fx[b'OrGl'] = og
    return fx


def _make_type_layer(
    psd: PSDImage,
    template_tl: TypeLayer,
    *,
    name: str,
    text: str,
    bbox: tuple[int, int, int, int],
    font_ps: str = 'THSarabunNew-Bold',
    font_size: float = 24.0,
    scale: float = 1.0,
    rotation_deg: float = 0.0,
    color: tuple[int, int, int] = (0, 0, 0),
    justification: int = 2,
    visible: bool = True,
    stroke: dict | None = None,
    gradient: dict | None = None,
    outer_glow: dict | None = None,
) -> TypeLayer:
    rec = copy.deepcopy(template_tl._record)
    ch = copy.deepcopy(template_tl._channels)
    rec.name = name
    rec.tagged_blocks.set_data(Tag.UNICODE_LAYER_NAME, name)
    l, t, r, b = [int(v) for v in bbox]
    rec.left, rec.top, rec.right, rec.bottom = l, t, r, b
    w, h = max(1, r - l), max(1, b - t)
    for cdata in ch:
        cdata.compression = Compression.RAW
        cdata.data = bytes(w * h)

    rad = math.radians(rotation_deg)
    xx = scale * math.cos(rad)
    xy = scale * math.sin(rad)
    yx = -scale * math.sin(rad)
    yy = scale * math.cos(rad)
    tysh = rec.tagged_blocks.get_data(Tag.TYPE_TOOL_OBJECT_SETTING)
    tysh.transform = (xx, xy, yx, yy, (l + r) * 0.5, (t + b) * 0.5)
    txt_cr = text.replace('\r\n', '\r').replace('\n', '\r')
    tysh.text_data[b'Txt '].value = txt_cr
    ed = tysh.text_data[b'EngineData'].value
    ed['EngineDict']['Editor']['Text'] = EdString(txt_cr + '\r')
    ed['EngineDict']['StyleRun']['RunLengthArray'] = EdList([EdInt(len(txt_cr) + 1)])
    ss = ed['EngineDict']['StyleRun']['RunArray'][0]['StyleSheet']['StyleSheetData']
    ss['Font'] = EdInt(0)
    ss['FontSize'] = EdFloat(float(font_size))
    ss['FillColor']['Values'] = EdList([
        EdFloat(1.0),
        EdFloat(color[0] / 255.0),
        EdFloat(color[1] / 255.0),
        EdFloat(color[2] / 255.0),
    ])
    ed['ResourceDict']['FontSet'][0]['Name'] = EdString(font_ps)
    ed['EngineDict']['ParagraphRun']['RunLengthArray'] = EdList([EdInt(len(txt_cr) + 1)])
    ed['EngineDict']['ParagraphRun']['RunArray'][0]['ParagraphSheet']['Properties']['Justification'] = EdInt(justification)

    fx_block = _build_fx_block(stroke=stroke, gradient=gradient, outer_glow=outer_glow)
    if fx_block is not None:
        rec.tagged_blocks.set_data(Tag.OBJECT_BASED_EFFECTS_LAYER_INFO, fx_block)
    else:
        rec.tagged_blocks.pop(Tag.OBJECT_BASED_EFFECTS_LAYER_INFO, None)

    tl = TypeLayer(psd, rec, ch)
    tl.visible = visible
    return tl


def _make_customer_psd(
    dest: Path,
    *,
    include_inpaint: bool = True,
    inpaint_name: str = 'inpaint',
    dpi: int = 72,
) -> tuple[Image.Image, Image.Image]:
    """Create a realistic customer PSD: hidden original + visible `inpaint` + Thai TypeLayers."""
    ex = PSDImage.open(str(TEMPLATE_PSD))
    template_tl = next(l for l in ex.descendants() if l.kind == 'type')

    w, h = 640, 480
    # Original image (hidden in customer PSD): steel-blue bg, white bubbles with dark Korean text marks
    orig = Image.new('RGB', (w, h), (180, 70, 70))
    do = ImageDraw.Draw(orig)
    do.ellipse((40, 30, 310, 210), fill=(255, 255, 255), outline=(15, 15, 15), width=4)
    do.rectangle((110, 95, 240, 145), fill=(20, 20, 20))  # original Korean text mark
    do.ellipse((340, 240, 600, 440), fill=(255, 255, 255), outline=(15, 15, 15), width=4)
    do.rectangle((410, 315, 530, 365), fill=(20, 20, 20))

    # Clean `inpaint` image (visible in customer PSD): bubbles cleaned, PLUS a leftover dark spot at (380..440, 80..120)
    clean = Image.new('RGB', (w, h), (90, 140, 190))
    dc = ImageDraw.Draw(clean)
    dc.ellipse((40, 30, 310, 210), fill=(255, 255, 255), outline=(15, 15, 15), width=4)
    dc.ellipse((340, 240, 600, 440), fill=(255, 255, 255), outline=(15, 15, 15), width=4)
    # Leftover artifact inside a white area to be cleaned via N -> M
    dc.rectangle((350, 50, 560, 170), fill=(255, 255, 255), outline=(15, 15, 15), width=3)
    dc.rectangle((415, 90, 495, 130), fill=(15, 15, 15))

    psd = PSDImage.new('RGB', (w, h), color=(255, 255, 255))
    orig_layer = PixelLayer.frompil(orig, psd, name='Background')
    orig_layer.visible = False if include_inpaint else True
    psd.append(orig_layer)

    if include_inpaint:
        inp_layer = PixelLayer.frompil(clean, psd, name=inpaint_name)
        inp_layer.visible = True
        psd.append(inp_layer)

    # Visible Thai TypeLayer 1: scaled 1.5x (20 * 1.5 = 30px), left align, red text, Stroke + Gradient fx
    tl1 = _make_type_layer(
        psd,
        template_tl,
        name='Thai Bubble 1',
        text='สวัสดีครับ\rยินดีต้อนรับ',
        bbox=(80, 70, 270, 170),
        font_ps='THSarabunNew-Bold',
        font_size=20.0,
        scale=1.5,
        rotation_deg=0.0,
        color=(204, 26, 51),
        justification=0,
        visible=True,
        stroke={'enabled': True, 'color': [255, 240, 10], 'size': 4, 'position': 'outside', 'opacity': 95, 'blend_mode': 'normal'},
        gradient={
            'enabled': True,
            'start_color': [255, 0, 0],
            'end_color': [0, 0, 255],
            'stops': [{'pos': 0, 'color': '#FF0000'}, {'pos': 100, 'color': '#0000FF'}],
            'angle': 45,
            'scale': 100,
            'opacity': 100,
            'reverse': False,
            'style': 'linear',
            'blend_mode': 'normal',
            'align_with_layer': True,
        },
        outer_glow={
            'enabled': True,
            'color': '#00e5ff',
            'blend_mode': 'screen',
            'opacity': 82,
            'spread': 18,
            'size': 20,
        },
    )
    psd.append(tl1)

    # Visible Thai TypeLayer 2: rotated -15 deg, right aligned, 28px
    tl2 = _make_type_layer(
        psd,
        template_tl,
        name='Thai Bubble 2',
        text='ไปกันเลย!',
        bbox=(380, 290, 560, 390),
        font_ps='THSarabunNew-Bold',
        font_size=28.0,
        scale=1.0,
        rotation_deg=-15.0,
        color=(10, 40, 180),
        justification=1,
        visible=True,
    )
    psd.append(tl2)

    # Hidden TypeLayer: must NOT be imported and must remain preserved on export
    tl_hidden = _make_type_layer(
        psd,
        template_tl,
        name='Editor Note (Hidden)',
        text='โน้ตซ่อนไว้',
        bbox=(10, 10, 90, 40),
        font_ps='THSarabunNew-Bold',
        font_size=16.0,
        visible=False,
    )
    psd.append(tl_hidden)

    fixed_dpi = int(round(float(dpi) * 65536))
    ri = ResoulutionInfo(
        horizontal=fixed_dpi,
        horizontal_unit=1,
        width_unit=2,
        vertical=fixed_dpi,
        vertical_unit=1,
        height_unit=2,
    )
    psd.image_resources[Resource.RESOLUTION_INFO] = ImageResource(key=Resource.RESOLUTION_INFO, data=ri)

    psd.save(str(dest))
    return orig, (clean if include_inpaint else orig)


def _simulate_psd_roundtrip_writer(job: dict) -> dict:
    """Apply the exact same round-trip PSD layer mutations as photoshop_export.jsx / photopea_export.py
    onto `job['source_psd']` and write a real binary PSD readable by `psd-tools`.
    """
    ex = PSDImage.open(str(TEMPLATE_PSD))
    template_tl = next(l for l in ex.descendants() if l.kind == 'type')

    psd = PSDImage.open(job['source_psd'])

    # 1. Remove old visible TypeLayers (preserving hidden TypeLayers)
    for idx in range(len(psd) - 1, -1, -1):
        lyr = psd[idx]
        if lyr.kind == 'type' and lyr.visible:
            psd.pop(idx)

    # 2. Overwrite `inpaint` layer pixels IN-PLACE when inpaint_replace_path is provided
    clean_count = 0
    if job.get('inpaint_replace_path'):
        want = (job.get('inpaint_layer_name') or 'inpaint').strip().casefold()
        target_idx = None
        for idx, lyr in enumerate(psd):
            if lyr.kind != 'type' and (lyr.name or '').strip().casefold() == want:
                target_idx = idx
                break
        with Image.open(job['inpaint_replace_path']) as upd:
            upd_rgb = upd.convert('RGB')
        if target_idx is not None:
            old = psd[target_idx]
            orig_name = old.name
            orig_vis = old.visible
            repl = PixelLayer.frompil(upd_rgb, psd, name=orig_name)
            repl.visible = orig_vis
            if repl in psd:
                psd.remove(repl)
            psd.pop(target_idx)
            psd.insert(target_idx, repl)
        else:
            repl = PixelLayer.frompil(upd_rgb, psd, name=want or 'inpaint')
            repl.visible = True
            if repl not in psd:
                psd.append(repl)
        clean_count = 1

    # 3. Create new Editable Text Layers (no empty-text layers)
    align_to_just = {'left': 0, 'right': 1, 'center': 2}
    text_reports = []
    for item in job.get('texts', []):
        if not str(item.get('text') or '').strip():
            continue
        box = item['box']
        tl = _make_type_layer(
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
            justification=align_to_just.get(item.get('alignment', 'center'), 2),
            visible=True,
            stroke=item.get('stroke'),
            gradient=item.get('gradient'),
            outer_glow=item.get('outer_glow'),
        )
        psd.append(tl)
        text_reports.append({'id': item['id'], 'name': item['name'], 'text': item['text'], 'font': item.get('font')})

    psd.save(job['output'])
    return {'ok': True, 'backend': 'photopea', 'clean_layers': clean_count, 'text_layers': text_reports}


def _find_alt_font() -> tuple[str, str] | None:
    for name in FONT_CHOICES:
        if name == FONT_NAME:
            continue
        try:
            info = resolve_font(name)
            return info.choice, info.postscript
        except Exception:
            continue
    return None


@unittest.skipUnless(os.name == 'nt', 'Windows text shaping')
class PsdRoundTripTests(unittest.TestCase):
    def test_1_psd_import_extracts_hidden_original_inpaint_clean_and_all_visible_text_layers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_psd = root / 'client_page01.psd'
            orig_expected, clean_expected = _make_customer_psd(src_psd, include_inpaint=True, inpaint_name='Inpaint')
            before_sha = hashlib.sha256(src_psd.read_bytes()).hexdigest()

            page = psd_import.import_psd_file(src_psd, root / 'extracted')

            # Source PSD must never be modified
            self.assertEqual(hashlib.sha256(src_psd.read_bytes()).hexdigest(), before_sha)
            self.assertEqual(Path(page.source_psd_path).resolve(), src_psd.resolve())
            self.assertEqual(page.inpaint_layer_name, 'Inpaint')

            # Verify extracted original matches hidden Background layer (red bg + dark Korean mark)
            orig_loaded = Image.open(page.path).convert('RGB')
            self.assertEqual(orig_loaded.size, orig_expected.size)
            self.assertEqual(orig_loaded.getpixel((10, 10)), (180, 70, 70))
            self.assertEqual(orig_loaded.getpixel((175, 120)), (20, 20, 20))

            # Verify extracted clean matches visible `Inpaint` layer (blue bg + cleaned bubble)
            clean_loaded = Image.open(page.clean_path).convert('RGB')
            self.assertEqual(clean_loaded.size, clean_expected.size)
            self.assertEqual(clean_loaded.getpixel((10, 10)), (90, 140, 190))
            self.assertEqual(clean_loaded.getpixel((175, 120)), (255, 255, 255))

            # Verify visible Thai TypeLayers extracted (hidden TypeLayer skipped)
            self.assertEqual(len(page.bubbles), 2)
            b1, b2 = page.bubbles[0], page.bubbles[1]

            self.assertEqual(b1.translation, 'สวัสดีครับ\nยินดีต้อนรับ')
            self.assertEqual(b1.text_layer['font_size'], 30.0)  # 20.0 * 1.5 transform scale
            self.assertEqual(b1.text_layer['color'], [204, 26, 51])
            self.assertEqual(b1.text_layer['alignment'], 'left')
            self.assertTrue(b1.text_layer['stroke']['enabled'])
            self.assertEqual(b1.text_layer['stroke']['size'], 4)
            self.assertEqual(b1.text_layer['stroke']['color'], [255, 240, 10])
            self.assertTrue(b1.text_layer['gradient']['enabled'])
            self.assertEqual(b1.text_layer['gradient']['angle'], 45)
            self.assertEqual(b1.text_layer['gradient']['start_color'], [255, 0, 0])
            self.assertEqual(b1.text_layer['gradient']['end_color'], [0, 0, 255])
            self.assertTrue(b1.text_layer['outer_glow']['enabled'])
            self.assertEqual(b1.text_layer['outer_glow']['color'], '#00e5ff')
            self.assertEqual(b1.text_layer['outer_glow']['blend_mode'], 'screen')
            self.assertEqual(b1.text_layer['outer_glow']['opacity'], 82)
            self.assertEqual(b1.text_layer['outer_glow']['spread'], 18)
            self.assertEqual(b1.text_layer['outer_glow']['size'], 20)
            validate_layer(b1.text_layer)
            self.assertTrue(is_current(b1))

            self.assertEqual(b2.translation, 'ไปกันเลย!')
            self.assertAlmostEqual(b2.text_layer['rotation'], -15.0, places=1)
            self.assertEqual(b2.text_layer['font_size'], 28.0)
            self.assertEqual(b2.text_layer['alignment'], 'right')
            self.assertEqual(b2.text_layer['color'], [10, 40, 180])
            validate_layer(b2.text_layer)
            self.assertTrue(is_current(b2))

    def test_2_psd_import_fallback_without_inpaint_layer(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_psd = root / 'no_inpaint.psd'
            _make_customer_psd(src_psd, include_inpaint=False)
            page = psd_import.import_psd_file(src_psd, root / 'extracted')
            self.assertEqual(page.inpaint_layer_name, '')
            orig_loaded = Image.open(page.path).convert('RGB')
            clean_loaded = Image.open(page.clean_path).convert('RGB')
            self.assertEqual(orig_loaded.getpixel((10, 10)), (180, 70, 70))
            self.assertEqual(clean_loaded.getpixel((10, 10)), (180, 70, 70))
            self.assertEqual(len(page.bubbles), 2)

    def test_3_full_studio_roundtrip_n_to_m_clean_edit_text_fx_and_verify_exported_psd(self):
        alt_font = _find_alt_font()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            client_dir = root / 'client_psds'
            client_dir.mkdir()
            src_psd_1 = client_dir / '01.psd'
            src_psd_2 = client_dir / '02.psd'
            _make_customer_psd(src_psd_1, include_inpaint=True, inpaint_name='inpaint')
            _make_customer_psd(src_psd_2, include_inpaint=True, inpaint_name='inpaint')
            orig_sha_1 = hashlib.sha256(src_psd_1.read_bytes()).hexdigest()

            with patch.object(studio, 'ROOT', root / 'studio_data'):
                # A) Open folder of multiple PSDs
                folder_res = studio.open_psd_folder_project({'folder': str(client_dir)})
                self.assertFalse(folder_res['cancelled'])
                self.assertTrue(folder_res['is_psd'])
                self.assertEqual(folder_res['count'], 2)
                st_folder = studio.state(folder_res['key'])
                self.assertEqual([p['name'] for p in st_folder['pages']], ['01.psd', '02.psd'])
                self.assertTrue(all(p['source_psd'] for p in st_folder['pages']))

                # B) Open single PSD
                open_res = studio.open_psd_project({'path': str(src_psd_1)})
                key = open_res['key']
                st = studio.state(key)
                self.assertEqual(len(st['pages']), 1)
                self.assertTrue(st['pages'][0]['source_psd'])
                self.assertTrue(st['pages'][0]['clean'])
                self.assertEqual(st['pages'][0]['inpaint_layer_name'], 'inpaint')

                # Verify view='original' vs view='clean'/'thai' serve distinct layers
                orig_img = Image.open(io.BytesIO(studio.image(key, 0, view='original').body)).convert('RGB')
                clean_img = Image.open(io.BytesIO(studio.image(key, 0, view='thai').body)).convert('RGB')
                self.assertEqual(orig_img.getpixel((10, 10)), (180, 70, 70))
                self.assertEqual(clean_img.getpixel((10, 10)), (90, 140, 190))
                # Leftover dark spot on `inpaint` before N -> M cleaning
                self.assertEqual(clean_img.getpixel((455, 110)), (15, 15, 15))

                # C) N -> M: create empty frame around leftover spot on `inpaint`, paint mask, apply clean
                added = studio.action(key, 0, 'add_bubble', {'box': [370, 65, 540, 155]})
                clean_bid = added['id']
                studio.action(key, 0, 'mask_start', {'id': clean_bid})
                studio.action(key, 0, 'mask_paint', {
                    'id': clean_bid,
                    'points': [[410, 110], [500, 110]],
                    'radius': 26,
                    'erase': False,
                })
                studio.action(key, 0, 'mask_apply', {'id': clean_bid, 'method': 'solid', 'color': [255, 255, 255]})

                # Verify clean view is updated directly while original view remains untouched
                clean_after = Image.open(io.BytesIO(studio.image(key, 0, view='clean').body)).convert('RGB')
                orig_after = Image.open(io.BytesIO(studio.image(key, 0, view='original').body)).convert('RGB')
                self.assertGreater(min(clean_after.getpixel((455, 110))), 240)
                self.assertEqual(orig_after.getpixel((10, 10)), (180, 70, 70))

                # D) Edit first Thai bubble text, font, color, and fx
                b1_id = st['pages'][0]['bubbles'][0]['id']
                edit_payload = {
                    'id': b1_id,
                    'translation': 'ข้อความใหม่ที่แก้ไขแล้ว',
                    'color': [15, 120, 240],
                    'style': {
                        'stroke': {'enabled': True, 'color': [255, 255, 255], 'size': 5, 'position': 'outside', 'opacity': 100, 'blend_mode': 'Normal'},
                        'gradient': {
                            'enabled': True,
                            'start_color': [255, 200, 0],
                            'end_color': [255, 50, 0],
                            'stops': [{'pos': 0, 'color': '#FFC800'}, {'pos': 100, 'color': '#FF3200'}],
                            'angle': 90,
                            'scale': 100,
                            'opacity': 100,
                            'reverse': False,
                            'style': 'linear',
                            'blend_mode': 'normal',
                            'align_with_layer': True,
                        },
                        'outer_glow': {
                            'enabled': True,
                            'color': '#ff00aa',
                            'blend_mode': 'linear_dodge',
                            'opacity': 90,
                            'spread': 25,
                            'size': 24,
                        },
                    },
                }
                if alt_font:
                    edit_payload['font_choice'] = alt_font[0]
                studio.action(key, 0, 'edit', edit_payload)

                # E) Export via Photopea backend (round-trip) and inspect output PSD with psd-tools!
                out_dir = root / 'exported_psd'
                captured_jobs = []

                def fake_photopea_export(self_session, job, cancel=None):
                    captured_jobs.append(copy.deepcopy(job))
                    # Also verify generated Photopea Pass-1 script contains inpaint replacement & text cleanup logic
                    pass1_js = ppa._photopea_build_pass1_script({
                        'font': job['font'],
                        'source_psd': bool(job.get('source_psd')),
                        'inpaint_layer_name': job.get('inpaint_layer_name', ''),
                        'has_inpaint_replace': bool(job.get('inpaint_replace_path')),
                        'patches': [],
                        'texts': job['texts'],
                    })
                    self.assertIn('removeVisibleTextLayers', pass1_js)
                    self.assertIn('"has_inpaint_replace": true', pass1_js)
                    return _simulate_psd_roundtrip_writer(job)

                with patch.object(pe.PhotopeaSession, 'start', return_value=None), \
                     patch.object(pe.PhotopeaSession, 'close', return_value=None), \
                     patch.object(pe.PhotopeaSession, 'export_job', new=fake_photopea_export):
                    jid = studio.export(key, {'backend': 'photopea', 'format': 'psd', 'destination': str(out_dir)})
                    for _ in range(100):
                        prog = studio.progress(jid)
                        if prog['done']:
                            break
                        time.sleep(0.02)

                self.assertTrue(prog['done'])
                self.assertNotIn('error', prog)
                exported_psd_path = out_dir / '01.psd'
                self.assertTrue(exported_psd_path.is_file())

                # Verify prepare_job produced zero extra patch layers (`CLEAN` / `Clean_Fix`)
                job_sent = captured_jobs[0]
                self.assertEqual(job_sent['patches'], [])
                self.assertTrue(job_sent['source_psd'])
                self.assertTrue(job_sent['inpaint_replace_path'])
                self.assertEqual(len(job_sent['texts']), 2)  # empty N-frame excluded!
                self.assertNotIn(clean_bid, [t['id'] for t in job_sent['texts']])

                # Verify exported PSD with psd-tools!
                out_psd = PSDImage.open(str(exported_psd_path))
                pixel_layers = [l for l in out_psd.descendants() if l.kind == 'pixel']
                type_layers = [l for l in out_psd.descendants() if l.kind == 'type']

                # 1) Exactly 2 pixel layers: Background (still hidden!) + inpaint (updated in-place!)
                self.assertEqual([l.name for l in pixel_layers], ['Background', 'inpaint'])
                self.assertFalse(any(l.name.lower() in ('clean', 'clean_fix') for l in pixel_layers))

                bg_out, inpaint_out = pixel_layers[0], pixel_layers[1]
                self.assertFalse(bg_out.visible)
                self.assertTrue(inpaint_out.visible)
                # Original hidden Background untouched
                self.assertEqual(bg_out.topil().convert('RGB').getpixel((10, 10)), (180, 70, 70))
                self.assertEqual(bg_out.topil().convert('RGB').getpixel((175, 120)), (20, 20, 20))
                # Inpaint layer updated directly with repaired spot (was (15,15,15), now white >240!)
                self.assertEqual(inpaint_out.topil().convert('RGB').getpixel((10, 10)), (90, 140, 190))
                self.assertGreater(min(inpaint_out.topil().convert('RGB').getpixel((455, 110))), 240)

                # 2) Text layers: 2 visible edited Thai layers + 1 preserved hidden note; NO layer for empty N-frame!
                vis_types = [l for l in type_layers if l.is_visible()]
                hid_types = [l for l in type_layers if not l.is_visible()]
                self.assertEqual(len(vis_types), 2)
                self.assertEqual(len(hid_types), 1)
                self.assertEqual(hid_types[0].name, 'Editor Note (Hidden)')

                # Re-import exported PSD with psd_import to verify updated text, font, and fx survived!
                reimported = psd_import.import_psd_file(exported_psd_path, root / 'reimported')
                self.assertEqual(len(reimported.bubbles), 2)
                rb1 = next(b for b in reimported.bubbles if 'ข้อความใหม่ที่แก้ไขแล้ว' in ''.join(b.translation.split()))
                self.assertEqual(rb1.text_layer['color'], [15, 120, 240])
                if alt_font:
                    self.assertEqual(rb1.font_choice, alt_font[0])
                self.assertTrue(rb1.text_layer['stroke']['enabled'])
                self.assertEqual(rb1.text_layer['stroke']['size'], 5)
                self.assertTrue(rb1.text_layer['gradient']['enabled'])
                self.assertEqual(rb1.text_layer['gradient']['start_color'], [255, 200, 0])
                self.assertEqual(rb1.text_layer['gradient']['end_color'], [255, 50, 0])
                self.assertTrue(rb1.text_layer['outer_glow']['enabled'])
                self.assertEqual(rb1.text_layer['outer_glow']['color'], '#ff00aa')
                self.assertEqual(rb1.text_layer['outer_glow']['blend_mode'], 'linear_dodge')
                self.assertEqual(rb1.text_layer['outer_glow']['opacity'], 90)
                self.assertEqual(rb1.text_layer['outer_glow']['spread'], 25)
                self.assertEqual(rb1.text_layer['outer_glow']['size'], 24)

                # 3) Also verify Photoshop Desktop backend round-trip script & export
                ps_out = out_dir / '01_photoshop.psd'
                pages, _ = studio.load(key)

                def fake_ps_run(script_path, cancel=None):
                    script_txt = Path(script_path).read_text(encoding='utf-8-sig')
                    folder = Path(script_path).parent
                    if Path(script_path).name == 'export.jsx':
                        self.assertIn('removeVisibleTextLayers', script_txt)
                        self.assertIn('"source_psd":', script_txt)
                        self.assertIn('"inpaint_replace_path":', script_txt)
                        self.assertIn('"patches": []', script_txt)
                        self.assertNotIn(clean_bid, script_txt)
                        # Extract job JSON from first line and write real round-trip PSD
                        first_line = script_txt.splitlines()[0]
                        job_json = first_line[first_line.index('{'):first_line.rindex('}') + 1]
                        parsed_job = json.loads(job_json)
                        rep = _simulate_psd_roundtrip_writer(parsed_job)
                        (folder / 'report.json').write_text(json.dumps(rep), encoding='utf-8')
                    else:
                        # apply_fonts.jsx second pass
                        (folder / 'font_report.json').write_text('{"ok":true,"error":"","warnings":[]}', encoding='utf-8')

                with patch('photoshop_export.photoshop_progid', return_value='Photoshop.Application'), \
                     patch('photoshop_export.run_script', side_effect=fake_ps_run):
                    ps_rep = pe.export_psd(studio._page_original_image(pages[0]), pages[0], ps_out, backend='photoshop')
                self.assertTrue(ps_out.is_file())
                self.assertEqual(ps_rep['backend'], 'photoshop')
                ps_psd = PSDImage.open(str(ps_out))
                self.assertEqual([l.name for l in ps_psd.descendants() if l.kind == 'pixel'], ['Background', 'inpaint'])
                self.assertFalse(next(l for l in ps_psd.descendants() if l.name == 'Background').visible)

                # Source PSD must remain 100% untouched
                self.assertEqual(hashlib.sha256(src_psd_1.read_bytes()).hexdigest(), orig_sha_1)

    def test_4_export_without_clean_modifications_preserves_original_inpaint_layer(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_psd = root / 'untouched_clean.psd'
            _make_customer_psd(src_psd, include_inpaint=True, inpaint_name='inpaint')
            page = psd_import.import_psd_file(src_psd, root / 'assets')

            job = pe.prepare_job(root / 'stage', Image.open(page.path).convert('RGB'), page, include_text=True)
            self.assertTrue(Path(job['source_psd']).is_file())
            self.assertEqual(job['inpaint_layer_name'], 'inpaint')
            self.assertEqual(job['inpaint_replace_path'], '')
            self.assertEqual(job['patches'], [])
            self.assertEqual(len(job['texts']), 2)

    def test_5_release_packaging_and_ui_wire_psd_roundtrip(self):
        self.assertIn('psd_import.py', bfr.DESKTOP_FILES)
        self.assertIn('psd-tools', bfr.REQUIREMENTS_FRIEND_TXT)

        html = (Path(__file__).resolve().parents[1] / 'web' / 'index.html').read_text(encoding='utf-8')
        self.assertIn('.psd', html)
        self.assertIn('openPsd', html)
        self.assertIn('openPsdFolder', html)

        js = (Path(__file__).resolve().parents[1] / 'web' / 'studio.js').read_text(encoding='utf-8')
        self.assertIn("api('open-psd'", js)
        self.assertIn("api('open-psd-folder'", js)
        self.assertIn("if(pages.some(p=>p.source_psd))view='thai'", js)

    def test_6_no_auto_shrink_in_export_scripts_and_exact_dpi_conversion_math(self):
        # 1) Photopea scripts must read doc.resolution, use UnitValue(sizePx, 'px'), and NEVER auto-shrink.
        sample_payload = {
            'font': 'THSarabunNew-Bold',
            'source_psd': True,
            'inpaint_layer_name': 'inpaint',
            'has_inpaint_replace': False,
            'patches': [],
            'texts': [{
                'id': 'b1',
                'name': 'TEXT 001 - b1',
                'text': 'บรรทัด1\nบรรทัด2\nบรรทัด3',
                'font': 'THSarabunNew-Bold',
                'font_size': 89.0,
                'box': [100.0, 100.0, 220.0, 160.0],
                'center': [160.0, 130.0],
                'color': [0, 0, 0],
                'alignment': 'center',
                'rotation': 0.0,
            }],
        }
        p1 = ppa._photopea_build_pass1_script(sample_payload)
        p2 = ppa._photopea_build_pass2_script(sample_payload)
        self.assertIn('mainDoc.resolution', p1)
        self.assertIn("new UnitValue(sizePx, 'px')", p1)
        self.assertIn('doc.resolution', p2)
        self.assertNotIn('fitW', p2)
        self.assertNotIn('fitH', p2)
        self.assertNotIn('trial', p2)

        # 2) Photoshop Desktop JSX must read document.resolution, convert px -> pt via 72/docRes, and NEVER auto-shrink.
        jsx = (Path(__file__).resolve().parents[1] / 'photoshop_export.jsx').read_text(encoding='utf-8')
        self.assertIn('document.resolution', jsx)
        self.assertIn('72.0 / docRes', jsx)
        self.assertIn("new UnitValue(sizePt,'pt')", jsx)
        self.assertNotIn('Text does not fit', jsx)
        self.assertNotIn('fitWidth', jsx)
        self.assertNotIn('for(var step=0;step<40;step++)', jsx)

        # 3) Exact px <-> pt DPI conversion helpers across 72 / 96 / 150 / 300 DPI
        for dpi in (72.0, 96.0, 150.0, 300.0):
            for size_px in (89.0, 46.0, 78.0, 52.0):
                size_pt = psd_import.font_size_px_to_pt(size_px, dpi)
                self.assertAlmostEqual(size_pt, size_px * (72.0 / dpi), places=5)
                back_px = psd_import.font_size_pt_to_px(size_pt, dpi, transform_scale=1.0)
                self.assertAlmostEqual(back_px, size_px, places=5)

    def test_7_dpi_72_96_300_roundtrip_preserves_89px_and_3line_46px_without_shrinking(self):
        for dpi in (72, 96, 300):
            with self.subTest(dpi=dpi), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                src_psd = root / f'client_{dpi}dpi.psd'
                _make_customer_psd(src_psd, include_inpaint=True, inpaint_name='inpaint', dpi=dpi)

                with patch.object(studio, 'ROOT', root / 'studio_data'):
                    open_res = studio.open_psd_project({'path': str(src_psd)})
                    key = open_res['key']
                    st0 = studio.state(key)
                    b_first = st0['pages'][0]['bubbles'][0]
                    self.assertAlmostEqual(b_first['text_layer']['psd_dpi'], float(dpi), delta=0.5)
                    self.assertAlmostEqual(b_first['text_layer']['font_size'], 30.0, delta=0.5)

                    # A) Newly added small frame enlarged to 89px (much larger than original 120x60 box)
                    added_big = studio.action(key, 0, 'add_bubble', {'box': [80, 60, 200, 120]})
                    big_id = added_big['id']
                    studio.action(key, 0, 'edit', {
                        'id': big_id,
                        'translation': 'ขยาย 89px!',
                    })
                    studio.action(key, 0, 'edit', {
                        'id': big_id,
                        'box': [80.0, 60.0, 200.0, 120.0],
                        'font_size': 89,
                    })

                    # B) Small frame split into 3 lines at 46px (taller than old 60px box)
                    added_3l = studio.action(key, 0, 'add_bubble', {'box': [340, 240, 480, 300]})
                    three_id = added_3l['id']
                    studio.action(key, 0, 'edit', {
                        'id': three_id,
                        'translation': 'บรรทัดแรก',
                    })
                    studio.action(key, 0, 'edit', {
                        'id': three_id,
                        'box': [340.0, 240.0, 480.0, 300.0],
                        'font_size': 46,
                    })
                    studio.action(key, 0, 'edit', {
                        'id': three_id,
                        'translation': 'บรรทัดหนึ่ง\nบรรทัดสอง\nบรรทัดสาม',
                    })

                    pages, _ = studio.load(key)
                    pg = pages[0]
                    b_big = next(b for b in pg.bubbles if b.id == big_id)
                    b_3l = next(b for b in pg.bubbles if b.id == three_id)

                    self.assertAlmostEqual(b_big.text_layer['font_size'], 89.0, delta=0.5)
                    self.assertAlmostEqual(b_3l.text_layer['font_size'], 46.0, delta=0.5)
                    self.assertEqual(b_3l.text_layer['text'].count('\n'), 2)
                    # Backend expanded editor_box vertically around original center cy=270 when 3 lines grew taller than 60px
                    ed3 = b_3l.text_layer['editor_box']
                    self.assertGreater(ed3[3] - ed3[1], 100.0)
                    self.assertAlmostEqual((ed3[1] + ed3[3]) * 0.5, 270.0, delta=1.5)

                    # Verify prepare_job preserves exact 89px and 46px + exact centers + 3 lines
                    job = pe.prepare_job(root / 'stage', studio._page_original_image(pg), pg, include_text=True)
                    t_big = next(t for t in job['texts'] if t['id'] == big_id)
                    t_3l = next(t for t in job['texts'] if t['id'] == three_id)
                    self.assertAlmostEqual(t_big['font_size'], 89.0, delta=0.5)
                    self.assertAlmostEqual(t_3l['font_size'], 46.0, delta=0.5)
                    self.assertEqual(t_3l['text'].count('\n'), 2)
                    self.assertEqual(t_big['center'], [140.0, 90.0])

                    # Simulate round-trip PSD write and verify via psd-tools + psd_import re-import
                    _simulate_psd_roundtrip_writer(job)
                    out_psd = PSDImage.open(job['output'])
                    self.assertAlmostEqual(psd_import._extract_psd_dpi(out_psd), float(dpi), delta=0.5)
                    reimp = psd_import.import_psd_file(Path(job['output']), root / 'reimp')
                    rb_big = next(b for b in reimp.bubbles if '89px' in b.translation)
                    rb_3l = next(b for b in reimp.bubbles if 'บรรทัดสาม' in b.translation)
                    self.assertAlmostEqual(rb_big.text_layer['font_size'], 89.0, delta=1.0)
                    self.assertAlmostEqual(rb_3l.text_layer['font_size'], 46.0, delta=1.0)
                    self.assertEqual(rb_3l.translation.count('\n'), 2)

    def test_8_version_5_0_0_and_ui_box_expansion_wired(self):
        import app_version
        self.assertEqual(app_version.APP_VERSION, '5.0.0')
        html = (Path(__file__).resolve().parents[1] / 'web' / 'index.html').read_text(encoding='utf-8')
        self.assertIn('Manhwa OCR Editor 5.0', html)
        self.assertIn('v5.0', html)
        js = (Path(__file__).resolve().parents[1] / 'web' / 'studio.js').read_text(encoding='utf-8')
        self.assertIn('function expandBoxToFitActualText(', js)
        self.assertIn('expandBoxToFitActualText(item);', js)
        self.assertIn('expandBoxToFitActualText(b);', js)


if __name__ == '__main__':
    unittest.main()
