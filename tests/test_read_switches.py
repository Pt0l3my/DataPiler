"""read_switches (DP50, settled S123): which flags the game's event scripts ask before they switch a character that a job names
on or off, through EldenNet's reader. The helper process is DataPiler's own; the library in it is a stand-in (reader_standin.py)
with invented numbers. Covered: the job's list and its bounds, whose body a step switches, the counts in the log, the 3,000 rows
at most, and the label a share file needs."""

import _repo  # noqa: F401

import ctypes
import json
import struct
import unittest
from unittest import mock

import test_read_text as tt
from datapiler import devkit_helper, guard, jobs, logbook, places, scripts, switches, textdb
from test_jobs_check import check, job, refusals

CASTLE, SQUARE, CAVE, NONE = 10000000, 60433900, 31050000, scripts.NO_MAP
WHO = [5230000, 5230001, 7770000, 8880000]
READ = {"op": "read_switches", "as": "switched", "characters": WHO}
ALL = [c for c, _ in switches.COLUMNS]
WRITE = {"op": "write_share", "name": "set", "tables": ["switched"], "columns": {"switched": ALL},
         "notes": ["script_switches"]}
NONE8 = [0] * 8


def eight(*numbers):
    return [*numbers, *NONE8[len(numbers):]]


BODIES = {
    # its number, row, type and groups
    str(CASTLE): {"bodies": [[10000700, 5230000, 2, eight(10005100, 31055100)], [10000701, 5230001, 2, eight(10005100)],
                             [10000702, 4, 2, eight(10005100, 10005200)]]},
    str(SQUARE): {"bodies": [[1043390700, 5230000, 2, NONE8], [0, 7770000, 10, eight(1043395100)]], "characters": 30}}
SCRIPTS = {
    # body, event, on, after, asks, ways, the flags, and on which ways each has to be set and on which clear
    str(CASTLE): {"switches": [[10000700, 10002800, 0, 0, 0, 1, NONE8, NONE8, NONE8],
                               [10000700, 10002800, 1, 2, 2, 2, eight(3443, 3463), eight(3, 1), eight(0, 2)],
                               [10005100, 10002900, 0, 1, 1, 0, eight(118), NONE8, NONE8],
                               [10000702, 10002900, 0, 0, 1, 1, eight(119), eight(1), NONE8],
                               [10005200, 10002900, 0, 0, 1, 1, eight(120), eight(1), NONE8]]},
    str(CAVE): {"switches": []},
    str(NONE): {"switches": [[1043390700, 900, 1, 2, 9, 0, NONE8, NONE8, NONE8],
                             [1043395100, 901, 0, 0, 1, 1, eight(9101), NONE8, NONE8]]}}
PAD = (0,) * 21
ROWS = [(0, 0, 7770000, 901, False, True, 1, 1, 9101, 0, 0, *PAD),
        (0, 1043390700, 5230000, 900, True, False, -1, 0, 0, 0, 0, *PAD),
        (CASTLE, 10000700, 5230000, 10002800, False, True, 0, 1, 0, 0, 0, *PAD),
        (CASTLE, 10000700, 5230000, 10002800, True, False, 2, 2, 3443, 3, 0, 3463, 1, 2, *PAD[3:]),
        (CASTLE, 10000700, 5230000, 10002900, False, True, 1, 0, 118, 0, 0, *PAD),
        (CASTLE, 10000701, 5230001, 10002900, False, True, 1, 0, 118, 0, 0, *PAD)]


def reading(cramped=0):
    zero = dict.fromkeys(switches.COUNTS, 0)
    return switches.Reading(
        scripts=[scripts.Script(CASTLE, 0, zero)], rows=[(int(m), *head, *flags, *set_, *clear) for m, s in SCRIPTS.items()
                                                        for *head, flags, set_, clear in s["switches"]
                                                        if head[0] not in (10000702, 10005200)],
        maps=[switches.Map(CASTLE, 0, 73, 40, 2, 2, cramped)],
        bodies=[(int(m), e, row, t, *groups) for m, b in BODIES.items() for e, row, t, groups in b["bodies"] if row in WHO])


class SettleTest(unittest.TestCase):
    def test_the_helper_hands_over_the_library_s_own_records(self):
        self.assertEqual(ctypes.sizeof(devkit_helper._Body) + 4, switches.BODY.size)
        self.assertEqual(struct.calcsize("<30I") + 4, switches.RECORD.layout.size)
        self.assertEqual(ctypes.sizeof(devkit_helper._Switch) + 4, switches.RECORD.layout.size)
        self.assertEqual([n for n, _ in devkit_helper._SwitchCount._fields_], [*switches.COUNTS, "header"])
        self.assertEqual([n for n, _ in devkit_helper._BodyCount._fields_], list(switches.BODY_COUNTS))
        self.assertEqual((devkit_helper.NO_MAP, devkit_helper.BODIES_MOST), (scripts.NO_MAP, switches.NAMED_MOST))

    def test_what_the_library_never_gives(self):
        def right(asks=2, asked=(5, 9), set_=(3, 1), clear=(0, 2), ways=2, **more):
            r = dict({"body": 7, "event": 3, "on": 1, "after": 2}, **more)
            return switches.RECORD.right((CAVE, r["body"], r["event"], r["on"], r["after"], asks, ways, *eight(*asked),
                                          *eight(*set_), *eight(*clear)))

        self.assertTrue(right())
        self.assertTrue(right(0, (), (), (), 1) and right(9, (), (), (), 0) and right(8, range(1, 9), (), (), 0) and
                        right(1, (5,), (2 ** 16 - 1,), (), 16))
        for wrong in (dict(body=0), dict(on=2), dict(after=3), dict(asks=10, asked=(), set_=(), clear=(), ways=0),
                      dict(asks=1), dict(asks=3), dict(asked=(9, 5)), dict(asked=(5, 5)), dict(ways=1), dict(ways=0),
                      dict(ways=17), dict(set_=(3, 3)), dict(asks=9), dict(asks=9, asked=(), set_=(), clear=()),
                      dict(asks=1, asked=(0,), set_=(), clear=()), dict(asks=1, asked=(5,)),
                      dict(asks=1, asked=(5,), set_=(1, 1), clear=())):
            self.assertFalse(right(**wrong), wrong)

    def test_a_step_counts_for_each_body_it_switches(self):
        self.assertEqual(switches.settle(reading()), ROWS)

    def test_groups_are_left_out_when_the_records_have_no_room_for_them(self):
        self.assertEqual(switches.settle(reading(2)), ROWS)                # one in twenty
        self.assertEqual(switches.settle(reading(3)), ROWS[1:4])

    def test_a_number_that_begins_like_its_map_s(self):
        for map_, number, want in ((12080000, 12080700, True), (12080000, 12090700, False), (60433900, 1043390700, True),
                                   (61454200, 2045420700, True), (60433900, 2043390700, False), (60433902, 1043390700, True),
                                   (CASTLE, 10005100, True), (CASTLE, 31055100, False)):
            self.assertEqual(switches._of_map(map_, number), want, (map_, number))

    def test_what_the_log_says_of_them(self):
        c = switches.told(reading(), ROWS, WHO)
        self.assertEqual({k: c[k] for k in ("asked", "met", "bodies", "own", "own_of_map", "in_groups", "group_numbers",
                                           "groups_of_map", "groups")}, {
            "asked": 4, "met": 3, "bodies": 4, "own": 3, "own_of_map": 3, "in_groups": 3, "group_numbers": 4,
            "groups_of_map": 3, "groups": 3})
        self.assertEqual({k: c[k] for k in ("named_own", "named_groups", "switched", "who", "off", "off_plain", "off_then_on")}, {
            "named_own": 2, "named_groups": 2, "switched": 4, "who": 3, "off": 3, "off_plain": 1, "off_then_on": 1})
        self.assertEqual({k: c[k] for k in ("none", "some", "many", "at_start", "after_time", "ruled", "several", "vague",
                                           "flags")}, {
            "none": 1, "some": 4, "many": 1, "at_start": 4, "after_time": 1, "ruled": 1, "several": 1, "vague": 2, "flags": 4})


class JobTest(unittest.TestCase):
    def test_a_share_file_needs_the_label(self):
        j = check(job([READ, WRITE]))
        self.assertFalse(j.uses_link)
        self.assertEqual(jobs.columns_of(j)["switched"], list(switches.COLUMNS))
        self.assertIn("4 characters", jobs.preview(j)["reads"][0])
        self.assertIn("4 characters that the job names", jobs.summary(j))
        for notes in ([], ["great_fights", "script_flags"], ["map_coords", "summary"]):
            got = refusals(job([READ, dict(WRITE, notes=notes)]))
            self.assertEqual([r.where for r in got], ["ops[1].tables[0]"])
            self.assertIn("DP50", got[0].text)
        self.assertIn("script_switches", guard.LABELS)

    def test_a_count_by_the_numbers_themselves_is_held_to_the_label_too(self):
        write = {"op": "write_share", "name": "n", "tables": ["n"]}
        for by, right in ((["entityId"], False), (["npcParamId"], False), (["event"], False), (["flag3"], False),
                          (["on", "start", "flags"], True)):
            ops = [READ, {"op": "count", "as": "n", "rows": "switched", "by": by},
                   dict(write, columns={"n": [*by, "count"]})]
            if right:
                check(job(ops))
            else:
                self.assertEqual([r.where for r in refusals(job(ops))], ["ops[2].tables[0]"], by)

    def test_the_list_s_bounds(self):
        def wrong(*lists):
            ops = [{"op": "read_switches", "as": "t%d" % k, "characters": v} for k, v in enumerate(lists)]
            return [r.where for r in refusals(job([*ops, {"op": "write_local", "name": "n", "tables": ["t0"]}]))]

        check(job([dict(READ, characters=list(range(1, 501))), WRITE]))
        check(job([dict(READ, characters=[2 ** 31 - 1]), WRITE]))
        self.assertEqual(wrong(list(range(1, 502))), ["ops[0].characters"])
        self.assertEqual(wrong(list(range(1, 402)), list(range(1, 101))), ["ops[1].characters"])     # over the whole job
        for v in ([], 5, "9101", {"9101": 1}, None):
            self.assertEqual(wrong(v), ["ops[0].characters"])
        self.assertEqual(wrong([1, 0, -1, 2 ** 31, True, 1.0, "2", 3, 3]), ["ops[0].characters[%d]" % k for k in (
            1, 2, 3, 4, 5, 6, 8)])
        self.assertTrue(refusals(job([{"op": "read_switches", "as": "switched"}, WRITE])))


class ReadSwitchesTest(tt.ReaderBase):
    def setUp(self):
        super().setUp()
        # The game's text read through the devkit once: with it came EldenNet's words on safe use.
        self.db.import_tables({textdb.LEADS["character_names"][0]: {1: "Quillon Marrowgate"}},
                              container=textdb.LEAD_CONTAINERS[0], language="engus", sha256="c" * 64, skipped=0)
        what = mock.patch.object(places, "candidates", lambda: [CASTLE, SQUARE, CAVE, *range(12000000, 12000300)])
        what.start()
        self.addCleanup(what.stop)
        self.play()

    def play(self, bodies=BODIES, scripts_=SCRIPTS):
        self.plan({"tables": {}, "bodies": bodies, "scripts": scripts_})

    def run_it(self, *ops: dict, name: str = "en-0923-dp50", state: str = "done") -> dict:
        doc = {"format": jobs.FORMAT, "id": name, "title": "x", "ops": list(ops or (READ, dict(WRITE, name=name)))}
        return self.run_job(json.dumps(doc).encode(), state=state)

    def shared(self, name: str = "en-0923-dp50") -> dict:
        return json.loads((self.p.share / (name + ".json")).read_text("utf-8"))

    def test_the_rows_reach_the_share_file_and_counts_the_log(self):
        _, seq = logbook.lines_after(0, limit=0)
        self.run_it()
        self.assertEqual(self.shared()["notes"], ["script_switches"])
        self.assertEqual([tuple(r) for r in self.shared()["tables"][0]["rows"]], ROWS)
        said = "\n".join(x["msg"] for x in logbook.lines_after(seq)[0])
        for words in ("3 scripts read, 0 not",
                      "2 maps read, 0 not; 39 characters stand on them, 8 of them in a group, 0 without room for groups: the "
                      "groups are used",
                      "3 of 4 characters asked about stand somewhere, with 4 bodies, 3 with a number of their own (3 like their "
                      "map's), 3 in groups: 4 numbers of groups (3 like their map's), 3 different",
                      "150 steps switch some bodies, 3 of them with no way to them; 210 steps go to another step, 6 of them to one "
                      "that isn't there; 9 left out",
                      "5 steps for 2 numbers of bodies and 2 of groups; 4 bodies of 3 characters are switched, 3 of them off as "
                      "the map starts, 1 with no flag asked, and 1 of those that are off are switched on somewhere",
                      "6 rows, 4 as the map starts (1 steps after some time alone); 1 ask no flag, 4 up to 8, 1 more; 1 have a "
                      "flag that every way needs, 1 several ways, 2 more ways than are followed; 4 different flags"):
            self.assertIn(words, said)
        for word in ("3443", "10002800", "5230000", "1043390700", "10005100", str(self.p.root)):
            self.assertNotIn(word, said)

    def test_nobody_else_is_handed_on(self):
        self.run_it(dict(READ, characters=[7770000]), dict(WRITE, name="en-0924-dp50"), name="en-0924-dp50")
        self.assertEqual([tuple(r) for r in self.shared("en-0924-dp50")["tables"][0]["rows"]], ROWS[:1])

    def test_a_character_that_stands_nowhere_gives_an_empty_table(self):
        self.run_it(dict(READ, characters=[8880000]), dict(WRITE, name="en-0925-dp50"), name="en-0925-dp50")
        self.assertEqual(self.shared("en-0925-dp50")["tables"][0]["rows"], [])

    def test_what_nobody_asked_about_stops_the_reading(self):
        self.play(bodies={str(CASTLE): dict(BODIES[str(CASTLE)], stray=1)})
        self.run_it(state="failed")
        self.play(scripts_={str(CASTLE): dict(SCRIPTS[str(CASTLE)], stray=1)})
        self.run_it(READ, dict(WRITE, name="en-0927-dp50"), name="en-0927-dp50", state="failed")

    def test_more_rows_than_dp50_allows_fail_and_are_never_cut_short(self):
        def many(n):
            return {str(CASTLE): {"switches": [[10000700, e, 0, 0, 0, 1, NONE8, NONE8, NONE8] for e in range(1, n + 1)]}}

        self.play(scripts_=many(3000))
        self.run_it()
        self.assertEqual(len(self.shared()["tables"][0]["rows"]), 3000)
        self.play(scripts_=many(3001))
        self.assertIn("3,001 rows, and a job may give 3,000 at most", json.dumps(self.run_it(
            READ, dict(WRITE, name="en-0926-dp50"), name="en-0926-dp50", state="failed")))
        self.assertFalse((self.p.share / "en-0926-dp50.json").exists())

    def test_too_many_numbers_for_one_reading(self):
        self.play(bodies={str(CASTLE): {"bodies": [[1 + 9 * k, 5230000, 2, list(range(2 + 9 * k, 10 + 9 * k))]
                                                   for k in range(911)]}})
        self.assertIn("more numbers on the maps than one reading looks for", json.dumps(self.run_it(state="failed")))

    def test_a_map_or_a_script_that_can_t_be_read_is_marked_in_the_file(self):
        for bodies, scripts_ in ((dict(BODIES, **{str(CAVE): {"answer": 7}}), SCRIPTS),
                                 (BODIES, dict(SCRIPTS, **{str(SQUARE): {"answer": 7}}))):
            name = "en-0928-dp50" if bodies is BODIES else "en-0929-dp50"
            self.play(bodies, scripts_)
            self.run_it(READ, dict(WRITE, name=name), name=name)
            self.assertEqual(self.shared(name)["notes"], ["script_switches", "maps_unread"])

    def test_the_words_on_safe_use_come_first(self):
        self.db.remove(textdb.LEAD_CONTAINERS[0], "engus")
        self.assertIn("safe use", json.dumps(self.run_it(state="failed")))


if __name__ == "__main__":
    unittest.main()
