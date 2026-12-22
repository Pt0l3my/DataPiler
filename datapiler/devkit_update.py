"""EldenNet's reader package put into the devkit folder from a zip given by hand (DP41, settled S105).

The owner drops `EldenNet-Devkit-Library.zip` on the second box of the Update pop-up. DataPiler checks it (one folder,
a few plain files, each as its `SHA256SUMS` lists it), shows its version and its sha256, and on the owner's press writes
its files into the folder the reader is in: the one Settings names (`devkit_dir`), or the package's own folder inside
it. Nothing else there is touched, nothing is asked of any network, and DataPiler needs no restart: the reader is looked
up and checked again at every reading. The checked files wait in memory, so a file that is not installed leaves
nothing behind. If a file can't be written, the ones before it are put back."""

from __future__ import annotations

import base64
import binascii
import io
import re
import stat
import threading
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import devkit, devkit_text, dirs, fileio, logbook
from .devkit import SUMS, SUMS_MAX, DevkitError
from .devkit_text import FOLDER, LIBRARY, LIBRARY_MAX
from .logbook import own

ZIP_MAX = 16 * 1024 * 1024
ENTRIES_MAX = 32
README = "README-LIBRARY.txt"            # its title states the package's version
README_MAX = 64 * 1024
FILE_NAME_RX = re.compile(r"[^\\/:*?\"<>|\x00-\x1f]{1,200}\.[Zz][Ii][Pp]")
_NAME_RX = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,98}[A-Za-z0-9])?")
_RESERVED_RX = re.compile(r"(?i)(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?")
_LABEL_RX = re.compile(rb"\(package ((\d{1,4})\.(\d{1,4})\.(\d{1,4})(?:-devkit\.(\d{1,6}))?)\)")

NOT_SET = ("the EldenNet devkit folder is not set: choose a folder for it in Settings, press Save, and give the file "
           "again")
BUSY = "A job or an Extract run is going - let it finish or cancel it, then press Update the devkit again."

log = logbook.get("update")


@dataclass(frozen=True)
class Package:
    """The reader's package, checked: its files by name, SHA256SUMS among them."""
    files: dict[str, bytes]
    version: str | None
    key: tuple[int, ...] | None          # to compare two versions


def version_of(readme: bytes) -> tuple[str | None, tuple[int, ...] | None]:
    """The version the package's README states in its title, and its key; a release is newer than its test builds."""
    m = _LABEL_RX.search(readme[:1000])
    if m is None:
        return None, None
    a, b, c, n = m.group(2, 3, 4, 5)
    return m.group(1).decode("ascii"), (int(a), int(b), int(c), 1 if n is None else 0, int(n or 0))


def open_package(raw: bytes) -> Package:
    """The package in the zip, whole by its own list. Raises DevkitError."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            return _open(zf)
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError, OSError, ValueError):
        raise DevkitError("the file is damaged, or not a zip DataPiler can open") from None


def _open(zf: zipfile.ZipFile) -> Package:
    entries = zf.infolist()
    names = {zi.filename for zi in entries}
    if any(n.startswith("DataPiler/") for n in names):
        raise DevkitError("this is a DataPiler release zip: it goes on the DataPiler box")
    if any(n.rpartition("/")[2] == devkit.TOOL for n in names):
        raise DevkitError("this is another of EldenNet's packages, with a tool of its own: unzip it and follow its "
                          "README. This box takes EldenNet-Devkit-Library.zip")
    if "%s/%s" % (FOLDER, LIBRARY) not in names:
        raise DevkitError("this is not EldenNet's reader package: it holds no %s\\%s" % (FOLDER, LIBRARY))
    if len(entries) > ENTRIES_MAX:
        raise DevkitError("the zip holds more files than the reader's package does")
    files: dict[str, bytes] = {}
    room = LIBRARY_MAX + README_MAX
    for zi in entries:
        if zi.filename == FOLDER + "/":
            continue
        folder, _, name = zi.filename.partition("/")
        if folder != FOLDER or _NAME_RX.fullmatch(name) is None or _RESERVED_RX.fullmatch(name) is not None:
            raise DevkitError("the zip holds something outside the package's one folder, or a name DataPiler does "
                              "not write")
        if stat.S_IFMT(zi.external_attr >> 16) not in (0, stat.S_IFREG):
            raise DevkitError("the zip holds a link, which the reader's package never does")
        if name.lower() in {n.lower() for n in files}:
            raise DevkitError("the zip holds a file twice")
        room -= zi.file_size
        if room < 0:
            raise DevkitError("the zip's files are larger than the reader's package can be")
        files[name] = zf.read(zi)
    if SUMS not in files or len(files[SUMS]) > SUMS_MAX:
        raise DevkitError("the zip has no %s DataPiler can read" % SUMS)
    listed = devkit.sums(files[SUMS])
    if set(listed) != set(files) - {SUMS}:
        raise DevkitError("%s does not list exactly the files in the zip" % SUMS)
    if any(fileio.sha256_bytes(files[n]) != sha for n, sha in listed.items()):
        raise DevkitError("a file in the zip does not match its line in %s" % SUMS)
    return Package(files, *version_of(files.get(README, b"")))


def _version_in(folder: Path) -> tuple[str | None, tuple[int, ...] | None]:
    """The version of the reader in the folder, by the README beside it."""
    try:
        return version_of(fileio.read_limited(folder / README, README_MAX))
    except (OSError, ValueError):
        return None, None


def _compared(package: Package, was: str | None, was_key: tuple[int, ...] | None) -> dict:
    """The line that sets the package's version beside the one that is there. An older one is allowed: it is the way
    back from a reader that turns out worse."""
    if package.key is None:
        return {"ok": "warn", "text": "its README states no version"}
    if was_key is None:
        return {"ok": True, "text": "it holds %s" % package.version}
    if package.key < was_key:
        return {"ok": "warn", "text": "it holds %s, older than the one there (%s)" % (package.version, was)}
    if package.key == was_key:
        return {"ok": "warn", "text": "it holds %s, the version that is there: this puts its files back"
                                      % package.version}
    return {"ok": True, "text": "it holds %s, newer than the one there (%s)" % (package.version, was)}


def _said(e: DevkitError) -> str:
    why = str(e.why)
    return why[:1].upper() + why[1:] + "."


@dataclass(frozen=True)
class _Given:
    name: str                            # shown on the page only, never logged
    size: int
    sha256: str
    package: Package
    checks: list[dict]


class DevkitFolder:
    """The second box's back end. Each call follows a press; nothing runs by itself."""

    def __init__(self, settings: Callable[[], object], busy: Callable[[], dict | None]):
        """settings: the ones in use, whose devkit_dir, game_dir and mask_paths it reads; busy: the runner's."""
        self._settings = settings
        self._busy = busy
        self._lock = threading.RLock()
        self._given: _Given | None = None

    # ---------------------------------------------------------------------------------------------- the routes

    def view(self) -> dict:
        """GET /api/devkit: the folder, the reader in it, and a checked file that waits for the press."""
        with self._lock:
            s = self._settings()
            here = devkit_text.there(s.devkit_dir)
            try:
                whole = here is not None and bool(devkit_text.locate(s.devkit_dir))
            except DevkitError:
                whole = False
            g = self._given
            return {"folder": dirs.shown(s.devkit_dir, bool(s.mask_paths)), "there": here is not None, "whole": whole,
                    "now": None if here is None else _version_in(here.parent)[0],
                    "checks": list(g.checks) if g else [], "failed": None, "done": None,
                    "file": {"name": g.name, "size": g.size, "sha256": g.sha256, "version": g.package.version}
                    if g else None}

    def from_file(self, body: dict) -> tuple[int, dict]:
        """POST /api/devkit/file {"name": "<file>.zip", "data": base64}: checks the zip and keeps it for the press. It
        writes nothing."""
        if not isinstance(body, dict) or sorted(body) != ["data", "name"]:
            return 400, {"error": "the body holds name and data"}
        name, data = body["name"], body["data"]
        if not isinstance(name, str) or FILE_NAME_RX.fullmatch(name) is None:
            return 400, {"error": "a zip's name, ending .zip"}
        if not isinstance(data, str) or len(data) > (ZIP_MAX + 2) // 3 * 4 + 4:
            return 400, {"error": "a zip of at most %d MiB" % (ZIP_MAX // (1024 * 1024))}
        try:
            raw = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError):
            return 400, {"error": "data must be base64"}
        with self._lock:
            self._given = None                       # a new file takes the place of one not installed
            sha = fileio.sha256_bytes(raw)
            checks: list[dict] = []
            try:
                package = open_package(raw)
                checks.append({"ok": True, "text": "EldenNet's reader package, %s files: each matches its line in %s"
                                                   % (logbook.n(len(package.files)), SUMS)})
                target = self._target()
            except DevkitError as e:
                log.warn("a devkit package given by hand was refused: %s", own(e.why))
                return 200, {**self.view(), "checks": checks, "failed": _said(e)}
            checks.append(_compared(package, *_version_in(target)))
            self._given = _Given(name, len(raw), sha, package, checks)
            log.info("a devkit package given by hand checked: %s, %s bytes, sha256 %s",
                     own(package.version or "no version stated"), logbook.n(len(raw)), own(sha))
            return 200, self.view()

    def press(self, body: dict) -> tuple[int, dict]:
        """POST /api/devkit {"action": "install"} or {"action": "discard"}."""
        if not isinstance(body, dict) or list(body) != ["action"] or body["action"] not in ("install", "discard"):
            return 400, {"error": "action must be install or discard"}
        with self._lock:
            if body["action"] == "discard":
                self._given = None
                return 200, self.view()
            if self._given is None:
                return 400, {"error": "Give the devkit package first."}
            if self._busy():
                return 200, {**self.view(), "failed": BUSY}
            package = self._given.package
            try:
                target = self._target()
                was = _version_in(target)[0]
                self._write(target, package)
            except DevkitError as e:
                log.warn("the devkit folder was not updated: %s", own(e.why))
                return 200, {**self.view(), "failed": _said(e)}
            self._given = None
            to = package.version or "a version its README does not state"
            log.info("EldenNet's reader in the devkit folder is now %s (before: %s)", own(to), own(was or "none"))
            return 200, {**self.view(), "done": "The devkit folder now holds %s. DataPiler uses it from the next "
                                                "reading on: no restart is needed." % to}

    # ------------------------------------------------------------------------------------------------ the folder

    def _target(self) -> Path:
        """The folder the package's files go into: the reader's, or the package's own folder inside the one Settings
        names. Raises DevkitError when there is none, or when it is the game's."""
        s = self._settings()
        d = (s.devkit_dir or "").strip()
        if not d:
            raise DevkitError(NOT_SET)
        folder = Path(d)
        if not folder.is_absolute() or not folder.is_dir():
            raise DevkitError("the EldenNet devkit folder in Settings is not a folder on this PC: choose one there")
        here = devkit_text.there(d)
        target = here.parent if here is not None else folder / FOLDER
        if s.game_dir and dirs.inside_text(str(target.resolve()), str(Path(s.game_dir).resolve())):
            raise DevkitError("the EldenNet devkit folder lies in the game's folder, where DataPiler never writes: "
                              "choose another in Settings")
        return target

    def _write(self, target: Path, package: Package) -> None:
        """Every file of the package, SHA256SUMS last, so that a folder cut off half way is refused at the next reading
        and never used. Raises DevkitError, with the files as they were wherever they could be put back."""
        made = not target.exists()
        before: dict[str, bytes | None] = {}
        try:
            target.mkdir(exist_ok=True)
            for name in sorted(package.files, key=lambda n: (n == SUMS, n == LIBRARY, n)):
                try:
                    before[name] = fileio.read_limited(target / name, LIBRARY_MAX)
                except FileNotFoundError:
                    before[name] = None
                if before[name] != package.files[name]:
                    fileio.write_atomic(target / name, package.files[name])
            if devkit_text.locate(self._settings().devkit_dir).path != target / LIBRARY:
                raise DevkitError("DataPiler would not find the reader it wrote")
        except (OSError, fileio.TooLarge, DevkitError) as e:
            why = str(e.why) if isinstance(e, DevkitError) else str(logbook.why(e))
            if isinstance(e, PermissionError):
                why += ", so another program may be using the file, or the folder is protected"
            raise DevkitError("the devkit's files could not be written (%s). %s" % (
                why, "Every file is as it was" if self._undo(target, before, made) else
                "Some of the old files could not be put back: unzip the package there by hand")) from None

    @staticmethod
    def _undo(target: Path, before: dict[str, bytes | None], made: bool) -> bool:
        whole = True
        for name, data in before.items():
            try:
                if data is None:
                    (target / name).unlink(missing_ok=True)
                elif fileio.read_limited(target / name, LIBRARY_MAX) != data:
                    fileio.write_atomic(target / name, data)
            except (OSError, fileio.TooLarge):
                whole = False
        if made:
            try:
                target.rmdir()
            except OSError:
                pass
        return whole
