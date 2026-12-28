"""The queue and the run of jobs and Extract rows (design 0001 §2 and §6, build plan §4.8).

One worker thread runs one thing at a time, jobs and Extract rows in the order they were started; the server rows of
an Extract run go first. Everything is thread-safe behind one lock, which is never held during a server call.

- A job that uses the link waits while the link is off, blocked or without its libraries, says which, and goes on
  when `link.state` turns `on`; an operation cut off by the link going off is run again from its start.
- Cancel stops between calls. A failed job writes no share file and names the operation and the reason; a guard
  failure names the check and the place, never the value.
- The share file goes through `Guard.write` only, after every other operation has passed. The runner hands the guard
  each share table's row counts for check 6 (DP8, settled S19): the game table it came from (a param, or the
  placements), that table's rows (a param's rows as Smithbox lists them; the placements of every map the job read,
  each map once) and what to measure, from the job's lineage; and it keeps them in the workspace
  (`guard.record_counts`) so Outputs can run check 6 again.
- `join_names` uses the names' wrapper leads only once at least half of the rows' non-negative name numbers resolve
  in them (P3, settled S22); the share file's provenance records the share that resolved.
- Each job logs to `logbook.for_job(id)`; Extract rows log to the `extract` source. Log lines hold ids, counts,
  times, operation names and DataPiler's own words: never a title, a refusal's text or a value from a table.

`Runner.add` follows LLM Jobrunner 1.2's `Runner.add` (build plan §7.2): the sha256 on arrival, the file kept as
dropped, the same file again recognised, a refused file becoming a card."""

from __future__ import annotations

import collections
import json
import math
import os
import sqlite3
import tempfile
import threading
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Protocol, Sequence

from . import catalogue, conversion, deleted, devkit, devkit_text, event_asks, events, fields, fileio, gamefiles, hardware, jobs
from . import counts, fights, flags, heights, images, items, logbook, maptiles, movements, paths as paths_mod, places, plays, scripts, sevenzip, switches, talk_lists, talk_steps, talk_ways, talks, textures, turnings
from . import versions
from . import derive as derive_mod
from . import game as game_mod
from . import link as link_mod
from . import smithbox as smithbox_mod
from . import textdb as textdb_mod
from .guard import WORDS as GUARD_WORDS, GuardFailed
from .logbook import Own, own

if TYPE_CHECKING:
    from .game import GameRunning
    from .guard import Guard
    from .link import Placement
    from .textdb import TextDB

MAP_QUESTION = 10                   # S8: ask before loading more than ten maps
STATE_FORMAT = "datapiler-jobstate/1"
LOCAL_FORMAT = "datapiler-local/1"
MAPS_FILE = "maps.jsonl"            # S63: a job's placements read so far, map by map, in its own folder
MAPS_FORMAT = "datapiler-mapprogress/1"
MAPS_PER_SESSION: int | None = None  # S63, S65: no pause since 0.2.14, by the owner's word; a number brings it back
MAPS_KEY = ("game_version", "regulation_sha256", "smithbox_build")
MAPS_READY_WAIT = 600.0             # S64: after a switch to the OpenGL build, how long to wait for Smithbox's maps
MAPS_READY_POLL = 2.0
WAIT_POLL = 0.5
GAME_DIR_UNSET = "eldenring.exe is not in the game folder set in Settings: set the game's Game folder there"
GAME_DIR_GONE = ("the game folder set in Settings isn't there now: when the game is installed again or its drive is "
                 "connected, press Start again; if the game has moved, set its Game folder in Settings")

LINK_WAITS = {
    "off": "the server link is off",
    "blocked": "the game is running",
    "no_libs": "the server link needs its libraries - restart DataPiler and answer Y",
}
# S98 (DP36), S125 (DP52), S127 (DP54), S128 (DP55), S131 (DP57 to DP59), S132 (DP60), S134 (DP61), S146 (DP66): these wait while the game runs, and are stopped when it starts
GAME_CLOSED = ("probe_exe", "read_talks", "list_talks", "count_images", *counts.STEPS, talk_steps.STEP, talk_ways.STEP, movements.STEP,
               turnings.STEP, plays.STEP)
# S130: these read the game in the folder set in Settings, so a job with one of them says at once when it isn't there
READS_GAME = ("probe_exe", "read_text", "draw_heights", "draw_floor", "index_places", "read_fights", "read_flags",
              "read_switches", "read_asks", "read_talks", "list_talks", "count_images", *counts.STEPS, talk_steps.STEP, talk_ways.STEP,
              movements.STEP, turnings.STEP, plays.STEP)
FULL_PARAM = "NpcParam"              # S141: a param that always has rows, asked where another lists none
NOT_LOADED = ("Smithbox lists no rows yet (asked for: %s), so its project isn't open there, or not loaded yet. Open your "
              "project in Smithbox, wait until its params show their rows, then start this job again")
GAME_WAIT = "the game is running: EldenNet's devkit does this step with the game closed - close the game"
UNITS = {"fetch_rows": "rows", "check_fields": "fields", "read_map_tiles": "tiles", "check_map_tiles": "tiles",
         "check_game_tiles": "tiles",
         "make_map_overview": "tiles", "draw_heights": "tiles", "draw_floor": "cells", "unpack_game_file": "files", "load_maps": "maps", "read_placements": "maps",
         "join_names": "rows", "unused_names": "names", "check_names": "names", "check_items": "questions",
         "filter": "rows", "count": "rows", "distinct": "rows",
         "write_local": "files", "write_share": "files", "probe_exe": "steps", "read_text": "text files",
         "index_places": "map numbers", "read_fights": "map numbers", "read_flags": "map numbers",
         "read_switches": "map numbers", "read_asks": "map numbers", "read_talks": "map numbers",
         "list_talks": "map numbers", "count_images": "kinds",
         **dict.fromkeys(counts.STEPS, "counts"), talk_steps.STEP: "lists", talk_ways.STEP: "lists",
         movements.STEP: "bodies", turnings.STEP: "bodies", plays.STEP: "map numbers"}
MAPS_UNREAD = "maps_unread"         # S104: a share file's note, one of guard.LABELS
ACTIVE = ("queued", "waiting", "running")

_extract_log = logbook.get("extract")
_job_log = logbook.get("job")


class LinkLike(Protocol):        # the part of link.Link the runner uses
    state: str
    def list_param_rows(self, param: str) -> list[int]: ...
    def get_param_rows(self, param, row_ids, fields, *, cancel=None, progress=None) -> list[dict]: ...
    def loaded_maps(self) -> list[str]: ...
    def map_ids(self) -> list[str] | None: ...
    def open_maps(self, map_ids, *, cancel=None, progress=None) -> int: ...
    def placements(self, map_id: str) -> list["Placement"]: ...


_WHOSE = {"squares": "on tiles whose ground is the squares' alone", "others": "on the open world's other tiles",
          "maps": "of the maps put there"}


class _Fail(Exception):
    """An operation failed: why is DataPiler's own words, safe to show and to log."""

    def __init__(self, why: str, *, check: int | None = None, where: str | None = None):
        super().__init__(why)
        self.why = own(why)
        self.check = check
        self.where = where


class _Cancelled(Exception):
    pass


@dataclass
class _Card:
    id: str
    sha256: str
    title: str | None
    format_ok: bool
    job: jobs.Job | None
    refusals: list[jobs.Refusal]
    preview: dict | None
    state: str
    ops: list[dict]
    added: float
    wait: str | None = None
    result: dict | None = None
    cancel: threading.Event = field(default_factory=threading.Event)
    remove_after: bool = False
    ran: dict | None = None        # DP23 (S71): the last completed run: its version, and whether its outputs moved
    pause: threading.Event = field(default_factory=threading.Event)   # S84: stop after the step running now
    pausing: bool = False
    resume_from: int | None = None  # S84: the step a resumed run goes on from, its context read from the paused file
    packing: dict | None = None     # S87 (DP30): {done, of} bytes while its files are packed into 7z
    packed: dict | None = None      # S87: the last pack's parts, or its error
    about: dict | None = None       # S95 (DP34): the About block (jobs.about_block), for a checked job only
    details: dict | None = None     # S95: the preview's columns with the same sentences merged (jobs.details)

    def public(self) -> dict:
        return {"id": self.id, "title": self.title, "format": jobs.FORMAT if self.format_ok else None,
                "sha256": self.sha256, "state": self.state,
                "refusals": [{"op": r.op, "where": r.where, "text": r.text} for r in self.refusals],
                "preview": self.preview, "about": self.about, "details": self.details,
                "wait": self.wait, "ops": [dict(o) for o in self.ops],
                "pausing": self.pausing,
                "packing": dict(self.packing) if self.packing else None,
                "packed": json.loads(json.dumps(self.packed)) if self.packed else None,
                "result": json.loads(json.dumps(self.result)) if self.result is not None else None,
                "added": self.added}          # S54: the page sorts the newest first by it


@dataclass
class _RowState:
    id: str
    state: str = "idle"
    wait: str | None = None
    progress: dict | None = None
    result: dict | None = None
    error: str | None = None
    started: float = 0.0
    waiting_for: set = field(default_factory=set)
    entries: int = 0

    def public(self, grey: str | None) -> dict:
        return {"id": self.id, "state": self.state, "grey": grey,
                "progress": dict(self.progress) if self.progress else None,
                "result": dict(self.result) if self.result else None, "error": self.error}


@dataclass
class _Ctx:
    """One run: of a job or of an Extract row."""
    job: jobs.Job
    builtin: bool
    row: str | None
    cancel: threading.Event
    log: logbook.Log
    on_op: Callable[[int, str, int, int | None, float | None], None]
    on_wait: Callable[[str | None], bool]
    tables: dict = field(default_factory=dict)
    sources: dict = field(default_factory=dict)      # op index -> _Source: the game table it read (check 6)
    placed: dict = field(default_factory=dict)       # map -> the placements read on it, each map once (check 6)
    names: dict = field(default_factory=dict)        # text set -> provenance.names's record (P3)
    progress: "_MapProgress | None" = None           # S63: where the maps read so far are kept
    kept: dict = field(default_factory=dict)         # S63: map -> its placement rows, read in this run or before
    plan: list = field(default_factory=list)         # S66: the maps the job reads, in order, once it knows them
    local: list = field(default_factory=list)
    share: tuple | None = None
    fetched: int = 0
    unit: str = "rows"
    by_pick: dict = field(default_factory=dict)      # DP40: a pick of filter's -> the characters picked by it so far
    unread: bool = False                              # S104: index_places left out maps that could not be read
    asks_rows: int = 0                                # S125, S126: of every read_asks and read_talks so far
    list_rows: int = 0                                # S127: of every list_talks so far
    note: str | None = None                           # S101: what an Extract row that is done has to add
    card: "_Card | None" = None                       # the job's card (None for an Extract row)
    vprov: dict | None = None                         # DP23 (S71): the provenance at the run's start
    vkey: dict | None = None                          # its version key, None when it is not complete
    prior: dict | None = None                         # the last completed run's record, when it was on another version
    reads: dict = field(default_factory=dict)         # op index -> what fetch_rows or read_placements read, to keep
    checked: dict = field(default_factory=dict)       # DP24: param -> {field: type} that check_fields found
    pause: threading.Event | None = None              # S84: set when the job is to pause after its step


@dataclass(frozen=True)
class _Source:
    """The game table a fetch_rows or read_placements read, for check 6: its name (the param, or PLACEMENTS), its rows
    (a param's as Smithbox lists them, each row id once; None for the placements, which add up per map in
    _Ctx.placed), and whether no row id repeats among the rows the operation read, so that a share table's distinct
    row ids are its rows."""
    table: str
    of: int | None
    unique: bool


PLACEMENTS = "placements"           # check 6's name for the placements' game table
NAME_CHECKS = "name_checks"         # and for check_names's answers (S100), measured against the set's game tables (S117)
PAUSED_DIR = "paused"               # S84: workspace/paused/<job>.json, a paused job's context (local, never shared)
PAUSED_FORMAT = "datapiler-paused/1"
MAP_STEPS = ("load_maps", "read_placements")   # S84: steps that pause at their next map, their maps kept (S63)


def _not_imported(text: str) -> str:
    from . import textdb
    return "%s are not imported yet - run Extract's %s first" % (
        jobs.TEXT_WORDS[text].capitalize(), "Game text row" if text in textdb.IN_CONTAINERS else "guided row for them")


class _MapProgress:
    """S63: the placements a job has read, kept map by map in its folder as they are read, so that a job stopped by a
    crash of Smithbox, of the GPU's driver or of DataPiler goes on where it stopped. One JSON line per map, appended
    and flushed to disk at once: a header naming the job's sha256 and the game, Smithbox and regulation it was read
    from, then {"map": id, "rows": [[map, entityId, npcParamId, talkId, model], ...]}. Numbers only, never shared;
    a header that does not match drops the file (through drop, which moves it to the Deleted bin, DP22, and answers
    whether it did; stale is set when it did not), and a line cut short by a crash ends what is read. Removed when the
    job is done; moved to the Deleted bin with the job when it is removed, and on its own by Start again."""

    def __init__(self, path: Path, key: dict, drop: Callable[[], bool] | None = None):
        self.path = path
        self.header = dict({"format": MAPS_FORMAT}, **key)
        self.drop = drop
        self.stale = False

    def load(self) -> dict[str, list[tuple]]:
        out: dict[str, list[tuple]] = {}
        try:
            with open(self.path, "rb") as f:
                lines = f.read().split(b"\n")
        except FileNotFoundError:
            return out
        except OSError:
            return out
        try:
            match = json.loads(lines[0].decode("utf-8")) == self.header
        except (ValueError, UnicodeDecodeError):
            match = False
        if not match:
            if self.drop is None:
                self.clear()
            elif not self.drop():
                self.stale = True
            return out
        for line in lines[1:]:
            if not line.strip():
                continue
            try:
                doc = json.loads(line.decode("utf-8"))
                m = doc["map"]
                if not isinstance(m, str) or not link_mod.MAP_RX.fullmatch(m):
                    break
                rows = [tuple(r) for r in doc["rows"]]
                if not all(len(r) == len(jobs.PLACEMENT_COLUMNS) and all(_type_ok("int", v) for v in r)
                           and r[0] == link_mod.map_key(m) for r in rows):
                    break
            except (ValueError, KeyError, TypeError, UnicodeDecodeError):
                break                                  # a line cut short by a crash: what came before stands
            out[m] = rows
        return out

    def add(self, map_id: str, rows: list[tuple]) -> None:
        new = not self.path.exists()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "ab") as f:
            if new:
                f.write(json.dumps(self.header, ensure_ascii=True).encode("ascii") + b"\n")
            f.write(json.dumps({"map": map_id, "rows": [list(r) for r in rows]}, ensure_ascii=True).encode("ascii")
                    + b"\n")
            f.flush()
            os.fsync(f.fileno())

    def clear(self) -> None:
        try:
            os.unlink(self.path)
        except OSError:
            pass
UNKNOWN_SOURCE = "unknown"          # a table whose source's rows were not counted: measured against 0


def _ops_public(job: jobs.Job) -> list[dict]:
    return [{"n": i, "op": o["op"], "state": "waiting", "done": 0, "of": None, "unit": UNITS[o["op"]], "secs": None}
            for i, o in enumerate(job.ops)]


def _type_ok(t: str, v: object) -> bool:
    if t == "int":
        return isinstance(v, int) and not isinstance(v, bool)
    if t == "number":
        return not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v)
    if t == "bool":
        return isinstance(v, bool)
    return False


def _predicate(where: dict | None, cols: list[tuple[str, str]]) -> Callable[[tuple], bool]:
    if not where:
        return lambda row: True
    idx = {c: j for j, (c, _) in enumerate(cols)}
    tests: list[tuple[int, str, object]] = []
    for col, cond in where.items():
        items = cond.items() if isinstance(cond, dict) else [("eq", cond)]
        for k, v in items:
            tests.append((idx[col], k, frozenset(v) if k == "in" else v))

    def ok(row: tuple) -> bool:
        for j, k, v in tests:
            x = row[j]
            if x is None:
                return False
            if k == "eq":
                good = x == v
            elif k == "ne":
                good = x != v
            elif k == "lt":
                good = x < v
            elif k == "le":
                good = x <= v
            elif k == "gt":
                good = x > v
            elif k == "ge":
                good = x >= v
            else:
                good = x in v
            if not good:
                return False
        return True

    return ok


def _local_bytes(job_id: str, tables: list[tuple[str, list[tuple[str, str]], list]]) -> bytes:
    def j(v: object) -> str:
        return json.dumps(v, ensure_ascii=False, allow_nan=False, separators=(", ", ": "))

    lines = ["{", '  "format": %s,' % j(LOCAL_FORMAT), '  "job": %s,' % j(job_id), '  "tables": [']
    for ti, (name, cols, rows) in enumerate(tables):
        lines.append('    {"name": %s, "columns": %s,' % (j(name), j([{"name": c, "type": t} for c, t in cols])))
        end = "," if ti < len(tables) - 1 else ""
        if rows:
            lines.append('     "rows": [')
            lines.append(",\n".join("      " + j(list(r)) for r in rows))
            lines.append("     ]}" + end)
        else:
            lines.append('     "rows": []}' + end)
    lines.append("  ]")
    lines.append("}")
    return ("\n".join(lines) + "\n").encode("utf-8")


class Runner:
    def __init__(self, paths: "paths_mod.Paths | Callable[[], paths_mod.Paths]", link: LinkLike, textdb: "TextDB",
                 guard: "Guard", provenance: Callable[[], dict], game: Callable[[], "GameRunning"],
                 language: Callable[[], str], *, map_opengl: Callable[[], bool] = lambda: False,
                 game_dir: Callable[[], str] = lambda: "",
                 work: Callable[[], tuple[int, int]] = lambda: (1, 0),
                 devkit_dir: Callable[[], str] = lambda: "",
                 devkit_launch: Callable[[Path], list[str]] = lambda tool: [str(tool)],
                 devkit_helper: Callable[[], Sequence[str]] = devkit_text.command):
        """paths: the Paths, or a callable giving the current ones (Settings can move the workspace and the share
        folder; the folders are read afresh at each write). game_dir: the game folder in Settings, where
        unpack_game_file finds the game's Oodle library (DP28). work: the Settings caps for the image steps (cores,
        memory MB; 0 automatic), DP29; the default, one core, keeps a runner without Settings in this process.
        devkit_dir (S98, DP36): the EldenNet devkit folder in Settings, where probe_exe finds the devkit's tool;
        devkit_launch: the command that starts that tool, its path as it is (tests start a stand-in through Python).
        devkit_helper (S101): the command that starts the process which loads EldenNet's reader for read_text."""
        self._paths = paths
        self.link = link
        self.textdb = textdb
        self.guard = guard
        self.provenance = provenance
        self.game = game
        self.language = language
        self.map_opengl = map_opengl
        self.game_dir = game_dir
        self.work = work
        self.devkit_dir = devkit_dir
        self.devkit_launch = devkit_launch
        self.devkit_helper = devkit_helper
        self._lock = threading.RLock()
        self._cv = threading.Condition(self._lock)
        self._cards: dict[str, _Card] = {}
        self._done_now: set[str] = set()   # S92: jobs whose run finished since DataPiler started
        self._order: list[str] = []                 # S74: the owner's order of the job cards
        self._queue: collections.deque[tuple[str, str]] = collections.deque()
        self._current: tuple[str, str] | None = None
        self._stopping = False
        self._worker: threading.Thread | None = None
        self._rows: dict[str, _RowState] = {r.id: _RowState(r.id) for r in catalogue.ROWS}
        self._row_maps: dict[str, list[str]] = {}
        self._extract_cancel = threading.Event()
        self._ask: dict | None = None
        self._map_hint: str | None = None
        self._kept_cache: dict[str, tuple] = {}
        self._vcount: tuple[str, dict[str, int]] | None = None
        self._unsubs = [events.subscribe("link.state", self._wake),
                        events.subscribe("settings.saved", self._wake),
                        events.subscribe("inbox.import", self._on_import),
                        events.subscribe("app.stopping", self._on_stopping)]

    # ------------------------------------------------------------------------------------------------ folders

    @property
    def paths(self) -> "paths_mod.Paths":
        p = self._paths
        return p() if callable(p) else p

    def _folder(self, card_id: str) -> Path:
        return self.paths.jobs / card_id

    def _save(self, card: _Card) -> None:
        doc = {"format": STATE_FORMAT, "id": card.id, "state": card.state, "wait": card.wait, "ops": card.ops,
               "result": card.result, "added": card.added, "ran": card.ran}
        try:
            folder = self._folder(card.id)
            folder.mkdir(parents=True, exist_ok=True)
            fileio.write_atomic(folder / "state.json", json.dumps(doc, indent=1, ensure_ascii=True).encode("ascii"))
        except (OSError, ValueError) as e:
            _job_log.error("the state of the job %s could not be saved: %s", own(card.id), logbook.why(e))

    def _drop_folder(self, card: _Card) -> dict | None:
        """DP22: the job's files (job.json, state.json and its saved progress) go to the Deleted bin as one item, never
        erased, and its folder goes once empty. The item's view, or None when the folder held none of them. Raises
        OSError or deleted.BinError with every file left where it was."""
        folder = self._folder(card.id)
        files = [(folder / name, name) for name in ("job.json", "state.json", MAPS_FILE) if (folder / name).exists()]
        item = None
        if files:
            item = deleted.put(self.paths, "job", card.id, "jobs", card.id, files,
                               extra={"id": card.id, "checked": card.job is not None, "sha256": card.sha256})
        try:
            folder.rmdir()
        except OSError:
            pass
        return item

    def _bin_progress(self, card_id: str) -> dict | None:
        """DP22: a job's saved progress (maps.jsonl) alone to the Deleted bin, as Start again drops it (S66). None when
        there is none. Raises OSError or deleted.BinError, the file left where it was."""
        f = self._folder(card_id) / MAPS_FILE
        if not f.exists():
            return None
        return deleted.put(self.paths, "progress", card_id, "jobs", "%s/%s" % (card_id, MAPS_FILE), [(f, MAPS_FILE)],
                           extra={"id": card_id})

    # ---- S84: a paused job's context

    def _paused_file(self, card_id: str) -> Path:
        return self.paths.workspace / PAUSED_DIR / ("%s.json" % card_id)

    def _bin_paused(self, card_id: str) -> dict | None:
        """S84: a job's pause point to the Deleted bin (DP22), as Start again and Remove drop it. None when there is
        none. Raises OSError or deleted.BinError, the file left where it was."""
        f = self._paused_file(card_id)
        if not f.exists():
            return None
        return deleted.put(self.paths, "paused", card_id, "workspace", "%s/%s.json" % (PAUSED_DIR, card_id),
                           [(f, "%s.json" % card_id)], extra={"id": card_id})

    def _paused_doc(self, card: _Card) -> tuple[dict | None, str]:
        """S84: the pause point of a job, when it can be gone on from: the same job file, on the game version and
        Smithbox build in use now. (None, why) else."""
        try:
            doc = json.loads(self._paused_file(card.id).read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            return None, "its saved pause point cannot be read"
        if not isinstance(doc, dict) or doc.get("format") != PAUSED_FORMAT or card.job is None or \
                not isinstance(doc.get("at"), int) or not 0 <= doc["at"] < len(card.job.ops):
            return None, "its saved pause point is not one DataPiler wrote"
        if doc.get("job_sha256") != card.job.sha256:
            return None, "the job file changed since it paused"
        if doc.get("vkey") is None or doc["vkey"] != versions.key_of(self._prov()):
            return None, "the game, its regulation or Smithbox changed since it paused"
        return doc, ""

    def _save_paused(self, ctx: _Ctx, card: _Card, at: int) -> bool:
        """S84: the job's context after its last finished step, to workspace/paused/<job>.json (local: it may hold
        the game's text, as the workspace does). False, logged, when it cannot be written."""
        share = None
        if ctx.share is not None:
            i, name, data, declared, coverage, labels = ctx.share
            share = [i, name, data.decode("utf-8"), declared, coverage, sorted(labels) if labels is not None else None]
        doc = {"format": PAUSED_FORMAT, "job": card.id, "job_sha256": ctx.job.sha256, "vkey": ctx.vkey, "at": at,
               "ops": [dict(o) for o in card.ops[:at]],
               "ctx": {"tables": {k: [[list(c) for c in cols], [list(r) for r in rows]]
                                  for k, (cols, rows) in ctx.tables.items()},
                       "sources": {str(k): [v.table, v.of, v.unique] for k, v in ctx.sources.items()},
                       "placed": ctx.placed, "names": ctx.names, "plan": ctx.plan, "local": ctx.local,
                       "share": share, "fetched": ctx.fetched, "unit": ctx.unit,
                       "reads": {str(k): v for k, v in ctx.reads.items()}, "checked": ctx.checked,
                       "unread": ctx.unread}}
        try:
            f = self._paused_file(card.id)
            f.parent.mkdir(parents=True, exist_ok=True)
            fileio.write_atomic(f, json.dumps(doc, ensure_ascii=False, default=str).encode("utf-8"))
            return True
        except (OSError, TypeError, ValueError) as e:
            ctx.log.warn("the pause point could not be saved, so the job stops instead: %s", logbook.why(e))
            return False

    @staticmethod
    def _restore_paused(ctx: _Ctx, card: _Card, doc: dict) -> int:
        """S84: a paused job's context back, and its finished steps shown as they ended. The step to go on from."""
        c = doc["ctx"]
        ctx.tables = {k: ([tuple(x) for x in cols], [tuple(r) for r in rows]) for k, (cols, rows) in c["tables"].items()}
        ctx.sources = {int(k): _Source(v[0], v[1], v[2]) for k, v in c["sources"].items()}
        ctx.placed, ctx.names, ctx.checked = dict(c["placed"]), dict(c["names"]), dict(c["checked"])
        ctx.plan, ctx.local = list(c["plan"]), list(c["local"])
        ctx.fetched, ctx.unit = c["fetched"], c["unit"]
        ctx.unread = bool(c.get("unread"))
        ctx.reads = {}
        for k, v in c["reads"].items():
            if isinstance(v, dict) and isinstance(v.get("kept_from"), str):
                v["kept_from"] = Path(v["kept_from"])
            ctx.reads[int(k)] = v
        sh = c["share"]
        if sh is not None:
            cov = {t: (tuple(v) if isinstance(v, list) else v) for t, v in (sh[4] or {}).items()} \
                if isinstance(sh[4], dict) else sh[4]
            labels = frozenset(sh[5]) if len(sh) > 5 and isinstance(sh[5], list) else None
            ctx.share = (sh[0], sh[1], sh[2].encode("utf-8"), sh[3], cov, labels)
        for k, o in enumerate(doc["ops"]):
            if k < len(card.ops):
                card.ops[k].update({x: o.get(x) for x in ("state", "done", "of", "secs")})
        return doc["at"]

    def _bin_stale_progress(self, card_id: str) -> bool:
        """A saved progress of another game or Smithbox, or another job's file, to the Deleted bin (DP22). False, the
        file kept, when it could not go."""
        try:
            self._bin_progress(card_id)
            return True
        except (OSError, deleted.BinError) as e:
            _job_log.warn("the job %s's saved progress of another game version stays where it is, and this run keeps "
                          "no progress: it could not be moved to the Deleted bin: %s", own(card_id), logbook.why(e))
            return False

    def removal_word(self, job_id: str) -> str:
        """DP22: what removing the job needs confirmed. deleted.WORD (typed in) when the job holds saved progress,
        collected data; else deleted.MOVE (a pop-up). ValueError for an unknown id."""
        with self._lock:
            card = self._cards.get(job_id) if isinstance(job_id, str) else None
            if card is None:
                raise ValueError("no such job")
            kept = (self._folder(card.id) / MAPS_FILE).exists() or self._paused_file(card.id).exists()
            return deleted.WORD if kept else deleted.MOVE

    def start_word(self, job_id: str, what: str) -> str | None:
        """DP22 and the owner's rule of 2026-11-14: deleted.WORD when running the job now would move its saved map
        progress (collected data) to the Deleted bin, so DELETE must be typed in first: Start again always would; Resume
        job and Update data would when the progress is of another game version or another job file. None when the
        run moves nothing. ValueError for an unknown id."""
        with self._lock:
            card = self._cards.get(job_id) if isinstance(job_id, str) else None
            if card is None:
                raise ValueError("no such job")
            f = self._folder(card.id) / MAPS_FILE
            if card.job is None or card.state in ACTIVE:
                return None
            if what == "start" and self._paused_file(card.id).exists():
                return deleted.WORD                       # S84: a pause point goes to the bin too
            if not f.exists():
                return None
            if what == "start":
                return deleted.WORD
            job = card.job
        if what not in ("resume", "update") or \
                not any(o["op"] == "read_placements" and o["maps"] != "all" for o in job.ops):
            return None
        prov = self._prov()
        if prov is None:
            return None                                   # the run keeps no progress then, and moves none (S63)
        header = dict({"format": MAPS_FORMAT}, job_sha256=job.sha256, **{k: prov.get(k) for k in MAPS_KEY})
        try:
            with open(f, "rb") as fh:
                match = json.loads(fh.readline(64 * 1024).decode("utf-8")) == header
        except (OSError, ValueError, UnicodeDecodeError):
            match = False
        return None if match else deleted.WORD

    # ------------------------------------------------------------------------------------------------ versions

    def _prov(self) -> dict | None:
        """The provenance block now, or None when it is not complete."""
        try:
            return dict(self.provenance() or {})
        except Exception:
            return None

    @staticmethod
    def _update_of(card: _Card, cur: dict | None) -> dict | None:
        """DP23: the card's update line while its last completed run was on another version than cur, the one now:
        {"from", "to", "text"}; None otherwise, and for a job never run or a version not known."""
        ran = card.ran
        if card.job is None or not ran or not ran.get("key"):
            return None
        if cur is None or cur == ran["key"]:
            return None
        return {"from": versions.label(ran["key"]), "to": versions.label(cur),
                "text": versions.change_text(ran["key"], cur)}

    def _version_counts(self) -> dict[str, int]:
        root = str(self.paths.versions)
        hit = self._vcount
        if hit is not None and hit[0] == root:
            return hit[1]
        try:
            n = versions.counts(self.paths)
        except OSError:
            n = {}
        self._vcount = (root, n)
        return n

    def versions_of(self, job_id: str) -> dict:
        """GET /api/versions: the versions a job has kept reads for, the first met first, and the one in use now."""
        if not paths_mod.name_ok(job_id):
            raise ValueError("not a job id")
        cur = versions.key_of(self._prov())
        return {"job": job_id, "current": versions.label(cur) if cur else None,
                "versions": versions.of_job(self.paths, job_id)}

    def compare_versions(self, job_id: str, a: str, b: str) -> dict:
        """GET /api/versions/compare: the change report of a job's kept reads from version a to version b, made now and
        kept nowhere. ValueError for a job or a version DataPiler does not keep."""
        if not paths_mod.name_ok(job_id) or not isinstance(a, str) or not isinstance(b, str) or a == b:
            raise ValueError("pick two versions")
        return versions.compare(self.paths, job_id, a, b)

    # ------------------------------------------------------------------------------------------------ checking

    def _share_names(self, *, skip: str | None = None) -> dict[str, str]:
        out = dict(catalogue.share_names())
        for c in self._cards.values():
            if c.job is not None and c.job.share_name and c.id != skip:
                out.setdefault(c.job.share_name, c.id)
        return out

    def _known_ids(self, *, skip: str | None = None) -> set[str]:
        return {c.id for c in self._cards.values() if c.job is not None and c.id != skip}

    def _make_card(self, raw: bytes, *, known: set[str], share_names: dict[str, str], added: float,
                   folder: str | None = None) -> _Card:
        sha = fileio.sha256_bytes(raw)
        try:
            job = jobs.check(raw, known_ids=known, share_names=share_names)
        except jobs.JobRefused as r:
            card_id = r.id if r.id is not None else "refused-" + sha[:12]
            if folder is not None:
                card_id = folder
            return _Card(id=card_id, sha256=sha, title=r.title, format_ok=r.format_ok, job=None,
                         refusals=list(r.refusals), preview=None, state="refused", ops=[], added=added)
        if folder is not None and folder != job.id:
            return _Card(id=folder, sha256=sha, title=job.title, format_ok=True, job=None,
                         refusals=[jobs.Refusal("id", "the job's folder does not match its id", None)],
                         preview=None, state="refused", ops=[], added=added)
        return _Card(id=job.id, sha256=sha, title=job.title, format_ok=True, job=job, refusals=[],
                     preview=jobs.preview(job), state="checked", ops=_ops_public(job), added=added,
                     about=jobs.about_block(job), details=jobs.details(job))

    # ------------------------------------------------------------------------------------------------ jobs

    # S74 (DP26): the owner's order of the job cards, kept in jobs/order.json: card ids, first on top.
    ORDER_FILE = "order.json"
    MAX_ORDER = 5_000

    def _load_order(self) -> list[str]:
        try:
            raw = (self.paths.jobs / self.ORDER_FILE).read_bytes()
            doc = json.loads(raw.decode("utf-8")) if len(raw) <= 1024 * 1024 else None
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as e:
            _job_log.warn("the order of the job cards could not be read, so they show newest first: %s",
                          logbook.why(e))
            return []
        ids = doc.get("order") if isinstance(doc, dict) else None
        if not isinstance(ids, list):
            return []
        out: list[str] = []
        for x in ids[:self.MAX_ORDER]:
            if isinstance(x, str) and paths_mod.name_ok(x) and x not in out:
                out.append(x)
        return out

    def set_order(self, ids: list[str]) -> dict:
        """S74: the job cards' order, first on top, as the owner dragged them. Every id must be a card's, once;
        cards left out keep their place after the ones named, newest first. Saved at once in jobs/order.json."""
        if not isinstance(ids, list) or len(ids) > self.MAX_ORDER:
            raise ValueError("not a list of job ids")
        seen: list[str] = []
        with self._lock:
            for x in ids:
                if not isinstance(x, str) or x not in self._cards or x in seen:
                    raise ValueError("not a job's id, or one named twice")
                seen.append(x)
            rest = [c.id for c in sorted(self._cards.values(), key=lambda c: -(c.added or 0)) if c.id not in seen]
            self._order = seen + rest
            order = list(self._order)
        try:
            self.paths.jobs.mkdir(parents=True, exist_ok=True)
            fileio.write_atomic(self.paths.jobs / self.ORDER_FILE,
                                json.dumps({"order": order}, indent=1, ensure_ascii=True).encode("ascii"))
        except OSError as e:
            _job_log.warn("the order of the job cards could not be saved: %s", logbook.why(e))
            return {"ok": False, "error": "The order could not be saved."}
        _job_log.info("the job cards were put in a new order (%s cards)", logbook.n(len(order)))
        return {"ok": True}

    def load_folder(self) -> None:
        """jobs/ at start: every card back; a job that was running shows "stopped" and is not resumed."""
        root = self.paths.jobs
        self._order = self._load_order()
        try:
            names = [d.name for d in os.scandir(root) if d.is_dir(follow_symlinks=False)]
        except FileNotFoundError:
            return
        found: list[tuple[float, str, dict]] = []
        for name in names:
            if not paths_mod.name_ok(name):
                continue
            added, state = self._read_state(root, name)
            found.append((added, name, state))
        found.sort()
        stopped = 0
        with self._lock:
            for added, name, state in found:
                card = self._load_card(root, name, added, state)
                if card is None:
                    continue
                self._cards[card.id] = card
                if card.state == "stopped" and state.get("state") in ACTIVE:
                    stopped += 1
                    self._save(card)
        _job_log.info("jobs folder read: %s jobs, %s stopped by the last quit", logbook.n(len(found)),
                      logbook.n(stopped))
        cur = versions.key_of(self._prov())
        with self._lock:
            older = sum(1 for c in self._cards.values() if self._update_of(c, cur) is not None)
        if older:
            _job_log.info("%s jobs last ran on another game version or Smithbox build: their cards offer Update data",
                          logbook.n(older))

    @staticmethod
    def _read_state(root: Path, name: str) -> tuple[float, dict]:
        """jobs/<name>/state.json as load_folder takes it: (when the job was added, the state, or {})."""
        state: dict = {}
        try:
            state = json.loads(fileio.read_limited(root / name / "state.json", 4 * 1024 * 1024).decode("utf-8"))
            if not isinstance(state, dict) or state.get("format") != STATE_FORMAT:
                state = {}
        except (OSError, ValueError):
            state = {}
        added = state.get("added")
        if not isinstance(added, (int, float)) or isinstance(added, bool):
            try:
                added = (root / name).stat().st_mtime
            except OSError:
                added = 0.0
        return float(added), state

    def _load_card(self, root: Path, name: str, added: float, state: dict) -> _Card | None:
        """One folder of jobs/ as its card, with its saved state (a job that was running shows "stopped"); None when
        it holds no job file to read. Under self._lock."""
        try:
            raw = fileio.read_limited(root / name / "job.json", jobs.MAX_BYTES * 2)
        except fileio.TooLarge:
            raw = None
        except OSError:
            return None
        if raw is None:
            try:
                sha = fileio.sha256_file(root / name / "job.json")
            except OSError:
                return None
            card = _Card(id=name, sha256=sha, title=None, format_ok=False, job=None,
                         refusals=[jobs.Refusal("(file)", "the file is over 256 KB", None)], preview=None,
                         state="refused", ops=[], added=added)
        elif not raw:
            return None
        else:
            card = self._make_card(raw, known=self._known_ids(), share_names=self._share_names(),
                                   added=added, folder=name)
        if card.job is not None:
            st = state.get("state")
            if st in ACTIVE:
                card.state = "stopped"
            elif st in ("done", "failed", "cancelled", "stopped", "paused"):
                card.state = st
            ops = state.get("ops")
            if isinstance(ops, list) and len(ops) == len(card.ops) and \
                    all(isinstance(o, dict) and o.get("op") == c["op"] for o, c in zip(ops, card.ops)):
                card.ops = [dict(c, **{k: o.get(k) for k in ("state", "done", "of", "secs")})
                            for o, c in zip(ops, card.ops)]
                if card.state == "stopped":
                    for o in card.ops:
                        if o["state"] in ("running", "waiting"):
                            o["state"] = "stopped"
            result = state.get("result")
            card.result = result if isinstance(result, dict) and card.state in (
                "done", "failed", "cancelled", "stopped", "paused") else None
            card.ran = _ran_checked(state.get("ran"))
            if card.ran is None and "ran" not in state and card.state == "done":
                card.ran = self._ran_from_share(card)
        return card

    def _ran_from_share(self, card: _Card) -> dict | None:
        """DP23: a job done before 0.2.21 recorded no version; its share file's provenance names the one it ran on (its
        reads were not kept, so an update cannot compare them). None when it wrote no share file or it cannot be
        read."""
        share = (card.result or {}).get("share")
        name = share.get("name") if isinstance(share, dict) else None
        if not isinstance(name, str) or not name.endswith(".json") or not paths_mod.name_ok(name[:-5]):
            return None
        try:
            doc = json.loads(fileio.read_limited(paths_mod.share_file(self.paths, name[:-5]), 64 * 1024 * 1024))
        except (OSError, ValueError, RecursionError):
            return None
        key = versions.key_of(doc.get("provenance") if isinstance(doc, dict) else None)
        if key is None:
            return None
        return {"key": key, "at": None, "kept": False, "moved": False}

    def restore_job(self, item_id: str, meta: dict) -> None:
        """DP22: a removed job from the Deleted bin back in jobs/ and on the page, as it was when it was removed (a job
        that was running shows "stopped"). Raises deleted.BinError, saying what is in the way and moving nothing, when
        a job with its id is here, its folder holds a file of the same name, or its share file's name is another
        job's now."""
        extra = meta.get("extra") or {}
        jid = extra.get("id")
        if not paths_mod.name_ok(jid):
            raise deleted.BinError(deleted.NO_ITEM)
        p = self.paths
        with self._cv:
            if jid in self._cards:
                raise deleted.BinError("Not restored: a job with the id %s is here. Remove it first. %s"
                                       % (jid, deleted.KEPT))
            if extra.get("checked"):
                try:
                    raw = deleted.read_file(p, item_id, "job.json", jobs.MAX_BYTES * 2)
                except (OSError, fileio.TooLarge):
                    raw = b""
                probe = self._make_card(raw, known=self._known_ids(), share_names=self._share_names(), added=0.0,
                                        folder=jid) if raw else None
                if probe is not None and probe.job is None:
                    why = probe.refusals[0].text if probe.refusals else "the job no longer passes its checks"
                    raise deleted.BinError("Not restored: %s. %s" % (why, deleted.KEPT))
            folder = self._folder(jid)
            deleted.move_back(p, item_id, meta, {f["name"]: folder / f["name"] for f in meta["files"]},
                              "Not restored: the folder of the job %s holds its files now." % jid)
            added, state = self._read_state(p.jobs, jid)
            card = self._load_card(p.jobs, jid, added, state)
            if card is None:
                _job_log.warn("job %s restored from the Deleted bin without a job file to read", own(jid))
                return
            self._cards[card.id] = card
            if card.state == "stopped" and state.get("state") in ACTIVE:
                self._save(card)
        _job_log.info("job %s restored from the Deleted bin", own(card.id))
        events.emit("job.added", id=own(card.id), state=own(card.state))

    def restore_progress(self, item_id: str, meta: dict) -> None:
        """DP22: a job's saved progress from the Deleted bin back in its folder, for Resume job. Raises
        deleted.BinError, moving nothing, when the job is not here, is running, or holds saved progress of its own."""
        jid = (meta.get("extra") or {}).get("id")
        if not paths_mod.name_ok(jid):
            raise deleted.BinError(deleted.NO_ITEM)
        with self._cv:
            card = self._cards.get(jid)
            if card is None:
                raise deleted.BinError("Not restored: the job %s is not here. Restore the job first. %s"
                                       % (jid, deleted.KEPT))
            if card.state in ACTIVE:
                raise deleted.BinError("Not restored: the job %s is running. Restore its saved progress once it has "
                                       "stopped. %s" % (jid, deleted.KEPT))
            deleted.move_back(self.paths, item_id, meta, {MAPS_FILE: self._folder(jid) / MAPS_FILE},
                              "Not restored: the job %s holds saved progress of its own now." % jid)
            if card.result is not None and card.state in ("failed", "cancelled", "stopped"):
                card.result["kept"] = None             # counted again from the file (cards)
                self._save(card)
        _job_log.info("the saved progress of the job %s restored from the Deleted bin", own(jid))
        events.emit("job.state", id=own(jid), state=own(card.state))

    def restore_paused(self, item_id: str, meta: dict) -> None:
        """S84: a job's pause point from the Deleted bin back in the workspace, for Resume job. Raises
        deleted.BinError, moving nothing, when the job is not here, is running, or has a pause point of its own."""
        jid = (meta.get("extra") or {}).get("id")
        if not paths_mod.name_ok(jid):
            raise deleted.BinError(deleted.NO_ITEM)
        with self._cv:
            card = self._cards.get(jid)
            if card is None:
                raise deleted.BinError("Not restored: the job %s is not here. Restore the job first. %s"
                                       % (jid, deleted.KEPT))
            if card.state in ACTIVE:
                raise deleted.BinError("Not restored: the job %s is running. Restore where it paused once it has "
                                       "stopped. %s" % (jid, deleted.KEPT))
            f = self._paused_file(jid)
            f.parent.mkdir(parents=True, exist_ok=True)
            deleted.move_back(self.paths, item_id, meta, {"%s.json" % jid: f},
                              "Not restored: the job %s has a pause point of its own now." % jid)
        _job_log.info("the pause point of the job %s restored from the Deleted bin", own(jid))
        events.emit("job.state", id=own(jid), state=own(card.state))

    def add(self, filename: str, raw: bytes) -> tuple[dict, bool]:
        """Keep raw as jobs/<id>/job.json, check it, return (card, again). again is True when the same sha256 is
        here already (its card is returned, nothing duplicated). A refused job is a card too. Never raises for a
        bad job; ValueError for an empty upload. The file's own name is never kept or logged."""
        if not isinstance(raw, (bytes, bytearray)) or not raw:
            raise ValueError("the upload is empty")
        raw = bytes(raw)
        sha = fileio.sha256_bytes(raw)
        with self._lock:
            for c in self._cards.values():
                if c.sha256 == sha:
                    return c.public(), True
            card = self._make_card(raw, known=self._known_ids(), share_names=self._share_names(), added=time.time())
            old = self._cards.get(card.id)
            if old is not None:
                if old.job is not None:            # cannot happen: an accepted id is never usable again
                    card = replace(card, id="refused-" + sha[:12])
                else:
                    # a refused card with this id: the new file takes its place, the old one goes to the Deleted bin
                    try:
                        self._drop_folder(old)
                    except deleted.BinError as e:
                        raise OSError("the refused file of this id could not be moved to the Deleted bin") from e
                    del self._cards[old.id]
            try:
                folder = self._folder(card.id)
                folder.mkdir(parents=True, exist_ok=True)
                fileio.write_atomic(folder / "job.json", raw)
            except OSError as e:
                _job_log.error("a dropped job file could not be kept: %s", logbook.why(e))
                raise
            self._cards[card.id] = card
            self._save(card)
            jl = logbook.for_job(own(card.id))
            try:
                if card.job is not None:
                    jl.info("added (%s bytes): checked; operations: %s", logbook.n(len(raw)),
                            logbook.n(len(card.job.ops)))
                else:
                    jl.info("added (%s bytes): refused; refusals: %s", logbook.n(len(raw)),
                            logbook.n(len(card.refusals)))
            finally:
                jl.close()
            events.emit("job.added", id=own(card.id), state=own(card.state))
            return card.public(), False

    def act(self, job_id: str, what: str, *, confirm_maps: int | None = None) -> dict:
        """what: "start", "resume", "update", "pause", "cancel" or "remove". {"ok": True}, or {"ok": False, "ask": {...}} when
        Start would load more than ten maps and confirm_maps does not equal that number (S8). S66: "start" begins again
        from the beginning, dropping what an earlier run kept; "resume" goes on from it. DP23 (S71): "update", offered
        while the job's last completed run was on another game version, runs it again as "resume" does, and the run
        compares what it reads with what that run read. S84: "pause" lets the step running now finish (a map step
        stops at its next map, its maps kept) and saves the job's context; "resume" then goes on from the next step.
        ValueError for an unknown id or what."""
        if what not in ("start", "resume", "update", "pause", "cancel", "remove"):
            raise ValueError("not something a job can do")
        with self._cv:
            card = self._cards.get(job_id) if isinstance(job_id, str) else None
            if card is None:
                raise ValueError("no such job")
            if card.packing is not None and what in ("start", "resume", "update", "remove"):
                return {"ok": False, "error": "The job's files are being packed; wait until that finishes."}
            if what == "pause":
                if card.state not in ("running", "waiting") or self._current != ("job", card.id):
                    return {"ok": False, "error": "Only a running job can pause."}
                card.pause.set()
                card.pausing = True
                step = next((o["op"] for o in card.ops if o["state"] in ("running", "waiting")), None)
                if card.state == "waiting" or step in MAP_STEPS:
                    card.cancel.set()           # stops between calls, as Stop does; the maps read are kept (S63)
                self._save(card)
                events.emit("job.state", id=own(card.id), state=own(card.state))
                self._cv.notify_all()
                return {"ok": True}
            if what in ("start", "resume", "update"):
                if card.job is None:
                    return {"ok": False, "error": "a refused job cannot start - drop a corrected file"}
                if card.state in ACTIVE:
                    return {"ok": True}
                resume_from = None
                if what == "resume" and self._paused_file(card.id).exists():
                    doc, why = self._paused_doc(card)
                    if doc is None:
                        return {"ok": False, "error": "The job cannot go on from where it paused: %s. Start again "
                                                      "runs it from the beginning." % why}
                    resume_from = doc["at"]
                if what == "update" and self._update_of(card, versions.key_of(self._prov())) is None:
                    return {"ok": False, "error": "Nothing to update: this job last ran on the game version and "
                                                  "Smithbox build in use now."}
                maps = card.job.maps or 0
                fams = tuple(getattr(card.job, "map_families", ()) or ())
                if fams and confirm_maps != maps:
                    return {"ok": False, "ask": {"maps": maps, "text": (
                        "This job loads every map of %s in Smithbox%s, ten at a time; how many is known once Smithbox "
                        "lists them. Smithbox's view changes, not its data, and loading may take a long while. Start "
                        "it?" % (jobs._and(list(fams)), " and %s more" % "{:,}".format(maps) if maps else ""))}}
                if maps > MAP_QUESTION and confirm_maps != maps:
                    return {"ok": False, "ask": {"maps": maps, "text": (
                        "This job loads %s maps in Smithbox, ten at a time. Smithbox's view changes, not its data, "
                        "and loading may take a long while. Start it?" % "{:,}".format(maps))}}
                if what == "start":
                    try:
                        self._bin_paused(card.id)         # S84: a pause point too, before the maps
                        self._bin_progress(card.id)       # DP22: what was kept goes to the Deleted bin
                    except (OSError, deleted.BinError) as e:
                        _job_log.warn("job %s did not start again: its saved progress could not be moved to the "
                                      "Deleted bin: %s", own(card.id), logbook.why(e))
                        return {"ok": False, "error": "The job did not start again: its saved progress could not be "
                                                      "moved to the Deleted bin (%s)." % logbook.why(e)}
                card.cancel = threading.Event()
                card.pause = threading.Event()
                card.pausing = False
                card.resume_from = resume_from
                card.state, card.wait = "queued", None
                if resume_from is None:
                    card.result = None
                    card.ops = _ops_public(card.job)
                else:                                     # the steps done before the pause stay done
                    card.result = None
                    for o in card.ops[resume_from:]:
                        o.update(state="waiting", done=0, of=None, secs=None)
                self._queue.append(("job", card.id))
                self._save(card)
                events.emit("job.state", id=own(card.id), state=own("queued"))
                self._ensure_worker()
                self._cv.notify_all()
                return {"ok": True}
            if what == "cancel":
                if card.state == "queued" and ("job", card.id) in self._queue:
                    self._queue.remove(("job", card.id))
                    card.state = "cancelled"
                    self._save(card)
                    events.emit("job.state", id=own(card.id), state=own("cancelled"))
                elif card.state in ACTIVE:
                    card.cancel.set()
                    self._cv.notify_all()
                return {"ok": True}
            # remove: DP22, to the Deleted bin
            if self._current == ("job", card.id):
                card.cancel.set()
                card.remove_after = True
                self._cv.notify_all()
                return {"ok": True}
            try:
                self._bin_paused(card.id)
                self._drop_folder(card)
            except (OSError, deleted.BinError) as e:
                _job_log.warn("job %s not removed: its files could not be moved to the Deleted bin: %s", own(card.id),
                              logbook.why(e))
                return {"ok": False, "error": "The job was not removed: its files could not be moved to the Deleted "
                                              "bin (%s)." % logbook.why(e)}
            if ("job", card.id) in self._queue:
                self._queue.remove(("job", card.id))
            del self._cards[card.id]
            _job_log.info("job %s removed to the Deleted bin", own(card.id))
            events.emit("job.state", id=own(card.id), state=own("removed"))
            return {"ok": True}

    # ------------------------------------------------------------------------------------------------ pack (S87)

    def pack(self, job_id: str, *, share_ok: Callable[[Path], bool], log: Callable[[], str] = lambda: "") -> dict:
        """S87 (DP30): packs a finished job's files into a 7z archive in the workspace's packed folder, cut into parts of
        at most 29.9 MB when it is larger, ready to upload: its share file, only while it passes the guard now
        (share_ok), and every file of its own workspace folder (local research material, which the owner shares by
        hand). `log` gives the job's own log as it may be copied, and it goes in too (S109), so that who gets the
        archive needs no second file. It runs in a thread of its own; the card shows its progress, then its parts.
        {"ok": True}, or
        {"ok": False, "error": ...}. ValueError for an unknown id."""
        with self._cv:
            card = self._cards.get(job_id) if isinstance(job_id, str) else None
            if card is None:
                raise ValueError("no such job")
            if card.packing is not None:
                return {"ok": True}
            if card.state != "done":
                return {"ok": False, "error": "Only a finished job can be packed."}
            share = (card.result or {}).get("share")
            cid = card.id
        entries: list[tuple[str, Path]] = []
        name = share.get("name") if isinstance(share, dict) else None
        if isinstance(name, str) and name.endswith(".json") and paths_mod.name_ok(name[:-5]):
            f = paths_mod.share_file(self.paths, name[:-5])
            if f.is_file():
                if not share_ok(f):
                    return {"ok": False, "error": "The job's share file does not pass the guard now, so nothing was "
                                                  "packed: never share it. Running the job again writes it afresh."}
                entries.append(("%s/%s" % (cid, f.name), f))
        local = self.paths.local / cid
        try:
            if local.is_dir():
                for f in sorted(local.rglob("*")):
                    if f.is_file() and not f.is_symlink():
                        entries.append(("%s/%s" % (cid, f.relative_to(local).as_posix()), f))
            total = sum(f.stat().st_size for _, f in entries)
        except OSError as e:
            return {"ok": False, "error": "The job's files could not be read: %s." % logbook.why(e)}
        if not entries:
            return {"ok": False, "error": "This job made no files to pack."}
        with self._cv:
            if card.packing is not None:
                return {"ok": True}
            if card.state != "done":
                return {"ok": False, "error": "Only a finished job can be packed."}
            card.packing = {"done": 0, "of": total}
            card.packed = None
        events.emit("job.state", id=own(cid), state=own(card.state))
        threading.Thread(target=self._pack_run, args=(card, entries, total, log), name="datapiler-pack",
                         daemon=True).start()
        return {"ok": True}

    def packed_part(self, job_id: str, part: int) -> bytes:
        """S106 (DP30): one part of a job's last pack, for the page to download. The parts are the ones the pack made,
        by their place in it: no name comes from outside. LookupError when the job has no such part, or when the file
        in the packed folder is no longer the one that was made."""
        with self._cv:
            card = self._cards.get(job_id)
            made = (card.packed or {}).get("parts", []) if card is not None and card.packing is None else []
            if not 0 <= part < len(made):
                raise LookupError("no such part")
            name, size = made[part]["name"], made[part]["size"]
        try:
            data = fileio.read_limited(self.paths.packed / name, size)
        except (OSError, fileio.TooLarge):
            data = b""
        if len(data) != size:
            raise LookupError("the part changed")
        return data

    def _pack_run(self, card: _Card, entries: list[tuple[str, Path]], total: int, log: Callable[[], str]) -> None:
        t0 = time.monotonic()
        last = [0.0]

        def progress(done: int, of: int) -> None:
            now = time.monotonic()
            if now - last[0] >= 0.25 or done >= of:
                last[0] = now
                with self._cv:
                    card.packing = {"done": done, "of": of}

        try:
            with tempfile.TemporaryDirectory(prefix=".pack-", dir=self.paths.workspace) as work:
                said = log().encode("utf-8")
                arc = "%s/%s.log" % (card.id, card.id)
                if said and all(name != arc for name, _ in entries):
                    src = Path(work) / "job.log"
                    src.write_bytes(said)
                    entries, total = entries + [(arc, src)], total + len(said)
                parts = sevenzip.write(entries, self.paths.packed, card.id, progress=progress)
            sizes = [p.stat().st_size for p in parts]
            packed = {"parts": [{"name": p.name, "size": n} for p, n in zip(parts, sizes)], "files": len(entries),
                      "bytes": total, "size": sum(sizes), "at": time.time()}
            _job_log.info("job %s: %s files, %s bytes, packed into %s 7z part(s), %s bytes in all, in the workspace's "
                          "packed folder (local) in %s s", own(card.id), logbook.n(len(entries)), logbook.n(total),
                          logbook.n(len(parts)), logbook.n(sum(sizes)), logbook.n(round(time.monotonic() - t0, 1)))
        except sevenzip.PackError as e:
            packed = {"error": "The files could not be packed: %s." % e, "at": time.time()}
            _job_log.warn("job %s: its files could not be packed: %s", own(card.id), own(str(e)))
        except OSError as e:
            packed = {"error": "The files could not be packed: %s." % logbook.why(e), "at": time.time()}
            _job_log.warn("job %s: its files could not be packed: %s", own(card.id), logbook.why(e))
        except Exception as e:
            packed = {"error": "The files could not be packed: an internal error (%s)." % logbook.why(e),
                      "at": time.time()}
            _job_log.error("job %s: packing failed: an internal error (%s)", own(card.id), logbook.why(e))
        with self._cv:
            card.packing = None
            card.packed = packed
            self._cv.notify_all()
        events.emit("job.state", id=own(card.id), state=own(card.state))

    def cards(self) -> list[dict]:
        """/api/state "jobs", in the order they were added. S66: a result's "kept" (what Resume goes on from) is
        shown only while its file is still there."""
        with self._lock:
            listed = [(c.public(), c) for c in self._cards.values()]
        counts = self._version_counts()
        cur = versions.key_of(self._prov())
        out = []
        pos = {cid: k for k, cid in enumerate(getattr(self, "_order", []))}
        for c, card in listed:
            c["pos"] = pos.get(c["id"])          # S74: its place in the owner's order; None: newer than the order
            c["done_now"] = c["id"] in self._done_now and c.get("state") == "done"   # S92: finished this session
            # DP23 (S71): the version its data is of, an update line when the game has changed since, and how many
            # versions it kept reads for (two or more can be compared)
            ran = card.ran
            c["version"] = versions.label(ran["key"]) if ran and ran.get("key") else None
            c["update"] = self._update_of(card, cur) if c.get("state") not in ACTIVE else None
            c["versions"] = counts.get(c["id"], 0)
            out.append(c)
        for c in out:
            r = c.get("result")
            if not r or c.get("state") not in ("failed", "cancelled", "stopped"):
                continue
            f = self._folder(c["id"]) / MAPS_FILE
            if not f.exists():
                r["kept"] = None
            elif not r.get("kept"):
                # a run before 0.2.14 kept maps without a summary: count them from the file
                n = self._kept_count(f)
                r["kept"] = {"maps": n, "of": None, "next": None, "next_n": None} if n else None
        return out

    def _kept_count(self, f: Path) -> int:
        """The maps a progress file holds (its lines after the header), cached by its size and time."""
        try:
            st = f.stat()
        except OSError:
            return 0
        key = (str(f), st.st_size, st.st_mtime_ns)
        hit = self._kept_cache.get(str(f))
        if hit and hit[0] == key:
            return hit[1]
        try:
            with open(f, "rb") as fh:
                n = max(0, sum(1 for line in fh if line.strip()) - 1)
        except OSError:
            n = 0
        self._kept_cache[str(f)] = (key, n)
        return n

    # ------------------------------------------------------------------------------------------------ Extract

    def run_extract(self, rows: Sequence[str], *, load_maps: bool = False,
                    confirm_maps: int | None = None, confirm_devkit: bool = False) -> dict:
        """Queue the ticked rows (server and devkit rows first); guided rows show their steps and wait for the inbox.
        {"ok": True} or {"ok": False, "ask": {...}}: the maps to load, or EldenNet's words on safe use before the first
        reading of the game's text (S101). ValueError for an unknown row."""
        wanted = list(rows)
        known = {x.id for x in catalogue.ROWS}
        for r in wanted:
            if not isinstance(r, str) or r not in known:
                raise ValueError("not a row of the catalogue")
        chosen = [r for r in catalogue.ROWS if r.id in wanted]
        server = [r for r in chosen if "guided" not in r.sources]
        guided = [r for r in chosen if "guided" in r.sources]
        if any("devkit" in r.sources for r in server) and not confirm_devkit and not self._devkit_told():
            return {"ok": False, "ask": {"devkit": True, "text": (
                "This reads your game's own files through EldenNet's devkit.\n\n%s\n\nGo on?"
                % devkit_text.DISCLOSURE)}}
        maps: list[str] | None = None
        if load_maps and any(r.needs_maps for r in server):
            try:
                maps = self.link.map_ids()
            except link_mod.LinkError:
                maps = None
            if maps is not None:
                maps = [m for m in maps if isinstance(m, str) and link_mod.MAP_RX.fullmatch(m)]
                if len(maps) > MAP_QUESTION and confirm_maps != len(maps):
                    ask = {"maps": len(maps), "text": (
                        "Map placements loads %s maps in Smithbox first, ten at a time. Smithbox's view changes, "
                        "not its data, and loading may take an hour or more. Run?" % "{:,}".format(len(maps)))}
                    with self._lock:
                        self._ask = ask
                    return {"ok": False, "ask": ask}
        with self._cv:
            self._ask = None
            if not any(kind == "extract" for kind, _ in self._queue) and \
                    not (self._current and self._current[0] == "extract"):
                self._extract_cancel = threading.Event()
            queued = 0
            for r in server:
                st = self._rows[r.id]
                if st.state in ("queued", "running"):
                    continue
                self._rows[r.id] = _RowState(r.id, state="queued")
                if maps:
                    self._row_maps[r.id] = list(maps)
                else:
                    self._row_maps.pop(r.id, None)
                self._queue.append(("extract", r.id))
                queued += 1
                events.emit("extract.row", row=own(r.id), state=own("queued"), done=0, of=None)
            for r in guided:
                if not r.containers:
                    continue
                st = self._rows[r.id]
                if st.state == "waiting_export":
                    continue
                self._rows[r.id] = _RowState(r.id, state="waiting_export", started=time.time(),
                                             waiting_for=set(r.containers),
                                             progress={"done": 0, "of": len(r.containers), "unit": "containers"})
                events.emit("extract.row", row=own(r.id), state=own("waiting_export"), done=0,
                            of=len(r.containers))
            if queued:
                self._ensure_worker()
                self._cv.notify_all()
        _extract_log.info("Extract run: %s server rows queued, %s guided rows wait for their exports",
                          logbook.n(len(server)), logbook.n(sum(1 for r in guided if r.containers)))
        return {"ok": True}

    def cancel_extract(self) -> None:
        with self._cv:
            self._extract_cancel.set()
            for kind, rid in list(self._queue):
                if kind == "extract":
                    self._queue.remove((kind, rid))
                    self._rows[rid].state = "cancelled"
                    events.emit("extract.row", row=own(rid), state=own("cancelled"), done=0, of=None)
            for st in self._rows.values():
                if st.state == "waiting_export":
                    st.state = "cancelled"
                    events.emit("extract.row", row=own(st.id), state=own("cancelled"), done=0, of=None)
            self._ask = None
            self._cv.notify_all()
        _extract_log.info("Extract run cancelled")

    def _grey(self, row: catalogue.Row, st: _RowState) -> str | None:
        if "guided" in row.sources:
            return None if row.containers else "the text container of these names is not confirmed yet"
        if st.wait:
            return st.wait
        if "devkit" in row.sources:
            if devkit_text.there(self.devkit_dir() or "") is None:
                return devkit_text.missing()
            return self._no_game()
        reason = LINK_WAITS.get(getattr(self.link, "state", "off"))
        if reason:
            return reason
        if row.needs_maps and self._map_hint:
            return self._map_hint
        return None

    def extract_state(self) -> dict:
        """/api/state "extract": the running row, each row's state, the pending map question."""
        with self._lock:
            running = self._current[1] if self._current and self._current[0] == "extract" else None
            return {"running": running,
                    "rows": [self._rows[r.id].public(self._grey(r, self._rows[r.id])) for r in catalogue.ROWS],
                    "ask": dict(self._ask) if self._ask else None}

    def _on_import(self, topic: str, data: dict) -> None:
        container = data.get("container")
        if not data.get("ok") or not isinstance(container, str):
            return
        with self._lock:
            for r in catalogue.ROWS:
                st = self._rows[r.id]
                if st.state != "waiting_export" or container not in st.waiting_for:
                    continue
                st.waiting_for.discard(container)
                entries = data.get("entries")
                st.entries += entries if isinstance(entries, int) and not isinstance(entries, bool) else 0
                done = len(r.containers) - len(st.waiting_for)
                st.progress = {"done": done, "of": len(r.containers), "unit": "containers"}
                if not st.waiting_for or done >= 1:      # one export suffices (S42): any of its containers
                    st.waiting_for.clear()
                    st.state = "done"
                    st.progress = None
                    st.result = {"count": st.entries, "unit": "entries", "secs": round(time.time() - st.started, 1)}
                _extract_log.info("%s: the export of %s arrived (%s of %s)", own(r.name), own(container),
                                  logbook.n(done), logbook.n(len(r.containers)))
                events.emit("extract.row", row=own(r.id), state=own(st.state), done=done, of=len(r.containers))

    # ------------------------------------------------------------------------------------------------ outputs

    def made_by(self) -> dict[str, Own]:
        """Output files, relative to the workspace or the share folder, and what made each: a job id, "Extract"
        or "guided import"."""
        out: dict[str, Own] = {}
        for rid in (r.id for r in catalogue.ROWS if "server" in r.sources):
            out["local/extract/%s.json" % rid] = own("Extract")
        for name in catalogue.share_names():
            out["%s.json" % name] = own("Extract")
        with self._lock:
            for c in self._cards.values():
                if c.job is None:
                    continue
                for o in c.job.ops:
                    if o["op"] == "write_local":
                        out["local/%s/%s.json" % (c.id, o["name"])] = own(c.id)
                if c.job.share_name:
                    out["%s.json" % c.job.share_name] = own(c.id)
        return out

    def busy(self) -> dict | None:
        """{"kind": "job" or "extract", "id": ..., "title": ...} while something runs."""
        with self._lock:
            if self._current is None:
                return None
            kind, ident = self._current
            if kind == "job":
                card = self._cards.get(ident)
                return {"kind": "job", "id": ident, "title": card.title if card else None}
            return {"kind": "extract", "id": ident, "title": catalogue.row(ident).name}

    # ------------------------------------------------------------------------------------------------ stopping

    def _wake(self, topic: str, data: dict) -> None:
        with self._cv:
            self._cv.notify_all()

    def _on_stopping(self, topic: str, data: dict) -> None:
        with self._cv:
            self._stopping = True
            self._cancel_current()
            self._cv.notify_all()

    def _cancel_current(self) -> None:
        if self._current is None:
            return
        kind, ident = self._current
        if kind == "job":
            card = self._cards.get(ident)
            if card is not None:
                card.cancel.set()
        else:
            self._extract_cancel.set()

    def stop(self, *, cancel: bool, timeout: float = 3.0) -> None:
        """For Quit: cancel between calls, wait up to timeout. Jobs still queued show "stopped"."""
        with self._cv:
            self._stopping = True
            if cancel:
                self._cancel_current()
            self._cv.notify_all()
            worker = self._worker
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=max(0.0, timeout))
        with self._cv:
            for kind, ident in list(self._queue):
                if kind == "job" and ident in self._cards:
                    card = self._cards[ident]
                    card.state = "stopped"
                    self._save(card)
                elif kind == "extract":
                    self._rows[ident].state = "cancelled"
            self._queue.clear()
        for unsub in self._unsubs:
            unsub()
        self._unsubs = []

    # ------------------------------------------------------------------------------------------------ the worker

    def _ensure_worker(self) -> None:
        if self._stopping or (self._worker is not None and self._worker.is_alive()):
            return
        self._worker = threading.Thread(target=self._loop, name="datapiler-runner", daemon=True)
        self._worker.start()

    def _loop(self) -> None:
        while True:
            with self._cv:
                while not self._queue and not self._stopping:
                    self._cv.wait()
                if self._stopping:
                    return
                item = self._queue.popleft()
                self._current = item
            try:
                if item[0] == "job":
                    self._run_job(item[1])
                else:
                    self._run_row(item[1])
            except Exception as e:
                _job_log.error("the runner met an internal error: %s", logbook.why(e))
            finally:
                with self._cv:
                    self._current = None
                    if item[0] == "job":
                        card = self._cards.get(item[1])
                        if card is not None and card.remove_after:
                            try:
                                self._drop_folder(card)
                            except (OSError, deleted.BinError) as e:
                                card.remove_after = False
                                _job_log.warn("job %s not removed: its files could not be moved to the Deleted bin: "
                                              "%s", own(card.id), logbook.why(e))
                            else:
                                del self._cards[card.id]
                                _job_log.info("job %s removed to the Deleted bin", own(card.id))
                                events.emit("job.state", id=own(card.id), state=own("removed"))
                    self._cv.notify_all()

    def _link_reason(self) -> str | None:
        state = getattr(self.link, "state", "off")
        if state != "on":
            return LINK_WAITS.get(state, LINK_WAITS["off"])
        try:
            g = self.game()
            if g.running:
                return LINK_WAITS["blocked"]
        except Exception:
            return LINK_WAITS["blocked"]
        return None

    def _wait_for_link(self, cancel: threading.Event, say: Callable[[str | None], None]) -> bool:
        """Wait until the link is on and the game closed. False when cancelled or stopping."""
        said: str | None = None
        while True:
            if cancel.is_set() or self._stopping:
                return False
            reason = self._link_reason()
            if reason is None:
                if said is not None:
                    say(None)
                return True
            if reason != said:
                say(reason)
                said = reason
            with self._cv:
                if cancel.is_set() or self._stopping:
                    return False
                self._cv.wait(WAIT_POLL)

    def _wait_for_game(self, cancel: threading.Event, say: Callable[[str | None], None]) -> bool:
        """S98: wait until the game is closed (a check that raises counts as running). False when cancelled or
        stopping."""
        said: str | None = None
        while True:
            if cancel.is_set() or self._stopping:
                return False
            if not self._game_runs():
                if said is not None:
                    say(None)
                return True
            if said is None:
                say(GAME_WAIT)
                said = GAME_WAIT
            with self._cv:
                if cancel.is_set() or self._stopping:
                    return False
                self._cv.wait(WAIT_POLL)

    def _game_runs(self) -> bool:
        try:
            return bool(self.game().running)
        except Exception:
            return True

    def _build_reason(self) -> str | None:
        """DP20 (S64): with the setting on, why a map job may not load maps now: Smithbox runs as its Vulkan build and
        not as its OpenGL build. None when it may, or when the process list cannot be read."""
        try:
            if not self.map_opengl():
                return None
        except Exception:
            return None
        rs = smithbox_mod.seen()
        if not rs:
            return None
        names = [r.name.lower() for r in rs if isinstance(r.name, str)]
        if any("opengl" in n for n in names) or not any("vulkan" in n for n in names):
            return None
        return ("Smithbox runs as its Vulkan build, and map jobs run on its OpenGL build only (Settings): close "
                "Smithbox, start Smithbox.OpenGL.exe from Smithbox's folder with the same project, keep its Map Editor "
                "tab in front, and the job goes on")

    def _wait_for_build(self, ctx: _Ctx) -> bool:
        """Wait until _build_reason clears (S64). False when cancelled or stopping."""
        said: str | None = None
        while True:
            if ctx.cancel.is_set() or self._stopping:
                return False
            reason = self._build_reason()
            if reason is None:
                if said is not None:
                    # Smithbox was just started again: give it time to open its project before asking for maps, as
                    # a map job started at once met UNAVAILABLE (2026-11-14).
                    if not self._wait_for_maps(ctx):
                        return False
                    ctx.on_wait(None)
                return True
            if reason != said:
                ctx.on_wait(reason)
                said = reason
            with self._cv:
                if ctx.cancel.is_set() or self._stopping:
                    return False
                self._cv.wait(WAIT_POLL)

    def _wait_for_maps(self, ctx: _Ctx) -> bool:
        """After a switch of Smithbox's build: wait, up to MAPS_READY_WAIT seconds, until its server lists the
        project's maps; then the job goes on either way, and load_maps says what is wrong if anything is."""
        ctx.on_wait("waiting for Smithbox to open its project and its server to answer")
        end = time.monotonic() + MAPS_READY_WAIT
        while time.monotonic() < end:
            if ctx.cancel.is_set() or self._stopping:
                return False
            try:
                if self.link.all_maps():
                    return True
            except link_mod.LinkError:
                pass
            with self._cv:
                if ctx.cancel.is_set() or self._stopping:
                    return False
                self._cv.wait(MAPS_READY_POLL)
        return True

    # ---- a job

    def _run_job(self, job_id: str) -> None:
        with self._lock:
            card = self._cards.get(job_id)
            if card is None or card.job is None:
                return
            job, cancel = card.job, card.cancel
            card.state = "running"
            self._save(card)
        events.emit("job.state", id=own(job_id), state=own("running"))
        jl = logbook.for_job(own(job_id))
        started = time.monotonic()

        def on_op(i: int, state: str, done: int, of: int | None, secs: float | None) -> None:
            with self._lock:
                o = card.ops[i]
                changed = o["state"] != state
                o.update(state=state, done=done, of=of, secs=secs)
                if changed:
                    self._save(card)
            events.emit("job.op", id=own(job_id), n=i, state=own(state), done=done, of=of)

        def on_wait(reason: str | None) -> bool:
            with self._lock:
                card.wait = reason
                card.state = "waiting" if reason else "running"
                self._save(card)
            if reason:
                jl.info("waits: %s", own(reason))
            events.emit("job.state", id=own(job_id), state=own(card.state))
            return True

        ctx = _Ctx(job=job, builtin=False, row=None, cancel=cancel, log=jl, on_op=on_op, on_wait=on_wait, card=card,
                   pause=card.pause)
        try:
            jl.info("started: %s operations", logbook.n(len(job.ops)))
            self._open_progress(ctx, job_id)
            self._version_start(ctx)
            start = 0
            if card.resume_from is not None:
                doc, why = self._paused_doc(card)
                if doc is not None:
                    start = self._restore_paused(ctx, card, doc)
                    jl.info("goes on from op %s, where it paused; the %s operations before it are kept", start,
                            logbook.n(start))
                else:
                    jl.warn("does not go on from where it paused (%s): it runs from the beginning", own(why))
                    with self._lock:
                        card.ops = _ops_public(job)
            outcome, fail = self._execute(ctx, start)
            if outcome == "done" and ctx.progress is not None:
                ctx.progress.clear()
            version, changes, ran = self._version_done(ctx) if outcome == "done" else (None, None, None)
            secs = time.monotonic() - started
            saved = self._save_paused(ctx, card, fail["at"]) if outcome == "paused" and fail is not None else False
            with self._lock:
                card.wait = None
                if outcome == "done":
                    share = ctx.share
                    card.result = {"share": share, "local": list(ctx.local), "failed": None, "version": version,
                                   "changes": changes}
                    card.ran = ran
                    card.state = "done"
                    self._done_now.add(card.id)    # S92: the page leaves it unfolded this session
                    jl.info("done in %s s: %s local files, %s", logbook.n(secs), logbook.n(len(ctx.local)),
                            own("a share file" if share else "no share file"))
                elif outcome == "paused":
                    assert fail is not None
                    at = fail["at"]
                    card.result = {"share": None, "local": list(ctx.local), "failed": None, "kept": self._kept(ctx),
                                   "paused": {"at": at, "of": len(job.ops)} if saved else None}
                    card.state = "paused" if saved else "stopped"
                    for o in card.ops[at:]:
                        if o["state"] in ("running", "waiting", "cancelled"):
                            o.update(state="waiting", done=0, of=None, secs=None)
                    jl.info("paused before op %s of %s, after the step running then finished", at,
                            logbook.n(len(job.ops)))
                elif outcome == "failed":
                    assert fail is not None
                    card.result = {"share": None, "local": list(ctx.local), "failed": fail, "kept": self._kept(ctx)}
                    card.state = "failed"
                    jl.error("failed at op %s (%s): %s", fail["op"], own(job.ops[fail["op"]]["op"]),
                             own(fail["why"]))
                else:
                    card.result = {"share": None, "local": list(ctx.local), "failed": None, "kept": self._kept(ctx)}
                    card.state = "stopped" if self._stopping and not card.remove_after else "cancelled"
                    jl.info("%s between calls", own(card.state))
                    for o in card.ops:
                        if o["state"] in ("running", "waiting"):
                            o["state"] = "cancelled"
                card.pausing = False
                card.resume_from = None
                self._save(card)
                if outcome == "done":
                    try:
                        self._paused_file(job_id).unlink()        # S84: the pause point is used up
                    except FileNotFoundError:
                        pass
                    except OSError as e:
                        jl.warn("the used pause point stays in the workspace: %s", logbook.why(e))
            events.emit("job.state", id=own(job_id), state=own(card.state))
        finally:
            jl.close()

    # ---- DP23 (S71): game versions

    def _version_start(self, ctx: _Ctx) -> None:
        """The run's version, from the provenance at its start; and when the job's last completed run was on another
        one, that run's record, so that what this run reads is compared with what it read."""
        ctx.vprov = self._prov()
        ctx.vkey = versions.key_of(ctx.vprov)
        with self._lock:
            ran = ctx.card.ran if ctx.card is not None else None
        if ran and ran.get("key") and ctx.vkey and ran["key"] != ctx.vkey:
            ctx.prior = ran
            ctx.log.info("the last run was on %s and this one is on %s: what it reads is compared with what that run "
                         "read", own(versions.label(ran["key"])), own(versions.label(ctx.vkey)))

    def _kept_param(self, ctx: _Ctx, o: dict, cols: list[tuple[str, str]]) -> dict | None:
        """The last version's kept read of this fetch_rows, when this run is on a version of the same regulation and
        Smithbox build and the read is of the same job file and fields; else None (the rows are read)."""
        prior = ctx.prior
        if ctx.builtin or prior is None or ctx.vkey is None or not versions.params_same(prior["key"], ctx.vkey):
            return None
        p = self.paths
        folder = versions.find(p, prior["key"])
        doc = versions.load_read(p, folder, ctx.job.id, o["as"])
        if doc is None or doc["kind"] != "fetch_rows" or doc["job_sha256"] != ctx.job.sha256 or \
                doc["param"] != o["param"] or doc["columns"] != [{"name": c, "type": t} for c, t in cols]:
            return None
        if ctx.job.share_name is not None and doc.get("listed") is None:
            return None                                    # check 6 needs the param's rows as Smithbox lists them
        if doc.get("listed") == 0:
            return None                                    # S141: LIKELY read while the project wasn't loaded
        doc["_folder"] = folder
        return doc

    def _before_write(self, ctx: _Ctx) -> None:
        """Before a run on a new version writes its first output, the job's outputs of the last version (its workspace
        files and its share file, by the names its write operations give) move into that version's folder, once, so
        that nothing of that version is written over. Raises _Fail, writing nothing, when they cannot."""
        prior = ctx.prior
        if ctx.builtin or prior is None or prior.get("moved"):
            return
        from .guard import counts_entry, forget_counts

        p = self.paths
        old = versions.label(prior["key"])
        share = entry = None
        try:
            local = [(paths_mod.local_file(p, ctx.job.id, o["name"]), o["name"] + ".json")
                     for o in ctx.job.ops if o["op"] == "write_local"]
            if any(o["op"] == "probe_exe" for o in ctx.job.ops):        # S98: the run's record
                local.append((paths_mod.local_file(p, ctx.job.id, jobs.PROBE_RUN), jobs.PROBE_RUN + ".json"))
            if ctx.job.share_name:
                share = (paths_mod.share_file(p, ctx.job.share_name), ctx.job.share_name + ".json")
                entry = counts_entry(p.share_counts, share[1])
            folder = versions.ensure(p, prior["key"])
            n = versions.keep_outputs(p, folder, ctx.job.id, local, share, entry)
        except (OSError, ValueError, deleted.BinError) as e:
            raise _Fail("the outputs of %s could not be moved into that version's folder, so nothing is written over "
                        "them: %s" % (old, logbook.why(e))) from None
        if share is not None and not share[0].exists() and entry is not None:
            try:
                forget_counts(p.share_counts, share[1])
            except OSError as e:
                ctx.log.warn("the moved share file's row counts stay recorded: %s", logbook.why(e))
        with self._lock:
            prior["moved"] = True
            if ctx.card is not None:
                self._save(ctx.card)
        if n:
            ctx.log.info("the outputs of %s (%s files) moved into that version's folder in the workspace before this "
                         "run writes its own", own(old), logbook.n(n))
            events.emit("versions.changed")

    def _version_done(self, ctx: _Ctx) -> tuple[str | None, dict | None, dict]:
        """A completed run: what it read is kept for its version, compared with the last version's when the job last
        ran on another one (a change report in the workspace), and recorded as the job's last completed run. (the
        version's label, the card's summary of the changes, the record)."""
        key = ctx.vkey
        ran = {"key": key, "at": time.time(), "kept": False, "moved": False}
        if key is None:
            ctx.log.warn("the provenance block is not complete, so what this run read is not kept by game version")
            return None, None, ran
        p = self.paths
        here = versions.label(key)
        folder = None
        try:
            folder = versions.ensure(p, key)
            n = versions.write_reads(p, folder, ctx.job.id, ctx.job.sha256, ctx.vprov,
                                     [ctx.reads[k] for k in sorted(ctx.reads)])
            ran["kept"] = True
            if n:
                ctx.log.info("what this run read is kept for %s: %s tables", own(here), logbook.n(n))
        except (OSError, ValueError) as e:
            ctx.log.warn("what this run read could not be kept for %s: %s", own(here), logbook.why(e))
        self._vcount = None
        changes = None
        if ctx.prior is not None and folder is not None and ran["kept"] and ctx.reads:
            old_key = ctx.prior["key"]
            try:
                report = versions.compare(p, ctx.job.id, versions.find(p, old_key), folder, a_key=old_key)
                where = versions.write_report(p, folder, ctx.job.id, report)
            except (OSError, ValueError) as e:
                ctx.log.warn("the change report could not be made: %s", logbook.why(e))
            else:
                changes = {"from": report["from"]["label"], "to": report["to"]["label"], "lines": report["lines"],
                           "report": where}
                for line in report["lines"]:
                    ctx.log.info("changes since %s: %s", own(changes["from"]), own(line))
        return here, changes, ran

    # ---- an Extract row

    def _builtin_job(self, row_id: str) -> jobs.Job:
        ops = catalogue.ops_for(row_id)
        maps = self._row_maps.get(row_id)
        if maps:
            ops = [{"op": "load_maps", "maps": list(maps)}] + ops
        doc = {"format": jobs.FORMAT, "id": catalogue.job_id(row_id), "title": catalogue.row(row_id).name,
               "ops": ops}
        raw = json.dumps(doc, ensure_ascii=True).encode("ascii")
        job = jobs.check(raw, known_ids=(), share_names={}, builtin=True)
        return replace(job, sha256=jobs.canonical_sha256(ops))

    def _run_row(self, row_id: str) -> None:
        row = catalogue.row(row_id)
        with self._lock:
            st = self._rows[row_id]
            if st.state != "queued":
                return
            cancel = self._extract_cancel
            st.started = time.time()                       # "running" once its first operation starts
        started = time.monotonic()
        try:
            job = self._builtin_job(row_id)
        except jobs.JobRefused:
            with self._lock:
                st.state, st.error = "failed", "an internal error (the row's built-in job did not pass its check)"
            _extract_log.error("%s: its built-in job did not pass the check", own(row.name))
            return

        def on_op(i: int, state: str, done: int, of: int | None, secs: float | None) -> None:
            unit = UNITS[job.ops[i]["op"]]
            with self._lock:
                if st.state == "queued":
                    st.state, st.wait = "running", None
                if state == "running" and unit in ("rows", "maps", UNITS["index_places"]) and \
                        job.ops[i]["op"] in jobs.READS:
                    st.progress = {"done": done, "of": of, "unit": unit}
            events.emit("extract.row", row=own(row_id), state=own("running"), done=done, of=of)

        def on_wait(reason: str | None) -> bool:
            with self._lock:
                st.wait = reason
                st.state = "queued" if reason else "running"
            if reason:
                _extract_log.info("%s waits: %s", own(row.name), own(reason))
            events.emit("extract.row", row=own(row_id), state=own(st.state), done=0, of=None)
            return True

        ctx = _Ctx(job=job, builtin=True, row=row_id, cancel=cancel, log=_extract_log, on_op=on_op, on_wait=on_wait)
        outcome, fail = self._execute(ctx)
        secs = round(time.monotonic() - started, 1)
        with self._lock:
            st.wait = None
            st.progress = None
            if outcome == "done":
                st.state = "done"
                st.result = {"count": ctx.fetched, "unit": ctx.unit, "secs": secs}
                if ctx.note is not None:
                    st.result["note"] = ctx.note
                if row.needs_maps:
                    self._map_hint = None
                _extract_log.info("%s done: %s %s in %s s", own(row.name), logbook.n(ctx.fetched), own(ctx.unit),
                                  logbook.n(secs))
            elif outcome == "failed":
                assert fail is not None
                st.state = "failed"
                st.error = fail["why"]
                if "devkit" in row.sources and catalogue.ops_for(row.id)[fail["op"]]["op"] == "write_share":     # S101
                    st.error = "%s are read, but the file with their counts was not written: %s" % (
                        "the texts" if row.id == "game_text" else "the characters", fail["why"])
                _extract_log.error("%s failed at op %s (%s): %s", own(row.name), fail["op"],
                                   own(job.ops[fail["op"]]["op"]), own(fail["why"]))
            else:
                st.state = "cancelled"
                _extract_log.info("%s cancelled between calls", own(row.name))
        events.emit("extract.row", row=own(row_id), state=own(st.state), done=ctx.fetched, of=None)

    # ------------------------------------------------------------------------------------------------ the ops

    def _halt(self, ctx: _Ctx, i: int) -> tuple[str, dict | None]:
        """S84: how a run that stops before step i ends: paused there when the owner paused it, else cancelled."""
        if ctx.pause is not None and ctx.pause.is_set() and not self._stopping:
            return "paused", {"at": i}
        return "cancelled", None

    def _execute(self, ctx: _Ctx, start: int = 0) -> tuple[str, dict | None]:
        """("done" | "failed" | "cancelled" | "paused", the failure or {"at": the step to go on from}). S84: from step
        `start` on (a resumed run); a pause takes effect between steps."""
        job = ctx.job
        refused = self._name_refused(job) if start == 0 and not ctx.builtin else None
        if refused is not None:
            ctx.on_op(refused["op"], "failed", 0, None, None)
            return "failed", refused
        reads = next((i for i, o in enumerate(job.ops) if i >= start and o["op"] in READS_GAME), None)
        no_game = self._no_game() if reads is not None else None
        if no_game is not None:                            # S130: before the steps that would be read for nothing
            ctx.on_op(reads, "failed", 0, None, None)
            return "failed", {"op": reads, "why": no_game, "check": None, "where": None}
        for i, o in enumerate(job.ops):
            if i < start:
                continue
            op = o["op"]
            while True:
                if ctx.pause is not None and ctx.pause.is_set() or ctx.cancel.is_set() or self._stopping:
                    return self._halt(ctx, i)
                if op in jobs.LINK_OPS and not self._wait_for_link(ctx.cancel, ctx.on_wait):
                    return self._halt(ctx, i)
                if op == "load_maps" and not ctx.builtin and not self._wait_for_build(ctx):
                    return self._halt(ctx, i)
                if op in GAME_CLOSED and not self._wait_for_game(ctx.cancel, ctx.on_wait):
                    return self._halt(ctx, i)
                ctx.on_op(i, "running", 0, None, None)
                t0 = time.monotonic()
                try:
                    done, of = self._op(ctx, i, o)
                except (link_mod.LinkOff, link_mod.LinkBlocked, link_mod.LibsMissing):
                    ctx.on_op(i, "waiting", 0, None, None)
                    with self._cv:
                        self._cv.wait(WAIT_POLL)
                    continue                               # the link went off: wait, then run this op again
                except (link_mod.LinkCancelled, _Cancelled):
                    outcome = self._halt(ctx, i)
                    ctx.on_op(i, "waiting" if outcome[0] == "paused" else "cancelled", 0, None, None)
                    return outcome
                except GuardFailed as e:
                    ctx.on_op(i, "failed", 0, None, round(time.monotonic() - t0, 1))
                    return "failed", {"op": i, "why": _guard_why(e), "check": e.check, "where": e.where or None}
                except _Fail as e:
                    ctx.on_op(i, "failed", 0, None, round(time.monotonic() - t0, 1))
                    return "failed", {"op": i, "why": str(e.why), "check": e.check, "where": e.where}
                except link_mod.LinkError as e:
                    ctx.on_op(i, "failed", 0, None, round(time.monotonic() - t0, 1))
                    # S130: Smithbox reads the game from its folder, and then answers with a bare UNKNOWN
                    gone = self._no_game() if self.game_dir() else None
                    return "failed", {"op": i, "why": "%s - %s" % (e, gone) if gone else str(e), "check": None,
                                      "where": None}
                except Exception as e:
                    ctx.on_op(i, "failed", 0, None, round(time.monotonic() - t0, 1))
                    return "failed", {"op": i, "why": "an internal error (%s)" % logbook.why(e), "check": None,
                                      "where": None}
                secs = round(time.monotonic() - t0, 1)
                ctx.on_op(i, "done", done, of, secs)
                if ctx.builtin:
                    ctx.log.debug("op %s %s: %s %s in %s s", i, own(op), logbook.n(done), own(UNITS[op]),
                                  logbook.n(secs))
                else:
                    ctx.log.info("op %s %s: %s %s in %s s", i, own(op), logbook.n(done), own(UNITS[op]),
                                 logbook.n(secs))
                break
        if ctx.share is not None:
            i, name, data, declared, coverage, labels = ctx.share
            try:
                written = self.guard.write(self.paths.share, name, data, declared=declared, coverage=coverage,
                                           labels=labels)
            except GuardFailed as e:
                ctx.share = None
                ctx.on_op(i, "failed", 0, None, None)
                return "failed", {"op": i, "why": _guard_why(e), "check": e.check, "where": e.where or None}
            except OSError as e:
                ctx.share = None
                ctx.on_op(i, "failed", 0, None, None)
                return "failed", {"op": i, "why": "the share file could not be written: %s" % logbook.why(e),
                                  "check": None, "where": None}
            try:
                from .guard import record_counts
                record_counts(self.paths.share_counts, written.name, written.sha256, coverage, labels)
            except (OSError, ValueError) as e:
                ctx.log.warn("the share file's row counts could not be kept, so Outputs lists it apart until the job "
                             "runs again: %s", logbook.why(e))
            ctx.share = {"name": written.name, "size": written.size, "sha256": written.sha256}
        return "done", None

    def _name_refused(self, job: jobs.Job) -> dict | None:
        """S104: a job whose own name for something the guard would refuse at the end fails at once, before it reads
        anything. The name is the job file's; the game's text is not said."""
        for i, o in enumerate(job.ops):
            if o["op"] != "write_share":
                continue
            bad = self.guard.name_refused(job.id, {t: o["columns"][t] for t in o["tables"]})
            if bad is not None:
                check, kind, name = bad
                return {"op": i, "check": check, "where": None, "why":
                        "nothing was read, because the guard would refuse the share file at the end: the job has `%s` as "
                        "%s, and %s. The job file has to be corrected" % (
                            name, "its id" if kind == "id" else "the name of a %s" % kind,
                            "those letters are in one of the game's names" if check == 3 else
                            "that is a path, a name of the PC's or its user's, or an address")}
        return None

    def _op(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        op = o["op"]
        if op == "fetch_rows":
            return self._fetch_rows(ctx, i, o)
        if op == "check_fields":
            return self._check_fields(ctx, i, o)
        if op == "read_map_tiles":
            return self._read_map_tiles(ctx, i, o)
        if op == "check_map_tiles":
            return self._check_map_tiles(ctx, i, o)
        if op == "check_game_tiles":
            return self._check_game_tiles(ctx, i, o)
        if op == "unpack_game_file":
            return self._unpack_game_file(ctx, i, o)
        if op == "make_map_overview":
            return self._make_map_overview(ctx, i, o)
        if op == "probe_exe":
            return self._probe_exe(ctx, i, o)
        if op == "read_text":
            return self._read_text(ctx, i, o)
        if op == "draw_heights":
            return self._draw_heights(ctx, i, o)
        if op == "draw_floor":
            return self._draw_floor(ctx, i, o)
        if op == "index_places":
            return self._index_places(ctx, i, o)
        if op == "read_fights":
            return self._read_fights(ctx, i, o)
        if op == "read_flags":
            return self._read_flags(ctx, i, o)
        if op == "read_switches":
            return self._read_switches(ctx, i, o)
        if op == "read_asks":
            return self._read_asks(ctx, i, o)
        if op == "read_talks":
            return self._read_talks(ctx, i, o)
        if op == "list_talks":
            return self._list_talks(ctx, i, o)
        if op == "count_images":
            return self._count_images(ctx, i, o)
        if op in counts.STEPS:
            return self._game_counts(ctx, i, o)
        if op == talk_steps.STEP:
            return self._list_talk_steps(ctx, i, o)
        if op == talk_ways.STEP:
            return self._list_talk_ways(ctx, i, o)
        if op == movements.STEP:
            return self._list_movements(ctx, i, o)
        if op == turnings.STEP:
            return self._list_turnings(ctx, i, o)
        if op == plays.STEP:
            return self._list_plays(ctx, i, o)
        if op == "load_maps":
            maps = self._resolve_maps(o["maps"])
            t0 = time.monotonic()
            # S63: a map whose placements this run or an earlier one read and kept is not loaded again.
            if not ctx.plan:
                ctx.plan = list(maps)
            kept = [m for m in maps if m in ctx.kept]
            todo = [m for m in maps if m not in ctx.kept]
            if kept:
                ctx.log.info("op %s load_maps: %s of %s maps were read before and are kept; they are not loaded again",
                             i, logbook.n(len(kept)), logbook.n(len(maps)))
            # S52: the card shows maps loaded of maps to load, and the time so far, at every poll.
            kw = {"timeout": float(o["timeout"])} if o.get("timeout") is not None else {}
            kw.update(self._map_limits(ctx, i))
            if ctx.progress is not None:
                reads = self._maps_read_later(ctx, i)
                kw["on_loaded"] = lambda m: self._read_now(ctx, m) if m in reads else None
                if MAPS_PER_SESSION:
                    kw["session_cap"] = MAPS_PER_SESSION
            n = self.link.open_maps(todo, cancel=ctx.cancel, progress=lambda d, t: ctx.on_op(
                i, "running", d, t, round(time.monotonic() - t0, 1)), **kw)
            capped = getattr(self.link, "capped", None) if ctx.progress is not None else None
            if capped:
                done = sum(1 for m in maps if m in ctx.kept)
                raise _Fail("paused, to spare Smithbox and the graphics driver: Smithbox holds %d maps, the most a job "
                            "asks it to hold at once. %d of %d maps are read and kept. Close Smithbox, start it again, "
                            "then press Start again here: the job goes on from there" % (capped[0], done, len(maps)))
            return n + len(kept), len(maps)
        if op == "unused_names":
            return self._unused_names(ctx, i, o)
        if op == "read_placements":
            return self._read_placements(ctx, i, o)
        if op == "join_names":
            return self._join_names(ctx, i, o)
        if op == "check_names":
            return self._check_names(ctx, i, o)
        if op == "check_items":
            return self._check_items(ctx, i, o)
        if op == "filter":
            cols, rows = ctx.tables[o["rows"]]
            keep = _predicate(o.get("where"), cols)
            if o.get("slots") == "boss":
                e = [c for c, _ in cols].index("entityId")
                lo, hi = jobs.BOSS_SLOTS
                where_keep = keep
                keep = lambda r, w=where_keep: isinstance(r[e], int) and r[e] > 0 and lo <= r[e] % 1000 <= hi and w(r)  # noqa: E731
            if o.get("ids") is not None:
                j = [c for c, _ in cols].index(o["key"])
                picked = frozenset(o["ids"])
                out = [r for r in rows if r[j] in picked and keep(r)]
            else:
                out = [r for r in rows if keep(r)]
            if o.get("maps"):
                j, on = [c for c, _ in cols].index(jobs.PICKS["maps"]), {link_mod.map_key(m) for m in o["maps"]}
                out = [r for r in out if r[j] in on]
            if o.get("speakers"):
                j = [c for c, _ in cols].index(jobs.PICKS["speakers"])
                out = [r for r in out if isinstance(r[j], int) and r[j] > 0]
            for k in jobs.PICKS:
                if o.get(k):
                    n = ctx.by_pick[k] = ctx.by_pick.get(k, 0) + len(out)
                    if n > jobs.MAX_PICK:
                        raise _Fail("this job picks %s characters %s, and %s is the most (DP40): it has to ask for fewer"
                                    % (logbook.n(n), jobs.PICK_WORDS[k], logbook.n(jobs.MAX_PICK)))
            ctx.tables[o["as"]] = (list(cols), out)
            return len(out), len(rows)
        if op == "count":
            return self._count(ctx, o)
        if op == "distinct":
            cols, rows = ctx.tables[o["rows"]]
            idx = [j for b in o["by"] for j, (c, _) in enumerate(cols) if c == b]
            seen = sorted({tuple(r[j] for j in idx) for r in rows}, key=_sort_key)
            ctx.tables[o["as"]] = ([cols[j] for j in idx], seen)
            return len(seen), len(rows)
        if op == "write_local":
            self._before_write(ctx)
            return self._write_local(ctx, o)
        if op == "write_share":
            self._before_write(ctx)
            return self._write_share(ctx, i, o)
        raise _Fail("an operation DataPiler does not have")

    def _read_map_tiles(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """S73 (DP25): the map tiles exported from Smithbox, anywhere in DataPiler's folder (the Deleted bin, the
        environment, logs and update downloads left out). Numbers only; no path reaches a table or a log line."""
        ctx.on_op(i, "running", 0, None, None)
        try:
            rows, n = textures.find_tiles(self.paths.root, skip=(self.paths.bin, self.paths.root / "update"),
                                          cancel=ctx.cancel, progress=lambda d: ctx.on_op(i, "running", d, None, None))
        except textures.Cancelled:
            raise link_mod.LinkCancelled("cancelled") from None
        ctx.tables[o["as"]] = (list(textures.COLUMNS), [tuple(r) for r in rows])
        ctx.log.info("op %s read_map_tiles: %s map tile files found (%s distinct) among %s files in DataPiler's folder",
                     i, logbook.n(n["found"]), logbook.n(len(rows)), logbook.n(n["looked"]))
        if n["unread"]:
            ctx.log.info("op %s read_map_tiles: the size of %s of them is not read (not a PNG, DDS or BMP header)", i,
                         logbook.n(n["unread"]))
        if n["stopped"]:
            ctx.log.warn("op %s read_map_tiles: stopped after %s files; the folder holds more", i,
                         logbook.n(textures.MAX_FILES))
        if not rows:
            ctx.log.warn("op %s read_map_tiles: no exported map tile was found - export them from Smithbox's Texture "
                         "Viewer into a folder inside DataPiler's folder", i)
        return len(rows), n["found"]

    def _work(self) -> "hardware.Work":
        """What a step may use now, from the PC's hardware and the Settings caps (S83, S124)."""
        return hardware.plan(hardware.scan(), *self.work())

    def _plan(self, ctx: _Ctx, i: int, op: str) -> "hardware.Work":
        """DP29 (S83): what an image step may use now, logged as counts."""
        w = self._work()
        ctx.log.info("op %s %s: up to %s worker processes and %s MB for decoded tiles; PNGs decoded by %s", i, own(op),
                     logbook.n(w.workers), logbook.n(w.memory // 2 ** 20),
                     own("Windows' own decoder" if textures.native_decoding() else "DataPiler's own decoder"))
        return w

    def _check_map_tiles(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """S78: for each exported tile of a sheet's level, which folder it was found in (numbered), its copies, how
        much differs from its base, and how well it matches the next level. Numbers only; no path reaches the log."""
        ctx.on_op(i, "running", 0, None, None)
        try:
            ts = textures.tile_set(self.paths.root, o["sheet"], skip=(self.paths.bin, self.paths.root / "update"),
                                   cancel=ctx.cancel)
            w = self._plan(ctx, i, "check_map_tiles")
            rows, n = textures.check_level(ts, o["level"], cancel=ctx.cancel,
                                           progress=lambda d, t: ctx.on_op(i, "running", d, t, None),
                                           workers=w.workers, memory=w.memory)
        except textures.Cancelled:
            raise link_mod.LinkCancelled("cancelled") from None
        except ValueError as e:
            raise _Fail(str(e)) from None
        except OSError as e:
            raise _Fail("a tile could not be read: %s" % logbook.why(e)) from None
        ctx.tables[o["as"]] = (list(textures.TILE_CHECK_COLUMNS), rows)
        said = ("found: %s variants outside them" % logbook.n(n["outside_masks"])) if n["masks"] \
            else "not found for this level"
        ctx.log.info("op %s check_map_tiles: %s tiles at %s positions, found in %s folders; compared with level %s (-1: none nests with it); "
                     "%s variants look like another image's; the game's masks %s", i, logbook.n(n["tiles"]),
                     logbook.n(n["positions"]), logbook.n(n["folders"]), n["near_level"], logbook.n(n["other_image"]),
                     own(said))
        if not rows:
            ctx.log.warn("op %s check_map_tiles: no exported PNG tile of that sheet and level was found", i)
        return len(rows), len(rows)

    def _unpack_game_file(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """S81 (DP28): a game file that Smithbox unpacked into DataPiler's folder, found by its name and opened on the
        PC; its inner files written to workspace/local/<job>/unpacked/<file>/, never shared, and one row of numbers per
        file. KRAK needs the game's own Oodle library, loaded from the game folder and never copied. No path and no
        inner file's name reaches the log."""
        ctx.on_op(i, "running", 0, None, None)
        p = self.paths
        name = o["file"]
        game_dir = self.game_dir() or ""
        try:
            found, n = gamefiles.find_file(p.root, name, skip=(p.bin, p.root / "update", p.local, p.versions),
                                           cancel=ctx.cancel)
        except textures.Cancelled:
            raise link_mod.LinkCancelled("cancelled") from None
        inside = [f for f in found if game_dir and paths_mod.is_inside(f, game_dir)]
        found = [f for f in found if f not in inside]
        if inside:
            ctx.log.warn("op %s unpack_game_file: %s copies in the game folder are left alone", i,
                         logbook.n(len(inside)))
        if n["stopped"]:
            ctx.log.warn("op %s unpack_game_file: the search stopped after %s files; the folder holds more", i,
                         logbook.n(textures.MAX_FILES))
        if not found:
            raise _Fail("no file named %s was found in DataPiler's folder - unpack it with Smithbox into a folder "
                        "inside DataPiler's folder" % own(name))
        try:
            sums = {gamefiles.digest(f) for f in found}
        except OSError as e:
            raise _Fail("the file could not be read: %s" % logbook.why(e)) from None
        if len(sums) > 1:
            raise _Fail("%s files named %s were found in DataPiler's folder and they differ - keep one"
                        % (logbook.n(len(found)), own(name)))
        size = next(iter(sums))[0]
        if size > gamefiles.MAX_INPUT:
            raise _Fail("%s is larger than DataPiler opens (%s MiB)" % (own(name),
                                                                       logbook.n(gamefiles.MAX_INPUT // 2 ** 20)))
        try:
            data = found[0].read_bytes()
        except OSError as e:
            raise _Fail("the file could not be read: %s" % logbook.why(e)) from None
        try:
            out = paths_mod.local_folder(p, "extract" if ctx.builtin else ctx.job.id, "unpacked") \
                / gamefiles.safe_parts(name, 0)[0]
        except ValueError:
            raise _Fail("not a folder name DataPiler writes") from None
        written = [0, 0]

        def emit(parts: tuple[str, ...], body: bytes) -> None:
            path = out.joinpath(*parts)
            if not paths_mod.is_inside(path.parent, out):
                raise _Fail("an inner file's name points outside its folder")
            path.parent.mkdir(parents=True, exist_ok=True)
            fileio.write_atomic(path, body)
            written[0] += 1
            written[1] += len(body)
            if written[0] % 50 == 0:
                ctx.on_op(i, "running", written[0], None, None)

        try:
            rows = gamefiles.unpack(data, name, emit, oodle=lambda: gamefiles.load_oodle(game_dir), cancel=ctx.cancel)
        except textures.Cancelled:
            raise link_mod.LinkCancelled("cancelled") from None
        except (gamefiles.FormatError, gamefiles.Unavailable) as e:
            raise _Fail("%s: %s" % (own(name), own(str(e)))) from None
        except OSError as e:
            raise _Fail("an inner file could not be written: %s" % logbook.why(e)) from None
        if "as" in o:
            ctx.tables[o["as"]] = (list(gamefiles.UNPACK_COLUMNS), rows)
        binders = sum(1 for r in rows if r[4] == gamefiles.KINDS["bnd4"])
        packed = {k: sum(1 for r in rows if r[5] == v) for k, v in gamefiles.PACKINGS.items()}
        ctx.local.append("unpacked/%s/ (%s files)" % (out.name, written[0]))
        ctx.log.info("op %s unpack_game_file: %s found in DataPiler's folder (%s copies), %s bytes; %s files in it, in "
                     "%s binders; decompressed: %s DFLT, %s KRAK; %s files written, %s bytes, to the job's workspace "
                     "folder (local, never shared)", i, own(name), logbook.n(len(found)), logbook.n(size),
                     logbook.n(len(rows) - 1), logbook.n(binders), logbook.n(packed["dflt"]), logbook.n(packed["krak"]),
                     logbook.n(written[0]), logbook.n(written[1]))
        return written[0], written[0]      # S88: the files written, of the files to write

    def _devkit_told(self) -> bool:
        """Whether the owner has seen EldenNet's words on safe use: a reading they agreed to is there (S101, S102)."""
        return self.textdb.has_source("game") or places.Index(self.paths.index).exists()

    def _no_game(self) -> str | None:
        """Why the game can't be read from the folder in Settings; None when eldenring.exe is in it (S130)."""
        folder = self.game_dir() or ""
        if game_mod.exe_path(folder) is not None:
            return None
        return GAME_DIR_GONE if folder and not os.path.isdir(folder) else GAME_DIR_UNSET

    def _read_devkit(self, minutes: float, reading: Callable):
        """`reading(library, executable)`, with what can stop it in a step's words."""
        exe = game_mod.exe_path(self.game_dir() or "")
        if exe is None:
            raise _Fail(self._no_game() or GAME_DIR_UNSET)
        try:
            library = devkit_text.locate(self.devkit_dir() or "")
            return reading(replace(library, workers=self._work().workers), exe)
        except devkit.DevkitError as e:
            raise _Fail(e.why) from None
        except devkit.Stopped as e:
            if e.reason == "cancelled":
                raise _Cancelled() from None
            if e.reason == "game":
                raise _Fail("the game started while EldenNet's reader read its files, so it was stopped and nothing is "
                            "shared: close the game, then press Start again") from None
            raise _Fail("EldenNet's reader did not finish within %s minutes and was stopped"
                        % logbook.n(int(minutes))) from None
        except OSError as e:
            raise _Fail("EldenNet's reader could not be started, or its files not read: %s" % logbook.why(e)) from None

    def _index_places(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """S102 (DP39): the placed characters of the maps named, or of all, from the local index; the index is made first
        when there is none or the game's files or the reader changed. Numbers only."""
        index = places.Index(self.paths.index)
        ctx.on_op(i, "running", 0, None, None)

        def made(library: devkit_text.Library, exe: Path) -> bool:
            mark = places.fingerprint(exe, library.sha256)
            if index.fits(mark):
                return False
            if not ctx.builtin and not self._devkit_told():
                raise _Fail("run Extract's Characters on maps row once first: it shows EldenNet's words on safe use, and "
                            "then reads the maps this job needs")
            asked = places.candidates()
            ctx.log.info("op %s index_places: EldenNet's reader (sha256 %s) looks for the game's maps (%s numbers)", i,
                         own(library.sha256[:12]), logbook.n(len(asked)))
            got = places.read(library, exe, asked, cancel=ctx.cancel, launch=self.devkit_helper,
                              progress=lambda done: ctx.on_op(i, "running", done, len(asked), None))
            ctx.log.info("op %s index_places: game version %s; %s of %s archives opened, threads: %s; %s maps, %s "
                         "characters", i, own("v" + ".".join(str(x) for x in got.version) if got.version else "not known"),
                         logbook.n(got.usable), logbook.n(got.archives), logbook.n(got.threads), logbook.n(len(got.maps)),
                         logbook.n(len(got.places)))
            index.write(got, mark)
            return True

        try:
            new = self._read_devkit(places.TIMEOUT // 60, made)
        except sqlite3.Error:
            raise _Fail("the list of placed characters could not be written into the workspace") from None
        maps = index.maps()
        refused = [m for m in maps if m.answer != devkit_text.OK]
        odd = sum(m.odd for m in maps)
        ctx.log.info("op %s index_places: %s: %s maps read, %s not, %s characters in a form of their own", i,
                     own("read now" if new else "read before, and the game is the same"),
                     logbook.n(len(maps) - len(refused)), logbook.n(len(refused)), logbook.n(odd))
        ctx.unread = ctx.unread or bool(refused)
        if refused or new:
            for g in index.groups():                       # those that read well too: they are the yardstick
                ctx.log.info("op %s index_places: %s", i, places.told(g))
        there = [m.number for m in maps if m.answer == devkit_text.OK]
        if o["maps"] != "all":
            named = {link_mod.map_key(m) for m in o["maps"] if not jobs.MAP_FAMILY_RX.fullmatch(m)}
            areas = {int(m[1:3]) for m in o["maps"] if jobs.MAP_FAMILY_RX.fullmatch(m)}
            if named - set(there):
                ctx.log.info("op %s index_places: %s of the maps named are not in the index", i,
                             logbook.n(len(named - set(there))))
            there = [n for n in there if n in named or n // 1_000_000 in areas]
        rows = index.rows(there)
        ctx.tables[o["as"]] = (list(jobs.INDEX_COLUMNS), rows)
        # Check 6, as read_placements has it: the placements of every map the job read
        count = collections.Counter(r[0] for r in rows)
        for n in there:
            key = link_mod.map_name(n)
            ctx.placed[key] = min(count[n], ctx.placed.get(key, count[n]))
        ctx.sources[i] = _Source(PLACEMENTS, None, False)
        if ctx.builtin:
            ctx.fetched += len(rows)
            ctx.unit = "characters"
            if refused:
                ctx.note = "%s maps could not be read; the log says why" % logbook.n(len(refused))
        return len(there), len(there)

    def _safe_use_told(self) -> None:
        if not self._devkit_told():
            raise _Fail("run Extract's Characters on maps row once first: it shows EldenNet's words on safe use")

    def _read_scripts(self, ctx: _Ctx, i: int, op: str, ask: Callable[..., scripts.Reading], *, rounds: int = 1,
                      minutes: float = scripts.TIMEOUT // 60) -> scripts.Reading:
        """The game's event scripts through EldenNet's reader (S118, S119): ask(library, executable, the maps' numbers, and
        read's own words) reads them. The log holds counts only; of the scripts that could not be read also their header's
        numbers, which show how they are laid out. `rounds`: how often the reading goes through the maps' numbers."""
        self._safe_use_told()
        asked = scripts.candidates()
        ctx.on_op(i, "running", 0, len(asked) * rounds, None)

        def read(library: devkit_text.Library, exe: Path) -> scripts.Reading:
            ctx.log.info("op %s %s: EldenNet's reader (sha256 %s) looks for the game's event scripts (%s numbers)", i,
                         own(op), own(library.sha256[:12]), logbook.n(len(asked)))
            return ask(library, exe, asked, cancel=ctx.cancel, launch=self.devkit_helper,
                       progress=lambda done: ctx.on_op(i, "running", done, len(asked) * rounds, None))

        got = self._read_devkit(minutes, read)
        got.asked = len(asked) * rounds
        if not got.scripts:                       # nobody to ask the scripts about: they were not read
            return got
        ctx.log.info("op %s %s: game version %s; %s of %s archives opened, threads: %s; %s scripts read, %s not", i,
                     own(op), own("v" + ".".join(str(x) for x in got.version) if got.version else "not known"),
                     logbook.n(got.usable), logbook.n(got.archives), logbook.n(got.threads),
                     logbook.n(len(got.scripts) - len(got.refused)), logbook.n(len(got.refused)))
        amiss = sum(1 for s in got.scripts if s.count["amiss"])
        versions_ = sorted({s.count["version"] for s in got.scripts if s.answer == devkit_text.OK})
        shared = next(s for s in got.scripts if s.answer == devkit_text.OK).count
        ctx.log.info("op %s %s: %s events with %s steps, their files' version %s, %s scripts with something out of turn; "
                     "the events every map shares: %s, %s out of turn", i, own(op), logbook.n(got.total("events")),
                     logbook.n(got.total("steps")), own(", ".join(str(v) for v in versions_)), logbook.n(amiss),
                     own({devkit_text.OK: "read", devkit_text.NOT_FOUND: "not there"}.get(shared["shared"]) or
                         devkit_text.words(shared["shared"])),
                     logbook.n(shared["shared_amiss"]))
        ctx.log.info("op %s %s: %s events gone through; %s starts of an event that isn't there, %s steps with too few "
                     "numbers handed over, %s laid out otherwise, %s scripts cut short", i, own(op),
                     logbook.n(got.total("runs")), logbook.n(got.total("lost")), logbook.n(got.total("short_of")),
                     logbook.n(got.total("odd")), logbook.n(got.total("cut_short")))
        for s in got.refused[:places.MOST_TOLD]:
            ctx.log.info("op %s %s: a script was not read (%s); its header's numbers: %s", i, own(op),
                         own(devkit_text.words(s.answer)), own(" ".join(str(x) for x in s.header)))
        ctx.unread = ctx.unread or bool(got.refused)
        return got

    def _read_flags(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """S119 (DP44): where the game's event scripts set a flag that the job names, or take it back."""
        got = self._read_scripts(ctx, i, "read_flags", lambda library, exe, maps, **more: flags.read(
            library, exe, maps, o["flags"], **more))
        rows, kinds = flags.settle(got)
        ctx.log.info("op %s read_flags: %s steps set one flag or take it back, %s do it to a range, %s of the ranges' kinds "
                     "are laid out otherwise; %s events have the number of a flag asked about", i,
                     logbook.n(got.total("alone")), logbook.n(got.total("ranges")), logbook.n(got.total("odd_ranges")),
                     logbook.n(got.total("own")))
        for k in kinds:
            ctx.log.info("op %s read_flags: steps of kind %s gave %s places: %s", i, logbook.n(k.kind), logbook.n(k.places),
                         own("kept" if k.kept else "left out"))
        c = flags.told(rows, o["flags"])
        ctx.log.info("op %s read_flags: %s places for %s flags asked about; %s are set, %s of them in more than one place, "
                     "%s are taken back, %s are set by no script that was read", i, logbook.n(len(rows)),
                     logbook.n(c["asked"]), logbook.n(c["set"]), logbook.n(c["many"]), logbook.n(c["back"]),
                     logbook.n(c["never"]))
        ctx.tables[o["as"]] = (list(flags.COLUMNS), rows)
        return got.asked, got.asked

    def _read_switches(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """S123 (DP50): which flags the game's event scripts ask before they switch a character that the job names on or off.
        The log holds counts only. Where the groups stand in a map's file, and how the steps that ask, wait and jump are laid
        out, are leads: the counts bear them out or don't."""
        got = self._read_scripts(ctx, i, "read_switches", lambda library, exe, maps, **more: switches.read(
            library, exe, maps, o["characters"], **more), rounds=2, minutes=switches.TIMEOUT // 60)
        assert isinstance(got, switches.Reading)
        rows = switches.settle(got)
        n, c = logbook.n, switches.told(got, rows, o["characters"])
        refused = [m for m in got.maps if m.answer != devkit_text.OK]
        ctx.unread = ctx.unread or bool(refused)
        ctx.log.info("op %s read_switches: %s maps read, %s not; %s characters stand on them, %s of them in a group, %s without "
                     "room for groups: the groups are %s", i, n(len(got.maps) - len(refused)), n(len(refused)),
                     n(sum(m.characters for m in got.maps)), n(sum(m.grouped for m in got.maps)),
                     n(sum(m.cramped for m in got.maps)), own("used" if got.grouped else "left out"))
        ctx.log.info("op %s read_switches: %s of %s characters asked about stand somewhere, with %s bodies, %s with a number of "
                     "their own (%s like their map's), %s in groups: %s numbers of groups (%s like their map's), %s different",
                     i, n(c["met"]), n(c["asked"]), n(c["bodies"]), n(c["own"]), n(c["own_of_map"]), n(c["in_groups"]),
                     n(c["group_numbers"]), n(c["groups_of_map"]), n(c["groups"]))
        ctx.log.info("op %s read_switches: %s steps switch some body, %s of them with no way to them; %s steps go to another "
                     "step, %s of them to one that isn't there; %s left out", i, n(got.total("switches")),
                     n(got.total("unreached")), n(got.total("jumps")), n(got.total("lost_jumps")), n(got.total("passed_over")))
        ctx.log.info("op %s read_switches: %s steps for %s numbers of bodies and %s of groups; %s bodies of %s characters are "
                     "switched, %s of them off as the map starts, %s with no flag asked, and %s of those that are off are "
                     "switched on somewhere", i, n(len(got.rows)), n(c["named_own"]), n(c["named_groups"]), n(c["switched"]),
                     n(c["who"]), n(c["off"]), n(c["off_plain"]), n(c["off_then_on"]))
        ctx.log.info("op %s read_switches: %s rows, %s as the map starts (%s steps after some time alone); %s ask no flag, %s up "
                     "to %s, %s more; %s have a flag that every way needs, %s several ways, %s more ways than are followed; %s "
                     "different flags", i,
                     n(len(rows)), n(c["at_start"]), n(c["after_time"]), n(c["none"]), n(c["some"]), n(switches.ASKS),
                     n(c["many"]), n(c["ruled"]), n(c["several"]), n(c["vague"]), n(c["flags"]))
        if len(rows) > switches.ROWS_MOST:
            raise _Fail("%s rows, and a job may give %s at most (DP50): it has to name fewer characters"
                        % (logbook.n(len(rows)), logbook.n(switches.ROWS_MOST)))
        ctx.tables[o["as"]] = (list(switches.COLUMNS), rows)
        return got.asked, got.asked

    def _read_asks(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """S126 (DP53): which flags the game's event scripts ask before they set a flag that the job names, or take it back
        when it wants that too. The log holds counts only."""
        clears = bool(o.get("clears"))
        got = self._read_scripts(ctx, i, "read_asks", lambda library, exe, maps, **more: event_asks.read(
            library, exe, maps, o["flags"], **more))
        rows, kinds = event_asks.settle(got, o["flags"], clears)
        n, c = logbook.n, event_asks.told(rows, o["flags"])
        ctx.log.info("op %s read_asks: %s steps set or take back some flag, %s of them with no way to them; %s steps go to "
                     "another step, %s of them to one that isn't there; %s left out", i, n(got.total("switches")),
                     n(got.total("unreached")), n(got.total("jumps")), n(got.total("lost_jumps")), n(got.total("passed_over")))
        ctx.log.info("op %s read_asks: %s steps set a flag asked about, %s take one back: %s; of those told %s do it to a "
                     "range, %s to one of a range, %s as the map starts, %s after some time alone", i, n(kinds["sets"]),
                     n(kinds["clears"]), own("told too" if clears else "not told"), n(kinds["ranges"]), n(kinds["picks"]),
                     n(kinds["at_once"]), n(kinds["in_time"]))
        ctx.log.info("op %s read_asks: %s steps in %s events for %s flags asked about; %s are set, %s are set by no script "
                     "that was read", i, n(c["steps"]), n(c["events"]), n(c["asked"]), n(c["set"]), n(c["never"]))
        self._asks_told(ctx, i, "read_asks", rows, c)
        ctx.tables[o["as"]] = (list(event_asks.COLUMNS), rows)
        return got.asked, got.asked

    def _asks_told(self, ctx: _Ctx, i: int, op: str, rows: list[tuple], c: dict[str, int]) -> None:
        """What the steps of a table ask, in numbers, and that the job's tables of this kind keep to their bound together."""
        n = logbook.n
        ctx.log.info("op %s %s: %s rows; %s steps ask no flag, %s up to %s besides those asked about, %s more; %s have a flag "
                     "that every way needs, %s several ways, %s more ways than are followed; %s different flags", i, own(op),
                     n(len(rows)), n(c["none"]), n(c["some"]), n(scripts.ASKS), n(c["many"]), n(c["ruled"]), n(c["several"]),
                     n(c["vague"]), n(c["flags"]))
        ctx.asks_rows += len(rows)
        if ctx.asks_rows > talks.ROWS_MOST:
            raise _Fail("%s rows, and a job may give %s at most (DP52, DP53): it has to name fewer flags"
                        % (n(ctx.asks_rows), n(talks.ROWS_MOST)))

    def _talk_scripts(self, ctx: _Ctx, i: int, op: str, ask: Callable[..., scripts.Reading]) -> scripts.Reading:
        """The game's talk scripts through EldenNet's reader (S125, S127): ask(library, executable, the maps' numbers, and
        read's own words) reads them. The log holds counts only, which bear out how the scripts are read or don't; of the first
        that could not be read, or doesn't come to its own counts, in each map's file also its head and what it came to: sizes
        and counts alone."""
        self._safe_use_told()
        asked = talks.candidates()
        ctx.on_op(i, "running", 0, len(asked), None)

        def read(library: devkit_text.Library, exe: Path) -> scripts.Reading:
            ctx.log.info("op %s %s: EldenNet's reader (sha256 %s) looks for the game's talk scripts (%s numbers)", i, own(op),
                         own(library.sha256[:12]), logbook.n(len(asked)))
            return ask(library, exe, asked, cancel=ctx.cancel, launch=self.devkit_helper,
                       progress=lambda done: ctx.on_op(i, "running", done, len(asked), None), game_running=self._game_runs)

        got = self._read_devkit(scripts.TIMEOUT // 60, read)
        got.asked = len(asked)
        n, sum_ = logbook.n, got.total
        ctx.log.info("op %s %s: game version %s; %s of %s archives opened, threads: %s; %s maps' files read, %s not", i, own(op),
                     own("v" + ".".join(str(x) for x in got.version) if got.version else "not known"), n(got.usable),
                     n(got.archives), n(got.threads), n(len(got.scripts) - len(got.refused)), n(len(got.refused)))
        ctx.log.info("op %s %s: %s files in them, %s talk scripts read, %s not; %s don't come to the counts they state; "
                     "%s states, %s of them with no way to them; %s parts that nothing calls", i, own(op), n(sum_("files")),
                     n(sum_("talks")), n(sum_("unread")), n(sum_("amiss")), n(sum_("states")), n(sum_("unreached")),
                     n(sum_("begun")))
        ctx.log.info("op %s %s: %s of these files are no map's, with %s of the scripts", i, own(op), *map(n, talks.shared(got)))
        ctx.log.info("op %s %s: %s calls of another part, %s of them of one that isn't there; %s sums worked out, %s of "
                     "them not to the end; %s scripts cut short", i, own(op), n(sum_("calls")), n(sum_("lost")),
                     n(sum_("words")), n(sum_("odd")), n(sum_("cut_short")))
        ctx.log.info("op %s %s: %s steps set or clear some flag, %s of them one that could not be settled; %s steps of "
                     "another kind name a flag asked about", i, own(op), n(sum_("sets")), n(sum_("unsettled")),
                     n(sum_("elsewhere")))
        for what, name, each in (("steps of another kind, by bank and kind", "takers", talks.TAKERS),
                                 ("sums that stop, by the byte", "odd_at", talks.ODD_AT)):
            most = talks.often(got, name, each)[:places.MOST_TOLD]
            told = ", ".join("%s %s times" % (":".join(str(x) for x in one[:-1]), n(one[-1])) for one in most)
            if most:
                ctx.log.info("op %s %s: %s: %s", i, own(op), own(what), own(told))
        if sum_("amiss"):
            differs = " ".join(str(sum(s.lists["differs"][k] for s in got.scripts)) for k in range(talks.DIFFERS))
            ctx.log.info("op %s %s: talk scripts by what of these counts they don't come to: %s", i, own(op), own(differs))
        for s in got.refused[:places.MOST_TOLD]:
            ctx.log.info("op %s %s: a map's file was not read (%s)", i, own(op), own(devkit_text.words(s.answer)))
        # in words that no line left out by the log's filter had (en-0077)
        for s in [s for s in got.scripts if any(s.header)][:talks.HEADS_TOLD]:
            states, comes_to = (" ".join(str(x) for x in numbers) for numbers in (s.header, s.lists["came_to"]))
            ctx.log.info("op %s %s: the counts that one of the talk scripts states (%s): %s; and those it comes to: %s", i,
                         own(op), own(devkit_text.words(s.count["why"]) if s.count["unread"] else "read"), own(states),
                         own(comes_to))
        ctx.unread = ctx.unread or bool(got.refused) or bool(sum_("unread"))
        return got

    def _read_talks(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """S125 (DP52): where the game's talk scripts set or clear a flag that the job names, and which flags they ask on the
        way there; S126 (DP53): or a flag that read_asks found, by its table."""
        named = o.get("flags")
        wanted = named or sorted({r[event_asks.ASKED] for r in ctx.tables[o["from"]][1]} - {0})
        if named is None:
            named = [f for other in ctx.job.ops for f in other.get("flags", ())]
            ctx.log.info("op %s read_talks: %s flags that the event scripts ask, %s of them named by the job", i,
                         logbook.n(len(wanted)), logbook.n(len(set(wanted) & set(named))))
            if len(wanted) > scripts.WANTED_MOST:
                raise _Fail("the event scripts ask %s flags, and one reading looks for %s at most: the job has to name fewer"
                            % (logbook.n(len(wanted)), logbook.n(scripts.WANTED_MOST)))
        if not wanted:
            ctx.tables[o["as"]] = (list(talks.COLUMNS), [])
            return 0, 0
        got = self._talk_scripts(ctx, i, "read_talks", lambda library, exe, maps, **more: talks.read(
            library, exe, maps, wanted, **more))
        rows = talks.settle(got, wanted, named)
        n, c = logbook.n, talks.told(rows, wanted)
        ctx.log.info("op %s read_talks: %s steps in %s scripts for %s flags asked about; %s are set, %s are cleared, %s are "
                     "neither in any talk script that was read", i, n(c["steps"]), n(c["scripts"]), n(c["asked"]), n(c["set"]),
                     n(c["cleared"]), n(c["never"]))
        self._asks_told(ctx, i, "read_talks", rows, c)
        ctx.tables[o["as"]] = (list(talks.COLUMNS), rows)
        return got.asked, got.asked

    def _list_talks(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """S127 (DP54): every flag that the talk scripts named by the job set, clear or ask, in the order of the script."""
        got = self._talk_scripts(ctx, i, "list_talks", lambda library, exe, maps, **more: talk_lists.read(
            library, exe, maps, o["talks"], **more))
        told = talk_lists.settle(got, o["talks"], talk_lists.ROWS_MOST - ctx.list_rows)
        n = logbook.n
        ctx.log.info("op %s list_talks: %s of %s talk scripts asked about are there, %s of them not the same on every map; %s "
                     "rows, for %s times a flag is set, %s cleared, %s asked and %s asked as the first of several", i,
                     n(told.there), n(told.asked), n(told.several), n(len(told.rows)),
                     *(n(told.does[k]) for k in (talk_lists.SETS, talk_lists.CLEARS, talk_lists.ASKS, talk_lists.COUNTS)))
        if told.left_out:
            rows = ", ".join("{:,}".format(k) for k in told.left_out)
            ctx.log.info("op %s list_talks: %s talk scripts are left out, as the job would pass %s rows with them; they would "
                         "take %s", i, n(len(told.left_out)), n(talk_lists.ROWS_MOST), own(rows))
        ctx.list_rows += len(told.rows)
        ctx.tables[o["as"]] = (list(talk_lists.COLUMNS), told.rows)
        return got.asked, got.asked

    def _count_images(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """S128 (DP55): in which forms the game's icons and characters' textures are stored. The reader counts; nothing of a
        picture or its number reaches DataPiler. What the log says stands in the tables too."""
        self._safe_use_told()
        n, many = logbook.n, len(images.KINDS)
        ctx.on_op(i, "running", 0, many, None)

        def read(library: devkit_text.Library, exe: Path) -> images.Reading:
            ctx.log.info("op %s count_images: EldenNet's reader (sha256 %s) counts the game's images, %s packs of a kind at most",
                         i, own(library.sha256[:12]), n(images.PACKS_MOST))
            return images.read(library, exe, cancel=ctx.cancel, launch=self.devkit_helper,
                               progress=lambda done: ctx.on_op(i, "running", done, many, None), game_running=self._game_runs)

        got = self._read_devkit(images.TIMEOUT // 60, read)
        ctx.log.info("op %s count_images: game version %s; %s of %s archives opened", i,
                     own("v" + ".".join(str(x) for x in got.version) if got.version else "not known"), n(got.usable),
                     n(got.archives))
        for k in got.kinds:
            c, words = k.count, own(images.WORDS[k.kind])
            if k.answer != images.OK:
                ctx.log.info("op %s count_images: %s: not counted (%s)", i, words, own(images.words(k.answer)))
                continue
            ctx.log.info("op %s count_images: %s: %s packs with %s different numbers; %s opened, %s of them could not be read; "
                         "%s images in %s forms, %s of them in a format the reader doesn't know; %s of another shape; the largest "
                         "pack has %s bytes", i, words, n(c["packs"]), n(c["numbers"]), n(c["opened"]), n(c["unread"]),
                         n(c["images"]), n(c["forms"]), n(sum(f[5] for f in k.forms if f[0] == 0)), n(c["odd"]), n(c["largest"]))
        why = images.refused(got)
        if why is not None:
            raise _Fail(why)
        forms, packs, left = images.settle(got)
        if left:
            ctx.log.info("op %s count_images: %s forms are left out, the rarest, as a job gives %s rows at most", i, n(left),
                         n(images.ROWS_MOST))
        ctx.tables[o["forms"]] = (list(images.FORMS), forms)
        ctx.tables[o["packs"]] = (list(images.PACKS), packs)
        return many, many

    def _game_counts(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """S131 (DP57 to DP59), S135 (DP62) and S139 (DP64): one of the reader's counts. Nothing but counts reaches DataPiler;
        the log says the main ones, in numbers alone."""
        self._safe_use_told()
        op, n, people = o["op"], logbook.n, o.get("people", [])
        columns, sheet, lines = self._talk_sheet(ctx, o["rows"]) if "rows" in o else ([], [], [])
        ctx.on_op(i, "running", 0, 1, None)

        def read(library: devkit_text.Library, exe: Path) -> counts.Reading:
            ctx.log.info("op %s %s: EldenNet's reader (sha256 %s) counts, with %s rows of the talk sheet and %s talks of %s "
                         "people; it can take some minutes", i, own(op), own(library.sha256[:12]), n(len(lines)),
                         n(sum(len(x) for x in people)), n(len(people)))
            return counts.read(library, exe, op, lines, people, cancel=ctx.cancel, launch=self.devkit_helper,
                               game_running=self._game_runs)

        got = self._read_devkit(counts.TIMEOUT // 60, read)
        ctx.log.info("op %s %s: game version %s; %s of %s archives opened; %s maps with talk scripts, %s texts that an answer "
                     "may have; %s seconds", i, own(op),
                     own("v" + ".".join(str(x) for x in got.version) if got.version else "not known"), n(got.usable),
                     n(got.archives), n(got.maps), n(sum(got.texts.values())), n(got.took))
        why = counts.refused(got)
        if why is not None:
            raise _Fail(why)
        if got.answer != counts.OK:
            ctx.log.info("op %s %s: nothing to count (%s)", i, own(op), own(counts.words(got.answer)))
        elif op == "count_talks":
            self._talks_counted(ctx, i, got)
        elif op == "count_voices":
            self._voices_counted(ctx, i, got)
        elif op == "count_speakers":
            self._speakers_counted(ctx, i, got)
        elif op == "count_colours":
            self._colours_counted(ctx, i, got)
        else:
            ctx.log.info("op %s count_models: %s characters with a model, %s opened, %s of them could not be read; %s corners and "
                         "%s triangles in %s pieces, %s of them broken", i, n(got.n(40, 1)), n(got.n(40, 2)), n(got.n(40, 3)),
                         n(got.n(41, 1)), n(got.n(41, 2)), n(got.n(44, 1)), n(got.n(44, 3)))
        rows, left = counts.settle(got, people, (counts.paired if op == "count_speakers" else counts.empties)(columns, sheet))
        if left:
            ctx.log.info("op %s %s: the last %s rows are left out, as a step gives %s at most", i, own(op), n(left),
                         n(counts.ROWS_MOST))
        ctx.tables[o["as"]] = (list(counts.COLUMNS), rows)
        return 1, 1

    @staticmethod
    def _colours_counted(ctx: _Ctx, i: int, got: counts.Reading) -> None:
        n, ends = logbook.n, {t[1]: t[5] for t in got.of(counts.ENDS)}
        ctx.log.info("op %s count_colours: %s characters with a model, %s opened, %s of them could not be read; of %s pieces %s lead to "
                     "their colours, %s name no material, %s one that isn't there, %s have no picture of colours, %s one that no "
                     "pack has, %s one that can't be unpacked", i, n(got.n(counts.WEARERS, 1)), n(got.n(counts.WEARERS, 2)),
                     n(got.n(counts.WEARERS, 3)), n(sum(ends.values())), n(ends.get(0, 0)), n(ends.get(1, 0)), n(ends.get(2, 0)),
                     n(ends.get(4, 0) + ends.get(5, 0)), n(ends.get(6, 0)), n(ends.get(8, 0)))
        ctx.log.info("op %s count_colours: %s pictures of colours in %s forms; %s KiB of pictures for one model at most; %s ms for the "
                     "materials, %s for the characters", i, n(got.n(counts.COLOURS, 1)), n(len(got.of(counts.COLOURS))),
                     n(got.n(counts.WORN, 6)), n(got.n(counts.TIMES_TAKEN, 1)), n(got.n(counts.TIMES_TAKEN, 2)))

    @staticmethod
    def _talk_sheet(ctx: _Ctx, table: str) -> tuple[list[str], list, list[tuple[int, ...]]]:
        """The talk sheet as an earlier step read it: its columns, its rows, and the rows as the reader takes them."""
        columns, sheet = ctx.tables[table]
        names = [c for c, _ in columns]
        lines = counts.lines_of(names, sheet)
        if not 1 <= len(lines) <= counts.LINES_MOST:
            raise _Fail("the talk sheet has %s rows, and EldenNet's reader takes 1 to %s"
                        % (logbook.n(len(lines)), logbook.n(counts.LINES_MOST)))
        return names, sheet, lines

    def _list_talk_steps(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """S132 (DP60): the steps of the kinds that the job names, over the game's talk scripts. The log says how many there are of
        each, and never their numbers."""
        self._safe_use_told()
        n, people, kinds = logbook.n, o.get("people", []), o["steps"]
        _, _, lines = self._talk_sheet(ctx, o["rows"])
        ctx.on_op(i, "running", 0, 1, None)

        def read(library: devkit_text.Library, exe: Path) -> talk_steps.Reading:
            ctx.log.info("op %s list_talk_steps: EldenNet's reader (sha256 %s) looks for %s kinds of steps, with %s rows of the talk "
                         "sheet and %s talks of %s people", i, own(library.sha256[:12]), n(len(kinds)), n(len(lines)),
                         n(sum(len(x) for x in people)), n(len(people)))
            return talk_steps.read(library, exe, lines, people, kinds, cancel=ctx.cancel, launch=self.devkit_helper,
                                   game_running=self._game_runs)

        got = self._read_devkit(counts.TIMEOUT // 60, read)
        ctx.log.info("op %s list_talk_steps: game version %s; %s of %s archives opened; %s maps with talk scripts; %s seconds", i,
                     own("v" + ".".join(str(x) for x in got.version) if got.version else "not known"), n(got.usable),
                     n(got.archives), n(got.maps), n(got.took))
        if got.answer not in (talk_steps.OK, devkit_text.NOT_FOUND):
            raise _Fail(counts.words(got.answer))
        listed = talk_steps.settle(got, kinds)
        ctx.log.info("op %s list_talk_steps: %s talk scripts, %s of them with such a step, %s scripts or files that could not be "
                     "read; the search was cut short: %s", i, n(got.scripts), n(got.having), n(got.unread),
                     own("yes" if got.cut_short else "no"))
        for bank, kind, found, told in listed.kinds:
            ctx.log.info("op %s list_talk_steps: kind %s of bank %s: %s rows, %s of them told", i, n(kind), n(bank), n(found), n(told))
        ctx.log.info("op %s list_talk_steps: %s rows, %s at most; %s of them have a number that is a line's or a text's and is held "
                     "back", i, n(len(listed.rows)), n(talk_steps.ROWS_MOST), n(listed.held))
        ctx.tables[o["as"]] = (list(talk_steps.COLUMNS), listed.rows)
        return 1, 1

    def _list_talk_ways(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """S134 (DP61): what the game's talk scripts ask last before the steps that the job names, or before those that follow one of
        its questions. The log says how many ways there are, and never a number or a flag."""
        self._safe_use_told()
        n, people = logbook.n, o.get("people", [])
        steps, questions, behind = (o.get(k, []) for k in ("steps", "questions", "behind"))
        _, _, lines = self._talk_sheet(ctx, o["rows"])
        ctx.on_op(i, "running", 0, 1, None)

        def read(library: devkit_text.Library, exe: Path) -> talk_ways.Reading:
            ctx.log.info("op %s list_talk_ways: EldenNet's reader (sha256 %s) looks for what is asked before %s kinds of steps, and for %s "
                         "kinds of questions with %s kinds of steps after them, with %s rows of the talk sheet and %s talks of %s people",
                         i, own(library.sha256[:12]), n(len(steps)), n(len(questions)), n(len(behind)), n(len(lines)),
                         n(sum(len(x) for x in people)), n(len(people)))
            return talk_ways.read(library, exe, lines, people, steps, questions, behind, cancel=ctx.cancel,
                                  launch=self.devkit_helper, game_running=self._game_runs)

        got = self._read_devkit(counts.TIMEOUT // 60, read)
        ctx.log.info("op %s list_talk_ways: game version %s; %s of %s archives opened; %s maps with talk scripts; %s seconds", i,
                     own("v" + ".".join(str(x) for x in got.version) if got.version else "not known"), n(got.usable),
                     n(got.archives), n(got.maps), n(got.took))
        if got.answer not in (talk_ways.OK, devkit_text.NOT_FOUND):
            raise _Fail(counts.words(got.answer))
        listed = talk_ways.settle(got)
        ctx.log.info("op %s list_talk_ways: %s talk scripts, %s of them with such a way, %s scripts or files that could not be read; "
                     "%s steps in others' scripts aren't listed; the search was cut short: %s", i, n(got.scripts), n(got.having),
                     n(got.unread), n(got.others), own("yes" if got.cut_short else "no"))
        ctx.log.info("op %s list_talk_ways: %s ways, %s of them told in %s rows, %s at most: %s to a step of the job's people, %s to one "
                     "after a question in another's script, %s with a question and no step after it; %s have a number that is a line's or "
                     "a text's and is held back", i, n(listed.found), n(listed.told), n(len(listed.rows)), n(talk_ways.ROWS_MOST),
                     n(listed.steps), n(listed.after), n(listed.none), n(listed.held))
        ctx.tables[o["as"]] = (list(talk_ways.COLUMNS), listed.rows)
        return 1, 1

    def _list_movements(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """S146 (DP66): which of the job's movements a few bodies have. The log holds counts of all of them together, which bear
        out the leads on where the files lie and how they are laid out, and which body could not be read whole."""
        self._safe_use_told()
        n, asked = logbook.n, o["bodies"]
        ctx.on_op(i, "running", 0, len(asked), None)

        def read(library: devkit_text.Library, exe: Path) -> movements.Reading:
            ctx.log.info("op %s list_movements: EldenNet's reader (sha256 %s) looks for %s movements of %s kinds of body", i,
                         own(library.sha256[:12]), n(len(o["movements"])), n(len(asked)))
            return movements.read(library, exe, asked, o["movements"], cancel=ctx.cancel, launch=self.devkit_helper,
                                  progress=lambda done: ctx.on_op(i, "running", done, len(asked), None), game_running=self._game_runs)

        got = self._read_devkit(movements.TIMEOUT // 60, read)
        reads, c = [b.read for b in got.bodies], movements.told(got)
        ctx.log.info("op %s list_movements: game version %s; %s of %s archives opened; of %s bodies every file was read, of %s only some, "
                     "and %s have none", i, own("v" + ".".join(str(x) for x in got.version) if got.version else "not known"),
                     n(got.usable), n(got.archives), n(reads.count(movements.WHOLE)), n(reads.count(movements.IN_PART)),
                     n(reads.count(movements.MISSING)))
        for b in got.bodies:
            if b.read == movements.IN_PART:
                why = b.answer if b.answer != devkit_text.OK else b.count["why"]
                ctx.log.info("op %s list_movements: body %s: %s of %s files and %s of %s tables could not be read%s", i, n(b.number),
                             n(b.count["unread"]), n(b.count["binders"]), n(b.count["tables_amiss"]), n(b.count["tables"]),
                             own(" (" + devkit_text.words(why) + ")" if why != devkit_text.OK else ""))
        total = {k: got.total(k) for k in movements.COUNTS}
        ctx.log.info("op %s list_movements: %s files that hold movements, %s of them a part, %s by its sets; %s movements, %s with their "
                     "name's number; %s tables with %s entries", i, n(total["binders"]), n(total["split"]), n(total["by_set"]),
                     n(total["files"]), n(total["agree"]), n(total["tables"]), n(total["entries"]))
        ctx.log.info("op %s list_movements: %s of %s are there, of %s bodies: %s with a file; the tables say %s stand for themselves, %s "
                     "move as another does, %s are another, %s not known", i, n(c["there"]), n(c["asked"]), n(c["with"]), n(c["file"]),
                     n(c["own"]), n(c["takes"]), n(c["another"]), n(c["unclear"]))
        ctx.log.info("op %s list_movements: %s say how long they last, %s of them by the other; %s files opened for it, %s don't say it", i,
                     n(c["lasts"]), n(c["by"]), n(total["looked"]), n(total["silent"]))
        ctx.tables[o["as"]] = (list(movements.COLUMNS), movements.settle(got))
        return len(asked), len(asked)

    def _list_turnings(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """S147 (DP67): which movements of a few bodies turn them on the spot. The log holds each body's counts, which bear out the leads
        on how a movement's file is laid out, in words that a log pack doesn't leave out."""
        self._safe_use_told()
        n, asked, named = logbook.n, o["bodies"], o.get("movements", [])
        ctx.on_op(i, "running", 0, len(asked), None)

        def read(library: devkit_text.Library, exe: Path) -> turnings.Reading:
            ctx.log.info("op %s list_turnings: EldenNet's reader (sha256 %s) looks for what takes %s kinds of body round on the spot", i,
                         own(library.sha256[:12]), n(len(asked)))
            return turnings.read(library, exe, asked, named, cancel=ctx.cancel, launch=self.devkit_helper,
                                 progress=lambda done: ctx.on_op(i, "running", done, len(asked), None), game_running=self._game_runs)

        got = self._read_devkit(turnings.TIMEOUT // 60, read)
        reads, listed = [b.read for b in got.bodies], turnings.settle(got)
        ctx.log.info("op %s list_turnings: game version %s; %s of %s archives opened; of %s bodies every file was read, of %s only some, "
                     "and %s have none", i, own("v" + ".".join(str(x) for x in got.version) if got.version else "not known"),
                     n(got.usable), n(got.archives), n(reads.count(movements.WHOLE)), n(reads.count(movements.IN_PART)),
                     n(reads.count(movements.MISSING)))
        for b in got.bodies:
            c = b.count
            if b.read == movements.IN_PART:
                why = b.answer if b.answer != devkit_text.OK else c["why"]
                ctx.log.info("op %s list_turnings: body %s: %s of %s files could not be read%s", i, n(b.number), n(c["unread"]),
                             n(c["binders"]), own(" (" + devkit_text.words(why) + ")" if why != devkit_text.OK else ""))
            if b.read != movements.MISSING:
                ctx.log.info("op %s list_turnings: body %s: %s files, and %s more of the same; %s say how the body goes, %s say nothing of "
                             "it, %s are not clear, %s are laid out in another way; %s last as long as their other numbers say; %s go "
                             "round, wherever they end, and on the spot by how far %s to one side and %s to the other", i, n(b.number),
                             n(c["files"]), n(c["again"]), n(c["read"]), n(c["still"]), n(c["unclear"]), n(c["other"]), n(c["agree"]),
                             n(c["turned"]), own("/".join(str(x) for x in b.steps[:4])), own("/".join(str(x) for x in b.steps[4:])))
        ctx.log.info("op %s list_turnings: %s on the spot in all; %s in the table, %s more the same as one of them, %s left out", i,
                     n(listed.on_the_spot), n(listed.on_the_spot - listed.alike - listed.left), n(listed.alike), n(listed.left))
        ctx.tables[o["as"]] = (list(turnings.COLUMNS), listed.rows)
        return len(asked), len(asked)

    def _list_plays(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """S146 (DP66): where the game's event scripts have a character that the job names play a movement or turn to somebody. The
        log holds counts only, and of the steps of other kinds which kinds they are: the two kinds are leads."""
        got = self._read_scripts(ctx, i, plays.STEP, lambda library, exe, maps, **more: plays.read(
            library, exe, maps, o["characters"], o["movements"], game_running=self._game_runs, **more), rounds=2,
            minutes=plays.TIMEOUT // 60)
        assert isinstance(got, switches.Reading)
        listed, n = plays.settle(got, o["movements"]), logbook.n
        refused = [m for m in got.maps if m.answer != devkit_text.OK]
        ctx.unread = ctx.unread or bool(refused)
        ctx.log.info("op %s list_plays: %s maps read, %s not; %s of %s characters asked about stand somewhere, with %s bodies; groups are "
                     "%s", i, n(len(got.maps) - len(refused)), n(len(refused)), n(len({r[2] for r in got.bodies})),
                     n(len(o["characters"])), n(len(got.bodies)), own("used" if got.grouped else "left out"))
        # Words that no name in the game is likely to be: two lines about this stayed out of a log pack for theirs (en-0129).
        ctx.log.info("op %s list_plays: whoever is meant, %s have a body move by a number and %s have it face another; %s hold a number "
                     "asked for; %s are for characters asked about", i, n(got.total("played")), n(got.total("turned")),
                     n(got.total("named")), n(len(got.rows)))
        ctx.log.info("op %s list_plays: %s found, %s in the table: %s by a number, %s facing another, %s of them without a number, %s of "
                     "other kinds; %s hold a number asked for", i, n(listed.found), n(len(listed.rows)),
                     n(listed.hows[plays.PLAYS]), n(listed.hows[plays.TURNS]), n(listed.plain), n(listed.hows[plays.ELSE]),
                     n(listed.named))
        for (bank, kind), many in listed.kinds.most_common(places.MOST_TOLD):
            ctx.log.info("op %s list_plays: another kind of step, %s in bank %s: %s times", i, n(kind), n(bank), n(many))
        ctx.tables[o["as"]] = (list(plays.COLUMNS), listed.rows)
        return got.asked, got.asked

    @staticmethod
    def _talks_counted(ctx: _Ctx, i: int, got: counts.Reading) -> None:
        n, whose = logbook.n, [t[5] for t in got.of(counts.OWNER)]
        ctx.log.info("op %s count_talks: %s talk scripts, %s more that could not be read, %s maps' files not read; %s kinds of "
                     "steps, %s kinds of questions", i, n(got.n(1, 1)), n(got.n(1, 2)), n(got.n(1, 6)), n(len(got.of(2))),
                     n(len(got.of(4))))
        ctx.log.info("op %s count_talks: %s rows of the talk sheet, %s of them said by no script and %s by several; %s runs of "
                     "rows", i, n(got.n(7, 1)), n(got.n(7, 2)), n(got.n(7, 3)), n(got.n(8, 1)))
        ctx.log.info("op %s count_talks: %s talks were asked about, the rows of %s are their own; %s scripts say a line while "
                     "nothing happens; the search was cut short: %s", i, n(len(whose)), n(whose.count(4)),
                     n(sum(sum(t[6:9]) for t in got.of(13) if t[1:3] == (0, 0))), own("yes" if got.n(14, 2) else "no"))
        settled = got.of(counts.SETTLED)
        ctx.log.info("op %s count_talks: %s scripts come to where they ask for the talk's key; %s questions have an answer while nothing "
                     "happens, %s of them another one than alone", i, n(sum(t[5] for t in settled if t[1] == counts.TALK_KEY)),
                     n(len(settled)), n(sum(t[6] for t in settled)))
        # S144: the parts of a script, which it begins by their numbers.
        ctx.log.info("op %s count_talks: %s numbers that %s kinds of steps are given are those of a part of the same script", i,
                     n(sum(t[10] for t in got.of(3))), n(len({t[1:3] for t in got.of(3) if t[10]})))
        # What follows the talk's key: by the turn of its stir, with every flag clear, the flags in one of seven ways (S131).
        key = next((t[8] for t in got.of(11) if t[1:3] == (counts.TALK_KEY, 1)), 0)
        said = [t for t in got.of(13) if t[1:3] == (key, 0)] if key else []
        behind = [t for t in got.of(13) if t[1:3] == (counts.BEHIND, 0)]
        ctx.log.info("op %s count_talks: with the talk's key pressed %s scripts say a line and %s say none; %s stop at a choice, and "
                     "behind %s of %s answers a line is said", i, n(sum(sum(t[6:9]) for t in said)), n(sum(t[5] for t in said)),
                     n(sum(t[5] for t in got.of(12) if key and t[1:4] == (key, 0, 9))),
                     n(sum(sum(t[6:9]) for t in behind)), n(sum(sum(t[5:9]) for t in behind)))
        # S145: those that the reader gives up on, by what there is too much of.
        long = {t[4]: t[5] for t in got.of(12) if key and t[1:4] == (key, 0, 8)}
        ctx.log.info("op %s count_talks: %s of them are given up as too long: %s for their steps, %s for their lines, %s for the parts and "
                     "machines out at once, %s for the work, %s for the answers offered", i, n(sum(long.values())),
                     *(n(long.get(k, 0)) for k in range(1, 6)))
        # S142: of the scripts that come back to the key without a line, what brings one: flags alone, or an answer changed too.
        sought = {t[1:3]: t[5:] for t in got.of(counts.SOUGHT) if t[1] in (0, 2)}
        silent, *by = (sought.get(k, (0,) * 6) for k in ((0, 0), (2, 0), (2, 1), (2, 2), (2, 3)))
        ctx.log.info("op %s count_talks: %s scripts come back to the talk's key without a line; %s of them say one with other flags alone, "
                     "%s with an answer changed too; %s were given up before all was tried", i, n(silent[0]), n(by[0][0]),
                     n(sum(x[0] for x in by[1:])), n(silent[2]))
        # S143: how near the others come to a line, in all their runs.
        near = [(t[2], t[5]) for t in got.of(counts.NEAR) if t[1] == 10]
        ctx.log.info("op %s count_talks: of the others %s come to a place with a way on to a line, the nearest %s steps before it; %s have "
                     "none", i, n(sum(some for left, some in near if left < 10)), n(min((left for left, _ in near if left < 10), default=0)),
                     n(sum(some for left, some in near if left == 10)))

    @staticmethod
    def _voices_counted(ctx: _Ctx, i: int, got: counts.Reading) -> None:
        n, enough = logbook.n, [t[5] for t in got.of(counts.ENOUGH)]
        ctx.log.info("op %s count_voices: %s banks, %s of them could not be read; %s recordings, %s of them not found, and %s whose "
                     "head could not be read", i, n(got.n(20, 1)), n(got.n(20, 2)), n(got.n(24, 1)), n(got.n(24, 5)),
                     n(got.n(24, 6)))
        ctx.log.info("op %s count_voices: %s recordings were gone through, %s of them to the end; nothing was decoded, and there is "
                     "no sound", i, n(got.n(28, 1)), n(got.n(28, 2)))
        ctx.log.info("op %s count_voices: %s voices named by rows of the talk sheet, %s of them lead to a recording that can be "
                     "read; %s people were asked about, %s of them have enough", i, n(got.n(29, 1)), n(got.n(29, 5)),
                     n(len(enough)), n(enough.count(3)))
        # Of any length that is told, and of 5 s or more (S140).
        silent = {t[1]: t[5:] for t in got.of(counts.SILENT)}
        some, long = (silent.get(k, (0,) * 6) for k in (0, 2))
        ctx.log.info("op %s count_voices: %s sounds are made as they play; %s sounds are silent, %s of them for 5 seconds or more, in "
                     "%s banks, %s of them common to all; %s rows of the talk sheet lead to one so long, and %s of the people have one in "
                     "a bank of theirs", i, n(got.n(counts.MADE, 1)), n(some[0]), n(long[0]), n(long[1]), n(long[4]), n(long[2]),
                     n(long[3]))

    @staticmethod
    def _speakers_counted(ctx: _Ctx, i: int, got: counts.Reading) -> None:
        n, alike = logbook.n, got.of(counts.ALIKE)
        ctx.log.info("op %s count_speakers: %s numbers of spoken texts, %s of them have a voice and %s a recording; %s voices in the "
                     "talk sheet, %s of them have a recording and the texts lead to %s of these", i, n(got.n(50, 1)), n(got.n(50, 3)),
                     n(got.n(50, 4)), n(got.n(51, 1)), n(got.n(51, 3)), n(got.n(51, 4)))
        ctx.log.info("op %s count_speakers: %s speakers with %s recordings, %s of them of 3 to 10 seconds; %s speakers stand on a map; "
                     "%s maps read, %s of them could not be", i, n(got.n(52, 1)), n(got.n(52, 2)), n(got.n(52, 3)), n(got.n(52, 6)),
                     n(got.n(53, 3) + got.n(53, 4)), n(got.n(53, 4)))
        ctx.log.info("op %s count_speakers: %s people were asked about; %s have a line with a recording, and of %s all lines begin as "
                     "their talks do", i, n(len(alike)), n(sum(t[5] > 0 for t in alike)), n(sum(0 < t[5] == t[6] for t in alike)))
        # DP63: whose line it is by the scripts' own numbers, and why numbers have no voice.
        if told := got.of(counts.TOLD):
            ctx.log.info("op %s count_speakers: by the scripts' own numbers %s recordings are one talk's, %s several talks' and %s no "
                         "talk's; the talk sheet agrees %s times, and %s times it does not", i, n(told[0][6]), n(told[0][7]),
                         n(told[0][5]), n(told[0][8]), n(told[0][9] + told[0][10]))
        # The best of the ways that the reader tried: a common beginning, a common ending.
        named, digits = got.of(counts.NAMED), got.of(counts.DIGITS)
        best = [max((t[6] for t in named if t[1] == way), default=0) for way in (1, 2)]
        ctx.log.info("op %s count_speakers: %s of the talk sheet's voices have none under the name that the reader makes, and %s events that play a "
                     "recording are asked for by none; looking for other names, a beginning came out for %s of the numbers tried, an "
                     "ending for %s", i, n(sum(t[6] for t in digits if t[1] == 0)), n(sum(t[6] - t[7] for t in got.of(counts.HELD))), *map(n, best))
        ctx.log.info("op %s count_speakers: %s ms for the banks, %s for the texts, %s for the recordings' heads, %s for the maps, %s "
                     "for the names", i, *(n(got.n(55, k)) for k in range(1, 6)))

    def _read_fights(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """S118 (DP43): the great fights' numbers from the game's event scripts. That the reader understands the scripts is
        known by the numbers themselves: at least half of the name numbers on the bars must be the game's, or nothing is
        handed on. The log holds counts only."""
        self._safe_use_told()
        self._imported("character_names")                    # before the reading, which takes a minute or so
        got = self._read_scripts(ctx, i, "read_fights", fights.read)
        ctx.log.info("op %s read_fights: %s bars without a name or a character, %s taken away, %s falls", i,
                     logbook.n(got.total("nameless")), logbook.n(got.total("hidden")), logbook.n(got.total("falls")))
        rows, kinds = fights.settle(got.rows)
        for k in kinds:
            ctx.log.info("op %s read_fights: steps of kind %s set %s flags where a foe falls, %s of them with the foe's own "
                         "number: %s", i, logbook.n(k.kind), logbook.n(k.flags), logbook.n(k.own),
                         own("kept" if k.kept else "left out"))
        c = fights.told(rows)
        ctx.log.info("op %s read_fights: %s bars with %s names for %s characters on %s maps; %s characters fall, %s of them "
                     "with a flag, %s with their own number's", i, logbook.n(c["bars"]), logbook.n(c["names"]),
                     logbook.n(c["foes"]), logbook.n(c["maps"]), logbook.n(c["falls"]), logbook.n(c["flagged"]),
                     logbook.n(c["own"]))
        ctx.log.info("op %s read_fights: of the characters with a bar %s fall in their map's script, %s of them with a "
                     "flag", i, logbook.n(c["both"]), logbook.n(c["both_flagged"]))
        stands = places.Index(self.paths.index).entities()
        if stands:
            at = fights.where(rows, stands)
            ctx.log.info("op %s read_fights: of the characters with a bar %s stand on their script's map, %s on another map, "
                         "%s on none", i, logbook.n(at["here"]), logbook.n(at["elsewhere"]), logbook.n(at["nowhere"]))
        else:
            ctx.log.info("op %s read_fights: not compared with where characters stand: there is no list of them "
                         "(index_places makes one)", i)
        self._verified_ids(ctx, i, "read_fights", "character_names", {r[4] for r in rows if r[0] == fights.BAR})
        ctx.tables[o["as"]] = (list(fights.COLUMNS), rows)
        return got.asked, got.asked

    def _read_text(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """S101 (DP39): the game's text in Settings' language, read whole through EldenNet's devkit, with the game open
        or closed; then each container goes into the text database. One that Smithbox's export filled is replaced only
        when every text agrees: Smithbox's way stays until this one has shown the same (design 0003 §5). Its table
        holds counts, never a text; no path and no text reaches a log line."""
        of = len(devkit_text.CONTAINERS)
        ctx.on_op(i, "running", 0, of, None)
        language = self.language()

        def read(library: devkit_text.Library, exe: Path) -> devkit_text.Reading:
            ctx.log.info("op %s read_text: EldenNet's reader (sha256 %s) reads the game's text (%s)", i,
                         own(library.sha256[:12]), own(language))
            return devkit_text.read(library, exe, language, cancel=ctx.cancel, launch=self.devkit_helper,
                                    progress=lambda done: ctx.on_op(i, "running", done, of, None))

        reading = self._read_devkit(devkit_text.TIMEOUT // 60, read)
        ctx.log.info("op %s read_text: game version %s; %s of %s archives opened", i,
                     own("v" + ".".join(str(x) for x in reading.version) if reading.version else "not known"),
                     logbook.n(reading.usable), logbook.n(reading.archives))
        rows: list[tuple] = []
        notes: list[str] = []
        for b in reading.binders:
            texts, skipped = textdb_mod.kept_texts({t: v.items() for t, v in b.tables.items()})
            source = self.textdb.source(b.container, language)
            found = devkit_text.compare(b, texts, self.textdb.tables(b.container, language))
            n = sum(len(t) for t in texts.values())
            differ = sum(r["other"] + r["only_now"] + r["only_before"] for r in found)
            kept = not b.refused and n > 0 and (source != textdb_mod.SMITHBOX or devkit_text.agrees(found))
            if kept:
                self.textdb.import_tables(texts, container=b.container, language=language, sha256=b.sha256(),
                                          skipped=skipped)
                ctx.fetched += n
            elif b.refused:
                notes.append("%s of the files in %s could not be read, so its texts are not taken over"
                             % (logbook.n(b.refused), b.container))
            elif n == 0:
                notes.append("%s holds no text in this language" % b.container)
            else:
                notes.append("%s texts of %s are not as in your Smithbox export, so that export stays in use"
                             % (logbook.n(differ), b.container))
            ctx.log.info("op %s read_text: %s: %s tables, %s texts, %s", i, own(b.container), logbook.n(len(b.tables)),
                         logbook.n(n), own("kept" if kept else "not kept"))
            if source is not None:
                ctx.log.info("op %s read_text: %s beside %s: %s the same, %s the same but for spaces, %s not", i,
                             own(b.container),
                             own("the Smithbox export" if source == textdb_mod.SMITHBOX else "the last reading"),
                             logbook.n(sum(r["same"] for r in found)), logbook.n(sum(r["spaced"] for r in found)),
                             logbook.n(differ))
            rows.extend(tuple(kept if c == "kept" else r[c] for c, _ in devkit_text.COLUMNS) for r in found)
        ctx.unit = "texts"
        ctx.note = "; ".join(notes) or None
        ctx.tables[o["as"]] = (list(devkit_text.COLUMNS), rows)
        return len(reading.binders), of

    def _probe_exe(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """S98 (DP36; EldenNet O89): the derivation's offline round R0. EldenNet's devkit tool, from the folder in
        Settings and checked by its SHA256SUMS, reads the game's executable with the game closed and writes its report
        into an empty folder of the workspace; its lint checks the report; the guard checks it in its form for a
        derivation report; it becomes the job's share file as the tool wrote it, with a local record of the run. Three
        steps: the tool, its lint, the guard. No path reaches a log line, an event or a file; the tool's own lines
        reach the job's log only in their own shape (devkit.shown)."""
        steps = 3
        ctx.on_op(i, "running", 0, steps, None)
        if ctx.builtin:
            raise _Fail("probe_exe runs in a job of the owner's, never in Extract")
        try:
            kit = devkit.locate(self.devkit_dir() or "")
        except devkit.DevkitError as e:
            raise _Fail(e.why) from None
        exe = game_mod.exe_path(self.game_dir() or "")
        if exe is None:
            raise _Fail(GAME_DIR_UNSET)
        work = self.paths.workspace / devkit.WORK_DIR
        out = work / devkit.OUT
        self._clear_work(work)
        try:
            work.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise _Fail("the devkit's working folder could not be made in the workspace: %s" % logbook.why(e)) from None
        ctx.log.info("op %s probe_exe: EldenNet's devkit tool (sha256 %s), with its leads (sha256 %s, %s labels), "
                     "reads the game's executable with the game closed", i, own(kit.tool_sha256[:12]),
                     own(kit.leads_sha256[:12]), logbook.n(len(kit.labels)))
        try:
            probe = self._devkit_run(ctx, kit, ["probe-exe", str(exe), "--derive", "--leads", str(kit.leads), "--out",
                                                str(out)], work, devkit.PROBE_TIMEOUT)
            self._devkit_lines(ctx, i, probe)
            if probe.code not in (0, 1):
                raise _Fail(devkit.probe_words(probe.code))
            try:
                data = fileio.read_limited(out, derive_mod.MAX_BYTES)
            except fileio.TooLarge:
                raise _Fail("the devkit's report is larger than 256 KiB, more than a derivation report holds, so "
                            "nothing is shared") from None
            except OSError as e:
                raise _Fail("the devkit tool ended (exit code %d) but its report could not be read: %s"
                            % (probe.code, logbook.why(e))) from None
            ctx.on_op(i, "running", 1, steps, None)
            lint = self._devkit_run(ctx, kit, ["lint", "--report", str(out)], work, devkit.LINT_TIMEOUT)
            self._devkit_lines(ctx, i, lint)
            if lint.code != 0:
                raise _Fail(devkit.lint_words(lint.code))
        finally:
            self._clear_work(work)
        ctx.on_op(i, "running", 2, steps, None)
        results = self.guard.check(data, declared={}, coverage={}, labels=kit.labels)
        if not all(r.ok for r in results):
            # The guard logs the refusal and writes nothing.
            self.guard.write(self.paths.share, o["name"], data, declared={}, coverage={}, labels=kit.labels)
        self._before_write(ctx)
        record = {"format": "datapiler-probe-exe/1", "job": {"id": ctx.job.id, "sha256": ctx.job.sha256},
                  "datapiler": jobs.VERSION, "date": time.strftime("%Y-%m-%d"),
                  "tool": {"sha256": kit.tool_sha256}, "leads": {"sha256": kit.leads_sha256, "labels": len(kit.labels)},
                  "probe_exit": probe.code, "lint_exit": lint.code, "complete": probe.code == 0,
                  "report": {"name": o["name"] + ".json", "size": len(data), "sha256": fileio.sha256_bytes(data)}}
        try:
            path = paths_mod.local_file(self.paths, ctx.job.id, jobs.PROBE_RUN)
            path.parent.mkdir(parents=True, exist_ok=True)
            fileio.write_atomic(path, (json.dumps(record, indent=1, ensure_ascii=True) + "\n").encode("ascii"))
        except (OSError, ValueError) as e:
            raise _Fail("the run's record could not be written to the workspace: %s" % logbook.why(e)) from None
        ctx.local.append(jobs.PROBE_RUN + ".json")
        ctx.share = (i, o["name"], data, {}, {}, kit.labels)
        ctx.log.info("op %s probe_exe: the report (%s bytes) is %s; the devkit's lint and the guard passed it",
                     i, logbook.n(len(data)), own("complete" if probe.code == 0 else
                                                  "incomplete: what the in-game round R1 finds is listed in it"))
        return steps, steps

    def _devkit_run(self, ctx: _Ctx, kit: "devkit.Kit", args: list[str], work: Path, timeout: float) -> "devkit.Result":
        """One run of the devkit's tool (devkit.run), its stops in DataPiler's words."""
        try:
            return devkit.run(list(self.devkit_launch(kit.tool)) + args, cwd=work, cancel=ctx.cancel,
                              game_running=self._game_runs, timeout=timeout)
        except devkit.Stopped as e:
            if e.reason == "cancelled":
                raise _Cancelled() from None
            if e.reason == "game":
                raise _Fail("the game started while EldenNet's devkit read its executable, so the tool was stopped and "
                            "nothing is shared: close the game, then press Start again") from None
            raise _Fail("EldenNet's devkit tool did not finish within %s minutes and was stopped"
                        % logbook.n(int(timeout // 60))) from None
        except OSError as e:
            raise _Fail("EldenNet's devkit tool could not be started: %s" % logbook.why(e)) from None

    @staticmethod
    def _devkit_lines(ctx: _Ctx, i: int, result: "devkit.Result") -> None:
        lines, left = devkit.shown(result.out + result.err)
        for line in lines:
            ctx.log.info("op %s probe_exe: the devkit says: %s", i, line)
        if left:
            ctx.log.info("op %s probe_exe: %s more lines of the devkit's are not shown", i, logbook.n(left))

    @staticmethod
    def _clear_work(work: Path) -> None:
        """Empties the devkit's working folder: the tool's report and its `.part` are gone once the share file holds
        what passed (or nothing did)."""
        try:
            if work.is_dir():
                for f in work.iterdir():
                    if f.is_file() or f.is_symlink():
                        f.unlink()
        except OSError:
            pass

    def _make_map_overview(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """S75: one PNG of a sheet's level of the exported map tiles, each with every piece revealed (S77), written to
        workspace/local/<job>/<name>.png on the PC. Never shared; no path reaches the log."""
        ctx.on_op(i, "running", 0, None, None)
        if o.get("from") == "game":
            return self._game_overview(ctx, i, o)
        w = self._plan(ctx, i, "make_map_overview")
        try:
            data, n = textures.overview(self.paths.root, o["sheet"], o["level"], rows_from=o.get("rows_from", "bottom"),
                                        variant=o.get("variant", "revealed"), code=o.get("code"),
                                        check=o.get("check", True), min_match=o.get("min_match", textures.MATCH_MIN),
                                        labels=o.get("labels", False), shrink=o.get("shrink", 1),
                                        masks=o.get("masks", True), workers=w.workers, memory=w.memory,
                                        skip=(self.paths.bin, self.paths.root / "update"), cancel=ctx.cancel,
                                        progress=lambda d, t: ctx.on_op(i, "running", d, t, None))
        except textures.Cancelled:
            raise link_mod.LinkCancelled("cancelled") from None
        except ValueError as e:
            raise _Fail(str(e)) from None
        except OSError as e:
            raise _Fail("a tile could not be read: %s" % logbook.why(e)) from None
        name = self._write_image(ctx, o, data)
        how = ("drawn from the game's own masks: %s from a mask's variant" % logbook.n(n["masked"])) if n["masks"] \
            else "%s joined from several revealed variants" % logbook.n(n["joined"])
        ctx.log.info("workspace image %s written: %s tiles (%s; %s variants left out as another image's or another "
                     "layout's; %s tiles outside the level's frame), %s by %s pixels, %s bytes (local, never shared)",
                     own(name), logbook.n(n["tiles"]), own(how), logbook.n(n["left_out"]), logbook.n(n["outside"]),
                     logbook.n(n["width"]), logbook.n(n["height"]), logbook.n(len(data)))
        return n["tiles"], n["tiles"]

    def _write_image(self, ctx: _Ctx, o: dict, data: bytes) -> str:
        try:
            path = paths_mod.local_image(self.paths, "extract" if ctx.builtin else ctx.job.id, o["name"])
            path.parent.mkdir(parents=True, exist_ok=True)
            fileio.write_atomic(path, data)
        except ValueError:
            raise _Fail("not a file name DataPiler writes") from None
        except OSError as e:
            raise _Fail("the workspace image could not be written: %s" % logbook.why(e)) from None
        name = o["name"] + ".png"
        ctx.local.append(name)
        return name

    def _told_or_fail(self) -> None:
        if not self._devkit_told():
            raise _Fail("run Extract's Characters on maps row once first: it shows EldenNet's words on safe use, which "
                        "hold for the map's pictures too")

    def _heights_told(self, ctx: _Ctx, i: int, op: str, sha256: str, got: "heights.Land | heights.Floor") -> None:
        ctx.log.info("op %s %s: EldenNet's reader (sha256 %s) read the game's own models; game version %s, %s of %s "
                     "archives opened; %s seconds, at most %s MB of memory", i, own(op), own(sha256[:12]),
                     own("v" + ".".join(str(x) for x in got.version) if got.version else "not known"),
                     logbook.n(got.usable), logbook.n(got.archives), logbook.n(got.took / 1000), logbook.n(got.memory))
        if got.counts["cut_short"]:
            ctx.log.warn("op %s %s: there were more triangles than the reader takes; the rest is left out", i, own(op))

    def _draw_heights(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """S111, S112 (DP39): how high the ground lies under one of the map's sheets, as an image on the PC, and in
        counts: what each tile's ground is made of, and how the game's characters stand on it."""
        self._told_or_fail()
        ctx.on_op(i, "running", 0, None, None)
        sheet = o["sheet"]
        puts = self._puts(ctx, i, o)

        def reading(library: devkit_text.Library, exe: Path):
            return (heights.read_land(library, exe, sheet, puts, cancel=ctx.cancel, launch=self.devkit_helper),
                    library.sha256, places.fingerprint(exe, library.sha256))

        land, sha256, mark = self._read_devkit(heights.TIMEOUT // 60, reading)
        self._heights_told(ctx, i, "draw_heights", sha256, land)
        if sheet != heights.UNDER:
            for of, pieces in (("the squares' own", land.squares), ("the far view's", land.afar)):
                ctx.log.info("op %s draw_heights: %s ground: %s", i, own(of), own(pieces.told()))
            ctx.log.info("op %s draw_heights: %s level squares that touch no ground round them taken away, %s samples of "
                         "them; %s models under 32 m across left out, and %s marks at the middle of a tile", i,
                         logbook.n(land.counts["slabs"]), logbook.n(land.counts["slab_samples"]),
                         logbook.n(land.counts["specks"]), logbook.n(land.counts["marks"]))
        for put, floor in zip(land.puts, land.floors):
            name = own(link_mod.map_name(put.map))
            if not floor.pieces.maps:
                ctx.log.warn("op %s draw_heights: %s is left out: %s", i, name, own(
                    "the game has no map of that number" if floor.pieces.why == devkit_text.NOT_FOUND
                    else devkit_text.words(floor.pieces.why)))
                continue
            ctx.log.info("op %s draw_heights: %s: %s; %s", i, name, own(floor.pieces.told()), heights.widths(floor))
            ctx.log.info("op %s draw_heights: %s: %s; %s cells of floor", i, name, heights.seen_by(floor),
                         logbook.n(floor.counts["cells"]))
            if turns := heights.turns(floor):
                ctx.log.info("op %s draw_heights: %s: %s", i, name, turns)
        tiles = heights.by_tile(land)
        ctx.log.info("op %s draw_heights: %s samples from the squares, %s from the far view, %s from the maps put there; "
                     "of %s tiles %s have the squares' ground alone, %s both, %s the far view's alone, %s none, and %s have "
                     "some of the maps'", i,
                     logbook.n(land.counts["from_squares"]), logbook.n(land.counts["from_afar"]),
                     logbook.n(land.counts["from_maps"]), logbook.n(len(land.tiles)), logbook.n(tiles["squares"]),
                     logbook.n(tiles["both"]), logbook.n(tiles["afar"]), logbook.n(tiles["none"]),
                     logbook.n(tiles["maps"]))
        ctx.log.info("op %s draw_heights: %s samples without ground filled in from what lies round them; %s of the sea slope "
                     "towards a straight end of it", i, logbook.n(land.counts["filled"]),
                     logbook.n(land.counts["sloped"]))
        index = places.Index(self.paths.index)
        if index.fits(mark):
            for where, c in heights.people(land, index.rows()).items():
                if not any(c.values()):
                    continue
                ctx.log.info("op %s draw_heights: characters %s: %s stand within %s metres of the ground, %s above, %s "
                             "below, %s where none was read", i, own(_WHOSE[where]),
                             logbook.n(c["on"]), logbook.n(int(heights.ON)), logbook.n(c["above"]),
                             logbook.n(c["below"]), logbook.n(c["none"]))
        else:
            ctx.log.info("op %s draw_heights: not compared with where characters stand: no list of them fits this game "
                         "and this reader (index_places makes one)", i)
        over, n, _ = self._read_level(ctx, i, "draw_heights", lambda reader: maptiles.overview(
            reader, sheet, 0, shrink=heights.LAND_SHRINK))
        try:
            left, top = heights.in_frame(n)
            data, width, height = heights.land_picture(land, over, left, top)
        except devkit.DevkitError as e:
            raise _Fail(e.why) from None
        ctx.log.info("op %s draw_heights: the map's picture is %s by %s pixels and begins %s across and %s down in the "
                     "sheet's frame of %s; its tiles are %s across and %s down of %s", i, logbook.n(n["width"]),
                     logbook.n(n["height"]), logbook.n(left), logbook.n(top), logbook.n(height),
                     logbook.n(n["columns"]), logbook.n(n["rows"]), logbook.n(heights.TILES))
        name = self._write_image(ctx, o, data)
        ctx.log.info("workspace image %s written: %s by %s pixels, %s bytes (local, never shared)", own(name),
                     logbook.n(width), logbook.n(height), logbook.n(len(data)))
        return n["tiles"], n["tiles"] + n["missing"]

    def _puts(self, ctx: _Ctx, i: int, o: dict) -> list[conversion.Put]:
        """S112: the maps a job puts on a sheet, each where the game's conversion rows have it. One that no row carries
        there is left out, and so is one whose rows put its parts in places of their own. No place goes into the log."""
        out: list[conversion.Put] = []
        if "maps" not in o:
            return out
        rows = conversion.named(*ctx.tables[o["rows"]])
        for m in o["maps"]:
            put = conversion.put(rows, link_mod.map_key(m), heights.SHEETS[o["sheet"]])
            if put is None:
                ctx.log.warn("op %s draw_heights: %s is left out: no conversion row leads from it to that sheet", i, own(m))
            elif put.apart > conversion.APART:
                ctx.log.warn("op %s draw_heights: %s is left out: %s rows put it in places up to %s metres apart", i,
                             own(m), logbook.n(put.ways), logbook.n(round(put.apart)))
            else:
                ctx.log.info("op %s draw_heights: %s is put there by conversion rows in turn: %s; ways of as few rows: %s, "
                             "at most %s metres apart", i, own(m), logbook.n(put.steps), logbook.n(put.ways),
                             logbook.n(round(put.apart, 1)))
                out.append(put)
        if not out and o["sheet"] == heights.UNDER:
            raise _Fail(own("no conversion row puts any of its maps on that sheet"))
        return out

    def _draw_floor(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """S111 (DP39): the floor of one map under the ground, as an image on the PC and in counts."""
        self._told_or_fail()
        ctx.on_op(i, "running", 0, None, None)

        def reading(library: devkit_text.Library, exe: Path):
            return heights.read_floor(library, exe, link_mod.map_key(o["map"]), cancel=ctx.cancel,
                                      launch=self.devkit_helper), library.sha256

        floor, sha256 = self._read_devkit(heights.TIMEOUT // 60, reading)
        self._heights_told(ctx, i, "draw_floor", sha256, floor)
        c = floor.counts
        ctx.log.info("op %s draw_floor: %s: %s; %s", i, own(o["map"]), own(floor.pieces.told()), heights.widths(floor))
        ctx.log.info("op %s draw_floor: %s: %s", i, own(o["map"]), own(heights.seen_by(floor)))
        if turns := heights.turns(floor):
            ctx.log.info("op %s draw_floor: %s: %s", i, own(o["map"]), turns)
        ctx.log.info("op %s draw_floor: %s: %s floors one above the other, %s of them reached on foot, %s cells shown", i,
                     own(o["map"]), logbook.n(c["layers"]), logbook.n(c["reached"]), logbook.n(c["cells"]))
        if not floor.cells:                      # an answer, and the maps after it still have theirs to give
            ctx.log.info("op %s draw_floor: %s: no picture, as no floor can be reached on foot from where its characters "
                         "stand", i, own(o["map"]))
            return 0, 0
        try:
            data, width, height = heights.floor_picture(floor)
        except devkit.DevkitError as e:
            raise _Fail(e.why) from None
        name = self._write_image(ctx, o, data)
        ctx.log.info("workspace image %s written: %s by %s pixels, %s bytes (local, never shared)", own(name),
                     logbook.n(width), logbook.n(height), logbook.n(len(data)))
        return c["cells"], c["cells"]

    def _read_level(self, ctx: _Ctx, i: int, op: str, made: Callable):
        """S107 (DP39): `made(reader)`, where reader is maptiles.read with the library, the game and what can stop it
        filled in; what it says of the reading goes into the log."""
        self._told_or_fail()

        def reading(library: devkit_text.Library, exe: Path):
            ctx.log.info("op %s %s: EldenNet's reader (sha256 %s) reads the game's own map pictures", i, own(op),
                         own(library.sha256[:12]))

            def reader(sheet: int, level: int, take: Callable, **more) -> maptiles.Level:
                got = maptiles.read(library, exe, sheet, level, take, cancel=ctx.cancel, launch=self.devkit_helper,
                                    progress=lambda d, t: ctx.on_op(i, "running", d, t, None), **more)
                others = ", ".join("%d (%d times)" % x for x in sorted(got.answers.items()) if x[0] != devkit_text.OK)
                version = "v" + ".".join(str(x) for x in got.version) if got.version else "not known"
                ctx.log.info("op %s %s: game version %s; %s of %s archives opened, threads: %s; %s places in the "
                             "level's masks, a tile at %s of them, %s of those read; answers of the others: %s", i, own(op),
                             own(version), logbook.n(got.usable), logbook.n(got.archives), logbook.n(got.threads),
                             logbook.n(len(got.masks)),
                             logbook.n(got.tiles), logbook.n(got.answers.get(devkit_text.OK, 0)), own(others or "none"))
                if got.refused:
                    ctx.log.warn("op %s %s: %s of the game's lists of masks have a form the reader does not know", i,
                                 own(op), logbook.n(got.refused))
                return got
            return made(reader)

        return self._read_devkit(maptiles.TIMEOUT // 60, reading)

    def _game_overview(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """S107: the same image from the game's own files. Never shared; no path reaches the log."""
        data, n, _ = self._read_level(ctx, i, "make_map_overview", lambda reader: maptiles.overview(
            reader, o["sheet"], o["level"], rows_from=o.get("rows_from", "bottom"),
            variant=o.get("variant", "revealed"), code=o.get("code"), labels=o.get("labels", False),
            shrink=o.get("shrink", 1), area=o.get("area", "map")))
        name = self._write_image(ctx, o, data)
        ctx.log.info("workspace image %s written from the game's own files: %s tiles, %s not read; %s by %s pixels, from "
                     "%s across and %s down in the whole level's %s by %s; %s bytes (local, never shared)", own(name),
                     logbook.n(n["tiles"]), logbook.n(n["missing"]), logbook.n(n["width"]), logbook.n(n["height"]),
                     logbook.n(n["left"]), logbook.n(n["top"]), logbook.n(n["of_width"]), logbook.n(n["of_height"]),
                     logbook.n(len(data)))
        return n["tiles"], n["tiles"] + n["missing"]

    def _check_game_tiles(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """S107: a level's tiles as the game's own files have them, in numbers. An export of the same level that is
        found in DataPiler's folder is compared pixel for pixel; none is needed."""
        ctx.on_op(i, "running", 0, None, None)
        try:
            exports = textures.tile_set(self.paths.root, o["sheet"], skip=(self.paths.bin, self.paths.root / "update"),
                                        cancel=ctx.cancel).levels.get(o["level"], {})
        except textures.Cancelled:
            raise link_mod.LinkCancelled("cancelled") from None
        except (OSError, ValueError):                # the exports' own faults: this step does without them
            exports = {}
        rows, _, lines = self._read_level(ctx, i, "check_game_tiles", lambda reader: maptiles.check(
            reader, o["sheet"], o["level"], exports))
        ctx.tables[o["as"]] = (list(maptiles.COLUMNS), rows)
        beside = [r for r in rows if r[9] >= 0]
        ctx.log.info("op %s check_game_tiles: sheet %s, level %s: neighbours are %s apart to the right and %s upwards, "
                     "against %s within a tile (hundredths of a colour step, -1: not measured)", i, o["sheet"],
                     o["level"], maptiles.mean(rows, "right"), maptiles.mean(rows, "above"),
                     maptiles.mean(rows, "inside"))
        ctx.log.info("op %s check_game_tiles: straight lines of pixels a little see-through: %s", i, own(lines))
        ctx.log.info("op %s check_game_tiles: %s tiles compared with an export: %s the same in every pixel, the largest "
                     "difference %s", i, logbook.n(len(beside)),
                     logbook.n(sum(1 for r in beside if r[9] == 0 and r[10] == 0)),
                     max((max(r[9], r[10]) for r in beside), default=0))
        return len(rows), len(rows)

    def _listed(self, ctx: _Ctx, i: int, param: str) -> list[int]:
        """The param's row ids, as Smithbox lists them. S141: Smithbox answered once with no rows of a param that has
        thousands, and with no error, LIKELY as its project wasn't loaded yet. The job took the param for empty and stopped
        at a later step, with words about something else (en-0121). So where none are listed, a param that always has some
        is asked too."""
        ids = self.link.list_param_rows(param)
        if ids:
            return ids
        if param == FULL_PARAM or not self.link.list_param_rows(FULL_PARAM):
            raise _Fail(NOT_LOADED % ", ".join(dict.fromkeys((param, FULL_PARAM))))
        ctx.log.warn("op %s: Smithbox lists no rows of %s, though it does of %s", i, own(param), own(FULL_PARAM))
        return ids

    def _check_fields(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """S67: one row per field the job names: its place in the job's list, whether the server's answer for the
        param's first row has it, and its type as a number (fields.type_code). No value and no name is kept."""
        names = list(o["fields"])
        ctx.on_op(i, "running", 0, len(names), None)
        types = self.link.field_types(o["param"])
        if not types:
            self._listed(ctx, i, o["param"])
        rows = [[j, f in types, fields.type_code(types.get(f))] for j, f in enumerate(names)]
        ctx.checked.setdefault(o["param"], {}).update({f: types[f] for f in names if f in types})
        ctx.tables[o["as"]] = ([c for c in jobs.CHECK_COLUMNS], rows)
        found = sum(1 for r in rows if r[1])
        ctx.log.info("op %s check_fields: %s of %s fields named are in the server's answer", i, logbook.n(found),
                     logbook.n(len(names)))
        return found, len(names)

    def _fetch_rows(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        param = o["param"]
        cols = [("id", "int")]
        for j, f in enumerate(o["fields"]):
            if f == "id":
                continue
            listed_type = fields.PARAMS[param].get(f)
            if listed_type is None:
                # DP24 (S72): read only once this job's check_fields found it, with the type the server named.
                found = ctx.checked.get(param, {})
                if f not in found:
                    raise _Fail("field %d of this read is not in the server's answer (its check_fields found no such "
                                "field), so nothing is read" % j)
                listed_type = fields.checked_type(found[f])
                if listed_type is None:
                    raise _Fail("field %d of this read is text or of a type DataPiler does not read" % j)
            cols.append((f, listed_type))
        old = self._kept_param(ctx, o, cols)
        if old is not None:
            # DP23 (S71): the regulation and Smithbox's build are those of the last run's version, so the param's rows
            # cannot have changed: the rows kept from that version are this version's too, and are not read again.
            rows = [tuple(r) for r in old["rows"]]
            ctx.on_op(i, "running", len(rows), len(rows), None)
            ctx.tables[o["as"]] = (cols, rows)
            if old.get("listed") is not None:
                ctx.sources[i] = _Source(param, old["listed"], len({r[0] for r in rows}) == len(rows))
            ctx.reads[i] = {"op": i, "kind": "fetch_rows", "table": o["as"], "param": param, "columns": cols,
                            "listed": old.get("listed"), "rows": rows, "kept_from": old["_folder"]}
            ctx.log.info("op %s fetch_rows: the regulation and Smithbox's build are those of %s, so the rows of %s "
                         "cannot have changed: its %s rows kept from that version are used, not read again", i,
                         own(versions.label(ctx.prior["key"])), own(param), logbook.n(len(rows)))
            return len(rows), len(rows)
        ids = o.get("ids")
        listed: int | None = None
        if isinstance(ids, list):
            row_ids = list(dict.fromkeys(ids))
            # Check 6 measures a share table against the whole param's rows, as Smithbox lists them.
            if ctx.job.share_name is not None:
                listed = len(self._listed(ctx, i, param))
        else:
            every = self._listed(ctx, i, param)
            listed = len(every)
            row_ids = [x for x in every if ids["from"] <= x <= ids["to"]] if isinstance(ids, dict) else list(every)
        ctx.on_op(i, "running", 0, len(row_ids), None)
        t0 = time.monotonic()
        recs = self.link.get_param_rows(param, row_ids, [c for c, _ in cols], cancel=ctx.cancel,
                                        progress=lambda d, t: ctx.on_op(i, "running", d, t, None))
        if not recs and listed is None:
            self._listed(ctx, i, param)                    # ids that have no row, or a project that isn't loaded
        rows: list[tuple] = []
        for rec in recs:
            row = []
            for j, (c, t) in enumerate(cols):
                v = rec.get(c) if isinstance(rec, dict) else None
                if not _type_ok(t, v):
                    raise _Fail("the server sent a value of another type than DataPiler reads (field %d)" % j)
                row.append(v)
            rows.append(tuple(row))
        ctx.tables[o["as"]] = (cols, rows)
        if not ctx.builtin:
            ctx.reads[i] = {"op": i, "kind": "fetch_rows", "table": o["as"], "param": param, "columns": cols,
                            "listed": listed, "rows": rows}
        if listed is not None:
            # Smithbox lists each row id once, but a row id may be held by more than one row: the share tables of this
            # read are measured by their ids only when no id repeats among the rows it read (S19).
            ctx.sources[i] = _Source(param, listed, len({r[0] for r in rows}) == len(rows))
        if ctx.builtin:
            ctx.fetched += len(rows)
            ctx.unit = "rows"
            _extract_log.info("%s: %s rows read in %s s", own(param), logbook.n(len(rows)),
                              logbook.n(time.monotonic() - t0))
        return len(rows), len(rows)

    def _map_limits(self, ctx: _Ctx, i: int) -> dict:
        """S59 (DP19): Smithbox's saved preferences, said in the log, set how long the first map may take: 10 s with
        model rendering off, 300 s with it on (and a warning), none passed when they cannot be read."""
        try:
            prefs = smithbox_mod.map_prefs()
        except Exception:
            prefs = None
        if not prefs or prefs.get("rendering") is None:
            ctx.log.info("op %s load_maps: Smithbox's saved preferences could not be read - the first map may take "
                         "as long as the job allows", i)
            return {}
        havok = "skipped" if prefs.get("skip_havok") else "loaded" if prefs.get("skip_havok") is False else "unknown"
        if prefs["rendering"]:
            ctx.log.warn("op %s load_maps: Smithbox's saved preferences have Enable Model Rendering on (Havok %s), so "
                         "each map loads its models and textures, a minute or more for a big one: turn it off in "
                         "Smithbox's Preferences, Viewport. The first map may take 300 s. (Smithbox saves its "
                         "preferences when it closes, so a change made since may not show here.)", i, own(havok))
            return {"first_timeout": 300.0}
        ctx.log.info("op %s load_maps: Smithbox's saved preferences have model rendering off (Havok %s): 10 s a map "
                     "before it is skipped for now", i, own(havok))
        return {"first_timeout": 10.0}

    def _resolve_maps(self, maps: Sequence[str]) -> list[str]:
        """A job's map list with each family (`m10_*`, S45) replaced by the project's maps of that area, in order,
        each once. Ids the project does not have stay; open_maps and read_placements skip them."""
        fams = [m for m in maps if jobs.MAP_FAMILY_RX.fullmatch(m)]
        known = list(self.link.all_maps()) if fams else []
        out: list[str] = []
        for m in maps:
            for x in ([k for k in known if k.startswith(m[:-1])] if m in fams else [m]):
                if x not in out:
                    out.append(x)
        return out

    def _unused_names(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """The entries of a text set that no row of a table names (S47), with their layers and, locally, their
        texts. Check 6 measures the table against the set's entries (a source of its own)."""
        text = o["text"]
        words = jobs.TEXT_WORDS[text]
        lang = self.language()
        from . import textdb as textdb_mod
        pairs = textdb_mod.TEXT_SETS.get(text) or ()
        if not any(self.textdb.has(c, lang)
                   for c in textdb_mod.IN_CONTAINERS.get(text) or dict.fromkeys(c for c, _ in pairs)):
            raise _Fail(_not_imported(text))
        layers = self.textdb.layers(text, lang)
        names = self.textdb.names(text, lang)
        cols, rows = ctx.tables[o["rows"]]
        k = [c for c, _ in cols].index(o["key"])
        used = {r[k] for r in rows if isinstance(r[k], int) and not isinstance(r[k], bool)}
        out = [(n, layers[n], names.get(n)) for n in sorted(layers) if n not in used]
        ctx.tables[o["as"]] = (list(jobs.UNUSED_COLUMNS), out)
        ctx.sources[i] = _Source(text, len(layers), True)
        ctx.log.info("op %s unused_names: %s of %s entries of %s are named by no row of %s", i,
                     logbook.n(len(out)), logbook.n(len(layers)), own(text), own(o["rows"]))
        return len(out), len(layers)

    def _read_placements(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        not_loaded: list[str] = []
        if o["maps"] == "all":
            maps = list(self.link.loaded_maps())
            if not maps:
                with self._lock:
                    self._map_hint = "load the maps in Smithbox first"
                raise _Fail("no map is loaded in Smithbox - load the maps in Smithbox first")
        else:
            maps = self._resolve_maps(o["maps"])
            known = set(self.link.all_maps())
            # S57: a map load_maps skipped (it would not load) is left out here too, with a log line.
            skip = set(getattr(self.link, "skipped_maps", None) or ())
            skip = {m for m in skip if not self.link.is_loaded(m)} if skip and hasattr(self.link, "is_loaded") else skip
            if skip & set(maps):
                ctx.log.info("op %s read_placements: %s maps that did not load are left out", i,
                             logbook.n(len(skip & set(maps))))
            not_loaded = sorted(skip & set(maps))
            maps = [m for m in maps if m not in skip]
            have = [m for m in maps if m in known]
            if len(have) < len(maps):
                # A map id the project does not have is skipped; a map it has but has not loaded fails, clearly.
                ctx.log.info("op %s read_placements: %s of %s map ids are not maps of this Smithbox project and were "
                             "skipped", i, logbook.n(len(maps) - len(have)), logbook.n(len(maps)))
            maps = have
        rows: list[tuple] = []
        per_map: dict[str, int] = {}
        read: dict[str, list[tuple]] = {}
        t0 = time.monotonic()
        if o["maps"] != "all" and not ctx.plan:
            ctx.plan = list(maps)
        ctx.on_op(i, "running", 0, len(maps), None)
        kept = sum(1 for m in maps if m in ctx.kept)
        if kept and o["maps"] != "all":
            ctx.log.info("op %s read_placements: %s of %s maps come from what was read and kept", i, logbook.n(kept),
                         logbook.n(len(maps)))
        for k, m in enumerate(maps):
            if ctx.cancel.is_set():
                raise _Cancelled()
            got = ctx.kept.get(m) if o["maps"] != "all" else None
            if got is None:
                got = self._placements_of(m)
                if ctx.progress is not None and o["maps"] != "all":
                    ctx.kept[m] = got
                    ctx.progress.add(m, got)
            rows.extend(got)
            read[m] = list(got)
            n = len(got)
            per_map[m] = min(n, per_map.get(m, n))
            ctx.on_op(i, "running", k + 1, len(maps), round(time.monotonic() - t0, 1))
        ctx.tables[o["as"]] = (list(jobs.PLACEMENT_COLUMNS), rows)
        # Check 6: the placements of every map the job read, a map read twice counted once (the lower count).
        for m, n in per_map.items():
            ctx.placed[m] = min(n, ctx.placed.get(m, n))
        ctx.sources[i] = _Source(PLACEMENTS, None, False)
        if ctx.builtin:
            ctx.fetched += len(rows)
            ctx.unit = "placements"
        else:
            ctx.reads[i] = {"op": i, "kind": "read_placements", "table": o["as"],
                            "columns": list(jobs.PLACEMENT_COLUMNS), "maps": read, "not_loaded": not_loaded}
        return len(maps), len(maps)

    @staticmethod
    def _kept(ctx: _Ctx) -> dict | None:
        """S66: what Resume goes on from - maps read and kept of the maps the job reads, and the first it has yet to
        read - or None when nothing is kept."""
        if ctx.progress is None or not ctx.kept:
            return None
        if ctx.plan:
            done = [m for m in ctx.plan if m in ctx.kept]
            nxt = next((k for k, m in enumerate(ctx.plan) if m not in ctx.kept), None)
            return {"maps": len(done), "of": len(ctx.plan), "next": ctx.plan[nxt] if nxt is not None else None,
                    "next_n": nxt + 1 if nxt is not None else None}
        return {"maps": len(ctx.kept), "of": None, "next": None, "next_n": None}

    def _placements_of(self, map_id: str) -> list[tuple]:
        """The placed characters of one loaded map, as rows of numbers (PLACEMENT_COLUMNS)."""
        out: list[tuple] = []
        for p in self.link.placements(map_id):
            row = (p.map, p.entity_id, p.npc_param_id, p.talk_id, p.model)
            if not all(_type_ok("int", v) for v in row):
                raise _Fail("the server sent a placement that is not numbers only")
            out.append(row)
        return out

    def _open_progress(self, ctx: _Ctx, card_id: str) -> None:
        """S63: a job that reads placements of named maps keeps them as it reads them; what an earlier run of the
        same job, on the same game and Smithbox, kept is taken up."""
        if not any(o["op"] == "read_placements" and o["maps"] != "all" for o in ctx.job.ops):
            return
        prov = self._prov()
        if prov is None:
            # Not known which game the saved progress is of: this run keeps none, and leaves what is saved in place.
            ctx.log.warn("the provenance block is not complete, so this run keeps no map progress and leaves the saved "
                         "progress where it is")
            return
        key = {"job_sha256": ctx.job.sha256, **{k: prov.get(k) for k in MAPS_KEY}}
        ctx.progress = _MapProgress(self._folder(card_id) / MAPS_FILE, key,
                                    drop=lambda: self._bin_stale_progress(card_id))
        ctx.kept = ctx.progress.load()
        if ctx.progress.stale:
            ctx.progress, ctx.kept = None, {}
        if ctx.kept:
            ctx.log.info("%s maps read by an earlier run of this job are kept and not read again",
                         logbook.n(len(ctx.kept)))

    def _maps_read_later(self, ctx: _Ctx, i: int) -> set[str]:
        """The maps a read_placements after op i names, so load_maps can read each as soon as it loads (S63)."""
        out: set[str] = set()
        for o in ctx.job.ops[i + 1:]:
            if o["op"] == "read_placements" and o["maps"] != "all":
                out.update(self._resolve_maps(o["maps"]))
        return out

    def _read_now(self, ctx: _Ctx, map_id: str) -> None:
        """S63: read a map's placements as soon as it loads, and keep them on disk at once."""
        if map_id in ctx.kept or ctx.progress is None:
            return
        rows = self._placements_of(map_id)
        ctx.kept[map_id] = rows
        ctx.progress.add(map_id, rows)

    def _imported(self, text: str) -> None:
        """Stops the step when no container that a text set stands in was imported."""
        pairs = textdb_mod.TEXT_SETS.get(text) or ()
        if not any(self.textdb.has(c, self.language())
                   for c in textdb_mod.IN_CONTAINERS.get(text) or dict.fromkeys(c for c, _ in pairs)):
            raise _Fail(_not_imported(text))

    def _verified_ids(self, ctx: _Ctx, i: int, op: str, text: str, numbers: set[int], *, must: bool = True) -> set[int]:
        """The entries of a text set, once its wrappers are verified with the owner's own data: P3's leads (ER01's) are
        used only when at least half of the rows' name numbers resolve in them. The share that did goes into the share
        file's provenance. When they don't, the step stops, or without `must` goes on with none of the set's entries."""
        from . import textdb as textdb_mod
        words = jobs.TEXT_WORDS[text]
        pairs = textdb_mod.TEXT_SETS.get(text) or ()
        if not pairs:
            raise _Fail("which text entries hold %s is not known, so %s cannot run" % (words, op))
        lang = self.language()
        self._imported(text)
        ids = self.textdb.ids(text, lang)
        wrappers = self.textdb.wrappers(text)
        if not numbers:
            raise _Fail("none of the rows joined has a name number (0 or above), so the wrapper leads of %s "
                        "cannot be verified - %s stops" % (words, op))
        resolved = len(numbers & ids)
        if resolved * 2 < len(numbers) or text in textdb_mod.WITHIN:         # where they stand: a lead of S117's too
            tables = "; ".join("%d %d" % x for x in self.textdb.standing(numbers, lang)[:8]) or "none"
            ctx.log.info("op %s %s: of the %s name numbers, these text tables hold: %s", i, own(op),
                         logbook.n(len(numbers)), own(tables))
        if resolved * 2 < len(numbers) and not must:
            ctx.log.warn("op %s %s: %s of %s numbers have a text in %s, too few to believe that it names them: it is left out",
                         i, own(op), logbook.n(resolved), logbook.n(len(numbers)), own(text))
            return set()
        if resolved * 2 < len(numbers):
            raise _Fail("only %s%% of the rows' name numbers (%s of %s) resolve in the wrappers %s of %s: at least "
                        "half must, so the leads do not hold for this data and %s stops"
                        % (resolved * 100 // len(numbers), "{:,}".format(resolved), "{:,}".format(len(numbers)),
                           jobs._and([str(w) for w in wrappers]), words, op))
        share = math.floor(resolved * 1000 / len(numbers)) / 1000      # never above what resolved
        record = ctx.names.get(text)
        if record is None or share < record["resolved"]:
            ctx.names[text] = {"wrappers": wrappers, "verified": True, "resolved": share}
        ctx.log.info("op %s %s: the wrapper leads %s verified, %s of %s name numbers resolve (%s%%)", i, own(op),
                     own(jobs._and([str(w) for w in wrappers])), logbook.n(resolved), logbook.n(len(numbers)),
                     logbook.n(resolved * 100 // len(numbers)))
        return ids

    def _join_names(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        text = o["text"]
        cols, rows = ctx.tables[o["rows"]]
        k = [c for c, _ in cols].index(o["key"])
        ids = self._verified_ids(ctx, i, "join_names", text, set(_name_numbers(rows, k)))
        lang = self.language()
        names = self.textdb.names(text, lang)
        layers = self.textdb.layers(text, lang)
        out = [tuple(r) + (r[k] in ids, layers.get(r[k], -1) if r[k] in ids else -1,
                           names.get(r[k]) if r[k] in ids else None) for r in rows]
        ctx.tables[o["as"]] = (list(cols) + list(jobs.JOIN_COLUMNS), out)
        return len(out), len(rows)

    def _check_names(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """S100 (DP38): whether the name of each number asked about holds the job's words, as whole words without case or
        accents. The text compared is the one the game shows (the newest layer's). It makes numbers alone: neither a
        name nor a word reaches the table, a file or the log."""
        from . import textdb as textdb_mod
        text = o["text"]
        cols, rows = ctx.tables[o["rows"]]
        carried = _name_numbers(rows, [c for c, _ in cols].index(o["key"]))
        ids = self._verified_ids(ctx, i, "check_names", text, set(carried))
        names = self.textdb.names(text, self.language())
        out = []
        for j, q in enumerate(o["questions"]):
            number = q["id"]
            if number not in ids:
                holds = -1
            else:
                asked = {x for w in q["words"] for x in textdb_mod.words_of(w)}
                holds = int(asked <= set(textdb_mod.words_of(names[number])))
            out.append((j, number, holds, carried.get(number, 0)))
        ctx.tables[o["as"]] = (list(jobs.NAME_CHECK_COLUMNS), out)
        ctx.sources[i] = _Source(NAME_CHECKS, self.textdb.table_size(text, self.language()), False)
        said = [sum(1 for r in out if r[2] == v) for v in (1, 0, -1)]
        ctx.log.info("op %s check_names: of %s questions about %s, %s are answered yes, %s no, and %s ask about a "
                     "number without a text", i, logbook.n(len(out)), own(text), logbook.n(said[0]), logbook.n(said[1]),
                     logbook.n(said[2]))
        return len(out), len(out)

    def _check_items(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        """S121 (DP47): the places of the game's item lots that the job's flags or item numbers pick, and whether each item's
        name holds the job's words; or those of the items whose names hold them (S122, DP49). Which text set names a kind of item is a lead, borne out by all of the lots' items of that
        kind. It makes numbers alone, as check_names does."""
        cols, rows = ctx.tables[o["rows"]]
        used = [(c, t) for c, t in cols if c == "id" or c.startswith(("lotItem", items.ROW_FLAG))]
        if any(t != "int" for _, t in used):
            raise _Fail("a field of the item lots does not hold whole numbers, so check_items cannot read them")
        found = items.places([c for c, _ in cols], rows)
        names: dict[int, dict[int, str]] = {}
        for kind, numbers in sorted(items.of_kind(found).items()):
            text = items.KINDS.get(kind)
            ctx.log.info("op %s check_items: %s items of kind %s stand in the lots, named by %s", i, logbook.n(len(numbers)),
                         logbook.n(kind), own(text or "no text that DataPiler knows"))
            if text is not None and self._verified_ids(ctx, i, "check_items", text, numbers, must=False):
                names[kind] = self.textdb.names(text, self.language())
        out = items.answer(found, o["questions"], names, textdb_mod.words_of)
        ctx.tables[o["as"]] = (list(items.COLUMNS), out)
        lots = ctx.sources.get(ctx.job.lineage[o["rows"]].source)
        if lots is not None:
            ctx.sources[i] = _Source(lots.table, lots.of, False)
        c = items.told(out, len(o["questions"]))
        ctx.log.info("op %s check_items: of %s questions, %s are answered yes, %s no, %s have no text to compare, and %s "
                     "fit too many items to tell; %s of the numbers asked about stand in no lot; %s lots picked of %s", i, logbook.n(c["asked"]),
                     logbook.n(c["yes"]), logbook.n(c["no"]), logbook.n(c["without"]), logbook.n(c["many"]),
                     logbook.n(c["nowhere"]), logbook.n(c["lots"]), logbook.n(len(rows)))
        return len(o["questions"]), len(o["questions"])

    def _count(self, ctx: _Ctx, o: dict) -> tuple[int, int | None]:
        cols, rows = ctx.tables[o["rows"]]
        keep = _predicate(o.get("where"), cols)
        by = list(o.get("by") or [])
        idx = [[c for c, _ in cols].index(b) for b in by]
        counts: dict[tuple, int] = {}
        for r in rows:
            if keep(r):
                key = tuple(r[j] for j in idx)
                counts[key] = counts.get(key, 0) + 1
        if not by:
            out = [(counts.get((), 0),)]
        else:
            out = [k + (v,) for k, v in sorted(counts.items(), key=lambda kv: _sort_key(kv[0]))]
        ctx.tables[o["as"]] = ([cols[j] for j in idx] + [("count", "int")], out)
        return len(out), len(rows)

    def _select(self, ctx: _Ctx, tables: list[str], columns: dict | None) -> list[tuple[str, list, list]]:
        out = []
        for t in tables:
            cols, rows = ctx.tables[t]
            want = (columns or {}).get(t)
            if want:
                idx = [[c for c, _ in cols].index(c) for c in want]
                out.append((t, [cols[j] for j in idx], [tuple(r[j] for j in idx) for r in rows]))
            else:
                out.append((t, list(cols), list(rows)))
        return out

    def _write_local(self, ctx: _Ctx, o: dict) -> tuple[int, int | None]:
        chosen = self._select(ctx, o["tables"], o.get("columns"))
        data = _local_bytes(ctx.job.id, chosen)
        folder_id = "extract" if ctx.builtin else ctx.job.id
        try:
            path = paths_mod.local_file(self.paths, folder_id, o["name"])
            path.parent.mkdir(parents=True, exist_ok=True)
            fileio.write_atomic(path, data)
        except ValueError:
            raise _Fail("not a file name DataPiler writes") from None
        except OSError as e:
            raise _Fail("the workspace file could not be written: %s" % logbook.why(e)) from None
        name = o["name"] + ".json"
        ctx.local.append(name)
        ctx.log.info("workspace file %s written: %s tables, %s bytes", own(name), logbook.n(len(chosen)),
                     logbook.n(len(data)))
        events.emit("local.written", job=own(ctx.job.id), size=len(data))
        return 1, 1

    def _write_share(self, ctx: _Ctx, i: int, o: dict) -> tuple[int, int | None]:
        try:
            from .status import ProvenanceMissing
        except ImportError:                                  # pragma: no cover - CORE's module is always there
            ProvenanceMissing = ValueError                   # noqa: N806
        try:
            prov = dict(self.provenance())
        except ProvenanceMissing as e:
            raise _Fail("the provenance block is not complete: %s" % e) from None
        prov["names"] = {k: dict(v) for k, v in sorted(ctx.names.items())}
        chosen = self._select(ctx, o["tables"], o["columns"])
        tables = []
        declared: dict[str, list[str]] = {}
        coverage: dict[str, tuple[str | None, int, str] | None] = {}
        research = jobs.research_params(o.get("notes"))       # DP21, DP37: the params its research labels cover
        for t, cols, rows in chosen:
            if any(typ not in ("int", "number", "bool") for _, typ in cols):
                raise _Fail("a column of local text cannot go into a share file")
            tables.append({"name": t, "columns": [{"name": c, "type": typ} for c, typ in cols],
                           "rows": [list(r) for r in rows]})
            declared[t] = [c for c, _ in cols]
            lin = ctx.job.lineage.get(t)
            if lin is not None and lin.kind == "raw" and jobs.research_rows(lin, self._source_params(ctx), research):
                coverage[t] = None                   # DP21, DP37 (S69, S99): its label's table's rows, for research
            else:
                coverage[t] = self._coverage(ctx, t, declared[t])
        notes = list(o.get("notes") or [])
        if ctx.unread and MAPS_UNREAD not in notes:          # S104: whoever reads the file learns that maps are missing
            notes.append(MAPS_UNREAD)
        data = self.guard.build(job_id=ctx.job.id, job_sha256=ctx.job.sha256, provenance=prov, tables=tables,
                                notes=notes)
        results = self.guard.check(data, declared=declared, coverage=coverage)
        if not all(r.ok for r in results):
            # The guard logs the refusal and writes nothing.
            self.guard.write(self.paths.share, o["name"], data, declared=declared, coverage=coverage)
        ctx.share = (i, o["name"], data, declared, coverage, None)
        return 1, 1

    @staticmethod
    def _source_params(ctx: _Ctx) -> dict[int, str]:
        return {k: o["param"] for k, o in enumerate(ctx.job.ops) if o["op"] == "fetch_rows"}

    @staticmethod
    def _coverage(ctx: _Ctx, table: str, columns: list[str]) -> tuple[str | None, int, str] | None:
        """What check 6 measures for one share table (DP8, settled S19), as (column, of, source): source the game
        table it came from (a param, or PLACEMENTS), which the guard measures with the file's other tables from it;
        of that game table's rows. A table of counts alone (a count's `count`, without its groups) is not measured:
        None. Every other table is measured by its rows, one per row of its source or one per group of a count or a
        distinct (column None), but for a table that keeps a param's row id when no row id repeats among the rows
        its fetch_rows read: then by its distinct ids (column `id`), so that rows shared in two tables count once.
        Placements are always measured by their rows, as their entity ids can repeat. A table whose source's rows
        were not counted is measured against 0, so it fails unless it is empty."""
        lin = ctx.job.lineage.get(table)
        if lin is not None and not lin.per_row and list(columns) == ["count"]:
            return None
        if lin is not None and lin.source_op in ("check_fields", "read_map_tiles", "check_map_tiles",
                                                 "check_game_tiles", "unpack_game_file", "read_text",
                                                 "read_fights", "read_flags", "read_switches", "read_talks",
                                                 "read_asks", "list_talks", "count_images", *counts.STEPS,
                                                 talk_steps.STEP, talk_ways.STEP, movements.STEP, turnings.STEP,
                                                 plays.STEP):
            return None               # S67, S73, S81, S101, S107, S118, S119, S123, S125 to S128, S131, S132, S134, S146, S147: what fields, files or scripts are, never rows of a game table
        src = ctx.sources.get(lin.source) if lin is not None and lin.source is not None else None
        if lin is None or src is None:
            return (None, 0, UNKNOWN_SOURCE)
        if src.table == PLACEMENTS:
            return (None, sum(ctx.placed.values()), PLACEMENTS)
        if src.table in jobs.TEXTS:
            # DP17 (settled S48): what unused_names makes holds name numbers and layers only, never a text, and is not
            # held to check 6's half.
            return None
        of = src.of if src.of is not None else 0
        if src.unique and lin.id_col is not None and lin.id_col in columns:
            return (lin.id_col, of, src.table)
        return (None, of, src.table)


def _name_numbers(rows: list[tuple], k: int) -> dict[int, int]:
    """The name numbers (0 or above) in a table's column k, each with how many rows carry it."""
    out: dict[int, int] = {}
    for r in rows:
        v = r[k]
        if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
            out[v] = out.get(v, 0) + 1
    return out


def _ran_checked(v: object) -> dict | None:
    """A card's saved record of its last completed run (DP23), checked: {"key": a version key or None, "at", "kept",
    "moved"}; None for anything else."""
    if not isinstance(v, dict):
        return None
    key = v.get("key")
    if key is not None and versions.key_of(key) != key:
        return None
    at = v.get("at")
    return {"key": dict(key) if key else None,
            "at": float(at) if isinstance(at, (int, float)) and not isinstance(at, bool) else None,
            "kept": v.get("kept") is True, "moved": v.get("moved") is True}


def _guard_why(e: GuardFailed) -> str:
    """The card's and the log's words for a guard failure: the check, the place and what the check is about, never
    the value."""
    return "the guard refused the share file: %s (%s)" % (e, GUARD_WORDS.get(e.check, "a check"))


def _sort_key(key: tuple) -> tuple:
    """Numbers and flags in order; a missing value last."""
    return tuple((0, v) if v is not None else (1, 0) for v in key)
