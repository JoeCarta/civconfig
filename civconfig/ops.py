"""Operations that produce a new configuration, with validation and backups."""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .cfgfile import Config, ConfigFormatError, ModEntry
from .checks import Issue, blocking, check_loadout, check_settings
from .moddb import ModDatabase


class OperationError(Exception):
    pass


@dataclass
class Plan:
    """A proposed new mod list for a configuration, and what changes."""
    source: Config
    mods: list[ModEntry]
    added: list[ModEntry] = field(default_factory=list)
    removed: list[ModEntry] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)

    def summary(self) -> dict:
        return {
            "source": self.source.name,
            "mods_before": len(self.source.mods),
            "mods_after": len(self.mods),
            "added": [m.title for m in self.added],
            "removed": [m.title for m in self.removed],
            "issues": [i.as_dict() for i in self.issues],
        }


def _diff(source: Config, new_mods: list[ModEntry]) -> tuple[list[ModEntry], list[ModEntry]]:
    old = {m.key for m in source.mods}
    new = {m.key for m in new_mods}
    return ([m for m in new_mods if m.key not in old],
            [m for m in source.mods if m.key not in new])


def _finish(source: Config, new_mods: list[ModEntry], db: ModDatabase | None) -> Plan:
    added, removed = _diff(source, new_mods)
    return Plan(source, new_mods, added, removed, check_loadout(new_mods, db))


def _resolve_one(query: str, candidates: list, what: str, where: str = "",
                 db: ModDatabase | None = None):
    def name(c):
        if getattr(c, "display_name", None):
            return c.display_name
        return db.display_name(c.key, c.title) if db else c.title
    if not candidates:
        raise OperationError(f"no {what} {where} matches {query!r}".replace("  ", " "))
    if len(candidates) > 1:
        names = "; ".join(name(c) for c in candidates[:8])
        raise OperationError(f"{query!r} matches {len(candidates)} {what}s {where}: {names}. "
                             "Be more specific.".replace("  ", " "))
    return candidates[0]


def _find_in_config(source: Config, query: str, db: ModDatabase | None) -> list[ModEntry]:
    """Mods in a configuration matching a title, mod ID or Workshop ID; with the mod
    database, readable names work too (some mods store a LOC_ key as their title)."""
    hits = source.find(query)
    if db is None:
        return hits
    q = query.strip().lower()
    readable_exact = [m for m in source.mods if db.display_name(m.key, m.title).lower() == q]
    if readable_exact:
        return readable_exact
    if hits and any(q == h.title.lower() or q in (h.key, h.workshop_id.lower()) for h in hits):
        return hits
    seen = {h.key for h in hits}
    return hits + [m for m in source.mods
                   if m.key not in seen and q in db.display_name(m.key, m.title).lower()]


# --------------------------------------------------------------------------- #
# Building plans
# --------------------------------------------------------------------------- #

def plan_rebuild(source: Config, target_keys: list[str], db: ModDatabase | None,
                 donors: list[Config] = ()) -> Plan:
    """Keep the source's settings, replace its mods with `target_keys`.

    Mods already in the source keep their exact stored entry (same order);
    new ones are taken from another configuration if one has them, otherwise
    built from the mod database.
    """
    wanted = list(dict.fromkeys(k.lower() for k in target_keys))
    wanted_set = set(wanted)
    kept = [m for m in source.mods if m.key in wanted_set]
    have = {m.key for m in kept}
    donor_entries = {m.key: m for d in donors for m in d.mods}
    new = []
    for key in wanted:
        if key in have:
            continue
        if key in donor_entries:
            new.append(donor_entries[key])
        elif db is not None and key in db.mods:
            new.append(db.mods[key].to_entry())
        else:
            raise OperationError(f"cannot build an entry for mod {key}: not installed and "
                                 "not found in any other configuration")
    return _finish(source, kept + new, db)


def plan_remove(source: Config, queries: list[str], db: ModDatabase | None) -> Plan:
    drop = {_resolve_one(q, _find_in_config(source, q, db), "mod", "in this configuration", db).key
            for q in queries}
    return _finish(source, [m for m in source.mods if m.key not in drop], db)


def _entry_for(mod, donors: list[Config]) -> ModEntry:
    """Prefer the exact entry the game wrote in another configuration."""
    for d in donors:
        for m in d.mods:
            if m.key == mod.key:
                return m
    return mod.to_entry()


def plan_add(source: Config, queries: list[str], db: ModDatabase,
             donors: list[Config] = ()) -> Plan:
    mods = list(source.mods)
    for q in queries:
        mod = _resolve_one(q, db.find(q), "installed mod", db=db)
        if source.has(mod.mod_id):
            raise OperationError(f"{mod.display_name} is already in {source.name}")
        mods.append(_entry_for(mod, donors))
    return _finish(source, mods, db)


def plan_swap(source: Config, old_query: str, new_query: str, db: ModDatabase,
              donors: list[Config] = ()) -> Plan:
    old = _resolve_one(old_query, _find_in_config(source, old_query, db), "mod",
                       "in this configuration", db)
    new = _resolve_one(new_query, db.find(new_query), "installed mod", db=db)
    if source.has(new.mod_id):
        raise OperationError(f"{new.display_name} is already in {source.name}")
    entry = _entry_for(new, donors)
    mods = [entry if m.key == old.key else m for m in source.mods]
    return _finish(source, mods, db)


def add_settings_checks(plan: Plan, db: ModDatabase, index) -> Plan:
    """Also check the setup's leaders, civilizations and map against the new mods."""
    plan.issues.extend(check_settings(plan.source, {m.key for m in plan.mods}, db, index))
    return plan


# --------------------------------------------------------------------------- #
# Writing
# --------------------------------------------------------------------------- #

def build_bytes(plan: Plan) -> bytes:
    """Serialise the plan and prove the result is sound before anything is written."""
    src = plan.source
    original_mods = src.mods
    try:
        src.mods = plan.mods
        data = src.to_bytes()
    finally:
        src.mods = original_mods
    try:
        check = Config(data, name="output")
    except ConfigFormatError as exc:
        raise OperationError(f"output failed to re-parse: {exc}") from exc
    if [m.key for m in check.mods] != [m.key for m in plan.mods]:
        raise OperationError("output mod list does not match the plan")
    if check.settings_bytes() != src.settings_bytes():
        raise OperationError("output changed game settings; refusing to write")
    return data


def write(plan: Plan, out_path: Path, force: bool = False) -> tuple[Path, Path | None]:
    """Validate and write the plan. Returns (written path, backup path or None)."""
    errors = blocking(plan.issues)
    if errors and not force:
        raise OperationError("blocked by compatibility errors:\n  - "
                             + "\n  - ".join(e.message for e in errors)
                             + "\n(use --force to write anyway)")
    data = build_bytes(plan)
    backup = None
    if out_path.exists():
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = out_path.with_name(f"{out_path.name}.{stamp}.bak")
        shutil.copy2(out_path, backup)
    tmp = out_path.with_name(out_path.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(out_path)
    return out_path, backup
