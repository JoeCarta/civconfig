import pytest

from civconfig.cfgfile import Config, ConfigFormatError, ModEntry
from conftest import CHEAT_ID, HISTORIC_ID, LEGENDARY, LEGENDARY_ID, NO_CHEAT, ORIGINAL


def test_reads_mod_list():
    cfg = Config.load(ORIGINAL)
    assert len(cfg.mods) == 138
    assert cfg.has(CHEAT_ID)
    cheat = cfg.find("cheat menu")[0]
    assert cheat.title == "Advanced Cheat Menu (Light)"      # colour codes stripped
    assert cheat.workshop_id == "1528155583"


def test_round_trip_is_byte_identical():
    cfg = Config.load(ORIGINAL)
    assert cfg.to_bytes() == cfg.data


def test_remove_matches_file_verified_in_game():
    """Removing the cheat menu must give exactly the file that loaded in Civ VI."""
    cfg = Config.load(ORIGINAL)
    cfg.mods = [m for m in cfg.mods if m.key != CHEAT_ID]
    out = cfg.to_bytes()
    assert len(cfg.data) - len(out) == 384          # one 192-byte entry in each list
    assert out == NO_CHEAT.read_bytes()


def test_swap_keeps_count_and_settings():
    cfg = Config.load(NO_CHEAT)
    legendary = next(m for m in Config.load(LEGENDARY).mods if m.key == LEGENDARY_ID)
    cfg.mods = [legendary if m.key == HISTORIC_ID else m for m in cfg.mods]
    out = Config(cfg.to_bytes())
    assert len(out.mods) == 137
    assert out.has(LEGENDARY_ID) and not out.has(HISTORIC_ID)
    assert out.settings_bytes() == Config.load(NO_CHEAT).settings_bytes()


def test_new_entry_round_trips():
    entry = ModEntry.new("aaaaaaaa-0000-4000-8000-000000000001", "Shiny New Mod", "9000000001")
    cfg = Config.load(ORIGINAL)
    cfg.mods = cfg.mods + [entry]
    out = Config(cfg.to_bytes())
    assert len(out.mods) == 139
    added = out.mods[-1]
    assert (added.mod_id, added.title, added.workshop_id, added.enabled) == \
        (entry.mod_id, "Shiny New Mod", "9000000001", "1")


def test_empty_workshop_id_round_trips():
    entry = ModEntry.new("aaaaaaaa-0000-4000-8000-000000000009", "Local Mod")
    cfg = Config.load(ORIGINAL)
    cfg.mods = [entry]
    out = Config(cfg.to_bytes())
    assert out.mods[0].workshop_id == ""


def test_rejects_non_config():
    with pytest.raises(ConfigFormatError):
        Config(b"not a civ file at all")


def test_rejects_truncated_file():
    data = ORIGINAL.read_bytes()
    with pytest.raises(ConfigFormatError):
        Config(data[:9000])


def test_rejects_count_mismatch():
    data = bytearray(ORIGINAL.read_bytes())
    pos = data.find(bytes.fromhex("bb5e3088"))
    data[pos + 16] += 1                         # claim one more mod than there is
    with pytest.raises(ConfigFormatError):
        Config(bytes(data))
