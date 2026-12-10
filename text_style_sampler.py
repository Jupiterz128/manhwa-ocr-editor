"""Conservative source lettering analysis. All colour distances are CIE76."""
import copy
import cv2
import numpy as np
from PIL import Image, ImageOps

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
    clamped = max(6.0, min(220.0, fv))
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
    - `size`: float/int canvas-pixel font size (`6..220`)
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
    """Composite a rendered text glyph tile with all 4 Photoshop FX onto `canvas_rgba` using true blend modes.

    When `ssaa_scale > 1`, `tile` is expected at `ssaa_scale`× resolution: Gradient Overlay, Color Overlay,
    Stroke, and Outer Glow are evaluated at `ssaa_scale`× and downsampled back to 1× via premultiplied-alpha
    LANCZOS before compositing onto `canvas_rgba`.
    """
    style = effects(layer)
    stroke, grad, co, og = style['stroke'], style['gradient'], style['color_overlay'], style['outer_glow']
    sc = max(1, int(ssaa_scale or 1))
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


def styled_tile(tile, layer, ssaa_scale=1):
    style = effects(layer)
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
        bb = tile.getchannel('A').getbbox()
        if bb:
            tile = tile.crop(bb)
    return tile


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


def extract_auto_gradient(orig, box, *, max_dim=320):
    """Extract a 2-3 stop Photoshop-compatible Gradient Overlay from original artwork inside `box`.

    Steps:
    1) Crop & optionally downsample `orig` within `box`.
    2) Estimate background color from outer border perimeter and remove background pixels.
    3) Filter very dark stroke/outline pixels and apply 1-2px morphological erosion for interior fill.
    4) Reject solid-color fills (low CIE76 Delta-E spread).
    5) Estimate dominant color-change axis (2D linear regression + canonical axes) -> angle + 2-3 stops.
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
    if max_dim and max(cw, ch) > max_dim:
        scale = float(max_dim) / float(max(cw, ch))
        nw = max(6, int(round(cw * scale)))
        nh = max(6, int(round(ch * scale)))
        crop = crop.resize((nw, nh), Image.Resampling.BILINEAR)

    rgb = np.asarray(crop, dtype=np.float32)
    h, w = rgb.shape[:2]
    lab = cv2.cvtColor(rgb / 255.0, cv2.COLOR_RGB2LAB)
    lum = 0.2126 * rgb[:, :, 0] + 0.7152 * rgb[:, :, 1] + 0.0722 * rgb[:, :, 2]
    cmax = np.max(rgb, axis=2)
    cmin = np.min(rgb, axis=2)
    sat = (cmax - cmin) / np.maximum(1.0, cmax)

    # 1) Background estimation from outer perimeter (1-2px border ring)
    bw = 2 if min(h, w) >= 12 else 1
    border_lab = np.concatenate([
        lab[:bw, :].reshape(-1, 3),
        lab[-bw:, :].reshape(-1, 3),
        lab[bw:-bw, :bw].reshape(-1, 3) if h > 2 * bw else np.empty((0, 3), np.float32),
        lab[bw:-bw, -bw:].reshape(-1, 3) if h > 2 * bw else np.empty((0, 3), np.float32),
    ], axis=0)
    bg_lab = np.median(border_lab, axis=0)
    bg_mad = float(np.median(np.linalg.norm(border_lab - bg_lab, axis=1)))
    bg_thresh = max(18.0, min(32.0, 18.0 + 1.5 * bg_mad))
    fg_mask = np.linalg.norm(lab - bg_lab, axis=2) > bg_thresh

    fg_count = int(fg_mask.sum())
    if fg_count < 16:
        return {'found': False, 'reason': 'no_foreground'}

    # 2) Filter dark outline/stroke pixels and erode 1-2px to isolate clean letter interior
    non_dark = fg_mask & (lum >= 32.0)
    if int(non_dark.sum()) >= max(16, int(0.12 * fg_count)):
        fg_mask = non_dark
        if float(np.median(sat[fg_mask])) > 0.22 and float(np.median(lum[fg_mask])) > 70.0:
            clean_ring = fg_mask & ~((lum < 55.0) & (sat < 0.25))
            if int(clean_ring.sum()) >= max(16, int(0.35 * int(fg_mask.sum()))):
                fg_mask = clean_ring

    core_mask = fg_mask
    rad = 2 if min(h, w) >= 90 else 1
    for r_try in (rad, 1) if rad == 2 else (1,):
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r_try + 1, 2 * r_try + 1))
        eroded = cv2.erode(fg_mask.astype(np.uint8), k, borderType=cv2.BORDER_CONSTANT, borderValue=0) > 0
        if int(eroded.sum()) >= (24 if r_try == 2 else 16):
            core_mask = eroded
            break

    ys, xs = np.nonzero(core_mask)
    if len(xs) < 16:
        return {'found': False, 'reason': 'insufficient_pixels'}

    core_lab = lab[core_mask]
    core_rgb = rgb[core_mask]
    med_lab = np.median(core_lab, axis=0)
    med_rgb = _median_rgb(core_rgb)
    p90_de = float(np.percentile(np.linalg.norm(core_lab - med_lab, axis=1), 90))
    if p90_de < 9.0:
        return {'found': False, 'is_solid': True, 'solid_color': med_rgb, 'delta_e': round(p90_de, 2)}

    # 3) Dominant color-change axis via 2D linear regression + canonical axes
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
        # Canonical orientation: vertical prefers top->bottom (uy > 0), horizontal prefers left->right (ux > 0)
        if abs(uy) >= abs(ux):
            if uy < 0:
                ux, uy = -ux, -uy
        elif ux < 0:
            ux, uy = -ux, -uy
        proj = xf * ux + yf * uy
        p_lo, p_hi = np.percentile(proj, [2.0, 98.0])
        span_p = float(p_hi - p_lo)
        if span_p < 2.0:
            return None
        t = np.clip((proj - p_lo) / span_p, 0.0, 1.0)
        m0 = t <= 0.08
        m50 = (t >= 0.44) & (t <= 0.56)
        m100 = t >= 0.92
        order = np.argsort(t)
        k_end = max(3, int(round(len(t) * 0.08)))
        k_mid = max(3, int(round(len(t) * 0.14)))
        mid_i0 = max(0, (len(t) - k_mid) // 2)
        idx0 = np.nonzero(m0)[0] if int(m0.sum()) >= 5 else order[:k_end]
        idx50 = np.nonzero(m50)[0] if int(m50.sum()) >= 5 else order[mid_i0:mid_i0 + k_mid]
        idx100 = np.nonzero(m100)[0] if int(m100.sum()) >= 5 else order[-k_end:]
        l0 = np.median(core_lab[idx0], axis=0)
        l50 = np.median(core_lab[idx50], axis=0)
        l100 = np.median(core_lab[idx100], axis=0)
        d01 = float(np.linalg.norm(l100 - l0))
        d0m = float(np.linalg.norm(l50 - l0))
        dm1 = float(np.linalg.norm(l100 - l50))
        span_max = max(d01, d0m, dm1)
        # Piecewise-linear fit error along 0% -> 50% -> 100%
        w_low = np.clip(t * 2.0, 0.0, 1.0)[:, None]
        w_hi = np.clip((t - 0.5) * 2.0, 0.0, 1.0)[:, None]
        pred = np.where((t <= 0.5)[:, None], l0 + w_low * (l50 - l0), l50 + w_hi * (l100 - l50))
        resid = float(np.median(np.linalg.norm(core_lab - pred, axis=1)))
        score = span_max - 1.1 * resid
        return {
            'ux': ux,
            'uy': uy,
            'score': score,
            'span_max': span_max,
            'idx0': idx0,
            'idx50': idx50,
            'idx100': idx100,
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

    if best is None or best['span_max'] < 14.0:
        return {
            'found': False,
            'is_solid': True,
            'solid_color': med_rgb,
            'delta_e': round(best['span_max'] if best else p90_de, 2),
        }

    # Snap within ~5 deg of canonical axis if canonical score is nearly equal
    if not best['is_canon'] and best_canon is not None:
        dot = abs(best['ux'] * best_canon['ux'] + best['uy'] * best_canon['uy'])
        if dot >= np.cos(np.deg2rad(5.0)) and best_canon['score'] >= best['score'] * 0.97:
            best = best_canon

    rgb0 = _median_rgb(core_rgb[best['idx0']])
    rgb50 = _median_rgb(core_rgb[best['idx50']])
    rgb100 = _median_rgb(core_rgb[best['idx100']])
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
    }


def sample_gradient_line(orig, x0, y0, x1, y1, *, samples=None):
    """Sample a drag line (x0, y0) -> (x1, y1) on `orig` using 3x3 averaging + BG/stroke filtering.

    Returns a Photoshop-compatible 3-stop (0%, 50%, 100%) Gradient Overlay config with angle from (dx, dy).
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

    bx0 = max(0, min(w_im - 1, int(np.floor(min(fx0, fx1))) - 2))
    by0 = max(0, min(h_im - 1, int(np.floor(min(fy0, fy1))) - 2))
    bx1 = max(bx0 + 1, min(w_im, int(np.ceil(max(fx0, fx1))) + 3))
    by1 = max(by0 + 1, min(h_im, int(np.ceil(max(fy0, fy1))) + 3))
    crop = orig.crop((bx0, by0, bx1, by1)).convert('RGB')
    arr = np.asarray(crop, dtype=np.float32)
    ch, cw = arr.shape[:2]

    n_samples = max(24, min(96, int(round(dist)))) if samples is None else max(12, min(128, int(samples)))
    ts = np.linspace(0.0, 1.0, n_samples, dtype=np.float32)
    rgbs = np.empty((n_samples, 3), dtype=np.float32)
    for i, t in enumerate(ts):
        cx = int(round(fx0 + dx * float(t))) - bx0
        cy = int(round(fy0 + dy * float(t))) - by0
        cx = max(0, min(cw - 1, cx))
        cy = max(0, min(ch - 1, cy))
        rx0, rx1 = max(0, cx - 1), min(cw, cx + 2)
        ry0, ry1 = max(0, cy - 1), min(ch, cy + 2)
        rgbs[i] = arr[ry0:ry1, rx0:rx1].reshape(-1, 3).mean(axis=0)

    labs = _rgb_list_to_lab(rgbs)
    lums = 0.2126 * rgbs[:, 0] + 0.7152 * rgbs[:, 1] + 0.0722 * rgbs[:, 2]
    cmax = np.max(rgbs, axis=1)
    cmin = np.min(rgbs, axis=1)
    sats = (cmax - cmin) / np.maximum(1.0, cmax)

    # Filter out low-saturation background matching endpoints + low-luminance dark strokes
    chroma_mask = (sats >= 0.20) & (lums >= 32.0)
    has_chroma = int(chroma_mask.sum()) >= max(4, int(0.15 * n_samples))

    bg_mask = np.zeros(n_samples, dtype=bool)
    ep_start_lab, ep_end_lab = labs[0], labs[-1]
    ep_start_sat, ep_end_sat = float(sats[0]), float(sats[-1])
    ep_same = float(np.linalg.norm(ep_start_lab - ep_end_lab)) < 12.0

    if ep_start_sat < 0.16 and (has_chroma or (ep_same and ep_end_sat < 0.16)):
        bg_mask |= (np.linalg.norm(labs - ep_start_lab, axis=1) < 16.0) & (sats < 0.20)
    if ep_end_sat < 0.16 and (has_chroma or (ep_same and ep_start_sat < 0.16)):
        bg_mask |= (np.linalg.norm(labs - ep_end_lab, axis=1) < 16.0) & (sats < 0.20)
    if not bg_mask.any() and ep_same and ep_start_sat < 0.22:
        mid_de = float(np.max(np.linalg.norm(labs - ep_start_lab, axis=1)))
        if mid_de > 22.0:
            bg_mask |= np.linalg.norm(labs - ep_start_lab, axis=1) < 14.0

    dark_mask = lums < 36.0
    if has_chroma and float(np.median(lums[chroma_mask])) > 75.0:
        dark_mask |= (lums < 52.0) & (sats < 0.22)

    keep = (~bg_mask) & (~dark_mask)
    if int(keep.sum()) < 3:
        keep = ~dark_mask
    if int(keep.sum()) < 3:
        keep = np.ones(n_samples, dtype=bool)

    kept_idx = np.nonzero(keep)[0]
    # Trim 1 boundary sample adjacent to filtered BG/stroke to eliminate 3x3 edge bleed
    if len(kept_idx) >= 10:
        if kept_idx[0] > 0:
            kept_idx = kept_idx[1:]
        if len(kept_idx) >= 9 and kept_idx[-1] < n_samples - 1:
            kept_idx = kept_idx[:-1]
    kept_t = ts[kept_idx]
    kept_rgb = rgbs[kept_idx]

    t_min, t_max = float(kept_t[0]), float(kept_t[-1])
    if t_max > t_min:
        u = (kept_t - t_min) / (t_max - t_min)
    else:
        u = np.linspace(0.0, 1.0, len(kept_t), dtype=np.float32)

    m0 = u <= 0.09
    m50 = (u >= 0.44) & (u <= 0.56)
    m100 = u >= 0.91
    k_end = max(1, int(np.ceil(len(kept_rgb) * 0.09)))
    k_mid = max(1, int(np.ceil(len(kept_rgb) * 0.14)))
    mid_i0 = max(0, (len(kept_rgb) - k_mid) // 2)

    rgb0 = _median_rgb(kept_rgb[m0] if m0.any() else kept_rgb[:k_end])
    rgb50 = _median_rgb(kept_rgb[m50] if m50.any() else kept_rgb[mid_i0:mid_i0 + k_mid])
    rgb100 = _median_rgb(kept_rgb[m100] if m100.any() else kept_rgb[-k_end:])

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
    }
