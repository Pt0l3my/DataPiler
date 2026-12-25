"""The steps of a few kinds in the game's talk scripts, listed by EldenNet's devkit (DP60, settled S132): in whose script each
is, the numbers it is given, and which kinds of question the script asks before it. For finding out which step turns a
character to face somebody, and with which animation.

A job names at most KINDS_MOST kinds, each by its bank and its number there, and never one that speaks a line, offers an
answer or sets a flag: the check of a job refuses those (REFUSED), and so does the reader (`en_dk_named_steps`). The reader
also holds back any number that is a row of the talk sheet or a text of the menus, and says only that it did. So no text and
no line's number reaches DataPiler; it hands over what is left as numbers (`devkit_helper.py`).

A person is told by the place in the job's list, from 1, or 0 when the script is none of theirs; no script and no talk is
told. A job gives ROWS_MOST rows at most, in the order of its kinds and in each the people's first; the log counts the rest.

They may go to a share file for research that carries the label LABEL. Such a file is never committed."""

from __future__ import annotations

import struct
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

from . import counts, devkit_text
from .devkit_text import OK, _Wrong

STEP, LABEL = "list_talk_steps", "talk_steps"
KINDS_MOST = 10                          # that a job names: EN_DK_STEP_KINDS_MOST
ROWS_MOST = 500                          # of a job (DP60)
KIND_MOST = 9999
NUMBERS, ASKS = 4, 8                     # EN_DK_STEP_NUMBERS, EN_DK_STEP_ASKS
# The banks whose steps may be asked for: what every script may do, and the same done only when a question holds. The others are
# the script's own machines. And the kinds in them that never may, as leads that en-0110 bears out: 1 speaks a line, 17, 19 and
# 149 offer an answer, 11 sets a flag (DP52 to DP54 have rules of their own for it).
BANKS = (1, 5)
REFUSED = (1, 11, 17, 19, 149)

# What list_talk_steps makes, a row for each step that is alike in the scripts it counts. `given`: how many numbers the step is
# given. `known` and `held`: for the first four a bit each, 1 for the first, 2, 4 and 8: it stands in `number1` to `number4`, or
# it is a line's or a text's and isn't told; a number that is neither isn't known, and 0 stands for both. `asks` is how many kinds
# of question come before the step, and `ask1` to `ask8` are they; the first `own` of them the step asks itself.
COLUMNS: tuple[tuple[str, str], ...] = tuple((c, "int") for c in (
    "bank", "kind", "person", "given", "known", "held", *("number%d" % k for k in range(1, NUMBERS + 1)), "own", "asks",
    *("ask%d" % k for k in range(1, ASKS + 1)), "scripts", "times"))
RECORD = struct.Struct("<2i5I4i2I8i2I")  # the library's en_dk_named_step


@dataclass
class Reading:
    version: tuple[int, ...] | None = None
    archives: int = 0
    usable: int = 0
    answer: int = OK
    maps: int = 0
    took: int = 0                        # seconds
    texts: dict[int, int] = field(default_factory=dict)
    scripts: int = 0                     # that could be read
    having: int = 0                      # of them, those with such a step
    unread: int = 0
    cut_short: bool = False
    steps: list[tuple[int, ...]] = field(default_factory=list)


def ask(lines: Sequence[Sequence[int]], people: Sequence[Sequence[int]], kinds: Sequence[Sequence[int]]) -> dict:
    """What the helper is told, as counts.ask, with the kinds of step."""
    return {**counts.ask("count_talks", lines, people), "count": "steps", "kinds": [list(k) for k in kinds]}


def read(library: devkit_text.Library, executable: Path, lines: Sequence[Sequence[int]], people: Sequence[Sequence[int]],
         kinds: Sequence[Sequence[int]], *, cancel: threading.Event, timeout: float = counts.TIMEOUT,
         launch: Callable[[], Sequence[str]] = devkit_text.command,
         game_running: Callable[[], bool] = lambda: False) -> Reading:
    """Raises as devkit_text.session does. A list that could not be made has the reader's answer."""
    return devkit_text.session(library, executable, ask(lines, people, kinds),
                               lambda stream: gather(devkit_text.steps(stream, (b"D",)), kinds, len(people)), cancel=cancel,
                               timeout=timeout, launch=launch, game_running=game_running)


def gather(steps, kinds: Sequence[Sequence[int]], people: int) -> Reading:
    out, listed = Reading(), False
    wanted = {tuple(k) for k in kinds}
    for kind, data in steps:
        if kind == b"D":
            out.steps.extend(RECORD.iter_unpack(data))
        elif data["step"] == "open":
            out.version = devkit_text.version_of(data)
            out.archives, out.usable = int(data["archives"]), int(data["usable"])
        elif data["step"] == "count" and data["count"] == "steps" and not listed:
            listed = True
            out.answer, out.maps, out.took = (int(data[k]) for k in ("answer", "maps", "took"))
            out.texts = {int(table): int(n) for table, n in data["texts"]}
            out.scripts, out.having, out.unread, cut = (int(data[k]) for k in ("scripts", "having", "unread", "cut_short"))
            out.cut_short = cut != 0
        else:
            raise _Wrong
    if not listed or (out.answer != OK and out.steps) or not all(_right(s, wanted, people) for s in out.steps):
        raise _Wrong
    return out


def _right(s: tuple[int, ...], kinds: set[tuple[int, ...]], people: int) -> bool:
    bank, kind, mine, person, _given, known, held, *rest = s
    numbers, own, asks = rest[:NUMBERS], rest[NUMBERS], rest[NUMBERS + 1]
    return ((bank, kind) in kinds and (1 <= person <= people if mine == 1 else mine == person == 0) and
            known | held < 1 << NUMBERS and not known & held and own <= asks and
            all(known >> k & 1 or n == 0 for k, n in enumerate(numbers)))


@dataclass
class Listed:
    """The rows as COLUMNS, and what the log says of them."""
    rows: list[tuple] = field(default_factory=list)
    kinds: list[tuple[int, int, int, int]] = field(default_factory=list)       # bank, kind, its rows, and those told
    held: int = 0                        # rows with a number that is held back


def settle(got: Reading, kinds: Sequence[Sequence[int]]) -> Listed:
    out = Listed()
    for wanted in kinds:
        its = [s for s in got.steps if s[:2] == tuple(wanted)]
        told = its[:ROWS_MOST - len(out.rows)]
        out.rows += [(*s[:2], *s[3:]) for s in told]
        out.kinds.append((*wanted, len(its), len(told)))
        out.held += sum(s[6] != 0 for s in told)
    return out
