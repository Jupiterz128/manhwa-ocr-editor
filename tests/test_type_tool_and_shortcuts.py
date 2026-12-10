"""Tests for Photoshop-style Type Tool (T), moved TXT/OCR shortcut (O), Thai layout/IME, and 60fps perf."""
import json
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
import text_layout as tl_mod
import web_api as studio


def _make_styled_page(tdir: Path, width: int = 720, height: int = 1200, n_bubbles: int = 2):
    im = Image.new('RGB', (width, height), (240, 242, 246))
    dr = ImageDraw.Draw(im)
    bubbles = []
    step_y = max(240, (height - 300) // max(1, n_bubbles))
    fonts_cycle = list(tl_mod.FONT_CHOICES[:6])
    for bi in range(n_bubbles):
        y0 = 100 + bi * step_y
        x0 = 90 if bi % 2 == 0 else 210
        x1, y1 = min(width - 40, x0 + 360), min(height - 40, y0 + 180)
        if bi < 4:
            dr.ellipse((x0, y0, x1, y1), fill=(255, 255, 255), outline=(20, 20, 20), width=3)
        fc = fonts_cycle[bi % len(fonts_cycle)]
        fi = tl_mod.resolve_font(fc)
        txt = f'ข้อความเดิม {bi + 1}'
        tl = {
            'text': txt,
            'translation': txt,
            'wrapped': txt,
            'font': fi.postscript,
            'font_choice': fi.choice,
            'font_size': 28,
            'leading': 34,
            'auto_leading': True,
            'color': [20, 24, 34],
            'alignment': 'center',
            'rotation': 0.0,
            'box': [x0 + 24, y0 + 24, x1 - 24, y1 - 24],
            'editor_box': [x0 + 24, y0 + 24, x1 - 24, y1 - 24],
            'bubble_box': [x0, y0, x1, y1],
            'text_size': [max(60, (x1 - x0) - 48), max(40, (y1 - y0) - 48)],
            'stroke': {'enabled': True, 'size': 3, 'color': [255, 255, 255], 'position': 'outside', 'opacity': 100},
            'gradient': {
                'enabled': (bi == 0),
                'blend': 'normal',
                'opacity': 90,
                'style': 'linear',
                'angle': 90,
                'scale': 100,
                'reverse': False,
                'align': True,
                'stops': [
                    {'pos': 0, 'color': [220, 38, 38]},
                    {'pos': 100, 'color': [37, 99, 235]},
                ],
            },
            'color_overlay': {'enabled': (bi == 1), 'color': [239, 68, 68], 'opacity': 85, 'blend': 'normal'},
            'outer_glow': {'enabled': (bi % 2 == 0), 'color': [255, 220, 90], 'opacity': 75, 'spread': 12, 'size': 14, 'blend': 'screen'},
            'manual_effects': True,
            'color_spans': [{'start': 0, 'end': 7, 'color': [220, 38, 38]}],
        }
        bubbles.append(core.Bubble(
            box=[x0, y0, x1, y1],
            text=f'SRC {bi + 1}',
            translation=txt,
            score=0.98,
            frame_type='normal',
            font_choice=fc,
            text_layer=tl,
            visual_center=[round((x0 + x1) * 0.5, 1), round((y0 + y1) * 0.5, 1)],
        ))
    img_path = tdir / f'page_{width}x{height}_{n_bubbles}.png'
    im.save(img_path, compress_level=1)
    return core.Page(path=str(img_path), bubbles=bubbles, processed=True)


class TypeToolBackendAndContractsTests(unittest.TestCase):
    def test_shortcuts_ui_tooltips_and_css_contracts(self):
        root = Path(__file__).resolve().parents[1]
        html = (root / 'web' / 'index.html').read_text(encoding='utf-8')
        css = (root / 'web' / 'studio.css').read_text(encoding='utf-8')
        js = (root / 'web' / 'studio.js').read_text(encoding='utf-8')

        # 1. Shortcut mapping: T -> typeTool, O -> txtModal, V -> move (no O collisions)
        self.assertIn("KeyT:'typeTool'", js)
        self.assertIn("KeyO:'txtModal'", js)
        self.assertIn("KeyV:'move'", js)
        self.assertNotIn("KeyT:'txtModal'", js)
        # Thai Kedmanee fallbacks
        for token in ("'ะ':'KeyT'", "'น':'KeyO'", "'อ':'KeyV'", "o:'KeyO'"):
            self.assertIn(token, js)
        # IME composition guards
        self.assertIn('e.isComposing||e.keyCode===229', js)

        # 2. Tooltips & Command Palette updated, zero extra buttons added to bars
        self.assertIn('data-cmd="txtModal" title="ส่งออก / นำเข้าคำแปล TXT / OCR คำ (O)">📄 ส่งออก TXT <kbd>O</kbd>', html)
        self.assertIn('กด T แก้ไขข้อความบนภาพ', html)
        self.assertNotIn('data-cmd="typeTool"', html)  # no cluttered toolbar button added
        self.assertIn("typeTool:['แก้ไขข้อความบนภาพ (Type Tool", js)
        self.assertIn("txtModal:['ส่งออก / นำเข้าคำแปล TXT (OCR คำ)',openTxtModal,'O']", js)

        # 3. Pure CSS I-Beam cursor + #38bdf8 hover highlight, zero will-change added
        self.assertIn('#viewport.type-mode{cursor:text}', css)
        self.assertIn('#viewport.type-mode #overlay .bubble:hover{border-color:#38bdf8', css)
        type_css = css[css.index('#viewport.type-mode'):css.index('.bubble>.txt-fill')]
        self.assertNotIn('will-change', type_css)

    def test_preserve_style_fast_edit_and_sqlite_mtp_jpg_png_psd_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            pg = _make_styled_page(tdir, width=720, height=1200, n_bubbles=2)
            # Clear manual_* flags on bubble 0 to prove preserve_style=True still takes fast path & keeps all FX!
            pg.bubbles[0].text_layer.pop('manual_effects', None)
            pg.bubbles[0].text_layer.pop('manual_position', None)
            pg.bubbles[0].text_layer.pop('manual_size', None)
            jpath = tdir / 'type_tool_proj.json'
            key = 'typetool_export'

            with patch.object(studio, 'ROOT', tdir / 'studio_root'), \
                 patch.object(tl_mod, 'presets_config_path', return_value=tdir / 'fp.json'), \
                 patch.object(tl_mod, 'custom_fonts_config_path', return_value=tdir / 'cf.json'), \
                 patch.dict(os.environ, {'MANHWA_DISABLE_BUBBLE_SEG': '1'}):
                studio.save(key, 'TypeTool Test', [pg], {}, json_path=str(jpath))
                b0_id = pg.bubbles[0].id

                # Edit with preserve_style=True MUST NOT load page images and MUST keep FX + color_spans!
                with patch.object(studio, '_page_original_image_ro', side_effect=AssertionError('must not load original')), \
                     patch.object(studio, '_page_clean_image_ro', side_effect=AssertionError('must not load clean')):
                    res = studio.action(key, 0, 'edit', {
                        'id': b0_id,
                        'translation': 'ข้อความใหม่บนภาพ\nบรรทัดที่สอง',
                        'wrapped': 'ข้อความใหม่บนภาพ\nบรรทัดที่สอง',
                        'preserve_style': True,
                    })

                b0_out = res['page']['bubbles'][0]
                self.assertEqual(b0_out['translation'], 'ข้อความใหม่บนภาพ\nบรรทัดที่สอง')
                self.assertEqual(b0_out['text_layer']['text'], 'ข้อความใหม่บนภาพ\nบรรทัดที่สอง')
                self.assertEqual(b0_out['text_layer']['wrapped'], 'ข้อความใหม่บนภาพ\nบรรทัดที่สอง')
                self.assertTrue(b0_out['text_layer']['stroke']['enabled'])
                self.assertTrue(b0_out['text_layer']['gradient']['enabled'])
                self.assertTrue(b0_out['text_layer']['outer_glow']['enabled'])
                self.assertTrue(len(b0_out['text_layer']['color_spans']) >= 1)

                # SQLite reload persists exact edited text + FX
                reloaded, _ = studio.load(key)
                self.assertEqual(reloaded[0].bubbles[0].translation, 'ข้อความใหม่บนภาพ\nบรรทัดที่สอง')
                self.assertTrue(reloaded[0].bubbles[0].text_layer['gradient']['enabled'])

                def _wait_export(payload):
                    jid = studio.export(key, payload)
                    for _ in range(120):
                        pr = studio.progress(jid)
                        if pr.get('done'):
                            return pr
                        time.sleep(0.05)
                    self.fail('export timed out')

                # MTP export
                out_mtp = tdir / 'out_mtp'
                pr_mtp = _wait_export({'format': 'mtp', 'scope': 'all', 'destination': str(out_mtp)})
                self.assertFalse(pr_mtp.get('error'), pr_mtp)
                mtp_path = Path(pr_mtp['paths'][0])
                self.assertTrue(mtp_path.is_file())
                mtp_data = json.loads(mtp_path.read_text(encoding='utf-8'))
                self.assertIn('ข้อความใหม่บนภาพ', json.dumps(mtp_data, ensure_ascii=False))

                # JPG export
                out_jpg = tdir / 'out_jpg'
                pr_jpg = _wait_export({'format': 'jpg', 'scope': 'current', 'page_index': 0, 'jpg_quality': 95, 'include_overlays': True, 'destination': str(out_jpg)})
                self.assertFalse(pr_jpg.get('error'), pr_jpg)
                self.assertTrue(Path(pr_jpg['paths'][0]).is_file())

                # PNG export
                out_png = tdir / 'out_png'
                pr_png = _wait_export({'format': 'png', 'scope': 'current', 'page_index': 0, 'include_overlays': True, 'destination': str(out_png)})
                self.assertFalse(pr_png.get('error'), pr_png)
                self.assertTrue(Path(pr_png['paths'][0]).is_file())

                # PSD export payload builder validation (verifies editable layer job contains updated Thai text + FX)
                import photoshop_export as ps_exp
                with Image.open(reloaded[0].path) as orig_im:
                    psd_job = ps_exp.prepare_job(tdir / 'psd_job', orig_im.convert('RGB'), reloaded[0], include_text=True)
                self.assertEqual(psd_job['texts'][0]['text'], 'ข้อความใหม่บนภาพ\nบรรทัดที่สอง')
                self.assertTrue(psd_job['texts'][0]['gradient']['enabled'])
                self.assertTrue(psd_job['texts'][0]['stroke']['enabled'])


@unittest.skipUnless(os.getenv('TEST_STUDIO_BROWSER') == '1', 'requires Chromium')
class TypeToolChromiumE2ETests(unittest.TestCase):
    def _start_server(self):
        import uvicorn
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
        return server, th, port

    def test_chromium_type_tool_thai_shortcuts_edit_create_undo_and_responsive(self):
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            pg = _make_styled_page(tdir, width=720, height=1200, n_bubbles=2)
            jpath = tdir / 'e2e_type.json'
            key = 'e2e_type_job'

            with patch.object(studio, 'ROOT', tdir / 'studio_root'), \
                 patch.object(tl_mod, 'presets_config_path', return_value=tdir / 'fp.json'), \
                 patch.object(tl_mod, 'custom_fonts_config_path', return_value=tdir / 'cf.json'), \
                 patch.dict(os.environ, {'MANHWA_DISABLE_BUBBLE_SEG': '1'}):
                studio.save(key, 'E2E Type Tool', [pg], {}, json_path=str(jpath))
                server, th, port = self._start_server()
                console_errors = []
                page_errors = []
                try:
                    with sync_playwright() as p:
                        browser = p.chromium.launch(headless=True)
                        ctx = browser.new_context(viewport={'width': 1366, 'height': 768})
                        tab = ctx.new_page()
                        tab.on('console', lambda m: console_errors.append(m.text) if m.type == 'error' else None)
                        tab.on('pageerror', lambda e: page_errors.append(str(e)))

                        tab.goto(f'http://127.0.0.1:{port}/', wait_until='domcontentloaded')
                        tab.evaluate(f"() => project({key!r}, 'E2E Type Tool')")
                        tab.wait_for_function(
                            "() => !!page() && document.getElementById('art')?.complete && document.querySelectorAll('#overlay .bubble').length === 2",
                            timeout=15000,
                        )

                        def dispatch_key(key_ch, code, ctrl=False, shift=False, composing=False, target_sel=None):
                            return tab.evaluate(
                                """({key, code, ctrl, shift, composing, sel}) => {
                                  const tgt = sel ? document.querySelector(sel) : document;
                                  const ev = new KeyboardEvent('keydown', {
                                    key, code, ctrlKey: !!ctrl, shiftKey: !!shift,
                                    isComposing: !!composing, bubbles: true, cancelable: true
                                  });
                                  tgt.dispatchEvent(ev);
                                  return ev.defaultPrevented;
                                }""",
                                {'key': key_ch, 'code': code, 'ctrl': ctrl, 'shift': shift, 'composing': composing, 'sel': target_sel},
                            )

                        # ------------------------------------------------------------------
                        # 1) Shortcuts T / O / V in both English and Thai layout ('ะ', 'น', 'อ')
                        # ------------------------------------------------------------------
                        # English T -> Type Tool ON (I-Beam cursor)
                        dispatch_key('t', 'KeyT')
                        tab.wait_for_function("() => typeMode === true && document.getElementById('viewport').classList.contains('type-mode')")
                        self.assertEqual(tab.evaluate("() => getComputedStyle(document.getElementById('viewport')).cursor"), 'text')
                        self.assertEqual(tab.evaluate("() => getComputedStyle(document.querySelector('#overlay .bubble')).cursor"), 'text')

                        # English V -> exits Type Tool & activates Move
                        dispatch_key('v', 'KeyV')
                        tab.wait_for_function("() => typeMode === false && move === true")

                        # Thai 'ะ' (KeyT) -> Type Tool ON
                        dispatch_key('ะ', 'KeyT')
                        tab.wait_for_function("() => typeMode === true && move === false")

                        # Thai 'อ' (KeyV) -> exits Type Tool & activates Move
                        dispatch_key('อ', 'KeyV')
                        tab.wait_for_function("() => typeMode === false && move === true")

                        # English O -> opens TXT/OCR modal
                        dispatch_key('o', 'KeyO')
                        tab.locator('#txtArea').wait_for(state='visible')
                        tab.locator('#close').click()
                        tab.locator('#dialog').wait_for(state='hidden')

                        # Thai 'น' (KeyO) -> opens TXT/OCR modal
                        dispatch_key('น', 'KeyO')
                        tab.locator('#txtArea').wait_for(state='visible')
                        tab.locator('#close').click()
                        tab.locator('#dialog').wait_for(state='hidden')

                        # Command Palette shows T = Type Tool and O = TXT/OCR
                        dispatch_key('k', 'KeyK', ctrl=True)
                        pal_text = tab.locator('#modal').inner_text()
                        self.assertIn('Type Tool', pal_text)
                        self.assertIn('OCR คำ', pal_text)
                        tab.locator('#close').click()
                        tab.locator('#dialog').wait_for(state='hidden')

                        # ------------------------------------------------------------------
                        # 2) Responsive check across 1280x720, 1366x768, 1920x1080
                        # ------------------------------------------------------------------
                        for vw, vh in ((1280, 720), (1366, 768), (1920, 1080)):
                            tab.set_viewport_size({'width': vw, 'height': vh})
                            tab.wait_for_timeout(40)
                            overflow = tab.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
                            self.assertLessEqual(overflow, 1, f'Horizontal overflow at {vw}x{vh}: {overflow}px')
                        tab.set_viewport_size({'width': 1366, 'height': 768})

                        # ------------------------------------------------------------------
                        # 3) Click existing bubble in Type Tool -> type Thai + Enter + 'ะ','น','อ',t,v,o -> Ctrl+Enter -> Undo/Redo
                        # ------------------------------------------------------------------
                        tab.evaluate("""() => {
                          window.__editCalls = 0;
                          const orig = window.fetch;
                          window.fetch = function(u, o) {
                            if (String(u).includes('/edit')) window.__editCalls++;
                            return orig.apply(this, arguments);
                          };
                        }""")

                        dispatch_key('ะ', 'KeyT')
                        tab.wait_for_function("() => typeMode === true")
                        b0_loc = tab.locator('#overlay .bubble').first
                        b0_loc.scroll_into_view_if_needed()
                        b0_loc.click()
                        ta_loc = tab.locator('.type-inline-editor')
                        ta_loc.wait_for(state='visible')

                        # Typing 'ะ', 'น', 'อ', t, v, o and IME composing must NOT switch mode or open TXT modal!
                        for ch, code in (('ะ', 'KeyT'), ('น', 'KeyO'), ('อ', 'KeyV'), ('t', 'KeyT'), ('v', 'KeyV'), ('o', 'KeyO')):
                            prevented = dispatch_key(ch, code, target_sel='.type-inline-editor')
                            self.assertFalse(prevented, f'Key {ch} ({code}) was wrongly prevented inside inline editor')
                        # Simulate IME composition keydown (must not close editor or trigger shortcuts)
                        dispatch_key('Process', 'KeyT', composing=True, target_sel='.type-inline-editor')
                        self.assertTrue(tab.evaluate("() => typeMode === true && !!typeEditor && !document.getElementById('dialog').open"))

                        # Replace text with multi-line Thai text including 'ะนอtvo' using real typing + Enter
                        ta_loc.fill('')
                        tab.keyboard.type('สวัสดี ะนอtvo')
                        tab.keyboard.press('Enter')
                        tab.keyboard.type('บรรทัดสอง')

                        # Real-time sync with #thai Inspector + ZERO /edit calls while typing!
                        self.assertEqual(tab.locator('#thai').input_value(), 'สวัสดี ะนอtvo\nบรรทัดสอง')
                        self.assertEqual(tab.evaluate("() => window.__editCalls"), 0, 'Must NOT POST /edit on keystrokes')

                        # Ctrl+Enter commits, closes editor, sends 1 /edit, preserves FX & inline spans
                        with tab.expect_response(lambda r: r.url.endswith('/edit') and r.ok, timeout=10000):
                            tab.keyboard.press('Control+Enter')
                        tab.wait_for_function("() => !typeEditor && document.querySelectorAll('.type-inline-editor').length === 0")
                        self.assertEqual(tab.evaluate("() => window.__editCalls"), 1)

                        state_after = tab.evaluate("""() => {
                          const b = page().bubbles[0];
                          const fillTxt = document.querySelector('#overlay .bubble .txt-fill')?.textContent || '';
                          return {
                            tr: b.translation,
                            thaiVal: document.getElementById('thai').value,
                            fillTxt,
                            strokeOn: !!b.text_layer?.stroke?.enabled,
                            gradOn: !!b.text_layer?.gradient?.enabled,
                            glowOn: !!b.text_layer?.outer_glow?.enabled,
                            spansCount: (b.text_layer?.color_spans || []).length,
                          };
                        }""")
                        self.assertEqual(state_after['tr'], 'สวัสดี ะนอtvo\nบรรทัดสอง')
                        self.assertEqual(state_after['thaiVal'], 'สวัสดี ะนอtvo\nบรรทัดสอง')
                        self.assertIn('สวัสดี ะนอtvo', state_after['fillTxt'])
                        self.assertIn('บรรทัดสอง', state_after['fillTxt'])
                        self.assertTrue(state_after['strokeOn'])
                        self.assertTrue(state_after['gradOn'])
                        self.assertTrue(state_after['glowOn'])
                        self.assertGreaterEqual(state_after['spansCount'], 1)

                        # Undo (Ctrl+Z) reverts both canvas & Inspector; Redo (Ctrl+Y) reapplies
                        with tab.expect_response(lambda r: r.url.endswith('/edit') and r.ok, timeout=10000):
                            tab.keyboard.press('Control+KeyZ')
                        tab.wait_for_function("() => document.getElementById('thai').value === 'ข้อความเดิม 1'")
                        self.assertEqual(tab.evaluate("() => page().bubbles[0].translation"), 'ข้อความเดิม 1')

                        with tab.expect_response(lambda r: r.url.endswith('/edit') and r.ok, timeout=10000):
                            tab.keyboard.press('Control+KeyY')
                        tab.wait_for_function("() => document.getElementById('thai').value === 'สวัสดี ะนอtvo\\nบรรทัดสอง'")

                        # Click bubble again, type Thai, press Escape -> commits & closes
                        b0_loc.click()
                        ta_loc.wait_for(state='visible')
                        ta_loc.fill('แก้ด้วยปุ่มเอสเคป')
                        with tab.expect_response(lambda r: r.url.endswith('/edit') and r.ok, timeout=10000):
                            tab.keyboard.press('Escape')
                        tab.wait_for_function("() => !typeEditor && document.getElementById('thai').value === 'แก้ด้วยปุ่มเอสเคป'")

                        # ------------------------------------------------------------------
                        # 4) Click empty space creates new box; empty -> auto-deleted; non-empty -> saved + Undo/Redo
                        # ------------------------------------------------------------------
                        stage_box = tab.locator('#stage').bounding_box()
                        empty_x = stage_box['x'] + stage_box['width'] * 0.5
                        empty_y = stage_box['y'] + stage_box['height'] * 0.85

                        # Case A: click empty space -> leave empty -> Esc -> auto-deleted!
                        with tab.expect_response(lambda r: r.url.endswith('/add_bubble') and r.ok, timeout=10000):
                            tab.mouse.click(empty_x, empty_y)
                        ta_loc.wait_for(state='visible')
                        self.assertEqual(tab.locator('#overlay .bubble').count(), 3)
                        with tab.expect_response(lambda r: r.url.endswith('/delete_bubbles') and r.ok, timeout=10000):
                            tab.keyboard.press('Escape')
                        tab.wait_for_function("() => !typeEditor && document.querySelectorAll('#overlay .bubble').length === 2")
                        self.assertEqual(tab.evaluate("() => page().bubbles.length"), 2)

                        # Case B: click empty space -> type Thai -> Ctrl+Enter -> persisted + Undo deletes + Redo restores
                        with tab.expect_response(lambda r: r.url.endswith('/add_bubble') and r.ok, timeout=10000):
                            tab.mouse.click(empty_x, empty_y)
                        ta_loc.wait_for(state='visible')
                        tab.keyboard.type('กรอบใหม่บนภาพ')
                        with tab.expect_response(lambda r: r.url.endswith('/edit') and r.ok, timeout=10000):
                            tab.keyboard.press('Control+Enter')
                        tab.wait_for_function("() => !typeEditor && page().bubbles.length === 3")
                        self.assertEqual(tab.evaluate("() => page().bubbles[2].translation"), 'กรอบใหม่บนภาพ')
                        self.assertEqual(tab.locator('#thai').input_value(), 'กรอบใหม่บนภาพ')

                        # Undo deletes newly created bubble
                        with tab.expect_response(lambda r: r.url.endswith('/delete_bubbles') and r.ok, timeout=10000):
                            tab.keyboard.press('Control+KeyZ')
                        tab.wait_for_function("() => page().bubbles.length === 2")

                        # Redo restores newly created bubble with text
                        with tab.expect_response(lambda r: r.url.endswith('/restore_bubbles') and r.ok, timeout=10000):
                            tab.keyboard.press('Control+KeyY')
                        tab.wait_for_function("() => page().bubbles.length === 3")
                        self.assertEqual(tab.evaluate("() => page().bubbles[2].translation"), 'กรอบใหม่บนภาพ')

                        # Exit Type Tool -> zero leftover inline editors / classes
                        tab.keyboard.press('Escape')
                        tab.wait_for_function("() => typeMode === false && document.querySelectorAll('.type-inline-editor').length === 0")
                        self.assertEqual(tab.locator('.bubble.type-editing').count(), 0)

                        browser.close()
                finally:
                    server.should_exit = True
                    th.join(timeout=5)

                self.assertEqual(console_errors, [], f'Console errors: {console_errors}')
                self.assertEqual(page_errors, [], f'Page errors: {page_errors}')

    def test_chromium_type_tool_60fps_perf_720x12000_30bubbles(self):
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            pg = _make_styled_page(tdir, width=720, height=12000, n_bubbles=30)
            jpath = tdir / 'perf_type_30b.json'
            key = 'perf_type_30b'

            with patch.object(studio, 'ROOT', tdir / 'studio_root'), \
                 patch.object(tl_mod, 'presets_config_path', return_value=tdir / 'fp.json'), \
                 patch.object(tl_mod, 'custom_fonts_config_path', return_value=tdir / 'cf.json'), \
                 patch.dict(os.environ, {'MANHWA_DISABLE_BUBBLE_SEG': '1'}):
                studio.save(key, 'Perf Type 30b', [pg], {}, json_path=str(jpath))
                server, th, port = self._start_server()
                console_errors = []
                page_errors = []
                try:
                    with sync_playwright() as p:
                        browser = p.chromium.launch(headless=True)
                        ctx = browser.new_context(viewport={'width': 1366, 'height': 768})
                        tab = ctx.new_page()
                        tab.on('console', lambda m: console_errors.append(m.text) if m.type == 'error' else None)
                        tab.on('pageerror', lambda e: page_errors.append(str(e)))

                        tab.goto(f'http://127.0.0.1:{port}/', wait_until='domcontentloaded')
                        tab.evaluate(f"() => project({key!r}, 'Perf Type 30b')")
                        tab.wait_for_function(
                            "() => !!page() && document.getElementById('art')?.complete && document.querySelectorAll('#overlay .bubble').length === 30",
                            timeout=20000,
                        )

                        # Baseline will-change count BEFORE entering Type Tool (exclude transient #notice toast dot)
                        wc_before = tab.evaluate("""() => Array.from(document.querySelectorAll('*')).filter(el => {
                          if (el.closest('#notice')) return false;
                          const wc = getComputedStyle(el).willChange;
                          return wc && wc !== 'auto';
                        }).length""")

                        # Instrument fetch(/edit) and draw() counts + rAF frame timer
                        tab.evaluate("""() => {
                          window.__editCalls = 0;
                          window.__drawCalls = 0;
                          const origFetch = window.fetch;
                          window.fetch = function(u, o) {
                            if (String(u).includes('/edit')) window.__editCalls++;
                            return origFetch.apply(this, arguments);
                          };
                          const origDraw = window.draw;
                          window.draw = function() {
                            window.__drawCalls++;
                            return origDraw.apply(this, arguments);
                          };
                        }""")

                        # Enter Type Tool (T) and click bubble 0
                        tab.keyboard.press('KeyT')
                        tab.wait_for_function("() => typeMode === true")
                        b0_loc = tab.locator('#overlay .bubble').first
                        b0_loc.scroll_into_view_if_needed()
                        b0_loc.click()
                        tab.locator('.type-inline-editor').wait_for(state='visible')

                        # will-change count while editing in Type Tool MUST NOT increase and ZERO bubbles have will-change!
                        wc_during = tab.evaluate("""() => Array.from(document.querySelectorAll('*')).filter(el => {
                          if (el.closest('#notice')) return false;
                          const wc = getComputedStyle(el).willChange;
                          return wc && wc !== 'auto';
                        }).length""")
                        wc_overlay = tab.evaluate("""() => Array.from(document.querySelectorAll('#overlay, #overlay *')).filter(el => {
                          const wc = getComputedStyle(el).willChange;
                          return wc && wc !== 'auto';
                        }).length""")
                        self.assertEqual(wc_overlay, 0, f'No #overlay bubble or inline editor may set will-change: {wc_overlay}')
                        self.assertLessEqual(wc_during, wc_before, f'will-change increased during Type Tool: {wc_before} -> {wc_during}')
                        self.assertLessEqual(wc_during, 12, f'Too many active will-change elements: {wc_during}')

                        # Type 20 characters in Type Tool measuring per-keystroke frame duration (input + next rAF paint)
                        perf = tab.evaluate("""async () => {
                          const ta = document.querySelector('.type-inline-editor');
                          const chars = Array.from('ทดสอบความลื่น60fpsภาษาไทย');
                          const inputTimes = [];
                          const frameTimes = [];
                          window.__drawCalls = 0;
                          window.__editCalls = 0;
                          for (const ch of chars) {
                            const t0 = performance.now();
                            ta.value += ch;
                            ta.dispatchEvent(new Event('input', { bubbles: true }));
                            const tInput = performance.now() - t0;
                            inputTimes.push(tInput);
                            const fDt = await new Promise(resolve => requestAnimationFrame(() => resolve(performance.now() - t0)));
                            frameTimes.push(fDt);
                          }
                          const avgFrame = frameTimes.reduce((a, b) => a + b, 0) / frameTimes.length;
                          const avgInput = inputTimes.reduce((a, b) => a + b, 0) / inputTimes.length;
                          return {
                            avgInput: +avgInput.toFixed(2),
                            maxInput: +Math.max(...inputTimes).toFixed(2),
                            avgFrame: +avgFrame.toFixed(2),
                            maxFrame: +Math.max(...frameTimes).toFixed(2),
                            drawCalls: window.__drawCalls,
                            editCalls: window.__editCalls,
                            thaiSynced: document.getElementById('thai').value === ta.value,
                          };
                        }""")
                        print('TYPE TOOL 60FPS PERF (720x12000, 30b):', perf, flush=True)

                        self.assertEqual(perf['editCalls'], 0, 'Zero POST /edit allowed during typing')
                        self.assertEqual(perf['drawCalls'], 0, 'Zero full-page draw() allowed during typing')
                        self.assertTrue(perf['thaiSynced'], 'Inspector #thai must stay synced during typing')
                        self.assertLess(perf['avgInput'], 5.0, f'Type Tool input handler too slow: {perf}')
                        self.assertLess(perf['avgFrame'], 16.6, f'Type Tool avg frame exceeded 16.6ms (60fps): {perf}')

                        # Commit with Ctrl+Enter -> exactly 1 /edit, zero draw()
                        with tab.expect_response(lambda r: r.url.endswith('/edit') and r.ok, timeout=10000):
                            tab.keyboard.press('Control+Enter')
                        tab.wait_for_function("() => !typeEditor")
                        self.assertEqual(tab.evaluate("() => window.__editCalls"), 1)
                        self.assertEqual(tab.evaluate("() => window.__drawCalls"), 0)

                        # Exit Type Tool -> will-change count remains <= baseline & zero leaks
                        tab.keyboard.press('Escape')
                        tab.wait_for_function("() => typeMode === false")
                        wc_after = tab.evaluate("""() => Array.from(document.querySelectorAll('*')).filter(el => {
                          if (el.closest('#notice')) return false;
                          const wc = getComputedStyle(el).willChange;
                          return wc && wc !== 'auto';
                        }).length""")
                        self.assertLessEqual(wc_after, wc_before)

                        browser.close()
                finally:
                    server.should_exit = True
                    th.join(timeout=5)

                self.assertEqual(console_errors, [], f'Console errors: {console_errors}')
                self.assertEqual(page_errors, [], f'Page errors: {page_errors}')


if __name__ == '__main__':
    unittest.main()
