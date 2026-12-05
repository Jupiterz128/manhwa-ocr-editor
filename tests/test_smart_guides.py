"""Photoshop Smart Guides tests (Contract + Chromium 60fps & UX) for Studio 5.0."""
import io
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import manhwa_ocr as core
import web_api as studio
from text_layout import FONT_NAME, layout_text


def _make_tall_smart_guide_project(tdir: Path, width: int = 720, height: int = 8000):
    img_path = tdir / 'tall_sg_01.png'
    im = Image.new('RGB', (width, height), (242, 245, 250))
    dr = ImageDraw.Draw(im)
    for box in ([120, 120, 320, 220], [120, 420, 320, 520], [440, 180, 620, 280], [120, 2400, 320, 2500]):
        dr.ellipse(box, fill=(255, 255, 255), outline=(20, 20, 20), width=3)
    im.save(img_path, compress_level=1)

    def _mk_bubble(box, txt):
        b = core.Bubble(
            box=list(box),
            text='테스트',
            translation=txt,
            score=0.98,
            frame_type='normal',
            font_choice=FONT_NAME,
        )
        lyr = layout_text(im, b, txt, font_choice=FONT_NAME)
        lyr['editor_box'] = [float(v) for v in box]
        lyr['box'] = [float(v) for v in box]
        b.text_layer = lyr
        return b

    bubbles = [
        _mk_bubble([120, 120, 320, 220], 'กรอบบน'),
        _mk_bubble([120, 420, 320, 520], 'กรอบล่าง'),
        _mk_bubble([440, 180, 620, 280], 'กรอบขวา'),
        _mk_bubble([120, 2400, 320, 2500], 'กรอบล่างไกล'),
    ]
    page = core.Page(path=str(img_path), bubbles=bubbles, processed=True)
    return [page]


def _make_credit_png(size=(180, 70)) -> bytes:
    im = Image.new('RGBA', size, (0, 0, 0, 0))
    dr = ImageDraw.Draw(im)
    dr.rounded_rectangle((6, 6, size[0] - 6, size[1] - 6), radius=12, fill=(225, 29, 72, 240))
    buf = io.BytesIO()
    im.save(buf, format='PNG')
    return buf.getvalue()


class SmartGuidesContractTests(unittest.TestCase):
    def test_html_css_js_smart_guides_contracts(self):
        root = Path(__file__).resolve().parents[1]
        html = (root / 'web' / 'index.html').read_text(encoding='utf-8')
        css = (root / 'web' / 'studio.css').read_text(encoding='utf-8')
        js = (root / 'web' / 'studio.js').read_text(encoding='utf-8')

        # 1. Fixed DOM pool (2V + 2H + 2Dist + 1Center = 7 elements) starts hidden
        for dom_id in ('smartGuides', 'sgV0', 'sgV1', 'sgH0', 'sgH1', 'sgDist0', 'sgDist1', 'sgCenterBadge'):
            self.assertIn(f'id="{dom_id}"', html)
        self.assertIn('id="sgCenterBadge" class="sg-center-badge" style="display:none">กึ่งกลางหน้า<', html)

        # 2. CSS magenta #ff2ef5, compact 10px #e11d48 distance pills, display:none idle
        self.assertIn('#smartGuides{', css)
        self.assertIn('display:none', css)
        self.assertIn('background:#ff2ef5', css)
        self.assertIn('background:#e11d48', css)
        self.assertIn('10px/', css)

        # 3. JS smart guides engine, settings key, rAF move pipeline, translate3d-only rendering
        self.assertIn("const SMART_GUIDES_KEY='manhwa_smart_guides';", js)
        self.assertIn('const SG_SNAP_SCREEN_PX=6;', js)
        self.assertIn('const SG_DIST_MAX_IMG_PX=350;', js)
        self.assertIn('function buildSmartGuideSession(', js)
        self.assertIn('function solveSmartGuides(', js)
        self.assertIn('function renderSmartGuides(', js)
        self.assertIn('function flushMoveDragFrame(', js)
        self.assertIn("sgInput.id='toggleSmartGuides';", js)

        # renderSmartGuides must not allocate DOM nodes or mutate innerHTML
        start = js.index('function renderSmartGuides(')
        end = js.index('function buildSmartGuideSession(')
        render_body = js[start:end]
        self.assertIn('translate3d(', render_body)
        self.assertNotIn('createElement', render_body)
        self.assertNotIn('innerHTML', render_body)


@unittest.skipUnless(os.getenv('TEST_STUDIO_BROWSER') == '1', 'requires Chromium')
class SmartGuidesChromiumTests(unittest.TestCase):
    def test_chromium_smart_guides_snap_ctrl_settings_and_60fps_on_720x8000(self):
        import uvicorn
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            pages = _make_tall_smart_guide_project(tdir, width=720, height=8000)
            key = 'sgbrowser'

            with patch.object(studio, 'ROOT', tdir / 'studio_root'):
                studio.save(key, 'Smart Guides Tall Test', pages, {})
                studio._add_page_overlay_impl(
                    key, 0,
                    raw_bytes=_make_credit_png((180, 70)),
                    meta={'name': 'Credit_Logo', 'x': 80, 'y': 620, 'width': 180, 'height': 70, 'opacity': 100},
                )

                sock = socket.socket()
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
                sock.close()

                config = uvicorn.Config(studio.app, host='127.0.0.1', port=port, log_level='error')
                server = uvicorn.Server(config)
                th = threading.Thread(target=server.run, daemon=True)
                th.start()
                deadline = time.time() + 10
                while not server.started and time.time() < deadline:
                    time.sleep(0.05)

                console_errors = []
                page_errors = []
                try:
                    with sync_playwright() as p:
                        browser = p.chromium.launch(headless=True)
                        ctx = browser.new_context(viewport={'width': 1366, 'height': 820})
                        tab = ctx.new_page()
                        tab.on('console', lambda m: console_errors.append(m.text) if m.type == 'error' else None)
                        tab.on('pageerror', lambda e: page_errors.append(str(e)))

                        tab.goto(f'http://127.0.0.1:{port}/', wait_until='domcontentloaded')
                        tab.evaluate(f"() => project({key!r}, 'Smart Guides Tall Test')")
                        tab.wait_for_function(
                            "() => !!page() && document.getElementById('art')?.complete && document.getElementById('art')?.naturalWidth === 720",
                            timeout=15000,
                        )

                        # Switch to thai view, zoom = 1.0, Move mode ON, scroll top cleanly
                        tab.evaluate("""() => {
                            view = 'thai';
                            move = true;
                            zoom = 1;
                            draw();
                            bars();
                            const vp = document.getElementById('viewport');
                            const st = document.getElementById('stage');
                            const vr = vp.getBoundingClientRect();
                            const sr = st.getBoundingClientRect();
                            vp.scrollTop += (sr.top - vr.top - 56);
                            vp.scrollLeft += (sr.left + 360 - (vr.left + vr.width / 2));
                        }""")
                        tab.wait_for_timeout(120)

                        def stage_origin():
                            return tab.evaluate("""() => {
                                const r = document.getElementById('stage').getBoundingClientRect();
                                return { left: r.left, top: r.top, zoom };
                            }""")

                        def read_sg_state():
                            return tab.evaluate("""() => {
                                const root = document.getElementById('smartGuides');
                                const vis = el => !!el && getComputedStyle(el).display !== 'none';
                                const vVis = [0, 1].map(i => document.getElementById('sgV' + i)).filter(vis);
                                const hVis = [0, 1].map(i => document.getElementById('sgH' + i)).filter(vis);
                                const dVis = [0, 1].map(i => document.getElementById('sgDist' + i)).filter(vis);
                                const centerEl = document.getElementById('sgCenterBadge');
                                return {
                                    rootVisible: vis(root),
                                    vCount: vVis.length,
                                    vColor: vVis[0] ? getComputedStyle(vVis[0]).backgroundColor : '',
                                    hCount: hVis.length,
                                    distCount: dVis.length,
                                    distTexts: dVis.map(e => e.textContent),
                                    distBg: dVis[0] ? getComputedStyle(dVis[0]).backgroundColor : '',
                                    distFont: dVis[0] ? getComputedStyle(dVis[0]).fontSize : '',
                                    centerVisible: vis(centerEl),
                                    centerText: centerEl ? centerEl.textContent : '',
                                };
                            }""")

                        # Idle state must have display:none
                        idle_sg = read_sg_state()
                        self.assertFalse(idle_sg['rootVisible'])

                        # ------------------------------------------------------------------
                        # 1. Snap single bubble (B03: [440, 180, 620, 280], w=180, cx=530)
                        #    to Page Horizontal Center (pageWidth/2 = 360 -> x=270)
                        # ------------------------------------------------------------------
                        b3_id = tab.evaluate("() => page().bubbles[2].id")
                        tab.evaluate(f"() => selectBubble({b3_id!r}, false)")
                        tab.wait_for_timeout(60)
                        orig = stage_origin()
                        start_x = orig['left'] + 530
                        start_y = orig['top'] + 230
                        # Drag left by 167px -> raw cx = 363 (3px from 360 -> snaps to 360!)
                        tab.mouse.move(start_x, start_y)
                        tab.mouse.down()
                        tab.mouse.move(start_x - 167, start_y, steps=6)
                        tab.wait_for_timeout(60)

                        sg_center = read_sg_state()
                        b3_box_mid = tab.evaluate("() => bounds(page().bubbles[2])")
                        b3_cx = (b3_box_mid[0] + b3_box_mid[2]) / 2.0
                        self.assertAlmostEqual(b3_cx, 360.0, delta=0.5)
                        self.assertTrue(sg_center['rootVisible'])
                        self.assertGreaterEqual(sg_center['vCount'], 1)
                        self.assertEqual(sg_center['vColor'], 'rgb(255, 46, 245)')  # #ff2ef5
                        self.assertTrue(sg_center['centerVisible'])
                        self.assertEqual(sg_center['centerText'], 'กึ่งกลางหน้า')

                        # ------------------------------------------------------------------
                        # 2. Hold Ctrl mid-drag -> temporarily disables Snap & hides guides
                        # ------------------------------------------------------------------
                        tab.keyboard.down('Control')
                        tab.wait_for_timeout(60)
                        sg_ctrl = read_sg_state()
                        b3_box_ctrl = tab.evaluate("() => bounds(page().bubbles[2])")
                        b3_cx_ctrl = (b3_box_ctrl[0] + b3_box_ctrl[2]) / 2.0
                        self.assertFalse(sg_ctrl['rootVisible'])
                        self.assertAlmostEqual(b3_cx_ctrl, 363.0, delta=0.8)

                        # Release Ctrl mid-drag -> re-snaps to 360 immediately!
                        tab.keyboard.up('Control')
                        tab.wait_for_timeout(60)
                        sg_resnap = read_sg_state()
                        b3_box_resnap = tab.evaluate("() => bounds(page().bubbles[2])")
                        self.assertTrue(sg_resnap['rootVisible'])
                        self.assertTrue(sg_resnap['centerVisible'])
                        self.assertAlmostEqual((b3_box_resnap[0] + b3_box_resnap[2]) / 2.0, 360.0, delta=0.5)

                        # Release mouse -> guides MUST hide immediately!
                        tab.mouse.up()
                        tab.wait_for_timeout(40)
                        self.assertFalse(read_sg_state()['rootVisible'])

                        # ------------------------------------------------------------------
                        # 3. Snap to other bubble's left edge (x=120) + Equal Vertical Spacing
                        #    between B01 (bottom=220) and B02 (top=420):
                        #    B03 height = 100 -> equal spacing at y=270 (top gap 50px, bot gap 50px)
                        # ------------------------------------------------------------------
                        cur_box = tab.evaluate("() => bounds(page().bubbles[2])")
                        cur_cx = (cur_box[0] + cur_box[2]) / 2.0
                        cur_cy = (cur_box[1] + cur_box[3]) / 2.0
                        # Target left=123 (3px from 120), top=273 (3px from 270)
                        target_dx = (123.0 - cur_box[0])
                        target_dy = (273.0 - cur_box[1])
                        orig = stage_origin()
                        tab.mouse.move(orig['left'] + cur_cx, orig['top'] + cur_cy)
                        tab.mouse.down()
                        tab.mouse.move(orig['left'] + cur_cx + target_dx, orig['top'] + cur_cy + target_dy, steps=8)
                        tab.wait_for_timeout(60)

                        sg_eq = read_sg_state()
                        b3_eq = tab.evaluate("() => bounds(page().bubbles[2])")
                        self.assertAlmostEqual(b3_eq[0], 120.0, delta=0.5)
                        self.assertAlmostEqual(b3_eq[1], 270.0, delta=0.5)
                        self.assertTrue(sg_eq['rootVisible'])
                        self.assertGreaterEqual(sg_eq['vCount'], 1)
                        self.assertLessEqual(sg_eq['distCount'], 2)
                        self.assertEqual(sg_eq['distCount'], 2)
                        self.assertEqual(sg_eq['distTexts'], ['50px', '50px'])
                        self.assertEqual(sg_eq['distBg'], 'rgb(225, 29, 72)')  # #e11d48
                        self.assertEqual(sg_eq['distFont'], '10px')

                        tab.mouse.up()
                        tab.wait_for_timeout(40)
                        self.assertFalse(read_sg_state()['rootVisible'])

                        # ------------------------------------------------------------------
                        # 4. Multi-Select group bounding box snap to page center (360)
                        # ------------------------------------------------------------------
                        tab.evaluate("""() => {
                            selectedIds.clear();
                            selectedIds.add(page().bubbles[0].id);
                            selectedIds.add(page().bubbles[2].id);
                            id = page().bubbles[0].id;
                            draw();
                            bars();
                        }""")
                        tab.wait_for_timeout(60)
                        # Union of B01 [120,120,320,220] & B03 [120,270,300,370] -> [120,120,320,370], cx=220
                        # Drag right by 137px -> raw group cx = 357 -> snaps to 360 (dx = +140)!
                        orig = stage_origin()
                        tab.mouse.move(orig['left'] + 220, orig['top'] + 170)
                        tab.mouse.down()
                        tab.mouse.move(orig['left'] + 220 + 137, orig['top'] + 170, steps=6)
                        tab.wait_for_timeout(60)

                        sg_grp = read_sg_state()
                        grp_union = tab.evaluate("""() => {
                            const r0 = bounds(page().bubbles[0]);
                            const r2 = bounds(page().bubbles[2]);
                            const minX = Math.min(r0[0], r2[0]);
                            const maxX = Math.max(r0[2], r2[2]);
                            return { cx: (minX + maxX) / 2, minX, maxX };
                        }""")
                        self.assertAlmostEqual(grp_union['cx'], 360.0, delta=0.5)
                        self.assertTrue(sg_grp['centerVisible'])
                        tab.mouse.up()
                        tab.wait_for_timeout(40)
                        self.assertFalse(read_sg_state()['rootVisible'])

                        # ------------------------------------------------------------------
                        # 5. Image Overlay (credit image) snap to page center (360)
                        # ------------------------------------------------------------------
                        ov_id = tab.evaluate("() => page().image_overlays[0].id")
                        tab.evaluate(f"() => selectOverlay({ov_id!r}, true)")
                        tab.wait_for_timeout(60)
                        # Overlay is at x=80, y=620, w=180, h=70 -> cx=170. Drag right 188px -> raw cx=358 -> snaps to 360 (x=270)!
                        orig = stage_origin()
                        tab.mouse.move(orig['left'] + 170, orig['top'] + 655)
                        tab.mouse.down()
                        tab.mouse.move(orig['left'] + 170 + 188, orig['top'] + 655, steps=6)
                        tab.wait_for_timeout(60)

                        sg_ov = read_sg_state()
                        ov_pos = tab.evaluate("() => { const o = page().image_overlays[0]; return { x: o.x, cx: o.x + o.width / 2 }; }")
                        self.assertAlmostEqual(ov_pos['cx'], 360.0, delta=0.5)
                        self.assertTrue(sg_ov['centerVisible'])
                        tab.mouse.up()
                        tab.wait_for_timeout(40)
                        self.assertFalse(read_sg_state()['rootVisible'])

                        # ------------------------------------------------------------------
                        # 6. Settings modal toggle & localStorage persistence after reload
                        # ------------------------------------------------------------------
                        tab.locator('#settingsBtn').click()
                        tab.locator('#settingsModal').wait_for(state='visible')
                        sg_toggle = tab.locator('#toggleSmartGuides')
                        self.assertTrue(sg_toggle.is_checked())
                        self.assertEqual(tab.locator('#smartGuidesStatus').text_content(), 'เปิด')

                        sg_toggle.click()
                        tab.wait_for_timeout(40)
                        self.assertFalse(sg_toggle.is_checked())
                        self.assertEqual(tab.locator('#smartGuidesStatus').text_content(), 'ปิด')
                        self.assertEqual(tab.evaluate("() => localStorage.getItem('manhwa_smart_guides')"), '0')
                        tab.locator('#close').click()

                        # Reload and verify persistence + disabled behavior
                        tab.reload(wait_until='domcontentloaded')
                        tab.evaluate(f"() => project({key!r}, 'Smart Guides Tall Test')")
                        tab.wait_for_function(
                            "() => !!page() && document.getElementById('art')?.complete && document.getElementById('art')?.naturalWidth === 720",
                            timeout=15000,
                        )
                        tab.evaluate("""() => {
                            view = 'thai'; move = true; zoom = 1; draw(); bars();
                            const vp = document.getElementById('viewport');
                            const st = document.getElementById('stage');
                            const vr = vp.getBoundingClientRect();
                            const sr = st.getBoundingClientRect();
                            vp.scrollTop += (sr.top - vr.top - 56);
                            vp.scrollLeft += (sr.left + 360 - (vr.left + vr.width / 2));
                        }""")
                        tab.wait_for_timeout(80)
                        self.assertEqual(tab.evaluate("() => localStorage.getItem('manhwa_smart_guides')"), '0')
                        tab.locator('#settingsBtn').click()
                        tab.locator('#settingsModal').wait_for(state='visible')
                        self.assertFalse(tab.locator('#toggleSmartGuides').is_checked())
                        tab.locator('#close').click()

                        # Drag B02 (x=120, w=200, cx=220) to raw cx=357 while OFF -> must NOT snap to 360
                        b2_id = tab.evaluate("() => page().bubbles[1].id")
                        tab.evaluate(f"() => selectBubble({b2_id!r}, false)")
                        tab.wait_for_timeout(60)
                        orig = stage_origin()
                        tab.mouse.move(orig['left'] + 220, orig['top'] + 470)
                        tab.mouse.down()
                        tab.mouse.move(orig['left'] + 220 + 137, orig['top'] + 470, steps=5)
                        tab.wait_for_timeout(60)
                        self.assertFalse(read_sg_state()['rootVisible'])
                        b2_off = tab.evaluate("() => bounds(page().bubbles[1])")
                        self.assertAlmostEqual((b2_off[0] + b2_off[2]) / 2.0, 357.0, delta=0.8)
                        tab.mouse.up()
                        tab.wait_for_timeout(40)

                        # Re-enable Smart Guides in Settings
                        tab.locator('#settingsBtn').click()
                        tab.locator('#settingsModal').wait_for(state='visible')
                        tab.locator('#toggleSmartGuides').click()
                        self.assertEqual(tab.evaluate("() => localStorage.getItem('manhwa_smart_guides')"), '1')
                        tab.locator('#close').click()

                        # ------------------------------------------------------------------
                        # 7. 60fps performance & zero getBoundingClientRect / zero DOM mutations
                        #    during continuous drag on 720x8000px tall page
                        # ------------------------------------------------------------------
                        tab.evaluate(f"() => selectBubble({b2_id!r}, false)")
                        tab.wait_for_timeout(50)
                        b2_now = tab.evaluate("() => bounds(page().bubbles[1])")
                        b2_cx = (b2_now[0] + b2_now[2]) / 2.0
                        b2_cy = (b2_now[1] + b2_now[3]) / 2.0
                        orig = stage_origin()

                        tab.mouse.move(orig['left'] + b2_cx, orig['top'] + b2_cy)
                        tab.mouse.down()

                        # Start instrumentation AFTER pointerdown so we measure strictly pointermove + rAF!
                        tab.evaluate("""() => {
                            window.__sgPerf = {
                                gbrCalls: 0,
                                domChildMutations: 0,
                                frameDeltas: [],
                                running: true,
                                lastTs: performance.now(),
                            };
                            const origGbr = Element.prototype.getBoundingClientRect;
                            window.__origGbr = origGbr;
                            Element.prototype.getBoundingClientRect = function() {
                                window.__sgPerf.gbrCalls++;
                                return origGbr.apply(this, arguments);
                            };
                            const mo = new MutationObserver(muts => {
                                for (const m of muts) {
                                    window.__sgPerf.domChildMutations += m.addedNodes.length + m.removedNodes.length;
                                }
                            });
                            mo.observe(document.getElementById('smartGuides'), { childList: true, subtree: true });
                            window.__sgMo = mo;
                            const tick = ts => {
                                if (!window.__sgPerf.running) return;
                                const dt = ts - window.__sgPerf.lastTs;
                                window.__sgPerf.lastTs = ts;
                                if (dt > 0 && dt < 200) window.__sgPerf.frameDeltas.push(dt);
                                requestAnimationFrame(tick);
                            };
                            requestAnimationFrame(tick);
                        }""")

                        # Smooth 36-step drag across center & neighbors
                        for step in range(1, 37):
                            nx = orig['left'] + b2_cx - 120 + step * 7
                            ny = orig['top'] + b2_cy + (step % 6) * 2
                            tab.mouse.move(nx, ny)
                            tab.wait_for_timeout(16)

                        perf = tab.evaluate("""() => {
                            window.__sgPerf.running = false;
                            Element.prototype.getBoundingClientRect = window.__origGbr;
                            window.__sgMo.disconnect();
                            const deltas = window.__sgPerf.frameDeltas;
                            const avgDt = deltas.length ? (deltas.reduce((a, b) => a + b, 0) / deltas.length) : 0;
                            const maxDt = deltas.length ? Math.max(...deltas) : 0;
                            const fps = avgDt > 0 ? (1000 / avgDt) : 0;
                            return {
                                gbrCalls: window.__sgPerf.gbrCalls,
                                domChildMutations: window.__sgPerf.domChildMutations,
                                frames: deltas.length,
                                avgDt: Math.round(avgDt * 10) / 10,
                                maxDt: Math.round(maxDt * 10) / 10,
                                fps: Math.round(fps * 10) / 10,
                            };
                        }""")
                        tab.mouse.up()
                        tab.wait_for_timeout(40)

                        self.assertEqual(perf['gbrCalls'], 0, f'Expected 0 getBoundingClientRect calls during drag, got {perf}')
                        self.assertEqual(perf['domChildMutations'], 0, f'Expected 0 child DOM mutations in #smartGuides, got {perf}')
                        self.assertGreaterEqual(perf['frames'], 15, f'Too few frames recorded: {perf}')
                        self.assertGreaterEqual(perf['fps'], 45.0, f'Expected smooth ~60fps during 720x8000 drag, got {perf}')
                        self.assertEqual(console_errors, [], f'Console errors: {console_errors}')
                        self.assertEqual(page_errors, [], f'Page errors: {page_errors}')

                        browser.close()
                finally:
                    server.should_exit = True
                    th.join(timeout=5)


if __name__ == '__main__':
    unittest.main()
