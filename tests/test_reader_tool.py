"""tools/reader.py (DP45, S120): EldenNet's reader package checked, and put into a release of DataPiler."""

import _repo  # noqa: F401

import contextlib
import hashlib
import importlib.util
import io
import stat
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from datapiler import devkit_text

_spec = importlib.util.spec_from_file_location("reader_tool", str(Path(_repo.ROOT) / "tools" / "reader.py"))
tool = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = tool
_spec.loader.exec_module(tool)

FOLDER, LIBRARY, SUMS, README = devkit_text.FOLDER, devkit_text.LIBRARY, devkit_text.SUMS, devkit_text.README
TITLE = "EldenNet's devkit, the reader for DataPiler (package %s)\n====\nIts interface is number %s.\n"


def files(label="0.1.0-devkit.6", interface=devkit_text.ABI, library=b"MZ the reader, invented") -> dict[str, bytes]:
    out = {LIBRARY: library, "LICENSE.txt": b"a licence", README: (TITLE % (label, interface)).encode()}
    return {**out, SUMS: sums(out)}


def sums(of: dict[str, bytes]) -> bytes:
    return "".join("%s  %s\n" % (hashlib.sha256(b).hexdigest(), n) for n, b in of.items() if n != SUMS).encode()


def pack(of: dict[str, bytes], folder=FOLDER + "/", more=()) -> bytes:
    f = io.BytesIO()
    with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as zf:
        for n, b in [(folder + n, b) for n, b in of.items()] + list(more):
            zf.writestr(n, b)
    return f.getvalue()


class ReaderTool(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.base = Path(t.name).resolve()
        self.release = self.base / "DataPiler"
        (self.release / "datapiler").mkdir(parents=True)
        (self.release / "datapiler" / "__init__.py").write_bytes(b"")

    def run_tool(self, raw: bytes, release: Path | None = None) -> tuple[int, str]:
        (self.base / "reader.zip").write_bytes(raw)
        said = io.StringIO()
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            code = tool.main([str(self.base / "reader.zip"), str(release or self.release)])
        return code, said.getvalue()

    def test_the_package_lands_where_datapiler_looks(self):
        code, said = self.run_tool(pack(files()))
        self.assertEqual((code, said), (0, "EldenNet's reader 0.1.0-devkit.6: 4 files, interface %d\n" % devkit_text.ABI))
        there = self.release / devkit_text.OWN.relative_to(_repo.ROOT)
        self.assertEqual(there, self.release / "reader" / FOLDER)
        self.assertEqual({p.name: p.read_bytes() for p in there.iterdir()}, files())
        code, said = self.run_tool(pack(files()))
        self.assertEqual((code, "has a reader already" in said), (2, True))

    def test_a_folder_that_is_no_datapiler(self):
        code, said = self.run_tool(pack(files()), self.base)
        self.assertEqual((code, "is no unpacked DataPiler" in said), (2, True))
        self.assertFalse((self.base / "reader").exists())

    def test_what_is_refused_and_writes_nothing(self):
        good = files()
        link = zipfile.ZipInfo(FOLDER + "/link.txt")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        bare = {n: b for n, b in good.items() if n != SUMS}
        untold = {**bare, README: b"no title"}
        for raw, why in (
                (b"PK not a zip", "not a zip"),
                (pack({"a.txt": b"a"}, "x/"), "not EldenNet's reader package"),
                (pack({**good, LIBRARY: b"changed"}), "does not match its line"),
                (pack({**good, "more.txt": b"unlisted"}), "does not list exactly"),
                (pack({n: b for n, b in good.items() if n != "LICENSE.txt"}), "does not list exactly"),
                (pack(bare), "has no SHA256SUMS"),
                (pack({**untold, SUMS: sums(untold)}), "does not state the package's version"),
                (pack(files(interface=devkit_text.ABI + 1)), "and this DataPiler knows %d" % devkit_text.ABI),
                (pack(good, more=[("../evil.txt", b"x")]), "outside the package's one folder"),
                (pack(good, more=[(FOLDER + "/../evil.txt", b"x")]), "outside the package's one folder"),
                (pack(good, more=[(FOLDER + "/sub/a.txt", b"x")]), "outside the package's one folder"),
                (pack(good, more=[(FOLDER + "/c:evil.txt", b"x")]), "outside the package's one folder"),
                (pack(good, more=[(FOLDER + "/nul.txt", b"x")]), "outside the package's one folder"),
                (pack(good, more=[(FOLDER + "/dot.", b"x")]), "outside the package's one folder"),
                (pack(good, more=[(link, b"/etc/passwd")]), "holds a link"),
                (pack(good, more=[(FOLDER + "/license.TXT", b"a licence")]), "holds a file twice"),
                (pack(good, more=[(FOLDER + "/%d.txt" % i, b"") for i in range(40)]), "more files than")):
            with self.subTest(why):
                code, said = self.run_tool(raw)
                self.assertEqual(code, 2)
                self.assertIn(why, said)
                self.assertFalse((self.release / "reader").exists())


if __name__ == "__main__":
    unittest.main()
