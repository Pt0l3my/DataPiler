"""Every flag that a few talk scripts named by a job set, clear or ask, read through EldenNet's devkit (DP54, settled S127). The
job names talks of characters that EldenNet has, ten at most, and the reader hands over their flags in the order of the script
(`devkit_helper.py`, `en_dk_talk_flags`), each once for each of the three. What is asked on the way to a step isn't told.

A talk is told by its block and its turn in there, as `talks.py` has it, and never by its number. A job gives ROWS_MOST rows at
most. A talk that would take it past that is left out whole, in the job's order, and the log counts it. The reader hands over
one flag more than that of a talk with more still (EN_DK_TALK_FLAGS_MOST), so a list that it cut is always left out.

Like all of the game's numbers they stay on the PC, but for a share file for research that carries the label
`talk_lists`. Such a file is never committed."""

from __future__ import annotations

import struct
import threading
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Sequence

from . import devkit_text, scripts, talks
from .devkit import DevkitError

TALKS_MOST = 10                          # that a job names: EN_DK_TALKS_MOST
ROWS_MOST = 500                          # over a job (DP54)
SETS, CLEARS, ASKS, COUNTS = 1, 2, 3, 4  # eldennet_devkit.h: EN_DK_TALK_

# What list_talks makes, a row each: `order` is the flag's turn in the script, and `does` 1 when the script sets it, 2 when it
# clears it and 3 when it asks for it, alone or as the first of several that it reads as one number.
COLUMNS: tuple[tuple[str, str], ...] = (("block", "int"), ("script", "int"), ("order", "int"), ("flag", "int"), ("does", "int"))
REFERENCES = ("block", "flag")                           # the game's own numbers


def _right(r: tuple) -> bool:
    _map, _talk, turn, flag, does = r
    return flag == does == 0 if turn == 0 else flag > 0 and does in (SETS, CLEARS, ASKS, COUNTS)


# a map's number, then the library's en_dk_talk_flag: talk, turn, flag, does
RECORD = replace(talks.RECORD, letter=b"L", layout=struct.Struct("<5I"), right=_right)


def read(library: devkit_text.Library, executable: Path, maps: Sequence[int], wanted: Sequence[int], *,
         cancel: threading.Event, launch: Callable[[], Sequence[str]] = devkit_text.command,
         progress: Callable[[int], None] = lambda done: None, game_running: Callable[[], bool]) -> scripts.Reading:
    """As talks.read, with the talks wanted."""
    named = set(wanted)
    record = replace(RECORD, right=lambda r: RECORD.right(r) and (r[2] == 0 or r[1] in named))
    return scripts.read(library, executable, {"talks": list(maps), "named": list(wanted)}, record, cancel=cancel,
                        launch=launch, progress=progress, game_running=game_running)


@dataclass
class Told:
    """The rows as COLUMNS, and what the log says of them."""
    rows: list[tuple] = field(default_factory=list)
    asked: int = 0
    there: int = 0                       # talks of these that the game has
    left_out: list[int] = field(default_factory=list)      # how many rows each talk would take that isn't told
    several: int = 0                     # talks whose scripts differ from map to map: the one with the most flags is told
    does: dict[int, int] = field(default_factory=lambda: dict.fromkeys((SETS, CLEARS, ASKS, COUNTS), 0))


def settle(got: scripts.Reading, wanted: Sequence[int], room: int = ROWS_MOST) -> Told:
    """`room`: how many rows the job may still give."""
    lists: dict[int, list[list[tuple]]] = {}             # of each talk one for each script of its, on whichever map
    now: tuple[int, int] | None = None
    for map_, talk, turn, flag, does in got.rows:
        if turn == 0:
            now = map_, talk
            lists.setdefault(talk, []).append([])
        elif now != (map_, talk) or turn != len(lists[talk][-1]) + 1:
            raise DevkitError("EldenNet's reader answered in a form DataPiler does not know")
        else:
            lists[talk][-1].append((flag, does))
    out = Told(asked=len(wanted))
    turns = talks.by_block(lists)
    for talk in wanted:
        if talk not in lists:
            continue
        out.there += 1
        out.several += len({tuple(flags) for flags in lists[talk]}) > 1
        flags = max(lists[talk], key=len)
        told = dict.fromkeys((flag, ASKS if does == COUNTS else does) for flag, does in flags)
        if len(flags) > ROWS_MOST or len(out.rows) + len(told) > room:
            out.left_out.append(max(len(told), len(flags) if len(flags) > ROWS_MOST else 0))
            continue
        for _, does in flags:
            out.does[does] += 1
        out.rows += [(*turns[talk], n, *one) for n, one in enumerate(told, 1)]
    out.rows.sort()
    return out
