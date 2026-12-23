"""Where a map outside the open world lies in it, by the game's own conversion (EldenNet's WHY§78; settled S112).

A dungeon, a castle or a cave has a frame of its own. The rows of `WorldMapLegacyConvParam` carry a position from one
map's frame into another's: from the source's place to the destination's, in metres and without a turn. The rule: take
the rows whose source is the map itself, by its area and both grid numbers; one that leads straight into the open world
asked for wins; if there is none, follow a row to another map and start again. The rows are the game's: a job reads them
on the PC, and no place that they give goes into a log or a share file."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence

FIELDS = ("srcAreaNo", "srcGridXNo", "srcGridZNo", "srcPosX", "srcPosY", "srcPosZ",
          "dstAreaNo", "dstGridXNo", "dstGridZNo", "dstPosX", "dstPosY", "dstPosZ")
WORLDS = (60, 61)
TILE = 256                               # metres of the open world's smallest square, whose middle its numbers name
STEPS = 3                                # rows followed at most: one map of the game's needs three
APART = 64.0                             # metres between two ways that still put a map in one place


@dataclass(frozen=True)
class Put:
    """A map's origin in the open world, in metres east, up and north; how many rows lead there, how many ways there are
    of as few rows, and how far the farthest of those lies from this one."""
    map: int
    x: float
    y: float
    z: float
    steps: int
    ways: int
    apart: float


def put(rows: Iterable[Mapping[str, float]], number: int, area: int) -> Put | None:
    """The map with that number (12010000 for m12_01_00_00) in the open world of that area; None when no row leads
    there. Of several ways of one length the first row's counts. rows: FIELDS by name."""
    out: dict[tuple[int, int, int], list[tuple[tuple[int, int, int], tuple[float, float, float]]]] = {}
    for r in rows:
        values = [r[f] for f in FIELDS]
        if not all(math.isfinite(v) for v in values):
            continue
        source, to = tuple(int(v) for v in values[:3]), tuple(int(v) for v in values[6:9])
        out.setdefault(source, []).append((to, tuple(d - s for s, d in zip(values[3:6], values[9:12]))))
    start = (number // 1_000_000, number // 10_000 % 100, number // 100 % 100)
    here: list[tuple[tuple[tuple[int, int, int], ...], tuple[float, float, float]]] = [((start,), (0.0, 0.0, 0.0))]
    for steps in range(1, STEPS + 1):
        there: list[tuple[float, float, float]] = []
        on = []
        for path, (x, y, z) in here:
            for to, (dx, dy, dz) in out.get(path[-1], ()):
                if to[0] == area:
                    there.append((x + dx + to[1] * TILE, y + dy, z + dz + to[2] * TILE))
                elif to[0] not in WORLDS and to not in path:
                    on.append(((*path, to), (x + dx, y + dy, z + dz)))
        if there:
            first = there[0]
            return Put(number, *first, steps, len(there), max(math.dist(first, t) for t in there))
        here = on
    return None


def named(cols: Sequence[Sequence], rows: Iterable[Sequence]) -> list[dict[str, float]]:
    """A table's rows as `put` takes them. A row that lacks a value leads nowhere."""
    at = {c[0]: k for k, c in enumerate(cols)}
    return [{f: math.nan if r[at[f]] is None else float(r[at[f]]) for f in FIELDS} for r in rows]
