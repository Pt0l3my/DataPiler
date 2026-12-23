"""0.2.43 (DP38, settled S100): the step `check_names`, which asks whether the names with given numbers hold given words.
Its bounds; whole words, without case or accents; and that neither a name nor a word of the job reaches the share file,
the log or an event."""

import _repo  # noqa: F401

import json
import os
import unittest
from pathlib import Path

from datapiler import guard, jobs, logbook, textdb
from test_jobs_check import NPC, check, job, refusals, share
from test_runner import RunnerBase

COLUMNS = [c for c, _ in jobs.NAME_CHECK_COLUMNS]
ASK = {"op": "check_names", "as": "answers", "rows": "npc", "key": "nameId", "text": "character_names",
       "questions": [{"id": 9000001, "words": ["invented"]}]}


def asking(*questions, **more) -> dict:
    return dict(ASK, questions=[{"id": i, "words": list(w)} for i, *w in questions], **more)


class WordsTest(unittest.TestCase):
    def test_whole_words_of_letters_without_case_or_accents(self):
        for text, words in (("Quillon, the Marrow-Gate", ["quillon", "the", "marrow", "gate"]),
                            ("VÉLKÒR's 3rd Quist", ["velkor", "s", "rd", "quist"]),
                            ("Ve\u0301lkor\u2019s", ["velkor", "s"]), ("a_b1c", ["a", "b", "c"]), ("42 - !", []), ("", []),
                            ("Straße", ["strasse"])):
            with self.subTest(text):
                self.assertEqual(textdb.words_of(text), words)


class BoundsTest(unittest.TestCase):
    def at(self, op: dict, *before) -> list:
        return [(r.where, r.text) for r in refusals(job([NPC, *before, op, share("answers", cols={"answers": COLUMNS})]))]

    def test_a_good_step_is_narrowed_and_shareable(self):
        j = check(job([NPC, asking((9000001, "Invénted"), (9000001, "other"), (9000002, "one", "two", "three")),
                       share("answers", cols={"answers": COLUMNS})]))
        self.assertEqual(j.lineage["answers"].kind, "narrowed")
        self.assertEqual(jobs.columns_of(j)["answers"], list(jobs.NAME_CHECK_COLUMNS))
        self.assertEqual(jobs.preview(j)["computes"], [
            "whether the names of 2 numbers, among the character names, hold the words the job gives: yes, no or no text "
            "for each, and how many rows of npc carry it - the names stay on this PC"])
        self.assertIn("Computes the answers to 3 questions about names, yes or no.", jobs.summary(j))

    def test_no_word_is_quoted_and_each_bound_holds(self):
        where = "ops[1].questions"
        for op, at in ((dict(ASK, questions=[]), where), (dict(ASK, questions={"id": 1}), where),
                       (dict(ASK, questions=["Quillon"]), where + "[0]"),
                       (dict(ASK, questions=[{"id": 1}]), where + "[0]"),
                       (dict(ASK, questions=[{"id": 1, "words": ["Quillon"], "name": "Quillon"}]), where + "[0]"),
                       (asking((-1, "Quillon")), where + "[0].id"), (asking((True, "Quillon")), where + "[0].id"),
                       (asking((2 ** 31, "Quillon")), where + "[0].id"),
                       (asking((1,)), where + "[0].words"), (asking((1, "Quil", "lon", "Mar", "row")), where + "[0].words"),
                       (asking((1, "Qu")), where + "[0].words[0]"), (asking((1, "Quillon", "x" * 33)), where + "[0].words[1]"),
                       (asking((1, "Quillon Marrow")), where + "[0].words[0]"), (asking((1, "Quill0n")), where + "[0].words[0]"),
                       (asking((1, "Quillon's")), where + "[0].words[0]"), (asking((1, 77777)), where + "[0].words[0]"),
                       (asking((1, "...")), where + "[0].words[0]"),
                       (asking((1, "Quillon", "QUILLÓN")), where + "[0].words"),
                       (asking((1, "Quillon"), (1, "QUILLÓN")), where + "[1]"),
                       (asking((1, "Quillon", "Marrow"), (1, "marrow", "quillon")), where + "[1]"),
                       (asking((1, "Quillon"), (1, "Marrow"), (1, "Gate")), where + "[2].id"),
                       (asking(*((n, "Quillon") for n in range(129))), where),
                       (dict(ASK, text="goods_names"), "ops[1].text"), (dict(ASK, key="nope"), "ops[1].key")):
            with self.subTest(op["questions"] if len(op["questions"]) < 5 else "many"):
                got = self.at(op)
                self.assertEqual([w for w, _ in got], [at])
                self.assertNotIn("uill", got[0][1])
        check(job([NPC, asking(*((n, "Quillon") for n in range(128)))]))

    def test_the_bounds_are_the_jobs_not_the_steps(self):
        first = asking((1, "Quillon"), (1, "Marrow"), **{"as": "first"})
        self.assertEqual([w for w, _ in self.at(asking((1, "Gate")), first)], ["ops[2].questions[0].id"])
        self.assertEqual([w for w, _ in self.at(asking((1, "Quillon")), first)], ["ops[2].questions[0]"])
        many = asking(*((n, "Quillon") for n in range(100)), **{"as": "first"})
        self.assertEqual([w for w, _ in self.at(asking(*((n, "Gate") for n in range(29))), many)], ["ops[2].questions"])


class AnswersTest(RunnerBase):
    NAMES = {9000000: "Quillon the Marrow-Gate", 9000001: "Vélkor's Shade", 9000004: "Osmunder", 9000777: "Quillon",
             9000888: "Harrowmere", 9000889: "Tessandry", 9000890: "Ivorwick", 9000891: "Pellam"}

    def setUp(self):
        super().setUp()
        self.db.import_export({"Name": "item", "FmgWrappers": [{"Name": "Invented", "ID": 9001, "Fmg": {
            "Name": "Invented", "Entries": [{"ID": n, "Text": t} for n, t in self.NAMES.items()]}}]}, container="item",
            language="engus", sha256="1" * 64)

    def doc(self, op: dict, cols=COLUMNS) -> bytes:
        return json.dumps({"format": jobs.FORMAT, "id": "en-0099-check", "title": "A check", "ops": [
            {"op": "fetch_rows", "as": "npc", "param": "NpcParam", "fields": ["id", "nameId"]}, op,
            {"op": "write_share", "name": "answers", "tables": ["answers"], "columns": {"answers": cols}}]}).encode()

    def answers(self) -> dict:
        with open(os.path.join(self.p.share, "answers.json"), encoding="utf-8") as f:
            return json.load(f)

    def test_yes_no_and_no_text_with_the_rows_that_carry_it(self):
        card = self.run_job(self.doc(asking((9000001, "velkor"), (9000000, "GATE", "quillon"), (9000000, "quill"))))
        self.assertEqual(self.answers()["tables"][0]["rows"], [[0, 9000001, 1, 5], [1, 9000000, 1, 5], [2, 9000000, 0, 5]])
        self.assertEqual(card["ops"][1]["done"], 3)
        self.assertEqual(self.answers()["provenance"]["names"]["character_names"]["verified"], True)

    def test_a_number_no_row_carries_and_one_without_a_text(self):
        self.run_job(self.doc(asking((9000777, "quillon"), (9000999, "quillon"), (9000888, "harrowmere", "shade"))))
        self.assertEqual(self.answers()["tables"][0]["rows"], [[0, 9000777, 1, 0], [1, 9000999, -1, 0], [2, 9000888, 0, 0]])

    def test_neither_a_name_nor_a_word_leaves(self):
        logs = Path(self.tmp.name) / "logs"
        logbook.setup(logs, max_bytes=1 << 20, keep=1, console=False)
        try:
            card = self.run_job(self.doc(asking((9000001, "velkor"), (9000004, "pellam"))))
        finally:
            logbook.shutdown()
        log = "".join(f.read_text(encoding="utf-8") for f in logs.rglob("*.log"))
        self.assertIn("of 2 questions about character_names, 1 are answered yes, 1 no", log)
        said = textdb.normalise(" ".join([json.dumps(self.answers()), log, json.dumps(card, default=str),
                                          repr(self.events)]))
        for text in list(self.NAMES.values()) + ["velkor", "pellam"]:
            for word in textdb.words_of(text):
                if len(word) > 4:
                    self.assertNotIn(word, said)

    def test_check_6_counts_the_answers_against_the_sets_entries(self):
        self.run_job(self.doc(asking(*((n, "quillon") for n in list(self.NAMES)[:5]))), state="failed")
        self.assertEqual(self.share_files(), [])

    def test_the_sets_wrappers_are_verified_first(self):
        self.link.npc = {9000000 + i: {"nameId": 9100000 + i} for i in range(4)}
        card = self.run_job(self.doc(asking((9000001, "velkor"))), state="failed")
        self.assertIn("check_names stops", json.dumps(card))


class AreaNamesTest(RunnerBase):
    """S117 (0.2.58, DP42): the graces' areas, whose names stand among the menus' texts and are asked about alone."""

    AREAS = {241300: "Quillon Marsh", 241301: "The Vélkor Reach", 241302: "Osmund's Ladder", 241354: "Pellam Deep"}
    MENU = {241299: "Harrowmere", 241355: "Ivorwick", **{1000 + n: "Tessandry %d" % n for n in range(20)}}

    def setUp(self):
        super().setUp()
        self.link.npc = {n: {"nameId": 241300 + n} for n in (0, 1, 2, 54)}

    def menus(self, table: int = 200) -> None:
        self.db.import_export({"Name": "menu_dlc02", "FmgWrappers": [{"Name": "Invented", "ID": w, "Fmg": {
            "Name": "Invented", "Entries": [{"ID": n, "Text": t} for n, t in texts.items()]}} for w, texts in (
                (table, {**self.MENU, **{n: t for n, t in self.AREAS.items() if n != 241354}}),
                (368, {241354: self.AREAS[241354]}))]}, container="menu_dlc02", language="engus", sha256="2" * 64)

    doc, answers = AnswersTest.doc, AnswersTest.answers

    def ask(self, *questions) -> bytes:
        return self.doc(asking(*questions, text="area_names"))

    def test_yes_no_and_nothing_about_the_menus_other_texts(self):
        self.menus()
        logs = Path(self.tmp.name) / "logs"
        logbook.setup(logs, max_bytes=1 << 20, keep=1, console=False)
        try:
            self.run_job(self.ask((241301, "velkor"), (241302, "marsh"), (241354, "pellam"), (241355, "ivorwick"),
                                  (1003, "tessandry")))
        finally:
            logbook.shutdown()
        self.assertEqual([r[2] for r in self.answers()["tables"][0]["rows"]], [1, 0, 1, -1, -1])
        self.assertEqual(self.answers()["provenance"]["names"]["area_names"],
                         {"wrappers": [468, 368, 200, 429, 329, 19], "verified": True, "resolved": 1.0})
        log = "".join(f.read_text(encoding="utf-8") for f in logs.rglob("*.log"))
        said = textdb.normalise(json.dumps(self.answers()) + log + repr(self.events))
        for text in [*self.AREAS.values(), *self.MENU.values()]:
            for word in textdb.words_of(text):
                if len(word) > 4:
                    self.assertNotIn(word, said)

    def test_the_guard_knows_the_areas_and_not_every_word_of_the_menus(self):
        self.menus()
        self.assertTrue(self.db.text_hit("quillon marsh"))
        self.assertFalse(self.db.text_hit("harrowmere"))
        self.assertEqual(self.db.ids("area_names", "engus"), set(self.AREAS))
        self.assertEqual(self.db.layers("area_names", "engus"), {241300: 0, 241301: 0, 241302: 0, 241354: 1})
        self.assertEqual(self.db.table_size("area_names", "engus"), len(self.AREAS) + len(self.MENU))
        self.assertEqual(self.db.serves("menu_dlc02", "engus"), [{"set": "area_names", "layers": [
            {"layer": "DLC 2", "entries": 0}, {"layer": "DLC 1", "entries": 1}, {"layer": "base game", "entries": 3}]}])

    def test_the_table_of_places_serves_if_they_stand_there(self):
        self.menus(table=210)
        self.db.import_export({"Name": "item_dlc02", "FmgWrappers": [{"Name": "Invented", "ID": w, "Fmg": {
            "Name": "Invented", "Entries": [{"ID": n, "Text": t} for n, t in texts.items()]}} for w, texts in (
                (19, {241300: "Ember Causeway", 241301: "Bracken Hythe", 7: "Tarn Wick", 8: "Fennow", 9: "Oxlip Gate"}), (329, {241302: "Sallow Fold"}))]},
            container="item_dlc02", language="engus", sha256="3" * 64)
        self.assertEqual(self.db.layers("area_names", "engus"), {241300: 0, 241301: 0, 241302: 1, 241354: 1})
        self.run_job(self.ask((241301, "bracken"), (241302, "sallow", "fold"), (241300, "marsh")))
        self.assertEqual([r[2] for r in self.answers()["tables"][0]["rows"]], [1, 1, 0])

    def test_another_table_is_told_by_its_number_and_nothing_is_answered(self):
        self.menus(table=210)
        logs = Path(self.tmp.name) / "logs"
        logbook.setup(logs, max_bytes=1 << 20, keep=1, console=False)
        try:
            card = self.run_job(self.ask((241301, "velkor")), state="failed")
        finally:
            logbook.shutdown()
        self.assertIn("check_names stops", json.dumps(card))
        self.assertIn("of the 4 name numbers, these text tables hold: 210 3; 368 1",
                      "".join(f.read_text(encoding="utf-8") for f in logs.rglob("*.log")))
        self.assertEqual(self.share_files(), [])

    def test_without_the_menus_texts_it_names_the_row_that_reads_them(self):
        card = self.run_job(self.ask((241301, "velkor")), state="failed")
        self.assertIn("run Extract's Game text row first", json.dumps(card))


class GuardWordsTest(unittest.TestCase):
    def test_the_columns_are_fixed_words(self):
        self.assertLessEqual(set(COLUMNS), guard.fixed_words())


if __name__ == "__main__":
    unittest.main()
