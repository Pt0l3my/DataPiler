"""The game folder set in Settings isn't there (S130): the game was removed, or its drive isn't connected. A job that
reads the game says so before its first step, and a failed call to Smithbox adds it to its own words."""

import _repo  # noqa: F401

import json
import shutil

import test_read_text as tt
from datapiler import jobs, link, runner

FETCH = {"op": "fetch_rows", "as": "npcs", "param": "NpcParam", "fields": ["nameId"]}
PLACES = {"op": "index_places", "as": "placed", "maps": "all"}
COUNT = {"op": "count", "as": "t_n", "rows": "npcs"}
CALL = "the call ListParamRows to Smithbox's server failed: UNKNOWN"


class NoGameTest(tt.ReaderBase):
    def setUp(self):
        super().setUp()
        self.link.state = "on"

    def job(self, *ops: dict, name: str, state: str = "failed") -> dict:
        return self.run_job(json.dumps({"format": jobs.FORMAT, "id": name, "title": "x", "ops": list(ops)}).encode(),
                            state=state)

    def test_a_job_that_reads_the_game_says_so_before_its_first_step(self):
        shutil.rmtree(self.game_dir)
        card = self.job(FETCH, COUNT, PLACES, name="test-9801-gone")
        self.assertEqual(card["result"]["failed"], {"op": 2, "why": runner.GAME_DIR_GONE, "check": None, "where": None})
        self.assertEqual(self.link.calls, [])                       # nothing was read for nothing
        self.assertNotIn(str(self.game_dir), json.dumps(card))

    def test_a_folder_without_the_game_is_told_apart(self):
        (self.game_dir / "eldenring.exe").unlink()
        card = self.job(FETCH, COUNT, PLACES, name="test-9802-empty")
        self.assertEqual(card["result"]["failed"]["why"], runner.GAME_DIR_UNSET)
        self.assertEqual(self.link.calls, [])

    def test_a_job_of_smithbox_alone_runs_without_the_folder(self):
        shutil.rmtree(self.game_dir)
        self.job(FETCH, COUNT, name="test-9803-rows", state="done")

    def test_a_failed_call_to_smithbox_says_that_the_folder_is_gone(self):
        self.link.fail = link.LinkError(CALL)
        card = self.job(FETCH, COUNT, name="test-9804-call")
        self.assertEqual(card["result"]["failed"]["why"], CALL)     # the game is there: Smithbox's own words alone
        shutil.rmtree(self.game_dir)
        card = self.job(FETCH, COUNT, name="test-9805-call")
        self.assertEqual((card["result"]["failed"]["op"], card["result"]["failed"]["why"]),
                         (0, "%s - %s" % (CALL, runner.GAME_DIR_GONE)))

    def test_the_extract_row_says_so_too(self):
        shutil.rmtree(self.game_dir)
        rows = {x["id"]: x for x in self.r.extract_state()["rows"]}
        for row in ("game_text", "map_characters"):
            self.assertIn(runner.GAME_DIR_GONE, json.dumps(rows[row], ensure_ascii=False))


if __name__ == "__main__":
    import unittest

    unittest.main()
