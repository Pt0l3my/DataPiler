"""check_items (DP47, settled S121): which item goes with a flag that a job names, or which flag with an item, and whether
the item's name holds the job's words. Its bounds; what is picked and what isn't; the text sets borne out by the lots
themselves; and that no name, no word and no other row of the lots leaves."""

import _repo  # noqa: F401

import json
import os
import unittest
from pathlib import Path

from datapiler import items, jobs, logbook, textdb
from test_jobs_check import check, job, refusals
from test_runner import RunnerBase

LOTS = "ItemLotParam_map"
FIELDS = ["getItemFlagId", *(f % n for n in (1, 2) for f in ("lotItemId%02d", "lotItemCategory%02d", "getItemFlagId%02d"))]
COLUMNS = [c for c, _ in items.COLUMNS]
KNOW = {"op": "check_fields", "as": "known", "param": LOTS, "fields": FIELDS}
FETCH = {"op": "fetch_rows", "as": "lots", "param": LOTS, "fields": ["id", *FIELDS]}
WRITE = {"op": "write_share", "name": "answers", "tables": ["answers"], "columns": {"answers": COLUMNS}}


def asking(*questions, **more) -> dict:
    """Each question: "flag" or "item", its number, and its words; or "words" and them alone."""
    return dict({"op": "check_items", "as": "answers", "rows": "lots",
                 "questions": [{"words": list(w)} if by == "words" else {by: w[0], "words": list(w[1:])}
                               for by, *w in questions]}, **more)


ASK = asking(("flag", 9001, "invented"))


class LotsTest(unittest.TestCase):
    COLS = ["id", *FIELDS]
    #        id  whole  item kind own  item kind own
    ROWS = [(10, 900, 501, 1, 0, 502, 2, 901), (11, 0, 503, 1, 902, 0, 0, 903), (12, 900, 501, 1, 0, 0, 1, 0),
            (13, 0, 504, 6, 904, 505, 0, 905), (14, -1, 501, 1, -1, 0, 0, 0)]

    def answers(self, *questions, names=None, cols=None, rows=None) -> list[tuple]:
        found = items.places(cols or self.COLS, rows or self.ROWS)
        return items.answer(found, asking(*questions)["questions"], names or {}, textdb.words_of)

    def test_a_row_s_flag_goes_with_all_its_items_and_a_place_s_own_with_one(self):
        self.assertEqual([r[1:5] for r in self.answers(("flag", 900, "abc"))],
                         [(10, 900, 501, 1), (10, 900, 502, 2), (12, 900, 501, 1)])
        self.assertEqual([r[1:5] for r in self.answers(("flag", 901, "abc"))], [(10, 901, 502, 2)])
        for empty in (903, 905):                                    # the flag of a place without an item, or of no kind
            self.assertEqual(self.answers(("flag", empty, "abc")), [(0, -1, empty, 0, 0, -1)])

    def test_a_lot_with_the_same_item_twice_is_one_answer(self):
        self.assertEqual(self.answers(("item", 501, "abc"), rows=[(10, 900, 501, 1, 0, 501, 1, 0)]), [(0, 10, 900, 501, 1, -1)])

    def test_no_more_is_handed_on_than_the_owner_allowed(self):
        self.assertEqual([c for c, _ in items.COLUMNS], ["question", "row", "flag", "item", "kind", "holds"])

    def test_an_item_gives_its_flags(self):
        self.assertEqual([r[1:5] for r in self.answers(("item", 501, "abc"))],
                         [(10, 900, 501, 1), (12, 900, 501, 1), (14, 0, 501, 1)])
        self.assertEqual([r[1:5] for r in self.answers(("item", 502, "abc"))], [(10, 901, 502, 2)])    # its own first
        self.assertEqual(self.answers(("item", 777, "abc")), [(0, -1, 0, 777, 0, -1)])

    def test_words_alone_find_the_items_whose_names_hold_them(self):
        names = {1: {501: "Vélkor Bell", 503: "Bell"}, 2: {502: "The Bell of Velkor", 501: "a blade that no lot has"}}
        self.assertEqual(self.answers(("words", "velkor", "bell"), names=names),
                         [(0, 10, 900, 501, 1, 1), (0, 10, 901, 502, 2, 1), (0, 12, 900, 501, 1, 1), (0, 14, 0, 501, 1, 1)])
        self.assertEqual(self.answers(("words", "blade"), ("words", "bellow"), names=names),
                         [(0, -1, 0, 0, 0, 0), (1, -1, 0, 0, 0, 0)])        # no lot has it; a part of a word is no word

    def test_words_that_fit_more_than_four_items_find_none(self):
        rows = [(100 + n, 900 + n, 600 + n, 1, 0, 600 + n, 1, 0) for n in range(5)]
        names = {1: {600 + n: "Oxlip %s" % "abcde"[n] for n in range(5)}}
        self.assertEqual(self.answers(("words", "oxlip"), names=names, rows=rows), [(0, -1, 0, 0, 0, items.TOO_MANY)])
        got = self.answers(("words", "oxlip"), names=names, rows=rows[:4] * 2)
        self.assertEqual([r[1:] for r in got], [(100 + n, 900 + n, 600 + n, 1, 1) for n in range(4)])
        self.assertEqual(items.told(got + [(1, -1, 0, 0, 0, items.TOO_MANY), (2, -1, 0, 0, 0, 0), (3, -1, 9, 0, 0, -1)], 4),
                         {"asked": 4, "yes": 1, "no": 1, "without": 1, "many": 1, "nowhere": 1, "lots": 4})

    def test_the_name_is_that_of_the_item_s_own_kind(self):
        names = {1: {501: "Quillon's Bell", 502: "Marrow Ring"}, 2: {502: "Pellam Blade"}}
        got = self.answers(("flag", 900, "blade"), ("flag", 900, "bell", "QUILLÓN"), ("flag", 902, "bell"), names=names)
        self.assertEqual([(r[0], r[3], r[5]) for r in got],
                         [(0, 501, 0), (0, 502, 1), (0, 501, 0), (1, 501, 1), (1, 502, 0), (1, 501, 1), (2, 503, -1)])
        self.assertEqual(items.told(got, 3), {"asked": 3, "yes": 2, "no": 0, "without": 1, "many": 0, "nowhere": 0, "lots": 3})

    def test_places_are_read_as_far_as_their_columns_go(self):
        cols = ["id", "lotItemId01", "lotItemCategory01", "lotItemId02", "getItemFlagId02"]
        self.assertEqual(items.slots(cols), [1])
        self.assertFalse(items.has_flags(cols))
        self.assertTrue(items.has_flags([*cols, "lotItemCategory02"]))
        self.assertEqual(self.answers(("item", 501, "abc"), cols=cols, rows=[(10, 501, 1, 502, 9)]), [(0, 10, 0, 501, 1, -1)])
        self.assertEqual(items.slots(["id", *(f % n for n in range(1, 10) for f in ("lotItemId%02d", "lotItemCategory%02d"))]),
                         list(range(1, 9)))


class BoundsTest(unittest.TestCase):
    def at(self, *ops) -> list:
        got = refusals(job([KNOW, FETCH, *ops]))
        self.assertNotIn("uill", " ".join(r.text for r in got))
        return [r.where for r in got]

    def test_a_good_step_is_narrowed_and_shareable(self):
        j = check(job([KNOW, FETCH, asking(("flag", 9001, "Quillón"), ("flag", 9001, "bell"), ("item", 9001, "bell")), WRITE]))
        self.assertTrue(j.uses_link)
        self.assertEqual(j.lineage["answers"].kind, "narrowed")
        self.assertEqual(jobs.columns_of(j)["answers"], list(items.COLUMNS))
        self.assertEqual(jobs.preview(j)["computes"], [
            "which rows of lots carry 1 flag and 1 item that the job names, with the items' numbers and kinds, and whether an "
            "item's name holds the words the job gives: yes, no or no text - the names stay on this PC"])
        self.assertIn("Computes the answers to 3 questions about items' names, yes or no.", jobs.summary(j))

    def test_the_questions_bounds(self):
        where = "ops[2].questions"
        for op, at in ((dict(ASK, questions=[]), where), (dict(ASK, questions={"flag": 1}), where),
                       (dict(ASK, questions=[{"flag": 1}]), where + "[0]"),
                       (dict(ASK, questions=[{"id": 1, "words": ["Quillon"]}]), where + "[0]"),
                       (dict(ASK, questions=[{"flag": 1, "item": 1, "words": ["Quillon"]}]), where + "[0]"),
                       (asking(("flag", 0, "Quillon")), where + "[0].flag"), (asking(("item", 0, "Quillon")), where + "[0].item"),
                       (asking(("item", True, "Quillon")), where + "[0].item"),
                       (asking(("flag", 2 ** 31, "Quillon")), where + "[0].flag"),
                       (asking(("flag", 1)), where + "[0].words"), (asking(("flag", 1, "Qu")), where + "[0].words[0]"),
                       (asking(("flag", 1, "Quillon Marrow")), where + "[0].words[0]"),
                       (asking(("flag", 1, "Quillon"), ("flag", 1, "QUILLÓN")), where + "[1]"),
                       (asking(("item", 1, "Quillon"), ("item", 1, "bell"), ("item", 1, "ring")), where + "[2].item"),
                       (asking(*(("flag", n, "Quillon") for n in range(1, 130))), where)):
            with self.subTest(op["questions"] if len(op["questions"]) < 5 else "many"):
                self.assertEqual(self.at(op, WRITE), [at])
        check(job([KNOW, FETCH, asking(*(("flag", n, "Quillon") for n in range(1, 129))), WRITE]))

    def test_a_question_of_words_alone(self):
        ops = [KNOW, FETCH, asking(("words", "Quillon"), ("words", "Quillon", "bell"), ("words", "ring"), ("words", "statue"),
                                   ("flag", 1, "Quillon")), WRITE]
        self.assertEqual(jobs.preview(check(job(ops)))["computes"], [
            "which rows of lots carry 1 flag that the job names, with the items' numbers and kinds, and whether an item's name "
            "holds the words the job gives: yes, no or no text; which items of lots have a name that holds the words of 4 "
            "questions: their rows, flags, numbers and kinds, and none of them when more than 4 do - the names stay on this PC"])
        where = "ops[2].questions"
        for op, at in ((asking(("words",)), where + "[0].words"), (asking(("words", "Qu")), where + "[0].words[0]"),
                       (asking(("words", "a", "b", "c", "d")), where + "[0].words"),
                       (asking(("words", "Quillon", "bell"), ("words", "BELL", "Quillón")), where + "[1]"),
                       (dict(ASK, questions=[{"word": ["Quillon"]}]), where + "[0]")):
            with self.subTest(op["questions"]):
                self.assertEqual(self.at(op, WRITE), [at])
        npc = {"op": "fetch_rows", "as": "npc", "param": "NpcParam", "fields": ["id", "nameId"]}
        names = {"op": "check_names", "as": "names", "rows": "npc", "key": "nameId", "text": "character_names",
                 "questions": [{"words": ["Quillon"]}]}                     # only items are found by their words (DP49)
        self.assertEqual(self.at(npc, names, ASK, WRITE), ["ops[3].questions[0]"])

    def test_the_bounds_are_the_job_s_not_the_step_s(self):
        first = asking(("flag", 1, "Quillon"), ("flag", 1, "bell"), **{"as": "first"})
        self.assertEqual(self.at(first, asking(("flag", 1, "ring")), WRITE), ["ops[3].questions[0].flag"])
        npc = {"op": "fetch_rows", "as": "npc", "param": "NpcParam", "fields": ["id", "nameId"]}
        names = {"op": "check_names", "as": "names", "rows": "npc", "key": "nameId", "text": "character_names",
                 "questions": [{"id": n, "words": ["Quillon"]} for n in range(1, 101)]}
        check(job([KNOW, FETCH, npc, names, asking(*(("flag", n, "bell") for n in range(1, 29))), WRITE]))
        self.assertEqual(self.at(npc, names, asking(*(("flag", n, "bell") for n in range(1, 30))), WRITE), ["ops[4].questions"])

    def test_the_rows_are_the_game_s_item_lots(self):
        npc = {"op": "fetch_rows", "as": "npc", "param": "NpcParam", "fields": ["id", "nameId"]}
        self.assertEqual(self.at(npc, dict(ASK, rows="npc"), WRITE), ["ops[3].rows"])
        self.assertEqual(self.at({"op": "count", "as": "n", "rows": "lots"}, dict(ASK, rows="n"), WRITE), ["ops[3].rows"])
        for flds, where in ((["id", "getItemFlagId", "lotItemId01"], ["ops[2].rows"]),
                            (["id", "lotItemId01", "lotItemCategory01"], ["ops[2].rows"]),
                            (["id", "lotItemId01", "lotItemCategory01", "getItemFlagId01"], [])):
            ops = job([KNOW, dict(FETCH, fields=flds), ASK, WRITE])
            self.assertEqual([r.where for r in refusals(ops)] if where else check(ops) and [], where)
        check(job([KNOW, dict(FETCH, fields=["id", "lotItemId01", "lotItemCategory01"]), asking(("item", 1, "bell")), WRITE]))
        self.assertIn("ops[0].fields[1]", [r.where for r in refusals(job([FETCH, ASK, WRITE]))])      # its fields unchecked

    def test_nothing_else_of_the_lots_reaches_a_share_file(self):
        def share(table, cols):
            return {"op": "write_share", "name": "s", "tables": [table], "columns": {table: cols}}

        few = {"op": "filter", "as": "few", "rows": "lots", "ids": [1, 2]}
        for ops in ([share("lots", ["id"])], [few, share("few", ["id"])],
                    [few, dict(share("few", ["id"]), notes=["map_coords"])],
                    [few, {"op": "distinct", "as": "d", "rows": "few", "by": ["id"]}, share("d", ["id"])]):
            got = refusals(job([KNOW, FETCH, *ops]))
            self.assertEqual([r.where for r in got], ["ops[%d].tables[0]" % (len(ops) + 1)])
            self.assertIn("DP47", got[0].text)

    def test_the_items_names_are_open_to_no_other_step(self):
        self.assertFalse(set(jobs.TEXTS) & {"goods_names", "accessory_names", "gem_names"})
        self.assertEqual(set(items.KINDS.values()) - set(jobs.TEXTS), {"goods_names", "accessory_names", "gem_names"})
        self.assertLessEqual(set(items.KINDS.values()), set(textdb.TEXT_SETS))


class CheckItemsTest(RunnerBase):
    GOODS = {9100 + n: "Oxlip %d" % n for n in range(30)} | {9100: "Quillon's Bell", 9101: "Fennow Statue"}
    BLADES = {9200: "Vélkor Greatsword"}

    def setUp(self):
        super().setUp()
        self.db.import_tables({10: self.GOODS, 11: self.BLADES, 13: {5: "Pellam Talisman"}}, container="item_dlc02",
                              language="engus", sha256="1" * 64, skipped=0)
        none = dict.fromkeys(FIELDS, 0)
        lots = {100 + n: dict(none, getItemFlagId=400000 + n, lotItemId01=9100 + n, lotItemCategory01=1) for n in range(30)}
        lots[200] = dict(none, getItemFlagId=400001, lotItemId01=9200, lotItemCategory01=2)
        lots[201] = dict(none, lotItemId01=9300, lotItemCategory01=3, getItemFlagId01=400050)    # no set names its kind
        lots[202] = dict(none, lotItemId01=9400, lotItemCategory01=7, getItemFlagId01=400051)
        for n in range(3):                                          # talismans that the talismans' names hardly know
            lots[210 + n] = dict(none, lotItemId01=5 + n, lotItemCategory01=4, getItemFlagId01=400060 + n)
        self.lots, table = lots, self.link._table
        self.link._table = lambda param: self.lots if param == LOTS else table(param)
        types = self.link.field_types
        self.link.field_types = lambda param: dict.fromkeys(FIELDS, "s32") if param == LOTS else types(param)

    def run_it(self, *questions, state="done") -> list:
        doc = {"format": jobs.FORMAT, "id": "en-0930-items", "title": "x", "ops": [KNOW, FETCH, asking(*questions), WRITE]}
        self.done = self.run_job(json.dumps(doc).encode(), state=state)
        if state != "done":
            return []
        with open(os.path.join(self.p.share, "answers.json"), encoding="utf-8") as f:
            self.file = json.load(f)
        return [tuple(r) for r in self.file["tables"][0]["rows"]]

    def test_the_items_of_the_flags_and_whether_they_are_the_ones_meant(self):
        got = self.run_it(("flag", 400000, "bell"), ("flag", 400001, "statue"), ("item", 9101, "bell"), ("flag", 400050, "bell"),
                          ("flag", 400051, "bell"), ("flag", 400099, "bell"))
        self.assertEqual(got, [(0, 100, 400000, 9100, 1, 1), (1, 101, 400001, 9101, 1, 1), (1, 200, 400001, 9200, 2, 0),
                               (2, 101, 400001, 9101, 1, 0), (3, 201, 400050, 9300, 3, -1), (4, 202, 400051, 9400, 7, -1),
                               (5, -1, 400099, 0, 0, -1)])
        names = self.file["provenance"]["names"]
        self.assertEqual(names["goods_names"], {"wrappers": [420, 320, 10], "verified": True, "resolved": 1.0})
        self.assertEqual(sorted(names), ["goods_names", "weapon_names"])
        self.assertEqual(self.done["ops"][2]["done"], 6)

    def test_the_items_that_words_alone_find(self):
        got = self.run_it(("words", "velkor"), ("words", "bell", "quillon"), ("words", "oxlip"), ("words", "pellam"))
        self.assertEqual(got, [(0, 200, 400001, 9200, 2, 1), (1, 100, 400000, 9100, 1, 1), (2, -1, 0, 0, 0, -2),
                               (3, -1, 0, 0, 0, 0)])                # talismans' names aren't believed here, so not searched

    def test_a_set_that_hardly_knows_the_items_answers_nothing(self):
        self.assertEqual(self.run_it(("flag", 400060, "pellam")), [(0, 210, 400060, 5, 4, -1)])

    def test_neither_a_name_nor_a_word_leaves_nor_a_row_nobody_asked_about(self):
        logs = Path(self.tmp.name) / "logs"
        logbook.setup(logs, max_bytes=1 << 20, keep=1, console=False)
        try:
            got = self.run_it(("flag", 400000, "quillon"), ("flag", 400001, "tessandry"), ("item", 9102, "ivorwick"))
        finally:
            logbook.shutdown()
        self.assertEqual({r[1] for r in got}, {100, 101, 200, 102})
        log = "".join(f.read_text(encoding="utf-8") for f in logs.rglob("*.log"))
        for words in ("30 items of kind 1 stand in the lots, named by goods_names", "1 items of kind 7 stand in the lots, named "
                      "by no text that DataPiler knows", "1 of 3 numbers have a text in accessory_names, too few",
                      "of 3 questions, 1 are answered yes, 2 no, 0 have no text to compare, and 0 fit too many items to tell; "
                      "0 of the numbers asked about stand in no lot; 4 lots picked of 36"):
            self.assertIn(words, log)
        for word in ("400001", "9101", "9200"):
            self.assertNotIn(word, log)
        said = textdb.normalise(" ".join([json.dumps(self.file), log, json.dumps(self.done, default=str), repr(self.events)]))
        for word in ("quillon", "fennow", "statue", "oxlip", "velkor", "greatsword", "pellam", "tessandry", "ivorwick"):
            self.assertNotIn(word, said)

    def test_check_6_measures_the_answers_against_the_lots(self):
        self.run_it(*(("flag", 400000 + n, "bell") for n in range(20)), state="failed")
        self.assertEqual(self.share_files(), [])

    def test_fields_that_are_no_whole_numbers_stop_the_step(self):
        self.link.field_types = lambda param: dict.fromkeys(FIELDS, "f32")
        self.run_it(("flag", 400000, "bell"), state="failed")
        self.assertIn("whole numbers", json.dumps(self.done))


if __name__ == "__main__":
    unittest.main()
