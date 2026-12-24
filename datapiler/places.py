"""The characters every map places, read from the game through EldenNet's devkit into a file of the workspace (design
0003 §3, slice 2; DP39, settled S102).

The reader takes a map's number and hands over its characters' numbers (`devkit_helper.py`). Which maps there are is
found by asking: `candidates` makes the numbers that a map of the game can have, by their pattern and from no list, and
most of them are no map's. That takes a minute or so. What was read stays in `workspace/index/places.sqlite` and is
used until the game's files or the reader change (`Index.fits`); a new reading takes its place only once it is whole.

A map's file may be of a version the reader was never checked against. The reader takes such a file only when the file
itself bears its form out (settled S108). Of any other it says the version, and hands over what it makes of it. Those
numbers are kept apart: no job gets them. `Index.groups` tells how well they fit (S104).

Numbers alone: no name and no text. The file is of the game all the same, so it stays on the PC."""

from __future__ import annotations

import hashlib
import math
import os
import sqlite3
import struct
import threading
from collections import Counter
from dataclasses import astuple, dataclass, field, fields
from pathlib import Path
from typing import Callable, Iterable, Sequence

from . import devkit_text
from .devkit import DevkitError
from .devkit_text import NOT_FOUND, OK, _Wrong
from .logbook import Own, n, own

CHARACTER, SET_ASIDE = 2, 10             # the game's own numbers for these kinds of part
TYPES = 1 << CHARACTER | 1 << SET_ASIDE
TIMEOUT = 1200.0                         # seconds; a PC with a slow disk reads some 1,400 maps in this
_RECORD = struct.Struct("<I" + "IiiIii6f")   # a map's number, then the library's en_dk_place
FORM = 3                                 # of the file: another number is read anew
MOST_TOLD = 12                           # areas, or last numbers, that one line of the log names
UNSUPPORTED = 7                          # eldennet_devkit.h: a form this reader does not know

# What index_places makes: read_placements's columns, then whether the game has the character set aside (it is in the
# file and the game doesn't show it by itself), and where it stands in the map's own frame, in metres.
MORE: tuple[tuple[str, str], ...] = (("aside", "bool"), ("x", "number"), ("y", "number"), ("z", "number"))

_SCHEMA = """
CREATE TABLE about (form INTEGER, fits TEXT, version TEXT, asked INTEGER);
CREATE TABLE maps (map INTEGER PRIMARY KEY, answer INTEGER, version INTEGER, parts INTEGER, given INTEGER,
                   odd INTEGER, through INTEGER, models INTEGER, characters INTEGER, models_amiss INTEGER,
                   parts_amiss INTEGER, strange INTEGER);
CREATE TABLE places (map INTEGER, type INTEGER, entity INTEGER, npc INTEGER, talk INTEGER, model INTEGER,
                     x REAL, y REAL, z REAL, rx REAL, ry REAL, rz REAL);
CREATE INDEX places_map ON places (map);
"""


def candidates() -> list[int]:
    """The numbers a map can have, 60433900 for m60_43_39_00: every block of the areas below 60, and the open world's
    squares in three sizes, each also in the variant that stands ten higher (EldenNet's 0013 §12.3)."""
    out = [area * 1_000_000 + block * 10_000 for area in range(10, 60) for block in range(100)]
    for area in (60, 61):
        for last in range(3):
            side = 72 >> last
            out += [area * 1_000_000 + column * 10_000 + row * 100 + last + more
                    for column in range(side) for row in range(side) for more in (0, 10)]
    return out


@dataclass
class Map:
    """A map's number, the reader's answer, and its counts as eldennet_devkit.h explains them (en_dk_place_count)."""
    number: int
    answer: int
    version: int
    parts: int
    given: int
    odd: int
    through: int                         # 1 when the file was read to its end
    models: int
    characters: int                      # of the models; with 0 no character can stand there
    models_amiss: int                    # models, then parts, whose number isn't the next one of their type
    parts_amiss: int
    strange: int                         # characters without a character's model


_COUNTS = tuple(f.name for f in fields(Map))[2:]            # of the reader's step "map", and columns of the index


@dataclass(frozen=True)
class Group:
    """The maps of one answer and one version of the file, and what was made of them. `judged` counts the characters
    whose model is a kind of its own (above 1000), and `fit` those of them whose row begins with their model's number.
    On maps that read well nearly all fit, so another share means a wrong reading."""
    answer: int
    version: int
    maps: int
    count: dict[str, int]                # the sums of Map's counts
    judged: int
    fit: int
    areas: dict[int, int]                # the map's first number: how many maps
    ends: dict[int, int]                 # its last number, likewise


@dataclass
class Reading:
    version: tuple[int, ...] | None = None
    archives: int = 0
    usable: int = 0
    threads: int = 1                     # that read the game's files
    asked: int = 0
    maps: list[Map] = field(default_factory=list)
    places: list[tuple] = field(default_factory=list)      # as the table `places` has them

    @property
    def refused(self) -> list[Map]:
        return [m for m in self.maps if m.answer != OK]


def read(library: devkit_text.Library, executable: Path, maps: Sequence[int], *, cancel: threading.Event,
         timeout: float = TIMEOUT, launch: Callable[[], Sequence[str]] = devkit_text.command,
         progress: Callable[[int], None] = lambda done: None) -> Reading:
    """The characters of every map there is of `maps`. progress(maps asked for). Raises as devkit_text.session does,
    and DevkitError when no map could be read; a map that could not be is in `refused`."""
    return devkit_text.session(library, executable, {"maps": list(maps), "types": TYPES},
                               lambda stream: _frames(stream, len(maps), progress), cancel=cancel, timeout=timeout,
                               launch=launch)


def _frames(stream, asked: int, progress: Callable[[int], None]) -> Reading:
    out = Reading(asked=asked)
    now: list[tuple] = []
    for kind, data in devkit_text.steps(stream, (b"P",)):
        if kind == b"P":
            now.extend(_RECORD.iter_unpack(data))
            continue
        name = data["step"]
        if name == "open":
            out.version = devkit_text.version_of(data)
            out.archives, out.usable, out.threads = (int(data[k]) for k in ("archives", "usable", "threads"))
        elif name == "map":
            m = Map(*(int(data[k]) for k in ("map", "answer", *_COUNTS)))
            told = m.answer in (OK, UNSUPPORTED)
            if any(r[0] != m.number for r in now) or told and len(now) != m.given:
                raise _Wrong
            out.maps.append(m)
            if told:
                # (map, type, model, entity, character, row, talk, position, turn) as the file has them
                out.places.extend((r[0], r[1], r[3], r[5], r[6], r[2], *(_finite(v) for v in r[7:])) for r in now
                                  if r[4])
            now = []
        elif name == "looked":
            progress(int(data["maps"]))
        else:
            raise _Wrong
    if now:
        raise _Wrong
    if all(m.answer != OK for m in out.maps):
        first = next((m.answer for m in out.maps), NOT_FOUND)
        raise DevkitError("the game has no map this reader finds" if first == NOT_FOUND else devkit_text.words(first))
    return out


def _finite(v: float) -> float | None:
    return v if math.isfinite(v) else None


def fingerprint(executable: Path, library_sha256: str) -> str:
    """What the index was made of: the game's executable and archives by name, size and time, and the reader. A game
    update changes the files; no path is in it. Raises OSError."""
    h = hashlib.sha256(library_sha256.encode("ascii"))
    folder = Path(executable).parent
    names = [Path(executable).name] + sorted(e.name for e in os.scandir(folder)
                                             if e.name.lower().endswith((".bhd", ".bdt")))
    for sub in sorted(e.name for e in os.scandir(folder) if e.is_dir()):       # sd\sd.bhd and its like
        names += sorted("%s/%s" % (sub, e.name) for e in _listed(folder / sub)
                        if e.name.lower().endswith((".bhd", ".bdt")))
    for name in names:
        st = os.stat(folder / name)
        h.update(("\n%s %d %d" % (name, st.st_size, st.st_mtime_ns)).encode("utf-8"))
    return h.hexdigest()


def _listed(folder: Path) -> list[os.DirEntry]:
    try:
        return list(os.scandir(folder))
    except OSError:
        return []                        # a folder that is not this user's to read holds no archive the reader can use


def told(g: Group) -> Own:
    """A group in words and numbers, for the log."""
    def some(d: dict[int, int]) -> str:
        shown = ["%02d: %s" % (k, n(c)) for k, c in sorted(d.items(), key=lambda x: -x[1])[:MOST_TOLD]]
        return ", ".join(shown + (["others: %s" % n(sum(d.values()) - sum(sorted(d.values())[-MOST_TOLD:]))]
                                  if len(d) > MOST_TOLD else []))
    c = {k: n(v) for k, v in g.count.items()}
    return own("%s maps %s, their files' version %s: %s parts, %s characters taken, %s in a form of their own; %s of %s "
               "rows begin with their model's number; %s files read to their end, %s models, %s of them characters'; out "
               "of turn: %s models, %s parts; %s characters without a character's model; by area %s; by last number %s" % (
                   n(g.maps), "read" if g.answer == OK else "not read (%s)" % devkit_text.words(g.answer),
                   g.version or "not known", c["parts"], c["given"], c["odd"], n(g.fit), n(g.judged), c["through"],
                   c["models"], c["characters"], c["models_amiss"], c["parts_amiss"], c["strange"], some(g.areas),
                   some(g.ends)))


class Index:
    """The file. One use at a time writes it; every call opens and closes it, so it can be replaced under Windows."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def _open(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path.absolute().as_uri() + "?mode=ro", uri=True)

    def _ask(self, sql: str, args: Iterable = ()) -> list[tuple]:
        if not self.path.is_file():
            return []
        con = self._open()
        try:
            return con.execute(sql, tuple(args)).fetchall()
        except sqlite3.DatabaseError:
            return []                    # another program's file, or a damaged one: it is read anew
        finally:
            con.close()

    def exists(self) -> bool:
        return bool(self._ask("SELECT 1 FROM about"))

    def fits(self, fingerprint: str) -> bool:
        return self._ask("SELECT form, fits FROM about") == [(FORM, fingerprint)]

    def maps(self) -> list[Map]:
        return [Map(*r) for r in self._ask("SELECT map, answer, %s FROM maps ORDER BY map" % ", ".join(_COUNTS))]

    def rows(self, maps: Iterable[int] | None = None) -> list[tuple]:
        """PLACEMENT_COLUMNS and MORE for the characters with a row of their own, as Smithbox's list has them, in the
        maps' order; of `maps` alone when given, and never of a map that could not be read. A place that is no proper
        number is left out."""
        want = None if maps is None else frozenset(maps)
        return [(m, entity, npc, talk, model, type_ == SET_ASIDE, *(round(v, 3) for v in at))
                for m, type_, entity, npc, talk, model, *at in self._ask(
                    "SELECT map, type, entity, npc, talk, model, x, y, z FROM places WHERE npc > 0 AND map IN "
                    "(SELECT map FROM maps WHERE answer = 0) ORDER BY map, rowid")
                if (want is None or m in want) and None not in at]

    def entities(self) -> list[tuple[int, int]]:
        """(map, entity number) of every character that has one, on the maps that were read."""
        return self._ask("SELECT map, entity FROM places WHERE entity > 0 AND map IN "
                         "(SELECT map FROM maps WHERE answer = 0)")

    def groups(self) -> list[Group]:
        """The maps by answer and version, those that read well first."""
        fits = {(a, v): (int(n), int(f or 0)) for a, v, n, f in self._ask(
            "SELECT m.answer, m.version, COUNT(*), SUM(p.npc / 10000 = p.model) FROM places p JOIN maps m "
            "ON m.map = p.map WHERE p.model > 1000 AND p.npc > 0 GROUP BY m.answer, m.version")}
        by: dict[tuple[int, int], list[Map]] = {}
        for m in self.maps():
            by.setdefault((m.answer, m.version), []).append(m)
        return [Group(a, v, len(ms), {k: sum(getattr(m, k) for m in ms) for k in _COUNTS[1:]},
                      *fits.get((a, v), (0, 0)), dict(sorted(Counter(m.number // 1_000_000 for m in ms).items())),
                      dict(sorted(Counter(m.number % 100 for m in ms).items())))
                for (a, v), ms in sorted(by.items())]

    def write(self, reading: Reading, fingerprint: str) -> None:
        """Raises OSError or sqlite3.Error; the file before it then stays."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = self.path.with_suffix(".new")
        new.unlink(missing_ok=True)
        con = sqlite3.connect(new)
        try:
            with con:
                con.executescript(_SCHEMA)
                con.execute("INSERT INTO about VALUES (?, ?, ?, ?)",
                            (FORM, fingerprint, ".".join(str(x) for x in reading.version or ()), reading.asked))
                con.executemany("INSERT INTO maps VALUES (%s)" % ", ".join("?" * (2 + len(_COUNTS))),
                                [astuple(m) for m in reading.maps])
                con.executemany("INSERT INTO places VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", reading.places)
        finally:
            con.close()
        os.replace(new, self.path)
