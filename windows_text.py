"""Windows Uniscribe text measurement/rendering and Windows font discovery."""
import ctypes as c
from ctypes import wintypes as w
import hashlib
import math
import os
from pathlib import Path
import re
import struct
import threading
import uuid
from PIL import Image, ImageOps

COMPONENT_VERSION='5.0'
SSAA_SMALL_FONT_THRESHOLD=60
SSAA_SCALE_SMALL=3
SSAA_SCALE_LARGE=2
MAX_RENDER_FONT_SIZE=1200
MAX_RENDER_DIB_PIXELS=120_000_000
THAI_SAFE_TOP_RATIO=0.55
THAI_SAFE_BOTTOM_RATIO=0.45
THAI_SAFE_SIDE_RATIO=0.65
_THAI_COMBINING_MARKS=frozenset(
    '\u0e31\u0e34\u0e35\u0e36\u0e37\u0e38\u0e39\u0e3a'
    '\u0e47\u0e48\u0e49\u0e4a\u0e4b\u0e4c\u0e4d\u0e4e'
)
_THAI_REQUIRED_CODEPOINTS=(
    0x0E01,  # ก
    0x0E23,  # ร
    0x0E31,  # ั
    0x0E34,  # ิ
    0x0E35,  # ี
    0x0E36,  # ึ
    0x0E37,  # ื
    0x0E38,  # ุ
    0x0E39,  # ู
    0x0E48,  # ่
    0x0E49,  # ้
    0x0E4A,  # ๊
    0x0E4B,  # ๋
)


_CMAP_THAI_CACHE={}
_CMAP_THAI_LOCK=threading.RLock()


def font_supports_thai(cmap):
    """Return True iff `cmap` contains Thai consonants plus upper/lower vowels and tone marks."""
    if not cmap:
        return False
    if isinstance(cmap,frozenset):
        cid=id(cmap)
        with _CMAP_THAI_LOCK:
            hit=_CMAP_THAI_CACHE.get(cid)
            if hit is not None and hit[0] is cmap:
                return hit[1]
        res=all(cp in cmap for cp in _THAI_REQUIRED_CODEPOINTS)
        with _CMAP_THAI_LOCK:
            if len(_CMAP_THAI_CACHE)>=1024:
                _CMAP_THAI_CACHE.clear()
            _CMAP_THAI_CACHE[cid]=(cmap,res)
        return res
    return all(cp in cmap for cp in _THAI_REQUIRED_CODEPOINTS)


def compute_safe_dib_margins(font_size, ascent=0, descent=0, extra_pad=0):
    """Return safe (top, bottom, side) DIB margins guaranteeing Thai stacked diacritics and FX never clip.

    Guarantees at least 0.45 * font_size top and 0.35 * font_size bottom (using 0.55 / 0.45 + metric headroom
    and at least 1.0 * font_size) plus any requested Stroke/Outer Glow padding.
    """
    sz=max(6.0,float(font_size or 24))
    asc=max(0.0,float(ascent or 0))
    desc=max(0.0,float(descent or 0))
    fx=max(0,int(math.ceil(float(extra_pad or 0))))
    top=max(int(math.ceil(sz)),int(math.ceil(sz*THAI_SAFE_TOP_RATIO+asc*0.50)))+fx
    bottom=max(int(math.ceil(sz)),int(math.ceil(sz*THAI_SAFE_BOTTOM_RATIO+desc*0.65)))+fx
    side=max(int(math.ceil(sz)),int(math.ceil(sz*THAI_SAFE_SIDE_RATIO+asc*0.25)))+fx
    return top,bottom,side


def choose_ssaa_scale(font_size, scale_override=None):
    """Return SSAA supersampling factor: 3x for small fonts (< 60px), 2x for large fonts (>= 60px)."""
    if scale_override is not None:
        return max(1, min(4, int(scale_override)))
    try:
        sz=float(font_size)
    except (TypeError,ValueError):
        sz=24.0
    return SSAA_SCALE_SMALL if sz<SSAA_SMALL_FONT_THRESHOLD else SSAA_SCALE_LARGE


def pad_rgba_to_scale_multiple(tile_rgba, scale, min_margin_1x=0):
    """Pad an RGBA tile symmetrically so dimensions are exact multiples of `scale`."""
    sc=max(1,int(scale or 1))
    rgba=tile_rgba.convert('RGBA')
    if sc<=1:
        return rgba,rgba.size
    rw,rh=rgba.size
    margin_1x=max(0,int(min_margin_1x))
    w_1x=max(1,int((rw+sc-1)//sc)+margin_1x*2)
    h_1x=max(1,int((rh+sc-1)//sc)+margin_1x*2)
    w_hi=w_1x*sc
    h_hi=h_1x*sc
    if w_hi==rw and h_hi==rh:
        return rgba,(w_1x,h_1x)
    left_pad=(w_hi-rw)//2
    top_pad=(h_hi-rh)//2
    padded=Image.new('RGBA',(w_hi,h_hi),(0,0,0,0))
    padded.paste(rgba,(left_pad,top_pad))
    return padded,(w_1x,h_1x)


def downsample_alpha_f32(alpha_f, target_size):
    """Downsample a float32 alpha field (0..1) to `target_size` using LANCZOS."""
    import numpy as np
    tw,th=max(1,int(target_size[0])),max(1,int(target_size[1]))
    arr=np.ascontiguousarray(alpha_f,dtype=np.float32)
    if arr.shape[1]==tw and arr.shape[0]==th:
        return np.clip(arr,0.0,1.0)
    im_a=Image.fromarray(arr,mode='F')
    out=np.asarray(im_a.resize((tw,th),Image.Resampling.LANCZOS),dtype=np.float32)
    return np.clip(out,0.0,1.0)


def downsample_rgba_premultiplied(tile_rgba, target_size):
    """Downsample RGBA image using premultiplied-alpha float32 LANCZOS to eliminate dark/white halos."""
    import numpy as np
    tw,th=max(1,int(target_size[0])),max(1,int(target_size[1]))
    rgba=tile_rgba.convert('RGBA')
    if rgba.size==(tw,th):
        return rgba
    arr=np.asarray(rgba,dtype=np.float32)
    a=arr[:,:,3]*(1.0/255.0)
    r_pm=Image.fromarray(np.ascontiguousarray(arr[:,:,0]*a,dtype=np.float32),mode='F').resize((tw,th),Image.Resampling.LANCZOS)
    g_pm=Image.fromarray(np.ascontiguousarray(arr[:,:,1]*a,dtype=np.float32),mode='F').resize((tw,th),Image.Resampling.LANCZOS)
    b_pm=Image.fromarray(np.ascontiguousarray(arr[:,:,2]*a,dtype=np.float32),mode='F').resize((tw,th),Image.Resampling.LANCZOS)
    a_rs=Image.fromarray(np.ascontiguousarray(a,dtype=np.float32),mode='F').resize((tw,th),Image.Resampling.LANCZOS)
    a_raw=np.asarray(a_rs,dtype=np.float32)
    aa=np.clip(a_raw,0.0,1.0)
    mask=a_raw>(0.5/255.0)
    safe_a=np.where(mask,a_raw,1.0)
    out=np.zeros((th,tw,4),dtype=np.uint8)
    out[:,:,0]=np.where(mask,np.clip(np.round(np.asarray(r_pm,dtype=np.float32)/safe_a),0.0,255.0),0.0).astype(np.uint8)
    out[:,:,1]=np.where(mask,np.clip(np.round(np.asarray(g_pm,dtype=np.float32)/safe_a),0.0,255.0),0.0).astype(np.uint8)
    out[:,:,2]=np.where(mask,np.clip(np.round(np.asarray(b_pm,dtype=np.float32)/safe_a),0.0,255.0),0.0).astype(np.uint8)
    out[:,:,3]=np.clip(np.round(aa*255.0),0.0,255.0).astype(np.uint8)
    return Image.fromarray(out,mode='RGBA')


def rotate_rgba_premultiplied(tile_rgba, angle_deg):
    """Rotate RGBA image using premultiplied-alpha float32 BICUBIC so rotated edges stay fringe-free."""
    import numpy as np
    rgba=tile_rgba.convert('RGBA')
    if abs(float(angle_deg))<0.05:
        return rgba
    # Add a 4px transparent safety border so BICUBIC filtering never clips extreme Thai tone marks/vowels at corners.
    rgba=ImageOps.expand(rgba,border=4,fill=(0,0,0,0))
    arr=np.asarray(rgba,dtype=np.float32)
    a=arr[:,:,3]*(1.0/255.0)
    rot_ang=-float(angle_deg)
    r_pm=Image.fromarray(np.ascontiguousarray(arr[:,:,0]*a,dtype=np.float32),mode='F').rotate(rot_ang,resample=Image.Resampling.BICUBIC,expand=True,fillcolor=0.0)
    g_pm=Image.fromarray(np.ascontiguousarray(arr[:,:,1]*a,dtype=np.float32),mode='F').rotate(rot_ang,resample=Image.Resampling.BICUBIC,expand=True,fillcolor=0.0)
    b_pm=Image.fromarray(np.ascontiguousarray(arr[:,:,2]*a,dtype=np.float32),mode='F').rotate(rot_ang,resample=Image.Resampling.BICUBIC,expand=True,fillcolor=0.0)
    a_rt=Image.fromarray(np.ascontiguousarray(a,dtype=np.float32),mode='F').rotate(rot_ang,resample=Image.Resampling.BICUBIC,expand=True,fillcolor=0.0)
    a_raw=np.asarray(a_rt,dtype=np.float32)
    aa=np.clip(a_raw,0.0,1.0)
    mask=a_raw>(0.5/255.0)
    safe_a=np.where(mask,a_raw,1.0)
    th,tw=aa.shape
    out=np.zeros((th,tw,4),dtype=np.uint8)
    out[:,:,0]=np.where(mask,np.clip(np.round(np.asarray(r_pm,dtype=np.float32)/safe_a),0.0,255.0),0.0).astype(np.uint8)
    out[:,:,1]=np.where(mask,np.clip(np.round(np.asarray(g_pm,dtype=np.float32)/safe_a),0.0,255.0),0.0).astype(np.uint8)
    out[:,:,2]=np.where(mask,np.clip(np.round(np.asarray(b_pm,dtype=np.float32)/safe_a),0.0,255.0),0.0).astype(np.uint8)
    out[:,:,3]=np.clip(np.round(aa*255.0),0.0,255.0).astype(np.uint8)
    res=Image.fromarray(out,mode='RGBA')
    bb=res.getchannel('A').getbbox()
    return res.crop(bb) if bb else res

WINDOWS_FONT_EXTS=frozenset({'.ttf','.otf','.ttc'})
_FONT_SCAN_LOCK=threading.RLock()
_FONT_SCAN_CACHE={}
_FONT_FACE_META_LOCK=threading.RLock()
_FONT_FACE_META_CACHE={}
_FONT_CMAP_LOCK=threading.RLock()
_FONT_CMAP_CACHE={}
_FALLBACK_FONTS_LOCK=threading.RLock()
_FALLBACK_FONTS_CACHE=None
_FALLBACK_SPANS_LOCK=threading.RLock()
_FALLBACK_SPANS_CACHE={}
_MAX_FALLBACK_SPANS_CACHE=2048
_MAX_FONT_CMAP_CACHE=512
_SYMBOL_FALLBACK_FILES=(
    'seguisym.ttf',
    'arialuni.ttf',
    'NotoSansSymbols2-Regular.ttf',
    'arial.ttf',
    'cambria.ttc',
)


def _font_slug(value):
    return re.sub(r'[^a-z0-9]+','',(value or '').lower())


def windows_font_dirs(extra_dirs=None):
    """Return existing Windows system/user font folders (plus optional extra dirs)."""
    candidates=[]
    user_fonts=Path(os.environ.get('LOCALAPPDATA',''))/'Microsoft'/'Windows'/'Fonts'
    win_fonts=Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts'
    candidates.extend([user_fonts,win_fonts])
    if extra_dirs:
        for d in extra_dirs:
            if d:candidates.append(Path(d))
    out=[];seen=set()
    for d in candidates:
        try:
            if not d.is_dir():continue
            key=os.path.normcase(str(d.resolve()))
            if key not in seen:
                seen.add(key)
                out.append(d.resolve())
        except OSError:
            continue
    return out


def is_allowed_windows_font_path(path, extra_dirs=None):
    """Validate that `path` is an existing font file strictly inside allowed font folders."""
    try:
        resolved=Path(path).resolve()
    except OSError:
        return False
    if not resolved.is_file() or resolved.suffix.lower() not in WINDOWS_FONT_EXTS:
        return False
    roots=list(windows_font_dirs(extra_dirs=extra_dirs))
    local_assets=Path(__file__).resolve().parent/'assets'/'fonts'
    if local_assets.is_dir():
        try:roots.append(local_assets.resolve())
        except OSError:pass
    norm_file=os.path.normcase(str(resolved))
    for root in roots:
        try:
            norm_root=os.path.normcase(str(root.resolve()))
            if os.path.commonpath([norm_file,norm_root])==norm_root:
                return True
        except (OSError,ValueError):
            continue
    return False


def _ttc_font_count(path):
    try:
        with Path(path).open('rb') as fh:
            hdr=fh.read(12)
        if len(hdr)==12 and hdr[:4]==b'ttcf':
            _, _, _, count=struct.unpack('>4sHHI',hdr)
            return max(1,min(64,int(count)))
    except OSError:
        pass
    return 1


def read_windows_font_face(path, font_index=0):
    """Read display/family/PostScript metadata and Thai glyph support from one TTF/OTF/TTC face."""
    p=Path(path).resolve()
    idx=max(0,int(font_index or 0))
    is_ttc=p.suffix.lower()=='.ttc'
    eff_idx=idx if is_ttc else 0
    cache_key=None
    try:
        st=os.stat(p)
        cache_key=(os.path.normcase(str(p)),st.st_mtime_ns,st.st_size,eff_idx)
        with _FONT_FACE_META_LOCK:
            hit=_FONT_FACE_META_CACHE.get(cache_key)
            if hit is not None:
                return dict(hit)
    except OSError:
        pass
    from fontTools.ttLib import TTFont
    kwargs={'lazy':True}
    if is_ttc:
        kwargs['fontNumber']=idx
    with TTFont(p,**kwargs) as font:
        names=font['name']
        typo_family=(names.getDebugName(16) or names.getDebugName(1) or p.stem).strip()
        gdi_family=(names.getDebugName(1) or typo_family).strip()
        subfamily=(names.getDebugName(17) or names.getDebugName(2) or '').strip()
        full_name=(names.getDebugName(4) or '').strip()
        ps_name=(names.getDebugName(6) or _font_slug(full_name or typo_family) or p.stem).strip()
        cmap_set=frozenset((font.getBestCmap() or {}).keys())
        has_thai=font_supports_thai(cmap_set)
    if full_name:
        display_name=full_name
    elif subfamily and subfamily.lower() not in ('regular','normal'):
        display_name=f'{typo_family} {subfamily}'.strip()
    else:
        display_name=typo_family or p.stem
    sub_all=f'{subfamily} {full_name} {ps_name}'.lower()
    is_italic=int('italic' in sub_all or 'oblique' in sub_all)
    is_bold=int('bold' in sub_all)
    is_thin=int('thin' in sub_all or 'light' in sub_all)
    is_black=int('black' in sub_all or 'heavy' in sub_all)
    weight=700 if (is_bold or is_black) else (300 if is_thin else 400)
    meta={
        'name':display_name,
        'family':gdi_family,
        'display_family':typo_family,
        'subfamily':subfamily,
        'postscript':ps_name,
        'path':str(p),
        'font_index':eff_idx,
        'weight':weight,
        'italic':is_italic,
        'has_thai':has_thai,
        'ext':p.suffix.lower(),
    }
    if cache_key is not None:
        with _FONT_CMAP_LOCK:
            _FONT_CMAP_CACHE[cache_key]=cmap_set
            while len(_FONT_CMAP_CACHE)>_MAX_FONT_CMAP_CACHE:
                _FONT_CMAP_CACHE.pop(next(iter(_FONT_CMAP_CACHE)))
        with _FONT_FACE_META_LOCK:
            if len(_FONT_FACE_META_CACHE)>=1024:
                _FONT_FACE_META_CACHE.clear()
            _FONT_FACE_META_CACHE[cache_key]=dict(meta)
    return meta


def _scan_single_font_file(path):
    p=Path(path).resolve()
    st=p.stat()
    if st.st_size<=0 or st.st_size>45_000_000:
        return []
    cache_key=(os.path.normcase(str(p)),st.st_mtime_ns,st.st_size)
    with _FONT_SCAN_LOCK:
        cached=_FONT_SCAN_CACHE.get(cache_key)
        if cached is not None:
            return [dict(item) for item in cached]
    count=_ttc_font_count(p) if p.suffix.lower()=='.ttc' else 1
    faces=[]
    for idx in range(count):
        try:
            faces.append(read_windows_font_face(p,idx))
        except Exception:
            continue
    with _FONT_SCAN_LOCK:
        _FONT_SCAN_CACHE[cache_key]=[dict(item) for item in faces]
    return faces


def scan_windows_fonts(extra_dirs=None, force=False):
    """Scan installed Windows font directories (.ttf/.otf/.ttc) and return deduplicated metadata."""
    if force:
        with _FONT_SCAN_LOCK:
            _FONT_SCAN_CACHE.clear()
    raw=[]
    seen_files=set()
    for root in windows_font_dirs(extra_dirs=extra_dirs):
        try:
            entries=sorted(root.iterdir(),key=lambda x:x.name.casefold())
        except OSError:
            continue
        for p in entries:
            try:
                if not p.is_file() or p.suffix.lower() not in WINDOWS_FONT_EXTS:
                    continue
                rp=p.resolve()
                fkey=os.path.normcase(str(rp))
                if fkey in seen_files:
                    continue
                seen_files.add(fkey)
                raw.extend(_scan_single_font_file(rp))
            except OSError:
                continue
    deduped=[]
    seen_ps_name=set()
    name_counts={}
    for item in raw:
        key=(item['postscript'].casefold(),item['name'].casefold())
        if key in seen_ps_name:
            continue
        seen_ps_name.add(key)
        base_cf=item['name'].casefold()
        name_counts[base_cf]=name_counts.get(base_cf,0)+1
        deduped.append(item)
    used_names=set()
    for item in deduped:
        nm=item['name']
        if name_counts.get(nm.casefold(),0)>1 or nm.casefold() in used_names:
            sub=item.get('subfamily') or ''
            cand=f'{nm} ({sub})' if sub and sub.casefold() not in nm.casefold() else f'{nm} [{item["postscript"]}]'
            if cand.casefold() in used_names:
                cand=f'{nm} [{item["postscript"]}]'
            item['name']=cand
        used_names.add(item['name'].casefold())
    deduped.sort(key=lambda r:(not r['has_thai'],r['name'].casefold()))
    return deduped


def extracted_fonts_cache_dir():
    return Path(os.environ.get('LOCALAPPDATA',str(Path.home())))/'ManhwaOCREditor'/'extracted_fonts'


def extract_font_face_ttf(path, font_index=0, cache_dir=None):
    """Return a browser/Photopea-compatible .ttf/.otf file path, extracting a single face from .ttc if needed."""
    p=Path(path).resolve()
    if p.suffix.lower()!='.ttc':
        return p
    idx=max(0,int(font_index or 0))
    st=p.stat()
    digest=hashlib.sha256(f'{os.path.normcase(str(p))}|{st.st_mtime_ns}|{st.st_size}|{idx}'.encode('utf-8')).hexdigest()[:16]
    out_dir=Path(cache_dir) if cache_dir is not None else extracted_fonts_cache_dir()
    out_dir.mkdir(parents=True,exist_ok=True)
    target=out_dir/f'{digest}_{idx}.ttf'
    if target.is_file() and target.stat().st_size>0:
        return target
    from fontTools.ttLib import TTFont
    tmp=out_dir/f'{digest}_{idx}.{uuid.uuid4().hex[:8]}.tmp'
    try:
        with TTFont(p,fontNumber=idx) as font:
            font.save(str(tmp))
        os.replace(tmp,target)
    finally:
        tmp.unlink(missing_ok=True)
    return target


def get_font_cmap(path, font_index=0):
    """Return a cached frozenset of Unicode codepoints supported by a font file via fontTools."""
    if not path:
        return frozenset()
    try:
        raw_str=os.fspath(path)
        abs_p=os.path.abspath(raw_str)
        st=os.stat(abs_p)
    except OSError:
        return frozenset()
    is_ttc=abs_p.lower().endswith('.ttc')
    idx=max(0,int(font_index or 0)) if is_ttc else 0
    cache_key=(os.path.normcase(abs_p),st.st_mtime_ns,st.st_size,idx)
    with _FONT_CMAP_LOCK:
        hit=_FONT_CMAP_CACHE.get(cache_key)
        if hit is not None:
            return hit
    try:
        from fontTools.ttLib import TTFont
        kwargs={'lazy':True}
        if is_ttc:
            kwargs['fontNumber']=idx
        with TTFont(abs_p,**kwargs) as font:
            cmap=frozenset((font.getBestCmap() or {}).keys())
    except Exception:
        cmap=frozenset()
    with _FONT_CMAP_LOCK:
        _FONT_CMAP_CACHE[cache_key]=cmap
        while len(_FONT_CMAP_CACHE)>_MAX_FONT_CMAP_CACHE:
            _FONT_CMAP_CACHE.pop(next(iter(_FONT_CMAP_CACHE)))
    return cmap


def discover_symbol_fallback_fonts(force=False):
    """Discover installed Windows symbol fallback fonts (seguisym.ttf, arial.ttf, etc.) with cached cmaps."""
    global _FALLBACK_FONTS_CACHE
    with _FALLBACK_FONTS_LOCK:
        if not force and _FALLBACK_FONTS_CACHE is not None:
            return _FALLBACK_FONTS_CACHE
    search_dirs=list(windows_font_dirs())
    local_assets=Path(__file__).resolve().parent/'assets'/'fonts'
    if local_assets.is_dir():
        search_dirs.append(local_assets.resolve())
    found=[]
    seen=set()
    for fname in _SYMBOL_FALLBACK_FILES:
        target_cf=fname.casefold()
        for root in search_dirs:
            cand=root/fname
            if not cand.is_file():
                if os.name=='nt':
                    continue
                try:
                    cand=next((x for x in root.iterdir() if x.is_file() and x.name.casefold()==target_cf),None)
                except OSError:
                    cand=None
            if cand is None or not cand.is_file():
                continue
            rp=cand.resolve()
            norm=os.path.normcase(str(rp))
            if norm in seen:
                break
            seen.add(norm)
            try:
                meta=read_windows_font_face(rp,0)
                cmap=get_font_cmap(rp,0)
                if cmap:
                    entry=dict(meta)
                    entry['cmap']=cmap
                    found.append(entry)
                    break
            except Exception:
                continue
    with _FALLBACK_FONTS_LOCK:
        _FALLBACK_FONTS_CACHE=found
    return found


def find_fallback_font_for_char(ch, primary_cmap=None, fallback_fonts=None):
    """Return the highest-priority fallback font dict covering BMP symbol `ch`, or None."""
    if not ch or ch.isspace():
        return None
    cp=ord(ch)
    if cp>0xFFFF:
        return None
    # Never route Thai letters/vowels/tone marks through symbol fallback fonts (e.g. Arial/Segoe Symbol),
    # because splitting Thai clusters breaks Uniscribe diacritic stacking and drops vowels.
    if 0x0E00<=cp<=0x0E7F:
        return None
    if primary_cmap is not None and cp in primary_cmap:
        return None
    fonts=discover_symbol_fallback_fonts() if fallback_fonts is None else fallback_fonts
    for fb in fonts:
        if cp in fb.get('cmap',()):
            return fb
    return None


def split_text_font_runs(text, primary_path=None, primary_postscript='', primary_cmap=None, fallback_fonts=None):
    """Split `text` into contiguous runs switching to a fallback font only for unsupported glyphs."""
    if not text:
        return []
    cmap=primary_cmap if primary_cmap is not None else (get_font_cmap(primary_path) if primary_path else frozenset())
    if not cmap:
        return [{
            'start':0,
            'end':len(text),
            'text':text,
            'fallback':False,
            'font':None,
            'postscript':primary_postscript,
        }]
    # Fast path: check if every non-space char is already covered by primary cmap (or Thai range).
    has_missing=False
    for ch in text:
        if not ch.isspace():
            cp=ord(ch)
            if cp<=0xFFFF and not (0x0E00<=cp<=0x0E7F) and cp not in cmap:
                has_missing=True
                break
    if not has_missing:
        return [{
            'start':0,
            'end':len(text),
            'text':text,
            'fallback':False,
            'font':None,
            'postscript':primary_postscript,
        }]
    fonts=discover_symbol_fallback_fonts() if fallback_fonts is None else fallback_fonts
    runs=[]
    for idx,ch in enumerate(text):
        fb=None
        if not ch.isspace() and ord(ch) not in cmap:
            fb=find_fallback_font_for_char(ch,primary_cmap=cmap,fallback_fonts=fonts)
        fb_ps=fb['postscript'] if fb is not None else primary_postscript
        is_fb=fb is not None
        if runs and runs[-1]['fallback']==is_fb and runs[-1]['postscript']==fb_ps:
            runs[-1]['end']=idx+1
            runs[-1]['text']+=ch
        else:
            runs.append({
                'start':idx,
                'end':idx+1,
                'text':ch,
                'fallback':is_fb,
                'font':fb,
                'postscript':fb_ps,
            })
    return runs


def compute_font_fallback_spans(text, primary_path=None, primary_postscript='', primary_cmap=None, fallback_fonts=None, inline_font_ranges=None):
    """Return UTF-16 indexed fallback font spans for PSD TextStyleRange (`Txtt`)."""
    if not text:
        return []
    cache_key=None
    if primary_cmap is None and fallback_fonts is None and not inline_font_ranges:
        p_norm=os.path.normcase(os.path.abspath(os.fspath(primary_path))) if primary_path else ''
        cache_key=(text,p_norm,str(primary_postscript or ''))
        with _FALLBACK_SPANS_LOCK:
            hit=_FALLBACK_SPANS_CACHE.get(cache_key)
            if hit is not None:
                return [dict(s) for s in hit]
    if not inline_font_ranges:
        runs=split_text_font_runs(
            text,
            primary_path=primary_path,
            primary_postscript=primary_postscript,
            primary_cmap=primary_cmap,
            fallback_fonts=fallback_fonts,
        )
    else:
        base_cmap=primary_cmap if primary_cmap is not None else (get_font_cmap(primary_path) if primary_path else frozenset())
        fonts=None
        range_cmaps=[]
        for rng in inline_font_ranges:
            if not isinstance(rng,dict):
                continue
            r_cmap=rng.get('cmap')
            if r_cmap is None and rng.get('path'):
                r_cmap=get_font_cmap(rng['path'])
            range_cmaps.append((int(rng.get('start',0)),int(rng.get('end',0)),r_cmap,str(rng.get('postscript') or primary_postscript)))
        runs=[]
        for idx,ch in enumerate(text):
            eff_cmap=base_cmap
            eff_ps=primary_postscript
            for rs,re_i,rc,rps in range_cmaps:
                if rs<=idx<re_i:
                    eff_cmap=rc
                    eff_ps=rps
            fb=None
            if not ch.isspace() and eff_cmap and ord(ch) not in eff_cmap:
                if fonts is None:
                    fonts=discover_symbol_fallback_fonts() if fallback_fonts is None else fallback_fonts
                fb=find_fallback_font_for_char(ch,primary_cmap=eff_cmap,fallback_fonts=fonts)
            fb_ps=fb['postscript'] if fb is not None else eff_ps
            is_fb=fb is not None
            if runs and runs[-1]['fallback']==is_fb and runs[-1]['postscript']==fb_ps:
                runs[-1]['end']=idx+1
                runs[-1]['text']+=ch
            else:
                runs.append({
                    'start':idx,
                    'end':idx+1,
                    'text':ch,
                    'fallback':is_fb,
                    'font':fb,
                    'postscript':fb_ps,
                })
    if not any(r['fallback'] for r in runs):
        if cache_key is not None:
            with _FALLBACK_SPANS_LOCK:
                if len(_FALLBACK_SPANS_CACHE)>=_MAX_FALLBACK_SPANS_CACHE:
                    _FALLBACK_SPANS_CACHE.pop(next(iter(_FALLBACK_SPANS_CACHE)))
                _FALLBACK_SPANS_CACHE[cache_key]=()
        return []
    u16=[0]
    acc=0
    for ch in text:
        acc+=2 if ord(ch)>0xFFFF else 1
        u16.append(acc)
    spans=[]
    for r in runs:
        if not r['fallback'] or not r['font']:
            continue
        fb=r['font']
        fb_path=fb['path']
        if str(fb_path).lower().endswith('.ttc'):
            try:
                fb_path=str(extract_font_face_ttf(fb_path,int(fb.get('font_index',0) or 0)))
            except Exception:
                pass
        spans.append({
            'start':u16[r['start']],
            'end':u16[r['end']],
            'font':fb['postscript'],
            'font_path':str(fb_path),
            'family':fb.get('family',''),
        })
    if cache_key is not None:
        with _FALLBACK_SPANS_LOCK:
            if len(_FALLBACK_SPANS_CACHE)>=_MAX_FALLBACK_SPANS_CACHE:
                _FALLBACK_SPANS_CACHE.pop(next(iter(_FALLBACK_SPANS_CACHE)))
            _FALLBACK_SPANS_CACHE[cache_key]=tuple(dict(s) for s in spans)
    return spans


class SIZE(c.Structure):
    _fields_=[('cx',w.LONG),('cy',w.LONG)]


class TEXTMETRICW(c.Structure):
    _fields_=[
        ('tmHeight',w.LONG),('tmAscent',w.LONG),('tmDescent',w.LONG),
        ('tmInternalLeading',w.LONG),('tmExternalLeading',w.LONG),
        ('tmAveCharWidth',w.LONG),('tmMaxCharWidth',w.LONG),
        ('tmWeight',w.LONG),('tmOverhang',w.LONG),
        ('tmDigitizedAspectX',w.LONG),('tmDigitizedAspectY',w.LONG),
        ('tmFirstChar',w.WCHAR),('tmLastChar',w.WCHAR),
        ('tmDefaultChar',w.WCHAR),('tmBreakChar',w.WCHAR),
        ('tmItalic',w.BYTE),('tmUnderlined',w.BYTE),('tmStruckOut',w.BYTE),
        ('tmPitchAndFamily',w.BYTE),('tmCharSet',w.BYTE),
    ]


class BITMAPINFOHEADER(c.Structure):
    _fields_=[('size',w.DWORD),('width',w.LONG),('height',w.LONG),('planes',w.WORD),
              ('bits',w.WORD),('compression',w.DWORD),('image_size',w.DWORD),
              ('x',w.LONG),('y',w.LONG),('used',w.DWORD),('important',w.DWORD)]


class TextRenderer:
    def __init__(self,size,font_path,family='TH Sarabun New',weight=700,italic=0):
        if os.name!='nt':raise RuntimeError('การจัดอักษรไทยรุ่นนี้ใช้ Windows Uniscribe')
        self.size=int(size);self.cache={};self.dc=None;self.font=None;self.oldfont=None
        self.family=str(family or 'TH Sarabun New')
        self.weight=int(weight);self.italic=1 if italic else 0
        self._fallback_hfonts={}
        self._fallback_added=[]
        self._styled_hfonts={}
        self._styled_added=set()
        self.g=c.WinDLL('gdi32');self.u=c.WinDLL('usp10')
        def bind(dll,name,args,result):
            f=getattr(dll,name);f.argtypes=args;f.restype=result;return f
        ptr=c.c_void_p;integer=c.c_int
        bind(self.g,'CreateCompatibleDC',[ptr],ptr)
        bind(self.g,'DeleteDC',[ptr],w.BOOL)
        bind(self.g,'AddFontResourceExW',[w.LPCWSTR,w.DWORD,ptr],integer)
        bind(self.g,'RemoveFontResourceExW',[w.LPCWSTR,w.DWORD,ptr],w.BOOL)
        bind(self.g,'CreateFontW',[integer]*5+[w.DWORD]*8+[w.LPCWSTR],ptr)
        bind(self.g,'SelectObject',[ptr,ptr],ptr)
        bind(self.g,'DeleteObject',[ptr],w.BOOL)
        bind(self.g,'SetBkMode',[ptr,integer],integer)
        bind(self.g,'SetTextColor',[ptr,w.DWORD],w.DWORD)
        bind(self.g,'CreateDIBSection',[ptr,ptr,w.UINT,c.POINTER(ptr),ptr,w.DWORD],ptr)
        bind(self.g,'GetTextMetricsW',[ptr,c.POINTER(TEXTMETRICW)],w.BOOL)
        bind(self.g,'GdiFlush',[],w.BOOL)
        bind(self.u,'ScriptStringAnalyse',[ptr,ptr,integer,integer,integer,w.DWORD,integer]+[ptr]*6,w.LONG)
        bind(self.u,'ScriptString_pSize',[ptr],c.POINTER(SIZE))
        bind(self.u,'ScriptStringCPtoX',[ptr,integer,w.BOOL,c.POINTER(integer)],w.LONG)
        bind(self.u,'ScriptStringOut',[ptr,integer,integer,w.UINT,ptr,integer,integer,w.BOOL],w.LONG)
        bind(self.u,'ScriptStringFree',[c.POINTER(ptr)],w.LONG)
        self.font_path=str(font_path)
        self.primary_cmap=get_font_cmap(self.font_path)
        self.primary_ascent=self.size
        self.primary_descent=max(1,self.size//4)
        self.primary_height=self.size
        self.added=self.g.AddFontResourceExW(self.font_path,0x10,None)
        try:
            self.dc=self.g.CreateCompatibleDC(None)
            self.font=self.g.CreateFontW(-self.size,0,0,0,self.weight,self.italic,0,0,1,0,0,4,0,family)
            if not self.dc or not self.font:raise RuntimeError('สร้างตัววาดฟอนต์ไม่สำเร็จ')
            self.oldfont=self.g.SelectObject(self.dc,self.font)
            self.g.SetBkMode(self.dc,1);self.g.SetTextColor(self.dc,0)
            tm=TEXTMETRICW()
            if self.g.GetTextMetricsW(self.dc,c.byref(tm)):
                self.primary_ascent=int(tm.tmAscent)
                self.primary_descent=int(tm.tmDescent)
                self.primary_height=int(tm.tmHeight)
        except Exception:self.close();raise

    def _get_styled_hfont(self,font_meta=None,size_px=None):
        sz_i=max(6,min(MAX_RENDER_FONT_SIZE,int(round(float(size_px if size_px is not None else self.size)))))
        if font_meta is None and sz_i==self.size:
            return self.font,self.primary_ascent,self.primary_descent,self.primary_height
        if font_meta is None:
            fp=self.font_path
            fam=self.family
            wt=self.weight
            it=self.italic
        else:
            fp=str(font_meta.get('path') or '')
            fam=str(font_meta.get('family') or self.family)
            wt=int(font_meta.get('weight',400) or 400)
            it=1 if font_meta.get('italic') else 0
        key=(fp,fam,wt,it,sz_i)
        cached=self._styled_hfonts.get(key)
        if cached is not None:
            return cached
        if fp and fp!=self.font_path and fp not in self._styled_added and Path(fp).is_file():
            if self.g.AddFontResourceExW(fp,0x10,None):
                self._styled_added.add(fp)
        hfont=self.g.CreateFontW(-sz_i,0,0,0,wt,it,0,0,1,0,0,4,0,fam)
        if not hfont:
            return self.font,self.primary_ascent,self.primary_descent,self.primary_height
        prev=self.g.SelectObject(self.dc,hfont)
        tm=TEXTMETRICW()
        ascent=sz_i
        descent=max(1,sz_i//4)
        height=sz_i
        if self.g.GetTextMetricsW(self.dc,c.byref(tm)):
            ascent=int(tm.tmAscent)
            descent=int(tm.tmDescent)
            height=int(tm.tmHeight)
        self.g.SelectObject(self.dc,prev)
        res=(hfont,ascent,descent,height)
        self._styled_hfonts[key]=res
        return res

    def _get_fallback_hfont(self,fb_meta):
        key=str(fb_meta.get('postscript') or fb_meta.get('family') or fb_meta.get('path') or '')
        cached=self._fallback_hfonts.get(key)
        if cached is not None:
            return cached
        fb_path=str(fb_meta.get('path') or '')
        if fb_path and Path(fb_path).is_file():
            if self.g.AddFontResourceExW(fb_path,0x10,None):
                self._fallback_added.append(fb_path)
        fb_family=str(fb_meta.get('family') or 'Segoe UI Symbol')
        fb_weight=int(fb_meta.get('weight',400) or 400)
        hfont=self.g.CreateFontW(-self.size,0,0,0,fb_weight,0,0,0,1,0,0,4,0,fb_family)
        if not hfont:
            return self.font,self.primary_ascent
        prev=self.g.SelectObject(self.dc,hfont)
        tm=TEXTMETRICW()
        ascent=self.primary_ascent
        if self.g.GetTextMetricsW(self.dc,c.byref(tm)):
            ascent=int(tm.tmAscent)
        self.g.SelectObject(self.dc,prev)
        self._fallback_hfonts[key]=(hfont,ascent)
        return hfont,ascent

    def _line_runs(self,text):
        if not text or not self.primary_cmap:
            return None
        if not any((not ch.isspace() and ord(ch) not in self.primary_cmap) for ch in text):
            return None
        runs=split_text_font_runs(text,self.font_path,primary_cmap=self.primary_cmap)
        if not any(r['fallback'] for r in runs):
            return None
        return runs

    def analyse(self,text):
        buffer=c.create_unicode_buffer(text or ' ')
        length=len((text or ' ').encode('utf-16-le'))//2
        analysis=c.c_void_p()
        result=self.u.ScriptStringAnalyse(self.dc,buffer,length,length*2+16,-1,0x80,0,
            None,None,None,None,None,c.byref(analysis))
        if result!=0:raise RuntimeError(f'ฟอนต์ไม่รองรับข้อความ หรือจัดอักษรไม่สำเร็จ ({result})')
        return analysis

    def _measure_single(self,text):
        analysis=self.analyse(text)
        try:
            size=self.u.ScriptString_pSize(analysis).contents
            return (size.cx if text else 0,size.cy)
        finally:
            self.u.ScriptStringFree(c.byref(analysis))

    def measure(self,text):
        if text not in self.cache:
            runs=self._line_runs(text)
            if runs is None:
                self.cache[text]=self._measure_single(text)
            else:
                total_w=0
                max_h=0
                try:
                    for run in runs:
                        if run['fallback'] and run['font']:
                            hf,_=self._get_fallback_hfont(run['font'])
                            self.g.SelectObject(self.dc,hf)
                        else:
                            self.g.SelectObject(self.dc,self.font)
                        rw,rh=self._measure_single(run['text'])
                        total_w+=rw
                        if rh>max_h:max_h=rh
                finally:
                    self.g.SelectObject(self.dc,self.font)
                self.cache[text]=(total_w,max_h or self.size)
        return self.cache[text]

    def _draw_line_runs(self,line,x0,y0,lh,spacing,width,height,spans_for_line=None,rgb_arr=None,band_y0=None,band_y1=None):
        runs=self._line_runs(line)
        eff_y0=max(0,y0-max(2,self.size//2)) if band_y0 is None else max(0,min(height,int(band_y0)))
        eff_y1=min(height,y0+max(lh,spacing)+max(2,self.size//2)) if band_y1 is None else max(0,min(height,int(band_y1)))
        if runs is None:
            analysis=self.analyse(line)
            try:
                if self.u.ScriptStringOut(analysis,x0,y0,0,None,0,0,False)!=0:
                    raise RuntimeError('วาดตัวอักษรไม่สำเร็จ')
                if spans_for_line and rgb_arr is not None:
                    u16_offsets=[0]
                    acc=0
                    for ch in line:
                        acc+=2 if ord(ch)>0xFFFF else 1
                        u16_offsets.append(acc)
                    n_chars=len(line)
                    for s_idx,e_idx,sp_rgb in spans_for_line:
                        s_c=max(0,min(n_chars,int(s_idx)))
                        e_c=max(0,min(n_chars,int(e_idx)))
                        if e_c<=s_c:
                            continue
                        cp_s=u16_offsets[s_c]
                        cp_e=max(cp_s,u16_offsets[e_c]-1)
                        xs=c.c_int(0);xe=c.c_int(0)
                        r1=self.u.ScriptStringCPtoX(analysis,cp_s,False,c.byref(xs))
                        r2=self.u.ScriptStringCPtoX(analysis,cp_e,True,c.byref(xe))
                        if r1==0 and r2==0:
                            px0=max(0,min(width,x0+min(xs.value,xe.value)))
                            px1=max(0,min(width,x0+max(xs.value,xe.value)))
                            if px1>px0 and eff_y1>eff_y0:
                                rgb_arr[eff_y0:eff_y1,px0:px1,0]=max(0,min(255,int(sp_rgb[0])))
                                rgb_arr[eff_y0:eff_y1,px0:px1,1]=max(0,min(255,int(sp_rgb[1])))
                                rgb_arr[eff_y0:eff_y1,px0:px1,2]=max(0,min(255,int(sp_rgb[2])))
            finally:
                self.u.ScriptStringFree(c.byref(analysis))
            return

        cur_x=x0
        try:
            for run in runs:
                rtxt=run['text']
                if not rtxt:
                    continue
                if run['fallback'] and run['font']:
                    hf,fb_asc=self._get_fallback_hfont(run['font'])
                    self.g.SelectObject(self.dc,hf)
                    ry=y0+(self.primary_ascent-fb_asc)
                else:
                    self.g.SelectObject(self.dc,self.font)
                    ry=y0
                analysis=self.analyse(rtxt)
                try:
                    rsize=self.u.ScriptString_pSize(analysis).contents
                    rw=int(rsize.cx)
                    if self.u.ScriptStringOut(analysis,cur_x,ry,0,None,0,0,False)!=0:
                        raise RuntimeError('วาดตัวอักษรไม่สำเร็จ')
                    if spans_for_line and rgb_arr is not None:
                        u16_offsets=[0]
                        acc=0
                        for ch in rtxt:
                            acc+=2 if ord(ch)>0xFFFF else 1
                            u16_offsets.append(acc)
                        r_start=run['start'];r_end=run['end']
                        for s_idx,e_idx,sp_rgb in spans_for_line:
                            ov_s=max(r_start,int(s_idx))
                            ov_e=min(r_end,int(e_idx))
                            if ov_e<=ov_s:
                                continue
                            cp_s=u16_offsets[ov_s-r_start]
                            cp_e=max(cp_s,u16_offsets[ov_e-r_start]-1)
                            xs=c.c_int(0);xe=c.c_int(0)
                            r1=self.u.ScriptStringCPtoX(analysis,cp_s,False,c.byref(xs))
                            r2=self.u.ScriptStringCPtoX(analysis,cp_e,True,c.byref(xe))
                            if r1==0 and r2==0:
                                px0=max(0,min(width,cur_x+min(xs.value,xe.value)))
                                px1=max(0,min(width,cur_x+max(xs.value,xe.value)))
                                if px1>px0 and eff_y1>eff_y0:
                                    rgb_arr[eff_y0:eff_y1,px0:px1,0]=max(0,min(255,int(sp_rgb[0])))
                                    rgb_arr[eff_y0:eff_y1,px0:px1,1]=max(0,min(255,int(sp_rgb[1])))
                                    rgb_arr[eff_y0:eff_y1,px0:px1,2]=max(0,min(255,int(sp_rgb[2])))
                finally:
                    self.u.ScriptStringFree(c.byref(analysis))
                cur_x+=rw
        finally:
            self.g.SelectObject(self.dc,self.font)

    def render(self,lines):
        spacing=round(self.size*1.2)
        sizes=[self.measure(line) for line in lines]
        max_w=max((v[0] for v in sizes),default=0)
        max_h=max(max((v[1] for v in sizes),default=self.size),self.primary_height)
        top_pad,bot_pad,side_pad=compute_safe_dib_margins(self.size,self.primary_ascent,self.primary_descent)
        width=max(2,max_w+side_pad*2)
        height=max(2,top_pad+(len(lines)-1)*spacing+max_h+bot_pad)
        if width*height>MAX_RENDER_DIB_PIXELS:raise ValueError('พื้นที่ข้อความใหญ่เกินไป')
        header=BITMAPINFOHEADER(c.sizeof(BITMAPINFOHEADER),width,-height,1,32,0,0,0,0,0,0)
        bits=c.c_void_p();bitmap=self.g.CreateDIBSection(self.dc,c.byref(header),0,c.byref(bits),None,0)
        if not bitmap:raise RuntimeError('สร้างภาพตัวอย่างข้อความไม่สำเร็จ')
        previous=self.g.SelectObject(self.dc,bitmap)
        try:
            c.memset(bits,255,width*height*4)
            for index,line in enumerate(lines):
                if not line:continue
                lw,lh=sizes[index]
                self._draw_line_runs(line,side_pad+(max_w-lw)//2,top_pad+index*spacing,lh,spacing,width,height)
            self.g.GdiFlush()
            rgb=Image.frombytes('RGB',(width,height),c.string_at(bits,width*height*4),'raw','BGRX')
            alpha=rgb.getchannel('R').point(lambda x:255-x)
            box=alpha.getbbox()
            if box is None:raise ValueError('ข้อความไม่มีตัวอักษรที่วาดได้')
            tile=Image.new('RGBA',(width,height),(0,0,0,0));tile.putalpha(alpha)
            return tile.crop(box)
        finally:
            self.g.SelectObject(self.dc,previous);self.g.DeleteObject(bitmap)

    def _build_styled_line_runs(self,line,spans_for_line):
        """Split a single line into shaping runs grouped by effective (font, size_px), with symbol fallback."""
        if not line:
            return []
        fallback_fonts=None
        runs=[]
        for idx,ch in enumerate(line):
            # Keep Thai combining vowels/tone marks in the same shaping run as their base consonant so Uniscribe
            # always stacks diacritics properly and never drops or detaches them.
            if ch in _THAI_COMBINING_MARKS and runs and runs[-1]['text'] and not runs[-1]['text'][-1].isspace():
                prev_meta=runs[-1]['font_meta']
                prev_cmap=(prev_meta.get('cmap') if prev_meta is not None else self.primary_cmap)
                if prev_cmap is None and prev_meta is not None and prev_meta.get('path'):
                    prev_cmap=get_font_cmap(prev_meta['path'])
                if not prev_cmap or ord(ch) in prev_cmap:
                    runs[-1]['end']=idx+1
                    runs[-1]['text']+=ch
                    continue
            eff_size=self.size
            eff_meta=None
            for sp in (spans_for_line or ()):
                if isinstance(sp,dict):
                    if int(sp.get('start',0))<=idx<int(sp.get('end',0)):
                        if sp.get('size') is not None:
                            eff_size=max(6,min(MAX_RENDER_FONT_SIZE,int(round(float(sp['size'])))))
                        if sp.get('font_meta') is not None:
                            eff_meta=sp['font_meta']
            eff_cmap=(eff_meta.get('cmap') if eff_meta is not None else self.primary_cmap)
            if eff_cmap is None and eff_meta is not None and eff_meta.get('path'):
                eff_cmap=get_font_cmap(eff_meta['path'])
            fb_meta=None
            if not ch.isspace() and eff_cmap and ord(ch) not in eff_cmap:
                if fallback_fonts is None:
                    fallback_fonts=discover_symbol_fallback_fonts()
                fb_meta=find_fallback_font_for_char(ch,primary_cmap=eff_cmap,fallback_fonts=fallback_fonts)
            use_meta=fb_meta if fb_meta is not None else eff_meta
            if use_meta is None:
                fkey=('__primary__',eff_size)
            else:
                fkey=(str(use_meta.get('path') or ''),str(use_meta.get('family') or ''),int(use_meta.get('weight',400) or 400),1 if use_meta.get('italic') else 0,eff_size)
            if runs and runs[-1]['fkey']==fkey:
                runs[-1]['end']=idx+1
                runs[-1]['text']+=ch
            else:
                runs.append({
                    'start':idx,
                    'end':idx+1,
                    'text':ch,
                    'fkey':fkey,
                    'font_meta':use_meta,
                    'size':eff_size,
                })
        return runs

    def _render_rich_styled(self,lines,align,base_color,line_spans):
        """Render lines with mixed inline font/size/color spans, sharing baseline per line and Auto Leading 120%."""
        import numpy as np
        line_runs_list=[]
        line_metrics=[]
        max_any_size=self.size
        max_any_asc=self.primary_ascent
        max_any_desc=self.primary_descent
        try:
            for li,line in enumerate(lines):
                spans_l=(line_spans[li] if (line_spans and li<len(line_spans)) else None)
                sruns=self._build_styled_line_runs(line,spans_l)
                measured_runs=[]
                total_w=0
                max_asc=self.primary_ascent
                max_desc=self.primary_descent
                max_sz=self.size
                for r in sruns:
                    hf,asc,desc,ht=self._get_styled_hfont(r['font_meta'],r['size'])
                    self.g.SelectObject(self.dc,hf)
                    rw,rh=self._measure_single(r['text'])
                    r['hfont']=hf
                    r['ascent']=asc
                    r['descent']=desc
                    r['height']=ht
                    r['rw']=int(rw)
                    r['rh']=int(rh)
                    measured_runs.append(r)
                    total_w+=int(rw)
                    if asc>max_asc:max_asc=asc
                    if desc>max_desc:max_desc=desc
                    if r['size']>max_sz:max_sz=r['size']
                if max_sz>max_any_size:
                    max_any_size=max_sz
                if max_asc>max_any_asc:
                    max_any_asc=max_asc
                if max_desc>max_any_desc:
                    max_any_desc=max_desc
                line_runs_list.append(measured_runs)
                line_metrics.append({
                    'width':total_w,
                    'ascent':max_asc,
                    'descent':max_desc,
                    'max_size':max_sz,
                    'leading':max(round(self.size*1.2),round(max_sz*1.2)),
                })
        finally:
            self.g.SelectObject(self.dc,self.font)

        max_w=max((m['width'] for m in line_metrics),default=0)
        top_pad,bot_pad,side_pad=compute_safe_dib_margins(max_any_size,max_any_asc,max_any_desc)
        baselines=[]
        for li,m in enumerate(line_metrics):
            if li==0:
                baselines.append(top_pad+m['ascent'])
            else:
                baselines.append(baselines[-1]+m['leading'])
        width=max(2,max_w+side_pad*2)
        max_bottom=max(baselines[li]+line_metrics[li]['descent'] for li in range(len(lines)))
        height=max(2,max_bottom+bot_pad)
        if width*height>MAX_RENDER_DIB_PIXELS:
            raise ValueError('พื้นที่ข้อความใหญ่เกินไป')
        header=BITMAPINFOHEADER(c.sizeof(BITMAPINFOHEADER),width,-height,1,32,0,0,0,0,0,0)
        bits=c.c_void_p();bitmap=self.g.CreateDIBSection(self.dc,c.byref(header),0,c.byref(bits),None,0)
        if not bitmap:
            raise RuntimeError('สร้างภาพข้อความไม่สำเร็จ')
        previous=self.g.SelectObject(self.dc,bitmap)
        rgb_arr=np.empty((height,width,3),dtype=np.uint8)
        rgb_arr[:,:,0]=max(0,min(255,int(base_color[0])))
        rgb_arr[:,:,1]=max(0,min(255,int(base_color[1])))
        rgb_arr[:,:,2]=max(0,min(255,int(base_color[2])))
        try:
            c.memset(bits,255,width*height*4)
            for li,line in enumerate(lines):
                if not line:
                    continue
                m=line_metrics[li]
                lw=m['width']
                if align=='left':
                    x0=side_pad
                elif align=='right':
                    x0=side_pad+(max_w-lw)
                else:
                    x0=side_pad+(max_w-lw)//2
                base_y=baselines[li]
                if li==0:
                    band_y0=0
                else:
                    prev_m=line_metrics[li-1]
                    mid_prev=(baselines[li-1]+prev_m['descent']+base_y-m['ascent'])//2
                    band_y0=max(0,min(base_y-m['ascent'],mid_prev))
                if li+1>=len(lines):
                    band_y1=height
                else:
                    next_m=line_metrics[li+1]
                    mid_next=(base_y+m['descent']+baselines[li+1]-next_m['ascent'])//2
                    band_y1=min(height,max(base_y+m['descent'],mid_next))
                spans_l=(line_spans[li] if (line_spans and li<len(line_spans)) else None)
                color_spans_l=[]
                if spans_l:
                    for sp in spans_l:
                        if isinstance(sp,dict) and sp.get('color') is not None:
                            color_spans_l.append((int(sp['start']),int(sp['end']),sp['color']))
                        elif isinstance(sp,(tuple,list)) and len(sp)>=3:
                            color_spans_l.append((int(sp[0]),int(sp[1]),sp[2]))
                cur_x=x0
                try:
                    for r in line_runs_list[li]:
                        rtxt=r['text']
                        if not rtxt:
                            continue
                        self.g.SelectObject(self.dc,r['hfont'])
                        ry=base_y-r['ascent']
                        analysis=self.analyse(rtxt)
                        try:
                            if self.u.ScriptStringOut(analysis,cur_x,ry,0,None,0,0,False)!=0:
                                raise RuntimeError('วาดตัวอักษรไม่สำเร็จ')
                            if color_spans_l:
                                u16_offsets=[0]
                                acc=0
                                for ch in rtxt:
                                    acc+=2 if ord(ch)>0xFFFF else 1
                                    u16_offsets.append(acc)
                                r_start=r['start'];r_end=r['end']
                                for s_idx,e_idx,sp_rgb in color_spans_l:
                                    ov_s=max(r_start,s_idx)
                                    ov_e=min(r_end,e_idx)
                                    if ov_e<=ov_s:
                                        continue
                                    cp_s=u16_offsets[ov_s-r_start]
                                    cp_e=max(cp_s,u16_offsets[ov_e-r_start]-1)
                                    xs=c.c_int(0);xe=c.c_int(0)
                                    r1=self.u.ScriptStringCPtoX(analysis,cp_s,False,c.byref(xs))
                                    r2=self.u.ScriptStringCPtoX(analysis,cp_e,True,c.byref(xe))
                                    if r1==0 and r2==0:
                                        px0=max(0,min(width,cur_x+min(xs.value,xe.value)))
                                        px1=max(0,min(width,cur_x+max(xs.value,xe.value)))
                                        if px1>px0 and band_y1>band_y0:
                                            rgb_arr[band_y0:band_y1,px0:px1,0]=max(0,min(255,int(sp_rgb[0])))
                                            rgb_arr[band_y0:band_y1,px0:px1,1]=max(0,min(255,int(sp_rgb[1])))
                                            rgb_arr[band_y0:band_y1,px0:px1,2]=max(0,min(255,int(sp_rgb[2])))
                        finally:
                            self.u.ScriptStringFree(c.byref(analysis))
                        cur_x+=r['rw']
                finally:
                    self.g.SelectObject(self.dc,self.font)
            self.g.GdiFlush()
            raw_rgb=Image.frombytes('RGB',(width,height),c.string_at(bits,width*height*4),'raw','BGRX')
            alpha=raw_rgb.getchannel('R').point(lambda x:255-x)
            box=alpha.getbbox()
            if box is None:
                raise ValueError('ข้อความไม่มีตัวอักษรที่วาดได้')
            tile=Image.fromarray(rgb_arr,mode='RGB').convert('RGBA')
            tile.putalpha(alpha)
            return tile.crop(box)
        finally:
            self.g.SelectObject(self.dc,previous);self.g.DeleteObject(bitmap)

    @staticmethod
    def _scale_line_spans(line_spans, factor):
        if not line_spans or factor==1:
            return line_spans
        out=[]
        for ls in line_spans:
            if not ls:
                out.append(ls)
                continue
            row=[]
            for sp in ls:
                if isinstance(sp,dict):
                    nsp=dict(sp)
                    if nsp.get('size') is not None:
                        nsp['size']=float(nsp['size'])*factor
                    row.append(nsp)
                else:
                    row.append(sp)
            out.append(row)
        return out

    def render_rich(self,lines,alignment='center',base_color=(0,0,0),line_spans=None,ssaa='auto'):
        """Render shaped Thai lines with alignment, base RGB color, Auto Leading 120%, per-line style spans, and optional SSAA."""
        import numpy as np
        if not lines:
            raise ValueError('ไม่มีข้อความสำหรับเรนเดอร์')
        if ssaa=='auto' or ssaa is None:
            eff_scale=choose_ssaa_scale(self.size) if self.size<=220 else 1
        else:
            eff_scale=max(1,min(4,int(ssaa)))
        if eff_scale>1:
            for cand_sc in range(eff_scale,0,-1):
                if cand_sc==1:
                    break
                hi_size=int(round(self.size*cand_sc))
                if hi_size>MAX_RENDER_FONT_SIZE:
                    continue
                try:
                    scaled_spans=self._scale_line_spans(line_spans,cand_sc)
                    with TextRenderer(hi_size,self.font_path,self.family,self.weight,self.italic) as hi_r:
                        hi_tile=hi_r.render_rich(lines,alignment=alignment,base_color=base_color,line_spans=scaled_spans,ssaa=1)
                    padded_hi,target_1x=pad_rgba_to_scale_multiple(hi_tile,cand_sc,min_margin_1x=0)
                    down=downsample_rgba_premultiplied(padded_hi,target_1x)
                    bb=down.getchannel('A').getbbox()
                    return down.crop(bb) if bb else down
                except ValueError as exc:
                    if 'พื้นที่ข้อความใหญ่เกินไป' in str(exc):
                        continue
                    raise
        align=str(alignment or 'center').strip().lower()
        if align not in ('left','center','right'):
            align='center'
        has_styled_runs=False
        if line_spans:
            for ls in line_spans:
                for sp in (ls or ()):
                    if isinstance(sp,dict) and (sp.get('size') is not None or sp.get('font_meta') is not None):
                        has_styled_runs=True
                        break
                if has_styled_runs:
                    break
        if has_styled_runs:
            return self._render_rich_styled(lines,align,base_color,line_spans)
        # Zero-overhead fast path for normal or color-only lines
        norm_color_spans=None
        if line_spans:
            norm_color_spans=[]
            for ls in line_spans:
                row=[]
                for sp in (ls or ()):
                    if isinstance(sp,dict):
                        if sp.get('color') is not None:
                            row.append((int(sp['start']),int(sp['end']),sp['color']))
                    elif isinstance(sp,(tuple,list)) and len(sp)>=3:
                        row.append((int(sp[0]),int(sp[1]),sp[2]))
                norm_color_spans.append(row)
        spacing=round(self.size*1.2)
        sizes=[self.measure(line) for line in lines]
        max_w=max((v[0] for v in sizes),default=0)
        max_h=max(max((v[1] for v in sizes),default=self.size),self.primary_height)
        top_pad,bot_pad,side_pad=compute_safe_dib_margins(self.size,self.primary_ascent,self.primary_descent)
        width=max(2,max_w+side_pad*2)
        height=max(2,top_pad+(len(lines)-1)*spacing+max_h+bot_pad)
        if width*height>MAX_RENDER_DIB_PIXELS:
            raise ValueError('พื้นที่ข้อความใหญ่เกินไป')
        header=BITMAPINFOHEADER(c.sizeof(BITMAPINFOHEADER),width,-height,1,32,0,0,0,0,0,0)
        bits=c.c_void_p();bitmap=self.g.CreateDIBSection(self.dc,c.byref(header),0,c.byref(bits),None,0)
        if not bitmap:
            raise RuntimeError('สร้างภาพข้อความไม่สำเร็จ')
        previous=self.g.SelectObject(self.dc,bitmap)
        rgb_arr=np.empty((height,width,3),dtype=np.uint8)
        rgb_arr[:,:,0]=max(0,min(255,int(base_color[0])))
        rgb_arr[:,:,1]=max(0,min(255,int(base_color[1])))
        rgb_arr[:,:,2]=max(0,min(255,int(base_color[2])))
        try:
            c.memset(bits,255,width*height*4)
            n_lines=len(lines)
            for index,line in enumerate(lines):
                if not line:
                    continue
                lw,lh=sizes[index]
                if align=='left':
                    x0=side_pad
                elif align=='right':
                    x0=side_pad+(max_w-lw)
                else:
                    x0=side_pad+(max_w-lw)//2
                y0=top_pad+index*spacing
                band_y0=0 if index==0 else max(0,y0-max(2,(spacing-lh)//2 if spacing>lh else 2))
                band_y1=height if index+1>=n_lines else min(height,y0+spacing)
                spans_for_line=(norm_color_spans[index] if (norm_color_spans and index<len(norm_color_spans)) else None)
                self._draw_line_runs(line,x0,y0,lh,spacing,width,height,spans_for_line=spans_for_line,rgb_arr=rgb_arr,band_y0=band_y0,band_y1=band_y1)
            self.g.GdiFlush()
            raw_rgb=Image.frombytes('RGB',(width,height),c.string_at(bits,width*height*4),'raw','BGRX')
            alpha=raw_rgb.getchannel('R').point(lambda x:255-x)
            box=alpha.getbbox()
            if box is None:
                raise ValueError('ข้อความไม่มีตัวอักษรที่วาดได้')
            tile=Image.fromarray(rgb_arr,mode='RGB').convert('RGBA')
            tile.putalpha(alpha)
            return tile.crop(box)
        finally:
            self.g.SelectObject(self.dc,previous);self.g.DeleteObject(bitmap)

    def close(self):
        if self.dc and self.oldfont:self.g.SelectObject(self.dc,self.oldfont)
        for hf,_ in self._fallback_hfonts.values():
            if hf and hf!=self.font:self.g.DeleteObject(hf)
        self._fallback_hfonts.clear()
        for fp in self._fallback_added:
            self.g.RemoveFontResourceExW(fp,0x10,None)
        self._fallback_added.clear()
        for hf,_,_,_ in self._styled_hfonts.values():
            if hf and hf!=self.font:self.g.DeleteObject(hf)
        self._styled_hfonts.clear()
        for fp in self._styled_added:
            self.g.RemoveFontResourceExW(fp,0x10,None)
        self._styled_added.clear()
        if self.font:self.g.DeleteObject(self.font)
        if self.dc:self.g.DeleteDC(self.dc)
        if getattr(self,'added',0):self.g.RemoveFontResourceExW(self.font_path,0x10,None)
        self.dc=self.font=None;self.added=0

    def __enter__(self):return self
    def __exit__(self,*args):self.close()
