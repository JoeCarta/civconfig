"""Compatibility checks for a mod loadout, run before a configuration is written."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from .cfgfile import ModEntry
from .moddb import ModDatabase

ERROR = "error"      # blocks writing
WARNING = "warning"  # reported, does not block


@dataclass
class Issue:
    level: str
    kind: str
    message: str
    key: str = ""        # stable id, so a warning can be acknowledged and hidden later

    def as_dict(self) -> dict:
        return {"level": self.level, "kind": self.kind, "message": self.message}


def check_loadout(mods: list[ModEntry], db: ModDatabase | None) -> list[Issue]:
    issues: list[Issue] = []

    # Duplicate entries (would confuse the game).
    seen: dict[str, ModEntry] = {}
    for m in mods:
        if m.key in seen:
            issues.append(Issue(ERROR, "duplicate", f"{m.title} is listed twice"))
        seen[m.key] = m

    if db is None:
        return issues
    keys = set(seen)

    # Mods that are no longer installed.
    for m in mods:
        if m.key not in db.mods:
            wid = f" (Workshop {m.workshop_id})" if m.workshop_id else ""
            issues.append(Issue(WARNING, "not-installed",
                                f"{m.title}{wid} is not installed; the game will skip it"))

    # Declared dependencies and blocks.
    for key in sorted(keys):
        mod = db.mods.get(key)
        if not mod:
            continue
        for other_id, other_title in mod.dependencies:
            if other_id.lower() not in keys:
                issues.append(Issue(ERROR, "missing-dependency",
                                    f"{mod.display_name} needs {db.display_name(other_id, other_title)}, "
                                    "which is not enabled"))
        for other_id, other_title in mod.blocks:
            if other_id.lower() in keys:
                issues.append(Issue(ERROR, "blocked",
                                    f"{mod.display_name} declares it cannot run with "
                                    f"{db.display_name(other_id, other_title)}"))

    # Two or more mods replacing the same interface script: only one can win.
    by_target: dict[str, dict[str, tuple[str, int]]] = defaultdict(dict)
    label: dict[str, str] = {}
    for r in db.replacements(keys):
        tkey = r.target.lower()
        label.setdefault(tkey, r.target)
        prev = by_target[tkey].get(r.mod_key)
        if prev is None or r.load_order > prev[1]:
            by_target[tkey][r.mod_key] = (r.how, r.load_order)
    for tkey, mods_for in sorted(by_target.items()):
        if len(mods_for) < 2:
            continue
        ranked = sorted(mods_for.items(), key=lambda kv: kv[1][1])
        names = ", ".join(f"{db.display_name(k)} (load order {order})"
                          for k, (how, order) in ranked)
        winner = db.display_name(ranked[-1][0])
        issues.append(Issue(WARNING, "ui-conflict",
                            f"'{label[tkey]}' is replaced by {len(mods_for)} mods: {names}. "
                            f"Only {winner} wins unless the mods were made to work together.",
                            key="ui-conflict:" + tkey + ":" + ",".join(sorted(mods_for))))
    return issues


def check_settings(cfg, enabled_keys: set[str], db: ModDatabase, index) -> list[Issue]:
    """Settings (leaders, civilizations, map) whose only providing mods are not enabled."""
    from .content import missing_content
    issues = []
    for miss in missing_content(cfg, enabled_keys, db, index):
        issues.append(Issue(WARNING, "missing-content",
                            f"the setup uses {miss.what} {miss.name}, which comes from "
                            f"{' / '.join(miss.providers)}; that mod is not enabled, so the game "
                            "can't load this setup as saved",
                            key=f"missing-content:{miss.name.lower()}"))
    return issues


def blocking(issues: list[Issue]) -> list[Issue]:
    return [i for i in issues if i.level == ERROR]
