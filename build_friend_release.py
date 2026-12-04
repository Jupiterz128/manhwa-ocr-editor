"""Build the Desktop Friend ZIP, Code-Only Update ZIP, and version.json manifest.

Outputs in `dist/` (or `output_zip.parent`):
1. `ManhwaOCREditor_Friend.zip` — First-time self-installing Desktop package (with `update_config.json`)
2. `ManhwaOCREditor_Update_<version>.zip` — Lightweight code-only update package (~0.5 MB)
3. `version.json` — Release manifest with auto-computed `sha256` and `size_bytes`

Strictly whitelists only Desktop UI files and excludes secrets, runner caches,
Git metadata, virtualenvs, and heavy AI weights.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen
import zipfile

from app_updater import is_whitelisted_update_path
from app_version import APP_VERSION, normalize_version


REPO_ROOT = Path(__file__).resolve().parent
DEFAULT_OUTPUT = REPO_ROOT / 'dist' / 'ManhwaOCREditor_Friend.zip'
DISCORD_EMBED_COLOR_EMERALD = 0x10B981
DISCORD_WEBHOOK_ENV_VARS = ('DISCORD_RELEASE_WEBHOOK_URL', 'DISCORD_WEBHOOK_URL')
DISCORD_WEBHOOK_FILENAME = 'discord_release_webhook.txt'

# Strict whitelist of top-level files required for the Desktop Studio app.
DESKTOP_FILES = (
    'app_ui.py',
    'app_ui_legacy.py',
    'app_updater.py',
    'app_version.py',
    'bubble_cleaner.py',
    'check_installation.py',
    'clean_diagnostics.py',
    'clean_editor.py',
    'clean_quality.py',
    'diffusion_cleaner.py',
    'dismiss_photoshop_payment.ps1',
    'frame_geometry.py',
    'gemini_translator.py',
    'lama_large.LICENSE',
    'lama_large.py',
    'manhwa_ocr.py',
    'photopea_export.py',
    'photoshop_export.jsx',
    'photoshop_export.py',
    'prepare_lama.py',
    'prepare_manga109.py',
    'prepare_rapid_models.py',
    'psd_import.py',
    'requirements.txt',
    'requirements_rapid.txt',
    'requirements_text_psd.txt',
    'sound_effects.py',
    'text_editor.py',
    'text_layer_fx.jsx',
    'text_layout.py',
    'text_style_sampler.py',
    'web_api.py',
    'windows_text.py',
)

# Strict whitelist of asset/UI directories.
DESKTOP_DIRS = (
    'web',
    'assets',
    'third_party',
)

SKIP_DIR_NAMES = frozenset({
    '__pycache__',
    '.git',
    '.github',
    '.venv',
    'venv_pull',
    'tests',
    'runner_cache',
    'runner_jobs',
    'dist',
    'diagnostics',
    'examples',
})

FORBIDDEN_EXTENSIONS = frozenset({
    '.pyc',
    '.pyo',
    '.db',
    '.sqlite3',
    '.ckpt',
    '.onnx',
    '.pt',
    '.pth',
    '.safetensors',
    '.ts',
    '.tmp',
    '.log',
    '.zip',
    '.psd',
    '.mtp',
})

FORBIDDEN_TOP_LEVEL_OR_PATTERNS = (
    '.git/',
    '.venv/',
    '.github/',
    'tests/',
    'runner_cache/',
    'runner_jobs/',
    'dist/',
    'cli_pipeline.py',
    'gdrive_sync.py',
    'gemini_api_key.txt',
    'discord_release_webhook.txt',
    '.env',
    'client_secret',
    'gdrive_token',
    'credentials.json',
    'token.json',
)

REQUIREMENTS_FRIEND_TXT = """# Manhwa OCR Editor 5.0 — Desktop Friend Edition
# PyTorch (CUDA or CPU) is installed separately by ติดตั้งครั้งแรก.bat.
Pillow>=10.4,<13
numpy>=1.26,<3
opencv-python==4.11.0.86
opencv-python-headless==4.11.0.86
requests>=2.32,<3
fastapi>=0.115,<1
uvicorn>=0.30,<1
python-multipart>=0.0.18
pywebview>=5,<7
rapidocr==3.9.2
onnxruntime==1.24.4
easyocr==1.7.2
fonttools==4.60.1
pythainlp==5.1.2
transformers==4.57.6
safetensors>=0.5,<1
ultralytics==8.3.227
playwright>=1.48,<2
google-genai>=1.0,<2
psd-tools>=1.9.34,<2
"""

PREPARE_FRIEND_MODELS_PY = '''"""Download and verify base AI models for the Desktop Friend Edition."""
from __future__ import annotations

import os
from pathlib import Path
import sys


def _step(idx: int, total: int, title: str) -> None:
    print(f'\\n[{idx}/{total}] {title}', flush=True)


def main() -> int:
    total = 4
    warnings: list[str] = []

    _step(1, total, 'เตรียมโมเดล RapidOCR (ONNX: EN / KO / ZH)...')
    try:
        import prepare_rapid_models
        prepare_rapid_models.main()
    except Exception as exc:
        warnings.append(f'RapidOCR: {exc}')
        print(f'[เตือน] เตรียม RapidOCR ไม่สมบูรณ์ ({exc}) — จะโหลดอัตโนมัติเมื่อกดใช้งานจริง', flush=True)

    _step(2, total, 'เตรียมโมเดลคลีนภาพ LaMa Large (lama_large_512px.ckpt)...')
    try:
        import prepare_lama
        rc = prepare_lama.main()
        if rc not in (0, None):
            warnings.append('LaMa Large check returned non-zero')
    except Exception as exc:
        warnings.append(f'LaMa Large: {exc}')
        print(f'[เตือน] เตรียม LaMa Large ไม่สมบูรณ์ ({exc})', flush=True)

    _step(3, total, 'เตรียมโมเดลจับทรงบอลลูน Manga109 (manga109-640.ts)...')
    try:
        import prepare_manga109
        prepare_manga109.main()
    except Exception as exc:
        warnings.append(f'Manga109: {exc}')
        print(f'[เตือน] เตรียม Manga109 ไม่สมบูรณ์ ({exc}) — โปรแกรมจะใช้โหมดจับกรอบสำรองอัตโนมัติ', flush=True)

    _step(4, total, 'เตรียมโมเดลตรวจจับกรอบคำพูด RT-DETR (ogkalu/comic-text-and-bubble-detector)...')
    try:
        from transformers import RTDetrImageProcessor, RTDetrV2ForObjectDetection
        from manhwa_ocr import DETECTOR_ID
        RTDetrImageProcessor.from_pretrained(DETECTOR_ID)
        RTDetrV2ForObjectDetection.from_pretrained(
            DETECTOR_ID,
            use_safetensors=True,
            trust_remote_code=False,
        )
        print('โมเดลตรวจจับกรอบคำพูด RT-DETR พร้อมใช้งานแล้ว', flush=True)
    except Exception as exc:
        warnings.append(f'RT-DETR Detector: {exc}')
        print(f'[เตือน] โหลด RT-DETR ล่วงหน้าไม่สำเร็จ ({exc}) — จะโหลดเมื่อกด 1 OCR ครั้งแรก', flush=True)

    rf_dir = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'ManhwaOCREditor' / 'seg_models' / 'bubble_type_v11'
    if (rf_dir / 'weights.onnx').is_file():
        print('[ข้อมูล] พบโมเดลแยกประเภทบอลลูน RF-DETR (bubble_type_v11) พร้อมใช้งานแล้ว', flush=True)
    else:
        print('[ข้อมูล] ใช้ตัวแยกประเภทบอลลูนอัตโนมัติในตัว (ไม่ต้องตั้งค่าเพิ่ม)', flush=True)

    if warnings:
        print('\\nเตรียมโมเดลเสร็จสิ้น (มีคำเตือนบางรายการ):', flush=True)
        for item in warnings:
            print('  -', item, flush=True)
    else:
        print('\\nเตรียมโมเดล AI พื้นฐานครบทุกรายการเรียบร้อยแล้ว!', flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
'''

INSTALL_FIRST_TIME_BAT = """@echo off
chcp 65001 >nul
setlocal EnableExtensions
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "APP_DIR=%~dp0"
cd /d "%APP_DIR%"
if errorlevel 1 (
  echo [ผิดพลาด] ไม่สามารถเข้าถึงโฟลเดอร์โปรแกรมได้
  echo กรุณาย้ายโฟลเดอร์โปรแกรมไปไว้ในโฟลเดอร์ภาษาอังกฤษ เช่น D:\\ManhwaOCR แล้วลองใหม่อีกครั้ง
  pause
  exit /b 1
)

echo ========================================================================
echo   Manhwa OCR Editor 5.0 — ติดตั้งครั้งแรกอัตโนมัติ (Auto GPU / CPU)
echo ========================================================================
echo.

set "HAS_NON_ASCII=0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "if ([string](Get-Location).Path -match '[^\\x00-\\x7F]') { exit 2 } else { exit 0 }" >nul 2>&1
if errorlevel 2 set "HAS_NON_ASCII=1"
if not "%HAS_NON_ASCII%"=="1" goto :path_ok
echo ========================================================================
echo   [คำเตือน] ตรวจพบอักขระที่ไม่ใช่ภาษาอังกฤษ (เช่น ภาษาไทย) ในชื่อโฟลเดอร์:
echo   %CD%
echo   ไลบรารี Python / OpenCV / AI บน Windows อาจติดตั้งไม่สมบูรณ์หรือทำงานผิดพลาดได้
echo   แนะนำอย่างยิ่งให้ย้ายโฟลเดอร์โปรแกรมไปไว้ในโฟลเดอร์ภาษาอังกฤษ เช่น D:\\ManhwaOCR
echo   แล้วค่อยรัน "ติดตั้งครั้งแรก.bat" ใหม่อีกครั้ง
echo ========================================================================
echo.
set "CONTINUE_NON_ASCII="
set /p "CONTINUE_NON_ASCII=ต้องการติดตั้งต่อในโฟลเดอร์นี้หรือไม่? (พิมพ์ Y แล้วกด Enter เพื่อทำต่อ, กด Enter เพื่อหยุดและย้ายโฟลเดอร์): "
if /I not "%CONTINUE_NON_ASCII%"=="Y" (
  echo ยกเลิกการติดตั้ง — กรุณาย้ายโฟลเดอร์ไปไว้ที่ D:\\ManhwaOCR แล้วรัน "ติดตั้งครั้งแรก.bat" ใหม่ครับ
  pause
  exit /b 1
)
echo.

:path_ok
setlocal EnableDelayedExpansion
set "VENV_PY=.\\.venv\\Scripts\\python.exe"
set "UV_EXE=.\\.tools\\uv\\uv.exe"
set "USE_UV=0"

if exist "%VENV_PY%" (
  echo [1/6] พบ .venv เดิมในโฟลเดอร์นี้แล้ว — ใช้สภาพแวดล้อมเดิมต่อ
  goto :venv_ready
)

echo [1/6] กำลังค้นหา Python 3.10 - 3.12 ^(64-bit^) ในเครื่อง...
set "SYS_PY="
for %%V in (3.11 3.12 3.10) do (
  if not defined SYS_PY (
    py -%%V -c "import sys, struct; assert sys.version_info[:2] in ((3,10),(3,11),(3,12)) and struct.calcsize('P')==8" >nul 2>&1
    if not errorlevel 1 set "SYS_PY=py -%%V"
  )
)
if not defined SYS_PY (
  python -c "import sys, struct; assert sys.version_info[:2] in ((3,10),(3,11),(3,12)) and struct.calcsize('P')==8" >nul 2>&1
  if not errorlevel 1 set "SYS_PY=python"
)

if defined SYS_PY (
  echo พบ Python ที่รองรับ: !SYS_PY!
  echo กำลังสร้าง Virtual Environment ^(.venv^) แยกเฉพาะในโฟลเดอร์โปรแกรม...
  !SYS_PY! -m venv ".venv"
  if errorlevel 1 goto :try_uv
  goto :venv_ready
)

:try_uv
echo ไม่พบ Python 3.10 - 3.12 ในเครื่อง — กำลังดาวน์โหลด uv แบบพกพาอัตโนมัติ ^(ไม่ต้องลง Python เอง^)...
if not exist "%UV_EXE%" (
  powershell -NoProfile -ExecutionPolicy Bypass -Command ^
    "$ErrorActionPreference='Stop'; $dir=Join-Path (Get-Location).Path '.tools\\uv'; New-Item -ItemType Directory -Force -Path $dir | Out-Null; $zip=Join-Path $dir 'uv.zip'; Invoke-WebRequest -Uri 'https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip' -OutFile $zip; Expand-Archive -Path $zip -DestinationPath $dir -Force; Remove-Item $zip -Force"
  if errorlevel 1 (
    echo [ผิดพลาด] ดาวน์โหลด uv ไม่สำเร็จ กรุณาตรวจสอบอินเทอร์เน็ตแล้วลองใหม่อีกครั้ง
    pause
    exit /b 1
  )
)
echo กำลังสร้าง .venv ด้วย Python 3.11 แบบพกพา...
"%UV_EXE%" venv --python 3.11 --seed ".venv"
if errorlevel 1 (
  echo [ผิดพลาด] สร้าง .venv ด้วย uv ไม่สำเร็จ
  pause
  exit /b 1
)
set "USE_UV=1"

:venv_ready
if not exist "%VENV_PY%" (
  echo [ผิดพลาด] ไม่พบ .\\.venv\\Scripts\\python.exe หลังสร้างสภาพแวดล้อม
  pause
  exit /b 1
)

echo.
echo [2/6] กำลังตรวจจับการ์ดจอ NVIDIA อัตโนมัติ...
set "HAS_NVIDIA=0"
nvidia-smi >nul 2>&1
if not errorlevel 1 (
  set "HAS_NVIDIA=1"
  echo พบการ์ดจอ NVIDIA — จะติดตั้ง PyTorch รุ่น CUDA 12.4 ^(เร่งความเร็วด้วย GPU^)
) else (
  echo ไม่พบการ์ดจอ NVIDIA — จะติดตั้ง PyTorch รุ่น CPU อัตโนมัติ
)

echo.
echo [3/6] กำลังอัปเดต pip และติดตั้ง PyTorch...
"%VENV_PY%" -m pip --version >nul 2>&1
if errorlevel 1 (
  "%VENV_PY%" -m ensurepip --upgrade
)
"%VENV_PY%" -m pip install --upgrade pip
if "!HAS_NVIDIA!"=="1" (
  "%VENV_PY%" -m pip install --no-cache-dir torch==2.6.0 torchvision==0.21.0 --index-url https://download.pytorch.org/whl/cu124
) else (
  "%VENV_PY%" -m pip install --no-cache-dir torch==2.6.0 torchvision==0.21.0 --index-url https://download.pytorch.org/whl/cpu
)
if errorlevel 1 (
  echo [ผิดพลาด] ติดตั้ง PyTorch ไม่สำเร็จ กรุณาตรวจสอบอินเทอร์เน็ตและพื้นที่ว่างในดิสก์
  pause
  exit /b 1
)

echo.
echo [4/6] กำลังติดตั้งไลบรารีพื้นฐานสำหรับ Desktop App ^(OCR / Clean / ฟอนต์ / Export PSD^)...
"%VENV_PY%" -m pip install --no-cache-dir -r "requirements_friend.txt"
if errorlevel 1 (
  echo [ผิดพลาด] ติดตั้งไลบรารีใน requirements_friend.txt ไม่สำเร็จ
  pause
  exit /b 1
)

if "!HAS_NVIDIA!"=="1" (
  "%VENV_PY%" -c "import torch; assert torch.cuda.is_available()" >nul 2>&1
  if errorlevel 1 (
    echo กำลังกู้คืน PyTorch รุ่น CUDA 12.4 เพื่อให้ใช้งานการ์ดจอได้เต็มประสิทธิภาพ...
    "%VENV_PY%" -m pip install --no-cache-dir --no-deps --force-reinstall torch==2.6.0 torchvision==0.21.0 --index-url https://download.pytorch.org/whl/cu124
  )
)

echo.
echo [5/6] กำลังตรวจสอบ Microsoft Edge สำหรับ Export PSD ^(Photopea^)...
set "EDGE_FOUND=0"
if exist "%ProgramFiles(x86)%\\Microsoft\\Edge\\Application\\msedge.exe" set "EDGE_FOUND=1"
if exist "%ProgramFiles%\\Microsoft\\Edge\\Application\\msedge.exe" set "EDGE_FOUND=1"
if exist "%LocalAppData%\\Microsoft\\Edge\\Application\\msedge.exe" set "EDGE_FOUND=1"
if "!EDGE_FOUND!"=="1" (
  echo พบ Microsoft Edge ในเครื่องแล้ว — ข้ามการดาวน์โหลด Chromium ^(~300 MB^)
) else (
  echo ไม่พบ Microsoft Edge — กำลังดาวน์โหลด Playwright Chromium สำหรับ Export PSD...
  "%VENV_PY%" -m playwright install chromium
  if errorlevel 1 (
    echo [เตือน] ดาวน์โหลด Playwright Chromium ไม่สำเร็จ สามารถติดตั้ง Microsoft Edge ภายหลังได้
  )
)

echo.
echo [6/6] กำลังตรวจสอบความสมบูรณ์และดาวน์โหลดโมเดล AI พื้นฐาน...
"%VENV_PY%" "check_installation.py"
if errorlevel 1 (
  echo [ผิดพลาด] ไฟล์โปรแกรมไม่ครบ กรุณาแตกไฟล์ ZIP ใหม่ทั้งหมด
  pause
  exit /b 1
)
"%VENV_PY%" "prepare_friend_models.py"

echo.
echo กำลังตรวจสอบไลบรารีหลัก ^(cv2, fastapi, webview^) ใน .venv...
.\\.venv\\Scripts\\python.exe -c "import cv2, fastapi, webview"
if errorlevel 1 (
  echo [ผิดพลาด] ตรวจสอบไลบรารีหลักไม่ผ่าน ^(cv2 / fastapi / webview^) — การติดตั้งยังไม่สมบูรณ์
  echo แนะนำให้ย้ายโฟลเดอร์ไปไว้ในโฟลเดอร์ภาษาอังกฤษ เช่น D:\\ManhwaOCR ลบโฟลเดอร์ .venv แล้วรัน "ติดตั้งครั้งแรก.bat" ใหม่อีกครั้ง
  pause
  exit /b 1
)
echo ยืนยันไลบรารีหลัก ^(cv2, fastapi, webview^) พร้อมใช้งานเรียบร้อย!

echo.
echo ========================================================================
echo   ติดตั้งเสร็จเรียบร้อยแล้ว!
echo   ดับเบิลคลิกไฟล์ "เปิดโปรแกรม.bat" เพื่อเริ่มใช้งานได้เลย
echo ========================================================================
pause
exit /b 0
"""

OPEN_APP_BAT = """@echo off
chcp 65001 >nul
setlocal EnableExtensions
title Manhwa OCR Editor 5.0
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
cd /d "%~dp0"
if errorlevel 1 (
  echo [ผิดพลาด] ไม่สามารถเข้าถึงโฟลเดอร์โปรแกรมได้
  echo กรุณาย้ายโฟลเดอร์โปรแกรมไปไว้ในโฟลเดอร์ภาษาอังกฤษ เช่น D:\\ManhwaOCR แล้วลองใหม่อีกครั้ง
  pause
  exit /b 1
)

echo กำลังเปิด Manhwa OCR Editor 5.0 ...

if not exist ".\\.venv\\Scripts\\python.exe" (
  echo ยังไม่ได้ติดตั้ง หรือติดตั้งไม่สมบูรณ์ กรุณารัน ติดตั้งครั้งแรก.bat ก่อน
  pause
  exit /b 1
)

.\\.venv\\Scripts\\python.exe -c "import cv2, fastapi, webview" >nul 2>&1
if errorlevel 1 (
  echo ยังไม่ได้ติดตั้ง หรือติดตั้งไม่สมบูรณ์ กรุณารัน ติดตั้งครั้งแรก.bat ก่อน
  pause
  exit /b 1
)

.\\.venv\\Scripts\\python.exe "check_installation.py"
if errorlevel 1 (
  pause
  exit /b 1
)

.\\.venv\\Scripts\\python.exe "web_api.py"
set "APP_EXIT=%ERRORLEVEL%"
if errorlevel 1 (
  pause
  exit /b %APP_EXIT%
)
exit /b 0
"""

QUICKSTART_TXT = """1. แตกไฟล์ ZIP ทั้งหมดลงโฟลเดอร์ใหม่ (แนะนำโฟลเดอร์ภาษาอังกฤษ เช่น D:\\ManhwaOCR) แล้วดับเบิลคลิก "ติดตั้งครั้งแรก.bat" (โปรแกรมจะสร้าง .venv และเลือกติดตั้งรุ่น GPU หรือ CPU ให้อัตโนมัติ ไม่ต้องลง Python เอง)
2. เมื่อติดตั้งเสร็จ ให้ดับเบิลคลิก "เปิดโปรแกรม.bat" เพื่อเปิดหน้าต่าง Manhwa OCR Editor 5.0 แบบเต็มจอ
3. ลากภาพการ์ตูนหรือไฟล์ .mtp/.json เข้าหน้าต่าง แล้วใช้ 1 OCR -> 2 Mask -> 3 Clean -> จัดฟอนต์ -> Export PSD ได้ครบทุกอย่างโดยไม่ต้องใส่ API Key
4. สำหรับจอโน้ตบุ๊กขนาดเล็ก กดปุ่ม ◧ / ◨ หรือแถบ ‹ / › เพื่อพับแผงซ้าย-ขวา และกดปุ่ม ⚙ มุมบนขวาเพื่อปรับขนาด UI (85% / 90% / 100%) ได้ทันที
5. หากต้องการใช้ปุ่ม "✧ Gemini แปลทั้งหน้า" ให้กดปุ่ม ⚙ ตั้งค่า มุมบนขวา แล้วกรอก Gemini API Key ของตัวเองและกดบันทึก
"""


def _write_text(path: Path, text: str, *, crlf: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    normalized = text.replace('\r\n', '\n')
    if crlf:
        normalized = normalized.replace('\n', '\r\n')
    path.write_bytes(normalized.encode('utf-8'))


def _copy_whitelisted_dir(src_dir: Path, dst_dir: Path) -> None:
    if not src_dir.is_dir():
        return
    for item in sorted(src_dir.rglob('*')):
        rel = item.relative_to(src_dir)
        if any(part in SKIP_DIR_NAMES for part in rel.parts):
            continue
        if item.is_dir():
            continue
        if item.suffix.lower() in FORBIDDEN_EXTENSIONS:
            continue
        target = dst_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, target)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def _stamp_app_version(app_version_path: Path, version: str) -> None:
    """Update `APP_VERSION = '...'` inside the staged `app_version.py` only."""
    text = app_version_path.read_text(encoding='utf-8')
    updated, count = re.subn(
        r"^APP_VERSION\s*=\s*['\"][^'\"]+['\"]",
        f"APP_VERSION = '{version}'",
        text,
        count=1,
        flags=re.MULTILINE,
    )
    if count != 1:
        raise RuntimeError('Could not stamp APP_VERSION in staged app_version.py')
    app_version_path.write_text(updated, encoding='utf-8', newline='\n')


def _normalize_changelog(changelog: list[str] | str | None, version: str) -> list[str]:
    items: list[str] = []
    if isinstance(changelog, str):
        raw_list = [changelog]
    elif isinstance(changelog, (list, tuple)):
        raw_list = list(changelog)
    else:
        raw_list = []
    for entry in raw_list:
        for line in str(entry or '').splitlines():
            for part in line.split('|'):
                clean = part.strip().lstrip('-•*').strip()
                if clean:
                    items.append(clean)
    if not items:
        items = [f'อัปเดต Manhwa OCR Editor v{version} (ปรับปรุงประสิทธิภาพและแก้ไขข้อบกพร่อง)']
    return items


def default_discord_webhook_file() -> Path:
    base = os.environ.get('LOCALAPPDATA') or str(Path.home())
    return Path(base) / 'ManhwaOCREditor' / DISCORD_WEBHOOK_FILENAME


def resolve_discord_webhook_url(explicit: str = '', webhook_file: Path | None = None) -> str:
    """Resolve Discord webhook URL in order: explicit CLI flag -> env vars -> local private file."""
    direct = str(explicit or '').strip()
    if direct:
        return direct
    for env_name in DISCORD_WEBHOOK_ENV_VARS:
        val = str(os.environ.get(env_name) or '').strip()
        if val:
            return val
    cfg_path = Path(webhook_file) if webhook_file is not None else default_discord_webhook_file()
    try:
        if cfg_path.is_file():
            raw = cfg_path.read_text(encoding='utf-8-sig')
            for line in raw.splitlines():
                candidate = line.strip()
                if candidate and not candidate.startswith('#'):
                    return candidate
    except OSError:
        return ''
    return ''


def _derive_release_url(
    version: str,
    *,
    release_url: str = '',
    repo: str = '',
    manifest_url: str = '',
    download_url: str = '',
) -> str:
    explicit = str(release_url or '').strip()
    if explicit:
        return explicit
    repo_clean = str(repo or '').strip().strip('/')
    if not repo_clean:
        for candidate in (download_url, manifest_url):
            m = re.match(r'^https?://github\.com/([^/]+/[^/]+)/releases(?:/|$)', str(candidate or '').strip(), re.I)
            if m:
                repo_clean = m.group(1)
                break
    if repo_clean:
        return f'https://github.com/{repo_clean}/releases/tag/v{version}'
    return ''


def build_release_discord_payload(
    *,
    version: str,
    changelog: list[str] | str | None = None,
    size_bytes: int | None = None,
    size_mb: float | None = None,
    release_url: str = '',
    repo: str = '',
    manifest_url: str = '',
    download_url: str = '',
) -> dict:
    """Build a Thai emerald-green Discord Embed webhook payload for a new release."""
    ver = normalize_version(version)
    items = _normalize_changelog(changelog, ver)
    description = '\n'.join(f'• {item}' for item in items)

    resolved_mb = size_mb
    if resolved_mb is None and size_bytes is not None and int(size_bytes) > 0:
        resolved_mb = int(size_bytes) / (1024 * 1024)
    size_label = f'{float(resolved_mb):.2f} MB' if (resolved_mb is not None and float(resolved_mb) > 0) else 'พร้อมดาวน์โหลด'

    resolved_release_url = _derive_release_url(
        ver,
        release_url=release_url,
        repo=repo,
        manifest_url=manifest_url,
        download_url=download_url,
    )

    fields = [
        {
            'name': '📦 ขนาดไฟล์อัปเดต',
            'value': size_label,
            'inline': True,
        },
        {
            'name': '⚡ วิธีอัปเดต',
            'value': f'เปิดโปรแกรม Manhwa OCR Editor → กดปุ่มสีเขียว ↑ อัปเดต v{ver} มุมบนขวาได้เลย!',
            'inline': False,
        },
    ]
    if resolved_release_url:
        fields.append({
            'name': '🔗 หน้า Release',
            'value': resolved_release_url,
            'inline': False,
        })

    embed: dict = {
        'title': f'🚀 อัปเดตใหม่ Manhwa OCR Editor v{ver}',
        'description': description,
        'color': DISCORD_EMBED_COLOR_EMERALD,
        'fields': fields,
    }
    if resolved_release_url:
        embed['url'] = resolved_release_url

    return {'embeds': [embed]}


def send_release_discord_notice(
    *,
    version: str,
    changelog: list[str] | str | None = None,
    size_bytes: int | None = None,
    size_mb: float | None = None,
    release_url: str = '',
    repo: str = '',
    manifest_url: str = '',
    download_url: str = '',
    webhook_url: str = '',
    webhook_file: Path | None = None,
    timeout: float = 15.0,
) -> dict:
    """Send a Thai release Embed notification to Discord Webhook; skip safely when unconfigured."""
    payload = build_release_discord_payload(
        version=version,
        changelog=changelog,
        size_bytes=size_bytes,
        size_mb=size_mb,
        release_url=release_url,
        repo=repo,
        manifest_url=manifest_url,
        download_url=download_url,
    )
    resolved_url = resolve_discord_webhook_url(webhook_url, webhook_file=webhook_file)
    if not resolved_url:
        print(
            '[Discord] No webhook URL configured (set --discord-webhook, DISCORD_RELEASE_WEBHOOK_URL, '
            f'or {default_discord_webhook_file()}) — skipping notification.',
            flush=True,
        )
        return {
            'sent': False,
            'skipped': True,
            'reason': 'missing_webhook_url',
            'status_code': None,
            'payload': payload,
        }
    if not resolved_url.lower().startswith(('https://', 'http://')):
        print('[Discord] Invalid webhook URL scheme — skipping notification.', flush=True)
        return {
            'sent': False,
            'skipped': True,
            'reason': 'invalid_webhook_url',
            'status_code': None,
            'payload': payload,
        }

    body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    req = Request(
        resolved_url,
        data=body,
        headers={
            'Content-Type': 'application/json; charset=utf-8',
            'User-Agent': 'ManhwaOCREditor-Release/5.0',
        },
        method='POST',
    )
    try:
        with urlopen(req, timeout=timeout) as resp:
            status_code = int(getattr(resp, 'status', 204) or 204)
            resp.read()
        if 200 <= status_code < 300:
            print(f'[Discord] Sent release notice for v{normalize_version(version)} (HTTP {status_code}).', flush=True)
            return {
                'sent': True,
                'skipped': False,
                'status_code': status_code,
                'payload': payload,
            }
        return {
            'sent': False,
            'skipped': False,
            'status_code': status_code,
            'error': f'Unexpected HTTP status {status_code}',
            'payload': payload,
        }
    except HTTPError as exc:
        err_msg = f'HTTP {exc.code}: {exc.reason}'
        print(f'[Discord] Failed to send release notice: {err_msg}', flush=True)
        return {
            'sent': False,
            'skipped': False,
            'status_code': int(exc.code),
            'error': err_msg,
            'payload': payload,
        }
    except (URLError, OSError) as exc:
        err_msg = str(exc)
        print(f'[Discord] Failed to send release notice: {err_msg}', flush=True)
        return {
            'sent': False,
            'skipped': False,
            'status_code': None,
            'error': err_msg,
            'payload': payload,
        }


def _derive_download_url(manifest_url: str, update_zip_name: str, explicit_download_url: str = '') -> str:
    explicit = str(explicit_download_url or '').strip()
    if explicit:
        return explicit
    m_url = str(manifest_url or '').strip()
    if m_url.lower().startswith(('http://', 'https://')):
        return urljoin(m_url, update_zip_name)
    return ''


def verify_update_zip(zip_path: Path) -> dict:
    """Verify the code-only update ZIP contains ONLY whitelisted code files and zero secrets."""
    with zipfile.ZipFile(zip_path, 'r') as zf:
        names = sorted(zf.namelist())

    violations = []
    for name in names:
        norm = name.replace('\\', '/')
        if not is_whitelisted_update_path(norm):
            violations.append(f'Non-whitelisted entry in update ZIP: {norm}')

    required = (
        'app_version.py',
        'app_updater.py',
        'web_api.py',
        'manhwa_ocr.py',
        'photoshop_export.jsx',
        'requirements_friend.txt',
        'web/index.html',
        'web/studio.css',
        'web/studio.js',
    )
    name_set = set(names)
    missing = [req for req in required if req not in name_set]

    if violations:
        raise RuntimeError('Update ZIP failed whitelist verification:\n' + '\n'.join(violations))
    if missing:
        raise RuntimeError('Update ZIP is missing required code files:\n' + '\n'.join(missing))

    size_bytes = zip_path.stat().st_size
    return {
        'zip_path': str(zip_path),
        'file_count': len(names),
        'size_bytes': size_bytes,
        'size_mb': round(size_bytes / (1024 * 1024), 3),
        'sha256': _sha256_file(zip_path),
        'names': names,
    }


def verify_release_zip(zip_path: Path) -> dict:
    """Verify the produced ZIP contains required Desktop files and zero forbidden/secret entries."""
    with zipfile.ZipFile(zip_path, 'r') as zf:
        names = sorted(zf.namelist())

    violations = []
    for name in names:
        norm = name.replace('\\', '/')
        low = norm.lower()
        for pat in FORBIDDEN_TOP_LEVEL_OR_PATTERNS:
            if low == pat or low.startswith(pat) or f'/{pat}' in low:
                violations.append(f'Forbidden entry matched "{pat}": {norm}')
        suffix = Path(norm).suffix.lower()
        if suffix in FORBIDDEN_EXTENSIONS:
            violations.append(f'Forbidden file extension "{suffix}": {norm}')

    required = (
        'ติดตั้งครั้งแรก.bat',
        'เปิดโปรแกรม.bat',
        'วิธีใช้งานเบื้องต้น.txt',
        'requirements_friend.txt',
        'prepare_friend_models.py',
        'app_version.py',
        'app_updater.py',
        'update_config.json',
        'web_api.py',
        'manhwa_ocr.py',
        'photopea_export.py',
        'web/index.html',
        'web/studio.css',
        'web/studio.js',
    )
    name_set = set(names)
    missing = [req for req in required if req not in name_set]

    if violations:
        raise RuntimeError('Release ZIP failed security verification:\n' + '\n'.join(violations))
    if missing:
        raise RuntimeError('Release ZIP is missing required files:\n' + '\n'.join(missing))

    size_bytes = zip_path.stat().st_size
    return {
        'zip_path': str(zip_path),
        'file_count': len(names),
        'size_bytes': size_bytes,
        'size_mb': round(size_bytes / (1024 * 1024), 3),
        'names': names,
    }


def build_friend_release(
    *,
    source_root: Path = REPO_ROOT,
    output_zip: Path = DEFAULT_OUTPUT,
    version: str | None = None,
    changelog: list[str] | str | None = None,
    manifest_url: str = '',
    download_url: str = '',
) -> dict:
    """Stage Desktop files and build Friend ZIP, Code-Only Update ZIP, and version.json."""
    source_root = Path(source_root).resolve()
    output_zip = Path(output_zip).resolve()
    out_dir = output_zip.parent
    out_dir.mkdir(parents=True, exist_ok=True)

    ver = normalize_version(version or APP_VERSION)
    manifest_url_clean = str(manifest_url or '').strip()
    changelog_items = _normalize_changelog(changelog, ver)
    update_zip_name = f'ManhwaOCREditor_Update_{ver}.zip'
    update_zip_path = out_dir / update_zip_name
    manifest_path = out_dir / 'version.json'
    update_config_text = json.dumps({'manifest_url': manifest_url_clean}, ensure_ascii=False, indent=2) + '\n'

    with tempfile.TemporaryDirectory(prefix='manhwa-friend-stage-') as tmp:
        stage = Path(tmp) / 'stage'
        stage.mkdir(parents=True, exist_ok=True)

        missing_sources = []
        for rel_name in DESKTOP_FILES:
            src = source_root / rel_name
            if not src.is_file():
                missing_sources.append(rel_name)
                continue
            shutil.copy2(src, stage / rel_name)
        if missing_sources:
            raise FileNotFoundError(f'Missing required desktop source files: {", ".join(missing_sources)}')

        _stamp_app_version(stage / 'app_version.py', ver)

        for dir_name in DESKTOP_DIRS:
            _copy_whitelisted_dir(source_root / dir_name, stage / dir_name)

        _write_text(stage / 'requirements_friend.txt', REQUIREMENTS_FRIEND_TXT, crlf=True)
        _write_text(stage / 'prepare_friend_models.py', PREPARE_FRIEND_MODELS_PY, crlf=False)
        _write_text(stage / 'update_config.json', update_config_text, crlf=False)
        _write_text(stage / 'ติดตั้งครั้งแรก.bat', INSTALL_FIRST_TIME_BAT, crlf=True)
        _write_text(stage / 'เปิดโปรแกรม.bat', OPEN_APP_BAT, crlf=True)
        _write_text(stage / 'วิธีใช้งานเบื้องต้น.txt', QUICKSTART_TXT, crlf=True)

        # 1) Full Friend ZIP
        tmp_zip = output_zip.with_suffix('.zip.tmp')
        tmp_update_zip = update_zip_path.with_suffix('.zip.tmp')
        tmp_manifest = manifest_path.with_suffix('.json.tmp')
        try:
            with zipfile.ZipFile(tmp_zip, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
                for file_path in sorted(stage.rglob('*')):
                    if not file_path.is_file():
                        continue
                    arcname = file_path.relative_to(stage).as_posix()
                    zf.write(file_path, arcname=arcname)
            report = verify_release_zip(tmp_zip)

            # 2) Code-only Update ZIP (~0.5 MB, strictly whitelisted code files)
            with zipfile.ZipFile(tmp_update_zip, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as uzf:
                for file_path in sorted(stage.rglob('*')):
                    if not file_path.is_file():
                        continue
                    arcname = file_path.relative_to(stage).as_posix()
                    if arcname == 'update_config.json' and not manifest_url_clean:
                        continue
                    if not is_whitelisted_update_path(arcname):
                        continue
                    uzf.write(file_path, arcname=arcname)
            upd_report = verify_update_zip(tmp_update_zip)

            # 3) version.json manifest
            resolved_dl_url = _derive_download_url(manifest_url_clean, update_zip_name, download_url)
            manifest_obj = {
                'version': ver,
                'download_url': resolved_dl_url,
                'sha256': upd_report['sha256'],
                'size_bytes': upd_report['size_bytes'],
                'changelog': changelog_items,
            }
            _write_text(
                tmp_manifest,
                json.dumps(manifest_obj, ensure_ascii=False, indent=2) + '\n',
                crlf=False,
            )

            tmp_zip.replace(output_zip)
            tmp_update_zip.replace(update_zip_path)
            tmp_manifest.replace(manifest_path)

            report.update({
                'zip_path': str(output_zip),
                'version': ver,
                'update_zip_path': str(update_zip_path),
                'update_file_count': upd_report['file_count'],
                'update_size_bytes': upd_report['size_bytes'],
                'update_size_mb': upd_report['size_mb'],
                'update_sha256': upd_report['sha256'],
                'update_names': upd_report['names'],
                'manifest_path': str(manifest_path),
                'manifest': manifest_obj,
            })
            return report
        finally:
            tmp_zip.unlink(missing_ok=True)
            tmp_update_zip.unlink(missing_ok=True)
            tmp_manifest.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description='Build Manhwa OCR Editor 5.0 Friend ZIP, Code-Only Update ZIP, and version.json.'
    )
    parser.add_argument(
        '--output',
        type=Path,
        default=DEFAULT_OUTPUT,
        help='Destination Friend ZIP path (default: dist/ManhwaOCREditor_Friend.zip)',
    )
    parser.add_argument(
        '--version',
        default=None,
        help=f'Semver release version (default: {APP_VERSION}, or read from dist/version.json in --notify-only)',
    )
    parser.add_argument(
        '--changelog',
        action='append',
        default=None,
        help='Thai/English changelog item (repeatable, multi-line, or separated by "|")',
    )
    parser.add_argument(
        '--manifest-url',
        default='',
        help='Public URL to version.json (GitHub Releases / Cloudflare R2) embedded in update_config.json',
    )
    parser.add_argument(
        '--download-url',
        default='',
        help='Optional explicit download URL for the update ZIP (defaults to sibling of --manifest-url)',
    )
    parser.add_argument(
        '--repo',
        default='',
        help='GitHub owner/repo slug (e.g. Jupiterz128/manhwa-ocr-releases) for Release link in Discord embed',
    )
    parser.add_argument(
        '--release-url',
        default='',
        help='Optional explicit release page URL for Discord embed',
    )
    parser.add_argument(
        '--discord-webhook',
        default='',
        help='Optional Discord Webhook URL (overrides DISCORD_RELEASE_WEBHOOK_URL and local private file)',
    )
    parser.add_argument(
        '--notify-discord',
        action='store_true',
        help='Send Thai release Embed notice to Discord after building',
    )
    parser.add_argument(
        '--notify-only',
        action='store_true',
        help='Send Discord release notification using existing dist/version.json without rebuilding ZIPs',
    )
    args = parser.parse_args(argv)

    if args.notify_only:
        out_dir = Path(args.output).resolve().parent
        manifest_path = out_dir / 'version.json'
        manifest_data: dict = {}
        if manifest_path.is_file():
            try:
                manifest_data = json.loads(manifest_path.read_text(encoding='utf-8-sig'))
            except Exception:
                manifest_data = {}
        ver = normalize_version(args.version or manifest_data.get('version') or APP_VERSION)
        changelog_val = args.changelog if args.changelog else manifest_data.get('changelog')
        dl_url = args.download_url or str(manifest_data.get('download_url') or '')
        size_bytes = manifest_data.get('size_bytes')
        if not size_bytes:
            upd_zip = out_dir / f'ManhwaOCREditor_Update_{ver}.zip'
            if upd_zip.is_file():
                size_bytes = upd_zip.stat().st_size
        res = send_release_discord_notice(
            version=ver,
            changelog=changelog_val,
            size_bytes=size_bytes,
            release_url=args.release_url,
            repo=args.repo,
            manifest_url=args.manifest_url,
            download_url=dl_url,
            webhook_url=args.discord_webhook,
        )
        return 0 if (res.get('sent') or res.get('skipped')) else 1

    report = build_friend_release(
        output_zip=args.output,
        version=args.version or APP_VERSION,
        changelog=args.changelog,
        manifest_url=args.manifest_url,
        download_url=args.download_url,
    )
    print(
        f"Built {report['zip_path']} ({report['file_count']} files, {report['size_mb']:.2f} MB)",
        flush=True,
    )
    print(
        f"Built {report['update_zip_path']} ({report['update_file_count']} files, "
        f"{report['update_size_mb']:.2f} MB, sha256={report['update_sha256'][:12]}...)",
        flush=True,
    )
    print(f"Built {report['manifest_path']} (v{report['version']})", flush=True)

    if args.notify_discord:
        send_release_discord_notice(
            version=report['version'],
            changelog=report['manifest']['changelog'],
            size_bytes=report['update_size_bytes'],
            release_url=args.release_url,
            repo=args.repo,
            manifest_url=args.manifest_url,
            download_url=report['manifest']['download_url'],
            webhook_url=args.discord_webhook,
        )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
