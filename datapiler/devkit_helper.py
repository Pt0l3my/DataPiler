"""The helper process that loads EldenNet's reader, `eldennet-devkit.dll`, for DataPiler (DP39, settled S101, S102, S107,
S111).

DataPiler starts this file as a second Python process, `python -I devkit_helper.py`, so that a fault in the library
ends this process and never DataPiler. It is a file of its own: it imports nothing of DataPiler's, and only DataPiler's
`devkit_text.session` speaks with it, over its standard input and output, in memory.

In: one line of JSON, {"library": full path, "executable": full path} and what to read: "language" for the text;
"maps" (map numbers, 60433900 for m60_43_39_00) and "types" (bit n for the parts of type n) for what stands in them;
"sheet", "level", "shrink" and "pieces" ("all", "none" or a number) for the pictures of a map sheet; "land", a sheet, and
"puts" (each a map's number and where its origin lies in that sheet's world, x, y and z), for how high its ground lies;
"floor", a map's number, for the floor someone gets to on foot there; or "images", kinds of images, and "packs", how many
packs of a kind may be opened, for how many images have which form; or "count", "talks", "voices", "models" or "colours", with
"candidates" (the numbers that a map with talk scripts can have), "lines" (the talk sheet's rows, each with two voices),
"people" (each a person's number and a talk's) and "answers" (tables of the texts that an answer has), or with "most", how
many characters' models may be opened (DP57 to DP59); or "bodies" and "movements", numbers of characters' models and of movements, for
which of these the bodies have, or "bodies" and "turnings", the same, for which of a body's movements turn it on the spot (DP67), and
"movements" with "scripts" and "characters" for where the scripts have one of these play (DP66). "workers": how many threads may read maps,
scripts and pictures at a time (DP51); what goes out is the same, and in the same order, with one thread or with many.
Out: frames, each `<cI` (a kind, a length) and its bytes. `J`: JSON, one step of the reading (`_Out.step`); `T`: texts,
each `<IiI` (table, number, the text's bytes or NONE) and its UTF-8; `P`: places, each the map's number and the
library's en_dk_place as it is; `M`: the library's en_dk_mask of every place of the level, as they are; `I`: one
picture, TILE (its column, row and pieces, the library's answer, its width and height) and its pixels; `G`: the library's
en_dk_tile_ground of every tile, `H`: a sheet's heights, `W`: whose ground was read at each of them, `C`: the library's
en_dk_cell of a floor, `N`: its en_dk_form of a kind of images, `A`: its en_dk_tally of a count, `Y`: a map's number and
its en_dk_play of a script, `V`: a body's number and its en_dk_movement, all as they are.

It reads through the library alone, writes no file, and reports no path and no message of Python's: a fault of its own is
the name of the exception's class."""

import collections
import ctypes
import json
import os
import queue
import struct
import sys
import time
from concurrent.futures import ThreadPoolExecutor

ABI = 28                                 # EN_DK_ABI of eldennet_devkit.h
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
WORKERS_MOST = 256
PLACEMENTS, SCRIPTS, TALKS = 0, 1, 2     # what en_dk_there looks for
MAPS_AT_ONCE = 32                        # maps' numbers that a thread takes at a time; most of them are no map's
TILES_AT_ONCE = 4
RECORDS = 512                            # of one map, for which there is room at the first asking
AHEAD = 4                                # so many takings for each thread may wait for those before them to go out
# LoadLibraryEx: the library's own folder and System32, and no other place
SEARCH = 0x00000100 | 0x00000800


class _About(ctypes.Structure):
    _fields_ = [("has_version", ctypes.c_uint32), ("version", ctypes.c_uint32 * 4), ("archives", ctypes.c_uint32),
                ("usable", ctypes.c_uint32), ("oodle", ctypes.c_uint32)]


class _Room(ctypes.Structure):
    _fields_ = [("at", ctypes.c_void_p), ("bytes", ctypes.c_uint64), ("used", ctypes.c_uint64),
                ("record", ctypes.c_uint32), ("zero", ctypes.c_uint32)]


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


class _Play(ctypes.Structure):
    _fields_ = [*((name, ctypes.c_uint32) for name in ("body", "event", "bank", "kind")), ("movement", ctypes.c_int32),
                ("target", ctypes.c_uint32)]


class _PlayCount(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in (
        "version", "events", "steps", "amiss", "shared", "shared_amiss", "given", "runs", "lost", "short_of", "odd",
        "cut_short", "played", "turned", "named")] + [("header", ctypes.c_uint32 * 16)]


class _Movement(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in ("number", "file", "entry", "lasts", "by")]


class _MovementCount(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in (
        "binders", "split", "by_set", "unread", "why", "files", "agree", "tables", "tables_amiss", "entries", "looked",
        "silent")]


class _Turning(ctypes.Structure):
    _fields_ = [("number", ctypes.c_uint32), ("named", ctypes.c_uint32), ("says", ctypes.c_uint32), ("turns", ctypes.c_int32),
                ("moves", ctypes.c_uint32), ("lasts", ctypes.c_uint32)]


class _TurningCount(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint32) for n in ("binders", "unread", "why", "files", "other", "still", "unclear", "read", "again", "agree",
                                               "turned")] + [("to_one", ctypes.c_uint32 * 4), ("to_other", ctypes.c_uint32 * 4)]


class _Talk(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in ("talk", "step", "flag", "on", "ways", "asks", "ask", "set", "clear")]


class _Set(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in (
        "step", "flag", "event", "on", "how", "after", "ways", "asks", "ask", "set", "clear")]


class _TalkFlag(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in ("talk", "turn", "flag", "does")]


class _TalkCount(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in (
        "files", "talks", "unread", "why", "amiss", "given", "begun", "states", "unreached", "calls", "lost", "words", "odd",
        "sets", "unsettled", "elsewhere", "cut_short")] + [
        ("takers", ctypes.c_uint32 * 24), ("odd_at", ctypes.c_uint32 * 16), ("head", ctypes.c_uint32 * 27),
        ("differs", ctypes.c_uint32 * 10), ("came_to", ctypes.c_uint32 * 6)]


class _Mask(ctypes.Structure):
    _fields_ = [("sheet", ctypes.c_uint32), ("level", ctypes.c_uint32), ("column", ctypes.c_uint32),
                ("row", ctypes.c_uint32), ("exists", ctypes.c_uint32), ("pieces", ctypes.c_uint32)]


class _MaskCount(ctypes.Structure):
    _fields_ = [("sheets", ctypes.c_uint32), ("refused", ctypes.c_uint32), ("why", ctypes.c_uint32),
                ("given", ctypes.c_uint32)]


class _Form(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in ("format", "code", "width", "height", "levels", "images")]


class _FormCount(ctypes.Structure):
    _fields_ = [("largest", ctypes.c_uint64), ("places", ctypes.c_uint32 * 3)] + [(name, ctypes.c_uint32) for name in (
        "packs", "numbers", "others", "opened", "unread", "why", "images", "odd", "odd_why", "forms", "unused")]


class _Tally(ctypes.Structure):
    _fields_ = [("what", ctypes.c_uint32), ("of", ctypes.c_int32 * 4), ("n", ctypes.c_uint32 * 6)]


class _Line(ctypes.Structure):
    _fields_ = [("row", ctypes.c_int32), ("voices", ctypes.c_int32 * 2)]


class _PersonTalk(ctypes.Structure):
    _fields_ = [("person", ctypes.c_uint32), ("talk", ctypes.c_uint32)]


class _CountAsk(ctypes.Structure):
    _fields_ = [("maps", ctypes.POINTER(ctypes.c_uint32)), ("lines", ctypes.POINTER(_Line)),
                ("texts", ctypes.POINTER(ctypes.c_int32)), ("people", ctypes.POINTER(_PersonTalk)),
                *((name, ctypes.c_uint32) for name in ("map_count", "line_count", "text_count", "people_count"))]


class _StepKind(ctypes.Structure):
    _fields_ = [("bank", ctypes.c_int32), ("kind", ctypes.c_int32)]


class _NamedStep(ctypes.Structure):
    _fields_ = [("bank", ctypes.c_int32), ("kind", ctypes.c_int32),
                *((name, ctypes.c_uint32) for name in ("mine", "person", "takes", "known", "held")),
                ("numbers", ctypes.c_int32 * 4), ("own", ctypes.c_uint32), ("ask_count", ctypes.c_uint32),
                ("asks", ctypes.c_int32 * 8), ("scripts", ctypes.c_uint32), ("times", ctypes.c_uint32)]


class _NamedCount(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in ("scripts", "having", "unread", "cut_short")]


class _WaysAsk(ctypes.Structure):
    _fields_ = [("kinds", ctypes.POINTER(_StepKind)), ("behind", ctypes.POINTER(_StepKind)),
                ("questions", ctypes.POINTER(ctypes.c_int32)),
                *((name, ctypes.c_uint32) for name in ("kind_count", "behind_count", "question_count"))]


class _WayAsk(ctypes.Structure):
    _fields_ = [("part", ctypes.c_uint32), ("question", ctypes.c_int32), ("flag", ctypes.c_uint32), ("how", ctypes.c_uint32),
                ("number", ctypes.c_uint32), ("against", ctypes.c_int32), ("either", ctypes.c_uint32)]


class _TalkWay(ctypes.Structure):
    _fields_ = [("bank", ctypes.c_int32), ("kind", ctypes.c_int32),
                *((name, ctypes.c_uint32) for name in ("mine", "person", "takes", "known", "held")),
                ("numbers", ctypes.c_int32 * 4),
                *((name, ctypes.c_uint32) for name in ("said", "ask_count", "left_out", "scripts", "times")),
                ("asks", _WayAsk * 24)]


class _WayCount(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in ("scripts", "having", "unread", "cut_short", "others", "ways")]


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
_TakeForm = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p)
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
_TakePlay = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p)
_TakeMovement = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p)
_TakeTalk = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p)
_TakeSet = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p)
_TakeTalkFlag = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p)
_TakeTally = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p)
_TakeNamedStep = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p)
_TakeTalkWay = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p)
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
        lib.en_dk_keep.restype = ctypes.c_int32
        lib.en_dk_keep.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        lib.en_dk_there.restype = ctypes.c_int32
        lib.en_dk_there.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.c_uint32,
                                    ctypes.POINTER(ctypes.c_uint8)]
        lib.en_dk_open_again.restype = ctypes.c_int32
        lib.en_dk_open_again.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        lib.en_dk_places.restype = ctypes.c_int32
        lib.en_dk_places.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, _TakePlace, ctypes.c_void_p,
                                     ctypes.POINTER(_PlaceCount)]
        lib.en_dk_masks.restype = ctypes.c_int32
        lib.en_dk_masks.argtypes = [ctypes.c_void_p, _TakeMask, ctypes.c_void_p, ctypes.POINTER(_MaskCount)]
        lib.en_dk_forms.restype = ctypes.c_int32
        lib.en_dk_forms.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, _TakeForm, ctypes.c_void_p,
                                    ctypes.POINTER(_FormCount)]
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
        lib.en_dk_plays.restype = ctypes.c_int32
        lib.en_dk_plays.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.c_uint32,
                                    ctypes.POINTER(ctypes.c_uint32), ctypes.c_uint32, _TakePlay, ctypes.c_void_p,
                                    ctypes.POINTER(_PlayCount)]
        lib.en_dk_movements.restype = ctypes.c_int32
        lib.en_dk_movements.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.c_uint32,
                                        _TakeMovement, ctypes.c_void_p, ctypes.POINTER(_MovementCount)]
        lib.en_dk_turnings.restype = ctypes.c_int32
        lib.en_dk_turnings.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.c_uint32,
                                       _TakeMovement, ctypes.c_void_p, ctypes.POINTER(_TurningCount)]
        lib.en_dk_talks.restype = ctypes.c_int32
        lib.en_dk_talks.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.c_uint32,
                                    ctypes.c_uint32, _TakeTalk, ctypes.c_void_p, ctypes.POINTER(_TalkCount)]
        lib.en_dk_sets.restype = ctypes.c_int32
        lib.en_dk_sets.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.c_uint32,
                                   _TakeSet, ctypes.c_void_p, ctypes.POINTER(_SwitchCount)]
        lib.en_dk_talk_flags.restype = ctypes.c_int32
        lib.en_dk_talk_flags.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.c_uint32,
                                         _TakeTalkFlag, ctypes.c_void_p, ctypes.POINTER(_TalkCount)]
        for call in (lib.en_dk_count_talks, lib.en_dk_count_voices, lib.en_dk_count_speakers):
            call.restype = ctypes.c_int32
            call.argtypes = [ctypes.c_void_p, ctypes.POINTER(_CountAsk), _TakeTally, ctypes.c_void_p]
        lib.en_dk_named_steps.restype = ctypes.c_int32
        lib.en_dk_named_steps.argtypes = [ctypes.c_void_p, ctypes.POINTER(_CountAsk), ctypes.POINTER(_StepKind), ctypes.c_uint32,
                                          _TakeNamedStep, ctypes.c_void_p, ctypes.POINTER(_NamedCount)]
        lib.en_dk_talk_ways.restype = ctypes.c_int32
        lib.en_dk_talk_ways.argtypes = [ctypes.c_void_p, ctypes.POINTER(_CountAsk), ctypes.POINTER(_WaysAsk), _TakeTalkWay,
                                        ctypes.c_void_p, ctypes.POINTER(_WayCount)]
        for call in (lib.en_dk_count_models, lib.en_dk_count_colours):
            call.restype = ctypes.c_int32
            call.argtypes = [ctypes.c_void_p, ctypes.c_uint32, _TakeTally, ctypes.c_void_p]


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


def _again(lib, game, most: int) -> list:
    """The open game, and for each further thread the same game once more; fewer when the library gives no more."""
    games = [game]
    while len(games) < min(most, WORKERS_MOST):
        other = ctypes.c_void_p()
        if int(lib.en_dk_open_again(game, ctypes.byref(other))) != OK:
            break
        games.append(other)
    return games


def _each(games: list, things, at_once: int, made, hand) -> None:
    """hand(what a thing gives) for each of the things, one after the other and on this thread, while a thread for each
    of the games reads them, `at_once` things at a time. made(game) gives the call that reads so many, for one thread."""
    calls = [made(game) for game in games]
    if len(calls) == 1:
        for at in range(0, len(things), at_once):
            for got in calls[0](things[at:at + at_once]):
                hand(got)
        return
    free: queue.SimpleQueue = queue.SimpleQueue()
    for call in calls:
        free.put(call)

    def some(taken) -> list:
        call = free.get()
        try:
            return list(call(taken))
        finally:
            free.put(call)

    waiting: collections.deque = collections.deque()
    pool = ThreadPoolExecutor(len(calls))
    try:
        for at in range(0, len(things), at_once):
            waiting.append(pool.submit(some, things[at:at + at_once]))
            if len(waiting) >= AHEAD * len(calls):
                for got in waiting.popleft().result():
                    hand(got)
        while waiting:
            for got in waiting.popleft().result():
                hand(got)
    finally:
        pool.shutdown(cancel_futures=True)       # and waits for what is being read: the games are closed after this


def _keeper(lib, taker):
    """The library's own callback, which puts the records into a _Room: with one of Python's the threads would wait for each
    other at every record."""
    return ctypes.cast(lib.en_dk_keep, taker)


def _reader(lib, game, what: int, size: int, callback, counts, call):
    """What reads some maps' numbers for `_maps`: of each the records, each of `size` bytes, that call(the number, the
    callback, the room, the counts) puts there, one after the other, its answer and its counts."""
    place = ctypes.create_string_buffer(size * RECORDS)
    room = _Room(ctypes.addressof(place), len(place), 0, size)

    def some(numbers: list[int]):
        there = (ctypes.c_uint8 * len(numbers))()
        answer = int(lib.en_dk_there(game, what, (ctypes.c_uint32 * len(numbers))(*numbers), len(numbers), there))
        if answer != OK:
            raise ValueError(answer)             # a number that can't be a map's
        return [one(number) if is_there else (number, b"", NOT_FOUND, None) for number, is_there in zip(numbers, there)]

    def one(number: int):
        nonlocal place
        while True:
            room.used, count = 0, counts()
            answer = int(call(number, callback, ctypes.byref(room), ctypes.byref(count)))
            if room.used <= room.bytes:
                break
            place = ctypes.create_string_buffer(room.used)
            room.at, room.bytes = ctypes.addressof(place), len(place)
        records = ctypes.string_at(place, room.used) if room.used else b""
        return number, records, answer, count if answer != NOT_FOUND else None
    return some


def _maps(lib, games: list, maps: list[int], letter: bytes, step: str, record, taker, counts, call, out: _Out,
          seen=lambda record: None) -> None:
    """call(game, a map's number, the callback, the room, the counts) for each map: every record it gives goes out with the map's
    number before it, and a step with the counts for every map or script there is. Most of the numbers are no map's."""
    done, size, callback = 0, ctypes.sizeof(record), _keeper(lib, taker)

    def hand(got) -> None:
        nonlocal done
        number, records, answer, count = got
        now = MAP.pack(number)
        for at in range(0, len(records), size):
            data = records[at:at + size]
            seen(data)
            out.add(letter, now + data)
        if count is not None:
            said = {name: getattr(count, name) for name, _ in counts._fields_}
            out.step(step, map=number, answer=answer, **{k: v if isinstance(v, int) else list(v) for k, v in said.items()})
        done += 1
        if done % LOOKED == 0:
            out.step("looked", maps=done)

    what = {"script": SCRIPTS, "talks": TALKS}.get(step, PLACEMENTS)
    _each(games, maps, MAPS_AT_ONCE, lambda game: _reader(lib, game, what, size, callback, counts,
                                                          lambda *asked: call(game, *asked)), hand)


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
    many = any(k in ask for k in ("maps", "scripts", "talks", "sheet", "bodies"))
    games = _again(lib, game, int(ask.get("workers", 1)) if many else 1) if answer == OK else []
    out.step("open", answer=answer, version=list(about.version) if about.has_version else None,
             archives=int(about.archives), usable=int(about.usable), oodle=int(about.oodle), threads=len(games))
    if answer != OK:
        return
    try:
        if "count" in ask:
            _count(lib, game, ask, out)
        elif "maps" in ask:
            _places(lib, games, ask["maps"], int(ask["types"]), out)
        elif "bodies" in ask:
            if "turnings" in ask:
                _movements(lib.en_dk_turnings, _Turning, _TurningCount, "turnings", games, ask["bodies"], ask["turnings"], out)
            else:
                _movements(lib.en_dk_movements, _Movement, _MovementCount, "movements", games, ask["bodies"], ask["movements"], out)
        elif "characters" in ask:
            _switches(lib, games, ask["scripts"], ask["characters"], ask.get("movements"), out)
        elif "sets" in ask:
            _sets(lib, games, ask["scripts"], ask["sets"], out)
        elif "named" in ask:
            _talk_flags(lib, games, ask["talks"], ask["named"], out)
        elif "talks" in ask:
            _talks(lib, games, ask["talks"], ask["flags"], out)
        elif "flags" in ask:
            _flags(lib, games, ask["scripts"], ask["flags"], out)
        elif "scripts" in ask:
            _fights(lib, games, ask["scripts"], out)
        elif "land" in ask:
            _land(lib, game, int(ask["land"]), ask["puts"], out)
        elif "floor" in ask:
            _floor(lib, game, int(ask["floor"]), out)
        elif "images" in ask:
            _forms(lib, game, ask["images"], int(ask["packs"]), out)
        elif "sheet" in ask:
            _tiles(lib, games, int(ask["sheet"]), int(ask["level"]), int(ask["shrink"]), ask["pieces"], ask["whole"], out)
        else:
            _texts(lib, game, ask["language"].encode("ascii"), out)
    finally:
        for one in games:
            lib.en_dk_close(one)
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


def _places(lib, games: list, maps: list[int], types: int, out: _Out) -> None:
    _maps(lib, games, maps, b"P", "map", _Place, _TakePlace, _PlaceCount, lambda game, number, callback, room, count:
          lib.en_dk_places(game, number, types, callback, room, count), out)


def _fights(lib, games: list, maps: list[int], out: _Out) -> None:
    _maps(lib, games, maps, b"F", "script", _Fight, _TakeFight, _FightCount, lambda game, number, callback, room, count:
          lib.en_dk_fights(game, number, callback, room, count), out)


def _flags(lib, games: list, maps: list[int], wanted: list[int], out: _Out) -> None:
    numbers = (ctypes.c_uint32 * len(wanted))(*wanted)
    _maps(lib, games, maps, b"G", "script", _Flag, _TakeFlag, _FlagCount, lambda game, number, callback, room, count:
          lib.en_dk_flags(game, number, numbers, len(wanted), callback, room, count), out)


def _switches(lib, games: list, maps: list[int], rows: list[int], movements: "list[int] | None", out: _Out) -> None:
    """The bodies of these rows on every map, and then each script's steps that switch one of them, or a group that one of
    them belongs to, on or off; or with `movements` those that have one play a movement or turn (DP66)."""
    named: set[int] = set()

    def seen(data: bytes) -> None:
        body = _Body.from_buffer_copy(data)
        named.update((body.entity, *body.groups))

    wanted = (ctypes.c_int32 * len(rows))(*rows)
    _maps(lib, games, [n for n in maps if n != NO_MAP], b"B", "bodies", _Body, _TakeBody, _BodyCount,
          lambda game, number, callback, room, count: lib.en_dk_bodies(game, number, wanted, len(rows), callback, room, count),
          out, seen)
    named.discard(0)
    out.step("named", numbers=len(named))
    if not named or len(named) > BODIES_MOST:
        return
    numbers = (ctypes.c_uint32 * len(named))(*sorted(named))
    if movements is not None:
        moves = (ctypes.c_uint32 * len(movements))(*movements)
        _maps(lib, games, maps, b"Y", "script", _Play, _TakePlay, _PlayCount, lambda game, number, callback, room, count:
              lib.en_dk_plays(game, number, numbers, len(numbers), moves, len(movements), callback, room, count), out)
        return
    _maps(lib, games, maps, b"S", "script", _Switch, _TakeSwitch, _SwitchCount, lambda game, number, callback, room, count:
          lib.en_dk_switches(game, number, numbers, len(numbers), callback, room, count), out)


def _movements(call, record, counted, step: str, games: list, bodies: list[int], wanted: list[int], out: _Out) -> None:
    """Which of the movements `wanted` each of these bodies has (DP66), or what these do and which others turn it on the spot (DP67), and the
    counts of what was looked through."""
    numbers = (ctypes.c_uint32 * len(wanted))(*wanted)

    def made(game):
        def one(body: int) -> tuple:
            raised: list[BaseException] = []
            records: list[bytes] = []
            take = _TakeMovement(_guarded(
                lambda _context, one: records.append(ctypes.string_at(one, ctypes.sizeof(record))), raised))
            count = counted()
            answer = int(call(game, body, numbers, len(wanted), take, None, ctypes.byref(count)))
            if raised:
                raise raised[0]
            return body, records, answer, {name: int(value) if isinstance(value, int) else list(value)
                                           for name, value in ((name, getattr(count, name)) for name, _ in counted._fields_)}
        return lambda some: [one(body) for body in some]

    def hand(got) -> None:
        body, records, answer, count = got
        for data in records:
            out.add(b"V", MAP.pack(body) + data)
        out.step(step, body=body, answer=answer, **count)

    _each(games, bodies, 1, made, hand)


def _talks(lib, games: list, maps: list[int], wanted: list[int], out: _Out) -> None:
    numbers = (ctypes.c_uint32 * len(wanted))(*wanted)
    _maps(lib, games, maps, b"K", "talks", _Talk, _TakeTalk, _TalkCount, lambda game, number, callback, room, count:
          lib.en_dk_talks(game, number, numbers, len(wanted), 1, callback, room, count), out)


def _sets(lib, games: list, maps: list[int], wanted: list[int], out: _Out) -> None:
    numbers = (ctypes.c_uint32 * len(wanted))(*wanted)
    _maps(lib, games, maps, b"E", "script", _Set, _TakeSet, _SwitchCount, lambda game, number, callback, room, count:
          lib.en_dk_sets(game, number, numbers, len(wanted), callback, room, count), out)


def _talk_flags(lib, games: list, maps: list[int], wanted: list[int], out: _Out) -> None:
    numbers = (ctypes.c_uint32 * len(wanted))(*wanted)
    _maps(lib, games, maps, b"L", "talks", _TalkFlag, _TakeTalkFlag, _TalkCount, lambda game, number, callback, room, count:
          lib.en_dk_talk_flags(game, number, numbers, len(wanted), callback, room, count), out)


def _tiles(lib, games: list, sheet: int, level: int, shrink: int, pieces: "str | int", whole: bool, out: _Out) -> None:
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
    answer = int(lib.en_dk_masks(games[0], _TakeMask(_guarded(take, raised)), None, ctypes.byref(count)))
    if raised:
        raise raised[0]
    out.step("masks", answer=answer, sheets=int(count.sheets), refused=int(count.refused), why=int(count.why),
             given=int(count.given))
    if answer != OK:
        return

    def made(game):
        pixels = ctypes.create_string_buffer(ROOM)
        picture = _Picture()

        def ask(column: int, row: int, which: int) -> int:
            return int(lib.en_dk_tile(game, sheet, level, column, row, which, 1 if whole else 0, shrink, pixels, ROOM,
                                      ctypes.byref(picture)))

        def one(tile: tuple[int, int, int]) -> bytes:
            column, row, mask = tile
            # a number asks for the one variant where the game has it, and for the bare tile elsewhere
            which = mask if pieces == "all" else 0 if pieces == "none" else int(pieces)
            answer = ask(column, row, which)
            if answer == NOT_FOUND and which and pieces != "all":
                which = 0
                answer = ask(column, row, which)
            data = ctypes.string_at(pixels, picture.bytes) if answer == OK else b""
            return TILE.pack(column, row, which, answer, picture.width, picture.height) + data
        return lambda tiles: [one(tile) for tile in tiles]

    _each(games, there, TILES_AT_ONCE, made, lambda data: out.frame(b"I", data))


def _forms(lib, game, kinds: list[int], packs: int, out: _Out) -> None:
    for kind in kinds:
        raised: list[BaseException] = []
        count = _FormCount()
        answer = int(lib.en_dk_forms(game, kind, packs, _TakeForm(_guarded(
            lambda _context, form: out.add(b"N", ctypes.string_at(form, ctypes.sizeof(_Form))), raised)), None, ctypes.byref(count)))
        if raised:
            raise raised[0]
        out.step("forms", kind=kind, answer=answer, places=list(count.places),
                 **{name: int(getattr(count, name)) for name, _ in _FormCount._fields_[2:-1]}, largest=int(count.largest))


def _count(lib, game, ask: dict, out: _Out) -> None:
    """One of the library's five counts, which hands the tallies over once it has counted all; or, for "steps" and
    "ways", its lists of the steps of a few kinds in the talk scripts (DP60) and of what is asked before them (DP61)."""
    raised: list[BaseException] = []
    take = _TakeTally(_guarded(lambda _context, tally: out.add(b"A", ctypes.string_at(tally, ctypes.sizeof(_Tally))), raised))
    began = time.monotonic()
    maps, texts, more = [], {table: set() for table in ask.get("answers", ())}, {}
    if ask["count"] in ("models", "colours"):
        call = lib.en_dk_count_models if ask["count"] == "models" else lib.en_dk_count_colours
        answer = int(call(game, int(ask["most"]), take, None))
    else:
        maps = _with_talks(lib, game, ask["candidates"])
        if texts:
            _numbers(lib, game, ask["language"].encode("ascii"), texts)
        numbers = sorted(set().union(*texts.values()))
        lines, people = ask["lines"], ask["people"]
        asked = _CountAsk((ctypes.c_uint32 * len(maps))(*maps), (_Line * len(lines))(*((r, (a, b)) for r, a, b in lines)),
                          (ctypes.c_int32 * len(numbers))(*numbers),
                          (_PersonTalk * len(people))(*(tuple(p) for p in people)),
                          len(maps), len(lines), len(numbers), len(people))
        if ask["count"] == "steps":
            kinds, seen = ask["kinds"], _NamedCount()
            step = _TakeNamedStep(_guarded(
                lambda _context, one: out.add(b"D", ctypes.string_at(one, ctypes.sizeof(_NamedStep))), raised))
            answer = int(lib.en_dk_named_steps(game, ctypes.byref(asked), (_StepKind * len(kinds))(*(tuple(k) for k in kinds)),
                                               len(kinds), step, None, ctypes.byref(seen))) if maps else NOT_FOUND
            more = {name: int(getattr(seen, name)) for name, _ in _NamedCount._fields_}
        elif ask["count"] == "ways":
            kinds, behind, questions, seen = ask["kinds"], ask["behind"], ask["questions"], _WayCount()
            wanted = _WaysAsk((_StepKind * len(kinds))(*(tuple(k) for k in kinds)), (_StepKind * len(behind))(*(tuple(k) for k in behind)),
                              (ctypes.c_int32 * len(questions))(*questions), len(kinds), len(behind), len(questions))
            way = _TakeTalkWay(_guarded(
                lambda _context, one: out.add(b"D", ctypes.string_at(one, ctypes.sizeof(_TalkWay))), raised))
            answer = int(lib.en_dk_talk_ways(game, ctypes.byref(asked), ctypes.byref(wanted), way, None,
                                             ctypes.byref(seen))) if maps else NOT_FOUND
            more = {name: int(getattr(seen, name)) for name, _ in _WayCount._fields_}
        else:
            call = {"talks": lib.en_dk_count_talks, "voices": lib.en_dk_count_voices, "speakers": lib.en_dk_count_speakers}[ask["count"]]
            answer = int(call(game, ctypes.byref(asked), take, None)) if maps else NOT_FOUND
    if raised:
        raise raised[0]
    out.step("count", count=ask["count"], answer=answer, maps=len(maps), took=round(time.monotonic() - began),
             texts=[[table, len(found)] for table, found in sorted(texts.items())], **more)


def _with_talks(lib, game, candidates: list[int]) -> list[int]:
    maps = []
    for at in range(0, len(candidates), BODIES_MOST):
        some = candidates[at:at + BODIES_MOST]
        there = (ctypes.c_uint8 * len(some))()
        answer = int(lib.en_dk_there(game, TALKS, (ctypes.c_uint32 * len(some))(*some), len(some), there))
        if answer != OK:
            raise ValueError(answer)             # a number that can't be a map's
        maps += [number for number, is_there in zip(some, there) if is_there]
    return maps


def _numbers(lib, game, language: bytes, into: dict[int, set[int]]) -> None:
    """The numbers that have a text in the menus' tables named by `into`, of the newest layer there is, as in _texts."""
    raised: list[BaseException] = []

    def take(_context, table, number, text, size) -> None:
        if table in into and text is not None and size:
            into[table].add(number)

    callback = _Take(_guarded(take, raised))
    for layer in LAYERS:
        answer = int(lib.en_dk_text(game, language, BINDERS[1], layer, callback, None, ctypes.byref(_Count())))
        if raised:
            raise raised[0]
        if answer != NOT_FOUND:
            break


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
