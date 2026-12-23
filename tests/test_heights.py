"""draw_heights and draw_floor (DP39, settled S111): how high the ground lies, through EldenNet's reader. The helper
process is DataPiler's own; the library in it is a stand-in (reader_standin.py) with an invented ground. Covered: that
every sample and cell arrives where it belongs, where the three pictures put them beside the map's own tiles, the counts
by tile and of the characters, what the reader's answers become, and that nothing is shared."""

import _repo  # noqa: F401

import ctypes
import json
import struct
import unittest
from array import array
from unittest import mock

import test_read_text as tt
from datapiler import devkit, devkit_helper, devkit_text, heights, jobs, logbook, places, textures

SIDE = 1_312                             # pixels of each of the three pictures
GOOD, POOR = [900, 3, 2400, 2, 1, 5000, 7, 4], [1, 0, 60, 0, 0, 70, 0, 0]
# The ground: a level square of 10 m in the north-west corner, 64 pixels each way, with a slope of 2 in 10 rising
# eastward right of it; and one of 50 m that begins at the tile 2 across and 3 down, 32 pixels each way.
LAND = {"boxes": [[0, 0, 129, 129, 100], [128, 192, 65, 65, 500]], "tile": [0, 0, 4225], "pieces": [GOOD, POOR],
        "tiles": {"0/0": [4225, 0, 0], "1/0": [4000, 225, 0], "0/1": [0, 4225, 0], "2/3": [4225, 0, 0]}}
# The map's own tiles at level 0: in the north-west corner, in the one beside it to the east, and 3 down from it. As on
# the game's base map, the frame's last columns hold no tile at all.
MASKS = [[0, 0, 0, 40, 1, 0], [0, 0, 1, 40, 1, 0], [0, 0, 0, 37, 1, 0], [0, 0, 37, 5, 0, 0]]
TILES = {"0/0/0/40/0": [10, 0, 40, 255], "0/0/1/40/0": [0, 10, 200, 255], "0/0/0/37/0": [0, 0, 90, 255]}
PLAN = {"tables": {}, "masks": MASKS, "tiles": TILES, "side": 256, "land": {"0": LAND}}
HEIGHTS = {"op": "draw_heights", "name": "ground", "sheet": 0}
FLOOR = {"op": "draw_floor", "name": "floor", "map": "m31_05_00_00"}
CELLS = [[-1, 4, 1.0], [0, 4, 1.0], [0, 5, 1.0], [0, 7, 21.0]]
FLOORS = {"31050000": {"cells": CELLS, "counts": [30, 25, 20, 3, 1, 90, 40, 2, 5, 0], "pieces": GOOD}}


class HeightsTest(tt.ReaderBase):
    def job(self, *ops: dict, name: str = "en-0910-heights", state: str = "done", told: bool = True) -> dict:
        with mock.patch.object(self.r, "_devkit_told", lambda: told):
            return self.run_job(json.dumps({"format": jobs.FORMAT, "id": name, "title": "x", "ops": list(ops)}).encode(),
                                state=state)

    def said(self, seq: int) -> str:
        return "\n".join(x["msg"] for x in logbook.lines_after(seq, limit=500)[0])

    def test_the_three_pictures_lie_on_one_another(self):
        self.plan(PLAN)
        _, seq = logbook.lines_after(0, limit=0)
        card = self.job(HEIGHTS)
        self.assertEqual((card["ops"][0]["done"], card["ops"][0]["of"], card["ops"][0]["unit"]), (3, 3, "tiles"))
        w, h, data = textures.png_decode((self.p.local / "en-0910-heights" / "ground.png").read_bytes())
        self.assertEqual((w, h), (3 * SIDE + 2 * heights.GAP, SIDE))

        def at(picture: int, x: int, y: int) -> tuple:
            i = (y * w + picture * (SIDE + heights.GAP) + x) * 4
            return tuple(data[i:i + 4])

        self.assertEqual(at(0, 3, 5), (10 + 24, 40, 40, 255))                # level ground leaves the map's colour
        self.assertEqual(at(0, 40, 5), (64, 10 + 40, 200, 255))              # the second tile, on the same ground
        self.assertEqual(at(0, 3, 40), (92, 92, 92, 255))                    # ground outside the map: dim
        self.assertEqual(at(0, 3, 100), (24 + 255 >> 1, 32 >> 1, 90 + 200 >> 1, 255))  # a map without a ground
        self.assertEqual(at(0, 200, 5), (0, 0, 0, 255))                      # neither
        self.assertEqual(at(1, 3, 5), at(1, 63, 63))
        self.assertNotEqual(at(1, 3, 5), at(1, 64, 96))                      # another height, another colour
        self.assertEqual((at(1, 64, 5), at(1, 3, 64), at(1, 96, 96)), ((0, 0, 0, 255),) * 3)
        self.assertEqual((at(1, 64, 96), at(1, 95, 127)), (at(1, 70, 100),) * 2)
        self.assertEqual([at(2, *p) for p in ((3, 5), (40, 5), (3, 40), (70, 100), (200, 5))],
                         [(*heights._OWN, 255), (*heights._MIXED, 255), (*heights._FAR, 255), (*heights._OWN, 255),
                          (0, 0, 0, 255)])
        said = self.said(seq)
        for want in ("the squares' own ground: 900 placement files read and 3 not, 2400 models read and 2 not, 4993 put "
                     "in their places, 7 turned ones left out, 1 parts of models not read (first reason: ",
                     "the far view's ground: 1 placement files read and 0 not, 60 models read and 0 not, 70 put",
                     "4,321 samples from the squares, 1,234 from the far view; of 1,681 tiles 2 have the squares' ground "
                     "alone, 1 both, 1 the far view's alone, 1,677 none", "not compared with where characters stand",
                     "at most ", "workspace image ground.png written: 3,952 by 1,312 pixels"):
            self.assertIn(want, said)
        for word in ("Invented Gäme", "Invented Reader", str(self.p.root)):
            self.assertNotIn(word, said)
        self.assertFalse(any(self.p.share.glob("*.json")))

    def test_a_map_that_fills_part_of_its_frame_lies_on_its_ground(self):
        # As on the expansion's sheet: no tile in the first columns, none in the last, and none in the rows at the top.
        # One tile, 13 across and 33 from below, so 7 down from the frame's top; its picture is map in part.
        box = [8, 4, 32, 32]                              # of the tile's 32 pixels, from its top left
        land = {"boxes": [[13 * 64, 7 * 64, 65, 65, 100]], "tile": [4225, 0, 0], "pieces": [GOOD, POOR]}
        self.plan({"tables": {}, "side": 256, "land": {"10": land},
                   "masks": [[10, 0, 13, 33, 1, 0], [10, 0, 29, 12, 0, 0]],
                   "tiles": {"10/0/13/33/0": [10, 0, 40, 255]}, "outside": {"10/0/13/33": box}})
        _, seq = logbook.lines_after(0, limit=0)
        self.job(dict(HEIGHTS, sheet=10))
        w, _, data = textures.png_decode((self.p.local / "en-0910-heights" / "ground.png").read_bytes())
        seen, dim = set(), set()
        for y in range(SIDE):
            for x in range(SIDE):
                c = tuple(data[(y * w + x) * 4:(y * w + x) * 4 + 4])
                if c != (0, 0, 0, 255):
                    (dim if c == (92, 92, 92, 255) else seen).add((x, y))
        tile = {(x, y) for x in range(13 * 32, 14 * 32) for y in range(7 * 32, 8 * 32)}
        self.assertEqual(seen, {(x, y) for x, y in tile if x >= 13 * 32 + 8 and y >= 7 * 32 + 4})
        self.assertEqual(dim, tile - seen)                # the ground lies under the whole tile, and nowhere else
        self.assertIn("begins 424 across and 228 down in the sheet's frame of 1,312; its tiles are 30 across and 34 down "
                      "of 41", self.said(seq))

    def test_a_picture_that_fits_no_frame_is_refused(self):
        good = {"columns": 38, "rows": 41, "of_width": 1216, "of_height": 1312, "left": 0, "top": 3}
        self.assertEqual(heights.in_frame(good), (0, 3))
        self.assertEqual(heights.in_frame(dict(good, rows=34, of_height=1088)), (0, 3 + 7 * 32))
        for wrong in ({"columns": 42, "of_width": 1344}, {"rows": 42, "of_height": 1344}, {"rows": 0, "of_height": 0},
                      {"of_width": 608}, {"of_height": 1311}):
            with self.assertRaises(devkit.DevkitError):
                heights.in_frame(dict(good, **wrong))

    def test_the_characters_are_held_against_the_ground(self):
        # The square's west edge lies at 7,041 m and its north one at 16,688 m; the first is no multiple of 256.
        square = 60_27_65_00                             # its middle: 6,912 and 16,640 m
        maps = {str(square): {"places": [[2, 1, 0, 100, 0, 140, 10.5, 0], [2, 1, 0, 100, 0, 150, 13, 20],
                                         [2, 1, 0, 100, 0, 150, 7, 20], [2, 1, 0, 100, 0, 150, 7, 300],
                                         [10, 1, 0, 100, 0, 150, 10, 20]]}}
        self.plan(dict(PLAN, maps=maps))
        _, seq = logbook.lines_after(0, limit=0)
        with mock.patch.object(places, "candidates", lambda: [square]):
            self.job({"op": "index_places", "as": "placed", "maps": "all"}, HEIGHTS)
        self.assertIn("characters on tiles whose ground is the squares' alone: 1 stand within 2 metres of it, 1 above, 1 "
                      "below, 0 where none was read", self.said(seq))
        self.assertIn("characters on tiles whose ground is not, or not all, the squares': 0 stand within 2 metres of it, "
                      "0 above, 0 below, 1 where none was read", self.said(seq))

    def test_where_a_place_lies_and_the_ground_under_it(self):
        self.assertEqual(heights.world(60_43_39_00, 1.5, -2), (43 * 256 + 1.5, 39 * 256 - 2))
        self.assertEqual(heights.world(60_21_19_01, 0, 0), (21 * 512 + 128, 19 * 512 + 128))
        self.assertEqual(heights.world(60_10_09_02, 0, 0), (10 * 1024 + 384, 9 * 1024 + 384))
        self.assertIsNone(heights.world(60_43_39_10, 0, 0))
        self.assertIsNone(heights.world(60_00_00_99, 0, 0))
        land = heights.Land(samples=array("h", [heights.NO_GROUND]) * (heights.SIDE ** 2))
        s = heights.SIDE
        land.samples[5 * s + 7], land.samples[5 * s + 8] = 100, 200
        land.samples[6 * s + 7], land.samples[6 * s + 8] = 100, 200
        west, north = heights.FRAMES[10]
        self.assertAlmostEqual(heights.ground(land, 10, west + 7.25 * 4, north - 5.5 * 4), 12.5)
        self.assertIsNone(heights.ground(land, 10, west + 8.25 * 4, north - 5.5 * 4))
        self.assertIsNone(heights.ground(land, 10, west - 1, north - 5.5 * 4))
        self.assertIsNone(heights.ground(land, 10, west + s * 4, north - 5.5 * 4))

    def test_a_slope_towards_the_light_is_brighter(self):
        level, west, east = heights._light(0, 0), heights._light(0.2, 0), heights._light(-0.2, 0)
        self.assertAlmostEqual(level, 1)
        self.assertTrue(east < level < west)              # it rises eastward, so it faces the light in the north-west
        self.assertEqual(heights._light(-9, -9), 0)

    def test_a_floor_seen_from_above(self):
        self.plan({"tables": {}, "floors": FLOORS})
        _, seq = logbook.lines_after(0, limit=0)
        card = self.job(FLOOR)
        self.assertEqual((card["ops"][0]["done"], card["ops"][0]["unit"]), (4, "cells"))
        w, h, data = textures.png_decode((self.p.local / "en-0910-heights" / "floor.png").read_bytes())
        zoom = 6
        self.assertEqual((w, h), (6 * zoom, 4 * zoom))    # four cells across and two down, with a rim of one
        cells = [[bytes(data[(y * zoom * w + x * zoom) * 4:][:4]) for x in range(6)] for y in range(4)]
        shown = [[c != b"\0\0\0\xff" for c in row] for row in cells]
        self.assertEqual(shown, [[False] * 6, [False, True, True, False, True, False],
                                 [False, True, False, False, False, False], [False] * 6])       # north is up
        self.assertEqual(cells[1][1], cells[2][1])
        self.assertNotEqual(cells[1][1], cells[1][4])
        said = self.said(seq)
        for want in ("30 characters: 25 stand on a floor, 20 of them on the one shown and 5 under it; 3 have a surface of "
                     "the other way under them; a floor's corners go against the clock",
                     "90 floors one above the other, 40 of them reached on foot, 4 cells shown",
                     "2 backdrops and 5 models for afar left out"):
            self.assertIn(want, said)
        self.assertFalse(any(self.p.share.glob("*.json")))

    def test_a_map_without_a_floor_to_reach_does_not_stop_the_job(self):
        none = dict(FLOORS["31050000"], cells=[], counts=[30, 0, 0, 0, 0, 90, 0, 2, 5, 0])
        self.plan({"tables": {}, "floors": dict(FLOORS, **{"31060000": none})})
        _, seq = logbook.lines_after(0, limit=0)
        card = self.job(dict(FLOOR, map="m31_06_00_00", name="none"), FLOOR)
        self.assertEqual([(o["state"], o["done"]) for o in card["ops"]], [("done", 0), ("done", 4)])
        self.assertEqual([p.name for p in (self.p.local / "en-0910-heights").glob("*.png")], ["floor.png"])
        said = self.said(seq)
        self.assertIn("m31_06_00_00: no picture, as no floor can be reached on foot", said)
        self.assertIn("m31_06_00_00: 30 characters: 0 stand on a floor", said)

    def test_a_large_floor_comes_whole(self):
        many = dict(FLOORS["31050000"], times=60)         # 240 cells, and room for 100 at the first asking
        self.plan({"tables": {}, "floors": {"31050000": many}})
        with mock.patch.object(devkit_helper, "CELLS", 100):
            got = self.read_floor()
        self.assertEqual(len(got.cells), 240)
        self.assertEqual(got.cells[:5], [*map(tuple, CELLS), (99, 4, 1.0)])

    def read_floor(self) -> heights.Floor:
        """The helper and the stand-in in this process, and DataPiler's reading of what they send."""
        import io
        import reader_standin
        out = devkit_helper._Out(io.BytesIO())
        library = reader_standin.Library(json.loads(self.plan_file.read_text("utf-8")))
        out.step("library", abi=devkit_text.ABI)
        out.step("open", answer=0, version=None, archives=1, usable=1, oodle=0)
        devkit_helper._floor(library, ctypes.c_void_p(1), 31050000, out)
        out.step("done")
        out.stream.seek(0)
        return heights._floor(out.stream)

    # ---- what can go wrong

    def test_the_reader_s_answers_in_words(self):
        for op, plan, want in (
                (HEIGHTS, dict(PLAN, land={}), "the devkit does not"),
                (HEIGHTS, dict(PLAN, land={"0": 9}), "Oodle library"),
                (HEIGHTS, dict(PLAN, side=128), "are not of one size"),
                (HEIGHTS, dict(PLAN, abi=4), "take the newest of both"),
                (HEIGHTS, {"raw": ""}, "stopped before it was done"),
                (HEIGHTS, dict(PLAN, land={"0": 1}), "no ground for that sheet"),
                (FLOOR, {"tables": {}}, "the game has no map of that number")):
            self.plan(plan)
            card = self.job(op, state="failed", name="en-0911-" + format(hash(want) & 0xFFFF, "04x"))
            if want == "the devkit does not":
                want = devkit_text.words(7)
            self.assertIn(want, json.dumps(card, ensure_ascii=False))
        self.plan(PLAN)
        self.assertIn("run Extract's Characters on maps row once first", json.dumps(
            self.job(HEIGHTS, state="failed", told=False, name="en-0911-told")))

    def test_frames_that_the_helper_never_sends_are_refused(self):
        def frame(kind: bytes, data: bytes) -> bytes:
            return struct.pack("<cI", kind, len(data)) + data

        def step(name: str, **more) -> bytes:
            return frame(b"J", json.dumps(dict(more, step=name)).encode())

        begin = step("library", abi=devkit_text.ABI) + step("open", answer=0, version=None, archives=1, usable=1, oodle=0)
        counts = dict(zip([n for n, _ in devkit_helper._Cave._fields_[:-1]], [2, *FLOORS["31050000"]["counts"]]))
        told = step("floor", answer=0, took=5, memory=9, counts=counts, pieces=GOOD)
        two = frame(b"C", struct.pack("<hhfhhf", 0, 0, 1, 0, 1, 2))
        for at, body in enumerate((begin + told + two + step("done"), begin + two + told + step("done"),
                                   begin + told + step("done"), begin + told + two + two + step("done"),
                                   begin + told + told + two + step("done"), begin + told + two, begin + step("done"),
                                   begin + told + frame(b"C", bytes(15)) + step("done"),
                                   begin + step("land", answer=0) + step("done"), begin + frame(b"H", bytes(2)),
                                   begin + told + frame(b"C", struct.pack("<hhfhhf", 0, 0, 1, 0, 1, float("inf"))) +
                                   step("done"))):
            self.plan({"raw": body.hex()})
            card = self.job(FLOOR, name="en-0912-%02d" % at, state="failed" if at else "done")
            if at:
                self.assertRegex(json.dumps(card), "a form DataPiler does not know|stopped before it was done")

    def test_the_helper_s_forms_are_the_library_s(self):
        sizes = [ctypes.sizeof(t) for t in (devkit_helper._Pieces, devkit_helper._Land, devkit_helper._TileGround,
                                            devkit_helper._Cell, devkit_helper._Cave)]
        self.assertEqual(sizes, [32, 84, 12, 8, 76])
        self.assertLessEqual(devkit_helper.PART, devkit_text.FRAME_MAX)
        self.assertEqual(devkit_helper.TILES, heights.TILES ** 2)
        self.assertEqual(heights.SIDE, 64 * heights.TILES + 1)
        self.assertGreater(devkit_helper._memory(), 0)

    # ---- the job's words

    def test_what_a_job_may_ask(self):
        def check(*ops: dict):
            return jobs.check(json.dumps({"format": jobs.FORMAT, "id": "en-0913", "title": "x", "ops": list(ops)}).encode(),
                              known_ids=(), share_names={})

        def refused(*ops: dict) -> list:
            with self.assertRaises(jobs.JobRefused) as e:
                check(*ops)
            return [r.where for r in e.exception.refusals]

        job = check(HEIGHTS, dict(HEIGHTS, sheet=10, name="more"), FLOOR)
        self.assertFalse(job.uses_link)
        self.assertEqual(jobs.columns_of(job), {})
        self.assertTrue(jobs.summary(job).endswith("Writes 3 local images, none shared."), jobs.summary(job))
        self.assertEqual([x.split(",")[0] for x in jobs.preview(job)["writes"]], [
            "workspace image `ground.png`: how high the ground lies under sheet 0 of the map",
            "workspace image `more.png`: how high the ground lies under sheet 10 of the map",
            "workspace image `floor.png`: the floor of m31_05_00_00 seen from above"])
        self.assertEqual(len(jobs.details(job)["writes"]), 3)
        self.assertEqual(refused(dict(HEIGHTS, sheet=1)), ["ops[0].sheet"])
        self.assertEqual(refused(dict(HEIGHTS, sheet=False)), ["ops[0].sheet"])
        self.assertEqual(refused(HEIGHTS, HEIGHTS), ["ops[1].name"])
        for wrong in ("m60_43_39_00", "m31_*", "31050000", 31050000, "m31_05_00_00\n"):
            self.assertEqual(refused(dict(FLOOR, map=wrong)), ["ops[0].map"])


if __name__ == "__main__":
    unittest.main()
