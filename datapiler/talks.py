"""Which flags the game's talk scripts set or clear, of those that a job names, and which they ask on the way there, read
through EldenNet's devkit (DP52, settled S125). The job names the flags, and the reader hands over the steps that set or
clear one of them (`devkit_helper.py`, `en_dk_talks`), each with the flags that are asked before it: those that the job
names, and besides them eight others at most, else none. Instead of naming them a job may take the flags that an earlier
step of its own found the event scripts to ask (`event_asks.py`, DP53). Such flags count among the eight.

A script is told by its block, the talk's number less its last six digits, and by its turn among the scripts of that
block: neither the talk's number nor the map leaves the PC.

A flag that isn't in the table is set and cleared by no talk script that was read, or by a step whose flag could not be
settled; the log counts those.

Like all of the game's numbers they stay on the PC, but for a share file for research that carries the label
`talk_flags`. Such a file is never committed."""

from __future__ import annotations

import struct
import threading
from collections import Counter
from dataclasses import replace
from pathlib import Path
from typing import Callable, Iterable, Sequence

from . import devkit_text, places, scripts

TALK_MOST = 999_999_999                  # a talk's number: the nine digits of its script's name
AREAS = range(10, 62)                    # of maps, a number's first two digits; a file of talks outside them is no map's
AREA = 1_000_000
BLOCK = 1_000_000                        # the talks of one speaker, nearly always: 106 of 106 101 201
ROWS_MOST = 3000                         # of the table: more than that, and the step fails (DP52)
HEAD = 27                                # numbers of a talk script's head
TAKERS = 3                               # numbers of each thing that takes a flag: its bank, its kind, how often
ODD_AT = 2                               # of each byte that isn't understood: the byte, how often
DIFFERS = 10                             # numbers of a head that may differ: en_dk_talk_count's `differs`
HEADS_TOLD = 3                           # maps' files whose first such head the log gives
LISTS = (("takers", 8 * TAKERS), ("odd_at", 8 * ODD_AT), ("differs", DIFFERS), ("came_to", 6))

# What read_talks makes, a row for each flag that a step asks, or one with `asked` 0. `script` is the script's turn in its
# block, `step` the step's in its script. `flags` is how many flags are asked before the step, and `ways` how many ways lead
# to it, 0 when there are more than the reader follows or no flag is told. `set` holds the ways on which `asked` has to be
# set, `clear` those on which it has to be clear: 1 stands for the first way, 2 for the second, 4 for the third and so on,
# added up. 0 in both: it is asked, and the step can be reached either way. With `ways` at 0 a 1 stands for all of them.
COLUMNS: tuple[tuple[str, str], ...] = (("block", "int"), ("script", "int"), ("step", "int"), ("flag", "int"), ("sets", "bool"),
                                        ("flags", "int"), ("ways", "int"), ("asked", "int"), ("set", "int"), ("clear", "int"))
REFERENCES = ("block", "flag", "asked")                  # the game's own numbers
COUNTS = ("files", "talks", "unread", "why", "amiss", "given", "begun", "states", "unreached", "calls", "lost", "words", "odd",
          "sets", "unsettled", "elsewhere", "cut_short")                 # eldennet_devkit.h: en_dk_talk_count


def _right(r: tuple) -> bool:
    _map, _talk, step, flag, on, ways, asks, ask, set_, clear = r
    if step == 0:                        # the script is there, and no more
        return not any(r[3:])
    return flag > 0 and on in (0, 1) and scripts.right_asks(ways, asks, ask, set_, clear)


# a map's number, then the library's en_dk_talk: talk, step, flag, on, ways, asks, ask, set, clear
RECORD = scripts.Record(b"K", struct.Struct("<10I"), COUNTS, _right, step="talks", head=("head", HEAD), what="talk script",
                        lists=LISTS)


def read(library: devkit_text.Library, executable: Path, maps: Sequence[int], wanted: Sequence[int], *,
         cancel: threading.Event, launch: Callable[[], Sequence[str]] = devkit_text.command,
         progress: Callable[[int], None] = lambda done: None, game_running: Callable[[], bool]) -> scripts.Reading:
    """As scripts.read, for the talks of every map there is, with the game closed (DP52): Stopped once it runs."""
    asked = set(wanted)
    record = replace(RECORD, right=lambda r: RECORD.right(r) and (r[2] == 0 or r[3] in asked))
    return scripts.read(library, executable, {"talks": list(maps), "flags": list(wanted)}, record, cancel=cancel,
                        launch=launch, progress=progress, game_running=game_running)


def candidates() -> list[int]:
    """The numbers that a file of talks can have: every map's, and those of the areas that no map has, of the first block each
    number. LIKELY one of these holds the talks that many maps share, such as that of the sites of grace (S129): no map's file
    has it."""
    return [*range(10_000), *(area * AREA + block * 10_000 for area in range(100) if area not in AREAS
                              for block in range(area == 0, 100)), *places.candidates()]


def shared(got: scripts.Reading) -> tuple[int, int]:
    """How many files of talks were read that are no map's, and how many scripts they hold."""
    there = [s for s in got.scripts if s.number // AREA not in AREAS and s.answer == devkit_text.OK]
    return len(there), sum(s.count["talks"] for s in there)


def by_block(talks: Iterable[int]) -> dict[int, tuple[int, int]]:
    """How each talk is told: its block, and its turn among those of `talks` that belong to it."""
    out: dict[int, tuple[int, int]] = {}
    turns: Counter = Counter()
    for talk in sorted(set(talks)):
        turns[talk // BLOCK] += 1
        out[talk] = talk // BLOCK, turns[talk // BLOCK]
    return out


def settle(got: scripts.Reading, wanted: Sequence[int], named: Sequence[int] | None = None) -> list[tuple]:
    """The rows as COLUMNS, of the flags `wanted`; `named` are those the job names itself, by default the same. A talk that
    several maps hold counts once; where its scripts differ, with the steps of each."""
    looked_for = set(wanted)
    own = looked_for if named is None else set(named)
    found: dict[tuple[int, int, int], list[tuple]] = {}
    whose: dict[int, set[tuple]] = {}
    for map_, talk, step, *rest in got.rows:
        whose.setdefault(talk, set())
        if step:
            found.setdefault((map_, talk, step), []).append(tuple(rest))
    for (_, talk, _), records in found.items():
        flag, on = records[0][:2]
        whose[talk].add((flag, bool(on), *scripts.asked_of(records, looked_for, own)))
    out = []
    for talk, turn in by_block(whose).items():
        for n, (flag, on, asks, ways, asked) in enumerate(sorted(whose[talk]), 1):
            out += [(*turn, n, flag, on, asks, ways, *a) for a in asked or ((0, 0, 0),)]
    return out


def often(got: scripts.Reading, name: str, each: int) -> list[tuple[int, ...]]:
    """`takers` or `odd_at` of all the maps together, the most often first: what it is, and how often."""
    all_: Counter = Counter()
    for s in got.scripts:
        numbers = s.lists[name]
        for at in range(0, len(numbers), each):
            *what, times = numbers[at:at + each]
            all_[tuple(what)] += times
    return [(*what, times) for what, times in sorted(all_.items(), key=lambda x: (-x[1], x[0])) if times]


def told(rows: Iterable[tuple], asked: Sequence[int]) -> dict[str, int]:
    """What the log says of the rows: numbers of numbers."""
    rows = list(rows)
    sets, clears = ({r[3] for r in rows if r[4] is on} for on in (True, False))
    return {"asked": len(asked), "scripts": len({r[:2] for r in rows}), "set": len(sets), "cleared": len(clears),
            "never": len(set(asked) - sets - clears), **scripts.told_of_steps(rows, 5)}
