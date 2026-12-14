"""Export native editable PSDs via Photoshop COM (default) or Photopea (Playwright).

No hand-built TySh blocks or raster substitutes. When `backend='photopea'` is selected,
headless Chromium drives Photopea without launching Adobe Photoshop Desktop.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from PIL import Image
from photopea_export import PhotopeaSession, TALL_IMAGE_THRESHOLD, TALL_TIMEOUT_MS
from bubble_cleaner import compose_page
from text_layout import FONT_NAME, FONT_POSTSCRIPT, is_current, layout_text, resolve_font, validate_layer

COMPONENT_VERSION='5.0'
DEFAULT_PSD_BACKEND='photoshop'


def resolve_psd_backend(backend=None):
    value=(backend or os.environ.get('MANHWA_PSD_BACKEND') or DEFAULT_PSD_BACKEND).strip().lower()
    if value not in ('photopea','photoshop'):
        raise ValueError(f'ไม่รองรับตัวส่งออก PSD "{value}" (รองรับ photopea หรือ photoshop)')
    return value


def photoshop_progid():
    if os.name!='nt':raise RuntimeError('ส่งออก PSD รุ่นนี้ต้องใช้ Photoshop Desktop บน Windows')
    import winreg
    names=['Photoshop.Application']
    with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT,'') as root:
        index=0
        while True:
            try:name=winreg.EnumKey(root,index);index+=1
            except OSError:break
            if name.startswith('Photoshop.Application.') and name.count('.')==2:names.append(name)
    def priority(name):
        try:return tuple(int(v) for v in name.split('.')[2:])
        except ValueError:return ()
    for name in sorted(names,key=priority,reverse=True):
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT,name+'\\CLSID') as key:
                value,_=winreg.QueryValueEx(key,'')
                if value:return name
        except OSError:continue
    raise RuntimeError('ไม่พบ Photoshop Desktop ที่รองรับการส่งออก PSD กรุณาติดตั้ง/ซ่อม Photoshop ก่อน (ไม่แปลงข้อความเป็นภาพแทน)')


def _ascii_temp_root(fallback_parent):
    """Return a pure-ASCII staging directory so Photoshop COM/ExtendScript never chokes on Thai or `[...]` paths."""
    candidates=[]
    if os.name=='nt':
        pub=os.environ.get('PUBLIC','C:\\Users\\Public')
        if pub:candidates.append(Path(pub)/'ManhwaOCREditorTemp')
        sys_drive=os.environ.get('SystemDrive','C:')
        candidates.append(Path(sys_drive+'\\')/'Temp'/'ManhwaOCREditorTemp')
    candidates.append(Path(tempfile.gettempdir())/'ManhwaOCREditorTemp')
    for root in candidates:
        try:
            if all(ord(c)<128 and c not in '[]' for c in str(root)):
                root.mkdir(parents=True,exist_ok=True)
                probe=root/f'.probe-{os.getpid()}'
                probe.write_bytes(b'')
                probe.unlink(missing_ok=True)
                return root
        except OSError:
            continue
    fallback_parent.mkdir(parents=True,exist_ok=True)
    return fallback_parent


def run_script(script,cancel=None):
    progid=photoshop_progid()
    script=Path(script).resolve()
    started=script.with_suffix('.started')
    marker=json.dumps(str(started),ensure_ascii=True)
    original=script.read_text(encoding='utf-8-sig')
    script.write_text(f'var _started=new File({marker}); _started.open("w"); _started.close();\n'+original,
                      encoding='utf-8-sig')
    # JScript uses IDispatch directly, avoiding .NET's dependency on the registered type library.
    bridge=script.with_name('photoshop_bridge.js')
    bridge.write_text("""function whenReady(call) {
        for (var attempt = 0; ; attempt++) {
            try { return call(); }
            catch (e) {
                var code = e.number >>> 0;
                if ((code !== 0x8001010a && code !== 0x80010001) || attempt >= 30) throw e;
                WScript.Sleep(1000);
            }
        }
    }
    try {
        var ps = whenReady(function() { return new ActiveXObject(WScript.Arguments.Item(0)); });
        whenReady(function() { return ps.DoJavaScriptFile(WScript.Arguments.Item(1)); });
    } catch (e) {
        WScript.StdErr.WriteLine('Photoshop COM 0x' + (e.number >>> 0).toString(16) + ': ' + e.message);
        WScript.Quit(1);
    }""",encoding='ascii')
    host=Path(os.environ['SystemRoot'])/'System32'/'cscript.exe'
    with tempfile.TemporaryFile() as log:
        process=subprocess.Popen([str(host),'//Nologo','//B','//U',str(bridge),progid,str(script)],
            stdout=log,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
        # Photoshop may display a startup billing dialog while COM is waiting.
        # Run UI Automation separately so an unresponsive window cannot stall the exporter.
        helper=None
        start=time.monotonic()
        next_check=start+2
        try:
            while True:
                try:code=process.wait(timeout=.2);break
                except subprocess.TimeoutExpired:
                    if cancel is not None and cancel.is_set():
                        script.with_name('cancel.flag').touch()
                    now=time.monotonic()
                    if now-start>=60 and not started.exists():
                        process.kill()
                        process.wait()
                        raise RuntimeError('Photoshop ไม่เริ่มสคริปต์ภายใน 60 วินาที กรุณาตรวจหน้าต่างแจ้งเตือนใน Photoshop แล้วลองอีกครั้ง')
                    if helper and helper.poll()==0:
                        next_check=float('inf')
                    if now>=next_check and now-start<45 and (helper is None or helper.poll() is not None):
                        tool=Path(__file__).with_name('dismiss_photoshop_payment.ps1')
                        helper=subprocess.Popen(['powershell.exe','-NoProfile','-NonInteractive','-ExecutionPolicy',
                            'Bypass','-File',str(tool)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                            creationflags=subprocess.CREATE_NO_WINDOW)
                        next_check=now+5
        finally:
            if helper and helper.poll() is None:
                helper.kill()
                helper.wait()
        if code:
            log.seek(0);message=log.read().decode('utf-16-le',errors='replace')
            raise RuntimeError('Photoshop ส่งออกไม่สำเร็จ: '+message[-2000:])


def _apply_custom_fonts(folder,job,cancel=None):
    """Apply per-bubble custom fonts in a clean second pass while preserving rotation & exact center."""
    custom=[t for t in job.get('texts',[]) if t.get('font') and t['font']!=job['font']]
    if not custom:
        return []
    font_job={
        'psd':job['output'],
        'report':str(Path(folder)/'font_report.json'),
        'items':[{
            'name':t['name'],
            'ps':t['font'],
            'choice':t.get('font_choice',''),
            'size':t['font_size'],
            'rot':float(t.get('rotation',0) or 0.0),
            'text':str(t.get('text') or ''),
            'color':list(t.get('color') or [0,0,0]),
            'alignment':str(t.get('alignment') or 'center'),
            'color_spans':list(t.get('color_spans') or []),
            'font_spans':list(t.get('font_spans') or []),
            'motion_blur':t.get('motion_blur') or None,
            'cx':float(t['center'][0]) if (isinstance(t.get('center'),list) and len(t['center'])==2) else (float(t['box'][0])+float(t['box'][2]))*0.5,
            'cy':float(t['center'][1]) if (isinstance(t.get('center'),list) and len(t['center'])==2) else (float(t['box'][1])+float(t['box'][3]))*0.5,
        } for t in custom],
    }
    jsx_code=r'''
function _slug(s) { return String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, ''); }
function _writeJson(path, obj) {
  var f = new File(path); f.encoding = 'UTF-8';
  f.open('w'); f.write(obj); f.close();
}
var _prev = null, _doc = null, _dialogs = app.displayDialogs, _oldType = app.preferences.typeUnits;
var _before = app.documents.length;
var _warns = [], _ok = true, _err = '';
try {
  if (_before) _prev = app.activeDocument;
  app.displayDialogs = DialogModes.NO;
  app.preferences.typeUnits = TypeUnits.POINTS;
  _doc = app.open(new File(fontJob.psd));
  var _docRes = (_doc.resolution && _doc.resolution > 0) ? _doc.resolution : 72.0;
  var _ptScale = 72.0 / _docRes;
  var _grp = _doc.layerSets.getByName('TEXT - Thai');
  var _psMap = {}, _slugMap = {};
  for (var fi = 0; fi < app.fonts.length; fi++) {
    var fn = app.fonts[fi];
    _psMap[fn.postScriptName] = fn.postScriptName;
    _slugMap[_slug(fn.postScriptName)] = fn.postScriptName;
    _slugMap[_slug(fn.name)] = fn.postScriptName;
  }
  for (var i = 0; i < fontJob.items.length; i++) {
    var it = fontJob.items[i];
    var target = _psMap[it.ps] || _slugMap[_slug(it.ps)] || _slugMap[_slug(it.choice)];
    if (!target && _slug(it.choice) === 'mnkrasip') target = _slugMap.mnkrasipregular || _slugMap.krasip || _slugMap.mnkrasipbold;
    if (!target && _slug(it.choice) === 'tfmaniwika') target = _slugMap['tfmanawika'];
    if (!target && _slug(it.choice) === 'tfphetai') target = _slugMap['tfphethai'];
    if (!target) {
      _warns.push('ไม่พบฟอนต์ ' + (it.choice || it.ps) + ' ใน Photoshop (ใช้ฟอนต์เริ่มต้นแทน — กรุณาติดตั้งฟอนต์ลงใน Windows แล้วรีสตาร์ท Photoshop)');
      if (it.motion_blur && it.motion_blur.enabled) {
        try {
          var lyrFb = _grp.artLayers.getByName(it.name);
          applyTextMotionBlurSmartFilter(_doc, lyrFb, it, false);
        } catch (eMbFb) {}
      }
      continue;
    }
    var lyr = _grp.artLayers.getByName(it.name);
    var hasRot = Math.abs(it.rot || 0) >= 0.05;
    if (hasRot) lyr.rotate(-it.rot, AnchorPosition.MIDDLECENTER);
    lyr.textItem.font = target;
    var reqSizePt = it.size * _ptScale;
    var appliedSizePt = reqSizePt > 1296.0 ? 1296.0 : reqSizePt;
    lyr.textItem.size = new UnitValue(appliedSizePt, 'pt');
    if ((it.color_spans && it.color_spans.length) || (it.font_spans && it.font_spans.length)) {
      applyTextColorSpans(_doc, lyr, it, false, appliedSizePt, target);
    }
    if (hasRot) lyr.rotate(it.rot, AnchorPosition.MIDDLECENTER);
    var bnd = lyr.bounds;
    var curCx = (bnd[0].as('px') + bnd[2].as('px')) / 2.0;
    var curCy = (bnd[1].as('px') + bnd[3].as('px')) / 2.0;
    if (Math.abs(it.cx - curCx) >= 0.25 || Math.abs(it.cy - curCy) >= 0.25) {
      lyr.translate(new UnitValue(it.cx - curCx, 'px'), new UnitValue(it.cy - curCy, 'px'));
    }
    if (it.motion_blur && it.motion_blur.enabled) {
      applyTextMotionBlurSmartFilter(_doc, lyr, it, false);
    }
  }
  var opts = new PhotoshopSaveOptions(); opts.layers = true;
  _doc.saveAs(new File(fontJob.psd), opts, false, Extension.LOWERCASE);
} catch (e) {
  _ok = false; _err = String(e);
} finally {
  if (_doc) _doc.close(SaveOptions.DONOTSAVECHANGES);
  if (_prev) app.activeDocument = _prev;
  app.preferences.typeUnits = _oldType;
  app.displayDialogs = _dialogs;
  var esc = function(s) { return String(s).replace(/\\/g, '\\\\').replace(/"/g, '\\"').replace(/\r|\n/g, ' '); };
  var wjson = [];
  for (var wi = 0; wi < _warns.length; wi++) wjson.push('"' + esc(_warns[wi]) + '"');
  _writeJson(fontJob.report, '{"ok":' + (_ok ? 'true' : 'false') + ',"error":"' + esc(_err) + '","warnings":[' + wjson.join(',') + ']}');
}
'''
    script=Path(folder)/'apply_fonts.jsx'
    fx_src=Path(__file__).with_name('text_layer_fx.jsx').read_text('utf-8')
    script.write_text('\ufeffvar fontJob = '+json.dumps(font_job,ensure_ascii=True)+';\n'+fx_src+'\n'+jsx_code,encoding='utf-8')
    run_script(script,cancel)
    rep_path=Path(font_job['report'])
    if rep_path.is_file():
        rep=json.loads(rep_path.read_text(encoding='utf-8-sig'))
        if not rep.get('ok'):
            raise RuntimeError('ตั้งค่าฟอนต์ใน Photoshop ไม่สำเร็จ: '+rep.get('error',''))
        return rep.get('warnings',[])
    return []


def _sync_bubble_text_layer(image,work_im,clean_im,page,bubble):
    """Auto-layout a bubble whose translation/font/frame changed or wasn't laid out yet."""
    previous=copy.deepcopy(bubble.text_layer) if isinstance(bubble.text_layer,dict) else {}
    chosen=getattr(bubble,'font_choice',None) or FONT_NAME
    preserved_size=int(getattr(bubble,'custom_size',0) or 0)
    if (
        preserved_size<=0
        and previous
        and (previous.get('manual_position') or previous.get('manual_size') or previous.get('psd_imported'))
        and previous.get('font_size')
    ):
        preserved_size=int(round(float(previous['font_size'])))
    layer=layout_text(
        work_im,
        bubble,
        bubble.translation,
        font_choice=chosen,
        original=image,
        cleaned=clean_im,
        custom_size=preserved_size,
        custom_width=getattr(bubble,'custom_width',0),
        text_offset=getattr(bubble,'text_offset',[]),
        custom_rotation=getattr(bubble,'custom_rotation',None),
        page_bubbles=page.bubbles,
    )
    if previous.get('alignment') in ('left','center','right'):
        layer['alignment']=previous['alignment']
    if previous.get('manual_effects') and isinstance(previous.get('color'),list) and len(previous['color'])==3:
        layer['color']=previous['color']
    if previous.get('hidden'):
        layer['hidden']=True
    # Never shrink user-configured font_size or lose explicit line breaks / center position during export sync.
    if previous and (previous.get('manual_position') or previous.get('manual_size') or previous.get('psd_imported')):
        if previous.get('font_size'):
            layer['font_size']=float(previous['font_size'])
            layer['custom_size']=round(float(previous['font_size']))
        if previous.get('editor_box'):
            layer['editor_box']=list(previous['editor_box'])
        if previous.get('box'):
            layer['box']=list(previous['box'])
        if previous.get('text_size'):
            layer['text_size']=list(previous['text_size'])
        if previous.get('rotation') is not None:
            layer['rotation']=previous['rotation']
        if previous.get('custom_rotation') is not None:
            layer['custom_rotation']=previous['custom_rotation']
        prev_txt=str(previous.get('text') or '')
        cur_tr=(bubble.translation or '').strip().replace('\r\n','\n').replace('\r','\n')
        if prev_txt and ''.join(prev_txt.split())==''.join(cur_tr.split()):
            layer['text']=prev_txt
        for flag in ('manual_position','manual_size','psd_imported','psd_font_size'):
            if flag in previous:
                layer[flag]=previous[flag]
    bubble.text_layer=layer
    return layer


def _clean_file_sha256(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda: f.read(1024*1024), b''):
            h.update(chunk)
    return h.hexdigest()


def _inpaint_was_modified(page):
    """Return True iff clean/brush edits exist or clean.png hash differs from imported PSD baseline."""
    if getattr(page,'clean_patches',None):
        return True
    base_hash=str(getattr(page,'inpaint_base_hash','') or '').strip()
    if not base_hash:
        return False
    clean_path_raw=str(getattr(page,'clean_path','') or '').strip()
    if not clean_path_raw or not Path(clean_path_raw).is_file():
        return True
    try:
        return _clean_file_sha256(clean_path_raw)!=base_hash
    except OSError:
        return True


def _prepare_overlay_jobs(folder, page):
    """Stage visible image_overlays as cropped RGBA PNGs with exact size/rotation/position."""
    overlays_out = []
    raw_list = getattr(page, 'image_overlays', None) or []
    for idx, ov in enumerate(raw_list):
        if not isinstance(ov, dict):
            continue
        if ov.get('visible', True) is False:
            continue
        ip = str(ov.get('image_path') or '').strip()
        if not ip or not Path(ip).is_file():
            continue
        try:
            with Image.open(ip) as src_im:
                rgba = src_im.convert('RGBA')
        except Exception:
            continue
        x = float(ov.get('x', 0.0) or 0.0)
        y = float(ov.get('y', 0.0) or 0.0)
        w = max(1, int(round(float(ov.get('width', rgba.width) or rgba.width))))
        h = max(1, int(round(float(ov.get('height', rgba.height) or rgba.height))))
        rot = float(ov.get('rotation', 0.0) or 0.0)
        op_raw = ov.get('opacity', 100)
        op = max(0, min(100, int(round(float(100 if op_raw is None else op_raw)))))
        if rgba.size != (w, h):
            rgba = rgba.resize((w, h), Image.Resampling.LANCZOS)
        cx = x + w / 2.0
        cy = y + h / 2.0
        if abs(rot) >= 0.05:
            rgba = rgba.rotate(-rot, resample=Image.Resampling.BICUBIC, expand=True)
            left = int(round(cx - rgba.width / 2.0))
            top = int(round(cy - rgba.height / 2.0))
        else:
            left = int(round(x))
            top = int(round(y))
        bbox = rgba.getchannel('A').getbbox()
        if bbox is None:
            continue
        if bbox != (0, 0, rgba.width, rgba.height):
            rgba = rgba.crop(bbox)
            left += bbox[0]
            top += bbox[1]
        out_path = folder / f'overlay_{idx:03d}.png'
        rgba.save(out_path, format='PNG', compress_level=1)
        name = str(ov.get('name') or f'Overlay {idx + 1}').strip() or f'Overlay {idx + 1}'
        overlays_out.append({
            'id': str(ov.get('id') or f'ov_{idx}'),
            'name': name,
            'path': str(out_path),
            'left': int(left),
            'top': int(top),
            'width': int(rgba.width),
            'height': int(rgba.height),
            'opacity': op,
            'rotation': rot,
        })
    return overlays_out


def _source_psd_needs_inpaint_merge(psd_path: Path) -> bool:
    """Return True if source PSD has multiple inpaint/Inpainted layers or an 'Inpainted' layer that must be merged into a single 'inpaint' layer."""
    try:
        from psd_tools import PSDImage
        from psd_import import is_inpaint_layer_name, _is_image_layer
        psd = PSDImage.open(str(psd_path))
    except Exception:
        return False
    matches = [
        str(getattr(layer, 'name', '') or '').strip()
        for layer in psd.descendants()
        if not layer.is_group() and _is_image_layer(layer) and is_inpaint_layer_name(getattr(layer, 'name', ''))
    ]
    if len(matches) > 1:
        return True
    if any(name.casefold() == 'inpainted' for name in matches):
        return True
    return False


def _read_psd_header_size(psd_path: Path) -> tuple[int, int]:
    """Read (width, height) from a PSD/PSB 26-byte file header without parsing layers."""
    try:
        with Path(psd_path).open('rb') as f:
            hdr = f.read(26)
        if len(hdr) >= 22 and hdr[:4] == b'8BPS':
            h = int.from_bytes(hdr[14:18], 'big')
            w = int.from_bytes(hdr[18:22], 'big')
            if w > 0 and h > 0:
                return w, h
    except OSError:
        pass
    return 0, 0


def prepare_job(folder,image,page,include_text=True):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    src_psd_raw=str(getattr(page,'source_psd_path','') or '').strip()
    src_psd=Path(src_psd_raw) if src_psd_raw else None
    is_psd_roundtrip=bool(src_psd and src_psd.is_file() and src_psd.suffix.lower()=='.psd')

    if is_psd_roundtrip:
        staged_psd=folder/'source.psd'
        shutil.copy2(src_psd,staged_psd)
        raw_crop=getattr(page,'psd_crop_rect',None)
        psd_crop_rect=None
        if isinstance(raw_crop,(list,tuple)) and len(raw_crop)==4:
            try:
                cx1,cy1,cx2,cy2=[int(round(float(v))) for v in raw_crop]
                if cx2>cx1 and cy2>cy1 and (cx2-cx1)<=30000 and (cy2-cy1)<=30000:
                    psd_crop_rect=[cx1,cy1,cx2,cy2]
            except (TypeError,ValueError):
                psd_crop_rect=None
        src_psd_w,src_psd_h=_read_psd_header_size(src_psd)
        psd_crop_expands=bool(
            psd_crop_rect and (
                psd_crop_rect[0]<0 or psd_crop_rect[1]<0
                or (src_psd_w>0 and psd_crop_rect[2]>src_psd_w)
                or (src_psd_h>0 and psd_crop_rect[3]>src_psd_h)
            )
        )
        inpaint_replace_path=''
        clean_im=None
        needs_inpaint_merge=_source_psd_needs_inpaint_merge(src_psd)
        if _inpaint_was_modified(page) or psd_crop_expands or needs_inpaint_merge:
            clean_path_raw=str(getattr(page,'clean_path','') or '').strip()
            if clean_path_raw and Path(clean_path_raw).is_file():
                with Image.open(clean_path_raw) as cim:
                    clean_base=cim.convert('RGB')
            else:
                clean_base=None
                if needs_inpaint_merge:
                    try:
                        import psd_import as _pi
                        _, clean_base, _ = _pi._extract_images(_pi._open_psd(src_psd))
                    except Exception:
                        clean_base=None
                if clean_base is None:
                    clean_base=image.convert('RGB')
            clean_im=compose_page(clean_base,page.clean_patches) if page.clean_patches else clean_base
            upd_path=folder/'inpaint_updated.png'
            clean_im.convert('RGB').save(upd_path,compress_level=1)
            inpaint_replace_path=str(upd_path)
        raw_inp_name=str(getattr(page,'inpaint_layer_name','') or '').strip()
        norm_inp_name='inpaint' if (raw_inp_name.casefold() in ('inpaint','inpainted') or bool(inpaint_replace_path)) else raw_inp_name
        job={
            'background':'',
            'source_psd':str(staged_psd),
            'psd_crop_rect':psd_crop_rect,
            'inpaint_layer_name':norm_inp_name,
            'inpaint_replace_path':inpaint_replace_path,
            'doc_width':int(image.width),
            'doc_height':int(image.height),
            'is_tall':max(image.width,image.height)>TALL_IMAGE_THRESHOLD,
            'font':FONT_POSTSCRIPT,
            'patches':[],
            'overlays':[],
            'texts':[],
            'output':str(folder/'result.psd'),
            'report':str(folder/'report.json'),
            'cancel_file':str(folder/'cancel.flag'),
        }
    else:
        image.convert('RGB').save(folder/'background.png',compress_level=1)
        job={
            'background':str(folder/'background.png'),
            'source_psd':'',
            'psd_crop_rect':None,
            'inpaint_layer_name':'',
            'inpaint_replace_path':'',
            'doc_width':int(image.width),
            'doc_height':int(image.height),
            'is_tall':max(image.width,image.height)>TALL_IMAGE_THRESHOLD,
            'font':FONT_POSTSCRIPT,
            'patches':[],
            'overlays':[],
            'texts':[],
            'output':str(folder/'result.psd'),
            'report':str(folder/'report.json'),
            'cancel_file':str(folder/'cancel.flag'),
        }
        clean_im=None
        clean_path_raw=str(getattr(page,'clean_path','') or '').strip()
        has_clean_file=bool(clean_path_raw and Path(clean_path_raw).is_file())
        if page.clean_patches or has_clean_file:
            if has_clean_file:
                with Image.open(clean_path_raw) as cim:
                    clean_base=cim.convert('RGB')
            else:
                clean_base=image.convert('RGB')
            clean_im=compose_page(clean_base,page.clean_patches) if page.clean_patches else clean_base
            path=folder/'clean.png'
            clean_im.save(path,compress_level=1)
            job['patches'].append({'path':str(path),'left':0,'top':0,'name':'CLEAN'})

    job['overlays']=_prepare_overlay_jobs(folder,page)

    if include_text:
        work_im=None
        for index,b in enumerate(page.bubbles):
            if not (b.translation or '').strip():
                continue
            if isinstance(b.text_layer,dict) and b.text_layer.get('hidden'):
                continue
            if not is_current(b):
                if work_im is None:
                    if clean_im is None and is_psd_roundtrip:
                        clean_path_raw=str(getattr(page,'clean_path','') or '').strip()
                        if clean_path_raw and Path(clean_path_raw).is_file():
                            with Image.open(clean_path_raw) as cim:
                                clean_im=cim.convert('RGB')
                    work_im=clean_im if clean_im is not None else image
                layer=_sync_bubble_text_layer(image,work_im,clean_im,page,b)
            else:
                layer=b.text_layer
            validate_layer(layer)
            export_item=dict(layer,id=b.id,name=f'TEXT {index+1:03d} - {b.id}')
            box=export_item['box']
            export_item['center']=[(float(box[0])+float(box[2]))*0.5,(float(box[1])+float(box[3]))*0.5]
            try:
                from windows_text import compute_font_fallback_spans
                f_choice=export_item.get('font_choice') or FONT_NAME
                f_info=resolve_font(f_choice)
                inline_font_ranges=[]
                raw_cspans=export_item.get('color_spans')
                if isinstance(raw_cspans,list) and raw_cspans:
                    enriched_cspans=[]
                    for csp in raw_cspans:
                        if not isinstance(csp,dict):
                            continue
                        sp_copy=dict(csp)
                        sp_font=str(sp_copy.get('font') or '').strip()
                        if sp_font:
                            try:
                                sp_info=resolve_font(sp_font)
                                sp_copy['font_ps']=sp_info.postscript
                                sp_copy['font_path']=str(sp_info.path)
                                inline_font_ranges.append({
                                    'start':int(sp_copy.get('start',0)),
                                    'end':int(sp_copy.get('end',0)),
                                    'path':str(sp_info.path),
                                    'postscript':sp_info.postscript,
                                    'cmap':sp_info.cmap,
                                })
                            except Exception:
                                pass
                        enriched_cspans.append(sp_copy)
                    export_item['color_spans']=enriched_cspans
                fb_spans=compute_font_fallback_spans(
                    str(export_item.get('text') or ''),
                    primary_path=f_info.path,
                    primary_postscript=f_info.postscript,
                    primary_cmap=f_info.cmap,
                    inline_font_ranges=inline_font_ranges or None,
                )
                if fb_spans:
                    export_item['font_spans']=fb_spans
            except Exception:
                pass
            job['texts'].append(export_item)
    return job


def _publish_exclusive(source,destination):
    """Publish PSD across drives and non-NTFS (exFAT) volumes without ever overwriting."""
    try:
        os.link(source,destination)
    except OSError:
        try:
            with destination.open('xb') as dst,source.open('rb') as src:
                shutil.copyfileobj(src,dst,length=1024*1024)
        except BaseException:
            if not destination.exists():raise
            raise


def _publish_psd_file(source,destination):
    with source.open('rb') as stream:
        if stream.read(4)!=b'8BPS':raise RuntimeError('ผลลัพธ์ไม่ใช่ PSD')
    if destination.exists():raise FileExistsError(destination)
    try:
        with destination.open('xb') as dst,source.open('rb') as src:
            shutil.copyfileobj(src,dst,length=1024*1024)
    except FileExistsError:
        raise
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


def _export_psd_photoshop(image,page,destination,include_text=True,cancel=None):
    photoshop_progid()
    destination.parent.mkdir(parents=True,exist_ok=True)
    temp_root=_ascii_temp_root(destination.parent)
    with tempfile.TemporaryDirectory(prefix='manhwa-psd-',dir=temp_root) as temporary:
        folder=Path(temporary).resolve();job=prepare_job(folder,image,page,include_text)
        base_job=copy.deepcopy(job)
        for item in base_job['texts']:
            orig_font=item.get('font')
            if orig_font and orig_font!=FONT_POSTSCRIPT and isinstance(item.get('motion_blur'),dict) and item['motion_blur'].get('enabled'):
                item['defer_motion_blur']=True
            item['font']=FONT_POSTSCRIPT
            if item.get('rotation') and not item.get('bubble_quad'):
                b_ref=item['bubble_box']
                item['bubble_quad']=[[b_ref[0],b_ref[1]],[b_ref[2],b_ref[1]],[b_ref[2],b_ref[3]],[b_ref[0],b_ref[3]]]
        script=folder/'export.jsx'
        code=Path(__file__).with_name('text_layer_fx.jsx').read_text('utf-8')+'\n'+Path(__file__).with_suffix('.jsx').read_text(encoding='utf-8')
        script.write_text('\ufeffvar job = '+json.dumps(base_job,ensure_ascii=True)+';\n'+code,encoding='utf-8')
        run_script(script,cancel)
        if not Path(job['report']).is_file():raise RuntimeError('Photoshop ไม่ส่งรายงานผลกลับมา')
        report=json.loads(Path(job['report']).read_text(encoding='utf-8-sig'))
        if cancel is not None and cancel.is_set():raise InterruptedError('หยุดส่งออกแล้ว')
        if not report.get('ok'):raise RuntimeError(report.get('error','Photoshop ส่งออกไม่สำเร็จ'))
        font_warnings=_apply_custom_fonts(folder,job,cancel)
        if font_warnings:
            report.setdefault('warnings',[]).extend(font_warnings)
        _publish_psd_file(Path(job['output']),destination)
        report['backend']='photoshop'
        report['destination']=str(destination)
        return report


def _export_psd_photopea(image,page,destination,include_text=True,cancel=None,session=None):
    destination.parent.mkdir(parents=True,exist_ok=True)
    temp_root=_ascii_temp_root(destination.parent)
    is_tall=max(image.size)>TALL_IMAGE_THRESHOLD
    with tempfile.TemporaryDirectory(prefix='manhwa-psd-',dir=temp_root) as temporary:
        folder=Path(temporary).resolve()
        job=prepare_job(folder,image,page,include_text)
        if session is not None:
            report=session.export_job(job,cancel=cancel)
        else:
            with PhotopeaSession(
                timeout_ms=TALL_TIMEOUT_MS if is_tall else 120000,
                disable_webgl=is_tall,
            ) as own_session:
                report=own_session.export_job(job,cancel=cancel)
        if cancel is not None and cancel.is_set():
            raise InterruptedError('หยุดส่งออกแล้ว')
        _publish_psd_file(Path(job['output']),destination)
        report['backend']='photopea'
        report['destination']=str(destination)
        return report


def export_psd(image,page,destination,include_text=True,cancel=None,backend=None,session=None):
    destination=Path(destination)
    if destination.suffix.lower()!='.psd':raise ValueError('กรุณาใช้ชื่อไฟล์ .psd')
    if destination.exists():raise FileExistsError(destination)
    src_psd=str(getattr(page,'source_psd_path','') or '').strip()
    if src_psd and Path(src_psd).resolve()==destination.resolve():
        raise FileExistsError('ห้ามบันทึกทับไฟล์ .psd ต้นฉบับ กรุณาเลือกชื่อหรือโฟลเดอร์ปลายทางอื่น')
    w,h=image.size
    if max(w,h)>30000:
        raise ValueError(f'ภาพขนาด {w:,} × {h:,} px เกินเพดานมาตรฐานไฟล์ PSD (30,000 px ต่อด้าน) กรุณาแบ่งภาพก่อนส่งออก')
    if cancel is not None and cancel.is_set():raise InterruptedError('หยุดส่งออกแล้ว')
    engine=resolve_psd_backend(backend)
    if engine=='photoshop':
        return _export_psd_photoshop(image,page,destination,include_text=include_text,cancel=cancel)
    try:
        return _export_psd_photopea(image,page,destination,include_text=include_text,cancel=cancel,session=session)
    except Exception as photopea_exc:
        if isinstance(photopea_exc,(InterruptedError,FileExistsError,ValueError)) or (cancel is not None and cancel.is_set()):
            raise
        if max(w,h)>TALL_IMAGE_THRESHOLD:
            # Tall webtoon (>16,000 px) failed on Photopea -> automatic fallback to Photoshop Desktop if installed.
            ps_available=False
            try:
                photoshop_progid()
                ps_available=True
            except Exception:
                ps_available=False
            if ps_available:
                try:
                    rep=_export_psd_photoshop(image,page,destination,include_text=include_text,cancel=cancel)
                    rep.setdefault('warnings',[]).append(
                        f'Photopea ไม่สามารถส่งออกหน้ายาว ({w:,} × {h:,} px) ได้ จึงสลับใช้ Photoshop Desktop อัตโนมัติ'
                    )
                    rep['fallback_from']='photopea'
                    return rep
                except Exception as ps_exc:
                    raise RuntimeError(
                        f'ส่งออก PSD หน้ายาวขนาด {w:,} × {h:,} px ไม่สำเร็จทั้ง Photopea ({photopea_exc}) '
                        f'และ Photoshop Desktop ({ps_exc})'
                    ) from ps_exc
            raise RuntimeError(
                f'ส่งออก PSD หน้ายาวขนาด {w:,} × {h:,} px ผ่าน Photopea ไม่สำเร็จ '
                f'และไม่พบ Photoshop Desktop บนเครื่องสำหรับสลับใช้งานอัตโนมัติ: {photopea_exc}'
            ) from photopea_exc
        raise
