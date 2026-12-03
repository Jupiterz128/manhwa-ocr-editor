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
import photopea_export as ppa
import psd_import
import web_api as studio
from manhwa_ocr import Bubble, Page, read_mtp, write_mtp
from text_layout import layout_text
from text_style_sampler import normalize_color_spans, remap_color_spans


class InlineColorSpansUnitTests(unittest.TestCase):
    def test_normalize_color_spans_clamping_override_and_merging(self):
        self.assertEqual(normalize_color_spans([]), [])
        self.assertEqual(normalize_color_spans(None), [])

        # Clamping & dropping empty/invalid spans
        spans = normalize_color_spans([
            {'start': -5, 'end': 3, 'color': '#FF0000'},
            {'start': 5, 'end': 5, 'color': '#00ff00'},
            {'start': 8, 'end': 40, 'color': [0, 128, 255]},
            {'start': 2, 'end': 4, 'color': 'notacolor'},
        ], text_len=12)
        self.assertEqual(spans, [
            {'start': 0, 'end': 3, 'color': '#ff0000'},
            {'start': 8, 'end': 12, 'color': '#0080ff'},
        ])

        # Later overlapping span overrides earlier one; adjacent same-color spans merge
        over = normalize_color_spans([
            {'start': 0, 'end': 8, 'color': '#ff0000'},
            {'start': 3, 'end': 6, 'color': '#0000ff'},
            {'start': 6, 'end': 9, 'color': '#0000ff'},
        ], text_len=12)
        self.assertEqual(over, [
            {'start': 0, 'end': 3, 'color': '#ff0000'},
            {'start': 3, 'end': 9, 'color': '#0000ff'},
        ])

    def test_remap_color_spans_on_text_edit_and_autowrap(self):
        # Prefix insertion shifts span cleanly
        s1 = remap_color_spans([{'start': 4, 'end': 8, 'color': '#ef4444'}], 'คำนี้แดงมาก', 'โอ้คำนี้แดงมาก')
        self.assertEqual(s1, [{'start': 7, 'end': 11, 'color': '#ef4444'}])

        # Text truncation safely clamps and never exceeds len(new_text)
        s2 = remap_color_spans([{'start': 2, 'end': 10, 'color': '#ef4444'}], 'abcdefghij', 'abcd')
        self.assertEqual(s2, [{'start': 2, 'end': 4, 'color': '#ef4444'}])

        # Auto-wrap inserting newline maps word accurately
        old_t = 'สวัสดีครับทุกคน'
        new_t = 'สวัสดีครับ\nทุกคน'
        idx_start = old_t.index('ทุกคน')
        s3 = remap_color_spans([{'start': idx_start, 'end': idx_start + 5, 'color': '#ff0000'}], old_t, new_t)
        self.assertEqual(new_t[s3[0]['start']:s3[0]['end']], 'ทุกคน')

    def test_psd_import_extract_color_spans_from_style_run(self):
        engine_dict = {
            'StyleRun': {
                'RunLengthArray': [6, 3, 7],
                'RunArray': [
                    {'StyleSheet': {'StyleSheetData': {'FillColor': {'Type': 1, 'Values': [1.0, 0.0, 0.0, 0.0]}}}},
                    {'StyleSheet': {'StyleSheetData': {'FillColor': {'Type': 1, 'Values': [1.0, 1.0, 0.0, 0.0]}}}},
                    {'StyleSheet': {'StyleSheetData': {'FillColor': {'Type': 1, 'Values': [1.0, 0.0, 0.0, 0.0]}}}},
                ],
            }
        }
        spans = psd_import._extract_color_spans(engine_dict, {}, 'Hello Red World\r', 'Hello Red World', [0, 0, 0])
        self.assertEqual(spans, [{'start': 6, 'end': 9, 'color': '#ff0000'}])

        # Single-color StyleRun returns [] (zero overhead)
        single = {
            'StyleRun': {
                'RunLengthArray': [16],
                'RunArray': [
                    {'StyleSheet': {'StyleSheetData': {'FillColor': {'Type': 1, 'Values': [1.0, 0.0, 0.0, 0.0]}}}},
                ],
            }
        }
        self.assertEqual(psd_import._extract_color_spans(single, {}, 'Hello Red World\r', 'Hello Red World', [0, 0, 0]), [])

    def test_sqlite_json_mtp_persistence_and_safe_clamping_on_text_edit(self):
        im = Image.new('RGB', (480, 320), 'white')
        b = Bubble(box=[30, 30, 440, 220], text='HI', translation='นี่คือคำสีแดงเด่นมาก', score=0.99)
        b.text_layer = layout_text(im, b)
        disp = b.text_layer['text']
        w_start = disp.index('สีแดง')
        spans = [{'start': w_start, 'end': w_start + len('สีแดง'), 'color': '#ef4444'}]

        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'store'):
            src = Path(tmp) / '01.png'
            im.save(src)
            studio.save('cspan_u', '01.png', [Page(str(src), [b])], {})
            studio.action('cspan_u', 0, 'edit', {'id': b.id, 'color_spans': spans})

            loaded, _ = studio.load('cspan_u')
            self.assertEqual(loaded[0].bubbles[0].text_layer['color_spans'], spans)

            json_dest = Path(tmp) / 'cspan.json'
            studio.save_json_project('cspan_u', {'path': str(json_dest)})
            j_pages, _, _, _ = studio._load_json_project_file(json_dest)
            self.assertEqual(j_pages[0].bubbles[0].text_layer['color_spans'], spans)

            mtp_dest = Path(tmp) / 'cspan.mtp'
            write_mtp(mtp_dest, loaded, {}, threading.Event(), lambda _: None)
            m_pages, _, _ = read_mtp(mtp_dest, threading.Event(), lambda _: None)
            self.assertEqual(m_pages[0].bubbles[0].text_layer['color_spans'], spans)

            # Shortening text via edit safely clamps color_spans without out-of-bounds crash
            studio.action('cspan_u', 0, 'edit', {'id': b.id, 'translation': 'สั้น'})
            after_short, _ = studio.load('cspan_u')
            short_tl = after_short[0].bubbles[0].text_layer
            for sp in short_tl.get('color_spans', []):
                self.assertLessEqual(sp['end'], len(short_tl['text']))

    def test_clean_ui_and_zero_overhead_contracts(self):
        root = Path(__file__).resolve().parent.parent
        html = (root / 'web' / 'index.html').read_text(encoding='utf-8')
        self.assertIn('id="clearColorSpansBtn"', html)
        self.assertIn('ล้างสีเฉพาะคำ', html)

        jsx = (root / 'text_layer_fx.jsx').read_text(encoding='utf-8')
        for token in ('function applyTextColorSpans(', 'Txtt', 'TxtS', 'TxLr', 'data.color_spans'):
            self.assertIn(token, jsx, f'Missing token in text_layer_fx.jsx: {token}')

        js = (root / 'web' / 'studio.js').read_text(encoding='utf-8')
        for token in (
            'function normalizeColorSpans(',
            'function renderFillLabelContent(',
            'function enterInlineSelectMode(',
            'function exitInlineSelectMode(',
            'function applyInlineSpanColor(',
            'function clearBubbleColorSpans(',
            "document.removeEventListener('selectionchange',onInlineSelectionChange)",
        ):
            self.assertIn(token, js, f'Missing token in web/studio.js: {token}')


@unittest.skipUnless(os.getenv('TEST_STUDIO_BROWSER') == '1', 'requires Chromium')
class InlineColorSpansBrowserTests(unittest.TestCase):
    def test_thai_select_tab_alt_click_inline_dblclick_clear_undo_and_zero_overhead(self):
        import uvicorn
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'studio'):
            # Original image has a vivid red swatch (#EE2222) for Tab -> Alt+Click sampling!
            orig_im = Image.new('RGB', (760, 560), '#f8fafc')
            dr = ImageDraw.Draw(orig_im)
            dr.rectangle((40, 380, 220, 520), fill=(238, 34, 34))  # #EE2222 on ORIGINAL
            orig_path = Path(tmp) / 'orig.png'
            orig_im.save(orig_path)

            # Clean image does NOT have that red swatch (white background), proving Tab samples #artOrig!
            clean_im = Image.new('RGB', (760, 560), '#ffffff')
            clean_path = Path(tmp) / 'clean.png'
            clean_im.save(clean_path)

            b1 = Bubble(box=[40, 40, 360, 180], text='ONE', translation='คำธรรมดา สีแดง คำท้าย', score=0.99)
            b2 = Bubble(box=[400, 40, 720, 180], text='TWO', translation='กดดับเบิล คลุมคำนี้ ได้เลย', score=0.99)
            for b in (b1, b2):
                b.text_layer = layout_text(clean_im, b)
                b.text_layer['text'] = b.translation
                b.text_layer['font_size'] = 28

            key = 'cspanbr1'
            studio.save(key, 'orig.png', [Page(str(orig_path), [b1, b2], clean_path=str(clean_path))], {})

            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
                server = uvicorn.Server(uvicorn.Config(studio.app, log_level='warning'))
                thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]})
                thread.start()
                try:
                    while not server.started:
                        time.sleep(0.02)

                    with sync_playwright() as pw:
                        browser = pw.chromium.launch(headless=True)
                        ctx = browser.new_context(viewport={'width': 1366, 'height': 768})
                        page = ctx.new_page()
                        errors = []
                        page.on('pageerror', lambda err: errors.append(str(err)))

                        page.goto(f'http://127.0.0.1:{port}/', wait_until='networkidle')
                        page.evaluate(f"localStorage.clear(); localStorage.setItem('studio-project', {json.dumps(key)})")
                        page.reload(wait_until='networkidle')
                        page.wait_for_selector('.layer-main')
                        page.locator('#views button', has_text='Text').click()
                        page.wait_for_timeout(120)

                        # 1) Zero-overhead check: normal bubble B01 has ZERO child <span> elements & clear button hidden
                        page.locator(f'.layer[data-id="{b1.id}"] .layer-main').click()
                        page.wait_for_timeout(80)
                        zero_chk = page.evaluate(f"""() => {{
                            const fill = document.querySelector('.bubble[data-id="{b1.id}"] .txt-fill');
                            return {{
                                childElems: fill.childElementCount,
                                clearHidden: document.getElementById('clearColorSpansBtn').hidden,
                            }};
                        }}""")
                        self.assertEqual(zero_chk['childElems'], 0)
                        self.assertTrue(zero_chk['clearHidden'])

                        # 2) Way 1: Highlight "สีแดง" in #thai -> press Tab (Original view) -> Alt+Click red swatch (#EE2222) -> Tab back!
                        w_start = b1.translation.index('สีแดง')
                        w_end = w_start + len('สีแดง')
                        page.evaluate(f"""() => {{
                            const ta = document.getElementById('thai');
                            ta.focus();
                            ta.setSelectionRange({w_start}, {w_end});
                            ta.dispatchEvent(new Event('select', {{ bubbles: true }}));
                        }}""")
                        page.wait_for_timeout(60)

                        # Press Tab while #thai has selection -> switches to Compare Original (#artOrig visible)!
                        page.keyboard.press('Tab')
                        page.wait_for_selector('#artOrig.visible')
                        page.wait_for_function("() => document.getElementById('artOrig').complete && document.getElementById('artOrig').naturalWidth === 760")

                        # Alt+Click on the red swatch (x=130, y=450 in image coords)
                        art_box = page.locator('#art').bounding_box()
                        click_x = art_box['x'] + (130.0 / 760.0) * art_box['width']
                        click_y = art_box['y'] + (450.0 / 560.0) * art_box['height']
                        page.keyboard.down('Alt')
                        page.mouse.move(click_x, click_y)
                        page.wait_for_timeout(50)
                        with page.expect_response(lambda r: '/edit' in r.url and r.ok):
                            page.mouse.click(click_x, click_y)
                            page.keyboard.up('Alt')
                        page.wait_for_timeout(100)

                        # Press Tab back to Text view
                        page.keyboard.press('Tab')
                        page.wait_for_timeout(80)

                        # Verify ONLY "สีแดง" is wrapped in .txt-cspan with rgb(238, 34, 34), other words unchanged, & clear button visible!
                        b1_dom = page.evaluate(f"""() => {{
                            const fill = document.querySelector('.bubble[data-id="{b1.id}"] .txt-fill');
                            const spans = Array.from(fill.querySelectorAll('.txt-cspan')).map(s => ({{
                                text: s.textContent,
                                color: s.style.color,
                            }}));
                            return {{
                                fullText: fill.textContent,
                                spans,
                                clearHidden: document.getElementById('clearColorSpansBtn').hidden,
                            }};
                        }}""")
                        self.assertEqual(b1_dom['fullText'], b1.translation)
                        self.assertEqual(b1_dom['spans'], [{'text': 'สีแดง', 'color': 'rgb(238, 34, 34)'}])
                        self.assertFalse(b1_dom['clearHidden'])

                        # 3) Test "ล้างสีเฉพาะคำ" + Ctrl+Z Undo restores it!
                        with page.expect_response(lambda r: '/edit' in r.url and r.ok):
                            page.locator('#clearColorSpansBtn').click()
                        page.wait_for_timeout(80)
                        cleared_chk = page.evaluate(f"""() => ({{
                            childElems: document.querySelector('.bubble[data-id="{b1.id}"] .txt-fill').childElementCount,
                            clearHidden: document.getElementById('clearColorSpansBtn').hidden,
                        }})""")
                        self.assertEqual(cleared_chk['childElems'], 0)
                        self.assertTrue(cleared_chk['clearHidden'])

                        # Undo restores the red word highlight!
                        page.locator('#viewport').click(position={'x': 10, 'y': 10})
                        with page.expect_response(lambda r: '/edit' in r.url and r.ok):
                            page.keyboard.press('Control+z')
                        page.wait_for_timeout(120)
                        restored_spans = page.evaluate(f"""() => Array.from(document.querySelectorAll('.bubble[data-id="{b1.id}"] .txt-cspan')).map(s => s.textContent)""")
                        self.assertEqual(restored_spans, ['สีแดง'])

                        # 4) Way 2: Double-click B02 on canvas (Inline Edit) -> select "คลุมคำนี้" -> pick blue #2288ff -> Esc exits!
                        b2_loc = page.locator(f'.bubble[data-id="{b2.id}"]')
                        b2_loc.dblclick()
                        page.wait_for_selector(f'.bubble[data-id="{b2.id}"].inline-select')

                        b2_start = b2.translation.index('คลุมคำนี้')
                        b2_end = b2_start + len('คลุมคำนี้')
                        page.evaluate(f"""() => {{
                            const fill = document.querySelector('.bubble[data-id="{b2.id}"] .txt-fill');
                            const tn = fill.firstChild;
                            const rng = document.createRange();
                            rng.setStart(tn, {b2_start});
                            rng.setEnd(tn, {b2_end});
                            const sel = window.getSelection();
                            sel.removeAllRanges();
                            sel.addRange(rng);
                            document.dispatchEvent(new Event('selectionchange'));
                        }}""")
                        page.wait_for_timeout(60)

                        with page.expect_response(lambda r: '/edit' in r.url and r.ok):
                            page.locator('#ink').fill('#2288ff')
                            page.locator('#ink').dispatch_event('input')
                            page.locator('#ink').dispatch_event('change')
                        page.wait_for_timeout(100)

                        # Press Esc to exit Inline Edit mode cleanly
                        page.keyboard.press('Escape')
                        page.wait_for_timeout(60)
                        self.assertEqual(page.locator('.bubble.inline-select').count(), 0)

                        b2_spans = page.evaluate(f"""() => Array.from(document.querySelectorAll('.bubble[data-id="{b2.id}"] .txt-cspan')).map(s => ({{text: s.textContent, color: s.style.color}}))""")
                        self.assertEqual(b2_spans, [{'text': 'คลุมคำนี้', 'color': 'rgb(34, 136, 255)'}])

                        # Reload page -> both B01 and B02 keep their exact inline colors!
                        page.reload(wait_until='networkidle')
                        page.wait_for_selector('.layer-main')
                        page.locator('#views button', has_text='Text').click()
                        page.wait_for_timeout(120)
                        reloaded_b1 = page.evaluate(f"""() => Array.from(document.querySelectorAll('.bubble[data-id="{b1.id}"] .txt-cspan')).map(s => s.textContent)""")
                        reloaded_b2 = page.evaluate(f"""() => Array.from(document.querySelectorAll('.bubble[data-id="{b2.id}"] .txt-cspan')).map(s => s.textContent)""")
                        self.assertEqual(reloaded_b1, ['สีแดง'])
                        self.assertEqual(reloaded_b2, ['คลุมคำนี้'])

                        self.assertEqual(errors, [], f'Browser JS errors: {errors}')
                        browser.close()
                finally:
                    server.should_exit = True
                    thread.join(timeout=5)


@unittest.skipUnless(os.getenv('TEST_PHOTOPEA_LIVE') == '1', 'requires live Photopea access')
class InlineColorSpansLivePsdTests(unittest.TestCase):
    def test_live_photopea_single_text_layer_txtt_multi_color_and_reimport(self):
        from psd_tools import PSDImage

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            im = Image.new('RGB', (720, 480), '#ffffff')
            img_path = root / 'txtt_page.png'
            im.save(img_path, compress_level=1)

            txt1 = 'พลัง สีแดง และ สีฟ้า สุดยอด'
            r_start = txt1.index('สีแดง')
            b_start = txt1.index('สีฟ้า')

            b1 = Bubble(box=[40, 40, 680, 200], text='MULTI', translation=txt1, score=0.99)
            b1.text_layer = layout_text(im, b1)
            b1.text_layer['text'] = txt1
            b1.text_layer['font_size'] = 34
            b1.text_layer['color'] = [0, 0, 0]
            b1.text_layer['color_spans'] = [
                {'start': r_start, 'end': r_start + len('สีแดง'), 'color': '#ee2222'},
                {'start': b_start, 'end': b_start + len('สีฟ้า'), 'color': '#1166ff'},
            ]
            b1.text_layer['stroke'] = {'enabled': True, 'color': [255, 255, 255], 'size': 3, 'position': 'outside', 'opacity': 100, 'blend_mode': 'Normal'}
            b1.text_layer['outer_glow'] = {'enabled': True, 'color': '#ffdd00', 'blend_mode': 'screen', 'opacity': 75, 'spread': 10, 'size': 12}
            b1.text_layer['manual_effects'] = True

            # Normal single-color bubble (fast path untouched!)
            b2 = Bubble(box=[40, 260, 680, 400], text='PLAIN', translation='ข้อความสีเดียวปกติ', score=0.99)
            b2.text_layer = layout_text(im, b2)
            b2.text_layer['text'] = 'ข้อความสีเดียวปกติ'
            b2.text_layer['font_size'] = 30
            b2.text_layer['color'] = [20, 20, 20]

            page = Page(path=str(img_path), bubbles=[b1, b2])
            out_psd = root / 'inline_colors.psd'
            rep = ppa.export_psd_photopea(im, page, out_psd, include_text=True, timeout_ms=120_000)
            self.assertTrue(rep.get('ok'))
            self.assertTrue(out_psd.is_file())

            # Inspect exported PSD with psd-tools
            psd = PSDImage.open(str(out_psd))
            type_layers = [l for l in psd.descendants() if l.kind == 'type']
            # Exactly 2 TypeLayers total (1 single layer for B01, 1 for B02 — NEVER split!)
            self.assertEqual(len(type_layers), 2)

            l_b1 = next(l for l in type_layers if b1.id in l.name)
            sr = l_b1.engine_dict['StyleRun']
            self.assertGreaterEqual(len(sr['RunArray']), 5)
            # Verify live FX preserved alongside multi-color Txtt
            eff_names = {e.name for e in l_b1.effects if e.enabled}
            self.assertTrue({'Stroke', 'OuterGlow'}.issubset(eff_names), f'Missing FX on multi-color layer: {eff_names}')

            # Re-import with psd_import and confirm exact inline color spans & 1:1 font size!
            reimp = psd_import.import_psd_file(out_psd, root / 'reimp')
            rb1 = next(b for b in reimp.bubbles if 'สีแดง' in b.translation)
            rb2 = next(b for b in reimp.bubbles if 'สีเดียวปกติ' in b.translation)
            self.assertAlmostEqual(float(rb1.text_layer['font_size']), 34.0, delta=0.5)
            self.assertEqual(rb1.text_layer['color_spans'], [
                {'start': r_start, 'end': r_start + len('สีแดง'), 'color': '#ee2222'},
                {'start': b_start, 'end': b_start + len('สีฟ้า'), 'color': '#1166ff'},
            ])
            self.assertEqual(rb2.text_layer['color_spans'], [])


if __name__ == '__main__':
    unittest.main()
