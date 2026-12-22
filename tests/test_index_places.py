"""index_places and Extract's Characters on maps row (DP39, settled S102): the placed characters of every map, from the
game through EldenNet's reader, kept in a local index. The helper process is DataPiler's own; the library in it is a
stand-in (reader_standin.py) with invented numbers. Covered: what is read and kept, that a second run reads the index
and a changed game or reader makes a new one, the maps a job names, the rule for share files, what cannot be read, and
the disclosure before the first reading."""

import _repo  # noqa: F401

import json
import os
import sqlite3
import struct
import unittest
from unittest import mock

import test_read_text as tt
from datapiler import devkit_text, jobs, logbook, places
from test_probe_exe import wait_for

SQUARE, CAVE, BROKEN = 60433900, 31050000, 11000000
MAPS = {str(SQUARE): {"places": [[2, 1230, 1043390700, 523000000, 101006000, 1.25, -2.5, 3],
                                 [13, -1, 7, None, None, 0, 0, 0],
                                 [2, 4300, 0, 43000000, 0, -8, 0.0625, 9], [10, 0, 1043390701, 523000001, 0, 5, 6, 7],
                                 [2, -1, 1043390702, -1, 0, 0, 0, 0]]},
        str(CAVE): {"places": [[2, 1230, 31050700, 523000000, 101003105, 0, 1, 0], [2, 0, 31050800, 523000002, 0, 0, 0, 0]]}}
ROWS = [(CAVE, 31050700, 523000000, 101003105, 1230, False, 0.0, 1.0, 0.0),
        (CAVE, 31050800, 523000002, 0, 0, False, 0.0, 0.0, 0.0),
        (SQUARE, 1043390700, 523000000, 101006000, 1230, False, 1.25, -2.5, 3.0),
        (SQUARE, 0, 43000000, 0, 4300, False, -8.0, 0.062, 9.0),
        (SQUARE, 1043390701, 523000001, 0, 0, True, 5.0, 6.0, 7.0)]
PICK = {"op": "filter", "as": "picked", "rows": "placed", "key": "npcParamId", "ids": [523000000]}
SHARED = ["map", "entityId", "npcParamId", "talkId", "model", "aside", "x", "y", "z"]


class IndexPlacesTest(tt.ReadTextTest):
    ROW = "map_characters"

    def setUp(self):
        super().setUp()
        self.plan({"tables": {}, "maps": MAPS})
        self.index = places.Index(self.p.index)
        some = [SQUARE, CAVE, BROKEN, *range(12000000, 12000300)]     # the whole list takes a second or more to ask for
        patched = mock.patch.object(places, "candidates", lambda: some)
        patched.start()
        self.addCleanup(patched.stop)

    def row(self) -> dict:
        return next(x for x in self.r.extract_state()["rows"] if x["id"] == self.ROW)

    def run_row(self, state: str = "done") -> dict:
        self.assertEqual(self.r.run_extract([self.ROW], confirm_devkit=True), {"ok": True})
        self.assertTrue(wait_for(lambda: self.row()["state"] in ("done", "failed", "cancelled")))
        row = self.row()
        self.assertEqual(row["state"], state, row)
        return row

    def job(self, *ops: dict, name: str, state: str = "done") -> dict:
        doc = {"format": jobs.FORMAT, "id": name, "title": "x", "ops": list(ops)}
        return self.run_job(json.dumps(doc).encode(), state=state)

    # ---- the numbers

    def test_the_numbers_asked_for_are_maps_of_the_game_by_their_pattern(self):
        mock.patch.stopall()
        got = places.candidates()
        self.assertEqual(len(got), len(set(got)))
        self.assertTrue({SQUARE, CAVE, BROKEN, 60433910, 61171200, 60090902, 10000000} <= set(got))
        self.assertEqual((min(got), max(got)), (10000000, 61717110))

    def test_the_helper_hands_over_the_library_s_own_place(self):
        # devkit_helper._Place and places._RECORD are both eldennet_devkit.h's en_dk_place
        self.assertEqual(struct.calcsize("<" + "IiIIii6f"), 48)
        self.assertEqual(places._RECORD.size, 52)

    # ---- the row

    def test_the_characters_go_into_the_index_and_counts_into_the_share_file(self):
        _, seq = logbook.lines_after(0, limit=0)
        row = self.run_row()
        self.assertEqual((row["result"]["count"], row["result"]["unit"]), (5, "characters"))
        self.assertNotIn("note", row["result"])
        self.assertEqual(self.index.rows(), ROWS)
        self.assertIn((256, 303), [(d["done"], d["of"]) for t, d in self.events if t == "extract.row"])
        self.assertEqual([(m.number, m.answer, m.parts, m.given) for m in self.index.maps()], [(CAVE, 0, 7, 2),
                                                                                               (SQUARE, 0, 10, 4)])
        share = json.loads((self.p.share / "extract-map_characters.json").read_text("utf-8"))["tables"]
        self.assertEqual([t["rows"] for t in share], [[[False, 4], [True, 1]], [[2]]])
        local = json.loads((self.p.local / "extract" / "map_characters.json").read_text("utf-8"))
        self.assertEqual([tuple(r) for r in local["tables"][0]["rows"]], ROWS)
        said = "\n".join(x["msg"] for x in logbook.lines_after(seq)[0])
        self.assertIn("2 maps, 6 characters", said)
        for word in ("Invented Gäme", "Invented Reader", str(self.p.root)):
            self.assertNotIn(word, said)

    def test_the_index_serves_until_the_game_or_the_reader_changes(self):
        self.run_row()
        self.plan({"tables": {}, "maps": {str(CAVE): MAPS[str(CAVE)]}})
        self.assertEqual(self.run_row()["result"]["count"], 5)                 # the reader wasn't asked
        (self.game_dir / "Data0.bdt").write_bytes(b"an update")
        self.assertEqual(self.run_row()["result"]["count"], 2)
        self.plan({"tables": {}, "maps": MAPS})
        self.put_library(body=b"MZ a newer invented library")
        self.assertEqual(self.run_row()["result"]["count"], 5)

    def test_a_reading_that_fails_leaves_the_index_before_it(self):
        self.run_row()
        (self.game_dir / "Data0.bdt").write_bytes(b"an update")
        self.plan({"open": 8, "tables": {}})
        self.assertIn("found no key", self.run_row("failed")["error"])
        self.assertEqual(self.index.rows(), ROWS)

    def test_a_file_that_is_no_index_is_made_anew(self):
        self.p.index.parent.mkdir(parents=True, exist_ok=True)
        self.p.index.write_bytes(b"not a database, and long enough to be looked at" * 40)
        self.assertFalse(self.index.exists())
        self.run_row()
        self.assertTrue(self.index.exists())

    def test_a_map_that_cannot_be_read_is_told_and_the_others_kept(self):
        self.plan({"tables": {}, "maps": dict(MAPS, **{str(BROKEN): {"answer": 4, "places": []}})})
        row = self.run_row()
        self.assertEqual((row["result"]["count"], row["result"]["note"]), (5, "1 maps could not be read; the log says why"))
        self.plan({"tables": {}, "maps": {str(BROKEN): {"answer": 9, "places": []}}})
        (self.game_dir / "Data0.bdt").write_bytes(b"an update")
        self.assertIn("Oodle library", self.run_row("failed")["error"])

    def test_a_map_of_an_unknown_version_is_told_apart_and_its_numbers_reach_no_job(self):
        later = {"answer": 7, "version": 75, "amiss": [1, 2, 4], "places": [[2, 4300, 5, 43000000, 0, 1, 2, 3], [2, 4300, 6, 77, 0, 1, 2, 3],
                                                        [2, 0, 7, 523000000, 101006000, 1, 2, 3]]}
        self.plan({"tables": {}, "maps": dict(MAPS, **{str(BROKEN): later, "12000000": dict(later, version=0, places=[])})})
        _, seq = logbook.lines_after(0, limit=0)
        row = self.run_row()
        self.assertEqual((row["result"]["count"], row["result"]["note"]), (5, "2 maps could not be read; the log says why"))
        self.assertEqual((self.index.rows(), self.index.rows([BROKEN])), (ROWS, []))
        good, none, new = self.index.groups()
        self.assertEqual((good.answer, good.version, good.maps, good.count["parts"], good.count["given"]), (0, 73, 2, 17, 6))
        self.assertEqual((good.judged, good.fit), (3, 1))
        self.assertEqual((none.answer, none.version, none.count["given"], none.areas), (7, 0, 0, {12: 1}))
        self.assertEqual((new.answer, new.version, new.judged, new.fit), (7, 75, 2, 1))
        self.assertEqual(new.count, {"parts": 8, "given": 3, "odd": 0, "through": 1, "models": 7, "characters": 3,
                                     "models_amiss": 1, "parts_amiss": 2, "strange": 4})
        self.assertEqual((good.areas, good.ends, new.areas), ({31: 1, 60: 1}, {0: 2}, {11: 1}))
        said = [x["msg"] for x in logbook.lines_after(seq)[0]]
        self.assertTrue(any("1 maps not read (%s), their files' version 75: 8 parts, 3 characters taken, 0 in a form of "
                            "their own; 1 of 2 rows begin with their model's number; 1 files read to their end, 7 models, "
                            "3 of them characters'; out of turn: 1 models, 2 parts; 4 characters without a character's model; "
                            "by area 11: 1; by last number 00: 1"
                            % devkit_text.words(7) in x for x in said), said)
        self.assertTrue(any("version not known" in x for x in said))
        # Whoever reads a share file made of these maps learns that some are missing
        self.assertEqual(json.loads((self.p.share / "extract-map_characters.json").read_text("utf-8"))["notes"],
                         ["summary", "maps_unread"])
        self.job({"op": "index_places", "as": "placed", "maps": "all"}, PICK,
                 {"op": "write_share", "name": "en-0906", "tables": ["picked"], "columns": {"picked": SHARED}}, name="en-0906")
        doc = json.loads((self.p.share / "en-0906.json").read_text("utf-8"))
        self.assertEqual((doc["notes"], len(doc["tables"][0]["rows"])), (["maps_unread"], 2))

    def test_a_map_of_an_older_version_that_the_reader_takes_is_a_map_like_any_other(self):
        older = {"answer": 0, "version": 51, "characters": 0, "places": []}
        self.plan({"tables": {}, "maps": dict(MAPS, **{str(BROKEN): older})})
        _, seq = logbook.lines_after(0, limit=0)
        row = self.run_row()
        self.assertEqual(row["result"]["count"], 5)
        self.assertNotIn("note", row["result"])
        self.assertEqual(json.loads((self.p.share / "extract-map_characters.json").read_text("utf-8"))["notes"], ["summary"])
        self.assertEqual([(g.answer, g.version, g.count["characters"]) for g in self.index.groups()], [(0, 51, 0), (0, 73, 6)])
        said = [x["msg"] for x in logbook.lines_after(seq)[0]]                  # told after every new reading
        self.assertTrue(any("1 maps read, their files' version 51: 5 parts, 0 characters taken" in x for x in said), said)

    def test_an_index_of_an_older_form_is_read_anew_and_still_says_that_the_words_were_shown(self):
        self.run_row()
        con = sqlite3.connect(self.p.index)
        with con:
            con.execute("UPDATE about SET form = 2")
            con.execute("ALTER TABLE maps DROP COLUMN strange")
        con.close()
        self.assertEqual((self.index.exists(), self.index.maps(), self.index.groups()), (True, [], []))
        self.job({"op": "index_places", "as": "placed", "maps": "all"}, name="en-0907-anew")
        self.assertEqual(self.index.rows(), ROWS)

    def test_many_areas_are_told_in_one_short_line(self):
        g = places.Group(7, 75, 40, dict.fromkeys(places._COUNTS[1:], 0), 0, 0, {a: a - 9 for a in range(10, 25)}, {0: 40})
        said = places.told(g)
        self.assertIn("by area 24: 15, 23: 14,", said)
        self.assertIn("13: 4, others: 6; by last number 00: 40", said)

    def test_the_disclosure_comes_before_the_first_reading_of_either_row(self):
        asked = self.r.run_extract([self.ROW])
        self.assertTrue(asked["ask"]["devkit"])
        self.assertIn(devkit_text.DISCLOSURE, asked["ask"]["text"])
        card = self.job({"op": "index_places", "as": "placed", "maps": "all"}, name="en-0900-early", state="failed")
        self.assertIn("run Extract's Characters on maps row once first", json.dumps(card))
        self.assertFalse(self.index.exists())
        self.run_row()
        self.assertEqual(self.r.run_extract([self.ROW]), {"ok": True})
        self.assertTrue(wait_for(lambda: self.row()["state"] == "done"))

    # ---- a job's step

    def test_a_job_takes_the_maps_it_names_and_shares_the_rows_it_picked(self):
        self.run_row()
        write = {"op": "write_share", "name": "en-0900-places", "tables": ["picked"], "columns": {"picked": SHARED}}
        self.job({"op": "index_places", "as": "placed", "maps": "all"}, PICK, write, name="en-0900-places")
        doc = json.loads((self.p.share / "en-0900-places.json").read_text("utf-8"))
        self.assertEqual([tuple(r) for r in doc["tables"][0]["rows"]], [ROWS[0], ROWS[2]])
        for name, maps, want in (("en-0901-caves", ["m31_*"], ROWS[:2]),
                                 ("en-0901-square", ["m60_43_39_00", "m12_00_00_00"], ROWS[2:])):
            self.job({"op": "index_places", "as": "placed", "maps": maps},
                     {"op": "write_local", "name": "seen", "tables": ["placed"]}, name=name)
            local = json.loads((self.p.local / name / "seen.json").read_text("utf-8"))
            self.assertEqual([tuple(r) for r in local["tables"][0]["rows"]], want)

    def test_dp40_a_job_shares_who_can_talk_and_who_stands_on_a_map_it_names(self):
        self.run_row()
        place = {"op": "index_places", "as": "placed", "maps": "all"}
        write = {"op": "write_share", "name": "picked", "tables": ["b"], "columns": {"b": SHARED}}
        for name, pick, want in (("en-0904-talk", {"speakers": True}, [r for r in ROWS if r[3] > 0]),
                                 ("en-0904-map", {"maps": ["m31_05_00_00"]}, [r for r in ROWS if r[0] == CAVE]),
                                 ("en-0904-both", {"speakers": True, "maps": ["m31_05_00_00", "m12_00_00_00"]},
                                  [r for r in ROWS if r[0] == CAVE and r[3] > 0])):
            self.assertTrue(0 < len(want) <= len(ROWS) // 2, name)       # check 6: at most half of what was read
            self.job(place, dict({"op": "filter", "as": "b", "rows": "placed"}, **pick), dict(write, name=name), name=name)
            doc = json.loads((self.p.share / (name + ".json")).read_text("utf-8"))
            self.assertEqual([tuple(r) for r in doc["tables"][0]["rows"]], want)

    def test_dp40_a_pick_over_its_cap_fails_and_is_not_cut_short(self):
        self.run_row()
        place = {"op": "index_places", "as": "placed", "maps": "all"}
        half = [{"op": "filter", "as": n, "rows": "placed", "speakers": True, "where": {"talkId": w}}
                for n, w in (("low", {"lt": 200000000}), ("high", {"ge": 200000000}))]
        speakers = sum(r[3] > 0 for r in ROWS)
        self.assertGreater(speakers, 1)
        write = {"op": "write_local", "name": "seen", "tables": ["low", "high"]}
        with mock.patch.object(jobs, "MAX_PICK", speakers):
            self.job(place, *half, write, name="en-0905-fits")
        with mock.patch.object(jobs, "MAX_PICK", speakers - 1):         # two picks, each within it, count together
            card = self.job(place, *half, write, name="en-0905-over", state="failed")
        self.assertIn("this job picks %d characters because they can talk, and %d is the most (DP40)"
                      % (speakers, speakers - 1), json.dumps(card))
        self.assertFalse((self.p.local / "en-0905-over").exists())

    def test_the_card_says_what_the_step_does(self):
        doc = {"format": jobs.FORMAT, "id": "en-0903-card", "title": "x",
               "ops": [{"op": "index_places", "as": "placed", "maps": ["m31_*", "m60_43_39_00"]}, PICK,
                       {"op": "filter", "as": "bosses", "rows": "placed", "slots": "boss"},
                       {"op": "write_local", "name": "seen", "tables": ["picked", "bosses"]}]}
        job = jobs.check(json.dumps(doc).encode(), known_ids=(), share_names={})
        self.assertFalse(job.uses_link)
        self.assertEqual(jobs.columns_of(job)["picked"], list(jobs.PLACEMENT_COLUMNS + places.MORE))
        self.assertIn("from your game's own files through EldenNet's devkit", jobs.preview(job)["reads"][0])
        self.assertIn("through EldenNet's devkit", jobs.summary(job))

    def test_no_whole_map_reaches_a_share_file(self):
        write = {"op": "write_share", "name": "x", "tables": ["placed"], "columns": {"placed": SHARED}}
        for ops in ([write], [{"op": "filter", "as": "f", "rows": "placed", "where": {"talkId": {"gt": 0}}},
                              dict(write, tables=["f"], columns={"f": SHARED})]):
            doc = {"format": jobs.FORMAT, "id": "en-0902-all", "title": "x",
                   "ops": [{"op": "index_places", "as": "placed", "maps": "all"}, *ops]}
            with self.assertRaises(jobs.JobRefused) as e:
                jobs.check(json.dumps(doc).encode(), known_ids=(), share_names={})
            self.assertIn("DP8", " ".join(str(r.text) for r in e.exception.refusals))


# The tests of the text's own reading run once, in test_read_text.
for _name in [n for n in dir(tt.ReadTextTest) if n.startswith("test_")]:
    setattr(IndexPlacesTest, _name, None)


if __name__ == "__main__":
    unittest.main()
