"""list_movements and list_plays (DP66, settled S146): which of the movements that a job names the game's characters have, and where
its event scripts have one of them play one. The helper process is DataPiler's own; the library in it is a stand-in
(reader_standin.py) with invented numbers."""

import _repo  # noqa: F401

import ctypes
import json
import unittest
from unittest import mock

import test_read_text as tt
from datapiler import devkit_helper, guard, jobs, logbook, movements, places, plays, runner, scripts, switches, textdb
from datapiler.devkit_text import _Wrong
from test_jobs_check import check, job, refusals
from test_schema import SCHEMA, Validator

CASTLE, SQUARE, NONE = 10000000, 60433900, scripts.NO_MAP
BODIES, NAMED, WHO = [0, 100, 2010, 7777], [5010, 90000, 320005010], [5230000, 5230001, 7770000]
MOVES = {"op": "list_movements", "as": "t_moves", "bodies": BODIES, "movements": NAMED}
PLAYS = {"op": "list_plays", "as": "t_plays", "characters": WHO, "movements": NAMED}


def write(name: str, *tables: str, notes=("movements", "script_plays"), **other) -> dict:
    whole = {"t_moves": movements.COLUMNS, "t_plays": plays.COLUMNS}
    return {"op": "write_share", "name": name, "tables": list(tables), "columns": {t: [c for c, _ in whole[t]] for t in tables},
            "notes": list(notes), **other}


# binders, split, by_set, unread, why, files, agree, tables, tables_amiss, entries, looked, silent
THERE = {"0": {"count": [9, 2, 6, 0, 0, 5000, 4990, 12, 0, 6000, 2, 1], "has": {"5010": [0, 2, 1500, 1], "320005010": [1, 1, 0, 0]}},
         "100": {"count": [2, 1, 0, 1, 7, 40, 40, 1, 1, 0, 1, 0], "has": {"90000": [1, 0, 2333, 0]}},
         "2010": {"count": [1, 0, 0, 1, 4, 0, 0, 0, 0, 0, 0, 0], "answer": 4, "has": {}}}
MOVED = [(0, 1, -1, False, 0, 0, False), (0, 1, 5010, False, 2, 1500, True), (0, 1, 320005010, True, 1, 0, False),
         (100, 2, -1, False, 0, 0, False), (100, 2, 90000, True, 0, 2333, False),
         (2010, 2, -1, False, 0, 0, False), (7777, 0, -1, False, 0, 0, False)]

NONE8 = [0] * 8
STAND = {str(CASTLE): {"bodies": [[10000700, 5230000, 2, [10005100, *NONE8[1:]]], [10000701, 5230001, 2, [10005100, *NONE8[1:]]],
                                  [10000702, 4, 2, NONE8]]},
         str(SQUARE): {"bodies": [[0, 7770000, 10, [1043395100, *NONE8[1:]]]]}}
SCRIPTS = {str(CASTLE): {"plays": [[10000700, 50, 2003, 18, 20000, 0], [10000700, 50, 2003, 18, 90000, 0], [10005100, 51, 2004, 14, -1, 10000],
                                   [10000701, 52, 2003, 99, 5010, 0], [10000702, 53, 2003, 18, 90000, 0]]},
           str(NONE): {"plays": [[1043395100, 900, 2004, 14, 90000, 10000]]}}
PLAYED = [(0, 900, 0, 7770000, 2, 90000, 10000, True), (CASTLE, 51, 10000700, 5230000, 2, -1, 10000, False),
          (CASTLE, 51, 10000701, 5230001, 2, -1, 10000, False), (CASTLE, 50, 10000700, 5230000, 1, 90000, 0, True),
          (CASTLE, 52, 10000701, 5230001, 3, 5010, 0, True), (CASTLE, 50, 10000700, 5230000, 1, 20000, 0, False)]


class FormTest(unittest.TestCase):
    def test_the_helper_hands_over_the_library_s_own_records(self):
        self.assertEqual(ctypes.sizeof(devkit_helper._Movement) + 4, movements.MOVEMENT.size)
        self.assertEqual(ctypes.sizeof(devkit_helper._Play) + 4, plays.LAYOUT.size)
        self.assertEqual([n for n, _ in devkit_helper._MovementCount._fields_], list(movements.COUNTS))
        self.assertEqual([n for n, _ in devkit_helper._PlayCount._fields_], [*plays.COUNTS, "header"])

    def test_what_the_library_never_gives(self):
        def gather(*records, answer=0, body=0, asked=(5010,)):
            steps = [(b"V", b"".join(movements.MOVEMENT.pack(*r) for r in records)),
                     (b"J", {"step": "movements", "body": body, "answer": answer, **dict.fromkeys(movements.COUNTS, 0)})]
            return movements.gather(steps, [0], asked)

        self.assertEqual(gather((0, 5010, 1, 1, 1500, 0)).bodies[0].has, ((5010, 1, 1, 1500, 0),))
        self.assertEqual(gather(answer=4).bodies[0].read, movements.IN_PART)
        for wrong in (lambda: gather((0, 5011, 1, 1, 0, 0)), lambda: gather((1, 5010, 1, 1, 0, 0)), lambda: gather(),
                      lambda: gather((0, 5010, 1, 5, 0, 0)), lambda: gather((0, 5010, 2, 1, 0, 0)), lambda: gather((0, 5010, 0, 1, 9, 0)),
                      lambda: gather((0, 5010, 0, 2, 0, 1)), lambda: gather((0, 5010, 1, 1, 9, 1)),
                      lambda: gather((0, 5010, 1, 1, 1500, 0), answer=4), lambda: gather((0, 5010, 1, 1, 0, 0), body=1)):
            with self.assertRaises(_Wrong):
                wrong()
        right = plays.record(NAMED).right
        self.assertTrue(right((CASTLE, 7, 50, 2003, 18, 1, 0)) and right((CASTLE, 7, 50, 2004, 14, -1, 10000)) and
                        right((CASTLE, 7, 50, 2003, 99, 5010, 0)))
        self.assertFalse(right((CASTLE, 0, 50, 2003, 18, 1, 0)) or right((CASTLE, 7, 50, 2003, 18, 1, 10000)) or
                         right((CASTLE, 7, 50, 2003, 99, 5011, 0)))

    def test_turns_stand_first_and_no_more_than_the_bound_is_told(self):
        got = switches.Reading(bodies=[(CASTLE, 700, 5, 2, *NONE8)], maps=[switches.Map(CASTLE, 0, 73, 1, 1, 0, 0)],
                               rows=[*((CASTLE, 700, n, 2003, 18, 77, 0) for n in range(600)), (CASTLE, 700, 700, 2003, 18, 5010, 0),
                                     (CASTLE, 700, 701, 2004, 14, 0, 10000)])
        listed = plays.settle(got, NAMED)
        self.assertEqual((listed.found, len(listed.rows), listed.plain, listed.named), (602, plays.ROWS_MOST, 1, 1))
        self.assertEqual([r[1] for r in listed.rows[:3]], [701, 700, 0])


class JobTest(unittest.TestCase):
    def test_a_share_file_needs_the_labels(self):
        ops = [MOVES, PLAYS, write("en-0901-dp66", "t_moves", "t_plays")]
        j = check(job(ops))
        self.assertFalse(j.uses_link)
        self.assertEqual(jobs.columns_of(j)["t_moves"], list(movements.COLUMNS))
        self.assertEqual(jobs.columns_of(j)["t_plays"], list(plays.COLUMNS))
        self.assertIn("3 characters", " ".join(jobs.preview(j)["reads"]))
        self.assertIn("3 movements that the job names", jobs.summary(j))
        with open(SCHEMA, encoding="utf-8") as f:
            schema = Validator(json.load(f))
        for op, bad in ((MOVES, {"bodies": [10_000]}), (MOVES, {"movements": []}), (PLAYS, {"movements": [0]}), (PLAYS, {"characters": [0]})):
            step = {"$ref": "#/$defs/op_" + op["op"]}
            self.assertTrue(schema.valid(op, step))
            self.assertFalse(schema.valid(dict(op, **bad), step), bad)
        for notes, where in (((), 2), (("movements",), 1), (("script_plays", "talk_steps"), 1)):
            got = refusals(job([MOVES, PLAYS, write("en-0901-dp66", "t_moves", "t_plays", notes=notes)]))
            self.assertEqual(len([r for r in got if r.where.startswith("ops[2].tables")]), where, notes)
        self.assertTrue({"movements", "script_plays"} <= set(guard.LABELS))

    def test_the_bounds_of_dp66(self):
        def wrong(moves=None, played=None):
            ops = [*([dict(MOVES, **moves)] if moves is not None else []), *([dict(PLAYS, **played)] if played is not None else [])]
            doc = job([*ops, write("en-0901-dp66", "t_moves" if moves is not None else "t_plays",
                                   notes=["movements" if moves is not None else "script_plays"])])
            try:
                check(doc)
                return []
            except jobs.JobRefused:
                return [r.where for r in refusals(doc)]

        self.assertEqual(wrong(moves={"bodies": list(range(30)), "movements": list(range(1, 61))}), [])
        for bodies in ([], list(range(31)), [10_000], [-1], [5, 5], [True], ["0"], 5):
            self.assertEqual(wrong(moves={"bodies": bodies}), ["ops[0].bodies"], bodies)
        for named in ([], list(range(1, 62)), 5):
            self.assertEqual(wrong(moves={"movements": named}), ["ops[0].movements"], named)
            self.assertEqual(wrong(played={"movements": named}), ["ops[0].movements"], named)
        self.assertEqual(wrong(moves={"movements": [1, 0, 1_000_000_000, 1, True]}), ["ops[0].movements[%d]" % k for k in (1, 2, 3, 4)])
        self.assertEqual(wrong(moves={"movements": list(range(1, 41))}, played={"movements": list(range(30, 61))}), [])
        self.assertEqual(wrong(moves={"movements": list(range(1, 41))}, played={"movements": list(range(30, 62))}), ["ops[1].movements"])
        self.assertEqual(wrong(played={"characters": list(range(1, 502))}), ["ops[0].characters"])
        self.assertEqual([r.where for r in refusals(job([MOVES, dict(MOVES, **{"as": "t_again"}), write("en-0901-dp66", "t_moves")]))],
                         ["ops[1]"])

    def test_they_wait_while_the_game_runs(self):
        for op in (movements.STEP, plays.STEP):
            self.assertIn(op, runner.GAME_CLOSED)
            self.assertIn(op, runner.READS_GAME)


class RunTest(tt.ReaderBase):
    def setUp(self):
        super().setUp()
        self.db.import_tables({textdb.LEADS["character_names"][0]: {1: "Quillon Marrowgate"}},
                              container=textdb.LEAD_CONTAINERS[0], language="engus", sha256="c" * 64, skipped=0)
        what = mock.patch.object(places, "candidates", lambda: [CASTLE, SQUARE, *range(12000000, 12000300)])
        what.start()
        self.addCleanup(what.stop)
        self.play()

    def play(self, there=THERE, scripts_=SCRIPTS):
        self.plan({"tables": {}, "movements": there, "bodies": STAND, "scripts": scripts_})

    def run_it(self, *ops: dict, name: str = "en-0923-dp66", state: str = "done") -> dict:
        doc = {"format": jobs.FORMAT, "id": name, "title": "x", "ops": list(ops or (MOVES, PLAYS, write(name, "t_moves", "t_plays")))}
        return self.run_job(json.dumps(doc).encode(), state=state)

    def rows(self, name: str = "en-0923-dp66") -> dict:
        doc = json.loads((self.p.share / (name + ".json")).read_text("utf-8"))
        return {t["name"]: [tuple(r) for r in t["rows"]] for t in doc["tables"]}

    def test_the_rows_reach_the_share_file_and_counts_the_log(self):
        _, seq = logbook.lines_after(0, limit=0)
        self.run_it()
        self.assertEqual(self.rows(), {"t_moves": MOVED, "t_plays": PLAYED})
        said = "\n".join(x["msg"] for x in logbook.lines_after(seq)[0])
        for words in ("looks for 3 movements of bodies of 4 kinds",
                      "of 1 bodies every file was read, of 2 only some, and 1 have none",
                      "bodies of kind 100: 1 of 2 files and 1 of 1 tables could not be read",
                      "12 files that hold movements, 3 of them a part, 6 by its sets; 5,040 movements, 5,030 with their name's number; 13 "
                      "tables with 6,000 entries",
                      "3 of 6 are there, of 2 bodies: 2 with a file; the tables say 1 stand for themselves, 1 move as another does, 0 are "
                      "another, 0 not known",
                      "2 say how long they last, 1 of them by the other; 3 files opened for it, 1 don't say it",
                      "2 maps read, 0 not; 3 of 3 characters asked about stand somewhere, with 3 bodies; groups are used",
                      "180 have one go by a number and 80 have one look to another; 12 hold a number asked for; 5 are for characters asked "
                      "about",
                      "6 found, 6 in the table: 2 by a number, 3 to look to another, 2 of them without a number, 1 of other kinds; 3 hold a "
                      "number asked for",
                      "another kind of step, 99 in bank 2,003: 1 times"):
            self.assertIn(words, said)
        for word in ("90000", "90,000", "5010", "10000700", "5230000", str(self.p.root)):
            self.assertNotIn(word, said)

    def test_what_nobody_asked_about_stops_the_reading(self):
        self.play(scripts_={str(CASTLE): dict(SCRIPTS[str(CASTLE)], stray=1)})
        self.run_it(PLAYS, write("en-0924-dp66", "t_plays"), name="en-0924-dp66", state="failed")

    def test_the_words_on_safe_use_come_first(self):
        self.db.remove(textdb.LEAD_CONTAINERS[0], "engus")
        self.assertIn("safe use", json.dumps(self.run_it(state="failed")))


if __name__ == "__main__":
    unittest.main()
