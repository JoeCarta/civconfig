"""CivConfig's own small state folder: cache, acknowledged warnings, audit snapshot.

Kept in %LOCALAPPDATA%\\civconfig on Windows (or ~/.civconfig elsewhere);
CIVCONFIG_HOME overrides it. Nothing here is needed for correctness: deleting
the folder only resets the cache, the acknowledged list and the audit baseline.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .checks import Issue


def home() -> Path:
    if os.environ.get("CIVCONFIG_HOME"):
        return Path(os.environ["CIVCONFIG_HOME"])
    if os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "civconfig"
    return Path.home() / ".civconfig"


def _load(name: str, default):
    path = home() / name
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _save(name: str, value) -> Path:
    path = home() / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def content_cache_path() -> Path:
    return home() / "content-cache.json"


# --------------------------------------------------------- acknowledged ---
def acknowledged() -> set[str]:
    return set(_load("acknowledged.json", []))


def acknowledge(issues: list[Issue]) -> int:
    keys = acknowledged()
    before = len(keys)
    keys |= {i.key for i in issues if i.key}
    _save("acknowledged.json", sorted(keys))
    return len(keys) - before


def split_acknowledged(issues: list[Issue]) -> tuple[list[Issue], int]:
    """(issues still to show, number hidden because they were acknowledged)."""
    acked = acknowledged()
    shown = [i for i in issues if not (i.key and i.key in acked)]
    return shown, len(issues) - len(shown)


# --------------------------------------------------------------- audit ---
def audit_snapshot() -> dict | None:
    return _load("audit-snapshot.json", None)


def save_audit_snapshot(snapshot: dict) -> Path:
    return _save("audit-snapshot.json", snapshot)
