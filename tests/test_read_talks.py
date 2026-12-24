"""read_talks (DP52, settled S125): where the game's talk scripts set or clear a flag that a job names, and which flags they
ask before, through EldenNet's reader. The helper process is DataPiler's own; the library in it is a stand-in
(reader_standin.py) with invented numbers. Covered: the job's list and its bounds, the rows and what they leave out, the
counts in the log, and the label a share file needs."""

import _repo  # noqa: F401

import json
import struct
import unittest
from unittest import mock

import test_read_text as tt
from datapiler import devkit, devkit_helper, jobs, logbook, places, runner, scripts, talks, textdb
from datapiler.devkit import DevkitError
from test_jobs_check import check, job, refusals
from test_runner import wait_for

CASTLE, SQUARE, CAVE = 10000000, 60433900, 31050000
MORE = scripts.MORE
ASKED = [9101, 310, 118]
READ = {"op": "read_talks", "as": "said", "flags": ASKED}
WRITE = {"op": "write_share", "name": "said", "tables": ["said"], "columns": {"said": [c for c, _ in talks.COLUMNS]},
         "notes": ["talk_flags"]}


def there(talk):
    return [talk, *[0] * 8]


# talk, step, flag, on, ways, asks, ask, set, clear
SAID = {
    str(CASTLE): {"takers": [1, 12, 2, 0, 16, 1], "odd_at": [170, 4], "steps": [there(712004000), [712004000, 1, 9101, 1, 2, 2, 500, 1, 0], [712004000, 1, 9101, 1, 2, 2, 501, 2, 1],
                            [712004000, 2, 77, 1, 1, 0, 0, 0, 0], there(1000), there(713000001),
                            [713000001, 1, 118, 0, 0, MORE, 0, 0, 0]]},
    str(SQUARE): {"takers": [0, 16, 3], "steps": [there(712001000), [712001000, 1, 310, 1, 1, 0, 0, 0, 0], there(1000)]},
    str(CAVE): {"steps": [there(712004000), [712004000, 1, 9101, 1, 2, 2, 500, 1, 0], [712004000, 1, 9101, 1, 2, 2, 501, 2, 1],
                          [712004000, 2, 9101, 0, 0, 1, 500, 1, 0]]}}
ROWS = [(712, 1, 1, 310, True, 0, 1, 0, 0, 0), (712, 2, 1, 9101, False, 1, 0, 500, 1, 0),
        (712, 2, 2, 9101, True, 2, 2, 500, 1, 0), (712, 2, 2, 9101, True, 2, 2, 501, 2, 1),
        (713, 1, 1, 118, False, -1, 0, 0, 0, 0)]


def reading(*rows):
    return scripts.Reading(rows=list(rows))


class SettleTest(unittest.TestCase):
    def test_the_helper_hands_over_the_library_s_own_step(self):
        self.assertEqual(struct.calcsize("<9I") + 4, talks.RECORD.layout.size)
        self.assertEqual([n for n, _ in devkit_helper._TalkCount._fields_], [*talks.COUNTS, "takers", "odd_at", "head", "differs", "came_to"])
        self.assertEqual([t._length_ for _, t in devkit_helper._TalkCount._fields_[-5:]],
                         [n for name, n in (*talks.LISTS[:2], ("head", talks.HEAD), *talks.LISTS[2:])])
        self.assertLessEqual(jobs.MAX_FLAGS, scripts.WANTED_MOST)

    def test_what_a_record_can_be(self):
        right = talks.RECORD.right
        for good in ((CAVE, 7, 1, 5, 1, 2, 1, 9, 1, 2), (CAVE, 0, 0, 0, 0, 0, 0, 0, 0, 0), (CAVE, 7, 1, 5, 0, 16, 8, 9, 2 ** 15, 1),
                     (CAVE, 7, 1, 5, 1, 0, 1, 9, 1, 0), (CAVE, 7, 1, 5, 1, 0, 0, 0, 0, 0), (CAVE, 7, 1, 5, 1, 0, MORE, 0, 0, 0)):
            self.assertTrue(right(good), good)
        for bad in ((CAVE, 7, 0, 5, 1, 1, 0, 0, 0, 0), (CAVE, 7, 1, 0, 1, 1, 0, 0, 0, 0), (CAVE, 7, 1, 5, 2, 1, 0, 0, 0, 0),
                    (CAVE, 7, 1, 5, 1, 17, 1, 9, 1, 0), (CAVE, 7, 1, 5, 1, 1, 1033, 9, 1, 0), (CAVE, 7, 1, 5, 1, 1, 1, 0, 1, 0),
                    (CAVE, 7, 1, 5, 1, 1, 1, 9, 2, 0), (CAVE, 7, 1, 5, 1, 0, 1, 9, 2, 0), (CAVE, 7, 1, 5, 1, 1, 1, 9, 1, 1),
                    (CAVE, 7, 1, 5, 1, 1, MORE, 0, 0, 0), (CAVE, 7, 1, 5, 1, 0, MORE, 9, 0, 0), (CAVE, 7, 1, 5, 1, 1, 0, 9, 0, 0)):
            self.assertFalse(right(bad), bad)

    def test_a_script_is_told_by_its_block_and_its_turn(self):
        one = (1, 5, 1, 1, 0, 0, 0, 0)
        got = talks.settle(reading((CAVE, 712000009, *one), (CAVE, 712000001, *[0] * 8), (CASTLE, 712000004, *one),
                                   (CASTLE, 1000, *one), (SQUARE, 713999999, *one)), [5])
        self.assertEqual([r[:3] for r in got], [(0, 1, 1), (712, 2, 1), (712, 3, 1), (713, 1, 1)])

    def test_a_talk_of_several_maps_counts_once(self):
        a, b = (5, 1, 1, 1, 9, 1, 0), (5, 1, 1, 1, 9, 0, 1)
        got = talks.settle(reading((CAVE, 7, 1, *a), (CASTLE, 7, 1, *b), (CASTLE, 7, 2, *a), (SQUARE, 7, 1, *a)), [5])
        self.assertEqual(got, [(0, 1, 1, 5, True, 1, 1, 9, 0, 1), (0, 1, 2, 5, True, 1, 1, 9, 1, 0)])
        self.assertEqual(talks.settle(reading(), [5]), [])

    def test_a_step_whose_flags_don_t_add_up_is_no_answer(self):
        for rows in ([(CAVE, 7, 1, 5, 1, 1, 2, 9, 1, 0)], [(CAVE, 7, 1, 5, 1, 1, 1, 9, 1, 0), (CAVE, 7, 1, 5, 0, 1, 1, 9, 1, 0)],
                     [(CAVE, 7, 1, 5, 1, 1, 2, 9, 1, 0), (CAVE, 7, 1, 5, 1, 1, 2, 9, 0, 1)],
                     [(CAVE, 7, 1, 5, 1, 1, 0, 0, 0, 0)] * 2):
            with self.assertRaises(DevkitError):
                talks.settle(reading(*rows), [5])

    def test_the_named_flags_are_told_besides_eight_others(self):
        def step(*flags):
            return reading(*((CAVE, 7, 1, 5, 1, 1, len(flags), f, 1, 0) for f in flags))

        self.assertEqual(len(talks.settle(step(*range(5, 17)), [5, 6, 7, 8])), 12)
        with self.assertRaises(DevkitError):
            talks.settle(step(*range(5, 17)), [5, 6, 7])

    def test_flags_that_the_job_doesn_t_name_count_among_the_eight(self):
        rows = reading(*((CAVE, 7, 1, 5, 1, 1, 10, f, 1, 0) for f in range(5, 15)))
        everything = list(range(5, 15))                       # the reader was asked about all ten
        self.assertEqual(len(talks.settle(rows, everything)), 10)
        self.assertEqual(len(talks.settle(rows, everything, [5, 6])), 10)
        self.assertEqual(talks.settle(rows, everything, [5]), [(0, 1, 1, 5, True, -1, 0, 0, 0, 0)])

    def test_what_the_log_says_of_them(self):
        self.assertEqual(talks.told(ROWS, [*ASKED, 4]), {
            "asked": 4, "steps": 4, "scripts": 3, "set": 2, "cleared": 2, "never": 1, "none": 1, "some": 2, "many": 1, "ruled": 1,
            "several": 1, "vague": 1, "flags": 2})


class JobTest(unittest.TestCase):
    def test_a_share_file_needs_the_label(self):
        j = check(job([READ, WRITE]))
        self.assertFalse(j.uses_link)
        self.assertEqual(jobs.columns_of(j)["said"], list(talks.COLUMNS))
        self.assertIn("3 flags", jobs.preview(j)["reads"][0])
        self.assertIn("3 flags that the job names", jobs.summary(j))
        for notes in ([], ["script_flags"], ["script_switches", "summary"]):
            got = refusals(job([READ, dict(WRITE, notes=notes)]))
            self.assertEqual([r.where for r in got], ["ops[1].tables[0]"])
            self.assertIn("DP52", got[0].text)

    def test_the_label_lets_no_other_script_s_table_through(self):
        ops = [{"op": "read_flags", "as": "places", "flags": [5]}, READ]
        both = {"op": "write_share", "name": "b", "tables": ["places", "said"], "columns": {"places": ["flag"], "said": ["flag"]}}
        self.assertEqual([r.where for r in refusals(job([*ops, dict(both, notes=["talk_flags"])]))], ["ops[2].tables[0]"])
        check(job([*ops, dict(both, notes=["talk_flags", "script_flags"])]))

    def test_the_list_s_bounds_count_the_flags_of_both_steps(self):
        def wrong(*ops):
            return [r.where for r in refusals(job([*ops, WRITE]))]

        check(job([dict(READ, flags=list(range(1, 201))), WRITE]))
        self.assertEqual(wrong(dict(READ, flags=list(range(1, 202)))), ["ops[0].flags"])
        self.assertEqual(wrong({"op": "read_flags", "as": "places", "flags": list(range(1, 102))},
                               dict(READ, flags=list(range(1, 101)))), ["ops[1].flags"])
        for v in ([], 5, None, [0], [1, 1]):
            self.assertEqual([w.partition("[1]")[0].partition("[0]")[0] for w in wrong(dict(READ, flags=v))], ["ops"])
        self.assertTrue(refusals(job([{"op": "read_talks", "as": "said"}, WRITE])))


class ReadTalksTest(tt.ReaderBase):
    def setUp(self):
        super().setUp()
        self.db.import_tables({textdb.LEADS["character_names"][0]: {1: "Quillon Marrowgate"}},
                              container=textdb.LEAD_CONTAINERS[0], language="engus", sha256="c" * 64, skipped=0)
        what = mock.patch.object(places, "candidates", lambda: [CASTLE, SQUARE, CAVE, *range(12000000, 12000300)])
        what.start()
        self.addCleanup(what.stop)
        self.plan({"tables": {}, "talks": SAID})

    def run_it(self, *ops: dict, name: str = "en-0940-dp52", state: str = "done") -> dict:
        doc = {"format": jobs.FORMAT, "id": name, "title": "x", "ops": list(ops or (READ, dict(WRITE, name=name)))}
        return self.run_job(json.dumps(doc).encode(), state=state)

    def shared(self, name: str = "en-0940-dp52") -> dict:
        return json.loads((self.p.share / (name + ".json")).read_text("utf-8"))

    def test_the_steps_reach_the_share_file_and_counts_the_log(self):
        _, seq = logbook.lines_after(0, limit=0)
        self.run_it()
        self.assertEqual(self.shared()["notes"], ["talk_flags"])
        self.assertEqual([tuple(r) for r in self.shared()["tables"][0]["rows"]], ROWS)
        self.assertNotIn("712004000", json.dumps(self.shared()))
        said = "\n".join(x["msg"] for x in logbook.lines_after(seq)[0])
        for words in ("3 maps' files read, 0 not", "27 files in them, 6 talk scripts read, 0 not; 0 don't come to the counts",
                      "1,500 states, 6 of them with no way to them; 33 parts that nothing calls",
                      "270 calls of another part, 3 of them of one that isn't there; 2,400 sums worked out, 9 of them",
                      "210 steps set or clear some flag, 12 of them one that could not be settled; 15 steps of another kind",
                      "4 steps in 3 scripts for 3 flags asked about; 2 are set, 2 are cleared, 0 are neither",
                      "steps of another kind, by bank and kind: 0:16 4 times, 1:12 2 times", "sums that stop, by the byte: 170 4 times",
                      "5 rows; 1 steps ask no flag, 2 up to 8 besides those asked about, 1 more; 1 have a flag that every way "
                      "needs, 1 several ways, 1 more ways than are followed; 2 different flags"):
            self.assertIn(words, said)
        for word in ("9101", "712", "713", "500 ", str(self.p.root)):
            self.assertNotIn(word, said.replace("1,500 ", ""))

    def test_flags_that_no_talk_sets_give_an_empty_table(self):
        self.run_it(dict(READ, flags=[5]), dict(WRITE, name="en-0941-dp52"), name="en-0941-dp52")
        self.assertEqual(self.shared("en-0941-dp52")["tables"][0]["rows"], [])

    def test_a_flag_nobody_asked_about_is_no_answer(self):
        self.plan({"tables": {}, "talks": {str(CAVE): dict(SAID[str(CASTLE)], stray=1)}})
        self.assertIn("a form DataPiler does not know", json.dumps(self.run_it(state="failed")))

    def test_what_can_t_be_read_is_marked_in_the_file_and_told_in_the_log(self):
        self.plan({"tables": {}, "talks": dict(SAID, **{str(SQUARE): {"answer": 4}, str(CAVE): {
            "unread": 2, "head": [1, 3, 3, *range(24)], "steps": []},
            str(CASTLE): dict(SAID[str(CASTLE)], amiss=3, head=[1, 4, 4, *range(24)], differs=[0, 0, 0, 0, 0, 0, 3], came_to=[
                5, 60, 70, 80, 90, 65])})})
        _, seq = logbook.lines_after(0, limit=0)
        self.run_it()
        self.assertEqual(self.shared()["notes"], ["talk_flags", "maps_unread"])
        said = "\n".join(x["msg"] for x in logbook.lines_after(seq)[0])
        self.assertIn("a map's file was not read (", said)
        self.assertIn("does not know yet: take a newer DataPiler update): 1 3 3 0 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 "
                      "20 21 22 23; and those it comes to: 0 0 0 0 0 0", said)
        self.assertIn("states (read): 1 4 4 0 1 2", said)
        self.assertIn("those it comes to: 5 60 70 80 90 65", said)
        self.assertIn("talk scripts by what of these counts they don't come to: 0 0 0 0 0 0 3 0 0 0", said)

    def test_a_game_without_talks_fails_and_so_do_too_many_rows(self):
        self.plan({"tables": {}, "talks": {}})
        self.assertIn("no talk script this reader finds", json.dumps(self.run_it(state="failed")))
        many = []
        for k in range(3001):
            many += [there(712000000 + k), [712000000 + k, 1, 9101, 1, 1, 0, 0, 0, 0]]
        self.plan({"tables": {}, "talks": {str(CAVE): {"steps": many}}})
        card = json.dumps(self.run_it(name="en-0942-dp52", state="failed"))
        self.assertIn("3,001 rows", card)
        self.assertIn("DP52", card)
        # over the whole job
        self.plan({"tables": {}, "talks": {str(CAVE): {"steps": many[:4000]}}})
        card = json.dumps(self.run_it(READ, dict(READ, **{"as": "again", "flags": [9101]}), dict(WRITE, name="en-0945-dp52"),
                                      name="en-0945-dp52", state="failed"))
        self.assertIn("4,000 rows", card)

    def test_it_waits_for_the_game_to_close_and_stops_when_it_starts(self):
        runs = [True]
        self.r._game_runs = lambda: runs[0]
        doc = {"format": jobs.FORMAT, "id": "en-0943-dp52", "title": "x", "ops": [READ, dict(WRITE, name="en-0943-dp52")]}
        with mock.patch.object(runner, "WAIT_POLL", 0.02):
            card = self.r.add("job.json", json.dumps(doc).encode())[0]["id"]
            self.r.act(card, "start")
            self.assertTrue(wait_for(lambda: self.card(card)["state"] == "waiting"))
            self.assertIn("the game is running", json.dumps(self.card(card)))
            runs[0] = False
            self.assertTrue(wait_for(lambda: self.card(card)["state"] == "done"))
        self.plan({"tables": {}, "talks": SAID, "sleep": 5})
        answers = iter([False])                               # closed when the step starts, and running after that
        self.r._game_runs = lambda: next(answers, True)
        with mock.patch.object(devkit, "GAME_POLL", 0.05):
            card = json.dumps(self.run_it(name="en-0944-dp52", state="failed"))
        self.assertIn("the game started while", card)
        self.assertFalse((self.p.share / "en-0944-dp52.json").exists())

    def test_the_words_on_safe_use_come_first(self):
        self.db.remove(textdb.LEAD_CONTAINERS[0], "engus")
        self.assertIn("safe use", json.dumps(self.run_it(state="failed")))


if __name__ == "__main__":
    unittest.main()
