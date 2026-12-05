"""Tests for trailing ellipsis & punctuation preservation in manhwa_ocr."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import manhwa_ocr as m


def _find_font(candidates, size):
    font_dirs = [
        Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts',
        Path('/usr/share/fonts'),
    ]
    for name in candidates:
        for d in font_dirs:
            p = d / name
            if p.is_file():
                return ImageFont.truetype(str(p), size)
    return ImageFont.load_default()


def _tight_ink_box(image, clip_rect, bg_rgb=(255, 255, 255), thr=40):
    arr = np.asarray(image.crop(clip_rect).convert('RGB'), dtype=np.float32)
    dist = np.linalg.norm(arr - np.asarray(bg_rgb, dtype=np.float32), axis=2)
    ys, xs = np.where(dist >= thr)
    if len(xs) == 0:
        return list(clip_rect)
    return [
        int(clip_rect[0] + xs.min()),
        int(clip_rect[1] + ys.min()),
        int(clip_rect[0] + xs.max() + 1),
        int(clip_rect[1] + ys.max() + 1),
    ]


def _render_bubble_scene(
    prefix_text,
    suffix_text='',
    font_candidates=('malgunbd.ttf', 'malgun.ttf', 'arial.ttf'),
    font_size=34,
    canvas_size=(380, 190),
    bubble_rect=(20, 20, 360, 170),
    bg_color=(255, 255, 255),
    text_color=(0, 0, 0),
    outline_color=(0, 0, 0),
    outline_width=3,
    text_xy=(72, 68),
    bubble_shape='ellipse',
    suffix_color=None,
):
    """Render a synthetic speech bubble and return (image, bubble_box, prefix_box, full_box)."""
    font = _find_font(font_candidates, font_size)
    # First measure exact prefix-only and full-text boxes on clean scratch canvases.
    inner_clip = (bubble_rect[0] + 6, bubble_rect[1] + 6, bubble_rect[2] - 6, bubble_rect[3] - 6)
    scratch_prefix = Image.new('RGB', canvas_size, bg_color)
    ImageDraw.Draw(scratch_prefix).text(text_xy, prefix_text, fill=text_color, font=font)
    prefix_box = _tight_ink_box(scratch_prefix, inner_clip, bg_rgb=bg_color)

    scratch_full = Image.new('RGB', canvas_size, bg_color)
    ImageDraw.Draw(scratch_full).text(text_xy, prefix_text + suffix_text, fill=text_color, font=font)
    full_box = _tight_ink_box(scratch_full, inner_clip, bg_rgb=bg_color)

    # Render full text on the final canvas with bubble outline.
    im = Image.new('RGB', canvas_size, (180, 180, 180))
    draw = ImageDraw.Draw(im)
    if bubble_shape == 'ellipse':
        draw.ellipse(bubble_rect, fill=bg_color, outline=outline_color, width=outline_width)
    elif bubble_shape == 'rect':
        draw.rectangle(bubble_rect, fill=bg_color, outline=outline_color, width=outline_width)
    else:
        im = Image.new('RGB', canvas_size, bg_color)
        draw = ImageDraw.Draw(im)

    if suffix_color is None:
        draw.text(text_xy, prefix_text + suffix_text, fill=text_color, font=font)
    else:
        draw.text(text_xy, prefix_text, fill=text_color, font=font)
        adv = draw.textlength(prefix_text, font=font)
        draw.text((text_xy[0] + adv, text_xy[1]), suffix_text, fill=suffix_color, font=font)

    return im, list(bubble_rect), prefix_box, full_box


class RapidConfigAndCropPaddingTests(unittest.TestCase):
    def test_rapid_engine_configures_wider_detection_and_padded_cropper(self):
        captured = []

        class FakeRapidOCR:
            def __init__(self, **kw):
                captured.append(kw)
                self.text_det = SimpleNamespace(postprocess_op=SimpleNamespace(min_size=3))
                self.crop_text_regions = lambda img, boxes: []

        fake = SimpleNamespace(
            RapidOCR=FakeRapidOCR,
            EngineType=SimpleNamespace(ONNXRUNTIME='onnxruntime'),
            LangDet=SimpleNamespace(CH='ch'),
            LangRec=SimpleNamespace(EN='en', KOREAN='korean', CH='ch'),
            ModelType=SimpleNamespace(MOBILE='mobile'),
            OCRVersion=SimpleNamespace(PPOCRV5='PP-OCRv5', PPOCRV4='PP-OCRv4'),
        )
        with tempfile.TemporaryDirectory() as d, patch.object(m, 'DATA_DIR', Path(d)), patch.dict(
            sys.modules, {'rapidocr': fake, 'onnxruntime': SimpleNamespace()}
        ):
            eng = m.RapidEngine('ko+en')

        params = captured[0]['params']
        self.assertGreaterEqual(params['Det.unclip_ratio'], 1.5)
        self.assertLessEqual(params['Det.unclip_ratio'], 1.65)
        self.assertLessEqual(params['Det.box_thresh'], 0.45)
        self.assertTrue(params['Det.use_dilation'])
        self.assertEqual(eng.reader.text_det.postprocess_op.min_size, 2)
        self.assertIn('v4-punct', eng.signature)

    def test_pad_line_crop_quad_expands_horizontally_and_clamps(self):
        box = np.array([[50, 40], [160, 40], [160, 74], [50, 74]], dtype=np.float32)
        padded = m._pad_line_crop_quad(box, img_w=240, img_h=120)
        # Original box must not be mutated.
        self.assertEqual(float(box[1, 0]), 160.0)
        # Rightmost/isolated box expands right by ~10-16px, left padding stays minimal (0-2px).
        self.assertGreaterEqual(float(padded[1, 0]) - 160.0, 8.0)
        self.assertLessEqual(float(padded[1, 0]) - 160.0, 16.5)
        self.assertGreaterEqual(50.0 - float(padded[0, 0]), 0.0)
        self.assertLessEqual(50.0 - float(padded[0, 0]), 2.0)

        # Clamped strictly inside image boundary.
        near_edge = np.array([[2, 10], [235, 10], [235, 44], [2, 44]], dtype=np.float32)
        clamped = m._pad_line_crop_quad(near_edge, img_w=240, img_h=120)
        self.assertGreaterEqual(float(clamped[:, 0].min()), 0.0)
        self.assertLessEqual(float(clamped[:, 0].max()), 239.0)

        # Close right neighbor on the same horizontal row (< 1.5x line height) forbids ANY right expansion.
        right_neighbor = np.array([[166, 40], [220, 40], [220, 74], [166, 74]], dtype=np.float32)
        no_right_pad = m._pad_line_crop_quad(box, img_w=240, img_h=120, all_boxes=[box, right_neighbor])
        self.assertAlmostEqual(float(no_right_pad[1, 0]), 160.0, places=3)
        self.assertAlmostEqual(float(no_right_pad[2, 0]), 160.0, places=3)
        # And the right neighbor forbids ANY left expansion into the left box, while still expanding right.
        right_word_pad = m._pad_line_crop_quad(right_neighbor, img_w=240, img_h=120, all_boxes=[box, right_neighbor])
        self.assertAlmostEqual(float(right_word_pad[0, 0]), 166.0, places=3)
        self.assertGreaterEqual(float(right_word_pad[1, 0]) - 220.0, 8.0)

        # Even slightly overlapping adjacent boxes (e.g. from DBNet unclip) must NOT expand into each other.
        overlap_neighbor = np.array([[156, 40], [220, 40], [220, 74], [156, 74]], dtype=np.float32)
        no_overlap_r = m._pad_line_crop_quad(box, img_w=240, img_h=120, all_boxes=[box, overlap_neighbor])
        no_overlap_l = m._pad_line_crop_quad(overlap_neighbor, img_w=240, img_h=120, all_boxes=[box, overlap_neighbor])
        self.assertAlmostEqual(float(no_overlap_r[1, 0]), 160.0, places=3)
        self.assertAlmostEqual(float(no_overlap_l[0, 0]), 156.0, places=3)

        # Distant box on the same Y band (another bubble >= 1.5x line height away) still allows right expansion.
        far_bubble = np.array([[260, 40], [340, 40], [340, 74], [260, 74]], dtype=np.float32)
        far_pad = m._pad_line_crop_quad(box, img_w=400, img_h=120, all_boxes=[box, far_bubble])
        self.assertGreaterEqual(float(far_pad[1, 0]) - 160.0, 8.0)

        # Dark bubble outline / V-tail / vertical border stops right padding before the dark stroke.
        canvas = np.full((120, 240, 3), 255, dtype=np.uint8)
        canvas[20:100, 165:169] = 0  # black bubble border 5px right of box
        border_safe = m._pad_line_crop_quad(box, img_w=240, img_h=120, all_boxes=[box], img=canvas)
        self.assertLessEqual(float(border_safe[1, 0]), 163.5)

        # Vertical CJK column pads vertically rather than horizontally.
        vert = np.array([[80, 20], [105, 20], [105, 150], [80, 150]], dtype=np.float32)
        v_pad = m._pad_line_crop_quad(vert, img_w=200, img_h=200)
        self.assertAlmostEqual(float(v_pad[0, 0]), 80.0, places=2)
        self.assertAlmostEqual(float(v_pad[1, 0]), 105.0, places=2)
        self.assertGreater(float(v_pad[2, 1]), 150.0)

    def test_postprocessing_preserves_trailing_ellipsis_and_punctuation(self):
        for sample in ('자기야...', '자기야…', '자기야~', '자기야?', '자기야!', 'Wait...', '等等...'):
            self.assertEqual(m.one_line(sample), sample)
            self.assertEqual(m.join_lines([sample]), sample)
        self.assertEqual(m.join_lines(['자기야', '...']), '자기야...')
        self.assertEqual(m.join_lines(['자기야', '…']), '자기야…')
        self.assertEqual(m.join_lines(['Wait', '?!']), 'Wait?!')
        self.assertEqual(m.join_lines(['오늘은 날씨가', '좋아요']), '오늘은 날씨가 좋아요')


class TrailingEllipsisDetectorTests(unittest.TestCase):
    def test_korean_jagiya_ellipsis_restored_across_sizes_and_overlap(self):
        for suffix in ('...', '…'):
            for sz in (20, 30, 42):
                im, bubble_box, prefix_box, full_box = _render_bubble_scene(
                    '자기야',
                    suffix,
                    font_candidates=('malgunbd.ttf', 'malgun.ttf'),
                    font_size=sz,
                )
                # Case 1: OCR line box ends tightly after '자기야' (missed dots completely).
                self.assertTrue(
                    m._has_trailing_ellipsis(im, bubble_box, prefix_box, '자기야'),
                    f'Failed tight box for 자기야{suffix} size={sz}',
                )
                # Case 2: Unclip expanded line box to include the dots, yet recognizer still dropped '...'.
                self.assertTrue(
                    m._has_trailing_ellipsis(im, bubble_box, full_box, '자기야'),
                    f'Failed unclipped box for 자기야{suffix} size={sz}',
                )
                bubble = m.Bubble(
                    box=bubble_box,
                    text='자기야',
                    lines=[m.asdict(m.Line('자기야', prefix_box, 0.96, 'RapidOCR (PP-OCRv5)'))],
                    score=0.96,
                    engine='RapidOCR (PP-OCRv5)',
                )
                m._apply_trailing_ellipsis(im, bubble)
                self.assertEqual(bubble.text, '자기야...')
                self.assertEqual(bubble.lines[-1]['text'], '자기야...')

    def test_english_and_chinese_ellipsis_restored(self):
        cases = [
            ('Wait', '...', ('arial.ttf', 'malgun.ttf')),
            ('等等', '...', ('msyh.ttc', 'malgun.ttf')),
            ('等等', '…', ('msyh.ttc', 'malgun.ttf')),
        ]
        for prefix, suffix, fonts in cases:
            im, bubble_box, prefix_box, _ = _render_bubble_scene(
                prefix, suffix, font_candidates=fonts, font_size=32
            )
            self.assertTrue(
                m._has_trailing_ellipsis(im, bubble_box, prefix_box, prefix),
                f'Failed for {prefix}{suffix}',
            )
            bubble = m.Bubble(
                box=bubble_box,
                text=prefix,
                lines=[m.asdict(m.Line(prefix, prefix_box, 0.95, 'RapidOCR'))],
            )
            m._apply_trailing_ellipsis(im, bubble)
            self.assertEqual(bubble.text, prefix + '...')

    def test_dark_bubble_white_text_ellipsis_restored(self):
        im, bubble_box, prefix_box, _ = _render_bubble_scene(
            '자기야',
            '...',
            font_candidates=('malgunbd.ttf', 'malgun.ttf'),
            font_size=34,
            bg_color=(22, 22, 24),
            text_color=(248, 248, 248),
            outline_color=(230, 230, 230),
        )
        self.assertTrue(m._has_trailing_ellipsis(im, bubble_box, prefix_box, '자기야'))

    def test_multiline_bubble_appends_ellipsis_on_last_line(self):
        font = _find_font(('malgunbd.ttf', 'malgun.ttf'), 30)
        im = Image.new('RGB', (380, 240), (180, 180, 180))
        draw = ImageDraw.Draw(im)
        bubble_box = [20, 20, 360, 220]
        draw.ellipse(bubble_box, fill=(255, 255, 255), outline=(0, 0, 0), width=3)
        draw.text((88, 66), '오늘 정말', fill=(0, 0, 0), font=font)
        draw.text((88, 122), '자기야...', fill=(0, 0, 0), font=font)

        # Measure exact tight boxes for line 1 and prefix of line 2.
        s1 = Image.new('RGB', (380, 240), (255, 255, 255))
        ImageDraw.Draw(s1).text((88, 66), '오늘 정말', fill=(0, 0, 0), font=font)
        l1_box = _tight_ink_box(s1, (30, 30, 350, 210))

        s2 = Image.new('RGB', (380, 240), (255, 255, 255))
        ImageDraw.Draw(s2).text((88, 122), '자기야', fill=(0, 0, 0), font=font)
        l2_box = _tight_ink_box(s2, (30, 30, 350, 210))

        bubble = m.Bubble(
            box=bubble_box,
            text='오늘 정말 자기야',
            lines=[
                m.asdict(m.Line('오늘 정말', l1_box, 0.97, 'RapidOCR')),
                m.asdict(m.Line('자기야', l2_box, 0.95, 'RapidOCR')),
            ],
        )
        m._apply_trailing_ellipsis(im, bubble)
        self.assertEqual(bubble.text, '오늘 정말 자기야...')

    def test_plain_bubbles_without_ellipsis_zero_false_positives(self):
        cases = [
            ('자기야', ('malgunbd.ttf', 'malgun.ttf')),
            ('안녕하세요', ('malgunbd.ttf', 'malgun.ttf')),
            ('진짜', ('malgunbd.ttf', 'malgun.ttf')),
            ('Hello', ('arial.ttf',)),
            ('Wait', ('arial.ttf',)),
            ('你好', ('msyh.ttc', 'malgun.ttf')),
            ('热', ('msyh.ttc', 'malgun.ttf')),
            ('点', ('msyh.ttc', 'malgun.ttf')),
        ]
        for text, fonts in cases:
            for sz in (22, 34):
                im, bubble_box, prefix_box, _ = _render_bubble_scene(
                    text, '', font_candidates=fonts, font_size=sz
                )
                self.assertFalse(
                    m._has_trailing_ellipsis(im, bubble_box, prefix_box, text),
                    f'False positive on plain bubble {text!r} size={sz}',
                )

    def test_tight_bubble_border_near_text_zero_false_positives(self):
        # Text placed very close to the right curved/straight border of the bubble.
        for shape in ('ellipse', 'rect'):
            im, bubble_box, prefix_box, _ = _render_bubble_scene(
                '자기야',
                '',
                font_candidates=('malgunbd.ttf', 'malgun.ttf'),
                font_size=34,
                canvas_size=(260, 150),
                bubble_rect=(20, 20, 210, 130),
                text_xy=(75, 55),
                bubble_shape=shape,
                outline_width=4,
            )
            self.assertFalse(
                m._has_trailing_ellipsis(im, bubble_box, prefix_box, '자기야'),
                f'False positive near tight {shape} bubble border',
            )

        # Dashed / speckled border along the right side of a bubble.
        im, bubble_box, prefix_box, _ = _render_bubble_scene(
            '자기야', '', font_candidates=('malgunbd.ttf', 'malgun.ttf'), font_size=32, bubble_shape='none'
        )
        d = ImageDraw.Draw(im)
        for y in range(25, 165, 10):
            d.rectangle((bubble_box[2] - 4, y, bubble_box[2] - 1, y + 4), fill=(0, 0, 0))
        self.assertFalse(m._has_trailing_ellipsis(im, bubble_box, prefix_box, '자기야'))

    def test_patterned_halftone_striped_and_noisy_backgrounds_zero_false_positives(self):
        font = _find_font(('malgunbd.ttf', 'malgun.ttf'), 32)
        bubble_box = [20, 20, 360, 170]
        scratch = Image.new('RGB', (380, 190), (255, 255, 255))
        ImageDraw.Draw(scratch).text((70, 68), '자기야', fill=(0, 0, 0), font=font)
        line_box = _tight_ink_box(scratch, (30, 30, 350, 160))

        # 1. Halftone / screentone dot grid background
        halftone = Image.new('RGB', (380, 190), (255, 255, 255))
        dh = ImageDraw.Draw(halftone)
        for y in range(24, 166, 9):
            for x in range(24, 356, 9):
                dh.rectangle((x, y, x + 2, y + 2), fill=(30, 30, 30))
        dh.text((70, 68), '자기야', fill=(0, 0, 0), font=font)
        self.assertFalse(m._has_trailing_ellipsis(halftone, bubble_box, line_box, '자기야'))

        # 2. Horizontal stripes / hatching background
        striped = Image.new('RGB', (380, 190), (255, 255, 255))
        ds = ImageDraw.Draw(striped)
        for y in range(24, 166, 6):
            ds.line((24, y, 356, y), fill=(195, 195, 195), width=2)
        ds.text((70, 68), '자기야', fill=(0, 0, 0), font=font)
        self.assertFalse(m._has_trailing_ellipsis(striped, bubble_box, line_box, '자기야'))

        # 3. Random textured / noisy scene background
        rng = np.random.default_rng(42)
        noise_arr = rng.integers(120, 255, size=(190, 380, 3), dtype=np.uint8)
        noisy = Image.fromarray(noise_arr)
        ImageDraw.Draw(noisy).text((70, 68), '자기야', fill=(0, 0, 0), font=font)
        self.assertFalse(m._has_trailing_ellipsis(noisy, bubble_box, line_box, '자기야'))

    def test_other_trailing_punctuation_and_wrong_color_not_mistaken_for_ellipsis(self):
        # Other punctuation marks that might have been dropped by OCR should NOT become '...'
        for punct in ('!', '?', ':', '~', '"', ',', '.'):
            im, bubble_box, prefix_box, _ = _render_bubble_scene(
                '자기야', punct, font_candidates=('malgunbd.ttf', 'malgun.ttf'), font_size=34
            )
            self.assertFalse(
                m._has_trailing_ellipsis(im, bubble_box, prefix_box, '자기야'),
                f'False positive when actual trailing mark was {punct!r}',
            )

        # Already-punctuated OCR text must never be appended with '...'
        im, bubble_box, prefix_box, _ = _render_bubble_scene(
            '자기야', '...', font_candidates=('malgunbd.ttf', 'malgun.ttf'), font_size=34
        )
        for already in ('자기야...', '자기야…', '자기야.', '자기야?', '자기야!', '자기야~'):
            self.assertFalse(m._has_trailing_ellipsis(im, bubble_box, prefix_box, already))

        # Colored or faint dots (mismatched ink color) must be rejected.
        for bad_color in ((225, 60, 80), (195, 195, 195), (60, 110, 235)):
            im_c, bubble_box, prefix_box, _ = _render_bubble_scene(
                '자기야',
                '...',
                font_candidates=('malgunbd.ttf', 'malgun.ttf'),
                font_size=34,
                suffix_color=bad_color,
            )
            self.assertFalse(
                m._has_trailing_ellipsis(im_c, bubble_box, prefix_box, '자기야'),
                f'False positive for mismatched dot color {bad_color}',
            )

    def test_pipeline_end_to_end_restores_jagiya_ellipsis_and_keeps_plain_clean(self):
        im_ellipsis, b_box, l_box, _ = _render_bubble_scene(
            '자기야', '...', font_candidates=('malgunbd.ttf', 'malgun.ttf'), font_size=34
        )
        im_plain, p_box, pl_box, _ = _render_bubble_scene(
            '자기야', '', font_candidates=('malgunbd.ttf', 'malgun.ttf'), font_size=34
        )

        # Stack two bubbles onto one page: top has '자기야...', bottom has plain '자기야'.
        page = Image.new('RGB', (400, 420), (160, 160, 160))
        page.paste(im_ellipsis, (10, 10))
        page.paste(im_plain, (10, 215))

        top_line = [l_box[0] + 10, l_box[1] + 10, l_box[2] + 10, l_box[3] + 10]
        bot_line = [pl_box[0] + 10, pl_box[1] + 215, pl_box[2] + 10, pl_box[3] + 215]
        top_bubble_box = [b_box[0] + 10, b_box[1] + 10, b_box[2] + 10, b_box[3] + 10]
        bot_bubble_box = [p_box[0] + 10, p_box[1] + 215, p_box[2] + 10, p_box[3] + 215]

        class StubEngine:
            name = 'StubRapid'
            signature = 'stub-ellipsis:v1'

            def __init__(self, *args):
                pass

            def read(self, image):
                # Full-page scan
                if image.size == page.size:
                    return [
                        m.Line('자기야', top_line, 0.95, self.name),
                        m.Line('자기야', bot_line, 0.95, self.name),
                    ]
                # Bubble crop scan or candidates crop scan
                rel_box = [
                    l_box[0] - b_box[0],
                    l_box[1] - b_box[1],
                    l_box[2] - b_box[0],
                    l_box[3] - b_box[1],
                ]
                # Account for pad=10 in candidates() original-crop
                if image.width == (b_box[2] - b_box[0] + 20):
                    rel_box = [c + 10 for c in rel_box]
                return [m.Line('자기야', rel_box, 0.95, self.name)]

        with tempfile.TemporaryDirectory() as d, patch.object(m, 'RapidEngine', StubEngine):
            # 1. Full-page scan (bubble_only=False)
            pipe_full = m.LocalPipeline(
                m.OCRCache(Path(d) / 'c1.db'), mode='rapid', neural=False, retry=False, bubble_only=False
            )
            res_full = pipe_full.scan(page)
            self.assertEqual([b.text for b in res_full], ['자기야...', '자기야'])

            # 2. Bubble-only scan (bubble_only=True)
            pipe_bub = m.LocalPipeline(
                m.OCRCache(Path(d) / 'c2.db'), mode='rapid', neural=False, retry=False, bubble_only=True
            )
            with patch.object(m, 'contour_regions', return_value=[top_bubble_box, bot_bubble_box]):
                res_bub = pipe_bub.scan(page)
            self.assertEqual([b.text for b in res_bub], ['자기야...', '자기야'])

            # 3. Single-bubble candidates() re-read
            cands_top = pipe_bub.candidates(page, m.Bubble(box=top_bubble_box, text=''))
            cands_bot = pipe_bub.candidates(page, m.Bubble(box=bot_bubble_box, text=''))
            self.assertTrue(any(c['text'] == '자기야...' for c in cands_top))
            self.assertTrue(all(c['text'] == '자기야' for c in cands_bot))

    def test_bundled_rapidocr_with_padded_cropper_reads_trailing_punctuation(self):
        try:
            import rapidocr
            from rapidocr import ModelType, OCRVersion, RapidOCR
        except ImportError:
            self.skipTest('rapidocr not installed')
        mroot = Path(rapidocr.__file__).parent / 'models'
        if not (mroot / 'PP-OCRv6_det_small.onnx').is_file() or not (mroot / 'PP-OCRv6_rec_small.onnx').is_file():
            self.skipTest('bundled PP-OCRv6 rapidocr models not available locally')

        reader = RapidOCR(params={
            'Global.model_root_dir': str(mroot),
            'Global.use_cls': False,
            'Global.log_level': 'warning',
            'Global.text_score': 0.45,
            'Det.ocr_version': OCRVersion.PPOCRV6,
            'Det.model_type': ModelType.SMALL,
            'Det.thresh': 0.28,
            'Det.box_thresh': 0.42,
            'Det.unclip_ratio': 1.55,
            'Det.use_dilation': True,
            'Rec.ocr_version': OCRVersion.PPOCRV6,
            'Rec.model_type': ModelType.SMALL,
        })
        m._install_padded_line_cropper(reader)

        for sample, fonts in [
            ('Wait...', ('arial.ttf',)),
            ('等等...', ('msyh.ttc', 'malgun.ttf')),
            ('Hello~', ('arial.ttf',)),
            ('Hello?', ('arial.ttf',)),
            ('Hello!', ('arial.ttf',)),
        ]:
            im, _, _, _ = _render_bubble_scene(sample, '', font_candidates=fonts, font_size=34)
            res = reader(im, use_det=True, use_cls=False, use_rec=True)
            joined = m.join_lines(res.txts or [])
            self.assertEqual(joined, sample, f'Expected {sample!r}, got {joined!r}')

    def test_english_multibox_line_and_dark_bubble_tail_no_duplicate_chars(self):
        """Multi-box English lines with close word spacing and a dark V-tail/border must not duplicate letters."""
        try:
            import rapidocr
            from rapidocr import ModelType, OCRVersion, RapidOCR
        except ImportError:
            self.skipTest('rapidocr not installed')
        mroot = Path(rapidocr.__file__).parent / 'models'
        if not (mroot / 'PP-OCRv6_det_small.onnx').is_file() or not (mroot / 'PP-OCRv6_rec_small.onnx').is_file():
            self.skipTest('bundled PP-OCRv6 rapidocr models not available locally')

        font = _find_font(('arialbd.ttf', 'arial.ttf'), 26)
        reader = RapidOCR(params={
            'Global.model_root_dir': str(mroot),
            'Global.use_cls': False,
            'Global.log_level': 'warning',
            'Global.text_score': 0.45,
            'Det.ocr_version': OCRVersion.PPOCRV6,
            'Det.model_type': ModelType.SMALL,
            'Det.thresh': 0.28,
            'Det.box_thresh': 0.42,
            'Det.unclip_ratio': 1.55,
            'Det.use_dilation': True,
            'Rec.ocr_version': OCRVersion.PPOCRV6,
            'Rec.model_type': ModelType.SMALL,
        })
        m._install_padded_line_cropper(reader)

        # Case 1: Multiple adjacent boxes on the same horizontal row (including slight unclip overlap)
        # plus a black V-shaped bubble tail immediately right of 'STEPMOM?'.
        im = Image.new('RGB', (560, 260), (130, 130, 130))
        d = ImageDraw.Draw(im)
        d.ellipse((16, 16, 515, 240), fill=(255, 255, 255), outline=(0, 0, 0), width=4)

        def _draw_row(segments, x_start, y, word_gap=7, unclip_px=4):
            x = x_start
            row_boxes = []
            for seg in segments:
                bbox = d.textbbox((x, y), seg, font=font)
                d.text((x, y), seg, fill=(0, 0, 0), font=font)
                x0, y0, x1, y1 = bbox
                row_boxes.append(np.array(
                    [[x0 - unclip_px, y0 - 2], [x1 + unclip_px, y0 - 2],
                     [x1 + unclip_px, y1 + 2], [x0 - unclip_px, y1 + 2]],
                    dtype=np.float32,
                ))
                x = x1 + word_gap
            return row_boxes

        r1 = _draw_row(['DID YOU', 'PLAY'], 135, 52, word_gap=7, unclip_px=4)
        r2 = _draw_row(['WITH YOURSELF', 'WHILE'], 68, 102, word_gap=7, unclip_px=4)
        r3 = _draw_row(['I WAS BANGING', 'STEPMOM?'], 55, 152, word_gap=7, unclip_px=2)

        # Draw a dark V-shaped speech bubble tail 4px to the right of 'STEPMOM?'
        sx1 = int(r3[-1][1][0])
        sy0, sy1 = int(r3[-1][0][1]), int(r3[-1][2][1])
        d.line([(sx1 + 4, sy0 - 12), (sx1 + 9, sy1 - 2), (sx1 + 14, sy0 - 12)], fill=(0, 0, 0), width=3)

        all_boxes = np.array(r1 + r2 + r3, dtype=np.float32)
        arr_bgr = np.asarray(im)[:, :, ::-1].copy()

        # Verify geometry: non-rightmost boxes never expand right; right-side box stops before the V-tail.
        for row in (r1, r2, r3):
            left_pad = m._pad_line_crop_quad(row[0], im.width, im.height, all_boxes=all_boxes, img=arr_bgr)
            right_pad = m._pad_line_crop_quad(row[1], im.width, im.height, all_boxes=all_boxes, img=arr_bgr)
            self.assertAlmostEqual(float(left_pad[1, 0]), float(row[0][1, 0]), places=3)
            self.assertAlmostEqual(float(right_pad[0, 0]), float(row[1][0, 0]), places=3)
        stepmom_pad = m._pad_line_crop_quad(r3[-1], im.width, im.height, all_boxes=all_boxes, img=arr_bgr)
        self.assertLess(float(stepmom_pad[1, 0]), float(sx1 + 4))

        crops = reader.crop_text_regions(arr_bgr, all_boxes)
        rec = reader.text_rec(SimpleNamespace(img=crops, return_word_box=False))
        joined = m.join_lines(rec.txts or [])
        self.assertEqual(joined, 'DID YOU PLAY WITH YOURSELF WHILE I WAS BANGING STEPMOM?')

        # Case 2: Full det + padded cropper + rec on a tight dark-outlined English bubble.
        im_full = Image.new('RGB', (560, 260), (140, 140, 140))
        df = ImageDraw.Draw(im_full)
        df.ellipse((20, 20, 490, 240), fill=(255, 255, 255), outline=(0, 0, 0), width=4)
        df.text((135, 52), 'DID YOU PLAY', fill=(0, 0, 0), font=font)
        df.text((70, 102), 'WITH YOURSELF WHILE', fill=(0, 0, 0), font=font)
        df.text((62, 152), 'I WAS BANGING STEPMOM?', fill=(0, 0, 0), font=font)
        res_full = reader(im_full, use_det=True, use_cls=False, use_rec=True)
        self.assertEqual(
            m.join_lines(res_full.txts or []),
            'DID YOU PLAY WITH YOURSELF WHILE I WAS BANGING STEPMOM?',
        )


if __name__ == '__main__':
    unittest.main()
