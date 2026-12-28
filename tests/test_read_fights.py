"""read_fights (DP43, settled S118): the great fights' numbers from the game's event scripts, through EldenNet's reader. The
helper process is DataPiler's own; the library in it is a stand-in (reader_standin.py) with invented numbers. Covered:
what is kept and what is dropped, the check that the names are the game's, the counts in the log, a script that can't be
read, the disclosure, and the label a share file needs."""

import _repo  # noqa: F401

import json
import struct
import unittest
from unittest import mock

import test_read_text as tt
from datapiler import devkit_helper, devkit_text, fights, jobs, logbook, places, scripts, textdb
from test_jobs_check import check, job, refusals

CASTLE, SQUARE, CAVE = 10000000, 60433900, 31050000
B, F, NONE = fights.BAR, fights.FALL, scripts.NO_MAP
READ = {"op": "read_fights", "as": "fights"}
ALL = [c for c, _ in fights.COLUMNS]
WRITE = {"op": "write_share", "name": "great", "tables": ["fights"], "columns": {"fights": ALL}, "notes": ["great_fights"]}
SCRIPTS = {
    # what, kind, event, character, number, after
    str(CASTLE): {"fights": [[B, 11, 10002810, 10000800, 9000001, 0], [F, 66, 10002800, 10000800, 10000800, 1],
                             [F, 66, 10002800, 10000800, 9101, 1], [F, 50, 10002800, 10000800, 77, 1]]},
    str(CAVE): {"fights": [[B, 11, 31052810, 31050800, 9000002, 0], [B, 11, 31052811, 31050801, 9000002, 0],
                           [F, 50, 90005300, 31050800, 31, 0]]},
    str(NONE): {"fights": [[F, 0, 900, 777, 0, 0]]}}
ROWS = [(B, CASTLE, 10002810, 10000800, 9000001, False), (B, CAVE, 31052810, 31050800, 9000002, False),
        (B, CAVE, 31052811, 31050801, 9000002, False), (F, 0, 900, 777, 0, False),
        (F, CASTLE, 10002800, 10000800, 10000800, True), (F, CASTLE, 10002800, 10000800, 9101, True),
        (F, CAVE, 90005300, 31050800, 0, False)]


class SettleTest(unittest.TestCase):
    def test_the_helper_hands_over_the_library_s_own_fight(self):
        self.assertEqual(struct.calcsize("<6I") + 4, fights.RECORD.layout.size)
        self.assertEqual([n for n, _ in devkit_helper._FightCount._fields_], [*fights.COUNTS, "header"])

    def test_a_kind_that_never_has_the_foe_s_own_number_is_dropped_and_the_fall_stays(self):
        rows = [(CAVE, F, 50, 1, 800, 31, 0), (CAVE, F, 66, 2, 801, 32, 1), (CAVE, F, 70, 3, 802, 802, 1),
                (CAVE, F, 70, 3, 802, 33, 0), (CAVE, F, 50, 3, 802, 34, 0), (CAVE, B, 11, 4, 800, 5, 0)]
        got, kinds = fights.settle(rows)
        self.assertEqual(kinds, [fights.Kind(50, 2, 0, False), fights.Kind(66, 1, 0, True), fights.Kind(70, 2, 1, True)])
        self.assertEqual(got, [(B, CAVE, 4, 800, 5, False), (F, CAVE, 1, 800, 0, False), (F, CAVE, 2, 801, 32, True),
                               (F, CAVE, 3, 802, 802, True), (F, CAVE, 3, 802, 33, False)])
        self.assertEqual(fights.settle([]), ([], []))

    def test_a_flag_that_two_kinds_set_is_one_row(self):
        self.assertEqual(fights.settle([(CAVE, F, 66, 1, 800, 31, 1), (CAVE, F, 69, 1, 800, 31, 1)])[0],
                         [(F, CAVE, 1, 800, 31, True)])

    def test_the_flags_of_one_fall_stay_in_the_order_the_event_sets_them(self):
        rows = [(CAVE, F, 66, 2, 801, 7, 0), (CAVE, F, 69, 1, 800, 90, 0), (CAVE, F, 66, 1, 800, 30, 1),
                (CAVE, F, 69, 1, 800, 800, 1), (CAVE, F, 66, 1, 800, 5, 1), (CASTLE, F, 66, 3, 800, 6, 1)]
        self.assertEqual([r[1:5] for r in fights.settle(rows)[0]],
                         [(CASTLE, 3, 800, 6), (CAVE, 1, 800, 90), (CAVE, 1, 800, 30), (CAVE, 1, 800, 800),
                          (CAVE, 1, 800, 5), (CAVE, 2, 801, 7)])

    def test_where_the_characters_stand(self):
        rows = [(B, CAVE, 1, 800, 5, False), (B, CAVE, 2, 800, 5, False), (B, CASTLE, 1, 800, 5, False),
                (B, CAVE, 1, 801, 5, False), (F, CAVE, 1, 802, 5, False)]
        self.assertEqual(dict(fights.where(rows, [(CAVE, 800), (SQUARE, 802)])), {"here": 1, "elsewhere": 1, "nowhere": 1})


class JobTest(unittest.TestCase):
    def test_a_share_file_needs_the_label(self):
        j = check(job([READ, WRITE]))
        self.assertFalse(j.uses_link)
        self.assertEqual(jobs.columns_of(j)["fights"], list(fights.COLUMNS))
        self.assertIn("numbers only", jobs.preview(j)["reads"][0])
        self.assertIn("event scripts", jobs.summary(j))
        some = {"op": "filter", "as": "bars", "rows": "fights", "where": {"what": {"eq": 1}}}
        of = dict(WRITE, tables=["bars"], columns={"bars": ALL})
        check(job([READ, some, of]))
        for ops, at in (([READ, dict(WRITE, notes=[])], "ops[1].tables[0]"),
                        ([READ, dict(WRITE, notes=["map_coords", "vanilla_rows"])], "ops[1].tables[0]"),
                        ([READ, some, dict(of, notes=["summary"])], "ops[2].tables[0]")):
            got = refusals(job(ops))
            self.assertEqual([r.where for r in got], [at])
            self.assertIn("DP43", got[0].text)

    def test_counts_need_none_and_the_label_lets_nothing_else_through(self):
        count = {"op": "count", "as": "n", "rows": "fights", "by": ["what"]}
        check(job([READ, count, {"op": "write_share", "name": "n", "tables": ["n"], "columns": {"n": ["what", "count"]}}]))
        npc = {"op": "fetch_rows", "as": "npc", "param": "NpcParam", "fields": ["id", "teamType"]}
        got = refusals(job([READ, npc, dict(WRITE, tables=["fights", "npc"], columns={"fights": ALL, "npc": ["id"]})]))
        self.assertEqual([r.where for r in got], ["ops[2].tables[1]"])

    def test_a_count_by_the_numbers_themselves_is_held_to_the_label_too(self):
        count = {"op": "count", "as": "n", "rows": "fights", "by": ["entityId"]}
        write = {"op": "write_share", "name": "n", "tables": ["n"], "columns": {"n": ["entityId", "count"]}}
        self.assertEqual([r.where for r in refusals(job([READ, count, write]))], ["ops[2].tables[0]"])
        check(job([READ, count, dict(write, notes=["great_fights"])]))


class ReadFightsTest(tt.ReaderBase):
    def setUp(self):
        super().setUp()
        for table in textdb.LEADS["character_names"][:1]:
            self.db.import_tables({table: {9000001: "Quillon Marrowgate", 9000002: "Vexley of the Fen"}},
                                  container=textdb.LEAD_CONTAINERS[0], language="engus", sha256="c" * 64, skipped=0)
        for what in (mock.patch.object(places, "candidates", lambda: [CASTLE, SQUARE, CAVE, *range(12000000, 12000300)]),
                     mock.patch.dict(textdb.TEXT_SETS, {"character_names": tuple(
                         (c, w) for c in textdb.LEAD_CONTAINERS for w in textdb.LEADS["character_names"])})):
            what.start()
            self.addCleanup(what.stop)
        self.plan({"tables": {}, "scripts": SCRIPTS})

    def run_it(self, *ops: dict, name: str = "en-0910-fights", state: str = "done") -> dict:
        doc = {"format": jobs.FORMAT, "id": name, "title": "x", "ops": list(ops or (READ, dict(WRITE, name=name)))}
        return self.run_job(json.dumps(doc).encode(), state=state)

    def said(self, seq: int) -> str:
        return "\n".join(x["msg"] for x in logbook.lines_after(seq)[0])

    def index(self) -> None:
        def m(number):
            return places.Map(number, 0, *([1] * (len(places._COUNTS))))
        places.Index(self.p.index).write(places.Reading(maps=[m(CASTLE), m(SQUARE)], places=[
            (CASTLE, 2, 10000800, 1, 0, 1, *[0.0] * 6), (SQUARE, 2, 31050800, 1, 0, 1, *[0.0] * 6)]), "x")

    def test_the_numbers_reach_the_share_file_and_counts_the_log(self):
        _, seq = logbook.lines_after(0, limit=0)
        self.index()
        self.run_it()
        doc = json.loads((self.p.share / "en-0910-fights.json").read_text("utf-8"))
        self.assertEqual(doc["notes"], ["great_fights"])
        self.assertEqual([tuple(r) for r in doc["tables"][0]["rows"]], ROWS)
        said = self.said(seq)
        for words in ("3 scripts read, 0 not", "90 events with 1,200 steps, their files' version 205, 0 scripts with something "
                      "out of turn; the events every map shares: read, 0 out of turn",
                      "120 events gone through; 3 starts of an event that isn't there",
                      "steps of kind 50 set 2 flags where a foe falls, 0 of them with the foe's own number: left out",
                      "steps of kind 66 set 2 flags where a foe falls, 1 of them with the foe's own number: kept",
                      "3 bars with 2 names for 3 characters on 2 maps; 3 characters fall, 1 of them with a flag, 1 with "
                      "their own number's", "of the characters with a bar 2 fall in their map's script, 1 of them with a flag",
                      "of the characters with a bar 1 stand on their script's map, 1 on another map, 1 on none",
                      "2 of 2 name numbers resolve"):
            self.assertIn(words, said)
        for word in ("Quillon", "Vexley", "Invented", str(self.p.root), "10000800", "9000001"):
            self.assertNotIn(word, said)

    def test_numbers_that_are_no_names_stop_the_job(self):
        _, seq = logbook.lines_after(0, limit=0)
        wrong = [[B, 11, 1, 800 + k, 5000 + k, 0] for k in range(3)] + [[B, 11, 1, 803, 9000001, 0]]
        self.plan({"tables": {}, "scripts": {str(CAVE): {"fights": wrong}}})
        card = self.run_it(state="failed")
        self.assertIn("only 25% of the rows' name numbers", json.dumps(card))
        self.assertEqual(list(self.p.share.glob("en-*")), [])
        self.assertIn("4 bars with 4 names for 4 characters on 1 maps", self.said(seq))
        self.assertIn("not compared with where characters stand", self.said(seq))

    def test_scripts_without_a_bar_stop_the_job(self):
        self.plan({"tables": {}, "scripts": {str(CAVE): {"fights": []}}})
        self.assertIn("name number", json.dumps(self.run_it(state="failed")))

    def test_a_script_that_can_t_be_read_is_told_with_its_header_and_the_file_says_so(self):
        _, seq = logbook.lines_after(0, limit=0)
        self.plan({"tables": {}, "scripts": dict(SCRIPTS, **{str(SQUARE): {
            "answer": 7, "header": [3, 144, 9, *[0] * 13], "fights": []}})})
        self.run_it()
        self.assertEqual(json.loads((self.p.share / "en-0910-fights.json").read_text("utf-8"))["notes"],
                         ["great_fights", "maps_unread"])
        self.assertIn("a script was not read (%s); the numbers it begins with: 3 144 9 0 0" % devkit_text.words(7), self.said(seq))
        self.plan({"tables": {}, "scripts": {str(SQUARE): {"answer": 7, "fights": []}}})
        self.assertIn(devkit_text.words(7), json.dumps(self.run_it(name="en-0911-none", state="failed")))
        self.plan({"tables": {}})
        self.assertIn("no event script", json.dumps(self.run_it(name="en-0912-none", state="failed")))

    def test_the_words_on_safe_use_come_first(self):
        self.db.remove(textdb.LEAD_CONTAINERS[0], "engus")
        self.assertIn("safe use", json.dumps(self.run_it(state="failed")))
        self.index()
        # and without the game's names nothing is read either
        self.assertIn("character names", json.dumps(self.run_it(name="en-0913-told", state="failed")))

    def test_a_reader_of_another_interface_is_refused(self):
        self.plan({"abi": 9, "tables": {}, "scripts": SCRIPTS})
        self.assertIn("take the newest DataPiler update", json.dumps(self.run_it(state="failed")))


if __name__ == "__main__":
    unittest.main()
