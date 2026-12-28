"""list_turnings (DP67, settled S147): which movements turn the game's characters on the spot, whatever their numbers are. The helper process is
DataPiler's own; the library in it is a stand-in (reader_standin.py) with invented numbers."""

import _repo  # noqa: F401

import ctypes
import json
import unittest

import test_read_text as tt
from datapiler import devkit_helper, guard, jobs, logbook, movements, runner, textdb, turnings
from datapiler.devkit_text import _Wrong
from test_jobs_check import check, job, refusals
from test_schema import SCHEMA, Validator

BODIES, NAMED = [0, 100, 2010, 7777], [5000, 5010]
TURNS = {"op": "list_turnings", "as": "t_turns", "bodies": BODIES, "movements": NAMED}


def write(name: str, notes=("turnings",)) -> dict:
    return {"op": "write_share", "name": name, "tables": ["t_turns"], "columns": {"t_turns": [c for c, _ in turnings.COLUMNS]},
            "notes": list(notes)}


# binders, unread, why, files, other, still, unclear, read, again, agree, turned, to one side, to the other
THERE = {"0": {"count": [9, 0, 0, 5000, 1, 900, 2, 4097, 30, 4096, 1200, [2, 1, 0, 0], [0, 2, 0, 1]],
               "does": {"5000": [2, 450, 10, 500], "60100": [2, 900, 0, 1000], "60101": [2, -900, 5, 1000], "60102": [2, -1800, 0, 1500],
                        "23060101": [2, -900, 5, 1000], "60103": [2, 450, 10, 501], "60104": [2, 900, 3000, 900]}},
         "100": {"count": [2, 1, 7, 40, 0, 39, 0, 1, 0, 0, 0, [0] * 4, [0] * 4], "does": {"5000": [1, 0, 0, 0]}},
         "2010": {"count": [1, 1, 4, 0, 0, 0, 0, 0, 0, 0, 0, [0] * 4, [0] * 4], "answer": 4, "does": {}}}
ROWS = [(0, 1, 5000, 6, 0, -1, False, 0, 0, 0, 0, 0), (0, 1, 0, 0, 0, 5000, True, 2, 450, 10, 500, 0),
        (0, 1, 0, 0, 0, 60100, False, 2, 900, 0, 1000, 0), (0, 1, 0, 0, 0, 60101, False, 2, -900, 5, 1000, 1),
        (0, 1, 0, 0, 0, 60102, False, 2, -1800, 0, 1500, 0), (0, 1, 0, 0, 0, 60103, False, 2, 450, 10, 501, 0),
        (100, 2, 40, 0, 0, -1, False, 0, 0, 0, 0, 0), (100, 2, 0, 0, 0, 5000, True, 1, 0, 0, 0, 0),
        (2010, 2, 0, 0, 0, -1, False, 0, 0, 0, 0, 0), (7777, 0, 0, 0, 0, -1, False, 0, 0, 0, 0, 0)]


def body(number: int, told, steps=None) -> turnings.Body:
    told = tuple(told)
    return turnings.Body(number, 0, dict.fromkeys(turnings.COUNTS, 0), steps or (len(told), *[0] * 7), told)


class FormTest(unittest.TestCase):
    def test_the_helper_hands_over_the_library_s_own_records(self):
        self.assertEqual(ctypes.sizeof(devkit_helper._Turning) + 4, turnings.TURNING.size)
        self.assertEqual([n for n, _ in devkit_helper._TurningCount._fields_], [*turnings.COUNTS, *turnings.SIDES])

    def test_what_the_library_never_gives(self):
        def gather(*records, answer=0, number=0, named=(5000,), one=(1, 0, 0, 0)):
            steps = [(b"V", b"".join(turnings.TURNING.pack(*r) for r in records)),
                     (b"J", {"step": "turnings", "body": number, "answer": answer, **dict.fromkeys(turnings.COUNTS, 0),
                             "to_one": list(one), "to_other": [0] * 4})]
            return turnings.gather(steps, [0], named)

        asked, other = (0, 5000, 1, 2, 450, 10, 500), (0, 7, 0, 2, -900, 10, 500)
        self.assertEqual(gather(asked, other).bodies[0].told, (asked[1:], other[1:]))
        self.assertEqual(gather(other, named=()).bodies[0].read, movements.WHOLE)
        self.assertEqual(gather(answer=4).bodies[0].read, movements.IN_PART)
        for wrong in (lambda: gather(other, asked), lambda: gather(asked, asked), lambda: gather(asked, other, other),
                      lambda: gather(asked, (0, 9, 0, 2, 900, 0, 1), other), lambda: gather(asked, (0, 7, 0, 2, 199, 0, 1)),
                      lambda: gather(asked, (0, 7, 0, 2, 900, 1001, 1)), lambda: gather(asked, (0, 7, 0, 3, 0, 0, 0)),
                      lambda: gather((0, 5000, 1, 1, 450, 0, 0)), lambda: gather((0, 5000, 1, 5, 0, 0, 0)), lambda: gather(other),
                      lambda: gather((0, 5000, 0, 2, 450, 0, 1)), lambda: gather((1, *asked[1:])), lambda: gather(asked, answer=4),
                      lambda: gather(asked, number=1), lambda: gather(asked, other, one=(0, 0, 0, 0)),
                      lambda: gather(asked, one=(2, 0, 0, 0)), lambda: gather(asked, one=(1, 0, 0))):
            with self.assertRaises(_Wrong):
                wrong()

    def test_no_more_than_the_bound_is_told_and_each_body_gets_its_part(self):
        many = [(n, 0, 2, 900, 999 - n, 1000) for n in range(900)]
        got = turnings.Reading(bodies=[body(1, many), body(2, many[:50]), body(3, [(5000, 1, 2, 0, 0, 7)], (0,) * 8), body(4, many)])
        listed = turnings.settle(got)
        self.assertEqual(len(listed.rows), turnings.ROWS_MOST)
        by = {b: [r for r in listed.rows if r[0] == b and r[5] >= 0] for b in (1, 2, 3, 4)}
        self.assertEqual([len(by[b]) for b in (1, 2, 3, 4)], [198, 50, 1, 147])
        self.assertEqual([r[5] for r in by[1]], list(range(702, 900)))                     # those that end nearest, by their numbers
        self.assertEqual([r[4] for r in listed.rows if r[5] < 0], [702, 0, 0, 753])
        self.assertEqual((listed.on_the_spot, listed.alike, listed.left), (1850, 0, 1455))

    def test_those_that_do_the_same_have_one_row(self):
        listed = turnings.settle(turnings.Reading(bodies=[body(1, [(n, 0, 2, 900 if n % 2 else -900, 0, 1000) for n in range(900)])]))
        self.assertEqual([r[5:] for r in listed.rows[1:]], [(0, False, 2, -900, 0, 1000, 449), (1, False, 2, 900, 0, 1000, 449)])
        self.assertEqual((listed.rows[0][3:5], listed.on_the_spot, listed.alike, listed.left), ((900, 0), 900, 898, 0))

    def test_the_first_body_has_half_the_room_and_the_others_the_same_each(self):
        for wants, room, want in (([5, 5], 4, [2, 2]), ([5, 5], 5, [3, 2]), ([1, 9, 0], 20, [1, 9, 0]), ([9, 9, 1], 2, [1, 1, 0]), ([], 5, []),
                                  ([3], 0, [0]), ([90, 90, 2, 90], 100, [50, 24, 2, 24]), ([90, 3, 3], 40, [34, 3, 3]), ([2, 9, 9], 9, [2, 4, 3])):
            self.assertEqual(turnings._shares(wants, room), want)


class JobTest(unittest.TestCase):
    def test_a_share_file_needs_the_label(self):
        j = check(job([TURNS, write("en-0901-dp67")]))
        self.assertFalse(j.uses_link)
        self.assertEqual(jobs.columns_of(j)["t_turns"], list(turnings.COLUMNS))
        self.assertIn("4 kinds of body", jobs.summary(j))
        self.assertIn("4 kinds of body on the spot", " ".join(jobs.preview(j)["reads"]))
        self.assertIn("2 movements that the job names", json.dumps(jobs.preview(j)))
        with open(SCHEMA, encoding="utf-8") as f:
            schema = Validator(json.load(f))
        step = {"$ref": "#/$defs/op_list_turnings"}
        self.assertTrue(schema.valid(TURNS, step))
        self.assertTrue(schema.valid({k: v for k, v in TURNS.items() if k != "movements"}, step))
        for bad in ({"bodies": [10_000]}, {"movements": []}, {"movements": [0]}, {"most": 5}):
            self.assertFalse(schema.valid(dict(TURNS, **bad), step), bad)
        for notes in ((), ("movements",)):
            got = refusals(job([TURNS, write("en-0901-dp67", notes)]))
            self.assertEqual(len([r for r in got if r.where.startswith("ops[1].tables")]), 1, notes)
        self.assertIn("turnings", guard.LABELS)

    def test_the_bounds_of_dp67(self):
        def wrong(*ops):
            doc = job([*ops, write("en-0901-dp67")])
            try:
                check(doc)
                return []
            except jobs.JobRefused:
                return [r.where for r in refusals(doc)]

        self.assertEqual(wrong(dict(TURNS, bodies=list(range(30)), movements=list(range(1, 13)))), [])
        self.assertEqual(wrong({k: v for k, v in TURNS.items() if k != "movements"}), [])
        self.assertEqual(wrong(dict(TURNS, bodies=list(range(30)), movements=list(range(1, 14)))), ["ops[0]"])     # 420 rows at once
        self.assertEqual(wrong(dict(TURNS, bodies=list(range(31)))), ["ops[0].bodies"])
        self.assertEqual(wrong(dict(TURNS, bodies=[1], movements=list(range(1, 62)))), ["ops[0].movements"])
        self.assertEqual(wrong(TURNS, dict(TURNS, **{"as": "t_again"})), ["ops[1]"])

    def test_it_waits_while_the_game_runs(self):
        self.assertIn(turnings.STEP, runner.GAME_CLOSED)
        self.assertIn(turnings.STEP, runner.READS_GAME)


class RunTest(tt.ReaderBase):
    def setUp(self):
        super().setUp()
        self.db.import_tables({textdb.LEADS["character_names"][0]: {1: "Quillon Marrowgate"}},
                              container=textdb.LEAD_CONTAINERS[0], language="engus", sha256="c" * 64, skipped=0)
        self.play()

    def play(self, there=THERE):
        self.plan({"tables": {}, "turnings": there})

    def run_it(self, step: dict = TURNS, name: str = "en-0923-dp67", state: str = "done") -> dict:
        doc = {"format": jobs.FORMAT, "id": name, "title": "x", "ops": [step, write(name)]}
        return self.run_job(json.dumps(doc).encode(), state=state)

    def rows(self, name: str = "en-0923-dp67") -> list:
        doc = json.loads((self.p.share / (name + ".json")).read_text("utf-8"))
        return [tuple(r) for r in doc["tables"][0]["rows"]]

    def test_the_rows_reach_the_share_file_and_counts_the_log(self):
        _, seq = logbook.lines_after(0, limit=0)
        self.run_it()
        self.assertEqual(self.rows(), ROWS)
        said = "\n".join(x["msg"] for x in logbook.lines_after(seq)[0])
        for words in ("looks for what takes 4 kinds of body round on the spot",
                      "of 1 bodies every file was read, of 2 only some, and 1 have none",
                      "body 100: 1 of 2 files could not be read",
                      "body 0: 5,000 files, and 30 more of the same; 4,097 say how the body goes, 900 say nothing of it, 2 are not clear, 1 are "
                      "laid out in another way; 4,096 last as long as their other numbers say; 1,200 go round, wherever they end, and on the "
                      "spot by how far 2/1/0/0 to one side and 0/2/0/1 to the other",
                      "6 on the spot in all; 5 in the table, 1 more the same as one of them, 0 left out"):
            self.assertIn(words, said)
        for word in ("60100", "60,100", "5010", str(self.p.root)):
            self.assertNotIn(word, said)
        # Two lines of list_plays stayed out of the owner's log pack for a word that is one of the game's names.
        lines = [x for x in said.splitlines() if "op 1 list_turnings" in x or "op 0 list_turnings" in x]
        self.assertGreater(len(lines), 5)
        self.assertEqual([x for x in lines if {"play", "turn", "turns", "movement", "named", "step", "steps"} & set(x.split())], [])

    def test_without_a_movement_that_the_job_names(self):
        self.run_it({k: v for k, v in TURNS.items() if k != "movements"})
        self.assertEqual([r[5] for r in self.rows() if r[0] == 0], [-1, 5000, 60100, 60101, 60102, 60103])
        self.assertFalse(any(r[6] for r in self.rows()))

    def test_what_nobody_asked_about_stops_the_reading(self):
        does = dict(THERE["0"]["does"], **{"5000": [7, 0, 0, 0]})
        self.play(dict(THERE, **{"0": dict(THERE["0"], does=does)}))
        self.run_it(state="failed")

    def test_the_words_on_safe_use_come_first(self):
        self.db.remove(textdb.LEAD_CONTAINERS[0], "engus")
        self.assertIn("safe use", json.dumps(self.run_it(state="failed")))


if __name__ == "__main__":
    unittest.main()
