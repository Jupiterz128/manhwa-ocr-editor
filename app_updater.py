"""Code-only auto-updater for Manhwa OCR Editor 5.0.

Safety guarantees:
- Non-blocking manifest check with short timeout; never crashes when unconfigured/offline.
- Strict SHA-256 verification before extracting any file.
- Strict code-file whitelist (`*.py`, `web/`, `photoshop_export.jsx`, `text_layer_fx.jsx`,
  `requirements_friend.txt`, `update_config.json`) — never touches `.venv/`, `models/`,
  `seg_models/`, `%LOCALAPPDATA%\\ManhwaOCREditor`, `gemini_api_key.txt`, font profiles,
  or user project files.
- `.git` guard prevents accidental overwrite on a developer machine.
- Backs up existing code files to `.update_backup/` before running a detached helper script
  (`apply_update.bat`) that waits for app shutdown, copies staged files, and restarts the app.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from typing import Callable

import requests

from app_version import (
    APP_VERSION,
    is_newer_version,
    normalize_version,
    resolve_update_manifest_url,
)

CHECK_TIMEOUT_SECONDS = 4.0
DOWNLOAD_TIMEOUT_SECONDS = 20.0
SHA256_RE = re.compile(r'^[0-9a-f]{64}$')

ALLOWED_TOP_LEVEL_FILES = frozenset({
    'photoshop_export.jsx',
    'text_layer_fx.jsx',
    'requirements_friend.txt',
    'update_config.json',
})

FORBIDDEN_PATH_SEGMENTS = frozenset({
    '.git',
    '.github',
    '.venv',
    'venv',
    'venv_pull',
    'models',
    'seg_models',
    'tests',
    'dist',
    'diagnostics',
    'examples',
    'runner_cache',
    'runner_jobs',
    '.update_backup',
    '.tools',
    '__pycache__',
    'assets',
    'third_party',
    'manhwaocreditor',
})

FORBIDDEN_FILENAMES = frozenset({
    'gemini_api_key.txt',
    '.env',
    'font_presets.json',
    'custom_fonts.json',
    'credentials.json',
    'token.json',
    'cli_pipeline.py',
    'gdrive_sync.py',
})

FORBIDDEN_EXTENSIONS = frozenset({
    '.pyc',
    '.pyo',
    '.ckpt',
    '.onnx',
    '.pt',
    '.pth',
    '.safetensors',
    '.ts',
    '.mtp',
    '.psd',
    '.sqlite3',
    '.db',
    '.zip',
    '.log',
    '.tmp',
    '.key',
    '.pem',
    '.exe',
    '.dll',
    '.pyd',
})


class UpdateError(RuntimeError):
    """Structured error raised during update preparation."""

    def __init__(self, message: str, *, code: str = 'UPDATE_ERROR'):
        super().__init__(message)
        self.code = code


def default_app_dir() -> Path:
    return Path(__file__).resolve().parent


def is_git_repo(app_dir: Path | None = None) -> bool:
    """Return True if `app_dir` is a Git repository (dev machine guard)."""
    base = Path(app_dir).resolve() if app_dir is not None else default_app_dir()
    return (base / '.git').exists()


def _normalize_zip_relpath(raw_name: str) -> str:
    """Normalize a ZIP entry name and reject path traversal or absolute paths."""
    if not isinstance(raw_name, str) or '\x00' in raw_name:
        raise UpdateError(f'ชื่อไฟล์ในแพ็กเกจอัปเดตไม่ถูกต้อง: {raw_name!r}', code='INVALID_ZIP_PATH')
    norm = raw_name.replace('\\', '/')
    if norm.startswith('/') or re.match(r'^[A-Za-z]:', norm):
        raise UpdateError(f'พบพาธแบบ absolute ในไฟล์อัปเดต (ไม่อนุญาต): {raw_name}', code='PATH_TRAVERSAL')
    while norm.startswith('./'):
        norm = norm[2:]
    norm = norm.rstrip('/')
    if not norm:
        return ''
    parts = norm.split('/')
    for part in parts:
        if part in ('', '.', '..'):
            raise UpdateError(f'พบพาธที่พยายามออกนอกโฟลเดอร์โปรแกรม (ไม่อนุญาต): {raw_name}', code='PATH_TRAVERSAL')
    return '/'.join(parts)


def is_whitelisted_update_path(rel_path: str) -> bool:
    """Return True iff `rel_path` is strictly inside the code-only update whitelist.

    Allowed:
    - Top-level `*.py` files (excluding forbidden dev/runner scripts)
    - Exact top-level files: `photoshop_export.jsx`, `text_layer_fx.jsx`,
      `requirements_friend.txt`, `update_config.json`
    - Files inside `web/` (excluding forbidden extensions/segments)

    Never allowed: `.venv/`, `models/`, `seg_models/`, `%LOCALAPPDATA%\\ManhwaOCREditor`,
    `gemini_api_key.txt`, font profiles, user `.mtp`/`.psd` files, or any path traversal.
    """
    try:
        norm = _normalize_zip_relpath(rel_path)
    except UpdateError:
        return False
    if not norm:
        return False

    parts = norm.split('/')
    lower_parts = [p.lower() for p in parts]
    filename_low = lower_parts[-1]

    if any(seg in FORBIDDEN_PATH_SEGMENTS for seg in lower_parts):
        return False
    if filename_low in FORBIDDEN_FILENAMES or filename_low.startswith('.env.'):
        return False
    if any(filename_low.startswith(pref) for pref in ('client_secret', 'gdrive_token')):
        return False

    suffix = Path(filename_low).suffix.lower()
    if suffix in FORBIDDEN_EXTENSIONS:
        return False

    if len(parts) == 1:
        if filename_low in ALLOWED_TOP_LEVEL_FILES:
            return True
        if filename_low.endswith('.py'):
            return True
        return False

    if lower_parts[0] == 'web' and len(parts) >= 2:
        return True

    return False


def compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def _parse_changelog(raw) -> list[str]:
    if isinstance(raw, list):
        return [str(item).strip() for item in raw if str(item).strip()]
    if isinstance(raw, str):
        lines = [line.strip().lstrip('-•*').strip() for line in raw.splitlines()]
        return [line for line in lines if line]
    return []


def _valid_http_url(url: str) -> bool:
    low = str(url or '').strip().lower()
    return low.startswith('http://') or low.startswith('https://')


def check_for_update(
    *,
    app_dir: Path | None = None,
    manifest_url: str | None = None,
    current_version: str = APP_VERSION,
    timeout: float = CHECK_TIMEOUT_SECONDS,
) -> dict:
    """Fetch `version.json` and compare semver safely without crashing on offline/unconfigured."""
    base_dir = Path(app_dir).resolve() if app_dir is not None else default_app_dir()
    git_repo = is_git_repo(base_dir)
    url = (manifest_url if manifest_url is not None else resolve_update_manifest_url(base_dir)).strip()

    base_payload = {
        'ok': True,
        'configured': bool(url),
        'has_update': False,
        'update_available': False,
        'current_version': current_version,
        'latest_version': current_version,
        'download_url': '',
        'sha256': '',
        'size_bytes': 0,
        'size_mb': 0.0,
        'changelog': [],
        'manifest_url': url,
        'is_git_repo': git_repo,
        'status': 'unconfigured',
        'message': '',
        'checked_at': int(time.time()),
    }

    if not url:
        base_payload['message'] = 'ยังไม่ได้ตั้งค่าลิงก์อัปเดต (update_config.json หรือ MANHWA_UPDATE_URL)'
        return base_payload

    if not _valid_http_url(url):
        base_payload['ok'] = False
        base_payload['status'] = 'error'
        base_payload['message'] = 'ลิงก์ตรวจสอบอัปเดตต้องขึ้นต้นด้วย http:// หรือ https://'
        return base_payload

    try:
        resp = requests.get(
            url,
            timeout=timeout,
            headers={
                'Accept': 'application/json',
                'User-Agent': f'ManhwaOCREditor/{current_version}',
                'Cache-Control': 'no-cache',
            },
        )
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, dict):
            raise ValueError('Manifest JSON ต้องเป็น object')
    except requests.RequestException:
        base_payload['ok'] = False
        base_payload['status'] = 'offline'
        base_payload['message'] = 'ไม่สามารถเชื่อมต่อเซิร์ฟเวอร์อัปเดตได้ในขณะนี้'
        return base_payload
    except Exception:
        base_payload['ok'] = False
        base_payload['status'] = 'error'
        base_payload['message'] = 'รูปแบบข้อมูล version.json ไม่ถูกต้อง'
        return base_payload

    raw_ver = str(data.get('version') or '').strip()
    try:
        latest_version = normalize_version(raw_ver)
    except ValueError:
        base_payload['ok'] = False
        base_payload['status'] = 'error'
        base_payload['message'] = 'เลขเวอร์ชันใน version.json ไม่ถูกต้อง'
        return base_payload

    download_url = str(data.get('download_url') or '').strip()
    sha256 = str(data.get('sha256') or '').strip().lower()
    try:
        size_bytes = max(0, int(data.get('size_bytes') or 0))
    except (TypeError, ValueError):
        size_bytes = 0
    changelog = _parse_changelog(data.get('changelog'))
    newer = is_newer_version(latest_version, current_version)

    if newer and (not _valid_http_url(download_url) or not SHA256_RE.match(sha256)):
        base_payload['ok'] = False
        base_payload['status'] = 'error'
        base_payload['latest_version'] = latest_version
        base_payload['message'] = 'ข้อมูลอัปเดตไม่สมบูรณ์ (ขาด download_url หรือ sha256)'
        return base_payload

    base_payload.update({
        'ok': True,
        'has_update': newer,
        'update_available': newer,
        'latest_version': latest_version,
        'download_url': download_url,
        'sha256': sha256,
        'size_bytes': size_bytes,
        'size_mb': round(size_bytes / (1024 * 1024), 2) if size_bytes else 0.0,
        'changelog': changelog,
        'status': 'update_available' if newer else 'up_to_date',
        'message': (
            f'พบเวอร์ชันใหม่ v{latest_version}'
            if newer
            else f'คุณกำลังใช้เวอร์ชันล่าสุดแล้ว (v{current_version})'
        ),
    })
    return base_payload


def _build_apply_update_bat(
    *,
    app_dir: Path,
    stage_dir: Path,
    wait_pid: int,
    python_exe: Path,
) -> str:
    """Create the detached Windows batch helper that swaps staged code files and restarts."""
    app_str = str(app_dir.resolve())
    stage_str = str(stage_dir.resolve())
    py_str = str(python_exe.resolve())
    script = f"""@echo off
setlocal EnableExtensions
chcp 65001 >nul
title กำลังอัปเดต Manhwa OCR Editor

set "APP_DIR={app_str}"
set "STAGE_DIR={stage_str}"
set "WAIT_PID={int(wait_pid)}"
set "PYTHON_EXE={py_str}"

echo ============================================================
echo   กำลังปิดโปรแกรมเดิมและติดตั้งอัปเดต...
echo   กรุณาอย่าปิดหน้าต่างนี้ ระบบจะเปิดโปรแกรมใหม่ให้อัตโนมัติ
echo ============================================================
echo.

if %WAIT_PID% LEQ 0 goto :apply_files

rem Wait for the running app process to exit cleanly (max 5 seconds, checking every 1 second)
echo [1/3] กำลังรอโปรแกรมเดิมปิดตัว (สูงสุด 5 วินาที)...
for /L %%I in (1,1,5) do (
  powershell -NoProfile -NonInteractive -Command "if (Get-Process -Id %WAIT_PID% -ErrorAction SilentlyContinue) {{ Start-Sleep -Seconds 1; exit 0 }} else {{ exit 1 }}" <nul >nul 2>&1
  if errorlevel 1 goto :apply_files
)

rem Still running after 5 seconds -> force-terminate immediately so the updater never hangs
echo [1/3] โปรแกรมเดิมยังไม่ปิดภายใน 5 วินาที — กำลังบังคับปิดโปรแกรมเดิม...
start "" /B taskkill /PID %WAIT_PID% /T /F <nul >nul 2>&1
powershell -NoProfile -NonInteractive -Command "Start-Sleep -Seconds 1; if (Get-Process -Id %WAIT_PID% -ErrorAction SilentlyContinue) {{ Stop-Process -Id %WAIT_PID% -Force -ErrorAction SilentlyContinue; Start-Sleep -Milliseconds 300 }}" <nul >nul 2>&1

:apply_files
echo [2/3] กำลังคัดลอกไฟล์โค้ดอัปเดตใหม่...
if not exist "%STAGE_DIR%" goto :cleanup
xcopy "%STAGE_DIR%\\*" "%APP_DIR%\\" /E /Y /I /Q >nul 2>&1
if errorlevel 1 (
  powershell -NoProfile -NonInteractive -Command "Start-Sleep -Seconds 1" <nul >nul 2>&1
  xcopy "%STAGE_DIR%\\*" "%APP_DIR%\\" /E /Y /I /Q >nul 2>&1
)

:cleanup
rmdir /S /Q "%STAGE_DIR%" >nul 2>&1

:restart_app
echo [3/3] ติดตั้งอัปเดตเรียบร้อย กำลังเปิดโปรแกรมใหม่...
cd /d "%APP_DIR%"
if exist "%APP_DIR%\\เปิดโปรแกรม.bat" (
  start "" /D "%APP_DIR%" cmd.exe /c ""%APP_DIR%\\เปิดโปรแกรม.bat""
) else if exist "%APP_DIR%\\.venv\\Scripts\\python.exe" (
  start "" /D "%APP_DIR%" "%APP_DIR%\\.venv\\Scripts\\python.exe" "%APP_DIR%\\web_api.py"
) else if exist "%PYTHON_EXE%" (
  start "" /D "%APP_DIR%" "%PYTHON_EXE%" "%APP_DIR%\\web_api.py"
)

(goto) 2>nul & del /f /q "%~f0" >nul 2>&1 & exit 0
"""
    return script.replace('\r\n', '\n').replace('\n', '\r\n')


def _launch_detached_batch(script_path: Path) -> None:
    """Spawn `apply_update.bat` completely detached in its own visible update console."""
    creationflags = 0
    for flag_name in ('CREATE_NEW_PROCESS_GROUP', 'CREATE_NEW_CONSOLE'):
        creationflags |= int(getattr(subprocess, flag_name, 0))
    subprocess.Popen(
        ['cmd.exe', '/c', str(script_path)],
        cwd=str(script_path.parent),
        stdin=subprocess.DEVNULL,
        close_fds=True,
        creationflags=creationflags,
    )


def download_and_prepare_update(
    manifest: dict,
    *,
    app_dir: Path | None = None,
    current_version: str = APP_VERSION,
    progress_cb: Callable[[dict], None] | None = None,
    timeout: float = DOWNLOAD_TIMEOUT_SECONDS,
    launch_helper: bool = True,
    wait_pid: int | None = None,
    python_exe: Path | None = None,
) -> dict:
    """Download, verify SHA-256, whitelist-extract, backup existing code, and prepare restart.

    1. Blocks immediately if `.git` exists in `app_dir` (dev machine guard).
    2. Streams `ManhwaOCREditor_Update_<ver>.zip` into a temporary directory while reporting
       progress (`0% -> 100%`).
    3. Verifies exact SHA-256 match (aborts immediately on mismatch).
    4. Extracts ONLY whitelisted code files (`*.py`, `web/`, `photoshop_export.jsx`,
       `text_layer_fx.jsx`, `requirements_friend.txt`, `update_config.json`) — strictly
       refusing path traversal and never touching `.venv/`, `models/`, `seg_models/`,
       `%LOCALAPPDATA%\\ManhwaOCREditor`, `gemini_api_key.txt`, font profiles, or user files.
    5. Backs up overwritten code files into `.update_backup/`.
    6. Writes `apply_update.bat` and optionally launches it detached to copy staged code
       after shutdown and restart the application automatically.
    """
    base_dir = Path(app_dir).resolve() if app_dir is not None else default_app_dir()
    if is_git_repo(base_dir):
        raise UpdateError(
            'ตรวจพบโฟลเดอร์ .git (เครื่องนักพัฒนา) — ปิดการอัปเดตทับโค้ดอัตโนมัติเพื่อป้องกันโค้ดสูญหาย',
            code='DEV_GIT_REPO',
        )

    def emit(**fields):
        if progress_cb is not None:
            progress_cb(fields)

    target_version = normalize_version(str(manifest.get('version') or manifest.get('latest_version') or ''))
    download_url = str(manifest.get('download_url') or '').strip()
    expected_sha256 = str(manifest.get('sha256') or '').strip().lower()
    expected_size = int(manifest.get('size_bytes') or 0)

    if not _valid_http_url(download_url):
        raise UpdateError('ลิงก์ดาวน์โหลดอัปเดตไม่ถูกต้อง', code='INVALID_URL')
    if not SHA256_RE.match(expected_sha256):
        raise UpdateError('ค่า SHA-256 ใน version.json ไม่ถูกต้อง', code='INVALID_SHA256')

    work_dir = Path(tempfile.mkdtemp(prefix=f'manhwa-update-{target_version}-'))
    zip_path = work_dir / f'ManhwaOCREditor_Update_{target_version}.zip'
    stage_dir = work_dir / 'stage'
    stage_dir.mkdir(parents=True, exist_ok=True)

    keep_work_dir = False
    try:
        # Step 1: Download with live progress (download_percent 0 -> 100)
        emit(
            state='downloading',
            step='download',
            progress=2,
            download_percent=0,
            downloaded_bytes=0,
            total_bytes=expected_size,
            target_version=target_version,
            message=f'กำลังดาวน์โหลดอัปเดต v{target_version}…',
        )
        hasher = hashlib.sha256()
        downloaded = 0
        try:
            with requests.get(
                download_url,
                stream=True,
                timeout=timeout,
                headers={'User-Agent': f'ManhwaOCREditor/{current_version}'},
            ) as resp:
                resp.raise_for_status()
                header_len = int(resp.headers.get('Content-Length') or 0)
                total_bytes = header_len or expected_size
                with zip_path.open('wb') as out_fh:
                    for chunk in resp.iter_content(chunk_size=32768):
                        if not chunk:
                            continue
                        out_fh.write(chunk)
                        hasher.update(chunk)
                        downloaded += len(chunk)
                        if total_bytes > 0:
                            dl_pct = min(100, int(downloaded * 100 / total_bytes))
                            overall = min(70, max(2, int(dl_pct * 0.70)))
                        else:
                            dl_pct = min(95, 10 + int(downloaded / 32768))
                            overall = min(65, max(5, int(dl_pct * 0.65)))
                        emit(
                            state='downloading',
                            step='download',
                            progress=overall,
                            download_percent=dl_pct,
                            downloaded_bytes=downloaded,
                            total_bytes=total_bytes or downloaded,
                            message=f'กำลังดาวน์โหลดอัปเดต v{target_version} ({dl_pct}%)…',
                        )
        except requests.RequestException as exc:
            raise UpdateError(f'ดาวน์โหลดไฟล์อัปเดตไม่สำเร็จ: {exc}', code='DOWNLOAD_FAILED') from exc

        emit(
            state='verifying',
            step='verify',
            progress=76,
            download_percent=100,
            downloaded_bytes=downloaded,
            total_bytes=downloaded,
            message='กำลังตรวจสอบความถูกต้องของไฟล์ (SHA-256)…',
        )

        # Step 2: Strict SHA-256 verification
        actual_sha256 = hasher.hexdigest().lower()
        if not hmac.compare_digest(actual_sha256, expected_sha256):
            raise UpdateError(
                'ตรวจสอบ SHA-256 ไม่ตรงกัน — ยกเลิกการอัปเดตทันทีเพื่อความปลอดภัย',
                code='SHA256_MISMATCH',
            )

        # Step 3: Whitelist-only extraction into stage_dir
        emit(
            state='extracting',
            step='verify',
            progress=84,
            message='กำลังแตกไฟล์เฉพาะโค้ดตามรายการที่อนุญาต…',
        )
        extracted_files: list[str] = []
        skipped_files: list[str] = []
        stage_resolved = stage_dir.resolve()
        try:
            with zipfile.ZipFile(zip_path, 'r') as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    # Reject symlinks inside ZIP (Unix mode 0o120000)
                    if (info.external_attr >> 16) & 0o170000 == 0o120000:
                        raise UpdateError(
                            f'ไม่อนุญาตให้มี symlink ในแพ็กเกจอัปเดต: {info.filename}',
                            code='SYMLINK_FORBIDDEN',
                        )
                    # Path traversal raises UpdateError immediately
                    rel_norm = _normalize_zip_relpath(info.filename)
                    if not rel_norm:
                        continue
                    if not is_whitelisted_update_path(rel_norm):
                        skipped_files.append(rel_norm)
                        continue
                    dest = (stage_dir / rel_norm).resolve()
                    try:
                        dest.relative_to(stage_resolved)
                    except ValueError as exc:
                        raise UpdateError(
                            f'พาธปลายทางออกนอกพื้นที่ชั่วคราว: {info.filename}',
                            code='PATH_TRAVERSAL',
                        ) from exc
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, 'r') as src_fh, dest.open('wb') as dst_fh:
                        shutil.copyfileobj(src_fh, dst_fh)
                    extracted_files.append(rel_norm)
        except UpdateError:
            raise
        except zipfile.BadZipFile as exc:
            raise UpdateError('ไฟล์อัปเดต ZIP เสียหาย ไม่สามารถแตกไฟล์ได้', code='BAD_ZIP') from exc

        if not extracted_files:
            raise UpdateError(
                'ไม่พบไฟล์โค้ดที่อยู่ในรายการอนุญาตภายในแพ็กเกจอัปเดต',
                code='EMPTY_UPDATE',
            )

        # Step 4: Backup existing code files to .update_backup/
        emit(
            state='backing_up',
            step='backup',
            progress=92,
            message='กำลังสำรองไฟล์โค้ดเดิมไว้ใน .update_backup/…',
        )
        stamp = time.strftime('%Y%m%d_%H%M%S')
        backup_root = base_dir / '.update_backup'
        backup_dir = backup_root / f'v{current_version}_to_v{target_version}_{stamp}'
        backup_dir.mkdir(parents=True, exist_ok=True)

        backed_up_files: list[str] = []
        app_resolved = base_dir.resolve()
        for rel_norm in extracted_files:
            existing = (base_dir / rel_norm).resolve()
            try:
                existing.relative_to(app_resolved)
            except ValueError as exc:
                raise UpdateError(f'พาธปลายทางไม่ถูกต้อง: {rel_norm}', code='PATH_TRAVERSAL') from exc
            if existing.is_file():
                b_dest = backup_dir / rel_norm
                b_dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(existing, b_dest)
                backed_up_files.append(rel_norm)

        (backup_dir / 'backup_meta.json').write_text(
            json.dumps(
                {
                    'from_version': current_version,
                    'to_version': target_version,
                    'created_at': stamp,
                    'sha256': actual_sha256,
                    'backed_up_files': backed_up_files,
                    'staged_files': extracted_files,
                    'skipped_files': skipped_files,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding='utf-8',
        )

        # Step 5: Write apply_update.bat and launch detached
        script_path = work_dir / 'apply_update.bat'
        bat_content = _build_apply_update_bat(
            app_dir=base_dir,
            stage_dir=stage_dir,
            wait_pid=wait_pid if wait_pid is not None else os.getpid(),
            python_exe=python_exe if python_exe is not None else Path(sys.executable),
        )
        script_path.write_bytes(bat_content.encode('utf-8'))

        # Remove downloaded zip now that files are staged cleanly
        zip_path.unlink(missing_ok=True)
        keep_work_dir = True

        emit(
            state='restarting',
            step='restart',
            progress=100,
            download_percent=100,
            backup_dir=str(backup_dir),
            script_path=str(script_path),
            restarting=True,
            message=f'อัปเดตพร้อมแล้ว — กำลังรีสตาร์ทเป็น v{target_version}…',
        )

        if launch_helper:
            _launch_detached_batch(script_path)

        return {
            'ok': True,
            'from_version': current_version,
            'target_version': target_version,
            'sha256': actual_sha256,
            'extracted_files': extracted_files,
            'skipped_files': skipped_files,
            'backed_up_files': backed_up_files,
            'backup_dir': str(backup_dir),
            'stage_dir': str(stage_dir),
            'script_path': str(script_path),
            'restarting': True,
        }
    finally:
        if not keep_work_dir:
            shutil.rmtree(work_dir, ignore_errors=True)


class UpdateManager:
    """Thread-safe state coordinator for update checks and background apply jobs."""

    def __init__(self, app_dir: Path | None = None):
        self._lock = threading.RLock()
        self._app_dir = app_dir
        self._last_check: dict | None = None
        self._running = False
        self._status: dict = self._idle_status()

    def _resolve_dir(self) -> Path:
        return Path(self._app_dir).resolve() if self._app_dir is not None else default_app_dir()

    def _idle_status(self) -> dict:
        return {
            'state': 'idle',
            'step': 'idle',
            'progress': 0,
            'download_percent': 0,
            'downloaded_bytes': 0,
            'total_bytes': 0,
            'current_version': APP_VERSION,
            'target_version': '',
            'message': '',
            'error': '',
            'error_code': '',
            'is_git_repo': is_git_repo(self._resolve_dir()),
            'backup_dir': '',
            'script_path': '',
            'restarting': False,
        }

    def check(self, *, manifest_url: str | None = None, timeout: float = CHECK_TIMEOUT_SECONDS) -> dict:
        result = check_for_update(
            app_dir=self._resolve_dir(),
            manifest_url=manifest_url,
            current_version=APP_VERSION,
            timeout=timeout,
        )
        with self._lock:
            self._last_check = dict(result)
            self._status['is_git_repo'] = result['is_git_repo']
            self._status['current_version'] = result['current_version']
        return result

    def status(self) -> dict:
        with self._lock:
            out = dict(self._status)
            out['is_git_repo'] = is_git_repo(self._resolve_dir())
            out['running'] = self._running
            return out

    def start_apply(
        self,
        *,
        manifest: dict | None = None,
        on_ready_to_restart: Callable[[dict], None] | None = None,
        launch_helper: bool = True,
    ) -> dict:
        base_dir = self._resolve_dir()
        if is_git_repo(base_dir):
            raise UpdateError(
                'ตรวจพบโฟลเดอร์ .git (เครื่องนักพัฒนา) — ปิดการอัปเดตทับโค้ดอัตโนมัติเพื่อป้องกันโค้ดสูญหาย',
                code='DEV_GIT_REPO',
            )

        with self._lock:
            if self._running:
                return {'started': False, 'already_running': True, 'status': dict(self._status)}
            chosen = dict(manifest) if manifest else (dict(self._last_check) if self._last_check else None)

        if not chosen or not chosen.get('has_update'):
            chosen = self.check()
        if not chosen.get('has_update'):
            raise UpdateError(
                chosen.get('message') or 'ยังไม่มีเวอร์ชันใหม่ให้อัปเดตในขณะนี้',
                code='NO_UPDATE',
            )

        with self._lock:
            if self._running:
                return {'started': False, 'already_running': True, 'status': dict(self._status)}
            self._running = True
            self._status = self._idle_status()
            self._status.update({
                'state': 'downloading',
                'step': 'download',
                'progress': 1,
                'target_version': chosen.get('latest_version') or chosen.get('version') or '',
                'total_bytes': int(chosen.get('size_bytes') or 0),
                'message': 'กำลังเริ่มต้นการอัปเดต…',
            })
            snapshot = dict(self._status)

        def on_progress(fields: dict) -> None:
            with self._lock:
                self._status.update(fields)

        def worker() -> None:
            try:
                manifest_payload = {
                    'version': chosen.get('latest_version') or chosen.get('version') or '',
                    'download_url': chosen.get('download_url') or '',
                    'sha256': chosen.get('sha256') or '',
                    'size_bytes': int(chosen.get('size_bytes') or 0),
                }
                result = download_and_prepare_update(
                    manifest_payload,
                    app_dir=base_dir,
                    current_version=APP_VERSION,
                    progress_cb=on_progress,
                    launch_helper=launch_helper,
                )
                if on_ready_to_restart is not None:
                    on_ready_to_restart(result)
            except UpdateError as exc:
                with self._lock:
                    self._status.update({
                        'state': 'error',
                        'step': 'error',
                        'error': str(exc),
                        'error_code': exc.code,
                        'message': str(exc),
                        'restarting': False,
                    })
            except Exception as exc:
                with self._lock:
                    self._status.update({
                        'state': 'error',
                        'step': 'error',
                        'error': str(exc),
                        'error_code': 'UPDATE_ERROR',
                        'message': f'เกิดข้อผิดพลาดระหว่างอัปเดต: {exc}',
                        'restarting': False,
                    })
            finally:
                with self._lock:
                    self._running = False

        threading.Thread(target=worker, daemon=True, name='manhwa-auto-updater').start()
        return {'started': True, 'already_running': False, 'status': snapshot}


updater = UpdateManager()
