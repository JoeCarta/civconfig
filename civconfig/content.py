"""Which game content a configuration uses, and which mods provide it.

A configuration names content by type: each player slot's leader and
civilization (LEADER_TRAJAN, CIVILIZATION_ROME ...) and the map script
(GiantEarth.lua). If the only mod that adds one of those is removed, the
setup can't be loaded as saved. This module finds those cases.

* Map scripts: the mod database lists every file a mod ships, so the mod that
  provides a map script is known without reading any mod files.
* Leaders and civilizations: a mod adds one by declaring it in its Types table
  with KIND_LEADER or KIND_CIVILIZATION, in an .xml or .sql data file. Those
  files are scanned on disk (third-party mods only; official content is always
  available) and the results are cached by each mod's last-modified time.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from .cfgfile import Config
from .moddb import InstalledMod, ModDatabase

# Field hashes of the settings this check reads.
F_SLOT_LEADER = bytes.fromhex("5f5ecde8")
F_SLOT_CIV = bytes.fromhex("2f5c5e9d")
F_HOST_LEADER = bytes.fromhex("a1b2b76b")
F_HOST_CIV = bytes.fromhex("bbe49aaf")
F_MAP_SCRIPT = bytes.fromhex("5a87d863")

_TYPE = r"(?:LEADER|CIVILIZATION)_[A-Z0-9_]+"
_DEFINE = re.compile(
    rf"""["'`](?P<a>{_TYPE})["'`][^\n<>]{{0,160}}?KIND_(?:LEADER|CIVILIZATION)\b"""
    rf"""|KIND_(?:LEADER|CIVILIZATION)["'`][^\n<>]{{0,160}}?["'`](?P<b>{_TYPE})["'`]""")
_DATA_SUFFIXES = (".xml", ".sql")


@dataclass
class UsedContent:
    leaders: set[str]
    civilizations: set[str]
    map_script: str | None

    def types(self) -> set[str]:
        return self.leaders | self.civilizations


def used_content(cfg: Config) -> UsedContent:
    leaders = set(cfg.text_values(F_SLOT_LEADER) + cfg.text_values(F_HOST_LEADER))
    civs = set(cfg.text_values(F_SLOT_CIV) + cfg.text_values(F_HOST_CIV))
    civs = {c for c in civs if not c.startswith("CIVILIZATION_LEVEL_")}
    leaders = {x for x in leaders if re.fullmatch(_TYPE, x)}
    civs = {x for x in civs if re.fullmatch(_TYPE, x)}
    maps = cfg.text_values(F_MAP_SCRIPT)
    return UsedContent(leaders, civs, maps[0] if maps else None)


def defined_types(text: str) -> set[str]:
    """Leader/civilization types declared (not just mentioned) in a data file."""
    found = set()
    for m in _DEFINE.finditer(text):
        t = m.group("a") or m.group("b")
        if not t.startswith("CIVILIZATION_LEVEL_"):
            found.add(t)
    return found


class ContentIndex:
    """Maps content types and map scripts to the mods that provide them."""

    def __init__(self, db: ModDatabase, cache_path: Path | None = None):
        self.db = db
        self.cache_path = cache_path
        self._cache: dict = {}
        if cache_path and cache_path.is_file():
            try:
                self._cache = json.loads(cache_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                self._cache = {}
        self._dirty = False

    # ---------------------------------------------------------------- maps --
    def map_providers(self, script: str) -> set[str]:
        name = script.replace("\\", "/").rsplit("/", 1)[-1].lower()
        return {m.key for m in self.db.mods.values() if name in self.db.file_names(m.key)}

    # ----------------------------------------------------- leaders / civs --
    def types_defined_by(self, mod: InstalledMod) -> set[str]:
        if mod.official or not mod.path:
            return set()
        stamp = str(mod.last_write)
        hit = self._cache.get(mod.key)
        if hit and hit.get("stamp") == stamp:
            return set(hit["types"])
        base = Path(mod.path.replace("\\", "/")).parent
        found: set[str] = set()
        for rel in self.db.files(mod.key):
            if not rel.lower().endswith(_DATA_SUFFIXES):
                continue
            path = base / rel.replace("\\", "/")
            try:
                found |= defined_types(path.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
        self._cache[mod.key] = {"stamp": stamp, "types": sorted(found)}
        self._dirty = True
        return found

    def save(self) -> None:
        if self.cache_path and self._dirty:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps(self._cache), encoding="utf-8")
            self._dirty = False


@dataclass
class MissingContent:
    what: str            # "leader", "civilization" or "map script"
    name: str
    providers: list[str]  # display names of the mods that add it


def missing_content(cfg: Config, enabled_keys: set[str], db: ModDatabase,
                    index: ContentIndex) -> list[MissingContent]:
    """Content the setup uses whose only providers are not in `enabled_keys`.

    Only mods the configuration currently has, or that are installed and
    enabled, are scanned, so a check costs one pass over those mods' data
    files the first time and almost nothing after (cached).
    """
    used = used_content(cfg)
    out: list[MissingContent] = []

    if used.map_script:
        providers = index.map_providers(used.map_script)
        if providers and not providers & enabled_keys:
            out.append(MissingContent("map script", used.map_script,
                                      sorted(db.display_name(k) for k in providers)))

    candidates = {m.key for m in cfg.mods} | enabled_keys
    by_type: dict[str, set[str]] = {}
    for key in candidates:
        mod = db.mods.get(key)
        if not mod:
            continue
        for t in index.types_defined_by(mod) & used.types():
            by_type.setdefault(t, set()).add(key)
    for t in sorted(by_type):
        providers = by_type[t]
        if not providers & enabled_keys:
            what = "leader" if t.startswith("LEADER_") else "civilization"
            out.append(MissingContent(what, t, sorted(db.display_name(k) for k in providers)))
    index.save()
    return out
