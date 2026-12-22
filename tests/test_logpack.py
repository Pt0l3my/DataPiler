"""Save logs (settled S104): what goes into the file, which lines stay out and how that shows, the newest first up to a
limit, and that nothing but DataPiler's own logs is taken. Every text and name is invented."""

import _repo  # noqa: F401

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from datapiler import logpack, paths, sevenzip

AT = 1_766_000_000.0


def line(n: int, said: str, src: str = "job") -> str:
    return "2026-12-22 18:50:%02d.123  INFO   %-8s %s" % (n % 60, src, said)


def check(text: str) -> "str | None":
    return logpack.GAME if "Quillon" in text else logpack.OWNER if "C:\\" in text else None


class LogPackTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p = paths.resolve(Path(self.tmp.name) / "DataPiler", "workspace", "share")
        paths.ensure(self.p)

    def put(self, name: str, *lines: str, at: float = AT) -> None:
        f = self.p.logs / name
        f.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.utime(f, (at, at))

    def make(self, about=("DataPiler",)) -> tuple[logpack.Pack, dict[str, str]]:
        pack = logpack.make(self.p, about, check, at=AT)
        got: dict[str, bytes] = {}
        f = Path(self.tmp.name) / "x.7z"
        f.write_bytes(pack.data)
        names = [n for n, _ in sevenzip.check([f], sink=lambda n, b: got.__setitem__(n, got.get(n, b"") + b))]
        self.assertEqual(pack.files, len(names))
        self.assertEqual({n.partition("/")[0] + ".7z" for n in names}, {pack.name})
        return pack, {n.partition("/")[2]: got.get(n, b"").decode("utf-8") for n in names}

    def test_what_goes_in_and_what_stays_out(self):
        self.put("datapiler.log", line(3, "three"), "", "a line of another form")
        self.put("datapiler.log.1", line(2, "two"))
        self.put("datapiler.log.2", line(1, "one"))
        self.put("update.log", "2026-12-22 18:00:00 from C:\\x", "2026-12-22 18:00:01 done")
        self.put("notes.txt", "not a log")
        self.put("jobs/en-0900-x.log", line(3, "read by Quillon"), line(4, "read by Quillon"), line(5, "in C:\\x"), line(6, "ok"))
        self.put("jobs/Not A Job.log", line(1, "no"))
        pack, got = self.make()
        self.assertEqual(list(got), ["about.txt", "logs/datapiler.log", "logs/datapiler.log.1", "logs/datapiler.log.2",
                                     "logs/update.log", "logs/jobs/en-0900-x.log"])
        self.assertEqual(got["logs/datapiler.log"], line(3, "three") + "\na line of another form\n")
        self.assertEqual(got["logs/jobs/en-0900-x.log"].splitlines(), [
            line(3, logpack.WHY[logpack.GAME]), line(4, logpack.WHY[logpack.GAME]), line(5, logpack.WHY[logpack.OWNER]),
            line(6, "ok")])
        self.assertEqual(got["logs/update.log"], logpack.WHY[logpack.OWNER] + "\n2026-12-22 18:00:01 done\n")
        self.assertEqual((pack.lines, pack.left_out, pack.cut), (10, {"3": 2, "4": 2}, False))
        self.assertIn("Lines in the logs: 10, left out 2 for a name of the game's and 2 for", got["about.txt"])
        self.assertEqual(list(self.p.workspace.glob(".logs-*")), [])

    def test_about_is_checked_as_the_logs_are(self):
        _, got = self.make(["DataPiler", "", "  a job: Quillon", "  folder C:\\x"])
        self.assertEqual(got["about.txt"].splitlines()[:4], ["DataPiler", "", logpack.WHY["3"], logpack.WHY["4"]])

    def test_no_logs_at_all_still_gives_the_page(self):
        pack, got = self.make()
        self.assertEqual((list(got), pack.lines), (["about.txt"], 0))

    def test_the_newest_lines_go_first_when_there_are_too_many(self):
        self.put("datapiler.log", *(line(n, "new %02d" % n) for n in range(20)))
        self.put("datapiler.log.1", *(line(n, "old %02d" % n) for n in range(20)))
        for n in range(4):
            self.put("jobs/en-090%d.log" % n, line(1, "job"), at=AT + n)
        size = len(line(0, "new 00")) + 1
        with mock.patch.object(logpack, "MAX_MAIN", 25 * size + 3), mock.patch.object(logpack, "MAX_JOB_FILES", 2):
            pack, got = self.make()
        self.assertTrue(pack.cut)
        self.assertEqual(len(got["logs/datapiler.log"].splitlines()), 20)
        self.assertEqual(got["logs/datapiler.log.1"].splitlines(), [line(n, "old %02d" % n) for n in range(15, 20)])
        self.assertEqual([n for n in got if "jobs" in n], ["logs/jobs/en-0903.log", "logs/jobs/en-0902.log"])
        self.assertIn("older lines stayed out", got["about.txt"])

    def test_a_long_line_is_cut_and_odd_bytes_do_no_harm(self):
        (self.p.logs / "datapiler.log").write_bytes(line(1, "x" * 9000).encode() + b"\n\xff\xfe\x00 odd\n")
        _, got = self.make()
        first, second = got["logs/datapiler.log"].split("\n")[:2]
        self.assertTrue(first.endswith("x (cut)") and len(first) < 4100)
        self.assertIn("odd", second)


if __name__ == "__main__":
    unittest.main()
