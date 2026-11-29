"""Application semver version and update manifest configuration."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

APP_VERSION = '4.0.0'
DEFAULT_UPDATE_MANIFEST_URL = ''
UPDATE_CONFIG_FILENAME = 'update_config.json'
UPDATE_URL_ENV_VAR = 'MANHWA_UPDATE_URL'

_SEMVER_RE = re.compile(
    r'^\s*[vV]?(?P<core>\d+(?:\.\d+)*)'
    r'(?:-(?P<pre>[0-9A-Za-z.-]+))?'
    r'(?:\+[0-9A-Za-z.-]+)?\s*$'
)


def parse_semver(version: str) -> tuple[tuple[int, ...], int, tuple[tuple[int, int | str], ...]]:
    """Parse a semver-like string into a comparable tuple.

    Returns `(core_tuple, is_release_flag, prerelease_tuple)` where stable releases
    (`is_release_flag == 1`) sort strictly higher than pre-releases (`0`) of the
    same core version (e.g. `4.0.1-rc.1 < 4.0.1`).
    """
    if not isinstance(version, str) or not version.strip():
        raise ValueError(f'Invalid version string: {version!r}')
    m = _SEMVER_RE.match(version)
    if not m:
        raise ValueError(f'Invalid semver string: {version!r}')
    parts = [int(p) for p in m.group('core').split('.')]
    while len(parts) < 3:
        parts.append(0)
    pre_raw = m.group('pre') or ''
    if not pre_raw:
        return (tuple(parts), 1, ())
    pre_items: list[tuple[int, int | str]] = []
    for token in pre_raw.split('.'):
        if token.isdigit():
            pre_items.append((0, int(token)))
        else:
            pre_items.append((1, token.lower()))
    return (tuple(parts), 0, tuple(pre_items))


def normalize_version(version: str) -> str:
    """Return a clean version string without leading 'v'."""
    text = str(version or '').strip()
    if text[:1].lower() == 'v':
        text = text[1:].strip()
    # Validate syntax
    parse_semver(text)
    return text


def compare_semver(left: str, right: str) -> int:
    """Compare two semver strings: -1 if left < right, 0 if equal, +1 if left > right."""
    lv = parse_semver(left)
    rv = parse_semver(right)
    if lv < rv:
        return -1
    if lv > rv:
        return 1
    return 0


def is_newer_version(remote_version: str, current_version: str = APP_VERSION) -> bool:
    """Return True if `remote_version` is strictly newer than `current_version`."""
    try:
        return compare_semver(remote_version, current_version) > 0
    except ValueError:
        return False


def update_config_path(app_dir: Path | None = None) -> Path:
    base = Path(app_dir).resolve() if app_dir is not None else Path(__file__).resolve().parent
    return base / UPDATE_CONFIG_FILENAME


def read_update_config(app_dir: Path | None = None) -> dict:
    """Read `update_config.json` safely, returning an empty dict if missing/invalid."""
    cfg_path = update_config_path(app_dir)
    if not cfg_path.is_file():
        return {}
    try:
        data = json.loads(cfg_path.read_text(encoding='utf-8-sig'))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def resolve_update_manifest_url(app_dir: Path | None = None) -> str:
    """Resolve the update `version.json` manifest URL.

    Priority:
    1. Environment variable `MANHWA_UPDATE_URL`
    2. `update_config.json` (`manifest_url`, `update_url`, or `url`)
    3. `DEFAULT_UPDATE_MANIFEST_URL`
    """
    env_url = (os.environ.get(UPDATE_URL_ENV_VAR) or '').strip()
    if env_url:
        return env_url
    cfg = read_update_config(app_dir)
    for key in ('manifest_url', 'update_url', 'url'):
        val = str(cfg.get(key) or '').strip()
        if val:
            return val
    return DEFAULT_UPDATE_MANIFEST_URL.strip()
