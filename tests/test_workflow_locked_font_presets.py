import json
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cli_pipeline as cli
import gdrive_sync as drive
import text_layout as tl


EXPECTED_LOCKED_PRESETS = {
    '1. มังฮวาเกาหลี': {
        'normal': 'TH Sarabun New Bold',
        'shout': 'Layiji TaMaiTine1',
        'system': 'IrisUPC Bold',
        'thought': 'TF PHETAI',
        'floating': 'Itim',
        'narration': 'TF PHETAI',
        'terrible': 'FC Muffin',
        'happy': 'FC Muffin',
        'phone': 'TH Baijam Bold',
    },
    '2. การ์ตูนต่อสู้': {
        'normal': 'TF LANNA',
        'shout': 'TF Phethai Italic',
        'system': 'IrisUPC Bold',
        'thought': 'TF MANIWIKA',
        'floating': 'Itim',
        'narration': 'TF PHETAI',
        'terrible': 'MN KRASIP',
        'happy': 'JS Toomtam',
        'phone': 'TH Baijam Bold',
    },
}


def _fake_layout(work, bubble, **kw):
    return {
        'text': bubble.translation,
        'translation': bubble.translation,
        'box': list(bubble.box),
        'bubble_box': list(bubble.box),
        'font': bubble.font_choice,
        'font_choice': bubble.font_choice,
        'font_size': 24,
        'color': [0, 0, 0],
        'auto_leading': True,
        'alignment': 'center',
    }


class WorkflowLockedFontPresetTests(unittest.TestCase):
    def test_locked_presets_table_matches_exact_specification(self):
        self.assertEqual(cli.WORKFLOW_LOCKED_FONT_PRESETS, EXPECTED_LOCKED_PRESETS)
        self.assertEqual(cli.get_workflow_locked_font_presets(), EXPECTED_LOCKED_PRESETS)

        # Mutating returned dict must never mutate WORKFLOW_LOCKED_FONT_PRESETS
        copy_map = cli.get_workflow_locked_font_presets()
        copy_map['1. มังฮวาเกาหลี']['normal'] = 'EDMuzazhi'
        self.assertEqual(cli.WORKFLOW_LOCKED_FONT_PRESETS['1. มังฮวาเกาหลี']['normal'], 'TH Sarabun New Bold')

    def test_case_insensitive_font_name_matching(self):
        cases = {
            'itim': 'Itim',
            '  ITIM  ': 'Itim',
            'th sarabun new bold': 'TH Sarabun New Bold',
            'layiji tamaitine1': 'Layiji TaMaiTine1',
            'irisupc bold': 'IrisUPC Bold',
            'tf phetai': 'TF PHETAI',
            'fc muffin': 'FC Muffin',
            'th baijam bold': 'TH Baijam Bold',
            'tf lanna': 'TF LANNA',
            'tf phethai italic': 'TF Phethai Italic',
            'tf maniwika': 'TF MANIWIKA',
            'mn krasip': 'MN KRASIP',
            'js toomtam': 'JS Toomtam',
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(cli.normalize_workflow_font_name(raw), expected)

        # Normalization also applies when building locked presets from lowercase definitions
        lower_table = {
            '1. มังฮวาเกาหลี': {k: v.lower() for k, v in EXPECTED_LOCKED_PRESETS['1. มังฮวาเกาหลี'].items()},
        }
        _, resolved = cli.resolve_workflow_font_preset('1. มังฮวาเกาหลี', presets=lower_table)
        self.assertEqual(resolved, EXPECTED_LOCKED_PRESETS['1. มังฮวาเกาหลี'])

    def test_cli_options_ignore_desktop_ui_presets_and_handle_auto(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / 'font_presets.json'
            cfg.write_text(
                json.dumps({
                    '1. มังฮวาเกาหลี': {k: 'EDMuzazhi' for k in EXPECTED_LOCKED_PRESETS['1. มังฮวาเกาหลี']},
                    'Desktop Custom Profile': {k: 'EDMuzazhi' for k in EXPECTED_LOCKED_PRESETS['1. มังฮวาเกาหลี']},
                }, ensure_ascii=False),
                encoding='utf-8',
            )
            with patch.object(tl, 'presets_config_path', return_value=cfg):
                with patch.object(sys, 'argv', ['cli_pipeline.py', '--input-mode', 'image_folder', '--drive-link', 'src']):
                    self.assertEqual(cli.options().preset, '1. มังฮวาเกาหลี')

                with patch.object(sys, 'argv', ['cli_pipeline.py', '--input-mode', 'image_folder', '--drive-link', 'src', '--preset', 'auto']):
                    self.assertEqual(cli.options().preset, '1. มังฮวาเกาหลี')

                with patch.object(sys, 'argv', ['cli_pipeline.py', '--input-mode', 'mtp', '--drive-link', 'src', '--preset', 'auto']):
                    self.assertEqual(cli.options().preset, '2. การ์ตูนต่อสู้')

                with patch.object(sys, 'argv', ['cli_pipeline.py', '--input-mode', 'image_folder', '--drive-link', 'src', '--preset', '2. การ์ตูนต่อสู้']):
                    self.assertEqual(cli.options().preset, '2. การ์ตูนต่อสู้')

                # Custom Desktop UI preset must be rejected by CLI parser
                with patch.object(sys, 'argv', ['cli_pipeline.py', '--input-mode', 'image_folder', '--drive-link', 'src', '--preset', 'Desktop Custom Profile']):
                    with self.assertRaises(SystemExit):
                        cli.options()

    def test_pipeline_uses_locked_presets_ignoring_modified_desktop_ui_file(self):
        frame_types = list(EXPECTED_LOCKED_PRESETS['1. มังฮวาเกาหลี'].keys())

        for preset_name, expected_map in EXPECTED_LOCKED_PRESETS.items():
            with self.subTest(preset=preset_name), tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
                root = Path(tmp)
                cfg = root / 'font_presets.json'
                # Poison Desktop UI font_presets.json with completely different fonts
                poisoned = {
                    '1. มังฮวาเกาหลี': {k: 'EDMuzazhi' for k in frame_types},
                    '2. การ์ตูนต่อสู้': {k: 'iannnnn-TIGER' for k in frame_types},
                }
                cfg.write_text(json.dumps(poisoned, ensure_ascii=False), encoding='utf-8')

                src_dir = root / 'pages'
                src_dir.mkdir()
                im_path = src_dir / '01.png'
                Image.new('RGB', (400, 600), 'white').save(im_path)

                tr_path = root / 'translated.txt'
                tr_lines = []
                bubbles = []
                for idx, ftype in enumerate(frame_types, 1):
                    bid = f'b{idx}'
                    y0 = 10 + (idx - 1) * 60
                    bubbles.append(
                        cli.app.Bubble(
                            [20, y0, 360, y0 + 48],
                            id=bid,
                            text=f'src {ftype}',
                            score=0.95,
                            frame_type=ftype,
                            frame_type_locked=True,
                            detected_frame_type=ftype,
                            font_choice='EDMuzazhi',  # stale/wrong initial font
                        )
                    )
                    tr_lines.append(f'รหัส: {bid}\nคำต้นฉบับ: src {ftype}\nคำแปลไทย: ข้อความ {ftype}')
                tr_path.write_text('\n\n'.join(tr_lines), encoding='utf-8')

                captured_fonts = {}

                def fake_export_psd(im, page, dest):
                    for b in page.bubbles:
                        captured_fonts[b.frame_type] = b.font_choice
                    dest.touch()
                    return {}

                stack.enter_context(patch.object(tl, 'presets_config_path', return_value=cfg))
                stack.enter_context(patch.object(tl, 'load_font_presets', side_effect=AssertionError('CLI must never call load_font_presets')))
                stack.enter_context(patch.object(cli, 'resolve_font', return_value=None))
                stack.enter_context(patch.object(cli, 'layout_text', side_effect=_fake_layout))
                stack.enter_context(patch.object(cli, 'export_psd', side_effect=fake_export_psd))
                stack.enter_context(patch.object(cli.app, 'OCRCache', return_value=None))
                stack.enter_context(patch.object(cli.app, 'LocalPipeline')).return_value.scan.return_value = bubbles

                out_dir = root / 'out'
                argv = [
                    'cli_pipeline.py',
                    '--input', str(src_dir),
                    '--translation', str(tr_path),
                    '--output-dir', str(out_dir),
                    '--preset', preset_name,
                    '--skip-clean', 'true',
                ]
                with patch.object(sys, 'argv', argv):
                    rc = cli.run(cli.options())

                self.assertEqual(rc, 0)
                self.assertEqual(captured_fonts, expected_map)

    def test_cached_project_json_never_overrides_locked_workflow_preset(self):
        frame_types = list(EXPECTED_LOCKED_PRESETS['2. การ์ตูนต่อสู้'].keys())
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp)
            cache_dir = root / 'runner_cache' / 'src_cached'
            cache_dir.mkdir(parents=True)
            img_path = cache_dir / '01.png'
            Image.new('RGB', (400, 600), 'white').save(img_path)

            cached_bubbles = []
            tr_lines = []
            for idx, ftype in enumerate(frame_types, 1):
                bid = f'cb{idx}'
                y0 = 10 + (idx - 1) * 60
                b = cli.app.Bubble(
                    [20, y0, 360, y0 + 48],
                    id=bid,
                    text=f'orig {ftype}',
                    score=0.95,
                    frame_type=ftype,
                    frame_type_locked=True,
                    detected_frame_type=ftype,
                    font_choice='EDMuzazhi',  # stale font baked into cache
                )
                cached_bubbles.append(b)
                tr_lines.append(f'รหัส: {bid}\nคำต้นฉบับ: orig {ftype}\nคำแปลไทย: แปล {ftype}')

            cached_page = cli.app.Page(str(img_path), cached_bubbles, processed=True)
            # Save cache with preset 1, then re-run workflow requesting preset 2
            cli.checkpoint(
                cache_dir / 'project_cleaned.json',
                [cached_page],
                {},
                '1. มังฮวาเกาหลี',
                drive_folder_name='EP_CACHE',
                drive_text_folder_id='txt_cache',
            )

            captured_fonts = {}

            def fake_export_psd(im, page, dest):
                for b in page.bubbles:
                    captured_fonts[b.frame_type] = b.font_choice
                dest.touch()
                return {}

            def fake_download_text(record, dest_path):
                Path(dest_path).parent.mkdir(parents=True, exist_ok=True)
                content = '\n\n'.join(tr_lines)
                Path(dest_path).write_text(content, encoding='utf-8')
                return Path(dest_path), content

            stack.enter_context(patch.object(drive, 'ROOT', root))
            stack.enter_context(patch.object(drive, 'find_translation_file', return_value={'id': 'tr1', 'name': '02_translated.txt', 'mimeType': 'text/plain'}))
            stack.enter_context(patch.object(drive, 'download_text_record', side_effect=fake_download_text))
            stack.enter_context(patch.object(drive, 'create_job_subfolder', return_value='psd_out'))
            stack.enter_context(patch.object(drive, 'upload_file_to_folder', return_value='up1'))
            stack.enter_context(patch.object(cli, 'resolve_font', return_value=None))
            stack.enter_context(patch.object(cli, 'layout_text', side_effect=_fake_layout))
            stack.enter_context(patch.object(cli, 'export_psd', side_effect=fake_export_psd))

            argv = [
                'cli_pipeline.py',
                '--input-mode', 'image_folder',
                '--drive-link', 'src_cached',
                '--translation-mode', 'manual_drive',
                '--preset', '2. การ์ตูนต่อสู้',
            ]
            with patch.object(sys, 'argv', argv):
                rc = cli.run(cli.options())

            self.assertEqual(rc, 0)
            self.assertEqual(captured_fonts, EXPECTED_LOCKED_PRESETS['2. การ์ตูนต่อสู้'])

    def test_workflow_yaml_enforces_locked_presets(self):
        wf = (Path(__file__).resolve().parents[1] / '.github' / 'workflows' / 'auto_manhwa_psd.yml').read_text(encoding='utf-8')
        self.assertIn("options: [auto, '1. มังฮวาเกาหลี', '2. การ์ตูนต่อสู้']", wf)
        self.assertIn("if ($env:MODE -eq 'mtp') { $effectivePreset = '2. การ์ตูนต่อสู้' } else { $effectivePreset = '1. มังฮวาเกาหลี' }", wf)
        self.assertIn("$params += @('--preset',$effectivePreset)", wf)


if __name__ == '__main__':
    unittest.main()
