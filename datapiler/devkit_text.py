"""The game's text, read through EldenNet's devkit (design 0003, slice 1; DP39, settled S101).

The reader is EldenNet's library, `eldennet-devkit.dll`. DataPiler's update holds its package, in `reader`, so the two
come and go together (DP45, S120). A copy without one, such as a checkout, takes it from the folder named in Settings
(`devkit_dir`). The library must match its line in the package's SHA256SUMS before anything loads it (`locate`). It is loaded in a second process, `devkit_helper.py`, which hands over
each text with its table and number through a pipe, in memory (`read`). If the library fails, that process ends and
DataPiler goes on.

`compare` holds what was read beside the import DataPiler has of the same container and counts, table by table, what
is the same. Only these numbers may leave the PC; the texts go into the text database."""

from __future__ import annotations

import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator, Mapping, Sequence

from . import devkit, fileio
from .devkit import CREATE_NO_WINDOW, SUMS, SUMS_MAX, DevkitError, Stopped
from .logbook import Own, own

LIBRARY = "eldennet-devkit.dll"
FOLDER = "EldenNet-Devkit-Library"       # the package's own folder, found inside the one Settings names too
OWN = Path(__file__).resolve().parents[1] / "reader" / FOLDER       # where DataPiler's update puts it
README = "README-LIBRARY.txt"            # its title states the package's version
README_MAX = 64 * 1024
HELPER = Path(__file__).with_name("devkit_helper.py")
LIBRARY_MAX = 64 * 1024 * 1024
TIMEOUT = 300.0                          # seconds; the reading takes a few
POLL = 0.1

# The text containers by the reader's binder (0 the items' texts, 1 the menus') and layer (0 the base game, 1 and 2
# the expansion's), under the names Smithbox's exports have
CONTAINERS: tuple[tuple[str, str, str], ...] = (("item", "item_dlc01", "item_dlc02"),
                                                ("menu", "menu_dlc01", "menu_dlc02"))

# What `compare` makes: one row a table, numbers only. texts: those with something in them; before: those that the
# import DataPiler had holds, -1 when it had none; same: letter for letter; spaced: the same but for spaces and line
# ends; other: another text; only_now, only_before: a number that one of the two has; kept: the reading went into the
# text database.
COLUMNS: tuple[tuple[str, str], ...] = (
    ("binder", "int"), ("layer", "int"), ("table", "int"), ("numbers", "int"), ("texts", "int"), ("before", "int"),
    ("same", "int"), ("spaced", "int"), ("other", "int"), ("only_now", "int"), ("only_before", "int"),
    ("kept", "bool"))

_HEAD = struct.Struct("<cI")
_RECORD = struct.Struct("<IiI")
_NONE = 0xFFFFFFFF
FRAME_MAX = 1024 * 1024
BYTES_MAX = 256 * 1024 * 1024            # what one reading may hand over; the game's English text is a few MB
OK, NOT_FOUND = 0, 1
ABI = 16                                 # the reader's interface that DataPiler and its helper know (EN_DK_ABI)

# The library's answers (eldennet_devkit.h), in DataPiler's words
WORDS: dict[int, str] = {
    1: "the game has no text file for this language",
    2: "another program keeps the game's files to itself: close it and run this again",
    3: "the game's files could not be read",
    4: "a file of the game is not in the form the devkit knows",
    5: "a file of the game is damaged: let Steam check the game's files",
    6: "a file of the game is larger than the devkit reads",
    7: "the game's files have a form this devkit does not know yet: take a newer DataPiler update",
    8: "the devkit found no key to the game's archives in eldenring.exe: check that the game is whole, or take a "
       "newer DataPiler update",
    9: "the game's own Oodle library, which unpacks its files, was not found in the game folder",
    101: "the devkit had too little memory",
}


@dataclass(frozen=True)
class Library:
    path: Path
    sha256: str
    workers: int = 1                     # threads that may read with it at a time, for what is read in many pieces (S124)


@dataclass
class Binder:
    """One text binder as the library handed it over: {table: {number: its text, or None}}."""
    binder: int
    layer: int
    refused: int = 0
    tables: dict[int, dict[int, str | None]] = field(default_factory=dict)

    @property
    def container(self) -> str:
        return CONTAINERS[self.binder][self.layer]

    def sha256(self) -> str:
        """Of what was read, in order: the same texts give the same sum."""
        h = hashlib.sha256()
        for t in sorted(self.tables):
            for n, text in sorted(self.tables[t].items()):
                data = b"" if text is None else text.encode("utf-8")
                h.update(_RECORD.pack(t, n, _NONE if text is None else len(data)) + data)
        return h.hexdigest()


@dataclass
class Reading:
    version: tuple[int, ...] | None
    archives: int
    usable: int
    binders: list[Binder]


def there(devkit_dir: str) -> Path | None:
    """The library in DataPiler's own folder; for a copy that came without one, in the folder Settings names, or in the
    package's folder inside it. None when it isn't there. Looks only, for the page: `locate` checks it."""
    d = (devkit_dir or "").strip()
    folders = (OWN,) if OWN.is_dir() else (Path(d), Path(d) / FOLDER) if os.path.isabs(d) else ()
    for folder in folders:
        try:
            if (folder / LIBRARY).is_file():
                return folder / LIBRARY
        except OSError:
            pass
    return None


# EldenNet's words on safe use (its proposal 0002, section 2.4), which the package's README holds too: shown once,
# before the first reading
DISCLOSURE = (
    "Safe use. The EldenNet devkit reads your own copy of the game on your own PC, so that you can make and check mods "
    "and study your own install. It never changes the game's files, keeps no keys and shares nothing.\n\n"
    "What we condemn: sharing the game's files, models, textures, text, sounds or keys; using the game's content "
    "commercially; leaking unreleased content; cheating, or any use online or against other players; getting round "
    "anti-cheat; using a copy of the game you do not own. The devkit is not built for any of these, and we will not help "
    "with them.")
MISSING = ("this needs EldenNet's reader, which this copy of DataPiler came without: install a DataPiler update that "
           "holds it, or choose the folder it is in as the EldenNet devkit folder in Settings")
GONE = ("EldenNet's reader, eldennet-devkit.dll, is gone from DataPiler's folder: see whether a protection program took "
        "it, then give the DataPiler update again")
NOT_LOADED = ("this PC did not load EldenNet's reader, eldennet-devkit.dll: see whether a protection program holds it "
              "back, then give the DataPiler update again")
_VERSION_RX = re.compile(rb"\(package (\d{1,4}\.\d{1,4}\.\d{1,4}(?:-devkit\.\d{1,6})?)\)")


def missing() -> str:
    """Why there is no reader."""
    return GONE if OWN.is_dir() else MISSING


def package_version(readme: bytes) -> str | None:
    """The version that a package's README states in its title."""
    m = _VERSION_RX.search(readme[:1000])
    return m.group(1).decode("ascii") if m else None


def version(devkit_dir: str) -> str | None:
    """The version of the reader that is there, by the README beside it."""
    path = there(devkit_dir)
    try:
        return package_version(fileio.read_limited(path.with_name(README), README_MAX)) if path else None
    except (OSError, fileio.TooLarge):
        return None


def locate(devkit_dir: str) -> Library:
    """The library, whole by its package's SHA256SUMS. Raises DevkitError."""
    path = there(devkit_dir)
    if path is None or path.is_symlink():
        raise DevkitError(missing())
    listed = path.with_name(SUMS)
    if not listed.is_file() or listed.is_symlink():
        raise DevkitError("%s is not beside %s: give the DataPiler update again" % (SUMS, LIBRARY))
    try:
        table = devkit.sums(fileio.read_limited(listed, SUMS_MAX))
        if path.stat().st_size > LIBRARY_MAX:
            raise DevkitError("%s is larger than EldenNet's reader can be" % LIBRARY)
        sha = fileio.sha256_file(path)
    except fileio.TooLarge:
        raise DevkitError("%s is larger than a package's list is" % SUMS) from None
    except OSError:
        raise DevkitError("the files of EldenNet's reader could not be read") from None
    if table.get(LIBRARY) != sha:
        raise DevkitError("%s does not match its line in %s: give the DataPiler update again" % (LIBRARY, SUMS))
    return Library(path, sha)


def command() -> list[str]:
    return [sys.executable, "-I", str(HELPER)]


def words(answer: int) -> Own:
    return own(WORDS.get(answer, "the devkit stopped with a fault of its own (answer %d)" % answer))


class _Wrong(Exception):
    """The helper sent what it never sends."""


def read(library: Library, executable: Path, language: str, *, cancel: threading.Event, timeout: float = TIMEOUT,
         launch: Callable[[], Sequence[str]] = command, progress: Callable[[int], None] = lambda done: None) -> Reading:
    """The newest layer of both text binders, whole. progress(binders read). Raises as `session` does."""
    return session(library, executable, {"language": language}, lambda stream: _frames(stream, progress),
                   cancel=cancel, timeout=timeout, launch=launch)


def session(library: Library, executable: Path, ask: Mapping[str, object], frames: Callable, *,
            cancel: threading.Event, timeout: float, launch: Callable[[], Sequence[str]] = command,
            game_running: Callable[[], bool] = lambda: False):
    """Start the helper, tell it what to read, and hand its output to `frames`, whose answer this returns. Raises
    DevkitError with the reason, Stopped when cancelled, out of time or once game_running() turns true, OSError when the
    helper cannot start."""
    kw: dict = {"creationflags": CREATE_NO_WINDOW} if os.name == "nt" else {}
    proc = subprocess.Popen([str(a) for a in launch()], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, cwd=str(HELPER.parent), shell=False, close_fds=True, **kw)
    ended = threading.Event()
    stopped: list[str] = []

    def watch() -> None:
        # The reading below waits on the pipe; ending the helper is what ends that wait.
        until, look = time.monotonic() + timeout, 0.0
        while not ended.wait(POLL):
            now = time.monotonic()
            why = "cancelled" if cancel.is_set() else "timeout" if now > until else None
            if why is None and now >= look:
                look, why = now + devkit.GAME_POLL, "game" if game_running() else None
            if why is not None:
                stopped.append(why)
                proc.kill()
                return

    watcher = threading.Thread(target=watch, daemon=True, name="datapiler-devkit-text")
    watcher.start()
    try:
        whole = dict(ask, library=str(library.path), executable=str(executable), workers=library.workers)
        try:
            proc.stdin.write(json.dumps(whole).encode("ascii") + b"\n")
            proc.stdin.close()
        except OSError:
            pass                         # it ended already: the frames below say so
        try:
            reading = frames(proc.stdout)
        except DevkitError as e:
            reading = e
        except (_Wrong, struct.error, KeyError, TypeError, ValueError, IndexError):
            reading = DevkitError("EldenNet's reader answered in a form DataPiler does not know")
    finally:
        ended.set()
        proc.kill()                      # it has nothing left to do once its last frame is read
        proc.wait()
        watcher.join(5)
        for s in (proc.stdin, proc.stdout):
            try:
                s.close()
            except OSError:
                pass
    if stopped:
        raise Stopped(stopped[0])
    if isinstance(reading, DevkitError):
        raise reading
    return reading


def _exactly(stream, n: int) -> bytes | None:
    """n bytes, or None when the helper ended before them."""
    data = stream.read(n)
    return data if len(data) == n else None


def steps(stream, kinds: Sequence[bytes], most: int = BYTES_MAX) -> Iterator[tuple[bytes, "bytes | dict"]]:
    """The helper's frames one by one, as (kind, data), the first two seen to here: the library's interface and the open
    game. `J`'s data is the step; `kinds` are the others a reading knows, and `most` the bytes it may hand over. Ends
    after "done", with DevkitError raised for a refusal of the reader's and _Wrong for what the helper never sends."""
    loaded = opened = False
    total = 0
    while True:
        head = _exactly(stream, _HEAD.size)
        data = None
        if head is not None:
            kind, size = _HEAD.unpack(head)
            total += size
            if size > FRAME_MAX or total > most:
                raise _Wrong
            data = _exactly(stream, size)
        if data is None:
            raise DevkitError("EldenNet's reader stopped before it was done; DataPiler goes on without it")
        if kind != b"J":
            if not opened or kind not in kinds:
                raise _Wrong
            yield kind, data
            continue
        step = json.loads(data.decode("ascii"))
        name = step["step"]
        if name == "library":
            loaded = True
            if step["abi"] != ABI:
                raise DevkitError("this EldenNet reader and this DataPiler do not fit together: take the newest DataPiler update")
        elif name == "open":
            if step["answer"] != OK:
                raise DevkitError(words(int(step["answer"])))
            # Without the game's Oodle a file that is packed answers so by itself.
            opened = True
            yield b"J", step
        elif name == "fault":
            if not loaded and step["what"] == "OSError":
                raise DevkitError(NOT_LOADED)
            raise DevkitError("EldenNet's reader could not be used (%s)" % _class(step["what"]))
        elif not opened:
            raise _Wrong
        elif name == "done":
            return
        else:
            yield b"J", step


def _frames(stream, progress: Callable[[int], None]) -> Reading:
    reading: Reading | None = None
    now: Binder | None = None
    for kind, data in steps(stream, (b"T",)):
        if kind == b"T":
            if now is None:
                raise _Wrong
            _texts(data, now)
            continue
        name = data["step"]
        if name == "open":
            reading = Reading(version_of(data), int(data["archives"]), int(data["usable"]), [])
        elif name == "begin":
            now = Binder(int(data["binder"]), int(data["layer"]))
            now.container                # a binder and a layer there is a name for
        elif name == "end":
            if now is None or (now.binder, now.layer) != (data["binder"], data["layer"]):
                raise _Wrong
            answer = int(data["answer"])
            if answer == OK:
                if sum(len(t) for t in now.tables.values()) != data["numbers"]:
                    raise _Wrong
                now.refused = int(data["refused"])
                reading.binders.append(now)
                progress(len(reading.binders))
            elif answer != NOT_FOUND:
                raise DevkitError(words(answer))
            now = None
        else:
            raise _Wrong
    if now is not None:
        raise _Wrong
    if not reading.binders:
        raise DevkitError(words(NOT_FOUND))
    return reading


def version_of(step: Mapping[str, object]) -> tuple[int, ...] | None:
    return tuple(int(x) for x in step["version"]) if step["version"] else None


def _class(name: object) -> str:
    return name if isinstance(name, str) and name.isascii() and name.isidentifier() and len(name) <= 40 else "a fault"


def _texts(data: bytes, into: Binder) -> None:
    at = 0
    while at < len(data):
        table, number, size = _RECORD.unpack_from(data, at)
        at += _RECORD.size
        text = None
        if size != _NONE:
            if at + size > len(data):
                raise _Wrong
            text = data[at:at + size].decode("utf-8")
            at += size
        numbers = into.tables.setdefault(table, {})
        if number in numbers:
            raise _Wrong
        numbers[number] = text


def _spaced(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).split())


def compare(now: Binder, texts: Mapping[int, Mapping[int, str]], before: Mapping[int, Mapping[int, str]] | None
            ) -> list[dict[str, int]]:
    """COLUMNS but `kept`, a row for each table of either. texts: the reading's texts as the text database keeps them;
    before: the import it has, or None. Never a text."""
    out = []
    for t in sorted(set(now.tables) | set(before or {})):
        a, b = texts.get(t, {}), (before or {}).get(t, {})
        both = a.keys() & b.keys()
        same = sum(1 for n in both if a[n] == b[n])
        spaced = sum(1 for n in both if a[n] != b[n] and _spaced(a[n]) == _spaced(b[n]))
        none = before is None
        out.append({"binder": now.binder, "layer": now.layer, "table": t, "numbers": len(now.tables.get(t, {})),
                    "texts": len(a), "before": -1 if none else len(b), "same": same, "spaced": spaced,
                    "other": len(both) - same - spaced, "only_now": 0 if none else len(a.keys() - b.keys()),
                    "only_before": len(b.keys() - a.keys())})
    return out


def agrees(rows: Sequence[Mapping[str, int]]) -> bool:
    """Nothing of the import before is missing or another text, and nothing is new."""
    return not any(r["other"] or r["only_now"] or r["only_before"] for r in rows)
