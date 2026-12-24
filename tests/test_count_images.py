"""count_images (DP55, settled S128): in which forms the game's icons and characters' textures are stored, as counts. The helper
process is DataPiler's own; the library in it is a stand-in (reader_standin.py) with invented numbers."""

import _repo  # noqa: F401

import ctypes
import json
import unittest
from unittest import mock

import test_read_text as tt
from datapiler import devkit_helper, guard, images, jobs, logbook, runner, textdb
from datapiler.devkit_text import _Wrong
from test_jobs_check import check, job, refusals
from test_runner import wait_for

COUNT = {"op": "count_images", "forms": "t_dp55a", "packs": "t_dp55b"}
WRITE = {"op": "write_share", "name": "t-dp55", "tables": ["t_dp55a", "t_dp55b"],
         "columns": {"t_dp55a": [c for c, _ in images.FORMS], "t_dp55b": [c for c, _ in images.PACKS]},
         "notes": ["image_counts"]}
# largest, packs, numbers, others, opened, unread, why, images, odd, odd_why
ICONS = {"places": [2600, 0, 1400], "counts": [1_048_704, 4000, 1300, 7, 200, 1, 4, 199, 2, 7],
         "forms": [[7, 0, 1024, 1024, 1, 150], [3, 0, 512, 512, 1, 47]]}
TEXTURES = {"places": [600, 590, 0], "counts": [44_000_321, 1190, 610, 0, 200, 0, 0, 90, 0, 0],
            "forms": [[7, 0, 2048, 2048, 12, 60], [0, 10, 16, 16, 1, 30]]}
FORMS = [(1, 7, 0, 1024, 1024, 1, 150), (1, 3, 0, 512, 512, 1, 47), (2, 7, 0, 2048, 2048, 12, 60), (2, 0, 10, 16, 16, 1, 30)]
PACKS = [(1, 0, 2600, 0, 1400, 4000, 1300, 7, 200, 1, 4, 199, 2, 7, 1_048_704),
         (2, 0, 600, 590, 0, 1190, 610, 0, 200, 0, 0, 90, 0, 0, 44_000_321)]


def step(kind: int, there: dict, answer: int = 0, **other) -> tuple[bytes, dict]:
    counts = dict(zip(images.COUNTS, (*there["counts"], len(there["forms"]))))
    return b"J", dict(counts, step="forms", kind=kind, answer=answer, places=there["places"], **other)


def forms(there: dict) -> tuple[bytes, bytes]:
    return b"N", b"".join(images.FORM.pack(*f) for f in there["forms"])


class ReadingTest(unittest.TestCase):
    def test_the_helper_hands_over_the_library_s_own_form(self):
        self.assertEqual(ctypes.sizeof(devkit_helper._Form), images.FORM.size)
        self.assertEqual(ctypes.sizeof(devkit_helper._FormCount), 64)

    def test_what_an_answer_can_be(self):
        good = [forms(ICONS), step(0, ICONS), forms(TEXTURES), step(1, TEXTURES)]
        self.assertEqual([k.kind for k in images.gather(good).kinds], [0, 1])
        none = {"places": [0, 0, 0], "counts": [0] * 10, "forms": []}
        self.assertEqual(images.gather([step(0, none, 1), *good[2:]]).kinds[0].answer, 1)
        twice = dict(ICONS, forms=[ICONS["forms"][0]] * 2, counts=[*ICONS["counts"][:7], 302, 2, 7])
        for bad in (good[:2], good[1:], [*good, step(1, TEXTURES)], [good[2], step(1, TEXTURES), good[0], step(0, ICONS)],
                    [good[0], step(0, ICONS, 1), *good[2:]], [*good, forms(ICONS)],
                    [good[0], step(0, dict(ICONS, places=[1, 2, 3])), *good[2:]],
                    [good[0], step(0, dict(ICONS, counts=[*ICONS["counts"][:7], 198, 2, 7])), *good[2:]],
                    [forms(twice), step(0, twice), *good[2:]], [(b"J", {"step": "land"}), *good]):
            with self.assertRaises(_Wrong):
                images.gather(bad)

    def test_the_rarest_forms_are_left_out(self):
        many = [images.Kind(k, 0, dict.fromkeys(images.COUNTS, 0), (0, 0, 0),
                            [(7, 0, 4 * (n + 1), 4, 1, n + 1) for n in range(400)]) for k in images.KINDS]
        told, packs, left = images.settle(images.Reading(kinds=many))
        self.assertEqual((len(told) + len(packs), left), (images.ROWS_MOST, 302))
        self.assertEqual({f[0]: min(g[-1] for g in told if g[0] == f[0]) for f in told}, {1: 152, 2: 152})
        self.assertEqual(told[0], (1, 7, 0, 1600, 4, 1, 400))


class JobTest(unittest.TestCase):
    def test_a_share_file_needs_the_label(self):
        j = check(job([COUNT, WRITE]))
        self.assertEqual(jobs.columns_of(j)["t_dp55a"], list(images.FORMS))
        self.assertEqual(jobs.columns_of(j)["t_dp55b"], list(images.PACKS))
        self.assertIn("counts only, no picture", jobs.preview(j)["reads"][0])
        self.assertIn("as counts", jobs.summary(j))
        got = refusals(job([COUNT, dict(WRITE, notes=["summary"])]))
        self.assertEqual([r.where for r in got], ["ops[1].tables[0]", "ops[1].tables[1]"])
        self.assertIn("DP55", got[0].text)
        self.assertIn("image_counts", guard.LABELS)

    def test_once_a_job_and_both_tables(self):
        def wrong(*ops):
            return [r.where for r in refusals(job([*ops, WRITE]))]

        self.assertEqual(wrong(COUNT, dict(COUNT, forms="more", packs="again")), ["ops[1]"])
        self.assertTrue(wrong(dict(COUNT, packs="t_dp55a")))
        self.assertTrue(wrong({k: v for k, v in COUNT.items() if k != "packs"}))
        self.assertTrue(wrong(dict(COUNT, most=1000)))


class CountImagesTest(tt.ReaderBase):
    def setUp(self):
        super().setUp()
        self.db.import_tables({textdb.LEADS["character_names"][0]: {1: "Quillon Marrowgate"}},       # Extract's row was run
                              container=textdb.LEAD_CONTAINERS[0], language="engus", sha256="c" * 64, skipped=0)
        self.plan({"tables": {}, "images": {"0": ICONS, "1": TEXTURES}})

    def run_it(self, name: str, state: str = "done") -> dict:
        doc = {"format": jobs.FORMAT, "id": name, "title": "x", "ops": [COUNT, dict(WRITE, name=name)]}
        return self.run_job(json.dumps(doc).encode(), state=state)

    def shared(self, name: str) -> list[list[tuple]]:
        doc = json.loads((self.p.share / (name + ".json")).read_text("utf-8"))
        self.assertEqual(doc["notes"], ["image_counts"])
        return [[tuple(r) for r in t["rows"]] for t in doc["tables"]]

    def test_the_counts_reach_the_share_file_and_the_log(self):
        _, seq = logbook.lines_after(0, limit=0)
        self.run_it("en-0970-dp55")
        self.assertEqual(self.shared("en-0970-dp55"), [FORMS, PACKS])
        said = "\n".join(x["msg"] for x in logbook.lines_after(seq)[0])
        for words in ("icons: 4,000 packs with 1,300 different numbers; 200 opened, 1 of them could not be read; 199 images in 2 "
                      "forms, 0 of them in a format the reader doesn't know; 2 of another shape; the largest pack has 1,048,704 bytes",
                      "characters' textures: 1,190 packs with 610 different numbers", "30 of them in a format the reader doesn't know"):
            self.assertIn(words, said)
        self.assertNotIn(str(self.p.root), said)

    def test_a_kind_that_lies_elsewhere_is_an_answer_too(self):
        self.plan({"tables": {}, "images": {"1": TEXTURES}})
        self.run_it("en-0971-dp55")
        got = self.shared("en-0971-dp55")
        self.assertEqual((got[0], got[1]), (FORMS[2:], [(1, 1, *[0] * 13), PACKS[1]]))
        self.plan({"tables": {}})
        _, seq = logbook.lines_after(0, limit=0)
        self.run_it("en-0972-dp55")
        self.assertIn("icons: not counted (none lie where the reader looked)",
                      "\n".join(x["msg"] for x in logbook.lines_after(seq)[0]))
        self.assertEqual(self.shared("en-0972-dp55"), [[], [(1, 1, *[0] * 13), (2, 1, *[0] * 13)]])

    def test_when_nothing_can_be_read_the_job_says_why(self):
        self.plan({"tables": {}, "images": {"0": 9, "1": 1}})
        self.assertIn("Oodle", json.dumps(self.run_it("en-0973-dp55", state="failed")))

    def test_it_waits_for_the_game_to_close(self):
        runs = [True]
        self.r._game_runs = lambda: runs[0]
        doc = {"format": jobs.FORMAT, "id": "en-0974-dp55", "title": "x", "ops": [COUNT, dict(WRITE, name="en-0974-dp55")]}
        with mock.patch.object(runner, "WAIT_POLL", 0.02):
            card = self.r.add("job.json", json.dumps(doc).encode())[0]["id"]
            self.r.act(card, "start")
            self.assertTrue(wait_for(lambda: self.card(card)["state"] == "waiting"))
            runs[0] = False
            self.assertTrue(wait_for(lambda: self.card(card)["state"] == "done"))


if __name__ == "__main__":
    unittest.main()
