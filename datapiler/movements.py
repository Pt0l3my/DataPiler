"""Which of the movements that a job names the characters' bodies have, and how long they last, read through EldenNet's devkit
(DP66, settled S146). For finding out which people the game itself gives steps for a turn, so that EldenNet can ask for these in
place of turning a body whose feet stand still.

The job names bodies (`bodies`: the number in the name of a character's model, 0 for the human one) and movements
(`movements`: the set times a million, and the number in the set). The reader (`en_dk_movements`) looks them up in the
files of each body's movements and says of these numbers alone whether they are there and how long they last; of whatever
else a body has it gives counts, all bodies' together in the log. Where the files lie and how they are laid out are leads,
which those counts bear out or don't.

The table may go to a share file for research that carries the label LABEL. Such a file is never committed."""

from __future__ import annotations

import struct
import threading
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Sequence

from . import devkit_text
from .devkit_text import NOT_FOUND, OK, _Wrong

STEP, LABEL = "list_movements", "movements"
TIMEOUT = 900.0                          # seconds: the human body alone has files by the hundred megabytes
BODIES_MOST, BODY_MOST = 30, 9999        # that a job names (DP66), and the largest number there is
NAMED_MOST, NUMBER_MOST = 60, 999_999_999                # movements, likewise, with those of list_plays
NONE, OWN, TAKES, ANOTHER, UNCLEAR = range(5)            # EN_DK_ENTRY_ of eldennet_devkit.h
MISSING, WHOLE, IN_PART = 0, 1, 2        # `read`: the body has no such file, every one was read, or some could not be

# What list_movements makes. For each body a row of its own first, with `movement` -1 and `read` as above; then one for each of the
# job's movements that it has, in the job's order: `file` when it has a file of its own; `entry`, what the body's tables say of it, 0
# nothing, 1 it stands for itself, 2 it moves as another does, 3 it is another, 4 not known; `lasts`, milliseconds, 0 when no file says
# it; `by_other` when that is the other's. A body of which only a part could be read may have more than is told.
COLUMNS: tuple[tuple[str, str], ...] = (("body", "int"), ("read", "int"), ("movement", "int"), ("file", "bool"), ("entry", "int"),
                                        ("lasts", "int"), ("by_other", "bool"))
MOVEMENT = struct.Struct("<6I")          # a body's number, then the library's en_dk_movement
COUNTS = ("binders", "split", "by_set", "unread", "why", "files", "agree", "tables", "tables_amiss", "entries", "looked",
          "silent")                      # en_dk_movement_count


@dataclass(frozen=True)
class Body:
    number: int
    answer: int
    count: dict[str, int]
    has: tuple[tuple[int, ...], ...]     # number, file, entry, lasts, by: of each movement asked about

    @property
    def read(self) -> int:
        c = self.count
        if self.answer == NOT_FOUND:
            return MISSING
        return WHOLE if self.answer == OK and not (c["unread"] or c["tables_amiss"]) else IN_PART


@dataclass
class Reading:
    version: tuple[int, ...] | None = None
    archives: int = 0
    usable: int = 0
    bodies: list[Body] = field(default_factory=list)

    def total(self, name: str) -> int:
        return sum(b.count[name] for b in self.bodies)


def read(library: devkit_text.Library, executable: Path, bodies: Sequence[int], movements: Sequence[int], *,
         cancel: threading.Event, timeout: float = TIMEOUT, launch: Callable[[], Sequence[str]] = devkit_text.command,
         progress: Callable[[int], None] = lambda done: None, game_running: Callable[[], bool] = lambda: False) -> Reading:
    """progress(bodies done). Raises as devkit_text.session does."""
    return devkit_text.session(library, executable, {"bodies": list(bodies), "movements": list(movements)}, lambda stream: gather(
        devkit_text.steps(stream, (b"V",)), bodies, movements, progress), cancel=cancel, timeout=timeout, launch=launch,
                               game_running=game_running)


def gather(steps: Iterable[tuple], bodies: Sequence[int], movements: Sequence[int],
           progress: Callable[[int], None] = lambda done: None) -> Reading:
    out, now = Reading(), []
    for kind, data in steps:
        if kind == b"V":
            now.extend(MOVEMENT.iter_unpack(data))
        elif data["step"] == "open":
            out.version = devkit_text.version_of(data)
            out.archives, out.usable = int(data["archives"]), int(data["usable"])
        elif data["step"] == "movements" and len(out.bodies) < len(bodies):
            number, answer = int(data["body"]), int(data["answer"])
            if number != bodies[len(out.bodies)] or not all(_right(r, number) for r in now) or \
                    [r[1] for r in now] != (list(movements) if answer == OK else []):
                raise _Wrong
            out.bodies.append(Body(number, answer, {k: int(data[k]) for k in COUNTS}, tuple(r[1:] for r in now)))
            now = []
            progress(len(out.bodies))
        else:
            raise _Wrong
    if now or len(out.bodies) != len(bodies):
        raise _Wrong
    return out


def _right(r: tuple[int, ...], body: int) -> bool:
    _, _, file, entry, lasts, by = r
    return (r[0] == body and file in (0, 1) and NONE <= entry <= UNCLEAR and by in (0, 1) and
            (not by or (lasts > 0 and entry in (TAKES, ANOTHER))) and (not lasts or by == 1 or file == 1))


def settle(got: Reading) -> list[tuple]:
    """The rows as COLUMNS."""
    out: list[tuple] = []
    for b in got.bodies:
        out.append((b.number, b.read, -1, False, NONE, 0, False))
        out.extend((b.number, b.read, number, bool(file), entry, lasts, bool(by))
                   for number, file, entry, lasts, by in b.has if file or entry != NONE)
    return out


def told(got: Reading) -> dict[str, int]:
    """What the log says of the movements that are there."""
    there = [(b.number, *m) for b in got.bodies for m in b.has if m[1] or m[2] != NONE]
    entries = Counter(m[3] for m in there)
    return {"asked": sum(len(b.has) for b in got.bodies), "there": len(there), "with": len({m[0] for m in there}),
            "file": sum(m[2] for m in there), "own": entries[OWN], "takes": entries[TAKES], "another": entries[ANOTHER],
            "unclear": entries[UNCLEAR], "lasts": sum(1 for m in there if m[4]), "by": sum(m[5] for m in there)}
