"""The great fights' numbers, read from the game's event scripts through EldenNet's devkit (DP43, settled S118): whose
name stands on the health bar that a script shows, and which flags a script sets as it settles that a foe is dead.

The reader hands over numbers alone, and of nothing else that a script does (`devkit_helper.py`, `en_dk_fights`). Which
of a script's steps sets a flag is known from other projects' notes only, so the reader hands over whatever looks like
one, each with its kind, and `settle` keeps a kind that is known to, or that the game bears out: one that sets a flag
with the fallen character's own number, as the game does for its great foes. The name numbers are checked against the
game's names by the runner.

Like all of the game's numbers they stay on the PC, but for a share file for research that carries the label
`great_fights`. Such a file is never committed."""

from __future__ import annotations

import struct
import threading
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Sequence

from . import devkit_text, scripts
from .scripts import map_of

BAR, FALL = 1, 2                         # eldennet_devkit.h: EN_DK_FIGHT_BAR and EN_DK_FIGHT_FALL
KNOWN = (2, 66, 69)                      # the kinds of step that set a flag, by other projects' notes

# What read_fights makes, a row each: `what` is 1 for a bar and 2 for a fall. A bar's `number` is the number of the
# name on it. A fall's is a flag the event sets, 0 when it sets none, and `after` says that it is set after the step
# that settles the death. The bar and the fall of one foe often stand in two events of the same map. The flags one event
# sets for one character stand in the order in which it sets them.
COLUMNS: tuple[tuple[str, str], ...] = (("what", "int"), ("map", "int"), ("event", "int"), ("entityId", "int"),
                                        ("number", "int"), ("after", "bool"))
COUNTS = ("version", "events", "steps", "amiss", "shared", "shared_amiss", "given", "runs", "lost", "short_of", "odd",
          "nameless", "hidden", "falls", "cut_short")        # eldennet_devkit.h: en_dk_fight_count
RECORD = scripts.Record(b"F", struct.Struct("<7I"), COUNTS,             # a map's number, then the library's en_dk_fight
                        lambda r: r[1] in (BAR, FALL))


@dataclass(frozen=True)
class Kind:
    """A kind of step that may set a flag: how many flags it set in all, how many of them have the fallen character's own
    number, and whether its rows are kept."""
    kind: int
    flags: int
    own: int
    kept: bool


def read(library: devkit_text.Library, executable: Path, maps: Sequence[int], *, cancel: threading.Event,
         launch: Callable[[], Sequence[str]] = devkit_text.command,
         progress: Callable[[int], None] = lambda done: None) -> scripts.Reading:
    """Rows: (map, what, kind, event, entity, number, after). As scripts.read."""
    return scripts.read(library, executable, {"scripts": list(maps)}, RECORD, cancel=cancel, launch=launch,
                        progress=progress)


def settle(rows: Iterable[tuple]) -> tuple[list[tuple], list[Kind]]:
    """The rows as COLUMNS, each once, and the kinds of step whose flags were looked at. A kind that is not in KNOWN is
    dropped unless it set a flag with the fallen character's own number; a fall that loses all its flags by it stays, as
    one without a flag."""
    rows = list(rows)
    flags = Counter(r[2] for r in rows if r[1] == FALL and r[5])
    own = Counter(r[2] for r in rows if r[1] == FALL and r[5] and r[5] == r[4])
    kinds = [Kind(k, n, own[k], k in KNOWN or own[k] > 0) for k, n in sorted(flags.items())]
    kept = {k.kind for k in kinds if k.kept}
    out: dict[tuple, None] = {}
    left = dict.fromkeys((r[0], r[3], r[4]) for r in rows if r[1] == FALL)      # falls without a flag, so far
    for map_, what, kind, event, entity, number, after in rows:
        if what == FALL:
            if not number or kind not in kept:
                continue
            left.pop((map_, event, entity), None)
        out[what, map_of(map_), event, entity, number, bool(after)] = None
    for map_, event, entity in left:
        out[FALL, map_of(map_), event, entity, 0, False] = None
    return sorted(out, key=lambda r: r[:4]), kinds       # by all but the number: those of one event stay in its order


def where(rows: Iterable[tuple], stands: Iterable[tuple[int, int]]) -> Counter:
    """How many of the characters with a bar (each once a map) stand, by `stands` (map, entity number), on that map,
    elsewhere, or nowhere."""
    on: dict[int, set[int]] = {}
    for map_, entity in stands:
        on.setdefault(entity, set()).add(map_)
    out: Counter = Counter(here=0, elsewhere=0, nowhere=0)
    for map_, entity in {(r[1], r[3]) for r in rows if r[0] == BAR}:
        at = on.get(entity)
        out["nowhere" if at is None else "here" if map_ in at else "elsewhere"] += 1
    return out


def told(rows: Sequence[tuple]) -> dict[str, int]:
    """What the log says of the rows: numbers of numbers."""
    bars = [r for r in rows if r[0] == BAR]
    falls = {(r[1], r[3]) for r in rows if r[0] == FALL}
    flagged = {(r[1], r[3]) for r in rows if r[0] == FALL and r[4]}
    own = {(r[1], r[3]) for r in rows if r[0] == FALL and r[4] == r[3]}
    foes = {(r[1], r[3]) for r in bars}
    return {"bars": len(bars), "names": len({r[4] for r in bars}), "foes": len(foes),
            "maps": len({r[1] for r in bars}), "falls": len(falls), "flagged": len(flagged), "own": len(own),
            "both": len(foes & falls), "both_flagged": len(foes & flagged)}
