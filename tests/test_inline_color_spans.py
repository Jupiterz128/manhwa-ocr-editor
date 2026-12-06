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
        self.assertIn('ล้างสไตล์เฉพาะคำ', html)

        jsx = (root / 'text_layer_fx.jsx').read_text(encoding='utf-8')
        for token in ('function applyTextColorSpans(', 'Txtt', 'TxtS', 'TxLr', 'data.color_spans', 'sp.size', 'sp.font_ps', '72.0 / docRes'):
            self.assertIn(token, jsx, f'Missing token in text_layer_fx.jsx: {token}')

        js = (root / 'web' / 'studio.js').read_text(encoding='utf-8')
        for token in (
            'function normalizeColorSpans(',
            'function renderFillLabelContent(',
            'function renderLayoutMirrorContent(',
            'function enterInlineSelectMode(',
            'function exitInlineSelectMode(',
            'function applyInlineSpanColor(',
            'function applyInlineSpanFont(',
            'function applyInlineSpanSize(',
            'function clearBubbleColorSpans(',
            'function restoreInlineDomSelection(',
            "document.removeEventListener('selectionchange',onInlineSelectionChange)",
        ):
            self.assertIn(token, js, f'Missing token in web/studio.js: {token}')

    def test_normalize_and_remap_mixed_color_size_font_spans(self):
        # Overlapping color, size, and font compose cleanly without clobbering unrelated properties
        composed = normalize_color_spans([
            {'start': 0, 'end': 10, 'color': '#ff0000'},
            {'start': 3, 'end': 12, 'size': 64},
            {'start': 5, 'end': 9, 'font': 'TF PHETAI'},
        ], text_len=15)
        self.assertEqual(composed, [
            {'start': 0, 'end': 3, 'color': '#ff0000'},
            {'start': 3, 'end': 5, 'color': '#ff0000', 'size': 64},
            {'start': 5, 'end': 9, 'color': '#ff0000', 'size': 64, 'font': 'TF PHETAI'},
            {'start': 9, 'end': 10, 'color': '#ff0000', 'size': 64},
            {'start': 10, 'end': 12, 'size': 64},
        ])

        # Explicitly clearing one property (None) preserves the other properties on the same range
        after_clear_size = normalize_color_spans([
            *composed,
            {'start': 5, 'end': 9, 'size': None},
        ], text_len=15)
        seg_mid = next(s for s in after_clear_size if s['start'] == 5 and s['end'] == 9)
        self.assertEqual(seg_mid, {'start': 5, 'end': 9, 'color': '#ff0000', 'font': 'TF PHETAI'})

        # Remapping preserves color, size, and font on prefix edit and auto-wrap
        old_t = 'สวัสดี คำใหญ่ ฟอนต์สวย'
        new_t = 'โอ้ สวัสดี คำใหญ่ ฟอนต์สวย'
        s_big = old_t.index('คำใหญ่')
        s_fnt = old_t.index('ฟอนต์สวย')
        orig = [
            {'start': s_big, 'end': s_big + len('คำใหญ่'), 'size': 64, 'color': '#ee2222'},
            {'start': s_fnt, 'end': s_fnt + len('ฟอนต์สวย'), 'font': 'TF PHETAI'},
        ]
        remapped = remap_color_spans(orig, old_t, new_t)
        self.assertEqual(new_t[remapped[0]['start']:remapped[0]['end']], 'คำใหญ่')
        self.assertEqual(remapped[0]['size'], 64)
        self.assertEqual(remapped[0]['color'], '#ee2222')
        self.assertEqual(new_t[remapped[1]['start']:remapped[1]['end']], 'ฟอนต์สวย')
        self.assertEqual(remapped[1]['font'], 'TF PHETAI')

    def test_psd_import_extract_font_and_size_spans_from_style_run(self):
        # Text: "ปกติ ใหญ่ ฟอนต์ ♥ จบ\r"
        # Runs: "ปกติ " (5), "ใหญ่" (4, size 64, red), " " (1), "ฟอนต์" (5, TF PHETAI, blue), " " (1), "♥" (1, SegoeUISymbol), " จบ\r" (4)
        raw_txt = 'ปกติ ใหญ่ ฟอนต์ ♥ จบ\r'
        clean_txt = 'ปกติ ใหญ่ ฟอนต์ ♥ จบ'
        resource_dict = {
            'FontSet': [
                {'Name': 'THSarabunNew-Bold'},
                {'Name': 'TFPhethai'},
                {'Name': 'SegoeUISymbol'},
            ]
        }
        engine_dict = {
            'StyleRun': {
                'RunLengthArray': [5, 4, 1, 5, 1, 1, 4],
                'RunArray': [
                    {'StyleSheet': {'StyleSheetData': {'Font': 0, 'FontSize': 42.0, 'FillColor': {'Type': 1, 'Values': [1.0, 0.0, 0.0, 0.0]}}}},
                    {'StyleSheet': {'StyleSheetData': {'Font': 0, 'FontSize': 64.0, 'FillColor': {'Type': 1, 'Values': [1.0, 1.0, 0.0, 0.0]}}}},
                    {'StyleSheet': {'StyleSheetData': {'Font': 0, 'FontSize': 42.0, 'FillColor': {'Type': 1, 'Values': [1.0, 0.0, 0.0, 0.0]}}}},
                    {'StyleSheet': {'StyleSheetData': {'Font': 1, 'FontSize': 42.0, 'FillColor': {'Type': 1, 'Values': [1.0, 0.0, 0.0, 1.0]}}}},
                    {'StyleSheet': {'StyleSheetData': {'Font': 0, 'FontSize': 42.0, 'FillColor': {'Type': 1, 'Values': [1.0, 0.0, 0.0, 0.0]}}}},
                    {'StyleSheet': {'StyleSheetData': {'Font': 2, 'FontSize': 42.0, 'FillColor': {'Type': 1, 'Values': [1.0, 0.0, 0.0, 0.0]}}}},
                    {'StyleSheet': {'StyleSheetData': {'Font': 0, 'FontSize': 42.0, 'FillColor': {'Type': 1, 'Values': [1.0, 0.0, 0.0, 0.0]}}}},
                ],
            }
        }
        dom = psd_import._dominant_style_sheet(engine_dict, resource_dict)
        self.assertEqual(dom['Font'], 0)
        self.assertEqual(float(dom['FontSize']), 42.0)

        spans = psd_import._extract_color_spans(
            engine_dict,
            resource_dict,
            raw_txt,
            clean_txt,
            [0, 0, 0],
            base_font_size=42.0,
            base_font_choice='TH Sarabun New Bold',
            scale_y=1.0,
        )
        # Note: SegoeUISymbol on '♥' must NOT pollute inline spans!
        self.assertEqual(spans, [
            {'start': 5, 'end': 9, 'color': '#ff0000', 'size': 64},
            {'start': 10, 'end': 15, 'color': '#0000ff', 'font': 'TF PHETAI'},
        ])

    def test_sqlite_json_mtp_persistence_with_mixed_style_spans(self):
        im = Image.new('RGB', (560, 320), 'white')
        txt = 'ปกติ ใหญ่ ฟอนต์ สีแดง'
        b = Bubble(box=[30, 30, 520, 220], text='MIX', translation=txt, score=0.99)
        b.text_layer = layout_text(im, b)
        b.text_layer['text'] = txt
        b.text_layer['font_size'] = 42
        i_big = txt.index('ใหญ่')
        i_fnt = txt.index('ฟอนต์')
        i_red = txt.index('สีแดง')
        spans = [
            {'start': i_big, 'end': i_big + len('ใหญ่'), 'size': 64},
            {'start': i_fnt, 'end': i_fnt + len('ฟอนต์'), 'font': 'TF PHETAI'},
            {'start': i_red, 'end': i_red + len('สีแดง'), 'color': '#ef4444'},
        ]

        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'store'):
            src = Path(tmp) / '01.png'
            im.save(src)
            studio.save('mspan_u', '01.png', [Page(str(src), [b])], {})
            studio.action('mspan_u', 0, 'edit', {'id': b.id, 'color_spans': spans})

            loaded, _ = studio.load('mspan_u')
            self.assertEqual(loaded[0].bubbles[0].text_layer['color_spans'], spans)

            json_dest = Path(tmp) / 'mspan.json'
            studio.save_json_project('mspan_u', {'path': str(json_dest)})
            j_pages, _, _, _ = studio._load_json_project_file(json_dest)
            self.assertEqual(j_pages[0].bubbles[0].text_layer['color_spans'], spans)

            mtp_dest = Path(tmp) / 'mspan.mtp'
            write_mtp(mtp_dest, loaded, {}, threading.Event(), lambda _: None)
            m_pages, _, _ = read_mtp(mtp_dest, threading.Event(), lambda _: None)
            self.assertEqual(m_pages[0].bubbles[0].text_layer['color_spans'], spans)

    def test_jpg_export_mixed_size_font_color_and_all_4_fx(self):
        import numpy as np
        from text_layout import render_rich_text_tile

        txt = 'ปกติ ใหญ่ ฟอนต์ ♥'
        i_big = txt.index('ใหญ่')
        i_fnt = txt.index('ฟอนต์')
        base_layer = {
            'text': txt,
            'font_size': 36,
            'font_choice': 'TH Sarabun New Bold',
            'alignment': 'center',
            'color': [15, 15, 15],
            'box': [40.0, 60.0, 680.0, 260.0],
        }
        plain_tile = render_rich_text_tile(dict(base_layer))
        self.assertIsNotNone(plain_tile)

        mixed_layer = dict(base_layer, color_spans=[
            {'start': i_big, 'end': i_big + len('ใหญ่'), 'size': 68, 'color': '#ee2222'},
            {'start': i_fnt, 'end': i_fnt + len('ฟอนต์'), 'font': 'TF PHETAI', 'color': '#1166ff'},
        ])
        mixed_tile = render_rich_text_tile(mixed_layer)
        self.assertIsNotNone(mixed_tile)
        # Mixed 68px run must produce a visibly taller glyph tile than 36px plain text
        self.assertGreater(mixed_tile.height, plain_tile.height + 12)
        arr = np.asarray(mixed_tile)
        opaque = arr[:, :, 3] > 128
        has_red = bool(((arr[:, :, 0] > 200) & (arr[:, :, 1] < 60) & (arr[:, :, 2] < 60) & opaque).any())
        has_blue = bool(((arr[:, :, 2] > 200) & (arr[:, :, 0] < 60) & opaque).any())
        self.assertTrue(has_red, 'Expected red inline color pixels in JPG tile')
        self.assertTrue(has_blue, 'Expected blue inline color pixels in JPG tile')

        # Also test full render_page_for_jpg with ALL 4 FX enabled (Stroke, Color Overlay, Gradient, Outer Glow)
        im = Image.new('RGB', (720, 320), '#202632')
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / 'pg.png'
            im.save(src)
            b = Bubble(box=[40, 40, 680, 260], text='MIXFX', translation=txt, score=0.99)
            b.text_layer = layout_text(im, b)
            b.text_layer.update(
                text=txt,
                font_size=36,
                font_choice='TH Sarabun New Bold',
                color=[20, 20, 20],
                color_spans=mixed_layer['color_spans'],
                stroke={'enabled': True, 'color': [255, 255, 255], 'size': 3, 'position': 'outside', 'opacity': 100, 'blend_mode': 'Normal'},
                color_overlay={'enabled': True, 'color': '#ffaa00', 'blend_mode': 'normal', 'opacity': 25},
                gradient={'enabled': False},
                outer_glow={'enabled': True, 'color': '#ffee44', 'blend_mode': 'screen', 'opacity': 75, 'spread': 10, 'size': 12},
                manual_effects=True,
            )
            pg = Page(path=str(src), bubbles=[b])
            jpg_im = studio.render_page_for_jpg(pg, include_overlays=True)
            self.assertEqual(jpg_im.size, (720, 320))
            self.assertEqual(jpg_im.mode, 'RGB')
            # Gradient Overlay enabled variant must also render cleanly without error
            b.text_layer['gradient'] = {
                'enabled': True,
                'start_color': [255, 230, 80],
                'end_color': [240, 60, 40],
                'stops': [{'pos': 0, 'color': '#FFE650'}, {'pos': 100, 'color': '#F03C28'}],
                'angle': 90,
                'scale': 100,
                'opacity': 100,
                'reverse': False,
                'style': 'linear',
                'blend_mode': 'normal',
                'align_with_layer': True,
            }
            jpg_grad = studio.render_page_for_jpg(pg, include_overlays=True)
            self.assertEqual(jpg_grad.size, (720, 320))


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
                        page.keyboard.press('v')
                        page.locator('#textBar').wait_for(state='visible')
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

    def test_inline_size_and_font_controls_clear_undo_redo_and_zero_overhead(self):
        import uvicorn
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, 'ROOT', Path(tmp) / 'studio'):
            im = Image.new('RGB', (820, 560), '#ffffff')
            img_path = Path(tmp) / 'page.png'
            im.save(img_path)

            txt1 = 'ปกติ คำใหญ่ คำฟอนต์ สีแดง'
            txt2 = 'ข้อความธรรมดา ดับเบิลคลิก ได้เลย'
            b1 = Bubble(box=[40, 40, 760, 220], text='MIX', translation=txt1, score=0.99, font_choice='TH Sarabun New Bold')
            b2 = Bubble(box=[40, 280, 760, 440], text='PLAIN', translation=txt2, score=0.99, font_choice='TH Sarabun New Bold')
            for b in (b1, b2):
                b.text_layer = layout_text(im, b)
                b.text_layer['text'] = b.translation
                b.text_layer['font_size'] = 42
                b.text_layer['color'] = [0, 0, 0]

            key = 'mspanbr2'
            studio.save(key, 'page.png', [Page(str(img_path), [b1, b2])], {})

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

                        page.locator(f'.layer[data-id="{b1.id}"] .layer-main').click()
                        page.wait_for_timeout(80)
                        page.keyboard.press('v')
                        page.locator('#textBar').wait_for(state='visible')
                        page.wait_for_timeout(80)

                        # 0) Zero-overhead check on both bubbles initially
                        zero_chk = page.evaluate(f"""() => ({{
                            b1Children: document.querySelector('.bubble[data-id="{b1.id}"] .txt-fill').childElementCount,
                            b2Children: document.querySelector('.bubble[data-id="{b2.id}"] .txt-fill').childElementCount,
                            clearHidden: document.getElementById('clearColorSpansBtn').hidden,
                            clearText: document.getElementById('clearColorSpansBtn').textContent.trim(),
                        }})""")
                        self.assertEqual(zero_chk['b1Children'], 0)
                        self.assertEqual(zero_chk['b2Children'], 0)
                        self.assertTrue(zero_chk['clearHidden'])
                        self.assertEqual(zero_chk['clearText'], 'ล้างสไตล์เฉพาะคำ')

                        # 1) Highlight "คำใหญ่" in #thai -> change size 42px -> 64px via #tbSize, then + to 65, - to 64
                        s_big = txt1.index('คำใหญ่')
                        e_big = s_big + len('คำใหญ่')
                        page.evaluate(f"""() => {{
                            const ta = document.getElementById('thai');
                            ta.focus();
                            ta.setSelectionRange({s_big}, {e_big});
                            ta.dispatchEvent(new Event('select', {{ bubbles: true }}));
                        }}""")
                        page.wait_for_timeout(60)
                        with page.expect_response(lambda r: '/edit' in r.url and r.ok):
                            page.locator('#tbSize').focus()
                            page.locator('#tbSize').fill('64')
                            page.locator('#tbSize').dispatch_event('change')
                        page.wait_for_timeout(80)

                        # Test + button increments inline span from 64 -> 65, then - back to 64
                        with page.expect_response(lambda r: '/edit' in r.url and r.ok):
                            page.locator('#tbSizeInc').click()
                        page.wait_for_timeout(60)
                        sz_65 = page.evaluate(f"""() => document.querySelector('.bubble[data-id="{b1.id}"] .txt-cspan')?.dataset.spanSize""")
                        self.assertEqual(sz_65, '65')
                        with page.expect_response(lambda r: '/edit' in r.url and r.ok):
                            page.locator('#tbSizeDec').click()
                        page.wait_for_timeout(60)

                        # 2) Highlight "คำฟอนต์" in #thai -> pick "TF PHETAI" in #tbFont dropdown
                        s_fnt = txt1.index('คำฟอนต์')
                        e_fnt = s_fnt + len('คำฟอนต์')
                        page.evaluate(f"""() => {{
                            const ta = document.getElementById('thai');
                            ta.focus();
                            ta.setSelectionRange({s_fnt}, {e_fnt});
                            ta.dispatchEvent(new Event('select', {{ bubbles: true }}));
                        }}""")
                        page.wait_for_timeout(60)
                        with page.expect_response(lambda r: '/edit' in r.url and r.ok):
                            page.locator('#tbFont').select_option('TF PHETAI')
                        page.wait_for_timeout(80)

                        # 3) Highlight "สีแดง" in #thai -> pick red #ee2222
                        s_red = txt1.index('สีแดง')
                        e_red = s_red + len('สีแดง')
                        page.evaluate(f"""() => {{
                            const ta = document.getElementById('thai');
                            ta.focus();
                            ta.setSelectionRange({s_red}, {e_red});
                            ta.dispatchEvent(new Event('select', {{ bubbles: true }}));
                        }}""")
                        page.wait_for_timeout(60)
                        with page.expect_response(lambda r: '/edit' in r.url and r.ok):
                            page.locator('#ink').fill('#ee2222')
                            page.locator('#ink').dispatch_event('input')
                            page.locator('#ink').dispatch_event('change')
                        page.wait_for_timeout(80)

                        # Verify DOM preview on B01 + stroke/glow mirror + zero overhead on B02!
                        dom_chk = page.evaluate(f"""() => {{
                            const b1Fill = document.querySelector('.bubble[data-id="{b1.id}"] .txt-fill');
                            const b1Stroke = document.querySelector('.bubble[data-id="{b1.id}"] .txt-stroke');
                            const b2Fill = document.querySelector('.bubble[data-id="{b2.id}"] .txt-fill');
                            const spans = Array.from(b1Fill.querySelectorAll('.txt-cspan')).map(s => ({{
                                text: s.textContent,
                                size: s.dataset.spanSize || '',
                                font: s.dataset.spanFont || '',
                                color: s.style.color || '',
                            }}));
                            return {{
                                spans,
                                strokeMirrorCount: b1Stroke.querySelectorAll('.txt-lspan').length,
                                b2Children: b2Fill.childElementCount,
                                clearHidden: document.getElementById('clearColorSpansBtn').hidden,
                            }};
                        }}""")
                        self.assertEqual(dom_chk['spans'], [
                            {'text': 'คำใหญ่', 'size': '64', 'font': '', 'color': ''},
                            {'text': 'คำฟอนต์', 'size': '', 'font': 'TF PHETAI', 'color': ''},
                            {'text': 'สีแดง', 'size': '', 'font': '', 'color': 'rgb(238, 34, 34)'},
                        ])
                        self.assertEqual(dom_chk['strokeMirrorCount'], 2)
                        self.assertEqual(dom_chk['b2Children'], 0)
                        self.assertFalse(dom_chk['clearHidden'])

                        # 4) Test "ล้างสไตล์เฉพาะคำ" -> Ctrl+Z (Undo) -> Ctrl+Y (Redo) -> Ctrl+Z (Undo)
                        with page.expect_response(lambda r: '/edit' in r.url and r.ok):
                            page.locator('#clearColorSpansBtn').click()
                        page.wait_for_timeout(80)
                        after_clear = page.evaluate(f"""() => ({{
                            children: document.querySelector('.bubble[data-id="{b1.id}"] .txt-fill').childElementCount,
                            clearHidden: document.getElementById('clearColorSpansBtn').hidden,
                        }})""")
                        self.assertEqual(after_clear['children'], 0)
                        self.assertTrue(after_clear['clearHidden'])

                        page.locator('#viewport').click(position={'x': 10, 'y': 10})
                        with page.expect_response(lambda r: '/edit' in r.url and r.ok):
                            page.keyboard.press('Control+z')
                        page.wait_for_timeout(120)
                        restored = page.evaluate(f"""() => Array.from(document.querySelectorAll('.bubble[data-id="{b1.id}"] .txt-cspan')).map(s => s.textContent)""")
                        self.assertEqual(restored, ['คำใหญ่', 'คำฟอนต์', 'สีแดง'])

                        with page.expect_response(lambda r: '/edit' in r.url and r.ok):
                            page.keyboard.press('Control+y')
                        page.wait_for_timeout(120)
                        redone = page.evaluate(f"""() => document.querySelector('.bubble[data-id="{b1.id}"] .txt-fill').childElementCount""")
                        self.assertEqual(redone, 0)

                        with page.expect_response(lambda r: '/edit' in r.url and r.ok):
                            page.keyboard.press('Control+z')
                        page.wait_for_timeout(120)

                        # 5) Double-click B02 on canvas -> select "ดับเบิลคลิก" -> change font via #font AND size via #tbSizeInc without losing selection!
                        page.locator(f'.bubble[data-id="{b2.id}"]').dblclick()
                        page.wait_for_selector(f'.bubble[data-id="{b2.id}"].inline-select')
                        s_dbl = txt2.index('ดับเบิลคลิก')
                        e_dbl = s_dbl + len('ดับเบิลคลิก')
                        page.evaluate(f"""() => {{
                            const fill = document.querySelector('.bubble[data-id="{b2.id}"] .txt-fill');
                            const tn = fill.firstChild;
                            const rng = document.createRange();
                            rng.setStart(tn, {s_dbl});
                            rng.setEnd(tn, {e_dbl});
                            const sel = window.getSelection();
                            sel.removeAllRanges();
                            sel.addRange(rng);
                            document.dispatchEvent(new Event('selectionchange'));
                        }}""")
                        page.wait_for_timeout(60)
                        # mousedown on #font preserves inline selection, then change font to TF PHETAI
                        with page.expect_response(lambda r: '/edit' in r.url and r.ok):
                            page.locator('#font').dispatch_event('mousedown')
                            page.locator('#font').select_option('TF PHETAI')
                        page.wait_for_timeout(80)
                        # Immediately click + on #tbSizeInc: selection must STILL be active on "ดับเบิลคลิก"!
                        with page.expect_response(lambda r: '/edit' in r.url and r.ok):
                            page.locator('#tbSizeInc').click()
                        page.wait_for_timeout(80)
                        page.keyboard.press('Escape')
                        page.wait_for_timeout(60)

                        b2_spans = page.evaluate(f"""() => Array.from(document.querySelectorAll('.bubble[data-id="{b2.id}"] .txt-cspan')).map(s => ({{
                            text: s.textContent,
                            font: s.dataset.spanFont || '',
                            size: s.dataset.spanSize || '',
                        }}))""")
                        self.assertEqual(b2_spans, [{'text': 'ดับเบิลคลิก', 'font': 'TF PHETAI', 'size': '43'}])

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

    def test_live_photopea_single_text_layer_mixed_font_size_color_heart_and_reimport(self):
        import struct
        from psd_tools import PSDImage
        from psd_tools.api.layers import PixelLayer
        from psd_tools.constants import Resource
        from psd_tools.psd.image_resources import ImageResource

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            im = Image.new('RGB', (760, 480), '#ffffff')
            img_path = root / 'mixed_txtt.png'
            im.save(img_path, compress_level=1)

            txt1 = 'ปกติ คำใหญ่ คำฟอนต์ ♥ จบ'
            i_big = txt1.index('คำใหญ่')
            i_fnt = txt1.index('คำฟอนต์')

            b1 = Bubble(box=[30, 30, 730, 240], text='MIXED', translation=txt1, score=0.99, font_choice='TH Sarabun New Bold')
            b1.text_layer = layout_text(im, b1)
            b1.text_layer['text'] = txt1
            b1.text_layer['font_size'] = 42
            b1.text_layer['font_choice'] = 'TH Sarabun New Bold'
            b1.text_layer['color'] = [0, 0, 0]
            b1.text_layer['color_spans'] = [
                {'start': i_big, 'end': i_big + len('คำใหญ่'), 'size': 64, 'color': '#ee2222'},
                {'start': i_fnt, 'end': i_fnt + len('คำฟอนต์'), 'font': 'TF PHETAI', 'color': '#1166ff'},
            ]
            b1.text_layer['stroke'] = {'enabled': True, 'color': [255, 255, 255], 'size': 3, 'position': 'outside', 'opacity': 100, 'blend_mode': 'Normal'}
            b1.text_layer['outer_glow'] = {'enabled': True, 'color': '#ffdd00', 'blend_mode': 'screen', 'opacity': 75, 'spread': 10, 'size': 12}
            b1.text_layer['manual_effects'] = True

            # Test BOTH 72 DPI standard export AND 300 DPI source-PSD round-trip!
            page_72 = Page(path=str(img_path), bubbles=[b1])
            out_psd_72 = root / 'mixed_72dpi.psd'
            rep72 = ppa.export_psd_photopea(im, page_72, out_psd_72, include_text=True, timeout_ms=120_000)
            self.assertTrue(rep72.get('ok'))
            self.assertTrue(out_psd_72.is_file())
            loaded_lower = [f.lower() for f in rep72.get('loaded_fonts', [])]
            self.assertTrue(any('phethai' in f for f in loaded_lower), f'Inline font not auto-loaded into Photopea: {loaded_lower}')
            self.assertTrue(any('seguisym' in f for f in loaded_lower), f'Heart fallback font not loaded: {loaded_lower}')

            psd72 = PSDImage.open(str(out_psd_72))
            type_layers = [l for l in psd72.descendants() if l.kind == 'type']
            self.assertEqual(len(type_layers), 1, 'Mixed style bubble MUST remain ONE single editable TypeLayer')
            l1 = type_layers[0]
            sr = l1.engine_dict['StyleRun']
            font_names = [str(f.get('Name', '')).strip("'") for f in l1.resource_dict.get('FontSet', [])]
            run_sizes = [round(float(r['StyleSheet']['StyleSheetData'].get('FontSize', 0)), 1) for r in sr['RunArray']]
            run_fonts = [font_names[int(r['StyleSheet']['StyleSheetData'].get('Font', 0))] for r in sr['RunArray']]
            self.assertIn(42.0, run_sizes, f'Expected 42px base run in StyleRun: {run_sizes}')
            self.assertIn(64.0, run_sizes, f'Expected 64px inline run in StyleRun: {run_sizes}')
            self.assertTrue(any('THSarabun' in fn for fn in run_fonts), f'Missing base font in runs: {run_fonts}')
            self.assertTrue(any('TFPhethai' in fn for fn in run_fonts), f'Missing TF PHETAI in runs: {run_fonts}')
            self.assertTrue(any('SegoeUISymbol' in fn for fn in run_fonts), f'Missing SegoeUISymbol fallback on heart: {run_fonts}')
            eff_names = {e.name for e in l1.effects if e.enabled}
            self.assertTrue({'Stroke', 'OuterGlow'}.issubset(eff_names), f'Missing FX: {eff_names}')

            # Re-import 72 DPI PSD and verify 100% round-trip accuracy!
            reimp72 = psd_import.import_psd_file(out_psd_72, root / 'reimp72')
            rb1 = reimp72.bubbles[0]
            self.assertAlmostEqual(float(rb1.text_layer['font_size']), 42.0, delta=0.5)
            self.assertEqual(rb1.font_choice, 'TH Sarabun New Bold')
            self.assertEqual(rb1.text_layer['color_spans'], [
                {'start': i_big, 'end': i_big + len('คำใหญ่'), 'color': '#ee2222', 'size': 64},
                {'start': i_fnt, 'end': i_fnt + len('คำฟอนต์'), 'color': '#1166ff', 'font': 'TF PHETAI'},
            ])

            # Now verify 300 DPI source PSD round-trip keeps exact 42px & 64px sizes 1:1!
            src_300 = root / 'src_300dpi.psd'
            psd_src = PSDImage.new('RGB', im.size)
            h_fixed = int(300 * 65536)
            res_bytes = struct.pack('>IHHIHH', h_fixed, 1, 2, h_fixed, 1, 2)
            psd_src.image_resources[Resource.RESOLUTION_INFO] = ImageResource(
                key=Resource.RESOLUTION_INFO, name='', data=res_bytes
            )
            lyr_in = PixelLayer.frompil(im, psd_src, name='inpaint', top=0, left=0)
            lyr_in.visible = True
            psd_src.append(lyr_in)
            psd_src.save(str(src_300))

            page_300 = Page(path=str(img_path), bubbles=[b1], source_psd_path=str(src_300), inpaint_layer_name='inpaint')
            out_psd_300 = root / 'mixed_300dpi.psd'
            rep300 = ppa.export_psd_photopea(im, page_300, out_psd_300, include_text=True, timeout_ms=120_000)
            self.assertTrue(rep300.get('ok'))
            reimp300 = psd_import.import_psd_file(out_psd_300, root / 'reimp300')
            rb300 = reimp300.bubbles[0]
            self.assertAlmostEqual(float(rb300.text_layer['font_size']), 42.0, delta=0.5)
            self.assertEqual(rb300.text_layer['color_spans'], [
                {'start': i_big, 'end': i_big + len('คำใหญ่'), 'color': '#ee2222', 'size': 64},
                {'start': i_fnt, 'end': i_fnt + len('คำฟอนต์'), 'color': '#1166ff', 'font': 'TF PHETAI'},
            ])


if __name__ == '__main__':
    unittest.main()
