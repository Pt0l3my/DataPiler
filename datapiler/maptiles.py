"""The game's map pictures, read from the game through EldenNet's devkit (design 0003 §3, slice 3; DP39, settled S107).

A map sheet (0 the base map, 1 the one under it, 10 the expansion's) has three levels the game draws, each a grid of
square tiles. The game's own list of masks says which places of a level have a tile and which pieces of the map touch
it, and the tile the game draws there is the variant whose code is those pieces, less those not found yet (EldenNet's
WHY§73). The reader hands over that list and one tile's pixels at a time (`devkit_helper.py`); no picture has to be
exported from Smithbox, and nothing is guessed.

`overview` lays a level out as one PNG: the map alone, cut to where it ends, or all that the tiles hold. The reader
knows what of a tile is map (settled S110). `check` makes numbers alone, of the whole tiles: whether each was read, how
well it meets its neighbours, how far it is from the same tile in an export, where there is one, and where a straight
line of pixels a little see-through runs, which is how a sheet's edge shows. The pictures are the game's: they stay in
the workspace on the PC, and only `check`'s numbers may leave it."""

from __future__ import annotations

import struct
import threading
from dataclasses import dataclass, field
from operator import sub
from pathlib import Path
from typing import Callable, Mapping, Sequence

from . import devkit_text, textures
from .devkit import DevkitError
from .devkit_text import NOT_FOUND, OK, _Wrong
from .logbook import n, own

TIMEOUT = 900.0                          # seconds; a level has 1,681 tiles at most
BYTES_MAX = 2 * 1024 ** 3                # what one reading may hand over; none of it is kept but the image made
SEEN = 128                               # a pixel's alpha from which on it counts as seen
LEAST = 16                               # pixels seen on both sides, for a joint to be measured
AREAS = ("map", "whole")                 # what of the tiles overview lays out
LINE = 0.8                               # so much of a level's column or row a little see-through makes it a line
_WEAK = bytes(1 if 0 < a < 250 else 0 for a in range(256))      # the joints lie at an alpha of 200 to 246

# What check_game_tiles makes: one row for each place of the level where the game draws a tile. x, y: its column and its
# row from below; mask: the pieces that touch it, whose variant is the one read; answer: 0, or the reader's number for
# why it was not read; right, above: how far its edge is from its neighbour's, inside: how far two lines of pixels in
# its own middle are from each other, all in hundredths of a colour step and -1 where there is nothing to measure;
# colour, alpha: the largest difference of any pixel from the same tile in a Smithbox export, -1 without one.
COLUMNS: tuple[tuple[str, str], ...] = (
    ("x", "int"), ("y", "int"), ("mask", "int"), ("answer", "int"), ("width", "int"), ("height", "int"),
    ("right", "int"), ("above", "int"), ("inside", "int"), ("colour", "int"), ("alpha", "int"))

_MASK = struct.Struct("<6I")             # the library's en_dk_mask
_TILE = struct.Struct("<6I")             # devkit_helper.TILE


@dataclass(frozen=True)
class Tile:
    x: int
    y: int
    pieces: int                          # the variant that was read
    answer: int
    width: int
    height: int
    pixels: bytes                        # red, green, blue and alpha, from the top left; empty when not read


@dataclass
class Level:
    """What the game's masks say of one level, and how the reading went."""
    version: tuple[int, ...] | None = None
    archives: int = 0
    usable: int = 0
    threads: int = 1                     # that read the game's files
    refused: int = 0                     # lists of masks the reader did not know, of any sheet
    masks: dict[tuple[int, int], int | None] = field(default_factory=dict)      # None where the game draws nothing
    tiles: int = 0
    answers: dict[int, int] = field(default_factory=dict)        # the reader's number: how many tiles

    @property
    def drawn(self) -> list[tuple[int, int]]:
        return [at for at, mask in self.masks.items() if mask is not None]

    @property
    def grid(self) -> tuple[int, int]:
        """Columns and rows."""
        return max(x for x, _ in self.masks) + 1, max(y for _, y in self.masks) + 1


def read(library: devkit_text.Library, executable: Path, sheet: int, level: int,
         take: Callable[[Level, Tile], None], *, pieces: "str | int" = "all", whole: bool = False, shrink: int = 1,
         cancel: threading.Event, timeout: float = TIMEOUT,
         launch: Callable[[], Sequence[str]] = devkit_text.command,
         progress: Callable[[int, int], None] = lambda done, of: None) -> Level:
    """Every tile the game draws of a level, one at a time to `take`. pieces: "all" as with every piece of the map
    found, "none" the bare tiles, or one variant's code where there is one and the bare tile elsewhere. whole: all that a
    tile holds, and not the map alone. Raises as devkit_text.session does, and DevkitError when the game draws no such level or no tile of it could be read."""
    ask = {"sheet": sheet, "level": level, "shrink": shrink, "pieces": pieces, "whole": whole}
    return devkit_text.session(library, executable, ask, lambda stream: _frames(stream, sheet, level, take, progress),
                               cancel=cancel, timeout=timeout, launch=launch)


def _frames(stream, sheet: int, level: int, take: Callable[[Level, Tile], None],
            progress: Callable[[int, int], None]) -> Level:
    out = Level()
    drawn: list[tuple[int, int]] | None = None
    for kind, data in devkit_text.steps(stream, (b"M", b"I"), BYTES_MAX):
        if kind == b"M":
            if drawn is not None or len(data) % _MASK.size:
                raise _Wrong
            for of, lv, x, y, exists, mask in _MASK.iter_unpack(data):
                if (of, lv) != (sheet, level) or (x, y) in out.masks:
                    raise _Wrong
                out.masks[x, y] = mask if exists else None
        elif kind == b"I":
            x, y, which, answer, width, height = _TILE.unpack_from(data)
            pixels = data[_TILE.size:]
            if not drawn or drawn.pop() != (x, y) or len(pixels) != (0 if answer else width * height * 4):
                raise _Wrong
            out.tiles += 1
            out.answers[answer] = out.answers.get(answer, 0) + 1
            take(out, Tile(x, y, which, answer, width, height, pixels))
            progress(out.tiles, out.tiles + len(drawn))
        elif data["step"] == "open":
            out.version = devkit_text.version_of(data)
            out.archives, out.usable, out.threads = (int(data[k]) for k in ("archives", "usable", "threads"))
        elif data["step"] == "masks" and drawn is None:
            if data["answer"] != OK:
                raise DevkitError(own("the game has no list of its map's pictures") if data["answer"] == NOT_FOUND
                                  else devkit_text.words(int(data["answer"])))
            out.refused = int(data["refused"])
            drawn = out.drawn[::-1]
            if not drawn:
                raise DevkitError("the game draws no level %s of a map sheet %s" % (n(level), n(sheet)))
        else:
            raise _Wrong
    if drawn is None or drawn:
        raise _Wrong
    if not out.answers.get(OK):
        why = next(iter(out.answers))
        raise DevkitError(own("the game has the list of this level's pictures and none of the pictures")
                          if why == NOT_FOUND else devkit_text.words(why))
    return out


# ------------------------------------------------------------------------------------------------ the image

VARIANTS: Mapping[str, str] = {"revealed": "all", "base": "none"}        # textures.VARIANTS without its "code"


def overview(reader: Callable[..., Level], sheet: int, level: int, *, rows_from: str = "bottom",
             variant: str = "revealed", code: int | None = None, labels: bool = False, shrink: int = 1,
             area: str = "map") -> tuple[bytes, dict[str, int], Level]:
    """A level as one PNG, its counts and what was read. With `area` "map" the image holds the map alone and ends where
    it does; `left` and `top` say where it begins in the whole level, whose own size is `of_width` and `of_height`. `reader` is `read` with the library, the executable and what
    can stop it filled in. A tile that could not be read stays transparent. Raises as `read` does, and DevkitError
    when the image would pass textures.MAX_SIDE or its tiles are not one size."""
    canvas = bytearray()
    size = cols = rows = 0
    named: list[tuple[int, int, list[str]]] = []

    def take(all_: Level, t: Tile) -> None:
        nonlocal canvas, size, cols, rows
        if t.answer != OK:
            return
        if not size:
            size, (cols, rows) = t.width, all_.grid
            if max(cols, rows) * size > textures.MAX_SIDE:
                raise DevkitError("that level would make an image over %s pixels a side; choose a smaller level or "
                                  "shrink it" % n(textures.MAX_SIDE))
            canvas = bytearray(cols * size * rows * size * 4)
        if (t.width, t.height) != (size, size) or not size:
            raise DevkitError("the pictures of this level are not all of one size")
        line = cols * size * 4
        top = (rows - 1 - t.y) * size if rows_from == "bottom" else t.y * size
        for k in range(size):
            to = (top + k) * line + t.x * size * 4
            canvas[to:to + size * 4] = t.pixels[k * size * 4:(k + 1) * size * 4]
        if any(t.pixels[3::4]):                  # a tile that lies outside the map has no label
            named.append((t.x * size, top, ["%d,%d" % (t.x, t.y), "%X" % t.pieces]))

    got = reader(sheet, level, take, pieces=code if variant == "code" else VARIANTS[variant], shrink=shrink,
                 whole=area == "whole")
    width, height = cols * size, rows * size
    box = (0, 0, width, height) if area == "whole" else _box(canvas, width)
    if box is None:
        raise DevkitError("none of the map lies in that level's pictures")
    if labels:                                   # after the box is known: they reach past the map's edge
        for x, top, said in named:
            textures.label(canvas, width, x, top, size, said)
    if box != (0, 0, width, height):
        canvas = _cut(canvas, width, box)
    data = textures.png_encode(box[2] - box[0], box[3] - box[1], canvas)
    return data, {"tiles": got.answers[OK], "missing": got.tiles - got.answers[OK], "columns": cols, "rows": rows,
                  "width": box[2] - box[0], "height": box[3] - box[1], "left": box[0], "top": box[1],
                  "of_width": width, "of_height": height}, got


def _box(canvas: bytearray, width: int) -> tuple[int, int, int, int] | None:
    """Left, top, right and bottom of what can be seen; None for nothing."""
    line = width * 4
    left, right, top, bottom = width, 0, -1, -1
    for y in range(len(canvas) // line if line else 0):
        alpha = canvas[y * line + 3:(y + 1) * line:4]
        seen = alpha.lstrip(b"\0")
        if not seen:
            continue
        top, bottom = y if top < 0 else top, y + 1
        left, right = min(left, width - len(seen)), max(right, len(alpha.rstrip(b"\0")))
    return None if top < 0 else (left, top, right, bottom)


def _cut(canvas: bytearray, width: int, box: tuple[int, int, int, int]) -> bytearray:
    out = bytearray()
    for y in range(box[1], box[3]):
        out += canvas[(y * width + box[0]) * 4:(y * width + box[2]) * 4]
    return out


# ------------------------------------------------------------------------------------------------ the check

def _apart(a: bytes, b: bytes) -> int:
    """How far two lines of pixels are from each other: the mean over the three colours, in hundredths; -1 with too few
    pixels seen on both."""
    seen = [i for i in range(0, min(len(a), len(b)), 4) if a[i + 3] >= SEEN and b[i + 3] >= SEEN]
    if len(seen) < LEAST:
        return -1
    total = sum(abs(a[i] - b[i]) + abs(a[i + 1] - b[i + 1]) + abs(a[i + 2] - b[i + 2]) for i in seen)
    return round(100 * total / (3 * len(seen)))


def _column(pixels: bytes, width: int, x: int) -> bytes:
    out = bytearray(len(pixels) // width)
    for part in range(4):
        out[part::4] = pixels[x * 4 + part::width * 4]
    return bytes(out)


def _most(a: bytes, b: bytes) -> int:
    return max(map(abs, map(sub, a, b)), default=0)


def _beside(ours: Tile, export: Path) -> tuple[int, int]:
    """The largest difference of a colour and of alpha from an exported PNG; -1 for one of another form or size. The
    colour of a pixel that can't be seen in either doesn't count."""
    try:
        w, h, theirs = textures.png_decode(export.read_bytes())
    except (OSError, ValueError):
        return -1, -1
    if (w, h) != (ours.width, ours.height):
        return -1, -1
    if bytes(theirs) == ours.pixels:
        return 0, 0
    a, b = ours.pixels, bytes(theirs)
    hidden = [i for i, (p, q) in enumerate(zip(a[3::4], b[3::4])) if p == 0 and q == 0]
    colour = 0
    for part in range(3):
        one, other = bytearray(a[part::4]), bytearray(b[part::4])
        for i in hidden:
            one[i] = other[i] = 0
        colour = max(colour, _most(one, other))
    return colour, _most(a[3::4], b[3::4])


def check(reader: Callable[..., Level], sheet: int, level: int,
          exports: Mapping[tuple[int, int], Mapping[int, Path]]) -> tuple[list[tuple[int, ...]], Level, str]:
    """COLUMNS, sorted by place, what was read, and the straight lines in words. exports: the exported PNGs of the level
    by place and code (textures.TileSet.levels)."""
    rows: dict[tuple[int, int], list[int]] = {}
    left: dict[tuple[int, int], bytes] = {}
    right: dict[tuple[int, int], bytes] = {}
    top: dict[tuple[int, int], bytes] = {}
    bottom: dict[tuple[int, int], bytes] = {}
    across, up = _Lines(), _Lines()

    def take(_all: Level, t: Tile) -> None:
        at = t.x, t.y
        inside = colour = alpha = -1
        if t.answer == OK and t.width and t.height:
            line = t.width * 4
            alpha_of = t.pixels[3::4]
            weak = alpha_of.translate(_WEAK)
            across.add(t.x * t.width, [weak[k::t.width] for k in range(t.width)], [alpha_of[k::t.width] for k in range(
                t.width)] if 0 in alpha_of else None, t.height)
            up.add(t.y * t.height, [weak[k:k + t.width] for k in range((t.height - 1) * t.width, -1, -t.width)],
                   [alpha_of[k:k + t.width] for k in range((t.height - 1) * t.width, -1, -t.width)]
                   if 0 in alpha_of else None, t.width)
            left[at], right[at] = _column(t.pixels, t.width, 0), _column(t.pixels, t.width, t.width - 1)
            top[at], bottom[at] = t.pixels[:line], t.pixels[-line:]
            half = t.width // 2
            inside = _apart(_column(t.pixels, t.width, half - 1), _column(t.pixels, t.width, half)) if half else -1
            export = exports.get(at, {}).get(t.pieces)
            if export is not None:
                colour, alpha = _beside(t, export)
        rows[at] = [t.x, t.y, t.pieces, t.answer, t.width, t.height, -1, -1, inside, colour, alpha]

    got = reader(sheet, level, take, whole=True)
    for (x, y), row in rows.items():
        if (x, y) in right and (x + 1, y) in left:
            row[6] = _apart(right[x, y], left[x + 1, y])
        if (x, y) in top and (x, y + 1) in bottom:
            row[7] = _apart(top[x, y], bottom[x, y + 1])
    return [tuple(rows[at]) for at in sorted(rows)], got, "at columns %s and at rows %s from below" % (
        across.words(), up.words())


class _Lines:
    """Where the columns, or the rows, of a level are a little see-through along nearly their whole length."""
    MOST = 6

    def __init__(self) -> None:
        self.weak: dict[int, int] = {}
        self.seen: dict[int, int] = {}

    def add(self, first: int, weak: Sequence[bytes], alpha: Sequence[bytes] | None, length: int) -> None:
        for k, part in enumerate(weak, first):
            self.weak[k] = self.weak.get(k, 0) + part.count(1)
            self.seen[k] = self.seen.get(k, 0) + (length if alpha is None else length - alpha[k - first].count(0))

    def words(self) -> str:
        """"7218 to 7219", or "none"."""
        runs: list[list[int]] = []
        for k in sorted(self.seen):
            if self.weak[k] and self.weak[k] >= LINE * self.seen[k]:
                if runs and runs[-1][1] == k - 1:
                    runs[-1][1] = k
                else:
                    runs.append([k, k])
        said = ["%d" % a if a == b else "%d to %d" % (a, b) for a, b in runs[:self.MOST]]
        return ", ".join(said + (["%d more" % (len(runs) - self.MOST)] if len(runs) > self.MOST else [])) or "none"


def mean(rows: Sequence[Sequence[int]], column: str) -> int:
    """Of the places where it was measured, in hundredths; -1 for none."""
    at = [c for c, _ in COLUMNS].index(column)
    seen = [r[at] for r in rows if r[at] >= 0]
    return round(sum(seen) / len(seen)) if seen else -1
