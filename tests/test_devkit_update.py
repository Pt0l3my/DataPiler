"""The Update pop-up's second box (DP41, S105): EldenNet's reader package checked, and put into the devkit folder."""

import _repo  # noqa: F401

import base64
import hashlib
import io
import stat
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from datapiler import devkit_text, devkit_update, fileio, server
from datapiler.devkit_update import README, DevkitFolder

FOLDER, LIBRARY, SUMS = devkit_text.FOLDER, devkit_text.LIBRARY, devkit_text.SUMS


def files(label="0.1.0-devkit.6", library=b"MZ the reader, invented") -> dict[str, bytes]:
    out = {LIBRARY: library, "LICENSE.txt": b"a licence",
           README: b"EldenNet's devkit, the reader for DataPiler (package %s)\n====\n" % label.encode()}
    return {**out, SUMS: sums(out)}


def sums(of: dict[str, bytes]) -> bytes:
    return "".join("%s  %s\n" % (hashlib.sha256(b).hexdigest(), n) for n, b in of.items() if n != SUMS).encode()


def pack(of: dict[str, bytes], folder=FOLDER + "/", more=()) -> bytes:
    f = io.BytesIO()
    with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as zf:
        for n, b in [(folder + n, b) for n, b in of.items()] + list(more):
            zf.writestr(n, b)
    return f.getvalue()


class DevkitFolderTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.base = Path(t.name).resolve()
        self.kit = self.base / "kit"
        self.kit.mkdir()
        self.running = None
        self.settings = types.SimpleNamespace(devkit_dir=str(self.kit), game_dir="", mask_paths=False)
        self.box = DevkitFolder(lambda: self.settings, lambda: self.running)

    def give(self, raw: bytes, name="EldenNet-Devkit-Library.zip") -> dict:
        code, v = self.box.from_file({"name": name, "data": base64.b64encode(raw).decode()})
        self.assertEqual(code, 200, v)
        return v

    def press(self, action="install") -> dict:
        code, v = self.box.press({"action": action})
        self.assertEqual(code, 200, v)
        return v

    def put(self, folder: Path, of: dict[str, bytes]) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        for n, b in of.items():
            (folder / n).write_bytes(b)

    def held(self, folder: Path) -> dict[str, bytes]:
        return {p.name: p.read_bytes() for p in folder.iterdir()} if folder.is_dir() else {}

    def test_the_reader_in_the_folder_is_replaced_and_nothing_else_is_touched(self):
        self.put(self.kit, {**files("0.1.0-devkit.5", b"the old one"), "my notes.txt": b"mine"})
        raw = pack(files())
        v = self.give(raw)
        self.assertEqual((v["now"], v["whole"], v["failed"]), ("0.1.0-devkit.5", True, None))
        self.assertEqual(v["file"], {"name": "EldenNet-Devkit-Library.zip", "size": len(raw),
                                     "sha256": hashlib.sha256(raw).hexdigest(), "version": "0.1.0-devkit.6"})
        self.assertEqual([c["ok"] for c in v["checks"]], [True, True])
        self.assertIn("newer than the one there (0.1.0-devkit.5)", v["checks"][1]["text"])
        self.assertEqual((self.kit / LIBRARY).read_bytes(), b"the old one")      # nothing before the press
        self.assertEqual(self.box.view()["file"], v["file"])                     # and it waits for it
        v = self.press()
        self.assertIn("now holds 0.1.0-devkit.6", v["done"])
        self.assertEqual((v["now"], v["whole"], v["file"], v["failed"]), ("0.1.0-devkit.6", True, None, None))
        self.assertEqual(self.held(self.kit), {**files(), "my notes.txt": b"mine"})
        self.assertIsNone(self.box.view()["done"])                               # told once
        self.assertEqual(self.box.press({"action": "install"})[0], 400)          # and not twice

    def test_the_packages_own_folder_inside_the_one_set(self):
        self.put(self.kit / FOLDER, files("0.1.0-devkit.5", b"the old one"))
        self.give(pack(files()))
        self.press()
        self.assertEqual(self.held(self.kit / FOLDER), files())
        self.assertEqual([p.name for p in self.kit.iterdir()], [FOLDER])

    def test_a_folder_without_a_reader_gets_the_packages_folder(self):
        self.put(self.kit, {"eldennet-engine.exe": b"the tool", SUMS: b"its own list"})      # DP36's package
        self.assertFalse(self.box.view()["there"])
        self.give(pack(files()))
        self.assertTrue(self.press()["whole"])
        self.assertEqual(self.held(self.kit / FOLDER), files())
        self.assertEqual((self.kit / SUMS).read_bytes(), b"its own list")

    def test_a_reader_that_is_not_whole_is_mended(self):
        self.put(self.kit, {**files(), LIBRARY: b"cut off"})
        self.assertFalse(self.box.view()["whole"])
        self.assertIn("puts its files back", self.give(pack(files()))["checks"][1]["text"])
        self.assertTrue(self.press()["whole"])

    def test_an_older_one_is_told_and_allowed(self):
        self.put(self.kit, files("0.1.0-devkit.12"))
        v = self.give(pack(files()))
        self.assertEqual(v["checks"][1]["ok"], "warn")
        self.assertIn("older than the one there (0.1.0-devkit.12)", v["checks"][1]["text"])
        self.assertEqual(self.press()["now"], "0.1.0-devkit.6")

    def test_versions(self):
        key = lambda s: devkit_update.version_of(b"x (package %s)\n" % s)[1]
        self.assertLess(key(b"0.1.0-devkit.9"), key(b"0.1.0-devkit.10"))
        self.assertLess(key(b"0.1.0-devkit.10"), key(b"0.1.0"))
        self.assertLess(key(b"0.1.0"), key(b"0.1.1-devkit.1"))
        self.assertEqual(devkit_update.version_of(b"no title"), (None, None))
        v = self.give(pack({**(f := {**files(), README: b"none"}), SUMS: sums(f)}))
        self.assertEqual((v["file"]["version"], v["checks"][1]["ok"]), (None, "warn"))

    def test_what_is_refused_and_leaves_nothing(self):
        good = files()
        link = zipfile.ZipInfo(FOLDER + "/link.txt")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        without = {n: b for n, b in good.items() if n != "LICENSE.txt"}
        twice = pack(good, more=[(FOLDER + "/license.TXT", b"a licence")])
        for raw, why in (
                (b"PK not a zip", "not a zip"),
                (pack({"datapiler/__init__.py": b"VERSION"}, "DataPiler/"), "goes on the DataPiler box"),
                (pack({"eldennet-engine.exe": b"MZ", SUMS: b""}, "EldenNet-Devkit-Map/"), "another of EldenNet's"),
                (pack({"a.txt": b"a"}, "x/"), "not EldenNet's reader package"),
                (pack({**good, LIBRARY: b"changed"}), "does not match its line"),
                (pack({**good, "more.txt": b"unlisted"}), "does not list exactly"),
                (pack(without), "does not list exactly"),
                (pack({n: b for n, b in good.items() if n != SUMS}), "has no SHA256SUMS"),
                (pack(good, more=[("../evil.txt", b"x")]), "outside the package's one folder"),
                (pack(good, more=[(FOLDER + "/../evil.txt", b"x")]), "outside the package's one folder"),
                (pack(good, more=[(FOLDER + "/sub/a.txt", b"x")]), "outside the package's one folder"),
                (pack(good, more=[(FOLDER + "/c:evil.txt", b"x")]), "outside the package's one folder"),
                (pack(good, more=[(FOLDER + "/nul.txt", b"x")]), "outside the package's one folder"),
                (pack(good, more=[(FOLDER + "/dot.", b"x")]), "outside the package's one folder"),
                (pack(good, more=[(link, b"/etc/passwd")]), "holds a link"),
                (twice, "holds a file twice"),
                (pack(good, more=[(FOLDER + "/%d.txt" % i, b"") for i in range(40)]), "more files than")):
            with self.subTest(why):
                v = self.give(raw)
                self.assertIn(why, v["failed"])
                self.assertIsNone(v["file"])
                self.assertEqual(self.box.press({"action": "install"})[0], 400)
        with mock.patch.object(devkit_update, "LIBRARY_MAX", 10), mock.patch.object(devkit_update, "README_MAX", 10):
            self.assertIn("larger than", self.give(pack(good))["failed"])
        self.assertEqual(self.held(self.kit), {})
        self.assertEqual([p.name for p in self.base.iterdir()], ["kit"])

    def test_a_refused_file_takes_the_place_of_the_one_before(self):
        self.give(pack(files()))
        self.assertIsNone(self.give(b"no zip")["file"])
        self.give(pack(files()))
        self.assertIsNone(self.press("discard")["file"])
        self.assertEqual(self.held(self.kit), {})

    def test_the_folder_must_be_set_there_and_outside_the_game(self):
        for folder, why in (("", "is not set"), (str(self.base / "none"), "is not a folder on this PC")):
            self.settings.devkit_dir = folder
            self.assertIn(why, self.give(pack(files()))["failed"])
        self.settings.devkit_dir = str(self.kit)
        self.give(pack(files()))
        self.settings.game_dir = str(self.base)                  # changed between the check and the press
        self.assertIn("in the game's folder", self.press()["failed"])
        self.assertEqual(self.held(self.kit), {})

    def test_not_while_something_runs(self):
        self.give(pack(files()))
        self.running = {"kind": "extract", "id": "game_text", "title": "Game text"}
        v = self.press()
        self.assertEqual(v["failed"], devkit_update.BUSY)
        self.assertIsNotNone(v["file"])                          # it still waits
        self.running = None
        self.assertIsNotNone(self.press()["done"])

    def test_a_write_that_fails_puts_every_file_back(self):
        old = files("0.1.0-devkit.5", b"the old one")
        real = fileio.write_atomic
        for folder, before in ((self.kit, old), (self.kit / FOLDER, {})):
            for stop in (LIBRARY, SUMS):
                with self.subTest(stop=stop, there=bool(before)):
                    for p in self.kit.iterdir():
                        p.unlink()
                    self.put(self.kit, before)

                    def held_open(path, data):
                        if path.name == stop and data == files()[stop]:
                            raise PermissionError(13, "in use")
                        real(path, data)

                    self.give(pack(files()))
                    with mock.patch.object(fileio, "write_atomic", held_open):
                        v = self.press()
                    self.assertIn("Every file is as it was", v["failed"])
                    self.assertIn("another program may be using the file", v["failed"])
                    self.assertEqual(self.held(folder), before)
                    self.assertEqual(folder.exists(), bool(before))
                    self.assertIsNotNone(v["file"])

    def test_one_that_cannot_be_put_back_is_said(self):
        self.put(self.kit, files("0.1.0-devkit.5", b"the old one"))
        real = fileio.write_atomic
        calls = []

        def twice(path, data):
            calls.append(path.name)
            if len(calls) > 1:
                raise OSError(28, "full")
            real(path, data)

        self.give(pack(files()))
        with mock.patch.object(fileio, "write_atomic", twice):
            self.assertIn("could not be put back", self.press()["failed"])

    def test_bodies(self):
        for body in ({}, {"name": "a.zip"}, {"name": "a.txt", "data": ""}, {"name": "a/b.zip", "data": ""},
                     {"name": "a.zip", "data": "!"}, {"name": "a.zip", "data": 1}, {"name": "a.zip", "data": "", "x": 1}, []):
            self.assertEqual(self.box.from_file(body)[0], 400, body)
        for body in ({}, {"action": "run"}, {"action": "install", "x": 1}, []):
            self.assertEqual(self.box.press(body)[0], 400, body)
        self.assertLess((devkit_update.ZIP_MAX + 2) // 3 * 4 + 1000, server.DEVKIT_FILE_MAX)

    def test_the_log_holds_no_file_name_and_no_folder(self):
        with mock.patch.object(devkit_update, "log") as log:
            self.give(pack(files()), name="secret name.zip")
            self.press()
            self.give(b"none", name="secret name.zip")
        said = " ".join(str(a) for c in log.mock_calls for a in c.args)
        self.assertIn("0.1.0-devkit.6", said)
        self.assertNotIn("secret", said)
        self.assertNotIn(str(self.base), said)


if __name__ == "__main__":
    unittest.main()
