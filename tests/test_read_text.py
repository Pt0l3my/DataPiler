"""read_text and Extract's Game text row (DP39, settled S101): the game's text through EldenNet's reader. The helper
process is DataPiler's own; the library in it is a stand-in (reader_standin.py) with invented texts. Covered: the
newest layer of each binder goes into the text database; an import from Smithbox gives way only when every text
agrees; the share file holds counts and no text reaches it or a log line; the disclosure is asked before the first
reading; a library that is missing, changed, too new, broken or gone in the middle fails the row and nothing else."""

import _repo  # noqa: F401

import json
import os
import struct
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

import test_runner as tr
from datapiler import catalogue, devkit, devkit_text, fileio, jobs, logbook, runner, textdb
from datapiler.game import GameRunning
from test_probe_exe import wait_for

STAND_IN = os.path.join(_repo.ROOT, "tests", "reader_standin.py")
NAMES = {"18": {"9000000": "Quillon Marrowgate", "9000001": "[ERROR]", "9000002": None, "9000003": ""},
         "428": {"9000004": "Lamplighter Serevan\nof the  Ashgrove", "-1": "Ünderfell Vexley"}}
MENUS = {"1": {"9500000": "Thornmere greets no one."}}
WORDS = ("Quillon", "Marrowgate", "Lamplighter", "Serevan", "Ashgrove", "Vexley", "Thornmere")
SHARE = "extract-game_text.json"


def export(tables: dict, container: str = "item_dlc02") -> dict:
    """The same texts as Smithbox exports them, each wrapper with a label of its own."""
    return {"Name": container, "SourceContainer": container, "FmgWrappers": [
        {"Name": "Label%s" % t, "ID": int(t), "Fmg": {"Name": "x", "Entries": [
            {"ID": int(n), "Text": text} for n, text in numbers.items()]}} for t, numbers in tables.items()]}


class ReaderBase(tr.RunnerBase):
    """An invented game folder and EldenNet's reader, whose library is the stand-in."""

    def setUp(self):
        super().setUp()
        self.db.remove("item", "engus")
        root = self.p.root
        self.game_dir = root / "Invented Gäme" / "Game"
        self.game_dir.mkdir(parents=True)
        (self.game_dir / "eldenring.exe").write_bytes(b"MZ invented")
        self.kit = root / "Invented Reader"
        self.kit.mkdir()
        self.put_library()
        self.plan_file = root / "plan.json"
        self.plan({"tables": {"0/2": NAMES, "1/2": MENUS}})
        r = runner.Runner(lambda: self.p, self.link, self.db, self.guard, lambda: self.provenance(),
                          lambda: GameRunning(self.game_running, None), lambda: "engus",
                          game_dir=lambda: str(self.game_dir), devkit_dir=lambda: str(self.kit),
                          devkit_helper=self.helper)
        self.runners.append(r)
        self.r = r
        self.link.state = "off"                       # the row needs no Smithbox

    def helper(self) -> list[str]:
        return [sys.executable, "-I", STAND_IN, str(devkit_text.HELPER), str(self.plan_file)]

    def put_library(self, folder: Path | None = None, body: bytes = b"MZ an invented library") -> None:
        folder = folder or self.kit
        folder.mkdir(exist_ok=True)
        (folder / devkit_text.LIBRARY).write_bytes(body)
        (folder / devkit.SUMS).write_text("%s  %s\n" % (fileio.sha256_file(folder / devkit_text.LIBRARY),
                                                        devkit_text.LIBRARY), encoding="ascii")

    def plan(self, plan: dict) -> None:
        self.plan_file.write_text(json.dumps(plan), encoding="utf-8")


class ReadTextTest(ReaderBase):
    def row(self) -> dict:
        return next(x for x in self.r.extract_state()["rows"] if x["id"] == "game_text")

    def run_row(self, state: str = "done") -> dict:
        self.assertEqual(self.r.run_extract(["game_text"], confirm_devkit=True), {"ok": True})
        self.assertTrue(wait_for(lambda: self.row()["state"] in ("done", "failed", "cancelled")))
        row = self.row()
        self.assertEqual(row["state"], state, row)
        return row

    def share(self) -> list[dict]:
        t = json.loads((self.p.share / SHARE).read_text(encoding="utf-8"))["tables"][0]
        return [dict(zip([c["name"] for c in t["columns"]], r)) for r in t["rows"]]

    # ---- a reading

    def test_the_texts_go_into_the_database_and_counts_into_the_share_file(self):
        _, seq = logbook.lines_after(0, limit=0)
        row = self.run_row()
        self.assertEqual((row["result"]["count"], row["result"]["unit"]), (4, "texts"))
        self.assertNotIn("note", row["result"])
        got = {(c["container"], c["entries"], c["skipped"], c["source"]) for c in self.db.containers()}
        self.assertEqual(got, {("item_dlc02", 3, 1, "game"), ("menu_dlc02", 1, 0, "game")})
        self.assertEqual(self.db.tables("item_dlc02", "engus"), {
            18: {9000000: "Quillon Marrowgate"},
            428: {9000004: "Lamplighter Serevan\nof the  Ashgrove", -1: "Ünderfell Vexley"}})
        # every step on names finds them where Smithbox's export has them
        sets = {"character_names": tuple((c, w) for c in textdb.LEAD_CONTAINERS
                                         for w in textdb.LEADS["character_names"])}
        with mock.patch.dict(textdb.TEXT_SETS, sets):
            self.assertEqual(self.db.names("character_names", "engus"), {
                9000000: "Quillon Marrowgate", 9000004: "Lamplighter Serevan\nof the  Ashgrove", -1: "Ünderfell Vexley"})
        self.assertEqual(self.share(), [
            {"binder": 0, "layer": 2, "table": 18, "numbers": 4, "texts": 1, "before": -1, "same": 0, "spaced": 0,
             "other": 0, "only_now": 0, "only_before": 0, "kept": True},
            {"binder": 0, "layer": 2, "table": 428, "numbers": 2, "texts": 2, "before": -1, "same": 0, "spaced": 0,
             "other": 0, "only_now": 0, "only_before": 0, "kept": True},
            {"binder": 1, "layer": 2, "table": 1, "numbers": 1, "texts": 1, "before": -1, "same": 0, "spaced": 0,
             "other": 0, "only_now": 0, "only_before": 0, "kept": True}])
        said = "\n".join(x["msg"] for x in logbook.lines_after(seq)[0]) + (self.p.share / SHARE).read_text("utf-8")
        for word in WORDS + ("Invented Gäme", "Invented Reader", str(self.p.root)):
            self.assertNotIn(word, said)
        self.assertIn("game version v%s; 2 of 3 archives opened" % ".".join("9876"), said)

    def test_the_texts_are_in_even_when_the_counts_cannot_be_shared(self):
        from datapiler.status import ProvenanceMissing

        def missing():
            raise ProvenanceMissing("Smithbox's build is not known")

        self.provenance = missing
        self.assertEqual(self.run_row("failed")["error"], "the texts are read, but the file with their counts was not "
                         "written: the provenance block is not complete: Smithbox's build is not known")
        self.assertTrue(self.db.has("item_dlc02", "engus"))

    def test_the_game_may_run_and_smithbox_may_not(self):
        self.game_running = True
        self.run_row()

    def test_a_smithbox_export_with_the_same_texts_gives_way(self):
        same = json.loads(json.dumps(NAMES))
        same["428"]["9000004"] = "Lamplighter Serevan\r\nof the Ashgrove "       # but for spaces and line ends
        self.db.import_export(export(same), container="item_dlc02", language="engus", sha256="a" * 64)
        row = self.run_row()
        self.assertNotIn("note", row["result"])
        self.assertEqual(self.db.source("item_dlc02", "engus"), "game")
        self.assertEqual(self.db.tables("item_dlc02", "engus")[428][9000004], NAMES["428"]["9000004"])
        items = [r for r in self.share() if r["binder"] == 0]
        self.assertEqual([(r["table"], r["before"], r["same"], r["spaced"], r["kept"]) for r in items],
                         [(18, 1, 1, 0, True), (428, 2, 1, 1, True)])

    def test_a_smithbox_export_that_differs_stays(self):
        other = json.loads(json.dumps(NAMES))
        other["18"] = {"9000000": "Quillon Ashgrove", "9000005": "Serevan"}
        other["19"] = {"9100000": "Marrowgate"}
        self.db.import_export(export(other), container="item_dlc02", language="engus", sha256="a" * 64)
        before = self.db.tables("item_dlc02", "engus")
        row = self.run_row()
        self.assertEqual(row["result"]["note"],
                         "3 texts of item_dlc02 are not as in your Smithbox export, so that export stays in use")
        self.assertEqual(row["result"]["count"], 1)                       # the menus' text alone
        self.assertEqual(self.db.source("item_dlc02", "engus"), "smithbox")
        self.assertEqual(self.db.tables("item_dlc02", "engus"), before)
        self.assertEqual([(r["table"], r["texts"], r["before"], r["same"], r["other"], r["only_now"],
                           r["only_before"], r["kept"]) for r in self.share()],
                         [(18, 1, 2, 0, 1, 0, 1, False), (19, 0, 1, 0, 0, 0, 1, False),
                          (428, 2, 2, 2, 0, 0, 0, False), (1, 1, -1, 0, 0, 0, 0, True)])

    def test_a_later_reading_replaces_an_earlier_one_whatever_it_holds(self):
        self.run_row()
        self.plan({"tables": {"0/2": {"18": {"9000000": "Vexley"}}, "1/2": MENUS}})      # the game was updated
        self.assertNotIn("note", self.run_row()["result"])
        self.assertEqual(self.db.tables("item_dlc02", "engus"), {18: {9000000: "Vexley"}})
        self.assertEqual([(r["table"], r["other"], r["only_before"]) for r in self.share()],
                         [(18, 1, 0), (428, 0, 2), (1, 0, 0)])

    def test_without_the_expansion_the_newest_layer_there_is_read(self):
        self.plan({"tables": {"0/0": {"18": NAMES["18"]}, "1/1": MENUS, "1/0": {"1": {"1": "older"}}}})
        self.run_row()
        self.assertEqual({c["container"] for c in self.db.containers()}, {"item", "menu_dlc01"})

    def test_a_binder_with_a_refused_file_is_not_taken_over(self):
        self.plan({"tables": {"0/2": NAMES, "1/2": MENUS}, "refused": {"0/2": 2}})
        self.assertEqual(self.run_row()["result"]["note"],
                         "2 of the files in item_dlc02 could not be read, so its texts are not taken over")
        self.assertFalse(self.db.has("item_dlc02", "engus"))

    def test_many_long_texts_cross_the_pipe_whole(self):
        long = {str(n): ("Marrowgate ä%d " % n) * 2000 for n in range(60)}
        self.plan({"tables": {"0/2": {"18": long}}})
        self.run_row()
        self.assertEqual(self.db.tables("item_dlc02", "engus")[18], {int(n): t for n, t in long.items()})

    # ---- what stops it

    def why(self) -> str:
        why = self.run_row("failed")["error"]
        self.assertEqual(self.db.containers(), [])
        self.assertFalse((self.p.share / SHARE).exists())
        return why

    def test_a_reader_that_dies_in_the_middle(self):
        self.plan({"tables": {"0/2": NAMES}, "die_at": 9000002})
        self.assertEqual(self.why(), "EldenNet's reader stopped before it was done; DataPiler goes on without it")
        self.plan({"tables": {"0/2": NAMES}})
        self.run_row()                                                    # and the next run is a new one

    def test_what_the_reader_answers(self):
        for plan, words in (({"open": 8}, "found no key to the game's archives"),
                            ({"open": 2}, "another program keeps the game's files to itself"),
                            ({"oodle": 9, "answers": {"0/2": 9}}, "the game's own Oodle library"),
                            ({"abi": 1}, "do not fit together"),
                            ({}, "no text file for this language"),
                            ({"answers": {"0/2": 5}}, "is damaged"),
                            ({"tables": {"0/2": NAMES}, "answers": {"0/2": 4}}, "not in the form the devkit knows"),
                            ({"answers": {"1/2": 102}}, "a fault of its own (answer 102)")):
            with self.subTest(plan):
                self.plan(dict({"tables": {}}, **plan))
                self.assertIn(words, self.why())

    def test_what_the_helper_never_sends(self):
        def j(step: dict) -> bytes:
            data = json.dumps(step).encode()
            return struct.pack("<cI", b"J", len(data)) + data

        def t(*texts: tuple[int, int, bytes]) -> bytes:
            data = b"".join(struct.pack("<IiI", a, b, len(c)) + c for a, b, c in texts)
            return struct.pack("<cI", b"T", len(data)) + data

        opened = j({"step": "library", "abi": devkit_text.ABI}) + j({"step": "open", "answer": 0, "oodle": 0, "version": None,
                                                       "archives": 1, "usable": 1})
        begun = opened + j({"step": "begin", "binder": 0, "layer": 2})
        end = {"step": "end", "binder": 0, "layer": 2, "answer": 0, "refused": 0, "numbers": 1}
        for raw in (b"hello, this is no frame at all", struct.pack("<cI", b"J", 2 ** 31), j({"no": "step"}),
                    j({"step": "elsewhere"}), t((1, 1, b"x")), opened + t((1, 1, b"x")),
                    begun + t((1, 1, b"x"), (1, 1, b"y")), begun + t((1, 1, b"\xff")),
                    begun + struct.pack("<cIIiI", b"T", 12, 1, 1, 99), begun + j(end), begun + j(dict(end, layer=1)),
                    begun + j({"step": "done"}), opened + j({"step": "begin", "binder": 7, "layer": 0})):
            with self.subTest(raw[:60]):
                self.plan({"raw": raw.hex()})
                self.assertEqual(self.why(), "EldenNet's reader answered in a form DataPiler does not know")
        self.plan({"raw": (opened + j({"step": "fault", "what": "C:/x"})).hex()})
        self.assertEqual(self.why(), "EldenNet's reader could not be used (a fault)")

    def test_the_real_helper_reports_a_library_that_does_not_load(self):
        self.r.devkit_helper = devkit_text.command
        self.assertEqual(self.why(), devkit_text.NOT_LOADED)

    def test_cancel_and_the_time_limit_end_the_helper(self):
        self.plan({"tables": {"0/2": NAMES}, "sleep": 60})
        self.assertEqual(self.r.run_extract(["game_text"], confirm_devkit=True), {"ok": True})
        self.assertTrue(wait_for(lambda: self.row()["state"] == "running"))
        self.r.cancel_extract()
        self.assertTrue(wait_for(lambda: self.row()["state"] == "cancelled"))
        library = devkit_text.locate(str(self.kit))
        with self.assertRaises(devkit.Stopped) as e:
            devkit_text.read(library, self.game_dir / "eldenring.exe", "engus", cancel=threading.Event(), timeout=0.3,
                             launch=self.helper)
        self.assertEqual(e.exception.reason, "timeout")

    def test_a_library_that_is_not_the_packages(self):
        (self.kit / devkit_text.LIBRARY).write_bytes(b"MZ another")
        self.assertIn("does not match its line in SHA256SUMS", self.why())
        (self.kit / devkit.SUMS).unlink()
        self.assertIn("SHA256SUMS is not beside", self.why())
        (self.kit / devkit_text.LIBRARY).unlink()
        self.assertEqual(self.why(), devkit_text.MISSING)

    # ---- the row

    def test_the_package_may_be_a_folder_inside_the_one_in_settings(self):
        (self.kit / devkit_text.LIBRARY).unlink()
        self.assertEqual(self.row()["grey"], devkit_text.MISSING)
        self.put_library(self.kit / devkit_text.FOLDER)
        self.assertIsNone(self.row()["grey"])
        self.run_row()
        self.assertIsNone(devkit_text.there("a/relative/folder"))
        self.assertIsNone(devkit_text.there(""))

    def test_the_reader_that_came_with_datapiler_is_the_one_used(self):
        own = self.p.root / "reader" / devkit_text.FOLDER                # DP45 (S120)
        with mock.patch.object(devkit_text, "OWN", own):
            self.assertEqual(devkit_text.there(str(self.kit)), self.kit / devkit_text.LIBRARY)       # none came with it
            self.assertIsNone(devkit_text.version(str(self.kit)))
            own.mkdir(parents=True)
            self.put_library(own, b"MZ the one of the update")
            (own / devkit_text.README).write_bytes(b"The reader (package 0.1.0-devkit.15)\n====\n")
            self.assertEqual(devkit_text.locate(str(self.kit)).path, own / devkit_text.LIBRARY)
            self.assertEqual(devkit_text.locate("").path, own / devkit_text.LIBRARY)                 # no folder needed
            self.assertEqual(devkit_text.version(""), "0.1.0-devkit.15")
            self.run_row()
            # Taken away, it is said to be gone; an old one in the folder set isn't used in its place.
            (own / devkit_text.LIBRARY).unlink()
            self.assertEqual(self.row()["grey"], devkit_text.GONE)
            with self.assertRaises(devkit.DevkitError) as e:
                devkit_text.locate(str(self.kit))
            self.assertEqual(e.exception.why, devkit_text.GONE)

    def test_the_disclosure_is_asked_before_the_first_reading(self):
        r = self.r.run_extract(["game_text"])
        self.assertFalse(r["ok"])
        self.assertTrue(r["ask"]["devkit"])
        self.assertIn(devkit_text.DISCLOSURE, r["ask"]["text"])
        self.assertEqual(self.row()["state"], "idle")
        self.run_row()
        self.assertEqual(self.r.run_extract(["game_text"]), {"ok": True})
        self.assertTrue(wait_for(lambda: self.row()["state"] == "done"))

    def test_the_step_is_in_no_job_of_the_owners(self):
        doc = {"format": jobs.FORMAT, "id": "en-0900-text", "title": "x", "ops": [{"op": "read_text", "as": "t"}]}
        with self.assertRaises(jobs.JobRefused) as e:
            jobs.check(json.dumps(doc).encode(), known_ids=(), share_names={})
        self.assertIn("`read_text` is not an operation DataPiler has", str(e.exception.refusals[0].text))
        doc.update(id=catalogue.job_id("game_text"), ops=catalogue.ops_for("game_text"))
        job = jobs.check(json.dumps(doc).encode(), known_ids=(), share_names={}, builtin=True)
        self.assertFalse(job.uses_link)
        self.assertEqual(jobs.columns_of(job)["text_tables"], list(devkit_text.COLUMNS))
        self.assertTrue(all(t in ("int", "bool") for _, t in devkit_text.COLUMNS))
        self.assertIn("the texts stay on this PC", jobs.preview(job)["reads"][0])
        self.assertIn("Reads the game's text through EldenNet's devkit. ", jobs.summary(job))


if __name__ == "__main__":
    unittest.main()
