"""Conservative source lettering analysis. All colour distances are CIE76."""
import copy
import math
import cv2
import numpy as np
from PIL import Image, ImageOps

MAX_FONT_SIZE = 1000.0
MIN_FONT_SIZE = 6.0
MOTION_BLUR_MIN_DISTANCE = 1
MOTION_BLUR_MAX_DISTANCE = 150

DEFAULTS = {
    'stroke': {
        'enabled': False,
        'color': [255, 255, 255],
        'size': 3,
        'position': 'outside',
        'opacity': 100,
        'blend_mode': 'Normal',
    },
    'gradient': {
        'enabled': False,
        'start_color': [255, 255, 255],
        'end_color': [200, 200, 200],
        'stops': [
            {'pos': 0, 'color': '#FFFFFF'},
            {'pos': 100, 'color': '#C8C8C8'},
        ],
        'angle': 90,
        'scale': 100,
        'opacity': 100,
        'reverse': False,
        'style': 'linear',
        'blend_mode': 'normal',
        'align_with_layer': True,
    },
    'color_overlay': {
        'enabled': False,
        'color': '#ef4444',
        'blend_mode': 'normal',
        'opacity': 100,
    },
    'outer_glow': {
        'enabled': False,
        'color': '#ffffff',
        'blend_mode': 'screen',
        'opacity': 75,
        'spread': 10,
        'size': 12,
    },
    'motion_blur': {
        'enabled': False,
        'angle': 0,
        'distance': 16,
    },
}

GRADIENT_STYLES = ('linear', 'radial', 'reflected')
GRADIENT_BLEND_MODES = ('normal', 'multiply', 'screen', 'overlay')
COLOR_OVERLAY_BLEND_MODES = ('normal', 'multiply', 'screen', 'overlay')
OUTER_GLOW_BLEND_MODES = ('screen', 'normal', 'linear_dodge', 'multiply')
STROKE_POSITIONS = ('outside', 'center', 'inside')
STROKE_BLEND_MODES = {
    'normal': 'Normal',
    'multiply': 'Multiply',
    'screen': 'Screen',
    'overlay': 'Overlay',
}


def _rgb_to_hex(rgb):
    return '#' + ''.join(f'{max(0, min(255, int(round(c)))):02X}' for c in rgb[:3])


def _parse_color_rgb(val):
    if isinstance(val, (tuple, list)) and len(val) == 3 and all(
        isinstance(n, (int, float)) and not isinstance(n, bool) and 0 <= n <= 255 for n in val
    ):
        return [int(round(n)) for n in val]
    if isinstance(val, str):
        s = val.strip().lstrip('#')
        if len(s) == 3:
            s = ''.join(ch * 2 for ch in s)
        if len(s) == 6:
            try:
                return [int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)]
            except ValueError:
                return None
    return None


def _clean_span_size(val):
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    fv = float(val)
    if not np.isfinite(fv):
        return None
    clamped = max(MIN_FONT_SIZE, min(MAX_FONT_SIZE, fv))
    if abs(clamped - round(clamped)) < 1e-6:
        return int(round(clamped))
    return round(clamped, 2)


def _clean_span_font(val):
    if not isinstance(val, str):
        return None
    s = val.strip()
    return s if s else None


def normalize_color_spans(raw_spans, text_len=None):
    """Normalize inline style spans to sorted, non-overlapping, merged dicts.

    Each span stores `{start, end}` plus any subset of:
    - `color`: `'#rrggbb'`
    - `size`: float/int canvas-pixel font size (`6..1000`)
    - `font`: Studio font choice name (`str`)

    100% backward-compatible with legacy color-only `color_spans`.
    Later spans overlay only the properties they specify onto overlapping ranges,
    so independent color/size/font edits on overlapping words compose cleanly.
    """
    if not isinstance(raw_spans, (list, tuple)) or not raw_spans:
        return []
    limit = int(text_len) if (text_len is not None and isinstance(text_len, (int, float)) and not isinstance(text_len, bool)) else None
    if limit is not None and limit <= 0:
        return []

    parsed = []
    pts_set = set()
    for item in raw_spans:
        if not isinstance(item, dict):
            continue
        st = item.get('start')
        en = item.get('end')
        if isinstance(st, bool) or isinstance(en, bool) or not isinstance(st, (int, float)) or not isinstance(en, (int, float)):
            continue
        s_i = int(round(float(st)))
        e_i = int(round(float(en)))
        if limit is not None:
            s_i = max(0, min(limit, s_i))
            e_i = max(0, min(limit, e_i))
        else:
            s_i = max(0, s_i)
            e_i = max(0, e_i)
        if e_i <= s_i:
            continue
        props = {}
        if 'color' in item:
            if item['color'] is None:
                props['color'] = None
            else:
                rgb = _parse_color_rgb(item.get('color'))
                if rgb is not None:
                    props['color'] = '#' + ''.join(f'{c:02x}' for c in rgb)
        if 'size' in item:
            if item['size'] is None:
                props['size'] = None
            else:
                sz = _clean_span_size(item.get('size'))
                if sz is not None:
                    props['size'] = sz
        if 'font' in item:
            if item['font'] is None or item['font'] == '':
                props['font'] = None
            else:
                fn = _clean_span_font(item.get('font'))
                if fn is not None:
                    props['font'] = fn
        if not props:
            continue
        parsed.append((s_i, e_i, props))
        pts_set.add(s_i)
        pts_set.add(e_i)

    if not parsed or len(pts_set) < 2:
        return []

    pts = sorted(pts_set)
    merged = []
    for idx in range(len(pts) - 1):
        a, b = pts[idx], pts[idx + 1]
        if b <= a:
            continue
        acc = {}
        for s_i, e_i, props in parsed:
            if s_i <= a and e_i >= b:
                for pk, pv in props.items():
                    if pv is None:
                        acc.pop(pk, None)
                    else:
                        acc[pk] = pv
        if not acc:
            continue
        entry = {'start': a, 'end': b}
        if 'color' in acc:
            entry['color'] = acc['color']
        if 'size' in acc:
            entry['size'] = acc['size']
        if 'font' in acc:
            entry['font'] = acc['font']
        if (
            merged
            and merged[-1]['end'] == a
            and merged[-1].get('color') == entry.get('color')
            and merged[-1].get('size') == entry.get('size')
            and merged[-1].get('font') == entry.get('font')
        ):
            merged[-1]['end'] = b
        else:
            merged.append(entry)
    return merged


def _copy_span_entry(ns, ne, sp):
    entry = {'start': ns, 'end': ne}
    for k in ('color', 'size', 'font'):
        if k in sp:
            entry[k] = sp[k]
    return entry


def remap_color_spans(raw_spans, old_text, new_text):
    """Safely remap and clamp inline style spans (`color`, `size`, `font`) when text is edited or re-wrapped."""
    old_s = str(old_text or '')
    new_s = str(new_text or '')
    if not raw_spans or not new_s:
        return []
    clean = normalize_color_spans(raw_spans, len(old_s) if old_s else None)
    if not clean:
        return []
    if old_s == new_s:
        return normalize_color_spans(clean, len(new_s))

    # Fast exact non-whitespace correspondence when only line-breaks/spaces changed (e.g., auto-wrap).
    old_nonws = [idx for idx, ch in enumerate(old_s) if not ch.isspace()]
    new_nonws = [idx for idx, ch in enumerate(new_s) if not ch.isspace()]
    if old_nonws and len(old_nonws) == len(new_nonws) and ''.join(old_s[i] for i in old_nonws) == ''.join(new_s[i] for i in new_nonws):
        remapped = []
        for sp in clean:
            # Find non-ws characters inside [start, end)
            inside = [k for k, oi in enumerate(old_nonws) if sp['start'] <= oi < sp['end']]
            if not inside:
                continue
            ns = new_nonws[inside[0]]
            ne = new_nonws[inside[-1]] + 1
            remapped.append(_copy_span_entry(ns, ne, sp))
        return normalize_color_spans(remapped, len(new_s))

    # General text edit: common prefix / common suffix shift + safe clamp.
    pre = 0
    max_pre = min(len(old_s), len(new_s))
    while pre < max_pre and old_s[pre] == new_s[pre]:
        pre += 1
    suf = 0
    max_suf = min(len(old_s) - pre, len(new_s) - pre)
    while suf < max_suf and old_s[len(old_s) - 1 - suf] == new_s[len(new_s) - 1 - suf]:
        suf += 1
    old_tail = len(old_s) - suf
    delta = len(new_s) - len(old_s)

    def _map_pos(pos, is_end):
        if pos <= pre:
            return pos
        if pos >= old_tail:
            return pos + delta
        return pre if not is_end else max(pre, min(len(new_s), pre + max(0, delta)))

    adjusted = []
    for sp in clean:
        ns = _map_pos(sp['start'], False)
        ne = _map_pos(sp['end'], True)
        if ne > ns:
            adjusted.append(_copy_span_entry(ns, ne, sp))
    return normalize_color_spans(adjusted, len(new_s))


normalize_style_spans = normalize_color_spans
remap_style_spans = remap_color_spans


def _normalize_stops(raw_stops, fallback_start, fallback_end):
    cleaned = []
    if isinstance(raw_stops, (list, tuple)):
        for item in raw_stops:
            if not isinstance(item, dict):
                continue
            pos = item.get('pos')
            if isinstance(pos, bool) or not isinstance(pos, (int, float)):
                continue
            rgb = _parse_color_rgb(item.get('color'))
            if rgb is None:
                continue
            p = max(0.0, min(100.0, float(pos)))
            p_clean = int(round(p)) if abs(p - round(p)) < 1e-6 else round(p, 2)
            cleaned.append({'pos': p_clean, 'color': _rgb_to_hex(rgb)})
    if len(cleaned) < 2:
        return [
            {'pos': 0, 'color': _rgb_to_hex(fallback_start)},
            {'pos': 100, 'color': _rgb_to_hex(fallback_end)},
        ]
    cleaned.sort(key=lambda s: float(s['pos']))
    return cleaned[:24]


def _normalize_motion_blur_angle(deg):
    """Normalize Motion Blur angle to Photoshop's [-90, 90] degree convention (0°=horizontal, 90°=vertical)."""
    a = float(deg)
    while a > 90.0:
        a -= 180.0
    while a < -90.0:
        a += 180.0
    a_i = int(round(a))
    if a_i > 90:
        a_i -= 180
    elif a_i < -90:
        a_i += 180
    return a_i


def build_motion_blur_kernel(angle_deg, distance):
    """Build a normalized 1D linear directional Motion Blur box kernel matching Photoshop MtnB.

    Photoshop angle convention (in screen coordinates x-right, y-down):
      - 0°   = horizontal (dx=+1, dy=0)
      - 90°  = vertical   (dx=0, dy=-1)
      - +45° = bottom-left to top-right `/` (dx=+cos45, dy=-sin45)
      - -45° = top-left to bottom-right `\\` (dx=+cos45, dy=+sin45)
    """
    d = float(max(MOTION_BLUR_MIN_DISTANCE, min(MOTION_BLUR_MAX_DISTANCE, int(round(float(distance or 1))))))
    if d <= 1.0:
        return np.array([[1.0]], dtype=np.float32)
    ang = _normalize_motion_blur_angle(angle_deg)
    rad = math.radians(float(ang))
    ux = math.cos(rad)
    uy = -math.sin(rad)
    half_len = (d - 1.0) * 0.5
    hx = 0 if abs(ux) < 1e-6 else int(math.ceil(abs(ux) * half_len)) + 1
    hy = 0 if abs(uy) < 1e-6 else int(math.ceil(abs(uy) * half_len)) + 1
    kw = 2 * hx + 1
    kh = 2 * hy + 1
    kernel = np.zeros((kh, kw), dtype=np.float32)
    n_samples = max(int(math.ceil(d * 8.0)), 32)
    ts = np.linspace(-half_len, half_len, n_samples, dtype=np.float64)
    xs = hx + ts * ux
    ys = hy + ts * uy
    x0 = np.clip(np.floor(xs).astype(np.int32), 0, kw - 1)
    y0 = np.clip(np.floor(ys).astype(np.int32), 0, kh - 1)
    x1 = np.minimum(kw - 1, x0 + 1)
    y1 = np.minimum(kh - 1, y0 + 1)
    fx = np.clip(xs - x0, 0.0, 1.0).astype(np.float32)
    fy = np.clip(ys - y0, 0.0, 1.0).astype(np.float32)
    w = np.float32(1.0 / float(n_samples))
    np.add.at(kernel, (y0, x0), w * (1.0 - fx) * (1.0 - fy))
    if kw > 1:
        np.add.at(kernel, (y0, x1), w * fx * (1.0 - fy))
    if kh > 1:
        np.add.at(kernel, (y1, x0), w * (1.0 - fx) * fy)
    if kw > 1 and kh > 1:
        np.add.at(kernel, (y1, x1), w * fx * fy)
    total = float(kernel.sum())
    if total > 0.0:
        kernel /= np.float32(total)
    return kernel


def apply_motion_blur_rgba(tile_rgba, angle_deg=0, distance=16):
    """Apply Photoshop-parity 1D directional Motion Blur on Premultiplied RGBA with safe transparent padding.

    Expands transparent border by at least `ceil(distance) + 8` px on all four sides so blur tails
    and Thai diacritics are never clipped, and blurs in premultiplied RGBA to prevent dark edge fringes.
    """
    rgba = tile_rgba.convert('RGBA')
    dist = max(0, min(MOTION_BLUR_MAX_DISTANCE, int(round(float(distance or 0)))))
    if dist <= 0:
        return rgba
    pad = int(math.ceil(float(dist))) + 8
    padded = ImageOps.expand(rgba, border=pad, fill=(0, 0, 0, 0))
    if dist <= 1:
        return padded
    kernel = build_motion_blur_kernel(angle_deg, dist)
    arr = np.asarray(padded, dtype=np.float32)
    a = arr[:, :, 3] * (1.0 / 255.0)
    pm = np.empty_like(arr, dtype=np.float32)
    pm[:, :, 0] = arr[:, :, 0] * a
    pm[:, :, 1] = arr[:, :, 1] * a
    pm[:, :, 2] = arr[:, :, 2] * a
    pm[:, :, 3] = a
    blurred = cv2.filter2D(pm, cv2.CV_32F, kernel, borderType=cv2.BORDER_CONSTANT)
    out_a = np.clip(blurred[:, :, 3], 0.0, 1.0)
    mask = out_a > (0.25 / 255.0)
    safe_a = np.where(mask, out_a, 1.0)
    out = np.zeros_like(arr, dtype=np.uint8)
    for ch in range(3):
        out[:, :, ch] = np.where(
            mask,
            np.clip(np.round(blurred[:, :, ch] / safe_a), 0.0, 255.0),
            0.0,
        ).astype(np.uint8)
    out[:, :, 3] = np.clip(np.round(out_a * 255.0), 0, 255).astype(np.uint8)
    return Image.fromarray(out, mode='RGBA')


def effects(layer=None):
    style = copy.deepcopy(DEFAULTS)
    src = layer or {}
    # Stroke (backwards-compatible with legacy files lacking position/opacity/blend_mode)
    s_in = src.get('stroke', {})
    if isinstance(s_in, dict):
        st = style['stroke']
        st['enabled'] = s_in.get('enabled', st['enabled']) is True
        col = _parse_color_rgb(s_in.get('color'))
        if col is not None:
            st['color'] = col
        sz = s_in.get('size')
        if isinstance(sz, (int, float)) and not isinstance(sz, bool) and np.isfinite(sz):
            st['size'] = max(1, min(20, int(round(float(sz)))))
        pos = str(s_in.get('position') or '').strip().lower()
        if pos in STROKE_POSITIONS:
            st['position'] = pos
        opct = s_in.get('opacity')
        if isinstance(opct, (int, float)) and not isinstance(opct, bool) and np.isfinite(opct):
            st['opacity'] = max(0, min(100, int(round(float(opct)))))
        sbm = str(s_in.get('blend_mode') or '').strip().lower()
        if sbm in STROKE_BLEND_MODES:
            st['blend_mode'] = STROKE_BLEND_MODES[sbm]

    # Gradient Overlay (backwards-compatible with start_color/end_color + full Photoshop Classic multi-stop)
    g_in = src.get('gradient', {})
    if isinstance(g_in, dict):
        gd = style['gradient']
        gd['enabled'] = g_in.get('enabled', gd['enabled']) is True
        sc = _parse_color_rgb(g_in.get('start_color'))
        ec = _parse_color_rgb(g_in.get('end_color'))
        if sc is not None:
            gd['start_color'] = sc
        if ec is not None:
            gd['end_color'] = ec
        raw_stops = g_in.get('stops')
        if isinstance(raw_stops, (list, tuple)) and len(raw_stops) >= 2:
            gd['stops'] = _normalize_stops(raw_stops, gd['start_color'], gd['end_color'])
            gd['start_color'] = _parse_color_rgb(gd['stops'][0]['color']) or gd['start_color']
            gd['end_color'] = _parse_color_rgb(gd['stops'][-1]['color']) or gd['end_color']
        else:
            gd['stops'] = _normalize_stops(None, gd['start_color'], gd['end_color'])
        ang = g_in.get('angle')
        if isinstance(ang, (int, float)) and not isinstance(ang, bool) and np.isfinite(ang):
            a = float(ang)
            while a > 180:
                a -= 360
            while a < -180:
                a += 360
            gd['angle'] = int(round(a))
        scl = g_in.get('scale')
        if isinstance(scl, (int, float)) and not isinstance(scl, bool) and np.isfinite(scl):
            gd['scale'] = max(10, min(150, int(round(float(scl)))))
        opct = g_in.get('opacity')
        if isinstance(opct, (int, float)) and not isinstance(opct, bool) and np.isfinite(opct):
            gd['opacity'] = max(0, min(100, int(round(float(opct)))))
        if 'reverse' in g_in:
            gd['reverse'] = g_in.get('reverse') is True
        gst = str(g_in.get('style') or '').strip().lower()
        if gst in GRADIENT_STYLES:
            gd['style'] = gst
        bm = str(g_in.get('blend_mode') or '').strip().lower()
        if bm in GRADIENT_BLEND_MODES:
            gd['blend_mode'] = bm
        if 'align_with_layer' in g_in:
            gd['align_with_layer'] = g_in.get('align_with_layer') is not False

    # Color Overlay (`SoFi`)
    co_in = src.get('color_overlay', {})
    if isinstance(co_in, dict):
        co = style['color_overlay']
        co['enabled'] = co_in.get('enabled', co['enabled']) is True
        col = _parse_color_rgb(co_in.get('color'))
        if col is not None:
            co['color'] = '#' + ''.join(f'{c:02x}' for c in col)
        co_bm = str(co_in.get('blend_mode') or '').strip().lower()
        if co_bm in COLOR_OVERLAY_BLEND_MODES:
            co['blend_mode'] = co_bm
        opct = co_in.get('opacity')
        if isinstance(opct, (int, float)) and not isinstance(opct, bool) and np.isfinite(opct):
            co['opacity'] = max(0, min(100, int(round(float(opct)))))

    # Outer Glow (`OrGl`)
    og_in = src.get('outer_glow', {})
    if isinstance(og_in, dict):
        og = style['outer_glow']
        og['enabled'] = og_in.get('enabled', og['enabled']) is True
        col = _parse_color_rgb(og_in.get('color'))
        if col is not None:
            og['color'] = '#' + ''.join(f'{c:02x}' for c in col)
        og_bm = str(og_in.get('blend_mode') or '').strip().lower().replace(' ', '_')
        if og_bm in OUTER_GLOW_BLEND_MODES:
            og['blend_mode'] = og_bm
        opct = og_in.get('opacity')
        if isinstance(opct, (int, float)) and not isinstance(opct, bool) and np.isfinite(opct):
            og['opacity'] = max(0, min(100, int(round(float(opct)))))
        spr = og_in.get('spread')
        if isinstance(spr, (int, float)) and not isinstance(spr, bool) and np.isfinite(spr):
            og['spread'] = max(0, min(100, int(round(float(spr)))))
        sz = og_in.get('size')
        if isinstance(sz, (int, float)) and not isinstance(sz, bool) and np.isfinite(sz):
            og['size'] = max(0, min(250, int(round(float(sz)))))

    # Motion Blur Smart Filter (`MtnB`)
    mb_in = src.get('motion_blur', {})
    if isinstance(mb_in, dict):
        mb = style['motion_blur']
        mb['enabled'] = mb_in.get('enabled', mb['enabled']) is True
        ang = mb_in.get('angle')
        if isinstance(ang, (int, float)) and not isinstance(ang, bool) and np.isfinite(ang):
            mb['angle'] = _normalize_motion_blur_angle(ang)
        dist = mb_in.get('distance')
        if isinstance(dist, (int, float)) and not isinstance(dist, bool) and np.isfinite(dist):
            mb['distance'] = max(MOTION_BLUR_MIN_DISTANCE, min(MOTION_BLUR_MAX_DISTANCE, int(round(float(dist)))))
    return style


def sample_style(orig, cleaned, bubble, *, include_color=False):
    style = effects()
    bounds = [l['box'] for l in getattr(bubble,'lines',[]) if l.get('box')]
    x,y,r,b = [int(round(v)) for v in bubble.box]
    if x > r: x, r = r, x
    if y > b: y, b = b, y
    ix0, iy0 = max(0, min(orig.width, x)), max(0, min(orig.height, y))
    ix1, iy1 = max(0, min(orig.width, r)), max(0, min(orig.height, b))
    if ix1 - ix0 < 5 or iy1 - iy0 < 5:
        return style
    pad = 10
    box = (max(0,ix0-pad),max(0,iy0-pad),min(orig.width,ix1+pad),min(orig.height,iy1+pad))
    if box[2]-box[0]<5 or box[3]-box[1]<5:
        return style
    rgb = np.asarray(orig.crop(box).convert('RGB'))
    lab = cv2.cvtColor(rgb.astype(np.float32)/255, cv2.COLOR_RGB2LAB)
    edge = np.concatenate((lab[0],lab[-1],lab[:,0],lab[:,-1]))
    background = np.median(edge,axis=0)
    mask=None
    if cleaned is not None and cleaned is not orig:
        bg = cv2.cvtColor(np.asarray(cleaned.crop(box).convert('RGB'),np.float32)/255,cv2.COLOR_RGB2LAB)
        mask = np.linalg.norm(lab-bg,axis=2)>12
    if mask is None or (include_color and not mask.any()):
        # A page can already contain patches for other bubbles. Sample the local
        # OCR line perimeters when this particular word has no clean reference.
        if include_color and bounds:
            samples=[]
            for lx,ly,rx,by in bounds:
                x0=max(0,min(lab.shape[1],int(lx)-box[0]-2));y0=max(0,min(lab.shape[0],int(ly)-box[1]-2))
                x1=max(0,min(lab.shape[1],int(rx)-box[0]+2));y1=max(0,min(lab.shape[0],int(by)-box[1]+2))
                if x1<=x0 or y1<=y0:continue
                region=lab[y0:y1,x0:x1]
                if region.size:samples.extend((region[0],region[-1],region[:,0],region[:,-1]))
            if samples:
                local=np.concatenate(samples)
                median=np.median(local,axis=0)
                if np.mean(np.linalg.norm(local-median,axis=1)<10)>=.90:edge,background=local,median
        if np.mean(np.linalg.norm(edge-background,axis=1)<10)<.90:
            return style
        bg = np.broadcast_to(background,lab.shape)
        mask = np.linalg.norm(lab-background,axis=2)>18
    if bounds:
        allowed=np.zeros(mask.shape,np.uint8)
        for x0,y0,x1,y1 in bounds:
            cv2.rectangle(allowed,(int(x0)-box[0]-3,int(y0)-box[1]-3),
                          (int(x1)-box[0]+3,int(y1)-box[1]+3),1,-1)
        mask &= allowed.astype(bool)
    valid = np.zeros_like(mask)
    vy0 = max(0, min(mask.shape[0], y - box[1]))
    vy1 = max(0, min(mask.shape[0], b - box[1]))
    vx0 = max(0, min(mask.shape[1], x - box[0]))
    vx1 = max(0, min(mask.shape[1], r - box[0]))
    if vy1 > vy0 and vx1 > vx0:
        valid[vy0:vy1, vx0:vx1] = True
    mask &= valid
    if mask.sum()<32 or mask.mean()>.70:
        return style
    distance=cv2.distanceTransform(mask.astype(np.uint8),cv2.DIST_L2,5)
    core=distance>1.5
    if not core.any():core=mask & (distance>=distance.max()*.8)
    best=0
    for size in range(1,9):
        inside=distance>size+.4
        ring=mask & ~inside
        if inside.sum()<16 or ring.sum()<12:break
        ring_lab=np.median(lab[ring],axis=0)
        core_lab=np.median(lab[inside],axis=0)
        if min(np.linalg.norm(ring_lab-core_lab),np.linalg.norm(ring_lab-np.median(bg[ring],axis=0)))<=25:
            continue
        same=np.linalg.norm(lab-ring_lab,axis=2)<12
        coverage=same[ring].mean()
        score=coverage-same[inside].mean()
        # Reject antialiasing ramps along a plain foreground/background transition.
        base=np.median(bg[ring],axis=0)
        delta=core_lab-base
        mix=np.clip(np.dot(ring_lab-base,delta)/max(1,np.dot(delta,delta)),0,1)
        if np.linalg.norm(ring_lab-(base+mix*delta))<8 and coverage<.9:continue
        if coverage>=.60 and score>max(.48,best):
            best=score
            core=inside
            style['stroke'].update(enabled=True,color=np.median(rgb[ring],axis=0).astype(int).tolist(),size=size)
    if include_color and core.any():
        style['color']=np.median(rgb[core],axis=0).round().astype(int).tolist()
    if core.sum()<24:return style
    ys,xs=np.nonzero(core)
    strongest=18
    for coords,angle in ((-ys,90),(xs,0),(xs-ys,45),(xs+ys,135)):
        span=np.ptp(coords)
        if span<6:continue
        groups=np.minimum(2,3*(coords-coords.min())//(span+1))
        bands=[lab[core][groups==i] for i in range(3)]
        if min(map(len,bands))<6:continue
        a,m,z=[np.median(v,axis=0) for v in bands]
        delta=z-a
        length=np.linalg.norm(delta)
        if length<=strongest:continue
        t=np.dot(m-a,delta)/(length*length)
        if not .18<t<.82 or np.linalg.norm(m-a-t*delta)>max(5,.14*length):continue
        # Fit a continuous ramp; a few isolated flat colour blocks are insufficient.
        pos=(coords-coords.min())/span
        colors=lab[core]
        slope=(pos-pos.mean()) @ (colors-colors.mean(axis=0))/max(1e-8,((pos-pos.mean())**2).sum())
        residual=colors-(colors.mean(axis=0)+(pos-pos.mean())[:,None]*slope)
        if np.percentile(np.linalg.norm(residual,axis=1),85)>max(5,length*.15):continue
        ends=[np.median(rgb[core][v],axis=0).astype(int).tolist() for v in (pos<=.10,pos>=.90)]
        style['gradient'].update(
            enabled=True,
            start_color=ends[0],
            end_color=ends[1],
            stops=[{'pos': 0, 'color': _rgb_to_hex(ends[0])}, {'pos': 100, 'color': _rgb_to_hex(ends[1])}],
            angle=angle,
        )
        strongest=length
    return style


def _blend_rgb_arrays(base_rgb, top_rgb, mode):
    bmode = str(mode or 'normal').strip().lower().replace(' ', '_').replace('-', '_')
    if bmode == 'multiply':
        return (base_rgb / 255.0) * (top_rgb / 255.0) * 255.0
    if bmode == 'screen':
        return (1.0 - (1.0 - base_rgb / 255.0) * (1.0 - top_rgb / 255.0)) * 255.0
    if bmode == 'linear_dodge':
        return np.clip(base_rgb + top_rgb, 0.0, 255.0)
    if bmode == 'overlay':
        bn, gn = base_rgb / 255.0, top_rgb / 255.0
        return np.where(bn < 0.5, 2.0 * bn * gn, 1.0 - 2.0 * (1.0 - bn) * (1.0 - gn)) * 255.0
    return top_rgb


def _compute_outer_glow_alpha(alpha_u8, og, scale=1):
    """Compute Outer Glow alpha field (float32 0..1) matching Photoshop/Photopea OrGl (SfBL, Range=50%)."""
    sc = max(1.0, float(scale or 1))
    g_size = max(0, min(250, int(og['size']))) * sc
    g_spread = max(0, min(100, int(og['spread']))) / 100.0
    g_opct = max(0.0, min(1.0, float(og['opacity']) / 100.0))
    if g_size <= 0 or g_opct <= 0.0:
        return np.zeros(alpha_u8.shape, dtype=np.float32)
    alpha_src = alpha_u8
    choke_r = int(round(g_size * g_spread * 0.55))
    if choke_r > 0:
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * choke_r + 1, 2 * choke_r + 1))
        alpha_src = cv2.dilate(alpha_src, k)
    sigma = max(0.5 * sc, g_size * (1.0 - g_spread * 0.55) * 0.40)
    ksize = int(max(3, (int(round(sigma * 3.0)) * 2) + 1))
    blurred = cv2.GaussianBlur(alpha_src.astype(np.float32) / 255.0, (ksize, ksize), sigmaX=sigma, sigmaY=sigma)
    gain = min(14.0, 2.0 / max(0.14, 1.0 - g_spread * 0.85))
    return np.clip(blurred * gain, 0.0, 1.0) * g_opct


def _apply_gradient_overlay_to_tile(fill_tile, grad):
    """Apply Photoshop Gradient Overlay strictly inside `fill_tile` using its tight ink bbox."""
    w, h = fill_tile.size
    bb = fill_tile.getchannel('A').getbbox()
    gx0, gy0, gx1, gy1 = bb if bb else (0, 0, w, h)
    gw = max(1, gx1 - gx0)
    gh = max(1, gy1 - gy0)
    angle = np.deg2rad(grad['angle'])
    y, x = np.ogrid[:h, :w]
    xf = x.astype(np.float32) - float(gx0)
    yf = y.astype(np.float32) - float(gy0)
    gstyle = grad.get('style', 'linear')
    scale = max(0.1, float(grad.get('scale', 100)) / 100.0)
    if gstyle == 'radial':
        cx_g, cy_g = (gw - 1) / 2.0, (gh - 1) / 2.0
        rad = max(1.0, float(np.hypot(cx_g, cy_g)))
        t = np.clip(np.hypot(xf - cx_g, yf - cy_g) / (rad * scale), 0.0, 1.0)
    else:
        ca, sa = float(np.cos(angle)), float(np.sin(angle))
        axis = xf * ca - yf * sa
        c_vals = (0.0, (gw - 1) * ca, -(gh - 1) * sa, (gw - 1) * ca - (gh - 1) * sa)
        a_min, a_max = min(c_vals), max(c_vals)
        t = (axis - a_min) / max(1.0, float(a_max - a_min))
        t = np.clip(np.abs(t - 0.5) * 2.0 / scale if gstyle == 'reflected' else 0.5 + (t - 0.5) / scale, 0.0, 1.0)
    if grad.get('reverse'):
        t = 1.0 - t
    stops = grad.get('stops') or [
        {'pos': 0, 'color': _rgb_to_hex(grad['start_color'])},
        {'pos': 100, 'color': _rgb_to_hex(grad['end_color'])},
    ]
    s_pos = np.array([float(s['pos']) / 100.0 for s in stops], dtype=np.float32)
    s_rgb = np.array([_parse_color_rgb(s['color']) or [255, 255, 255] for s in stops], dtype=np.float32)
    flat = t.ravel().astype(np.float32)
    grad_rgb = np.stack([np.interp(flat, s_pos, s_rgb[:, ch]) for ch in range(3)], axis=-1).reshape(h, w, 3)
    base_rgb = np.asarray(fill_tile.convert('RGB'), dtype=np.float32)
    blended = _blend_rgb_arrays(base_rgb, grad_rgb, grad.get('blend_mode', 'normal'))
    opct = max(0.0, min(1.0, float(grad.get('opacity', 100)) / 100.0))
    colors = base_rgb * (1.0 - opct) + blended * opct
    filled = Image.fromarray(np.clip(colors, 0, 255).round().astype('uint8'))
    filled.putalpha(fill_tile.getchannel('A'))
    return filled


def _blend_solid_layer_onto_canvas(canvas_rgba, left, top, alpha_f, color_rgb, mode):
    """Blend a solid-colored alpha mask (float32 0..1) directly onto an RGBA canvas with true Photoshop blend modes."""
    th, tw = alpha_f.shape
    cw, ch = canvas_rgba.size
    dx0 = max(0, int(left))
    dy0 = max(0, int(top))
    dx1 = min(cw, int(left) + tw)
    dy1 = min(ch, int(top) + th)
    if dx1 <= dx0 or dy1 <= dy0:
        return
    sx0 = dx0 - int(left)
    sy0 = dy0 - int(top)
    a_sub = alpha_f[sy0:sy0 + (dy1 - dy0), sx0:sx0 + (dx1 - dx0)]
    if not np.any(a_sub > 1e-4):
        return
    crop = canvas_rgba.crop((dx0, dy0, dx1, dy1))
    dst = np.asarray(crop, dtype=np.float32)
    dst_rgb = dst[:, :, :3]
    dst_a = dst[:, :, 3:4] / 255.0
    col = np.array(color_rgb, dtype=np.float32).reshape(1, 1, 3)
    a3 = a_sub[:, :, None]
    bmode = str(mode or 'normal').strip().lower().replace(' ', '_').replace('-', '_')
    if bmode == 'linear_dodge':
        # Photoshop Linear Dodge (Add) / CSS plus-lighter: min(255, dst + src * alpha)
        out_rgb = np.clip(dst_rgb + col * a3, 0.0, 255.0)
        out_a = np.clip(dst_a + a3 * (1.0 - dst_a), 0.0, 1.0)
    else:
        blended = _blend_rgb_arrays(dst_rgb, np.broadcast_to(col, dst_rgb.shape), bmode)
        # Blend against destination RGB where destination is opaque, normal where destination is transparent
        eff_top = blended * dst_a + col * (1.0 - dst_a)
        out_a = np.clip(a3 + dst_a * (1.0 - a3), 0.0, 1.0)
        safe_a = np.maximum(out_a, 1e-6)
        out_rgb = (eff_top * a3 + dst_rgb * dst_a * (1.0 - a3)) / safe_a
    out = np.empty_like(dst, dtype=np.uint8)
    out[:, :, :3] = np.clip(np.round(out_rgb), 0, 255).astype(np.uint8)
    out[:, :, 3:4] = np.clip(np.round(out_a * 255.0), 0, 255).astype(np.uint8)
    canvas_rgba.paste(Image.fromarray(out, mode='RGBA'), (dx0, dy0))


def composite_styled_tile(canvas_rgba, tile, layer, center_xy, ssaa_scale=1):
    """Composite a rendered text glyph tile with all Photoshop FX onto `canvas_rgba` using true blend modes.

    When `ssaa_scale > 1`, `tile` is expected at `ssaa_scale`× resolution: Gradient Overlay, Color Overlay,
    Stroke, and Outer Glow are evaluated at `ssaa_scale`× and downsampled back to 1× via premultiplied-alpha
    LANCZOS before compositing onto `canvas_rgba`.
    When Motion Blur is enabled (`distance > 0`), the complete styled tile (matching a Photoshop Smart Object)
    is blurred directionally on premultiplied RGBA with safe transparent padding before compositing at `center_xy`.
    """
    style = effects(layer)
    stroke, grad, co, og, mb = (
        style['stroke'],
        style['gradient'],
        style['color_overlay'],
        style['outer_glow'],
        style['motion_blur'],
    )
    sc = max(1, int(ssaa_scale or 1))
    if mb['enabled'] and mb['distance'] > 0:
        styled_1x = _styled_tile_core(tile, style, sc, crop_result=False)
        blurred = apply_motion_blur_rgba(styled_1x, angle_deg=mb['angle'], distance=mb['distance'])
        cx, cy = float(center_xy[0]), float(center_xy[1])
        left = int(round(cx - blurred.width / 2.0))
        top = int(round(cy - blurred.height / 2.0))
        cw, ch = canvas_rgba.size
        dx0 = max(0, left)
        dy0 = max(0, top)
        dx1 = min(cw, left + blurred.width)
        dy1 = min(ch, top + blurred.height)
        if dx1 > dx0 and dy1 > dy0:
            sx0 = dx0 - left
            sy0 = dy0 - top
            canvas_rgba.alpha_composite(blurred, (dx0, dy0), (sx0, sy0, sx0 + (dx1 - dx0), sy0 + (dy1 - dy0)))
        return
    if sc > 1:
        from windows_text import downsample_alpha_f32, downsample_rgba_premultiplied, pad_rgba_to_scale_multiple
        fill_tile, (w_1x, h_1x) = pad_rgba_to_scale_multiple(tile, sc, min_margin_1x=0)
    else:
        fill_tile = tile.convert('RGBA')
        w_1x, h_1x = fill_tile.size

    # 1. Fill effects (Gradient Overlay + Color Overlay) apply strictly inside glyph body
    if grad['enabled']:
        fill_tile = _apply_gradient_overlay_to_tile(fill_tile, grad)

    if co['enabled'] and co['opacity'] > 0:
        co_rgb = _parse_color_rgb(co['color']) or [239, 68, 68]
        base_rgb = np.asarray(fill_tile.convert('RGB'), dtype=np.float32)
        top_rgb = np.broadcast_to(np.array(co_rgb, dtype=np.float32), base_rgb.shape)
        blended = _blend_rgb_arrays(base_rgb, top_rgb, co.get('blend_mode', 'normal'))
        opct = max(0.0, min(1.0, float(co.get('opacity', 100)) / 100.0))
        colors = base_rgb * (1.0 - opct) + blended * opct
        filled = Image.fromarray(np.clip(colors, 0, 255).round().astype('uint8'))
        filled.putalpha(fill_tile.getchannel('A'))
        fill_tile = filled

    # 2. Prepare outer stroke & inner stroke masks (at sc× when supersampled)
    outer_stroke_pad = 0
    outer_stroke_alpha = None
    outer_stroke_alpha_hi = None
    outer_stroke_color = None
    outer_stroke_mode = 'normal'
    if stroke['enabled']:
        n = max(1, min(20, int(stroke['size'])))
        n_hi = n * sc
        pos = str(stroke.get('position') or 'outside').strip().lower()
        opct = max(0.0, min(1.0, float(stroke.get('opacity', 100)) / 100.0))
        bmode = str(stroke.get('blend_mode') or 'Normal').strip().lower()
        scol = [int(c) for c in stroke['color']]
        if pos == 'outside':
            outer_stroke_pad = n
            exp_a = np.array(ImageOps.expand(fill_tile.getchannel('A'), border=n_hi, fill=0), dtype=np.uint8)
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * n_hi + 1, 2 * n_hi + 1))
            dilated = cv2.dilate(exp_a, kernel)
            outer_stroke_alpha_hi = np.clip((dilated.astype(np.float32) / 255.0) * opct, 0.0, 1.0)
            outer_stroke_alpha = (
                downsample_alpha_f32(outer_stroke_alpha_hi, (w_1x + 2 * n, h_1x + 2 * n))
                if sc > 1
                else outer_stroke_alpha_hi
            )
            outer_stroke_color = scol
            outer_stroke_mode = bmode
        elif pos == 'inside':
            alpha = np.array(fill_tile.getchannel('A'))
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * n_hi + 1, 2 * n_hi + 1))
            eroded = cv2.erode(alpha, kernel, borderType=cv2.BORDER_CONSTANT, borderValue=0)
            ring = np.clip(alpha.astype(np.int16) - eroded.astype(np.int16), 0, 255).astype(np.float32) / 255.0
            weight = (ring * opct)[:, :, None]
            base_rgb = np.asarray(fill_tile.convert('RGB'), dtype=np.float32)
            top_rgb = np.broadcast_to(np.array(scol, dtype=np.float32), base_rgb.shape)
            blended = _blend_rgb_arrays(base_rgb, top_rgb, bmode)
            out_rgb = np.clip(np.round(base_rgb * (1.0 - weight) + blended * weight), 0, 255).astype(np.uint8)
            out_img = Image.fromarray(out_rgb)
            out_img.putalpha(fill_tile.getchannel('A'))
            fill_tile = out_img
        else:
            out_r = max(1, (n + 1) // 2)
            in_r = max(0, n // 2)
            out_r_hi = out_r * sc
            in_r_hi = in_r * sc
            outer_stroke_pad = out_r
            exp_a = np.array(ImageOps.expand(fill_tile.getchannel('A'), border=out_r_hi, fill=0), dtype=np.uint8)
            out_k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * out_r_hi + 1, 2 * out_r_hi + 1))
            dilated = cv2.dilate(exp_a, out_k)
            outer_stroke_alpha_hi = np.clip((dilated.astype(np.float32) / 255.0) * opct, 0.0, 1.0)
            outer_stroke_alpha = (
                downsample_alpha_f32(outer_stroke_alpha_hi, (w_1x + 2 * out_r, h_1x + 2 * out_r))
                if sc > 1
                else outer_stroke_alpha_hi
            )
            outer_stroke_color = scol
            outer_stroke_mode = bmode
            if in_r_hi > 0:
                alpha = np.array(fill_tile.getchannel('A'))
                in_k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * in_r_hi + 1, 2 * in_r_hi + 1))
                eroded = cv2.erode(alpha, in_k, borderType=cv2.BORDER_CONSTANT, borderValue=0)
                ring = np.clip(alpha.astype(np.int16) - eroded.astype(np.int16), 0, 255).astype(np.float32) / 255.0
                weight = (ring * opct)[:, :, None]
                base_rgb = np.asarray(fill_tile.convert('RGB'), dtype=np.float32)
                top_rgb = np.broadcast_to(np.array(scol, dtype=np.float32), base_rgb.shape)
                blended = _blend_rgb_arrays(base_rgb, top_rgb, bmode)
                inner_rgb = np.clip(np.round(base_rgb * (1.0 - weight) + blended * weight), 0, 255).astype(np.uint8)
                inner_img = Image.fromarray(inner_rgb)
                inner_img.putalpha(fill_tile.getchannel('A'))
                fill_tile = inner_img

    fill_alpha_hi = fill_tile.getchannel('A') if sc > 1 else None
    fill_tile_1x = downsample_rgba_premultiplied(fill_tile, (w_1x, h_1x)) if sc > 1 else fill_tile

    cx, cy = float(center_xy[0]), float(center_xy[1])
    fill_left = int(round(cx - fill_tile_1x.width / 2.0))
    fill_top = int(round(cy - fill_tile_1x.height / 2.0))

    # 3. Pass 1: Outer Glow (OrGl) blended directly onto canvas with true blend_mode
    if og['enabled'] and og['size'] > 0 and og['opacity'] > 0:
        g_size = max(0, min(250, int(og['size'])))
        g_col = _parse_color_rgb(og['color']) or [255, 255, 255]
        glow_pad = min(220, max(6, int(round(g_size * 1.5)) + 6))
        if outer_stroke_alpha is not None:
            base_left = fill_left - outer_stroke_pad
            base_top = fill_top - outer_stroke_pad
            base_w_1x = w_1x + 2 * outer_stroke_pad
            base_h_1x = h_1x + 2 * outer_stroke_pad
        else:
            base_left = fill_left
            base_top = fill_top
            base_w_1x = w_1x
            base_h_1x = h_1x
        if sc > 1 and g_size <= 32:
            if outer_stroke_alpha_hi is not None:
                sil_u8_hi = np.clip(np.round(outer_stroke_alpha_hi * 255.0), 0, 255).astype(np.uint8)
                sil_img_hi = Image.fromarray(sil_u8_hi, mode='L')
            else:
                sil_img_hi = fill_alpha_hi
            exp_sil_hi = np.array(ImageOps.expand(sil_img_hi, border=glow_pad * sc, fill=0), dtype=np.uint8)
            glow_alpha_hi = _compute_outer_glow_alpha(exp_sil_hi, og, scale=sc)
            glow_alpha = downsample_alpha_f32(glow_alpha_hi, (base_w_1x + 2 * glow_pad, base_h_1x + 2 * glow_pad))
        else:
            if outer_stroke_alpha is not None:
                sil_u8 = np.clip(np.round(outer_stroke_alpha * 255.0), 0, 255).astype(np.uint8)
                sil_img = Image.fromarray(sil_u8, mode='L')
            else:
                sil_img = fill_tile_1x.getchannel('A')
            exp_sil = np.array(ImageOps.expand(sil_img, border=glow_pad, fill=0), dtype=np.uint8)
            glow_alpha = _compute_outer_glow_alpha(exp_sil, og, scale=1)
        _blend_solid_layer_onto_canvas(
            canvas_rgba, base_left - glow_pad, base_top - glow_pad,
            glow_alpha, g_col, og.get('blend_mode', 'screen'),
        )

    # 4. Pass 2: Outside / Center Stroke blended directly onto canvas with true stroke blend_mode
    if outer_stroke_alpha is not None and outer_stroke_color is not None:
        _blend_solid_layer_onto_canvas(
            canvas_rgba, fill_left - outer_stroke_pad, fill_top - outer_stroke_pad,
            outer_stroke_alpha, outer_stroke_color, outer_stroke_mode,
        )

    # 5. Pass 3: Filled text body on top
    cw, ch = canvas_rgba.size
    dx0 = max(0, fill_left)
    dy0 = max(0, fill_top)
    dx1 = min(cw, fill_left + fill_tile_1x.width)
    dy1 = min(ch, fill_top + fill_tile_1x.height)
    if dx1 > dx0 and dy1 > dy0:
        sx0 = dx0 - fill_left
        sy0 = dy0 - fill_top
        canvas_rgba.alpha_composite(fill_tile_1x, (dx0, dy0), (sx0, sy0, sx0 + (dx1 - dx0), sy0 + (dy1 - dy0)))


def _styled_tile_core(tile, style, ssaa_scale=1, crop_result=True):
    stroke, grad, co, og = style['stroke'], style['gradient'], style['color_overlay'], style['outer_glow']
    sc = max(1, int(ssaa_scale or 1))
    if sc > 1:
        from windows_text import downsample_rgba_premultiplied, pad_rgba_to_scale_multiple
        tile, (w_1x, h_1x) = pad_rgba_to_scale_multiple(tile, sc, min_margin_1x=0)
    else:
        tile = tile.convert('RGBA')
        w_1x, h_1x = tile.size
    cur_w_1x, cur_h_1x = w_1x, h_1x
    if grad['enabled']:
        tile = _apply_gradient_overlay_to_tile(tile, grad)
    if co['enabled'] and co['opacity'] > 0:
        co_rgb = _parse_color_rgb(co['color']) or [239, 68, 68]
        base_rgb = np.asarray(tile.convert('RGB'), dtype=np.float32)
        top_rgb = np.broadcast_to(np.array(co_rgb, dtype=np.float32), base_rgb.shape)
        blended = _blend_rgb_arrays(base_rgb, top_rgb, co.get('blend_mode', 'normal'))
        opct = max(0.0, min(1.0, float(co.get('opacity', 100)) / 100.0))
        colors = base_rgb * (1.0 - opct) + blended * opct
        fill = Image.fromarray(np.clip(colors, 0, 255).round().astype('uint8'))
        fill.putalpha(tile.getchannel('A'))
        tile = fill
    if stroke['enabled']:
        n = max(1, min(20, int(stroke['size'])))
        n_hi = n * sc
        pos = str(stroke.get('position') or 'outside').strip().lower()
        opct = max(0.0, min(1.0, float(stroke.get('opacity', 100)) / 100.0))
        bmode = str(stroke.get('blend_mode') or 'Normal').strip().lower()
        scol = tuple(int(c) for c in stroke['color'])
        if pos == 'outside':
            # Outer stroke sits strictly behind the filled/gradient glyph body.
            tile = ImageOps.expand(tile, border=n_hi, fill=(0, 0, 0, 0))
            cur_w_1x += 2 * n
            cur_h_1x += 2 * n
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * n_hi + 1, 2 * n_hi + 1))
            dilated = cv2.dilate(np.array(tile.getchannel('A')), kernel)
            outline_alpha = np.clip(np.round(dilated.astype(np.float32) * opct), 0, 255).astype(np.uint8)
            outline = Image.new('RGBA', tile.size, scol + (0,))
            outline.putalpha(Image.fromarray(outline_alpha))
            outline.alpha_composite(tile)
            tile = outline
        elif pos == 'inside':
            # Inside stroke sits strictly within the glyph alpha silhouette.
            alpha = np.array(tile.getchannel('A'))
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * n_hi + 1, 2 * n_hi + 1))
            eroded = cv2.erode(alpha, kernel, borderType=cv2.BORDER_CONSTANT, borderValue=0)
            ring = np.clip(alpha.astype(np.int16) - eroded.astype(np.int16), 0, 255).astype(np.float32) / 255.0
            weight = (ring * opct)[:, :, None]
            base_rgb = np.asarray(tile.convert('RGB'), dtype=np.float32)
            top_rgb = np.broadcast_to(np.array(scol, dtype=np.float32), base_rgb.shape)
            blended = _blend_rgb_arrays(base_rgb, top_rgb, bmode)
            out_rgb = np.clip(np.round(base_rgb * (1.0 - weight) + blended * weight), 0, 255).astype(np.uint8)
            out_img = Image.fromarray(out_rgb)
            out_img.putalpha(tile.getchannel('A'))
            tile = out_img
        else:
            # Center stroke extends half outside (behind text) and half inside (over text).
            out_r = max(1, (n + 1) // 2)
            in_r = max(0, n // 2)
            out_r_hi = out_r * sc
            in_r_hi = in_r * sc
            tile = ImageOps.expand(tile, border=out_r_hi, fill=(0, 0, 0, 0))
            cur_w_1x += 2 * out_r
            cur_h_1x += 2 * out_r
            alpha = np.array(tile.getchannel('A'))
            out_k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * out_r_hi + 1, 2 * out_r_hi + 1))
            dilated = cv2.dilate(alpha, out_k)
            outline_alpha = np.clip(np.round(dilated.astype(np.float32) * opct), 0, 255).astype(np.uint8)
            outline = Image.new('RGBA', tile.size, scol + (0,))
            outline.putalpha(Image.fromarray(outline_alpha))
            if in_r_hi > 0:
                in_k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * in_r_hi + 1, 2 * in_r_hi + 1))
                eroded = cv2.erode(alpha, in_k, borderType=cv2.BORDER_CONSTANT, borderValue=0)
                ring = np.clip(alpha.astype(np.int16) - eroded.astype(np.int16), 0, 255).astype(np.float32) / 255.0
                weight = (ring * opct)[:, :, None]
                base_rgb = np.asarray(tile.convert('RGB'), dtype=np.float32)
                top_rgb = np.broadcast_to(np.array(scol, dtype=np.float32), base_rgb.shape)
                blended = _blend_rgb_arrays(base_rgb, top_rgb, bmode)
                inner_rgb = np.clip(np.round(base_rgb * (1.0 - weight) + blended * weight), 0, 255).astype(np.uint8)
                inner_img = Image.fromarray(inner_rgb)
                inner_img.putalpha(tile.getchannel('A'))
                tile = inner_img
            outline.alpha_composite(tile)
            tile = outline
    if og['enabled'] and og['size'] > 0 and og['opacity'] > 0:
        g_size = max(0, min(250, int(og['size'])))
        g_col = tuple(_parse_color_rgb(og['color']) or [255, 255, 255])
        pad = min(220, max(6, int(round(g_size * 1.5)) + 6))
        if sc > 1 and g_size <= 32:
            expanded = ImageOps.expand(tile, border=pad * sc, fill=(0, 0, 0, 0))
            cur_w_1x += 2 * pad
            cur_h_1x += 2 * pad
            alpha_src = np.array(expanded.getchannel('A'), dtype=np.uint8)
            glow_alpha = np.clip(np.round(_compute_outer_glow_alpha(alpha_src, og, scale=sc) * 255.0), 0, 255).astype(np.uint8)
            glow_layer = Image.new('RGBA', expanded.size, g_col + (0,))
            glow_layer.putalpha(Image.fromarray(glow_alpha))
            glow_layer.alpha_composite(expanded)
            tile = glow_layer
        else:
            if sc > 1:
                tile = downsample_rgba_premultiplied(tile, (cur_w_1x, cur_h_1x))
                sc = 1
            expanded = ImageOps.expand(tile, border=pad, fill=(0, 0, 0, 0))
            alpha_src = np.array(expanded.getchannel('A'), dtype=np.uint8)
            glow_alpha = np.clip(np.round(_compute_outer_glow_alpha(alpha_src, og, scale=1) * 255.0), 0, 255).astype(np.uint8)
            glow_layer = Image.new('RGBA', expanded.size, g_col + (0,))
            glow_layer.putalpha(Image.fromarray(glow_alpha))
            glow_layer.alpha_composite(expanded)
            tile = glow_layer
    if sc > 1:
        tile = downsample_rgba_premultiplied(tile, (cur_w_1x, cur_h_1x))
        if crop_result:
            bb = tile.getchannel('A').getbbox()
            if bb:
                tile = tile.crop(bb)
    return tile


def styled_tile(tile, layer, ssaa_scale=1):
    style = effects(layer)
    mb = style['motion_blur']
    has_mb = bool(mb['enabled'] and mb['distance'] > 0)
    res = _styled_tile_core(tile, style, ssaa_scale=ssaa_scale, crop_result=not has_mb)
    if has_mb:
        return apply_motion_blur_rgba(res, angle_deg=mb['angle'], distance=mb['distance'])
    return res


def _wrap_ps_angle(deg):
    a = int(round(float(deg)))
    while a > 180:
        a -= 360
    while a < -180:
        a += 360
    return 180 if a == -180 else a


def _rgb_list_to_lab(rgb_arr):
    arr = np.asarray(rgb_arr, dtype=np.float32)
    if arr.ndim == 1:
        arr = arr.reshape(1, 1, 3)
        return cv2.cvtColor(arr / 255.0, cv2.COLOR_RGB2LAB).reshape(3)
    n = arr.shape[0]
    return cv2.cvtColor(arr.reshape(n, 1, 3) / 255.0, cv2.COLOR_RGB2LAB).reshape(n, 3)


def _median_rgb(arr):
    if len(arr) == 0:
        return [255, 255, 255]
    return [int(max(0, min(255, round(v)))) for v in np.median(arr, axis=0)]


def _trimmed_mean_vec(arr, trim=0.20):
    n = len(arr)
    if n == 0:
        return np.zeros(3, dtype=np.float32)
    a = np.asarray(arr, dtype=np.float32)
    if n < 5:
        return np.median(a, axis=0).astype(np.float32)
    k = int(n * trim)
    if k <= 0 or 2 * k >= n:
        return np.median(a, axis=0).astype(np.float32)
    s = np.sort(a, axis=0)
    return np.mean(s[k:n - k], axis=0).astype(np.float32)


def _trimmed_mean_rgb(arr, trim=0.20):
    if len(arr) == 0:
        return [255, 255, 255]
    v = _trimmed_mean_vec(arr, trim=trim)
    return [int(max(0, min(255, round(float(c))))) for c in v[:3]]


def _distance_transform_fg(mask):
    if not mask.any():
        return np.zeros(mask.shape, dtype=np.float32)
    if mask.all():
        return np.full(mask.shape, 1e6, dtype=np.float32)
    return cv2.distanceTransform(mask.astype(np.uint8), cv2.DIST_L2, 5)


def _compute_lab_grad(lab):
    """Compute per-pixel local Lab color-change magnitude (combines central diff + sharp 1px step)."""
    h, w = lab.shape[:2]
    grad = np.zeros((h, w), dtype=np.float32)
    if w >= 3:
        gx = np.linalg.norm(lab[:, 2:] - lab[:, :-2], axis=2) * 0.5
        grad[:, 1:-1] = gx
    if h >= 3:
        gy = np.linalg.norm(lab[2:, :] - lab[:-2, :], axis=2) * 0.5
        grad[1:-1, :] = np.hypot(grad[1:-1, :], gy)
    if w >= 2:
        dx = np.linalg.norm(lab[:, 1:] - lab[:, :-1], axis=2) * 0.55
        grad[:, :-1] = np.maximum(grad[:, :-1], dx)
        grad[:, 1:] = np.maximum(grad[:, 1:], dx)
    if h >= 2:
        dy = np.linalg.norm(lab[1:, :] - lab[:-1, :], axis=2) * 0.55
        grad[:-1, :] = np.maximum(grad[:-1, :], dy)
        grad[1:, :] = np.maximum(grad[1:, :], dy)
    return grad


def _extract_bg_clusters(border_lab, *, max_k=6, min_share=0.04):
    """Cluster border/endpoint Lab pixels into top-K dominant colors (saturation-agnostic)."""
    pts = np.asarray(border_lab, dtype=np.float32).reshape(-1, 3)
    total = len(pts)
    if total == 0:
        return []
    bins = {}
    q = np.round(pts / 10.0).astype(np.int32)
    for i in range(total):
        key = (int(q[i, 0]), int(q[i, 1]), int(q[i, 2]))
        entry = bins.get(key)
        if entry is None:
            bins[key] = [1, float(pts[i, 0]), float(pts[i, 1]), float(pts[i, 2])]
        else:
            entry[0] += 1
            entry[1] += float(pts[i, 0])
            entry[2] += float(pts[i, 1])
            entry[3] += float(pts[i, 2])
    ranked = sorted(bins.values(), key=lambda e: e[0], reverse=True)[:32]
    clusters = []
    for cnt, s0, s1, s2 in ranked:
        cent = np.array([s0 / cnt, s1 / cnt, s2 / cnt], dtype=np.float32)
        merged = False
        for cl in clusters:
            if float(np.linalg.norm(cent - cl['lab'])) < 14.0:
                nc = cl['count'] + cnt
                cl['lab'] = (cl['lab'] * cl['count'] + cent * cnt) / float(nc)
                cl['count'] = nc
                merged = True
                break
        if not merged and len(clusters) < max_k * 2:
            clusters.append({'count': cnt, 'lab': cent})
    clusters.sort(key=lambda c: c['count'], reverse=True)
    kept = []
    for idx, cl in enumerate(clusters):
        share = cl['count'] / float(total)
        if idx > 0 and share < min_share:
            continue
        dists = np.linalg.norm(pts - cl['lab'], axis=1)
        near = dists < 22.0
        if near.any():
            med = np.median(pts[near], axis=0).astype(np.float32)
            mad = float(np.median(np.linalg.norm(pts[near] - med, axis=1)))
        else:
            med = cl['lab']
            mad = 0.0
        thresh = max(16.0, min(28.0, 16.0 + 1.4 * mad))
        kept.append((med, thresh, share))
        if len(kept) >= max_k:
            break
    return kept


def _isolate_core_fill(
    lab,
    lum,
    sat,
    fg_mask,
    grad_mag,
    *,
    diff_de=None,
    min_core=16,
    center_row=None,
    min_center=5,
):
    """Shrink foreground mask inward via Distance Transform + Stroke Ring Detection + Edge Transition Filter."""
    def _ok(m):
        if int(m.sum()) < min_core:
            return False
        if center_row is not None and int(m[center_row].sum()) < min_center:
            return False
        return True

    mask = fg_mask.astype(bool, copy=True)
    if not _ok(mask):
        return mask, False

    if mask.all():
        smooth = mask & (grad_mag <= 16.0)
        return (smooth if _ok(smooth) else mask), False

    dist = _distance_transform_fg(mask)

    # Peel faint outer glow fringe when using Diff Mask so stroke edges are crisp
    if diff_de is not None:
        p75_diff = float(np.percentile(diff_de[mask], 75))
        if p75_diff >= 35.0:
            glow_cut = min(28.0, 0.35 * p75_diff)
            peeled = mask & ~((dist <= 2.5) & (diff_de < glow_cut))
            if _ok(peeled) and int(peeled.sum()) < int(mask.sum()):
                mask = peeled
                dist = _distance_transform_fg(mask)

    fg_count = int(mask.sum())
    max_dist = float(dist[mask].max())
    max_s = min(14, int(max_dist * 0.55))

    best_score = 0.40
    best_s = 0
    best_ring_lab = None
    for s in range(1, max_s + 1):
        inside = mask & (dist > s + 0.5)
        ring = mask & ~inside
        if int(inside.sum()) < max(min_core, int(0.08 * fg_count)) or int(ring.sum()) < 12:
            break
        if center_row is not None and int(inside[center_row].sum()) < min_center:
            break
        ring_eval = (mask & (dist > 1.0) & (dist <= s + 0.5)) if s >= 2 else ring
        if int(ring_eval.sum()) < 8:
            ring_eval = ring
        ring_lab = np.median(lab[ring_eval], axis=0)
        inside_lab = np.median(lab[inside], axis=0)
        if float(np.linalg.norm(ring_lab - inside_lab)) <= 18.0:
            continue
        same = np.linalg.norm(lab - ring_lab, axis=2) < 14.0
        coverage = float(same[ring_eval].mean())
        inside_leak = float(same[inside].mean())
        score = coverage - inside_leak
        if coverage >= 0.55 and score > best_score:
            best_score = score
            best_s = s
            best_ring_lab = ring_lab

    core = mask
    if best_s > 0:
        for r_try in (best_s + 1.5, best_s + 0.8, best_s + 0.3):
            cand = mask & (dist > r_try)
            if _ok(cand):
                core = cand
                break
        if best_ring_lab is not None:
            near_ring = (dist <= best_s + 3.5) & (np.linalg.norm(lab - best_ring_lab, axis=2) < 15.0)
            cleaned_core = core & ~near_ring
            if _ok(cleaned_core):
                core = cleaned_core
    else:
        base_r = max(1.5, min(3.0, max_dist * 0.20)) if center_row is None else 1.5
        for r_try in (base_r, 1.5, 1.0, max_dist * 0.45):
            if r_try <= 0.0:
                continue
            cand = mask & (dist > r_try)
            if _ok(cand):
                core = cand
                break

    # Remove high local color-gradient / edge-transition pixels
    med_g = float(np.median(grad_mag[core]))
    g_thresh = max(12.0, min(22.0, med_g * 3.0 + 6.0))
    smooth_core = core & (grad_mag <= g_thresh)
    if _ok(smooth_core):
        core = smooth_core

    # Guard against residual thin dark/white outline fragments strictly on the outer shell
    core_dists = dist[core]
    if len(core_dists) >= 8:
        med_d = float(np.median(core_dists))
        min_d = float(core_dists.min())
        deep = core & (dist >= med_d)
        if int(deep.sum()) >= 8:
            deep_lum = float(np.median(lum[deep]))
            deep_sat = float(np.median(sat[deep]))
            outer_shell = core & (dist <= min_d + 2.5)
            if deep_lum > 70.0:
                c_dark = core & ~(outer_shell & (lum < 38.0) & (sat < 0.25))
                if _ok(c_dark):
                    core = c_dark
            if deep_lum < 215.0 and deep_sat > 0.18:
                c_white = core & ~(outer_shell & (lum > 232.0) & (sat < 0.14))
                if _ok(c_white):
                    core = c_white

    return core, (best_s > 0)


def _sample_trimmed_stops(u_arr, rgb_arr, *, min_band=2):
    """Compute contamination-free 0%, 50%, 100% RGB colors via trimmed bands (8-12% & 88-92%)."""
    u = np.asarray(u_arr, dtype=np.float32)
    rgbs = np.asarray(rgb_arr, dtype=np.float32)
    n = len(u)
    if n == 0:
        return [255, 255, 255], [255, 255, 255], [255, 255, 255]
    order = np.argsort(u)
    u_s = u[order]
    rgb_s = rgbs[order]

    def _pick_band(lo, hi, exp_lo, exp_hi, side):
        m = (u_s >= lo) & (u_s <= hi)
        if int(m.sum()) >= min_band:
            return np.nonzero(m)[0]
        m2 = (u_s >= exp_lo) & (u_s <= exp_hi)
        if int(m2.sum()) >= min_band:
            return np.nonzero(m2)[0]
        if n >= 8:
            skip = max(1, int(round(n * 0.06)))
            k = max(min_band, int(round(n * 0.08)))
            if side == 'start':
                return np.arange(skip, min(n, skip + k))
            return np.arange(max(0, n - skip - k), max(1, n - skip))
        if n >= 4:
            if side == 'start':
                return np.arange(1, max(2, n // 3))
            return np.arange(min(n - 2, n - max(2, n // 3)), n - 1)
        return np.array([0 if side == 'start' else n - 1])

    idx0 = _pick_band(0.07, 0.13, 0.05, 0.16, 'start')
    idx100 = _pick_band(0.87, 0.93, 0.84, 0.95, 'end')

    c_lo = _trimmed_mean_vec(rgb_s[idx0])
    t_lo = float(np.median(u_s[idx0]))
    c_hi = _trimmed_mean_vec(rgb_s[idx100])
    t_hi = float(np.median(u_s[idx100]))

    m50 = (u_s >= 0.44) & (u_s <= 0.56)
    if int(m50.sum()) >= min_band:
        idx50 = np.nonzero(m50)[0]
        c_mid = _trimmed_mean_vec(rgb_s[idx50])
        t_mid = float(np.median(u_s[idx50]))
    else:
        below = np.nonzero(u_s < 0.50)[0]
        above = np.nonzero(u_s > 0.50)[0]
        if len(below) > 0 and len(above) > 0:
            b_idx = below[-min(3, len(below)):]
            a_idx = above[:min(3, len(above))]
            u_l, c_l = float(np.median(u_s[b_idx])), _trimmed_mean_vec(rgb_s[b_idx])
            u_r, c_r = float(np.median(u_s[a_idx])), _trimmed_mean_vec(rgb_s[a_idx])
            w_mid = (0.50 - u_l) / max(1e-5, (u_r - u_l))
            c_mid = c_l + np.clip(w_mid, 0.0, 1.0) * (c_r - c_l)
            t_mid = 0.50
        else:
            k_mid = max(1, int(round(n * 0.14)))
            mid0 = max(0, (n - k_mid) // 2)
            idx50 = np.arange(mid0, min(n, mid0 + k_mid))
            c_mid = _trimmed_mean_vec(rgb_s[idx50])
            t_mid = float(np.median(u_s[idx50]))

    # Safe monotonic interior-slope projection from trimmed bands back to 0% and 100%
    c0 = c_lo.copy()
    if 0.03 <= t_lo <= 0.18 and (t_mid - t_lo) >= 0.22:
        slope_mid = (c_mid - c_lo) / (t_mid - t_lo)
        mq1 = (u_s >= 0.20) & (u_s <= 0.34)
        if int(mq1.sum()) >= min_band:
            t_q1 = float(np.median(u_s[mq1]))
            if t_q1 - t_lo >= 0.07:
                c_q1 = _trimmed_mean_vec(rgb_s[mq1])
                slope_q1 = (c_q1 - c_lo) / (t_q1 - t_lo)
                for ch in range(3):
                    if slope_q1[ch] * slope_mid[ch] > 0.0:
                        s_ch = np.sign(slope_mid[ch]) * min(abs(slope_q1[ch]), abs(slope_mid[ch]))
                        c0[ch] = c_lo[ch] - t_lo * s_ch
        else:
            c0 = c_lo - 0.55 * t_lo * slope_mid

    c100 = c_hi.copy()
    if 0.82 <= t_hi <= 0.97 and (t_hi - t_mid) >= 0.22:
        slope_mid = (c_hi - c_mid) / (t_hi - t_mid)
        mq3 = (u_s >= 0.66) & (u_s <= 0.80)
        if int(mq3.sum()) >= min_band:
            t_q3 = float(np.median(u_s[mq3]))
            if t_hi - t_q3 >= 0.07:
                c_q3 = _trimmed_mean_vec(rgb_s[mq3])
                slope_q3 = (c_hi - c_q3) / (t_hi - t_q3)
                for ch in range(3):
                    if slope_q3[ch] * slope_mid[ch] > 0.0:
                        s_ch = np.sign(slope_mid[ch]) * min(abs(slope_q3[ch]), abs(slope_mid[ch]))
                        c100[ch] = c_hi[ch] + (1.0 - t_hi) * s_ch
        else:
            c100 = c_hi + 0.55 * (1.0 - t_hi) * slope_mid

    to_rgb = lambda v: [int(max(0, min(255, round(float(c))))) for c in v[:3]]
    return to_rgb(c0), to_rgb(c_mid), to_rgb(c100)


def extract_auto_gradient(orig, box, *, cleaned=None, max_dim=320):
    """Extract a 2-3 stop Photoshop-compatible Gradient Overlay from original artwork inside `box`.

    Steps:
    1) Crop & optionally downsample `orig` (and `cleaned` if available) strictly within `box`.
    2) Primary filter: Diff Mask |Original - Clean| (Delta-E / RGB distance) when separate clean layer exists.
    3) Fallback filter: multi-bin/top-K border background palette removal (saturation-agnostic).
    4) Core Fill Isolation: Distance Transform + uniform stroke ring stripping (dark/white/colored) + edge-jump filter.
    5) Reject solid-color fills (low CIE76 Delta-E spread).
    6) Estimate dominant color-change axis + trimmed-band (8-12% / 50% / 88-92%) color stops.
    """
    if orig is None or not box or len(box) < 4:
        return {'found': False, 'reason': 'invalid_input'}
    x0, y0, x1, y1 = [int(round(float(v))) for v in box[:4]]
    if x0 > x1:
        x0, x1 = x1, x0
    if y0 > y1:
        y0, y1 = y1, y0
    ix0 = max(0, min(orig.width, x0))
    iy0 = max(0, min(orig.height, y0))
    ix1 = max(0, min(orig.width, x1))
    iy1 = max(0, min(orig.height, y1))
    cw, ch = ix1 - ix0, iy1 - iy0
    if cw < 6 or ch < 6:
        return {'found': False, 'reason': 'box_too_small'}

    crop = orig.crop((ix0, iy0, ix1, iy1)).convert('RGB')
    nw, nh = cw, ch
    if max_dim and max(cw, ch) > max_dim:
        scale = float(max_dim) / float(max(cw, ch))
        nw = max(6, int(round(cw * scale)))
        nh = max(6, int(round(ch * scale)))
        crop = crop.resize((nw, nh), Image.Resampling.BILINEAR)

    rgb = np.asarray(crop, dtype=np.float32)
    h, w = rgb.shape[:2]
    total = h * w
    lab = cv2.cvtColor(rgb / 255.0, cv2.COLOR_RGB2LAB)
    lum = 0.2126 * rgb[:, :, 0] + 0.7152 * rgb[:, :, 1] + 0.0722 * rgb[:, :, 2]
    cmax = np.max(rgb, axis=2)
    cmin = np.min(rgb, axis=2)
    sat = (cmax - cmin) / np.maximum(1.0, cmax)
    grad_mag = _compute_lab_grad(lab)

    # 1) Primary Filter: Diff Mask |Original - Clean| inside bubble.box
    fg_mask = None
    diff_de = None
    used_diff_mask = False
    if cleaned is not None and cleaned is not orig and getattr(cleaned, 'width', 0) > 0 and getattr(cleaned, 'height', 0) > 0:
        sx = cleaned.width / float(orig.width)
        sy = cleaned.height / float(orig.height)
        cx0 = max(0, min(cleaned.width - 1, int(round(ix0 * sx))))
        cy0 = max(0, min(cleaned.height - 1, int(round(iy0 * sy))))
        cx1 = max(cx0 + 1, min(cleaned.width, int(round(ix1 * sx))))
        cy1 = max(cy0 + 1, min(cleaned.height, int(round(iy1 * sy))))
        clean_crop = cleaned.crop((cx0, cy0, cx1, cy1)).convert('RGB')
        if clean_crop.size != (w, h):
            clean_crop = clean_crop.resize((w, h), Image.Resampling.BILINEAR)
        c_rgb = np.asarray(clean_crop, dtype=np.float32)
        c_lab = cv2.cvtColor(c_rgb / 255.0, cv2.COLOR_RGB2LAB)
        diff_de = np.linalg.norm(lab - c_lab, axis=2)
        diff_rgb = np.linalg.norm(rgb - c_rgb, axis=2)
        d_mask = (diff_de > 12.0) | (diff_rgb > 28.0)
        d_cnt = int(d_mask.sum())
        if d_cnt >= 24 and d_cnt <= int(0.92 * total):
            fg_mask = d_mask
            used_diff_mask = True

    # 2) Fallback Filter: saturation-agnostic multi-bin / top-K border background removal
    if fg_mask is None:
        bw = 3 if min(h, w) >= 24 else (2 if min(h, w) >= 12 else 1)
        border_lab = np.concatenate([
            lab[:bw, :].reshape(-1, 3),
            lab[-bw:, :].reshape(-1, 3),
            lab[bw:-bw, :bw].reshape(-1, 3) if h > 2 * bw else np.empty((0, 3), np.float32),
            lab[bw:-bw, -bw:].reshape(-1, 3) if h > 2 * bw else np.empty((0, 3), np.float32),
        ], axis=0)
        clusters = _extract_bg_clusters(border_lab, max_k=6, min_share=0.04)
        bg_mask = np.zeros((h, w), dtype=bool)
        for c_lab, c_thresh, _ in clusters:
            bg_mask |= np.linalg.norm(lab - c_lab, axis=2) <= c_thresh
        fg_mask = ~bg_mask
        if int(fg_mask.sum()) < 16 and clusters:
            c_lab, c_thresh, _ = clusters[0]
            fg_mask = np.linalg.norm(lab - c_lab, axis=2) > c_thresh

    if int(fg_mask.sum()) < 16:
        return {'found': False, 'reason': 'no_foreground'}

    # 3) Isolate Core Fill (Distance Transform + Stroke Ring Stripping + Local Edge Filter)
    core_mask, _ = _isolate_core_fill(
        lab, lum, sat, fg_mask, grad_mag,
        diff_de=diff_de if used_diff_mask else None,
        min_core=16,
    )

    ys, xs = np.nonzero(core_mask)
    if len(xs) < 16:
        return {'found': False, 'reason': 'insufficient_pixels'}

    core_lab = lab[core_mask]
    core_rgb = rgb[core_mask]
    med_lab = np.median(core_lab, axis=0)
    med_rgb = _trimmed_mean_rgb(core_rgb)
    p90_de = float(np.percentile(np.linalg.norm(core_lab - med_lab, axis=1), 90))
    if p90_de < 9.0:
        return {
            'found': False,
            'is_solid': True,
            'solid_color': med_rgb,
            'delta_e': round(p90_de, 2),
            'used_diff_mask': used_diff_mask,
        }

    # 4) Dominant color-change axis via 2D linear regression + canonical axes
    xf = xs.astype(np.float32)
    yf = ys.astype(np.float32)
    scale_xy = max(1.0, float(max(np.ptp(xf), np.ptp(yf))))
    nx = (xf - float(xf.mean())) / scale_xy
    ny = (yf - float(yf.mean())) / scale_xy
    c_centered = core_lab - core_lab.mean(axis=0, keepdims=True)

    sxx = float(np.dot(nx, nx))
    sxy = float(np.dot(nx, ny))
    syy = float(np.dot(ny, ny))
    det = sxx * syy - sxy * sxy

    candidates = []
    if det > 1e-6:
        sxc = nx @ c_centered
        syc = ny @ c_centered
        gx = (syy * sxc - sxy * syc) / det
        gy = (-sxy * sxc + sxx * syc) / det
        m00 = float(np.dot(gx, gx))
        m01 = float(np.dot(gx, gy))
        m11 = float(np.dot(gy, gy))
        if m00 + m11 > 1e-6:
            theta = 0.5 * float(np.arctan2(2.0 * m01, m00 - m11))
            candidates.append((float(np.cos(theta)), float(np.sin(theta)), False))

    inv_sq2 = float(np.sqrt(0.5))
    canonical_axes = [
        (0.0, 1.0, True),
        (1.0, 0.0, True),
        (inv_sq2, inv_sq2, True),
        (inv_sq2, -inv_sq2, True),
    ]
    candidates.extend(canonical_axes)

    def _eval_axis(ux, uy):
        if abs(uy) >= abs(ux):
            if uy < 0:
                ux, uy = -ux, -uy
        elif ux < 0:
            ux, uy = -ux, -uy
        proj = xf * ux + yf * uy
        p_lo, p_hi = float(proj.min()), float(proj.max())
        span_p = p_hi - p_lo
        if span_p < 2.0:
            return None
        t = np.clip((proj - p_lo) / span_p, 0.0, 1.0)
        # Trimmed bands (8-12% and 88-92%) exclude contaminated outermost rim pixels
        m0 = (t >= 0.07) & (t <= 0.13)
        m50 = (t >= 0.44) & (t <= 0.56)
        m100 = (t >= 0.87) & (t <= 0.93)
        order = np.argsort(t)
        skip = max(1, int(round(len(t) * 0.06)))
        k_end = max(3, int(round(len(t) * 0.08)))
        k_mid = max(3, int(round(len(t) * 0.14)))
        mid_i0 = max(0, (len(t) - k_mid) // 2)
        idx0 = np.nonzero(m0)[0] if int(m0.sum()) >= 5 else order[skip:min(len(t), skip + k_end)]
        idx50 = np.nonzero(m50)[0] if int(m50.sum()) >= 5 else order[mid_i0:mid_i0 + k_mid]
        idx100 = np.nonzero(m100)[0] if int(m100.sum()) >= 5 else order[max(0, len(t) - skip - k_end):max(1, len(t) - skip)]
        l0 = np.median(core_lab[idx0], axis=0)
        l50 = np.median(core_lab[idx50], axis=0)
        l100 = np.median(core_lab[idx100], axis=0)
        d01 = float(np.linalg.norm(l100 - l0))
        d0m = float(np.linalg.norm(l50 - l0))
        dm1 = float(np.linalg.norm(l100 - l50))
        span_max = max(d01, d0m, dm1)
        # Piecewise-linear fit error evaluated on trimmed interior [0.07..0.93]
        inner = (t >= 0.07) & (t <= 0.93)
        t_in = t[inner] if int(inner.sum()) >= 12 else t
        c_in = core_lab[inner] if int(inner.sum()) >= 12 else core_lab
        u_in = np.clip((t_in - 0.10) / 0.80, 0.0, 1.0)
        w_low = np.clip(u_in * 2.0, 0.0, 1.0)[:, None]
        w_hi = np.clip((u_in - 0.5) * 2.0, 0.0, 1.0)[:, None]
        pred = np.where((u_in <= 0.5)[:, None], l0 + w_low * (l50 - l0), l50 + w_hi * (l100 - l50))
        resid = float(np.median(np.linalg.norm(c_in - pred, axis=1)))
        score = span_max - 1.1 * resid
        return {
            'ux': ux,
            'uy': uy,
            'score': score,
            'span_max': span_max,
            't': t,
        }

    best = None
    best_canon = None
    for ux, uy, is_canon in candidates:
        res = _eval_axis(ux, uy)
        if res is None:
            continue
        res['is_canon'] = is_canon
        if best is None or res['score'] > best['score']:
            best = res
        if is_canon and (best_canon is None or res['score'] > best_canon['score']):
            best_canon = res

    if best is None or best['span_max'] < 13.0:
        return {
            'found': False,
            'is_solid': True,
            'solid_color': med_rgb,
            'delta_e': round(best['span_max'] if best else p90_de, 2),
            'used_diff_mask': used_diff_mask,
        }

    # Snap within ~5 deg of canonical axis if canonical score is nearly equal
    if not best['is_canon'] and best_canon is not None:
        dot = abs(best['ux'] * best_canon['ux'] + best['uy'] * best_canon['uy'])
        if dot >= np.cos(np.deg2rad(5.0)) and best_canon['score'] >= best['score'] * 0.97:
            best = best_canon

    rgb0, rgb50, rgb100 = _sample_trimmed_stops(best['t'], core_rgb, min_band=3)
    mid_lin = [(rgb0[c] + rgb100[c]) * 0.5 for c in range(3)]
    mid_de = float(np.linalg.norm(_rgb_list_to_lab(rgb50) - _rgb_list_to_lab(mid_lin)))
    if mid_de >= 7.0:
        stops = [
            {'pos': 0, 'color': _rgb_to_hex(rgb0)},
            {'pos': 50, 'color': _rgb_to_hex(rgb50)},
            {'pos': 100, 'color': _rgb_to_hex(rgb100)},
        ]
    else:
        stops = [
            {'pos': 0, 'color': _rgb_to_hex(rgb0)},
            {'pos': 100, 'color': _rgb_to_hex(rgb100)},
        ]

    ps_angle = _wrap_ps_angle(np.rad2deg(np.arctan2(-best['uy'], best['ux'])))
    grad = effects({
        'gradient': {
            'enabled': True,
            'stops': stops,
            'angle': ps_angle,
            'scale': 100,
            'opacity': 100,
            'reverse': False,
            'style': 'linear',
            'blend_mode': 'normal',
            'align_with_layer': True,
        }
    })['gradient']
    return {
        'found': True,
        'gradient': grad,
        'delta_e': round(best['span_max'], 2),
        'pixel_count': int(len(xs)),
        'used_diff_mask': used_diff_mask,
    }


def _sample_strip_from_image(img, bx0, by0, crop_arr, x0, y0, ux, uy, px, py, pitch, n_len, half_h, scale_x=1.0, scale_y=1.0):
    """Extract an isotropic (2*half_h+1) x n_len RGB strip aligned with the drag line."""
    ch, cw = crop_arr.shape[:2]
    hs = np.arange(-half_h, half_h + 1, dtype=np.float32) * pitch
    ls = np.arange(n_len, dtype=np.float32) * pitch
    # coords in original image space
    gx = x0 + ls[None, :] * ux + hs[:, None] * px
    gy = y0 + ls[None, :] * uy + hs[:, None] * py
    ix = np.clip(np.round((gx - bx0) * scale_x).astype(np.int32), 0, cw - 1)
    iy = np.clip(np.round((gy - by0) * scale_y).astype(np.int32), 0, ch - 1)
    return crop_arr[iy, ix]


def sample_gradient_line(orig, x0, y0, x1, y1, *, cleaned=None, samples=None):
    """Sample a drag line (x0, y0) -> (x1, y1) on `orig` with Diff Mask + Core Fill + Trimmed Stops.

    Operates strictly on a compact line-aligned 2D strip ((2H+1) x N) cropped from the drag line's bbox.
    - Primary filter: Diff Mask |Original - Clean| when `cleaned` differs along the line.
    - Fallback filter: saturation-agnostic multi-bin endpoint background palette + edge-jump filtering.
    - Core Fill isolation: 2D Distance Transform + uniform stroke ring stripping (thick white/black/colored).
    - Multi-letter gap handling: skips background gaps while preserving true spatial distance `t` along the line.
    - Trimmed sampling: 8%-12% & 88%-92% bands with trimmed mean + safe monotonic projection.
    """
    if orig is None:
        return {'found': False, 'reason': 'invalid_input'}
    fx0, fy0, fx1, fy1 = float(x0), float(y0), float(x1), float(y1)
    dx = fx1 - fx0
    dy = fy1 - fy0
    dist = float(np.hypot(dx, dy))
    if dist < 4.0:
        return {'found': False, 'reason': 'line_too_short'}

    w_im, h_im = orig.width, orig.height
    if w_im <= 0 or h_im <= 0:
        return {'found': False, 'reason': 'invalid_input'}

    ux, uy = dx / dist, dy / dist
    px, py = -uy, ux

    if samples is None:
        n_samples = max(25, min(180, int(round(dist)) + 1))
    else:
        n_samples = max(16, min(200, int(samples)))
    pitch = dist / max(1.0, float(n_samples - 1))
    half_h = 12
    pad_px = int(np.ceil(half_h * pitch)) + 3

    bx0 = max(0, min(w_im - 1, int(np.floor(min(fx0, fx1))) - pad_px))
    by0 = max(0, min(h_im - 1, int(np.floor(min(fy0, fy1))) - pad_px))
    bx1 = max(bx0 + 1, min(w_im, int(np.ceil(max(fx0, fx1))) + pad_px + 1))
    by1 = max(by0 + 1, min(h_im, int(np.ceil(max(fy0, fy1))) + pad_px + 1))

    crop_orig = np.asarray(orig.crop((bx0, by0, bx1, by1)).convert('RGB'), dtype=np.float32)
    strip_rgb = _sample_strip_from_image(orig, bx0, by0, crop_orig, fx0, fy0, ux, uy, px, py, pitch, n_samples, half_h)
    strip_lab = cv2.cvtColor(strip_rgb / 255.0, cv2.COLOR_RGB2LAB)
    strip_lum = 0.2126 * strip_rgb[:, :, 0] + 0.7152 * strip_rgb[:, :, 1] + 0.0722 * strip_rgb[:, :, 2]
    cmax = np.max(strip_rgb, axis=2)
    cmin = np.min(strip_rgb, axis=2)
    strip_sat = (cmax - cmin) / np.maximum(1.0, cmax)
    strip_grad = _compute_lab_grad(strip_lab)

    sh, sw = strip_rgb.shape[:2]
    center_r = half_h
    ts = np.linspace(0.0, 1.0, n_samples, dtype=np.float32)

    # 1) Primary Filter: Diff Mask |Original - Clean| on the compact strip
    fg_mask = None
    diff_de = None
    used_diff_mask = False
    if cleaned is not None and cleaned is not orig and getattr(cleaned, 'width', 0) > 0 and getattr(cleaned, 'height', 0) > 0:
        sx = cleaned.width / float(w_im)
        sy = cleaned.height / float(h_im)
        cx0 = max(0, min(cleaned.width - 1, int(np.floor(bx0 * sx))))
        cy0 = max(0, min(cleaned.height - 1, int(np.floor(by0 * sy))))
        cx1 = max(cx0 + 1, min(cleaned.width, int(np.ceil(bx1 * sx))))
        cy1 = max(cy0 + 1, min(cleaned.height, int(np.ceil(by1 * sy))))
        crop_clean = np.asarray(cleaned.crop((cx0, cy0, cx1, cy1)).convert('RGB'), dtype=np.float32)
        c_strip_rgb = _sample_strip_from_image(
            cleaned, cx0, cy0, crop_clean,
            fx0 * sx, fy0 * sy, ux, uy, px, py, pitch, n_samples, half_h,
            scale_x=sx if abs(sx - 1.0) > 1e-4 else 1.0,
            scale_y=sy if abs(sy - 1.0) > 1e-4 else 1.0,
        )
        c_strip_lab = cv2.cvtColor(c_strip_rgb / 255.0, cv2.COLOR_RGB2LAB)
        diff_de = np.linalg.norm(strip_lab - c_strip_lab, axis=2)
        diff_rgb = np.linalg.norm(strip_rgb - c_strip_rgb, axis=2)
        d_mask = (diff_de > 12.0) | (diff_rgb > 28.0)
        if int(d_mask[center_r].sum()) >= 5:
            fg_mask = d_mask
            used_diff_mask = True

    # 2) Fallback Filter: saturation-agnostic endpoint background color clustering
    if fg_mask is None:
        # Smoothed 3x3 center-row Lab to detect real BG->letter boundary transitions robustly
        c_smooth = np.empty((n_samples, 3), dtype=np.float32)
        for i in range(n_samples):
            x_a, x_b = max(0, i - 1), min(n_samples, i + 2)
            c_smooth[i] = strip_lab[center_r - 1:center_r + 2, x_a:x_b].reshape(-1, 3).mean(axis=0)
        ep_w = max(2, min(4, n_samples // 14))
        ep_start_lab = np.median(strip_lab[center_r - 2:center_r + 3, :ep_w].reshape(-1, 3), axis=0)
        ep_end_lab = np.median(strip_lab[center_r - 2:center_r + 3, n_samples - ep_w:].reshape(-1, 3), axis=0)
        ep_same = float(np.linalg.norm(ep_start_lab - ep_end_lab)) < 18.0
        max_mid_de = float(np.max(np.linalg.norm(c_smooth - ep_start_lab, axis=1)))

        max_walk = max(4, int(0.38 * n_samples))
        j_start = -1
        for i in range(0, min(max_walk, n_samples - 2)):
            d1 = float(np.linalg.norm(c_smooth[i + 1] - c_smooth[i]))
            d2 = float(np.linalg.norm(c_smooth[min(n_samples - 1, i + 2)] - c_smooth[i]))
            if d1 > 18.0 or d2 > 22.0:
                j_start = i
                break
        j_end = -1
        for i in range(n_samples - 1, max(n_samples - 1 - max_walk, 1), -1):
            d1 = float(np.linalg.norm(c_smooth[i] - c_smooth[i - 1]))
            d2 = float(np.linalg.norm(c_smooth[i] - c_smooth[max(0, i - 2)]))
            if d1 > 18.0 or d2 > 22.0:
                j_end = i
                break

        start_is_bg = (ep_same and max_mid_de > 20.0) or (j_start >= 0)
        end_is_bg = (ep_same and max_mid_de > 20.0) or (j_end >= 0)

        ep_samples = []
        if start_is_bg:
            s_cols = max(1, min(4, j_start + 1 if j_start >= 0 else ep_w))
            ep_samples.append(strip_lab[:, :s_cols].reshape(-1, 3))
        if end_is_bg:
            e_cols = max(1, min(4, (n_samples - j_end) if j_end >= 0 else ep_w))
            ep_samples.append(strip_lab[:, n_samples - e_cols:].reshape(-1, 3))

        bg_mask = np.zeros((sh, sw), dtype=bool)
        if ep_samples:
            clusters = _extract_bg_clusters(np.concatenate(ep_samples, axis=0), max_k=6, min_share=0.06)
            for c_lab, c_thresh, _ in clusters:
                bg_mask |= np.linalg.norm(strip_lab - c_lab, axis=2) <= c_thresh
            if int((~bg_mask)[center_r].sum()) < 5 and clusters:
                bg_mask = np.linalg.norm(strip_lab - clusters[0][0], axis=2) <= clusters[0][1]
        fg_mask = ~bg_mask
        if int(fg_mask[center_r].sum()) < 5:
            fg_mask = np.ones((sh, sw), dtype=bool)

    # 3) Isolate Core Fill on the 2D strip (strips thick white/black/colored strokes + AA + edge jumps)
    core_mask, _ = _isolate_core_fill(
        strip_lab, strip_lum, strip_sat, fg_mask, strip_grad,
        diff_de=diff_de if used_diff_mask else None,
        min_core=max(12, min(24, n_samples // 3)),
        center_row=center_r,
        min_center=5,
    )

    kept_idx = np.nonzero(core_mask[center_r])[0]
    if len(kept_idx) < 3:
        kept_idx = np.nonzero(fg_mask[center_r])[0]
    if len(kept_idx) < 3:
        kept_idx = np.arange(n_samples)

    # Clean 3x3 color average strictly over core_mask neighbors (zero stroke/BG bleed!)
    kept_rgb = np.empty((len(kept_idx), 3), dtype=np.float32)
    for k, ci in enumerate(kept_idx):
        x_a, x_b = max(0, ci - 1), min(n_samples, ci + 2)
        y_a, y_b = max(0, center_r - 1), min(sh, center_r + 2)
        patch_m = core_mask[y_a:y_b, x_a:x_b]
        if patch_m.any():
            kept_rgb[k] = strip_rgb[y_a:y_b, x_a:x_b][patch_m].mean(axis=0)
        else:
            kept_rgb[k] = strip_rgb[center_r, ci]

    kept_t = ts[kept_idx]
    t_min, t_max = float(kept_t[0]), float(kept_t[-1])
    if t_max > t_min:
        u = (kept_t - t_min) / (t_max - t_min)
    else:
        u = np.linspace(0.0, 1.0, len(kept_t), dtype=np.float32)

    rgb0, rgb50, rgb100 = _sample_trimmed_stops(u, kept_rgb, min_band=2)

    ps_angle = _wrap_ps_angle(np.rad2deg(np.arctan2(-dy, dx)))
    stops = [
        {'pos': 0, 'color': _rgb_to_hex(rgb0)},
        {'pos': 50, 'color': _rgb_to_hex(rgb50)},
        {'pos': 100, 'color': _rgb_to_hex(rgb100)},
    ]
    grad = effects({
        'gradient': {
            'enabled': True,
            'stops': stops,
            'angle': ps_angle,
            'scale': 100,
            'opacity': 100,
            'reverse': False,
            'style': 'linear',
            'blend_mode': 'normal',
            'align_with_layer': True,
        }
    })['gradient']
    return {
        'found': True,
        'gradient': grad,
        'kept_samples': int(len(kept_idx)),
        'total_samples': int(n_samples),
        'used_diff_mask': used_diff_mask,
    }
