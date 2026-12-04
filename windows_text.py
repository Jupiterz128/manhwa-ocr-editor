"""Windows Uniscribe text measurement/rendering and Windows font discovery."""
import ctypes as c
from ctypes import wintypes as w
import hashlib
import os
from pathlib import Path
import re
import struct
import threading
import uuid
from PIL import Image

COMPONENT_VERSION='5.0'

WINDOWS_FONT_EXTS=frozenset({'.ttf','.otf','.ttc'})
_FONT_SCAN_LOCK=threading.RLock()
_FONT_SCAN_CACHE={}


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
    from fontTools.ttLib import TTFont
    p=Path(path).resolve()
    idx=max(0,int(font_index or 0))
    kwargs={'lazy':True}
    if p.suffix.lower()=='.ttc':
        kwargs['fontNumber']=idx
    with TTFont(p,**kwargs) as font:
        names=font['name']
        typo_family=(names.getDebugName(16) or names.getDebugName(1) or p.stem).strip()
        gdi_family=(names.getDebugName(1) or typo_family).strip()
        subfamily=(names.getDebugName(17) or names.getDebugName(2) or '').strip()
        full_name=(names.getDebugName(4) or '').strip()
        ps_name=(names.getDebugName(6) or _font_slug(full_name or typo_family) or p.stem).strip()
        cmap=font.getBestCmap() or {}
        has_thai=bool(0x0E01 in cmap and 0x0E23 in cmap)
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
    return {
        'name':display_name,
        'family':gdi_family,
        'display_family':typo_family,
        'subfamily':subfamily,
        'postscript':ps_name,
        'path':str(p),
        'font_index':idx if p.suffix.lower()=='.ttc' else 0,
        'weight':weight,
        'italic':is_italic,
        'has_thai':has_thai,
        'ext':p.suffix.lower(),
    }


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


class SIZE(c.Structure):
    _fields_=[('cx',w.LONG),('cy',w.LONG)]


class BITMAPINFOHEADER(c.Structure):
    _fields_=[('size',w.DWORD),('width',w.LONG),('height',w.LONG),('planes',w.WORD),
              ('bits',w.WORD),('compression',w.DWORD),('image_size',w.DWORD),
              ('x',w.LONG),('y',w.LONG),('used',w.DWORD),('important',w.DWORD)]


class TextRenderer:
    def __init__(self,size,font_path,family='TH Sarabun New',weight=700,italic=0):
        if os.name!='nt':raise RuntimeError('การจัดอักษรไทยรุ่นนี้ใช้ Windows Uniscribe')
        self.size=int(size);self.cache={};self.dc=None;self.font=None;self.oldfont=None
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
        bind(self.g,'GdiFlush',[],w.BOOL)
        bind(self.u,'ScriptStringAnalyse',[ptr,ptr,integer,integer,integer,w.DWORD,integer]+[ptr]*6,w.LONG)
        bind(self.u,'ScriptString_pSize',[ptr],c.POINTER(SIZE))
        bind(self.u,'ScriptStringCPtoX',[ptr,integer,w.BOOL,c.POINTER(integer)],w.LONG)
        bind(self.u,'ScriptStringOut',[ptr,integer,integer,w.UINT,ptr,integer,integer,w.BOOL],w.LONG)
        bind(self.u,'ScriptStringFree',[c.POINTER(ptr)],w.LONG)
        self.font_path=str(font_path)
        self.added=self.g.AddFontResourceExW(self.font_path,0x10,None)
        try:
            self.dc=self.g.CreateCompatibleDC(None)
            self.font=self.g.CreateFontW(-self.size,0,0,0,int(weight),1 if italic else 0,0,0,1,0,0,4,0,family)
            if not self.dc or not self.font:raise RuntimeError('สร้างตัววาดฟอนต์ไม่สำเร็จ')
            self.oldfont=self.g.SelectObject(self.dc,self.font)
            self.g.SetBkMode(self.dc,1);self.g.SetTextColor(self.dc,0)
        except Exception:self.close();raise

    def analyse(self,text):
        buffer=c.create_unicode_buffer(text or ' ')
        length=len((text or ' ').encode('utf-16-le'))//2
        analysis=c.c_void_p()
        result=self.u.ScriptStringAnalyse(self.dc,buffer,length,length*2+16,-1,0x80,0,
            None,None,None,None,None,c.byref(analysis))
        if result!=0:raise RuntimeError(f'ฟอนต์ไม่รองรับข้อความ หรือจัดอักษรไม่สำเร็จ ({result})')
        return analysis

    def measure(self,text):
        if text not in self.cache:
            analysis=self.analyse(text)
            try:
                size=self.u.ScriptString_pSize(analysis).contents
                self.cache[text]=(size.cx if text else 0,size.cy)
            finally:self.u.ScriptStringFree(c.byref(analysis))
        return self.cache[text]

    def render(self,lines):
        spacing=round(self.size*1.2)
        sizes=[self.measure(line) for line in lines]
        width=max(v[0] for v in sizes)+self.size*2
        height=max(v[1] for v in sizes)+(len(lines)-1)*spacing+self.size*2
        if width*height>12_000_000:raise ValueError('พื้นที่ข้อความใหญ่เกินไป')
        header=BITMAPINFOHEADER(c.sizeof(BITMAPINFOHEADER),width,-height,1,32,0,0,0,0,0,0)
        bits=c.c_void_p();bitmap=self.g.CreateDIBSection(self.dc,c.byref(header),0,c.byref(bits),None,0)
        if not bitmap:raise RuntimeError('สร้างภาพตัวอย่างข้อความไม่สำเร็จ')
        previous=self.g.SelectObject(self.dc,bitmap)
        try:
            c.memset(bits,255,width*height*4)
            for index,line in enumerate(lines):
                if not line:continue
                analysis=self.analyse(line)
                try:
                    if self.u.ScriptStringOut(analysis,(width-sizes[index][0])//2,self.size+index*spacing,0,None,0,0,False)!=0:
                        raise RuntimeError('วาดตัวอักษรไม่สำเร็จ')
                finally:self.u.ScriptStringFree(c.byref(analysis))
            self.g.GdiFlush()
            rgb=Image.frombytes('RGB',(width,height),c.string_at(bits,width*height*4),'raw','BGRX')
            alpha=rgb.getchannel('R').point(lambda x:255-x)
            box=alpha.getbbox()
            if box is None:raise ValueError('ข้อความไม่มีตัวอักษรที่วาดได้')
            tile=Image.new('RGBA',(width,height),(0,0,0,0));tile.putalpha(alpha)
            return tile.crop(box)
        finally:
            self.g.SelectObject(self.dc,previous);self.g.DeleteObject(bitmap)

    def render_rich(self,lines,alignment='center',base_color=(0,0,0),line_spans=None):
        """Render shaped Thai lines with alignment, base RGB color, Auto Leading 120%, and per-line color_spans."""
        import numpy as np
        if not lines:
            raise ValueError('ไม่มีข้อความสำหรับเรนเดอร์')
        align=str(alignment or 'center').strip().lower()
        if align not in ('left','center','right'):
            align='center'
        spacing=round(self.size*1.2)
        sizes=[self.measure(line) for line in lines]
        max_w=max((v[0] for v in sizes),default=0)
        max_h=max((v[1] for v in sizes),default=self.size)
        pad=self.size
        width=max(2,max_w+pad*2)
        height=max(2,max_h+(len(lines)-1)*spacing+pad*2)
        if width*height>24_000_000:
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
            for index,line in enumerate(lines):
                if not line:
                    continue
                lw,lh=sizes[index]
                if align=='left':
                    x0=pad
                elif align=='right':
                    x0=pad+(max_w-lw)
                else:
                    x0=pad+(max_w-lw)//2
                y0=pad+index*spacing
                analysis=self.analyse(line)
                try:
                    if self.u.ScriptStringOut(analysis,x0,y0,0,None,0,0,False)!=0:
                        raise RuntimeError('วาดตัวอักษรไม่สำเร็จ')
                    spans_for_line=(line_spans[index] if (line_spans and index<len(line_spans)) else None)
                    if spans_for_line:
                        # Map Python str codepoint indices to UTF-16 code unit indices for Uniscribe
                        u16_offsets=[0]
                        acc=0
                        for ch in line:
                            acc+=2 if ord(ch)>0xFFFF else 1
                            u16_offsets.append(acc)
                        n_chars=len(line)
                        band_y0=max(0,y0-max(2,self.size//2))
                        band_y1=min(height,y0+max(lh,spacing)+max(2,self.size//2))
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
                                if px1>px0:
                                    rgb_arr[band_y0:band_y1,px0:px1,0]=max(0,min(255,int(sp_rgb[0])))
                                    rgb_arr[band_y0:band_y1,px0:px1,1]=max(0,min(255,int(sp_rgb[1])))
                                    rgb_arr[band_y0:band_y1,px0:px1,2]=max(0,min(255,int(sp_rgb[2])))
                finally:
                    self.u.ScriptStringFree(c.byref(analysis))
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
        if self.font:self.g.DeleteObject(self.font)
        if self.dc:self.g.DeleteDC(self.dc)
        if getattr(self,'added',0):self.g.RemoveFontResourceExW(self.font_path,0x10,None)
        self.dc=self.font=None;self.added=0

    def __enter__(self):return self
    def __exit__(self,*args):self.close()
