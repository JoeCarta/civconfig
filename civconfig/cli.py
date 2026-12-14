"""Command-line interface: python -m civconfig <command> ..."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime
from contextlib import contextmanager
from pathlib import Path

from . import __version__
from .cfgfile import Config, ConfigFormatError
from .checks import ERROR, check_loadout, check_settings
from .moddb import ModDatabase
from . import state
from .content import ContentIndex
from .ops import (OperationError, Plan, add_settings_checks, plan_add, plan_rebuild, plan_remove,
                  plan_swap, write)

GAME_DIR_NAME = "Sid Meier's Civilization VI"


# --------------------------------------------------------------------------- #
# Default locations (Windows)
# --------------------------------------------------------------------------- #

def default_db() -> Path:
    local = os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))
    return Path(local) / "Firaxis Games" / GAME_DIR_NAME / "Mods.sqlite"


def default_saves() -> Path:
    home = Path.home()
    candidates = [home / "OneDrive" / "Documents", home / "Documents"]
    for docs in candidates:
        p = docs / "My Games" / GAME_DIR_NAME / "Saves" / "Single"
        if p.is_dir():
            return p
    return candidates[-1] / "My Games" / GAME_DIR_NAME / "Saves" / "Single"


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _saves(args) -> Path:
    return Path(args.saves) if args.saves else default_saves()


@contextmanager
def _open_db(args, required: bool = True):
    """Yield the mod database (or None if optional and missing); always closed after."""
    path = Path(args.db) if args.db else default_db()
    if not path.is_file():
        if required:
            raise OperationError(f"mod database not found at {path} (use --db)")
        yield None
        return
    db = ModDatabase(path)
    try:
        yield db
    finally:
        db.close()


def _config_path(name: str, saves: Path) -> Path:
    """Accept a full path, a file name, or a name without the extension."""
    p = Path(name)
    if p.is_file():
        return p
    for cand in (saves / name, saves / f"{name}.Civ6Cfg"):
        if cand.is_file():
            return cand
    matches = [c for c in saves.glob("*.Civ6Cfg") if name.lower() in c.stem.lower()]
    if len(matches) == 1:
        return matches[0]
    if matches:
        raise OperationError(f"{name!r} matches several configurations: "
                             + ", ".join(m.stem for m in matches))
    raise OperationError(f"configuration {name!r} not found in {saves}")


def _all_configs(saves: Path, skip: Path | None = None) -> list[Config]:
    out = []
    for p in sorted(saves.glob("*.Civ6Cfg")):
        if skip and p.resolve() == skip.resolve():
            continue
        try:
            out.append(Config.load(p))
        except (ConfigFormatError, OSError):
            pass
    return out


def _out_path(args, source: Path, suffix: str) -> Path:
    if args.out:
        out = Path(args.out)
        if not out.suffix:
            out = out.with_suffix(".Civ6Cfg")
        return out if out.is_absolute() or out.parent != Path(".") else source.parent / out
    if args.in_place:
        return source
    return source.with_name(f"{source.stem} ({suffix}).Civ6Cfg")


def _index(db: ModDatabase) -> ContentIndex:
    return ContentIndex(db, state.content_cache_path())


def _print_plan(plan: Plan, db: ModDatabase | None, show_all: bool = False) -> None:
    name = (lambda m: db.display_name(m.key, m.title)) if db else (lambda m: m.title)
    print(f"Configuration: {plan.source.name}")
    print(f"Mods: {len(plan.source.mods)} -> {len(plan.mods)}")
    for m in plan.added:
        print(f"  + {name(m)}")
    for m in plan.removed:
        print(f"  - {name(m)}")
    if not plan.added and not plan.removed:
        print("  (no mod changes)")
    _print_issues(plan.issues, show_all)


def _print_issues(issues, show_all: bool = False) -> None:
    hidden = 0
    if not show_all:
        issues, hidden = state.split_acknowledged(issues)
    note = f" ({hidden} acknowledged warning(s) hidden; --all-warnings to show)" if hidden else ""
    if not issues:
        print(f"Checks: no problems found.{note}")
        return
    errors = sum(i.level == ERROR for i in issues)
    print(f"Checks: {errors} error(s), {len(issues) - errors} warning(s){note}")
    for i in issues:
        print(f"  [{i.level.upper()}] {i.kind}: {i.message}")


def _report(args, payload: dict) -> None:
    if getattr(args, "report", None):
        Path(args.report).write_text(json.dumps(payload, indent=2, ensure_ascii=False),
                                     encoding="utf-8")
        print(f"Report written to {args.report}")


def _apply(args, plan: Plan, source_path: Path, suffix: str, db) -> int:
    if db is not None:
        add_settings_checks(plan, db, _index(db))
    _print_plan(plan, db, getattr(args, "all_warnings", False))
    payload = plan.summary()
    if args.dry_run:
        print("Dry run: nothing written.")
        _report(args, payload)
        return 0
    out = _out_path(args, source_path, suffix)
    written, backup = write(plan, out, force=args.force)
    payload.update(output=str(written), backup=str(backup) if backup else None)
    print(f"Wrote {written}")
    if backup:
        print(f"Backup of the previous file: {backup}")
    _report(args, payload)
    return 0


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #

def cmd_configs(args) -> int:
    with _open_db(args, required=False) as db:
        return _configs(args, db)


def _configs(args, db) -> int:
    saves = _saves(args)
    print(f"Configurations in {saves}:")
    for p in sorted(saves.glob("*.Civ6Cfg")):
        try:
            cfg = Config.load(p)
        except ConfigFormatError as exc:
            print(f"  {p.stem:40}  unreadable ({exc})")
            continue
        missing = sum(1 for m in cfg.mods if db and m.key not in db.mods)
        extra = f", {missing} not installed" if missing else ""
        print(f"  {p.stem:40}  {len(cfg.mods):4} mods{extra}")
    return 0


def cmd_groups(args) -> int:
    with _open_db(args) as db:
        for g in db.groups():
            mark = "*" if g.selected else " "
            print(f" {mark} {g.name:35} {len(g.enabled):4} mods enabled")
        print("(* = currently selected in Additional Content)")
    return 0


def cmd_list(args) -> int:
    with _open_db(args, required=False) as db:
        return _list(args, db)


def _list(args, db) -> int:
    path = _config_path(args.config, _saves(args))
    cfg = Config.load(path)
    print(f"{path.stem}: {len(cfg.mods)} mods")
    for m in sorted(cfg.mods, key=lambda m: (db.display_name(m.key, m.title) if db else m.title).lower()):
        title = db.display_name(m.key, m.title) if db else m.title
        flag = "" if (not db or m.key in db.mods) else "   <- not installed"
        print(f"  {title:55} {m.workshop_id or 'DLC/local':>12}{flag}")
    return 0


def _target_keys(args, db: ModDatabase, saves: Path) -> tuple[list[str], str]:
    if getattr(args, "from_config", None):
        other = Config.load(_config_path(args.from_config, saves))
        return [m.key for m in other.mods], f"configuration '{other.name}'"
    group = db.group(args.group)
    return group.enabled, f"mod group '{group.name}'"


def cmd_rebuild(args) -> int:
    saves = _saves(args)
    if args.all:
        return _rebuild_all(args, saves)
    if not args.config:
        raise OperationError("name a configuration, or use --all")
    path = _config_path(args.config, saves)
    source = Config.load(path)
    with _open_db(args) as db:
        keys, label = _target_keys(args, db, saves)
        print(f"Keeping the settings of '{path.stem}', using the mods of {label}.")
        plan = plan_rebuild(source, keys, db, donors=_all_configs(saves, skip=path))
        return _apply(args, plan, path, "rebuilt", db)


def _rebuild_all(args, saves: Path) -> int:
    """Rebuild every configuration (or those whose name contains --match) in one go."""
    if args.out:
        raise OperationError("--out names one file; with --all each result is saved as "
                             "'<name> (rebuilt)', or use --in-place")
    paths = [p for p in sorted(saves.glob("*.Civ6Cfg"))
             if not p.stem.endswith("(rebuilt)")
             and (not args.match or args.match.lower() in p.stem.lower())]
    if not paths:
        raise OperationError("no configurations to rebuild")
    results, failures = [], 0
    with _open_db(args) as db:
        keys, label = _target_keys(args, db, saves)
        index = _index(db)
        donors = _all_configs(saves)
        print(f"Rebuilding {len(paths)} configuration(s) with the mods of {label}"
              + (" (dry run)" if args.dry_run else "") + ".\n")
        for path in paths:
            row = {"source": path.name}
            try:
                plan = plan_rebuild(Config.load(path), keys, db, donors=donors)
                add_settings_checks(plan, db, index)
                shown, _ = state.split_acknowledged(plan.issues)
                errors = [i for i in shown if i.level == ERROR]
                row.update(plan.summary())
                status = f"+{len(plan.added)} -{len(plan.removed)}"
                missing = [i for i in shown if i.kind == "missing-content"]
                if missing:
                    status += f", {len(missing)} setting(s) need removed mods"
                if not args.dry_run:
                    written, _ = write(plan, _out_path(args, path, "rebuilt"), force=args.force)
                    row["output"] = str(written)
                    status += " -> written"
                elif errors:
                    status += f", {len(errors)} error(s)"
            except (OperationError, ConfigFormatError) as exc:
                failures += 1
                status = f"SKIPPED: {str(exc).splitlines()[0]}"
                row["error"] = str(exc)
            results.append(row)
            print(f"  {path.stem:45} {status}")
    print(f"\n{len(paths) - failures} done, {failures} skipped.")
    _report(args, {"batch": label, "results": results})
    return 1 if failures else 0


def cmd_diff(args) -> int:
    args.dry_run = True
    return cmd_rebuild(args)


def cmd_remove(args) -> int:
    path = _config_path(args.config, _saves(args))
    with _open_db(args, required=False) as db:
        plan = plan_remove(Config.load(path), args.mods, db)
        return _apply(args, plan, path, "edited", db)


def cmd_add(args) -> int:
    path = _config_path(args.config, _saves(args))
    with _open_db(args) as db:
        plan = plan_add(Config.load(path), args.mods, db,
                        donors=_all_configs(_saves(args), skip=path))
        return _apply(args, plan, path, "edited", db)


def cmd_swap(args) -> int:
    path = _config_path(args.config, _saves(args))
    with _open_db(args) as db:
        plan = plan_swap(Config.load(path), args.old, args.new, db,
                         donors=_all_configs(_saves(args), skip=path))
        return _apply(args, plan, path, "edited", db)


def cmd_check(args) -> int:
    saves = _saves(args)
    with _open_db(args) as db:
        if args.config:
            cfg = Config.load(_config_path(args.config, saves))
            mods, label = cfg.mods, f"configuration '{cfg.name}'"
        else:
            cfg = None
            group = db.group(args.group)
            mods = [db.mods[k].to_entry() for k in group.enabled]
            label = f"mod group '{group.name}'"
        print(f"Checking {label}: {len(mods)} mods")
        issues = check_loadout(mods, db)
        if cfg is not None:
            issues += check_settings(cfg, {m.key for m in mods}, db, _index(db))
        if args.ack:
            added = state.acknowledge([i for i in issues if i.level != ERROR])
            print(f"Acknowledged {added} new warning(s); they will be hidden from now on "
                  "(errors are never hidden).")
        _print_issues(issues, args.all_warnings)
        _report(args, {"checked": label, "mods": len(mods),
                       "issues": [i.as_dict() for i in issues]})
        return 1 if any(i.level == ERROR for i in issues) else 0


# --------------------------------------------------------------------------- #
# Audit: what changed since last time (run by hand or on a schedule)
# --------------------------------------------------------------------------- #

TASK_NAME = "CivConfig audit"


def cmd_audit(args) -> int:
    if args.install_task or args.remove_task:
        return _task(args)
    saves = _saves(args)
    with _open_db(args) as db:
        now = {k: m.last_write for k, m in db.mods.items() if not m.official}
        before = state.audit_snapshot()
        prev = (before or {}).get("mods", {})
        updated = sorted(k for k in now if k in prev and now[k] != prev[k])
        removed = sorted(k for k in prev if k not in db.mods)
        added = sorted(k for k in now if prev and k not in prev)
        changed = set(updated) | set(removed)

        print("CivConfig audit" + (f" (since {before['when']})" if before else " (first run: baseline)"))
        if before:
            print(f"  Mods updated: {len(updated)}   removed: {len(removed)}   new: {len(added)}")
            for k in updated:
                print(f"    updated: {db.display_name(k)}")
            for k in removed:
                print(f"    removed: {prev_names(before).get(k, k)}")

        stale_rows, affected = [], []
        for cfg in _all_configs(saves):
            missing = [m for m in cfg.mods if m.key not in db.mods]
            hit = [m for m in cfg.mods if m.key in changed]
            if missing:
                stale_rows.append((cfg.name, len(missing)))
            if hit:
                affected.append((cfg.name, [db.display_name(m.key, m.title) for m in hit]))
        if affected:
            print(f"  Configurations using a mod that changed: {len(affected)}")
            for name, mods in affected:
                print(f"    {Path(name).stem}: {', '.join(mods[:4])}" + (" ..." if len(mods) > 4 else ""))
        print(f"  Configurations with uninstalled mods: {len(stale_rows)}")
        for name, n in stale_rows:
            print(f"    {Path(name).stem}: {n} not installed")

        group = db.group(None)
        issues = check_loadout([db.mods[k].to_entry() for k in group.enabled], db)
        shown, hidden = state.split_acknowledged(issues)
        print(f"  Selected mod group '{group.name}': {len(shown)} new problem(s)"
              + (f", {hidden} acknowledged" if hidden else ""))
        for i in shown:
            print(f"    [{i.level.upper()}] {i.kind}: {i.message}")

        snapshot = {"when": datetime.now().strftime("%Y-%m-%d %H:%M"), "mods": now,
                    "names": {k: db.mods[k].display_name for k in now}}
        if not args.no_save:
            state.save_audit_snapshot(snapshot)
        attention = bool(changed and affected) or bool(shown)
        _report(args, {"when": snapshot["when"], "updated": [db.display_name(k) for k in updated],
                       "removed": removed, "affected_configs": dict(affected),
                       "configs_with_uninstalled_mods": dict(stale_rows),
                       "issues": [i.as_dict() for i in shown]})
        if args.notify and attention and os.name == "nt":
            _notify("CivConfig", f"{len(affected)} config(s) use changed mods; "
                                 f"{len(shown)} new problem(s). See {state.home()}")
        return 1 if attention else 0


def prev_names(snapshot: dict) -> dict:
    return snapshot.get("names", {})


def _notify(title: str, text: str) -> None:
    """Best-effort Windows tray notification (no extra modules needed)."""
    ps = ("Add-Type -AssemblyName System.Windows.Forms;"
          "$n=New-Object System.Windows.Forms.NotifyIcon;"
          "$n.Icon=[System.Drawing.SystemIcons]::Information;$n.Visible=$true;"
          f"$n.ShowBalloonTip(10000,'{title}','{text.replace(chr(39), '')}','Info');"
          "Start-Sleep -Seconds 10;$n.Dispose()")
    try:
        subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps])
    except OSError:
        pass


def _task(args) -> int:
    """Register or remove a daily Windows scheduled task that runs the audit."""
    if os.name != "nt":
        raise OperationError("scheduled tasks are only supported on Windows")
    if args.remove_task:
        subprocess.run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"], check=False)
        return 0
    home = state.home()
    home.mkdir(parents=True, exist_ok=True)
    package_dir = Path(__file__).resolve().parent.parent
    runner = home / "run-audit.cmd"
    extra = (f' --db "{args.db}"' if args.db else "") + (f' --saves "{args.saves}"' if args.saves else "")
    runner.write_text(
        "@echo off\r\n"
        f'cd /d "{package_dir}"\r\n'
        f'echo ===== %date% %time% >> "{home / "audit-log.txt"}"\r\n'
        f'"{sys.executable}" -m civconfig{extra} audit --notify --report "{home / "last-audit.json"}"'
        f' >> "{home / "audit-log.txt"}" 2>&1\r\n', encoding="utf-8")
    result = subprocess.run(["schtasks", "/Create", "/TN", TASK_NAME, "/TR", f'"{runner}"',
                             "/SC", "DAILY", "/ST", args.time, "/F"], check=False)
    if result.returncode == 0:
        print(f"Scheduled '{TASK_NAME}' daily at {args.time}. Log: {home / 'audit-log.txt'}")
    return result.returncode


# --------------------------------------------------------------------------- #

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="civconfig",
        description="Carry Civilization VI game configurations over to a new set of mods, "
                    "and check mod loadouts for problems before launching the game.")
    p.add_argument("--version", action="version", version=f"civconfig {__version__}")
    p.add_argument("--db", help="path to Mods.sqlite (default: the game's own)")
    p.add_argument("--saves", help="folder of .Civ6Cfg files (default: Saves\\Single)")
    sub = p.add_subparsers(dest="command", required=True)

    def writer(sp):
        sp.add_argument("--out", help="name or path of the new configuration")
        sp.add_argument("--in-place", action="store_true",
                        help="overwrite the source (a timestamped backup is kept)")
        sp.add_argument("--dry-run", action="store_true", help="show the changes, write nothing")
        sp.add_argument("--force", action="store_true", help="write even if checks find errors")
        sp.add_argument("--report", help="also write a JSON report to this file")
        sp.add_argument("--all-warnings", action="store_true",
                        help="also show warnings you acknowledged with check --ack")

    sp = sub.add_parser("configs", help="list saved configurations")
    sp.set_defaults(func=cmd_configs)

    sp = sub.add_parser("groups", help="list the game's mod groups")
    sp.set_defaults(func=cmd_groups)

    sp = sub.add_parser("list", help="list the mods stored in a configuration")
    sp.add_argument("config")
    sp.set_defaults(func=cmd_list)

    for name, func, help_ in (("rebuild", cmd_rebuild, "new configuration: old settings + new mods"),
                              ("diff", cmd_diff, "show what rebuild would change")):
        sp = sub.add_parser(name, help=help_)
        sp.add_argument("config", nargs="?", help="configuration whose settings to keep")
        sp.add_argument("--all", action="store_true", help="do every configuration in the folder")
        sp.add_argument("--match", help="with --all: only configurations whose name contains this")
        src = sp.add_mutually_exclusive_group()
        src.add_argument("--group", help="mod group to use (default: the selected one)")
        src.add_argument("--from", dest="from_config", help="use the mods of another configuration")
        writer(sp)
        sp.set_defaults(func=func)

    sp = sub.add_parser("remove", help="remove mods from a configuration")
    sp.add_argument("config")
    sp.add_argument("mods", nargs="+", help="mod name, mod ID or Workshop ID")
    writer(sp)
    sp.set_defaults(func=cmd_remove)

    sp = sub.add_parser("add", help="add installed mods to a configuration")
    sp.add_argument("config")
    sp.add_argument("mods", nargs="+")
    writer(sp)
    sp.set_defaults(func=cmd_add)

    sp = sub.add_parser("swap", help="replace one mod with another")
    sp.add_argument("config")
    sp.add_argument("old")
    sp.add_argument("new")
    writer(sp)
    sp.set_defaults(func=cmd_swap)

    sp = sub.add_parser("check", help="check a configuration or mod group for problems")
    sp.add_argument("config", nargs="?", help="configuration (default: check a mod group)")
    sp.add_argument("--group", help="mod group to check (default: the selected one)")
    sp.add_argument("--report", help="also write a JSON report to this file")
    sp.add_argument("--ack", action="store_true",
                    help="acknowledge the current warnings so later runs only show new ones")
    sp.add_argument("--all-warnings", action="store_true", help="show acknowledged warnings too")
    sp.set_defaults(func=cmd_check)

    sp = sub.add_parser("audit", help="what changed since the last audit: updated or removed "
                                      "mods, affected configurations, new conflicts")
    sp.add_argument("--report", help="also write a JSON report to this file")
    sp.add_argument("--no-save", action="store_true", help="don't update the audit baseline")
    sp.add_argument("--notify", action="store_true", help="Windows notification if action is needed")
    sp.add_argument("--install-task", action="store_true",
                    help="run the audit daily with Windows Task Scheduler")
    sp.add_argument("--time", default="18:00", help="with --install-task: time of day (HH:MM)")
    sp.add_argument("--remove-task", action="store_true", help="remove the scheduled task")
    sp.set_defaults(func=cmd_audit)
    return p


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (OperationError, ConfigFormatError, LookupError, FileNotFoundError) as exc:
        print(f"civconfig: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
