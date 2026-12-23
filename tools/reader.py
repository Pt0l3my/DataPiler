#!/usr/bin/env python3
"""Puts EldenNet's reader into a release of DataPiler (DP45; settled S120).

    python3 -I tools/reader.py <EldenNet-Devkit-Library.zip> <unpacked DataPiler folder>

It checks the package whole: one folder of plain files, each as the package's SHA256SUMS lists it, and an interface that
this DataPiler knows. Then it writes the files into <folder>/reader/EldenNet-Devkit-Library, where datapiler/devkit_text.py
looks for them. Run it before tools/manifest.py, so that the release's manifest lists them too. The package is built from
EldenNet's repository (tools/spikepkg/build.py library) and is never committed here. Exit code 2, with nothing written,
when something is wrong. Standard library only."""

from __future__ import annotations

import re
import stat
import sys
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from datapiler import devkit, devkit_text, fileio                                   # noqa: E402
from datapiler.devkit import SUMS, SUMS_MAX, DevkitError                             # noqa: E402
from datapiler.devkit_text import FOLDER, LIBRARY, LIBRARY_MAX, README, README_MAX   # noqa: E402

ENTRIES_MAX = 32
_NAME_RX = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,98}[A-Za-z0-9])?")
_RESERVED_RX = re.compile(r"(?i)(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?")
_INTERFACE_RX = re.compile(rb"Its interface is number (\d{1,6})\.")


@dataclass(frozen=True)
class Package:
    """The reader's package, checked: its files by name, SHA256SUMS among them."""
    files: dict[str, bytes]
    version: str


def open_package(path: Path) -> Package:
    """The package in the zip, whole by its own list, for this DataPiler. Raises DevkitError."""
    try:
        with zipfile.ZipFile(path) as zf:
            files = _files(zf)
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError, OSError, ValueError):
        raise DevkitError("the file is damaged, or not a zip") from None
    if SUMS not in files or len(files[SUMS]) > SUMS_MAX:
        raise DevkitError("the zip has no %s that DataPiler can read" % SUMS)
    listed = devkit.sums(files[SUMS])
    if set(listed) != set(files) - {SUMS}:
        raise DevkitError("%s does not list exactly the files in the zip" % SUMS)
    if any(fileio.sha256_bytes(files[n]) != sha for n, sha in listed.items()):
        raise DevkitError("a file in the zip does not match its line in %s" % SUMS)
    readme = files.get(README, b"")
    version, interface = devkit_text.package_version(readme), _INTERFACE_RX.search(readme)
    if version is None or interface is None:
        raise DevkitError("%s does not state the package's version and its interface" % README)
    if int(interface.group(1)) != devkit_text.ABI:
        raise DevkitError("the reader's interface is %d, and this DataPiler knows %d" % (int(interface.group(1)),
                                                                                         devkit_text.ABI))
    return Package(files, version)


def _files(zf: zipfile.ZipFile) -> dict[str, bytes]:
    entries = zf.infolist()
    if "%s/%s" % (FOLDER, LIBRARY) not in {zi.filename for zi in entries}:
        raise DevkitError("this is not EldenNet's reader package: it holds no %s/%s" % (FOLDER, LIBRARY))
    if len(entries) > ENTRIES_MAX:
        raise DevkitError("the zip holds more files than the reader's package does")
    files: dict[str, bytes] = {}
    room = LIBRARY_MAX + README_MAX
    for zi in entries:
        if zi.filename == FOLDER + "/":
            continue
        folder, _, name = zi.filename.partition("/")
        if folder != FOLDER or _NAME_RX.fullmatch(name) is None or _RESERVED_RX.fullmatch(name) is not None:
            raise DevkitError("the zip holds something outside the package's one folder, or a name DataPiler does not "
                              "write")
        if stat.S_IFMT(zi.external_attr >> 16) not in (0, stat.S_IFREG):
            raise DevkitError("the zip holds a link, which the reader's package never does")
        if name.lower() in {n.lower() for n in files}:
            raise DevkitError("the zip holds a file twice")
        room -= zi.file_size
        if room < 0:
            raise DevkitError("the zip's files are larger than the reader's package can be")
        files[name] = zf.read(zi)
    return files


def put(package: Package, release: Path) -> Path:
    """The package's files in the release's folder. Raises DevkitError when it isn't one, or has a reader already."""
    if not (release / "datapiler" / "__init__.py").is_file():
        raise DevkitError("that folder is no unpacked DataPiler")
    target = release / devkit_text.OWN.relative_to(devkit_text.OWN.parents[1])
    if target.parent.exists():
        raise DevkitError("that folder has a reader already")
    target.mkdir(parents=True)
    for name, data in package.files.items():
        (target / name).write_bytes(data)
    return target


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        print("usage: reader.py <EldenNet-Devkit-Library.zip> <unpacked DataPiler folder>", file=sys.stderr)
        return 2
    try:
        package = open_package(Path(args[0]))
        put(package, Path(args[1]))
    except (DevkitError, OSError) as e:
        print("reader.py: %s" % (e.why if isinstance(e, DevkitError) else type(e).__name__), file=sys.stderr)
        return 2
    print("EldenNet's reader %s: %d files, interface %d" % (package.version, len(package.files), devkit_text.ABI))
    return 0


if __name__ == "__main__":
    sys.exit(main())
