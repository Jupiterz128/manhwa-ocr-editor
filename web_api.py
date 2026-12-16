"""Local desktop HTTP interface. Each project has its own SQLite snapshot and assets."""
import base64
import copy
import io
import json
import math
import os
import shutil
import socket
import sqlite3
import sys
import subprocess
import threading
import traceback
import uuid
import webbrowser
from contextlib import closing, nullcontext
from time import perf_counter, time as now_ts
from dataclasses import asdict
from pathlib import Path

import cv2
import numpy as np
from fastapi import Body, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image
import uvicorn

import app_updater
import manhwa_ocr as core
import psd_import
from sound_effects import SoundEffects
sounds=SoundEffects()
from bubble_cleaner import auto_region, build_sfx_mask, Cleaner, CleanRegion, compose_page, dynamic_lama_context_pad, expand_glow_halo_mask, prepare_region, encode_region, decode_region, encode_patch, decode_patch, split_mask_cluster_boxes
from clean_quality import clean_checked, quality_note
from text_layout import (
    DEFAULT_FONT_PRESETS,
    FONT_CHOICES,
    FONT_NAME,
    FRAME_TYPE_LABELS,
    FRAME_TYPES,
    TranslationFormatError,
    _bubble_interior_region,
    add_custom_font,
    all_font_choices,
    bubble_shape_for_frame,
    classify_bubble_type,
    classify_floating_vs_sfx,
    compute_bubble_visual_center,
    detect_and_parse_translations,
    detect_sfx_boxes,
    export_source_script,
    fast_wrap_existing_text,
    layout_text,
    load_custom_fonts,
    load_font_presets,
    normalize_font_choice,
    normalize_preset_font,
    protected_bubble_boxes,
    remove_custom_font,
    resolve_font,
    save_font_presets,
    validate_layer,
    warmup_thai_tokenizer,
)
from text_style_sampler import effects, normalize_color_spans, remap_color_spans, sample_style
from windows_text import (
    extract_font_face_ttf,
    is_allowed_windows_font_path,
    scan_windows_fonts,
)

ROOT = core.DATA_DIR / 'studio4'
STYLE_LIBRARY_PATH: Path | None = None
LIBRARY_ASSETS_DIR: Path | None = None
WEB = Path(__file__).with_name('web')
VALID_OCR_LANGS = ('ko+en', 'en', 'zh+en', 'zh_tw+en')
VALID_OCR_ENGINES = ('rapid', 'paddle', 'easy', 'auto')
app = FastAPI(title='Manhwa OCR Editor 5.0', docs_url=None, redoc_url=None)
lock = threading.RLock()
cancel = threading.Event()
jobs = {}
mask_sessions = {}
crop_history = {}
crop_snapshots = {}
clean_snapshots = {}
pipelines = {}
pipeline = None
ocr_cache = None
cleaner_inst = None
main_window = None
_active_server = None


def _invoke_pywebview_dialog(dialog_kind, *, directory='', allow_multiple=False, save_filename='', filetypes=()):
    """Run pywebview's native dialog on the WinForms STA UI thread so it never silently fails from FastAPI threads."""
    if main_window is None:
        return False, None
    try:
        import webview

        fd_enum = getattr(webview, 'FileDialog', None)
        if dialog_kind == 'save':
            dialog_type = getattr(fd_enum, 'SAVE', None) or getattr(webview, 'SAVE_DIALOG', 30)
        elif dialog_kind == 'folder':
            dialog_type = getattr(fd_enum, 'FOLDER', None) or getattr(webview, 'FOLDER_DIALOG', 20)
        else:
            dialog_type = getattr(fd_enum, 'OPEN', None) or getattr(webview, 'OPEN_DIALOG', 10)

        ft = tuple(f'{label} ({pat})' for label, pat in (filetypes or ()))
        if ft and dialog_kind != 'folder':
            ft = ft + ('All files (*.*)',)

        def _call_dialog():
            if dialog_kind == 'save':
                return main_window.create_file_dialog(
                    dialog_type, directory=str(directory or ''), save_filename=save_filename, file_types=ft
                )
            if dialog_kind == 'folder':
                return main_window.create_file_dialog(dialog_type, directory=str(directory or ''))
            return main_window.create_file_dialog(
                dialog_type, directory=str(directory or ''), allow_multiple=bool(allow_multiple), file_types=ft
            )

        # On Windows (WinForms), pywebview's create_file_dialog does NOT marshal to the STA UI thread,
        # causing OpenFileDialog/OpenFolderDialog to fail with ThreadStateException and return None silently.
        if os.name == 'nt':
            try:
                from webview.platforms import winforms as _wf
                form = _wf.BrowserView.instances.get(getattr(main_window, 'uid', None))
                if form is not None and getattr(form, 'InvokeRequired', False):
                    from System import Func, Type
                    holder = [None, None]

                    def _on_ui():
                        try:
                            holder[0] = _call_dialog()
                        except Exception as inner_exc:
                            holder[1] = inner_exc

                    form.Invoke(Func[Type](_on_ui))
                    if holder[1] is not None:
                        raise holder[1]
                    return True, holder[0]
            except ImportError:
                pass

        return True, _call_dialog()
    except Exception:
        traceback.print_exc()
        return False, None


def _run_tk_dialog_sta(mode, *, title='', initial_dir='', filetypes=(), default_name=''):
    """Run a native Windows file/folder dialog in an isolated STA main-thread subprocess (UTF-8 / Thai-safe)."""
    cfg = {
        'mode': mode,
        'title': str(title or ''),
        'initial_dir': str(initial_dir or ''),
        'filetypes': [[str(a), str(b)] for a, b in (filetypes or ())],
        'default_name': str(default_name or ''),
    }
    helper = (
        'import json, sys, tkinter as tk\n'
        'from pathlib import Path\n'
        'from tkinter import filedialog\n'
        'cfg = json.loads(sys.stdin.read())\n'
        'root = tk.Tk()\n'
        'root.withdraw()\n'
        'try:\n'
        '    root.attributes("-topmost", True)\n'
        'except Exception:\n'
        '    pass\n'
        'try:\n'
        '    m = cfg["mode"]\n'
        '    ft = [tuple(x) for x in cfg["filetypes"]] + [("All files", "*.*")]\n'
        '    idir = cfg["initial_dir"] or None\n'
        '    if m == "save":\n'
        '        ext = Path(cfg["default_name"]).suffix or ""\n'
        '        res = filedialog.asksaveasfilename(parent=root, title=cfg["title"], initialdir=idir, '
        'initialfile=cfg["default_name"], defaultextension=ext, filetypes=ft)\n'
        '        out = {"path": str(res or "")}\n'
        '    elif m == "open_one":\n'
        '        res = filedialog.askopenfilename(parent=root, title=cfg["title"], initialdir=idir, filetypes=ft)\n'
        '        out = {"path": str(res or "")}\n'
        '    elif m == "open_multi":\n'
        '        res = filedialog.askopenfilenames(parent=root, title=cfg["title"], initialdir=idir, filetypes=ft)\n'
        '        out = {"paths": [str(p) for p in res] if res else []}\n'
        '    else:\n'
        '        res = filedialog.askdirectory(parent=root, title=cfg["title"], initialdir=idir)\n'
        '        out = {"path": str(res or "")}\n'
        '    sys.stdout.write(json.dumps(out, ensure_ascii=False))\n'
        'finally:\n'
        '    root.destroy()\n'
    )
    env = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUTF8='1')
    creationflags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0
    proc = subprocess.run(
        [sys.executable, '-c', helper],
        input=json.dumps(cfg, ensure_ascii=False),
        text=True,
        encoding='utf-8',
        capture_output=True,
        env=env,
        creationflags=creationflags,
    )
    if proc.returncode != 0:
        err_msg = (proc.stderr or proc.stdout or '').strip()
        raise RuntimeError(f'เปิดหน้าต่างเลือกไฟล์ Windows ไม่สำเร็จ: {err_msg}')
    data = json.loads(proc.stdout or '{}')
    if mode == 'open_multi':
        return [Path(p) for p in (data.get('paths') or []) if p]
    raw = str(data.get('path') or '').strip()
    return Path(raw) if raw else None


def _pick_save_path(default_name, filetypes, title='บันทึกไฟล์', initial_dir=''):
    """Open native Windows Save As dialog via pywebview STA UI thread (preferred) or STA subprocess."""
    ok, chosen = _invoke_pywebview_dialog(
        'save', directory=initial_dir, save_filename=default_name, filetypes=filetypes
    )
    if ok:
        if isinstance(chosen, (list, tuple)):
            chosen = chosen[0] if chosen else ''
        return Path(chosen) if chosen else None
    return _run_tk_dialog_sta('save', title=title, initial_dir=initial_dir, filetypes=filetypes, default_name=default_name)


def _pick_open_path(filetypes, title='เปิดไฟล์โปรเจกต์', initial_dir=''):
    """Open native Windows Open File dialog via pywebview STA UI thread or STA subprocess."""
    ok, chosen = _invoke_pywebview_dialog(
        'open', directory=initial_dir, allow_multiple=False, filetypes=filetypes
    )
    if ok:
        if isinstance(chosen, (list, tuple)):
            chosen = chosen[0] if chosen else ''
        return Path(chosen) if chosen else None
    return _run_tk_dialog_sta('open_one', title=title, initial_dir=initial_dir, filetypes=filetypes)


def _pick_open_paths(filetypes, title='เปิดไฟล์', initial_dir=''):
    """Open native Windows multi-file picker via pywebview STA UI thread (preferred) or STA subprocess."""
    ok, chosen = _invoke_pywebview_dialog(
        'open', directory=initial_dir, allow_multiple=True, filetypes=filetypes
    )
    if ok:
        if isinstance(chosen, (list, tuple)):
            return [Path(p) for p in chosen if p]
        return [Path(chosen)] if chosen else []
    return _run_tk_dialog_sta('open_multi', title=title, initial_dir=initial_dir, filetypes=filetypes)


def _pick_folder_path(title='เลือกโฟลเดอร์ปลายทาง', initial_dir=''):
    """Open native Windows Folder picker via pywebview STA UI thread or STA subprocess."""
    ok, chosen = _invoke_pywebview_dialog('folder', directory=initial_dir)
    if ok:
        if isinstance(chosen, (list, tuple)):
            chosen = chosen[0] if chosen else ''
        return Path(chosen) if chosen else None
    return _run_tk_dialog_sta('folder', title=title, initial_dir=initial_dir)


def _reveal_in_explorer(target: Path | str):
    norm = os.path.normpath(str(Path(target).resolve()))
    if not os.path.exists(norm):
        parent = os.path.dirname(norm)
        if parent and os.path.isdir(parent):
            norm = parent
        else:
            raise ValueError(f'ไม่พบไฟล์หรือโฟลเดอร์: {norm}')
    if os.name == 'nt':
        if os.path.isdir(norm):
            os.startfile(norm)
        elif os.path.isfile(norm):
            subprocess.Popen(f'explorer /select,"{norm}"')
        else:
            parent = os.path.dirname(norm)
            if parent and os.path.isdir(parent):
                os.startfile(parent)
                norm = parent
            else:
                raise ValueError(f'ไม่พบไฟล์หรือโฟลเดอร์: {norm}')
    return norm


def get_ocr_cache():
    global ocr_cache
    if ocr_cache is None:
        ocr_cache = core.OCRCache()
    return ocr_cache


def get_cleaner():
    global cleaner_inst
    if cleaner_inst is None:
        cleaner_inst = Cleaner()
    return cleaner_inst


_cache_lock = threading.RLock()
_PROJECT_CACHE: dict[tuple[str, str], dict] = {}
_MAX_PROJECT_CACHE = 4
_BASE_IMAGE_CACHE: dict[tuple[str, int, int], Image.Image] = {}
_MAX_BASE_IMAGE_CACHE = 4
_CLEAN_COMPOSITE_CACHE: dict[tuple, Image.Image] = {}
_MAX_CLEAN_COMPOSITE_CACHE = 4
_IMAGE_BYTES_CACHE: dict[tuple, tuple[bytes, str]] = {}
_MAX_IMAGE_BYTES_CACHE = 8
_INTERIOR_REGION_CACHE: dict[tuple, tuple] = {}
_MAX_INTERIOR_REGION_CACHE = 128
_INITIALIZED_SQLITE_DBS: set[str] = set()
_THAI_WARMUP_STARTED = False


def _ensure_thai_warmup():
    global _THAI_WARMUP_STARTED
    if _THAI_WARMUP_STARTED:
        return
    _THAI_WARMUP_STARTED = True
    t = threading.Timer(0.6, warmup_thai_tokenizer)
    t.daemon = True
    t.name = 'pythainlp-warmup'
    t.start()


def _fast_copy_dict(d):
    if not isinstance(d, dict) or not d:
        return {} if isinstance(d, dict) else d
    out = {}
    for k, v in d.items():
        if isinstance(v, list):
            if v and isinstance(v[0], (dict, list)):
                out[k] = [dict(x) if isinstance(x, dict) else (list(x) if isinstance(x, list) else x) for x in v]
            else:
                out[k] = list(v)
        elif isinstance(v, dict):
            out[k] = _fast_copy_dict(v)
        else:
            out[k] = v
    return out


def _clone_bubble(b):
    b_copy = copy.copy(b)
    b_copy.box = list(b.box) if b.box else []
    b_copy.lines = [copy.copy(ln) if not isinstance(ln, dict) else dict(ln) for ln in b.lines] if b.lines else []
    b_copy.candidates = list(b.candidates) if b.candidates else []
    b_copy.text_layer = _fast_copy_dict(b.text_layer) if b.text_layer else {}
    b_copy.quad = [list(pt) if isinstance(pt, (list, tuple)) else pt for pt in b.quad] if b.quad else []
    b_copy.text_offset = list(b.text_offset) if b.text_offset else []
    b_copy.visual_center = list(b.visual_center) if b.visual_center else []
    return b_copy


def _line_to_dict(ln):
    if isinstance(ln, dict):
        return ln
    return {
        'text': ln.text,
        'box': ln.box,
        'score': ln.score,
        'engine': ln.engine,
        'quad': ln.quad,
    }


def _bubble_to_dict(b):
    return {
        'box': b.box,
        'text': b.text,
        'translation': b.translation,
        'lines': [_line_to_dict(ln) for ln in b.lines] if b.lines else [],
        'score': b.score,
        'engine': b.engine,
        'candidates': b.candidates,
        'reviewed': b.reviewed,
        'id': b.id,
        'text_layer': b.text_layer,
        'quad': b.quad,
        'font_choice': b.font_choice,
        'custom_size': b.custom_size,
        'custom_width': b.custom_width,
        'text_offset': b.text_offset,
        'frame_type': b.frame_type,
        'custom_rotation': b.custom_rotation,
        'detector_class': b.detector_class,
        'frame_type_locked': b.frame_type_locked,
        'detected_frame_type': b.detected_frame_type,
        'manual_font': b.manual_font,
        'visual_center': b.visual_center,
        'ocr_conf': float(getattr(b, 'ocr_conf', 0.0) or 0.0),
        'ocr_low_conf': bool(getattr(b, 'ocr_low_conf', False)),
    }


def _page_to_dict(p):
    return {
        'path': p.path,
        'bubbles': [_bubble_to_dict(b) for b in p.bubbles] if p.bubbles else [],
        'error': p.error,
        'processed': p.processed,
        'id': p.id,
        'clean_patches': p.clean_patches,
        'clean_path': p.clean_path,
        'source_psd_path': p.source_psd_path,
        'inpaint_layer_name': p.inpaint_layer_name,
        'inpaint_base_hash': p.inpaint_base_hash,
        'image_overlays': p.image_overlays,
        'psd_crop_rect': p.psd_crop_rect,
    }


def _page_to_light_dict(p):
    """Lightweight page dict for projects.state (clean_patches stored separately in project_page_patches)."""
    return {
        'path': p.path,
        'bubbles': [_bubble_to_dict(b) for b in p.bubbles] if p.bubbles else [],
        'error': p.error,
        'processed': p.processed,
        'id': p.id,
        'clean_patches': [],
        'clean_path': p.clean_path,
        'source_psd_path': p.source_psd_path,
        'inpaint_layer_name': p.inpaint_layer_name,
        'inpaint_base_hash': p.inpaint_base_hash,
        'image_overlays': p.image_overlays,
        'psd_crop_rect': p.psd_crop_rect,
    }


def _db_file_sig():
    db_path = ROOT / 'projects.sqlite3'
    wal_path = ROOT / 'projects.sqlite3-wal'
    try:
        st = os.stat(db_path)
        s1 = (st.st_mtime_ns, st.st_size)
    except OSError:
        s1 = (0, 0)
    try:
        st2 = os.stat(wal_path)
        s2 = (st2.st_mtime_ns, st2.st_size)
    except OSError:
        s2 = (0, 0)
    return (s1, s2)


def _file_sig(path_str: str):
    if not path_str:
        return ('', 0, 0)
    try:
        abs_p = os.path.abspath(path_str)
        st = os.stat(abs_p)
        return (os.path.normcase(abs_p), st.st_mtime_ns, st.st_size)
    except OSError:
        return (str(path_str), 0, 0)


def _clone_single_page(p):
    p_copy = copy.copy(p)
    p_copy.bubbles = [_clone_bubble(b) for b in p.bubbles]
    p_copy.clean_patches = [dict(pt) for pt in p.clean_patches]
    p_copy.image_overlays = [dict(ov) for ov in (getattr(p, 'image_overlays', None) or [])]
    p_copy.psd_crop_rect = list(p.psd_crop_rect) if getattr(p, 'psd_crop_rect', None) else []
    return p_copy


def _clone_pages(pages):
    return [_clone_single_page(p) for p in pages]


def _clone_masks(masks):
    out = {}
    for k, v in masks.items():
        if isinstance(v, dict):
            out[k] = dict(v)
        elif isinstance(v, list):
            out[k] = [dict(x) if isinstance(x, dict) else x for x in v]
        else:
            out[k] = v
    return out


def _project_cache_get(key: str):
    ck = (os.path.normcase(os.path.abspath(str(ROOT))), str(key))
    sig = _db_file_sig()
    with _cache_lock:
        ent = _PROJECT_CACHE.get(ck)
        if ent is not None and ent['sig'] == sig:
            # Refresh LRU order
            _PROJECT_CACHE[ck] = _PROJECT_CACHE.pop(ck)
            return ent
    return None


def _project_cache_put(
    key: str,
    name: str,
    json_path: str,
    font_preset: str,
    pages,
    masks,
    page_jsons=None,
    dirty_page_idx=None,
    prev_cached=None,
    *,
    dirty_masks=True,
    dirty_patches=True,
    storage_v=2,
):
    ck = (os.path.normcase(os.path.abspath(str(ROOT))), str(key))
    sig = _db_file_sig()
    if (
        dirty_page_idx is not None
        and prev_cached is not None
        and len(prev_cached.get('pages') or ()) == len(pages)
        and 0 <= dirty_page_idx < len(pages)
    ):
        cached_pages = list(prev_cached['pages'])
        cloned_pg = _clone_single_page(pages[dirty_page_idx])
        if not dirty_patches:
            cloned_pg.clean_patches = prev_cached['pages'][dirty_page_idx].clean_patches
        cached_pages[dirty_page_idx] = cloned_pg
    else:
        cached_pages = _clone_pages(pages)
    cached_masks = (
        prev_cached['masks']
        if (not dirty_masks and prev_cached is not None and 'masks' in prev_cached)
        else _clone_masks(masks)
    )
    ent = dict(
        sig=sig,
        name=name,
        json_path=json_path,
        font_preset=font_preset,
        pages=cached_pages,
        masks=cached_masks,
        page_jsons=list(page_jsons) if page_jsons is not None else None,
        storage_v=int(storage_v),
    )
    with _cache_lock:
        _PROJECT_CACHE.pop(ck, None)
        _PROJECT_CACHE[ck] = ent
        while len(_PROJECT_CACHE) > _MAX_PROJECT_CACHE:
            _PROJECT_CACHE.pop(next(iter(_PROJECT_CACHE)))


def store():
    db_path = ROOT / 'projects.sqlite3'
    db_key = os.path.normcase(os.path.abspath(str(db_path)))
    is_init = (db_key in _INITIALIZED_SQLITE_DBS) and db_path.is_file()
    if not is_init:
        ROOT.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(db_path, timeout=15.0)
    try:
        db.execute('PRAGMA synchronous=NORMAL')
        if not is_init:
            db.execute('PRAGMA journal_mode=WAL')
    except sqlite3.DatabaseError:
        pass
    if not is_init:
        db.execute('CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,name TEXT,state TEXT,updated_at REAL DEFAULT 0,masks_json TEXT DEFAULT NULL)')
        db.execute(
            'CREATE TABLE IF NOT EXISTS project_masks('
            'project_id TEXT PRIMARY KEY, masks_json TEXT NOT NULL)'
        )
        db.execute(
            'CREATE TABLE IF NOT EXISTS project_page_patches('
            'project_id TEXT NOT NULL, page_idx INTEGER NOT NULL, patches_json TEXT NOT NULL, '
            'PRIMARY KEY(project_id, page_idx))'
        )
        try:
            cols = {r[1] for r in db.execute('PRAGMA table_info(projects)').fetchall()}
            if 'updated_at' not in cols:
                db.execute('ALTER TABLE projects ADD COLUMN updated_at REAL DEFAULT 0')
            if 'masks_json' not in cols:
                db.execute('ALTER TABLE projects ADD COLUMN masks_json TEXT DEFAULT NULL')
        except sqlite3.DatabaseError:
            pass
        _INITIALIZED_SQLITE_DBS.add(db_key)
    return db


def _load_full_record(key: str):
    ent = _project_cache_get(key)
    if ent is not None:
        return ent
    with closing(store()) as db:
        row = db.execute('SELECT name, state, masks_json FROM projects WHERE id=?', (key,)).fetchone()
        if not row:
            raise HTTPException(404, 'ไม่พบโปรเจกต์')
        name = row[0] or 'manhwa'
        data = json.loads(row[1])
        storage_v = int(data.get('storage_v') or 1)
        patch_rows = {}
        raw_masks_json = row[2]
        if storage_v >= 2:
            for pidx, pjson in db.execute(
                'SELECT page_idx, patches_json FROM project_page_patches WHERE project_id=?', (key,)
            ).fetchall():
                try:
                    patch_rows[int(pidx)] = json.loads(pjson) if pjson else []
                except Exception:
                    patch_rows[int(pidx)] = []
            mrow = db.execute('SELECT masks_json FROM project_masks WHERE project_id=?', (key,)).fetchone()
            if mrow is not None and mrow[0] is not None:
                raw_masks_json = mrow[0]
    pages = []
    for idx_pg, record in enumerate(data['pages']):
        record['bubbles'] = [core.Bubble(**b) for b in record['bubbles']]
        if storage_v >= 2 and idx_pg in patch_rows:
            record['clean_patches'] = patch_rows[idx_pg]
        raw_ovs = record.get('image_overlays') or []
        norm_ovs = []
        for raw_ov in raw_ovs:
            nv = core.normalize_image_overlay(raw_ov)
            if nv:
                norm_ovs.append(nv)
        record['image_overlays'] = norm_ovs
        raw_crop = record.get('psd_crop_rect')
        if isinstance(raw_crop, list) and len(raw_crop) == 4:
            try:
                cx1, cy1, cx2, cy2 = [int(round(float(v))) for v in raw_crop]
                record['psd_crop_rect'] = [cx1, cy1, cx2, cy2] if (cx2 > cx1 and cy2 > cy1 and (cx2 - cx1) <= 30000 and (cy2 - cy1) <= 30000) else []
            except (TypeError, ValueError):
                record['psd_crop_rect'] = []
        else:
            record['psd_crop_rect'] = []
        pages.append(core.Page(**record))
    if storage_v >= 2 and raw_masks_json is not None:
        masks = json.loads(raw_masks_json) if raw_masks_json else {}
    else:
        masks = data.get('masks') or {}
    jpath = str(data.get('json_path') or '')
    fpreset = str(data.get('font_preset') or '').strip()
    _project_cache_put(key, name, jpath, fpreset, pages, masks, storage_v=storage_v)
    return _project_cache_get(key) or dict(
        sig=_db_file_sig(), name=name, json_path=jpath, font_preset=fpreset, pages=pages, masks=masks, storage_v=storage_v
    )


def load(key):
    ent = _load_full_record(key)
    return _clone_pages(ent['pages']), _clone_masks(ent['masks'])


def project_name(key):
    ent = _project_cache_get(key)
    if ent is not None and ent.get('name'):
        return ent['name']
    with closing(store()) as db:
        row = db.execute('SELECT name FROM projects WHERE id=?', (key,)).fetchone()
    return row[0] if row and row[0] else 'manhwa'


def project_json_path(key):
    ent = _project_cache_get(key)
    if ent is not None:
        return str(ent.get('json_path') or '')
    try:
        return str(_load_full_record(key).get('json_path') or '')
    except Exception:
        return ''


def default_preset_name():
    presets = load_font_presets()
    return '1. มังฮวาเกาหลี' if '1. มังฮวาเกาหลี' in presets else next(iter(presets))


def project_font_preset(key):
    ent = _project_cache_get(key)
    val = ''
    if ent is not None:
        val = str(ent.get('font_preset') or '').strip()
    else:
        try:
            val = str(_load_full_record(key).get('font_preset') or '').strip()
        except Exception:
            val = ''
    if val and val in load_font_presets():
        return val
    return default_preset_name()


def _preset_font_choice_fast(preset_name, frame_type='normal'):
    """Fast font choice lookup for a preset without triggering a cold fontTools catalog scan."""
    presets = load_font_presets()
    mapping = presets.get(preset_name) or presets.get('1. มังฮวาเกาหลี') or DEFAULT_FONT_PRESETS['1. มังฮวาเกาหลี']
    ftype = frame_type or 'normal'
    avail = set(all_font_choices())
    for raw in (mapping.get(ftype, FONT_NAME), mapping.get('normal', FONT_NAME), FONT_NAME):
        cand = normalize_font_choice(raw)
        if cand in avail:
            return cand
    return FONT_NAME


def resolve_preset_font(preset_name, frame_type='normal'):
    """Resolve installed (font_choice, postscript) for a given frame_type in the active font profile."""
    presets = load_font_presets()
    mapping = presets.get(preset_name) or presets.get('1. มังฮวาเกาหลี') or DEFAULT_FONT_PRESETS['1. มังฮวาเกาหลี']
    ftype = frame_type or 'normal'
    candidates = [
        normalize_font_choice(mapping.get(ftype, FONT_NAME)),
        normalize_font_choice(mapping.get('normal', FONT_NAME)),
        FONT_NAME,
    ]
    for cand in candidates:
        try:
            info = resolve_font(cand)
            return info.choice, info.postscript
        except Exception:
            continue
    info = resolve_font(FONT_NAME)
    return info.choice, info.postscript


def save(
    key,
    name,
    pages,
    masks,
    json_path=None,
    font_preset=None,
    dirty_page_idx=None,
    *,
    dirty_masks=True,
    dirty_patches=True,
):
    cached = _project_cache_get(key)
    if json_path is None:
        json_path = cached['json_path'] if cached is not None else project_json_path(key)
    if font_preset is None:
        font_preset = (cached['font_preset'] if (cached is not None and cached.get('font_preset')) else project_font_preset(key))
    eff_name = name or (cached['name'] if cached is not None else '')
    eff_preset = str(font_preset or default_preset_name())
    has_v2_cache = (
        cached is not None
        and int(cached.get('storage_v') or 1) >= 2
        and len(cached.get('pages') or ()) == len(pages)
    )
    eff_dirty_masks = True if not has_v2_cache else bool(dirty_masks)
    eff_dirty_patches = True if not has_v2_cache else bool(dirty_patches)
    cached_pjs = cached.get('page_jsons') if has_v2_cache else None
    if (
        dirty_page_idx is not None
        and cached_pjs is not None
        and len(cached_pjs) == len(pages)
        and 0 <= dirty_page_idx < len(pages)
    ):
        page_jsons = list(cached_pjs)
        page_jsons[dirty_page_idx] = json.dumps(_page_to_light_dict(pages[dirty_page_idx]), ensure_ascii=False, separators=(',', ':'))
    else:
        page_jsons = [json.dumps(_page_to_light_dict(p), ensure_ascii=False, separators=(',', ':')) for p in pages]
    jpath_json = json.dumps(str(json_path or ''), ensure_ascii=False)
    preset_json = json.dumps(eff_preset, ensure_ascii=False)
    state = '{"storage_v":2,"pages":[' + ','.join(page_jsons) + '],"masks":{},"json_path":' + jpath_json + ',"font_preset":' + preset_json + '}'
    masks_json = json.dumps(masks, ensure_ascii=False, separators=(',', ':')) if eff_dirty_masks else None
    ts = float(now_ts())
    with closing(store()) as db, db:
        db.execute(
            'INSERT INTO projects(id,name,state,updated_at,masks_json) VALUES (?,?,?,?,NULL) '
            'ON CONFLICT(id) DO UPDATE SET state=excluded.state, updated_at=excluded.updated_at, masks_json=NULL',
            (key, name, state, ts),
        )
        if eff_dirty_masks:
            db.execute(
                'INSERT INTO project_masks(project_id,masks_json) VALUES (?,?) '
                'ON CONFLICT(project_id) DO UPDATE SET masks_json=excluded.masks_json',
                (key, masks_json),
            )
        if eff_dirty_patches:
            if dirty_page_idx is not None and has_v2_cache and 0 <= dirty_page_idx < len(pages):
                pj = json.dumps(pages[dirty_page_idx].clean_patches, ensure_ascii=False, separators=(',', ':'))
                db.execute(
                    'INSERT INTO project_page_patches(project_id,page_idx,patches_json) VALUES (?,?,?) '
                    'ON CONFLICT(project_id,page_idx) DO UPDATE SET patches_json=excluded.patches_json',
                    (key, dirty_page_idx, pj),
                )
            else:
                for idx_pg, pg in enumerate(pages):
                    pj = json.dumps(pg.clean_patches, ensure_ascii=False, separators=(',', ':'))
                    db.execute(
                        'INSERT INTO project_page_patches(project_id,page_idx,patches_json) VALUES (?,?,?) '
                        'ON CONFLICT(project_id,page_idx) DO UPDATE SET patches_json=excluded.patches_json',
                        (key, idx_pg, pj),
                    )
                db.execute('DELETE FROM project_page_patches WHERE project_id=? AND page_idx>=?', (key, len(pages)))
        if not eff_name:
            row = db.execute('SELECT name FROM projects WHERE id=?', (key,)).fetchone()
            eff_name = row[0] if row and row[0] else 'manhwa'
    _project_cache_put(
        key,
        eff_name,
        str(json_path or ''),
        eff_preset,
        pages,
        masks,
        page_jsons=page_jsons,
        dirty_page_idx=dirty_page_idx,
        prev_cached=cached,
        dirty_masks=eff_dirty_masks,
        dirty_patches=eff_dirty_patches,
        storage_v=2,
    )


def _load_json_project_file(json_file: Path):
    data = json.loads(json_file.read_text(encoding='utf-8-sig'))
    if not isinstance(data, dict) or data.get('format') != 'manhwa-ocr-project' or not isinstance(data.get('pages'), list):
        raise ValueError('ไฟล์ .json นี้ไม่ใช่โปรเจกต์ Manhwa OCR Editor ที่ถูกต้อง')
    pages, drafts, missing = core.read_project_pages(data, json_file)
    if missing:
        raise ValueError(f'ไม่พบไฟล์ภาพต้นฉบับในโปรเจกต์ .json: {missing[0].path}')
    masks = {}
    raw_studio_masks = data.get('studio_masks')
    if isinstance(raw_studio_masks, dict):
        masks.update(raw_studio_masks)
    for (_, bid), reg in drafts.items():
        if bid not in masks:
            masks[bid] = encode_region(reg)
    title = str(data.get('name') or json_file.name)
    preset = str(data.get('font_preset') or '').strip()
    if not preset or preset not in load_font_presets():
        preset = default_preset_name()
    return pages, masks, title, preset


def _write_json_project_file(dest: Path, pages, masks, title, font_preset=None):
    dest = Path(dest)
    if dest.suffix.lower() != '.json':
        dest = dest.with_suffix('.json')
    dest.parent.mkdir(parents=True, exist_ok=True)
    records = []
    for p in pages:
        rec = _page_to_dict(p)
        rec['clean_drafts'] = {
            b.id: masks[b.id]
            for b in p.bubbles
            if b.id in masks and isinstance(masks[b.id], dict) and 'image' in masks[b.id]
        }
        rec['path'] = os.path.abspath(p.path)
        if getattr(p, 'clean_path', ''):
            rec['clean_path'] = os.path.abspath(p.clean_path)
        if getattr(p, 'source_psd_path', ''):
            rec['source_psd_path'] = os.path.abspath(p.source_psd_path)
        norm_ovs = []
        for raw_ov in (getattr(p, 'image_overlays', None) or []):
            nv = core.normalize_image_overlay(raw_ov)
            if nv:
                norm_ovs.append(nv)
        rec['image_overlays'] = norm_ovs
        records.append(rec)
    payload = {
        'format': 'manhwa-ocr-project',
        'version': 5,
        'studio_version': '5.0',
        'name': title,
        'font_preset': str(font_preset or default_preset_name()),
        'pages': records,
        'studio_masks': masks,
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(',', ':'))
    tmp = dest.with_name(dest.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        tmp.write_text(raw, encoding='utf-8')
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    return dest.resolve()


def _load_cached_pil_image_ro(path_str: str) -> Image.Image:
    sig = _file_sig(path_str)
    with _cache_lock:
        hit = _BASE_IMAGE_CACHE.get(sig)
        if hit is not None:
            _BASE_IMAGE_CACHE[sig] = _BASE_IMAGE_CACHE.pop(sig)
            return hit
    im = core.load_image(path_str)
    with _cache_lock:
        _BASE_IMAGE_CACHE.pop(sig, None)
        _BASE_IMAGE_CACHE[sig] = im
        while len(_BASE_IMAGE_CACHE) > _MAX_BASE_IMAGE_CACHE:
            _BASE_IMAGE_CACHE.pop(next(iter(_BASE_IMAGE_CACHE)))
    return im


def _load_cached_pil_image(path_str: str) -> Image.Image:
    return _load_cached_pil_image_ro(path_str).copy()


def _page_original_image_ro(page):
    return _load_cached_pil_image_ro(page.path)


def _page_original_image(page):
    return _load_cached_pil_image(page.path)


def _page_clean_base_image_ro(page):
    cpath = getattr(page, 'clean_path', '') or ''
    if cpath and os.path.isfile(cpath):
        return _load_cached_pil_image_ro(cpath)
    return _load_cached_pil_image_ro(page.path)


def _page_clean_base_image(page):
    return _page_clean_base_image_ro(page).copy()


def _page_clean_image_ro(page):
    if not page.clean_patches:
        return _page_clean_base_image_ro(page)
    sig = _page_image_state_sig(page, 'clean')
    with _cache_lock:
        hit = _CLEAN_COMPOSITE_CACHE.get(sig)
        if hit is not None:
            _CLEAN_COMPOSITE_CACHE[sig] = _CLEAN_COMPOSITE_CACHE.pop(sig)
            return hit
        # Incremental fast path: if the prefix patches[:-1] is cached, copy & paste ONLY the newly appended patch!
        prev_im = None
        if len(page.clean_patches) >= 1 and len(sig) == 3 and isinstance(sig[2], tuple) and len(sig[2]) >= 1:
            prev_sig = (sig[0], sig[1], sig[2][:-1])
            prev_hit = _CLEAN_COMPOSITE_CACHE.get(prev_sig)
            if prev_hit is not None:
                prev_im = prev_hit
    if prev_im is not None:
        im = compose_page(prev_im, [page.clean_patches[-1]])
    else:
        base = _page_clean_base_image_ro(page)
        im = compose_page(base, page.clean_patches)
    with _cache_lock:
        _CLEAN_COMPOSITE_CACHE.pop(sig, None)
        _CLEAN_COMPOSITE_CACHE[sig] = im
        while len(_CLEAN_COMPOSITE_CACHE) > _MAX_CLEAN_COMPOSITE_CACHE:
            _CLEAN_COMPOSITE_CACHE.pop(next(iter(_CLEAN_COMPOSITE_CACHE)))
    return im


def _page_clean_image(page):
    return _page_clean_image_ro(page).copy()


def _dirty_patch_payload(patch):
    if not isinstance(patch, dict):
        return None
    box = patch.get('box')
    png = patch.get('png') or ''
    if not (isinstance(box, (list, tuple)) and len(box) == 4 and png):
        return None
    return {'box': [int(v) for v in box], 'png': str(png), 'opaque': False}


def _dirty_region_patch_from_image(im: Image.Image, box):
    if not (isinstance(box, (list, tuple)) and len(box) == 4):
        return None
    x0 = max(0, min(im.width, int(box[0])))
    y0 = max(0, min(im.height, int(box[1])))
    x1 = max(0, min(im.width, int(box[2])))
    y1 = max(0, min(im.height, int(box[3])))
    if x1 <= x0 or y1 <= y0:
        return None
    crop = im.crop((x0, y0, x1, y1)).convert('RGB')
    buf = io.BytesIO()
    crop.save(buf, format='PNG', compress_level=1)
    return {
        'box': [x0, y0, x1, y1],
        'png': base64.b64encode(buf.getvalue()).decode('ascii'),
        'opaque': True,
    }


def _cached_interior_region(page, clean_im, b):
    try:
        sig = _page_image_state_sig(page, 'clean')
        ck = (sig, b.id, tuple(int(round(float(v))) for v in b.box), str(getattr(b, 'engine', '') or ''))
    except Exception:
        return None
    with _cache_lock:
        hit = _INTERIOR_REGION_CACHE.get(ck)
        if hit is not None:
            _INTERIOR_REGION_CACHE[ck] = _INTERIOR_REGION_CACHE.pop(ck)
            return (list(hit[0]), hit[1].copy(), hit[2])
    reg = _bubble_interior_region(clean_im, b, page.bubbles)
    with _cache_lock:
        _INTERIOR_REGION_CACHE.pop(ck, None)
        _INTERIOR_REGION_CACHE[ck] = (list(reg[0]), reg[1].copy(), reg[2])
        while len(_INTERIOR_REGION_CACHE) > _MAX_INTERIOR_REGION_CACHE:
            _INTERIOR_REGION_CACHE.pop(next(iter(_INTERIOR_REGION_CACHE)))
    return reg


def _page_image_state_sig(page, view: str):
    if view == 'original':
        return ('original', _file_sig(page.path))
    cpath = getattr(page, 'clean_path', '') or ''
    base_sig = _file_sig(cpath) if (cpath and Path(cpath).is_file()) else _file_sig(page.path)
    patch_sig = tuple(
        (
            pt.get('bubble_id', ''),
            pt.get('patch_id', ''),
            tuple(pt.get('box') or ()),
            len(pt.get('png') or pt.get('image') or ''),
            (pt.get('png') or pt.get('image') or '')[:24],
            (pt.get('png') or pt.get('image') or '')[-24:],
        )
        for pt in (page.clean_patches or ())
    )
    return ('clean', base_sig, patch_sig)


def _has_clean_image(page):
    cpath = getattr(page, 'clean_path', '') or ''
    return bool(page.clean_patches or (cpath and Path(cpath).is_file()))


def _has_separate_original(page) -> bool:
    """Return True if the page has a clean/inpaint layer distinct from its Original Image."""
    orig_raw = str(getattr(page, 'path', '') or '').strip()
    if not orig_raw or not Path(orig_raw).is_file():
        return False
    if getattr(page, 'clean_patches', None):
        return True
    clean_raw = str(getattr(page, 'clean_path', '') or '').strip()
    if not clean_raw or not Path(clean_raw).is_file():
        return False
    try:
        if Path(clean_raw).resolve() == Path(orig_raw).resolve():
            return False
    except OSError:
        pass
    if str(getattr(page, 'source_psd_path', '') or '').strip() and not str(getattr(page, 'inpaint_layer_name', '') or '').strip():
        try:
            if _file_sig(orig_raw)[1] == _file_sig(clean_raw)[1]:
                if _clean_file_sha256(orig_raw) == _clean_file_sha256(clean_raw):
                    return False
        except OSError:
            pass
    return True


_VISUAL_CENTER_CACHE = {}
_MAX_VISUAL_CENTER_CACHE = 2048
_VISUAL_CENTER_BG_INFLIGHT: set[tuple] = set()
_IMAGE_SIZE_CACHE: dict[tuple, tuple[int, int]] = {}
_MAX_IMAGE_SIZE_CACHE = 512


class _SizeOnlyImage:
    __slots__ = ('width', 'height', 'size')

    def __init__(self, width: int, height: int):
        self.width = int(width)
        self.height = int(height)
        self.size = (self.width, self.height)


def _page_image_size(page) -> tuple[int, int]:
    sig = _file_sig(page.path)
    with _cache_lock:
        hit = _IMAGE_SIZE_CACHE.get(sig)
        if hit is not None:
            return hit
    with Image.open(page.path) as im:
        size = (int(im.width), int(im.height))
    with _cache_lock:
        _IMAGE_SIZE_CACHE[sig] = size
        while len(_IMAGE_SIZE_CACHE) > _MAX_IMAGE_SIZE_CACHE:
            _IMAGE_SIZE_CACHE.pop(next(iter(_IMAGE_SIZE_CACHE)))
    return size


def _valid_visual_center(vc):
    return (
        isinstance(vc, (list, tuple))
        and len(vc) == 2
        and all(isinstance(v, (int, float)) and math.isfinite(v) for v in vc)
    )


def _valid_visual_center_for_box(vc, box):
    if not _valid_visual_center(vc):
        return False
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        return True
    try:
        vals = [float(v) for v in box]
    except (TypeError, ValueError):
        return True
    if not all(math.isfinite(v) for v in vals):
        return True
    bx0, bx1 = sorted((vals[0], vals[2]))
    by0, by1 = sorted((vals[1], vals[3]))
    bw, bh = bx1 - bx0, by1 - by0
    if bw <= 0 or bh <= 0:
        return False
    cx, cy = float(vc[0]), float(vc[1])
    if not (bx0 <= cx <= bx1 and by0 <= cy <= by1):
        return False
    geo_cx, geo_cy = (bx0 + bx1) * 0.5, (by0 + by1) * 0.5
    if abs(cx - geo_cx) > bw * 0.35 + 0.5 or abs(cy - geo_cy) > bh * 0.35 + 0.5:
        return False
    return True


def _normalize_box_4(raw):
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        return None
    try:
        vals = [float(v) for v in raw]
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in vals):
        return None
    x0, x1 = sorted((vals[0], vals[2]))
    y0, y1 = sorted((vals[1], vals[3]))
    if x1 <= x0 or y1 <= y0:
        return None
    return [x0, y0, x1, y1]


def _normalize_summary_text_layer(b, norm_box, width: int, height: int):
    tl = b.text_layer
    if not isinstance(tl, dict) or not tl:
        return tl
    tbox = _normalize_box_4(tl.get('box'))
    if tbox is None:
        return tl
    ed_box = _normalize_box_4(tl.get('editor_box'))
    bb_box = _normalize_box_4(tl.get('bubble_box'))
    tl_vc = tl.get('visual_center')
    bad_vc = (tl_vc is not None) and (not _valid_visual_center_for_box(tl_vc, norm_box))
    need_copy = (
        ed_box is None
        or bb_box is None
        or bad_vc
        or tl.get('box') != tbox
    )
    if not need_copy:
        return tl
    out = dict(tl)
    out['box'] = tbox
    if bb_box is None:
        out['bubble_box'] = list(norm_box)
    if ed_box is None:
        out['editor_box'] = _default_editor_box(b, out, _SizeOnlyImage(width, height))
    if bad_vc:
        out.pop('visual_center', None)
    return out


def _vc_cache_key(img_sig, b):
    return (
        img_sig,
        b.id,
        tuple(round(float(v), 2) for v in b.box),
        str(getattr(b, 'frame_type', '') or ''),
    )


def _cached_bubble_visual_center(page, b, img_sig=None):
    """Read-only lookup of a bubble's cached visual_center (< 0.01 ms, never loads images)."""
    vc = getattr(b, 'visual_center', None)
    if _valid_visual_center_for_box(vc, getattr(b, 'box', None)):
        return [round(float(vc[0]), 2), round(float(vc[1]), 2)]
    if img_sig is not None:
        ck = _vc_cache_key(img_sig, b)
        with _cache_lock:
            hit = _VISUAL_CENTER_CACHE.get(ck)
        if hit is not None and _valid_visual_center_for_box(hit, getattr(b, 'box', None)):
            return list(hit)
    return None


def _compute_page_visual_centers(page, bubble_ids=None, clean_img=None, *, force=False, use_segmenter=False):
    """Compute visual_center for selected (or missing) bubbles on `page` using ROI + cache.

    Never called inside `summary(page)`. Intended for on-demand requests (`Shift+C`,
    `[จัดฟอนต์ตามโปรไฟล์]`) or non-blocking background precomputation.
    """
    bubbles = getattr(page, 'bubbles', None) or []
    if not bubbles:
        return {}
    id_filter = set(bubble_ids) if bubble_ids is not None else None
    targets = [b for b in bubbles if id_filter is None or b.id in id_filter]
    if not targets:
        return {}
    try:
        img_sig = _page_image_state_sig(page, 'clean') if (getattr(page, 'path', '') and Path(page.path).is_file()) else None
    except Exception:
        img_sig = None

    results = {}
    to_compute = []
    if not force:
        with _cache_lock:
            for b in targets:
                ck = _vc_cache_key(img_sig, b)
                hit = _VISUAL_CENTER_CACHE.get(ck) if img_sig is not None else None
                if hit is not None and _valid_visual_center_for_box(hit, b.box):
                    val = list(hit)
                    b.visual_center = val
                    results[b.id] = val
                elif _valid_visual_center_for_box(getattr(b, 'visual_center', None), b.box) and id_filter is None:
                    val = [round(float(b.visual_center[0]), 2), round(float(b.visual_center[1]), 2)]
                    results[b.id] = val
                else:
                    to_compute.append((b, ck))
    else:
        to_compute = [(b, _vc_cache_key(img_sig, b)) for b in targets]

    if not to_compute:
        return results

    img = clean_img
    if img is None and img_sig is not None:
        try:
            img = _page_clean_image(page)
        except Exception:
            img = None
    for b, ck in to_compute:
        if img is not None:
            try:
                vc = compute_bubble_visual_center(
                    img, b, page_bubbles=bubbles, use_segmenter=use_segmenter
                )
            except Exception:
                vc = [round((float(b.box[0]) + float(b.box[2])) * 0.5, 2),
                      round((float(b.box[1]) + float(b.box[3])) * 0.5, 2)]
        else:
            vc = [round((float(b.box[0]) + float(b.box[2])) * 0.5, 2),
                  round((float(b.box[1]) + float(b.box[3])) * 0.5, 2)]
        val = [round(float(vc[0]), 2), round(float(vc[1]), 2)]
        b.visual_center = val
        results[b.id] = val
        if img_sig is not None:
            with _cache_lock:
                _VISUAL_CENTER_CACHE[ck] = tuple(val)
                while len(_VISUAL_CENTER_CACHE) > _MAX_VISUAL_CENTER_CACHE:
                    _VISUAL_CENTER_CACHE.pop(next(iter(_VISUAL_CENTER_CACHE)))
    return results


def _sync_cached_visual_centers_to_project(key: str, n: int, computed: dict, ref_boxes: dict):
    """Best-effort update of in-memory _PROJECT_CACHE bubble visual_centers without touching global lock or disk."""
    if not computed:
        return
    ck = (os.path.normcase(os.path.abspath(str(ROOT))), str(key))
    with _cache_lock:
        ent = _PROJECT_CACHE.get(ck)
        if ent is None:
            return
        pages = ent.get('pages') or []
        if not (0 <= n < len(pages)):
            return
        changed = False
        for b in pages[n].bubbles:
            vc = computed.get(b.id)
            if vc is not None and tuple(round(float(v), 2) for v in b.box) == ref_boxes.get(b.id):
                b.visual_center = list(vc)
                changed = True
        if changed and ent.get('page_jsons') is not None and n < len(ent['page_jsons']):
            use_light = int(ent.get('storage_v') or 1) >= 2
            ent['page_jsons'][n] = json.dumps(
                _page_to_light_dict(pages[n]) if use_light else _page_to_dict(pages[n]),
                ensure_ascii=False,
                separators=(',', ':'),
            )


def _schedule_page_visual_centers_bg(key: str, n: int):
    """Launch a non-blocking daemon thread to warm visual_centers for page `n` once per clean-image sig."""
    try:
        pages, _ = load(key)
        if not (0 <= n < len(pages)):
            return False
        p = pages[n]
        if not p.bubbles:
            return False
        if all(_valid_visual_center(getattr(b, 'visual_center', None)) for b in p.bubbles):
            return False
        img_sig = _page_image_state_sig(p, 'clean') if (getattr(p, 'path', '') and Path(p.path).is_file()) else None
        job_key = (str(ROOT.resolve()), str(key), int(n), img_sig)
        with _cache_lock:
            if job_key in _VISUAL_CENTER_BG_INFLIGHT:
                return False
            _VISUAL_CENTER_BG_INFLIGHT.add(job_key)
    except Exception:
        return False

    def _worker():
        try:
            ref_boxes = {b.id: tuple(round(float(v), 2) for v in b.box) for b in p.bubbles}
            computed = _compute_page_visual_centers(p, use_segmenter=False)
            _sync_cached_visual_centers_to_project(key, n, computed, ref_boxes)
        except Exception:
            pass
        finally:
            with _cache_lock:
                _VISUAL_CENTER_BG_INFLIGHT.discard(job_key)

    threading.Thread(target=_worker, name=f'vc-bg-{key}-{n}', daemon=True).start()
    return True


def _ensure_page_visual_centers(page, clean_img=None, *, force=False, use_segmenter=False):
    """Explicitly compute missing visual_centers for a page (never called by `summary(page)`)."""
    return bool(_compute_page_visual_centers(page, clean_img=clean_img, force=force, use_segmenter=use_segmenter))


def summary(page):
    width, height = _page_image_size(page)
    bubbles = page.bubbles or []
    clean_sig = None
    if bubbles and _VISUAL_CENTER_CACHE:
        if any(not _valid_visual_center(getattr(b, 'visual_center', None)) for b in bubbles):
            try:
                if getattr(page, 'path', '') and Path(page.path).is_file():
                    clean_sig = _page_image_state_sig(page, 'clean')
            except Exception:
                clean_sig = None
    src_psd = str(getattr(page, 'source_psd_path', '') or '')
    return dict(
        id=page.id,
        name=Path(src_psd).name if src_psd else Path(page.path).name,
        width=width,
        height=height,
        clean=_has_clean_image(page),
        has_original_restore=_has_separate_original(page),
        source_psd=bool(src_psd),
        psd_crop_rect=list(getattr(page, 'psd_crop_rect', None) or []),
        inpaint_layer_name=str(getattr(page, 'inpaint_layer_name', '') or ''),
        cleaned_ids=[pt.get('bubble_id') for pt in page.clean_patches if pt.get('bubble_id')],
        image_overlays=[
            {
                k: v
                for k, v in ov.items()
                if k in ('id', 'name', 'x', 'y', 'width', 'height', 'rotation', 'opacity', 'visible', 'asset_id', 'natural_width', 'natural_height')
            }
            for ov in (getattr(page, 'image_overlays', None) or [])
            if isinstance(ov, dict)
        ],
        bubbles=[
            {
                'id': b.id,
                'box': (_nb := (_normalize_box_4(b.box) or list(b.box))),
                'text': b.text,
                'translation': b.translation,
                'score': b.score,
                'frame_type': b.frame_type,
                'text_layer': _normalize_summary_text_layer(b, _nb, width, height),
                'font_choice': b.font_choice,
                'custom_rotation': b.custom_rotation,
                'ocr_conf': float(getattr(b, 'ocr_conf', 0.0) or 0.0),
                'ocr_low_conf': bool(getattr(b, 'ocr_low_conf', False)),
                'visual_center': _cached_bubble_visual_center(page, b, img_sig=clean_sig),
            }
            for b in bubbles
        ],
    )


@app.exception_handler(TranslationFormatError)
async def _handle_translation_format_error(request: Request, exc: TranslationFormatError):
    return JSONResponse({'detail': str(exc)}, status_code=400)


@app.exception_handler(ValueError)
async def _handle_value_error(request: Request, exc: ValueError):
    return JSONResponse({'detail': str(exc)}, status_code=400)


@app.middleware('http')
async def local_only(request: Request, call_next):
    host = request.url.hostname
    if host not in ('127.0.0.1', 'localhost', 'testserver') or (
        request.method not in ('GET', 'HEAD') and request.headers.get('x-studio') != 'editor'
    ):
        return Response(status_code=403)
    try:
        return await call_next(request)
    except (TranslationFormatError, ValueError) as exc:
        return JSONResponse({'detail': str(exc)}, status_code=400)
    except (RuntimeError, OSError) as exc:
        traceback.print_exc()
        return JSONResponse({'detail': str(exc)}, status_code=400)
    except Exception as exc:
        traceback.print_exc()
        return JSONResponse({'detail': f'เกิดข้อผิดพลาดในเซิร์ฟเวอร์: {exc}'}, status_code=500)


@app.get('/api/runtime')
def runtime_info():
    return dict(desktop=bool(main_window is not None))


@app.get('/api/projects')
def projects():
    with closing(store()) as db:
        return list(db.execute('SELECT id,name FROM projects ORDER BY rowid DESC'))


@app.post('/api/projects')
def create(files: list[UploadFile] = File(...)):
    key = uuid.uuid4().hex
    folder = ROOT / key
    folder.mkdir(parents=True)
    pages = []
    masks = {}
    title = Path(files[0].filename or 'page.png').name
    preset = default_preset_name()
    try:
        for idx, item in enumerate(files):
            dest = folder / str(idx) / Path(item.filename or 'page.png').name
            dest.parent.mkdir()
            with dest.open('xb') as stream:
                shutil.copyfileobj(item.file, stream)
            ext = dest.suffix.lower()
            if ext == '.mtp':
                imported, _, _ = core.read_mtp(dest, cancel, lambda _: None)
                pages.extend(imported)
                try:
                    mtp_meta = json.loads(dest.read_text(encoding='utf-8-sig'))
                    p_saved = str((mtp_meta.get('appSettings') or {}).get('studioFontPreset') or '').strip()
                    if p_saved and p_saved in load_font_presets():
                        preset = p_saved
                except Exception:
                    pass
            elif ext == '.json':
                j_pages, j_masks, j_title, j_preset = _load_json_project_file(dest)
                pages.extend(j_pages)
                masks.update(j_masks)
                if idx == 0:
                    title = j_title
                    preset = j_preset
            elif ext == '.psd':
                try:
                    pages.append(psd_import.import_psd_file(dest, dest.parent / 'psd_assets'))
                except Exception as exc:
                    traceback.print_exc()
                    raise RuntimeError(f'เปิดไฟล์ .psd ไม่สำเร็จ ({dest.name}): {exc}') from exc
            else:
                with Image.open(dest) as im:
                    im.verify()
                pages.append(core.Page(str(dest)))
        save(key, title, pages, masks, json_path='', font_preset=preset)
    except Exception:
        shutil.rmtree(folder)
        raise
    return key


@app.post('/api/open-json')
def open_json_project(d: dict | None = None):
    d = d or {}
    if d.get('path'):
        chosen = Path(d['path'])
    else:
        chosen = _pick_open_path([('Manhwa OCR Project', '*.json')], title='เปิดไฟล์โปรเจกต์ (.json)')
    if chosen is None:
        return dict(cancelled=True)
    chosen = chosen.resolve()
    if not chosen.is_file():
        raise ValueError(f'ไม่พบไฟล์: {chosen}')
    pages, masks, title, preset = _load_json_project_file(chosen)
    key = uuid.uuid4().hex
    save(key, title, pages, masks, json_path=str(chosen), font_preset=preset)
    return dict(cancelled=False, key=key, name=title, path=str(chosen), font_preset=preset)


@app.post('/api/open-psd')
def open_psd_project(d: dict | None = None):
    """Open one or multiple `.psd` files (or a folder of `.psd` files) read-only."""
    d = d or {}
    psd_files: list[Path] = []
    title = ''
    if d.get('paths'):
        raw_list = d['paths']
        if not isinstance(raw_list, list):
            raise ValueError('รายการไฟล์ .psd ไม่ถูกต้อง')
        for item in raw_list:
            p = Path(str(item)).resolve()
            if p.is_dir():
                psd_files.extend(psd_import.list_psd_files(p))
            elif p.is_file():
                psd_files.append(p)
            else:
                raise ValueError(f'ไม่พบไฟล์: {p}')
    elif d.get('path'):
        chosen = Path(str(d['path'])).resolve()
        if chosen.is_dir():
            psd_files = psd_import.list_psd_files(chosen)
            title = chosen.name
        elif chosen.is_file():
            psd_files = [chosen]
            title = chosen.name
        else:
            raise ValueError(f'ไม่พบไฟล์หรือโฟลเดอร์: {chosen}')
    else:
        if main_window is None and d.get('allow_browser_fallback'):
            return dict(cancelled=False, use_browser_picker=True)
        picked = _pick_open_paths([('Photoshop Document', '*.psd')], title='เปิดไฟล์ .psd (เลือกได้หลายหน้า)')
        if not picked:
            return dict(cancelled=True)
        psd_files = [p.resolve() for p in picked]
        psd_files.sort(key=lambda p: core.natural_sort_key(p.name))

    if not psd_files:
        raise ValueError('ไม่พบไฟล์ .psd ที่ต้องการเปิด')
    for p in psd_files:
        if p.suffix.lower() != '.psd':
            raise ValueError(f'ไฟล์ไม่ใช่ .psd: {p.name}')

    key = uuid.uuid4().hex
    folder = ROOT / key
    folder.mkdir(parents=True)
    preset = default_preset_name()
    if not title:
        title = psd_files[0].name if len(psd_files) == 1 else f'{psd_files[0].parent.name} ({len(psd_files)} หน้า PSD)'
    try:
        pages = []
        for idx, psd_file in enumerate(psd_files):
            try:
                pages.append(psd_import.import_psd_file(psd_file, folder / f'psd_{idx:03d}'))
            except Exception as exc:
                traceback.print_exc()
                raise RuntimeError(f'เปิดไฟล์ .psd ไม่สำเร็จ ({psd_file.name}): {exc}') from exc
        save(key, title, pages, {}, json_path='', font_preset=preset)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return dict(
        cancelled=False,
        key=key,
        name=title,
        paths=[str(p) for p in psd_files],
        count=len(pages),
        is_psd=True,
        font_preset=preset,
    )


@app.post('/api/open-psd-folder')
def open_psd_folder_project(d: dict | None = None):
    """Open a folder containing multiple `.psd` pages read-only in natural order."""
    d = d or {}
    raw = str(d.get('folder') or d.get('path') or '').strip()
    if raw:
        chosen = Path(raw).resolve()
    else:
        if main_window is None and d.get('allow_browser_fallback'):
            return dict(cancelled=False, use_browser_picker=True)
        chosen = _pick_folder_path(
            title='เลือกโฟลเดอร์ที่มีไฟล์ .psd',
            initial_dir=str(d.get('initial_dir') or ''),
        )
        if chosen is None:
            return dict(cancelled=True)
        chosen = chosen.resolve()
    if not chosen.is_dir():
        raise ValueError(f'ไม่พบโฟลเดอร์: {chosen}')
    res = open_psd_project({'path': str(chosen)})
    res['folder'] = str(chosen)
    return res


@app.post('/api/pick-folder')
def pick_folder(d: dict | None = None):
    d = d or {}
    chosen = _pick_folder_path(
        title=str(d.get('title') or 'เลือกโฟลเดอร์ปลายทาง'),
        initial_dir=str(d.get('initial_dir') or ''),
    )
    if chosen is None:
        return dict(cancelled=True, path='')
    return dict(cancelled=False, path=str(chosen.resolve()))


@app.post('/api/reveal')
def reveal_path(d: dict):
    raw = str(d.get('path') or '').strip()
    if not raw:
        raise ValueError('ไม่ได้ระบุพาธไฟล์หรือโฟลเดอร์')
    opened = _reveal_in_explorer(Path(raw))
    return dict(ok=True, path=opened)


@app.post('/api/open-txt')
def open_txt_file(d: dict | None = None):
    d = d or {}
    if d.get('path'):
        chosen = Path(d['path'])
    else:
        chosen = _pick_open_path([('Text file', '*.txt')], title='เปิดไฟล์คำแปล (.txt)')
    if chosen is None:
        return dict(cancelled=True)
    chosen = chosen.resolve()
    if not chosen.is_file():
        raise ValueError(f'ไม่พบไฟล์: {chosen}')
    content = chosen.read_text(encoding='utf-8-sig')
    return dict(cancelled=False, path=str(chosen), filename=chosen.name, text=content)


def gemini_key_file_path():
    from gemini_translator import gemini_key_file_path as _gt_key_path
    return _gt_key_path()


def _mask_secret(value: str) -> str:
    text = str(value or '').strip()
    if not text:
        return ''
    if len(text) <= 8:
        return '•' * len(text)
    return f'{text[:4]}••••••{text[-4:]}'


def _read_saved_gemini_key() -> str:
    path = gemini_key_file_path()
    try:
        if path.is_file():
            return path.read_text(encoding='utf-8-sig').strip()
    except OSError:
        return ''
    return ''


def _gemini_settings_status():
    from gemini_translator import _read_dotenv_key
    path = gemini_key_file_path()
    file_key = _read_saved_gemini_key()
    env_key = ''
    for env_name in ('GEMINI_API_KEY', 'GOOGLE_API_KEY'):
        val = (os.environ.get(env_name) or '').strip()
        if val:
            env_key = val
            break
    dotenv_key = _read_dotenv_key(Path(__file__).resolve().parent / '.env')
    if file_key:
        active_key, source = file_key, 'file'
    elif env_key:
        active_key, source = env_key, 'env'
    elif dotenv_key:
        active_key, source = dotenv_key, 'dotenv'
    else:
        active_key, source = '', 'none'
    return {
        'configured': bool(active_key),
        'file_configured': bool(file_key),
        'source': source,
        'masked': _mask_secret(file_key or active_key),
        'key_path': str(path),
    }


@app.get('/api/settings/gemini')
def get_gemini_settings():
    with lock:
        return _gemini_settings_status()


@app.post('/api/settings/gemini')
def update_gemini_settings(d: dict):
    with lock:
        path = gemini_key_file_path()
        want_delete = bool(d.get('delete')) or str(d.get('action') or '').strip().lower() == 'delete'
        raw_key = str(d.get('api_key') or '').strip()
        if want_delete or ('api_key' in d and not raw_key and not d.get('save')):
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                raise RuntimeError(f'ลบไฟล์ Gemini API Key ไม่สำเร็จ: {exc}') from exc
            return {**_gemini_settings_status(), 'note': 'ลบ Gemini API Key ที่บันทึกไว้แล้ว'}
        if not raw_key:
            raise ValueError('กรุณากรอก Gemini API Key ก่อนกดบันทึก')
        if any(ch in raw_key for ch in ('\r', '\n')):
            raise ValueError('Gemini API Key ต้องเป็นข้อความบรรทัดเดียว')
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f'{path.name}.{uuid.uuid4().hex[:10]}.tmp')
        try:
            with tmp.open('w', encoding='utf-8', newline='\n') as fh:
                fh.write(raw_key)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
        return {**_gemini_settings_status(), 'note': 'บันทึก Gemini API Key เรียบร้อยแล้ว'}


@app.delete('/api/settings/gemini')
def delete_gemini_settings():
    return update_gemini_settings({'delete': True})


def _schedule_graceful_shutdown_for_update(
    _result=None,
    *,
    window_delay: float = 0.35,
    exit_delay: float = 0.5,
):
    """Give the frontend a brief window to read 'restarting' status, close pywebview, then force-exit cleanly."""
    def _force_exit():
        os._exit(0)

    def _shutdown():
        import time

        if window_delay > 0:
            time.sleep(window_delay)

        # Arm hard-exit timer before destroying pywebview/uvicorn so lingering GUI or worker threads cannot stall exit.
        exit_timer = threading.Timer(max(0.0, float(exit_delay)), _force_exit)
        exit_timer.daemon = True
        exit_timer.name = 'manhwa-update-force-exit'
        exit_timer.start()

        try:
            from photopea_export import close_all_sessions
            close_all_sessions()
        except Exception:
            pass

        win = main_window
        if win is not None:
            try:
                win.destroy()
            except Exception:
                pass
        srv = _active_server
        if srv is not None:
            try:
                srv.should_exit = True
            except Exception:
                pass

    threading.Thread(target=_shutdown, daemon=True, name='manhwa-update-shutdown').start()


@app.get('/api/update/check')
def api_update_check():
    return app_updater.updater.check()


@app.post('/api/update/apply')
def api_update_apply(d: dict | None = None):
    try:
        return app_updater.updater.start_apply(
            on_ready_to_restart=_schedule_graceful_shutdown_for_update,
        )
    except app_updater.UpdateError as exc:
        return JSONResponse({'detail': str(exc), 'code': exc.code}, status_code=400)


@app.get('/api/update/status')
def api_update_status():
    return app_updater.updater.status()


_PROTECTED_STORAGE_NAMES = frozenset({
    'projects.sqlite3',
    'projects.sqlite3-wal',
    'projects.sqlite3-shm',
    'style_library.json',
    'library_assets',
    'font_presets.json',
    'custom_windows_fonts.json',
    'gemini_api_key.txt',
    'discord_release_webhook.txt',
})


def _is_protected_storage_name(name: str) -> bool:
    low = str(name or '').strip().lower()
    if not low or low in _PROTECTED_STORAGE_NAMES:
        return True
    if low.startswith('projects.sqlite3'):
        return True
    return False


def _collect_protected_storage_keys(current_key: str) -> set[str]:
    protected: set[str] = set()
    cur = str(current_key or '').strip()
    if not cur:
        return protected
    protected.add(cur)
    db_path = ROOT / 'projects.sqlite3'
    if not db_path.is_file():
        return protected
    try:
        root_res = ROOT.resolve()
        with closing(store()) as db:
            row = db.execute('SELECT state FROM projects WHERE id=?', (cur,)).fetchone()
        if not row or not row[0]:
            return protected
        data = json.loads(row[0])
        paths_to_check = []
        for pg in (data.get('pages') or []):
            if not isinstance(pg, dict):
                continue
            for field in ('path', 'clean_path', 'source_psd_path'):
                val = str(pg.get(field) or '').strip()
                if val:
                    paths_to_check.append(val)
            for ov in (pg.get('image_overlays') or []):
                if isinstance(ov, dict):
                    ip = str(ov.get('image_path') or '').strip()
                    if ip:
                        paths_to_check.append(ip)
        for p_str in paths_to_check:
            try:
                rel = Path(p_str).resolve().relative_to(root_res)
                if rel.parts:
                    protected.add(rel.parts[0])
            except (OSError, ValueError):
                continue
    except Exception:
        pass
    return protected


def compute_storage_stats() -> dict:
    """Compute real on-disk byte usage for projects.sqlite3 (+WAL/SHM) and studio4/ cache folders."""
    db_path = ROOT / 'projects.sqlite3'
    main_b, wal_b, shm_b = core.sqlite_storage_bytes(db_path)
    db_bytes = main_b + wal_b + shm_b

    project_count = 0
    if db_path.is_file():
        try:
            with closing(store()) as db:
                row = db.execute('SELECT COUNT(*) FROM projects').fetchone()
                project_count = int(row[0] or 0) if row else 0
        except sqlite3.DatabaseError:
            project_count = 0

    cache_bytes = 0
    folder_count = 0
    if ROOT.is_dir():
        try:
            with os.scandir(ROOT) as it:
                for entry in it:
                    if _is_protected_storage_name(entry.name):
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            sz, _ = core.dir_disk_stats(Path(entry.path))
                            cache_bytes += sz
                            folder_count += 1
                    except OSError:
                        continue
        except OSError:
            pass

    total_bytes = db_bytes + cache_bytes
    try:
        drive = Path(ROOT).resolve().drive or 'C:'
    except OSError:
        drive = 'C:'
    return {
        'ok': True,
        'root_path': str(ROOT),
        'db_path': str(db_path),
        'drive': drive,
        'db_bytes': db_bytes,
        'db_main_bytes': main_b,
        'db_wal_bytes': wal_b,
        'db_shm_bytes': shm_b,
        'project_count': project_count,
        'cache_bytes': cache_bytes,
        'folder_count': folder_count,
        'total_bytes': total_bytes,
        'db_human': core.format_storage_size(db_bytes),
        'cache_human': core.format_storage_size(cache_bytes),
        'total_human': core.format_storage_size(total_bytes),
    }


def cleanup_storage(mode: str = 'older_than_7d', current_key: str = '', max_age_days: float = 7.0) -> dict:
    """Safely prune old projects/cache inside studio4/ and reclaim disk space via WAL truncate + VACUUM."""
    norm_mode = str(mode or 'older_than_7d').strip().lower()
    if norm_mode not in ('older_than_7d', 'all_except_current'):
        raise HTTPException(400, f'โหมดล้างแคชไม่ถูกต้อง: {mode}')

    before = compute_storage_stats()
    protected = _collect_protected_storage_keys(current_key)
    cutoff = float(now_ts()) - max(0.0, float(max_age_days)) * 86400.0

    db_path = ROOT / 'projects.sqlite3'
    deleted_ids: list[str] = []
    remaining_ids: set[str] = set()

    if db_path.is_file():
        with closing(store()) as db:
            rows = db.execute('SELECT id, updated_at FROM projects').fetchall()
            for pid, upd in rows:
                pid_str = str(pid or '')
                if not pid_str or pid_str in protected:
                    if pid_str:
                        remaining_ids.add(pid_str)
                    continue
                if norm_mode == 'all_except_current':
                    deleted_ids.append(pid_str)
                else:
                    upd_val = float(upd or 0.0)
                    if upd_val <= 0.0:
                        cand_dir = ROOT / pid_str
                        if cand_dir.is_dir():
                            _, upd_val = core.dir_disk_stats(cand_dir)
                    if upd_val < cutoff:
                        deleted_ids.append(pid_str)
                    else:
                        remaining_ids.add(pid_str)
            if deleted_ids:
                with db:
                    db.executemany('DELETE FROM projects WHERE id=?', [(pid,) for pid in deleted_ids])
                    db.executemany('DELETE FROM project_masks WHERE project_id=?', [(pid,) for pid in deleted_ids])
                    db.executemany('DELETE FROM project_page_patches WHERE project_id=?', [(pid,) for pid in deleted_ids])

    deleted_id_set = set(deleted_ids)
    deleted_folders = 0
    if ROOT.is_dir():
        root_res = ROOT.resolve()
        try:
            entries = list(ROOT.iterdir())
        except OSError:
            entries = []
        for entry in entries:
            if _is_protected_storage_name(entry.name) or entry.name in protected:
                continue
            try:
                if not entry.is_dir() or entry.is_symlink():
                    continue
                resolved = entry.resolve()
                if resolved.parent != root_res:
                    continue
            except OSError:
                continue
            should_remove = False
            if norm_mode == 'all_except_current':
                should_remove = True
            elif entry.name in deleted_id_set:
                should_remove = True
            elif entry.name not in remaining_ids:
                _, latest_mtime = core.dir_disk_stats(resolved)
                if latest_mtime < cutoff:
                    should_remove = True
            if should_remove:
                shutil.rmtree(resolved, ignore_errors=True)
                if not resolved.exists():
                    deleted_folders += 1

    vacuumed = core.vacuum_sqlite_database(db_path) if db_path.is_file() else False

    with _cache_lock:
        _PROJECT_CACHE.clear()
        _BASE_IMAGE_CACHE.clear()
        _IMAGE_BYTES_CACHE.clear()
    for pid in deleted_ids:
        clean_snapshots.pop(pid, None)

    after = compute_storage_stats()
    freed_bytes = max(0, int(before['total_bytes']) - int(after['total_bytes']))
    freed_human = core.format_storage_size(freed_bytes)
    drive = after.get('drive') or 'C:'
    if freed_bytes > 0:
        note = f'คืนพื้นที่ไดรฟ์ {drive} ได้ {freed_human} เรียบร้อย!'
    else:
        note = 'ล้างแคชและบีบอัดฐานข้อมูล (VACUUM) เรียบร้อยแล้ว (ไม่พบไฟล์เก่าที่ต้องลบ)'

    return {
        'ok': True,
        'mode': norm_mode,
        'protected_keys': sorted(protected),
        'deleted_projects': len(deleted_ids),
        'deleted_folders': deleted_folders,
        'before_bytes': before['total_bytes'],
        'after_bytes': after['total_bytes'],
        'freed_bytes': freed_bytes,
        'freed_human': freed_human,
        'vacuumed': vacuumed,
        'stats': after,
        'note': note,
    }


@app.get('/api/storage/stats')
def api_storage_stats():
    return compute_storage_stats()


@app.post('/api/storage/cleanup')
def api_storage_cleanup(d: dict | None = None):
    payload = d if isinstance(d, dict) else {}
    mode = str(payload.get('mode') or 'older_than_7d').strip()
    current_key = str(payload.get('current_key') or '').strip()
    return cleanup_storage(mode=mode, current_key=current_key)


def style_library_path() -> Path:
    if STYLE_LIBRARY_PATH is not None:
        return Path(STYLE_LIBRARY_PATH)
    return core.DATA_DIR / 'style_library.json'


def library_assets_dir() -> Path:
    if LIBRARY_ASSETS_DIR is not None:
        return Path(LIBRARY_ASSETS_DIR)
    return style_library_path().parent / 'library_assets'


def _decode_overlay_image_bytes(raw: bytes):
    if not raw or len(raw) > 50 * 1024 * 1024:
        raise ValueError('ขนาดไฟล์ภาพไม่ถูกต้องหรือใหญ่เกิน 50 MB')
    try:
        with Image.open(io.BytesIO(raw)) as im:
            im.load()
            w, h = im.size
            if w <= 0 or h <= 0 or max(w, h) > 16384:
                raise ValueError('ขนาดภาพไม่ถูกต้อง (รองรับสูงสุด 16,384 px)')
            has_alpha = ('A' in im.getbands()) or ('transparency' in im.info)
            rgba = im.convert('RGBA')
            return rgba, has_alpha
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f'ไม่สามารถอ่านไฟล์ภาพได้ (รองรับ PNG / JPG / WebP): {exc}') from exc


def _decode_base64_image_payload(data_url_or_b64: str) -> bytes:
    raw = str(data_url_or_b64 or '').strip()
    if not raw:
        raise ValueError('ไม่พบข้อมูลภาพ')
    if ',' in raw and raw.lower().startswith('data:'):
        raw = raw.split(',', 1)[1]
    try:
        return base64.b64decode(raw, validate=False)
    except Exception as exc:
        raise ValueError('ข้อมูลภาพ Base64 ไม่ถูกต้อง') from exc


def _lib_parse_color(val, fallback=(0, 0, 0)):
    if isinstance(val, (list, tuple)) and len(val) == 3:
        try:
            rgb = [max(0, min(255, int(round(float(c))))) for c in val]
            return rgb, '#' + ''.join(f'{c:02x}' for c in rgb)
        except Exception:
            pass
    if isinstance(val, str):
        s = val.strip().lstrip('#')
        if len(s) == 3:
            s = ''.join(ch * 2 for ch in s)
        if len(s) == 6:
            try:
                rgb = [int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)]
                return rgb, '#' + ''.join(f'{c:02x}' for c in rgb)
            except ValueError:
                pass
    if fallback is None:
        return None, ''
    rgb = [max(0, min(255, int(c))) for c in fallback[:3]]
    return rgb, '#' + ''.join(f'{c:02x}' for c in rgb)


def _normalize_library_data(raw) -> dict:
    src = raw if isinstance(raw, dict) else {}
    folders = []
    seen_fids = set()
    raw_pinned_from_items = []
    for item in (src.get('folders') or []):
        if not isinstance(item, dict):
            continue
        fid = str(item.get('id') or '').strip()
        fname = str(item.get('name') or '').strip()
        if not fid or not fname or fid in seen_fids:
            continue
        seen_fids.add(fid)
        is_pinned = bool(item.get('pinned', False))
        if is_pinned:
            raw_pinned_from_items.append(fid)
        folders.append({
            'id': fid,
            'name': fname[:80],
            'created_at': int(item.get('created_at') or 0),
            'pinned': is_pinned,
        })

    pinned_folders = []
    seen_pinned = set()
    raw_pinned = src.get('pinned_folders')
    if isinstance(raw_pinned, list):
        for pfid in raw_pinned:
            s_fid = str(pfid or '').strip()
            if s_fid and s_fid in seen_fids and s_fid not in seen_pinned:
                seen_pinned.add(s_fid)
                pinned_folders.append(s_fid)
    for pfid in raw_pinned_from_items:
        if pfid in seen_fids and pfid not in seen_pinned:
            seen_pinned.add(pfid)
            pinned_folders.append(pfid)
    for f in folders:
        f['pinned'] = f['id'] in seen_pinned

    recent_folders = []
    seen_recent = set()
    raw_recent = src.get('recent_folders')
    if isinstance(raw_recent, list):
        for rfid in raw_recent:
            s_fid = str(rfid or '').strip()
            if s_fid and s_fid in seen_fids and s_fid not in seen_recent:
                seen_recent.add(s_fid)
                recent_folders.append(s_fid)
                if len(recent_folders) >= 12:
                    break

    styles = []
    seen_sids = set()
    for item in (src.get('styles') or []):
        if not isinstance(item, dict):
            continue
        sid = str(item.get('id') or '').strip()
        sname = str(item.get('name') or '').strip()
        if not sid or not sname or sid in seen_sids:
            continue
        seen_sids.add(sid)
        fid = str(item.get('folder_id') or '').strip()
        if fid and fid not in seen_fids:
            fid = ''
        inc_fx = bool(item.get('include_fx', True))
        inc_font = bool(item.get('include_font', False))
        inc_frame = bool(item.get('include_frame_type', False))
        if not (inc_fx or inc_font or inc_frame):
            inc_fx = True
        rgb, _ = _lib_parse_color(item.get('color'), (0, 0, 0))
        fx_src = item.get('style') if isinstance(item.get('style'), dict) else item
        norm_fx = effects(fx_src)
        fc = str(item.get('font_choice') or '').strip() if inc_font else ''
        ft = str(item.get('frame_type') or '').strip() if inc_frame else ''
        if ft and ft not in FRAME_TYPE_LABELS:
            ft = 'normal'
        styles.append({
            'id': sid,
            'folder_id': fid,
            'name': sname[:80],
            'include_fx': inc_fx,
            'include_font': inc_font,
            'include_frame_type': inc_frame,
            'color': rgb,
            'stroke': norm_fx['stroke'],
            'gradient': norm_fx['gradient'],
            'color_overlay': norm_fx['color_overlay'],
            'outer_glow': norm_fx['outer_glow'],
            'motion_blur': norm_fx['motion_blur'],
            'font_choice': fc,
            'frame_type': ft,
            'created_at': int(item.get('created_at') or 0),
        })

    swatches = []
    seen_swids = set()
    seen_swkeys = set()
    for item in (src.get('swatches') or []):
        if not isinstance(item, dict):
            continue
        swid = str(item.get('id') or '').strip()
        _, hx = _lib_parse_color(item.get('color'), None)
        if not swid or not hx or swid in seen_swids:
            continue
        fid = str(item.get('folder_id') or '').strip()
        if fid and fid not in seen_fids:
            fid = ''
        dedup_key = (fid, hx)
        if dedup_key in seen_swkeys:
            continue
        seen_swids.add(swid)
        seen_swkeys.add(dedup_key)
        swatches.append({
            'id': swid,
            'folder_id': fid,
            'color': hx,
            'name': str(item.get('name') or hx.upper()).strip()[:40] or hx.upper(),
            'created_at': int(item.get('created_at') or 0),
        })

    assets = []
    seen_aids = set()
    for item in (src.get('assets') or []):
        if not isinstance(item, dict):
            continue
        aid = str(item.get('id') or '').strip()
        aname = str(item.get('name') or '').strip()
        fname = Path(str(item.get('filename') or '')).name
        if not aid or not fname or aid in seen_aids:
            continue
        seen_aids.add(aid)
        fid = str(item.get('folder_id') or '').strip()
        if fid and fid not in seen_fids:
            fid = ''
        assets.append({
            'id': aid,
            'folder_id': fid,
            'name': (aname or Path(fname).stem)[:80],
            'filename': fname,
            'width': max(1, int(item.get('width') or 1)),
            'height': max(1, int(item.get('height') or 1)),
            'has_alpha': bool(item.get('has_alpha', True)),
            'created_at': int(item.get('created_at') or 0),
        })

    return {
        'version': 1,
        'folders': folders,
        'styles': styles,
        'swatches': swatches,
        'assets': assets,
        'pinned_folders': pinned_folders,
        'recent_folders': recent_folders,
    }


def _touch_recent_folder(lib: dict, fid: str, limit: int = 12) -> None:
    s_fid = str(fid or '').strip()
    if not s_fid:
        return
    if not any(f.get('id') == s_fid for f in (lib.get('folders') or [])):
        return
    rec = [s_fid]
    for prev in (lib.get('recent_folders') or []):
        p = str(prev or '').strip()
        if p and p != s_fid and p not in rec:
            rec.append(p)
            if len(rec) >= limit:
                break
    lib['recent_folders'] = rec


def load_style_library() -> dict:
    path = style_library_path()
    if not path.is_file():
        return _normalize_library_data({})
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        return _normalize_library_data({})
    return _normalize_library_data(raw)


def save_style_library(data: dict) -> dict:
    clean = _normalize_library_data(data)
    path = style_library_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    core.atomic_json(path, clean)
    return clean


def _ensure_library_folder(lib: dict, folder_id: str = '', new_folder_name: str = ''):
    created_folder = None
    nf = str(new_folder_name or '').strip()[:80]
    if nf:
        existing = next((f for f in lib['folders'] if f['name'].casefold() == nf.casefold()), None)
        if existing is not None:
            return existing['id'], existing
        created_folder = {
            'id': 'fld_' + uuid.uuid4().hex[:10],
            'name': nf,
            'created_at': int(now_ts()),
        }
        lib['folders'].append(created_folder)
        return created_folder['id'], created_folder
    fid = str(folder_id or '').strip()
    if fid and any(f['id'] == fid for f in lib['folders']):
        return fid, None
    return '', None


@app.get('/api/library')
def api_get_library():
    with lock:
        return load_style_library()


@app.post('/api/library/folders')
def api_create_library_folder(d: dict):
    name = str((d or {}).get('name') or '').strip()[:80]
    if not name:
        raise HTTPException(400, 'กรุณาระบุชื่อโฟลเดอร์เรื่อง')
    with lock:
        lib = load_style_library()
        existing = next((f for f in lib['folders'] if f['name'].casefold() == name.casefold()), None)
        if existing is not None:
            if (d or {}).get('reuse_existing'):
                return dict(ok=True, folder=existing, created=False, library=lib)
            raise HTTPException(400, f'มีโฟลเดอร์ชื่อ "{existing["name"]}" อยู่แล้ว')
        folder = {
            'id': 'fld_' + uuid.uuid4().hex[:10],
            'name': name,
            'created_at': int(now_ts()),
            'pinned': False,
        }
        lib['folders'].append(folder)
        _touch_recent_folder(lib, folder['id'])
        saved = save_style_library(lib)
        return dict(ok=True, folder=folder, created=True, library=saved)


@app.patch('/api/library/folders/{folder_id}')
def api_update_library_folder(folder_id: str, d: dict):
    fid = str(folder_id or '').strip()
    payload = d if isinstance(d, dict) else {}
    with lock:
        lib = load_style_library()
        folder = next((f for f in lib['folders'] if f['id'] == fid), None)
        if folder is None:
            raise HTTPException(404, 'ไม่พบโฟลเดอร์ที่ต้องการแก้ไข')
        if 'name' in payload and payload.get('name') is not None:
            new_name = str(payload.get('name') or '').strip()[:80]
            if not new_name:
                raise HTTPException(400, 'กรุณาระบุชื่อโฟลเดอร์เรื่อง')
            dup = next(
                (f for f in lib['folders'] if f['id'] != fid and f['name'].casefold() == new_name.casefold()),
                None,
            )
            if dup is not None:
                raise HTTPException(400, f'มีโฟลเดอร์ชื่อ "{dup["name"]}" อยู่แล้ว')
            folder['name'] = new_name
        if 'pinned' in payload:
            want_pin = bool(payload.get('pinned'))
            folder['pinned'] = want_pin
            pinned_list = [x for x in (lib.get('pinned_folders') or []) if x != fid]
            if want_pin:
                pinned_list.append(fid)
            lib['pinned_folders'] = pinned_list
        if payload.get('touch_recent'):
            _touch_recent_folder(lib, fid)
        saved = save_style_library(lib)
        updated = next((f for f in saved['folders'] if f['id'] == fid), folder)
        return dict(ok=True, folder=updated, library=saved)


@app.delete('/api/library/folders/{folder_id}')
def api_delete_library_folder(folder_id: str, delete_items: int = 0):
    fid = str(folder_id or '').strip()
    with lock:
        lib = load_style_library()
        before_len = len(lib['folders'])
        lib['folders'] = [f for f in lib['folders'] if f['id'] != fid]
        if len(lib['folders']) == before_len:
            raise HTTPException(404, 'ไม่พบโฟลเดอร์ที่ต้องการลบ')
        if delete_items:
            lib['styles'] = [s for s in lib['styles'] if s.get('folder_id') != fid]
            lib['swatches'] = [sw for sw in lib['swatches'] if sw.get('folder_id') != fid]
            kept_assets = []
            adir = library_assets_dir()
            for a in lib.get('assets', []):
                if a.get('folder_id') == fid:
                    try:
                        (adir / Path(a['filename']).name).unlink(missing_ok=True)
                    except OSError:
                        pass
                else:
                    kept_assets.append(a)
            lib['assets'] = kept_assets
        else:
            for s in lib['styles']:
                if s.get('folder_id') == fid:
                    s['folder_id'] = ''
            for sw in lib['swatches']:
                if sw.get('folder_id') == fid:
                    sw['folder_id'] = ''
            for a in lib.get('assets', []):
                if a.get('folder_id') == fid:
                    a['folder_id'] = ''
        saved = save_style_library(lib)
        return dict(ok=True, deleted_id=fid, library=saved)


@app.post('/api/library/styles')
def api_save_library_style(d: dict):
    payload = d if isinstance(d, dict) else {}
    name = str(payload.get('name') or '').strip()[:80]
    if not name:
        raise HTTPException(400, 'กรุณาตั้งชื่อสไตล์ก่อนบันทึก')
    inc_fx = bool(payload.get('include_fx', True))
    inc_font = bool(payload.get('include_font', False))
    inc_frame = bool(payload.get('include_frame_type', False))
    if not (inc_fx or inc_font or inc_frame):
        raise HTTPException(400, 'กรุณาเลือกอย่างน้อย 1 องค์ประกอบที่จะบันทึก')
    rgb, _ = _lib_parse_color(payload.get('color'), (0, 0, 0))
    fx_src = payload.get('style') if isinstance(payload.get('style'), dict) else payload
    norm_fx = effects(fx_src)
    font_choice = str(payload.get('font_choice') or '').strip() if inc_font else ''
    frame_type = str(payload.get('frame_type') or '').strip() if inc_frame else ''
    if inc_frame and frame_type not in FRAME_TYPE_LABELS:
        frame_type = 'normal'
    with lock:
        lib = load_style_library()
        fid, created_folder = _ensure_library_folder(
            lib,
            folder_id=str(payload.get('folder_id') or ''),
            new_folder_name=str(payload.get('new_folder_name') or ''),
        )
        entry = {
            'id': 'sty_' + uuid.uuid4().hex[:10],
            'folder_id': fid,
            'name': name,
            'include_fx': inc_fx,
            'include_font': inc_font,
            'include_frame_type': inc_frame,
            'color': rgb,
            'stroke': norm_fx['stroke'],
            'gradient': norm_fx['gradient'],
            'color_overlay': norm_fx['color_overlay'],
            'outer_glow': norm_fx['outer_glow'],
            'motion_blur': norm_fx['motion_blur'],
            'font_choice': font_choice,
            'frame_type': frame_type,
            'created_at': int(now_ts()),
        }
        lib['styles'].append(entry)
        if fid:
            _touch_recent_folder(lib, fid)
        saved = save_style_library(lib)
        return dict(ok=True, style=entry, folder=created_folder, library=saved)


@app.delete('/api/library/styles/{style_id}')
def api_delete_library_style(style_id: str):
    sid = str(style_id or '').strip()
    with lock:
        lib = load_style_library()
        before_len = len(lib['styles'])
        lib['styles'] = [s for s in lib['styles'] if s['id'] != sid]
        if len(lib['styles']) == before_len:
            raise HTTPException(404, 'ไม่พบสไตล์ที่ต้องการลบ')
        saved = save_style_library(lib)
        return dict(ok=True, deleted_id=sid, library=saved)


@app.post('/api/library/swatches')
def api_add_library_swatch(d: dict):
    payload = d if isinstance(d, dict) else {}
    _, hx = _lib_parse_color(payload.get('color'), None)
    if not hx:
        raise HTTPException(400, 'ค่าสีไม่ถูกต้อง')
    with lock:
        lib = load_style_library()
        fid, created_folder = _ensure_library_folder(
            lib,
            folder_id=str(payload.get('folder_id') or ''),
            new_folder_name=str(payload.get('new_folder_name') or ''),
        )
        existing = next(
            (sw for sw in lib['swatches'] if sw.get('folder_id', '') == fid and sw.get('color', '') == hx),
            None,
        )
        if existing is not None:
            return dict(ok=True, swatch=existing, duplicate=True, folder=created_folder, library=lib)
        swatch = {
            'id': 'sw_' + uuid.uuid4().hex[:10],
            'folder_id': fid,
            'color': hx,
            'name': str(payload.get('name') or hx.upper()).strip()[:40] or hx.upper(),
            'created_at': int(now_ts()),
        }
        lib['swatches'].append(swatch)
        saved = save_style_library(lib)
        return dict(ok=True, swatch=swatch, duplicate=False, folder=created_folder, library=saved)


def _delete_library_swatch_impl(swatch_id: str = '', color: str = '', folder_id: str | None = None):
    swid = str(swatch_id or '').strip()
    _, hx = _lib_parse_color(color, None) if color else (None, '')
    with lock:
        lib = load_style_library()
        deleted_ids = []
        kept = []
        for sw in lib['swatches']:
            match = False
            if swid and sw['id'] == swid:
                match = True
            elif not swid and hx and sw['color'] == hx:
                if folder_id is None or sw.get('folder_id', '') == str(folder_id or '').strip():
                    match = True
            if match:
                deleted_ids.append(sw['id'])
            else:
                kept.append(sw)
        if not deleted_ids:
            raise HTTPException(404, 'ไม่พบสีที่ต้องการลบในชุดสี')
        lib['swatches'] = kept
        saved = save_style_library(lib)
        return dict(ok=True, deleted_ids=deleted_ids, library=saved)


@app.delete('/api/library/swatches')
def api_delete_library_swatch(
    id: str = '',
    color: str = '',
    folder_id: str | None = None,
    d: dict | None = Body(default=None),
):
    swid = id
    col = color
    fid = folder_id
    if isinstance(d, dict):
        swid = str(d.get('id') or swid or '')
        col = str(d.get('color') or col or '')
        if 'folder_id' in d and fid is None:
            fid = str(d.get('folder_id') or '')
    return _delete_library_swatch_impl(swatch_id=swid, color=col, folder_id=fid)


@app.delete('/api/library/swatches/{swatch_id}')
def api_delete_library_swatch_by_id(swatch_id: str):
    return _delete_library_swatch_impl(swatch_id=swatch_id)


@app.get('/api/library/assets')
def api_get_library_assets():
    with lock:
        lib = load_style_library()
        return dict(assets=lib.get('assets', []), library=lib)


def _save_library_asset_bytes(raw_bytes: bytes, name: str = '', folder_id: str = '', new_folder_name: str = ''):
    try:
        rgba, has_alpha = _decode_overlay_image_bytes(raw_bytes)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    aid = 'ast_' + uuid.uuid4().hex[:10]
    fname = f'{aid}.png'
    with lock:
        adir = library_assets_dir()
        adir.mkdir(parents=True, exist_ok=True)
        dest = adir / fname
        rgba.save(dest, format='PNG', compress_level=6)
        lib = load_style_library()
        fid, created_folder = _ensure_library_folder(
            lib,
            folder_id=folder_id,
            new_folder_name=new_folder_name,
        )
        entry = {
            'id': aid,
            'folder_id': fid,
            'name': (str(name or '').strip()[:80]) or aid,
            'filename': fname,
            'width': int(rgba.width),
            'height': int(rgba.height),
            'has_alpha': bool(has_alpha),
            'created_at': int(now_ts()),
        }
        lib.setdefault('assets', []).append(entry)
        saved = save_style_library(lib)
        return dict(ok=True, asset=entry, folder=created_folder, library=saved)


@app.post('/api/library/assets')
async def api_upload_library_asset(request: Request):
    ctype = (request.headers.get('content-type') or '').lower()
    raw_bytes = b''
    name = ''
    folder_id = ''
    new_folder_name = ''
    if 'multipart/form-data' in ctype:
        form = await request.form()
        try:
            up = form.get('file')
            if up is None or not hasattr(up, 'read'):
                raise HTTPException(400, 'กรุณาเลือกไฟล์ภาพ (PNG / JPG / WebP)')
            raw_bytes = await up.read()
            orig_name = Path(getattr(up, 'filename', '') or 'asset.png').stem
            name = str(form.get('name') or orig_name).strip()[:80]
            folder_id = str(form.get('folder_id') or '').strip()
            new_folder_name = str(form.get('new_folder_name') or '').strip()
        finally:
            await form.close()
    else:
        try:
            payload = await request.json()
        except Exception as exc:
            raise HTTPException(400, 'ข้อมูลคำขอไม่ถูกต้อง') from exc
        if not isinstance(payload, dict):
            raise HTTPException(400, 'ข้อมูลคำขอไม่ถูกต้อง')
        data_raw = payload.get('data_url') or payload.get('image_b64') or ''
        raw_bytes = _decode_base64_image_payload(data_raw)
        name = str(payload.get('name') or 'Credit').strip()[:80]
        folder_id = str(payload.get('folder_id') or '').strip()
        new_folder_name = str(payload.get('new_folder_name') or '').strip()
    return _save_library_asset_bytes(raw_bytes, name=name, folder_id=folder_id, new_folder_name=new_folder_name)


@app.delete('/api/library/assets/{asset_id}')
def api_delete_library_asset(asset_id: str):
    aid = str(asset_id or '').strip()
    with lock:
        lib = load_style_library()
        target = next((a for a in lib.get('assets', []) if a['id'] == aid), None)
        if target is None:
            raise HTTPException(404, 'ไม่พบภาพในคลังที่ต้องการลบ')
        lib['assets'] = [a for a in lib.get('assets', []) if a['id'] != aid]
        saved = save_style_library(lib)
        fpath = library_assets_dir() / Path(target['filename']).name
        try:
            fpath.unlink(missing_ok=True)
        except OSError:
            pass
        return dict(ok=True, deleted_id=aid, library=saved)


@app.get('/api/library/assets/{asset_id}/file')
def api_get_library_asset_file(asset_id: str):
    aid = str(asset_id or '').strip()
    with lock:
        lib = load_style_library()
        target = next((a for a in lib.get('assets', []) if a['id'] == aid), None)
    if target is None:
        raise HTTPException(404, 'ไม่พบภาพในคลัง')
    fpath = library_assets_dir() / Path(target['filename']).name
    if not fpath.is_file():
        raise HTTPException(404, 'ไม่พบไฟล์ภาพในคลัง')
    return FileResponse(
        fpath,
        media_type='image/png',
        headers={'Cache-Control': 'public, max-age=31536000, immutable'},
    )


@app.get('/api/font-presets')
def get_font_presets():
    presets = load_font_presets()
    return dict(
        presets=presets,
        fonts=all_font_choices(),
        custom_fonts=load_custom_fonts(),
        frame_types=[dict(key=k, label=v) for k, v in FRAME_TYPES],
    )


def _builtin_font_lookup():
    names = {n.strip().casefold(): n for n in FONT_CHOICES}
    ps_map = {}
    for n in FONT_CHOICES:
        try:
            info = resolve_font(n)
            if info.postscript:
                ps_map[info.postscript.casefold()] = info.choice
        except Exception:
            continue
    return names, ps_map


@app.get('/api/windows-fonts')
def list_windows_fonts(refresh: bool = False):
    scanned = scan_windows_fonts(force=bool(refresh))
    custom_list = load_custom_fonts()
    custom_by_file = {
        (os.path.normcase(r['path']), int(r.get('font_index', 0))): r for r in custom_list
    }
    custom_by_name = {r['name'].casefold(): r for r in custom_list}
    custom_by_ps = {r['postscript'].casefold(): r for r in custom_list if r.get('postscript')}
    builtin_names, builtin_ps = _builtin_font_lookup()

    items = []
    for entry in scanned:
        item = dict(entry)
        fkey = (os.path.normcase(item['path']), int(item.get('font_index', 0)))
        name_cf = item['name'].casefold()
        ps_cf = (item.get('postscript') or '').casefold()
        builtin_choice = builtin_names.get(name_cf) or builtin_ps.get(ps_cf)
        custom_rec = custom_by_file.get(fkey) or custom_by_name.get(name_cf) or custom_by_ps.get(ps_cf)
        item['builtin'] = bool(builtin_choice)
        item['custom'] = bool(custom_rec) and not bool(builtin_choice)
        item['added'] = bool(builtin_choice or custom_rec)
        item['installed_name'] = builtin_choice or (custom_rec['name'] if custom_rec else '')
        items.append(item)
    return dict(
        fonts=items,
        custom_fonts=custom_list,
        all_fonts=all_font_choices(),
    )


@app.get('/api/windows-fonts/file')
def windows_font_file(path: str, index: int = 0):
    raw = str(path or '').strip()
    if not raw or not is_allowed_windows_font_path(raw):
        raise HTTPException(403, 'ไฟล์ฟอนต์อยู่นอกโฟลเดอร์ฟอนต์ของ Windows')
    playable = extract_font_face_ttf(raw, max(0, int(index or 0)))
    media = 'font/otf' if playable.suffix.lower() == '.otf' else 'font/ttf'
    return FileResponse(playable, media_type=media, headers={'Cache-Control': 'public, max-age=3600'})


@app.post('/api/windows-fonts/add')
def add_windows_font(d: dict):
    with lock:
        raw_path = str(d.get('path') or '').strip()
        font_index = max(0, int(d.get('font_index', 0) or 0))
        req_name = str(d.get('name') or '').strip() or None
        if not raw_path or not is_allowed_windows_font_path(raw_path):
            raise ValueError('ไม่พบไฟล์ฟอนต์ที่รองรับในโฟลเดอร์ฟอนต์ของ Windows')
        rec = add_custom_font(raw_path, name=req_name, font_index=font_index)
        return dict(
            ok=True,
            font=rec,
            fonts=all_font_choices(),
            custom_fonts=load_custom_fonts(),
            note=f'เพิ่มฟอนต์ "{rec["name"]}" เข้าโปรแกรมแล้ว',
        )


@app.post('/api/windows-fonts/remove')
def remove_windows_font(d: dict):
    with lock:
        name = str(d.get('name') or '').strip() or None
        raw_path = str(d.get('path') or '').strip() or None
        font_index = d.get('font_index', None)
        if font_index is not None:
            font_index = max(0, int(font_index))
        removed, remaining = remove_custom_font(name=name, path=raw_path, font_index=font_index)
        return dict(
            ok=True,
            removed=removed,
            fonts=all_font_choices(),
            custom_fonts=remaining,
            note=f'นำฟอนต์ "{removed["name"]}" ออกจากรายการแล้ว',
        )


@app.post('/api/font-presets')
def update_font_presets(d: dict):
    with lock:
        presets = load_font_presets()
        delete_name = str(d.get('delete') or '').strip()
        if delete_name:
            if delete_name not in presets:
                raise ValueError(f'ไม่พบโปรไฟล์ฟอนต์ "{delete_name}"')
            if len(presets) <= 1:
                raise ValueError('ต้องเหลือโปรไฟล์ฟอนต์อย่างน้อย 1 รายการ')
            del presets[delete_name]
            save_font_presets(presets)
            return dict(presets=load_font_presets(), name=next(iter(presets)), note=f'ลบโปรไฟล์ฟอนต์ "{delete_name}" แล้ว')
        name = str(d.get('name') or '').strip()
        if not name:
            raise ValueError('กรุณาตั้งชื่อโปรไฟล์ฟอนต์')
        raw_map = d.get('mapping')
        if not isinstance(raw_map, dict):
            base_name = str(d.get('base') or '').strip()
            raw_map = dict(presets.get(base_name) or DEFAULT_FONT_PRESETS['1. มังฮวาเกาหลี'])
        existing = dict(presets.get(name) or DEFAULT_FONT_PRESETS.get(name) or DEFAULT_FONT_PRESETS['1. มังฮวาเกาหลี'])
        cleaned = {k: normalize_preset_font(raw_map.get(k), default=existing.get(k, FONT_NAME)) for k, _ in FRAME_TYPES}
        presets[name] = cleaned
        save_font_presets(presets)
        return dict(presets=load_font_presets(), name=name, note=f'บันทึกโปรไฟล์ฟอนต์ "{name}" แล้ว')


@app.post('/api/{key}/apply-font-preset')
def apply_font_preset(key: str, d: dict):
    with lock:
        pages, masks = load(key)
        if not pages:
            raise ValueError('ยังไม่มีหน้าการ์ตูนในโปรเจกต์')
        presets = load_font_presets()
        preset_name = str(d.get('preset') or '').strip()
        if not preset_name or preset_name not in presets:
            preset_name = next(iter(presets))
        raw_map = presets.get(preset_name) or DEFAULT_FONT_PRESETS['1. มังฮวาเกาหลี']

        fallback_font = FONT_NAME
        normal_candidate = normalize_font_choice(raw_map.get('normal', FONT_NAME))
        try:
            resolve_font(normal_candidate)
            fallback_font = normal_candidate
        except Exception:
            pass

        resolved_map = {}
        missing_fonts = set()
        for fkey, font_wanted in raw_map.items():
            canon = normalize_font_choice(font_wanted)
            try:
                resolve_font(canon)
                resolved_map[fkey] = canon
            except Exception:
                missing_fonts.add(canon)
                resolved_map[fkey] = fallback_font

        all_pages = bool(d.get('all_pages', True))
        if all_pages:
            targets = [p for p in pages if p.bubbles]
        else:
            p_idx = int(d.get('page', 0))
            pg, _ = find(pages, p_idx, None)
            targets = [pg] if pg.bubbles else []

        total = 0
        laid_out = 0
        errors = []
        for p in targets:
            raw_im = _page_original_image(p)
            work_im = _page_clean_image(p)
            try:
                clean_sig = _page_image_state_sig(p, 'clean') if (getattr(p, 'path', '') and Path(p.path).is_file()) else None
            except Exception:
                clean_sig = None
            anchors = [copy.copy(item) for item in p.bubbles]
            for anchor in anchors:
                if anchor.engine == 'MTP' and len(anchor.lines)==1 and anchor.lines[0].get('engine')=='MTP':
                    anchor.box = anchor.lines[0]['box']
            for b,anchor in zip(p.bubbles,anchors):
                total += 1
                candidate = copy.copy(b)
                region = None
                if candidate.engine == 'MTP':
                    try:
                        region = _bubble_interior_region(raw_im,anchor,anchors)
                    except ValueError as exc:
                        errors.append(f'{Path(p.path).name} · {b.id}: {exc}')
                        continue
                    roi,mask,found = region
                    if found and np.any(mask):
                        x,y,w,h = cv2.boundingRect(mask)
                        candidate.box = [roi[0]+x,roi[1]+y,roi[0]+x+w,roi[1]+y+h]
                elif candidate.engine == 'PSD':
                    try:
                        region = _bubble_interior_region(work_im,anchor,anchors)
                        roi,mask,found = region
                        if found and np.any(mask):
                            x,y,w,h = cv2.boundingRect(mask)
                            candidate.box = [roi[0]+x,roi[1]+y,roi[0]+x+w,roi[1]+y+h]
                    except ValueError:
                        region = None
                ftype = classify_bubble_type(raw_im,candidate,refresh=True)
                chosen_font = resolved_map.get(ftype, fallback_font)
                candidate.frame_type = ftype
                if not candidate.frame_type_locked:
                    candidate.detected_frame_type = ftype
                candidate.font_choice = chosen_font
                previous = candidate.text_layer or {}
                is_psd_bubble = (candidate.engine == 'PSD') or bool(previous.get('psd_imported'))
                psd_pref_size = 0.0
                if is_psd_bubble:
                    psd_pref_size = float(
                        previous.get('psd_font_size')
                        or previous.get('font_size')
                        or candidate.custom_size
                        or 0
                    )
                candidate.custom_size = candidate.custom_width = 0
                candidate.text_offset = []
                candidate.custom_rotation = previous.get('custom_rotation') if is_psd_bubble else None
                candidate.manual_font = False
                if region is None and candidate.translation.strip():
                    try:
                        region = _bubble_interior_region(work_im, candidate, anchors)
                    except Exception:
                        region = None
                vc = None
                ck = _vc_cache_key(clean_sig, candidate) if clean_sig is not None else None
                if ck is not None and region is None:
                    with _cache_lock:
                        hit_vc = _VISUAL_CENTER_CACHE.get(ck)
                    if hit_vc is not None:
                        vc = list(hit_vc)
                if vc is None:
                    vc = compute_bubble_visual_center(
                        work_im, candidate, page_bubbles=anchors, interior_region=region, use_segmenter=False
                    )
                    if ck is not None and _valid_visual_center(vc):
                        val_t = (round(float(vc[0]), 2), round(float(vc[1]), 2))
                        vc = list(val_t)
                        with _cache_lock:
                            _VISUAL_CENTER_CACHE[ck] = val_t
                            while len(_VISUAL_CENTER_CACHE) > _MAX_VISUAL_CENTER_CACHE:
                                _VISUAL_CENTER_CACHE.pop(next(iter(_VISUAL_CENTER_CACHE)))
                candidate.visual_center = vc
                if candidate.translation.strip():
                    try:
                        has_manual_nl = bool(previous.get('manual_newlines'))
                        raw_tr = str(candidate.translation or '').strip().replace('\r\n', '\n').replace('\r', '\n')
                        if has_manual_nl and '\n' in raw_tr:
                            layout_tr = raw_tr
                        elif '\n' in raw_tr:
                            layout_tr = ' '.join(ln.strip() for ln in raw_tr.split('\n') if ln.strip())
                        else:
                            layout_tr = raw_tr
                        layer = layout_text(work_im, candidate, translation=layout_tr, original=raw_im, cleaned=work_im,
                                            page_bubbles=anchors, interior_region=region,
                                            preferred_size=psd_pref_size, visual_center=vc)
                        layer['translation'] = raw_tr
                        if has_manual_nl:
                            layer['manual_newlines'] = True
                        layer['visual_center'] = vc
                        layer['editor_box'] = _default_editor_box(candidate, layer, raw_im)
                        if is_psd_bubble:
                            layer['psd_imported'] = True
                            if psd_pref_size > 0:
                                layer['psd_font_size'] = psd_pref_size
                        if previous.get('manual_effects') and 'color' in previous:
                            layer['color'] = previous['color']
                        if previous.get('hidden'):
                            layer['hidden'] = True
                        candidate.text_layer = layer
                        if previous.get('manual_position') and previous.get('editor_box'):
                            text_update(raw_im,p,candidate,{'box':previous['editor_box'],
                                        'rotation':previous.get('rotation',0)})
                        validate_layer(layer)
                        candidate.font_choice = layer.get('font_choice', FONT_NAME)
                        laid_out += 1
                    except Exception as exc:
                        errors.append(f'{Path(p.path).name} · {b.id}: {exc}')
                        continue
                vars(b).update(vars(candidate))
        save(key, '', pages, masks, font_preset=preset_name)
        note = f'จัดฟอนต์ตามโปรไฟล์ "{preset_name}" สำเร็จ {laid_out}/{total} บอลลูน'
        if errors:
            note += f' (จัดวางไม่สำเร็จ {len(errors)} กรอบ · {errors[0]})'
        if missing_fonts:
            note += f' • ใช้ฟอนต์สำรองแทน {", ".join(sorted(missing_fonts))}'
        return dict(
            pages=[summary(p) for p in pages],
            preset=preset_name,
            font_preset=preset_name,
            total=total,
            laid_out=laid_out,
            failed=len(errors),
            errors=errors,
            missing_fonts=sorted(missing_fonts),
            note=note,
        )


@app.post('/api/{key}/font-preset')
def set_project_font_preset(key: str, d: dict):
    with lock:
        pages, masks = load(key)
        presets = load_font_presets()
        preset_name = str(d.get('preset') or '').strip()
        if not preset_name or preset_name not in presets:
            raise ValueError(f'ไม่พบโปรไฟล์ฟอนต์ "{preset_name}"')
        save(key, '', pages, masks, font_preset=preset_name)
        return dict(font_preset=preset_name, note=f'ตั้งโปรไฟล์ฟอนต์หลักเป็น "{preset_name}" แล้ว')


@app.get('/api/{key}/state')
def state(key: str):
    _ensure_thai_warmup()
    pages, _ = load(key)
    return dict(
        pages=[summary(p) for p in pages],
        fonts=all_font_choices(),
        json_path=project_json_path(key),
        font_preset=project_font_preset(key),
    )


@app.get('/api/font/{font}')
def font_file(font: str):
    if font not in all_font_choices():
        raise HTTPException(404)
    path = Path(resolve_font(font).path)
    media = 'font/otf' if path.suffix.lower() == '.otf' else 'font/ttf'
    return FileResponse(path, media_type=media, headers={'Cache-Control': 'public, max-age=3600'})


def find(pages, n, bid):
    if not 0 <= n < len(pages):
        raise HTTPException(404, 'ไม่พบหน้า')
    page = pages[n]
    if bid is None:
        return page, None
    for b in page.bubbles:
        if b.id == bid:
            return page, b
    raise HTTPException(404, 'ไม่พบกรอบ')


FREEHAND_MASK_ID = '__freehand__'
brush_redo_store = {}
MAX_BRUSH_REDO_CACHE = 120


def _parse_brush_color(raw):
    if isinstance(raw, (list, tuple)) and len(raw) >= 3:
        return [max(0, min(255, int(round(float(raw[i]))))) for i in range(3)]
    if isinstance(raw, str):
        s = raw.strip().lstrip('#')
        if len(s) == 3:
            s = ''.join(ch * 2 for ch in s)
        if len(s) == 6:
            return [int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)]
    return [255, 255, 255]


def _rasterize_stroke_mask(im_size, points, size):
    w, h = im_size
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    if not len(pts) or not np.all(np.isfinite(pts)):
        raise ValueError('พิกัดเส้นแปรงไม่ถูกต้อง')
    diam = max(1, min(200, int(round(float(size)))))
    rad = max(0.5, diam / 2.0)
    pad = int(math.ceil(rad)) + 4
    lo = np.floor(pts.min(axis=0)).astype(int) - pad
    hi = np.ceil(pts.max(axis=0)).astype(int) + pad + 1
    x0 = max(0, min(w - 1, int(lo[0])))
    y0 = max(0, min(h - 1, int(lo[1])))
    x1 = max(x0 + 1, min(w, int(hi[0])))
    y1 = max(y0 + 1, min(h, int(hi[1])))
    bw, bh = x1 - x0, y1 - y0
    if bw * bh > 12_000_000:
        raise ValueError('เส้นแปรงยาวเกินขนาดสูงสุดในครั้งเดียว กรุณาลากสั้นลง')
    mask = np.zeros((bh, bw), dtype=np.uint8)
    local_pts = np.rint(pts - np.array([x0, y0], dtype=np.float64)).astype(np.int32)
    # Hardness 100%: crisp opaque circular stroke with zero soft falloff
    r_int = max(0, int(round(diam / 2.0)))
    if len(local_pts) == 1:
        if diam <= 1:
            px, py = int(local_pts[0][0]), int(local_pts[0][1])
            if 0 <= px < bw and 0 <= py < bh:
                mask[py, px] = 255
        else:
            cv2.circle(mask, (int(local_pts[0][0]), int(local_pts[0][1])), max(1, r_int), 255, -1, lineType=cv2.LINE_8)
    else:
        cv2.polylines(mask, [local_pts], False, 255, thickness=diam, lineType=cv2.LINE_8)
        if diam > 1:
            for pt in (local_pts[0], local_pts[-1]):
                cv2.circle(mask, (int(pt[0]), int(pt[1])), max(1, r_int), 255, -1, lineType=cv2.LINE_8)
    if not np.any(mask):
        return None
    return [x0, y0, x1, y1], mask, diam


def _render_brush_stroke_patch(im_size, points, size, color_rgb):
    raster = _rasterize_stroke_mask(im_size, points, size)
    if raster is None:
        return None
    box, mask, diam = raster
    bh, bw = mask.shape
    fill = np.empty((bh, bw, 3), dtype=np.uint8)
    fill[:, :] = np.asarray(color_rgb, dtype=np.uint8)
    patch = encode_patch(box, Image.fromarray(fill, mode='RGB'), mask, method='brush', bubble_id='')
    patch['patch_id'] = uuid.uuid4().hex
    patch['hardness'] = 100
    patch['color'] = list(color_rgb)
    patch['size'] = diam
    return patch


def _render_eraser_stroke_patch(orig_im, points, size):
    """Build an opaque RGB patch copying Original Image pixels inside the erased stroke mask.

    Ensures restored regions show exact Original Image RGB pixels in Clean, JPG, PNG, and PSD
    even when the bottom Original Image layer is hidden (zero transparent holes).
    """
    raster = _rasterize_stroke_mask(orig_im.size, points, size)
    if raster is None:
        return None
    box, mask, diam = raster
    orig_crop = orig_im.crop((box[0], box[1], box[2], box[3])).convert('RGB')
    patch = encode_patch(box, orig_crop, mask, method='eraser', bubble_id='')
    patch['patch_id'] = uuid.uuid4().hex
    patch['hardness'] = 100
    patch['mode'] = 'restore_original'
    patch['size'] = diam
    return patch


def _make_empty_freehand_region(source):
    w = max(1, min(2, source.width))
    h = max(1, min(2, source.height))
    return CleanRegion(
        box=[0, 0, w, h],
        image=source.crop((0, 0, w, h)),
        mask=np.zeros((h, w), dtype=np.uint8),
        safe=np.full((h, w), 255, dtype=np.uint8),
        boundary_found=False,
        manual_edited=True,
    )


def _get_or_init_freehand_session(key, n, im):
    skey = (key, n, FREEHAND_MASK_ID)
    sess = mask_sessions.get(skey)
    if sess is None:
        # `source` is strictly read-only (only .crop() is called on it); avoid copying 720x12000 RGB buffers!
        src = im
        sess = {
            'region': _make_empty_freehand_region(src),
            'source': src,
            'undo': [],
            'preview_patch': None,
            'freehand': True,
            'has_strokes': False,
        }
        mask_sessions[skey] = sess
    return sess


def _paint_on_freehand_region(sess, points, radius, erase=False):
    pts = np.asarray(points, np.int32).reshape(-1, 2)
    if not len(pts):
        return
    source = sess['source']
    r = max(1, min(128, int(radius)))
    reg = sess['region']
    if not sess.get('has_strokes'):
        if erase:
            return
        pad = max(128, r * 3)
        lo = pts.min(axis=0) - pad
        hi = pts.max(axis=0) + pad + 1
        x0 = max(0, int(lo[0]))
        y0 = max(0, int(lo[1]))
        x1 = min(source.width, max(x0 + 2, int(hi[0])))
        y1 = min(source.height, max(y0 + 2, int(hi[1])))
        bw, bh = max(1, x1 - x0), max(1, y1 - y0)
        reg = CleanRegion(
            box=[x0, y0, x0 + bw, y0 + bh],
            image=source.crop((x0, y0, x0 + bw, y0 + bh)),
            mask=np.zeros((bh, bw), dtype=np.uint8),
            safe=np.full((bh, bw), 255, dtype=np.uint8),
            boundary_found=False,
            manual_edited=True,
            context_pad=0,
            feather_px=0,
        )
        sess['region'] = reg
        sess['has_strokes'] = True
    elif not erase:
        pad = max(128, r * 2)
        x, y, right, bottom = reg.box
        lo = pts.min(axis=0) - pad
        hi = pts.max(axis=0) + pad + 1
        box = [
            max(0, min(x, int(lo[0]))),
            max(0, min(y, int(lo[1]))),
            min(source.width, max(right, int(hi[0]))),
            min(source.height, max(bottom, int(hi[1]))),
        ]
        if box != reg.box:
            padding = ((y - box[1], box[3] - bottom), (x - box[0], box[2] - right))
            reg.mask = np.pad(reg.mask, padding, mode='constant', constant_values=0)
            reg.safe = np.pad(reg.safe, padding, mode='constant', constant_values=255)
            reg.box = box
            reg.image = source.crop(tuple(box))
    local_pts = pts - np.asarray(reg.box[:2], np.int32)
    val = 0 if erase else 255
    cv2.polylines(reg.mask, [local_pts], False, val, 2 * r)
    for pt in (local_pts[0], local_pts[-1]):
        cv2.circle(reg.mask, tuple(pt), r, val, -1)
    reg.manual_edited = True


def _paint_on_region(reg, points, radius, erase=False, source=None):
    pts=np.asarray(points,np.int32).reshape(-1,2)
    if not len(pts):return
    r=max(1,min(128,int(radius)))
    if source is not None and not erase:
        x,y,right,bottom=reg.box
        lo=pts.min(axis=0)-r
        hi=pts.max(axis=0)+r+1
        box=[max(0,min(x,int(lo[0]))),max(0,min(y,int(lo[1]))),
             min(source.width,max(right,int(hi[0]))),min(source.height,max(bottom,int(hi[1])))]
        if box!=reg.box:
            padding=((y-box[1],box[3]-bottom),(x-box[0],box[2]-right))
            reg.mask=np.pad(reg.mask,padding)
            reg.safe=np.pad(reg.safe,padding)
            reg.box=box
            reg.image=source.crop(tuple(box))
    pts=pts-np.asarray(reg.box[:2],np.int32)
    def stroke(mask,value):
        cv2.polylines(mask,[pts],False,value,2*r)
        for pt in (pts[0],pts[-1]):cv2.circle(mask,tuple(pt),r,value,-1)
    stroke(reg.mask,0 if erase else 255)
    if source is not None and not erase:stroke(reg.safe,255)
    reg.mask[reg.safe==0]=0
    reg.manual_edited=True


def _overlay_mask(im, reg):
    im.paste((139, 92, 246), reg.box, Image.fromarray((reg.mask * 0.58).astype('uint8')))
    if np.any(reg.safe):
        contours, _ = cv2.findContours(reg.safe, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if contours:
            edge = np.zeros_like(reg.safe)
            cv2.drawContours(edge, contours, -1, 255, 2)
            im.paste((56, 189, 248), reg.box, Image.fromarray((edge * 0.85).astype('uint8')))


@app.get('/api/{key}/image/{n}')
def image(key: str, n: int, view: str = 'original', bid: str = '', preview: int = 0):
    pages, masks = load(key)
    page, _ = find(pages, n, None)
    headers = {'Cache-Control': 'no-store'}
    if view in ('original', 'thai', 'clean'):
        norm_view = 'original' if view == 'original' else 'clean'
        use_fast_jpeg = bool(preview) and (_page_image_size(page)[0] * _page_image_size(page)[1] >= 2_500_000)
        fmt_tag = 'jpg' if use_fast_jpeg else 'png'
        img_ck = (str(ROOT.resolve()), key, n, norm_view, fmt_tag, _page_image_state_sig(page, norm_view))
        with _cache_lock:
            cached = _IMAGE_BYTES_CACHE.get(img_ck)
            if cached is not None:
                _IMAGE_BYTES_CACHE[img_ck] = _IMAGE_BYTES_CACHE.pop(img_ck)
                return Response(cached[0], media_type=cached[1], headers=headers)
        im = _page_original_image_ro(page) if norm_view == 'original' else _page_clean_image_ro(page)
        buf = io.BytesIO()
        if use_fast_jpeg:
            im.convert('RGB').save(buf, 'JPEG', quality=94, subsampling=0)
            media_type = 'image/jpeg'
        else:
            im.save(buf, 'PNG', compress_level=1)
            media_type = 'image/png'
        data = buf.getvalue()
        with _cache_lock:
            _IMAGE_BYTES_CACHE.pop(img_ck, None)
            _IMAGE_BYTES_CACHE[img_ck] = (data, media_type)
            while len(_IMAGE_BYTES_CACHE) > _MAX_IMAGE_BYTES_CACHE:
                _IMAGE_BYTES_CACHE.pop(next(iter(_IMAGE_BYTES_CACHE)))
        return Response(data, media_type=media_type, headers=headers)
    if view == 'mask':
        im = _page_clean_base_image(page)
        for b in page.bubbles:
            reg = decode_region(masks[b.id]) if b.id in masks else auto_region(im, b)
            if reg is None:
                continue
            im.paste((109, 85, 240), reg.box, Image.fromarray((reg.mask * 0.55).astype('uint8')))
    elif view in ('mask_base','mask_alpha','mask_draft') and bid in (FREEHAND_MASK_ID, ''):
        base = _page_clean_image(page)
        sess = mask_sessions.get((key, n, FREEHAND_MASK_ID))
        if view == 'mask_alpha':
            alpha_im = Image.new('RGBA', base.size)
            if sess is not None and sess.get('has_strokes') and np.any(sess['region'].mask):
                reg = sess['region']
                overlay = Image.new('RGBA', reg.image.size, (139, 92, 246))
                overlay.putalpha(Image.fromarray(reg.mask))
                alpha_im.paste(overlay, reg.box[:2])
            im = alpha_im
        elif view == 'mask_draft':
            if sess is not None and sess.get('has_strokes') and np.any(sess['region'].mask):
                _overlay_mask(base, sess['region'])
            im = base
        else:
            im = base
    elif view == 'mask_preview' and bid in (FREEHAND_MASK_ID, ''):
        base = _page_clean_image(page)
        sess = mask_sessions.get((key, n, FREEHAND_MASK_ID))
        preview_patches = sess.get('preview_patches') if sess else None
        preview_patch = sess.get('preview_patch') if sess else None
        if preview_patches:
            im = compose_page(base, preview_patches)
        elif preview_patch:
            im = compose_page(base, [preview_patch])
        else:
            im = base
    elif view in ('mask_base','mask_alpha','mask_draft') and bid:
        clean_src = _page_clean_base_image(page)
        other = [pt for pt in page.clean_patches if pt.get('bubble_id') != bid]
        base = compose_page(clean_src, other) if other else clean_src.copy()
        sess = mask_sessions.get((key, n, bid))
        if sess is not None:
            reg = sess['region']
        else:
            _, b = find(pages, n, bid)
            reg = decode_region(masks[b.id]) if b.id in masks else prepare_region(base, b)
        if view=='mask_alpha':
            base=Image.new('RGBA',clean_src.size)
            overlay=Image.new('RGBA',reg.image.size,(139,92,246))
            overlay.putalpha(Image.fromarray(reg.mask))
            base.paste(overlay,reg.box[:2])
        elif view=='mask_draft':
            _overlay_mask(base,reg)
        im=base
    elif view == 'mask_preview' and bid:
        clean_src = _page_clean_base_image(page)
        other = [pt for pt in page.clean_patches if pt.get('bubble_id') != bid]
        sess = mask_sessions.get((key, n, bid))
        preview_patch = sess.get('preview_patch') if sess else None
        patches = other + ([preview_patch] if preview_patch else [])
        im = compose_page(clean_src, patches) if patches else clean_src
    else:
        im = _page_original_image(page)
    buf = io.BytesIO()
    im.save(buf, 'PNG', compress_level=1)
    return Response(buf.getvalue(), media_type='image/png', headers=headers)


def _clip_bubble_box(raw, im, allow_outside=False):
    if not isinstance(raw, list) or len(raw) != 4:
        raise ValueError('พิกัดกรอบไม่ถูกต้อง')
    vals = [float(v) for v in raw]
    if not all(map(math.isfinite, vals)):
        raise ValueError('พิกัดกรอบไม่ถูกต้อง')
    x0, x1 = sorted((vals[0], vals[2]))
    y0, y1 = sorted((vals[1], vals[3]))
    if allow_outside:
        margin_x = max(im.width * 2, 2000)
        margin_y = max(im.height * 2, 2000)
        x0 = max(-margin_x, min(im.width + margin_x, int(round(x0))))
        y0 = max(-margin_y, min(im.height + margin_y, int(round(y0))))
        x1 = max(-margin_x, min(im.width + margin_x, int(round(x1))))
        y1 = max(-margin_y, min(im.height + margin_y, int(round(y1))))
    else:
        x0 = max(0, min(im.width - 1, int(round(x0))))
        y0 = max(0, min(im.height - 1, int(round(y0))))
        x1 = max(0, min(im.width, int(round(x1))))
        y1 = max(0, min(im.height, int(round(y1))))
    if x1 - x0 < 8 or y1 - y0 < 8:
        raise ValueError('กรอบเล็กเกินไป (ต้องกว้าง/สูงอย่างน้อย 8 px)')
    return [x0, y0, x1, y1]


def _default_editor_box(b, layer, im):
    """Full-bubble transform frame centered on text layout with generous padding so borders/handles never cut Thai text."""
    x0, y0, x1, y1 = layer['box']
    bx0, by0, bx1, by1 = b.box
    fs = float(layer.get('font_size', 24) or 24)
    pad_x = max(16.0, fs * 0.45)
    pad_y = max(20.0, fs * 0.65)
    cx = (x0 + x1) / 2.0
    cy = (y0 + y1) / 2.0
    tw, th = layer.get('text_size', (x1 - x0, y1 - y0))
    full_w = min(float(im.width), max(float(bx1 - bx0), float(tw) + 2.0 * pad_x))
    full_h = min(float(im.height), max(float(by1 - by0), float(th) + 2.0 * pad_y))
    full_w = min(full_w, 2*cx, 2*(im.width-cx))
    full_h = min(full_h, 2*cy, 2*(im.height-cy))
    return [cx - full_w / 2.0, cy - full_h / 2.0, cx + full_w / 2.0, cy + full_h / 2.0]


def _can_fast_update_existing_text_layer(b, d):
    """True when editing translation on an existing laid-out text_layer (PSD, MTP, or Image+OCR) can skip full image load & OpenCV."""
    if d.get('relayout'):
        return False
    previous = getattr(b, 'text_layer', None)
    if isinstance(previous, dict) and previous:
        if previous.get('font_size') and (previous.get('editor_box') or previous.get('box')):
            return True
    # Direct fast creation when caller already supplies explicit box + font_size (e.g. inline Type tool or #thai first edit)
    if ('box' in d) and ('font_size' in d):
        raw_box = d.get('box')
        if isinstance(raw_box, (list, tuple)) and len(raw_box) == 4:
            return True
    return False


def text_update(im, page, b, d, font_preset=None):
    prev_translation = str(b.translation or '')
    prev_layer_text = str((b.text_layer or {}).get('text') or '')
    if 'bubble_box' in d:
        b.box = _clip_bubble_box(d['bubble_box'], im, allow_outside=True)
        b.quad = []
        b.visual_center = []
        if b.text_layer:
            b.text_layer['bubble_box'] = list(b.box)
            b.text_layer['bubble_quad'] = []
    for k in ('text', 'translation', 'frame_type', 'font_choice'):
        if k in d:
            setattr(b, k, d[k])
    if 'ocr_low_conf' in d:
        b.ocr_low_conf = bool(d['ocr_low_conf'])
    elif 'text' in d or 'translation' in d:
        b.ocr_low_conf = False
    if 'rotation' in d:
        raw_rot = d.get('rotation')
        if raw_rot is None or raw_rot == '':
            b.custom_rotation = None
        else:
            rot_val = float(raw_rot)
            if not math.isfinite(rot_val) or not -180 <= rot_val <= 180:
                raise ValueError('องศาการหมุนไม่ถูกต้อง')
            b.custom_rotation = round(rot_val, 2) if abs(rot_val) >= 0.05 else 0.0
    font_synced = False
    manual_font_set = 'font_choice' in d
    if 'frame_type' in d:
        b.frame_type_locked = True
        if not manual_font_set and not d.get('preserve_font'):
            active_preset = str(d.get('font_preset') or font_preset or default_preset_name())
            chosen_font, _ = resolve_preset_font(active_preset, b.frame_type)
            b.font_choice = chosen_font
            font_synced = True
    if manual_font_set or font_synced:
        b.manual_font = manual_font_set
    if not b.translation.strip():
        b.text_layer = {}
        return
    if 'bubble_box' in d and not any(
        k in d
        for k in (
            'translation',
            'font_choice',
            'frame_type',
            'box',
            'rotation',
            'font_size',
            'alignment',
            'wrapped',
            'color',
            'color_spans',
            'style_spans',
            'hidden',
            'style',
        )
    ):
        return
    previous = b.text_layer
    layer = previous
    used_fast_path = False
    if not layer or 'translation' in d:
        new_norm = (b.translation or '').strip().replace('\r\n', '\n').replace('\r', '\n')
        merged_to_single_line = (
            'translation' in d
            and ('\n' not in new_norm)
            and (bool(d.get('prefer_single_line')) or ('\n' in prev_translation) or ('\n' in prev_layer_text))
        )
        prev_ed_box = (previous or {}).get('editor_box')
        ed_width = 0.0
        if isinstance(prev_ed_box, list) and len(prev_ed_box) == 4:
            ed_width = max(0.0, float(prev_ed_box[2]) - float(prev_ed_box[0]))
        if _can_fast_update_existing_text_layer(b, d):
            # Fast targeted update: wrap/measure text only — ZERO 720x12000 image load, ZERO OpenCV prepare_region!
            used_fast_path = True
            layer = _fast_copy_dict(previous) if (isinstance(previous, dict) and previous) else {}
            eff_choice = normalize_font_choice(b.font_choice or layer.get('font_choice') or FONT_NAME)
            cur_fs = float(d.get('font_size', layer.get('font_size', 24)) or 24)
            ref_rect = d.get('box') if (isinstance(d.get('box'), list) and len(d.get('box')) == 4) else (prev_ed_box or layer.get('box') or b.box)
            max_w_hint = max(32.0, float(ref_rect[2]) - float(ref_rect[0]) - max(16.0, cur_fs * 0.4))
            wrapped_res = fast_wrap_existing_text(
                b.translation,
                eff_choice,
                cur_fs,
                max_w_hint,
                prefer_single_line=merged_to_single_line,
                shape=bubble_shape_for_frame(b),
            )
            if wrapped_res is not None:
                info = wrapped_res['info']
                b.font_choice = info.choice
                layer['font'] = info.postscript
                if info.choice != FONT_NAME:
                    layer['font_choice'] = info.choice
                else:
                    layer.pop('font_choice', None)
                layer['text'] = wrapped_res['text']
                layer['translation'] = b.translation
                layer['wrapped'] = wrapped_res['text']
                layer['font_size'] = cur_fs
                layer['leading'] = round(cur_fs * 1.2)
                layer['auto_leading'] = True
                if not isinstance(layer.get('color'), list) or len(layer['color']) != 3:
                    layer['color'] = list(d['color']) if (isinstance(d.get('color'), list) and len(d['color']) == 3) else [0, 0, 0]
                if not isinstance(layer.get('bubble_box'), list) or len(layer['bubble_box']) != 4:
                    layer['bubble_box'] = list(b.box)
                if not isinstance(layer.get('box'), list) or len(layer['box']) != 4:
                    layer['box'] = [float(v) for v in ref_rect]
                if not isinstance(layer.get('editor_box'), list) or len(layer['editor_box']) != 4:
                    layer['editor_box'] = [float(v) for v in ref_rect]
                if 'box' not in d and isinstance(prev_ed_box, list) and len(prev_ed_box) == 4:
                    ped = list(prev_ed_box)
                    pw, ph = ped[2] - ped[0], ped[3] - ped[1]
                    pad_xy = max(12.0, round(cur_fs * 0.25))
                    nw = max(pw, wrapped_res['width'] + pad_xy * 2.0)
                    nh = max(ph, wrapped_res['height'] + pad_xy * 2.0)
                    if nw > pw + 0.5 or nh > ph + 0.5:
                        pcx = (ped[0] + ped[2]) / 2.0
                        pcy = (ped[1] + ped[3]) / 2.0
                        layer['editor_box'] = [pcx - nw / 2.0, pcy - nh / 2.0, pcx + nw / 2.0, pcy + nh / 2.0]
            else:
                layer.setdefault('text', b.translation)
                layer.setdefault('translation', b.translation)
                layer.setdefault('font_size', cur_fs)
                layer.setdefault('leading', round(cur_fs * 1.2))
                layer.setdefault('auto_leading', True)
                layer.setdefault('color', list(d['color']) if (isinstance(d.get('color'), list) and len(d['color']) == 3) else [0, 0, 0])
                layer.setdefault('bubble_box', list(b.box))
            if isinstance(previous, dict) and previous.get('color_spans') and 'color_spans' not in d and 'style_spans' not in d:
                layer['color_spans'] = remap_color_spans(
                    previous.get('color_spans'),
                    prev_layer_text or prev_translation,
                    layer.get('text') or b.translation,
                )
        else:
            clean_work = _page_clean_image_ro(page)
            psd_pref = float(
                (previous or {}).get('psd_font_size')
                or (previous or {}).get('font_size')
                or 0
            ) if (previous and (previous.get('psd_imported') or getattr(b, 'engine', '') == 'PSD')) else 0.0
            prev_manual_sz = None
            if previous and (previous.get('manual_position') or previous.get('manual_size') or previous.get('psd_imported')) and previous.get('font_size'):
                prev_manual_sz = int(round(float(previous['font_size'])))
            cached_ir = _cached_interior_region(page, clean_work, b)
            layer = layout_text(
                clean_work, b, original=im, cleaned=clean_work,
                custom_size=prev_manual_sz,
                page_bubbles=page.bubbles,
                interior_region=cached_ir,
                preferred_size=psd_pref,
                prefer_single_line=merged_to_single_line,
                editor_width=ed_width,
            )
            if (previous.get('manual_position') or previous.get('manual_size') or previous.get('psd_imported')) and previous.get('editor_box'):
                new_text_box = layer.get('box')
                if previous.get('manual_position'):
                    layer['manual_position'] = True
                if previous.get('manual_size'):
                    layer['manual_size'] = True
                if previous.get('psd_imported'):
                    layer['psd_imported'] = True
                for field in ('editor_box', 'rotation', 'alignment', 'color', 'hidden', 'font_size', 'psd_font_size', 'psd_font_size_pt', 'psd_dpi'):
                    if field in previous:
                        layer[field] = previous[field]
                # If new text / line breaks grew larger than old editor_box, expand around existing center.
                if 'box' not in d and isinstance(new_text_box, list) and len(new_text_box) == 4:
                    ped = list(previous['editor_box'])
                    pw, ph = ped[2] - ped[0], ped[3] - ped[1]
                    fs_cur = float(layer.get('font_size', 24) or 24)
                    pad_xy = max(12.0, round(fs_cur * 0.25))
                    nw = max(pw, float(new_text_box[2] - new_text_box[0]) + pad_xy * 2.0)
                    nh = max(ph, float(new_text_box[3] - new_text_box[1]) + pad_xy * 2.0)
                    if nw > pw + 0.5 or nh > ph + 0.5:
                        pcx = (ped[0] + ped[2]) / 2.0
                        pcy = (ped[1] + ped[3]) / 2.0
                        layer['editor_box'] = [pcx - nw / 2.0, pcy - nh / 2.0, pcx + nw / 2.0, pcy + nh / 2.0]
            if previous.get('manual_effects'):
                for field in ('stroke', 'gradient', 'color_overlay', 'outer_glow', 'motion_blur', 'manual_effects'):
                    if field in previous:
                        layer[field] = previous[field]
            if previous and previous.get('color_spans') and 'color_spans' not in d and 'style_spans' not in d:
                layer['color_spans'] = remap_color_spans(
                    previous.get('color_spans'),
                    prev_layer_text or prev_translation,
                    layer.get('text') or b.translation,
                )
    elif manual_font_set or font_synced:
        # Update font immediately on existing text_layer without resetting user's editor_box or font_size!
        info = resolve_font(normalize_font_choice(b.font_choice or FONT_NAME))
        b.font_choice = info.choice
        layer['font'] = info.postscript
        if info.choice != FONT_NAME:
            layer['font_choice'] = info.choice
        else:
            layer.pop('font_choice', None)
    if manual_font_set:
        layer['manual_font'] = True
    elif font_synced:
        layer['manual_font'] = False
    if 'box' in d:
        rect = list(map(float, d['box']))
    else:
        old = layer.get('editor_box')
        if old is None:
            old = _default_editor_box(b, layer, im)
        rect = list(map(float, old))
    x, y, r, bt = rect
    if not all(map(math.isfinite, rect)) or r <= x or bt <= y:
        raise ValueError('ขนาดกรอบไม่ถูกต้อง')
    default_angle = layer.get('rotation')
    if default_angle is None and b.custom_rotation is not None:
        default_angle = b.custom_rotation
    angle = float(d.get('rotation', default_angle or 0))
    size = float(d.get('font_size', layer['font_size']))
    align = d.get('alignment', layer.get('alignment', 'center'))
    if not -180 <= angle <= 180 or not 6 <= size <= 1000 or align not in ('left', 'center', 'right'):
        raise ValueError('รูปแบบข้อความไม่ถูกต้อง')
    w, h = r - x, bt - y
    max_span = max(float(max(im.width, im.height)) * 8.0, 12000.0)
    if w > max_span or h > max_span:
        raise ValueError('ขนาดกรอบข้อความใหญ่เกินกำหนด')
    cs, sn = abs(math.cos(math.radians(angle))), abs(math.sin(math.radians(angle)))
    rw, rh = w * cs + h * sn, w * sn + h * cs
    tw_fit, th_fit = w, h
    # Preserve exact user-dragged coordinates even when extending outside image edges (Photoshop-style).
    rect = [x, y, r, bt]
    # Keep visual text center anchor invariant when editing font_choice / font_size / styles
    # without moving the box center (prevents zero-offset snap / warp on /edit response!).
    anchor_dx = 0.0
    anchor_dy = 0.0
    prev_box_raw = previous.get('box') if isinstance(previous, dict) else None
    prev_ed_raw = previous.get('editor_box') if isinstance(previous, dict) else None
    if (
        isinstance(prev_box_raw, (list, tuple)) and len(prev_box_raw) == 4
        and isinstance(prev_ed_raw, (list, tuple)) and len(prev_ed_raw) == 4
        and ('translation' not in d or used_fast_path)
    ):
        old_ed_cx = (float(prev_ed_raw[0]) + float(prev_ed_raw[2])) * 0.5
        old_ed_cy = (float(prev_ed_raw[1]) + float(prev_ed_raw[3])) * 0.5
        new_ed_cx = (x + r) * 0.5
        new_ed_cy = (y + bt) * 0.5
        if ('box' not in d) or (abs(new_ed_cx - old_ed_cx) < 0.5 and abs(new_ed_cy - old_ed_cy) < 0.5):
            old_bx_cx = (float(prev_box_raw[0]) + float(prev_box_raw[2])) * 0.5
            old_bx_cy = (float(prev_box_raw[1]) + float(prev_box_raw[3])) * 0.5
            anchor_dx = old_bx_cx - old_ed_cx
            anchor_dy = old_bx_cy - old_ed_cy
    if abs(angle) < 1e-6:
        box_aabb = [x + anchor_dx, y + anchor_dy, r + anchor_dx, bt + anchor_dy]
    else:
        cx = (x + r) / 2.0 + anchor_dx
        cy = (y + bt) / 2.0 + anchor_dy
        box_aabb = [
            cx - rw / 2.0,
            cy - rh / 2.0,
            cx + rw / 2.0,
            cy + rh / 2.0,
        ]
    layer.update(
        box=box_aabb,
        editor_box=rect,
        font_size=size,
        rotation=angle,
        custom_rotation=angle,
        alignment=align,
        auto_leading=True,
        text_size=[tw_fit, th_fit],
        custom_size=round(size),
    )
    if 'box' in d:
        layer['manual_position'] = True
    if 'font_size' in d:
        layer['manual_size'] = True
    if 'manual_newlines' in d:
        layer['manual_newlines'] = bool(d['manual_newlines'])
    elif 'translation' in d:
        tr_clean = str(b.translation or '').strip().replace('\r\n', '\n').replace('\r', '\n')
        if '\n' in tr_clean:
            layer['manual_newlines'] = True
        elif d.get('prefer_single_line'):
            layer['manual_newlines'] = False
    if 'wrapped' in d and d['wrapped'] is not None:
        wrapped = str(d['wrapped'])
        w_compact = ''.join(wrapped.split())
        valid_targets = {''.join(b.translation.split())}
        if layer.get('text'):
            valid_targets.add(''.join(str(layer['text']).split()))
        if w_compact not in valid_targets:
            raise ValueError('ข้อความพรีวิวไม่ตรงกับคำแปล')
        old_wrapped = str(layer.get('text') or '')
        layer['text'] = wrapped
        layer['wrapped'] = wrapped
        if layer.get('color_spans') and 'color_spans' not in d and 'style_spans' not in d:
            layer['color_spans'] = remap_color_spans(layer['color_spans'], old_wrapped, wrapped)
    b.custom_size = round(size)
    b.custom_rotation = angle
    for k in ('color', 'hidden'):
        if k in d:
            layer[k] = d[k]
    if 'style' in d:
        layer.update(effects(d['style']), manual_effects=True)
        if isinstance(d['style'], dict) and 'color_spans' not in d and 'style_spans' not in d:
            raw_style_spans = d['style'].get('color_spans') if 'color_spans' in d['style'] else d['style'].get('style_spans')
            if raw_style_spans is not None:
                layer['color_spans'] = normalize_color_spans(raw_style_spans, len(str(layer.get('text') or '')))
    if 'color_spans' in d or 'style_spans' in d:
        raw_in_spans = d['color_spans'] if 'color_spans' in d else d['style_spans']
        layer['color_spans'] = normalize_color_spans(raw_in_spans, len(str(layer.get('text') or '')))
    elif layer.get('color_spans'):
        layer['color_spans'] = normalize_color_spans(layer['color_spans'], len(str(layer.get('text') or '')))
    validate_layer(layer)
    b.text_layer = layer


def reader(lang='ko+en', engine='auto', neural=True, type_scan=False):
    global pipeline
    if lang not in VALID_OCR_LANGS:
        raise ValueError(f'ไม่รองรับภาษา OCR: {lang}')
    if engine not in VALID_OCR_ENGINES:
        raise ValueError(f'ไม่รองรับโมเดล OCR: {engine}')
    key = (engine, lang, bool(neural), bool(type_scan))
    pipe = pipelines.get(key)
    if pipe is None:
        pipe = core.LocalPipeline(
            get_ocr_cache(),
            mode=engine,
            lang=lang,
            gpu=core._auto_gpu_default(),
            neural=bool(neural),
            retry=False,
            fast=True,
            bubble_only=True,
            type_scan=bool(type_scan),
            prefer_rapid=True,
            log=print,
            cancel=cancel,
        )
        pipelines[key] = pipe
    if key == ('auto', 'ko+en', True, False):
        pipeline = pipe
    return pipe


def _filter_ocr_bubbles(bubbles):
    """Drop empty / 0%-confidence false-positive detections from auto OCR."""
    return [b for b in bubbles if (b.text or '').strip() and float(getattr(b, 'score', 0) or 0) > 0]


def _ocr_single_bubble_rapid(im, b, lang='ko+en', rotation=None):
    """Run oriented deskew + local multi-pass RapidOCR on a single bubble."""
    if rotation is not None and rotation != '':
        try:
            rot_val = float(rotation)
            if math.isfinite(rot_val) and -180 <= rot_val <= 180:
                b.custom_rotation = round(rot_val, 2) if abs(rot_val) >= 0.05 else 0.0
                if isinstance(b.text_layer, dict) and b.text_layer:
                    b.text_layer['rotation'] = b.custom_rotation
                    b.text_layer['custom_rotation'] = b.custom_rotation
        except (TypeError, ValueError):
            pass
    pipe = reader(lang=lang, engine='rapid', neural=False, type_scan=False)
    txt, conf, _low = pipe.ocr_bubble_smart(im, b)
    return txt, conf


def _make_verifier(reg):
    def verify(result):
        pipe = reader(lang='ko+en', engine='auto', neural=False, type_scan=False)
        lines = pipe.read(next(pipe.iter_engines()), result, 'studio-clean')
        return [
            dict(
                box=[
                    v.box[0] + reg.box[0],
                    v.box[1] + reg.box[1],
                    v.box[2] + reg.box[0],
                    v.box[3] + reg.box[1],
                ],
                text=v.text,
            )
            for v in lines
        ]

    return verify


def _get_or_init_mask_session(key, n, im, b, masks):
    skey = (key, n, b.id)
    sess = mask_sessions.get(skey)
    if sess is None:
        reg = decode_region(masks[b.id]) if b.id in masks else prepare_region(im, b)
        sess = {'region': reg, 'source':im, 'undo': [], 'preview_patch': None}
        mask_sessions[skey] = sess
    return sess


def _shift_box(box, dx, dy, round_int=False):
    if not isinstance(box, list) or len(box) != 4:
        return box
    vals = [float(box[0]) + dx, float(box[1]) + dy, float(box[2]) + dx, float(box[3]) + dy]
    return [int(round(v)) for v in vals] if round_int else [round(v, 2) for v in vals]


def _shift_points(pts, dx, dy):
    if not isinstance(pts, list):
        return pts
    out = []
    for pt in pts:
        if isinstance(pt, (list, tuple)) and len(pt) >= 2:
            out.append([round(float(pt[0]) + dx, 2), round(float(pt[1]) + dy, 2)])
        else:
            out.append(pt)
    return out


def _box_intersects(box, x1, y1, x2, y2):
    if not isinstance(box, list) or len(box) != 4:
        return False
    bx0, by0, bx1, by1 = float(box[0]), float(box[1]), float(box[2]), float(box[3])
    if bx0 > bx1:
        bx0, bx1 = bx1, bx0
    if by0 > by1:
        by0, by1 = by1, by0
    return min(bx1, x2) > max(bx0, x1) and min(by1, y2) > max(by0, y1)


MAX_CROP_SIZE = 30000


def _normalize_crop_fill_mode(raw) -> str:
    mode = str(raw or 'white').strip().lower()
    return mode if mode in ('white', 'black', 'edge') else 'white'


def _clamp_crop_span(a: int, b: int, img_dim: int, min_size: int, max_size: int) -> tuple[int, int]:
    if b - a < min_size:
        b = a + min_size
    if b - a > max_size:
        excess = (b - a) - max_size
        # Prefer trimming expansion beyond [0, img_dim] first so the image overlap stays preserved
        left_out = max(0, -a)
        right_out = max(0, b - img_dim)
        total_out = left_out + right_out
        if total_out > 0:
            trim_l = min(left_out, int(round(excess * (left_out / total_out))))
            trim_r = min(right_out, excess - trim_l)
            rem = excess - trim_l - trim_r
            if rem > 0:
                extra_l = min(left_out - trim_l, rem)
                trim_l += extra_l
                rem -= extra_l
            if rem > 0:
                extra_r = min(right_out - trim_r, rem)
                trim_r += extra_r
                rem -= extra_r
            a += trim_l
            b -= trim_r
        if b - a > max_size:
            b = a + max_size
    return a, b


def _clamp_crop_rect(d, width, height, min_size=16, max_size=MAX_CROP_SIZE):
    if width < 1 or height < 1:
        raise ValueError(f'ขนาดภาพไม่ถูกต้อง ({width}×{height} px)')
    if 'x1' in d and 'y1' in d and 'x2' in d and 'y2' in d:
        raw = [float(d['x1']), float(d['y1']), float(d['x2']), float(d['y2'])]
        if not all(map(math.isfinite, raw)):
            raise ValueError('พิกัด Crop ไม่ถูกต้อง')
        rx1, rx2 = sorted((raw[0], raw[2]))
        ry1, ry2 = sorted((raw[1], raw[3]))
    else:
        for field in ('x', 'y', 'width', 'height'):
            if field not in d:
                raise ValueError('กรุณาระบุพิกัด Crop (x, y, width, height)')
        rx1 = float(d['x'])
        ry1 = float(d['y'])
        rw = float(d['width'])
        rh = float(d['height'])
        if not all(map(math.isfinite, (rx1, ry1, rw, rh))):
            raise ValueError('พิกัด Crop ไม่ถูกต้อง')
        rx2 = rx1 + rw
        ry2 = ry1 + rh
        if rx1 > rx2:
            rx1, rx2 = rx2, rx1
        if ry1 > ry2:
            ry1, ry2 = ry2, ry1
    x1, x2 = _clamp_crop_span(int(round(rx1)), int(round(rx2)), width, min_size, max_size)
    y1, y2 = _clamp_crop_span(int(round(ry1)), int(round(ry2)), height, min_size, max_size)
    if x2 - x1 < min_size or y2 - y1 < min_size:
        raise ValueError(f'พื้นที่ Crop ต้องมีขนาดอย่างน้อย {min_size}×{min_size} px')
    return x1, y1, x2, y2


def _sample_edge_median_rgb(rgb_im: Image.Image, side: str, lo: int, hi: int, band: int = 4) -> tuple[int, int, int]:
    w, h = rgb_im.size
    if w <= 0 or h <= 0:
        return (255, 255, 255)
    b = max(1, min(band, w if side in ('left', 'right') else h))
    if side == 'top':
        x0 = max(0, min(w - 1, lo))
        x1 = max(x0 + 1, min(w, hi))
        strip = rgb_im.crop((x0, 0, x1, b))
    elif side == 'bottom':
        x0 = max(0, min(w - 1, lo))
        x1 = max(x0 + 1, min(w, hi))
        strip = rgb_im.crop((x0, h - b, x1, h))
    elif side == 'left':
        y0 = max(0, min(h - 1, lo))
        y1 = max(y0 + 1, min(h, hi))
        strip = rgb_im.crop((0, y0, b, y1))
    else:
        y0 = max(0, min(h - 1, lo))
        y1 = max(y0 + 1, min(h, hi))
        strip = rgb_im.crop((w - b, y0, w, y1))
    arr = np.asarray(strip, dtype=np.uint8).reshape(-1, 3)
    if arr.size == 0:
        return (255, 255, 255)
    med = np.median(arr, axis=0)
    return (int(round(float(med[0]))), int(round(float(med[1]))), int(round(float(med[2]))))


def _crop_or_expand_image(im: Image.Image, x1: int, y1: int, x2: int, y2: int, fill_mode: str = 'white') -> Image.Image:
    w, h = im.size
    nw, nh = x2 - x1, y2 - y1
    if 0 <= x1 and 0 <= y1 and x2 <= w and y2 <= h:
        return im.crop((x1, y1, x2, y2))
    mode = _normalize_crop_fill_mode(fill_mode)
    rgb = im.convert('RGB')
    sx0, sy0 = max(0, x1), max(0, y1)
    sx1, sy1 = min(w, x2), min(h, y2)
    has_overlap = (sx1 > sx0 and sy1 > sy0)
    if mode == 'black':
        out = Image.new('RGB', (nw, nh), (0, 0, 0))
    elif mode == 'edge':
        x_lo, x_hi = (sx0, sx1) if sx1 > sx0 else (0, w)
        y_lo, y_hi = (sy0, sy1) if sy1 > sy0 else (0, h)
        c_top = _sample_edge_median_rgb(rgb, 'top', x_lo, x_hi)
        c_bot = _sample_edge_median_rgb(rgb, 'bottom', x_lo, x_hi)
        c_left = _sample_edge_median_rgb(rgb, 'left', y_lo, y_hi)
        c_right = _sample_edge_median_rgb(rgb, 'right', y_lo, y_hi)
        active = []
        if y1 < 0:
            active.append(c_top)
        if y2 > h:
            active.append(c_bot)
        if x1 < 0:
            active.append(c_left)
        if x2 > w:
            active.append(c_right)
        if not active:
            active = [c_top, c_bot, c_left, c_right]
        base_rgb = tuple(int(round(sum(c[i] for c in active) / len(active))) for i in range(3))
        out = Image.new('RGB', (nw, nh), base_rgb)
        top_h = max(0, min(nh, -y1))
        bot_y = max(0, min(nh, h - y1))
        left_w = max(0, min(nw, -x1))
        right_x = max(0, min(nw, w - x1))
        if top_h > 0:
            out.paste(c_top, (0, 0, nw, top_h))
        if bot_y < nh:
            out.paste(c_bot, (0, bot_y, nw, nh))
        if left_w > 0 and bot_y > top_h:
            out.paste(c_left, (0, top_h, left_w, bot_y))
        if right_x < nw and bot_y > top_h:
            out.paste(c_right, (right_x, top_h, nw, bot_y))
    else:
        out = Image.new('RGB', (nw, nh), (255, 255, 255))
    if has_overlap:
        sub = rgb.crop((sx0, sy0, sx1, sy1))
        out.paste(sub, (sx0 - x1, sy0 - y1))
    return out


def _overlay_aabb(ov: dict) -> list[float]:
    ox = float(ov.get('x', 0.0) or 0.0)
    oy = float(ov.get('y', 0.0) or 0.0)
    ow = max(1.0, float(ov.get('width', 1.0) or 1.0))
    oh = max(1.0, float(ov.get('height', 1.0) or 1.0))
    rot = float(ov.get('rotation', 0.0) or 0.0)
    if abs(rot) >= 0.05:
        cx = ox + ow / 2.0
        cy = oy + oh / 2.0
        rad = math.radians(rot)
        ca = abs(math.cos(rad))
        sa = abs(math.sin(rad))
        rw = ow * ca + oh * sa
        rh = ow * sa + oh * ca
        return [cx - rw / 2.0, cy - rh / 2.0, cx + rw / 2.0, cy + rh / 2.0]
    return [ox, oy, ox + ow, oy + oh]


def _capture_page_crop_snapshot(key, n, p, masks):
    page_bids = {b.id for b in p.bubbles}
    saved_masks = {}
    for mk, mv in masks.items():
        if mk in page_bids or (isinstance(mk, str) and mk.startswith('undo:') and mk[5:] in page_bids):
            saved_masks[mk] = copy.deepcopy(mv)
    return {
        'key': key,
        'n': n,
        'path': p.path,
        'clean_path': getattr(p, 'clean_path', ''),
        'inpaint_base_hash': str(getattr(p, 'inpaint_base_hash', '') or ''),
        'psd_crop_rect': list(getattr(p, 'psd_crop_rect', None) or []),
        'bubbles': copy.deepcopy(p.bubbles),
        'clean_patches': copy.deepcopy(p.clean_patches),
        'image_overlays': copy.deepcopy(getattr(p, 'image_overlays', []) or []),
        'masks': saved_masks,
    }


def _store_crop_snapshot(snap):
    sid = uuid.uuid4().hex
    crop_snapshots[sid] = snap
    if len(crop_snapshots) > 120:
        for old_key in list(crop_snapshots.keys())[:-80]:
            crop_snapshots.pop(old_key, None)
    return sid


def _save_clean_snapshot(key, n, p, masks, bubble_id=''):
    bid = str(bubble_id or '').strip()
    sid = 'cln_' + uuid.uuid4().hex[:12]
    clean_snapshots[sid] = {
        'key': key,
        'n': int(n),
        'bubble_id': bid,
        'clean_patches': copy.deepcopy(p.clean_patches),
        'mask': copy.deepcopy(masks.get(bid)) if (bid and bid in masks) else None,
        'had_mask': bool(bid and bid in masks),
    }
    if len(clean_snapshots) > 120:
        for old_key in list(clean_snapshots.keys())[:-80]:
            clean_snapshots.pop(old_key, None)
    return sid


def _apply_page_crop_snapshot(key, n, p, masks, snap):
    for b in p.bubbles:
        masks.pop(b.id, None)
        masks.pop('undo:' + b.id, None)
    p.path = snap['path']
    p.clean_path = snap.get('clean_path', '')
    if 'inpaint_base_hash' in snap:
        p.inpaint_base_hash = str(snap.get('inpaint_base_hash') or '')
    p.psd_crop_rect = list(snap.get('psd_crop_rect') or [])
    p.bubbles = copy.deepcopy(snap['bubbles'])
    p.clean_patches = copy.deepcopy(snap['clean_patches'])
    p.image_overlays = copy.deepcopy(snap.get('image_overlays', []))
    for mk, mv in snap['masks'].items():
        masks[mk] = copy.deepcopy(mv)
    for skey in [k for k in mask_sessions if k[0] == key and k[1] == n]:
        mask_sessions.pop(skey, None)


def _crop_page_in_place(key, n, pages, masks, d):
    p = pages[n]
    im = core.load_image(p.path)
    W, H = im.size
    x1, y1, x2, y2 = _clamp_crop_rect(d, W, H, min_size=16, max_size=MAX_CROP_SIZE)
    fill_mode = _normalize_crop_fill_mode(d.get('fill_mode'))
    nw, nh = x2 - x1, y2 - y1
    is_expanded = (x1 < 0 or y1 < 0 or x2 > W or y2 > H)
    if x1 == 0 and y1 == 0 and x2 == W and y2 == H:
        return dict(
            page=summary(p),
            cropped=False,
            expanded=False,
            fill_mode=fill_mode,
            crop_box=[0, 0, W, H],
            removed_bubbles=0,
            removed_overlays=0,
            note='กรอบ Crop เท่ากับภาพเดิม',
        )

    before_snap = _capture_page_crop_snapshot(key, n, p, masks)
    before_id = _store_crop_snapshot(before_snap)

    clean_unmodified_before = False
    base_hash_before = str(getattr(p, 'inpaint_base_hash', '') or '').strip()
    if base_hash_before and getattr(p, 'clean_path', '') and Path(p.clean_path).is_file():
        try:
            from photoshop_export import _clean_file_sha256
            clean_unmodified_before = (_clean_file_sha256(p.clean_path) == base_hash_before)
        except Exception:
            clean_unmodified_before = False

    crop_dir = ROOT / key / '_crops'
    crop_dir.mkdir(parents=True, exist_ok=True)
    crop_path = crop_dir / f'p{n}_{uuid.uuid4().hex[:8]}.png'
    cropped_im = _crop_or_expand_image(im, x1, y1, x2, y2, fill_mode=fill_mode)
    cropped_im.save(crop_path, format='PNG', compress_level=1)
    p.path = str(crop_path)
    if getattr(p, 'clean_path', '') and Path(p.clean_path).is_file():
        clean_im = core.load_image(p.clean_path)
        crop_clean_path = crop_dir / f'p{n}_clean_{uuid.uuid4().hex[:8]}.png'
        _crop_or_expand_image(clean_im, x1, y1, x2, y2, fill_mode=fill_mode).save(
            crop_clean_path, format='PNG', compress_level=1
        )
        p.clean_path = str(crop_clean_path)
        # Keep inpaint_base_hash matching ONLY for pure shrink; when expanded, inpaint MUST be updated in PSD export!
        if clean_unmodified_before and not is_expanded:
            try:
                from photoshop_export import _clean_file_sha256
                p.inpaint_base_hash = _clean_file_sha256(crop_clean_path)
            except Exception:
                pass
    if getattr(p, 'source_psd_path', ''):
        prev_crop = getattr(p, 'psd_crop_rect', None) or []
        if isinstance(prev_crop, (list, tuple)) and len(prev_crop) == 4:
            ox, oy = int(prev_crop[0]), int(prev_crop[1])
        else:
            ox, oy = 0, 0
        p.psd_crop_rect = [ox + x1, oy + y1, ox + x2, oy + y2]

    # Shift bubbles inside crop; drop bubbles completely outside crop
    kept_bubbles = []
    removed_ids = set()
    for b in p.bubbles:
        layer = b.text_layer if isinstance(b.text_layer, dict) else {}
        overlaps = (
            _box_intersects(b.box, x1, y1, x2, y2)
            or _box_intersects(layer.get('box'), x1, y1, x2, y2)
            or _box_intersects(layer.get('editor_box'), x1, y1, x2, y2)
        )
        if not overlaps:
            removed_ids.add(b.id)
            continue
        b.box = _shift_box(b.box, -x1, -y1, round_int=True)
        if getattr(b, 'quad', None):
            b.quad = _shift_points(b.quad, -x1, -y1)
        if _valid_visual_center(getattr(b, 'visual_center', None)):
            b.visual_center = [round(float(b.visual_center[0]) - x1, 2), round(float(b.visual_center[1]) - y1, 2)]
        if getattr(b, 'lines', None):
            new_lines = []
            for ln in b.lines:
                if isinstance(ln, dict):
                    nl = copy.deepcopy(ln)
                    if 'box' in nl:
                        nl['box'] = _shift_box(nl['box'], -x1, -y1, round_int=True)
                    if 'quad' in nl:
                        nl['quad'] = _shift_points(nl['quad'], -x1, -y1)
                    if 'polygon' in nl:
                        nl['polygon'] = _shift_points(nl['polygon'], -x1, -y1)
                    new_lines.append(nl)
                else:
                    new_lines.append(ln)
            b.lines = new_lines
        if layer:
            nl = copy.deepcopy(layer)
            for k in ('box', 'editor_box', 'text_box'):
                if k in nl:
                    nl[k] = _shift_box(nl[k], -x1, -y1, round_int=False)
            if 'bubble_box' in nl:
                nl['bubble_box'] = list(b.box)
            for k in ('bubble_quad', 'polygon', 'quad'):
                if k in nl:
                    nl[k] = _shift_points(nl[k], -x1, -y1)
            b.text_layer = nl
        kept_bubbles.append(b)
    p.bubbles = kept_bubbles

    # Crop clean patches to exact intersection with [x1, y1, x2, y2]
    new_patches = []
    for patch in p.clean_patches:
        pb = patch.get('box')
        if not isinstance(pb, list) or len(pb) != 4:
            continue
        px0, py0, px1, py1 = int(pb[0]), int(pb[1]), int(pb[2]), int(pb[3])
        ix0, iy0 = max(px0, x1), max(py0, y1)
        ix1, iy1 = min(px1, x2), min(py1, y2)
        if ix1 <= ix0 or iy1 <= iy0:
            continue
        rgba = decode_patch(patch)
        sub = rgba.crop((ix0 - px0, iy0 - py0, ix1 - px0, iy1 - py0))
        out_buf = io.BytesIO()
        sub.save(out_buf, format='PNG', compress_level=1)
        npatch = dict(patch)
        npatch['box'] = [ix0 - x1, iy0 - y1, ix1 - x1, iy1 - y1]
        npatch['png'] = base64.b64encode(out_buf.getvalue()).decode('ascii')
        new_patches.append(npatch)
    p.clean_patches = new_patches
    removed_overlays = 0
    if getattr(p, 'image_overlays', None):
        shifted_ovs = []
        for ov in p.image_overlays:
            if not isinstance(ov, dict):
                continue
            if not _box_intersects(_overlay_aabb(ov), x1, y1, x2, y2):
                removed_overlays += 1
                continue
            nov = dict(ov)
            nov['x'] = round(float(nov.get('x', 0.0)) - x1, 2)
            nov['y'] = round(float(nov.get('y', 0.0)) - y1, 2)
            shifted_ovs.append(nov)
        p.image_overlays = shifted_ovs

    # Crop masks belonging to surviving bubbles; delete masks of removed bubbles
    for rid in removed_ids:
        masks.pop(rid, None)
        masks.pop('undo:' + rid, None)
    for b in p.bubbles:
        masks.pop('undo:' + b.id, None)
        rec = masks.get(b.id)
        if not (isinstance(rec, dict) and 'box' in rec and 'image' in rec):
            continue
        try:
            reg = decode_region(rec)
        except Exception:
            masks.pop(b.id, None)
            continue
        mx0, my0, mx1, my1 = reg.box
        ix0, iy0 = max(mx0, x1), max(my0, y1)
        ix1, iy1 = min(mx1, x2), min(my1, y2)
        if ix1 <= ix0 or iy1 <= iy0:
            masks.pop(b.id, None)
            continue
        lx0, ly0, lx1, ly1 = ix0 - mx0, iy0 - my0, ix1 - mx0, iy1 - my0
        sub_reg = CleanRegion(
            [ix0 - x1, iy0 - y1, ix1 - x1, iy1 - y1],
            reg.image.crop((lx0, ly0, lx1, ly1)),
            reg.mask[ly0:ly1, lx0:lx1].copy(),
            reg.safe[ly0:ly1, lx0:lx1].copy(),
            reg.boundary_found,
            reg.note,
            reg.manual_frame,
            reg.manual_edited,
        )
        masks[b.id] = encode_region(sub_reg)

    for skey in [k for k in mask_sessions if k[0] == key and k[1] == n]:
        mask_sessions.pop(skey, None)

    after_snap = _capture_page_crop_snapshot(key, n, p, masks)
    after_id = _store_crop_snapshot(after_snap)
    hist = crop_history.setdefault((key, n), {'undo': []})
    hist['undo'].append(before_snap)
    del hist['undo'][:-20]

    save(key, '', pages, masks)
    removed_parts = []
    if removed_ids:
        removed_parts.append(f'ลบ {len(removed_ids)} กรอบนอกพื้นที่')
    if removed_overlays:
        removed_parts.append(f'ลบ {removed_overlays} ภาพซ้อนนอกพื้นที่')
    removed_msg = (' · ' + ' · '.join(removed_parts)) if removed_parts else ''
    verb = 'ขยาย/Crop ภาพเป็น' if is_expanded else 'Crop ภาพเป็น'
    return dict(
        page=summary(p),
        cropped=True,
        expanded=is_expanded,
        fill_mode=fill_mode,
        crop_box=[x1, y1, x2, y2],
        before_id=before_id,
        after_id=after_id,
        removed_bubbles=len(removed_ids),
        removed_overlays=removed_overlays,
        note=f'{verb} {nw}×{nh} px แล้ว{removed_msg}',
    )


@app.get('/api/{key}/txt')
def export_txt(key: str, mode: str = 'id_template'):
    pages, _ = load(key)
    if mode not in ('id_template', 'numbered', 'plain_lines'):
        raise ValueError('รูปแบบส่งออก TXT ไม่ถูกต้อง')
    text = export_source_script(pages, mode)
    stem = Path(project_name(key)).stem or 'manhwa'
    return dict(mode=mode, text=text, filename=f'{stem}_ocr.txt')


@app.post('/api/{key}/txt/save')
def save_txt_file(key: str, d: dict):
    pages, _ = load(key)
    mode = str(d.get('mode') or 'id_template')
    if mode not in ('id_template', 'numbered', 'plain_lines'):
        raise ValueError('รูปแบบส่งออก TXT ไม่ถูกต้อง')
    content = str(d['text']) if 'text' in d and d['text'] is not None else export_source_script(pages, mode)
    stem = Path(project_name(key)).stem or 'manhwa'
    default_name = f'{stem}_ocr.txt'
    if d.get('path'):
        dest = Path(d['path'])
    else:
        dest = _pick_save_path(default_name, [('Text file', '*.txt')], title='บันทึกไฟล์ส่งออก TXT')
    if dest is None:
        return dict(cancelled=True)
    if dest.suffix.lower() != '.txt':
        dest = dest.with_suffix('.txt')
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(content if content.endswith('\n') else content + '\n', encoding='utf-8')
    resolved = str(dest.resolve())
    return dict(cancelled=False, path=resolved, filename=dest.name, note=f'บันทึก TXT แล้ว: {resolved}')


@app.post('/api/{key}/save-json')
def save_json_project(key: str, d: dict | None = None):
    d = d or {}
    # Snapshot state briefly under lock (<1ms), then do file dialog / disk I/O OUTSIDE lock!
    with lock:
        pages, masks = load(key)
        title = project_name(key)
        existing = project_json_path(key)
        active_preset = project_font_preset(key)
    stem = Path(title).stem or 'manhwa_project'
    save_as = bool(d.get('save_as'))
    if d.get('path'):
        dest = Path(d['path'])
    elif existing and not save_as:
        dest = Path(existing)
    else:
        initial_dir = str(Path(existing).parent) if existing else ''
        default_name = Path(existing).name if existing else f'{stem}.json'
        dest = _pick_save_path(
            default_name,
            [('Manhwa OCR Project', '*.json')],
            title='บันทึกโปรเจกต์ (.json)',
            initial_dir=initial_dir,
        )
    if dest is None:
        return dict(cancelled=True)
    resolved = _write_json_project_file(dest, pages, masks, title, font_preset=active_preset)
    resolved_str = str(resolved)
    if resolved_str != existing:
        with lock:
            cur_pages, cur_masks = load(key)
            save(key, title, cur_pages, cur_masks, json_path=resolved_str, font_preset=active_preset)
    return dict(
        cancelled=False,
        path=resolved_str,
        filename=resolved.name,
        note=f'บันทึก JSON แล้ว ({resolved.name})',
    )


@app.post('/api/{key}/txt/import')
def import_txt(key: str, d: dict):
    with lock:
        pages, masks = load(key)
        raw = str((d or {}).get('text', ''))
        try:
            changes, report = detect_and_parse_translations(raw, pages)
        except (TranslationFormatError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        if not changes:
            raise HTTPException(
                status_code=400,
                detail='ไม่พบคำแปลที่จับคู่กับกรอบในโปรเจกต์นี้ — ตรวจรูปแบบรหัสกรอบหรือเลขข้อ',
            )
        frame_tags = report.get('frame_tags') or {}
        active_preset = project_font_preset(key)
        laid_out = 0
        layout_failed = 0
        for p in pages:
            im = None
            for b in p.bubbles:
                if b.id not in changes:
                    continue
                if im is None:
                    im = _page_original_image_ro(p)
                was_manual_font = b.manual_font or bool((b.text_layer or {}).get('manual_font'))
                b.translation = changes[b.id]
                if b.id in frame_tags:
                    b.frame_type = frame_tags[b.id]
                    b.frame_type_locked = True
                elif not b.frame_type_locked and (b.frame_type or b.detected_frame_type) in ('floating', 'sfx'):
                    refined_ft = classify_floating_vs_sfx(b.translation, b.text)
                    b.frame_type = refined_ft
                    b.detected_frame_type = refined_ft
                if not was_manual_font:
                    b.font_choice, _ = resolve_preset_font(active_preset, b.frame_type or 'normal')
                # Imported geometry is provisional until the user moves the text with V (or imported from PSD).
                if not b.text_layer.get('manual_position') and not b.text_layer.get('psd_imported'):
                    b.text_layer = {}
                    b.custom_size = 0
                    b.custom_width = 0
                    b.text_offset = []
                    if b.custom_rotation is None or abs(float(b.custom_rotation)) < 0.5:
                        b.custom_rotation = None
                try:
                    text_update(im, p, b, {'translation': b.translation}, font_preset=active_preset)
                    if was_manual_font and b.text_layer:
                        b.text_layer['manual_font'] = True
                    laid_out += 1
                except Exception:
                    layout_failed += 1
        save(key, '', pages, masks, dirty_masks=False, dirty_patches=False)
        truncated_matches = report.get('truncated_matches') or []
        skipped_missing = report.get('skipped_missing_ids') or []
        note_parts = [f'นำเข้าสำเร็จ {len(changes)} ช่อง']
        if truncated_matches:
            note_parts.append(f'จับคู่รหัสแหว่ง {len(truncated_matches)} ช่อง')
        if skipped_missing:
            line_list = ', '.join(str(it.get('line', '?')) for it in skipped_missing[:10])
            if len(skipped_missing) > 10:
                line_list += ', …'
            note_parts.append(f'ข้าม {len(skipped_missing)} ช่องที่ไม่พบรหัสกรอบ (บรรทัด {line_list})')
        if layout_failed:
            note_parts.append(f'จัดวางอัตโนมัติไม่สำเร็จ {layout_failed} ช่อง')
        note = ' · '.join(note_parts)
        return dict(
            pages=[summary(p) for p in pages],
            report=report,
            applied=len(changes),
            laid_out=laid_out,
            layout_failed=layout_failed,
            truncated_count=len(truncated_matches),
            truncated_matches=truncated_matches,
            skipped_missing_count=len(skipped_missing),
            skipped_missing_ids=skipped_missing,
            note=note,
        )


@app.post('/api/{key}/batch/{action}')
def batch_action(key: str, action: str, d: dict):
    with lock:
        pages, masks = load(key)
        if not pages:
            raise HTTPException(status_code=400, detail='ยังไม่มีหน้าการ์ตูนในโปรเจกต์')
        note = ''
        if action == 'ocr':
            if any(p.bubbles for p in pages) and not d.get('replace'):
                raise HTTPException(status_code=400, detail='ยืนยันการอ่าน OCR ใหม่ทุกหน้าก่อน')
            lang = d.get('lang', 'ko+en')
            engine = d.get('engine', 'rapid')
            for k_sess in [k for k in mask_sessions if k[0] == key]:
                mask_sessions.pop(k_sess, None)
            pipe = reader(lang=lang, engine=engine, neural=True, type_scan=True)
            active_preset = project_font_preset(key)
            total = 0
            for p in pages:
                for old in p.bubbles:
                    masks.pop(old.id, None)
                    masks.pop('undo:' + old.id, None)
                im = core.load_image(p.path)
                p.bubbles = _filter_ocr_bubbles(pipe.scan(im))
                for b in p.bubbles:
                    b.font_choice, _ = resolve_preset_font(active_preset, b.frame_type or 'normal')
                p.clean_patches = []
                total += len(p.bubbles)
            note = f'OCR ({engine} · {lang}) สำเร็จ {len(pages)} หน้า • {total} กรอบ'
        elif action == 'mask':
            total = 0
            for p in pages:
                if not p.bubbles:
                    continue
                im = _page_clean_base_image(p)
                for b in p.bubbles:
                    if not d.get('reset') and b.id in masks and masks[b.id].get('manual_edited'):
                        total += 1
                        continue
                    reg = auto_region(im, b)
                    if reg is None:
                        masks.pop(b.id,None)
                        continue
                    masks[b.id] = encode_region(reg)
                    total += 1
            note = f'สร้าง Mask ทุกหน้าสำเร็จ {len(pages)} หน้า • {total} กรอบ'
        elif action == 'clean':
            cleaner = get_cleaner()
            total = 0
            review = 0
            for p in pages:
                if not p.bubbles:
                    continue
                im = _page_clean_base_image(p)
                for item in p.bubbles:
                    reg = decode_region(masks[item.id]) if masks.get(item.id, {}).get('manual_edited') else auto_region(im,item)
                    if reg is None:
                        continue
                    reg.context_pad = 0
                    reg.feather_px = 0
                    repaired, mask, method, quality = clean_checked(
                        cleaner, reg, cancel=cancel, reader=_make_verifier(reg)
                    )
                    patch = encode_patch(reg.box, repaired, mask, method, item.id)
                    patch['quality'] = quality
                    review += int(quality['needs_review'])
                    p.clean_patches = [v for v in p.clean_patches if v.get('bubble_id') != item.id] + [patch]
                    total += 1
            note = f'Clean ทุกหน้าสำเร็จ {len(pages)} หน้า • {total} กรอบ • ต้องตรวจเพิ่ม {review}'
        else:
            raise HTTPException(status_code=400, detail='ไม่รองรับคำสั่งทุกหน้านี้')
        save(key, '', pages, masks)
        sounds.play({'clean':'clean_all','ocr':'ocr_all','mask':'mask_all'}.get(action,''))
        return dict(pages=[summary(p) for p in pages], note=note)


MASK_ACTIONS = {
    'mask_start',
    'mask_paint',
    'mask_stroke',
    'mask_undo',
    'mask_preview',
    'mask_inpaint',
    'mask_apply',
    'mask_cancel',
    'mask_rebuild',
}


def _parse_glow_expand_px(raw, default=14):
    try:
        val = int(round(float(raw)))
    except (TypeError, ValueError):
        val = default
    return max(0, min(24, val))


def _make_region_from_full_mask(source, full_mask, pad=128, protected_boxes=None):
    ys, xs = np.nonzero(full_mask)
    if not len(xs):
        return None
    x0 = max(0, int(xs.min()) - pad)
    y0 = max(0, int(ys.min()) - pad)
    x1 = min(source.width, int(xs.max()) + 1 + pad)
    y1 = min(source.height, int(ys.max()) + 1 + pad)
    bw, bh = max(1, x1 - x0), max(1, y1 - y0)
    sub_mask = (full_mask[y0:y0 + bh, x0:x0 + bw] > 0).astype(np.uint8) * 255
    safe = np.full((bh, bw), 255, dtype=np.uint8)
    for pbox in (protected_boxes or ()):
        if not pbox or len(pbox) != 4:
            continue
        px0, px1 = sorted((int(round(pbox[0])), int(round(pbox[2]))))
        py0, py1 = sorted((int(round(pbox[1])), int(round(pbox[3]))))
        lx0 = max(0, min(bw, px0 - x0))
        ly0 = max(0, min(bh, py0 - y0))
        lx1 = max(0, min(bw, px1 - x0))
        ly1 = max(0, min(bh, py1 - y0))
        if lx1 > lx0 and ly1 > ly0:
            safe[ly0:ly1, lx0:lx1] = 0
            sub_mask[ly0:ly1, lx0:lx1] = 0
    if not np.any(sub_mask):
        return None
    return CleanRegion(
        box=[x0, y0, x0 + bw, y0 + bh],
        image=source.crop((x0, y0, x0 + bw, y0 + bh)),
        mask=sub_mask,
        safe=safe,
        boundary_found=False,
        manual_edited=True,
        context_pad=max(96, int(pad)),
        feather_px=4,
    )


def _clean_freehand_clusters(
    cleaner,
    source_im,
    reg,
    *,
    method='lama',
    color=None,
    cancel=None,
    auto_expand_glow=False,
    context_pad=None,
    feather_px=None,
):
    rx0, ry0, rx1, ry1 = reg.box
    do_halo = bool(auto_expand_glow and method in ('lama', 'legacy_big_lama', 'auto'))
    if context_pad is not None and int(context_pad) > 0:
        explicit_ctx = int(context_pad)
    elif int(getattr(reg, 'context_pad', 0) or 0) > 0:
        explicit_ctx = int(reg.context_pad)
    else:
        explicit_ctx = 0
    if feather_px is not None:
        fpx = max(0, min(8, int(feather_px)))
    elif do_halo:
        fpx = 4
    else:
        reg_f = getattr(reg, 'feather_px', 0)
        fpx = max(0, min(8, int(0 if reg_f is None else reg_f)))

    def _cluster_ctx(span):
        if explicit_ctx > 0:
            return max(96, min(256, explicit_ctx)) if do_halo else max(24, min(256, explicit_ctx))
        return dynamic_lama_context_pad(span, sfx_glow=do_halo)

    clusters = split_mask_cluster_boxes(reg.mask) if max(rx1 - rx0, ry1 - ry0) > 480 else []
    if len(clusters) <= 1:
        mys, mxs = np.nonzero(reg.mask)
        if not len(mxs):
            repaired, mask, chosen, quality = clean_checked(
                cleaner, reg, method=method, color=color, cancel=cancel, reader=None
            )
            patch = encode_patch(reg.box, repaired, mask, chosen, '')
            patch['quality'] = quality
            return [patch], chosen, quality
        px0 = rx0 + int(mxs.min())
        py0 = ry0 + int(mys.min())
        px1 = rx0 + int(mxs.max()) + 1
        py1 = ry0 + int(mys.max()) + 1
        ctx = _cluster_ctx(max(px1 - px0, py1 - py0))
        bx0 = max(0, px0 - ctx)
        by0 = max(0, py0 - ctx)
        bx1 = min(source_im.width, px1 + ctx)
        by1 = min(source_im.height, py1 + ctx)
        bw, bh = max(1, bx1 - bx0), max(1, by1 - by0)
        sub_mask = np.zeros((bh, bw), dtype=np.uint8)
        sub_safe = np.full((bh, bw), 255, dtype=np.uint8)
        ix0, iy0 = max(bx0, rx0), max(by0, ry0)
        ix1, iy1 = min(bx1, rx1), min(by1, ry1)
        if ix1 > ix0 and iy1 > iy0:
            sub_mask[iy0 - by0:iy1 - by0, ix0 - bx0:ix1 - bx0] = reg.mask[iy0 - ry0:iy1 - ry0, ix0 - rx0:ix1 - rx0]
            sub_safe[iy0 - by0:iy1 - by0, ix0 - bx0:ix1 - bx0] = reg.safe[iy0 - ry0:iy1 - ry0, ix0 - rx0:ix1 - rx0]
        sub_im = source_im.crop((bx0, by0, bx0 + bw, by0 + bh))
        if do_halo:
            sub_mask = expand_glow_halo_mask(sub_im, sub_mask, safe=sub_safe, min_expand_px=6, max_expand_px=14)
        work_reg = CleanRegion(
            box=[bx0, by0, bx0 + bw, by0 + bh],
            image=sub_im,
            mask=sub_mask,
            safe=sub_safe,
            boundary_found=False,
            manual_edited=True,
            context_pad=ctx,
            feather_px=fpx,
        )
        repaired, mask, chosen, quality = clean_checked(
            cleaner, work_reg, method=method, color=color, cancel=cancel, reader=None
        )
        patch = encode_patch(work_reg.box, repaired, mask, chosen, '')
        patch['quality'] = quality
        return [patch], chosen, quality
    working = source_im.convert('RGB').copy()
    patches = []
    last_method = method
    last_quality = {}
    for cx0, cy0, cx1, cy1 in clusters:
        px0, py0, px1, py1 = rx0 + cx0, ry0 + cy0, rx0 + cx1, ry0 + cy1
        ctx = _cluster_ctx(max(px1 - px0, py1 - py0))
        bx0 = max(0, px0 - ctx)
        by0 = max(0, py0 - ctx)
        bx1 = min(working.width, px1 + ctx)
        by1 = min(working.height, py1 + ctx)
        bw, bh = max(1, bx1 - bx0), max(1, by1 - by0)
        sub_mask = np.zeros((bh, bw), dtype=np.uint8)
        sub_safe = np.full((bh, bw), 255, dtype=np.uint8)
        ix0, iy0 = max(bx0, rx0), max(by0, ry0)
        ix1, iy1 = min(bx1, rx1), min(by1, ry1)
        if ix1 > ix0 and iy1 > iy0:
            sub_safe[iy0 - by0:iy1 - by0, ix0 - bx0:ix1 - bx0] = reg.safe[iy0 - ry0:iy1 - ry0, ix0 - rx0:ix1 - rx0]
        lx0, ly0 = px0 - bx0, py0 - by0
        sub_mask[ly0:ly0 + (cy1 - cy0), lx0:lx0 + (cx1 - cx0)] = reg.mask[cy0:cy1, cx0:cx1]
        sub_mask &= sub_safe
        if not np.any(sub_mask):
            continue
        sub_im = working.crop((bx0, by0, bx0 + bw, by0 + bh))
        if do_halo:
            sub_mask = expand_glow_halo_mask(sub_im, sub_mask, safe=sub_safe, min_expand_px=6, max_expand_px=14)
        sub_reg = CleanRegion(
            box=[bx0, by0, bx0 + bw, by0 + bh],
            image=sub_im,
            mask=sub_mask,
            safe=sub_safe,
            boundary_found=False,
            manual_edited=True,
            context_pad=ctx,
            feather_px=fpx,
        )
        repaired, mask, chosen, quality = clean_checked(
            cleaner, sub_reg, method=method, color=color, cancel=cancel, reader=None
        )
        pt = encode_patch(sub_reg.box, repaired, mask, chosen, '')
        pt['quality'] = quality
        patches.append(pt)
        working = compose_page(working, [pt])
        last_method = chosen
        last_quality = quality
    return patches, last_method, last_quality


def _apply_eraser_restore_stroke(key: str, n: int, points, size):
    with lock:
        pages, masks = load(key)
        p, _ = find(pages, n, None)
        if not _has_separate_original(p):
            return dict(
                page=summary(p),
                patch_id='',
                applied=False,
                no_original=True,
                note='หน้านี้ยังไม่มีภาพต้นฉบับแยกจากภาพคลีนให้คืนค่า',
            )
        page_size = _page_image_size(p)
        orig_im = _page_original_image_ro(p)
        if orig_im.size != page_size:
            orig_im = orig_im.resize(page_size, Image.Resampling.LANCZOS)
        patch = _render_eraser_stroke_patch(orig_im, points, size)
        if patch is None:
            return dict(page=summary(p), patch_id='', applied=False, note='เส้นยางลบอยู่นอกขอบภาพ')
        p.clean_patches.append(patch)
        save(key, '', pages, masks, dirty_page_idx=n, dirty_masks=False, dirty_patches=True)
        return dict(
            page=summary(p),
            patch_id=patch['patch_id'],
            box=patch['box'],
            dirty_patch=_dirty_patch_payload(patch),
            applied=True,
            mode='restore_original',
            note='คืนภาพต้นฉบับบริเวณที่ลบเรียบร้อย',
        )


@app.post('/api/{key}/page/{n}/eraser-stroke')
def eraser_stroke_page(key: str, n: int, d: dict = None):
    d = d or {}
    points = d.get('points') or []
    if not isinstance(points, list) or not points:
        raise ValueError('ไม่มีจุดเส้นยางลบสำหรับบันทึก')
    size = d.get('size', 24)
    return _apply_eraser_restore_stroke(key, n, points, size)


@app.post('/api/{key}/page/{n}/brush-stroke')
def brush_stroke_page(key: str, n: int, d: dict = None):
    d = d or {}
    points = d.get('points') or []
    if not isinstance(points, list) or not points:
        raise ValueError('ไม่มีจุดเส้นแปรงสำหรับบันทึก')
    size = d.get('size', 24)
    mode = str(d.get('mode') or '').strip().lower()
    if mode in ('restore_original', 'eraser'):
        return _apply_eraser_restore_stroke(key, n, points, size)
    color_rgb = _parse_brush_color(d.get('color', '#ffffff'))
    with lock:
        pages, masks = load(key)
        p, _ = find(pages, n, None)
        page_size = _page_image_size(p)
        patch = _render_brush_stroke_patch(page_size, points, size, color_rgb)
        if patch is None:
            return dict(page=summary(p), patch_id='', applied=False, note='เส้นแปรงอยู่นอกขอบภาพ')
        p.clean_patches.append(patch)
        save(key, '', pages, masks, dirty_page_idx=n, dirty_masks=False, dirty_patches=True)
        return dict(
            page=summary(p),
            patch_id=patch['patch_id'],
            box=patch['box'],
            dirty_patch=_dirty_patch_payload(patch),
            applied=True,
            note='ระบายสีเรียบร้อย',
        )


@app.post('/api/{key}/page/{n}/brush-undo')
def brush_undo_page(key: str, n: int, d: dict = None):
    d = d or {}
    patch_id = str(d.get('patch_id') or '').strip()
    with lock:
        pages, masks = load(key)
        p, _ = find(pages, n, None)
        target_idx = -1
        if patch_id:
            for idx in range(len(p.clean_patches) - 1, -1, -1):
                if p.clean_patches[idx].get('patch_id') == patch_id:
                    target_idx = idx
                    break
        else:
            for idx in range(len(p.clean_patches) - 1, -1, -1):
                if p.clean_patches[idx].get('method') in ('brush', 'eraser'):
                    target_idx = idx
                    patch_id = str(p.clean_patches[idx].get('patch_id') or '')
                    break
        if target_idx < 0:
            return dict(page=summary(p), removed=False, patch_id=patch_id, note='ไม่พบเส้นแปรงให้ย้อนกลับ')
        removed_patch = p.clean_patches.pop(target_idx)
        if patch_id:
            brush_redo_store[(key, n, patch_id)] = copy.deepcopy(removed_patch)
            while len(brush_redo_store) > MAX_BRUSH_REDO_CACHE:
                brush_redo_store.pop(next(iter(brush_redo_store)))
        save(key, '', pages, masks, dirty_page_idx=n, dirty_masks=False, dirty_patches=True)
        dirty_undo = _dirty_region_patch_from_image(_page_clean_image_ro(p), removed_patch.get('box'))
        note = 'ย้อนเส้นยางลบ Eraser แล้ว' if removed_patch.get('method') == 'eraser' else 'ย้อนเส้นแปรง Brush แล้ว'
        return dict(page=summary(p), removed=True, patch_id=patch_id, dirty_patch=dirty_undo, note=note)


@app.post('/api/{key}/page/{n}/brush-redo')
def brush_redo_page(key: str, n: int, d: dict = None):
    d = d or {}
    patch_id = str(d.get('patch_id') or '').strip()
    if not patch_id:
        raise ValueError('ไม่พบรหัสเส้นแปรงสำหรับทำซ้ำ')
    with lock:
        pages, masks = load(key)
        p, _ = find(pages, n, None)
        cached = brush_redo_store.pop((key, n, patch_id), None)
        if cached is None:
            return dict(page=summary(p), restored=False, patch_id=patch_id, note='ไม่พบเส้นแปรงให้ทำซ้ำ')
        p.clean_patches.append(copy.deepcopy(cached))
        save(key, '', pages, masks, dirty_page_idx=n, dirty_masks=False, dirty_patches=True)
        note = 'ทำซ้ำเส้นยางลบ Eraser แล้ว' if cached.get('method') == 'eraser' else 'ทำซ้ำเส้นแปรง Brush แล้ว'
        return dict(page=summary(p), restored=True, patch_id=patch_id, dirty_patch=_dirty_patch_payload(cached), note=note)


@app.post('/api/{key}/page/{n}/sfx-mask')
def sfx_mask_page(key: str, n: int, d: dict = None):
    d = d or {}
    glow_px = _parse_glow_expand_px(d.get('glow_expand_px', 14))
    include_floating = bool(d.get('include_floating', False))
    auto_expand_glow = bool(d.get('auto_expand_glow', True))
    with lock:
        pages, _ = load(key)
        p, _ = find(pages, n, None)
        clean_im = _page_clean_image(p)
        hits = detect_sfx_boxes(clean_im, p.bubbles, include_floating=include_floating)
        if not hits:
            return dict(
                count=0,
                boxes=[],
                has_mask=False,
                freehand=False,
                page=summary(p),
                glow_expand_px=glow_px,
                include_floating=include_floating,
                note='ไม่พบเอฟเฟกต์ (SFX) บนหน้านี้',
            )
        pboxes = protected_bubble_boxes(p.bubbles)
        full_mask = build_sfx_mask(
            clean_im,
            [h['box'] for h in hits],
            glow_expand_px=glow_px,
            protected_boxes=pboxes,
            auto_expand_glow=auto_expand_glow,
        )
        reg = _make_region_from_full_mask(clean_im, full_mask, pad=128, protected_boxes=pboxes)
        if reg is None or not np.any(reg.mask):
            return dict(
                count=0,
                boxes=[],
                has_mask=False,
                freehand=False,
                page=summary(p),
                glow_expand_px=glow_px,
                include_floating=include_floating,
                note='ไม่พบพื้นที่เอฟเฟกต์ (SFX) ที่ปลอดภัยสำหรับคลีนบนหน้านี้',
            )
        skey = (key, n, FREEHAND_MASK_ID)
        mask_sessions[skey] = {
            'region': reg,
            'source': clean_im.copy(),
            'undo': [],
            'preview_patch': None,
            'preview_patches': None,
            'freehand': True,
            'sfx_mode': True,
            'has_strokes': True,
            'session_token': d.get('session_token'),
        }
        return dict(
            count=len(hits),
            boxes=[h['box'] for h in hits],
            has_mask=True,
            freehand=True,
            page=summary(p),
            glow_expand_px=glow_px,
            include_floating=include_floating,
            note=f'พบเอฟเฟกต์ (SFX) {len(hits)} จุด (ขยายขอบ Glow +{glow_px}px) — ใช้แปรง +/- แต่งเพิ่มแล้วกด Enter หรือ ตกลง เพื่อคลีน',
        )


@app.post('/api/{key}/sfx-clean-all')
def sfx_clean_all(key: str, d: dict = None):
    d = d or {}
    glow_px = _parse_glow_expand_px(d.get('glow_expand_px', 14))
    include_floating = bool(d.get('include_floating', False))
    auto_expand_glow = bool(d.get('auto_expand_glow', True))
    with lock:
        pages, masks = load(key)
        cleaner = get_cleaner()
        total_sfx = 0
        cleaned_pages = 0
        page_counts = []
        for idx, p in enumerate(pages):
            clean_im = _page_clean_image(p)
            hits = detect_sfx_boxes(clean_im, p.bubbles, include_floating=include_floating)
            if not hits:
                page_counts.append(0)
                continue
            pboxes = protected_bubble_boxes(p.bubbles)
            full_mask = build_sfx_mask(
                clean_im,
                [h['box'] for h in hits],
                glow_expand_px=glow_px,
                protected_boxes=pboxes,
                auto_expand_glow=auto_expand_glow,
            )
            reg = _make_region_from_full_mask(clean_im, full_mask, pad=128, protected_boxes=pboxes)
            if reg is None or not np.any(reg.mask):
                page_counts.append(0)
                continue
            patches, _, _ = _clean_freehand_clusters(
                cleaner,
                clean_im,
                reg,
                method='lama',
                cancel=None,
                auto_expand_glow=auto_expand_glow,
                context_pad=128,
                feather_px=4,
            )
            for pt in patches:
                pt['bubble_id'] = ''
                p.clean_patches.append(pt)
            mask_sessions.pop((key, idx, FREEHAND_MASK_ID), None)
            total_sfx += len(hits)
            cleaned_pages += 1
            page_counts.append(len(hits))
        if total_sfx > 0:
            save(key, '', pages, masks)
            note = f'คลีนเอฟเฟกต์ (SFX) สำเร็จ {total_sfx} จุด ใน {cleaned_pages}/{len(pages)} หน้า (ขยายขอบ Glow +{glow_px}px)'
        else:
            note = 'ไม่พบเอฟเฟกต์ (SFX) ที่ต้องคลีนในโปรเจกต์นี้'
        return dict(
            pages=[summary(p) for p in pages],
            total_sfx=total_sfx,
            cleaned_pages=cleaned_pages,
            total_pages=len(pages),
            page_counts=page_counts,
            glow_expand_px=glow_px,
            include_floating=include_floating,
            note=note,
        )


def _overlay_summary_item(ov: dict) -> dict:
    return {
        k: v
        for k, v in ov.items()
        if k in ('id', 'name', 'x', 'y', 'width', 'height', 'rotation', 'opacity', 'visible', 'asset_id', 'natural_width', 'natural_height')
    }


def _page_overlays_dir(key: str) -> Path:
    d = ROOT / key / 'overlays'
    d.mkdir(parents=True, exist_ok=True)
    return d


@app.get('/api/{key}/page/{n}/overlays')
def api_list_page_overlays(key: str, n: int):
    with lock:
        pages, _ = load(key)
        p, _ = find(pages, n, None)
        return dict(
            overlays=[_overlay_summary_item(ov) for ov in (getattr(p, 'image_overlays', None) or [])],
            page=summary(p),
        )


def _add_page_overlay_impl(key: str, n: int, raw_bytes: bytes = b'', meta: dict | None = None):
    meta = dict(meta or {})
    with lock:
        pages, masks = load(key)
        p, _ = find(pages, n, None)
        with Image.open(p.path) as pim:
            pw, ph = pim.size
        ov_dir = _page_overlays_dir(key)

        # Support Undo/Redo restore of a previously deleted overlay snapshot
        restore_obj = meta.get('restore')
        if isinstance(restore_obj, dict):
            oid = str(restore_obj.get('id') or '').strip() or ('ov_' + uuid.uuid4().hex[:10])
            cand_path = str(restore_obj.get('image_path') or '').strip()
            if not cand_path or not Path(cand_path).is_file():
                fallback_file = ov_dir / f'{oid}.png'
                if fallback_file.is_file():
                    cand_path = str(fallback_file.resolve())
            if not cand_path or not Path(cand_path).is_file():
                raise HTTPException(404, 'ไม่พบไฟล์ภาพซ้อนสำหรับกู้คืน')
            restored = core.normalize_image_overlay(dict(restore_obj, id=oid, image_path=cand_path))
            existing_idx = next((i for i, it in enumerate(p.image_overlays) if it.get('id') == oid), -1)
            if existing_idx >= 0:
                p.image_overlays[existing_idx] = restored
            else:
                idx_pos = meta.get('index')
                if idx_pos is not None:
                    try:
                        pos = max(0, min(len(p.image_overlays), int(idx_pos)))
                    except Exception:
                        pos = len(p.image_overlays)
                    p.image_overlays.insert(pos, restored)
                else:
                    p.image_overlays.append(restored)
            save(key, '', pages, masks)
            return dict(ok=True, overlay=_overlay_summary_item(restored), page=summary(p), note=f'กู้คืนภาพ "{restored["name"]}" แล้ว')

        asset_id = str(meta.get('asset_id') or '').strip()
        rgba = None
        if raw_bytes:
            try:
                rgba, _ = _decode_overlay_image_bytes(raw_bytes)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
        elif asset_id:
            lib = load_style_library()
            asset_rec = next((a for a in lib.get('assets', []) if a['id'] == asset_id), None)
            if asset_rec is None:
                raise HTTPException(404, 'ไม่พบภาพในคลังรูปภาพ / เครดิต')
            asset_file = library_assets_dir() / Path(asset_rec['filename']).name
            if not asset_file.is_file():
                raise HTTPException(404, 'ไม่พบไฟล์ภาพในคลัง')
            with Image.open(asset_file) as aim:
                rgba = aim.convert('RGBA')
            if not meta.get('name'):
                meta['name'] = asset_rec['name']
        elif meta.get('data_url') or meta.get('image_b64'):
            try:
                raw_dec = _decode_base64_image_payload(meta.get('data_url') or meta.get('image_b64'))
                rgba, _ = _decode_overlay_image_bytes(raw_dec)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
        elif meta.get('image_path'):
            src_p = Path(str(meta['image_path'])).resolve()
            if not src_p.is_file():
                raise HTTPException(404, 'ไม่พบไฟล์ภาพที่ระบุ')
            with Image.open(src_p) as sim:
                rgba = sim.convert('RGBA')
            if not meta.get('name'):
                meta['name'] = src_p.stem
        else:
            raise HTTPException(400, 'กรุณาระบุไฟล์ภาพหรือ asset_id')

        nat_w, nat_h = int(rgba.width), int(rgba.height)
        oid = str(meta.get('id') or '').strip() or ('ov_' + uuid.uuid4().hex[:10])
        dest_file = ov_dir / f'{oid}.png'
        rgba.save(dest_file, format='PNG', compress_level=1)

        def _opt_float(v):
            if v is None or v == '':
                return None
            try:
                f = float(v)
                return f if math.isfinite(f) else None
            except Exception:
                return None

        req_w = _opt_float(meta.get('width'))
        req_h = _opt_float(meta.get('height'))
        if req_w is not None and req_h is not None:
            disp_w, disp_h = max(8.0, req_w), max(8.0, req_h)
        elif req_w is not None:
            disp_w = max(8.0, req_w)
            disp_h = max(8.0, disp_w * (nat_h / max(1.0, float(nat_w))))
        elif req_h is not None:
            disp_h = max(8.0, req_h)
            disp_w = max(8.0, disp_h * (nat_w / max(1.0, float(nat_h))))
        else:
            max_w = max(64.0, pw * 0.85)
            max_h = max(64.0, ph * 0.85)
            scale = min(1.0, max_w / max(1.0, float(nat_w)), max_h / max(1.0, float(nat_h)))
            disp_w = max(8.0, nat_w * scale)
            disp_h = max(8.0, nat_h * scale)

        req_x = _opt_float(meta.get('x'))
        req_y = _opt_float(meta.get('y'))
        req_cx = _opt_float(meta.get('cx'))
        req_cy = _opt_float(meta.get('cy'))
        if req_x is None:
            if req_cx is not None:
                req_x = req_cx - disp_w / 2.0
            else:
                req_x = (pw - disp_w) / 2.0
        if req_y is None:
            if req_cy is not None:
                req_y = req_cy - disp_h / 2.0
            else:
                req_y = (ph - disp_h) / 2.0

        rot_val = _opt_float(meta.get('rotation'))
        op_val = _opt_float(meta.get('opacity'))
        vis_raw = meta.get('visible')
        if vis_raw is None or vis_raw == '':
            vis_val = True
        elif isinstance(vis_raw, str):
            vis_val = vis_raw.strip().lower() not in ('0', 'false', 'no', 'off')
        else:
            vis_val = bool(vis_raw)

        ov = core.normalize_image_overlay({
            'id': oid,
            'name': str(meta.get('name') or 'Overlay').strip()[:120] or 'Overlay',
            'image_path': str(dest_file.resolve()),
            'x': req_x,
            'y': req_y,
            'width': disp_w,
            'height': disp_h,
            'rotation': 0.0 if rot_val is None else rot_val,
            'opacity': 100 if op_val is None else int(round(op_val)),
            'visible': vis_val,
            'asset_id': asset_id,
            'natural_width': nat_w,
            'natural_height': nat_h,
        })
        p.image_overlays.append(ov)
        save(key, '', pages, masks)
        return dict(
            ok=True,
            overlay=_overlay_summary_item(ov),
            page=summary(p),
            note=f'วางภาพ "{ov["name"]}" ลงหน้านี้แล้ว',
        )


@app.post('/api/{key}/page/{n}/overlays')
async def api_add_page_overlay(key: str, n: int, request: Request):
    ctype = (request.headers.get('content-type') or '').lower()
    raw_bytes = b''
    meta = {}
    if 'multipart/form-data' in ctype:
        form = await request.form()
        try:
            up = form.get('file')
            if up is None or not hasattr(up, 'read'):
                raise HTTPException(400, 'กรุณาแนบไฟล์ภาพ (PNG / JPG / WebP)')
            raw_bytes = await up.read()
            orig_stem = Path(getattr(up, 'filename', '') or 'Overlay').stem
            meta = {
                'id': str(form.get('id') or '').strip(),
                'name': str(form.get('name') or orig_stem).strip()[:120],
                'x': form.get('x'),
                'y': form.get('y'),
                'cx': form.get('cx'),
                'cy': form.get('cy'),
                'width': form.get('width'),
                'height': form.get('height'),
                'rotation': form.get('rotation'),
                'opacity': form.get('opacity'),
                'visible': form.get('visible'),
            }
        finally:
            await form.close()
    else:
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(400, 'ข้อมูลคำขอไม่ถูกต้อง') from exc
        if not isinstance(body, dict):
            raise HTTPException(400, 'ข้อมูลคำขอไม่ถูกต้อง')
        meta = dict(body)
    return _add_page_overlay_impl(key, n, raw_bytes=raw_bytes, meta=meta)


def _patch_overlay_record(ov: dict, patch: dict) -> dict:
    updated = dict(ov)
    for k in ('name', 'x', 'y', 'width', 'height', 'rotation', 'opacity', 'visible'):
        if k in patch and patch[k] is not None:
            updated[k] = patch[k]
    return core.normalize_image_overlay(updated)


@app.patch('/api/{key}/page/{n}/overlays')
def api_patch_page_overlay_body(key: str, n: int, d: dict):
    payload = d if isinstance(d, dict) else {}
    with lock:
        pages, masks = load(key)
        p, _ = find(pages, n, None)
        items = payload.get('items')
        if isinstance(items, list) and items:
            by_id = {ov['id']: idx for idx, ov in enumerate(p.image_overlays) if isinstance(ov, dict)}
            changed = []
            for entry in items:
                if not isinstance(entry, dict):
                    continue
                oid = str(entry.get('id') or '').strip()
                if oid in by_id:
                    idx = by_id[oid]
                    p.image_overlays[idx] = _patch_overlay_record(p.image_overlays[idx], entry)
                    changed.append(_overlay_summary_item(p.image_overlays[idx]))
            save(key, '', pages, masks, dirty_page_idx=n, dirty_masks=False, dirty_patches=False)
            return dict(ok=True, overlays=changed, page=summary(p))
        oid = str(payload.get('id') or '').strip()
        if not oid:
            raise HTTPException(400, 'กรุณาระบุรหัสภาพซ้อน (id)')
        idx = next((i for i, ov in enumerate(p.image_overlays) if ov.get('id') == oid), -1)
        if idx < 0:
            raise HTTPException(404, 'ไม่พบภาพซ้อนที่ต้องการแก้ไข')
        p.image_overlays[idx] = _patch_overlay_record(p.image_overlays[idx], payload)
        save(key, '', pages, masks, dirty_page_idx=n, dirty_masks=False, dirty_patches=False)
        return dict(ok=True, overlay=_overlay_summary_item(p.image_overlays[idx]), page=summary(p))


@app.patch('/api/{key}/page/{n}/overlays/{oid}')
def api_patch_page_overlay_by_id(key: str, n: int, oid: str, d: dict):
    payload = dict(d or {}, id=oid)
    return api_patch_page_overlay_body(key, n, payload)


def _delete_page_overlay_impl(key: str, n: int, oid: str):
    oid = str(oid or '').strip()
    if not oid:
        raise HTTPException(400, 'กรุณาระบุรหัสภาพซ้อน (id)')
    with lock:
        pages, masks = load(key)
        p, _ = find(pages, n, None)
        idx = next((i for i, ov in enumerate(p.image_overlays) if ov.get('id') == oid), -1)
        if idx < 0:
            raise HTTPException(404, 'ไม่พบภาพซ้อนที่ต้องการลบ')
        removed = p.image_overlays.pop(idx)
        save(key, '', pages, masks, dirty_page_idx=n)
        return dict(
            ok=True,
            deleted=dict(removed),
            index=idx,
            page=summary(p),
            note=f'ลบภาพ "{removed.get("name", "")}" แล้ว',
        )


@app.delete('/api/{key}/page/{n}/overlays')
def api_delete_page_overlay_query(key: str, n: int, id: str = '', d: dict | None = Body(default=None)):
    oid = id
    if isinstance(d, dict) and d.get('id'):
        oid = str(d.get('id'))
    return _delete_page_overlay_impl(key, n, oid)


@app.delete('/api/{key}/page/{n}/overlays/{oid}')
def api_delete_page_overlay_by_id(key: str, n: int, oid: str):
    return _delete_page_overlay_impl(key, n, oid)


@app.get('/api/{key}/page/{n}/overlays/{oid}/image')
def api_get_page_overlay_image(key: str, n: int, oid: str):
    oid = str(oid or '').strip()
    with lock:
        pages, _ = load(key)
        p, _ = find(pages, n, None)
        ov = next((it for it in (getattr(p, 'image_overlays', None) or []) if it.get('id') == oid), None)
    fpath = Path(ov['image_path']) if (ov and ov.get('image_path')) else (ROOT / key / 'overlays' / f'{Path(oid).name}.png')
    if not fpath.is_file():
        raise HTTPException(404, 'ไม่พบไฟล์ภาพซ้อน')
    return FileResponse(
        fpath,
        media_type='image/png',
        headers={'Cache-Control': 'private, max-age=3600'},
    )


@app.post('/api/{key}/page/{n}/visual-centers')
def page_visual_centers(key: str, n: int, d: dict = None):
    """Non-blocking on-demand / background visual_center computation for page `n`.

    Does NOT acquire global `lock` or write to SQLite so it never blocks
    `summary(page)`, `Ctrl+S`, page switching, `add_bubble`, or `mask_apply`.
    """
    payload = d if isinstance(d, dict) else {}
    raw_ids = payload.get('ids')
    req_ids = [str(x) for x in raw_ids if x] if isinstance(raw_ids, list) and raw_ids else None
    force = bool(payload.get('force', False))
    pages, _ = load(key)
    p, _ = find(pages, n, None)
    ref_boxes = {b.id: tuple(round(float(v), 2) for v in b.box) for b in p.bubbles}
    computed = _compute_page_visual_centers(p, bubble_ids=req_ids, force=force, use_segmenter=False)
    _sync_cached_visual_centers_to_project(key, n, computed, ref_boxes)
    return dict(page_index=n, visual_centers=computed)


@app.post('/api/{key}/page/{n}/{action}')
def action(key: str, n: int, action: str, d: dict):
    with lock:
        raw_id = d.get('id')
        raw_bubble_id = d.get('bubble_id')
        effective_bid = raw_id if raw_id not in (None, '') else raw_bubble_id
        is_freehand = (
            bool(d.get('freehand'))
            or raw_id == FREEHAND_MASK_ID
            or raw_bubble_id == FREEHAND_MASK_ID
            or (action in MASK_ACTIONS and (effective_bid is None or str(effective_bid).strip() == ''))
        )
        if action in ('mask_paint', 'mask_stroke'):
            target_id = FREEHAND_MASK_ID if is_freehand else effective_bid
            sess=mask_sessions.get((key,n,target_id))
            if not sess:
                if is_freehand:
                    pages_tmp, _ = load(key)
                    p_tmp, _ = find(pages_tmp, n, None)
                    sess = _get_or_init_freehand_session(key, n, _page_clean_image(p_tmp))
                    if 'session_token' in d:
                        sess['session_token'] = d.get('session_token')
                else:
                    raise HTTPException(status_code=400, detail='เปิดโหมดแก้ Mask ก่อนระบาย')
            reg=sess['region']
            strokes_batch = d.get('strokes')
            if isinstance(strokes_batch, list) and strokes_batch:
                stroke_items = strokes_batch
            else:
                stroke_items = [{'points': d['points'], 'radius': d['radius'], 'erase': bool(d.get('erase'))}]
            for st_item in stroke_items:
                previous=copy.copy(reg)
                previous.mask=reg.mask.copy()
                previous.safe=reg.safe.copy()
                if sess.get('freehand'):
                    sess['undo'].append((previous, bool(sess.get('has_strokes'))))
                    del sess['undo'][:-50]
                    _paint_on_freehand_region(sess, st_item['points'], st_item['radius'], erase=bool(st_item.get('erase')))
                else:
                    sess['undo'].append(previous)
                    del sess['undo'][:-50]
                    _paint_on_region(reg, st_item['points'], st_item['radius'], erase=bool(st_item.get('erase')), source=sess['source'])
            sess['preview_patch']=None
            sess['preview_patches']=None
            return dict(has_preview=False,note='ปรับมาสก์แล้ว')
        pages, masks = load(key)
        lookup_bid = None if (is_freehand or action == 'mask_cancel') else effective_bid
        p, b = find(pages, n, lookup_bid)
        if action == 'mask_cancel':
            cancel_bid = FREEHAND_MASK_ID if is_freehand else (effective_bid or (b.id if b else ''))
            if cancel_bid:
                skey = (key, n, cancel_bid)
                existing = mask_sessions.get(skey)
                req_tok = d.get('session_token')
                if (
                    existing is not None
                    and req_tok is not None
                    and existing.get('session_token') is not None
                    and existing.get('session_token') != req_tok
                ):
                    return dict(page=summary(p), has_preview=False, ignored=True, note='')
                mask_sessions.pop(skey, None)
            return dict(
                page=summary(p),
                has_preview=False,
                note='ยกเลิกโหมดคลีนอิสระแล้ว' if is_freehand else 'ยกเลิกการแก้ Mask แล้ว (ไม่บันทึกทับ)',
            )
        targets = [b] if b else p.bubbles
        page_w, page_h = _page_image_size(p)
        size_im = _SizeOnlyImage(page_w, page_h)
        _im_cache = [None]
        _clean_src_cache = [None]

        def get_im():
            if _im_cache[0] is None:
                _im_cache[0] = _page_original_image_ro(p)
            return _im_cache[0]

        def get_clean_src():
            if _clean_src_cache[0] is None:
                _clean_src_cache[0] = _page_clean_base_image_ro(p)
            return _clean_src_cache[0]

        def _text_update_im(target_b, patch):
            tr_val = patch.get('translation', getattr(target_b, 'translation', ''))
            if str(tr_val or '').strip() and (not getattr(target_b, 'text_layer', None) or 'translation' in patch):
                if _can_fast_update_existing_text_layer(target_b, patch):
                    return size_im
                return get_im()
            return size_im

        def _mask_src_for_bubble(bid_val):
            other = [pt for pt in p.clean_patches if pt.get('bubble_id') != bid_val]
            if len(other) == len(p.clean_patches):
                return _page_clean_image_ro(p)
            clean_src = get_clean_src()
            return compose_page(clean_src, other) if other else clean_src

        note = ''
        extra_out = {}
        masks_mutated = False
        patches_mutated = False
        active_preset = str(d.get('font_preset') or project_font_preset(key))
        if action=='pick_color' and (b or is_freehand):
            xy=[int(value) for value in d['point']]
            pick_im = _page_clean_image(p) if _has_clean_image(p) else get_im()
            if len(xy)!=2 or not (0<=xy[0]<pick_im.width and 0<=xy[1]<pick_im.height):
                raise HTTPException(status_code=400, detail='เลือกจุดภายในภาพ')
            return dict(color=list(pick_im.convert('RGB').getpixel(tuple(xy))))
        if action == 'batch_edit':
            raw_items = d.get('items')
            if not isinstance(raw_items, list):
                ids_list = d.get('ids') or []
                shared_patch = d.get('patch') or {}
                raw_items = [{'id': bid, **shared_patch} for bid in ids_list]
            if not raw_items:
                raise HTTPException(status_code=400, detail='ไม่พบรายการกรอบสำหรับแก้ไขพร้อมกัน')
            by_id = {item.id: item for item in p.bubbles}
            updated_count = 0
            for entry in raw_items:
                if not isinstance(entry, dict):
                    continue
                target_b = by_id.get(entry.get('id'))
                if target_b is None:
                    continue
                text_update(_text_update_im(target_b, entry), p, target_b, entry, font_preset=active_preset)
                if 'bubble_box' in entry:
                    masks.pop(target_b.id, None)
                    masks.pop('undo:' + target_b.id, None)
                    masks_mutated = True
                updated_count += 1
            note = f'แก้ไขพร้อมกัน {updated_count} กรอบแล้ว'
        elif action == 'delete_bubbles':
            del_ids = [str(x) for x in (d.get('ids') or []) if x]
            del_set = set(del_ids)
            if not del_set:
                raise HTTPException(status_code=400, detail='เลือกกรอบก่อนลบ')
            deleted_records = []
            kept = []
            for idx, item in enumerate(p.bubbles):
                if item.id in del_set:
                    item_patches = [copy.deepcopy(pt) for pt in p.clean_patches if pt.get('bubble_id') == item.id]
                    deleted_records.append({
                        'index': idx,
                        'bubble': asdict(item),
                        'mask': copy.deepcopy(masks.get(item.id)),
                        'patches': item_patches,
                    })
                    masks.pop(item.id, None)
                    masks.pop('undo:' + item.id, None)
                    mask_sessions.pop((key, n, item.id), None)
                else:
                    kept.append(item)
            p.bubbles = kept
            p.clean_patches = [v for v in p.clean_patches if v.get('bubble_id') not in del_set]
            masks_mutated = True
            patches_mutated = True
            extra_out['deleted'] = deleted_records
            note = f'ลบแล้ว {len(deleted_records)} กรอบ'
        elif action == 'restore_bubbles':
            restore_items = d.get('items') or []
            if not isinstance(restore_items, list) or not restore_items:
                raise HTTPException(status_code=400, detail='ไม่มีข้อมูลกรอบสำหรับกู้คืน')
            existing_ids = {item.id for item in p.bubbles}
            restored_ids = []
            ordered = sorted(
                [x for x in restore_items if isinstance(x, dict) and isinstance(x.get('bubble'), dict)],
                key=lambda x: int(x.get('index', len(p.bubbles))),
            )
            for rec in ordered:
                b_data = copy.deepcopy(rec['bubble'])
                bid_val = str(b_data.get('id') or '')
                if not bid_val or bid_val in existing_ids:
                    continue
                new_b = core.Bubble(**b_data)
                idx = max(0, min(len(p.bubbles), int(rec.get('index', len(p.bubbles)))))
                p.bubbles.insert(idx, new_b)
                existing_ids.add(new_b.id)
                restored_ids.append(new_b.id)
                if rec.get('mask') is not None:
                    masks[new_b.id] = copy.deepcopy(rec['mask'])
                for pt in (rec.get('patches') or []):
                    if isinstance(pt, dict):
                        p.clean_patches.append(copy.deepcopy(pt))
            extra_out['restored_ids'] = restored_ids
            masks_mutated = True
            patches_mutated = True
            note = f'กู้คืนแล้ว {len(restored_ids)} กรอบ'
        elif action == 'duplicate_bubbles':
            dup_items = d.get('items') or []
            if not isinstance(dup_items, list) or not dup_items:
                raise HTTPException(status_code=400, detail='ไม่มีกรอบสำหรับก๊อปปี้')
            by_id = {item.id: item for item in p.bubbles}
            created_ids = []
            created_records = []
            for entry in dup_items:
                if not isinstance(entry, dict):
                    continue
                src_b = by_id.get(entry.get('source_id'))
                if src_b is None:
                    continue
                cloned_data = copy.deepcopy(asdict(src_b))
                new_id = uuid.uuid4().hex[:10]
                cloned_data['id'] = new_id
                dx = float(entry.get('dx') or 0.0)
                dy = float(entry.get('dy') or 0.0)
                if 'bubble_box' in entry and entry['bubble_box'] is not None:
                    cloned_data['box'] = _clip_bubble_box(entry['bubble_box'], size_im, allow_outside=True)
                    cloned_data['quad'] = []
                    cloned_data['visual_center'] = []
                elif dx or dy:
                    cloned_data['box'] = [
                        int(round(cloned_data['box'][0] + dx)),
                        int(round(cloned_data['box'][1] + dy)),
                        int(round(cloned_data['box'][2] + dx)),
                        int(round(cloned_data['box'][3] + dy)),
                    ]
                    cloned_data['quad'] = []
                clone_b = core.Bubble(**cloned_data)
                if clone_b.text_layer and isinstance(clone_b.text_layer, dict):
                    tl_dict = copy.deepcopy(clone_b.text_layer)
                    tl_dict['bubble_box'] = list(clone_b.box)
                    tl_dict['bubble_quad'] = []
                    target_rect = entry.get('box')
                    if target_rect is not None and len(target_rect) == 4:
                        rx0, ry0, rx1, ry1 = [float(v) for v in target_rect]
                        angle = float(tl_dict.get('rotation', 0) or 0)
                        w, h = rx1 - rx0, ry1 - ry0
                        if abs(angle) < 1e-6:
                            box_aabb = [rx0, ry0, rx1, ry1]
                        else:
                            cs, sn = abs(math.cos(math.radians(angle))), abs(math.sin(math.radians(angle)))
                            rw, rh = w * cs + h * sn, w * sn + h * cs
                            cx, cy = (rx0 + rx1) / 2.0, (ry0 + ry1) / 2.0
                            box_aabb = [cx - rw / 2.0, cy - rh / 2.0, cx + rw / 2.0, cy + rh / 2.0]
                        tl_dict['editor_box'] = [rx0, ry0, rx1, ry1]
                        tl_dict['box'] = box_aabb
                        tl_dict['text_size'] = [w, h]
                        tl_dict['manual_position'] = True
                    elif dx or dy:
                        for k_box in ('box', 'editor_box'):
                            if isinstance(tl_dict.get(k_box), list) and len(tl_dict[k_box]) == 4:
                                tl_dict[k_box] = [
                                    float(tl_dict[k_box][0]) + dx,
                                    float(tl_dict[k_box][1]) + dy,
                                    float(tl_dict[k_box][2]) + dx,
                                    float(tl_dict[k_box][3]) + dy,
                                ]
                        tl_dict['manual_position'] = True
                    if clone_b.translation.strip():
                        validate_layer(tl_dict)
                    clone_b.text_layer = tl_dict
                p.bubbles.append(clone_b)
                created_ids.append(clone_b.id)
                created_records.append({
                    'index': len(p.bubbles) - 1,
                    'bubble': asdict(clone_b),
                    'mask': None,
                    'patches': [],
                })
            if not created_ids:
                raise HTTPException(status_code=400, detail='ไม่พบกรอบต้นฉบับสำหรับก๊อปปี้')
            extra_out['created_ids'] = created_ids
            extra_out['created'] = created_records
            note = f'ก๊อปปี้กรอบแล้ว {len(created_ids)} กรอบ'
        elif action == 'edit' and b:
            text_update(_text_update_im(b, d), p, b, d, font_preset=active_preset)
            if 'font_choice' in d or 'frame_type' in d:
                category = b.frame_type or b.detected_frame_type or 'normal'
                font = resolve_font(b.font_choice)
                changed_pages = {}
                first = next(i+1 for i,item in enumerate(p.bubbles) if item.id==b.id)
                for page_idx in range(n,len(pages)):
                    following = pages[page_idx]
                    start = first if page_idx==n else 0
                    for item in following.bubbles[start:]:
                        item_type = item.frame_type or item.detected_frame_type or 'normal'
                        if item_type != category or item.manual_font or item.text_layer.get('manual_font'):
                            continue
                        item.font_choice = font.choice
                        if item.text_layer:
                            item.text_layer.update(font=font.postscript,font_choice=font.choice)
                        if page_idx != n:
                            changed_pages[page_idx] = following
                extra_out['following_pages'] = {i:summary(pg) for i,pg in changed_pages.items()}
                if 'font_choice' in d:
                    presets = load_font_presets()
                    if active_preset in presets and category in FRAME_TYPE_LABELS:
                        if presets[active_preset].get(category) != font.choice:
                            updated_profile = dict(presets[active_preset])
                            updated_profile[category] = font.choice
                            presets[active_preset] = updated_profile
                            save_font_presets(presets)
                            presets = load_font_presets()
                    extra_out['presets'] = presets
            if 'bubble_box' in d:
                masks.pop(b.id, None)
                masks.pop('undo:' + b.id, None)
                masks_mutated = True
        elif action == 'page_font':
            previous = {item.id: [item.font_choice, item.text_layer.get('manual_font', True if item.manual_font else None)] for item in p.bubbles}
            applied = {}
            for item in p.bubbles:
                requested = d.get('fonts', {}).get(item.id) if 'fonts' in d else [d['font'], True]
                if requested is None:
                    continue
                font, manual = requested
                info = resolve_font(normalize_font_choice(font))
                item.font_choice = info.choice
                item.manual_font = bool(manual)
                if item.text_layer:
                    item.text_layer.update(font=info.postscript, font_choice=info.choice)
                if item.text_layer:
                    if manual is None:
                        item.text_layer.pop('manual_font', None)
                    else:
                        item.text_layer['manual_font'] = manual
                applied[item.id] = [item.font_choice, manual]
            extra_out.update(previous=previous, applied=applied)
            note = f"เปลี่ยนฟอนต์ทั้งหน้า ({len(applied)} บอลลูน) {d.get('font', '')} เรียบร้อย"
        elif action == 'add_bubble':
            box = _clip_bubble_box(d.get('box'), size_im)
            default_font = _preset_font_choice_fast(active_preset, 'normal')
            init_rot = None
            if d.get('rotation') is not None and d.get('rotation') != '':
                try:
                    rv = float(d['rotation'])
                    if math.isfinite(rv) and -180 <= rv <= 180:
                        init_rot = round(rv, 2)
                except (TypeError, ValueError):
                    pass
            new_b = core.Bubble(
                box=box,
                text='',
                translation='',
                lines=[],
                score=1.0,
                engine='manual',
                frame_type='normal',
                font_choice=default_font,
                custom_rotation=init_rot,
                ocr_conf=0.0,
                ocr_low_conf=False,
            )
            p.bubbles.append(new_b)
            extra_out['id'] = new_b.id
            note = 'เพิ่มกรอบใหม่แล้ว — ย้าย/หมุน/ปรับขนาดได้ด้วย V หรือกด RapidOCR ช่องนี้'
        elif action == 'delete_bubble' and b:
            p.bubbles = [v for v in p.bubbles if v.id != b.id]
            p.clean_patches = [v for v in p.clean_patches if v.get('bubble_id') != b.id]
            masks.pop(b.id, None)
            masks.pop('undo:' + b.id, None)
            mask_sessions.pop((key, n, b.id), None)
            masks_mutated = True
            patches_mutated = True
            note = 'ลบกรอบแล้ว'
        elif action == 'ocr_bubble' and b:
            lang = d.get('lang', 'ko+en')
            txt, sc = _ocr_single_bubble_rapid(get_im(), b, lang=lang, rotation=d.get('rotation'))
            extra_out['text'] = txt
            extra_out['score'] = sc
            extra_out['ocr_conf'] = b.ocr_conf
            extra_out['ocr_low_conf'] = b.ocr_low_conf
            note = f'RapidOCR ช่องนี้สำเร็จ ({round(sc * 100)}%)' if txt else 'RapidOCR ไม่พบข้อความในกรอบนี้'
        elif action == 'fx' and b and b.translation:
            im_fx = get_im()
            sampled=sample_style(im_fx,_page_clean_image(p) if _has_clean_image(p) else None,b,include_color=True)
            if 'color' not in sampled:
                raise HTTPException(status_code=400, detail='ดูดสี Auto: แยกเนื้อตัวอักษรจากพื้นหลังไม่ได้')
            color=sampled.pop('color')
            text_update(im_fx,p,b,{'style':sampled,'color':color})
            number=p.bubbles.index(b)+1
            stroke='เปิด' if sampled['stroke']['enabled'] else 'ปิด'
            gradient='เปิด' if sampled['gradient']['enabled'] else 'ปิด'
            note=f'ดูดสี Auto (B{number:02d}): สีหลัก #{bytes(color).hex().upper()} · Stroke: {stroke} · Gradient: {gradient}'
        elif action == 'ocr':
            if p.bubbles and not d.get('replace'):
                raise HTTPException(status_code=400, detail='ยืนยันการอ่าน OCR ใหม่ก่อน')
            lang = d.get('lang', 'ko+en')
            engine = d.get('engine', 'auto')
            for old in p.bubbles:
                masks.pop(old.id, None)
                masks.pop('undo:' + old.id, None)
                mask_sessions.pop((key, n, old.id), None)
            p.bubbles = _filter_ocr_bubbles(reader(lang=lang, engine=engine, neural=True, type_scan=False).scan(get_im()))
            for item in p.bubbles:
                item.font_choice, _ = resolve_preset_font(active_preset, item.frame_type or 'normal')
            p.clean_patches = []
            masks_mutated = True
            patches_mutated = True
        elif action == 'translate':
            from gemini_translator import resolve_api_key, translate_pages_with_gemini

            file_key = _read_saved_gemini_key()
            api_key = ''
            try:
                api_key = resolve_api_key(file_key or None)
            except RuntimeError:
                return JSONResponse(
                    {
                        'detail': (
                            'ยังไม่ได้ตั้งค่า Gemini API Key — ไม่ใส่ก็ใช้ OCR, คลีน, จัดฟอนต์ และ Export PSD '
                            'ได้ครบทุกอย่าง ยกเว้นปุ่ม Gemini แปลอัตโนมัติ (ใส่ Key ได้ที่หน้าตั้งค่า ⚙)'
                        ),
                        'code': 'MISSING_GEMINI_KEY',
                    },
                    status_code=400,
                )
            temp = core.Page(p.path, targets)
            hint = ('เกลาสำนวนคำแปลเดิม: ' + b.translation) if b else ''
            translate_pages_with_gemini([temp], api_key=api_key, overwrite=True, translation_note=hint)
            for item in targets:
                if not item.manual_font and not (item.text_layer or {}).get('manual_font'):
                    item.font_choice, _ = resolve_preset_font(active_preset, item.frame_type or 'normal')
                text_update(get_im(), p, item, {'translation': item.translation}, font_preset=active_preset)
        elif action == 'paint' and b:
            reg = decode_region(masks[b.id]) if b.id in masks else prepare_region(get_clean_src(), b)
            history = masks.setdefault('undo:' + b.id, [])
            history.append(masks.get(b.id))
            del history[:-8]
            _paint_on_region(reg, d['points'], d['radius'], erase=bool(d.get('erase')))
            masks[b.id] = encode_region(reg)
            masks_mutated = True
        elif action == 'undo' and b:
            history = masks.get('undo:' + b.id, [])
            if history:
                prev = history.pop()
                if prev:
                    masks[b.id] = prev
                else:
                    masks.pop(b.id, None)
                masks_mutated = True
        elif action == 'mask_start' and is_freehand:
            mask_sessions.pop((key, n, FREEHAND_MASK_ID), None)
            sess = _get_or_init_freehand_session(key, n, _page_clean_image_ro(p))
            if 'session_token' in d:
                sess['session_token'] = d.get('session_token')
            return dict(
                page=summary(p),
                has_preview=False,
                freehand=True,
                note='โหมดคลีนอิสระ (Remove Tool) — ระบายจุดที่ต้องการลบแล้วกด Enter หรือ ตกลง ได้เลย',
            )
        elif action == 'mask_undo' and is_freehand:
            sess = _get_or_init_freehand_session(key, n, _page_clean_image(p))
            had_preview = sess.get('preview_patch') is not None or bool(sess.get('preview_patches'))
            sess['preview_patch'] = None
            sess['preview_patches'] = None
            if sess['undo']:
                prev_reg, prev_has_strokes = sess['undo'].pop()
                sess['region'] = prev_reg
                sess['has_strokes'] = prev_has_strokes
                note = 'ย้อน Mask แล้ว'
            elif had_preview:
                note = 'ยกเลิกภาพ Preview แล้ว'
            else:
                note = 'ไม่มีประวัติ Mask ให้ย้อน'
            return dict(page=summary(p), has_preview=False, note=note)
        elif action in ('mask_preview', 'mask_inpaint') and is_freehand:
            mask_src = _page_clean_image(p)
            sess = _get_or_init_freehand_session(key, n, mask_src)
            reg = sess['region']
            if not sess.get('has_strokes') or not np.any(reg.mask):
                return dict(page=summary(p), has_preview=False, note='กรุณาระบายบริเวณที่ต้องการคลีนก่อน')
            cleaner = get_cleaner()
            if action == 'mask_inpaint' or d.get('engine') == 'diffusion':
                from diffusion_cleaner import repair
                repaired, mask = repair(reg, cleaner, sess['source'])
                sess['preview_patches'] = None
                sess['preview_patch'] = encode_patch(reg.box, repaired, mask, 'diffusion', '')
                return dict(page=summary(p), has_preview=True, method='diffusion',
                            note='AI วาดซ่อมเสร็จแล้ว กดตกลง (หรือ Enter) เพื่อบันทึก')
            is_sfx_sess = bool(sess.get('sfx_mode', False))
            auto_glow = bool(d.get('auto_expand_glow', is_sfx_sess))
            use_sfx_params = auto_glow or is_sfx_sess
            patches, method, quality = _clean_freehand_clusters(
                cleaner,
                sess['source'],
                reg,
                method=d.get('method', 'lama'),
                color=d.get('color'),
                cancel=cancel,
                auto_expand_glow=auto_glow,
                context_pad=(128 if is_sfx_sess else None),
                feather_px=(4 if use_sfx_params else 0),
            )
            sess['preview_patches'] = patches
            sess['preview_patch'] = patches[0] if len(patches) == 1 else None
            return dict(
                page=summary(p),
                has_preview=True,
                method=method,
                note=f'Preview คลีนอิสระ ({method}) · ' + quality_note(quality),
            )
        elif action == 'mask_apply' and is_freehand:
            sess = mask_sessions.get((key, n, FREEHAND_MASK_ID))
            if sess is None:
                sess = _get_or_init_freehand_session(key, n, _page_clean_image(p))
            reg = sess['region']
            if not sess.get('has_strokes') or not np.any(reg.mask):
                mask_sessions.pop((key, n, FREEHAND_MASK_ID), None)
                return dict(page=summary(p), has_preview=False, note='ยังไม่ได้ระบายจุดที่จะคลีน')
            preview_patches = sess.get('preview_patches')
            preview_patch = sess.get('preview_patch')
            if preview_patches:
                patches = [copy.deepcopy(pt) for pt in preview_patches]
            elif preview_patch is not None:
                patches = [copy.deepcopy(preview_patch)]
            else:
                cleaner = get_cleaner()
                is_sfx_sess = bool(sess.get('sfx_mode', False))
                auto_glow = bool(d.get('auto_expand_glow', is_sfx_sess))
                use_sfx_params = auto_glow or is_sfx_sess
                patches, _, _ = _clean_freehand_clusters(
                    cleaner,
                    sess['source'],
                    reg,
                    method=d.get('method', 'lama'),
                    color=d.get('color'),
                    cancel=cancel,
                    auto_expand_glow=auto_glow,
                    context_pad=(128 if is_sfx_sess else None),
                    feather_px=(4 if use_sfx_params else 0),
                )
            before_clean_snap_id = _save_clean_snapshot(key, n, p, masks, '')
            for pt in patches:
                pt['bubble_id'] = ''
                p.clean_patches.append(pt)
            after_clean_snap_id = _save_clean_snapshot(key, n, p, masks, '')
            mask_sessions.pop((key, n, FREEHAND_MASK_ID), None)
            extra_out['before_clean_snap_id'] = before_clean_snap_id
            extra_out['after_clean_snap_id'] = after_clean_snap_id
            extra_out['dirty_patches'] = [dp for dp in (_dirty_patch_payload(pt) for pt in patches) if dp is not None]
            extra_out['applied'] = True
            patches_mutated = True
            note = 'คลีนอิสระเรียบร้อย (บันทึกลงภาพคลีนโดยไม่สร้างกรอบเพิ่ม)'
        elif action == 'mask_cancel' and is_freehand:
            skey = (key, n, FREEHAND_MASK_ID)
            existing = mask_sessions.get(skey)
            req_tok = d.get('session_token')
            if (
                existing is not None
                and req_tok is not None
                and existing.get('session_token') is not None
                and existing.get('session_token') != req_tok
            ):
                return dict(page=summary(p), has_preview=False, ignored=True, note='')
            mask_sessions.pop(skey, None)
            return dict(page=summary(p), has_preview=False, note='ยกเลิกโหมดคลีนอิสระแล้ว')
        elif action == 'mask_start' and b:
            mask_sessions.pop((key, n, b.id), None)
            mask_src = _mask_src_for_bubble(b.id)
            sess = _get_or_init_mask_session(key, n, mask_src, b, masks)
            if 'session_token' in d:
                sess['session_token'] = d.get('session_token')
            return dict(
                page=summary(p),
                has_preview=False,
                note='โหมดแก้ Mask รายช่อง — ระบายเพิ่ม/ลบ แล้วกด Preview หรือ Enter เพื่อบันทึก',
            )
        elif action=='mask_rebuild' and b:
            mask_src = _mask_src_for_bubble(b.id)
            sess=_get_or_init_mask_session(key,n,mask_src,b,masks)
            sess['undo'].append(copy.deepcopy(sess['region']))
            del sess['undo'][:-50]
            sess['region']=prepare_region(mask_src,b,margin=max(0,min(96,int(d['margin']))),grow=max(0,min(32,int(d['grow']))))
            sess['preview_patch']=None
            return dict(note='สร้างมาสก์ร่างใหม่แล้ว')
        elif action == 'mask_undo' and b:
            sess = mask_sessions.get((key, n, b.id))
            if sess is None:
                mask_src = _mask_src_for_bubble(b.id)
                sess = _get_or_init_mask_session(key, n, mask_src, b, masks)
            had_preview = sess.get('preview_patch') is not None
            sess['preview_patch'] = None
            if sess['undo']:
                sess['region']=sess['undo'].pop()
                note = 'ย้อน Mask แล้ว'
            elif had_preview:
                note = 'ยกเลิกภาพ Preview แล้ว'
            else:
                note = 'ไม่มีประวัติ Mask ให้ย้อน'
            return dict(page=summary(p), has_preview=False, note=note)
        elif action in ('mask_preview', 'mask_inpaint') and b:
            sess = mask_sessions.get((key, n, b.id))
            if sess is None:
                mask_src = _mask_src_for_bubble(b.id)
                sess = _get_or_init_mask_session(key, n, mask_src, b, masks)
            else:
                mask_src = sess.get('source') or get_clean_src()
            reg = sess['region']
            cleaner = get_cleaner()
            if action == 'mask_inpaint' or d.get('engine') == 'diffusion':
                from diffusion_cleaner import repair
                repaired, mask = repair(reg, cleaner, mask_src)
                sess['preview_patch'] = encode_patch(reg.box, repaired, mask, 'diffusion', b.id)
                return dict(page=summary(p), has_preview=True, method='diffusion',
                            note='AI วาดซ่อมเสร็จแล้ว กดตกลง (หรือ Enter) เพื่อบันทึก')
            method_req = d.get('method', 'auto')
            auto_glow = bool(d.get('auto_expand_glow', False))
            work_reg = copy.deepcopy(reg)
            if auto_glow and method_req in ('lama', 'legacy_big_lama', 'auto'):
                work_reg.mask = expand_glow_halo_mask(
                    work_reg.image, work_reg.mask, safe=work_reg.safe, min_expand_px=6, max_expand_px=14
                )
                mys, mxs = np.nonzero(work_reg.mask)
                span = max(int(mxs.max() - mxs.min()) + 1, int(mys.max() - mys.min()) + 1) if len(mxs) else 64
                work_reg.context_pad = dynamic_lama_context_pad(span, sfx_glow=True)
                work_reg.feather_px = 4
            else:
                work_reg.context_pad = 0
                work_reg.feather_px = 0
            verify = None if (work_reg.manual_edited or method_req == 'solid') else _make_verifier(work_reg)
            repaired, mask, method, quality = clean_checked(
                cleaner, work_reg, method=method_req, color=d.get('color'), cancel=cancel, reader=verify
            )
            patch = encode_patch(work_reg.box, repaired, mask, method, b.id)
            patch['quality'] = quality
            sess['preview_patch'] = patch
            return dict(
                page=summary(p),
                has_preview=True,
                method=method,
                note=f'Preview ({method}) · '+quality_note(quality),
            )
        elif action == 'mask_apply' and b:
            sess = mask_sessions.get((key, n, b.id))
            if sess is None:
                mask_src = _mask_src_for_bubble(b.id)
                sess = _get_or_init_mask_session(key, n, mask_src, b, masks)
            reg = sess['region']
            patch = sess.get('preview_patch')
            if patch is None:
                cleaner = get_cleaner()
                method_req = d.get('method', 'auto')
                auto_glow = bool(d.get('auto_expand_glow', False))
                work_reg = copy.deepcopy(reg)
                if auto_glow and method_req in ('lama', 'legacy_big_lama', 'auto'):
                    work_reg.mask = expand_glow_halo_mask(
                        work_reg.image, work_reg.mask, safe=work_reg.safe, min_expand_px=6, max_expand_px=14
                    )
                    mys, mxs = np.nonzero(work_reg.mask)
                    span = max(int(mxs.max() - mxs.min()) + 1, int(mys.max() - mys.min()) + 1) if len(mxs) else 64
                    work_reg.context_pad = dynamic_lama_context_pad(span, sfx_glow=True)
                    work_reg.feather_px = 4
                else:
                    work_reg.context_pad = 0
                    work_reg.feather_px = 0
                verify = None if (work_reg.manual_edited or method_req == 'solid') else _make_verifier(work_reg)
                repaired, mask, method, quality = clean_checked(
                    cleaner, work_reg, method=method_req, color=d.get('color'), cancel=cancel, reader=verify
                )
                patch = encode_patch(work_reg.box, repaired, mask, method, b.id)
                patch['quality'] = quality
            before_clean_snap_id = _save_clean_snapshot(key, n, p, masks, b.id)
            masks[b.id] = encode_region(reg)
            p.clean_patches = [v for v in p.clean_patches if v.get('bubble_id') != b.id] + [patch]
            after_clean_snap_id = _save_clean_snapshot(key, n, p, masks, b.id)
            mask_sessions.pop((key, n, b.id), None)
            extra_out['before_clean_snap_id'] = before_clean_snap_id
            extra_out['after_clean_snap_id'] = after_clean_snap_id
            dp_one = _dirty_patch_payload(patch)
            extra_out['dirty_patches'] = [dp_one] if dp_one is not None else []
            extra_out['applied'] = True
            masks_mutated = True
            patches_mutated = True
            note = 'บันทึกผล Clean ของกรอบนี้แล้ว'
        elif action == 'mask_cancel':
            cancel_bid = effective_bid or (b.id if b else '')
            if cancel_bid:
                skey = (key, n, cancel_bid)
                existing = mask_sessions.get(skey)
                req_tok = d.get('session_token')
                if (
                    existing is not None
                    and req_tok is not None
                    and existing.get('session_token') is not None
                    and existing.get('session_token') != req_tok
                ):
                    return dict(page=summary(p), has_preview=False, ignored=True, note='')
                mask_sessions.pop(skey, None)
            return dict(page=summary(p), has_preview=False, note='ยกเลิกการแก้ Mask แล้ว (ไม่บันทึกทับ)')
        elif action == 'crop':
            return _crop_page_in_place(key, n, pages, masks, d)
        elif action == 'crop_undo':
            hist = crop_history.get((key, n), {}).get('undo', [])
            if not hist:
                raise HTTPException(status_code=400, detail='ไม่มีประวัติ Crop ให้ย้อนกลับ')
            snap = hist.pop()
            _apply_page_crop_snapshot(key, n, p, masks, snap)
            save(key, '', pages, masks)
            return dict(page=summary(p), restored=True, note='Undo: ย้อนการ Crop ภาพแล้ว')
        elif action == 'crop_restore':
            sid = str(d.get('snapshot_id') or '')
            snap = crop_snapshots.get(sid)
            if not snap or snap.get('key') != key or snap.get('n') != n:
                raise HTTPException(status_code=400, detail='ไม่พบประวัติ Crop สำหรับคืนค่า')
            _apply_page_crop_snapshot(key, n, p, masks, snap)
            save(key, '', pages, masks)
            return dict(page=summary(p), restored=True, note='คืนสภาพภาพสำเร็จ')
        elif action == 'clean_restore':
            sid = str(d.get('snapshot_id') or '').strip()
            snap = clean_snapshots.get(sid)
            if not snap or snap.get('key') != key or snap.get('n') != n:
                raise HTTPException(status_code=400, detail='ไม่พบประวัติการคลีนสำหรับคืนค่า')
            p.clean_patches = copy.deepcopy(snap['clean_patches'])
            snap_bid = snap.get('bubble_id') or ''
            if snap_bid:
                if snap.get('had_mask') and snap.get('mask') is not None:
                    masks[snap_bid] = copy.deepcopy(snap['mask'])
                else:
                    masks.pop(snap_bid, None)
            for skey in [k for k in mask_sessions if k[0] == key and k[1] == n]:
                mask_sessions.pop(skey, None)
            save(key, '', pages, masks)
            return dict(page=summary(p), restored=True, note='คืนสภาพภาพคลีนแล้ว')
        elif action == 'clean':
            cleaner = get_cleaner()
            clean_src = get_clean_src()
            review = 0
            new_patches = []
            for item in targets:
                reg = decode_region(masks[item.id]) if masks.get(item.id, {}).get('manual_edited') else auto_region(clean_src,item)
                if reg is None:
                    continue
                reg.context_pad = 0
                reg.feather_px = 0
                repaired, mask, method, quality = clean_checked(
                    cleaner, reg, cancel=cancel, reader=_make_verifier(reg)
                )
                patch = encode_patch(reg.box, repaired, mask, method, item.id)
                patch['quality'] = quality
                review += int(quality['needs_review'])
                p.clean_patches = [v for v in p.clean_patches if v.get('bubble_id') != item.id] + [patch]
                new_patches.append(patch)
            extra_out['dirty_patches'] = [dp for dp in (_dirty_patch_payload(pt) for pt in new_patches) if dp is not None]
            patches_mutated = True
            note = f'คลีน {len(targets)} กรอบ • ต้องตรวจเพิ่ม {review}'
        else:
            raise HTTPException(status_code=400, detail='เลือกกรอบข้อความก่อนใช้คำสั่งนี้')
        dirty_idx = None if extra_out.get('following_pages') else n
        save(
            key,
            '',
            pages,
            masks,
            dirty_page_idx=dirty_idx,
            dirty_masks=masks_mutated,
            dirty_patches=patches_mutated,
        )
        return dict(page=summary(p), note=note, **extra_out)


@app.post('/api/pages/{page_id}/crop')
def crop_page_by_id(page_id: str, d: dict):
    with lock:
        candidate_keys = []
        if d.get('key'):
            candidate_keys.append(str(d['key']))
        else:
            with closing(store()) as db:
                candidate_keys = [row[0] for row in db.execute('SELECT id FROM projects ORDER BY rowid DESC')]
        for proj_key in candidate_keys:
            try:
                pages, masks = load(proj_key)
            except Exception:
                continue
            for idx, pg in enumerate(pages):
                if pg.id == page_id:
                    return _crop_page_in_place(proj_key, idx, pages, masks, d)
        raise HTTPException(404, 'ไม่พบหน้าที่ต้องการ Crop')


def _unique_path(folder: Path, stem: str, suffix: str) -> Path:
    candidate = folder / f'{stem}{suffix}'
    idx = 1
    while candidate.exists():
        candidate = folder / f'{stem}_{idx}{suffix}'
        idx += 1
    return candidate


@app.post('/api/{key}/legacy')
def open_advanced(key:str):
    pages,masks=load(key)
    dest=ROOT/key/'advanced'/uuid.uuid4().hex/'project.json'
    _write_json_project_file(dest,pages,masks,project_name(key),project_font_preset(key))
    subprocess.Popen([sys.executable,str(Path(core.__file__)), '--project',str(dest)])
    return dict(path=str(dest))


@app.post('/api/{key}/stitch')
def stitch_project(key:str,d:dict):
    pages,masks=load(key)
    child=uuid.uuid4().hex
    drafts={(p.id,b.id):decode_region(masks[b.id]) for p in pages for b in p.bubbles if b.id in masks}
    height=int(d.get('height',15000))
    width=int(d.get('width',720))
    if not 100<=width<=8192 or not 256<=height<=30000:raise ValueError('ขนาด SmartStitch อยู่นอกช่วงที่รองรับ')
    result,regions,note=core.stitch_pages(pages,drafts,height,'User Customized Width',width,
        'Smart Pixel Comparison',90,5,0,ROOT/child/'stitched_pages',cancel,lambda _:None,strict=True)
    name=project_name(key)+' [stitched]'
    save(child,name,result,{bid:encode_region(region) for (_,bid),region in regions.items()},font_preset=project_font_preset(key))
    return dict(key=child,name=name,note=note)


def _alpha_composite_clipped(canvas: Image.Image, tile: Image.Image, left: int, top: int):
    sx = max(0, -left)
    sy = max(0, -top)
    dx = max(0, left)
    dy = max(0, top)
    if sx >= tile.width or sy >= tile.height or dx >= canvas.width or dy >= canvas.height:
        return
    cw = min(tile.width - sx, canvas.width - dx)
    ch = min(tile.height - sy, canvas.height - dy)
    if cw <= 0 or ch <= 0:
        return
    canvas.alpha_composite(tile, (dx, dy), (sx, sy, sx + cw, sy + ch))


JPG_EXPORT_DEFAULT_QUALITY = 95
JPG_EXPORT_MIN_QUALITY = 80
JPG_EXPORT_MAX_QUALITY = 100
JPG_EXPORT_SUBSAMPLING = 0  # 4:4:4 chroma subsampling (zero chroma bleed on sharp text/stroke edges)
JPG_EXPORT_OPTIMIZE = True


def save_export_jpg(rgb_img: Image.Image, out: Path, quality: int = JPG_EXPORT_DEFAULT_QUALITY) -> Path:
    """Save full-resolution RGB page as Photoshop-grade JPEG (4:4:4 subsampling=0, optimize=True, Q95..100)."""
    q = max(JPG_EXPORT_MIN_QUALITY, min(JPG_EXPORT_MAX_QUALITY, int(round(float(quality)))))
    rgb = rgb_img if rgb_img.mode == 'RGB' else rgb_img.convert('RGB')
    rgb.save(
        out,
        format='JPEG',
        quality=q,
        subsampling=JPG_EXPORT_SUBSAMPLING,
        optimize=JPG_EXPORT_OPTIMIZE,
    )
    return out


def render_page_for_jpg(page, include_overlays: bool = True) -> Image.Image:
    """Directly composite clean/inpaint -> image_overlays -> SSAA Thai text (with color_spans & 4 fx) -> RGB.

    Preserves 100% original page resolution (width x height) and never crops text tiles to bubble_box/editor_box.
    Shared 1:1 by both Export JPG and Export PNG (lossless 100%).
    """
    from text_layout import composite_rich_text_on_canvas, is_current
    from photoshop_export import _sync_bubble_text_layer

    clean_im = _page_clean_image(page)
    canvas = clean_im.convert('RGBA')

    if include_overlays:
        # 1. Image overlays (above clean/inpaint, below Text Layers)
        for ov in (getattr(page, 'image_overlays', None) or []):
            if not isinstance(ov, dict) or ov.get('visible', True) is False:
                continue
            ip = str(ov.get('image_path') or '').strip()
            if not ip or not Path(ip).is_file():
                continue
            try:
                with Image.open(ip) as sim:
                    rgba = sim.convert('RGBA')
            except Exception:
                continue
            x = float(ov.get('x', 0.0) or 0.0)
            y = float(ov.get('y', 0.0) or 0.0)
            w = max(1, int(round(float(ov.get('width', rgba.width) or rgba.width))))
            h = max(1, int(round(float(ov.get('height', rgba.height) or rgba.height))))
            rot = float(ov.get('rotation', 0.0) or 0.0)
            op_raw = ov.get('opacity', 100)
            op = max(0, min(100, int(round(float(100 if op_raw is None else op_raw)))))
            if op <= 0:
                continue
            if rgba.size != (w, h):
                rgba = rgba.resize((w, h), Image.Resampling.LANCZOS)
            if op < 100:
                alpha = rgba.getchannel('A')
                scale_a = op / 100.0
                alpha = alpha.point(lambda a: int(round(a * scale_a)))
                rgba.putalpha(alpha)
            cx = x + w / 2.0
            cy = y + h / 2.0
            if abs(rot) >= 0.05:
                rgba = rgba.rotate(-rot, resample=Image.Resampling.BICUBIC, expand=True)
                left = int(round(cx - rgba.width / 2.0))
                top = int(round(cy - rgba.height / 2.0))
            else:
                left = int(round(x))
                top = int(round(y))
            _alpha_composite_clipped(canvas, rgba, left, top)

        # 2. Thai text layers (topmost, with color_spans + Stroke/Color Overlay/Gradient/Outer Glow + Auto Leading 120%)
        orig_im = None
        for b in (page.bubbles or []):
            if not (b.translation or '').strip():
                continue
            if isinstance(b.text_layer, dict) and b.text_layer.get('hidden'):
                continue
            if not is_current(b):
                if orig_im is None:
                    orig_im = _page_original_image(page)
                layer_data = _sync_bubble_text_layer(orig_im, clean_im, clean_im, page, b)
            else:
                layer_data = b.text_layer
            if not isinstance(layer_data, dict) or not layer_data.get('box'):
                continue
            box = layer_data['box']
            center_xy = ((float(box[0]) + float(box[2])) / 2.0, (float(box[1]) + float(box[3])) / 2.0)
            composite_rich_text_on_canvas(canvas, layer_data, center_xy=center_xy)

    bg = Image.new('RGB', canvas.size, (255, 255, 255))
    bg.paste(canvas, mask=canvas.getchannel('A'))
    return bg


@app.post('/api/{key}/export')
def export(key: str, d: dict):
    from photoshop_export import PhotopeaSession, export_psd

    pages, _ = load(key)
    fmt = str(d.get('format', 'psd') or 'psd').strip().lower()
    if fmt not in ('psd', 'mtp', 'all', 'jpg', 'png'):
        raise ValueError('ตัวเลือกส่งออกไม่ถูกต้อง')
    if fmt in ('psd', 'all') and d.get('backend') not in ('photoshop', 'photopea'):
        raise ValueError('ตัวเลือกส่งออกไม่ถูกต้อง')
    if fmt == 'mtp' and d.get('backend') not in (None, '', 'photoshop', 'photopea'):
        raise ValueError('ตัวเลือกส่งออกไม่ถูกต้อง')
    try:
        jpg_quality = max(
            JPG_EXPORT_MIN_QUALITY,
            min(JPG_EXPORT_MAX_QUALITY, int(round(float(d.get('jpg_quality', JPG_EXPORT_DEFAULT_QUALITY))))),
        )
    except Exception:
        jpg_quality = JPG_EXPORT_DEFAULT_QUALITY
    include_overlays = bool(d.get('include_overlays', True))
    scope = str(d.get('scope') or 'all').strip().lower()
    if scope not in ('all', 'current'):
        raise ValueError('ขอบเขตการส่งออกไม่ถูกต้อง')
    if not pages:
        raise ValueError('ไม่มีหน้าการ์ตูนในโปรเจกต์สำหรับส่งออก')
    if scope == 'current':
        raw_idx = d.get('page_index', 0)
        try:
            page_index = int(raw_idx)
        except (TypeError, ValueError) as exc:
            raise ValueError('เลขหน้าที่ต้องการส่งออกไม่ถูกต้อง') from exc
        if page_index < 0 or page_index >= len(pages):
            raise ValueError(f'ไม่พบหน้า {page_index + 1} ในโปรเจกต์นี้')
        export_items = [(page_index + 1, pages[page_index])]
    else:
        export_items = list(enumerate(pages, 1))
    export_pages = [p for _, p in export_items]
    job = uuid.uuid4().hex
    dest_dir = str(d.get('destination') or '').strip()
    if dest_dir:
        folder = Path(dest_dir).resolve()
        folder.mkdir(parents=True, exist_ok=True)
    else:
        folder = ROOT / key / 'exports' / job
        folder.mkdir(parents=True)
    stem = Path(project_name(key)).stem or 'project'
    active_preset = project_font_preset(key)
    preset_map = load_font_presets().get(active_preset) or DEFAULT_FONT_PRESETS['1. มังฮวาเกาหลี']
    progress = jobs[job] = dict(
        done=False,
        value=0,
        status='กำลังเตรียมไฟล์',
        files=[],
        paths=[],
        folder=str(folder),
        scope=scope,
        page_index=export_items[0][0] - 1 if scope == 'current' else None,
    )

    def run():
        try:
            from photopea_export import TALL_IMAGE_THRESHOLD, TALL_TIMEOUT_MS

            files = []
            total_export = len(export_items)
            if fmt in ('jpg', 'png'):
                is_png = fmt == 'png'
                ext = '.png' if is_png else '.jpg'
                label = 'PNG' if is_png else 'JPG'
                for step_idx, (page_num, p) in enumerate(export_items, 1):
                    src_psd = str(getattr(p, 'source_psd_path', '') or '')
                    out_stem = Path(src_psd).stem if src_psd else f'{page_num:02}'
                    out = _unique_path(folder, out_stem, ext)
                    if scope == 'current':
                        progress['status'] = f'กำลังส่งออก {label} เฉพาะหน้า {page_num} ({out.name})…'
                    else:
                        progress['status'] = f'กำลังส่งออก {label} หน้า {step_idx}/{total_export} ({out.name})…'
                    started = perf_counter()
                    rgb_img = render_page_for_jpg(p, include_overlays=include_overlays)
                    if is_png:
                        rgb_img.save(out, format='PNG', compress_level=4)
                    else:
                        save_export_jpg(rgb_img, out, quality=jpg_quality)
                    print(f'Exported {out.name} ({perf_counter()-started:.2f}s)', flush=True)
                    files.append(out)
                    progress['value'] = int(step_idx * 95 / total_export)
            else:
                use_photopea = fmt != 'mtp' and d.get('backend') == 'photopea'
                page_dims = []
                for p in export_pages:
                    try:
                        with Image.open(p.path) as pim:
                            page_dims.append((int(pim.width), int(pim.height)))
                    except Exception:
                        page_dims.append((0, 0))
                all_tall = bool(page_dims) and all(max(w, h) > TALL_IMAGE_THRESHOLD for w, h in page_dims)
                session_ctx = (
                    PhotopeaSession(
                        timeout_ms=TALL_TIMEOUT_MS if all_tall else 120000,
                        disable_webgl=all_tall,
                    )
                    if use_photopea
                    else nullcontext()
                )
                with session_ctx as session:
                    for step_idx, (page_num, p) in enumerate(export_items, 1):
                        for b in p.bubbles:
                            if not d.get('fx', True) and b.text_layer:
                                b.text_layer.update(effects())
                        if fmt != 'mtp':
                            visible = copy.copy(p)
                            visible.bubbles = [b for b in p.bubbles if not (b.text_layer or {}).get('hidden')]
                            src_psd = str(getattr(p, 'source_psd_path', '') or '')
                            out_stem = Path(src_psd).stem if src_psd else f'{page_num:02}'
                            out = _unique_path(folder, out_stem, '.psd')
                            pw, ph = page_dims[step_idx - 1]
                            if scope == 'current':
                                if max(pw, ph) > TALL_IMAGE_THRESHOLD:
                                    progress['status'] = f'กำลังส่งออกเฉพาะหน้า {page_num} ({pw:,}×{ph:,} px) ผ่าน {d["backend"]}…'
                                else:
                                    progress['status'] = f'กำลังส่งออกเฉพาะหน้า {page_num} ({out.name}) ผ่าน {d["backend"]}…'
                            elif max(pw, ph) > TALL_IMAGE_THRESHOLD:
                                progress['status'] = f'กำลังส่งออกหน้ายาว {step_idx}/{total_export} ({pw:,}×{ph:,} px) ผ่าน {d["backend"]}…'
                            else:
                                progress['status'] = f'กำลังส่งออกหน้า {step_idx}/{total_export} ผ่าน {d["backend"]}…'
                            started = perf_counter()
                            export_psd(_page_original_image(p), visible, out, backend=d['backend'], session=session)
                            print(f'Exported {out.name} ({perf_counter()-started:.2f}s)', flush=True)
                            files.append(out)
                        if fmt != 'mtp':
                            progress['value'] = int(step_idx * (80 if fmt == 'all' else 95) / total_export)
                if fmt != 'psd':
                    mtp_stem = (f'{stem}_page{export_items[0][0]:02}' if scope == 'current' else stem) if dest_dir else (f'project_page{export_items[0][0]:02}' if scope == 'current' else 'project')
                    out = _unique_path(folder, mtp_stem, '.mtp')
                    progress['status'] = 'กำลังบันทึก MTP…'
                    def update_mtp(event):
                        if event[0] == 'progress':
                            progress['value'] = int(float(event[1]) * .95) if fmt == 'mtp' else 80 + int(float(event[1]) * .15)
                        elif event[0] == 'log':
                            progress['status'] = str(event[1])
                    core.write_mtp(out, export_pages, preset_map, cancel, update_mtp)
                    try:
                        mtp_obj = json.loads(out.read_text(encoding='utf-8-sig'))
                        mtp_obj.setdefault('appSettings', {})['studioFontPreset'] = active_preset
                        core.atomic_json(out, mtp_obj)
                    except Exception:
                        pass
                    files.append(out)
            progress['files'] = [f.name for f in files]
            progress['paths'] = [str(f.resolve()) for f in files]
            if d.get('drive'):
                import gdrive_sync as drive

                dest = drive.create_job_subfolder(drive.PSD_OUTPUT_FOLDER_ID, Path(export_pages[0].path).stem)
                for f in files:
                    progress['status'] = 'กำลังอัปโหลด ' + f.name
                    drive.upload_file_to_folder(f, dest)
            if len(files) == 1:
                done_status = f'ส่งออกสำเร็จ: {files[0].name}'
            elif len(files) > 1:
                done_status = f'ส่งออกสำเร็จ ({len(files)} ไฟล์)'
            else:
                done_status = 'ส่งออกสำเร็จ'
            progress.update(value=100, status=done_status)
            if fmt != 'mtp':
                sounds.play('psd')
        except Exception as exc:
            progress['error'] = str(exc)
        finally:
            progress['done'] = True

    threading.Thread(target=run, name=f'export-{job[:8]}', daemon=True).start()
    return job


@app.get('/api/jobs/{job}/progress')
def progress(job: str):
    if job not in jobs:
        raise HTTPException(404)
    return jobs[job]


@app.get('/api/jobs/{job}/file/{name}')
def download(job: str, name: str):
    data = progress(job)
    if name not in data['files']:
        raise HTTPException(404)
    return FileResponse(Path(data['folder']) / name, filename=name)


app.mount('/', StaticFiles(directory=WEB, html=True), name='studio')


def _shutdown_desktop_app(
    server=None,
    server_thread=None,
    *,
    close_sessions=None,
    exit_fn=None,
    join_timeout: float = 1.5,
):
    """Cleanly close Photopea/Playwright sessions, stop uvicorn, and exit Python without leaving cmd open."""
    global main_window, _active_server
    main_window = None
    _active_server = None
    if close_sessions is None:
        try:
            from photopea_export import close_all_sessions
            close_sessions = close_all_sessions
        except Exception:
            close_sessions = None
    if close_sessions is not None:
        try:
            close_sessions()
        except Exception:
            pass
    if server is not None:
        try:
            server.should_exit = True
        except Exception:
            pass
        try:
            server.force_exit = True
        except Exception:
            pass
    if server_thread is not None and getattr(server_thread, 'is_alive', lambda: False)():
        try:
            server_thread.join(max(0.0, float(join_timeout)))
        except Exception:
            pass
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None:
                stream.flush()
        except Exception:
            pass
    if exit_fn is not None:
        exit_fn(0)


def main():
    with closing(socket.socket()) as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
        url = f'http://127.0.0.1:{port}'
        global _active_server
        server = uvicorn.Server(uvicorn.Config(app, log_level='warning'))
        _active_server = server
        thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
        thread.start()
        import time

        while not server.started and thread.is_alive():
            time.sleep(0.03)
        if not server.started:
            raise RuntimeError('เปิดบริการ localhost ไม่สำเร็จ')
        desktop_closed = False
        fallback_timer = None
        try:
            global main_window
            import webview

            main_window = webview.create_window(
                'Manhwa OCR Editor 5.0',
                url,
                width=1280,
                height=720,
                min_size=(960, 600),
                maximized=True,
            )

            def _on_window_closed():
                nonlocal desktop_closed, fallback_timer
                desktop_closed = True
                try:
                    from photopea_export import close_all_sessions
                    close_all_sessions()
                except Exception:
                    pass
                try:
                    server.should_exit = True
                except Exception:
                    pass
                if fallback_timer is None:
                    fallback_timer = threading.Timer(
                        1.5,
                        _shutdown_desktop_app,
                        kwargs={
                            'server': server,
                            'server_thread': thread,
                            'exit_fn': os._exit,
                            'join_timeout': 0.5,
                        },
                    )
                    fallback_timer.daemon = True
                    fallback_timer.name = 'manhwa-window-close-exit'
                    fallback_timer.start()

            events = getattr(main_window, 'events', None)
            if events is not None and hasattr(events, 'closed'):
                events.closed += _on_window_closed

            webview.start()
            desktop_closed = True
        except Exception:
            main_window = None
            print(url, flush=True)
            webbrowser.open(url)
            thread.join()
        finally:
            if fallback_timer is not None:
                try:
                    fallback_timer.cancel()
                except Exception:
                    pass
            _shutdown_desktop_app(
                server=server,
                server_thread=thread,
                exit_fn=os._exit if desktop_closed else None,
            )


if __name__ == '__main__':
    main()
