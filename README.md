# CivConfig

**Carry a Civilization VI game setup over to a new set of mods, and catch mod conflicts before the game loads.**

Practicum project for CSCI Automation Engineering (Fall 2026), Joseph Cartafalsa.

---

## The problem

In Civilization VI you set up a game on the *Create Game* screen: map, size, speed, game modes, victory conditions, and the civilizations, leaders and city-states for every slot. You can save that setup as a **configuration** (`.Civ6Cfg`). With a large modded setup that's dozens of settings and hundreds of ticks.

The catch: **a configuration also saves the mods that were on when you saved it, and loading it turns those mods back on.** So if you change your mods, you cannot keep your old setup:

- load the old configuration, and your old mods come back;
- or redo every setting by hand with the new mods.

The file is binary, so it can't be edited by hand. And when two mods clash (for example, two mods that both replace the top bar), the game doesn't warn you. You find out after a long load, when part of the interface is broken.

## What CivConfig does

| Command | What it does |
|---|---|
| `rebuild` | Builds a **new configuration** with the settings of an old one and the mods you have on now (your current mod group in *Additional Content*), another mod group, or another configuration's mods. `--all` does every configuration at once. |
| `diff` | Shows what `rebuild` would change, without writing anything. |
| `remove` / `add` / `swap` | Edits the mod list of a configuration: remove a mod, add an installed mod, or replace one mod with another. |
| `check` | Checks a configuration or mod group for problems: mods not installed, missing dependencies, mods that block each other, mods that replace the same interface script (only one of them can win), and **game settings that need a mod you removed** (a leader, civilization or map script). `--ack` hides warnings you've already dealt with. |
| `audit` | What changed since the last audit: mods Steam updated or removed, which configurations use them, and new problems in your mod group. `--install-task` runs it daily with Windows Task Scheduler and pops up a notification when something needs attention. |
| `configs` / `groups` / `list` | Lists your saved configurations, your mod groups, or the mods inside a configuration. |

Safety built in:

- **Settings never change.** Every byte outside the mod lists is copied as-is, and this is verified before writing.
- **Validate before write.** The new file is re-read and checked before it's saved. Blocking problems (a missing dependency, two mods that block each other) stop the write unless you pass `--force`.
- **No silent overwrites.** By default a new file is created next to the old one. With `--in-place`, a timestamped `.bak` copy is kept.
- **Read-only access to the game's database.** `Mods.sqlite` is copied and opened read-only.
- **Dry run.** Pass `--dry-run` to any editing command to see the result without writing anything.
- **Reports.** Pass `--report file.json` to get a machine-readable record of what changed and what was found.

## Install

Requires **Python 3.10+** on Windows (where Civilization VI keeps its files). No third-party packages are needed.

```powershell
git clone https://github.com/JoeCarta/civconfig.git
cd civconfig
python -m civconfig --help
```

To run the tests: `pip install pytest`, then `python -m pytest`.

CivConfig finds the game's files automatically:

- Mod database: `%LOCALAPPDATA%\Firaxis Games\Sid Meier's Civilization VI\Mods.sqlite`
- Configurations: `Documents\My Games\Sid Meier's Civilization VI\Saves\Single` (OneDrive Documents too)

Override them with `--db PATH` and `--saves FOLDER`.

## Usage

```powershell
# What do I have?
python -m civconfig configs
python -m civconfig groups
python -m civconfig list "fmi+ai(l) plus plus"

# I changed my mods in Additional Content. Keep my old setup, use the new mods:
python -m civconfig diff    "fmi+ai(l) plus plus"
python -m civconfig rebuild "fmi+ai(l) plus plus" --out "fmi+ai (new mods)"

# Use a specific mod group, or the mods of another configuration
python -m civconfig rebuild "my setup" --group "thirdperson"
python -m civconfig rebuild "my setup" --from "other setup"

# Small edits
python -m civconfig remove "my setup" "Advanced Cheat Menu"
python -m civconfig add    "my setup" "Living Rulers"
python -m civconfig swap   "my setup" "Historic Speed" "Legendary Speed"

# Check for conflicts before launching the game
python -m civconfig check                  # the mod group selected in the game
python -m civconfig check "my setup"       # a configuration: its mods and its settings
python -m civconfig check --ack            # I've dealt with these: hide them from now on

# Move every configuration to the current mods at once
python -m civconfig rebuild --all --dry-run
python -m civconfig rebuild --all                     # writes "<name> (rebuilt)" files
python -m civconfig rebuild --all --match "earth"     # only configs whose name contains "earth"

# What changed since last time? (Steam updates, removed mods, new conflicts)
python -m civconfig audit
python -m civconfig audit --install-task --time 18:00   # daily, with a notification
python -m civconfig audit --remove-task
```

Configurations can be named by file name, by name without the extension, or by part of the name. Mods can be named by title, part of a title, mod ID or Steam Workshop ID. If a name is ambiguous, CivConfig lists the matches instead of guessing.

Example (real output, trimmed):

```
> python -m civconfig diff "fmi+ai(l) plus plus"
Keeping the settings of 'fmi+ai(l) plus plus', using the mods of mod group '"high"ly immersive'.
Mods: 137 -> 141
  + Advanced Cheat Menu (Light)
  + Turns to Years
  + City Name Preview
  + Supply Lines
  + Living Rulers
  - Assets Limit Fix
Checks: 0 error(s), 14 warning(s)
  [WARNING] ui-conflict: 'TopPanel' is replaced by 3 mods: TopPanel Extension Pro (load order 10000),
  Kalendae (load order 10000), Scapeh's Castle Bravo - WMD Overhaul (load order 15000).
  Only Scapeh's Castle Bravo - WMD Overhaul wins unless the mods were made to work together.
Dry run: nothing written.
```

## How it works

```
 Mods.sqlite ──► moddb ───────┐
 (mod groups,   (installed     │
  components,    mods, groups, ├──► ops (rebuild / add / remove / swap) ──► checks ──► validate ──► write + backup
  relationships) relations)    │                                                         │
 .Civ6Cfg ─────► cfgfile ──────┘                                                         └──► report (text / JSON)
```

| Module | Responsibility |
|---|---|
| `civconfig/cfgfile.py` | Reads and writes the binary `.Civ6Cfg` format (mod lists only; everything else is kept byte-for-byte). |
| `civconfig/moddb.py` | Reads the game's `Mods.sqlite`: installed mods, mod groups, readable names, dependencies, blocks, and which UI scripts each mod replaces. |
| `civconfig/ops.py` | Builds a "plan" (new mod list, mods added and removed) and writes it safely. |
| `civconfig/checks.py` | Compatibility rules. Errors block a write; warnings are reported. |
| `civconfig/content.py` | Reads the leaders, civilizations and map script a setup uses, and finds which mods provide them. |
| `civconfig/state.py` | CivConfig's own folder (`%LOCALAPPDATA%\civconfig`): content cache, acknowledged warnings, audit baseline and log. |
| `civconfig/cli.py` | Command-line interface. |

### The `.Civ6Cfg` format (mod lists)

The format is undocumented. This layout was worked out by comparing configurations saved by the game, and checked against edited files that loaded successfully in Civilization VI.

- The file starts with `CIV6`. Data is a series of tagged fields: a 4-byte field hash, a 4-byte type code, then the value.
- A text value is a 3-byte length, a flag byte, 4 more bytes, then null-terminated UTF-8 text. An empty value is stored inline in 4 bytes instead.
- The enabled mods appear in **two identical lists** (field hashes `bb5e3088` and `c8d18c1b`). Each list has a 20-byte header ending in the entry count.
- Each mod entry is a 16-byte header plus four text fields: mod ID, title (a small JSON object), Steam Workshop ID (empty for official DLC) and an enabled flag.

Because only the two lists change, the map, rules, game modes and player slots are carried over exactly.

Settings are read the same way. Each player slot stores its leader and civilization as text values under fixed field hashes (`5f5ecde8` leader, `2f5c5e9d` civilization), and the map script under `5a87d863` (for example `GiantEarth.lua`).

### Which mod provides a leader or map?

- **Map scripts:** the game's mod database lists every file each mod ships, so the mod that provides `GiantEarth.lua` is a database lookup.
- **Leaders and civilizations:** a mod adds one by declaring it in its `Types` table with `KIND_LEADER` or `KIND_CIVILIZATION`, in an `.xml` or `.sql` data file. CivConfig scans those files for declarations only (a mod that merely *changes* Trajan doesn't count as providing him), and caches the result by each mod's last-modified time.

A setting is flagged when every mod that provides it is missing from the new mod list. Base-game and official DLC content is always available, so it is never flagged.

## Tests

`python -m pytest` runs 37 tests. They use real configurations saved by the game (in `fixtures/`) and a small synthetic `Mods.sqlite` built by the tests, so the game doesn't need to be installed. Highlights:

- Reading and writing a configuration with no changes gives a byte-identical file.
- Removing the cheat menu gives **exactly** the file that was hand-edited and loaded successfully in the game (384 bytes smaller: one 192-byte entry in each list).
- Rebuild, add, remove and swap never change the settings bytes.
- Missing dependencies, blocks, UI conflicts, uninstalled mods and duplicates are detected.
- The 48 leaders, the civilizations and the map script are read from a real configuration; a map or leader whose mod is removed is flagged, and mods that only *mention* a leader are not counted as providing it.
- Batch rebuild, acknowledged warnings, and the audit (including a simulated Steam update) are tested end to end.
- Blocking errors stop the write, overwrites keep a backup, and dry runs write nothing.
- Corrupted, truncated and inconsistent files are rejected.

## Limitations

- **Loading in the game is still the final check.** The file structure is verified automatically, but only the game itself can confirm a configuration loads.
- **City-states** picked by hand aren't checked against removed mods yet; leaders, civilizations and the map script are.
- **Leader detection reads mod files.** It works for mods that declare leaders in standard `Types` rows (nearly all of them); a mod that builds them in an unusual way could be missed, which means a missed warning, never a wrong edit.
- If a game patch changes the file layout, CivConfig refuses to edit the file rather than guessing.
