import pytest

from civconfig.cfgfile import Config
from civconfig.checks import check_loadout
from civconfig.cli import main
from civconfig.ops import OperationError, build_bytes, plan_add, plan_rebuild, plan_remove, plan_swap, write
from conftest import (BLOCK_ID, CHEAT_ID, DEP_ID, HISTORIC_ID, LEGENDARY, LEGENDARY_ID, NEW_ID,
                      NO_CHEAT, ORIGINAL, TOP_A, TOP_B)


def kinds(issues):
    return sorted(i.kind for i in issues)


# ---------------------------------------------------------------- rebuild ---
def test_rebuild_keeps_settings_and_uses_group_mods(db):
    source = Config.load(ORIGINAL)
    plan = plan_rebuild(source, db.group().enabled, db)
    assert [m.mod_id for m in plan.added] == [NEW_ID]
    assert [m.mod_id for m in plan.removed] == [CHEAT_ID]
    out = Config(build_bytes(plan))
    assert len(out.mods) == 138
    assert out.has(NEW_ID) and not out.has(CHEAT_ID)
    assert out.settings_bytes() == source.settings_bytes()


def test_rebuild_prefers_entries_from_other_configs(db):
    source = Config.load(NO_CHEAT)
    target = [m.key for m in source.mods if m.key != HISTORIC_ID] + [LEGENDARY_ID]
    plan = plan_rebuild(source, target, db, donors=[Config.load(LEGENDARY)])
    donor_entry = next(m for m in Config.load(LEGENDARY).mods if m.key == LEGENDARY_ID)
    assert plan.added[0].raw == donor_entry.raw


def test_rebuild_unknown_mod_fails(db):
    with pytest.raises(OperationError):
        plan_rebuild(Config.load(ORIGINAL), ["ffffffff-ffff-4fff-8fff-ffffffffffff"], db)


# ------------------------------------------------------ remove / add / swap ---
def test_remove_by_name(db):
    plan = plan_remove(Config.load(ORIGINAL), ["advanced cheat"], db)
    assert build_bytes(plan) == NO_CHEAT.read_bytes()


def test_remove_ambiguous_name_is_refused(db):
    with pytest.raises(OperationError, match="matches"):
        plan_remove(Config.load(ORIGINAL), ["the"], db)


def test_add_and_swap(db):
    plan = plan_add(Config.load(ORIGINAL), ["shiny new"], db)
    assert Config(build_bytes(plan)).has(NEW_ID)
    plan = plan_swap(Config.load(ORIGINAL), "historic speed", "legendary speed", db)
    out = Config(build_bytes(plan))
    assert out.has(LEGENDARY_ID) and not out.has(HISTORIC_ID) and len(out.mods) == 138


def test_add_existing_mod_is_refused(db):
    with pytest.raises(OperationError, match="already"):
        plan_add(Config.load(ORIGINAL), ["advanced cheat"], db)


# ------------------------------------------------------------------ checks ---
def test_missing_dependency_is_an_error(db):
    mods = [db.mods[DEP_ID].to_entry()]
    assert "missing-dependency" in kinds(check_loadout(mods, db))
    mods.append(db.mods[NEW_ID].to_entry())
    assert "missing-dependency" not in kinds(check_loadout(mods, db))


def test_block_is_an_error(db):
    mods = [db.mods[BLOCK_ID].to_entry(), db.mods[CHEAT_ID].to_entry()]
    assert "blocked" in kinds(check_loadout(mods, db))


def test_ui_conflict_names_the_winner(db):
    issues = check_loadout([db.mods[TOP_A].to_entry(), db.mods[TOP_B].to_entry()], db)
    conflict = next(i for i in issues if i.kind == "ui-conflict")
    assert "TopPanel" in conflict.message and "Only Top Bar B wins" in conflict.message


def test_not_installed_and_duplicates(db):
    cfg = Config.load(ORIGINAL)
    ghost = cfg.mods[0]
    db.mods.pop(ghost.key)
    issues = check_loadout(cfg.mods + [cfg.mods[1]], db)
    assert "not-installed" in kinds(issues) and "duplicate" in kinds(issues)


# ------------------------------------------------------------------- write ---
def test_blocking_errors_stop_the_write(db, tmp_path):
    plan = plan_add(Config.load(ORIGINAL), ["needs shiny"], db)
    out = tmp_path / "x.Civ6Cfg"
    with pytest.raises(OperationError, match="blocked"):
        write(plan, out)
    assert not out.exists()
    write(plan, out, force=True)
    assert out.exists()


def test_overwrite_keeps_backup(db, tmp_path):
    out = tmp_path / "x.Civ6Cfg"
    out.write_bytes(ORIGINAL.read_bytes())
    plan = plan_remove(Config.load(out), ["advanced cheat"], db)
    written, backup = write(plan, out)
    assert backup and backup.read_bytes() == ORIGINAL.read_bytes()
    assert written.read_bytes() == NO_CHEAT.read_bytes()


# --------------------------------------------------------------------- CLI ---
def test_cli_rebuild_writes_new_file(db_path, saves, capsys):
    rc = main(["--db", str(db_path), "--saves", str(saves),
               "rebuild", "full_map_immersive_AI", "--out", "rebuilt"])
    assert rc == 0
    out = Config.load(saves / "rebuilt.Civ6Cfg")
    assert out.has(NEW_ID) and not out.has(CHEAT_ID)
    assert "+ Shiny New Mod" in capsys.readouterr().out


def test_cli_dry_run_writes_nothing(db_path, saves):
    before = sorted(p.name for p in saves.iterdir())
    assert main(["--db", str(db_path), "--saves", str(saves),
                 "diff", "full_map_immersive_AI"]) == 0
    assert sorted(p.name for p in saves.iterdir()) == before


def test_cli_check_group_exit_code(db_path, saves):
    args = ["--db", str(db_path), "--saves", str(saves), "check"]
    assert main(args) == 0                       # selected group is fine
    assert main(args + ["--group", "Broken"]) == 1   # missing dependency


def test_cli_reports_errors_cleanly(db_path, saves, capsys):
    assert main(["--db", str(db_path), "--saves", str(saves), "list", "nope"]) == 2
    assert "not found" in capsys.readouterr().err
