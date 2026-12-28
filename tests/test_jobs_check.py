"""The job check (build plan §4.6, §8.3): the design's example passes; each refusal from a fixture, with its exact
text; a value that is not identifier-shaped is never quoted; DP8's lineage (settled S18): only narrowed and
aggregate tables reach write_share, and filter's explicit list of ids."""

import _repo  # noqa: F401

import json
import os
import unittest

from datapiler import VERSION, fields, jobs

FIXTURES = os.path.join(_repo.ROOT, "tests", "fixtures", "job-files")
PLANTED = "Quillon Marrowgate"
OPS_LIST = "fetch_rows, check_fields, load_maps, read_placements, index_places, read_fights, read_flags, read_switches, read_asks, read_talks, list_talks, count_images, count_talks, count_voices, count_models, count_colours, count_speakers, list_talk_steps, list_talk_ways, list_movements, list_turnings, list_plays, read_map_tiles, check_map_tiles, check_game_tiles, unpack_game_file, join_names, unused_names, check_names, check_items, filter, count, distinct, write_local, write_share, make_map_overview, draw_heights, draw_floor, probe_exe"

# Each bad fixture gives exactly one refusal: (where, text).
EXPECTED = {
    "bad-not-json.json": ("(file)", "the file is not JSON"),
    "bad-not-object.json": ("(file)", "the file is not a JSON object"),
    "bad-too-deep.json": ("(file)", "the file nests deeper than 16 levels"),
    "bad-wrong-format.json": ("format", "not a format DataPiler reads (it reads datapiler-job/1)"),
    "bad-unknown-key.json": ("(top level)", "`colour` is not a key of a job (format, id, title, about, ops, needs)"),
    "bad-duplicate-key.json": ("(top level)", "a key is given twice"),
    "bad-unknown-op.json": ("ops[2].op", "`run_command` is not an operation DataPiler has (%s)" % OPS_LIST),
    "bad-unknown-argument.json": ("ops[0]", "`path` is not an argument of fetch_rows"),
    "bad-field-not-read.json": ("ops[3].fields[1]", "`teamName` is not a field DataPiler reads (ids and numbers only)"),
    "bad-unquoted-value.json": ("ops[0].fields[1]", "not a field DataPiler reads (ids and numbers only)"),
    "bad-path-name.json": ("ops[4].name", "not a file name (a-z, 0-9, _ and -, up to 64 characters) - never a path"),
    "bad-as-twice.json": ("ops[1].as", "`npc` is the name of an earlier table - each `as` is used once"),
    "bad-later-table.json": ("ops[1].rows", "`npc_named` is made by a later operation (ops[2]) - an operation reads "
                                            "only the tables made before it"),
    "bad-two-write-share.json": ("ops[5]", "a job writes one share file at most - ops[4] writes one already"),
    "bad-text-local-share.json": ("ops[4].columns.named_rows[1]", "`name` holds local text (the names) and never "
                                                                  "goes into a share file"),
    "bad-raw-share.json": ("ops[1].tables[0]", "`npc` comes straight from fetch_rows (ops[0]) - " + jobs.DP8_RULE),
    "bad-needs-newer.json": ("needs", "this job needs DataPiler 0.3 or newer; this is %s" % VERSION),
    "bad-extract-prefix.json": ("id", "`extract-roster`: ids starting `extract` are kept for Extract's own jobs"),
    "bad-load-all.json": ("ops[0].maps", "\"all\" cannot be loaded in 0.1: none of the allowed calls lists every map - "
                                         "name the maps by id"),
    "bad-where-type.json": ("ops[3].where.named", "`named` is a flag - compare it with true or false"),
    "bad-missing-title.json": ("title", "missing - a job has a title of 1 to 120 characters"),
    "bad-about-control.json": ("about", "must be 1 to 600 characters, with no control characters but the "
                                        "newline"),
}


def fixture(name: str) -> bytes:
    with open(os.path.join(FIXTURES, name), "rb") as f:
        return f.read()


def check(raw: bytes, **kw) -> jobs.Job:
    kw.setdefault("known_ids", ())
    kw.setdefault("share_names", {})
    return jobs.check(raw, **kw)


def refusals(raw: bytes, **kw) -> list:
    with unittest.TestCase().assertRaises(jobs.JobRefused) as cm:
        check(raw, **kw)
    return cm.exception.refusals


def example() -> dict:
    return json.loads(fixture("good-example.json"))


class ExampleTest(unittest.TestCase):
    def test_the_designs_example_passes(self):
        raw = fixture("good-example.json")
        job = check(raw)
        self.assertEqual(job.id, "en-0007-roster-counts")
        self.assertEqual(job.title, "Roster: named characters per team")
        self.assertEqual(len(job.sha256), 64)
        self.assertEqual(len(job.ops), 5)
        self.assertTrue(job.uses_link)
        self.assertEqual(job.maps, 0)
        self.assertEqual(job.share_name, "roster-counts")
        self.assertIsNone(job.needs)

    def test_every_op_passes(self):
        # probe_exe writes the job's one share file, as write_share does here: the R0 job is its own fixture (S98)
        job = check(fixture("good-every-op.json"))
        self.assertEqual(job.maps, 2)
        self.assertEqual(job.needs, "0.1")
        self.assertEqual([o["op"] for o in job.ops].count("count"), 2)
        # nor those that need a game folder and EldenNet's reader (test_index_places.py, test_game_tiles.py,
        # test_heights.py, test_read_fights.py, test_read_flags.py, test_read_switches.py, test_read_asks.py,
        # test_read_talks.py, test_list_talks.py, test_count_images.py,
        # test_counts.py, test_talk_steps.py, test_talk_ways.py, test_movements.py, test_turnings.py, test_check_items.py)
        self.assertEqual(set(o["op"] for o in job.ops) | {"probe_exe", "index_places", "check_game_tiles", "draw_heights",
                                                          "draw_floor", "read_fights", "read_flags", "read_switches", "read_talks",
                                                          "read_asks", "list_talks", "count_images", "count_talks",
                                                          "count_voices", "count_models", "count_colours", "count_speakers",
                                                          "list_talk_steps", "list_talk_ways", "list_movements", "list_turnings", "list_plays",
                                                          "check_items"}, set(jobs.OPS))

    def test_s98_the_r0_job_passes(self):
        job = check(fixture("good-probe-exe.json"))
        self.assertEqual(job.id, "en-0044-derive-r0")
        self.assertEqual(job.share_name, "derive-r0")
        self.assertEqual(job.needs, "0.2.41")
        self.assertFalse(job.uses_link)
        self.assertEqual(job.ops, ({"op": "probe_exe", "name": "derive-r0"},))

    def test_a_built_in_id_passes_only_as_built_in(self):
        doc = example()
        doc["id"] = "extract-character_rows"
        raw = json.dumps(doc).encode()
        self.assertEqual(check(raw, builtin=True).id, "extract-character_rows")
        self.assertEqual([r.where for r in refusals(raw)], ["id"])


def job(ops: list, jid: str = "test-0200-lineage") -> bytes:
    return json.dumps({"format": jobs.FORMAT, "id": jid, "title": "Lineage (invented)", "ops": ops}).encode()


NPC = {"op": "fetch_rows", "as": "npc", "param": "NpcParam", "fields": ["id", "nameId", "teamType"]}
JOIN = {"op": "join_names", "as": "npc_named", "rows": "npc", "key": "nameId", "text": "character_names"}
PLACED = {"op": "read_placements", "as": "placed", "maps": "all"}


def share(*tables: str, cols=None) -> dict:
    return {"op": "write_share", "name": "lineage", "tables": list(tables),
            "columns": {t: (cols or {}).get(t, ["teamType"] if t != "placed_x" else ["map"]) for t in tables}}


class LineageTest(unittest.TestCase):
    """DP8 (settled S18): raw tables, and filters and distincts of them, never reach write_share; the named rows, an
    explicit list of ids and a count do. The refusal names the operation and the rule."""

    def refused_at(self, ops: list) -> list:
        return [(r.where, r.text) for r in refusals(job(ops))]

    def test_what_is_refused(self):
        rule = jobs.DP8_RULE
        cases = [
            ([NPC, share("npc")], "`npc` comes straight from fetch_rows (ops[0])"),
            ([NPC, JOIN, share("npc_named")],
             "`npc_named` is join_names (ops[1]) of rows straight from fetch_rows (ops[0]): it keeps every row, named "
             "or not"),
            ([NPC, {"op": "filter", "as": "f", "rows": "npc", "where": {"teamType": {"ge": 6}}}, share("f")],
             "`f` is a filter (ops[1]) of rows straight from fetch_rows (ops[0]), never narrowed"),
            ([NPC, JOIN, {"op": "filter", "as": "f", "rows": "npc_named", "where": {"named": False}}, share("f")],
             "`f` is a filter (ops[2]) of rows straight from fetch_rows (ops[0]), never narrowed"),
            ([NPC, {"op": "filter", "as": "f", "rows": "npc", "where": {"id": {"in": [1, 2]}}}, share("f")],
             "`f` is a filter (ops[1]) of rows straight from fetch_rows (ops[0]), never narrowed"),
            ([NPC, {"op": "distinct", "as": "d", "rows": "npc", "by": ["teamType"]}, share("d")],
             "`d` is a distinct (ops[1]) of rows straight from fetch_rows (ops[0])"),
            ([NPC, {"op": "count", "as": "c", "rows": "npc", "by": ["id"]}, share("c", cols={"c": ["id", "count"]})],
             "`c` is a count (ops[1]) by `id`, the row id of rows straight from fetch_rows (ops[0]): one row per row "
             "id"),
            ([PLACED, {"op": "distinct", "as": "placed_x", "rows": "placed", "by": ["map"]}, share("placed_x")],
             "`placed_x` is a distinct (ops[1]) of rows straight from read_placements (ops[0])"),
            ([PLACED, share("placed", cols={"placed": ["map"]})],
             "`placed` comes straight from read_placements (ops[0])"),
            # P15: a count of a raw table by a column of other tables' ids is that column, with counts
            ([NPC, {"op": "count", "as": "c", "rows": "npc", "by": ["nameId"]},
              share("c", cols={"c": ["nameId", "count"]})],
             "`c` is a count (ops[1]) by `nameId`, a column of ids, of rows straight from fetch_rows (ops[0]): one row "
             "per id it holds"),
            ([NPC, {"op": "count", "as": "c", "rows": "npc", "by": ["teamType", "nameId"]},
              share("c", cols={"c": ["teamType", "count"]})],
             "`c` is a count (ops[1]) by `nameId`, a column of ids, of rows straight from fetch_rows (ops[0]): one row "
             "per id it holds"),
            ([NPC, JOIN, {"op": "count", "as": "c", "rows": "npc_named", "by": ["nameId"], "where": {"named": True}},
              share("c", cols={"c": ["nameId", "count"]})],
             "`c` is a count (ops[2]) by `nameId`, a column of ids, of rows straight from fetch_rows (ops[0]): one row "
             "per id it holds"),
            ([{"op": "fetch_rows", "as": "talk", "param": "TalkParam", "fields": ["msgId"]},
              {"op": "count", "as": "c", "rows": "talk", "by": ["msgId"]},
              {"op": "distinct", "as": "d", "rows": "c", "by": ["msgId"]}, share("d", cols={"d": ["msgId"]})],
             "`d` is a distinct (ops[2]) of rows straight from fetch_rows (ops[0])"),
            ([PLACED, {"op": "count", "as": "c", "rows": "placed", "by": ["map", "npcParamId", "talkId", "model"]},
              share("c", cols={"c": ["map", "count"]})],
             "`c` is a count (ops[1]) by `npcParamId`, a column of ids, of rows straight from read_placements "
             "(ops[0]): one row per id it holds"),
            ([PLACED, {"op": "count", "as": "c", "rows": "placed", "by": ["model"]},
              share("c", cols={"c": ["model", "count"]})],
             "`c` is a count (ops[1]) by `model`, a column of ids, of rows straight from read_placements (ops[0]): "
             "one row per id it holds"),
        ]
        for ops, how in cases:
            with self.subTest(how=how):
                got = self.refused_at(ops)
                self.assertEqual(got, [("ops[%d].tables[0]" % (len(ops) - 1), how + " - " + rule)])

    def test_what_passes(self):
        ok = [
            [NPC, {"op": "count", "as": "c", "rows": "npc", "by": ["teamType"]}, share("c")],
            [NPC, {"op": "count", "as": "c", "rows": "npc"}, share("c", cols={"c": ["count"]})],
            [NPC, JOIN, {"op": "filter", "as": "n", "rows": "npc_named", "where": {"named": True}}, share("n")],
            [NPC, JOIN, {"op": "filter", "as": "n", "rows": "npc_named", "where": {"named": {"eq": True}}}, share("n")],
            [NPC, JOIN, {"op": "filter", "as": "n", "rows": "npc_named", "where": {"named": {"ne": False}}},
             {"op": "distinct", "as": "d", "rows": "n", "by": ["teamType"]}, share("d")],
            [NPC, {"op": "filter", "as": "p", "rows": "npc", "ids": [9000001]},
             {"op": "filter", "as": "q", "rows": "p", "where": {"teamType": 1}}, share("q")],
            [NPC, {"op": "filter", "as": "p", "rows": "npc", "ids": [9000001]},
             {"op": "count", "as": "c", "rows": "p", "by": ["id"]}, share("c", cols={"c": ["id", "count"]})],
            [PLACED, {"op": "filter", "as": "p", "rows": "placed", "key": "npcParamId", "ids": [9000001]},
             share("p", cols={"p": ["map", "entityId"]})],
            [PLACED, {"op": "filter", "as": "p", "rows": "placed", "ids": [9001000]},
             share("p", cols={"p": ["map", "npcParamId"]})],
            # a count by columns that hold no ids, or by ids of rows already picked
            [PLACED, {"op": "count", "as": "c", "rows": "placed", "by": ["map"]},
             share("c", cols={"c": ["map", "count"]})],
            [NPC, JOIN, {"op": "filter", "as": "n", "rows": "npc_named", "where": {"named": True}},
             {"op": "count", "as": "c", "rows": "n", "by": ["nameId"]}, share("c", cols={"c": ["nameId", "count"]})],
            [PLACED, {"op": "filter", "as": "p", "rows": "placed", "key": "npcParamId", "ids": [9000001]},
             {"op": "count", "as": "c", "rows": "p", "by": ["talkId"]}, share("c", cols={"c": ["talkId", "count"]})],
        ]
        for ops in ok:
            with self.subTest(ops=[o["op"] for o in ops]):
                check(job(ops))

    def test_the_columns_of_ids_are_listed_for_every_param(self):
        """fields.REFERENCES names, for every param DataPiler reads, which of its fields hold other tables' ids (P15),
        and the placements' are their reference columns."""
        self.assertEqual(set(fields.REFERENCES), set(fields.PARAMS))
        for param, refs in fields.REFERENCES.items():
            for f in refs:
                self.assertEqual(fields.PARAMS[param].get(f), "int", (param, f))
                self.assertNotEqual(f, "id")
        self.assertEqual(set(jobs.PLACEMENT_REFERENCES) | {"map", "entityId"}, {c for c, _ in jobs.PLACEMENT_COLUMNS})
        j = check(job([NPC, PLACED, {"op": "write_local", "name": "x", "tables": ["npc", "placed"]}]))
        self.assertEqual(j.lineage["npc"].refs, ("nameId",))
        self.assertEqual(j.lineage["placed"].refs, ("npcParamId", "talkId", "model"))

    def test_the_lineage_on_the_job(self):
        j = check(fixture("good-picked.json"))
        got = {t: (lin.kind, lin.source, lin.id_col, lin.per_row) for t, lin in j.lineage.items()}
        self.assertEqual(got, {"npc": ("raw", 0, "id", True), "npc_named": ("raw", 0, "id", True),
                               "named_rows": ("narrowed", 0, "id", True), "picked": ("narrowed", 0, "id", True),
                               "placed": ("raw", 4, "entityId", True),
                               "placed_picked": ("narrowed", 4, "entityId", True)})
        # filter's `ids` without `key` picks by the row id, and the checked op says so
        self.assertEqual(j.ops[3]["key"], "id")
        self.assertEqual(j.ops[5]["key"], "npcParamId")

    def test_ids_rules(self):
        self.assertEqual(self.refused_at([NPC, {"op": "filter", "as": "f", "rows": "npc"}, share("f")])[0],
                         ("ops[1]", "a filter needs `where`, `ids`, `slots`, `speakers`, `maps` or more than one"))
        self.assertEqual(self.refused_at([NPC, {"op": "filter", "as": "f", "rows": "npc", "key": "id",
                                                "where": {"teamType": 1}},
                                          {"op": "count", "as": "c", "rows": "f"}, share("c", cols={"c": ["count"]})]),
                         [("ops[1].key", "`key` names the column `ids` picks by - give `ids` too")])
        self.assertEqual(self.refused_at([NPC, {"op": "filter", "as": "f", "rows": "npc", "key": "nameId",
                                                "ids": [1]}, {"op": "count", "as": "c", "rows": "f"},
                                          share("c", cols={"c": ["count"]})]),
                         [("ops[1].key", "`nameId` is not a column ids can pick npc's rows by (id)")])
        got = self.refused_at([NPC, {"op": "count", "as": "c", "rows": "npc", "by": ["teamType"]},
                               {"op": "filter", "as": "f", "rows": "c", "ids": [1]}, share("f")])
        self.assertEqual(got, [("ops[2].ids", "`c` has no row-id column to pick by (`id` from fetch_rows, `entityId` "
                                              "or `npcParamId` from read_placements and index_places) - a count or a distinct keeps "
                                              "none")])
        for bad, text in (([], "must be a list of 1 to 1,000 row ids (whole numbers)"),
                          (list(range(1001)), "must be a list of 1 to 1,000 row ids (whole numbers)"),
                          ("9000001", "must be a list of 1 to 1,000 row ids (whole numbers)")):
            got = self.refused_at([NPC, {"op": "filter", "as": "f", "rows": "npc", "ids": bad},
                                   {"op": "count", "as": "c", "rows": "f"}, share("c", cols={"c": ["count"]})])
            self.assertEqual(got, [("ops[1].ids", text)])
        got = self.refused_at([NPC, {"op": "filter", "as": "f", "rows": "npc", "ids": [1, "Quillon Marrowgate"]},
                               {"op": "count", "as": "c", "rows": "f"}, share("c", cols={"c": ["count"]})])
        self.assertEqual(got, [("ops[1].ids[1]", "not a row id (a whole number)")])

    def test_extracts_own_share_files_hold_counts_only(self):
        """Extract writes the workspace, and at most a counts-only summary share file: no id reaches it."""
        from datapiler import catalogue
        for r in catalogue.ROWS:
            if "devkit" in r.sources:                      # S101: how its texts compare, table by table (test_read_text)
                continue
            if "server" not in r.sources:
                self.assertEqual(r.goes_to, "workspace")
                continue
            with self.subTest(r.id):
                self.assertEqual(r.goes_to, "workspace+counts")
                ops = catalogue.ops_for(r.id)
                j = check(json.dumps({"format": jobs.FORMAT, "id": catalogue.job_id(r.id), "title": r.name,
                                      "ops": ops}).encode(), builtin=True)
                shares = [o for o in j.ops if o["op"] == "write_share"]
                self.assertLessEqual(len(shares), 1)
                for o in shares:
                    for t in o["tables"]:
                        self.assertEqual(j.lineage[t].kind, "aggregate", t)
                        self.assertEqual(o["columns"][t], ["count"], t)


class RefusalTest(unittest.TestCase):
    def test_every_bad_fixture_is_listed(self):
        bad = sorted(f for f in os.listdir(FIXTURES) if f.startswith("bad-"))
        self.assertEqual(bad, sorted(EXPECTED))

    def test_each_fixture_gives_its_one_refusal(self):
        for name, (where, text) in EXPECTED.items():
            with self.subTest(name):
                got = refusals(fixture(name))
                self.assertEqual([(r.where, r.text) for r in got], [(where, text)])

    def test_the_line_reads_place_then_rule(self):
        r = refusals(fixture("bad-field-not-read.json"))[0]
        self.assertEqual(r.line(),
                         "ops[3].fields[1]: `teamName` is not a field DataPiler reads (ids and numbers only)")
        self.assertEqual(r.op, 3)

    def test_too_large(self):
        raw = b"{" + b" " * jobs.MAX_BYTES + b"}"
        self.assertEqual([(r.where, r.text) for r in refusals(raw)], [("(file)", "the file is over 256 KB")])

    def test_empty(self):
        self.assertEqual([r.text for r in refusals(b"")], ["the file is empty"])

    def test_not_utf8_and_nan(self):
        self.assertEqual([r.text for r in refusals(b"\xff\xfe{}")], ["the file is not UTF-8 text"])
        doc = json.dumps(example()).replace('"named": true', '"named": NaN').encode()
        self.assertEqual([r.text for r in refusals(doc)], ["the file is not JSON"])

    def test_an_id_used_twice(self):
        got = refusals(fixture("good-example.json"), known_ids={"en-0007-roster-counts"})
        self.assertEqual([(r.where, r.text) for r in got],
                         [("id", "`en-0007-roster-counts` is the id of another job here - give this one its own id")])

    def test_reserved_ids(self):
        for jid, text in (("extract", "`extract`: ids starting `extract` are kept for Extract's own jobs"),
                          ("refused-0011aa", "`refused-0011aa`: ids starting `refused-` are kept for refused files")):
            doc = example()
            doc["id"] = jid
            self.assertEqual([r.text for r in refusals(json.dumps(doc).encode())], [text])

    def test_names_windows_keeps_for_devices(self):
        """An id names jobs/<id>/ and logs/jobs/<id>.log, a write's name share/<name>.json: on Windows "con" or
        "nul" there is a device, not a file."""
        for name in ("con", "prn", "aux", "nul", "com1", "lpt9"):
            with self.subTest(name=name):
                doc = example()
                doc["id"] = name
                self.assertEqual([(r.where, r.text) for r in refusals(json.dumps(doc).encode())],
                                 [("id", "`%s` is a name Windows keeps for a device - choose another id" % name)])
                doc = example()
                doc["ops"][4]["name"] = name
                self.assertEqual([(r.where, r.text) for r in refusals(json.dumps(doc).encode())],
                                 [("ops[4].name", "`%s` is a name Windows keeps for a device - choose another name"
                                   % name)])
        doc = example()
        doc["id"], doc["ops"][4]["name"] = "console", "con-counts"
        self.assertEqual(check(json.dumps(doc).encode()).share_name, "con-counts")

    def test_a_share_name_used_by_another_job(self):
        got = refusals(fixture("good-example.json"), share_names={"roster-counts": "test-0099-other"})
        self.assertEqual([(r.where, r.text) for r in got],
                         [("ops[4].name", "`roster-counts` is the share file of the job `test-0099-other` already")])
        self.assertEqual(check(fixture("good-example.json"),
                               share_names={"roster-counts": "en-0007-roster-counts"}).share_name, "roster-counts")

    def test_needs(self):
        for needs, ok in (("0.1", True), ("0.1.0", True), ("0.2", True), (VERSION, True), ("0.0.9", True), ("0.2.9999", False),
                          ("0.3", False), ("1.0", False)):
            doc = example()
            doc["needs"] = needs
            raw = json.dumps(doc).encode()
            if ok:
                self.assertEqual(check(raw).needs, needs)
            else:
                self.assertEqual([r.where for r in refusals(raw)], ["needs"])
        doc = example()
        doc["needs"] = "0.2-beta"
        self.assertEqual([r.text for r in refusals(json.dumps(doc).encode())],
                         ["must be a version such as 0.1 or 0.1.0"])

    def test_a_job_refers_to_its_own_table(self):
        doc = example()
        doc["ops"][3]["rows"] = "per_team"
        got = refusals(json.dumps(doc).encode())
        self.assertEqual([r.where for r in got], ["ops[3].rows"])

    def test_columns_of_the_wrong_type(self):
        doc = example()
        doc["ops"][2]["key"] = "named"
        self.assertEqual([r.where for r in refusals(json.dumps(doc).encode())], ["ops[2].key"])
        doc = example()
        doc["ops"][3]["by"] = ["name"]
        self.assertEqual([(r.where, r.text) for r in refusals(json.dumps(doc).encode())],
                         [("ops[3].by[0]", "`name` holds local text - `by` takes columns of whole numbers or flags")])

    def test_where_rules(self):
        cases = [({"teamType": {"ge": True}}, "ops[3].where.teamType.ge"),
                 ({"named": {"lt": 1}}, "ops[3].where.named.lt"),
                 ({"teamType": {"in": []}}, "ops[3].where.teamType.in"),
                 ({"teamType": {"between": 3}}, "ops[3].where.teamType"),
                 ({"name": 1}, "ops[3].where.name"),
                 ({}, "ops[3].where")]
        for where, place in cases:
            with self.subTest(place):
                doc = example()
                doc["ops"][3]["where"] = where
                self.assertEqual([r.where for r in refusals(json.dumps(doc).encode())], [place])

    def test_ids_rules(self):
        for ids, place in (([], "ops[0].ids"), ([1, "2"], "ops[0].ids[1]"), ([True], "ops[0].ids[0]"),
                           ({"from": 5, "to": 1}, "ops[0].ids"), ({"from": 1}, "ops[0].ids"),
                           ([2 ** 40], "ops[0].ids[0]")):
            with self.subTest(ids=ids):
                doc = example()
                doc["ops"][0]["ids"] = ids
                self.assertEqual([r.where for r in refusals(json.dumps(doc).encode())], [place])

    def test_many_refusals_at_once(self):
        doc = example()
        doc["colour"] = 1
        doc["ops"][0]["param"] = "ChrInvented"
        doc["ops"][4]["notes"] = ["not_a_label"]
        got = refusals(json.dumps(doc).encode())
        self.assertEqual([r.where for r in got], ["(top level)", "ops[0].param", "ops[4].notes[0]"])

    def test_the_count_of_refusals_is_capped(self):
        doc = example()
        doc["ops"] = [{"op": "frob%d" % i} for i in range(64)]
        got = refusals(json.dumps(doc).encode())
        self.assertLessEqual(len(got), 61)
        self.assertTrue(got[-1].text.startswith("and "))


class NeverQuotedTest(unittest.TestCase):
    """A value that is not identifier-shaped is never quoted, nor put in a place."""

    def test_planted_values_never_appear(self):
        values = [PLANTED, "../x", "a/b", "C:\\x", "Öskarvale-gate", "x" * 65, "with space", "semi;colon"]
        for v in values:
            doc = example()
            doc["id"] = v
            doc["format"] = jobs.FORMAT
            doc["ops"][0]["as"] = v
            doc["ops"][0]["param"] = v
            doc["ops"][0]["fields"] = ["id", v]
            doc["ops"][1]["op"] = v
            doc["ops"][2]["text"] = v
            doc["ops"][3]["where"] = {v: 1}
            doc["ops"][4]["name"] = v
            doc["ops"][4]["notes"] = [v]
            doc[v] = 1
            with self.subTest(v=v):
                got = refusals(json.dumps(doc).encode())
                self.assertGreater(len(got), 5)
                for r in got:
                    self.assertNotIn(v, r.text)
                    self.assertNotIn(v, r.where)

    def test_a_wrong_format_is_quoted_only_when_shaped(self):
        doc = example()
        doc["format"] = "job_one"
        self.assertEqual([r.text for r in refusals(json.dumps(doc).encode())],
                         ["`job_one` is not a format DataPiler reads (it reads datapiler-job/1)"])


class RefusedCardTest(unittest.TestCase):
    def test_the_refusal_carries_a_usable_id_and_title(self):
        with self.assertRaises(jobs.JobRefused) as cm:
            check(fixture("bad-field-not-read.json"))
        self.assertEqual(cm.exception.id, "en-0007-roster-counts")
        self.assertEqual(cm.exception.title, "Roster: named characters per team")
        self.assertTrue(cm.exception.format_ok)
        with self.assertRaises(jobs.JobRefused) as cm:
            check(fixture("good-example.json"), known_ids={"en-0007-roster-counts"})
        self.assertIsNone(cm.exception.id)


if __name__ == "__main__":
    unittest.main()


class BossOpsTest(unittest.TestCase):
    """0.2.3: unused_names (S47), map families (S45) and boss slots (S46)."""

    def refused_at(self, ops: list) -> list:
        return [(r.where, r.text) for r in refusals(job(ops))]

    def test_unused_names_is_narrowed_and_shareable(self):
        un = {"op": "unused_names", "as": "un", "rows": "npc", "key": "nameId", "text": "character_names"}
        j = check(job([NPC, un, share("un", cols={"un": ["nameId", "layer"]})]))
        self.assertEqual(j.lineage["un"].kind, "narrowed")
        self.assertEqual(jobs.columns_of(j)["un"], list(jobs.UNUSED_COLUMNS))
        self.assertEqual(self.refused_at([NPC, dict(un, text="goods_names"), share("un", cols={"un": ["nameId"]})])[0][0],
                         "ops[1].text")
        self.assertEqual(self.refused_at([NPC, dict(un, key="nope"), share("un", cols={"un": ["nameId"]})])[0][0],
                         "ops[1].key")

    def test_map_families(self):
        j = check(job([{"op": "load_maps", "maps": ["m10_*", "m11_00_00_00"]},
                       {"op": "read_placements", "as": "placed", "maps": ["m10_*"]},
                       {"op": "count", "as": "c", "rows": "placed"}, share("c", cols={"c": ["count"]})]))
        self.assertEqual((j.maps, j.map_families), (1, ("m10_*",)))
        self.assertEqual(jobs.preview(j)["reads"][0],
                         "loads the maps of m10_* and 1 map in Smithbox - its view changes, not its data")
        for bad in ("m1_*", "m10*", "m10_00_*", "*"):
            self.assertEqual(self.refused_at([{"op": "load_maps", "maps": [bad]}])[0][0], "ops[0].maps[0]")

    def test_boss_slots(self):
        slots = {"op": "filter", "as": "b", "rows": "placed", "slots": "boss"}
        j = check(job([PLACED, slots, share("b", cols={"b": ["map", "entityId", "npcParamId"]})]))
        self.assertEqual(j.lineage["b"].kind, "narrowed")
        self.assertIn("boss slot", jobs.preview(j)["computes"][0])
        self.assertEqual(self.refused_at([PLACED, dict(slots, slots="all"), share("b", cols={"b": ["map"]})])[0][0],
                         "ops[1].slots")
        self.assertEqual(self.refused_at([NPC, dict(slots, rows="npc"), share("b")])[0][0], "ops[1].slots")

    def test_dp40_characters_who_can_talk_and_by_map(self):
        cols = {"b": ["map", "entityId", "npcParamId", "talkId", "model"]}
        maps = ["m99_00_00_%02d" % n for n in range(10)]
        for pick, said in (({"speakers": True}, "that can talk"), ({"maps": maps[:2]}, "stand on m99_00_00_00 or m99_00_00_01")):
            f = dict({"op": "filter", "as": "b", "rows": "placed"}, **pick)
            j = check(job([PLACED, f, share("b", cols=cols)]))
            self.assertEqual(j.lineage["b"].kind, "narrowed")
            self.assertIn(said, jobs.preview(j)["computes"][0])
            self.assertIn("1,000 at most", jobs.preview(j)["computes"][0])
            key = "ops[1]." + next(iter(pick))
            self.assertEqual(self.refused_at([NPC, dict(f, rows="npc"), share("b")])[0][0], key)
            self.assertEqual(self.refused_at([PLACED, {"op": "distinct", "as": "d", "rows": "placed", "by": ["model"]},
                                              dict(f, rows="d"), share("b", cols={"b": ["model"]})])[0][0],
                             key.replace("1", "2"))
        by_map = {"op": "filter", "as": "b", "rows": "placed"}
        for bad in ([], "all", ["m99_*"], maps + ["m98_00_00_00"], maps[:1] * 2, [99000000], [["m99_00_00_00"]]):
            self.assertEqual(self.refused_at([PLACED, dict(by_map, maps=bad), share("b", cols=cols)])[0][0], "ops[1].maps")
        for bad in (False, 1, "yes", None):
            self.assertEqual(self.refused_at([PLACED, dict(by_map, speakers=bad), share("b", cols=cols)])[0][0],
                             "ops[1].speakers")

    def test_dp40_ten_maps_are_the_whole_job_s(self):
        maps = ["m99_00_00_%02d" % n for n in range(11)]
        ops = [PLACED, {"op": "filter", "as": "a", "rows": "placed", "maps": maps[:6]},
               {"op": "filter", "as": "b", "rows": "placed", "maps": maps[5:10]}]
        check(job([*ops, {"op": "write_local", "name": "x", "tables": ["a", "b"]}]))
        ops[2]["maps"] = maps[5:]
        got = self.refused_at([*ops, {"op": "write_local", "name": "x", "tables": ["a", "b"]}])
        self.assertEqual(got, [("ops[2].maps", "a job picks characters by 10 maps at most, all its filters together")])


class CheckFieldsTest(unittest.TestCase):
    """S67: check_fields names any field of a param DataPiler reads, never a value; its table may be shared."""

    CHECK = {"op": "check_fields", "as": "fc", "param": "WorldMapPointParam", "fields": ["posX", "areaNo", "iconId"]}

    def test_it_passes_and_its_table_may_be_shared(self):
        doc = job([self.CHECK, {"op": "write_share", "name": "map-fields", "tables": ["fc"],
                                "columns": {"fc": ["field", "present", "type"]}}])
        j = check(doc)
        self.assertEqual(j.lineage["fc"].kind, "aggregate")
        self.assertTrue(j.uses_link)
        self.assertEqual(jobs.columns_of(j)["fc"], [("field", "int"), ("present", "bool"), ("type", "int")])

    def test_its_refusals(self):
        bad = [dict(self.CHECK, param="ShopLineupParam"), dict(self.CHECK, fields=["pos X"]),
               dict(self.CHECK, fields=["posX", "posX"]), dict(self.CHECK, fields=["f%d" % k for k in range(33)]),
               dict(self.CHECK, fields=[])]
        wheres = [[r.where for r in refusals(job([o]))] for o in bad]
        self.assertEqual(wheres, [["ops[0].param"], ["ops[0].fields[0]"], ["ops[0].fields[1]"], ["ops[0].fields"],
                                  ["ops[0].fields"]])

    def test_fetch_rows_still_reads_only_the_listed_fields(self):
        o = {"op": "fetch_rows", "as": "pts", "param": "WorldMapPointParam", "fields": ["id", "textEnableFlagId1"]}
        self.assertEqual([r.where for r in refusals(job([o]))], ["ops[0].fields[1]"])
        self.assertTrue(check(job([dict(o, fields=["id"])])).uses_link)


class MapCoordsTest(unittest.TestCase):
    """DP21 (S69): a map table's rows may be shared whole with the label `map_coords`; nothing else is."""

    PTS = {"op": "fetch_rows", "as": "pts", "param": "WorldMapPointParam", "fields": ["id", "areaNo", "posX", "posZ"]}

    def share(self, table: str, notes: list) -> dict:
        return {"op": "write_share", "name": "map-coords", "tables": [table],
                "columns": {table: ["areaNo"]}, "notes": notes}

    def test_with_the_label(self):
        check(job([self.PTS, self.share("pts", ["map_coords"])]))
        flt = {"op": "filter", "as": "pts2", "rows": "pts", "where": {"areaNo": {"eq": 60}}}
        check(job([self.PTS, flt, self.share("pts2", ["map_coords", "vanilla_rows"])]))

    def test_without_it_or_for_other_tables(self):
        self.assertEqual([r.where for r in refusals(job([self.PTS, self.share("pts", [])]))], ["ops[1].tables[0]"])
        npc = dict(NPC, as_="x")
        self.assertEqual([r.where for r in refusals(job([NPC, {"op": "write_share", "name": "map-coords",
                                                               "tables": ["npc"], "columns": {"npc": ["teamType"]},
                                                               "notes": ["map_coords"]}]))], ["ops[1].tables[0]"])
        cnt = {"op": "distinct", "as": "areas", "rows": "pts", "by": ["areaNo"]}
        self.assertEqual([r.where for r in refusals(job([self.PTS, cnt, self.share("areas", ["map_coords"])]))],
                         ["ops[2].tables[0]"])

    def test_the_verified_fields(self):
        from datapiler import fields
        self.assertEqual(len(fields.PARAMS["WorldMapPointParam"]), 33)
        self.assertEqual(fields.PARAMS["WorldMapPieceParam"]["openTravelAreaLeft"], "number")
        self.assertIn("textId", fields.REFERENCES["WorldMapPlaceNameParam"])
        self.assertEqual(set(fields.MAP_PARAMS), {"BonfireWarpParam", "WorldMapPointParam", "WorldMapPlaceNameParam",
                                                  "WorldMapPieceParam", "WorldMapLegacyConvParam", "MapNameTexParam",
                                                  "MapNameTexParam_m61", "MapPieceTexParam", "MapPieceTexParam_m61",
                                                  "MapGridCreateHeightLimitInfo", "WeatherLotTexParam",
                                                  "WeatherLotTexParam_m61", "MimicryEstablishmentTexParam",
                                                  "MimicryEstablishmentTexParam_m61",   # S89
                                                  "BonfireWarpSubCategoryParam", "BonfireWarpTabParam"})   # S116


class KeyLayoutTest(unittest.TestCase):
    """DP37 (S99): the key-assignment tables' rows may be shared whole with the label `key_layout`, their fields read
    after a check in the same job (DP24); each research label lets only its own params' rows through. The field names
    are invented."""

    CHECK = {"op": "check_fields", "as": "kc", "param": "KeyAssignParam", "fields": ["padSlot", "keySlot"]}
    KEYS = {"op": "fetch_rows", "as": "keys", "param": "KeyAssignParam", "fields": ["id", "padSlot", "keySlot"]}
    MENU_CHECK = {"op": "check_fields", "as": "mc", "param": "KeyAssignMenuItemParam", "fields": ["slotGroup"]}
    MENU = {"op": "fetch_rows", "as": "menu", "param": "KeyAssignMenuItemParam", "fields": ["id", "slotGroup"]}
    PTS = MapCoordsTest.PTS

    @staticmethod
    def share(tables: list, notes: list) -> dict:
        cols = {"kc": ["field", "present", "type"], "mc": ["field", "present", "type"],
                "keys": ["id", "padSlot", "keySlot"], "keys2": ["id", "padSlot"], "menu": ["id", "slotGroup"],
                "pts": ["id", "areaNo"], "npc": ["id", "teamType"]}
        return {"op": "write_share", "name": "key-layout", "tables": tables,
                "columns": {t: cols[t] for t in tables}, "notes": notes}

    def test_the_key_params_read_by_row_id_alone(self):
        self.assertEqual(fields.KEY_PARAMS, ("KeyAssignParam", "KeyAssignParam_TypeA", "KeyAssignParam_TypeB",
                                             "KeyAssignParam_TypeC", "KeyAssignMenuItemParam"))
        for p in fields.KEY_PARAMS:
            with self.subTest(p):
                self.assertEqual(fields.PARAMS[p], {"id": "int"})       # no field listed from Smithbox's (O48)
                self.assertEqual(fields.REFERENCES[p], ())
        self.assertIn("key_layout", jobs.guard.LABELS)
        self.assertEqual(jobs.RESEARCH_LABELS, {"map_coords": fields.MAP_PARAMS, "key_layout": fields.KEY_PARAMS})
        self.assertTrue(set(jobs.RESEARCH_LABELS) <= set(jobs.guard.LABELS))
        self.assertFalse(set(fields.KEY_PARAMS) & set(fields.MAP_PARAMS))

    def test_with_the_label(self):
        j = check(job([self.CHECK, self.MENU_CHECK, self.KEYS, self.MENU,
                       self.share(["kc", "mc", "keys", "menu"], ["key_layout", "vanilla_rows"])]))
        self.assertEqual(j.lineage["keys"].kind, "raw")
        self.assertEqual(jobs.columns_of(j)["keys"], [("id", "int"), ("padSlot", "number"), ("keySlot", "number")])
        flt = {"op": "filter", "as": "keys2", "rows": "keys", "where": {"padSlot": {"ge": 0}}}
        check(job([self.CHECK, self.KEYS, flt, self.share(["keys2"], ["key_layout"])]))
        for p in ("KeyAssignParam_TypeA", "KeyAssignParam_TypeB", "KeyAssignParam_TypeC"):   # the typed tables too
            with self.subTest(p):
                check(job([dict(self.CHECK, param=p), dict(self.KEYS, param=p), self.share(["kc", "keys"],
                                                                                         ["key_layout"])]))

    def test_without_it_dp8_refuses_them(self):
        for notes in ([], ["vanilla_rows", "summary"]):
            with self.subTest(notes=notes):
                got = refusals(job([self.CHECK, self.MENU_CHECK, self.KEYS, self.MENU,
                                    self.share(["kc", "mc", "keys", "menu"], notes)]))
                self.assertEqual([r.where for r in got], ["ops[4].tables[2]", "ops[4].tables[3]"])
                self.assertEqual(got[0].text, "`keys` comes straight from fetch_rows (ops[2]) - " + jobs.DP8_RULE)

    def test_a_count_or_distinct_of_them_keeps_dp8(self):
        # by the row id, as the fields' types are known only at run time (a count by "number" columns is refused)
        cnt = {"op": "count", "as": "per_id", "rows": "keys", "by": ["id"]}
        dst = {"op": "distinct", "as": "ids", "rows": "keys", "by": ["id"]}
        for op in (cnt, dst):
            with self.subTest(op=op["op"]):
                doc = job([self.CHECK, self.KEYS, op,
                           {"op": "write_share", "name": "key-layout", "tables": [op["as"]],
                            "columns": {op["as"]: ["id"]}, "notes": ["key_layout"]}])
                self.assertEqual([r.where for r in refusals(doc)], ["ops[3].tables[0]"])

    def test_each_label_lets_only_its_own_params_through(self):
        # key_layout never lets a map table's rows through, nor NpcParam's
        self.assertEqual([r.where for r in refusals(job([self.PTS, self.share(["pts"], ["key_layout"])]))],
                         ["ops[1].tables[0]"])
        npc = {"op": "fetch_rows", "as": "npc", "param": "NpcParam", "fields": ["id", "teamType"]}
        self.assertEqual([r.where for r in refusals(job([npc, self.share(["npc"], ["key_layout"])]))],
                         ["ops[1].tables[0]"])
        # map_coords never lets the key tables' rows through
        got = refusals(job([self.CHECK, self.MENU_CHECK, self.KEYS, self.MENU,
                            self.share(["kc", "mc", "keys", "menu"], ["map_coords"])]))
        self.assertEqual([r.where for r in got], ["ops[4].tables[2]", "ops[4].tables[3]"])
        # with both labels, each table passes by its own; NpcParam still keeps DP8
        check(job([self.PTS, self.CHECK, self.KEYS, self.share(["pts", "kc", "keys"], ["map_coords", "key_layout"])]))
        got = refusals(job([self.PTS, self.CHECK, self.KEYS, npc,
                            self.share(["pts", "kc", "keys", "npc"], ["key_layout", "map_coords"])]))
        self.assertEqual([r.where for r in got], ["ops[4].tables[3]"])

    def test_research_params(self):
        self.assertEqual(jobs.research_params(["key_layout"]), frozenset(fields.KEY_PARAMS))
        self.assertEqual(jobs.research_params(["map_coords", "vanilla_rows"]), frozenset(fields.MAP_PARAMS))
        self.assertEqual(jobs.research_params(["map_coords", "key_layout"]),
                         frozenset(fields.MAP_PARAMS + fields.KEY_PARAMS))
        for notes in (None, [], ["vanilla_rows", "summary"], "key_layout", [["key_layout"]], [7], {"key_layout": 1}):
            with self.subTest(notes=notes):
                self.assertEqual(jobs.research_params(notes), frozenset())

    def test_their_fields_still_need_the_same_job_check(self):
        self.assertEqual([r.where for r in refusals(job([self.KEYS]))], ["ops[0].fields[1]", "ops[0].fields[2]"])
        self.assertEqual([r.where for r in refusals(job([self.MENU_CHECK, self.KEYS]))],
                         ["ops[1].fields[1]", "ops[1].fields[2]"])
        self.assertTrue(check(job([dict(self.KEYS, fields=["id"])])).uses_link)

    def test_the_fixture(self):
        j = check(fixture("good-key-layout.json"))              # the schema takes it too (test_schema)
        self.assertEqual((j.id, j.needs, j.share_name), ("test-0099-key-layout", "0.2.42", "key-layout-test"))
        self.assertEqual([j.lineage[t].kind for t in ("kc_keys", "kc_menu", "keys", "menu")],
                         ["aggregate", "aggregate", "raw", "raw"])


class SameJobCheckTest(unittest.TestCase):
    """DP24 (S72): fetch_rows may name a field DataPiler does not list yet when an earlier check_fields of the same
    job names it for the same param."""

    def test_after_a_check_of_the_same_param(self):
        chk = {"op": "check_fields", "as": "fc", "param": "MapNameTexParam", "fields": ["srcR", "mapNameId"]}
        rd = {"op": "fetch_rows", "as": "tex", "param": "MapNameTexParam", "fields": ["id", "srcR", "mapNameId"]}
        j = check(job([chk, rd]))
        self.assertIn("mapNameId", j.lineage["tex"].refs)      # an unlisted field counts as one holding ids
        self.assertEqual(jobs.columns_of(j)["tex"], [("id", "int"), ("srcR", "number"), ("mapNameId", "number")])

    def test_refused_without_one_or_for_another_param_or_after(self):
        chk = {"op": "check_fields", "as": "fc", "param": "MapPieceTexParam", "fields": ["srcR"]}
        rd = {"op": "fetch_rows", "as": "tex", "param": "MapNameTexParam", "fields": ["id", "srcR"]}
        self.assertEqual([r.where for r in refusals(job([rd]))], ["ops[0].fields[1]"])
        self.assertEqual([r.where for r in refusals(job([chk, rd]))], ["ops[1].fields[1]"])
        chk2 = dict(chk, param="MapNameTexParam")
        self.assertEqual([r.where for r in refusals(job([rd, chk2]))], ["ops[0].fields[1]"])



class AboutTest(unittest.TestCase):
    """S95 (DP34): `about`, optional, plain text of 1 to 600 characters with no control character but the newline;
    refused like the title, its value never quoted."""

    def with_about(self, about) -> bytes:
        doc = example()
        doc["about"] = about
        doc["needs"] = "0.2.39"
        return json.dumps(doc).encode()

    def test_taken(self):
        for about in ("x", "Two lines:\nthe second one.", "x" * jobs.MAX_ABOUT, "Ünïcode and § kept (WHY§93)",
                      "<b>not markup</b> & no entity"):
            with self.subTest(about=about[:20]):
                self.assertEqual(check(self.with_about(about)).about, about)
        self.assertIsNone(check(fixture("good-example.json")).about)
        self.assertEqual(jobs.TOP_KEYS["about"], False)

    def test_refused_naming_the_rule(self):
        rule = "must be 1 to 600 characters, with no control characters but the newline"
        self.assertEqual(jobs.ABOUT_RULE, rule)
        for about in ("", "x" * (jobs.MAX_ABOUT + 1), "a\tb", "a\r\nb", "a\x00b", "a\x1bb", "a\x7fb", "a\x85b",
                      "a\x9fb", 7, None, True, ["a list"], {"an": "object"}):
            with self.subTest(about=repr(about)[:20]):
                got = refusals(self.with_about(about))
                self.assertEqual([(r.where, r.text, r.op) for r in got], [("about", rule, None)])

    def test_never_quoted(self):
        for v in (PLANTED + "\t", PLANTED * 40):                 # a tab; 720 characters
            got = refusals(self.with_about(v))
            self.assertEqual(len(got), 1)
            self.assertNotIn(PLANTED, got[0].text + got[0].where)

    def test_a_refused_about_leaves_the_rest_checked(self):
        doc = json.loads(self.with_about("a\tb"))
        doc["colour"] = 1
        got = refusals(json.dumps(doc).encode())
        self.assertEqual([r.where for r in got], ["(top level)", "about"])
        self.assertEqual(got[0].text, "`colour` is not a key of a job (format, id, title, about, ops, needs)")

    def test_the_fixture(self):
        j = check(fixture("good-about.json"))
        self.assertEqual((j.id, j.needs, len(j.ops)), ("test-0005-about", "0.2.39", 40))
        self.assertIn("\n", j.about)


class GearNamesTest(unittest.TestCase):
    """S97 (0.2.40): weapons and armour by row id, and their name sets."""

    WEAPONS = {"op": "fetch_rows", "as": "w", "param": "EquipParamWeapon", "fields": ["id"]}
    ARMOUR = {"op": "fetch_rows", "as": "a", "param": "EquipParamProtector", "fields": ["id"]}

    def test_the_gear_params_and_their_name_sets_pass(self):
        for rows, text in ((self.WEAPONS, "weapon_names"), (self.ARMOUR, "protector_names")):
            with self.subTest(text=text):
                check(job([rows,
                           {"op": "join_names", "as": "n", "rows": rows["as"], "key": "id", "text": text},
                           {"op": "filter", "as": "f", "rows": "n", "where": {"named": True}},
                           {"op": "count", "as": "c", "rows": "f", "by": ["layer"]},
                           share("c", cols={"c": ["layer", "count"]})]))

    def test_a_gear_field_other_than_the_row_id_is_refused(self):
        refused = refusals(job([{"op": "fetch_rows", "as": "w", "param": "EquipParamWeapon",
                                 "fields": ["id", "weight"]}]))
        self.assertTrue(any(r.where.startswith("ops[0].fields") for r in refused), refused)

    def test_a_name_set_datapiler_does_not_have_is_refused(self):
        refused = refusals(job([self.WEAPONS,
                                {"op": "join_names", "as": "n", "rows": "w", "key": "id", "text": "goods_names"}]))
        self.assertTrue(any(r.where == "ops[1].text" for r in refused), refused)

