"""Export native editable PSDs via Photoshop COM (default) or Photopea (Playwright).

No hand-built TySh blocks or raster substitutes. When `backend='photopea'` is selected,
headless Chromium drives Photopea without launching Adobe Photoshop Desktop.
"""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from PIL import Image
from photopea_export import PhotopeaSession
from bubble_cleaner import compose_page
from text_layout import FONT_NAME, FONT_POSTSCRIPT, is_current, layout_text, resolve_font, validate_layer

COMPONENT_VERSION='4.0'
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
            'cx':(float(t['box'][0])+float(t['box'][2]))*0.5,
            'cy':(float(t['box'][1])+float(t['box'][3]))*0.5,
        } for t in custom],
    }
    jsx_code=r'''
function _slug(s) { return String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, ''); }
function _writeJson(path, obj) {
  var f = new File(path); f.encoding = 'UTF-8';
  f.open('w'); f.write(obj); f.close();
}
var _prev = null, _doc = null, _dialogs = app.displayDialogs;
var _before = app.documents.length;
var _warns = [], _ok = true, _err = '';
try {
  if (_before) _prev = app.activeDocument;
  app.displayDialogs = DialogModes.NO;
  _doc = app.open(new File(fontJob.psd));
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
      continue;
    }
    var lyr = _grp.artLayers.getByName(it.name);
    var hasRot = Math.abs(it.rot || 0) >= 0.05;
    if (hasRot) lyr.rotate(-it.rot, AnchorPosition.MIDDLECENTER);
    lyr.textItem.font = target;
    lyr.textItem.size = new UnitValue(it.size, 'px');
    if (hasRot) lyr.rotate(it.rot, AnchorPosition.MIDDLECENTER);
    var bnd = lyr.bounds;
    var curCx = (bnd[0].as('px') + bnd[2].as('px')) / 2.0;
    var curCy = (bnd[1].as('px') + bnd[3].as('px')) / 2.0;
    if (Math.abs(it.cx - curCx) >= 0.25 || Math.abs(it.cy - curCy) >= 0.25) {
      lyr.translate(new UnitValue(it.cx - curCx, 'px'), new UnitValue(it.cy - curCy, 'px'));
    }
  }
  var opts = new PhotoshopSaveOptions(); opts.layers = true;
  _doc.saveAs(new File(fontJob.psd), opts, false, Extension.LOWERCASE);
} catch (e) {
  _ok = false; _err = String(e);
} finally {
  if (_doc) _doc.close(SaveOptions.DONOTSAVECHANGES);
  if (_prev) app.activeDocument = _prev;
  app.displayDialogs = _dialogs;
  var esc = function(s) { return String(s).replace(/\\/g, '\\\\').replace(/"/g, '\\"').replace(/\r|\n/g, ' '); };
  var wjson = [];
  for (var wi = 0; wi < _warns.length; wi++) wjson.push('"' + esc(_warns[wi]) + '"');
  _writeJson(fontJob.report, '{"ok":' + (_ok ? 'true' : 'false') + ',"error":"' + esc(_err) + '","warnings":[' + wjson.join(',') + ']}');
}
'''
    script=Path(folder)/'apply_fonts.jsx'
    script.write_text('\ufeffvar fontJob = '+json.dumps(font_job,ensure_ascii=True)+';\n'+jsx_code,encoding='utf-8')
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
    layer=layout_text(
        work_im,
        bubble,
        bubble.translation,
        font_choice=chosen,
        original=image,
        cleaned=clean_im,
        custom_size=getattr(bubble,'custom_size',0),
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
    bubble.text_layer=layer
    return layer


def prepare_job(folder,image,page,include_text=True):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    src_psd_raw=str(getattr(page,'source_psd_path','') or '').strip()
    src_psd=Path(src_psd_raw) if src_psd_raw else None
    is_psd_roundtrip=bool(src_psd and src_psd.is_file() and src_psd.suffix.lower()=='.psd')

    if is_psd_roundtrip:
        staged_psd=folder/'source.psd'
        shutil.copy2(src_psd,staged_psd)
        clean_path_raw=str(getattr(page,'clean_path','') or '').strip()
        if clean_path_raw and Path(clean_path_raw).is_file():
            with Image.open(clean_path_raw) as cim:
                clean_base=cim.convert('RGB')
        else:
            clean_base=image.convert('RGB')
        inpaint_replace_path=''
        if page.clean_patches:
            clean_im=compose_page(clean_base,page.clean_patches)
            upd_path=folder/'inpaint_updated.png'
            clean_im.convert('RGB').save(upd_path,compress_level=1)
            inpaint_replace_path=str(upd_path)
        else:
            clean_im=clean_base
        job={
            'background':'',
            'source_psd':str(staged_psd),
            'inpaint_layer_name':str(getattr(page,'inpaint_layer_name','') or ''),
            'inpaint_replace_path':inpaint_replace_path,
            'font':FONT_POSTSCRIPT,
            'patches':[],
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
            'inpaint_layer_name':'',
            'inpaint_replace_path':'',
            'font':FONT_POSTSCRIPT,
            'patches':[],
            'texts':[],
            'output':str(folder/'result.psd'),
            'report':str(folder/'report.json'),
            'cancel_file':str(folder/'cancel.flag'),
        }
        clean_im=None
        if page.clean_patches:
            path=folder/'clean.png'
            clean_im=compose_page(image,page.clean_patches)
            clean_im.save(path,compress_level=1)
            job['patches'].append({'path':str(path),'left':0,'top':0,'name':'CLEAN'})

    if include_text:
        work_im=clean_im if clean_im is not None else image
        for index,b in enumerate(page.bubbles):
            if not (b.translation or '').strip():
                continue
            if isinstance(b.text_layer,dict) and b.text_layer.get('hidden'):
                continue
            if not is_current(b):
                layer=_sync_bubble_text_layer(image,work_im,clean_im,page,b)
            else:
                layer=b.text_layer
            validate_layer(layer)
            job['texts'].append(dict(layer,id=b.id,name=f'TEXT {index+1:03d} - {b.id}'))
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
    with tempfile.TemporaryDirectory(prefix='manhwa-psd-',dir=temp_root) as temporary:
        folder=Path(temporary).resolve()
        job=prepare_job(folder,image,page,include_text)
        if session is not None:
            report=session.export_job(job,cancel=cancel)
        else:
            with PhotopeaSession() as own_session:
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
    if max(image.size)>30000:raise ValueError('PSD รองรับด้านละไม่เกิน 30,000 px กรุณาแบ่งหน้ายาวก่อนส่งออก')
    if cancel is not None and cancel.is_set():raise InterruptedError('หยุดส่งออกแล้ว')
    engine=resolve_psd_backend(backend)
    if engine=='photoshop':
        return _export_psd_photoshop(image,page,destination,include_text=include_text,cancel=cancel)
    return _export_psd_photopea(image,page,destination,include_text=include_text,cancel=cancel,session=session)
