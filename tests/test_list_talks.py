"""list_talks (DP54, settled S127): every flag that a few talk scripts named by a job set, clear or ask. The helper process is
DataPiler's own; the library in it is a stand-in (reader_standin.py) with invented numbers."""

import _repo  # noqa: F401

import json
import struct
import unittest
from unittest import mock

import test_read_text as tt
from datapiler import devkit_helper, jobs, logbook, places, runner, scripts, talk_lists, talks, textdb
from datapiler.devkit import DevkitError
from test_jobs_check import check, job, refusals
from test_runner import wait_for

CASTLE, SQUARE = 10000000, 60433900
ASKED = [712004000, 713000001, 999]
LIST = {"op": "list_talks", "as": "flags", "talks": ASKED}
WRITE = {"op": "write_share", "name": "flags", "tables": ["flags"], "columns": {"flags": [c for c, _ in talk_lists.COLUMNS]},
         "notes": ["talk_lists"]}
# talk, turn, flag, does
FLAGS = {str(CASTLE): {"flags": [[712001000, 0, 0, 0], [712004000, 0, 0, 0], [712004000, 1, 9101, 3], [712004000, 2, 500, 1],
                                 [712004000, 3, 9101, 2], [712004000, 4, 9101, 4]]},
         str(SQUARE): {"flags": [[713000001, 0, 0, 0], [713000001, 1, 118, 1]]}}
ROWS = [(712, 2, 1, 9101, 3), (712, 2, 2, 500, 1), (712, 2, 3, 9101, 2), (713, 1, 1, 118, 1)]


def reading(*rows):
    return scripts.Reading(rows=list(rows))


class SettleTest(unittest.TestCase):
    def test_the_helper_hands_over_the_library_s_own_flag(self):
        self.assertEqual(struct.calcsize("<4I") + 4, talk_lists.RECORD.layout.size)
        self.assertEqual(len(devkit_helper._TalkFlag._fields_), 4)

    def test_what_a_record_can_be(self):
        right = talk_lists.RECORD.right
        for good in ((CASTLE, 7, 0, 0, 0), (CASTLE, 7, 1, 5, 1), (CASTLE, 7, 9, 5, 4)):
            self.assertTrue(right(good), good)
        for bad in ((CASTLE, 7, 0, 5, 0), (CASTLE, 7, 1, 0, 1), (CASTLE, 7, 1, 5, 0), (CASTLE, 7, 1, 5, 5)):
            self.assertFalse(right(bad), bad)

    def test_a_talk_that_would_pass_the_bound_is_left_out_whole(self):
        rows = [r for t, many in ((1, 4), (2, 3), (3, 2)) for r in (
            (CASTLE, t, 0, 0, 0), *((CASTLE, t, k + 1, 100 * t + k, 1) for k in range(many)))]
        got = talk_lists.settle(reading(*rows), [3, 1, 2], 5)
        self.assertEqual([r[:3] for r in got.rows], [(0, 2, 1), (0, 2, 2), (0, 2, 3), (0, 3, 1), (0, 3, 2)])
        self.assertEqual((got.there, got.left_out, got.does[1]), (3, [4], 5))

    def test_a_talk_of_several_maps_counts_once(self):
        there = [(m, 7, 0, 0, 0) for m in (CASTLE, SQUARE, SQUARE)]          # and twice in one map's file
        got = talk_lists.settle(reading(there[0], (CASTLE, 7, 1, 5, 1), *[there[1], (SQUARE, 7, 1, 5, 1)] * 2), [7])
        self.assertEqual((got.rows, got.several), ([(0, 1, 1, 5, 1)], 0))
        got = talk_lists.settle(reading(there[0], (CASTLE, 7, 1, 5, 1), there[1], (SQUARE, 7, 1, 6, 1), (SQUARE, 7, 2, 5, 1)), [7])
        self.assertEqual((len(got.rows), got.several), (2, 1))

    def test_turns_out_of_order_are_no_answer(self):
        for rows in ([(CASTLE, 7, 2, 5, 1)], [(CASTLE, 7, 1, 5, 1)], [(CASTLE, 7, 0, 0, 0), (CASTLE, 7, 2, 5, 1)],
                     [(CASTLE, 7, 0, 0, 0), (SQUARE, 7, 1, 5, 1)]):
            with self.assertRaises(DevkitError):
                talk_lists.settle(reading(*rows), [7])

    def test_a_list_that_the_reader_cut_is_never_told(self):
        # 501 of a talk with more still, of which two are the same once told
        cut = [(CASTLE, 7, 0, 0, 0), (CASTLE, 7, 1, 5, 3), (CASTLE, 7, 2, 5, 4), *[(CASTLE, 7, k, 5 + k, 1) for k in range(3, 502)]]
        got = talk_lists.settle(reading(*cut), [7])
        self.assertEqual((got.rows, got.left_out), ([], [501]))
        self.assertEqual(len(talk_lists.settle(reading(*cut[:-1]), [7]).rows), 499)


class JobTest(unittest.TestCase):
    def test_a_share_file_needs_the_label(self):
        j = check(job([LIST, WRITE]))
        self.assertEqual(jobs.columns_of(j)["flags"], list(talk_lists.COLUMNS))
        self.assertIn("3 talk scripts of your game's own", jobs.preview(j)["reads"][0])
        self.assertIn("3 talk scripts of the game's", jobs.summary(j))
        got = refusals(job([LIST, dict(WRITE, notes=["talk_flags"])]))
        self.assertEqual([r.where for r in got], ["ops[1].tables[0]"])
        self.assertIn("DP54", got[0].text)

    def test_the_bounds_hold_over_the_whole_job(self):
        def wrong(*ops):
            return [r.where for r in refusals(job([*ops, WRITE]))]

        check(job([dict(LIST, talks=list(range(1, 11))), WRITE]))
        self.assertEqual(wrong(dict(LIST, talks=list(range(1, 12)))), ["ops[0].talks"])
        self.assertEqual(wrong(LIST, dict(LIST, **{"as": "more", "talks": list(range(1, 9))})), ["ops[1].talks"])
        for v in ([], 5, [0], [1, 1], [10 ** 9]):
            self.assertTrue(wrong(dict(LIST, talks=v)), v)


class ListTalksTest(tt.ReaderBase):
    def setUp(self):
        super().setUp()
        self.db.import_tables({textdb.LEADS["character_names"][0]: {1: "Quillon Marrowgate"}},
                              container=textdb.LEAD_CONTAINERS[0], language="engus", sha256="c" * 64, skipped=0)
        what = mock.patch.object(places, "candidates", lambda: [CASTLE, SQUARE, *range(12000000, 12000300)])
        what.start()
        self.addCleanup(what.stop)
        self.plan({"tables": {}, "talks": FLAGS})

    def run_it(self, *ops: dict, name: str = "en-0960-dp54", state: str = "done") -> dict:
        doc = {"format": jobs.FORMAT, "id": name, "title": "x", "ops": list(ops or (LIST, dict(WRITE, name=name)))}
        return self.run_job(json.dumps(doc).encode(), state=state)

    def shared(self, name: str = "en-0960-dp54") -> dict:
        return json.loads((self.p.share / (name + ".json")).read_text("utf-8"))

    def test_the_flags_reach_the_share_file_and_counts_the_log(self):
        _, seq = logbook.lines_after(0, limit=0)
        self.run_it()
        self.assertEqual(self.shared()["notes"], ["talk_lists"])
        self.assertEqual([tuple(r) for r in self.shared()["tables"][0]["rows"]], ROWS)
        self.assertNotIn("712004000", json.dumps(self.shared()))
        said = "\n".join(x["msg"] for x in logbook.lines_after(seq)[0])
        for words in ("2 maps' files read, 0 not", "3 talk scripts read, 0 not",
                      "2 of 3 talk scripts asked about are there, 0 of them not the same on every map; 4 rows, for 2 times a flag is "
                      "set, 1 cleared, 1 asked and 1 asked as the first of several"):
            self.assertIn(words, said)
        for word in ("9101", "712", "713", str(self.p.root)):
            self.assertNotIn(word, said)

    def test_the_numbers_a_file_of_talks_can_have(self):
        got = talks.candidates()
        self.assertEqual((len(got), len(set(got))), (9999 + 1 + 99 + (9 + 38) * 100 + 302, len(got)))
        for number in (0, 1, 9999, 10_000, 1_000_000, 9_990_000, 62_000_000, 99_990_000, CASTLE, SQUARE):
            self.assertIn(number, got)

    def test_a_talk_that_is_no_maps_is_found(self):
        self.plan({"tables": {}, "talks": {"0": {"flags": [[1000, 0, 0, 0], [1000, 1, 5001, 3]]}, **FLAGS}})
        _, seq = logbook.lines_after(0, limit=0)
        self.run_it(dict(LIST, talks=[1000]), dict(WRITE, name="en-0963-dp56"), name="en-0963-dp56")
        self.assertEqual([tuple(r) for r in self.shared("en-0963-dp56")["tables"][0]["rows"]], [(0, 1, 1, 5001, 3)])
        self.assertIn("1 of these files are no map's, with 1 of the scripts", "\n".join(x["msg"] for x in logbook.lines_after(seq)[0]))

    def test_what_passes_the_bound_is_told_in_the_log(self):
        long = {"flags": [[712004000, 0, 0, 0], *([712004000, k, 5000 + k, 1] for k in range(1, 502))]}
        self.plan({"tables": {}, "talks": {str(CASTLE): long, str(SQUARE): FLAGS[str(SQUARE)]}})
        _, seq = logbook.lines_after(0, limit=0)
        self.run_it(name="en-0961-dp54")
        self.assertEqual([tuple(r) for r in self.shared("en-0961-dp54")["tables"][0]["rows"]], [ROWS[-1]])
        self.assertIn("1 talk scripts are left out, as the job would pass 500 rows with them; they would take 501",
                      "\n".join(x["msg"] for x in logbook.lines_after(seq)[0]))

    def test_a_talk_nobody_asked_about_is_no_answer(self):
        self.plan({"tables": {}, "talks": {str(CASTLE): dict(FLAGS[str(CASTLE)], stray=1), str(SQUARE): {
            "stray": 1, "flags": [[714000001, 0, 0, 0], [714000001, 1, 5, 1]]}}})
        self.assertIn("a form DataPiler does not know", json.dumps(self.run_it(state="failed")))

    def test_it_waits_for_the_game_to_close(self):
        runs = [True]
        self.r._game_runs = lambda: runs[0]
        doc = {"format": jobs.FORMAT, "id": "en-0962-dp54", "title": "x", "ops": [LIST, dict(WRITE, name="en-0962-dp54")]}
        with mock.patch.object(runner, "WAIT_POLL", 0.02):
            card = self.r.add("job.json", json.dumps(doc).encode())[0]["id"]
            self.r.act(card, "start")
            self.assertTrue(wait_for(lambda: self.card(card)["state"] == "waiting"))
            runs[0] = False
            self.assertTrue(wait_for(lambda: self.card(card)["state"] == "done"))


if __name__ == "__main__":
    unittest.main()
