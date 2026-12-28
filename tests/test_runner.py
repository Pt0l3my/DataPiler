"""The runner (build plan §4.8, §8.3), against a fake link of its own with invented rows: ops in order with progress;
waiting while the link is off and while the game runs, going on at link.state; Cancel between calls; a failure
writes no share file; the job log; state saved and loaded (running becomes stopped); Extract server rows before guided
rows; the map question above ten; Remove. Every number and text is invented."""

import _repo  # noqa: F401

import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from dataclasses import replace

from _packs import FakeOodle, bnd4_bytes, dcx_bytes, menu_like

from datapiler import catalogue, deleted, events, gamefiles, guard, jobs, link, logbook, logpack, paths, runner, sevenzip
from datapiler import textdb, textures
from datapiler.game import GameRunning
from datapiler.logbook import own

FIXTURES = os.path.join(_repo.ROOT, "tests", "fixtures")
PROVENANCE = {"game_version": "1.99.0.0", "regulation_sha256": "ab" * 32, "expansion": True,
              "expansion_source": "owner", "language": "engus", "smithbox_build": "9.9.9", "datapiler": "0.1.0",
              "date": "2026-11-08"}
SETS = {"character_names": (("item", 9001),), "place_names": (("item", 9002),)}
TITLE = "Roster: named characters per team"
PLANTED = ("Quillon", "Lamplighter", "Serevan", "Ashgrove", TITLE)


def fixture(*parts: str) -> bytes:
    with open(os.path.join(FIXTURES, *parts), "rb") as f:
        return f.read()


def job_bytes(ops: list, jid: str = "test-0100-runner", title: str = "Runner test") -> bytes:
    return json.dumps({"format": "datapiler-job/1", "id": jid, "title": title, "ops": ops}).encode()


class FakeLink:
    """The part of link.Link the runner uses, with invented rows; records every call."""

    def __init__(self):
        self.state = "on"
        self.calls: list[tuple] = []
        self.npc = {9000000 + i: {"nameId": (9000000, 9000001, 9000004, -1)[i % 4], "teamType": (0, 6)[i % 2],
                                  "npcType": i % 3, "hitHeight": 1.5 + i / 10, "isGhost": bool(i % 2)}
                    for i in range(20)}
        self.talk = {9000000 + i: {"msgId": 9500000 + i if i % 2 == 0 else -1} for i in range(10)}
        self.weapons = {9200000 + 100 * i: {} for i in range(12)}   # S97: invented weapon rows, by row id alone
        self.loaded = ["m99_00_00_00", "m99_00_00_01"]
        self.every_map: list[str] | None = None   # every map of the project, when a test sets it
        self.extra_placements: list[tuple[int, int]] = []   # (entity id, row) added to each map's placements
        self.map_extra: dict[str, list[tuple[int, int]]] = {}   # DP23: (entity id, row) added to one map's
        self.fail: Exception | None = None
        self.drop_at: int | None = None          # the link goes off after this many rows, once
        self.started = threading.Event()
        self.proceed: threading.Event | None = None
        self.crash_on_read: int | None = None    # S63: the Nth placements read finds Smithbox gone (UNAVAILABLE)
        self.reads = 0
        self.capped = None

    def _check(self):
        if self.state == "off":
            raise link.LinkOff("the server link is off")
        if self.state == "blocked":
            raise link.LinkBlocked("the game is running")

    def _table(self, param):
        if param == "WorldMapPlaceNameParam":   # invented coordinates (S69)
            return {9100000 + i: {"disableParam_NT": 0, "worldMapPieceId": i, "textId": -1, "areaNo": 60,
                                  "gridXNo": 40 + i, "gridZNo": 36, "posX": 1.5 * i, "posY": 0.0, "posZ": -2.0}
                    for i in range(4)}
        if param == "KeyAssignParam":           # invented key slots (S99)
            return {9300000 + i: {"padSlot": i, "keySlot": 30 + i, "mouseSlot": -1} for i in range(5)}
        return {"NpcParam": self.npc, "TalkParam": self.talk,
                "EquipParamWeapon": self.weapons}.get(param, {9000000: {}, 9000001: {}})

    def list_param_rows(self, param):
        self._check()
        self.calls.append(("ListParamRows", param))
        return sorted(self._table(param))

    def field_types(self, param):
        self._check()
        self.calls.append(("FieldTypes", param))
        if param == "KeyAssignParam":           # S99: invented fields and types
            return {"padSlot": "s32", "keySlot": "s32", "mouseSlot": "s32"}
        if param != "NpcParam":
            return {}
        return {"nameId": "s32", "teamType": "u8", "npcType": "u8", "hitHeight": "f32", "isGhost": "b32",
                "epithet": "fixstrW", "oddField": "s128"}

    def get_param_rows(self, param, row_ids, fields, *, cancel=None, progress=None):
        out = []
        for k, rid in enumerate(row_ids):
            if cancel is not None and cancel.is_set():
                raise link.LinkCancelled("cancelled")
            self._check()
            if self.fail is not None:
                raise self.fail
            if self.drop_at is not None and k == self.drop_at:
                self.drop_at = None
                self.state = "off"
                raise link.LinkOff("the server link is off")
            self.calls.append(("GetParamRows", param, rid))
            row = self._table(param).get(rid)
            if row is not None:
                out.append(dict({"id": rid}, **{f: row[f] for f in fields if f != "id"}))
            if progress is not None:
                progress(k + 1, len(row_ids))
            if self.proceed is not None and k == 0:
                self.started.set()
                self.proceed.wait(5)
        return out

    def loaded_maps(self):
        self._check()
        self.calls.append(("SearchObjects",))
        return list(self.loaded)

    def map_ids(self):
        return self.every_map

    def all_maps(self):
        self._check()
        if self.every_map is not None:
            return list(self.every_map)
        return sorted(set(self.loaded) | {"m99_00_00_%02d" % i for i in range(15)})

    def is_loaded(self, map_id):
        self._check()
        return map_id in self.loaded

    def open_maps(self, map_ids, *, cancel=None, progress=None, timeout=None, first_timeout=None, on_loaded=None,
                  session_cap=None):
        self._check()
        self.calls.append(("OpenResource", tuple(map_ids)))
        self.capped = None
        for k, m in enumerate(map_ids):
            if m not in self.loaded:
                if session_cap is not None and len(self.loaded) >= session_cap:
                    self.capped = (len(self.loaded), len(map_ids) - k)
                    return k
                self.loaded.append(m)
                if on_loaded is not None:
                    on_loaded(m)
            if progress is not None:
                progress(k + 1, len(map_ids))
        return len(map_ids)

    def placements(self, map_id):
        self._check()
        self.reads += 1
        if self.crash_on_read is not None and self.reads >= self.crash_on_read:
            self.loaded = []                              # Smithbox is gone, and its loaded maps with it
            raise link.LinkCallError("BatchGetObjects", "UNAVAILABLE")
        if map_id not in self.loaded:
            raise link.LinkError("the map %s is not loaded in Smithbox" % map_id)
        self.calls.append(("BatchGetObjects", map_id))
        return [link.Placement(map=link.map_key(map_id), entity_id=9001000 + i, npc_param_id=9000000 + i,
                               talk_id=9000000 + i, model=9990 + i % 3) for i in range(3)] + \
            [link.Placement(map=link.map_key(map_id), entity_id=e, npc_param_id=r, talk_id=-1, model=9999)
             for e, r in self.extra_placements + self.map_extra.get(map_id, [])]


def wait_for(pred, timeout: float = 6.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


class RunnerBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = paths.resolve(Path(self.tmp.name), "workspace", "share")
        paths.ensure(self.p)
        self.sets = mock.patch.dict(textdb.TEXT_SETS, SETS)
        self.sets.start()
        self.db = textdb.TextDB(self.p.textdb)
        with open(os.path.join(FIXTURES, "text-exports", "item-invented.json"), encoding="utf-8") as f:
            self.db.import_export(json.load(f), container="item", language="engus", sha256="0" * 64)
        self.guard = guard.Guard(self.db, lambda: ["velkorquist"])
        self.link = FakeLink()
        self.game_running = False
        self.provenance = lambda: dict(PROVENANCE)
        self.runners = []
        self.r = self.new_runner()
        self.events = []
        self.unsub = events.subscribe("", lambda t, d: self.events.append((t, d)))

    def new_runner(self) -> runner.Runner:
        r = runner.Runner(lambda: self.p, self.link, self.db, self.guard, lambda: self.provenance(),
                          lambda: GameRunning(self.game_running, None), lambda: "engus")
        self.runners.append(r)
        return r

    def tearDown(self):
        self.unsub()
        if self.link.proceed is not None:
            self.link.proceed.set()
        for r in self.runners:
            r.stop(cancel=True, timeout=3)
        self.guard.close()
        self.db.close()
        self.sets.stop()
        self.tmp.cleanup()

    def card(self, jid: str, r: runner.Runner | None = None) -> dict:
        return next(c for c in (r or self.r).cards() if c["id"] == jid)

    def put_tile(self) -> None:
        d = self.p.root / "exports"
        d.mkdir(parents=True, exist_ok=True)
        (d / "MENU_MapTile_M00_L4_00_00_00000000.png").write_bytes(textures.png_encode(2, 2, bytes([9, 9, 9, 255]) * 4))

    def put_game_file(self, data: bytes | None = None, name: str = "99_invented.testbnd.dcx",
                      where: str = "unpacks/menu") -> Path:
        """S81: an invented binder as if Smithbox had unpacked it into DataPiler's folder; its inner names carry a
        planted word, which must never reach a log line, an event or a table."""
        d = self.p.root / where
        d.mkdir(parents=True, exist_ok=True)
        if data is None:
            data = dcx_bytes(bnd4_bytes([(0, "\\XX\\data\\INTERROOT_win64\\menu\\Serevan_a.test", b"a" * 9, False),
                                         (1, "\\XX\\data\\INTERROOT_win64\\menu\\Serevan_b.test", b"b" * 7, False)]))
        (d / name).write_bytes(data)
        return d / name

    def run_job(self, raw: bytes, *, state: str = "done") -> dict:
        card, again = self.r.add("job.json", raw)
        self.assertFalse(again)
        self.assertEqual(self.r.act(card["id"], "start"), {"ok": True})
        self.assertTrue(wait_for(lambda: self.card(card["id"])["state"] == state), self.card(card["id"]))
        return self.card(card["id"])

    def share_files(self) -> list[str]:
        return sorted(os.listdir(self.p.share))

    def link_on(self):
        self.link.state = "on"
        events.emit("link.state", state=own("on"), why=None)


class JobRunTest(RunnerBase):
    def test_ops_in_order_with_progress(self):
        raw = fixture("job-files", "good-example.json")
        card = self.run_job(raw)
        self.assertEqual((self.p.jobs / "en-0007-roster-counts" / "job.json").read_bytes(), raw)
        self.assertEqual([o["state"] for o in card["ops"]], ["done"] * 5)
        self.assertEqual([o["op"] for o in card["ops"]], ["fetch_rows", "fetch_rows", "join_names", "count",
                                                          "write_share"])
        ops = [(d["n"], d["state"]) for t, d in self.events if t == "job.op"]
        self.assertEqual([n for n, s in ops if s == "done"], [0, 1, 2, 3, 4])
        progress = [(d["done"], d["of"]) for t, d in self.events if t == "job.op" and d["n"] == 0
                    and d["state"] == "running" and d["of"]]
        self.assertIn((1, 20), progress)
        self.assertIn((20, 20), progress)
        # the calls in the job's order
        kinds = [c[:2] for c in self.link.calls]
        self.assertEqual(kinds[0], ("ListParamRows", "NpcParam"))
        self.assertEqual(kinds.index(("ListParamRows", "TalkParam")), 21)
        self.assertEqual(len(kinds), 32)
        # the result
        share = card["result"]["share"]
        self.assertEqual(share["name"], "roster-counts.json")
        self.assertEqual(self.share_files(), ["roster-counts.json"])
        data = (self.p.share / "roster-counts.json").read_bytes()
        self.assertEqual(share["size"], len(data))
        doc = json.loads(data)
        self.assertEqual(doc["tables"], [{"name": "per_team", "columns": [{"name": "teamType", "type": "int"},
                                                                         {"name": "count", "type": "int"}],
                                          "rows": [[0, 10], [6, 5]]}])
        self.assertEqual(doc["job"]["sha256"], card["sha256"])
        # the provenance: Status's block, and the names' wrapper leads verified at join_names (3 of 3 numbers)
        self.assertEqual(doc["provenance"], dict(PROVENANCE, names={"character_names": {
            "wrappers": [9001], "verified": True, "resolved": 1.0}}))
        self.assertTrue(all(r.ok for r in self.guard.check(data, declared={"per_team": ["teamType", "count"]},
                                                           coverage={"per_team": None})))
        # the row counts kept for Outputs' check 6: a count by teamType, measured by its groups against NpcParam
        self.assertEqual(guard.counts_for(self.p.share_counts, "roster-counts.json", share["sha256"]),
                         {"per_team": (None, 20, "NpcParam")})
        self.assertEqual(card["result"]["failed"], None)
        self.assertEqual(self.r.made_by()["roster-counts.json"], "en-0007-roster-counts")

    def test_dp21_a_map_tables_rows_whole_with_its_label(self):
        ops = [{"op": "fetch_rows", "as": "place", "param": "WorldMapPlaceNameParam",
                "fields": ["id", "areaNo", "gridXNo", "gridZNo", "posX", "posY", "posZ", "worldMapPieceId"]},
               {"op": "write_share", "name": "map-coords", "tables": ["place"],
                "columns": {"place": ["id", "areaNo", "gridXNo", "gridZNo", "posX", "posY", "posZ", "worldMapPieceId"]},
                "notes": ["map_coords", "vanilla_rows"]}]
        raw = json.dumps({"format": "datapiler-job/1", "id": "test-0069-coords", "title": "Coords (invented)",
                          "ops": ops}).encode()
        card = self.run_job(raw)
        doc = json.loads((self.p.share / "map-coords.json").read_text(encoding="utf-8"))
        self.assertEqual(len(doc["tables"][0]["rows"]), 4)
        self.assertEqual(doc["tables"][0]["rows"][1], [9100001, 60, 41, 36, 1.5, 0.0, -2.0, 1])
        self.assertEqual(doc["notes"], ["map_coords", "vanilla_rows"])
        self.assertEqual(card["state"], "done")

    def test_dp37_the_key_tables_rows_whole_with_their_label(self):
        ops = [{"op": "check_fields", "as": "kc", "param": "KeyAssignParam",
                "fields": ["padSlot", "keySlot", "noSuch"]},
               {"op": "fetch_rows", "as": "keys", "param": "KeyAssignParam", "fields": ["id", "padSlot", "keySlot"]},
               {"op": "write_share", "name": "key-layout", "tables": ["kc", "keys"],
                "columns": {"kc": ["field", "present", "type"], "keys": ["id", "padSlot", "keySlot"]},
                "notes": ["key_layout", "vanilla_rows"]}]
        raw = json.dumps({"format": "datapiler-job/1", "id": "test-0099-keys", "title": "Keys (invented)",
                          "ops": ops}).encode()
        card = self.run_job(raw)
        self.assertEqual(card["state"], "done")
        data = (self.p.share / "key-layout.json").read_bytes()
        doc = json.loads(data)
        self.assertEqual(doc["notes"], ["key_layout", "vanilla_rows"])
        self.assertEqual(doc["tables"][0]["rows"], [[0, True, 5], [1, True, 5], [2, False, 0]])
        keys = doc["tables"][1]
        self.assertEqual([c["type"] for c in keys["columns"]], ["int", "int", "int"])
        self.assertEqual(keys["rows"], [[9300000 + i, i, 30 + i] for i in range(5)])   # every row, whole
        # neither table is measured by check 6 (the check's table holds no row; the key rows by DP37's label)
        self.assertEqual(guard.counts_for(self.p.share_counts, "key-layout.json", card["result"]["share"]["sha256"]),
                         {"kc": None, "keys": None})
        self.assertTrue(all(r.ok for r in self.guard.check(data, declared={"kc": ["field", "present", "type"],
                                                                           "keys": ["id", "padSlot", "keySlot"]},
                                                           coverage={"kc": None, "keys": None})))

    def test_dp24_a_field_checked_in_the_same_job_is_read_with_the_servers_type(self):
        ops = [{"op": "check_fields", "as": "fc", "param": "NpcParam", "fields": ["hitHeight", "isGhost"]},
               {"op": "fetch_rows", "as": "npc", "param": "NpcParam", "fields": ["id", "hitHeight", "isGhost"],
                "ids": [9000000, 9000001]},
               {"op": "filter", "as": "picked", "rows": "npc", "ids": [9000000, 9000001]},
               {"op": "write_share", "name": "checked-read", "tables": ["picked"],
                "columns": {"picked": ["id", "hitHeight", "isGhost"]}}]
        raw = json.dumps({"format": "datapiler-job/1", "id": "test-0072-checked", "title": "Checked (invented)",
                          "ops": ops}).encode()
        self.run_job(raw)
        doc = json.loads((self.p.share / "checked-read.json").read_text(encoding="utf-8"))
        self.assertEqual([c["type"] for c in doc["tables"][0]["columns"]], ["int", "number", "bool"])
        self.assertEqual(doc["tables"][0]["rows"], [[9000000, 1.5, False], [9000001, 1.6, True]])

    def test_s141_a_project_that_isnt_loaded_stops_the_job_and_says_so(self):
        # No rows and no error (en-0121): nothing may be told from that.
        self.link.npc, self.link.talk = {}, {}
        reads = {
            "whole": [{"op": "fetch_rows", "as": "t", "param": "TalkParam", "fields": ["msgId"]}],
            "always-full": [{"op": "fetch_rows", "as": "t", "param": "NpcParam", "fields": ["nameId"]}],
            "span": [{"op": "fetch_rows", "as": "t", "param": "TalkParam", "fields": ["msgId"],
                      "ids": {"from": 9000000, "to": 9000005}}],
            "ids": [{"op": "fetch_rows", "as": "t", "param": "TalkParam", "fields": ["msgId"], "ids": [9000000]}],
            "fields": [{"op": "check_fields", "as": "t", "param": "NpcParam", "fields": ["nameId"]}],
        }
        self.link.field_types = lambda param: {}
        for name, ops in reads.items():
            with self.subTest(name):
                card = self.run_job(json.dumps({"format": "datapiler-job/1", "id": "test-0141-" + name, "title": "Invented",
                                                "ops": ops + [{"op": "write_local", "name": "t", "tables": ["t"]}]}).encode(),
                                    state="failed")
                failed = card["result"]["failed"]
                self.assertEqual(failed["op"], 0)
                asked = "NpcParam" if ops[0]["param"] == "NpcParam" else "TalkParam, NpcParam"
                self.assertIn("lists no rows yet (asked for: %s)" % asked, failed["why"])
                self.assertIn("Open your project in Smithbox", failed["why"])

    def test_s141_a_param_without_rows_is_read_as_one_while_others_have_some(self):
        self.link.talk = {}
        for name, ids in (("whole", {}), ("ids", {"ids": [9000000]})):
            with self.subTest(name):
                card = self.run_job(json.dumps({
                    "format": "datapiler-job/1", "id": "test-0141-" + name, "title": "Invented",
                    "ops": [{"op": "fetch_rows", "as": "t", "param": "TalkParam", "fields": ["msgId"], **ids},
                            {"op": "write_local", "name": "t", "tables": ["t"]}]}).encode())
                self.assertEqual(card["ops"][0]["state"], "done")
                self.assertIn(("ListParamRows", "NpcParam"), self.link.calls)

    def test_s141_ids_without_a_row_are_no_unloaded_project(self):
        card = self.run_job(job_bytes([
            {"op": "fetch_rows", "as": "t", "param": "TalkParam", "fields": ["msgId"], "ids": [8999999]},
            {"op": "write_local", "name": "t", "tables": ["t"]}]))
        self.assertEqual(card["ops"][0]["state"], "done")

    def test_dp24_a_field_the_check_did_not_find_stops_the_job(self):
        ops = [{"op": "check_fields", "as": "fc", "param": "NpcParam", "fields": ["noSuchField"]},
               {"op": "fetch_rows", "as": "npc", "param": "NpcParam", "fields": ["id", "noSuchField"]}]
        raw = json.dumps({"format": "datapiler-job/1", "id": "test-0072-absent", "title": "Absent (invented)",
                          "ops": ops}).encode()
        card = self.run_job(raw, state="failed")
        self.assertEqual(card["result"]["failed"]["op"], 1)
        self.assertIn("not in the server's answer", card["result"]["failed"]["why"])
        self.assertFalse(any(c[0] == "GetParamRows" for c in self.link.calls))

    def test_s74_the_owners_order_of_the_cards_is_kept(self):
        def raw(jid):
            return json.dumps({"format": "datapiler-job/1", "id": jid, "title": "Order (invented)",
                               "ops": [{"op": "read_map_tiles", "as": "t_x"}]}).encode()
        for jid in ("test-0074-a", "test-0074-b", "test-0074-c"):
            self.r.add(jid + ".json", raw(jid))
        self.assertEqual({c["id"]: c["pos"] for c in self.r.cards()},
                         {"test-0074-a": None, "test-0074-b": None, "test-0074-c": None})
        self.assertEqual(self.r.set_order(["test-0074-c", "test-0074-a"]), {"ok": True})
        pos = {c["id"]: c["pos"] for c in self.r.cards()}
        self.assertEqual(pos["test-0074-c"], 0)
        self.assertEqual(pos["test-0074-a"], 1)
        self.assertEqual(pos["test-0074-b"], 2)              # left out: after the ones named
        again = self.new_runner()
        again.load_folder()
        self.assertEqual({c["id"]: c["pos"] for c in again.cards()}, pos)
        for bad in (["test-0074-a", "test-0074-a"], ["test-0000-none"], "test-0074-a"):
            with self.assertRaises(ValueError):
                self.r.set_order(bad)
        self.r.add("test-0074-d.json", raw("test-0074-d"))
        self.assertIsNone(self.card("test-0074-d")["pos"])   # newer than the order: shown first, newest first

    def test_s73_map_tiles_anywhere_in_the_folder_go_to_a_share_file(self):
        import struct as _st
        d = self.p.root / "exports" / "71_maptile"
        d.mkdir(parents=True, exist_ok=True)
        head = b"\x89PNG\r\n\x1a\n" + _st.pack(">I", 13) + b"IHDR" + _st.pack(">II", 256, 256)
        for x in range(3):
            (d / ("MENU_MapTile_M00_L0_%02d_00_00000000.png" % x)).write_bytes(head)
        ops = [{"op": "read_map_tiles", "as": "t_tiles"},
               {"op": "count", "as": "t_levels", "rows": "t_tiles", "by": ["sheet", "level"]},
               {"op": "write_share", "name": "map-tiles", "tables": ["t_tiles", "t_levels"],
                "columns": {"t_tiles": [c for c, _ in textures.COLUMNS], "t_levels": ["sheet", "level", "count"]}}]
        raw = json.dumps({"format": "datapiler-job/1", "id": "test-0073-tiles", "title": "Tiles (invented)",
                          "ops": ops}).encode()
        self.run_job(raw)
        doc = json.loads((self.p.share / "map-tiles.json").read_text(encoding="utf-8"))
        self.assertEqual(doc["tables"][0]["rows"], [[0, 0, x, 0, 0, 256, 256, 1] for x in range(3)])
        self.assertEqual(doc["tables"][1]["rows"], [[0, 0, 3]])
        self.assertNotIn("exports", json.dumps(doc))

    def test_s78_a_tile_check_goes_to_a_share_file_and_a_labelled_overview_is_written(self):
        d = self.p.root / "exports" / "71_maptile"
        d.mkdir(parents=True, exist_ok=True)
        for x in range(2):
            for code in (0, 1):
                px = bytes([20 + 40 * x + code, 9, 9, 255]) * (64 * 64)
                (d / ("MENU_MapTile_M00_L2_%02d_00_%08X.png" % (x, code))).write_bytes(textures.png_encode(64, 64, px))
        (d / "MENU_MapTile_M00_L3_00_00_00000000.png").write_bytes(
            textures.png_encode(64, 64, bytes([30, 9, 9, 255]) * (64 * 64)))
        cols = [c for c, _ in textures.TILE_CHECK_COLUMNS]
        ops = [{"op": "check_map_tiles", "as": "t_check", "sheet": 0, "level": 2},
               {"op": "write_share", "name": "map-tile-check", "tables": ["t_check"], "columns": {"t_check": cols}},
               {"op": "make_map_overview", "name": "tiles-l2", "sheet": 0, "level": 2, "labels": True}]
        raw = json.dumps({"format": "datapiler-job/1", "id": "test-0078-check", "title": "Tile check (invented)",
                          "ops": ops}).encode()
        card = self.run_job(raw)
        self.assertEqual(card["ops"][0]["done"], 4)
        doc = json.loads((self.p.share / "map-tile-check.json").read_text(encoding="utf-8"))
        rows = doc["tables"][0]["rows"]
        self.assertEqual([r[:5] for r in rows], [[0, 0, 0, 1, 1], [0, 0, 1, 1, 1], [1, 0, 0, 1, 1], [1, 0, 1, 1, 1]])
        self.assertEqual({r[7] for r in rows}, {3})             # measured against level 3 (flat tiles: no score)
        self.assertNotIn("exports", json.dumps(doc))
        self.assertTrue(paths.local_image(self.p, "test-0078-check", "tiles-l2").is_file())

    def test_check_fields_gives_numbers_only_and_may_be_shared(self):
        raw = json.dumps({"format": "datapiler-job/1", "id": "test-0067-check", "title": "Fields (invented)", "ops": [
            {"op": "check_fields", "as": "fc", "param": "NpcParam",
             "fields": ["nameId", "hitHeight", "isGhost", "epithet", "oddField", "noSuch"]},
            {"op": "write_share", "name": "fields-check", "tables": ["fc"],
             "columns": {"fc": ["field", "present", "type"]}}]}).encode()
        card = self.run_job(raw)
        self.assertEqual(card["ops"][0]["done"], 5)
        self.assertEqual(card["ops"][0]["of"], 6)
        doc = json.loads((self.p.share / "fields-check.json").read_text(encoding="utf-8"))
        self.assertEqual(doc["tables"][0]["rows"], [[0, True, 5], [1, True, 7], [2, True, 10], [3, True, 12],
                                                    [4, True, 99], [5, False, 0]])
        self.assertNotIn("nameId", json.dumps(doc["tables"]))
        self.assertIn(("FieldTypes", "NpcParam"), self.link.calls)

    def test_every_op_and_the_local_file(self):
        self.put_tile()                                       # S75: make_map_overview needs one
        self.put_game_file()                                  # S81: unpack_game_file needs one
        card = self.run_job(fixture("job-files", "good-every-op.json"))
        self.assertEqual(card["result"]["local"], ["unpacked/99_invented.testbnd.dcx/ (2 files)", "npc-named.json",
                                                   "every-op-overview.png"])
        out = paths.local_folder(self.p, "test-0001-every-op", "unpacked") / "99_invented.testbnd.dcx" / "menu"
        self.assertEqual(sorted(os.listdir(out)), ["Serevan_a.test", "Serevan_b.test"])
        img = self.p.local / "test-0001-every-op" / "every-op-overview.png"
        self.assertEqual(textures.png_decode(img.read_bytes())[:2], (2, 2))     # S75: one 2-pixel tile
        self.assertFalse(any(n.endswith(".png") for n in os.listdir(self.p.share)))
        local = self.p.local / "test-0001-every-op" / "npc-named.json"
        doc = json.loads(local.read_text(encoding="utf-8"))
        self.assertEqual(doc["format"], "datapiler-local/1")
        named = doc["tables"][0]
        self.assertEqual([c["name"] for c in named["columns"]], ["id", "nameId", "name"])
        self.assertIn([9000000, 9000000, "Quillon Marrowgate"], named["rows"])
        self.assertIn([9000003, -1, None], named["rows"])
        self.assertEqual(doc["tables"][1]["rows"], [[9990], [9991], [9992]])
        share = json.loads((self.p.share / "every-op-counts.json").read_bytes())
        self.assertNotIn(b"Quillon", (self.p.share / "every-op-counts.json").read_bytes())
        per_team = share["tables"][0]["rows"]
        # teamType >= 6, named, npcType in 1..3, nameId > -1: odd rows with i % 4 == 1 and npcType i % 3 in (1, 2)
        expect = sum(1 for i in range(20) if i % 2 == 1 and i % 4 == 1 and i % 3 in (1, 2))
        self.assertEqual(per_team, [[6, True, expect]])
        self.assertEqual(share["tables"][1]["rows"], [[6]])
        self.assertIn(("OpenResource", ("m99_00_00_00", "m99_00_00_01")), self.link.calls)
        self.assertEqual(self.r.made_by()["local/test-0001-every-op/npc-named.json"], "test-0001-every-op")
        talk = [c for c in self.link.calls if c[:2] == ("GetParamRows", "TalkParam")]
        self.assertEqual(len(talk), 3)
        # Its rows are named by id, but the job writes a share file: check 6 measures against all of TalkParam's rows
        self.assertIn(("ListParamRows", "TalkParam"), self.link.calls)

    def test_the_job_log(self):
        logs = Path(self.tmp.name) / "logs"
        logbook.setup(logs, max_bytes=1 << 20, keep=1, console=False)
        try:
            self.run_job(fixture("job-files", "good-example.json"))
            text = (logs / "jobs" / "en-0007-roster-counts.log").read_text(encoding="utf-8")
            self.assertIn("started: 5 operations", text)
            self.assertIn("op 0 fetch_rows: 20 rows", text)
            self.assertIn("done in", text)
            main = (logs / "datapiler.log").read_text(encoding="utf-8")
            for s in PLANTED:
                self.assertNotIn(s, text)
                self.assertNotIn(s, main)
        finally:
            logbook.shutdown()

    def test_nothing_planted_reaches_the_ring_or_an_event(self):
        self.put_tile()                                       # S75: make_map_overview needs one
        self.put_game_file()                                  # S81: its inner names carry a planted word
        _, seq = logbook.lines_after(0, limit=0)
        self.run_job(fixture("job-files", "good-every-op.json"))
        lines, _ = logbook.lines_after(seq)
        self.assertTrue(lines)
        for x in lines:
            for s in PLANTED:
                self.assertNotIn(s, x["msg"])
        for t, d in self.events:
            for v in d.values():
                self.assertTrue(v is None or isinstance(v, (bool, int, float, logbook.Own)), (t, d))


class PackTest(RunnerBase):
    """S87 (DP30): a finished job's share file and workspace folder packed into 7z to upload, in a thread of its own;
    invented files only."""

    COLS = [c for c, _ in gamefiles.UNPACK_COLUMNS]
    JID = "test-0087-pack"

    def done_job(self) -> dict:
        self.put_game_file(menu_like(("Serevan_m00.testmsk", "Serevan_m01.testmsk")), "99_invented.testmskbnd.dcx")
        ops = [{"op": "unpack_game_file", "file": "99_invented.testmskbnd.dcx", "as": "masks"},
               {"op": "write_share", "name": "masks", "tables": ["masks"], "columns": {"masks": self.COLS}}]
        raw = json.dumps({"format": "datapiler-job/1", "id": self.JID, "title": "Pack (invented)", "ops": ops}).encode()
        with mock.patch.object(gamefiles, "load_oodle", return_value=FakeOodle()):
            return self.run_job(raw)

    def packed(self) -> dict:
        self.assertTrue(wait_for(lambda: self.card(self.JID)["packing"] is None and self.card(self.JID)["packed"]),
                        self.card(self.JID))
        return self.card(self.JID)["packed"]

    def test_s87_the_share_file_and_the_workspace_folder_go_into_one_archive(self):
        self.done_job()
        self.assertEqual(self.r.pack(self.JID, share_ok=lambda f: True), {"ok": True})
        done = self.packed()
        self.assertNotIn("error", done)
        self.assertEqual([x["name"] for x in done["parts"]], [self.JID + ".7z"])
        part = self.p.packed / (self.JID + ".7z")
        self.assertEqual(done["parts"][0]["size"], part.stat().st_size)
        got = {}
        listed = sevenzip.check([part], sink=lambda n, b: got.setdefault(n, bytearray()).extend(b))
        names = sorted(n for n, _ in listed)
        self.assertIn(self.JID + "/masks.json", names)
        inner = self.JID + "/unpacked/99_invented.testmskbnd.dcx/menu/Invented/mask/Serevan_m01.testmsk"
        self.assertIn(inner, names)
        self.assertEqual(bytes(got[inner]), bytes([1]) * 41)
        self.assertEqual(bytes(got[self.JID + "/masks.json"]), (self.p.share / "masks.json").read_bytes())
        self.assertEqual(done["files"], len(names))
        for n in names:                                    # relative names only: nothing of the PC's folders
            self.assertTrue(n.startswith(self.JID + "/"), n)
            self.assertNotIn(str(self.p.root), n)

    def test_s109_the_job_s_own_log_goes_with_it_as_it_may_be_copied(self):
        self.done_job()
        path = self.p.job_logs / (self.JID + ".log")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("2026-01-02 03:04:05.005  INFO   job      op 0 unpack_game_file: 2 files\n"
                        "2026-01-02 03:04:05.006  INFO   job      Invented Name of the game\n", encoding="utf-8")
        self.r.pack(self.JID, share_ok=lambda f: True, log=lambda: logpack.job_log(
            self.p, self.JID, lambda line: logpack.GAME if "Invented Name" in line else None))
        done = self.packed()
        got = {}
        listed = sevenzip.check([self.p.packed / (self.JID + ".7z")],
                                sink=lambda n, b: got.setdefault(n, bytearray()).extend(b))
        said = got["%s/%s.log" % (self.JID, self.JID)].decode("utf-8")
        self.assertIn("unpack_game_file", said)
        self.assertNotIn("Invented Name", said)
        self.assertTrue(said.endswith("2026-01-02 03:04:05.006  INFO   job      " + logpack.WHY[logpack.GAME] + "\n"))
        self.assertEqual((done["files"], done["bytes"]), (len(listed), sum(n for _, n in listed)))
        self.assertEqual([x for x in self.p.workspace.iterdir() if x.name.startswith(".pack-")], [])
        self.assertEqual(logpack.job_log(self.p, "no-such-job", lambda line: None), "")
        self.assertEqual(logpack.job_log(self.p, "../datapiler", lambda line: None), "")

    def test_s87_a_share_file_failing_the_guard_now_stops_the_pack(self):
        self.done_job()
        r = self.r.pack(self.JID, share_ok=lambda f: False)
        self.assertFalse(r["ok"])
        self.assertIn("does not pass the guard now", r["error"])
        self.assertFalse(self.p.packed.exists() and any(self.p.packed.iterdir()))
        self.assertIsNone(self.card(self.JID)["packing"])

    def test_s87_only_a_finished_job_is_packed(self):
        raw = json.dumps({"format": "datapiler-job/1", "id": "test-0087-new", "title": "Not run (invented)",
                          "ops": [{"op": "unpack_game_file", "file": "99_invented.testbnd.dcx"}]}).encode()
        card, _ = self.r.add("job.json", raw)
        r = self.r.pack(card["id"], share_ok=lambda f: True)
        self.assertEqual(r, {"ok": False, "error": "Only a finished job can be packed."})
        with self.assertRaises(ValueError):
            self.r.pack("no-such-job", share_ok=lambda f: True)

    def test_s87_a_job_with_no_files_left_has_nothing_to_pack(self):
        self.done_job()
        (self.p.share / "masks.json").unlink()
        import shutil
        shutil.rmtree(self.p.local / self.JID)
        r = self.r.pack(self.JID, share_ok=lambda f: True)
        self.assertEqual(r, {"ok": False, "error": "This job made no files to pack."})

    def test_s87_no_run_or_removal_while_packing(self):
        self.done_job()
        with self.r._cv:
            self.r._cards[self.JID].packing = {"done": 0, "of": 1}
        for what in ("start", "resume", "update", "remove"):
            r = self.r.act(self.JID, what)
            self.assertFalse(r["ok"], what)
            self.assertIn("being packed", r["error"])
        self.assertEqual(self.r.pack(self.JID, share_ok=lambda f: True), {"ok": True})     # already under way
        with self.r._cv:
            self.r._cards[self.JID].packing = None

    def test_s87_packing_again_replaces_the_earlier_pack(self):
        self.done_job()
        self.r.pack(self.JID, share_ok=lambda f: True)
        first = self.packed()
        stale = self.p.packed / (self.JID + ".7z.002")
        stale.write_bytes(b"left from an older, larger pack")
        with self.r._cv:
            self.r._cards[self.JID].packed = None
        self.r.pack(self.JID, share_ok=lambda f: True)
        again = self.packed()
        self.assertEqual([x["name"] for x in again["parts"]], [x["name"] for x in first["parts"]])
        self.assertFalse(stale.exists())

    def test_s106_the_page_gets_each_part_as_it_was_made(self):
        self.done_job()
        with self.assertRaises(LookupError):
            self.r.packed_part(self.JID, 0)                                 # not packed yet
        real = sevenzip.write
        with mock.patch.object(sevenzip, "MIN_PART", 64), mock.patch.object(
                sevenzip, "write", lambda *a, **k: real(*a, part_size=200, **k)):
            self.r.pack(self.JID, share_ok=lambda f: True)
            parts = self.packed()["parts"]
        self.assertGreater(len(parts), 1)
        for i, x in enumerate(parts):
            self.assertEqual(self.r.packed_part(self.JID, i), (self.p.packed / x["name"]).read_bytes())
        for job, part in ((self.JID, len(parts)), (self.JID, -1), ("no-such-job", 0)):
            with self.assertRaises(LookupError):
                self.r.packed_part(job, part)
        with self.r._cv:
            self.r._cards[self.JID].packing = {"done": 0, "of": 1}
        with self.assertRaises(LookupError):                                # another pack is under way
            self.r.packed_part(self.JID, 0)
        with self.r._cv:
            self.r._cards[self.JID].packing = None
        f = self.p.packed / parts[0]["name"]
        for data in (b"short", f.read_bytes() + b"more"):
            f.write_bytes(data)
            with self.assertRaises(LookupError):
                self.r.packed_part(self.JID, 0)
        f.unlink()
        with self.assertRaises(LookupError):
            self.r.packed_part(self.JID, 0)

    def test_s87_the_log_names_no_file(self):
        self.done_job()
        _, seq = logbook.lines_after(0, limit=0)
        self.r.pack(self.JID, share_ok=lambda f: True)
        self.packed()
        lines, _ = logbook.lines_after(seq)
        self.assertTrue(any("packed into 1 7z part(s)" in x["msg"] for x in lines), lines)
        for x in lines:
            for word in ("Serevan", "masks.json", str(self.p.root)):
                self.assertNotIn(word, x["msg"])


class DoneNowTest(RunnerBase):
    """S92: the page leaves a job finished since DataPiler started unfolded; one finished in an earlier run folds."""

    def test_s92_a_job_finished_in_this_run_is_done_now_and_not_after_a_restart(self):
        self.put_game_file()
        raw = json.dumps({"format": "datapiler-job/1", "id": "test-0092-now", "title": "Done now (invented)",
                          "ops": [{"op": "unpack_game_file", "file": "99_invented.testbnd.dcx"}]}).encode()
        card = self.run_job(raw)
        self.assertTrue(card["done_now"])
        again = self.new_runner()
        again.load_folder()
        self.assertTrue(wait_for(lambda: any(c["id"] == "test-0092-now" for c in again.cards())))
        later = next(c for c in again.cards() if c["id"] == "test-0092-now")
        self.assertEqual((later["state"], later["done_now"]), ("done", False))


class PauseTest(RunnerBase):
    """S84: Pause lets the step running now finish, keeps the job's context in the workspace, and Resume goes on from
    the next step: on the same run, after a restart, never on another game version or job file."""

    def paused_file(self, jid: str) -> Path:
        return self.p.workspace / "paused" / ("%s.json" % jid)

    def pause_after_the_first_step(self) -> dict:
        self.link.proceed = threading.Event()
        card, _ = self.r.add("job.json", fixture("job-files", "good-example.json"))
        self.r.act(card["id"], "start")
        self.assertTrue(self.link.started.wait(5))
        self.assertEqual(self.r.act(card["id"], "pause"), {"ok": True})
        self.assertTrue(self.card(card["id"])["pausing"])
        self.link.proceed.set()                                  # the step running finishes; nothing is cut short
        self.assertTrue(wait_for(lambda: self.card(card["id"])["state"] == "paused"), self.card(card["id"]))
        return self.card(card["id"])

    def test_s84_pause_finishes_the_step_and_resume_goes_on_from_the_next(self):
        card = self.pause_after_the_first_step()
        self.assertEqual(card["result"]["paused"], {"at": 1, "of": 5})
        self.assertFalse(card["pausing"])
        self.assertEqual([o["state"] for o in card["ops"]], ["done"] + ["waiting"] * 4)
        self.assertTrue(self.paused_file(card["id"]).is_file())
        self.assertEqual(self.share_files(), [])
        npc = len([c for c in self.link.calls if c[:2] == ("GetParamRows", "NpcParam")])
        self.assertEqual(self.r.act(card["id"], "resume"), {"ok": True})
        self.assertTrue(wait_for(lambda: self.card(card["id"])["state"] == "done"), self.card(card["id"]))
        self.assertEqual(len([c for c in self.link.calls if c[:2] == ("GetParamRows", "NpcParam")]), npc)  # not again
        self.assertFalse(self.paused_file(card["id"]).exists())                      # used up
        paused_share = (self.p.share / "roster-counts.json").read_bytes()
        self.r.act(card["id"], "start")                                              # the same job, straight through
        self.assertTrue(wait_for(lambda: self.card(card["id"])["state"] == "done"))
        self.assertEqual((self.p.share / "roster-counts.json").read_bytes(), paused_share)

    def test_s84_a_pause_point_outlives_a_restart(self):
        card = self.pause_after_the_first_step()
        r2 = self.new_runner()
        r2.load_folder()
        again = self.card(card["id"], r2)
        self.assertEqual((again["state"], again["result"]["paused"]), ("paused", {"at": 1, "of": 5}))
        self.assertEqual(r2.act(card["id"], "resume"), {"ok": True})
        self.assertTrue(wait_for(lambda: self.card(card["id"], r2)["state"] == "done"), self.card(card["id"], r2))
        self.assertIn("roster-counts.json", self.share_files())

    def test_s84_never_on_another_game_version(self):
        card = self.pause_after_the_first_step()
        self.provenance = lambda: dict(PROVENANCE, game_version="1.99.1.0")
        r = self.r.act(card["id"], "resume")
        self.assertFalse(r["ok"])
        self.assertIn("changed since it paused", r["error"])
        self.assertEqual(self.r.start_word(card["id"], "start"), "DELETE")
        self.assertEqual(self.r.removal_word(card["id"]), "DELETE")
        self.assertEqual(self.r.act(card["id"], "start"), {"ok": True})              # Start again: to the bin
        self.assertFalse(self.paused_file(card["id"]).exists())
        self.assertTrue(any(i["kind"] == "paused" for i in deleted.items(self.p)))
        self.assertTrue(wait_for(lambda: self.card(card["id"])["state"] == "done"))

    def test_s84_a_waiting_job_pauses_where_it_waits(self):
        self.link.state = "off"
        card, _ = self.r.add("job.json", fixture("job-files", "good-example.json"))
        self.r.act(card["id"], "start")
        self.assertTrue(wait_for(lambda: self.card(card["id"])["state"] == "waiting"))
        self.assertEqual(self.r.act(card["id"], "pause"), {"ok": True})
        self.assertTrue(wait_for(lambda: self.card(card["id"])["state"] == "paused"), self.card(card["id"]))
        self.assertEqual(self.card(card["id"])["result"]["paused"], {"at": 0, "of": 5})
        self.assertEqual(self.link.calls, [])

    def test_s84_only_a_running_job_pauses(self):
        card, _ = self.r.add("job.json", fixture("job-files", "good-example.json"))
        r = self.r.act(card["id"], "pause")
        self.assertFalse(r["ok"])
        with self.assertRaises(ValueError):
            self.r.act(card["id"], "nap")

    def test_s84_remove_takes_the_pause_point_to_the_bin(self):
        card = self.pause_after_the_first_step()
        self.assertEqual(self.r.act(card["id"], "remove"), {"ok": True})
        self.assertFalse(self.paused_file(card["id"]).exists())
        kinds = sorted(i["kind"] for i in deleted.items(self.p))
        self.assertEqual(kinds, ["job", "paused"])

    def test_s84_a_pause_point_comes_back_from_the_bin(self):
        card = self.pause_after_the_first_step()
        self.r.act(card["id"], "start")                                              # Start again: to the bin
        self.assertTrue(wait_for(lambda: self.card(card["id"])["state"] == "done"))
        item = next(i for i in deleted.items(self.p) if i["kind"] == "paused")
        deleted.restore(self.p, item["id"], runner=self.r)
        self.assertTrue(self.paused_file(card["id"]).is_file())


class WaitTest(RunnerBase):
    def test_waiting_while_the_link_is_off(self):
        self.link.state = "off"
        card, _ = self.r.add("job.json", fixture("job-files", "good-example.json"))
        self.r.act(card["id"], "start")
        self.assertTrue(wait_for(lambda: self.card(card["id"])["state"] == "waiting"))
        self.assertEqual(self.card(card["id"])["wait"], "the server link is off")
        time.sleep(0.2)
        self.assertEqual(self.link.calls, [])
        self.link_on()
        self.assertTrue(wait_for(lambda: self.card(card["id"])["state"] == "done"))
        self.assertIsNone(self.card(card["id"])["wait"])

    def test_waiting_while_the_game_runs(self):
        self.game_running = True
        card, _ = self.r.add("job.json", fixture("job-files", "good-example.json"))
        self.r.act(card["id"], "start")
        self.assertTrue(wait_for(lambda: self.card(card["id"])["wait"] == "the game is running"))
        self.assertEqual(self.link.calls, [])
        self.game_running = False
        self.assertTrue(wait_for(lambda: self.card(card["id"])["state"] == "done"))

    def test_waiting_without_the_libraries(self):
        self.link.state = "no_libs"
        card, _ = self.r.add("job.json", fixture("job-files", "good-example.json"))
        self.r.act(card["id"], "start")
        self.assertTrue(wait_for(lambda: self.card(card["id"])["wait"] ==
                                 "the server link needs its libraries - restart DataPiler and answer Y"))

    def test_the_link_lost_in_the_middle(self):
        self.link.drop_at = 5
        card, _ = self.r.add("job.json", fixture("job-files", "good-example.json"))
        self.r.act(card["id"], "start")
        self.assertTrue(wait_for(lambda: self.card(card["id"])["state"] == "waiting"))
        self.link_on()
        self.assertTrue(wait_for(lambda: self.card(card["id"])["state"] == "done"))
        npc = [c for c in self.link.calls if c[:2] == ("GetParamRows", "NpcParam")]
        self.assertEqual(len(npc), 5 + 20)                           # the op ran again from its start


class CancelTest(RunnerBase):
    def test_cancel_between_calls(self):
        self.link.proceed = threading.Event()
        card, _ = self.r.add("job.json", fixture("job-files", "good-example.json"))
        self.r.act(card["id"], "start")
        self.assertTrue(self.link.started.wait(5))
        self.assertEqual(self.r.busy(), {"kind": "job", "id": "en-0007-roster-counts", "title": TITLE})
        self.assertEqual(self.r.act(card["id"], "cancel"), {"ok": True})
        self.link.proceed.set()
        self.assertTrue(wait_for(lambda: self.card(card["id"])["state"] == "cancelled"))
        self.assertEqual(len([c for c in self.link.calls if c[0] == "GetParamRows"]), 1)
        self.assertEqual(self.card(card["id"])["ops"][0]["state"], "cancelled")
        self.assertEqual(self.share_files(), [])
        self.assertIsNone(self.r.busy())

    def test_cancel_a_queued_job(self):
        self.link.proceed = threading.Event()
        first, _ = self.r.add("a.json", fixture("job-files", "good-example.json"))
        second, _ = self.r.add("b.json", job_bytes([
            {"op": "fetch_rows", "as": "t", "param": "TalkParam", "fields": ["msgId"]},
            {"op": "write_local", "name": "talk", "tables": ["t"]}]))
        self.r.act(first["id"], "start")
        self.r.act(second["id"], "start")
        self.assertEqual(self.card(second["id"])["state"], "queued")
        self.r.act(second["id"], "cancel")
        self.assertEqual(self.card(second["id"])["state"], "cancelled")
        self.link.proceed.set()
        self.assertTrue(wait_for(lambda: self.card(first["id"])["state"] == "done"))
        self.assertEqual(self.card(second["id"])["state"], "cancelled")

    def test_quit_stops_between_calls(self):
        self.link.proceed = threading.Event()
        card, _ = self.r.add("job.json", fixture("job-files", "good-example.json"))
        self.r.act(card["id"], "start")
        self.assertTrue(self.link.started.wait(5))
        threading.Timer(0.2, self.link.proceed.set).start()
        self.r.stop(cancel=True, timeout=3)
        self.assertEqual(self.card(card["id"])["state"], "stopped")
        self.assertEqual(self.share_files(), [])


class FailureTest(RunnerBase):
    def test_a_link_failure(self):
        self.link.fail = link.LinkDataError("the server sent a value that is not a number (field 2)")
        card = self.run_job(fixture("job-files", "good-example.json"), state="failed")
        self.assertEqual(card["result"]["failed"], {"op": 0, "why": "the server sent a value that is not a number "
                                                                    "(field 2)", "check": None, "where": None})
        self.assertEqual(card["ops"][0]["state"], "failed")
        self.assertEqual(self.share_files(), [])

    def test_a_guard_failure(self):
        self.sets.stop()             # DP18: check 3 sees the name sets' texts only, so the planted one is in a set
        self.sets = mock.patch.dict(textdb.TEXT_SETS, dict(SETS, place_names=(("item", 9002), ("item_dlc02", 9005))))
        self.sets.start()
        self.db.import_export({"Name": "item_dlc02", "FmgWrappers": [{"Name": "Invented", "ID": 9005, "Fmg": {
            "Entries": [{"ID": 9000200, "Text": "per_team"}]}}]}, container="item_dlc02", language="engus",
            sha256="1" * 64)
        with mock.patch.object(self.guard, "name_refused", return_value=None):        # the text came in while it ran
            card = self.run_job(fixture("job-files", "good-example.json"), state="failed")
        self.assertEqual(card["result"]["failed"], {"op": 4, "why": "the guard refused the share file: check 3 at "
                                                                    "tables[0].name (a string the text database "
                                                                    "holds)", "check": 3,
                                                    "where": "tables[0].name"})
        self.assertEqual(self.share_files(), [])
        # S104: known at the start, the job reads nothing and says which of its own names it is
        calls = len(self.link.calls)
        self.r.act(card["id"], "start")
        self.assertTrue(wait_for(lambda: self.card(card["id"])["state"] == "failed"
                                 and "nothing was read" in self.card(card["id"])["result"]["failed"]["why"]))
        card = self.card(card["id"])
        failed = card["result"]["failed"]
        self.assertEqual((failed["op"], failed["check"]), (4, 3))
        self.assertIn("the job has `per_team` as the name of a table, and those letters are in one of the game's names",
                      failed["why"])
        self.assertEqual([o["state"] for o in card["ops"]], ["waiting"] * 4 + ["failed"])
        self.assertEqual((len(self.link.calls), self.share_files()), (calls, []))

    def test_a_later_failure_writes_no_share_file(self):
        card = self.run_job(job_bytes([
            {"op": "fetch_rows", "as": "t", "param": "TalkParam", "fields": ["msgId"]},
            {"op": "count", "as": "c", "rows": "t"},
            {"op": "write_share", "name": "talk-count", "tables": ["c"], "columns": {"c": ["count"]}},
            {"op": "read_placements", "as": "p", "maps": ["m99_00_00_09"]}]), state="failed")
        self.assertEqual(card["result"]["failed"]["op"], 3)
        self.assertEqual(card["result"]["failed"]["why"], "the map m99_00_00_09 is not loaded in Smithbox")
        self.assertEqual(card["ops"][2]["state"], "done")
        self.assertEqual(self.share_files(), [])

    def test_the_provenance_missing(self):
        from datapiler.status import ProvenanceMissing

        def missing():
            raise ProvenanceMissing("the game's version is not known - set the game folder")

        self.provenance = missing
        card = self.run_job(fixture("job-files", "good-example.json"), state="failed")
        self.assertEqual(card["result"]["failed"]["why"], "the provenance block is not complete: the game's version "
                                                          "is not known - set the game folder")
        self.assertEqual(self.share_files(), [])

    def test_names_not_confirmed_or_not_imported(self):
        with mock.patch.dict(textdb.TEXT_SETS, {"character_names": ()}):
            card = self.run_job(fixture("job-files", "good-example.json"), state="failed")
        self.assertEqual(card["result"]["failed"], {"op": 2, "why": "which text entries hold the character names is "
                                                                    "not known, so join_names cannot run",
                                                    "check": None, "where": None})
        empty = textdb.TextDB(Path(self.tmp.name) / "empty.sqlite")
        try:
            self.r.textdb = empty
            self.r.act(card["id"], "start")
            self.assertTrue(wait_for(lambda: self.card(card["id"])["state"] == "failed" and
                                     self.card(card["id"])["result"] is not None))
            self.assertEqual(self.card(card["id"])["result"]["failed"]["why"],
                             "The character names are not imported yet - run Extract's guided row for them first")
        finally:
            empty.close()


class ShareRulesTest(RunnerBase):
    """DP8 at run time (settled S18, S19): what reaches a share file, and check 6's counts; P3's leads verified at
    join time (S22); P2's statement missing (S21)."""

    NAMED = [{"op": "fetch_rows", "as": "npc", "param": "NpcParam", "fields": ["id", "nameId"]},
             {"op": "join_names", "as": "npc_named", "rows": "npc", "key": "nameId", "text": "character_names"},
             {"op": "filter", "as": "named_rows", "rows": "npc_named", "where": {"named": True}}]

    def test_the_named_rows_cover_too_many_of_the_param(self):
        # 15 of NpcParam's 20 invented rows have a name: more than half, so check 6 refuses the table
        card = self.run_job(job_bytes(self.NAMED + [
            {"op": "write_share", "name": "named-rows", "tables": ["named_rows"],
             "columns": {"named_rows": ["id", "nameId"]}}]), state="failed")
        self.assertEqual(card["result"]["failed"]["check"], 6)
        self.assertEqual(card["result"]["failed"]["where"], "tables[0]")
        self.assertIn("check 6 at tables[0] (a table covering, alone or with the file's other tables from the same "
                      "game table, more than half", card["result"]["failed"]["why"])
        self.assertEqual(self.share_files(), [])

    def test_the_named_rows_of_a_few_picked_ids(self):
        card = self.run_job(job_bytes(self.NAMED + [
            {"op": "filter", "as": "few", "rows": "named_rows", "where": {"nameId": {"ge": 0}}},
            {"op": "filter", "as": "picked", "rows": "few", "ids": [9000000, 9000001, 9000002, 9000003]},
            {"op": "write_share", "name": "picked-rows", "tables": ["picked"],
             "columns": {"picked": ["id", "nameId"]}}]))
        doc = json.loads((self.p.share / "picked-rows.json").read_bytes())
        self.assertEqual(doc["tables"][0]["rows"], [[9000000, 9000000], [9000001, 9000001], [9000002, 9000004]])
        sha = card["result"]["share"]["sha256"]
        self.assertEqual(guard.counts_for(self.p.share_counts, "picked-rows.json", sha),
                         {"picked": ("id", 20, "NpcParam")})
        # the same counts give the same answer later, as Outputs asks
        data = (self.p.share / "picked-rows.json").read_bytes()
        res = self.guard.check(data, declared={"picked": ["id", "nameId"]},
                               coverage=guard.counts_for(self.p.share_counts, "picked-rows.json", sha))
        self.assertTrue(all(r.ok for r in res), res)
        # without its id column, the table's rows are measured instead
        card = self.run_job(job_bytes(self.NAMED + [
            {"op": "write_share", "name": "named-numbers", "tables": ["named_rows"],
             "columns": {"named_rows": ["nameId"]}}], jid="test-0101-numbers"), state="failed")
        self.assertEqual(card["result"]["failed"]["check"], 6)

    def test_placements_picked_by_their_character_rows(self):
        card = self.run_job(job_bytes([
            {"op": "read_placements", "as": "placed", "maps": "all"},
            {"op": "filter", "as": "these", "rows": "placed", "key": "npcParamId", "ids": [9000001]},
            {"op": "write_share", "name": "where-placed", "tables": ["these"],
             "columns": {"these": ["map", "entityId", "npcParamId"]}}]))
        doc = json.loads((self.p.share / "where-placed.json").read_bytes())
        self.assertEqual([r[2] for r in doc["tables"][0]["rows"]], [9000001, 9000001])
        # placements are measured by their rows (entity ids can repeat), against the placements of the maps read
        self.assertEqual(guard.counts_for(self.p.share_counts, "where-placed.json", card["result"]["share"]["sha256"]),
                         {"these": (None, 6, "placements")})

    def test_placements_whose_entity_ids_repeat(self):
        """The invented maps repeat their entity ids, so three ids cover every placement read: their rows are
        measured, not their entity ids, and check 6 refuses the table."""
        self.link.loaded = ["m99_00_00_0%d" % k for k in range(4)]
        card = self.run_job(job_bytes([
            {"op": "read_placements", "as": "placed", "maps": "all"},
            {"op": "filter", "as": "these", "rows": "placed", "key": "npcParamId",
             "ids": [9000000, 9000001, 9000002]},
            {"op": "write_share", "name": "every-placement", "tables": ["these"],
             "columns": {"these": ["map", "entityId", "npcParamId"]}}], jid="test-0110-placed"), state="failed")
        self.assertEqual((card["result"]["failed"]["check"], card["result"]["failed"]["where"]), (6, "tables[0]"))
        self.assertEqual(self.share_files(), [])

    def test_a_map_read_twice_counts_once(self):
        """Reading the same maps again never raises the bound: each map's placements count once (6 here, not 12),
        and the tables of both reads are measured together."""
        card = self.run_job(job_bytes([
            {"op": "read_placements", "as": "a", "maps": "all"},
            {"op": "read_placements", "as": "b", "maps": "all"},
            {"op": "filter", "as": "pa", "rows": "a", "key": "npcParamId", "ids": [9000000]},
            {"op": "filter", "as": "pb", "rows": "b", "key": "npcParamId", "ids": [9009999]},
            {"op": "write_share", "name": "read-twice", "tables": ["pa", "pb"],
             "columns": {"pa": ["map", "entityId"], "pb": ["map", "entityId"]}}], jid="test-0111-twice"))
        self.assertEqual(guard.counts_for(self.p.share_counts, "read-twice.json", card["result"]["share"]["sha256"]),
                         {"pa": (None, 6, "placements"), "pb": (None, 6, "placements")})
        card = self.run_job(job_bytes([
            {"op": "read_placements", "as": "a", "maps": "all"},
            {"op": "read_placements", "as": "b", "maps": "all"},
            {"op": "filter", "as": "pa", "rows": "a", "key": "npcParamId", "ids": [9000000]},
            {"op": "filter", "as": "pb", "rows": "b", "key": "npcParamId", "ids": [9000001]},
            {"op": "write_share", "name": "read-twice-more", "tables": ["pa", "pb"],
             "columns": {"pa": ["map", "entityId"], "pb": ["map", "entityId"]}}], jid="test-0112-twice"),
            state="failed")
        self.assertEqual((card["result"]["failed"]["check"], card["result"]["failed"]["where"]), (6, "tables[1]"))

    def test_tables_from_one_param_are_measured_together(self):
        """Four picked lists of a quarter each, from one fetch_rows, are the whole param: check 6 refuses the file
        at the table that passes half (invented TalkParam rows)."""
        self.link.talk = {9000000 + i: {"msgId": 9500000 + i} for i in range(40)}
        ids = sorted(self.link.talk)
        ops = [{"op": "fetch_rows", "as": "talk", "param": "TalkParam", "fields": ["msgId"]}]
        names = ["q%d" % k for k in range(4)]
        for k, n in enumerate(names):
            ops.append({"op": "filter", "as": n, "rows": "talk", "ids": ids[10 * k:10 * k + 10]})
        ops.append({"op": "write_share", "name": "four-quarters", "tables": names,
                    "columns": {n: ["id", "msgId"] for n in names}})
        card = self.run_job(job_bytes(ops, jid="test-0113-quarters"), state="failed")
        self.assertEqual((card["result"]["failed"]["check"], card["result"]["failed"]["where"]), (6, "tables[2]"))
        self.assertEqual(self.share_files(), [])
        # the same picked rows in two tables count once
        card = self.run_job(job_bytes([
            ops[0], {"op": "filter", "as": "a", "rows": "talk", "ids": ids[:20]},
            {"op": "filter", "as": "b", "rows": "a", "where": {"msgId": {"ge": 0}}},
            {"op": "write_share", "name": "twice-the-same", "tables": ["a", "b"],
             "columns": {"a": ["id"], "b": ["id", "msgId"]}}], jid="test-0114-same"))
        self.assertEqual(card["state"], "done")

    def test_a_row_id_held_by_two_rows(self):
        """Smithbox lists each row id once, but an id may be held by more than one row: then the read's share tables
        are measured by their rows, not their ids (S19)."""
        plain = self.link.get_param_rows

        def twice(param, row_ids, fields, **kw):
            out = plain(param, row_ids, fields, **kw)
            return out + [dict(r) for r in out if r["id"] == 9000002]
        self.link.get_param_rows = twice
        card = self.run_job(job_bytes([
            {"op": "fetch_rows", "as": "talk", "param": "TalkParam", "fields": ["msgId"]},
            {"op": "filter", "as": "p", "rows": "talk", "ids": [9000002, 9000004]},
            {"op": "write_share", "name": "held-twice", "tables": ["p"], "columns": {"p": ["id", "msgId"]}}],
            jid="test-0117-twice"))
        doc = json.loads((self.p.share / "held-twice.json").read_bytes())
        self.assertEqual(len(doc["tables"][0]["rows"]), 3)
        self.assertEqual(guard.counts_for(self.p.share_counts, "held-twice.json", card["result"]["share"]["sha256"]),
                         {"p": (None, 10, "TalkParam")})

    def test_a_count_is_measured_by_its_groups(self):
        """A count of a raw table by columns that hold no ids is an aggregate, measured by its groups (P15, S19):
        a count by three columns of a table whose rows are nearly all distinct is refused."""
        for k, row in enumerate(self.link.npc.values()):
            row["teamType"], row["npcType"] = k, k % 2
        card = self.run_job(job_bytes([
            {"op": "fetch_rows", "as": "npc", "param": "NpcParam", "fields": ["teamType", "npcType"]},
            {"op": "count", "as": "c", "rows": "npc", "by": ["teamType", "npcType"]},
            {"op": "write_share", "name": "near-every-row", "tables": ["c"],
             "columns": {"c": ["teamType", "npcType", "count"]}}], jid="test-0115-groups"), state="failed")
        self.assertEqual((card["result"]["failed"]["check"], card["result"]["failed"]["where"]), (6, "tables[0]"))
        # its counts alone, without their groups, are not measured
        card = self.run_job(job_bytes([
            {"op": "fetch_rows", "as": "npc", "param": "NpcParam", "fields": ["teamType", "npcType"]},
            {"op": "count", "as": "c", "rows": "npc", "by": ["teamType", "npcType"]},
            {"op": "write_share", "name": "counts-alone", "tables": ["c"], "columns": {"c": ["count"]}}],
            jid="test-0116-counts"))
        self.assertEqual(guard.counts_for(self.p.share_counts, "counts-alone.json", card["result"]["share"]["sha256"]),
                         {"c": None})

    def test_an_explicit_list_reads_the_params_rows_only_for_a_share_file(self):
        self.run_job(job_bytes([
            {"op": "fetch_rows", "as": "talk", "param": "TalkParam", "fields": ["msgId"], "ids": [9000000]},
            {"op": "write_local", "name": "talk", "tables": ["talk"]}]))
        self.assertNotIn(("ListParamRows", "TalkParam"), self.link.calls)

    def test_the_wrapper_leads_must_hold(self):
        # P3: only one of the rows' three name numbers resolves in the wrappers: less than half, so join_names stops
        self.db.import_export({"Name": "item", "SourceContainer": "item", "FmgWrappers": [
            {"Name": "InventedCharacterNames", "ID": 9001, "Fmg": {"Entries": [{"ID": 9000000, "Text": "Ostrel"}]}}]},
            container="item", language="engus", sha256="5" * 64)
        card = self.run_job(fixture("job-files", "good-example.json"), state="failed")
        self.assertEqual(card["result"]["failed"], {"op": 2, "why": (
            "only 33% of the rows' name numbers (1 of 3) resolve in the wrappers 9001 of the character names: at "
            "least half must, so the leads do not hold for this data and join_names stops"), "check": None,
            "where": None})
        self.assertEqual(self.share_files(), [])

    def test_no_name_number_to_verify_the_leads_with(self):
        for row in self.link.npc.values():
            row["nameId"] = -1
        card = self.run_job(fixture("job-files", "good-example.json"), state="failed")
        self.assertEqual(card["result"]["failed"]["op"], 2)
        self.assertIn("cannot be verified", card["result"]["failed"]["why"])

    def test_half_resolving_is_enough_and_the_lowest_share_is_recorded(self):
        self.db.import_export({"Name": "item", "SourceContainer": "item", "FmgWrappers": [
            {"Name": "InventedCharacterNames", "ID": 9001, "Fmg": {"Entries": [
                {"ID": 9000000, "Text": "Ostrel"}, {"ID": 9000001, "Text": "Brannoc"}]}}]},
            container="item", language="engus", sha256="6" * 64)
        card = self.run_job(job_bytes([
            {"op": "fetch_rows", "as": "npc", "param": "NpcParam", "fields": ["id", "nameId", "teamType"]},
            {"op": "join_names", "as": "a", "rows": "npc", "key": "nameId", "text": "character_names"},
            {"op": "filter", "as": "two", "rows": "npc", "ids": [9000000, 9000001]},
            {"op": "join_names", "as": "b", "rows": "two", "key": "nameId", "text": "character_names"},
            {"op": "count", "as": "per_team", "rows": "a", "by": ["teamType"], "where": {"named": True}},
            {"op": "write_share", "name": "lowest-share", "tables": ["per_team"],
             "columns": {"per_team": ["teamType", "count"]}}]))
        doc = json.loads((self.p.share / "lowest-share.json").read_bytes())
        self.assertEqual(doc["provenance"]["names"], {"character_names": {
            "wrappers": [9001], "verified": True, "resolved": 0.666}})
        self.assertEqual(card["state"], "done")

    def test_the_expansion_not_stated(self):
        from datapiler.status import EXPANSION_UNSET, ProvenanceMissing

        def missing():
            raise ProvenanceMissing(EXPANSION_UNSET)

        self.provenance = missing
        card = self.run_job(fixture("job-files", "good-example.json"), state="failed")
        why = card["result"]["failed"]["why"]
        self.assertEqual(why, "the provenance block is not complete: " + EXPANSION_UNSET)
        self.assertIn("Settings", why)
        self.assertEqual(self.share_files(), [])


class AddAndRemoveTest(RunnerBase):
    def test_the_same_file_again(self):
        raw = fixture("job-files", "good-example.json")
        card, again = self.r.add("job.json", raw)
        self.assertEqual((card["state"], again), ("checked", False))
        self.assertEqual(card["preview"]["writes"], ["share file `roster-counts.json`: 1 table"])
        self.assertEqual(card["format"], "datapiler-job/1")
        card2, again = self.r.add("again.json", raw)
        self.assertTrue(again)
        self.assertEqual(card2["id"], card["id"])
        self.assertEqual(len(self.r.cards()), 1)
        with self.assertRaises(ValueError):
            self.r.add("empty.json", b"")

    def test_refused_cards(self):
        card, _ = self.r.add("x.json", fixture("job-files", "bad-not-json.json"))
        self.assertEqual(card["state"], "refused")
        self.assertRegex(card["id"], r"^refused-[0-9a-f]{12}$")
        self.assertEqual(card["refusals"], [{"op": None, "where": "(file)", "text": "the file is not JSON"}])
        self.assertTrue((self.p.jobs / card["id"] / "job.json").exists())
        bad, _ = self.r.add("y.json", fixture("job-files", "bad-field-not-read.json"))
        self.assertEqual((bad["id"], bad["state"], bad["title"]), ("en-0007-roster-counts", "refused", TITLE))
        self.assertEqual(self.r.act(bad["id"], "start")["ok"], False)
        good, _ = self.r.add("z.json", fixture("job-files", "good-example.json"))
        self.assertEqual((good["id"], good["state"]), ("en-0007-roster-counts", "checked"))   # it took the place
        self.assertEqual([c["id"] for c in self.r.cards()], [card["id"], "en-0007-roster-counts"])
        dup, _ = self.r.add("w.json", fixture("job-files", "bad-as-twice.json"))
        self.assertTrue(dup["id"].startswith("refused-"))
        self.assertIn("id", [r["where"] for r in dup["refusals"]])
        for c in (card, bad, dup):                  # S95: no About block and no Details on a refused card
            self.assertEqual((c["about"], c["details"]), (None, None))

    def test_the_about_block_and_the_details(self):
        """S95 (DP34): a checked card carries its About block and its Details, the same before a run and after a
        load of the jobs folder (they are read from the job file again)."""
        card, _ = self.r.add("about.json", fixture("job-files", "good-about.json"))
        self.assertEqual(card["state"], "checked")
        self.assertEqual(card["about"]["text"], "Every model and the placement file of two invented maps, unpacked "
                                                "on the PC.\nFollows en-0039; the files are invented (DP28, S81).")
        self.assertEqual(card["about"]["summary"], "Reads 40 game files: m99_07_00_00 (31 models and its placement "
                                                   "file), m99_04_00_00 (7 and its placement file). Computes nothing. "
                                                   "Writes 40 local folders, none shared.")
        self.assertEqual(card["about"]["refs"], ["G27", "WHY§93", "en-0039", "DP28", "S81"])
        self.assertEqual([(len(v), [len(x.get("names") or []) for x in v]) for v in card["details"].values()],
                         [(1, [40]), (0, []), (1, [40])])
        self.assertEqual(len(card["preview"]["reads"]), 40)            # the preview keeps a sentence a step
        plain, _ = self.r.add("job.json", fixture("job-files", "good-example.json"))
        self.assertEqual((plain["about"]["text"], plain["about"]["refs"]), (None, []))
        again = self.new_runner()
        again.load_folder()
        self.assertEqual({c["id"]: (c["about"], c["details"]) for c in again.cards()},
                         {c["id"]: (c["about"], c["details"]) for c in self.r.cards()})
        for f in self.p.jobs.glob("*/state.json"):        # the state kept on disk holds none of it
            self.assertNotIn("Every model", f.read_text(encoding="utf-8"))

    def test_remove(self):
        card, _ = self.r.add("job.json", fixture("job-files", "good-example.json"))
        self.assertEqual(self.r.act(card["id"], "remove"), {"ok": True})
        self.assertEqual(self.r.cards(), [])
        self.assertFalse((self.p.jobs / card["id"]).exists())
        with self.assertRaises(ValueError):
            self.r.act(card["id"], "start")
        with self.assertRaises(ValueError):
            self.r.act("refused-000000000000", "remove")
        bad, _ = self.r.add("x.json", fixture("job-files", "bad-not-json.json"))
        self.r.act(bad["id"], "remove")
        self.assertEqual(os.listdir(self.p.jobs), [])

    def test_remove_while_running(self):
        self.link.proceed = threading.Event()
        card, _ = self.r.add("job.json", fixture("job-files", "good-example.json"))
        self.r.act(card["id"], "start")
        self.assertTrue(self.link.started.wait(5))
        self.r.act(card["id"], "remove")
        self.link.proceed.set()
        self.assertTrue(wait_for(lambda: self.r.cards() == []))
        self.assertFalse((self.p.jobs / card["id"]).exists())

    def test_unknown_what(self):
        card, _ = self.r.add("job.json", fixture("job-files", "good-example.json"))
        with self.assertRaises(ValueError):
            self.r.act(card["id"], "explode")


class UnpackTest(RunnerBase):
    """S81 (DP28): unpack_game_file, on invented files only; the game's Oodle library is a fake that gives back what
    a test's KRAK DCX holds."""

    COLS = [c for c, _ in gamefiles.UNPACK_COLUMNS]

    def job(self, ops: list[dict], jid: str = "test-0081-unpack") -> bytes:
        return json.dumps({"format": "datapiler-job/1", "id": jid, "title": "Unpack (invented)", "ops": ops}).encode()

    def test_s81_a_krak_binder_is_unpacked_with_the_game_library_and_its_numbers_shared(self):
        self.put_game_file(menu_like(("Serevan_m00.testmsk", "Serevan_m01.testmsk")), "99_invented.testmskbnd.dcx")
        fake = FakeOodle()
        ops = [{"op": "unpack_game_file", "file": "99_invented.testmskbnd.dcx", "as": "masks"},
               {"op": "write_share", "name": "masks", "tables": ["masks"], "columns": {"masks": self.COLS}}]
        _, seq = logbook.lines_after(0, limit=0)
        with mock.patch.object(gamefiles, "load_oodle", return_value=fake):
            card = self.run_job(self.job(ops))
        self.assertEqual(fake.calls, 1)
        self.assertEqual((card["ops"][0]["done"], card["ops"][0]["of"]), (2, 2))    # S88: written of to write
        out = paths.local_folder(self.p, "test-0081-unpack", "unpacked") / "99_invented.testmskbnd.dcx"
        self.assertEqual((out / "menu" / "Invented" / "mask" / "Serevan_m01.testmsk").read_bytes(), bytes([1]) * 41)
        raw = (self.p.share / "masks.json").read_bytes()
        doc = json.loads(raw)
        self.assertEqual([c["name"] for c in doc["tables"][0]["columns"]], self.COLS)
        rows = doc["tables"][0]["rows"]
        self.assertEqual([r[:6] for r in rows], [[0, -1, 0, -1, 1, 2], [1, 0, 1, 0, 0, 0], [2, 0, 1, 1, 0, 0]])
        for word in (b"Serevan", b"testmsk", b"Invented", b"INTERROOT", b"unpacks", b"menu"):
            self.assertNotIn(word, raw)
        lines, _ = logbook.lines_after(seq)
        self.assertTrue(any("unpack_game_file" in x["msg"] for x in lines))
        for x in lines:
            self.assertNotIn("Serevan", x["msg"])
            self.assertNotIn("unpacks", x["msg"])

    def test_s81_a_file_that_is_not_there_stops_the_job(self):
        card = self.run_job(self.job([{"op": "unpack_game_file", "file": "99_missing.testbnd.dcx"}]), state="failed")
        self.assertIn("no file named 99_missing.testbnd.dcx was found", card["result"]["failed"]["why"])

    def test_s81_copies_must_agree(self):
        self.put_game_file()
        self.put_game_file(where="elsewhere")
        card = self.run_job(self.job([{"op": "unpack_game_file", "file": "99_invented.testbnd.dcx"}]))
        self.assertEqual(card["result"]["local"], ["unpacked/99_invented.testbnd.dcx/ (2 files)"])
        self.put_game_file(dcx_bytes(bnd4_bytes([(0, "other.test", b"o", False)])), where="third")
        card = self.run_job(self.job([{"op": "unpack_game_file", "file": "99_invented.testbnd.dcx"}],
                                     "test-0082-unpack"), state="failed")
        self.assertIn("they differ - keep one", card["result"]["failed"]["why"])

    def test_s81_a_copy_in_the_game_folder_is_left_alone(self):
        self.put_game_file(where="Game")
        r = runner.Runner(lambda: self.p, self.link, self.db, self.guard, lambda: self.provenance(),
                          lambda: GameRunning(False, None), lambda: "engus",
                          game_dir=lambda: str(self.p.root / "Game"))
        self.runners.append(r)
        self.r = r
        card = self.run_job(self.job([{"op": "unpack_game_file", "file": "99_invented.testbnd.dcx"}]), state="failed")
        self.assertIn("no file named", card["result"]["failed"]["why"])

    def test_s81_krak_without_the_game_library_stops_the_job(self):
        self.put_game_file(menu_like(), "99_invented.testmskbnd.dcx")
        card = self.run_job(self.job([{"op": "unpack_game_file", "file": "99_invented.testmskbnd.dcx"}]),
                            state="failed")
        self.assertIn("needs the game's Oodle library", card["result"]["failed"]["why"])

    def test_s81_a_file_that_is_neither_a_dcx_nor_a_binder(self):
        self.put_game_file(b"invented bytes, no header", "99_invented.txt")
        card = self.run_job(self.job([{"op": "unpack_game_file", "file": "99_invented.txt"}]), state="failed")
        self.assertIn("nothing to unpack", card["result"]["failed"]["why"])

    def test_s81_the_checker_refuses_a_path(self):
        for bad in ("..\\x.dcx", "a/b.dcx", "C:x.dcx", ".hidden", "con.dcx", "x.", "", 7, "client_secret_key",
                    "server_public_key", "regulation.bin", "KEYS.dcx"):
            with self.subTest(bad=bad):
                with self.assertRaises(jobs.JobRefused):
                    jobs.check(self.job([{"op": "unpack_game_file", "file": bad}]), known_ids=(), share_names={})


class SavedStateTest(RunnerBase):
    def test_state_saved_and_loaded(self):
        done = self.run_job(fixture("job-files", "good-example.json"))
        other, _ = self.r.add("b.json", fixture("job-files", "good-every-op.json"))
        refused, _ = self.r.add("c.json", fixture("job-files", "bad-not-object.json"))
        state_file = self.p.jobs / other["id"] / "state.json"
        state = json.loads(state_file.read_text())
        state["state"] = "running"
        state["ops"][0]["state"] = "running"
        state_file.write_text(json.dumps(state))
        calls = len(self.link.calls)
        r2 = self.new_runner()
        r2.load_folder()
        cards = {c["id"]: c for c in r2.cards()}
        self.assertEqual(list(cards), [done["id"], other["id"], refused["id"]])
        self.assertEqual(cards[done["id"]]["state"], "done")
        self.assertEqual(cards[done["id"]]["result"], done["result"])
        self.assertEqual(cards[done["id"]]["ops"], done["ops"])
        self.assertEqual(cards[other["id"]]["state"], "stopped")
        self.assertEqual(cards[other["id"]]["ops"][0]["state"], "stopped")
        self.assertEqual(cards[refused["id"]]["state"], "refused")
        time.sleep(0.3)
        self.assertEqual(len(self.link.calls), calls)                 # nothing resumed
        self.assertIsNone(r2.busy())
        self.assertEqual(json.loads(state_file.read_text())["state"], "stopped")
        self.assertTrue(r2.add("again.json", fixture("job-files", "good-example.json"))[1])


class ExtractTest(RunnerBase):
    def test_server_rows_before_guided_rows(self):
        out = self.r.run_extract(["character_names", "dialogue_links", "character_rows"])
        self.assertEqual(out, {"ok": True})
        rows = {x["id"]: x for x in self.r.extract_state()["rows"]}
        self.assertEqual(rows["character_names"]["state"], "waiting_export")
        self.assertEqual(rows["character_names"]["progress"], {"done": 0, "of": 3, "unit": "containers"})
        self.assertTrue(wait_for(lambda: all(x["state"] == "done" for x in self.r.extract_state()["rows"]
                                             if x["id"] in ("character_rows", "dialogue_links"))))
        firsts = [c[1] for c in self.link.calls if c[0] == "ListParamRows"]
        self.assertEqual(firsts, ["NpcParam", "TalkParam"])                # the catalogue's order
        rows = {x["id"]: x for x in self.r.extract_state()["rows"]}
        self.assertEqual((rows["character_rows"]["result"]["count"], rows["character_rows"]["result"]["unit"]),
                         (20, "rows"))
        self.assertEqual(self.share_files(), ["extract-character_rows.json", "extract-dialogue_links.json"])
        doc = json.loads((self.p.share / "extract-character_rows.json").read_bytes())
        self.assertEqual([(t["name"], t["rows"]) for t in doc["tables"]],
                         [("rows_total", [[20]]), ("rows_with_name_number", [[15]])])
        self.assertEqual(doc["job"]["id"], "extract-character_rows")
        self.assertTrue((self.p.local / "extract" / "character_rows.json").exists())
        self.assertEqual(self.r.made_by()["local/extract/character_rows.json"], "Extract")
        self.assertEqual(self.r.made_by()["extract-character_rows.json"], "Extract")
        for c in ("item", "item_dlc01", "item_dlc02"):
            events.emit("inbox.import", container=own(c), ok=True, entries=5)
        rows = {x["id"]: x for x in self.r.extract_state()["rows"]}
        self.assertEqual(rows["character_names"]["state"], "done")
        self.assertEqual(rows["character_names"]["result"]["count"], 5)   # one export suffices (S42)

    def test_unknown_rows_and_grey_rows(self):
        with self.assertRaises(ValueError):
            self.r.run_extract(["character_rows", "boss_bars"])
        self.link.state = "off"
        rows = {x["id"]: x for x in self.r.extract_state()["rows"]}
        self.assertEqual(rows["character_rows"]["grey"], "the server link is off")
        self.assertIsNone(rows["character_names"]["grey"])
        # P3's lead: the place names sit in the character names' containers, so their row waits for those exports
        self.assertIsNone(rows["place_names"]["grey"])
        with mock.patch.object(catalogue, "ROWS", tuple(
                replace(r, containers=()) if r.id == "place_names" else r for r in catalogue.ROWS)):
            rows = {x["id"]: x for x in self.r.extract_state()["rows"]}
            self.assertEqual(rows["place_names"]["grey"], "the text container of these names is not confirmed yet")

    def test_the_map_question_above_ten(self):
        self.link.every_map = ["m99_00_00_%02d" % i for i in range(12)]
        out = self.r.run_extract(["map_placements"], load_maps=True)
        self.assertEqual(out["ok"], False)
        self.assertEqual(out["ask"]["maps"], 12)
        self.assertEqual(self.r.extract_state()["ask"]["maps"], 12)
        self.assertEqual(self.link.calls, [])
        self.assertEqual(self.r.run_extract(["map_placements"], load_maps=True, confirm_maps=12), {"ok": True})
        self.assertTrue(wait_for(lambda: self.r.extract_state()["rows"][3]["state"] == "done"))
        self.assertIn(("OpenResource", tuple(self.link.every_map)), self.link.calls)
        row = self.r.extract_state()["rows"][3]
        self.assertEqual((row["id"], row["result"]["count"], row["result"]["unit"]), ("map_placements", 36,
                                                                                       "placements"))
        self.assertIsNone(self.r.extract_state()["ask"])

    def test_a_job_asks_above_ten_maps(self):
        maps = ["m99_00_00_%02d" % i for i in range(11)]
        card, _ = self.r.add("job.json", job_bytes([{"op": "load_maps", "maps": maps}]))
        out = self.r.act(card["id"], "start")
        self.assertEqual((out["ok"], out["ask"]["maps"]), (False, 11))
        self.assertEqual(self.r.act(card["id"], "start", confirm_maps=10)["ok"], False)
        self.assertEqual(self.r.act(card["id"], "start", confirm_maps=11), {"ok": True})
        self.assertTrue(wait_for(lambda: self.card(card["id"])["state"] == "done"))
        ten, _ = self.r.add("ten.json", job_bytes([{"op": "load_maps", "maps": maps[:10]}], jid="test-0101-ten"))
        self.assertEqual(self.r.act(ten["id"], "start"), {"ok": True})

    def test_no_map_loaded(self):
        self.link.loaded = []
        self.r.run_extract(["map_placements"])
        self.assertTrue(wait_for(lambda: self.r.extract_state()["rows"][3]["state"] == "failed"))
        row = self.r.extract_state()["rows"][3]
        self.assertEqual(row["error"], "no map is loaded in Smithbox - load the maps in Smithbox first")
        self.assertEqual(row["grey"], "load the maps in Smithbox first")

    def test_cancel_extract(self):
        self.link.proceed = threading.Event()
        self.r.run_extract(["character_rows", "dialogue_links", "character_names"])
        self.assertTrue(self.link.started.wait(5))
        self.assertEqual(self.r.busy(), {"kind": "extract", "id": "character_rows", "title": "Character rows"})
        self.assertEqual(self.r.extract_state()["running"], "character_rows")
        self.r.cancel_extract()
        self.link.proceed.set()
        self.assertTrue(wait_for(lambda: self.r.extract_state()["rows"][0]["state"] == "cancelled"))
        states = {x["id"]: x["state"] for x in self.r.extract_state()["rows"]}
        self.assertEqual((states["dialogue_links"], states["character_names"]), ("cancelled", "cancelled"))
        self.assertEqual(self.share_files(), [])

    def test_extract_waits_for_the_link(self):
        self.link.state = "off"
        self.r.run_extract(["dialogue_links"])
        self.assertTrue(wait_for(lambda: self.r.extract_state()["rows"][2]["grey"] == "the server link is off"))
        self.assertEqual(self.r.extract_state()["rows"][2]["state"], "queued")
        self.link_on()
        self.assertTrue(wait_for(lambda: self.r.extract_state()["rows"][2]["state"] == "done"))


if __name__ == "__main__":
    unittest.main()


class BossesTest(RunnerBase):
    """0.2.3: the names no row uses (S47), map families (S45) and boss slots (S46)."""

    def test_unused_names_shares_the_names_no_row_uses(self):
        entries = [{"ID": n, "Text": "Invented %d" % k} for k, n in enumerate((9000000, 9000001, 9000004, 9000777,
                                                                                 9000888))]
        self.db.import_export({"Name": "item", "FmgWrappers": [{"Name": "Invented", "ID": 9001, "Fmg": {
            "Name": "Invented", "Entries": entries}}]}, container="item", language="engus", sha256="1" * 64)
        doc = {"format": jobs.FORMAT, "id": "en-0099-unused", "title": "Unused names", "ops": [
            {"op": "fetch_rows", "as": "npc", "param": "NpcParam", "fields": ["id", "nameId"]},
            {"op": "unused_names", "as": "unused", "rows": "npc", "key": "nameId", "text": "character_names"},
            {"op": "write_local", "name": "unused-local", "tables": ["unused"]},
            {"op": "write_share", "name": "unused", "tables": ["unused"], "columns": {"unused": ["nameId", "layer"]}}]}
        card = self.run_job(json.dumps(doc).encode())
        with open(os.path.join(self.p.share, "unused.json"), encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["tables"][0]["rows"], [[9000777, 0], [9000888, 0]])
        self.assertEqual(card["ops"][1]["done"], 2)
        text = json.dumps(data)
        self.assertNotIn("Invented", text)                    # names stay local

    def test_unused_names_over_half_the_set_is_shared_whole(self):
        doc = {"format": jobs.FORMAT, "id": "en-0098-unused", "title": "Unused names", "ops": [
            {"op": "fetch_rows", "as": "npc", "param": "NpcParam", "fields": ["id", "nameId"], "ids": [9000003]},
            {"op": "unused_names", "as": "unused", "rows": "npc", "key": "nameId", "text": "character_names"},
            {"op": "write_share", "name": "unused", "tables": ["unused"], "columns": {"unused": ["nameId"]}}]}
        self.run_job(json.dumps(doc).encode())      # DP17: numbers only, not held to check 6's half
        with open(os.path.join(self.p.share, "unused.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["tables"][0]["rows"], [[9000000], [9000001], [9000004]])

    def test_boss_slots_from_map_families(self):
        self.link.every_map = ["m99_00_00_00", "m99_00_00_01", "m99_00_00_02", "m98_00_00_00"]
        self.link.extra_placements = [(9000800, 9000003), (9000950, 9000002)]
        doc = {"format": jobs.FORMAT, "id": "en-0097-bosses", "title": "Boss slots", "ops": [
            {"op": "load_maps", "maps": ["m99_*"]},
            {"op": "read_placements", "as": "placed", "maps": ["m99_*"]},
            {"op": "filter", "as": "bosses", "rows": "placed", "slots": "boss"},
            {"op": "write_share", "name": "bosses", "tables": ["bosses"],
             "columns": {"bosses": ["map", "entityId", "npcParamId"]}}]}
        card, _ = self.r.add("job.json", json.dumps(doc).encode())
        out = self.r.act(card["id"], "start")
        self.assertFalse(out["ok"])
        self.assertIn("m99_*", out["ask"]["text"])
        self.assertEqual(self.r.act(card["id"], "start", confirm_maps=out["ask"]["maps"]), {"ok": True})
        self.assertTrue(wait_for(lambda: self.card(card["id"])["state"] == "done"), self.card(card["id"]))
        self.assertIn(("OpenResource", ("m99_00_00_00", "m99_00_00_01", "m99_00_00_02")), self.link.calls)
        with open(os.path.join(self.p.share, "bosses.json"), encoding="utf-8") as f:
            rows = json.load(f)["tables"][0]["rows"]
        self.assertEqual(sorted(r[1] for r in rows), [9000800] * 3)
        self.assertEqual({r[2] for r in rows}, {9000003})


class ProgressTest(RunnerBase):
    """0.2.12 (S63): the maps a job has read are kept as it reads them, so a crash costs only the map in hand, and a
    job pauses when Smithbox holds MAPS_PER_SESSION maps."""

    MAPS = ["m99_00_00_%02d" % i for i in range(5)]

    def doc(self) -> bytes:
        return json.dumps({"format": jobs.FORMAT, "id": "en-0096-progress", "title": "Kept maps", "ops": [
            {"op": "load_maps", "maps": self.MAPS},
            {"op": "read_placements", "as": "placed", "maps": self.MAPS},
            {"op": "count", "as": "per_map", "rows": "placed", "by": ["map"]},
            {"op": "write_share", "name": "per-map", "tables": ["per_map"], "columns": {"per_map": ["map", "count"]}}]}
        ).encode()

    def progress_file(self, card_id: str) -> Path:
        return Path(self.p.jobs) / card_id / runner.MAPS_FILE

    def again(self, card_id: str, state: str = "done", what: str = "resume") -> dict:
        self.assertEqual(self.r.act(card_id, what), {"ok": True})
        self.assertTrue(wait_for(lambda: self.card(card_id)["state"] == state), self.card(card_id))
        return self.card(card_id)

    def per_map(self) -> list:
        with open(os.path.join(self.p.share, "per-map.json"), encoding="utf-8") as f:
            return json.load(f)["tables"][0]["rows"]

    def test_a_crash_keeps_the_maps_read_and_start_again_goes_on(self):
        self.link.every_map = list(self.MAPS)
        self.link.loaded = []
        self.link.crash_on_read = 3
        card = self.run_job(self.doc(), state="failed")
        self.assertIn("UNAVAILABLE", card["result"]["failed"]["why"])
        kept = runner._MapProgress(self.progress_file(card["id"]), {}).path.read_text("ascii").splitlines()
        self.assertEqual(len(kept), 3)                       # the header and the two maps read before the crash
        # S66: the card says what is kept and where Resume picks up
        self.assertEqual(card["result"]["kept"], {"maps": 2, "of": 5, "next": "m99_00_00_02", "next_n": 3})
        self.link.crash_on_read = None
        self.link.calls = []
        card = self.again(card["id"])
        self.assertEqual([c for c in self.link.calls if c[0] == "OpenResource"],
                         [("OpenResource", tuple(self.MAPS[2:]))])
        self.assertEqual(sorted(c[1] for c in self.link.calls if c[0] == "BatchGetObjects"), self.MAPS[2:])
        self.assertEqual([r[1] for r in self.per_map()], [3] * 5)
        self.assertFalse(self.progress_file(card["id"]).exists())   # done: nothing left to resume

    def test_a_job_pauses_when_smithbox_holds_enough_maps(self):
        self.link.every_map = list(self.MAPS)
        self.link.loaded = []
        with mock.patch.object(runner, "MAPS_PER_SESSION", 2):
            card = self.run_job(self.doc(), state="failed")
            why = card["result"]["failed"]["why"]
            self.assertIn("paused", why)
            self.assertIn("2 of 5 maps are read and kept", why)
            self.link.loaded = []                             # the owner restarts Smithbox
            card = self.again(card["id"], state="failed")
            self.assertIn("4 of 5 maps are read and kept", card["result"]["failed"]["why"])
            self.link.loaded = []
            self.again(card["id"])
        self.assertEqual([r[1] for r in self.per_map()], [3] * 5)

    def test_start_again_begins_from_the_beginning(self):
        # S66: Start again drops what was kept; only Resume goes on from it
        self.link.every_map = list(self.MAPS)
        self.link.loaded = []
        self.link.crash_on_read = 3
        card = self.run_job(self.doc(), state="failed")
        self.assertTrue(self.progress_file(card["id"]).exists())
        self.link.crash_on_read = None
        self.link.loaded = []
        self.link.calls = []
        self.again(card["id"], what="start")
        self.assertEqual([c for c in self.link.calls if c[0] == "OpenResource"], [("OpenResource", tuple(self.MAPS))])
        self.assertEqual(len([c for c in self.link.calls if c[0] == "BatchGetObjects"]), 5)

    def test_a_run_before_the_summary_shows_its_count(self):
        # a job stopped by 0.2.12 or 0.2.13 has kept maps but no summary on its card
        self.link.every_map = list(self.MAPS)
        self.link.loaded = []
        self.link.crash_on_read = 4
        card = self.run_job(self.doc(), state="failed")
        with self.r._lock:
            self.r._cards[card["id"]].result.pop("kept")
        self.assertEqual(self.card(card["id"])["result"]["kept"], {"maps": 3, "of": None, "next": None, "next_n": None})
        self.progress_file(card["id"]).unlink()
        self.assertIsNone(self.card(card["id"])["result"]["kept"])

    def test_a_kept_file_of_another_job_or_game_is_dropped(self):
        self.link.every_map = list(self.MAPS)
        self.link.loaded = []
        self.link.crash_on_read = 2
        card = self.run_job(self.doc(), state="failed")
        f = self.progress_file(card["id"])
        lines = f.read_text("ascii").splitlines()
        header = json.loads(lines[0])
        header["game_version"] = "0.0.0.1-changed"
        f.write_text("\n".join([json.dumps(header)] + lines[1:]) + "\n", "ascii")
        self.link.crash_on_read = None
        self.link.loaded = []
        self.link.calls = []
        self.again(card["id"])
        self.assertEqual([c for c in self.link.calls if c[0] == "OpenResource"], [("OpenResource", tuple(self.MAPS))])

    def test_a_line_cut_short_ends_what_is_kept(self):
        f = Path(self.tmp.name) / "maps.jsonl"
        progress = runner._MapProgress(f, {"job_sha256": "a" * 64})
        progress.add("m99_00_00_01", [(link.map_key("m99_00_00_01"), 9001000, 9000000, 9000000, 9990)])
        progress.add("m99_00_00_02", [])
        with open(f, "ab") as out:
            out.write(b'{"map": "m99_00_00_03", "rows": [[99')
        self.assertEqual(sorted(progress.load()), ["m99_00_00_01", "m99_00_00_02"])
        with open(f, "ab") as out:
            out.write(b'\n{"map": "m99_00_00_04", "rows": [[1, 2, 3, 4, 5]]}\n')   # rows of another map: refused
        self.assertEqual(sorted(progress.load()), ["m99_00_00_01", "m99_00_00_02"])
        self.assertEqual(runner._MapProgress(f, {"job_sha256": "b" * 64}).load(), {})
        self.assertFalse(f.exists())


class BuildTest(RunnerBase):
    """DP20 (S64): with the setting on, a map job waits while Smithbox runs as its Vulkan build."""

    def doc(self) -> bytes:
        return json.dumps({"format": jobs.FORMAT, "id": "en-0095-build", "title": "Build", "ops": [
            {"op": "load_maps", "maps": ["m99_00_00_03"]},
            {"op": "read_placements", "as": "placed", "maps": ["m99_00_00_03"]},
            {"op": "count", "as": "per_map", "rows": "placed", "by": ["map"]},
            {"op": "write_share", "name": "build", "tables": ["per_map"], "columns": {"per_map": ["map", "count"]}}]}
        ).encode()

    def setUp(self):
        super().setUp()
        self.gl = True
        self.builds = ["Smithbox.Vulkan.exe"]
        self.r = runner.Runner(lambda: self.p, self.link, self.db, self.guard, lambda: self.provenance(),
                               lambda: GameRunning(self.game_running, None), lambda: "engus",
                               map_opengl=lambda: self.gl)
        self.runners.append(self.r)
        self.seen = mock.patch.object(runner.smithbox_mod, "seen", lambda: [
            runner.smithbox_mod.Running(n, None, None, None) for n in self.builds])
        self.seen.start()
        self.addCleanup(self.seen.stop)

    def test_a_map_job_waits_for_the_opengl_build(self):
        card, _ = self.r.add("job.json", self.doc())
        self.assertEqual(self.r.act(card["id"], "start"), {"ok": True})
        self.assertTrue(wait_for(lambda: self.card(card["id"])["state"] == "waiting"), self.card(card["id"]))
        self.assertIn("Smithbox.OpenGL.exe", self.card(card["id"])["wait"])
        self.assertNotIn(("OpenResource", ("m99_00_00_03",)), self.link.calls)
        self.builds = ["Smithbox.OpenGL.exe"]                   # the owner starts the OpenGL build
        self.assertTrue(wait_for(lambda: self.card(card["id"])["state"] == "done"), self.card(card["id"]))
        self.assertIn(("OpenResource", ("m99_00_00_03",)), self.link.calls)

    def test_with_the_setting_off_or_no_smithbox_seen_it_runs(self):
        self.gl = False
        self.run_job(self.doc())
        self.gl = True
        self.builds = []
        self.r.act(self.r.cards()[0]["id"], "start")
        self.assertTrue(wait_for(lambda: self.r.cards()[0]["state"] == "done"), self.r.cards()[0])


class CardsTest(RunnerBase):
    def test_each_card_carries_when_it_was_added(self):
        # S54: the page sorts the newest first by `added`, so every card must carry it.
        self.r.add("a.json", fixture("job-files", "good-example.json"))
        cards = self.r.cards()
        self.assertTrue(cards and all(isinstance(c.get("added"), (int, float)) for c in cards))


class GearNamesTest(RunnerBase):
    """S97 (0.2.40): the weapon and armour names, joined by row id and counted per layer (jobs en-0041 to en-0043).
    The invented export names 9 of the 12 invented weapon rows and holds 2 names no row uses."""

    def setUp(self):
        super().setUp()
        self.gear = mock.patch.dict(textdb.TEXT_SETS, {"weapon_names": (("item_dlc02", 9003),)})
        self.gear.start()
        weapons = sorted(self.link.weapons)
        entries = [{"ID": rid, "Text": "Corrow blade %d" % k} for k, rid in enumerate(weapons[:9])]
        entries += [{"ID": 9300000, "Text": "An unused blade"}, {"ID": 9300100, "Text": "Another unused blade"}]
        export = {"FmgWrappers": [{"ID": 9003, "Name": "Invented weapons", "Fmg": {"Entries": entries}}]}
        self.db.import_export(export, container="item_dlc02", language="engus", sha256="1" * 64)

    def tearDown(self):
        self.gear.stop()
        super().tearDown()

    def share_doc(self, name: str) -> dict:
        return json.loads((self.p.share / (name + ".json")).read_bytes())

    def test_the_weapon_rows_each_layer_names(self):
        self.run_job(job_bytes([
            {"op": "fetch_rows", "as": "weapons", "param": "EquipParamWeapon", "fields": ["id"]},
            {"op": "join_names", "as": "named", "rows": "weapons", "key": "id", "text": "weapon_names"},
            {"op": "filter", "as": "with_name", "rows": "named", "where": {"named": True}},
            {"op": "count", "as": "per_layer", "rows": "with_name", "by": ["layer"]},
            {"op": "write_share", "name": "weapon-names", "tables": ["per_layer"],
             "columns": {"per_layer": ["layer", "count"]}}]))
        doc = self.share_doc("weapon-names")
        self.assertEqual(sum(r[1] for r in doc["tables"][0]["rows"]), 9)
        self.assertNotIn("blade", json.dumps(doc))   # names stay in the workspace

    def test_the_names_no_weapon_row_uses(self):
        self.run_job(job_bytes([
            {"op": "fetch_rows", "as": "weapons", "param": "EquipParamWeapon", "fields": ["id"]},
            {"op": "count", "as": "rows_total", "rows": "weapons"},
            {"op": "unused_names", "as": "unused", "rows": "weapons", "key": "id", "text": "weapon_names"},
            {"op": "count", "as": "unused_per_layer", "rows": "unused", "by": ["layer"]},
            {"op": "write_share", "name": "gear-unused", "tables": ["rows_total", "unused_per_layer"],
             "columns": {"rows_total": ["count"], "unused_per_layer": ["layer", "count"]}}]))
        doc = self.share_doc("gear-unused")
        tables = {t["name"]: t["rows"] for t in doc["tables"]}
        self.assertEqual(tables["rows_total"], [[12]])
        self.assertEqual(sum(r[1] for r in tables["unused_per_layer"]), 2)
        self.assertNotIn("blade", json.dumps(doc))

