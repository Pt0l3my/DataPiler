"""read_asks (DP53, settled S126): which flags the game's event scripts ask before they set a flag that a job names, and the
talk scripts looked through for the flags so found. The helper process is DataPiler's own; the library in it is a stand-in
(reader_standin.py) with invented numbers."""

import _repo  # noqa: F401

import json
import struct
import unittest
from unittest import mock

import test_read_text as tt
from datapiler import devkit_helper, event_asks, jobs, logbook, places, scripts, switches, talks, textdb
from datapiler.devkit import DevkitError
from test_jobs_check import check, job, refusals

CASTLE, SQUARE = 10000000, 60433900
MORE, NO_MAP = scripts.MORE, scripts.NO_MAP
ASKED = [3405, 3406, 9101]
READ = {"op": "read_asks", "as": "asks", "flags": ASKED}
TALKS = {"op": "read_talks", "as": "said", "from": "asks"}
WRITE = {"op": "write_share", "name": "asks", "tables": ["asks", "said"], "columns": {
    "asks": [c for c, _ in event_asks.COLUMNS], "said": [c for c, _ in talks.COLUMNS]}, "notes": ["event_asks", "talk_flags"]}

# step, flag, event, on, how, after, ways, asks, ask, set, clear
SETS = {
    str(CASTLE): {"sets": [[1, 3405, 700, 1, 1, 2, 2, 3, 3404, 3, 0], [1, 3405, 700, 1, 1, 2, 2, 3, 6001, 1, 0],
                           [1, 3405, 700, 1, 1, 2, 2, 3, 6002, 2, 1], [2, 3406, 700, 0, 2, 0, 1, 1, 6001, 1, 0],
                           [3, 3406, 701, 1, 3, 1, 0, MORE, 0, 0, 0], [4, 77, 701, 1, 1, 0, 0, 0, 0, 0, 0]]},
    str(NO_MAP): {"sets": [[1, 9101, 90, 1, 1, 0, 1, 0, 0, 0, 0]]}}
ROWS = [(0, 90, 1, 9101, True, 0, 1, 0, 0, 0), (CASTLE, 700, 1, 3405, True, 3, 2, 3404, 3, 0),
        (CASTLE, 700, 1, 3405, True, 3, 2, 6001, 1, 0), (CASTLE, 700, 1, 3405, True, 3, 2, 6002, 2, 1),
        (CASTLE, 701, 1, 3406, True, -1, 0, 0, 0, 0)]
# talk, step, flag, on, ways, asks, ask, set, clear
SAID = {str(SQUARE): {"steps": [[311006000, *[0] * 8], [311006000, 1, 6001, 1, 1, 2, 3405, 0, 1], [311006000, 1, 6001, 1, 1, 2, 50, 1, 0],
                                [311006000, 2, 3405, 1, 1, 0, 0, 0, 0], [311006000, 3, 77, 1, 1, 0, 0, 0, 0]]}}
SPOKEN = [(311, 1, 1, 6001, True, 2, 1, 50, 1, 0), (311, 1, 1, 6001, True, 2, 1, 3405, 0, 1)]


def reading(*rows):
    return scripts.Reading(rows=list(rows))


class SettleTest(unittest.TestCase):
    def test_the_helper_hands_over_the_library_s_own_step(self):
        self.assertEqual(struct.calcsize("<11I") + 4, event_asks.RECORD.layout.size)
        self.assertEqual(len(devkit_helper._Set._fields_), 11)
        self.assertEqual(event_asks.RECORD.counts, switches.COUNTS)
        self.assertEqual(event_asks.COLUMNS[event_asks.ASKED][0], "asked")

    def test_what_a_record_can_be(self):
        right = event_asks.RECORD.right
        for good in ((CASTLE, 1, 5, 9, 1, 1, 0, 2, 1, 7, 1, 2), (CASTLE, 1, 5, 9, 0, 3, 2, 0, MORE, 0, 0, 0),
                     (CASTLE, 1, 5, 9, 0, 2, 1, 1, 0, 0, 0, 0)):
            self.assertTrue(right(good), good)
        for bad in ((CASTLE, 0, 5, 9, 1, 1, 0, 1, 0, 0, 0, 0), (CASTLE, 1, 0, 9, 1, 1, 0, 1, 0, 0, 0, 0),
                    (CASTLE, 1, 5, 9, 2, 1, 0, 1, 0, 0, 0, 0), (CASTLE, 1, 5, 9, 1, 0, 0, 1, 0, 0, 0, 0),
                    (CASTLE, 1, 5, 9, 1, 4, 0, 1, 0, 0, 0, 0), (CASTLE, 1, 5, 9, 1, 1, 3, 1, 0, 0, 0, 0),
                    (CASTLE, 1, 5, 9, 1, 1, 0, 1, 1, 7, 1, 1), (CASTLE, 1, 5, 9, 1, 1, 0, 1, 1, 7, 2, 0)):
            self.assertFalse(right(bad), bad)

    def test_what_a_flag_is_taken_back_by_is_told_when_it_is_wanted(self):
        got = reading(*((int(m), *s) for m, t in SETS.items() for s in t["sets"] if s[1] != 77))
        rows, kinds = event_asks.settle(got, ASKED, False)
        self.assertEqual(rows, ROWS)
        self.assertEqual(kinds, {"sets": 3, "clears": 1, "ranges": 0, "picks": 1, "at_once": 1, "in_time": 1})
        rows, kinds = event_asks.settle(got, ASKED, True)
        self.assertEqual(len(rows), 6)
        self.assertIn((CASTLE, 700, 2, 3406, False, 1, 1, 6001, 1, 0), rows)
        self.assertEqual((kinds["ranges"], kinds["at_once"]), (1, 2))

    def test_two_steps_that_ask_the_same_count_once(self):
        one = (3405, 700, 1, 1, 0, 1, 1, 9, 1, 0)
        rows, _ = event_asks.settle(reading((CASTLE, 1, *one), (CASTLE, 2, *one), (CASTLE, 3, 3405, 700, 1, 1, 0, 1, 1, 9, 0, 1)),
                                    ASKED, False)
        self.assertEqual([r[2:] for r in rows], [(1, 3405, True, 1, 1, 9, 0, 1), (2, 3405, True, 1, 1, 9, 1, 0)])

    def test_a_step_whose_flags_don_t_add_up_is_no_answer(self):
        with self.assertRaises(DevkitError):
            event_asks.settle(reading((CASTLE, 1, 3405, 700, 1, 1, 0, 1, 2, 9, 1, 0)), ASKED, False)

    def test_what_the_log_says_of_them(self):
        self.assertEqual(event_asks.told(ROWS, [*ASKED, 4]), {
            "asked": 4, "events": 3, "set": 3, "never": 1, "steps": 3, "none": 1, "some": 1, "many": 1, "ruled": 1, "several": 1,
            "vague": 0, "flags": 3})


class JobTest(unittest.TestCase):
    def test_a_share_file_needs_both_labels(self):
        j = check(job([READ, TALKS, WRITE]))
        self.assertEqual(jobs.columns_of(j)["asks"], list(event_asks.COLUMNS))
        said = jobs.preview(j)["reads"]
        self.assertIn("before they set 3 flags that the job names,", said[0])
        self.assertIn("the flags that the event scripts ask, as `asks` has them", said[1])
        self.assertIn("the flags that the event scripts ask", jobs.summary(j))
        for notes, where in ((["event_asks"], "ops[2].tables[1]"), (["talk_flags", "script_flags"], "ops[2].tables[0]")):
            got = refusals(job([READ, TALKS, dict(WRITE, notes=notes)]))
            self.assertEqual([r.where for r in got], [where])

    def test_the_flags_are_named_or_found_and_not_both(self):
        one = {"op": "write_share", "name": "b", "tables": ["said"], "columns": {"said": ["flag"]}, "notes": ["talk_flags"]}
        for ops in ([READ, dict(TALKS, flags=[5]), one], [READ, {"op": "read_talks", "as": "said"}, one]):
            self.assertIn("ops[1]", [r.where for r in refusals(job(ops))])
        flags_ = {"op": "read_flags", "as": "asks", "flags": [5]}
        for first in (flags_, dict(READ, **{"as": "others"})):
            self.assertEqual([r.where for r in refusals(job([first, TALKS, one]))], ["ops[1].from"])
        narrowed = {"op": "distinct", "as": "few", "rows": "asks", "by": ["asked"]}
        self.assertIn("ops[2].from", [r.where for r in refusals(job([READ, narrowed, dict(TALKS, **{"from": "few"}), one]))])

    def test_the_bounds(self):
        write = {"op": "write_share", "name": "b", "tables": ["asks"], "columns": {"asks": ["flag"]}, "notes": ["event_asks"]}
        check(job([dict(READ, flags=list(range(1, 201)), clears=True), write]))
        self.assertEqual([r.where for r in refusals(job([dict(READ, flags=list(range(1, 202))), write]))], ["ops[0].flags"])
        self.assertEqual([r.where for r in refusals(job([dict(READ, clears=1), write]))], ["ops[0].clears"])
        self.assertIn(", or take one back", jobs.preview(check(job([dict(READ, clears=True), write])))["reads"][0])


class ReadAsksTest(tt.ReaderBase):
    def setUp(self):
        super().setUp()
        self.db.import_tables({textdb.LEADS["character_names"][0]: {1: "Quillon Marrowgate"}},
                              container=textdb.LEAD_CONTAINERS[0], language="engus", sha256="c" * 64, skipped=0)
        what = mock.patch.object(places, "candidates", lambda: [CASTLE, SQUARE, *range(12000000, 12000300)])
        what.start()
        self.addCleanup(what.stop)
        self.plan({"tables": {}, "scripts": SETS, "talks": SAID})

    def run_it(self, *ops: dict, name: str = "en-0950-dp53", state: str = "done") -> dict:
        doc = {"format": jobs.FORMAT, "id": name, "title": "x", "ops": list(ops or (READ, TALKS, dict(WRITE, name=name)))}
        return self.run_job(json.dumps(doc).encode(), state=state)

    def shared(self, name: str = "en-0950-dp53") -> dict:
        return json.loads((self.p.share / (name + ".json")).read_text("utf-8"))

    def test_the_events_steps_and_the_talks_that_set_what_they_ask(self):
        _, seq = logbook.lines_after(0, limit=0)
        self.run_it()
        d = self.shared()
        self.assertEqual(d["notes"], ["event_asks", "talk_flags"])
        self.assertEqual([[tuple(r) for r in t["rows"]] for t in d["tables"]], [ROWS, SPOKEN])
        said = "\n".join(x["msg"] for x in logbook.lines_after(seq)[0])
        for words in ("120 steps set or take back some flag, 2 of them with no way to them; 140 steps go to another step, 4 of them",
                      "3 steps set a flag asked about, 1 take one back: not told; of those told 0 do it to a range, 1 to one of a "
                      "range, 1 as the map starts, 1 after some time alone",
                      "3 steps in 3 events for 3 flags asked about; 3 are set, 0 are set by no script that was read",
                      "5 rows; 1 steps ask no flag, 1 up to 8 besides those asked about, 1 more",
                      "3 flags that the event scripts ask, 0 of them named by the job",
                      "1 steps in 1 scripts for 3 flags asked about; 1 are set, 0 are cleared, 2 are neither",
                      "2 rows; 0 steps ask no flag, 1 up to 8"):
            self.assertIn(words, said)
        for word in ("3405", "6001", "311", str(CASTLE), str(self.p.root)):
            self.assertNotIn(word, said)

    def test_no_flag_asked_leaves_the_talks_unread(self):
        self.plan({"tables": {}, "scripts": {str(NO_MAP): SETS[str(NO_MAP)]}, "talks": {}})
        self.run_it(name="en-0951-dp53")
        self.assertEqual([len(t["rows"]) for t in self.shared("en-0951-dp53")["tables"]], [1, 0])

    def test_a_flag_nobody_asked_about_is_no_answer(self):
        self.plan({"tables": {}, "scripts": {str(CASTLE): dict(SETS[str(CASTLE)], stray=1)}, "talks": SAID})
        self.assertIn("a form DataPiler does not know", json.dumps(self.run_it(state="failed")))

    def test_the_rows_of_both_steps_count_together(self):
        many = [[k + 1, 3405, 1000 + k, 1, 1, 0, 1, 1, 6001, 1, 0] for k in range(3000)]
        self.plan({"tables": {}, "scripts": {str(CASTLE): {"sets": many}}, "talks": SAID})
        card = json.dumps(self.run_it(name="en-0952-dp53", state="failed"))
        self.assertIn("3,002 rows", card)
        self.assertIn("DP53", card)

    def test_more_flags_than_one_reading_looks_for(self):
        many = [[k // 8 + 1, 3405, 1000 + k // 8, 1, 1, 0, 1, 8, 6001 + k, 1, 0] for k in range(1032)]
        self.plan({"tables": {}, "scripts": {str(CASTLE): {"sets": many}}, "talks": SAID})
        self.assertIn("1,032 flags, and one reading looks for 1,024 at most", json.dumps(self.run_it(name="en-0953-dp53", state="failed")))


if __name__ == "__main__":
    unittest.main()
