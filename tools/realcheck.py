"""A job as the owner's PC runs it, before a release: DataPiler's own runner and helper process with EldenNet's reader
as compiled, on an invented game. The tests' stand-in answers in the reader's place, so it can't show a call that the real
one refuses; that is what this is for (0.2.54 failed so).

    python3 tools/realcheck.py --eldennet CHECKOUT --library CHECKOUT/build/devkit/en-dk-tested.so JOB.json...

The library is the one that EldenNet's own tests build: it takes an invented game's archives. The game is written with
the writers of EldenNet's `devkit/tests/library_test.py`: three map sheets that fill a part of their frame, ground in
both open worlds, eight caves and ten castles, and one more map where scripts switch the first two characters that a job
names, by a number of their own and by a group's, one script sets the first flag that a job names once another is set, and
talks set and clear the first two flags and set that other one, those that a job names among them. It has 300 icons and 225
characters' packs of images, two scripts that say lines, with three recordings to them, one of which isn't there, and a
model for every other of 420 characters, one of them damaged. Smithbox's rows come
from the tests' stand-in: one for each map that a job puts on a sheet, or characters and finds with invented names, where a
job asks about names. Every other name that it asks about holds the words asked for. What reads on several threads does so
on as many as DataPiler takes by itself on this PC. It prints the job's log, its pictures' sizes and its share files' rows,
and ends with 1 when a job fails. Linux only."""

import argparse
import importlib.util
import json
import random
import re
import struct
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SHEETS = ((0, range(8, 24), range(22, 34)), (1, range(8, 20), range(24, 34)), (10, range(9, 20), range(23, 33)))
OTHERS = (*("m%d_00" % n for n in (10, 11, 14, 16, 18, 20, 21, 22, 28)), "m21_01",
          *("m12_%02d" % n for n in (2, 3, 4, 5, 7, 8, 9)))      # as m12_01, the writers' own
CROWD = 1200                             # others there, with room for groups, as nearly all characters of the game have it
LONGEST = 200                            # seconds for one job
TABLE = re.compile(r"t_dp\d+[a-z]?")      # `t_places` and `said` were in the game's own names, and cost the owner a run each


def writers(checkout: Path):
    spec = importlib.util.spec_from_file_location("library_test", checkout / "devkit" / "tests" / "library_test.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_game(w, folder: Path, characters: list[int], flags: list[int], named: list[int], people: list[int],
               bodies: list[int], movements: list[int]) -> None:
    h, rng = w.helpers(), random.Random(3)
    key = h.pair(rng)
    files = {**w.LAND, **w.CAVE_FILES, **{p.replace("m60", "m61"): c for p, c in w.LAND.items()}}
    for other in OTHERS:
        files.update({p.replace("m12_01", other).replace("/m12/", "/%s/" % other[:3]): c
                      for p, c in w.CAVE_FILES.items()})
    files = {p: h.binder([("a.flver", c)]) if ".mapbnd" in p else c for p, c in files.items()}
    picture = w.tile([rng.choice((0x07E0, 0x8410, 0x39E7)) for _ in range(64 * 64)], 64)
    masks, tiles = [], []
    for sheet, columns, rows in SHEETS:
        places = [(0, c, r, 1, 0) for c in columns for r in rows] + [(0, 0, 0, 1, 0)] * (sheet == 0)
        masks.append(("x\\MENU_MapTile_M%02d.mtmsk" % sheet, w.masks_of(places)))
        tiles += [("x\\MENU_MapTile_M%02d_L0_%02d_%02d_00000000.tpf.dcx" % (sheet, c, r), picture)
                  for _, c, r, _, _ in places]
    files["/menu/71_maptile.mtmskbnd.dcx"] = h.binder(masks)
    files["/menu/71_maptile.tpfbhd"], files["/menu/71_maptile.tpfbdt"] = w.split_binder(tiles)
    files["/menu/hi/00_solo.tpfbhd"], files["/menu/hi/00_solo.tpfbdt"] = w.split_binder(
        [("x\\MENU_Knowledge_%05d.tpf.dcx" % k, w.tile(w.FIRST * (1 + k % 3), 4)) for k in range(300)])
    for k in range(0, 9000, 40):
        files["/chr/c%04d_%s.texbnd.dcx" % (k, "hl"[k // 40 % 2])] = h.binder([("c%04d.tpf" % k, w.tile(w.SECOND))])
    model = w.level((0, 0), (1, 1), 1)
    files.update({"/chr/c%04d.chrbnd.dcx" % k: h.binder([("c%04d.flver" % k, model[:60] if k == 40 else model)])
                  for k in range(0, 8400, 40)})
    files.update(w.VOICE_FILES)
    # The spoken texts are the menus' second table: 5000 to 5003, two of which those recordings have
    files["/msg/engus/menu.msgbnd.dcx"] = h.binder([("A.fmg", h.text_table(["Marrow"] * 9)),
                                                    ("B.fmg", h.text_table(["Oxlip"] * 4, 5_000))])
    says = [n for n in people if n > 9999] or [712_000_010]                 # no map's file has the others
    files["/script/talk/m12_09_00_00.talkesdbnd.dcx"] = h.binder(
        [("t%09d.esd" % n, w.talk_script(w.SPEAKS if k == 0 else w.SPEAKS_TOO)) for k, n in enumerate(says)])
    first, second = (*characters, 1, 2)[:2]
    stands = [(2, 0, 12_080_700, (first, 0), (0, 0, 0), (0, 0, 0), w.GROUPS),
              (2, 0, 0, (second, 0), (0, 0, 0), (0, 0, 0), w.GROUPS),
              *[(2, 0, 0, (4, 0), (0, 0, 0), (0, 0, 0), w.NONE8)] * CROWD]
    files["/map/mapstudio/m13_00_00_00.msb.dcx"] = w.placement(["c1230"], stands)
    first, second = (*flags, 5, 6)[:2]
    asks = (62, [(1003, 2, struct.pack("<BBBxI", 1, 1, 0, 3_443)), (2003, 66, struct.pack("<III", 0, first, 1))], [])
    files["/event/m13_00_00_00.emevd.dcx"] = w.script([
        (0, [*w.SWITCHING[0][1], (2000, 0, struct.pack("<2I", 0, 62)), (2000, 0, struct.pack("<2I", 0, 63))], []),
        *w.SWITCHING[1:], asks,
        # and one of them plays a movement that is asked about, plays another, and turns to somebody without one
        (63, [(2003, 18, struct.pack("<Ii3Bx", 12_080_700, (*movements, 90_100)[0], 0, 0, 0)),
              (2003, 18, struct.pack("<Ii3Bx", 12_080_700, 90_101, 0, 0, 0)),
              (2004, 14, struct.pack("<IIiB3x", 12_080_700, 10_000, -1, 1))], [])])
    if bodies and movements:                                # the first body has the first two, the second one as another
        own, more = (*movements, movements[0])[:2]
        files["/chr/c%04d.anibnd.dcx" % bodies[0]] = h.binder([
            ("x\\a%03d_%06d.hkx" % divmod(n, 1_000_000), w.movement(31 * (k + 1))) for k, n in enumerate((own, more))] + [
                # and three more turn it: two on the spot that do the same, and one that goes away meanwhile
                ("x\\a000_060100.hkx", w.way(90, 0, 1)), ("x\\a023_060100.hkx", w.way(90, 0, 1)), ("x\\a000_060101.hkx", w.way(-90, 3, 1))])
        files["/chr/c%04d.anibnd.dcx" % bodies[-1]] = h.binder([
            ("x\\a%02d.tae" % (own // 1_000_000), w.movement_table([(own % 1_000_000, 1, 0, own % 1_000_000 + 1)])),
            ("x\\a%03d_%06d.hkx" % divmod(own + 1, 1_000_000), w.way(-180, 0.25, 2))])
    talks = [w.talk_script([([(w.is_set(3_443), 1), (w.is_set(3_473), 2), (w.plain(1), 3)], []),
                            ([(w.is_set(3_453), 3), (w.plain(1), 2)], []), ([], [w.set_flag(first, 1)]), ([], [])]),
             w.talk_script([([(w.is_set(3_443), 1), (w.plain(1), 2)], []), ([], [w.set_flag(3_443, 1)]),
                            ([], [w.set_flag(second, 0)])])]
    # the first is no map's; a talk that many maps share lies there alone
    for name, numbers in (("m00_00_00_00", (1000,)), ("m13_00_00_00", (712_000_001, 712_000_002, *named)),
                          ("m14_00_00_00", (712_000_001, 712_000_002, *named))):
        files["/script/talk/%s.talkesdbnd.dcx" % name] = h.binder([("t%09d.esd" % n, talks[n % 2]) for n in numbers if
                                                                   name[1:3] == "00" or n != 1000])
    index, data = h.archive(rng, files, key)
    (folder / "invented.bhd").write_bytes(index)
    (folder / "invented.bdt").write_bytes(data)
    (folder / "eldenring.exe").write_bytes(h.executable(h.der(key[0])))


def talk_sheet(w, job: dict) -> dict[int, dict]:
    """The rows of the talk sheet that the writers' two scripts say, and 10,000 that nobody says; none where no job asks."""
    if not any(o["op"] in ("count_talks", "count_voices", "count_speakers", "list_talk_steps", "list_talk_ways") for o in job["ops"]):
        return {}
    said = {row: (row, voice, row if second else 0, second) for row, voice, second in w.LINES}
    rows = {**{k * 10: (k * 10, k * 10, 0, 0) for k in range(1_000, 11_000)}, **said}
    others = {f for o in job["ops"] if o.get("param") == "TalkParam" for f in o["fields"][o["op"] == "fetch_rows":]}
    return {row: {**dict.fromkeys(others, 0), **dict(zip(("msgId", "voiceId", "msgId_female", "voiceId_female"), four))}
            for row, four in rows.items()}


def named_rows(db, job: dict) -> dict[str, dict[int, dict]]:
    """Imports invented names, and gives the rows by table that a job's questions about names need: `check_names` for the
    characters' own (`NpcParam`), `check_items` for what is found on the maps. Empty where it asks nothing of the kind."""
    ops, found = job["ops"], {}
    asked = [q for o in ops if o["op"] == "check_names" and o["text"] == "character_names" for q in o["questions"]]
    items = [q for o in ops if o["op"] == "check_items" for q in o["questions"]]
    if not asked and not items:
        return found
    names = {9_000 + n: "Fennow %d" % n for n in range(40)}
    for n, q in enumerate(asked):
        names.setdefault(q["id"], " ".join(q["words"]).title() if n % 2 == 0 else "Oxlip %d" % n)
    db.import_export({"Name": "item", "FmgWrappers": [{"Name": "Invented", "ID": 9001, "Fmg": {
        "Name": "Invented", "Entries": [{"ID": i, "Text": t} for i, t in sorted(names.items())]}}]},
        container="item", language="engus", sha256="1" * 64)
    npc = {f for o in ops if o["op"] == "fetch_rows" and o["param"] == "NpcParam" for f in o["fields"][1:]}
    found["NpcParam"] = {n: dict(dict.fromkeys(npc, n % 3), nameId=i) for n, i in enumerate(sorted(names) * 8)}
    if "teamType" in npc:                               # and unnamed ones by the thousand, as the game has: two of each kind
        found["NpcParam"].update({i: dict(dict.fromkeys(npc, 0), teamType=6 + i % 2) for k in range(4000, 4400)
                                  for i in (k * 10_000, k * 10_000 + 11)})
    if items:
        db.import_tables({10: {9_100 + n: " ".join(q["words"]).title() if n % 2 == 0 else "Quillon %d" % n
                               for n, q in enumerate(items)}},
                         container="item_dlc02", language="engus", sha256="1" * 64, skipped=0)
        lots = {f for o in ops if o["op"] == "fetch_rows" and o["param"] == "ItemLotParam_map" for f in o["fields"][1:]}
        found["ItemLotParam_map"] = {n: dict(dict.fromkeys(lots, 0), getItemFlagId=q.get("flag", 0),
                                             lotItemId01=9_100 + n, lotItemCategory01=1) for n, q in enumerate(items)}
        found["ItemLotParam_map"].update({500 + n: dict.fromkeys(lots, 0) for n in range(200)})      # and empty ones
    return found


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--eldennet", type=Path, required=True)
    p.add_argument("--library", type=Path, required=True)
    p.add_argument("jobs", nargs="+", type=Path)
    a = p.parse_args()
    for path in a.jobs:
        for name in (t for o in json.loads(path.read_bytes())["ops"] for t in o.get("tables", ())):
            if not TABLE.fullmatch(name):
                print("%s: a share table called `%s`. Call it t_dp and the decision's number: the owner's game has names that "
                      "no invented one shows, and a word in one of them fails the job there." % (path.name, name))
                return 1
    sys.path.insert(0, str(ROOT / "tests"))
    import _repo  # noqa: F401
    import test_heights
    import test_runner
    from datapiler import devkit_text, hardware, link, logbook, textures

    class RealReader(test_heights.HeightsTest):
        def __init__(self, path: Path):
            super().__init__()
            self.path = path

        def helper(self) -> list[str]:
            return [sys.executable, "-I", str(devkit_text.HELPER)]

        def wait(self, done, *_args, **_kwargs) -> bool:
            end = time.monotonic() + LONGEST
            while time.monotonic() < end:
                if done():
                    return True
                if any(c["state"] == "failed" for c in self.r.cards()):
                    return False
                time.sleep(0.1)
            return False

        def runTest(self):
            w = writers(a.eldennet)
            named, flags, talks = ([n for o in json.loads(self.path.read_bytes())["ops"] for n in o.get(k, ())]
                                   for k in ("characters", "flags", "talks"))
            people = [t for o in json.loads(self.path.read_bytes())["ops"] for x in o.get("people", ()) for t in x]
            bodies, moves = ([n for o in json.loads(self.path.read_bytes())["ops"] for n in o.get(k, ())]
                             for k in ("bodies", "movements"))
            write_game(w, self.game_dir, named, flags, talks, sorted(set(people)), bodies, moves)
            self.put_library(body=a.library.read_bytes())
            raw = self.path.read_bytes()
            job = json.loads(raw)
            puts = [(61 if o["sheet"] == 10 else 60, link.map_key(m)) for o in job["ops"] if o["op"] == "draw_heights"
                    for m in o.get("maps", ())]
            rows = [r for area, n in puts for r in test_heights.rows(
                ((n // 1_000_000, n // 10_000 % 100, n // 100 % 100), (0, 0, 0), (area, 41, 38), (0, 100, 0)))]
            self.r.work = lambda: (hardware.AUTO, hardware.AUTO)
            given, types = named_rows(self.db, job), self.link.field_types
            sheet = talk_sheet(w, job)
            given.update({"TalkParam": sheet} if sheet else {})
            for o in job["ops"]:                                 # a table read by its rows' numbers has those, and others
                if o["op"] == "fetch_rows" and o["param"] not in given and isinstance(o.get("ids"), list):
                    given[o["param"]] = {n: dict.fromkeys(o["fields"][1:], n % 3) for n in (*o["ids"], *range(1, 400))}
            _, seq = logbook.lines_after(0, limit=0)
            with mock.patch.object(self.r, "_devkit_told", lambda: True), self.with_rows(*rows), \
                 mock.patch.object(test_runner, "wait_for", self.wait):
                if given:                                        # its own tables in place of a map's rows for every one
                    self.link._table = lambda param: given.get(param, {})
                    self.link.field_types = lambda param: (dict.fromkeys(next(iter(given[param].values())), "s32")
                                                           if param in given else types(param))
                try:
                    self.run_job(raw)
                finally:
                    print("\n".join(line["msg"] for line in logbook.lines_after(seq, limit=2000)[0]))
            for picture in sorted((self.p.local / job["id"]).glob("*.png")):
                wide, high, _ = textures.png_decode(picture.read_bytes())
                print("%s: %d by %d" % (picture.name, wide, high))
            for file in sorted(self.p.share.glob("*.json")):
                for table in json.loads(file.read_text("utf-8"))["tables"]:
                    print(file.name, table["name"], len(table["rows"]), "rows", *table["rows"][:5], sep="\n  ")

    result = unittest.TextTestRunner().run(unittest.TestSuite(RealReader(j) for j in a.jobs))
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
