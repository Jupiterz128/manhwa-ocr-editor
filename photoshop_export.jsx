/* Native editable PSD writer. Run only through photoshop_export.py with a generated job. */
(function () {
    function encode(v) {
        if (v === null) return 'null';
        if (typeof v === 'string') return '"' + v.replace(/[\\"\u0000-\u001f]/g, function(c) {
            var n=c.charCodeAt(0).toString(16);return '\\u'+('0000'+n).slice(-4);
        }) + '"';
        if (typeof v === 'number' || typeof v === 'boolean') return String(v);
        var a=[], k;
        if (v instanceof Array) {for(k=0;k<v.length;k++) a.push(encode(v[k]));return '['+a.join(',')+']';}
        for(k in v) if(v.hasOwnProperty(k)) a.push(encode(k)+':'+encode(v[k]));
        return '{'+a.join(',')+'}';
    }
    function cancelled() {if (new File(job.cancel_file).exists) throw new Error('CANCELLED');}
    function bounds(layer) {var b=layer.bounds;return [b[0].as('px'),b[1].as('px'),b[2].as('px'),b[3].as('px')];}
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
                    try { lyr.allLocked = false; } catch (e0) {}
                    try { lyr.remove(); } catch (e1) {}
                }
            } else if (lyr.kind === LayerKind.TEXT && isVis) {
                try { lyr.allLocked = false; } catch (e2) {}
                lyr.remove();
                removedAny = true;
            }
        }
        return removedAny;
    }
    var previous=null, document=null, opened=null;
    var oldDialogs=app.displayDialogs, oldUnits=app.preferences.rulerUnits, oldType=app.preferences.typeUnits;
    var report={ok:false,photoshop:app.version,text_layers:[],clean_layers:0,overlay_layers:0};
    try {
        if(app.documents.length) previous=app.activeDocument;
        app.displayDialogs=DialogModes.NO;
        app.preferences.rulerUnits=Units.PIXELS;app.preferences.typeUnits=TypeUnits.POINTS;
        cancelled();
        if(job.texts.length) {
            var fontFound=false;
            for(var f=0;f<app.fonts.length;f++) if(app.fonts[f].postScriptName===job.font) {fontFound=true;break;}
            if(!fontFound) throw new Error('Photoshop cannot find '+job.font+'. Restart Photoshop after installing the font.');
        }
        var isRoundTrip = Boolean(job.source_psd);
        var inpaintAnchor = null;
        var overlayLayers = [];
        if (isRoundTrip) {
            document = app.open(new File(job.source_psd));
            app.activeDocument = document;
            if (job.psd_crop_rect && job.psd_crop_rect.length === 4) {
                var cr = job.psd_crop_rect;
                var dw = document.width.as('px');
                var dh = document.height.as('px');
                var cx1 = Math.round(Number(cr[0]) || 0);
                var cy1 = Math.round(Number(cr[1]) || 0);
                var cx2 = Math.round(Number(cr[2]) || dw);
                var cy2 = Math.round(Number(cr[3]) || dh);
                var tw = Math.max(1, cx2 - cx1);
                var th = Math.max(1, cy2 - cy1);
                if (cx1 >= 0 && cy1 >= 0 && cx2 <= dw && cy2 <= dh) {
                    var x1 = Math.max(0, Math.min(dw - 1, cx1));
                    var y1 = Math.max(0, Math.min(dh - 1, cy1));
                    var x2 = Math.max(x1 + 1, Math.min(dw, cx2));
                    var y2 = Math.max(y1 + 1, Math.min(dh, cy2));
                    if (x1 > 0 || y1 > 0 || x2 < dw || y2 < dh) {
                        document.crop([
                            new UnitValue(x1, 'px'),
                            new UnitValue(y1, 'px'),
                            new UnitValue(x2, 'px'),
                            new UnitValue(y2, 'px')
                        ]);
                    }
                } else if (cx2 <= 0 || cy2 <= 0 || cx1 >= dw || cy1 >= dh) {
                    document.resizeCanvas(new UnitValue(tw, 'px'), new UnitValue(th, 'px'), AnchorPosition.TOPLEFT);
                    (function shiftAllLayers(c) {
                        for (var si = 0; si < c.layers.length; si++) {
                            var sl = c.layers[si];
                            if (sl.typename === 'LayerSet') {
                                shiftAllLayers(sl);
                            } else {
                                try { if (sl.isBackgroundLayer) sl.isBackgroundLayer = false; } catch (e0) {}
                                try { sl.allLocked = false; sl.positionLocked = false; } catch (e1) {}
                                try { sl.translate(new UnitValue(-cx1, 'px'), new UnitValue(-cy1, 'px')); } catch (e2) {}
                            }
                        }
                    })(document);
                } else {
                    (function unlockBackgroundLayers(c) {
                        for (var ui = 0; ui < c.layers.length; ui++) {
                            var ul = c.layers[ui];
                            if (ul.typename === 'LayerSet') {
                                unlockBackgroundLayers(ul);
                            } else {
                                try { if (ul.isBackgroundLayer) ul.isBackgroundLayer = false; } catch (eBg) {}
                            }
                        }
                    })(document);
                    var curW = dw, curH = dh;
                    var trimW = (cx2 < curW) ? Math.max(1, cx2) : curW;
                    var trimH = (cy2 < curH) ? Math.max(1, cy2) : curH;
                    if (trimW !== curW || trimH !== curH) {
                        document.resizeCanvas(new UnitValue(trimW, 'px'), new UnitValue(trimH, 'px'), AnchorPosition.TOPLEFT);
                        curW = trimW; curH = trimH;
                    }
                    if (cx1 !== 0 || cy1 !== 0) {
                        var w2 = Math.max(1, curW - cx1);
                        var h2 = Math.max(1, curH - cy1);
                        document.resizeCanvas(new UnitValue(w2, 'px'), new UnitValue(h2, 'px'), AnchorPosition.BOTTOMRIGHT);
                        curW = w2; curH = h2;
                    }
                    if (curW !== tw || curH !== th) {
                        document.resizeCanvas(new UnitValue(tw, 'px'), new UnitValue(th, 'px'), AnchorPosition.TOPLEFT);
                    }
                }
            }
            removeVisibleTextLayers(document, true);
            var targetName = job.inpaint_layer_name || 'inpaint';
            var existingInpaints = [];
            collectInpaintLayers(document, targetName, existingInpaints);
            var primaryExisting = null;
            for (var ei = 0; ei < existingInpaints.length; ei++) {
                if (existingInpaints[ei].visible) { primaryExisting = existingInpaints[ei]; break; }
            }
            if (!primaryExisting && existingInpaints.length > 0) primaryExisting = existingInpaints[0];

            var origOp = primaryExisting ? primaryExisting.opacity : 100;
            var origBlend = primaryExisting ? primaryExisting.blendMode : BlendMode.NORMAL;

            if (job.inpaint_replace_path) {
                cancelled();
                opened = app.open(new File(job.inpaint_replace_path));
                var repl = opened.activeLayer.duplicate(document, ElementPlacement.PLACEATBEGINNING);
                opened.close(SaveOptions.DONOTSAVECHANGES); opened = null; app.activeDocument = document;
                var rb = bounds(repl);
                repl.translate(-rb[0], -rb[1]);
                for (var ri = existingInpaints.length - 1; ri >= 0; ri--) {
                    var stale = existingInpaints[ri];
                    if (stale === repl) continue;
                    try { if (stale.isBackgroundLayer) stale.isBackgroundLayer = false; } catch (eBg) {}
                    try { stale.allLocked = false; stale.pixelsLocked = false; stale.positionLocked = false; } catch (eLk) {}
                    try { stale.remove(); } catch (eRm) {}
                }
                removeEmptyInpaintGroups(document);
                try { repl.opacity = origOp; } catch (eOp) {}
                try { repl.blendMode = origBlend; } catch (eBm) {}
                repl.visible = true;
                repl.name = 'inpaint';
                inpaintAnchor = repl;
                report.clean_layers++;
            } else if (primaryExisting) {
                for (var di = existingInpaints.length - 1; di >= 0; di--) {
                    if (existingInpaints[di] !== primaryExisting) {
                        try { if (existingInpaints[di].isBackgroundLayer) existingInpaints[di].isBackgroundLayer = false; } catch (eBgD) {}
                        try { existingInpaints[di].allLocked = false; existingInpaints[di].pixelsLocked = false; existingInpaints[di].positionLocked = false; } catch (eLkD) {}
                        try { existingInpaints[di].remove(); } catch (eRmD) {}
                    }
                }
                removeEmptyInpaintGroups(document);
                try { primaryExisting.name = 'inpaint'; } catch (eRn) {}
                inpaintAnchor = primaryExisting;
            }
        } else {
            document=app.open(new File(job.background));
            document.resizeImage(undefined,undefined,72,ResampleMethod.NONE);
            document.flatten();document.activeLayer.name='Background';
            for(var i=0;i<job.patches.length;i++) {
                cancelled();var patch=job.patches[i];
                opened=app.open(new File(patch.path));
                var added=opened.activeLayer.duplicate(document,ElementPlacement.PLACEATBEGINNING);
                opened.close(SaveOptions.DONOTSAVECHANGES);opened=null;app.activeDocument=document;
                added.name=patch.name;
                var b=bounds(added);added.translate(patch.left-b[0],patch.top-b[1]);
                inpaintAnchor=added;
                report.clean_layers++;
            }
        }
        var overlays = job.overlays || [];
        for (var oi = 0; oi < overlays.length; oi++) {
            cancelled();
            var ov = overlays[oi];
            opened = app.open(new File(ov.path));
            var addedOv = opened.activeLayer.duplicate(document, ElementPlacement.PLACEATBEGINNING);
            opened.close(SaveOptions.DONOTSAVECHANGES); opened = null; app.activeDocument = document;
            addedOv.name = ov.name || ('Overlay ' + (oi + 1));
            var ob = bounds(addedOv);
            if (ob[2] > ob[0] && ob[3] > ob[1]) {
                addedOv.translate(ov.left - ob[0], ov.top - ob[1]);
            }
            if (ov.opacity !== undefined && ov.opacity !== null) {
                try { addedOv.opacity = Number(ov.opacity); } catch (eOvOp) {}
            }
            overlayLayers.push(addedOv);
            report.overlay_layers++;
        }
        var docRes = (document.resolution && document.resolution > 0) ? document.resolution : 72.0;
        var ptScale = 72.0 / docRes;
        report.resolution = docRes;
        var textGroup=null;
        if(job.texts.length) {textGroup=document.layerSets.add();textGroup.name='TEXT - Thai';}
        var black=new SolidColor();black.rgb.red=0;black.rgb.green=0;black.rgb.blue=0;
        for(var t=0;t<job.texts.length;t++) {
            cancelled();var data=job.texts[t], rect=data.box;
            var sizePx=Number(data.font_size) || 24;
            var sizePt=sizePx * ptScale;
            var targetCx=(data.center && data.center.length===2) ? Number(data.center[0]) : (rect[0]+rect[2])/2;
            var targetCy=(data.center && data.center.length===2) ? Number(data.center[1]) : (rect[1]+rect[3])/2;
            var layer=textGroup.artLayers.add();layer.name=data.name;layer.kind=LayerKind.TEXT;
            var item=layer.textItem;item.kind=TextType.POINTTEXT;
            item.contents=data.text.replace(/\n/g,'\r');item.font=job.font;
            var ink=new SolidColor();ink.rgb.red=data.color[0];ink.rgb.green=data.color[1];ink.rgb.blue=data.color[2];
            item.color=ink;item.justification=data.alignment === 'left' ? Justification.LEFT : data.alignment === 'right' ? Justification.RIGHT : Justification.CENTER;
            item.fauxBold=false;item.fauxItalic=false;
            item.horizontalScale=100;item.verticalScale=100;item.tracking=0;item.baselineShift=0;
            item.autoKerning=AutoKernType.METRICS;item.language=Language.ENGLISHUK;
            item.useAutoLeading=true;item.autoLeadingAmount=120;
            item.antiAliasMethod=AntiAlias.SHARP;
            item.position=[targetCx,rect[1]+sizePx];
            // Strictly preserve the exact font size (px -> pt using document.resolution) without auto-shrinking.
            var origSizePt=sizePt;
            var sizeScaleFactor=1.0;
            if(sizePt>1296.0) {
                sizeScaleFactor=sizePt/1296.0;
                sizePt=1296.0;
            }
            item.size=new UnitValue(sizePt,'pt');
            if((data.color_spans && data.color_spans.length) || (data.font_spans && data.font_spans.length)) {
                applyTextColorSpans(document,layer,data,false,sizePt,job.font);
            }
            if(sizeScaleFactor>1.0001) {
                layer.resize(sizeScaleFactor*100.0,sizeScaleFactor*100.0,AnchorPosition.MIDDLECENTER);
            }
            var b=bounds(layer);
            if(b[2]>b[0] && b[3]>b[1]) {
                layer.translate(targetCx-(b[0]+b[2])/2,targetCy-(b[1]+b[3])/2);
            }
            if(data.rotation && Math.abs(data.rotation)>=0.05) {
                layer.rotate(data.rotation,AnchorPosition.MIDDLECENTER);
                b=bounds(layer);
                if(b[2]>b[0] && b[3]>b[1]) {
                    layer.translate(targetCx-(b[0]+b[2])/2,targetCy-(b[1]+b[3])/2);
                }
            }
            b=bounds(layer);
            var hasFontSpans = Boolean(data.font_spans && data.font_spans.length);
            if(!hasFontSpans && data.color_spans && data.color_spans.length) {
                for(var csIdx = 0; csIdx < data.color_spans.length; csIdx++) {
                    if(data.color_spans[csIdx] && (data.color_spans[csIdx].font_ps || data.color_spans[csIdx].font)) {
                        hasFontSpans = true;
                        break;
                    }
                }
            }
            if((!hasFontSpans && item.font!==job.font) || !item.useAutoLeading) throw new Error('Text style was not preserved: '+data.name);
            if(item.tracking!==0 || item.autoKerning!==AutoKernType.METRICS || item.antiAliasMethod!==AntiAlias.SHARP ||
                item.horizontalScale!==100 || item.verticalScale!==100 || item.baselineShift.as('pt')!==0 || item.language!==Language.ENGLISHUK)
                throw new Error('Character settings were not preserved: '+data.name);
            applyTextFX(document,layer,data,false);
            var repEntry={id:data.id,name:layer.name,text:item.contents,font:item.font,
                font_size:sizePx,font_size_pt:origSizePt,resolution:docRes,auto_leading:item.useAutoLeading,color:item.color.rgb.hexValue,bounds:b,box:rect,rotation:data.rotation || 0,
                tracking:item.tracking,kerning:String(item.autoKerning),antialias:String(item.antiAliasMethod),
                horizontal_scale:item.horizontalScale,vertical_scale:item.verticalScale,baseline_shift:item.baselineShift.as('pt'),
                language:String(item.language),auto_leading_amount:item.autoLeadingAmount,
                smart_object:false,motion_blur:null};
            if(!data.defer_motion_blur) {
                var mbInfo=applyTextMotionBlurSmartFilter(document,layer,data,false);
                if(mbInfo) {
                    repEntry.smart_object=true;
                    repEntry.motion_blur=mbInfo;
                }
            }
            report.text_layers.push(repEntry);
        }
        // Strictly enforce bottom-to-top Layer Stack Z-order:
        // 1) Bottom: Original Image (preserving original visibility)
        // 2) Above Original Image: single merged 'inpaint' (or 'CLEAN') layer
        // 3) Above inpaint: image_overlays (in order)
        // 4) Topmost: 'TEXT - Thai' group
        var excludeOrig = overlayLayers.slice();
        if (inpaintAnchor) excludeOrig.push(inpaintAnchor);
        var origBaseLayer = findOriginalBaseLayer(document, excludeOrig);
        if (origBaseLayer && document.layers.length > 1 && document.layers[document.layers.length - 1] !== origBaseLayer) {
            try {
                if (!origBaseLayer.isBackgroundLayer) {
                    document.activeLayer = origBaseLayer;
                    origBaseLayer.move(document.layers[document.layers.length - 1], ElementPlacement.PLACEAFTER);
                }
            } catch (eMoveOrig) {}
        }
        if (inpaintAnchor) {
            if (origBaseLayer && origBaseLayer !== inpaintAnchor) {
                moveLayerAbove(document, inpaintAnchor, origBaseLayer);
            } else if (document.layers.length > 1 && document.layers[document.layers.length - 1] !== inpaintAnchor) {
                try {
                    document.activeLayer = inpaintAnchor;
                    inpaintAnchor.move(document.layers[document.layers.length - 1], ElementPlacement.PLACEAFTER);
                } catch (eMoveInpEnd) {}
            }
        }
        var stackAnchor = inpaintAnchor || origBaseLayer;
        for (var ok = 0; ok < overlayLayers.length; ok++) {
            var ovItem = overlayLayers[ok];
            if (!ovItem) continue;
            if (stackAnchor && stackAnchor !== ovItem) {
                moveLayerAbove(document, ovItem, stackAnchor);
            }
            stackAnchor = ovItem;
        }
        if (textGroup && document.layers.length > 0 && document.layers[0] !== textGroup) {
            try {
                document.activeLayer = textGroup;
                textGroup.move(document.layers[0], ElementPlacement.PLACEBEFORE);
            } catch (eMoveTxt) {}
        }
        cancelled();
        var options=new PhotoshopSaveOptions();options.layers=true;options.embedColorProfile=true;
        options.alphaChannels=true;
        document.saveAs(new File(job.output),options,true,Extension.LOWERCASE);
        report.ok=true;
    } catch(error) {
        report.error=String(error);report.line=error.line || 0;
    } finally {
        if(opened) {try {opened.close(SaveOptions.DONOTSAVECHANGES);} catch(ignored) {}}
        if(document) {try {document.close(SaveOptions.DONOTSAVECHANGES);} catch(ignored2) {}}
        app.preferences.rulerUnits=oldUnits;app.preferences.typeUnits=oldType;app.displayDialogs=oldDialogs;
        if(previous) {try {app.activeDocument=previous;} catch(ignored3) {}}
        var file=new File(job.report);file.encoding='UTF8';file.open('w');file.write(encode(report));file.close();
    }
})();
