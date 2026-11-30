"""Unit tests for Thai sticky-punctuation wrapping, balanced line breaks,
proportional auto font sizing, and PSD font-size preservation."""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import psd_import
import text_layout as tl
import web_api as studio
from manhwa_ocr import Bubble, Page
from windows_text import TextRenderer


FORBIDDEN_LINE_START = set('?!~….,:;ๆฯ)]}”’—-–―～〜？！：；，。、）】」』')
FORBIDDEN_LINE_END = set('([{“‘（【「『')


@unittest.skipUnless(os.name == 'nt', 'Windows Thai shaping required')
class ThaiWrappingAndSizingTests(unittest.TestCase):
    def _make_webtoon_page(self, width=760, height=1200):
        return Image.new('RGB', (width, height), '#cfd4dc')

    def test_haa_tilde_question_never_splits_across_lines(self):
        """'หาาา~?' must stay as a single line 'หาาา~?' and never split '~?' onto a new line."""
        # 1. Direct tokenizer & wrapper checks across narrow/medium/wide widths
        tokens = tl._tokenize_for_wrap('หาาา~?')
        self.assertEqual(tokens, ['หาาา~?'])

        with TextRenderer(36, tl.find_font()[0]) as r:
            for w in (60, 80, 120, 200):
                wrapped = tl.wrap_text('หาาา~?', w, r)
                if wrapped is not None:
                    self.assertEqual(wrapped, ['หาาา~?'])
                forced = tl._force_wrap_text('หาาา~?', w, r)
                self.assertEqual(forced, ['หาาา~?'])
                for ln in forced:
                    self.assertFalse(ln.startswith('~'))
                    self.assertFalse(ln.startswith('?'))

        # 2. Full layout_text across standard and narrow webtoon bubbles
        im = self._make_webtoon_page(760, 900)
        d = ImageDraw.Draw(im)
        bubble_boxes = [
            (60, 60, 220, 180),    # small oval
            (280, 60, 560, 180),   # wide oval
            (60, 240, 165, 440),   # narrow tall oval
            (220, 240, 320, 440),  # very narrow tall oval
        ]
        for bx in bubble_boxes:
            d.ellipse(bx, fill='white', outline='black', width=3)

        for bx in bubble_boxes:
            with self.subTest(bubble=bx):
                b = Bubble(list(bx), translation='หาาา~?')
                layer = tl.layout_text(im, b)
                self.assertEqual(layer['text'], 'หาาา~?')
                self.assertNotIn('\n', layer['text'])

    def test_short_dialogue_stays_single_line_in_normal_bubbles(self):
        """'มาแล้วเหรอ?' in normal webtoon bubbles should remain on a single line."""
        im = self._make_webtoon_page(760, 900)
        d = ImageDraw.Draw(im)
        bubbles = [
            (60, 60, 240, 190),    # normal oval 180x130
            (280, 60, 500, 220),   # medium oval 220x160
            (60, 260, 230, 500),   # tall webtoon oval 170x240
            (280, 260, 420, 460),  # narrower webtoon oval 140x200
        ]
        for bx in bubbles:
            d.ellipse(bx, fill='white', outline='black', width=3)

        for bx in bubbles:
            with self.subTest(bubble=bx):
                b = Bubble(list(bx), translation='มาแล้วเหรอ?')
                layer = tl.layout_text(im, b)
                self.assertEqual(layer['text'], 'มาแล้วเหรอ?')
                self.assertGreaterEqual(layer['font_size'], 22)

    def test_sticky_punctuation_never_orphaned_on_new_line_or_stranded_at_end(self):
        """Thai sentences with !?, ~?, ..., ๆ, ฯ, (...), quotes, dashes must never start a line
        with trailing punctuation or end a line with an opening bracket/quote."""
        samples = [
            'หาาา~? ทำไมถึงมาช้าจังเลยล่ะ!?',
            'อะไรกันเนี่ย?! ไม่จริงน่า... ฉันไม่เชื่อเด็ดขาด!!',
            'สุดยอดไปเลยๆ! ทำได้ดีมากจริงๆ นะคะ…',
            'กรุงเทพฯ มีของอร่อยเยอะมาก (ทั้งคาวและหวาน) เลยนะ!',
            'เขาพูดว่า “ไปกันเถอะ!” แล้วก็วิ่งออกไปทันที—ไม่รอใครเลย',
            'นี่มัน [ระดับตำนาน] ชัดๆ ใช่ไหม?? ตอบฉันมาสิ: จริงหรือเปล่า;',
            'เอ่อ... ไม่ใช่แบบนั้นนะ! (แอบคิดในใจเบาๆ) มันแค่บังเอิญเท่านั้นเอง',
            'ฉันบอกแล้วไงว่า "อย่ายอมแพ้นะ!" แล้วเธอก็ทำสำเร็จจริงๆ~',
            'อาหารไทยมีหลายอย่าง เช่น ต้มยำ, ผัดไทย, ส้มตำ ฯลฯ อร่อยทั้งนั้น!',
            'อะ-อะไรนะ?! เธอจะไปจริงๆ เหรอ...? แน่ใจแล้วนะ!',
        ]
        with TextRenderer(34, tl.find_font()[0]) as r:
            for sample in samples:
                for width in (140, 190, 260, 340):
                    with self.subTest(sample=sample[:20], width=width):
                        lines = tl.wrap_text(sample, width, r)
                        if lines is None:
                            lines = tl._force_wrap_text(sample, width, r)
                        self.assertTrue(lines)
                        for idx, ln in enumerate(lines):
                            s = ln.strip()
                            if not s:
                                continue
                            if idx > 0:
                                self.assertNotIn(
                                    s[0],
                                    FORBIDDEN_LINE_START,
                                    f'Line {idx} started with forbidden punctuation in {lines!r}',
                                )
                            if idx < len(lines) - 1:
                                self.assertNotIn(
                                    s[-1],
                                    FORBIDDEN_LINE_END,
                                    f'Line {idx} ended with stranded opening char in {lines!r}',
                                )
                        # Also test manga_wrap when multi-line
                        if 2 <= len(lines) <= 6:
                            shaped = tl.manga_wrap(sample, width, r, len(lines))
                            if shaped:
                                for idx, ln in enumerate(shaped):
                                    s = ln.strip()
                                    if idx > 0 and s:
                                        self.assertNotIn(
                                            s[0],
                                            FORBIDDEN_LINE_START,
                                            f'manga_wrap line {idx} started with forbidden punct in {shaped!r}',
                                        )
                                    if idx < len(shaped) - 1 and s:
                                        self.assertNotIn(
                                            s[-1],
                                            FORBIDDEN_LINE_END,
                                            f'manga_wrap line {idx} ended with stranded open char in {shaped!r}',
                                        )
                        # Ensure no characters were lost
                        self.assertEqual(
                            re.sub(r'\s+', '', sample),
                            re.sub(r'\s+', '', ''.join(lines)),
                        )

    def test_manual_newlines_are_preserved_without_unwanted_resplitting(self):
        """User-entered explicit newlines must be respected during auto layout."""
        im = self._make_webtoon_page(760, 600)
        d = ImageDraw.Draw(im)
        d.ellipse((140, 80, 620, 440), fill='white', outline='black', width=3)
        manual_text = 'หยุดก่อน!\nฉันมีเรื่องสำคัญจะบอก'
        b = Bubble([140, 80, 620, 440], translation=manual_text)
        layer = tl.layout_text(im, b)
        self.assertEqual(layer['text'].splitlines(), manual_text.splitlines())

    def test_multiline_wrapping_balances_lines_and_avoids_tiny_orphan_last_line(self):
        """Multi-line Thai wrapping should balance widths and avoid leaving a 1-2 char orphan."""
        text = 'ฉันรอเธอมาตั้งนานแล้วนะ ทำไมเพิ่งมาถึงตอนนี้ล่ะ'
        with TextRenderer(32, tl.find_font()[0]) as r:
            lines = tl.manga_wrap(text, 230, r, 3)
            self.assertIsNotNone(lines)
            self.assertEqual(len(lines), 3)
            self.assertGreaterEqual(tl._base_char_count(lines[-1]), 4)

    def test_auto_font_size_on_standard_webtoon_bubbles_is_readable(self):
        """On standard 720-800px wide webtoon images, normal speech bubbles must get readable,
        well-proportioned font sizes (not over-shrunk), even when OCR box is tight inside the bubble."""
        for page_w in (720, 800):
            im = self._make_webtoon_page(page_w, 1200)
            d = ImageDraw.Draw(im)
            d.ellipse((60, 60, 260, 210), fill='white', outline='black', width=3)       # 200x150
            d.ellipse((320, 60, 580, 260), fill='white', outline='black', width=3)      # 260x200
            d.ellipse((60, 300, 280, 500), fill='white', outline='black', width=3)      # 220x200 (tight OCR box)
            d.ellipse((320, 300, 580, 520), fill='white', outline='black', width=3)     # 260x220 (dialogue)

            # Test both with normal pipeline and with segmenter disabled (geometric contour fallback)
            for disable_seg in ('0', '1'):
                with patch.dict(os.environ, {'MANHWA_DISABLE_BUBBLE_SEG': disable_seg}):
                    with self.subTest(page_w=page_w, disable_seg=disable_seg):
                        b_short = Bubble([60, 60, 260, 210], translation='มาแล้วเหรอ?')
                        l_short = tl.layout_text(im, b_short)
                        self.assertEqual(l_short['text'], 'มาแล้วเหรอ?')
                        self.assertGreaterEqual(l_short['font_size'], 28)

                        b_haa = Bubble([320, 60, 580, 260], translation='หาาา~?')
                        l_haa = tl.layout_text(im, b_haa)
                        self.assertEqual(l_haa['text'], 'หาาา~?')
                        self.assertGreaterEqual(l_haa['font_size'], 36)

                        # Tight OCR box inside a 220x200 real bubble must NOT crush font down to ~12px
                        b_tight = Bubble(
                            [120, 380, 220, 420],
                            translation='มาแล้วเหรอ?',
                            lines=[{'box': [125, 385, 215, 405], 'text': '왔어?'}],
                        )
                        l_tight = tl.layout_text(im, b_tight)
                        self.assertEqual(l_tight['text'], 'มาแล้วเหรอ?')
                        self.assertGreaterEqual(l_tight['font_size'], 32)

                        b_dialog = Bubble(
                            [320, 300, 580, 520],
                            translation='ฉันรอเธอมาตั้งนานแล้วนะ ทำไมเพิ่งมาล่ะ?',
                        )
                        l_dialog = tl.layout_text(im, b_dialog)
                        self.assertGreaterEqual(l_dialog['font_size'], 28)

    def test_psd_import_preserves_original_font_size_when_it_fits_bubble(self):
        """PSD-imported text layers should keep their original PSD font size on re-layout / preset apply
        whenever that font size still fits cleanly inside the bubble."""
        tests_dir = str(Path(__file__).resolve().parent)
        if tests_dir not in sys.path:
            sys.path.insert(0, tests_dir)
        from test_psd_roundtrip import _make_customer_psd

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_psd = root / 'sample_preserve.psd'
            _make_customer_psd(src_psd, include_inpaint=True, inpaint_name='inpaint')
            page = psd_import.import_psd_file(src_psd, root / 'extracted')

            # Imported PSD layers record psd_font_size
            self.assertEqual(page.bubbles[0].text_layer['font_size'], 30.0)
            self.assertEqual(page.bubbles[0].text_layer['psd_font_size'], 30.0)
            self.assertEqual(page.bubbles[1].text_layer['font_size'], 28.0)
            self.assertEqual(page.bubbles[1].text_layer['psd_font_size'], 28.0)

            # Applying font preset on PSD project must NOT shrink font sizes that still fit the bubbles
            with patch.object(studio, 'ROOT', root / 'studio_data'):
                res = studio.open_psd_project({'path': str(src_psd)})
                key = res['key']
                apply_res = studio.apply_font_preset(key, {'preset': '1. มังฮวาเกาหลี', 'all_pages': True})
                self.assertEqual(apply_res['laid_out'], 2)
                loaded_pages, _ = studio.load(key)
                b1, b2 = loaded_pages[0].bubbles[0], loaded_pages[0].bubbles[1]
                self.assertGreaterEqual(b1.text_layer['font_size'], 28)
                self.assertGreaterEqual(b2.text_layer['font_size'], 26)
                self.assertTrue(b1.text_layer.get('psd_imported'))
                self.assertTrue(b2.text_layer.get('psd_imported'))

                # Editing translation on a PSD bubble keeps original PSD font size
                studio.action(key, 0, 'edit', {'id': b2.id, 'translation': 'มาแล้วเหรอ?'})
                loaded_pages, _ = studio.load(key)
                b2_after = loaded_pages[0].bubbles[1]
                self.assertGreaterEqual(b2_after.text_layer['font_size'], 26)


if __name__ == '__main__':
    unittest.main()
