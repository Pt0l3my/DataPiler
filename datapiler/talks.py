"""Which flags the game's talk scripts set or clear, of those that a job names, and which they ask on the way there, read
through EldenNet's devkit (DP52, settled S125). The job names the flags, and the reader hands over the steps that set or
clear one of them (`devkit_helper.py`, `en_dk_talks`), each with the flags that are asked before it: those that the job
names, and besides them eight others at most, else none.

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

BLOCK = 1_000_000                        # the talks of one speaker, nearly always: 106 of 106 101 201
ROWS_MOST = 3000                         # of the table: more than that, and the step fails (DP52)
ASKS = 8                                 # flags told of one step besides those the job names: EN_DK_ASKS_MOST
FLAGS_MOST = 200                         # that a job names: jobs.MAX_FLAGS
MORE = 0x7FFFFFFF                        # EN_DK_ASKS_MORE: the script asks more than ASKS others, and none of them is told
TOO_MANY = -1                            # the same in `flags`
WAYS_MOST = 16                           # to one step that the reader tells apart
HEAD = 27                                # numbers of a talk script's head
TAKERS = 3                               # numbers of each thing that takes a flag: its bank, its kind, how often
ODD_AT = 2                               # of each byte that isn't understood: the byte, how often
LISTS = (("takers", 8 * TAKERS), ("odd_at", 8 * ODD_AT))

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
    if flag == 0 or on not in (0, 1):
        return False
    if asks in (0, MORE):
        return ask == set_ == clear == 0 and ways <= (WAYS_MOST if asks == 0 else 0)
    return (asks <= ASKS + FLAGS_MOST and ask > 0 and ways <= WAYS_MOST and
            (set_ | clear) >> max(ways, 1) == 0 and set_ & clear == 0)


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
    return places.candidates()


def settle(got: scripts.Reading, wanted: Sequence[int]) -> list[tuple]:
    """The rows as COLUMNS. A talk that several maps hold counts once; where its scripts differ, with the steps of each."""
    named = set(wanted)
    found: dict[tuple[int, int, int], list[tuple]] = {}
    whose: dict[int, set[tuple]] = {}
    for map_, talk, step, *rest in got.rows:
        whose.setdefault(talk, set())
        if step:
            found.setdefault((map_, talk, step), []).append(tuple(rest))
    for (_, talk, _), records in found.items():
        heads = {r[:4] for r in records}
        flag, on, ways, asks = records[0][:4]
        asked = sorted(r[4:] for r in records if r[4])
        if len(heads) != 1 or len(records) != max(len(asked), 1) or len(asked) != (0 if asks == MORE else asks) or \
                len({a[0] for a in asked}) != len(asked) or sum(a[0] not in named for a in asked) > ASKS:
            raise devkit_text.DevkitError("EldenNet's reader answered in a form DataPiler does not know")
        whose[talk].add((flag, bool(on), TOO_MANY if asks == MORE else asks, ways, tuple(asked)))
    turns: dict[int, int] = {}
    out = []
    for talk in sorted(whose):
        block = talk // BLOCK
        turns[block] = turns.get(block, 0) + 1
        for n, (flag, on, asks, ways, asked) in enumerate(sorted(whose[talk]), 1):
            out += [(block, turns[block], n, flag, on, asks, ways, *a) for a in asked or ((0, 0, 0),)]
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
    steps = {r[:7] for r in rows}
    sets, clears = ({s[3] for s in steps if s[4] is on} for on in (True, False))
    needed: dict[tuple, bool] = {}
    for r in rows:
        whole = (1 << max(r[6], 1)) - 1
        needed[r[:7]] = needed.get(r[:7], False) or whole in (r[8], r[9])
    return {"asked": len(asked), "steps": len(steps), "scripts": len({s[:2] for s in steps}), "set": len(sets),
            "cleared": len(clears), "never": len(set(asked) - sets - clears), "none": sum(1 for s in steps if s[5] == 0),
            "some": sum(1 for s in steps if s[5] > 0), "many": sum(1 for s in steps if s[5] == TOO_MANY),
            "ruled": sum(needed.values()), "several": sum(1 for s in steps if s[6] > 1),
            "vague": sum(1 for s in steps if s[5] > 0 and s[6] == 0), "flags": len({r[7] for r in rows if r[7]})}
