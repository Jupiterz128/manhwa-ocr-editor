function applyTextFX(doc, layer, data, photopea) {
    var stroke = data.stroke, grad = data.gradient, overlay = data.color_overlay, glow = data.outer_glow;
    if (!(stroke && stroke.enabled) && !(grad && grad.enabled) && !(overlay && overlay.enabled) && !(glow && glow.enabled)) return;
    doc.activeLayer = layer;
    var c = function(key) { return photopea ? stringIDToTypeID(key.replace(/ +$/, "")) : charIDToTypeID(key); };
    function rgb(v) {
        var d = new ActionDescriptor();
        d.putDouble(c("Rd  "), v[0]); d.putDouble(c("Grn "), v[1]); d.putDouble(c("Bl  "), v[2]);
        return d;
    }
    function effect() {
        var d = new ActionDescriptor();
        d.putBoolean(c("enab"), true);
        d.putBoolean(stringIDToTypeID("present"), true);
        d.putBoolean(stringIDToTypeID("showInDialog"), true);
        d.putEnumerated(c("Md  "), c("BlnM"), c("Nrml"));
        d.putUnitDouble(c("Opct"), c("#Prc"), 100);
        return d;
    }
    function parseColorRgb(col, fallback) {
        if (col && typeof col === "object" && typeof col.length === "number" && col.length >= 3) {
            return [Number(col[0]) || 0, Number(col[1]) || 0, Number(col[2]) || 0];
        }
        if (typeof col === "string") {
            var hex = col.replace(/^#/, "");
            if (hex.length === 3) hex = hex.charAt(0)+hex.charAt(0)+hex.charAt(1)+hex.charAt(1)+hex.charAt(2)+hex.charAt(2);
            if (hex.length === 6) return [parseInt(hex.slice(0, 2), 16) || 0, parseInt(hex.slice(2, 4), 16) || 0, parseInt(hex.slice(4, 6), 16) || 0];
        }
        return fallback || [255, 255, 255];
    }
    var blendMap = { normal: "Nrml", multiply: "Mltp", screen: "Scrn", overlay: "Ovrl" };
    var fx = new ActionDescriptor();
    fx.putUnitDouble(c("Scl "), c("#Prc"), 100);
    if (stroke && stroke.enabled) {
        var posMap = { outside: "OutF", center: "CtrF", inside: "InsF" };
        var sPosKey = posMap[String(stroke.position || "outside").toLowerCase()] || "OutF";
        var sBlendKey = blendMap[String(stroke.blend_mode || "normal").toLowerCase()] || "Nrml";
        var sOpct = (typeof stroke.opacity === "number") ? Math.max(0, Math.min(100, stroke.opacity)) : 100;
        var sSize = (typeof stroke.size === "number") ? Math.max(1, Math.min(20, stroke.size)) : 3;
        var s = effect();
        s.putEnumerated(c("Md  "), c("BlnM"), c(sBlendKey));
        s.putUnitDouble(c("Opct"), c("#Prc"), sOpct);
        s.putEnumerated(c("Styl"), c("FStl"), c(sPosKey));
        s.putEnumerated(c("PntT"), c("FrFl"), c("SClr"));
        s.putUnitDouble(c("Sz  "), c("#Pxl"), sSize);
        s.putObject(c("Clr "), c("RGBC"), rgb(parseColorRgb(stroke.color, [255, 255, 255])));
        fx.putObject(c("FrFX"), c("FrFX"), s);
    }
    if (grad && grad.enabled) {
        var styleMap = { linear: "Lnr ", radial: "Rdl ", reflected: "Rflc" };
        var bKey = blendMap[String(grad.blend_mode || "normal").toLowerCase()] || "Nrml";
        var tKey = styleMap[String(grad.style || "linear").toLowerCase()] || "Lnr ";
        var opct = (typeof grad.opacity === "number") ? Math.max(0, Math.min(100, grad.opacity)) : 100;
        var scl = (typeof grad.scale === "number") ? Math.max(10, Math.min(150, grad.scale)) : 100;
        var psAngle = (typeof grad.angle === "number") ? grad.angle : (typeof grad.css_angle === "number" ? (90 - grad.css_angle) : 90);
        while (psAngle > 180) psAngle -= 360;
        while (psAngle < -180) psAngle += 360;

        var g = effect(), ramp = new ActionDescriptor(), colors = new ActionList(), alpha = new ActionList();
        g.putEnumerated(c("Md  "), c("BlnM"), c(bKey));
        g.putUnitDouble(c("Opct"), c("#Prc"), opct);
        ramp.putString(c("Nm  "), "Text gradient");
        ramp.putEnumerated(c("GrdF"), c("GrdF"), c("CstS"));
        ramp.putDouble(c("Intr"), 4096);

        var rawStops = (grad.stops && grad.stops.length >= 2) ? grad.stops : [
            { pos: 0, color: grad.start_color || [255, 255, 255] },
            { pos: 100, color: grad.end_color || [200, 200, 200] }
        ];
        var sortedStops = [];
        for (var si = 0; si < rawStops.length; si++) sortedStops.push(rawStops[si]);
        for (var a = 0; a < sortedStops.length; a++) {
            for (var b = a + 1; b < sortedStops.length; b++) {
                if ((Number(sortedStops[b].pos) || 0) < (Number(sortedStops[a].pos) || 0)) {
                    var tmpStop = sortedStops[a];
                    sortedStops[a] = sortedStops[b];
                    sortedStops[b] = tmpStop;
                }
            }
        }
        for (var i = 0; i < sortedStops.length; i++) {
            var st = sortedStops[i];
            var loc = Math.max(0, Math.min(4096, Math.round(((Number(st.pos) || 0) / 100) * 4096)));
            var stop = new ActionDescriptor();
            stop.putObject(c("Clr "), c("RGBC"), rgb(parseColorRgb(st.color, [255, 255, 255])));
            stop.putEnumerated(c("Type"), c("Clry"), c("UsrS"));
            stop.putInteger(c("Lctn"), loc);
            stop.putInteger(c("Mdpn"), 50);
            colors.putObject(c("Clrt"), stop);
        }
        for (var ti = 0; ti < 2; ti++) {
            var trans = new ActionDescriptor();
            trans.putUnitDouble(c("Opct"), c("#Prc"), 100);
            trans.putInteger(c("Lctn"), ti * 4096);
            trans.putInteger(c("Mdpn"), 50);
            alpha.putObject(c("TrnS"), trans);
        }
        ramp.putList(c("Clrs"), colors); ramp.putList(c("Trns"), alpha);
        g.putObject(c("Grad"), c("Grdn"), ramp);
        g.putUnitDouble(c("Angl"), c("#Ang"), psAngle);
        g.putEnumerated(c("Type"), c("GrdT"), c(tKey));
        var off = new ActionDescriptor();
        off.putUnitDouble(c("Hrzn"), c("#Prc"), 0);
        off.putUnitDouble(c("Vrtc"), c("#Prc"), 0);
        g.putObject(c("Ofst"), c("Pnt "), off);
        g.putBoolean(c("Rvrs"), Boolean(grad.reverse));
        g.putBoolean(c("Dthr"), false);
        g.putBoolean(c("Algn"), grad.align_with_layer !== false);
        g.putUnitDouble(c("Scl "), c("#Prc"), scl);
        fx.putObject(c("GrFl"), c("GrFl"), g);
    }
    if (overlay && overlay.enabled) {
        var coBlendKey = blendMap[String(overlay.blend_mode || "normal").toLowerCase()] || "Nrml";
        var coOpct = (typeof overlay.opacity === "number") ? Math.max(0, Math.min(100, overlay.opacity)) : 100;
        var co = effect();
        co.putEnumerated(c("Md  "), c("BlnM"), c(coBlendKey));
        co.putObject(c("Clr "), c("RGBC"), rgb(parseColorRgb(overlay.color, [239, 68, 68])));
        co.putUnitDouble(c("Opct"), c("#Prc"), coOpct);
        fx.putObject(c("SoFi"), c("SoFi"), co);
    }
    if (glow && glow.enabled) {
        var ogModeStr = String(glow.blend_mode || "screen").toLowerCase().replace(/[\s-]+/g, "_");
        var ogModeId = ogModeStr === "linear_dodge"
            ? stringIDToTypeID("linearDodge")
            : c(blendMap[ogModeStr] || "Scrn");
        var ogOpct = (typeof glow.opacity === "number") ? Math.max(0, Math.min(100, glow.opacity)) : 75;
        var ogSpread = (typeof glow.spread === "number") ? Math.max(0, Math.min(100, glow.spread)) : 10;
        var ogSize = (typeof glow.size === "number") ? Math.max(0, Math.min(250, glow.size)) : 12;
        var og = effect();
        og.putEnumerated(c("Md  "), c("BlnM"), ogModeId);
        og.putUnitDouble(c("Opct"), c("#Prc"), ogOpct);
        og.putObject(c("Clr "), c("RGBC"), rgb(parseColorRgb(glow.color, [255, 255, 255])));
        og.putEnumerated(c("GlwT"), c("BETE"), c("SfBL"));
        og.putUnitDouble(c("Ckmt"), c("#Prc"), ogSpread);
        og.putUnitDouble(c("blur"), c("#Pxl"), ogSize);
        og.putUnitDouble(c("Nose"), c("#Prc"), 0);
        og.putUnitDouble(c("ShdN"), c("#Prc"), 0);
        og.putUnitDouble(c("Inpr"), c("#Prc"), 50);
        og.putBoolean(c("AntA"), false);
        var ogTrns = new ActionDescriptor();
        ogTrns.putString(c("Nm  "), "Linear");
        var ogCrv = new ActionList();
        var ogP1 = new ActionDescriptor(); ogP1.putDouble(c("Hrzn"), 0); ogP1.putDouble(c("Vrtc"), 0); ogCrv.putObject(c("CrPt"), ogP1);
        var ogP2 = new ActionDescriptor(); ogP2.putDouble(c("Hrzn"), 255); ogP2.putDouble(c("Vrtc"), 255); ogCrv.putObject(c("CrPt"), ogP2);
        ogTrns.putList(c("Crv "), ogCrv);
        og.putObject(c("TrnS"), c("ShpC"), ogTrns);
        fx.putObject(c("OrGl"), c("OrGl"), og);
    }
    var ref = new ActionReference(), cmd = new ActionDescriptor();
    ref.putProperty(c("Prpr"), c("Lefx"));
    ref.putEnumerated(c("Lyr "), c("Ordn"), c("Trgt"));
    cmd.putReference(c("null"), ref); cmd.putObject(c("T   "), c("Lefx"), fx);
    executeAction(c("setd"), cmd, DialogModes.NO);
}

function applyTextColorSpans(doc, layer, data, photopea, sizeVal, fontPs) {
    var spans = (data && data.color_spans && data.color_spans.length) ? data.color_spans : [];
    var fontSpans = (data && data.font_spans && data.font_spans.length) ? data.font_spans : [];
    if (!spans.length && !fontSpans.length) return;
    var txt = String(data.text || "").split("\n").join("\r");
    var totalLen = txt.length;
    if (totalLen <= 0) return;

    function parseRgb(col, fallback) {
        if (col && typeof col === "object" && typeof col.length === "number" && col.length >= 3) {
            return [Number(col[0]) || 0, Number(col[1]) || 0, Number(col[2]) || 0];
        }
        if (typeof col === "string") {
            var hex = col.replace(/^#/, "");
            if (hex.length === 3) hex = hex.charAt(0)+hex.charAt(0)+hex.charAt(1)+hex.charAt(1)+hex.charAt(2)+hex.charAt(2);
            if (hex.length === 6) return [parseInt(hex.slice(0, 2), 16) || 0, parseInt(hex.slice(2, 4), 16) || 0, parseInt(hex.slice(4, 6), 16) || 0];
        }
        return fallback || [0, 0, 0];
    }

    var baseRgb = parseRgb(data.color, [0, 0, 0]);
    var baseFont = String(fontPs || layer.textItem.font);
    var hasPsAvail = false;
    var psAvail = {};
    if (!photopea && fontSpans.length) {
        try {
            for (var af = 0; af < app.fonts.length; af++) {
                psAvail[app.fonts[af].postScriptName] = true;
            }
            hasPsAvail = true;
        } catch (eAf) {
            hasPsAvail = false;
        }
    }
    function resolveSpanFont(reqFont) {
        var f = String(reqFont || "").replace(/^\s+|\s+$/g, "");
        if (!f) return baseFont;
        if (!hasPsAvail) return f;
        if (psAvail[f]) return f;
        if (psAvail["SegoeUISymbol"]) return "SegoeUISymbol";
        if (psAvail["ArialMT"]) return "ArialMT";
        return baseFont;
    }

    var cleanColors = [];
    for (var i = 0; i < spans.length; i++) {
        var sp = spans[i];
        if (!sp) continue;
        var st = Math.max(0, Math.min(totalLen, Math.round(Number(sp.start) || 0)));
        var en = Math.max(0, Math.min(totalLen, Math.round(Number(sp.end) || 0)));
        if (en > st) cleanColors.push({ start: st, end: en, rgb: parseRgb(sp.color, baseRgb) });
    }
    var cleanFonts = [];
    for (var fi = 0; fi < fontSpans.length; fi++) {
        var fsp = fontSpans[fi];
        if (!fsp) continue;
        var fst = Math.max(0, Math.min(totalLen, Math.round(Number(fsp.start) || 0)));
        var fen = Math.max(0, Math.min(totalLen, Math.round(Number(fsp.end) || 0)));
        var targetFont = resolveSpanFont(fsp.font);
        if (fen > fst && targetFont && targetFont !== baseFont) {
            cleanFonts.push({ start: fst, end: fen, font: targetFont });
        }
    }
    if (!cleanColors.length && !cleanFonts.length) return;

    var rawPts = [0, totalLen];
    for (var ci = 0; ci < cleanColors.length; ci++) {
        rawPts.push(cleanColors[ci].start);
        rawPts.push(cleanColors[ci].end);
    }
    for (var fpi = 0; fpi < cleanFonts.length; fpi++) {
        rawPts.push(cleanFonts[fpi].start);
        rawPts.push(cleanFonts[fpi].end);
    }
    for (var a = 0; a < rawPts.length; a++) {
        for (var b = a + 1; b < rawPts.length; b++) {
            if (rawPts[b] < rawPts[a]) {
                var tmp = rawPts[a]; rawPts[a] = rawPts[b]; rawPts[b] = tmp;
            }
        }
    }
    var pts = [];
    for (var rpi = 0; rpi < rawPts.length; rpi++) {
        if (!pts.length || rawPts[rpi] !== pts[pts.length - 1]) {
            pts.push(rawPts[rpi]);
        }
    }

    var runs = [];
    for (var pi = 0; pi < pts.length - 1; pi++) {
        var segStart = pts[pi];
        var segEnd = pts[pi + 1];
        if (segEnd <= segStart) continue;
        var segRgb = baseRgb;
        for (var k = 0; k < cleanColors.length; k++) {
            if (cleanColors[k].start <= segStart && cleanColors[k].end >= segEnd) {
                segRgb = cleanColors[k].rgb;
            }
        }
        var segFont = baseFont;
        for (var fk = 0; fk < cleanFonts.length; fk++) {
            if (cleanFonts[fk].start <= segStart && cleanFonts[fk].end >= segEnd) {
                segFont = cleanFonts[fk].font;
            }
        }
        if (runs.length) {
            var prevRun = runs[runs.length - 1];
            if (
                prevRun.to === segStart
                && prevRun.font === segFont
                && prevRun.rgb[0] === segRgb[0]
                && prevRun.rgb[1] === segRgb[1]
                && prevRun.rgb[2] === segRgb[2]
            ) {
                prevRun.to = segEnd;
                continue;
            }
        }
        runs.push({ from: segStart, to: segEnd, rgb: segRgb, font: segFont });
    }
    if (!runs.length) return;
    runs[runs.length - 1].to = totalLen + 1;
    if (
        runs.length === 1
        && runs[0].font === baseFont
        && runs[0].rgb[0] === baseRgb[0]
        && runs[0].rgb[1] === baseRgb[1]
        && runs[0].rgb[2] === baseRgb[2]
    ) {
        return;
    }

    doc.activeLayer = layer;
    var c = function(key) { return photopea ? stringIDToTypeID(key.replace(/ +$/, "")) : charIDToTypeID(key); };
    var list = new ActionList();
    for (var rIdx = 0; rIdx < runs.length; rIdx++) {
        var run = runs[rIdx];
        var rangeDesc = new ActionDescriptor();
        rangeDesc.putInteger(c("From"), run.from);
        rangeDesc.putInteger(c("T   "), run.to);
        var styleDesc = new ActionDescriptor();
        styleDesc.putString(stringIDToTypeID("fontPostScriptName"), String(run.font || baseFont));
        styleDesc.putUnitDouble(c("Sz  "), c(photopea ? "#Pxl" : "#Pnt"), Number(sizeVal) || 24);
        styleDesc.putBoolean(stringIDToTypeID("autoLeading"), true);
        if (!photopea) {
            styleDesc.putDouble(c("HrzS"), 100);
            styleDesc.putDouble(c("VrtS"), 100);
            styleDesc.putInteger(c("Trck"), 0);
            styleDesc.putUnitDouble(c("Bsln"), c("#Pnt"), 0);
        }
        var colDesc = new ActionDescriptor();
        colDesc.putDouble(c("Rd  "), run.rgb[0]);
        colDesc.putDouble(c("Grn "), run.rgb[1]);
        colDesc.putDouble(c("Bl  "), run.rgb[2]);
        styleDesc.putObject(c("Clr "), c("RGBC"), colDesc);
        rangeDesc.putObject(c("TxtS"), c("TxtS"), styleDesc);
        list.putObject(c("Txtt"), rangeDesc);
    }

    var tk = new ActionDescriptor();
    tk.putString(c("Txt "), txt);
    tk.putList(c("Txtt"), list);
    var cmd = new ActionDescriptor();
    var setRef = new ActionReference();
    setRef.putEnumerated(c("TxLr"), c("Ordn"), c("Trgt"));
    cmd.putReference(c("null"), setRef);
    cmd.putObject(c("T   "), c("TxLr"), tk);
    executeAction(c("setd"), cmd, DialogModes.NO);

    var item = layer.textItem;
    item.justification = data.alignment === "left" ? Justification.LEFT : data.alignment === "right" ? Justification.RIGHT : Justification.CENTER;
    item.useAutoLeading = true;
    item.autoLeadingAmount = 120;
    if (!photopea) {
        item.autoKerning = AutoKernType.METRICS;
        item.language = Language.ENGLISHUK;
        item.antiAliasMethod = AntiAlias.SHARP;
    }
}
