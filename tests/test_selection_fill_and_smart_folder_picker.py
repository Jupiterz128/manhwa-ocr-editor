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

from fastapi import HTTPException
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import web_api as studio
from manhwa_ocr import Bubble, Page
from text_layout import all_font_choices, layout_text


class SelectionFillAndSmartFolderUnitTests(unittest.TestCase):
    def test_contracts_selection_fill_and_smart_folder_picker(self):
        root = Path(__file__).resolve().parent.parent
        html = (root / 'web' / 'index.html').read_text(encoding='utf-8')
        css = (root / 'web' / 'studio.css').read_text(encoding='utf-8')
        js = (root / 'web' / 'studio.js').read_text(encoding='utf-8')

        # Part 1: Selection Fill contracts (no extra toolbar buttons)
        self.assertNotIn('toggleSelectionFill', html, 'Selection Fill must not add buttons to main bars')
        self.assertIn('body.no-selection-fill', css)
        self.assertIn('background:transparent!important', css)
        for token in (
            "SELECTION_FILL_KEY='manhwa_show_selection_fill'",
            'function applySelectionFillSetting(',
            "document.body.classList.toggle('no-selection-fill',!showSelectionFill)",
            "sfInput.id='toggleSelectionFill'",
            'toggleSelectionFill:[',
        ):
            self.assertIn(token, js, f'Missing Selection Fill token in studio.js: {token}')

        # Part 2: Smart Folder Picker contracts
        for token in (
            'id="libFolderSelect"',
            'class="lib-folder-trigger"',
            'id="libFolderPopover"',
            'id="libFolderSearch"',
            'id="libFolderSortBtn"',
            'id="libFolderList"',
        ):
            self.assertIn(token, html, f'Missing Smart Folder Picker token in index.html: {token}')

        for token in (
            '.lib-folder-trigger',
            '.lib-folder-popover',
            '.lib-fp-item',
            '.lib-fp-hl',
            '.lib-fp-pin',
        ):
            self.assertIn(token, css, f'Missing Smart Folder Picker token in studio.css: {token}')

        for token in (
            "LIB_FOLDER_SORT_KEY='manhwa_lib_folder_sort'",
            'TH_EN_COLLATOR=new Intl.Collator(',
            'function openLibFolderPopover(',
            'function closeLibFolderPopover(',
            'function togglePinLibraryFolder(',
            'function buildHighlightedTextNode(',
            'compositionstart',
            'compositionend',
        ):
            self.assertIn(token, js, f'Missing Smart Folder Picker token in studio.js: {token}')

    def test_style_library_backward_compat_and_folder_pin_recent_rename_api(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib_file = Path(tmp) / 'style_library.json'
            # Legacy style_library.json without pinned / pinned_folders / recent_folders
            legacy_payload = {
                'version': 1,
                'folders': [
                    {'id': 'fld_old1', 'name': 'Solo Leveling', 'created_at': 1000},
                    {'id': 'fld_old2', 'name': 'เกิดใหม่เป็นสไลม์', 'created_at': 1001},
                ],
                'styles': [
                    {
                        'id': 'sty_old1',
                        'folder_id': 'fld_old1',
                        'name': 'สไตล์เดิม',
                        'include_fx': True,
                        'color': [255, 255, 255],
                        'created_at': 1002,
                    }
                ],
                'swatches': [],
                'assets': [],
            }
            lib_file.write_text(json.dumps(legacy_payload, ensure_ascii=False), encoding='utf-8')

            with patch.object(studio, 'STYLE_LIBRARY_PATH', lib_file):
                loaded = studio.api_get_library()
                self.assertEqual(len(loaded['folders']), 2)
                self.assertEqual(loaded['pinned_folders'], [])
                self.assertEqual(loaded['recent_folders'], [])
                self.assertFalse(loaded['folders'][0]['pinned'])

                # Pin fld_old2
                r_pin = studio.api_update_library_folder('fld_old2', {'pinned': True})
                self.assertTrue(r_pin['folder']['pinned'])
                self.assertEqual(r_pin['library']['pinned_folders'], ['fld_old2'])

                # Touch recent order
                studio.api_update_library_folder('fld_old1', {'touch_recent': True})
                r_rec = studio.api_update_library_folder('fld_old2', {'touch_recent': True})
                self.assertEqual(r_rec['library']['recent_folders'][:2], ['fld_old2', 'fld_old1'])

                # Rename fld_old1
                r_ren = studio.api_update_library_folder('fld_old1', {'name': 'Solo Leveling S2'})
                self.assertEqual(r_ren['folder']['name'], 'Solo Leveling S2')

                # Duplicate rename rejected
                with self.assertRaises(HTTPException) as dup_ctx:
                    studio.api_update_library_folder('fld_old1', {'name': 'เกิดใหม่เป็นสไลม์'})
                self.assertEqual(dup_ctx.exception.status_code, 400)

                # Delete pinned folder cleans pinned_folders and recent_folders automatically
                r_del = studio.api_delete_library_folder('fld_old2')
                self.assertNotIn('fld_old2', r_del['library']['pinned_folders'])
                self.assertNotIn('fld_old2', r_del['library']['recent_folders'])
                self.assertEqual(r_del['library']['recent_folders'], ['fld_old1'])

                # Reload from disk confirms atomic persistence
                reloaded = studio.load_style_library()
                self.assertEqual(reloaded['folders'][0]['name'], 'Solo Leveling S2')
                self.assertEqual(reloaded['pinned_folders'], [])
                self.assertEqual(reloaded['recent_folders'], ['fld_old1'])


@unittest.skipUnless(os.getenv('TEST_STUDIO_BROWSER') == '1', 'requires Chromium')
class SelectionFillAndSmartFolderBrowserTests(unittest.TestCase):
    def test_selection_fill_and_smart_folder_picker_e2e(self):
        import uvicorn
        from playwright.sync_api import sync_playwright

        fonts = all_font_choices()
        font_a = fonts[0]

        with tempfile.TemporaryDirectory() as tmp:
            lib_file = Path(tmp) / 'ManhwaOCREditor' / 'style_library.json'
            with patch.object(studio, 'ROOT', Path(tmp) / 'studio'), \
                 patch.object(studio, 'STYLE_LIBRARY_PATH', lib_file):
                im = Image.new('RGB', (800, 680), '#1f2937')
                dr = ImageDraw.Draw(im)
                boxes = [
                    [120, 120, 420, 260],
                    [460, 120, 740, 260],
                ]
                for bx in boxes:
                    dr.rounded_rectangle(bx, radius=18, fill='#ffffff', outline='#0f172a', width=3)
                img_path = Path(tmp) / 'ux_page.png'
                im.save(img_path)

                b1 = Bubble(box=boxes[0], text='Hello', translation='สวัสดีครับ', score=0.99, font_choice=font_a)
                b2 = Bubble(box=boxes[1], text='World', translation='ทดสอบกรอบสอง', score=0.99, font_choice=font_a)
                for b in (b1, b2):
                    b.text_layer = layout_text(im, b, font_choice=font_a)
                    b.text_layer['font_size'] = 30

                key = 'ux_sf_fp_1'
                studio.save(key, 'ux_page.png', [Page(str(img_path), [b1, b2])], {})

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
                            page_errors = []
                            console_errors = []
                            page.on('pageerror', lambda err: page_errors.append(str(err)))
                            page.on(
                                'console',
                                lambda msg: console_errors.append(msg.text)
                                if msg.type == 'error' else None,
                            )

                            page.goto(f'http://127.0.0.1:{port}/', wait_until='networkidle')
                            page.evaluate(f"localStorage.clear(); localStorage.setItem('studio-project', {json.dumps(key)})")
                            page.reload(wait_until='networkidle')
                            page.wait_for_selector('.layer-main')
                            page.wait_for_timeout(120)

                            # =================================================================
                            # PART 1: Selection Fill toggle (Settings Modal + Pure CSS + Reload + Ctrl+K)
                            # =================================================================
                            # First verify in Original view (has .badge "B01 · เลือกอยู่") + mark DOM node to prove Pure CSS (no draw())
                            before_orig = page.evaluate(f"""() => {{
                                const b = document.querySelector('.bubble[data-id="{b1.id}"]');
                                b.__sameNodeMarker = 'KEEP_ME_ORIG';
                                const cs = getComputedStyle(b);
                                const badge = b.querySelector('.badge');
                                return {{
                                    hasNoFillClass: document.body.classList.contains('no-selection-fill'),
                                    bg: cs.backgroundColor,
                                    borderWidth: parseFloat(cs.borderTopWidth),
                                    badgeText: badge?.textContent || '',
                                }};
                            }}""")
                            self.assertFalse(before_orig['hasNoFillClass'])
                            self.assertNotEqual(before_orig['bg'], 'rgba(0, 0, 0, 0)')
                            self.assertIn('B01', before_orig['badgeText'])
                            self.assertIn('เลือกอยู่', before_orig['badgeText'])

                            # Open ⚙ Settings -> turn OFF Selection Fill
                            page.locator('#settingsBtn').click()
                            page.locator('#settingsModal').wait_for(state='visible')
                            sf_toggle = page.locator('#toggleSelectionFill')
                            self.assertTrue(sf_toggle.is_checked())
                            sf_toggle.click()
                            self.assertFalse(sf_toggle.is_checked())
                            self.assertEqual(page.locator('#selectionFillStatus').text_content().strip(), 'ปิด')
                            page.locator('#close').click()
                            page.wait_for_timeout(80)

                            after_orig = page.evaluate(f"""() => {{
                                const b = document.querySelector('.bubble[data-id="{b1.id}"]');
                                const cs = getComputedStyle(b);
                                const badge = b.querySelector('.badge');
                                return {{
                                    sameNode: b.__sameNodeMarker === 'KEEP_ME_ORIG',
                                    hasNoFillClass: document.body.classList.contains('no-selection-fill'),
                                    lsVal: localStorage.getItem('manhwa_show_selection_fill'),
                                    bg: cs.backgroundColor,
                                    borderWidth: parseFloat(cs.borderTopWidth),
                                    borderColor: cs.borderTopColor,
                                    badgeVisible: badge ? getComputedStyle(badge).display !== 'none' : false,
                                    badgeText: badge?.textContent || '',
                                }};
                            }}""")
                            self.assertTrue(after_orig['sameNode'], 'Toggling Selection Fill must be Pure CSS (no full draw())')
                            self.assertTrue(after_orig['hasNoFillClass'])
                            self.assertEqual(after_orig['lsVal'], '0')
                            self.assertEqual(after_orig['bg'], 'rgba(0, 0, 0, 0)')
                            self.assertGreaterEqual(after_orig['borderWidth'], 2.0)
                            self.assertNotEqual(after_orig['borderColor'], 'rgba(0, 0, 0, 0)')
                            self.assertTrue(after_orig['badgeVisible'])
                            self.assertIn('เลือกอยู่', after_orig['badgeText'])

                            # Now switch to Text view + Move mode -> verify transparent fill, border, 8 handles, 4 rot-zones
                            page.locator('#views button', has_text='Text').click()
                            page.locator('button[data-cmd="move"]').click()
                            page.wait_for_timeout(100)

                            after_off = page.evaluate(f"""() => {{
                                const b = document.querySelector('.bubble[data-id="{b1.id}"]');
                                const cs = getComputedStyle(b);
                                const h0 = b.querySelector('.handle');
                                const r0 = b.querySelector('.rot-zone');
                                return {{
                                    bg: cs.backgroundColor,
                                    borderWidth: parseFloat(cs.borderTopWidth),
                                    borderColor: cs.borderTopColor,
                                    handleCount: b.querySelectorAll('.handle').length,
                                    handleVisible: h0 ? getComputedStyle(h0).display !== 'none' : false,
                                    rotCount: b.querySelectorAll('.rot-zone').length,
                                    rotVisible: r0 ? getComputedStyle(r0).display !== 'none' : false,
                                }};
                            }}""")
                            self.assertEqual(after_off['bg'], 'rgba(0, 0, 0, 0)')
                            self.assertGreaterEqual(after_off['borderWidth'], 2.0)
                            self.assertNotEqual(after_off['borderColor'], 'rgba(0, 0, 0, 0)')
                            self.assertEqual(after_off['handleCount'], 8)
                            self.assertTrue(after_off['handleVisible'])
                            self.assertEqual(after_off['rotCount'], 4)
                            self.assertTrue(after_off['rotVisible'])

                            # Multi-select B01 + B02 -> both selected bubbles must also have transparent fill
                            page.locator(f'.layer[data-id="{b2.id}"] .layer-main').click(modifiers=['Control'])
                            page.wait_for_timeout(60)
                            multi_bgs = page.evaluate("""() =>
                                Array.from(document.querySelectorAll('#overlay .bubble.selected'))
                                    .map(el => getComputedStyle(el).backgroundColor)
                            """)
                            self.assertEqual(len(multi_bgs), 2)
                            self.assertEqual(multi_bgs, ['rgba(0, 0, 0, 0)', 'rgba(0, 0, 0, 0)'])

                            # Back to single select B01 -> verify drag move, resize handle, and rotate zone STILL work!
                            page.locator(f'.layer[data-id="{b1.id}"] .layer-main').click()
                            page.wait_for_timeout(60)
                            b1_box_before = page.locator(f'.bubble[data-id="{b1.id}"]').bounding_box()
                            cx = b1_box_before['x'] + b1_box_before['width'] / 2
                            cy = b1_box_before['y'] + b1_box_before['height'] / 2
                            page.mouse.move(cx, cy)
                            page.mouse.down()
                            page.mouse.move(cx + 30, cy + 20, steps=6)
                            page.mouse.up()
                            page.wait_for_timeout(120)
                            b1_box_moved = page.locator(f'.bubble[data-id="{b1.id}"]').bounding_box()
                            self.assertGreater(b1_box_moved['x'], b1_box_before['x'] + 10)

                            # Resize via SE handle
                            se_box = page.locator(f'.bubble[data-id="{b1.id}"] .handle[data-handle="se"]').bounding_box()
                            page.mouse.move(se_box['x'] + se_box['width'] / 2, se_box['y'] + se_box['height'] / 2)
                            page.mouse.down()
                            page.mouse.move(se_box['x'] + 35, se_box['y'] + 25, steps=6)
                            page.mouse.up()
                            page.wait_for_timeout(120)
                            b1_box_resized = page.locator(f'.bubble[data-id="{b1.id}"]').bounding_box()
                            self.assertGreater(b1_box_resized['width'], b1_box_moved['width'] + 10)

                            # Rotate via NE rot-zone
                            rot_box = page.locator(f'.bubble[data-id="{b1.id}"] .rot-zone[data-rot="ne"]').bounding_box()
                            rx = rot_box['x'] + rot_box['width'] / 2
                            ry = rot_box['y'] + rot_box['height'] / 2
                            page.mouse.move(rx, ry)
                            page.mouse.down()
                            page.mouse.move(rx + 25, ry + 40, steps=6)
                            page.mouse.up()
                            page.wait_for_timeout(120)
                            rot_val = float(page.locator('#rotation').input_value() or '0')
                            self.assertNotEqual(round(rot_val), 0, 'Rotation handle must still work when Selection Fill is OFF')

                            # Reload -> Selection Fill OFF persists across reload!
                            page.reload(wait_until='networkidle')
                            page.wait_for_selector('.layer-main')
                            page.locator('#views button', has_text='Text').click()
                            page.wait_for_timeout(80)
                            reloaded_sel = page.evaluate(f"""() => {{
                                const b = document.querySelector('.bubble[data-id="{b1.id}"]');
                                return {{
                                    hasNoFillClass: document.body.classList.contains('no-selection-fill'),
                                    bg: getComputedStyle(b).backgroundColor,
                                }};
                            }}""")
                            self.assertTrue(reloaded_sel['hasNoFillClass'])
                            self.assertEqual(reloaded_sel['bg'], 'rgba(0, 0, 0, 0)')

                            # Command Palette (Ctrl+K) toggles Selection Fill back ON
                            page.keyboard.press('Control+k')
                            page.wait_for_selector('#dialog[open] input')
                            page.locator('#dialog input').fill('Selection Fill')
                            page.wait_for_timeout(50)
                            page.keyboard.press('Enter')
                            page.wait_for_timeout(80)
                            toggled_back = page.evaluate(f"""() => {{
                                const b = document.querySelector('.bubble[data-id="{b1.id}"]');
                                return {{
                                    hasNoFillClass: document.body.classList.contains('no-selection-fill'),
                                    lsVal: localStorage.getItem('manhwa_show_selection_fill'),
                                    bg: getComputedStyle(b).backgroundColor,
                                }};
                            }}""")
                            self.assertFalse(toggled_back['hasNoFillClass'])
                            self.assertEqual(toggled_back['lsVal'], '1')
                            self.assertNotEqual(toggled_back['bg'], 'rgba(0, 0, 0, 0)')

                            # =================================================================
                            # PART 2: Smart Folder Picker in ★ คลังสไตล์
                            # =================================================================
                            page.locator('#leftTabLibrary').click()
                            page.wait_for_selector('#leftPaneLibrary:not([hidden])')

                            # Create 5 folders (Thai + English) via API / UI and 2 styles so badges show counts
                            folder_names = [
                                'Solo Leveling',
                                'Omniscient Reader',
                                'เกิดใหม่เป็นสไลม์',
                                'ตำนานจอมยุทธ์',
                                'มังงะสายบู๊',
                            ]
                            created_ids = {}
                            for fname in folder_names:
                                page.locator('#libAddFolderBtn').click()
                                page.wait_for_selector('#libFolderNameInput')
                                page.locator('#libFolderNameInput').fill(fname)
                                with page.expect_response(lambda r: '/api/library/folders' in r.url and r.ok) as resp_info:
                                    page.locator('#libFolderCreateConfirm').click()
                                data = resp_info.value.json()
                                created_ids[fname] = data['folder']['id']
                                page.wait_for_timeout(50)

                            # Save a style into current folder ("มังงะสายบู๊")
                            page.locator('#libSaveStyleBtn').click()
                            page.wait_for_selector('#libSaveName')
                            page.locator('#libSaveName').fill('สไตล์บู๊เดือด')
                            with page.expect_response(lambda r: '/api/library/styles' in r.url and r.ok):
                                page.locator('#libSaveConfirm').click()
                            page.wait_for_timeout(80)

                            # Open Smart Folder Picker -> verify auto-focus on search input
                            page.locator('#libFolderSelect').click()
                            page.wait_for_selector('#libFolderPopover:not([hidden])')
                            focused_id = page.evaluate('document.activeElement?.id || ""')
                            self.assertEqual(focused_id, 'libFolderSearch', 'Search input must auto-focus on popover open')

                            # Type single-key Canvas shortcut letters ('t', 'v', 'o', 'e', 'n', 'b', 'j') -> MUST NOT trigger canvas modes!
                            page.keyboard.type('tvoenbj')
                            page.wait_for_timeout(60)
                            shortcut_guard = page.evaluate("""() => ({
                                typeMode: document.getElementById('viewport').classList.contains('type-mode'),
                                brushEditing: document.body.classList.contains('brush-editing'),
                                eraserEditing: document.body.classList.contains('eraser-editing'),
                                maskEditing: document.body.classList.contains('mask-editing'),
                                dialogOpen: document.getElementById('dialog').open,
                                popoverOpen: !document.getElementById('libFolderPopover').hidden,
                                searchVal: document.getElementById('libFolderSearch').value,
                            })""")
                            self.assertFalse(shortcut_guard['typeMode'])
                            self.assertFalse(shortcut_guard['brushEditing'])
                            self.assertFalse(shortcut_guard['eraserEditing'])
                            self.assertFalse(shortcut_guard['maskEditing'])
                            self.assertFalse(shortcut_guard['dialogOpen'])
                            self.assertTrue(shortcut_guard['popoverOpen'])
                            self.assertEqual(shortcut_guard['searchVal'], 'tvoenbj')

                            # Clear & test English case-insensitive search + highlight + Enter select
                            page.locator('#libFolderSearchClear').click()
                            page.keyboard.type('solo')
                            page.wait_for_timeout(50)
                            en_search = page.evaluate("""() => {
                                const items = Array.from(document.querySelectorAll('#libFolderList .lib-fp-item'));
                                const hls = Array.from(document.querySelectorAll('#libFolderList mark.lib-fp-hl')).map(m => m.textContent);
                                return {
                                    names: items.map(i => i.querySelector('.lib-fp-name')?.textContent),
                                    highlights: hls,
                                };
                            }""")
                            self.assertEqual(en_search['names'], ['Solo Leveling'])
                            self.assertEqual(en_search['highlights'], ['Solo'])

                            with page.expect_response(lambda r: '/api/library/folders/' in r.url and r.request.method == 'PATCH' and r.ok):
                                page.keyboard.press('Enter')
                            page.wait_for_timeout(60)
                            self.assertTrue(page.locator('#libFolderPopover').is_hidden())
                            self.assertEqual(page.locator('#libFolderLabel').text_content().strip(), 'Solo Leveling')

                            # Open again -> Thai search + IME guard + Enter select
                            page.locator('#libFolderSelect').click()
                            page.wait_for_selector('#libFolderPopover:not([hidden])')
                            # Simulate IME compositionstart -> Enter must NOT close popover
                            page.evaluate("""() => {
                                const inp = document.getElementById('libFolderSearch');
                                inp.dispatchEvent(new CompositionEvent('compositionstart', { data: '' }));
                                inp.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', isComposing: true, bubbles: true }));
                            }""")
                            self.assertFalse(page.locator('#libFolderPopover').is_hidden())
                            page.evaluate("""() => {
                                const inp = document.getElementById('libFolderSearch');
                                inp.value = 'เกิดใหม่';
                                inp.dispatchEvent(new CompositionEvent('compositionend', { data: 'เกิดใหม่' }));
                            }""")
                            page.wait_for_timeout(50)
                            th_search = page.evaluate("""() => ({
                                names: Array.from(document.querySelectorAll('#libFolderList .lib-fp-item .lib-fp-name')).map(n => n.textContent),
                                highlights: Array.from(document.querySelectorAll('#libFolderList mark.lib-fp-hl')).map(m => m.textContent),
                            })""")
                            self.assertEqual(th_search['names'], ['เกิดใหม่เป็นสไลม์'])
                            self.assertEqual(th_search['highlights'], ['เกิดใหม่'])

                            with page.expect_response(lambda r: '/api/library/folders/' in r.url and r.request.method == 'PATCH' and r.ok):
                                page.keyboard.press('Enter')
                            page.wait_for_timeout(60)
                            self.assertEqual(page.locator('#libFolderLabel').text_content().strip(), 'เกิดใหม่เป็นสไลม์')

                            # Select 2 more folders so we have a clear Recent history:
                            # Order of selections: Solo Leveling -> เกิดใหม่เป็นสไลม์ -> Omniscient Reader -> ตำนานจอมยุทธ์
                            for target_name in ('Omniscient Reader', 'ตำนานจอมยุทธ์'):
                                page.locator('#libFolderSelect').click()
                                page.wait_for_selector('#libFolderPopover:not([hidden])')
                                page.locator('#libFolderSearch').fill(target_name)
                                page.wait_for_timeout(40)
                                with page.expect_response(lambda r: '/api/library/folders/' in r.url and r.request.method == 'PATCH' and r.ok):
                                    page.keyboard.press('Enter')
                                page.wait_for_timeout(60)

                            # Open popover -> Pin "ตำนานจอมยุทธ์" (★)
                            page.locator('#libFolderSelect').click()
                            page.wait_for_selector('#libFolderPopover:not([hidden])')
                            pin_id = created_ids['ตำนานจอมยุทธ์']
                            with page.expect_response(lambda r: f'/api/library/folders/{pin_id}' in r.url and r.request.method == 'PATCH' and r.ok):
                                page.locator(f'#libFolderList button.lib-fp-pin[data-pin-folder-id="{pin_id}"]').first.click()
                            page.wait_for_timeout(80)

                            # Verify sections: All -> ★ ปักหมุด (ตำนานจอมยุทธ์) -> 🕒 ใช้ล่าสุด (3 non-pinned!) -> 📁 เรื่องทั้งหมด (A-Z/ก-ฮ)
                            sec_check = page.evaluate("""() => {
                                const groups = Array.from(document.querySelectorAll('#libFolderList .lib-fp-group')).map(g => g.textContent.trim());
                                const pinned = Array.from(document.querySelectorAll('#libFolderList .lib-fp-item[data-section="pinned"] .lib-fp-name')).map(n => n.textContent);
                                const recent = Array.from(document.querySelectorAll('#libFolderList .lib-fp-item[data-section="recent"] .lib-fp-name')).map(n => n.textContent);
                                const allAlpha = Array.from(document.querySelectorAll('#libFolderList .lib-fp-item[data-section="all"] .lib-fp-name')).map(n => n.textContent);
                                return { groups, pinned, recent, allAlpha };
                            }""")
                            self.assertEqual(
                                sec_check['groups'],
                                ['★ ปักหมุด (ทำประจำ)', '🕒 ใช้ล่าสุด', '📁 เรื่องทั้งหมด (A–Z / ก–ฮ)'],
                            )
                            self.assertEqual(sec_check['pinned'], ['ตำนานจอมยุทธ์'])
                            self.assertEqual(len(sec_check['recent']), 3)
                            self.assertEqual(
                                sec_check['recent'],
                                ['Omniscient Reader', 'เกิดใหม่เป็นสไลม์', 'Solo Leveling'],
                            )
                            self.assertNotIn('ตำนานจอมยุทธ์', sec_check['recent'])
                            self.assertEqual(sec_check['allAlpha'][0], 'ทุกเรื่อง (ทั้งหมด)')

                            # Test Sort Mode toggle ("ปักหมุด + ล่าสุด" <-> "A–Z / ก–ฮ")
                            page.locator('#libFolderSortBtn').click()
                            page.wait_for_timeout(50)
                            self.assertEqual(page.locator('#libFolderSortBtn').text_content().strip(), 'A–Z / ก–ฮ')
                            alpha_groups = page.evaluate("""() =>
                                Array.from(document.querySelectorAll('#libFolderList .lib-fp-group')).map(g => g.textContent.trim())
                            """)
                            self.assertEqual(alpha_groups, ['📁 เรื่องทั้งหมด (A–Z / ก–ฮ)'])

                            # Toggle back to "ปักหมุด + ล่าสุด"
                            page.locator('#libFolderSortBtn').click()
                            page.wait_for_timeout(50)
                            self.assertEqual(page.locator('#libFolderSortBtn').text_content().strip(), 'ปักหมุด + ล่าสุด')

                            # ArrowDown + Escape navigation
                            page.keyboard.press('ArrowDown')
                            page.wait_for_timeout(30)
                            page.keyboard.press('Escape')
                            page.wait_for_timeout(50)
                            self.assertTrue(page.locator('#libFolderPopover').is_hidden())

                            # Verify Save Style Modal dropdown syncs Pinned + Recent optgroups!
                            page.locator('#libSaveStyleBtn').click()
                            page.wait_for_selector('#libSaveFolder')
                            modal_groups = page.evaluate("""() =>
                                Array.from(document.querySelectorAll('#libSaveFolder optgroup')).map(og => og.label)
                            """)
                            self.assertIn('★ ปักหมุด (ทำประจำ)', modal_groups)
                            self.assertIn('🕒 ใช้ล่าสุด', modal_groups)
                            self.assertEqual(page.locator('#libSaveFolder').input_value(), pin_id)
                            page.locator('#close').click()
                            page.wait_for_timeout(50)

                            # Reload page -> verify Pin (★) and Recent (3) persist from style_library.json!
                            page.reload(wait_until='networkidle')
                            page.wait_for_selector('#leftPaneLibrary:not([hidden])')
                            page.wait_for_timeout(120)
                            self.assertEqual(page.locator('#libFolderLabel').text_content().strip(), 'ตำนานจอมยุทธ์')
                            page.locator('#libFolderSelect').click()
                            page.wait_for_selector('#libFolderPopover:not([hidden])')
                            reloaded_sec = page.evaluate("""() => ({
                                pinned: Array.from(document.querySelectorAll('#libFolderList .lib-fp-item[data-section="pinned"] .lib-fp-name')).map(n => n.textContent),
                                recent: Array.from(document.querySelectorAll('#libFolderList .lib-fp-item[data-section="recent"] .lib-fp-name')).map(n => n.textContent),
                            })""")
                            self.assertEqual(reloaded_sec['pinned'], ['ตำนานจอมยุทธ์'])
                            self.assertEqual(
                                reloaded_sec['recent'],
                                ['Omniscient Reader', 'เกิดใหม่เป็นสไลม์', 'Solo Leveling'],
                            )

                            # =================================================================
                            # PART 3: Responsive check (1280x720, 1366x768, 1920x1080) + 60fps
                            # =================================================================
                            for vw, vh in ((1280, 720), (1366, 768), (1920, 1080)):
                                page.set_viewport_size({'width': vw, 'height': vh})
                                page.wait_for_timeout(80)
                                resp = page.evaluate("""() => {
                                    const pop = document.getElementById('libFolderPopover');
                                    const bar = document.querySelector('.lib-folder-bar');
                                    const left = document.getElementById('left');
                                    const pr = pop.getBoundingClientRect();
                                    const br = bar.getBoundingClientRect();
                                    const lr = left.getBoundingClientRect();
                                    return {
                                        docOverflow: document.documentElement.scrollWidth > window.innerWidth + 1,
                                        leftOverflow: left.scrollWidth > left.clientWidth + 1,
                                        barFitsOneLine: br.height <= 36 && br.right <= lr.right + 2,
                                        popInViewport: pr.left >= 0 && pr.top >= 0 && pr.right <= window.innerWidth + 1 && pr.bottom <= window.innerHeight + 1,
                                        popWidth: pr.width,
                                        popHeight: pr.height,
                                    };
                                }""")
                                self.assertFalse(resp['docOverflow'], f'Horizontal overflow at {vw}x{vh}')
                                self.assertFalse(resp['leftOverflow'], f'#left overflow at {vw}x{vh}')
                                self.assertTrue(resp['barFitsOneLine'], f'.lib-folder-bar did not fit 1 line at {vw}x{vh}')
                                self.assertTrue(resp['popInViewport'], f'Popover clipped off-screen at {vw}x{vh}: {resp}')
                                self.assertGreaterEqual(resp['popWidth'], 200)
                                self.assertGreaterEqual(resp['popHeight'], 120)

                            page.keyboard.press('Escape')

                            # 60fps micro-benchmark: toggle Selection Fill 20x & measure average frame budget
                            perf = page.evaluate("""() => new Promise(resolve => {
                                const t0 = performance.now();
                                for (let i = 0; i < 20; i++) {
                                    applySelectionFillSetting(i % 2 === 0, false);
                                }
                                const toggleMs = performance.now() - t0;
                                const frames = [];
                                let last = performance.now();
                                function tick(now) {
                                    frames.push(now - last);
                                    last = now;
                                    if (frames.length >= 12) {
                                        const sorted = [...frames].sort((a, b) => a - b);
                                        resolve({
                                            toggle20Ms: toggleMs,
                                            medianFrameMs: sorted[Math.floor(sorted.length / 2)],
                                        });
                                    } else {
                                        requestAnimationFrame(tick);
                                    }
                                }
                                requestAnimationFrame(tick);
                            })""")
                            self.assertLess(perf['toggle20Ms'], 50.0, f'Selection Fill CSS toggle too slow: {perf}')
                            self.assertLess(perf['medianFrameMs'], 40.0, f'Frame pacing degraded: {perf}')

                            self.assertEqual(page_errors, [], f'Page errors: {page_errors}')
                            self.assertEqual(console_errors, [], f'Console errors: {console_errors}')
                            browser.close()
                    finally:
                        server.should_exit = True
                        thread.join(timeout=5)


if __name__ == '__main__':
    unittest.main()
