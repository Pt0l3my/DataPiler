"""Where the game's event scripts set a flag that a job names, or take it back, read through EldenNet's devkit (DP44 and
DP48, settled S119 and S121). The job names the flags, each one that EldenNet uses or holds as a written lead, and the
reader hands over the places of these alone (`devkit_helper.py`, `en_dk_flags`): the flag, the script's map, the event,
which of the two, and the first and the last flag of the range that the step takes.

A flag that isn't in the table is set by no event script that was read. The game's own program may still set it, or a
character's talk script: neither is looked at.

Like all of the game's numbers they stay on the PC, but for a share file for research that carries the label
`script_flags`. Such a file is never committed."""

from __future__ import annotations

import struct
import threading
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Iterable, Sequence

from . import devkit_text, scripts

ALONE, RANGE, ONE_OF_RANGE = 1, 2, 3     # eldennet_devkit.h: EN_DK_FLAG_
KNOWN = (2, 66, 69)                      # the kinds of step that set one flag: 66 and 69 borne out by DP43's run
ODD_MOST = 20                            # the steps of a range are believed when at most one in so many is laid out otherwise

# What read_flags makes, a row each: `sets` says that the event sets the flag; it takes it back otherwise. `first` and `last`
# are the flag itself for a step that does it to this flag alone.
COLUMNS: tuple[tuple[str, str], ...] = (("flag", "int"), ("map", "int"), ("event", "int"), ("sets", "bool"), ("first", "int"),
                                        ("last", "int"))
COUNTS = ("version", "events", "steps", "amiss", "shared", "shared_amiss", "given", "runs", "lost", "short_of", "odd",
          "cut_short", "alone", "ranges", "odd_ranges", "own")          # eldennet_devkit.h: en_dk_flag_count
RECORD = scripts.Record(b"G", struct.Struct("<8I"), COUNTS,             # a map's number, then the library's en_dk_flag
                        lambda r: r[3] in (0, 1) and r[4] in (ALONE, RANGE, ONE_OF_RANGE) and r[6] <= r[1] <= r[7])


def read(library: devkit_text.Library, executable: Path, maps: Sequence[int], wanted: Sequence[int], *,
         cancel: threading.Event, launch: Callable[[], Sequence[str]] = devkit_text.command,
         progress: Callable[[int], None] = lambda done: None) -> scripts.Reading:
    """Rows: (map, flag, event, sets, how, kind, first, last). As scripts.read."""
    asked = set(wanted)
    record = replace(RECORD, right=lambda r: RECORD.right(r) and r[1] in asked)
    return scripts.read(library, executable, {"scripts": list(maps), "flags": list(wanted)}, record, cancel=cancel,
                        launch=launch, progress=progress)


@dataclass(frozen=True)
class Kind:
    """A kind of step that sets a flag or takes one back, the places it gave, and whether they are kept."""
    kind: int
    places: int
    kept: bool


def settle(got: scripts.Reading) -> tuple[list[tuple], list[Kind]]:
    """The rows as COLUMNS, each once, by flag, and the kinds of step that gave them. A kind that sets one flag is kept when
    it is in KNOWN, and those that take a range when the steps of such kinds are laid out as a range, all but a few."""
    ranges = got.total("odd_ranges") * ODD_MOST <= got.total("ranges")
    kept = {(how, kind): ranges if how != ALONE else kind in KNOWN for _, _, _, _, how, kind, _, _ in got.rows}
    kinds = [Kind(kind, sum(1 for r in got.rows if r[4:6] == (how, kind)), kept[how, kind]) for how, kind in sorted(kept)]
    out = {(flag, scripts.map_of(map_), event, bool(sets), first, last)
           for map_, flag, event, sets, how, kind, first, last in got.rows if kept[how, kind]}
    return sorted(out), kinds


def told(rows: Iterable[tuple], asked: Sequence[int]) -> dict[str, int]:
    """What the log says of the rows: numbers of numbers."""
    sets: Counter = Counter(r[0] for r in rows if r[3])
    back = {r[0] for r in rows if not r[3]}
    return {"asked": len(asked), "set": len(sets), "never": len(set(asked) - set(sets)), "many": sum(
        1 for n in sets.values() if n > 1), "back": len(back)}
