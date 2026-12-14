"""Shared test fixtures.

Real configurations saved by the game are in ../fixtures. The mod database is a
small synthetic Mods.sqlite with the same tables the game uses, built here so
the tests run without the game installed.
"""

import shutil
import sqlite3
from pathlib import Path

import pytest

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"

ORIGINAL = FIXTURES / "full_map_immersive_AI.Civ6Cfg"            # 138 mods, has cheat menu
NO_CHEAT = FIXTURES / "full_map_immersive_AI_no_cheat.Civ6Cfg"     # hand-edited, loaded in game
LEGENDARY = FIXTURES / "full_map_immersive_AI_legendary.Civ6Cfg"   # hand-edited speed swap

CHEAT_ID = "f1e02dd3-6a94-47c4-a2d7-1d5219d8a40e"
HISTORIC_ID = "6f919f67-60fe-467d-8b3d-d1a08108d4d8"
LEGENDARY_ID = "82c4105e-b05b-4e3a-9824-cbbcbf3588d8"
NEW_ID = "aaaaaaaa-0000-4000-8000-000000000001"       # installed, in no config
DEP_ID = "bbbbbbbb-0000-4000-8000-000000000002"       # needs NEW_ID
BLOCK_ID = "cccccccc-0000-4000-8000-000000000003"     # blocks the cheat menu
TOP_A = "dddddddd-0000-4000-8000-000000000004"        # replaces TopPanel
TOP_B = "eeeeeeee-0000-4000-8000-000000000005"        # also replaces TopPanel
MAPS_ID = "ffffffff-0000-4000-8000-000000000006"      # ships GiantEarth.lua (the fixture's map)
DIDO_ID = "abababab-0000-4000-8000-000000000007"      # defines LEADER_DIDO (used in a slot)

SCHEMA = """
CREATE TABLE ScannedFiles (ScannedFileRowId INTEGER PRIMARY KEY, Path TEXT, LastWriteTime INTEGER);
CREATE TABLE Mods (ModRowId INTEGER PRIMARY KEY, ScannedFileRowId INTEGER, ModId TEXT, Version INTEGER);
CREATE TABLE ModProperties (ModRowId INTEGER, Name TEXT, Value TEXT);
CREATE TABLE LocalizedText (ModRowId INTEGER, Tag TEXT, Locale TEXT, Text TEXT);
CREATE TABLE ModGroups (ModGroupRowId INTEGER PRIMARY KEY, Name TEXT, CanDelete INTEGER,
                        Selected INTEGER, SortIndex INTEGER);
CREATE TABLE ModGroupItems (ModGroupRowId INTEGER, ModRowId INTEGER, Disabled INTEGER);
CREATE TABLE Components (ComponentRowId INTEGER PRIMARY KEY, ModRowId INTEGER,
                         ComponentId TEXT, ComponentType TEXT);
CREATE TABLE ComponentProperties (ComponentRowId INTEGER, Name TEXT, Value TEXT);
CREATE TABLE ModFiles (FileRowId INTEGER PRIMARY KEY, ModRowId INTEGER, Path TEXT);
CREATE TABLE ComponentFiles (ComponentRowId INTEGER, FileRowId INTEGER, Priority INTEGER);
CREATE TABLE ModRelationships (ModRowId INTEGER, OtherModId TEXT, Relationship TEXT,
                               OtherModTitle TEXT);
"""

WS = "C:/Program Files (x86)/Steam/steamapps/workshop/content/289070/{}/x.modinfo"


def _make_db(path: Path, original_mod_ids: list[tuple[str, str, str]], mods_dir: Path) -> None:
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    rows = {}

    def add(mod_id, name, workshop="", mod_path=None):
        row = len(rows) + 1
        mod_path = mod_path or (WS.format(workshop) if workshop else "../../../DLC/Pack/pack.modinfo")
        con.execute("INSERT INTO ScannedFiles VALUES (?,?,0)", (row, mod_path))
        con.execute("INSERT INTO Mods VALUES (?,?,?,1)", (row, row, mod_id))
        con.execute("INSERT INTO ModProperties VALUES (?,?,?)", (row, "Name", name))
        rows[mod_id.lower()] = row
        return row

    for mod_id, name, workshop in original_mod_ids:
        add(mod_id, name, workshop)
    add(LEGENDARY_ID, "Legendary Speed", "1775627628")
    add(NEW_ID, "Shiny New Mod", "9000000001")
    dep = add(DEP_ID, "Needs Shiny", "9000000002")
    blk = add(BLOCK_ID, "Honest Mode", "9000000003")
    con.execute("INSERT INTO ModRelationships VALUES (?,?,?,?)", (dep, NEW_ID, "Dependency", "Shiny New Mod"))
    con.execute("INSERT INTO ModRelationships VALUES (?,?,?,?)", (blk, CHEAT_ID, "Block", "Cheat Menu"))

    comp = 0
    for mod_id, name in ((TOP_A, "Top Bar A"), (TOP_B, "Top Bar B")):
        row = add(mod_id, name, "90000000" + mod_id[0])
        comp += 1
        con.execute("INSERT INTO Components VALUES (?,?,?,?)", (comp, row, "c", "ReplaceUIScript"))
        con.execute("INSERT INTO ComponentProperties VALUES (?,?,?)", (comp, "LuaContext", "TopPanel"))
        con.execute("INSERT INTO ComponentProperties VALUES (?,?,?)",
                    (comp, "LoadOrder", "10000" if mod_id == TOP_A else "15000"))

    maps = add(MAPS_ID, "Fake Maps Pack", "9000000006")
    con.execute("INSERT INTO ModFiles VALUES (1,?,?)", (maps, "Maps/GiantEarth/GiantEarth.lua"))
    dido_dir = mods_dir / "dido"
    (dido_dir / "Data").mkdir(parents=True)
    (dido_dir / "Data" / "Dido.xml").write_text(
        '<GameData><Types><Row Type="LEADER_DIDO" Kind="KIND_LEADER"/></Types>'
        '<LeaderTraits><Row LeaderType="LEADER_TRAJAN" TraitType="X"/></LeaderTraits></GameData>')
    dido = add(DIDO_ID, "Fake Dido", "9000000007", mod_path=(dido_dir / "dido.modinfo").as_posix())
    con.execute("INSERT INTO ModFiles VALUES (2,?,?)", (dido, "Data/Dido.xml"))

    # Group 1: everything from the original config minus the cheat menu, plus NEW_ID (selected).
    con.execute("INSERT INTO ModGroups VALUES (1,'Main',1,1,0)")
    for key, row in rows.items():
        enabled = key not in (CHEAT_ID, DEP_ID, BLOCK_ID, TOP_A, TOP_B, LEGENDARY_ID, DIDO_ID, MAPS_ID)
        con.execute("INSERT INTO ModGroupItems VALUES (1,?,?)", (row, 0 if enabled else 1))
    con.execute("INSERT INTO ModGroups VALUES (2,'Broken',1,0,1)")
    for key in (DEP_ID,):
        con.execute("INSERT INTO ModGroupItems VALUES (2,?,0)", (rows[key],))
    con.commit()
    con.close()


@pytest.fixture(autouse=True)
def civconfig_home(tmp_path, monkeypatch) -> Path:
    """Keep CivConfig's own state (cache, acknowledgements, audit) inside the test folder."""
    home = tmp_path / "civconfig-home"
    monkeypatch.setenv("CIVCONFIG_HOME", str(home))
    return home


@pytest.fixture
def saves(tmp_path) -> Path:
    """A Saves\\Single folder holding copies of the real configurations."""
    folder = tmp_path / "Single"
    folder.mkdir()
    for f in (ORIGINAL, LEGENDARY):
        shutil.copy(f, folder / f.name)
    return folder


@pytest.fixture
def db_path(tmp_path) -> Path:
    from civconfig.cfgfile import Config
    original = Config.load(ORIGINAL)
    path = tmp_path / "Mods.sqlite"
    _make_db(path, [(m.mod_id, m.title, m.workshop_id) for m in original.mods], tmp_path / "mods")
    return path


@pytest.fixture
def db(db_path):
    from civconfig.moddb import ModDatabase
    with ModDatabase(db_path) as database:
        yield database
