"""The game's scripts through EldenNet's devkit, as far as DataPiler asks about them: the great fights' numbers
(`fights.py`, DP43), where a script sets a flag that a job names (`flags.py`, DP44), and what it asks before it switches a
named character on or off (`switches.py`, DP50) or sets such a flag (`event_asks.py`, DP53); and of its talk scripts, where
they set or clear such a flag (`talks.py`, DP52) and every flag of a talk that a job names (`talk_lists.py`, DP54). All ask for the scripts of every number a map can have, and get records of numbers; what they have in common is here."""

from __future__ import annotations

import struct
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Collection, Iterable, Sequence

from . import devkit_text, places
from .devkit import DevkitError
from .devkit_text import NOT_FOUND, OK, _Wrong

NO_MAP = 0x7FFFFFFF                      # EN_DK_NO_MAP: the script that belongs to no map, 0 in a table
TIMEOUT = 600.0                          # seconds; some 600 scripts, each a small file
HEADER = 16                              # numbers of a script's header, told of one the reader doesn't know
MOST = 200_000                           # records; the game's scripts give a few thousand
WANTED_MOST = 1024                       # flags that one reading looks for: EN_DK_FLAGS_MOST
ASKS = 8                                 # flags told of one step besides those the job names: EN_DK_ASKS_MOST
MORE = 0x7FFFFFFF                        # EN_DK_ASKS_MORE: more than ASKS others are asked, and none of them is told
TOO_MANY = -1                            # the same in a table
WAYS_MOST = 16                           # to one step that the reader tells apart


@dataclass
class Script:
    number: int                          # its map's, or NO_MAP
    answer: int
    count: dict[str, int]
    header: tuple[int, ...] = ()
    lists: dict[str, tuple[int, ...]] = field(default_factory=dict)


@dataclass
class Reading:
    version: tuple[int, ...] | None = None
    archives: int = 0
    usable: int = 0
    threads: int = 1                     # that read the game's files
    asked: int = 0                       # numbers of maps
    scripts: list[Script] = field(default_factory=list)
    rows: list[tuple] = field(default_factory=list)          # the map's number, then the library's record

    @property
    def refused(self) -> list[Script]:
        return [s for s in self.scripts if s.answer != OK]

    def total(self, name: str) -> int:
        return sum(s.count[name] for s in self.scripts)


@dataclass(frozen=True)
class Record:
    """What the helper hands over of one question: the letter of its frames, a record (a map's number, then the library's
    own), the counts of a script, and whether a record is one the library gives."""
    letter: bytes
    layout: struct.Struct
    counts: tuple[str, ...]
    right: Callable[[tuple], bool]
    step: str = "script"                 # the helper's step after each map's records
    head: tuple[str, int] = ("header", HEADER)       # what it says of a script that isn't known, and how many numbers
    what: str = "event script"
    lists: tuple[tuple[str, int], ...] = ()          # further numbers of a script, and how many of each


def candidates() -> list[int]:
    return [NO_MAP, *places.candidates()]


def map_of(number: int) -> int:
    """A script's map as a table has it."""
    return 0 if number == NO_MAP else number


def right_asks(ways: int, asks: int, ask: int, set_: int, clear: int) -> bool:
    """Whether a record's last five numbers are ones the library gives: the ways to a step, how many flags are asked on them,
    one of these, and on which of the ways it has to be set and on which clear."""
    if asks in (0, MORE):
        return ask == set_ == clear == 0 and ways <= (WAYS_MOST if asks == 0 else 0)
    return (asks <= ASKS + WANTED_MOST and ask > 0 and ways <= WAYS_MOST and
            (set_ | clear) >> max(ways, 1) == 0 and set_ & clear == 0)


def asked_of(records: Sequence[tuple], wanted: Collection[int], named: Collection[int]) -> tuple:
    """What one step asks, out of its records, each of which ends with those five numbers and is otherwise the same: how many
    flags, the ways to it, and each flag with the ways on which it has to be set and clear. `wanted` is what the reader was
    asked about, `named` what the job names itself: with more than ASKS others none is told."""
    ways, asks = records[0][-5:-3]
    asked = tuple(sorted(r[-3:] for r in records if r[-3]))
    flags = [a[0] for a in asked]
    if len({r[:-3] for r in records}) != 1 or len(records) != max(len(asked), 1) or \
            len(asked) != (0 if asks == MORE else asks) or len(set(flags)) != len(flags) or \
            sum(f not in wanted for f in flags) > ASKS:
        raise DevkitError("EldenNet's reader answered in a form DataPiler does not know")
    if asks == MORE or sum(f not in named for f in flags) > ASKS:
        return TOO_MANY, 0, ()
    return asks, ways, asked


def told_of_steps(rows: Iterable[tuple], head: int) -> dict[str, int]:
    """What a log says of a table's rows whose first `head` columns name a step, and the rest are what it asks: how many
    flags, the ways, one flag, and on which ways it has to be set and clear. Numbers of numbers."""
    rows = list(rows)
    steps = {r[:head + 2] for r in rows}
    needed: dict[tuple, bool] = {}
    for r in rows:
        step, (ways, _, set_, clear) = r[:head + 2], r[head + 1:]
        needed[step] = needed.get(step, False) or (1 << max(ways, 1)) - 1 in (set_, clear)
    flags, ways = head, head + 1
    return {"steps": len(steps), "none": sum(s[flags] == 0 for s in steps), "some": sum(s[flags] > 0 for s in steps),
            "many": sum(s[flags] == TOO_MANY for s in steps), "ruled": sum(needed.values()),
            "several": sum(s[ways] > 1 for s in steps), "vague": sum(s[flags] > 0 and s[ways] == 0 for s in steps),
            "flags": len({r[head + 2] for r in rows if r[head + 2]})}


def read(library: devkit_text.Library, executable: Path, ask: dict, record: Record, *, cancel: threading.Event,
         timeout: float = TIMEOUT, launch: Callable[[], Sequence[str]] = devkit_text.command,
         progress: Callable[[int], None] = lambda done: None, game_running: Callable[[], bool] = lambda: False) -> Reading:
    """The records of every script that `ask` names and the game has. progress(maps asked for). Raises as
    devkit_text.session does, and DevkitError when no script could be read; one that could not be is in `refused`."""
    return devkit_text.session(library, executable, ask, lambda stream: gather(
        devkit_text.steps(stream, (record.letter,)), record, progress, Reading()), cancel=cancel, timeout=timeout, launch=launch,
                               game_running=game_running)


def gather(steps: Iterable[tuple], record: Record, progress: Callable[[int], None], out: Reading) -> Reading:
    now: list[tuple] = []
    for kind, data in steps:
        if kind != b"J" and kind != record.letter:
            raise _Wrong
        if kind == record.letter:
            now.extend(record.layout.iter_unpack(data))
            continue
        name = data["step"]
        if name == "open":
            out.version = devkit_text.version_of(data)
            out.archives, out.usable, out.threads = (int(data[k]) for k in ("archives", "usable", "threads"))
        elif name == record.step:
            s = Script(int(data["map"]), int(data["answer"]), {k: int(data[k]) for k in record.counts},
                       tuple(int(x) for x in data[record.head[0]]),
                       {k: tuple(int(x) for x in data[k]) for k, _ in record.lists})
            if len(s.header) != record.head[1] or any(len(s.lists[k]) != many for k, many in record.lists) or len(now) != s.count["given"] or any(
                    r[0] != s.number or not record.right(r) for r in now):
                raise _Wrong
            out.scripts.append(s)
            if s.answer == OK:
                out.rows.extend(now)
            now = []
            if len(out.rows) > MOST:
                raise DevkitError("the game's %ss gave more than %s records: more than there can be"
                                  % (record.what, "{:,}".format(MOST)))
        elif name == "looked":
            progress(int(data["maps"]))
        else:
            raise _Wrong
    if now:
        raise _Wrong
    if all(s.answer != OK for s in out.scripts):
        first = next((s.answer for s in out.scripts), NOT_FOUND)
        raise DevkitError("the game has no %s this reader finds" % record.what if first == NOT_FOUND
                          else devkit_text.words(first))
    return out
