"""list_talk_ways (DP61, settled S134): what the game's talk scripts ask last before a step. The helper process is DataPiler's
own; the library in it is a stand-in (reader_standin.py) with invented numbers."""

import _repo  # noqa: F401

import ctypes
import json
import unittest
from unittest import mock

import test_read_text as tt
from datapiler import counts, devkit_helper, guard, jobs, logbook, runner, talk_steps, talk_ways
from datapiler.devkit_text import _Wrong
from test_counts import LINES, MAPS, PEOPLE, ROWS, SPOKEN, THEIRS
from test_jobs_check import check, job, refusals
from test_runner import wait_for
from test_schema import SCHEMA, Validator
from test_talk_steps import SHEET

STEPS, BEHIND, QUESTIONS = [[1, 88]], [[1, 90], [5, 90]], [46, 47]
WAYS = {"op": "list_talk_ways", "as": "t_dp61", "rows": "sheet", "people": PEOPLE, "steps": STEPS, "questions": QUESTIONS,
        "behind": BEHIND}
TAKEN, BEFORE, OWN, SAME, ABOVE, WHOLE = 1, 2, 3, 1, 3, 1


def write(name: str = "t-dp61", table: str = "t_dp61", **other) -> dict:
    return {"op": "write_share", "name": name, "tables": [table], "columns": {table: [c for c, _ in talk_ways.COLUMNS]},
            "notes": ["talk_ways"], **other}


def way(bank: int, kind: int, person: int, numbers=(), *asks, given=2, held=0, said=0, more=0, scripts=1, times=1) -> list:
    known = (1 << len(numbers)) - 1 & ~held
    told = [n if known >> k & 1 else 0 for k, n in enumerate(numbers)]
    return [[bank, kind, int(person > 0), person, given, known, held, told + [0] * (4 - len(told)), said, more, scripts, times],
            [list(a) for a in asks]]


def ask(question: int, value: int = 0, *, part=TAKEN, how=SAME, against=WHOLE, flag=0, either=0) -> tuple:
    return part, question, flag, how, against, value, either


def raw(w: list) -> bytes:
    head, asks = w
    return (talk_ways.HEAD.pack(*head[:7], *head[7], head[8], len(asks), *head[9:]) + b"".join(talk_ways.ASK.pack(*a) for a in asks)
            + bytes(talk_ways.ASK.size * (talk_ways.ASKS - len(asks))))


def rows(turn: int, w: list) -> list[tuple]:                       # as the table has them
    head, asks = w
    its = (turn, *head[:2], *head[3:7], *head[7], *head[8:])
    return [(*its, *a) for a in asks] or [(*its, *(0,) * 7)]


NOTHING = way(0, 0, 2, (), ask(46, 90, how=ABOVE), given=0)
FOUND = [NOTHING,
         way(1, 88, 1, (45678, 10000), ask(15, flag=3999, part=BEFORE), ask(46, 90, how=ABOVE, either=1), ask(46, -90, how=5, either=1),
             ask(22, against=3), said=1, times=2),
         way(1, 88, 2, (0, 10000), held=1),
         way(0, 0, 0, (), ask(47, 2_500, against=2), given=0, scripts=30, times=60),
         way(5, 90, 0, (45679, 10000), ask(46, 45, how=6, part=OWN), scripts=3, times=3)]
ORDER = [FOUND[1], FOUND[2], FOUND[0], FOUND[4], FOUND[3]]          # the people's steps, their places without one, then the others'
GIVEN = {"ways": {"asked": [MAPS, LINES, [7, 8], THEIRS, STEPS, BEHIND, QUESTIONS], "count": [358, 301, 2, 0, 12], "ways": FOUND}}


class ReadingTest(unittest.TestCase):
    def test_the_helper_hands_over_the_library_s_own_form(self):
        self.assertEqual((ctypes.sizeof(devkit_helper._TalkWay), ctypes.sizeof(devkit_helper._WayAsk)),
                         (talk_ways.SIZE, talk_ways.ASK.size))
        self.assertEqual(ctypes.sizeof(devkit_helper._WayCount), 24)
        self.assertEqual(len(talk_ways.COLUMNS), len(rows(1, FOUND[1])[0]))

    def test_what_an_answer_can_be(self):
        def data(*ways):
            return b"D", b"".join(raw(w) for w in ways)

        def end(name="ways", answer=0, ways=0, **other):
            return b"J", {"step": "count", "count": name, "answer": answer, "maps": 3, "took": 4, "texts": [[33, 2]],
                          "scripts": 5, "having": 2, "unread": 1, "cut_short": 0, "others": 7, "ways": ways, **other}

        def gather(*steps, questions=QUESTIONS, behind=BEHIND):
            return talk_ways.gather(steps, STEPS, questions, behind, 2)

        got = gather(data(*FOUND), end(ways=5))
        self.assertEqual(([list(map(list, w.asks)) for w in got.ways], got.scripts, got.having, got.unread, got.others, got.cut_short),
                         ([w[1] for w in FOUND], 5, 2, 1, 7, False))
        self.assertTrue(gather(end(cut_short=1)).cut_short)
        self.assertEqual(gather(end(answer=1)).answer, 1)
        self.assertEqual(len(gather(data(way(1, 90, 0, (1, 2), ask(3), more=1)), end(ways=1)).ways), 1)   # the named one is left out
        first, asked = FOUND[1], ask(46, 1)
        many = [ask(15, flag=k) for k in range(1, 10)]
        cut, held_and_told, too_many = data(first)[1][:-1], way(1, 88, 1, (5,)), bytearray(raw(first))
        held_and_told[0][6] = 1
        too_many[12 * 4:13 * 4] = (25).to_bytes(4, "little")
        for bad in ([data(first)], [end(), end()], [end("steps")], [data(first), end(answer=1)], [data(first), end(ways=2)],
                    [(b"J", {"step": "forms"}), end()], [(b"D", cut), end(ways=1)], [(b"D", bytes(too_many)), end(ways=1)],
                    *([data(w), end(ways=1)] for w in (
                        way(1, 88, 0, (1,), asked),                 # a step of the people's in another's script
                        way(1, 90, 1, (1,), ask(56, 1)),            # one behind none of the questions
                        way(1, 91, 0, (1,), asked), way(0, 0, 0, (), ask(56, 1)), way(0, 0, 0, (1,), asked), way(1, 88, 3), held_and_told,
                        way(1, 88, 1, (), *many), way(1, 88, 1, held=16), way(1, 88, 1, said=2), way(1, 88, 1, (), ask(3, part=0)),
                        way(1, 88, 1, (), ask(3, how=8)), way(1, 88, 1, (), ask(3, against=4)), way(1, 88, 1, (), ask(3, either=2)),
                        way(1, 88, 1, (), ask(3, flag=5)), way(1, 88, 1, (), ask(3, 5, against=3)), way(1, 88, 1, (), ask(3, 5, against=0))))):
            with self.assertRaises(_Wrong):
                gather(*bad)
        with self.assertRaises(_Wrong):
            gather(data(FOUND[4]), end(ways=1), questions=[])

    def test_whole_ways_and_no_more_rows_than_the_bound(self):
        def settle(ways):
            return talk_ways.settle(talk_ways.gather([(b"D", raw(w)) for w in ways] + [(b"J", {
                "step": "count", "count": "ways", "answer": 0, "maps": 3, "took": 4, "texts": [], "scripts": 5, "having": 2, "unread": 1,
                "cut_short": 0, "others": 7, "ways": len(ways)})], STEPS, QUESTIONS, BEHIND, 2))

        listed = settle(FOUND)
        self.assertEqual(listed.rows, [r for k, w in enumerate(ORDER) for r in rows(k + 1, w)])
        self.assertEqual((listed.found, listed.told, listed.steps, listed.after, listed.none, listed.held), (5, 5, 2, 1, 2, 2))
        three = [way(1, 88, 1, (k,), ask(3), ask(4), ask(46, 90)) for k in range(200)]
        listed = settle([NOTHING, *three])
        self.assertEqual((len(listed.rows), listed.told, listed.found), (498, 166, 201))
        self.assertLessEqual(len(listed.rows), talk_ways.ROWS_MOST)


class JobTest(unittest.TestCase):
    def test_a_share_file_needs_the_label(self):
        j = check(job([SHEET, WAYS, write()]))
        self.assertEqual(jobs.columns_of(j)["t_dp61"], list(talk_ways.COLUMNS))
        told = " ".join(jobs.preview(j)["reads"])
        for words in ("before a step of 1 kind in the scripts of the 2 people that the job names", "one of 2 kinds of question",
                      "above or below, and the number, up to 8 flags", "500 rows at most", "no text and no line's number"):
            self.assertIn(words, told)
        self.assertIn("ask before a step", jobs.summary(j))
        got = refusals(job([SHEET, WAYS, write(notes=["talk_steps"])]))
        self.assertEqual([r.where for r in got], ["ops[2].tables[0]"])
        self.assertIn("DP61", got[0].text)
        self.assertIn(talk_ways.LABEL, guard.LABELS)

    def test_the_kinds_the_questions_and_the_people(self):
        def wrong(*ops):
            return [r.where for r in refusals(job([*ops, write()]))]

        def without(*keys, **other):
            return {**{k: v for k, v in WAYS.items() if k not in keys}, **other}

        for bank in talk_steps.BANKS:                            # what speaks, offers an answer or sets a flag
            for kind in talk_steps.REFUSED:
                for key in ("steps", "behind"):
                    self.assertEqual(wrong(SHEET, dict(WAYS, **{key: [[bank, kind]]})), ["ops[1].%s[0]" % key])
        for questions in ([], 5, [1, 2, 3, 4], [True], ["46"], [-1], [10_000], [46, 46], [15], [46, 15]):
            with self.subTest(questions):
                self.assertEqual(wrong(SHEET, dict(WAYS, questions=questions)), ["ops[1].questions"])
        self.assertEqual(wrong(SHEET, without("steps", "questions", "behind")), ["ops[1]"])
        self.assertEqual(wrong(SHEET, without("people")), ["ops[1].steps"])
        self.assertEqual(wrong(SHEET, without("questions")), ["ops[1].behind"])
        self.assertEqual(wrong(SHEET, WAYS, dict(WAYS, **{"as": "again"})), ["ops[2]"])
        some = {"op": "filter", "as": "some", "rows": "sheet", "where": {"msgId": {"ge": 0}}}
        self.assertEqual(wrong(SHEET, some, dict(WAYS, rows="some")), ["ops[2].rows"])
        self.assertTrue(wrong(SHEET, without("rows")))
        with open(SCHEMA, encoding="utf-8") as f:                 # and the schema says the same
            schema = Validator(json.load(f))
        step = {"$ref": "#/$defs/op_list_talk_ways"}
        for bad in (without("steps", "questions", "behind"), without("people"), without("questions"), without("rows"),
                    dict(WAYS, questions=[15]), dict(WAYS, questions=[1, 2, 3, 4]), dict(WAYS, behind=[[1, 1]]), dict(WAYS, steps=[[6, 5]])):
            self.assertFalse(schema.valid(bad, step), bad)
        for fine in (WAYS, without("questions", "behind"), without("steps"), without("steps", "people"), without("steps", "behind", "people")):
            check(job([SHEET, fine, write()]))
            self.assertTrue(schema.valid(fine, step), fine)


class WaysTest(tt.ReaderBase):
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

    def doc(self, name: str, ways: dict = WAYS) -> bytes:
        both = ["voiceId", "voiceId_female"]                        # so that the sheet has the voices of LINES
        return json.dumps({"format": jobs.FORMAT, "id": name, "title": "x", "ops": [
            {"op": "check_fields", "as": "found", "param": "TalkParam", "fields": both},
            dict(SHEET, fields=["id", "msgId", *both]), ways, write(name)]}).encode()

    def test_the_ways_reach_the_share_file_and_the_log_says_how_many(self):
        _, seq = logbook.lines_after(0, limit=0)
        self.run_job(self.doc("en-0990-dp61"))
        text = (self.p.share / "en-0990-dp61.json").read_text("utf-8")
        table = json.loads(text)["tables"][0]
        self.assertEqual(([c["name"] for c in table["columns"]], [tuple(r) for r in table["rows"]]),
                         ([c for c, _ in talk_ways.COLUMNS], [r for k, w in enumerate(ORDER) for r in rows(k + 1, w)]))
        said = "\n".join(x["msg"] for x in logbook.lines_after(seq)[0])
        for words in ("asked before 1 kinds of steps, and for 2 kinds of questions with 2 kinds of steps after them, with 3 rows of the "
                      "talk sheet and 3 talks of 2 people", "358 talk scripts, 301 of them with such a way, 2 scripts or files that could "
                      "not be read; 12 steps in others' scripts aren't listed; the search was cut short: no",
                      "5 ways, 5 of them told in 8 rows, 500 at most: 2 to a step of the job's people, 1 to one after a question in "
                      "another's script, 2 with a question and no step after it; 2 have a number"):
            self.assertIn(words, said)
        for number in (*ROWS, 9600001, 9700009, *PEOPLE[0], PEOPLE[1][0]):          # no line, no voice and no talk
            for x in (text, said):
                self.assertNotIn(str(number), x)
                self.assertNotIn("{:,}".format(number), x)
        for number in ("45678", "3999", "2500", "2,500"):                          # and in the log no number of a step or a question
            self.assertNotIn(number, said)
        self.assertNotIn(str(self.p.root), said)

    def test_questions_alone(self):
        ways = {k: v for k, v in WAYS.items() if k not in ("steps", "people", "behind")}
        self.put({"ways": {"asked": [MAPS, LINES, [7, 8], [], [], [], QUESTIONS], "count": [358, 30, 2, 0, 0], "ways": [FOUND[3]]}})
        self.run_job(self.doc("en-0991-dp61", ways))
        table = json.loads((self.p.share / "en-0991-dp61.json").read_text("utf-8"))["tables"][0]
        self.assertEqual([tuple(r) for r in table["rows"]], rows(1, FOUND[3]))

    def test_when_there_is_nothing_or_it_cannot_be_read(self):
        self.put({"ways": 1})
        self.run_job(self.doc("en-0992-dp61"))
        self.assertEqual(json.loads((self.p.share / "en-0992-dp61.json").read_text("utf-8"))["tables"][0]["rows"], [])
        self.put({"ways": 9})
        self.assertIn("Oodle", json.dumps(self.run_job(self.doc("en-0993-dp61"), state="failed")))

    def test_it_waits_for_the_game_to_close(self):
        runs = [True]
        self.r._game_runs = lambda: runs[0]
        with mock.patch.object(runner, "WAIT_POLL", 0.02):
            card = self.r.add("job.json", self.doc("en-0994-dp61"))[0]["id"]
            self.r.act(card, "start")
            self.assertTrue(wait_for(lambda: self.card(card)["state"] == "waiting"))
            runs[0] = False
            self.assertTrue(wait_for(lambda: self.card(card)["state"] == "done"))


if __name__ == "__main__":
    unittest.main()
