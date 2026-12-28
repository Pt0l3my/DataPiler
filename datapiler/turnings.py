"""Which movements turn a character's body on the spot, whatever their numbers are, read through EldenNet's devkit (DP67, settled S147).
For finding steps that the game itself has for a turn, where DP66's numbers find none.

The job names bodies (`bodies`: the number in the name of a character's model, 0 for the human one) and, if it likes, a few movements
(`movements`) that are told whatever they do. The reader (`en_dk_turnings`) takes the way of the body as a whole in each of its movements,
from the first moment to the last, and hands over those that turn it by 20 degrees or more and end less than a metre from where they began. Nothing
is told of how the limbs move, and of the other movements there are counts. How the files are laid out are leads, which the counts bear
out or don't.

The table has at most ROWS_MOST rows, and may go to a share file for research that carries the label LABEL. Such a file is never committed."""

from __future__ import annotations

import struct
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Sequence

from . import devkit_text, movements
from .devkit_text import NOT_FOUND, OK, _Wrong

STEP, LABEL = "list_turnings", "turnings"
TIMEOUT = 1800.0                         # seconds: every movement of a body is gone through
BODIES_MOST, BODY_MOST = movements.BODIES_MOST, movements.BODY_MOST
NAMED_MOST = movements.NAMED_MOST        # with those of list_movements and list_plays
ROWS_MOST = 400                          # that a job tells (DP67)
NONE, STILL, READ, UNCLEAR, OTHER = range(5)             # EN_DK_WAY_ of eldennet_devkit.h
LEAST, AWAY = 200, 1000                  # tenths of a degree from which on it is a turn, and millimetres below which it is on the spot

# What list_turnings makes. For each body a row of its own first, with `movement` -1: `read` (0 it has no such files, 1 every one was
# read, 2 some could not be), `files`, how many movements it has, `turning`, how many of them turn it on the spot, and `left_out`, how many
# of these the table has no row for. Then one for each of the job's movements that it has, in the job's order (`named`), and one for each of
# the others that turn it on the spot, by their numbers: `says`, what its file says of the body's way, 1 it has none, 2 it was read, 3 it
# isn't clear, 4 the file is laid out in another way; `turns`, tenths of a degree, the sign being the side; `moves`, millimetres from where
# it begins to where it ends; `lasts`, milliseconds; `alike`, how many further ones do exactly the same and have no row.
COLUMNS: tuple[tuple[str, str], ...] = (("body", "int"), ("read", "int"), ("files", "int"), ("turning", "int"), ("left_out", "int"),
                                        ("movement", "int"), ("named", "bool"), ("says", "int"), ("turns", "int"), ("moves", "int"),
                                        ("lasts", "int"), ("alike", "int"))
TURNING = struct.Struct("<4Ii2I")        # a body's number, then the library's en_dk_turning
COUNTS = ("binders", "unread", "why", "files", "other", "still", "unclear", "read", "again", "agree", "turned")  # en_dk_turning_count,
SIDES = ("to_one", "to_other")           # and its two lists of four


@dataclass(frozen=True)
class Body:
    number: int
    answer: int
    count: dict[str, int]
    steps: tuple[int, ...]               # those on the spot, by the side and by how far: eight numbers
    told: tuple[tuple[int, ...], ...]    # number, named, says, turns, moves, lasts

    @property
    def read(self) -> int:
        if self.answer == NOT_FOUND:
            return movements.MISSING
        return movements.WHOLE if self.answer == OK and not self.count["unread"] else movements.IN_PART


@dataclass
class Reading:
    version: tuple[int, ...] | None = None
    archives: int = 0
    usable: int = 0
    bodies: list[Body] = field(default_factory=list)

    def total(self, name: str) -> int:
        return sum(b.count[name] for b in self.bodies)


@dataclass
class Listed:
    rows: list[tuple] = field(default_factory=list)
    on_the_spot: int = 0
    alike: int = 0                       # of these, those that a row of another one stands for
    left: int = 0                        # and those left out at the bound


def read(library: devkit_text.Library, executable: Path, bodies: Sequence[int], named: Sequence[int], *,
         cancel: threading.Event, timeout: float = TIMEOUT, launch: Callable[[], Sequence[str]] = devkit_text.command,
         progress: Callable[[int], None] = lambda done: None, game_running: Callable[[], bool] = lambda: False) -> Reading:
    """progress(bodies done). Raises as devkit_text.session does."""
    return devkit_text.session(library, executable, {"bodies": list(bodies), "turnings": list(named)}, lambda stream: gather(
        devkit_text.steps(stream, (b"V",)), bodies, named, progress), cancel=cancel, timeout=timeout, launch=launch,
                               game_running=game_running)


def gather(steps: Iterable[tuple], bodies: Sequence[int], named: Sequence[int],
           progress: Callable[[int], None] = lambda done: None) -> Reading:
    out, now = Reading(), []
    for kind, data in steps:
        if kind == b"V":
            now.extend(TURNING.iter_unpack(data))
        elif data["step"] == "open":
            out.version = devkit_text.version_of(data)
            out.archives, out.usable = int(data["archives"]), int(data["usable"])
        elif data["step"] == "turnings" and len(out.bodies) < len(bodies):
            number, answer = int(data["body"]), int(data["answer"])
            sides = [int(x) for side in SIDES for x in data[side]]
            if number != bodies[len(out.bodies)] or len(sides) != 8 or not _right(now, number, named, answer, sum(sides)):
                raise _Wrong
            out.bodies.append(Body(number, answer, {k: int(data[k]) for k in COUNTS}, tuple(sides), tuple(r[1:] for r in now)))
            now = []
            progress(len(out.bodies))
        else:
            raise _Wrong
    if now or len(out.bodies) != len(bodies):
        raise _Wrong
    return out


def _on_the_spot(turns: int, moves: int) -> bool:
    return abs(turns) >= LEAST and moves <= AWAY


def _right(rows: list[tuple[int, ...]], body: int, named: Sequence[int], answer: int, count: int) -> bool:
    if answer != OK:
        return not rows
    first, rest = rows[:len(named)], rows[len(named):]
    numbers = [r[1] for r in rest]
    return (all(r[0] == body and NONE <= r[3] <= OTHER and (r[3] == READ or not any(r[4:])) for r in rows) and
            [(r[1], r[2]) for r in first] == [(n, 1) for n in named] and
            all(r[2] == 0 and r[3] == READ and _on_the_spot(r[4], r[5]) for r in rest) and
            numbers == sorted(set(numbers) - set(named)) and len(rest) <= count <= len(rows))


def _shares(wants: Sequence[int], room: int) -> list[int]:
    """How many rows each body gets when there isn't room for all: up to half of them the first that the job names, the others the same
    each, and what one doesn't need goes to the others."""
    if not wants:
        return []
    others = _even(wants[1:], room - min(wants[0], (room + 1) // 2))
    return [min(wants[0], room - sum(others)), *others]


def _even(wants: Sequence[int], room: int) -> list[int]:
    out, open_ = [0] * len(wants), [k for k, w in enumerate(wants) if w]
    while open_ and room >= len(open_):
        each = min(room // len(open_), min(wants[k] - out[k] for k in open_))
        for k in open_:
            out[k] += each
        room -= each * len(open_)
        open_ = [k for k in open_ if out[k] < wants[k]]
    for k in open_[:room]:
        out[k] += 1
    return out


def settle(got: Reading) -> Listed:
    """The rows as COLUMNS. Of movements that do exactly the same the one with the lowest number stands for all; where the bound is
    reached, those stay that end nearest to where they began."""
    out = Listed()
    named = [[t for t in b.told if t[1] and t[2] != NONE] for b in got.bodies]
    others: list[list[tuple]] = []
    for b in got.bodies:
        same: dict[tuple, list[int]] = {}
        for number, is_named, _, turns, moves, lasts in b.told:
            if not is_named:
                same.setdefault((turns, moves, lasts), []).append(number)
        others.append([(numbers[0], *does, len(numbers) - 1) for does, numbers in same.items()])
    room = _shares([len(o) for o in others], ROWS_MOST - len(got.bodies) - sum(len(x) for x in named))
    for b, mine, more, many in zip(got.bodies, named, others, room):
        kept = sorted(sorted(more, key=lambda t: (t[2], t[0]))[:many])
        alike = sum(t[4] for t in kept)
        turning = sum(b.steps)
        left = sum(1 + t[4] for t in more) - len(kept) - alike
        out.on_the_spot, out.alike, out.left = out.on_the_spot + turning, out.alike + alike, out.left + left
        out.rows.append((b.number, b.read, b.count["files"], turning, left, -1, False, NONE, 0, 0, 0, 0))
        out.rows += [(b.number, b.read, 0, 0, 0, number, True, says, turns, moves, lasts, 0) for number, _, says, turns, moves, lasts in mine]
        out.rows += [(b.number, b.read, 0, 0, 0, number, False, READ, turns, moves, lasts, same) for number, turns, moves, lasts, same in kept]
    return out
