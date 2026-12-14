"""Read-only PSD importer for Manhwa OCR Editor 5.0 (PSD Round-Trip).

Reads customer `.psd` files without ever modifying them on disk:
1. Clean image (`clean`): finds the `inpaint` layer (case-insensitive); falls back
   to compositing visible non-TypeLayer image layers.
2. Original image (`original`): finds the original image layer below `inpaint`
   (including hidden layers `visible == False`, such as `Background`); falls back
   to the clean image only when no other image layer exists.
3. Editable Text Layers: extracts all visible `TypeLayer`s with text, bbox,
   scaled canvas-pixel font size (`EngineData.FontSize * transform scale`, plus
   document DPI metadata for 1:1 round-trip across 72/96/150/300 DPI), font name,
   fill color, ParagraphRun justification, rotation angle, and Layer Styles
   (`Stroke` / `GradientOverlay` / `ColorOverlay` / `OuterGlow`).
"""
from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path
from typing import Any

from PIL import Image

import manhwa_ocr as core
from text_layout import (
    CHARACTER_STYLE,
    FONT_NAME,
    FONT_POSTSCRIPT,
    all_font_choices,
    bubble_shape_for_frame,
    needs_thai_rewrap,
    normalize_font_choice,
    resolve_font,
    smart_thai_wrap,
    validate_layer,
)
from text_style_sampler import effects, normalize_color_spans, remap_color_spans

COMPONENT_VERSION = '5.0'

_THAI_RE = re.compile(r'[\u0e00-\u0e7f]')
_CJK_HANGUL_RE = re.compile(r'[\uac00-\ud7af\u3040-\u30ff\u4e00-\u9fff]')
_STUDIO_LAYER_NAME_RE = re.compile(r'^TEXT\s+\d+\s*-')

_JUSTIFICATION_MAP = {
    0: 'left',
    1: 'right',
    2: 'center',
    3: 'left',
    4: 'right',
    5: 'center',
    6: 'center',
}

_STROKE_POS_MAP = {
    b'OutF': 'outside',
    b'CtrF': 'center',
    b'InsF': 'inside',
    'OutF': 'outside',
    'CtrF': 'center',
    'InsF': 'inside',
}

_BLEND_MODE_MAP = {
    b'Nrml': 'normal',
    b'Mltp': 'multiply',
    b'Scrn': 'screen',
    b'Ovrl': 'overlay',
    b'LnrD': 'linear_dodge',
    b'Lddg': 'linear_dodge',
    b'linearDodge': 'linear_dodge',
    'Nrml': 'normal',
    'Mltp': 'multiply',
    'Scrn': 'screen',
    'Ovrl': 'overlay',
    'LnrD': 'linear_dodge',
    'Lddg': 'linear_dodge',
    'linearDodge': 'linear_dodge',
}

_GRADIENT_STYLE_MAP = {
    b'Lnr ': 'linear',
    b'Rdl ': 'radial',
    b'Rflc': 'reflected',
    'Lnr ': 'linear',
    'Rdl ': 'radial',
    'Rflc': 'reflected',
}


def _open_psd(psd_path: Path):
    try:
        from psd_tools import PSDImage
    except ImportError as exc:
        raise RuntimeError(
            'ยังไม่ได้ติดตั้ง psd-tools ใน .venv กรุณารัน: '
            '.venv\\Scripts\\python.exe -m pip install psd-tools'
        ) from exc
    return PSDImage.open(str(psd_path))


def _slug(value: str) -> str:
    return re.sub(r'[^a-z0-9]+', '', str(value or '').strip().lower())


def _match_installed_font(raw_font_name: str) -> tuple[str, str, bool]:
    """Match a PSD PostScript/family font name to an installed Studio font.

    Returns `(choice, postscript, matched_exact)`.
    """
    raw = str(raw_font_name or '').strip()
    if not raw:
        return FONT_NAME, FONT_POSTSCRIPT, False

    choices = all_font_choices()
    # 1. Try direct normalize_font_choice + resolve_font
    try:
        canon = normalize_font_choice(raw)
        if canon in choices:
            info = resolve_font(canon)
            return info.choice, info.postscript, True
    except Exception:
        pass

    # 2. Match against all installed choices by PostScript name, choice name, or slug
    raw_cf = raw.casefold()
    raw_slug = _slug(raw)
    for choice in choices:
        try:
            info = resolve_font(choice)
        except Exception:
            continue
        ps = info.postscript or ''
        if (
            choice.casefold() == raw_cf
            or ps.casefold() == raw_cf
            or (raw_slug and (_slug(choice) == raw_slug or _slug(ps) == raw_slug))
        ):
            return info.choice, info.postscript, True

    return FONT_NAME, FONT_POSTSCRIPT, False


_INPAINT_LAYER_NAMES = frozenset({'inpaint', 'inpainted'})
_ORIGINAL_PREFERRED_NAMES = frozenset({
    'original image',
    'background',
    'original',
    'ต้นฉบับ',
    'raw',
    'orig',
    'layer 0',
})


def is_inpaint_layer_name(name: Any) -> bool:
    """Return True if a PSD layer name represents a clean/inpaint layer (`inpaint` or `Inpainted`)."""
    return str(name or '').strip().casefold() in _INPAINT_LAYER_NAMES


def _is_image_layer(layer) -> bool:
    if layer.is_group():
        return False
    kind = getattr(layer, 'kind', '')
    return kind not in ('type', 'adjustment')


def _render_layer_rgba(layer, width: int, height: int) -> Image.Image | None:
    """Render a single PSD layer onto a full-canvas transparent RGBA image, ignoring visibility."""
    try:
        pil = layer.topil()
    except Exception:
        pil = None
    if pil is None or pil.width <= 0 or pil.height <= 0:
        return None
    rgba = pil.convert('RGBA')
    opacity = int(getattr(layer, 'opacity', 255))
    if 0 <= opacity < 255:
        alpha = rgba.getchannel('A').point(lambda v: int(round(v * (opacity / 255.0))))
        rgba.putalpha(alpha)

    canvas = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    left = int(getattr(layer, 'left', 0))
    top = int(getattr(layer, 'top', 0))

    # Clip cleanly if layer extends outside canvas bounds
    src_x0 = max(0, -left)
    src_y0 = max(0, -top)
    dst_x0 = max(0, left)
    dst_y0 = max(0, top)
    copy_w = min(rgba.width - src_x0, width - dst_x0)
    copy_h = min(rgba.height - src_y0, height - dst_y0)
    if copy_w <= 0 or copy_h <= 0:
        return canvas
    crop = rgba.crop((src_x0, src_y0, src_x0 + copy_w, src_y0 + copy_h))
    canvas.paste(crop, (dst_x0, dst_y0), crop)
    return canvas


def _composite_layers_rgb(layers: list, width: int, height: int, base_rgb: Image.Image | None = None) -> Image.Image:
    canvas = base_rgb.convert('RGBA') if base_rgb is not None else Image.new('RGBA', (width, height), (255, 255, 255, 255))
    for layer in layers:
        rendered = _render_layer_rgba(layer, width, height)
        if rendered is not None:
            canvas = Image.alpha_composite(canvas, rendered)
    return canvas.convert('RGB')


def _extract_images(psd) -> tuple[Image.Image, Image.Image, str]:
    """Extract `(original_rgb, clean_rgb, inpaint_layer_name)` from an opened PSDImage.

    Consolidates any `inpaint` and/or `Inpainted` layers (case-insensitive) in bottom-to-top
    stack order over the original base image into a single unified `clean_rgb` image.
    """
    width, height = int(psd.width), int(psd.height)
    if width <= 0 or height <= 0:
        raise ValueError('ขนาดภาพในไฟล์ PSD ไม่ถูกต้อง')

    leaf_layers = [layer for layer in psd.descendants() if not layer.is_group()]
    image_layers = [(idx, layer) for idx, layer in enumerate(leaf_layers) if _is_image_layer(layer)]

    # 1. Locate ALL `inpaint` / `Inpainted` layers (case-insensitive, bottom-to-top order)
    inpaint_matches = [
        (idx, layer) for idx, layer in image_layers
        if is_inpaint_layer_name(getattr(layer, 'name', ''))
    ]
    inpaint_ids = {id(layer) for _, layer in inpaint_matches}
    if inpaint_matches:
        if len(inpaint_matches) == 1 and str(getattr(inpaint_matches[0][1], 'name', '') or '').strip().casefold() == 'inpaint':
            inpaint_layer_name = str(inpaint_matches[0][1].name)
        else:
            # Normalize `Inpainted` or merged `inpaint` + `Inpainted` to canonical `'inpaint'`
            inpaint_layer_name = 'inpaint'
    else:
        inpaint_layer_name = ''

    # 2. Locate original layer (explicitly includes hidden layers `visible == False`)
    non_inpaint = [
        (idx, layer) for idx, layer in image_layers
        if id(layer) not in inpaint_ids and getattr(layer, 'width', 0) > 0 and getattr(layer, 'height', 0) > 0
    ]

    original_im: Image.Image | None = None
    if inpaint_matches:
        lowest_inpaint_idx = inpaint_matches[0][0]
        below = [(idx, layer) for idx, layer in non_inpaint if idx < lowest_inpaint_idx]
        pool = below if below else non_inpaint
        if pool:
            hidden_pool = [(idx, layer) for idx, layer in pool if not layer.visible or not layer.is_visible()]
            chosen_pool = hidden_pool if hidden_pool else pool
            chosen = next(
                (layer for _, layer in chosen_pool if str(layer.name or '').strip().casefold() in _ORIGINAL_PREFERRED_NAMES),
                chosen_pool[0][1],
            )
            rendered_orig = _render_layer_rgba(chosen, width, height)
            if rendered_orig is not None:
                white = Image.new('RGBA', (width, height), (255, 255, 255, 255))
                original_im = Image.alpha_composite(white, rendered_orig).convert('RGB')
    else:
        # No `inpaint`/`Inpainted` layer: still check if there's a hidden bottom original layer
        hidden_imgs = [(idx, layer) for idx, layer in non_inpaint if not layer.visible or not layer.is_visible()]
        if hidden_imgs:
            chosen_hidden = next(
                (layer for _, layer in hidden_imgs if str(layer.name or '').strip().casefold() in _ORIGINAL_PREFERRED_NAMES),
                hidden_imgs[0][1],
            )
            rendered_orig = _render_layer_rgba(chosen_hidden, width, height)
            if rendered_orig is not None:
                white = Image.new('RGBA', (width, height), (255, 255, 255, 255))
                original_im = Image.alpha_composite(white, rendered_orig).convert('RGB')

    # 3. Extract unified clean image by compositing all matched inpaint/Inpainted layers in bottom-to-top order
    if inpaint_matches:
        visible_matches = [layer for _, layer in inpaint_matches if layer.is_visible()]
        layers_to_merge = visible_matches if visible_matches else [layer for _, layer in inpaint_matches]
        base = original_im.convert('RGBA') if original_im is not None else Image.new('RGBA', (width, height), (255, 255, 255, 255))
        merged_any = False
        for lyr in layers_to_merge:
            rendered = _render_layer_rgba(lyr, width, height)
            if rendered is not None:
                base = Image.alpha_composite(base, rendered)
                merged_any = True
        if merged_any:
            clean_im = base.convert('RGB')
        elif original_im is not None:
            clean_im = original_im.copy()
        else:
            clean_im = Image.new('RGB', (width, height), (255, 255, 255))
    else:
        visible_imgs = [layer for _, layer in image_layers if layer.is_visible()]
        if visible_imgs:
            clean_im = _composite_layers_rgb(visible_imgs, width, height)
        elif original_im is not None:
            clean_im = original_im.copy()
        else:
            try:
                comp = psd.composite()
                clean_im = comp.convert('RGB') if comp is not None else Image.new('RGB', (width, height), (255, 255, 255))
            except Exception:
                clean_im = Image.new('RGB', (width, height), (255, 255, 255))

    # 4. Fallback for original when no separate original layer existed
    if original_im is None:
        original_im = clean_im.copy()

    return original_im, clean_im, inpaint_layer_name


def _descriptor_value(desc: Any, keys: tuple, default=None):
    if desc is None:
        return default
    for k in keys:
        try:
            if k in desc:
                val = desc[k]
                return getattr(val, 'value', val)
        except Exception:
            continue
    return default


def _descriptor_rgb(color_desc: Any, fallback: list[int] | None = None) -> list[int]:
    if fallback is None:
        fallback = [0, 0, 0]
    if color_desc is None:
        return list(fallback)
    r = _descriptor_value(color_desc, (b'Rd  ', 'Rd  ', 'Red'))
    g = _descriptor_value(color_desc, (b'Grn ', 'Grn ', 'Green'))
    b = _descriptor_value(color_desc, (b'Bl  ', 'Bl  ', 'Blue'))
    if r is not None and g is not None and b is not None:
        return [
            max(0, min(255, int(round(float(r))))),
            max(0, min(255, int(round(float(g))))),
            max(0, min(255, int(round(float(b))))),
        ]
    gray = _descriptor_value(color_desc, (b'Gry ', 'Gry ', 'Gray'))
    if gray is not None:
        # Photoshop Gray is 0..100 ink percentage (0=white, 100=black)
        v = max(0, min(255, int(round((1.0 - float(gray) / 100.0) * 255.0))))
        return [v, v, v]
    return list(fallback)


def _unwrap(val: Any) -> Any:
    return getattr(val, 'value', val)


def _is_map(obj: Any) -> bool:
    return obj is not None and hasattr(obj, 'get') and hasattr(obj, '__getitem__')


def _is_seq(obj: Any) -> bool:
    return (
        obj is not None
        and not isinstance(obj, (str, bytes))
        and not hasattr(obj, 'get')
        and hasattr(obj, '__len__')
        and hasattr(obj, '__getitem__')
    )


def _extract_fill_color(style_data: Any) -> list[int]:
    fill = style_data.get('FillColor') if _is_map(style_data) else None
    if not _is_map(fill):
        return [0, 0, 0]
    ctype = int(fill.get('Type', 1) or 1)
    vals = fill.get('Values')
    if not vals:
        return [0, 0, 0]
    nums = [float(v) for v in vals]
    if ctype == 1:
        if len(nums) >= 4:
            r, g, b = nums[1], nums[2], nums[3]
        elif len(nums) == 3:
            r, g, b = nums[0], nums[1], nums[2]
        else:
            return [0, 0, 0]
        return [
            max(0, min(255, int(round(r * 255.0)))),
            max(0, min(255, int(round(g * 255.0)))),
            max(0, min(255, int(round(b * 255.0)))),
        ]
    if ctype == 0:
        g = nums[1] if len(nums) >= 2 else nums[0]
        v = max(0, min(255, int(round(g * 255.0))))
        return [v, v, v]
    if ctype == 2 and len(nums) >= 5:
        _, c, m, y, k = nums[:5]
        r = (1.0 - c) * (1.0 - k)
        g = (1.0 - m) * (1.0 - k)
        b = (1.0 - y) * (1.0 - k)
        return [
            max(0, min(255, int(round(r * 255.0)))),
            max(0, min(255, int(round(g * 255.0)))),
            max(0, min(255, int(round(b * 255.0)))),
        ]
    return [0, 0, 0]


def _extract_layer_effects(layer) -> tuple[dict, bool]:
    """Extract normalized Studio 4.0 stroke/gradient style dict and `has_any` flag."""
    raw_style: dict[str, Any] = {}
    has_any = False
    try:
        if not layer.has_effects():
            return effects({}), False
        effs = layer.effects
        if not getattr(effs, 'enabled', True):
            return effects({}), False
    except Exception:
        return effects({}), False

    for eff in effs:
        try:
            if not eff.enabled:
                continue
        except Exception:
            continue
        ename = getattr(eff, 'name', '')
        if ename == 'Stroke':
            pos_raw = getattr(eff, 'position', b'OutF')
            blend_raw = getattr(eff, 'blend_mode', b'Nrml')
            raw_style['stroke'] = {
                'enabled': True,
                'color': _descriptor_rgb(getattr(eff, 'color', None), [255, 255, 255]),
                'size': max(1, min(20, int(round(float(getattr(eff, 'size', 3) or 3))))),
                'position': _STROKE_POS_MAP.get(pos_raw, 'outside'),
                'opacity': max(0, min(100, int(round(float(getattr(eff, 'opacity', 100) or 100))))),
                'blend_mode': _BLEND_MODE_MAP.get(blend_raw, 'normal'),
            }
            has_any = True
        elif ename == 'GradientOverlay':
            grad_desc = getattr(eff, 'gradient', None)
            stops = []
            if grad_desc is not None:
                clrs = _descriptor_value(grad_desc, (b'Clrs', 'Clrs'), [])
                if clrs:
                    for stop_desc in clrs:
                        rgb = _descriptor_rgb(_descriptor_value(stop_desc, (b'Clr ', 'Clr ')), [255, 255, 255])
                        loc = float(_descriptor_value(stop_desc, (b'Lctn', 'Lctn'), 0) or 0)
                        pos = round(max(0.0, min(100.0, (loc / 4096.0) * 100.0)), 2)
                        stops.append({'pos': pos, 'color': rgb})
            stops.sort(key=lambda s: float(s['pos']))
            start_col = stops[0]['color'] if stops else [255, 255, 255]
            end_col = stops[-1]['color'] if len(stops) >= 2 else [200, 200, 200]
            scale_val = float(getattr(eff, 'scale', 100.0) or 100.0)
            if 0.0 < scale_val <= 1.5:
                scale_val *= 100.0
            style_raw = getattr(eff, 'type', b'Lnr ')
            blend_raw = getattr(eff, 'blend_mode', b'Nrml')
            raw_style['gradient'] = {
                'enabled': True,
                'start_color': start_col,
                'end_color': end_col,
                'stops': stops,
                'angle': float(getattr(eff, 'angle', 90.0) or 0.0),
                'scale': max(10.0, min(150.0, scale_val)),
                'opacity': max(0, min(100, int(round(float(getattr(eff, 'opacity', 100.0) or 100.0))))),
                'reverse': bool(getattr(eff, 'reversed', False)),
                'style': _GRADIENT_STYLE_MAP.get(style_raw, 'linear'),
                'blend_mode': _BLEND_MODE_MAP.get(blend_raw, 'normal'),
                'align_with_layer': bool(getattr(eff, 'aligned', True)),
            }
            has_any = True
        elif ename in ('ColorOverlay', 'SolidFill'):
            blend_raw = getattr(eff, 'blend_mode', b'Nrml')
            rgb = _descriptor_rgb(getattr(eff, 'color', None), [239, 68, 68])
            raw_style['color_overlay'] = {
                'enabled': True,
                'color': '#' + ''.join(f'{c:02x}' for c in rgb),
                'blend_mode': _BLEND_MODE_MAP.get(blend_raw, 'normal'),
                'opacity': max(0, min(100, int(round(float(getattr(eff, 'opacity', 100.0) or 0.0))))),
            }
            has_any = True
        elif ename == 'OuterGlow':
            blend_raw = getattr(eff, 'blend_mode', b'Scrn')
            rgb = _descriptor_rgb(getattr(eff, 'color', None), [255, 255, 255])
            choke_val = getattr(eff, 'choke', None)
            if choke_val is None:
                choke_val = _descriptor_value(getattr(eff, 'descriptor', None), (b'Ckmt', 'Ckmt'), 10)
            size_val = getattr(eff, 'size', None)
            if size_val is None:
                size_val = _descriptor_value(getattr(eff, 'descriptor', None), (b'blur', 'blur'), 12)
            raw_style['outer_glow'] = {
                'enabled': True,
                'color': '#' + ''.join(f'{c:02x}' for c in rgb),
                'blend_mode': _BLEND_MODE_MAP.get(blend_raw, 'screen'),
                'opacity': max(0, min(100, int(round(float(getattr(eff, 'opacity', 75.0) or 0.0))))),
                'spread': max(0, min(100, int(round(float(choke_val or 0.0))))),
                'size': max(0, min(250, int(round(float(size_val or 0.0))))),
            }
            has_any = True

    return effects(raw_style), has_any


def _font_name_from_set(resource_dict: Any, font_idx: int) -> str:
    font_set = resource_dict.get('FontSet') if _is_map(resource_dict) else None
    if _is_seq(font_set) and 0 <= font_idx < len(font_set):
        entry = font_set[font_idx]
        if _is_map(entry):
            return str(_unwrap(entry.get('Name', '')) or '').strip()
    return ''


def _dominant_style_sheet(engine_dict: Any, resource_dict: Any) -> Any:
    style_run = engine_dict.get('StyleRun') if _is_map(engine_dict) else None
    if _is_map(style_run):
        run_array = style_run.get('RunArray') or []
        run_lengths = style_run.get('RunLengthArray') or []
        if _is_seq(run_array) and len(run_array):
            if _is_seq(run_lengths) and len(run_lengths) == len(run_array):
                # Aggregate total length by (Font, FontSize, FillColor) so split base runs
                # (e.g., before + after a long styled word) win over a single styled run.
                totals: dict[tuple, int] = {}
                rep_ss: dict[tuple, Any] = {}
                for run_entry, raw_len in zip(run_array, run_lengths):
                    rlen = max(0, int(raw_len or 0))
                    sheet = run_entry.get('StyleSheet') if _is_map(run_entry) else None
                    ss = sheet.get('StyleSheetData') if _is_map(sheet) else None
                    if not (_is_map(ss) and len(ss)):
                        continue
                    f_idx = int(_unwrap(ss.get('Font', 0)) or 0)
                    f_sz = round(float(_unwrap(ss.get('FontSize', 24.0)) or 24.0), 2)
                    f_col = tuple(_extract_fill_color(ss)) if 'FillColor' in ss else (0, 0, 0)
                    key = (f_idx, f_sz, f_col)
                    totals[key] = totals.get(key, 0) + rlen
                    if key not in rep_ss:
                        rep_ss[key] = ss
                if totals:
                    best_key = max(totals, key=lambda k: totals[k])
                    return rep_ss[best_key]
            run_entry = run_array[0]
            sheet = run_entry.get('StyleSheet') if _is_map(run_entry) else None
            ss = sheet.get('StyleSheetData') if _is_map(sheet) else None
            if _is_map(ss) and len(ss):
                return ss
    sheet_set = resource_dict.get('StyleSheetSet') if _is_map(resource_dict) else None
    if _is_seq(sheet_set) and len(sheet_set):
        first = sheet_set[0]
        ss = first.get('StyleSheetData') if _is_map(first) else None
        if _is_map(ss):
            return ss
    return {}


def _extract_color_spans(
    engine_dict: Any,
    resource_dict: Any,
    raw_text: str,
    cleaned_text: str,
    base_color: list[int],
    base_font_size: float | None = None,
    base_font_choice: str | None = None,
    scale_y: float = 1.0,
) -> list[dict]:
    """Extract per-range inline styles (`color`, `size`, `font`) from PSD EngineData `StyleRun`."""
    if not cleaned_text or not _is_map(engine_dict):
        return []
    style_run = engine_dict.get('StyleRun')
    if not _is_map(style_run):
        return []
    run_array = style_run.get('RunArray') or []
    run_lengths = style_run.get('RunLengthArray') or []
    if not (_is_seq(run_array) and _is_seq(run_lengths) and len(run_array) > 1 and len(run_array) == len(run_lengths)):
        return []

    norm_raw = str(raw_text or '').replace('\r\n', '\n').replace('\r', '\n').replace('\x03', '\n')
    lead_idx = norm_raw.find(cleaned_text)
    if lead_idx < 0:
        lead_idx = len(norm_raw) - len(norm_raw.lstrip('\n').lstrip())
    base_rgb = [int(c) for c in (base_color or [0, 0, 0])[:3]]
    base_sz = float(base_font_size) if (base_font_size is not None and math.isfinite(float(base_font_size))) else None
    base_fc = str(base_font_choice or '').strip() or None
    sy = float(scale_y) if (scale_y and math.isfinite(float(scale_y)) and float(scale_y) > 1e-4) else 1.0

    # Map UTF-16 code-unit offsets (PSD RunLengthArray units) to Python str char indices.
    u16_to_py = {}
    u16_acc = 0
    for py_i, ch in enumerate(norm_raw):
        u16_to_py[u16_acc] = py_i
        u16_acc += 2 if ord(ch) > 0xFFFF else 1
    u16_to_py[u16_acc] = len(norm_raw)

    def _to_py(u16_pos: int) -> int:
        if u16_pos <= 0:
            return 0
        if u16_pos >= u16_acc:
            return len(norm_raw)
        if u16_pos in u16_to_py:
            return u16_to_py[u16_pos]
        return u16_to_py.get(u16_pos - 1, min(len(norm_raw), u16_pos))

    font_match_cache: dict[str, tuple[str, str, bool]] = {}
    spans = []
    pos = 0
    clen = len(cleaned_text)
    for run_entry, raw_len in zip(run_array, run_lengths):
        rlen = int(raw_len or 0)
        if rlen <= 0:
            continue
        sheet = run_entry.get('StyleSheet') if _is_map(run_entry) else None
        ss = sheet.get('StyleSheetData') if _is_map(sheet) else None
        span_props: dict[str, Any] = {}
        if _is_map(ss):
            if 'FillColor' in ss:
                run_rgb = _extract_fill_color(ss)
                if run_rgb != base_rgb:
                    span_props['color'] = '#' + ''.join(f'{c:02x}' for c in run_rgb)
            if base_sz is not None and 'FontSize' in ss:
                try:
                    raw_run_fs = float(_unwrap(ss.get('FontSize')) or 0.0)
                except (TypeError, ValueError):
                    raw_run_fs = 0.0
                if raw_run_fs > 0.0:
                    run_sz = round(max(6.0, min(1000.0, raw_run_fs * sy)), 2)
                    if abs(run_sz - base_sz) >= 0.45:
                        span_props['size'] = int(round(run_sz)) if abs(run_sz - round(run_sz)) < 0.05 else run_sz
            if base_fc is not None and 'Font' in ss:
                try:
                    run_f_idx = int(_unwrap(ss.get('Font')) or 0)
                except (TypeError, ValueError):
                    run_f_idx = -1
                if run_f_idx >= 0:
                    run_raw_font = _font_name_from_set(resource_dict, run_f_idx)
                    if run_raw_font:
                        cached = font_match_cache.get(run_raw_font)
                        if cached is None:
                            cached = _match_installed_font(run_raw_font)
                            font_match_cache[run_raw_font] = cached
                        run_choice, _run_ps, matched_run = cached
                        if matched_run and run_choice != base_fc:
                            span_props['font'] = run_choice
        if span_props:
            py_s = _to_py(pos)
            py_e = _to_py(pos + rlen)
            s_i = max(0, min(clen, py_s - lead_idx))
            e_i = max(0, min(clen, py_e - lead_idx))
            if e_i > s_i:
                spans.append({'start': s_i, 'end': e_i, **span_props})
        pos += rlen
    return normalize_color_spans(spans, clen)


def _extract_alignment(engine_dict: Any) -> str:
    para_run = engine_dict.get('ParagraphRun') if _is_map(engine_dict) else None
    if _is_map(para_run):
        run_array = para_run.get('RunArray') or []
        if _is_seq(run_array) and len(run_array):
            first = run_array[0]
            sheet = first.get('ParagraphSheet') if _is_map(first) else None
            props = sheet.get('Properties') if _is_map(sheet) else None
            if _is_map(props) and 'Justification' in props:
                return _JUSTIFICATION_MAP.get(int(props['Justification']), 'center')
    return 'center'


def _compute_text_geometry(
    bbox: tuple[int, int, int, int],
    transform: tuple[float, ...],
    text: str,
    font_size: float,
    angle_deg: float,
    width: int,
    height: int,
) -> tuple[list[int], list[float], list[float], list[float]]:
    """Return `(bubble_box_int, box_aabb, editor_box, text_size)` guaranteed to pass `validate_layer`."""
    l, t, r, b_y = [float(v) for v in bbox]
    lines = [ln for ln in text.split('\n') if ln.strip()] or [text]
    max_chars = max(len(ln) for ln in lines)

    if r <= l or b_y <= t:
        tx = float(transform[4]) if len(transform) >= 6 else width * 0.5
        ty = float(transform[5]) if len(transform) >= 6 else height * 0.5
        est_w = max(24.0, font_size * max(2.0, max_chars * 0.62))
        est_h = max(20.0, font_size * 1.25 * len(lines))
        l, t, r, b_y = tx - est_w * 0.5, ty - est_h * 0.5, tx + est_w * 0.5, ty + est_h * 0.5

    bw = max(12.0, r - l)
    bh = max(12.0, b_y - t)
    cx = (l + r) * 0.5
    cy = (t + b_y) * 0.5

    if abs(angle_deg) < 0.05:
        tw, th = round(bw, 2), round(bh, 2)
        box_aabb = [round(cx - tw * 0.5, 2), round(cy - th * 0.5, 2), round(cx + tw * 0.5, 2), round(cy + th * 0.5, 2)]
        editor_box = list(box_aabb)
        text_size = [tw, th]
    else:
        rad = math.radians(angle_deg)
        cs, sn = abs(math.cos(rad)), abs(math.sin(rad))
        denom = cs * cs - sn * sn
        uw = uh = 0.0
        if abs(denom) > 0.15:
            cand_w = (bw * cs - bh * sn) / denom
            cand_h = (bh * cs - bw * sn) / denom
            if cand_w >= 8.0 and cand_h >= 8.0:
                uw, uh = cand_w, cand_h
        if uw < 8.0 or uh < 8.0:
            est_w = max(16.0, font_size * max(1.5, max_chars * 0.55))
            est_h = max(16.0, font_size * 1.2 * len(lines))
            cur_rw = est_w * cs + est_h * sn
            cur_rh = est_w * sn + est_h * cs
            scale = min(bw / max(1.0, cur_rw), bh / max(1.0, cur_rh))
            uw = max(8.0, est_w * scale)
            uh = max(8.0, est_h * scale)
        uw = round(uw, 2)
        uh = round(uh, 2)
        rw = uw * cs + uh * sn
        rh = uw * sn + uh * cs
        box_aabb = [
            round(cx - rw * 0.5, 4),
            round(cy - rh * 0.5, 4),
            round(cx + rw * 0.5, 4),
            round(cy + rh * 0.5, 4),
        ]
        editor_box = [
            round(cx - uw * 0.5, 2),
            round(cy - uh * 0.5, 2),
            round(cx + uw * 0.5, 2),
            round(cy + uh * 0.5, 2),
        ]
        text_size = [uw, uh]

    bx0 = max(0, min(width - 8, int(math.floor(box_aabb[0]))))
    by0 = max(0, min(height - 8, int(math.floor(box_aabb[1]))))
    bx1 = max(bx0 + 8, min(width, int(math.ceil(box_aabb[2]))))
    by1 = max(by0 + 8, min(height, int(math.ceil(box_aabb[3]))))
    bubble_box = [bx0, by0, bx1, by1]
    return bubble_box, box_aabb, editor_box, text_size


def _extract_psd_dpi(psd) -> float:
    """Return document DPI from PSD ResolutionInfo (16.16 fixed-point PPI; defaults to 72.0)."""
    try:
        from psd_tools.constants import Resource
        ri = psd.image_resources.get_data(Resource.RESOLUTION_INFO)
    except Exception:
        ri = None
    if ri is None:
        return 72.0
    raw = getattr(ri, 'vertical', 0) or getattr(ri, 'horizontal', 0)
    try:
        dpi = float(raw) / 65536.0
    except Exception:
        dpi = 72.0
    if not math.isfinite(dpi) or dpi <= 1.0 or dpi > 2400.0:
        return 72.0
    return dpi


def font_size_px_to_pt(size_px: float, dpi: float = 72.0) -> float:
    """Convert canvas pixel font size (`px`) to Photoshop document points (`pt`) for a given DPI."""
    res = float(dpi) if (dpi and math.isfinite(float(dpi)) and float(dpi) > 0) else 72.0
    return float(size_px) * (72.0 / res)


def font_size_pt_to_px(size_pt: float, dpi: float = 72.0, transform_scale: float = 1.0) -> float:
    """Convert Photoshop document points (`pt`) to canvas pixels (`px`) for a given DPI and transform scale."""
    res = float(dpi) if (dpi and math.isfinite(float(dpi)) and float(dpi) > 0) else 72.0
    scale = float(transform_scale) if (transform_scale and math.isfinite(float(transform_scale)) and float(transform_scale) > 0) else 1.0
    return float(size_pt) * (res / 72.0) * scale


def _extract_paragraph_box_width(engine_dict: Any, scale_x: float = 1.0) -> float:
    """Extract paragraph BoxBounds width (if Box Text ShapeType==1) in canvas pixels."""
    if not _is_map(engine_dict):
        return 0.0
    try:
        rendered = engine_dict.get('Rendered')
        shapes = rendered.get('Shapes') if _is_map(rendered) else None
        children = shapes.get('Children') if _is_map(shapes) else None
        if not (_is_seq(children) and children):
            return 0.0
        ch0 = children[0]
        cookie = ch0.get('Cookie') if _is_map(ch0) else None
        ps = cookie.get('Photoshop') if _is_map(cookie) else None
        if not _is_map(ps):
            return 0.0
        shape_type = int(_unwrap(ps.get('ShapeType', 0)) or 0)
        if shape_type != 1:
            return 0.0
        bounds = ps.get('BoxBounds')
        if _is_seq(bounds) and len(bounds) >= 4:
            x0, x1 = float(_unwrap(bounds[1]) or 0.0), float(_unwrap(bounds[3]) or 0.0)
            w = abs(x1 - x0) * max(0.1, float(scale_x))
            return w if math.isfinite(w) and w >= 24.0 else 0.0
    except Exception:
        return 0.0
    return 0.0


def _smart_wrap_external_psd_thai(
    text: str,
    engine_dict: Any,
    bbox: tuple[int, int, int, int],
    scale_x: float,
    font_choice: str,
    font_size: float,
    page_w: int,
    *,
    layer_name: str = '',
    frame_type: str = 'normal',
) -> tuple[str, bool]:
    """Apply Thai Smart Diamond/Oval line-wrapping to external `.psd` Thai text layers
    when they are long unwrapped lines or contain obvious wrapping flaws (dangling connectors,
    split number+unit pairs, tiny orphan lines, or inverted diamond shape)."""
    if not text or not _THAI_RE.search(text):
        return text, False
    if _STUDIO_LAYER_NAME_RE.match(str(layer_name or '').strip()):
        return text, False
    has_nl = '\n' in text
    if has_nl and not needs_thai_rewrap(text, frame_type=frame_type):
        return text, False
    try:
        from windows_text import TextRenderer
        info = resolve_font(normalize_font_choice(font_choice or FONT_NAME))
        sz = max(6, min(1000, int(round(float(font_size or 24)))))
        flat_text = ' '.join(ln.strip() for ln in text.split('\n') if ln.strip()) if has_nl else text.strip()
        if not flat_text:
            return text, False
        bbox_w = max(0.0, float(bbox[2] - bbox[0])) if len(bbox) == 4 else 0.0
        para_w = _extract_paragraph_box_width(engine_dict, scale_x=scale_x)
        with TextRenderer(sz, info.path, info.family, info.weight, info.italic) as renderer:
            total_w = float(renderer.measure(flat_text)[0])
            if para_w >= 40.0:
                wrap_w = min(float(page_w) * 0.85, para_w)
            elif has_nl:
                # Re-wrap flawed multi-line external PSD text around the widest existing line / bubble span
                orig_lines = [ln.strip() for ln in text.split('\n') if ln.strip()]
                max_orig_w = max((float(renderer.measure(ln)[0]) for ln in orig_lines), default=0.0)
                base_span = max(bbox_w, max_orig_w * 1.12, sz * 6.5)
                wrap_w = min(float(page_w) * 0.82, max(base_span, total_w * 0.56))
            else:
                # Single-line external PSD text: only auto-wrap when noticeably long for a speech bubble
                comfort_w = min(float(page_w) * 0.44, max(160.0, sz * 8.2))
                if total_w <= comfort_w and (bbox_w <= 0.0 or total_w <= bbox_w * 1.05):
                    return text, False
                wrap_w = comfort_w
            if total_w <= wrap_w:
                return text, False
            lines = smart_thai_wrap(flat_text, int(round(wrap_w)), renderer, shape=bubble_shape_for_frame(frame_type))
            if not lines:
                return text, False
            wrapped = '\n'.join(lines)
            if wrapped == text:
                return text, False
            return wrapped, True
    except Exception:
        return text, False


def _extract_type_layers(psd) -> list[core.Bubble]:
    width, height = int(psd.width), int(psd.height)
    doc_dpi = _extract_psd_dpi(psd)
    type_layers = [layer for layer in psd.descendants() if layer.kind == 'type' and layer.is_visible()]
    if not type_layers:
        return []

    raw_items = []
    any_thai = False
    for layer in type_layers:
        raw_text = str(getattr(layer, 'text', '') or '')
        cleaned = raw_text.replace('\r\n', '\n').replace('\r', '\n').replace('\x03', '\n')
        cleaned = cleaned.strip('\n').strip()
        if not cleaned:
            continue
        if _THAI_RE.search(cleaned):
            any_thai = True
        raw_items.append((layer, cleaned, raw_text))

    bubbles: list[core.Bubble] = []
    for layer, text, raw_text in raw_items:
        engine_dict = getattr(layer, 'engine_dict', None) or {}
        resource_dict = getattr(layer, 'resource_dict', None) or {}
        transform = tuple(float(v) for v in (getattr(layer, 'transform', None) or (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)))
        if len(transform) < 6:
            transform = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
        xx, xy, yx, yy, tx, ty = transform[:6]
        scale_y = math.hypot(yx, yy)
        if not math.isfinite(scale_y) or scale_y <= 1e-4:
            scale_y = 1.0
        angle_deg = math.degrees(math.atan2(xy, xx))
        while angle_deg > 180.0:
            angle_deg -= 360.0
        while angle_deg <= -180.0:
            angle_deg += 360.0
        if abs(angle_deg) < 0.05:
            angle_deg = 0.0
        else:
            angle_deg = round(angle_deg, 2)

        ss = _dominant_style_sheet(engine_dict, resource_dict)
        raw_font_size = float(ss.get('FontSize', 24.0) or 24.0)
        # In PSD TySh EngineData, `FontSize * transform_scale_y` is stored in canvas-pixel units
        # (72-DPI reference space) across 72/96/150/300 DPI documents, matching Photoshop's UI
        # `size_pt = size_px * (72 / doc_dpi)` and Photopea's `UnitValue(size_px, 'px')` 1:1.
        font_size = round(max(6.0, min(1000.0, raw_font_size * scale_y)), 2)
        font_size_pt = round(font_size_px_to_pt(font_size, doc_dpi), 2)

        font_idx = int(_unwrap(ss.get('Font', 0)) or 0)
        font_set = resource_dict.get('FontSet') if _is_map(resource_dict) else None
        raw_font_name = ''
        if _is_seq(font_set) and 0 <= font_idx < len(font_set):
            entry = font_set[font_idx]
            if _is_map(entry):
                raw_font_name = str(_unwrap(entry.get('Name', '')) or '').strip()

        font_choice, font_ps, matched_font = _match_installed_font(raw_font_name)
        color = _extract_fill_color(ss)
        color_spans = _extract_color_spans(
            engine_dict,
            resource_dict,
            raw_text,
            text,
            color,
            base_font_size=font_size,
            base_font_choice=font_choice,
            scale_y=scale_y,
        )
        alignment = _extract_alignment(engine_dict)
        fx_style, has_fx = _extract_layer_effects(layer)

        bbox = tuple(int(v) for v in getattr(layer, 'bbox', (0, 0, 0, 0)))
        bubble_box, box_aabb, editor_box, text_size = _compute_text_geometry(
            bbox, transform, text, font_size, angle_deg, width, height
        )

        has_thai = bool(_THAI_RE.search(text))
        has_cjk_hangul = bool(_CJK_HANGUL_RE.search(text))
        # Editable immediately in Text mode if Thai text (or non-CJK/Hangul translated text/punctuation)
        as_editable_text = has_thai or (not has_cjk_hangul and (any_thai or True))

        layer_name_str = str(getattr(layer, 'name', '') or '')
        scale_x = math.hypot(xx, xy)
        if not math.isfinite(scale_x) or scale_x <= 1e-4:
            scale_x = 1.0
        display_text = text
        did_smart_wrap = False
        if as_editable_text and has_thai:
            display_text, did_smart_wrap = _smart_wrap_external_psd_thai(
                text,
                engine_dict,
                bbox,
                scale_x,
                font_choice,
                font_size,
                width,
                layer_name=layer_name_str,
                frame_type='normal',
            )
            if did_smart_wrap and color_spans:
                color_spans = remap_color_spans(color_spans, text, display_text)

        custom_rot = angle_deg if abs(angle_deg) >= 0.05 else None
        b = core.Bubble(
            box=bubble_box,
            text=text,
            translation=text if as_editable_text else '',
            lines=[{'box': list(bubble_box), 'text': text, 'engine': 'PSD'}],
            score=1.0,
            engine='PSD',
            frame_type='normal',
            font_choice=font_choice,
            custom_size=round(font_size) if as_editable_text else 0,
            custom_width=0,
            text_offset=[],
            custom_rotation=custom_rot if as_editable_text else None,
            manual_font=matched_font,
        )

        if as_editable_text:
            text_layer: dict[str, Any] = {
                'text': display_text,
                'wrapped': display_text,
                'translation': text.strip(),
                'box': box_aabb,
                'editor_box': editor_box,
                'text_size': text_size,
                'bubble_box': list(bubble_box),
                'bubble_quad': [],
                'font': font_ps,
                'font_choice': font_choice,
                'font_size': font_size,
                'custom_size': round(font_size),
                'custom_width': 0,
                'text_offset': [],
                'rotation': angle_deg,
                'custom_rotation': custom_rot,
                'color': color,
                'color_spans': color_spans,
                'alignment': alignment,
                'auto_leading': True,
                'manual_font': matched_font,
                'manual_newlines': bool(('\n' in text) and _STUDIO_LAYER_NAME_RE.match(layer_name_str.strip())),
                'psd_imported': True,
                'psd_font_size': font_size,
                'psd_font_size_pt': font_size_pt,
                'psd_dpi': round(doc_dpi, 2),
                'psd_layer_name': layer_name_str,
                'psd_font_name': raw_font_name,
                'stroke': fx_style['stroke'],
                'gradient': fx_style['gradient'],
                'color_overlay': fx_style['color_overlay'],
                'outer_glow': fx_style['outer_glow'],
                'motion_blur': fx_style['motion_blur'],
                'manual_effects': bool(has_fx),
            }
            for ck, cv in CHARACTER_STYLE.items():
                text_layer[ck] = cv
            validate_layer(text_layer)
            b.text_layer = text_layer

        bubbles.append(b)

    bubbles.sort(key=lambda item: (item.box[1], item.box[0]))
    return bubbles


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def import_psd_file(psd_path: str | Path, out_dir: str | Path) -> core.Page:
    """Import a single `.psd` file read-only into a Studio `Page`.

    Saves extracted `original.png` and `clean.png` inside `out_dir` and never
    modifies `psd_path`.
    """
    src = Path(psd_path).resolve()
    if not src.is_file():
        raise FileNotFoundError(f'ไม่พบไฟล์ PSD: {src}')
    if src.suffix.lower() != '.psd':
        raise ValueError(f'ไฟล์ไม่ใช่ .psd: {src.name}')

    dest_dir = Path(out_dir).resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)

    psd = _open_psd(src)
    original_im, clean_im, inpaint_layer_name = _extract_images(psd)
    bubbles = _extract_type_layers(psd)

    orig_path = dest_dir / 'original.png'
    clean_path = dest_dir / 'clean.png'
    original_im.save(orig_path, format='PNG', compress_level=1)
    clean_im.save(clean_path, format='PNG', compress_level=1)
    inpaint_hash = file_sha256(clean_path)

    return core.Page(
        path=str(orig_path),
        bubbles=bubbles,
        processed=True,
        clean_path=str(clean_path),
        source_psd_path=str(src),
        inpaint_layer_name=inpaint_layer_name,
        inpaint_base_hash=inpaint_hash,
    )


def list_psd_files(folder_path: str | Path) -> list[Path]:
    """List all `.psd` files in a folder sorted naturally."""
    folder = Path(folder_path).resolve()
    if not folder.is_dir():
        raise ValueError(f'ไม่พบโฟลเดอร์: {folder}')
    found = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == '.psd']
    found.sort(key=lambda p: core.natural_sort_key(p.name))
    return found


def import_psd_folder(folder_path: str | Path, out_root: str | Path) -> list[core.Page]:
    """Import all `.psd` files inside `folder_path` in natural sort order."""
    files = list_psd_files(folder_path)
    if not files:
        raise ValueError(f'ไม่พบไฟล์ .psd ในโฟลเดอร์: {folder_path}')
    root = Path(out_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    pages: list[core.Page] = []
    for idx, psd_file in enumerate(files):
        pages.append(import_psd_file(psd_file, root / f'psd_{idx:03d}'))
    return pages
