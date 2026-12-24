"""In which forms the game's images are stored, counted through EldenNet's devkit (DP55, settled S128): of the icons, and of the
characters' textures, how many packs there are, and of up to 200 of each, spread evenly, how many images have which format,
size and number of levels.

Counts alone. The reader opens the packs, counts, and hands over the counts (`devkit_helper.py`, `en_dk_forms`): no picture, no
name, and no number of an item or a character ever reaches DataPiler. A job gives ROWS_MOST rows at most, the most frequent
forms first.

They may go to a share file for research that carries the label `image_counts`. Such a file is never committed."""

from __future__ import annotations

import struct
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

from . import devkit_text
from .devkit_text import NOT_FOUND, OK, _Wrong

PACKS_MOST = 200                         # of one kind that are opened: EN_DK_PACKS_MOST
ROWS_MOST = 500                          # over a job, both tables together (DP55)
TIMEOUT = 1200.0                         # seconds; 400 packs, a character's up to some tens of megabytes
KINDS = (0, 1)                           # eldennet_devkit.h: EN_DK_ICONS, EN_DK_CHARACTERS
WORDS = {0: "icons", 1: "characters' textures"}

# What count_images makes. `forms`, a row for each form: `kind` 1 for the icons and 2 for the characters' textures; `format` 1 to
# 7 for BC1 to BC7, 8 to 10 for plain pixels (RGBA, BGRA, BGR), 0 for another, which `code` then tells; and how many images
# have it. `packs`, a row for each kind: `answer` is the reader's, 0 when it could count; `first` to `third` how many packs lie
# in each of the places looked in (icons: high quality, without a quality, low; textures: high, low, without); `packs` all of
# them, `numbers` the different items or characters among them, `others` the packs beside the icons that are none; `opened` and
# `unread`; the images, and `odd` of them of no form here; and `largest`, the bytes of the largest pack, unpacked.
FORMS: tuple[tuple[str, str], ...] = (("kind", "int"), ("format", "int"), ("code", "int"), ("width", "int"),
                                      ("height", "int"), ("levels", "int"), ("images", "int"))
PACKS: tuple[tuple[str, str], ...] = (("kind", "int"), ("answer", "int"), ("first", "int"), ("second", "int"), ("third", "int"),
                                      ("packs", "int"), ("numbers", "int"), ("others", "int"), ("opened", "int"),
                                      ("unread", "int"), ("why", "int"), ("images", "int"), ("odd", "int"),
                                      ("odd_why", "int"), ("largest", "int"))
COUNTS = ("largest", "packs", "numbers", "others", "opened", "unread", "why", "images", "odd", "odd_why", "forms")
FORM = struct.Struct("<6I")              # the library's en_dk_form: format, code, width, height, levels, images


@dataclass
class Kind:
    kind: int
    answer: int
    count: dict[str, int]
    places: tuple[int, ...]
    forms: list[tuple[int, ...]] = field(default_factory=list)


@dataclass
class Reading:
    version: tuple[int, ...] | None = None
    archives: int = 0
    usable: int = 0
    kinds: list[Kind] = field(default_factory=list)


def read(library: devkit_text.Library, executable: Path, *, cancel: threading.Event, timeout: float = TIMEOUT,
         launch: Callable[[], Sequence[str]] = devkit_text.command, progress: Callable[[int], None] = lambda done: None,
         game_running: Callable[[], bool] = lambda: False) -> Reading:
    """progress(kinds counted). Raises as devkit_text.session does. A kind that can't be counted has the reader's answer."""
    return devkit_text.session(library, executable, {"images": list(KINDS), "packs": PACKS_MOST},
                               lambda stream: gather(devkit_text.steps(stream, (b"N",)), progress), cancel=cancel,
                               timeout=timeout, launch=launch, game_running=game_running)


def gather(steps, progress: Callable[[int], None] = lambda done: None) -> Reading:
    out, now = Reading(), []
    for kind, data in steps:
        if kind == b"N":
            now.extend(FORM.iter_unpack(data))
            continue
        name = data["step"]
        if name == "open":
            out.version = devkit_text.version_of(data)
            out.archives, out.usable = int(data["archives"]), int(data["usable"])
            continue
        if name != "forms" or len(out.kinds) == len(KINDS):
            raise _Wrong
        k = Kind(int(data["kind"]), int(data["answer"]), {c: int(data[c]) for c in COUNTS},
                 tuple(int(x) for x in data["places"]), now)
        if k.kind != KINDS[len(out.kinds)] or not _right(k):
            raise _Wrong
        out.kinds.append(k)
        now = []
        progress(len(out.kinds))
    if now or len(out.kinds) != len(KINDS):
        raise _Wrong
    return out


def _right(k: Kind) -> bool:
    c = k.count
    if len(k.places) != 3 or c["forms"] != len(k.forms):
        return False
    if k.answer != OK:
        return not k.forms and not any(c.values()) and not any(k.places)
    return (sum(k.places) == c["packs"] and 0 < c["opened"] <= PACKS_MOST and c["unread"] <= c["opened"] <= c["packs"] and
            sum(f[-1] for f in k.forms) == c["images"] - c["odd"] and len({f[:-1] for f in k.forms}) == len(k.forms) and
            all(f[0] <= 10 and (f[0] == 0 or f[1] == 0) and all(f[2:]) for f in k.forms))


def settle(got: Reading) -> tuple[list[tuple], list[tuple], int]:
    """The two tables, FORMS and PACKS, and how many forms are left out, the rarest, as ROWS_MOST rows are told."""
    packs = [(k.kind + 1, k.answer, *k.places, *(k.count[name] for name, _ in PACKS[5:])) for k in got.kinds]
    forms = sorted(((k.kind + 1, *f) for k in got.kinds for f in k.forms), key=lambda f: (-f[-1], f))
    told = forms[:ROWS_MOST - len(packs)]
    return sorted(told, key=lambda f: (f[0], -f[-1], f)), packs, len(forms) - len(told)


def words(answer: int) -> str:
    return "none lie where the reader looked" if answer == NOT_FOUND else str(devkit_text.words(answer))


def refused(got: Reading) -> str | None:
    """Why nothing at all could be counted, or None."""
    answers = {k.answer for k in got.kinds}
    if OK in answers or answers == {NOT_FOUND}:      # that they lie elsewhere is an answer too
        return None
    return words(next(a for a in answers if a != NOT_FOUND))

