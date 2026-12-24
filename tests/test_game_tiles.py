"""check_game_tiles, and make_map_overview from the game's own files (DP39, settled S107): a map sheet's pictures through
EldenNet's reader. The helper process is DataPiler's own; the library in it is a stand-in (reader_standin.py) with
invented colours. Covered: which variant is asked for, where each tile goes, what a missing one does, the numbers and
their comparison with an export, that nothing but numbers is shared, and what the reader's answers become."""

import _repo  # noqa: F401

import json
import struct
import unittest
from unittest import mock

import test_read_text as tt
from datapiler import devkit_helper, devkit_text, jobs, logbook, maptiles, textures

SIDE = 32
# Sheet 0, level 2: two by two places, one of them with nothing drawn. Each tile goes on where its neighbour ends, but
# for the step of 30 in blue between the lower left one and the one above it. Another sheet and level stand between.
MASKS = [[0, 1, 5, 5, 1, 1], [0, 2, 0, 0, 1, 6], [0, 2, 1, 0, 1, 0], [10, 2, 0, 0, 1, 1], [0, 2, 0, 1, 1, 1],
         [0, 2, 1, 1, 0, 0]]
TILES = {"0/2/0/0/6": [10, 50, 40, 255], "0/2/0/0/0": [9, 9, 9, 255], "0/2/0/0/2": [90, 9, 9, 255],
         "0/2/1/0/0": [10 + SIDE, 50, 40, 255], "0/2/0/1/1": [10, 50 - SIDE, 10, 255], "0/2/0/1/0": [7, 7, 7, 255]}
PLAN = {"tables": {}, "masks": MASKS, "tiles": TILES, "side": SIDE}
CHECK = {"op": "check_game_tiles", "as": "seen", "sheet": 0, "level": 2}
IMAGE = {"op": "make_map_overview", "name": "picture", "sheet": 0, "level": 2, "from": "game"}
NAMES = [c for c, _ in maptiles.COLUMNS]
SHARE = {"op": "write_share", "name": "seen", "tables": ["seen"], "columns": {"seen": NAMES}}


def pixels(colour: list[int], side: int = SIDE, step: int = 1) -> bytes:
    return b"".join(bytes([colour[0] + x * step, colour[1] + y * step, *colour[2:]]) for y in range(side)
                    for x in range(side))


class GameTilesTest(tt.ReaderBase):
    def job(self, *ops: dict, name: str = "en-0907-tiles", state: str = "done", told: bool = True) -> dict:
        with mock.patch.object(self.r, "_devkit_told", lambda: told):
            return self.run_job(json.dumps({"format": jobs.FORMAT, "id": name, "title": "x", "ops": list(ops)}).encode(),
                                state=state)

    def rows(self) -> list[dict]:
        t = json.loads((self.p.share / "seen.json").read_text("utf-8"))["tables"][0]
        return [dict(zip([c["name"] for c in t["columns"]], r)) for r in t["rows"]]

    def image(self, name: str = "en-0907-tiles") -> tuple[int, int, bytes]:
        w, h, data = textures.png_decode((self.p.local / name / "picture.png").read_bytes())
        return w, h, bytes(data)

    def tile_of(self, picture: tuple[int, int, bytes], column: int, line: int, side: int = SIDE) -> bytes:
        w, _, data = picture
        return b"".join(data[((line * side + k) * w + column * side) * 4:][:side * 4] for k in range(side))

    # ---- the image

    def test_each_place_has_the_variant_its_mask_names_and_rows_go_up(self):
        self.plan(PLAN)
        _, seq = logbook.lines_after(0, limit=0)
        card = self.job(IMAGE)
        self.assertEqual((card["ops"][0]["done"], card["ops"][0]["of"]), (3, 3))
        got = self.image()
        self.assertEqual(got[:2], (2 * SIDE, 2 * SIDE))
        self.assertEqual(self.tile_of(got, 0, 1), pixels(TILES["0/2/0/0/6"]))
        self.assertEqual(self.tile_of(got, 1, 1), pixels(TILES["0/2/1/0/0"]))
        self.assertEqual(self.tile_of(got, 0, 0), pixels(TILES["0/2/0/1/1"]))
        self.assertEqual(self.tile_of(got, 1, 0), bytes(SIDE * SIDE * 4))
        said = "\n".join(x["msg"] for x in logbook.lines_after(seq)[0])
        self.assertIn("4 places in the level's masks, a tile at 3 of them, 3 of those read; answers of the others: none",
                      said)
        for word in ("Invented Gäme", "Invented Reader", str(self.p.root)):
            self.assertNotIn(word, said)
        self.assertFalse(any(self.p.share.glob("*.json")))

    def test_the_bare_tiles_one_code_and_a_smaller_picture(self):
        self.plan(PLAN)
        self.job(dict(IMAGE, variant="base", rows_from="top"), name="en-0907-base")
        got = self.image("en-0907-base")
        self.assertEqual(self.tile_of(got, 0, 0), pixels(TILES["0/2/0/0/0"]))
        self.assertEqual(self.tile_of(got, 0, 1), pixels(TILES["0/2/0/1/0"]))
        self.job(dict(IMAGE, variant="code", code=2, shrink=4), name="en-0907-code")      # one place has that variant
        got = self.image("en-0907-code")
        self.assertEqual(got[:2], (16, 16))
        self.assertEqual(self.tile_of(got, 0, 1, 8), pixels(TILES["0/2/0/0/2"], 8, 4))
        self.assertEqual(self.tile_of(got, 0, 0, 8), pixels(TILES["0/2/0/1/0"], 8, 4))
        self.job(dict(IMAGE, labels=True), name="en-0907-labels")
        self.assertNotEqual(self.tile_of(self.image("en-0907-labels"), 0, 1), pixels(TILES["0/2/0/0/6"]))

    def test_s110_the_map_alone_ends_where_it_does(self):
        # The one above ends 5 pixels from the left and 7 from the top, and the one to the right holds none of the map.
        self.plan(dict(PLAN, outside={"0/2/0/1": [5, 7, SIDE, SIDE], "0/2/0/0": [5, 0, SIDE, 20], "0/2/1/0": [0, 0, 0, 0]}))
        _, seq = logbook.lines_after(0, limit=0)
        self.job(IMAGE)
        w, h, data = self.image()
        self.assertEqual((w, h), (SIDE - 5, SIDE - 7 + 20))
        up, low = pixels(TILES["0/2/0/1/1"]), pixels(TILES["0/2/0/0/6"])
        self.assertEqual(data[:w * 4], up[(7 * SIDE + 5) * 4:8 * SIDE * 4])
        self.assertEqual(data[-w * 4:], low[(19 * SIDE + 5) * 4:20 * SIDE * 4])
        self.assertIn("%d by %d pixels, from 5 across and 7 down in the whole level's 64 by 64;" % (w, h),
                      "\n".join(x["msg"] for x in logbook.lines_after(seq)[0]))
        self.job(dict(IMAGE, labels=True), name="en-0907-labels")          # none outside the map
        self.assertEqual(self.image("en-0907-labels")[:2], (w, h))
        self.job(dict(IMAGE, area="whole"), name="en-0907-whole")          # all that the tiles hold
        got = self.image("en-0907-whole")
        self.assertEqual(got[:2], (2 * SIDE, 2 * SIDE))
        self.assertEqual(self.tile_of(got, 1, 1), pixels(TILES["0/2/1/0/0"]))
        nothing = {"0/2/%d/%d" % at: [0, 0, 0, 0] for at in ((0, 0), (0, 1), (1, 0))}
        self.plan(dict(PLAN, outside=nothing))
        self.assertIn("none of the map lies in that level", json.dumps(self.job(IMAGE, name="en-0907-none", state="failed")))

    def test_s110_the_check_takes_whole_tiles_and_says_where_an_edge_runs(self):
        self.plan(dict(PLAN, outside={"0/2/0/1": [0, 0, 0, 0]}, seam=9))
        _, seq = logbook.lines_after(0, limit=0)
        self.job(CHECK, SHARE)
        self.assertEqual(self.rows()[0]["above"], 1033)                    # the one above is there whole
        self.assertIn("straight lines of pixels a little see-through: at columns 9, 41 and at rows none from below",
                      "\n".join(x["msg"] for x in logbook.lines_after(seq)[0]))
        lines = maptiles._Lines()
        lines.add(0, [bytes([1, 1, 1, 1, 0]), bytes([1, 1, 1, 0, 0]), bytes([1, 1, 0, 0, 0])], None, 5)
        lines.add(3, [bytes([1, 0, 0, 0, 0])] * 2, [bytes([9, 0, 0, 0, 0]), bytes([9, 9, 0, 0, 0])], 5)
        self.assertEqual(lines.words(), "0, 3")
        many = maptiles._Lines()
        many.add(0, [bytes([k % 2]) for k in range(20)], None, 1)
        self.assertEqual(many.words(), "1, 3, 5, 7, 9, 11, 4 more")
        self.assertEqual(maptiles._Lines().words(), "none")

    def test_a_tile_that_cannot_be_read_stays_empty_and_is_counted(self):
        self.plan(dict(PLAN, tiles=dict(TILES, **{"0/2/0/0/6": 5})))
        _, seq = logbook.lines_after(0, limit=0)
        card = self.job(IMAGE)
        self.assertEqual((card["ops"][0]["done"], card["ops"][0]["of"]), (2, 3))
        self.assertEqual(self.tile_of(self.image(), 0, 1), bytes(SIDE * SIDE * 4))
        self.assertIn("answers of the others: 5 (1 times)", "\n".join(x["msg"] for x in logbook.lines_after(seq)[0]))

    def test_an_image_too_large_is_refused_before_it_is_made(self):
        self.plan(PLAN)
        with mock.patch.object(textures, "MAX_SIDE", 2 * SIDE - 1):
            card = self.job(IMAGE, state="failed")
        self.assertIn("choose a smaller level or shrink it", json.dumps(card))
        with mock.patch.object(textures, "MAX_SIDE", 2 * SIDE - 1):
            self.job(dict(IMAGE, shrink=2), name="en-0907-half")

    # ---- the numbers

    def test_the_numbers_say_how_tiles_meet(self):
        self.plan(PLAN)
        self.job(CHECK, SHARE)
        low, up, right = self.rows()
        self.assertEqual([(r["x"], r["y"], r["mask"], r["answer"], r["width"], r["height"]) for r in (low, up, right)],
                         [(0, 0, 6, 0, SIDE, SIDE), (0, 1, 1, 0, SIDE, SIDE), (1, 0, 0, 0, SIDE, SIDE)])
        # one step in one of three colours is 33 hundredths; 30 more in another are ten
        self.assertEqual((low["right"], low["above"], low["inside"]), (33, 1033, 33))
        self.assertEqual((up["right"], up["above"], right["right"], right["above"]), (-1, -1, -1, -1))
        self.assertEqual({(r["colour"], r["alpha"]) for r in self.rows()}, {(-1, -1)})

    def test_an_export_of_the_same_tiles_is_compared(self):
        self.plan(PLAN)
        d = self.p.root / "exports"
        d.mkdir()

        def put(name: str, data: bytes, side: int = SIDE) -> None:
            (d / ("MENU_MapTile_M00_L2_%s.png" % name)).write_bytes(textures.png_encode(side, side, data))

        put("00_00_00000006", pixels(TILES["0/2/0/0/6"]))
        other = bytearray(pixels(TILES["0/2/0/1/1"]))
        other[2], other[7] = other[2] + 4, 253
        put("00_01_00000001", bytes(other))
        put("01_00_00000000", bytes(8 * 8 * 4), 8)              # another size: no comparison
        put("01_00_00000004", pixels(TILES["0/2/1/0/0"]))       # another variant's: not looked at
        self.job(CHECK, SHARE)
        self.assertEqual([(r["colour"], r["alpha"]) for r in self.rows()], [(0, 0), (4, 2), (-1, -1)])

    def test_a_colour_that_cannot_be_seen_does_not_count(self):
        clear = bytes([1, 2, 3, 0]) * (SIDE * SIDE)
        tile = maptiles.Tile(0, 0, 0, 0, SIDE, SIDE, clear)
        png = self.p.root / "clear.png"
        png.write_bytes(textures.png_encode(SIDE, SIDE, bytes([200, 2, 3, 0]) * (SIDE * SIDE)))
        self.assertEqual(maptiles._beside(tile, png), (0, 0))
        self.assertEqual(maptiles._apart(clear[:SIDE * 4], clear[:SIDE * 4]), -1)
        png.write_bytes(b"no image")
        self.assertEqual(maptiles._beside(tile, png), (-1, -1))

    # ---- what can go wrong

    def test_the_reader_s_answers_in_words(self):
        for plan, want in ((dict(PLAN, masks_answer=1), "has no list of its map's pictures"),
                           (dict(PLAN, masks_answer=9), "Oodle library"),
                           (dict(PLAN, masks=MASKS[:1]), "the game draws no level 2 of a map sheet 0"),
                           (dict(PLAN, tiles={}), "none of the pictures"),
                           (dict(PLAN, tiles={k: 4 for k in TILES}), "not in the form the devkit knows"),
                           (dict(PLAN, side=600), "larger than the devkit reads"),
                           (dict(PLAN, abi=2), "take the newest DataPiler update"),
                           ({"raw": ""}, "stopped before it was done")):
            self.plan(plan)
            card = self.job(CHECK, state="failed", name="en-0907-" + format(hash(want) & 0xFFFF, "04x"))
            self.assertIn(want, json.dumps(card))

    def test_the_disclosure_comes_first(self):
        self.plan(PLAN)
        self.assertIn("run Extract's Characters on maps row once first", json.dumps(
            self.job(CHECK, state="failed", told=False)))

    def test_frames_that_the_helper_never_sends_are_refused(self):
        def frame(kind: bytes, data: bytes) -> bytes:
            return struct.pack("<cI", kind, len(data)) + data

        def step(name: str, **more) -> bytes:
            return frame(b"J", json.dumps(dict(more, step=name)).encode())

        begin = step("library", abi=devkit_text.ABI) + step("open", answer=0, version=None, archives=1, usable=1, oodle=0, threads=1)
        masks = frame(b"M", struct.pack("<6I", 0, 2, 0, 0, 1, 1))
        told = step("masks", answer=0, sheets=1, refused=0, why=0, given=1)
        tile = frame(b"I", struct.pack("<6I", 0, 0, 1, 0, 1, 1) + bytes(4))
        good = begin + masks + told + tile + step("done")
        for at, body in enumerate((good, begin + masks + told + step("done"), begin + masks + tile + step("done"),
                                   begin + told + tile + step("done"), begin + masks + masks + told + tile + step("done"),
                                   begin + masks + told + masks + tile + step("done"), good[:-len(step("done"))] + tile,
                                   begin + masks + told + told + tile + step("done"), begin + step("done"),
                                   begin + masks + told + frame(b"I", struct.pack("<6I", 0, 1, 1, 0, 1, 1) + bytes(4)),
                                   begin + masks + told + frame(b"I", struct.pack("<6I", 0, 0, 1, 0, 1, 2) + bytes(4)),
                                   begin + masks + told + frame(b"I", struct.pack("<6I", 0, 0, 1, 4, 0, 0) + bytes(4)),
                                   begin + frame(b"M", struct.pack("<6I", 1, 2, 0, 0, 1, 1)) + told + tile,
                                   begin + frame(b"M", bytes(23)), begin + frame(b"I", bytes(9)))):
            self.plan({"raw": body.hex()})
            card = self.job(CHECK, name="en-0908-%02d" % at, state="failed" if at else "done")
            if at:
                self.assertRegex(json.dumps(card), "a form DataPiler does not know|stopped before it was done|draws no level 2")

    def test_the_helper_s_frames_fit_and_have_the_library_s_shape(self):
        self.assertLessEqual(devkit_helper.ROOM + devkit_helper.TILE.size, devkit_text.FRAME_MAX)
        self.assertEqual((devkit_helper.ABI, devkit_helper.TILE.size, maptiles._MASK.size), (devkit_text.ABI, 24, 24))

    # ---- the job's words

    def test_what_a_job_may_ask(self):
        def check(op: dict) -> list:
            try:
                jobs.check(json.dumps({"format": jobs.FORMAT, "id": "en-0909", "title": "x", "ops": [op]}).encode(),
                           known_ids=(), share_names={})
            except jobs.JobRefused as e:
                return [(r.where, r.text) for r in e.refusals]
            return []

        self.assertEqual(check(IMAGE), [])
        self.assertEqual([w for w, _ in check(dict(IMAGE, masks=False, min_match=5, check=True))],
                         ["ops[0].check", "ops[0].min_match", "ops[0].masks"])
        self.assertEqual(check(dict(IMAGE, area="map")) + check(dict(IMAGE, area="whole")), [])
        self.assertEqual([w for w, _ in check(dict(IMAGE, area="all"))], ["ops[0].area"])
        exported = {k: v for k, v in IMAGE.items() if k != "from"}
        self.assertEqual([w for w, _ in check(dict(exported, area="map"))], ["ops[0].area"])
        self.assertEqual([w for w, _ in check(dict(IMAGE, **{"from": "me"}))], ["ops[0].from"])
        self.assertEqual([w for w, _ in check(dict(CHECK, level=10))], ["ops[0].level"])


if __name__ == "__main__":
    unittest.main()
