"""Read the game's mod database (Mods.sqlite).

Civilization VI keeps everything it knows about installed mods in a SQLite
database in the user's local app-data folder. The tables used here:

* Mods, ScannedFiles, ModProperties : installed mods, their .modinfo path, name
* LocalizedText                     : readable names for LOC_ keys
* ModGroups, ModGroupItems          : the mod groups from the Additional Content
                                      screen, and which mods each one enables
* Components, ComponentProperties,
  ComponentFiles, ModFiles          : what each mod loads or replaces
* ModRelationships                  : declared dependencies and blocks

The database is copied to a temporary file and opened read-only, so the tool
never changes it and works even while the game has it open.
"""

from __future__ import annotations

import re
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from .cfgfile import ModEntry, strip_markup

_WORKSHOP_RE = re.compile(r"[\\/]workshop[\\/]content[\\/]289070[\\/](\d+)[\\/]", re.I)


@dataclass
class InstalledMod:
    row_id: int
    mod_id: str
    name: str                 # as stored by the game (may be a LOC_ key)
    display_name: str         # readable English name
    workshop_id: str
    path: str                 # .modinfo path
    last_write: int = 0       # .modinfo last-modified time, as the game recorded it
    dependencies: list[tuple[str, str]] = field(default_factory=list)  # (mod_id, title)
    blocks: list[tuple[str, str]] = field(default_factory=list)

    @property
    def key(self) -> str:
        return self.mod_id.lower()

    @property
    def official(self) -> bool:
        """Base game, expansions and DLC (shipped inside the game folder)."""
        p = self.path.replace("\\", "/")
        return not self.workshop_id and (p.startswith("../") or "/DLC/" in p or "/Base/" in p)

    def to_entry(self) -> ModEntry:
        return ModEntry.new(self.mod_id, self.name, self.workshop_id)


@dataclass
class ModGroup:
    row_id: int
    name: str
    selected: bool
    enabled: list[str]        # lower-case mod IDs


@dataclass
class Replacement:
    """One way a mod replaces part of the game's interface."""
    mod_key: str
    target: str               # e.g. "TopPanel" (a UI context or file stem)
    how: str                  # "ReplaceUIScript" or "ImportFiles"
    load_order: int


class ModDatabase:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        if not self.path.is_file():
            raise FileNotFoundError(f"mod database not found: {self.path}")
        self._tmpdir = tempfile.TemporaryDirectory(prefix="civconfig-", ignore_cleanup_errors=True)
        copy = Path(self._tmpdir.name) / "Mods.sqlite"
        shutil.copy2(self.path, copy)
        self.conn = sqlite3.connect(f"file:{copy.as_posix()}?mode=ro", uri=True)
        self.mods: dict[str, InstalledMod] = self._load_mods()
        self._by_row = {m.row_id: m for m in self.mods.values()}

    def close(self) -> None:
        self.conn.close()
        self._tmpdir.cleanup()

    def __enter__(self) -> "ModDatabase":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ------------------------------------------------------------------ #
    def _load_mods(self) -> dict[str, InstalledMod]:
        q = """
            SELECT m.ModRowId, m.ModId, s.Path, s.LastWriteTime,
                   (SELECT Value FROM ModProperties p
                     WHERE p.ModRowId = m.ModRowId AND p.Name = 'Name'),
                   (SELECT Value FROM ModProperties p
                     WHERE p.ModRowId = m.ModRowId AND p.Name = 'SubscriptionID')
              FROM Mods m LEFT JOIN ScannedFiles s USING (ScannedFileRowId)
        """
        mods = {}
        for row_id, mod_id, path, last_write, name, sub_id in self.conn.execute(q):
            name = name or mod_id
            path = path or ""
            match = _WORKSHOP_RE.search(path.replace("/", "\\") + "\\") if path else None
            workshop = sub_id or (match.group(1) if match else "")
            mods[mod_id.lower()] = InstalledMod(
                row_id=row_id, mod_id=mod_id, name=name,
                display_name=self._localize(row_id, name), workshop_id=workshop, path=path,
                last_write=int(last_write or 0))
        for row_id, other_id, rel, title in self.conn.execute(
                "SELECT ModRowId, OtherModId, Relationship, OtherModTitle FROM ModRelationships"):
            for mod in mods.values():
                if mod.row_id == row_id:
                    target = (other_id, title or other_id)
                    if rel == "Dependency":
                        mod.dependencies.append(target)
                    elif rel == "Block":
                        mod.blocks.append(target)
                    break
        return mods

    def _localize(self, row_id: int, name: str) -> str:
        if name.upper().startswith("LOC_"):
            row = self.conn.execute(
                "SELECT Text FROM LocalizedText WHERE Tag = ? COLLATE NOCASE "
                "ORDER BY (ModRowId = ?) DESC, (Locale = 'en_US') DESC LIMIT 1",
                (name, row_id)).fetchone()
            if row and row[0]:
                return strip_markup(row[0])
        return strip_markup(name)

    # ------------------------------------------------------------------ #
    def groups(self) -> list[ModGroup]:
        out = []
        for row_id, name, selected in self.conn.execute(
                "SELECT ModGroupRowId, Name, Selected FROM ModGroups ORDER BY SortIndex, ModGroupRowId"):
            enabled = [self._by_row[r].key for (r,) in self.conn.execute(
                "SELECT ModRowId FROM ModGroupItems WHERE ModGroupRowId = ? AND Disabled = 0",
                (row_id,)) if r in self._by_row]
            out.append(ModGroup(row_id, self._group_name(name), bool(selected), enabled))
        return out

    @staticmethod
    def _group_name(name: str) -> str:
        return {"LOC_MODS_GROUP_DEFAULT_NAME": "Default"}.get(name, name)

    def group(self, name: str | None = None) -> ModGroup:
        """The named mod group, or the one currently selected in the game."""
        groups = self.groups()
        if name is None:
            for g in groups:
                if g.selected:
                    return g
            raise LookupError("no mod group is selected in the game")
        wanted = name.strip().lower()
        for g in groups:
            if g.name.lower() == wanted:
                return g
        matches = [g for g in groups if wanted in g.name.lower()]
        if len(matches) == 1:
            return matches[0]
        raise LookupError(f"mod group {name!r} not found; groups: "
                          + ", ".join(g.name for g in groups))

    def find(self, query: str) -> list[InstalledMod]:
        q = query.strip().lower()
        exact = [m for m in self.mods.values()
                 if q in (m.key, m.workshop_id.lower(), m.display_name.lower(), m.name.lower())]
        if exact:
            return exact
        return [m for m in self.mods.values()
                if q in m.display_name.lower() or q in m.name.lower()]

    def files(self, mod_key: str) -> list[str]:
        """Paths of the files a mod ships, relative to its .modinfo folder."""
        mod = self.mods.get(mod_key.lower())
        if not mod:
            return []
        return [p for (p,) in self.conn.execute(
            "SELECT Path FROM ModFiles WHERE ModRowId = ?", (mod.row_id,))]

    def file_names(self, mod_key: str) -> set[str]:
        if not hasattr(self, "_names"):
            self._names: dict[int, set[str]] = {}
            for row, p in self.conn.execute("SELECT ModRowId, Path FROM ModFiles"):
                self._names.setdefault(row, set()).add(p.replace("\\", "/").rsplit("/", 1)[-1].lower())
        mod = self.mods.get(mod_key.lower())
        return self._names.get(mod.row_id, set()) if mod else set()

    def display_name(self, mod_key: str, fallback: str = "") -> str:
        mod = self.mods.get(mod_key.lower())
        return mod.display_name if mod else (fallback or mod_key)

    # ------------------------------------------------------------------ #
    def replacements(self, mod_keys: set[str]) -> list[Replacement]:
        """Interface scripts that the given mods replace.

        Two kinds count: a ReplaceUIScript component (replaces a whole UI
        context, e.g. TopPanel) and an ImportFiles component that ships a .lua
        file with the same name as a game UI script (silently overrides it).
        Official content (base game, expansions, DLC) is the baseline these mods
        build on, so only third-party mods are reported.
        """
        rows = self.conn.execute("""
            SELECT c.ModRowId, c.ComponentRowId, c.ComponentType,
                   (SELECT Value FROM ComponentProperties p
                     WHERE p.ComponentRowId = c.ComponentRowId AND p.Name = 'LuaContext'),
                   (SELECT Value FROM ComponentProperties p
                     WHERE p.ComponentRowId = c.ComponentRowId AND p.Name = 'LoadOrder')
              FROM Components c
             WHERE c.ComponentType IN ('ReplaceUIScript', 'ImportFiles')
        """).fetchall()
        out = []
        for mod_row, comp_row, ctype, context, load_order in rows:
            mod = self._by_row.get(mod_row)
            if not mod or mod.key not in mod_keys or mod.official:
                continue
            order = int(load_order) if str(load_order or "").lstrip("-").isdigit() else 0
            if ctype == "ReplaceUIScript" and context:
                out.append(Replacement(mod.key, context, ctype, order))
            elif ctype == "ImportFiles":
                for (fpath,) in self.conn.execute(
                        "SELECT f.Path FROM ComponentFiles cf JOIN ModFiles f USING (FileRowId) "
                        "WHERE cf.ComponentRowId = ?", (comp_row,)):
                    stem = Path(fpath.replace("\\", "/")).name
                    if stem.lower().endswith(".lua"):
                        out.append(Replacement(mod.key, stem[:-4], ctype, order))
        return out
