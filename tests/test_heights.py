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
from datapiler import conversion, devkit, devkit_helper, devkit_text, heights, jobs, logbook, places, textures

SIDE = 1_312                             # pixels of each of the three pictures
GOOD, POOR = [900, 3, 2400, 2, 1, 5000, 7, 4], [1, 0, 60, 0, 0, 70, 0, 0]
# The ground: a level square of 10 m in the north-west corner, 64 pixels each way, its second tile the far view's; and one
# of 50 m that begins at the tile 1 across and 3 down, 32 pixels each way, on a map put there. The rest is filled in.
LAND = {"boxes": [[0, 0, 129, 129, 100], [65, 0, 64, 65, 100, 2], [64, 192, 65, 65, 500, 3]], "tile": [0, 0, 0, 4225],
        "pieces": [GOOD, POOR], "fill": 300,
        "tiles": {"0/0": [4225, 0, 0, 0], "1/0": [4000, 225, 0, 0], "0/1": [0, 4225, 0, 0], "2/3": [4225, 0, 0, 0]}}
# The map's own tiles at level 0: in the north-west corner, in the one beside it to the east, and 3 down from both. As on
# the game's base map, the frame's last columns hold no tile at all.
MASKS = [[0, 0, 0, 40, 1, 0], [0, 0, 1, 40, 1, 0], [0, 0, 0, 37, 1, 0], [0, 0, 1, 37, 1, 0], [0, 0, 37, 5, 0, 0]]
TILES = {"0/0/0/40/0": [10, 0, 40, 255], "0/0/1/40/0": [0, 10, 200, 255], "0/0/0/37/0": [0, 0, 90, 255],
         "0/0/1/37/0": [0, 0, 90, 255]}
PLAN = {"tables": {}, "masks": MASKS, "tiles": TILES, "side": 256, "land": {"0": LAND}}
HEIGHTS = {"op": "draw_heights", "name": "ground", "sheet": 0}
FLOOR = {"op": "draw_floor", "name": "floor", "map": "m31_05_00_00"}
CELLS = [[-1, 4, 1.0], [0, 4, 1.0], [0, 5, 1.0], [0, 7, 21.0]]
FLOORS = {"31050000": {"cells": CELLS, "counts": [30, 25, 20, 3, 1, 90, 40, 2, 5, 640, 3000, 0, 6, 2],
                       "pieces": GOOD}}


CONVERTED = ({"op": "fetch_rows", "as": "t", "param": "WorldMapLegacyConvParam", "fields": ["id", *conversion.FIELDS]},)


def rows(*given: tuple) -> list[dict]:
    """Conversion rows, each a source map, a place in it, a destination and a place in that."""
    return [dict(zip(conversion.FIELDS, (*a, *p, *b, *q))) for a, p, b, q in given]


class ConversionTest(unittest.TestCase):
    def test_a_row_straight_into_the_world_wins(self):
        there = rows(((12, 1, 0), (10, 5, 0), (12, 3, 0), (0, 0, 0)), ((12, 3, 0), (0, 0, 0), (60, 40, 41), (1, 1, 1)),
                     ((12, 1, 0), (100, 20, -8), (60, 42, 36), (-28, -300, 64)), ((12, 1, 0), (0, 0, 0), (61, 40, 40), (0, 0, 0)))
        self.assertEqual(conversion.put(there, 12_01_00_00, 60),
                         conversion.Put(12_01_00_00, 42 * 256 - 128, -320, 36 * 256 + 72, 1, 1, 0))
        self.assertEqual(conversion.put(there, 12_01_00_00, 61).steps, 1)
        self.assertEqual(conversion.put(there, 12_03_00_00, 60), conversion.Put(12_03_00_00, 10_241, 1, 10_497, 1, 1, 0))
        self.assertIsNone(conversion.put(there, 12_03_00_00, 61))            # the way through the other world is none
        self.assertIsNone(conversion.put(there, 12_01_01_00, 60))            # another map
        self.assertIsNone(conversion.put([], 12_01_00_00, 60))
        cols = [("id", "int"), *((f, "number") for f in reversed(conversion.FIELDS))]
        table = [(k, *reversed(list(r.values()))) for k, r in enumerate(there)]
        self.assertEqual(conversion.named(cols, table), there)
        holed = conversion.named(cols, [(0, None, *table[2][2:]), table[3]])     # a value that wasn't there
        self.assertIsNone(conversion.put(holed, 12_01_00_00, 60))
        self.assertIsNotNone(conversion.put(holed, 12_01_00_00, 61))

    def test_ways_over_other_maps(self):
        chain = rows(((12, 7, 0), (1, 0, 0), (12, 2, 0), (0, 0, 0)), ((12, 2, 0), (0, 0, 0), (12, 7, 0), (1, 0, 0)),
                     ((12, 2, 0), (0, 2, 0), (12, 1, 0), (0, 0, 0)), ((12, 1, 0), (0, 0, 3), (60, 0, 0), (0, 0, 0)))
        self.assertEqual(conversion.put(chain, 12_07_00_00, 60), conversion.Put(12_07_00_00, -1, -2, -3, 3, 1, 0))
        longer = rows(((12, 8, 0), (0, 0, 0), (12, 7, 0), (0, 0, 0)))
        self.assertIsNone(conversion.put(chain + longer, 12_08_00_00, 60))   # more rows than any map needs

    def test_parts_of_a_map_in_places_of_their_own(self):
        two = rows(((13, 0, 0), (0, 0, 0), (60, 50, 50), (0, 0, 0)), ((13, 0, 0), (300, 0, 400), (60, 50, 50), (0, 0, 0)))
        got = conversion.put(two, 13_00_00_00, 60)
        self.assertEqual((got.x, got.ways, got.apart), (12_800, 2, 500))
        self.assertGreater(got.apart, conversion.APART)
        self.assertIsNone(conversion.put(rows(((13, 0, 0), (0, 0, 0), (60, 50, 50), (float("nan"), 0, 0))), 13_00_00_00, 60))


class HeightsTest(tt.ReaderBase):
    def job(self, *ops: dict, name: str = "en-0910-heights", state: str = "done", told: bool = True) -> dict:
        with mock.patch.object(self.r, "_devkit_told", lambda: told):
            return self.run_job(json.dumps({"format": jobs.FORMAT, "id": name, "title": "x", "ops": list(ops)}).encode(),
                                state=state)

    def with_rows(self, *given: dict):
        """Conversion rows in the project that Smithbox has open, invented; the job reads them as it reads any table."""
        self.link.state = "on"
        return mock.patch.object(self.link, "_table", lambda param: dict(enumerate(given, 9_200_000)))

    def said(self, seq: int) -> str:
        return "\n".join(x["msg"] for x in logbook.lines_after(seq, limit=500)[0])

    def test_the_three_pictures_lie_on_one_another(self):
        self.plan(PLAN)
        _, seq = logbook.lines_after(0, limit=0)
        card = self.job(HEIGHTS)
        self.assertEqual((card["ops"][0]["done"], card["ops"][0]["of"], card["ops"][0]["unit"]), (4, 4, "tiles"))
        w, h, data = textures.png_decode((self.p.local / "en-0910-heights" / "ground.png").read_bytes())
        self.assertEqual((w, h), (3 * SIDE + 2 * heights.GAP, SIDE))

        def at(picture: int, x: int, y: int) -> tuple:
            i = (y * w + picture * (SIDE + heights.GAP) + x) * 4
            return tuple(data[i:i + 4])

        self.assertEqual(at(0, 3, 5), (10 + 24, 40, 40, 255))                # level ground leaves the map's colour
        self.assertEqual(at(0, 40, 5), (64, 10 + 40, 200, 255))              # the second tile, on the same ground
        self.assertEqual(at(0, 3, 100), (24, 32, 90, 255))                   # and where the ground was filled in
        self.assertNotEqual(at(0, 31, 100), at(0, 30, 100))                  # the step to the next tile has its shade
        for x, y in ((3, 40), (200, 5), (70, 100)):                          # outside the map: black in all three
            self.assertEqual([at(k, x, y) for k in range(3)], [(0, 0, 0, 255)] * 3)
        self.assertEqual(at(1, 3, 5), at(1, 62, 30))
        self.assertEqual(len({at(1, 3, 5), at(1, 40, 100), at(1, 3, 100)}), 3)        # a colour for each height
        self.assertEqual([at(2, *p) for p in ((3, 5), (40, 5), (3, 100), (40, 100))],
                         [(*c, 255) for c in (heights._OWN, heights._FAR, heights._FILLED, heights._MAPS)])
        said = self.said(seq)
        for want in ("the squares' own ground: 900 placement files read and 3 not, 2400 models read and 2 not, 4993 put "
                     "in their places, 7 turned ones or without a place left out, 1 parts of models not read (first reason: ",
                     "the far view's ground: 1 placement files read and 0 not, 60 models read and 0 not, 70 put",
                     "3 level squares that touch no ground round them taken away, 12,675 samples of them; 21 models "
                     "under 32 m across left out, and 9 marks at the middle of a tile",
                     "4,321 samples from the squares, 1,234 from the far view, 0 from the maps put there; of 1,681 tiles 2 "
                     "have the squares' ground alone, 1 both, 1 the far view's alone, 1,677 none, and 0 have some of the "
                     "maps'", "6,543 samples without ground filled in from what lies round them; 210 of the sea slope towards a "
                     "straight end of it", "not compared with where characters stand",
                     "at most ", "workspace image ground.png written: 3,952 by 1,312 pixels"):
            self.assertIn(want, said)
        for word in ("Invented Gäme", "Invented Reader", str(self.p.root)):
            self.assertNotIn(word, said)
        self.assertFalse(any(self.p.share.glob("*.json")))

    def test_a_map_that_fills_part_of_its_frame_lies_on_its_ground(self):
        # As on the expansion's sheet: no tile in the first columns, none in the last, and none in the rows at the top.
        # One tile, 13 across and 33 from below, so 7 down from the frame's top; its picture is map in part.
        box = [8, 4, 32, 32]                              # of the tile's 32 pixels, from its top left
        land = {"boxes": [[13 * 64, 7 * 64, 65, 65, 100]], "tile": [4225, 0, 0, 0], "pieces": [GOOD, POOR]}
        self.plan({"tables": {}, "side": 256, "land": {"10": land},
                   "masks": [[10, 0, 13, 33, 1, 0], [10, 0, 29, 12, 0, 0]],
                   "tiles": {"10/0/13/33/0": [10, 0, 40, 255]}, "outside": {"10/0/13/33": box}})
        _, seq = logbook.lines_after(0, limit=0)
        self.job(dict(HEIGHTS, sheet=10))
        w, _, data = textures.png_decode((self.p.local / "en-0910-heights" / "ground.png").read_bytes())
        map_ = {(x, y) for x in range(13 * 32 + 8, 14 * 32) for y in range(7 * 32 + 4, 8 * 32)}
        for picture in range(3):                          # the ground lies under the whole tile; the map alone is drawn
            start = picture * (SIDE + heights.GAP)
            seen = {(x, y) for y in range(SIDE) for x in range(SIDE)
                    if data[(y * w + start + x) * 4:(y * w + start + x) * 4 + 4] != b"\0\0\0\xff"}
            self.assertEqual(seen, map_)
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
        square = 60_28_64_00                             # the sheet's tile in the north-west, 128 m each way
        maps = {str(square): {"places": [[2, 1, 0, 100, 0, -120, 10.5, 0], [2, 1, 0, 100, 0, -110, 13, 20],
                                         [2, 1, 0, 100, 0, -110, 7, 20], [2, 1, 0, 100, 0, -110, 7, 300],
                                         [10, 1, 0, 100, 0, -110, 10, 20]]}}
        self.plan(dict(PLAN, maps=maps))
        _, seq = logbook.lines_after(0, limit=0)
        with mock.patch.object(places, "candidates", lambda: [square]):
            self.job({"op": "index_places", "as": "placed", "maps": "all"}, HEIGHTS)
        self.assertIn("characters on tiles whose ground is the squares' alone: 1 stand within 2 metres of the ground, 1 "
                      "above, 1 below, 0 where none was read", self.said(seq))
        self.assertIn("characters on the open world's other tiles: 0 stand within 2 metres of the ground, 0 above, 0 below, "
                      "1 where none was read", self.said(seq))
        self.assertNotIn("of the maps put there: 0", self.said(seq))

    # ---- maps put on a sheet by the game's conversion rows

    def test_caves_lie_where_the_rows_put_them(self):
        square, cave, other = 60_28_64_00, 12_01_00_00, 12_02_00_00
        maps = {str(square): {"places": [[2, 1, 0, 100, 0, -120, 10, 0]]},      # the open world's stay out of it
                str(cave): {"places": [[2, 1, 0, 100, 0, 15, -30, 0], [2, 1, 0, 100, 0, 5, -30, 0],
                                       [2, 1, 0, 100, 0, 5, -20, 0], [10, 1, 0, 100, 0, 5, -30, 0]]}}
        put = [[cave, 7_040 + 10, 40.0, 16_512 - 64], [other, 7_040 + 2_010, 45.0, 16_512 - 64]]
        land = dict(LAND, puts=put, maps=777, tiles={"0/0": [0, 0, 4225, 0]}, pieces=[[0] * 8, [0] * 8],
                    boxes=[[0, 0, 129, 129, 100, 3]])
        self.plan(dict(PLAN, maps=maps, land={"1": land}, floors={str(cave): FLOORS["31050000"]},
                       masks=[[1, *m[1:]] for m in MASKS], tiles={"1" + k[1:]: v for k, v in TILES.items()}))
        there = rows(
            ((12, 1, 0), (0, 0, 0), (60, 28, 64), (-118, 40, 64)), ((12, 2, 0), (5, 5, 0), (12, 1, 0), (2005, 10, 0)),
            ((12, 7, 0), (0, 0, 0), (60, 40, 40), (0, 0, 0)), ((12, 7, 0), (500, 0, 0), (60, 40, 40), (0, 0, 0)))
        _, seq = logbook.lines_after(0, limit=0)
        op = dict(HEIGHTS, sheet=1, rows="t", maps=["m12_01_00_00", "m12_02_00_00", "m12_07_00_00", "m12_09_00_00"])
        with mock.patch.object(places, "candidates", lambda: [square, cave]), self.with_rows(*there):
            self.job({"op": "index_places", "as": "placed", "maps": "all"}, *CONVERTED, op)
        said = self.said(seq)
        for want in ("m12_01_00_00 is put there by conversion rows in turn: 1; ways of as few rows: 1, at most 0.0 metres",
                     "m12_02_00_00 is put there by conversion rows in turn: 2; ways of as few rows: 1,",
                     "m12_07_00_00 is left out: 2 rows put it in places up to 500 metres apart",
                     "m12_09_00_00 is left out: no conversion row leads from it to that sheet",
                     "m12_01_00_00: 900 placement files read", "2 backdrops and 5 models for afar left out; the widest taken "
                     "is 640 m across, the smallest backdrop 3000 m",
                     "m12_01_00_00: 6 turned ones put in their places; 2 turned in another way left out",
                     "20 of them on the one shown and 5 under it", "4 cells of floor",
                     "m12_02_00_00 is left out: the game has no map of that number",
                     "777 from the maps put there", "and 1 have some of the maps'",
                     "characters of the maps put there: 2 stand within 2 metres of the ground, 1 above, 0 below, 0 where"):
            self.assertIn(want, said)
        for never in ("the squares' own ground", "level squares", "characters on", "7,050", "7050", "16,448", "2,010"):
            self.assertNotIn(never, said)
        w, _, data = textures.png_decode((self.p.local / "en-0910-heights" / "ground.png").read_bytes())
        self.assertEqual(tuple(data[(5 * w + 2 * (SIDE + heights.GAP) + 3) * 4:][:4]), (*heights._MAPS, 255))

    def test_a_sheet_that_no_row_leads_to(self):
        self.plan(PLAN)
        with self.with_rows(*rows(((12, 1, 0), (0, 0, 0), (61, 40, 40), (0, 0, 0)))):
            card = self.job(*CONVERTED, dict(HEIGHTS, sheet=1, rows="t", maps=["m12_01_00_00"]), state="failed")
        self.assertIn("no conversion row puts any of its maps on that sheet", json.dumps(card))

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
        whose = bytearray(s * s)
        for at in (5 * s + 7, 5 * s + 8, 6 * s + 7, 6 * s + 8):
            whose[at] = 1
        land.whose = bytes(whose)
        west, north = land.counts["west"], land.counts["north"] = 1_000, 9_000
        self.assertAlmostEqual(heights.ground(land, west + 7.25 * 4, north - 5.5 * 4), 12.5)
        self.assertIsNone(heights.ground(land, west + 8.25 * 4, north - 5.5 * 4))
        self.assertIsNone(heights.ground(land, west - 1, north - 5.5 * 4))
        self.assertIsNone(heights.ground(land, west + s * 4, north - 5.5 * 4))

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
        none = dict(FLOORS["31050000"], cells=[], counts=[30, 0, 0, 0, 0, 90, 0, 0, 5, 640, 0, 0])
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
        devkit_helper._declare(library)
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
                (HEIGHTS, dict(PLAN, abi=5), "take the newest DataPiler update"),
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
                                            devkit_helper._Cell, devkit_helper._Cave, devkit_helper._Put)]
        self.assertEqual(sizes, [32, 124, 16, 8, 92, 32])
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
        self.assertEqual(refused(dict(HEIGHTS, sheet=2)), ["ops[0].sheet"])
        self.assertEqual(refused(dict(HEIGHTS, sheet=False)), ["ops[0].sheet"])
        self.assertEqual(refused(HEIGHTS, HEIGHTS), ["ops[1].name"])
        put = dict(HEIGHTS, sheet=1, rows="t", maps=["m12_01_00_00", "m12_02_00_00"])
        job = check(*CONVERTED, put, dict(put, sheet=0, name="more", maps=["m10_00_00_00"]))
        self.assertIn("under sheet 1 of the map with 2 maps put on it, from", jobs.preview(job)["writes"][0])
        self.assertIn("under sheet 0 of the map with m10_00_00_00 put on it, from", jobs.preview(job)["writes"][1])
        for wrong, where in ((dict(HEIGHTS, sheet=1), "maps"), (dict(HEIGHTS, rows="t"), "maps"),
                             (dict(HEIGHTS, maps=["m12_01_00_00"]), "maps"), (dict(put, maps=[]), "maps"),
                             (dict(put, maps=["m60_43_39_00"]), "maps"), (dict(put, maps=["m12_*"]), "maps"),
                             (dict(put, maps=["m12_01_00_00"] * 2), "maps"), (dict(put, maps="m12_01_00_00"), "maps"),
                             (dict(put, maps=["m12_%02d_00_00" % n for n in range(65)]), "maps"),
                             (dict(put, rows="other"), "rows")):
            self.assertEqual(refused(*CONVERTED, wrong), ["ops[1]." + where], wrong)
        some = dict(CONVERTED[0], fields=[f for f in CONVERTED[0]["fields"] if f != "dstPosY"])
        self.assertEqual(refused(some, put), ["ops[1].rows"])
        for wrong in ("m60_43_39_00", "m31_*", "31050000", 31050000, "m31_05_00_00\n"):
            self.assertEqual(refused(dict(FLOOR, map=wrong)), ["ops[0].map"])


if __name__ == "__main__":
    unittest.main()
