'use strict';
const $=id=>document.getElementById(id), el=(tag,txt)=>Object.assign(document.createElement(tag),{textContent:txt??''});
const btn=(text,fn)=>{let b=el('button',text);b.onclick=()=>run(fn);return b};
let key='',pages=[],fonts=[],availableFonts=[],fontPresets={},presetsVersion=0,presetsLoadPromise=null,selectedPreset=localStorage.getItem('studio-preset')||'',n=0,id='',view='original',zoom=1,move=false,typeMode=false,typeEditor=null,drawFrame=false,maskEdit=false,maskFreehand=false,maskPreviewOn=false,hasMaskPreview=false,prevView='clean',prevMove=false,compareOriginal=false,origImgKey='',origVersion=0,cropMode=false,cropRect=null,cropRafId=0,cropBarFrame=0,brushMode=false,brushBarFrame=0,eraserMode=false,eraserBarFrame=0,erase=false,revision=0,busy=false,jsonPath='';
const FREEHAND_MASK_ID='__freehand__';
const selectedIds=new Set();
let altDupHeld=false;
let ocrLang=sessionStorage.getItem('studio-ocr-lang')||'ko+en';
let ocrEngine=sessionStorage.getItem('studio-ocr-engine')||'rapid';
const FRAME_OPTIONS=[
 ['normal','normal — ปกติ (คำพูดทั่วไป)'],
 ['shout','shout — ตะโกน / แอ็กชัน'],
 ['thought','thought — ความคิดในใจ'],
 ['system','system — หน้าต่างระบบ'],
 ['narration','narration — กล่องบรรยาย'],
 ['floating','floating — คำลอย'],
 ['sfx','sfx — เสียงประกอบ (SFX)'],
 ['happy','happy — ดีใจ / สดใส'],
 ['phone','phone — โทรศัพท์ / แชต'],
 ['terrible','terrible — น่ากลัว / กดดัน / สยองขวัญ']
];
const FRAME_SHORT={normal:'normal · ปกติ',shout:'shout · ตะโกน',thought:'thought · ความคิด',system:'system · ระบบ',narration:'narration · บรรยาย',floating:'floating · คำลอย',sfx:'sfx · เสียงประกอบ',happy:'happy · สดใส',phone:'phone · แชต',terrible:'terrible · กดดัน'};
const page=()=>pages[n], bubble=()=>page()?.bubbles.find(b=>b.id===id), layer=()=>bubble()?.text_layer||{};
const activeMaskBid=()=>maskFreehand?FREEHAND_MASK_ID:id;
const hasMaskTarget=()=>maskFreehand||!!bubble();
function pruneSelection(){
 const p=page();
 const valid=new Set((p?.bubbles||[]).map(b=>b.id));
 for(const sid of [...selectedIds]){if(!valid.has(sid))selectedIds.delete(sid)}
 if(id&&!valid.has(id))id='';
 if(id&&!selectedIds.has(id))selectedIds.add(id);
 if(!id&&selectedIds.size){id=[...selectedIds][selectedIds.size-1]}
}
function setSingleSelection(bid){
 selectedIds.clear();
 id=bid||'';
 if(id)selectedIds.add(id);
}
function isBubbleSelected(bid){
 if(!bid)return false;
 return selectedIds.has(bid)||bid===id;
}
function getSelectedIds(){
 pruneSelection();
 return [...selectedIds];
}
function getSelectedBubbles(){
 const p=page();if(!p)return [];
 pruneSelection();
 return p.bubbles.filter(b=>selectedIds.has(b.id));
}
const bubbleIndex=b=>(page()?.bubbles||[]).findIndex(x=>x.id===b?.id);
const bubbleCode=b=>{let i=bubbleIndex(b);return i>=0?'B'+String(i+1).padStart(2,'0'):(b?.id||'')};
const rgb=color=>'#'+(color||[0,0,0]).map(x=>Number(x).toString(16).padStart(2,'0')).join('');
const triplet=s=>[1,3,5].map(i=>parseInt(s.slice(i,i+2),16));
const STATUS_AUTO_HIDE_MS=6000;
let noticeTimer=0, noticeFadeTimer=0, noticeSeq=0;
function inferNoticeState(txt){
 const s=String(txt||'').trim();
 if(!s)return 'success';
 if(/ไม่สำเร็จ|ไม่พบ|ผิดพลาด|ล้มเหลว|ไม่สามารถ|error|failed|http\s+\d|กรุณา|เลือกกรอบก่อน|เปิดโปรเจกต์ก่อน|เปิดภาพก่อน|ยืนยันการอ่าน|อย่างน้อย|ไม่มีรายการ|ไม่มีประวัติ/i.test(s))return 'error';
 if(/^กำลัง|…$|\.\.\.$|กำลังดาวน์โหลด|กำลังประมวลผล|กำลังโหลด/i.test(s))return 'loading';
 return 'success';
}
function clearLoadingNotice(expectedSeq=0){
 const box=$('notice');
 if(!box||box.dataset.status!=='loading')return;
 if(expectedSeq&&Number(box.dataset.seq||0)!==expectedSeq)return;
 info('');
}
function info(txt,revealPath='',state='auto'){
 clearTimeout(noticeTimer);noticeTimer=0;
 clearTimeout(noticeFadeTimer);noticeFadeTimer=0;
 let box=$('notice');
 if(!box)return 0;
 const mySeq=++noticeSeq;
 box.dataset.seq=String(mySeq);
 box.replaceChildren();
 box.classList.remove('notice-loading','notice-success','notice-error','notice-fade-out','notice-visible','notice-hidden');
 if(!txt){
  delete box.dataset.status;
  delete box.dataset.autoHideMs;
  box.classList.add('notice-hidden');
  box.style.display='none';
  box.style.animation='none';
  return mySeq;
 }
 box.style.display='';
 box.style.animation='';
 const resolved=(state==='loading'||state==='success'||state==='error')?state:inferNoticeState(txt);
 let dot=el('i');dot.className='notice-dot';dot.setAttribute('aria-hidden','true');
 let s=el('span',txt);s.title=txt;
 box.append(dot,s);
 if(revealPath){
  let openBtn=btn('📂 เปิดโฟลเดอร์',()=>api('reveal',{path:revealPath}));
  openBtn.className='mini btn-reveal';
  let xBtn=btn('×',()=>info(''));xBtn.className='toast-close';xBtn.title='ปิดแจ้งเตือน';
  box.append(openBtn,xBtn);
 }
 box.classList.add('notice-'+resolved,'notice-visible');
 box.dataset.status=resolved;
 if(resolved==='loading'){
  delete box.dataset.autoHideMs;
 }else{
  box.dataset.autoHideMs=String(STATUS_AUTO_HIDE_MS);
  noticeTimer=setTimeout(()=>{
   noticeTimer=0;
   if(Number(box.dataset.seq||0)!==mySeq)return;
   box.classList.add('notice-fade-out');
   noticeFadeTimer=setTimeout(()=>{
    noticeFadeTimer=0;
    if(Number(box.dataset.seq||0)===mySeq&&box.classList.contains('notice-fade-out'))info('');
   },280);
  },STATUS_AUTO_HIDE_MS);
 }
 return mySeq;
}
function withTimeout(promise,ms,timeoutMsg='คำสั่งหมดเวลา กรุณาลองอีกครั้ง'){
 if(!ms||ms<=0)return Promise.resolve(promise);
 let tid=0;
 return Promise.race([
  Promise.resolve(promise),
  new Promise((_,reject)=>{tid=setTimeout(()=>reject(new Error(timeoutMsg)),ms)})
 ]).finally(()=>{if(tid)clearTimeout(tid)});
}
async function run(fn){try{await fn()}catch(e){if(e&&e.code==='MISSING_GEMINI_KEY'){clearLoadingNotice();openMissingGeminiKeyModal(e.message);return}info(e?.message||'เกิดข้อผิดพลาด','','error')}}
async function api(path,data,extraOpts={}){
 const reqMethod=extraOpts?.method||(data===undefined?'GET':'POST');
 let opts=reqMethod==='GET'?{}:{method:reqMethod,headers:{'x-studio':'editor'}};
 if(data!==undefined && data!==null){
  if(data instanceof FormData){opts.body=data}
  else{opts.body=JSON.stringify(data);opts.headers['Content-Type']='application/json'}
 }
 let ctrl=null, tid=0;
 const timeoutMs=Number(extraOpts?.timeoutMs||0);
 if(extraOpts?.signal){
  opts.signal=extraOpts.signal;
 }else if(timeoutMs>0&&typeof AbortController!=='undefined'){
  ctrl=new AbortController();
  opts.signal=ctrl.signal;
  tid=setTimeout(()=>ctrl.abort(),timeoutMs);
 }
 try{
  let r=await fetch('/api/'+path,opts);
  if(!r.ok){let t=await r.text(),code='';try{let j=JSON.parse(t);code=j.code||'';t=j.line?`บรรทัด ${j.line}: ${j.detail}`:(j.detail||t)}catch{}let err=new Error(t);if(code)err.code=code;throw err}
  return r.json();
 }catch(err){
  if(ctrl&&err&&err.name==='AbortError')throw new Error('เซิร์ฟเวอร์ตอบสนองช้าเกินกำหนด ('+Math.round(timeoutMs/1000)+'s)');
  throw err;
 }finally{
  if(tid)clearTimeout(tid);
 }
}
function modal(title,wide=false){$('dialog').classList.toggle('wide-dialog',!!wide);$('modal').replaceChildren(el('h2',title));if(!$('dialog').open)$('dialog').showModal();return $('modal')}
$('close').onclick=()=>$('dialog').close();
let pending=null, pendingBatch=null, timer, chain=Promise.resolve(), typeCommitChain=Promise.resolve(), editSeq=0, sliderDragging=false;
function queueEdit(values){
 if(!bubble())return;
 editSeq++;
 if(pendingBatch){const prevB=pendingBatch;pendingBatch=null;chain=chain.catch(()=>{}).then(()=>api(prevB.key+'/page/'+prevB.n+'/batch_edit',{items:prevB.items}))}
 if(!pending)pending={key,n,id,data:{},seq:editSeq};
 pending.seq=editSeq;
 Object.assign(pending.data,values);clearTimeout(timer);timer=setTimeout(()=>run(flush),320)
}
function queueBatchEdit(items){
 if(!items||!items.length||!key)return;
 editSeq++;
 if(pending){const prevP=pending;pending=null;chain=chain.catch(()=>{}).then(()=>api(prevP.key+'/page/'+prevP.n+'/edit',{...prevP.data,id:prevP.id}))}
 if(!pendingBatch||pendingBatch.key!==key||pendingBatch.n!==n){
  pendingBatch={key,n,map:new Map(),seq:editSeq};
 }
 pendingBatch.seq=editSeq;
 for(const item of items){
  if(!item||!item.id)continue;
  const cur=pendingBatch.map.get(item.id)||{id:item.id};
  Object.assign(cur,item);
  pendingBatch.map.set(item.id,cur);
 }
 clearTimeout(timer);timer=setTimeout(()=>run(flush),220);
}
function reconcileEditedPageInPlace(pageIdx,nextPage,editedIds){
 const prevPage=pages[pageIdx];
 normalizePageBubbleCoords(nextPage);
 pages[pageIdx]=nextPage;
 pruneSelection();
 if(n!==pageIdx)return;
 const ov=$('overlay'), layersHost=$('layers');
 const prevBubbles=prevPage?.bubbles||[], nextBubbles=nextPage?.bubbles||[];
 const sameOverlayOrder=!!(ov&&ov.children.length===nextBubbles.length&&prevBubbles.length===nextBubbles.length&&nextBubbles.every((b,i)=>ov.children[i]?.dataset?.id===b.id));
 if(!sameOverlayOrder){
  sidebar();draw();syncTextBarValues();
  return;
 }
 const sameSidebarOrder=!!(layersHost&&layersHost.children.length===nextBubbles.length);
 const idSet=new Set(editedIds||[]);
 if(!idSet.size){
  syncTextBarValues();
  return;
 }
 let allUpdated=true;
 for(let i=0;i<nextBubbles.length;i++){
  const b=nextBubbles[i];
  if(!idSet.has(b.id))continue;
  const node=ov.children[i];
  if(!node||node.dataset.id!==b.id){allUpdated=false;break}
  applyLiveBubbleNodeStyle(node,b);
  if(sameSidebarOrder)updateSidebarBubbleRow(b,i);
 }
 if(!allUpdated){
  sidebar();draw();syncTextBarValues();
  return;
 }
 if(!sameSidebarOrder)sidebar();
 updateCoordInfo();
 syncTextBarValues();
}
async function flush(){
 clearTimeout(timer);
 await typeCommitChain.catch(()=>{});
 await brushWriteChain.catch(()=>{});
 if(pendingBatch){
  const pb=pendingBatch;pendingBatch=null;
  const items=[...pb.map.values()];
  const editedIds=items.map(it=>it.id);
  chain=chain.catch(()=>{}).then(async()=>{
   const res=await api(pb.key+'/page/'+pb.n+'/batch_edit',{items});
   if(key===pb.key && !pending && !pendingBatch && !drag && !sliderDragging && pb.seq===editSeq){
    reconcileEditedPageInPlace(pb.n,res.page,editedIds);
   }
  });
 }
 if(pending){
  const p=pending;pending=null;
  chain=chain.catch(()=>{}).then(async()=>{
   const res=await api(p.key+'/page/'+p.n+'/edit',{...p.data,id:p.id});
   if(key===p.key){
    if(res.presets){presetsVersion++;fontPresets=clonePresetsMap(res.presets);syncFontOptions()}
    for(const [idx,pg] of Object.entries(res.following_pages||{}))pages[idx]=pg
   }
   if(key===p.key && !pending && !pendingBatch && !drag && !sliderDragging && p.seq===editSeq){
    const editedIds=[p.id];
    if('font_choice' in p.data||'frame_type' in p.data){
     // Font cascade may update subsequent bubbles of the same frame_type on this page.
     const nextBubbles=res.page?.bubbles||[];
     for(let i=0;i<nextBubbles.length;i++)editedIds.push(nextBubbles[i].id);
    }
    reconcileEditedPageInPlace(p.n,res.page,editedIds);
   }
  })
 }
 await chain
}
function statusOf(b){
 if((b.score??1)<0.9)return {cls:'st-low',label:'OCR '+Math.round((b.score||0)*100)+'%',pill:'OCR '+Math.round((b.score||0)*100)+'%'};
 if(!(b.translation||'').trim())return {cls:'st-untranslated',label:'รอแปล',pill:'รอแปล'};
 return {cls:'st-ready',label:'แปลแล้ว',pill:'OK'};
}
const FONT_NAME_ALIASES={
 mnkrasip:'MN KRASIP',mnkrasipregular:'MN KRASIP',mnkrasipbold:'MN KRASIP',krasip:'MN KRASIP',
 thsarabunnewbold:'TH Sarabun New Bold',thsarabunnew:'TH Sarabun New Bold',
 fcmuffin:'FC Muffin',fcmuffinregular:'FC Muffin',fcmuffinbold:'FC Muffin',
 itim:'Itim',itimregular:'Itim',
 tfmaniwika:'TF MANIWIKA',tfmanawika:'TF MANIWIKA',
 jstoomtam:'JS Toomtam',edmuzazhi:'EDMuzazhi',
 tflanna:'TF LANNA',tflannabold:'TF LANNA',
 tfphetai:'TF PHETAI',tfphethai:'TF PHETAI',tfphethaibold:'TF PHETAI',
 tfphethaiitalic:'TF Phethai Italic',tfphetaiitalic:'TF Phethai Italic',
 iannnnntiger:'iannnnn-TIGER','2005iannnnntiger':'iannnnn-TIGER',
 layijitamaitine1:'Layiji TaMaiTine1',layijitamaitine:'Layiji TaMaiTine1',tamaitine1:'Layiji TaMaiTine1',
 layijijarakefadhang:'Layiji JaRaKeFadHang',jarakefadhang:'Layiji JaRaKeFadHang',
 thbaijambold:'TH Baijam Bold',thbaijam:'TH Baijam Bold',baijambold:'TH Baijam Bold',
 irisupcbold:'IrisUPC Bold',irisupc:'IrisUPC Bold',upcib:'IrisUPC Bold'
};
function fontSlug(value){
 return String(value??'').trim().replace(/\.(ttf|otf)$/i,'').toLowerCase().replace(/[^a-z0-9]+/g,'');
}
function cloneProfileFonts(mapping){
 const out={};
 if(mapping&&typeof mapping==='object'){
  for(const [k,v] of Object.entries(mapping))out[k]=v==null?'':String(v);
 }
 return out;
}
function cloneProfileRecord(profileId,mapping){
 return {id:String(profileId||''),fonts:cloneProfileFonts(mapping)};
}
function clonePresetsMap(raw){
 const out={};
 if(raw&&typeof raw==='object'){
  for(const [pid,mapping] of Object.entries(raw)){
   if(mapping&&typeof mapping==='object')out[pid]=cloneProfileFonts(mapping);
  }
 }
 return out;
}
function resolveFontOption(rawName,optionList){
 const trimmed=String(rawName??'').trim();
 if(!trimmed)return {value:'',missing:false};
 const list=Array.isArray(optionList)?optionList:[];
 if(list.includes(trimmed))return {value:trimmed,missing:false};
 const lower=trimmed.toLowerCase();
 const ci=list.find(x=>String(x).trim().toLowerCase()===lower);
 if(ci)return {value:ci,missing:false};
 const slug=fontSlug(trimmed);
 if(slug){
  const alias=FONT_NAME_ALIASES[slug];
  if(alias){
   const aliasMatch=list.find(x=>x===alias||String(x).trim().toLowerCase()===alias.toLowerCase());
   if(aliasMatch)return {value:aliasMatch,missing:false};
  }
  const slugMatch=list.find(x=>fontSlug(x)===slug);
  if(slugMatch)return {value:slugMatch,missing:false};
 }
 return {value:trimmed,missing:true};
}
function fillFontSelect(node,fontList,savedValue,fallbackValue=''){
 const list=Array.isArray(fontList)?[...fontList]:[];
 const opts=list.map(x=>new Option(x,x));
 let resolved=resolveFontOption(savedValue,list);
 if(!resolved.value&&fallbackValue)resolved=resolveFontOption(fallbackValue,list);
 if(resolved.value&&resolved.missing){
  const tempOpt=new Option(resolved.value+' (ฟอนต์เดิมในโปรไฟล์)',resolved.value);
  tempOpt.dataset.preservedFont='1';
  opts.push(tempOpt);
 }
 node.replaceChildren(...opts);
 if(resolved.value)node.value=resolved.value;
 return resolved.value;
}
function fillGroupedFontSelect(node,fontList,savedValue,activeProfileId,presetsMap){
 const list=Array.isArray(fontList)?[...fontList]:[];
 const presets=(presetsMap&&typeof presetsMap==='object')?presetsMap:{};
 const profileIds=Object.keys(presets);
 const activeId=(activeProfileId&&Object.prototype.hasOwnProperty.call(presets,activeProfileId))
  ?activeProfileId
  :(profileIds[0]||'');
 const frameKeys=FRAME_OPTIONS.map(x=>x[0]);
 const collectProfileFonts=pid=>{
  const mapping=presets[pid];
  if(!mapping||typeof mapping!=='object')return [];
  const seen=new Set(), out=[];
  const keys=[...frameKeys,...Object.keys(mapping).filter(k=>!frameKeys.includes(k))];
  for(const k of keys){
   const raw=mapping[k];
   if(!raw)continue;
   const r=resolveFontOption(raw,list);
   if(r.value&&!r.missing&&!seen.has(r.value)){
    seen.add(r.value);
    out.push(r.value);
   }
  }
  return out;
 };
 const activeFontSet=new Set();
 const nodes=[];
 if(activeId){
  const activeFonts=collectProfileFonts(activeId);
  if(activeFonts.length){
   const grp=document.createElement('optgroup');
   grp.label='★ '+activeId+' (ใช้อยู่)';
   grp.dataset.profileGroup=activeId;
   grp.dataset.activeProfile='1';
   for(const f of activeFonts){grp.append(new Option(f,f));activeFontSet.add(f)}
   nodes.push(grp);
  }
 }
 const seenOther=new Set(), otherFonts=[];
 for(const f of list){
  if(!activeFontSet.has(f)&&!seenOther.has(f)){
   seenOther.add(f);
   otherFonts.push(f);
  }
 }
 let resolved=resolveFontOption(savedValue,list);
 if(!resolved.value&&list.length)resolved=resolveFontOption(list[0],list);
 const hasMissing=Boolean(resolved.value&&resolved.missing);
 if(otherFonts.length||hasMissing){
  if(nodes.length){
   const grp=document.createElement('optgroup');
   grp.label='ฟอนต์อื่นๆ';
   grp.dataset.otherGroup='1';
   for(const f of otherFonts)grp.append(new Option(f,f));
   if(hasMissing){
    const tempOpt=new Option(resolved.value+' (ฟอนต์เดิมในโปรไฟล์)',resolved.value);
    tempOpt.dataset.preservedFont='1';
    grp.append(tempOpt);
   }
   nodes.push(grp);
  }else{
   for(const f of otherFonts)nodes.push(new Option(f,f));
   if(hasMissing){
    const tempOpt=new Option(resolved.value+' (ฟอนต์เดิมในโปรไฟล์)',resolved.value);
    tempOpt.dataset.preservedFont='1';
    nodes.push(tempOpt);
   }
  }
 }
 node.replaceChildren(...nodes);
 if(resolved.value)node.value=resolved.value;
 return resolved.value;
}
function setFontSelectValue(node,savedValue){
 if(!node)return '';
 const optionValues=Array.from(node.options).filter(o=>!o.dataset.preservedFont).map(o=>o.value);
 const list=optionValues.length?optionValues:[...availableFonts];
 const resolved=resolveFontOption(savedValue,list);
 if(!resolved.value)return '';
 for(const o of Array.from(node.options)){
  if(o.dataset.preservedFont&&o.value!==resolved.value){
   const parent=o.parentElement;
   o.remove();
   if(parent&&parent.tagName==='OPTGROUP'&&parent.dataset.otherGroup&&!parent.children.length)parent.remove();
  }
 }
 if(resolved.missing&&!Array.from(node.options).some(o=>o.value===resolved.value)){
  const tempOpt=new Option(resolved.value+' (ฟอนต์เดิมในโปรไฟล์)',resolved.value);
  tempOpt.dataset.preservedFont='1';
  let target=node.querySelector('optgroup[data-other-group="1"]');
  if(!target&&node.querySelector('optgroup')){
   target=document.createElement('optgroup');
   target.label='ฟอนต์อื่นๆ';
   target.dataset.otherGroup='1';
   node.append(target);
  }
  (target||node).append(tempOpt);
 }
 if(node.value!==resolved.value)node.value=resolved.value;
 return resolved.value;
}
async function loadPresets(force=false){
 if(presetsLoadPromise&&!force)return presetsLoadPromise;
 const reqVer=++presetsVersion;
 const task=(async()=>{
  try{
   const res=await api('font-presets');
   if(reqVer!==presetsVersion)return;
   fontPresets=clonePresetsMap(res.presets||{});
   if(Array.isArray(res.fonts)&&res.fonts.length){
    availableFonts=[...res.fonts];
    fonts=[...res.fonts];
    syncFontOptions();
   }
   renderPresets();
  }catch{}
  finally{
   if(presetsLoadPromise===task)presetsLoadPromise=null;
  }
 })();
 presetsLoadPromise=task;
 return task;
}
function renderPresets(){
 let sel=$('presetSelect');if(!sel)return;
 const names=Object.keys(fontPresets);
 sel.replaceChildren(...names.map(x=>new Option(x,x)));
 if(names.length){
  if(!selectedPreset||!Object.prototype.hasOwnProperty.call(fontPresets,selectedPreset))selectedPreset=names[0];
  sel.value=selectedPreset;
  localStorage.setItem('studio-preset',selectedPreset);
 }
 syncFontOptions();
}
$('presetSelect').onchange=()=>run(async()=>{
 const nextPreset=$('presetSelect').value;
 if(!nextPreset||!Object.prototype.hasOwnProperty.call(fontPresets,nextPreset))return;
 selectedPreset=nextPreset;
 localStorage.setItem('studio-preset',selectedPreset);
 syncFontOptions();
 if(key){
  const res=await api(key+'/font-preset',{preset:selectedPreset});
  if(res?.note)info(res.note)
 }
});
function isTextTransform(b){
 return !maskEdit && (view==='thai'||compareOriginal) && !!(b&&b.translation&&b.translation.trim())
}
function bubbleRotation(b){
 if(!b)return 0;
 const l=b.text_layer||{};
 if(isTextTransform(b)&&typeof l.rotation==='number'&&Number.isFinite(l.rotation))return l.rotation;
 if(typeof b.custom_rotation==='number'&&Number.isFinite(b.custom_rotation))return b.custom_rotation;
 if(typeof l.rotation==='number'&&Number.isFinite(l.rotation))return l.rotation;
 return 0;
}
function setBubbleRotationLocal(b,rot){
 if(!b)return;
 const v=Number.isFinite(Number(rot))?Number(rot):0;
 b.custom_rotation=v;
 if(b.text_layer&&Object.keys(b.text_layer).length){
  b.text_layer.rotation=v;
  b.text_layer.custom_rotation=v;
 }
}
function ocrLowConfTooltip(b){
 const raw=typeof b?.ocr_conf==='number'&&Number.isFinite(b.ocr_conf)?b.ocr_conf:(Number(b?.score)||0);
 const pct=Math.round(Math.max(0,Math.min(1,raw))*100);
 return `OCR ความมั่นใจต่ำ (${pct}%) — แนะนำตรวจคำ`;
}
async function project(k,title){
 cancelEyedropper();
 exitGradDragPicker(false);
 if(gradModalOpen)closeGradModal(false);
 if(strokeModalOpen)closeStrokeModal(false);
 if(outerGlowModalOpen)closeOuterGlowModal(false);
 if(colorOverlayModalOpen)closeColorOverlayModal(false);
 if(motionBlurModalOpen)closeMotionBlurModal(false);
 exitInlineSelectMode();clearTextSelection();
 if(typeMode||typeEditor)await exitTypeMode(true,true);
 await flush();
 if(maskEdit)await cancelMaskEdit(true);
 if(cropMode)cancelCropMode(true);
 if(brushMode){await brushWriteChain.catch(()=>{});exitBrushMode(false,true)}
 if(eraserMode){await brushWriteChain.catch(()=>{});exitEraserMode(false,true)}
 let st=await api(k+'/state');key=k;localStorage.setItem('studio-project',k);pages=st.pages;clearArtPatches();
 if(Array.isArray(pages))pages.forEach(normalizePageBubbleCoords);
 if(Array.isArray(st.fonts)&&st.fonts.length){availableFonts=[...st.fonts];fonts=[...st.fonts]}
 jsonPath=st.json_path||'';
 if(!Object.keys(fontPresets).length||!availableFonts.length)await loadPresets();
 syncFontOptions();
 if(st.font_preset&&Object.prototype.hasOwnProperty.call(fontPresets,st.font_preset)){
  selectedPreset=st.font_preset;
  localStorage.setItem('studio-preset',selectedPreset);
  renderPresets();
 }
 $('projectName').textContent=title;n=0;selectedOverlayId='';hideOverlayBar();setSingleSelection(page()?.bubbles[0]?.id||'');drawFrame=false;maskEdit=false;maskFreehand=false;compareOriginal=false;origImgKey='';abortStaleImageFetches();clearBitmapCache();
 if(pages.some(p=>p.source_psd))view='thai';
 fit();refresh();centerViewport(false);
 syncSmartGuidesBounds();
 schedulePageVisualCentersPrecompute(n,0);
}
let isDesktopRuntime=null;
async function uploadPsdFileList(fileList,isFolder=false){
 const all=Array.from(fileList||[]);
 const psdOnly=all.filter(f=>/\.psd$/i.test(f.name||''));
 if(!psdOnly.length){
  info(isFolder?'ไม่พบไฟล์ .psd ในโฟลเดอร์ที่เลือก':'กรุณาเลือกไฟล์นามสกุล .psd','','error');
  return;
 }
 psdOnly.sort((a,b)=>String(a.name||'').localeCompare(String(b.name||''),undefined,{numeric:true,sensitivity:'base'}));
 await flush();
 const form=new FormData();
 for(const f of psdOnly)form.append('files',f);
 const title=psdOnly.length===1?psdOnly[0].name:(psdOnly.length+' หน้า PSD');
 const loadSeq=info('กำลังเปิดไฟล์ .psd ('+psdOnly.length+' หน้า)…','','loading');
 try{
  const k=await api('projects',form);
  if($('dialog').open)$('dialog').close();
  await project(k,title);
  info('เปิดไฟล์ PSD แล้ว ('+psdOnly.length+' หน้า) · กด Tab เทียบภาพต้นฉบับได้ทันที','','success');
 }catch(e){
  info(e?.message||'เปิดไฟล์ PSD ไม่สำเร็จ','','error');
  throw e;
 }finally{
  clearLoadingNotice(loadSeq);
 }
}
async function openPsdFiles(){
 if(isDesktopRuntime===false){
  if($('dialog').open)$('dialog').close();
  $('psdFiles')?.click();
  return;
 }
 await flush();
 const loadSeq=info('กำลังเปิดไฟล์ .psd…','','loading');
 try{
  const res=await api('open-psd',{allow_browser_fallback:true});
  if(res&&res.use_browser_picker){
   isDesktopRuntime=false;
   clearLoadingNotice(loadSeq);
   if($('dialog').open)$('dialog').close();
   $('psdFiles')?.click();
   return;
  }
  if(res&&!res.cancelled){
   if($('dialog').open)$('dialog').close();
   await project(res.key,res.name);
   info('เปิดไฟล์ PSD แล้ว ('+res.count+' หน้า) · กด Tab เทียบภาพต้นฉบับได้ทันที',res.paths?.[0]||'','success');
  }else{clearLoadingNotice(loadSeq)}
 }catch(e){
  info(e?.message||'เปิดไฟล์ PSD ไม่สำเร็จ','','error');
  throw e;
 }finally{
  clearLoadingNotice(loadSeq);
 }
}
async function openPsdFolder(){
 if(isDesktopRuntime===false){
  if($('dialog').open)$('dialog').close();
  $('psdFolder')?.click();
  return;
 }
 await flush();
 const loadSeq=info('กำลังเปิดโฟลเดอร์ .psd…','','loading');
 try{
  const res=await api('open-psd-folder',{allow_browser_fallback:true});
  if(res&&res.use_browser_picker){
   isDesktopRuntime=false;
   clearLoadingNotice(loadSeq);
   if($('dialog').open)$('dialog').close();
   $('psdFolder')?.click();
   return;
  }
  if(res&&!res.cancelled){
   if($('dialog').open)$('dialog').close();
   await project(res.key,res.name);
   info('เปิดโฟลเดอร์ PSD แล้ว ('+res.count+' หน้า) · กด Tab เทียบภาพต้นฉบับได้ทันที',res.folder||'','success');
  }else{clearLoadingNotice(loadSeq)}
 }catch(e){
  info(e?.message||'เปิดโฟลเดอร์ PSD ไม่สำเร็จ','','error');
  throw e;
 }finally{
  clearLoadingNotice(loadSeq);
 }
}
async function projectList(){
 let m=modal('เปิดโปรเจกต์');
 let openPsdBtn=btn('🎨 เปิดไฟล์ .psd (เดี่ยว / หลายหน้า)',openPsdFiles);
 openPsdBtn.className='primary';
 let openPsdFolderBtn=btn('📁 เปิดโฟลเดอร์ .psd',openPsdFolder);
 let openJsonBtn=btn('📂 เปิดไฟล์โปรเจกต์ .json',async()=>{
  const res=await api('open-json',{});
  if(res&&!res.cancelled){$('dialog').close();await project(res.key,res.name);info('เปิดโปรเจกต์ JSON แล้ว: '+res.path,res.path)}
 });
 m.append(openPsdBtn,openPsdFolderBtn,openJsonBtn,btn('นำเข้าภาพ / .psd / .mtp / .json',()=>{$('dialog').close();$('files').click()}));
 for(const [k,title] of await api('projects'))m.append(btn(title,async()=>{$('dialog').close();await project(k,title)}))
}
async function saveProjectJson(saveAs=false){
 if(!key){info('เปิดโปรเจกต์ก่อนบันทึก JSON','','error');return}
 const loadSeq=info(saveAs?'กำลังเปิดหน้าต่างบันทึกโปรเจกต์…':'กำลังบันทึกโปรเจกต์…','','loading');
 try{
  if(typeEditor&&!typeEditor.committing)await closeTypeEditor(true);
  if(pending||pendingBatch)await flush();
  const res=await api(key+'/save-json',{save_as:!!saveAs},{timeoutMs:saveAs?0:30000});
  if(!res||res.cancelled){clearLoadingNotice(loadSeq);return}
  jsonPath=res.path||'';
  info(res.note,res.path,'success');
 }catch(e){
  info(e?.message||'บันทึกโปรเจกต์ไม่สำเร็จ','','error');
  throw e;
 }finally{
  clearLoadingNotice(loadSeq);
 }
}
$('open').onclick=()=>run(projectList);$('create').onclick=$('pick').onclick=()=>$('files').click();
$('psdFiles')?.addEventListener('change',()=>run(async()=>{
 const el=$('psdFiles');
 if(!el||!el.files.length)return;
 try{await uploadPsdFileList(el.files,false)}finally{el.value=''}
}));
$('psdFolder')?.addEventListener('change',()=>run(async()=>{
 const el=$('psdFolder');
 if(!el||!el.files.length)return;
 try{await uploadPsdFileList(el.files,true)}finally{el.value=''}
}));
$('files').onchange=()=>run(async()=>{
 if(!$('files').files.length)return;
 await flush();
 let form=new FormData();
 const firstName=$('files').files[0].name;
 for(let f of $('files').files)form.append('files',f);
 const loadSeq=info('กำลังเปิดโปรเจกต์…','','loading');
 try{
  let k=await api('projects',form);
  await project(k,firstName);
  info('เปิดโปรเจกต์แล้ว: '+firstName,'','success');
 }catch(e){
  info(e?.message||'เปิดโปรเจกต์ไม่สำเร็จ','','error');
  throw e;
 }finally{
  $('files').value='';
  clearLoadingNotice(loadSeq);
 }
});
async function selectPage(i){
 cancelEyedropper();
 exitGradDragPicker(false);
 if(gradModalOpen)closeGradModal(false);
 if(strokeModalOpen)closeStrokeModal(false);
 if(outerGlowModalOpen)closeOuterGlowModal(false);
 if(colorOverlayModalOpen)closeColorOverlayModal(false);
 if(motionBlurModalOpen)closeMotionBlurModal(false);
 exitInlineSelectMode();clearTextSelection();
 if(typeMode||typeEditor)await exitTypeMode(true,true);
 // Cancel stale image downloads & release old page GPU bitmaps immediately!
 abortStaleImageFetches(key+':'+i+':');
 pruneBitmapCacheForPage(key,i);
 if(pending||pendingBatch)await flush();
 if(maskEdit)await cancelMaskEdit(true);
 if(cropMode)cancelCropMode(true);
 if(brushMode){await brushWriteChain.catch(()=>{});exitBrushMode(false,true)}
 if(eraserMode){await brushWriteChain.catch(()=>{});exitEraserMode(false,true)}
 n=i;selectedOverlayId='';hideOverlayBar();setSingleSelection(page().bubbles[0]?.id||'');drawFrame=false;compareOriginal=false;origImgKey='';eraserPattern=null;eraserPatternKey='';lastArtCacheKey='';clearArtPatches();
 const origEl=$('artOrig');
 if(origEl&&origEl.getAttribute('src'))origEl.removeAttribute('src');
 normalizePageBubbleCoords(page());
 fit();refresh();centerViewport(false);
 syncSmartGuidesBounds();
 schedulePageVisualCentersPrecompute(n,0);
}
function syncSelectionVisuals(changedIds){
 const host=$('layers'), ov=$('overlay'), p=page();
 if(!host||!ov||!p){sidebar();inspect();draw();updateTextBarVisibility();return}
 pruneSelection();
 const showText=!maskEdit&&(view==='thai'||compareOriginal);
 const singleSel=selectedIds.size===1;
 let needFull=false;
 for(const bid of changedIds){
  if(!bid)continue;
  const b=p.bubbles.find(x=>x.id===bid);
  const isSel=isBubbleSelected(bid);
  const row=host.querySelector('.layer[data-id="'+CSS.escape(bid)+'"]');
  if(!row||!b){needFull=true;break}
  const st=statusOf(b), mainBtn=row.querySelector('.layer-main');
  if(!mainBtn){needFull=true;break}
  mainBtn.classList.toggle('active',isSel);
  const dot=mainBtn.querySelector('.dot'), pill=mainBtn.querySelector('.st-pill');
  if(dot)dot.className='dot '+(isSel?'st-selected':st.cls);
  if(pill){pill.textContent=isSel?'เลือกอยู่':st.pill;pill.className='st-pill '+(isSel?'st-selected':st.cls)}
  const div=ov.querySelector('.bubble[data-id="'+CSS.escape(bid)+'"]');
  if(!div){needFull=true;break}
  div.classList.toggle('selected',isSel);
  div.querySelectorAll('.handle,.rot-zone').forEach(x=>x.remove());
  if(isSel&&singleSel&&bid===id)attachSelectionHandles(div,b);
  if(!showText){
   const badge=div.querySelector('.badge');
   if(badge)badge.textContent=bubbleCode(b)+' · '+(isSel?'เลือกอยู่':st.label);
  }
 }
 if(needFull){sidebar();inspect();draw();updateTextBarVisibility();return}
 inspect();
 updateCoordInfo();
 updateTextBarVisibility();
}
function selectBubble(i,additive=false){
 if(selectedOverlayId)clearOverlaySelection(true);
 if(gradModalOpen&&i!==id)closeGradModal(false);
 if(strokeModalOpen&&i!==id)closeStrokeModal(false);
 if(outerGlowModalOpen&&i!==id)closeOuterGlowModal(false);
 if(colorOverlayModalOpen&&i!==id)closeColorOverlayModal(false);
 if(motionBlurModalOpen&&i!==id)closeMotionBlurModal(false);
 if(i!==id){exitInlineSelectMode();clearTextSelection()}
 if(maskEdit){
  if(maskFreehand){
   const prevSet=new Set(getSelectedIds());
   setSingleSelection(i);
   const touched=new Set([...prevSet,i]);
   syncSelectionVisuals(touched);
   return;
  }
  return (async()=>{
   await flush();
   const switchMask=i!==id;
   if(switchMask)await cancelMaskEdit(true);
   setSingleSelection(i);sidebar();inspect();bars();draw();
   if(switchMask)await startMaskEdit()
  })()
 }
 const prevSet=new Set(getSelectedIds());
 if(additive){
  if(pending)run(flush);
  if(selectedIds.has(i)){
   selectedIds.delete(i);
   if(id===i)id=selectedIds.size?[...selectedIds][selectedIds.size-1]:'';
  }else if(i){
   selectedIds.add(i);
   id=i;
  }
  const touched=new Set([...prevSet,...selectedIds,i]);
  syncSelectionVisuals(touched);
  return;
 }
 if(i===id&&selectedIds.size===1&&selectedIds.has(i)){updateTextBarVisibility();return}
 // Non-mask mode: update UI synchronously (<2ms) with zero blocking fetch.
 if(pending)run(flush);
 setSingleSelection(i);
 const touched=new Set([...prevSet,i]);
 syncSelectionVisuals(touched);
}
function updateSidebarSelection(prevId,nextId){
 syncSelectionVisuals([prevId,nextId]);
}
function updateSidebarBubbleRow(b,idxHint=-1){
 if(!b)return false;
 const host=$('layers'), p=page();
 if(!host||!p)return false;
 const idx=idxHint>=0&&p.bubbles[idxHint]?.id===b.id?idxHint:p.bubbles.findIndex(x=>x.id===b.id);
 if(idx<0)return false;
 const line=host.children[idx]?.dataset?.id===b.id?host.children[idx]:host.querySelector('.layer[data-id="'+CSS.escape(b.id)+'"]');
 if(!line)return false;
 const mainBtn=line.querySelector('.layer-main');
 if(!mainBtn)return false;
 const l=b.text_layer||{};
 const st=statusOf(b), code='B'+String(idx+1).padStart(2,'0');
 const txt=(b.translation||b.text||'…').replace(/\s+/g,' ').trim();
 const hasFx=!!(l.stroke?.enabled||l.gradient?.enabled||l.color_overlay?.enabled||l.outer_glow?.enabled||l.motion_blur?.enabled);
 const isSel=isBubbleSelected(b.id);
 mainBtn.classList.toggle('active',isSel);
 const dot=mainBtn.querySelector('.dot');
 if(dot)dot.className='dot '+(isSel?'st-selected':st.cls);
 const tagTxt=mainBtn.querySelector('.layer-txt');
 if(tagTxt&&tagTxt.textContent!==txt)tagTxt.textContent=txt;
 const pill=mainBtn.querySelector('.st-pill');
 if(pill){
  const pTxt=isSel?'เลือกอยู่':st.pill;
  if(pill.textContent!==pTxt)pill.textContent=pTxt;
  pill.className='st-pill '+(isSel?'st-selected':st.cls);
 }
 let fxTag=mainBtn.querySelector('.fx-tag');
 if(hasFx&&!fxTag){fxTag=el('span','fx');fxTag.className='fx-tag';mainBtn.append(fxTag)}
 else if(!hasFx&&fxTag){fxTag.remove()}
 const lowOcr=!!b.ocr_low_conf;
 let warnDot=mainBtn.querySelector('.ocr-warn-dot');
 if(lowOcr){
  const tip=ocrLowConfTooltip(b);
  if(!warnDot){warnDot=el('i');warnDot.className='ocr-warn-dot';warnDot.setAttribute('aria-label',tip);mainBtn.insertBefore(warnDot,pill||null)}
  if(warnDot.title!==tip){warnDot.title=tip;warnDot.setAttribute('aria-label',tip)}
 }else if(warnDot){warnDot.remove()}
 mainBtn.title=code+'  '+txt+' · '+(FRAME_SHORT[b.frame_type||'normal']||b.frame_type||'normal')+' ('+st.label+')'+(lowOcr?' · '+ocrLowConfTooltip(b):'')+' · Ctrl+คลิกเพื่อเลือกหลายกรอบ';
 const eye=line.querySelector('.eye');
 if(eye){
  const eyeTxt=l.hidden?'○':'◉';
  if(eye.textContent!==eyeTxt)eye.textContent=eyeTxt;
 }
 return true;
}
function updateSidebarBubbleRows(list){
 if(!list||!list.length)return;
 for(let i=0;i<list.length;i++){
  if(!updateSidebarBubbleRow(list[i])){sidebar();return}
 }
}
function sidebar(){
 pruneSelection();
 $('pages').replaceChildren();pages.forEach((p,i)=>{let b=btn(String(i+1).padStart(2,'0')+'  '+p.name,()=>selectPage(i));let dot=el('i');dot.className='dot '+(p.bubbles.length&&p.bubbles.every(v=>v.translation)?'ready':p.clean?'cleaned':p.bubbles.length?'ocr':'');b.prepend(dot);b.classList.toggle('active',i===n);$('pages').append(b)});
 $('layers').replaceChildren();page()?.bubbles.forEach((b,i)=>{
  let line=el('div');line.className='layer';line.dataset.id=b.id;let l=b.text_layer||{};
  let st=statusOf(b), code='B'+String(i+1).padStart(2,'0');
  let txt=(b.translation||b.text||'…').replace(/\s+/g,' ').trim();
  let hasFx=!!(l.stroke?.enabled||l.gradient?.enabled||l.color_overlay?.enabled||l.outer_glow?.enabled||l.motion_blur?.enabled);
  let isSel=isBubbleSelected(b.id);
  let c=el('button','');
  c.onclick=e=>run(()=>selectBubble(b.id,!!(e.ctrlKey||e.metaKey)));
  c.className='layer-main'+(isSel?' active':'');
  let dot=el('i');dot.className='dot '+(isSel?'st-selected':st.cls);
  let tagId=el('span',code);tagId.className='bid-tag';
  let tagTxt=el('span',txt);tagTxt.className='layer-txt';
  let pill=el('span',isSel?'เลือกอยู่':st.pill);pill.className='st-pill '+(isSel?'st-selected':st.cls);
  c.append(dot,tagId,tagTxt);
  const lowOcr=!!b.ocr_low_conf;
  if(lowOcr){
   const tip=ocrLowConfTooltip(b);
   let warnDot=el('i');warnDot.className='ocr-warn-dot';warnDot.title=tip;warnDot.setAttribute('aria-label',tip);
   c.append(warnDot);
  }
  c.append(pill);
  if(hasFx){let fx=el('span','fx');fx.className='fx-tag';c.append(fx)}
  c.title=code+'  '+txt+' · '+(FRAME_SHORT[b.frame_type||'normal']||b.frame_type||'normal')+' ('+st.label+')'+(lowOcr?' · '+ocrLowConfTooltip(b):'')+' · Ctrl+คลิกเพื่อเลือกหลายกรอบ';
  let eye=btn(l.hidden?'○':'◉',async()=>{await selectBubble(b.id);queueEdit({hidden:!l.hidden});await flush()});eye.className='eye';eye.title=l.hidden?'แสดงข้อความ':'ซ่อนข้อความ';
  let del=btn('🗑',()=>deleteBubbleById(b.id));del.className='del';del.title='ลบกรอบนี้ (Del)';
  line.append(c,eye,del);$('layers').append(line)
 })
}
function refresh(){sidebar();inspect();bars();image();draw();$('empty').hidden=!!page()}
function activeImageView(){
 if(maskEdit&&hasMaskTarget())return (maskPreviewOn&&hasMaskPreview)?'mask_preview':'mask_draft';
 return view
}
let samplingPixel=false,maskSerial=0, spaceHeld=false, cursorPoint=null, strokeWrites=Promise.resolve();
let paintCtx=null,maskBaseBitmap=null,maskBaseKey='',maskBaseArtUrl='',maskStrokes=[],pendingPoints=[],paintRafId=0,cursorRafId=0;
let lastArtCacheKey='';
const MAX_MASK_UNDO=50;
const MAX_BITMAP_CACHE=3;
const bitmapCache=new Map();
const bitmapInFlight=new Map();
const bitmapAbortControllers=new Map();
const activeDecodeUrls=new Set(), pendingRevokeUrls=new Set();
function safeRevokeObjectUrl(url){
 if(!url||!String(url).startsWith('blob:'))return;
 if(activeDecodeUrls.has(url)||$('art')?.getAttribute('src')===url){
  pendingRevokeUrls.add(url);
  setTimeout(()=>{
   if(!activeDecodeUrls.has(url)&&$('art')?.getAttribute('src')!==url){
    pendingRevokeUrls.delete(url);
    try{URL.revokeObjectURL(url)}catch{}
   }
  },400);
  return;
 }
 pendingRevokeUrls.delete(url);
 try{URL.revokeObjectURL(url)}catch{}
}
function flushPendingRevokes(){
 for(const url of [...pendingRevokeUrls]){
  if(!activeDecodeUrls.has(url)&&$('art')?.getAttribute('src')!==url){
   pendingRevokeUrls.delete(url);
   try{URL.revokeObjectURL(url)}catch{}
  }
 }
}
function releaseBitmapEntry(entry){
 if(!entry)return;
 try{if(entry.bitmap&&typeof entry.bitmap.close==='function')entry.bitmap.close()}catch{}
 if(entry.objectUrl)safeRevokeObjectUrl(entry.objectUrl);
}
function abortStaleImageFetches(keepPrefix=''){
 for(const [reqKey,ctrl] of [...bitmapAbortControllers.entries()]){
  if(keepPrefix&&reqKey.startsWith(keepPrefix))continue;
  try{ctrl.abort()}catch{}
  bitmapAbortControllers.delete(reqKey);
  bitmapInFlight.delete(reqKey);
 }
}
function pruneBitmapCacheForPage(keepKey,keepPage){
 const prefix=keepKey+':'+keepPage+':';
 for(const [k,entry] of [...bitmapCache.entries()]){
  if(k.startsWith(prefix))continue;
  releaseBitmapEntry(entry);
  bitmapCache.delete(k);
 }
 if(lastArtCacheKey&&!lastArtCacheKey.startsWith(prefix))lastArtCacheKey='';
}
function clearBitmapCache(onlyKey=null,onlyPage=null){
 const prefix=onlyKey!==null?(onlyKey+':'+(onlyPage!==null?onlyPage+':':'')):'';
 if(onlyKey===null){
  abortStaleImageFetches('');
 }else{
  for(const [reqKey,ctrl] of [...bitmapAbortControllers.entries()]){
   if(reqKey.startsWith(prefix)){
    try{ctrl.abort()}catch{}
    bitmapAbortControllers.delete(reqKey);
    bitmapInFlight.delete(reqKey);
   }
  }
 }
 for(const [k,entry] of [...bitmapCache.entries()]){
  if(onlyKey!==null&&!k.startsWith(prefix))continue;
  releaseBitmapEntry(entry);
  bitmapCache.delete(k);
 }
 if(onlyKey===null)lastArtCacheKey='';
 else if(lastArtCacheKey.startsWith(prefix))lastArtCacheKey='';
}
function putBitmapCache(cacheKey,entry){
 if(bitmapCache.has(cacheKey)){
  const old=bitmapCache.get(cacheKey);
  if(old!==entry)releaseBitmapEntry(old);
  bitmapCache.delete(cacheKey);
 }
 bitmapCache.set(cacheKey,entry);
 while(bitmapCache.size>MAX_BITMAP_CACHE){
  const firstKey=bitmapCache.keys().next().value;
  const old=bitmapCache.get(firstKey);
  bitmapCache.delete(firstKey);
  releaseBitmapEntry(old);
 }
}
async function fetchCachedMedia(cacheKey,url,wantBitmap=false){
 const hit=bitmapCache.get(cacheKey);
 if(hit&&(!wantBitmap||hit.bitmap))return hit;
 const reqKey=cacheKey+(wantBitmap?'#bm':'#url');
 if(bitmapInFlight.has(reqKey))return bitmapInFlight.get(reqKey);
 const ctrl=typeof AbortController!=='undefined'?new AbortController():null;
 if(ctrl)bitmapAbortControllers.set(reqKey,ctrl);
 const prom=(async()=>{
  const fetchOpts=ctrl?{cache:'no-store',signal:ctrl.signal}:{cache:'no-store'};
  const r=await fetch(url,fetchOpts);
  if(!r.ok)throw new Error('HTTP '+r.status);
  const blob=await r.blob();
  if(ctrl?.signal?.aborted)throw new DOMException('Aborted','AbortError');
  const objectUrl=hit?.objectUrl||URL.createObjectURL(blob);
  let bitmap=hit?.bitmap||null;
  if(wantBitmap&&!bitmap&&typeof createImageBitmap==='function'){
   try{bitmap=await createImageBitmap(blob)}catch{bitmap=null}
  }
  if(ctrl?.signal?.aborted){
   if(bitmap&&bitmap!==hit?.bitmap){try{bitmap.close?.()}catch{}}
   if(objectUrl&&objectUrl!==hit?.objectUrl){try{URL.revokeObjectURL(objectUrl)}catch{}}
   throw new DOMException('Aborted','AbortError');
  }
  if(wantBitmap&&!bitmap){
   bitmap=await new Promise((resolve,reject)=>{
    const im=new Image();
    im.onload=()=>resolve(im);
    im.onerror=reject;
    im.src=objectUrl;
   });
  }
  const entry={objectUrl,bitmap};
  putBitmapCache(cacheKey,entry);
  return entry;
 })();
 bitmapInFlight.set(reqKey,prom);
 try{return await prom}finally{
  if(bitmapInFlight.get(reqKey)===prom)bitmapInFlight.delete(reqKey);
  if(ctrl&&bitmapAbortControllers.get(reqKey)===ctrl)bitmapAbortControllers.delete(reqKey);
 }
}
function invalidateCurrentPageMaskCache(bid=''){
 const prefix=key+':'+n+':';
 for(const [k,entry] of [...bitmapCache.entries()]){
  if(!k.startsWith(prefix))continue;
  if(bid&&!k.endsWith(':'+bid))continue;
  if(k.includes(':mask_')){
   releaseBitmapEntry(entry);
   bitmapCache.delete(k);
  }
 }
}
let prewarmHandle=0, prewarmKind='';
function cancelPrewarm(){
 if(!prewarmHandle)return;
 if(prewarmKind==='idle'&&typeof cancelIdleCallback==='function')cancelIdleCallback(prewarmHandle);
 else clearTimeout(prewarmHandle);
 prewarmHandle=0;prewarmKind='';
}
function prewarmPageCleanBitmap(){
 // Disabled background network pre-fetching so it never contends with Ctrl+S, mask_apply, or page switches.
 cancelPrewarm();
}
const cursor=el('div');cursor.id='brushCursor';document.body.append(cursor);
const cursorState={hand:false,panning:false,painting:false,hidden:true,size:-1};
const MAX_PAINT_CANVAS_DIM=16000;
let paintScaleX=1, paintScaleY=1;
function computePaintCanvasSize(w,h){
 const iw=Math.max(1,Math.round(Number(w)||1));
 const ih=Math.max(1,Math.round(Number(h)||1));
 const maxDim=Math.max(iw,ih);
 if(maxDim<=MAX_PAINT_CANVAS_DIM)return {cw:iw,ch:ih,sx:1,sy:1};
 const scale=MAX_PAINT_CANVAS_DIM/maxDim;
 const cw=Math.max(1,Math.round(iw*scale));
 const ch=Math.max(1,Math.round(ih*scale));
 return {cw,ch,sx:cw/iw,sy:ch/ih};
}
function ensurePaintCanvasSize(p){
 const c=$('paint');
 if(!c||!p)return null;
 const {cw,ch,sx,sy}=computePaintCanvasSize(p.width,p.height);
 const resized=(c.width!==cw||c.height!==ch);
 if(resized){c.width=cw;c.height=ch}
 paintScaleX=sx;
 paintScaleY=sy;
 c.dataset.paintScale=((sx+sy)*0.5).toFixed(6);
 return {c,cw,ch,sx,sy,resized};
}
function getPaintCtx(){
 const c=$('paint');
 if(!c)return null;
 if(!paintCtx||paintCtx.canvas!==c)paintCtx=c.getContext('2d');
 return paintCtx;
}
let freehandHasServerBase=false, freehandServerAlphaToken=0;
function currentMaskSessionKey(){return key+':'+n+':'+revision+':'+activeMaskBid()+(maskFreehand&&freehandHasServerBase?(':st:'+freehandServerAlphaToken):'')}
function resetMaskStrokeState(){
 if(paintRafId){cancelAnimationFrame(paintRafId);paintRafId=0}
 pendingPoints=[];
 pendingMaskStrokeQueue=[];
 maskBaseBitmap=null;
 maskBaseKey='';
 maskBaseArtUrl='';
 maskStrokes=[];
 freehandHasServerBase=false;
 freehandServerAlphaToken=0;
 document.body.classList.remove('mask-painting');
}
function syncCursorTransform(){
 cursorRafId=0;
 if(cursorState.hidden||!cursorPoint)return;
 const half=cursorState.size*0.5;
 cursor.style.transform='translate3d('+(cursorPoint[0]-half)+'px,'+(cursorPoint[1]-half)+'px,0)';
}
function updateCursor(e,immediate=false){
 if(e)cursorPoint=[e.clientX,e.clientY];
 const vp=$('viewport'),pan=spaceHeld&&!!page();
 const panning=pan&&drag?.kind==='pan';
 const eyedropOn=isEyedropperActive();
 const painting=(maskEdit&&!pan&&!maskPreviewOn)||((brushMode||eraserMode)&&!pan&&!eyedropOn);
 const hidden=!painting||!cursorPoint;
 document.body.classList.toggle('mask-editing',maskEdit);
 document.body.classList.toggle('brush-editing',brushMode);
 document.body.classList.toggle('eraser-editing',eraserMode);
 if(cursorState.hand!==pan){vp.classList.toggle('hand',pan);cursorState.hand=pan}
 if(cursorState.panning!==panning){vp.classList.toggle('panning',panning);cursorState.panning=panning}
 if(cursorState.painting!==painting){vp.classList.toggle('painting',painting);cursorState.painting=painting}
 cursor.classList.toggle('color-brush',brushMode&&!maskEdit);
 cursor.classList.toggle('eraser-brush',eraserMode&&!maskEdit);
 if(brushMode&&!maskEdit)cursor.style.setProperty('--brush-ring-color',brushColor);
 if(cursorState.hidden!==hidden){cursor.hidden=hidden;cursorState.hidden=hidden;if(!hidden)immediate=true}
 if(hidden)return;
 const size=(brushMode||eraserMode)&&!maskEdit?Math.max(4,brushSize*zoom):(2*Number($('radius').value)*zoom);
 if(Math.abs(cursorState.size-size)>0.01){
  cursorState.size=size;
  cursor.style.width=size+'px';
  cursor.style.height=size+'px';
  immediate=true;
 }
 if(immediate){
  if(cursorRafId){cancelAnimationFrame(cursorRafId);cursorRafId=0}
  syncCursorTransform();
 }else if(!cursorRafId){
  cursorRafId=requestAnimationFrame(syncCursorTransform);
 }
}
function preloadOriginalImage(){
 if(!compareOriginal||!page()||!key)return;
 const origKey=key+':'+n+':'+origVersion;
 if(origImgKey===origKey)return;
 origImgKey=origKey;
 const origEl=$('artOrig');
 if(!origEl)return;
 origEl.src='/api/'+key+'/image/'+n+'?v=orig'+origVersion+'&view=original';
 origEl.decode?.().catch(()=>{});
}
function ensureOriginalImageLoaded(){
 if(!page()||!key)return Promise.reject(new Error('ไม่มีหน้าภาพ'));
 const origEl=$('artOrig');
 if(!origEl)return Promise.reject(new Error('ไม่พบภาพต้นฉบับ'));
 const origKey=key+':'+n+':'+origVersion;
 const targetSrc='/api/'+key+'/image/'+n+'?v=orig'+origVersion+'&view=original';
 if(origImgKey===origKey&&origEl.complete&&origEl.naturalWidth>0){
  return Promise.resolve(origEl);
 }
 origImgKey=origKey;
 return new Promise((resolve,reject)=>{
  const onLoad=()=>{cleanup();resolve(origEl)};
  const onErr=()=>{cleanup();origImgKey='';reject(new Error('โหลดภาพต้นฉบับไม่สำเร็จ'))};
  const cleanup=()=>{origEl.removeEventListener('load',onLoad);origEl.removeEventListener('error',onErr)};
  origEl.addEventListener('load',onLoad,{once:true});
  origEl.addEventListener('error',onErr,{once:true});
  origEl.src=targetSrc;
  if(origEl.complete&&origEl.naturalWidth>0){cleanup();resolve(origEl)}
 });
}
function syncCompareButton(){
 const b=$('compareBtn');
 const on=compareOriginal&&!maskEdit&&!!page();
 if(b){
  b.classList.toggle('active',on);
  b.setAttribute('aria-pressed',on?'true':'false');
  b.dataset.state=on?'on':'off';
  b.title=on?'ปิดตา: กลับสู่ภาพคลีน + Text + เส้นกรอบ (Tab · กด 0 เพื่อ Fit)':'เปิดตา: ดูเทียบ Text กับภาพต้นฉบับ (Tab · กด 0 เพื่อ Fit)';
 }
 $('artOrig')?.classList.toggle('visible',on);
 $('overlay')?.classList.toggle('compare-mode',on);
}
function toggleCompareOriginal(){
 if(!page()||maskEdit||cropMode)return;
 compareOriginal=!compareOriginal;
 preloadOriginalImage();
 syncCompareButton();
 if(view!=='thai')draw();
 updateTextBarVisibility();
}
function drawMaskStrokePath(ctx,pts,r,remove,startPt=null){
 if(!ctx||!pts||!pts.length)return;
 ctx.save();
 if(paintScaleX!==1||paintScaleY!==1)ctx.scale(paintScaleX,paintScaleY);
 ctx.globalCompositeOperation=remove?'destination-out':'source-over';
 ctx.fillStyle=ctx.strokeStyle='#8b5cf6';
 ctx.lineWidth=2*r;
 ctx.lineCap='round';
 ctx.lineJoin='round';
 ctx.beginPath();
 const first=startPt||pts[0];
 if(!startPt&&pts.length===1){
  ctx.arc(first[0],first[1],r,0,Math.PI*2);
  ctx.fill();
 }else if(startPt&&pts.length===1&&pts[0][0]===startPt[0]&&pts[0][1]===startPt[1]){
  ctx.arc(first[0],first[1],r,0,Math.PI*2);
  ctx.fill();
 }else{
  ctx.moveTo(first[0],first[1]);
  const fromIdx=startPt?0:1;
  for(let i=fromIdx;i<pts.length;i++)ctx.lineTo(pts[i][0],pts[i][1]);
  ctx.stroke();
 }
 ctx.restore();
}
function replayMaskCanvas(){
 const c=$('paint'),p=page();
 if(!c||!p)return false;
 if(!maskFreehand&&!maskBaseBitmap&&maskBaseKey!==currentMaskSessionKey())return false;
 ensurePaintCanvasSize(p);
 const ctx=getPaintCtx();
 if(!ctx)return false;
 ctx.save();
 ctx.globalCompositeOperation='source-over';
 ctx.clearRect(0,0,c.width,c.height);
 if(maskBaseBitmap)ctx.drawImage(maskBaseBitmap,0,0,c.width,c.height);
 ctx.restore();
 for(let i=0;i<maskStrokes.length;i++){
  const s=maskStrokes[i];
  drawMaskStrokePath(ctx,s.points,s.radius,s.erase,null);
 }
 c.style.opacity='.58';
 c.dataset.ready='yes';
 return true;
}
function restoreLocalMaskDraft(){
 if(!maskEdit||!hasMaskTarget())return false;
 if(!maskFreehand&&maskBaseKey!==currentMaskSessionKey())return false;
 if(maskBaseArtUrl&&$('art').src!==maskBaseArtUrl){
  $('art').src=maskBaseArtUrl;
 }
 return replayMaskCanvas();
}
function flushPendingMaskPoints(targetDrag=drag){
 if(paintRafId){cancelAnimationFrame(paintRafId);paintRafId=0}
 if(!targetDrag||targetDrag.kind!=='maskPaint'||!pendingPoints.length)return;
 const ctx=getPaintCtx();
 if(!ctx){pendingPoints=[];return}
 const batch=pendingPoints;
 pendingPoints=[];
 drawMaskStrokePath(ctx,batch,targetDrag.radius,targetDrag.erase,targetDrag.lastDrawn);
 targetDrag.lastDrawn=batch[batch.length-1];
}
function scheduleMaskPaintFrame(){
 if(!paintRafId)paintRafId=requestAnimationFrame(()=>flushPendingMaskPoints());
}
let maskStartPromise=Promise.resolve(), maskSessionToken=0;
let pendingMaskStrokeQueue=[], maskStrokeDraining=false;
function enqueueMaskStroke(projKey,pageIdx,isFh,bid,strokeTok,stroke){
 pendingMaskStrokeQueue.push({projKey,pageIdx,isFh,bid,strokeTok,stroke});
 return drainMaskStrokeQueue();
}
function drainMaskStrokeQueue(){
 if(maskStrokeDraining)return strokeWrites;
 maskStrokeDraining=true;
 const runLoop=async()=>{
  try{
   await maskStartPromise.catch(()=>{});
   while(pendingMaskStrokeQueue.length){
    const first=pendingMaskStrokeQueue[0];
    const tok=first.strokeTok;
    if(tok!==maskSessionToken){
     pendingMaskStrokeQueue=pendingMaskStrokeQueue.filter(it=>it.strokeTok===maskSessionToken);
     continue;
    }
    const batch=[];
    while(pendingMaskStrokeQueue.length&&pendingMaskStrokeQueue[0].strokeTok===tok&&pendingMaskStrokeQueue[0].projKey===first.projKey&&pendingMaskStrokeQueue[0].pageIdx===first.pageIdx&&pendingMaskStrokeQueue[0].bid===first.bid&&pendingMaskStrokeQueue[0].isFh===first.isFh){
     batch.push(pendingMaskStrokeQueue.shift().stroke);
    }
    if(!batch.length||tok!==maskSessionToken)continue;
    const base=first.isFh
     ? {id:FREEHAND_MASK_ID,bubble_id:'',freehand:true,session_token:tok}
     : {id:first.bid,bubble_id:first.bid,freehand:false,session_token:tok};
    const payload=batch.length===1
     ? {...base,points:batch[0].points,radius:batch[0].radius,erase:batch[0].erase}
     : {...base,strokes:batch};
    const path=first.projKey+'/page/'+first.pageIdx+'/mask_paint';
    try{
     await api(path,payload,{timeoutMs:15000});
    }catch(err){
     maskBaseBitmap=null;
     if(tok===maskSessionToken){
      info(err?.message||'ส่งเส้น Mask ไม่สำเร็จ','','error');
      invalidateCurrentPageMaskCache(first.bid);
      image();
     }
     throw err;
    }
   }
  }finally{
   maskStrokeDraining=false;
  }
 };
 strokeWrites=strokeWrites.catch(()=>{}).then(runLoop);
 strokeWrites.catch(()=>{});
 return strokeWrites;
}
async function flushPendingMaskStrokes(){
 if(pendingMaskStrokeQueue.length)drainMaskStrokeQueue();
 await strokeWrites.catch(()=>{});
}
function onPageArtReady(curKey,curN){
 if(key!==curKey||n!==curN)return;
 syncSmartGuidesBounds();
 schedulePageVisualCentersPrecompute(curN,0);
}
let artPatchesCtx=null, artPatchesActive=false, artPatchesVersion=0, artPatchesPageKey='', artPatchesScaleX=1, artPatchesScaleY=1;
let artSwapSerial=0;
function getArtPatchesCtx(){
 const c=$('artPatches');
 if(!c)return null;
 if(!artPatchesCtx||artPatchesCtx.canvas!==c)artPatchesCtx=c.getContext('2d');
 return artPatchesCtx;
}
function ensureArtPatchesCanvasSize(p){
 const c=$('artPatches');
 if(!c||!p)return null;
 const pk=key+':'+n+':'+p.width+'x'+p.height;
 const {cw,ch,sx,sy}=computePaintCanvasSize(p.width,p.height);
 const resized=(c.width!==cw||c.height!==ch||artPatchesPageKey!==pk);
 if(resized){
  c.width=cw;c.height=ch;
  artPatchesPageKey=pk;
 }
 artPatchesScaleX=sx;
 artPatchesScaleY=sy;
 return {c,cw,ch,sx,sy,resized};
}
function clearArtPatches(){
 const c=$('artPatches');
 artPatchesActive=false;
 artPatchesVersion++;
 artPatchesPageKey='';
 if(c){
  if(c.width!==1||c.height!==1){c.width=1;c.height=1}
  c.hidden=true;
 }
}
function syncArtPatchesVisibility(){
 const c=$('artPatches');
 if(!c)return;
 const v=activeImageView();
 const p=page();
 const show=artPatchesActive&&!!p&&artPatchesPageKey===(key+':'+n+':'+p.width+'x'+p.height)&&v!=='original'&&v!=='mask_preview'&&!(v==='mask_draft'&&!maskFreehand&&Array.isArray(p.cleaned_ids)&&p.cleaned_ids.includes(activeMaskBid()));
 c.hidden=!show;
}
function decodeImageUrlOffscreen(srcUrl){
 if(srcUrl&&String(srcUrl).startsWith('blob:'))activeDecodeUrls.add(srcUrl);
 return new Promise((resolve,reject)=>{
  const im=new Image();
  im.decoding='async';
  const cleanup=()=>{
   if(srcUrl&&String(srcUrl).startsWith('blob:')){
    activeDecodeUrls.delete(srcUrl);
    if(pendingRevokeUrls.has(srcUrl)&&$('art')?.getAttribute('src')!==srcUrl){
     setTimeout(flushPendingRevokes,120);
    }
   }
  };
  const done=()=>{cleanup();resolve(im)};
  const fail=()=>{cleanup();reject(new Error('Image decode failed'))};
  im.src=srcUrl;
  if(typeof im.decode==='function'){
   im.decode().then(done).catch(()=>{
    if(im.complete&&im.naturalWidth>0)done();
    else{im.onload=done;im.onerror=fail}
   });
  }else if(im.complete&&im.naturalWidth>0){
   done();
  }else{
   im.onload=done;
   im.onerror=fail;
  }
 });
}
async function decodeDirtyPatches(patches){
 if(!Array.isArray(patches)||!patches.length)return [];
 const jobs=[];
 for(const pt of patches){
  if(!pt||!Array.isArray(pt.box)||pt.box.length!==4||!pt.png)continue;
  const src='data:image/png;base64,'+pt.png;
  jobs.push(decodeImageUrlOffscreen(src).then(img=>({box:pt.box,img,opaque:!!pt.opaque})));
 }
 return Promise.all(jobs);
}
async function commitDirtyPatchesInRaf(patches,onSameRaf=null){
 const decoded=await decodeDirtyPatches(patches);
 const p=page();
 if(!p)return false;
 return new Promise(resolve=>{
  requestAnimationFrame(()=>{
   if(decoded.length){
    const info=ensureArtPatchesCanvasSize(p);
    const ctx=getArtPatchesCtx();
    if(info&&ctx){
     const {sx,sy}=info;
     for(const item of decoded){
      const [x0,y0,x1,y1]=item.box;
      const dx=x0*sx, dy=y0*sy, dw=(x1-x0)*sx, dh=(y1-y0)*sy;
      if(item.opaque)ctx.clearRect(dx,dy,dw,dh);
      ctx.drawImage(item.img,dx,dy,dw,dh);
     }
     artPatchesActive=true;
     artPatchesVersion++;
     syncArtPatchesVisibility();
    }
   }
   if(typeof onSameRaf==='function')onSameRaf();
   resolve(true);
  });
 });
}
function commitArtSrcDecoded(srcUrl,version,curKey,curN,{cacheKey='',isMaskDraft=false,clearPatches=true,onCommitted=null}={}){
 const artEl=$('art');
 if(!artEl)return;
 const swapId=++artSwapSerial;
 const finalize=()=>{
  if(maskSerial!==version||swapId!==artSwapSerial||key!==curKey||n!==curN)return;
  requestAnimationFrame(()=>{
   if(maskSerial!==version||swapId!==artSwapSerial||key!==curKey||n!==curN)return;
   if(artEl.getAttribute('src')!==srcUrl){
    artEl.src=srcUrl;
    flushPendingRevokes();
   }
   if(cacheKey)lastArtCacheKey=cacheKey;
   if(isMaskDraft)maskBaseArtUrl=srcUrl;
   if(clearPatches)clearArtPatches();
   else syncArtPatchesVisibility();
   if(typeof onCommitted==='function')onCommitted();
   onPageArtReady(curKey,curN);
  });
 };
 decodeImageUrlOffscreen(srcUrl).then(finalize).catch(()=>{
  if(maskSerial!==version||swapId!==artSwapSerial||key!==curKey||n!==curN)return;
  artEl.src=srcUrl;
  if(cacheKey)lastArtCacheKey=cacheKey;
  if(clearPatches)clearArtPatches();
  if(typeof onCommitted==='function')onCommitted();
  onPageArtReady(curKey,curN);
 });
}
function setArtFromCacheOrFetch(cacheKey,fetchUrl,version,wantBitmap=false,opts={}){
 const artEl=$('art');
 if(!artEl)return;
 const curKey=key, curN=n;
 const clearPatches=opts.clearPatches!==false;
 const isMaskDraft=!!(maskEdit&&activeImageView()==='mask_draft');
 if(lastArtCacheKey===cacheKey&&artEl.getAttribute('src')){
  if(clearPatches&&artPatchesActive)clearArtPatches();
  else syncArtPatchesVisibility();
  if(typeof opts.onCommitted==='function')requestAnimationFrame(()=>opts.onCommitted());
  if(artEl.complete&&artEl.naturalWidth>0)onPageArtReady(curKey,curN);
  else artEl.addEventListener('load',()=>onPageArtReady(curKey,curN),{once:true});
  return;
 }
 const hit=bitmapCache.get(cacheKey);
 if(hit?.objectUrl){
  commitArtSrcDecoded(hit.objectUrl,version,curKey,curN,{cacheKey,isMaskDraft,clearPatches,onCommitted:opts.onCommitted});
  return;
 }
 fetchCachedMedia(cacheKey,fetchUrl,wantBitmap).then(entry=>{
  if(maskSerial!==version)return;
  commitArtSrcDecoded(entry.objectUrl,version,curKey,curN,{cacheKey,isMaskDraft,clearPatches,onCommitted:opts.onCommitted});
 }).catch(()=>{});
}
function image(opts={}){
 const p=page();
 if(!p)return;
 preloadOriginalImage();
 const v=activeImageView(),version=++maskSerial,c=$('paint'),draft=v==='mask_draft';
 const bid=activeMaskBid();
 const isTallPreview=(Number(p.width)||0)*(Number(p.height)||0)>=2500000;
 const previewParam=isTallPreview?'&preview=1':'';
 const baseQuery='/api/'+key+'/image/'+n+'?v='+revision+'&bid='+encodeURIComponent(bid)+'&view=';
 const sessionKey=currentMaskSessionKey();
 const cleanCacheKey=key+':'+n+':'+revision+':clean';
 const cleanUrl='/api/'+key+'/image/'+n+'?v='+revision+'&view=clean'+previewParam;
 const keepPaintUntilReady=!!opts.keepPaintUntilReady;
 const clearPatches=opts.clearPatches!==false;
 const clearPaintFn=()=>{
  if(!c)return;
  if(brushMode||eraserMode){
   const curP=page();
   if(curP)ensurePaintCanvasSize(curP);
  }else if(!maskEdit){
   c.width=1;c.dataset.ready='';
  }
 };
 if(draft){
  const needsSeparateBase=!maskFreehand&&Array.isArray(p.cleaned_ids)&&p.cleaned_ids.includes(bid);
  if(needsSeparateBase){
   const mbKey=key+':'+n+':'+revision+':mask_base:'+bid;
   setArtFromCacheOrFetch(mbKey,baseQuery+'mask_base',version,false,{clearPatches:false});
  }else{
   setArtFromCacheOrFetch(cleanCacheKey,cleanUrl,version,true,{clearPatches});
  }
  c.style.opacity='.58';
  ensurePaintCanvasSize(p);
  if(maskFreehand&&!freehandHasServerBase){
   maskBaseBitmap=null;
   maskBaseKey=sessionKey;
   replayMaskCanvas();
  }else if(maskBaseBitmap&&maskBaseKey===sessionKey){
   replayMaskCanvas();
  }else{
   const alphaSuffix=maskFreehand?(':st:'+freehandServerAlphaToken):'';
   const alphaKey=key+':'+n+':'+revision+':mask_alpha:'+bid+alphaSuffix;
   const alphaUrl=baseQuery+'mask_alpha'+(maskFreehand?('&st='+freehandServerAlphaToken):'');
   const cachedAlpha=bitmapCache.get(alphaKey);
   if(cachedAlpha?.bitmap){
    maskBaseBitmap=cachedAlpha.bitmap;
    maskBaseKey=sessionKey;
    replayMaskCanvas();
   }else{
    // Keep UI & painting interactive immediately (<16ms) while fetching mask_alpha in parallel.
    maskBaseKey=sessionKey;
    replayMaskCanvas();
    c.dataset.ready='loading';
    fetchCachedMedia(alphaKey,alphaUrl,true).then(entry=>{
     if(maskSerial!==version||!maskEdit||(maskFreehand&&!freehandHasServerBase))return;
     maskBaseBitmap=entry.bitmap;
     maskBaseKey=sessionKey;
     replayMaskCanvas();
    }).catch(()=>{});
   }
  }
 }else{
  if(v==='mask_preview'){
   const artEl=$('art');
   const previewUrl=baseQuery+'mask_preview';
   const previewKey=key+':'+n+':'+revision+':mask_preview:'+bid+':'+version;
   if(opts.predecodedPreview){
    if(artEl)artEl.src=previewUrl;
    lastArtCacheKey=previewKey;
   }else{
    commitArtSrcDecoded(previewUrl,version,key,n,{cacheKey:previewKey,clearPatches:false,onCommitted:keepPaintUntilReady?clearPaintFn:null});
   }
  }else{
   const normView=v==='thai'?'clean':v;
   const artKey=key+':'+n+':'+revision+':'+normView;
   const fetchUrl='/api/'+key+'/image/'+n+'?v='+revision+'&view='+v+previewParam;
   setArtFromCacheOrFetch(artKey,fetchUrl,version,normView==='clean'&&!isTallPreview,{
    clearPatches:(normView==='clean'&&clearPatches),
    onCommitted:keepPaintUntilReady?clearPaintFn:opts.onCommitted
   });
  }
  c.style.opacity='1';
  if(!keepPaintUntilReady){
   clearPaintFn();
  }
 }
 syncArtPatchesVisibility();
 syncCompareButton();
 updateCursor()
}
function paintSegment(a,b,r,remove){
 drawMaskStrokePath(getPaintCtx(),[b],r,remove,a);
}
function updateOverscrollPadding(){
 const vp=$('viewport');
 if(!vp)return {padX:0,padY:0};
 const vw=vp.clientWidth||window.innerWidth||1280;
 const vh=vp.clientHeight||window.innerHeight||720;
 const padX=Math.max(160,Math.round(vw*0.38));
 const padY=Math.max(220,Math.round(vh*0.56));
 if(vp.dataset.ox!==String(padX)){
  vp.style.setProperty('--overscroll-x',padX+'px');
  vp.dataset.ox=String(padX);
 }
 if(vp.dataset.oy!==String(padY)){
  vp.style.setProperty('--overscroll-y',padY+'px');
  vp.dataset.oy=String(padY);
 }
 return {padX,padY};
}
function centerViewport(alignTopIfTall=true){
 const vp=$('viewport'), p=page();
 if(!vp||!p)return;
 const {padX,padY}=updateOverscrollPadding();
 const w=p.width*zoom, h=p.height*zoom;
 const vw=vp.clientWidth, vh=vp.clientHeight;
 const targetLeft=Math.max(0,Math.round(padX+(w-vw)/2));
 const targetTop=(alignTopIfTall&&h>vh-96)
  ? Math.max(0,Math.round(padY-56))
  : Math.max(0,Math.round(padY+(h-vh)/2));
 vp.scrollLeft=targetLeft;
 vp.scrollTop=targetTop;
}
function fit(){if(page()){let vp=$('viewport');zoom=Math.min(1,(vp.clientWidth-28)/page().width,(vp.clientHeight-88)/page().height);zoom=Math.max(.025,zoom)}}
function rescaleOverlayInPlace(){
 const p=page();
 if(!p)return false;
 const st=$('stage'), ov=$('overlay');
 if(!st||!ov||ov.children.length!==p.bubbles.length)return false;
 const showText=!maskEdit&&(view==='thai'||compareOriginal);
 const w=p.width*zoom, h=p.height*zoom;
 st.style.width=w+'px';
 st.style.height=h+'px';
 syncSmartGuidesBounds();
 updateOverscrollPadding();
 $('percent').textContent=Math.round(zoom*100)+'%';
 for(let i=0;i<p.bubbles.length;i++){
  const b=p.bubbles[i], node=ov.children[i];
  if(!node||node.dataset.id!==b.id)return false;
  if(showText&&node.dataset.textRendered!=='1')return false;
  if(maskEdit){
   const [x,y,r,bt]=b.box;
   node.style.left=(x*zoom)+'px';
   node.style.top=(y*zoom)+'px';
   node.style.width=Math.max(2,(r-x)*zoom)+'px';
   node.style.height=Math.max(2,(bt-y)*zoom)+'px';
   node.style.transform='';
   continue;
  }
  applyLiveBubbleNodeStyle(node,b);
 }
 const ovHost=$('imageOverlays');
 const ovList=p.image_overlays||[];
 if(ovHost&&ovHost.children.length===ovList.length){
  for(let i=0;i<ovList.length;i++){
   const ovNode=ovHost.children[i], ovItem=ovList[i];
   if(ovNode&&ovItem&&ovNode.dataset.oid===ovItem.id)applyOverlayNodeStyle(ovNode,ovItem);
  }
 }else if(ovList.length){
  renderImageOverlays();
 }
 if(cropMode){renderCropOverlay();scheduleCropBar()}
 if(typeEditor)syncTypeEditorLayout(typeEditor);
 return true;
}
function scale(value,clientX=null,clientY=null){
 const p=page(), oldScale=zoom, newScale=Math.max(.025,Math.min(5,value));
 if(!p||newScale===oldScale){zoom=newScale;if(!rescaleOverlayInPlace())draw();return}
 const vp=$('viewport'), st=$('stage');
 let anchorX=clientX, anchorY=clientY;
 if(anchorX===null||anchorY===null){
  const vpRect=vp.getBoundingClientRect();
  anchorX=vpRect.left+vpRect.width/2;
  anchorY=vpRect.top+vpRect.height/2;
 }
 const stBefore=st.getBoundingClientRect();
 const imgX=(anchorX-stBefore.left)/oldScale;
 const imgY=(anchorY-stBefore.top)/oldScale;
 zoom=newScale;
 if(!rescaleOverlayInPlace())draw();
 const stAfter=st.getBoundingClientRect();
 vp.scrollLeft+=stAfter.left+imgX*newScale-anchorX;
 vp.scrollTop+=stAfter.top+imgY*newScale-anchorY;
 scheduleMaskBar();
 scheduleTextBar();
}
const maskBar=$('cleanPanel'), maskGrip=$('maskGrip'), maskViewport=$('viewport');
const textBar=$('textBar'), textBarGrip=$('textBarGrip'), tbFont=$('tbFont'), tbColor=$('tbColor'), tbSize=$('tbSize'), tbSizeDec=$('tbSizeDec'), tbSizeInc=$('tbSizeInc');
const tbAlignBtns=Array.from(document.querySelectorAll('#tbAlign [data-tb-align]'));
let barFrame=0,barTarget='',barPin=null,barDrag=null,barTransitionTimer=0;
let textBarFrame=0,textBarTarget='',textBarPin=null,textBarDrag=null,mountedFontsSig='';

function syncFontOptions(force=false){
 const list=availableFonts.length?availableFonts:fonts;
 if(!list.length)return;
 const activeProfile=$('presetSelect')?.value||selectedPreset||Object.keys(fontPresets)[0]||'';
 const sig=list.join('\0')+'\x01'+activeProfile+'\x01'+JSON.stringify(fontPresets);
 if(!force&&sig===mountedFontsSig)return;
 mountedFontsSig=sig;
 const curBubbleFont=bubble()?.font_choice||'';
 if(tbFont){
  const cur=curBubbleFont||tbFont.value;
  fillGroupedFontSelect(tbFont,list,cur,activeProfile,fontPresets);
 }
 const inspFont=$('font');
 if(inspFont){
  const cur=curBubbleFont||inspFont.value;
  fillGroupedFontSelect(inspFont,list,cur,activeProfile,fontPresets);
 }
}

function textBarShouldShow(){
 return !maskEdit&&!cropMode&&!brushMode&&!eraserMode&&!drawFrame&&!compareOriginal&&move&&view==='thai'&&isTextTransform(bubble());
}

function syncTextBarValues(){
 const b=bubble();
 if(!b||!textBar)return;
 const l=b.text_layer||{};
 syncFontOptions();
 if(tbFont){
  const want=b.font_choice||fonts[0]||'';
  setFontSelectValue(tbFont,want);
 }
 if(tbColor){
  const hex=rgb(l.color);
  if(tbColor.value!==hex)tbColor.value=hex;
 }
 const al=l.alignment||'center';
 for(const btnNode of tbAlignBtns){
  const on=btnNode.dataset.tbAlign===al;
  btnNode.classList.toggle('active',on);
  btnNode.setAttribute('aria-pressed',on?'true':'false');
 }
 if(tbSize&&document.activeElement!==tbSize){
  const sz=String(Math.round(l.font_size||24));
  if(tbSize.value!==sz)tbSize.value=sz;
 }
}

function scheduleTextBar(){
 if(textBar&&textBarShouldShow()&&!textBarFrame)textBarFrame=requestAnimationFrame(positionTextBar);
}

function updateTextBarVisibility(){
 if(!textBar)return;
 const show=textBarShouldShow();
 textBar.inert=!show;
 if(!show){
  textBar.classList.remove('visible','dragging-hide');
  textBarTarget='';textBarPin=null;textBarDrag=null;
  return;
 }
 syncTextBarValues();
 scheduleTextBar();
}

let vpRectCache=null, topBarBottomCache=0;
const barSizeCache={mask:null,text:null,crop:null,brush:null,eraser:null};
function getViewportRect(force=false){
 if(!force&&vpRectCache&&vpRectCache.width>0&&vpRectCache.height>0)return vpRectCache;
 vpRectCache=maskViewport.getBoundingClientRect();
 const topEl=$('topBar');
 topBarBottomCache=topEl?topEl.getBoundingClientRect().bottom:(vpRectCache.top+44);
 return vpRectCache;
}
function invalidateViewportRectCache(){vpRectCache=null;topBarBottomCache=0}
window.addEventListener('resize',()=>{invalidateViewportRectCache();updateOverscrollPadding();scheduleMaskBar();scheduleTextBar();scheduleCropBar();scheduleBrushBar();scheduleEraserBadge();scheduleOverlayBar();if(motionBlurModalOpen)scheduleMotionBlurModalPos()},{passive:true});

function positionTextBar(){
 textBarFrame=0;
 if(!textBar||!textBarShouldShow())return;
 const target=JSON.stringify([key,n,id]);
 const changed=target!==textBarTarget;
 if(changed){textBarPin=null;textBarDrag=null}
 const vp=textBarDrag?.viewport||getViewportRect();
 const width=textBarDrag?.width??barSizeCache.text?.width??textBar.offsetWidth;
 const height=textBarDrag?.height??barSizeCache.text?.height??textBar.offsetHeight;
 const clamp=(v,min,max)=>Math.max(min,Math.min(v,max));
 let x,y;
 if(textBarPin){x=textBarPin.x;y=textBarPin.y}
 else{
  const anchor=$('overlay').querySelector('.bubble.selected')?.getBoundingClientRect();
  if(!anchor)return;
  x=(anchor.left+anchor.right-width)/2;
  y=anchor.bottom+76;
  if(y+height>vp.bottom-56&&anchor.top-76-height>=vp.top+52)y=anchor.top-76-height;
 }
 x=clamp(x,textBarPin?8:vp.left+8,(textBarPin?innerWidth:vp.right)-width-8);
 y=clamp(y,textBarPin?8:vp.top+8,(textBarPin?innerHeight:vp.bottom)-height-8);
 textBarTarget=target;
 textBar.style.transform='translate3d('+Math.round(x)+'px,'+Math.round(y)+'px,0)';
 textBar.classList.add('visible');
}

textBarGrip.onpointerdown=e=>{
 if(e.button!==0||!textBarShouldShow())return;
 const rect=textBar.getBoundingClientRect(), viewport=maskViewport.getBoundingClientRect();
 textBarDrag={id:e.pointerId,viewport,width:rect.width,height:rect.height,dx:e.clientX-rect.left,dy:e.clientY-rect.top};
 textBarPin={x:rect.left,y:rect.top};
 textBarGrip.setPointerCapture(e.pointerId);e.preventDefault();
 scheduleTextBar();
};
textBarGrip.onpointermove=e=>{
 if(textBarDrag?.id!==e.pointerId)return;
 textBarPin={x:e.clientX-textBarDrag.dx,y:e.clientY-textBarDrag.dy};
 scheduleTextBar();
};
textBarGrip.onlostpointercapture=()=>{textBarDrag=null;scheduleTextBar()};

function applyTypographyFont(b,fontVal){
 if(!b||!fontVal)return;
 const targets=getSelectedBubbles();
 const list=targets.length>1?targets:[b];
 if(list.length===1&&hasActiveTextSelection()&&textSel.bubbleId===b.id){
  applyInlineSpanFont(b,fontVal);
  return;
 }
 const activeP=$('presetSelect')?.value||selectedPreset;
 if(list.length>1){
  const before=captureGroupProps(list);
  const items=[];
  for(const item of list){
   item.font_choice=fontVal;
   if(item.text_layer)item.text_layer.font_choice=fontVal;
   items.push(activeP?{id:item.id,font_choice:fontVal,font_preset:activeP}:{id:item.id,font_choice:fontVal});
  }
  setFontSelectValue($('font'),fontVal);
  setFontSelectValue(tbFont,fontVal);
  pushHistoryEntry(before,captureGroupProps(list),'เปลี่ยนฟอนต์ ('+list.length+' กรอบ)');
  queueBatchEdit(items);run(flush);
  applyLiveBubblesStyle(list);
  return;
 }
 const before=captureGroupProps([b]);
 b.font_choice=fontVal;
 if(b.text_layer)b.text_layer.font_choice=fontVal;
 setFontSelectValue($('font'),fontVal);
 setFontSelectValue(tbFont,fontVal);
 pushHistoryEntry(before,captureGroupProps([b]),'เปลี่ยนฟอนต์');
 queueEdit(activeP?{font_choice:fontVal,font_preset:activeP}:{font_choice:fontVal});run(flush);
 applyLiveBubbleStyle();
}
let textSel=null, inlineEditId='', inlineSelBound=false, spanColorBefore=null;
let restoringInlineSel=false, inlineSelPreserveUntil=0;
function markPreserveInlineSel(ms=10000){
 if(hasActiveTextSelection())inlineSelPreserveUntil=performance.now()+ms;
}
const MIN_FONT_SIZE=6, MAX_FONT_SIZE=1000, BASE_SIZE_SLIDER_MAX=300;
function syncSizeControls(val,{skipActiveNum=false,skipActiveTb=false,skipActiveSlider=false}={}){
 const v=Math.max(MIN_FONT_SIZE,Math.min(MAX_FONT_SIZE,Math.round(Number(val)||24)));
 const sEl=$('size');
 if(sEl){
  const needMax=v>BASE_SIZE_SLIDER_MAX?Math.min(MAX_FONT_SIZE,Math.ceil(v/50)*50):BASE_SIZE_SLIDER_MAX;
  if(Number(sEl.max)!==needMax)sEl.max=String(needMax);
  if(!skipActiveSlider||document.activeElement!==sEl)sEl.value=String(v);
 }
 const vEl=$('sizeValue');
 if(vEl&&(!skipActiveNum||document.activeElement!==vEl))vEl.value=String(v);
 if(tbSize&&(!skipActiveTb||document.activeElement!==tbSize))tbSize.value=String(v);
 return v;
}
function isInlineStyleControlActive(){
 if(performance.now()<inlineSelPreserveUntil||sliderDragging||tbSizeHold)return true;
 const ae=document.activeElement;
 if(!ae)return false;
 if(ae.id==='font'||ae.id==='size'||ae.id==='sizeValue'||ae.id==='ink'||ae.id==='tbFont'||ae.id==='tbSize'||ae.id==='tbColor'||ae.id==='tbSizeDec'||ae.id==='tbSizeInc')return true;
 return !!(textBar&&textBar.contains(ae));
}
function cleanSpanSize(val){
 if(val===null||val===undefined||val===''||typeof val==='boolean')return null;
 const n=Number(val);
 if(!Number.isFinite(n))return null;
 const c=Math.max(MIN_FONT_SIZE,Math.min(MAX_FONT_SIZE,n));
 return Math.abs(c-Math.round(c))<1e-6?Math.round(c):Math.round(c*100)/100;
}
function cleanSpanFont(val){
 if(typeof val!=='string')return null;
 const s=val.trim();
 return s||null;
}
function normalizeColorSpans(raw,textLen=null){
 if(!Array.isArray(raw)||!raw.length)return [];
 const limit=(typeof textLen==='number'&&Number.isFinite(textLen))?Math.max(0,Math.floor(textLen)):null;
 if(limit!==null&&limit<=0)return [];
 const parsed=[];
 const ptsSet=new Set();
 for(const item of raw){
  if(!item||typeof item!=='object')continue;
  let st=Math.round(Number(item.start)), en=Math.round(Number(item.end));
  if(!Number.isFinite(st)||!Number.isFinite(en))continue;
  if(limit!==null){st=Math.max(0,Math.min(limit,st));en=Math.max(0,Math.min(limit,en))}
  else{st=Math.max(0,st);en=Math.max(0,en)}
  if(en<=st)continue;
  const props={};
  let hasAny=false;
  if('color' in item){
   if(item.color===null||item.color===''){props.color=null;hasAny=true}
   else if(Array.isArray(item.color)||typeof item.color==='string'){
    const sRaw=typeof item.color==='string'?item.color.trim().replace(/^#/,''):'';
    if(Array.isArray(item.color)&&item.color.length>=3 || /^[0-9a-fA-F]{3}([0-9a-fA-F]{3})?$/.test(sRaw)){
     props.color=rgbToHexUpper(hexToRgb(item.color)).toLowerCase();
     hasAny=true;
    }
   }
  }
  if('size' in item){
   if(item.size===null||item.size===''){props.size=null;hasAny=true}
   else{
    const sz=cleanSpanSize(item.size);
    if(sz!==null){props.size=sz;hasAny=true}
   }
  }
  if('font' in item){
   if(item.font===null||item.font===''){props.font=null;hasAny=true}
   else{
    const fn=cleanSpanFont(item.font);
    if(fn!==null){props.font=fn;hasAny=true}
   }
  }
  if(!hasAny)continue;
  parsed.push([st,en,props]);
  ptsSet.add(st);ptsSet.add(en);
 }
 if(!parsed.length||ptsSet.size<2)return [];
 const pts=Array.from(ptsSet).sort((a,b)=>a-b);
 const out=[];
 for(let i=0;i<pts.length-1;i++){
  const a=pts[i], b=pts[i+1];
  if(b<=a)continue;
  const acc={};
  for(const [s,e,props] of parsed){
   if(s<=a&&e>=b){
    if('color' in props){if(props.color===null)delete acc.color;else acc.color=props.color}
    if('size' in props){if(props.size===null)delete acc.size;else acc.size=props.size}
    if('font' in props){if(props.font===null)delete acc.font;else acc.font=props.font}
   }
  }
  if(!('color' in acc)&&!('size' in acc)&&!('font' in acc))continue;
  const entry={start:a,end:b};
  if('color' in acc)entry.color=acc.color;
  if('size' in acc)entry.size=acc.size;
  if('font' in acc)entry.font=acc.font;
  const prev=out.length?out[out.length-1]:null;
  if(prev&&prev.end===a&&prev.color===entry.color&&prev.size===entry.size&&prev.font===entry.font){
   prev.end=b;
  }else{
   out.push(entry);
  }
 }
 return out;
}
function cloneColorSpans(raw,textLen=null){
 return normalizeColorSpans(raw,textLen).map(sp=>{
  const o={start:sp.start,end:sp.end};
  if('color' in sp)o.color=sp.color;
  if('size' in sp)o.size=sp.size;
  if('font' in sp)o.font=sp.font;
  return o;
 });
}
function mapRangeBetweenTexts(srcText,dstText,start,end){
 const sText=String(srcText||''), dText=String(dstText||'');
 if(!dText||end<=start)return null;
 if(sText===dText){
  const a=Math.max(0,Math.min(dText.length,start)), b=Math.max(0,Math.min(dText.length,end));
  return b>a?[a,b]:null;
 }
 const sNon=[], dNon=[];
 for(let i=0;i<sText.length;i++)if(!/\s/.test(sText[i]))sNon.push(i);
 for(let i=0;i<dText.length;i++)if(!/\s/.test(dText[i]))dNon.push(i);
 if(sNon.length&&sNon.length===dNon.length){
  let first=-1, last=-1;
  for(let k=0;k<sNon.length;k++){
   if(sNon[k]>=start&&sNon[k]<end){
    if(first<0)first=k;
    last=k;
   }
  }
  if(first>=0&&last>=first)return [dNon[first],dNon[last]+1];
 }
 const a=Math.max(0,Math.min(dText.length,start)), b=Math.max(0,Math.min(dText.length,end));
 return b>a?[a,b]:null;
}
function remapColorSpans(raw,oldText,newText){
 const o=String(oldText||''), nw=String(newText||'');
 if(!Array.isArray(raw)||!raw.length||!nw)return [];
 const clean=normalizeColorSpans(raw,o.length||null);
 if(!clean.length)return [];
 if(o===nw)return clean;
 let pre=0, maxPre=Math.min(o.length,nw.length);
 while(pre<maxPre&&o[pre]===nw[pre])pre++;
 let suf=0, maxSuf=Math.min(o.length-pre,nw.length-pre);
 while(suf<maxSuf&&o[o.length-1-suf]===nw[nw.length-1-suf])suf++;
 const oldTail=o.length-suf, delta=nw.length-o.length;
 const mapP=(pos,isEnd)=>{
  if(pos<=pre)return pos;
  if(pos>=oldTail)return pos+delta;
  return isEnd?Math.max(pre,Math.min(nw.length,pre+Math.max(0,delta))):pre;
 };
 const adj=[];
 for(const sp of clean){
  const ns=mapP(sp.start,false), ne=mapP(sp.end,true);
  if(ne>ns){
   const e={start:ns,end:ne};
   if('color' in sp)e.color=sp.color;
   if('size' in sp)e.size=sp.size;
   if('font' in sp)e.font=sp.font;
   adj.push(e);
  }
 }
 return normalizeColorSpans(adj,nw.length);
}
function hasActiveTextSelection(){
 return !!(textSel&&textSel.bubbleId&&textSel.bubbleId===id&&textSel.end>textSel.start);
}
function getSelectionStyleAt(b,selRange=null){
 const l=b?.text_layer||{};
 const baseColor=rgb(l.color);
 const baseSize=Math.max(MIN_FONT_SIZE,Math.min(MAX_FONT_SIZE,Math.round(Number(l.font_size)||24)));
 const baseFont=b?.font_choice||fonts[0]||'';
 const sr=selRange||textSel;
 if(!b||!sr||sr.end<=sr.start)return {color:baseColor,size:baseSize,font:baseFont};
 const txt=String(l.text||b.translation||'');
 const spans=normalizeColorSpans(l.color_spans,txt.length);
 let color=baseColor, size=baseSize, font=baseFont;
 for(const sp of spans){
  if(sp.start<=sr.start&&sp.end>sr.start){
   if(sp.color)color=sp.color;
   if(sp.size!=null)size=sp.size;
   if(sp.font)font=sp.font;
   break;
  }
  if(sp.end>sr.start&&sp.start<sr.end){
   if(sp.color&&color===baseColor)color=sp.color;
   if(sp.size!=null&&size===baseSize)size=sp.size;
   if(sp.font&&font===baseFont)font=sp.font;
  }
 }
 return {color,size,font};
}
function syncControlsForTextSelection(){
 const b=bubble();
 if(!b)return;
 const st=hasActiveTextSelection()?getSelectionStyleAt(b):getSelectionStyleAt(b,{start:0,end:0});
 syncSizeControls(st.size,{skipActiveSlider:true,skipActiveNum:true,skipActiveTb:true});
 if(st.font){
  if($('font')&&document.activeElement!==$('font'))setFontSelectValue($('font'),st.font);
  if(tbFont&&document.activeElement!==tbFont)setFontSelectValue(tbFont,st.font);
 }
 const hexLow=String(st.color||'#000000').toLowerCase();
 if($('ink')&&document.activeElement!==$('ink')&&$('ink').value!==hexLow)$('ink').value=hexLow;
 if(tbColor&&document.activeElement!==tbColor&&tbColor.value!==hexLow)tbColor.value=hexLow;
}
function clearTextSelection(){
 textSel=null;
 spanColorBefore=null;
 inlineSelPreserveUntil=0;
 syncControlsForTextSelection();
}
function syncClearColorSpansUi(l){
 const btnEl=$('clearColorSpansBtn');
 if(btnEl)btnEl.hidden=!(Array.isArray(l?.color_spans)&&l.color_spans.length>0);
}
function captureThaiSelection(){
 const ta=$('thai'), b=bubble();
 if(!ta||!b){if(textSel?.source==='thai'){textSel=null;syncControlsForTextSelection()}return}
 const s=ta.selectionStart, e=ta.selectionEnd;
 if(typeof s==='number'&&typeof e==='number'&&e>s){
  const l=b.text_layer||{};
  const dispText=String(l.text||b.translation||'');
  const mapped=mapRangeBetweenTexts(ta.value,dispText,s,e);
  if(mapped&&mapped[1]>mapped[0]){
   textSel={bubbleId:b.id,start:mapped[0],end:mapped[1],source:'thai'};
   syncControlsForTextSelection();
   return;
  }
 }
 if(textSel&&textSel.source==='thai'){textSel=null;syncControlsForTextSelection()}
}
function restoreInlineDomSelection(fillLabel,start,end){
 if(!fillLabel||end<=start)return;
 const tw=document.createTreeWalker(fillLabel,NodeFilter.SHOW_TEXT);
 let acc=0, sNode=null, sOff=0, eNode=null, eOff=0, cur;
 while((cur=tw.nextNode())){
  const len=cur.nodeValue.length;
  if(!sNode&&start>=acc&&start<=acc+len){sNode=cur;sOff=start-acc}
  if(!eNode&&end>=acc&&end<=acc+len){eNode=cur;eOff=end-acc;break}
  acc+=len;
 }
 if(sNode&&eNode){
  try{
   const rng=document.createRange();
   rng.setStart(sNode,sOff);
   rng.setEnd(eNode,eOff);
   const sel=window.getSelection();
   if(sel){sel.removeAllRanges();sel.addRange(rng)}
  }catch{}
 }
}
function captureInlineDomSelection(){
 if(!inlineEditId||restoringInlineSel)return;
 const node=$('overlay')?.querySelector('.bubble[data-id="'+CSS.escape(inlineEditId)+'"]');
 const fill=node?.querySelector('.txt-fill');
 if(!fill)return;
 const sel=window.getSelection();
 if(!sel||sel.rangeCount===0||sel.isCollapsed){
  if(isInlineStyleControlActive())return;
  if(textSel&&textSel.source==='inline'){textSel=null;syncControlsForTextSelection()}
  return;
 }
 const rng=sel.getRangeAt(0);
 if(!fill.contains(rng.startContainer)||!fill.contains(rng.endContainer))return;
 const tw=document.createTreeWalker(fill,NodeFilter.SHOW_TEXT);
 let acc=0, st=-1, en=-1, cur;
 while((cur=tw.nextNode())){
  const len=cur.nodeValue.length;
  if(cur===rng.startContainer)st=acc+rng.startOffset;
  if(cur===rng.endContainer)en=acc+rng.endOffset;
  acc+=len;
 }
 if(st>=0&&en>st){
  textSel={bubbleId:inlineEditId,start:st,end:en,source:'inline'};
  syncControlsForTextSelection();
 }else if(textSel&&textSel.source==='inline'&&!isInlineStyleControlActive()){
  textSel=null;
  syncControlsForTextSelection();
 }
}
function onInlineSelectionChange(){
 if(!inlineEditId||restoringInlineSel)return;
 captureInlineDomSelection();
}
function enterInlineSelectMode(bid){
 if(!bid||maskEdit||cropMode||brushMode||eraserMode||drawFrame)return;
 if(inlineEditId&&inlineEditId!==bid)exitInlineSelectMode();
 const b=page()?.bubbles.find(x=>x.id===bid);
 if(!b||!isTextTransform(b))return;
 if(id!==bid||selectedIds.size!==1)setSingleSelection(bid);
 inlineEditId=bid;
 const node=$('overlay')?.querySelector('.bubble[data-id="'+CSS.escape(bid)+'"]');
 if(node)node.classList.add('inline-select');
 if(!inlineSelBound){
  document.addEventListener('selectionchange',onInlineSelectionChange);
  inlineSelBound=true;
 }
 info('โหมดคลุมดำคำบนภาพ — ลากคลุมคำแล้วเปลี่ยนสี ฟอนต์ หรือขนาดได้ทันที · Alt+คลิก ดูดสี (กด Esc เพื่อออก)');
}
function exitInlineSelectMode(){
 if(!inlineEditId)return;
 const prev=inlineEditId;
 inlineEditId='';
 inlineSelPreserveUntil=0;
 if(inlineSelBound){
  document.removeEventListener('selectionchange',onInlineSelectionChange);
  inlineSelBound=false;
 }
 const node=$('overlay')?.querySelector('.bubble[data-id="'+CSS.escape(prev)+'"]');
 if(node)node.classList.remove('inline-select');
 if(textSel&&textSel.source==='inline')textSel=null;
 try{const sel=window.getSelection();if(sel&&sel.rangeCount)sel.removeAllRanges()}catch{}
 syncSelectionHandlesOnly();
 syncControlsForTextSelection();
}
// === Photoshop-style Type Tool (Shortcut T): Direct On-Canvas Text Editing (60fps) ===
function computeTypeEditorTextColorAndShadow(l){
 const co=l?.color_overlay, grad=l?.gradient, st=l?.stroke;
 let colRgb=Array.isArray(l?.color)&&l.color.length===3?l.color:[0,0,0];
 if(co&&co.enabled&&Array.isArray(co.color)&&co.color.length===3)colRgb=co.color;
 else if(grad&&grad.enabled&&Array.isArray(grad.stops)&&grad.stops.length&&Array.isArray(grad.stops[0]?.color))colRgb=grad.stops[0].color;
 const color=rgb(colRgb);
 let textShadow='';
 if(st&&st.enabled&&Array.isArray(st.color)&&st.color.length===3){
  const sc=rgb(st.color);
  textShadow=`1px 0 0 ${sc},-1px 0 0 ${sc},0 1px 0 ${sc},0 -1px 0 ${sc}`;
 }else{
  const lum=0.299*colRgb[0]+0.587*colRgb[1]+0.114*colRgb[2];
  if(lum>215)textShadow='0 0 2px rgba(0,0,0,.65)';
 }
 return {color,textShadow};
}
function syncTypeEditorLayout(ed=typeEditor){
 if(!ed||!ed.el)return;
 const p=pages[ed.pageIdx];
 const b=p?.bubbles.find(x=>x.id===ed.id);
 if(!b)return;
 const fs=Number(b.text_layer?.font_size)||24;
 const lineCount=Math.max(1,String(ed.el.value||'').split('\n').length);
 const padY=Math.max(2,Math.ceil(fs*0.25*zoom));
 const hPx=Math.ceil(lineCount*fs*1.2*zoom+padY*2);
 ed.el.style.paddingTop=padY+'px';
 ed.el.style.paddingBottom=padY+'px';
 ed.el.style.height=hPx+'px';
}
function enterTypeMode(){
 if(!page()){info('เปิดโปรเจกต์ก่อนใช้เครื่องมือแก้ไขข้อความ (T)','','error');return}
 closeSfxMenu();
 cancelEyedropper();
 exitGradDragPicker(false);
 releaseAltEyedropper();
 releaseAltDuplicate();
 if(gradModalOpen)closeGradModal(false);
 if(strokeModalOpen)closeStrokeModal(false);
 if(outerGlowModalOpen)closeOuterGlowModal(false);
 if(colorOverlayModalOpen)closeColorOverlayModal(false);
 if(motionBlurModalOpen)closeMotionBlurModal(false);
 exitInlineSelectMode();
 clearTextSelection();
 if(cropMode)cancelCropMode(true);
 if(brushMode)exitBrushMode(false,true);
 if(eraserMode)exitEraserMode(false,true);
 if(maskEdit)cancelMaskEdit(true);
 if(selectedOverlayId)clearOverlaySelection(true);
 drawFrame=false;
 move=false;
 compareOriginal=false;
 typeMode=true;
 const needViewSwitch=(view!=='thai');
 if(needViewSwitch)view='thai';
 bars();
 if(needViewSwitch){
  image();
  if(!syncOverlayModeState())draw();
 }else{
  syncSelectionHandlesOnly();
 }
 updateCursor();
 info('โหมดแก้ไขข้อความ (T) — คลิกข้อความเพื่อแก้ทันที หรือคลิกที่ว่างสร้างกรอบใหม่ · Enter ขึ้นบรรทัด · Ctrl+Enter/Esc บันทึก','','success');
}
async function exitTypeMode(commit=true,silent=false){
 if(!typeMode&&!typeEditor)return;
 if(typeEditor)await closeTypeEditor(commit);
 typeMode=false;
 const ov=$('overlay');
 if(ov){
  ov.querySelectorAll('.type-inline-editor').forEach(elNode=>elNode.remove());
  ov.querySelectorAll('.bubble.type-editing').forEach(node=>node.classList.remove('type-editing'));
 }
 bars();
 syncSelectionHandlesOnly();
 updateCursor();
 if(!silent)info('ออกจากโหมดแก้ไขข้อความ (T) แล้ว','','success');
}
async function toggleTypeTool(){
 if(!page()){info('เปิดโปรเจกต์ก่อนใช้เครื่องมือแก้ไขข้อความ (T)','','error');return}
 if(typeMode){await exitTypeMode(true,false);return}
 enterTypeMode();
}
async function openTypeEditorForBubble(bid,opts={}){
 if(!bid||!page())return;
 const isNew=!!opts.isNew;
 const prevSelectedId=opts.prevSelectedId||'';
 if(typeEditor){
  if(typeEditor.id===bid&&typeEditor.el?.isConnected){
   typeEditor.el.focus({preventScroll:true});
   return;
  }
  await closeTypeEditor(true);
 }
 const p=page();
 const idx=p.bubbles.findIndex(x=>x.id===bid);
 const b=idx>=0?p.bubbles[idx]:null;
 if(!b)return;
 if(id!==bid||selectedIds.size!==1)selectBubble(bid,false);
 const node=$('overlay')?.querySelector('.bubble[data-id="'+CSS.escape(bid)+'"]');
 if(!node)return;
 const beforeSnap=isNew?null:captureTextEditSnap(b);
 const prevLayer=b.text_layer||{};
 const hadBox=!isNew&&!!(prevLayer&&(prevLayer.editor_box||prevLayer.box)&&prevLayer.font_size);
 let createdTempLayer=false;
 if(!b.text_layer||!b.text_layer.font_size||!(b.text_layer.editor_box||b.text_layer.box)){
  createdTempLayer=true;
  const fs=Number(prevLayer.font_size)||24;
  b.text_layer=Object.assign({},prevLayer,{
   text:String(prevLayer.text||b.translation||''),
   font_size:fs,
   alignment:prevLayer.alignment||'center',
   color:Array.isArray(prevLayer.color)&&prevLayer.color.length===3?[...prevLayer.color]:[0,0,0],
   rotation:Number(prevLayer.rotation)||0,
   editor_box:[...b.box],
   box:[...b.box],
   bubble_box:[...b.box]
  });
 }
 const l=b.text_layer;
 const rect=bounds(b);
 const rotDeg=Number(l.rotation)||0;
 node.style.left=rect[0]*zoom+'px';
 node.style.top=rect[1]*zoom+'px';
 node.style.width=Math.max(2,(rect[2]-rect[0])*zoom)+'px';
 node.style.height=Math.max(2,(rect[3]-rect[1])*zoom)+'px';
 node.style.fontSize=(l.font_size||24)*zoom+'px';
 node.style.fontFamily=family(b.font_choice);
 node.style.textAlign=l.alignment||'center';
 node.style.transform=Math.abs(rotDeg)>=0.01?('rotate('+rotDeg+'deg)'):'';
 node.classList.add('view-thai','type-editing');
 node.querySelectorAll('.type-inline-editor').forEach(x=>x.remove());
 const ta=document.createElement('textarea');
 ta.className='type-inline-editor';
 ta.spellcheck=false;
 ta.setAttribute('aria-label','แก้ไขข้อความบนภาพ');
 const initVal=String(l.text||b.translation||'');
 ta.value=initVal;
 const {color,textShadow}=computeTypeEditorTextColorAndShadow(l);
 ta.style.color=color;
 ta.style.textShadow=textShadow;
 node.append(ta);
 const ed={
  id:bid,
  idx,
  el:ta,
  node,
  isNew,
  prevSelectedId,
  beforeSnap,
  initialText:initVal,
  createdTempLayer,
  hadBox,
  committing:false,
  pageIdx:n,
  projKey:key
 };
 typeEditor=ed;
 syncTypeEditorLayout(ed);
 ta.addEventListener('input',()=>{
  if(!typeEditor||typeEditor.el!==ta)return;
  const curP=pages[ed.pageIdx];
  const curB=curP?.bubbles.find(x=>x.id===bid);
  if(!curB)return;
  if(!curB.text_layer)curB.text_layer={};
  const prevRaw=String(curB.text_layer.text||curB.translation||'');
  const nextVal=ta.value;
  curB.translation=nextVal;
  curB.text_layer.text=nextVal;
  curB.ocr_low_conf=false;
  if(Array.isArray(curB.text_layer.color_spans)&&curB.text_layer.color_spans.length){
   curB.text_layer.color_spans=remapColorSpans(curB.text_layer.color_spans,prevRaw,nextVal);
   syncClearColorSpansUi(curB.text_layer);
  }
  if(expandBoxToFitActualText(curB)){
   const nr=bounds(curB);
   node.style.left=nr[0]*zoom+'px';
   node.style.top=nr[1]*zoom+'px';
   node.style.width=Math.max(2,(nr[2]-nr[0])*zoom)+'px';
   node.style.height=Math.max(2,(nr[3]-nr[1])*zoom)+'px';
  }
  syncTypeEditorLayout(ed);
  const thaiEl=$('thai');
  if(thaiEl&&thaiEl.value!==nextVal)thaiEl.value=nextVal;
  updateSidebarBubbleRow(curB,ed.idx);
 });
 ta.addEventListener('keydown',e=>{
  if(e.isComposing||e.keyCode===229)return;
  const code=shortcutCode(e);
  const mod=e.ctrlKey||e.metaKey;
  if(code==='Escape'){
   e.preventDefault();
   e.stopPropagation();
   run(()=>closeTypeEditor(true));
   return;
  }
  if((code==='Enter'||code==='NumpadEnter')&&mod&&!e.altKey){
   e.preventDefault();
   e.stopPropagation();
   run(()=>closeTypeEditor(true));
   return;
  }
  if(!mod&&!e.altKey){
   e.stopPropagation();
  }
 });
 ta.addEventListener('blur',()=>{
  if(typeEditor&&typeEditor.el===ta&&!typeEditor.committing){
   run(()=>closeTypeEditor(true));
  }
 });
 ta.focus({preventScroll:true});
 const len=ta.value.length;
 try{ta.setSelectionRange(len,len)}catch{}
}
async function closeTypeEditor(commit=true){
 if(!typeEditor||typeEditor.committing)return typeCommitChain;
 const ed=typeEditor;
 ed.committing=true;
 typeEditor=null;
 const val=ed.el?ed.el.value:'';
 if(ed.el)ed.el.remove();
 if(ed.node)ed.node.classList.remove('type-editing');
 const work=(async()=>{
  const p=pages[ed.pageIdx];
  const b=p?.bubbles.find(x=>x.id===ed.id);
  if(ed.isNew&&(!commit||!val.trim())){
   if(ed.node&&ed.node.isConnected)ed.node.remove();
   if(p){
    p.bubbles=p.bubbles.filter(x=>x.id!==ed.id);
   }
   const restoreSel=(ed.prevSelectedId&&p?.bubbles.some(x=>x.id===ed.prevSelectedId))?ed.prevSelectedId:(p?.bubbles[0]?.id||'');
   setSingleSelection(restoreSel);
   try{
    const res=await api(ed.projKey+'/page/'+ed.pageIdx+'/delete_bubbles',{ids:[ed.id]});
    if(key===ed.projKey&&res?.page){
     normalizePageBubbleCoords(res.page);
     pages[ed.pageIdx]=res.page;
    }
   }catch{}
   if(key===ed.projKey&&n===ed.pageIdx){
    pruneSelection();
    if(!bubble()&&page()?.bubbles.length)setSingleSelection(page().bubbles[0].id);
    sidebar();inspect();syncSelectionVisuals([id]);
   }
   return;
  }
  if(!ed.isNew&&val===ed.initialText){
   if(ed.createdTempLayer&&b)b.text_layer={};
   if(b&&ed.node?.isConnected)applyLiveBubbleNodeStyle(ed.node,b);
   return;
  }
  if(!commit||!b){
   return;
  }
  b.translation=val;
  b.text_layer=b.text_layer||{};
  b.text_layer.text=val;
  const expanded=!!val.trim()&&expandBoxToFitActualText(b);
  if(ed.node?.isConnected){
   const stInfo=statusOf(b);
   ed.node.classList.remove('st-low','st-untranslated','st-ready');
   ed.node.classList.add(stInfo.cls);
   applyLiveBubbleNodeStyle(ed.node,b);
  }
  if(!updateSidebarBubbleRow(b,ed.idx))sidebar();
  const thaiEl=$('thai');
  if(thaiEl&&document.activeElement!==thaiEl&&thaiEl.value!==val)thaiEl.value=val;
  syncClearColorSpansUi(b.text_layer);
  updateCoordInfo();
  let payload;
  if(!val.trim()){
   b.text_layer={};
   payload={id:b.id,translation:''};
  }else{
   const mergedToSingleLine=ed.initialText.includes('\n')&&!val.trim().includes('\n');
   payload={id:b.id,translation:val};
   if(mergedToSingleLine)payload.prefer_single_line=true;
   if(!ed.isNew&&ed.hadBox)payload.preserve_style=true;
   if(ed.isNew||expanded||ed.createdTempLayer)payload.box=bounds(b);
   if(ed.isNew||ed.createdTempLayer){
    payload.font_size=Number(b.text_layer.font_size)||24;
    payload.alignment=b.text_layer.alignment||'center';
    payload.color=Array.isArray(b.text_layer.color)?b.text_layer.color:[0,0,0];
   }
   if(val.trim().includes('\n')){payload.wrapped=val.trim();payload.manual_newlines=true}
   else if(mergedToSingleLine){payload.manual_newlines=false}
   if(Array.isArray(b.text_layer.color_spans)&&b.text_layer.color_spans.length){
    payload.color_spans=b.text_layer.color_spans;
   }
  }
  const res=await api(ed.projKey+'/page/'+ed.pageIdx+'/edit',payload);
  if(key===ed.projKey&&res?.page){
   reconcileEditedPageInPlace(ed.pageIdx,res.page,[ed.id]);
   if(ed.pageIdx===n&&id===ed.id&&document.activeElement!==$('thai'))inspect();
   const savedB=pages[ed.pageIdx]?.bubbles.find(x=>x.id===ed.id);
   if(savedB){
    if(ed.isNew){
     const sIdx=pages[ed.pageIdx].bubbles.findIndex(x=>x.id===ed.id);
     pushHistoryEntry(
      {deleteBubbleIds:[ed.id]},
      {restoreBubbles:[{index:sIdx,bubble:JSON.parse(JSON.stringify(savedB)),mask:null,patches:[]}]},
      'สร้างกรอบข้อความใหม่'
     );
    }else if(ed.beforeSnap){
     pushHistoryEntry(ed.beforeSnap,captureTextEditSnap(savedB),'แก้ไขข้อความบนภาพ');
    }
   }
  }
 })();
 typeCommitChain=typeCommitChain.catch(()=>{}).then(()=>work);
 return typeCommitChain;
}
async function createTypeBoxAtPoint(px,py){
 const p=page();
 if(!p||!key)return;
 const prevSelId=id;
 const W=p.width, H=p.height;
 const bw=Math.min(W,Math.max(140,Math.min(240,Math.round(W*0.28))));
 const bh=Math.min(H,84);
 let x0=Math.round(px-bw/2), y0=Math.round(py-bh/2);
 x0=Math.max(0,Math.min(Math.max(0,W-bw),x0));
 y0=Math.max(0,Math.min(Math.max(0,H-bh),y0));
 const box=[x0,y0,Math.min(W,x0+bw),Math.min(H,y0+bh)];
 const res=await api(key+'/page/'+n+'/add_bubble',{box});
 if(!res||!res.page||!res.id)return;
 normalizePageBubbleCoords(res.page);
 pages[n]=res.page;
 const newIdx=pages[n].bubbles.findIndex(x=>x.id===res.id);
 const newB=newIdx>=0?pages[n].bubbles[newIdx]:null;
 if(!newB)return;
 setSingleSelection(res.id);
 const ov=$('overlay');
 if(ov&&ov.children.length===pages[n].bubbles.length-1){
  const showText=!maskEdit&&(view==='thai'||compareOriginal);
  const div=createBubbleElement(newB,newIdx,showText,false);
  div.classList.add('selected');
  ov.querySelectorAll('.bubble.selected').forEach(x=>{if(x.dataset.id!==res.id)x.classList.remove('selected')});
  ov.append(div);
  sidebar();
  inspect();
 }else{
  sidebar();inspect();draw();
 }
 await openTypeEditorForBubble(res.id,{isNew:true,prevSelectedId:prevSelId});
}
function applyInlineSpanColor(b,hexVal,commit=false,flushNow=false){
 if(!b||!hexVal||!hasActiveTextSelection()||textSel.bubbleId!==b.id)return false;
 const l=b.text_layer||(b.text_layer={});
 const txt=String(l.text||b.translation||'');
 if(!txt.length)return false;
 const hexLower=rgbToHexUpper(hexToRgb(hexVal)).toLowerCase();
 if(!spanColorBefore)spanColorBefore=captureStyle(b);
 const merged=normalizeColorSpans([...cloneColorSpans(l.color_spans,txt.length),{start:textSel.start,end:textSel.end,color:hexLower}],txt.length);
 l.color_spans=merged;
 if($('ink')&&$('ink').value!==hexLower)$('ink').value=hexLower;
 if(tbColor&&tbColor.value!==hexLower)tbColor.value=hexLower;
 syncClearColorSpansUi(l);
 applyLiveBubbleStyle();
 if(commit){
  const before=spanColorBefore;
  spanColorBefore=null;
  pushStyleHistory(before,captureStyle(b),'เปลี่ยนสีเฉพาะคำ');
  queueEdit({color_spans:merged});
  if(flushNow)run(flush);
 }
 return true;
}
function applyInlineSpanFont(b,fontVal,selOverride=null){
 const sr=selOverride||(hasActiveTextSelection()&&textSel.bubbleId===b?.id?textSel:null);
 if(!b||!fontVal||!sr||sr.end<=sr.start)return false;
 const l=b.text_layer||(b.text_layer={});
 const txt=String(l.text||b.translation||'');
 if(!txt.length)return false;
 family(fontVal);
 const before=captureStyle(b);
 const baseFont=b.font_choice||fonts[0]||'';
 const patchFont=(fontVal===baseFont)?null:fontVal;
 const merged=normalizeColorSpans([...cloneColorSpans(l.color_spans,txt.length),{start:sr.start,end:sr.end,font:patchFont}],txt.length);
 l.color_spans=merged;
 setFontSelectValue($('font'),fontVal);
 setFontSelectValue(tbFont,fontVal);
 syncClearColorSpansUi(l);
 pushStyleHistory(before,captureStyle(b),'เปลี่ยนฟอนต์เฉพาะคำ');
 queueEdit({color_spans:merged});
 run(flush);
 applyLiveBubbleStyle();
 return true;
}
function applyInlineSpanSize(b,rawVal,commit=false,beforeSnap=null,flushNow=false,selOverride=null){
 const sr=selOverride||(hasActiveTextSelection()&&textSel.bubbleId===b?.id?textSel:null);
 if(!b||!sr||sr.end<=sr.start)return null;
 const parsed=Number(rawVal);
 if(!Number.isFinite(parsed))return null;
 const v=Math.max(MIN_FONT_SIZE,Math.min(MAX_FONT_SIZE,Math.round(parsed)));
 const l=b.text_layer||(b.text_layer={});
 const txt=String(l.text||b.translation||'');
 if(!txt.length)return null;
 const baseSz=Math.max(MIN_FONT_SIZE,Math.min(MAX_FONT_SIZE,Math.round(Number(l.font_size)||24)));
 const patchSz=(v===baseSz)?null:v;
 const merged=normalizeColorSpans([...cloneColorSpans(l.color_spans,txt.length),{start:sr.start,end:sr.end,size:patchSz}],txt.length);
 l.color_spans=merged;
 syncSizeControls(v,{skipActiveNum:!commit,skipActiveTb:!commit});
 syncClearColorSpansUi(l);
 applyLiveBubbleStyle();
 if(commit){
  if(beforeSnap)pushStyleHistory(beforeSnap,captureStyle(b),'ปรับขนาดเฉพาะคำ');
  queueEdit({color_spans:merged});
  if(flushNow)run(flush);
 }
 return v;
}
function clearBubbleColorSpans(){
 const b=bubble();
 if(!b)return;
 const l=b.text_layer||(b.text_layer={});
 if(!Array.isArray(l.color_spans)||!l.color_spans.length)return;
 const before=captureStyle(b);
 l.color_spans=[];
 syncClearColorSpansUi(l);
 pushStyleHistory(before,captureStyle(b),'ล้างสไตล์เฉพาะคำ');
 queueEdit({color_spans:[]});
 run(flush);
 applyLiveBubbleStyle();
 syncControlsForTextSelection();
 info('ล้างสไตล์เฉพาะคำแล้ว');
}
function applyTypographyColor(b,hexVal,commit=true,flushNow=false){
 if(!b||!hexVal)return;
 const targets=getSelectedBubbles();
 const list=targets.length>1?targets:[b];
 if(list.length===1&&hasActiveTextSelection()&&textSel.bubbleId===b.id){
  applyInlineSpanColor(b,hexVal,commit,flushNow);
  return;
 }
 const hexLower=String(hexVal).toLowerCase();
 const col=triplet(hexLower);
 if(list.length>1){
  const before=commit?captureGroupProps(list):null;
  const items=[];
  for(const item of list){
   if(!item.text_layer)item.text_layer={};
   item.text_layer.color=col;
   items.push({id:item.id,color:col});
  }
  if($('ink')&&$('ink').value!==hexLower)$('ink').value=hexLower;
  if(tbColor&&tbColor.value!==hexLower)tbColor.value=hexLower;
  if(commit){
   pushHistoryEntry(before,captureGroupProps(list),'เปลี่ยนสีข้อความ ('+list.length+' กรอบ)');
   queueBatchEdit(items);if(flushNow)run(flush);
  }
  applyLiveBubblesStyle(list);
  return;
 }
 if(!b.text_layer)b.text_layer={};
 b.text_layer.color=col;
 if($('ink')&&$('ink').value!==hexLower)$('ink').value=hexLower;
 if(tbColor&&tbColor.value!==hexLower)tbColor.value=hexLower;
 if(commit){queueEdit({color:col});if(flushNow)run(flush)}
 applyLiveBubbleStyle();
}
let strokeEyedropBefore=null, strokeEyedropBase=null;
function applyStrokeColor(b,hexVal,commit=false,flushNow=false){
 if(!b||!hexVal)return;
 const hexLower=String(hexVal).toLowerCase();
 const col=triplet(hexLower);
 const targets=getSelectedBubbles();
 const list=targets.length>1?targets:[b];
 const l=b.text_layer||(b.text_layer={});
 if(!strokeEyedropBefore)strokeEyedropBefore=list.length>1?captureGroupProps(list):captureStyle(b);
 if(!strokeEyedropBase)strokeEyedropBase=resolveStrokeForEnable(l.stroke);
 const stroke=cloneStroke(strokeEyedropBase);
 stroke.enabled=true;
 stroke.color=col;
 if($('edge')&&$('edge').value!==hexLower)$('edge').value=hexLower;
 if($('stroke')&&!$('stroke').checked)$('stroke').checked=true;
 for(const item of list){
  const il=item.text_layer||(item.text_layer={});
  il.stroke=cloneStroke(stroke);
 }
 syncInspectorStrokeUi(stroke);
 if(commit){
  const before=strokeEyedropBefore;
  strokeEyedropBefore=null;
  strokeEyedropBase=null;
  saveLastFxStroke(stroke);
  if(list.length>1){
   const items=list.map(item=>{
    const il=item.text_layer||(item.text_layer={});
    const st={stroke:cloneStroke(stroke),gradient:cloneGradient(il.gradient),color_overlay:cloneColorOverlay(il.color_overlay),outer_glow:cloneOuterGlow(il.outer_glow),motion_blur:cloneMotionBlur(il.motion_blur)};
    Object.assign(il,st);
    return {id:item.id,style:st};
   });
   pushHistoryEntry(before,captureGroupProps(list),'การปรับสี Stroke ('+list.length+' กรอบ)');
   queueBatchEdit(items);if(flushNow)run(flush);
  }else{
   const style={stroke,gradient:cloneGradient(l.gradient),color_overlay:cloneColorOverlay(l.color_overlay),outer_glow:cloneOuterGlow(l.outer_glow),motion_blur:cloneMotionBlur(l.motion_blur)};
   Object.assign(l,style);
   pushStyleHistory(before,captureStyle(b),'การปรับสี Stroke');
   queueEdit({style});
   if(flushNow)run(flush);
  }
  sidebar();
 }
 applyLiveBubblesStyle(list);
}
let glowEyedropBefore=null, glowEyedropBase=null;
function applyOuterGlowColor(b,hexVal,commit=false,flushNow=false){
 if(!b||!hexVal)return;
 const hexLower=String(hexVal).toLowerCase();
 const targets=getSelectedBubbles();
 const list=targets.length>1?targets:[b];
 const l=b.text_layer||(b.text_layer={});
 if(!glowEyedropBefore)glowEyedropBefore=list.length>1?captureGroupProps(list):captureStyle(b);
 if(!glowEyedropBase)glowEyedropBase=resolveOuterGlowForEnable(l.outer_glow);
 const outer_glow=cloneOuterGlow(glowEyedropBase);
 outer_glow.enabled=true;
 outer_glow.color=hexLower;
 if($('glowColor')&&$('glowColor').value!==hexLower)$('glowColor').value=hexLower;
 if($('outerGlow')&&!$('outerGlow').checked)$('outerGlow').checked=true;
 for(const item of list){
  const il=item.text_layer||(item.text_layer={});
  il.outer_glow=cloneOuterGlow(outer_glow);
 }
 syncInspectorOuterGlowUi(outer_glow);
 if(commit){
  const before=glowEyedropBefore;
  glowEyedropBefore=null;
  glowEyedropBase=null;
  saveLastFxOuterGlow(outer_glow);
  if(list.length>1){
   const items=list.map(item=>{
    const il=item.text_layer||(item.text_layer={});
    const st={stroke:cloneStroke(il.stroke),gradient:cloneGradient(il.gradient),color_overlay:cloneColorOverlay(il.color_overlay),outer_glow:cloneOuterGlow(outer_glow),motion_blur:cloneMotionBlur(il.motion_blur)};
    Object.assign(il,st);
    return {id:item.id,style:st};
   });
   pushHistoryEntry(before,captureGroupProps(list),'การปรับสี Outer Glow ('+list.length+' กรอบ)');
   queueBatchEdit(items);if(flushNow)run(flush);
  }else{
   const style={stroke:cloneStroke(l.stroke),gradient:cloneGradient(l.gradient),color_overlay:cloneColorOverlay(l.color_overlay),outer_glow,motion_blur:cloneMotionBlur(l.motion_blur)};
   Object.assign(l,style);
   pushStyleHistory(before,captureStyle(b),'การปรับสี Outer Glow');
   queueEdit({style});
   if(flushNow)run(flush);
  }
  sidebar();
 }
 applyLiveBubblesStyle(list);
}
let coEyedropBefore=null, coEyedropBase=null;
function applyColorOverlayColor(b,hexVal,commit=false,flushNow=false){
 if(!b||!hexVal)return;
 const hexLower=String(hexVal).toLowerCase();
 const targets=getSelectedBubbles();
 const list=targets.length>1?targets:[b];
 const l=b.text_layer||(b.text_layer={});
 if(!coEyedropBefore)coEyedropBefore=list.length>1?captureGroupProps(list):captureStyle(b);
 if(!coEyedropBase)coEyedropBase=resolveColorOverlayForEnable(l.color_overlay);
 const color_overlay=cloneColorOverlay(coEyedropBase);
 color_overlay.enabled=true;
 color_overlay.color=hexLower;
 if($('overlayColor')&&$('overlayColor').value!==hexLower)$('overlayColor').value=hexLower;
 if($('colorOverlay')&&!$('colorOverlay').checked)$('colorOverlay').checked=true;
 for(const item of list){
  const il=item.text_layer||(item.text_layer={});
  il.color_overlay=cloneColorOverlay(color_overlay);
 }
 syncInspectorColorOverlayUi(color_overlay);
 if(commit){
  const before=coEyedropBefore;
  coEyedropBefore=null;
  coEyedropBase=null;
  saveLastFxColorOverlay(color_overlay);
  if(list.length>1){
   const items=list.map(item=>{
    const il=item.text_layer||(item.text_layer={});
    const st={stroke:cloneStroke(il.stroke),gradient:cloneGradient(il.gradient),color_overlay:cloneColorOverlay(color_overlay),outer_glow:cloneOuterGlow(il.outer_glow),motion_blur:cloneMotionBlur(il.motion_blur)};
    Object.assign(il,st);
    return {id:item.id,style:st};
   });
   pushHistoryEntry(before,captureGroupProps(list),'การปรับสี Color Overlay ('+list.length+' กรอบ)');
   queueBatchEdit(items);if(flushNow)run(flush);
  }else{
   const style={stroke:cloneStroke(l.stroke),gradient:cloneGradient(l.gradient),color_overlay,outer_glow:cloneOuterGlow(l.outer_glow),motion_blur:cloneMotionBlur(l.motion_blur)};
   Object.assign(l,style);
   pushStyleHistory(before,captureStyle(b),'การปรับสี Color Overlay');
   queueEdit({style});
   if(flushNow)run(flush);
  }
  sidebar();
 }
 applyLiveBubblesStyle(list);
}
function applyGradientStopColor(hexVal){
 if(!gradDraft||!hexVal)return;
 const st=gradDraft.stops[gradSelectedIdx];if(!st)return;
 const hexUpper=String(hexVal).toUpperCase(), hexLower=hexUpper.toLowerCase();
 st.color=hexUpper;
 const pin=gmStops?.children[gradSelectedIdx];
 if(pin){
  pin.style.setProperty('--stop-color',st.color);
  pin.title=st.color+' ('+Math.round(st.pos)+'%) — ลากเพื่อย้าย · ดับเบิลคลิกเปลี่ยนสี · Del ลบ';
 }
 if(gmStopColor&&gmStopColor.value!==hexLower)gmStopColor.value=hexLower;
 syncGradBarBg();
 applyLiveGradientOnly();
}
function applyTypographyAlign(b,alignVal){
 if(!b||!alignVal)return;
 const targets=getSelectedBubbles();
 const list=targets.length>1?targets:[b];
 if(list.length>1){
  const before=captureGroupProps(list);
  const items=[];
  for(const item of list){
   if(!item.text_layer)item.text_layer={};
   item.text_layer.alignment=alignVal;
   items.push({id:item.id,alignment:alignVal});
  }
  if($('align')&&$('align').value!==alignVal)$('align').value=alignVal;
  for(const btnNode of tbAlignBtns){
   const on=btnNode.dataset.tbAlign===alignVal;
   btnNode.classList.toggle('active',on);
   btnNode.setAttribute('aria-pressed',on?'true':'false');
  }
  pushHistoryEntry(before,captureGroupProps(list),'จัดชิดข้อความ ('+list.length+' กรอบ)');
  queueBatchEdit(items);run(flush);
  applyLiveBubblesStyle(list);
  return;
 }
 if(!b.text_layer)b.text_layer={};
 b.text_layer.alignment=alignVal;
 if($('align')&&$('align').value!==alignVal)$('align').value=alignVal;
 for(const btnNode of tbAlignBtns){
  const on=btnNode.dataset.tbAlign===alignVal;
  btnNode.classList.toggle('active',on);
  btnNode.setAttribute('aria-pressed',on?'true':'false');
 }
 queueEdit({alignment:alignVal});run(flush);
 applyLiveBubbleStyle();
}
function applyTypographySizeLive(b,rawVal,selOverride=null){
 if(!b)return null;
 const parsed=Number(rawVal);
 if(!Number.isFinite(parsed))return null;
 const v=Math.max(MIN_FONT_SIZE,Math.min(MAX_FONT_SIZE,Math.round(parsed)));
 const targets=getSelectedBubbles();
 const list=targets.length>1?targets:[b];
 if(list.length===1&&(selOverride||(hasActiveTextSelection()&&textSel.bubbleId===b.id))){
  return applyInlineSpanSize(b,v,false,null,false,selOverride);
 }
 for(const item of list){
  if(!item.text_layer)item.text_layer={};
  item.text_layer.font_size=v;
  item.text_layer.auto_leading=true;
  expandBoxToFitActualText(item);
 }
 syncSizeControls(v,{skipActiveNum:true,skipActiveTb:true});
 applyLiveBubblesStyle(list);
 return v;
}
function applyTypographySize(b,rawVal,commit=false,beforeSnap=null,selOverride=null){
 if(!b)return;
 const parsed=Number(rawVal);
 if(!Number.isFinite(parsed))return;
 const v=Math.max(MIN_FONT_SIZE,Math.min(MAX_FONT_SIZE,Math.round(parsed)));
 const targets=getSelectedBubbles();
 const list=targets.length>1?targets:[b];
 if(list.length===1&&(selOverride||(hasActiveTextSelection()&&textSel.bubbleId===b.id))){
  applyInlineSpanSize(b,v,commit,beforeSnap,commit,selOverride);
  return;
 }
 for(const item of list){
  if(!item.text_layer)item.text_layer={};
  item.text_layer.font_size=v;
  item.text_layer.auto_leading=true;
  expandBoxToFitActualText(item);
 }
 syncSizeControls(v,{skipActiveNum:!commit,skipActiveTb:!commit});
 if(list.length>1){
  if(beforeSnap)pushHistoryEntry(beforeSnap,captureGroupProps(list),'การปรับขนาดฟอนต์ ('+list.length+' กรอบ)');
  queueBatchEdit(list.map(item=>({id:item.id,box:bounds(item),font_size:v})));
  if(commit)run(flush);
  applyLiveBubblesStyle(list);
  return;
 }
 if(beforeSnap)pushTransformHistory(beforeSnap,captureTransform(b),'การปรับขนาดฟอนต์');
 queueEdit({box:bounds(b),font_size:v});
 if(commit)run(flush);
 applyLiveBubbleStyle();
}

tbFont.onmousedown=()=>{markPreserveInlineSel(10000)};
tbFont.onchange=()=>{const b=bubble();if(b)applyTypographyFont(b,tbFont.value)};
tbColor.onmousedown=()=>{markPreserveInlineSel(10000)};
tbColor.onpointerdown=tbColor.onfocus=()=>{lastColorTarget='text';markPreserveInlineSel(10000)};
tbColor.oninput=()=>{lastColorTarget='text';const b=bubble();if(b)applyTypographyColor(b,tbColor.value,!hasActiveTextSelection(),false)};
tbColor.onchange=()=>{const b=bubble();if(b&&hasActiveTextSelection()&&textSel.bubbleId===b.id)applyInlineSpanColor(b,tbColor.value,true,true)};
for(const btnNode of tbAlignBtns){
 btnNode.onclick=()=>{const b=bubble();if(b)applyTypographyAlign(b,btnNode.dataset.tbAlign)};
}
let tbSizeBefore=null, tbSizeInlineSel=null, tbSizeHold=null;
tbSize.onmousedown=()=>{markPreserveInlineSel(10000)};
tbSize.onfocus=()=>{
 const b=bubble();
 const list=getSelectedBubbles();
 if(b&&list.length<=1&&hasActiveTextSelection()&&textSel.bubbleId===b.id){
  tbSizeBefore=captureStyle(b);
  tbSizeInlineSel={start:textSel.start,end:textSel.end};
 }else{
  tbSizeBefore=list.length>1?captureGroupProps(list):captureTransform(b);
  tbSizeInlineSel=null;
 }
};
tbSize.oninput=()=>{
 const b=bubble();if(!b)return;
 const v=Number(tbSize.value);
 if(Number.isFinite(v)&&v>=MIN_FONT_SIZE&&v<=MAX_FONT_SIZE)applyTypographySize(b,v,false,null,tbSizeInlineSel);
};
tbSize.onchange=()=>{
 const b=bubble();if(!b)return;
 applyTypographySize(b,tbSize.value,true,tbSizeBefore,tbSizeInlineSel);
 tbSizeBefore=null;tbSizeInlineSel=null;
};
tbSize.onkeydown=e=>{const c=shortcutCode(e);if(c==='Enter'||c==='NumpadEnter'){tbSize.blur()}};

const TB_SIZE_HOLD_DELAY_MS=250;
function stopTbSizeHold(commit=true){
 if(!tbSizeHold)return;
 const h=tbSizeHold;
 tbSizeHold=null;
 sliderDragging=false;
 if(h.rafId>0)cancelAnimationFrame(h.rafId);
 h.rafId=-1;
 h.btn?.classList.remove('holding');
 if(commit){
  const b=page()?.bubbles.find(x=>x.id===h.bubbleId);
  if(b){
   if(h.isInline){
    if(tbSize)tbSize.value=Math.round(h.curVal);
    pushStyleHistory(h.before,captureStyle(b),'ปรับขนาดเฉพาะคำ');
    queueEdit({color_spans:cloneColorSpans(b.text_layer?.color_spans,String(b.text_layer?.text||b.translation||'').length)});
    run(flush);
    scheduleTextBar();
    return;
   }
   const finalVal=Math.max(MIN_FONT_SIZE,Math.min(MAX_FONT_SIZE,Math.round((b.text_layer||{}).font_size||24)));
   syncSizeControls(finalVal);
   const targets=getSelectedBubbles();
   if(targets.length>1){
    pushHistoryEntry(h.before,captureGroupProps(targets),'การปรับขนาดฟอนต์ ('+targets.length+' กรอบ)','size:'+targets.map(t=>t.id).join(','));
    queueBatchEdit(targets.map(item=>({id:item.id,box:bounds(item),font_size:finalVal})));
   }else{
    pushHistoryEntry(h.before,captureTransform(b),'การปรับขนาดฟอนต์','size:'+b.id);
    queueEdit({box:bounds(b),font_size:finalVal});
   }
   scheduleTextBar();
  }
 }
}
function bindTbSizeRepeatButton(btnEl,delta){
 if(!btnEl)return;
 btnEl.addEventListener('mousedown',e=>{e.preventDefault();markPreserveInlineSel(10000)});
 btnEl.addEventListener('pointerdown',e=>{
  if(e.button!==0)return;
  stopTbSizeHold(true);
  const b=bubble();if(!b)return;
  e.preventDefault();
  markPreserveInlineSel(10000);
  btnEl.dataset.pointerHandled='1';
  const targets=getSelectedBubbles();
  const isInline=(targets.length<=1&&hasActiveTextSelection()&&textSel.bubbleId===b.id);
  const selRange=isInline?{start:textSel.start,end:textSel.end}:null;
  const before=isInline?captureStyle(b):(targets.length>1?captureGroupProps(targets):captureTransform(b));
  const cur=isInline?Math.round(getSelectionStyleAt(b,selRange).size):Math.round((b.text_layer||{}).font_size||24);
  const step=e.shiftKey?5:1;
  sliderDragging=true;
  const nextVal=applyTypographySizeLive(b,cur+delta*step,selRange);
  const now=performance.now();
  btnEl.classList.add('holding');
  tbSizeHold={
   btn:btnEl,
   pointerId:e.pointerId,
   delta,
   shift:!!e.shiftKey,
   isInline,
   selRange,
   before,
   bubbleId:b.id,
   startedAt:now,
   lastTime:now,
   accum:0,
   curVal:nextVal??cur,
   rafId:0
  };
  const tick=ts=>{
   if(!tbSizeHold||tbSizeHold.btn!==btnEl||tbSizeHold.rafId===-1)return;
   const elapsed=ts-tbSizeHold.startedAt;
   const dt=Math.min(0.08,Math.max(0,(ts-tbSizeHold.lastTime)/1000));
   tbSizeHold.lastTime=ts;
   if(elapsed>=TB_SIZE_HOLD_DELAY_MS){
    const heldSec=(elapsed-TB_SIZE_HOLD_DELAY_MS)/1000;
    const baseRate=tbSizeHold.shift?40:18;
    const maxRate=tbSizeHold.shift?120:72;
    const rate=Math.min(maxRate,baseRate+heldSec*36);
    tbSizeHold.accum+=rate*dt;
    const steps=Math.floor(tbSizeHold.accum);
    if(steps>=1){
     tbSizeHold.accum-=steps;
     const bCur=bubble();
     if(!bCur||bCur.id!==tbSizeHold.bubbleId){stopTbSizeHold(true);return}
     const updated=applyTypographySizeLive(bCur,tbSizeHold.curVal+tbSizeHold.delta*steps,tbSizeHold.selRange);
     if(updated!==null)tbSizeHold.curVal=updated;
    }
   }
   tbSizeHold.rafId=requestAnimationFrame(tick);
  };
  tbSizeHold.rafId=requestAnimationFrame(tick);
 });
 btnEl.addEventListener('pointerup',()=>stopTbSizeHold(true));
 btnEl.addEventListener('pointercancel',()=>stopTbSizeHold(true));
 btnEl.addEventListener('pointerleave',()=>stopTbSizeHold(true));
 btnEl.onclick=e=>{
  if(btnEl.dataset.pointerHandled==='1'){
   btnEl.dataset.pointerHandled='';
   return;
  }
  const b=bubble();if(!b)return;
  const targets=getSelectedBubbles();
  const isInline=(targets.length<=1&&hasActiveTextSelection()&&textSel.bubbleId===b.id);
  const selRange=isInline?{start:textSel.start,end:textSel.end}:null;
  const before=isInline?captureStyle(b):(targets.length>1?captureGroupProps(targets):captureTransform(b));
  const cur=isInline?Math.round(getSelectionStyleAt(b,selRange).size):Math.round((b.text_layer||{}).font_size||24);
  applyTypographySize(b,cur+delta*(e.shiftKey?5:1),false,before,selRange);
  if(tbSize)tbSize.value=isInline?Math.round(getSelectionStyleAt(b,selRange).size):Math.round((b.text_layer||{}).font_size||24);
 };
}
bindTbSizeRepeatButton(tbSizeDec,-1);
bindTbSizeRepeatButton(tbSizeInc,1);
window.addEventListener('pointerup',()=>stopTbSizeHold(true));
window.addEventListener('pointercancel',()=>stopTbSizeHold(true));

function scheduleMaskBar(){
 if(maskEdit&&!barFrame)barFrame=requestAnimationFrame(positionMaskBar)
}

function positionMaskBar(){
 barFrame=0;
 if(!maskEdit)return;
 const target=JSON.stringify([key,n,activeMaskBid()]);
 const changed=target!==barTarget;
 if(changed){barPin=null;barDrag=null}
 // Read cached viewport geometry to avoid forced synchronous reflow on tool switch.
 const vp=barDrag?.viewport||getViewportRect();
 const width=barDrag?.width??barSizeCache.mask?.width??maskBar.offsetWidth;
 const height=barDrag?.height??barSizeCache.mask?.height??maskBar.offsetHeight;
 const clamp=(v,min,max)=>Math.max(min,Math.min(v,max));
 let x,y;
 if(barPin){x=barPin.x;y=barPin.y}
 else{
  const anchor=!maskFreehand?$('overlay').querySelector('.bubble.selected')?.getBoundingClientRect():null;
  if(anchor){
   x=(anchor.left+anchor.right-width)/2;
   y=anchor.bottom+14;
   if(y+height>vp.bottom-8 && anchor.top-14-height>=vp.top+8)y=anchor.top-14-height
  }else{
   x=(vp.left+vp.right-width)/2;
   y=vp.top+58;
  }
 }
 x=clamp(x,barPin?8:vp.left+8,(barPin?innerWidth:vp.right)-width-8);
 y=clamp(y,barPin?8:vp.top+8,(barPin?innerHeight:vp.bottom)-height-8);
 if(changed&&barTarget){
  maskBar.classList.add('reanchor');
  clearTimeout(barTransitionTimer);
  barTransitionTimer=setTimeout(()=>maskBar.classList.remove('reanchor'),180)
 }
 barTarget=target;
 maskBar.style.transform='translate3d('+x+'px,'+y+'px,0)';
 maskBar.classList.add('visible')
}

maskGrip.onpointerdown=e=>{
 if(e.button!==0||!maskEdit)return;
 const rect=maskBar.getBoundingClientRect(),viewport=maskViewport.getBoundingClientRect();
 barDrag={id:e.pointerId,viewport,width:rect.width,height:rect.height,dx:e.clientX-rect.left,dy:e.clientY-rect.top};
 barPin={x:rect.left,y:rect.top};
 maskBar.classList.remove('reanchor');maskGrip.setPointerCapture(e.pointerId);e.preventDefault();
 scheduleMaskBar()
};
maskGrip.onpointermove=e=>{
 if(barDrag?.id!==e.pointerId)return;
 barPin={x:e.clientX-barDrag.dx,y:e.clientY-barDrag.dy};
 scheduleMaskBar()
};
maskGrip.onlostpointercapture=()=>{barDrag=null;scheduleMaskBar()};
const cropOverlay=$('cropOverlay'), cropBox=$('cropBox'), cropBar=$('cropBar'), cropSizeEl=$('cropSize');
const cropExtendBg=$('cropExtendBg'), cropOrigFrame=$('cropOrigFrame');
const cropExtT=cropExtendBg?.querySelector('.crop-ext-t');
const cropExtB=cropExtendBg?.querySelector('.crop-ext-b');
const cropExtL=cropExtendBg?.querySelector('.crop-ext-l');
const cropExtR=cropExtendBg?.querySelector('.crop-ext-r');
const cropFillBtns=Array.from(document.querySelectorAll('#cropFillGroup [data-crop-fill]'));
const cropShadeT=cropOverlay?.querySelector('.crop-shade-t');
const cropShadeB=cropOverlay?.querySelector('.crop-shade-b');
const cropShadeL=cropOverlay?.querySelector('.crop-shade-l');
const cropShadeR=cropOverlay?.querySelector('.crop-shade-r');
const MIN_CROP_PX=16, MAX_CROP_PX=30000;
const CROP_FILL_KEY='manhwa_crop_fill_mode';
let cropFillMode='white', cropEdgeColorsCache=null;

function sampleCropEdgeColors(){
 const img=(compareOriginal&&$('artOrig')?.complete&&$('artOrig')?.naturalWidth)?$('artOrig'):$('art');
 const fallback={top:'#ffffff',bottom:'#ffffff',left:'#ffffff',right:'#ffffff',avg:'#ffffff'};
 if(!img||!img.complete||!img.naturalWidth||!img.naturalHeight)return fallback;
 const sig=(img.currentSrc||img.src||'')+'|'+revision+'|'+origVersion+'|'+(compareOriginal?1:0);
 if(cropEdgeColorsCache&&cropEdgeColorsCache.sig===sig)return cropEdgeColorsCache;
 try{
  const nw=img.naturalWidth, nh=img.naturalHeight;
  const maxDim=160;
  const sc=Math.min(1,maxDim/Math.max(nw,nh));
  const sw=Math.max(2,Math.round(nw*sc)), sh=Math.max(2,Math.round(nh*sc));
  const c=document.createElement('canvas');
  c.width=sw;c.height=sh;
  const ctx=c.getContext('2d',{willReadFrequently:true});
  if(!ctx)return fallback;
  ctx.drawImage(img,0,0,sw,sh);
  const data=ctx.getImageData(0,0,sw,sh).data;
  const band=Math.max(1,Math.min(3,Math.floor(Math.min(sw,sh)*0.08)));
  const medianRgb=(coords)=>{
   if(!coords.length)return [255,255,255];
   const rs=[],gs=[],bs=[];
   for(let i=0;i<coords.length;i++){
    const idx=coords[i]*4;
    rs.push(data[idx]);gs.push(data[idx+1]);bs.push(data[idx+2]);
   }
   rs.sort((a,b)=>a-b);gs.sort((a,b)=>a-b);bs.sort((a,b)=>a-b);
   const m=rs.length>>1;
   return [rs[m],gs[m],bs[m]];
  };
  const topC=[],botC=[],leftC=[],rightC=[];
  for(let y=0;y<band;y++)for(let x=0;x<sw;x++)topC.push(y*sw+x);
  for(let y=Math.max(0,sh-band);y<sh;y++)for(let x=0;x<sw;x++)botC.push(y*sw+x);
  for(let y=0;y<sh;y++)for(let x=0;x<band;x++)leftC.push(y*sw+x);
  for(let y=0;y<sh;y++)for(let x=Math.max(0,sw-band);x<sw;x++)rightC.push(y*sw+x);
  const tRgb=medianRgb(topC), bRgb=medianRgb(botC), lRgb=medianRgb(leftC), rRgb=medianRgb(rightC);
  const avgRgb=[
   Math.round((tRgb[0]+bRgb[0]+lRgb[0]+rRgb[0])/4),
   Math.round((tRgb[1]+bRgb[1]+lRgb[1]+rRgb[1])/4),
   Math.round((tRgb[2]+bRgb[2]+lRgb[2]+rRgb[2])/4)
  ];
  const toHex=a=>'#'+a.map(v=>Math.max(0,Math.min(255,v)).toString(16).padStart(2,'0')).join('');
  cropEdgeColorsCache={sig,top:toHex(tRgb),bottom:toHex(bRgb),left:toHex(lRgb),right:toHex(rRgb),avg:toHex(avgRgb)};
  return cropEdgeColorsCache;
 }catch{
  return fallback;
 }
}
function setCropFillMode(mode,persist=true){
 const norm=(mode==='black'||mode==='edge')?mode:'white';
 cropFillMode=norm;
 for(const btn of cropFillBtns){
  const on=btn.dataset.cropFill===norm;
  btn.classList.toggle('active',on);
  btn.setAttribute('aria-pressed',on?'true':'false');
 }
 if(persist){try{localStorage.setItem(CROP_FILL_KEY,norm)}catch{}}
 if(cropMode)renderCropOverlay();
 return norm;
}
function initCropControls(){
 let saved='white';
 try{saved=localStorage.getItem(CROP_FILL_KEY)||'white'}catch{}
 setCropFillMode(saved,false);
 for(const btn of cropFillBtns){
  btn.addEventListener('click',()=>setCropFillMode(btn.dataset.cropFill||'white',true));
 }
}

function renderCropOverlay(){
 cropRafId=0;
 if(!cropOverlay||!cropBox)return;
 const p=page();
 if(!cropMode||!p||!cropRect){
  cropOverlay.hidden=true;
  if(cropExtendBg)cropExtendBg.hidden=true;
  if(cropOrigFrame)cropOrigFrame.hidden=true;
  return;
 }
 cropOverlay.hidden=false;
 const [x1,y1,x2,y2]=cropRect;
 const W=p.width, H=p.height;
 const sx1=x1*zoom, sy1=y1*zoom, sw=(x2-x1)*zoom, sh=(y2-y1)*zoom;
 const sx2=sx1+sw, sy2=sy1+sh;
 const totalW=W*zoom, totalH=H*zoom;
 const isExpanded=(x1<-0.5||y1<-0.5||x2>W+0.5||y2>H+0.5);
 cropBox.classList.toggle('expanded',isExpanded);
 cropBox.style.transform='translate3d('+sx1.toFixed(2)+'px,'+sy1.toFixed(2)+'px,0)';
 cropBox.style.width=Math.max(1,sw).toFixed(2)+'px';
 cropBox.style.height=Math.max(1,sh).toFixed(2)+'px';
 // Shade only cropped-away parts of the original image [0..totalW, 0..totalH]
 const ix1=Math.max(0,Math.min(totalW,sx1));
 const iy1=Math.max(0,Math.min(totalH,sy1));
 const ix2=Math.max(0,Math.min(totalW,sx2));
 const iy2=Math.max(0,Math.min(totalH,sy2));
 if(cropShadeT){
  cropShadeT.style.left='0px';cropShadeT.style.top='0px';
  cropShadeT.style.width=totalW.toFixed(2)+'px';cropShadeT.style.height=iy1.toFixed(2)+'px';
 }
 if(cropShadeB){
  cropShadeB.style.left='0px';cropShadeB.style.top=iy2.toFixed(2)+'px';
  cropShadeB.style.width=totalW.toFixed(2)+'px';cropShadeB.style.height=Math.max(0,totalH-iy2).toFixed(2)+'px';
 }
 if(cropShadeL){
  cropShadeL.style.left='0px';cropShadeL.style.top=iy1.toFixed(2)+'px';
  cropShadeL.style.width=ix1.toFixed(2)+'px';cropShadeL.style.height=Math.max(0,iy2-iy1).toFixed(2)+'px';
 }
 if(cropShadeR){
  cropShadeR.style.left=ix2.toFixed(2)+'px';cropShadeR.style.top=iy1.toFixed(2)+'px';
  cropShadeR.style.width=Math.max(0,totalW-ix2).toFixed(2)+'px';cropShadeR.style.height=Math.max(0,iy2-iy1).toFixed(2)+'px';
 }
 if(cropOrigFrame){
  cropOrigFrame.hidden=!isExpanded;
  if(isExpanded){
   cropOrigFrame.style.width=totalW.toFixed(2)+'px';
   cropOrigFrame.style.height=totalH.toFixed(2)+'px';
  }
 }
 if(cropExtendBg){
  cropExtendBg.hidden=!isExpanded;
  if(isExpanded){
   cropExtendBg.style.transform='translate3d('+sx1.toFixed(2)+'px,'+sy1.toFixed(2)+'px,0)';
   cropExtendBg.style.width=Math.max(1,sw).toFixed(2)+'px';
   cropExtendBg.style.height=Math.max(1,sh).toFixed(2)+'px';
   if(cropFillMode==='edge'){
    const ec=sampleCropEdgeColors();
    cropExtendBg.style.background=ec.avg;
    const topH=Math.max(0,Math.min(sh,-sy1));
    const botTop=Math.max(0,Math.min(sh,totalH-sy1));
    const botH=Math.max(0,sh-botTop);
    const leftW=Math.max(0,Math.min(sw,-sx1));
    const rightLeft=Math.max(0,Math.min(sw,totalW-sx1));
    const rightW=Math.max(0,sw-rightLeft);
    const midH=Math.max(0,botTop-topH);
    if(cropExtT){cropExtT.hidden=topH<=0;cropExtT.style.left='0px';cropExtT.style.top='0px';cropExtT.style.width='100%';cropExtT.style.height=topH.toFixed(2)+'px';cropExtT.style.background=ec.top;}
    if(cropExtB){cropExtB.hidden=botH<=0;cropExtB.style.left='0px';cropExtB.style.top=botTop.toFixed(2)+'px';cropExtB.style.width='100%';cropExtB.style.height=botH.toFixed(2)+'px';cropExtB.style.background=ec.bottom;}
    if(cropExtL){cropExtL.hidden=leftW<=0;cropExtL.style.left='0px';cropExtL.style.top=topH.toFixed(2)+'px';cropExtL.style.width=leftW.toFixed(2)+'px';cropExtL.style.height=midH.toFixed(2)+'px';cropExtL.style.background=ec.left;}
    if(cropExtR){cropExtR.hidden=rightW<=0;cropExtR.style.left=rightLeft.toFixed(2)+'px';cropExtR.style.top=topH.toFixed(2)+'px';cropExtR.style.width=rightW.toFixed(2)+'px';cropExtR.style.height=midH.toFixed(2)+'px';cropExtR.style.background=ec.right;}
   }else{
    cropExtendBg.style.background=cropFillMode==='black'?'#000000':'#ffffff';
    if(cropExtT)cropExtT.hidden=true;
    if(cropExtB)cropExtB.hidden=true;
    if(cropExtL)cropExtL.hidden=true;
    if(cropExtR)cropExtR.hidden=true;
   }
  }
 }
 if(cropSizeEl){
  const cw=Math.max(1,Math.round(x2-x1)), ch=Math.max(1,Math.round(y2-y1));
  cropSizeEl.textContent=cw+' × '+ch+' px';
 }
}
function scheduleCropRender(){
 if(cropMode&&!cropRafId)cropRafId=requestAnimationFrame(renderCropOverlay);
}
function scheduleCropBar(){
 if(cropBar&&cropMode&&!cropBarFrame)cropBarFrame=requestAnimationFrame(positionCropBar);
}
function positionCropBar(){
 cropBarFrame=0;
 if(!cropBar||!cropMode)return;
 const vp=getViewportRect();
 const topBottom=topBarBottomCache||(vp.top+44);
 const w=barSizeCache.crop?.width||cropBar.offsetWidth||480;
 const h=barSizeCache.crop?.height||cropBar.offsetHeight||36;
 const clamp=(v,min,max)=>Math.max(min,Math.min(v,max));
 const x=clamp(vp.left+(vp.width-w)/2,vp.left+8,Math.max(vp.left+8,vp.right-w-8));
 const y=clamp(topBottom+8,vp.top+8,vp.bottom-h-56);
 cropBar.style.transform='translate3d('+Math.round(x)+'px,'+Math.round(y)+'px,0)';
 cropBar.classList.add('visible');
}
async function startCropMode(){
 if(!page()){info('เปิดภาพก่อนใช้เครื่องมือ Crop','','error');return}
 cancelEyedropper();
 exitGradDragPicker(false);
 releaseAltEyedropper();
 releaseAltDuplicate();
 if(gradModalOpen)closeGradModal(false);
 if(strokeModalOpen)closeStrokeModal(false);
 if(outerGlowModalOpen)closeOuterGlowModal(false);
 if(colorOverlayModalOpen)closeColorOverlayModal(false);
 if(motionBlurModalOpen)closeMotionBlurModal(false);
 exitInlineSelectMode();
 if(typeMode||typeEditor)await exitTypeMode(true,true);
 if(maskEdit)cancelMaskEdit(true);
 if(brushMode)exitBrushMode(false,true);
 if(eraserMode)exitEraserMode(false,true);
 // Synchronous Frame-0 UI activation (zero blocking wait or full #overlay rebuild!)
 drawFrame=false;
 compareOriginal=false;
 cropEdgeColorsCache=null;
 cropMode=true;
 cropRect=[0,0,page().width,page().height];
 bars();
 renderCropOverlay();
 positionCropBar();
 info('โหมด Crop — ลากจุดดึง 8 มุมเข้าเพื่อตัด หรือลากออกนอกภาพเพื่อขยาย แล้วกด Enter เพื่อยืนยัน (Esc ยกเลิก)','','success');
 if(pending||pendingBatch)flush().catch(()=>{});
}
function resetCropRect(){
 if(!cropMode||!page())return;
 cropRect=[0,0,page().width,page().height];
 renderCropOverlay();
 info('รีเซ็ตกรอบ Crop เต็มภาพแล้ว','','success');
}
function cancelCropMode(silent=false){
 if(!cropMode)return;
 if(cropRafId){cancelAnimationFrame(cropRafId);cropRafId=0}
 if(cropBarFrame){cancelAnimationFrame(cropBarFrame);cropBarFrame=0}
 if(drag?.kind==='crop')drag=null;
 cropMode=false;
 cropRect=null;
 document.body.classList.remove('crop-dragging');
 cropBox?.classList.remove('dragging','expanded');
 if(cropOverlay)cropOverlay.hidden=true;
 if(cropExtendBg)cropExtendBg.hidden=true;
 if(cropOrigFrame)cropOrigFrame.hidden=true;
 if(cropBar){cropBar.classList.remove('visible');cropBar.inert=true}
 bars();
 if(!silent)info('ยกเลิกการ Crop แล้ว','','success');
}
async function applyCropMode(){
 if(!cropMode||!page()||!cropRect)return;
 let x1=Math.round(cropRect[0]), y1=Math.round(cropRect[1]);
 let x2=Math.round(cropRect[2]), y2=Math.round(cropRect[3]);
 if(x1>x2)[x1,x2]=[x2,x1];
 if(y1>y2)[y1,y2]=[y2,y1];
 if(x2-x1<MIN_CROP_PX)x2=x1+MIN_CROP_PX;
 if(y2-y1<MIN_CROP_PX)y2=y1+MIN_CROP_PX;
 if(x2-x1>MAX_CROP_PX)x2=x1+MAX_CROP_PX;
 if(y2-y1>MAX_CROP_PX)y2=y1+MAX_CROP_PX;
 const fillMode=cropFillMode;
 await withBusy(async()=>{
  const res=await api(key+'/page/'+n+'/crop',{x:x1,y:y1,width:x2-x1,height:y2-y1,fill_mode:fillMode});
  cancelCropMode(true);
  if(res&&res.page){
   pages[n]=res.page;
   if(!page()?.bubbles.some(b=>b.id===id))id=page()?.bubbles[0]?.id||'';
   if(res.cropped&&res.before_id&&res.after_id){
    const h=pageHistory();
    h.undo.push({before:{cropSnapId:res.before_id},after:{cropSnapId:res.after_id},label:'การ Crop ภาพ'});
    if(h.undo.length>60)h.undo.shift();
    h.redo=[];
    lastArrowPush={time:0,id:''};
   }
   clearBitmapCache(key,n);
   cropEdgeColorsCache=null;
   origVersion++;origImgKey='';revision++;
   refresh();
   prewarmPageCleanBitmap();
   info(res.note||'Crop ภาพสำเร็จ','','success');
  }else{
   info(res?.note||'ไม่พบการเปลี่ยนแปลงจากการ Crop','','success');
  }
 },'กำลัง Crop ภาพ…');
}

maskViewport.addEventListener('scroll',()=>{scheduleMaskBar();scheduleTextBar();scheduleCropBar();scheduleBrushBar();scheduleEraserBadge();scheduleOverlayBar()},{passive:true});
const BRUSH_COLOR_KEY='manhwa_brush_color';
const BRUSH_SIZE_KEY='manhwa_brush_size';
const brushBar=$('brushBar'), brushColorInput=$('brushColor'), brushColorHex=$('brushColorHex'), brushSizeInput=$('brushSize'), brushSizeVal=$('brushSizeVal');
const eraserBadge=$('eraserBadge'), eraserSizeInput=$('eraserSize'), eraserSizeVal=$('eraserSizeVal');
let brushColor='#FFFFFF', brushSize=24, pendingBrushPoints=[], brushPaintRafId=0, brushWriteChain=Promise.resolve(), brushInFlightWrites=0;
let pendingEraserPoints=[], eraserPaintRafId=0, eraserPattern=null, eraserPatternKey='';

function normalizeBrushHex(raw,fallback='#FFFFFF'){
 if(typeof raw!=='string')return fallback;
 let s=raw.trim().replace(/^#/,'');
 if(s.length===3)s=s[0]+s[0]+s[1]+s[1]+s[2]+s[2];
 if(!/^[0-9a-fA-F]{6}$/.test(s))return fallback;
 return '#'+s.toUpperCase();
}
function setBrushColor(hex,persist=true){
 brushColor=normalizeBrushHex(hex,'#FFFFFF');
 if(brushColorInput)brushColorInput.value=brushColor.toLowerCase();
 if(brushColorHex)brushColorHex.textContent=brushColor;
 if(brushMode)cursor.style.setProperty('--brush-ring-color',brushColor);
 if(persist){
  try{localStorage.setItem(BRUSH_COLOR_KEY,brushColor)}catch{}
 }
 return brushColor;
}
function setBrushSize(sz,persist=true){
 const nVal=Number(sz);
 brushSize=Number.isFinite(nVal)?Math.max(1,Math.min(200,Math.round(nVal))):24;
 if(brushSizeInput)brushSizeInput.value=String(brushSize);
 if(brushSizeVal)brushSizeVal.textContent=String(brushSize);
 if(eraserSizeInput)eraserSizeInput.value=String(brushSize);
 if(eraserSizeVal)eraserSizeVal.textContent=String(brushSize);
 if(persist){
  try{localStorage.setItem(BRUSH_SIZE_KEY,String(brushSize))}catch{}
 }
 if(brushMode||eraserMode)updateCursor();
 return brushSize;
}
function scheduleBrushBar(){
 if(brushBar&&brushMode&&!brushBarFrame)brushBarFrame=requestAnimationFrame(positionBrushBar);
}
function positionBrushBar(){
 brushBarFrame=0;
 if(!brushBar||!brushMode)return;
 const vp=getViewportRect();
 const topBottom=topBarBottomCache||(vp.top+44);
 const w=barSizeCache.brush?.width||brushBar.offsetWidth||440;
 const h=barSizeCache.brush?.height||brushBar.offsetHeight||38;
 const clamp=(v,min,max)=>Math.max(min,Math.min(v,max));
 const x=clamp(vp.left+(vp.width-w)/2,vp.left+8,vp.right-w-8);
 const y=clamp(topBottom+8,vp.top+8,vp.bottom-h-56);
 brushBar.style.transform='translate3d('+Math.round(x)+'px,'+Math.round(y)+'px,0)';
 brushBar.classList.add('visible');
}
function drawBrushStrokePath(ctx,pts,size,color,startPt=null){
 if(!ctx||!pts||!pts.length)return;
 const diam=Math.max(1,Math.min(200,Math.round(size)));
 ctx.save();
 if(paintScaleX!==1||paintScaleY!==1)ctx.scale(paintScaleX,paintScaleY);
 ctx.globalCompositeOperation='source-over';
 ctx.fillStyle=color;
 ctx.strokeStyle=color;
 ctx.lineWidth=diam;
 ctx.lineCap='round';
 ctx.lineJoin='round';
 ctx.beginPath();
 const first=startPt||pts[0];
 if((!startPt&&pts.length===1)||(startPt&&pts.length===1&&pts[0][0]===startPt[0]&&pts[0][1]===startPt[1])){
  ctx.arc(first[0],first[1],diam*0.5,0,Math.PI*2);
  ctx.fill();
 }else{
  ctx.moveTo(first[0],first[1]);
  const fromIdx=startPt?0:1;
  for(let i=fromIdx;i<pts.length;i++)ctx.lineTo(pts[i][0],pts[i][1]);
  ctx.stroke();
 }
 ctx.restore();
}
function flushPendingBrushPoints(targetDrag=drag){
 if(brushPaintRafId){cancelAnimationFrame(brushPaintRafId);brushPaintRafId=0}
 if(!targetDrag||targetDrag.kind!=='brushPaint'||!pendingBrushPoints.length)return;
 const ctx=getPaintCtx();
 if(!ctx){pendingBrushPoints=[];return}
 const batch=pendingBrushPoints;
 pendingBrushPoints=[];
 drawBrushStrokePath(ctx,batch,targetDrag.size,targetDrag.color,targetDrag.lastDrawn);
 targetDrag.lastDrawn=batch[batch.length-1];
}
function scheduleBrushPaintFrame(){
 if(!brushPaintRafId)brushPaintRafId=requestAnimationFrame(()=>flushPendingBrushPoints());
}
function startBrushMode(){
 if(!page()){info('เปิดภาพก่อนใช้แปรง Brush','','error');return}
 if(brushMode){exitBrushMode(true,false);return}
 closeSfxMenu();
 cancelEyedropper();
 exitGradDragPicker(false);
 releaseAltEyedropper();
 releaseAltDuplicate();
 if(cropMode)cancelCropMode(true);
 if(brushMode)exitBrushMode(false,true);
 if(eraserMode)exitEraserMode(false,true);
 if(gradModalOpen)closeGradModal(false);
 if(strokeModalOpen)closeStrokeModal(false);
 if(outerGlowModalOpen)closeOuterGlowModal(false);
 if(colorOverlayModalOpen)closeColorOverlayModal(false);
 if(motionBlurModalOpen)closeMotionBlurModal(false);
 exitInlineSelectMode();
 if(typeMode||typeEditor)exitTypeMode(true,true);
 if(maskEdit)cancelMaskEdit(true);
 drawFrame=false;
 move=false;
 compareOriginal=false;
 brushMode=true;
 const hadViewChange=(view==='original');
 if(hadViewChange)view='thai';
 document.body.classList.add('brush-editing');
 const c=$('paint'), p=page();
 if(c&&p){
  ensurePaintCanvasSize(p);c.style.opacity='1';
  const ctx=getPaintCtx();
  if(ctx)ctx.clearRect(0,0,c.width,c.height);
 }
 bars();
 positionBrushBar();
 if(hadViewChange){
  image();
  if(!syncOverlayModeState())draw();
 }else{
  syncSelectionHandlesOnly();
 }
 updateCursor(null,true);
 info('โหมด Brush (Hardness 100%) — ระบายทับภาพคลีนได้เลย · Alt+คลิก ดูดสี · [/] ปรับขนาด · B/Esc/V กลับโหมด Move','','success');
 if(pending||pendingBatch)flush().catch(()=>{});
}
function exitBrushMode(toMove=true,silent=false){
 if(!brushMode)return;
 if(brushPaintRafId){cancelAnimationFrame(brushPaintRafId);brushPaintRafId=0}
 if(brushBarFrame){cancelAnimationFrame(brushBarFrame);brushBarFrame=0}
 pendingBrushPoints=[];
 if(drag?.kind==='brushPaint')drag=null;
 brushMode=false;
 document.body.classList.remove('brush-editing','brush-painting');
 if(brushBar){brushBar.classList.remove('visible');brushBar.inert=true}
 if(brushInFlightWrites===0){
  const c=$('paint');
  if(c&&!maskEdit&&!eraserMode){c.width=1;c.style.opacity='1';c.dataset.ready=''}
 }
 if(toMove)move=true;
 releaseAltEyedropper();
 bars();
 syncSelectionHandlesOnly();
 updateCursor();
 if(!silent)info('ออกจากโหมด Brush แล้ว (กลับสู่โหมด Move)','','success');
}
function scheduleEraserBadge(){
 if(eraserBadge&&eraserMode&&!eraserBarFrame)eraserBarFrame=requestAnimationFrame(positionEraserBadge);
}
function positionEraserBadge(){
 eraserBarFrame=0;
 if(!eraserBadge||!eraserMode)return;
 const vp=getViewportRect();
 const topBottom=topBarBottomCache||(vp.top+44);
 const w=barSizeCache.eraser?.width||eraserBadge.offsetWidth||360;
 const h=barSizeCache.eraser?.height||eraserBadge.offsetHeight||36;
 const clamp=(v,min,max)=>Math.max(min,Math.min(v,max));
 const x=clamp(vp.left+(vp.width-w)/2,vp.left+8,vp.right-w-8);
 const y=clamp(topBottom+8,vp.top+8,vp.bottom-h-56);
 eraserBadge.style.transform='translate3d('+Math.round(x)+'px,'+Math.round(y)+'px,0)';
 eraserBadge.classList.add('visible');
}
function pageSupportsOriginalRestore(p=page()){
 if(!p)return false;
 if(typeof p.has_original_restore==='boolean')return p.has_original_restore;
 return !!p.clean;
}
function getEraserPattern(ctx){
 if(!ctx)return null;
 const p=page(), origEl=$('artOrig');
 if(!p||!origEl||!origEl.complete||!(origEl.naturalWidth>0))return null;
 const pk=key+':'+n+':'+origVersion+':'+p.width+'x'+p.height+':'+origEl.naturalWidth+'x'+origEl.naturalHeight;
 if(eraserPattern&&eraserPatternKey===pk)return eraserPattern;
 try{
  const pat=ctx.createPattern(origEl,'no-repeat');
  if(pat&&(origEl.naturalWidth!==p.width||origEl.naturalHeight!==p.height)&&typeof pat.setTransform==='function'&&typeof DOMMatrix==='function'){
   pat.setTransform(new DOMMatrix().scale(p.width/origEl.naturalWidth,p.height/origEl.naturalHeight));
  }
  eraserPattern=pat;
  eraserPatternKey=pk;
  return pat;
 }catch{
  return null;
 }
}
function drawEraserStrokePath(ctx,pts,size,startPt=null){
 if(!ctx||!pts||!pts.length)return;
 const diam=Math.max(1,Math.min(200,Math.round(size)));
 const pat=getEraserPattern(ctx);
 const style=pat||'rgba(251,113,133,0.42)';
 ctx.save();
 if(paintScaleX!==1||paintScaleY!==1)ctx.scale(paintScaleX,paintScaleY);
 ctx.globalCompositeOperation='source-over';
 ctx.fillStyle=style;
 ctx.strokeStyle=style;
 ctx.lineWidth=diam;
 ctx.lineCap='round';
 ctx.lineJoin='round';
 ctx.beginPath();
 const first=startPt||pts[0];
 if((!startPt&&pts.length===1)||(startPt&&pts.length===1&&pts[0][0]===startPt[0]&&pts[0][1]===startPt[1])){
  ctx.arc(first[0],first[1],diam*0.5,0,Math.PI*2);
  ctx.fill();
 }else{
  ctx.moveTo(first[0],first[1]);
  const fromIdx=startPt?0:1;
  for(let i=fromIdx;i<pts.length;i++)ctx.lineTo(pts[i][0],pts[i][1]);
  ctx.stroke();
 }
 ctx.restore();
}
function flushPendingEraserPoints(targetDrag=drag){
 if(eraserPaintRafId){cancelAnimationFrame(eraserPaintRafId);eraserPaintRafId=0}
 if(!targetDrag||targetDrag.kind!=='eraserPaint'||!pendingEraserPoints.length)return;
 const ctx=getPaintCtx();
 if(!ctx){pendingEraserPoints=[];return}
 const batch=pendingEraserPoints;
 pendingEraserPoints=[];
 drawEraserStrokePath(ctx,batch,targetDrag.size,targetDrag.lastDrawn);
 targetDrag.lastDrawn=batch[batch.length-1];
}
function scheduleEraserPaintFrame(){
 if(!eraserPaintRafId)eraserPaintRafId=requestAnimationFrame(()=>flushPendingEraserPoints());
}
function startEraserMode(){
 const p=page();
 if(!p){info('เปิดภาพก่อนใช้ยางลบคืนภาพต้นฉบับ (E)','','error');return}
 if(eraserMode){exitEraserMode(true,false);return}
 if(!pageSupportsOriginalRestore(p)){
  info('หน้านี้ยังไม่มีภาพต้นฉบับแยกจากภาพคลีนให้ลบคืน (ลองคลีนหรือใช้แปรงก่อน)','','info');
  return;
 }
 closeSfxMenu();
 cancelEyedropper();
 exitGradDragPicker(false);
 releaseAltEyedropper();
 releaseAltDuplicate();
 if(cropMode)cancelCropMode(true);
 if(brushMode)exitBrushMode(false,true);
 if(gradModalOpen)closeGradModal(false);
 if(strokeModalOpen)closeStrokeModal(false);
 if(outerGlowModalOpen)closeOuterGlowModal(false);
 if(colorOverlayModalOpen)closeColorOverlayModal(false);
 if(motionBlurModalOpen)closeMotionBlurModal(false);
 exitInlineSelectMode();
 if(typeMode||typeEditor)exitTypeMode(true,true);
 if(maskEdit)cancelMaskEdit(true);
 drawFrame=false;
 move=false;
 compareOriginal=false;
 eraserMode=true;
 const hadViewChange=(view==='original');
 if(hadViewChange)view='thai';
 document.body.classList.add('eraser-editing');
 const c=$('paint');
 if(c&&p){
  ensurePaintCanvasSize(p);c.style.opacity='1';
  const ctx=getPaintCtx();
  if(ctx)ctx.clearRect(0,0,c.width,c.height);
 }
 ensureOriginalImageLoaded().then(()=>{
  const ctx=getPaintCtx();
  if(ctx&&eraserMode)getEraserPattern(ctx);
 }).catch(()=>{});
 bars();
 positionEraserBadge();
 if(hadViewChange){
  image();
  if(!syncOverlayModeState())draw();
 }else{
  syncSelectionHandlesOnly();
 }
 updateCursor(null,true);
 info('โหมดยางลบคืนภาพต้นฉบับ (E) — ระบายบนจุดคลีนเพี้ยนเพื่อคืนภาพต้นฉบับ · [/] ปรับขนาด · E/Esc/V กลับโหมด Move','','success');
 if(pending||pendingBatch)flush().catch(()=>{});
}
function exitEraserMode(toMove=true,silent=false){
 if(!eraserMode)return;
 if(eraserPaintRafId){cancelAnimationFrame(eraserPaintRafId);eraserPaintRafId=0}
 if(eraserBarFrame){cancelAnimationFrame(eraserBarFrame);eraserBarFrame=0}
 pendingEraserPoints=[];
 if(drag?.kind==='eraserPaint')drag=null;
 eraserMode=false;
 document.body.classList.remove('eraser-editing','eraser-painting');
 if(eraserBadge){eraserBadge.classList.remove('visible');eraserBadge.inert=true}
 if(brushInFlightWrites===0){
  const c=$('paint');
  if(c&&!maskEdit&&!brushMode){c.width=1;c.style.opacity='1';c.dataset.ready=''}
 }
 if(toMove)move=true;
 bars();
 syncSelectionHandlesOnly();
 updateCursor();
 if(!silent)info('ออกจากโหมดยางลบ (E) แล้ว (กลับสู่โหมด Move)','','success');
}
function initBrushControls(){
 let savedCol=null, savedSz=null;
 try{savedCol=localStorage.getItem(BRUSH_COLOR_KEY);savedSz=localStorage.getItem(BRUSH_SIZE_KEY)}catch{}
 setBrushColor(savedCol||'#FFFFFF',false);
 setBrushSize(savedSz!==null&&savedSz!==''?savedSz:24,false);
 if(brushColorInput){
  brushColorInput.oninput=()=>setBrushColor(brushColorInput.value,true);
  brushColorInput.onchange=()=>setBrushColor(brushColorInput.value,true);
 }
 if(brushSizeInput){
  brushSizeInput.oninput=()=>setBrushSize(brushSizeInput.value,true);
  brushSizeInput.onchange=()=>setBrushSize(brushSizeInput.value,true);
 }
 if(eraserSizeInput){
  eraserSizeInput.oninput=()=>setBrushSize(eraserSizeInput.value,true);
  eraserSizeInput.onchange=()=>setBrushSize(eraserSizeInput.value,true);
 }
}

const maskBarResize=new ResizeObserver(entries=>{
 for(const entry of entries){
  if(entry.target===maskViewport){
   invalidateViewportRectCache();
   updateOverscrollPadding();
   const w=entry.contentRect.width+'px';
   maskBar.style.setProperty('--mask-canvas-width',w);
   if(textBar)textBar.style.setProperty('--mask-canvas-width',w);
   if(cropBar)cropBar.style.setProperty('--mask-canvas-width',w);
   if(brushBar)brushBar.style.setProperty('--mask-canvas-width',w);
   if(eraserBadge)eraserBadge.style.setProperty('--mask-canvas-width',w);
  }else if(entry.target===maskBar&&maskBar.offsetWidth>0){
   barSizeCache.mask={width:maskBar.offsetWidth,height:maskBar.offsetHeight};
  }else if(entry.target===textBar&&textBar.offsetWidth>0){
   barSizeCache.text={width:textBar.offsetWidth,height:textBar.offsetHeight};
  }else if(entry.target===cropBar&&cropBar.offsetWidth>0){
   barSizeCache.crop={width:cropBar.offsetWidth,height:cropBar.offsetHeight};
  }else if(entry.target===brushBar&&brushBar.offsetWidth>0){
   barSizeCache.brush={width:brushBar.offsetWidth,height:brushBar.offsetHeight};
  }else if(entry.target===eraserBadge&&eraserBadge.offsetWidth>0){
   barSizeCache.eraser={width:eraserBadge.offsetWidth,height:eraserBadge.offsetHeight};
  }
 }
 scheduleMaskBar();
 scheduleTextBar();
 scheduleCropBar();
 scheduleBrushBar();
 scheduleEraserBadge();
});
maskBarResize.observe(maskViewport);maskBarResize.observe(maskBar);if(textBar)maskBarResize.observe(textBar);if(cropBar)maskBarResize.observe(cropBar);if(brushBar)maskBarResize.observe(brushBar);if(eraserBadge)maskBarResize.observe(eraserBadge);

let barsMounted=false;
const viewButtons=new Map();
let barRefs=null;
function mountStaticBars(){
 if(barsMounted)return;
 barsMounted=true;
 $('modes').replaceChildren();
 [['1 OCR','1','ocrOptions','ตั้งค่าภาษา/โมเดลแล้วรัน OCR ทุกหน้า'],['2 Mask','2','batchMask','สร้าง Mask ทุกหน้า'],['3 Clean','3','batchClean','รัน Clean (LaMa/Auto) ทุกหน้า']].forEach(([label,k,cmd,tip])=>{
  let b=btn('',commands[cmd][1]);b.append(document.createTextNode(label+' '),el('kbd',k));b.title=tip;$('modes').append(b)
 });
 let sfxBtn=btn('✨ คลีน SFX ▾',toggleSfxMenu);
 sfxBtn.id='sfxMenuBtn';
 sfxBtn.className='btn-sfx';
 sfxBtn.setAttribute('aria-haspopup','menu');
 sfxBtn.setAttribute('aria-expanded','false');
 sfxBtn.title='สแกนและคลีนเอฟเฟกต์ (SFX) ทับลงภาพคลีนหรือเลเยอร์ inpaint โดยตรง';
 $('modes').append(sfxBtn);
 $('views').replaceChildren();
 for(let [v,label] of Object.entries({original:'ต้นฉบับ',clean:'คลีน',thai:'Text'})){
  let b=btn(label,()=>{if(maskEdit){maskPreviewOn=false}compareOriginal=false;view=v;bars();image();draw()});
  viewButtons.set(v,b);$('views').append(b)
 }
 barRefs={
  maskOptions:$('maskOptions'),
  rebuildBtn:document.querySelector('[data-cmd=rebuild]'),
  cleanPanel:$('cleanPanel'),
  maskTarget:$('maskTarget'),
  maskToggle:$('maskToggle'),
  moveBtn:document.querySelector('[data-cmd=move]'),
  addFrameBtns:Array.from(document.querySelectorAll('[data-cmd=addFrame]')),
  maskEditBtn:document.querySelector('[data-cmd=maskEdit]'),
  freehandBtn:document.querySelector('[data-cmd=freehandClean]'),
  brushBtn:document.querySelector('[data-cmd=brushMode]'),
  cropModeBtn:document.querySelector('[data-cmd=cropMode]'),
  viewport:$('viewport'),
  eraser:$('eraser'),
  brush:$('brush')
 };
}
function bars(){
 mountStaticBars();
 const r=barRefs;
 for(const [v,b] of viewButtons.entries())b.classList.toggle('active',!maskEdit&&view===v);
 r.maskOptions.hidden=!maskEdit;
 if(r.rebuildBtn)r.rebuildBtn.hidden=maskFreehand;
 r.cleanPanel.inert=!maskEdit;
 if(!maskEdit)r.cleanPanel.classList.remove('visible');
 scheduleMaskBar();
 if(maskEdit){
  r.maskTarget.textContent=maskFreehand?'คลีนอิสระ (Remove Tool)':bubbleCode(bubble());
  r.maskToggle.hidden=!hasMaskPreview;
  r.maskToggle.textContent=maskPreviewOn?'สลับไปดู Mask (แก้เพิ่ม)':'สลับไปดู Preview';
 }
 r.moveBtn?.classList.toggle('active',move&&!cropMode&&!brushMode&&!eraserMode&&!typeMode);
 for(let i=0;i<r.addFrameBtns.length;i++)r.addFrameBtns[i].classList.toggle('active',drawFrame);
 r.maskEditBtn?.classList.toggle('active',maskEdit&&!maskFreehand);
 r.freehandBtn?.classList.toggle('active',maskEdit&&maskFreehand);
 r.brushBtn?.classList.toggle('active',brushMode);
 r.cropModeBtn?.classList.toggle('active',cropMode);
 r.viewport.classList.toggle('crosshair',drawFrame||maskEdit);
 r.viewport.classList.toggle('crop-active',cropMode);
 r.viewport.classList.toggle('type-mode',typeMode&&!maskEdit&&!cropMode&&!brushMode&&!eraserMode&&!drawFrame);
 if(cropBar){
  cropBar.inert=!cropMode;
  if(!cropMode)cropBar.classList.remove('visible');
  else scheduleCropBar();
 }
 if(brushBar){
  brushBar.inert=!brushMode;
  if(!brushMode)brushBar.classList.remove('visible');
  else scheduleBrushBar();
 }
 if(eraserBadge){
  eraserBadge.inert=!eraserMode;
  if(!eraserMode)eraserBadge.classList.remove('visible');
  else scheduleEraserBadge();
 }
 if(!cropMode&&cropOverlay)cropOverlay.hidden=true;
 r.eraser.classList.toggle('active',erase);r.brush.classList.toggle('active',!erase);
 syncCompareButton();
 updateTextBarVisibility();
 syncAltDuplicateUi();
}
function bounds(b){
 const l=b.text_layer||{},box=l.box||b.box;
 if(l.editor_box)return [...l.editor_box];
 const bx=b.box||box, fs=l.font_size||24;
 const padX=Math.max(16,fs*0.45), padY=Math.max(20,fs*0.65);
 const cx=(box[0]+box[2])/2, cy=(box[1]+box[3])/2;
 const [tw,th]=l.text_size||[box[2]-box[0],box[3]-box[1]];
 const p=page();
 const W=p?p.width:Math.max(bx[2],box[2]), H=p?p.height:Math.max(bx[3],box[3]);
 let fw=Math.min(W,Math.max(bx[2]-bx[0],tw+2*padX));
 let fh=Math.min(H,Math.max(bx[3]-bx[1],th+2*padY));
 fw=Math.max(Math.min(fw,2*cx,2*(W-cx)),Math.min(W,tw));
 fh=Math.max(Math.min(fh,2*cy,2*(H-cy)),Math.min(H,th));
 const ncx=Math.min(Math.max(cx,fw/2),W-fw/2);
 const ncy=Math.min(Math.max(cy,fh/2),H-fh/2);
 return [ncx-fw/2,ncy-fh/2,ncx+fw/2,ncy+fh/2]
}
const historyMap=new Map();
let lastArrowPush={time:0,id:''};
function pageHistory(){
 const hk=key+':'+n;
 if(!historyMap.has(hk))historyMap.set(hk,{undo:[],redo:[]});
 return historyMap.get(hk)
}
function captureTransform(b){
 if(!b)return null;
 const l=b.text_layer||{};
 return {
  id:b.id,
  bubble_box:[...b.box],
  has_text:!!(b.translation&&b.translation.trim()&&(l.box||l.editor_box)),
  editor_box:(l.box||l.editor_box)?bounds(b):null,
  font_size:l.font_size??null,
  rotation:bubbleRotation(b),
  wrapped:l.text??null
 }
}
function sameTransform(a,b){
 if(!a||!b||a.id!==b.id)return false;
 return JSON.stringify(a.bubble_box)===JSON.stringify(b.bubble_box)
  && JSON.stringify(a.editor_box)===JSON.stringify(b.editor_box)
  && a.font_size===b.font_size && a.rotation===b.rotation && a.wrapped===b.wrapped
}
function pushTransformHistory(before,after,label='การปรับตำแหน่ง',coalesceArrow=false){
 if(!before||!after||sameTransform(before,after))return;
 const h=pageHistory(), now=Date.now();
 if(coalesceArrow&&h.undo.length&&lastArrowPush.id===before.id&&now-lastArrowPush.time<500){
  h.undo[h.undo.length-1].after=after;
  lastArrowPush.time=now;
  h.redo=[];
  return
 }
 h.undo.push({before,after,label});
 if(h.undo.length>60)h.undo.shift();
 h.redo=[];
 if(coalesceArrow)lastArrowPush={time:now,id:before.id};
 else lastArrowPush={time:0,id:''}
}
function captureTextEditSnap(b){
 if(!b)return null;
 const l=b.text_layer||{};
 const hadLayer=!!(l&&(l.box||l.editor_box||l.font_size));
 return {
  textEdit:{
   id:b.id,
   translation:String(b.translation||''),
   wrapped:l.text??null,
   had_layer:hadLayer,
   bubble_box:[...b.box],
   editor_box:(l.box||l.editor_box)?bounds(b):null,
   font_choice:b.font_choice||'',
   font_size:l.font_size??null,
   rotation:l.rotation??0,
   alignment:l.alignment||'center',
   color:Array.isArray(l.color)?[...l.color]:null,
   manual_effects:!!l.manual_effects,
   style:hadLayer?{
    stroke:cloneStroke(l.stroke),
    gradient:cloneGradient(l.gradient),
    color_overlay:cloneColorOverlay(l.color_overlay),
    outer_glow:cloneOuterGlow(l.outer_glow),
    motion_blur:cloneMotionBlur(l.motion_blur)
   }:null,
   color_spans:cloneColorSpans(l.color_spans)
  }
 };
}
function captureStyle(b){
 if(!b)return null;
 const l=b.text_layer||{};
 return {
  id:b.id,
  style:{
   stroke:cloneStroke(l.stroke),
   gradient:cloneGradient(l.gradient),
   color_overlay:cloneColorOverlay(l.color_overlay),
   outer_glow:cloneOuterGlow(l.outer_glow),
   motion_blur:cloneMotionBlur(l.motion_blur)
  },
  color_spans:cloneColorSpans(l.color_spans)
 };
}
function sameStyleSnap(a,b){
 if(!a||!b||a.id!==b.id)return false;
 return JSON.stringify(a.style)===JSON.stringify(b.style) && JSON.stringify(a.color_spans||[])===JSON.stringify(b.color_spans||[]);
}
function pushStyleHistory(before,after,label='การปรับ Layer Style'){
 if(!before||!after||sameStyleSnap(before,after))return;
 const h=pageHistory();
 h.undo.push({before,after,label});
 if(h.undo.length>60)h.undo.shift();
 h.redo=[];
 lastArrowPush={time:0,id:''};
}
function captureGroupProps(list){
 const items=[];
 for(const b of (list||[])){
  if(!b)continue;
  const l=b.text_layer||{};
  items.push({
   id:b.id,
   bubble_box:[...b.box],
   has_text:!!(b.translation&&b.translation.trim()&&(l.box||l.editor_box)),
   editor_box:(l.box||l.editor_box)?bounds(b):null,
   font_choice:b.font_choice||'',
   frame_type:b.frame_type||'normal',
   font_size:l.font_size??null,
   rotation:l.rotation??0,
   alignment:l.alignment||'center',
   color:Array.isArray(l.color)?[...l.color]:null,
   wrapped:l.text??null,
   style:{
    stroke:cloneStroke(l.stroke),
    gradient:cloneGradient(l.gradient),
    color_overlay:cloneColorOverlay(l.color_overlay),
    outer_glow:cloneOuterGlow(l.outer_glow),
    motion_blur:cloneMotionBlur(l.motion_blur)
   },
   color_spans:cloneColorSpans(l.color_spans)
  });
 }
 return {groupItems:items};
}
function pushHistoryEntry(before,after,label='การแก้ไข',coalesceKey=''){
 if(!before||!after)return;
 if(JSON.stringify(before)===JSON.stringify(after))return;
 const h=pageHistory(), now=Date.now();
 if(coalesceKey&&h.undo.length&&lastArrowPush.id===coalesceKey&&now-lastArrowPush.time<500){
  h.undo[h.undo.length-1].after=after;
  lastArrowPush.time=now;
  h.redo=[];
  return;
 }
 h.undo.push({before,after,label});
 if(h.undo.length>60)h.undo.shift();
 h.redo=[];
 if(coalesceKey)lastArrowPush={time:now,id:coalesceKey};
 else lastArrowPush={time:0,id:''};
}
async function applyTransformSnap(snap,toastMsg){
 if(!snap||!page())return;
 if(cropMode)cancelCropMode(true);
 await flush();
 if(snap.cropSnapId){
  const res=await api(key+'/page/'+n+'/crop_restore',{snapshot_id:snap.cropSnapId});
  pages[n]=res.page;
  pruneSelection();
  if(!id&&page()?.bubbles.length)setSingleSelection(page().bubbles[0].id);
  origVersion++;origImgKey='';revision++;clearBitmapCache(key,n);
  refresh();info(toastMsg);return;
 }
 if(snap.cleanSnapId){
  const res=await api(key+'/page/'+n+'/clean_restore',{snapshot_id:snap.cleanSnapId});
  if(res?.page)pages[n]=res.page;
  clearBitmapCache(key,n);
  invalidateCurrentPageMaskCache(FREEHAND_MASK_ID);
  if(id)invalidateCurrentPageMaskCache(id);
  revision++;
  image();sidebar();draw();
  info(toastMsg);return;
 }
 if(snap.brushUndoPatchId){
  const res=await api(key+'/page/'+n+'/brush-undo',{patch_id:snap.brushUndoPatchId});
  if(res?.page)pages[n]=res.page;
  clearBitmapCache(key,n);
  revision++;
  const clearP=()=>{
   if((brushMode||eraserMode)&&!maskEdit){
    const c=$('paint');const ctx=getPaintCtx();
    if(c&&ctx)ctx.clearRect(0,0,c.width,c.height);
   }
  };
  if(res?.dirty_patch){
   await commitDirtyPatchesInRaf([res.dirty_patch],clearP);
  }else{
   image({keepPaintUntilReady:true,onCommitted:clearP});
  }
  info(toastMsg);return;
 }
 if(snap.brushRedoPatchId){
  const res=await api(key+'/page/'+n+'/brush-redo',{patch_id:snap.brushRedoPatchId});
  if(res?.page)pages[n]=res.page;
  clearBitmapCache(key,n);
  revision++;
  const clearP=()=>{
   if((brushMode||eraserMode)&&!maskEdit){
    const c=$('paint');const ctx=getPaintCtx();
    if(c&&ctx)ctx.clearRect(0,0,c.width,c.height);
   }
  };
  if(res?.dirty_patch){
   await commitDirtyPatchesInRaf([res.dirty_patch],clearP);
  }else{
   image({keepPaintUntilReady:true,onCommitted:clearP});
  }
  info(toastMsg);return;
 }
 if(snap.overlaySnap){
  const ov=snap.overlaySnap;
  const res=await api(key+'/page/'+n+'/overlays/'+encodeURIComponent(ov.id),{
   name:ov.name,x:ov.x,y:ov.y,width:ov.width,height:ov.height,rotation:ov.rotation,opacity:ov.opacity,visible:ov.visible
  },{method:'PATCH'});
  if(res?.page)pages[n]=res.page;
  selectedOverlayId=ov.id;
  renderImageOverlays();
  info(toastMsg);return;
 }
 if(snap.overlayRestore){
  const rec=snap.overlayRestore;
  const res=await api(key+'/page/'+n+'/overlays',{restore:rec.overlay,index:rec.index});
  if(res?.page)pages[n]=res.page;
  selectedOverlayId=res?.overlay?.id||rec.overlay?.id||'';
  selectedIds.clear();id='';
  draw();info(toastMsg);return;
 }
 if(snap.overlayDeleteId){
  const oid=snap.overlayDeleteId;
  const res=await api(key+'/page/'+n+'/overlays/'+encodeURIComponent(oid),null,{method:'DELETE'});
  if(res?.page)pages[n]=res.page;
  if(selectedOverlayId===oid){selectedOverlayId='';hideOverlayBar()}
  renderImageOverlays();
  info(toastMsg);return;
 }
 if(snap.restoreBubbles){
  const res=await api(key+'/page/'+n+'/restore_bubbles',{items:snap.restoreBubbles});
  pages[n]=res.page;
  const restoredIds=(res.restored_ids||[]).length?res.restored_ids:snap.restoreBubbles.map(x=>x.bubble?.id).filter(Boolean);
  selectedIds.clear();
  for(const rid of restoredIds)selectedIds.add(rid);
  id=restoredIds[restoredIds.length-1]||'';
  pruneSelection();
  sidebar();inspect();draw();syncTextBarValues();
  info(toastMsg);return;
 }
 if(snap.deleteBubbleIds){
  const res=await api(key+'/page/'+n+'/delete_bubbles',{ids:snap.deleteBubbleIds});
  pages[n]=res.page;
  selectedIds.clear();id='';
  if(page()?.bubbles.length)setSingleSelection(page().bubbles[0].id);
  sidebar();inspect();draw();syncTextBarValues();
  info(toastMsg);return;
 }
 if(snap.groupItems){
  const items=[];
  const sel=[];
  for(const g of snap.groupItems){
   const target=page().bubbles.find(b=>b.id===g.id);
   if(!target)continue;
   sel.push(target.id);
   target.box=[...g.bubble_box];
   const payload={id:target.id,bubble_box:[...g.bubble_box]};
   if(g.font_choice){target.font_choice=g.font_choice;payload.font_choice=g.font_choice}
   if(g.frame_type){target.frame_type=g.frame_type;payload.frame_type=g.frame_type;if(!g.font_choice)payload.preserve_font=true}
   if(g.has_text&&g.editor_box){
    target.text_layer=target.text_layer||{};
    target.text_layer.editor_box=[...g.editor_box];
    target.text_layer.box=[...g.editor_box];
    if(g.font_size!=null){target.text_layer.font_size=g.font_size;payload.font_size=g.font_size}
    target.text_layer.rotation=g.rotation??0;
    payload.box=[...g.editor_box];
    payload.rotation=target.text_layer.rotation;
    if(g.alignment){target.text_layer.alignment=g.alignment;payload.alignment=g.alignment}
    if(Array.isArray(g.color)){target.text_layer.color=[...g.color];payload.color=[...g.color]}
    if(g.wrapped!=null){target.text_layer.text=g.wrapped;payload.wrapped=g.wrapped}
    if(g.style){
     const st={stroke:cloneStroke(g.style.stroke),gradient:cloneGradient(g.style.gradient),color_overlay:cloneColorOverlay(g.style.color_overlay),outer_glow:cloneOuterGlow(g.style.outer_glow),motion_blur:cloneMotionBlur(g.style.motion_blur)};
     Object.assign(target.text_layer,st);
     payload.style=st;
    }
    if(Array.isArray(g.color_spans)){
     target.text_layer.color_spans=cloneColorSpans(g.color_spans);
     payload.color_spans=target.text_layer.color_spans;
    }
   }
   items.push(payload);
  }
  if(items.length){
   const res=await api(key+'/page/'+n+'/batch_edit',{items});
   pages[n]=res.page;
   selectedIds.clear();
   for(const sid of sel)selectedIds.add(sid);
   id=sel[sel.length-1]||id;
   pruneSelection();
   sidebar();inspect();draw();syncTextBarValues();
   info(toastMsg);
  }
  return;
 }
 if(snap.fonts){
  const res=await api(key+'/page/'+n+'/page_font',{fonts:snap.fonts});
  pages[n]=res.page;revision++;image();inspect();sidebar();draw();syncTextBarValues();info(toastMsg);return
 }
 if(snap.textEdit){
  const te=snap.textEdit;
  const target=page().bubbles.find(b=>b.id===te.id);
  if(!target)return;
  if(typeEditor)await closeTypeEditor(false);
  setSingleSelection(target.id);
  const nextTr=String(te.translation||'');
  const payload={id:target.id,translation:nextTr};
  if(!nextTr.trim()){
   target.translation='';
   target.text_layer={};
  }else{
   target.translation=nextTr;
   target.text_layer=target.text_layer||{};
   if(te.editor_box){
    target.text_layer.editor_box=[...te.editor_box];
    target.text_layer.box=[...te.editor_box];
    payload.box=[...te.editor_box];
   }
   if(te.font_size!=null){target.text_layer.font_size=te.font_size;payload.font_size=te.font_size}
   target.text_layer.rotation=te.rotation??0;
   payload.rotation=target.text_layer.rotation;
   if(te.alignment){target.text_layer.alignment=te.alignment;payload.alignment=te.alignment}
   if(Array.isArray(te.color)){target.text_layer.color=[...te.color];payload.color=[...te.color]}
   if(te.wrapped!=null){target.text_layer.text=te.wrapped;payload.wrapped=te.wrapped}
   if(te.style&&te.manual_effects){
    const st={stroke:cloneStroke(te.style.stroke),gradient:cloneGradient(te.style.gradient),color_overlay:cloneColorOverlay(te.style.color_overlay),outer_glow:cloneOuterGlow(te.style.outer_glow),motion_blur:cloneMotionBlur(te.style.motion_blur)};
    Object.assign(target.text_layer,st);
    payload.style=st;
   }
   if(Array.isArray(te.color_spans)){
    target.text_layer.color_spans=cloneColorSpans(te.color_spans);
    payload.color_spans=target.text_layer.color_spans;
   }
   payload.preserve_style=true;
  }
  const res=await api(key+'/page/'+n+'/edit',payload);
  reconcileEditedPageInPlace(n,res.page,[target.id]);
  inspect();
  info(toastMsg);
  return;
 }
 if(snap.style){
  const target=page().bubbles.find(b=>b.id===snap.id);
  if(!target)return;
  setSingleSelection(target.id);
  const restoredStyle={
   stroke:cloneStroke(snap.style.stroke),
   gradient:cloneGradient(snap.style.gradient),
   color_overlay:cloneColorOverlay(snap.style.color_overlay),
   outer_glow:cloneOuterGlow(snap.style.outer_glow),
   motion_blur:cloneMotionBlur(snap.style.motion_blur)
  };
  target.text_layer=target.text_layer||{};
  Object.assign(target.text_layer,restoredStyle);
  const editBody={id:target.id,style:restoredStyle};
  if(Array.isArray(snap.color_spans)){
   target.text_layer.color_spans=cloneColorSpans(snap.color_spans);
   editBody.color_spans=target.text_layer.color_spans;
  }
  const res=await api(key+'/page/'+n+'/edit',editBody);
  pages[n]=res.page;
  sidebar();inspect();draw();syncTextBarValues();
  info(toastMsg);
  return;
 }
 const target=page().bubbles.find(b=>b.id===snap.id);
 if(!target)return;
 setSingleSelection(target.id);
 target.box=[...snap.bubble_box];
 const payload={id:target.id,bubble_box:[...snap.bubble_box]};
 if(snap.has_text&&snap.editor_box){
  target.text_layer=target.text_layer||{};
  target.text_layer.editor_box=[...snap.editor_box];
  target.text_layer.box=[...snap.editor_box];
  if(snap.font_size!=null)target.text_layer.font_size=snap.font_size;
  target.text_layer.rotation=snap.rotation??0;
  if(snap.wrapped!=null)target.text_layer.text=snap.wrapped;
  Object.assign(payload,{box:[...snap.editor_box],font_size:target.text_layer.font_size,rotation:target.text_layer.rotation});
  if(snap.wrapped!=null)payload.wrapped=snap.wrapped
 }else if(typeof snap.rotation==='number'){
  setBubbleRotationLocal(target,snap.rotation);
  payload.rotation=snap.rotation;
 }
 const res=await api(key+'/page/'+n+'/edit',payload);
 pages[n]=res.page;
 sidebar();inspect();draw();syncTextBarValues();
 info(toastMsg)
}
async function performUndo(){
 await typeCommitChain.catch(()=>{});
 await brushWriteChain.catch(()=>{});
 const h=pageHistory();
 if(!h.undo.length){info('ไม่มีรายการให้ย้อนกลับ');return}
 const entry=h.undo.pop();
 h.redo.push(entry);
 lastArrowPush={time:0,id:''};
 await applyTransformSnap(entry.before,'Undo: ย้อน'+entry.label)
}
async function performRedo(){
 await typeCommitChain.catch(()=>{});
 await brushWriteChain.catch(()=>{});
 const h=pageHistory();
 if(!h.redo.length){info('ไม่มีรายการให้ทำซ้ำ (Redo)');return}
 const entry=h.redo.pop();
 h.undo.push(entry);
 lastArrowPush={time:0,id:''};
 await applyTransformSnap(entry.after,'Redo: ทำซ้ำ'+entry.label)
}
const loadedFonts=new Map(), readyFonts=new Set(), fontLoadPromises=new Map(), textMetricsCache=new Map();
let _metricsCtx=null, _rotCanvas=null, _rotCtx=null;
function getMetricsCtx(){
 if(!_metricsCtx){
  const c=document.createElement('canvas');
  c.width=1;c.height=1;
  _metricsCtx=c.getContext('2d');
 }
 return _metricsCtx;
}
function measureRotatedInkShift(lines,ms,maxW,fontFamily,sz,lh,alignment,rotDeg){
 const cssCenterX=maxW/2, cssCenterY=(lines.length*lh)/2;
 const diag=Math.hypot(maxW+sz*1.5,lines.length*lh+sz*1.5);
 const rScale=Math.min(1,480/Math.max(1,diag));
 const dim=Math.max(32,Math.ceil(diag*rScale)+8);
 if(!_rotCanvas){
  _rotCanvas=document.createElement('canvas');
  _rotCtx=_rotCanvas.getContext('2d',{willReadFrequently:true});
 }
 if(!_rotCtx)return null;
 _rotCanvas.width=dim;_rotCanvas.height=dim;
 const rctx=_rotCtx;
 rctx.clearRect(0,0,dim,dim);
 rctx.save();
 rctx.translate(dim/2,dim/2);
 rctx.rotate(rotDeg*Math.PI/180);
 rctx.scale(rScale,rScale);
 rctx.font=sz+'px '+fontFamily;
 rctx.textBaseline='alphabetic';
 rctx.textAlign='left';
 rctx.fillStyle='#000';
 for(let i=0;i<lines.length;i++){
  if(!lines[i]||!lines[i].trim())continue;
  const m=ms[i];
  const fA=Number.isFinite(m.fontBoundingBoxAscent)?m.fontBoundingBoxAscent:sz*0.8;
  const fD=Number.isFinite(m.fontBoundingBoxDescent)?m.fontBoundingBoxDescent:sz*0.2;
  const yBase=i*lh+(lh+fA-fD)/2;
  const x0=alignment==='left'?0:alignment==='right'?(maxW-m.width):(maxW-m.width)/2;
  rctx.fillText(lines[i],x0-cssCenterX,yBase-cssCenterY);
 }
 rctx.restore();
 const data=rctx.getImageData(0,0,dim,dim).data;
 let minX=dim, maxX=-1, minY=dim, maxY=-1;
 for(let y=0;y<dim;y++){
  const row=y*dim*4;
  for(let x=0;x<dim;x++){
   if(data[row+x*4+3]>24){
    if(x<minX)minX=x;if(x>maxX)maxX=x;
    if(y<minY)minY=y;if(y>maxY)maxY=y;
   }
  }
 }
 if(maxX<minX||maxY<minY)return null;
 return {
  wx:(dim/2-(minX+maxX+1)/2)/rScale,
  wy:(dim/2-(minY+maxY+1)/2)/rScale
 };
}
function measureTextInkOffset(text,fontFamily,fontSize,alignment='center',rotDeg=0){
 if(!text||!text.trim()||!fontSize)return {dx:0,dy:0};
 const rot=Number.isFinite(Number(rotDeg))?Number(rotDeg):0;
 const primaryFamily=String(fontFamily||'').split(',')[0].trim().replace(/^["']|["']$/g,'');
 const isReady=!primaryFamily||!primaryFamily.startsWith('studio')||readyFonts.has(primaryFamily);
 if(!isReady)return {dx:0,dy:0};
 const cacheKey=fontFamily+'|'+fontSize+'|'+alignment+'|'+rot.toFixed(2)+'|'+text;
 if(textMetricsCache.has(cacheKey))return textMetricsCache.get(cacheKey);
 const ctx=getMetricsCtx();
 if(!ctx)return {dx:0,dy:0};
 const scale=fontSize<64?2:1;
 const sz=fontSize*scale;
 const lh=sz*1.2;
 ctx.font=sz+'px '+fontFamily;
 ctx.textBaseline='alphabetic';
 ctx.textAlign='left';
 const lines=text.split('\n');
 const ms=lines.map(line=>ctx.measureText(line||' '));
 const maxW=Math.max(0,...ms.map((m,i)=>lines[i]?m.width:0));
 const cssCenterX=maxW/2, cssCenterY=(lines.length*lh)/2;
 const rad=rot*Math.PI/180, cosR=Math.cos(rad), sinR=Math.sin(rad);
 let res={dx:0,dy:0};
 if(Math.abs(rot)>=0.05){
  const rotShift=measureRotatedInkShift(lines,ms,maxW,fontFamily,sz,lh,alignment,rot);
  if(rotShift){
   const swx=rotShift.wx/scale, swy=rotShift.wy/scale;
   res={dx:swx*cosR+swy*sinR, dy:-swx*sinR+swy*cosR};
  }
 }else{
  let minX=Infinity, maxX=-Infinity, minY=Infinity, maxY=-Infinity;
  for(let i=0;i<lines.length;i++){
   if(!lines[i]||!lines[i].trim())continue;
   const m=ms[i];
   const fA=Number.isFinite(m.fontBoundingBoxAscent)?m.fontBoundingBoxAscent:sz*0.8;
   const fD=Number.isFinite(m.fontBoundingBoxDescent)?m.fontBoundingBoxDescent:sz*0.2;
   const aA=Number.isFinite(m.actualBoundingBoxAscent)?m.actualBoundingBoxAscent:fA;
   const aD=Number.isFinite(m.actualBoundingBoxDescent)?m.actualBoundingBoxDescent:fD;
   const yBase=i*lh+(lh+fA-fD)/2;
   const aL=Number.isFinite(m.actualBoundingBoxLeft)?m.actualBoundingBoxLeft:0;
   const aR=Number.isFinite(m.actualBoundingBoxRight)?m.actualBoundingBoxRight:m.width;
   const x0=alignment==='left'?0:alignment==='right'?(maxW-m.width):(maxW-m.width)/2;
   minX=Math.min(minX,x0-aL-cssCenterX);maxX=Math.max(maxX,x0+aR-cssCenterX);
   minY=Math.min(minY,yBase-aA-cssCenterY);maxY=Math.max(maxY,yBase+aD-cssCenterY);
  }
  if(Number.isFinite(minX)&&Number.isFinite(maxX)&&Number.isFinite(minY)&&Number.isFinite(maxY)){
   res={dx:-((minX+maxX)/2)/scale, dy:-((minY+maxY)/2)/scale};
  }
 }
 if(isReady){
  if(textMetricsCache.size>512)textMetricsCache.clear();
  textMetricsCache.set(cacheKey,res);
 }
 return res;
}
function measureActualTextSize(text,fontFamily,fontSize){
 if(!text||!String(text).trim()||!fontSize)return null;
 const ctx=getMetricsCtx();
 if(!ctx)return null;
 const scale=fontSize<64?2:1;
 const sz=fontSize*scale;
 const lh=sz*1.2;
 ctx.font=sz+'px '+fontFamily;
 ctx.textBaseline='alphabetic';
 ctx.textAlign='left';
 const lines=String(text).replace(/\r\n/g,'\n').replace(/\r/g,'\n').split('\n');
 const ms=lines.map(line=>ctx.measureText(line||' '));
 const maxW=Math.max(0,...ms.map((m,i)=>{
  if(!lines[i])return 0;
  const inkW=(Number.isFinite(m.actualBoundingBoxLeft)?m.actualBoundingBoxLeft:0)+(Number.isFinite(m.actualBoundingBoxRight)?m.actualBoundingBoxRight:m.width);
  return Math.max(m.width,inkW);
 }));
 let minY=Infinity, maxY=-Infinity;
 for(let i=0;i<lines.length;i++){
  if(!lines[i]||!lines[i].trim())continue;
  const m=ms[i];
  const fA=Number.isFinite(m.fontBoundingBoxAscent)?m.fontBoundingBoxAscent:sz*0.8;
  const fD=Number.isFinite(m.fontBoundingBoxDescent)?m.fontBoundingBoxDescent:sz*0.2;
  const aA=Number.isFinite(m.actualBoundingBoxAscent)?m.actualBoundingBoxAscent:fA;
  const aD=Number.isFinite(m.actualBoundingBoxDescent)?m.actualBoundingBoxDescent:fD;
  const yBase=i*lh+(lh+fA-fD)/2;
  minY=Math.min(minY,yBase-aA);
  maxY=Math.max(maxY,yBase+aD);
 }
 const rawW=maxW/scale;
 const lineBlockH=lines.length*fontSize*1.2;
 const rawH=(Number.isFinite(minY)&&Number.isFinite(maxY))?Math.max(lineBlockH,(maxY-minY)/scale):lineBlockH;
 if(!Number.isFinite(rawW)||!Number.isFinite(rawH)||rawW<=0||rawH<=0)return null;
 return {w:rawW,h:rawH};
}
function expandBoxToFitActualText(b){
 if(!b||!b.text_layer)return false;
 if(!isFontReady(b.font_choice))return false;
 const l=b.text_layer;
 const txt=String(l.text||b.translation||'');
 if(!txt.trim())return false;
 const fs=Number(l.font_size)||24;
 const measured=measureActualTextSize(txt,family(b.font_choice),fs);
 if(!measured)return false;
 const rect=bounds(b);
 const curW=rect[2]-rect[0], curH=rect[3]-rect[1];
 const padX=Math.max(12,Math.round(fs*0.25));
 const padY=Math.max(12,Math.round(fs*0.25));
 const needW=Math.ceil(measured.w+padX*2);
 const needH=Math.ceil(measured.h+padY*2);
 if(needW<=curW&&needH<=curH)return false;
 const cx=(rect[0]+rect[2])/2, cy=(rect[1]+rect[3])/2;
 // Preserve existing visual text center offset relative to editor_box so text never jumps on resize!
 const prevBox=Array.isArray(l.box)&&l.box.length===4?l.box:rect;
 const dxOff=((prevBox[0]+prevBox[2])/2)-cx;
 const dyOff=((prevBox[1]+prevBox[3])/2)-cy;
 const nextW=Math.max(curW,needW);
 const nextH=Math.max(curH,needH);
 const nextRect=[cx-nextW/2,cy-nextH/2,cx+nextW/2,cy+nextH/2];
 l.editor_box=nextRect;
 const rot=Number(l.rotation)||0;
 const tcx=cx+dxOff, tcy=cy+dyOff;
 if(Math.abs(rot)<1e-6){
  l.box=[tcx-nextW/2,tcy-nextH/2,tcx+nextW/2,tcy+nextH/2];
 }else{
  const rad=rot*Math.PI/180, cs=Math.abs(Math.cos(rad)), sn=Math.abs(Math.sin(rad));
  const rw=nextW*cs+nextH*sn, rh=nextW*sn+nextH*cs;
  l.box=[tcx-rw/2,tcy-rh/2,tcx+rw/2,tcy+rh/2];
 }
 l.text_size=[nextW,nextH];
 return true;
}
function hasCachedTextInkOffset(text,fontFamily,fontSize,alignment='center',rotDeg=0){
 if(!text||!text.trim()||!fontSize)return true;
 const rot=Number.isFinite(Number(rotDeg))?Number(rotDeg):0;
 const primaryFamily=String(fontFamily||'').split(',')[0].trim().replace(/^["']|["']$/g,'');
 const isReady=!primaryFamily||!primaryFamily.startsWith('studio')||readyFonts.has(primaryFamily);
 if(!isReady)return true;
 const cacheKey=fontFamily+'|'+fontSize+'|'+alignment+'|'+rot.toFixed(2)+'|'+text;
 return textMetricsCache.has(cacheKey);
}
let deferredPlaceQueue=[], deferredPlaceRaf=0;
function cancelDeferredTextPlacement(){
 if(deferredPlaceRaf){cancelAnimationFrame(deferredPlaceRaf);deferredPlaceRaf=0}
 deferredPlaceQueue.length=0;
}
function flushDeferredTextPlacementBatch(){
 deferredPlaceRaf=0;
 if(!deferredPlaceQueue.length||!page())return;
 const budgetEnd=performance.now()+4.5;
 while(deferredPlaceQueue.length){
  const job=deferredPlaceQueue.shift();
  if(!job||!job.fillLabel?.isConnected)continue;
  applyTextPlacement(job.fillLabel,job.strokeLabel,job.glowLabel,job.b,job.rect,job.textMode,false);
  if(performance.now()>=budgetEnd)break;
 }
 if(deferredPlaceQueue.length)deferredPlaceRaf=requestAnimationFrame(flushDeferredTextPlacementBatch);
}
function applyTextPlacement(fillLabel,strokeLabel,glowLabel,b,rect,textMode,deferIfUncached=false){
 if(!fillLabel)return;
 const l=b?.text_layer||{};
 const txt=textMode&&!l.hidden?(l.text||b.translation||''):'';
 if(!textMode||!txt.trim()){
  fillLabel.style.transform='';
  if(strokeLabel)strokeLabel.style.transform='';
  if(glowLabel)glowLabel.style.transform='';
  return;
 }
 const rectCx=(rect[0]+rect[2])/2, rectCy=(rect[1]+rect[3])/2;
 const tbox=Array.isArray(l.box)&&l.box.length===4?l.box:rect;
 const targetCx=(tbox[0]+tbox[2])/2, targetCy=(tbox[1]+tbox[3])/2;
 const worldDx=targetCx-rectCx, worldDy=targetCy-rectCy;
 const rotDeg=l.rotation||0;
 const rotRad=-(rotDeg*Math.PI/180);
 const cos=Math.cos(rotRad), sin=Math.sin(rotRad);
 const localDx=worldDx*cos-worldDy*sin;
 const localDy=worldDx*sin+worldDy*cos;
 const fam=family(b.font_choice), fs=l.font_size||24, al=l.alignment||'center';
 let metric;
 if(deferIfUncached&&!hasCachedTextInkOffset(txt,fam,fs,al,rotDeg)){
  metric={dx:0,dy:0};
  deferredPlaceQueue.push({fillLabel,strokeLabel,glowLabel,b,rect,textMode});
  if(!deferredPlaceRaf)deferredPlaceRaf=requestAnimationFrame(flushDeferredTextPlacementBatch);
 }else{
  metric=measureTextInkOffset(txt,fam,fs,al,rotDeg);
 }
 const tx=(localDx+metric.dx)*zoom;
 const ty=(localDy+metric.dy)*zoom;
 const tr=(Math.abs(tx)>0.01||Math.abs(ty)>0.01)?'translate('+tx.toFixed(2)+'px,'+ty.toFixed(2)+'px)':'';
 fillLabel.style.transform=tr;
 if(strokeLabel)strokeLabel.style.transform=tr;
 if(glowLabel)glowLabel.style.transform=tr;
}
const SYMBOL_FONT_FALLBACK="'Segoe UI Symbol', 'Arial Unicode MS', 'Noto Sans Symbols 2', sans-serif";
let fontLoadedRedrawTimer=0;
function scheduleFontLoadedRedraw(){
 if(fontLoadedRedrawTimer)clearTimeout(fontLoadedRedrawTimer);
 fontLoadedRedrawTimer=setTimeout(()=>{
  fontLoadedRedrawTimer=0;
  textMetricsCache.clear();
  if(!page())return;
  if(!rescaleOverlayInPlace())draw();
 },40);
}
function isFontReady(font){
 if(!font)return true;
 const name=loadedFonts.get(font);
 return !!name&&readyFonts.has(name);
}
function ensureFontLoaded(font){
 if(!font)return Promise.resolve(SYMBOL_FONT_FALLBACK);
 if(!loadedFonts.has(font)){
  const name='studio'+loadedFonts.size;
  loadedFonts.set(font,name);
  const f=new FontFace(name,'url("/api/font/'+encodeURIComponent(font)+'")');
  const prom=f.load().then(face=>{
   document.fonts.add(face);
   readyFonts.add(name);
   scheduleFontLoadedRedraw();
   return '"'+name+'", '+SYMBOL_FONT_FALLBACK;
  }).catch(()=>SYMBOL_FONT_FALLBACK);
  fontLoadPromises.set(font,prom);
  return prom;
 }
 const name=loadedFonts.get(font);
 if(readyFonts.has(name))return Promise.resolve('"'+name+'", '+SYMBOL_FONT_FALLBACK);
 return fontLoadPromises.get(font)||Promise.resolve('"'+name+'", '+SYMBOL_FONT_FALLBACK);
}
function family(font){
 if(!font)return SYMBOL_FONT_FALLBACK;
 if(!loadedFonts.has(font))ensureFontLoaded(font);
 return '"'+loadedFonts.get(font)+'", '+SYMBOL_FONT_FALLBACK;
}
function rgbToHexUpper(c){
 return '#'+(c||[0,0,0]).map(x=>Math.max(0,Math.min(255,Math.round(Number(x)||0))).toString(16).padStart(2,'0')).join('').toUpperCase();
}
function hexToRgb(col){
 if(Array.isArray(col)&&col.length>=3)return [Number(col[0])||0,Number(col[1])||0,Number(col[2])||0];
 let s=String(col||'#FFFFFF').trim().replace(/^#/,'');
 if(s.length===3)s=s[0]+s[0]+s[1]+s[1]+s[2]+s[2];
 return [parseInt(s.slice(0,2),16)||0,parseInt(s.slice(2,4),16)||0,parseInt(s.slice(4,6),16)||0];
}
const STROKE_POSITIONS=['outside','center','inside'];
const STROKE_POS_LABELS={outside:'Outside',center:'Center',inside:'Inside'};
const STROKE_BLEND_MAP={normal:'Normal',multiply:'Multiply',screen:'Screen',overlay:'Overlay'};
function normalizeStroke(raw){
 const s=raw||{};
 const col=hexToRgb(Array.isArray(s.color)&&s.color.length===3?s.color:(typeof s.color==='string'?s.color:[255,255,255]));
 const rawSize=Number(s.size);
 const size=Number.isFinite(rawSize)?Math.max(1,Math.min(20,Math.round(rawSize))):3;
 const rawPos=String(s.position||'').trim().toLowerCase();
 const position=STROKE_POSITIONS.includes(rawPos)?rawPos:'outside';
 const rawOpct=s.opacity;
 const opacity=typeof rawOpct==='number'&&Number.isFinite(rawOpct)?Math.max(0,Math.min(100,Math.round(rawOpct))):100;
 const rawBm=String(s.blend_mode||'').trim().toLowerCase();
 const blend_mode=STROKE_BLEND_MAP[rawBm]||'Normal';
 return {enabled:!!s.enabled,color:col,size,position,opacity,blend_mode};
}
const strokeFilterNodes=new Map();
function ensureInsideStrokeFilter(bid,radiusPx){
 const defs=$('strokeSvgDefs')?.querySelector('defs');
 if(!defs)return '';
 const fkey='sin_'+String(bid||'cur').replace(/[^a-zA-Z0-9_-]/g,'_');
 const r=Math.max(0.5,Math.min(100,Number(radiusPx)||1));
 const rStr=r.toFixed(2);
 let entry=strokeFilterNodes.get(fkey);
 if(!entry){
  const NS='http://www.w3.org/2000/svg';
  const flt=document.createElementNS(NS,'filter');
  flt.setAttribute('id',fkey);
  flt.setAttribute('x','-10%');
  flt.setAttribute('y','-10%');
  flt.setAttribute('width','120%');
  flt.setAttribute('height','120%');
  const morph=document.createElementNS(NS,'feMorphology');
  morph.setAttribute('in','SourceAlpha');
  morph.setAttribute('operator','erode');
  morph.setAttribute('radius',rStr);
  morph.setAttribute('result','eroded');
  const comp=document.createElementNS(NS,'feComposite');
  comp.setAttribute('in','SourceGraphic');
  comp.setAttribute('in2','eroded');
  comp.setAttribute('operator','out');
  flt.append(morph,comp);
  defs.append(flt);
  entry={flt,morph,lastRadius:rStr};
  strokeFilterNodes.set(fkey,entry);
 }else if(entry.lastRadius!==rStr){
  entry.morph.setAttribute('radius',rStr);
  entry.lastRadius=rStr;
 }
 return 'url(#'+fkey+')';
}
const outerGlowFilterNodes=new Map();
function ensureOuterGlowGainFilter(gain){
 const defs=$('strokeSvgDefs')?.querySelector('defs');
 if(!defs)return '';
 const g=Math.max(1,Math.min(16,Number(gain)||2));
 const fkey='ogg_'+Math.round(g*100);
 if(!outerGlowFilterNodes.has(fkey)){
  const NS='http://www.w3.org/2000/svg';
  const flt=document.createElementNS(NS,'filter');
  flt.setAttribute('id',fkey);
  flt.setAttribute('x','-200%');
  flt.setAttribute('y','-200%');
  flt.setAttribute('width','500%');
  flt.setAttribute('height','500%');
  flt.setAttribute('color-interpolation-filters','sRGB');
  const ct=document.createElementNS(NS,'feComponentTransfer');
  const fa=document.createElementNS(NS,'feFuncA');
  fa.setAttribute('type','linear');
  fa.setAttribute('slope',g.toFixed(3));
  fa.setAttribute('intercept','0');
  ct.append(fa);
  flt.append(ct);
  defs.append(flt);
  outerGlowFilterNodes.set(fkey,flt);
 }
 return 'url(#'+fkey+')';
}
const motionBlurFilterNodes=new Map();
function ensureMotionBlurFilter(bid,localAngleDeg,distScreenPx,boxWPx,boxHPx){
 const defs=$('strokeSvgDefs')?.querySelector('defs');
 if(!defs)return '';
 const dist=Number(distScreenPx)||0;
 if(!Number.isFinite(dist)||dist<=1.05)return '';
 const fkey='mb_'+String(bid||'cur').replace(/[^a-zA-Z0-9_-]/g,'_');
 const K=Math.max(2,Math.min(8,Math.ceil(Math.log2(Math.max(2,dist*1.15)))));
 const taps=1<<K;
 const step=(dist-1)/(taps-1);
 const rad=(Number(localAngleDeg)||0)*Math.PI/180;
 const ux=Math.cos(rad), uy=-Math.sin(rad);
 const padPx=Math.ceil(dist)+28;
 const filtW=Math.ceil(Math.max(240,Number(boxWPx)||120)*1.35)+padPx*2;
 const filtH=Math.ceil(Math.max(120,Number(boxHPx)||60)*1.35)+padPx*2;
 const sig=K+'|'+localAngleDeg.toFixed(2)+'|'+dist.toFixed(2)+'|'+padPx+'|'+filtW+'|'+filtH;
 let entry=motionBlurFilterNodes.get(fkey);
 if(entry&&entry.lastSig===sig)return 'url(#'+fkey+')';
 const NS='http://www.w3.org/2000/svg';
 if(!entry){
  const flt=document.createElementNS(NS,'filter');
  flt.setAttribute('id',fkey);
  flt.setAttribute('filterUnits','userSpaceOnUse');
  flt.setAttribute('color-interpolation-filters','sRGB');
  defs.append(flt);
  entry={flt,stages:[],activeK:0,lastSig:''};
  motionBlurFilterNodes.set(fkey,entry);
 }
 const flt=entry.flt;
 flt.setAttribute('x',String(-padPx));
 flt.setAttribute('y',String(-padPx));
 flt.setAttribute('width',String(filtW));
 flt.setAttribute('height',String(filtH));
 if(entry.activeK!==K){
  flt.replaceChildren();
  entry.stages=[];
  for(let k=0;k<K;k++){
   const prevIn=k===0?'SourceGraphic':('mb_s'+k);
   const resA='mb_a'+k, resB='mb_b'+k, resOut='mb_s'+(k+1);
   const neg=document.createElementNS(NS,'feOffset');
   neg.setAttribute('in',prevIn);
   neg.setAttribute('result',resA);
   const pos=document.createElementNS(NS,'feOffset');
   pos.setAttribute('in',prevIn);
   pos.setAttribute('result',resB);
   const comp=document.createElementNS(NS,'feComposite');
   comp.setAttribute('in',resA);
   comp.setAttribute('in2',resB);
   comp.setAttribute('operator','arithmetic');
   comp.setAttribute('k1','0');
   comp.setAttribute('k2','0.5');
   comp.setAttribute('k3','0.5');
   comp.setAttribute('k4','0');
   comp.setAttribute('result',resOut);
   flt.append(neg,pos,comp);
   entry.stages.push({neg,pos,comp});
  }
  entry.activeK=K;
 }
 for(let k=0;k<K;k++){
  const halfStep=(1<<k)*(step*0.5);
  const dx=halfStep*ux, dy=halfStep*uy;
  const st=entry.stages[k];
  st.neg.setAttribute('dx',(-dx).toFixed(3));
  st.neg.setAttribute('dy',(-dy).toFixed(3));
  st.pos.setAttribute('dx',dx.toFixed(3));
  st.pos.setAttribute('dy',dy.toFixed(3));
 }
 entry.lastSig=sig;
 return 'url(#'+fkey+')';
}
function normalizeGradient(raw){
 const g=raw||{};
 const sc=Array.isArray(g.start_color)&&g.start_color.length===3?g.start_color:[255,255,255];
 const ec=Array.isArray(g.end_color)&&g.end_color.length===3?g.end_color:[200,200,200];
 let stops=[];
 if(Array.isArray(g.stops)&&g.stops.length>=2){
  stops=g.stops.map(st=>({
   pos:Math.max(0,Math.min(100,Math.round(Number(st.pos)||0))),
   color:rgbToHexUpper(hexToRgb(st.color))
  })).sort((a,b)=>a.pos-b.pos);
 }else{
  stops=[{pos:0,color:rgbToHexUpper(sc)},{pos:100,color:rgbToHexUpper(ec)}];
 }
 let ang=typeof g.angle==='number'&&Number.isFinite(g.angle)?Math.round(g.angle):90;
 while(ang>180)ang-=360;while(ang<-180)ang+=360;
 const scale=typeof g.scale==='number'&&Number.isFinite(g.scale)?Math.max(10,Math.min(150,Math.round(g.scale))):100;
 const opacity=typeof g.opacity==='number'&&Number.isFinite(g.opacity)?Math.max(0,Math.min(100,Math.round(g.opacity))):100;
 const style=['linear','radial','reflected'].includes(g.style)?g.style:'linear';
 const blend_mode=['normal','multiply','screen','overlay'].includes(g.blend_mode)?g.blend_mode:'normal';
 return {
  enabled:!!g.enabled,
  start_color:hexToRgb(stops[0].color),
  end_color:hexToRgb(stops[stops.length-1].color),
  stops,
  angle:ang,
  scale,
  opacity,
  reverse:!!g.reverse,
  style,
  blend_mode,
  align_with_layer:g.align_with_layer!==false
 };
}
const COLOR_OVERLAY_BLEND_MODES=['normal','multiply','screen','overlay'];
const COLOR_OVERLAY_BLEND_LABELS={normal:'Normal',multiply:'Multiply',screen:'Screen',overlay:'Overlay'};
function normalizeColorOverlay(raw){
 const co=raw||{};
 const colRgb=hexToRgb(Array.isArray(co.color)&&co.color.length===3?co.color:(typeof co.color==='string'?co.color:'#ef4444'));
 const color=rgbToHexUpper(colRgb).toLowerCase();
 const rawBm=String(co.blend_mode||'').trim().toLowerCase();
 const blend_mode=COLOR_OVERLAY_BLEND_MODES.includes(rawBm)?rawBm:'normal';
 const rawOpct=co.opacity;
 const opacity=typeof rawOpct==='number'&&Number.isFinite(rawOpct)?Math.max(0,Math.min(100,Math.round(rawOpct))):100;
 return {enabled:!!co.enabled,color,blend_mode,opacity};
}
const OUTER_GLOW_BLEND_MODES=['screen','normal','linear_dodge','multiply'];
function normalizeOuterGlow(raw){
 const og=raw||{};
 const colRgb=hexToRgb(Array.isArray(og.color)&&og.color.length===3?og.color:(typeof og.color==='string'?og.color:'#ffffff'));
 const color=rgbToHexUpper(colRgb).toLowerCase();
 const rawBm=String(og.blend_mode||'').trim().toLowerCase().replace(/\s+/g,'_');
 const blend_mode=OUTER_GLOW_BLEND_MODES.includes(rawBm)?rawBm:'screen';
 const rawOpct=og.opacity;
 const opacity=typeof rawOpct==='number'&&Number.isFinite(rawOpct)?Math.max(0,Math.min(100,Math.round(rawOpct))):75;
 const rawSpread=og.spread;
 const spread=typeof rawSpread==='number'&&Number.isFinite(rawSpread)?Math.max(0,Math.min(100,Math.round(rawSpread))):10;
 const rawSize=og.size;
 const size=typeof rawSize==='number'&&Number.isFinite(rawSize)?Math.max(0,Math.min(250,Math.round(rawSize))):12;
 return {enabled:!!og.enabled,color,blend_mode,opacity,spread,size};
}
function normalizeMotionBlurAngle(deg){
 let a=Number(deg);
 if(!Number.isFinite(a))return 0;
 while(a>90)a-=180;
 while(a<-90)a+=180;
 a=Math.round(a);
 if(a>90)a-=180;
 else if(a<-90)a+=180;
 return a;
}
function normalizeMotionBlur(raw){
 const mb=raw||{};
 const angle=typeof mb.angle==='number'&&Number.isFinite(mb.angle)?normalizeMotionBlurAngle(mb.angle):0;
 const rawDist=mb.distance;
 const distance=typeof rawDist==='number'&&Number.isFinite(rawDist)?Math.max(1,Math.min(150,Math.round(rawDist))):16;
 return {enabled:!!mb.enabled,angle,distance};
}
const LAST_FX_STROKE_KEY='manhwa_last_fx_stroke';
const LAST_FX_GRADIENT_KEY='manhwa_last_fx_gradient';
const LAST_FX_COLOR_OVERLAY_KEY='manhwa_last_fx_color_overlay';
const LAST_FX_OUTER_GLOW_KEY='manhwa_last_fx_outer_glow';
const LAST_FX_MOTION_BLUR_KEY='manhwa_last_fx_motion_blur';
function cloneStroke(raw){
 const s=normalizeStroke(raw);
 return {enabled:!!s.enabled,color:[...s.color],size:s.size,position:s.position,opacity:s.opacity,blend_mode:s.blend_mode};
}
function cloneGradient(raw){
 const g=normalizeGradient(raw);
 return {
  enabled:!!g.enabled,
  start_color:[...g.start_color],
  end_color:[...g.end_color],
  stops:g.stops.map(st=>({pos:st.pos,color:st.color})),
  angle:g.angle,
  scale:g.scale,
  opacity:g.opacity,
  reverse:!!g.reverse,
  style:g.style,
  blend_mode:g.blend_mode,
  align_with_layer:g.align_with_layer!==false
 };
}
function cloneColorOverlay(raw){
 const co=normalizeColorOverlay(raw);
 return {enabled:!!co.enabled,color:co.color,blend_mode:co.blend_mode,opacity:co.opacity};
}
function cloneOuterGlow(raw){
 const og=normalizeOuterGlow(raw);
 return {enabled:!!og.enabled,color:og.color,blend_mode:og.blend_mode,opacity:og.opacity,spread:og.spread,size:og.size};
}
function cloneMotionBlur(raw){
 const mb=normalizeMotionBlur(raw);
 return {enabled:!!mb.enabled,angle:mb.angle,distance:mb.distance};
}
function isDefaultStrokeParams(raw){
 const s=normalizeStroke(raw);
 return s.color[0]===255&&s.color[1]===255&&s.color[2]===255
  && s.size===3 && s.position==='outside' && s.opacity===100 && s.blend_mode==='Normal';
}
function isDefaultGradientParams(raw){
 const g=normalizeGradient(raw);
 return g.stops.length===2
  && g.stops[0].pos===0 && g.stops[0].color==='#FFFFFF'
  && g.stops[1].pos===100 && g.stops[1].color==='#C8C8C8'
  && g.angle===90 && g.scale===100 && g.opacity===100
  && !g.reverse && g.style==='linear' && g.blend_mode==='normal' && g.align_with_layer===true;
}
function isDefaultColorOverlayParams(raw){
 const co=normalizeColorOverlay(raw);
 return co.color==='#ef4444' && co.blend_mode==='normal' && co.opacity===100;
}
function isDefaultOuterGlowParams(raw){
 const og=normalizeOuterGlow(raw);
 return og.color==='#ffffff' && og.blend_mode==='screen' && og.opacity===75 && og.spread===10 && og.size===12;
}
function isDefaultMotionBlurParams(raw){
 const mb=normalizeMotionBlur(raw);
 return mb.angle===0 && mb.distance===16;
}
function hasOwnStroke(raw){
 if(!raw||typeof raw!=='object')return false;
 return !!raw.enabled || !isDefaultStrokeParams(raw);
}
function hasOwnGradient(raw){
 if(!raw||typeof raw!=='object')return false;
 return !!raw.enabled || !isDefaultGradientParams(raw);
}
function hasOwnColorOverlay(raw){
 if(!raw||typeof raw!=='object')return false;
 return !!raw.enabled || !isDefaultColorOverlayParams(raw);
}
function hasOwnOuterGlow(raw){
 if(!raw||typeof raw!=='object')return false;
 return !!raw.enabled || !isDefaultOuterGlowParams(raw);
}
function hasOwnMotionBlur(raw){
 if(!raw||typeof raw!=='object')return false;
 return !!raw.enabled || !isDefaultMotionBlurParams(raw);
}
function loadLastFxStroke(){
 try{
  const raw=localStorage.getItem(LAST_FX_STROKE_KEY);
  if(!raw)return null;
  const parsed=JSON.parse(raw);
  if(!parsed||typeof parsed!=='object')return null;
  return cloneStroke({...parsed,enabled:true});
 }catch{return null}
}
function saveLastFxStroke(stroke){
 if(!stroke||typeof stroke!=='object')return;
 const s=cloneStroke(stroke);
 const payload={color:[...s.color],size:s.size,position:s.position,opacity:s.opacity,blend_mode:s.blend_mode};
 try{localStorage.setItem(LAST_FX_STROKE_KEY,JSON.stringify(payload))}catch{}
}
function loadLastFxGradient(){
 try{
  const raw=localStorage.getItem(LAST_FX_GRADIENT_KEY);
  if(!raw)return null;
  const parsed=JSON.parse(raw);
  if(!parsed||typeof parsed!=='object')return null;
  return cloneGradient({...parsed,enabled:true});
 }catch{return null}
}
function saveLastFxGradient(grad){
 if(!grad||typeof grad!=='object')return;
 const g=cloneGradient(grad);
 const payload={
  start_color:[...g.start_color],
  end_color:[...g.end_color],
  stops:g.stops.map(st=>({pos:st.pos,color:st.color})),
  angle:g.angle,
  scale:g.scale,
  opacity:g.opacity,
  reverse:g.reverse,
  style:g.style,
  blend_mode:g.blend_mode,
  align_with_layer:g.align_with_layer
 };
 try{localStorage.setItem(LAST_FX_GRADIENT_KEY,JSON.stringify(payload))}catch{}
}
function loadLastFxColorOverlay(){
 try{
  const raw=localStorage.getItem(LAST_FX_COLOR_OVERLAY_KEY);
  if(!raw)return null;
  const parsed=JSON.parse(raw);
  if(!parsed||typeof parsed!=='object')return null;
  return cloneColorOverlay({...parsed,enabled:true});
 }catch{return null}
}
function saveLastFxColorOverlay(overlay){
 if(!overlay||typeof overlay!=='object')return;
 const co=cloneColorOverlay(overlay);
 const payload={color:co.color,blend_mode:co.blend_mode,opacity:co.opacity};
 try{localStorage.setItem(LAST_FX_COLOR_OVERLAY_KEY,JSON.stringify(payload))}catch{}
}
function loadLastFxOuterGlow(){
 try{
  const raw=localStorage.getItem(LAST_FX_OUTER_GLOW_KEY);
  if(!raw)return null;
  const parsed=JSON.parse(raw);
  if(!parsed||typeof parsed!=='object')return null;
  return cloneOuterGlow({...parsed,enabled:true});
 }catch{return null}
}
function saveLastFxOuterGlow(glow){
 if(!glow||typeof glow!=='object')return;
 const og=cloneOuterGlow(glow);
 const payload={color:og.color,blend_mode:og.blend_mode,opacity:og.opacity,spread:og.spread,size:og.size};
 try{localStorage.setItem(LAST_FX_OUTER_GLOW_KEY,JSON.stringify(payload))}catch{}
}
function loadLastFxMotionBlur(){
 try{
  const raw=localStorage.getItem(LAST_FX_MOTION_BLUR_KEY);
  if(!raw)return null;
  const parsed=JSON.parse(raw);
  if(!parsed||typeof parsed!=='object')return null;
  return cloneMotionBlur({...parsed,enabled:true});
 }catch{return null}
}
function saveLastFxMotionBlur(mbRaw){
 if(!mbRaw||typeof mbRaw!=='object')return;
 const mb=cloneMotionBlur(mbRaw);
 const payload={angle:mb.angle,distance:mb.distance};
 try{localStorage.setItem(LAST_FX_MOTION_BLUR_KEY,JSON.stringify(payload))}catch{}
}
function resolveStrokeForEnable(raw){
 if(hasOwnStroke(raw))return cloneStroke({...raw,enabled:true});
 const last=loadLastFxStroke();
 if(last)return cloneStroke({...last,enabled:true});
 return cloneStroke({enabled:true});
}
function resolveGradientForEnable(raw){
 if(hasOwnGradient(raw))return cloneGradient({...raw,enabled:true});
 const last=loadLastFxGradient();
 if(last)return cloneGradient({...last,enabled:true});
 return cloneGradient({enabled:true});
}
function resolveColorOverlayForEnable(raw){
 if(hasOwnColorOverlay(raw))return cloneColorOverlay({...raw,enabled:true});
 const last=loadLastFxColorOverlay();
 if(last)return cloneColorOverlay({...last,enabled:true});
 return cloneColorOverlay({enabled:true});
}
function resolveOuterGlowForEnable(raw){
 if(hasOwnOuterGlow(raw))return cloneOuterGlow({...raw,enabled:true});
 const last=loadLastFxOuterGlow();
 if(last)return cloneOuterGlow({...last,enabled:true});
 return cloneOuterGlow({enabled:true});
}
function resolveMotionBlurForEnable(raw){
 if(hasOwnMotionBlur(raw))return cloneMotionBlur({...raw,enabled:true});
 const last=loadLastFxMotionBlur();
 if(last)return cloneMotionBlur({...last,enabled:true});
 return cloneMotionBlur({enabled:true});
}
function sampleGradientAt(stops,posPct){
 const sorted=[...stops].sort((a,b)=>a.pos-b.pos);
 if(!sorted.length)return '#FFFFFF';
 if(posPct<=sorted[0].pos)return rgbToHexUpper(hexToRgb(sorted[0].color));
 if(posPct>=sorted[sorted.length-1].pos)return rgbToHexUpper(hexToRgb(sorted[sorted.length-1].color));
 for(let i=0;i<sorted.length-1;i++){
  const a=sorted[i],b=sorted[i+1];
  if(posPct>=a.pos&&posPct<=b.pos){
   const t=(posPct-a.pos)/Math.max(1e-6,b.pos-a.pos);
   const ca=hexToRgb(a.color),cb=hexToRgb(b.color);
   return rgbToHexUpper([ca[0]+(cb[0]-ca[0])*t,ca[1]+(cb[1]-ca[1])*t,ca[2]+(cb[2]-ca[2])*t]);
  }
 }
 return rgbToHexUpper(hexToRgb(sorted[sorted.length-1].color));
}
function blendChannel(b,g,mode){
 const bn=b/255,gn=g/255;
 let out=gn;
 if(mode==='multiply')out=bn*gn;
 else if(mode==='screen')out=1-(1-bn)*(1-gn);
 else if(mode==='overlay')out=bn<0.5?2*bn*gn:1-2*(1-bn)*(1-gn);
 return Math.round(Math.max(0,Math.min(255,out*255)));
}
function blendRgb(base,top,mode,opacityPct){
 const a=Math.max(0,Math.min(1,(opacityPct??100)/100));
 return [0,1,2].map(i=>{
  const bl=blendChannel(base[i],top[i],mode);
  return Math.round(base[i]*(1-a)+bl*a);
 });
}
function buildBarGradientCss(stops,reverse=false){
 let list=stops.map(s=>({pos:reverse?100-s.pos:s.pos,color:s.color})).sort((a,b)=>a.pos-b.pos);
 return 'linear-gradient(90deg,'+list.map(s=>s.color+' '+s.pos+'%').join(',')+')';
}
function buildCssGradient(rawGrad,baseColor,rawColorOverlay=null){
 const g=normalizeGradient(rawGrad);
 const base=Array.isArray(baseColor)&&baseColor.length===3?baseColor:[0,0,0];
 const co=rawColorOverlay?normalizeColorOverlay(rawColorOverlay):null;
 const coOn=!!(co&&co.enabled&&co.opacity>0);
 const coRgb=coOn?hexToRgb(co.color):null;
 const scl=g.scale/100;
 let ordered=g.stops.map(s=>{
  let cRgb=blendRgb(base,hexToRgb(s.color),g.blend_mode,g.opacity);
  if(coOn)cRgb=blendRgb(cRgb,coRgb,co.blend_mode,co.opacity);
  return {pos:g.reverse?100-s.pos:s.pos,rgb:cRgb};
 }).sort((a,b)=>a.pos-b.pos);
 const fmt=c=>'rgb('+c[0]+','+c[1]+','+c[2]+')';
 const cssAngle=90-g.angle;
 if(g.style==='radial'){
  const parts=ordered.map(s=>fmt(s.rgb)+' '+(s.pos*scl).toFixed(2)+'%');
  return 'radial-gradient(circle at center,'+parts.join(',')+')';
 }
 if(g.style==='reflected'){
  const left=ordered.slice().reverse().map(s=>fmt(s.rgb)+' '+(50-(s.pos/2)*scl).toFixed(2)+'%');
  const right=ordered.map(s=>fmt(s.rgb)+' '+(50+(s.pos/2)*scl).toFixed(2)+'%');
  return 'linear-gradient('+cssAngle+'deg,'+left.concat(right).join(',')+')';
 }
 const parts=ordered.map(s=>fmt(s.rgb)+' '+(50+(s.pos-50)*scl).toFixed(2)+'%');
 return 'linear-gradient('+cssAngle+'deg,'+parts.join(',')+')';
}
function applyLabelEffects(fillLabel,strokeLabel,glowLabel,l,textMode,bid){
 if(!fillLabel)return;
 const s=normalizeStroke(l?.stroke), g=l?.gradient, co=normalizeColorOverlay(l?.color_overlay), og=normalizeOuterGlow(l?.outer_glow), mb=normalizeMotionBlur(l?.motion_blur);
 const active=textMode&&!l?.hidden;
 const baseRgb=Array.isArray(l?.color)&&l.color.length===3?l.color:[0,0,0];
 const rotDeg=Number(l?.rotation)||0;
 const refBox=l?.editor_box||l?.box;
 const boxWPx=Array.isArray(refBox)&&refBox.length===4?Math.max(24,(refBox[2]-refBox[0])*zoom):120;
 const boxHPx=Array.isArray(refBox)&&refBox.length===4?Math.max(24,(refBox[3]-refBox[1])*zoom):48;
 const gKey=active&&g?.enabled?(g.style+':'+g.angle+':'+g.scale+':'+(g.reverse?1:0)+':'+JSON.stringify(g.stops||[])):'0';
 const sKey=active&&s.enabled?(s.size+':'+s.position+':'+s.opacity+':'+s.blend_mode+':'+s.color.join(',')):'0';
 const coKey=active&&co.enabled?(co.color+':'+co.opacity+':'+co.blend_mode):'0';
 const ogKey=active&&og.enabled?(og.color+':'+og.size+':'+og.spread+':'+og.opacity+':'+og.blend_mode):'0';
 const mbKey=active&&mb.enabled&&mb.distance>0?(mb.angle+':'+mb.distance+':'+rotDeg.toFixed(1)+':'+Math.round(boxWPx)+'x'+Math.round(boxHPx)):'0';
 const fxSig=(active?'1':'0')+'|'+zoom.toFixed(4)+'|'+baseRgb.join(',')+'|'+sKey+'|'+gKey+'|'+coKey+'|'+ogKey+'|'+mbKey;
 if(fillLabel.dataset.fxSig===fxSig)return;
 fillLabel.dataset.fxSig=fxSig;
 const mbUrl=(active&&mb.enabled&&mb.distance>0)?ensureMotionBlurFilter(bid,mb.angle+rotDeg,mb.distance*zoom,boxWPx,boxHPx):'';
 fillLabel.dataset.motionBlur=(active&&mb.enabled&&mb.distance>0)?(mb.angle+':'+mb.distance):'';
 fillLabel.style.filter=mbUrl;
 fillLabel.style.zIndex='2';
 fillLabel.style.webkitTextStroke='';
 fillLabel.style.paintOrder='';
 if(active&&co.enabled){
  fillLabel.dataset.colorOverlay=co.color;
  fillLabel.dataset.colorOverlayOpacity=String(co.opacity);
  fillLabel.dataset.colorOverlayBlend=co.blend_mode;
 }else{
  fillLabel.dataset.colorOverlay='';
  fillLabel.dataset.colorOverlayOpacity='';
  fillLabel.dataset.colorOverlayBlend='';
 }
 if(active&&g?.enabled){
  fillLabel.style.color='';
  fillLabel.style.backgroundImage=buildCssGradient(g,baseRgb,co);
  fillLabel.style.backgroundClip='text';
  fillLabel.style.webkitBackgroundClip='text';
  fillLabel.style.webkitTextFillColor='transparent';
 }else if(active&&co.enabled&&co.opacity>0){
  const mixed=blendRgb(baseRgb,hexToRgb(co.color),co.blend_mode,co.opacity);
  fillLabel.style.color=rgb(mixed);
  fillLabel.style.backgroundImage='';
  fillLabel.style.backgroundClip='';
  fillLabel.style.webkitBackgroundClip='';
  fillLabel.style.webkitTextFillColor='';
 }else{
  fillLabel.style.color='';
  fillLabel.style.backgroundImage='';
  fillLabel.style.backgroundClip='';
  fillLabel.style.webkitBackgroundClip='';
  fillLabel.style.webkitTextFillColor='';
 }
 if(strokeLabel){
  if(active&&s.enabled){
   const colStr=rgb(s.color);
   strokeLabel.hidden=false;
   strokeLabel.dataset.strokePosition=s.position;
   strokeLabel.style.opacity=String(s.opacity/100);
   strokeLabel.style.mixBlendMode=s.blend_mode.toLowerCase();
   if(s.position==='outside'){
    strokeLabel.style.zIndex='1';
    strokeLabel.style.webkitTextStroke=(2*s.size*zoom)+'px '+colStr;
    strokeLabel.style.webkitTextFillColor=colStr;
    strokeLabel.style.color=colStr;
    strokeLabel.style.paintOrder='stroke fill';
    strokeLabel.style.filter=mbUrl;
   }else if(s.position==='center'){
    strokeLabel.style.zIndex='3';
    strokeLabel.style.webkitTextStroke=(s.size*zoom)+'px '+colStr;
    strokeLabel.style.webkitTextFillColor='transparent';
    strokeLabel.style.color='transparent';
    strokeLabel.style.paintOrder='stroke fill';
    strokeLabel.style.filter=mbUrl;
   }else{
    strokeLabel.style.zIndex='3';
    strokeLabel.style.webkitTextStroke='';
    strokeLabel.style.paintOrder='';
    strokeLabel.style.color=colStr;
    strokeLabel.style.webkitTextFillColor=colStr;
    const inUrl=ensureInsideStrokeFilter(bid,s.size*zoom);
    strokeLabel.style.filter=inUrl?(inUrl+(mbUrl?(' '+mbUrl):'')):mbUrl;
   }
  }else{
   strokeLabel.hidden=true;
   strokeLabel.dataset.strokePosition='';
   strokeLabel.style.zIndex='1';
   strokeLabel.style.webkitTextStroke='';
   strokeLabel.style.webkitTextFillColor='';
   strokeLabel.style.color='';
   strokeLabel.style.paintOrder='';
   strokeLabel.style.opacity='';
   strokeLabel.style.mixBlendMode='';
   strokeLabel.style.filter='';
  }
 }
 if(glowLabel){
  const hasGlow=!!(active&&og.enabled&&og.opacity>0&&og.size>0);
  glowLabel.parentElement?.classList.toggle('has-glow',hasGlow);
  if(hasGlow){
   const colStr=og.color;
   const sizePx=og.size*zoom;
   const spreadFrac=og.spread/100;
   const extraStroke=(s.enabled&&s.position==='outside')?(s.size*zoom):((s.enabled&&s.position==='center')?(s.size*zoom*0.5):0);
   // Tuned 1:1 to Photoshop/Photopea OrGl (SfBL, Range=50%): tighter Gaussian sigma + Range/Spread alpha gain
   const coreSpread=extraStroke+sizePx*spreadFrac*0.55;
   const blurPx=Math.max(0.5,sizePx*(1-spreadFrac*0.55)*0.40);
   const gain=Math.min(14,2.0/Math.max(0.14,1-spreadFrac*0.85));
   const gainUrl=ensureOuterGlowGainFilter(gain);
   glowLabel.hidden=false;
   glowLabel.dataset.glowBlend=og.blend_mode;
   glowLabel.style.zIndex='0';
   glowLabel.style.opacity=String(og.opacity/100);
   glowLabel.style.mixBlendMode=og.blend_mode==='linear_dodge'?'plus-lighter':og.blend_mode;
   glowLabel.style.color=colStr;
   glowLabel.style.webkitTextFillColor=colStr;
   if(coreSpread>0.05){
    glowLabel.style.webkitTextStroke=(2*coreSpread).toFixed(2)+'px '+colStr;
    glowLabel.style.paintOrder='stroke fill';
   }else{
    glowLabel.style.webkitTextStroke='';
    glowLabel.style.paintOrder='';
   }
   glowLabel.style.filter='blur('+blurPx.toFixed(2)+'px)'+(gainUrl?(' '+gainUrl):'')+(mbUrl?(' '+mbUrl):'');
  }else{
   glowLabel.hidden=true;
   glowLabel.dataset.glowBlend='';
   glowLabel.style.zIndex='0';
   glowLabel.style.opacity='';
   glowLabel.style.mixBlendMode='';
   glowLabel.style.color='';
   glowLabel.style.webkitTextFillColor='';
   glowLabel.style.webkitTextStroke='';
   glowLabel.style.paintOrder='';
   glowLabel.style.filter='';
  }
 }
}
function renderLayoutMirrorContent(el,txt,spans,hasLayoutSpan){
 if(!el)return;
 if(!hasLayoutSpan||!txt||!spans||!spans.length){
  if(el.dataset.lspanSig)delete el.dataset.lspanSig;
  if(el.childNodes.length!==1||el.firstChild.nodeType!==3||el.textContent!==txt){
   el.textContent=txt;
  }
  return;
 }
 const sig=txt+'|'+zoom.toFixed(4)+'|'+spans.map(s=>s.start+':'+s.end+':'+(s.size??'')+':'+(s.font||'')).join(',');
 if(el.dataset.lspanSig===sig)return;
 el.dataset.lspanSig=sig;
 const frag=document.createDocumentFragment();
 let pos=0;
 for(const sp of spans){
  if(sp.size==null&&!sp.font)continue;
  if(sp.start>pos)frag.append(document.createTextNode(txt.slice(pos,sp.start)));
  const spanEl=document.createElement('span');
  spanEl.className='txt-lspan';
  if(sp.size!=null)spanEl.style.fontSize=(sp.size*zoom).toFixed(2)+'px';
  if(sp.font)spanEl.style.fontFamily=family(sp.font);
  spanEl.textContent=txt.slice(sp.start,sp.end);
  frag.append(spanEl);
  pos=sp.end;
 }
 if(pos<txt.length)frag.append(document.createTextNode(txt.slice(pos)));
 el.replaceChildren(frag);
}
function renderFillLabelContent(fillLabel,txt,l,textMode,strokeLabel=null,glowLabel=null){
 if(!fillLabel)return;
 const rawSpans=l?.color_spans;
 // Zero-overhead fast path: bubbles without inline spans render a single text node (ZERO child <span>!).
 if(!textMode||!txt||!Array.isArray(rawSpans)||!rawSpans.length){
  if(fillLabel.dataset.cspanSig)delete fillLabel.dataset.cspanSig;
  if(fillLabel.childNodes.length!==1||fillLabel.firstChild.nodeType!==3||fillLabel.textContent!==txt){
   fillLabel.textContent=txt;
  }
  renderLayoutMirrorContent(strokeLabel,txt,null,false);
  renderLayoutMirrorContent(glowLabel,txt,null,false);
  return;
 }
 const spans=normalizeColorSpans(rawSpans,txt.length);
 if(!spans.length){
  if(fillLabel.dataset.cspanSig)delete fillLabel.dataset.cspanSig;
  if(fillLabel.childNodes.length!==1||fillLabel.firstChild.nodeType!==3||fillLabel.textContent!==txt){
   fillLabel.textContent=txt;
  }
  renderLayoutMirrorContent(strokeLabel,txt,null,false);
  renderLayoutMirrorContent(glowLabel,txt,null,false);
  return;
 }
 const hasLayoutSpan=spans.some(s=>s.size!=null||!!s.font);
 const co=normalizeColorOverlay(l?.color_overlay);
 const coOn=!!(co.enabled&&co.opacity>0);
 const sig=txt+'|'+(hasLayoutSpan?zoom.toFixed(4):'0')+'|'+(coOn?(co.color+':'+co.blend_mode+':'+co.opacity):'')+'|'+spans.map(s=>s.start+':'+s.end+':'+(s.color||'')+':'+(s.size??'')+':'+(s.font||'')).join(',');
 if(fillLabel.dataset.cspanSig!==sig){
  fillLabel.dataset.cspanSig=sig;
  const coRgb=coOn?hexToRgb(co.color):null;
  const frag=document.createDocumentFragment();
  let pos=0;
  for(const sp of spans){
   if(sp.start>pos)frag.append(document.createTextNode(txt.slice(pos,sp.start)));
   const spanEl=document.createElement('span');
   spanEl.className='txt-cspan';
   if(sp.color){
    const dispCol=coOn?rgb(blendRgb(hexToRgb(sp.color),coRgb,co.blend_mode,co.opacity)):sp.color;
    spanEl.style.color=dispCol;
   }
   if(sp.size!=null){
    spanEl.style.fontSize=(sp.size*zoom).toFixed(2)+'px';
    spanEl.dataset.spanSize=String(sp.size);
   }
   if(sp.font){
    spanEl.style.fontFamily=family(sp.font);
    spanEl.dataset.spanFont=sp.font;
   }
   spanEl.textContent=txt.slice(sp.start,sp.end);
   frag.append(spanEl);
   pos=sp.end;
  }
  if(pos<txt.length)frag.append(document.createTextNode(txt.slice(pos)));
  const parentBubbleId=fillLabel.closest?.('.bubble')?.dataset?.id||'';
  const needRestore=!!(inlineEditId&&parentBubbleId===inlineEditId&&textSel?.source==='inline'&&textSel.bubbleId===inlineEditId&&textSel.end>textSel.start);
  if(needRestore){
   restoringInlineSel=true;
   try{
    fillLabel.replaceChildren(frag);
    restoreInlineDomSelection(fillLabel,textSel.start,textSel.end);
   }finally{
    restoringInlineSel=false;
   }
  }else{
   fillLabel.replaceChildren(frag);
  }
 }
 renderLayoutMirrorContent(strokeLabel,txt,spans,hasLayoutSpan);
 renderLayoutMirrorContent(glowLabel,txt,spans,hasLayoutSpan);
}
function applyLiveBubbleNodeStyle(node,b){
 if(!node||!b)return;
 const l=b.text_layer||{}, textMode=isTextTransform(b);
 const rect=textMode?bounds(b):b.box,[x,y,r,bt]=rect;
 const rotDeg=bubbleRotation(b);
 const wantFont=b.font_choice||'';
 const fontReady=isFontReady(wantFont);
 const keepPrevFont=!fontReady&&!!node.style.fontFamily;
 const nextStyle={
  left:x*zoom+'px',top:y*zoom+'px',width:Math.max(2,(r-x)*zoom)+'px',height:Math.max(2,(bt-y)*zoom)+'px',
  fontSize:(l.font_size||24)*zoom+'px',textAlign:l.alignment||'center',
  color:rgb(l.color),transform:Math.abs(rotDeg)>=0.01?('rotate('+rotDeg+'deg)'):''
 };
 if(!keepPrevFont)nextStyle.fontFamily=family(wantFont);
 Object.assign(node.style,nextStyle);
 const sp=node.querySelector('.txt-fill')||node.querySelector('span');
 const spStroke=node.querySelector('.txt-stroke');
 const spGlow=node.querySelector('.txt-glow');
 const txt=textMode&&!l.hidden?(l.text||b.translation):'';
 node.dataset.textRendered=textMode?'1':'0';
 renderFillLabelContent(sp,txt,l,textMode,spStroke,spGlow);
 applyLabelEffects(sp,spStroke,spGlow,l,textMode,b.id);
 if(keepPrevFont){
  // Preload new font in background and swap fontFamily + ink placement atomically in ONE rAF (zero FOUT flash!).
  const reqFont=wantFont;
  node.dataset.pendingFont=reqFont;
  ensureFontLoaded(reqFont).then(()=>{
   requestAnimationFrame(()=>{
    if(!node.isConnected||node.dataset.pendingFont!==reqFont)return;
    const curB=page()?.bubbles?.find(item=>item.id===b.id);
    if(!curB||(curB.font_choice||'')!==reqFont)return;
    delete node.dataset.pendingFont;
    applyLiveBubbleNodeStyle(node,curB);
   });
  }).catch(()=>{});
 }else{
  if(node.dataset.pendingFont)delete node.dataset.pendingFont;
  applyTextPlacement(sp,spStroke,spGlow,b,rect,textMode);
 }
}
function applyLiveBubblesStyle(list){
 const ov=$('overlay');
 if(!ov||!list||!list.length){draw();return}
 let missing=false;
 for(const b of list){
  const node=ov.querySelector('.bubble[data-id="'+CSS.escape(b.id)+'"]');
  if(!node){missing=true;break}
  applyLiveBubbleNodeStyle(node,b);
 }
 if(missing){draw();return}
 updateCoordInfo();
}
function applyLiveBubbleStyle(){
 const b=bubble();if(!b)return;
 const node=$('overlay')?.querySelector('.bubble[data-id="'+CSS.escape(b.id)+'"]');
 if(!node){draw();return}
 applyLiveBubbleNodeStyle(node,b);
 updateCoordInfo()
}
function updateCoordInfo(){
 let node=$('coordInfo'),b=bubble();if(!node||!b)return;
 const selCount=getSelectedIds().length;
 let l=b.text_layer||{}, textMode=isTextTransform(b);
 let rect=textMode?bounds(b):b.box,[x,y,r,bt]=rect;
 let rot=Math.round(bubbleRotation(b)*10)/10;
 const prefix=selCount>1?`เลือกพร้อมกัน ${selCount} กรอบ · `:'';
 const nextText=prefix+(textMode
  ? `พิกัด ${Math.round(x)}, ${Math.round(y)} · ขนาด ${Math.round(r-x)}×${Math.round(bt-y)} · ฟอนต์ ${Math.round(l.font_size||24)} px`+(rot?` · หมุน ${rot}°`:'')
  : `กรอบ ${Math.round(x)}, ${Math.round(y)} · ${Math.round(r-x)}×${Math.round(bt-y)} px`+(rot?` · หมุน ${rot}°`:''));
 if(node.textContent!==nextText)node.textContent=nextText;
}
function attachSelectionHandles(div,b){
 if(!move||maskEdit)return;
 for(const [handle,hx,hy] of [['nw',0,0],['n',50,0],['ne',100,0],['e',100,50],['se',100,100],['s',50,100],['sw',0,100],['w',0,50]]){
  let a=el('i');a.className='handle';a.dataset.handle=handle;Object.assign(a.style,{left:hx+'%',top:hy+'%',cursor:handle+'-resize'});div.append(a)
 }
 if(b){
  for(const [corner,shortCorner] of [['nw','tl'],['ne','tr'],['se','br'],['sw','bl']]){
   let rz=el('i');
   rz.className='rot-zone';
   rz.dataset.rot=corner;
   rz.dataset.corner=shortCorner;
   rz.title=isTextTransform(b)?'ลากเพื่อหมุนข้อความ (กด Shift ค้างเพื่อล็อกทีละ 15° · ดับเบิลคลิกเพื่อรีเซ็ต 0°)':'ลากเพื่อหมุนกรอบ (กด Shift ค้างเพื่อล็อกทีละ 15° · ดับเบิลคลิกเพื่อรีเซ็ต 0°)';
   let guide=el('i');
   guide.className='rot-guide';
   guide.setAttribute('aria-hidden','true');
   rz.append(guide);
   div.append(rz);
  }
 }
}
const rotBadge=$('rotBadge');
let nearRotBubbleEl=null;
function clearRotNear(){
 if(nearRotBubbleEl){
  nearRotBubbleEl.classList.remove('rot-near');
  nearRotBubbleEl=null;
 }
}
let rotNearRafId=0, rotNearPending=null, rotBadgeDims={w:48,h:24};
function scheduleRotNearProximity(clientX,clientY){
 rotNearPending={x:clientX,y:clientY};
 if(!rotNearRafId)rotNearRafId=requestAnimationFrame(()=>{
  rotNearRafId=0;
  const pt=rotNearPending;
  rotNearPending=null;
  if(pt)updateRotNearProximity(pt.x,pt.y);
 });
}
function updateRotNearProximity(clientX,clientY){
 if(!showRotateGuides||!move||maskEdit||cropMode||spaceHeld||drag||selectedIds.size!==1){
  clearRotNear();
  return;
 }
 const b=bubble();
 if(!b){clearRotNear();return}
 const node=$('overlay')?.querySelector('.bubble[data-id="'+CSS.escape(b.id)+'"]');
 if(!node){clearRotNear();return}
 const r=node.getBoundingClientRect();
 const pad=82;
 const isNear=clientX>=r.left-pad&&clientX<=r.right+pad&&clientY>=r.top-pad&&clientY<=r.bottom+pad;
 if(isNear){
  if(nearRotBubbleEl!==node){
   clearRotNear();
   node.classList.add('rot-near');
   nearRotBubbleEl=node;
  }
 }else{
  clearRotNear();
 }
}
function showRotBadge(rot,clientX,clientY,snapped=false){
 if(!rotBadge)return;
 const deg=Object.is(rot,-0)?0:rot;
 const txt=deg+'°';
 if(rotBadge.textContent!==txt)rotBadge.textContent=txt;
 rotBadge.dataset.snapped=snapped?'1':'0';
 rotBadge.classList.toggle('snapped',!!snapped);
 if(rotBadge.hidden){
  rotBadge.hidden=false;
  const mw=rotBadge.offsetWidth, mh=rotBadge.offsetHeight;
  if(mw>0&&mh>0)rotBadgeDims={w:mw,h:mh};
 }
 const bw=rotBadgeDims.w||48, bh=rotBadgeDims.h||24;
 const vw=window.innerWidth||1280, vh=window.innerHeight||720;
 let x=clientX+18, y=clientY-bh-14;
 if(x+bw>vw-8)x=clientX-bw-18;
 if(y<8)y=clientY+18;
 x=Math.max(8,Math.min(vw-bw-8,x));
 y=Math.max(8,Math.min(vh-bh-8,y));
 rotBadge.style.transform=`translate3d(${Math.round(x)}px,${Math.round(y)}px,0)`;
}
function hideRotBadge(){
 if(!rotBadge)return;
 rotBadge.hidden=true;
 rotBadge.dataset.snapped='0';
 rotBadge.classList.remove('snapped');
}
function resetBubbleRotationToZero(){
 if(!move||maskEdit||cropMode)return false;
 const b=bubble();
 if(!b)return false;
 const curRot=bubbleRotation(b);
 if(curRot===0){
  info('องศากรอบเป็น 0° อยู่แล้ว');
  return true;
 }
 const before=captureTransform(b);
 setBubbleRotationLocal(b,0);
 if($('rotation'))$('rotation').value=0;
 applyLiveBubbleStyle();
 scheduleTextBar();
 pushTransformHistory(before,captureTransform(b),'รีเซ็ตองศากรอบ');
 queueEdit(isTextTransform(b)?{box:bounds(b),rotation:0}:{rotation:0});
 run(flush);
 info('รีเซ็ตองศากรอบเป็น 0° แล้ว');
 return true;
}
function syncSelectionHandlesOnly(){
 const ov=$('overlay');if(!ov)return;
 clearRotNear();
 ov.querySelectorAll('.handle,.rot-zone').forEach(x=>x.remove());
 if(move&&!maskEdit&&selectedIds.size===1){
  const b=bubble();
  if(b){
   const div=ov.querySelector('.bubble[data-id="'+CSS.escape(b.id)+'"]');
   if(div)attachSelectionHandles(div,b);
  }
 }
}
function syncOverlayMaskClasses(){
 const ov=$('overlay'), p=page();
 if(!ov||!p)return false;
 const nodes=ov.children;
 if(nodes.length!==p.bubbles.length)return false;
 ov.querySelectorAll('.handle,.rot-zone').forEach(x=>x.remove());
 for(let i=0;i<nodes.length;i++){
  const div=nodes[i];
  const bid=div.dataset.id;
  div.classList.remove('mask-active','mask-dim');
  if(maskEdit)div.classList.add((!maskFreehand&&bid===id)?'mask-active':'mask-dim');
 }
 syncCompareButton();
 return true;
}
function syncOverlayModeState(){
 const ov=$('overlay'), p=page();
 if(!ov||!p)return false;
 const nodes=ov.children;
 if(nodes.length!==p.bubbles.length)return false;
 clearRotNear();
 ov.querySelectorAll('.handle,.rot-zone').forEach(x=>x.remove());
 const showText=!maskEdit&&(view==='thai'||compareOriginal);
 const singleSel=selectedIds.size===1;
 for(let i=0;i<nodes.length;i++){
  const div=nodes[i], b=p.bubbles[i];
  if(!b||div.dataset.id!==b.id)return false;
  if(showText&&div.dataset.textRendered!=='1')return false;
  const l=b.text_layer||{};
  const textMode=isTextTransform(b);
  const rect=textMode?bounds(b):b.box;
  const [x,y,r,bt]=rect;
  const rotDeg=bubbleRotation(b);
  div.classList.toggle('view-thai',showText);
  div.classList.remove('mask-active','mask-dim');
  if(maskEdit)div.classList.add((!maskFreehand&&b.id===id)?'mask-active':'mask-dim');
  const isSel=isBubbleSelected(b.id);
  div.classList.toggle('selected',isSel);
  const lStr=(x*zoom)+'px', tStr=(y*zoom)+'px', wStr=Math.max(2,(r-x)*zoom)+'px', hStr=Math.max(2,(bt-y)*zoom)+'px';
  const trStr=Math.abs(rotDeg)>=0.01?('rotate('+rotDeg+'deg)'):'';
  if(div.style.left!==lStr)div.style.left=lStr;
  if(div.style.top!==tStr)div.style.top=tStr;
  if(div.style.width!==wStr)div.style.width=wStr;
  if(div.style.height!==hStr)div.style.height=hStr;
  if(div.style.transform!==trStr)div.style.transform=trStr;
  const badge=div.querySelector('.badge');
  if(badge&&showText)badge.remove();
  if(isSel&&singleSel&&b.id===id)attachSelectionHandles(div,b);
 }
 syncCompareButton();
 scheduleMaskBar();
 scheduleTextBar();
 updateCoordInfo();
 return true;
}
function updateOverlaySelection(prevId,nextId){
 syncSelectionVisuals([prevId,nextId]);
}
function createBubbleElement(b,idx,showText,isGhost=false){
 let l=b.text_layer||{};
 let textMode=isTextTransform(b);
 let rect=textMode?bounds(b):b.box,[x,y,r,bt]=rect;
 let txt=textMode&&!l.hidden?(l.text||b.translation):'';
 let div=el('div'),label=el('span',''),strokeLabel=el('div',''),glowLabel=el('div','');
 label.className='txt-fill';
 strokeLabel.className='txt-stroke';
 strokeLabel.setAttribute('aria-hidden','true');
 glowLabel.className='txt-glow';
 glowLabel.setAttribute('aria-hidden','true');
 renderFillLabelContent(label,txt,l,textMode,strokeLabel,glowLabel);
 let stInfo=statusOf(b);
 div.className='bubble '+stInfo.cls+(showText?' view-thai':'')+(isGhost?' dup-ghost':'')+(!isGhost&&inlineEditId===b.id?' inline-select':'');
 if(maskEdit&&!isGhost)div.classList.add((!maskFreehand&&b.id===id)?'mask-active':'mask-dim');
 div.dataset.id=b.id;
 div.dataset.textRendered=showText?'1':'0';
 const rotDeg=bubbleRotation(b);
 Object.assign(div.style,{
  left:x*zoom+'px',top:y*zoom+'px',width:Math.max(2,(r-x)*zoom)+'px',height:Math.max(2,(bt-y)*zoom)+'px',
  fontSize:(l.font_size||24)*zoom+'px',fontFamily:family(b.font_choice),textAlign:l.alignment||'center',
  color:rgb(l.color),transform:Math.abs(rotDeg)>=0.01?('rotate('+rotDeg+'deg)'):''
 });
 div.append(glowLabel,strokeLabel,label);
 applyLabelEffects(label,strokeLabel,glowLabel,l,textMode,b.id);
 applyTextPlacement(label,strokeLabel,glowLabel,b,rect,textMode,!isGhost&&b.id!==id);
 if(!showText&&!isGhost){
  const isSel=isBubbleSelected(b.id);
  let badge=el('small','B'+String(idx+1).padStart(2,'0')+' · '+(isSel?'เลือกอยู่':stInfo.label));
  badge.className='badge';div.append(badge)
 }
 return div;
}
function draw(){
 const p=page();if(!p)return;let st=$('stage'),w=p.width*zoom,h=p.height*zoom;
 if(!isSmartMoveDrag(drag))hideSmartGuides();
 pruneSelection();
 st.style.width=w+'px';st.style.height=h+'px';
 syncSmartGuidesBounds();
 updateOverscrollPadding();
 $('percent').textContent=Math.round(zoom*100)+'%';
 let ov=$('overlay');clearRotNear();cancelDeferredTextPlacement();
 if(typeEditor){const ed=typeEditor;typeEditor=null;if(ed.el)ed.el.remove()}
 ov.replaceChildren();
 const showText=!maskEdit&&(view==='thai'||compareOriginal);
 const singleSel=selectedIds.size===1;
 p.bubbles.forEach((b,idx)=>{
  const div=createBubbleElement(b,idx,showText,false);
  ov.append(div);
  if(isBubbleSelected(b.id)){
   div.classList.add('selected');
   if(singleSel&&b.id===id)attachSelectionHandles(div,b);
  }
 });
 syncCompareButton();
 renderImageOverlays();
 scheduleMaskBar();
 scheduleTextBar();
 if(cropMode){renderCropOverlay();scheduleCropBar()}
 updateCoordInfo()
}
function fillSelect(node,values,v){node.replaceChildren(...values.map(x=>Array.isArray(x)?new Option(x[1],x[0]):new Option(x,x)));node.value=v}
let inspectorMounted=false, inspectorSizeBefore=null, inspectorSizeInlineSel=null;
function mountInspectorOnce(){
 if(inspectorMounted)return;
 inspectorMounted=true;
 const host=$('inspector');
 host.replaceChildren();
 const emptyMsg=el('p','เลือกกรอบบนภาพหรือในรายการ Layers');emptyMsg.id='inspEmpty';
 const form=el('div');form.id='inspForm';form.hidden=true;
 form.append($('fields').content.cloneNode(true));
 host.append(emptyMsg,form);
 fillSelect($('frame'),FRAME_OPTIONS,'normal');
 if(fonts.length){mountedFontsSig='';syncFontOptions()}
 $('thai').oninput=()=>{
  const b=bubble();if(!b)return;
  if(!b.text_layer)b.text_layer={};
  const prevRaw=String(b.text_layer.text||b.translation||'');
  const prevEmpty=!prevRaw.trim();
  const nextVal=$('thai').value;
  const nextEmpty=!nextVal.trim();
  const mergedToSingleLine=prevRaw.includes('\n')&&!nextVal.trim().includes('\n');
  let hadBox=!!(b.text_layer.editor_box||b.text_layer.box);
  let createdInitialLayer=false;
  if(!hadBox&&!nextEmpty&&Array.isArray(b.box)&&b.box.length===4){
   const fsInit=Number(b.text_layer.font_size)||24;
   b.text_layer=Object.assign({},b.text_layer,{
    text:nextVal,
    font_size:fsInit,
    alignment:b.text_layer.alignment||'center',
    color:Array.isArray(b.text_layer.color)&&b.text_layer.color.length===3?[...b.text_layer.color]:[0,0,0],
    rotation:bubbleRotation(b),
    editor_box:[...b.box],
    box:[...b.box],
    bubble_box:[...b.box]
   });
   hadBox=true;
   createdInitialLayer=true;
  }
  b.translation=nextVal;
  b.text_layer.text=nextVal;
  b.ocr_low_conf=false;
  if(Array.isArray(b.text_layer.color_spans)&&b.text_layer.color_spans.length){
   b.text_layer.color_spans=remapColorSpans(b.text_layer.color_spans,prevRaw,nextVal);
   syncClearColorSpansUi(b.text_layer);
  }
  if(textSel&&textSel.source==='thai')textSel=null;
  const hasExplicitNl=nextVal.trim().includes('\n');
  const expanded=hadBox&&hasExplicitNl&&expandBoxToFitActualText(b);
  const payload=mergedToSingleLine?{translation:nextVal,prefer_single_line:true}:{translation:nextVal};
  if(createdInitialLayer){
   payload.box=bounds(b);
   payload.font_size=Number(b.text_layer.font_size)||24;
   payload.alignment=b.text_layer.alignment||'center';
   payload.color=Array.isArray(b.text_layer.color)?b.text_layer.color:[0,0,0];
  }else if(expanded){
   payload.box=bounds(b);
  }
  if(hadBox&&nextVal.trim()&&hasExplicitNl){payload.wrapped=nextVal.trim();payload.manual_newlines=true}
  else if(mergedToSingleLine){payload.manual_newlines=false}
  queueEdit(payload);
  // Targeted DOM update for ONLY the active bubble + its single sidebar row (zero full-page draw()/sidebar()!).
  const node=$('overlay')?.querySelector('.bubble[data-id="'+CSS.escape(b.id)+'"]');
  if(node&&hadBox&&(prevEmpty===nextEmpty||createdInitialLayer)){
   const stInfo=statusOf(b);
   node.classList.remove('st-low','st-untranslated','st-ready');
   node.classList.add(stInfo.cls);
   if(createdInitialLayer&&!maskEdit&&(view==='thai'||compareOriginal)){
    node.classList.add('view-thai');
    node.querySelector('.badge')?.remove();
   }
   applyLiveBubbleNodeStyle(node,b);
   if(!updateSidebarBubbleRow(b))sidebar();
   updateCoordInfo();
  }else{
   if(!updateSidebarBubbleRow(b))sidebar();
   draw();
  }
  updateTextBarVisibility();
 };
 $('thai').addEventListener('select',captureThaiSelection);
 $('thai').addEventListener('mouseup',captureThaiSelection);
 $('thai').addEventListener('keyup',captureThaiSelection);
 form.querySelectorAll('.sym-btn').forEach(btnEl=>{
  btnEl.addEventListener('mousedown',e=>e.preventDefault());
  btnEl.addEventListener('click',()=>{
   const sym=btnEl.dataset.sym||'';
   const ta=$('thai');
   if(!sym||!ta||!bubble())return;
   const val=ta.value||'';
   const start=typeof ta.selectionStart==='number'?ta.selectionStart:val.length;
   const end=typeof ta.selectionEnd==='number'?ta.selectionEnd:start;
   ta.value=val.slice(0,start)+sym+val.slice(end);
   const nextPos=start+sym.length;
   ta.focus();
   try{ta.setSelectionRange(nextPos,nextPos)}catch{}
   ta.dispatchEvent(new Event('input',{bubbles:true}));
  });
 });
 $('clearColorSpansBtn').onclick=()=>clearBubbleColorSpans();
 $('source').oninput=()=>{const b=bubble();if(!b)return;b.text=$('source').value;b.ocr_low_conf=false;queueEdit({text:b.text,ocr_low_conf:false});if(!updateSidebarBubbleRow(b))sidebar()};
 $('pageFont').onclick=()=>run(async()=>{
  const font=$('font').value;
  await flush();
  const [result]=await Promise.all([api(key+'/page/'+n+'/page_font',{font}),ensureFontLoaded(font)]);
  const h=pageHistory();
  h.undo.push({before:{fonts:result.previous},after:{fonts:result.applied},label:'เปลี่ยนฟอนต์ทั้งหน้า'});
  if(h.undo.length>60)h.undo.shift();
  lastArrowPush={time:0,id:''};
  h.redo.length=0;
  const allIds=(result.page?.bubbles||[]).map(item=>item.id);
  requestAnimationFrame(()=>{
   reconcileEditedPageInPlace(n,result.page,allIds);
   inspect();
   syncTextBarValues();
  });
  info(result.note);
 });
 $('font').onmousedown=()=>{markPreserveInlineSel(10000)};
 $('font').onchange=()=>{const b=bubble();if(b)applyTypographyFont(b,$('font').value)};
 $('frame').onchange=()=>run(async()=>{
  const b=bubble();if(!b)return;
  const targets=getSelectedBubbles();
  const list=targets.length>1?targets:[b];
  const ft=$('frame').value, activeP=$('presetSelect')?.value||selectedPreset;
  const mapped=fontPresets[activeP]?.[ft];
  const resolved=mapped?resolveFontOption(mapped,availableFonts.length?availableFonts:fonts):null;
  if(list.length>1){
   const before=captureGroupProps(list);
   const items=[];
   for(const item of list){
    item.frame_type=ft;
    if(resolved&&resolved.value&&!resolved.missing){
     item.font_choice=resolved.value;
     if(item.text_layer)item.text_layer.font_choice=resolved.value;
    }
    items.push({id:item.id,frame_type:ft,font_preset:activeP});
   }
   $('frameBadge').textContent=FRAME_SHORT[ft]||ft;
   if(resolved&&resolved.value&&!resolved.missing){
    setFontSelectValue($('font'),resolved.value);
    setFontSelectValue(tbFont,resolved.value);
   }
   pushHistoryEntry(before,captureGroupProps(list),'เปลี่ยนประเภทกรอบ ('+list.length+' กรอบ)');
   applyLiveBubblesStyle(list);
   queueBatchEdit(items);
   await flush();
   inspect();syncTextBarValues();
   return;
  }
  b.frame_type=ft;$('frameBadge').textContent=FRAME_SHORT[ft]||ft;
  if(resolved&&resolved.value&&!resolved.missing){
   b.font_choice=resolved.value;if(b.text_layer)b.text_layer.font_choice=resolved.value;
   setFontSelectValue($('font'),resolved.value);
   setFontSelectValue(tbFont,resolved.value);
  }
  applyLiveBubbleStyle();
  queueEdit({frame_type:ft,font_preset:activeP});
  await flush();
  inspect();syncTextBarValues()
 });
 $('align').onchange=()=>{const b=bubble();if(b)applyTypographyAlign(b,$('align').value)};
 $('ink').onmousedown=()=>{markPreserveInlineSel(10000)};
 $('ink').onpointerdown=$('ink').onfocus=()=>{lastColorTarget='text';markPreserveInlineSel(10000)};
 $('ink').oninput=()=>{lastColorTarget='text';const b=bubble();if(b)applyTypographyColor(b,$('ink').value,!hasActiveTextSelection(),false)};
 $('ink').onchange=()=>{const b=bubble();if(b&&hasActiveTextSelection()&&textSel.bubbleId===b.id)applyInlineSpanColor(b,$('ink').value,true,true)};
 $('rotation').onchange=()=>{
  const b=bubble();if(!b)return;
  const targets=getSelectedBubbles();
  const v=+$('rotation').value;
  if(targets.length>1){
   const before=captureGroupProps(targets);
   const items=[];
   for(const item of targets){
    setBubbleRotationLocal(item,v);
    items.push(isTextTransform(item)?{id:item.id,box:bounds(item),rotation:v}:{id:item.id,rotation:v});
   }
   pushHistoryEntry(before,captureGroupProps(targets),'การหมุนกรอบ ('+targets.length+' กรอบ)');
   queueBatchEdit(items);run(flush);applyLiveBubblesStyle(targets);scheduleTextBar();
   return;
  }
  let before=captureTransform(b);setBubbleRotationLocal(b,v);pushTransformHistory(before,captureTransform(b),'การหมุนกรอบ');queueEdit(isTextTransform(b)?{box:bounds(b),rotation:v}:{rotation:v});run(flush);applyLiveBubbleStyle();scheduleTextBar()
 };
 $('size').onmousedown=()=>{markPreserveInlineSel(10000)};
 $('size').onpointerdown=()=>{
  sliderDragging=true;
  markPreserveInlineSel(10000);
  const b=bubble();
  const list=getSelectedBubbles();
  if(b&&list.length<=1&&hasActiveTextSelection()&&textSel.bubbleId===b.id){
   inspectorSizeBefore=captureStyle(b);
   inspectorSizeInlineSel={start:textSel.start,end:textSel.end};
  }else{
   inspectorSizeBefore=list.length>1?captureGroupProps(list):captureTransform(b);
   inspectorSizeInlineSel=null;
  }
 };
 $('size').oninput=()=>{const b=bubble();if(!b)return;applyTypographySizeLive(b,+$('size').value,inspectorSizeInlineSel)};
 $('size').onchange=()=>{sliderDragging=false;const b=bubble();if(!b)return;let v=+$('size').value;applyTypographySize(b,v,true,inspectorSizeBefore,inspectorSizeInlineSel);inspectorSizeBefore=null;inspectorSizeInlineSel=null};
 $('size').onpointerup=$('size').onpointercancel=()=>{sliderDragging=false};
 let sizeNumBefore=null, sizeNumInlineSel=null;
 $('sizeValue').onmousedown=()=>{markPreserveInlineSel(10000)};
 $('sizeValue').onfocus=()=>{
  markPreserveInlineSel(10000);
  const b=bubble();
  const list=getSelectedBubbles();
  if(b&&list.length<=1&&hasActiveTextSelection()&&textSel.bubbleId===b.id){
   sizeNumBefore=captureStyle(b);
   sizeNumInlineSel={start:textSel.start,end:textSel.end};
  }else{
   sizeNumBefore=list.length>1?captureGroupProps(list):captureTransform(b);
   sizeNumInlineSel=null;
  }
 };
 $('sizeValue').oninput=()=>{
  const b=bubble();if(!b)return;
  const v=Number($('sizeValue').value);
  if(Number.isFinite(v)&&v>=MIN_FONT_SIZE&&v<=MAX_FONT_SIZE){
   applyTypographySizeLive(b,v,sizeNumInlineSel);
  }
 };
 $('sizeValue').onchange=()=>{
  const b=bubble();if(!b)return;
  const raw=Number($('sizeValue').value);
  const clamped=Number.isFinite(raw)?Math.max(MIN_FONT_SIZE,Math.min(MAX_FONT_SIZE,Math.round(raw))):Math.round((b.text_layer||{}).font_size||24);
  applyTypographySize(b,clamped,true,sizeNumBefore,sizeNumInlineSel);
  syncSizeControls(clamped);
  sizeNumBefore=null;sizeNumInlineSel=null;
 };
 $('sizeValue').onkeydown=e=>{const c=shortcutCode(e);if(c==='Enter'||c==='NumpadEnter'){$('sizeValue').blur()}};
 let edgeBeforeStyle=null, edgeBaseStroke=null;
 $('edge').onpointerdown=$('edge').onfocus=()=>{
  lastColorTarget='stroke';
  const b=bubble();
  const list=getSelectedBubbles();
  if(b&&!edgeBeforeStyle){
   edgeBeforeStyle=list.length>1?captureGroupProps(list):captureStyle(b);
   const l=b.text_layer||{};
   edgeBaseStroke=resolveStrokeForEnable(l.stroke);
  }
 };
 $('edge').oninput=()=>{
  lastColorTarget='stroke';
  const b=bubble();if(!b)return;
  const list=getSelectedBubbles();
  const targets=list.length>1?list:[b];
  const l=b.text_layer||(b.text_layer={});
  if(!edgeBeforeStyle){
   edgeBeforeStyle=targets.length>1?captureGroupProps(targets):captureStyle(b);
   edgeBaseStroke=resolveStrokeForEnable(l.stroke);
  }
  const s=cloneStroke(edgeBaseStroke);
  s.enabled=true;
  s.color=triplet($('edge').value);
  if($('stroke')&&!$('stroke').checked)$('stroke').checked=true;
  saveLastFxStroke(s);
  syncInspectorStrokeUi(s);
  if(targets.length>1){
   const items=targets.map(item=>{
    const il=item.text_layer||(item.text_layer={});
    const st={stroke:cloneStroke(s),gradient:cloneGradient(il.gradient),color_overlay:cloneColorOverlay(il.color_overlay),outer_glow:cloneOuterGlow(il.outer_glow),motion_blur:cloneMotionBlur(il.motion_blur)};
    Object.assign(il,st);
    return {id:item.id,style:st};
   });
   queueBatchEdit(items);
   if(view!=='thai'&&!compareOriginal&&targets.some(t=>t.translation?.trim())){view='thai';image();draw();bars()}
   else applyLiveBubblesStyle(targets);
  }else{
   const style={stroke:s,gradient:cloneGradient(l.gradient),color_overlay:cloneColorOverlay(l.color_overlay),outer_glow:cloneOuterGlow(l.outer_glow),motion_blur:cloneMotionBlur(l.motion_blur)};
   Object.assign(l,style);
   queueEdit({style});
   if(view!=='thai'&&!compareOriginal&&b.translation?.trim()){view='thai';image();draw();bars()}
   else applyLiveBubbleStyle();
  }
  updateSidebarBubbleRows(targets);
 };
 $('edge').onchange=()=>{
  const b=bubble();
  const targets=getSelectedBubbles();
  if(b&&edgeBeforeStyle){
   if(targets.length>1)pushHistoryEntry(edgeBeforeStyle,captureGroupProps(targets),'การปรับสี Stroke ('+targets.length+' กรอบ)');
   else pushStyleHistory(edgeBeforeStyle,captureStyle(b),'การปรับสี Stroke');
   run(flush);
  }
  edgeBeforeStyle=null;
  edgeBaseStroke=null;
 };
 $('edge').onblur=()=>{edgeBeforeStyle=null;edgeBaseStroke=null};
 $('stroke').onpointerdown=$('stroke').onfocus=()=>{lastColorTarget='stroke'};
 $('stroke').onchange=()=>{
  lastColorTarget='stroke';
  const b=bubble();if(!b)return;
  const targets=getSelectedBubbles();
  const list=targets.length>1?targets:[b];
  const l=b.text_layer||(b.text_layer={});
  const on=$('stroke').checked;
  const s=on?resolveStrokeForEnable(l.stroke):cloneStroke({...l.stroke,enabled:false});
  syncInspectorStrokeUi(s);
  if(list.length>1){
   const before=captureGroupProps(list);
   const items=list.map(item=>{
    const il=item.text_layer||(item.text_layer={});
    const st={stroke:cloneStroke(s),gradient:cloneGradient(il.gradient),color_overlay:cloneColorOverlay(il.color_overlay),outer_glow:cloneOuterGlow(il.outer_glow),motion_blur:cloneMotionBlur(il.motion_blur)};
    Object.assign(il,st);
    return {id:item.id,style:st};
   });
   pushHistoryEntry(before,captureGroupProps(list),'การปรับ Stroke ('+list.length+' กรอบ)');
   queueBatchEdit(items);run(flush);
   if(on&&view!=='thai'&&!compareOriginal&&list.some(t=>t.translation?.trim())){view='thai';image();draw();bars()}
   else applyLiveBubblesStyle(list);
  }else{
   const before=captureStyle(b);
   const style={stroke:s,gradient:cloneGradient(l.gradient),color_overlay:cloneColorOverlay(l.color_overlay),outer_glow:cloneOuterGlow(l.outer_glow),motion_blur:cloneMotionBlur(l.motion_blur)};
   Object.assign(l,style);
   pushStyleHistory(before,captureStyle(b),'การปรับ Stroke');
   queueEdit({style});run(flush);
   if(on&&view!=='thai'&&!compareOriginal&&b.translation?.trim()){view='thai';image();draw();bars()}
   else applyLiveBubbleStyle();
  }
  updateSidebarBubbleRows(list);
 };
 $('gradient').onchange=()=>{
  const b=bubble();if(!b)return;
  const targets=getSelectedBubbles();
  const list=targets.length>1?targets:[b];
  const l=b.text_layer||(b.text_layer={});
  const on=$('gradient').checked;
  const g=on?resolveGradientForEnable(l.gradient):cloneGradient({...l.gradient,enabled:false});
  syncInspectorGradSwatch(g);
  if(list.length>1){
   const before=captureGroupProps(list);
   const items=list.map(item=>{
    const il=item.text_layer||(item.text_layer={});
    const st={stroke:cloneStroke(il.stroke),gradient:cloneGradient(g),color_overlay:cloneColorOverlay(il.color_overlay),outer_glow:cloneOuterGlow(il.outer_glow),motion_blur:cloneMotionBlur(il.motion_blur)};
    Object.assign(il,st);
    return {id:item.id,style:st};
   });
   pushHistoryEntry(before,captureGroupProps(list),'การปรับ Gradient Overlay ('+list.length+' กรอบ)');
   queueBatchEdit(items);run(flush);
   if(on&&view!=='thai'&&!compareOriginal&&list.some(t=>t.translation?.trim())){view='thai';image();draw();bars()}
   else applyLiveBubblesStyle(list);
  }else{
   const before=captureStyle(b);
   const style={stroke:cloneStroke(l.stroke),gradient:g,color_overlay:cloneColorOverlay(l.color_overlay),outer_glow:cloneOuterGlow(l.outer_glow),motion_blur:cloneMotionBlur(l.motion_blur)};
   Object.assign(l,style);
   pushStyleHistory(before,captureStyle(b),'การปรับ Gradient Overlay');
   queueEdit({style});run(flush);
   if(on&&view!=='thai'&&!compareOriginal&&b.translation?.trim()){view='thai';image();draw();bars()}
   else applyLiveBubbleStyle();
  }
  updateSidebarBubbleRows(list);
 };
 let glowBeforeStyle=null, glowBase=null;
 $('glowColor').onpointerdown=$('glowColor').onfocus=()=>{
  lastColorTarget='outer_glow';
  const b=bubble();
  const list=getSelectedBubbles();
  if(b&&!glowBeforeStyle){
   glowBeforeStyle=list.length>1?captureGroupProps(list):captureStyle(b);
   const l=b.text_layer||{};
   glowBase=resolveOuterGlowForEnable(l.outer_glow);
  }
 };
 $('glowColor').oninput=()=>{
  lastColorTarget='outer_glow';
  const b=bubble();if(!b)return;
  const targets=getSelectedBubbles();
  const list=targets.length>1?targets:[b];
  const l=b.text_layer||(b.text_layer={});
  if(!glowBeforeStyle){
   glowBeforeStyle=list.length>1?captureGroupProps(list):captureStyle(b);
   glowBase=resolveOuterGlowForEnable(l.outer_glow);
  }
  const og=cloneOuterGlow(glowBase);
  og.enabled=true;
  og.color=String($('glowColor').value||'#ffffff').toLowerCase();
  if($('outerGlow')&&!$('outerGlow').checked)$('outerGlow').checked=true;
  saveLastFxOuterGlow(og);
  syncInspectorOuterGlowUi(og);
  if(list.length>1){
   const items=list.map(item=>{
    const il=item.text_layer||(item.text_layer={});
    const st={stroke:cloneStroke(il.stroke),gradient:cloneGradient(il.gradient),color_overlay:cloneColorOverlay(il.color_overlay),outer_glow:cloneOuterGlow(og),motion_blur:cloneMotionBlur(il.motion_blur)};
    Object.assign(il,st);
    return {id:item.id,style:st};
   });
   queueBatchEdit(items);
   if(view!=='thai'&&!compareOriginal&&list.some(t=>t.translation?.trim())){view='thai';image();draw();bars()}
   else applyLiveBubblesStyle(list);
  }else{
   const style={stroke:cloneStroke(l.stroke),gradient:cloneGradient(l.gradient),color_overlay:cloneColorOverlay(l.color_overlay),outer_glow:og,motion_blur:cloneMotionBlur(l.motion_blur)};
   Object.assign(l,style);
   queueEdit({style});
   if(view!=='thai'&&!compareOriginal&&b.translation?.trim()){view='thai';image();draw();bars()}
   else applyLiveBubbleStyle();
  }
  updateSidebarBubbleRows(targets);
 };
 $('glowColor').onchange=()=>{
  const b=bubble();
  const targets=getSelectedBubbles();
  if(b&&glowBeforeStyle){
   if(targets.length>1)pushHistoryEntry(glowBeforeStyle,captureGroupProps(targets),'การปรับสี Outer Glow ('+targets.length+' กรอบ)');
   else pushStyleHistory(glowBeforeStyle,captureStyle(b),'การปรับสี Outer Glow');
   run(flush);
  }
  glowBeforeStyle=null;
  glowBase=null;
 };
 $('glowColor').onblur=()=>{glowBeforeStyle=null;glowBase=null};
 $('outerGlow').onpointerdown=$('outerGlow').onfocus=()=>{lastColorTarget='outer_glow'};
 $('outerGlow').onchange=()=>{
  lastColorTarget='outer_glow';
  const b=bubble();if(!b)return;
  const targets=getSelectedBubbles();
  const list=targets.length>1?targets:[b];
  const l=b.text_layer||(b.text_layer={});
  const on=$('outerGlow').checked;
  const og=on?resolveOuterGlowForEnable(l.outer_glow):cloneOuterGlow({...l.outer_glow,enabled:false});
  syncInspectorOuterGlowUi(og);
  if(list.length>1){
   const before=captureGroupProps(list);
   const items=list.map(item=>{
    const il=item.text_layer||(item.text_layer={});
    const st={stroke:cloneStroke(il.stroke),gradient:cloneGradient(il.gradient),color_overlay:cloneColorOverlay(il.color_overlay),outer_glow:cloneOuterGlow(og),motion_blur:cloneMotionBlur(il.motion_blur)};
    Object.assign(il,st);
    return {id:item.id,style:st};
   });
   pushHistoryEntry(before,captureGroupProps(list),'การปรับ Outer Glow ('+list.length+' กรอบ)');
   queueBatchEdit(items);run(flush);
   if(on&&view!=='thai'&&!compareOriginal&&list.some(t=>t.translation?.trim())){view='thai';image();draw();bars()}
   else applyLiveBubblesStyle(list);
  }else{
   const before=captureStyle(b);
   const style={stroke:cloneStroke(l.stroke),gradient:cloneGradient(l.gradient),color_overlay:cloneColorOverlay(l.color_overlay),outer_glow:og,motion_blur:cloneMotionBlur(l.motion_blur)};
   Object.assign(l,style);
   pushStyleHistory(before,captureStyle(b),'การปรับ Outer Glow');
   queueEdit({style});run(flush);
   if(on&&view!=='thai'&&!compareOriginal&&b.translation?.trim()){view='thai';image();draw();bars()}
   else applyLiveBubbleStyle();
  }
  updateSidebarBubbleRows(list);
 };
 let overlayBeforeStyle=null, overlayBase=null;
 $('overlayColor').onpointerdown=$('overlayColor').onfocus=()=>{
  lastColorTarget='color_overlay';
  const b=bubble();
  const list=getSelectedBubbles();
  if(b&&!overlayBeforeStyle){
   overlayBeforeStyle=list.length>1?captureGroupProps(list):captureStyle(b);
   const l=b.text_layer||{};
   overlayBase=resolveColorOverlayForEnable(l.color_overlay);
  }
 };
 $('overlayColor').oninput=()=>{
  lastColorTarget='color_overlay';
  const b=bubble();if(!b)return;
  const targets=getSelectedBubbles();
  const list=targets.length>1?targets:[b];
  const l=b.text_layer||(b.text_layer={});
  if(!overlayBeforeStyle){
   overlayBeforeStyle=list.length>1?captureGroupProps(list):captureStyle(b);
   overlayBase=resolveColorOverlayForEnable(l.color_overlay);
  }
  const co=cloneColorOverlay(overlayBase);
  co.enabled=true;
  co.color=String($('overlayColor').value||'#ef4444').toLowerCase();
  if($('colorOverlay')&&!$('colorOverlay').checked)$('colorOverlay').checked=true;
  saveLastFxColorOverlay(co);
  syncInspectorColorOverlayUi(co);
  if(list.length>1){
   const items=list.map(item=>{
    const il=item.text_layer||(item.text_layer={});
    const st={stroke:cloneStroke(il.stroke),gradient:cloneGradient(il.gradient),color_overlay:cloneColorOverlay(co),outer_glow:cloneOuterGlow(il.outer_glow),motion_blur:cloneMotionBlur(il.motion_blur)};
    Object.assign(il,st);
    return {id:item.id,style:st};
   });
   queueBatchEdit(items);
   if(view!=='thai'&&!compareOriginal&&list.some(t=>t.translation?.trim())){view='thai';image();draw();bars()}
   else applyLiveBubblesStyle(list);
  }else{
   const style={stroke:cloneStroke(l.stroke),gradient:cloneGradient(l.gradient),color_overlay:co,outer_glow:cloneOuterGlow(l.outer_glow),motion_blur:cloneMotionBlur(l.motion_blur)};
   Object.assign(l,style);
   queueEdit({style});
   if(view!=='thai'&&!compareOriginal&&b.translation?.trim()){view='thai';image();draw();bars()}
   else applyLiveBubbleStyle();
  }
  updateSidebarBubbleRows(targets);
 };
 $('overlayColor').onchange=()=>{
  const b=bubble();
  const targets=getSelectedBubbles();
  if(b&&overlayBeforeStyle){
   if(targets.length>1)pushHistoryEntry(overlayBeforeStyle,captureGroupProps(targets),'การปรับสี Color Overlay ('+targets.length+' กรอบ)');
   else pushStyleHistory(overlayBeforeStyle,captureStyle(b),'การปรับสี Color Overlay');
   run(flush);
  }
  overlayBeforeStyle=null;
  overlayBase=null;
 };
 $('overlayColor').onblur=()=>{overlayBeforeStyle=null;overlayBase=null};
 $('colorOverlay').onpointerdown=$('colorOverlay').onfocus=()=>{lastColorTarget='color_overlay'};
 $('colorOverlay').onchange=()=>{
  lastColorTarget='color_overlay';
  const b=bubble();if(!b)return;
  const targets=getSelectedBubbles();
  const list=targets.length>1?targets:[b];
  const l=b.text_layer||(b.text_layer={});
  const on=$('colorOverlay').checked;
  const co=on?resolveColorOverlayForEnable(l.color_overlay):cloneColorOverlay({...l.color_overlay,enabled:false});
  syncInspectorColorOverlayUi(co);
  if(list.length>1){
   const before=captureGroupProps(list);
   const items=list.map(item=>{
    const il=item.text_layer||(item.text_layer={});
    const st={stroke:cloneStroke(il.stroke),gradient:cloneGradient(il.gradient),color_overlay:cloneColorOverlay(co),outer_glow:cloneOuterGlow(il.outer_glow),motion_blur:cloneMotionBlur(il.motion_blur)};
    Object.assign(il,st);
    return {id:item.id,style:st};
   });
   pushHistoryEntry(before,captureGroupProps(list),'การปรับ Color Overlay ('+list.length+' กรอบ)');
   queueBatchEdit(items);run(flush);
   if(on&&view!=='thai'&&!compareOriginal&&list.some(t=>t.translation?.trim())){view='thai';image();draw();bars()}
   else applyLiveBubblesStyle(list);
  }else{
   const before=captureStyle(b);
   const style={stroke:cloneStroke(l.stroke),gradient:cloneGradient(l.gradient),color_overlay:co,outer_glow:cloneOuterGlow(l.outer_glow),motion_blur:cloneMotionBlur(l.motion_blur)};
   Object.assign(l,style);
   pushStyleHistory(before,captureStyle(b),'การปรับ Color Overlay');
   queueEdit({style});run(flush);
   if(on&&view!=='thai'&&!compareOriginal&&b.translation?.trim()){view='thai';image();draw();bars()}
   else applyLiveBubbleStyle();
  }
  updateSidebarBubbleRows(list);
 };
 $('openStrokeBtn').onclick=()=>openStrokeModal();
 $('openGradBtn').onclick=()=>openGradModal();
 $('gradAutoBtn').onclick=()=>runAutoGradientExtract();
 $('gradDragPickBtn').onclick=()=>toggleGradDragPicker();
 $('openColorOverlayBtn').onclick=()=>openColorOverlayModal();
 $('openOuterGlowBtn').onclick=()=>openOuterGlowModal();
 $('openMotionBlurBtn').onclick=()=>openMotionBlurModal();
 $('motionBlur').onchange=()=>{
  const b=bubble();if(!b)return;
  const targets=getSelectedBubbles();
  const list=targets.length>1?targets:[b];
  const l=b.text_layer||(b.text_layer={});
  const on=$('motionBlur').checked;
  const mb=on?resolveMotionBlurForEnable(l.motion_blur):cloneMotionBlur({...l.motion_blur,enabled:false});
  if(on)saveLastFxMotionBlur(mb);
  syncInspectorMotionBlurUi(mb);
  if(list.length>1){
   const before=captureGroupProps(list);
   const items=list.map(item=>{
    const il=item.text_layer||(item.text_layer={});
    const st={stroke:cloneStroke(il.stroke),gradient:cloneGradient(il.gradient),color_overlay:cloneColorOverlay(il.color_overlay),outer_glow:cloneOuterGlow(il.outer_glow),motion_blur:cloneMotionBlur(mb)};
    Object.assign(il,st);
    return {id:item.id,style:st};
   });
   pushHistoryEntry(before,captureGroupProps(list),'การปรับ Motion Blur ('+list.length+' กรอบ)');
   queueBatchEdit(items);run(flush);
   if(on&&view!=='thai'&&!compareOriginal&&list.some(t=>t.translation?.trim())){view='thai';image();draw();bars()}
   else applyLiveMotionBlurOnly(mb,list);
  }else{
   const before=captureStyle(b);
   const style={stroke:cloneStroke(l.stroke),gradient:cloneGradient(l.gradient),color_overlay:cloneColorOverlay(l.color_overlay),outer_glow:cloneOuterGlow(l.outer_glow),motion_blur:mb};
   Object.assign(l,style);
   pushStyleHistory(before,captureStyle(b),'การปรับ Motion Blur');
   queueEdit({style});run(flush);
   if(on&&view!=='thai'&&!compareOriginal&&b.translation?.trim()){view='thai';image();draw();bars()}
   else applyLiveMotionBlurOnly(mb,list);
  }
  updateSidebarBubbleRows(list);
 };
}
function syncInspectorStrokeUi(s){
 const ns=normalizeStroke(s);
 const meta=$('inspStrokeMeta');
 if(meta)meta.textContent=ns.size+'px · '+(STROKE_POS_LABELS[ns.position]||'Outside');
 const edge=$('edge');
 const hex=rgb(ns.color);
 if(edge&&edge.value!==hex)edge.value=hex;
}
function syncInspectorGradSwatch(g){
 const sw=$('inspGradSwatch');
 if(!sw)return;
 const ng=normalizeGradient(g);
 sw.style.background=buildBarGradientCss(ng.stops,ng.reverse);
}
function syncInspectorColorOverlayUi(co){
 const nco=normalizeColorOverlay(co);
 const meta=$('inspColorOverlayMeta');
 if(meta)meta.textContent=nco.opacity+'% · '+(COLOR_OVERLAY_BLEND_LABELS[nco.blend_mode]||'Normal');
 const oc=$('overlayColor');
 if(oc&&oc.value!==nco.color)oc.value=nco.color;
}
function syncInspectorOuterGlowUi(og){
 const nog=normalizeOuterGlow(og);
 const meta=$('inspOuterGlowMeta');
 if(meta)meta.textContent=nog.size+'px · '+nog.opacity+'%';
 const gc=$('glowColor');
 if(gc&&gc.value!==nog.color)gc.value=nog.color;
}
function syncInspectorMotionBlurUi(mb,{skipActive=false}={}){
 const nmb=normalizeMotionBlur(mb);
 const meta=$('inspMotionBlurMeta');
 if(meta)meta.textContent=nmb.angle+'° · '+nmb.distance+'px';
 const ang=$('mbAngle'), angN=$('mbAngleNum'), dst=$('mbDistance'), dstN=$('mbDistanceNum');
 if(ang&&(!skipActive||document.activeElement!==ang))ang.value=String(nmb.angle);
 if(angN&&(!skipActive||document.activeElement!==angN))angN.value=String(nmb.angle);
 if(dst&&(!skipActive||document.activeElement!==dst))dst.value=String(nmb.distance);
 if(dstN&&(!skipActive||document.activeElement!==dstN))dstN.value=String(nmb.distance);
}
function applyLiveMotionBlurOnly(mb,listOverride=null){
 const b=bubble();
 const list=listOverride||(getSelectedBubbles().length>1?getSelectedBubbles():(b?[b]:[]));
 if(!list.length)return;
 const ov=$('overlay');
 for(const item of list){
  const l=item.text_layer||(item.text_layer={});
  l.motion_blur=cloneMotionBlur(mb);
  const node=ov?.querySelector('.bubble[data-id="'+CSS.escape(item.id)+'"]');
  if(node){
   const sp=node.querySelector('.txt-fill')||node.querySelector('span');
   const spStroke=node.querySelector('.txt-stroke');
   const spGlow=node.querySelector('.txt-glow');
   const tm=isTextTransform(item);
   applyLabelEffects(sp,spStroke,spGlow,l,tm,item.id);
  }
 }
}
function inspect(){
 mountInspectorOnce();
 const b=bubble();
 $('inspEmpty').hidden=!!b;
 $('inspForm').hidden=!b;
 if(!b)return;
 syncFontOptions();
 let l=b.text_layer||{},s=normalizeStroke(l.stroke),g=normalizeGradient(l.gradient),co=normalizeColorOverlay(l.color_overlay),og=normalizeOuterGlow(l.outer_glow),mb=normalizeMotionBlur(l.motion_blur);
 const selCount=getSelectedIds().length;
 $('bid').textContent=selCount>1?(bubbleCode(b)+' + '+(selCount-1)+' กรอบ'):bubbleCode(b);
 $('bid').title=selCount>1?('เลือกอยู่ '+selCount+' กรอบ'):b.id;
 let ft=b.frame_type||'normal';
 $('frameBadge').textContent=FRAME_SHORT[ft]||ft;
 let pct=Math.round((b.score??1)*100);
 $('score').textContent=selCount>1?('เลือก '+selCount+' กรอบ'):('OCR '+pct+'%');
 $('score').className=selCount>1?'multi-count-pill':(pct<90?'score-low':'score-ok');
 $('frame').value=ft;
 setFontSelectValue($('font'),b.font_choice||fonts[0]||'');
 $('source').value=b.text;$('thai').value=b.translation;syncClearColorSpansUi(l);$('ink').value=rgb(l.color);$('rotation').value=bubbleRotation(b);$('align').value=l.alignment||'center';syncSizeControls(l.font_size||24,{skipActiveNum:true,skipActiveTb:true});
 updateCoordInfo();
 $('stroke').checked=!!s.enabled;
 syncInspectorStrokeUi(s);
 $('gradient').checked=!!g.enabled;
 syncInspectorGradSwatch(g);
 syncGradDragPickUi();
 $('colorOverlay').checked=!!co.enabled;
 syncInspectorColorOverlayUi(co);
 $('outerGlow').checked=!!og.enabled;
 syncInspectorOuterGlowUi(og);
 if($('motionBlur'))$('motionBlur').checked=!!mb.enabled;
 syncInspectorMotionBlurUi(mb);
}

// === Photoshop Classic Floating Gradient Overlay Modal (Mount Once, 60fps) ===
const gradModal=$('gradModal'), gradHeader=$('gradHeader'), gmClose=$('gmClose'), gmCancel=$('gmCancel'), gmOk=$('gmOk');
const gmBlend=$('gmBlend'), gmOpacity=$('gmOpacity'), gmOpacityNum=$('gmOpacityNum'), gmReverse=$('gmReverse');
const gmBar=$('gmBar'), gmStops=$('gmStops'), gmStopColor=$('gmStopColor'), gmStopPos=$('gmStopPos'), gmStopDel=$('gmStopDel');
const gmStyle=$('gmStyle'), gmDial=$('gmDial'), gmDialNeedle=$('gmDialNeedle'), gmAngle=$('gmAngle'), gmAngleNum=$('gmAngleNum');
const gmScale=$('gmScale'), gmScaleNum=$('gmScaleNum'), gmAlign=$('gmAlign');

let gradModalOpen=false, gradDraft=null, gradSnapshot=null, gradBeforeStyle=null, gradSelectedIdx=0;
let gradPos={x:0,y:0}, gradWinDrag=null, gradWinFrame=0, gradStopDrag=null, gradDialDrag=null;

function scheduleGradModalPos(){
 if(gradWinFrame)return;
 gradWinFrame=requestAnimationFrame(()=>{
  gradWinFrame=0;
  if(!gradModal||!gradModalOpen)return;
  const w=gradWinDrag?.width??gradModal.offsetWidth, h=gradWinDrag?.height??gradModal.offsetHeight;
  const x=Math.max(8,Math.min(innerWidth-w-8,gradPos.x));
  const y=Math.max(8,Math.min(innerHeight-h-8,gradPos.y));
  gradPos={x,y};
  gradModal.style.transform='translate3d('+Math.round(x)+'px,'+Math.round(y)+'px,0)';
 });
}
function applyLiveGradientOnly(){
 const b=bubble();
 if(!b||!gradDraft)return;
 const targets=getSelectedBubbles();
 const list=targets.length>1?targets:[b];
 const ov=$('overlay');
 for(const item of list){
  const l=item.text_layer||(item.text_layer={});
  l.gradient=gradDraft;
  const node=ov?.querySelector('.bubble[data-id="'+CSS.escape(item.id)+'"]');
  if(node){
   const sp=node.querySelector('.txt-fill')||node.querySelector('span');
   const spStroke=node.querySelector('.txt-stroke');
   const spGlow=node.querySelector('.txt-glow');
   const tm=isTextTransform(item);
   if(Array.isArray(l.color_spans)&&l.color_spans.length){
    renderFillLabelContent(sp,tm&&!l.hidden?(l.text||item.translation):'',l,tm,spStroke,spGlow);
   }
   applyLabelEffects(sp,spStroke,spGlow,l,tm,item.id);
  }
 }
 syncInspectorGradSwatch(gradDraft);
}
function syncGradBarBg(){
 if(!gradDraft||!gmBar)return;
 gmBar.style.background=buildBarGradientCss(gradDraft.stops,false);
}
function syncStopInspector(){
 if(!gradDraft)return;
 const st=gradDraft.stops[gradSelectedIdx]||gradDraft.stops[0];
 if(!st)return;
 const hex=st.color.toLowerCase();
 if(gmStopColor.value!==hex)gmStopColor.value=hex;
 if(document.activeElement!==gmStopPos)gmStopPos.value=Math.round(st.pos);
 gmStopDel.disabled=gradDraft.stops.length<=2;
}
function setGradAngle(ang){
 if(!gradDraft)return;
 let v=Math.round(Number(ang)||0);
 while(v>180)v-=360;while(v<-180)v+=360;
 gradDraft.angle=v;
 if(gmAngle.value!==String(v))gmAngle.value=v;
 if(document.activeElement!==gmAngleNum)gmAngleNum.value=v;
 gmDialNeedle.style.transform='rotate('+(-v)+'deg)';
 gmDial.setAttribute('aria-valuenow',String(v));
 applyLiveGradientOnly();
}
function renderGradStops(){
 if(!gradDraft||!gmStops)return;
 gmStops.replaceChildren();
 gradDraft.stops.forEach((st,idx)=>{
  const pin=el('button');
  pin.type='button';
  pin.className='gm-stop'+(idx===gradSelectedIdx?' selected':'');
  pin.dataset.stopIdx=String(idx);
  pin.style.left=st.pos+'%';
  pin.style.setProperty('--stop-color',st.color);
  pin.setAttribute('aria-label','Color Stop '+Math.round(st.pos)+'%');
  pin.title=st.color+' ('+Math.round(st.pos)+'%) — ลากเพื่อย้าย · ดับเบิลคลิกเปลี่ยนสี · Del ลบ';
  pin.onpointerdown=e=>{
   if(e.button!==0||!gradDraft)return;
   e.preventDefault();e.stopPropagation();
   gradSelectedIdx=idx;
   for(const ch of gmStops.children)ch.classList.toggle('selected',ch===pin);
   syncStopInspector();
   const barRect=gmBar.getBoundingClientRect();
   gradStopDrag={id:e.pointerId,pin,stopObj:st,barRect};
   try{pin.setPointerCapture(e.pointerId)}catch{}
  };
  pin.onpointermove=e=>{
   if(!gradStopDrag||gradStopDrag.id!==e.pointerId)return;
   const pct=Math.max(0,Math.min(100,Math.round(((e.clientX-gradStopDrag.barRect.left)/Math.max(1,gradStopDrag.barRect.width))*100)));
   gradStopDrag.stopObj.pos=pct;
   gradStopDrag.pin.style.left=pct+'%';
   gmStopPos.value=pct;
   syncGradBarBg();
   applyLiveGradientOnly();
  };
  const endStopDrag=()=>{
   if(!gradStopDrag)return;
   const activeObj=gradStopDrag.stopObj;
   gradStopDrag=null;
   gradDraft.stops.sort((a,b)=>a.pos-b.pos);
   gradSelectedIdx=Math.max(0,gradDraft.stops.indexOf(activeObj));
   renderGradStops();
   syncStopInspector();
   syncGradBarBg();
   applyLiveGradientOnly();
  };
  pin.onpointerup=endStopDrag;
  pin.onlostpointercapture=endStopDrag;
  pin.ondblclick=e=>{
   e.stopPropagation();
   gradSelectedIdx=idx;
   for(const ch of gmStops.children)ch.classList.toggle('selected',ch===pin);
   syncStopInspector();
   gmStopColor.click();
  };
  gmStops.append(pin);
 });
}
function addGradStopAtClientX(clientX){
 if(!gradDraft||gradDraft.stops.length>=24)return;
 const r=gmBar.getBoundingClientRect();
 const pos=Math.max(0,Math.min(100,Math.round(((clientX-r.left)/Math.max(1,r.width))*100)));
 const color=sampleGradientAt(gradDraft.stops,pos);
 const fresh={pos,color};
 gradDraft.stops.push(fresh);
 gradDraft.stops.sort((a,b)=>a.pos-b.pos);
 gradSelectedIdx=gradDraft.stops.indexOf(fresh);
 renderGradStops();
 syncStopInspector();
 syncGradBarBg();
 applyLiveGradientOnly();
}
function deleteSelectedGradStop(){
 if(!gradModalOpen||!gradDraft||gradDraft.stops.length<=2)return;
 gradDraft.stops.splice(gradSelectedIdx,1);
 gradSelectedIdx=Math.max(0,Math.min(gradSelectedIdx,gradDraft.stops.length-1));
 renderGradStops();
 syncStopInspector();
 syncGradBarBg();
 applyLiveGradientOnly();
}
function openGradModal(){
 const b=bubble();
 if(!b||maskEdit)return;
 if(!b.translation?.trim()){info('กรุณาใส่คำแปลไทยก่อนตั้งค่า Gradient Overlay');return}
 exitGradDragPicker(false);
 if(strokeModalOpen)closeStrokeModal(false);
 if(outerGlowModalOpen)closeOuterGlowModal(false);
 if(colorOverlayModalOpen)closeColorOverlayModal(false);
 if(motionBlurModalOpen)closeMotionBlurModal(false);
 if(view!=='thai'){view='thai';compareOriginal=false;image();draw();bars()}
 const l=b.text_layer||(b.text_layer={});
 const targets=getSelectedBubbles();
 const list=targets.length>1?targets:[b];
 gradBeforeStyle=list.length>1?captureGroupProps(list):captureStyle(b);
 gradSnapshot=list.length>1?new Map(list.map(x=>[x.id,x.text_layer?.gradient?cloneGradient(x.text_layer.gradient):null])):(l.gradient?cloneGradient(l.gradient):null);
 gradDraft=resolveGradientForEnable(l.gradient);
 gradSelectedIdx=0;
 gradModalOpen=true;
 gmBlend.value=gradDraft.blend_mode;
 gmOpacity.value=gradDraft.opacity;
 gmOpacityNum.value=gradDraft.opacity;
 gmReverse.checked=gradDraft.reverse;
 gmStyle.value=gradDraft.style;
 gmAngle.value=gradDraft.angle;
 gmAngleNum.value=gradDraft.angle;
 gmDialNeedle.style.transform='rotate('+(-gradDraft.angle)+'deg)';
 gmDial.setAttribute('aria-valuenow',String(gradDraft.angle));
 gmScale.value=gradDraft.scale;
 gmScaleNum.value=gradDraft.scale;
 gmAlign.checked=gradDraft.align_with_layer;
 renderGradStops();
 syncStopInspector();
 syncGradBarBg();
 const rightRect=$('right').getBoundingClientRect();
 const trigRect=$('openGradBtn')?.getBoundingClientRect();
 const mw=gradModal.offsetWidth||368, mh=gradModal.offsetHeight||450;
 gradPos={
  x:Math.max(8,rightRect.left-mw-14),
  y:Math.max(52,Math.min(innerHeight-mh-16,(trigRect?trigRect.top-120:90)))
 };
 gradModal.inert=false;
 gradModal.style.transform='translate3d('+Math.round(gradPos.x)+'px,'+Math.round(gradPos.y)+'px,0)';
 gradModal.classList.add('visible');
 if($('gradient'))$('gradient').checked=true;
 applyLiveGradientOnly();
}
function closeGradModal(commit){
 if(!gradModalOpen)return;
 if(eyedropMode==='button'&&eyedropTarget==='gradient')cancelEyedropper();
 gradModalOpen=false;
 gradWinDrag=null;gradStopDrag=null;gradDialDrag=null;
 gradModal.inert=true;
 gradModal.classList.remove('visible');
 if(altHeld)releaseAltEyedropper();else syncEyedropperUi();
 const b=bubble();
 if(!b){gradDraft=null;gradSnapshot=null;gradBeforeStyle=null;return}
 const targets=getSelectedBubbles();
 const list=targets.length>1?targets:[b];
 const l=b.text_layer||(b.text_layer={});
 if(commit&&gradDraft){
  gradDraft.stops.sort((a,b)=>a.pos-b.pos);
  const gradient=cloneGradient({...gradDraft,enabled:true});
  saveLastFxGradient(gradient);
  if($('gradient'))$('gradient').checked=true;
  syncInspectorGradSwatch(gradient);
  if(list.length>1){
   const items=list.map(item=>{
    const il=item.text_layer||(item.text_layer={});
    const st={stroke:cloneStroke(il.stroke),gradient:cloneGradient(gradient),color_overlay:cloneColorOverlay(il.color_overlay),outer_glow:cloneOuterGlow(il.outer_glow),motion_blur:cloneMotionBlur(il.motion_blur)};
    Object.assign(il,st);
    return {id:item.id,style:st};
   });
   pushHistoryEntry(gradBeforeStyle,captureGroupProps(list),'การปรับ Gradient Overlay ('+list.length+' กรอบ)');
   queueBatchEdit(items);run(flush);
   updateSidebarBubbleRows(list);applyLiveBubblesStyle(list);
  }else{
   const stroke=cloneStroke(l.stroke);
   const color_overlay=cloneColorOverlay(l.color_overlay);
   const outer_glow=cloneOuterGlow(l.outer_glow);
   const motion_blur=cloneMotionBlur(l.motion_blur);
   const style={stroke,gradient,color_overlay,outer_glow,motion_blur};
   Object.assign(l,style);
   pushStyleHistory(gradBeforeStyle,captureStyle(b),'การปรับ Gradient Overlay');
   queueEdit({style});run(flush);
   updateSidebarBubbleRow(b);applyLiveBubbleStyle();
  }
 }else{
  if(gradSnapshot instanceof Map){
   for(const item of list){
    const il=item.text_layer||(item.text_layer={});
    const prevG=gradSnapshot.get(item.id);
    il.gradient=prevG?cloneGradient(prevG):cloneGradient(null);
   }
   const primaryRestored=gradSnapshot.get(b.id)?cloneGradient(gradSnapshot.get(b.id)):cloneGradient(null);
   if($('gradient'))$('gradient').checked=!!primaryRestored.enabled;
   syncInspectorGradSwatch(primaryRestored);
   applyLiveBubblesStyle(list);
  }else{
   const restored=gradSnapshot?cloneGradient(gradSnapshot):cloneGradient(null);
   l.gradient=restored;
   if($('gradient'))$('gradient').checked=!!restored.enabled;
   syncInspectorGradSwatch(restored);
   applyLiveBubbleStyle();
  }
 }
 gradDraft=null;gradSnapshot=null;gradBeforeStyle=null;
}

gradHeader.onpointerdown=e=>{
 if(e.button!==0||e.target.closest('button')||!gradModalOpen)return;
 const r=gradModal.getBoundingClientRect();
 gradWinDrag={id:e.pointerId,dx:e.clientX-r.left,dy:e.clientY-r.top,width:r.width,height:r.height};
 gradPos={x:r.left,y:r.top};
 try{gradHeader.setPointerCapture(e.pointerId)}catch{}
 e.preventDefault();
};
gradHeader.onpointermove=e=>{
 if(!gradWinDrag||gradWinDrag.id!==e.pointerId)return;
 gradPos={x:e.clientX-gradWinDrag.dx,y:e.clientY-gradWinDrag.dy};
 scheduleGradModalPos();
};
gradHeader.onpointerup=gradHeader.onlostpointercapture=()=>{gradWinDrag=null};

gmClose.onclick=()=>closeGradModal(false);
gmCancel.onclick=()=>closeGradModal(false);
gmOk.onclick=()=>closeGradModal(true);

gmBlend.onchange=()=>{if(!gradDraft)return;gradDraft.blend_mode=gmBlend.value;applyLiveGradientOnly()};
gmStyle.onchange=()=>{if(!gradDraft)return;gradDraft.style=gmStyle.value;applyLiveGradientOnly()};
gmReverse.onchange=()=>{if(!gradDraft)return;gradDraft.reverse=gmReverse.checked;applyLiveGradientOnly()};
gmAlign.onchange=()=>{if(!gradDraft)return;gradDraft.align_with_layer=gmAlign.checked;applyLiveGradientOnly()};

gmOpacity.oninput=()=>{if(!gradDraft)return;const v=Math.max(0,Math.min(100,Math.round(+gmOpacity.value)));gradDraft.opacity=v;gmOpacityNum.value=v;applyLiveGradientOnly()};
gmOpacityNum.oninput=()=>{if(!gradDraft)return;const v=Number(gmOpacityNum.value);if(Number.isFinite(v)){const c=Math.max(0,Math.min(100,Math.round(v)));gradDraft.opacity=c;gmOpacity.value=c;applyLiveGradientOnly()}};
gmOpacityNum.onchange=()=>{if(gradDraft)gmOpacityNum.value=gradDraft.opacity};

gmAngle.oninput=()=>{setGradAngle(+gmAngle.value)};
gmAngleNum.oninput=()=>{const v=Number(gmAngleNum.value);if(Number.isFinite(v)&&v>=-180&&v<=180)setGradAngle(v)};
gmAngleNum.onchange=()=>{if(gradDraft)gmAngleNum.value=gradDraft.angle};

const updateDialFromPointer=e=>{
 if(!gradDialDrag)return;
 let ang=Math.round(Math.atan2(-(e.clientY-gradDialDrag.cy),e.clientX-gradDialDrag.cx)*180/Math.PI);
 if(e.shiftKey)ang=Math.round(ang/15)*15;
 if(ang===-180)ang=180;
 setGradAngle(ang);
};
gmDial.onpointerdown=e=>{
 if(e.button!==0||!gradDraft)return;
 const r=gmDial.getBoundingClientRect();
 gradDialDrag={id:e.pointerId,cx:r.left+r.width/2,cy:r.top+r.height/2};
 try{gmDial.setPointerCapture(e.pointerId)}catch{}
 e.preventDefault();
 updateDialFromPointer(e);
};
gmDial.onpointermove=e=>{if(gradDialDrag&&gradDialDrag.id===e.pointerId)updateDialFromPointer(e)};
gmDial.onpointerup=gmDial.onlostpointercapture=()=>{gradDialDrag=null};

gmScale.oninput=()=>{if(!gradDraft)return;const v=Math.max(10,Math.min(150,Math.round(+gmScale.value)));gradDraft.scale=v;gmScaleNum.value=v;applyLiveGradientOnly()};
gmScaleNum.oninput=()=>{if(!gradDraft)return;const v=Number(gmScaleNum.value);if(Number.isFinite(v)&&v>=10&&v<=150){const c=Math.round(v);gradDraft.scale=c;gmScale.value=c;applyLiveGradientOnly()}};
gmScaleNum.onchange=()=>{if(gradDraft)gmScaleNum.value=gradDraft.scale};

gmBar.onclick=e=>addGradStopAtClientX(e.clientX);
gmStops.onclick=e=>{if(e.target===gmStops)addGradStopAtClientX(e.clientX)};
gmStopColor.oninput=()=>applyGradientStopColor(gmStopColor.value);
gmStopPos.oninput=()=>{
 if(!gradDraft)return;
 const st=gradDraft.stops[gradSelectedIdx];if(!st)return;
 const v=Number(gmStopPos.value);
 if(Number.isFinite(v)){
  const pct=Math.max(0,Math.min(100,Math.round(v)));
  st.pos=pct;
  const pin=gmStops.children[gradSelectedIdx];
  if(pin)pin.style.left=pct+'%';
  syncGradBarBg();
  applyLiveGradientOnly();
 }
};
gmStopPos.onchange=()=>{
 if(!gradDraft)return;
 const active=gradDraft.stops[gradSelectedIdx];if(!active)return;
 gradDraft.stops.sort((a,b)=>a.pos-b.pos);
 gradSelectedIdx=Math.max(0,gradDraft.stops.indexOf(active));
 renderGradStops();syncStopInspector();syncGradBarBg();applyLiveGradientOnly();
};
gmStopDel.onclick=()=>deleteSelectedGradStop();

// === Photoshop Classic Floating Stroke Modal (Mount Once, 60fps) ===
const strokeModal=$('strokeModal'), strokeHeader=$('strokeHeader'), smClose=$('smClose'), smCancel=$('smCancel'), smOk=$('smOk');
const smSize=$('smSize'), smSizeNum=$('smSizeNum'), smPosition=$('smPosition'), smBlend=$('smBlend');
const smOpacity=$('smOpacity'), smOpacityNum=$('smOpacityNum'), smColor=$('smColor'), smColorHex=$('smColorHex');

let strokeModalOpen=false, strokeDraft=null, strokeSnapshot=null, strokeBeforeStyle=null;
let strokePos={x:0,y:0}, strokeWinDrag=null, strokeWinFrame=0;

function scheduleStrokeModalPos(){
 if(strokeWinFrame)return;
 strokeWinFrame=requestAnimationFrame(()=>{
  strokeWinFrame=0;
  if(!strokeModal||!strokeModalOpen)return;
  const w=strokeWinDrag?.width??strokeModal.offsetWidth, h=strokeWinDrag?.height??strokeModal.offsetHeight;
  const x=Math.max(8,Math.min(innerWidth-w-8,strokePos.x));
  const y=Math.max(8,Math.min(innerHeight-h-8,strokePos.y));
  strokePos={x,y};
  strokeModal.style.transform='translate3d('+Math.round(x)+'px,'+Math.round(y)+'px,0)';
 });
}
function applyLiveStrokeOnly(){
 const b=bubble();
 if(!b||!strokeDraft)return;
 const targets=getSelectedBubbles();
 const list=targets.length>1?targets:[b];
 const ov=$('overlay');
 for(const item of list){
  const l=item.text_layer||(item.text_layer={});
  l.stroke=strokeDraft;
  const node=ov?.querySelector('.bubble[data-id="'+CSS.escape(item.id)+'"]');
  if(node){
   const sp=node.querySelector('.txt-fill')||node.querySelector('span');
   const spStroke=node.querySelector('.txt-stroke');
   const spGlow=node.querySelector('.txt-glow');
   const tm=isTextTransform(item);
   if(Array.isArray(l.color_spans)&&l.color_spans.length){
    renderFillLabelContent(sp,tm&&!l.hidden?(l.text||item.translation):'',l,tm,spStroke,spGlow);
   }
   applyLabelEffects(sp,spStroke,spGlow,l,tm,item.id);
  }
 }
 syncInspectorStrokeUi(strokeDraft);
}
function applyStrokeModalColor(hexVal){
 if(!strokeDraft||!hexVal)return;
 const hexUpper=String(hexVal).toUpperCase(), hexLower=hexUpper.toLowerCase();
 strokeDraft.color=hexToRgb(hexUpper);
 if(smColor&&smColor.value!==hexLower)smColor.value=hexLower;
 if(smColorHex)smColorHex.textContent=hexUpper;
 applyLiveStrokeOnly();
}
function openStrokeModal(){
 const b=bubble();
 if(!b||maskEdit)return;
 if(!b.translation?.trim()){info('กรุณาใส่คำแปลไทยก่อนตั้งค่า Stroke');return}
 if(gradModalOpen)closeGradModal(false);
 if(outerGlowModalOpen)closeOuterGlowModal(false);
 if(colorOverlayModalOpen)closeColorOverlayModal(false);
 if(motionBlurModalOpen)closeMotionBlurModal(false);
 if(view!=='thai'){view='thai';compareOriginal=false;image();draw();bars()}
 const l=b.text_layer||(b.text_layer={});
 const targets=getSelectedBubbles();
 const list=targets.length>1?targets:[b];
 strokeBeforeStyle=list.length>1?captureGroupProps(list):captureStyle(b);
 strokeSnapshot=list.length>1?new Map(list.map(x=>[x.id,x.text_layer?.stroke?cloneStroke(x.text_layer.stroke):null])):(l.stroke?cloneStroke(l.stroke):null);
 strokeDraft=resolveStrokeForEnable(l.stroke);
 strokeModalOpen=true;
 lastColorTarget='stroke';
 const hexUpper=rgbToHexUpper(strokeDraft.color), hexLower=hexUpper.toLowerCase();
 smSize.value=strokeDraft.size;
 smSizeNum.value=strokeDraft.size;
 smPosition.value=strokeDraft.position;
 smBlend.value=strokeDraft.blend_mode;
 smOpacity.value=strokeDraft.opacity;
 smOpacityNum.value=strokeDraft.opacity;
 smColor.value=hexLower;
 if(smColorHex)smColorHex.textContent=hexUpper;
 const rightRect=$('right').getBoundingClientRect();
 const trigRect=$('openStrokeBtn')?.getBoundingClientRect();
 const mw=strokeModal.offsetWidth||348, mh=strokeModal.offsetHeight||360;
 strokePos={
  x:Math.max(8,rightRect.left-mw-14),
  y:Math.max(52,Math.min(innerHeight-mh-16,(trigRect?trigRect.top-90:90)))
 };
 strokeModal.inert=false;
 strokeModal.style.transform='translate3d('+Math.round(strokePos.x)+'px,'+Math.round(strokePos.y)+'px,0)';
 strokeModal.classList.add('visible');
 if($('stroke'))$('stroke').checked=true;
 applyLiveStrokeOnly();
}
function closeStrokeModal(commit){
 if(!strokeModalOpen)return;
 if(eyedropMode==='button'&&eyedropTarget==='stroke')cancelEyedropper();
 strokeModalOpen=false;
 strokeWinDrag=null;
 strokeModal.inert=true;
 strokeModal.classList.remove('visible');
 if(altHeld)releaseAltEyedropper();else syncEyedropperUi();
 const b=bubble();
 if(!b){strokeDraft=null;strokeSnapshot=null;strokeBeforeStyle=null;return}
 const targets=getSelectedBubbles();
 const list=targets.length>1?targets:[b];
 const l=b.text_layer||(b.text_layer={});
 if(commit&&strokeDraft){
  const stroke=cloneStroke({...strokeDraft,enabled:true});
  saveLastFxStroke(stroke);
  if($('stroke'))$('stroke').checked=true;
  syncInspectorStrokeUi(stroke);
  if(list.length>1){
   const items=list.map(item=>{
    const il=item.text_layer||(item.text_layer={});
    const st={stroke:cloneStroke(stroke),gradient:cloneGradient(il.gradient),color_overlay:cloneColorOverlay(il.color_overlay),outer_glow:cloneOuterGlow(il.outer_glow),motion_blur:cloneMotionBlur(il.motion_blur)};
    Object.assign(il,st);
    return {id:item.id,style:st};
   });
   pushHistoryEntry(strokeBeforeStyle,captureGroupProps(list),'การปรับ Stroke ('+list.length+' กรอบ)');
   queueBatchEdit(items);run(flush);
   updateSidebarBubbleRows(list);applyLiveBubblesStyle(list);
  }else{
   const gradient=cloneGradient(l.gradient);
   const color_overlay=cloneColorOverlay(l.color_overlay);
   const outer_glow=cloneOuterGlow(l.outer_glow);
   const motion_blur=cloneMotionBlur(l.motion_blur);
   const style={stroke,gradient,color_overlay,outer_glow,motion_blur};
   Object.assign(l,style);
   pushStyleHistory(strokeBeforeStyle,captureStyle(b),'การปรับ Stroke');
   queueEdit({style});run(flush);
   updateSidebarBubbleRow(b);applyLiveBubbleStyle();
  }
 }else{
  if(strokeSnapshot instanceof Map){
   for(const item of list){
    const il=item.text_layer||(item.text_layer={});
    const prevS=strokeSnapshot.get(item.id);
    il.stroke=prevS?cloneStroke(prevS):cloneStroke(null);
   }
   const primaryRestored=strokeSnapshot.get(b.id)?cloneStroke(strokeSnapshot.get(b.id)):cloneStroke(null);
   if($('stroke'))$('stroke').checked=!!primaryRestored.enabled;
   syncInspectorStrokeUi(primaryRestored);
   applyLiveBubblesStyle(list);
  }else{
   const restored=strokeSnapshot?cloneStroke(strokeSnapshot):cloneStroke(null);
   l.stroke=restored;
   if($('stroke'))$('stroke').checked=!!restored.enabled;
   syncInspectorStrokeUi(restored);
   applyLiveBubbleStyle();
  }
 }
 strokeDraft=null;strokeSnapshot=null;strokeBeforeStyle=null;
}

strokeHeader.onpointerdown=e=>{
 if(e.button!==0||e.target.closest('button')||!strokeModalOpen)return;
 const r=strokeModal.getBoundingClientRect();
 strokeWinDrag={id:e.pointerId,dx:e.clientX-r.left,dy:e.clientY-r.top,width:r.width,height:r.height};
 strokePos={x:r.left,y:r.top};
 try{strokeHeader.setPointerCapture(e.pointerId)}catch{}
 e.preventDefault();
};
strokeHeader.onpointermove=e=>{
 if(!strokeWinDrag||strokeWinDrag.id!==e.pointerId)return;
 strokePos={x:e.clientX-strokeWinDrag.dx,y:e.clientY-strokeWinDrag.dy};
 scheduleStrokeModalPos();
};
strokeHeader.onpointerup=strokeHeader.onlostpointercapture=()=>{strokeWinDrag=null};

smClose.onclick=()=>closeStrokeModal(false);
smCancel.onclick=()=>closeStrokeModal(false);
smOk.onclick=()=>closeStrokeModal(true);

smSize.oninput=()=>{if(!strokeDraft)return;const v=Math.max(1,Math.min(20,Math.round(+smSize.value)));strokeDraft.size=v;smSizeNum.value=v;applyLiveStrokeOnly()};
smSizeNum.oninput=()=>{if(!strokeDraft)return;const v=Number(smSizeNum.value);if(Number.isFinite(v)&&v>=1&&v<=20){const c=Math.round(v);strokeDraft.size=c;smSize.value=c;applyLiveStrokeOnly()}};
smSizeNum.onchange=()=>{if(strokeDraft)smSizeNum.value=strokeDraft.size};

smPosition.onchange=()=>{if(!strokeDraft)return;strokeDraft.position=STROKE_POSITIONS.includes(smPosition.value)?smPosition.value:'outside';applyLiveStrokeOnly()};
smBlend.onchange=()=>{if(!strokeDraft)return;strokeDraft.blend_mode=STROKE_BLEND_MAP[String(smBlend.value||'').toLowerCase()]||'Normal';applyLiveStrokeOnly()};

smOpacity.oninput=()=>{if(!strokeDraft)return;const v=Math.max(0,Math.min(100,Math.round(+smOpacity.value)));strokeDraft.opacity=v;smOpacityNum.value=v;applyLiveStrokeOnly()};
smOpacityNum.oninput=()=>{if(!strokeDraft)return;const v=Number(smOpacityNum.value);if(Number.isFinite(v)&&v>=0&&v<=100){const c=Math.round(v);strokeDraft.opacity=c;smOpacity.value=c;applyLiveStrokeOnly()}};
smOpacityNum.onchange=()=>{if(strokeDraft)smOpacityNum.value=strokeDraft.opacity};

smColor.oninput=()=>applyStrokeModalColor(smColor.value);

// === Photoshop Classic Floating Outer Glow Modal (Mount Once, 60fps) ===
const outerGlowModal=$('outerGlowModal'), outerGlowHeader=$('outerGlowHeader'), ogClose=$('ogClose'), ogCancel=$('ogCancel'), ogOk=$('ogOk');
const ogBlend=$('ogBlend'), ogOpacity=$('ogOpacity'), ogOpacityNum=$('ogOpacityNum');
const ogColor=$('ogColor'), ogColorHex=$('ogColorHex');
const ogSpread=$('ogSpread'), ogSpreadNum=$('ogSpreadNum'), ogSize=$('ogSize'), ogSizeNum=$('ogSizeNum');

let outerGlowModalOpen=false, outerGlowDraft=null, outerGlowSnapshot=null, outerGlowBeforeStyle=null;
let outerGlowPos={x:0,y:0}, outerGlowWinDrag=null, outerGlowWinFrame=0;

function scheduleOuterGlowModalPos(){
 if(outerGlowWinFrame)return;
 outerGlowWinFrame=requestAnimationFrame(()=>{
  outerGlowWinFrame=0;
  if(!outerGlowModal||!outerGlowModalOpen)return;
  const w=outerGlowWinDrag?.width??outerGlowModal.offsetWidth, h=outerGlowWinDrag?.height??outerGlowModal.offsetHeight;
  const x=Math.max(8,Math.min(innerWidth-w-8,outerGlowPos.x));
  const y=Math.max(8,Math.min(innerHeight-h-8,outerGlowPos.y));
  outerGlowPos={x,y};
  outerGlowModal.style.transform='translate3d('+Math.round(x)+'px,'+Math.round(y)+'px,0)';
 });
}
function applyLiveOuterGlowOnly(){
 const b=bubble();
 if(!b||!outerGlowDraft)return;
 const targets=getSelectedBubbles();
 const list=targets.length>1?targets:[b];
 const ov=$('overlay');
 for(const item of list){
  const l=item.text_layer||(item.text_layer={});
  l.outer_glow=outerGlowDraft;
  const node=ov?.querySelector('.bubble[data-id="'+CSS.escape(item.id)+'"]');
  if(node){
   const sp=node.querySelector('.txt-fill')||node.querySelector('span');
   const spStroke=node.querySelector('.txt-stroke');
   const spGlow=node.querySelector('.txt-glow');
   const tm=isTextTransform(item);
   if(Array.isArray(l.color_spans)&&l.color_spans.length){
    renderFillLabelContent(sp,tm&&!l.hidden?(l.text||item.translation):'',l,tm,spStroke,spGlow);
   }
   applyLabelEffects(sp,spStroke,spGlow,l,tm,item.id);
  }
 }
 syncInspectorOuterGlowUi(outerGlowDraft);
}
function applyOuterGlowModalColor(hexVal){
 if(!outerGlowDraft||!hexVal)return;
 const hexUpper=rgbToHexUpper(hexToRgb(hexVal)), hexLower=hexUpper.toLowerCase();
 outerGlowDraft.color=hexLower;
 if(ogColor&&ogColor.value!==hexLower)ogColor.value=hexLower;
 if(ogColorHex)ogColorHex.textContent=hexUpper;
 applyLiveOuterGlowOnly();
}
function openOuterGlowModal(){
 const b=bubble();
 if(!b||maskEdit)return;
 if(!b.translation?.trim()){info('กรุณาใส่คำแปลไทยก่อนตั้งค่า Outer Glow');return}
 if(gradModalOpen)closeGradModal(false);
 if(strokeModalOpen)closeStrokeModal(false);
 if(colorOverlayModalOpen)closeColorOverlayModal(false);
 if(motionBlurModalOpen)closeMotionBlurModal(false);
 if(view!=='thai'){view='thai';compareOriginal=false;image();draw();bars()}
 const l=b.text_layer||(b.text_layer={});
 const targets=getSelectedBubbles();
 const list=targets.length>1?targets:[b];
 outerGlowBeforeStyle=list.length>1?captureGroupProps(list):captureStyle(b);
 outerGlowSnapshot=list.length>1?new Map(list.map(x=>[x.id,x.text_layer?.outer_glow?cloneOuterGlow(x.text_layer.outer_glow):null])):(l.outer_glow?cloneOuterGlow(l.outer_glow):null);
 outerGlowDraft=resolveOuterGlowForEnable(l.outer_glow);
 outerGlowModalOpen=true;
 lastColorTarget='outer_glow';
 const hexUpper=rgbToHexUpper(hexToRgb(outerGlowDraft.color)), hexLower=hexUpper.toLowerCase();
 ogBlend.value=outerGlowDraft.blend_mode;
 ogOpacity.value=outerGlowDraft.opacity;
 ogOpacityNum.value=outerGlowDraft.opacity;
 ogColor.value=hexLower;
 if(ogColorHex)ogColorHex.textContent=hexUpper;
 ogSpread.value=outerGlowDraft.spread;
 ogSpreadNum.value=outerGlowDraft.spread;
 ogSize.value=outerGlowDraft.size;
 ogSizeNum.value=outerGlowDraft.size;
 const rightRect=$('right').getBoundingClientRect();
 const trigRect=$('openOuterGlowBtn')?.getBoundingClientRect();
 const mw=outerGlowModal.offsetWidth||348, mh=outerGlowModal.offsetHeight||380;
 outerGlowPos={
  x:Math.max(8,rightRect.left-mw-14),
  y:Math.max(52,Math.min(innerHeight-mh-16,(trigRect?trigRect.top-110:90)))
 };
 outerGlowModal.inert=false;
 outerGlowModal.style.transform='translate3d('+Math.round(outerGlowPos.x)+'px,'+Math.round(outerGlowPos.y)+'px,0)';
 outerGlowModal.classList.add('visible');
 if($('outerGlow'))$('outerGlow').checked=true;
 applyLiveOuterGlowOnly();
}
function closeOuterGlowModal(commit){
 if(!outerGlowModalOpen)return;
 if(eyedropMode==='button'&&eyedropTarget==='outer_glow')cancelEyedropper();
 outerGlowModalOpen=false;
 outerGlowWinDrag=null;
 outerGlowModal.inert=true;
 outerGlowModal.classList.remove('visible');
 if(altHeld)releaseAltEyedropper();else syncEyedropperUi();
 const b=bubble();
 if(!b){outerGlowDraft=null;outerGlowSnapshot=null;outerGlowBeforeStyle=null;return}
 const targets=getSelectedBubbles();
 const list=targets.length>1?targets:[b];
 const l=b.text_layer||(b.text_layer={});
 if(commit&&outerGlowDraft){
  const outer_glow=cloneOuterGlow({...outerGlowDraft,enabled:true});
  saveLastFxOuterGlow(outer_glow);
  if($('outerGlow'))$('outerGlow').checked=true;
  syncInspectorOuterGlowUi(outer_glow);
  if(list.length>1){
   const items=list.map(item=>{
    const il=item.text_layer||(item.text_layer={});
    const st={stroke:cloneStroke(il.stroke),gradient:cloneGradient(il.gradient),color_overlay:cloneColorOverlay(il.color_overlay),outer_glow:cloneOuterGlow(outer_glow),motion_blur:cloneMotionBlur(il.motion_blur)};
    Object.assign(il,st);
    return {id:item.id,style:st};
   });
   pushHistoryEntry(outerGlowBeforeStyle,captureGroupProps(list),'การปรับ Outer Glow ('+list.length+' กรอบ)');
   queueBatchEdit(items);run(flush);
   updateSidebarBubbleRows(list);applyLiveBubblesStyle(list);
  }else{
   const stroke=cloneStroke(l.stroke);
   const gradient=cloneGradient(l.gradient);
   const color_overlay=cloneColorOverlay(l.color_overlay);
   const motion_blur=cloneMotionBlur(l.motion_blur);
   const style={stroke,gradient,color_overlay,outer_glow,motion_blur};
   Object.assign(l,style);
   pushStyleHistory(outerGlowBeforeStyle,captureStyle(b),'การปรับ Outer Glow');
   queueEdit({style});run(flush);
   updateSidebarBubbleRow(b);applyLiveBubbleStyle();
  }
 }else{
  if(outerGlowSnapshot instanceof Map){
   for(const item of list){
    const il=item.text_layer||(item.text_layer={});
    const prevOg=outerGlowSnapshot.get(item.id);
    il.outer_glow=prevOg?cloneOuterGlow(prevOg):cloneOuterGlow(null);
   }
   const primaryRestored=outerGlowSnapshot.get(b.id)?cloneOuterGlow(outerGlowSnapshot.get(b.id)):cloneOuterGlow(null);
   if($('outerGlow'))$('outerGlow').checked=!!primaryRestored.enabled;
   syncInspectorOuterGlowUi(primaryRestored);
   applyLiveBubblesStyle(list);
  }else{
   const restored=outerGlowSnapshot?cloneOuterGlow(outerGlowSnapshot):cloneOuterGlow(null);
   l.outer_glow=restored;
   if($('outerGlow'))$('outerGlow').checked=!!restored.enabled;
   syncInspectorOuterGlowUi(restored);
   applyLiveBubbleStyle();
  }
 }
 outerGlowDraft=null;outerGlowSnapshot=null;outerGlowBeforeStyle=null;
}

outerGlowHeader.onpointerdown=e=>{
 if(e.button!==0||e.target.closest('button')||!outerGlowModalOpen)return;
 const r=outerGlowModal.getBoundingClientRect();
 outerGlowWinDrag={id:e.pointerId,dx:e.clientX-r.left,dy:e.clientY-r.top,width:r.width,height:r.height};
 outerGlowPos={x:r.left,y:r.top};
 try{outerGlowHeader.setPointerCapture(e.pointerId)}catch{}
 e.preventDefault();
};
outerGlowHeader.onpointermove=e=>{
 if(!outerGlowWinDrag||outerGlowWinDrag.id!==e.pointerId)return;
 outerGlowPos={x:e.clientX-outerGlowWinDrag.dx,y:e.clientY-outerGlowWinDrag.dy};
 scheduleOuterGlowModalPos();
};
outerGlowHeader.onpointerup=outerGlowHeader.onlostpointercapture=()=>{outerGlowWinDrag=null};

ogClose.onclick=()=>closeOuterGlowModal(false);
ogCancel.onclick=()=>closeOuterGlowModal(false);
ogOk.onclick=()=>closeOuterGlowModal(true);

ogBlend.onchange=()=>{if(!outerGlowDraft)return;const v=String(ogBlend.value||'screen').toLowerCase();outerGlowDraft.blend_mode=OUTER_GLOW_BLEND_MODES.includes(v)?v:'screen';applyLiveOuterGlowOnly()};

ogOpacity.oninput=()=>{if(!outerGlowDraft)return;const v=Math.max(0,Math.min(100,Math.round(+ogOpacity.value)));outerGlowDraft.opacity=v;ogOpacityNum.value=v;applyLiveOuterGlowOnly()};
ogOpacityNum.oninput=()=>{if(!outerGlowDraft)return;const v=Number(ogOpacityNum.value);if(Number.isFinite(v)&&v>=0&&v<=100){const c=Math.round(v);outerGlowDraft.opacity=c;ogOpacity.value=c;applyLiveOuterGlowOnly()}};
ogOpacityNum.onchange=()=>{if(outerGlowDraft)ogOpacityNum.value=outerGlowDraft.opacity};

ogSpread.oninput=()=>{if(!outerGlowDraft)return;const v=Math.max(0,Math.min(100,Math.round(+ogSpread.value)));outerGlowDraft.spread=v;ogSpreadNum.value=v;applyLiveOuterGlowOnly()};
ogSpreadNum.oninput=()=>{if(!outerGlowDraft)return;const v=Number(ogSpreadNum.value);if(Number.isFinite(v)&&v>=0&&v<=100){const c=Math.round(v);outerGlowDraft.spread=c;ogSpread.value=c;applyLiveOuterGlowOnly()}};
ogSpreadNum.onchange=()=>{if(outerGlowDraft)ogSpreadNum.value=outerGlowDraft.spread};

ogSize.oninput=()=>{if(!outerGlowDraft)return;const v=Math.max(0,Math.min(250,Math.round(+ogSize.value)));outerGlowDraft.size=v;ogSizeNum.value=v;applyLiveOuterGlowOnly()};
ogSizeNum.oninput=()=>{if(!outerGlowDraft)return;const v=Number(ogSizeNum.value);if(Number.isFinite(v)&&v>=0&&v<=250){const c=Math.round(v);outerGlowDraft.size=c;ogSize.value=c;applyLiveOuterGlowOnly()}};
ogSizeNum.onchange=()=>{if(outerGlowDraft)ogSizeNum.value=outerGlowDraft.size};

ogColor.oninput=()=>applyOuterGlowModalColor(ogColor.value);

// === Photoshop Classic Floating Color Overlay Modal (Mount Once, 60fps) ===
const colorOverlayModal=$('colorOverlayModal'), colorOverlayHeader=$('colorOverlayHeader'), coClose=$('coClose'), coCancel=$('coCancel'), coOk=$('coOk');
const coBlend=$('coBlend'), coOpacity=$('coOpacity'), coOpacityNum=$('coOpacityNum');
const coColor=$('coColor'), coColorHex=$('coColorHex');

let colorOverlayModalOpen=false, colorOverlayDraft=null, colorOverlaySnapshot=null, colorOverlayBeforeStyle=null;
let colorOverlayPos={x:0,y:0}, colorOverlayWinDrag=null, colorOverlayWinFrame=0;

function scheduleColorOverlayModalPos(){
 if(colorOverlayWinFrame)return;
 colorOverlayWinFrame=requestAnimationFrame(()=>{
  colorOverlayWinFrame=0;
  if(!colorOverlayModal||!colorOverlayModalOpen)return;
  const w=colorOverlayWinDrag?.width??colorOverlayModal.offsetWidth, h=colorOverlayWinDrag?.height??colorOverlayModal.offsetHeight;
  const x=Math.max(8,Math.min(innerWidth-w-8,colorOverlayPos.x));
  const y=Math.max(8,Math.min(innerHeight-h-8,colorOverlayPos.y));
  colorOverlayPos={x,y};
  colorOverlayModal.style.transform='translate3d('+Math.round(x)+'px,'+Math.round(y)+'px,0)';
 });
}
function applyLiveColorOverlayOnly(){
 const b=bubble();
 if(!b||!colorOverlayDraft)return;
 const targets=getSelectedBubbles();
 const list=targets.length>1?targets:[b];
 const ov=$('overlay');
 for(const item of list){
  const l=item.text_layer||(item.text_layer={});
  l.color_overlay=colorOverlayDraft;
  const node=ov?.querySelector('.bubble[data-id="'+CSS.escape(item.id)+'"]');
  if(node){
   const sp=node.querySelector('.txt-fill')||node.querySelector('span');
   const spStroke=node.querySelector('.txt-stroke');
   const spGlow=node.querySelector('.txt-glow');
   const tm=isTextTransform(item);
   if(Array.isArray(l.color_spans)&&l.color_spans.length){
    renderFillLabelContent(sp,tm&&!l.hidden?(l.text||item.translation):'',l,tm,spStroke,spGlow);
   }
   applyLabelEffects(sp,spStroke,spGlow,l,tm,item.id);
  }
 }
 syncInspectorColorOverlayUi(colorOverlayDraft);
}
function applyColorOverlayModalColor(hexVal){
 if(!colorOverlayDraft||!hexVal)return;
 const hexUpper=rgbToHexUpper(hexToRgb(hexVal)), hexLower=hexUpper.toLowerCase();
 colorOverlayDraft.color=hexLower;
 if(coColor&&coColor.value!==hexLower)coColor.value=hexLower;
 if(coColorHex)coColorHex.textContent=hexUpper;
 applyLiveColorOverlayOnly();
}
function openColorOverlayModal(){
 const b=bubble();
 if(!b||maskEdit)return;
 if(!b.translation?.trim()){info('กรุณาใส่คำแปลไทยก่อนตั้งค่า Color Overlay');return}
 if(gradModalOpen)closeGradModal(false);
 if(strokeModalOpen)closeStrokeModal(false);
 if(outerGlowModalOpen)closeOuterGlowModal(false);
 if(motionBlurModalOpen)closeMotionBlurModal(false);
 if(view!=='thai'){view='thai';compareOriginal=false;image();draw();bars()}
 const l=b.text_layer||(b.text_layer={});
 const targets=getSelectedBubbles();
 const list=targets.length>1?targets:[b];
 colorOverlayBeforeStyle=list.length>1?captureGroupProps(list):captureStyle(b);
 colorOverlaySnapshot=list.length>1?new Map(list.map(x=>[x.id,x.text_layer?.color_overlay?cloneColorOverlay(x.text_layer.color_overlay):null])):(l.color_overlay?cloneColorOverlay(l.color_overlay):null);
 colorOverlayDraft=resolveColorOverlayForEnable(l.color_overlay);
 colorOverlayModalOpen=true;
 lastColorTarget='color_overlay';
 const hexUpper=rgbToHexUpper(hexToRgb(colorOverlayDraft.color)), hexLower=hexUpper.toLowerCase();
 coBlend.value=colorOverlayDraft.blend_mode;
 coOpacity.value=colorOverlayDraft.opacity;
 coOpacityNum.value=colorOverlayDraft.opacity;
 coColor.value=hexLower;
 if(coColorHex)coColorHex.textContent=hexUpper;
 const rightRect=$('right').getBoundingClientRect();
 const trigRect=$('openColorOverlayBtn')?.getBoundingClientRect();
 const mw=colorOverlayModal.offsetWidth||348, mh=colorOverlayModal.offsetHeight||280;
 colorOverlayPos={
  x:Math.max(8,rightRect.left-mw-14),
  y:Math.max(52,Math.min(innerHeight-mh-16,(trigRect?trigRect.top-90:90)))
 };
 colorOverlayModal.inert=false;
 colorOverlayModal.style.transform='translate3d('+Math.round(colorOverlayPos.x)+'px,'+Math.round(colorOverlayPos.y)+'px,0)';
 colorOverlayModal.classList.add('visible');
 if($('colorOverlay'))$('colorOverlay').checked=true;
 applyLiveColorOverlayOnly();
}
function closeColorOverlayModal(commit){
 if(!colorOverlayModalOpen)return;
 if(eyedropMode==='button'&&eyedropTarget==='color_overlay')cancelEyedropper();
 colorOverlayModalOpen=false;
 colorOverlayWinDrag=null;
 colorOverlayModal.inert=true;
 colorOverlayModal.classList.remove('visible');
 if(altHeld)releaseAltEyedropper();else syncEyedropperUi();
 const b=bubble();
 if(!b){colorOverlayDraft=null;colorOverlaySnapshot=null;colorOverlayBeforeStyle=null;return}
 const targets=getSelectedBubbles();
 const list=targets.length>1?targets:[b];
 const l=b.text_layer||(b.text_layer={});
 if(commit&&colorOverlayDraft){
  const color_overlay=cloneColorOverlay({...colorOverlayDraft,enabled:true});
  saveLastFxColorOverlay(color_overlay);
  if($('colorOverlay'))$('colorOverlay').checked=true;
  syncInspectorColorOverlayUi(color_overlay);
  if(list.length>1){
   const items=list.map(item=>{
    const il=item.text_layer||(item.text_layer={});
    const st={stroke:cloneStroke(il.stroke),gradient:cloneGradient(il.gradient),color_overlay:cloneColorOverlay(color_overlay),outer_glow:cloneOuterGlow(il.outer_glow),motion_blur:cloneMotionBlur(il.motion_blur)};
    Object.assign(il,st);
    return {id:item.id,style:st};
   });
   pushHistoryEntry(colorOverlayBeforeStyle,captureGroupProps(list),'การปรับ Color Overlay ('+list.length+' กรอบ)');
   queueBatchEdit(items);run(flush);
   updateSidebarBubbleRows(list);applyLiveBubblesStyle(list);
  }else{
   const stroke=cloneStroke(l.stroke);
   const gradient=cloneGradient(l.gradient);
   const outer_glow=cloneOuterGlow(l.outer_glow);
   const motion_blur=cloneMotionBlur(l.motion_blur);
   const style={stroke,gradient,color_overlay,outer_glow,motion_blur};
   Object.assign(l,style);
   pushStyleHistory(colorOverlayBeforeStyle,captureStyle(b),'การปรับ Color Overlay');
   queueEdit({style});run(flush);
   updateSidebarBubbleRow(b);applyLiveBubbleStyle();
  }
 }else{
  if(colorOverlaySnapshot instanceof Map){
   for(const item of list){
    const il=item.text_layer||(item.text_layer={});
    const prevCo=colorOverlaySnapshot.get(item.id);
    il.color_overlay=prevCo?cloneColorOverlay(prevCo):cloneColorOverlay(null);
   }
   const primaryRestored=colorOverlaySnapshot.get(b.id)?cloneColorOverlay(colorOverlaySnapshot.get(b.id)):cloneColorOverlay(null);
   if($('colorOverlay'))$('colorOverlay').checked=!!primaryRestored.enabled;
   syncInspectorColorOverlayUi(primaryRestored);
   applyLiveBubblesStyle(list);
  }else{
   const restored=colorOverlaySnapshot?cloneColorOverlay(colorOverlaySnapshot):cloneColorOverlay(null);
   l.color_overlay=restored;
   if($('colorOverlay'))$('colorOverlay').checked=!!restored.enabled;
   syncInspectorColorOverlayUi(restored);
   applyLiveBubbleStyle();
  }
 }
 colorOverlayDraft=null;colorOverlaySnapshot=null;colorOverlayBeforeStyle=null;
}

colorOverlayHeader.onpointerdown=e=>{
 if(e.button!==0||e.target.closest('button')||!colorOverlayModalOpen)return;
 const r=colorOverlayModal.getBoundingClientRect();
 colorOverlayWinDrag={id:e.pointerId,dx:e.clientX-r.left,dy:e.clientY-r.top,width:r.width,height:r.height};
 colorOverlayPos={x:r.left,y:r.top};
 try{colorOverlayHeader.setPointerCapture(e.pointerId)}catch{}
 e.preventDefault();
};
colorOverlayHeader.onpointermove=e=>{
 if(!colorOverlayWinDrag||colorOverlayWinDrag.id!==e.pointerId)return;
 colorOverlayPos={x:e.clientX-colorOverlayWinDrag.dx,y:e.clientY-colorOverlayWinDrag.dy};
 scheduleColorOverlayModalPos();
};
colorOverlayHeader.onpointerup=colorOverlayHeader.onlostpointercapture=()=>{colorOverlayWinDrag=null};

coClose.onclick=()=>closeColorOverlayModal(false);
coCancel.onclick=()=>closeColorOverlayModal(false);
coOk.onclick=()=>closeColorOverlayModal(true);

coBlend.onchange=()=>{if(!colorOverlayDraft)return;const v=String(coBlend.value||'normal').toLowerCase();colorOverlayDraft.blend_mode=COLOR_OVERLAY_BLEND_MODES.includes(v)?v:'normal';applyLiveColorOverlayOnly()};

coOpacity.oninput=()=>{if(!colorOverlayDraft)return;const v=Math.max(0,Math.min(100,Math.round(+coOpacity.value)));colorOverlayDraft.opacity=v;coOpacityNum.value=v;applyLiveColorOverlayOnly()};
coOpacityNum.oninput=()=>{if(!colorOverlayDraft)return;const v=Number(coOpacityNum.value);if(Number.isFinite(v)&&v>=0&&v<=100){const c=Math.round(v);colorOverlayDraft.opacity=c;coOpacity.value=c;applyLiveColorOverlayOnly()}};
coOpacityNum.onchange=()=>{if(colorOverlayDraft)coOpacityNum.value=colorOverlayDraft.opacity};

coColor.oninput=()=>applyColorOverlayModalColor(coColor.value);

// === Photoshop Classic Floating Motion Blur Modal (Mount Once, 60fps) ===
const motionBlurModal=$('motionBlurModal'), motionBlurHeader=$('motionBlurHeader'), mbClose=$('mbClose'), mbCancel=$('mbCancel'), mbOk=$('mbOk');
const mbAngle=$('mbAngle'), mbAngleNum=$('mbAngleNum'), mbDistance=$('mbDistance'), mbDistanceNum=$('mbDistanceNum');

let motionBlurModalOpen=false, motionBlurDraft=null, motionBlurSnapshot=null, motionBlurBeforeStyle=null;
let motionBlurPos={x:0,y:0}, motionBlurWinDrag=null, motionBlurWinFrame=0;

function scheduleMotionBlurModalPos(){
 if(motionBlurWinFrame)return;
 motionBlurWinFrame=requestAnimationFrame(()=>{
  motionBlurWinFrame=0;
  if(!motionBlurModal||!motionBlurModalOpen)return;
  const w=motionBlurWinDrag?.width??motionBlurModal.offsetWidth, h=motionBlurWinDrag?.height??motionBlurModal.offsetHeight;
  const x=Math.max(8,Math.min(innerWidth-w-8,motionBlurPos.x));
  const y=Math.max(8,Math.min(innerHeight-h-8,motionBlurPos.y));
  motionBlurPos={x,y};
  motionBlurModal.style.transform='translate3d('+Math.round(x)+'px,'+Math.round(y)+'px,0)';
 });
}
function applyLiveMotionBlurDraft(){
 const b=bubble();
 if(!b||!motionBlurDraft)return;
 const targets=getSelectedBubbles();
 const list=targets.length>1?targets:[b];
 applyLiveMotionBlurOnly(motionBlurDraft,list);
 syncInspectorMotionBlurUi(motionBlurDraft,{skipActive:true});
}
function openMotionBlurModal(){
 const b=bubble();
 if(!b||maskEdit)return;
 if(!b.translation?.trim()){info('กรุณาใส่คำแปลไทยก่อนตั้งค่า Motion Blur');return}
 if(gradModalOpen)closeGradModal(false);
 if(strokeModalOpen)closeStrokeModal(false);
 if(outerGlowModalOpen)closeOuterGlowModal(false);
 if(colorOverlayModalOpen)closeColorOverlayModal(false);
 if(view!=='thai'){view='thai';compareOriginal=false;image();draw();bars()}
 const l=b.text_layer||(b.text_layer={});
 const targets=getSelectedBubbles();
 const list=targets.length>1?targets:[b];
 motionBlurBeforeStyle=list.length>1?captureGroupProps(list):captureStyle(b);
 motionBlurSnapshot=list.length>1?new Map(list.map(x=>[x.id,x.text_layer?.motion_blur?cloneMotionBlur(x.text_layer.motion_blur):null])):(l.motion_blur?cloneMotionBlur(l.motion_blur):null);
 motionBlurDraft=resolveMotionBlurForEnable(l.motion_blur);
 motionBlurModalOpen=true;
 mbAngle.value=String(motionBlurDraft.angle);
 mbAngleNum.value=String(motionBlurDraft.angle);
 mbDistance.value=String(motionBlurDraft.distance);
 mbDistanceNum.value=String(motionBlurDraft.distance);
 const rightRect=$('right').getBoundingClientRect();
 const trigRect=$('openMotionBlurBtn')?.getBoundingClientRect();
 const mw=motionBlurModal.offsetWidth||348, mh=motionBlurModal.offsetHeight||230;
 motionBlurPos={
  x:Math.max(8,rightRect.left-mw-14),
  y:Math.max(52,Math.min(innerHeight-mh-16,(trigRect?trigRect.top-90:90)))
 };
 motionBlurModal.inert=false;
 motionBlurModal.style.transform='translate3d('+Math.round(motionBlurPos.x)+'px,'+Math.round(motionBlurPos.y)+'px,0)';
 motionBlurModal.classList.add('visible');
 if($('motionBlur'))$('motionBlur').checked=true;
 applyLiveMotionBlurDraft();
}
function closeMotionBlurModal(commit){
 if(!motionBlurModalOpen)return;
 motionBlurModalOpen=false;
 motionBlurWinDrag=null;
 motionBlurModal.inert=true;
 motionBlurModal.classList.remove('visible');
 const b=bubble();
 if(!b){motionBlurDraft=null;motionBlurSnapshot=null;motionBlurBeforeStyle=null;return}
 const targets=getSelectedBubbles();
 const list=targets.length>1?targets:[b];
 const l=b.text_layer||(b.text_layer={});
 if(commit&&motionBlurDraft){
  const motion_blur=cloneMotionBlur({...motionBlurDraft,enabled:true});
  saveLastFxMotionBlur(motion_blur);
  if($('motionBlur'))$('motionBlur').checked=true;
  syncInspectorMotionBlurUi(motion_blur);
  if(list.length>1){
   const items=list.map(item=>{
    const il=item.text_layer||(item.text_layer={});
    const st={stroke:cloneStroke(il.stroke),gradient:cloneGradient(il.gradient),color_overlay:cloneColorOverlay(il.color_overlay),outer_glow:cloneOuterGlow(il.outer_glow),motion_blur:cloneMotionBlur(motion_blur)};
    Object.assign(il,st);
    return {id:item.id,style:st};
   });
   pushHistoryEntry(motionBlurBeforeStyle,captureGroupProps(list),'การปรับ Motion Blur ('+list.length+' กรอบ)');
   queueBatchEdit(items);run(flush);
   updateSidebarBubbleRows(list);applyLiveMotionBlurOnly(motion_blur,list);
  }else{
   const style={stroke:cloneStroke(l.stroke),gradient:cloneGradient(l.gradient),color_overlay:cloneColorOverlay(l.color_overlay),outer_glow:cloneOuterGlow(l.outer_glow),motion_blur};
   Object.assign(l,style);
   pushStyleHistory(motionBlurBeforeStyle,captureStyle(b),'การปรับ Motion Blur');
   queueEdit({style});run(flush);
   updateSidebarBubbleRow(b);applyLiveMotionBlurOnly(motion_blur,[b]);
  }
 }else{
  if(motionBlurSnapshot instanceof Map){
   for(const item of list){
    const il=item.text_layer||(item.text_layer={});
    const prevMb=motionBlurSnapshot.get(item.id);
    il.motion_blur=prevMb?cloneMotionBlur(prevMb):cloneMotionBlur(null);
    applyLiveMotionBlurOnly(il.motion_blur,[item]);
   }
   const primaryRestored=motionBlurSnapshot.get(b.id)?cloneMotionBlur(motionBlurSnapshot.get(b.id)):cloneMotionBlur(null);
   if($('motionBlur'))$('motionBlur').checked=!!primaryRestored.enabled;
   syncInspectorMotionBlurUi(primaryRestored);
  }else{
   const restored=motionBlurSnapshot?cloneMotionBlur(motionBlurSnapshot):cloneMotionBlur(null);
   l.motion_blur=restored;
   if($('motionBlur'))$('motionBlur').checked=!!restored.enabled;
   syncInspectorMotionBlurUi(restored);
   applyLiveMotionBlurOnly(restored,[b]);
  }
 }
 motionBlurDraft=null;motionBlurSnapshot=null;motionBlurBeforeStyle=null;
}

motionBlurHeader.onpointerdown=e=>{
 if(e.button!==0||e.target.closest('button')||!motionBlurModalOpen)return;
 const r=motionBlurModal.getBoundingClientRect();
 motionBlurWinDrag={id:e.pointerId,dx:e.clientX-r.left,dy:e.clientY-r.top,width:r.width,height:r.height};
 motionBlurPos={x:r.left,y:r.top};
 try{motionBlurHeader.setPointerCapture(e.pointerId)}catch{}
 e.preventDefault();
};
motionBlurHeader.onpointermove=e=>{
 if(!motionBlurWinDrag||motionBlurWinDrag.id!==e.pointerId)return;
 motionBlurPos={x:e.clientX-motionBlurWinDrag.dx,y:e.clientY-motionBlurWinDrag.dy};
 scheduleMotionBlurModalPos();
};
motionBlurHeader.onpointerup=motionBlurHeader.onlostpointercapture=()=>{motionBlurWinDrag=null};

mbClose.onclick=()=>closeMotionBlurModal(false);
mbCancel.onclick=()=>closeMotionBlurModal(false);
mbOk.onclick=()=>closeMotionBlurModal(true);

mbAngle.onpointerdown=()=>{sliderDragging=true};
mbAngle.onpointerup=mbAngle.onpointercancel=()=>{sliderDragging=false};
mbAngle.oninput=()=>{
 if(!motionBlurDraft)return;
 const v=normalizeMotionBlurAngle(+mbAngle.value);
 motionBlurDraft.angle=v;
 mbAngleNum.value=String(v);
 applyLiveMotionBlurDraft();
};
mbAngleNum.oninput=()=>{
 if(!motionBlurDraft)return;
 const v=Number(mbAngleNum.value);
 if(Number.isFinite(v)&&v>=-180&&v<=180){
  const c=normalizeMotionBlurAngle(v);
  motionBlurDraft.angle=c;
  mbAngle.value=String(c);
  applyLiveMotionBlurDraft();
 }
};
mbAngleNum.onchange=()=>{
 if(!motionBlurDraft)return;
 const v=Number(mbAngleNum.value);
 if(Number.isFinite(v)){
  const c=normalizeMotionBlurAngle(v);
  motionBlurDraft.angle=c;
  mbAngle.value=String(c);
 }
 mbAngleNum.value=String(motionBlurDraft.angle);
 applyLiveMotionBlurDraft();
};
mbDistance.onpointerdown=()=>{sliderDragging=true};
mbDistance.onpointerup=mbDistance.onpointercancel=()=>{sliderDragging=false};
mbDistance.oninput=()=>{
 if(!motionBlurDraft)return;
 const v=Math.max(1,Math.min(150,Math.round(+mbDistance.value)));
 motionBlurDraft.distance=v;
 mbDistanceNum.value=String(v);
 applyLiveMotionBlurDraft();
};
mbDistanceNum.oninput=()=>{
 if(!motionBlurDraft)return;
 const v=Number(mbDistanceNum.value);
 if(Number.isFinite(v)&&v>=1&&v<=150){
  const c=Math.round(v);
  motionBlurDraft.distance=c;
  mbDistance.value=String(c);
  applyLiveMotionBlurDraft();
 }
};
mbDistanceNum.onchange=()=>{
 if(!motionBlurDraft)return;
 const v=Number(mbDistanceNum.value);
 if(Number.isFinite(v)){
  const c=Math.max(1,Math.min(150,Math.round(v)));
  motionBlurDraft.distance=c;
  mbDistance.value=String(c);
 }
 mbDistanceNum.value=String(motionBlurDraft.distance);
 applyLiveMotionBlurDraft();
};

// === Custom In-App Eyedropper (Offscreen Canvas Pixel Sampler + 60fps Loupe + Alt-Hold) ===
const eyedropLoupe=$('eyedropLoupe'), edZoom=$('edZoom'), edSwatch=$('edSwatch'), edHex=$('edHex'), edTarget=$('edTarget');
const edZoomCtx=edZoom?edZoom.getContext('2d',{alpha:false}):null;
const artSamplerCache=new WeakMap();
let lastColorTarget='text', eyedropMode='off', eyedropTarget=null, altHeld=false, altPicked=false, altPickedTarget=null, altLastHex='';
let eyedropDrag=null, eyedropFrame=0, lastPointer=null;

function getVisibleArtImage(){
 const orig=$('artOrig');
 if(compareOriginal&&!maskEdit&&orig&&orig.classList.contains('visible')&&orig.complete&&orig.naturalWidth>0)return orig;
 const art=$('art');
 if(art&&art.complete&&art.naturalWidth>0)return art;
 return null;
}
function ensureSamplerCanvas(imgEl){
 if(!imgEl||!imgEl.complete||!imgEl.naturalWidth||!imgEl.naturalHeight)return null;
 const w=imgEl.naturalWidth, h=imgEl.naturalHeight;
 const patchEl=$('artPatches');
 const includePatches=(imgEl.id==='art'&&artPatchesActive&&patchEl&&!patchEl.hidden&&patchEl.width>1&&patchEl.height>1);
 const srcKey=(imgEl.currentSrc||imgEl.src||'')+'@'+w+'x'+h+(includePatches?('#p'+artPatchesVersion):'');
 let entry=artSamplerCache.get(imgEl);
 if(!entry){
  const canvas=document.createElement('canvas');
  const ctx=canvas.getContext('2d',{willReadFrequently:true});
  entry={srcKey:'',w:0,h:0,canvas,ctx};
  artSamplerCache.set(imgEl,entry);
 }
 if(entry.srcKey!==srcKey){
  const {cw,ch}=computePaintCanvasSize(w,h);
  entry.canvas.width=cw;
  entry.canvas.height=ch;
  entry.w=cw;entry.h=ch;
  entry.ctx.clearRect(0,0,cw,ch);
  entry.ctx.drawImage(imgEl,0,0,cw,ch);
  if(includePatches)entry.ctx.drawImage(patchEl,0,0,cw,ch);
  entry.srcKey=srcKey;
 }
 return entry;
}
function sampleCanvasAt(clientX,clientY,clampToEdge=false){
 const imgEl=getVisibleArtImage();
 if(!imgEl)return null;
 const rect=imgEl.getBoundingClientRect();
 if(rect.width<=0||rect.height<=0)return null;
 if(!clampToEdge&&(clientX<rect.left||clientX>rect.right||clientY<rect.top||clientY>rect.bottom))return null;
 const buf=ensureSamplerCanvas(imgEl);
 if(!buf)return null;
 const fx=Math.max(0,Math.min(buf.w-1,Math.floor(((clientX-rect.left)/rect.width)*buf.w)));
 const fy=Math.max(0,Math.min(buf.h-1,Math.floor(((clientY-rect.top)/rect.height)*buf.h)));
 const px=buf.ctx.getImageData(fx,fy,1,1).data;
 const rgbArr=[px[0],px[1],px[2]];
 return {rgb:rgbArr,hex:rgbToHexUpper(rgbArr),ix:fx,iy:fy,buf};
}
function isColorPickContext(){
 return brushMode||gradModalOpen||strokeModalOpen||colorOverlayModalOpen||outerGlowModalOpen||eyedropMode==='button'||hasActiveTextSelection();
}
function isEyedropperActive(){
 return !maskEdit&&!spaceHeld&&!busy&&!!page()&&(brushMode||!!bubble())&&(eyedropMode==='button'||(altHeld&&isColorPickContext()));
}
function canUseAltEyedropper(targetNode){
 if(busy||maskEdit||spaceHeld||!page()||(!brushMode&&!bubble())||$('dialog').open)return false;
 if(!isColorPickContext())return false;
 if(targetNode&&targetNode.closest&&targetNode.closest('textarea,input[type=text],input[type=search],input[type=url]')){
  if(!(hasActiveTextSelection()&&targetNode.id==='thai'))return false;
 }
 return true;
}
function activeEyedropTarget(){
 if(eyedropMode==='button'&&eyedropTarget){
  if(eyedropTarget==='text'&&hasActiveTextSelection())return 'text_span';
  return eyedropTarget;
 }
 if(brushMode)return 'brush';
 if(colorOverlayModalOpen)return 'color_overlay';
 if(outerGlowModalOpen)return 'outer_glow';
 if(strokeModalOpen)return 'stroke';
 if(gradModalOpen)return 'gradient';
 if(hasActiveTextSelection())return 'text_span';
 if(lastColorTarget==='color_overlay')return 'color_overlay';
 if(lastColorTarget==='outer_glow')return 'outer_glow';
 return lastColorTarget==='stroke'?'stroke':'text';
}
function eyedropTargetLabel(target){
 if(target==='brush')return 'ดูดสี → แปรง Brush';
 if(target==='gradient')return 'ดูดสี → Gradient Stop '+(gradSelectedIdx+1);
 if(target==='color_overlay')return 'ดูดสี → Color Overlay';
 if(target==='outer_glow')return 'ดูดสี → Outer Glow';
 if(target==='stroke')return 'ดูดสี → Stroke';
 if(target==='text_span')return 'ดูดสี → เฉพาะคำที่คลุมดำ';
 return 'ดูดสี → สีข้อความ';
}
function eyedropPickedNote(target,hex){
 if(target==='brush')return 'ดูดสีเข้าแปรง Brush → '+hex;
 if(target==='gradient')return 'ดูดสี Gradient Stop '+(gradSelectedIdx+1)+' → '+hex;
 if(target==='color_overlay')return 'ดูดสี Color Overlay → '+hex;
 if(target==='outer_glow')return 'ดูดสี Outer Glow → '+hex;
 if(target==='stroke')return 'ดูดสี Stroke → '+hex;
 if(target==='text_span')return 'เปลี่ยนสีเฉพาะคำ → '+hex;
 return 'ดูดสีข้อความ → '+hex;
}
function applyEyedropSample(target,hex,commit=false,flushNow=false){
 if(!hex)return;
 if(target==='brush'){
  setBrushColor(hex,true);
  return;
 }
 const b=bubble();
 if(!b)return;
 if(target==='text_span'){
  lastColorTarget='text';
  if(applyInlineSpanColor(b,hex,commit,flushNow))return;
 }
 if(target==='gradient'){
  if(gradModalOpen&&gradDraft)applyGradientStopColor(hex);
  return;
 }
 if(target==='color_overlay'){
  lastColorTarget='color_overlay';
  if(colorOverlayModalOpen&&colorOverlayDraft){
   applyColorOverlayModalColor(hex);
   return;
  }
  applyColorOverlayColor(b,hex,commit,flushNow);
  return;
 }
 if(target==='outer_glow'){
  lastColorTarget='outer_glow';
  if(outerGlowModalOpen&&outerGlowDraft){
   applyOuterGlowModalColor(hex);
   return;
  }
  applyOuterGlowColor(b,hex,commit,flushNow);
  return;
 }
 if(target==='stroke'){
  lastColorTarget='stroke';
  if(strokeModalOpen&&strokeDraft){
   applyStrokeModalColor(hex);
   return;
  }
  applyStrokeColor(b,hex,commit,flushNow);
  return;
 }
 lastColorTarget='text';
 applyTypographyColor(b,hex,commit,flushNow);
}
function syncEyedropperUi(){
 const active=isEyedropperActive();
 $('viewport')?.classList.toggle('eyedropper',active);
 document.querySelectorAll('.eyedrop-btn').forEach(b=>{
  const on=eyedropMode==='button'&&b.dataset.eyedrop===eyedropTarget;
  b.classList.toggle('active',on);
  b.setAttribute('aria-pressed',on?'true':'false');
 });
 if(!active&&eyedropLoupe)eyedropLoupe.hidden=true;
 if(brushMode)updateCursor();
}
function renderLoupeFrame(){
 eyedropFrame=0;
 if(!eyedropLoupe||!isEyedropperActive()||!lastPointer){
  if(eyedropLoupe)eyedropLoupe.hidden=true;
  return;
 }
 const {x:cx,y:cy}=lastPointer;
 if(!eyedropDrag){
  const under=document.elementFromPoint(cx,cy);
  if(!under||!$('viewport')?.contains(under)){eyedropLoupe.hidden=true;return}
 }
 const sample=sampleCanvasAt(cx,cy,!!eyedropDrag);
 if(!sample){eyedropLoupe.hidden=true;return}
 if(edZoomCtx){
  edZoomCtx.imageSmoothingEnabled=false;
  edZoomCtx.fillStyle='#0b0c10';
  edZoomCtx.fillRect(0,0,63,63);
  const half=4;
  const sx0=Math.max(0,sample.ix-half), sy0=Math.max(0,sample.iy-half);
  const sx1=Math.min(sample.buf.w,sample.ix+half+1), sy1=Math.min(sample.buf.h,sample.iy+half+1);
  const sw=sx1-sx0, sh=sy1-sy0;
  if(sw>0&&sh>0){
   edZoomCtx.drawImage(sample.buf.canvas,sx0,sy0,sw,sh,(sx0-(sample.ix-half))*7,(sy0-(sample.iy-half))*7,sw*7,sh*7);
  }
 }
 eyedropLoupe.style.setProperty('--ed-color',sample.hex);
 if(edSwatch)edSwatch.style.background=sample.hex;
 if(edHex)edHex.textContent=sample.hex;
 if(edTarget)edTarget.textContent=eyedropTargetLabel(activeEyedropTarget());
 const lw=eyedropLoupe.offsetWidth||144, lh=eyedropLoupe.offsetHeight||120;
 let lx=cx+22, ly=cy-lh+12;
 if(lx+lw>innerWidth-8)lx=cx-lw-22;
 if(ly<8)ly=cy+22;
 lx=Math.max(8,Math.min(innerWidth-lw-8,lx));
 ly=Math.max(8,Math.min(innerHeight-lh-8,ly));
 eyedropLoupe.style.transform='translate3d('+Math.round(lx)+'px,'+Math.round(ly)+'px,0)';
 eyedropLoupe.hidden=false;
}
function scheduleLoupeUpdate(){
 if(!eyedropFrame&&eyedropLoupe)eyedropFrame=requestAnimationFrame(renderLoupeFrame);
}
function toggleButtonEyedropper(target){
 if(busy||maskEdit||!page()||!bubble())return;
 if(target==='gradient'&&!gradModalOpen)return;
 exitGradDragPicker(false);
 if(target==='text'||target==='stroke'||target==='color_overlay'||target==='outer_glow')lastColorTarget=target;
 if(eyedropMode==='button'&&eyedropTarget===target){
  cancelEyedropper();
  return;
 }
 eyedropMode='button';
 eyedropTarget=target;
 eyedropDrag=null;
 syncEyedropperUi();
 scheduleLoupeUpdate();
 info(eyedropTargetLabel(target)+' — คลิกบนภาพเพื่อเลือกสี (คลิกขวาหรือ Esc เพื่อยกเลิก)');
}
function stopButtonEyedropper(){
 if(eyedropMode!=='button')return;
 eyedropMode='off';
 eyedropTarget=null;
 syncEyedropperUi();
}
function cancelEyedropper(){
 const wasActive=eyedropMode==='button'||!!eyedropDrag;
 eyedropMode='off';
 eyedropTarget=null;
 eyedropDrag=null;
 strokeEyedropBefore=null;
 strokeEyedropBase=null;
 glowEyedropBefore=null;
 glowEyedropBase=null;
 coEyedropBefore=null;
 coEyedropBase=null;
 spanColorBefore=null;
 syncEyedropperUi();
 if(wasActive&&!altHeld)info('');
}
function releaseAltEyedropper(){
 if(!altHeld&&!(eyedropDrag&&eyedropDrag.mode==='alt'))return;
 const wasDrag=eyedropDrag&&eyedropDrag.mode==='alt'?eyedropDrag:null;
 if(wasDrag)eyedropDrag=null;
 altHeld=false;
 const picked=altPicked, target=altPickedTarget||wasDrag?.target, hex=altLastHex||wasDrag?.lastHex;
 altPicked=false;altPickedTarget=null;altLastHex='';
 syncEyedropperUi();
 if(picked&&target&&hex){
  applyEyedropSample(target,hex,true,true);
  info(eyedropPickedNote(target,hex));
 }
}
$('art')?.addEventListener('load',()=>{if(isEyedropperActive())scheduleLoupeUpdate()});
$('artOrig')?.addEventListener('load',()=>{if(isEyedropperActive())scheduleLoupeUpdate()});

// === Gradient Overlay Extractor: ✨ Auto & 🪄 ลากดูด (Original ImageData + 60fps Drag Guide) ===
const SRGB_TO_LIN_LUT=new Float32Array(256);
for(let i=0;i<256;i++){const c=i/255;SRGB_TO_LIN_LUT[i]=c>0.04045?Math.pow((c+0.055)/1.055,2.4):c/12.92}
let _gradScratchCanvas=null, _gradScratchCtx=null;
function getGradScratchCanvas(w,h){
 if(!_gradScratchCanvas){
  _gradScratchCanvas=document.createElement('canvas');
  _gradScratchCtx=_gradScratchCanvas.getContext('2d',{willReadFrequently:true});
 }
 if(_gradScratchCanvas.width!==w||_gradScratchCanvas.height!==h){
  _gradScratchCanvas.width=w;_gradScratchCanvas.height=h;
 }
 return {canvas:_gradScratchCanvas,ctx:_gradScratchCtx};
}
function rgbToLabArr(r,g,b){
 const sr=SRGB_TO_LIN_LUT[Math.max(0,Math.min(255,Math.round(r)))];
 const sg=SRGB_TO_LIN_LUT[Math.max(0,Math.min(255,Math.round(g)))];
 const sb=SRGB_TO_LIN_LUT[Math.max(0,Math.min(255,Math.round(b)))];
 const x=(sr*0.4124564+sg*0.3575761+sb*0.1804375)/0.95047;
 const y=(sr*0.2126729+sg*0.7151522+sb*0.0721750);
 const z=(sr*0.0193339+sg*0.1191920+sb*0.9503041)/1.08883;
 const fx=x>0.008856?Math.cbrt(x):(7.787*x+16/116);
 const fy=y>0.008856?Math.cbrt(y):(7.787*y+16/116);
 const fz=z>0.008856?Math.cbrt(z):(7.787*z+16/116);
 return [116*fy-16,500*(fx-fy),200*(fy-fz)];
}
function deltaELab3(a,b){
 const d0=a[0]-b[0], d1=a[1]-b[1], d2=a[2]-b[2];
 return Math.sqrt(d0*d0+d1*d1+d2*d2);
}
function wrapPsAngle(deg){
 let a=Math.round(Number(deg)||0);
 while(a>180)a-=360;while(a<-180)a+=360;
 return a===-180?180:a;
}
function percentileSorted(sorted,p){
 if(!sorted.length)return 0;
 const idx=(sorted.length-1)*Math.max(0,Math.min(1,p));
 const lo=Math.floor(idx), hi=Math.ceil(idx);
 if(lo===hi)return sorted[lo];
 return sorted[lo]+(sorted[hi]-sorted[lo])*(idx-lo);
}
function medianTriplets(arr){
 if(!arr.length)return [255,255,255];
 const nLen=arr.length;
 const c0=new Float32Array(nLen), c1=new Float32Array(nLen), c2=new Float32Array(nLen);
 for(let i=0;i<nLen;i++){c0[i]=arr[i][0];c1[i]=arr[i][1];c2[i]=arr[i][2]}
 c0.sort();c1.sort();c2.sort();
 return [percentileSorted(c0,0.5),percentileSorted(c1,0.5),percentileSorted(c2,0.5)];
}
function medianRgbTriplets(arr){
 const m=medianTriplets(arr);
 return [Math.max(0,Math.min(255,Math.round(m[0]))),Math.max(0,Math.min(255,Math.round(m[1]))),Math.max(0,Math.min(255,Math.round(m[2])))];
}
function getDrawableImageSize(el){
 if(!el)return null;
 if(typeof HTMLImageElement!=='undefined'&&el instanceof HTMLImageElement){
  return (el.complete&&el.naturalWidth>0&&el.naturalHeight>0)?{w:el.naturalWidth,h:el.naturalHeight}:null;
 }
 if(el.naturalWidth>0&&el.naturalHeight>0&&(el.complete===undefined||el.complete)){
  return {w:el.naturalWidth,h:el.naturalHeight};
 }
 if(el.width>0&&el.height>0){
  return {w:el.width,h:el.height};
 }
 return null;
}
function getCachedCleanImageSource(){
 const p=page();
 if(!p||!key||!pageSupportsOriginalRestore(p))return null;
 const cleanKey=key+':'+n+':'+revision+':clean';
 const hit=bitmapCache.get(cleanKey);
 if(hit?.bitmap&&getDrawableImageSize(hit.bitmap))return hit.bitmap;
 const artEl=$('art');
 if(lastArtCacheKey===cleanKey&&getDrawableImageSize(artEl))return artEl;
 return null;
}
async function ensureCleanImageSource(){
 const p=page();
 if(!p||!key||!pageSupportsOriginalRestore(p))return null;
 const cached=getCachedCleanImageSource();
 if(cached)return cached;
 const cleanKey=key+':'+n+':'+revision+':clean';
 const cleanUrl='/api/'+key+'/image/'+n+'?v='+revision+'&view=clean';
 try{
  const entry=await fetchCachedMedia(cleanKey,cleanUrl,true);
  if(entry?.bitmap&&getDrawableImageSize(entry.bitmap))return entry.bitmap;
 }catch{}
 return getCachedCleanImageSource();
}
function trimmedMeanVec3(arr,trim=0.20){
 const nLen=arr.length;
 if(!nLen)return [255,255,255];
 const c0=new Float32Array(nLen), c1=new Float32Array(nLen), c2=new Float32Array(nLen);
 for(let i=0;i<nLen;i++){c0[i]=arr[i][0];c1[i]=arr[i][1];c2[i]=arr[i][2]}
 c0.sort();c1.sort();c2.sort();
 if(nLen<5)return [percentileSorted(c0,0.5),percentileSorted(c1,0.5),percentileSorted(c2,0.5)];
 const k=Math.floor(nLen*trim);
 if(k<=0||2*k>=nLen)return [percentileSorted(c0,0.5),percentileSorted(c1,0.5),percentileSorted(c2,0.5)];
 let s0=0, s1=0, s2=0;
 const cnt=nLen-2*k;
 for(let i=k;i<nLen-k;i++){s0+=c0[i];s1+=c1[i];s2+=c2[i]}
 return [s0/cnt,s1/cnt,s2/cnt];
}
function trimmedMeanRgb3(arr,trim=0.20){
 const m=trimmedMeanVec3(arr,trim);
 return [Math.max(0,Math.min(255,Math.round(m[0]))),Math.max(0,Math.min(255,Math.round(m[1]))),Math.max(0,Math.min(255,Math.round(m[2])))];
}
function edt1dGrad(f,nLen,d,v,z){
 let k=0;
 v[0]=0;
 z[0]=-1e20;
 z[1]=1e20;
 for(let q=1;q<nLen;q++){
  let s=((f[q]+q*q)-(f[v[k]]+v[k]*v[k]))/(2*q-2*v[k]);
  while(s<=z[k]){
   k--;
   s=((f[q]+q*q)-(f[v[k]]+v[k]*v[k]))/(2*q-2*v[k]);
  }
  k++;
  v[k]=q;
  z[k]=s;
  z[k+1]=1e20;
 }
 k=0;
 for(let q=0;q<nLen;q++){
  while(z[k+1]<q)k++;
  const dq=q-v[k];
  d[q]=dq*dq+f[v[k]];
 }
}
function computeEdt2d(mask,w,h){
 const total=w*h;
 const dist=new Float32Array(total);
 let hasZero=false, hasOne=false;
 for(let i=0;i<total;i++){
  if(mask[i])hasOne=true;
  else hasZero=true;
 }
 if(!hasOne)return dist;
 if(!hasZero){dist.fill(1e6);return dist}
 const INF=1e12;
 const tmp=new Float32Array(total);
 const maxDim=Math.max(w,h);
 const f=new Float32Array(maxDim), d=new Float32Array(maxDim);
 const v=new Int32Array(maxDim), z=new Float32Array(maxDim+1);
 for(let x=0;x<w;x++){
  for(let y=0;y<h;y++)f[y]=mask[y*w+x]?INF:0;
  edt1dGrad(f,h,d,v,z);
  for(let y=0;y<h;y++)tmp[y*w+x]=d[y];
 }
 for(let y=0;y<h;y++){
  const rowOff=y*w;
  for(let x=0;x<w;x++)f[x]=tmp[rowOff+x];
  edt1dGrad(f,w,d,v,z);
  for(let x=0;x<w;x++)dist[rowOff+x]=Math.sqrt(Math.max(0,d[x]));
 }
 return dist;
}
function computeLabGrad2d(labL,labA,labB,w,h){
 const grad=new Float32Array(w*h);
 for(let y=0;y<h;y++){
  const row=y*w;
  const ym=y>0?(y-1)*w:row, yp=y<h-1?(y+1)*w:row;
  for(let x=0;x<w;x++){
   const i=row+x;
   let gx=0, gy=0, maxStep=0;
   if(x>0&&x<w-1){
    const dL=labL[i+1]-labL[i-1], dA=labA[i+1]-labA[i-1], dB=labB[i+1]-labB[i-1];
    gx=0.5*Math.sqrt(dL*dL+dA*dA+dB*dB);
   }
   if(y>0&&y<h-1){
    const dL=labL[yp+x]-labL[ym+x], dA=labA[yp+x]-labA[ym+x], dB=labB[yp+x]-labB[ym+x];
    gy=0.5*Math.sqrt(dL*dL+dA*dA+dB*dB);
   }
   if(x<w-1){
    const dL=labL[i+1]-labL[i], dA=labA[i+1]-labA[i], dB=labB[i+1]-labB[i];
    const s=0.55*Math.sqrt(dL*dL+dA*dA+dB*dB);
    if(s>maxStep)maxStep=s;
   }
   if(x>0){
    const dL=labL[i]-labL[i-1], dA=labA[i]-labA[i-1], dB=labB[i]-labB[i-1];
    const s=0.55*Math.sqrt(dL*dL+dA*dA+dB*dB);
    if(s>maxStep)maxStep=s;
   }
   if(y<h-1){
    const dL=labL[yp+x]-labL[i], dA=labA[yp+x]-labA[i], dB=labB[yp+x]-labB[i];
    const s=0.55*Math.sqrt(dL*dL+dA*dA+dB*dB);
    if(s>maxStep)maxStep=s;
   }
   if(y>0){
    const dL=labL[i]-labL[ym+x], dA=labA[i]-labA[ym+x], dB=labB[i]-labB[ym+x];
    const s=0.55*Math.sqrt(dL*dL+dA*dA+dB*dB);
    if(s>maxStep)maxStep=s;
   }
   grad[i]=Math.max(Math.hypot(gx,gy),maxStep);
  }
 }
 return grad;
}
function extractBgClustersLab(labs,maxK=6,minShare=0.04){
 const total=labs.length;
 if(!total)return [];
 const bins=new Map();
 for(let i=0;i<total;i++){
  const p=labs[i];
  const bk=Math.round(p[0]/10)+','+Math.round(p[1]/10)+','+Math.round(p[2]/10);
  const e=bins.get(bk);
  if(e){e.count++;e.s0+=p[0];e.s1+=p[1];e.s2+=p[2]}
  else bins.set(bk,{count:1,s0:p[0],s1:p[1],s2:p[2]});
 }
 const ranked=[...bins.values()].sort((a,b)=>b.count-a.count).slice(0,32);
 const clusters=[];
 for(const e of ranked){
  const cent=[e.s0/e.count,e.s1/e.count,e.s2/e.count];
  let merged=false;
  for(const cl of clusters){
   if(deltaELab3(cent,cl.lab)<14.0){
    const nc=cl.count+e.count;
    cl.lab=[
     (cl.lab[0]*cl.count+cent[0]*e.count)/nc,
     (cl.lab[1]*cl.count+cent[1]*e.count)/nc,
     (cl.lab[2]*cl.count+cent[2]*e.count)/nc
    ];
    cl.count=nc;
    merged=true;
    break;
   }
  }
  if(!merged&&clusters.length<maxK*2)clusters.push({count:e.count,lab:cent});
 }
 clusters.sort((a,b)=>b.count-a.count);
 const kept=[];
 for(let idx=0;idx<clusters.length;idx++){
  const cl=clusters[idx];
  const share=cl.count/total;
  if(idx>0&&share<minShare)continue;
  const near=[];
  for(let i=0;i<total;i++)if(deltaELab3(labs[i],cl.lab)<22.0)near.push(labs[i]);
  let med=cl.lab, mad=0;
  if(near.length){
   med=medianTriplets(near);
   const ds=new Float32Array(near.length);
   for(let i=0;i<near.length;i++)ds[i]=deltaELab3(near[i],med);
   ds.sort();
   mad=percentileSorted(ds,0.5);
  }
  const thresh=Math.max(16.0,Math.min(28.0,16.0+1.4*mad));
  kept.push({lab:med,thresh,share});
  if(kept.length>=maxK)break;
 }
 return kept;
}
function isolateCoreFill2d(labL,labA,labB,lum,sat,fgMask,gradMag,w,h,opts={}){
 const total=w*h;
 const minCore=opts.minCore??16;
 const centerRow=opts.centerRow??-1;
 const minCenter=opts.minCenter??5;
 const diffDe=opts.diffDe||null;
 const countMask=m=>{
  let c=0, cr=0;
  const rStart=centerRow>=0?centerRow*w:-1, rEnd=centerRow>=0?(centerRow+1)*w:-1;
  for(let i=0;i<total;i++){
   if(m[i]){c++;if(i>=rStart&&i<rEnd)cr++}
  }
  return {c,cr,ok:c>=minCore&&(centerRow<0||cr>=minCenter)};
 };
 const mask=Uint8Array.from(fgMask);
 let info0=countMask(mask);
 if(!info0.ok)return {mask,count:info0.c,hadStroke:false};
 if(info0.c===total){
  const sm=new Uint8Array(total);
  for(let i=0;i<total;i++)if(gradMag[i]<=16.0)sm[i]=1;
  const smInfo=countMask(sm);
  return smInfo.ok?{mask:sm,count:smInfo.c,hadStroke:false}:{mask,count:info0.c,hadStroke:false};
 }
 let dist=computeEdt2d(mask,w,h);
 // Peel faint outer glow fringe on Diff Mask so stroke edges are crisp
 if(diffDe){
  const dVals=new Float32Array(info0.c);
  let k=0;
  for(let i=0;i<total;i++)if(mask[i])dVals[k++]=diffDe[i];
  dVals.sort();
  const p75=percentileSorted(dVals,0.75);
  if(p75>=35.0){
   const cut=Math.min(28.0,0.35*p75);
   const peeled=new Uint8Array(total);
   let pCnt=0;
   for(let i=0;i<total;i++){
    if(mask[i]&&!(dist[i]<=2.5&&diffDe[i]<cut)){peeled[i]=1;pCnt++}
   }
   const pInfo=countMask(peeled);
   if(pInfo.ok&&pCnt<info0.c){
    mask.set(peeled);
    info0=pInfo;
    dist=computeEdt2d(mask,w,h);
   }
  }
 }
 const fgCount=info0.c;
 let maxDist=0;
 for(let i=0;i<total;i++)if(mask[i]&&dist[i]>maxDist)maxDist=dist[i];
 const maxS=Math.min(14,Math.floor(maxDist*0.55));
 let bestScore=0.40, bestS=0, bestRingLab=null;
 const rStart=centerRow>=0?centerRow*w:-1, rEnd=centerRow>=0?(centerRow+1)*w:-1;
 for(let s=1;s<=maxS;s++){
  const thr=s+0.5;
  let inCnt=0, inCenter=0, ringCnt=0, evalCnt=0;
  for(let i=0;i<total;i++){
   if(!mask[i])continue;
   if(dist[i]>thr){inCnt++;if(i>=rStart&&i<rEnd)inCenter++}
   else{ringCnt++;if(s<2||dist[i]>1.0)evalCnt++}
  }
  if(inCnt<Math.max(minCore,Math.floor(0.08*fgCount))||ringCnt<12)break;
  if(centerRow>=0&&inCenter<minCenter)break;
  const useEval=evalCnt>=8;
  const rLabs=[], iLabs=[];
  for(let i=0;i<total;i++){
   if(!mask[i])continue;
   if(dist[i]>thr)iLabs.push([labL[i],labA[i],labB[i]]);
   else if(!useEval||s<2||dist[i]>1.0)rLabs.push([labL[i],labA[i],labB[i]]);
  }
  const ringLab=medianTriplets(rLabs);
  const inLab=medianTriplets(iLabs);
  if(deltaELab3(ringLab,inLab)<=18.0)continue;
  let rSame=0, iSame=0;
  for(let i=0;i<total;i++){
   if(!mask[i])continue;
   const d0=labL[i]-ringLab[0], d1=labA[i]-ringLab[1], d2=labB[i]-ringLab[2];
   const isSame=(d0*d0+d1*d1+d2*d2)<196.0;
   if(dist[i]>thr){if(isSame)iSame++}
   else if(!useEval||s<2||dist[i]>1.0){if(isSame)rSame++}
  }
  const coverage=rSame/Math.max(1,rLabs.length);
  const inLeak=iSame/Math.max(1,inCnt);
  const score=coverage-inLeak;
  if(coverage>=0.55&&score>bestScore){
   bestScore=score;bestS=s;bestRingLab=ringLab;
  }
 }
 let core=Uint8Array.from(mask);
 let coreInfo=info0;
 if(bestS>0){
  for(const rTry of [bestS+1.5,bestS+0.8,bestS+0.3]){
   const cand=new Uint8Array(total);
   for(let i=0;i<total;i++)if(mask[i]&&dist[i]>rTry)cand[i]=1;
   const ci=countMask(cand);
   if(ci.ok){core=cand;coreInfo=ci;break}
  }
  if(bestRingLab){
   const cl=new Uint8Array(total);
   const nearLim=bestS+3.5;
   for(let i=0;i<total;i++){
    if(!core[i])continue;
    if(dist[i]<=nearLim){
     const d0=labL[i]-bestRingLab[0], d1=labA[i]-bestRingLab[1], d2=labB[i]-bestRingLab[2];
     if(d0*d0+d1*d1+d2*d2<225.0)continue;
    }
    cl[i]=1;
   }
   const ci=countMask(cl);
   if(ci.ok){core=cl;coreInfo=ci}
  }
 }else{
  const baseR=centerRow<0?Math.max(1.5,Math.min(3.0,maxDist*0.20)):1.5;
  for(const rTry of [baseR,1.5,1.0,maxDist*0.45]){
   if(rTry<=0)continue;
   const cand=new Uint8Array(total);
   for(let i=0;i<total;i++)if(mask[i]&&dist[i]>rTry)cand[i]=1;
   const ci=countMask(cand);
   if(ci.ok){core=cand;coreInfo=ci;break}
  }
 }
 // Remove high local color-gradient / edge-transition pixels
 const gVals=new Float32Array(coreInfo.c);
 let gk=0;
 for(let i=0;i<total;i++)if(core[i])gVals[gk++]=gradMag[i];
 gVals.sort();
 const medG=percentileSorted(gVals,0.5);
 const gThresh=Math.max(12.0,Math.min(22.0,medG*3.0+6.0));
 const smCore=new Uint8Array(total);
 for(let i=0;i<total;i++)if(core[i]&&gradMag[i]<=gThresh)smCore[i]=1;
 const smInfo=countMask(smCore);
 if(smInfo.ok){core=smCore;coreInfo=smInfo}
 // Guard against residual thin dark/white outline fragments strictly on outer shell
 if(coreInfo.c>=8){
  const cDists=new Float32Array(coreInfo.c);
  let dk=0, minD=1e9;
  for(let i=0;i<total;i++){if(core[i]){cDists[dk++]=dist[i];if(dist[i]<minD)minD=dist[i]}}
  cDists.sort();
  const medD=percentileSorted(cDists,0.5);
  const dLums=[], dSats=[];
  for(let i=0;i<total;i++)if(core[i]&&dist[i]>=medD){dLums.push(lum[i]);dSats.push(sat[i])}
  if(dLums.length>=8){
   const dlArr=Float32Array.from(dLums).sort(), dsArr=Float32Array.from(dSats).sort();
   const deepLum=percentileSorted(dlArr,0.5), deepSat=percentileSorted(dsArr,0.5);
   const shellLim=minD+2.5;
   if(deepLum>70.0){
    const cd=new Uint8Array(total);
    for(let i=0;i<total;i++)if(core[i]&&!(dist[i]<=shellLim&&lum[i]<38.0&&sat[i]<0.25))cd[i]=1;
    const ci=countMask(cd);
    if(ci.ok){core=cd;coreInfo=ci}
   }
   if(deepLum<215.0&&deepSat>0.18){
    const cw2=new Uint8Array(total);
    for(let i=0;i<total;i++)if(core[i]&&!(dist[i]<=shellLim&&lum[i]>232.0&&sat[i]<0.14))cw2[i]=1;
    const ci=countMask(cw2);
    if(ci.ok){core=cw2;coreInfo=ci}
   }
  }
 }
 return {mask:core,count:coreInfo.c,hadStroke:bestS>0};
}
function sampleTrimmedStops(uArr,rgbArr,minBand=2){
 const nLen=uArr.length;
 if(!nLen)return [[255,255,255],[255,255,255],[255,255,255]];
 const ord=Array.from({length:nLen},(_,i)=>i).sort((a,b)=>uArr[a]-uArr[b]);
 const uS=new Float32Array(nLen);
 const rgbS=new Array(nLen);
 for(let i=0;i<nLen;i++){uS[i]=uArr[ord[i]];rgbS[i]=rgbArr[ord[i]]}
 const pickBand=(lo,hi,expLo,expHi,side)=>{
  const b1=[];
  for(let i=0;i<nLen;i++)if(uS[i]>=lo&&uS[i]<=hi)b1.push(i);
  if(b1.length>=minBand)return b1;
  const b2=[];
  for(let i=0;i<nLen;i++)if(uS[i]>=expLo&&uS[i]<=expHi)b2.push(i);
  if(b2.length>=minBand)return b2;
  if(nLen>=8){
   const skip=Math.max(1,Math.round(nLen*0.06));
   const k=Math.max(minBand,Math.round(nLen*0.08));
   const out=[];
   if(side==='start'){for(let i=skip;i<Math.min(nLen,skip+k);i++)out.push(i)}
   else{for(let i=Math.max(0,nLen-skip-k);i<Math.max(1,nLen-skip);i++)out.push(i)}
   return out;
  }
  if(nLen>=4){
   const out=[];
   if(side==='start'){for(let i=1;i<Math.max(2,Math.floor(nLen/3));i++)out.push(i)}
   else{for(let i=Math.min(nLen-2,nLen-Math.max(2,Math.floor(nLen/3)));i<nLen-1;i++)out.push(i)}
   return out;
  }
  return [side==='start'?0:nLen-1];
 };
 const medU=idxs=>{
  const a=new Float32Array(idxs.length);
  for(let i=0;i<idxs.length;i++)a[i]=uS[idxs[i]];
  a.sort();
  return percentileSorted(a,0.5);
 };
 const idx0=pickBand(0.07,0.13,0.05,0.16,'start');
 const idx100=pickBand(0.87,0.93,0.84,0.95,'end');
 const cLo=trimmedMeanVec3(idx0.map(i=>rgbS[i]));
 const tLo=medU(idx0);
 const cHi=trimmedMeanVec3(idx100.map(i=>rgbS[i]));
 const tHi=medU(idx100);
 const m50=[];
 for(let i=0;i<nLen;i++)if(uS[i]>=0.44&&uS[i]<=0.56)m50.push(i);
 let cMid, tMid;
 if(m50.length>=minBand){
  cMid=trimmedMeanVec3(m50.map(i=>rgbS[i]));
  tMid=medU(m50);
 }else{
  const below=[], above=[];
  for(let i=0;i<nLen;i++){if(uS[i]<0.50)below.push(i);else if(uS[i]>0.50)above.push(i)}
  if(below.length&&above.length){
   const bIdx=below.slice(-Math.min(3,below.length));
   const aIdx=above.slice(0,Math.min(3,above.length));
   const uL=medU(bIdx), cL=trimmedMeanVec3(bIdx.map(i=>rgbS[i]));
   const uR=medU(aIdx), cR=trimmedMeanVec3(aIdx.map(i=>rgbS[i]));
   const wM=Math.max(0,Math.min(1,(0.50-uL)/Math.max(1e-5,uR-uL)));
   cMid=[cL[0]+wM*(cR[0]-cL[0]),cL[1]+wM*(cR[1]-cL[1]),cL[2]+wM*(cR[2]-cL[2])];
   tMid=0.50;
  }else{
   const kMid=Math.max(1,Math.round(nLen*0.14));
   const m0=Math.max(0,Math.floor((nLen-kMid)/2));
   const idxs=[];
   for(let i=m0;i<Math.min(nLen,m0+kMid);i++)idxs.push(i);
   cMid=trimmedMeanVec3(idxs.map(i=>rgbS[i]));
   tMid=medU(idxs);
  }
 }
 const c0=[cLo[0],cLo[1],cLo[2]];
 if(tLo>=0.03&&tLo<=0.18&&(tMid-tLo)>=0.22){
  const sMid=[0,1,2].map(c=>(cMid[c]-cLo[c])/(tMid-tLo));
  const mq1=[];
  for(let i=0;i<nLen;i++)if(uS[i]>=0.20&&uS[i]<=0.34)mq1.push(i);
  if(mq1.length>=minBand){
   const tQ1=medU(mq1);
   if(tQ1-tLo>=0.07){
    const cQ1=trimmedMeanVec3(mq1.map(i=>rgbS[i]));
    for(let ch=0;ch<3;ch++){
     const sQ1=(cQ1[ch]-cLo[ch])/(tQ1-tLo);
     if(sQ1*sMid[ch]>0){
      const sCh=Math.sign(sMid[ch])*Math.min(Math.abs(sQ1),Math.abs(sMid[ch]));
      c0[ch]=cLo[ch]-tLo*sCh;
     }
    }
   }
  }else{
   for(let ch=0;ch<3;ch++)c0[ch]=cLo[ch]-0.55*tLo*sMid[ch];
  }
 }
 const c100=[cHi[0],cHi[1],cHi[2]];
 if(tHi>=0.82&&tHi<=0.97&&(tHi-tMid)>=0.22){
  const sMid=[0,1,2].map(c=>(cHi[c]-cMid[c])/(tHi-tMid));
  const mq3=[];
  for(let i=0;i<nLen;i++)if(uS[i]>=0.66&&uS[i]<=0.80)mq3.push(i);
  if(mq3.length>=minBand){
   const tQ3=medU(mq3);
   if(tHi-tQ3>=0.07){
    const cQ3=trimmedMeanVec3(mq3.map(i=>rgbS[i]));
    for(let ch=0;ch<3;ch++){
     const sQ3=(cHi[ch]-cQ3[ch])/(tHi-tQ3);
     if(sQ3*sMid[ch]>0){
      const sCh=Math.sign(sMid[ch])*Math.min(Math.abs(sQ3),Math.abs(sMid[ch]));
      c100[ch]=cHi[ch]+(1-tHi)*sCh;
     }
    }
   }
  }else{
   for(let ch=0;ch<3;ch++)c100[ch]=cHi[ch]+0.55*(1-tHi)*sMid[ch];
  }
 }
 const clampRgb=v=>[Math.max(0,Math.min(255,Math.round(v[0]))),Math.max(0,Math.min(255,Math.round(v[1]))),Math.max(0,Math.min(255,Math.round(v[2])))];
 return [clampRgb(c0),clampRgb(cMid),clampRgb(c100)];
}
function extractAutoGradientFromImage(origEl,box,maxDim=320,cleanEl=null){
 const origDims=getDrawableImageSize(origEl);
 if(!origDims||!box||box.length<4)return {found:false,reason:'invalid_input'};
 const iw=origDims.w, ih=origDims.h;
 let x0=Math.round(Number(box[0])||0), y0=Math.round(Number(box[1])||0);
 let x1=Math.round(Number(box[2])||0), y1=Math.round(Number(box[3])||0);
 if(x0>x1)[x0,x1]=[x1,x0];
 if(y0>y1)[y0,y1]=[y1,y0];
 x0=Math.max(0,Math.min(iw,x0));y0=Math.max(0,Math.min(ih,y0));
 x1=Math.max(0,Math.min(iw,x1));y1=Math.max(0,Math.min(ih,y1));
 const sw=x1-x0, sh=y1-y0;
 if(sw<6||sh<6)return {found:false,reason:'box_too_small'};
 let cw=sw, ch=sh;
 if(maxDim&&Math.max(sw,sh)>maxDim){
  const sc=maxDim/Math.max(sw,sh);
  cw=Math.max(6,Math.round(sw*sc));ch=Math.max(6,Math.round(sh*sc));
 }
 const {ctx}=getGradScratchCanvas(cw,ch);
 ctx.clearRect(0,0,cw,ch);
 ctx.drawImage(origEl,x0,y0,sw,sh,0,0,cw,ch);
 const data=ctx.getImageData(0,0,cw,ch).data;
 const total=cw*ch;
 const labL=new Float32Array(total), labA=new Float32Array(total), labB=new Float32Array(total);
 const lum=new Float32Array(total), sat=new Float32Array(total);
 for(let i=0;i<total;i++){
  const o=i*4;
  const r=data[o], g=data[o+1], b=data[o+2];
  const lb=rgbToLabArr(r,g,b);
  labL[i]=lb[0];labA[i]=lb[1];labB[i]=lb[2];
  lum[i]=0.2126*r+0.7152*g+0.0722*b;
  const mx=Math.max(r,g,b), mn=Math.min(r,g,b);
  sat[i]=mx>0?(mx-mn)/mx:0;
 }
 const gradMag=computeLabGrad2d(labL,labA,labB,cw,ch);
 // 1) Primary Filter: Diff Mask |Original - Clean| strictly inside bubble.box
 let fgMask=null, fgCount=0, diffDe=null, usedDiffMask=false;
 const cleanDims=(cleanEl&&cleanEl!==origEl)?getDrawableImageSize(cleanEl):null;
 if(cleanDims){
  try{
   const sx=cleanDims.w/iw, sy=cleanDims.h/ih;
   ctx.clearRect(0,0,cw,ch);
   ctx.drawImage(cleanEl,x0*sx,y0*sy,sw*sx,sh*sy,0,0,cw,ch);
   const cData=ctx.getImageData(0,0,cw,ch).data;
   const dMask=new Uint8Array(total);
   const dDe=new Float32Array(total);
   let dCnt=0;
   for(let i=0;i<total;i++){
    const o=i*4;
    const cr=cData[o], cg=cData[o+1], cb=cData[o+2];
    const clb=rgbToLabArr(cr,cg,cb);
    const d0=labL[i]-clb[0], d1=labA[i]-clb[1], d2=labB[i]-clb[2];
    const de=Math.sqrt(d0*d0+d1*d1+d2*d2);
    dDe[i]=de;
    const dr=data[o]-cr, dg=data[o+1]-cg, db=data[o+2]-cb;
    const drgb=Math.sqrt(dr*dr+dg*dg+db*db);
    if(de>12.0||drgb>28.0){dMask[i]=1;dCnt++}
   }
   if(dCnt>=24&&dCnt<=Math.floor(0.92*total)){
    fgMask=dMask;fgCount=dCnt;diffDe=dDe;usedDiffMask=true;
   }
  }catch{}
 }
 // 2) Fallback Filter: saturation-agnostic multi-bin / top-K border background removal
 if(!fgMask){
  const bw=Math.min(cw,ch)>=24?3:(Math.min(cw,ch)>=12?2:1);
  const borderLabs=[];
  for(let y=0;y<ch;y++){
   for(let x=0;x<cw;x++){
    if(y<bw||y>=ch-bw||x<bw||x>=cw-bw){
     const idx=y*cw+x;
     borderLabs.push([labL[idx],labA[idx],labB[idx]]);
    }
   }
  }
  const clusters=extractBgClustersLab(borderLabs,6,0.04);
  fgMask=new Uint8Array(total);
  fgCount=0;
  for(let i=0;i<total;i++){
   let isBg=false;
   for(let j=0;j<clusters.length;j++){
    const cl=clusters[j];
    const d0=labL[i]-cl.lab[0], d1=labA[i]-cl.lab[1], d2=labB[i]-cl.lab[2];
    if(d0*d0+d1*d1+d2*d2<=cl.thresh*cl.thresh){isBg=true;break}
   }
   if(!isBg){fgMask[i]=1;fgCount++}
  }
  if(fgCount<16&&clusters.length){
   const cl=clusters[0];
   fgMask.fill(0);fgCount=0;
   for(let i=0;i<total;i++){
    const d0=labL[i]-cl.lab[0], d1=labA[i]-cl.lab[1], d2=labB[i]-cl.lab[2];
    if(d0*d0+d1*d1+d2*d2>cl.thresh*cl.thresh){fgMask[i]=1;fgCount++}
   }
  }
 }
 if(fgCount<16)return {found:false,reason:'no_foreground'};
 // 3) Core Fill Isolation: Distance Transform + Uniform Stroke Ring Stripping + Edge Jump Filter
 const iso=isolateCoreFill2d(labL,labA,labB,lum,sat,fgMask,gradMag,cw,ch,{
  diffDe:usedDiffMask?diffDe:null,
  minCore:16
 });
 const coreMask=iso.mask, coreCount=iso.count;
 if(coreCount<16)return {found:false,reason:'insufficient_pixels'};
 const xs=new Float32Array(coreCount), ys=new Float32Array(coreCount);
 const cLabL=new Float32Array(coreCount), cLabA=new Float32Array(coreCount), cLabB=new Float32Array(coreCount);
 let k=0, sumX=0, sumY=0, minX=cw, maxX=0, minY=ch, maxY=0;
 const coreLabList=[], coreRgbList=[];
 for(let y=0;y<ch;y++){
  for(let x=0;x<cw;x++){
   const idx=y*cw+x;
   if(!coreMask[idx])continue;
   xs[k]=x;ys[k]=y;sumX+=x;sumY+=y;
   if(x<minX)minX=x;if(x>maxX)maxX=x;if(y<minY)minY=y;if(y>maxY)maxY=y;
   cLabL[k]=labL[idx];cLabA[k]=labA[idx];cLabB[k]=labB[idx];
   const o=idx*4;
   coreLabList.push([labL[idx],labA[idx],labB[idx]]);
   coreRgbList.push([data[o],data[o+1],data[o+2]]);
   k++;
  }
 }
 const medLab=medianTriplets(coreLabList);
 const medRgb=trimmedMeanRgb3(coreRgbList);
 const des=new Float32Array(coreCount);
 for(let i=0;i<coreCount;i++){
  const d0=cLabL[i]-medLab[0], d1=cLabA[i]-medLab[1], d2=cLabB[i]-medLab[2];
  des[i]=Math.sqrt(d0*d0+d1*d1+d2*d2);
 }
 des.sort();
 const p90De=percentileSorted(des,0.9);
 if(p90De<9.0)return {found:false,isSolid:true,solidColor:medRgb,deltaE:Math.round(p90De*100)/100,usedDiffMask};
 // 4) 2D Linear Regression + 4 canonical axes evaluated on trimmed bands
 const meanX=sumX/coreCount, meanY=sumY/coreCount;
 const scaleXY=Math.max(1,maxX-minX,maxY-minY);
 let meanL=0, meanA=0, meanB=0;
 for(let i=0;i<coreCount;i++){meanL+=cLabL[i];meanA+=cLabA[i];meanB+=cLabB[i]}
 meanL/=coreCount;meanA/=coreCount;meanB/=coreCount;
 let sxx=0, sxy=0, syy=0;
 const sxc=[0,0,0], syc=[0,0,0];
 for(let i=0;i<coreCount;i++){
  const nx=(xs[i]-meanX)/scaleXY, ny=(ys[i]-meanY)/scaleXY;
  sxx+=nx*nx;sxy+=nx*ny;syy+=ny*ny;
  const dL=cLabL[i]-meanL, dA=cLabA[i]-meanA, dB=cLabB[i]-meanB;
  sxc[0]+=nx*dL;sxc[1]+=nx*dA;sxc[2]+=nx*dB;
  syc[0]+=ny*dL;syc[1]+=ny*dA;syc[2]+=ny*dB;
 }
 const det=sxx*syy-sxy*sxy;
 const candidates=[];
 if(det>1e-6){
  const gx=[0,1,2].map(c=>(syy*sxc[c]-sxy*syc[c])/det);
  const gy=[0,1,2].map(c=>(-sxy*sxc[c]+sxx*syc[c])/det);
  const m00=gx[0]*gx[0]+gx[1]*gx[1]+gx[2]*gx[2];
  const m01=gx[0]*gy[0]+gx[1]*gy[1]+gx[2]*gy[2];
  const m11=gy[0]*gy[0]+gy[1]*gy[1]+gy[2]*gy[2];
  if(m00+m11>1e-6){
   const theta=0.5*Math.atan2(2*m01,m00-m11);
   candidates.push({ux:Math.cos(theta),uy:Math.sin(theta),canon:false});
  }
 }
 const invSq2=Math.SQRT1_2;
 candidates.push(
  {ux:0,uy:1,canon:true},
  {ux:1,uy:0,canon:true},
  {ux:invSq2,uy:invSq2,canon:true},
  {ux:invSq2,uy:-invSq2,canon:true}
 );
 const evalAxis=cand=>{
  let ux=cand.ux, uy=cand.uy;
  if(Math.abs(uy)>=Math.abs(ux)){if(uy<0){ux=-ux;uy=-uy}}
  else if(ux<0){ux=-ux;uy=-uy}
  const proj=new Float32Array(coreCount);
  let pLo=1e9, pHi=-1e9;
  for(let i=0;i<coreCount;i++){
   const pv=xs[i]*ux+ys[i]*uy;
   proj[i]=pv;
   if(pv<pLo)pLo=pv;if(pv>pHi)pHi=pv;
  }
  const spanP=pHi-pLo;
  if(spanP<2)return null;
  const ts=new Float32Array(coreCount);
  const idx0=[], idx50=[], idx100=[];
  for(let i=0;i<coreCount;i++){
   const t=Math.max(0,Math.min(1,(proj[i]-pLo)/spanP));
   ts[i]=t;
   if(t>=0.07&&t<=0.13)idx0.push(i);
   if(t>=0.44&&t<=0.56)idx50.push(i);
   if(t>=0.87&&t<=0.93)idx100.push(i);
  }
  let use0=idx0, use50=idx50, use100=idx100;
  if(use0.length<5||use50.length<5||use100.length<5){
   const ord=Array.from({length:coreCount},(_,i)=>i).sort((a,b)=>ts[a]-ts[b]);
   const skip=Math.max(1,Math.round(coreCount*0.06));
   const kEnd=Math.max(3,Math.round(coreCount*0.08));
   const kMid=Math.max(3,Math.round(coreCount*0.14));
   const mid0=Math.max(0,Math.floor((coreCount-kMid)/2));
   if(use0.length<5)use0=ord.slice(skip,Math.min(coreCount,skip+kEnd));
   if(use50.length<5)use50=ord.slice(mid0,mid0+kMid);
   if(use100.length<5)use100=ord.slice(Math.max(0,coreCount-skip-kEnd),Math.max(1,coreCount-skip));
  }
  const l0=medianTriplets(use0.map(i=>[cLabL[i],cLabA[i],cLabB[i]]));
  const l50=medianTriplets(use50.map(i=>[cLabL[i],cLabA[i],cLabB[i]]));
  const l100=medianTriplets(use100.map(i=>[cLabL[i],cLabA[i],cLabB[i]]));
  const spanMax=Math.max(deltaELab3(l100,l0),deltaELab3(l50,l0),deltaELab3(l100,l50));
  const resids=[];
  for(let i=0;i<coreCount;i++){
   const t=ts[i];
   if(coreCount>=24&&(t<0.07||t>0.93))continue;
   const uIn=Math.max(0,Math.min(1,(t-0.10)/0.80));
   let pL,pA,pB;
   if(uIn<=0.5){const w=uIn*2;pL=l0[0]+w*(l50[0]-l0[0]);pA=l0[1]+w*(l50[1]-l0[1]);pB=l0[2]+w*(l50[2]-l0[2])}
   else{const w=(uIn-0.5)*2;pL=l50[0]+w*(l100[0]-l50[0]);pA=l50[1]+w*(l100[1]-l50[1]);pB=l50[2]+w*(l100[2]-l50[2])}
   const d0=cLabL[i]-pL, d1=cLabA[i]-pA, d2=cLabB[i]-pB;
   resids.push(Math.sqrt(d0*d0+d1*d1+d2*d2));
  }
  const rArr=Float32Array.from(resids).sort();
  const medResid=percentileSorted(rArr,0.5);
  return {ux,uy,canon:cand.canon,score:spanMax-1.1*medResid,spanMax,ts};
 };
 let best=null, bestCanon=null;
 for(const cand of candidates){
  const res=evalAxis(cand);
  if(!res)continue;
  if(!best||res.score>best.score)best=res;
  if(res.canon&&(!bestCanon||res.score>bestCanon.score))bestCanon=res;
 }
 if(!best||best.spanMax<13.0){
  return {found:false,isSolid:true,solidColor:medRgb,deltaE:Math.round((best?best.spanMax:p90De)*100)/100,usedDiffMask};
 }
 if(!best.canon&&bestCanon){
  const dot=Math.abs(best.ux*bestCanon.ux+best.uy*bestCanon.uy);
  if(dot>=Math.cos(5*Math.PI/180)&&bestCanon.score>=best.score*0.97)best=bestCanon;
 }
 const [rgb0,rgb50,rgb100]=sampleTrimmedStops(best.ts,coreRgbList,3);
 const midLin=[(rgb0[0]+rgb100[0])*0.5,(rgb0[1]+rgb100[1])*0.5,(rgb0[2]+rgb100[2])*0.5];
 const midDe=deltaELab3(rgbToLabArr(rgb50[0],rgb50[1],rgb50[2]),rgbToLabArr(midLin[0],midLin[1],midLin[2]));
 const stops=midDe>=7.0
  ? [{pos:0,color:rgbToHexUpper(rgb0)},{pos:50,color:rgbToHexUpper(rgb50)},{pos:100,color:rgbToHexUpper(rgb100)}]
  : [{pos:0,color:rgbToHexUpper(rgb0)},{pos:100,color:rgbToHexUpper(rgb100)}];
 const angle=wrapPsAngle(Math.atan2(-best.uy,best.ux)*180/Math.PI);
 return {
  found:true,
  gradient:cloneGradient({enabled:true,stops,angle,scale:100,opacity:100,reverse:false,style:'linear',blend_mode:'normal',align_with_layer:true}),
  deltaE:Math.round(best.spanMax*100)/100,
  usedDiffMask
 };
}
function sampleGradientLineFromImage(origEl,x0,y0,x1,y1,cleanEl=null){
 const origDims=getDrawableImageSize(origEl);
 if(!origDims)return {found:false,reason:'invalid_input'};
 const dx=x1-x0, dy=y1-y0, dist=Math.hypot(dx,dy);
 if(dist<4)return {found:false,reason:'line_too_short'};
 const iw=origDims.w, ih=origDims.h;
 const ux=dx/dist, uy=dy/dist;
 const px=-uy, py=ux;
 const nSamples=Math.max(25,Math.min(180,Math.round(dist)+1));
 const pitch=dist/Math.max(1,nSamples-1);
 const halfH=12;
 const stripH=2*halfH+1;
 const padPx=Math.ceil(halfH*pitch)+3;
 const bx0=Math.max(0,Math.min(iw-1,Math.floor(Math.min(x0,x1))-padPx));
 const by0=Math.max(0,Math.min(ih-1,Math.floor(Math.min(y0,y1))-padPx));
 const bx1=Math.max(bx0+1,Math.min(iw,Math.ceil(Math.max(x0,x1))+padPx+1));
 const by1=Math.max(by0+1,Math.min(ih,Math.ceil(Math.max(y0,y1))+padPx+1));
 const sw=bx1-bx0, sh=by1-by0;
 let cw=sw, ch=sh, scX=1, scY=1;
 if(Math.max(sw,sh)>1024){
  const sc=1024/Math.max(sw,sh);
  cw=Math.max(2,Math.round(sw*sc));ch=Math.max(2,Math.round(sh*sc));
  scX=cw/sw;scY=ch/sh;
 }
 const {ctx}=getGradScratchCanvas(cw,ch);
 ctx.clearRect(0,0,cw,ch);
 ctx.drawImage(origEl,bx0,by0,sw,sh,0,0,cw,ch);
 const oData=ctx.getImageData(0,0,cw,ch).data;
 const stripTotal=stripH*nSamples;
 const sR=new Float32Array(stripTotal), sG=new Float32Array(stripTotal), sB=new Float32Array(stripTotal);
 const sLabL=new Float32Array(stripTotal), sLabA=new Float32Array(stripTotal), sLabB=new Float32Array(stripTotal);
 const sLum=new Float32Array(stripTotal), sSat=new Float32Array(stripTotal);
 const mapX=new Int32Array(stripTotal), mapY=new Int32Array(stripTotal);
 for(let r=0;r<stripH;r++){
  const hOff=(r-halfH)*pitch;
  const rowOff=r*nSamples;
  for(let c=0;c<nSamples;c++){
   const lOff=c*pitch;
   const gx=x0+lOff*ux+hOff*px;
   const gy=y0+lOff*uy+hOff*py;
   const ix=Math.max(0,Math.min(cw-1,Math.round((gx-bx0)*scX)));
   const iy=Math.max(0,Math.min(ch-1,Math.round((gy-by0)*scY)));
   const idx=rowOff+c;
   mapX[idx]=ix;mapY[idx]=iy;
   const o=(iy*cw+ix)*4;
   const rr=oData[o], gg=oData[o+1], bb=oData[o+2];
   sR[idx]=rr;sG[idx]=gg;sB[idx]=bb;
   const lb=rgbToLabArr(rr,gg,bb);
   sLabL[idx]=lb[0];sLabA[idx]=lb[1];sLabB[idx]=lb[2];
   sLum[idx]=0.2126*rr+0.7152*gg+0.0722*bb;
   const mx=Math.max(rr,gg,bb), mn=Math.min(rr,gg,bb);
   sSat[idx]=mx>0?(mx-mn)/mx:0;
  }
 }
 const stripGrad=computeLabGrad2d(sLabL,sLabA,sLabB,nSamples,stripH);
 const centerR=halfH;
 // 1) Primary Filter: Diff Mask |Original - Clean| on the compact strip
 let fgMask=null, diffDe=null, usedDiffMask=false;
 const cleanDims=(cleanEl&&cleanEl!==origEl)?getDrawableImageSize(cleanEl):null;
 if(cleanDims){
  try{
   const csx=cleanDims.w/iw, csy=cleanDims.h/ih;
   ctx.clearRect(0,0,cw,ch);
   ctx.drawImage(cleanEl,bx0*csx,by0*csy,sw*csx,sh*csy,0,0,cw,ch);
   const cData=ctx.getImageData(0,0,cw,ch).data;
   const dMask=new Uint8Array(stripTotal);
   const dDe=new Float32Array(stripTotal);
   let centerDiffCnt=0;
   const cRowStart=centerR*nSamples, cRowEnd=cRowStart+nSamples;
   for(let idx=0;idx<stripTotal;idx++){
    const o=(mapY[idx]*cw+mapX[idx])*4;
    const cr=cData[o], cg=cData[o+1], cb=cData[o+2];
    const clb=rgbToLabArr(cr,cg,cb);
    const d0=sLabL[idx]-clb[0], d1=sLabA[idx]-clb[1], d2=sLabB[idx]-clb[2];
    const de=Math.sqrt(d0*d0+d1*d1+d2*d2);
    dDe[idx]=de;
    const dr=sR[idx]-cr, dg=sG[idx]-cg, db=sB[idx]-cb;
    const drgb=Math.sqrt(dr*dr+dg*dg+db*db);
    if(de>12.0||drgb>28.0){
     dMask[idx]=1;
     if(idx>=cRowStart&&idx<cRowEnd)centerDiffCnt++;
    }
   }
   if(centerDiffCnt>=5){fgMask=dMask;diffDe=dDe;usedDiffMask=true}
  }catch{}
 }
 // 2) Fallback Filter: saturation-agnostic multi-bin endpoint background palette
 if(!fgMask){
  const cSmooth=new Array(nSamples);
  for(let c=0;c<nSamples;c++){
   let l0=0, l1=0, l2=0, cnt=0;
   for(let rr=centerR-1;rr<=centerR+1;rr++){
    const ro=rr*nSamples;
    for(let cc=Math.max(0,c-1);cc<=Math.min(nSamples-1,c+1);cc++){
     const idx=ro+cc;
     l0+=sLabL[idx];l1+=sLabA[idx];l2+=sLabB[idx];cnt++;
    }
   }
   cSmooth[c]=[l0/cnt,l1/cnt,l2/cnt];
  }
  const epW=Math.max(2,Math.min(4,Math.floor(nSamples/14)));
  const startPatch=[], endPatch=[];
  for(let rr=centerR-2;rr<=centerR+2;rr++){
   const ro=rr*nSamples;
   for(let cc=0;cc<epW;cc++)startPatch.push([sLabL[ro+cc],sLabA[ro+cc],sLabB[ro+cc]]);
   for(let cc=nSamples-epW;cc<nSamples;cc++)endPatch.push([sLabL[ro+cc],sLabA[ro+cc],sLabB[ro+cc]]);
  }
  const epStartLab=medianTriplets(startPatch);
  const epEndLab=medianTriplets(endPatch);
  const epSame=deltaELab3(epStartLab,epEndLab)<18.0;
  let maxMidDe=0;
  for(let c=0;c<nSamples;c++){const d=deltaELab3(cSmooth[c],epStartLab);if(d>maxMidDe)maxMidDe=d}
  const maxWalk=Math.max(4,Math.floor(0.38*nSamples));
  let jStart=-1;
  for(let c=0;c<Math.min(maxWalk,nSamples-2);c++){
   const d1=deltaELab3(cSmooth[c+1],cSmooth[c]);
   const d2=deltaELab3(cSmooth[Math.min(nSamples-1,c+2)],cSmooth[c]);
   if(d1>18.0||d2>22.0){jStart=c;break}
  }
  let jEnd=-1;
  for(let c=nSamples-1;c>Math.max(nSamples-1-maxWalk,1);c--){
   const d1=deltaELab3(cSmooth[c],cSmooth[c-1]);
   const d2=deltaELab3(cSmooth[c],cSmooth[Math.max(0,c-2)]);
   if(d1>18.0||d2>22.0){jEnd=c;break}
  }
  const startIsBg=(epSame&&maxMidDe>20.0)||(jStart>=0);
  const endIsBg=(epSame&&maxMidDe>20.0)||(jEnd>=0);
  const epLabs=[];
  if(startIsBg){
   const sCols=Math.max(1,Math.min(4,jStart>=0?jStart+1:epW));
   for(let rr=0;rr<stripH;rr++){
    const ro=rr*nSamples;
    for(let cc=0;cc<sCols;cc++)epLabs.push([sLabL[ro+cc],sLabA[ro+cc],sLabB[ro+cc]]);
   }
  }
  if(endIsBg){
   const eCols=Math.max(1,Math.min(4,jEnd>=0?(nSamples-jEnd):epW));
   for(let rr=0;rr<stripH;rr++){
    const ro=rr*nSamples;
    for(let cc=nSamples-eCols;cc<nSamples;cc++)epLabs.push([sLabL[ro+cc],sLabA[ro+cc],sLabB[ro+cc]]);
   }
  }
  fgMask=new Uint8Array(stripTotal);
  fgMask.fill(1);
  if(epLabs.length){
   const clusters=extractBgClustersLab(epLabs,6,0.06);
   let centerFg=0;
   const cRowStart=centerR*nSamples, cRowEnd=cRowStart+nSamples;
   for(let idx=0;idx<stripTotal;idx++){
    let isBg=false;
    for(let j=0;j<clusters.length;j++){
     const cl=clusters[j];
     const d0=sLabL[idx]-cl.lab[0], d1=sLabA[idx]-cl.lab[1], d2=sLabB[idx]-cl.lab[2];
     if(d0*d0+d1*d1+d2*d2<=cl.thresh*cl.thresh){isBg=true;break}
    }
    if(isBg)fgMask[idx]=0;
    else if(idx>=cRowStart&&idx<cRowEnd)centerFg++;
   }
   if(centerFg<5&&clusters.length){
    const cl=clusters[0];
    fgMask.fill(1);centerFg=0;
    for(let idx=0;idx<stripTotal;idx++){
     const d0=sLabL[idx]-cl.lab[0], d1=sLabA[idx]-cl.lab[1], d2=sLabB[idx]-cl.lab[2];
     if(d0*d0+d1*d1+d2*d2<=cl.thresh*cl.thresh)fgMask[idx]=0;
     else if(idx>=cRowStart&&idx<cRowEnd)centerFg++;
    }
   }
   if(centerFg<5)fgMask.fill(1);
  }
 }
 // 3) Core Fill Isolation on the compact 2D strip
 const iso=isolateCoreFill2d(sLabL,sLabA,sLabB,sLum,sSat,fgMask,stripGrad,nSamples,stripH,{
  diffDe:usedDiffMask?diffDe:null,
  minCore:Math.max(12,Math.min(24,Math.floor(nSamples/3))),
  centerRow:centerR,
  minCenter:5
 });
 const coreMask=iso.mask;
 const cRowOff=centerR*nSamples;
 let keptIdx=[];
 for(let c=0;c<nSamples;c++)if(coreMask[cRowOff+c])keptIdx.push(c);
 if(keptIdx.length<3){keptIdx=[];for(let c=0;c<nSamples;c++)if(fgMask[cRowOff+c])keptIdx.push(c)}
 if(keptIdx.length<3){keptIdx=[];for(let c=0;c<nSamples;c++)keptIdx.push(c)}
 // Clean 3x3 average strictly over coreMask neighbors (zero stroke/BG bleed!)
 const keptRgb=[];
 const keptT=new Float32Array(keptIdx.length);
 for(let k=0;k<keptIdx.length;k++){
  const ci=keptIdx[k];
  keptT[k]=nSamples>1?ci/(nSamples-1):0;
  let sr=0, sg=0, sb=0, cnt=0;
  for(let rr=Math.max(0,centerR-1);rr<=Math.min(stripH-1,centerR+1);rr++){
   const ro=rr*nSamples;
   for(let cc=Math.max(0,ci-1);cc<=Math.min(nSamples-1,ci+1);cc++){
    const idx=ro+cc;
    if(coreMask[idx]){sr+=sR[idx];sg+=sG[idx];sb+=sB[idx];cnt++}
   }
  }
  if(cnt>0)keptRgb.push([sr/cnt,sg/cnt,sb/cnt]);
  else keptRgb.push([sR[cRowOff+ci],sG[cRowOff+ci],sB[cRowOff+ci]]);
 }
 const tMin=keptT[0], tMax=keptT[keptT.length-1];
 const uArr=new Float32Array(keptT.length);
 for(let k=0;k<keptT.length;k++){
  uArr[k]=tMax>tMin?(keptT[k]-tMin)/(tMax-tMin):(keptT.length>1?k/(keptT.length-1):0.5);
 }
 const [rgb0,rgb50,rgb100]=sampleTrimmedStops(uArr,keptRgb,2);
 const angle=wrapPsAngle(Math.atan2(-dy,dx)*180/Math.PI);
 const stops=[
  {pos:0,color:rgbToHexUpper(rgb0)},
  {pos:50,color:rgbToHexUpper(rgb50)},
  {pos:100,color:rgbToHexUpper(rgb100)}
 ];
 return {
  found:true,
  gradient:cloneGradient({enabled:true,stops,angle,scale:100,opacity:100,reverse:false,style:'linear',blend_mode:'normal',align_with_layer:true}),
  keptSamples:keptIdx.length,
  totalSamples:nSamples,
  usedDiffMask
 };
}
function commitExtractedGradient(gradCfg,historyLabel,toastMsg){
 const b=bubble();if(!b)return;
 const targets=getSelectedBubbles();
 const list=targets.length>1?targets:[b];
 const gradient=cloneGradient({...gradCfg,enabled:true});
 saveLastFxGradient(gradient);
 if($('gradient'))$('gradient').checked=true;
 syncInspectorGradSwatch(gradient);
 if(list.length>1){
  const before=captureGroupProps(list);
  const items=list.map(item=>{
   const il=item.text_layer||(item.text_layer={});
   const st={stroke:cloneStroke(il.stroke),gradient:cloneGradient(gradient),color_overlay:cloneColorOverlay(il.color_overlay),outer_glow:cloneOuterGlow(il.outer_glow),motion_blur:cloneMotionBlur(il.motion_blur)};
   Object.assign(il,st);
   return {id:item.id,style:st};
  });
  pushHistoryEntry(before,captureGroupProps(list),historyLabel+' ('+list.length+' กรอบ)');
  queueBatchEdit(items);run(flush);
  if(view!=='thai'&&!compareOriginal&&list.some(t=>t.translation?.trim())){view='thai';image();draw();bars()}
  else applyLiveBubblesStyle(list);
 }else{
  const l=b.text_layer||(b.text_layer={});
  const before=captureStyle(b);
  const style={stroke:cloneStroke(l.stroke),gradient,color_overlay:cloneColorOverlay(l.color_overlay),outer_glow:cloneOuterGlow(l.outer_glow),motion_blur:cloneMotionBlur(l.motion_blur)};
  Object.assign(l,style);
  pushStyleHistory(before,captureStyle(b),historyLabel);
  queueEdit({style});run(flush);
  if(view!=='thai'&&!compareOriginal&&b.translation?.trim()){view='thai';image();draw();bars()}
  else applyLiveBubbleStyle();
 }
 updateSidebarBubbleRows(list);
 if(toastMsg)info(toastMsg,'','success');
}
async function runAutoGradientExtract(){
 if(busy||maskEdit||!page())return;
 const b=bubble();
 if(!b){info('กรุณาเลือกบับเบิลก่อนดูด Gradient','','error');return}
 if(!b.translation?.trim()){info('กรุณาใส่คำแปลไทยก่อนตั้งค่า Gradient Overlay');return}
 exitGradDragPicker(false);
 if(gradModalOpen)closeGradModal(false);
 try{
  const [origEl,cleanSrc]=await Promise.all([
   ensureOriginalImageLoaded(),
   ensureCleanImageSource().catch(()=>null)
  ]);
  const res=extractAutoGradientFromImage(origEl,b.box,320,cleanSrc);
  if(!res.found){
   if(res.isSolid&&res.solidColor){
    info('ไม่พบการไล่สีในกรอบนี้ (พบสีเดียว '+rgbToHexUpper(res.solidColor)+')');
   }else{
    info('ไม่พบการไล่สีในกรอบบับเบิลนี้');
   }
   return;
  }
  const g=res.gradient;
  const stopTxt=g.stops.map(s=>s.color).join(' → ');
  commitExtractedGradient(g,'ดูด Gradient อัตโนมัติ','ดูด Gradient อัตโนมัติแล้ว (มุม '+g.angle+'° · '+stopTxt+')');
 }catch(err){
  info(err?.message||'ไม่สามารถอ่านภาพต้นฉบับได้','','error');
 }
}
const gradPickGuide=$('gradPickGuide'), gradPickLine=$('gradPickLine'), gradPickStart=$('gradPickStart'), gradPickEnd=$('gradPickEnd');
let gradDragPickMode=false, gradDragSession=null, gradPickRafId=0, gradPickPendingEnd=null, gradDragCleanSource=null;
function syncGradDragPickUi(){
 const btn=$('gradDragPickBtn');
 if(btn){
  btn.classList.toggle('active',gradDragPickMode);
  btn.setAttribute('aria-pressed',gradDragPickMode?'true':'false');
 }
 $('viewport')?.classList.toggle('grad-drag-picking',gradDragPickMode);
 $('overlay')?.classList.toggle('grad-drag-picking',gradDragPickMode);
 $('artOrig')?.classList.toggle('grad-pick-orig',gradDragPickMode);
}
function hideGradPickGuide(){
 if(gradPickRafId){cancelAnimationFrame(gradPickRafId);gradPickRafId=0}
 gradPickPendingEnd=null;
 if(gradPickGuide)gradPickGuide.hidden=true;
}
function renderGradPickGuideFrame(){
 gradPickRafId=0;
 if(!gradDragSession||!gradPickGuide||!gradPickLine)return;
 const endPt=gradPickPendingEnd||[gradDragSession.sx1,gradDragSession.sy1];
 gradDragSession.sx1=endPt[0];gradDragSession.sy1=endPt[1];
 const sx0=gradDragSession.sx0, sy0=gradDragSession.sy0;
 const dx=endPt[0]-sx0, dy=endPt[1]-sy0;
 const len=Math.max(1,Math.hypot(dx,dy));
 const rad=Math.atan2(dy,dx);
 gradPickLine.style.transform='translate3d('+sx0.toFixed(1)+'px,'+sy0.toFixed(1)+'px,0) rotate('+rad.toFixed(4)+'rad) scaleX('+len.toFixed(1)+')';
 if(gradPickStart)gradPickStart.style.transform='translate3d('+sx0.toFixed(1)+'px,'+sy0.toFixed(1)+'px,0)';
 if(gradPickEnd)gradPickEnd.style.transform='translate3d('+endPt[0].toFixed(1)+'px,'+endPt[1].toFixed(1)+'px,0)';
 gradPickGuide.hidden=false;
}
function scheduleGradPickGuide(sx,sy){
 gradPickPendingEnd=[sx,sy];
 if(!gradPickRafId)gradPickRafId=requestAnimationFrame(renderGradPickGuideFrame);
}
async function startGradDragPicker(){
 if(busy||maskEdit||!page())return;
 const b=bubble();
 if(!b){info('กรุณาเลือกบับเบิลก่อนลากดูด Gradient','','error');return}
 if(!b.translation?.trim()){info('กรุณาใส่คำแปลไทยก่อนตั้งค่า Gradient Overlay');return}
 cancelEyedropper();
 releaseAltEyedropper();
 if(cropMode)cancelCropMode(true);
 if(brushMode)exitBrushMode(false,true);
 if(eraserMode)exitEraserMode(false,true);
 if(gradModalOpen)closeGradModal(false);
 if(strokeModalOpen)closeStrokeModal(false);
 if(outerGlowModalOpen)closeOuterGlowModal(false);
 if(colorOverlayModalOpen)closeColorOverlayModal(false);
 if(motionBlurModalOpen)closeMotionBlurModal(false);
 drawFrame=false;
 gradDragPickMode=true;
 gradDragSession=null;
 gradDragCleanSource=getCachedCleanImageSource();
 hideGradPickGuide();
 syncGradDragPickUi();
 info('โหมดลากดูด Gradient — ลากเส้นผ่านตัวอักษรต้นฉบับ (Esc หรือคลิกขวาเพื่อยกเลิก)');
 try{
  const cleanPromise=ensureCleanImageSource().then(src=>{if(gradDragPickMode)gradDragCleanSource=src}).catch(()=>{});
  await ensureOriginalImageLoaded();
  await cleanPromise;
 }catch(err){
  exitGradDragPicker(false);
  info(err?.message||'โหลดภาพต้นฉบับไม่สำเร็จ','','error');
 }
}
function exitGradDragPicker(showCancelToast=false){
 const wasActive=gradDragPickMode||!!gradDragSession;
 gradDragPickMode=false;
 gradDragSession=null;
 gradDragCleanSource=null;
 hideGradPickGuide();
 syncGradDragPickUi();
 syncCompareButton();
 if(wasActive&&showCancelToast)info('ยกเลิกการลากดูด Gradient แล้ว');
}
function toggleGradDragPicker(){
 if(gradDragPickMode){exitGradDragPicker(true);return}
 startGradDragPicker();
}
function finishGradDragPick(clientX,clientY){
 const sess=gradDragSession;
 if(!sess){exitGradDragPicker(false);return}
 const sx1=clientX-sess.stageLeft, sy1=clientY-sess.stageTop;
 const x0=sess.sx0*sess.invZoom, y0=sess.sy0*sess.invZoom;
 const x1=sx1*sess.invZoom, y1=sy1*sess.invZoom;
 const cleanSrc=gradDragCleanSource||getCachedCleanImageSource();
 // Restore Canvas immediately before applying extracted gradient!
 exitGradDragPicker(false);
 const origEl=$('artOrig');
 if(!origEl||!origEl.complete||!origEl.naturalWidth){
  info('ภาพต้นฉบับยังโหลดไม่เสร็จ','','error');
  return;
 }
 const res=sampleGradientLineFromImage(origEl,x0,y0,x1,y1,cleanSrc);
 if(!res.found){
  info('ลากเส้นให้ยาวกว่านี้เพื่อดูดการไล่สี');
  return;
 }
 const g=res.gradient;
 const stopTxt=g.stops.map(s=>s.color).join(' → ');
 commitExtractedGradient(g,'ดูด Gradient (ลากเส้น)','ดูด Gradient แล้ว (มุม '+g.angle+'° · '+stopTxt+')');
}

async function withBusy(fn,msg='กำลังประมวลผล…'){
 if(!page()||busy)return;
 await flush();busy=true;
 document.querySelector('main').inert=true;document.querySelector('header').inert=true;
 const loadSeq=info(msg,'','loading');
 try{
  return await fn();
 }catch(e){
  if(e&&e.code==='MISSING_GEMINI_KEY'){
   clearLoadingNotice(loadSeq);
  }else{
   info(e?.message||'เกิดข้อผิดพลาด','','error');
  }
  throw e;
 }finally{
  busy=false;
  document.querySelector('main').inert=false;
  document.querySelector('header').inert=false;
  clearLoadingNotice(loadSeq);
 }
}
async function command(action,all=false,extra={}){
 const loadingLabels={
  translate:all?'กำลังแปลทั้งหน้าด้วย Gemini…':'กำลังเกลาสำนวนด้วย Gemini…',
  ocr_bubble:'กำลังอ่านข้อความ OCR…',
  clean:'กำลังคลีนภาพ…',
  fx:'กำลังดูดสี Auto fx…'
 };
 return withBusy(async()=>{
  const prevCleanIds=new Set(Array.isArray(page()?.cleaned_ids)?page().cleaned_ids:[]);
  const targetBid=all?null:id;
  const result=await api(key+'/page/'+n+'/'+action,{id:targetBid,...extra});
  const isImageUnchanged=(action==='fx'||action==='ocr_bubble'||action==='translate');
  if(isImageUnchanged){
   const editedIds=all?(result.page?.bubbles||[]).map(x=>x.id):[result.id||targetBid].filter(Boolean);
   reconcileEditedPageInPlace(n,result.page,editedIds);
   if(result.id)setSingleSelection(result.id);
   else{
    pruneSelection();
    if(!bubble())setSingleSelection(page().bubbles[0]?.id||'');
   }
   inspect();
   info(result.note||'บันทึกแล้ว','','success');
   return result;
  }
  normalizePageBubbleCoords(result.page);
  pages[n]=result.page;
  if(result.id)setSingleSelection(result.id);
  else{
   pruneSelection();
   if(!bubble())setSingleSelection(page().bubbles[0]?.id||'');
  }
  const dirtyPatches=Array.isArray(result?.dirty_patches)?result.dirty_patches:[];
  const curP=page();
  const isTallPage=!!curP&&(Number(curP.width)||0)*(Number(curP.height)||0)>=2500000;
  const canPatchClean=action==='clean'&&!all&&dirtyPatches.length&&isTallPage&&view!=='original'&&!prevCleanIds.has(targetBid);
  if(action==='clean'||action==='ocr'||action==='mask_apply')clearBitmapCache(key,n);
  revision++;
  if(canPatchClean){
   await commitDirtyPatchesInRaf(dirtyPatches,()=>{
    sidebar();inspect();bars();
    if(!syncOverlayModeState())draw();
   });
  }else{
   refresh();
  }
  prewarmPageCleanBitmap();info(result.note||'บันทึกแล้ว','','success');
  return result
 },loadingLabels[action]||'กำลังประมวลผล…')
}
async function batch(action,extra={},targetView=null){
 const loadingLabels={
  ocr:'กำลัง OCR ทุกหน้า…',
  mask:'กำลังสร้าง Mask ทุกหน้า…',
  clean:'กำลัง Clean ทุกหน้า…'
 };
 return withBusy(async()=>{
  if(maskEdit)await cancelMaskEdit(true);
  const result=await api(key+'/batch/'+action,extra);
  pages=result.pages;
  if(Array.isArray(pages))pages.forEach(normalizePageBubbleCoords);
  pruneSelection();
  if(!bubble())setSingleSelection(page()?.bubbles[0]?.id||'');
  if(targetView)view=targetView;
  clearBitmapCache(key);
  revision++;refresh();prewarmPageCleanBitmap();info(result.note||'เสร็จสิ้น','','success');
  return result
 },loadingLabels[action]||'กำลังประมวลผล…')
}
async function deleteBubblesByIds(targetIds){
 const ids=[...new Set((targetIds||[]).filter(Boolean))];
 if(!page()||!ids.length)return;
 if(maskEdit&&!maskFreehand&&ids.includes(id))await cancelMaskEdit(true);
 await flush();
 const res=await api(key+'/page/'+n+'/delete_bubbles',{ids});
 pages[n]=res.page;
 selectedIds.clear();
 setSingleSelection(page().bubbles[0]?.id||'');
 if(Array.isArray(res.deleted)&&res.deleted.length){
  pushHistoryEntry(
   {restoreBubbles:res.deleted},
   {deleteBubbleIds:ids},
   ids.length>1?('ลบกรอบ '+ids.length+' กรอบ'):'ลบกรอบ'
  );
 }
 sidebar();inspect();draw();bars();
 info(res.note||('ลบแล้ว '+ids.length+' กรอบ'));
}
async function deleteBubbleById(targetId){
 if(!page()||!targetId)return;
 await deleteBubblesByIds([targetId]);
}
function buildMaskPayload(isFreehand,bid,extra={}){
 return isFreehand
  ? {id:FREEHAND_MASK_ID,bubble_id:'',freehand:true,session_token:maskSessionToken,...extra}
  : {id:bid,bubble_id:bid,freehand:false,session_token:maskSessionToken,...extra};
}
function enterMaskModeInstant(freehand=false){
 cancelEyedropper();
 exitGradDragPicker(false);
 releaseAltEyedropper();
 releaseAltDuplicate();
 if(cropMode)cancelCropMode(true);
 if(brushMode)exitBrushMode(false,true);
 if(eraserMode)exitEraserMode(false,true);
 if(gradModalOpen)closeGradModal(false);
 if(strokeModalOpen)closeStrokeModal(false);
 if(outerGlowModalOpen)closeOuterGlowModal(false);
 if(colorOverlayModalOpen)closeColorOverlayModal(false);
 if(motionBlurModalOpen)closeMotionBlurModal(false);
 exitInlineSelectMode();
 if(typeMode||typeEditor)exitTypeMode(true,true);
 if(!page()){info('เปิดโปรเจกต์ก่อนใช้งาน','','error');return}
 if(!freehand&&!bubble()){info('เลือกกรอบข้อความก่อนแก้ Mask','','error');return}
 if(maskEdit&&maskFreehand===freehand){
  cancelMaskEdit();
  return;
 }
 const prevTok=maskSessionToken;
 const prevWasMask=maskEdit;
 const prevWasFreehand=maskFreehand;
 const prevCompare=compareOriginal;
 const prevBid=activeMaskBid();
 const tok=++maskSessionToken;
 const projKey=key, pageIdx=n;
 resetMaskStrokeState();
 samplingPixel=false;
 erase=false;
 $('maskMethod').value='lama';
 if($('maskAutoHalo'))$('maskAutoHalo').checked=false;
 if(!prevWasMask){prevView=view;prevMove=move}
 compareOriginal=false;
 move=false;
 drawFrame=false;
 maskEdit=true;
 maskFreehand=!!freehand;
 maskPreviewOn=false;
 hasMaskPreview=false;
 document.body.classList.add('mask-editing');
 const isFh=maskFreehand;
 const bid=isFh?FREEHAND_MASK_ID:id;
 const prevWrites=strokeWrites;
 const startPayload=isFh
  ? {id:FREEHAND_MASK_ID,bubble_id:'',freehand:true,session_token:tok}
  : {id:bid,bubble_id:bid,freehand:false,session_token:tok};
 // Fire mask_start asynchronously in background so UI opens in <16ms with zero blocking wait!
 const startReq=(pending||pendingBatch?flush():Promise.resolve())
  .then(()=>prevWrites.catch(()=>{}))
  .then(()=>{
   if(prevWasMask&&projKey&&prevBid&&prevWasFreehand!==isFh){
    const cancelPayload=prevWasFreehand
     ? {id:FREEHAND_MASK_ID,bubble_id:'',freehand:true,session_token:prevTok}
     : {id:prevBid,bubble_id:prevBid,freehand:false,session_token:prevTok};
    return api(projKey+'/page/'+pageIdx+'/mask_cancel',cancelPayload).catch(()=>{});
   }
  })
  .then(()=>{
   if(tok!==maskSessionToken)return null;
   return api(projKey+'/page/'+pageIdx+'/mask_start',startPayload);
  })
  .then(res=>{
   if(res&&tok===maskSessionToken&&maskEdit&&key===projKey&&n===pageIdx&&activeMaskBid()===bid&&res.note)info(res.note,'','success');
   return res;
  }).catch(err=>{
   if(tok===maskSessionToken&&maskEdit&&key===projKey&&n===pageIdx)info(err.message,'','error');
   throw err;
  });
 maskStartPromise=startReq.catch(()=>{});
 strokeWrites=maskStartPromise;
 // Synchronous frame-0 UI update: task bar, brush cursor, overlay, cached canvas!
 const hadTextOverlay=!prevWasMask&&(prevView==='thai'||prevCompare);
 bars();
 scheduleMaskBar();
 image();
 if(!syncOverlayModeState())draw();
 updateCursor(null,true);
 info(isFh?'โหมดคลีนอิสระ (Remove Tool) — ระบายจุดที่ต้องการลบแล้วกด Enter หรือ ตกลง ได้เลย':'โหมดแก้ Mask รายช่อง — ระบายเพิ่ม/ลบ แล้วกด Preview หรือ Enter เพื่อบันทึก','','success');
 return maskStartPromise;
}
function startMaskEdit(){
 return enterMaskModeInstant(false);
}
function startFreehandClean(){
 return enterMaskModeInstant(true);
}
const SFX_GLOW_STORAGE_KEY='manhwa_sfx_glow_px';
let sfxGlowPx=14, sfxIncludeFloating=false, sfxMenuOpen=false;
function parseSfxGlowPx(raw,fallback=14){
 const num=Number(raw);
 if(!Number.isFinite(num))return fallback;
 return Math.max(0,Math.min(24,Math.round(num)));
}
function setSfxGlowPx(val,persist=true){
 sfxGlowPx=parseSfxGlowPx(val,14);
 const rng=$('sfxGlowRange'), out=$('sfxGlowVal');
 if(rng)rng.value=String(sfxGlowPx);
 if(out)out.textContent='+'+sfxGlowPx+' px';
 if(persist){
  try{localStorage.setItem(SFX_GLOW_STORAGE_KEY,String(sfxGlowPx))}catch{}
 }
 return sfxGlowPx;
}
function positionSfxMenu(){
 const menu=$('sfxMenu'), trig=$('sfxMenuBtn');
 if(!menu||!trig||menu.hidden)return;
 const r=trig.getBoundingClientRect();
 const mw=menu.offsetWidth||296, mh=menu.offsetHeight||210;
 const vw=window.innerWidth||1280, vh=window.innerHeight||720;
 const scale=parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--ui-scale'))||1;
 const effW=mw*scale, effH=mh*scale;
 let left=r.left;
 if(left+effW>vw-8)left=Math.max(8,r.right-effW);
 left=Math.max(8,Math.min(vw-effW-8,left));
 let top=r.bottom+6;
 if(top+effH>vh-8)top=Math.max(8,vh-effH-8);
 menu.style.left=Math.round(left/scale)+'px';
 menu.style.top=Math.round(top/scale)+'px';
}
function openSfxMenu(){
 const menu=$('sfxMenu'), trig=$('sfxMenuBtn');
 if(!menu||!trig)return;
 sfxMenuOpen=true;
 menu.hidden=false;
 trig.classList.add('active');
 trig.setAttribute('aria-expanded','true');
 positionSfxMenu();
}
function closeSfxMenu(){
 const menu=$('sfxMenu'), trig=$('sfxMenuBtn');
 sfxMenuOpen=false;
 if(menu)menu.hidden=true;
 if(trig){
  trig.classList.remove('active');
  trig.setAttribute('aria-expanded','false');
 }
}
function toggleSfxMenu(){
 if(sfxMenuOpen)closeSfxMenu();
 else openSfxMenu();
}
function initSfxControls(){
 let saved=null;
 try{saved=localStorage.getItem(SFX_GLOW_STORAGE_KEY)}catch{}
 setSfxGlowPx(saved!==null&&saved!==''?saved:14,false);
 const rng=$('sfxGlowRange'), chk=$('sfxIncludeFloating');
 if(rng){
  rng.oninput=()=>setSfxGlowPx(rng.value,true);
  rng.onchange=()=>setSfxGlowPx(rng.value,true);
 }
 if(chk){
  chk.checked=!!sfxIncludeFloating;
  chk.onchange=()=>{sfxIncludeFloating=!!chk.checked};
 }
 const scanBtn=$('sfxScanPageBtn'), allBtn=$('sfxCleanAllBtn');
 if(scanBtn)scanBtn.onclick=()=>run(runSfxMaskCurrentPage);
 if(allBtn)allBtn.onclick=()=>run(runSfxCleanAllPages);
 document.addEventListener('pointerdown',e=>{
  if(!sfxMenuOpen)return;
  if(e.target?.closest?.('#sfxMenu')||e.target?.closest?.('#sfxMenuBtn'))return;
  closeSfxMenu();
 });
 window.addEventListener('resize',()=>{if(sfxMenuOpen)positionSfxMenu()},{passive:true});
}
async function runSfxMaskCurrentPage(){
 closeSfxMenu();
 if(busy)return;
 if(!page()){info('เปิดโปรเจกต์ก่อนสแกน SFX','','error');return}
 cancelEyedropper();
 releaseAltEyedropper();
 releaseAltDuplicate();
 if(cropMode)cancelCropMode(true);
 if(brushMode)exitBrushMode(false,true);
 if(eraserMode)exitEraserMode(false,true);
 if(gradModalOpen)closeGradModal(false);
 if(strokeModalOpen)closeStrokeModal(false);
 if(outerGlowModalOpen)closeOuterGlowModal(false);
 if(colorOverlayModalOpen)closeColorOverlayModal(false);
 if(motionBlurModalOpen)closeMotionBlurModal(false);
 exitInlineSelectMode();
 if(maskEdit)await cancelMaskEdit(true);
 const projKey=key, pageIdx=n;
 const glowVal=sfxGlowPx, incFloat=!!sfxIncludeFloating;
 busy=true;
 document.querySelector('main').inert=true;
 document.querySelector('header').inert=true;
 const loadSeq=info('กำลังสแกนหาเอฟเฟกต์ (SFX) บนหน้านี้…','','loading');
 let res=null;
 const tok=++maskSessionToken;
 try{
  if(pending||pendingBatch)await flush();
  await strokeWrites.catch(()=>{});
  res=await api(
   projKey+'/page/'+pageIdx+'/sfx-mask',
   {glow_expand_px:glowVal,include_floating:incFloat,session_token:tok},
   {timeoutMs:120000}
  );
 }catch(e){
  info(e?.message||'สแกน Mask SFX ไม่สำเร็จ','','error');
  throw e;
 }finally{
  busy=false;
  document.querySelector('main').inert=false;
  document.querySelector('header').inert=false;
  clearLoadingNotice(loadSeq);
 }
 if(!res||key!==projKey||n!==pageIdx||tok!==maskSessionToken)return res;
 if(!res.count||!res.has_mask){
  info(res.note||'ไม่พบเอฟเฟกต์ (SFX) บนหน้านี้','','info');
  return res;
 }
 const hadTextOverlay=view==='thai'||compareOriginal;
 resetMaskStrokeState();
 freehandHasServerBase=true;
 freehandServerAlphaToken=tok;
 samplingPixel=false;
 erase=false;
 $('maskMethod').value='lama';
 if($('maskAutoHalo'))$('maskAutoHalo').checked=true;
 prevView=view;
 prevMove=move;
 compareOriginal=false;
 move=false;
 drawFrame=false;
 maskEdit=true;
 maskFreehand=true;
 maskPreviewOn=false;
 hasMaskPreview=false;
 document.body.classList.add('mask-editing');
 maskStartPromise=Promise.resolve(res);
 strokeWrites=maskStartPromise;
 bars();
 positionMaskBar();
 image();
 if(!syncOverlayModeState())draw();
 updateCursor(null,true);
 info(res.note||('พบเอฟเฟกต์ (SFX) '+res.count+' จุด — แต่งเพิ่มแล้วกด Enter เพื่อคลีน'),'','success');
 return res;
}
async function runSfxCleanAllPages(){
 closeSfxMenu();
 if(busy)return;
 if(!page()){info('เปิดโปรเจกต์ก่อนคลีน SFX','','error');return}
 cancelEyedropper();
 releaseAltEyedropper();
 releaseAltDuplicate();
 if(cropMode)cancelCropMode(true);
 if(brushMode)exitBrushMode(false,true);
 if(eraserMode)exitEraserMode(false,true);
 if(gradModalOpen)closeGradModal(false);
 if(strokeModalOpen)closeStrokeModal(false);
 if(outerGlowModalOpen)closeOuterGlowModal(false);
 if(colorOverlayModalOpen)closeColorOverlayModal(false);
 if(motionBlurModalOpen)closeMotionBlurModal(false);
 exitInlineSelectMode();
 if(maskEdit)await cancelMaskEdit(true);
 const projKey=key;
 const glowVal=sfxGlowPx, incFloat=!!sfxIncludeFloating;
 busy=true;
 document.querySelector('main').inert=true;
 document.querySelector('header').inert=true;
 const loadSeq=info('กำลังสแกนและคลีนเอฟเฟกต์ (SFX) ทุกหน้าด้วย LaMa…','','loading');
 try{
  if(pending||pendingBatch)await flush();
  await strokeWrites.catch(()=>{});
  const res=await api(
   projKey+'/sfx-clean-all',
   {glow_expand_px:glowVal,include_floating:incFloat},
   {timeoutMs:600000}
  );
  if(res&&res.pages&&key===projKey){
   pages=res.pages;
   clearBitmapCache(projKey);
   if(res.total_sfx>0){
    view='thai';
    revision++;
   }
   refresh();
  }
  info(res?.note||'คลีนเอฟเฟกต์ (SFX) เรียบร้อย','',res?.total_sfx>0?'success':'info');
  return res;
 }catch(e){
  info(e?.message||'คลีนเอฟเฟกต์ (SFX) ทั้งตอนไม่สำเร็จ','','error');
  throw e;
 }finally{
  busy=false;
  document.querySelector('main').inert=false;
  document.querySelector('header').inert=false;
  clearLoadingNotice(loadSeq);
 }
}
async function cancelMaskEdit(silent=false){
 if(drag?.kind==='maskPaint'){drag=null}
 const wasMask=maskEdit;
 const wasFreehand=maskFreehand;
 const bid=activeMaskBid();
 const cancelTok=maskSessionToken;
 const projKey=key, pageIdx=n;
 resetMaskStrokeState();
 if(!wasMask){document.body.classList.remove('mask-editing','mask-painting');return}
 maskEdit=false;maskFreehand=false;maskPreviewOn=false;hasMaskPreview=false;compareOriginal=false;view='thai';move=prevMove;
 document.body.classList.remove('mask-editing','mask-painting');
 // Instant local UI restore (<16ms) using cached clean image without tearing down #overlay DOM!
 bars();image();if(!syncOverlayModeState())draw();updateCursor();
 if(!silent)info(wasFreehand?'ยกเลิกโหมดคลีนอิสระแล้ว':'ยกเลิกการแก้ Mask แล้ว','','success');
 const prevWrites=strokeWrites;
 const cancelPayload=wasFreehand
  ? {id:FREEHAND_MASK_ID,bubble_id:'',freehand:true,session_token:cancelTok}
  : {id:bid,bubble_id:bid,freehand:false,session_token:cancelTok};
 const cancelReq=prevWrites.catch(()=>{}).then(()=>{
  // Never let a stale mask_cancel wipe out a newer mask session!
  if(cancelTok!==maskSessionToken)return;
  if(projKey&&(wasFreehand||bid))return api(projKey+'/page/'+pageIdx+'/mask_cancel',cancelPayload).catch(()=>{});
 });
 strokeWrites=cancelReq.catch(()=>{});
}
async function applyMaskEdit(){
 if(busy)return;
 if(drag?.kind==='maskPaint'){flushPendingMaskPoints();drag=null;document.body.classList.remove('mask-painting')}
 if(!maskEdit)return;
 const isFreehand=!!maskFreehand;
 if(!isFreehand&&!bubble())return;
 const bid=isFreehand?FREEHAND_MASK_ID:id;
 const tok=maskSessionToken;
 const projKey=key, pageIdx=n;
 // Show yellow loading status IMMEDIATELY on click/Enter before any await!
 busy=true;
 document.querySelector('main').inert=true;
 document.querySelector('header').inert=true;
 const loadSeq=info(isFreehand?'กำลังคลีนอิสระด้วย LaMa…':'กำลังบันทึกผล Clean…','','loading');
 try{
  await withTimeout(maskStartPromise.catch(()=>{}),10000,'เริ่มโหมด Mask หมดเวลา กรุณาลองอีกครั้ง');
  await withTimeout(flushPendingMaskStrokes(),15000,'ส่งเส้น Mask หมดเวลา กรุณาลองอีกครั้ง');
  if(!maskEdit||tok!==maskSessionToken)return;
  const methodVal=$('maskMethod').value;
  const colorVal=methodVal==='solid'?triplet($('solidColor').value):null;
  const autoHalo=$('maskAutoHalo')?!!$('maskAutoHalo').checked:false;
  const payload=isFreehand
   ? {id:FREEHAND_MASK_ID,bubble_id:'',freehand:true,session_token:tok,method:methodVal,color:colorVal,auto_expand_glow:autoHalo}
   : {id:bid,bubble_id:bid,freehand:false,session_token:tok,method:methodVal,color:colorVal,auto_expand_glow:autoHalo};
  const prevCleanedBeforeApply=Array.isArray(pages[pageIdx]?.cleaned_ids)&&pages[pageIdx].cleaned_ids.includes(bid);
  const hadSeparateArt=maskPreviewOn||(!isFreehand&&prevCleanedBeforeApply);
  const res=await api(projKey+'/page/'+pageIdx+'/mask_apply',payload,{timeoutMs:90000});
  normalizePageBubbleCoords(res.page);
  pages[pageIdx]=res.page;
  if(res?.before_clean_snap_id&&res?.after_clean_snap_id&&key===projKey&&n===pageIdx){
   pushHistoryEntry(
    {cleanSnapId:res.before_clean_snap_id},
    {cleanSnapId:res.after_clean_snap_id},
    isFreehand?'การคลีนอิสระ (J)':'การคลีนช่อง (M)'
   );
  }
  const dirtyPatches=Array.isArray(res?.dirty_patches)?res.dirty_patches:[];
  const wasApplied=res?.applied!==false&&(dirtyPatches.length>0||!isFreehand);
  const finalizeMaskExit=(clearCache=true)=>{
   maskEdit=false;maskFreehand=false;maskPreviewOn=false;hasMaskPreview=false;compareOriginal=false;view='thai';move=prevMove;
   resetMaskStrokeState();
   invalidateCurrentPageMaskCache(bid);
   if(clearCache)clearBitmapCache(projKey,pageIdx);
   document.body.classList.remove('mask-editing','mask-painting');
   const c=$('paint');
   if(c){c.style.opacity='1';c.width=1;c.dataset.ready=''}
   bars();
   sidebar();inspect();
   if(!syncOverlayModeState())draw();
   updateCursor();
  };
  if(!wasApplied){
   finalizeMaskExit(false);
   info(res.note||'ยังไม่ได้ระบายจุดที่จะคลีน','','info');
   return;
  }
  revision++;
  const curP=page();
  const isTallPage=!!curP&&(Number(curP.width)||0)*(Number(curP.height)||0)>=2500000;
  if(dirtyPatches.length&&isTallPage){
   // Tall page (>=2.5MP): paint dirty-rect patch onto #artPatches in ONE rAF with ZERO full-page /image refetch
   // whenever #art already holds the clean base image (Mode J freehand or first clean of bubble in Mode M)!
   await commitDirtyPatchesInRaf(dirtyPatches,()=>finalizeMaskExit(true));
   if(hadSeparateArt){
    image({keepPaintUntilReady:false,clearPatches:true});
   }
  }else{
   // Standard page: pre-fetch & pre-decode clean #art offscreen while #paint stays visible,
   // then swap #art + clear #paint + hide #cleanPanel atomically in ONE rAF (zero flash!).
   const artKey=projKey+':'+pageIdx+':'+revision+':clean';
   const fetchUrl='/api/'+projKey+'/image/'+pageIdx+'?v='+revision+'&view=thai'+(isTallPage?'&preview=1':'');
   try{
    const entry=await fetchCachedMedia(artKey,fetchUrl,!isTallPage);
    await decodeImageUrlOffscreen(entry.objectUrl).catch(()=>{});
    await new Promise(resolve=>requestAnimationFrame(()=>{
     const artEl=$('art');
     if(artEl)artEl.src=entry.objectUrl;
     lastArtCacheKey=artKey;
     clearArtPatches();
     finalizeMaskExit();
     onPageArtReady(projKey,pageIdx);
     resolve();
    }));
   }catch{
    finalizeMaskExit();
    image({keepPaintUntilReady:true,clearPatches:true});
   }
  }
  info(res.note||(isFreehand?'คลีนอิสระเรียบร้อย':'บันทึกผล Clean แล้ว'),'','success');
 }catch(e){
  info(e?.message||'บันทึกผล Clean ไม่สำเร็จ','','error');
  throw e;
 }finally{
  busy=false;
  document.querySelector('main').inert=false;
  document.querySelector('header').inert=false;
  clearLoadingNotice(loadSeq);
 }
}
async function previewMaskEdit(engine="lama"){
 if(busy)return;
 if(drag?.kind==='maskPaint'){flushPendingMaskPoints();drag=null;document.body.classList.remove('mask-painting')}
 if(!maskEdit)return;
 const isFreehand=!!maskFreehand;
 if(!isFreehand&&!bubble())return;
 const bid=isFreehand?FREEHAND_MASK_ID:id;
 const tok=maskSessionToken;
 const projKey=key, pageIdx=n;
 const isDiff=engine==='diffusion';
 busy=true;
 document.querySelector('main').inert=true;
 document.querySelector('header').inert=true;
 const loadSeq=info(isDiff?'กำลังวาดซ่อม AI · ครั้งแรกอาจใช้เวลาดาวน์โหลดโมเดล…':'กำลังประมวลผล Preview…','','loading');
 const button=document.querySelector(isDiff?'[data-cmd="diffusionRepair"]':'[data-cmd="maskPreview"]');
 const label=button?button.textContent:'';
 if(button){
  button.textContent=isDiff?'กำลังวาดซ่อม…':'กำลังประมวลผล…';
  button.setAttribute('aria-busy','true');
  button.classList.add('working');
 }
 try{
  await withTimeout(maskStartPromise.catch(()=>{}),10000,'เริ่มโหมด Mask หมดเวลา กรุณาลองอีกครั้ง');
  await withTimeout(flushPendingMaskStrokes(),15000,'ส่งเส้น Mask หมดเวลา กรุณาลองอีกครั้ง');
  if(!maskEdit||tok!==maskSessionToken)return;
  const methodVal=$('maskMethod').value;
  const colorVal=methodVal==='solid'?triplet($('solidColor').value):null;
  const autoHalo=$('maskAutoHalo')?!!$('maskAutoHalo').checked:false;
  const payload=isFreehand
   ? {id:FREEHAND_MASK_ID,bubble_id:'',freehand:true,session_token:tok,engine,method:methodVal,color:colorVal,auto_expand_glow:autoHalo}
   : {id:bid,bubble_id:bid,freehand:false,session_token:tok,engine,method:methodVal,color:colorVal,auto_expand_glow:autoHalo};
  const res=await api(projKey+'/page/'+pageIdx+'/mask_preview',payload,{timeoutMs:120000});
  hasMaskPreview=!!res.has_preview;maskPreviewOn=hasMaskPreview;
  if(hasMaskPreview){
   const previewUrl='/api/'+projKey+'/image/'+pageIdx+'?v='+revision+'&bid='+encodeURIComponent(bid)+'&view=mask_preview';
   await decodeImageUrlOffscreen(previewUrl).catch(()=>{});
  }
  bars();image({predecodedPreview:hasMaskPreview});if(!syncOverlayModeState())draw();info(res.note||'ประมวลผล Preview เรียบร้อย','','success');
 }catch(e){
  info(e?.message||'ประมวลผล Preview ไม่สำเร็จ','','error');
  throw e;
 }finally{
  if(button){
   button.textContent=label;button.removeAttribute('aria-busy');button.classList.remove('working');
  }
  busy=false;
  document.querySelector('main').inert=false;
  document.querySelector('header').inert=false;
  clearLoadingNotice(loadSeq);
 }
}
function previewMask(){return previewMaskEdit('lama')}
function aiInpaintMask(){return previewMaskEdit('diffusion')}
async function undoMaskEdit(){
 if(!maskEdit)return;
 const isFreehand=!!maskFreehand;
 if(!isFreehand&&!bubble())return;
 const bid=isFreehand?FREEHAND_MASK_ID:id, pageIdx=n, projKey=key, tok=maskSessionToken;
 const undoPayload=isFreehand
  ? {id:FREEHAND_MASK_ID,bubble_id:'',freehand:true,session_token:tok}
  : {id:bid,bubble_id:bid,freehand:false,session_token:tok};
 const wasPreview=maskPreviewOn||hasMaskPreview;
 if(maskStrokes.length>0&&maskBaseKey===currentMaskSessionKey()){
  const popped=maskStrokes.pop();
  hasMaskPreview=false;maskPreviewOn=false;
  if(wasPreview){restoreLocalMaskDraft();bars();updateCursor()}
  else replayMaskCanvas();
  info('ย้อน Mask แล้ว','','success');
  if(pendingMaskStrokeQueue.length){
   const lastQueued=pendingMaskStrokeQueue[pendingMaskStrokeQueue.length-1];
   if(lastQueued.strokeTok===tok&&lastQueued.stroke===popped){
    pendingMaskStrokeQueue.pop();
    return Promise.resolve({note:'ย้อน Mask แล้ว'});
   }
  }
  const undoReq=flushPendingMaskStrokes().then(()=>maskStartPromise.catch(()=>{})).then(()=>{
   if(tok!==maskSessionToken)return null;
   return api(projKey+'/page/'+pageIdx+'/mask_undo',undoPayload);
  }).then(res=>{
   if(res&&tok===maskSessionToken&&maskEdit&&activeMaskBid()===bid&&n===pageIdx&&key===projKey&&res.note)info(res.note,'','success');
   return res;
  }).catch(err=>{
   maskBaseBitmap=null;
   if(tok===maskSessionToken&&maskEdit&&activeMaskBid()===bid){info(err.message,'','error');invalidateCurrentPageMaskCache(bid);image()}
   throw err;
  });
  strokeWrites=undoReq.catch(()=>{});
  return undoReq;
 }
 await maskStartPromise.catch(()=>{});
 await strokeWrites.catch(()=>{});strokeWrites=Promise.resolve();
 if(!maskEdit||(!isFreehand&&!bubble()))return;
 await withBusy(async()=>{
  const res=await api(key+'/page/'+n+'/mask_undo',undoPayload);
  hasMaskPreview=false;maskPreviewOn=false;
  if(res.note==='ย้อน Mask แล้ว'){
   maskBaseBitmap=null;maskStrokes=[];
   invalidateCurrentPageMaskCache(bid);
   bars();image();draw();
  }else if(wasPreview&&restoreLocalMaskDraft()){
   bars();updateCursor();
  }else{
   bars();
  }
  info(res.note||'ย้อน Mask แล้ว','','success')
 },'กำลังย้อน Mask…')
}
function reflow(b,w,h){
 const l=b.text_layer,ctx=document.createElement('canvas').getContext('2d');
 ctx.font=l.font_size+'px '+family(b.font_choice);
 const rawTrans=(b.translation||'').replace(/\r\n/g,'\n');
 const src=(rawTrans.trim()?rawTrans:(l.text||'').replace(/\r\n/g,'\n'));
 const segment=new Intl.Segmenter('th',{granularity:'word'});
 const stickyTrail=/^[?!~….,:;ๆฯ)\]\}”’—\-–―～〜？！：；，。、）】」』]+$/;
 const stickyOpen=/^[(\[\{“‘（【「『]+$/;
 const thaiDep=/^[\u0e30-\u0e3a\u0e45-\u0e4e]/;
 function mergeSticky(raw){
  const out=[];let open='';
  for(let i=0;i<raw.length;i++){
   const tok=raw[i];if(!tok)continue;
   if(/^\s+$/.test(tok)){if(open)open+=tok;else out.push(tok);continue}
   const hasNext=raw.slice(i+1).some(t=>t&&!/^\s+$/.test(t));
   if(stickyOpen.test(tok)){if(hasNext){open+=tok;continue}if(out.length)out[out.length-1]+=tok;else out.push(tok);continue}
   if(/^["']+$/.test(tok)){
    const prevBound=!out.length||/^\s+$/.test(out[out.length-1])||stickyOpen.test(out[out.length-1].slice(-1));
    if(prevBound&&hasNext){open+=tok;continue}
   }
   const isTrail=stickyTrail.test(tok)||/^["']+$/.test(tok)||thaiDep.test(tok)||stickyTrail.test(tok[0]);
   if((stickyTrail.test(tok)||/^["']+$/.test(tok))&&!out.length&&!open&&hasNext){open+=tok;continue}
   if(isTrail&&!open&&out.length){
    if(/^\s+$/.test(out[out.length-1])&&out.length>=2){const ws=out.pop();out[out.length-1]+=ws+tok}
    else out[out.length-1]+=tok;
    continue
   }
   if(open){out.push(open+tok);open=''}else out.push(tok)
  }
  if(open){if(out.length)out[out.length-1]+=open;else out.push(open)}
  return out
 }
 function lines(max){
  let out=[];for(let para of src.split('\n')){
   const toks=mergeSticky([...segment.segment(para)].map(s=>s.segment));
   let line='';
   for(const word of toks){
    if(line && ctx.measureText(line+word).width>max){out.push(line.trimEnd());line=word.trimStart()}
    else line+=word
   }
   out.push(line.trimEnd())
  }return out
 }
 let result=lines(w),limit=Math.max(1,Math.floor(h/(1.25*l.font_size)));
 if(result.length>1&&result.length<limit){let candidate=lines(Math.max(w*.5,w*result.length/limit));if(candidate.length<=limit)result=candidate}
 return result.join('\n')
}
function canUseAltDuplicate(){
 return move&&!maskEdit&&!cropMode&&!brushMode&&!eraserMode&&!drawFrame&&!spaceHeld&&!isColorPickContext()&&!$('dialog').open&&!!page();
}
function syncAltDuplicateUi(){
 const on=altDupHeld&&canUseAltDuplicate();
 document.body.classList.toggle('alt-dup-ready',on);
}
function releaseAltDuplicate(){
 altDupHeld=false;
 document.body.classList.remove('alt-dup-ready');
}
const SOFT_KEEP_PX=16;
function softClampTranslate(x,y,bw,bh,W,H){
 const keepX=Math.min(SOFT_KEEP_PX,bw), keepY=Math.min(SOFT_KEEP_PX,bh);
 const nx=Math.max(keepX-bw,Math.min(W-keepX,x));
 const ny=Math.max(keepY-bh,Math.min(H-keepY,y));
 return [nx,ny,nx+bw,ny+bh];
}
const SMART_GUIDES_KEY='manhwa_smart_guides';
const SG_SNAP_SCREEN_PX=6;
const SG_BUBBLE_CENTER_SNAP_PX=8;
const SG_DIST_MAX_IMG_PX=350;
let smartGuidesEnabled=true;
let moveDragRafId=0, pendingMoveEv=null;
const sgPool={
 ready:false,active:false,root:null,
 v:[],h:[],dist:[],distNode:[],center:null,bubbleCross:null,
 vVis:[false,false],hVis:[false,false],distVis:[false,false],distTxt:['',''],centerVis:false,bubbleCrossVis:false
};
function ensureSmartGuidePool(){
 if(sgPool.ready)return sgPool.root?sgPool:null;
 sgPool.ready=true;
 sgPool.root=$('smartGuides');
 if(!sgPool.root)return null;
 sgPool.v=[$('sgV0'),$('sgV1')];
 sgPool.h=[$('sgH0'),$('sgH1')];
 sgPool.dist=[$('sgDist0'),$('sgDist1')];
 sgPool.distNode=sgPool.dist.map(d=>{
  if(!d)return null;
  if(!d.firstChild)d.appendChild(document.createTextNode(''));
  return d.firstChild;
 });
 sgPool.center=$('sgCenterBadge');
 sgPool.bubbleCross=$('sgBubbleCross');
 return sgPool;
}
function syncSmartGuidesBounds(){
 const pool=ensureSmartGuidePool();
 const p=page();
 if(!pool||!pool.root||!p)return;
 const w=Math.max(0,Number(p.width||0)*zoom);
 const h=Math.max(0,Number(p.height||0)*zoom);
 pool.root.style.left='0px';
 pool.root.style.top='0px';
 pool.root.style.width=w+'px';
 pool.root.style.height=h+'px';
}
function normalizeBox4(raw){
 if(!Array.isArray(raw)||raw.length!==4)return null;
 const a=Number(raw[0]), b=Number(raw[1]), c=Number(raw[2]), d=Number(raw[3]);
 if(!Number.isFinite(a)||!Number.isFinite(b)||!Number.isFinite(c)||!Number.isFinite(d))return null;
 const x0=Math.min(a,c), x1=Math.max(a,c), y0=Math.min(b,d), y1=Math.max(b,d);
 if(x1<=x0||y1<=y0)return null;
 return [x0,y0,x1,y1];
}
function isVisualCenterValidForBox(vc,box){
 if(!Array.isArray(vc)||vc.length!==2)return false;
 const cx=Number(vc[0]), cy=Number(vc[1]);
 if(!Number.isFinite(cx)||!Number.isFinite(cy))return false;
 const nb=normalizeBox4(box);
 if(!nb)return true;
 const [bx0,by0,bx1,by1]=nb;
 if(cx<bx0||cx>bx1||cy<by0||cy>by1)return false;
 const bw=bx1-bx0, bh=by1-by0;
 const gx=(bx0+bx1)*0.5, gy=(by0+by1)*0.5;
 if(Math.abs(cx-gx)>bw*0.35+0.5||Math.abs(cy-gy)>bh*0.35+0.5)return false;
 return true;
}
function normalizePageBubbleCoords(p){
 if(!p||!Array.isArray(p.bubbles))return;
 const W=Number(p.width)||0, H=Number(p.height)||0;
 for(let i=0;i<p.bubbles.length;i++){
  const b=p.bubbles[i];
  if(!b)continue;
  const nb=normalizeBox4(b.box);
  if(nb)b.box=nb;
  const l=b.text_layer;
  if(l&&typeof l==='object'){
   const tb=normalizeBox4(l.box);
   if(tb)l.box=tb;
   const eb=normalizeBox4(l.editor_box);
   if(eb)l.editor_box=eb;
   const bb=normalizeBox4(l.bubble_box);
   if(bb)l.bubble_box=bb;
   else if(nb)l.bubble_box=[...nb];
   if(!l.editor_box&&l.box){
    const bx=nb||l.box, fs=Number(l.font_size)||24;
    const padX=Math.max(16,fs*0.45), padY=Math.max(20,fs*0.65);
    const cx=(l.box[0]+l.box[2])*0.5, cy=(l.box[1]+l.box[3])*0.5;
    const [tw,th]=(Array.isArray(l.text_size)&&l.text_size.length===2)?l.text_size:[l.box[2]-l.box[0],l.box[3]-l.box[1]];
    const pw=W>0?W:Math.max(bx[2],l.box[2]), ph=H>0?H:Math.max(bx[3],l.box[3]);
    let fw=Math.min(pw,Math.max(bx[2]-bx[0],tw+2*padX));
    let fh=Math.min(ph,Math.max(bx[3]-bx[1],th+2*padY));
    fw=Math.max(Math.min(fw,2*cx,2*(pw-cx)),Math.min(pw,tw));
    fh=Math.max(Math.min(fh,2*cy,2*(ph-cy)),Math.min(ph,th));
    const ncx=Math.min(Math.max(cx,fw*0.5),pw-fw*0.5);
    const ncy=Math.min(Math.max(cy,fh*0.5),ph-fh*0.5);
    l.editor_box=[ncx-fw*0.5,ncy-fh*0.5,ncx+fw*0.5,ncy+fh*0.5];
   }
   if(l.visual_center&&!isVisualCenterValidForBox(l.visual_center,b.box))delete l.visual_center;
  }
  if(b.visual_center&&!isVisualCenterValidForBox(b.visual_center,b.box))b.visual_center=null;
 }
}
function hideSmartGuides(){
 if(!sgPool.active)return;
 sgPool.active=false;
 if(sgPool.root){
  sgPool.root.classList.remove('active');
  sgPool.root.dataset.bubbleCenterSnap='0';
  sgPool.root.style.display='none';
 }
 for(let i=0;i<2;i++){
  if(sgPool.vVis[i]&&sgPool.v[i]){sgPool.v[i].style.display='none';sgPool.vVis[i]=false}
  if(sgPool.hVis[i]&&sgPool.h[i]){sgPool.h[i].style.display='none';sgPool.hVis[i]=false}
  if(sgPool.distVis[i]&&sgPool.dist[i]){sgPool.dist[i].style.display='none';sgPool.distVis[i]=false}
 }
 if(sgPool.centerVis&&sgPool.center){sgPool.center.style.display='none';sgPool.centerVis=false}
 if(sgPool.bubbleCrossVis&&sgPool.bubbleCross){sgPool.bubbleCross.style.display='none';sgPool.bubbleCrossVis=false}
}
function renderSmartGuides(vLines,hLines,dists,isPageCenter,sg,bubbleCross=null){
 const pool=ensureSmartGuidePool();
 if(!pool)return;
 const anyVisible=vLines.length>0||hLines.length>0||dists.length>0||isPageCenter||!!bubbleCross;
 if(!anyVisible){
  hideSmartGuides();
  return;
 }
 if(!pool.active){
  pool.active=true;
  pool.root.style.display='block';
  pool.root.classList.add('active');
 }
 for(let i=0;i<2;i++){
  const elV=pool.v[i], ln=vLines[i];
  if(elV&&ln&&ln.y2Px>ln.y1Px){
   const x=Math.round(ln.xPx), y=Math.round(ln.y1Px), len=Math.max(1,Math.round(ln.y2Px-ln.y1Px));
   elV.classList.toggle('sg-gap',!!ln.isGap);
   elV.style.transform=`translate3d(${x}px,${y}px,0) scaleY(${len})`;
   if(!pool.vVis[i]){elV.style.display='block';pool.vVis[i]=true}
  }else if(elV&&pool.vVis[i]){
   elV.style.display='none';pool.vVis[i]=false;
  }
 }
 for(let i=0;i<2;i++){
  const elH=pool.h[i], ln=hLines[i];
  if(elH&&ln&&ln.x2Px>ln.x1Px){
   const x=Math.round(ln.x1Px), y=Math.round(ln.yPx), len=Math.max(1,Math.round(ln.x2Px-ln.x1Px));
   elH.classList.toggle('sg-gap',!!ln.isGap);
   elH.style.transform=`translate3d(${x}px,${y}px,0) scaleX(${len})`;
   if(!pool.hVis[i]){elH.style.display='block';pool.hVis[i]=true}
  }else if(elH&&pool.hVis[i]){
   elH.style.display='none';pool.hVis[i]=false;
  }
 }
 for(let i=0;i<2;i++){
  const elD=pool.dist[i], dd=dists[i];
  if(elD&&dd){
   if(pool.distTxt[i]!==dd.text){
    if(pool.distNode[i])pool.distNode[i].nodeValue=dd.text;
    else elD.textContent=dd.text;
    pool.distTxt[i]=dd.text;
   }
   const x=Math.round(dd.xPx), y=Math.round(dd.yPx);
   elD.style.transform=`translate3d(${x}px,${y}px,0) translate(-50%,-50%)`;
   if(!pool.distVis[i]){elD.style.display='block';pool.distVis[i]=true}
  }else if(elD&&pool.distVis[i]){
   elD.style.display='none';pool.distVis[i]=false;
  }
 }
 if(pool.center){
  if(isPageCenter){
   const cx=Math.round(sg.pageCenterX*sg.zoom), cy=Math.round(sg.centerBadgeTopPx);
   pool.center.style.transform=`translate3d(${cx}px,${cy}px,0) translateX(-50%)`;
   if(!pool.centerVis){pool.center.style.display='block';pool.centerVis=true}
  }else if(pool.centerVis){
   pool.center.style.display='none';pool.centerVis=false;
  }
 }
 pool.root.dataset.bubbleCenterSnap=bubbleCross?'1':'0';
 if(pool.bubbleCross){
  if(bubbleCross){
   const bx=Math.round(bubbleCross.xPx), by=Math.round(bubbleCross.yPx);
   pool.bubbleCross.style.transform=`translate3d(${bx}px,${by}px,0) translate(-50%,-50%)`;
   if(!pool.bubbleCrossVis){pool.bubbleCross.style.display='block';pool.bubbleCrossVis=true}
  }else if(pool.bubbleCrossVis){
   pool.bubbleCross.style.display='none';pool.bubbleCrossVis=false;
  }
 }
}
 let vcPrecomputeTimer=null, vcPrecomputeCtrl=null, vcPrecomputeInflightKey='';
function hasCachedVisualCenter(b){
 if(!b)return false;
 if(isVisualCenterValidForBox(b.visual_center,b.box))return true;
 return isVisualCenterValidForBox(b.text_layer?.visual_center,b.box);
}
async function ensureBubblesVisualCenters(ids,signal=null){
 if(!key||!page())return false;
 const curKey=key, curN=n;
 const isFullPage=!(Array.isArray(ids)&&ids.length);
 const jobKey=curKey+':'+curN;
 const body=isFullPage?{}:{ids};
 if(isFullPage)vcPrecomputeInflightKey=jobKey;
 try{
  const resp=await fetch('/api/'+curKey+'/page/'+curN+'/visual-centers',{
   method:'POST',
   headers:{'Content-Type':'application/json','x-studio':'editor'},
   body:JSON.stringify(body),
   signal:signal||undefined,
  });
  if(!resp.ok)return false;
  const r=await resp.json();
  const map=r&&r.visual_centers;
  if(!map||key!==curKey||n!==curN)return false;
  const p=page();
  if(!p||!Array.isArray(p.bubbles))return false;
  for(const tb of p.bubbles){
   const vc=map[tb.id];
   if(isVisualCenterValidForBox(vc,tb.box)){
    tb.visual_center=[Number(vc[0]),Number(vc[1])];
    if(drag&&drag.kind==='moveText'&&drag.sg&&drag.activeBubbleId===tb.id){
     drag.sg.bubbleCenter={
      cx:tb.visual_center[0],
      cy:tb.visual_center[1],
      box:(Array.isArray(tb.box)&&tb.box.length===4)?tb.box:null
     };
    }
   }
  }
  return true;
 }catch(_){
  return false;
 }finally{
  if(isFullPage&&vcPrecomputeInflightKey===jobKey)vcPrecomputeInflightKey='';
 }
}
function schedulePageVisualCentersPrecompute(pageIdx,delayMs=150){
 const curKey=key, curN=Number(pageIdx);
 const p=pages[curN];
 if(!curKey||!p||!Array.isArray(p.bubbles)||!p.bubbles.length)return;
 if(p.bubbles.every(b=>hasCachedVisualCenter(b)))return;
 const jobKey=curKey+':'+curN;
 if(vcPrecomputeInflightKey===jobKey)return;
 if(vcPrecomputeTimer){clearTimeout(vcPrecomputeTimer);vcPrecomputeTimer=null}
 if(vcPrecomputeCtrl){try{vcPrecomputeCtrl.abort()}catch(_){} vcPrecomputeCtrl=null}
 const startFetch=()=>{
  vcPrecomputeTimer=null;
  if(key!==curKey||n!==curN)return;
  const curP=page();
  if(!curP||!Array.isArray(curP.bubbles)||curP.bubbles.every(b=>hasCachedVisualCenter(b)))return;
  if(vcPrecomputeInflightKey===jobKey)return;
  vcPrecomputeCtrl=new AbortController();
  ensureBubblesVisualCenters(null,vcPrecomputeCtrl.signal);
 };
 if(delayMs<=0){
  startFetch();
 }else{
  vcPrecomputeTimer=setTimeout(startFetch,delayMs);
 }
}
function getBubbleVisualCenter(b){
 if(!b)return null;
 const nb=normalizeBox4(b.box)||normalizeBox4(b.text_layer?.bubble_box);
 if(isVisualCenterValidForBox(b.visual_center,nb)){
  return [Number(b.visual_center[0]),Number(b.visual_center[1])];
 }
 const lvc=b.text_layer?.visual_center;
 if(isVisualCenterValidForBox(lvc,nb)){
  return [Number(lvc[0]),Number(lvc[1])];
 }
 if(nb){
  return [(nb[0]+nb[2])*0.5,(nb[1]+nb[3])*0.5];
 }
 const fb=normalizeBox4(b.text_layer?.editor_box)||normalizeBox4(b.text_layer?.box);
 if(fb){
  return [(fb[0]+fb[2])*0.5,(fb[1]+fb[3])*0.5];
 }
 return null;
}
function buildSmartGuideSession(excludeBubbleIds,excludeOverlayIds,activeBubble=null){
 ensureSmartGuidePool();
 syncSmartGuidesBounds();
 const p=page();
 if(!p)return null;
 const st=$('stage');
 const curZoom=zoom||1, invZoom=1/curZoom;
 const W=Number(p.width)||0, H=Number(p.height)||0;
 let stRect=st.getBoundingClientRect();
 if((stRect.width<=0||stRect.height<=0)&&W>0&&H>0){
  st.style.width=(W*curZoom)+'px';
  st.style.height=(H*curZoom)+'px';
  syncSmartGuidesBounds();
  stRect=st.getBoundingClientRect();
 }
 const vp=$('viewport');
 const vpRect=vp.getBoundingClientRect();
 const topEl=$('topBar');
 const topBarBottom=topEl?topEl.getBoundingClientRect().bottom:(vpRect.top+44);
 let visTopPx=Math.max(0,vpRect.top-stRect.top);
 let visBotPx=Math.min(H*curZoom,vpRect.bottom-stRect.top);
 if(visBotPx<=visTopPx+1){
  visTopPx=0;
  visBotPx=Math.max(1,H*curZoom);
 }
 const centerBadgeTopPx=Math.max(4,Math.min(Math.max(4,H*curZoom-26),(topBarBottom-stRect.top)+8));
 const refs=[];
 let bubbleCenter=null;
 if(activeBubble){
  const vc=getBubbleVisualCenter(activeBubble);
  if(vc){
   bubbleCenter={
    cx:vc[0],cy:vc[1],
    box:(Array.isArray(activeBubble.box)&&activeBubble.box.length===4)?activeBubble.box:null
   };
  }
 }
 if(smartGuidesEnabled){
  const marginImg=SG_DIST_MAX_IMG_PX+80;
  const minY=Math.max(0,(vpRect.top-stRect.top)*invZoom)-marginImg;
  const maxY=Math.min(H,(vpRect.bottom-stRect.top)*invZoom)+marginImg;
  const minX=Math.max(0,(vpRect.left-stRect.left)*invZoom)-marginImg;
  const maxX=Math.min(W,(vpRect.right-stRect.left)*invZoom)+marginImg;
  const bubbles=p.bubbles||[];
  for(let i=0;i<bubbles.length;i++){
   const b=bubbles[i];
   if(excludeBubbleIds&&excludeBubbleIds.has(b.id))continue;
   const rect=isTextTransform(b)?bounds(b):b.box;
   if(!rect||rect.length<4)continue;
   const x1=rect[0],y1=rect[1],x2=rect[2],y2=rect[3];
   if(y2<minY||y1>maxY||x2<minX||x1>maxX)continue;
   refs.push({left:x1,right:x2,cx:(x1+x2)*0.5,top:y1,bottom:y2,cy:(y1+y2)*0.5,w:x2-x1,h:y2-y1});
  }
  const hideOv=(view==='original'&&!compareOriginal);
  const overlays=(!hideOv&&Array.isArray(p.image_overlays))?p.image_overlays:[];
  for(let i=0;i<overlays.length;i++){
   const ov=overlays[i];
   if(ov.visible===false)continue;
   if(excludeOverlayIds&&excludeOverlayIds.has(ov.id))continue;
   const x1=Number(ov.x||0),y1=Number(ov.y||0);
   const w=Math.max(4,Number(ov.width||100)),h=Math.max(4,Number(ov.height||100));
   const x2=x1+w,y2=y1+h;
   if(y2<minY||y1>maxY||x2<minX||x1>maxX)continue;
   refs.push({left:x1,right:x2,cx:x1+w*0.5,top:y1,bottom:y2,cy:y1+h*0.5,w,h});
  }
 }
 return {
  stageLeft:stRect.left,stageTop:stRect.top,
  zoom:curZoom,invZoom,W,H,pageCenterX:W*0.5,
  visTopPx,visBotPx,centerBadgeTopPx,refs,bubbleCenter
 };
}
function solveSmartGuides(rawX,rawY,bw,bh,sg,ctrlBypass){
 if(!smartGuidesEnabled||ctrlBypass||!sg){
  hideSmartGuides();
  return {x:rawX,y:rawY};
 }
 const thresh=SG_SNAP_SCREEN_PX*sg.invZoom;
 const bcThresh=SG_BUBBLE_CENTER_SNAP_PX*sg.invZoom;
 const eps=Math.max(0.5,0.6*sg.invZoom);
 const refs=sg.refs;
 const refLen=refs.length;
 const z=sg.zoom;
 const bc=sg.bubbleCenter;

 // 1. X-axis snap (bubble visual_center + page center + nearby ref left/cx/right)
 const dLeft=rawX, dCx=rawX+bw*0.5, dRight=rawX+bw;
 let bestXDelta=0, bestXDist=Math.max(thresh,bcThresh)+1, hasXSnap=false;
 if(bc){
  const bcDistX=Math.abs(dCx-bc.cx);
  if(bcDistX<=bcThresh){
   bestXDelta=bc.cx-dCx;
   bestXDist=bcDistX;
   hasXSnap=true;
  }
 }
 const pcDist=Math.abs(dCx-sg.pageCenterX);
 if(pcDist<=thresh&&(!hasXSnap||pcDist<bestXDist-0.01)){
  bestXDelta=sg.pageCenterX-dCx;
  bestXDist=pcDist;
  hasXSnap=true;
 }
 for(let i=0;i<refLen;i++){
  const r=refs[i];
  let d;
  d=Math.abs(dLeft-r.left); if(d<=thresh&&d<bestXDist-0.01){bestXDist=d;bestXDelta=r.left-dLeft;hasXSnap=true}
  d=Math.abs(dLeft-r.right); if(d<=thresh&&d<bestXDist-0.01){bestXDist=d;bestXDelta=r.right-dLeft;hasXSnap=true}
  d=Math.abs(dCx-r.cx); if(d<=thresh&&d<bestXDist-0.01){bestXDist=d;bestXDelta=r.cx-dCx;hasXSnap=true}
  d=Math.abs(dRight-r.right); if(d<=thresh&&d<bestXDist-0.01){bestXDist=d;bestXDelta=r.right-dRight;hasXSnap=true}
  d=Math.abs(dRight-r.left); if(d<=thresh&&d<bestXDist-0.01){bestXDist=d;bestXDelta=r.left-dRight;hasXSnap=true}
 }
 const sx1=hasXSnap?(rawX+bestXDelta):rawX;
 const sx2=sx1+bw, scx=sx1+bw*0.5;
 const isPageCenter=Math.abs(scx-sg.pageCenterX)<=eps;
 const bcSnapX=!!(bc&&Math.abs(scx-bc.cx)<=eps);

 // 2. Y-axis snap (bubble visual_center + nearby ref top/cy/bottom + equal vertical spacing)
 const dTop=rawY, dCy=rawY+bh*0.5, dBot=rawY+bh;
 let bestYDelta=0, bestYDist=Math.max(thresh,bcThresh)+1, hasYSnap=false, eqSnap=null;
 if(bc){
  const bcDistY=Math.abs(dCy-bc.cy);
  if(bcDistY<=bcThresh){
   bestYDelta=bc.cy-dCy;
   bestYDist=bcDistY;
   hasYSnap=true;
  }
 }
 for(let i=0;i<refLen;i++){
  const r=refs[i];
  let d;
  d=Math.abs(dTop-r.top); if(d<=thresh&&d<bestYDist){bestYDist=d;bestYDelta=r.top-dTop;hasYSnap=true}
  d=Math.abs(dTop-r.bottom); if(d<=thresh&&d<bestYDist){bestYDist=d;bestYDelta=r.bottom-dTop;hasYSnap=true}
  d=Math.abs(dCy-r.cy); if(d<=thresh&&d<bestYDist){bestYDist=d;bestYDelta=r.cy-dCy;hasYSnap=true}
  d=Math.abs(dBot-r.bottom); if(d<=thresh&&d<bestYDist){bestYDist=d;bestYDelta=r.bottom-dBot;hasYSnap=true}
  d=Math.abs(dBot-r.top); if(d<=thresh&&d<bestYDist){bestYDist=d;bestYDelta=r.top-dBot;hasYSnap=true}
 }
 let upOv=null, dnOv=null, upNear=null, dnNear=null;
 for(let i=0;i<refLen;i++){
  const r=refs[i];
  const hOverlap=Math.min(sx2,r.right)>=Math.max(sx1,r.left);
  const hNear=hOverlap||(r.right>=sx1-SG_DIST_MAX_IMG_PX&&r.left<=sx2+SG_DIST_MAX_IMG_PX);
  if(!hNear)continue;
  if(r.bottom<=rawY+thresh){
   if(hOverlap&&(!upOv||r.bottom>upOv.bottom))upOv=r;
   if(!upNear||r.bottom>upNear.bottom)upNear=r;
  }else if(r.top>=rawY+bh-thresh){
   if(hOverlap&&(!dnOv||r.top<dnOv.top))dnOv=r;
   if(!dnNear||r.top<dnNear.top)dnNear=r;
  }
 }
 const upperRef=upOv||upNear, lowerRef=dnOv||dnNear;
 if(upperRef&&lowerRef){
  const avail=lowerRef.top-upperRef.bottom-bh;
  if(avail>=2&&avail<=SG_DIST_MAX_IMG_PX*2){
   const eqGap=avail*0.5;
   const targetY=upperRef.bottom+eqGap;
   const dEq=Math.abs(rawY-targetY);
   if(dEq<=thresh&&(!hasYSnap||dEq<=bestYDist+0.01)){
    bestYDist=dEq;
    bestYDelta=targetY-rawY;
    hasYSnap=true;
    eqSnap={upperRef,lowerRef,gap:eqGap};
   }
  }
 }
 const sy1=hasYSnap?(rawY+bestYDelta):rawY;
 const sy2=sy1+bh, scy=sy1+bh*0.5;
 if(!eqSnap&&upperRef&&lowerRef){
  const gTop=sy1-upperRef.bottom, gBot=lowerRef.top-sy2;
  if(gTop>=1&&gBot>=1&&gTop<=SG_DIST_MAX_IMG_PX&&Math.abs(gTop-gBot)<=eps){
   eqSnap={upperRef,lowerRef,gap:(gTop+gBot)*0.5};
  }
 }

 // 3. Collect vertical & horizontal guide lines (max 2 each)
 const vLines=[], hLines=[];
 const bcSnapY=!!(bc&&Math.abs(scy-bc.cy)<=eps);
 const bubbleCross=(bcSnapX&&bcSnapY)?{xPx:bc.cx*z,yPx:bc.cy*z}:null;
 if(isPageCenter){
  vLines.push({xPx:sg.pageCenterX*z,y1Px:sg.visTopPx,y2Px:sg.visBotPx,isGap:false});
 }
 if(bcSnapX&&vLines.length<2){
  const bxPx=bc.cx*z;
  if(!vLines.length||Math.abs(vLines[0].xPx-bxPx)>=1){
   const minT=Math.min(sy1,bc.box?bc.box[1]:sy1)-12;
   const maxB=Math.max(sy2,bc.box?bc.box[3]:sy2)+12;
   vLines.push({xPx:bxPx,y1Px:Math.max(sg.visTopPx,minT*z),y2Px:Math.min(sg.visBotPx,maxB*z),isGap:false});
  }
 }
 if(bcSnapY&&hLines.length<2){
  const byPx=bc.cy*z;
  const minL=Math.min(sx1,bc.box?bc.box[0]:sx1)-12;
  const maxR=Math.max(sx2,bc.box?bc.box[2]:sx2)+12;
  hLines.push({yPx:byPx,x1Px:Math.max(0,minL*z),x2Px:Math.min(sg.W*z,maxR*z),isGap:false});
 }
 const xChecks=[sx1,scx,sx2];
 for(let k=0;k<3&&vLines.length<2;k++){
  const xv=xChecks[k], xPx=xv*z;
  if(vLines.length&&Math.abs(vLines[0].xPx-xPx)<1)continue;
  let minT=sy1, maxB=sy2, matched=false;
  for(let i=0;i<refLen;i++){
   const r=refs[i];
   const hit=(k===1)?(Math.abs(r.cx-xv)<=eps):(Math.abs(r.left-xv)<=eps||Math.abs(r.right-xv)<=eps);
   if(hit){
    matched=true;
    if(r.top<minT)minT=r.top;
    if(r.bottom>maxB)maxB=r.bottom;
   }
  }
  if(matched){
   vLines.push({xPx,y1Px:Math.max(sg.visTopPx,minT*z),y2Px:Math.min(sg.visBotPx,maxB*z),isGap:false});
  }
 }
 const yChecks=[sy1,scy,sy2];
 for(let k=0;k<3&&hLines.length<2;k++){
  const yv=yChecks[k], yPx=yv*z;
  if(hLines.length&&Math.abs(hLines[0].yPx-yPx)<1)continue;
  let minL=sx1, maxR=sx2, matched=false;
  for(let i=0;i<refLen;i++){
   const r=refs[i];
   const hit=(k===1)?(Math.abs(r.cy-yv)<=eps):(Math.abs(r.top-yv)<=eps||Math.abs(r.bottom-yv)<=eps);
   if(hit){
    matched=true;
    if(r.left<minL)minL=r.left;
    if(r.right>maxR)maxR=r.right;
   }
  }
  if(matched){
   hLines.push({yPx,x1Px:Math.max(0,minL*z),x2Px:Math.min(sg.W*z,maxR*z),isGap:false});
  }
 }

 // 4. Collect clean distance badges (max 2, <= 350px)
 const dists=[];
 const overlapMid=(a1,a2,b1,b2,fallback)=>{
  const o1=Math.max(a1,b1), o2=Math.min(a2,b2);
  return o2>=o1?(o1+o2)*0.5:fallback;
 };
 if(eqSnap&&Math.round(eqSnap.gap)>=1&&eqSnap.gap<=SG_DIST_MAX_IMG_PX){
  const gTxt=Math.round(eqSnap.gap)+'px';
  const topMidX=overlapMid(sx1,sx2,eqSnap.upperRef.left,eqSnap.upperRef.right,scx);
  const botMidX=overlapMid(sx1,sx2,eqSnap.lowerRef.left,eqSnap.lowerRef.right,scx);
  dists.push({xPx:topMidX*z,yPx:((eqSnap.upperRef.bottom+sy1)*0.5)*z,text:gTxt,axis:'v',aPx:eqSnap.upperRef.bottom*z,bPx:sy1*z});
  dists.push({xPx:botMidX*z,yPx:((sy2+eqSnap.lowerRef.top)*0.5)*z,text:gTxt,axis:'v',aPx:sy2*z,bPx:eqSnap.lowerRef.top*z});
 }else{
  let topG=null, botG=null, leftG=null, rightG=null;
  for(let i=0;i<refLen;i++){
   const r=refs[i];
   const hOv=Math.min(sx2,r.right)>=Math.max(sx1,r.left);
   const vOv=Math.min(sy2,r.bottom)>=Math.max(sy1,r.top);
   const xAlign=Math.abs(r.left-sx1)<=eps||Math.abs(r.right-sx2)<=eps||Math.abs(r.cx-scx)<=eps;
   const yAlign=Math.abs(r.top-sy1)<=eps||Math.abs(r.bottom-sy2)<=eps||Math.abs(r.cy-scy)<=eps;
   if(hOv||xAlign){
    const gt=sy1-r.bottom;
    if(gt>=1&&gt<=SG_DIST_MAX_IMG_PX&&(!topG||gt<topG.gap)){
     topG={gap:gt,midX:overlapMid(sx1,sx2,r.left,r.right,scx),a:r.bottom,b:sy1};
    }
    const gb=r.top-sy2;
    if(gb>=1&&gb<=SG_DIST_MAX_IMG_PX&&(!botG||gb<botG.gap)){
     botG={gap:gb,midX:overlapMid(sx1,sx2,r.left,r.right,scx),a:sy2,b:r.top};
    }
   }
   if(vOv||yAlign){
    const gl=sx1-r.right;
    if(gl>=1&&gl<=SG_DIST_MAX_IMG_PX&&(!leftG||gl<leftG.gap)){
     leftG={gap:gl,midY:overlapMid(sy1,sy2,r.top,r.bottom,scy),a:r.right,b:sx1};
    }
    const gr=r.left-sx2;
    if(gr>=1&&gr<=SG_DIST_MAX_IMG_PX&&(!rightG||gr<rightG.gap)){
     rightG={gap:gr,midY:overlapMid(sy1,sy2,r.top,r.bottom,scy),a:sx2,b:r.left};
    }
   }
  }
  const vMin=Math.min(topG?topG.gap:Infinity,botG?botG.gap:Infinity);
  const hMin=Math.min(leftG?leftG.gap:Infinity,rightG?rightG.gap:Infinity);
  const useV=(vMin<Infinity)&&(
   hMin===Infinity||
   (vLines.length>0&&hLines.length===0)||
   (vLines.length===hLines.length&&vMin<=hMin)||
   (vLines.length>0&&hLines.length>0&&vMin<=hMin)
  );
  if(useV){
   if(topG)dists.push({xPx:topG.midX*z,yPx:((topG.a+topG.b)*0.5)*z,text:Math.round(topG.gap)+'px',axis:'v',aPx:topG.a*z,bPx:topG.b*z});
   if(botG)dists.push({xPx:botG.midX*z,yPx:((botG.a+botG.b)*0.5)*z,text:Math.round(botG.gap)+'px',axis:'v',aPx:botG.a*z,bPx:botG.b*z});
  }else if(hMin<Infinity){
   if(leftG)dists.push({xPx:((leftG.a+leftG.b)*0.5)*z,yPx:leftG.midY*z,text:Math.round(leftG.gap)+'px',axis:'h',aPx:leftG.a*z,bPx:leftG.b*z});
   if(rightG)dists.push({xPx:((rightG.a+rightG.b)*0.5)*z,yPx:rightG.midY*z,text:Math.round(rightG.gap)+'px',axis:'h',aPx:rightG.a*z,bPx:rightG.b*z});
  }
 }
 for(let i=0;i<dists.length;i++){
  const d=dists[i];
  if(d.axis==='v'&&vLines.length<2){
   let dup=false;
   for(let j=0;j<vLines.length;j++){if(Math.abs(vLines[j].xPx-d.xPx)<2){dup=true;break}}
   if(!dup)vLines.push({xPx:d.xPx,y1Px:d.aPx,y2Px:d.bPx,isGap:true});
  }else if(d.axis==='h'&&hLines.length<2){
   let dup=false;
   for(let j=0;j<hLines.length;j++){if(Math.abs(hLines[j].yPx-d.yPx)<2){dup=true;break}}
   if(!dup)hLines.push({yPx:d.yPx,x1Px:d.aPx,x2Px:d.bPx,isGap:true});
  }
 }

 renderSmartGuides(vLines,hLines,dists,isPageCenter,sg,bubbleCross);
 return {x:sx1,y:sy1};
}
function computeGroupUnionBox(items){
 let minX=Infinity,minY=Infinity,maxX=-Infinity,maxY=-Infinity;
 for(let i=0;i<items.length;i++){
  const r=(items[i].textMode&&items[i].startRect)?items[i].startRect:items[i].startBox;
  if(r[0]<minX)minX=r[0];
  if(r[1]<minY)minY=r[1];
  if(r[2]>maxX)maxX=r[2];
  if(r[3]>maxY)maxY=r[3];
 }
 return [minX,minY,maxX,maxY];
}
function isSmartMoveDrag(d){
 if(!d)return false;
 return (d.kind==='moveText'&&!d.handle)||(d.kind==='moveBox'&&!d.handle)||d.kind==='moveGroup'||d.kind==='altDuplicate'||d.kind==='ovMove';
}
function cancelMoveDragRaf(){
 if(moveDragRafId){cancelAnimationFrame(moveDragRafId);moveDragRafId=0}
 pendingMoveEv=null;
}
function scheduleMoveDragFrame(clientX,clientY,ctrlKey){
 pendingMoveEv={clientX,clientY,ctrlKey:!!ctrlKey};
 if(!moveDragRafId)moveDragRafId=requestAnimationFrame(flushMoveDragFrame);
}
function applyFastBubbleTranslate(node,b,x,y,syncObj){
 if(!node)return;
 if(syncObj&&!syncObj.syncedPlacement){
  syncObj.syncedPlacement=true;
  syncObj.dragBaseX=x;
  syncObj.dragBaseY=y;
  applyLiveBubbleNodeStyle(node,b);
  node.classList.add('is-dragging');
  return;
 }
 if(syncObj&&typeof syncObj.dragBaseX==='number'){
  const dxPx=(x-syncObj.dragBaseX)*zoom;
  const dyPx=(y-syncObj.dragBaseY)*zoom;
  const rotDeg=bubbleRotation(b);
  node.style.transform=Math.abs(rotDeg)>=0.01
   ? ('translate3d('+dxPx.toFixed(2)+'px,'+dyPx.toFixed(2)+'px,0) rotate('+rotDeg+'deg)')
   : ('translate3d('+dxPx.toFixed(2)+'px,'+dyPx.toFixed(2)+'px,0)');
  return;
 }
 node.style.left=(x*zoom)+'px';
 node.style.top=(y*zoom)+'px';
}
function commitDragTranslate(d){
 if(!d)return;
 const restoreBubbleNode=(node,b)=>{
  if(!node||!b)return;
  node.classList.remove('is-dragging');
  const l=b.text_layer||{}, textMode=isTextTransform(b);
  const rect=textMode?bounds(b):b.box;
  const rotDeg=bubbleRotation(b);
  node.style.left=(rect[0]*zoom)+'px';
  node.style.top=(rect[1]*zoom)+'px';
  node.style.transform=Math.abs(rotDeg)>=0.01?('rotate('+rotDeg+'deg)'):'';
 };
 if((d.kind==='moveText'||d.kind==='moveBox')&&!d.handle&&d.node){
  restoreBubbleNode(d.node,bubble());
 }else if(d.kind==='moveGroup'&&Array.isArray(d.items)){
  for(let i=0;i<d.items.length;i++)restoreBubbleNode(d.items[i].node,d.items[i].b);
 }else if(d.kind==='ovMove'&&d.node&&d.ov){
  d.node.classList.remove('is-dragging');
  applyOverlayNodeStyle(d.node,d.ov);
 }
}
function flushMoveDragFrame(){
 if(moveDragRafId){cancelAnimationFrame(moveDragRafId);moveDragRafId=0}
 const ev=pendingMoveEv;
 pendingMoveEv=null;
 if(!drag||!ev||!isSmartMoveDrag(drag))return;
 const sg=drag.sg;
 if(!sg)return;
 drag.lastClientX=ev.clientX;
 drag.lastClientY=ev.clientY;
 drag.lastCtrlKey=ev.ctrlKey;
 if(textBar&&textBar.classList.contains('visible'))textBar.classList.add('dragging-hide');
 const px=(ev.clientX-sg.stageLeft)*sg.invZoom;
 const py=(ev.clientY-sg.stageTop)*sg.invZoom;
 const rawDx=px-drag.p[0], rawDy=py-drag.p[1];
 const W=sg.W, H=sg.H;

 if(drag.kind==='moveText'){
  const b=bubble();if(!b)return;
  const [rx,ry,rr,rb]=drag.rect;
  const bw=rr-rx, bh=rb-ry;
  const [cx,cy]=softClampTranslate(rx+rawDx,ry+rawDy,bw,bh,W,H);
  const sn=solveSmartGuides(cx,cy,bw,bh,sg,ev.ctrlKey);
  const [fx,fy,fr,fb]=softClampTranslate(sn.x,sn.y,bw,bh,W,H);
  const rect=[fx,fy,fr,fb];
  const l=b.text_layer||(b.text_layer={});
  l.editor_box=rect;l.box=rect;
  applyFastBubbleTranslate(drag.node,b,fx,fy,drag);
  updateCoordInfo();
  return;
 }
 if(drag.kind==='moveBox'){
  const b=bubble();if(!b)return;
  const [rx,ry,rr,rb]=drag.rect;
  const bw=rr-rx, bh=rb-ry;
  const [cx,cy]=softClampTranslate(rx+rawDx,ry+rawDy,bw,bh,W,H);
  const sn=solveSmartGuides(cx,cy,bw,bh,sg,ev.ctrlKey);
  const [fx,fy]=softClampTranslate(sn.x,sn.y,bw,bh,W,H);
  const nx=Math.round(fx), ny=Math.round(fy);
  b.box=[nx,ny,nx+Math.round(bw),ny+Math.round(bh)];
  applyFastBubbleTranslate(drag.node,b,nx,ny,drag);
  updateCoordInfo();
  return;
 }
 if(drag.kind==='moveGroup'){
  if(Math.hypot(rawDx,rawDy)>=1.5)drag.moved=true;
  const [gx0,gy0,gx1,gy1]=drag.groupBox;
  const gw=gx1-gx0, gh=gy1-gy0;
  const [cgx,cgy]=softClampTranslate(gx0+rawDx,gy0+rawDy,gw,gh,W,H);
  const sn=solveSmartGuides(cgx,cgy,gw,gh,sg,ev.ctrlKey);
  const effDx=sn.x-gx0, effDy=sn.y-gy0;
  for(let i=0;i<drag.items.length;i++){
   const item=drag.items[i];
   if(item.textMode&&item.startRect){
    const [rx0,ry0,rx1,ry1]=item.startRect;
    const movedRect=softClampTranslate(rx0+effDx,ry0+effDy,rx1-rx0,ry1-ry0,W,H);
    item.b.text_layer=item.b.text_layer||{};
    item.b.text_layer.editor_box=movedRect;
    item.b.text_layer.box=movedRect;
    applyFastBubbleTranslate(item.node,item.b,movedRect[0],movedRect[1],item);
   }else{
    const [bx0,by0,bx1,by1]=item.startBox;
    const [nx,ny]=softClampTranslate(bx0+effDx,by0+effDy,bx1-bx0,by1-by0,W,H);
    const rx=Math.round(nx), ry=Math.round(ny);
    item.b.box=[rx,ry,rx+Math.round(bx1-bx0),ry+Math.round(by1-by0)];
    applyFastBubbleTranslate(item.node,item.b,rx,ry,item);
   }
  }
  updateCoordInfo();
  return;
 }
 if(drag.kind==='altDuplicate'){
  if(Math.hypot(rawDx,rawDy)>=1.5)drag.moved=true;
  const [gx0,gy0,gx1,gy1]=drag.groupBox;
  const gw=gx1-gx0, gh=gy1-gy0;
  const [cgx,cgy]=softClampTranslate(gx0+rawDx,gy0+rawDy,gw,gh,W,H);
  const sn=solveSmartGuides(cgx,cgy,gw,gh,sg,ev.ctrlKey);
  const effDx=sn.x-gx0, effDy=sn.y-gy0;
  for(let i=0;i<drag.items.length;i++){
   const item=drag.items[i];
   const [bx0,by0,bx1,by1]=item.startBox;
   const [nbx0,nby0]=softClampTranslate(bx0+effDx,by0+effDy,bx1-bx0,by1-by0,W,H);
   const rx=Math.round(nbx0), ry=Math.round(nby0);
   item.clone.box=[rx,ry,rx+Math.round(bx1-bx0),ry+Math.round(by1-by0)];
   let dispX=rx, dispY=ry;
   if(item.textMode&&item.startRect){
    const [rx0,ry0,rx1,ry1]=item.startRect;
    const movedRect=softClampTranslate(rx0+effDx,ry0+effDy,rx1-rx0,ry1-ry0,W,H);
    item.clone.text_layer=item.clone.text_layer||{};
    item.clone.text_layer.editor_box=movedRect;
    item.clone.text_layer.box=movedRect;
    dispX=movedRect[0];dispY=movedRect[1];
   }
   applyFastBubbleTranslate(item.ghostEl,item.clone,dispX,dispY,item);
  }
  return;
 }
 if(drag.kind==='ovMove'){
  if(Math.hypot(rawDx,rawDy)>=0.5)drag.moved=true;
  const bw=Number(drag.ov.width||100), bh=Number(drag.ov.height||100);
  const [cx,cy]=softClampTranslate(drag.startX+rawDx,drag.startY+rawDy,bw,bh,W,H);
  const sn=solveSmartGuides(cx,cy,bw,bh,sg,ev.ctrlKey);
  const [nx,ny]=softClampTranslate(sn.x,sn.y,bw,bh,W,H);
  drag.ov.x=Math.round(nx*100)/100;
  drag.ov.y=Math.round(ny*100)/100;
  if(drag.node){
   if(!drag.ovBaseInit){
    drag.ovBaseInit=true;
    drag.ovBaseX=drag.ov.x;
    drag.ovBaseY=drag.ov.y;
    drag.node.style.left=(drag.ov.x*zoom)+'px';
    drag.node.style.top=(drag.ov.y*zoom)+'px';
    drag.node.classList.add('is-dragging');
   }else{
    const dxPx=(drag.ov.x-drag.ovBaseX)*zoom;
    const dyPx=(drag.ov.y-drag.ovBaseY)*zoom;
    const rotDeg=Number(drag.ov.rotation||0);
    drag.node.style.transform=Math.abs(rotDeg)>=0.01
     ? ('translate3d('+dxPx.toFixed(2)+'px,'+dyPx.toFixed(2)+'px,0) rotate('+rotDeg+'deg)')
     : ('translate3d('+dxPx.toFixed(2)+'px,'+dyPx.toFixed(2)+'px,0)');
   }
  }
  return;
 }
}
let drag=null;
const point=e=>{let r=$('stage').getBoundingClientRect();return [(e.clientX-r.left)/zoom,(e.clientY-r.top)/zoom]};
$('viewport').onpointerdown=e=>{
 if(busy||!page())return;
 lastPointer={x:e.clientX,y:e.clientY};
 if(spaceHeld&&e.button===0){
  e.preventDefault();
  e.stopPropagation();
  drag={kind:'pan',p:[e.clientX,e.clientY],sx:$('viewport').scrollLeft,sy:$('viewport').scrollTop,viaSpace:true};
  updateCursor(e);
  $('viewport').setPointerCapture(e.pointerId);
  return;
 }
 if(gradDragPickMode){
  if(e.button===2){e.preventDefault();e.stopPropagation();exitGradDragPicker(true);return}
  if(e.button===0){
   e.preventDefault();e.stopPropagation();
   const stRect=$('stage').getBoundingClientRect();
   const sx0=e.clientX-stRect.left, sy0=e.clientY-stRect.top;
   gradDragSession={pointerId:e.pointerId,stageLeft:stRect.left,stageTop:stRect.top,invZoom:1/zoom,sx0,sy0,sx1:sx0,sy1:sy0};
   scheduleGradPickGuide(sx0,sy0);
   try{$('viewport').setPointerCapture(e.pointerId)}catch{}
   return;
  }
  return;
 }
 if(e.altKey&&!altHeld&&canUseAltEyedropper(e.target)){
  altHeld=true;altPicked=false;altPickedTarget=null;altLastHex='';
  syncEyedropperUi();
 }
 if(isEyedropperActive()){
  if(e.button===2){e.preventDefault();e.stopPropagation();cancelEyedropper();return}
  if(e.button===0){
   const targetKey=activeEyedropTarget();
   const sample=sampleCanvasAt(e.clientX,e.clientY,false);
   e.preventDefault();e.stopPropagation();
   if(sample){
    applyEyedropSample(targetKey,sample.hex,false,false);
    eyedropDrag={pointerId:e.pointerId,mode:eyedropMode==='button'?'button':'alt',target:targetKey,lastHex:sample.hex};
    if(eyedropDrag.mode==='alt'){altPicked=true;altPickedTarget=targetKey;altLastHex=sample.hex}
    try{$('viewport').setPointerCapture(e.pointerId)}catch{}
    scheduleLoupeUpdate();
   }
   return;
  }
 }
 let target=e.target.closest('.bubble');
 if(inlineEditId){
  if(target&&target.dataset.id===inlineEditId&&e.button===0&&!e.altKey&&!e.ctrlKey&&!e.metaKey){
   return;
  }
  exitInlineSelectMode();
 }else if(textSel&&textSel.source==='thai'&&e.button===0&&!e.altKey){
  clearTextSelection();
 }
 if(cropMode&&page()&&cropRect){
  if(e.button!==0)return;
  const ch=e.target.closest('.crop-handle')?.dataset.cropHandle||'';
  const inside=!!e.target.closest('#cropBox');
  if(ch||inside){
   const stRect=$('stage').getBoundingClientRect(),invZoom=1/zoom;
   const startPt=[(e.clientX-stRect.left)*invZoom,(e.clientY-stRect.top)*invZoom];
   drag={kind:'crop',handle:ch,startPt,startRect:[...cropRect],stageLeft:stRect.left,stageTop:stRect.top,invZoom,W:page().width,H:page().height};
   cropBox?.classList.add('dragging');
   document.body.classList.add('crop-dragging');
   e.preventDefault();
   $('viewport').setPointerCapture(e.pointerId);return;
  }
  drag={kind:'pan',p:[e.clientX,e.clientY],sx:$('viewport').scrollLeft,sy:$('viewport').scrollTop};
  $('viewport').setPointerCapture(e.pointerId);return;
 }
 if(brushMode&&!maskEdit&&!cropMode&&!drawFrame){
  if(e.button!==0)return;
  e.preventDefault();
  const c=$('paint'), pg=page();
  if(c&&pg){ensurePaintCanvasSize(pg);c.style.opacity='1'}
  const stRect=$('stage').getBoundingClientRect(),invZoom=1/zoom;
  const pt=[(e.clientX-stRect.left)*invZoom,(e.clientY-stRect.top)*invZoom];
  drag={kind:'brushPaint',points:[pt],size:brushSize,color:brushColor,stageLeft:stRect.left,stageTop:stRect.top,invZoom,lastDrawn:null};
  pendingBrushPoints=[pt];
  document.body.classList.add('brush-painting');
  updateCursor(e,true);
  scheduleBrushPaintFrame();
  $('viewport').setPointerCapture(e.pointerId);return;
 }
 if(eraserMode&&!maskEdit&&!cropMode&&!drawFrame){
  if(e.button!==0)return;
  e.preventDefault();
  const c=$('paint'), pg=page();
  if(c&&pg){ensurePaintCanvasSize(pg);c.style.opacity='1'}
  const stRect=$('stage').getBoundingClientRect(),invZoom=1/zoom;
  const pt=[(e.clientX-stRect.left)*invZoom,(e.clientY-stRect.top)*invZoom];
  drag={kind:'eraserPaint',points:[pt],size:brushSize,stageLeft:stRect.left,stageTop:stRect.top,invZoom,lastDrawn:null};
  pendingEraserPoints=[pt];
  document.body.classList.add('eraser-painting');
  updateCursor(e,true);
  scheduleEraserPaintFrame();
  try{$('viewport').setPointerCapture(e.pointerId)}catch{}
  return;
 }
 if(maskEdit&&hasMaskTarget()&&!(samplingPixel&&!spaceHeld)&&!drawFrame){
  if(e.button!==0)return;
  if(maskPreviewOn){
   maskPreviewOn=false;
   if(!restoreLocalMaskDraft())image();
   bars();
  }
  if($('paint').dataset.ready!=='yes'&&$('paint').dataset.ready!=='loading')return;
  const stRect=$('stage').getBoundingClientRect(),invZoom=1/zoom;
  const p=[(e.clientX-stRect.left)*invZoom,(e.clientY-stRect.top)*invZoom];
  drag={kind:'maskPaint',points:[p],radius:+$('radius').value,erase,stageLeft:stRect.left,stageTop:stRect.top,invZoom,lastDrawn:null};
  pendingPoints=[p];
  document.body.classList.add('mask-painting');
  updateCursor(e,true);
  scheduleMaskPaintFrame();
  $('viewport').setPointerCapture(e.pointerId);return
 }
 let p=point(e);
 if(maskEdit&&samplingPixel&&!spaceHeld){
  samplingPixel=false;
  const isFh=!!maskFreehand, bid=isFh?FREEHAND_MASK_ID:id;
  const pickPayload=isFh?{id:FREEHAND_MASK_ID,bubble_id:'',freehand:true,point:p}:{id:bid,bubble_id:bid,freehand:false,point:p};
  run(async()=>{const result=await api(key+'/page/'+n+'/pick_color',pickPayload);$('solidColor').value=rgb(result.color);$('maskMethod').value='solid';info('เลือกสีพื้น '+rgb(result.color),'','success')});return
 }
 if(drawFrame){
  drag={kind:'draw',start:p,end:p};
  ensurePaintCanvasSize(page());
  $('viewport').setPointerCapture(e.pointerId);return
 }
 if(typeMode&&!maskEdit&&!cropMode&&!brushMode&&!eraserMode&&!drawFrame){
  if(e.button!==0)return;
  if(typeEditor&&e.target&&e.target.closest?.('.type-inline-editor')){
   return;
  }
  e.preventDefault();
  if(target){
   const tid=target.dataset.id;
   run(async()=>{
    if(typeEditor&&typeEditor.id!==tid)await closeTypeEditor(true);
    await openTypeEditorForBubble(tid);
   });
   return;
  }
  if(typeEditor){
   run(()=>closeTypeEditor(true));
   return;
  }
  if(e.target?.closest?.('#stage')){
   const [px,py]=p;
   run(()=>createTypeBoxAtPoint(px,py));
   return;
  }
  drag={kind:'pan',p:[e.clientX,e.clientY],sx:$('viewport').scrollLeft,sy:$('viewport').scrollTop};
  $('viewport').setPointerCapture(e.pointerId);
  return;
 }
 if(target){
  if(selectedOverlayId)clearOverlaySelection(true);
  const tid=target.dataset.id;
  if((e.ctrlKey||e.metaKey)&&e.button===0){
   e.preventDefault();
   run(()=>selectBubble(tid,true));
   return;
  }
  const handleEl=e.target.closest('.handle');
  const rotEl=e.target.closest('.rot-zone');
  if(e.altKey&&e.button===0&&!handleEl&&!rotEl&&canUseAltDuplicate()){
   e.preventDefault();
   if(!isBubbleSelected(tid))selectBubble(tid,false);
   const sources=getSelectedBubbles();
   if(!sources.length)return;
   const ov=$('overlay'), showText=!maskEdit&&(view==='thai'||compareOriginal);
   const cloneItems=sources.map((src,idx)=>{
    const clone=JSON.parse(JSON.stringify(src));
    clone.id='__dup_tmp_'+idx;
    const textMode=isTextTransform(src);
    const startRect=textMode?bounds(src):null;
    const ghostEl=createBubbleElement(clone,idx,showText,true);
    ov.append(ghostEl);
    return {sourceId:src.id,clone,ghostEl,textMode,startBox:[...src.box],startRect};
   });
   document.body.classList.add('alt-dup-dragging');
   cancelMoveDragRaf();hideSmartGuides();
   const sg=buildSmartGuideSession(null,null);
   const p0=sg?[(e.clientX-sg.stageLeft)*sg.invZoom,(e.clientY-sg.stageTop)*sg.invZoom]:p;
   drag={kind:'altDuplicate',p:p0,items:cloneItems,groupBox:computeGroupUnionBox(cloneItems),moved:false,sg};
   $('viewport').setPointerCapture(e.pointerId);
   return;
  }
  if(!isBubbleSelected(tid)){run(()=>selectBubble(tid,false));return}
  if(!move){
   if(selectedIds.size>1)run(()=>selectBubble(tid,false));
   return;
  }
  const targets=getSelectedBubbles();
  if(targets.length>1&&!handleEl&&!rotEl){
   const ov=$('overlay');
   const before=captureGroupProps(targets);
   const items=targets.map(tb=>{
    const textMode=isTextTransform(tb);
    const node=ov?.querySelector('.bubble[data-id="'+CSS.escape(tb.id)+'"]');
    return {
     b:tb,
     node,
     textMode,
     startBox:[...tb.box],
     startRect:textMode?bounds(tb):null
    };
   });
   cancelMoveDragRaf();hideSmartGuides();
   const sg=buildSmartGuideSession(new Set(targets.map(tb=>tb.id)),null);
   const p0=sg?[(e.clientX-sg.stageLeft)*sg.invZoom,(e.clientY-sg.stageTop)*sg.invZoom]:p;
   drag={kind:'moveGroup',p:p0,clickedId:tid,moved:false,before,items,groupBox:computeGroupUnionBox(items),sg};
   $('viewport').setPointerCapture(e.pointerId);
   return;
  }
  if(tid!==id){setSingleSelection(tid);syncSelectionVisuals([tid])}
  let b=bubble(), before=captureTransform(b);
  if(!handleEl&&rotEl&&b){
   const textMode=isTextTransform(b);
   let rect=textMode?bounds(b):b.box, cx=(rect[0]+rect[2])/2, cy=(rect[1]+rect[3])/2;
   let startAngle=Math.atan2(p[1]-cy,p[0]-cx)*180/Math.PI;
   const baseRot=bubbleRotation(b);
   const node=$('overlay')?.querySelector('.bubble[data-id="'+CSS.escape(b.id)+'"]');
   drag={kind:'rotate',cx,cy,startAngle,baseRot,lastRot:baseRot,moved:false,before,node,rotEl,textMode};
   node?.classList.add('rotating');
   rotEl.classList.add('active-rot');
   $('viewport').setPointerCapture(e.pointerId);return
  }
  const hName=handleEl?.dataset.handle||'';
  if(isTextTransform(b)){
   if(!hName){
    cancelMoveDragRaf();hideSmartGuides();
    const sg=buildSmartGuideSession(new Set([b.id]),null,b);
    const p0=sg?[(e.clientX-sg.stageLeft)*sg.invZoom,(e.clientY-sg.stageTop)*sg.invZoom]:p;
    const node=$('overlay')?.querySelector('.bubble[data-id="'+CSS.escape(b.id)+'"]');
    drag={kind:'moveText',handle:'',p:p0,rect:bounds(b),size:layer().font_size||24,before,node,sg,activeBubbleId:b.id};
   }else{
    drag={kind:'moveText',handle:hName,p,rect:bounds(b),size:layer().font_size||24,before};
   }
  }else{
   if(!hName){
    cancelMoveDragRaf();hideSmartGuides();
    const sg=buildSmartGuideSession(new Set([b.id]),null);
    const p0=sg?[(e.clientX-sg.stageLeft)*sg.invZoom,(e.clientY-sg.stageTop)*sg.invZoom]:p;
    const node=$('overlay')?.querySelector('.bubble[data-id="'+CSS.escape(b.id)+'"]');
    drag={kind:'moveBox',handle:'',p:p0,rect:[...b.box],before,node,sg};
   }else{
    drag={kind:'moveBox',handle:hName,p,rect:[...b.box],before};
   }
  }
 }else{
  const ovEl=e.target.closest('.img-overlay');
  if(ovEl&&!maskEdit&&!cropMode&&!brushMode&&!eraserMode&&!drawFrame){
   const oid=ovEl.dataset.oid;
   const ov=overlayById(oid);
   if(ov){
    e.preventDefault();
    if(selectedOverlayId!==oid)selectOverlay(oid,false);
    if(!move){return}
    const ovHandleEl=e.target.closest('.ov-handle');
    const ovRotEl=e.target.closest('.ov-rot-zone');
    const before=captureOverlaySnap(ov);
    if(!ovHandleEl&&ovRotEl){
     const cx=Number(ov.x||0)+Number(ov.width||100)/2;
     const cy=Number(ov.y||0)+Number(ov.height||100)/2;
     const startAngle=Math.atan2(p[1]-cy,p[0]-cx)*180/Math.PI;
     const baseRot=Number(ov.rotation||0);
     drag={kind:'ovRotate',oid,ov,node:ovEl,rotEl:ovRotEl,cx,cy,startAngle,baseRot,lastRot:baseRot,moved:false,before};
     ovEl.classList.add('rotating');
     ovRotEl.classList.add('active-rot');
     $('overlayBar')?.classList.add('dragging-hide');
     $('viewport').setPointerCapture(e.pointerId);return;
    }
    if(ovHandleEl){
     const hName=ovHandleEl.dataset.ovHandle||'se';
     const sw=Math.max(8,Number(ov.width||100)), sh=Math.max(8,Number(ov.height||100));
     drag={kind:'ovResize',oid,ov,node:ovEl,handle:hName,p,startX:Number(ov.x||0),startY:Number(ov.y||0),startW:sw,startH:sh,aspect:sw/sh,rot:Number(ov.rotation||0),moved:false,before};
     $('overlayBar')?.classList.add('dragging-hide');
     $('viewport').setPointerCapture(e.pointerId);return;
    }
    cancelMoveDragRaf();hideSmartGuides();
    const sg=buildSmartGuideSession(null,new Set([oid]));
    const p0=sg?[(e.clientX-sg.stageLeft)*sg.invZoom,(e.clientY-sg.stageTop)*sg.invZoom]:p;
    drag={kind:'ovMove',oid,ov,node:ovEl,p:p0,startX:Number(ov.x||0),startY:Number(ov.y||0),moved:false,before,sg};
    $('overlayBar')?.classList.add('dragging-hide');
    $('viewport').setPointerCapture(e.pointerId);return;
   }
  }
  if(selectedOverlayId)clearOverlaySelection(true);
  drag={kind:'pan',p:[e.clientX,e.clientY],sx:$('viewport').scrollLeft,sy:$('viewport').scrollTop};
 }
 $('viewport').setPointerCapture(e.pointerId)
};
$('viewport').onpointermove=e=>{
 if(drag?.kind==='crop'){
  const curX=(e.clientX-drag.stageLeft)*drag.invZoom;
  const curY=(e.clientY-drag.stageTop)*drag.invZoom;
  const dx=curX-drag.startPt[0], dy=curY-drag.startPt[1];
  const W=drag.W, H=drag.H, h=drag.handle;
  let [x1,y1,x2,y2]=drag.startRect;
  if(!h){
   const bw=x2-x1, bh=y2-y1;
   const minX=Math.min(0,W-bw)-MAX_CROP_PX, maxX=Math.max(W-bw,0)+MAX_CROP_PX;
   const minY=Math.min(0,H-bh)-MAX_CROP_PX, maxY=Math.max(H-bh,0)+MAX_CROP_PX;
   const nx1=Math.max(minX,Math.min(maxX,x1+dx));
   const ny1=Math.max(minY,Math.min(maxY,y1+dy));
   x1=nx1;y1=ny1;x2=nx1+bw;y2=ny1+bh;
  }else{
   if(h.includes('w'))x1=Math.max(x2-MAX_CROP_PX,Math.min(x2-MIN_CROP_PX,x1+dx));
   if(h.includes('e'))x2=Math.min(x1+MAX_CROP_PX,Math.max(x1+MIN_CROP_PX,x2+dx));
   if(h.includes('n'))y1=Math.max(y2-MAX_CROP_PX,Math.min(y2-MIN_CROP_PX,y1+dy));
   if(h.includes('s'))y2=Math.min(y1+MAX_CROP_PX,Math.max(y1+MIN_CROP_PX,y2+dy));
  }
  cropRect=[x1,y1,x2,y2];
  scheduleCropRender();
  return;
 }
 if(drag?.kind==='brushPaint'){
  cursorPoint=[e.clientX,e.clientY];
  if(!cursorRafId)cursorRafId=requestAnimationFrame(syncCursorTransform);
  const coalesced=e.getCoalescedEvents?.();
  const list=(coalesced&&coalesced.length)?coalesced:[e];
  let prev=drag.points[drag.points.length-1];
  for(let i=0;i<list.length;i++){
   const ev=list[i];
   const nx=(ev.clientX-drag.stageLeft)*drag.invZoom;
   const ny=(ev.clientY-drag.stageTop)*drag.invZoom;
   if(prev&&Math.hypot(nx-prev[0],ny-prev[1])<0.75)continue;
   const pt=[nx,ny];
   drag.points.push(pt);
   pendingBrushPoints.push(pt);
   prev=pt;
  }
  if(pendingBrushPoints.length)scheduleBrushPaintFrame();
  return;
 }
 if(drag?.kind==='eraserPaint'){
  cursorPoint=[e.clientX,e.clientY];
  if(!cursorRafId)cursorRafId=requestAnimationFrame(syncCursorTransform);
  const coalesced=e.getCoalescedEvents?.();
  const list=(coalesced&&coalesced.length)?coalesced:[e];
  let prev=drag.points[drag.points.length-1];
  for(let i=0;i<list.length;i++){
   const ev=list[i];
   const nx=(ev.clientX-drag.stageLeft)*drag.invZoom;
   const ny=(ev.clientY-drag.stageTop)*drag.invZoom;
   if(prev&&Math.hypot(nx-prev[0],ny-prev[1])<0.75)continue;
   const pt=[nx,ny];
   drag.points.push(pt);
   pendingEraserPoints.push(pt);
   prev=pt;
  }
  if(pendingEraserPoints.length)scheduleEraserPaintFrame();
  return;
 }
 if(drag?.kind==='maskPaint'){
  cursorPoint=[e.clientX,e.clientY];
  if(!cursorRafId)cursorRafId=requestAnimationFrame(syncCursorTransform);
  const coalesced=e.getCoalescedEvents?.();
  const list=(coalesced&&coalesced.length)?coalesced:[e];
  let prev=drag.points[drag.points.length-1];
  for(let i=0;i<list.length;i++){
   const ev=list[i];
   const nx=(ev.clientX-drag.stageLeft)*drag.invZoom;
   const ny=(ev.clientY-drag.stageTop)*drag.invZoom;
   if(prev&&Math.hypot(nx-prev[0],ny-prev[1])<0.75)continue;
   const pt=[nx,ny];
   drag.points.push(pt);
   pendingPoints.push(pt);
   prev=pt;
  }
  if(pendingPoints.length)scheduleMaskPaintFrame();
  return;
 }
 if(gradDragSession&&gradDragSession.pointerId===e.pointerId){
  scheduleGradPickGuide(e.clientX-gradDragSession.stageLeft,e.clientY-gradDragSession.stageTop);
  return;
 }
 if(eyedropDrag&&eyedropDrag.pointerId===e.pointerId){
  lastPointer={x:e.clientX,y:e.clientY};
  const sample=sampleCanvasAt(e.clientX,e.clientY,true);
  if(sample){
   eyedropDrag.lastHex=sample.hex;
   applyEyedropSample(eyedropDrag.target,sample.hex,false,false);
   if(eyedropDrag.mode==='alt'){altPicked=true;altPickedTarget=eyedropDrag.target;altLastHex=sample.hex}
  }
  scheduleLoupeUpdate();
  return;
 }
 if(drag?.kind==='pan'){
  cursorPoint=[e.clientX,e.clientY];
  const v=$('viewport');
  v.scrollLeft=drag.sx+drag.p[0]-e.clientX;
  v.scrollTop=drag.sy+drag.p[1]-e.clientY;
  return;
 }
 if(gradDragPickMode)return;
 if(isSmartMoveDrag(drag)){
  scheduleMoveDragFrame(e.clientX,e.clientY,e.ctrlKey);
  return;
 }
 updateCursor(e);if(!drag){scheduleRotNearProximity(e.clientX,e.clientY);return}let p=point(e);
 if(drag.kind==='draw'){
  drag.end=p;let c=$('paint'),ctx=c.getContext('2d');
  ctx.clearRect(0,0,c.width,c.height);
  let x=Math.min(drag.start[0],p[0]),y=Math.min(drag.start[1],p[1]),w=Math.abs(p[0]-drag.start[0]),h=Math.abs(p[1]-drag.start[1]);
  ctx.save();
  if(paintScaleX!==1||paintScaleY!==1)ctx.scale(paintScaleX,paintScaleY);
  ctx.fillStyle='rgba(59,130,246,0.16)';ctx.fillRect(x,y,w,h);
  ctx.strokeStyle='#3B82F6';ctx.lineWidth=Math.max(2,2/zoom);ctx.setLineDash([8,4]);ctx.strokeRect(x,y,w,h);
  ctx.restore();
  return
 }
 if(textBar&&textBar.classList.contains('visible'))textBar.classList.add('dragging-hide');
 if(drag.kind==='altDuplicate'){
  const dx=p[0]-drag.p[0], dy=p[1]-drag.p[1];
  if(Math.hypot(dx,dy)>=1.5)drag.moved=true;
  const W=page().width, H=page().height;
  for(const item of drag.items){
   const [bx0,by0,bx1,by1]=item.startBox;
   const [nbx0,nby0,nbx1,nby1]=softClampTranslate(bx0+dx,by0+dy,bx1-bx0,by1-by0,W,H);
   item.clone.box=[Math.round(nbx0),Math.round(nby0),Math.round(nbx1),Math.round(nby1)];
   if(item.textMode&&item.startRect){
    const [rx0,ry0,rx1,ry1]=item.startRect;
    const movedRect=softClampTranslate(rx0+dx,ry0+dy,rx1-rx0,ry1-ry0,W,H);
    item.clone.text_layer=item.clone.text_layer||{};
    item.clone.text_layer.editor_box=movedRect;
    item.clone.text_layer.box=movedRect;
   }
   applyLiveBubbleNodeStyle(item.ghostEl,item.clone);
  }
  return;
 }
 if(drag.kind==='moveGroup'){
  const dx=p[0]-drag.p[0], dy=p[1]-drag.p[1];
  if(Math.hypot(dx,dy)>=1.5)drag.moved=true;
  const W=page().width, H=page().height;
  for(const item of drag.items){
   if(item.textMode&&item.startRect){
    const [rx0,ry0,rx1,ry1]=item.startRect;
    const movedRect=softClampTranslate(rx0+dx,ry0+dy,rx1-rx0,ry1-ry0,W,H);
    item.b.text_layer=item.b.text_layer||{};
    item.b.text_layer.editor_box=movedRect;
    item.b.text_layer.box=movedRect;
   }else{
    const [bx0,by0,bx1,by1]=item.startBox;
    const [nx,ny,nr,nb]=softClampTranslate(bx0+dx,by0+dy,bx1-bx0,by1-by0,W,H);
    item.b.box=[Math.round(nx),Math.round(ny),Math.round(nr),Math.round(nb)];
   }
   if(item.node)applyLiveBubbleNodeStyle(item.node,item.b);
  }
  updateCoordInfo();
  return;
 }
 if(drag.kind==='ovMove'){
  const dx=p[0]-drag.p[0], dy=p[1]-drag.p[1];
  if(Math.hypot(dx,dy)>=0.5)drag.moved=true;
  const W=page().width, H=page().height;
  const bw=Number(drag.ov.width||100), bh=Number(drag.ov.height||100);
  const [nx,ny]=softClampTranslate(drag.startX+dx,drag.startY+dy,bw,bh,W,H);
  drag.ov.x=Math.round(nx*100)/100;
  drag.ov.y=Math.round(ny*100)/100;
  applyOverlayNodeStyle(drag.node,drag.ov);
  return;
 }
 if(drag.kind==='ovResize'){
  const dx=p[0]-drag.p[0], dy=p[1]-drag.p[1];
  if(Math.hypot(dx,dy)>=0.5)drag.moved=true;
  const W=page().width, H=page().height;
  const theta=(drag.rot||0)*Math.PI/180, c=Math.cos(theta), s=Math.sin(theta);
  const hx=drag.handle.includes('w')?-1:1, hy=drag.handle.includes('n')?-1:1;
  const lx=dx*c+dy*s, ly=-dx*s+dy*c;
  const w=drag.startW, h=drag.startH;
  const maxSpan=Math.max(Math.max(W,H)*3,4000);
  const rawW=w+lx*hx, rawH=h+ly*hy;
  const minF=Math.max(16/w,16/h);
  const maxF=Math.min(maxSpan/w,maxSpan/h);
  const rawF=(rawW*w+rawH*h)/(w*w+h*h);
  const factor=Math.max(minF,Math.min(maxF,rawF));
  const nw=Math.max(16,w*factor), nh=Math.max(16,h*factor);
  const shiftX=(nw-w)*hx/2, shiftY=(nh-h)*hy/2;
  const cx=(drag.startX+w/2)+shiftX*c-shiftY*s;
  const cy=(drag.startY+h/2)+shiftX*s+shiftY*c;
  drag.ov.x=Math.round((cx-nw/2)*100)/100;
  drag.ov.y=Math.round((cy-nh/2)*100)/100;
  drag.ov.width=Math.round(nw*100)/100;
  drag.ov.height=Math.round(nh*100)/100;
  applyOverlayNodeStyle(drag.node,drag.ov);
  return;
 }
 if(drag.kind==='ovRotate'){
  let cur=Math.atan2(p[1]-drag.cy,p[0]-drag.cx)*180/Math.PI;
  let delta=cur-drag.startAngle;
  while(delta>180)delta-=360;while(delta<-180)delta+=360;
  let rot=drag.baseRot+delta;
  while(rot>180)rot-=360;while(rot<-180)rot+=360;
  rot=e.shiftKey?Math.round(rot/15)*15:Math.round(rot);
  if(rot===-180)rot=180;
  if(Object.is(rot,-0))rot=0;
  if(rot!==drag.lastRot||Math.abs(delta)>=0.5)drag.moved=true;
  drag.ov.rotation=rot;
  if(drag.node&&rot!==drag.lastRot){
   applyOverlayNodeStyle(drag.node,drag.ov);
  }
  drag.lastRot=rot;
  showRotBadge(rot,e.clientX,e.clientY,e.shiftKey);
  return;
 }
 if(drag.kind==='rotate'){
  let cur=Math.atan2(p[1]-drag.cy,p[0]-drag.cx)*180/Math.PI;
  let delta=cur-drag.startAngle;
  while(delta>180)delta-=360;while(delta<-180)delta+=360;
  let rot=drag.baseRot+delta;
  while(rot>180)rot-=360;while(rot<-180)rot+=360;
  rot=e.shiftKey?Math.round(rot/15)*15:Math.round(rot);
  if(rot===-180)rot=180;
  if(Object.is(rot,-0))rot=0;
  if(rot!==drag.lastRot||Math.abs(delta)>=0.5)drag.moved=true;
  setBubbleRotationLocal(bubble(),rot);
  if($('rotation'))$('rotation').value=rot;
  if(drag.node&&rot!==drag.lastRot){
   drag.node.style.transform=Math.abs(rot)>=0.01?('rotate('+rot+'deg)'):'';
   updateCoordInfo();
  }
  drag.lastRot=rot;
  showRotBadge(rot,e.clientX,e.clientY,e.shiftKey);
  return
 }
 const dx=p[0]-drag.p[0],dy=p[1]-drag.p[1],k=drag.handle;
 const W=page().width,H=page().height;
 let [x,y,r,bt]=drag.rect;
 if(drag.kind==='moveBox'){
  if(!k){
   const bw=r-x,bh=bt-y;
   [x,y,r,bt]=softClampTranslate(x+dx,y+dy,bw,bh,W,H);
  }else{
   const padX=Math.max(W,1200), padY=Math.max(H,1200);
   if(k.includes('w'))x=Math.max(-padX,Math.min(r-10,x+dx));
   if(k.includes('e'))r=Math.min(W+padX,Math.max(x+10,r+dx));
   if(k.includes('n'))y=Math.max(-padY,Math.min(bt-10,y+dy));
   if(k.includes('s'))bt=Math.min(H+padY,Math.max(y+10,bt+dy));
   const bw=r-x,bh=bt-y;
   if(r<Math.min(SOFT_KEEP_PX,bw)||x>W-Math.min(SOFT_KEEP_PX,bw)||bt<Math.min(SOFT_KEEP_PX,bh)||y>H-Math.min(SOFT_KEEP_PX,bh)){
    [x,y,r,bt]=softClampTranslate(x,y,bw,bh,W,H);
   }
  }
  bubble().box=[Math.round(x),Math.round(y),Math.round(r),Math.round(bt)];
  applyLiveBubbleStyle();return
 }
 if(!k){
  const bw=r-x,bh=bt-y;
  [x,y,r,bt]=softClampTranslate(x+dx,y+dy,bw,bh,W,H);
 }else{
  const rotDeg=layer().rotation||0,theta=rotDeg*Math.PI/180,c=Math.cos(theta),s=Math.sin(theta);
  const hx=k.includes('w')?-1:k.includes('e')?1:0,hy=k.includes('n')?-1:k.includes('s')?1:0;
  const w=r-x,h=bt-y,lx=dx*c+dy*s,ly=-dx*s+dy*c;
  const maxSpan=Math.max(Math.max(W,H)*6,8000);
  let nw=hx?Math.max(20,Math.min(maxSpan,w+lx*hx)):w, nh=hy?Math.max(20,Math.min(maxSpan,h+ly*hy)):h;
  if(k.length===2){
   const maxF=Math.min(MAX_FONT_SIZE/drag.size,maxSpan/Math.max(1,w),maxSpan/Math.max(1,h));
   const minF=Math.max(MIN_FONT_SIZE/drag.size,20/w,20/h);
   const rawF=(nw*w+nh*h)/(w*w+h*h);
   const factor=Math.max(minF,Math.min(maxF,rawF));
   nw=w*factor;nh=h*factor;
   layer().font_size=Math.max(MIN_FONT_SIZE,Math.min(MAX_FONT_SIZE,Math.round(drag.size*factor)));
   syncSizeControls(layer().font_size);
  }
  const shiftX=(nw-w)*hx/2,shiftY=(nh-h)*hy/2;
  const cx=(x+r)/2+shiftX*c-shiftY*s,cy=(y+bt)/2+shiftX*s+shiftY*c;
  x=cx-nw/2;r=cx+nw/2;y=cy-nh/2;bt=cy+nh/2;
  const keepX=Math.min(SOFT_KEEP_PX,nw), keepY=Math.min(SOFT_KEEP_PX,nh);
  if(r<keepX||x>W-keepX||bt<keepY||y>H-keepY){
   [x,y,r,bt]=softClampTranslate(x,y,nw,nh,W,H);
  }
 }
 let rect=[x,y,r,bt];layer().editor_box=rect;layer().box=rect;if(k.length===1)layer().text=reflow(bubble(),r-x,bt-y);applyLiveBubbleStyle()
};
$('viewport').onpointerup=e=>{
 if(gradDragSession&&(e.pointerId===undefined||gradDragSession.pointerId===e.pointerId)){
  finishGradDragPick(e.clientX,e.clientY);
  return;
 }
 if(eyedropDrag&&(e.pointerId===undefined||eyedropDrag.pointerId===e.pointerId)){
  const d=eyedropDrag;eyedropDrag=null;
  if(d.mode==='button'){
   stopButtonEyedropper();
   if(d.lastHex){applyEyedropSample(d.target,d.lastHex,true,true);info(eyedropPickedNote(d.target,d.lastHex))}
  }else if(d.mode==='alt'){
   if(d.lastHex)applyEyedropSample(d.target,d.lastHex,true,!altHeld);
  }
  return;
 }
 if(!drag){hideSmartGuides();return}
 if(isSmartMoveDrag(drag)){
  if(pendingMoveEv)flushMoveDragFrame();
  else cancelMoveDragRaf();
  commitDragTranslate(drag);
  hideSmartGuides();
 }
 let d=drag;drag=null;
 if(d.kind==='crop'){
  cropBox?.classList.remove('dragging');
  document.body.classList.remove('crop-dragging');
  if(cropRafId){cancelAnimationFrame(cropRafId);cropRafId=0}
  renderCropOverlay();
  return;
 }
 if(d.kind==='pan'){updateCursor();return}
 if(d.kind==='draw'){
  $('paint').width=1;
  let box=[Math.min(d.start[0],d.end[0]),Math.min(d.start[1],d.end[1]),Math.max(d.start[0],d.end[0]),Math.max(d.start[1],d.end[1])];
  if(box[2]-box[0]>=12&&box[3]-box[1]>=12){
   drawFrame=false;
   run(async()=>{
    const res=await command('add_bubble',false,{box});
    if(res&&res.id){move=true;bars();draw()}
   })
  }else info('ลากกรอบให้กว้างและสูงอย่างน้อย 12 px')
  return
 }
 if(d.kind==='brushPaint'){
  flushPendingBrushPoints(d);
  document.body.classList.remove('brush-painting');
  const projKey=key, pageIdx=n, strokePoints=d.points, strokeSize=d.size, strokeColor=d.color;
  brushInFlightWrites++;
  brushWriteChain=brushWriteChain.catch(()=>{}).then(async()=>{
   try{
    const res=await api(projKey+'/page/'+pageIdx+'/brush-stroke',{
     points:strokePoints,
     size:strokeSize,
     color:strokeColor,
     hardness:100
    },{timeoutMs:30000});
    if(res&&res.applied&&key===projKey&&n===pageIdx){
     pages[pageIdx]=res.page;
     if(res.patch_id){
      pushHistoryEntry(
       {brushUndoPatchId:res.patch_id},
       {brushRedoPatchId:res.patch_id},
       'การระบายแปรง Brush'
      );
     }
     clearBitmapCache(projKey,pageIdx);
     revision++;
     const clearPaintNow=()=>{
      if(brushInFlightWrites<=1&&!drag){
       const c=$('paint');
       if(c&&(brushMode||eraserMode)&&!maskEdit){
        const ctx=getPaintCtx();
        if(ctx)ctx.clearRect(0,0,c.width,c.height);
       }else if(c&&!maskEdit){
        c.width=1;c.style.opacity='1';c.dataset.ready='';
       }
      }
     };
     if(res.dirty_patch){
      await commitDirtyPatchesInRaf([res.dirty_patch],clearPaintNow);
     }else{
      image({keepPaintUntilReady:true,onCommitted:clearPaintNow});
     }
    }
   }catch(err){
    info(err?.message||'บันทึกเส้นแปรงไม่สำเร็จ','','error');
   }finally{
    brushInFlightWrites=Math.max(0,brushInFlightWrites-1);
   }
  });
  return;
 }
 if(d.kind==='eraserPaint'){
  flushPendingEraserPoints(d);
  document.body.classList.remove('eraser-painting');
  const projKey=key, pageIdx=n, strokePoints=d.points, strokeSize=d.size;
  brushInFlightWrites++;
  brushWriteChain=brushWriteChain.catch(()=>{}).then(async()=>{
   try{
    const res=await api(projKey+'/page/'+pageIdx+'/eraser-stroke',{
     points:strokePoints,
     size:strokeSize,
     hardness:100
    },{timeoutMs:30000});
    if(res&&res.no_original&&key===projKey&&n===pageIdx){
     const c=$('paint');const ctx=getPaintCtx();
     if(c&&ctx)ctx.clearRect(0,0,c.width,c.height);
     info(res.note||'หน้านี้ยังไม่มีภาพต้นฉบับแยกจากภาพคลีนให้คืนค่า','','info');
    }else if(res&&res.applied&&key===projKey&&n===pageIdx){
     pages[pageIdx]=res.page;
     if(res.patch_id){
      pushHistoryEntry(
       {brushUndoPatchId:res.patch_id},
       {brushRedoPatchId:res.patch_id},
       'ยางลบคืนภาพต้นฉบับ (Eraser)'
      );
     }
     clearBitmapCache(projKey,pageIdx);
     revision++;
     const clearPaintNow=()=>{
      if(brushInFlightWrites<=1&&!drag){
       const c=$('paint');
       if(c&&(brushMode||eraserMode)&&!maskEdit){
        const ctx=getPaintCtx();
        if(ctx)ctx.clearRect(0,0,c.width,c.height);
       }else if(c&&!maskEdit){
        c.width=1;c.style.opacity='1';c.dataset.ready='';
       }
      }
     };
     if(res.dirty_patch){
      await commitDirtyPatchesInRaf([res.dirty_patch],clearPaintNow);
     }else{
      image({keepPaintUntilReady:true,onCommitted:clearPaintNow});
     }
    }
   }catch(err){
    info(err?.message||'บันทึกเส้นยางลบไม่สำเร็จ','','error');
   }finally{
    brushInFlightWrites=Math.max(0,brushInFlightWrites-1);
   }
  });
  return;
 }
 if(d.kind==='maskPaint'){
  flushPendingMaskPoints(d);
  document.body.classList.remove('mask-painting');
  const strokeObj={points:d.points,radius:d.radius,erase:d.erase};
  maskStrokes.push(strokeObj);
  if(maskStrokes.length>MAX_MASK_UNDO)maskStrokes.splice(0,maskStrokes.length-MAX_MASK_UNDO);
  const isFh=!!maskFreehand, bid=isFh?FREEHAND_MASK_ID:id, strokeTok=maskSessionToken;
  const hadPreview=hasMaskPreview||maskPreviewOn;
  hasMaskPreview=false;maskPreviewOn=false;
  if(hadPreview)bars();
  enqueueMaskStroke(key,n,isFh,bid,strokeTok,strokeObj);
  return
 }
 if(d.kind==='altDuplicate'){
  document.body.classList.remove('alt-dup-dragging');
  textBar?.classList.remove('dragging-hide');textBarPin=null;
  for(const item of d.items)item.ghostEl?.remove();
  if(!d.moved){scheduleTextBar();return}
  const reqItems=d.items.map(item=>({
   source_id:item.sourceId,
   bubble_box:item.clone.box,
   box:item.textMode?item.clone.text_layer?.editor_box:null
  }));
  run(async()=>{
   await flush();
   const res=await api(key+'/page/'+n+'/duplicate_bubbles',{items:reqItems});
   pages[n]=res.page;
   const createdIds=res.created_ids||[];
   if(createdIds.length){
    selectedIds.clear();
    for(const cid of createdIds)selectedIds.add(cid);
    id=createdIds[createdIds.length-1];
    pushHistoryEntry(
     {deleteBubbleIds:createdIds},
     {restoreBubbles:res.created||[]},
     createdIds.length>1?('ก๊อปปี้กรอบ '+createdIds.length+' กรอบ'):'ก๊อปปี้กรอบข้อความ'
    );
   }
   sidebar();inspect();draw();bars();
   info(res.note||'ก๊อปปี้กรอบแล้ว');
  });
  return;
 }
 if(d.kind==='moveGroup'){
  textBar?.classList.remove('dragging-hide');textBarPin=null;
  if(!d.moved){
   selectBubble(d.clickedId,false);
   return;
  }
  const targets=d.items.map(x=>x.b);
  pushHistoryEntry(d.before,captureGroupProps(targets),'ย้ายตำแหน่ง '+targets.length+' กรอบ');
  const batchPayload=d.items.map(item=>item.textMode
   ? {id:item.b.id,box:bounds(item.b),font_size:(item.b.text_layer||{}).font_size||24}
   : {id:item.b.id,bubble_box:item.b.box}
  );
  queueBatchEdit(batchPayload);run(flush);
  scheduleTextBar();
  return;
 }
 if(d.kind==='ovMove'||d.kind==='ovResize'||d.kind==='ovRotate'){
  if(d.kind==='ovRotate'){
   d.node?.classList.remove('rotating');
   d.rotEl?.classList.remove('active-rot');
   hideRotBadge();
  }
  $('overlayBar')?.classList.remove('dragging-hide');
  scheduleOverlayBar();
  if(d.moved){
   const after=captureOverlaySnap(d.ov);
   const lbl=d.kind==='ovResize'?'การปรับขนาดภาพซ้อน':(d.kind==='ovRotate'?'การหมุนภาพซ้อน':'การย้ายภาพซ้อน');
   pushHistoryEntry({overlaySnap:d.before},{overlaySnap:after},lbl);
   run(()=>commitOverlayPatch(d.ov));
  }
  return;
 }
 if(d.kind==='rotate'){
  d.node?.classList.remove('rotating');
  d.rotEl?.classList.remove('active-rot');
  hideRotBadge();
  textBar?.classList.remove('dragging-hide');textBarPin=null;scheduleTextBar();
  const curB=bubble(), curRot=bubbleRotation(curB);
  if(d.moved&&curRot!==d.baseRot){
   applyLiveBubbleStyle();
   pushTransformHistory(d.before,captureTransform(curB),'การหมุนกรอบ');
   queueEdit(d.textMode?{box:bounds(curB),rotation:curRot}:{rotation:curRot});run(flush);
  }
  return
 }
 if(d.kind==='moveBox'){
  textBar?.classList.remove('dragging-hide');textBarPin=null;scheduleTextBar();
  pushTransformHistory(d.before,captureTransform(bubble()),'การปรับกรอบ');
  queueEdit({bubble_box:bubble().box});run(flush);return
 }
 if(d.kind==='moveText'){
  textBar?.classList.remove('dragging-hide');textBarPin=null;scheduleTextBar();
  pushTransformHistory(d.before,captureTransform(bubble()),d.handle?'การปรับขนาด':'การปรับตำแหน่ง');
  const payload={box:bounds(bubble()),font_size:layer().font_size};
  if(d.handle&&d.handle.length===1&&layer().text)payload.wrapped=layer().text;
  queueEdit(payload);run(flush)
 }
};
$('viewport').onpointercancel=()=>{
 cancelMoveDragRaf();
 commitDragTranslate(drag);
 hideSmartGuides();
 if(gradDragSession){exitGradDragPicker(false);return}
 if(eyedropDrag){eyedropDrag=null;syncEyedropperUi();return}
 if(drag?.kind==='crop'){
  drag=null;
  cropBox?.classList.remove('dragging');
  document.body.classList.remove('crop-dragging');
  if(cropRafId){cancelAnimationFrame(cropRafId);cropRafId=0}
  renderCropOverlay();
  return;
 }
 if(drag?.kind==='altDuplicate'){
  for(const item of (drag.items||[]))item.ghostEl?.remove();
  drag=null;
  document.body.classList.remove('alt-dup-dragging');
  textBar?.classList.remove('dragging-hide');
  return;
 }
 if(drag?.kind==='brushPaint'){
  if(brushPaintRafId){cancelAnimationFrame(brushPaintRafId);brushPaintRafId=0}
  pendingBrushPoints=[];
  drag=null;
  document.body.classList.remove('brush-painting');
  const c=$('paint');const ctx=getPaintCtx();
  if(c&&ctx)ctx.clearRect(0,0,c.width,c.height);
  return;
 }
 if(drag?.kind==='eraserPaint'){
  if(eraserPaintRafId){cancelAnimationFrame(eraserPaintRafId);eraserPaintRafId=0}
  pendingEraserPoints=[];
  drag=null;
  document.body.classList.remove('eraser-painting');
  const c=$('paint');const ctx=getPaintCtx();
  if(c&&ctx)ctx.clearRect(0,0,c.width,c.height);
  return;
 }
 if(drag?.kind==='maskPaint'){
  if(paintRafId){cancelAnimationFrame(paintRafId);paintRafId=0}
  pendingPoints=[];
  drag=null;
  document.body.classList.remove('mask-painting');
  replayMaskCanvas();
  return;
 }
 if(drag?.kind==='ovMove'||drag?.kind==='ovResize'||drag?.kind==='ovRotate'){
  if(drag.kind==='ovRotate'){
   drag.node?.classList.remove('rotating');
   drag.rotEl?.classList.remove('active-rot');
   hideRotBadge();
  }
  $('overlayBar')?.classList.remove('dragging-hide');
 }
 if(drag?.kind==='rotate'){
  drag.node?.classList.remove('rotating');
  drag.rotEl?.classList.remove('active-rot');
  hideRotBadge();
 }
 drag=null;textBar?.classList.remove('dragging-hide');$('paint').width=1;run(async()=>{if(key){pages=(await api(key+'/state')).pages;refresh()}})
};
$('viewport').addEventListener('dblclick',e=>{
 const hitOvRot=e.target?.closest?.('.ov-rot-zone')||document.elementFromPoint(e.clientX,e.clientY)?.closest?.('.ov-rot-zone');
 if(hitOvRot){
  const ov=selectedOverlay();
  if(ov&&Math.abs(Number(ov.rotation||0))>=0.05){
   e.preventDefault();e.stopPropagation();
   const before=captureOverlaySnap(ov);
   ov.rotation=0;
   const node=$('imageOverlays')?.querySelector('.img-overlay[data-oid="'+CSS.escape(ov.id)+'"]');
   if(node)applyOverlayNodeStyle(node,ov);
   pushHistoryEntry({overlaySnap:before},{overlaySnap:captureOverlaySnap(ov)},'รีเซ็ตมุมหมุนภาพซ้อน');
   run(()=>commitOverlayPatch(ov));
   info('รีเซ็ตมุมหมุนภาพซ้อนเป็น 0° แล้ว');
  }
  return;
 }
 const hitRot=e.target?.closest?.('.rot-zone')||document.elementFromPoint(e.clientX,e.clientY)?.closest?.('.rot-zone');
 if(hitRot){
  e.preventDefault();
  e.stopPropagation();
  resetBubbleRotationToZero();
  return;
 }
 const hitBubble=e.target?.closest?.('.bubble')||document.elementFromPoint(e.clientX,e.clientY)?.closest?.('.bubble');
 if(hitBubble&&!maskEdit&&!cropMode&&!brushMode&&!eraserMode&&!drawFrame&&!typeMode){
  const bid=hitBubble.dataset.id;
  const bObj=page()?.bubbles.find(x=>x.id===bid);
  if(bObj&&isTextTransform(bObj)){
   e.stopPropagation();
   enterInlineSelectMode(bid);
  }
 }
});
$('viewport').addEventListener('wheel',e=>{
 if(e.altKey&&!(e.ctrlKey||e.metaKey)){
  e.preventDefault();
  e.stopPropagation();
  if(e.deltaY===0)return;
  scale(zoom*(e.deltaY>0?.9:1.1),e.clientX,e.clientY);
  if(maskEdit||brushMode||eraserMode)updateCursor(e);
  if(isEyedropperActive())scheduleLoupeUpdate();
  return;
 }
 if((brushMode||eraserMode)&&(e.ctrlKey||e.metaKey)){
  e.preventDefault();
  e.stopPropagation();
  if(e.deltaY===0)return;
  const step=brushSize>=40?5:2;
  setBrushSize(brushSize+(e.deltaY>0?-step:step),true);
  updateCursor(e);
  return;
 }
 if(maskEdit&&(e.ctrlKey||e.metaKey)){
  e.preventDefault();
  e.stopPropagation();
  if(e.deltaY===0)return;
  const r=$('radius');
  r.value=Math.min(+r.max,Math.max(+r.min,+r.value+(e.deltaY>0?-1:1)));
  r.oninput();
  updateCursor(e);
 }
},{passive:false});
const PANEL_STORAGE_PREFIX='studio-panel-collapsed-';
const UI_SCALE_KEY='studio-ui-scale';
const VALID_UI_SCALES=['85','90','100'];
const ROTATE_GUIDES_KEY='manhwa_show_rotate_guides';
let showRotateGuides=true;
const SELECTION_FILL_KEY='manhwa_show_selection_fill';
let showSelectionFill=true;
function applySelectionFillSetting(show,persist=true){
 showSelectionFill=!!show;
 document.documentElement.dataset.selectionFill=showSelectionFill?'on':'off';
 document.body.classList.toggle('no-selection-fill',!showSelectionFill);
 if(persist){
  try{localStorage.setItem(SELECTION_FILL_KEY,showSelectionFill?'1':'0')}catch{}
 }
 const cb=$('toggleSelectionFill');
 if(cb)cb.checked=showSelectionFill;
 const badge=$('selectionFillStatus');
 if(badge){
  badge.className='settings-badge '+(showSelectionFill?'ok':'off');
  badge.textContent=showSelectionFill?'เปิด':'ปิด';
 }
 return showSelectionFill;
}
function applySmartGuidesSetting(enabled,persist=true){
 smartGuidesEnabled=!!enabled;
 document.documentElement.dataset.smartGuides=smartGuidesEnabled?'on':'off';
 if(!smartGuidesEnabled)hideSmartGuides();
 if(persist){
  try{localStorage.setItem(SMART_GUIDES_KEY,smartGuidesEnabled?'1':'0')}catch{}
 }
 const cb=$('toggleSmartGuides');
 if(cb)cb.checked=smartGuidesEnabled;
 const badge=$('smartGuidesStatus');
 if(badge){
  badge.className='settings-badge '+(smartGuidesEnabled?'ok':'off');
  badge.textContent=smartGuidesEnabled?'เปิด':'ปิด';
 }
 return smartGuidesEnabled;
}
function applyRotateGuidesSetting(show,persist=true){
 showRotateGuides=!!show;
 document.documentElement.dataset.rotateGuides=showRotateGuides?'on':'off';
 if(!showRotateGuides)clearRotNear();
 if(persist){
  try{localStorage.setItem(ROTATE_GUIDES_KEY,showRotateGuides?'1':'0')}catch{}
 }
 const cb=$('toggleRotateGuides');
 if(cb)cb.checked=showRotateGuides;
 const badge=$('rotateGuidesStatus');
 if(badge){
  badge.className='settings-badge '+(showRotateGuides?'ok':'off');
  badge.textContent=showRotateGuides?'เปิด':'ปิด';
 }
 return showRotateGuides;
}
function setPanelCollapsed(which,collapsed,persist=true){
 let node=$(which);if(!node)return;
 const isHidden=!!collapsed;
 node.hidden=isHidden;
 const mainEl=document.querySelector('main');
 if(mainEl){
  if(isHidden)mainEl.style.setProperty('--'+which,'0px');
  else mainEl.style.removeProperty('--'+which);
 }
 const hdrBtn=$(which==='left'?'toggleLeftBtn':'toggleRightBtn');
 if(hdrBtn){
  hdrBtn.setAttribute('aria-expanded',String(!isHidden));
  hdrBtn.classList.toggle('active',isHidden);
 }
 const railBtn=$(which==='left'?'railToggleLeft':'railToggleRight');
 if(railBtn){
  railBtn.setAttribute('aria-expanded',String(!isHidden));
  railBtn.textContent=which==='left'?(isHidden?'›':'‹'):(isHidden?'‹':'›');
  railBtn.title=(isHidden?'กาง':'พับ')+(which==='left'?' แผงซ้าย [':' แผงขวา ]');
 }
 if(persist){
  try{localStorage.setItem(PANEL_STORAGE_PREFIX+which,isHidden?'1':'0')}catch{}
 }
 invalidateViewportRectCache();
}
function side(which){
 let node=$(which);if(!node)return;
 setPanelCollapsed(which,!node.hidden,true);
}
function restorePanels(){
 ['left','right'].forEach(which=>{
  let saved='0';
  try{saved=localStorage.getItem(PANEL_STORAGE_PREFIX+which)||'0'}catch{}
  setPanelCollapsed(which,saved==='1',false);
 });
}
function applyUiScale(scaleVal,persist=true){
 const s=VALID_UI_SCALES.includes(String(scaleVal))?String(scaleVal):'100';
 document.documentElement.dataset.uiScale=s;
 if(persist){
  try{localStorage.setItem(UI_SCALE_KEY,s)}catch{}
 }
 document.querySelectorAll('[data-ui-scale-btn]').forEach(b=>{
  const on=b.dataset.uiScaleBtn===s;
  b.classList.toggle('active',on);
  b.setAttribute('aria-pressed',String(on));
 });
 return s;
}
function openMissingGeminiKeyModal(message){
 info('');
 const m=modal('ยังไม่ได้ตั้งค่า Gemini API Key');
 const warn=el('div',message||'ยังไม่ได้ตั้งค่า Gemini API Key — สามารถใช้งาน OCR, คลีน, จัดฟอนต์ และ Export PSD ได้ครบทุกอย่าง ยกเว้นปุ่ม Gemini แปลอัตโนมัติ');
 warn.className='warn-note';
 const actions=el('div');actions.className='modal-actions';
 const openBtn=btn('⚙ เปิดหน้าตั้งค่า',()=>openSettingsModal(true));
 openBtn.id='openSettingsFromGeminiWarn';
 openBtn.className='primary';
 const closeBtn=btn('ปิด',()=>$('dialog').close());
 actions.append(closeBtn,openBtn);
 m.append(warn,actions);
}
async function openSettingsModal(focusKey=false){
 let status={configured:false,file_configured:false,source:'none',masked:'',key_path:''};
 try{status=await api('settings/gemini')}catch{}
 const m=modal('⚙ ตั้งค่า (Settings)');
 const wrap=el('div');wrap.id='settingsModal';
 // Section 1: Gemini API Key (Optional)
 const gSec=el('section');gSec.className='settings-sec';
 const gTitle=el('h3','1. Gemini API Key (ไม่บังคับ)');
 const stRow=el('div');stRow.className='settings-status-row';
 const stLbl=el('span','สถานะปัจจุบัน');
 const stBadge=el('span');stBadge.id='settingsGeminiStatus';
 function renderStatus(st){
  const ok=!!(st&&st.configured);
  stBadge.className='settings-badge '+(ok?'ok':'off');
  const srcNote=st&&st.source==='env'?' (จาก Environment)':st&&st.source==='dotenv'?' (จาก .env)':'';
  stBadge.textContent=ok?('ตั้งค่าแล้ว · '+(st.masked||'••••')+srcNote):'ยังไม่ได้ตั้งค่า';
  if($('deleteGeminiKeyBtn'))$('deleteGeminiKeyBtn').disabled=!(st&&st.file_configured);
 }
 stRow.append(stLbl,stBadge);
 const keyRow=el('div');keyRow.className='settings-key-row';
 const keyInput=el('input');
 keyInput.id='settingsGeminiKey';
 keyInput.type='password';
 keyInput.autocomplete='off';
 keyInput.spellcheck=false;
 keyInput.placeholder='วาง Gemini API Key ที่นี่ (เช่น AIzaSy...)';
 const saveBtn=btn('บันทึก Key',async()=>{
  const val=keyInput.value.trim();
  if(!val){info('กรุณากรอก Gemini API Key ก่อนกดบันทึก');keyInput.focus();return}
  const res=await api('settings/gemini',{api_key:val,save:true});
  keyInput.value='';
  renderStatus(res);
  info(res.note||'บันทึก Gemini API Key เรียบร้อยแล้ว');
 });
 saveBtn.id='saveGeminiKeyBtn';
 saveBtn.className='primary';
 const delBtn=btn('ลบ Key',async()=>{
  const res=await api('settings/gemini',{delete:true});
  keyInput.value='';
  renderStatus(res);
  info(res.note||'ลบ Gemini API Key ที่บันทึกไว้แล้ว');
 });
 delBtn.id='deleteGeminiKeyBtn';
 delBtn.className='btn-danger-soft';
 keyRow.append(keyInput,saveBtn,delBtn);
 const gNote=el('p','ไม่ใส่ก็ใช้ OCR, คลีน, จัดฟอนต์ และ Export PSD ได้ครบทุกอย่าง ยกเว้นปุ่ม Gemini แปลอัตโนมัติ');
 gNote.className='settings-note';
 gSec.append(gTitle,stRow,keyRow,gNote);
 if(status.key_path){
  const pTag=el('small','บันทึกที่: '+status.key_path);
  pTag.className='settings-path';
  gSec.append(pTag);
 }
 // Section 2: UI Scale
 const sSec=el('section');sSec.className='settings-sec';
 const sTitle=el('h3','2. ขนาด UI (UI Scale)');
 const sGroup=el('div');sGroup.className='scale-group';
 const curScale=document.documentElement.dataset.uiScale||'100';
 VALID_UI_SCALES.forEach(val=>{
  const sb=btn(val+'%',()=>{
   const applied=applyUiScale(val,true);
   info('ปรับขนาด UI เป็น '+applied+'% แล้ว');
  });
  sb.className='scale-btn'+(curScale===val?' active':'');
  sb.dataset.uiScaleBtn=val;
  sb.setAttribute('aria-pressed',String(curScale===val));
  sGroup.append(sb);
 });
 const sNote=el('p','เหมาะสำหรับจอโน้ตบุ๊ก (1280×720 / 1366×768 / 150% DPI) ปรับขนาดแถบเครื่องมือและแผงข้างทันทีโดยไม่กระทบสเกลภาพในแคนวาส');
 sNote.className='settings-note';
 sSec.append(sTitle,sGroup,sNote);
 // Section 3: Smart Guides Toggle
 const sgSec=el('section');sgSec.className='settings-sec';
 const sgTitle=el('h3','3. เส้นไกด์อัจฉริยะ (Smart Guides)');
 const sgRow=el('label');sgRow.className='settings-toggle-row';
 const sgLbl=el('span');sgLbl.className='settings-toggle-label';
 const sgTxt=el('span','เส้นไกด์อัจฉริยะ (Smart Guides)');
 const sgBadge=el('span',smartGuidesEnabled?'เปิด':'ปิด');
 sgBadge.id='smartGuidesStatus';
 sgBadge.className='settings-badge '+(smartGuidesEnabled?'ok':'off');
 sgLbl.append(sgTxt,sgBadge);
 const sgSw=el('span');sgSw.className='toggle-switch';
 const sgInput=el('input');
 sgInput.type='checkbox';
 sgInput.id='toggleSmartGuides';
 sgInput.setAttribute('role','switch');
 sgInput.checked=smartGuidesEnabled;
 sgInput.onchange=()=>{
  const on=applySmartGuidesSetting(sgInput.checked,true);
  info(on?'เปิดเส้นไกด์อัจฉริยะ (Smart Guides) แล้ว':'ปิดเส้นไกด์อัจฉริยะ (Smart Guides) แล้ว');
 };
 const sgTrack=el('span');sgTrack.className='toggle-track';sgTrack.setAttribute('aria-hidden','true');
 sgSw.append(sgInput,sgTrack);
 sgRow.append(sgLbl,sgSw);
 const sgNote=el('p','เปิด: ดูดติดกึ่งกลางหน้า, แนวกรอบใกล้เคียง และระยะห่างเท่ากันพร้อมเส้นชมพูมาเจนต้า + ป้ายระยะห่าง px ขณะลากย้ายในโหมด Move (กด Ctrl ค้างระหว่างลากเพื่อปลด Snap ชั่วคราว)');
 sgNote.className='settings-note';
 sgSec.append(sgTitle,sgRow,sgNote);
 // Section 4: Rotate Guides Toggle
 const rSec=el('section');rSec.className='settings-sec';
 const rTitle=el('h3','4. เครื่องมือช่วยหมุนข้อความ (โหมด Move)');
 const rRow=el('label');rRow.className='settings-toggle-row';
 const rLbl=el('span');rLbl.className='settings-toggle-label';
 const rTxt=el('span','แสดงไอคอนไกด์หมุนข้อความ 4 มุม');
 const rBadge=el('span',showRotateGuides?'เปิด':'ปิด');
 rBadge.id='rotateGuidesStatus';
 rBadge.className='settings-badge '+(showRotateGuides?'ok':'off');
 rLbl.append(rTxt,rBadge);
 const rSw=el('span');rSw.className='toggle-switch';
 const rInput=el('input');
 rInput.type='checkbox';
 rInput.id='toggleRotateGuides';
 rInput.setAttribute('role','switch');
 rInput.checked=showRotateGuides;
 rInput.onchange=()=>{
  const on=applyRotateGuidesSetting(rInput.checked,true);
  info(on?'เปิดแสดงไอคอนไกด์หมุนข้อความ 4 มุมแล้ว':'ซ่อนไอคอนไกด์หมุนข้อความแล้ว (โซนหมุนยังใช้งานได้ปกติ)');
 };
 const rTrack=el('span');rTrack.className='toggle-track';rTrack.setAttribute('aria-hidden','true');
 rSw.append(rInput,rTrack);
 rRow.append(rLbl,rSw);
 const rNote=el('p','เปิด: แสดงลูกศรโค้งจางๆ รอบ 4 มุมเมื่อชี้เมาส์ใกล้กรอบ · ปิด: ซ่อนไอคอนให้รอบกรอบโล่งสไตล์ Photoshop (โซนหมุน 46×46px และเคอร์เซอร์ยังทำงานปกติ)');
 rNote.className='settings-note';
 rSec.append(rTitle,rRow,rNote);
 // Section 5: Selection Fill Toggle
 const sfSec=el('section');sfSec.className='settings-sec';
 const sfTitle=el('h3','5. สีพื้นหลังในกรอบที่เลือก (Selection Fill)');
 const sfRow=el('label');sfRow.className='settings-toggle-row';
 const sfLbl=el('span');sfLbl.className='settings-toggle-label';
 const sfTxt=el('span','แสดงสีพื้นหลังในกรอบที่เลือก (Selection Fill)');
 const sfBadge=el('span',showSelectionFill?'เปิด':'ปิด');
 sfBadge.id='selectionFillStatus';
 sfBadge.className='settings-badge '+(showSelectionFill?'ok':'off');
 sfLbl.append(sfTxt,sfBadge);
 const sfSw=el('span');sfSw.className='toggle-switch';
 const sfInput=el('input');
 sfInput.type='checkbox';
 sfInput.id='toggleSelectionFill';
 sfInput.setAttribute('role','switch');
 sfInput.checked=showSelectionFill;
 sfInput.onchange=()=>{
  const on=applySelectionFillSetting(sfInput.checked,true);
  info(on?'เปิดแสดงสีพื้นหลังในกรอบที่เลือก (Selection Fill) แล้ว':'ปิดสีพื้นหลังในกรอบที่เลือกแล้ว (กรอบโปร่งใส · เส้นขอบ/จุดลากยังใช้งานได้ปกติ)');
 };
 const sfTrack=el('span');sfTrack.className='toggle-track';sfTrack.setAttribute('aria-hidden','true');
 sfSw.append(sfInput,sfTrack);
 sfRow.append(sfLbl,sfSw);
 const sfNote=el('p','เปิด: แสดงพื้นหลังสีฟ้าโปร่งแสงในกรอบที่เลือก · ปิด: พื้นหลังกรอบใส (Transparent) ให้เห็นสีข้อความและพื้นหลังได้ชัดโดยยังคงเส้นขอบ, จุดย่อ-ขยาย, จุดหมุน และป้ายชื่อกรอบครบ');
 sfNote.className='settings-note';
 sfSec.append(sfTitle,sfRow,sfNote);
 // Section 6: Storage & Cache Cleanup (VACUUM)
 const stSec=el('section');stSec.className='settings-sec';stSec.id='settingsStorageSection';
 const stTitle=el('h3','6. จัดการพื้นที่จัดเก็บ (แคช & ฐานข้อมูล)');
 const stHeadRow=el('div');stHeadRow.className='settings-status-row';
 const stTotalLbl=el('span','พื้นที่ใช้งานรวม (studio4 + ฐานข้อมูล)');
 const stTotalBadge=el('span','กำลังคำนวณ…');stTotalBadge.id='storageTotalBadge';stTotalBadge.className='settings-badge off';
 stHeadRow.append(stTotalLbl,stTotalBadge);
 const stGrid=el('div');stGrid.className='storage-grid';
 const dbCard=el('div');dbCard.className='storage-stat-card';
 const dbLbl=el('span','ฐานข้อมูลโปรเจกต์ (projects.sqlite3)');dbLbl.className='storage-stat-lbl';
 const dbVal=el('strong','…');dbVal.id='storageDbSize';dbVal.className='storage-stat-val';
 const dbSub=el('small','…');dbSub.id='storageDbCount';dbSub.className='storage-stat-sub';
 dbCard.append(dbLbl,dbVal,dbSub);
 const cacheCard=el('div');cacheCard.className='storage-stat-card';
 const cacheLbl=el('span','แคช studio4');cacheLbl.className='storage-stat-lbl';
 const cacheVal=el('strong','…');cacheVal.id='storageCacheSize';cacheVal.className='storage-stat-val';
 const cacheSub=el('small','…');cacheSub.id='storageCacheCount';cacheSub.className='storage-stat-sub';
 cacheCard.append(cacheLbl,cacheVal,cacheSub);
 stGrid.append(dbCard,cacheCard);

 const stActions=el('div');stActions.className='settings-storage-actions';
 const clean7dBtn=el('button','🧹 ล้างงานเก่า (> 7 วัน) + บีบอัด (VACUUM)');
 clean7dBtn.type='button';clean7dBtn.id='cleanStorage7dBtn';
 const cleanAllBtn=el('button','🗑 ล้างแคชทั้งหมด (เว้นงานที่เปิดอยู่)');
 cleanAllBtn.type='button';cleanAllBtn.id='cleanStorageAllBtn';cleanAllBtn.className='btn-danger-soft';
 stActions.append(clean7dBtn,cleanAllBtn);

 const stConfirm=el('div');stConfirm.id='storageConfirmBar';stConfirm.className='storage-confirm-bar';stConfirm.hidden=true;
 const stConfirmMsg=el('div','ยืนยันล้างประวัติงานเก่าและแคช studio4 ทั้งหมด (เว้นงานที่เปิดอยู่)? ไม่ลบคลังสไตล์, ภาพเครดิต, ฟอนต์โปรไฟล์ และ API Key');
 stConfirmMsg.className='storage-confirm-msg';
 const stConfirmBtns=el('div');stConfirmBtns.className='storage-confirm-btns';
 const cancelCleanAllBtn=el('button','ยกเลิก');cancelCleanAllBtn.type='button';cancelCleanAllBtn.id='cancelCleanStorageAllBtn';
 const confirmCleanAllBtn=el('button','ยืนยันล้างแคช');confirmCleanAllBtn.type='button';confirmCleanAllBtn.id='confirmCleanStorageAllBtn';confirmCleanAllBtn.className='btn-danger-soft';
 stConfirmBtns.append(cancelCleanAllBtn,confirmCleanAllBtn);
 stConfirm.append(stConfirmMsg,stConfirmBtns);

 const stResult=el('div','');stResult.id='storageCleanResult';stResult.className='storage-result ok';stResult.hidden=true;
 const stNote=el('p','ไม่ลบคลังสไตล์, ภาพเครดิต, ฟอนต์โปรไฟล์, API Key, ไฟล์ต้นฉบับ หรือโปรเจกต์ที่กำลังเปิดอยู่');
 stNote.className='settings-note';

 function renderStorageStats(st){
  if(!st||!$('storageTotalBadge'))return;
  stTotalBadge.className='settings-badge '+(Number(st.total_bytes||0)>500*1024*1024?'off':'ok');
  stTotalBadge.textContent='รวม '+(st.total_human||'0 B');
  dbVal.textContent=st.db_human||'0 B';
  dbSub.textContent=(st.project_count||0)+' โปรเจกต์';
  cacheVal.textContent=st.cache_human||'0 B';
  cacheSub.textContent=(st.folder_count||0)+' โฟลเดอร์';
 }
 async function runStorageCleanup(mode){
  clean7dBtn.disabled=true;
  cleanAllBtn.disabled=true;
  confirmCleanAllBtn.disabled=true;
  stConfirm.hidden=true;
  stResult.hidden=true;
  const orig7=clean7dBtn.textContent, origAll=cleanAllBtn.textContent;
  if(mode==='older_than_7d')clean7dBtn.textContent='กำลังล้างและบีบอัด (VACUUM)…';
  else cleanAllBtn.textContent='กำลังล้างแคชทั้งหมด…';
  try{
   const res=await api('storage/cleanup',{mode,current_key:key||''},{timeoutMs:60000});
   if(res?.stats)renderStorageStats(res.stats);
   const msg=res?.note||('คืนพื้นที่ได้ '+(res?.freed_human||'0 B')+' เรียบร้อย!');
   stResult.className='storage-result ok';
   stResult.textContent='✓ '+msg;
   stResult.hidden=false;
   info(msg,'','success');
  }catch(err){
   const msg=err?.message||'ล้างแคชไม่สำเร็จ';
   stResult.className='storage-result err';
   stResult.textContent=msg;
   stResult.hidden=false;
   info(msg,'','error');
  }finally{
   clean7dBtn.textContent=orig7;
   cleanAllBtn.textContent=origAll;
   clean7dBtn.disabled=false;
   cleanAllBtn.disabled=false;
   confirmCleanAllBtn.disabled=false;
  }
 }
 clean7dBtn.onclick=()=>{stConfirm.hidden=true;runStorageCleanup('older_than_7d')};
 cleanAllBtn.onclick=()=>{stConfirm.hidden=!stConfirm.hidden};
 cancelCleanAllBtn.onclick=()=>{stConfirm.hidden=true};
 confirmCleanAllBtn.onclick=()=>runStorageCleanup('all_except_current');
 stSec.append(stTitle,stHeadRow,stGrid,stActions,stConfirm,stResult,stNote);

 // Section 7: App Auto-Update
 const uSec=el('section');uSec.className='settings-sec';
 const uTitle=el('h3','7. อัปเดตโปรแกรม');
 const uRow=el('div');uRow.className='settings-status-row';
 const uVerLbl=el('span','เวอร์ชันปัจจุบัน: v'+(updateInfo?.current_version||'5.0.0'));
 uVerLbl.id='settingsAppVersion';
 const uBadge=el('span');uBadge.id='settingsUpdateStatus';
 uRow.append(uVerLbl,uBadge);
 const uMsg=el('p','');uMsg.id='settingsUpdateMsg';uMsg.className='settings-note';
 const uActions=el('div');uActions.className='settings-upd-actions';
 const checkBtn=btn('เช็คอัปเดตตอนนี้',async()=>{
  checkBtn.disabled=true;
  checkBtn.textContent='กำลังเช็คอัปเดต…';
  try{
   const res=await checkForAppUpdate(false);
   renderUpdateSection(res);
   if(res?.message)info(res.message,'',res.ok===false?'error':'success');
  }finally{
   checkBtn.disabled=false;
   checkBtn.textContent='เช็คอัปเดตตอนนี้';
  }
 });
 checkBtn.id='checkUpdateNowBtn';
 const openUpdBtn=btn('ดูรายละเอียด & อัปเดต',()=>openUpdateModal());
 openUpdBtn.id='openUpdateModalFromSettingsBtn';
 openUpdBtn.className='btn-update-go';
 openUpdBtn.hidden=true;
 uActions.append(checkBtn,openUpdBtn);
 uSec.append(uTitle,uRow,uMsg,uActions);
 function renderUpdateSection(st){
  const cur=st?.current_version||'5.0.0';
  uVerLbl.textContent='เวอร์ชันปัจจุบัน: v'+cur;
  if(!st){
   uBadge.className='settings-badge off';
   uBadge.textContent='ยังไม่ได้ตรวจสอบ';
   uMsg.textContent='กด "เช็คอัปเดตตอนนี้" เพื่อตรวจสอบเวอร์ชันล่าสุด';
   openUpdBtn.hidden=true;
   return;
  }
  if(st.has_update){
   uBadge.className='settings-badge ok';
   uBadge.textContent='มีเวอร์ชันใหม่ v'+st.latest_version;
   const sz=formatUpdateSizeMb(st.size_bytes,st.size_mb);
   uMsg.textContent='พบอัปเดตเฉพาะโค้ด v'+st.latest_version+(sz?' ('+sz+')':'')+(st.is_git_repo?' · โหมดนักพัฒนา (.git)':'');
   openUpdBtn.hidden=false;
  }else if(st.status==='up_to_date'){
   uBadge.className='settings-badge ok';
   uBadge.textContent='เป็นรุ่นล่าสุดแล้ว';
   uMsg.textContent=st.message||('คุณกำลังใช้เวอร์ชันล่าสุดแล้ว (v'+cur+')');
   openUpdBtn.hidden=true;
  }else if(st.status==='unconfigured'){
   uBadge.className='settings-badge off';
   uBadge.textContent='ยังไม่ได้ตั้งค่าลิงก์';
   uMsg.textContent=st.message||'ยังไม่ได้ตั้งค่าลิงก์อัปเดต (update_config.json)';
   openUpdBtn.hidden=true;
  }else{
   uBadge.className='settings-badge off';
   uBadge.textContent=st.status==='offline'?'ออฟไลน์':'ตรวจสอบไม่สำเร็จ';
   uMsg.textContent=st.message||'ไม่สามารถตรวจสอบอัปเดตได้ในขณะนี้';
   openUpdBtn.hidden=true;
  }
 }
 const actions=el('div');actions.className='modal-actions';
 const scBtn=btn('⌨ คีย์ลัดทั้งหมด (?)',()=>openShortcutsModal());
 scBtn.id='openShortcutsFromSettingsBtn';
 actions.append(scBtn,btn('ปิด',()=>$('dialog').close()));
 wrap.append(gSec,sSec,sgSec,rSec,sfSec,stSec,uSec,actions);
 m.append(wrap);
 renderStatus(status);
 renderUpdateSection(updateInfo);
 api('storage/stats').then(res=>renderStorageStats(res)).catch(()=>{
  if($('storageTotalBadge'))$('storageTotalBadge').textContent='โหลดไม่สำเร็จ';
 });
 if(!updateInfo){
  checkForAppUpdate(true).then(res=>{if($('settingsUpdateStatus'))renderUpdateSection(res)});
 }
 if(focusKey)setTimeout(()=>keyInput.focus(),30);
}
let updateInfo=null;
function formatUpdateSizeMb(sizeBytes,sizeMb){
 const bytes=Number(sizeBytes||0);
 if(bytes>0)return (bytes/(1024*1024)).toFixed(2)+' MB';
 const mb=Number(sizeMb||0);
 if(mb>0)return mb.toFixed(2)+' MB';
 return '';
}
function syncUpdateBadge(st){
 const badge=$('updateBadgeBtn');
 const label=$('updateBadgeText');
 if(!badge||!label)return;
 if(st&&st.has_update&&st.latest_version){
  label.textContent='↑ อัปเดต v'+st.latest_version;
  badge.title='มีเวอร์ชันใหม่ v'+st.latest_version+' พร้อมอัปเดต (เฉพาะไฟล์โค้ด)';
  badge.hidden=false;
 }else{
  badge.hidden=true;
 }
}
async function checkForAppUpdate(silent=true){
 try{
  const r=await fetch('/api/update/check',{cache:'no-store'});
  if(!r.ok)throw new Error('HTTP '+r.status);
  const data=await r.json();
  updateInfo=data;
  syncUpdateBadge(data);
  return data;
 }catch(err){
  const fallback={
   ok:false,configured:true,has_update:false,update_available:false,
   current_version:updateInfo?.current_version||'5.0.0',
   latest_version:updateInfo?.current_version||'5.0.0',
   status:'offline',is_git_repo:!!updateInfo?.is_git_repo,
   message:'ไม่สามารถเชื่อมต่อเซิร์ฟเวอร์อัปเดตได้ในขณะนี้',changelog:[]
  };
  if(!updateInfo)updateInfo=fallback;
  syncUpdateBadge(null);
  if(!silent)return fallback;
  return updateInfo;
 }
}
async function openUpdateModal(){
 if(!updateInfo)await checkForAppUpdate(true);
 const st=updateInfo||{current_version:'5.0.0',latest_version:'5.0.0',has_update:false,changelog:[],is_git_repo:false};
 const cur=st.current_version||'5.0.0';
 const latest=st.latest_version||cur;
 const sizeLabel=formatUpdateSizeMb(st.size_bytes,st.size_mb)||'~0.50 MB';
 const m=modal('↑ อัปเดต Manhwa OCR Editor');
 const hero=el('div');hero.className='upd-hero';
 const verFlow=el('span',st.has_update?('v'+cur+' → v'+latest):('เวอร์ชันปัจจุบัน v'+cur));
 verFlow.id='updateVersionTransition';
 verFlow.className='upd-ver-flow';
 const sizePill=el('span',sizeLabel);
 sizePill.id='updateSizeBadge';
 sizePill.className='upd-size-pill';
 hero.append(verFlow,sizePill);
 const logBox=el('div');logBox.className='upd-changelog';
 const logTitle=el('div','รายการเปลี่ยนแปลง (Changelog)');
 logTitle.className='upd-changelog-title';
 const ul=el('ul');ul.id='updateChangelogList';
 const items=Array.isArray(st.changelog)&&st.changelog.length?st.changelog:['ปรับปรุงประสิทธิภาพและแก้ไขข้อบกพร่องทั่วไป'];
 items.forEach(line=>ul.append(el('li',line)));
 logBox.append(logTitle,ul);
 const safeNote=el('div','✓ โหลดทับเฉพาะไฟล์โค้ด ไม่ลบโมเดล AI, ฟอนต์โปรไฟล์ และงานเก่า');
 safeNote.id='updateSafeNote';
 safeNote.className='upd-safe-note';
 m.append(hero,logBox,safeNote);
 if(st.is_git_repo){
  const gitWarn=el('div','ตรวจพบโฟลเดอร์ .git (เครื่องนักพัฒนา) — ปิดปุ่มอัปเดตอัตโนมัติเพื่อป้องกันการเขียนทับโค้ดในเครื่อง Dev');
  gitWarn.id='updateGitGuardNote';
  gitWarn.className='warn-note';
  m.append(gitWarn);
 }
 const progBox=el('div');progBox.id='updateProgressBox';progBox.className='upd-progress-box';
 const stepsRow=el('div');stepsRow.className='upd-steps';
 const STEP_DEFS=[
  ['download','1. ดาวน์โหลด'],
  ['verify','2. ตรวจ SHA-256'],
  ['backup','3. สำรองไฟล์'],
  ['restart','4. รีสตาร์ท']
 ];
 const stepNodes={};
 STEP_DEFS.forEach(([k,lbl])=>{
  const node=el('span',lbl);
  node.className='upd-step';
  node.dataset.updStep=k;
  stepNodes[k]=node;
  stepsRow.append(node);
 });
 const bar=el('progress');bar.id='updateProgressBar';bar.max=100;bar.value=0;
 const pTxt=el('output',st.has_update?'พร้อมดาวน์โหลดและติดตั้งอัปเดตเฉพาะไฟล์โค้ด':(st.message||'คุณกำลังใช้เวอร์ชันล่าสุดแล้ว'));
 pTxt.id='updateProgressText';pTxt.className='upd-progress-text';pTxt.setAttribute('aria-live','polite');
 progBox.append(stepsRow,bar,pTxt);
 m.append(progBox);
 const actions=el('div');actions.className='modal-actions';
 const laterBtn=btn('ไว้ทีหลัง',()=>$('dialog').close());
 laterBtn.id='updateLaterBtn';
 const applyBtn=btn('อัปเดตและรีสตาร์ทเลย',async()=>{
  if(!st.has_update||st.is_git_repo)return;
  applyBtn.disabled=true;laterBtn.disabled=true;$('close').disabled=true;
  $('dialog').oncancel=e=>e.preventDefault();
  applyBtn.classList.add('working');
  applyBtn.textContent='กำลังอัปเดต…';
  pTxt.className='upd-progress-text';
  const setStepVisual=(activeStep,isErr=false)=>{
   const order=['download','verify','backup','restart'];
   const idx=order.indexOf(activeStep);
   order.forEach((k,i)=>{
    const nd=stepNodes[k];if(!nd)return;
    nd.className='upd-step';
    if(isErr){if(i===Math.max(0,idx))nd.classList.add('err');else if(i<idx)nd.classList.add('done')}
    else if(idx>=0){
     if(i<idx||(activeStep==='restart'&&i===3))nd.classList.add('done');
     else if(i===idx)nd.classList.add('active');
    }
   });
  };
  let keepLocked=false;
  try{
   setStepVisual('download');
   pTxt.textContent='0% · กำลังเริ่มต้นดาวน์โหลดอัปเดต…';
   await api('update/apply',{});
   while(true){
    const s=await api('update/status');
    const pct=Math.max(0,Math.min(100,Number(s.progress||0)));
    bar.value=pct;
    if(s.state==='error'){
     setStepVisual(s.step||'download',true);
     pTxt.className='upd-progress-text err';
     pTxt.textContent=s.error||s.message||'อัปเดตไม่สำเร็จ';
     info(pTxt.textContent,'','error');
     break;
    }
    setStepVisual(s.step||'download',false);
    pTxt.textContent=pct+'% · '+(s.message||'กำลังดำเนินการ…');
    if(s.state==='restarting'||s.restarting){
     bar.value=100;
     setStepVisual('restart',false);
     pTxt.className='upd-progress-text ok';
     pTxt.textContent='100% · อัปเดตสำเร็จ กำลังปิดและเปิดโปรแกรมใหม่ให้อัตโนมัติ…';
     applyBtn.textContent='กำลังรีสตาร์ท…';
     keepLocked=true;
     break;
    }
    await new Promise(ok=>setTimeout(ok,250));
   }
  }catch(err){
   setStepVisual('download',true);
   pTxt.className='upd-progress-text err';
   pTxt.textContent='อัปเดตไม่สำเร็จ: '+err.message;
   info(pTxt.textContent,'','error');
  }finally{
   if(!keepLocked){
    $('close').disabled=false;$('dialog').oncancel=null;
    laterBtn.disabled=false;applyBtn.disabled=!(st.has_update&&!st.is_git_repo);
    applyBtn.classList.remove('working');
    applyBtn.textContent='อัปเดตและรีสตาร์ทเลย';
   }
  }
 });
 applyBtn.id='updateApplyBtn';
 applyBtn.className='btn-update-go';
 applyBtn.disabled=!st.has_update||!!st.is_git_repo;
 actions.append(laterBtn,applyBtn);
 m.append(actions);
}
async function applyFontPreset(){
 if(!key||!pages.length){info('เปิดโปรเจกต์ก่อนจัดฟอนต์ตามโปรไฟล์');return}
 const preset=$('presetSelect')?.value||selectedPreset;
 await withBusy(async()=>{
  const res=await api(key+'/apply-font-preset',{preset,page:n,all_pages:$('presetScope').value==='all'});
  pages=res.pages;if(Array.isArray(pages))pages.forEach(normalizePageBubbleCoords);
  if(!bubble())id=page()?.bubbles[0]?.id||'';
  view='thai';revision++;refresh();syncSmartGuidesBounds();schedulePageVisualCentersPrecompute(n,0);info(res.note||'จัดฟอนต์ตามโปรไฟล์แล้ว','','success')
 },'กำลังจัดฟอนต์ตามโปรไฟล์…')
}
const winPreviewFonts=new Map();
let winPreviewObserver=null;
function loadWinFontPreview(item,previewEl){
 if(!item||!item.path||!previewEl)return;
 const fkey=item.path+'#'+(item.font_index||0);
 let fam=winPreviewFonts.get(fkey);
 if(!fam){
  fam='winprev_'+winPreviewFonts.size;
  winPreviewFonts.set(fkey,fam);
  const url='/api/windows-fonts/file?path='+encodeURIComponent(item.path)+'&index='+(item.font_index||0);
  const face=new FontFace(fam,'url("'+url+'")');
  face.load().then(loaded=>{
   document.fonts.add(loaded);
   document.querySelectorAll('.wf-preview[data-fkey="'+CSS.escape(fkey)+'"]').forEach(node=>{
    node.style.fontFamily='"'+fam+'","Noto Sans Thai",sans-serif';
   });
  }).catch(()=>{});
 }
 previewEl.style.fontFamily='"'+fam+'","Noto Sans Thai",sans-serif';
}
async function openWindowsFontsModal(returnCtx=null){
 let m=modal('เพิ่มฟอนต์จาก Windows',true);
 let bar=el('div');bar.className='wf-bar';
 let searchInput=el('input');searchInput.type='search';searchInput.id='wfSearch';searchInput.placeholder='ค้นหาชื่อฟอนต์, Family หรือ PostScript…';
 let sampleInput=el('input');sampleInput.type='text';sampleInput.id='wfSample';sampleInput.value='สวัสดี! ตัวอย่างข้อความภาษาไทย 0123';sampleInput.placeholder='ข้อความพรีวิว…';
 let thaiLbl=el('label');thaiLbl.className='wf-check';
 let thaiOnly=el('input');thaiOnly.type='checkbox';thaiOnly.id='wfThaiOnly';
 thaiLbl.append(thaiOnly,document.createTextNode('เฉพาะรองรับไทย'));
 let refreshBtn=btn('↻ สแกนใหม่',()=>loadList(true));refreshBtn.className='mini';
 bar.append(searchInput,sampleInput,thaiLbl,refreshBtn);
 let metaBar=el('div');metaBar.className='wf-meta-bar';
 let countEl=el('span','กำลังสแกนฟอนต์ที่ติดตั้งใน Windows…');countEl.id='wfCount';
 let statusEl=el('span','');statusEl.id='wfStatus';
 metaBar.append(countEl,statusEl);
 let listEl=el('div');listEl.className='wf-list';listEl.id='wfList';
 let actions=el('div');actions.className='modal-actions';
 let closeBtn=btn(returnCtx?'← กลับไปตั้งค่าฟอนต์':'ปิด',()=>{
  if(winPreviewObserver){winPreviewObserver.disconnect();winPreviewObserver=null}
  if(returnCtx){openPresetEditor(returnCtx.isNew,returnCtx)}
  else $('dialog').close();
 });
 closeBtn.className=returnCtx?'primary':'';
 closeBtn.id='wfCloseBtn';
 actions.append(closeBtn);
 m.append(bar,metaBar,listEl,actions);

 let allItems=[];
 const renderList=()=>{
  if(winPreviewObserver){winPreviewObserver.disconnect();winPreviewObserver=null}
  const q=searchInput.value.trim().toLowerCase();
  const onlyThai=thaiOnly.checked;
  const sampleTxt=sampleInput.value||'สวัสดี! ตัวอย่างข้อความภาษาไทย 0123';
  const filtered=allItems.filter(it=>{
   if(onlyThai&&!it.has_thai)return false;
   if(!q)return true;
   const hay=(it.name+' '+(it.display_family||'')+' '+(it.family||'')+' '+(it.postscript||'')+' '+(it.subfamily||'')).toLowerCase();
   return hay.includes(q);
  });
  const addedCount=allItems.filter(it=>it.added).length;
  countEl.textContent=`แสดง ${filtered.length} / ${allItems.length} ฟอนต์ใน Windows · ใช้งานได้ในโปรแกรม ${addedCount} ฟอนต์`;
  listEl.replaceChildren();
  if(!filtered.length){
   listEl.append(el('p','ไม่พบฟอนต์ที่ตรงกับคำค้นหา'));
   return;
  }
  const itemByKey=new Map();
  if(typeof IntersectionObserver!=='undefined'){
   winPreviewObserver=new IntersectionObserver(entries=>{
    for(const entry of entries){
     if(!entry.isIntersecting)continue;
     const previewNode=entry.target.querySelector('.wf-preview');
     const fkey=previewNode?.dataset.fkey;
     const it=fkey?itemByKey.get(fkey):null;
     if(it&&previewNode){
      loadWinFontPreview(it,previewNode);
      winPreviewObserver?.unobserve(entry.target);
     }
    }
   },{root:listEl,rootMargin:'120px 0px'});
  }
  const frag=document.createDocumentFragment();
  for(const item of filtered){
   const fkey=item.path+'#'+(item.font_index||0);
   itemByKey.set(fkey,item);
   const row=el('div');
   row.className='wf-item'+(item.added?' added':'');
   row.dataset.fontName=item.name;
   row.dataset.postscript=item.postscript||'';
   const left=el('div');left.className='wf-info';
   const head=el('div');head.className='wf-head';
   const nm=el('span',item.name);nm.className='wf-name';
   head.append(nm);
   if(item.has_thai){let b=el('span','ไทย');b.className='wf-badge';head.append(b)}
   if(item.builtin){let b=el('span','ฟอนต์หลัก');b.className='wf-badge builtin';head.append(b)}
   else if(item.added){let b=el('span','เพิ่มแล้ว');b.className='wf-badge custom';head.append(b)}
   if(item.postscript){let ps=el('span',item.postscript);ps.className='wf-ps';head.append(ps)}
   const prev=el('div',sampleTxt);prev.className='wf-preview';prev.dataset.fkey=fkey;
   if(winPreviewFonts.has(fkey)){
    prev.style.fontFamily='"'+winPreviewFonts.get(fkey)+'","Noto Sans Thai",sans-serif';
   }
   left.append(head,prev);
   const actBtn=document.createElement('button');
   actBtn.type='button';
   if(item.builtin){
    actBtn.textContent='มีอยู่แล้ว';
    actBtn.className='mini wf-act builtin-pill';
    actBtn.disabled=true;
   }else if(item.added){
    actBtn.textContent='เอาออก';
    actBtn.className='mini wf-act remove';
    actBtn.onclick=()=>run(async()=>{
     actBtn.disabled=true;
     try{
      const res=await api('windows-fonts/remove',{name:item.installed_name||item.name,path:item.path,font_index:item.font_index||0});
      item.added=false;item.custom=false;item.installed_name='';
      if(Array.isArray(res.fonts)&&res.fonts.length){
       availableFonts=[...res.fonts];fonts=[...res.fonts];
       syncFontOptions(true);syncTextBarValues();
      }
      statusEl.textContent=res.note||'นำฟอนต์ออกแล้ว';
      info(res.note||'นำฟอนต์ออกแล้ว');
      renderList();
     }finally{actBtn.disabled=false}
    });
   }else{
    actBtn.textContent='+ เพิ่ม';
    actBtn.className='mini primary wf-act add';
    actBtn.onclick=()=>run(async()=>{
     actBtn.disabled=true;
     try{
      const res=await api('windows-fonts/add',{path:item.path,font_index:item.font_index||0,name:item.name});
      item.added=true;item.custom=true;item.installed_name=res.font?.name||item.name;
      if(Array.isArray(res.fonts)&&res.fonts.length){
       availableFonts=[...res.fonts];fonts=[...res.fonts];
       syncFontOptions(true);syncTextBarValues();
      }
      statusEl.textContent=res.note||'เพิ่มฟอนต์แล้ว';
      info(res.note||'เพิ่มฟอนต์แล้ว');
      renderList();
     }finally{actBtn.disabled=false}
    });
   }
   row.append(left,actBtn);
   frag.append(row);
   if(winPreviewObserver)winPreviewObserver.observe(row);
  }
  listEl.append(frag);
 };
 const loadList=async(force=false)=>{
  countEl.textContent='กำลังสแกนฟอนต์ที่ติดตั้งใน Windows…';
  try{
   const res=await api('windows-fonts'+(force?'?refresh=1':''));
   allItems=Array.isArray(res.fonts)?res.fonts:[];
   if(Array.isArray(res.all_fonts)&&res.all_fonts.length){
    availableFonts=[...res.all_fonts];fonts=[...res.all_fonts];
    syncFontOptions(true);
   }
   renderList();
  }catch(err){
   countEl.textContent='สแกนฟอนต์ไม่สำเร็จ: '+err.message;
  }
 };
 searchInput.oninput=renderList;
 thaiOnly.onchange=renderList;
 sampleInput.oninput=()=>{
  const txt=sampleInput.value||'สวัสดี! ตัวอย่างข้อความภาษาไทย 0123';
  listEl.querySelectorAll('.wf-preview').forEach(p=>{p.textContent=txt});
 };
 searchInput.focus();
 await loadList(false);
}
async function openPresetEditor(isNew=false,draftOverride=null){
 const requestedProfileId=draftOverride?.profileId||$('presetSelect')?.value||selectedPreset||'';
 await loadPresets(true);
 const names=Object.keys(fontPresets);
 const currentId=(requestedProfileId&&Object.prototype.hasOwnProperty.call(fontPresets,requestedProfileId))
  ?requestedProfileId
  :(selectedPreset&&Object.prototype.hasOwnProperty.call(fontPresets,selectedPreset)
    ?selectedPreset
    :(names[0]||'1. มังฮวาเกาหลี'));
 const baseFonts=draftOverride?.draftFonts?cloneProfileFonts(draftOverride.draftFonts):(fontPresets[currentId]||{});
 const editingProfile=cloneProfileRecord(currentId,baseFonts);
 const fontList=availableFonts.length?[...availableFonts]:[...fonts];
 let m=modal(isNew?'เพิ่มโปรไฟล์ฟอนต์ใหม่':'ตั้งค่าฟอนต์ — '+editingProfile.id);
 m.dataset.profileId=editingProfile.id;
 let nameInput=null;
 if(isNew){
  let lbl=el('label','ชื่อโปรไฟล์ใหม่');
  nameInput=el('input');nameInput.id='newPresetName';nameInput.placeholder='เช่น 3. โรแมนซ์ / แฟนตาซี';
  if(draftOverride?.newName)nameInput.value=draftOverride.newName;
  lbl.append(nameInput);m.append(lbl)
 }
 let headTools=el('div');headTools.className='preset-head-tools';
 let headHint=el('small','เลือกฟอนต์ประจำประเภทบับเบิ้ลทั้ง 9 แบบ');
 let addWinBtn=btn('+ เพิ่มฟอนต์จาก Windows',()=>{
  const draftFonts={};
  for(const [k,s] of Object.entries(selects))draftFonts[k]=s.value;
  return openWindowsFontsModal({
   isNew,
   profileId:editingProfile.id,
   newName:nameInput?nameInput.value:'',
   draftFonts
  });
 });
 addWinBtn.className='mini btn-win-font';
 addWinBtn.style.width='auto';
 addWinBtn.id='presetAddWinFontBtn';
 headTools.append(headHint,addWinBtn);
 m.append(headTools);
 let grid=el('div');grid.className='preset-grid';
 grid.dataset.profileId=editingProfile.id;
 const selects={};
 for(const [ftype,flabel] of FRAME_OPTIONS){
  let row=el('div');row.className='preset-row';
  row.append(el('small',flabel));
  let s=el('select');s.dataset.ftype=ftype;s.dataset.profileId=editingProfile.id;
  fillFontSelect(s,fontList,editingProfile.fonts[ftype],'TH Sarabun New Bold');
  selects[ftype]=s;row.append(s);grid.append(row)
 }
 let status=el('p','');
 let actions=el('div');actions.className='modal-actions';
 let cancelBtn=btn('ยกเลิก',()=>$('dialog').close());
 let saveBtn=btn(isNew?'สร้างและบันทึกโปรไฟล์':'บันทึกโปรไฟล์',async()=>{
  const targetId=isNew?nameInput.value.trim():editingProfile.id;
  if(!targetId){status.className='err-note';status.textContent='กรุณาระบุชื่อโปรไฟล์ก่อนบันทึก';nameInput?.focus();return}
  saveBtn.disabled=true;
  try{
   const draftFonts={};
   for(const [k,s] of Object.entries(selects))draftFonts[k]=s.value;
   const payloadProfile=cloneProfileRecord(targetId,draftFonts);
   const res=await api('font-presets',{name:payloadProfile.id,mapping:cloneProfileFonts(payloadProfile.fonts)});
   presetsVersion++;
   fontPresets=clonePresetsMap(res.presets||{});
   selectedPreset=res.name||payloadProfile.id;
   renderPresets();
   if(key)await api(key+'/font-preset',{preset:selectedPreset});
   info(res.note);$('dialog').close()
  }catch(err){status.className='err-note';status.textContent=err.message}
  finally{saveBtn.disabled=false}
 });
 saveBtn.className='primary';saveBtn.id='savePresetBtn';
 actions.append(cancelBtn,saveBtn);
 m.append(grid,status,actions);
 if(nameInput)nameInput.focus()
}
async function centerSelectedBubblesInVisualCenter(){
 const p=page();
 if(!p||maskEdit||cropMode||brushMode||eraserMode)return;
 const targets=getSelectedBubbles();
 if(!targets.length){info('เลือกกรอบข้อความก่อนจัดกึ่งกลาง (Shift+C)');return}
 const W=p.width, H=p.height;
 const textTargets=targets.filter(tb=>tb&&tb.translation&&tb.translation.trim()&&(tb.text_layer?.editor_box||tb.text_layer?.box));
 if(!textTargets.length){info('กรอบที่เลือกยังไม่มีข้อความไทยสำหรับจัดกึ่งกลาง');return}
 const missingVcIds=textTargets.filter(tb=>!hasCachedVisualCenter(tb)).map(tb=>tb.id);
 if(missingVcIds.length){await ensureBubblesVisualCenters(missingVcIds)}
 const safeCenterForBubble=tb=>{
  const vc=getBubbleVisualCenter(tb);
  const nb=normalizeBox4(tb.box)||normalizeBox4(tb.text_layer?.bubble_box);
  if(nb){
   const gx=(nb[0]+nb[2])*0.5, gy=(nb[1]+nb[3])*0.5;
   if(!vc||!isVisualCenterValidForBox(vc,nb))return [gx,gy];
  }
  return vc;
 };
 if(textTargets.length>1){
  const before=captureGroupProps(textTargets);
  const batchItems=[];
  for(const tb of textTargets){
   const vc=safeCenterForBubble(tb);
   if(!vc)continue;
   const [x0,y0,x1,y1]=bounds(tb);
   const bw=x1-x0, bh=y1-y0;
   if(bw<=0||bh<=0)continue;
   const moved=softClampTranslate(vc[0]-bw*0.5,vc[1]-bh*0.5,bw,bh,W,H);
   tb.text_layer=tb.text_layer||{};
   if(Array.isArray(tb.box)&&tb.box.length===4)tb.text_layer.bubble_box=[...tb.box];
   tb.text_layer.editor_box=moved;
   tb.text_layer.box=moved;
   batchItems.push({id:tb.id,box:moved});
  }
  if(!batchItems.length)return;
  pushHistoryEntry(before,captureGroupProps(textTargets),'จัดกลางบับเบิล ('+batchItems.length+' กรอบ)');
  applyLiveBubblesStyle(textTargets);
  scheduleTextBar();
  queueBatchEdit(batchItems);
  await flush();
  info('จัดกึ่งกลางบับเบิล '+batchItems.length+' กรอบแล้ว','','success');
  return;
 }
 const tb=textTargets[0];
 const vc=safeCenterForBubble(tb);
 if(!vc)return;
 const before=captureTransform(tb);
 const [x0,y0,x1,y1]=bounds(tb);
 const bw=x1-x0, bh=y1-y0;
 if(bw<=0||bh<=0)return;
 const moved=softClampTranslate(vc[0]-bw*0.5,vc[1]-bh*0.5,bw,bh,W,H);
 tb.text_layer=tb.text_layer||{};
 if(Array.isArray(tb.box)&&tb.box.length===4)tb.text_layer.bubble_box=[...tb.box];
 tb.text_layer.editor_box=moved;
 tb.text_layer.box=moved;
 pushTransformHistory(before,captureTransform(tb),'จัดกลางบับเบิล');
 applyLiveBubbleStyle();
 scheduleTextBar();
 queueEdit({box:moved});
 await flush();
 info('จัดข้อความเข้ากึ่งกลางบับเบิลแล้ว','','success');
}
const commands={
 ocrOptions:['1 OCR ทุกหน้า (เลือกภาษาและโมเดล)',openOcrModal,'1'],
 advanced:['เครื่องมือเดิม · Smart Guides, Lasso, OCR ทางเลือก',async()=>{await flush();const r=await api(key+'/legacy',{});info('เปิดเครื่องมือเดิมแล้ว บันทึก JSON แล้วเปิดกลับใน Studio · '+r.path,r.path)},''],
 stitch:['SmartStitch · รวม/แบ่งหน้าเป็นโปรเจกต์ใหม่',()=>{const m=modal('SmartStitch');m.insertAdjacentHTML('beforeend','<label>ความสูงเป้าหมาย <input id="stitchH" type="number" value="15000"></label><label>ความกว้าง <input id="stitchW" type="number" value="720"></label>');m.append(btn('สร้างโปรเจกต์',async()=>{const height=+$('stitchH').value,width=+$('stitchW').value;$('dialog').close();await flush();await withBusy(async()=>{const r=await api(key+'/stitch',{height,width});if(r){await project(r.key,r.name);info(r.note||'รวมและแบ่งหน้าเรียบร้อย','','success')}},'กำลังรวมและแบ่งหน้า…')}))},''],
 rebuild:['สร้าง Mask ใหม่ตาม Margin/Grow',async()=>{if(!maskEdit||maskFreehand)return;await strokeWrites.catch(()=>{});const loadSeq=info('กำลังสร้าง Mask ใหม่…','','loading');try{const r=await api(key+'/page/'+n+'/mask_rebuild',{id,margin:+$('maskMargin').value,grow:+$('maskGrow').value});resetMaskStrokeState();invalidateCurrentPageMaskCache(id);hasMaskPreview=false;maskPreviewOn=false;image();bars();info(r.note||'สร้าง Mask ใหม่แล้ว','','success')}catch(e){info(e?.message||'สร้าง Mask ใหม่ไม่สำเร็จ','','error');throw e}finally{clearLoadingNotice(loadSeq)}},''],
 pipette:['ดูดสีพื้นจากภาพ',()=>{if(maskEdit){samplingPixel=true;info('คลิกบนภาพเพื่อเลือกสีพื้นต้นฉบับ')}} ,''],
 batchMask:['2 Mask ทุกหน้า',()=>batch('mask',{},'original'),'2'],
 batchClean:['3 Clean ทุกหน้า',()=>batch('clean',{},'clean'),'3'],
 sfxMaskPage:['✨ สแกน Mask SFX หน้านี้ (ตรวจก่อนคลีน)',runSfxMaskCurrentPage,''],
 sfxCleanAll:['✨ สแกน + คลีน SFX ทั้งตอนอัตโนมัติ',runSfxCleanAllPages,''],
 move:['Move / Transform (ย้าย/ย่อขยาย 8 มุม · Alt+ลาก ก๊อปปี้)',async()=>{if(maskEdit){prevMove=true;cancelMaskEdit(true);return}if(cropMode)cancelCropMode(true);if(brushMode){exitBrushMode(true,true);return}if(eraserMode){exitEraserMode(true,true);return}if(typeMode){await exitTypeMode(true,true);move=true;bars();syncSelectionHandlesOnly();if((page()?.image_overlays?.length||0)>0)renderImageOverlays();return}drawFrame=false;move=!move;const needViewSwitch=move&&bubble()?.translation?.trim()&&view!=='thai';if(needViewSwitch)view='thai';bars();if(needViewSwitch){image();if(!syncOverlayModeState())draw()}else{syncSelectionHandlesOnly();if((page()?.image_overlays?.length||0)>0)renderImageOverlays()}},'V'],
 typeTool:['แก้ไขข้อความบนภาพ (Type Tool · คลิกแก้ทันที / คลิกที่ว่างสร้างกรอบใหม่)',toggleTypeTool,'T'],
 centerInBubble:['จัดข้อความเข้ากึ่งกลางบับเบิล (Visual Center · รองรับ Multi-Select)',centerSelectedBubblesInVisualCenter,'Shift+C'],
 addFrame:['สร้างกรอบบอลลูนใหม่',async()=>{if(!page())return;if(maskEdit)cancelMaskEdit(true);if(cropMode)cancelCropMode(true);if(brushMode)exitBrushMode(false,true);if(eraserMode)exitEraserMode(false,true);if(typeMode)await exitTypeMode(true,true);const hadMove=move;move=false;drawFrame=!drawFrame;bars();if(hadMove)syncSelectionHandlesOnly();info(drawFrame?'ลากบนภาพเพื่อวาดกรอบใหม่ (กด Esc เพื่อยกเลิก)':'','','success')},'N'],
 brushMode:['แปรงระบายสี Brush (Hardness 100% · Alt+คลิก ดูดสี · [/] ปรับขนาด)',startBrushMode,'B'],
 brushDone:['ออกจากโหมด Brush กลับสู่โหมด Move',()=>exitBrushMode(true,false),'V'],
 eraserMode:['ยางลบคืนภาพต้นฉบับ Eraser (ลบจุดคลีนเพี้ยนคืน Original Image · [/] ปรับขนาด)',startEraserMode,'E'],
 eraserDone:['ออกจากโหมดยางลบ Eraser กลับสู่โหมด Move',()=>exitEraserMode(true,false),'V'],
 shortcuts:['หน้าต่างคีย์ลัดทั้งหมด (Keyboard Shortcuts)',()=>openShortcutsModal(),'?'],
 deleteFrame:['ลบกรอบที่เลือก (รองรับ Multi-Select)',()=>{const ids=getSelectedIds();if(!ids.length){info('เลือกกรอบก่อนลบ');return}return deleteBubblesByIds(ids)},'Del'],
 rapidBubble:['RapidOCR ช่องนี้',()=>{const b=bubble();if(!b){info('เลือกกรอบข้อความก่อนอ่าน RapidOCR');return}return command('ocr_bubble',false,{lang:ocrLang,rotation:bubbleRotation(b)})},''],
 applyPreset:['จัดฟอนต์ตามโปรไฟล์',applyFontPreset,''],
 editPreset:['ตั้งค่าฟอนต์โปรไฟล์',()=>openPresetEditor(false),''],
 newPreset:['เพิ่มโปรไฟล์ฟอนต์ใหม่',()=>openPresetEditor(true),''],
 windowsFonts:['เพิ่มฟอนต์จาก Windows (ติดตั้งในเครื่อง)',()=>openWindowsFontsModal(),''],
 maskEdit:['แก้ Mask รายช่อง (Ctrl+Wheel ปรับขนาดพู่กัน)',()=>(maskEdit&&!maskFreehand)?cancelMaskEdit():startMaskEdit(),'M'],
 freehandClean:['คลีนอิสระ Remove Tool (ระบายจุดไหนก็ได้ไม่ต้องสร้างกรอบ)',()=>(maskEdit&&maskFreehand)?cancelMaskEdit():startFreehandClean(),'J'],
 maskUndo:['ย้อน Mask',undoMaskEdit,''],
 diffusionRepair:['วาดซ่อมด้วย BrushNet',aiInpaintMask,''],
 maskPreview:['Preview Clean รายช่อง',previewMask,''],
 maskApply:['บันทึกผล Clean (ตกลง)',applyMaskEdit,'Enter'],
 maskCancel:['ยกเลิกแก้ Mask',()=>cancelMaskEdit(),'Esc'],
 cropMode:['Crop ตัดขอบภาพสไตล์ Photoshop',()=>cropMode?cancelCropMode():startCropMode(),'C'],
 cropReset:['รีเซ็ตกรอบ Crop เต็มภาพ',resetCropRect,''],
 cropApply:['ยืนยัน Crop ภาพ',applyCropMode,'Enter'],
 cropCancel:['ยกเลิก Crop ภาพ',()=>cancelCropMode(),'Esc'],
 txtModal:['ส่งออก / นำเข้าคำแปล TXT (OCR คำ)',openTxtModal,'O'],
 saveJson:['บันทึกโปรเจกต์ JSON',()=>saveProjectJson(false),'Ctrl+S'],
 saveJsonAs:['บันทึกโปรเจกต์ JSON เป็นไฟล์ใหม่ (Save As)',()=>saveProjectJson(true),'Ctrl+Shift+S'],
 undoTransform:['Undo ย้อนการปรับตำแหน่ง/ขนาด/หมุน/fx',performUndo,'Ctrl+Z'],
 redoTransform:['Redo ทำซ้ำการปรับตำแหน่ง/ขนาด/หมุน/fx',performRedo,'Ctrl+Y'],
 gemini:['Gemini แปลทั้งหน้า',()=>command('translate',true),''],
 polish:['เกลาสำนวนกรอบนี้',()=>command('translate'),''],
 fx:['ดูดสี Auto fx',()=>command('fx'),''],
 reset:['ล้าง fx',async()=>{
  const targets=getSelectedBubbles();
  if(targets.length>1){
   const before=captureGroupProps(targets);
   const items=targets.map(item=>{
    const l=item.text_layer||(item.text_layer={});
    l.stroke=cloneStroke(null);l.gradient=cloneGradient(null);l.color_overlay=cloneColorOverlay(null);l.outer_glow=cloneOuterGlow(null);l.motion_blur=cloneMotionBlur(null);
    return {id:item.id,style:{}};
   });
   pushHistoryEntry(before,captureGroupProps(targets),'การล้าง fx ('+targets.length+' กรอบ)');
   queueBatchEdit(items);await flush();
   sidebar();inspect();draw();
   return;
  }
  const b=bubble(),before=b?captureStyle(b):null;
  const res=await command('edit',false,{style:{}});
  if(res&&before&&bubble())pushStyleHistory(before,captureStyle(bubble()),'การล้าง fx');
  return res;
 },''],
 zoomIn:['ซูมเข้าตามปลายเมาส์ (Zoom In)',()=>scale(zoom*1.2),'Alt+Wheel ↑'],
 zoomOut:['ซูมออกตามปลายเมาส์ (Zoom Out)',()=>scale(zoom*.83),'Alt+Wheel ↓'],
 panHand:['แพน / เลื่อนภาพ (Hand Tool · ใช้ได้ทุกโหมด)',()=>info('กด Spacebar ค้าง + คลิกซ้ายค้างลากเพื่อแพนภาพได้ในทุกโหมด'),'Space+Drag'],
 eyedropText:['ดูดสีข้อความจากภาพ (Eyedropper)',()=>toggleButtonEyedropper('text'),''],
 eyedropStroke:['ดูดสี Stroke จากภาพ (หรือ Alt+Click ในหน้าต่างสี)',()=>toggleButtonEyedropper('stroke'),'Alt+Click'],
 fit:['ซูมพอดีหน้า (Fit)',()=>{fit();draw();centerViewport(false)},'0'],
 compareOriginal:['เทียบภาพต้นฉบับ + Text (เปิด/ปิดตา)',toggleCompareOriginal,'Tab'],
 left:['พับ/กาง แผงซ้าย',()=>side('left'),'['],
 right:['พับ/กาง แผงขวา (Inspector)',()=>side('right'),']'],
 settings:['ตั้งค่า (Gemini API Key / ขนาด UI / อัปเดตโปรแกรม)',()=>openSettingsModal(false),''],
 toggleSelectionFill:['เปิด/ปิด แสดงสีพื้นหลังในกรอบที่เลือก (Selection Fill)',()=>{
  const on=applySelectionFillSetting(!showSelectionFill,true);
  info(on?'เปิดแสดงสีพื้นหลังในกรอบที่เลือก (Selection Fill) แล้ว':'ปิดสีพื้นหลังในกรอบที่เลือกแล้ว (กรอบโปร่งใส · เส้นขอบ/จุดลากยังใช้งานได้ปกติ)');
 },''],
 updateModal:['ตรวจสอบ / อัปเดตโปรแกรม (Code-Only Update)',()=>openUpdateModal(),''],
 export:['ส่งออก PSD / MTP',()=>exportModal('all'),''],
 exportCurrentPage:['ส่งออก PSD เฉพาะหน้านี้',()=>exportModal('current'),''],
 exportJpg:['ส่งออก JPG (ภาพสำเร็จรูป)',()=>exportModal('all','jpg'),''],
 exportPng:['ส่งออก PNG (ภาพสำเร็จรูปไม่บีบอัด)',()=>exportModal('all','png'),''],
 openPsd:['เปิดไฟล์ .psd (เดี่ยว / หลายหน้า)',openPsdFiles,''],
 openPsdFolder:['เปิดโฟลเดอร์ .psd',openPsdFolder,''],
 open:['เปิดโปรเจกต์',projectList,''],
 create:['สร้างโปรเจกต์',()=>$('files').click(),'']
};
function openShortcutsModal(){
 const m=modal('⌨ คีย์ลัดทั้งหมด (Keyboard Shortcuts)');
 const wrap=el('div');wrap.id='shortcutsModal';wrap.className='shortcuts-grid';
 const groups=[
  ['เครื่องมือวาด & คลีนภาพ',[
   ['แปรงระบายสี Brush (Hardness 100%)',['B','ิ']],
   ['ยางลบคืนภาพต้นฉบับ (ลบคลีนคืน Original Image)',['E','ำ']],
   ['ปรับขนาดหัวแปรง Brush / ยางลบ Eraser',['[',']','Ctrl+Wheel']],
   ['คลีนอิสระ Remove Tool (LaMa)',['J','่']],
   ['แก้ Mask รายช่อง',['M','ท']],
   ['Crop ตัด / ขยายขอบภาพ',['C','แ']]
  ]],
  ['ข้อความ & การจัดวาง',[
   ['Move / Transform (ย้าย / ย่อขยาย / หมุน)',['V','อ']],
   ['Type Tool แก้ไขข้อความบนภาพโดยตรง',['T','ะ']],
   ['สร้างกรอบบอลลูนใหม่',['N','ื']],
   ['จัดข้อความเข้ากึ่งกลางบับเบิล (Visual Center)',['Shift+C']],
   ['ส่งออก / นำเข้าคำแปล TXT (OCR คำ)',['O','น']],
   ['ลบกรอบหรือภาพซ้อนที่เลือก',['Del']]
  ]],
  ['มุมมอง & คำสั่งทั่วไป',[
   ['เปิด/ปิดตา เทียบภาพต้นฉบับ + Text',['Tab']],
   ['ซูมเข้า / ออกตามเมาส์ · แพนภาพ',['Alt+Wheel','Space+Drag']],
   ['รีเซ็ตซูมพอดีหน้า (Fit)',['0']],
   ['ย้อนกลับ / ทำซ้ำ (Undo / Redo)',['Ctrl+Z','Ctrl+Y']],
   ['บันทึกโปรเจกต์ JSON',['Ctrl+S']],
   ['Command Palette (ค้นหาคำสั่งทั้งหมด)',['Ctrl+K']],
   ['เปิดหน้าต่างคีย์ลัดนี้',['?']]
  ]]
 ];
 for(const [title,rows] of groups){
  const sec=el('section');sec.className='shortcuts-group';
  sec.append(el('h3',title));
  const list=el('div');list.className='shortcuts-list';
  for(const [label,keys] of rows){
   const row=el('div');row.className='shortcut-row';
   const keysWrap=el('span');keysWrap.className='shortcut-keys';
   for(const k of keys)keysWrap.append(el('kbd',k));
   row.append(el('span',label),keysWrap);
   list.append(row);
  }
  sec.append(list);
  wrap.append(sec);
 }
 m.append(wrap);
}
function palette(){
 let m=modal('Command Palette'),input=el('input'),list=el('div');
 input.placeholder='ค้นหาคำสั่งหรือคีย์ลัด…';m.append(input,list);
 function filter(){
  list.replaceChildren();
  const q=input.value.toLowerCase();
  for(let [label,fn,shortcut] of Object.values(commands)){
   if(label.toLowerCase().includes(q)||shortcut.toLowerCase().includes(q)){
    let b=btn('',()=>{$('dialog').close();return fn()});
    b.className='pal-item';
    b.append(el('span',label),shortcut?el('kbd',shortcut):el('span',''));
    list.append(b)
   }
  }
 }
 input.oninput=filter;
 input.onkeydown=e=>{const c=shortcutCode(e);if(c==='Enter'||c==='NumpadEnter')list.firstChild?.click();if(c==='ArrowDown')list.firstChild?.focus()};
 filter();input.focus()
}
function openOcrModal(){
 if(!key||!pages.length){info('เปิดโปรเจกต์ก่อนเริ่ม OCR');return}
 let m=modal('ตั้งค่า OCR ทุกหน้า');
 m.insertAdjacentHTML('beforeend',
  '<label>ภาษา OCR<select id="ocrLang">'
  +'<option value="ko+en">ko+en — เกาหลี + อังกฤษ (ค่าเริ่มต้น)</option>'
  +'<option value="en">en — อังกฤษ</option>'
  +'<option value="zh+en">zh+en — จีนตัวย่อ</option>'
  +'<option value="zh_tw+en">zh_tw+en — จีนตัวเต็ม</option>'
  +'</select></label>'
  +'<label>โมเดล / เอนจิน OCR<select id="ocrEngine">'
  +'<option value="rapid">RapidOCR (ONNX — เร็ว แนะนำ)</option>'
  +'<option value="paddle">PaddleOCR (ขั้นสูง)</option>'
  +'<option value="easy">EasyOCR (พื้นฐาน)</option>'
  +'</select></label>'
 );
 $('ocrLang').value=ocrLang;
 $('ocrEngine').value=ocrEngine;
 $('ocrLang').onchange=()=>{ocrLang=$('ocrLang').value;sessionStorage.setItem('studio-ocr-lang',ocrLang)};
 $('ocrEngine').onchange=()=>{ocrEngine=$('ocrEngine').value;sessionStorage.setItem('studio-ocr-engine',ocrEngine)};
 if(pages.some(p=>p.bubbles.length)){
  let w=el('div','โปรเจกต์นี้มีกรอบข้อความอยู่แล้ว การเริ่ม OCR ใหม่จะแทนที่กรอบ คำแปล และผลคลีนเดิมทั้งหมด');
  w.className='warn-note';m.append(w)
 }
 let actions=el('div');actions.className='modal-actions';
 let cancelBtn=btn('ยกเลิก',()=>$('dialog').close());
 let startBtn=btn('เริ่ม OCR ทุกหน้า',async()=>{
  ocrLang=$('ocrLang').value;ocrEngine=$('ocrEngine').value;
  sessionStorage.setItem('studio-ocr-lang',ocrLang);
  sessionStorage.setItem('studio-ocr-engine',ocrEngine);
  $('dialog').close();
  await batch('ocr',{replace:true,lang:ocrLang,engine:ocrEngine},'original')
 });
 startBtn.className='primary';startBtn.id='startOcrBtn';
 actions.append(cancelBtn,startBtn);
 m.append(actions)
}
async function openTxtModal(){
 if(!key){info('เปิดโปรเจกต์ก่อนส่งออก TXT');return}
 if(typeEditor&&!typeEditor.committing)await closeTypeEditor(true);
 await flush();
 let m=modal('ส่งออก / นำเข้าคำแปล TXT');
 let bar=el('div');bar.className='txt-bar';
 let fmt=el('select');fmt.id='txtMode';
 fmt.append(new Option('แบบรหัสกรอบ (id_template)','id_template'),new Option('แบบเลขข้อ (numbered)','numbered'),new Option('ต้นฉบับล้วน (plain_lines)','plain_lines'));
 let area=el('textarea');area.id='txtArea';area.className='txt-area';area.placeholder='วางคำแปลภาษาไทย หรือโหลดจากไฟล์ .txt แล้วกดนำเข้า…';
 let status=el('p','');status.id='txtStatus';
 let filename='manhwa_ocr.txt';
 async function loadExport(){
  const res=await api(key+'/txt?mode='+encodeURIComponent(fmt.value));
  area.value=res.text;filename=res.filename||'manhwa_ocr.txt';
  status.textContent='พร้อมคัดลอก บันทึก หรือวางคำแปลเพื่อนำเข้ากลับเข้าโปรเจกต์'
 }
 fmt.onchange=()=>run(loadExport);
 let copyBtn=btn('คัดลอก',async()=>{
  try{await navigator.clipboard.writeText(area.value)}catch{area.select();document.execCommand('copy')}
  status.textContent='คัดลอกข้อความแล้ว'
 });
 let saveBtn=btn('บันทึก _ocr.txt',async()=>{
  saveBtn.disabled=true;
  try{
   const res=await api(key+'/txt/save',{mode:fmt.value,text:area.value});
   if(res.cancelled){status.textContent='ยกเลิกการบันทึก';return}
   status.replaceChildren(el('span',res.note+' '),Object.assign(btn('📂 เปิดโฟลเดอร์',()=>api('reveal',{path:res.path})),{className:'mini btn-reveal'}));
   info(res.note,res.path)
  }finally{saveBtn.disabled=false}
 });
 let loadBtn=btn('เปิดไฟล์ .txt',async()=>{
  loadBtn.disabled=true;
  try{
   const res=await api('open-txt',{});
   if(!res||res.cancelled)return;
   area.value=res.text;
   status.className='';status.textContent='โหลดไฟล์ '+res.filename+' แล้ว — กด "นำเข้าคำแปลกลับเข้าโปรเจกต์"'
  }catch{
   $('txtFile').click()
  }finally{loadBtn.disabled=false}
 });
 $('txtFile').onchange=async()=>{
  let f=$('txtFile').files[0];if(!f)return;
  area.value=await f.text();$('txtFile').value='';
  status.className='';status.textContent='โหลดไฟล์ '+f.name+' แล้ว — กด "นำเข้าคำแปลกลับเข้าโปรเจกต์"'
 };
 let importBtn=btn('นำเข้าคำแปลกลับเข้าโปรเจกต์',async()=>{
  if(!area.value.trim()){
   status.className='err-note';status.textContent='กรุณาวางคำแปลหรือเปิดไฟล์ .txt ก่อนนำเข้า';return
  }
  importBtn.disabled=true;
  importBtn.textContent='กำลังนำเข้าและจัดวาง…';
  status.className='';status.textContent='กำลังจับคู่คำแปลและจัดวางข้อความ…';
  const loadSeq=info('กำลังนำเข้าและจัดวางคำแปล…','','loading');
  try{
   const res=await api(key+'/txt/import',{text:area.value});
   pages=res.pages;
   if(Array.isArray(pages))pages.forEach(normalizePageBubbleCoords);
   if(!bubble())id=page()?.bubbles[0]?.id||'';
   view='thai';refresh();
   $('dialog').close();
   info(res.note||'นำเข้าคำแปลสำเร็จ','','success')
  }catch(err){
   status.className='err-note';
   status.textContent='นำเข้าไม่สำเร็จ: '+err.message;
   info('นำเข้าคำแปลไม่สำเร็จ: '+(err?.message||'เกิดข้อผิดพลาด'),'','error')
  }
  finally{importBtn.disabled=false;importBtn.textContent='นำเข้าคำแปลกลับเข้าโปรเจกต์';clearLoadingNotice(loadSeq)}
 });
 importBtn.className='primary';importBtn.id='txtImportBtn';
 bar.append(fmt,copyBtn,saveBtn,loadBtn);
 m.append(bar,area,importBtn,status);
 await loadExport()
}
async function exportModal(defaultScope='all',defaultFormat=null){
 if(!key)return;
 if(typeEditor&&!typeEditor.committing)await closeTypeEditor(true);
 await flush();
 let m=modal('ส่งออกโปรเจกต์');
 const lastDir=localStorage.getItem('studio-export-dir')||'';
 const savedJpgQ=Math.max(80,Math.min(100,Math.round(Number(localStorage.getItem('studio-jpg-quality')||95))||95));
 const curIdx=Math.max(0,Math.min(Math.max(0,pages.length-1),Number.isInteger(n)?n:0));
 const curNum=curIdx+1;
 const totalPages=pages.length||1;
 const initScope=(defaultScope==='current')?'current':'all';
 m.insertAdjacentHTML('beforeend',
  '<label>โฟลเดอร์ปลายทาง</label>'
  +'<div class="export-dir-row"><input id="exportDir" readonly placeholder="โฟลเดอร์โปรเจกต์ (กดเลือกโฟลเดอร์เพื่อเปลี่ยน)"><button type="button" id="pickExportDir">📂 เลือกโฟลเดอร์…</button></div>'
  +'<label id="exportBackendRow">Backend<select id="backend"><option value="photopea">Photopea Headless</option><option value="photoshop">Adobe Photoshop</option></select></label>'
  +'<label>รูปแบบ<select id="format"><option value="psd">PSD</option><option value="jpg">JPG (ภาพสำเร็จรูป)</option><option value="png">PNG (ภาพสำเร็จรูปไม่บีบอัด)</option><option value="mtp">MTP</option><option value="all">PSD + MTP</option></select></label>'
  +'<label>ขอบเขต<select id="exportScope">'
  +'<option value="current">เฉพาะหน้านี้ (หน้า '+curNum+')</option>'
  +'<option value="all">ทุกหน้าในโปรเจกต์ ('+totalPages+' หน้า)</option>'
  +'</select></label>'
  +'<div id="exportJpgOpts" class="jpg-export-opts" hidden>'
  +'<div id="exportJpgQualityWrap">'
  +'<div class="jpg-quality-row"><label for="jpgQuality">คุณภาพ JPG</label><output id="jpgQualityVal">'+savedJpgQ+'%</output></div>'
  +'<input type="range" id="jpgQuality" min="80" max="100" step="1" value="'+savedJpgQ+'" aria-label="คุณภาพ JPG (%)">'
  +'</div>'
  +'<label><input type="checkbox" id="jpgIncludeOverlays" checked> รวมข้อความไทย + fx + ภาพเครดิต</label>'
  +'</div>'
  +'<label id="exportFxRow"><input type="checkbox" id="fxOn" checked> แนบ Live Layer Style</label>'
  +'<label><input type="checkbox" id="drive"> อัปโหลด Google Drive</label>'
  +'<progress max="100" value="0"></progress><output id="exportStatus" aria-live="polite"></output><div id="exportResult"></div>'
 );
 $('exportDir').value=lastDir;
 $('exportScope').value=initScope;
 if(defaultFormat&&['psd','jpg','png','mtp','all'].includes(defaultFormat))$('format').value=defaultFormat;
 else if(initScope==='current')$('format').value='psd';
 const syncExportFormatUi=()=>{
  const fmt=$('format')?.value;
  const isJpg=fmt==='jpg';
  const isPng=fmt==='png';
  const isImage=isJpg||isPng;
  if($('exportBackendRow'))$('exportBackendRow').hidden=isImage;
  if($('exportFxRow'))$('exportFxRow').hidden=isImage;
  if($('exportJpgOpts'))$('exportJpgOpts').hidden=!isImage;
  if($('exportJpgQualityWrap'))$('exportJpgQualityWrap').hidden=!isJpg;
 };
 $('format').onchange=syncExportFormatUi;
 $('jpgQuality').oninput=()=>{
  const q=Math.max(80,Math.min(100,Math.round(Number($('jpgQuality').value||95))));
  if($('jpgQualityVal'))$('jpgQualityVal').textContent=q+'%';
  try{localStorage.setItem('studio-jpg-quality',String(q))}catch{}
 };
 syncExportFormatUi();
 $('pickExportDir').onclick=()=>run(async()=>{
  submit.disabled=true;submit.classList.add('working');submit.textContent='กำลังเลือกโฟลเดอร์…';try{
  const res=await api('pick-folder',{title:'เลือกโฟลเดอร์ปลายทางสำหรับ Export PSD / JPG / PNG / MTP',initial_dir:$('exportDir').value});
  if(res&&!res.cancelled&&res.path){$('exportDir').value=res.path;localStorage.setItem('studio-export-dir',res.path)}else{info('ยกเลิกการเลือกโฟลเดอร์')}
  }finally{submit.disabled=false;submit.classList.remove('working');submit.textContent='ส่งออก'}
 });
 let bar=m.querySelector('progress'),outBox=$('exportResult');
 let submit=btn('ส่งออก',async()=>{
  submit.disabled=true;submit.classList.add('working');submit.textContent='กำลังส่งออก...';$('close').disabled=true;$('dialog').oncancel=e=>e.preventDefault();$('pickExportDir').disabled=true;outBox.replaceChildren();bar.value=0;const status=$('exportStatus');status.className='';status.textContent='0% · กำลังเตรียมส่งออก';
  const fmtVal=$('format')?.value||'psd';
  const fmtLabel=fmtVal.toUpperCase();
  const scopeVal=$('exportScope')?.value==='current'?'current':'all';
  const scopeLabel=scopeVal==='current'?(' เฉพาะหน้า '+curNum):'';
  const loadSeq=info('กำลังส่งออก '+fmtLabel+scopeLabel+'…','','loading');
  try{
   const dest=$('exportDir').value.trim();
   const jpgQ=Math.max(80,Math.min(100,Math.round(Number($('jpgQuality')?.value||95))));
   const incOv=!!$('jpgIncludeOverlays')?.checked;
   const j=await api(key+'/export',{
    backend:$('backend').value,
    format:fmtVal,
    scope:scopeVal,
    page_index:curIdx,
    fx:$('fxOn').checked,
    jpg_quality:jpgQ,
    include_overlays:incOv,
    drive:$('drive').checked,
    destination:dest
   });
   while(true){
    let r=await api('jobs/'+j+'/progress');bar.value=r.value;status.textContent=r.value+'% · '+(r.status||'กำลังประมวลผล');
    if(r.done){
     for(let f of r.files){let a=el('a',f);a.href='/api/jobs/'+j+'/file/'+encodeURIComponent(f);a.download=f;outBox.append(el('br'),a)}
     if(r.error){status.textContent='ส่งออกไม่สำเร็จ';outBox.append(el('p',r.error));info(r.error,'','error')}
     else{
      const target=(r.paths&&r.paths[0])||r.folder;
      const fileSummary=Array.isArray(r.files)&&r.files.length===1?r.files[0]:(Array.isArray(r.files)&&r.files.length>1?(r.files.length+' ไฟล์'):'');
      status.textContent='✓ 100% · '+(r.status||(fileSummary?'ส่งออกสำเร็จ: '+fileSummary:'ส่งออกสำเร็จ'));
      status.className='export-ok';outBox.append(el('p',r.folder));
      let openBtn=btn('📂 เปิดโฟลเดอร์',()=>api('reveal',{path:target}));openBtn.className='btn-reveal';
      outBox.append(openBtn);
      info('ส่งออกสำเร็จ: '+(fileSummary?fileSummary+' · ':'')+r.folder,target,'success')
     }
     break
    }
    await new Promise(ok=>setTimeout(ok,500))
   }
  }catch(e){status.textContent='ส่งออกไม่สำเร็จ · '+e.message;info('ส่งออกไม่สำเร็จ: '+(e?.message||'เกิดข้อผิดพลาด'),'','error');throw e}finally{$('close').disabled=false;$('dialog').oncancel=null;submit.disabled=false;submit.classList.remove('working');submit.textContent='ส่งออก';if($('pickExportDir'))$('pickExportDir').disabled=false;clearLoadingNotice(loadSeq)}
 });
 submit.className='primary';
 submit.id='exportSubmitBtn';
 m.append(submit)
}
document.onclick=e=>{
 let edBtn=e.target.closest('[data-eyedrop]');
 if(edBtn){e.preventDefault();e.stopPropagation();toggleButtonEyedropper(edBtn.dataset.eyedrop);return}
 let c=e.target.closest('[data-cmd]')?.dataset.cmd;
 if(c)run(c==='palette'?palette:commands[c][1]);
 let z=e.target.closest('[data-zoom]');if(z)scale(zoom*+z.dataset.zoom)
};
$('percent').onclick=()=>{scale(1);centerViewport(true)};
$('brush').onclick=()=>{erase=false;bars()};
$('eraser').onclick=()=>{erase=true;bars()};
$('radius').oninput=()=>{$('radiusValue').value=$('radius').value;updateCursor()};
$('maskToggle').onclick=()=>{if(!hasMaskPreview)return;maskPreviewOn=!maskPreviewOn;if(!maskPreviewOn&&restoreLocalMaskDraft()){bars();updateCursor();return}image();bars()};
const KEY_TO_CODE={
 v:'KeyV','อ':'KeyV','ฮ':'KeyV',
 b:'KeyB','ิ':'KeyB',
 e:'KeyE','ำ':'KeyE','ฎ':'KeyE',
 m:'KeyM','ท':'KeyM',
 j:'KeyJ','่':'KeyJ',
 n:'KeyN','ื':'KeyN',
 c:'KeyC','แ':'KeyC','ฉ':'KeyC',
 t:'KeyT','ะ':'KeyT','ธ':'KeyT',
 o:'KeyO','น':'KeyO','ฯ':'KeyO',
 z:'KeyZ','ผ':'KeyZ',
 y:'KeyY','ั':'KeyY',
 s:'KeyS','ห':'KeyS','ฆ':'KeyS',
 k:'KeyK','า':'KeyK',
 '0':'Digit0','จ':'Digit0','1':'Digit1','2':'Digit2','3':'Digit3',
 '[':'BracketLeft','บ':'BracketLeft',']':'BracketRight','ล':'BracketRight','=':'Equal','-':'Minus','+':'NumpadAdd',
 ' ':'Space',tab:'Tab',delete:'Delete',backspace:'Backspace',escape:'Escape',enter:'Enter',
 arrowleft:'ArrowLeft',arrowright:'ArrowRight',arrowup:'ArrowUp',arrowdown:'ArrowDown',
 alt:'AltLeft'
};
const SINGLE_KEY_COMMANDS={
 Digit1:'ocrOptions',
 Digit2:'batchMask',
 Digit3:'batchClean',
 KeyV:'move',
 KeyT:'typeTool',
 KeyO:'txtModal',
 KeyB:'brushMode',
 KeyE:'eraserMode',
 KeyN:'addFrame',
 KeyM:'maskEdit',
 KeyJ:'freehandClean',
 KeyC:'cropMode',
 Digit0:'fit',
 Numpad0:'fit',
 BracketLeft:'left',
 BracketRight:'right'
};
function shortcutCode(e){
 if(e?.code&&e.code!=='Unidentified')return e.code;
 const k=typeof e?.key==='string'?e.key:'';
 return KEY_TO_CODE[k.toLowerCase()]||k;
}
function isEditableTarget(node){
 const elNode=(node&&node.nodeType===1)?node:node?.parentElement;
 if(!elNode)return false;
 if(elNode.isContentEditable)return true;
 return !!(elNode.closest&&elNode.closest('input,textarea,select,[contenteditable]:not([contenteditable="false"])'));
}
function isEditingContext(e){
 if(isEditableTarget(e?.target))return true;
 const active=document.activeElement;
 if(active&&active!==document.body&&active!==document.documentElement&&isEditableTarget(active))return true;
 return false;
}
document.onkeydown=e=>{
 if(e.isComposing||e.keyCode===229)return;
 const code=shortcutCode(e);
 const mod=e.ctrlKey||e.metaKey;
 const editing=isEditingContext(e);
 if(code==='Escape'&&libFolderPopoverOpen){
  e.preventDefault();closeLibFolderPopover(true);return;
 }
 if(libFolderPopoverOpen&&!(mod&&!e.altKey&&(code==='KeyK'||code==='KeyS')))return;
 if(code==='Escape'&&sfxMenuOpen){
  e.preventDefault();closeSfxMenu();return;
 }
 if(code==='Escape'&&gradDragPickMode){
  e.preventDefault();exitGradDragPicker(true);return;
 }
 if(code==='Escape'&&(eyedropMode==='button'||eyedropDrag)){
  e.preventDefault();cancelEyedropper();return;
 }
 if(motionBlurModalOpen){
  if(code==='Escape'){e.preventDefault();closeMotionBlurModal(false);return}
  if(code==='Enter'||code==='NumpadEnter'){e.preventDefault();closeMotionBlurModal(true);return}
 }
 if(colorOverlayModalOpen){
  if(code==='Escape'){e.preventDefault();closeColorOverlayModal(false);return}
 }
 if(outerGlowModalOpen){
  if(code==='Escape'){e.preventDefault();closeOuterGlowModal(false);return}
 }
 if(strokeModalOpen){
  if(code==='Escape'){e.preventDefault();closeStrokeModal(false);return}
 }
 if(gradModalOpen){
  if(code==='Escape'){e.preventDefault();closeGradModal(false);return}
  if(code==='Delete'||code==='Backspace'){
   if(!e.target?.closest?.('input[type=number],input[type=text],textarea,[contenteditable]:not([contenteditable="false"])')){
    e.preventDefault();deleteSelectedGradStop();
   }
   return
  }
 }
 if(mod&&!e.altKey&&code==='KeyK'){e.preventDefault();palette();return}
 if(mod&&!e.altKey&&code==='KeyS'){e.preventDefault();run(()=>saveProjectJson(e.shiftKey));return}
 if($('dialog').open)return;
 if(code==='Escape'){
  if(typeEditor){e.preventDefault();run(()=>closeTypeEditor(true));return}
  if(typeMode){e.preventDefault();run(()=>exitTypeMode(true,false));return}
  if(inlineEditId){e.preventDefault();exitInlineSelectMode();return}
  if(cropMode){e.preventDefault();cancelCropMode();return}
  if(brushMode){e.preventDefault();exitBrushMode(true,false);return}
  if(eraserMode){e.preventDefault();exitEraserMode(true,false);return}
  if(drawFrame){e.preventDefault();drawFrame=false;bars();draw();info('');return}
  if(maskEdit){e.preventDefault();run(()=>cancelMaskEdit());return}
 }
 if(code==='Tab'&&!mod&&!e.altKey&&!e.shiftKey&&hasActiveTextSelection()&&document.activeElement===$('thai')){
  if(!gradModalOpen&&!strokeModalOpen&&!colorOverlayModalOpen&&!outerGlowModalOpen&&!motionBlurModalOpen&&page()&&!maskEdit&&!cropMode){
   e.preventDefault();
   if(!e.repeat)toggleCompareOriginal();
   return;
  }
 }
 if(mod&&!e.altKey&&!strokeModalOpen&&!gradModalOpen&&!colorOverlayModalOpen&&!outerGlowModalOpen&&!motionBlurModalOpen&&!isTypingField(e.target)&&!isTypingField(document.activeElement)){
  if(code==='KeyZ'&&!e.shiftKey){e.preventDefault();run(maskEdit?undoMaskEdit:performUndo);return}
  if(code==='KeyY'||(code==='KeyZ'&&e.shiftKey)){e.preventDefault();if(!maskEdit)run(performRedo);return}
 }
 if(editing)return;
 if(cropMode&&!mod&&!e.altKey&&(code==='Enter'||code==='NumpadEnter')){
  e.preventDefault();if(!e.repeat)run(applyCropMode);return;
 }
 if(maskEdit&&!mod&&!e.altKey&&!gradModalOpen&&!strokeModalOpen&&!colorOverlayModalOpen&&!outerGlowModalOpen&&!motionBlurModalOpen&&(code==='Enter'||code==='NumpadEnter')){
  e.preventDefault();if(!e.repeat)run(applyMaskEdit);return;
 }
 if(code==='Tab'&&!mod&&!e.altKey&&!e.shiftKey){
  if(!gradModalOpen&&!strokeModalOpen&&!colorOverlayModalOpen&&!outerGlowModalOpen&&!motionBlurModalOpen&&page()&&!maskEdit&&!cropMode){
   e.preventDefault();
   if(!e.repeat)toggleCompareOriginal();
   return;
  }
 }
 if(mod&&!e.altKey){
  if(code==='Digit0'||code==='Numpad0'){e.preventDefault();fit();draw();centerViewport(false);return}
  if(code==='Equal'||code==='NumpadAdd'){e.preventDefault();scale(zoom*1.2);return}
  if(code==='Minus'||code==='NumpadSubtract'){e.preventDefault();scale(zoom*.83);return}
  if(code==='KeyZ'&&!e.shiftKey){e.preventDefault();run(maskEdit?undoMaskEdit:performUndo);return}
  if(code==='KeyY'||(code==='KeyZ'&&e.shiftKey)){e.preventDefault();if(!maskEdit)run(performRedo);return}
 }
 if(code==='Delete'&&!mod&&!e.altKey){if(!cropMode){e.preventDefault();if(selectedOverlay()){run(deleteSelectedOverlay)}else{run(commands.deleteFrame[1])}}return}
 if((brushMode||eraserMode)&&!mod&&!e.altKey&&(code==='BracketLeft'||code==='BracketRight')){
  e.preventDefault();
  const step=(e.shiftKey?10:(brushSize>=40?5:2))*(code==='BracketLeft'?-1:1);
  setBrushSize(brushSize+step,true);
  return;
 }
 if(maskEdit&&!mod&&!e.altKey&&(code==='BracketLeft'||code==='BracketRight')){
  e.preventDefault();
  const r=$('radius');
  if(r){
   const step=(e.shiftKey?5:2)*(code==='BracketLeft'?-1:1);
   r.value=Math.min(+r.max,Math.max(+r.min,+r.value+step));
   r.oninput();
  }
  return;
 }
 if(code==='KeyC'&&(strokeModalOpen||gradModalOpen||colorOverlayModalOpen||outerGlowModalOpen||motionBlurModalOpen))return;
 if(code==='KeyC'&&e.shiftKey&&!mod&&!e.altKey){
  e.preventDefault();
  run(centerSelectedBubblesInVisualCenter);
  return;
 }
 if(!mod&&!e.altKey&&(e.key==='?'||(code==='Slash'&&e.shiftKey))){
  e.preventDefault();
  openShortcutsModal();
  return;
 }
 let c=SINGLE_KEY_COMMANDS[code];
 if(c&&!mod&&!e.altKey){e.preventDefault();run(commands[c][1]);return}
 if(move&&!maskEdit&&!cropMode&&selectedOverlay()&&(code==='ArrowLeft'||code==='ArrowRight'||code==='ArrowUp'||code==='ArrowDown')){
  e.preventDefault();
  const ov=selectedOverlay();
  const dx=({ArrowLeft:-1,ArrowRight:1}[code]||0)*(e.shiftKey?5:1),dy=({ArrowUp:-1,ArrowDown:1}[code]||0)*(e.shiftKey?5:1);
  const W=page().width,H=page().height;
  const before=captureOverlaySnap(ov);
  const [nx,ny]=softClampTranslate(Number(ov.x||0)+dx,Number(ov.y||0)+dy,Number(ov.width||100),Number(ov.height||100),W,H);
  ov.x=Math.round(nx*100)/100;
  ov.y=Math.round(ny*100)/100;
  const node=$('imageOverlays')?.querySelector('.img-overlay[data-oid="'+CSS.escape(ov.id)+'"]');
  if(node)applyOverlayNodeStyle(node,ov);
  pushHistoryEntry({overlaySnap:before},{overlaySnap:captureOverlaySnap(ov)},'ย้ายภาพซ้อน','ov:'+ov.id);
  scheduleOverlayPatch(ov);
  scheduleOverlayBar();
  return;
 }
 if(move&&!maskEdit&&!cropMode&&bubble()&&(code==='ArrowLeft'||code==='ArrowRight'||code==='ArrowUp'||code==='ArrowDown')){
  e.preventDefault();
  const targets=getSelectedBubbles();
  const dx=({ArrowLeft:-1,ArrowRight:1}[code]||0)*(e.shiftKey?5:1),dy=({ArrowUp:-1,ArrowDown:1}[code]||0)*(e.shiftKey?5:1);
  const W=page().width,H=page().height;
  if(targets.length>1){
   const before=captureGroupProps(targets);
   const batchItems=[];
   for(const tb of targets){
    if(isTextTransform(tb)){
     const [x0,y0,x1,y1]=bounds(tb);
     const moved=softClampTranslate(x0+dx,y0+dy,x1-x0,y1-y0,W,H);
     tb.text_layer=tb.text_layer||{};
     tb.text_layer.editor_box=moved;
     tb.text_layer.box=moved;
     batchItems.push({id:tb.id,box:moved});
    }else{
     const [x0,y0,x1,y1]=tb.box;
     const [nx,ny,nr,nb]=softClampTranslate(x0+dx,y0+dy,x1-x0,y1-y0,W,H);
     tb.box=[Math.round(nx),Math.round(ny),Math.round(nr),Math.round(nb)];
     batchItems.push({id:tb.id,bubble_box:tb.box});
    }
   }
   queueBatchEdit(batchItems);
   pushHistoryEntry(before,captureGroupProps(targets),'ย้ายตำแหน่ง '+targets.length+' กรอบ','group:'+targets.map(t=>t.id).join(','));
   applyLiveBubblesStyle(targets);
   scheduleTextBar();
   return;
  }
  let before=captureTransform(bubble());
  if(isTextTransform(bubble())){
   const [x0,y0,x1,y1]=bounds(bubble());
   const moved=softClampTranslate(x0+dx,y0+dy,x1-x0,y1-y0,W,H);
   layer().editor_box=moved;
   layer().box=moved;
   queueEdit({box:moved});
  }else{
   let [x0,y0,x1,y1]=bubble().box;
   let bw=x1-x0,bh=y1-y0;
   const [nx,ny,nr,nb]=softClampTranslate(x0+dx,y0+dy,bw,bh,W,H);
   bubble().box=[Math.round(nx),Math.round(ny),Math.round(nr),Math.round(nb)];
   queueEdit({bubble_box:bubble().box});
  }
  pushTransformHistory(before,captureTransform(bubble()),'การปรับตำแหน่ง',true);
  applyLiveBubbleStyle();
  scheduleTextBar();
 }
};
// === Style Library (★ คลังสไตล์ + ชุดสีประจำเรื่อง, Persistent in %LOCALAPPDATA%\ManhwaOCREditor) ===
const LEFT_TAB_KEY='manhwa_left_tab';
const LIB_FOLDER_KEY='manhwa_lib_folder';
const LIB_FOLDER_SORT_KEY='manhwa_lib_folder_sort';
const TH_EN_COLLATOR=new Intl.Collator(['th','en'],{sensitivity:'base',numeric:true});
let leftTab='bubbles';
let libSelectedFolder='';
let libFolderSortMode='smart';
let libFolderPopoverOpen=false;
let libFolderSearchQuery='';
let libFolderActiveIndex=0;
let libFolderSearchComposing=false;
let styleLibrary={folders:[],styles:[],swatches:[],assets:[],pinned_folders:[],recent_folders:[]};
let libraryLoaded=false;
function applyLibraryPayload(data){
 const folders=Array.isArray(data?.folders)?data.folders:[];
 const validIds=new Set(folders.map(f=>f.id));
 const pinned=[];
 const seenPin=new Set();
 for(const pid of (Array.isArray(data?.pinned_folders)?data.pinned_folders:[])){
  if(validIds.has(pid)&&!seenPin.has(pid)){seenPin.add(pid);pinned.push(pid)}
 }
 for(const f of folders){
  if(f.pinned&&!seenPin.has(f.id)){seenPin.add(f.id);pinned.push(f.id)}
 }
 for(const f of folders)f.pinned=seenPin.has(f.id);
 const recent=[];
 const seenRec=new Set();
 for(const rid of (Array.isArray(data?.recent_folders)?data.recent_folders:[])){
  if(validIds.has(rid)&&!seenRec.has(rid)){seenRec.add(rid);recent.push(rid)}
  if(recent.length>=12)break;
 }
 styleLibrary={
  folders,
  styles:Array.isArray(data?.styles)?data.styles:[],
  swatches:Array.isArray(data?.swatches)?data.swatches:[],
  assets:Array.isArray(data?.assets)?data.assets:[],
  pinned_folders:pinned,
  recent_folders:recent
 };
 return styleLibrary;
}
let selectedOverlayId='', overlayBarFrame=0, overlayOpacityBefore=null, overlayPatchTimer=0;
const overlayById=oid=>(page()?.image_overlays||[]).find(o=>o.id===oid)||null;
const selectedOverlay=()=>overlayById(selectedOverlayId);
function captureOverlaySnap(ov){
 if(!ov)return null;
 return {id:ov.id,name:ov.name,x:Number(ov.x||0),y:Number(ov.y||0),width:Number(ov.width||100),height:Number(ov.height||100),rotation:Number(ov.rotation||0),opacity:Number(ov.opacity??100),visible:ov.visible!==false};
}
function hideOverlayBar(){
 const bar=$('overlayBar');
 if(!bar)return;
 bar.classList.remove('visible','dragging-hide');
 bar.inert=true;
}
function overlayBarShouldShow(){
 const ov=selectedOverlay();
 if(!ov||!page()||maskEdit||cropMode||brushMode||eraserMode||drawFrame)return false;
 if(view==='original'&&!compareOriginal)return false;
 return true;
}
function syncOverlayBarValues(){
 const ov=selectedOverlay();
 if(!ov)return;
 const nm=$('ovBarName'), rng=$('ovOpacity'), val=$('ovOpacityVal');
 if(nm){nm.textContent=ov.name||'ภาพซ้อน';nm.title=ov.name||'ภาพซ้อน'}
 const op=Math.max(10,Math.min(100,Math.round(Number(ov.opacity??100))));
 if(rng)rng.value=String(op);
 if(val)val.textContent=op+'%';
}
function positionOverlayBar(){
 overlayBarFrame=0;
 const bar=$('overlayBar');
 if(!bar)return;
 if(!overlayBarShouldShow()){hideOverlayBar();return}
 syncOverlayBarValues();
 bar.inert=false;
 bar.classList.add('visible');
 const node=$('imageOverlays')?.querySelector('.img-overlay[data-oid="'+CSS.escape(selectedOverlayId)+'"]');
 const vp=$('viewport');
 if(!node||!vp)return;
 const nr=node.getBoundingClientRect();
 const vr=vp.getBoundingClientRect();
 const scale=parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--ui-scale'))||1;
 const bw=(bar.offsetWidth||310)*scale, bh=(bar.offsetHeight||36)*scale;
 const pad=10;
 const minX=Math.max(pad,vr.left+pad);
 const maxX=Math.min(window.innerWidth-bw-pad,vr.right-bw-pad);
 let left=nr.left+(nr.width-bw)/2;
 left=maxX>=minX?Math.max(minX,Math.min(maxX,left)):minX;
 let top=nr.top-bh-10;
 const minY=Math.max(pad,vr.top+46);
 const maxY=Math.min(window.innerHeight-bh-pad,vr.bottom-56-bh);
 if(top<minY)top=nr.bottom+10;
 top=maxY>=minY?Math.max(minY,Math.min(maxY,top)):minY;
 bar.style.transform=`translate3d(${Math.round(left/scale)}px,${Math.round(top/scale)}px,0)`;
}
function scheduleOverlayBar(){
 if(!overlayBarShouldShow()){hideOverlayBar();return}
 if(!overlayBarFrame)overlayBarFrame=requestAnimationFrame(positionOverlayBar);
}
function applyOverlayNodeStyle(node,ov){
 if(!node||!ov)return;
 node.style.left=(Number(ov.x||0)*zoom)+'px';
 node.style.top=(Number(ov.y||0)*zoom)+'px';
 node.style.width=(Math.max(4,Number(ov.width||100))*zoom)+'px';
 node.style.height=(Math.max(4,Number(ov.height||100))*zoom)+'px';
 const op=Math.max(0,Math.min(100,Number(ov.opacity??100)));
 node.style.opacity=(op/100).toFixed(3);
 const rot=Number(ov.rotation||0);
 node.style.transform=Math.abs(rot)>=0.01?('rotate('+rot+'deg)'):'';
}
function attachOverlayHandles(node){
 node.querySelectorAll('.ov-handle,.ov-rot-zone').forEach(x=>x.remove());
 for(const h of ['nw','ne','se','sw']){
  const elH=document.createElement('i');
  elH.className='ov-handle';
  elH.dataset.ovHandle=h;
  node.append(elH);
  const rz=document.createElement('div');
  rz.className='ov-rot-zone';
  rz.dataset.ovRot=h;
  rz.title='ลากเพื่อหมุนภาพ (Shift ล็อกทีละ 15° · ดับเบิลคลิกรีเซ็ต 0°)';
  const g=document.createElement('span');
  g.className='rot-guide';
  g.setAttribute('aria-hidden','true');
  rz.append(g);
  node.append(rz);
 }
}
function clearOverlaySelection(updateDom=false){
 if(!selectedOverlayId&&!updateDom)return;
 selectedOverlayId='';
 hideOverlayBar();
 if(updateDom){
  $('imageOverlays')?.querySelectorAll('.img-overlay.selected').forEach(nd=>{
   nd.classList.remove('selected','move-ready','rotating');
   nd.querySelectorAll('.ov-handle,.ov-rot-zone').forEach(x=>x.remove());
  });
 }
}
function selectOverlay(oid,activateMove=false){
 selectedOverlayId=oid||'';
 if(selectedOverlayId){
  selectedIds.clear();id='';
  $('overlay')?.querySelectorAll('.bubble.selected').forEach(nd=>{
   nd.classList.remove('selected');
   nd.querySelectorAll('.handle,.rot-zone').forEach(x=>x.remove());
  });
  updateTextBarVisibility();
  inspect();
  sidebar();
 }
 if(activateMove&&!move){move=true;bars()}
 const host=$('imageOverlays');
 if(host){
  host.querySelectorAll('.img-overlay').forEach(nd=>{
   const on=nd.dataset.oid===selectedOverlayId;
   nd.classList.toggle('selected',on);
   nd.classList.toggle('move-ready',on&&move&&!maskEdit&&!cropMode&&!brushMode&&!eraserMode&&!drawFrame);
   if(on&&move&&!maskEdit&&!cropMode&&!brushMode&&!eraserMode&&!drawFrame)attachOverlayHandles(nd);
   else nd.querySelectorAll('.ov-handle,.ov-rot-zone').forEach(x=>x.remove());
  });
 }
 scheduleOverlayBar();
}
function renderImageOverlays(){
 const host=$('imageOverlays');
 if(!host)return;
 const p=page();
 const list=p?.image_overlays;
 if(!list||!list.length){
  if(host.childElementCount)host.replaceChildren();
  if(selectedOverlayId){selectedOverlayId='';hideOverlayBar()}
  return;
 }
 const hideInView=(view==='original'&&!compareOriginal);
 host.hidden=hideInView;
 host.classList.toggle('non-interactive',maskEdit||cropMode||brushMode||eraserMode||drawFrame);
 if(hideInView){hideOverlayBar();return}
 if(selectedOverlayId&&!list.some(o=>o.id===selectedOverlayId))selectedOverlayId='';
 const frag=document.createDocumentFragment();
 for(const ov of list){
  if(ov.visible===false)continue;
  const node=document.createElement('div');
  node.className='img-overlay';
  node.dataset.oid=ov.id;
  const img=document.createElement('img');
  img.draggable=false;
  img.alt=ov.name||'';
  img.src='/api/'+encodeURIComponent(key)+'/page/'+n+'/overlays/'+encodeURIComponent(ov.id)+'/image';
  node.append(img);
  applyOverlayNodeStyle(node,ov);
  if(ov.id===selectedOverlayId){
   node.classList.add('selected');
   if(move&&!maskEdit&&!cropMode&&!brushMode&&!eraserMode&&!drawFrame){
    node.classList.add('move-ready');
    attachOverlayHandles(node);
   }
  }
  frag.append(node);
 }
 host.replaceChildren(frag);
 scheduleOverlayBar();
}
async function commitOverlayPatch(ov){
 if(!key||!page()||!ov)return;
 const res=await api(key+'/page/'+n+'/overlays/'+encodeURIComponent(ov.id),{
  name:ov.name,x:ov.x,y:ov.y,width:ov.width,height:ov.height,rotation:ov.rotation,opacity:ov.opacity,visible:ov.visible
 },{method:'PATCH'});
 if(res?.page)pages[n]=res.page;
}
function scheduleOverlayPatch(ov){
 clearTimeout(overlayPatchTimer);
 const snap=captureOverlaySnap(ov);
 overlayPatchTimer=setTimeout(()=>{run(()=>commitOverlayPatch(snap))},180);
}
async function deleteSelectedOverlay(){
 const ov=selectedOverlay();
 if(!ov||!key||!page())return;
 const oid=ov.id;
 const res=await api(key+'/page/'+n+'/overlays/'+encodeURIComponent(oid),null,{method:'DELETE'});
 if(res?.page)pages[n]=res.page;
 selectedOverlayId='';
 hideOverlayBar();
 if(res?.deleted){
  pushHistoryEntry(
   {overlayRestore:{overlay:res.deleted,index:res.index}},
   {overlayDeleteId:oid},
   'ลบภาพซ้อน'
  );
 }
 renderImageOverlays();
 info(res?.note||'ลบภาพซ้อนแล้ว');
}
function viewportCenterInPage(){
 const p=page(), vp=$('viewport'), st=$('stage');
 if(!p)return {cx:0,cy:0};
 if(!vp||!st)return {cx:p.width/2,cy:p.height/2};
 const vr=vp.getBoundingClientRect(), sr=st.getBoundingClientRect();
 const vx=vr.left+vr.width/2, vy=vr.top+vr.height/2;
 const cx=Math.max(0,Math.min(p.width,(vx-sr.left)/zoom));
 const cy=Math.max(0,Math.min(p.height,(vy-sr.top)/zoom));
 return {cx,cy};
}
async function placeLibraryAssetOnPage(asset){
 if(!page()||!key){info('กรุณาเปิดโปรเจกต์ก่อนวางภาพ','','error');return}
 if(maskEdit)await cancelMaskEdit(true);
 if(cropMode)cancelCropMode(true);
 if(brushMode)exitBrushMode(false,true);
 if(eraserMode)exitEraserMode(false,true);
 const {cx,cy}=viewportCenterInPage();
 const res=await api(key+'/page/'+n+'/overlays',{asset_id:asset.id,name:asset.name,cx,cy});
 if(res?.page)pages[n]=res.page;
 const ov=res?.overlay;
 if(view==='original'&&!compareOriginal)view='thai';
 if(!move){move=true;bars()}
 if(ov){
  selectedOverlayId=ov.id;
  selectedIds.clear();id='';
  pushHistoryEntry(
   {overlayDeleteId:ov.id},
   {overlayRestore:{overlay:ov,index:(pages[n]?.image_overlays?.length||1)-1}},
   'วางภาพ "'+ov.name+'"'
  );
 }
 image();draw();
 info(res?.note||('วางภาพ "'+asset.name+'" ลงหน้านี้แล้ว'));
}
async function addOverlayFilesToPage(fileList,dropPt=null){
 if(!page()||!key)return;
 const files=Array.from(fileList||[]).filter(f=>/\.(png|jpe?g|webp)$/i.test(f.name||'')||/^image\/(png|jpeg|webp)$/i.test(f.type||''));
 if(!files.length){info('รองรับไฟล์ภาพ .png / .jpg / .webp เท่านั้น','','error');return}
 if(maskEdit)await cancelMaskEdit(true);
 if(cropMode)cancelCropMode(true);
 if(brushMode)exitBrushMode(false,true);
 if(eraserMode)exitEraserMode(false,true);
 const basePt=dropPt||{cx:viewportCenterInPage().cx,cy:viewportCenterInPage().cy};
 let lastOv=null;
 for(let i=0;i<files.length;i++){
  const f=files[i];
  const form=new FormData();
  form.append('file',f,f.name||('pasted_'+(i+1)+'.png'));
  form.append('cx',String(basePt.cx+i*20));
  form.append('cy',String(basePt.cy+i*20));
  const res=await api(key+'/page/'+n+'/overlays',form);
  if(res?.page)pages[n]=res.page;
  if(res?.overlay){
   lastOv=res.overlay;
   pushHistoryEntry(
    {overlayDeleteId:lastOv.id},
    {overlayRestore:{overlay:lastOv,index:(pages[n]?.image_overlays?.length||1)-1}},
    'วางภาพ "'+lastOv.name+'"'
   );
  }
 }
 if(view==='original'&&!compareOriginal)view='thai';
 if(!move){move=true;bars()}
 if(lastOv){selectedOverlayId=lastOv.id;selectedIds.clear();id=''}
 image();draw();
 info(files.length>1?('วางภาพซ้อน '+files.length+' รูปลงหน้านี้แล้ว'):('วางภาพ "'+(lastOv?.name||'ภาพซ้อน')+'" ลงหน้านี้แล้ว'));
}
async function uploadLibraryAssetFiles(fileList){
 const files=Array.from(fileList||[]).filter(f=>/\.(png|jpe?g|webp)$/i.test(f.name||'')||/^image\/(png|jpeg|webp)$/i.test(f.type||''));
 if(!files.length){info('กรุณาเลือกไฟล์ภาพ .png / .jpg / .webp','','error');return}
 let addedCount=0;
 for(const f of files){
  const form=new FormData();
  form.append('file',f,f.name);
  if(libSelectedFolder)form.append('folder_id',libSelectedFolder);
  const res=await api('library/assets',form);
  if(res?.library)applyLibraryPayload(res.library);
  addedCount++;
 }
 renderStyleLibrary();
 info(addedCount>1?('เพิ่มภาพลงคลัง '+addedCount+' รูปแล้ว'):('เพิ่มภาพลงคลังรูปภาพ / เครดิตแล้ว'));
}
async function deleteLibraryAsset(assetId,assetName=''){
 const res=await api('library/assets/'+encodeURIComponent(assetId),null,{method:'DELETE'});
 if(res?.library)applyLibraryPayload(res.library);
 renderStyleLibrary();
 info('ลบภาพ'+(assetName?' "'+assetName+'"':'')+' ออกจากคลังแล้ว');
}
function initImageOverlayControls(){
 const rng=$('ovOpacity'), val=$('ovOpacityVal'), cBtn=$('ovCenterBtn'), dBtn=$('ovDeleteBtn');
 if(rng){
  rng.addEventListener('pointerdown',()=>{const ov=selectedOverlay();if(ov)overlayOpacityBefore=captureOverlaySnap(ov)});
  rng.addEventListener('focus',()=>{const ov=selectedOverlay();if(ov&&!overlayOpacityBefore)overlayOpacityBefore=captureOverlaySnap(ov)});
  rng.addEventListener('input',()=>{
   const ov=selectedOverlay();if(!ov)return;
   const v=Math.max(10,Math.min(100,Math.round(Number(rng.value||100))));
   ov.opacity=v;
   if(val)val.textContent=v+'%';
   const node=$('imageOverlays')?.querySelector('.img-overlay[data-oid="'+CSS.escape(ov.id)+'"]');
   if(node)node.style.opacity=(v/100).toFixed(3);
  });
  rng.addEventListener('change',()=>{
   const ov=selectedOverlay();if(!ov)return;
   const before=overlayOpacityBefore||captureOverlaySnap(ov);
   overlayOpacityBefore=null;
   const after=captureOverlaySnap(ov);
   pushHistoryEntry({overlaySnap:before},{overlaySnap:after},'ปรับความโปร่งใสภาพซ้อน');
   run(()=>commitOverlayPatch(ov));
  });
 }
 cBtn?.addEventListener('click',()=>run(async()=>{
  const ov=selectedOverlay(), p=page();
  if(!ov||!p)return;
  const before=captureOverlaySnap(ov);
  ov.x=Math.round(((p.width-Number(ov.width||100))/2)*100)/100;
  const node=$('imageOverlays')?.querySelector('.img-overlay[data-oid="'+CSS.escape(ov.id)+'"]');
  if(node)applyOverlayNodeStyle(node,ov);
  pushHistoryEntry({overlaySnap:before},{overlaySnap:captureOverlaySnap(ov)},'จัดกึ่งกลางภาพซ้อน');
  await commitOverlayPatch(ov);
  scheduleOverlayBar();
  info('จัดกึ่งกลางภาพซ้อนแล้ว');
 }));
 dBtn?.addEventListener('click',()=>run(deleteSelectedOverlay));

 const vp=$('viewport'), art=$('viewport')?.parentElement;
 const dropHost=art||vp;
 if(dropHost){
  let dragDepth=0;
  const hasFiles=dt=>!!dt&&((dt.files&&dt.files.length>0)||Array.from(dt.types||[]).includes('Files'));
  dropHost.addEventListener('dragenter',e=>{
   if(!hasFiles(e.dataTransfer))return;
   e.preventDefault();
   dragDepth++;
   if(page())vp?.classList.add('overlay-drop-active');
  });
  dropHost.addEventListener('dragover',e=>{
   if(!hasFiles(e.dataTransfer))return;
   e.preventDefault();
   if(e.dataTransfer)e.dataTransfer.dropEffect='copy';
   if(page())vp?.classList.add('overlay-drop-active');
  });
  dropHost.addEventListener('dragleave',e=>{
   if(!hasFiles(e.dataTransfer))return;
   dragDepth=Math.max(0,dragDepth-1);
   if(dragDepth===0)vp?.classList.remove('overlay-drop-active');
  });
  dropHost.addEventListener('drop',e=>{
   if(!hasFiles(e.dataTransfer))return;
   e.preventDefault();
   dragDepth=0;
   vp?.classList.remove('overlay-drop-active');
   const dropped=Array.from(e.dataTransfer?.files||[]);
   if(!dropped.length)return;
   if(!page()){
    run(async()=>{
     const form=new FormData();
     const firstName=dropped[0].name||'project';
     for(const f of dropped)form.append('files',f);
     const loadSeq=info('กำลังเปิดโปรเจกต์…','','loading');
     try{
      const k=await api('projects',form);
      await project(k,firstName);
      info('เปิดโปรเจกต์แล้ว: '+firstName,'','success');
     }finally{clearLoadingNotice(loadSeq)}
    });
    return;
   }
   const pt=point(e);
   run(()=>addOverlayFilesToPage(dropped,{cx:pt[0],cy:pt[1]}));
  });
 }

 document.addEventListener('paste',e=>{
  if(!page()||$('dialog').open||maskEdit||cropMode||brushMode||eraserMode)return;
  const items=e.clipboardData?.items;
  if(!items||!items.length)return;
  const imgFiles=[];
  for(const it of items){
   if(it.kind==='file'&&/^image\/(png|jpeg|webp)$/i.test(it.type||'')){
    const f=it.getAsFile();
    if(f)imgFiles.push(f);
   }
  }
  if(!imgFiles.length)return;
  if(isTypingField(e.target)&&e.clipboardData.getData('text/plain'))return;
  e.preventDefault();
  run(()=>addOverlayFilesToPage(imgFiles,null));
 });
}

function setLeftTab(tabName,persist=true){
 const next=tabName==='library'?'library':'bubbles';
 leftTab=next;
 const tb=$('leftTabBubbles'), tl=$('leftTabLibrary');
 const pb=$('leftPaneBubbles'), pl=$('leftPaneLibrary');
 if(tb){tb.classList.toggle('active',next==='bubbles');tb.setAttribute('aria-selected',next==='bubbles'?'true':'false')}
 if(tl){tl.classList.toggle('active',next==='library');tl.setAttribute('aria-selected',next==='library'?'true':'false')}
 if(pb)pb.hidden=next!=='bubbles';
 if(pl)pl.hidden=next!=='library';
 if(persist){try{localStorage.setItem(LEFT_TAB_KEY,next)}catch{}}
 if(next!=='library'&&libFolderPopoverOpen)closeLibFolderPopover(false);
 if(next==='library'){
  if(!libraryLoaded)run(()=>loadStyleLibrary(true));
  else renderStyleLibrary();
 }
}
async function loadStyleLibrary(force=false){
 if(libraryLoaded&&!force)return styleLibrary;
 const data=await api('library');
 applyLibraryPayload(data);
 libraryLoaded=true;
 if(libSelectedFolder&&!styleLibrary.folders.some(f=>f.id===libSelectedFolder)){
  libSelectedFolder='';
  try{localStorage.setItem(LIB_FOLDER_KEY,'')}catch{}
 }
 renderStyleLibrary();
 return styleLibrary;
}
function isLibraryFolderPinned(fid){
 if(!fid)return false;
 if(Array.isArray(styleLibrary.pinned_folders)&&styleLibrary.pinned_folders.includes(fid))return true;
 const f=styleLibrary.folders.find(x=>x.id===fid);
 return !!f?.pinned;
}
function getStyleCountByFolder(){
 const counts=new Map();
 for(const st of (styleLibrary.styles||[])){
  const fid=st.folder_id||'';
  if(fid)counts.set(fid,(counts.get(fid)||0)+1);
 }
 return counts;
}
function getSortedFoldersAlpha(){
 return [...(styleLibrary.folders||[])].sort((a,b)=>TH_EN_COLLATOR.compare(a.name||'',b.name||''));
}
function getPinnedFoldersList(){
 const byId=new Map((styleLibrary.folders||[]).map(f=>[f.id,f]));
 const out=[];
 const seen=new Set();
 for(const fid of (styleLibrary.pinned_folders||[])){
  const f=byId.get(fid);
  if(f&&!seen.has(fid)){seen.add(fid);out.push(f)}
 }
 for(const f of (styleLibrary.folders||[])){
  if(f.pinned&&!seen.has(f.id)){seen.add(f.id);out.push(f)}
 }
 out.sort((a,b)=>TH_EN_COLLATOR.compare(a.name||'',b.name||''));
 return out;
}
function getRecentFoldersList(maxCount=3){
 const pinnedSet=new Set(getPinnedFoldersList().map(f=>f.id));
 const byId=new Map((styleLibrary.folders||[]).map(f=>[f.id,f]));
 const out=[];
 const seen=new Set();
 for(const fid of (styleLibrary.recent_folders||[])){
  if(pinnedSet.has(fid)||seen.has(fid))continue;
  const f=byId.get(fid);
  if(f){
   seen.add(fid);
   out.push(f);
   if(out.length>=maxCount)break;
  }
 }
 return out;
}
function buildHighlightedTextNode(text,query){
 const frag=document.createDocumentFragment();
 const raw=String(text||'');
 const q=String(query||'').trim();
 if(!q){frag.append(document.createTextNode(raw));return frag}
 const lowRaw=raw.toLocaleLowerCase('th');
 const lowQ=q.toLocaleLowerCase('th');
 if(!lowQ||lowRaw.length!==raw.length){
  const idxFallback=raw.toLowerCase().indexOf(q.toLowerCase());
  if(idxFallback<0){frag.append(document.createTextNode(raw));return frag}
  let pos=0, idx=idxFallback;
  const qLen=q.length;
  while(idx>=0){
   if(idx>pos)frag.append(document.createTextNode(raw.slice(pos,idx)));
   const mk=document.createElement('mark');mk.className='lib-fp-hl';mk.textContent=raw.slice(idx,idx+qLen);
   frag.append(mk);
   pos=idx+qLen;
   idx=raw.toLowerCase().indexOf(q.toLowerCase(),pos);
  }
  if(pos<raw.length)frag.append(document.createTextNode(raw.slice(pos)));
  return frag;
 }
 let pos=0, idx=lowRaw.indexOf(lowQ);
 const qLen=lowQ.length;
 if(idx<0){frag.append(document.createTextNode(raw));return frag}
 while(idx>=0){
  if(idx>pos)frag.append(document.createTextNode(raw.slice(pos,idx)));
  const mk=document.createElement('mark');mk.className='lib-fp-hl';mk.textContent=raw.slice(idx,idx+qLen);
  frag.append(mk);
  pos=idx+qLen;
  idx=lowRaw.indexOf(lowQ,pos);
 }
 if(pos<raw.length)frag.append(document.createTextNode(raw.slice(pos)));
 return frag;
}
function syncLibFolderSortButton(){
 const btnSort=$('libFolderSortBtn');
 if(!btnSort)return;
 const isAlpha=libFolderSortMode==='alpha';
 btnSort.dataset.sortMode=isAlpha?'alpha':'smart';
 btnSort.textContent=isAlpha?'A–Z / ก–ฮ':'ปักหมุด + ล่าสุด';
 btnSort.setAttribute('aria-pressed',isAlpha?'true':'false');
}
function updateLibFolderTrigger(){
 const trigger=$('libFolderSelect'), ic=$('libFolderIcon'), lbl=$('libFolderLabel'), cnt=$('libFolderCount');
 const counts=getStyleCountByFolder();
 const curFolder=libSelectedFolder?styleLibrary.folders.find(f=>f.id===libSelectedFolder):null;
 if(libSelectedFolder&&!curFolder){
  libSelectedFolder='';
  try{localStorage.setItem(LIB_FOLDER_KEY,'')}catch{}
 }
 const labelText=curFolder?curFolder.name:'ทุกเรื่อง (ทั้งหมด)';
 const styleCount=curFolder?(counts.get(curFolder.id)||0):(styleLibrary.styles?.length||0);
 const pinned=curFolder?isLibraryFolderPinned(curFolder.id):false;
 if(ic){
  ic.textContent=curFolder?(pinned?'★':'📁'):'📚';
  ic.classList.toggle('is-pinned',pinned);
 }
 if(lbl)lbl.textContent=labelText;
 if(cnt)cnt.textContent=String(styleCount);
 if(trigger){
  trigger.dataset.folderId=libSelectedFolder||'';
  trigger.title=labelText+' ('+styleCount+' สไตล์) · คลิกเพื่อค้นหาหรือเลือกโฟลเดอร์เรื่อง';
 }
}
function positionLibFolderPopover(){
 const pop=$('libFolderPopover'), trigger=$('libFolderSelect');
 if(!pop||!trigger||pop.hidden)return;
 const tr=trigger.getBoundingClientRect();
 const vw=window.innerWidth, vh=window.innerHeight, pad=8;
 const popW=Math.min(288,vw-pad*2);
 pop.style.width=popW+'px';
 let left=Math.max(pad,Math.min(vw-popW-pad,tr.left));
 const spaceBelow=vh-tr.bottom-pad-4;
 const spaceAbove=tr.top-pad-4;
 const placeBelow=spaceBelow>=220||spaceBelow>=spaceAbove;
 const availH=Math.max(140,Math.min(440,placeBelow?spaceBelow:spaceAbove));
 pop.style.maxHeight=Math.floor(availH)+'px';
 const measuredH=Math.min(availH,pop.offsetHeight||availH);
 let top=placeBelow?(tr.bottom+4):Math.max(pad,tr.top-measuredH-4);
 if(top+measuredH>vh-pad)top=Math.max(pad,vh-pad-measuredH);
 pop.style.left=Math.round(left)+'px';
 pop.style.top=Math.round(top)+'px';
}
function getLibFolderOptionNodes(){
 const list=$('libFolderList');
 return list?Array.from(list.querySelectorAll('.lib-fp-item')):[];
}
function syncLibFolderActiveItem(scrollInto=true){
 const items=getLibFolderOptionNodes();
 if(!items.length){libFolderActiveIndex=-1;return}
 if(libFolderActiveIndex<0)libFolderActiveIndex=0;
 if(libFolderActiveIndex>=items.length)libFolderActiveIndex=items.length-1;
 items.forEach((node,idx)=>{
  const active=idx===libFolderActiveIndex;
  node.classList.toggle('is-active',active);
  node.setAttribute('aria-selected',node.classList.contains('is-selected')?'true':'false');
  if(active&&scrollInto){
   try{node.scrollIntoView({block:'nearest'})}catch{}
  }
 });
}
function moveLibFolderActive(delta){
 const items=getLibFolderOptionNodes();
 if(!items.length)return;
 if(libFolderActiveIndex<0)libFolderActiveIndex=0;
 else libFolderActiveIndex=(libFolderActiveIndex+delta+items.length)%items.length;
 syncLibFolderActiveItem(true);
}
function activateCurrentLibFolderItem(){
 const items=getLibFolderOptionNodes();
 if(!items.length){
  const q=libFolderSearchQuery.trim();
  if(q)run(()=>quickCreateFolderFromSearch(q));
  return;
 }
 const idx=(libFolderActiveIndex>=0&&libFolderActiveIndex<items.length)?libFolderActiveIndex:0;
 const node=items[idx];
 if(!node)return;
 const fid=node.dataset.folderId||'';
 selectLibFolder(fid,{closePopover:true,persistRecent:true});
}
function createLibFolderRow(folder,counts,sectionKey,query=''){
 const isAll=!folder;
 const fid=isAll?'':folder.id;
 const name=isAll?'ทุกเรื่อง (ทั้งหมด)':(folder.name||'');
 const count=isAll?(styleLibrary.styles?.length||0):(counts.get(fid)||0);
 const pinned=!isAll&&isLibraryFolderPinned(fid);
 const row=document.createElement('div');
 row.className='lib-fp-item'+(libSelectedFolder===fid?' is-selected':'');
 row.setAttribute('role','option');
 row.setAttribute('aria-selected',libSelectedFolder===fid?'true':'false');
 row.dataset.folderId=fid;
 row.dataset.section=sectionKey;

 const ic=document.createElement('span');
 ic.className='lib-fp-ic';
 ic.setAttribute('aria-hidden','true');
 ic.textContent=isAll?'📚':(sectionKey==='pinned'?'★':(sectionKey==='recent'?'🕒':'📁'));
 if(sectionKey==='pinned')ic.style.color='#facc15';

 const nm=document.createElement('span');
 nm.className='lib-fp-name';
 nm.title=name;
 nm.append(buildHighlightedTextNode(name,query));

 const badge=document.createElement('span');
 badge.className='lib-fp-count';
 badge.textContent=String(count);
 badge.title=count+' สไตล์';

 row.append(ic,nm,badge);

 if(!isAll){
  const renBtn=document.createElement('button');
  renBtn.type='button';
  renBtn.className='lib-fp-rename';
  renBtn.textContent='✎';
  renBtn.title='เปลี่ยนชื่อโฟลเดอร์ "'+name+'"';
  renBtn.setAttribute('aria-label','เปลี่ยนชื่อโฟลเดอร์ '+name);
  renBtn.tabIndex=-1;
  renBtn.onclick=e=>{
   e.preventDefault();
   e.stopPropagation();
   openRenameFolderModal(folder);
  };

  const pinBtn=document.createElement('button');
  pinBtn.type='button';
  pinBtn.className='lib-fp-pin'+(pinned?' pinned':'');
  pinBtn.textContent=pinned?'★':'☆';
  pinBtn.title=pinned?('เลิกปักหมุด "'+name+'"'):('ปักหมุด "'+name+'" ไว้ด้านบน');
  pinBtn.setAttribute('aria-label',pinned?('เลิกปักหมุด '+name):('ปักหมุด '+name));
  pinBtn.setAttribute('aria-pressed',pinned?'true':'false');
  pinBtn.dataset.pinFolderId=fid;
  pinBtn.tabIndex=-1;
  pinBtn.onclick=e=>{
   e.preventDefault();
   e.stopPropagation();
   run(()=>togglePinLibraryFolder(fid));
  };
  row.append(renBtn,pinBtn);
 }

 row.onmouseenter=()=>{
  const items=getLibFolderOptionNodes();
  const idx=items.indexOf(row);
  if(idx>=0){libFolderActiveIndex=idx;syncLibFolderActiveItem(false)}
 };
 row.onclick=e=>{
  if(e.target?.closest?.('.lib-fp-pin,.lib-fp-rename'))return;
  selectLibFolder(fid,{closePopover:true,persistRecent:true});
 };
 return row;
}
function renderLibFolderPopoverList(resetActive=false){
 const list=$('libFolderList');
 if(!list)return;
 syncLibFolderSortButton();
 list.replaceChildren();
 const counts=getStyleCountByFolder();
 const q=libFolderSearchQuery.trim();
 const frag=document.createDocumentFragment();
 const addGroup=label=>{
  const g=document.createElement('div');
  g.className='lib-fp-group';
  g.textContent=label;
  frag.append(g);
 };

 if(q){
  const qLow=q.toLocaleLowerCase('th');
  const qEn=q.toLowerCase();
  const matchStr=s=>{
   const raw=String(s||'');
   return raw.toLocaleLowerCase('th').includes(qLow)||raw.toLowerCase().includes(qEn);
  };
  const showAll=matchStr('ทุกเรื่อง (ทั้งหมด) all');
  const matched=(styleLibrary.folders||[]).filter(f=>matchStr(f.name||''));
  matched.sort((a,b)=>{
   const pa=isLibraryFolderPinned(a.id)?1:0, pb=isLibraryFolderPinned(b.id)?1:0;
   if(pa!==pb)return pb-pa;
   const sa=(a.name||'').toLocaleLowerCase('th').startsWith(qLow)?1:0;
   const sb=(b.name||'').toLocaleLowerCase('th').startsWith(qLow)?1:0;
   if(sa!==sb)return sb-sa;
   return TH_EN_COLLATOR.compare(a.name||'',b.name||'');
  });
  if(showAll)frag.append(createLibFolderRow(null,counts,'search',q));
  for(const f of matched){
   frag.append(createLibFolderRow(f,counts,isLibraryFolderPinned(f.id)?'pinned':'search',q));
  }
  if(!showAll&&!matched.length){
   const em=document.createElement('div');
   em.className='lib-fp-empty';
   const msg=document.createElement('span');
   msg.textContent='ไม่พบเรื่องที่ตรงกับ "'+q+'"';
   const quickBtn=document.createElement('button');
   quickBtn.type='button';
   quickBtn.className='mini btn-add-frame lib-fp-create-quick';
   quickBtn.textContent='+ สร้างโฟลเดอร์ "'+q+'"';
   quickBtn.onclick=()=>run(()=>quickCreateFolderFromSearch(q));
   em.append(msg,quickBtn);
   frag.append(em);
  }
 }else{
  frag.append(createLibFolderRow(null,counts,'all',''));
  const alpha=getSortedFoldersAlpha();
  if(libFolderSortMode==='smart'){
   const pinned=getPinnedFoldersList();
   const recent=getRecentFoldersList(3);
   if(pinned.length){
    addGroup('★ ปักหมุด (ทำประจำ)');
    for(const f of pinned)frag.append(createLibFolderRow(f,counts,'pinned',''));
   }
   if(recent.length){
    addGroup('🕒 ใช้ล่าสุด');
    for(const f of recent)frag.append(createLibFolderRow(f,counts,'recent',''));
   }
   if(alpha.length){
    addGroup('📁 เรื่องทั้งหมด (A–Z / ก–ฮ)');
    for(const f of alpha)frag.append(createLibFolderRow(f,counts,'all',''));
   }
  }else{
   if(alpha.length){
    addGroup('📁 เรื่องทั้งหมด (A–Z / ก–ฮ)');
    for(const f of alpha)frag.append(createLibFolderRow(f,counts,'all',''));
   }
  }
 }

 list.append(frag);
 const items=getLibFolderOptionNodes();
 if(resetActive){
  if(q){
   libFolderActiveIndex=items.length?0:-1;
  }else{
   const selIdx=items.findIndex(n=>(n.dataset.folderId||'')===libSelectedFolder);
   libFolderActiveIndex=selIdx>=0?selIdx:(items.length?0:-1);
  }
 }
 syncLibFolderActiveItem(false);
 if(libFolderPopoverOpen)positionLibFolderPopover();
}
function openLibFolderPopover(){
 const pop=$('libFolderPopover'), trigger=$('libFolderSelect'), inp=$('libFolderSearch'), clr=$('libFolderSearchClear');
 if(!pop||!trigger)return;
 libFolderPopoverOpen=true;
 libFolderSearchQuery='';
 if(inp)inp.value='';
 if(clr)clr.hidden=true;
 pop.hidden=false;
 trigger.setAttribute('aria-expanded','true');
 renderLibFolderPopoverList(true);
 positionLibFolderPopover();
 if(inp){
  inp.focus();
  try{inp.select()}catch{}
 }
}
function closeLibFolderPopover(restoreFocus=false){
 const pop=$('libFolderPopover'), trigger=$('libFolderSelect');
 libFolderPopoverOpen=false;
 libFolderSearchComposing=false;
 if(pop)pop.hidden=true;
 if(trigger){
  trigger.setAttribute('aria-expanded','false');
  if(restoreFocus)trigger.focus();
 }
}
function selectLibFolder(folderId,{closePopover=true,persistRecent=true}={}){
 const nextId=folderId&&styleLibrary.folders.some(f=>f.id===folderId)?folderId:'';
 libSelectedFolder=nextId;
 try{localStorage.setItem(LIB_FOLDER_KEY,libSelectedFolder)}catch{}
 if(nextId&&persistRecent){
  const nextRecent=[nextId,...(styleLibrary.recent_folders||[]).filter(x=>x!==nextId)].slice(0,12);
  styleLibrary.recent_folders=nextRecent;
  api('library/folders/'+encodeURIComponent(nextId),{touch_recent:true},{method:'PATCH'}).then(res=>{
   if(res?.library){
    applyLibraryPayload(res.library);
    updateLibFolderTrigger();
    if(libFolderPopoverOpen)renderLibFolderPopoverList(false);
   }
  }).catch(()=>{});
 }
 if(closePopover)closeLibFolderPopover(false);
 renderStyleLibrary();
}
async function togglePinLibraryFolder(folderId){
 const folder=styleLibrary.folders.find(f=>f.id===folderId);
 if(!folder)return;
 const nextPin=!isLibraryFolderPinned(folderId);
 folder.pinned=nextPin;
 const curPins=(styleLibrary.pinned_folders||[]).filter(x=>x!==folderId);
 if(nextPin)curPins.push(folderId);
 styleLibrary.pinned_folders=curPins;
 updateLibFolderTrigger();
 if(libFolderPopoverOpen)renderLibFolderPopoverList(false);
 const res=await api('library/folders/'+encodeURIComponent(folderId),{pinned:nextPin},{method:'PATCH'});
 if(res?.library)applyLibraryPayload(res.library);
 updateLibFolderTrigger();
 if(libFolderPopoverOpen)renderLibFolderPopoverList(false);
 info(nextPin?('ปักหมุด "'+folder.name+'" ไว้ด้านบนแล้ว'):('เลิกปักหมุด "'+folder.name+'" แล้ว'));
}
async function quickCreateFolderFromSearch(name){
 const clean=String(name||'').trim().slice(0,80);
 if(!clean)return;
 const res=await api('library/folders',{name:clean,reuse_existing:true});
 if(res?.library)applyLibraryPayload(res.library);
 if(res?.folder?.id){
  libSelectedFolder=res.folder.id;
  try{localStorage.setItem(LIB_FOLDER_KEY,libSelectedFolder)}catch{}
 }
 closeLibFolderPopover(false);
 renderStyleLibrary();
 info('สร้างและเลือกโฟลเดอร์ "'+clean+'" แล้ว');
}
function openRenameFolderModal(folder){
 if(!folder)return;
 closeLibFolderPopover(false);
 const m=modal('เปลี่ยนชื่อโฟลเดอร์เรื่อง');
 const lbl=el('label','ชื่อเรื่อง / โฟลเดอร์ใหม่');
 const inp=el('input');
 inp.id='libFolderRenameInput';
 inp.type='text';
 inp.maxLength=80;
 inp.value=folder.name||'';
 lbl.append(inp);
 const actions=el('div');actions.className='modal-actions';
 const cancelBtn=btn('ยกเลิก',()=>$('dialog').close());
 const okBtn=btn('บันทึกชื่อใหม่',async()=>{
  const nextName=inp.value.trim();
  if(!nextName){info('กรุณาพิมพ์ชื่อโฟลเดอร์เรื่อง','','error');inp.focus();return}
  const res=await api('library/folders/'+encodeURIComponent(folder.id),{name:nextName},{method:'PATCH'});
  if(res?.library)applyLibraryPayload(res.library);
  $('dialog').close();
  renderStyleLibrary();
  info('เปลี่ยนชื่อโฟลเดอร์เป็น "'+nextName+'" แล้ว');
 });
 okBtn.id='libFolderRenameConfirm';
 okBtn.className='primary';
 inp.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();okBtn.click()}};
 actions.append(cancelBtn,okBtn);
 m.append(lbl,actions);
 setTimeout(()=>{inp.focus();inp.select()},20);
}
function buildStyleTooltip(st,folderLabel=''){
 const parts=[];
 if(st.include_fx){
  const baseRgb=Array.isArray(st.color)&&st.color.length===3?st.color:[255,255,255];
  const baseHex=rgbToHexUpper(baseRgb);
  const s=normalizeStroke(st.stroke);
  const g=normalizeGradient(st.gradient);
  const co=normalizeColorOverlay(st.color_overlay);
  const og=normalizeOuterGlow(st.outer_glow);
  const mb=normalizeMotionBlur(st.motion_blur);
  const gradStops=(g.reverse?[...g.stops].reverse():g.stops).map(x=>rgbToHexUpper(hexToRgb(x.color)));
  const coOpaqueNormal=co.enabled&&co.opacity>=100&&co.blend_mode==='normal';
  if(coOpaqueNormal){
   parts.push('สีหลัก: '+co.color.toUpperCase()+' (Color Overlay)');
  }else if(co.enabled&&co.opacity>0){
   const coDesc=co.color.toUpperCase()+' ('+co.opacity+'%'+(co.blend_mode!=='normal'?' '+co.blend_mode:'')+')';
   if(g.enabled){
    parts.push('สีหลัก: '+coDesc+' + ไล่สี '+gradStops.join('→'));
   }else{
    parts.push('สีหลัก: '+coDesc+' บน '+baseHex);
   }
  }else if(g.enabled){
   parts.push('สีหลัก: ไล่สี '+gradStops.join('→'));
  }else{
   parts.push('สีหลัก: '+baseHex);
  }
  if(s.enabled&&s.opacity>0){
   parts.push('ขอบ: '+rgbToHexUpper(s.color)+' ('+s.size+'px)');
  }
  if(og.enabled&&og.opacity>0&&og.size>0){
   parts.push('แสง: '+og.color.toUpperCase());
  }
  if(mb.enabled&&mb.distance>0){
   parts.push('Motion Blur: '+mb.angle+'° · '+mb.distance+'px');
  }
 }
 if(st.include_font&&st.font_choice)parts.push('ฟอนต์: '+st.font_choice);
 if(st.include_frame_type&&st.frame_type)parts.push('กรอบ: '+(FRAME_SHORT[st.frame_type]||st.frame_type));
 const head=st.name+(folderLabel?' ['+folderLabel+']':'');
 const detail=parts.length?(' · '+parts.join(' · ')):'';
 return head+detail+' (คลิกเพื่อแปะ · คลิกขวาหรือ × เพื่อลบ)';
}
function renderStylePreviewBox(box,st){
 if(!box)return;
 box.replaceChildren();
 const tile=el('div');
 tile.className='lib-style-tile';
 tile.setAttribute('aria-hidden','true');
 if(st.include_fx){
  const baseRgb=Array.isArray(st.color)&&st.color.length===3?st.color:[255,255,255];
  const s=normalizeStroke(st.stroke);
  const g=normalizeGradient(st.gradient);
  const co=normalizeColorOverlay(st.color_overlay);
  const og=normalizeOuterGlow(st.outer_glow);
  const mb=normalizeMotionBlur(st.motion_blur);
  const coOpaqueNormal=co.enabled&&co.opacity>=100&&co.blend_mode==='normal';
  if(coOpaqueNormal){
   tile.style.backgroundColor=co.color;
   tile.dataset.fillMode='color-overlay';
   tile.dataset.fillColor=co.color;
  }else if(g.enabled){
   tile.style.backgroundImage=buildCssGradient(g,baseRgb,co);
   tile.dataset.fillMode=(co.enabled&&co.opacity>0)?'color-overlay-gradient':'gradient';
  }else if(co.enabled&&co.opacity>0){
   const mixed=blendRgb(baseRgb,hexToRgb(co.color),co.blend_mode,co.opacity);
   const mixedHex=rgb(mixed);
   tile.style.backgroundColor=mixedHex;
   tile.dataset.fillMode='color-overlay-blend';
   tile.dataset.fillColor=mixedHex;
  }else{
   const baseHex=rgb(baseRgb);
   tile.style.backgroundColor=baseHex;
   tile.dataset.fillMode='solid';
   tile.dataset.fillColor=baseHex;
  }
  if(s.enabled&&s.opacity>0){
   const bw=s.size>=7?3:2;
   const sc=s.opacity<100
    ? ('rgba('+s.color[0]+','+s.color[1]+','+s.color[2]+','+(s.opacity/100).toFixed(2)+')')
    : rgb(s.color);
   tile.style.border=bw+'px solid '+sc;
   tile.dataset.strokeColor=rgb(s.color);
  }else{
   tile.dataset.strokeColor='';
  }
  if(og.enabled&&og.opacity>0&&og.size>0){
   const ogRgb=hexToRgb(og.color);
   const ogCol=og.opacity<100
    ? ('rgba('+ogRgb[0]+','+ogRgb[1]+','+ogRgb[2]+','+(og.opacity/100).toFixed(2)+')')
    : og.color;
   tile.style.boxShadow='0 0 10px '+ogCol;
   tile.dataset.glowColor=og.color;
  }else{
   tile.dataset.glowColor='';
  }
 }else{
  tile.classList.add('is-no-fx');
  tile.dataset.fillMode='none';
  tile.dataset.strokeColor='';
  tile.dataset.glowColor='';
  if(st.include_font&&st.font_choice){
   const lbl=el('span','Aa');
   lbl.className='lib-tile-nofx-label';
   lbl.style.fontFamily=family(st.font_choice);
   tile.append(lbl);
  }else if(st.include_frame_type&&st.frame_type){
   const lbl=el('span',FRAME_SHORT[st.frame_type]||st.frame_type);
   lbl.className='lib-tile-nofx-label';
   tile.append(lbl);
  }
 }
 box.append(tile);
}
function renderStyleLibrary(){
 const delFBtn=$('libDelFolderBtn');
 const grid=$('libStyleGrid'), swGrid=$('libSwatchGrid'), assetGrid=$('libAssetGrid');
 updateLibFolderTrigger();
 if(libFolderPopoverOpen)renderLibFolderPopoverList(false);
 if(delFBtn)delFBtn.hidden=!libSelectedFolder;
 const activeFolder=libSelectedFolder;
 const folderById=new Map(styleLibrary.folders.map(f=>[f.id,f.name]));

 if(grid){
  grid.replaceChildren();
  const list=activeFolder
   ? styleLibrary.styles.filter(s=>s.folder_id===activeFolder)
   : styleLibrary.styles;
  if(!list.length){
   const em=el('div','ยังไม่มีสไตล์ในหมวดนี้ — เลือกบับเบิลแล้วกด "+ บันทึกสไตล์นี้"');
   em.className='lib-empty';
   em.style.gridColumn='1 / -1';
   grid.append(em);
  }else{
   for(const st of list){
    const card=el('div');
    card.className='lib-style-card';
    card.dataset.styleId=st.id;
    card.setAttribute('role','button');
    card.setAttribute('tabindex','0');
    const folderLabel=st.folder_id?(folderById.get(st.folder_id)||''):'';
    card.title=buildStyleTooltip(st,folderLabel);
    const pv=el('div');pv.className='lib-style-preview';
    renderStylePreviewBox(pv,st);
    const nm=el('div',st.name);nm.className='lib-style-name';
    const badges=el('div');badges.className='lib-style-badges';
    if(st.include_fx){const b=el('span','fx');b.className='lib-badge b-fx';badges.append(b)}
    if(st.include_font){const b=el('span','ฟอนต์');b.className='lib-badge b-font';b.title=st.font_choice||'';badges.append(b)}
    if(st.include_frame_type){const b=el('span',st.frame_type||'กรอบ');b.className='lib-badge b-frame';badges.append(b)}
    const delBtn=el('button','×');
    delBtn.type='button';
    delBtn.className='lib-style-del';
    delBtn.title='ลบสไตล์ "'+st.name+'"';
    delBtn.setAttribute('aria-label','ลบสไตล์ '+st.name);
    delBtn.onclick=e=>{e.stopPropagation();run(()=>deleteLibraryStyle(st.id,st.name))};
    card.append(delBtn,pv,nm,badges);
    card.onclick=()=>run(()=>applyLibraryStyle(st));
    card.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();run(()=>applyLibraryStyle(st))}};
    card.oncontextmenu=e=>{e.preventDefault();run(()=>deleteLibraryStyle(st.id,st.name))};
    grid.append(card);
   }
  }
 }

 if(swGrid){
  swGrid.replaceChildren();
  const swList=activeFolder
   ? styleLibrary.swatches.filter(sw=>sw.folder_id===activeFolder)
   : styleLibrary.swatches;
  if(!swList.length){
   const em=el('div','ยังไม่มีชุดสี — กด "+ เก็บสีนี้" เพื่อเก็บสีประจำเรื่อง');
   em.className='lib-empty';
   em.style.width='100%';
   swGrid.append(em);
  }else{
   for(const sw of swList){
    const chip=el('div');
    chip.className='lib-swatch-chip';
    chip.dataset.swatchId=sw.id;
    chip.dataset.swatchColor=sw.color;
    chip.style.background=sw.color;
    chip.setAttribute('role','button');
    chip.setAttribute('tabindex','0');
    const hexUp=String(sw.color||'#000000').toUpperCase();
    const fLabel=sw.folder_id?(folderById.get(sw.folder_id)||''):'';
    chip.title='ใช้สี '+hexUp+(fLabel?' ['+fLabel+']':'')+' (คลิกขวาหรือ × เพื่อลบ)';
    const xBtn=el('button','×');
    xBtn.type='button';
    xBtn.className='lib-swatch-del';
    xBtn.title='ลบสี '+hexUp;
    xBtn.setAttribute('aria-label','ลบสี '+hexUp);
    xBtn.onclick=e=>{e.stopPropagation();run(()=>deleteLibrarySwatch(sw.id,hexUp))};
    chip.append(xBtn);
    chip.onclick=()=>run(()=>applyLibrarySwatch(sw.color));
    chip.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();run(()=>applyLibrarySwatch(sw.color))}};
    chip.oncontextmenu=e=>{e.preventDefault();run(()=>deleteLibrarySwatch(sw.id,hexUp))};
    swGrid.append(chip);
   }
  }
 }

 if(assetGrid){
  assetGrid.replaceChildren();
  const aList=activeFolder
   ? (styleLibrary.assets||[]).filter(a=>a.folder_id===activeFolder)
   : (styleLibrary.assets||[]);
  if(!aList.length){
   const em=el('div','ยังไม่มีภาพ — กด "+ เพิ่มภาพ" หรือลากไฟล์ .png/.jpg มาวางบนภาพได้ทันที');
   em.className='lib-empty';
   em.style.gridColumn='1 / -1';
   assetGrid.append(em);
  }else{
   for(const ast of aList){
    const card=el('div');
    card.className='lib-asset-card';
    card.dataset.assetId=ast.id;
    card.setAttribute('role','button');
    card.setAttribute('tabindex','0');
    const fLabel=ast.folder_id?(folderById.get(ast.folder_id)||''):'';
    card.title=ast.name+(fLabel?' ['+fLabel+']':'')+` (${ast.width}×${ast.height}) · คลิกเพื่อวางลงหน้าปัจจุบัน`;
    const thumb=el('div');thumb.className='lib-asset-thumb';
    const img=document.createElement('img');
    img.loading='lazy';
    img.draggable=false;
    img.alt=ast.name||'';
    img.src='/api/library/assets/'+encodeURIComponent(ast.id)+'/file';
    thumb.append(img);
    const nm=el('div',ast.name);nm.className='lib-asset-name';
    const delBtn=el('button','×');
    delBtn.type='button';
    delBtn.className='lib-style-del';
    delBtn.title='ลบภาพ "'+ast.name+'" ออกจากคลัง';
    delBtn.setAttribute('aria-label','ลบภาพ '+ast.name);
    delBtn.onclick=e=>{e.stopPropagation();run(()=>deleteLibraryAsset(ast.id,ast.name))};
    card.append(delBtn,thumb,nm);
    card.onclick=()=>run(()=>placeLibraryAssetOnPage(ast));
    card.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();run(()=>placeLibraryAssetOnPage(ast))}};
    card.oncontextmenu=e=>{e.preventDefault();run(()=>deleteLibraryAsset(ast.id,ast.name))};
    assetGrid.append(card);
   }
  }
 }
}
async function deleteLibraryStyle(styleId,styleName=''){
 const res=await api('library/styles/'+encodeURIComponent(styleId),null,{method:'DELETE'});
 if(res?.library)applyLibraryPayload(res.library);
 renderStyleLibrary();
 info('ลบสไตล์'+(styleName?' "'+styleName+'"':'')+' แล้ว');
}
async function deleteLibrarySwatch(swatchId,hexLabel=''){
 const res=await api('library/swatches?id='+encodeURIComponent(swatchId),null,{method:'DELETE'});
 if(res?.library)applyLibraryPayload(res.library);
 renderStyleLibrary();
 info('ลบสี'+(hexLabel?' '+hexLabel:'')+' ออกจากชุดสีแล้ว');
}
async function deleteSelectedLibraryFolder(){
 if(!libSelectedFolder)return;
 const folderObj=styleLibrary.folders.find(f=>f.id===libSelectedFolder);
 const res=await api('library/folders/'+encodeURIComponent(libSelectedFolder),null,{method:'DELETE'});
 if(res?.library)applyLibraryPayload(res.library);
 libSelectedFolder='';
 try{localStorage.setItem(LIB_FOLDER_KEY,'')}catch{}
 renderStyleLibrary();
 info('ลบโฟลเดอร์'+(folderObj?' "'+folderObj.name+'"':'')+' แล้ว');
}
function openAddFolderModal(){
 const m=modal('สร้างโฟลเดอร์ชื่อเรื่องใหม่');
 const lbl=el('label','ชื่อเรื่อง / โฟลเดอร์');
 const inp=el('input');
 inp.id='libFolderNameInput';
 inp.type='text';
 inp.maxLength=80;
 inp.placeholder='เช่น Solo Leveling, Omniscient Reader…';
 lbl.append(inp);
 const actions=el('div');actions.className='modal-actions';
 const cancelBtn=btn('ยกเลิก',()=>$('dialog').close());
 const okBtn=btn('สร้างโฟลเดอร์',async()=>{
  const name=inp.value.trim();
  if(!name){info('กรุณาพิมพ์ชื่อโฟลเดอร์เรื่อง','','error');inp.focus();return}
  const res=await api('library/folders',{name});
  if(res?.library)applyLibraryPayload(res.library);
  if(res?.folder?.id){
   libSelectedFolder=res.folder.id;
   try{localStorage.setItem(LIB_FOLDER_KEY,libSelectedFolder)}catch{}
  }
  $('dialog').close();
  renderStyleLibrary();
  info('สร้างโฟลเดอร์ "'+name+'" แล้ว');
 });
 okBtn.id='libFolderCreateConfirm';
 okBtn.className='primary';
 inp.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();okBtn.click()}};
 actions.append(cancelBtn,okBtn);
 m.append(lbl,actions);
 setTimeout(()=>inp.focus(),20);
}
function openSaveStyleModal(){
 const b=bubble();
 if(!b){info('กรุณาเลือกบับเบิลก่อนบันทึกสไตล์','','error');return}
 const l=b.text_layer||{};
 const snap={
  color:Array.isArray(l.color)&&l.color.length===3?[...l.color]:[0,0,0],
  stroke:cloneStroke(l.stroke),
  gradient:cloneGradient(l.gradient),
  color_overlay:cloneColorOverlay(l.color_overlay),
  outer_glow:cloneOuterGlow(l.outer_glow),
  motion_blur:cloneMotionBlur(l.motion_blur),
  font_choice:b.font_choice||fonts[0]||'',
  frame_type:b.frame_type||'normal'
 };
 const m=modal('บันทึกสไตล์ลงคลัง (★ Library)');
 const pvWrap=el('div');pvWrap.className='lib-save-preview';
 const fLbl=el('label','โฟลเดอร์ชื่อเรื่อง');
 const fSel=el('select');fSel.id='libSaveFolder';
 fSel.append(new Option('-- ทุกเรื่อง / ไม่ระบุโฟลเดอร์ --',''));
 const pinnedForModal=getPinnedFoldersList();
 const recentForModal=getRecentFoldersList(3);
 const usedInGroups=new Set();
 if(pinnedForModal.length){
  const og=document.createElement('optgroup');og.label='★ ปักหมุด (ทำประจำ)';
  for(const f of pinnedForModal){og.append(new Option('★ '+f.name,f.id));usedInGroups.add(f.id)}
  fSel.append(og);
 }
 if(recentForModal.length){
  const og=document.createElement('optgroup');og.label='🕒 ใช้ล่าสุด';
  for(const f of recentForModal){og.append(new Option(f.name,f.id));usedInGroups.add(f.id)}
  fSel.append(og);
 }
 const restAlpha=getSortedFoldersAlpha().filter(f=>!usedInGroups.has(f.id));
 if(restAlpha.length){
  if(usedInGroups.size){
   const og=document.createElement('optgroup');og.label='📁 เรื่องทั้งหมด (A–Z / ก–ฮ)';
   for(const f of restAlpha)og.append(new Option(f.name,f.id));
   fSel.append(og);
  }else{
   for(const f of restAlpha)fSel.append(new Option(f.name,f.id));
  }
 }
 fSel.value=styleLibrary.folders.some(f=>f.id===libSelectedFolder)?libSelectedFolder:'';
 fLbl.append(fSel);

 const nfLbl=el('label','หรือพิมพ์ชื่อเรื่องใหม่ (ถ้าต้องการสร้างโฟลเดอร์ใหม่ทันที)');
 const nfInp=el('input');nfInp.id='libSaveNewFolder';nfInp.type='text';nfInp.maxLength=80;
 nfInp.placeholder='เว้นว่างไว้หากใช้โฟลเดอร์ด้านบน';
 nfLbl.append(nfInp);

 const nLbl=el('label','ชื่อสไตล์');
 const nInp=el('input');nInp.id='libSaveName';nInp.type='text';nInp.maxLength=80;
 nInp.placeholder='เช่น ตะโกนไฟแดง, ความคิดขอบขาว, เสียงเอฟเฟกต์…';
 nLbl.append(nInp);

 const checks=el('div');checks.className='lib-check-list';
 const makeOpt=(idName,title,sub,checked)=>{
  const lab=el('label');lab.className='lib-check-item';
  const cb=el('input');cb.type='checkbox';cb.id=idName;cb.checked=checked;
  const txtWrap=el('span');
  txtWrap.append(document.createTextNode(title));
  if(sub){const sm=el('span',sub);sm.className='lib-check-sub';txtWrap.append(sm)}
  lab.append(cb,txtWrap);
  return {lab,cb};
 };
 const optFx=makeOpt('libOptFx','สี + Layer Style (fx ครบ 5 ตัว)','Stroke · Gradient Overlay · Color Overlay · Outer Glow · Motion Blur',true);
 const optFont=makeOpt('libOptFont','รวมฟอนต์ด้วย','ฟอนต์ปัจจุบัน: '+(snap.font_choice||'-')+' (ถ้าไม่ติ๊ก เวลากดแปะจะคงฟอนต์เดิมของบับเบิลไว้)',false);
 const optFrame=makeOpt('libOptFrame','รวมประเภทกรอบ (frame_type) ด้วย','กรอบปัจจุบัน: '+(FRAME_SHORT[snap.frame_type]||snap.frame_type)+' (ถ้าไม่ติ๊กจะคงประเภทกรอบเดิมไว้)',false);
 checks.append(optFx.lab,optFont.lab,optFrame.lab);

 const refreshModalPreview=()=>{
  renderStylePreviewBox(pvWrap,{
   ...snap,
   include_fx:optFx.cb.checked,
   include_font:optFont.cb.checked,
   include_frame_type:optFrame.cb.checked
  });
 };
 optFx.cb.onchange=refreshModalPreview;
 optFont.cb.onchange=refreshModalPreview;
 optFrame.cb.onchange=refreshModalPreview;
 refreshModalPreview();

 const actions=el('div');actions.className='modal-actions';
 const cancelBtn=btn('ยกเลิก',()=>$('dialog').close());
 const okBtn=btn('บันทึกสไตล์',async()=>{
  const styleName=nInp.value.trim();
  if(!styleName){info('กรุณาตั้งชื่อสไตล์ก่อนบันทึก','','error');nInp.focus();return}
  if(!optFx.cb.checked&&!optFont.cb.checked&&!optFrame.cb.checked){
   info('กรุณาติ๊กเลือกอย่างน้อย 1 องค์ประกอบที่จะบันทึก','','error');
   return;
  }
  const payload={
   name:styleName,
   folder_id:fSel.value,
   new_folder_name:nfInp.value.trim(),
   include_fx:optFx.cb.checked,
   include_font:optFont.cb.checked,
   include_frame_type:optFrame.cb.checked,
   color:[...snap.color],
   stroke:cloneStroke(snap.stroke),
   gradient:cloneGradient(snap.gradient),
   color_overlay:cloneColorOverlay(snap.color_overlay),
   outer_glow:cloneOuterGlow(snap.outer_glow),
   motion_blur:cloneMotionBlur(snap.motion_blur),
   font_choice:optFont.cb.checked?snap.font_choice:'',
   frame_type:optFrame.cb.checked?snap.frame_type:''
  };
  const res=await api('library/styles',payload);
  if(res?.library)applyLibraryPayload(res.library);
  if(res?.folder?.id){
   libSelectedFolder=res.folder.id;
   try{localStorage.setItem(LIB_FOLDER_KEY,libSelectedFolder)}catch{}
  }else if(payload.folder_id&&styleLibrary.folders.some(f=>f.id===payload.folder_id)){
   libSelectedFolder=payload.folder_id;
   try{localStorage.setItem(LIB_FOLDER_KEY,libSelectedFolder)}catch{}
  }
  $('dialog').close();
  setLeftTab('library');
  renderStyleLibrary();
  info('บันทึกสไตล์ "'+styleName+'" ลงคลังแล้ว');
 });
 okBtn.id='libSaveConfirm';
 okBtn.className='primary';
 nInp.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();okBtn.click()}};
 actions.append(cancelBtn,okBtn);
 m.append(pvWrap,fLbl,nfLbl,nLbl,checks,actions);
 setTimeout(()=>nInp.focus(),20);
}
async function applyLibraryStyle(st){
 const b=bubble();
 if(!b){info('กรุณาเลือกบับเบิลก่อนใช้สไตล์','','error');return}
 if(maskEdit){info('กรุณาออกจากโหมดแก้ Mask ก่อนใช้สไตล์','','error');return}
 if(gradModalOpen)closeGradModal(false);
 if(strokeModalOpen)closeStrokeModal(false);
 if(colorOverlayModalOpen)closeColorOverlayModal(false);
 if(motionBlurModalOpen)closeMotionBlurModal(false);
 if(outerGlowModalOpen)closeOuterGlowModal(false);
 const targets=getSelectedBubbles();
 const list=targets.length>1?targets:[b];
 const before=captureGroupProps(list);
 const items=[];
 for(const item of list){
  const il=item.text_layer||(item.text_layer={});
  const patch={id:item.id};
  if(st.include_fx){
   if(Array.isArray(st.color)&&st.color.length===3){
    il.color=[...st.color];
    patch.color=[...st.color];
   }
   const fxObj={
    stroke:cloneStroke(st.stroke),
    gradient:cloneGradient(st.gradient),
    color_overlay:cloneColorOverlay(st.color_overlay),
    outer_glow:cloneOuterGlow(st.outer_glow),
    motion_blur:cloneMotionBlur(st.motion_blur)
   };
   Object.assign(il,fxObj);
   patch.style=fxObj;
  }
  if(st.include_font&&st.font_choice){
   const optList=availableFonts.length?availableFonts:fonts;
   const resolved=resolveFontOption(st.font_choice,optList);
   const chosenFont=(resolved&&resolved.value&&!resolved.missing)?resolved.value:st.font_choice;
   item.font_choice=chosenFont;
   il.font_choice=chosenFont;
   patch.font_choice=chosenFont;
  }
  if(st.include_frame_type&&st.frame_type){
   item.frame_type=st.frame_type;
   patch.frame_type=st.frame_type;
   if(!st.include_font)patch.preserve_font=true;
  }
  items.push(patch);
 }
 pushHistoryEntry(before,captureGroupProps(list),'ใช้สไตล์ "'+st.name+'"'+(list.length>1?' ('+list.length+' กรอบ)':''));
 if(list.length>1){
  queueBatchEdit(items);
 }else{
  const {id:_dropId,...singlePatch}=items[0];
  queueEdit(singlePatch);
 }
 await flush();
 if(st.include_fx&&view!=='thai'&&!compareOriginal&&list.some(t=>t.translation?.trim())){
  view='thai';image();draw();bars();
 }else{
  applyLiveBubblesStyle(list);
 }
 sidebar();inspect();syncTextBarValues();
 info('ใช้สไตล์ "'+st.name+'" แล้ว'+(list.length>1?' ('+list.length+' กรอบ)':''));
}
async function addCurrentColorSwatch(){
 const b=bubble();
 if(!b){info('กรุณาเลือกบับเบิลก่อนเก็บสี','','error');return}
 const l=b.text_layer||{};
 let hexLower='';
 if(colorOverlayModalOpen&&colorOverlayDraft){
  hexLower=normalizeColorOverlay(colorOverlayDraft).color;
 }else if(l.color_overlay?.enabled){
  hexLower=normalizeColorOverlay(l.color_overlay).color;
 }else{
  hexLower=rgb(Array.isArray(l.color)&&l.color.length===3?l.color:[0,0,0]).toLowerCase();
 }
 const res=await api('library/swatches',{color:hexLower,folder_id:libSelectedFolder});
 if(res?.library)applyLibraryPayload(res.library);
 renderStyleLibrary();
 info(res?.duplicate?('มีสี '+hexLower.toUpperCase()+' อยู่ในชุดสีนี้แล้ว'):('เก็บสี '+hexLower.toUpperCase()+' ลงชุดสีแล้ว'));
}
async function applyLibrarySwatch(hexVal){
 if(!hexVal)return;
 const hexLower=rgbToHexUpper(hexToRgb(hexVal)).toLowerCase();
 if(colorOverlayModalOpen&&colorOverlayDraft){
  applyColorOverlayModalColor(hexLower);
  info('เปลี่ยนสี Color Overlay → '+hexLower.toUpperCase());
  return;
 }
 const b=bubble();
 if(!b){info('กรุณาเลือกบับเบิลก่อนใช้สี','','error');return}
 if(maskEdit){info('กรุณาออกจากโหมดแก้ Mask ก่อนใช้สี','','error');return}
 const targets=getSelectedBubbles();
 const list=targets.length>1?targets:[b];
 const useOverlay=!!(b.text_layer?.color_overlay?.enabled);
 const before=captureGroupProps(list);
 if(useOverlay){
  const items=[];
  for(const item of list){
   const il=item.text_layer||(item.text_layer={});
   const co=cloneColorOverlay({...resolveColorOverlayForEnable(il.color_overlay),enabled:true,color:hexLower});
   const st={
    stroke:cloneStroke(il.stroke),
    gradient:cloneGradient(il.gradient),
    color_overlay:co,
    outer_glow:cloneOuterGlow(il.outer_glow),
    motion_blur:cloneMotionBlur(il.motion_blur)
   };
   Object.assign(il,st);
   items.push({id:item.id,style:st});
  }
  saveLastFxColorOverlay(list[0].text_layer.color_overlay);
  pushHistoryEntry(before,captureGroupProps(list),'เปลี่ยนสี Color Overlay ('+hexLower.toUpperCase()+')');
  if(list.length>1)queueBatchEdit(items);
  else queueEdit({style:items[0].style});
  await flush();
  if(view!=='thai'&&!compareOriginal&&list.some(t=>t.translation?.trim())){view='thai';image();draw();bars()}
  else applyLiveBubblesStyle(list);
  sidebar();inspect();
  info('เปลี่ยนสี Color Overlay → '+hexLower.toUpperCase()+(list.length>1?' ('+list.length+' กรอบ)':''));
 }else{
  const col=triplet(hexLower);
  const items=[];
  for(const item of list){
   const il=item.text_layer||(item.text_layer={});
   il.color=[...col];
   items.push({id:item.id,color:[...col]});
  }
  pushHistoryEntry(before,captureGroupProps(list),'เปลี่ยนสีข้อความ ('+hexLower.toUpperCase()+')');
  if(list.length>1)queueBatchEdit(items);
  else queueEdit({color:[...col]});
  await flush();
  if(view!=='thai'&&!compareOriginal&&list.some(t=>t.translation?.trim())){view='thai';image();draw();bars()}
  else applyLiveBubblesStyle(list);
  inspect();syncTextBarValues();
  info('เปลี่ยนสีข้อความ → '+hexLower.toUpperCase()+(list.length>1?' ('+list.length+' กรอบ)':''));
 }
}
function initStyleLibrary(){
 let savedTab='bubbles', savedFolder='', savedSort='smart';
 try{
  savedTab=localStorage.getItem(LEFT_TAB_KEY)||'bubbles';
  savedFolder=localStorage.getItem(LIB_FOLDER_KEY)||'';
  savedSort=localStorage.getItem(LIB_FOLDER_SORT_KEY)||'smart';
 }catch{}
 libSelectedFolder=savedFolder;
 libFolderSortMode=(savedSort==='alpha')?'alpha':'smart';
 syncLibFolderSortButton();
 $('leftTabBubbles')?.addEventListener('click',()=>setLeftTab('bubbles',true));
 $('leftTabLibrary')?.addEventListener('click',()=>setLeftTab('library',true));
 $('libFolderSelect')?.addEventListener('click',e=>{
  e.preventDefault();
  if(libFolderPopoverOpen)closeLibFolderPopover(false);
  else openLibFolderPopover();
 });
 $('libFolderSelect')?.addEventListener('keydown',e=>{
  const c=shortcutCode(e);
  if(c==='ArrowDown'||c==='ArrowUp'||c==='Enter'||c==='Space'){
   e.preventDefault();
   e.stopPropagation();
   if(!libFolderPopoverOpen)openLibFolderPopover();
  }
 });
 const searchInp=$('libFolderSearch'), clearBtn=$('libFolderSearchClear'), sortBtn=$('libFolderSortBtn'), pop=$('libFolderPopover');
 if(searchInp){
  searchInp.addEventListener('compositionstart',()=>{libFolderSearchComposing=true});
  searchInp.addEventListener('compositionend',()=>{
   libFolderSearchComposing=false;
   libFolderSearchQuery=searchInp.value;
   if(clearBtn)clearBtn.hidden=!libFolderSearchQuery;
   renderLibFolderPopoverList(true);
  });
  searchInp.addEventListener('input',()=>{
   libFolderSearchQuery=searchInp.value;
   if(clearBtn)clearBtn.hidden=!libFolderSearchQuery;
   renderLibFolderPopoverList(true);
  });
  searchInp.addEventListener('keydown',e=>{
   if(e.isComposing||e.keyCode===229||libFolderSearchComposing){e.stopPropagation();return}
   const c=shortcutCode(e);
   const mod=e.ctrlKey||e.metaKey;
   if(mod&&!e.altKey&&(c==='KeyK'||c==='KeyS'))return;
   if(c==='ArrowDown'){e.preventDefault();e.stopPropagation();moveLibFolderActive(1);return}
   if(c==='ArrowUp'){e.preventDefault();e.stopPropagation();moveLibFolderActive(-1);return}
   if(c==='Enter'||c==='NumpadEnter'){e.preventDefault();e.stopPropagation();activateCurrentLibFolderItem();return}
   if(c==='Escape'){e.preventDefault();e.stopPropagation();closeLibFolderPopover(true);return}
   e.stopPropagation();
  });
 }
 clearBtn?.addEventListener('click',e=>{
  e.preventDefault();
  libFolderSearchQuery='';
  if(searchInp){searchInp.value='';searchInp.focus()}
  clearBtn.hidden=true;
  renderLibFolderPopoverList(true);
 });
 sortBtn?.addEventListener('click',e=>{
  e.preventDefault();
  libFolderSortMode=(libFolderSortMode==='alpha')?'smart':'alpha';
  try{localStorage.setItem(LIB_FOLDER_SORT_KEY,libFolderSortMode)}catch{}
  renderLibFolderPopoverList(true);
  searchInp?.focus();
 });
 pop?.addEventListener('keydown',e=>{
  if(e.isComposing||e.keyCode===229||libFolderSearchComposing){e.stopPropagation();return}
  const c=shortcutCode(e);
  const mod=e.ctrlKey||e.metaKey;
  if(mod&&!e.altKey&&(c==='KeyK'||c==='KeyS'))return;
  if(c==='Escape'){e.preventDefault();e.stopPropagation();closeLibFolderPopover(true);return}
  if(c==='ArrowDown'){e.preventDefault();e.stopPropagation();moveLibFolderActive(1);return}
  if(c==='ArrowUp'){e.preventDefault();e.stopPropagation();moveLibFolderActive(-1);return}
  e.stopPropagation();
 });
 document.addEventListener('pointerdown',e=>{
  if(!libFolderPopoverOpen)return;
  const p=$('libFolderPopover'), t=$('libFolderSelect');
  if(p&&p.contains(e.target))return;
  if(t&&t.contains(e.target))return;
  closeLibFolderPopover(false);
 },true);
 window.addEventListener('resize',()=>{if(libFolderPopoverOpen)positionLibFolderPopover()});
 $('libAddFolderBtn')?.addEventListener('click',()=>{closeLibFolderPopover(false);openAddFolderModal()});
 $('libDelFolderBtn')?.addEventListener('click',()=>{closeLibFolderPopover(false);run(deleteSelectedLibraryFolder)});
 $('libSaveStyleBtn')?.addEventListener('click',()=>openSaveStyleModal());
 $('libAddSwatchBtn')?.addEventListener('click',()=>run(addCurrentColorSwatch));
 $('libAddAssetBtn')?.addEventListener('click',()=>$('libAssetFile')?.click());
 $('libAssetFile')?.addEventListener('change',()=>run(async()=>{
  const inp=$('libAssetFile');
  if(!inp||!inp.files||!inp.files.length)return;
  try{await uploadLibraryAssetFiles(inp.files)}finally{inp.value=''}
 }));
 setLeftTab(savedTab,false);
}

applyUiScale(localStorage.getItem(UI_SCALE_KEY)||'100',false);
{
 const savedRotGuides=localStorage.getItem(ROTATE_GUIDES_KEY);
 applyRotateGuidesSetting(savedRotGuides!=='0'&&savedRotGuides!=='false',false);
 const savedSmartGuides=localStorage.getItem(SMART_GUIDES_KEY);
 applySmartGuidesSetting(savedSmartGuides!=='0'&&savedSmartGuides!=='false',false);
 const savedSelFill=localStorage.getItem(SELECTION_FILL_KEY);
 applySelectionFillSetting(savedSelFill!=='0'&&savedSelFill!=='false',false);
}
initSfxControls();
initCropControls();
initBrushControls();
initImageOverlayControls();
initStyleLibrary();
restorePanels();
refresh();
run(async()=>{api('runtime').then(r=>{isDesktopRuntime=!!r?.desktop}).catch(()=>{isDesktopRuntime=false});await loadPresets();loadStyleLibrary().catch(()=>{});let last=localStorage.getItem('studio-project');if(last){let record=(await api('projects')).find(x=>x[0]===last);if(record)await project(...record)}});
setTimeout(()=>{if(!drag&&!maskEdit)checkForAppUpdate(true)},1500);

$('viewport').addEventListener('pointerleave',()=>{cursorPoint=null;clearRotNear();updateCursor();if(!eyedropDrag&&eyedropLoupe)eyedropLoupe.hidden=true});
document.addEventListener('pointermove',e=>{
 lastPointer={x:e.clientX,y:e.clientY};
 if(e.isTrusted&&!e.altKey&&altHeld&&!eyedropDrag)releaseAltEyedropper();
 if(e.isTrusted&&!e.altKey&&altDupHeld&&drag?.kind!=='altDuplicate')releaseAltDuplicate();
 if(isEyedropperActive())scheduleLoupeUpdate();
},{passive:true});
document.addEventListener('contextmenu',e=>{
 if(gradDragPickMode){e.preventDefault();exitGradDragPicker(true);return}
 if(eyedropMode==='button'||eyedropDrag){e.preventDefault();cancelEyedropper()}
});
function isTypingField(node){
 const elNode=(node&&node.nodeType===1)?node:node?.parentElement;
 if(!elNode)return false;
 if(elNode.isContentEditable)return true;
 const field=elNode.closest?.('textarea,input,select,[contenteditable]:not([contenteditable="false"])');
 if(!field)return false;
 if(field.tagName==='TEXTAREA'||field.tagName==='SELECT'||field.isContentEditable)return true;
 const t=(field.type||'text').toLowerCase();
 return !['button','checkbox','radio','range','color','file','submit','reset'].includes(t);
}
document.addEventListener('keydown',e=>{
 if(e.isComposing||e.keyCode===229)return;
 const code=shortcutCode(e);
 if((e.key==='Control'||code==='ControlLeft'||code==='ControlRight')&&isSmartMoveDrag(drag)&&drag.lastClientX!==undefined){
  scheduleMoveDragFrame(drag.lastClientX,drag.lastClientY,true);
  return;
 }
 if((e.key==='Alt'||code==='AltLeft'||code==='AltRight')&&!e.ctrlKey&&!e.metaKey){
  if(!$('dialog').open)e.preventDefault();
  if(!altHeld&&canUseAltEyedropper(e.target)){
   altHeld=true;altPicked=false;altPickedTarget=null;altLastHex='';
   syncEyedropperUi();
   scheduleLoupeUpdate();
  }else if(!altDupHeld&&canUseAltDuplicate()){
   altDupHeld=true;
   syncAltDuplicateUi();
  }
  return;
 }
 if(code==='Space'&&!e.ctrlKey&&!e.metaKey&&!e.altKey&&!$('dialog').open&&!libFolderPopoverOpen&&!!page()&&!isTypingField(e.target)&&!isTypingField(document.activeElement)){
  e.preventDefault();
  if(!spaceHeld){
   if((maskEdit&&drag?.kind==='maskPaint'||brushMode&&drag?.kind==='brushPaint'||eraserMode&&drag?.kind==='eraserPaint')&&cursorPoint){
    const wasMaskPaint=drag?.kind==='maskPaint';
    $('viewport').onpointerup(e);
    drag={kind:'pan',p:[...cursorPoint],sx:$('viewport').scrollLeft,sy:$('viewport').scrollTop,viaSpace:true,fromMaskPaint:wasMaskPaint};
   }
   spaceHeld=true;
   if(eyedropLoupe)eyedropLoupe.hidden=true;
   updateCursor();
  }
  return;
 }
},true);
function releaseHand(resume){
 if(!spaceHeld)return;
 spaceHeld=false;
 if(drag?.kind==='pan'&&drag.viaSpace){
  const fromPaint=!!drag.fromMaskPaint;
  drag=null;
  if(resume&&fromPaint&&maskEdit&&cursorPoint&&$('paint').dataset.ready==='yes'){
   const stRect=$('stage').getBoundingClientRect(),invZoom=1/zoom;
   const p=[(cursorPoint[0]-stRect.left)*invZoom,(cursorPoint[1]-stRect.top)*invZoom];
   drag={kind:'maskPaint',points:[p],radius:+$('radius').value,erase,stageLeft:stRect.left,stageTop:stRect.top,invZoom,lastDrawn:null};
   pendingPoints=[p];
   document.body.classList.add('mask-painting');
   scheduleMaskPaintFrame();
  }
 }
 updateCursor();
 if(isEyedropperActive())scheduleLoupeUpdate();
}
document.addEventListener('keyup',e=>{
 const code=shortcutCode(e);
 if((e.key==='Control'||code==='ControlLeft'||code==='ControlRight')&&isSmartMoveDrag(drag)&&drag.lastClientX!==undefined){
  scheduleMoveDragFrame(drag.lastClientX,drag.lastClientY,false);
 }
 if(e.key==='Alt'||code==='AltLeft'||code==='AltRight'){
  if(!$('dialog').open)e.preventDefault();
  releaseAltEyedropper();
  releaseAltDuplicate();
 }
 if(code==='Space'){
  if(spaceHeld)e.preventDefault();
  releaseHand(true);
 }
});
window.addEventListener('blur',()=>{cancelMoveDragRaf();hideSmartGuides();stopTbSizeHold(true);releaseHand(false);releaseAltEyedropper();releaseAltDuplicate();if(gradDragSession)exitGradDragPicker(false);if(eyedropDrag){eyedropDrag=null;syncEyedropperUi()}});
