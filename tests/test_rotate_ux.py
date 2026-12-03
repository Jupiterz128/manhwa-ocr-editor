import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw
import web_api as studio
from manhwa_ocr import Bubble, Page
from text_layout import layout_text


class RotateUXStaticTests(unittest.TestCase):
    def test_photoshop_rotate_zone_and_settings_contracts(self):
        root = Path(__file__).resolve().parent.parent / 'web'
        html = (root / 'index.html').read_text(encoding='utf-8')
        css = (root / 'studio.css').read_text(encoding='utf-8')
        js = (root / 'studio.js').read_text(encoding='utf-8')

        # HTML: live angle badge
        self.assertIn('id="rotBadge"', html)
        self.assertIn('class="rot-angle-badge"', html)

        # CSS: 46x46px rotate zones + 16px safe dead-zone (-69px = -(7 + 16 + 46))
        self.assertIn('.rot-zone{position:absolute;width:46px;height:46px;z-index:6;', css)
        self.assertIn('.rot-zone[data-rot=nw]{left:-69px;top:-69px;', css)
        self.assertIn('.rot-zone[data-rot=ne]{right:-69px;top:-69px;', css)
        self.assertIn('.rot-zone[data-rot=se]{right:-69px;bottom:-69px;', css)
        self.assertIn('.rot-zone[data-rot=sw]{left:-69px;bottom:-69px;', css)
        # 4 directional curved arrow cursors
        self.assertIn("rotate(90 12 12)", css)
        self.assertIn("rotate(180 12 12)", css)
        self.assertIn("rotate(270 12 12)", css)
        # Faint corner guide icons & settings off override
        self.assertIn('.rot-guide{', css)
        self.assertIn('html[data-rotate-guides="off"] .rot-guide{display:none!important;opacity:0!important}', css)
        self.assertIn('.rot-angle-badge{', css)

        # JS: rotate guides setting, persistence, dblclick 0 deg reset, live badge
        self.assertIn("ROTATE_GUIDES_KEY='manhwa_show_rotate_guides'", js)
        self.assertIn("wrap.id='settingsModal'", js)
        self.assertIn("rInput.id='toggleRotateGuides'", js)
        self.assertIn('แสดงไอคอนไกด์หมุนข้อความ 4 มุม', js)
        self.assertIn('resetBubbleRotationToZero', js)
        self.assertIn('showRotBadge', js)
        self.assertIn("addEventListener('dblclick'", js)


@unittest.skipUnless(os.getenv('TEST_STUDIO_BROWSER') == '1', 'requires Chromium')
class RotateUXBrowserTests(unittest.TestCase):
    def _build_demo_project(self, tmp: str):
        im = Image.new('RGB', (900, 1200), '#1f2937')
        dr = ImageDraw.Draw(im)
        box = [280, 380, 620, 560]
        dr.rounded_rectangle(box, radius=24, fill='white', outline='#111111', width=4)
        b = Bubble(
            box=box,
            text='HELLO',
            translation='ทดสอบหมุนข้อความสไตล์โฟโต้ชอป',
            score=0.98,
            lines=[{'box': [320, 420, 580, 520]}],
        )
        b.text_layer = layout_text(im, b)
        path = Path(tmp) / 'rot_test.png'
        im.save(path)
        page_obj = Page(str(path), [b])
        key = 'rotux'
        studio.save(key, 'rot_test.png', [page_obj], {})
        return key

    def _measure_rot_geometry(self, tab):
        return tab.evaluate(
            """() => {
              const b = document.querySelector('.bubble.selected');
              if (!b) return null;
              const results = {};
              for (const corner of ['nw', 'ne', 'se', 'sw']) {
                const h = b.querySelector(`.handle[data-handle="${corner}"]`);
                const r = b.querySelector(`.rot-zone[data-rot="${corner}"]`);
                const g = r?.querySelector('.rot-guide');
                const hr = h.getBoundingClientRect();
                const rr = r.getBoundingClientRect();
                const hz = parseInt(getComputedStyle(h).zIndex, 10);
                const rz = parseInt(getComputedStyle(r).zIndex, 10);
                const overlapX = Math.min(hr.right, rr.right) - Math.max(hr.left, rr.left);
                const overlapY = Math.min(hr.bottom, rr.bottom) - Math.max(hr.top, rr.top);
                const gapX = corner.includes('w') ? hr.left - rr.right : rr.left - hr.right;
                const gapY = corner.includes('n') ? hr.top - rr.bottom : rr.top - hr.bottom;
                const hitHandle = document.elementFromPoint(hr.left + hr.width / 2, hr.top + hr.height / 2);
                const moatX14 = corner.includes('w') ? hr.left - 14 : hr.right + 14;
                const moatY14 = corner.includes('n') ? hr.top - 14 : hr.bottom + 14;
                const hitMoat14 = document.elementFromPoint(moatX14, moatY14);
                const hitRot = document.elementFromPoint(rr.left + rr.width / 2, rr.top + rr.height / 2);
                results[corner] = {
                  rw: rr.width,
                  rh: rr.height,
                  hz,
                  rz,
                  overlaps: overlapX > 0 && overlapY > 0,
                  gapX,
                  gapY,
                  handleTarget: hitHandle === h,
                  moat14IsRot: !!hitMoat14?.closest?.('.rot-zone'),
                  rotTarget: hitRot === r,
                  rotCursor: getComputedStyle(r).cursor,
                  guideDisplay: g ? getComputedStyle(g).display : 'missing',
                  guideOpacity: g ? parseFloat(getComputedStyle(g).opacity) : -1,
                };
              }
              return results;
            }"""
        )

    def test_photoshop_rotate_zone_guides_settings_and_responsive_viewports(self):
        import uvicorn
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'studio'):
            key = self._build_demo_project(tmp)

            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                server = uvicorn.Server(uvicorn.Config(studio.app, log_level='warning'))
                thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]})
                thread.start()
                try:
                    for _ in range(300):
                        if server.started:
                            break
                        time.sleep(0.02)
                    self.assertTrue(server.started)

                    with sync_playwright() as pw:
                        browser = pw.chromium.launch()
                        ctx = browser.new_context(viewport={'width': 1920, 'height': 1080}, device_scale_factor=1)
                        tab = ctx.new_page()
                        errors = []
                        tab.on('pageerror', lambda err: errors.append(str(err)))
                        port = sock.getsockname()[1]

                        tab.add_init_script(f"localStorage.setItem('studio-project', '{key}');")
                        tab.goto(f'http://127.0.0.1:{port}/', wait_until='networkidle')
                        tab.locator('#bid').wait_for(state='visible', timeout=15000)

                        # Enter Move (V) mode -> switches to Thai Text view with bubble selected
                        tab.keyboard.press('v')
                        tab.locator('.bubble.selected .rot-zone').first.wait_for(state='attached', timeout=5000)

                        # 1) Verify 16px safe dead-zone & 46x46px rotate zone across zoom levels (50%, 100%, 175%)
                        for zoom_val in (0.5, 1.0, 1.75):
                            tab.evaluate(f"() => {{ scale({zoom_val}); }}")
                            tab.wait_for_timeout(60)
                            geom = self._measure_rot_geometry(tab)
                            self.assertIsNotNone(geom)
                            cursors = set()
                            for corner, info in geom.items():
                                self.assertGreater(info['hz'], info['rz'])
                                self.assertFalse(info['overlaps'], f'zoom={zoom_val} {corner} overlaps: {info}')
                                self.assertAlmostEqual(info['rw'], 46.0, delta=0.7, msg=f'zoom={zoom_val} {corner}: {info}')
                                self.assertAlmostEqual(info['rh'], 46.0, delta=0.7, msg=f'zoom={zoom_val} {corner}: {info}')
                                self.assertAlmostEqual(info['gapX'], 16.0, delta=0.7, msg=f'zoom={zoom_val} {corner}: {info}')
                                self.assertAlmostEqual(info['gapY'], 16.0, delta=0.7, msg=f'zoom={zoom_val} {corner}: {info}')
                                self.assertTrue(info['handleTarget'], f'zoom={zoom_val} {corner} handle miss: {info}')
                                self.assertFalse(info['moat14IsRot'], f'zoom={zoom_val} {corner} 14px moat hit rot: {info}')
                                self.assertTrue(info['rotTarget'], f'zoom={zoom_val} {corner} rot center miss: {info}')
                                self.assertIn('data:image/svg+xml', info['rotCursor'])
                                cursors.add(info['rotCursor'])
                            # All 4 corners must have distinct rotated directional SVG cursors
                            self.assertEqual(len(cursors), 4, f'Expected 4 distinct corner cursors, got {len(cursors)}')

                        tab.evaluate("() => { scale(1.0); }")
                        tab.wait_for_timeout(60)

                        # 2) Verify Option B faint guide icons: hidden when far, faint when near frame, bright on rot-zone hover
                        tab.mouse.move(10, 10)
                        tab.wait_for_timeout(180)
                        far_op = tab.evaluate("() => parseFloat(getComputedStyle(document.querySelector('.rot-zone[data-rot=ne] .rot-guide')).opacity)")
                        self.assertLessEqual(far_op, 0.05)

                        sel_bb = tab.locator('.bubble.selected').bounding_box()
                        tab.mouse.move(sel_bb['x'] + sel_bb['width'] / 2, sel_bb['y'] + sel_bb['height'] / 2)
                        tab.wait_for_timeout(200)
                        near_op = tab.evaluate("() => parseFloat(getComputedStyle(document.querySelector('.rot-zone[data-rot=ne] .rot-guide')).opacity)")
                        self.assertGreaterEqual(near_op, 0.35)
                        self.assertLessEqual(near_op, 0.6)

                        ne_bb = tab.locator('.rot-zone[data-rot=ne]').bounding_box()
                        ne_cx, ne_cy = ne_bb['x'] + ne_bb['width'] / 2, ne_bb['y'] + ne_bb['height'] / 2
                        tab.mouse.move(ne_cx, ne_cy)
                        tab.wait_for_timeout(200)
                        hover_op = tab.evaluate("() => parseFloat(getComputedStyle(document.querySelector('.rot-zone[data-rot=ne] .rot-guide')).opacity)")
                        self.assertGreater(hover_op, near_op + 0.3)

                        # 3) Drag rotate -> live angle badge visible -> persists -> Shift 15 deg snap -> dblclick 0 deg -> Ctrl+Z undo
                        tab.mouse.move(ne_cx, ne_cy)
                        tab.mouse.down()
                        tab.mouse.move(ne_cx + 35, ne_cy + 95, steps=8)
                        badge_info = tab.evaluate(
                            """() => {
                              const b = document.getElementById('rotBadge');
                              return { hidden: b.hidden, text: b.textContent, rect: b.getBoundingClientRect().toJSON() };
                            }"""
                        )
                        self.assertFalse(badge_info['hidden'], 'Live angle badge must be visible during rotate drag')
                        self.assertTrue(badge_info['text'].endswith('°'), f'Unexpected badge text: {badge_info}')
                        self.assertNotEqual(badge_info['text'], '0°')
                        tab.mouse.up()
                        tab.wait_for_timeout(250)
                        self.assertTrue(tab.evaluate("() => document.getElementById('rotBadge').hidden"))
                        free_rot = float(tab.locator('#rotation').input_value())
                        self.assertNotEqual(free_rot, 0.0)

                        # Shift-snap drag -> must snap to a multiple of 15 degrees
                        ne_bb2 = tab.locator('.rot-zone[data-rot=ne]').bounding_box()
                        rx2, ry2 = ne_bb2['x'] + ne_bb2['width'] / 2, ne_bb2['y'] + ne_bb2['height'] / 2
                        tab.keyboard.down('Shift')
                        tab.mouse.move(rx2, ry2)
                        tab.mouse.down()
                        tab.mouse.move(rx2 + 45, ry2 + 120, steps=8)
                        snapped_flag = tab.evaluate("() => document.getElementById('rotBadge').dataset.snapped")
                        self.assertEqual(snapped_flag, '1')
                        tab.mouse.up()
                        tab.keyboard.up('Shift')
                        tab.wait_for_timeout(250)
                        snapped_rot = float(tab.locator('#rotation').input_value())
                        self.assertNotEqual(snapped_rot, 0.0)
                        self.assertEqual(int(round(snapped_rot)) % 15, 0, f'Shift drag did not snap to 15°: {snapped_rot}')

                        # Double-click rotate zone -> resets to 0° immediately
                        se_bb = tab.locator('.rot-zone[data-rot=se]').bounding_box()
                        tab.mouse.dblclick(se_bb['x'] + se_bb['width'] / 2, se_bb['y'] + se_bb['height'] / 2)
                        tab.wait_for_timeout(250)
                        self.assertEqual(float(tab.locator('#rotation').input_value()), 0.0, 'Double-click on rot-zone did not reset to 0°')

                        # Ctrl+Z undo restores snapped_rot, Ctrl+Y redoes back to 0°
                        tab.keyboard.press('Control+z')
                        tab.wait_for_function("() => document.getElementById('notice').textContent.includes('Undo:')", timeout=10000)
                        self.assertEqual(float(tab.locator('#rotation').input_value()), snapped_rot)

                        tab.keyboard.press('Control+y')
                        tab.wait_for_function("() => document.getElementById('notice').textContent.includes('Redo:')", timeout=10000)
                        self.assertEqual(float(tab.locator('#rotation').input_value()), 0.0)

                        # 4) Settings toggle: default ON -> turn OFF -> immediate hide & rot-zone still works -> persists after reload -> turn ON
                        self.assertEqual(tab.evaluate("() => document.documentElement.dataset.rotateGuides"), 'on')
                        tab.locator('#settingsBtn').click()
                        tab.locator('#settingsModal').wait_for(state='visible')
                        toggle = tab.locator('#toggleRotateGuides')
                        self.assertTrue(toggle.is_checked())

                        # Toggle OFF
                        toggle.click()
                        tab.wait_for_timeout(60)
                        self.assertFalse(toggle.is_checked())
                        self.assertEqual(tab.evaluate("() => document.documentElement.dataset.rotateGuides"), 'off')
                        self.assertEqual(tab.evaluate("() => localStorage.getItem('manhwa_show_rotate_guides')"), '0')
                        tab.locator('#close').click()
                        tab.locator('#dialog').wait_for(state='hidden')

                        # Guides must be hidden even when hovering rot-zone, while 46x46px hit zone & cursor still work 100%
                        ne_bb3 = tab.locator('.rot-zone[data-rot=ne]').bounding_box()
                        tab.mouse.move(ne_bb3['x'] + ne_bb3['width'] / 2, ne_bb3['y'] + ne_bb3['height'] / 2)
                        tab.wait_for_timeout(160)
                        off_geom = self._measure_rot_geometry(tab)
                        self.assertEqual(off_geom['ne']['guideDisplay'], 'none')
                        self.assertTrue(off_geom['ne']['rotTarget'])
                        self.assertAlmostEqual(off_geom['ne']['rw'], 46.0, delta=0.7)
                        self.assertIn('data:image/svg+xml', off_geom['ne']['rotCursor'])

                        # Drag-rotate still works with guides OFF
                        tab.mouse.down()
                        tab.mouse.move(ne_bb3['x'] + 45, ne_bb3['y'] + 95, steps=6)
                        tab.mouse.up()
                        tab.wait_for_timeout(200)
                        self.assertNotEqual(float(tab.locator('#rotation').input_value()), 0.0)

                        # Reload and verify OFF setting persists
                        tab.reload(wait_until='networkidle')
                        tab.locator('.bubble').first.wait_for(state='visible', timeout=15000)
                        self.assertEqual(tab.evaluate("() => document.documentElement.dataset.rotateGuides"), 'off')
                        self.assertEqual(tab.evaluate("() => localStorage.getItem('manhwa_show_rotate_guides')"), '0')

                        tab.locator('#settingsBtn').click()
                        tab.locator('#settingsModal').wait_for(state='visible')
                        self.assertFalse(tab.locator('#toggleRotateGuides').is_checked())

                        # Toggle back ON and verify persistence
                        tab.locator('#toggleRotateGuides').click()
                        tab.wait_for_timeout(60)
                        self.assertEqual(tab.evaluate("() => document.documentElement.dataset.rotateGuides"), 'on')
                        self.assertEqual(tab.evaluate("() => localStorage.getItem('manhwa_show_rotate_guides')"), '1')
                        tab.locator('#close').click()
                        tab.locator('#dialog').wait_for(state='hidden')

                        # 5) Responsive check across 1280x720, 1366x768, and 1920x1080 (workspace + Settings dialog no overflow)
                        for vw, vh in ((1280, 720), (1366, 768), (1920, 1080)):
                            tab.set_viewport_size({'width': vw, 'height': vh})
                            tab.wait_for_timeout(80)
                            tab.locator('#settingsBtn').click()
                            tab.locator('#settingsModal').wait_for(state='visible')
                            tab.wait_for_timeout(60)
                            fit = tab.evaluate(
                                """() => {
                                  const dlg = document.getElementById('dialog');
                                  const r = dlg.getBoundingClientRect();
                                  const hdr = document.querySelector('header');
                                  const tools = document.querySelector('.float.tools');
                                  const art = document.querySelector('article');
                                  const tr = tools.getBoundingClientRect();
                                  const ar = art.getBoundingClientRect();
                                  return {
                                    vw: window.innerWidth,
                                    vh: window.innerHeight,
                                    docOverflowX: document.documentElement.scrollWidth > window.innerWidth + 1,
                                    headerOverflowX: hdr.scrollWidth > hdr.clientWidth + 1,
                                    toolsInsideArt: tr.left >= ar.left - 1 && tr.right <= ar.right + 1,
                                    dlgLeft: r.left,
                                    dlgRight: r.right,
                                    dlgTop: r.top,
                                    dlgBottom: r.bottom,
                                    dlgOverflowX: dlg.scrollWidth > dlg.clientWidth + 2,
                                  };
                                }"""
                            )
                            self.assertFalse(fit['docOverflowX'], f'{vw}x{vh} doc overflow: {fit}')
                            self.assertFalse(fit['headerOverflowX'], f'{vw}x{vh} header overflow: {fit}')
                            self.assertTrue(fit['toolsInsideArt'], f'{vw}x{vh} tools overflow: {fit}')
                            self.assertGreaterEqual(fit['dlgLeft'], -1, f'{vw}x{vh} dialog left clip: {fit}')
                            self.assertLessEqual(fit['dlgRight'], vw + 1, f'{vw}x{vh} dialog right clip: {fit}')
                            self.assertGreaterEqual(fit['dlgTop'], -1, f'{vw}x{vh} dialog top clip: {fit}')
                            self.assertLessEqual(fit['dlgBottom'], vh + 1, f'{vw}x{vh} dialog bottom clip: {fit}')
                            self.assertFalse(fit['dlgOverflowX'], f'{vw}x{vh} dialog X overflow: {fit}')
                            tab.locator('#close').click()
                            tab.locator('#dialog').wait_for(state='hidden')

                        self.assertEqual(errors, [], f'Unexpected JS page errors: {errors}')
                        ctx.close()
                        browser.close()
                finally:
                    server.should_exit = True
                    thread.join(10)


if __name__ == '__main__':
    unittest.main()
