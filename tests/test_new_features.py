"""Settings-vs-mods check, batch rebuild, acknowledged warnings and the audit."""

import sqlite3

from civconfig.cfgfile import Config
from civconfig.cli import main
from civconfig.content import ContentIndex, defined_types, missing_content, used_content
from conftest import DIDO_ID, MAPS_ID, ORIGINAL, TOP_A, TOP_B


# ------------------------------------------------------------ used content ---
def test_reads_slots_and_map_from_real_config():
    used = used_content(Config.load(ORIGINAL))
    assert used.map_script == "GiantEarth.lua"
    assert {"LEADER_TRAJAN", "LEADER_DIDO", "LEADER_WILHELMINA"} <= used.leaders
    assert "CIVILIZATION_ROME" in used.civilizations
    assert not any(c.startswith("CIVILIZATION_LEVEL_") for c in used.civilizations)
    assert len(used.leaders) == 48


def test_defined_types_ignores_mere_mentions():
    text = ('<Row Type="LEADER_A" Kind="KIND_LEADER"/>\n'
            "INSERT INTO Types (Type, Kind) VALUES ('CIVILIZATION_B', 'KIND_CIVILIZATION');\n"
            '<Row Kind="KIND_LEADER" Type="LEADER_C"/>\n'
            '<Row LeaderType="LEADER_TRAJAN" TraitType="TRAIT_X"/>\n'
            '<Row Type="CIVILIZATION_LEVEL_FULL_CIV" Kind="KIND_CIVILIZATION"/>')
    assert defined_types(text) == {"LEADER_A", "CIVILIZATION_B", "LEADER_C"}


# ------------------------------------------------------- missing content ---
def test_map_and_leader_from_removed_mods_are_flagged(db):
    cfg = Config.load(ORIGINAL)
    cfg.mods = cfg.mods + [db.mods[DIDO_ID].to_entry()]       # the setup was saved with Fake Dido
    keys = {m.key for m in cfg.mods} - {DIDO_ID}               # ...which the new loadout drops
    index = ContentIndex(db)
    found = {(m.what, m.name) for m in missing_content(cfg, keys, db, index)}
    assert found == {("map script", "GiantEarth.lua"), ("leader", "LEADER_DIDO")}
    found = {m.name for m in missing_content(cfg, keys | {MAPS_ID, DIDO_ID}, db, index)}
    assert found == set()                                      # fine once both are on


def test_content_cache_is_reused(db, tmp_path):
    cache = tmp_path / "cache.json"
    first = ContentIndex(db, cache)
    assert first.types_defined_by(db.mods[DIDO_ID]) == {"LEADER_DIDO"}
    first.save()
    second = ContentIndex(db, cache)
    assert second._cache[DIDO_ID]["types"] == ["LEADER_DIDO"]


def test_rebuild_reports_missing_content(db_path, saves, capsys):
    main(["--db", str(db_path), "--saves", str(saves), "diff", "full_map_immersive_AI"])
    out = capsys.readouterr().out
    assert "missing-content" in out and "GiantEarth.lua" in out and "Fake Maps Pack" in out


# ----------------------------------------------------------- batch rebuild ---
def test_rebuild_all_writes_one_file_per_config(db_path, saves, capsys):
    assert main(["--db", str(db_path), "--saves", str(saves), "rebuild", "--all"]) == 0
    made = sorted(p.name for p in saves.glob("*(rebuilt).Civ6Cfg"))
    assert len(made) == 2
    assert "2 done, 0 skipped" in capsys.readouterr().out


def test_rebuild_all_match_and_dry_run(db_path, saves):
    before = sorted(p.name for p in saves.iterdir())
    assert main(["--db", str(db_path), "--saves", str(saves), "rebuild", "--all",
                 "--match", "legendary", "--dry-run"]) == 0
    assert sorted(p.name for p in saves.iterdir()) == before


def test_rebuild_all_refuses_out(db_path, saves):
    assert main(["--db", str(db_path), "--saves", str(saves), "rebuild", "--all",
                 "--out", "x"]) == 2


# -------------------------------------------------------------- acknowledge ---
def _enable_top_bar_mods(db_path):
    con = sqlite3.connect(db_path)
    con.execute("UPDATE ModGroupItems SET Disabled = 0 WHERE ModRowId IN "
                "(SELECT ModRowId FROM Mods WHERE ModId IN (?, ?))", (TOP_A, TOP_B))
    con.commit()
    con.close()


def test_ack_hides_known_warnings_only(db_path, saves, capsys):
    _enable_top_bar_mods(db_path)
    base = ["--db", str(db_path), "--saves", str(saves), "check"]
    main(base)
    assert "ui-conflict" in capsys.readouterr().out
    main(base + ["--ack"])
    capsys.readouterr()
    main(base)
    out = capsys.readouterr().out
    assert "ui-conflict" not in out and "1 acknowledged warning(s) hidden" in out
    main(base + ["--all-warnings"])
    assert "ui-conflict" in capsys.readouterr().out


# -------------------------------------------------------------------- audit ---
def test_audit_detects_updated_mod_and_affected_configs(db_path, saves, capsys):
    base = ["--db", str(db_path), "--saves", str(saves), "audit"]
    main(base)
    assert "first run" in capsys.readouterr().out
    assert main(base) == 0                                   # nothing changed
    capsys.readouterr()
    con = sqlite3.connect(db_path)                           # a "Steam update" of the cheat menu
    con.execute("UPDATE ScannedFiles SET LastWriteTime = 42 WHERE ScannedFileRowId = "
                "(SELECT ScannedFileRowId FROM Mods WHERE ModId = "
                "'f1e02dd3-6a94-47c4-a2d7-1d5219d8a40e')")
    con.commit()
    con.close()
    assert main(base) == 1
    out = capsys.readouterr().out
    assert "updated: Advanced Cheat Menu (Light)" in out
    assert "full_map_immersive_AI: Advanced Cheat Menu (Light)" in out


def test_audit_no_save_keeps_baseline(db_path, saves, capsys):
    base = ["--db", str(db_path), "--saves", str(saves), "audit"]
    main(base + ["--no-save"])
    main(base)
    assert capsys.readouterr().out.count("first run") == 2
