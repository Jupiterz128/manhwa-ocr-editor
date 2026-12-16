"""Translation exchange, AI bubble segmentation, frame-type presets, oval layout and PSD type data."""
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
import json
import os
import re
import sys
import threading
import uuid
import cv2
import numpy as np
from PIL import Image
from bubble_cleaner import prepare_region, bounded_box
from frame_geometry import valid_quad, quad_angle, quad_bounds, box_quad, map_points

COMPONENT_VERSION='5.0'
FONT_NAME='TH Sarabun New Bold'
FONT_POSTSCRIPT='THSarabunNew-Bold'
FONT_CHOICES=[
    'TH Sarabun New Bold',
    'FC Muffin',
    'Itim',
    'TF MANIWIKA',
    'JS Toomtam',
    'EDMuzazhi',
    'TF LANNA',
    'TF PHETAI',
    'TF Phethai Italic',
    'iannnnn-TIGER',
    'Layiji TaMaiTine1',
    'Layiji JaRaKeFadHang',
    'TH Baijam Bold',
    'IrisUPC Bold',
    'MN KRASIP',
]

FRAME_TYPES=(
    ('normal','พูดทั่วไป'),
    ('shout','ตะโกน / แอ็กชัน'),
    ('system','กล่องระบบ / สเตตัส'),
    ('thought','คิดในใจ'),
    ('floating','คำลอย'),
    ('sfx','เสียงประกอบ (SFX)'),
    ('narration','ช่องบรรยาย'),
    ('terrible','บับเบิ้ลออร่ามืด / ข่มขู่'),
    ('happy','บับเบิ้ลดอกไม้ / สดใส'),
    ('phone','บับเบิ้ลแชท / โทรศัพท์'),
)
FRAME_TYPE_LABELS=dict(FRAME_TYPES)

DEFAULT_FONT_PRESETS={
    '1. มังฮวาเกาหลี':{
        'normal':'TH Sarabun New Bold',
        'shout':'Layiji TaMaiTine1',
        'system':'IrisUPC Bold',
        'thought':'TF Phethai Italic',
        'floating':'Itim',
        'sfx':'iannnnn-TIGER',
        'narration':'IrisUPC Bold',
        'terrible':'MN KRASIP',
        'happy':'JS Toomtam',
        'phone':'TH Baijam Bold',
    },
    '2. การ์ตูนต่อสู้':{
        'normal':'TF LANNA',
        'shout':'TF Phethai Italic',
        'system':'IrisUPC Bold',
        'thought':'TF MANIWIKA',
        'floating':'Itim',
        'sfx':'Layiji JaRaKeFadHang',
        'narration':'TF PHETAI',
        'terrible':'MN KRASIP',
        'happy':'JS Toomtam',
        'phone':'TH Baijam Bold',
    },
}

CHARACTER_STYLE={'tracking':0,'kerning':'metrics','antialias':'sharp','horizontal_scale':100,
                 'vertical_scale':100,'baseline_shift':0,'language':'English: UK'}

BUBBLE_SEG_URL='https://huggingface.co/kitsumed/yolov8m_seg-speech-bubble/resolve/main/model_dynamic.onnx'

_PUNCT_FALLBACKS={
    '\u2026':'...',
    '\u22ef':'...',
    '\u2013':'-',
    '\u2014':'-',
    '\u2015':'-',
    '\u2212':'-',
    '\u301c':'~',
    '\uff5e':'~',
    '\u2018':"'",
    '\u2019':"'",
    '\u201c':'"',
    '\u201d':'"',
    '\u300c':'"',
    '\u300d':'"',
    '\u300e':'"',
    '\u300f':'"',
    '\u3010':'[',
    '\u3011':']',
    '\uff08':'(',
    '\uff09':')',
    '\uff01':'!',
    '\uff1f':'?',
    '\uff1a':':',
    '\uff1b':';',
    '\uff0c':',',
    '\u3002':'.',
    '\u3001':',',
    '\u00b7':'.',
    '\u2022':'.',
    '\u00a0':' ',
    '\u3000':' ',
    '\u200b':'',
    '\u200c':'',
    '\u200d':'',
    '\ufeff':'',
}
_SECONDARY_PUNCT={
    '[':'(',
    ']':')',
    '{':'(',
    '}':')',
    '<':'(',
    '>':')',
    '~':'-',
    '_':'-',
    '/':' ',
    '|':' ',
}
_THAI_UPPER=frozenset('\u0e31\u0e34\u0e35\u0e36\u0e37\u0e47\u0e48\u0e49\u0e4a\u0e4b\u0e4c\u0e4d')
_THAI_LOWER=frozenset('\u0e38\u0e39\u0e3a')
_STICKY_TRAILING_CHARS=frozenset('?!~….,:;ๆฯ)]}”’—-–―～〜？！：；，。、）】」』')
_AMBIGUOUS_QUOTE_CHARS=frozenset('"\'')
_STICKY_OPENING_CHARS=frozenset('([{“‘（【「『')
_THAI_DEPENDENT_START=frozenset(
    '\u0e30\u0e31\u0e32\u0e33\u0e34\u0e35\u0e36\u0e37\u0e38\u0e39\u0e3a'
    '\u0e45\u0e46\u0e47\u0e48\u0e49\u0e4a\u0e4b\u0e4c\u0e4d\u0e4e'
)
_THAI_STRONG_CLITICS=frozenset({
    'จะ','ถึง','ที่','ใน','กับ','ของ','ให้','ไม่','ตั้งแต่','เพราะ','แต่','และ','หรือ',
    'ว่า','น่าจะ','ควร','เพื่อ','จาก','โดย','เมื่อ','ถ้า','หาก','ซึ่ง','อัน','ผู้','แห่ง',
})
_THAI_DANGLING_END_WORDS=_THAI_STRONG_CLITICS|frozenset({
    'ได้','เป็น','อยู่','กำลัง','ก็','ยัง','คง','ต้อง','การ','ความ','อย่าง','แบบ','คือ','ด้วย','แก่','แด่','ต่อ',
})
_THAI_FINAL_PARTICLES=frozenset({
    'นะ','น่ะ','เหรอ','ไหม','หรือเปล่า','ค่ะ','ครับ','ล่ะ','สิ','จ้ะ','จ๊ะ',
    'เถอะ','เนอะ','นะคะ','นะครับ','นี่','ไง','เลย','แล้ว','ค่า','คร้าบ','ฮะ',
})
_THAI_CLAUSE_OPENERS=frozenset({
    'จะ','ถึง','งั้น','แต่','เพราะ','และ','หรือ','ถ้า','หาก','เมื่อ','แล้ว','ทำไม','เดี๋ยว','แต่ว่า','หรือว่า',
})
_THAI_TIME_MODS=frozenset({'เช้า','เย็น','ตรง','ครึ่ง'})
_THAI_UNIT_TAIL_PARTICLES=frozenset({'น่ะ','นะ','ล่ะ','สิ','ค่ะ','ครับ','เหรอ','ไหม','กว่า','เอง'})
_THAI_STICKY_PARTICLES=frozenset({
    'นะ','น่ะ','ล่ะ','สิ','ค่ะ','ครับ','เหรอ','ไหม','จ้ะ','จ๊ะ','ค่า','เนอะ','เถอะ','นะคะ','นะครับ','นะจ๊ะ','คร้าบ','ฮะ',
})
_THAI_COMPOUND_PAIRS=frozenset({
    ('พี่','เขา'),('พี่','เค้า'),('น้อง','เขา'),('แม่','เขา'),('พ่อ','เขา'),('คุณ','เขา'),
    ('เข้ากะ','ดึก'),('เข้า','กะ'),('ได้','ไหม'),('ใช่','ไหม'),('หรือ','เปล่า'),('เดี๋ยว','นี้'),
})
_THAI_NUM_UNITS=frozenset({
    'โมง','โมงเช้า','โมงเย็น','ทุ่ม','นาฬิกา','นาที','วินาที','ชั่วโมง','วัน','สัปดาห์','อาทิตย์','เดือน','ปี','คืน',
    'รอบ','ครั้ง','หน','ที','ตัว','คน','อัน','ชิ้น','ใบ','เล่ม','แผ่น','ขวด','แก้ว','จาน','ถ้วย','ช้อน','กล่อง','ถุง',
    'ซอง','ห่อ','คู่','ชุด','ตอน','บท','หน้า','ข้อ','อย่าง','แบบ','ชนิด','ประเภท','สาย','เส้น','แท่ง','เม็ด','ลูก','ผล',
    'ดอก','ต้น','กิ่ง','ห้อง','ชั้น','หลัง','ตึก','แห่ง','ที่','จุด','ก้าว','เมตร','เซนติเมตร','เซน','กิโลเมตร','กิโล',
    'กรัม','ลิตร','บาท','สตางค์','วอน','เยน','ดอลลาร์','เหรียญ','แต้ม','คะแนน','เปอร์เซ็นต์','%','px','pt','kg','km','cm','mm','ml','hp','mp','xp','lv',
})
_THAI_RANK_PREFIXES=frozenset({
    'ระดับ','แรงก์','แรงค์','แร้งก์','คลาส','เกรด','ชั้น','ขั้น','เลเวล','อันดับ','หมายเลข','ตอนที่','บทที่',
    'rank','class','grade','level','lv','lv.','tier','no','no.',
})
_NUM_TOKEN_RE=re.compile(r'^(?:\d+(?:[.,:/]\d+)*|[๐-๙]+)$')
_RANK_CODE_RE=re.compile(r'^(?:[A-Za-z]{1,3}[+-]?|\d+[+-]?|[๐-๙]+)[?!~….,:;]*$')
_SENTENCE_END_PUNCT_RE=re.compile(r'(?:\.\.\.|…|[?!~？！])$')
_BOX_FRAME_TYPES=frozenset({'narration','system','phone'})
_FONT_METRICS_LOCK=threading.RLock()
_FONT_METRICS_CACHE={}
_MAX_FONT_METRICS_FONTS=64
_MAX_FONT_METRICS_ENTRIES=4096


def bubble_shape_for_frame(bubble_or_type):
    ft=bubble_or_type if isinstance(bubble_or_type,str) else getattr(bubble_or_type,'frame_type','normal')
    return 'box' if str(ft or 'normal').strip().lower() in _BOX_FRAME_TYPES else 'oval'


def _strip_edge_punct(tok):
    return (tok or '').strip().rstrip('?!~….,:;ๆฯ)]}”’—-–―～〜？！：；，。、）】」』"\'').lstrip('([{“‘（【「『"\'')


def _get_font_metrics_bucket(renderer):
    rpath=getattr(renderer,'path',None)
    rsize=getattr(renderer,'size',None)
    if rpath is None or rsize is None:
        return None
    fkey=(str(rpath),str(getattr(renderer,'family','') or ''),int(getattr(renderer,'weight',400) or 400),int(bool(getattr(renderer,'italic',0))),int(rsize))
    with _FONT_METRICS_LOCK:
        bucket=_FONT_METRICS_CACHE.get(fkey)
        if bucket is None:
            if len(_FONT_METRICS_CACHE)>=_MAX_FONT_METRICS_FONTS:
                _FONT_METRICS_CACHE.pop(next(iter(_FONT_METRICS_CACHE)))
            bucket={}
            _FONT_METRICS_CACHE[fkey]=bucket
        return bucket


def _measure_width_cached(renderer,text,bucket=None):
    if not text:
        return 0
    if bucket is None:
        bucket=_get_font_metrics_bucket(renderer)
    if bucket is None:
        return int(renderer.measure(text)[0])
    hit=bucket.get(text)
    if hit is not None:
        return hit
    w=int(renderer.measure(text)[0])
    if len(bucket)<_MAX_FONT_METRICS_ENTRIES:
        bucket[text]=w
    return w

_SYSTEM_RE=re.compile(
    r'(?:\b(?:STATUS|STATE|LEVEL|LV\.?\s*\d|HP\s*[:/]|MP\s*[:/]|SP\s*[:/]|EXP\b|'
    r'STRENGTH|AGILITY|INTELLIGENCE|PERCEPTION|STAMINA|VITALITY|SKILL|QUEST|SYSTEM|'
    r'TRAIT|EMBLEM|JOB\s*:|TITLE\s*:|RANK\s*:|REWARD|NOTIFICATION|WARNING)\b|'
    r'(?:สเตตัส|สถานะ\s*:|เลเวล|ภารกิจ|ทักษะ|สกิล|แจ้งเตือน|ระบบ|รางวัล|ฉายา\s*:|อาชีพ\s*:))',
    re.IGNORECASE,
)
_NUMBERED_TAG_RE=re.compile(r'^\s*\[#\s*(\d+)\s*\]\s*(.*)$')


def _normalize_rotation(value):
    if value is None or value == '' or value is False:
        return None
    try:
        ang = round(float(value), 2)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(ang):
        return None
    return float(np.clip(ang, -89.0, 89.0))


def presets_config_path():
    return Path(os.environ.get('LOCALAPPDATA',str(Path.home())))/'ManhwaOCREditor'/'font_presets.json'


def custom_fonts_config_path():
    return Path(os.environ.get('LOCALAPPDATA',str(Path.home())))/'ManhwaOCREditor'/'custom_fonts.json'


_CUSTOM_FONTS_LOCK=threading.RLock()
_CUSTOM_FONTS_MEM_CACHE=(None,None)
_ALL_FONT_CHOICES_MEM_CACHE=(None,None,None)


def _custom_fonts_sig():
    path=custom_fonts_config_path()
    try:
        st=os.stat(path)
        return (str(path),st.st_mtime_ns,st.st_size)
    except OSError:
        return (str(path),0,0)


def load_custom_fonts():
    """Load persisted custom Windows fonts from %LOCALAPPDATA%\\ManhwaOCREditor\\custom_fonts.json."""
    global _CUSTOM_FONTS_MEM_CACHE
    with _CUSTOM_FONTS_LOCK:
        sig=_custom_fonts_sig()
        if _CUSTOM_FONTS_MEM_CACHE[0]==sig and _CUSTOM_FONTS_MEM_CACHE[1] is not None:
            return [dict(r) for r in _CUSTOM_FONTS_MEM_CACHE[1]]
        path=custom_fonts_config_path()
        if sig[2]==0:
            _CUSTOM_FONTS_MEM_CACHE=(sig,())
            return []
        try:
            raw=json.loads(path.read_text(encoding='utf-8-sig'))
        except Exception:
            _CUSTOM_FONTS_MEM_CACHE=(sig,())
            return []
        items=raw.get('fonts',[]) if isinstance(raw,dict) else (raw if isinstance(raw,list) else [])
        out=[];seen=set()
        for rec in items:
            if not isinstance(rec,dict):
                continue
            name=str(rec.get('name') or '').strip()
            fpath=str(rec.get('path') or '').strip()
            if not name or not fpath:
                continue
            key=name.casefold()
            if key in seen:
                continue
            seen.add(key)
            out.append({
                'name':name,
                'family':str(rec.get('family') or name).strip(),
                'display_family':str(rec.get('display_family') or rec.get('family') or name).strip(),
                'subfamily':str(rec.get('subfamily') or '').strip(),
                'postscript':str(rec.get('postscript') or _slug(name)).strip(),
                'path':fpath,
                'font_index':max(0,int(rec.get('font_index',0) or 0)),
                'weight':int(rec.get('weight',400) or 400),
                'italic':int(bool(rec.get('italic',0))),
                'has_thai':bool(rec.get('has_thai',True)),
            })
        _CUSTOM_FONTS_MEM_CACHE=(sig,tuple(dict(r) for r in out))
        return out


def save_custom_fonts(records):
    """Atomically save custom Windows fonts and invalidate font caches."""
    global _CUSTOM_FONTS_MEM_CACHE, _ALL_FONT_CHOICES_MEM_CACHE
    with _CUSTOM_FONTS_LOCK:
        path=custom_fonts_config_path()
        path.parent.mkdir(parents=True,exist_ok=True)
        clean=[];seen=set()
        for rec in (records or []):
            if not isinstance(rec,dict):
                continue
            name=str(rec.get('name') or '').strip()
            fpath=str(rec.get('path') or '').strip()
            if not name or not fpath or name.casefold() in seen:
                continue
            seen.add(name.casefold())
            clean.append({
                'name':name,
                'family':str(rec.get('family') or name).strip(),
                'display_family':str(rec.get('display_family') or rec.get('family') or name).strip(),
                'subfamily':str(rec.get('subfamily') or '').strip(),
                'postscript':str(rec.get('postscript') or _slug(name)).strip(),
                'path':fpath,
                'font_index':max(0,int(rec.get('font_index',0) or 0)),
                'weight':int(rec.get('weight',400) or 400),
                'italic':int(bool(rec.get('italic',0))),
                'has_thai':bool(rec.get('has_thai',True)),
            })
        payload=json.dumps({'version':1,'fonts':clean},ensure_ascii=False,indent=2)
        tmp=path.with_name(f'{path.name}.{uuid.uuid4().hex[:10]}.tmp')
        try:
            with tmp.open('w',encoding='utf-8',newline='\n') as fh:
                fh.write(payload)
            os.replace(tmp,path)
        finally:
            tmp.unlink(missing_ok=True)
        _CUSTOM_FONTS_MEM_CACHE=(None,None)
        _ALL_FONT_CHOICES_MEM_CACHE=(None,None,None)
        resolve_font.cache_clear()
        _font_catalog.cache_clear()
        return clean


def _all_font_choices_cached():
    global _ALL_FONT_CHOICES_MEM_CACHE
    with _CUSTOM_FONTS_LOCK:
        sig=_custom_fonts_sig()
        if _ALL_FONT_CHOICES_MEM_CACHE[0]==sig and _ALL_FONT_CHOICES_MEM_CACHE[1] is not None:
            return _ALL_FONT_CHOICES_MEM_CACHE[1], _ALL_FONT_CHOICES_MEM_CACHE[2]
        out=list(FONT_CHOICES)
        seen={name.strip().casefold() for name in out}
        for rec in load_custom_fonts():
            cf=rec['name'].casefold()
            if cf not in seen:
                seen.add(cf)
                out.append(rec['name'])
        tup=tuple(out)
        fset=frozenset(tup)
        _ALL_FONT_CHOICES_MEM_CACHE=(sig,tup,fset)
        return tup,fset


def all_font_choices():
    """Return built-in font choices plus any user-added Windows fonts (deduplicated)."""
    tup,_=_all_font_choices_cached()
    return list(tup)


def add_custom_font(path, name=None, font_index=0):
    """Add a Windows font file (.ttf/.otf/.ttc) to the persistent custom font registry."""
    from windows_text import extract_font_face_ttf, read_windows_font_face
    p=Path(path).resolve()
    if not p.is_file() or p.suffix.lower() not in ('.ttf','.otf','.ttc'):
        raise ValueError(f'ไม่พบไฟล์ฟอนต์ที่รองรับ (.ttf/.otf/.ttc): {path}')
    idx=max(0,int(font_index or 0)) if p.suffix.lower()=='.ttc' else 0
    meta=read_windows_font_face(p,idx)
    chosen_name=str(name or meta['name'] or p.stem).strip()
    if not chosen_name:
        raise ValueError('ไม่สามารถอ่านชื่อฟอนต์ได้')
    # Pre-extract .ttc face so @font-face and Photopea can load it immediately
    if p.suffix.lower()=='.ttc':
        extract_font_face_ttf(p,idx)
    builtin_match=_FONT_CHOICES_CASEFOLD.get(chosen_name.casefold())
    if builtin_match:
        return dict(meta,name=builtin_match,builtin=True)
    with _CUSTOM_FONTS_LOCK:
        current=load_custom_fonts()
        norm_p=os.path.normcase(str(p))
        record={
            'name':chosen_name,
            'family':meta['family'],
            'display_family':meta.get('display_family',meta['family']),
            'subfamily':meta.get('subfamily',''),
            'postscript':meta['postscript'],
            'path':str(p),
            'font_index':idx,
            'weight':int(meta['weight']),
            'italic':int(meta['italic']),
            'has_thai':bool(meta.get('has_thai',False)),
        }
        updated=False
        for i,existing in enumerate(current):
            same_file=(os.path.normcase(existing['path'])==norm_p and int(existing.get('font_index',0))==idx)
            same_name=(existing['name'].casefold()==chosen_name.casefold())
            if same_file or same_name:
                current[i]=record
                updated=True
                break
        if not updated:
            current.append(record)
        save_custom_fonts(current)
        return record


def remove_custom_font(name=None, path=None, font_index=None):
    """Remove a user-added Windows font from the persistent registry (built-in fonts are protected)."""
    target_name=str(name or '').strip()
    target_path=os.path.normcase(str(Path(path).resolve())) if path else ''
    if target_name and target_name.casefold() in _FONT_CHOICES_CASEFOLD:
        raise ValueError(f'ไม่สามารถลบฟอนต์หลักของโปรแกรม "{target_name}" ได้')
    with _CUSTOM_FONTS_LOCK:
        current=load_custom_fonts()
        kept=[];removed=None
        for rec in current:
            match_name=bool(target_name and rec['name'].casefold()==target_name.casefold())
            match_path=bool(target_path and os.path.normcase(rec['path'])==target_path and
                            (font_index is None or int(rec.get('font_index',0))==int(font_index)))
            if removed is None and (match_name or match_path):
                removed=rec
                continue
            kept.append(rec)
        if removed is None:
            raise ValueError(f'ไม่พบฟอนต์ "{target_name or path}" ในรายการฟอนต์ที่เพิ่มไว้')
        save_custom_fonts(kept)
        return removed,kept


_PRESETS_LOCK=threading.RLock()
_PRESETS_MEM_CACHE=(None,None)
_LEGACY_FRAME_KEY_ALIASES={
    'thought':('think',),
    'narration':('narr_in','narr_out'),
    'floating':('small',),
    'sfx':(),
    'shout':('scream',),
}


def _presets_file_sig():
    path=presets_config_path()
    try:
        st=os.stat(path)
        return (str(path),st.st_mtime_ns,st.st_size)
    except OSError:
        return (str(path),0,0)


def load_font_presets():
    global _PRESETS_MEM_CACHE
    with _PRESETS_LOCK:
        sig=(_presets_file_sig(),_custom_fonts_sig())
        if _PRESETS_MEM_CACHE[0]==sig and _PRESETS_MEM_CACHE[1] is not None:
            return {name:dict(mapping) for name,mapping in _PRESETS_MEM_CACHE[1].items()}
        presets={name:dict(mapping) for name,mapping in DEFAULT_FONT_PRESETS.items()}
        path=presets_config_path()
        if sig[0][2]>0:
            try:
                saved=json.loads(path.read_text(encoding='utf-8-sig'))
                if isinstance(saved,dict):
                    for raw_name,mapping in saved.items():
                        p_name=str(raw_name).strip()
                        if not p_name or not isinstance(mapping,dict):
                            continue
                        base=dict(DEFAULT_FONT_PRESETS.get(p_name,DEFAULT_FONT_PRESETS['1. มังฮวาเกาหลี']))
                        for k,_ in FRAME_TYPES:
                            raw_val=mapping.get(k)
                            if raw_val is None or (isinstance(raw_val,str) and not raw_val.strip()):
                                for alias_k in _LEGACY_FRAME_KEY_ALIASES.get(k,()):
                                    cand=mapping.get(alias_k)
                                    if cand is not None and str(cand).strip():
                                        raw_val=cand
                                        break
                            if raw_val is not None and str(raw_val).strip():
                                base[k]=normalize_preset_font(raw_val,default=base[k])
                        presets[p_name]=base
            except Exception:
                pass
        _PRESETS_MEM_CACHE=(sig,{name:dict(mapping) for name,mapping in presets.items()})
        return {name:dict(mapping) for name,mapping in presets.items()}


def save_font_presets(presets):
    global _PRESETS_MEM_CACHE
    with _PRESETS_LOCK:
        path=presets_config_path()
        path.parent.mkdir(parents=True,exist_ok=True)
        clean={}
        for raw_name,mapping in (presets or {}).items():
            p_name=str(raw_name).strip()
            if not p_name or not isinstance(mapping,dict):
                continue
            defaults=DEFAULT_FONT_PRESETS.get(p_name,DEFAULT_FONT_PRESETS['1. มังฮวาเกาหลี'])
            clean[p_name]={
                k:normalize_preset_font(mapping.get(k),default=defaults.get(k,FONT_NAME))
                for k,_ in FRAME_TYPES
            }
        payload=json.dumps(clean,ensure_ascii=False,indent=2)
        tmp=path.with_name(f'{path.name}.{uuid.uuid4().hex[:10]}.tmp')
        try:
            with tmp.open('w',encoding='utf-8',newline='\n') as fh:
                fh.write(payload)
            os.replace(tmp,path)
        finally:
            tmp.unlink(missing_ok=True)
        _PRESETS_MEM_CACHE=(None,None)


_TYPE_CLASSES=('normal','shout','thought','system','narration','floating','sfx')
_TAG_TYPES=dict(zip(('พูด','ตะโกน','คิด','ระบบ','บรรยาย','ลอย','เสียงประกอบ'),_TYPE_CLASSES))
_TAG_TYPES.update({key:key for key in FRAME_TYPE_LABELS})
_TAG_TYPES.update({
    'คำลอย':'floating','เอฟเฟกต์':'sfx','เสียงเอฟเฟกต์':'sfx',
    'มืด':'terrible','ข่มขู่':'terrible','สดใส':'happy','แชท':'phone',
})


def extract_frame_tag(text):
    """Return (category or None, display text). Only consume a recognised prefix."""
    match=re.match(r'^\s*\[([^\]\n]+)\]\s*',text)
    category=_TAG_TYPES.get(match[1].strip().casefold()) if match else None
    return (category,text[match.end():]) if category else (None,text)


_MODEL_TYPES={
    'Box bubble':'narration','Connected bubble':'normal','Happy bubble':'happy',
    'OT':'floating','Phone bubble':'phone','SFX':'sfx','ST':'floating',
    'Shout bubble':'shout','Speech bubble':'normal','System Panel':'system',
    'Terriable bubble':'terrible','Thought bubble':'thought',
}

_SFX_STRIP_PUNCT_RE=re.compile(r'[?!~….,:;'"'"'"“”‘’()\[\]{}—\-–―～〜？！：；，。、）】」』*♪★♡♥•·\s]+')
_SFX_SENTENCE_PUNCT_RE=re.compile(r'[?？\'"“”‘’]')
_SFX_THAI_COMBINING_RE=re.compile(r'[\u0e31\u0e34-\u0e3a\u0e47-\u0e4e]')
_SFX_DIALOGUE_WORDS=(
    'ฉัน','ผม','เขา','เค้า','เธอ','มัน','นี่','นั่น','หนู','พี่','น้อง','คุณ','นาย','กู','มึง','เรา','พวก',
    'ใคร','อะไร','ทำไม','เหรอ','ไหม','มั้ย','นะ','น่ะ','ค่ะ','ครับ','ค่า','คร้าบ','จ้ะ','จ๊ะ','ล่ะ','สิ',
    'ว่า','ในเมื่อ','เป็น','อยู่','คือ','แล้ว','หรือ','เพราะ','แต่','และ','ถ้า','หาก','เมื่อ','ต้อง','น่าจะ',
    'ไม่','ได้','รู้','อยาก','คิด','จริง','ชีวิต','โค้ช','แอป','ใฝ่ฝัน',
)
_SFX_DIALOGUE_EXACT=frozenset({'แก'})
_SFX_DIALOGUE_RE=re.compile('|'.join(re.escape(w) for w in _SFX_DIALOGUE_WORDS))
_SFX_HUMAN_INTERJECTIONS_TH=frozenset({
    'เฮ้อ','เห้อ','เฮอะ','หึ','ฮึ','ฮึ่ม','อึ่ม','อืม','อื้ม','เอ๊ะ','เอ๋','อ๊ะ','อ่ะ','อ่า','อ้า','อ๊า',
    'อึก','อุก','อุ๊บ','อึกอัก','โอ๊ะ','โอ๊ย','โอย','โอ้','โอ้โห','ว้าว','หือ','ห๊ะ','หา','ฮะ','ฮ่า','ฮิ',
    'ฮุ','คิก','ชิ','เชอะ','แหวะ','แฮ่ก','แฮก','เฮือก','อ๊อก','กรี๊ด','อ๊าก','ว๊าก','ว้าย','เอ่อ','อ๋อ',
    'เหวอ','ว้า','ฮือ','แง','ซิก','แค่ก','จุ๊','ชู่ว','ชู่','หาว','ฮัดชิ้ว','ฮึบ','อึ้ก','ฟืด',
})
_SFX_HUMAN_INTERJECTIONS_KO=frozenset({
    '하아','후우','흥','흐음','어','앗','억','윽','헉','하하','후후','키득','피식','풋','에이','쳇',
    '켁','콜록','훌쩍','흑흑','으윽','으아','아악','꺄악','으음','응','어라','어머','헐','에휴','휴','하','허',
})
_SFX_PHYSICAL_TH=frozenset({
    'ฟึ่บ','ฟึบ','ฟุบ','ฟุ่บ','พรึ่บ','พรึบ','พึ่บ','พึบ','พั่บ','พับ','ผับ','ฟับ',
    'ปัง','ปั้ก','ปัก','ปึ้ง','ปึง','ปึ้ก','ปึก','ป๊อก','ปอก','ปุ๊บ','ปั๊บ',
    'เปรี้ยง','เปรี๊ยง','เปรี๊ยะ','เปรี้ยะ','ครืน','ครืด','ครึก','โครม','โคร่ม','โคลม',
    'ตึกตัก','ตึ้กตั้ก','ตึก','ตัก','ตุบ','ตุ้บ','ตุบตับ','ตับ','ตึ้บ','ตึ้ง','ตึง','ตึ้ม','ตู้ม','ตูม','บึ้ม','บูม','บึม',
    'แกร๊ก','แกรก','แก๊ก','แก็ก','กริ๊ก','กริ๊ง','กริ้ง','กร๊อบ','กรอบ','กร๊วบ','กร้วม',
    'หมับ','ควับ','ขวับ','วูบ','วู๊บ','วูบวาบ','แวบ','แว้บ','ว๊าบ','วาบ','วับ',
    'พลั่ก','พลัก','ผัวะ','ผวัะ','เพียะ','เพี๊ยะ','เพี้ยะ','เผียะ',
    'ซ่า','ซู่','ซู้ด','ซวบ','ซึบ','สวบ','สวบสาบ','กึก','กึ้ก','กึ๊ด','กัก','กั้ก',
    'ฉับ','ฉึบ','ฉึก','ฉัวะ','ฉวัด','ชวิ้ง','ชวับ','ชัวะ','วิ้ง','วิ๊ง',
    'แปะ','แป๊ะ','เป๊าะ','เปาะ','โป๊ะ','โป๊ก','ก๊อก','กอก','ก็อก',
    'ติ๊ง','ติ้ง','ติ๊งต่อง','ติ๊ด','ตื้ด','ตืด','ปิ๊บ','ปี๊บ',
    'ฟิ้ว','ฟิ๊ว','ฟู่','ฟู่ว','ฟื้ด','วืด','วื้ด','วี้ด','หวีด','หวือ','หวิว','บรื้น','บรืน',
    'แกร่ง','เคร้ง','แคร้ง','เกร้ง','เพล้ง','เพล๊ง','โพล๊ะ','โพละ','แผละ','จ๋อม','จ๋ม',
    'จี๊ด','จิ๊ด','จึก','จึ้ก','แควก','แคว่ก','ดึ๋ง','เด้ง','ผึง','ผ่าง','พรวด','พรืด',
    'ปรี๊ด','ปรี้ด','กุกกัก','กรุ๊งกริ๊ง','ต๊อกแต๊ก','ติ๊กต็อก','เอี๊ยด','เอี๊ยดอ๊าด','ครืดคราด',
    'งับ','ซิบ','ซิ่ว','อั่ก','ตึงตัง','ตูมตาม',
})
_SFX_PHYSICAL_KO=frozenset({
    '슥','쓱','스윽','스르륵','탁','딱','툭','뚝','톡','똑','쾅','꽝','쿵','꿍','쿠웅',
    '두둥','두근','두근두근','척','착','짝','퍽','팍','빡','푹','휙','휘익','휘이익',
    '부스럭','바스락','달칵','달깍','딸깍','철컥','철컹','덜컥','덜컹','찌릿','짜릿',
    '쨍그랑','챙그랑','쨍','챙','우르릉','쿠르릉','쿠구궁','우당탕','와장창','파직','치지직','지직',
    '띠링','띠리링','띵동','딩동','띵','삐','삐익','삐빅','똑똑','콩콩','쿵쾅','사락','스샥','스삭','샤악',
    '쉭','쉬익','슈욱','슈웅','붕','부웅','부릉','끼익','끼이이익','드르륵','찌익','찍','짝짝','찰싹','철썩',
    '풍덩','첨벙','쏴아','쏴아아','주르륵','또르륵','덥석','덥썩','꽉','움찔','화들짝','번쩍','반짝',
    '휘청','털썩','풀썩','펄럭','팔랑','사뿐','성큼','뚜벅','저벅','다다닥','타닥','타다닥','후다닥',
    '휙휙','찰칵','찰깍','찌이익','삐걱','삐그덕','콰앙','콰직','우지직','으드득','빠직','파삭','바삭','아삭',
    '톡톡','콩','통','탱','땡','뿅','뽕','펑','뻥','빵','팡','뱅','왱','윙','위잉',
})


def _collapse_repeated_tail(word):
    if len(word)<=1:
        return word
    # Collapse consecutive identical characters (e.g. 'ฟึ่บบบ' -> 'ฟึ่บ', 'ครืนนน' -> 'ครืน', 'เฮ้อออ' -> 'เฮ้อ')
    out=[word[0]]
    for ch in word[1:]:
        if ch!=out[-1]:
            out.append(ch)
    return ''.join(out)


def _sfx_core_char_count(text):
    cleaned=_SFX_STRIP_PUNCT_RE.sub('',text)
    cleaned=_SFX_THAI_COMBINING_RE.sub('',cleaned)
    return len(cleaned)


def _strip_thai_repeat_mark(tok):
    return tok.rstrip('ๆ')


def _matches_lexicon_token(tok,lexicon):
    if not tok:
        return False
    t=_strip_thai_repeat_mark(tok)
    if not t:
        return False
    if t in lexicon:
        return True
    col=_collapse_repeated_tail(t)
    if col in lexicon:
        return True
    # Also try trimming trailing repeated final consonant only (e.g. 'ฟึ่บบ' -> 'ฟึ่บ' while keeping double vowel if any)
    trimmed=t
    while len(trimmed)>=2 and trimmed[-1]==trimmed[-2]:
        trimmed=trimmed[:-1]
        if trimmed in lexicon:
            return True
    return False


def _matches_thai_sfx(text):
    # Remove punctuation except internal spaces to split into 1-2 tokens
    parts=[p for p in re.split(r'[\s\-—–~….,!]+',text.strip()) if p]
    if not parts or len(parts)>2:
        return False
    for p in parts:
        clean_p=_SFX_STRIP_PUNCT_RE.sub('',p)
        if not clean_p:
            continue
        if _matches_lexicon_token(clean_p,_SFX_PHYSICAL_TH):
            continue
        # Allow concatenated 2-part Thai SFX (e.g. 'ตึกตัก', 'ฟึ่บฟั่บ', 'ตุบตับ')
        matched_split=False
        if len(clean_p)>=4:
            for cut in range(2,len(clean_p)-1):
                if _matches_lexicon_token(clean_p[:cut],_SFX_PHYSICAL_TH) and _matches_lexicon_token(clean_p[cut:],_SFX_PHYSICAL_TH):
                    matched_split=True
                    break
        if not matched_split:
            return False
    return True


def _matches_korean_sfx(src):
    parts=[p for p in re.split(r'[\s\-—–~….,!]+',src.strip()) if p]
    if not parts or len(parts)>2:
        return False
    for p in parts:
        clean_p=_SFX_STRIP_PUNCT_RE.sub('',p)
        if not clean_p:
            continue
        if _matches_lexicon_token(clean_p,_SFX_PHYSICAL_KO):
            continue
        return False
    return True


def classify_floating_vs_sfx(translation='',source_text=''):
    """Fast (< 0.1 ms) classifier distinguishing outside-bubble 'floating' text from physical 'sfx'.
    Defaults to 'floating'; returns 'sfx' ONLY when all 3 strict criteria pass:
      1) Short (<= 12 base chars, single line, 1-2 words) and no dialogue/sentence structure
      2) Not a human sigh / vocal interjection / exclamation
      3) Matches physical/motion Thai SFX or Korean SFX lexicon/pattern."""
    trn=str(translation or '').strip().replace('\r\n','\n').replace('\r','\n')
    src=str(source_text or '').strip().replace('\r\n','\n').replace('\r','\n')
    if not trn and not src:
        return 'floating'
    # Rule 1: Must be single-line, short (<= 12 base chars), 1-2 words, no dialogue structure
    if '\n' in trn:
        return 'floating'
    if trn:
        if _SFX_SENTENCE_PUNCT_RE.search(trn):
            return 'floating'
        if _sfx_core_char_count(trn)>12:
            return 'floating'
        words=[w for w in trn.split() if w]
        if len(words)>2:
            return 'floating'
        if _SFX_DIALOGUE_RE.search(trn):
            return 'floating'
        # Rule 2: Reject human sighs / vocal interjections & standalone pronouns
        for w in re.split(r'[\s\-—–~….,!]+',trn):
            cw=_SFX_STRIP_PUNCT_RE.sub('',w)
            if not cw:
                continue
            if cw in _SFX_DIALOGUE_EXACT or _matches_lexicon_token(cw,_SFX_HUMAN_INTERJECTIONS_TH):
                return 'floating'
        # Rule 3: Match Thai physical SFX lexicon (or Korean SFX source when Thai translation is short SFX)
        if _matches_thai_sfx(trn):
            return 'sfx'
        if src and '\n' not in src and _matches_korean_sfx(src):
            # Guard against Korean human interjection
            for sw in src.split():
                if _matches_lexicon_token(_SFX_STRIP_PUNCT_RE.sub('',sw),_SFX_HUMAN_INTERJECTIONS_KO):
                    return 'floating'
            return 'sfx'
        return 'floating'
    # No Thai translation yet: classify from source Korean text under the same 3 strict rules
    if '\n' in src or _SFX_SENTENCE_PUNCT_RE.search(src) or _sfx_core_char_count(src)>12:
        return 'floating'
    swords=[w for w in src.split() if w]
    if len(swords)>2:
        return 'floating'
    for sw in swords:
        if _matches_lexicon_token(_SFX_STRIP_PUNCT_RE.sub('',sw),_SFX_HUMAN_INTERJECTIONS_KO):
            return 'floating'
    if _matches_korean_sfx(src):
        return 'sfx'
    return 'floating'


@lru_cache(maxsize=2)
def _load_type_model(folder,weights_stamp,names_stamp,gpu=False):
    import onnxruntime as ort
    names=(folder/'class_names.txt').read_text('utf-8-sig').splitlines()
    options=ort.SessionOptions()
    options.graph_optimization_level=ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    options.intra_op_num_threads=max(2,min(6,os.cpu_count() or 4))
    options.inter_op_num_threads=1
    providers=['CPUExecutionProvider']
    if gpu and 'CUDAExecutionProvider' in ort.get_available_providers():
        providers.insert(0,'CUDAExecutionProvider')
    try:
        session=ort.InferenceSession(str(folder/'weights.onnx'),options,providers=providers)
    except Exception:
        if len(providers)==1:raise
        session=ort.InferenceSession(str(folder/'weights.onnx'),options,providers=['CPUExecutionProvider'])
    inp=session.get_inputs()[0]
    outputs={out.name:out.shape for out in session.get_outputs()}
    if outputs['labels'][-1]!=len(names) or outputs['dets'][-1]!=4:
        raise ValueError('Unexpected RF-DETR output dimensions')
    return session,inp,[name.strip() if name.strip() in _MODEL_TYPES else None for name in names]


def _bubble_type_model_dir():
    primary=presets_config_path().parent/'seg_models'/'bubble_type_v11'
    if (primary/'weights.onnx').is_file() and (primary/'class_names.txt').is_file():
        return primary
    local=Path(__file__).resolve().parent/'seg_models'/'bubble_type_v11'
    if (local/'weights.onnx').is_file() and (local/'class_names.txt').is_file():
        return local
    return primary


class BubbleTypeDetector:
    """Keep detections for the current source page and reuse the RF-DETR session."""
    def __init__(self):
        self.lock=threading.Lock()
        self.page=None
        self.detections=[]
        self.last_error=None

    def scan(self,image,gpu=False):
        with self.lock:
            if image is not self.page or gpu!=getattr(self,'page_gpu',False):
                try:
                    folder=_bubble_type_model_dir()
                    model=_load_type_model(folder,(folder/'weights.onnx').stat().st_mtime_ns,
                                           (folder/'class_names.txt').stat().st_mtime_ns,gpu)
                    self.page_gpu=gpu
                    self.detections=self._infer(image,*model)
                    self.last_error=None
                except Exception as exc:
                    self.detections=[]
                    self.last_error=str(exc)
                self.page=image
            return self.detections

    def signature(self):
        folder=_bubble_type_model_dir()
        try:
            return folder,(folder/'weights.onnx').stat().st_mtime_ns,(folder/'class_names.txt').stat().st_mtime_ns
        except OSError:
            return None

    def detect_tile(self,tile,gpu=False):
        model=_load_type_model(*self.signature(),gpu)
        rows=self._infer(tile,*model,single=True)
        return [(name,float(score),[round(x),round(y),round(x+w),round(y+h)])
                for (x,y,w,h),score,name in rows]

    def _infer(self,image,session,inp,classes,single=False):
        height,width=inp.shape[-2:]
        w,h=image.size
        boxes=[];scores=[];nms_scores=[];types=[]
        for top in range(0,h,1280):
            bottom=h if single else min(top+1600,h)
            tile=image.crop((0,top,w,bottom)).convert('RGB').resize((width,height),Image.Resampling.BILINEAR)
            rgb=np.asarray(tile,dtype=np.float32)/255
            rgb-=np.array([.485,.456,.406],dtype=np.float32)
            rgb/=np.array([.229,.224,.225],dtype=np.float32)
            dets,logits=session.run(['dets','labels'],{inp.name:np.ascontiguousarray(rgb.transpose(2,0,1)[None])})
            for (cx,cy,bw,bh),row in zip(dets[0],logits[0]):
                idx=int(row.argmax())
                score=float(1/(1+np.exp(-np.clip(row[idx],-60,60))))
                if not classes[idx] or score<.26:continue
                x0,x1=np.clip([cx-bw/2,cx+bw/2],0,1)*w
                y0,y1=np.clip([cy-bh/2,cy+bh/2],0,1)*(bottom-top)+top
                if x1>x0 and y1>y0:
                    clipped=not single and ((top>0 and y0<=top+8) or (bottom<h and y1>=bottom-8))
                    boxes.append([float(x0),float(y0),float(x1-x0),float(y1-y0)])
                    scores.append(score)
                    nms_scores.append(score*(.5 if clipped else 1.0))
                    types.append(classes[idx])
            if bottom==h:break
        keep=cv2.dnn.NMSBoxes(boxes,nms_scores,0.,.50)
        return [(boxes[i],scores[i],types[i]) for i in np.asarray(keep,dtype=int).ravel()]

    def match(self,image,box,gpu=False):
        x0,y0,x1,y1=box
        area=max(1,(x1-x0)*(y1-y0))
        cx,cy=(x0+x1)/2,(y0+y1)/2
        best=0
        result=None
        for (x,y,w,h),confidence,category in self.scan(image,gpu):
            overlap=max(0,min(x1,x+w)-max(x0,x))*max(0,min(y1,y+h)-max(y0,y))
            coverage=overlap/area
            iou=overlap/max(1,w*h+area-overlap)
            centered=x<=cx<=x+w and y<=cy<=y+h
            if iou<.35 and not (centered and coverage>=.65):continue
            score=iou+.5*coverage+.2*centered+.1*confidence
            if score>best:
                result,best=_MODEL_TYPES.get(category,category),score
        return result


_BUBBLE_TYPE_DETECTOR=BubbleTypeDetector()


def protected_bubble_boxes(bubbles):
    """Collect image-space boxes for existing speech/text bubbles that SFX cleaning must never overwrite."""
    out=[]
    for b in (bubbles or ()):
        if b is None:
            continue
        tl=getattr(b,'text_layer',None) or {}
        has_text=bool(
            str(getattr(b,'translation','') or '').strip()
            or str(getattr(b,'text','') or '').strip()
            or str(tl.get('text','') or '').strip()
        )
        frame_type=str(getattr(b,'frame_type','') or '').strip().lower()
        if not has_text and frame_type in ('', 'sfx', 'floating'):
            continue
        for raw in (getattr(b,'box',None), tl.get('editor_box'), tl.get('box')):
            if isinstance(raw,(list,tuple)) and len(raw)==4:
                try:
                    x0,y0,x1,y1=[float(v) for v in raw]
                except (TypeError,ValueError):
                    continue
                x0,x1=sorted((x0,x1))
                y0,y1=sorted((y0,y1))
                if x1-x0>=4 and y1-y0>=4:
                    out.append([int(round(x0)),int(round(y0)),int(round(x1)),int(round(y1))])
    return out


def detect_sfx_boxes(image, bubbles=None, *, include_floating=False, score_threshold=0.35, gpu=False, detector=None):
    """Detect SFX (and optionally OT/ST floating text) via 12-class RF-DETR with speech-bubble overlap protection."""
    det=detector or _BUBBLE_TYPE_DETECTOR
    rows=det.scan(image,gpu=gpu)
    if not rows and getattr(det,'last_error',None):
        raise RuntimeError(f'ไม่สามารถโหลดโมเดลตรวจจับ SFX (bubble_type_v11/weights.onnx): {det.last_error}')
    allowed={'SFX','OT','ST'} if include_floating else {'SFX'}
    w,h=image.size
    protected=protected_bubble_boxes(bubbles)
    results=[]
    for raw_box,score,category in (rows or ()):
        cat=str(category or '').strip()
        if cat not in allowed or float(score)<float(score_threshold):
            continue
        rx,ry,rw,rh=[float(v) for v in raw_box]
        x0=max(0,min(w-1,int(round(rx))))
        y0=max(0,min(h-1,int(round(ry))))
        x1=max(0,min(w,int(round(rx+rw))))
        y1=max(0,min(h,int(round(ry+rh))))
        if x1-x0<8 or y1-y0<8:
            continue
        s_area=float((x1-x0)*(y1-y0))
        blocked=False
        for px0,py0,px1,py1 in protected:
            ix=max(0,min(x1,px1)-max(x0,px0))
            iy=max(0,min(y1,py1)-max(y0,py0))
            if ix<=0 or iy<=0:
                continue
            inter=float(ix*iy)
            p_area=float(max(1,(px1-px0)*(py1-py0)))
            iou=inter/max(1.0,s_area+p_area-inter)
            if (inter/s_area)>=0.25 or (inter/p_area)>=0.25 or iou>=0.15:
                blocked=True
                break
        if blocked:
            continue
        results.append({'box':[x0,y0,x1,y1],'score':round(float(score),4),'label':cat})
    results.sort(key=lambda item:(item['box'][1],item['box'][0]))
    return results


def classify_bubble_type(image,bubble,gpu=False,*,refresh=False):
    tag,clean=extract_frame_tag(bubble.translation or '')
    if tag:
        bubble.translation=clean
        bubble.frame_type=tag
        bubble.frame_type_locked=True
        return tag
    if getattr(bubble,'frame_type_locked',False) and bubble.frame_type in FRAME_TYPE_LABELS:
        return bubble.frame_type
    if not refresh and getattr(bubble,'detected_frame_type','') in FRAME_TYPE_LABELS:
        return bubble.detected_frame_type
    prediction=_BUBBLE_TYPE_DETECTOR.match(image,bubble.box,gpu)
    if prediction:
        if prediction in ('floating','sfx') and ((bubble.translation or '').strip() or (bubble.text or '').strip()):
            return classify_floating_vs_sfx(bubble.translation,bubble.text)
        return prediction
    speech=getattr(bubble,'detector_class',-1)==0
    texts=[(value or '').strip() for value in (bubble.text,bubble.translation)]
    joined=' '.join(texts)
    if _SYSTEM_RE.search(joined) or any(re.fullmatch(r'\[.+\]|【.+】|<.+>',v,re.S) for v in texts):
        return 'system'
    x0,y0,x1,y1=bubble.box
    bw=max(1,x1-x0);bh=max(1,y1-y0)
    roi=bounded_box(bubble.box,image.size,round(.4*max(bw,bh)))
    if roi[2]<=roi[0] or roi[3]<=roi[1]:
        return 'normal' if speech else classify_floating_vs_sfx(bubble.translation,bubble.text)
    gray=np.asarray(image.crop(roi).convert('L'))
    if gray.size<16:return 'normal' if speech else classify_floating_vs_sfx(bubble.translation,bubble.text)
    cx=(x0+x1)/2-roi[0];cy=(y0+y1)/2-roi[1]
    edges=cv2.Canny(gray,45,130)
    closed_edges=cv2.morphologyEx(edges,cv2.MORPH_CLOSE,np.ones((3,3),np.uint8))
    if roi[0]==0:closed_edges[:,0]=255
    if roi[1]==0:closed_edges[0,:]=255
    if roi[2]==image.width:closed_edges[:,-1]=255
    if roi[3]==image.height:closed_edges[-1,:]=255
    contours,_=cv2.findContours(closed_edges,cv2.RETR_LIST,cv2.CHAIN_APPROX_SIMPLE)
    dark=cv2.threshold(gray,0,255,cv2.THRESH_BINARY_INV|cv2.THRESH_OTSU)[1]
    # Recover enclosed ink outlines split by Canny at sharp tips.
    ink_contours,_=cv2.findContours(dark,cv2.RETR_LIST,cv2.CHAIN_APPROX_SIMPLE)
    near_edge=cv2.dilate(edges,np.ones((5,5),np.uint8))
    contours=tuple(contours)+tuple(c for c in ink_contours
                                   if np.mean(near_edge[c[:,0,1],c[:,0,0]]>0)>.50)
    enclosing=[]
    for c in contours:
        x,y,w,h=cv2.boundingRect(c)
        if ((x==0 and roi[0]>0) or (y==0 and roi[1]>0) or
                (x+w>=gray.shape[1] and roi[2]<image.width) or
                (y+h>=gray.shape[0] and roi[3]<image.height) or
                (w>=gray.shape[1]-1 and h>=gray.shape[0]-1)):
            continue
        if cv2.contourArea(c)>=max(80,.30*bw*bh) and cv2.pointPolygonTest(c,(cx,cy),False)>=0:
            enclosing.append(c)
    c=max(enclosing,key=cv2.contourArea) if enclosing else None
    rect=spikes=False
    if c is not None:
        x,y,w,h=cv2.boundingRect(c);length=cv2.arcLength(c,True)
        polygon=cv2.approxPolyDP(c,.018*length,True)[:,0].astype(float)
        sides=np.abs(polygon-np.roll(polygon,1,axis=0))
        rect=(cv2.contourArea(c)/(w*h)>=.87 and 4<=len(polygon)<=6 and
              np.all(sides.min(axis=1)<=.16*sides.max(axis=1)+1))
        vertices=cv2.approxPolyDP(c,max(1,.003*length),True)[:,0].astype(float)
        a=np.roll(vertices,1,axis=0)-vertices;b=np.roll(vertices,-1,axis=0)-vertices
        cosine=(a*b).sum(1)/np.maximum(1,np.linalg.norm(a,axis=1)*np.linalg.norm(b,axis=1))
        spikes=length>=1.18*cv2.arcLength(cv2.convexHull(c),True) and np.count_nonzero(cosine>.17)>=7
    yy,xx=np.indices(gray.shape)
    radius=np.hypot((xx-cx)/max(1,bw*.5),(yy-cy)/max(1,bh*.5))
    inner=gray[radius<.65];outer=gray[(radius>1.18)&(radius<1.6)]
    if rect and inner.size and np.median(inner)<115 and np.percentile(inner,99)-np.median(inner)>55:return 'system'
    sectors=set();dots=set();dot_count=0
    # Count isolated thin strokes pointing towards the centre and small dots
    # spread around the perimeter; a single cluster of glyphs is insufficient.
    n,_,stats,centers=cv2.connectedComponentsWithStats(edges)
    for k in range(1,n):
        x,y,w,h,pixels=stats[k];px,py=centers[k]
        if not .72<radius[int(py),int(px)]<1.65:continue
        sector=int((np.arctan2(py-cy,px-cx)+np.pi)*8/np.pi)%16
        if 2<=pixels<=45 and max(w,h)<=max(7,min(bw,bh)*.12):
            dots.add(sector);dot_count+=1
    lines=cv2.HoughLinesP(edges,1,np.pi/180,threshold=10,minLineLength=max(8,int(min(bw,bh)*.12)),maxLineGap=2)
    for xa,ya,xb,yb in ([] if lines is None else lines[:,0]):
        mx,my=(xa+xb)/2,(ya+yb)/2
        if not .70<radius[int(my),int(mx)]<1.65:continue
        dx,dy=xb-xa,yb-ya
        if abs(dx*(mx-cx)+dy*(my-cy))>.93*np.hypot(dx,dy)*np.hypot(mx-cx,my-cy):
            sectors.add(int((np.arctan2(my-cy,mx-cx)+np.pi)*8/np.pi)%16)
    heights=[r['box'][3]-r['box'][1] for r in bubble.lines if r.get('box') and r.get('engine')!='MTP']
    if refresh:
        # Detached radial ink strokes distinguish a thought halo from the
        # connected zigzag outline of a shout, even if Canny joins their tips.
        if len(sectors)>=8:
            strokes,_=cv2.findContours((gray<128).astype(np.uint8),cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
            ray_sectors=set()
            for stroke in strokes:
                (px,py),(w,h),angle=cv2.minAreaRect(stroke)
                if not .65<radius[int(py),int(px)]<1.8 or max(w,h)<8 or max(w,h)<3*min(w,h):continue
                theta=np.deg2rad(angle+(90 if h>w else 0))
                dx,dy=px-cx,py-cy
                if abs(dx*np.cos(theta)+dy*np.sin(theta))>.85*np.hypot(dx,dy):
                    ray_sectors.add(int((np.arctan2(dy,dx)+np.pi)*8/np.pi)%16)
            if len(ray_sectors)>=8:return 'thought'
        if spikes:return 'shout'
        if len(sectors)>=8 or (dot_count>=8 and len(dots)>=6):return 'thought'
        if rect:return 'narration'
    if spikes or len(sectors)>=8 or (re.search(r'!!|!\?|\?!|！！|！？|？！',joined) and heights and
            np.median(heights)>=max(28,image.width*.045,bh*.35) and
            (c is not None or speech or classify_floating_vs_sfx(bubble.translation,bubble.text)!='sfx')):return 'shout'
    if rect:return 'narration'
    ring=(radius>.70)&(radius<1.45)
    soft=(c is None and inner.size and outer.size and np.median(inner)>np.median(outer)+22 and np.any(ring)
          and np.mean(edges[ring]>0)<.012 and np.ptp(np.percentile(gray[ring],[20,80]))>12)
    if any(re.fullmatch(r'\(.+\)|（.+）',v,re.S) for v in texts) or (dot_count>=8 and len(dots)>=6) or soft:return 'thought'
    if speech or c is not None:
        return 'normal'
    return classify_floating_vs_sfx(bubble.translation,bubble.text)


def bubble_seg_model_path():
    return Path(os.environ.get('LOCALAPPDATA',str(Path.home())))/'ManhwaOCREditor'/'seg_models'/'yolov8m_speech_bubble_seg.onnx'


class BubbleSegmenter:
    """YOLOv8m-seg ONNX speech-bubble interior segmenter (Priority 2)."""
    def __init__(self):
        self._lock=threading.Lock()
        self._session=None
        self._signature=None
        self._input_name=None
        self._nano_model=None

    def check(self,force=False):
        path=bubble_seg_model_path()
        nano=path.with_name('manga109-640.ts')
        if nano.is_file():
            try:
                import torch
                with self._lock,torch.inference_mode():
                    if force or self._nano_model is None:
                        self._nano_device='cuda' if torch.cuda.is_available() else 'cpu'
                        self._nano_model=torch.jit.load(str(nano),map_location=self._nano_device).eval()
                        self._nano_model(torch.zeros(1,3,640,640,device=self._nano_device))
                return {'ready':True,'path':str(nano),'message':f'YOLO11n Manga109 พร้อมใช้งาน ({self._nano_device})'}
            except (ImportError,RuntimeError,OSError) as exc:
                return {'ready':False,'path':str(nano),'message':f'YOLO11n: {exc}'}
        try:
            st=path.stat();sig=(str(path),st.st_size,st.st_mtime_ns)
        except OSError:
            return {'ready':False,'path':str(path),'message':'AI จับทรงบับเบิ้ล (ONNX): ยังไม่ได้โหลดโมเดล — ใช้โหมดเรขาคณิตอัตโนมัติ (กดโหลดได้ในเมนูเพิ่มเติม)'}
        with self._lock:
            if not force and self._session is not None and self._signature==sig:
                return {'ready':True,'path':str(path),'message':'AI จับทรงบับเบิ้ล (YOLOv8m-seg ONNX): พร้อมใช้งาน'}
            self._session=None
            try:
                import onnxruntime as ort
                opts=ort.SessionOptions()
                opts.intra_op_num_threads=max(1,min(4,os.cpu_count() or 2))
                opts.inter_op_num_threads=1
                sess=ort.InferenceSession(str(path),sess_options=opts,providers=['CPUExecutionProvider'])
                inp=sess.get_inputs()[0].name
                dummy=np.zeros((1,3,160,160),dtype=np.float32)
                outs=sess.run(None,{inp:dummy})
                if len(outs)<2:raise RuntimeError('ONNX output ไม่ใช่โมเดล Segmentation')
                self._session=sess;self._input_name=inp;self._signature=sig
                return {'ready':True,'path':str(path),'message':'AI จับทรงบับเบิ้ล (YOLOv8m-seg ONNX): พร้อมใช้งาน — ผ่านการทดสอบ'}
            except Exception as exc:
                return {'ready':False,'path':str(path),'message':f'AI จับทรงบับเบิ้ล โหลดไม่สำเร็จ: {exc}'}

    def download(self,progress=lambda msg:None,cancel=None):
        import requests
        path=bubble_seg_model_path()
        path.parent.mkdir(parents=True,exist_ok=True)
        tmp=path.with_suffix('.download')
        progress('กำลังดาวน์โหลดโมเดล AI จับทรงบับเบิ้ล YOLOv8m-seg ONNX (~104 MB)…')
        try:
            with requests.get(BUBBLE_SEG_URL,stream=True,timeout=90) as resp:
                resp.raise_for_status()
                total=int(resp.headers.get('content-length',0))
                done=0;last_pct=-1
                with tmp.open('wb') as f:
                    for chunk in resp.iter_content(chunk_size=1024*512):
                        if cancel is not None and cancel.is_set():
                            raise InterruptedError('ยกเลิกการดาวน์โหลดโมเดลแล้ว')
                        if not chunk:continue
                        f.write(chunk);done+=len(chunk)
                        if total>0:
                            pct=int(done*100/total)
                            if pct>=last_pct+10:
                                last_pct=pct
                                progress(f'กำลังดาวน์โหลด AI จับทรงบับเบิ้ล… {pct}% ({done//(1024*1024)}/{total//(1024*1024)} MB)')
            if tmp.stat().st_size<5_000_000:
                raise RuntimeError('ไฟล์โมเดลที่ดาวน์โหลดมีขนาดผิดปกติ')
            os.replace(tmp,path)
        finally:
            tmp.unlink(missing_ok=True)
        return self.check(force=True)

    def segment_bubble(self,image,bubble_box,margin=6):
        if os.environ.get('MANHWA_DISABLE_BUBBLE_SEG')=='1':
            return None
        nano_path=bubble_seg_model_path().with_name('manga109-640.ts')
        use_nano=nano_path.is_file()
        if not use_nano and self._session is None and not self.check()['ready']:
            return None
        bw=max(8.0,float(bubble_box[2]-bubble_box[0]))
        bh=max(8.0,float(bubble_box[3]-bubble_box[1]))
        if bw>2400 or bh>2400:return None
        base_pad=max(256,min(512,int(round(max(bw,bh)*.85)))) if use_nano else max(96,min(280,int(round(max(bw,bh)*.85))))
        wide_pad=min(720,max(base_pad*2,int(round(max(bw,bh)*1.6)),min(image.width,560)))
        pads=(base_pad,wide_pad) if wide_pad>base_pad else (base_pad,)

        for attempt,pad in enumerate(pads):
            cbox=bounded_box(bubble_box,image.size,pad)
            cw,ch=cbox[2]-cbox[0],cbox[3]-cbox[1]
            if cw<24 or ch<24:return None
            crop_rgb=np.asarray(image.crop(cbox).convert('RGB'))
            imgsz=640
            scale=min(float(imgsz)/ch,float(imgsz)/cw)
            nw,nh=max(1,int(round(cw*scale))),max(1,int(round(ch*scale)))
            resized=cv2.resize(crop_rgb,(nw,nh),interpolation=cv2.INTER_LINEAR)
            canvas=np.full((imgsz,imgsz,3),114,dtype=np.uint8)
            px=(imgsz-nw)//2;py=(imgsz-nh)//2
            canvas[py:py+nh,px:px+nw]=resized
            blob=(canvas.astype(np.float32)/255.0).transpose(2,0,1)[None,...]
            try:
                with self._lock:
                    if use_nano:
                        import torch
                        if self._nano_model is None:
                            self._nano_device='cuda' if torch.cuda.is_available() else 'cpu'
                            self._nano_model=torch.jit.load(str(nano_path),map_location=self._nano_device).eval()
                        with torch.inference_mode():
                            outputs=self._nano_model(torch.from_numpy(blob).to(self._nano_device))
                            outs=[output.cpu().numpy() for output in outputs]
                    else:
                        outs=self._session.run(None,{self._input_name:blob})
            except Exception:
                return None
            out0=outs[0][0]
            pred=out0.T if out0.shape[0]<out0.shape[1] else out0
            proto=outs[1][0]
            nm=proto.shape[0]
            nc=pred.shape[1]-4-nm
            if nc<1 or pred.shape[0]==0:continue
            scores=pred[:,4:4+nc].max(axis=1)
            keep=np.flatnonzero(scores>=0.28)
            if not len(keep):continue
            pred=pred[keep];scores=scores[keep]
            cx_p,cy_p,w_p,h_p=pred[:,0],pred[:,1],pred[:,2],pred[:,3]
            bx0,by0,bx1,by1=cx_p-w_p*.5,cy_p-h_p*.5,cx_p+w_p*.5,cy_p+h_p*.5
            rx0=np.clip((bx0-px)/scale,0,cw);ry0=np.clip((by0-py)/scale,0,ch)
            rx1=np.clip((bx1-px)/scale,0,cw);ry1=np.clip((by1-py)/scale,0,ch)
            lx0,ly0=bubble_box[0]-cbox[0],bubble_box[1]-cbox[1]
            lx1,ly1=bubble_box[2]-cbox[0],bubble_box[3]-cbox[1]
            lcx,lcy=(lx0+lx1)*.5,(ly0+ly1)*.5
            l_area=max(1.0,(lx1-lx0)*(ly1-ly0))
            best_idx=-1;best_rank=-1.0
            for i in range(len(scores)):
                ca=max(1.0,float((rx1[i]-rx0[i])*(ry1[i]-ry0[i])))
                if ca>cw*ch*.97 or ca<l_area*.30:continue
                ix0=max(lx0,float(rx0[i]));iy0=max(ly0,float(ry0[i]))
                ix1=min(lx1,float(rx1[i]));iy1=min(ly1,float(ry1[i]))
                inter=max(0.0,ix1-ix0)*max(0.0,iy1-iy0)
                ov=inter/max(1.0,min(ca,l_area))
                has_center=(rx0[i]<=lcx<=rx1[i] and ry0[i]<=lcy<=ry1[i])
                if ov<0.30 and not (has_center and ov>=0.15):continue
                size_pen=1.0/(1.0+abs(np.log(max(0.2,ca/l_area)))*.35)
                rank=float(scores[i])*(0.55+0.45*ov)*size_pen*(1.15 if has_center else 0.85)
                if rank>best_rank:best_rank=rank;best_idx=i
            if best_idx<0:continue
            coeff=pred[best_idx,4+nc:4+nc+nm]
            mh,mw=proto.shape[1],proto.shape[2]
            logits=np.tensordot(coeff,proto,axes=([0],[0]))
            sx=mw/float(imgsz);sy=mh/float(imgsz)
            mx0=max(0,int(np.floor(bx0[best_idx]*sx))-1);my0=max(0,int(np.floor(by0[best_idx]*sy))-1)
            mx1=min(mw,int(np.ceil(bx1[best_idx]*sx))+1);my1=min(mh,int(np.ceil(by1[best_idx]*sy))+1)
            cropped_logits=np.full_like(logits,-10.0)
            cropped_logits[my0:my1,mx0:mx1]=logits[my0:my1,mx0:mx1]
            up_640=cv2.resize(cropped_logits,(imgsz,imgsz),interpolation=cv2.INTER_LINEAR)
            sub=up_640[py:py+nh,px:px+nw]
            prob_crop=cv2.resize(sub,(cw,ch),interpolation=cv2.INTER_LINEAR)
            raw_mask=(prob_crop>0.0).astype(np.uint8)*255
            raw_mask=cv2.GaussianBlur(raw_mask,(7,7),1.8)
            raw_mask=(raw_mask>=128).astype(np.uint8)*255
            contours,_=cv2.findContours(raw_mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
            if not contours:continue
            filled=np.zeros((ch,cw),np.uint8)
            main_c=max(contours,key=cv2.contourArea)
            if cv2.contourArea(main_c)<l_area*.28:continue
            cv2.drawContours(filled,[main_c],-1,255,cv2.FILLED)
            # Remove thin protrusions before finding the centre, then inset along the contour.
            distance=cv2.distanceTransform(filled,cv2.DIST_L2,5)
            radius=int(np.clip(distance.max()*.28,2,28))
            kernel=cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(2*radius+1,2*radius+1))
            filled=cv2.bitwise_and(filled,cv2.morphologyEx(filled,cv2.MORPH_OPEN,kernel))
            if not filled[int(np.clip(lcy,0,ch-1)),int(np.clip(lcx,0,cw-1))]:continue
            interior_clipped=(
                (cbox[1]>0 and np.any(filled[0]))
                or (cbox[3]<image.height and np.any(filled[-1]))
                or (cbox[0]>0 and np.any(filled[:,0]))
                or (cbox[2]<image.width and np.any(filled[:,-1]))
            )
            if interior_clipped:
                continue
            erode_r=max(3,int(margin),round(distance.max()*.07))
            safe=cv2.erode(filled,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(2*erode_r+1,2*erode_r+1)),
                           borderType=cv2.BORDER_CONSTANT,borderValue=0)
            if np.count_nonzero(safe)<l_area*.22:continue
            return cbox,safe
        return None


BUBBLE_SEGMENTER=BubbleSegmenter()


@dataclass(frozen=True)
class FontInfo:
    choice: str
    path: str
    family: str
    postscript: str
    weight: int
    italic: int
    cmap: frozenset


def _slug(value):
    return re.sub(r'[^a-z0-9]+','',(value or '').lower())


def _normalize_offset(offset):
    if not offset or not isinstance(offset,(list,tuple)) or len(offset)!=2:
        return []
    dx,dy=round(float(offset[0]),2),round(float(offset[1]),2)
    if not (np.isfinite(dx) and np.isfinite(dy)):
        return []
    return [dx,dy] if (abs(dx)>=0.5 or abs(dy)>=0.5) else []


_FONT_CHOICES_CASEFOLD={name.strip().casefold():name for name in FONT_CHOICES}
_FONT_ALIAS_MAP={
    'mnkrasip':'MN KRASIP',
    'mnkrasipregular':'MN KRASIP',
    'mnkrasipbold':'MN KRASIP',
    'krasip':'MN KRASIP',
    'thsarabunnewbold':'TH Sarabun New Bold',
    'thsarabunnew':'TH Sarabun New Bold',
    'thsarabunnewregular':'TH Sarabun New Bold',
    'thsarabunpsk':'TH Sarabun New Bold',
    'thsarabunpskbold':'TH Sarabun New Bold',
    'thsarabun':'TH Sarabun New Bold',
    'sarabun':'TH Sarabun New Bold',
    'fcmuffin':'FC Muffin',
    'fcmuffinregular':'FC Muffin',
    'fcmuffinbold':'FC Muffin',
    'muffin':'FC Muffin',
    'itim':'Itim',
    'itimregular':'Itim',
    'tfmaniwika':'TF MANIWIKA',
    'tfmaniwikaregular':'TF MANIWIKA',
    'tfmanawika':'TF MANIWIKA',
    'tfmanawikaregular':'TF MANIWIKA',
    'maniwika':'TF MANIWIKA',
    'manawika':'TF MANIWIKA',
    'jstoomtam':'JS Toomtam',
    'jstoomtamregular':'JS Toomtam',
    'toomtam':'JS Toomtam',
    'edmuzazhi':'EDMuzazhi',
    'edmuzazhiregular':'EDMuzazhi',
    'muzazhi':'EDMuzazhi',
    'tflanna':'TF LANNA',
    'tflannaregular':'TF LANNA',
    'tflannabold':'TF LANNA',
    'tfphetai':'TF PHETAI',
    'tfphetairegular':'TF PHETAI',
    'tfphetaibold':'TF PHETAI',
    'tfphethai':'TF PHETAI',
    'tfphethairegular':'TF PHETAI',
    'tfphethaibold':'TF PHETAI',
    'phethai':'TF PHETAI',
    'phetai':'TF PHETAI',
    'tfphethaiitalic':'TF Phethai Italic',
    'tfphetaiitalic':'TF Phethai Italic',
    'iannnnntiger':'iannnnn-TIGER',
    '2005iannnnntiger':'iannnnn-TIGER',
    'layijitamaitine1':'Layiji TaMaiTine1',
    'layijitamaitine1regular':'Layiji TaMaiTine1',
    'layijitamaitine':'Layiji TaMaiTine1',
    'tamaitine1':'Layiji TaMaiTine1',
    'tamaitine':'Layiji TaMaiTine1',
    'layijijarakefadhang':'Layiji JaRaKeFadHang',
    'layijijarakefadhangv10':'Layiji JaRaKeFadHang',
    'layijijarakefadhangv1':'Layiji JaRaKeFadHang',
    'jarakefadhang':'Layiji JaRaKeFadHang',
    'thbaijambold':'TH Baijam Bold',
    'thbaijam':'TH Baijam Bold',
    'thbaijamregular':'TH Baijam Bold',
    'baijambold':'TH Baijam Bold',
    'irisupcbold':'IrisUPC Bold',
    'irisupc':'IrisUPC Bold',
    'irisupcregular':'IrisUPC Bold',
    'upcib':'IrisUPC Bold',
}


def _contains_thai(text):
    return any('\u0e00'<=ch<='\u0e7f' for ch in (text or ''))


def _fuzzy_match_builtin_font(raw_name):
    """Fuzzy-match a slightly misspelled Thai font name against FONT_CHOICES and _FONT_ALIAS_MAP."""
    text=str(raw_name or '').strip()
    if not text:
        return None
    slug=_slug(Path(text).stem if text.lower().endswith(('.ttf','.otf','.ttc')) else text)
    if len(slug)<4:
        return None
    if slug in _FONT_ALIAS_MAP:
        return _FONT_ALIAS_MAP[slug]
    want_italic=('italic' in slug or 'oblique' in slug)
    best_score=0.0
    best_choice=None
    candidates=[(name,_slug(name)) for name in FONT_CHOICES]
    candidates.extend((target,alias_slug) for alias_slug,target in _FONT_ALIAS_MAP.items())
    for target,cand_slug in candidates:
        if not cand_slug:
            continue
        if want_italic and target=='TF PHETAI':
            continue
        score=SequenceMatcher(None,slug,cand_slug).ratio()
        if score>best_score:
            best_score=score
            best_choice=target
    if best_score>=0.80 and best_choice:
        return best_choice
    return None


@lru_cache(maxsize=8)
def _resolve_thai_fallback_cached(custom_sig):
    from windows_text import font_supports_thai, scan_windows_fonts, extract_font_face_ttf, get_font_cmap
    # 1. Primary default & built-in Thai choices
    ordered=[FONT_NAME]+[f for f in FONT_CHOICES if f!=FONT_NAME]
    for name in ordered:
        try:
            info=resolve_font(name)
            if font_supports_thai(info.cmap):
                return info
        except Exception:
            continue
    # 2. User-added custom Thai fonts
    for rec in load_custom_fonts():
        try:
            info=_resolve_custom_font_info(rec)
            if font_supports_thai(info.cmap):
                return info
        except Exception:
            continue
    # 3. Standard Windows system Thai fonts (never English-only fonts)
    sys_priority=(
        'leelawadeeui','leelawadee','tahoma','cordianew','angsananew',
        'browallianew','irisupc','dilleniaupc','eucrosiaupc','freesiaupc',
        'jasmineupc','kodchiangupc','lilyupc','thsarabun','sarabun',
    )
    try:
        scanned=[f for f in scan_windows_fonts() if f.get('has_thai')]
    except Exception:
        scanned=[]
    def _sys_rank(item):
        sl=_slug(item.get('name') or item.get('family') or '')
        for i,tok in enumerate(sys_priority):
            if tok in sl:
                return (0,i,item.get('italic',0))
        return (1,99,item.get('italic',0))
    scanned.sort(key=_sys_rank)
    for item in scanned:
        try:
            p=Path(item['path'])
            idx=int(item.get('font_index',0) or 0)
            cmap=get_font_cmap(p,idx)
            if not font_supports_thai(cmap):
                continue
            playable=extract_font_face_ttf(p,idx)
            return FontInfo(
                item['name'],
                str(playable),
                item['family'],
                item['postscript'],
                int(item.get('weight',400) or 400),
                int(bool(item.get('italic',0))),
                cmap,
            )
        except Exception:
            continue
    raise RuntimeError('ไม่พบฟอนต์ภาษาไทยที่รองรับสระและวรรณยุกต์ครบในเครื่อง')


def resolve_thai_fallback_font():
    """Return an installed FontInfo guaranteed to contain complete Thai consonants, vowels, and tone marks."""
    return _resolve_thai_fallback_cached(_custom_fonts_sig())


@lru_cache(maxsize=512)
def _resolve_safe_thai_cached(raw_str, need_thai, custom_sig):
    from windows_text import font_supports_thai
    candidates=[]
    if raw_str:
        # 1. Exact / case-insensitive / custom / alias match
        if raw_str in FONT_CHOICES:
            candidates.append(raw_str)
        elif raw_str.casefold() in _FONT_CHOICES_CASEFOLD:
            candidates.append(_FONT_CHOICES_CASEFOLD[raw_str.casefold()])
        else:
            custom=_match_custom_font_record(raw_str)
            if custom:
                candidates.append(custom['name'])
            slug=_slug(Path(raw_str).stem if raw_str.lower().endswith(('.ttf','.otf','.ttc')) else raw_str)
            if slug in _FONT_ALIAS_MAP:
                candidates.append(_FONT_ALIAS_MAP[slug])
            else:
                fuzzy=_fuzzy_match_builtin_font(raw_str)
                if fuzzy:
                    candidates.append(fuzzy)
    seen=set()
    for cand in candidates:
        if not cand or cand in seen:
            continue
        seen.add(cand)
        try:
            info=resolve_font(cand)
            if (not need_thai) or font_supports_thai(info.cmap):
                return info.choice,info
        except Exception:
            continue
    fb=resolve_thai_fallback_font()
    return fb.choice,fb


def resolve_safe_thai_font_choice(raw_name, text='', require_thai=True):
    """Resolve a font name (e.g. from `.mtp`) with fuzzy spelling match & guaranteed Thai-glyph fallback.

    Never returns an uninstalled font or an English-only font lacking Thai diacritics when `require_thai` is True.
    Returns `(choice_name, FontInfo)`.
    """
    need_thai=bool(require_thai or _contains_thai(text))
    raw_str=str(raw_name or '').strip()
    return _resolve_safe_thai_cached(raw_str,need_thai,_custom_fonts_sig())


def _match_custom_font_record(text):
    """Find a user-added Windows font record by exact name, case-insensitive name, or PostScript name."""
    if not text:
        return None
    cf=text.casefold()
    slug=_slug(Path(text).stem if text.lower().endswith(('.ttf','.otf','.ttc')) else text)
    for rec in load_custom_fonts():
        if rec['name']==text or rec['name'].casefold()==cf:
            return rec
        if rec['postscript'] and rec['postscript'].casefold()==cf:
            return rec
    if slug:
        for rec in load_custom_fonts():
            if _slug(rec['name'])==slug or _slug(rec['postscript'])==slug:
                return rec
    return None


def normalize_preset_font(choice, default=FONT_NAME):
    """Match known font names (exact, case-insensitive+trim, alias, or custom Windows font) while preserving unlisted custom names."""
    if choice is None:
        return default
    text=str(choice).strip()
    if not text:
        return default
    if text in FONT_CHOICES:
        return text
    ci=_FONT_CHOICES_CASEFOLD.get(text.casefold())
    if ci:
        return ci
    custom=_match_custom_font_record(text)
    if custom:
        return custom['name']
    slug=_slug(Path(text).stem if text.lower().endswith(('.ttf','.otf','.ttc')) else text)
    if slug in _FONT_ALIAS_MAP:
        return _FONT_ALIAS_MAP[slug]
    return text


def normalize_font_choice(choice):
    if not choice:return FONT_NAME
    text=str(choice).strip()
    if text in FONT_CHOICES:return text
    ci=_FONT_CHOICES_CASEFOLD.get(text.casefold())
    if ci:return ci
    custom=_match_custom_font_record(text)
    if custom:return custom['name']
    slug=_slug(Path(text).stem if text.lower().endswith(('.ttf','.otf','.ttc')) else text)
    return _FONT_ALIAS_MAP.get(slug,FONT_NAME)


def _font_roots():
    roots=[]
    local_assets=Path(__file__).resolve().parent/'assets'/'fonts'
    if local_assets.is_dir():roots.append(local_assets)
    user_fonts=Path(os.environ.get('LOCALAPPDATA',''))/'Microsoft/Windows/Fonts'
    if user_fonts.is_dir():roots.append(user_fonts)
    win_fonts=Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts'
    if win_fonts.is_dir():roots.append(win_fonts)
    return roots


_FONT_ENTRY_LOCK=threading.RLock()
_FONT_ENTRY_CACHE={}


def _read_font_entry(path):
    p=Path(path)
    cache_key=None
    try:
        st=os.stat(p)
        cache_key=(os.path.normcase(os.path.abspath(str(p))),st.st_mtime_ns,st.st_size)
        with _FONT_ENTRY_LOCK:
            hit=_FONT_ENTRY_CACHE.get(cache_key)
            if hit is not None:
                return hit
    except OSError:
        pass
    from fontTools.ttLib import TTFont
    with TTFont(p,lazy=True,fontNumber=0) as font:
        names=font['name']
        family=(names.getDebugName(16) or names.getDebugName(1) or p.stem).strip()
        gdi_family=(names.getDebugName(1) or family).strip()
        sub=(names.getDebugName(17) or names.getDebugName(2) or '').strip()
        full=(names.getDebugName(4) or '').strip()
        ps=(names.getDebugName(6) or _slug(full or family)).strip()
        cmap=frozenset(font.getBestCmap() or ())
    sub_all=f'{sub} {full} {ps}'.lower()
    is_italic=int('italic' in sub_all or 'oblique' in sub_all)
    is_bold=int('bold' in sub_all)
    is_thin=int('thin' in sub_all or 'light' in sub_all)
    is_black=int('black' in sub_all or 'heavy' in sub_all)
    weight=700 if (is_bold or is_black) else (300 if is_thin else 400)
    hay=' '.join([_slug(family),_slug(gdi_family),_slug(full),_slug(ps),_slug(p.stem)])
    entry={'path':str(p),'family':gdi_family,'sub':sub,'full':full,'ps':ps,
           'weight':weight,'italic':is_italic,'bold':is_bold,'thin':is_thin,'black':is_black,
           'hay':hay,'cmap':cmap}
    if cache_key is not None:
        with _FONT_ENTRY_LOCK:
            if len(_FONT_ENTRY_CACHE)>=1024:
                _FONT_ENTRY_CACHE.clear()
            _FONT_ENTRY_CACHE[cache_key]=entry
    return entry


@lru_cache(maxsize=4)
def _font_catalog(fast_only=True):
    try:import fontTools.ttLib  # noqa: F401
    except ImportError as exc:raise RuntimeError('รัน install_text_psd_windows.bat ก่อนใช้ Text') from exc
    hints=('sarab','muffin','itim','mani','mana','toom','muza','lanna','phet',
           'krasip','mn','tiger','ian','layiji','tamai','jarake','baijam','iris','upc','fc','tf','js','ed','th')
    paths=[];seen=set()
    env_font=os.environ.get('MANHWA_TEXT_FONT')
    if env_font and Path(env_font).is_file():
        p=Path(env_font).resolve();paths.append(p);seen.add(p)
    for root in _font_roots():
        for p in root.iterdir():
            if not p.is_file() or p.suffix.lower() not in ('.ttf','.otf'):continue
            low=p.stem.lower()
            if fast_only and root.name.lower()=='fonts' and not any(h in low for h in hints):continue
            rp=p.resolve()
            if rp not in seen:seen.add(rp);paths.append(p)
    records=[]
    for p in paths:
        try:
            if p.stat().st_size>15_000_000:continue
            records.append(_read_font_entry(p))
        except Exception:continue
    return records


def _match_entry(choice,records):
    choice=normalize_font_choice(choice)
    if choice=='MN KRASIP':
        matches=(r for r in records if 'krasip' in r['hay'])
        return min(matches,key=lambda r:(r['italic'],r['bold']),default=None)
    if choice=='TH Sarabun New Bold':
        exact=[r for r in records if r['ps']==FONT_POSTSCRIPT]
        if exact:return exact[0]
        cand=[r for r in records if 'thsarabunnew' in r['hay'] and r['bold'] and not r['italic']]
        return cand[0] if cand else None
    if choice=='TH Baijam Bold':
        exact=[r for r in records if r['ps'].lower()=='thbaijam-bold']
        if exact:return exact[0]
        bold_cand=[r for r in records if ('thbaijam' in r['hay'] or 'baijam' in r['hay']) and r['bold'] and not r['italic']]
        if bold_cand:return bold_cand[0]
        reg_cand=[r for r in records if ('thbaijam' in r['hay'] or 'baijam' in r['hay']) and not r['italic']]
        return reg_cand[0] if reg_cand else None
    if choice=='IrisUPC Bold':
        exact=[r for r in records if r['ps'].lower() in ('irisupcbold','irisupc-bold') and not r['italic']]
        if exact:return exact[0]
        bold_cand=[r for r in records if ('irisupc' in r['hay'] or 'upcib' in r['hay']) and r['bold'] and not r['italic']]
        if bold_cand:return bold_cand[0]
        reg_cand=[r for r in records if 'irisupc' in r['hay'] and not r['italic']]
        return reg_cand[0] if reg_cand else None
    if choice=='iannnnn-TIGER':
        cand=[]
        for r in records:
            if ('iannnnntiger' in r['hay'] or ('iannnnn' in r['hay'] and 'tiger' in r['hay'])) and not r['italic']:
                style_rank=0 if (not r['bold'] and not r['thin'] and not r['black']) else (1 if r['bold'] else (2 if r['black'] else 3))
                cand.append((style_rank,r))
        cand.sort(key=lambda x:x[0])
        return cand[0][1] if cand else None
    if choice=='Layiji TaMaiTine1':
        cand=[]
        for r in records:
            if any(k in r['hay'] for k in ('layijitamaitine1','tamaitine1','layijitamaitine','tamaitine','layijitamaitai','tamaitai')):
                has_one=0 if '1' in r['hay'] else 1
                is_shad=1 if 'shad' in r['hay'] else 0
                cand.append(((is_shad,has_one,r['italic']),r))
        cand.sort(key=lambda x:x[0])
        return cand[0][1] if cand else None
    if choice=='Layiji JaRaKeFadHang':
        cand=[r for r in records if any(k in r['hay'] for k in ('layijijarakefadhang','jarakefadhang','jarake'))]
        return cand[0] if cand else None
    rules={
        'FC Muffin':(('fcmuffin','muffin'),False),
        'Itim':(('itim',),False),
        'TF MANIWIKA':(('tfmaniwika','tfmanawika','maniwika','manawika'),False),
        'JS Toomtam':(('jstoomtam','toomtam'),False),
        'EDMuzazhi':(('edmuzazhi','muzazhi'),False),
        'TF LANNA':(('tflanna',),False),
        'TF PHETAI':(('tfphethai','tfphetai','phethai','phetai'),False),
        'TF Phethai Italic':(('tfphethai','tfphetai','phethai','phetai'),True),
    }
    if choice not in rules:
        slug=_slug(choice)
        cf=choice.casefold()
        for r in records:
            if r['ps'].casefold()==cf or r['full'].casefold()==cf or r['family'].casefold()==cf:
                return r
        if slug:
            for r in records:
                if slug in r['hay']:
                    return r
        return None
    tokens,want_italic=rules[choice]
    matches=[]
    for r in records:
        if not any(tok in r['hay'] for tok in tokens):continue
        if want_italic and not r['italic']:continue
        if not want_italic and r['italic']:continue
        rank=(0 if r['hay'].startswith(tokens[0]) else 1,r['bold'])
        matches.append((rank,r))
    if not matches and choice=='TF LANNA':
        for r in records:
            if 'lanna' in r['hay'] and not r['italic']:
                matches.append(((1,r['bold']),r))
    matches.sort(key=lambda item:item[0])
    return matches[0][1] if matches else None


def _resolve_custom_font_info(rec):
    from windows_text import extract_font_face_ttf, get_font_cmap
    raw_path=Path(rec['path'])
    if not raw_path.is_file():
        raise RuntimeError(f'ไม่พบไฟล์ฟอนต์ "{rec["name"]}" ที่ {rec["path"]}')
    idx=max(0,int(rec.get('font_index',0) or 0))
    cmap=get_font_cmap(raw_path,idx)
    playable=extract_font_face_ttf(raw_path,idx)
    return FontInfo(
        rec['name'],
        str(playable),
        rec['family'],
        rec['postscript'],
        int(rec.get('weight',400) or 400),
        int(bool(rec.get('italic',0))),
        cmap,
    )


_MISSING_FONT_SENTINEL=object()


@lru_cache(maxsize=128)
def _resolve_font_cached(canonical, custom_sig):
    custom=_match_custom_font_record(canonical)
    if custom and canonical not in FONT_CHOICES:
        return _resolve_custom_font_info(custom)
    entry=_match_entry(canonical,_font_catalog(True))
    if entry is None:
        entry=_match_entry(canonical,_font_catalog(False))
    if entry is None:
        if custom:
            return _resolve_custom_font_info(custom)
        return _MISSING_FONT_SENTINEL
    return FontInfo(canonical,entry['path'],entry['family'],entry['ps'],entry['weight'],entry['italic'],entry['cmap'])


def resolve_font(choice=FONT_NAME):
    canonical=normalize_font_choice(choice)
    info=_resolve_font_cached(canonical,_custom_fonts_sig())
    if info is _MISSING_FONT_SENTINEL:
        if canonical==FONT_NAME:
            raise RuntimeError('ไม่พบ TH Sarabun New Bold กรุณาติดตั้งฟอนต์นี้แล้วเปิดโปรแกรมใหม่ (ไม่ใช้ฟอนต์อื่นแทน)')
        raise RuntimeError(f'ไม่พบฟอนต์ "{canonical}" ในเครื่อง กรุณาติดตั้งไฟล์ .ttf/.otf ลงใน Windows (หรือวางไว้ในโฟลเดอร์ assets/fonts) แล้วลองอีกครั้ง')
    return info


def _clear_all_font_caches():
    _resolve_font_cached.cache_clear()
    _resolve_thai_fallback_cached.cache_clear()
    _resolve_safe_thai_cached.cache_clear()
    find_font.cache_clear()


resolve_font.cache_clear=_clear_all_font_caches


@lru_cache(maxsize=1)
def find_font():
    info=resolve_font(FONT_NAME)
    return info.path,info.cmap


@lru_cache(maxsize=32)
def _cached_body_ratio(path,family,weight,italic):
    try:
        from windows_text import TextRenderer
        with TextRenderer(48,path,family,weight,italic) as renderer:
            tile=renderer.render(['กขคงจฉชดตบปอ'])
        return float(np.clip(tile.height/48.0,0.28,0.78))
    except Exception:
        return 0.42


def _visual_body_ratio(info):
    return _cached_body_ratio(info.path,info.family,info.weight,info.italic)


def _source_layout_guide(bubble,bw,bh):
    raw_lines=getattr(bubble,'lines',None) or []
    if not raw_lines:
        return None
    bx0,by0,bx1,by1=[float(v) for v in bubble.box]
    valid_boxes=[];heights=[]
    for rec in raw_lines:
        b=rec.get('box') if isinstance(rec,dict) else getattr(rec,'box',None)
        txt=str((rec.get('text','') if isinstance(rec,dict) else getattr(rec,'text','')) or '').strip()
        if not b or len(b)!=4 or not txt:
            continue
        lw=float(b[2]-b[0]);lh=float(b[3]-b[1])
        if lw<6.0 or lh<6.0 or lh>bh*0.82 or lw>bw*1.15:
            continue
        cx=(b[0]+b[2])*0.5;cy=(b[1]+b[3])*0.5
        if not (bx0-12.0<=cx<=bx1+12.0 and by0-12.0<=cy<=by1+12.0):
            continue
        valid_boxes.append(b)
        heights.append(lh if lw>=lh*0.75 else lw)
    if not valid_boxes or not heights:
        return None
    ux0=min(float(b[0]) for b in valid_boxes);uy0=min(float(b[1]) for b in valid_boxes)
    ux1=max(float(b[2]) for b in valid_boxes);uy1=max(float(b[3]) for b in valid_boxes)
    return {
        'orig_w':max(16.0,ux1-ux0),
        'orig_h':max(14.0,uy1-uy0),
        'med_lh':float(np.median(heights)),
        'line_count':len(valid_boxes),
    }


def _adapt_punctuation(text,cmap):
    """Sanitize punctuation/symbols for legacy Thai fonts (`TF LANNA`, `Layiji`, etc.) without failing."""
    from windows_text import find_fallback_font_for_char
    out=[]
    for ch in text:
        if ch=='\n':
            out.append('\n');continue
        if ch.isspace():
            out.append(' ');continue
        if ord(ch) in cmap:
            out.append(ch);continue
        rep=_PUNCT_FALLBACKS.get(ch)
        if rep is not None:
            if rep=='' or all(ord(c) in cmap or c.isspace() for c in rep):
                out.append(rep);continue
            ch=rep[0] if len(rep)==1 else rep
            if len(ch)>1:
                kept=''.join(c for c in ch if ord(c) in cmap or c.isspace())
                if kept:out.append(kept);continue
        sec=_SECONDARY_PUNCT.get(ch)
        if sec is not None and all(ord(c) in cmap or c.isspace() for c in sec):
            out.append(sec);continue
        # Preserve symbols (e.g. ♥ ♡ ♪ ★) that have a verified Windows fallback font glyph!
        if find_fallback_font_for_char(ch) is not None:
            out.append(ch);continue
        if not ch.isalnum() and not ('\u0e00'<=ch<='\u0e7f'):
            if ord('.') in cmap and ch in ('-','—','–','…','~'):
                out.append('.')
            elif ord(' ') in cmap:
                out.append(' ')
            continue
        out.append(ch)
    cleaned='\n'.join(re.sub(r' {2,}',' ',ln).strip() for ln in ''.join(out).split('\n'))
    return cleaned.strip() or text.strip()


def _prepare_render_text_and_font(raw_text,chosen):
    """Adapt text to `chosen` font; if font is missing or lacks Thai glyphs/diacritics, fall back to a full Thai font."""
    from windows_text import find_fallback_font_for_char, font_supports_thai
    has_thai_text=_contains_thai(raw_text)
    try:
        info=resolve_font(chosen)
    except Exception:
        chosen,info=resolve_safe_thai_font_choice(chosen,raw_text,require_thai=has_thai_text or True)
    # Never let an English-only or incomplete font render Thai text (prevents missing vowels/tone marks or □ boxes).
    if has_thai_text and (
        not font_supports_thai(info.cmap)
        or any(('\u0e00'<=ch<='\u0e7f') and ord(ch) not in info.cmap for ch in raw_text)
    ):
        fb_info=resolve_thai_fallback_font()
        fb_adapted=_adapt_punctuation(raw_text,fb_info.cmap)
        return fb_adapted,fb_info,fb_info.choice
    adapted=_adapt_punctuation(raw_text,info.cmap)
    missing=[
        ch for ch in adapted
        if not ch.isspace() and ord(ch) not in info.cmap and find_fallback_font_for_char(ch) is None
    ]
    if missing and chosen!=FONT_NAME:
        fb_info=resolve_thai_fallback_font()
        fb_adapted=_adapt_punctuation(raw_text,fb_info.cmap)
        if not any(
            ord(ch) not in fb_info.cmap and find_fallback_font_for_char(ch) is None
            for ch in fb_adapted if not ch.isspace()
        ):
            return fb_adapted,fb_info,fb_info.choice
    if missing:
        stripped=''.join(
            (ch if (ch.isspace() or ord(ch) in info.cmap or find_fallback_font_for_char(ch) is not None) else ' ')
            for ch in adapted
        )
        stripped='\n'.join(re.sub(r' {2,}',' ',ln).strip() for ln in stripped.split('\n')).strip()
        if stripped:
            return stripped,info,chosen
        raise ValueError(f'ฟอนต์ {chosen} ไม่รองรับข้อความนี้')
    return adapted,info,chosen


def _clamp_box_in_page(box,page_size):
    W,H=page_size
    x0,y0,x1,y1=[float(v) for v in box]
    sw=min(float(W),max(8.0,x1-x0))
    sh=min(float(H),max(8.0,y1-y0))
    nx0=max(0.0,min(float(W)-sw,x0))
    ny0=max(0.0,min(float(H)-sh,y0))
    return [int(round(nx0)),int(round(ny0)),min(int(W),int(round(nx0+sw))),min(int(H),int(round(ny0+sh)))]


def _shift_box_preserving_span(box,dx,dy,page_size,as_int=False):
    W,H=page_size
    x0,y0,x1,y1=[float(v) for v in box]
    sw=x1-x0;sh=y1-y0
    if sw<=W and sh<=H:
        nx0=max(0.0,min(float(W)-sw,x0+float(dx)))
        ny0=max(0.0,min(float(H)-sh,y0+float(dy)))
        res=[nx0,ny0,nx0+sw,ny0+sh]
    else:
        res=[float(v) for v in _clamp_box_in_page([x0+dx,y0+dy,x1+dx,y1+dy],page_size)]
    return [int(round(v)) for v in res] if as_int else res


def _sample_text_color(image,box):
    W,H=image.size
    x0,y0,x1,y1=[float(v) for v in box]
    if x0>x1:x0,x1=x1,x0
    if y0>y1:y0,y1=y1,y0
    ix0=max(0,min(W,int(round(x0))))
    iy0=max(0,min(H,int(round(y0))))
    ix1=max(0,min(W,int(round(x1))))
    iy1=max(0,min(H,int(round(y1))))
    if ix1<=ix0 or iy1<=iy0:
        return [0,0,0]
    pixels=np.asarray(image.crop((ix0,iy0,ix1,iy1)).convert('RGB'),dtype=float)/255
    if pixels.size==0:
        return [0,0,0]
    linear=np.where(pixels<=.04045,pixels/12.92,((pixels+.055)/1.055)**2.4)
    luminance=float(np.median(linear@np.array([.2126,.7152,.0722])))
    return [255,255,255] if luminance<.179 else [0,0,0]


def _apply_angle_to_layer(image,layer,angle,custom_rot=None):
    """Update `layer['box']`, `text_size`, and `rotation` around its center `(cx, cy)`."""
    old_b=layer['box']
    cx=(float(old_b[0])+float(old_b[2]))*0.5
    cy=(float(old_b[1])+float(old_b[3]))*0.5
    base_size=layer.get('text_size')
    if isinstance(base_size,list) and len(base_size)==2 and base_size[0]>0 and base_size[1]>0:
        tw,th=float(base_size[0]),float(base_size[1])
    else:
        tile=rendered_tile(layer['text'],layer['font_size'],layer.get('font_choice',FONT_NAME))
        tw=max(12.0,float(tile.width+6));th=max(12.0,float(tile.height+6))

    ang=float(angle or 0.0)
    if abs(ang)>=0.1:
        r=np.radians(ang)
        rw=abs(tw*np.cos(r))+abs(th*np.sin(r))
        rh=abs(tw*np.sin(r))+abs(th*np.cos(r))
        bounds=_shift_box_preserving_span([cx-rw/2.0,cy-rh/2.0,cx+rw/2.0,cy+rh/2.0],0.0,0.0,image.size,as_int=False)
        layer['box']=bounds
        layer['text_size']=[tw,th]
        layer['rotation']=round(ang,2)
        layer['color']=_sample_text_color(image,bounds)
    else:
        box=_clamp_box_in_page([cx-tw/2.0,cy-th/2.0,cx+tw/2.0,cy+th/2.0],image.size)
        layer['box']=box
        layer.pop('text_size',None)
        layer.pop('rotation',None)
        layer['color']=_sample_text_color(image,box)

    if custom_rot is not None:
        layer['custom_rotation']=round(float(custom_rot),2)
    else:
        layer.pop('custom_rotation',None)
    return layer


def rotate_text_layer(image,bubble,new_angle):
    """Fast O(1) live rotation of a bubble's text layer to `new_angle` degrees."""
    c_rot=_normalize_rotation(new_angle)
    bubble.custom_rotation=c_rot
    layer=getattr(bubble,'text_layer',None)
    if not layer or not layer.get('box'):
        return layout_text(image,bubble)
    eff_angle=c_rot if c_rot is not None else (quad_angle(bubble.quad) if valid_quad(getattr(bubble,'quad',[])) else 0.0)
    updated=dict(layer)
    return _apply_angle_to_layer(image,updated,eff_angle,custom_rot=c_rot)


def fast_direct_layer(image,bubble,translation,font_choice=None,preferred_size=0,center_xy=None,preferred_rot=None):
    """O(1) single-render layer builder for `.mtp` import (avoids slow multi-pass OpenCV on pre-laid chapters)."""
    from windows_text import TextRenderer
    raw_text=(translation or '').strip().replace('\r\n','\n').replace('\r','\n')
    if not raw_text:raise ValueError('กรอบนี้ยังไม่มีคำแปลไทย')
    chosen_req=normalize_font_choice(font_choice or getattr(bubble,'font_choice',None) or FONT_NAME)
    render_text,info,chosen=_prepare_render_text_and_font(raw_text,chosen_req)
    bx0,by0,bx1,by1=[float(v) for v in bubble.box]
    bw=max(24.0,bx1-bx0);bh=max(20.0,by1-by0)
    if preferred_size and preferred_size>=6:
        size=int(np.clip(round(preferred_size),6,1000))
    else:
        body_r=_visual_body_ratio(info)
        est_body=max(9.0,min(20.0,min(bw,bh)*0.11))
        size=int(np.clip(round(est_body/body_r),12,64))
    wrap_w=max(36,min(image.width-12,int(round(bw*0.86))))
    shape=bubble_shape_for_frame(bubble)
    with TextRenderer(size,info.path,info.family,info.weight,info.italic) as renderer:
        if '\n' in render_text and not needs_thai_rewrap(render_text,frame_type=getattr(bubble,'frame_type','normal')):
            lines=[ln.strip() for ln in render_text.split('\n') if ln.strip()] or [render_text.strip()]
        else:
            flat_text=' '.join(ln.strip() for ln in render_text.split('\n') if ln.strip()) if '\n' in render_text else render_text
            lines=smart_thai_wrap(flat_text,wrap_w,renderer,shape=shape)
            if not lines:
                lines=_force_wrap_text(flat_text,wrap_w,renderer)
        tile=renderer.render(lines)
    if center_xy is not None and len(center_xy)==2:
        cx,cy=float(center_xy[0]),float(center_xy[1])
    else:
        cx=(bx0+bx1)*0.5;cy=(by0+by1)*0.5
    pad_w=max(12,tile.width+6);pad_h=max(12,tile.height+6)
    box=_clamp_box_in_page([cx-pad_w/2.0,cy-pad_h/2.0,cx+pad_w/2.0,cy+pad_h/2.0],image.size)
    color=_sample_text_color(image,box)
    q=[list(p) for p in getattr(bubble,'quad',[])]
    out={'text':'\n'.join(lines),'translation':raw_text,'box':box,'bubble_box':[bx0,by0,bx1,by1],
         'bubble_quad':q,'font':info.postscript,'font_size':size,'color':color,'auto_leading':True,
         'alignment':'center','layout_version':'3.1','paragraph_style':'manga-centred',
         'boundary_found':True,'needs_review':False,**CHARACTER_STYLE}
    if chosen!=FONT_NAME:out['font_choice']=chosen
    c_rot=_normalize_rotation(preferred_rot if preferred_rot is not None else getattr(bubble,'custom_rotation',None))
    if c_rot is not None:
        bubble.custom_rotation=c_rot
        out['text_size']=[float(pad_w),float(pad_h)]
        _apply_angle_to_layer(image,out,c_rot,custom_rot=c_rot)
    elif valid_quad(q) and abs(quad_angle(q))>=0.1:
        out['text_size']=[float(pad_w),float(pad_h)]
        _apply_angle_to_layer(image,out,quad_angle(q),custom_rot=None)
    # Normalize editor_box in image pixel coordinates right at load time so Smart Guides & Shift+C
    # share identical frame geometry with box / bubble_box before SmartStitch or Apply Font Preset.
    tbox=out['box']
    ecx=(float(tbox[0])+float(tbox[2]))*0.5
    ecy=(float(tbox[1])+float(tbox[3]))*0.5
    pad_x=max(16.0,float(size)*0.45)
    pad_y=max(20.0,float(size)*0.65)
    tw_e,th_e=out.get('text_size') or (float(tbox[2]-tbox[0]),float(tbox[3]-tbox[1]))
    img_w=float(image.width);img_h=float(image.height)
    full_w=min(img_w,max(float(bw),float(tw_e)+2.0*pad_x))
    full_h=min(img_h,max(float(bh),float(th_e)+2.0*pad_y))
    full_w=max(min(full_w,2.0*ecx,2.0*(img_w-ecx)),min(img_w,float(tw_e)))
    full_h=max(min(full_h,2.0*ecy,2.0*(img_h-ecy)),min(img_h,float(th_e)))
    ncx=min(max(ecx,full_w*0.5),img_w-full_w*0.5)
    ncy=min(max(ecy,full_h*0.5),img_h-full_h*0.5)
    out['editor_box']=[round(ncx-full_w*0.5,2),round(ncy-full_h*0.5,2),
                       round(ncx+full_w*0.5,2),round(ncy+full_h*0.5,2)]
    return out


def scale_text_layer(image,bubble,old_layer,sx,sy,shift_y):
    """Instant O(1) proportional scaling & vertical slice shift of an existing `text_layer` for SmartStitch."""
    raw_text=str(old_layer.get('translation') or bubble.translation or '').strip().replace('\r\n','\n').replace('\r','\n')
    if not raw_text:return {}
    chosen_req=normalize_font_choice(old_layer.get('font_choice') or getattr(bubble,'font_choice',None) or FONT_NAME)
    laid_text=str(old_layer.get('text') or raw_text).strip().replace('\r\n','\n').replace('\r','\n')
    render_text,info,chosen=_prepare_render_text_and_font(laid_text,chosen_req)
    old_sz=float(old_layer.get('font_size',24))
    new_sz=int(np.clip(round(old_sz*min(sx,sy)),6,1000))
    tile=rendered_tile(render_text,new_sz,chosen)
    old_b=old_layer.get('box') or bubble.box
    cx=((float(old_b[0])+float(old_b[2]))*0.5)*sx
    cy=((float(old_b[1])+float(old_b[3]))*0.5)*sy+float(shift_y)
    q=[list(p) for p in getattr(bubble,'quad',[])]
    c_rot=_normalize_rotation(getattr(bubble,'custom_rotation',old_layer.get('custom_rotation')))
    angle=c_rot if c_rot is not None else float(old_layer.get('rotation',0) or 0.0)
    pad_w=max(12,tile.width+6);pad_h=max(12,tile.height+6)
    box=_clamp_box_in_page([cx-pad_w/2.0,cy-pad_h/2.0,cx+pad_w/2.0,cy+pad_h/2.0],image.size)
    color=_sample_text_color(image,box)
    out={'text':render_text,'translation':raw_text,'box':box,'bubble_box':list(bubble.box),
         'bubble_quad':q,'font':info.postscript,'font_size':new_sz,'color':color,'auto_leading':True,
         'alignment':'center','layout_version':'3.1','paragraph_style':'manga-centred',
         'boundary_found':bool(old_layer.get('boundary_found',True)),
         'needs_review':bool(old_layer.get('needs_review',False)),**CHARACTER_STYLE}
    if abs(angle)>=0.1 or c_rot is not None:
        out['text_size']=[float(pad_w),float(pad_h)]
        _apply_angle_to_layer(image,out,angle,custom_rot=c_rot)
    if chosen!=FONT_NAME:out['font_choice']=chosen
    c_size=int(getattr(bubble,'custom_size',0) or 0)
    c_width=int(getattr(bubble,'custom_width',0) or 0)
    c_off=_normalize_offset(getattr(bubble,'text_offset',[]))
    if c_size>0:out['custom_size']=c_size
    if c_width>0:out['custom_width']=c_width
    if c_off:out['text_offset']=c_off
    out.update({k:old_layer[k] for k in ('stroke','gradient','color_overlay','outer_glow','motion_blur','manual_effects') if k in old_layer})
    if old_layer.get('color_spans'):
        from text_style_sampler import remap_color_spans
        out['color_spans']=remap_color_spans(old_layer['color_spans'],old_layer.get('text',''),out.get('text',''))
    return out


def move_text_layer(image,bubble,delta_xy):
    """Fast O(1) reposition of an existing laid-out text layer by `delta_xy`."""
    cur_off=_normalize_offset(getattr(bubble,'text_offset',[])) or [0.0,0.0]
    new_off=_normalize_offset([cur_off[0]+float(delta_xy[0]),cur_off[1]+float(delta_xy[1])])
    bubble.text_offset=new_off
    layer=getattr(bubble,'text_layer',None)
    if not layer or not layer.get('box'):
        return layout_text(image,bubble)
    old_applied=_normalize_offset(layer.get('text_offset',[])) or [0.0,0.0]
    actual_target=new_off or [0.0,0.0]
    inc_dx=actual_target[0]-old_applied[0]
    inc_dy=actual_target[1]-old_applied[1]
    is_tilted=bool(layer.get('rotation',0))
    old_box=layer['box']
    new_box=_shift_box_preserving_span(old_box,inc_dx,inc_dy,image.size,as_int=not is_tilted)
    real_dx=(new_box[0]-old_box[0])+old_applied[0]
    real_dy=(new_box[1]-old_box[1])+old_applied[1]
    real_off=_normalize_offset([real_dx,real_dy])
    bubble.text_offset=real_off
    updated=dict(layer,box=new_box,color=_sample_text_color(image,new_box))
    if real_off:updated['text_offset']=real_off
    else:updated.pop('text_offset',None)
    return updated


def normalize(value):return ' '.join(value.split())


class TranslationFormatError(ValueError):
    def __init__(self,message,line):
        self.line=line
        super().__init__(f'บรรทัด {line}: {message}')


def translation_template(pages):
    return '\n\n'.join(f'รหัส: {b.id}\nคำต้นฉบับ: {normalize(b.text)}\nคำแปลไทย: {b.translation.strip()}'
                      for p in pages for b in p.bubbles)


def _one_label_typo(a,b):
    if abs(len(a)-len(b))>1:return False
    if len(a)==len(b):return sum(x!=y for x,y in zip(a,b))<=1
    if len(a)>len(b):a,b=b,a
    for i in range(len(a)):
        if a[i]!=b[i]:return a[i:]==b[i+1:]
    return True


def translation_header(line):
    keys={'รหัส':'id','คำต้นฉบับ':'source','คำแปลไทย':'translation'}
    aliases={'id':'id','รหัสกรอบ':'id','ต้นฉบับ':'source','ข้อความต้นฉบับ':'source',
             'original':'source','source':'source','คำแปล':'translation',
             'คำแปลภาษาไทย':'translation','translation':'translation','thai':'translation'}
    label=re.sub(r'^(?:[-*•]\s+|\d+[.)]\s+)','',line)
    label=re.sub(r'^(\*\*|__)([^:：\n]{1,30}?)(\s*[:：])?\1',lambda m:m[2]+(m[3] or ''),label)
    match=re.match(r'^([^:：]{1,30})\s*[:：]\s*(.*)$',label)
    if not match:return None
    name=re.sub(r'[\s\u200b\ufeff]','',match[1]).casefold()
    key=keys.get(name) or aliases.get(name)
    if not key and len(name)>=6:
        matches=[value for title,value in keys.items() if len(title)>=6 and _one_label_typo(name,title)]
        if len(matches)==1:key=matches[0]
    if not key:return None
    canonical=next(title for title,value in keys.items() if value==key)
    return key,match[2],canonical,(canonical!=match[1].strip())


def _text_skeleton(value):
    import unicodedata
    return ''.join(c for c in unicodedata.normalize('NFKC',value or '').casefold()
                   if c.isalnum() or unicodedata.category(c).startswith('M'))


def _has_thai(value):
    return any('\u0e00'<=ch<='\u0e7f' for ch in (value or ''))


def export_source_script(pages, mode='numbered'):
    if mode == 'id_template':
        return translation_template(pages)
    if mode not in ('numbered', 'plain_lines'):
        raise ValueError('รูปแบบส่งออกไม่ถูกต้อง')
    lines = [normalize(b.text) or '[กรอบว่าง]' for p in pages for b in p.bubbles]
    if mode == 'numbered':
        lines = [f'{i}. {line}' for i, line in enumerate(lines, 1)]
    return '\n'.join(lines)


_LIST_ITEM = re.compile(r'^\s*(?:\[#?(\d+)\]|#(\d+)|([0-9]+)(?:[.)]|(?=\s)))\s*(.*)$')
_INDEX_CELL = re.compile(r'(?:\[#?(\d+)\]|#?(\d+))')


def _align_sources(bubbles, items):
    """Monotone source alignment. items contain (optional number, source, translation)."""
    m, n = len(bubbles), len(items)
    back = np.zeros((m+1,n+1),dtype=np.uint8)
    prev = np.zeros(n+1)
    sources = [_text_skeleton(source) for _, source, _ in items]
    for i, bubble in enumerate(bubbles,1):
        key = _text_skeleton(bubble.text)
        current = np.zeros(n+1)
        for j,(number,source,_) in enumerate(items,1):
            other = sources[j-1]
            if key and other:
                similarity = 1 if key == other else SequenceMatcher(None,key,other).ratio()
            else:
                similarity = float(normalize(bubble.text)==normalize(source))
            position = 1-abs((i-.5)/max(1,m)-(j-.5)/max(1,n))
            score = prev[j-1]+similarity+.15*position+.18*(number==i) if similarity>=.55 else -1
            if score>=max(prev[j],current[j-1]):
                current[j]=score
                back[i,j]=3
            elif prev[j]>=current[j-1]:
                current[j]=prev[j]
                back[i,j]=1
            else:
                current[j]=current[j-1]
                back[i,j]=2
        prev=current
    matches={}
    i,j=m,n
    while i and j:
        op=back[i,j]
        if op==3:
            matches[i-1]=j-1
            i-=1
            j-=1
        elif op==1:
            i-=1
        else:
            j-=1
    return matches


def _labelled_items(rows):
    items=[]
    record={}
    field=None
    for line in rows:
        header=translation_header(line.strip())
        if header:
            field,value=header[:2]
            if field=='source' and record:
                if 'translation' not in record:raise ValueError('รายการขาดคำแปลไทย')
                items.append((None,record['source'],record['translation']))
                record={}
            if field in record or (field=='translation' and 'source' not in record):
                raise ValueError('หัวข้อคำต้นฉบับและคำแปลไทยไม่เข้าคู่')
            record[field]=value
        elif field:
            record[field]+='\n'+line.strip()
        else:
            raise ValueError('พบข้อความก่อนหัวข้อคำต้นฉบับ')
    if 'translation' not in record:raise ValueError('รายการขาดคำแปลไทย')
    items.append((None,record['source'],record['translation']))
    return items


def _match_truncated_bubble_id(raw_id, targets):
    """Match a bubble ID exactly, or via unique prefix/substring when AI truncated 1-4 chars.

    Returns `(matched_id, was_truncated)`. If not uniquely matched, returns `(None, False)`.
    """
    cand = str(raw_id or '').strip().strip('`*_ ')
    if not cand:
        return None, False
    if cand in targets:
        return cand, False
    cand_low = cand.lower()
    exact_ci = [tid for tid in targets if tid.lower() == cand_low]
    if len(exact_ci) == 1:
        return exact_ci[0], False
    if len(cand) >= 6:
        prefix_matches = [
            tid for tid in targets
            if 1 <= (len(tid) - len(cand)) <= 4 and tid.lower().startswith(cand_low)
        ]
        if len(prefix_matches) == 1:
            return prefix_matches[0], True
        sub_matches = [
            tid for tid in targets
            if 1 <= (len(tid) - len(cand)) <= 4 and cand_low in tid.lower()
        ]
        if len(sub_matches) == 1:
            return sub_matches[0], True
    return None, False


def detect_and_parse_translations(text, pages, *, strict_ids=False):
    bubbles=[b for p in pages for b in p.bubbles]
    if len({b.id for b in bubbles})!=len(bubbles):raise ValueError('รหัสกรอบซ้ำในโปรเจกต์')
    rows=[r for r in text.lstrip('\ufeff').splitlines() if r.strip()]
    if len(rows)>=2 and re.fullmatch(r'```(?:txt|text|plaintext)?',rows[0].strip(),re.I) and rows[-1].strip()=='```':
        rows=rows[1:-1]
    if not rows:raise ValueError('ยังไม่มีคำแปลให้นำเข้า')
    headers=[(translation_header(r.strip()) or (None,))[0] for r in rows]
    notes=[]
    changes={}
    items=[]
    extra=0
    id_details={'truncated_matches': [], 'skipped_missing_ids': [], 'skipped_duplicate_ids': []}
    if 'id' in headers:
        fmt='id_template'
        changes=_parse_id_template(text,pages,notes,strict_ids=strict_ids,details=id_details)
    elif sum('\t' in r for r in rows)>.6*len(rows):
        fmt='tsv'
        for row in rows:
            cells=[c.strip() for c in row.split('\t')]
            if len(cells)<2:
                extra+=1
                continue
            num=_INDEX_CELL.fullmatch(cells[0])
            index=int(next(g for g in num.groups() if g)) if num else None
            if len(cells)>=3:
                items.append((index,cells[1], '\t'.join(cells[2:])))
            elif num or not cells[0]:
                items.append((index if num else len(items)+1,None,cells[1]))
            else:
                items.append((None,cells[0],cells[1]))
    elif _LIST_ITEM.match(rows[0]):
        fmt='numbered'
        groups={}
        for row in rows:
            match=_LIST_ITEM.match(row)
            if match:
                number=int(next(x for x in match.groups()[:3] if x))
                groups.setdefault(number,[]).append(match[4].strip())
            else:
                groups[number][-1]+='\n'+row.strip()
        for number,parts in sorted(groups.items()):
            if len(parts)==1:
                items.append((number,None,parts[0]))
            elif len(parts)==2:
                if _has_thai(parts[0]) and _has_thai(parts[1]):
                    raise ValueError(f'พบคำแปลสองรายการสำหรับเลขข้อ {number}')
                items.append((number,parts[0],parts[1]))
            else:raise ValueError(f'เลขข้อ {number} ซ้ำ กรุณาตรวจไฟล์')
    elif 'source' in headers or 'translation' in headers:
        fmt='labelled_pairs'
        items=_labelled_items(rows)
    elif len(rows)%2==0 and all(not _has_thai(a) and _has_thai(b) for a,b in zip(rows[::2],rows[1::2])):
        fmt='alternating_pairs'
        items=[(None,a,b) for a,b in zip(rows[::2],rows[1::2])]
    else:
        fmt='plain_lines'
        items=[(i,None,re.sub(r'\s*(?://|\|)\s*','\n',row.strip())) for i,row in enumerate(rows,1)]
        if len(rows)!=len(bubbles):
            notes.append(f'มีคำแปล {len(rows)} บรรทัด แต่โปรเจกต์มี {len(bubbles)} กรอบ โปรดตรวจลำดับก่อนยืนยัน')
    paired=[]
    for index,source,value in items:
        if source is not None:
            paired.append((index,source,value))
        elif index is not None and 1<=index<=len(bubbles) and bubbles[index-1].id not in changes:
            if value.strip():changes[bubbles[index-1].id]=value.strip()
        else:
            extra+=1
    if paired:
        free=[i for i,b in enumerate(bubbles) if b.id not in changes]
        matches=_align_sources([bubbles[i] for i in free],paired)
        extra+=len(paired)-len(matches)
        for i,j in matches.items():
            value=paired[j][2].strip()
            if value:changes[bubbles[free[i]].id]=value
    tags={}
    for bid,value in changes.items():
        category,changes[bid]=extract_frame_tag(value)
        if category:tags[bid]=category
    samples=[(i,b.text,changes[b.id]) for i,b in enumerate(bubbles,1) if b.id in changes][:5]
    truncated_matches=id_details['truncated_matches']
    skipped_missing_ids=id_details['skipped_missing_ids']
    skipped_duplicate_ids=id_details['skipped_duplicate_ids']
    extra_total=extra+len(skipped_missing_ids)
    if extra:notes.append(f'มี {extra} รายการที่จับคู่ไม่ได้')
    return changes,dict(
        detected_format=fmt,
        matched_count=len(changes),
        total_bubbles=len(bubbles),
        unmatched_bubbles=len(bubbles)-len(changes),
        extra_items=extra_total,
        truncated_matches=truncated_matches,
        truncated_count=len(truncated_matches),
        skipped_missing_ids=skipped_missing_ids,
        skipped_missing_count=len(skipped_missing_ids),
        skipped_duplicate_ids=skipped_duplicate_ids,
        frame_tags=tags,
        samples=samples,
        warnings=notes,
    )


def parse_translations(text,pages,notices=None):
    changes,report=detect_and_parse_translations(text,pages,strict_ids=True)
    # Preserve the legacy API's ambiguity/error policy for a single unnumbered pair.
    if report['detected_format']=='labelled_pairs' and sum(
            (translation_header(row.strip()) or (None,))[0]=='source' for row in text.splitlines())==1:
        _parse_id_template(text,pages,None,strict_ids=True)
    for page in pages:
        for bubble in page.bubbles:
            if bubble.id in report["frame_tags"]:
                bubble.frame_type=report["frame_tags"][bubble.id]
                bubble.frame_type_locked=True
    if notices is not None:notices.extend(report['warnings'])
    if not changes:raise ValueError('ไม่มีคำแปลที่จับคู่ได้')
    return changes


def _parse_id_template(text,pages,notices=None,*,strict_ids=False,details=None):
    """Use exact IDs as authority, with unique truncated-ID recovery & tolerant skip of deleted IDs."""
    notes=[]
    truncated_matches=[]
    skipped_missing_ids=[]
    skipped_duplicate_ids=[]
    targets={b.id:b for p in pages for b in p.bubbles}
    if len(targets)!=sum(len(p.bubbles) for p in pages):raise ValueError('โปรเจกต์มีรหัสกรอบซ้ำ กรุณาตรวจโปรเจกต์ก่อนนำเข้า')
    rows=text.lstrip('\ufeff').splitlines()
    meaningful=[i for i,row in enumerate(rows) if row.strip()]
    if len(meaningful)>=2 and re.fullmatch(r'```(?:txt|text|plaintext)?',rows[meaningful[0]].strip(),re.I) and rows[meaningful[-1]].strip()=='```':
        rows[meaningful[0]]=rows[meaningful[-1]]=''
    records=[];current={};field=None;start=1
    keys={'รหัส':'id','คำต้นฉบับ':'source','คำแปลไทย':'translation'}
    for lineno,raw in enumerate(rows,1):
        line=raw.strip()
        if not line:continue
        match=translation_header(line)
        if match:
            key,value,canonical,corrected=match
            if corrected:notes.append(f'บรรทัด {lineno}: อ่านหัวข้อเป็น {canonical}:')
            if key=='id' or (key=='source' and 'source' in current):
                if current:records.append((start,current))
                current={}
            if not current:start=lineno
            if key in current:
                if strict_ids:
                    raise TranslationFormatError('หัวข้อซ้ำในรายการคำแปล: '+canonical,lineno)
                notes.append(f'บรรทัด {lineno}: พบหัวข้อซ้ำ ({canonical}:) — ข้ามบรรทัดนี้')
                continue
            current[key]=value;field=key
        elif field in ('source','translation'):current[field]+='\n'+line
        else:
            if strict_ids:
                raise TranslationFormatError('อ่านหัวข้อไม่ออก: '+line[:100]+'\nใช้ รหัส: / คำต้นฉบับ: / คำแปลไทย: หรือรูปแบบ [#1] จากไดร์ฟ',lineno)
            notes.append(f'บรรทัด {lineno}: ข้ามข้อความที่ไม่ใช่หัวข้อ ({line[:60]})')
    if current:records.append((start,current))
    changes={};seen=set()
    first_missing_err=None
    for lineno,record in records:
        required=('translation',) if record.get('id') else ('source','translation')
        if any(key not in record for key in required):
            missing=[label+':' for label,key in keys.items() if key in required and key not in record]
            err_msg='รายการนี้ขาดหัวข้อ '+', '.join(missing)
            if strict_ids:
                raise TranslationFormatError(err_msg,lineno)
            if first_missing_err is None:
                first_missing_err=(err_msg,lineno)
            notes.append(f'บรรทัด {lineno}: ข้ามรายการที่ไม่สมบูรณ์ ({err_msg})')
            continue
        raw_bid=record.get('id')
        bid=raw_bid
        if bid is None:
            matches=[b.id for b in targets.values() if normalize(b.text)==normalize(record['source'])]
            if len(matches)!=1:
                skel=_text_skeleton(record['source'])
                matches=[b.id for b in targets.values() if skel and _text_skeleton(b.text)==skel] if skel else []
            if len(matches)!=1:
                if strict_ids:
                    raise TranslationFormatError('คำต้นฉบับซ้ำหรือหาไม่พบ กรุณาใช้ไฟล์ส่งแปลที่มีรหัสกรอบ หรือรูปแบบ [#1]',lineno)
                skipped_missing_ids.append({'line': lineno, 'raw_id': str(record.get('source') or '')[:40]})
                notes.append(f'บรรทัด {lineno}: ข้ามรายการที่จับคู่คำต้นฉบับไม่ได้')
                continue
            bid=matches[0]
        else:
            matched_bid, was_truncated = _match_truncated_bubble_id(raw_bid, targets)
            if matched_bid is None:
                if strict_ids:
                    raise TranslationFormatError('ไม่พบรหัสกรอบในโปรเจกต์นี้: '+str(raw_bid),lineno)
                skipped_missing_ids.append({'line': lineno, 'raw_id': str(raw_bid).strip()})
                notes.append(f'บรรทัด {lineno}: ข้ามรหัสกรอบที่ไม่พบในโปรเจกต์ ({str(raw_bid).strip()})')
                continue
            if was_truncated:
                truncated_matches.append({'line': lineno, 'raw_id': str(raw_bid).strip(), 'matched_id': matched_bid})
                notes.append(f'บรรทัด {lineno}: จับคู่รหัสแหว่ง {str(raw_bid).strip()} → {matched_bid}')
            bid=matched_bid
        if bid in seen:
            if strict_ids:
                raise TranslationFormatError('รหัสกรอบซ้ำในคำแปล: '+bid,lineno)
            skipped_duplicate_ids.append({'line': lineno, 'raw_id': str(raw_bid or bid).strip(), 'matched_id': bid})
            notes.append(f'บรรทัด {lineno}: ข้ามรหัสกรอบซ้ำ ({bid})')
            continue
        seen.add(bid)
        if 'source' not in record or normalize(targets[bid].text)!=normalize(record['source']):
            notes.append(f'บรรทัด {lineno}: ใช้รหัสกรอบ {bid} จับคู่คำแปล แม้ต้นฉบับต่างหรือไม่มี — เก็บต้นฉบับในโปรเจกต์เดิม')
        value=record['translation'].strip()
        if value:changes[bid]=value
    if details is not None:
        details['truncated_matches']=truncated_matches
        details['skipped_missing_ids']=skipped_missing_ids
        details['skipped_duplicate_ids']=skipped_duplicate_ids
    if not changes:
        if skipped_missing_ids:
            sample_lines=', '.join(str(x['line']) for x in skipped_missing_ids[:5])
            raise TranslationFormatError(
                f'ไม่พบรหัสกรอบที่ตรงกับโปรเจกต์นี้เลย (ข้ามทั้งหมด {len(skipped_missing_ids)} รายการ · บรรทัด {sample_lines})',
                skipped_missing_ids[0]['line'],
            )
        if first_missing_err is not None:
            raise TranslationFormatError(first_missing_err[0], first_missing_err[1])
        raise ValueError('ยังไม่มีคำแปลไทยให้นำเข้า — ตรวจว่าเปิดไฟล์ที่แปลเสร็จแล้ว และมีข้อความหลัง คำแปลไทย:')
    if notices is not None:notices.extend(notes)
    return changes


def largest_rectangle(mask):
    heights=np.zeros(mask.shape[1],dtype=int);best=(0,[0,0,0,0])
    for y,row in enumerate(mask):
        heights=np.where(row>0,heights+1,0);stack=[]
        for x in range(len(heights)+1):
            value=int(heights[x]) if x<len(heights) else 0;start=x
            while stack and stack[-1][1]>value:
                left,height=stack.pop();size=height*(x-left)
                if size>best[0]:best=(size,[left,y-height+1,x,y+1])
                start=left
            if not stack or stack[-1][1]<value:stack.append((start,value))
    return best[1]


def _distance_core_centroid(mask, core_ratio=0.75, distance=None):
    """Weighted centroid of the deepest inscribed core (dist >= core_ratio * max_dist).

    Ignores thin speech tails, asymmetric shout spikes, and crooked bubble walls
    while staying smoothly centered across flat interior plateaus.
    """
    binary = (mask > 0).astype(np.uint8)
    if not np.any(binary):
        return mask.shape[1] / 2.0, mask.shape[0] / 2.0, 0.0
    if distance is None:
        bx, by, bw, bh = cv2.boundingRect(binary)
        if bw <= 0 or bh <= 0:
            return mask.shape[1] / 2.0, mask.shape[0] / 2.0, 0.0
        sub = binary[by:by + bh, bx:bx + bw]
        sub_dist = cv2.distanceTransform(np.pad(sub, 1), cv2.DIST_L2, 5)[1:-1, 1:-1]
    else:
        bx, by = 0, 0
        sub = binary
        sub_dist = distance
    r_max = float(sub_dist.max())
    if r_max <= 1.0:
        ys, xs = np.nonzero(sub)
        return float(xs.mean()) + bx, float(ys.mean()) + by, r_max
    peak_y, peak_x = np.unravel_index(int(np.argmax(sub_dist)), sub_dist.shape)
    core_mask = (sub_dist >= r_max * float(core_ratio)).astype(np.uint8)
    cx0, cy0, cw, ch = cv2.boundingRect(core_mask)
    if cw <= 0 or ch <= 0:
        return float(peak_x + bx), float(peak_y + by), r_max
    core_crop = core_mask[cy0:cy0 + ch, cx0:cx0 + cw]
    dist_crop = sub_dist[cy0:cy0 + ch, cx0:cx0 + cw]
    _, labels = cv2.connectedComponents(core_crop)
    py_c, px_c = peak_y - cy0, peak_x - cx0
    peak_label = int(labels[py_c, px_c]) if (0 <= py_c < ch and 0 <= px_c < cw) else 0
    lobe = (labels == peak_label) if peak_label > 0 else (core_crop > 0)
    ys, xs = np.nonzero(lobe)
    if len(xs) == 0:
        return float(peak_x + bx), float(peak_y + by), r_max
    w = dist_crop[ys, xs].astype(np.float64)
    w_sum = float(w.sum())
    if w_sum <= 1e-6:
        return float(peak_x + bx), float(peak_y + by), r_max
    cx_sub = float(np.dot(xs, w) / w_sum) + cx0
    cy_sub = float(np.dot(ys, w) / w_sum) + cy0
    ix = max(0, min(sub.shape[1] - 1, int(round(cx_sub))))
    iy = max(0, min(sub.shape[0] - 1, int(round(cy_sub))))
    if not sub[iy, ix]:
        return float(peak_x + bx), float(peak_y + by), r_max
    return cx_sub + bx, cy_sub + by, r_max


def pole_of_inaccessibility(mask):
    cx, cy, r_max = _distance_core_centroid(mask, core_ratio=0.75)
    return int(round(cx)), int(round(cy)), r_max


def _extract_clean_bubble_mask(clean_img, bubble_box, *, seg_mask=None, use_segmenter=True, work_max_side=0):
    """Extract an enclosed bubble interior mask on a clean/inpainted image.

    Always operates strictly on a small ROI around `bubble_box` (never runs
    flood-fill or distanceTransform on a full long webtoon page). Supports both
    explicit / YOLO segment masks and fast uint8 multi-seed flood-fill.
    Returns `(rbox, mask_uint8)` (or `(rbox, mask_uint8, scale)` when `work_max_side > 0`)
    or `None` when unenclosed (floating text).
    """
    W, H = clean_img.size
    bx0, by0, bx1, by1 = [float(v) for v in bubble_box]
    bw, bh = max(1.0, bx1 - bx0), max(1.0, by1 - by0)
    box_area = bw * bh
    roi_pad = max(80, min(112, int(round(max(bw, bh) * 0.25))))
    ret_scale = (work_max_side > 0)

    def _pack(rb, m, sc=1.0):
        return (rb, m, sc) if ret_scale else (rb, m)

    if seg_mask is not None:
        if isinstance(seg_mask, tuple) and len(seg_mask) == 2:
            rbox, raw_m = seg_mask
            m_u8 = (np.asarray(raw_m) > 0).astype(np.uint8) * 255
            if np.count_nonzero(m_u8) >= max(40, int(box_area * 0.08)):
                rx, ry, rw_m, rh_m = cv2.boundingRect(m_u8)
                if rw_m > 0 and rh_m > 0:
                    return _pack([int(rbox[0]) + rx, int(rbox[1]) + ry, int(rbox[0]) + rx + rw_m, int(rbox[1]) + ry + rh_m], m_u8[ry:ry + rh_m, rx:rx + rw_m])
        else:
            arr_raw = np.asarray(seg_mask)
            if arr_raw.ndim == 2 and arr_raw.shape[0] == H and arr_raw.shape[1] == W:
                rbox = bounded_box(bubble_box, (W, H), roi_pad)
                roi_m = (arr_raw[rbox[1]:rbox[3], rbox[0]:rbox[2]] > 0).astype(np.uint8) * 255
                if np.count_nonzero(roi_m) >= max(40, int(box_area * 0.08)):
                    rx, ry, rw_m, rh_m = cv2.boundingRect(roi_m)
                    if rw_m > 0 and rh_m > 0:
                        return _pack([rbox[0] + rx, rbox[1] + ry, rbox[0] + rx + rw_m, rbox[1] + ry + rh_m], roi_m[ry:ry + rh_m, rx:rx + rw_m])

    if use_segmenter:
        seg_out = BUBBLE_SEGMENTER.segment_bubble(clean_img, bubble_box, margin=2)
        if seg_out is not None:
            rbox, safe = seg_out
            if np.count_nonzero(safe) >= max(40, int(box_area * 0.12)):
                m_u8 = (safe > 0).astype(np.uint8) * 255
                rx, ry, rw_m, rh_m = cv2.boundingRect(m_u8)
                if rw_m > 0 and rh_m > 0:
                    return _pack([int(rbox[0]) + rx, int(rbox[1]) + ry, int(rbox[0]) + rx + rw_m, int(rbox[1]) + ry + rh_m], m_u8[ry:ry + rh_m, rx:rx + rw_m])

    # Fast uint8 multi-seed flood-fill strictly inside a small ROI around bubble_box (margin 80..112px).
    rbox = bounded_box(bubble_box, clean_img.size, roi_pad)
    rw_orig, rh_orig = rbox[2] - rbox[0], rbox[3] - rbox[1]
    if rw_orig < 12 or rh_orig < 12:
        return None
    crop = clean_img.crop(rbox)
    rgb_full = np.asarray(crop if crop.mode == 'RGB' else crop.convert('RGB'), dtype=np.uint8)
    scale = 1.0
    if work_max_side > 0 and max(rw_orig, rh_orig) > work_max_side:
        scale = float(work_max_side) / float(max(rw_orig, rh_orig))
        rw = max(16, int(round(rw_orig * scale)))
        rh = max(16, int(round(rh_orig * scale)))
        rgb_u8 = cv2.resize(rgb_full, (rw, rh), interpolation=cv2.INTER_LINEAR)
    else:
        rw, rh = rw_orig, rh_orig
        rgb_u8 = np.array(rgb_full, dtype=np.uint8, copy=True)
    sx_ratio = rw / float(rw_orig)
    sy_ratio = rh / float(rh_orig)
    s_area = sx_ratio * sy_ratio
    lx0 = max(0, min(rw - 1, int(round((bx0 - rbox[0]) * sx_ratio))))
    ly0 = max(0, min(rh - 1, int(round((by0 - rbox[1]) * sy_ratio))))
    lx1 = max(lx0 + 1, min(rw, int(round((bx1 - rbox[0]) * sx_ratio))))
    ly1 = max(ly0 + 1, min(rh, int(round((by1 - rbox[1]) * sy_ratio))))
    lcx = max(0, min(rw - 1, int(round((lx0 + lx1) * 0.5))))
    lcy = max(0, min(rh - 1, int(round((ly0 + ly1) * 0.5))))

    # Candidate seeds: center first, then a 4x4 grid inside bubble_box so even an extreme tail
    # pulling bbox center outside the oval still finds the enclosed main chamber.
    x_pad = max(1, int((lx1 - lx0) * 0.16))
    y_pad = max(1, int((ly1 - ly0) * 0.16))
    x_a, x_b = lx0 + x_pad, max(lx0 + 1, lx1 - x_pad)
    y_a, y_b = ly0 + y_pad, max(ly0 + 1, ly1 - y_pad)
    xs_i = [max(0, min(rw - 1, int(round(x_a + (x_b - x_a) * k / 3.0)))) for k in range(4)]
    ys_i = [max(0, min(rh - 1, int(round(y_a + (y_b - y_a) * k / 3.0)))) for k in range(4)]
    seeds = [(lcx, lcy)]
    for sy_p in ys_i:
        for sx_p in xs_i:
            pt = (sx_p, sy_p)
            if pt != (lcx, lcy):
                seeds.append(pt)

    ring_k = np.ones((5, 5), np.uint8)
    ff_flags = 4 | (255 << 8) | cv2.FLOODFILL_MASK_ONLY | cv2.FLOODFILL_FIXED_RANGE
    ff_mask = np.zeros((rh + 2, rw + 2), dtype=np.uint8)
    box_pix_total = max(1, (lx1 - lx0) * (ly1 - ly0))
    scaled_box_area = box_area * s_area

    best = None  # (score, sub_rbox, sub_filled)
    for tol_i in (24, 38):
        visited = np.zeros((rh, rw), dtype=np.uint8)
        leaked_in_box = 0
        lo_up = (tol_i, tol_i, tol_i)
        prev_rect = None
        for sx, sy in seeds:
            if visited[sy, sx]:
                continue
            if prev_rect is not None:
                px0, py0, pw, ph = prev_rect
                ff_mask[py0 + 1:py0 + ph + 1, px0 + 1:px0 + pw + 1] = 0
            count, _, _, (fx, fy, fw, fh) = cv2.floodFill(rgb_u8, ff_mask, (sx, sy), 0, lo_up, lo_up, ff_flags)
            prev_rect = (fx, fy, fw, fh)
            if count <= 0:
                continue
            comp_u8 = ff_mask[1:-1, 1:-1]
            visited[fy:fy + fh, fx:fx + fw] |= comp_u8[fy:fy + fh, fx:fx + fw]

            # Leak guard: reject components that touch any non-page-edge ROI border,
            # touch > 1 ROI side (even near page edges), or exceed 2.2x bubble_box area.
            touches_l = (fx <= 0)
            touches_r = (fx + fw >= rw)
            touches_t = (fy <= 0)
            touches_b = (fy + fh >= rh)
            touched_edges = int(touches_l) + int(touches_r) + int(touches_t) + int(touches_b)
            leaked_non_edge = (
                (rbox[0] > 0 and touches_l)
                or (rbox[2] < W and touches_r)
                or (rbox[1] > 0 and touches_t)
                or (rbox[3] < H and touches_b)
            )
            if leaked_non_edge or touched_edges > 1:
                leaked_in_box += int(np.count_nonzero(comp_u8[ly0:ly1, lx0:lx1]))
                if leaked_in_box >= int(box_pix_total * 0.85) and best is None:
                    return None
                continue
            if count > scaled_box_area * 2.2 or count > rw * rh * 0.85:
                leaked_in_box += int(np.count_nonzero(comp_u8[ly0:ly1, lx0:lx1]))
                if leaked_in_box >= int(box_pix_total * 0.85) and best is None:
                    return None
                continue

            # Operate strictly on the tight component bbox (+4px margin for perimeter ring check).
            cx0 = max(0, fx - 3)
            cy0 = max(0, fy - 3)
            cx1 = min(rw, fx + fw + 3)
            cy1 = min(rh, fy + fh + 3)
            sub_comp = comp_u8[cy0:cy1, cx0:cx1]
            contours, _ = cv2.findContours(sub_comp, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            if not contours:
                continue
            sub_filled = np.zeros_like(sub_comp)
            main_c = max(contours, key=cv2.contourArea)
            cv2.drawContours(sub_filled, [main_c], -1, 255, cv2.FILLED)
            if int(np.count_nonzero(sub_filled)) > scaled_box_area * 2.2:
                continue

            ox0 = max(lx0, cx0) - cx0
            oy0 = max(ly0, cy0) - cy0
            ox1 = min(lx1, cx1) - cx0
            oy1 = min(ly1, cy1) - cy0
            if ox1 <= ox0 or oy1 <= oy0:
                continue
            overlap_in_box = int(np.count_nonzero(sub_filled[oy0:oy1, ox0:ox1]))
            if overlap_in_box < max(20, int(scaled_box_area * 0.14)):
                continue

            # Verify genuine enclosing contrast on the outer perimeter ring (only touches ring pixels).
            ring = cv2.dilate(sub_filled, ring_k) & (~sub_filled)
            ring_pix = rgb_u8[cy0:cy1, cx0:cx1][ring > 0]
            if ring_pix.shape[0] == 0:
                continue
            if ring_pix.shape[0] > 512:
                ring_pix = ring_pix[::max(1, ring_pix.shape[0] // 512)]
            seed_rgb = rgb_u8[sy, sx].astype(np.int32)
            diff = ring_pix.astype(np.int32) - seed_rgb
            ring_dist_sq = diff[:, 0] * diff[:, 0] + diff[:, 1] * diff[:, 1] + diff[:, 2] * diff[:, 2]
            if float(np.median(ring_dist_sq)) < 24.0 * 24.0:
                continue

            sub_rbox = [
                rbox[0] + cx0 / sx_ratio,
                rbox[1] + cy0 / sy_ratio,
                rbox[0] + cx1 / sx_ratio,
                rbox[1] + cy1 / sy_ratio,
            ]
            # Fast exit when the primary center seed already found a clean bubble interior.
            if (sx, sy) == (lcx, lcy) and overlap_in_box >= scaled_box_area * 0.25 and min(fw, fh) >= 6:
                return _pack(sub_rbox, sub_filled, (sx_ratio, sy_ratio))
            dmap = cv2.distanceTransform(np.pad((sub_filled > 0).astype(np.uint8), 1), cv2.DIST_L2, 3)[1:-1, 1:-1]
            r_max = float(dmap.max()) / max(sx_ratio, sy_ratio)
            if r_max < 4.0:
                continue
            score = r_max * (0.65 + 0.35 * min(1.0, overlap_in_box / max(1.0, scaled_box_area)))
            if best is None or score > best[0]:
                best = (score, sub_rbox, sub_filled)
        if best is not None:
            return _pack(best[1], best[2], (sx_ratio, sy_ratio))
    return None


def compute_bubble_visual_center(clean_img, bubble, *, page_bubbles=(), interior_region=None,
                                 seg_mask=None, use_segmenter=True):
    """Compute the true visual center [cx, cy] of a speech bubble on a clean/inpainted image.

    Extracts the enclosed bubble interior mask strictly within a small ROI
    (supporting YOLO/segment masks and fast clean-image flood-fill), runs
    `cv2.distanceTransform` once on the tight mask, and computes the
    distance-weighted centroid of the core (`dist >= 0.75 * max_dist`).
    For floating/borderless text, safely falls back to the geometric center of `bubble.box`.
    """
    box = getattr(bubble, 'box', None) if not isinstance(bubble, dict) else (bubble.get('box') or bubble.get('bubble_box'))
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        return [0.0, 0.0]
    raw_vals = [float(v) for v in box]
    if not all(np.isfinite(raw_vals)):
        return [0.0, 0.0]
    bx0, bx1 = sorted((raw_vals[0], raw_vals[2]))
    by0, by1 = sorted((raw_vals[1], raw_vals[3]))
    bw, bh = bx1 - bx0, by1 - by0
    geo_cx, geo_cy = (bx0 + bx1) * 0.5, (by0 + by1) * 0.5
    fallback = [round(geo_cx, 2), round(geo_cy, 2)]
    if clean_img is None or bw <= 0 or bh <= 0:
        return fallback

    frame_type = (
        str(getattr(bubble, 'frame_type', '') or '')
        if not isinstance(bubble, dict)
        else str(bubble.get('frame_type', '') or '')
    ).strip().lower()
    frame_locked = (
        bool(getattr(bubble, 'frame_type_locked', False))
        if not isinstance(bubble, dict)
        else bool(bubble.get('frame_type_locked', False))
    )
    if frame_type in ('floating', 'sfx') and frame_locked:
        return fallback

    rbox = None
    mask = None
    sx_ratio = sy_ratio = 1.0
    used_verified_region = False
    if interior_region is not None:
        ir_box, ir_safe, ir_found = interior_region
        if ir_found and ir_safe is not None and np.count_nonzero(ir_safe) >= 64:
            m_u8 = (ir_safe > 0).astype(np.uint8) * 255
            rx, ry, rw_m, rh_m = cv2.boundingRect(m_u8)
            if rw_m > 0 and rh_m > 0:
                rbox = [int(ir_box[0]) + rx, int(ir_box[1]) + ry, int(ir_box[0]) + rx + rw_m, int(ir_box[1]) + ry + rh_m]
                mask = m_u8[ry:ry + rh_m, rx:rx + rw_m]
                used_verified_region = True

    if mask is None:
        extracted = _extract_clean_bubble_mask(
            clean_img, [bx0, by0, bx1, by1], seg_mask=seg_mask, use_segmenter=use_segmenter, work_max_side=220
        )
        if extracted is not None:
            rbox, mask, sc = extracted
            if isinstance(sc, tuple):
                sx_ratio, sy_ratio = float(sc[0]), float(sc[1])
            else:
                sx_ratio = sy_ratio = float(sc)

    if mask is None or rbox is None or not np.any(mask):
        return fallback

    if not used_verified_region:
        mask_area_img = float(np.count_nonzero(mask)) / max(1e-6, sx_ratio * sy_ratio)
        if mask_area_img > (bw * bh) * 2.2:
            return fallback

    binary = (mask > 0).astype(np.uint8)
    distance = cv2.distanceTransform(np.pad(binary, 1), cv2.DIST_L2, 5)[1:-1, 1:-1]

    anchor_local = (((bx0 + bx1) * 0.5 - rbox[0]) * sx_ratio, ((by0 + by1) * 0.5 - rbox[1]) * sy_ratio)
    ay_i, ax_i = int(round(anchor_local[1])), int(round(anchor_local[0]))
    if 0 <= ay_i < mask.shape[0] and 0 <= ax_i < mask.shape[1] and mask[ay_i, ax_i] > 0:
        lobe_mask = _anchor_lobe(mask, anchor_local, distance=distance)
        if lobe_mask is not mask:
            mask = lobe_mask
            distance = None

    if page_bubbles:
        cx_b, cy_b = (bx0 + bx1) * 0.5, (by0 + by1) * 0.5
        bid = getattr(bubble, 'id', None) if not isinstance(bubble, dict) else bubble.get('id')
        interior_ref = mask
        gx = gy = None
        mh, mw = mask.shape
        r0, r1 = float(rbox[0]), float(rbox[1])
        inv_sx, inv_sy = 1.0 / sx_ratio, 1.0 / sy_ratio
        for other in page_bubbles:
            oid = getattr(other, 'id', None) if not isinstance(other, dict) else other.get('id')
            if bid is not None and oid == bid:
                continue
            obox = getattr(other, 'box', None) if not isinstance(other, dict) else other.get('box')
            if not obox or len(obox) != 4:
                continue
            ox, oy = (float(obox[0]) + float(obox[2])) * 0.5, (float(obox[1]) + float(obox[3])) * 0.5
            ix, iy = int(round((ox - r0) * sx_ratio)), int(round((oy - r1) * sy_ratio))
            if not (0 <= iy < mh and 0 <= ix < mw and interior_ref[iy, ix]):
                continue
            dx, dy = ox - cx_b, oy - cy_b
            d_len = float(np.hypot(dx, dy))
            if d_len < 1.0:
                continue
            if mask is interior_ref:
                mask = interior_ref.copy()
                yy, xx = np.indices((mh, mw))
                gx = xx * inv_sx + r0
                gy = yy * inv_sy + r1
                distance = None
            gap = min(4.0, d_len * 0.06)
            mask[(gx - (cx_b + ox) * 0.5) * dx + (gy - (cy_b + oy) * 0.5) * dy >= -gap * d_len] = 0

    if not np.any(mask):
        return fallback

    cx_local, cy_local, r_max = _distance_core_centroid(mask, core_ratio=0.75, distance=distance)
    if r_max / max(sx_ratio, sy_ratio) <= 1.0:
        return fallback
    cx_abs = max(0.0, min(float(clean_img.width), rbox[0] + (cx_local + 0.5) / sx_ratio - 0.5))
    cy_abs = max(0.0, min(float(clean_img.height), rbox[1] + (cy_local + 0.5) / sy_ratio - 0.5))
    # Unbreakable containment & drift guard for flood-fill / unverified extraction:
    # never return a visual_center outside the bubble's own box or drifted > 35% of box size.
    if not used_verified_region:
        if not (bx0 <= cx_abs <= bx1 and by0 <= cy_abs <= by1):
            return fallback
        if abs(cx_abs - geo_cx) > bw * 0.35 or abs(cy_abs - geo_cy) > bh * 0.35:
            return fallback
    return [round(cx_abs, 2), round(cy_abs, 2)]


def centered_rectangle(mask,alternatives=False):
    binary=(mask>0).astype(np.uint8)
    cx,cy,r_max=pole_of_inaccessibility(binary)
    if r_max<=0.0 or not binary[cy,cx]:
        return [largest_rectangle(mask)] if alternatives else largest_rectangle(mask)
    halfwidth=min(cx,mask.shape[1]-cx-1);best=(0,[cx,cy,cx+1,cy+1]);candidates=[]
    for halfheight in range(min(cy,mask.shape[0]-cy-1)+1):
        for y in {cy-halfheight,cy+halfheight}:
            if halfwidth<0:break
            row=binary[y]
            missing=np.flatnonzero(row[cx-halfwidth:cx+halfwidth+1]==0)
            if len(missing):halfwidth=min(halfwidth,int(np.abs(missing-halfwidth).min())-1)
        if halfwidth<0:break
        area=(2*halfwidth+1)*(2*halfheight+1)
        candidates.append((area,[cx-halfwidth,cy-halfheight,cx+halfwidth+1,cy+halfheight+1]))
        if area>best[0]:best=(area,[cx-halfwidth,cy-halfheight,cx+halfwidth+1,cy+halfheight+1])
    if alternatives:
        usable=[box for area,box in candidates if area>=best[0]*.68 and box[3]-box[1]>=18]
        if not usable:return [best[1]]
        return [usable[i] for i in np.unique(np.linspace(0,len(usable)-1,min(15,len(usable)),dtype=int))]
    return best[1]


def _symmetric_row_halfwidths(safe_mask,cx):
    h,w=safe_mask.shape
    max_hw=min(cx,w-1-cx)
    if max_hw<=2:return np.zeros(h,dtype=int)
    binary=(safe_mask>0)
    out=np.zeros(h,dtype=int)
    for y in range(h):
        if not binary[y,cx]:continue
        row=binary[y,cx-max_hw:cx+max_hw+1]
        zeros=np.flatnonzero(~row)
        if not len(zeros):out[y]=max_hw
        else:out[y]=max(0,int(np.abs(zeros-max_hw).min())-1)
    return out


def _anchor_lobe(mask, anchor, distance=None):
    """Keep the chamber nearest this OCR anchor when a narrow neck joins balloons."""
    if distance is None:
        distance=cv2.distanceTransform(mask,cv2.DIST_L2,5)
    dmax=float(distance.max())
    if dmax<=1.0:
        return mask
    h,w=distance.shape
    # Fast coarse check on 2x subsampled distance map: >98% of single bubbles have 1 lobe.
    if h>=48 and w>=48:
        d_small=distance[::2,::2]
        multi_lobe=False
        for fraction in (.32,.45,.58,.68):
            seeds_s=(d_small>dmax*fraction).astype(np.uint8)
            cnt_s,_=cv2.connectedComponents(seeds_s)
            if cnt_s<3:continue
            cnt_s,_,stats_s,_=cv2.connectedComponentsWithStats(seeds_s)
            sizes_s=stats_s[1:,cv2.CC_STAT_AREA]
            if int(np.count_nonzero(sizes_s>=max(25,sizes_s.max()*.14)))>=2:
                multi_lobe=True
                break
        if not multi_lobe:
            return mask
    x=max(0,min(w-1,int(round(anchor[0]))))
    y=max(0,min(h-1,int(round(anchor[1]))))
    for fraction in (.32,.45,.58,.68):
        seeds=(distance>dmax*fraction).astype(np.uint8)
        count,_=cv2.connectedComponents(seeds)
        if count<3:continue
        count,labels,stats,_=cv2.connectedComponentsWithStats(seeds)
        sizes=stats[1:,cv2.CC_STAT_AREA]
        kept=np.flatnonzero(sizes>=max(100,sizes.max()*.14))+1
        if len(kept)<2:continue
        _,nearest=cv2.distanceTransformWithLabels((~np.isin(labels,kept)).astype(np.uint8),
                                                 cv2.DIST_L2,5,labelType=cv2.DIST_LABEL_CCOMP)
        return np.where(nearest==nearest[y,x],mask,0).astype(np.uint8)
    return mask


def _mtp_enclosed_body(image,box):
    """Recover a closed balloon surrounding a small imported text anchor."""
    roi=bounded_box(box,image.size,max(640,min(900,3*int(max(box[2]-box[0],box[3]-box[1])))))
    if roi[2]-roi[0]<8 or roi[3]-roi[1]<8:
        return None
    gray=np.asarray(image.crop(roi).convert('L'))
    edges=cv2.morphologyEx(cv2.Canny(gray,30,100),cv2.MORPH_CLOSE,np.ones((3,3),np.uint8))
    contours,_=cv2.findContours(edges,cv2.RETR_LIST,cv2.CHAIN_APPROX_SIMPLE)
    center=((box[0]+box[2])/2-roi[0],(box[1]+box[3])/2-roi[1])
    anchor_area=(box[2]-box[0])*(box[3]-box[1])
    for contour in sorted(contours,key=cv2.contourArea):
        x,y,w,h=cv2.boundingRect(contour)
        if x<=1 or y<=1 or x+w>=gray.shape[1]-1 or y+h>=gray.shape[0]-1:continue
        area=cv2.contourArea(contour)
        if area<max(400,anchor_area*.85) or area/(w*h)<.55:continue
        if cv2.pointPolygonTest(contour,center,True)<min(w,h)*.12:continue
        safe=np.zeros_like(gray)
        cv2.drawContours(safe,[contour],-1,255,-1)
        if np.percentile(gray[safe>0],80)-np.percentile(gray[safe>0],20)>45:continue
        return roi,cv2.erode(safe,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(13,13)))
    # Joined white balloons can have a low fill ratio across their common box.
    # Reject open regions and page margins before separating the chambers.
    light=(gray>=225).astype(np.uint8)
    shapes,_=cv2.findContours(light,cv2.RETR_LIST,cv2.CHAIN_APPROX_SIMPLE)
    for contour in sorted(shapes,key=cv2.contourArea):
        x,y,w,h=cv2.boundingRect(contour)
        if x<=1 or y<=1 or x+w>=gray.shape[1]-1 or y+h>=gray.shape[0]-1:continue
        if cv2.contourArea(contour)<anchor_area or cv2.pointPolygonTest(contour,center,True)<4:continue
        body=np.zeros_like(gray)
        cv2.drawContours(body,[contour],-1,255,-1)
        if np.mean(light[body>0])<.72:continue
        return roi,cv2.erode(body,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(13,13)))
    for diameter in (15,31):
        barrier=cv2.morphologyEx((gray<175).astype(np.uint8),cv2.MORPH_CLOSE,
                                  cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(diameter,diameter)))
        free=(barrier==0).astype(np.uint8)
        seed=tuple(int(round(v)) for v in center)
        if not (0<=seed[0]<gray.shape[1] and 0<=seed[1]<gray.shape[0]):continue
        if not free[seed[1],seed[0]]:continue
        count,_,_,(x,y,w,h)=cv2.floodFill(free,None,seed,2)
        if x<=0 or y<=0 or x+w>=gray.shape[1] or y+h>=gray.shape[0]:continue
        if count<max(400,anchor_area) or count<.48*w*h:continue
        body=(free==2).astype(np.uint8)*255
        outline,_=cv2.findContours(body,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(body,outline,-1,255,cv2.FILLED)
        return roi,cv2.erode(body,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(13,13)))
    return None


def _bubble_interior_region(image,bubble,page_bubbles=()):
    bx0,by0,bx1,by1=[int(round(v)) for v in bubble.box]
    bw=max(1,bx1-bx0);bh=max(1,by1-by0)
    if bw<=16 and bh<=16 and getattr(bubble,'engine','')!='MTP':
        raise ValueError('พื้นที่บับเบิ้ลเล็กเกินไปสำหรับข้อความ')
    if bw*bh>3_500_000:
        pad=12
        rbox=bounded_box(bubble.box,image.size,pad)
        rw,rh=rbox[2]-rbox[0],rbox[3]-rbox[1]
        if rw<=0 or rh<=0:
            rbox=_clamp_box_in_page(bubble.box,image.size)
            rw,rh=max(1,rbox[2]-rbox[0]),max(1,rbox[3]-rbox[1])
        safe=np.zeros((rh,rw),np.uint8)
        lx0=max(0,bx0-rbox[0]+8);ly0=max(0,by0-rbox[1]+8)
        lx1=min(rw,bx1-rbox[0]-8);ly1=min(rh,by1-rbox[1]-8)
        if lx1>lx0 and ly1>ly0:safe[ly0:ly1,lx0:lx1]=255
        else:safe[:,:]=255
        return rbox,safe,False
    seg_out=BUBBLE_SEGMENTER.segment_bubble(image,bubble.box,margin=6)
    engine_name=getattr(bubble,'engine','')
    if seg_out is None and engine_name in ('MTP','PSD'):
        seg_out=_mtp_enclosed_body(image,bubble.box)
    if seg_out is not None:
        rbox,safe=seg_out
        safe=_anchor_lobe(safe,((bx0+bx1)/2-rbox[0],(by0+by1)/2-rbox[1]))
        found=True
    else:
        region=prepare_region(image,bubble,margin=6)
        rbox=region.box;safe=region.safe.copy();found=bool(region.boundary_found)
        if not found and bw<image.width*0.50 and bh<image.height*0.50:
            recovered=_mtp_enclosed_body(image,bubble.box)
            if recovered is not None:
                rbox,safe=recovered
                safe=_anchor_lobe(safe,((bx0+bx1)/2-rbox[0],(by0+by1)/2-rbox[1]))
                seg_out=recovered
                found=True

    yy,xx=np.indices(safe.shape)
    gx=xx+rbox[0];gy=yy+rbox[1]
    contours,_=cv2.findContours(safe,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    expand=False
    if found and contours:
        contour=max(contours,key=cv2.contourArea);c_area=float(cv2.contourArea(contour))
        x,y,cw,ch=cv2.boundingRect(contour)
        hull_a=max(1.0,float(cv2.contourArea(cv2.convexHull(contour))))
        solidity=c_area/hull_a
        not_touching=(x>0 and y>0 and x+cw<safe.shape[1] and y+ch<safe.shape[0])
        max_cw=min(image.width*0.85,max(bw*3.5,420.0))
        max_ch=min(image.height*0.85,max(bh*4.5,480.0))
        expand=bool(not_touching and solidity>=0.72 and
                    bw*bh*0.55<=c_area<=bw*bh*12.0 and cw<=max_cw and ch<=max_ch)
    if not expand and seg_out is None:
        safe[(gx<bx0)|(gx>=bx1)|(gy<by0)|(gy>=by1)]=0
    if found and np.count_nonzero(safe)<bw*bh*.20:
        found=False
        safe[:]=0
        fb_pad=min(8,max(2,int(min(bw,bh)*0.08)))
        safe[(gx>=bx0+fb_pad)&(gx<bx1-fb_pad)&(gy>=by0+fb_pad)&(gy<by1-fb_pad)]=255
    narration=not found and bw/max(1,bh)>2.8
    if not found and not narration:
        rx=max(1.0,bw/2.0);ry=max(1.0,bh/2.0)
        safe[((gx-(bx0+bx1)/2.0)/rx)**2+((gy-(by0+by1)/2.0)/ry)**2>1.0]=0
    # Multiple dialogue anchors can share one connected interior. Partition it in
    # page coordinates before choosing the text centre and fitting the curved rows.
    cx,cy=(bx0+bx1)/2,(by0+by1)/2
    interior=safe
    coincident=[]
    for other in page_bubbles:
        x0,y0,x1,y1=other.box
        ox,oy=(x0+x1)/2,(y0+y1)/2
        if (ox,oy)==(cx,cy):
            coincident.append(other.id)
            continue
        ix,iy=round(ox-rbox[0]),round(oy-rbox[1])
        if not (0<=iy<safe.shape[0] and 0<=ix<safe.shape[1] and interior[iy,ix]):continue
        dx,dy=ox-cx,oy-cy
        distance=np.hypot(dx,dy)
        if distance<1:continue
        if safe is interior:safe=interior.copy()
        gap=min(4.0,distance*.06)
        safe[(gx-(cx+ox)/2)*dx+(gy-(cy+oy)/2)*dy >= -gap*distance]=0
    if len(coincident)>1 and bubble.id in coincident and np.any(safe):
        rows=np.flatnonzero(safe.any(axis=1))
        cuts=np.linspace(rows[0],rows[-1]+1,len(coincident)+1).round().astype(int)
        rank=coincident.index(bubble.id)
        safe=safe.copy()
        safe[:cuts[rank]+2]=0
        safe[max(0,cuts[rank+1]-2):]=0
    return rbox,safe,found


def text_box(image,bubble,alternatives=False):
    bx0,by0,bx1,by1=[int(round(v)) for v in bubble.box]
    rbox,safe,found=_bubble_interior_region(image,bubble)
    boxes=[]
    for x0,y0,x1,y1 in centered_rectangle(safe,alternatives=True):
        padx=max(2,round((x1-x0)*.04));pady=max(2,round((y1-y0)*.04))
        box=[x0+rbox[0]+padx,y0+rbox[1]+pady,x1+rbox[0]-padx,y1+rbox[1]-pady]
        if box[2]-box[0]>=12 and box[3]-box[1]>=12:boxes.append(box)
    if not boxes:
        fallback=_clamp_box_in_page([bx0+2,by0+2,max(bx0+16,bx1-2),max(by0+16,by1-2)],image.size)
        if fallback[2]-fallback[0]<12 or fallback[3]-fallback[1]<12:
            raise ValueError('พื้นที่บับเบิ้ลเล็กเกินไปสำหรับข้อความ')
        boxes=[fallback];found=False
    return (boxes if alternatives else max(boxes,key=lambda b:(b[2]-b[0])*(b[3]-b[1]))),found


def _base_char_count(text):
    import unicodedata
    return sum(
        1 for ch in (text or '')
        if not ch.isspace()
        and not unicodedata.combining(ch)
        and unicodedata.category(ch) not in ('Mn','Mc')
    )


def _merge_sticky_tokens(raw_tokens):
    """Merge Thai trailing punctuation, dependent vowels, and opening brackets/quotes
    so punctuation is never orphaned at the start or end of a wrapped line."""
    tokens=[t for t in raw_tokens if t]
    merged=[]
    pending_open=''
    n=len(tokens)
    for idx,tok in enumerate(tokens):
        if tok.isspace():
            if pending_open:
                pending_open+=tok
            else:
                merged.append(tok)
            continue

        has_next_word=any(not t.isspace() for t in tokens[idx+1:])

        # Strict opening brackets/quotes always glue to the following token.
        if all(ch in _STICKY_OPENING_CHARS for ch in tok):
            if has_next_word:
                pending_open+=tok
                continue
            if merged:
                merged[-1]+=tok
            else:
                merged.append(tok)
            continue

        # Ambiguous straight quotes (' or "): opening at start/after space/after open bracket,
        # otherwise closing (sticky trailing).
        if all(ch in _AMBIGUOUS_QUOTE_CHARS for ch in tok):
            prev_is_boundary=(
                not merged
                or merged[-1].isspace()
                or merged[-1][-1] in _STICKY_OPENING_CHARS
            )
            if prev_is_boundary and has_next_word:
                pending_open+=tok
                continue

        is_all_trailing=all(ch in _STICKY_TRAILING_CHARS or ch in _AMBIGUOUS_QUOTE_CHARS for ch in tok)
        is_trailing=(
            is_all_trailing
            or tok[0] in _THAI_DEPENDENT_START
            or tok[0] in _STICKY_TRAILING_CHARS
        )

        # Leading punctuation at the very start of a paragraph (e.g. '...ไม่จริงน่า', '- ข้อหนึ่ง')
        # glues forward so it never strands alone on line 1.
        if is_all_trailing and not merged and not pending_open and has_next_word:
            pending_open+=tok
            continue

        if is_trailing and not pending_open and merged:
            if merged[-1].isspace():
                if len(merged)>=2:
                    ws=merged.pop()
                    merged[-1]+=ws+tok
                else:
                    merged[-1]+=tok
            else:
                merged[-1]+=tok
            continue

        if pending_open:
            merged.append(pending_open+tok)
            pending_open=''
        else:
            merged.append(tok)

    if pending_open:
        if merged:
            merged[-1]+=pending_open
        else:
            merged.append(pending_open)
    return merged


def _merge_semantic_glue_tokens(tokens):
    """Glue Thai semantic units that must never split across lines:
    numbers + units/time/classifiers (e.g. '5 โมงเย็น', '5 ทุ่มน่ะ', '2 ตัว', '100 บาท'),
    and rank/level prefixes + grade/number (e.g. 'ระดับ B', 'คลาส S', 'เลเวล 99')."""
    out=[]
    i=0
    n=len(tokens)
    while i<n:
        tok=tokens[i]
        if tok.isspace():
            out.append(tok)
            i+=1
            continue
        stripped=tok.strip()
        # 1) Number + [optional space] + unit/time/classifier (+ time mod + short trailing particle)
        if _NUM_TOKEN_RE.match(stripped):
            j=i+1
            ws=''
            if j<n and tokens[j].isspace():
                ws=tokens[j]
                j+=1
            if j<n and not tokens[j].isspace():
                unit_raw=tokens[j]
                unit_core=_strip_edge_punct(unit_raw).lower()
                if unit_core in _THAI_NUM_UNITS:
                    glued=tok+ws+unit_raw
                    k=j+1
                    # Glue compound time modifiers e.g. '5 โมง' + 'เย็น' / 'เช้า' / 'ครึ่ง' / 'ตรง'
                    if unit_core=='โมง' and k<n and not tokens[k].isspace() and _strip_edge_punct(tokens[k]) in _THAI_TIME_MODS:
                        glued+=tokens[k]
                        k+=1
                    # Glue short attached final particle right after time/unit e.g. '5 ทุ่ม' + 'น่ะ'
                    if k<n and not tokens[k].isspace() and _strip_edge_punct(tokens[k]) in _THAI_UNIT_TAIL_PARTICLES:
                        glued+=tokens[k]
                        k+=1
                    out.append(glued)
                    i=k
                    continue
        # 2) Rank/Level/Prefix + [optional space] + short rank/grade/number (e.g. 'ระดับ B', 'Lv. 10')
        if _strip_edge_punct(stripped).lower() in _THAI_RANK_PREFIXES:
            j=i+1
            ws=''
            if j<n and tokens[j].isspace():
                ws=tokens[j]
                j+=1
            if j<n and not tokens[j].isspace() and _RANK_CODE_RE.match(tokens[j].strip()):
                out.append(tok+ws+tokens[j])
                i=j+1
                continue
        # 3) Glue tight Thai compound pairs without intervening space (e.g. 'พี่'+'เขา' -> 'พี่เขา', 'ได้'+'ไหม?' -> 'ได้ไหม?')
        if i+1<n and not tokens[i+1].isspace():
            pair_key=(_strip_edge_punct(stripped),_strip_edge_punct(tokens[i+1].strip()))
            if pair_key in _THAI_COMPOUND_PAIRS:
                glued=tok+tokens[i+1]
                k=i+2
                if k<n and not tokens[k].isspace() and _strip_edge_punct(tokens[k]) in _THAI_STICKY_PARTICLES:
                    glued+=tokens[k]
                    k+=1
                out.append(glued)
                i=k
                continue
        # 4) Glue trailing Thai final particles directly attached (no space) to preceding word (e.g. 'ดึก'+'นะ' -> 'ดึกนะ', 'จริง'+'เหรอ?' -> 'จริงเหรอ?')
        if out and not out[-1].isspace() and _strip_edge_punct(stripped) in _THAI_STICKY_PARTICLES:
            out[-1]=out[-1]+tok
            i+=1
            continue
        out.append(tok)
        i+=1
    return out


@lru_cache(maxsize=2048)
def _cached_merged_tokens(paragraph):
    try:from pythainlp.tokenize import word_tokenize
    except ImportError as exc:raise RuntimeError('รัน install_text_psd_windows.bat ก่อนใช้ Text') from exc
    raw=word_tokenize(paragraph,engine='newmm',keep_whitespace=True)
    return tuple(_merge_semantic_glue_tokens(_merge_sticky_tokens(raw)))


@lru_cache(maxsize=1024)
def _cached_subword_tokens(token):
    try:from pythainlp.tokenize import subword_tokenize
    except ImportError as exc:raise RuntimeError('รัน install_text_psd_windows.bat ก่อนใช้ Text') from exc
    return tuple(_merge_sticky_tokens(subword_tokenize(token,engine='tcc')))


def warmup_thai_tokenizer():
    """Pre-import pythainlp newmm trie and symbol fallback fonts in background so first Thai edit never blocks."""
    try:
        _cached_merged_tokens('ทดสอบ')
    except Exception:
        pass
    try:
        from windows_text import discover_symbol_fallback_fonts
        discover_symbol_fallback_fonts()
    except Exception:
        pass


def _tokenize_for_wrap(paragraph,width=None,renderer=None,*,force=False):
    merged=_cached_merged_tokens(paragraph)
    if width is None or renderer is None:
        return list(merged)
    out=[]
    for token in merged:
        if token.isspace() or renderer.measure(token)[0]<=width:
            out.append(token)
            continue
        # Never tear short words/exclamations (e.g. 'หาาา~?') into subwords during auto-fit;
        # returning None lets the layout solver pick an appropriate font size instead.
        if not force and _base_char_count(token)<=10:
            return None
        sub=_cached_subword_tokens(token)
        if not force and any(s.strip() and renderer.measure(s.strip())[0]>width for s in sub):
            return None
        out.extend(sub)
    return out


def _orphan_line_penalty(line,is_last=False):
    n=_base_char_count(line)
    if n<=1:
        return 4.0 if is_last else 2.5
    if n==2:
        return 2.0 if is_last else 1.0
    return 0.0


def wrap_text(text,width,renderer,*,preserve_newlines=False):
    if preserve_newlines and '\n' in text:
        user_lines=[ln.strip() for ln in text.split('\n')]
        for ln in user_lines:
            if ln and renderer.measure(ln)[0]>width:
                return None
        return user_lines
    lines=[]
    for paragraph in text.split('\n'):
        stripped_p=paragraph.strip()
        if not stripped_p:
            lines.append('')
            continue
        if renderer.measure(stripped_p)[0]<=width:
            lines.append(stripped_p)
            continue
        parts=_tokenize_for_wrap(paragraph,width,renderer,force=False)
        if parts is None:
            return None
        current=''
        for part in parts:
            if not current:
                cand=part.lstrip()
                if not cand:continue
                if renderer.measure(cand)[0]>width:return None
                current=cand
            elif renderer.measure(current+part)[0]<=width:
                current+=part
            else:
                if current.strip():lines.append(current.rstrip())
                current=part.lstrip()
                if current and renderer.measure(current)[0]>width:return None
        lines.append(current.rstrip())
    return lines


def _force_wrap_text(text,width,renderer):
    width=max(24,int(width))
    lines=[]
    for paragraph in text.split('\n'):
        if not paragraph.strip():continue
        parts=_tokenize_for_wrap(paragraph,width,renderer,force=True)
        current=''
        for part in parts:
            if not current:
                current=part.lstrip()
            elif renderer.measure(current+part)[0]<=width:
                current+=part
            else:
                if current.strip():lines.append(current.rstrip())
                current=part.lstrip()
        if current.strip():lines.append(current.rstrip())
    return lines or [text.strip()]


@lru_cache(maxsize=32)
def _shape_target_profile_tuple(count,shape='oval'):
    if count<=1:
        return (1.0,)
    if shape=='box':
        return (1.0,)*count
    if count==2:
        raw=(0.96,1.04)
    elif count==3:
        raw=(0.68,1.00,0.65)
    else:
        step=1.52/max(1,count-1)
        raw=tuple(float(max(0.28,1.0-(-0.76+i*step)**2)**0.5) for i in range(count))
    avg=sum(raw)/float(count)
    return tuple(v/avg for v in raw)


def _shape_target_profile(count,shape='oval'):
    return np.asarray(_shape_target_profile_tuple(count,shape),dtype=float)


def _thai_break_cost(tokens,end_idx,is_last=False):
    """Return semantic cost for ending a line at tokens[:end_idx].
    Negative = bonus (natural pause/punctuation/space/final particle);
    large positive = heavy penalty (dangling connector/auxiliary)."""
    if is_last or end_idx<=0 or end_idx>=len(tokens):
        return 0.0
    # Identify last non-space token on this line and first non-space token on next line
    li=end_idx-1
    has_space_sep=False
    while li>=0 and tokens[li].isspace():
        has_space_sep=True
        li-=1
    ri=end_idx
    while ri<len(tokens) and tokens[ri].isspace():
        has_space_sep=True
        ri+=1
    if li<0 or ri>=len(tokens):
        return 0.0
    last_tok=tokens[li].strip()
    next_tok=tokens[ri].strip()
    if not last_tok:
        return 0.0
    cost=0.0
    ends_punct=bool(_SENTENCE_END_PUNCT_RE.search(last_tok))
    last_word=_strip_edge_punct(last_tok)
    next_word=_strip_edge_punct(next_tok)
    # Detect whether the glued last token ends with a final particle (e.g. 'ดึกนะ', 'จริงเหรอ?', 'เลยค่ะ!')
    ends_final_particle=(
        last_word in _THAI_FINAL_PARTICLES
        or any(last_word.endswith(p) and len(last_word)>len(p) for p in ('นะ','น่ะ','เหรอ','ไหม','หรือเปล่า','ค่ะ','ครับ','ล่ะ','สิ','นะคะ','นะครับ'))
    )
    if not ends_punct:
        if last_word in _THAI_STRONG_CLITICS:
            cost+=4.5
        elif last_word in _THAI_DANGLING_END_WORDS:
            cost+=2.6
    # Never start a new line with an orphaned Thai final particle!
    if next_word in _THAI_STICKY_PARTICLES:
        cost+=5.5
    if ends_punct:
        cost-=0.75
    if has_space_sep:
        cost-=0.50
    if ends_final_particle:
        cost-=0.45
    if (has_space_sep or ends_punct or ends_final_particle) and next_word in _THAI_CLAUSE_OPENERS:
        cost-=0.30
    return cost


def manga_line_score(widths,shape='oval'):
    n=len(widths)
    if n<2:return 0.0
    mean=sum(widths)/float(n)
    if mean<1.0:mean=1.0
    inv_m=1.0/mean
    target=_shape_target_profile_tuple(n,shape)
    sq=0.0
    w_min=widths[0];w_max=widths[0]
    for i in range(n):
        w=widths[i]
        if w<w_min:w_min=w
        if w>w_max:w_max=w
        d=w*inv_m-target[i]
        sq+=d*d
    score=sq/float(n)
    if shape=='oval':
        if n==2:
            t=min(.15,max(0.0,(widths[0]-widths[1]+mean*.02)*inv_m))
            score+=2.5*t*t
        elif n==3:
            t=max(0.0,(max(widths[0],widths[2])-widths[1]+mean*.06)*inv_m)
            score+=14.0*t*t
        else:
            mid_max=max(widths[1:-1])
            cap_max=max(widths[0],widths[-1])
            t=max(0.0,(cap_max-mid_max+mean*.04)*inv_m)
            score+=8.0*t*t
    r=max(0.0,.32-float(w_min)/max(1.0,float(w_max)))
    score+=r*r*4.5
    return score


def _prepare_dp_segments(tokens,width,renderer):
    n_tok=len(tokens)
    bucket=_get_font_metrics_bucket(renderer)
    sp_w=max(2,_measure_width_cached(renderer,' ',bucket))
    pref=[0]*(n_tok+1)
    pref_bc=[0]*(n_tok+1)
    for i,t in enumerate(tokens):
        if t.isspace():
            pref[i+1]=pref[i]+sp_w
            pref_bc[i+1]=pref_bc[i]
        else:
            pref[i+1]=pref[i]+_measure_width_cached(renderer,t,bucket)
            pref_bc[i+1]=pref_bc[i]+_base_char_count(t)
    total_line_text=''.join(tokens).strip()
    total=max(1,_measure_width_cached(renderer,total_line_text,bucket))
    width_prune=int(width*1.35)+24

    next_non_ws=[n_tok]*(n_tok+1)
    cur_nw=n_tok
    for idx in range(n_tok-1,-1,-1):
        if not tokens[idx].isspace():
            cur_nw=idx
        next_non_ws[idx]=cur_nw

    rem_words=[0]*(n_tok+1)
    for idx in range(n_tok-1,-1,-1):
        rem_words[idx]=rem_words[idx+1]+(0 if tokens[idx].isspace() else 1)

    brk_costs=[_thai_break_cost(tokens,e,is_last=False) for e in range(n_tok+1)]

    seg_by_start={}
    for start in range(n_tok):
        if tokens[start].isspace():
            continue
        acc=''
        row_segs=[]
        p_s=pref[start]
        bc_s=pref_bc[start]
        for end in range(start+1,n_tok+1):
            acc+=tokens[end-1]
            if tokens[end-1].isspace() and end<n_tok:
                continue
            if pref[end]-p_s>width_prune:
                break
            trimmed=acc.strip()
            if not trimmed:
                continue
            sz=_measure_width_cached(renderer,trimmed,bucket)
            if sz>width:
                break
            bc=pref_bc[end]-bc_s
            orp_mid=2.5 if bc<=1 else (1.0 if bc==2 else 0.0)
            orp_last=4.0 if bc<=1 else (2.0 if bc==2 else 0.0)
            row_segs.append((end,trimmed,sz,orp_mid,orp_last,next_non_ws[end],brk_costs[end]))
        if row_segs:
            seg_by_start[start]=row_segs
    return total,next_non_ws[0],rem_words,seg_by_start


def _dp_wrap_exact_lines(tokens,width,renderer,count,*,shape='oval',precomputed=None):
    """Optimal O(K * T^2) DP line-breaker with real pixel width cache, shape profile, and Thai break costs."""
    n_tok=len(tokens)
    if n_tok<count or count<2:
        return None
    total,start0,rem_words,seg_by_start=precomputed if precomputed is not None else _prepare_dp_segments(tokens,width,renderer)
    if start0>=n_tok:
        return None
    mean=total/float(count)
    profile=_shape_target_profile(count,shape=shape)
    states={start0:[(0.0,[],[],0.0)]}
    for row in range(count):
        following={}
        is_last=(row==count-1)
        need_after=count-row-1
        prof_r=float(profile[row])
        for s_idx,options in states.items():
            row_segs=seg_by_start.get(s_idx)
            if not row_segs:
                continue
            for end,line,sz,orp_mid,orp_last,nxt,brk_raw in row_segs:
                if is_last:
                    if nxt<n_tok:
                        continue
                    brk_cost=0.0
                    orp_pen=orp_last
                    dest_key=n_tok
                else:
                    if rem_words[nxt]<need_after:
                        break
                    brk_cost=brk_raw
                    orp_pen=orp_mid
                    dest_key=nxt
                shape_err=(sz/mean-prof_r)**2
                sem_delta=brk_cost+orp_pen*0.85
                step_cost=shape_err*1.85+sem_delta
                bucket=following.setdefault(dest_key,[])
                if shape=='oval' and count==3 and (row==1 or row==2):
                    for cost,lines,widths,sem_sum in options:
                        conv_pen=0.0
                        if row==1 and widths and sz<=widths[0]:
                            conv_pen=10.0*((widths[0]-sz+mean*0.05)/mean)**2
                        elif row==2 and len(widths)>=2 and sz>=widths[1]:
                            conv_pen=10.0*((sz-widths[1]+mean*0.05)/mean)**2
                        bucket.append((cost+step_cost+conv_pen,lines+[line],widths+[sz],sem_sum+sem_delta))
                else:
                    for cost,lines,widths,sem_sum in options:
                        bucket.append((cost+step_cost,lines+[line],widths+[sz],sem_sum+sem_delta))
        if not following:
            return None
        states={k:sorted(opts,key=lambda x:x[0])[:16] for k,opts in following.items()}

    choices=states.get(n_tok,[])
    if not choices:
        return None
    best=min(
        choices,
        key=lambda x:manga_line_score(x[2],shape=shape)*2.2+x[3],
    )
    return best[1],best[2],manga_line_score(best[2],shape=shape)*2.2+best[3]


def manga_wrap(text,width,renderer,count,*,shape='oval'):
    if '\n' in text or count<2:return wrap_text(text,width,renderer)
    tokens=_tokenize_for_wrap(text,width,renderer,force=False)
    if tokens is None:return None
    if len(tokens)>120 or count>12:return wrap_text(text,width,renderer)
    if len(tokens)<count:return None
    res=_dp_wrap_exact_lines(tokens,width,renderer,count,shape=shape)
    if res is None:
        return None
    return res[0]


def smart_thai_wrap(text,width,renderer,*,shape='oval',max_lines=10,prefer_two_over_three=True,preserve_newlines=False):
    """DP Optimal Thai Diamond/Oval (or Box) Line-Breaker choosing both optimal line count and breaks."""
    clean_text=str(text or '').strip().replace('\r\n','\n').replace('\r','\n')
    if not clean_text:
        return ['']
    if preserve_newlines and '\n' in clean_text:
        return [ln.strip() for ln in clean_text.split('\n')]
    if '\n' in clean_text:
        out=[]
        for para in clean_text.split('\n'):
            sp=para.strip()
            if not sp:
                out.append('')
            else:
                out.extend(smart_thai_wrap(sp,width,renderer,shape=shape,max_lines=max_lines,prefer_two_over_three=prefer_two_over_three,preserve_newlines=False))
        return out
    width=max(24,int(round(width)))
    total_w=_measure_width_cached(renderer,clean_text)
    if total_w<=width:
        return [clean_text]
    tokens=_tokenize_for_wrap(clean_text,width,renderer,force=False)
    if tokens is None:
        tokens=_tokenize_for_wrap(clean_text,width,renderer,force=True)
    if not tokens:
        return [clean_text]
    non_ws_count=sum(1 for t in tokens if not t.isspace())
    if non_ws_count<=1 or len(tokens)>120:
        return _force_wrap_text(clean_text,width,renderer)
    min_k=max(2,int(np.ceil(total_w/max(1.0,float(width)))))
    hi_k=min(max_lines,non_ws_count,max(min_k+1,3 if shape=='oval' else min_k+1))
    precomp=_prepare_dp_segments(tokens,width,renderer)
    candidates=[]
    for k in range(min_k,hi_k+1):
        res=_dp_wrap_exact_lines(tokens,width,renderer,k,shape=shape,precomputed=precomp)
        if res is None:
            continue
        lines,widths,score=res
        # Line-count parsimony: strongly prefer 2 balanced lines over squeezing into 3 narrow lines when width allows!
        count_bias=0.0
        if prefer_two_over_three and k==2:
            ratio=min(widths)/max(1.0,float(max(widths)))
            if ratio>=0.52:
                count_bias=-0.65
        elif k>min_k:
            count_bias=0.35*(k-min_k)
        candidates.append((score+count_bias,k,lines))
    if candidates:
        return min(candidates,key=lambda item:item[0])[2]
    return _force_wrap_text(clean_text,width,renderer)


def needs_thai_rewrap(text,*,frame_type='normal'):
    """Return True when existing multi-line Thai breaks have obvious wrapping defects
    (dangling connectors, split number+unit/rank glue, orphan 1-2 char lines, or inverted diamond)."""
    raw=str(text or '').strip().replace('\r\n','\n').replace('\r','\n')
    if '\n' not in raw:
        return False
    lines=[ln.strip() for ln in raw.split('\n') if ln.strip()]
    if len(lines)<2:
        return False
    # Check Thai content presence
    if not any('\u0e00'<=ch<='\u0e7f' for ch in raw):
        return False
    for idx in range(len(lines)-1):
        cur_ln=lines[idx]
        nxt_ln=lines[idx+1]
        if nxt_ln and nxt_ln[0] in _STICKY_TRAILING_CHARS:
            return True
        cur_toks=[t for t in _cached_merged_tokens(cur_ln) if not t.isspace()]
        nxt_toks=[t for t in _cached_merged_tokens(nxt_ln) if not t.isspace()]
        if not cur_toks or not nxt_toks:
            continue
        last_tok=cur_toks[-1].strip()
        first_nxt=nxt_toks[0].strip()
        last_word=_strip_edge_punct(last_tok)
        nxt_word=_strip_edge_punct(first_nxt)
        # 1) Dangling connector at end of a non-last line (without sentence-ending punctuation)
        if not _SENTENCE_END_PUNCT_RE.search(last_tok) and last_word in _THAI_DANGLING_END_WORDS:
            return True
        # 2) Torn number+unit or rank+grade across newline!
        if _NUM_TOKEN_RE.match(last_tok) and nxt_word.lower() in _THAI_NUM_UNITS:
            return True
        if last_word.lower() in _THAI_RANK_PREFIXES and _RANK_CODE_RE.match(first_nxt):
            return True
    # 3) Tiny orphan line (1-2 base chars) on a multi-line sentence
    if any(_base_char_count(ln)<=2 for ln in lines) and _base_char_count(raw)>=10:
        return True
    # 4) Non-diamond 3+ line shape on oval frames (middle line noticeably narrower than outer lines)
    if bubble_shape_for_frame(frame_type)=='oval' and len(lines)>=3:
        counts=[_base_char_count(ln) for ln in lines]
        mid_max=max(counts[1:-1])
        cap_max=max(counts[0],counts[-1])
        if mid_max<cap_max*0.85:
            return True
    return False


def _lines_fit_contour_chords(lines,tile,renderer,row_hw,cy,pad_ratio=0.82,v_margin_ratio=0.16,max_block_h=0):
    n_lines=len(lines)
    if n_lines==0 or tile is None:return False
    if max_block_h>0 and tile.height>max_block_h:return False
    h=len(row_hw)
    active_ys=np.flatnonzero(row_hw>0)
    if not len(active_ys):return False
    span_top=int(active_ys[0]);span_bot=int(active_ys[-1])+1
    span_h=max(1,span_bot-span_top)
    v_pad=max(4,int(round(span_h*v_margin_ratio)))
    top_y=int(round(cy-tile.height/2.0))
    bot_y=top_y+tile.height
    if top_y<span_top+v_pad or bot_y>span_bot-v_pad:return False
    line_step=tile.height/max(1,n_lines)
    for idx,ln in enumerate(lines):
        if not ln.strip():continue
        lw=renderer.measure(ln.strip())[0]
        ly0=max(0,int(np.floor(top_y+idx*line_step)))
        ly1=min(h,max(ly0+1,int(np.ceil(top_y+(idx+1)*line_step))))
        avail_w=int(np.min(row_hw[ly0:ly1]))*2
        if avail_w<12 or lw>int(avail_w*pad_ratio):
            return False
    return True


def _thai_optical_dy(text,font_size,safe_mask,cx,cy,tile_w,tile_h):
    upper=sum(1 for c in text if c in _THAI_UPPER)
    lower=sum(1 for c in text if c in _THAI_LOWER)
    if upper<=lower:return 0
    shift=max(1,min(5,int(round(font_size*0.035))))
    ny0=cy-shift-tile_h//2
    nx0=cx-tile_w//2;nx1=nx0+tile_w
    if ny0>=3 and nx0>=0 and nx1<=safe_mask.shape[1] and np.all(safe_mask[ny0:ny0+4,max(0,cx-tile_w//3):min(safe_mask.shape[1],cx+tile_w//3)]>0):
        return -shift
    return 0


def _tile_fits_safe_mask(tile,safe_mask,safe_origin,center_x,center_y):
    alpha=np.asarray(tile.getchannel('A'))>=24
    for dy in (0,-2,2,-4,4):
        x=round(center_x-tile.width/2)-safe_origin[0]
        y=round(center_y+dy-tile.height/2)-safe_origin[1]
        if x>=0 and y>=0 and x+tile.width<=safe_mask.shape[1] and y+tile.height<=safe_mask.shape[0]:
            interior=safe_mask[y:y+tile.height,x:x+tile.width]
            if not np.any(alpha&(interior==0)):
                return dy
    return None


def layout_text(image,bubble,translation=None,font_choice=None,custom_size=None,custom_width=None,text_offset=None,custom_rotation=None,
                *, original=None, cleaned=None, auto_stroke=False, auto_gradient=False, page_bubbles=(), interior_region=None, preferred_size=0,
                prefer_single_line=False, editor_width=0, visual_center=None):
    from text_style_sampler import effects, sample_style
    previous = getattr(bubble, 'text_layer', None) or {}
    pref_sz = float(preferred_size or 0)
    if pref_sz <= 0 and (previous.get('psd_imported') or getattr(bubble, 'engine', '') == 'PSD'):
        pref_sz = float(previous.get('psd_font_size') or previous.get('font_size') or 0)
    geometry = original if original is not None else image
    layer = _position_text(geometry,bubble,translation,font_choice,custom_size,custom_width,text_offset,custom_rotation,page_bubbles,interior_region,
                           preferred_size=pref_sz,prefer_single_line=prefer_single_line,editor_width=editor_width,visual_center=visual_center)
    if geometry is not image:
        layer['color'] = _sample_text_color(image,layer['box'])
    style = effects(previous)
    manual = previous.get('manual_effects', False)
    if (auto_stroke or auto_gradient) and not manual:
        sampled = sample_style(original if original is not None else image, cleaned, bubble)
        if auto_stroke:
            style['stroke'] = sampled['stroke']
        if auto_gradient:
            style['gradient'] = sampled['gradient']
    layer.update(style)
    layer['manual_effects'] = manual
    if previous.get('color_spans'):
        from text_style_sampler import remap_color_spans
        layer['color_spans'] = remap_color_spans(previous.get('color_spans'), previous.get('text', ''), layer.get('text', ''))
    return layer


def _position_text(image,bubble,translation=None,font_choice=None,custom_size=None,custom_width=None,text_offset=None,custom_rotation=None,page_bubbles=(),interior_region=None,preferred_size=0,prefer_single_line=False,editor_width=0,visual_center=None):
    """Fit in the frame's own axes, then carry its rotation and user offset to preview and PSD."""
    chosen=normalize_font_choice(font_choice or getattr(bubble,'font_choice',None) or FONT_NAME)
    c_size=int(getattr(bubble,'custom_size',0) if custom_size is None else custom_size)
    c_width=int(getattr(bubble,'custom_width',0) if custom_width is None else custom_width)
    offset=_normalize_offset(getattr(bubble,'text_offset',[]) if text_offset is None else text_offset)
    c_rot=_normalize_rotation(getattr(bubble,'custom_rotation',None) if custom_rotation is None else custom_rotation)
    q=[list(p) for p in getattr(bubble,'quad',[])]
    if not valid_quad(q) or abs(quad_angle(q))<.1:
        layer=_layout_text(image,bubble,translation,font_choice=chosen,custom_size=c_size,custom_width=c_width,page_bubbles=page_bubbles,interior_region=interior_region,
                           preferred_size=preferred_size,prefer_single_line=prefer_single_line,editor_width=editor_width,visual_center=visual_center)
        layer['bubble_quad']=q
        if offset:
            old_b=layer['box']
            new_b=_shift_box_preserving_span(old_b,offset[0],offset[1],image.size,as_int=True)
            real_off=_normalize_offset([new_b[0]-old_b[0],new_b[1]-old_b[1]])
            layer['box']=new_b
            layer['color']=_sample_text_color(image,new_b)
            if real_off:layer['text_offset']=real_off
            if hasattr(bubble,'text_offset') and text_offset is None:
                bubble.text_offset=real_off
        if c_rot is not None:
            ub=layer['box']
            layer['text_size']=[max(8.0,float(ub[2]-ub[0])),max(8.0,float(ub[3]-ub[1]))]
            _apply_angle_to_layer(image,layer,c_rot,custom_rot=c_rot)
        return layer
    from types import SimpleNamespace
    angle=quad_angle(q);r=np.radians(angle)
    basis=np.array([[np.cos(r),-np.sin(r)],[np.sin(r),np.cos(r)]])
    mtp_shape=None
    if getattr(bubble,'engine','') in ('MTP','PSD'):
        rbox,mask,found=interior_region or _bubble_interior_region(image,bubble,page_bubbles)
        if found and np.any(mask):
            mtp_shape=(rbox,mask)
    points=np.asarray(q)
    if mtp_shape is not None:
        points=cv2.findNonZero(mask).reshape(-1,2)+np.asarray(rbox[:2])
    local=points@basis;lo=local.min(axis=0);hi=local.max(axis=0)
    width,height=np.ceil(hi-lo).astype(int)
    if width*height>12_000_000:raise ValueError('กรอบ Text ใหญ่เกินไป')
    inverse=np.eye(3);inverse[:2,:2]=basis;inverse[:2,2]=basis@lo
    forward=np.linalg.inv(inverse)
    if mtp_shape is None:
        region=prepare_region(image,bubble,margin=6)
        rbox,mask,found=region.box,region.safe,region.boundary_found
    roi=np.eye(3);roi[:2,2]=rbox[:2]
    transform=forward@roi
    pixels=cv2.warpPerspective(np.asarray(image.crop(rbox)),transform,(width,height),
                               flags=cv2.INTER_CUBIC,borderMode=cv2.BORDER_REPLICATE)
    safe=cv2.warpPerspective(mask,transform,(width,height),flags=cv2.INTER_NEAREST)
    boxes=[]
    for x0,y0,x1,y1 in centered_rectangle(safe,alternatives=True):
        px=max(2,round((x1-x0)*.04));py=max(2,round((y1-y0)*.04))
        box=[x0+px,y0+py,x1-px,y1-py]
        if box[2]-box[0]>=12 and box[3]-box[1]>=12:boxes.append(box)
    if not boxes:
        boxes=[[2,2,max(14,int(width)-2),max(14,int(height)-2)]]
    proxy=SimpleNamespace(box=[0,0,int(width),int(height)],translation=bubble.translation,
                          engine=getattr(bubble,"engine",""),lines=[],font_choice=chosen,custom_size=c_size,custom_width=c_width)
    layer=_layout_text(Image.fromarray(pixels),proxy,translation,(boxes,found),
                       font_choice=chosen,custom_size=c_size,custom_width=c_width,local_safe=safe,local_origin=(0,0),
                       preferred_size=preferred_size,page_width_hint=image.width,
                       prefer_single_line=prefer_single_line,editor_width=editor_width)
    rect=layer['box'];tw=max(8.0,float(rect[2]-rect[0]));th=max(8.0,float(rect[3]-rect[1]))
    corners=map_points(box_quad(rect),inverse)
    bounds=_shift_box_preserving_span(quad_bounds(corners),0.0,0.0,image.size,as_int=False)
    if offset:
        old_b=list(bounds)
        bounds=_shift_box_preserving_span(old_b,offset[0],offset[1],image.size,as_int=False)
        real_off=_normalize_offset([bounds[0]-old_b[0],bounds[1]-old_b[1]])
        layer['color']=_sample_text_color(image,bounds)
        if real_off:layer['text_offset']=real_off
        if hasattr(bubble,'text_offset') and text_offset is None:
            bubble.text_offset=real_off
    final_angle=c_rot if c_rot is not None else angle
    layer.update(box=bounds,text_size=[tw,th],
                 rotation=angle,bubble_box=list(bubble.box),bubble_quad=q)
    if c_rot is not None:
        _apply_angle_to_layer(image,layer,final_angle,custom_rot=c_rot)
    return layer


def _try_fit_boxes(render_text,boxes,info,low,high,safe_mask=None,safe_origin=(0,0),
                   w_scale=0.88,h_scale=0.78,oval_pad=0.88,oval_vmargin=0.10,max_block_w=0,max_block_h=0,
                   single_line=False,preserve_newlines=False,shape='oval'):
    from windows_text import TextRenderer
    best=None
    oval_center=None;row_hw=None;belly_w=0
    if safe_mask is not None and np.count_nonzero(safe_mask)>=120:
        scx,scy,rmax=pole_of_inaccessibility(safe_mask)
        if rmax>=8.0:
            row_hw=_symmetric_row_halfwidths(safe_mask,scx)
            belly_band=row_hw[max(0,scy-int(rmax*.4)):min(len(row_hw),scy+int(rmax*.4)+1)]
            belly_w=int(belly_band.max()*2*oval_pad) if len(belly_band) else 0
            if max_block_w>0 and belly_w>0:
                belly_w=min(belly_w,int(max_block_w))
            oval_center=(scx,scy)
    has_nl='\n' in render_text
    one_line_text=render_text.strip() if (single_line and not has_nl) else ''
    lo,hi=low,high
    while lo<=hi:
        size=(lo+hi)//2
        fits=[]
        with TextRenderer(size,info.path,info.family,info.weight,info.italic) as renderer:
            one_line_w=_measure_width_cached(renderer,one_line_text) if one_line_text else 0
            for box in boxes:
                width=box[2]-box[0];height=box[3]-box[1];aspect=height/max(1,width)
                max_width=int(width*(w_scale if aspect>1.35 else min(0.94,w_scale+0.03)))
                max_height=int(height*(h_scale if aspect>1.35 else min(0.90,h_scale+0.06)))
                if max_block_w>0:max_width=min(max_width,int(max_block_w))
                if max_block_h>0:max_height=min(max_height,int(max_block_h))
                if max_width<18 or max_height<14:continue
                if one_line_text:
                    if one_line_w>max_width:continue
                    lines=[one_line_text]
                else:
                    lines=wrap_text(render_text,max_width,renderer,preserve_newlines=preserve_newlines)
                    if lines and not has_nl and 2<=len(lines)<=8:
                        shaped=smart_thai_wrap(render_text,max_width,renderer,shape=shape)
                        if shaped:lines=shaped
                tile=renderer.render(lines) if lines else None
                if tile is not None and tile.width<=max_width and tile.height<=max_height:
                    widths=[_measure_width_cached(renderer,line) for line in lines if line]
                    balance=manga_line_score(widths,shape=shape) if len(widths)>=2 else 0.0
                    orphan=sum(_orphan_line_penalty(ln,i==len(lines)-1) for i,ln in enumerate(lines)) if len(lines)>1 else 0.0
                    fits.append((balance+len(lines)*.02+orphan*.2,lines,tile,box,max_width,max_height))
            if oval_center is not None and belly_w>=24:
                scx,scy=oval_center
                ratios=(0.98,) if one_line_text else (0.96,0.88,0.78)
                for ratio in ratios:
                    cand_w=max(20,int(belly_w*ratio))
                    if one_line_text:
                        if one_line_w>cand_w:continue
                        lines=[one_line_text]
                    else:
                        lines=wrap_text(render_text,cand_w,renderer,preserve_newlines=preserve_newlines)
                        if not lines:continue
                        if not has_nl and 2<=len(lines)<=8:
                            shaped=smart_thai_wrap(render_text,cand_w,renderer,shape=shape)
                            if shaped:lines=shaped
                    tile=renderer.render(lines)
                    if _lines_fit_contour_chords(lines,tile,renderer,row_hw,scy,
                                                 pad_ratio=oval_pad,v_margin_ratio=oval_vmargin,max_block_h=max_block_h):
                        dy=_thai_optical_dy(render_text,size,safe_mask,scx,scy,tile.width,tile.height)
                        gx=scx+safe_origin[0];gy=scy+dy+safe_origin[1]
                        pad_w=max(12,tile.width+8);pad_h=max(12,tile.height+8)
                        obox=[int(round(gx-pad_w/2.0)),int(round(gy-pad_h/2.0)),
                              int(round(gx+pad_w/2.0)),int(round(gy+pad_h/2.0))]
                        eb_h=max_block_h if max_block_h>0 else pad_h
                        widths=[_measure_width_cached(renderer,line) for line in lines if line]
                        orphan=sum(_orphan_line_penalty(ln,i==len(lines)-1) for i,ln in enumerate(lines)) if len(lines)>1 else 0.0
                        score=manga_line_score(widths,shape=shape)+len(lines)*.018+orphan*.2
                        fits.append((score,lines,tile,obox,cand_w,eb_h))
        if fits:
            _,lines,tile,box,max_width,max_height=min(fits,key=lambda v:v[0])
            best=(size,lines,tile,box,max_width,max_height);lo=size+1
        else:hi=size-1
    return best


def _layout_text(image,bubble,translation=None,box_options=None,font_choice=None,custom_size=0,custom_width=0,local_safe=None,local_origin=None,page_bubbles=(),interior_region=None,preferred_size=0,page_width_hint=0,prefer_single_line=False,editor_width=0,visual_center=None):
    from windows_text import TextRenderer
    raw_text=(bubble.translation if translation is None else translation).strip().replace('\r\n','\n').replace('\r','\n')
    if not raw_text:raise ValueError('กรอบนี้ยังไม่มีคำแปลไทย')
    if len(raw_text)>10000:raise ValueError('ข้อความยาวเกิน 10,000 ตัวอักษรในกรอบเดียว')
    chosen_req=normalize_font_choice(font_choice or getattr(bubble,'font_choice',None) or FONT_NAME)
    render_text,info,chosen=_prepare_render_text_and_font(raw_text,chosen_req)

    if box_options is not None:
        boxes,found=box_options
        safe_mask=local_safe;safe_origin=local_origin or (0,0)
    else:
        rbox,safe_mask,found=interior_region or _bubble_interior_region(image,bubble,page_bubbles)
        safe_origin=(rbox[0],rbox[1])
        boxes=[]
        for x0,y0,x1,y1 in centered_rectangle(safe_mask,alternatives=True):
            padx=max(2,round((x1-x0)*.04));pady=max(2,round((y1-y0)*.04))
            b_cand=[x0+rbox[0]+padx,y0+rbox[1]+pady,x1+rbox[0]-padx,y1+rbox[1]-pady]
            if b_cand[2]-b_cand[0]>=12 and b_cand[3]-b_cand[1]>=12:boxes.append(b_cand)
        if not boxes:
            bx0,by0,bx1,by1=[int(round(v)) for v in bubble.box]
            fallback=_clamp_box_in_page([bx0+2,by0+2,max(bx0+16,bx1-2),max(by0+16,by1-2)],image.size)
            if fallback[2]-fallback[0]<12 or fallback[3]-fallback[1]<12:
                raise ValueError('พื้นที่บับเบิ้ลเล็กเกินไปสำหรับข้อความ')
            boxes=[fallback];found=False

    c_size=int(custom_size or 0)
    c_width=int(custom_width or 0)
    ed_w=int(round(editor_width or 0))
    shape=bubble_shape_for_frame(bubble)
    if visual_center is not None and len(visual_center)==2 and all(isinstance(v,(int,float)) and np.isfinite(v) for v in visual_center):
        cx=float(visual_center[0]);cy=float(visual_center[1])
    elif safe_mask is not None and np.count_nonzero(safe_mask)>=80:
        pcx,pcy,_=_distance_core_centroid(safe_mask,core_ratio=0.75)
        cx=float(pcx+safe_origin[0]);cy=float(pcy+safe_origin[1])
    else:
        anchor=max(boxes,key=lambda b:(b[2]-b[0])*(b[3]-b[1]))
        cx=(anchor[0]+anchor[2])/2.0;cy=(anchor[1]+anchor[3])/2.0
    overflow_fallback=False

    if c_size>0 or c_width>0:
        target_size=int(np.clip(c_size if c_size>0 else 24,6,1000))
        anchor=max(boxes,key=lambda b:(b[2]-b[0])*(b[3]-b[1]))
        base_w=c_width if c_width>0 else max(int(round((bubble.box[2]-bubble.box[0])*.92)),anchor[2]-anchor[0],ed_w)
        base_w=max(28,int(round(base_w)) if c_size>0 else min(image.width-8,int(round(base_w))))
        has_nl='\n' in render_text
        while target_size>=6:
            try:
                with TextRenderer(target_size,info.path,info.family,info.weight,info.italic) as renderer:
                    if has_nl and c_width<=0:
                        lines=[ln.strip() for ln in render_text.split('\n') if ln.strip()] or [render_text.strip()]
                    elif not has_nl and renderer.measure(render_text.strip())[0]<=base_w:
                        lines=[render_text.strip()]
                    elif not has_nl and prefer_single_line and renderer.measure(render_text.strip())[0]<=min(image.width-12,int(round(base_w*1.12))):
                        lines=[render_text.strip()]
                    else:
                        lines=smart_thai_wrap(render_text,base_w,renderer,shape=shape)
                        if not lines:
                            lines=_force_wrap_text(render_text,base_w,renderer)
                    tile=renderer.render(lines)
            except ValueError as exc:
                if 'พื้นที่ข้อความใหญ่เกินไป' in str(exc) and target_size>6:
                    target_size=max(6,int(round(target_size*0.85)))
                    continue
                raise
            if c_size>0 or (tile.width<=image.width-6 and tile.height<=image.height-6) or target_size<=6:
                break
            target_size=max(6,target_size-2)
        size=target_size
        bw_pad=max(12,tile.width+6);bh_pad=max(12,tile.height+6)
        box=_clamp_box_in_page([cx-bw_pad/2.0,cy-bh_pad/2.0,cx+bw_pad/2.0,cy+bh_pad/2.0],image.size)
    else:
        bw_full=max(16.0,float(bubble.box[2]-bubble.box[0]))
        bh_full=max(16.0,float(bubble.box[3]-bubble.box[1]))
        if found and safe_mask is not None and np.any(safe_mask):
            _mx,_my,_mw,_mh=cv2.boundingRect(safe_mask)
            eff_w=max(float(_mw),bw_full)
            eff_h=max(float(_mh),bh_full)
        else:
            eff_w,eff_h=bw_full,bh_full
        body_ratio=_visual_body_ratio(info)
        guide=_source_layout_guide(bubble,bw_full,bh_full)
        base_units=_base_char_count(render_text)
        very_short=base_units<=3
        short=base_units<=12
        has_nl='\n' in render_text
        single_line_cand=(not has_nl) and (base_units<=14 or bool(prefer_single_line))
        narration=not found and eff_w/max(1.0,eff_h)>2.8
        extent=max(min(b[2]-b[0],b[3]-b[1]) for b in boxes)

        # Page-width-proportional comfortable minimum size (tuned ~2-3px calmer for comfortable reading).
        ref_page_w=float(page_width_hint or image.width)
        page_body_floor=float(np.clip(ref_page_w*0.016,9.5,21.0))
        comfortable_min=max(13,int(round(page_body_floor/body_ratio))-2)
        bubble_phys_limit=max(12,int(round(min(eff_w,eff_h)*0.46)))
        comfortable_min=min(comfortable_min,bubble_phys_limit)

        geom_factor=.82 if narration else (.40 if very_short else (.53 if short else .69))
        geom_cap=max(8,int(round(extent*geom_factor))-2)
        max_block_w=0;max_block_h=0
        if guide is not None and getattr(bubble,'engine','')!='PSD':
            scale_k=0.92 if short else 0.86
            target_body=max(page_body_floor*1.12,min(34.0,guide['med_lh']*scale_k))
            visual_cap=max(8,int(round(target_body/body_ratio))-2)
            # Only apply OCR guide cap gently when bubble wasn't expanded from a tight OCR box.
            if eff_w*eff_h<=bw_full*bh_full*1.35:
                gentle_floor=max(comfortable_min+3,int(round(geom_cap*0.70)))
                cap=min(120,max(gentle_floor,min(visual_cap,geom_cap)))
            else:
                cap=min(120,max(comfortable_min,geom_cap))
            if not found:
                max_block_h=int(round(min(eff_h*0.80,max(guide['orig_h']*1.32,eff_h*0.62))))
                max_block_w=int(round(min(eff_w*0.88,max(guide['orig_w']*1.32,eff_w*0.78))))
        else:
            cap=min(120,max(comfortable_min,geom_cap))

        if found and safe_mask is not None:
            area=float(np.count_nonzero(safe_mask))
            fullness=min(.58,.20+.0115*base_units)
            density_cap=max(comfortable_min,round(np.sqrt(area*fullness/max(1,base_units))/body_ratio)-2)
            if area>bw_full*bh_full*1.2 or getattr(bubble,'engine','') in ('MTP','PSD'):
                cap=min(120,max(comfortable_min,geom_cap),density_cap)
                max_block_w=max_block_h=0
            else:
                cap=min(cap,density_cap)
            if base_units>12:
                max_block_w=max_block_h=0

        cap=min(120,max(comfortable_min,cap))

        # Preserve a valid PSD original font size whenever it already fits inside the bubble.
        pref_size=int(np.clip(round(preferred_size),8,1000)) if preferred_size and preferred_size>=8 else 0
        best=None
        used_w_scale=0.86;used_h_scale=0.76
        if pref_size>0:
            pref_fit=_try_fit_boxes(
                render_text,boxes,info,pref_size,pref_size,
                safe_mask=safe_mask,safe_origin=safe_origin,
                w_scale=0.93,h_scale=0.88,oval_pad=0.92,oval_vmargin=0.05,
                max_block_w=0,max_block_h=0,
                single_line=single_line_cand,preserve_newlines=has_nl,shape=shape,
            )
            if pref_fit is None and single_line_cand:
                pref_fit=_try_fit_boxes(
                    render_text,boxes,info,pref_size,pref_size,
                    safe_mask=safe_mask,safe_origin=safe_origin,
                    w_scale=0.93,h_scale=0.88,oval_pad=0.92,oval_vmargin=0.05,
                    max_block_w=0,max_block_h=0,
                    single_line=False,preserve_newlines=has_nl,shape=shape,
                )
            if pref_fit is not None:
                p_sz,p_lines,p_tile,p_box,p_mw,p_mh=pref_fit
                p_cx=(p_box[0]+p_box[2])/2.0;p_cy=(p_box[1]+p_box[3])/2.0
                if not found or safe_mask is None or _tile_fits_safe_mask(p_tile,safe_mask,safe_origin,p_cx,p_cy) is not None:
                    best=pref_fit;used_w_scale=0.93;used_h_scale=0.88;max_block_w=0;max_block_h=0
            if best is None:
                cap=max(cap,pref_size)

        if best is None:
            best=_try_fit_boxes(
                render_text,boxes,info,8,max(8,cap),
                safe_mask=safe_mask,safe_origin=safe_origin,
                w_scale=0.86,h_scale=0.76,oval_pad=0.86,oval_vmargin=0.10,
                max_block_w=max_block_w,max_block_h=max_block_h,
                preserve_newlines=has_nl,shape=shape,
            )
            if best is None or best[0]<comfortable_min:
                relaxed=_try_fit_boxes(
                    render_text,boxes,info,8,max(8,cap),
                    safe_mask=safe_mask,safe_origin=safe_origin,
                    w_scale=0.93,h_scale=0.87,oval_pad=0.92,oval_vmargin=0.05,
                    max_block_w=0,max_block_h=0,
                    preserve_newlines=has_nl,shape=shape,
                )
                if relaxed is not None and (best is None or relaxed[0]>best[0]):
                    best=relaxed;used_w_scale=0.93;used_h_scale=0.87;max_block_w=0;max_block_h=0
            # If explicit user newlines couldn't fit intact even at size 8, allow wrapping long paragraphs.
            if best is None and has_nl:
                best=_try_fit_boxes(
                    render_text,boxes,info,8,max(8,cap),
                    safe_mask=safe_mask,safe_origin=safe_origin,
                    w_scale=0.93,h_scale=0.87,oval_pad=0.92,oval_vmargin=0.05,
                    max_block_w=0,max_block_h=0,
                    preserve_newlines=False,shape=shape,
                )
                if best is not None:
                    used_w_scale=0.93;used_h_scale=0.87;max_block_w=0;max_block_h=0

        # Prefer keeping short phrases (e.g. 'มาแล้วเหรอ?', 'หาาา~?') or user-merged 1-line text
        # on a single line whenever the bubble width accommodates them at a readable size.
        if best is not None and single_line_cand and len(best[1])>1:
            one_line=_try_fit_boxes(
                render_text,boxes,info,8,max(8,cap),
                safe_mask=safe_mask,safe_origin=safe_origin,
                w_scale=0.86,h_scale=0.76,oval_pad=0.86,oval_vmargin=0.10,
                max_block_w=max_block_w,max_block_h=max_block_h,
                single_line=True,
            )
            if one_line is None or one_line[0]<comfortable_min:
                one_relaxed=_try_fit_boxes(
                    render_text,boxes,info,8,max(8,cap),
                    safe_mask=safe_mask,safe_origin=safe_origin,
                    w_scale=0.94,h_scale=0.88,oval_pad=0.93,oval_vmargin=0.05,
                    max_block_w=0,max_block_h=0,
                    single_line=True,
                )
                if one_relaxed is not None and (one_line is None or one_relaxed[0]>one_line[0]):
                    one_line=one_relaxed
            if one_line is not None:
                one_sz=one_line[0];multi_sz=best[0]
                min_ratio=0.62 if prefer_single_line else 0.72
                min_abs=12 if prefer_single_line else 14
                if one_sz>=min_abs and (one_sz>=int(round(comfortable_min*0.85)) or one_sz>=int(round(multi_sz*min_ratio))):
                    best=one_line

        if best is None:
            bx0,by0,bx1,by1=[int(round(v)) for v in bubble.box]
            full_box=_clamp_box_in_page([bx0+2,by0+2,max(bx0+14,bx1-2),max(by0+14,by1-2)],image.size)
            full_cap=min(cap,max(8,int(min(full_box[2]-full_box[0],full_box[3]-full_box[1])*.85)))
            best=_try_fit_boxes(render_text,[full_box],info,8,full_cap,w_scale=0.94,h_scale=0.90)
            if best is not None:
                found=False
        if best is None:
            overflow_fallback=True;found=False
            bx0,by0,bx1,by1=[float(v) for v in bubble.box]
            span=min(max(24.0,bx1-bx0),max(24.0,by1-by0))
            size=int(np.clip(round(min(cap,span*.35)),12,max(18,comfortable_min)))
            wrap_w=max(40,min(image.width-12,int(round(max(bx1-bx0,80)*1.10))))
            while size>8:
                with TextRenderer(size,info.path,info.family,info.weight,info.italic) as renderer:
                    lines=_force_wrap_text(render_text,wrap_w,renderer)
                    tile=renderer.render(lines)
                if tile.width<=image.width-6 and tile.height<=image.height-6:
                    break
                size-=1
            else:
                with TextRenderer(size,info.path,info.family,info.weight,info.italic) as renderer:
                    lines=_force_wrap_text(render_text,wrap_w,renderer)
                    tile=renderer.render(lines)
            bw_pad=max(12,tile.width+6);bh_pad=max(12,tile.height+6)
            box=_clamp_box_in_page([cx-bw_pad/2.0,cy-bh_pad/2.0,cx+bw_pad/2.0,cy+bh_pad/2.0],image.size)
        else:
            size,lines,tile,box,fit_max_w,fit_max_h=best
            if not has_nl and len(lines)>1 and (pref_size<=0 or size!=pref_size):
                largest=size;count=len(lines);choice=None
                for candidate_size in range(largest,max(8,int(np.ceil(largest*.88)))-1,-1):
                    with TextRenderer(candidate_size,info.path,info.family,info.weight,info.italic) as renderer:
                        for k,candidate_box in enumerate([box]+boxes):
                            width=candidate_box[2]-candidate_box[0];height=candidate_box[3]-candidate_box[1]
                            aspect=height/max(1,width)
                            cw=int(width*(used_w_scale if aspect>1.35 else min(0.94,used_w_scale+0.03)))
                            ch=int(height*(used_h_scale if aspect>1.35 else min(0.90,used_h_scale+0.06)))
                            if k==0:
                                cw,ch=fit_max_w,fit_max_h
                            if max_block_w>0:cw=min(cw,int(max_block_w))
                            if max_block_h>0:ch=min(ch,int(max_block_h))
                            if cw<18 or ch<14 or (count-1)*candidate_size*1.2>ch:continue
                            candidate=manga_wrap(render_text,cw,renderer,count,shape=shape)
                            if not candidate or len(candidate)!=count:continue
                            candidate_tile=renderer.render(candidate)
                            if candidate_tile.width>cw or candidate_tile.height>ch:continue
                            orphan=sum(_orphan_line_penalty(ln,i==len(candidate)-1) for i,ln in enumerate(candidate))
                            score=manga_line_score([_measure_width_cached(renderer,line) for line in candidate],shape=shape)+orphan*.2+.25*(largest-candidate_size)/largest
                            if choice is None or score<choice[0]:choice=(score,candidate_size,candidate,candidate_tile,candidate_box)
                    if choice is not None and .25*(largest-candidate_size+1)/largest>choice[0]:break
                if choice is not None:
                    _,size,lines,tile,box=choice
            # Optical calm-down (~2px) on pure auto-sized bubbles so text breathes comfortably inside bubbles.
            if pref_size<=0 and size>=26:
                size=max(14,size-2)
                with TextRenderer(size,info.path,info.family,info.weight,info.italic) as renderer:
                    tile=renderer.render(lines)
            if visual_center is not None and len(visual_center)==2:
                bx_c,by_c=float(visual_center[0]),float(visual_center[1])
            else:
                bx_c=(box[0]+box[2])/2.0;by_c=(box[1]+box[3])/2.0
            pad_w=max(12,tile.width+6);pad_h=max(12,tile.height+6)
            box=_clamp_box_in_page([bx_c-pad_w/2.0,by_c-pad_h/2.0,bx_c+pad_w/2.0,by_c+pad_h/2.0],image.size)

    if found and not (c_width or c_size) and safe_mask is not None:
        # Check the shaped ink itself, including Thai combining marks, after wrapping.
        center_x=(box[0]+box[2])/2
        center_y=(box[1]+box[3])/2
        while True:
            nudge_dy=_tile_fits_safe_mask(tile,safe_mask,safe_origin,center_x,center_y)
            if nudge_dy is not None:
                if nudge_dy!=0:
                    center_y+=nudge_dy
                    box=_clamp_box_in_page([center_x-tile.width/2-3,center_y-tile.height/2-3,
                                            center_x+tile.width/2+3,center_y+tile.height/2+3],image.size)
                break
            if size<=8:
                overflow_fallback=True
                break
            size-=1
            with TextRenderer(size,info.path,info.family,info.weight,info.italic) as renderer:
                tile=renderer.render(lines)
            box=_clamp_box_in_page([center_x-tile.width/2-3,center_y-tile.height/2-3,
                                    center_x+tile.width/2+3,center_y+tile.height/2+3],image.size)
    color=_sample_text_color(image,box)
    out={'text':'\n'.join(lines),'translation':raw_text,'box':box,'bubble_box':list(bubble.box),
         'font':info.postscript,'font_size':size,'color':color,'auto_leading':True,
         'alignment':'center','layout_version':'3.1','paragraph_style':'manga-centred',
         'boundary_found':bool(found),'needs_review':bool(overflow_fallback or not found or size<14),
         'visual_center':[round(float(cx),2),round(float(cy),2)],**CHARACTER_STYLE}
    if chosen!=FONT_NAME:out['font_choice']=chosen
    if chosen!=chosen_req:out['requested_font']=chosen_req
    if c_size>0:out['custom_size']=c_size
    if c_width>0:out['custom_width']=c_width
    return out


def fast_wrap_existing_text(text, font_choice, font_size, max_width, *, prefer_single_line=False, shape='oval'):
    """Fast text wrap + pixel bbox measurement for editing an existing text_layer without loading full page images."""
    from windows_text import TextRenderer
    clean_text=str(text or '').strip().replace('\r\n','\n').replace('\r','\n')
    if not clean_text:
        return None
    chosen_req=normalize_font_choice(font_choice or FONT_NAME)
    render_txt,info,chosen=_prepare_render_text_and_font(clean_text,chosen_req)
    sz=max(6,min(1000,int(round(float(font_size or 24)))))
    has_nl='\n' in render_txt
    target_w=max(24,int(round(float(max_width or 240))))
    with TextRenderer(sz,info.path,info.family,info.weight,info.italic) as renderer:
        if has_nl:
            lines=[ln.strip() for ln in render_txt.split('\n')]
        elif prefer_single_line:
            lines=[render_txt]
        else:
            lines=smart_thai_wrap(render_txt,target_w,renderer,shape=shape)
            if not lines:
                lines=_force_wrap_text(render_txt,target_w,renderer)
        widths=[_measure_width_cached(renderer,ln) for ln in lines if ln]
        max_w=max(widths,default=sz)
        spacing=round(sz*1.2)
        block_h=max(sz,spacing*max(1,len(lines)))
    return {
        'info':info,
        'lines':lines,
        'text':'\n'.join(lines),
        'width':float(max_w),
        'height':float(block_h),
        'font_size':sz,
    }


def validate_layer(layer):
    if not isinstance(layer,dict):raise ValueError('ข้อมูลชั้นข้อความไม่ถูกต้อง')
    for key in ('text','translation'):
        if not isinstance(layer.get(key),str) or not layer[key].strip() or len(layer[key])>20000:raise ValueError('ข้อความใน layer ไม่ถูกต้อง')
    for key in ('box','bubble_box'):
        box=layer.get(key)
        if not isinstance(box,list) or len(box)!=4 or not all(isinstance(v,(int,float)) and np.isfinite(v) for v in box) or box[2]<=box[0] or box[3]<=box[1]:raise ValueError('พิกัด Text ไม่ถูกต้อง')
    size=layer.get('font_size')
    if not isinstance(size,(int,float)) or not np.isfinite(size) or not 6<=size<=1000:raise ValueError('ขนาด Text ไม่ถูกต้อง')
    choice=layer.get('font_choice',FONT_NAME)
    ps_font=layer.get('font')
    _,choices_set=_all_font_choices_cached()
    if choice not in choices_set or not isinstance(ps_font,str) or not ps_font.strip():
        raise ValueError('รูปแบบฟอนต์ Text ไม่ตรงกับค่าที่รองรับ')
    if choice==FONT_NAME and ps_font!=FONT_POSTSCRIPT:
        raise ValueError('รูปแบบ Text ไม่ตรงกับค่าที่รองรับ')
    if not (isinstance(layer.get('color'),list) and len(layer['color'])==3 and all(type(c) is int and 0<=c<=255 for c in layer['color'])) or layer.get('auto_leading') is not True:
        raise ValueError('รูปแบบ Text ไม่ตรงกับค่าที่รองรับ')
    if any(layer.get(key,value)!=value for key,value in CHARACTER_STYLE.items()):raise ValueError('ค่า Character ต้องเป็น Tracking 0 / Metrics / Sharp / Scale 100% / Baseline 0 / English: UK')
    angle=layer.get('rotation',0)
    if not isinstance(angle,(int,float)) or not np.isfinite(angle) or abs(angle)>180:raise ValueError('มุม Text ไม่ถูกต้อง')
    if angle:
        size=layer.get('text_size');q=layer.get('bubble_quad')
        has_custom_rot=_normalize_rotation(layer.get('custom_rotation')) is not None
        if (not has_custom_rot and q and not valid_quad(q)) or (not has_custom_rot and not q):
            raise ValueError('พื้นที่ Text เอียงไม่ถูกต้อง')
        if not isinstance(size,list) or len(size)!=2 or not all(isinstance(v,(int,float)) and np.isfinite(v) and v>0 for v in size):
            raise ValueError('พื้นที่ Text เอียงไม่ถูกต้อง')
        r=np.radians(angle);w,h=size;b=layer['box']
        if not np.allclose([b[2]-b[0],b[3]-b[1]],[abs(w*np.cos(r))+abs(h*np.sin(r)),abs(w*np.sin(r))+abs(h*np.cos(r))],atol=.25):
            raise ValueError('ขนาด Text ไม่ตรงกับมุมเอียง')


def is_current(bubble):
    layer=getattr(bubble,'text_layer',None)
    if not layer:return False
    chosen=normalize_font_choice(getattr(bubble,'font_choice',None) or FONT_NAME)
    layer_font=normalize_font_choice(layer.get('font_choice',FONT_NAME))
    req_font=normalize_font_choice(layer['requested_font']) if layer.get('requested_font') else None
    c_size=int(getattr(bubble,'custom_size',0) or 0)
    c_width=int(getattr(bubble,'custom_width',0) or 0)
    c_off=_normalize_offset(getattr(bubble,'text_offset',[]))
    c_rot=_normalize_rotation(getattr(bubble,'custom_rotation',None))
    l_rot=_normalize_rotation(layer.get('custom_rotation',None))
    font_ok=(layer_font==chosen or (req_font is not None and req_font==chosen))
    return bool(layer.get('translation')==(bubble.translation or '').strip().replace('\r\n','\n').replace('\r','\n')
                and layer.get('bubble_box')==list(bubble.box)
                and layer.get('bubble_quad',[])==getattr(bubble,'quad',[])
                and font_ok
                and int(layer.get('custom_size',0) or 0)==c_size
                and int(layer.get('custom_width',0) or 0)==c_width
                and _normalize_offset(layer.get('text_offset',[]))==c_off
                and l_rot==c_rot)


@lru_cache(maxsize=256)
def rendered_tile(text,size,font_choice=FONT_NAME):
    from windows_text import TextRenderer
    render_text,info,_=_prepare_render_text_and_font(text,font_choice)
    with TextRenderer(round(size),info.path,info.family,info.weight,info.italic) as renderer:
        return renderer.render(render_text.split('\n'))


def _render_raw_rich_text_tile_hi(layer, ssaa='auto'):
    """Render shaped, color-spanned, rotated text glyph RGBA tile at SSAA scale BEFORE layer style fx.

    Returns `(tile_rgba, used_scale)` where `used_scale` is 3 for small fonts (< 60px) or 2 for >= 60px
    (stepping down gracefully if DIB dimensions exceed the safety cap).
    """
    from windows_text import (
        MAX_RENDER_FONT_SIZE,
        TextRenderer,
        choose_ssaa_scale,
        rotate_rgba_premultiplied,
    )
    from text_style_sampler import normalize_color_spans, _parse_color_rgb

    raw_text=str(layer.get('text') or '').replace('\r\n','\n').replace('\r','\n')
    if not raw_text.strip():
        return None,1
    size=max(6,min(1000,round(float(layer.get('font_size') or 24))))
    font_choice=layer.get('font_choice',FONT_NAME)
    render_text,info,_=_prepare_render_text_and_font(raw_text,font_choice)
    lines=render_text.split('\n')
    alignment=str(layer.get('alignment') or 'center').strip().lower()
    col=layer.get('color')
    base_rgb=_parse_color_rgb(col) or [0,0,0]
    raw_spans=normalize_color_spans(layer.get('color_spans'),len(render_text))
    line_spans=None
    if raw_spans:
        from windows_text import font_supports_thai
        span_font_cache={}
        for sp in raw_spans:
            sp_font=sp.get('font')
            if sp_font and sp_font not in span_font_cache:
                try:
                    fi=resolve_font(sp_font)
                    span_font_cache[sp_font]={
                        'path':str(fi.path),
                        'family':fi.family,
                        'weight':fi.weight,
                        'italic':fi.italic,
                        'cmap':fi.cmap,
                        'postscript':fi.postscript,
                        'has_thai':font_supports_thai(fi.cmap),
                    }
                except Exception:
                    try:
                        _,fi=resolve_safe_thai_font_choice(sp_font,render_text,require_thai=True)
                        span_font_cache[sp_font]={
                            'path':str(fi.path),
                            'family':fi.family,
                            'weight':fi.weight,
                            'italic':fi.italic,
                            'cmap':fi.cmap,
                            'postscript':fi.postscript,
                            'has_thai':font_supports_thai(fi.cmap),
                        }
                    except Exception:
                        span_font_cache[sp_font]=None
        line_spans=[[] for _ in lines]
        pos=0
        for li,line in enumerate(lines):
            l_start=pos
            l_end=pos+len(line)
            for sp in raw_spans:
                ov_s=max(l_start,int(sp['start']))
                ov_e=min(l_end,int(sp['end']))
                if ov_e>ov_s:
                    entry={'start':ov_s-l_start,'end':ov_e-l_start}
                    if 'color' in sp:
                        sp_rgb=_parse_color_rgb(sp.get('color'))
                        if sp_rgb is not None:
                            entry['color']=sp_rgb
                    if 'size' in sp:
                        entry['size']=float(sp['size'])
                    if 'font' in sp and span_font_cache.get(sp['font']) is not None:
                        fmeta=span_font_cache[sp['font']]
                        span_sub=line[ov_s-l_start:ov_e-l_start]
                        # Never let an English-only inline font drop Thai vowels/diacritics
                        if not _contains_thai(span_sub) or fmeta.get('has_thai'):
                            entry['font_meta']=fmeta
                    if len(entry)>2:
                        line_spans[li].append(entry)
            pos=l_end+1

    req_scale=(1 if size>220 else choose_ssaa_scale(size)) if (ssaa=='auto' or ssaa is None) else max(1,min(4,int(ssaa)))
    tile=None
    used_scale=1
    for cand_sc in range(req_scale,0,-1):
        hi_size=int(round(size*cand_sc))
        if hi_size>MAX_RENDER_FONT_SIZE and cand_sc>1:
            continue
        scaled_spans=TextRenderer._scale_line_spans(line_spans,cand_sc) if cand_sc>1 else line_spans
        try:
            with TextRenderer(hi_size,info.path,info.family,info.weight,info.italic) as renderer:
                tile=renderer.render_rich(
                    lines,
                    alignment=alignment,
                    base_color=tuple(base_rgb),
                    line_spans=scaled_spans,
                    ssaa=1,
                )
            used_scale=cand_sc
            break
        except ValueError as exc:
            if cand_sc>1 and 'พื้นที่ข้อความใหญ่เกินไป' in str(exc):
                continue
            raise
    if tile is None:
        return None,1
    rot=float(layer.get('rotation') or 0.0)
    if abs(rot)>=0.05:
        tile=rotate_rgba_premultiplied(tile,rot)
    return tile,used_scale


def _render_raw_rich_text_tile(layer, ssaa='auto'):
    """Render shaped, color-spanned, rotated text glyph RGBA tile at 1× BEFORE layer style fx."""
    from windows_text import downsample_rgba_premultiplied, pad_rgba_to_scale_multiple
    tile_hi,used_scale=_render_raw_rich_text_tile_hi(layer,ssaa=ssaa)
    if tile_hi is None:
        return None
    if used_scale>1:
        padded_hi,target_1x=pad_rgba_to_scale_multiple(tile_hi,used_scale,min_margin_1x=0)
        tile=downsample_rgba_premultiplied(padded_hi,target_1x)
        bb=tile.getchannel('A').getbbox()
        return tile.crop(bb) if bb else tile
    return tile_hi


def render_rich_text_tile(layer, ssaa='auto'):
    """Render a full text_layer dict (base color, alignment, Auto Leading 120%, color_spans, rotation, all 4 fx) with SSAA."""
    from text_style_sampler import styled_tile
    from windows_text import downsample_rgba_premultiplied, pad_rgba_to_scale_multiple
    tile_hi,used_scale=_render_raw_rich_text_tile_hi(layer,ssaa=ssaa)
    if tile_hi is None:
        return None
    if any((layer.get(k) or {}).get('enabled') for k in ('stroke','gradient','color_overlay','outer_glow','motion_blur')):
        return styled_tile(tile_hi,layer,ssaa_scale=used_scale)
    if used_scale>1:
        padded_hi,target_1x=pad_rgba_to_scale_multiple(tile_hi,used_scale,min_margin_1x=0)
        tile=downsample_rgba_premultiplied(padded_hi,target_1x)
        bb=tile.getchannel('A').getbbox()
        return tile.crop(bb) if bb else tile
    return tile_hi


def composite_rich_text_on_canvas(canvas_rgba,layer,center_xy=None,ssaa='auto'):
    """Composite a full text_layer onto `canvas_rgba` using SSAA 2×–3× + LANCZOS and true FX blend modes."""
    from text_style_sampler import composite_styled_tile
    tile_hi,used_scale=_render_raw_rich_text_tile_hi(layer,ssaa=ssaa)
    if tile_hi is None:
        return False
    if center_xy is None:
        box=layer.get('box') or [0,0,max(1,round(tile_hi.width/used_scale)),max(1,round(tile_hi.height/used_scale))]
        center_xy=((float(box[0])+float(box[2]))/2.0,(float(box[1])+float(box[3]))/2.0)
    composite_styled_tile(canvas_rgba,tile_hi,layer,center_xy,ssaa_scale=used_scale)
    return True


def composite_text_crop(crop,bubbles,origin):
    out=crop.convert('RGBA');x,y=origin
    from text_style_sampler import composite_styled_tile
    for bubble in bubbles:
        if not is_current(bubble):continue
        layer=bubble.text_layer;b=layer['box']
        stroke_cfg=layer.get('stroke') or {}
        glow_cfg=layer.get('outer_glow') or {}
        mb_cfg=layer.get('motion_blur') or {}
        pad=max(24,int(round(float(layer.get('font_size') or 24)*0.6)))
        if stroke_cfg.get('enabled'):
            pad+=max(1,min(20,int(stroke_cfg.get('size',3))))+4
        if glow_cfg.get('enabled'):
            pad+=min(220,max(6,int(round(int(glow_cfg.get('size',12))*1.5))+6))
        if mb_cfg.get('enabled') and int(mb_cfg.get('distance',0) or 0)>0:
            pad+=min(150,int(mb_cfg.get('distance',0)))+12
        if b[2]+pad<=x or b[0]-pad>=x+crop.width or b[3]+pad<=y or b[1]-pad>=y+crop.height:continue
        tile=rendered_tile(layer['text'],layer['font_size'],layer.get('font_choice',FONT_NAME))
        if layer.get('color')==[255,255,255]:
            white=Image.new('RGBA',tile.size,(255,255,255,0))
            white.putalpha(tile.getchannel('A'));tile=white
        if layer.get('rotation'):
            tile=tile.rotate(-layer['rotation'],resample=Image.Resampling.BICUBIC,expand=True)
            bounds=tile.getchannel('A').getbbox()
            if bounds:tile=tile.crop(bounds)
        cx=(float(b[0])+float(b[2]))/2.0-x
        cy=(float(b[1])+float(b[3]))/2.0-y
        composite_styled_tile(out,tile,layer,(cx,cy))
    return out.convert('RGB')
