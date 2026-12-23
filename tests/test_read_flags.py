"""read_flags (DP44 and DP48, settled S119 and S121): where the game's event scripts set a flag that a job names, or take it back, through
EldenNet's reader. The helper process is DataPiler's own; the library in it is a stand-in (reader_standin.py) with invented
numbers. Covered: the job's list and its bounds, what is kept, the counts in the log, and the label a share file needs."""

import _repo  # noqa: F401

import json
import struct
import unittest
from unittest import mock

import test_read_text as tt
from datapiler import devkit_helper, flags, jobs, logbook, places, scripts, textdb
from test_jobs_check import check, job, refusals

CASTLE, SQUARE, CAVE, NONE = 10000000, 60433900, 31050000, scripts.NO_MAP
ALONE, RANGE, ONE = flags.ALONE, flags.RANGE, flags.ONE_OF_RANGE
ASKED = [9101, 310, 118, 9410]
READ = {"op": "read_flags", "as": "places", "flags": ASKED}
ALL = [c for c, _ in flags.COLUMNS]
WRITE = {"op": "write_share", "name": "set", "tables": ["places"], "columns": {"places": ALL}, "notes": ["script_flags"]}
SCRIPTS = {
    # flag, event, sets, how, kind, first, last
    str(CASTLE): {"flags": [[9101, 10002800, 1, ALONE, 66, 9101, 9101], [9101, 10002900, 1, ALONE, 69, 9101, 9101],
                            [9101, 10002900, 1, RANGE, 22, 9101, 9101], [77, 10002900, 1, ALONE, 66, 77, 77],
                            [310, 5, 1, ALONE, 50, 310, 310]]},
    str(CAVE): {"flags": [[9101, 90005300, 1, ALONE, 66, 9101, 9101]]},
    str(NONE): {"flags": [[310, 900, 0, RANGE, 22, 300, 319], [310, 900, 0, RANGE, 22, 310, 330],
                          [118, 900, 0, ALONE, 66, 118, 118]]}}
ROWS = [(118, 0, 900, False, 118, 118), (310, 0, 900, False, 300, 319), (310, 0, 900, False, 310, 330),
        (9101, CASTLE, 10002800, True, 9101, 9101), (9101, CASTLE, 10002900, True, 9101, 9101),
        (9101, CAVE, 90005300, True, 9101, 9101)]


def reading(rows, ranges=0, odd=0):
    zero = dict.fromkeys(flags.COUNTS, 0)
    return scripts.Reading(scripts=[scripts.Script(CAVE, 0, dict(zero, ranges=ranges, odd_ranges=odd))], rows=rows)


class SettleTest(unittest.TestCase):
    def test_the_helper_hands_over_the_library_s_own_flag(self):
        self.assertEqual(struct.calcsize("<7I") + 4, flags.RECORD.layout.size)
        self.assertEqual([n for n, _ in devkit_helper._FlagCount._fields_], [*flags.COUNTS, "header"])
        self.assertEqual([n for n, _ in devkit_helper._Flag._fields_][-2:], ["first", "last"])
        good = (CAVE, 5, 1, 1, RANGE, 22, 4, 6)
        self.assertTrue(flags.RECORD.right(good))
        for first, last in ((6, 9), (1, 4)):                  # a range that doesn't hold the flag is no answer
            self.assertFalse(flags.RECORD.right((*good[:6], first, last)))

    def test_a_kind_of_step_that_isn_t_known_is_left_out(self):
        got, kinds = flags.settle(reading([(CAVE, 5, 1, 1, ALONE, 66, 5, 5), (CAVE, 5, 2, 1, ALONE, 50, 5, 5),
                                           (CAVE, 5, 1, 1, ALONE, 69, 5, 5), (NONE, 5, 1, 0, ALONE, 2, 5, 5)]))
        self.assertEqual(got, [(5, 0, 1, False, 5, 5), (5, CAVE, 1, True, 5, 5)])
        self.assertEqual(kinds, [flags.Kind(2, 1, True), flags.Kind(50, 1, False), flags.Kind(66, 1, True),
                                 flags.Kind(69, 1, True)])
        self.assertEqual(flags.settle(reading([])), ([], []))

    def test_ranges_are_believed_when_their_steps_are_laid_out_as_ranges(self):
        rows = [(CAVE, 5, 1, 1, RANGE, 22, 1, 9), (CAVE, 5, 2, 0, ONE, 17, 5, 6), (CAVE, 5, 3, 1, ALONE, 66, 5, 5)]
        self.assertEqual(len(flags.settle(reading(rows, 40, 2))[0]), 3)
        got, kinds = flags.settle(reading(rows, 40, 3))
        self.assertEqual(got, [(5, CAVE, 3, True, 5, 5)])
        self.assertEqual([k.kept for k in kinds], [True, False, False])

    def test_what_the_log_says_of_them(self):
        self.assertEqual(flags.told(ROWS, ASKED), {"asked": 4, "set": 1, "never": 3, "many": 1, "back": 2})


class JobTest(unittest.TestCase):
    def test_a_share_file_needs_the_label(self):
        j = check(job([READ, WRITE]))
        self.assertFalse(j.uses_link)
        self.assertEqual(jobs.columns_of(j)["places"], list(flags.COLUMNS))
        self.assertIn("4 flags", jobs.preview(j)["reads"][0])
        self.assertIn("4 flags that the job names", jobs.summary(j))
        for notes in ([], ["great_fights"], ["map_coords", "summary"]):
            got = refusals(job([READ, dict(WRITE, notes=notes)]))
            self.assertEqual([r.where for r in got], ["ops[1].tables[0]"])
            self.assertIn("DP44", got[0].text)

    def test_the_label_lets_no_fight_through_nor_the_fights_label_a_flag(self):
        both = {"op": "write_share", "name": "b", "tables": ["fights", "places"], "columns": {
            "fights": ["number"], "places": ["flag"]}}
        ops = [{"op": "read_fights", "as": "fights"}, READ]
        self.assertEqual([r.where for r in refusals(job([*ops, dict(both, notes=["script_flags"])]))], ["ops[2].tables[0]"])
        self.assertEqual([r.where for r in refusals(job([*ops, dict(both, notes=["great_fights"])]))], ["ops[2].tables[1]"])
        check(job([*ops, dict(both, notes=["great_fights", "script_flags"])]))

    def test_a_count_by_the_numbers_themselves_is_held_to_the_label_too(self):
        write = {"op": "write_share", "name": "n", "tables": ["n"]}
        for by, right in ((["flag"], False), (["event"], False), (["sets"], True)):
            ops = [READ, {"op": "count", "as": "n", "rows": "places", "by": by},
                   dict(write, columns={"n": [*by, "count"]})]
            if right:
                check(job(ops))
            else:
                self.assertEqual([r.where for r in refusals(job(ops))], ["ops[2].tables[0]"])

    def test_the_list_s_bounds(self):
        def wrong(*lists):
            ops = [{"op": "read_flags", "as": "t%d" % k, "flags": v} for k, v in enumerate(lists)]
            return [r.where for r in refusals(job([*ops, {"op": "write_local", "name": "n", "tables": ["t0"]}]))]

        check(job([dict(READ, flags=list(range(1, 201))), WRITE]))
        check(job([dict(READ, flags=[2 ** 32 - 1]), WRITE]))
        self.assertEqual(wrong(list(range(1, 202))), ["ops[0].flags"])
        self.assertEqual(wrong(list(range(1, 102)), list(range(1, 101))), ["ops[1].flags"])     # over the whole job
        for v in ([], 5, "9101", {"9101": 1}, None):
            self.assertEqual(wrong(v), ["ops[0].flags"])
        self.assertEqual(wrong([1, 0, -1, 2 ** 32, True, 1.0, "2", 3, 3]), ["ops[0].flags[%d]" % k for k in (
            1, 2, 3, 4, 5, 6, 8)])
        self.assertTrue(refusals(job([{"op": "read_flags", "as": "places"}, WRITE])))


class ReadFlagsTest(tt.ReaderBase):
    def setUp(self):
        super().setUp()
        # The game's text read through the devkit once: with it came EldenNet's words on safe use.
        self.db.import_tables({textdb.LEADS["character_names"][0]: {1: "Quillon Marrowgate"}},
                              container=textdb.LEAD_CONTAINERS[0], language="engus", sha256="c" * 64, skipped=0)
        what = mock.patch.object(places, "candidates", lambda: [CASTLE, SQUARE, CAVE, *range(12000000, 12000300)])
        what.start()
        self.addCleanup(what.stop)
        self.plan({"tables": {}, "scripts": SCRIPTS})

    def run_it(self, *ops: dict, name: str = "en-0920-dp44", state: str = "done") -> dict:
        doc = {"format": jobs.FORMAT, "id": name, "title": "x", "ops": list(ops or (READ, dict(WRITE, name=name)))}
        return self.run_job(json.dumps(doc).encode(), state=state)

    def shared(self, name: str = "en-0920-dp44") -> dict:
        return json.loads((self.p.share / (name + ".json")).read_text("utf-8"))

    def test_the_places_reach_the_share_file_and_counts_the_log(self):
        _, seq = logbook.lines_after(0, limit=0)
        self.run_it()
        self.assertEqual(self.shared()["notes"], ["script_flags"])
        self.assertEqual([tuple(r) for r in self.shared()["tables"][0]["rows"]], ROWS)
        said = "\n".join(x["msg"] for x in logbook.lines_after(seq)[0])
        for words in ("3 scripts read, 0 not", "21 steps set one flag or take it back, 6 do it to a range, 0 of the ranges' "
                      "kinds are laid out otherwise; 3 events have the number of a flag asked about",
                      "steps of kind 50 gave 1 places: left out", "steps of kind 66 gave 3 places: kept",
                      "6 places for 4 flags asked about; 1 are set, 1 of them in more than one place, 2 are taken back, 3 are "
                      "set by no script that was read"):
            self.assertIn(words, said)
        for word in ("9101", "9410", "10002800", "330", str(self.p.root)):
            self.assertNotIn(word, said)

    def test_a_flag_nobody_asked_about_is_never_handed_on(self):
        self.run_it(dict(READ, flags=[77]), dict(WRITE, name="en-0921-dp44"), name="en-0921-dp44")
        self.assertEqual([tuple(r) for r in self.shared("en-0921-dp44")["tables"][0]["rows"]], [(77, CASTLE, 10002900, True, 77, 77)])

    def test_flags_that_no_script_sets_give_an_empty_table(self):
        self.run_it(dict(READ, flags=[5]), dict(WRITE, name="en-0922-dp44"), name="en-0922-dp44")
        self.assertEqual(self.shared("en-0922-dp44")["tables"][0]["rows"], [])

    def test_a_script_that_can_t_be_read_is_marked_in_the_file(self):
        self.plan({"tables": {}, "scripts": dict(SCRIPTS, **{str(SQUARE): {"answer": 7}})})
        self.run_it()
        self.assertEqual(self.shared()["notes"], ["script_flags", "maps_unread"])

    def test_the_words_on_safe_use_come_first(self):
        self.db.remove(textdb.LEAD_CONTAINERS[0], "engus")
        self.assertIn("safe use", json.dumps(self.run_it(state="failed")))


if __name__ == "__main__":
    unittest.main()
