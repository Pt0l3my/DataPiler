"""The helper process that loads EldenNet's reader, `eldennet-devkit.dll`, for DataPiler (DP39, settled S101, S102).

DataPiler starts this file as a second Python process, `python -I devkit_helper.py`, so that a fault in the library
ends this process and never DataPiler. It is a file of its own: it imports nothing of DataPiler's, and only DataPiler's
`devkit_text.session` speaks with it, over its standard input and output, in memory.

In: one line of JSON, {"library": full path, "executable": full path} and what to read: "language" for the text, or
"maps" (map numbers, 60433900 for m60_43_39_00) and "types" (bit n for the parts of type n) for what stands in them.
Out: frames, each `<cI` (a kind, a length) and its bytes. `J`: JSON, one step of the reading (`_Out.step`); `T`: texts,
each `<IiI` (table, number, the text's bytes or NONE) and its UTF-8; `P`: places, each the map's number and the
library's en_dk_place as it is.

It reads through the library alone, writes no file, and reports no path and no message of Python's: a fault of its own is
the name of the exception's class."""

import ctypes
import json
import os
import struct
import sys

ABI = 2                                  # EN_DK_ABI of eldennet_devkit.h
OK, NOT_FOUND = 0, 1                     # its answers, of which this file reads two
HEAD = struct.Struct("<cI")
RECORD = struct.Struct("<IiI")
MAP = struct.Struct("<I")
NONE = 0xFFFFFFFF                        # a number without a text
BATCH = 256 * 1024
LOOKED = 256                             # maps between two steps that say how far the reading is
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
    _fields_ = [("version", ctypes.c_uint32), ("parts", ctypes.c_uint32), ("given", ctypes.c_uint32),
                ("odd", ctypes.c_uint32)]


_TakePlace = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p)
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
    lib = ctypes.CDLL(path, winmode=SEARCH) if os.name == "nt" else ctypes.CDLL(path)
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
    return lib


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
            out.step("map", map=number, answer=answer, version=int(count.version), parts=int(count.parts),
                     given=int(count.given), odd=int(count.odd))
        if (i + 1) % LOOKED == 0:
            out.step("looked", maps=i + 1)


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
