"""Read and write the mod lists inside a Civilization VI configuration (.Civ6Cfg).

The file format is undocumented. Only the parts this tool needs were worked out,
by comparing configurations saved by the game:

* The file starts with the signature b"CIV6".
* Data is a sequence of tagged fields: a 4-byte field hash, a 4-byte type code,
  then the value.
* A text value (type 5) is stored as a 3-byte length plus a flag byte, then
  4 more bytes, then either `length` bytes of null-terminated UTF-8 text
  (flag bit 0x01 set) or 4 bytes of inline data (flag bit clear; used for an
  empty string).
* The enabled mods appear in TWO lists (identified by the hashes below). Each
  list is a 20-byte header whose last 4 bytes are the entry count, followed by
  that many entries.
* Each entry is a 16-byte header followed by four text fields: mod ID, title
  (as a small JSON object), Steam Workshop ID (empty for official DLC) and an
  "enabled" flag ("1").

Everything outside the two mod lists (map, rules, player slots ...) is kept
byte-for-byte, which is what lets the tool carry a whole game setup over to a
new set of mods.
"""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass, field
from pathlib import Path

SIGNATURE = b"CIV6"

# The two mod lists, by field hash (as stored in the file).
MOD_LIST_HASHES = (bytes.fromhex("bb5e3088"), bytes.fromhex("c8d18c1b"))
LIST_HEADER_SIZE = 20          # hash(4) type(4) unknown(8) count(4)
LIST_TYPE = 0x0B

ENTRY_HEADER = bytes.fromhex("0a000000000000050000000004000000")

# Field hashes inside a mod entry.
F_ID = bytes.fromhex("545fc404")
F_TITLE = bytes.fromhex("72e13430")
F_WORKSHOP = bytes.fromhex("92f5b06d")
F_ENABLED = bytes.fromhex("100758f4")
ENTRY_FIELDS = (F_ID, F_TITLE, F_WORKSHOP, F_ENABLED)

TEXT_TYPE = 5


class ConfigFormatError(ValueError):
    """The file is not a configuration this tool understands."""


# --------------------------------------------------------------------------- #
# Text fields
# --------------------------------------------------------------------------- #

def _read_text(data: bytes, pos: int) -> tuple[bytes, str, int]:
    """Read one tagged text field at `pos`. Returns (hash, text, next_pos)."""
    if pos + 16 > len(data):
        raise ConfigFormatError(f"text field runs past end of file at {pos}")
    field_hash = data[pos:pos + 4]
    (ftype,) = struct.unpack_from("<I", data, pos + 4)
    if ftype != TEXT_TYPE:
        raise ConfigFormatError(f"expected a text field at {pos}, found type {ftype:#x}")
    length = int.from_bytes(data[pos + 8:pos + 11], "little")
    flag = data[pos + 11]
    body = pos + 16
    if flag & 0x01:
        raw = data[body:body + length]
        if len(raw) != length or not raw.endswith(b"\x00"):
            raise ConfigFormatError(f"bad text value at {pos}")
        return field_hash, raw[:-1].decode("utf-8"), body + length
    # Inline (short/empty) value: 4 bytes.
    raw = data[pos + 12:pos + 16]  # unused marker bytes; value lives after it
    return field_hash, data[body:body + length].decode("utf-8", "replace") if length else "", body + 4


def _write_text(field_hash: bytes, text: str) -> bytes:
    if not text:
        # Same layout the game uses for an empty value.
        return field_hash + struct.pack("<I", TEXT_TYPE) + bytes.fromhex("00000020") \
            + struct.pack("<I", 1) + bytes(4)
    raw = text.encode("utf-8") + b"\x00"
    if len(raw) >= 1 << 24:
        raise ValueError("text value too long")
    return (field_hash + struct.pack("<I", TEXT_TYPE) + len(raw).to_bytes(3, "little")
            + b"\x21" + struct.pack("<I", 1) + raw)


# --------------------------------------------------------------------------- #
# Mod entries
# --------------------------------------------------------------------------- #

@dataclass
class ModEntry:
    mod_id: str
    title_json: str          # e.g. {"Living Diplomacy (Player2)":[]}
    workshop_id: str = ""    # "" for official DLC
    enabled: str = "1"
    raw: bytes = field(default=b"", repr=False, compare=False)

    @property
    def title(self) -> str:
        """Readable title: the first key of the JSON object, colour codes removed."""
        try:
            obj = json.loads(self.title_json)
            text = next(iter(obj)) if isinstance(obj, dict) and obj else self.title_json
        except (json.JSONDecodeError, StopIteration):
            text = self.title_json
        return strip_markup(text)

    @property
    def key(self) -> str:
        return self.mod_id.lower()

    def to_bytes(self) -> bytes:
        if self.raw:
            return self.raw
        return (ENTRY_HEADER
                + _write_text(F_ID, self.mod_id)
                + _write_text(F_TITLE, self.title_json)
                + _write_text(F_WORKSHOP, self.workshop_id)
                + _write_text(F_ENABLED, self.enabled))

    @classmethod
    def new(cls, mod_id: str, title: str, workshop_id: str = "") -> "ModEntry":
        title_json = json.dumps({title: []}, separators=(",", ":"), ensure_ascii=False)
        return cls(mod_id=mod_id, title_json=title_json, workshop_id=workshop_id or "")


def strip_markup(text: str) -> str:
    """Remove Civ text markup such as [COLOR:ResGoldLabelCS] ... [ENDCOLOR]."""
    out, depth = [], 0
    for ch in text:
        if ch == "[":
            depth += 1
        elif ch == "]" and depth:
            depth -= 1
        elif not depth:
            out.append(ch)
    return " ".join("".join(out).split())


def _read_entry(data: bytes, pos: int) -> tuple[ModEntry, int]:
    if data[pos:pos + 16] != ENTRY_HEADER:
        raise ConfigFormatError(f"unexpected mod entry header at {pos}")
    p = pos + 16
    values = {}
    for _ in ENTRY_FIELDS:
        h, text, p = _read_text(data, p)
        values[h] = text
    if set(values) != set(ENTRY_FIELDS):
        raise ConfigFormatError(f"mod entry at {pos} has unexpected fields")
    entry = ModEntry(values[F_ID], values[F_TITLE], values[F_WORKSHOP], values[F_ENABLED],
                     raw=data[pos:p])
    return entry, p


# --------------------------------------------------------------------------- #
# Whole configuration
# --------------------------------------------------------------------------- #

@dataclass
class _ListSpan:
    start: int      # offset of the list header
    end: int        # offset just after the last entry
    entries: list[ModEntry]


class Config:
    """A parsed configuration: settings bytes kept as-is, mod lists editable."""

    def __init__(self, data: bytes, name: str = "<memory>"):
        if not data.startswith(SIGNATURE):
            raise ConfigFormatError(f"{name}: not a Civilization VI file (missing CIV6 signature)")
        self.name = name
        self.data = data
        self._spans = [self._find_list(h) for h in MOD_LIST_HASHES]
        first = [e.key for e in self._spans[0].entries]
        for span in self._spans[1:]:
            if [e.key for e in span.entries] != first:
                raise ConfigFormatError(f"{name}: the two mod lists disagree; refusing to edit")
        self.mods: list[ModEntry] = list(self._spans[0].entries)

    # -- loading ----------------------------------------------------------
    @classmethod
    def load(cls, path: str | Path) -> "Config":
        path = Path(path)
        return cls(path.read_bytes(), name=path.name)

    def _find_list(self, list_hash: bytes) -> _ListSpan:
        data = self.data
        start = data.find(list_hash)
        if start < 0 or data.find(list_hash, start + 1) >= 0:
            raise ConfigFormatError(f"{self.name}: mod list {list_hash.hex()} not found exactly once")
        (ltype,) = struct.unpack_from("<I", data, start + 4)
        if ltype != LIST_TYPE:
            raise ConfigFormatError(f"{self.name}: unexpected mod list type {ltype:#x}")
        (count,) = struct.unpack_from("<I", data, start + 16)
        pos = start + LIST_HEADER_SIZE
        entries = []
        for _ in range(count):
            entry, pos = _read_entry(data, pos)
            entries.append(entry)
        return _ListSpan(start, pos, entries)

    # -- queries ------------------------------------------------------------
    def find(self, query: str) -> list[ModEntry]:
        """Mods matching a mod ID, a Workshop ID, or (part of) a title."""
        q = query.strip().lower()
        exact = [m for m in self.mods if q in (m.key, m.workshop_id.lower())
                 or m.title.lower() == q]
        if exact:
            return exact
        return [m for m in self.mods if q in m.title.lower()]

    def has(self, mod_id: str) -> bool:
        return any(m.key == mod_id.lower() for m in self.mods)

    # -- writing ------------------------------------------------------------
    def to_bytes(self) -> bytes:
        """Serialise: original bytes with both mod lists replaced by self.mods."""
        body = b"".join(m.to_bytes() for m in self.mods)
        out = bytearray()
        cursor = 0
        for span in sorted(self._spans, key=lambda s: s.start):
            header = bytearray(self.data[span.start:span.start + LIST_HEADER_SIZE])
            struct.pack_into("<I", header, 16, len(self.mods))
            out += self.data[cursor:span.start] + header + body
            cursor = span.end
        out += self.data[cursor:]
        return bytes(out)

    def text_values(self, field_hash: bytes) -> list[str]:
        """Every text value stored under one field hash, outside the mod lists.

        Used to read game settings such as each player slot's leader. The scan
        looks for the hash followed by the text type code and then validates
        the value, so stray byte matches are skipped.
        """
        data, out = self.data, []
        skip = [(s.start, s.end) for s in self._spans]
        marker = field_hash + struct.pack("<I", TEXT_TYPE)
        pos = data.find(marker)
        while pos >= 0:
            if not any(a <= pos < b for a, b in skip):
                try:
                    _, text, _ = _read_text(data, pos)
                    if text:
                        out.append(text)
                except (ConfigFormatError, UnicodeDecodeError):
                    pass
            pos = data.find(marker, pos + 1)
        return out

    def settings_bytes(self) -> bytes:
        """Everything except the mod lists: used to prove settings are unchanged."""
        parts, cursor = [], 0
        for span in sorted(self._spans, key=lambda s: s.start):
            parts.append(self.data[cursor:span.start + 16])  # keep header minus count
            cursor = span.end
        parts.append(self.data[cursor:])
        return b"".join(parts)
