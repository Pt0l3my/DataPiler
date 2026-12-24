"""Which flags the game's event scripts ask before they set a flag that a job names, or take it back, read through EldenNet's
devkit (DP53, settled S126). The reader hands over the steps that do so (`devkit_helper.py`, `en_dk_sets`), each with the flags
that the same event asks before it: those that the job names, and besides them eight others at most, else none.

A character's stage is set by an event, which very likely waits for a flag that a talk sets (EldenNet's y1.68). So a job's next
step can take the flags found here and look for them in the talk scripts (`talks.py`).

A flag that isn't in the table is set by no event script that was read. The game's own program may still do it, or a talk.

Like all of the game's numbers they stay on the PC, but for a share file for research that carries the label
`event_asks`. Such a file is never committed."""

from __future__ import annotations

import struct
import threading
from dataclasses import replace
from pathlib import Path
from typing import Callable, Iterable, Sequence

from . import devkit_text, scripts, switches

ROWS_MOST = 3000                         # over a job, with those of the talk scripts: more than that, and the step fails (DP53)
ALONE, RANGE, ONE_OF_RANGE = 1, 2, 3     # eldennet_devkit.h: EN_DK_FLAG_
NOTHING, TIME, SOMETHING = 0, 1, 2       # EN_DK_AFTER_: what the event waited for before the step

# What read_asks makes, a row for each flag that a step asks, or one with `asked` 0. `step` is the step's turn in this table among
# those of its event. The last five are as in talks.COLUMNS: how many flags are asked, how many ways lead to the step, one of
# the flags, and on which of the ways it has to be set and on which clear.
COLUMNS: tuple[tuple[str, str], ...] = (("map", "int"), ("event", "int"), ("step", "int"), ("flag", "int"), ("sets", "bool"),
                                        ("flags", "int"), ("ways", "int"), ("asked", "int"), ("set", "int"), ("clear", "int"))
REFERENCES = ("event", "flag", "asked")                  # the game's own numbers
ASKED = 7                                                # the column `asked`


def _right(r: tuple) -> bool:
    _map, step, flag, _event, on, how, after = r[:7]
    return (step > 0 and flag > 0 and on in (0, 1) and how in (ALONE, RANGE, ONE_OF_RANGE) and
            after in (NOTHING, TIME, SOMETHING) and scripts.right_asks(*r[7:]))


# a map's number, then the library's en_dk_set: step, flag, event, on, how, after, ways, asks, ask, set, clear
RECORD = scripts.Record(b"E", struct.Struct("<12I"), switches.COUNTS, _right)


def read(library: devkit_text.Library, executable: Path, maps: Sequence[int], wanted: Sequence[int], *,
         cancel: threading.Event, launch: Callable[[], Sequence[str]] = devkit_text.command,
         progress: Callable[[int], None] = lambda done: None) -> scripts.Reading:
    """As scripts.read, for the scripts of the maps numbered so."""
    asked = set(wanted)
    record = replace(RECORD, right=lambda r: RECORD.right(r) and r[2] in asked)
    return scripts.read(library, executable, {"scripts": list(maps), "sets": list(wanted)}, record, cancel=cancel,
                        launch=launch, progress=progress)


def settle(got: scripts.Reading, wanted: Sequence[int], clears: bool) -> tuple[list[tuple], dict[str, int]]:
    """The rows as COLUMNS, without the steps that take a flag back unless `clears`, and what the log says of the steps."""
    named = set(wanted)
    found: dict[tuple[int, int], list[tuple]] = {}
    for map_, step, *rest in got.rows:
        found.setdefault((map_, step), []).append(tuple(rest))
    whose: dict[tuple[int, int], set[tuple]] = {}
    told = dict.fromkeys(("sets", "clears", "ranges", "picks", "at_once", "in_time"), 0)
    for (map_, _), records in found.items():
        flag, event, on, how, after = records[0][:5]
        asked = scripts.asked_of(records, named, named)
        told["sets" if on else "clears"] += 1
        if not (on or clears):
            continue
        told["ranges"] += how == RANGE
        told["picks"] += how == ONE_OF_RANGE
        told["at_once"] += after == NOTHING
        told["in_time"] += after == TIME
        whose.setdefault((scripts.map_of(map_), event), set()).add((flag, bool(on), *asked))
    rows = [(map_, event, n, flag, on, asks, ways, *a)
            for (map_, event), steps in sorted(whose.items())
            for n, (flag, on, asks, ways, asked) in enumerate(sorted(steps), 1) for a in asked or ((0, 0, 0),)]
    return rows, told


def told(rows: Iterable[tuple], asked: Sequence[int]) -> dict[str, int]:
    """What the log says of the rows: numbers of numbers."""
    rows = list(rows)
    sets = {r[3] for r in rows if r[4]}
    return {"asked": len(asked), "events": len({r[:2] for r in rows}), "set": len(sets), "never": len(set(asked) - sets),
            **scripts.told_of_steps(rows, 5)}
