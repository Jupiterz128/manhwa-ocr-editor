import copy
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import photoshop_export as pe
import text_layout as tl
import web_api as studio
from bubble_cleaner import encode_patch
from manhwa_ocr import Bubble, Page
from text_layout import FONT_CHOICES, FONT_NAME, is_current, layout_text, resolve_font


def _make_canvas(width=640, height=480):
    image = Image.new('RGB', (width, height), '#d8e0e8')
    draw = ImageDraw.Draw(image)
    draw.ellipse((20, 20, 300, 220), fill='white', outline='black', width=3)
    draw.ellipse((340, 20, 620, 220), fill='white', outline='black', width=3)
    draw.ellipse((20, 250, 300, 460), fill='white', outline='black', width=3)
    draw.ellipse((340, 250, 620, 460), fill='white', outline='black', width=3)
    return image


def _find_alt_font():
    for name in FONT_CHOICES:
        if name == FONT_NAME:
            continue
        try:
            resolve_font(name)
            return name
        except Exception:
            continue
    return None


@unittest.skipUnless(os.name == 'nt', 'Windows text shaping')
class PsdExportUnlockTests(unittest.TestCase):
    def test_a_export_page_with_some_empty_bubbles_skips_empty_layers(self):
        image = _make_canvas()
        b_text = Bubble([20, 20, 300, 220], text='Hello', translation='สวัสดีครับ', id='has_text')
        b_empty = Bubble([340, 20, 620, 220], text='Skip 1', translation='', id='empty_1')
        b_spaces = Bubble([20, 250, 300, 460], text='Skip 2', translation='   \n\t  ', id='spaces_2')
        # Even a bubble whose translation was cleared while stale text_layer lingered must skip cleanly.
        b_cleared = Bubble([340, 250, 620, 460], text='Cleared', translation='   ', id='cleared_3')
        b_cleared.text_layer = {'text': 'เก่า', 'translation': 'เก่า', 'box': [360, 270, 500, 320]}
        b_text.text_layer = layout_text(image, b_text)
        page = Page('01.png', [b_text, b_empty, b_spaces, b_cleared])

        captured_jobs = []

        def fake_photopea_export(self_session, job, cancel=None):
            captured_jobs.append(copy.deepcopy(job))
            Path(job['output']).write_bytes(b'8BPS-partial-photopea')
            return {'ok': True, 'backend': 'photopea', 'clean_layers': len(job['patches']), 'text_layers': job['texts']}

        def fake_photoshop_run(script, cancel=None):
            folder = Path(script).parent
            text = Path(script).read_text(encoding='utf-8-sig')
            self.assertIn('"has_text"', text)
            self.assertNotIn('"empty_1"', text)
            self.assertNotIn('"spaces_2"', text)
            self.assertNotIn('"cleared_3"', text)
            (folder / 'result.psd').write_bytes(b'8BPS-partial-photoshop')
            (folder / 'report.json').write_text('{"ok":true,"clean_layers":0,"text_layers":[{"id":"has_text"}]}', encoding='utf-8')

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Photopea channel
            pp_out = root / 'partial_photopea.psd'
            with patch.object(pe.PhotopeaSession, 'start', return_value=None), \
                 patch.object(pe.PhotopeaSession, 'close', return_value=None), \
                 patch.object(pe.PhotopeaSession, 'export_job', new=fake_photopea_export):
                report_pp = pe.export_psd(image, page, pp_out, backend='photopea')
            self.assertTrue(pp_out.is_file())
            self.assertEqual(pp_out.read_bytes()[:4], b'8BPS')
            self.assertEqual([t['id'] for t in captured_jobs[-1]['texts']], ['has_text'])
            self.assertEqual(len(report_pp['text_layers']), 1)

            # Photoshop channel
            ps_out = root / 'partial_photoshop.psd'
            with patch('photoshop_export.photoshop_progid', return_value='Photoshop.Application'), \
                 patch('photoshop_export.run_script', side_effect=fake_photoshop_run):
                report_ps = pe.export_psd(image, page, ps_out, backend='photoshop')
            self.assertTrue(ps_out.is_file())
            self.assertEqual(ps_out.read_bytes()[:4], b'8BPS')
            self.assertEqual(len(report_ps['text_layers']), 1)

    def test_b_export_page_with_no_text_at_all_produces_valid_8bps_psd_with_image_layers(self):
        image = _make_canvas(320, 240)
        patch_img = Image.new('RGB', (120, 80), 'white')
        patch_mask = np.full((80, 120), 255, dtype=np.uint8)
        clean_patch = encode_patch([40, 40, 160, 120], patch_img, patch_mask, 'solid', 'b1')

        cases = [
            ('no_bubbles', Page('01.png', [], clean_patches=[clean_patch])),
            (
                'only_blank_bubbles',
                Page(
                    '01.png',
                    [
                        Bubble([20, 20, 180, 120], text='OCR only', translation='', id='b1'),
                        Bubble([180, 120, 300, 220], text='Spaces', translation='   ', id='b2'),
                    ],
                    clean_patches=[clean_patch],
                ),
            ),
        ]

        for label, page in cases:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                seen_pp = []

                def fake_pp(self_session, job, cancel=None):
                    self.assertEqual(job['texts'], [])
                    self.assertTrue(Path(job['background']).is_file())
                    self.assertEqual(len(job['patches']), 1)
                    self.assertEqual(job['patches'][0]['name'], 'CLEAN')
                    self.assertTrue(Path(job['patches'][0]['path']).is_file())
                    seen_pp.append(job)
                    Path(job['output']).write_bytes(b'8BPS\x00\x01clean-only-pp')
                    return {'ok': True, 'backend': 'photopea', 'clean_layers': 1, 'text_layers': []}

                def fake_ps(script, cancel=None):
                    folder = Path(script).parent
                    self.assertTrue((folder / 'background.png').is_file())
                    self.assertTrue((folder / 'clean.png').is_file())
                    (folder / 'result.psd').write_bytes(b'8BPS\x00\x01clean-only-ps')
                    (folder / 'report.json').write_text('{"ok":true,"clean_layers":1,"text_layers":[]}', encoding='utf-8')

                # 1) Photopea export
                out_pp = root / f'{label}_pp.psd'
                with patch.object(pe.PhotopeaSession, 'start', return_value=None), \
                     patch.object(pe.PhotopeaSession, 'close', return_value=None), \
                     patch.object(pe.PhotopeaSession, 'export_job', new=fake_pp):
                    rep_pp = pe.export_psd(image, page, out_pp, backend='photopea')
                self.assertEqual(len(seen_pp), 1)
                self.assertEqual(out_pp.read_bytes()[:4], b'8BPS')
                self.assertEqual(rep_pp['clean_layers'], 1)
                self.assertEqual(rep_pp['text_layers'], [])

                # 2) Photoshop export
                out_ps = root / f'{label}_ps.psd'
                with patch('photoshop_export.photoshop_progid', return_value='Photoshop.Application'), \
                     patch('photoshop_export.run_script', side_effect=fake_ps):
                    rep_ps = pe.export_psd(image, page, out_ps, backend='photoshop')
                self.assertEqual(out_ps.read_bytes()[:4], b'8BPS')
                self.assertEqual(rep_ps['clean_layers'], 1)
                self.assertEqual(rep_ps['text_layers'], [])

                # 3) Studio Web API /api/{key}/export endpoint
                with patch.object(studio, 'ROOT', root / 'studio'):
                    src = root / '01.png'
                    image.save(src)
                    api_page = copy.deepcopy(page)
                    api_page.path = str(src)
                    studio.save('emptyjob', 'EmptyPage', [api_page], {})
                    exp_dir = root / 'web_out'
                    with patch.object(pe.PhotopeaSession, 'start', return_value=None), \
                         patch.object(pe.PhotopeaSession, 'close', return_value=None), \
                         patch.object(pe.PhotopeaSession, 'export_job', new=fake_pp):
                        jid = studio.export('emptyjob', {'backend': 'photopea', 'format': 'psd', 'destination': str(exp_dir)})
                        for _ in range(100):
                            prog = studio.progress(jid)
                            if prog['done']:
                                break
                            time.sleep(0.03)
                    self.assertTrue(prog['done'])
                    self.assertNotIn('error', prog)
                    exported = exp_dir / '01.psd'
                    self.assertTrue(exported.is_file())
                    self.assertEqual(exported.read_bytes()[:4], b'8BPS')

    def test_c_export_auto_syncs_edited_translation_font_and_frame_while_preserving_other_bubbles(self):
        image = _make_canvas()
        alt_font = _find_alt_font()

        # Bubble 1: already customized by user (position/size/color/fx) -> MUST stay untouched!
        b_keep = Bubble([20, 20, 300, 220], text='Keep', translation='ข้อความที่จัดไว้แล้ว', id='keep_me')
        b_keep.text_layer = layout_text(image, b_keep)
        b_keep.text_layer.update(
            color=[12, 88, 220],
            alignment='right',
            stroke={'enabled': True, 'color': [255, 255, 0], 'size': 4},
            gradient={'enabled': True, 'start_color': [255, 0, 0], 'end_color': [0, 0, 255], 'angle': 90},
            manual_effects=True,
        )
        keep_snapshot = copy.deepcopy(b_keep.text_layer)

        # Bubble 2: translation edited directly without clicking "เพิ่ม Text"
        b_edited_text = Bubble([340, 20, 620, 220], text='Edit text', translation='ข้อความเดิม', id='edit_text')
        b_edited_text.text_layer = layout_text(image, b_edited_text)
        b_edited_text.translation = 'ข้อความใหม่ที่เพิ่งแก้สดๆ'
        self.assertFalse(is_current(b_edited_text))

        # Bubble 3: font_choice changed directly without clicking "เพิ่ม Text"
        b_edited_font = Bubble([20, 250, 300, 460], text='Edit font', translation='เปลี่ยนฟอนต์แล้ว', id='edit_font')
        b_edited_font.text_layer = layout_text(image, b_edited_font)
        if alt_font is not None:
            b_edited_font.font_choice = alt_font
            self.assertFalse(is_current(b_edited_font))

        # Bubble 4: frame box resized + brand new bubble without text_layer
        b_new = Bubble([340, 250, 620, 460], text='New', translation='กรอบใหม่ยังไม่ได้กดเพิ่ม Text', id='brand_new')
        self.assertEqual(b_new.text_layer, {})
        self.assertFalse(is_current(b_new))

        page = Page('01.png', [b_keep, b_edited_text, b_edited_font, b_new])
        captured = []

        def fake_pp(self_session, job, cancel=None):
            captured.append(copy.deepcopy(job))
            Path(job['output']).write_bytes(b'8BPS-autosync')
            return {'ok': True, 'backend': 'photopea', 'clean_layers': 0, 'text_layers': job['texts']}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out_psd = root / 'autosync.psd'
            with patch.object(pe.PhotopeaSession, 'start', return_value=None), \
                 patch.object(pe.PhotopeaSession, 'close', return_value=None), \
                 patch.object(pe.PhotopeaSession, 'export_job', new=fake_pp):
                report = pe.export_psd(image, page, out_psd, backend='photopea')

            self.assertTrue(out_psd.is_file())
            self.assertEqual(out_psd.read_bytes()[:4], b'8BPS')
            self.assertEqual(len(report['text_layers']), 4)

            texts_by_id = {t['id']: t for t in captured[-1]['texts']}
            self.assertEqual(set(texts_by_id), {'keep_me', 'edit_text', 'edit_font', 'brand_new'})

            # 1) Already-current bubble preserved verbatim (position, size, font, color, alignment, fx)
            self.assertEqual(b_keep.text_layer, keep_snapshot)
            self.assertEqual(texts_by_id['keep_me']['box'], keep_snapshot['box'])
            self.assertEqual(texts_by_id['keep_me']['font_size'], keep_snapshot['font_size'])
            self.assertEqual(texts_by_id['keep_me']['color'], [12, 88, 220])
            self.assertEqual(texts_by_id['keep_me']['alignment'], 'right')
            self.assertTrue(texts_by_id['keep_me']['stroke']['enabled'])
            self.assertTrue(texts_by_id['keep_me']['gradient']['enabled'])

            # 2) Edited translation was auto-laid-out and synced
            self.assertTrue(is_current(b_edited_text))
            self.assertEqual(texts_by_id['edit_text']['translation'], 'ข้อความใหม่ที่เพิ่งแก้สดๆ')
            self.assertEqual(
                texts_by_id['edit_text']['text'].replace('\n', '').replace(' ', ''),
                'ข้อความใหม่ที่เพิ่งแก้สดๆ'.replace(' ', ''),
            )

            # 3) Edited font was auto-laid-out with the new font
            self.assertTrue(is_current(b_edited_font))
            if alt_font is not None:
                expected_ps = resolve_font(alt_font).postscript
                self.assertEqual(texts_by_id['edit_font']['font'], expected_ps)
                self.assertEqual(texts_by_id['edit_font'].get('font_choice'), alt_font)

            # 4) Brand-new bubble without prior text_layer was auto-laid-out
            self.assertTrue(is_current(b_new))
            self.assertEqual(texts_by_id['brand_new']['translation'], 'กรอบใหม่ยังไม่ได้กดเพิ่ม Text')

            # 5) Also verify frame resize triggers auto-sync on next Photoshop export
            b_new.box = [360, 270, 600, 440]
            self.assertFalse(is_current(b_new))
            ps_out = root / 'autosync_ps.psd'

            def fake_ps(script, cancel=None):
                folder = Path(script).parent
                (folder / 'result.psd').write_bytes(b'8BPS-autosync-ps')
                (folder / 'report.json').write_text('{"ok":true,"clean_layers":0,"text_layers":[]}', encoding='utf-8')

            with patch('photoshop_export.photoshop_progid', return_value='Photoshop.Application'), \
                 patch('photoshop_export.run_script', side_effect=fake_ps):
                pe.export_psd(image, page, ps_out, backend='photoshop')
            self.assertTrue(ps_out.is_file())
            self.assertTrue(is_current(b_new))
            self.assertEqual(b_new.text_layer['bubble_box'], [360, 270, 600, 440])


if __name__ == '__main__':
    unittest.main()
