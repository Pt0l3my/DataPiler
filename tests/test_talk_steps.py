"""list_talk_steps (DP60, settled S132): where the game's talk scripts take a step of the kinds that a job names. The helper
process is DataPiler's own; the library in it is a stand-in (reader_standin.py) with invented numbers."""

import _repo  # noqa: F401

import ctypes
import json
import unittest
from unittest import mock

import test_read_text as tt
from datapiler import counts, devkit_helper, guard, jobs, logbook, runner, talk_steps
from datapiler.devkit_text import _Wrong
from test_counts import LINES, MAPS, PEOPLE, ROWS, SPOKEN, THEIRS
from test_jobs_check import check, job, refusals
from test_runner import wait_for

SHEET = {"op": "fetch_rows", "as": "sheet", "param": "TalkParam", "fields": ["id", "msgId"]}
KINDS = [[1, 88], [5, 89], [1, 90]]
STEPS = {"op": "list_talk_steps", "as": "t_dp60", "rows": "sheet", "people": PEOPLE, "steps": KINDS}


def write(name: str = "t-dp60", table: str = "t_dp60", **other) -> dict:
    return {"op": "write_share", "name": name, "tables": [table], "columns": {table: [c for c, _ in talk_steps.COLUMNS]},
            "notes": ["talk_steps"], **other}


def step(bank: int, kind: int, person: int, numbers=(), *, given=2, held=0, own=(), asks=(), scripts=1, times=1) -> list:
    known = (1 << len(numbers)) - 1 & ~held
    told = [n if known >> k & 1 else 0 for k, n in enumerate(numbers)]
    questions = [*own, *asks]
    return [bank, kind, int(person > 0), person, given, known, held, told + [0] * (4 - len(told)), len(own), len(questions),
            questions[:8] + [0] * (8 - len(questions)), scripts, times]


def flat(s: list) -> tuple:
    return tuple(x for v in s for x in (v if isinstance(v, list) else [v]))


def row(s: list) -> tuple:                                      # as the table has it: without the reader's `mine`
    f = flat(s)
    return (*f[:2], *f[3:])


FOUND = [step(1, 88, 1, (45678, 10000), given=4, asks=(1, 56), times=2), step(1, 88, 2, (0, 10000), given=4, held=1),
         step(5, 89, 2, (0, -1), own=(56,), asks=tuple(range(20, 29))), step(5, 89, 0, (0, 10000), scripts=300, times=600)]
GIVEN = {"steps": {"asked": [MAPS, LINES, [7, 8], THEIRS, KINDS], "count": [358, 301, 2, 0], "steps": FOUND}}


class ReadingTest(unittest.TestCase):
    def test_the_helper_hands_over_the_library_s_own_form(self):
        self.assertEqual(ctypes.sizeof(devkit_helper._NamedStep), talk_steps.RECORD.size)
        self.assertEqual((ctypes.sizeof(devkit_helper._StepKind), ctypes.sizeof(devkit_helper._NamedCount)), (8, 16))
        self.assertEqual(len(talk_steps.COLUMNS), len(flat(FOUND[0])) - 1)

    def test_what_an_answer_can_be(self):
        def data(*steps):
            return b"D", b"".join(talk_steps.RECORD.pack(*flat(s)) for s in steps)

        def end(name="steps", answer=0, **other):
            return b"J", {"step": "count", "count": name, "answer": answer, "maps": 3, "took": 4, "texts": [[33, 2]],
                          "scripts": 5, "having": 2, "unread": 1, "cut_short": 0, **other}

        got = talk_steps.gather([data(*FOUND), end()], KINDS, 2)
        self.assertEqual((got.steps, got.scripts, got.having, got.unread, got.cut_short, got.texts),
                         ([flat(s) for s in FOUND], 5, 2, 1, False, {33: 2}))
        self.assertTrue(talk_steps.gather([end(cut_short=1)], KINDS, 2).cut_short)
        self.assertEqual(talk_steps.gather([end(answer=1)], KINDS, 2).answer, 1)
        held_and_told = step(1, 88, 0, (5,))
        held_and_told[6] = 1
        another_s_person, no_number = step(1, 88, 0), step(1, 88, 0)
        another_s_person[3], no_number[7] = 2, [0, 0, 5, 0]
        for bad in ([data(FOUND[0])], [end(), end()], [end("talks")], [data(FOUND[0]), end(answer=1)], [(b"J", {"step": "forms"}), end()],
                    *([data(s), end()] for s in (step(1, 91, 0), step(5, 88, 0), step(1, 88, 3), held_and_told, another_s_person,
                                                 no_number, step(1, 88, 0, held=16)))):
            with self.assertRaises(_Wrong):
                talk_steps.gather(bad, KINDS, 2)

    def test_the_rows_in_the_order_of_the_kinds_and_no_more_than_the_bound(self):
        many = [flat(step(1, 90, 0, (k,))) for k in range(talk_steps.ROWS_MOST)]
        listed = talk_steps.settle(talk_steps.Reading(steps=[*many, *(flat(s) for s in FOUND)]), KINDS)
        self.assertEqual(listed.rows[:5], [*(row(s) for s in FOUND), row(step(1, 90, 0, (0,)))])
        self.assertEqual(len(listed.rows), talk_steps.ROWS_MOST)
        self.assertEqual((listed.kinds, listed.held), ([(1, 88, 2, 2), (5, 89, 2, 2), (1, 90, 500, 496)], 1))


class JobTest(unittest.TestCase):
    def test_a_share_file_needs_the_label(self):
        j = check(job([SHEET, STEPS, write()]))
        self.assertEqual(jobs.columns_of(j)["t_dp60"], list(talk_steps.COLUMNS))
        told = " ".join(jobs.preview(j)["reads"])
        for words in ("a step of 3 kinds that the job names", "whose it is of the 2 people", "500 rows at most",
                      "no text and no line's number"):
            self.assertIn(words, told)
        self.assertIn("take a step of 3 kinds that the job names", jobs.summary(j))
        got = refusals(job([SHEET, STEPS, write(notes=["talk_counts"])]))
        self.assertEqual([r.where for r in got], ["ops[2].tables[0]"])
        self.assertIn("DP60", got[0].text)
        self.assertIn(talk_steps.LABEL, guard.LABELS)

    def test_the_kinds_the_sheet_and_the_people(self):
        def wrong(*ops):
            return [r.where for r in refusals(job([*ops, write()]))]

        for steps, where in (([], ""), (5, ""), ([[1, k] for k in range(20, 31)], ""), ([[1]], "[0]"), ([[1, 5, 6]], "[0]"),
                             ([[1, True]], "[0]"), ([[1, "88"]], "[0]"), ([[6, 88]], "[0]"), ([[7, -1]], "[0]"),
                             ([[1, 10_000]], "[0]"), ([[1, 88], [1, 88]], "[1]")):
            with self.subTest(steps):
                self.assertEqual(wrong(SHEET, dict(STEPS, steps=steps)), ["ops[1].steps" + where])
        for bank in talk_steps.BANKS:                            # what speaks, offers an answer or sets a flag
            for kind in (1, 11, 17, 19, 149):
                got = refusals(job([SHEET, dict(STEPS, steps=[[bank, 88], [bank, kind]]), write()]))
                self.assertEqual([r.where for r in got], ["ops[1].steps[1]"])
                self.assertIn("never listed (DP60)", got[0].text)
        self.assertEqual(wrong(SHEET, STEPS, dict(STEPS, **{"as": "again"})), ["ops[2]"])
        npc = {"op": "fetch_rows", "as": "sheet", "param": "NpcParam", "fields": ["id", "nameId"]}
        self.assertEqual(wrong(npc, STEPS), ["ops[1].rows"])
        some = {"op": "filter", "as": "some", "rows": "sheet", "where": {"msgId": {"ge": 0}}}
        self.assertEqual(wrong(SHEET, some, dict(STEPS, rows="some")), ["ops[2].rows"])
        self.assertEqual(wrong(SHEET, dict(STEPS, people=[[0]])), ["ops[1].people[0][0]"])
        for key in ("rows", "steps"):
            self.assertTrue(wrong(SHEET, {k: v for k, v in STEPS.items() if k != key}))
        check(job([SHEET, {k: v for k, v in STEPS.items() if k != "people"}, write()]))


class StepsTest(tt.ReaderBase):
    def setUp(self):
        super().setUp()
        self.link.state = "on"                                      # the sheet comes through Smithbox
        self.link.talk = {k: dict(zip(counts.FIELDS, v)) for k, v in ROWS.items()}
        self.link.field_types = lambda param: dict.fromkeys(counts.FIELDS, "s32")
        self.put(GIVEN)
        told = mock.patch.object(self.r, "_devkit_told", lambda: True)
        told.start()
        self.addCleanup(told.stop)

    def put(self, given: dict) -> None:
        self.plan({"tables": {"1/1": {"33": {"7": "Marrow", "8": "Fennow"}}}, **SPOKEN, "counts": given})

    def doc(self, name: str) -> bytes:
        both = ["voiceId", "voiceId_female"]                        # so that the sheet has the voices of LINES
        return json.dumps({"format": jobs.FORMAT, "id": name, "title": "x", "ops": [
            {"op": "check_fields", "as": "found", "param": "TalkParam", "fields": both},
            dict(SHEET, fields=["id", "msgId", *both]), STEPS, write(name)]}).encode()

    def test_the_steps_reach_the_share_file_and_the_log_says_how_many(self):
        _, seq = logbook.lines_after(0, limit=0)
        self.run_job(self.doc("en-0980-dp60"))
        text = (self.p.share / "en-0980-dp60.json").read_text("utf-8")
        table = json.loads(text)["tables"][0]
        self.assertEqual(([c["name"] for c in table["columns"]], [tuple(r) for r in table["rows"]]),
                         ([c for c, _ in talk_steps.COLUMNS], [row(s) for s in FOUND]))
        said = "\n".join(x["msg"] for x in logbook.lines_after(seq)[0])
        for words in ("looks for 3 kinds of steps, with 3 rows of the talk sheet and 3 talks of 2 people",
                      "358 talk scripts, 301 of them with such a step, 2 scripts or files that could not be read; the search was cut "
                      "short: no", "kind 89 of bank 5: 2 rows, 2 of them told", "4 rows, 500 at most; 1 of them have a number"):
            self.assertIn(words, said)
        for number in (*ROWS, 9600001, 9700009, *PEOPLE[0], PEOPLE[1][0]):          # no line, no voice and no talk
            for x in (text, said):
                self.assertNotIn(str(number), x)
                self.assertNotIn("{:,}".format(number), x)
        self.assertNotIn("45678", said)                                             # and in the log no number of a step
        self.assertNotIn(str(self.p.root), said)

    def test_when_there_is_nothing_or_it_cannot_be_read(self):
        self.put({"steps": 1})
        self.run_job(self.doc("en-0981-dp60"))
        self.assertEqual(json.loads((self.p.share / "en-0981-dp60.json").read_text("utf-8"))["tables"][0]["rows"], [])
        self.put({"steps": 9})
        self.assertIn("Oodle", json.dumps(self.run_job(self.doc("en-0982-dp60"), state="failed")))

    def test_it_waits_for_the_game_to_close(self):
        runs = [True]
        self.r._game_runs = lambda: runs[0]
        with mock.patch.object(runner, "WAIT_POLL", 0.02):
            card = self.r.add("job.json", self.doc("en-0983-dp60"))[0]["id"]
            self.r.act(card, "start")
            self.assertTrue(wait_for(lambda: self.card(card)["state"] == "waiting"))
            runs[0] = False
            self.assertTrue(wait_for(lambda: self.card(card)["state"] == "done"))


if __name__ == "__main__":
    unittest.main()
