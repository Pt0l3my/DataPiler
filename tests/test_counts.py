"""count_talks, count_voices and count_models (DP57 to DP59, settled S131), count_speakers (DP62, S135) and count_colours (DP64,
S139): what the game's talk scripts are made of, how its voices are packed, how large its characters are, whether its texts lead
to its voices, and where the colours of its characters lie, as counts. The helper process is DataPiler's own; the library in it is a
stand-in (reader_standin.py) with invented numbers."""

import _repo  # noqa: F401

import ctypes
import json
import unittest
from unittest import mock

import test_read_text as tt
from datapiler import counts, devkit_helper, guard, jobs, logbook, runner
from datapiler.devkit_text import _Wrong
from test_jobs_check import check, job, refusals
from test_runner import wait_for

CASTLE, SQUARE = 10000000, 60433900
PEOPLE = [[712004000, 712001000], [713000001]]
FIELDS = {"op": "check_fields", "as": "found", "param": "TalkParam", "fields": ["voiceId", "msgId_female", "voiceId_female"]}
SHEET = {"op": "fetch_rows", "as": "sheet", "param": "TalkParam",
         "fields": ["id", "msgId", "voiceId", "msgId_female", "voiceId_female"]}
TALKS = {"op": "count_talks", "as": "t_dp58", "rows": "sheet", "people": PEOPLE}
VOICES = {"op": "count_voices", "as": "t_dp59", "rows": "sheet", "people": PEOPLE}
MODELS = {"op": "count_models", "as": "t_dp57"}
COLOURS = {"op": "count_colours", "as": "t_dp64"}
SPEAKERS = {"op": "count_speakers", "as": "t_dp62", "rows": "sheet", "people": PEOPLE}


def write(name: str, *steps: dict) -> dict:
    tables = [o["as"] for o in steps]
    return {"op": "write_share", "name": name, "tables": tables, "columns": {t: [c for c, _ in counts.COLUMNS] for t in tables},
            "notes": [counts.LABELS[o["op"]] for o in steps]}


def tally(what: int, of=(), n=()) -> list:
    return [what, [*of, *[0] * (4 - len(of))], [*n, *[0] * (6 - len(n))]]


def row(what: int, of=(), n=()) -> tuple:
    what, of, n = tally(what, of, n)
    return (what, *of, *n)


# id, then the four fields: the sheet as Smithbox's rows
ROWS = {9500300: (9600003, -1, 0, 0), 9500100: (9600001, 9700001, 0, 0), 9500200: (9600002, 9700002, 9600002, 9700009)}
LINES = [[9500100, 9700001, 0], [9500200, 9700002, 9700009], [9500300, -1, 0]]
SPOKEN = {"talks": {str(CASTLE): {}, str(SQUARE): {}, "120000": {}}}
MAPS = [120000, CASTLE, SQUARE]                          # in the order they are asked for: a file that is no map's comes first
THEIRS = [[1, 712004000], [1, 712001000], [2, 713000001]]
GIVEN = {
    "talks": {"asked": [MAPS, LINES, [7, 8], THEIRS],
              "tallies": [tally(1, n=(358, 2, 5, 28_109, 1, 1)), tally(2, (1, 1), (300, 4_000, 4, 4)), tally(7, n=(3, 1, 1)),
                          tally(8, (2,), (1,)), tally(9, (0,), (4,)), tally(9, (1,), (2,)), tally(9, (2,), (0,)),
                          tally(11, (6, 100), (9, 9, 9, 1)), tally(11, (56, 1), (300, 250, 280, 2)),
                          tally(12, (2, 0, 9, 23), (120, 120)), tally(12, (2, 0, 8, 3), (11, 2)), tally(12, (2, 0, 8, 1), (1, 0)), tally(12, (2, 1, 9, 23), (7, 7)),
                          tally(13, (), (200, 100, 40, 13)), tally(13, (2,), (58, 30, 200, 70)), tally(13, (2, 1), (5, 5, 5, 5)),
                          tally(13, (100,), (60, 100, 140, 21)), tally(14, n=(12, 0)),
                          tally(15, (56, 0), (311,)), tally(15, (27, 0), (340, 1)), tally(16, (0, 1, 19, -3), (0, 0, 4)),
                          tally(17, (1, 77), (5,)), tally(18, (), (263, 9_000, 4)), tally(18, (2,), (201, 20, 81, 100)),
                          tally(18, (2, 1), (11, 11)), tally(18, (2, 3), (2, 2)), tally(18, (2, 4), (30, 30)), tally(18, (3, 1), (90,)),
                          tally(18, (4, 27, 1), (6, 5)), tally(18, (5, 1, 56), (190,)),
                          tally(19, (0, 4), (20,)), tally(19, (1, -1, 0, 1), (17, 0, 17)), tally(19, (4, 2), (3,)),
                          tally(19, (10, 3), (4,)), tally(19, (10, 3, 0, 1), (5,)), tally(19, (10, 5), (8,)), tally(19, (10, 10, 0, 2), (2,)),
                          tally(3, (1, 1, 1), (9_000, 0, 8_000)), tally(3, (1, 119, 1), (4_000, 0, 0, 0, 0, 950)),
                          tally(3, (1, 120, 1), (950, 0, 0, 0, 0, 950))]},
    "voices": {"asked": [MAPS, LINES, [], THEIRS],
               "tallies": [tally(20, n=(140, 1)), tally(24, n=(9_000, 20, 0, 9_000, 6, 3)), tally(28, n=(200, 199)),
                           tally(29, n=(2, 2, 2, 2, 1, 1)), tally(29, (1,), (1, 1, 1, 1, 1, 1)), tally(30, (1,), (3,)),
                           tally(30, (2,), (0,)), tally(31, (101, 12, 0, 2), (40, 30, 20)), tally(31, (100, 0, 0, 5), (32, 9, 7)),
                           tally(32, (0, 0, 3), (3, 2, 1)), tally(33, (), (43, 31, 21, 2)), tally(33, (2,), (43, 31, 19, 1, 1)),
                           tally(34, n=(1_400,))]},
    "speakers": {"asked": [MAPS, LINES, [], THEIRS],
                 "tallies": [tally(50, (1,), (7_000, 6_900, 6_000, 5_900, 30)), tally(50, (360,), (1_500, 1_500, 1_400, 1_390)),
                             tally(51, n=(8_000, 7_900, 7_300, 7_250)), tally(52, n=(320, 7_600, 4_100, 12, 40, 210)),
                             tally(53, n=(900, 610, 1_100, 3)), tally(54, (1,), (40, 40, 12, 1, 1, 25)),
                             tally(54, (2,), (9, 3, 0, 2, 1, 4)), tally(48, n=(700, 5_000, 1_900, 6_600, 300, 210)),
                             tally(49, (1,), (40, 38, 2, 1, 40)), tally(49, (2,), (8, 8, 0, 2, 3)), tally(55, n=(210, 90, 3_800, 9_100, 640)),
                             tally(56, (0, 9, 3), (6_100, 900)), tally(56, (0, 9, 4), (0, 1_300)), tally(56, (360, 9, 4), (60, 1_440)),
                             tally(57, (5,), (57, 7_300, 7_000, 40, 3)), tally(57, (6,), (17, 1_600, 50, 1, 16)),
                             tally(58, (1,), (6_100, 40)), tally(59, (1, 0, 0), (2_200, 410, 7)), tally(59, (1, 360, 3), (1_440, 3, 3)),
                             tally(59, (2, 0, 22), (32, 2, 1, 3)), tally(59, (3, 9), (30, 40, 16, 0, 0))]},
    "models": {"asked": 200, "tallies": [tally(40, n=(420, 200, 1)), tally(41, n=(1_500_000, 2_000_000, 90_000, 120_000, 40_000)),
                                         tally(43, (0, 4), (1,)), tally(44, n=(3_000, 60, 2, 2_900, 80, 1))]},
    "colours": {"asked": 200,
                "tallies": [tally(70, (0, 0), (5_000, 9_000)), tally(71, n=(5_000, 4, 30, 700, 900)), tally(73, n=(426, 200, 1, 3, 3_100, 2)),
                            tally(74, n=(2_400, 0, 6_000, 40, 12, 27_000)), tally(76, (0x15, 0, 1), (3_000, 1_900_000)),
                            tally(78, (0,), (2_500, 1_700_000, 180)), tally(78, (2,), (30, 9_000, 4)), tally(78, (4,), (50, 8_000, 9)),
                            tally(78, (5,), (7, 400, 2)), tally(78, (6,), (500, 150_000, 40)), tally(78, (8,), (11, 5_000, 3)),
                            tally(80, (0, 2), (2_500, 1_700_000)), tally(81, (3, 2048, 2048, 12), (700,)),
                            tally(81, (1, 1024, 1024, 11), (20,)), tally(82, (3, 1), (300,)), tally(83, n=(900, 61_000))]}}


class ReadingTest(unittest.TestCase):
    def test_the_helper_hands_over_the_library_s_own_form(self):
        self.assertEqual(ctypes.sizeof(devkit_helper._Tally), counts.TALLY.size)
        self.assertEqual((ctypes.sizeof(devkit_helper._Line), ctypes.sizeof(devkit_helper._PersonTalk),
                          ctypes.sizeof(devkit_helper._CountAsk)), (12, 8, 48))

    def test_what_an_answer_can_be(self):
        def data(*tallies):
            return b"A", b"".join(counts.TALLY.pack(w, *of, *n) for w, of, n in tallies)

        def end(name="talks", answer=0):
            return b"J", {"step": "count", "count": name, "answer": answer, "maps": 3, "took": 4, "texts": [[33, 2]]}

        got = counts.gather([data(tally(1, n=(5,))), end()], "count_talks")
        self.assertEqual((got.tallies, got.maps, got.took, got.texts), ([row(1, n=(5,))], 3, 4, {33: 2}))
        self.assertEqual(counts.gather([end(answer=1)], "count_talks").answer, 1)
        for bad in ([data(tally(1))], [end(), end()], [end("voices")], [data(tally(20)), end()], [data(tally(0)), end()],
                    [data(tally(1)), end(answer=1)], [(b"J", {"step": "forms"}), end()]):
            with self.assertRaises(_Wrong):
                counts.gather(bad, "count_talks")

    def test_people_and_talks_are_told_by_their_places(self):
        got = counts.Reading(tallies=[row(9, (1,), (4,)), row(9, (2,), (1,)), row(30, (2,), (3,))])
        rows, left = counts.settle(got, PEOPLE)
        self.assertEqual((rows[1:], left), ([row(9, (1, 2), (4,)), row(9, (2, 1), (1,)), row(30, (2,), (3,))], 0))
        for bad in (row(9, (3,), (4,)), row(9, (-1,), (4,)), row(30, (0,), (1,)), row(30, (3,), (1,)),
                    row(54, (0,)), row(54, (3,))):
            with self.assertRaises(_Wrong):
                counts.settle(counts.Reading(tallies=[bad]), PEOPLE)
        rows, left = counts.settle(counts.Reading(tallies=[row(5, (22, k)) for k in range(counts.ROWS_MOST + 5)]))
        self.assertEqual((len(rows), left), (counts.ROWS_MOST, 6))

    def test_the_four_fields_of_the_sheet(self):
        columns = ["id", *counts.FIELDS]
        self.assertEqual(counts.empties(columns, [(k, *v) for k, v in ROWS.items()]),
                         [row(62, (1, 1, 1, 1), (1,)), row(62, (1, 1, 0, 0), (1,)), row(62, (1, -1, 0, 0), (1,))])
        self.assertEqual(counts.empties(columns[:3], [(1, 2, 3)]), [])
        self.assertEqual(counts.paired(columns, [(k, *v) for k, v in ROWS.items()]),
                         [row(63, (), (2, 0, 1)), row(64, (0, 0), (2,)), row(63, (1,), (1,)), row(64, (1, 0), (1,))])
        self.assertEqual(counts.paired(columns, [(5, 50, 50, 0, 7), (6, 6, 6, 60, 60), (7, 70, 700, 7000, 0), (-8, 0, -8, 1, 1)]),
                         [row(63, (), (3, 2)), row(64, (0, 1), (1,)), row(64, (0, 10), (1,)), row(64, (0, 100), (1,)),
                          row(63, (1,), (2, 2, 1, 1)), row(64, (1, 0), (2,)), row(64, (1, 10), (1,))])
        self.assertEqual(counts.lines_of(["id"], [(8,), (5,)]), [(5, 0, 0), (8, 0, 0)])


class JobTest(unittest.TestCase):
    def test_a_share_file_needs_the_labels(self):
        steps = [TALKS, VOICES, MODELS, SPEAKERS, COLOURS]
        j = check(job([FIELDS, SHEET, *steps, write("t-dp58", *steps)]))
        for o in steps:
            self.assertEqual(jobs.columns_of(j)[o["as"]], list(counts.COLUMNS))
        told = " ".join(jobs.preview(j)["reads"])
        for words in ("no text and no line's number", "whether each of 2 people has enough of them", "nothing is decoded or played",
                      "no model, no picture", "nothing of a picture, no name and no character's number", "whether the lines of each of 2 people begin as their talks do"):
            self.assertIn(words, told)
        self.assertEqual(jobs.summary(j).count("as counts"), 5)
        got = refusals(job([FIELDS, SHEET, *steps, dict(write("t-dp58", *steps), notes=["summary"])]))
        self.assertEqual([r.where for r in got], ["ops[7].tables[%d]" % k for k in range(5)])
        for r, decided in zip(got, ("DP58", "DP59", "DP57", "DP62", "DP64")):
            self.assertIn(decided, r.text)
        self.assertLessEqual(set(counts.LABELS.values()), set(guard.LABELS))

    def test_the_sheet_and_the_people(self):
        def wrong(*ops):
            return [r.where for r in refusals(job([*ops, write("t-dp58", ops[-1])]))]

        self.assertEqual(wrong(FIELDS, SHEET, TALKS, dict(TALKS, **{"as": "again"})), ["ops[3]"])
        npc = {"op": "fetch_rows", "as": "sheet", "param": "NpcParam", "fields": ["id", "nameId"]}
        self.assertEqual(wrong(npc, TALKS), ["ops[1].rows"])
        plain = {"op": "fetch_rows", "as": "sheet", "param": "TalkParam", "fields": ["id", "msgId"]}
        self.assertEqual(wrong(plain, VOICES), ["ops[1].rows"])
        self.assertEqual(wrong(plain, SPEAKERS), ["ops[1].rows"])
        check(job([plain, TALKS, write("t-dp58", TALKS)]))                  # the talks need the rows' numbers alone
        some = {"op": "filter", "as": "some", "rows": "sheet", "where": {"msgId": {"ge": 0}}}
        self.assertEqual(wrong(plain, some, dict(TALKS, rows="some")), ["ops[2].rows"])
        for people, where in (([], ""), ([[]], ""), ([5], ""), ([[1]] * 201, ""), ([list(range(1, 1026))], ""),
                              ([[5], [0]], "[1][0]"), ([[5, 5]], "[0][1]"), ([[1_000_000_000]], "[0][0]")):
            self.assertEqual(wrong(plain, dict(TALKS, people=people)), ["ops[1].people" + where])
        self.assertTrue(wrong({k: v for k, v in TALKS.items() if k != "rows"}))
        self.assertTrue(wrong(dict(MODELS, rows="sheet")))
        self.assertTrue(wrong(dict(COLOURS, people=PEOPLE)))
        self.assertEqual(wrong(COLOURS, dict(COLOURS, **{"as": "again"})), ["ops[1]"])


class CountsTest(tt.ReaderBase):
    def setUp(self):
        super().setUp()
        self.link.state = "on"                                      # the sheet comes through Smithbox
        self.link.talk = {k: dict(zip(counts.FIELDS, v)) for k, v in ROWS.items()}
        self.link.field_types = lambda param: dict.fromkeys(counts.FIELDS, "s32")
        self.put({})
        told = mock.patch.object(self.r, "_devkit_told", lambda: True)
        told.start()
        self.addCleanup(told.stop)

    def put(self, given: dict, **other) -> None:
        menus = {"33": {"7": "Marrow", "8": "Fennow", "9": None}, "366": {"8": "Quillon", "10": ""}, "4": {"55": "Oxlip"}}
        self.plan({"tables": {"1/1": menus, "1/0": {"33": {"70": "older"}}}, **SPOKEN, "counts": given, **other})

    def run_it(self, name: str, *steps: dict, state: str = "done") -> dict:
        doc = {"format": jobs.FORMAT, "id": name, "title": "x", "ops": [FIELDS, SHEET, *steps, write(name, *steps)]}
        return self.run_job(json.dumps(doc).encode(), state=state)

    def shared(self, name: str) -> list[list[tuple]]:
        doc = json.loads((self.p.share / (name + ".json")).read_text("utf-8"))
        return [[tuple(r) for r in t["rows"]] for t in doc["tables"]]

    def test_the_counts_reach_the_share_file_and_the_log(self):
        self.put(GIVEN)
        _, seq = logbook.lines_after(0, limit=0)
        self.run_it("en-0970-dp58", TALKS, VOICES, MODELS)
        spoken, voices, models = self.shared("en-0970-dp58")
        sheet = [row(62, (1, 1, 1, 1), (1,)), row(62, (1, 1, 0, 0), (1,)), row(62, (1, -1, 0, 0), (1,))]
        given = {k: [(w, *of, *n) for w, of, n in v["tallies"]] for k, v in GIVEN.items()}
        took = spoken[0][7]
        self.assertEqual(spoken[:7], [row(60, (), (3, 3, took)), row(61, (33,), (2,)), row(61, (366,), (1,)), row(61, (466,)), *sheet])
        self.assertEqual(spoken[7:11], given["talks"][:4])
        self.assertEqual(spoken[11:], [row(9, (1, 1), (4,)), row(9, (1, 2), (2,)), row(9, (2, 1), (0,)), *given["talks"][7:]])
        self.assertEqual(voices[1:], [*sheet, *given["voices"]])
        self.assertEqual(models[1:], given["models"])
        said = "\n".join(x["msg"] for x in logbook.lines_after(seq)[0])
        for words in ("358 talk scripts, 2 more that could not be read", "with 3 rows of the talk sheet and 3 talks of 2 people",
                      "3 maps with talk scripts, 3 texts that an answer may have", "the rows of 1 are their own; 153 scripts say",
                      "311 scripts come to where they ask for the talk's key; 2 questions have an answer while nothing happens, 1 of "
                      "them another one than alone",
                      "with the talk's key pressed 300 scripts say a line and 58 say none; 120 stop at a choice, and behind 261 of 321 "
                      "answers a line is said",
                      "12 of them are given up as too long: 1 for their steps, 0 for their lines, 11 for the parts and machines out at once, 0 "
                      "for the work, 0 for the answers offered",
                      "263 scripts come back to the talk's key without a line; 201 of them say one with other flags alone, 13 with an "
                      "answer changed too; 4 were given up before all was tried",
                      "1,900 numbers that 2 kinds of steps are given are those of a part of the same script",
                      "of the others 17 come to a place with a way on to a line, the first 3 steps before it; 2 have none",
                      "140 banks, 1 of them could not be read", "3 voices named by rows of the talk sheet, 2 of them lead to a "
                      "recording that can be read; 2 people were asked about, 1 of them have enough",
                      "72 sounds are made as they play; 43 sounds are silent, 43 of them for 5 seconds or more, in 31 banks, 1 of "
                      "them common to all; 19 rows of the talk sheet lead to one so long, and 1 of the people have one in a "
                      "bank of theirs", "420 characters with a model"):
            self.assertIn(words, said)
        for number in (*ROWS, 9600001, 9700009, *PEOPLE[0], PEOPLE[1][0]):          # no line, no voice and no talk
            for text in (json.dumps(self.shared("en-0970-dp58")), said):
                self.assertNotIn(str(number), text)
                self.assertNotIn("{:,}".format(number), text)
        self.assertNotIn(str(self.p.root), said)

    def test_whether_the_texts_lead_to_the_voices(self):
        self.put(GIVEN)
        _, seq = logbook.lines_after(0, limit=0)
        self.run_it("en-0976-dp62", SPEAKERS)
        got = self.shared("en-0976-dp62")[0]
        self.assertEqual(got[1:], [row(63, (), (2, 0, 1)), row(64, (0, 0), (2,)), row(63, (1,), (1,)), row(64, (1, 0), (1,)),
                                   *((w, *of, *n) for w, of, n in GIVEN["speakers"]["tallies"])])
        said = "\n".join(x["msg"] for x in logbook.lines_after(seq)[0])
        for words in ("8,500 numbers of spoken texts, 7,400 of them have a voice and 7,290 a recording; 8,000 voices in the talk sheet, "
                      "7,300 of them have a recording and the texts lead to 7,250 of these",
                      "320 speakers with 7,600 recordings, 4,100 of them of 3 to 10 seconds; 210 speakers stand on a map; 1,103 maps read, "
                      "3 of them could not be", "2 people were asked about; 2 have a line with a recording, and of 1 all lines begin as",
                      "by the scripts' own numbers 5,000 recordings are one talk's, 1,900 several talks' and 700 no talk's; the talk sheet "
                      "agrees 6,600 times, and 510 times it does not",
                      "2,200 of the talk sheet's voices have none under the name that the reader makes, and 1,850 events that play a recording "
                      "are asked for by none; looking for other names, a beginning came out for 410 of the numbers tried, an ending for 2",
                      "210 ms for the banks, 90 for the texts, 3,800 for the beginning of the recordings, 9,100 for the maps, 640 for the names"):
            self.assertIn(words, said)
        for number in (*ROWS, 9600001, 9700009, *PEOPLE[0], PEOPLE[1][0]):          # no line, no voice and no talk
            for text in (json.dumps(got), said):
                self.assertNotIn(str(number), text)
                self.assertNotIn("{:,}".format(number), text)

    def test_where_the_colours_lie(self):
        self.put(GIVEN)
        _, seq = logbook.lines_after(0, limit=0)
        self.run_it("en-0977-dp64", COLOURS)
        got = self.shared("en-0977-dp64")[0]
        self.assertEqual((got[0][:2], got[1:]), ((60, 0), [(w, *of, *n) for w, of, n in GIVEN["colours"]["tallies"]]))
        said = "\n".join(x["msg"] for x in logbook.lines_after(seq)[0])
        for words in ("426 characters with a model, 200 opened, 1 of them could not be read; of 3,098 pieces 2,500 lead to their colours, 0 "
                      "name no material, 30 one that isn't there, 57 have no picture of colours, 500 one that no pack has, 11 one that "
                      "can't be unpacked", "720 pictures of colours in 2 forms; 27,000 KiB of pictures for one model at most; 900 ms for "
                      "the materials, 61,000 for the characters"):
            self.assertIn(words, said)

    def test_what_is_not_there_is_an_answer_too(self):
        self.put({"talks": 1, "models": 1})
        self.run_it("en-0971-dp58", dict(TALKS, people=[[5]]), MODELS)
        spoken, models = self.shared("en-0971-dp58")
        self.assertEqual((spoken[0][:2], len(spoken), models), ((60, 1), 7, [row(60, (1,))]))
        self.plan({"tables": {}, "counts": GIVEN})                  # no map with talk scripts: nothing is asked
        self.run_it("en-0972-dp58", TALKS)
        self.assertEqual(self.shared("en-0972-dp58")[0][0][:6], (60, 1, 0, 0, 0, 0))

    def test_when_nothing_can_be_read_the_job_says_why(self):
        self.put({"talks": 9})
        self.assertIn("Oodle", json.dumps(self.run_it("en-0973-dp58", TALKS, state="failed")))

    def test_a_sheet_without_rows(self):
        self.link.talk = {}
        self.assertIn("the talk sheet has 0 rows", json.dumps(self.run_it("en-0974-dp58", TALKS, state="failed")))

    def test_it_waits_for_the_game_to_close(self):
        self.put(GIVEN)
        runs = [True]
        self.r._game_runs = lambda: runs[0]
        doc = {"format": jobs.FORMAT, "id": "en-0975-dp57", "title": "x", "ops": [MODELS, write("en-0975-dp57", MODELS)]}
        with mock.patch.object(runner, "WAIT_POLL", 0.02):
            card = self.r.add("job.json", json.dumps(doc).encode())[0]["id"]
            self.r.act(card, "start")
            self.assertTrue(wait_for(lambda: self.card(card)["state"] == "waiting"))
            runs[0] = False
            self.assertTrue(wait_for(lambda: self.card(card)["state"] == "done"))


if __name__ == "__main__":
    unittest.main()
