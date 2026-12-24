"""The helper process that loads EldenNet's reader, `eldennet-devkit.dll`, for DataPiler (DP39, settled S101, S102, S107,
S111).

DataPiler starts this file as a second Python process, `python -I devkit_helper.py`, so that a fault in the library
ends this process and never DataPiler. It is a file of its own: it imports nothing of DataPiler's, and only DataPiler's
`devkit_text.session` speaks with it, over its standard input and output, in memory.

In: one line of JSON, {"library": full path, "executable": full path} and what to read: "language" for the text;
"maps" (map numbers, 60433900 for m60_43_39_00) and "types" (bit n for the parts of type n) for what stands in them;
"sheet", "level", "shrink" and "pieces" ("all", "none" or a number) for the pictures of a map sheet; "land", a sheet, and
"puts" (each a map's number and where its origin lies in that sheet's world, x, y and z), for how high its ground lies;
or "floor", a map's number, for the floor someone gets to on foot there.
Out: frames, each `<cI` (a kind, a length) and its bytes. `J`: JSON, one step of the reading (`_Out.step`); `T`: texts,
each `<IiI` (table, number, the text's bytes or NONE) and its UTF-8; `P`: places, each the map's number and the
library's en_dk_place as it is; `M`: the library's en_dk_mask of every place of the level, as they are; `I`: one
picture, TILE (its column, row and pieces, the library's answer, its width and height) and its pixels; `G`: the library's
en_dk_tile_ground of every tile, `H`: a sheet's heights, `W`: whose ground was read at each of them, `C`: the library's
en_dk_cell of a floor, all as they are.

It reads through the library alone, writes no file, and reports no path and no message of Python's: a fault of its own is
the name of the exception's class."""

import ctypes
import json
import os
import struct
import sys
import time

ABI = 12                                 # EN_DK_ABI of eldennet_devkit.h
OK, NOT_FOUND, TOO_LARGE = 0, 1, 6       # its answers, of which this file reads three
HEAD = struct.Struct("<cI")
RECORD = struct.Struct("<IiI")
MAP = struct.Struct("<I")
NO_MAP = 0x7FFFFFFF                      # EN_DK_NO_MAP: the script that belongs to no map, on which nobody stands
BODIES_MOST = 8192                       # numbers that the library takes at one asking: EN_DK_BODIES_MOST
TILE = struct.Struct("<6I")
NONE = 0xFFFFFFFF                        # a number without a text
BATCH = 256 * 1024
ROOM = 1024 * 1024 - TILE.size           # for one picture: a frame of devkit_text.FRAME_MAX holds it
LOOKED = 256                             # maps between two steps that say how far the reading is
PART = 512 * 1024                        # of what comes in one piece from the library: so much a frame
TILES = 41 * 41                          # of a sheet's heights
CELLS = 1024 * 1024                      # of a floor, for which there is room at the first asking
BINDERS = (0, 1)                         # the items' texts, the menus' texts
LAYERS = (2, 1, 0)                       # the newest first: it holds the older ones' tables too
# LoadLibraryEx: the library's own folder and System32, and no other place
SEARCH = 0x00000100 | 0x00000800


class _About(ctypes.Structure):
    _fields_ = [("has_version", ctypes.c_uint32), ("version", ctypes.c_uint32 * 4), ("archives", ctypes.c_uint32),
                ("usable", ctypes.c_uint32), ("oodle", ctypes.c_uint32)]


class _Count(ctypes.Structure):
    _fields_ = [("tables", ctypes.c_uint32), ("refused", ctypes.c_uint32), ("why", ctypes.c_uint32),
                ("numbers", ctypes.c_uint32), ("texts", ctypes.c_uint32)]


class _Place(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint32), ("model", ctypes.c_int32), ("entity", ctypes.c_uint32),
                ("character", ctypes.c_uint32), ("row", ctypes.c_int32), ("talk", ctypes.c_int32),
                ("position", ctypes.c_float * 3), ("turn", ctypes.c_float * 3)]


class _PlaceCount(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in (
        "version", "parts", "given", "odd", "through", "models", "characters", "models_amiss", "parts_amiss", "strange")]


class _Fight(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in ("what", "kind", "event", "entity", "number", "after")]


class _FightCount(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in (
        "version", "events", "steps", "amiss", "shared", "shared_amiss", "given", "runs", "lost", "short_of", "odd",
        "nameless", "hidden", "falls", "cut_short")] + [("header", ctypes.c_uint32 * 16)]


class _Body(ctypes.Structure):
    _fields_ = [("entity", ctypes.c_uint32), ("row", ctypes.c_int32), ("type", ctypes.c_uint32),
                ("groups", ctypes.c_uint32 * 8)]


class _BodyCount(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in ("version", "characters", "given", "grouped", "cramped")]


class _Switch(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in ("body", "event", "on", "after", "asks", "ways")] + [
        (name, ctypes.c_uint32 * 8) for name in ("flags", "set", "clear")]


class _SwitchCount(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in (
        "version", "events", "steps", "amiss", "shared", "shared_amiss", "given", "runs", "lost", "short_of", "odd",
        "cut_short", "switches", "unreached", "jumps", "lost_jumps", "passed_over")] + [("header", ctypes.c_uint32 * 16)]


class _Mask(ctypes.Structure):
    _fields_ = [("sheet", ctypes.c_uint32), ("level", ctypes.c_uint32), ("column", ctypes.c_uint32),
                ("row", ctypes.c_uint32), ("exists", ctypes.c_uint32), ("pieces", ctypes.c_uint32)]


class _MaskCount(ctypes.Structure):
    _fields_ = [("sheets", ctypes.c_uint32), ("refused", ctypes.c_uint32), ("why", ctypes.c_uint32),
                ("given", ctypes.c_uint32)]


class _Picture(ctypes.Structure):
    _fields_ = [("width", ctypes.c_uint32), ("height", ctypes.c_uint32), ("bytes", ctypes.c_uint32),
                ("seen", ctypes.c_uint32)]


class _Pieces(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in (
        "maps", "maps_refused", "pieces", "pieces_refused", "meshes_refused", "placed", "left_out", "why")]


class _Land(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in (
        "side", "bytes", "from_squares", "from_afar", "from_maps", "slabs", "slab_samples", "specks", "marks",
        "filled", "sloped", "cut_short", "area")] + [
        ("west", ctypes.c_int32), ("north", ctypes.c_int32), ("squares", _Pieces), ("afar", _Pieces)]


class _Put(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double), ("z", ctypes.c_double), ("map", ctypes.c_uint32),
                ("unused", ctypes.c_uint32)]


class _TileGround(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in ("squares", "afar", "maps", "none")]


class _Cell(ctypes.Structure):
    _fields_ = [("row", ctypes.c_int16), ("column", ctypes.c_int16), ("height", ctypes.c_float)]


class _Cave(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in (
        "cells", "seeds", "standing", "on_top", "other_way", "against_the_clock", "layers", "reached", "backdrops",
        "coarse", "widest", "narrowest_backdrop", "cut_short", "turned", "tilted")] + [
        ("pieces", _Pieces)]


_TakeMask = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p)
_TakePlace = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p)
class _Flag(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in ("flag", "event", "sets", "how", "kind", "first", "last")]


class _FlagCount(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in (
        "version", "events", "steps", "amiss", "shared", "shared_amiss", "given", "runs", "lost", "short_of", "odd",
        "cut_short", "alone", "ranges", "odd_ranges", "own")] + [("header", ctypes.c_uint32 * 16)]


_TakeFight = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p)
_TakeFlag = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p)
_TakeBody = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p)
_TakeSwitch = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p)
_Take = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int32, ctypes.c_void_p,
                         ctypes.c_uint32)


class _Out:
    def __init__(self, stream):
        self.stream = stream
        self.batch = bytearray()
        self.kind = b"T"

    def frame(self, kind: bytes, data: bytes) -> None:
        self.stream.write(HEAD.pack(kind, len(data)))
        self.stream.write(data)

    def add(self, kind: bytes, record: bytes) -> None:
        if kind != self.kind or len(self.batch) >= BATCH:
            self.rest()
            self.kind = kind
        self.batch += record

    def text(self, table: int, number: int, text: bytes | None) -> None:
        self.add(b"T", RECORD.pack(table, number, NONE if text is None else len(text)) + (text or b""))

    def rest(self) -> None:
        if self.batch:
            self.frame(self.kind, bytes(self.batch))
            self.batch.clear()

    def step(self, name: str, **more) -> None:
        self.rest()
        self.frame(b"J", json.dumps(dict(more, step=name)).encode("ascii"))
        self.stream.flush()


def _load(path: str) -> ctypes.CDLL:
    return ctypes.CDLL(path, winmode=SEARCH) if os.name == "nt" else ctypes.CDLL(path)


def _declare(lib) -> None:
    """The library's calls as eldennet_devkit.h has them. ctypes checks every argument against this."""
    lib.en_dk_abi.restype = ctypes.c_uint32
    lib.en_dk_abi.argtypes = []
    lib.en_dk_open.restype = ctypes.c_int32
    lib.en_dk_open.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(_About)]
    lib.en_dk_close.restype = None
    lib.en_dk_close.argtypes = [ctypes.c_void_p]
    lib.en_dk_text.restype = ctypes.c_int32
    lib.en_dk_text.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32, ctypes.c_uint32, _Take,
                               ctypes.c_void_p, ctypes.POINTER(_Count)]
    if int(lib.en_dk_abi()) == ABI:
        lib.en_dk_places.restype = ctypes.c_int32
        lib.en_dk_places.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, _TakePlace, ctypes.c_void_p,
                                     ctypes.POINTER(_PlaceCount)]
        lib.en_dk_masks.restype = ctypes.c_int32
        lib.en_dk_masks.argtypes = [ctypes.c_void_p, _TakeMask, ctypes.c_void_p, ctypes.POINTER(_MaskCount)]
        lib.en_dk_tile.restype = ctypes.c_int32
        lib.en_dk_tile.argtypes = [ctypes.c_void_p, *[ctypes.c_uint32] * 7, ctypes.c_void_p, ctypes.c_uint32,
                                   ctypes.POINTER(_Picture)]
        lib.en_dk_heights.restype = ctypes.c_int32
        lib.en_dk_heights.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(_Put),
                                      ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p,
                                      ctypes.POINTER(_TileGround),
                                      ctypes.POINTER(_Cave), ctypes.POINTER(_Land)]
        lib.en_dk_cave_floor.restype = ctypes.c_int32
        lib.en_dk_cave_floor.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_Cell), ctypes.c_uint32,
                                         ctypes.POINTER(_Cave)]
        lib.en_dk_fights.restype = ctypes.c_int32
        lib.en_dk_fights.argtypes = [ctypes.c_void_p, ctypes.c_uint32, _TakeFight, ctypes.c_void_p,
                                     ctypes.POINTER(_FightCount)]
        lib.en_dk_flags.restype = ctypes.c_int32
        lib.en_dk_flags.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.c_uint32,
                                    _TakeFlag, ctypes.c_void_p, ctypes.POINTER(_FlagCount)]
        lib.en_dk_bodies.restype = ctypes.c_int32
        lib.en_dk_bodies.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_int32), ctypes.c_uint32,
                                     _TakeBody, ctypes.c_void_p, ctypes.POINTER(_BodyCount)]
        lib.en_dk_switches.restype = ctypes.c_int32
        lib.en_dk_switches.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.c_uint32,
                                       _TakeSwitch, ctypes.c_void_p, ctypes.POINTER(_SwitchCount)]


def _guarded(take, raised: list[BaseException]):
    """`take` for a callback. Nothing may be raised into the library: what is raised is kept, and the reading stopped."""
    def call(*args) -> int:
        try:
            take(*args)
            return 0
        except BaseException as e:
            raised.append(e)
            return 1
    return call


def read(ask: dict, out: _Out) -> None:
    lib = _load(ask["library"])
    _declare(lib)
    abi = int(lib.en_dk_abi())
    out.step("library", abi=abi)
    if abi != ABI:
        return
    game = ctypes.c_void_p()
    about = _About()
    answer = int(lib.en_dk_open(ask["executable"].encode("utf-8"), ctypes.byref(game), ctypes.byref(about)))
    out.step("open", answer=answer, version=list(about.version) if about.has_version else None,
             archives=int(about.archives), usable=int(about.usable), oodle=int(about.oodle))
    if answer != OK:
        return
    try:
        if "maps" in ask:
            _places(lib, game, ask["maps"], int(ask["types"]), out)
        elif "characters" in ask:
            _switches(lib, game, ask["scripts"], ask["characters"], out)
        elif "flags" in ask:
            _flags(lib, game, ask["scripts"], ask["flags"], out)
        elif "scripts" in ask:
            _fights(lib, game, ask["scripts"], out)
        elif "land" in ask:
            _land(lib, game, int(ask["land"]), ask["puts"], out)
        elif "floor" in ask:
            _floor(lib, game, int(ask["floor"]), out)
        elif "sheet" in ask:
            _tiles(lib, game, int(ask["sheet"]), int(ask["level"]), int(ask["shrink"]), ask["pieces"], ask["whole"], out)
        else:
            _texts(lib, game, ask["language"].encode("ascii"), out)
    finally:
        lib.en_dk_close(game)
    out.step("done")


def _texts(lib, game, language: bytes, out: _Out) -> None:
    raised: list[BaseException] = []

    def take(_context, table, number, text, size) -> None:
        out.text(table, number, None if text is None else ctypes.string_at(text, size))

    callback = _Take(_guarded(take, raised))
    for binder in BINDERS:
        for layer in LAYERS:
            out.step("begin", binder=binder, layer=layer)
            count = _Count()
            answer = int(lib.en_dk_text(game, language, binder, layer, callback, None, ctypes.byref(count)))
            if raised:
                raise raised[0]
            out.step("end", binder=binder, layer=layer, answer=answer, tables=int(count.tables),
                     refused=int(count.refused), why=int(count.why), numbers=int(count.numbers),
                     texts=int(count.texts))
            if answer != NOT_FOUND:
                break


def _places(lib, game, maps: list[int], types: int, out: _Out) -> None:
    raised: list[BaseException] = []
    now = b""
    size = ctypes.sizeof(_Place)

    def take(_context, place) -> None:
        out.add(b"P", now + ctypes.string_at(place, size))

    callback = _TakePlace(_guarded(take, raised))
    for i, number in enumerate(maps):
        now = MAP.pack(number)
        count = _PlaceCount()
        answer = int(lib.en_dk_places(game, number, types, callback, None, ctypes.byref(count)))
        if raised:
            raise raised[0]
        if answer != NOT_FOUND:              # most of the numbers asked for are no map's
            out.step("map", map=number, answer=answer,
                     **{name: int(getattr(count, name)) for name, _ in _PlaceCount._fields_})
        if (i + 1) % LOOKED == 0:
            out.step("looked", maps=i + 1)


def _fights(lib, game, maps: list[int], out: _Out) -> None:
    _scripts(maps, b"F", _Fight, _TakeFight, _FightCount, lambda number, callback, count: lib.en_dk_fights(
        game, number, callback, None, count), out)


def _flags(lib, game, maps: list[int], wanted: list[int], out: _Out) -> None:
    numbers = (ctypes.c_uint32 * len(wanted))(*wanted)
    _scripts(maps, b"G", _Flag, _TakeFlag, _FlagCount, lambda number, callback, count: lib.en_dk_flags(
        game, number, numbers, len(wanted), callback, None, count), out)


def _switches(lib, game, maps: list[int], rows: list[int], out: _Out) -> None:
    """The bodies of these rows on every map, and then each script's steps that switch one of them, or a group that one of
    them belongs to, on or off."""
    raised: list[BaseException] = []
    named: set[int] = set()
    now = b""
    size = ctypes.sizeof(_Body)

    def take(_context, given) -> None:
        data = ctypes.string_at(given, size)
        body = _Body.from_buffer_copy(data)
        named.update((body.entity, *body.groups))
        out.add(b"B", now + data)

    callback = _TakeBody(_guarded(take, raised))
    wanted = (ctypes.c_int32 * len(rows))(*rows)
    stand = [n for n in maps if n != NO_MAP]
    for i, number in enumerate(stand):
        now = MAP.pack(number)
        count = _BodyCount()
        answer = int(lib.en_dk_bodies(game, number, wanted, len(rows), callback, None, ctypes.byref(count)))
        if raised:
            raise raised[0]
        if answer != NOT_FOUND:
            out.step("bodies", map=number, answer=answer,
                     **{name: int(getattr(count, name)) for name, _ in _BodyCount._fields_})
        if (i + 1) % LOOKED == 0:
            out.step("looked", maps=i + 1)
    named.discard(0)
    out.step("named", numbers=len(named))
    if not named or len(named) > BODIES_MOST:
        return
    numbers = (ctypes.c_uint32 * len(named))(*sorted(named))
    _scripts(maps, b"S", _Switch, _TakeSwitch, _SwitchCount, lambda number, callback, count: lib.en_dk_switches(
        game, number, numbers, len(numbers), callback, None, count), out)


def _scripts(maps: list[int], letter: bytes, record, taker, counts, call, out: _Out) -> None:
    """call(a map's number, the callback, the counts) for each map: every record it gives goes out with the map's number
    before it, and a step with the counts for every script there is."""
    raised: list[BaseException] = []
    now = b""
    size = ctypes.sizeof(record)

    def take(_context, given) -> None:
        out.add(letter, now + ctypes.string_at(given, size))

    callback = taker(_guarded(take, raised))
    for i, number in enumerate(maps):
        now = MAP.pack(number)
        count = counts()
        answer = int(call(number, callback, ctypes.byref(count)))
        if raised:
            raise raised[0]
        if answer != NOT_FOUND:
            out.step("script", map=number, answer=answer, header=list(count.header),
                     **{name: int(getattr(count, name)) for name, _ in counts._fields_ if name != "header"})
        if (i + 1) % LOOKED == 0:
            out.step("looked", maps=i + 1)


def _tiles(lib, game, sheet: int, level: int, shrink: int, pieces: "str | int", whole: bool, out: _Out) -> None:
    """`whole`: each tile as the game has it, and not the map alone."""
    raised: list[BaseException] = []
    size = ctypes.sizeof(_Mask)
    there: list[tuple[int, int, int]] = []

    def take(_context, mask) -> None:
        data = ctypes.string_at(mask, size)
        m = _Mask.from_buffer_copy(data)
        if (m.sheet, m.level) == (sheet, level):
            out.add(b"M", data)
            if m.exists:
                there.append((m.column, m.row, m.pieces))

    count = _MaskCount()
    answer = int(lib.en_dk_masks(game, _TakeMask(_guarded(take, raised)), None, ctypes.byref(count)))
    if raised:
        raise raised[0]
    out.step("masks", answer=answer, sheets=int(count.sheets), refused=int(count.refused), why=int(count.why),
             given=int(count.given))
    if answer != OK:
        return
    pixels = ctypes.create_string_buffer(ROOM)
    picture = _Picture()

    def ask(column: int, row: int, which: int) -> int:
        return int(lib.en_dk_tile(game, sheet, level, column, row, which, 1 if whole else 0, shrink, pixels, ROOM,
                                  ctypes.byref(picture)))

    for column, row, mask in there:
        # a number asks for the one variant where the game has it, and for the bare tile elsewhere
        which = mask if pieces == "all" else 0 if pieces == "none" else int(pieces)
        answer = ask(column, row, which)
        if answer == NOT_FOUND and which and pieces != "all":
            which = 0
            answer = ask(column, row, which)
        data = ctypes.string_at(pixels, picture.bytes) if answer == OK else b""
        out.frame(b"I", TILE.pack(column, row, which, answer, picture.width, picture.height) + data)


def _memory() -> int:
    """The most this process has held in memory, in MB; 0 when it can't be told."""
    try:
        if os.name != "nt":
            import resource
            return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
        counts = (ctypes.c_size_t * 9)()     # PROCESS_MEMORY_COUNTERS: two DWORDs in the first, then the peak
        counts[0] = ctypes.sizeof(counts)
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.K32GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32]
        if not kernel.K32GetProcessMemoryInfo(kernel.GetCurrentProcess(), counts, ctypes.sizeof(counts)):
            return 0
        return int(counts[1]) // (1024 * 1024)
    except (AttributeError, ImportError, OSError):
        return 0


def _counts(struct_) -> dict[str, int]:
    return {name: int(getattr(struct_, name)) for name, type_ in struct_._fields_ if not issubclass(type_, _Pieces)}


def _frames(out: _Out, kind: bytes, data) -> None:
    """All of a ctypes buffer, in frames."""
    whole = memoryview(data).cast("B")
    for at in range(0, len(whole), PART):
        out.frame(kind, bytes(whole[at:at + PART]))


def _land(lib, game, sheet: int, puts: list, out: _Out) -> None:
    land = _Land()
    maps = (_Put * max(1, len(puts)))(*(_Put(x, y, z, number, 0) for number, x, y, z in puts))
    floors = (_Cave * max(1, len(puts)))()
    lib.en_dk_heights(game, sheet, 0, maps, len(puts), None, 0, None, None, None, ctypes.byref(land))   # how large it is
    samples, whose = (ctypes.c_int16 * (land.bytes // 2))(), (ctypes.c_uint8 * (land.bytes // 2))()
    tiles = (_TileGround * TILES)()
    began = time.monotonic()
    answer = int(lib.en_dk_heights(game, sheet, 0, maps, len(puts), samples, land.bytes, whose, tiles, floors,
                                   ctypes.byref(land)))
    out.step("land", answer=answer, took=round(1000 * (time.monotonic() - began)), memory=_memory(),
             counts=_counts(land), squares=list(_counts(land.squares).values()), afar=list(_counts(land.afar).values()),
             floors=[[_counts(f), list(_counts(f.pieces).values())] for f in floors[:len(puts)]])
    if answer == OK:
        _frames(out, b"G", tiles)
        _frames(out, b"H", samples)
        _frames(out, b"W", whose)


def _floor(lib, game, number: int, out: _Out) -> None:
    cave = _Cave()
    room = CELLS
    began = time.monotonic()
    while True:
        cells = (_Cell * room)()
        answer = int(lib.en_dk_cave_floor(game, number, cells, room, ctypes.byref(cave)))
        if answer != TOO_LARGE or cave.cells <= room:
            break
        room = cave.cells
    out.step("floor", answer=answer, took=round(1000 * (time.monotonic() - began)), memory=_memory(),
             counts=_counts(cave), pieces=list(_counts(cave.pieces).values()))
    if answer == OK and cave.cells:
        _frames(out, b"C", (_Cell * cave.cells).from_buffer(cells))


def main() -> int:
    out = _Out(open(sys.stdout.fileno(), "wb", closefd=False))
    try:
        read(json.loads(sys.stdin.buffer.readline()), out)
        return 0
    except BaseException as e:
        try:
            out.batch.clear()
            out.step("fault", what=type(e).__name__)
        except OSError:
            pass                         # nobody listens any more
        return 1


if __name__ == "__main__":
    sys.exit(main())
