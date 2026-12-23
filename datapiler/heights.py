"""The lie of the land, read from the game through EldenNet's devkit (design 0003 §3; DP39, settled S111).

EldenNet's map in relief needs to know how high the ground lies. Its reader works that out from the models the open
world is made of: a sample every 4 metres, from the 1 km squares' own models, and where those have nothing from the
coarse models that the game shows from afar. For a map under the ground it finds the floor: of every 2 m cell the
topmost one that can be reached on foot from where the map's characters stand (EldenNet's WHY§94). Such floors can be
put on a sheet where the game's own conversion has them (conversion.py): caves under the map of the underground, which
has no ground but theirs, and castles on the open world, whose squares have a hole there.

`read_land` and `read_floor` read, `land_picture` and `floor_picture` draw, and `people` compares the ground with where
the game puts its characters, which is a check that owes nothing to how the ground was read. The pictures are the
game's: they stay in the workspace on the PC. The counts go into the log."""

from __future__ import annotations

import math
import struct
import sys
import threading
from array import array
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Mapping, Sequence

from . import conversion, devkit_text, textures
from .devkit import DevkitError
from .devkit_text import NOT_FOUND, OK, _Wrong
from .logbook import own

SHEETS: Mapping[int, int] = {0: 60, 1: 60, 10: 61}       # the map's, and the open world that each is drawn over
UNDER = 1                                # the underground's sheet: no ground of its own
MAPS_MAX = 64                            # put on one sheet
SIDE, TILES, STEP = 2_625, 41, 4         # samples and tiles of a sheet, each way; metres from one sample to the next
NO_GROUND = -32_767
TIMEOUT = 900.0                          # seconds
BYTES_MAX = 256 * 1024 * 1024            # what one reading may hand over
ON = 2.0                                 # metres between a character and the ground it stands on
LAND_SHRINK = 8                          # one pixel of the picture is 8 m, as level 0's tiles made so much smaller are
CELL = 2                                 # metres of a floor's cell
_TILE = struct.Struct("<4I")
_CELL = struct.Struct("<hhf")


@dataclass(frozen=True)
class Pieces:
    """What came of the models: eldennet_devkit.h's en_dk_pieces."""
    maps: int
    maps_refused: int
    pieces: int
    pieces_refused: int
    meshes_refused: int
    placed: int
    left_out: int
    why: int

    def told(self) -> str:
        said = "%d placement files read and %d not, %d models read and %d not, %d put in their places" % (
            self.maps, self.maps_refused, self.pieces, self.pieces_refused, self.placed - self.left_out)
        if self.left_out:
            said += ", %d turned ones or without a place left out" % self.left_out
        if self.meshes_refused:
            said += ", %d parts of models not read" % self.meshes_refused
        why = "a file the map names isn't there" if self.why == NOT_FOUND else devkit_text.words(self.why)
        return said + (" (first reason: %s)" % why if self.why else "")


@dataclass
class _Read:
    version: tuple[int, ...] | None = None
    archives: int = 0
    usable: int = 0
    took: int = 0                        # milliseconds in the reader
    memory: int = 0                      # the most the helper process held, in MB; 0 when it can't tell
    counts: dict[str, int] = field(default_factory=dict)


@dataclass
class Land(_Read):
    samples: array = field(default_factory=lambda: array("h"))       # decimetres, from the north and from the west
    tiles: list[tuple[int, int, int, int]] = field(default_factory=list)  # samples from the squares, afar, maps, none
    squares: Pieces | None = None
    afar: Pieces | None = None
    puts: tuple[conversion.Put, ...] = ()
    floors: list["Floor"] = field(default_factory=list)              # what came of each of them, without its cells

    @property
    def corner(self) -> tuple[int, int]:
        """The world's metres at the sheet's west edge and at its north one."""
        return self.counts["west"], self.counts["north"]


@dataclass
class Floor(_Read):
    cells: list[tuple[int, int, float]] = field(default_factory=list)       # row (northward), column (eastward), metres
    pieces: Pieces | None = None


def read_land(library: devkit_text.Library, executable: Path, sheet: int, puts: Sequence[conversion.Put] = (), *,
              cancel: threading.Event, timeout: float = TIMEOUT,
              launch: Callable[[], Sequence[str]] = devkit_text.command) -> Land:
    """A sheet's ground at level 0, with these maps put on it. Raises as devkit_text.session does, and DevkitError when
    there is none."""
    ask = {"land": sheet, "puts": [[p.map, p.x, p.y, p.z] for p in puts]}
    return devkit_text.session(library, executable, ask, lambda stream: _land(stream, puts), cancel=cancel,
                               timeout=timeout, launch=launch)


def read_floor(library: devkit_text.Library, executable: Path, number: int, *, cancel: threading.Event,
               timeout: float = TIMEOUT, launch: Callable[[], Sequence[str]] = devkit_text.command) -> Floor:
    """The floor of the map with that number (12010000 for m12_01_00_00). Raises as read_land does."""
    return devkit_text.session(library, executable, {"floor": number}, _floor, cancel=cancel, timeout=timeout,
                               launch=launch)


def _begun(out: _Read, step: Mapping, name: str, missing: str) -> bool:
    """Takes the steps both readings have; True for the one that carries the counts. missing: what it means when there
    is no such file."""
    if step["step"] == "open":
        out.version = devkit_text.version_of(step)
        out.archives, out.usable = int(step["archives"]), int(step["usable"])
        return False
    if step["step"] != name or out.counts:
        raise _Wrong
    if step["answer"] != OK:
        raise DevkitError(own(missing) if step["answer"] == NOT_FOUND else devkit_text.words(int(step["answer"])))
    out.took, out.memory = int(step["took"]), int(step["memory"])
    out.counts = {k: int(v) for k, v in step["counts"].items()}
    return True


def _land(stream, puts: Sequence[conversion.Put] = ()) -> Land:
    out = Land(puts=tuple(puts))
    held = bytearray()
    for kind, data in devkit_text.steps(stream, (b"G", b"H"), BYTES_MAX):
        if kind == b"J":
            if _begun(out, data, "land", "the game has no ground for that sheet: the expansion's needs the expansion"):
                out.squares, out.afar = Pieces(*data["squares"]), Pieces(*data["afar"])
                out.floors = [Floor(counts={k: int(v) for k, v in counts.items()}, pieces=Pieces(*pieces))
                              for counts, pieces in data["floors"]]
                if len(out.floors) != len(out.puts):
                    raise _Wrong
        elif kind == b"G":
            if not out.counts or out.tiles or len(data) != TILES * TILES * _TILE.size:
                raise _Wrong
            out.tiles = list(_TILE.iter_unpack(data))
        else:
            held += data
    if len(held) != SIDE * SIDE * 2 or not out.tiles or out.counts.get("side") != SIDE:
        raise _Wrong
    out.samples.frombytes(bytes(held))
    if sys.byteorder != "little":
        out.samples.byteswap()
    return out


def _floor(stream) -> Floor:
    out = Floor()
    for kind, data in devkit_text.steps(stream, (b"C",), BYTES_MAX):
        if kind == b"J":
            if _begun(out, data, "floor", "the game has no map of that number"):
                out.pieces = Pieces(*data["pieces"])
        else:
            if not out.counts or len(data) % _CELL.size:
                raise _Wrong
            out.cells.extend(_CELL.iter_unpack(data))
    if out.pieces is None or len(out.cells) != out.counts.get("cells"):
        raise _Wrong
    if not all(math.isfinite(h) for _, _, h in out.cells):
        raise _Wrong
    return out


# ------------------------------------------------------------------------------------------------ the checks

def by_tile(land: Land) -> dict[str, int]:
    """How many tiles have ground of the squares alone, of both, of the far view alone, and none; and apart from that how
    many have some of the maps put there."""
    out = {"squares": 0, "both": 0, "afar": 0, "none": 0, "maps": 0}
    for near, far, maps, _ in land.tiles:
        if near or far or not maps:
            out["both" if near and far else "squares" if near else "afar" if far else "none"] += 1
        out["maps"] += 1 if maps else 0
    return out


def world(number: int, x: float, z: float) -> tuple[float, float] | None:
    """Where a place in one of the open world's maps lies in the whole world, in metres; None for a map that shows its
    square in another state (its last number is 10 or more). A square of size k is 256 m times 2 to the k across, and
    its own middle is that of its first 256 m square's, moved on by half of what it has more."""
    size, state = number % 10, number // 10 % 10
    if state or size > 2:
        return None
    side = 256 << size
    return (number // 10_000 % 100 * side + (side - 256) / 2 + x, number // 100 % 100 * side + (side - 256) / 2 + z)


def ground(land: Land, x: float, z: float) -> float | None:
    """The ground's height in metres at a place of the world, between its four samples; None where one has no ground."""
    west, north = land.corner
    column, row = (x - west) / STEP, (north - z) / STEP
    c, r = math.floor(column), math.floor(row)
    if not (0 <= c < SIDE - 1 and 0 <= r < SIDE - 1):
        return None
    at = r * SIDE + c
    four = land.samples[at], land.samples[at + 1], land.samples[at + SIDE], land.samples[at + SIDE + 1]
    if NO_GROUND in four:
        return None
    e, s = column - c, row - r
    return ((four[0] * (1 - e) + four[1] * e) * (1 - s) + (four[2] * (1 - e) + four[3] * e) * s) / 10


def people(land: Land, places: Iterable[Sequence]) -> dict[str, dict[str, int]]:
    """The characters of the sheet's open world, and those of the maps put on it, against its ground: how many stand on
    it (within ON metres), above it, below it, and where there is none; apart for the tiles whose ground is all the
    squares' own, the open world's others, and the maps'. A sheet with no ground of its own has the maps' alone.
    places: rows of places.Index, whose map stands first, aside sixth and x, y and z last."""
    out = {k: {"on": 0, "above": 0, "below": 0, "none": 0} for k in ("squares", "others", "maps")}
    west, north = land.corner
    puts = {p.map: p for p in land.puts}
    for row in places:
        number, aside, (x, y, z) = row[0], row[5], row[-3:]
        put = puts.get(number)
        if aside:
            continue
        if put is not None:
            at, y = (x + put.x, z + put.z), y + put.y
        elif number // 1_000_000 != land.counts["area"] or not land.squares.maps:
            continue
        else:
            at = world(number, x, z)
            if at is None:
                continue
        c, r = math.floor((at[0] - west) / (64 * STEP)), math.floor((north - at[1]) / (64 * STEP))
        tile = land.tiles[r * TILES + c] if 0 <= c < TILES and 0 <= r < TILES else (0, 0, 0, 0)
        to = out["maps" if put is not None else "squares" if tile[0] and not tile[1] and not tile[2] else "others"]
        height = ground(land, *at)
        off = 0.0 if height is None else y - height
        to["none" if height is None else "on" if abs(off) <= ON else "above" if off > 0 else "below"] += 1
    return out


# ------------------------------------------------------------------------------------------------ the pictures

_STOPS = ((38, 70, 128), (58, 128, 134), (122, 166, 96), (214, 192, 118), (158, 108, 72), (246, 246, 246))
_SHADES, _HEIGHTS = 32, 96
_FLAT = math.sqrt(0.5)                   # how much light level ground gets, the light 45 degrees above the north-west
_OWN, _MIXED, _FAR, _MAPS = (226, 200, 150), (180, 160, 210), (110, 160, 225), (228, 130, 120)   # whose ground it is
_NOTHING = b"\0\0\0\xff"
GAP = 8                                  # pixels between two pictures


def _light(east: float, south: float) -> float:
    """How much light a slope gets (rises in metres for a metre eastward and southward); 1 for level ground."""
    return max(0.0, (east + south + math.sqrt(2)) / 2 / math.sqrt(1 + east * east + south * south) / _FLAT)


def _tone(colour: Sequence[float], light: float) -> bytes:
    k = 0.25 + 0.75 * light
    return bytes([min(255, int(c * k)) for c in colour]) + b"\xff"


def _ramp() -> list[list[bytes]]:
    """A colour for each height and each light."""
    out = []
    for h in range(_HEIGHTS):
        at = h / (_HEIGHTS - 1) * (len(_STOPS) - 1)
        k = min(int(at), len(_STOPS) - 2)
        colour = [a + (b - a) * (at - k) for a, b in zip(_STOPS[k], _STOPS[k + 1])]
        out.append([_tone(colour, s / (_SHADES - 1) * math.sqrt(2)) for s in range(_SHADES)])
    return out


def _span(values: Sequence[float]) -> tuple[float, float]:
    """From where to where the colours go: all but the lowest and the highest fiftieth."""
    some = sorted(values[::max(1, len(values) // 20_000)])
    if not some:
        return 0.0, 1.0
    low, high = some[len(some) // 50], some[-1 - len(some) // 50]
    return low, max(high, low + 1)


def in_frame(n: Mapping[str, int]) -> tuple[int, int]:
    """Where the picture that maptiles.overview made of level 0 lies in the sheet's whole frame, from the frame's top
    left, by the overview's own numbers. Its grid goes no further than the last tile there is: columns count from the
    frame's west edge and rows from its south edge, so what a grid lacks is missing on the right and at the top."""
    side = (SIDE - 1) * STEP // LAND_SHRINK
    columns, rows, size = n["columns"], n["rows"], side // TILES
    whole = n["of_width"], n["of_height"]
    if not (0 < columns <= TILES and 0 < rows <= TILES and whole == (columns * size, rows * size)):
        raise DevkitError("the map's picture and its ground are not of one size")
    return n["left"], n["top"] + (TILES - rows) * size


def land_picture(land: Land, over: bytes, left: int, top: int) -> tuple[bytes, int, int]:
    """Three pictures side by side, 8 metres a pixel, and their width and height: the game's own map (`over`, a PNG
    whose top left corner lies at `left`, `top` in the sheet's frame) in the light that the ground gets; the ground by
    its height, from blue to white; and the ground by where it comes from, sand for the squares' own models, blue for
    the far view's, violet for tiles that have both and red for those with a map put there. Pink on the map is where no ground was read, dim grey is ground
    that lies outside the map, and black is neither."""
    side = (SIDE - 1) * STEP // LAND_SHRINK
    every = LAND_SHRINK // STEP
    ow, oh, picture = textures.png_decode(over)
    if left < 0 or top < 0 or left + ow > side or top + oh > side:
        raise DevkitError("the map's picture and its ground are not of one size")
    known = [h for h in land.samples[::7] if h != NO_GROUND]
    low, high = _span(known)
    ramp = _ramp()
    levels = [[_tone(colour, s / (_SHADES - 1) * math.sqrt(2)) for s in range(_SHADES)]
              for colour in (_OWN, _MIXED, _FAR, _MAPS)]
    dim = [_tone((92, 92, 92), s / (_SHADES - 1) * math.sqrt(2)) for s in range(_SHADES)]
    gain = [0.25 + 0.75 * s / (_SHADES - 1) * math.sqrt(2) for s in range(_SHADES)]
    lit = [bytes(min(255, int(c * g)) for c in range(256)) for g in gain]
    per, scale = 64 // every, (_HEIGHTS - 1) / (high - low)
    slope = 1 / (2 * 10 * LAND_SHRINK)    # of two rises in decimetres, over one pixel
    shade_of: dict[tuple[int, int], int] = {}
    gap = _NOTHING * GAP
    out = bytearray()
    for y in range(side):
        a = land.samples[y * every * SIDE:(y * every + 1) * SIDE:every]
        b = land.samples[(y + 1) * every * SIDE:((y + 1) * every + 1) * SIDE:every]
        row = y - top
        ours = bytes(picture[row * ow * 4:(row + 1) * ow * 4]) if 0 <= row < oh else b""
        by_map, by_height, by_source = [], [], []
        for x in range(side):
            p, q, r, s = a[x], a[x + 1], b[x], b[x + 1]
            i = (x - left) * 4
            seen = bool(ours) and 0 <= i < len(ours) and ours[i + 3] > 127
            if p == NO_GROUND or q == NO_GROUND or r == NO_GROUND or s == NO_GROUND:
                by_height.append(_NOTHING)
                by_source.append(_NOTHING)
                by_map.append(bytes((ours[i] + 255 >> 1, ours[i + 1] >> 1, ours[i + 2] + 200 >> 1, 255)) if seen
                              else _NOTHING)
                continue
            east, south = q + s - p - r, r + s - p - q
            k = shade_of.get((east, south))
            if k is None:
                k = min(_SHADES - 1, int(_light(east * slope, south * slope) / math.sqrt(2) * (_SHADES - 1) + 0.5))
                if len(shade_of) < 1_000_000:
                    shade_of[east, south] = k
            h = int((p + q + r + s - 4 * low) * scale / 4)
            by_height.append(ramp[0 if h < 0 else _HEIGHTS - 1 if h >= _HEIGHTS else h][k])
            near, far, maps, _ = land.tiles[y // per * TILES + x // per]
            by_source.append(levels[3 if maps else 0 if not far else 1 if near else 2][k])
            by_map.append(bytes((lit[k][ours[i]], lit[k][ours[i + 1]], lit[k][ours[i + 2]], 255)) if seen else dim[k])
        out += b"".join(by_map) + gap + b"".join(by_height) + gap + b"".join(by_source)
    width = 3 * side + 2 * GAP
    return textures.png_encode(width, side, out), width, side


def floor_picture(floor: Floor) -> tuple[bytes, int, int]:
    """A map's floor seen from above, north up, by its height from blue to white; its width and height in pixels."""
    if not floor.cells:
        raise DevkitError("no floor of that map can be reached on foot from where its characters stand")
    at = {(row, column): height for row, column, height in floor.cells}
    rows, columns = [r for r, _ in at], [c for _, c in at]
    south, north, west, east = min(rows), max(rows), min(columns), max(columns)
    wide, tall = east - west + 3, north - south + 3
    if max(wide, tall) > textures.MAX_SIDE:
        raise DevkitError("that map's floor is too large for one picture")
    zoom = max(1, min(6, 1_600 // max(wide, tall)))
    low, high = _span([h for _, _, h in floor.cells])
    ramp, scale = _ramp(), (_HEIGHTS - 1) / (high - low)
    out = bytearray()
    for row in range(north + 1, south - 2, -1):
        line = []
        for column in range(west - 1, east + 2):
            h = at.get((row, column))
            if h is None:
                line.append(_NOTHING * zoom)
                continue
            rises = []
            for back, on in (((row, column - 1), (row, column + 1)), ((row + 1, column), (row - 1, column))):
                a, b = at.get(back), at.get(on)
                rises.append((h if b is None else b) - (h if a is None else a))
            k = min(_SHADES - 1, int(_light(rises[0] / (2 * CELL), rises[1] / (2 * CELL)) / math.sqrt(2)
                                     * (_SHADES - 1) + 0.5))
            line.append(ramp[min(_HEIGHTS - 1, max(0, int((h - low) * scale)))][k] * zoom)
        out += b"".join(line) * zoom
    return textures.png_encode(wide * zoom, tall * zoom, out), wide * zoom, tall * zoom


def widths(floor: Floor) -> str:
    """How wide the models are that made a floor, and those too wide to be one, in words."""
    c = floor.counts
    said = "%d backdrops and %d models for afar left out; the widest taken is %d m across" % (
        c["backdrops"], c["coarse"], c["widest"])
    # Not "narrowest": the game has a name inside that word, so the exported log would leave the whole line out (S49).
    return own(said + (", the smallest backdrop %d m" % c["narrowest_backdrop"] if c["backdrops"] else ""))


def turns(floor: Floor) -> str:
    """Which way round the map's turned models go, as its characters say; "" when it has none."""
    c = floor.counts
    if not c["turned"] and not c["tilted"]:
        return ""
    a, b = c["turned_with"], c["turned_against"]
    return own("%d turned ones: %d characters stand on a floor of theirs when turned with the clock, %d when turned "
               "against the clock; %s; %d turned in another way left out" % (
                   c["turned"], a, b, "left out, as neither has more" if a == b
                   else "put as turned %s the clock" % ("with" if a > b else "against"), c["tilted"]))


def seen_by(floor: Floor) -> str:
    """What the characters say of the floor, in words."""
    c = floor.counts
    return own("%d characters: %d stand on a floor, %d of them on the one shown and %d under it; %d have a surface of "
               "the other way under them; a floor's corners go %s the clock" % (
                   c["seeds"], c["standing"], c["on_top"], c["standing"] - c["on_top"], c["other_way"],
                   "against" if c["against_the_clock"] else "with"))
