"""Which flags the game's event scripts ask before they switch a character that a job names on or off, read through EldenNet's
devkit (DP50, settled S123). The job names rows of the table of characters, each one that EldenNet binds to a character of its
own. The reader hands over the bodies that the maps hold for these rows, with the groups each belongs to (`en_dk_bodies`), and
then every step of a script that switches one of these bodies or groups, with the flags that the same event asks before it
(`en_dk_switches`). `devkit_helper.py` asks for the first, and with their numbers for the second.

A body without a row in the table is switched by no script that was read. The game's own program may still do it, or a
character's talk script: neither is looked at.

Like all of the game's numbers they stay on the PC, but for a share file for research that carries the label
`script_switches`. Such a file is never committed."""

from __future__ import annotations

import struct
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator, Sequence

from . import devkit_text, scripts
from .devkit import DevkitError
from .devkit_text import OK, _Wrong

TIMEOUT = 900.0                          # seconds: every map, and then every script
NAMED_MOST = 8192                        # numbers of bodies and groups that one reading looks for (EN_DK_BODIES_MOST)
ROWS_MOST = 3000                         # of the table: more than that, and the step fails (DP50)
ODD_MOST = 20                            # groups are believed while at most one character in so many has no room for them
ASKS = 8                                 # flags told of one step: EN_DK_ASKS_MOST
TOO_MANY = -1                            # in `flags`: the event asks more than ASKS, and none of them is told
NOTHING, TIME = 0, 1                     # EN_DK_AFTER_: what the event waited for before the step
WAYS_MOST = 16                           # through an event to one step that the reader tells apart; past that it tells none

# What read_switches makes, a row for each step and each of the named characters' bodies that it switches. `entityId` is 0 for a
# body without a number of its own, which only a group's can reach. `start`: as soon as the map is there, or some time after.
# `ways` is how many ways lead through the event to the step, 0 when there are more than the reader follows or no flag is told.
# `set1` holds the ways on which `flag1` has to be set, `clear1` those on which it has to be clear: 1 stands for the first way,
# 2 for the second, 4 for the third and so on, added up. 0 in both: it is asked, and the step can be reached either way.
COLUMNS: tuple[tuple[str, str], ...] = (
    ("map", "int"), ("entityId", "int"), ("npcParamId", "int"), ("event", "int"), ("on", "bool"), ("start", "bool"),
    ("flags", "int"), ("ways", "int"),
    *(("%s%d" % (name, k + 1), "int") for k in range(ASKS) for name in ("flag", "set", "clear")))
REFERENCES = ("entityId", "npcParamId", "event", *("flag%d" % (k + 1) for k in range(ASKS)))     # the game's own numbers
COUNTS = ("version", "events", "steps", "amiss", "shared", "shared_amiss", "given", "runs", "lost", "short_of", "odd",
          "cut_short", "switches", "unreached", "jumps", "lost_jumps", "passed_over")  # eldennet_devkit.h: en_dk_switch_count
BODY_COUNTS = ("version", "characters", "given", "grouped", "cramped")                 # en_dk_body_count
BODY = struct.Struct("<IIiI8I")          # a map's number, then the library's en_dk_body: its number, row, type and groups


def _right(r: tuple) -> bool:
    asks, ways = r[5:7]
    asked, set_, clear = (r[7 + k * ASKS:7 + (k + 1) * ASKS] for k in range(3))
    told = asks if asks <= ASKS else 0
    return (r[1] > 0 and r[3] in (0, 1) and r[4] in (0, 1, 2) and asks <= ASKS + 1 and ways <= (WAYS_MOST if asks <= ASKS else 0)
            and all((s | c) >> ways == 0 and s & c == 0 for s, c in zip(set_, clear)) and
            all(0 < a < b for a, b in zip(asked[:told], asked[1:told])) and (told == 0 or asked[0] > 0) and
            not any((*asked[told:], *set_[told:], *clear[told:])))


# a map's number, then the library's en_dk_switch: body, event, on, after, asks, ways, the flags, and on which ways each has to be
# set and on which clear
RECORD = scripts.Record(b"S", struct.Struct("<%dI" % (7 + 3 * ASKS)), COUNTS, _right)


@dataclass(frozen=True)
class Map:
    number: int
    answer: int
    version: int
    characters: int                      # that stand on it, whoever they are
    given: int
    grouped: int                         # of all of them, those that belong to a group
    cramped: int                         # those whose record has no room for groups


@dataclass
class Reading(scripts.Reading):
    maps: list[Map] = field(default_factory=list)
    bodies: list[tuple] = field(default_factory=list)      # (map, its number, row, type, eight groups)
    named: int = 0                                         # numbers of bodies and groups that the scripts were asked about

    @property
    def grouped(self) -> bool:
        """Whether the groups are read from where they stand."""
        return sum(m.cramped for m in self.maps) * ODD_MOST <= sum(m.characters for m in self.maps)


def read(library: devkit_text.Library, executable: Path, maps: Sequence[int], rows: Sequence[int], *,
         cancel: threading.Event, launch: Callable[[], Sequence[str]] = devkit_text.command,
         progress: Callable[[int], None] = lambda done: None) -> Reading:
    """`maps` as scripts.candidates gives them. progress(numbers asked for, of twice as many as there are maps). Raises as
    scripts.read, and DevkitError when the characters have more numbers than one reading looks for."""
    return devkit_text.session(library, executable, {"scripts": list(maps), "characters": list(rows)},
                               lambda stream: frames(stream, len(maps), frozenset(rows), progress), cancel=cancel,
                               timeout=TIMEOUT, launch=launch)


def frames(stream, asked: int, rows: frozenset[int], progress: Callable[[int], None], record: scripts.Record = RECORD) -> Reading:
    """The bodies of the characters asked about, and then what the scripts have for them: records of `record`, with the number of a
    body or a group behind the map's. plays.py reads the steps that have a body play a movement in the same way."""
    out = Reading()
    steps = devkit_text.steps(stream, (b"B", record.letter))
    now: list[tuple] = []
    for kind, data in steps:
        if kind == b"B":
            now.extend(BODY.iter_unpack(data))
            continue
        name = data["step"] if kind == b"J" else ""
        if name == "open":
            out.version = devkit_text.version_of(data)
            out.archives, out.usable, out.threads = (int(data[k]) for k in ("archives", "usable", "threads"))
        elif name == "bodies":
            m = Map(int(data["map"]), int(data["answer"]), *(int(data[k]) for k in BODY_COUNTS))
            if len(now) != m.given or any(r[0] != m.number or r[2] not in rows for r in now):
                raise _Wrong
            out.maps.append(m)
            if m.answer == OK:
                out.bodies.extend(now)
            now = []
        elif name == "looked":
            progress(int(data["maps"]))
        elif name == "named":
            out.named = int(data["numbers"])
            break
        else:
            raise _Wrong
    if now:
        raise _Wrong
    if all(m.answer != OK for m in out.maps):
        raise DevkitError("the game has no map this reader can read")
    if out.named > NAMED_MOST:
        raise DevkitError("the named characters have more numbers on the maps than one reading looks for: the job has to name "
                          "fewer")
    if out.named == 0:
        for _ in steps:
            raise _Wrong
        return out
    numbers = {n for r in out.bodies for n in (r[1], *r[4:])}

    def known(given: Iterator[tuple]) -> Iterator[tuple]:
        for kind, data in given:
            if kind == record.letter and any(r[1] not in numbers for r in record.layout.iter_unpack(data)):
                raise _Wrong                         # a body nobody asked about
            yield kind, data

    scripts.gather(known(steps), record, lambda done: progress(asked + done), out)
    return out


def whose(got: Reading) -> dict[int, set[tuple[int, int]]]:
    """For the number of a body or a group, the bodies it stands for, each with its row in the table of characters."""
    out: dict[int, set[tuple[int, int]]] = {}
    for _map, entity, row, _type, *groups in got.bodies:
        for n in (entity, *(groups if got.grouped else ())):
            if n:
                out.setdefault(n, set()).add((entity, row))
    return out


def settle(got: Reading) -> list[tuple]:
    """The rows as COLUMNS, each once, by map, body, event."""
    by_number, out = whose(got), set()
    for map_, body, event, on, after, asks, ways, *numbers in got.rows:
        asked = [n for flag in zip(numbers[:ASKS], numbers[ASKS:2 * ASKS], numbers[2 * ASKS:]) for n in flag]
        for entity, row in by_number.get(body, ()):
            out.add((scripts.map_of(map_), entity, row, event, bool(on), after in (NOTHING, TIME),
                     asks if asks <= ASKS else TOO_MANY, ways, *asked))
    return sorted(out)


def _of_map(map_: int, number: int) -> bool:
    """Whether a body's or a group's number begins as those of its map do: 12 08 0 700 on m12_08, 10 43 39 0 700 on
    m60_43_39, 20 likewise on m61. A lead of EldenNet's, for a count in the log alone."""
    area, square = map_ // 1_000_000, map_ // 100 % 10_000
    return number // 10_000 == ((10 if area == 60 else 20) * 10_000 + square if area in (60, 61) else map_ // 10_000)


def told(got: Reading, rows: Sequence[tuple], asked: Sequence[int]) -> dict[str, int]:
    """What the log says of them: numbers of numbers."""
    groups = [(r[0], g) for r in got.bodies for g in r[4:] if g]
    named = {r[1] for r in got.rows}
    switched = {r[1:3] for r in rows}
    off = {r[1:3] for r in rows if not r[4] and r[5]}
    on = {r[1:3] for r in rows if r[4]}
    return {
        "asked": len(asked), "met": len({r[2] for r in got.bodies}), "bodies": len(got.bodies),
        "own": sum(1 for r in got.bodies if r[1]), "in_groups": sum(1 for r in got.bodies if any(r[4:])),
        "groups": len({g for _, g in groups}), "group_numbers": len(groups),
        "groups_of_map": sum(1 for m, g in groups if _of_map(m, g)),
        "own_of_map": sum(1 for r in got.bodies if r[1] and _of_map(r[0], r[1])),
        "named_own": len(named & {r[1] for r in got.bodies}), "named_groups": len(named & {g for _, g in groups}),
        "switched": len(switched), "who": len({row for _, row in switched}), "off": len(off), "off_then_on": len(off & on),
        "off_plain": len({r[1:3] for r in rows if not r[4] and r[5] and r[6] == 0}),
        "none": sum(1 for r in rows if r[6] == 0), "some": sum(1 for r in rows if r[6] > 0),
        "many": sum(1 for r in rows if r[6] == TOO_MANY), "at_start": sum(1 for r in rows if r[5]),
        "ruled": sum(1 for r in rows if r[7] and (1 << r[7]) - 1 in (*r[9::3], *r[10::3])),
        "several": sum(1 for r in rows if r[7] > 1), "vague": sum(1 for r in rows if r[6] > 0 and r[7] == 0),
        "flags": len({n for r in rows for n in r[8::3] if n}),
        "after_time": sum(1 for r in got.rows if r[4] == TIME)}
