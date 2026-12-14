"""Reusable Chromium exporter for editable Photopea PSD documents."""
import asyncio
import atexit
import json
import os
import queue
import secrets
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from PIL import Image
from text_layout import FONT_NAME, FONT_POSTSCRIPT, resolve_font, _read_font_entry, _match_entry

PHOTOPEA_URL='https://www.photopea.com'
TALL_IMAGE_THRESHOLD = 16000
TALL_CHUNK_MAX_PX = 10000
TALL_TIMEOUT_MS = 240000
MAX_TRANSFER_CHUNK_BYTES = 8 * 1024 * 1024  # 8 MB strict upper limit per binary transfer chunk
TRANSFER_CHUNK_BYTES = 4 * 1024 * 1024      # 4 MB default chunk size (<= 8 MB)


HOST_HTML="""<!doctype html>
<html>
<head><meta charset="utf-8"></head>
<body style="margin:0;overflow:hidden">
<iframe id="pp" style="width:1280px;height:800px;border:0"></iframe>
<script>
const MAX_CHUNK_BYTES = 8 * 1024 * 1024;
const iframe = document.getElementById('pp');
let pending = null;
window.addEventListener('message', (e) => {
  if (!pending || e.source !== iframe.contentWindow) return;
  if (e.data === 'done') {
    const p = pending;
    pending = null;
    p.resolve(p.result);
  } else if (e.data instanceof ArrayBuffer) {
    pending.result.buffers.push(e.data);
  } else if (ArrayBuffer.isView(e.data)) {
    const v = e.data;
    pending.result.buffers.push(v.buffer.slice(v.byteOffset, v.byteOffset + v.byteLength));
  } else {
    pending.result.echoes.push(String(e.data));
  }
});

window.__ppAbort = (reason) => {
  if (!pending) return;
  const p = pending;
  pending = null;
  if (p.result && p.result.buffers) p.result.buffers.length = 0;
  p.reject(new Error(reason || 'Photopea aborted'));
};

window.__ppInit = (url, timeoutMs) => new Promise((resolve, reject) => {
  const timer = setTimeout(() => {
    pending = null;
    reject(new Error('Photopea did not finish loading within ' + timeoutMs + ' ms'));
  }, timeoutMs || 90000);
  pending = {
    result: { echoes: [], buffers: [] },
    resolve: (res) => {
      clearTimeout(timer);
      const bufferCount = res.buffers.length;
      res.buffers.length = 0;
      resolve({ echoes: res.echoes, bufferCount });
    },
    reject: (err) => { clearTimeout(timer); reject(err); }
  };
  iframe.src = url;
});

window.__ppSendAsset = async (assetUrl, totalSize, chunkSize, timeoutMs) => {
  const size = Math.max(0, Number(totalSize) || 0);
  const step = Math.max(1, Math.min(Number(chunkSize) || MAX_CHUNK_BYTES, MAX_CHUNK_BYTES));
  let assembled = new Uint8Array(size);
  let offset = 0;
  let chunkIndex = 0;
  try {
    while (offset < size) {
      const len = Math.min(step, size - offset);
      const sep = assetUrl.includes('?') ? '&' : '?';
      const resp = await fetch(`${assetUrl}${sep}offset=${offset}&length=${len}&chunk=${chunkIndex}`, {
        cache: 'no-store'
      });
      if (!resp.ok) throw new Error('Asset chunk fetch failed: ' + resp.status);
      let chunkBuf = await resp.arrayBuffer();
      if (chunkBuf.byteLength !== len) {
        throw new Error('Asset chunk size mismatch: expected ' + len + ', got ' + chunkBuf.byteLength);
      }
      assembled.set(new Uint8Array(chunkBuf), offset);
      chunkBuf = null;
      offset += len;
      chunkIndex++;
    }
    let buf = assembled.buffer;
    assembled = null;
    return await new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        pending = null;
        reject(new Error('Photopea asset load timed out'));
      }, timeoutMs || 90000);
      pending = {
        result: { echoes: [], buffers: [] },
        resolve: (res) => {
          clearTimeout(timer);
          const bufferCount = res.buffers.length;
          res.buffers.length = 0;
          resolve({ echoes: res.echoes, bufferCount, chunksSent: chunkIndex, totalBytes: size });
        },
        reject: (err) => { clearTimeout(timer); reject(err); }
      };
      iframe.contentWindow.postMessage(buf, '*', [buf]);
      buf = null;
    });
  } finally {
    assembled = null;
  }
};

window.__ppRunScript = async (script, uploadUrl, chunkSize, timeoutMs) => {
  const step = Math.max(1, Math.min(Number(chunkSize) || MAX_CHUNK_BYTES, MAX_CHUNK_BYTES));
  const res = await new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      pending = null;
      reject(new Error('Photopea script timed out'));
    }, timeoutMs || 120000);
    pending = {
      result: { echoes: [], buffers: [] },
      resolve: (r) => { clearTimeout(timer); resolve(r); },
      reject: (err) => { clearTimeout(timer); reject(err); }
    };
    iframe.contentWindow.postMessage(script, '*');
  });
  let uploaded = 0;
  let chunksUploaded = 0;
  let totalBytes = 0;
  try {
    for (let bi = 0; bi < res.buffers.length; bi++) {
      let buf = res.buffers[bi];
      res.buffers[bi] = null;
      if (!buf) continue;
      const total = buf.byteLength;
      if (total < 4) throw new Error('Invalid PSD output buffer size: ' + total);
      let view = new Uint8Array(buf);
      const chunkCount = Math.max(1, Math.ceil(total / step));
      let offset = 0;
      let ci = 0;
      while (offset < total) {
        const end = Math.min(total, offset + step);
        let chunk = view.subarray(offset, end);
        const sep = uploadUrl.includes('?') ? '&' : '?';
        const up = await fetch(
          `${uploadUrl}${sep}index=${ci}&total=${chunkCount}&offset=${offset}&total_size=${total}`,
          {
            method: 'POST',
            headers: {
              'Content-Type': 'application/octet-stream',
              'X-Chunk-Index': String(ci),
              'X-Chunk-Count': String(chunkCount),
              'X-Chunk-Offset': String(offset),
              'X-Total-Size': String(total),
            },
            body: chunk,
          }
        );
        chunk = null;
        if (!up.ok) throw new Error('PSD chunk upload failed: ' + up.status);
        offset = end;
        ci++;
        chunksUploaded++;
      }
      totalBytes += total;
      view = null;
      buf = null;
      uploaded++;
    }
  } finally {
    if (res && res.buffers) res.buffers.length = 0;
  }
  return { echoes: res.echoes, uploaded, chunksUploaded, totalBytes };
};
</script>
</body>
</html>
"""


def _photopea_build_pass1_script(payload):
    return Path(__file__).with_name('text_layer_fx.jsx').read_text('utf-8') + '\nvar job = ' + json.dumps(payload, ensure_ascii=True) + ';\n' + r'''
(function () {
    function trimLower(s) {
        return String(s || '').replace(/^\s+|\s+$/g, '').toLowerCase();
    }
    function isInpaintName(name) {
        var lc = trimLower(name);
        return lc === 'inpaint' || lc === 'inpainted';
    }
    function isOriginalBaseName(name) {
        var lc = trimLower(name);
        return lc === 'original image' || lc === 'background' || lc === 'original' || lc === '\u0e15\u0e49\u0e19\u0e09\u0e1a\u0e31\u0e1a' || lc === 'raw' || lc === 'orig' || lc === 'layer 0';
    }
    function findImageLayerCI(container, targetName) {
        var want = trimLower(targetName);
        if (!want) return null;
        for (var i = 0; i < container.layers.length; i++) {
            var lyr = container.layers[i];
            if (lyr.typename === 'LayerSet') {
                var nested = findImageLayerCI(lyr, targetName);
                if (nested) return nested;
            } else if (lyr.kind !== LayerKind.TEXT) {
                if (trimLower(lyr.name) === want) return lyr;
            }
        }
        return null;
    }
    function collectInpaintLayers(container, extraName, outList) {
        var extraLC = trimLower(extraName);
        for (var i = 0; i < container.layers.length; i++) {
            var lyr = container.layers[i];
            if (lyr.typename === 'LayerSet') {
                collectInpaintLayers(lyr, extraName, outList);
            } else if (lyr.kind !== LayerKind.TEXT) {
                var lc = trimLower(lyr.name);
                if (isInpaintName(lc) || (extraLC && lc === extraLC)) {
                    outList.push(lyr);
                }
            }
        }
    }
    function arrayContains(arr, item) {
        for (var i = 0; i < arr.length; i++) {
            if (arr[i] === item) return true;
        }
        return false;
    }
    function findOriginalBaseLayer(doc, excludeList) {
        var fallback = null;
        for (var i = doc.layers.length - 1; i >= 0; i--) {
            var lyr = doc.layers[i];
            if (lyr.typename === 'LayerSet') continue;
            if (lyr.kind === LayerKind.TEXT) continue;
            if (isInpaintName(lyr.name)) continue;
            if (excludeList && arrayContains(excludeList, lyr)) continue;
            if (isOriginalBaseName(lyr.name)) return lyr;
            if (!fallback) fallback = lyr;
        }
        return fallback;
    }
    function isImmediatelyAbove(doc, topLyr, bottomLyr) {
        for (var i = 0; i < doc.layers.length - 1; i++) {
            if (doc.layers[i] === topLyr && doc.layers[i + 1] === bottomLyr) return true;
        }
        return false;
    }
    function moveLayerAbove(doc, layerToMove, targetLayer) {
        if (!layerToMove || !targetLayer || layerToMove === targetLayer) return;
        if (isImmediatelyAbove(doc, layerToMove, targetLayer)) return;
        try {
            doc.activeLayer = layerToMove;
            layerToMove.move(targetLayer, ElementPlacement.PLACEBEFORE);
        } catch (eMv) {}
    }
    function removeEmptyInpaintGroups(container) {
        for (var i = container.layers.length - 1; i >= 0; i--) {
            var lyr = container.layers[i];
            if (lyr.typename === 'LayerSet') {
                removeEmptyInpaintGroups(lyr);
                if (lyr.layers.length === 0 && isInpaintName(lyr.name)) {
                    try { lyr.allLocked = false; } catch (e0) {}
                    try { lyr.remove(); } catch (e1) {}
                }
            }
        }
    }
    function removeVisibleTextLayers(container, parentVisible) {
        var removedAny = false;
        for (var i = container.layers.length - 1; i >= 0; i--) {
            var lyr = container.layers[i];
            var isVis = parentVisible && lyr.visible;
            if (lyr.typename === 'LayerSet') {
                var childRemoved = removeVisibleTextLayers(lyr, isVis);
                if (childRemoved) removedAny = true;
                if (lyr.layers.length === 0 && (childRemoved || lyr.name === 'TEXT - Thai')) {
                    try { lyr.remove(); } catch (e0) {}
                }
            } else if (lyr.kind === LayerKind.TEXT && isVis) {
                try { lyr.allLocked = false; } catch (e1) {}
                lyr.remove();
                removedAny = true;
            }
        }
        return removedAny;
    }
    var out = { ok: false, clean_layers: 0, overlay_layers: 0, text_count: 0 };
    try {
        if (app.documents.length < 1) throw new Error('Background document not opened in Photopea');
        var mainDoc = app.documents[0];
        app.activeDocument = mainDoc;
        var inpaintAnchor = null;
        var overlayLayers = [];
        var textGroup = null;

        if (job.source_psd) {
            removeVisibleTextLayers(mainDoc, true);
            var targetName = job.inpaint_layer_name || 'inpaint';
            var existingInpaints = [];
            collectInpaintLayers(mainDoc, targetName, existingInpaints);
            var primaryExisting = null;
            for (var ei = 0; ei < existingInpaints.length; ei++) {
                if (existingInpaints[ei].visible) { primaryExisting = existingInpaints[ei]; break; }
            }
            if (!primaryExisting && existingInpaints.length > 0) primaryExisting = existingInpaints[0];

            var origVis = primaryExisting ? Boolean(primaryExisting.visible) : true;
            var origOp = primaryExisting ? primaryExisting.opacity : 100;
            var origBlend = primaryExisting ? primaryExisting.blendMode : BlendMode.NORMAL;

            if (job.has_inpaint_replace) {
                var repl = null;
                if (job.inpaint_premerged_name) {
                    repl = findImageLayerCI(mainDoc, job.inpaint_premerged_name) || mainDoc.layers[0];
                } else {
                    if (app.documents.length < 2) throw new Error('Updated inpaint document missing in Photopea');
                    var patchDoc = app.documents[1];
                    app.activeDocument = patchDoc;
                    var tmpName = '__MANHWA_INPAINT_TMP__';
                    patchDoc.activeLayer.name = tmpName;
                    patchDoc.activeLayer.duplicate(mainDoc, ElementPlacement.PLACEATBEGINNING);
                    patchDoc.close(SaveOptions.DONOTSAVECHANGES);
                    mainDoc = app.documents[0];
                    app.activeDocument = mainDoc;
                    repl = findImageLayerCI(mainDoc, tmpName) || findImageLayerCI(mainDoc, tmpName + ' copy') || mainDoc.layers[0];
                    if (repl) {
                        var rb = repl.bounds;
                        repl.translate(-rb[0].value, -rb[1].value);
                    }
                }
                // Re-collect all old inpaint/Inpainted layers (excluding repl) and remove every single one
                var staleInpaints = [];
                collectInpaintLayers(mainDoc, targetName, staleInpaints);
                for (var ri = staleInpaints.length - 1; ri >= 0; ri--) {
                    var stale = staleInpaints[ri];
                    if (stale === repl) continue;
                    try { stale.allLocked = false; } catch (eLkS) {}
                    try { stale.remove(); } catch (eRmS) {}
                }
                removeEmptyInpaintGroups(mainDoc);
                if (repl) {
                    try { repl.opacity = origOp; } catch (eOp) {}
                    try { repl.blendMode = origBlend; } catch (eBm) {}
                    repl.visible = true;
                    repl.name = 'inpaint';
                    inpaintAnchor = repl;
                }
                out.clean_layers++;
            } else {
                if (primaryExisting) {
                    for (var di = existingInpaints.length - 1; di >= 0; di--) {
                        if (existingInpaints[di] !== primaryExisting) {
                            try { existingInpaints[di].allLocked = false; } catch (eLkD) {}
                            try { existingInpaints[di].remove(); } catch (eRmD) {}
                        }
                    }
                    removeEmptyInpaintGroups(mainDoc);
                    try { primaryExisting.name = 'inpaint'; } catch (eRn) {}
                    inpaintAnchor = primaryExisting;
                }
            }
        } else if (job.preassembled) {
            out.clean_layers = job.preassembled_clean_layers || 0;
            inpaintAnchor = findImageLayerCI(mainDoc, 'CLEAN') || findImageLayerCI(mainDoc, 'inpaint');
        } else {
            mainDoc.activeLayer.name = 'Background';
            for (var i = 0; i < job.patches.length; i++) {
                var patch = job.patches[i];
                if (app.documents.length < 2) throw new Error('Patch document missing in Photopea');
                var patchDoc = app.documents[1];
                app.activeDocument = patchDoc;
                patchDoc.activeLayer.name = patch.name;
                patchDoc.activeLayer.duplicate(mainDoc, ElementPlacement.PLACEATBEGINNING);
                patchDoc.close(SaveOptions.DONOTSAVECHANGES);
                app.activeDocument = mainDoc;
                mainDoc.layers[0].name = patch.name;
                if (patch.left || patch.top) {
                    var pb = mainDoc.layers[0].bounds;
                    mainDoc.layers[0].translate(patch.left - pb[0].value, patch.top - pb[1].value);
                }
                inpaintAnchor = mainDoc.layers[0];
                out.clean_layers++;
            }
        }

        var overlays = job.overlays || [];
        for (var oi = 0; oi < overlays.length; oi++) {
            var ov = overlays[oi];
            var ovLyr = null;
            var finalOvName = ov.name || ('Overlay ' + (oi + 1));
            if (ov.premerged_name) {
                ovLyr = findImageLayerCI(mainDoc, ov.premerged_name);
            } else {
                if (app.documents.length < 2) throw new Error('Overlay document missing in Photopea');
                var ovDoc = app.documents[1];
                app.activeDocument = ovDoc;
                var tmpOvName = '__MANHWA_OV_TMP_' + oi + '__';
                ovDoc.activeLayer.name = tmpOvName;
                ovDoc.activeLayer.duplicate(mainDoc, ElementPlacement.PLACEATBEGINNING);
                ovDoc.close(SaveOptions.DONOTSAVECHANGES);
                mainDoc = app.documents[0];
                app.activeDocument = mainDoc;
                ovLyr = findImageLayerCI(mainDoc, tmpOvName) || findImageLayerCI(mainDoc, tmpOvName + ' copy') || mainDoc.layers[0];
                if (!ovLyr) throw new Error('Overlay layer duplication failed in Photopea');
                var ob = ovLyr.bounds;
                if (ob[2].value > ob[0].value && ob[3].value > ob[1].value) {
                    ovLyr.translate(ov.left - ob[0].value, ov.top - ob[1].value);
                }
            }
            if (ovLyr) {
                if (ov.opacity !== undefined && ov.opacity !== null) {
                    try { ovLyr.opacity = Number(ov.opacity); } catch (eOvOp) {}
                }
                ovLyr.name = finalOvName;
                overlayLayers.push(ovLyr);
                out.overlay_layers++;
            }
        }

        var docRes = (mainDoc.resolution && mainDoc.resolution > 0) ? mainDoc.resolution : 72.0;
        out.resolution = docRes;
        if (job.texts.length) {
            textGroup = mainDoc.layerSets.add();
            textGroup.name = 'TEXT - Thai';
            for (var t = 0; t < job.texts.length; t++) {
                var data = job.texts[t];
                var rect = data.box;
                var sizePx = Number(data.font_size) || 24;
                var targetCx = (data.center && data.center.length === 2) ? Number(data.center[0]) : (rect[0] + rect[2]) / 2;
                var lyr = textGroup.artLayers.add();
                lyr.name = data.name;
                lyr.kind = LayerKind.TEXT;
                var item = lyr.textItem;
                item.contents = (data.text || '').split('\n').join('\r');
                item.font = data.font || job.font;
                // Photopea's UnitValue(sizePx, 'px') writes exact canvas-pixel FontSize regardless of doc.resolution (72/96/150/300 DPI).
                item.size = new UnitValue(sizePx, 'px');
                var ink = new SolidColor();
                ink.rgb.red = data.color[0];
                ink.rgb.green = data.color[1];
                ink.rgb.blue = data.color[2];
                item.color = ink;
                item.useAutoLeading = true; item.autoLeadingAmount = 120;
                item.justification = data.alignment === 'left' ? Justification.LEFT : data.alignment === 'right' ? Justification.RIGHT : Justification.CENTER;
                item.position = [targetCx, rect[1] + sizePx];
                if ((data.color_spans && data.color_spans.length) || (data.font_spans && data.font_spans.length)) {
                    applyTextColorSpans(mainDoc, lyr, data, true, sizePx, data.font || job.font);
                }
                out.text_count++;
            }
        }

        // Strictly enforce bottom-to-top Layer Stack Z-order:
        // 1) Bottom: Original Image (keep original visibility)
        // 2) Above Original Image: single merged 'inpaint' (or 'CLEAN') layer
        // 3) Above inpaint: image_overlays (in order)
        // 4) Topmost: 'TEXT - Thai' group
        var excludeOrig = overlayLayers.slice();
        if (inpaintAnchor) excludeOrig.push(inpaintAnchor);
        var origBaseLayer = findOriginalBaseLayer(mainDoc, excludeOrig);
        if (origBaseLayer && mainDoc.layers.length > 1 && mainDoc.layers[mainDoc.layers.length - 1] !== origBaseLayer) {
            try {
                if (!origBaseLayer.isBackgroundLayer) {
                    mainDoc.activeLayer = origBaseLayer;
                    origBaseLayer.move(mainDoc.layers[mainDoc.layers.length - 1], ElementPlacement.PLACEAFTER);
                }
            } catch (eMoveOrig) {}
        }
        if (inpaintAnchor) {
            if (origBaseLayer && origBaseLayer !== inpaintAnchor) {
                moveLayerAbove(mainDoc, inpaintAnchor, origBaseLayer);
            } else if (mainDoc.layers.length > 1 && mainDoc.layers[mainDoc.layers.length - 1] !== inpaintAnchor) {
                try {
                    mainDoc.activeLayer = inpaintAnchor;
                    inpaintAnchor.move(mainDoc.layers[mainDoc.layers.length - 1], ElementPlacement.PLACEAFTER);
                } catch (eMoveInpEnd) {}
            }
        }
        var stackAnchor = inpaintAnchor || origBaseLayer;
        for (var ok = 0; ok < overlayLayers.length; ok++) {
            var ovItem = overlayLayers[ok];
            if (!ovItem) continue;
            if (stackAnchor && stackAnchor !== ovItem) {
                moveLayerAbove(mainDoc, ovItem, stackAnchor);
            }
            stackAnchor = ovItem;
        }
        if (textGroup && mainDoc.layers.length > 0 && mainDoc.layers[0] !== textGroup) {
            try {
                mainDoc.activeLayer = textGroup;
                textGroup.move(mainDoc.layers[0], ElementPlacement.PLACEBEFORE);
            } catch (eMoveTxt) {}
        }

        out.ok = true;
    } catch (err) {
        out.error = String(err);
    }
    app.echoToOE('PASS1:' + JSON.stringify(out));
})();
'''


def _photopea_build_pass2_script(payload):
    return Path(__file__).with_name('text_layer_fx.jsx').read_text('utf-8')+'\nvar job = ' + json.dumps(payload, ensure_ascii=True) + ';\n' + r'''
(function () {
    function bpx(layer) {
        var b = layer.bounds;
        return [b[0].value, b[1].value, b[2].value, b[3].value];
    }
    function hex2(n) {
        var s = Math.max(0, Math.min(255, Math.round(n))).toString(16).toUpperCase();
        return s.length < 2 ? '0' + s : s;
    }
    var report = { ok: false, backend: 'photopea', photoshop: 'Photopea', clean_layers: job.has_inpaint_replace ? 1 : job.patches.length, overlay_layers: (job.overlays || []).length, text_layers: [] };
    try {
        var doc = app.activeDocument;
        var docRes = (doc.resolution && doc.resolution > 0) ? doc.resolution : 72.0;
        report.resolution = docRes;
        if (job.texts.length) {
            var grp = doc.layerSets.getByName('TEXT - Thai');
            for (var t = 0; t < job.texts.length; t++) {
                var data = job.texts[t];
                var rect = data.box;
                var lyr = grp.artLayers.getByName(data.name);
                var item = lyr.textItem;
                // Strictly preserve the exact font size (px) chosen in Studio UI — never auto-shrink to fit old box bounds.
                var size = Number(data.font_size) || 24;
                var sizePt = size * (72.0 / docRes);
                var b = bpx(lyr);
                var targetCx = (data.center && data.center.length === 2) ? Number(data.center[0]) : (rect[0] + rect[2]) / 2;
                var targetCy = (data.center && data.center.length === 2) ? Number(data.center[1]) : (rect[1] + rect[3]) / 2;
                if (b[2] > b[0] && b[3] > b[1]) {
                    lyr.translate(targetCx - (b[0] + b[2]) / 2, targetCy - (b[1] + b[3]) / 2);
                }
                if (data.rotation && Math.abs(data.rotation) >= 0.05) {
                    lyr.rotate(data.rotation, AnchorPosition.MIDDLECENTER);
                    var br = bpx(lyr);
                    if (br[2] > br[0] && br[3] > br[1]) {
                        lyr.translate(targetCx - (br[0] + br[2]) / 2, targetCy - (br[1] + br[3]) / 2);
                    }
                }
                b = bpx(lyr);
                var colHex = hex2(data.color[0]) + hex2(data.color[1]) + hex2(data.color[2]);
                var lyrName = lyr.name;
                var lyrText = item.contents;
                var lyrFont = item.font;
                applyTextFX(doc,lyr,data,true);
                var mbInfo = applyTextMotionBlurSmartFilter(doc,lyr,data,true);
                report.text_layers.push({
                    id: data.id,
                    name: lyrName,
                    text: lyrText,
                    font: lyrFont,
                    font_size: size,
                    font_size_pt: sizePt,
                    resolution: docRes,
                    auto_leading: true,
                    color: colHex,
                    bounds: b,
                    box: rect,
                    rotation: data.rotation || 0,
                    smart_object: Boolean(mbInfo),
                    motion_blur: mbInfo,
                    tracking: 0,
                    kerning: 'AutoKernType.METRICS',
                    antialias: 'AntiAlias.SHARP',
                    horizontal_scale: 100,
                    vertical_scale: 100,
                    baseline_shift: 0,
                    language: 'Language.ENGLISHUK',
                    auto_leading_amount: 120
                });
            }
        }
        doc.saveToOE('psd');
        report.ok = true;
    } catch (err) {
        report.error = String(err);
    }
    app.echoToOE('REPORT:' + JSON.stringify(report));
})();
'''


class _TransferHandler(BaseHTTPRequestHandler):
    """Stream the current job's named assets and PSD output in <= 8 MB chunks over loopback."""
    def log_message(self, *args):
        pass

    def _send_cors_headers(self):
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header(
            'Access-Control-Allow-Headers',
            'Content-Type, X-Chunk-Index, X-Chunk-Count, X-Chunk-Offset, X-Total-Size',
        )
        self.send_header('Access-Control-Allow-Private-Network', 'true')
        self.send_header('Cache-Control', 'no-store')

    def do_OPTIONS(self):
        self.send_response(204)
        self._send_cors_headers()
        self.end_headers()

    def do_GET(self):
        transfer = self.server
        parsed = urlsplit(self.path)
        if parsed.path == transfer.prefix:
            body = HOST_HTML.encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Referrer-Policy', 'no-referrer')
            self._send_cors_headers()
            self.end_headers()
            self.wfile.write(body)
            return
        entry = transfer.assets.get(parsed.path)
        if entry is None:
            self.send_error(404)
            return
        path, mime = entry
        file_size = path.stat().st_size
        qs = parse_qs(parsed.query)
        try:
            if 'offset' in qs or 'length' in qs:
                offset = int(qs.get('offset', ['0'])[0])
                length = int(qs.get('length', [str(max(0, file_size - offset))])[0])
            else:
                offset = 0
                length = file_size
        except ValueError:
            self.send_error(400)
            return
        if length > MAX_TRANSFER_CHUNK_BYTES:
            self.send_error(413, 'Chunk exceeds 8 MB limit')
            return
        if offset < 0 or length < 0 or offset + length > file_size:
            self.send_error(400)
            return
        with path.open('rb') as src:
            src.seek(offset)
            self.send_response(200)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(length))
            self._send_cors_headers()
            self.end_headers()
            remaining = length
            while remaining > 0:
                part = src.read(min(remaining, 1024 * 1024))
                if not part:
                    break
                self.wfile.write(part)
                remaining -= len(part)
        with transfer.stats_lock:
            transfer.inbound_chunks.append(length)

    def do_POST(self):
        transfer = self.server
        output = transfer.output
        parsed = urlsplit(self.path)
        if parsed.path != transfer.prefix + 'result' or output is None:
            self.send_error(404)
            return
        try:
            length = int(self.headers.get('Content-Length', '0'))
        except ValueError:
            self.send_error(400)
            return
        if length > MAX_TRANSFER_CHUNK_BYTES:
            self.send_error(413, 'Chunk exceeds 8 MB limit')
            return
        if length < 1:
            self.send_error(400)
            return
        qs = parse_qs(parsed.query)
        try:
            index = int(qs.get('index', [self.headers.get('X-Chunk-Index', '0')])[0])
            total = int(qs.get('total', [self.headers.get('X-Chunk-Count', '1')])[0])
            offset = int(qs.get('offset', [self.headers.get('X-Chunk-Offset', '0')])[0])
            total_size = int(qs.get('total_size', [self.headers.get('X-Total-Size', str(length))])[0])
        except ValueError:
            self.send_error(400)
            return
        if total < 1 or not (0 <= index < total):
            self.send_error(400)
            return
        if not (4 <= total_size <= 4 * 1024 * 1024 * 1024):
            self.send_error(400)
            return
        if offset < 0 or offset + length > total_size:
            self.send_error(400)
            return

        part_path = output.with_name(output.name + '.part')
        with transfer.write_lock:
            if index == 0:
                if offset != 0:
                    self.send_error(400)
                    return
                output.parent.mkdir(parents=True, exist_ok=True)
                transfer._rx_offset = 0
                transfer._rx_total = total_size
                transfer._rx_chunks = 0
                mode = 'wb'
            else:
                if offset != transfer._rx_offset or total_size != transfer._rx_total:
                    self.send_error(400)
                    return
                mode = 'ab'
            remaining = length
            try:
                with part_path.open(mode) as dst:
                    while remaining > 0:
                        part = self.rfile.read(min(remaining, 1024 * 1024))
                        if not part:
                            raise OSError('Unexpected EOF while reading PSD chunk')
                        dst.write(part)
                        remaining -= len(part)
            except Exception:
                part_path.unlink(missing_ok=True)
                transfer._rx_offset = 0
                transfer._rx_total = 0
                transfer._rx_chunks = 0
                self.send_error(400)
                return
            transfer._rx_offset += length
            transfer._rx_chunks += 1
            if index == total - 1:
                if transfer._rx_offset != total_size:
                    part_path.unlink(missing_ok=True)
                    transfer._rx_offset = 0
                    transfer._rx_total = 0
                    transfer._rx_chunks = 0
                    self.send_error(400)
                    return
                os.replace(part_path, output)
                transfer._rx_offset = 0
                transfer._rx_total = 0
                transfer._rx_chunks = 0
        with transfer.stats_lock:
            transfer.outbound_chunks.append(length)
        self.send_response(200)
        self.send_header('Content-Length', '0')
        self._send_cors_headers()
        self.end_headers()


def _create_transfer_server():
    server = ThreadingHTTPServer(('127.0.0.1', 0), _TransferHandler)
    server.assets = {}
    server.output = None
    server.prefix = '/' + secrets.token_urlsafe(24) + '/'
    server.write_lock = threading.Lock()
    server.stats_lock = threading.Lock()
    server.inbound_chunks = []
    server.outbound_chunks = []
    server._rx_offset = 0
    server._rx_total = 0
    server._rx_chunks = 0
    return server


def _slice_image_chunks(img_path, chunk_dir, prefix, max_px=TALL_CHUNK_MAX_PX):
    """Split a large image into fast PNG chunks (<= max_px per side) for single-document Photopea assembly."""
    chunk_dir = Path(chunk_dir)
    chunk_dir.mkdir(parents=True, exist_ok=True)
    chunks = []
    with Image.open(img_path) as im:
        w, h = im.size
        src = im.convert('RGBA') if 'A' in im.getbands() else im.convert('RGB')
        idx = 0
        for y0 in range(0, h, max_px):
            y1 = min(h, y0 + max_px)
            for x0 in range(0, w, max_px):
                x1 = min(w, x0 + max_px)
                tile = src.crop((x0, y0, x1, y1))
                out_path = chunk_dir / f'{prefix}_{idx}.png'
                tile.save(out_path, format='PNG', compress_level=1)
                chunks.append({'path': str(out_path), 'left': x0, 'top': y0, 'width': x1 - x0, 'height': y1 - y0})
                idx += 1
    return {'width': w, 'height': h, 'chunks': chunks}


def _job_doc_dimensions(job):
    w = int(job.get('doc_width') or 0)
    h = int(job.get('doc_height') or 0)
    if w > 0 and h > 0:
        return w, h
    for key_path in ('background', 'inpaint_replace_path'):
        raw = str(job.get(key_path) or '').strip()
        if raw and Path(raw).is_file():
            try:
                with Image.open(raw) as im:
                    return int(im.width), int(im.height)
            except Exception:
                pass
    return 0, 0


_ACTIVE_SESSIONS: set['PhotopeaSession'] = set()
_SESSIONS_LOCK = threading.Lock()


def _extract_driver_proc(pw_cm=None, playwright_obj=None):
    """Best-effort lookup of Playwright's Node.js driver subprocess handle."""
    if pw_cm is not None:
        client = getattr(pw_cm, '_client', None)
        transport = getattr(client, '_transport', None)
        proc = getattr(transport, '_proc', None)
        if proc is not None:
            return proc
    if playwright_obj is not None:
        impl = getattr(playwright_obj, '_impl_obj', None)
        conn = getattr(impl, '_connection', None)
        transport = getattr(conn, '_transport', None)
        proc = getattr(transport, '_proc', None)
        if proc is not None:
            return proc
    return None


def _proc_is_alive(proc) -> bool:
    if proc is None:
        return False
    if getattr(proc, 'returncode', None) is not None:
        return False
    poll = getattr(proc, 'poll', None)
    if callable(poll):
        try:
            return poll() is None
        except Exception:
            return False
    pid = getattr(proc, 'pid', None)
    if not pid:
        return False
    if os.name == 'nt':
        try:
            import ctypes
            SYNCHRONIZE = 0x00100000
            handle = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE, False, int(pid))
            if not handle:
                return False
            try:
                res = ctypes.windll.kernel32.WaitForSingleObject(handle, 0)
                return res == 0x00000102  # WAIT_TIMEOUT -> still running
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def _terminate_process_tree(proc) -> None:
    """Terminate a stray Playwright driver/browser process tree cleanly without popping a console window."""
    if proc is None:
        return
    pid = getattr(proc, 'pid', None)
    if pid and os.name == 'nt':
        try:
            subprocess.run(
                ['taskkill', '/PID', str(int(pid)), '/T', '/F'],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        except Exception:
            pass
    for meth in ('terminate', 'kill'):
        fn = getattr(proc, meth, None)
        if callable(fn):
            try:
                fn()
            except Exception:
                pass
            if not _proc_is_alive(proc):
                break


def close_all_sessions() -> int:
    """Close every active PhotopeaSession cleanly (safe from any thread or atexit)."""
    with _SESSIONS_LOCK:
        sessions = list(_ACTIVE_SESSIONS)
    closed = 0
    for sess in sessions:
        try:
            sess.close()
            closed += 1
        except Exception:
            pass
    return closed


atexit.register(close_all_sessions)


def _has_running_asyncio_loop() -> bool:
    """Return True if the current thread has an active running asyncio event loop."""
    try:
        loop = asyncio.get_running_loop()
        return bool(loop is not None and loop.is_running())
    except RuntimeError:
        return False


def _run_in_clean_thread(fn, *args, thread_name='photopea-worker', **kwargs):
    """Run `fn(*args, **kwargs)` in a brand-new daemon thread with no asyncio event loop.

    Re-raises any exception raised by `fn` on the caller thread.
    """
    result_box = []
    exc_box = []

    def _runner():
        try:
            result_box.append(fn(*args, **kwargs))
        except BaseException as exc:
            exc_box.append(exc)

    worker = threading.Thread(target=_runner, name=thread_name, daemon=True)
    worker.start()
    worker.join()
    if exc_box:
        raise exc_box[0]
    return result_box[0] if result_box else None


def _run_isolated_photopea_job(
    job,
    *,
    cancel=None,
    url=PHOTOPEA_URL,
    headless=True,
    timeout_ms=TALL_TIMEOUT_MS,
    fonts_dir=None,
    disable_webgl=True,
):
    """Execute a single Photopea job in an isolated session on a clean worker thread.

    Always closes the session and kills any stray driver/browser process tree on that
    worker thread inside `finally`, and re-raises any real error cleanly to the caller.
    """
    def _worker():
        sess = PhotopeaSession(
            url=url,
            headless=headless,
            timeout_ms=timeout_ms,
            fonts_dir=fonts_dir,
            disable_webgl=disable_webgl,
        )
        try:
            with sess:
                return sess.export_job(job, cancel=cancel)
        finally:
            proc = sess._driver_proc or _extract_driver_proc(sess._pw_cm, sess._playwright)
            try:
                sess.close()
            finally:
                if proc is not None and _proc_is_alive(proc):
                    _terminate_process_tree(proc)

    return _run_in_clean_thread(
        _worker,
        thread_name='photopea-tall-worker' if disable_webgl else 'photopea-isolated-worker',
    )


class _SessionWorkerThread:
    """Dedicated clean daemon thread (no asyncio loop) hosting a PhotopeaSession when invoked inside an asyncio loop."""

    def __init__(self, name='photopea-session-worker'):
        self._tasks: queue.Queue = queue.Queue()
        self._stop_sentinel = object()
        self._busy = False
        self.thread_id = None
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._loop, name=name, daemon=True)
        self._thread.start()
        self._ready.wait()

    def _loop(self):
        self.thread_id = threading.get_ident()
        self._ready.set()
        while True:
            item = self._tasks.get()
            if item is self._stop_sentinel:
                return
            fn, args, kwargs, done_ev, out = item
            self._busy = True
            try:
                out['result'] = fn(*args, **kwargs)
            except BaseException as exc:
                out['exc'] = exc
            finally:
                self._busy = False
                done_ev.set()

    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def is_current(self) -> bool:
        return self.thread_id is not None and threading.get_ident() == self.thread_id

    def call(self, fn, *args, timeout=None, **kwargs):
        if self.is_current():
            return fn(*args, **kwargs)
        if not self._thread.is_alive():
            raise RuntimeError('Photopea worker thread is not running')
        done_ev = threading.Event()
        out = {}
        self._tasks.put((fn, args, kwargs, done_ev, out))
        if not done_ev.wait(timeout=timeout):
            raise TimeoutError('Timed out waiting for Photopea worker thread')
        if 'exc' in out:
            raise out['exc']
        return out.get('result')

    def stop(self, timeout=3.0):
        if not self._thread.is_alive():
            return
        self._tasks.put(self._stop_sentinel)
        if not self.is_current():
            self._thread.join(timeout=timeout)


class PhotopeaSession:
    """Reusable headless Playwright Chromium session driving Photopea's Live Messaging API."""

    def __init__(self, url=PHOTOPEA_URL, headless=True, timeout_ms=120000, fonts_dir=None, disable_webgl=False,
                 chunk_bytes=TRANSFER_CHUNK_BYTES):
        self.url=url
        self.headless=headless
        self.timeout_ms=int(timeout_ms)
        self.disable_webgl=bool(disable_webgl)
        self.chunk_bytes=max(1, min(int(chunk_bytes), MAX_TRANSFER_CHUNK_BYTES))
        self._pw_cm=None
        self._playwright=None
        self._driver_proc=None
        self._owner_thread_id=None
        self._worker=None
        self._browser=None
        self._context=None
        self._page=None
        self._server=None
        self._server_thread=None
        self._close_lock=threading.Lock()
        self.loaded_fonts: set[str] = set()
        self.fonts_dir = Path(fonts_dir) if fonts_dir else None
        self._custom_fonts = None
        self._font_alerts=0
        self._page_errors=[]
        self.browser_channel=None

    def _launch_browser(self):
        env_channel=(os.environ.get('MANHWA_PHOTOPEA_CHANNEL') or '').strip()
        launch_kwargs = {'headless': self.headless}
        if self.disable_webgl:
            launch_kwargs['args'] = [
                '--disable-webgl',
                '--disable-webgl2',
                '--disable-gpu',
                '--disable-gpu-compositing',
                '--disable-accelerated-2d-canvas',
            ]
        if env_channel.lower()=='chromium':
            self.browser_channel='chromium'
            return self._playwright.chromium.launch(**launch_kwargs)
        channels=[env_channel] if env_channel else ['msedge']
        last_exc=None
        for ch in channels:
            try:
                browser=self._playwright.chromium.launch(channel=ch,**launch_kwargs)
                self.browser_channel=ch
                return browser
            except Exception as exc:
                last_exc=exc
        try:
            browser=self._playwright.chromium.launch(**launch_kwargs)
            self.browser_channel='chromium'
            return browser
        except Exception as exc:
            if last_exc is not None:
                raise RuntimeError(
                    'ไม่พบ Microsoft Edge หรือ Playwright Chromium สำหรับส่งออก PSD ผ่าน Photopea '
                    '(กรุณาติดตั้ง Microsoft Edge หรือรัน: .venv\\Scripts\\python.exe -m playwright install chromium)'
                ) from exc
            raise

    def start(self):
        if self._worker is not None and not self._worker.is_current():
            if self._worker.is_alive():
                self._worker.call(self._start_direct)
                return self
            self._worker = None
        if self._page is not None:
            return self
        if _has_running_asyncio_loop():
            worker = _SessionWorkerThread(
                name='photopea-tall-session-worker' if self.disable_webgl else 'photopea-session-worker'
            )
            self._worker = worker
            try:
                worker.call(self._start_direct)
            except BaseException:
                self.close()
                raise
            return self
        return self._start_direct()

    def _start_direct(self):
        if self._page is not None:
            return self
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise RuntimeError(
                'ยังไม่ได้ติดตั้ง playwright ใน .venv กรุณารัน: '
                '.venv\\Scripts\\python.exe -m pip install playwright && '
                '.venv\\Scripts\\python.exe -m playwright install chromium'
            ) from exc
        self._owner_thread_id=threading.get_ident()
        self._pw_cm=sync_playwright()
        try:
            self._playwright=self._pw_cm.start()
            self._driver_proc=_extract_driver_proc(self._pw_cm,self._playwright)
            with _SESSIONS_LOCK:
                _ACTIVE_SESSIONS.add(self)
            self._browser=self._launch_browser()
            self._context=self._browser.new_context(viewport={'width':1280,'height':800})
            self._page=self._context.new_page()
            self._page.on('console',self._on_console)
            self._page.on('pageerror',self._on_pageerror)
            self._server = _create_transfer_server()
            self._host = f'http://127.0.0.1:{self._server.server_port}'+self._server.prefix
            self._server_thread = threading.Thread(target=self._server.serve_forever,args=(.05,),daemon=True)
            self._server_thread.start()
            self._page.goto(self._host,wait_until='domcontentloaded')
            self._page.evaluate('([u, t]) => window.__ppInit(u, t)',
                                [self.url+'#%7B%7D', self.timeout_ms])
        except BaseException:
            self._close_direct()
            raise
        return self

    def __enter__(self):
        try:
            self.start()
        except Exception as exc:
            if not self._lost_session(exc):
                raise
            self.close()
            self.start()
        return self

    def __exit__(self,exc_type,exc,tb):
        self.close()
        return False

    def close(self):
        worker = self._worker
        if worker is not None and not worker.is_current():
            self._worker = None
            try:
                if worker.is_alive() and not worker._busy:
                    try:
                        worker.call(self._close_direct, timeout=5.0)
                    except Exception:
                        pass
            finally:
                self._close_direct()
                worker.stop(timeout=3.0)
            return
        self._close_direct()

    def _close_direct(self):
        with self._close_lock:
            with _SESSIONS_LOCK:
                _ACTIVE_SESSIONS.discard(self)
            on_owner=(self._owner_thread_id is None or threading.get_ident()==self._owner_thread_id)
            proc=self._driver_proc or _extract_driver_proc(self._pw_cm,self._playwright)
            if on_owner:
                for obj,method in ((self._page,'close'),(self._context,'close'),(self._browser,'close'),(self._playwright,'stop')):
                    if obj is not None:
                        try:getattr(obj,method)()
                        except Exception:pass
            self._page=self._context=self._browser=self._playwright=self._pw_cm=None
            self._owner_thread_id=None
            if proc is not None and _proc_is_alive(proc):
                _terminate_process_tree(proc)
            self._driver_proc=None
            if self._server is not None:
                srv=self._server
                srv_thread=self._server_thread
                self._server=self._server_thread=None
                try:
                    if srv_thread and srv_thread.is_alive():
                        srv.shutdown()
                        srv_thread.join(timeout=2.0)
                except Exception:
                    pass
                try:
                    srv.server_close()
                except Exception:
                    pass
            self.loaded_fonts.clear()
            self._font_alerts = 0
            self._page_errors.clear()

    def _on_console(self,msg):
        txt=msg.text or ''
        if 'Alert: Font ' in txt and ' loaded.' in txt:
            self._font_alerts+=1

    def _on_pageerror(self,err):
        msg=str(err)[:2000]
        self._page_errors.append(msg)
        if self._page is not None:
            try:
                self._page.evaluate('r => window.__ppAbort(r)', f'Photopea page error: {msg}')
            except Exception:
                pass

    def _send_asset(self,key,path,content_type):
        asset_path=Path(path)
        total_size=asset_path.stat().st_size
        route=self._server.prefix+'asset/'+key
        self._server.assets[route]=(asset_path,content_type)
        try:
            return self._page.evaluate(
                '([u, sz, ch, t]) => window.__ppSendAsset(u, sz, ch, t)',
                [self._host+'asset/'+key, total_size, self.chunk_bytes, self.timeout_ms],
            )
        finally:
            self._server.assets.pop(route,None)

    def _run_script(self,script):
        self._page_errors.clear()
        res=self._page.evaluate(
            '([s, u, ch, t]) => window.__ppRunScript(s, u, ch, t)',
            [script, self._host+'result', self.chunk_bytes, self.timeout_ms],
        )
        if self._page_errors:
            raise RuntimeError('Photopea error: '+'; '.join(self._page_errors))
        return res

    def ensure_font_file(self, path, postscript=''):
        """Load a specific local TTF/OTF font file (e.g. symbol fallback font) into Photopea once per session."""
        if self._worker is not None and not self._worker.is_current() and self._worker.is_alive():
            return self._worker.call(self.ensure_font_file, path, postscript)
        p = Path(path)
        if not p.is_file():
            return postscript
        norm_path = str(p.resolve())
        if norm_path in self.loaded_fonts:
            return postscript
        before_alerts = self._font_alerts
        ext = p.suffix.lower()
        if ext not in ('.ttf', '.otf'):
            ext = '.ttf'
        self._send_asset(f'font_{len(self.loaded_fonts)}{ext}', norm_path, 'application/octet-stream')
        for _ in range(75):
            if self._font_alerts > before_alerts:
                break
            self._page.wait_for_timeout(40)
        self.loaded_fonts.add(norm_path)
        return postscript

    def ensure_font(self,choice):
        """Load a local TTF/OTF font into Photopea once per session. Returns (postscript, warning)."""
        if self._worker is not None and not self._worker.is_current() and self._worker.is_alive():
            return self._worker.call(self.ensure_font, choice)
        try:
            if self.fonts_dir and self._custom_fonts is None:
                self._custom_fonts = [_read_font_entry(p) for p in self.fonts_dir.iterdir()
                                      if p.suffix.lower() in {'.ttf','.otf'}] if self.fonts_dir.is_dir() else []
            entry = _match_entry(choice or FONT_NAME, self._custom_fonts) if self._custom_fonts else None
            if entry:
                path, ps = str(Path(entry['path']).resolve()), entry['ps']
            else:
                info = resolve_font(choice or FONT_NAME)
                path, ps = str(Path(info.path).resolve()), info.postscript
        except Exception as exc:
            if choice and choice!=FONT_NAME:
                fallback=resolve_font(FONT_NAME)
                ps,_=self.ensure_font(FONT_NAME)
                return ps,f'ไม่พบฟอนต์ {choice} ในเครื่อง (ใช้ {fallback.choice} แทน): {exc}'
            raise
        if path in self.loaded_fonts:
            return ps,None
        before_alerts=self._font_alerts
        ext=Path(path).suffix.lower()
        if ext not in ('.ttf','.otf'):
            ext='.ttf'
        self._send_asset(f'font_{len(self.loaded_fonts)}{ext}',path,'application/octet-stream')
        # Photopea parses loaded fonts asynchronously right after sending 'done'.
        for _ in range(75):
            if self._font_alerts>before_alerts:
                break
            self._page.wait_for_timeout(40)
        self.loaded_fonts.add(path)
        return ps,None

    def _close_all_documents(self):
        if self._page is None:
            return
        try:
            self._run_script('while (app.documents.length) { app.documents[0].close(SaveOptions.DONOTSAVECHANGES); }')
        except Exception:
            self.close()

    @staticmethod
    def _lost_session(exc):
        message = str(exc).lower()
        return any(s in message for s in (
            'timed out', 'timeout', 'did not finish loading', 'crash',
            'has been closed', 'target closed', 'execution context was destroyed',
        ))

    def _assemble_chunks_into_layer(self, chunks, offset_left, offset_top, layer_name, flatten_as_background=False, cancel=None):
        """Send <=10,000px chunks one-by-one into documents[0], align, and merge into ONE single layer."""
        for idx, ch in enumerate(chunks):
            if cancel is not None and cancel.is_set():
                raise InterruptedError('หยุดส่งออกแล้ว')
            self._send_asset(f'chunk_{layer_name}_{idx}.png', ch['path'], 'image/png')
            left = int(offset_left) + int(ch['left'])
            top = int(offset_top) + int(ch['top'])
            place_js = (
                '(function(){'
                'var out={ok:false};'
                'try{'
                'if(app.documents.length<2)throw new Error("Chunk document missing in Photopea");'
                'var mainDoc=app.documents[0];'
                'var cDoc=app.documents[app.documents.length-1];'
                'app.activeDocument=cDoc;'
                'cDoc.activeLayer.duplicate(mainDoc,ElementPlacement.PLACEATBEGINNING);'
                'cDoc.close(SaveOptions.DONOTSAVECHANGES);'
                'app.activeDocument=mainDoc;'
                'var lyr=mainDoc.layers[0];'
                'var b=lyr.bounds;'
                'if(b[2].value>b[0].value && b[3].value>b[1].value){'
                f'lyr.translate({left}-b[0].value,{top}-b[1].value);'
                '}'
                'out.ok=true;'
                '}catch(e){out.error=String(e);}'
                'app.echoToOE("CHUNK:"+JSON.stringify(out));'
                '})();'
            )
            res = self._run_script(place_js)
            echo = next((e[6:] for e in res.get('echoes', []) if e.startswith('CHUNK:')), None)
            if not echo:
                raise RuntimeError('Photopea ไม่ตอบกลับขณะประกอบภาพหน้ายาว')
            parsed = json.loads(echo)
            if not parsed.get('ok'):
                raise RuntimeError('Photopea ประกอบภาพหน้ายาวไม่สำเร็จ: ' + str(parsed.get('error', '')))

        n_chunks = len(chunks)
        lname_js = json.dumps(str(layer_name), ensure_ascii=True)
        if flatten_as_background:
            merge_js = (
                '(function(){'
                'var out={ok:false};'
                'try{'
                'var mainDoc=app.documents[0];'
                'app.activeDocument=mainDoc;'
                'mainDoc.flatten();'
                f'mainDoc.activeLayer.name={lname_js};'
                'out.ok=true;'
                '}catch(e){out.error=String(e);}'
                'app.echoToOE("MERGE:"+JSON.stringify(out));'
                '})();'
            )
        else:
            merge_js = (
                '(function(){'
                'var out={ok:false};'
                'try{'
                'var mainDoc=app.documents[0];'
                'app.activeDocument=mainDoc;'
                f'for(var m=1;m<{n_chunks};m++){{mainDoc.layers[0].merge();}}'
                f'mainDoc.layers[0].name={lname_js};'
                'out.ok=true;'
                '}catch(e){out.error=String(e);}'
                'app.echoToOE("MERGE:"+JSON.stringify(out));'
                '})();'
            )
        mres = self._run_script(merge_js)
        mecho = next((e[6:] for e in mres.get('echoes', []) if e.startswith('MERGE:')), None)
        if not mecho:
            raise RuntimeError('Photopea ไม่ตอบกลับขณะรวมเลเยอร์หน้ายาว')
        mparsed = json.loads(mecho)
        if not mparsed.get('ok'):
            raise RuntimeError('Photopea รวมเลเยอร์หน้ายาวไม่สำเร็จ: ' + str(mparsed.get('error', '')))

    def export_job(self,job,cancel=None):
        """Execute a prepared job inside Photopea, writing the binary PSD to `job['output']`."""
        doc_w, doc_h = _job_doc_dimensions(job)
        is_tall = max(doc_w, doc_h) > TALL_IMAGE_THRESHOLD
        if is_tall and not self.disable_webgl:
            # Isolate tall >16,000px pages in a dedicated software-2D Photopea session on a
            # brand-new clean worker thread (no asyncio event loop from an outer Playwright
            # Sync API session or FastAPI/uvicorn) so normal pages keep GPU acceleration
            # while tall pages bypass WebGL's 16,384px texture cap.
            tall_timeout = max(self.timeout_ms, TALL_TIMEOUT_MS)
            return _run_isolated_photopea_job(
                job,
                cancel=cancel,
                url=self.url,
                headless=self.headless,
                timeout_ms=tall_timeout,
                fonts_dir=self.fonts_dir,
                disable_webgl=True,
            )

        if self._worker is not None and not self._worker.is_current() and self._worker.is_alive():
            return self._worker.call(self._export_job_direct, job, cancel, is_tall, (doc_w, doc_h))

        if self._page is None and _has_running_asyncio_loop():
            self.start()
            if self._worker is not None and not self._worker.is_current():
                return self._worker.call(self._export_job_direct, job, cancel, is_tall, (doc_w, doc_h))

        return self._export_job_direct(job, cancel, is_tall, (doc_w, doc_h))

    def _export_job_direct(self, job, cancel, is_tall, doc_size):
        doc_w, doc_h = doc_size
        prev_timeout = self.timeout_ms
        if is_tall and self.timeout_ms < TALL_TIMEOUT_MS:
            self.timeout_ms = TALL_TIMEOUT_MS
        try:
            for attempt in range(2):
                try:
                    return self._export_once(job,cancel,is_tall=is_tall,doc_size=(doc_w, doc_h))
                except Exception as exc:
                    if isinstance(exc, InterruptedError) or (cancel and cancel.is_set()):
                        raise
                    if attempt or not self._lost_session(exc):
                        raise
                    self.close()
        finally:
            self.timeout_ms = prev_timeout

    def _export_once(self,job,cancel,is_tall=False,doc_size=(0, 0)):
        if cancel is not None and cancel.is_set():
            raise InterruptedError('หยุดส่งออกแล้ว')
        self.start()
        warnings=[]
        payload={
            'font':FONT_POSTSCRIPT,
            'source_psd':bool(job.get('source_psd')),
            'psd_crop_rect':job.get('psd_crop_rect') or None,
            'inpaint_layer_name':str(job.get('inpaint_layer_name') or ''),
            'has_inpaint_replace':bool(job.get('inpaint_replace_path')),
            'inpaint_premerged_name':'',
            'preassembled':False,
            'preassembled_clean_layers':0,
            'patches':[{'name':p['name'],'left':p.get('left',0),'top':p.get('top',0)} for p in job.get('patches',[])],
            'overlays':[
                {
                    'name':ov['name'],
                    'left':int(ov.get('left',0)),
                    'top':int(ov.get('top',0)),
                    'opacity':int(ov.get('opacity',100)),
                    'premerged_name':'',
                }
                for ov in job.get('overlays',[])
            ],
            'texts':[],
        }
        if job.get('texts'):
            from windows_text import compute_font_fallback_spans
            for item in job['texts']:
                if cancel is not None and cancel.is_set():
                    raise InterruptedError('หยุดส่งออกแล้ว')
                if not str(item.get('text') or '').strip():
                    continue
                choice=item.get('font_choice') or item.get('font') or FONT_NAME
                ps_name,warn=self.ensure_font(choice)
                if warn and warn not in warnings:
                    warnings.append(warn)
                entry=dict(item)
                entry['font']=ps_name
                raw_cspans = list(entry.get('color_spans') or [])
                inline_font_ranges = []
                if raw_cspans:
                    enriched_cspans = []
                    for csp in raw_cspans:
                        if not isinstance(csp, dict):
                            continue
                        sp_copy = dict(csp)
                        sp_font = str(sp_copy.get('font') or '').strip()
                        if sp_font:
                            sp_path = str(sp_copy.get('font_path') or '').strip()
                            sp_ps = str(sp_copy.get('font_ps') or '').strip()
                            sp_cmap = None
                            try:
                                custom_ent = _match_entry(sp_font, self._custom_fonts) if self._custom_fonts else None
                                if custom_ent:
                                    sp_path = str(Path(custom_ent['path']).resolve())
                                    sp_ps = custom_ent['ps']
                                else:
                                    sp_info = resolve_font(sp_font)
                                    sp_path = str(Path(sp_info.path).resolve())
                                    sp_ps = sp_info.postscript
                                    sp_cmap = sp_info.cmap
                            except Exception as sp_exc:
                                if not sp_path:
                                    w_msg = f'ไม่พบฟอนต์เฉพาะคำ {sp_font} ในเครื่อง (ใช้ฟอนต์หลักแทน): {sp_exc}'
                                    if w_msg not in warnings:
                                        warnings.append(w_msg)
                                    sp_ps = ps_name
                            if sp_path and Path(sp_path).is_file():
                                self.ensure_font_file(sp_path, sp_ps)
                                inline_font_ranges.append({
                                    'start': int(sp_copy.get('start', 0)),
                                    'end': int(sp_copy.get('end', 0)),
                                    'path': sp_path,
                                    'postscript': sp_ps or ps_name,
                                    'cmap': sp_cmap,
                                })
                            if sp_ps:
                                sp_copy['font_ps'] = sp_ps
                        sp_copy.pop('font_path', None)
                        enriched_cspans.append(sp_copy)
                    entry['color_spans'] = enriched_cspans
                fb_spans = list(entry.get('font_spans') or [])
                if not fb_spans:
                    try:
                        f_info = resolve_font(choice)
                        fb_spans = compute_font_fallback_spans(
                            str(entry.get('text') or ''),
                            primary_path=f_info.path,
                            primary_postscript=ps_name,
                            primary_cmap=f_info.cmap,
                            inline_font_ranges=inline_font_ranges or None,
                        )
                    except Exception:
                        fb_spans = []
                if fb_spans:
                    cleaned_fb = []
                    for sp in fb_spans:
                        fb_path = str(sp.get('font_path') or '').strip()
                        fb_ps = str(sp.get('font') or '').strip()
                        if fb_path and Path(fb_path).is_file():
                            self.ensure_font_file(fb_path, fb_ps)
                        cleaned_fb.append({'start': int(sp['start']), 'end': int(sp['end']), 'font': fb_ps})
                    entry['font_spans'] = cleaned_fb
                payload['texts'].append(entry)

        self._server.output=Path(job['output'])
        chunk_root = Path(job['output']).parent / '_tall_chunks'
        try:
            if job.get('source_psd'):
                self._send_asset('source.psd',job['source_psd'],'application/octet-stream')
                crop_rect = job.get('psd_crop_rect')
                if isinstance(crop_rect, (list, tuple)) and len(crop_rect) == 4:
                    cx1, cy1, cx2, cy2 = [int(round(float(v))) for v in crop_rect]
                    if cx2 > cx1 and cy2 > cy1 and (cx2 - cx1) <= 30000 and (cy2 - cy1) <= 30000:
                        crop_js = (
                            '(function(){'
                            'var out={ok:false};'
                            'try{'
                            'if(app.documents.length<1)throw new Error("Source PSD document missing in Photopea");'
                            'var d=app.documents[0];'
                            'app.activeDocument=d;'
                            'var dw=Number(d.width && d.width.value!==undefined ? d.width.value : d.width);'
                            'var dh=Number(d.height && d.height.value!==undefined ? d.height.value : d.height);'
                            f'var x1={cx1},y1={cy1},x2={cx2},y2={cy2};'
                            'var tw=Math.max(1,x2-x1),th=Math.max(1,y2-y1);'
                            'if(x1!==0||y1!==0||x2!==dw||y2!==dh){'
                            'd.crop([x1,y1,x2,y2]);'
                            'var aw=Number(d.width && d.width.value!==undefined ? d.width.value : d.width);'
                            'var ah=Number(d.height && d.height.value!==undefined ? d.height.value : d.height);'
                            'if(aw!==tw||ah!==th){'
                            'd.resizeCanvas(tw,th,AnchorPosition.TOPLEFT);'
                            '}'
                            '}'
                            'out.w=Number(d.width && d.width.value!==undefined ? d.width.value : d.width);'
                            'out.h=Number(d.height && d.height.value!==undefined ? d.height.value : d.height);'
                            'out.ok=true;'
                            '}catch(e){out.error=String(e);}'
                            'app.echoToOE("CROP:"+JSON.stringify(out));'
                            '})();'
                        )
                        cres = self._run_script(crop_js)
                        cecho = next((e[5:] for e in cres.get('echoes', []) if e.startswith('CROP:')), None)
                        if not cecho:
                            raise RuntimeError('Photopea ไม่ตอบกลับขณะ Crop เอกสาร PSD')
                        cparsed = json.loads(cecho)
                        if not cparsed.get('ok'):
                            raise RuntimeError('Photopea Crop เอกสาร PSD ไม่สำเร็จ: ' + str(cparsed.get('error', '')))
                if job.get('inpaint_replace_path'):
                    if cancel is not None and cancel.is_set():
                        raise InterruptedError('หยุดส่งออกแล้ว')
                    if is_tall:
                        sliced = _slice_image_chunks(job['inpaint_replace_path'], chunk_root, 'inpaint')
                        merged_name = '__MANHWA_INPAINT_MERGED__'
                        self._assemble_chunks_into_layer(
                            sliced['chunks'], 0, 0, merged_name, flatten_as_background=False, cancel=cancel
                        )
                        payload['inpaint_premerged_name'] = merged_name
                    else:
                        self._send_asset('inpaint_updated.png',job['inpaint_replace_path'],'image/png')
            elif is_tall:
                # Assemble a single full-size PSD document (up to 30,000 px) by opening chunk[0] (<=10,000 px),
                # expanding canvas via resizeCanvas(TOPLEFT), placing remaining chunks, and merging into
                # single clean layers inside Photopea — never splitting into 2 PSDs.
                bg_info = _slice_image_chunks(job['background'], chunk_root, 'bg')
                dw = int(doc_size[0] or bg_info['width'])
                dh = int(doc_size[1] or bg_info['height'])
                bg_chunks = bg_info['chunks']
                self._send_asset('bg_chunk_0.png', bg_chunks[0]['path'], 'image/png')
                expand_js = (
                    '(function(){'
                    'var out={ok:false};'
                    'try{'
                    'if(app.documents.length<1)throw new Error("Base chunk document missing in Photopea");'
                    'var d=app.documents[0];'
                    'app.activeDocument=d;'
                    f'd.resizeCanvas({dw},{dh},AnchorPosition.TOPLEFT);'
                    'd.activeLayer.name="Background";'
                    'out.w=Number(d.width);out.h=Number(d.height);out.ok=true;'
                    '}catch(e){out.error=String(e);}'
                    'app.echoToOE("NEWDOC:"+JSON.stringify(out));'
                    '})();'
                )
                cres = self._run_script(expand_js)
                cecho = next((e[7:] for e in cres.get('echoes', []) if e.startswith('NEWDOC:')), None)
                if not cecho or not json.loads(cecho).get('ok'):
                    raise RuntimeError(f'Photopea สร้างเอกสารขนาด {dw}×{dh} px ไม่สำเร็จ: ' + str(cecho or ''))
                if len(bg_chunks) > 1:
                    self._assemble_chunks_into_layer(
                        bg_chunks[1:], 0, 0, 'Background', flatten_as_background=True, cancel=cancel
                    )
                clean_count = 0
                for idx, patch in enumerate(job.get('patches', [])):
                    if cancel is not None and cancel.is_set():
                        raise InterruptedError('หยุดส่งออกแล้ว')
                    p_info = _slice_image_chunks(patch['path'], chunk_root, f'patch_{idx}')
                    self._assemble_chunks_into_layer(
                        p_info['chunks'],
                        patch.get('left', 0),
                        patch.get('top', 0),
                        patch['name'],
                        flatten_as_background=False,
                        cancel=cancel,
                    )
                    clean_count += 1
                payload['preassembled'] = True
                payload['preassembled_clean_layers'] = clean_count
            else:
                self._send_asset('background.png',job['background'],'image/png')
                for idx,patch in enumerate(job.get('patches',[])):
                    if cancel is not None and cancel.is_set():
                        raise InterruptedError('หยุดส่งออกแล้ว')
                    self._send_asset(f'patch_{idx}.png',patch['path'],'image/png')

            for oi, ov in enumerate(job.get('overlays', [])):
                if cancel is not None and cancel.is_set():
                    raise InterruptedError('หยุดส่งออกแล้ว')
                if is_tall and max(int(ov.get('width', 0)), int(ov.get('height', 0))) > TALL_CHUNK_MAX_PX:
                    ov_info = _slice_image_chunks(ov['path'], chunk_root, f'ov_{oi}')
                    merged_ov_name = f'__MANHWA_OV_MERGED_{oi}__'
                    self._assemble_chunks_into_layer(
                        ov_info['chunks'],
                        ov.get('left', 0),
                        ov.get('top', 0),
                        merged_ov_name,
                        flatten_as_background=False,
                        cancel=cancel,
                    )
                    payload['overlays'][oi]['premerged_name'] = merged_ov_name
                else:
                    self._send_asset(f'overlay_{oi}.png', ov['path'], 'image/png')

            res1=self._run_script(_photopea_build_pass1_script(payload))
            pass1_echo=next((e[6:] for e in res1.get('echoes',[]) if e.startswith('PASS1:')),None)
            if not pass1_echo:
                raise RuntimeError('Photopea ไม่ตอบกลับหลังสร้างเลเยอร์')
            pass1=json.loads(pass1_echo)
            if not pass1.get('ok'):
                raise RuntimeError('Photopea สร้างเลเยอร์ไม่สำเร็จ: '+str(pass1.get('error','')))

            if payload['texts']:
                # Wait until Photopea's Thai HarfBuzz shaper finishes rasterizing bounds for every text layer.
                check_script=(
                    '(function(){'
                    'var g=app.activeDocument.layerSets.getByName("TEXT - Thai");'
                    'var ok=1;'
                    'for(var i=0;i<g.artLayers.length;i++){'
                    'var b=g.artLayers[i].bounds;'
                    'if(!((b[2].value-b[0].value)>0 && (b[3].value-b[1].value)>0)){ok=0;break;}'
                    '}'
                    'app.echoToOE("B:"+ok);'
                    '})();'
                )
                for _ in range(100):
                    if cancel is not None and cancel.is_set():
                        raise InterruptedError('หยุดส่งออกแล้ว')
                    rc=self._run_script(check_script)
                    echo=next((e[2:] for e in rc.get('echoes',[]) if e.startswith('B:')),'')
                    if echo=='1':
                        break
                    self._page.wait_for_timeout(100)

            res2=self._run_script(_photopea_build_pass2_script(payload))
            rep_echo=next((e[7:] for e in res2.get('echoes',[]) if e.startswith('REPORT:')),None)
            if not rep_echo:
                raise RuntimeError('Photopea ไม่ส่งรายงานผลกลับมา')
            report=json.loads(rep_echo)
            if not report.get('ok'):
                raise RuntimeError(report.get('error','Photopea ส่งออก PSD ไม่สำเร็จ'))
            if warnings:
                report.setdefault('warnings',[]).extend(warnings)
            if res2.get('uploaded') != 1:
                raise RuntimeError('Photopea ไม่ส่งข้อมูลไฟล์ PSD กลับมา')
        except BaseException:
            part_path = Path(job['output']).with_name(Path(job['output']).name + '.part')
            part_path.unlink(missing_ok=True)
            self.close()
            raise
        self._server.output=None
        self._close_all_documents()
        return report


def export_psd_photopea(image, page, destination, include_text=True, cancel=None,
                        fonts_dir=None, timeout_ms=120_000, session=None):
    """Standalone entry point, optionally sharing a session with other pages."""
    from contextlib import nullcontext
    from photoshop_export import export_psd
    is_tall = bool(image is not None and max(image.size) > TALL_IMAGE_THRESHOLD)
    eff_timeout = max(int(timeout_ms), TALL_TIMEOUT_MS) if is_tall else int(timeout_ms)
    manager = nullcontext(session) if session is not None else PhotopeaSession(
        fonts_dir=fonts_dir, timeout_ms=eff_timeout, disable_webgl=is_tall)
    with manager as active:
        report = export_psd(image,page,destination,include_text,cancel,backend='photopea',session=active)
        return dict(report, output=str(destination), text_layers=len(report['text_layers']),
                    loaded_fonts=sorted(Path(p).name for p in active.loaded_fonts))
