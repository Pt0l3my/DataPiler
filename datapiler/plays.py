"""Where the game's event scripts have one of EldenNet's people play a movement, or turn to somebody, read through EldenNet's
devkit (DP66, settled S146). The job names rows of the table of characters, as read_switches does, and movements. The reader hands
over the bodies that the maps hold for these rows, with the groups each belongs to (`en_dk_bodies`), and then every step of a
script that has one of these bodies or groups play a movement or turn (`en_dk_plays`). A step of another kind is handed over
only when it holds one of them and one of the named movements: so that a wrong lead about the two kinds is seen.

What the game's own program or a character's talk script has a body play isn't seen.

The table may go to a share file for research that carries the label LABEL. Such a file is never committed."""

from __future__ import annotations

import struct
import threading
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

from . import devkit_text, scripts, switches

STEP, LABEL = "list_plays", "script_plays"
TIMEOUT = switches.TIMEOUT
ROWS_MOST = 500                          # of a job (DP66); the log counts the rest
PLAY, TURN = (2003, 18), (2004, 14)      # the two kinds of step: a bank and a number there; leads, as eldennet_devkit.h has them
PLAYS, TURNS, ELSE = 1, 2, 3             # `how`
COUNTS = (*switches.COUNTS[:12], "played", "turned", "named")            # en_dk_play_count

# What list_plays makes, a row for each step and each of the named characters' bodies that it is for. `entityId` is 0 for a body without
# a number of its own, which only a group's can reach. `movement` is -1 or 0 for a turn that names none, `target` the number of
# whom the body turns to, and 0 for a step that has none. `named`: the movement is one of the job's. Turns stand first, then the steps
# with a named movement, then the others, each by map, event and body.
COLUMNS: tuple[tuple[str, str], ...] = (("map", "int"), ("event", "int"), ("entityId", "int"), ("npcParamId", "int"),
                                        ("how", "int"), ("movement", "int"), ("target", "int"), ("named", "bool"))
LAYOUT = struct.Struct("<5IiI")          # a map's number, then the library's en_dk_play


def record(movements: Sequence[int]) -> scripts.Record:
    named = frozenset(movements)

    def right(r: tuple) -> bool:
        kind = r[3:5]
        return r[1] > 0 and (kind == TURN or (r[6] == 0 and (kind == PLAY or r[5] in named)))
    return scripts.Record(b"Y", LAYOUT, COUNTS, right)


@dataclass
class Listed:
    rows: list[tuple] = field(default_factory=list)      # as COLUMNS, ROWS_MOST at most
    found: int = 0                       # before that
    hows: Counter = field(default_factory=Counter)       # of all of them
    named: int = 0
    plain: int = 0                       # turns that name no movement
    kinds: Counter = field(default_factory=Counter)      # of the steps of other kinds, by bank and number


def read(library: devkit_text.Library, executable: Path, maps: Sequence[int], rows: Sequence[int], movements: Sequence[int], *,
         cancel: threading.Event, launch: Callable[[], Sequence[str]] = devkit_text.command,
         progress: Callable[[int], None] = lambda done: None,
         game_running: Callable[[], bool] = lambda: False) -> switches.Reading:
    """As switches.read, of which it is the first half: the bodies, and then the scripts."""
    return devkit_text.session(library, executable, {"scripts": list(maps), "characters": list(rows), "movements": list(movements)},
                               lambda stream: switches.frames(stream, len(maps), frozenset(rows), progress, record(movements)),
                               cancel=cancel, timeout=TIMEOUT, launch=launch, game_running=game_running)


def how_of(kind: tuple[int, int]) -> int:
    return PLAYS if kind == PLAY else TURNS if kind == TURN else ELSE


def settle(got: switches.Reading, movements: Sequence[int]) -> Listed:
    whose, named, out = switches.whose(got), frozenset(movements), Listed()
    rows = {(scripts.map_of(map_), event, entity, row, how_of((bank, kind)), movement, target, movement in named)
            for map_, body, event, bank, kind, movement, target in got.rows for entity, row in whose.get(body, ())}
    out.kinds.update(r[3:5] for r in got.rows if how_of(r[3:5]) == ELSE)
    out.found, out.named = len(rows), sum(r[7] for r in rows)
    out.hows.update(r[4] for r in rows)
    out.plain = sum(1 for r in rows if r[4] == TURNS and r[5] in (-1, 0))
    out.rows = sorted(rows, key=lambda r: (r[4] != TURNS, not r[7], r))[:ROWS_MOST]
    return out
