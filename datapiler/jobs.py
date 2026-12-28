"""The `datapiler-job/1` format: the check on arrival and the preview (design 0001 §6, build plan §4.6).

A job is data, never code. Nothing in it is evaluated, used as a template or run: each operation comes from a closed
set, each argument is of its declared type and range, and every name it writes is a name, never a path. The check
finds every refusal at once, each naming the place and the rule in DataPiler's words. A refusal quotes the job's own
value only when it looks like an identifier (`QUOTE_RX`); otherwise it names the place alone.

Every table carries its lineage (DP8, settled S18): raw, as `fetch_rows` and `read_placements` make it; narrowed, by a
filter keeping only the named rows after `join_names` or by a filter on an explicit list of ids (`ids`); or an
aggregate, as `count` makes it by columns that hold no ids (a count of a raw table by its row id, or by a column of
other tables' ids such as `nameId`, lists that column and stays raw). `write_share` takes only narrowed and aggregate
tables, so no raw table or column of the game's data, nor a filter or distinct of one, reaches a share file; the
guard's check 6 is the backstop.

`_depth` follows LLM Jobrunner 1.2's `_depth`, with the limit 16 (build plan §7.2). `schema/datapiler-job-1.schema.json`
states the same format for job authors; `tests/test_schema.py` keeps the two in step."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field, replace
from typing import Collection, Mapping

from . import VERSION, conversion, devkit_text, event_asks, fields, fights, fileio, flags, gamefiles, guard, heights, maptiles, paths
from . import counts, images, items, movements, places, plays, switches, talk_lists, talk_steps, talk_ways, talks, textdb, textures, turnings
from .link import MAP_RX

# A family of maps by area, as `m10_*`: every map of the project whose id starts `m10_` (S45).
MAP_FAMILY_RX = re.compile(r"m\d{2}_\*")

FORMAT = "datapiler-job/1"
MAX_BYTES = 256 * 1024
MAX_DEPTH = 16
MAX_OPS = 64
OPS = ("fetch_rows", "check_fields", "load_maps", "read_placements", "index_places", "read_fights", "read_flags",
       "read_switches", "read_asks", "read_talks", "list_talks", "count_images", "count_talks", "count_voices",
       "count_models", "count_colours", "count_speakers", "list_talk_steps", "list_talk_ways", "list_movements", "list_turnings", "list_plays", "read_map_tiles",
       "check_map_tiles", "check_game_tiles", "unpack_game_file", "join_names", "unused_names", "check_names",
       "check_items", "filter", "count", "distinct", "write_local", "write_share", "make_map_overview",
       "draw_heights", "draw_floor", "probe_exe")

ID_RX = re.compile(r"[a-z0-9][a-z0-9-]{2,63}")
BUILTIN_ID_RX = re.compile(r"extract-[a-z][a-z0-9_]{0,55}")     # Extract's own jobs: extract-<row id>
TABLE_RX = re.compile(r"[a-z][a-z0-9_]{0,31}")
FIELD_RX = fields.FIELD_RX
NAME_RX = paths.NAME_RX
NEEDS_RX = re.compile(r"\d+\.\d+(\.\d+)?")
QUOTE_RX = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
TEXTS = guard.NAME_SETS                  # character, place, weapon, armour (S97) and area names (S117)
COMPARE = ("eq", "ne", "lt", "le", "gt", "ge")

# P5 (build plan §10): none of the seven allowed calls lists every map, so `load_maps` with "all" is refused in 0.1
# and maps are named by id. `read_placements` with "all" reads the maps loaded in Smithbox.
LOAD_ALL_MAPS = False

MAX_FIELDS = 32
MAX_IDS = 65_535
MAX_MAPS = 2_000
MAX_BY = 8
MAX_WHERE = 16
MAX_IN = 1_000
MAX_PICK = 1_000                         # filter's `ids`: an explicit list of row ids (DP8)
MAX_PICK_MAPS = 10                       # DP40: the maps a job may name to pick characters by, all its filters together
MAX_LOCAL_TABLES = 16
MAX_QUESTIONS = 128                      # check_names and check_items, over the whole job (DP38, DP47)
MAX_ASKS = 2                             # how often a job asks about one number, each time with other words (DP38)
MAX_WORDS = 3                            # the words of one question (DP38)
WORD_LETTERS = (3, 32)                   # the letters of one word (DP38)
MAX_FLAGS = 200                          # read_flags, read_asks and read_talks, over the whole job (DP44, DP52, DP53)
MAX_TALKS = talk_lists.TALKS_MOST        # list_talks, over the whole job (DP54)
MAX_CHARACTERS = 500                     # rows of the table of characters: read_switches, over the whole job (DP50)
MAX_SHARE_TABLES = 32
MAX_COLUMNS = 64
INT32 = (-2 ** 31, 2 ** 31 - 1)
INT_LIMIT = 2 ** 63

# Steps of Extract's own rows, in no job of the owner's and so not in the schema: read_text (S101), the game's text
# through EldenNet's devkit into the text database.
BUILTIN_OPS = ("read_text",)

# The keys of a job and of each operation: True when required. tests/test_schema.py checks the schema against these.
# `about` (S95, DP34; 0.2.39): the job's own words for the About block on its card.
TOP_KEYS: dict[str, bool] = {"format": True, "id": True, "title": True, "about": False, "ops": True, "needs": False}
ARGS: dict[str, dict[str, bool]] = {
    "fetch_rows": {"as": True, "param": True, "fields": True, "ids": False},
    "check_fields": {"as": True, "param": True, "fields": True},
    "load_maps": {"maps": True, "timeout": False},
    "read_placements": {"as": True, "maps": True},
    "read_map_tiles": {"as": True},
    "check_map_tiles": {"as": True, "sheet": True, "level": True},
    # S107 (DP39): the same places read from the game itself through EldenNet's devkit
    "check_game_tiles": {"as": True, "sheet": True, "level": True},
    "unpack_game_file": {"file": True, "as": False},
    "join_names": {"as": True, "rows": True, "key": True, "text": True},
    "filter": {"as": True, "rows": True, "where": False, "ids": False, "key": False, "slots": False,
               "speakers": False, "maps": False},
    "unused_names": {"as": True, "rows": True, "key": True, "text": True},
    # S100 (DP38): whether the names with given numbers hold given words; the job's own words, never the names
    "check_names": {"as": True, "rows": True, "key": True, "text": True, "questions": True},
    # S121 (DP47): which item goes with a flag the job names, or the reverse, and whether its name holds the job's words
    "check_items": {"as": True, "rows": True, "questions": True},
    "count": {"as": True, "rows": True, "by": False, "where": False},
    "distinct": {"as": True, "rows": True, "by": True},
    "write_local": {"name": True, "tables": True, "columns": False},
    "make_map_overview": {"name": True, "sheet": True, "level": True, "rows_from": False, "variant": False, "code": False,
                          "check": False, "min_match": False, "labels": False, "shrink": False, "masks": False, "from": False,
                          "area": False},
    # S111 (DP39): how high the ground lies, from the game itself through EldenNet's devkit
    "draw_heights": {"name": True, "sheet": True, "rows": False, "maps": False},
    "draw_floor": {"name": True, "map": True},
    "write_share": {"name": True, "tables": True, "columns": True, "notes": False},
    # S98 (DP36): EldenNet's devkit tool on the game's executable, with the game closed; its report is the share file
    "probe_exe": {"name": True},
    # S102 (DP39): every map's characters, from the game itself through EldenNet's devkit, kept in a local index
    "index_places": {"as": True, "maps": True},
    # S118 (DP43): the great fights' numbers, from the game's event scripts through EldenNet's devkit
    "read_fights": {"as": True},
    # S119 (DP44): where those scripts set a flag that the job names, or take it back
    "read_flags": {"as": True, "flags": True},
    # S123 (DP50): which flags those scripts ask before they switch a character that the job names on or off
    "read_switches": {"as": True, "characters": True},
    # S125 (DP52): where the game's talk scripts set or clear a flag that the job names, and which flags they ask before
    # S126 (DP53): or a flag that an earlier read_asks found, by that step's table
    "read_talks": {"as": True, "flags": False, "from": False},
    # S126 (DP53): which flags the event scripts ask before they set a flag that the job names
    "read_asks": {"as": True, "flags": True, "clears": False},
    # S127 (DP54): every flag that the talk scripts named by the job set, clear or ask
    "list_talks": {"as": True, "talks": True},
    # S128 (DP55): in which forms the game's icons and characters' textures are stored, counted
    "count_images": {"forms": True, "packs": True},
    # S131 (DP57 to DP59): counts over the game's talk scripts, its voices' recordings and its characters' models
    "count_talks": {"as": True, "rows": True, "people": False},
    "count_voices": {"as": True, "rows": True, "people": False},
    "count_models": {"as": True},
    # S139 (DP64): where the colours of those models lie
    "count_colours": {"as": True},
    # S135 (DP62): whether the numbers of the spoken texts lead to everybody's recordings
    "count_speakers": {"as": True, "rows": True, "people": False},
    # S132 (DP60): the steps of a few kinds in the game's talk scripts: whose, with which numbers, and what is asked before
    "list_talk_steps": {"as": True, "rows": True, "people": False, "steps": True},
    # S134 (DP61): what those scripts ask last before such a step, or a step right after one of the questions that the job names
    "list_talk_ways": {"as": True, "rows": True, "people": False, "steps": False, "questions": False, "behind": False},
    "list_movements": {"as": True, "bodies": True, "movements": True},
    "list_turnings": {"as": True, "bodies": True, "movements": False},
    "list_plays": {"as": True, "characters": True, "movements": True},
    "read_text": {"as": True},
}
LINK_OPS = ("fetch_rows", "check_fields", "load_maps", "read_placements")
READS = ("fetch_rows", "check_fields", "load_maps", "read_placements", "read_map_tiles", "check_map_tiles",
         "check_game_tiles", "unpack_game_file", "probe_exe", "read_text", "index_places", "read_fights", "read_flags",
         "read_switches", "read_asks", "read_talks", "list_talks", "count_images",
         "count_talks", "count_voices", "count_models", "count_colours", "count_speakers", "list_talk_steps", "list_talk_ways",
         "list_movements", "list_turnings", "list_plays")
# What check_fields makes (S67): one row per field the job names, by its place in the list - whether the server's
# answer has it, and its type as fields.type_code numbers it. Field names never go into the table; values never do.
CHECK_COLUMNS: tuple[tuple[str, str], ...] = (("field", "int"), ("present", "bool"), ("type", "int"))
COMPUTES = ("join_names", "unused_names", "check_names", "check_items", "filter", "count", "distinct")
IMAGES = ("make_map_overview", "draw_heights", "draw_floor")
WRITES = ("write_local", "write_share", *IMAGES)

# What read_placements and join_names make (build plan §4.6).
PLACEMENT_COLUMNS: tuple[tuple[str, str], ...] = (("map", "int"), ("entityId", "int"), ("npcParamId", "int"),
                                                   ("talkId", "int"), ("model", "int"))
OVERVIEW_FROM = ("export", "game")      # S107: whose tiles make_map_overview lays out; the exported ones by default
INDEX_COLUMNS = PLACEMENT_COLUMNS + places.MORE          # index_places (S102)
PLACES = ("read_placements", "index_places")             # the steps that read placed characters
# The columns the operations make themselves (join_names's `named` and `layer`, count's `count`); `name` is local
# text only. `layer` is the earliest layer that holds the name: 0 the base game, 1 DLC 1, 2 DLC 2, -1 none (S43).
MADE_COLUMNS = ("named", "layer", "count")
JOIN_COLUMNS: tuple[tuple[str, str], ...] = (("named", "bool"), ("layer", "int"), ("name", "text_local"))
# What unused_names makes (S47): each entry of a text set that no row of a table names, with its layer; `name` local.
UNUSED_COLUMNS: tuple[tuple[str, str], ...] = (("nameId", "int"), ("layer", "int"), ("name", "text_local"))
# What check_names makes (S100, DP38): one row per question, in the job's order: its place in the list, the number asked
# about, HOLDS (1: the name holds every word; 0: it doesn't; -1: the number has no text) and how many rows of the table
# carry the number. Neither the words nor the name is in it.
NAME_CHECK_COLUMNS: tuple[tuple[str, str], ...] = (("question", "int"), ("nameId", "int"), ("holds", "int"),
                                                   ("rows", "int"))
# filter's `slots: "boss"` (S46): placements whose entity id ends 800 to 899, the slots FromSoftware's maps give
# their bosses by habit (a lead, WHY§34).
BOSS_SLOTS = (800, 899)
# DP40: filter's two other picks of placed characters, `speakers` (a dialogue number above 0) and `maps` (up to
# MAX_PICK_MAPS maps the job names), with the column each reads. By either, a job picks MAX_PICK characters at most, all
# its filters together; the runner refuses more and never cuts a pick short.
PICKS = {"speakers": "talkId", "maps": "map"}
PICK_WORDS = {"speakers": "because they can talk", "maps": "by map"}
# Each source's row-id column (the id column of DP8 and check 6), and the columns `ids` may pick rows by.
ID_COLUMN = {"fetch_rows": "id", "read_placements": "entityId", "index_places": "entityId", "unused_names": "nameId"}
PICK_COLUMNS = {"fetch_rows": ("id",), "read_placements": ("entityId", "npcParamId"),
                "index_places": ("entityId", "npcParamId"), "unused_names": ("nameId",)}
# The placements' columns that hold other tables' ids (fields.REFERENCES holds the params'): a count of raw placements
# by one of them stays raw (DP8, S18; build plan §10, P15).
PLACEMENT_REFERENCES = ("npcParamId", "talkId", "model")
MAP_COORDS = "map_coords"      # DP21's label: a share file of the map tables' rows, for research (S69)
KEY_LAYOUT = "key_layout"      # DP37's label: a share file of the key-assignment tables' rows, for research (S99)
GREAT_FIGHTS = "great_fights"  # DP43's label: a share file of the fights' numbers, for research (S118)
SCRIPT_FLAGS = "script_flags"  # DP44's label: a share file of the places that set a flag, for research (S119)
SCRIPT_SWITCHES = "script_switches"  # DP50's label: a share file of what the scripts ask before they switch a character (S123)
TALK_FLAGS = "talk_flags"      # DP52's label: a share file of the steps of talk scripts that set such a flag (S125)
EVENT_ASKS = "event_asks"      # DP53's label: a share file of what the scripts ask before they set such a flag (S126)
TALK_LISTS = "talk_lists"      # DP54's label: a share file of the flags of the talks that the job names (S127)
IMAGE_COUNTS = "image_counts"  # DP55's label: a share file of the counts of the images' forms (S128)
# The research labels (DP21, DP37; S99), each with the params whose rows it lets into a share file whole, as fetch_rows
# read them or a per-row filter of them, for research only; such a file is never committed. A label lets only its own
# params' rows through, and every other table keeps DP8. Both checks use this one table: the job's (op_write_share)
# and the runner's (its _write_share).
RESEARCH_LABELS: dict[str, tuple[str, ...]] = {MAP_COORDS: fields.MAP_PARAMS, KEY_LAYOUT: fields.KEY_PARAMS}
DP8_RULE = ("a share file holds ids and numbers only for rows a job picked for a purpose (DP8): keep the named rows "
            "(a filter on named after join_names), pick an explicit list of ids (a filter with ids), or count them by "
            "columns that hold no ids")
ITEMS_RULE = ("of the game's item lots a share file holds only what check_items picks, by the flags or the item numbers "
              "that a job names (DP47)")
FIGHTS_RULE = ("what the game's event scripts say of its great fights goes into a share file for research alone, marked with "
               "the note `great_fights` (DP43)")
FLAGS_RULE = ("where the game's event scripts set a flag goes into a share file for research alone, marked with the note "
              "`script_flags` (DP44)")
SWITCHES_RULE = ("which flags the game's event scripts ask before they switch a character on or off goes into a share file for "
                 "research alone, marked with the note `script_switches` (DP50)")
TALKS_RULE = ("where the game's talk scripts set a flag or clear it, and what they ask before, goes into a share file for "
              "research alone, marked with the note `talk_flags` (DP52)")
ASKS_RULE = ("which flags the game's event scripts ask before they set a flag goes into a share file for research alone, "
             "marked with the note `event_asks` (DP53)")
LISTS_RULE = ("which flags a talk script sets, clears and asks goes into a share file for research alone, marked with the note "
              "`talk_lists` (DP54)")
IMAGES_RULE = ("in which forms the game's images are stored goes into a share file for research alone, marked with the note "
               "`image_counts` (DP55)")
TALK_COUNTS_RULE = ("what the game's talk scripts are made of goes into a share file for research alone, marked with the note "
                    "`talk_counts` (DP58)")
VOICE_COUNTS_RULE = ("what the game holds of voices goes into a share file for research alone, marked with the note "
                     "`voice_counts` (DP59, DP65)")
MODEL_COUNTS_RULE = ("how large the game's characters' models are goes into a share file for research alone, marked with the note "
                     "`model_counts` (DP57)")
COLOUR_COUNTS_RULE = ("where the colours of the game's characters' models lie goes into a share file for research alone, marked with "
                      "the note `colour_counts` (DP64)")
SPEAKER_COUNTS_RULE = ("whether the numbers of the game's spoken texts lead to its voice recordings goes into a share file for "
                       "research alone, marked with the note `speaker_counts` (DP62)")
STEPS_RULE = ("which steps of a few kinds the game's talk scripts have goes into a share file for research alone, marked with the "
              "note `talk_steps` (DP60)")
WAYS_RULE = ("what the game's talk scripts ask before a step goes into a share file for research alone, marked with the note "
             "`talk_ways` (DP61)")
MOVEMENTS_RULE = ("which of a job's movements the game's characters have goes into a share file for research alone, marked with the "
                  "note `movements` (DP66)")
TURNINGS_RULE = ("which movements turn the game's characters on the spot goes into a share file for research alone, marked with the note "
                 "`turnings` (DP67)")
PLAYS_RULE = ("where the game's event scripts have a character play a movement goes into a share file for research alone, marked with "
              "the note `script_plays` (DP66)")
# What the game's scripts gave, by the step that read it: the label a share file of it needs, and the words that say so.
SCRIPT_RULES = {"read_fights": (GREAT_FIGHTS, FIGHTS_RULE), "read_flags": (SCRIPT_FLAGS, FLAGS_RULE),
                "read_switches": (SCRIPT_SWITCHES, SWITCHES_RULE),
                "read_talks": (TALK_FLAGS, TALKS_RULE), "read_asks": (EVENT_ASKS, ASKS_RULE),
                "list_talks": (TALK_LISTS, LISTS_RULE),
                "count_images": (IMAGE_COUNTS, IMAGES_RULE),                 # and of the images, their counts
                "count_talks": (counts.LABELS["count_talks"], TALK_COUNTS_RULE),            # and the three of S131
                "count_voices": (counts.LABELS["count_voices"], VOICE_COUNTS_RULE),
                "count_models": (counts.LABELS["count_models"], MODEL_COUNTS_RULE),
                "count_colours": (counts.LABELS["count_colours"], COLOUR_COUNTS_RULE),          # and S139's
                "count_speakers": (counts.LABELS["count_speakers"], SPEAKER_COUNTS_RULE),       # and S135's
                "list_talk_steps": (talk_steps.LABEL, STEPS_RULE),
                "list_talk_ways": (talk_ways.LABEL, WAYS_RULE),
                "list_movements": (movements.LABEL, MOVEMENTS_RULE),
                "list_turnings": (turnings.LABEL, TURNINGS_RULE),
                "list_plays": (plays.LABEL, PLAYS_RULE)}
MOVES_COLUMNS = {movements.STEP: movements.COLUMNS, turnings.STEP: turnings.COLUMNS, plays.STEP: plays.COLUMNS}
TYPE_WORDS = {"int": "whole numbers", "number": "numbers", "bool": "flags (true or false)",
              "text_local": "local text"}
TEXT_WORDS = {"character_names": "the character names", "place_names": "the place names",
              "weapon_names": "the weapon names", "protector_names": "the armour names",
              "area_names": "the names of the graces' areas", "goods_names": "the names of goods",
              "accessory_names": "the talisman names", "gem_names": "the names of the ashes of war"}

# What a question names its number with: a name number for check_names, a flag or an item's number for check_items.
_ASKED = {"id": "a name number", "flag": "a flag's number", "item": "an item's number"}

_PARAM_LIST = ", ".join(fields.PARAMS)
_OP_LIST = ", ".join(OPS)
_KEY_LIST = ", ".join(TOP_KEYS)
_LABEL_LIST = ", ".join(guard.LABELS)
_CONTROL_RX = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_MAX_REFUSALS = 60

# S95 (DP34): the About block on a job's card. `about` is plain text, shown as text and never as markup, and never
# logged: 1 to MAX_ABOUT characters, with no control character but the newline.
MAX_ABOUT = 600
ABOUT_RULE = "must be 1 to %d characters, with no control characters but the newline" % MAX_ABOUT
_ABOUT_CONTROL_RX = re.compile(r"[\x00-\x09\x0b-\x1f\x7f-\x9f]")
# The codes a title or an about cites, shown as plain chips: a document's section (WHY§93, DESIGN§5, ER05§8, SN04§5.2),
# a decision, a settled row or a research document (DP28, S81, G27, O48, P15, D35, R12, T3, ER05, SN04, SP3, PV2) and a
# request (en-0036); DP28-DP30 gives both. Names such as BND4, DX12, F11 or S7.8.c are not codes and are left out.
REF_RX = re.compile(r"(?<![\w§.])(?:[A-Z]{2,8}(?:\d{2})?§\d{1,3}(?:\.\d{1,3})*|(?:DP|ER|SN|SP|PV|[DGOPRST])\d{1,4}"
                    r"|en-\d{4})(?![\w§]|\.\d)")
MAX_REFS = 24
# unpack_game_file's files, as the About line counts them: a map's own files are named after its id (m12_07_00_00, the
# name up to its fourth part split at _); of those, models end .mapbnd.dcx and the placement file .msb.dcx.
MODEL_END = ".mapbnd.dcx"
PLACEMENT_END = ".msb.dcx"
MAPS_LISTED = 6                  # more maps than this: the first five and "N more maps"
FILES_LISTED = 3                 # files of no map named; more: the first two and "N more files"


@dataclass(frozen=True)
class Refusal:
    where: str           # "ops[3].fields[1]", "id", "(file)"
    text: str            # "`teamName` is not a field DataPiler reads (ids and numbers only)"
    op: int | None

    def line(self) -> str:
        return "%s: %s" % (self.where, self.text)


class JobRefused(ValueError):
    """Every refusal found. `id` is the job's id when it is usable (of the pattern, not reserved, not taken), `title`
    its title when it keeps the rule; both for the card, never for a log line."""

    def __init__(self, refusals: list[Refusal], *, id: str | None = None, title: str | None = None,
                 format_ok: bool = False, sha256: str = ""):
        super().__init__("%d refusals" % len(refusals))
        self.refusals = refusals
        self.id = id
        self.title = title
        self.format_ok = format_ok
        self.sha256 = sha256


@dataclass(frozen=True)
class Lineage:
    """Where a table's rows come from (DP8). kind: "raw", "narrowed" or "aggregate". source: the index of the
    fetch_rows or read_placements it descends from. id_col: that source's row-id column while the table still has
    it; picks: the columns `ids` may pick its rows by; per_row: one row per row of the source (not a distinct or a
    count). how: for a refusal, what left it raw, in DataPiler's words. refs: the source's columns that hold other
    tables' ids (`fields.REFERENCES`, `PLACEMENT_REFERENCES`), which a count of a raw table may not group by."""
    kind: str
    source: int | None
    source_op: str | None
    id_col: str | None
    picks: tuple[str, ...]
    per_row: bool
    joined: bool
    how: str
    refs: tuple[str, ...] = ()


@dataclass(frozen=True)
class Job:
    id: str
    title: str
    sha256: str
    ops: tuple[dict, ...]
    needs: str | None
    uses_link: bool               # any fetch_rows, load_maps or read_placements
    maps: int | None              # how many maps load_maps names by id; None for "all"
    share_name: str | None
    map_families: tuple[str, ...] = ()   # the families load_maps names (`m10_*`), counted only at run time (S45)
    lineage: Mapping[str, Lineage] = field(default_factory=dict, compare=False)   # every table's (DP8)
    about: str | None = None             # S95 (DP34): the job's own words for its card, never logged


# ------------------------------------------------------------------------------------------------ helpers

def _q(v: object) -> str | None:
    return v if isinstance(v, str) and QUOTE_RX.fullmatch(v) else None


def _named(v: object, quoted: str, plain: str) -> str:
    """"`value` <quoted>" when the value may be quoted, else <plain>, which names no value."""
    q = _q(v)
    return "`%s` %s" % (q, quoted) if q is not None else plain


def _is_int(v: object, lo: int = -INT_LIMIT + 1, hi: int = INT_LIMIT - 1) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi


def _is_number(v: object) -> bool:
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return abs(v) < INT_LIMIT
    return isinstance(v, float) and math.isfinite(v) and abs(v) < INT_LIMIT


def _plural(k: int, one: str, many: str) -> str:
    return "%s %s" % ("{:,}".format(k), one if k == 1 else many)


def _and(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _or(items: list[str]) -> str:
    return " or ".join([", ".join(items[:-1]), items[-1]] if len(items) > 1 else items)


def version_tuple(v: str) -> tuple[int, ...]:
    t = tuple(int(x) for x in v.split("."))
    return t + (0,) * (3 - len(t))


class _Obj(dict):
    """A JSON object that remembers keys given twice (the later value wins in json; here it is refused)."""

    dups: list


def _pairs(pairs: list) -> _Obj:
    o = _Obj()
    o.dups = []
    for k, v in pairs:
        if k in o:
            o.dups.append(k)
        o[k] = v
    return o


def _no_constant(name: str) -> object:
    raise ValueError("not JSON")


def parse(raw: bytes) -> object:
    """JSON with no NaN or infinity literals; objects as _Obj. Raises ValueError, RecursionError."""
    text = raw.decode("utf-8-sig")
    return json.loads(text, object_pairs_hook=_pairs, parse_constant=_no_constant)


def _depth(o: object) -> int:
    stack, deepest = [(o, 1)], 0
    while stack:
        x, d = stack.pop()
        deepest = max(deepest, d)
        if deepest > MAX_DEPTH:
            return deepest
        if isinstance(x, dict):
            stack.extend((v, d + 1) for v in x.values())
        elif isinstance(x, list):
            stack.extend((v, d + 1) for v in x)
    return deepest


def _plain(o: object) -> object:
    """A plain copy: dicts and lists, no _Obj."""
    if isinstance(o, dict):
        return {k: _plain(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_plain(v) for v in o]
    return o


def _dups(o: object) -> list:
    return list(getattr(o, "dups", None) or [])


# ------------------------------------------------------------------------------------------------ the check

class _Checker:
    def __init__(self, *, known_ids: Collection[str], share_names: Mapping[str, str], builtin: bool):
        self.known_ids = known_ids
        self.share_names = share_names
        self.builtin = builtin
        self.refusals: list[Refusal] = []
        self.more = 0
        self.tables: dict[str, list[tuple[str, str]] | None] = {}
        self.lineage: dict[str, Lineage | None] = {}
        self.pick_keys: dict[int, str] = {}
        self.pick_maps: set[str] = set()             # DP40: the maps the job's filters pick characters by
        self.later: dict[str, int] = {}
        self.local_names: set[str] = set()
        self.share_at: int | None = None
        self.share_name: str | None = None
        self.job_id: str | None = None
        self.maps: set[str] = set()
        self.families: set[str] = set()
        self.source_param: dict[int, str] = {}      # ops[i] -> the param its fetch_rows reads (DP21)
        self.questions = 0                           # of every check_names and check_items so far (DP38, DP47)
        self.flags = 0                               # of every read_flags, read_asks and read_talks so far (DP44)
        self.talks = 0                               # of every list_talks so far (DP54)
        self.images = False                          # whether a count_images came already (DP55)
        self.counted: set[str] = set()               # which of the three counts did, or of the lists of steps (DP57 to DP61)
        self.characters = 0                          # of every read_switches so far (DP50), and of list_plays
        self.movements: set[int] = set()             # of list_movements and list_plays (DP66)
        self.asked: dict[tuple[str, int], list[frozenset[str]]] = {}   # what a question names -> the words of each about it
        self.checked: dict[str, set[str]] = {}       # param -> the fields an earlier check_fields names (DP24)

    def add(self, where: str, text: str, op: int | None = None) -> None:
        if len(self.refusals) >= _MAX_REFUSALS:
            self.more += 1
            return
        self.refusals.append(Refusal(where, text, op))

    def finish(self) -> list[Refusal]:
        out = list(self.refusals)
        if self.more:
            out.append(Refusal("(file)", "and %s more refusals" % "{:,}".format(self.more), None))
        return out

    # ---- tables and columns

    def new_table(self, place: str, v: object, i: int) -> str | None:
        if not isinstance(v, str) or not TABLE_RX.fullmatch(v):
            self.add(place, _named(v, "is not a table name (a-z, 0-9 and _, up to 32 characters, starting with a "
                                      "letter)", "not a table name (a-z, 0-9 and _, up to 32 characters, starting "
                                                 "with a letter)"), i)
            return None
        if v in self.tables:
            self.add(place, "`%s` is the name of an earlier table - each `as` is used once" % v, i)
            return None
        return v

    def ref(self, place: str, v: object, i: int) -> tuple[str, list[tuple[str, str]] | None] | None:
        if not isinstance(v, str) or not TABLE_RX.fullmatch(v):
            self.add(place, _named(v, "is not a table name", "not a table name"), i)
            return None
        if v not in self.tables:
            later = self.later.get(v)
            if later == i:
                self.add(place, "`%s` is this operation's own table - an operation reads only the tables made "
                                "before it" % v, i)
            elif later is not None and later > i:
                self.add(place, "`%s` is made by a later operation (ops[%d]) - an operation reads only the tables "
                                "made before it" % (v, later), i)
            else:
                self.add(place, "`%s` is not a table an earlier operation made" % v, i)
            return None
        return v, self.tables[v]

    def column(self, place: str, v: object, table: str, cols: list[tuple[str, str]] | None, i: int,
               kinds: tuple[str, ...] | None = None, need: str = "") -> str | None:
        if not isinstance(v, str) or not FIELD_RX.fullmatch(v):
            self.add(place, _named(v, "is not a column of %s" % table, "not a column of %s" % table), i)
            return None
        if cols is None:
            return v
        types = dict(cols)
        if v not in types:
            self.add(place, "`%s` is not a column of %s" % (v, table), i)
            return None
        if kinds is not None and types[v] not in kinds:
            self.add(place, "`%s` holds %s - %s" % (v, TYPE_WORDS[types[v]], need), i)
            return None
        return v

    def column_list(self, place: str, v: object, table: str, cols, i: int, lo: int, hi: int,
                    kinds: tuple[str, ...] | None = None, need: str = "", what: str = "column names"
                    ) -> list[str] | None:
        if not isinstance(v, list) or not lo <= len(v) <= hi:
            self.add(place, "must be a list of %d to %d %s" % (lo, hi, what), i)
            return None
        out: list[str] = []
        ok = True
        for j, c in enumerate(v):
            p = "%s[%d]" % (place, j)
            name = self.column(p, c, table, cols, i, kinds, need)
            if name is None:
                ok = False
            elif name in out:
                self.add(p, "`%s` is named twice" % name, i)
                ok = False
            else:
                out.append(name)
        return out if ok else None

    def table_list(self, place: str, v: object, i: int, hi: int) -> list[tuple[str, list | None]] | None:
        if not isinstance(v, list) or not 1 <= len(v) <= hi:
            self.add(place, "must be a list of 1 to %d table names" % hi, i)
            return None
        out: list[tuple[str, list | None]] = []
        ok = True
        for j, t in enumerate(v):
            p = "%s[%d]" % (place, j)
            r = self.ref(p, t, i)
            if r is None:
                ok = False
            elif any(r[0] == x[0] for x in out):
                self.add(p, "`%s` is named twice" % r[0], i)
                ok = False
            else:
                out.append(r)
        return out if ok else None

    # ---- where

    def where(self, place: str, w: object, table: str, cols, i: int) -> None:
        if not isinstance(w, dict) or not 1 <= len(w) <= MAX_WHERE:
            self.add(place, "must be an object of 1 to %d conditions" % MAX_WHERE, i)
            return
        if _dups(w):
            self.add(place, "a key is given twice", i)
        types = dict(cols) if cols is not None else None
        for col, cond in w.items():
            if not isinstance(col, str) or not FIELD_RX.fullmatch(col) or (types is not None and col not in types):
                self.add(place, _named(col, "is not a column of %s" % table,
                                       "a key that is not a column of %s" % table), i)
                continue
            typ = types[col] if types is not None else None
            cp = "%s.%s" % (place, col)
            if typ == "text_local":
                self.add(cp, "`%s` holds local text - a condition takes whole numbers, numbers or flags" % col, i)
                continue
            if isinstance(cond, dict):
                if not cond:
                    self.add(cp, "an empty condition", i)
                    continue
                if _dups(cond):
                    self.add(cp, "a key is given twice", i)
                for k, v in cond.items():
                    if k in COMPARE:
                        self.value("%s.%s" % (cp, k), col, typ, v, k, i)
                    elif k == "in":
                        if typ == "bool":
                            self.add("%s.in" % cp, "`%s` is a flag - compare it with eq or ne" % col, i)
                        elif not isinstance(v, list) or not 1 <= len(v) <= MAX_IN or \
                                not all(_is_number(x) for x in v):
                            self.add("%s.in" % cp, "must be a list of 1 to 1,000 numbers", i)
                    else:
                        self.add(cp, _named(k, "is not a comparison (eq, ne, lt, le, gt, ge, in)",
                                            "a key that is not a comparison (eq, ne, lt, le, gt, ge, in)"), i)
            else:
                self.value(cp, col, typ, cond, "eq", i)

    def value(self, place: str, col: str, typ: str | None, v: object, cmp: str, i: int) -> None:
        if typ == "bool" or (typ is None and isinstance(v, bool)):
            if cmp not in ("eq", "ne"):
                self.add(place, "`%s` is a flag - compare it with eq or ne" % col, i)
            elif not isinstance(v, bool):
                self.add(place, "`%s` is a flag - compare it with true or false" % col, i)
            return
        if not _is_number(v):
            self.add(place, "`%s` holds numbers - compare it with a number" % col, i)

    # ---- maps

    def map_list(self, place: str, v: object, i: int, *, all_ok: bool) -> list[str] | None | bool:
        """The maps named; True for "all"; None when refused."""
        if v == "all":
            if all_ok:
                return True
            self.add(place, "\"all\" cannot be loaded in 0.1: none of the allowed calls lists every map - name the "
                            "maps by id", i)
            return None
        if not isinstance(v, list) or not 1 <= len(v) <= MAX_MAPS:
            self.add(place, "must be a list of 1 to 2,000 map ids or families (m10_*)%s"
                     % (", or \"all\"" if all_ok else ""), i)
            return None
        out: list[str] = []
        for j, m in enumerate(v):
            p = "%s[%d]" % (place, j)
            if not isinstance(m, str) or not (MAP_RX.fullmatch(m) or MAP_FAMILY_RX.fullmatch(m)):
                self.add(p, _named(m, "is not a map id of the form m00_00_00_00, nor a family of the form m00_*",
                                   "not a map id of the form m00_00_00_00, nor a family of the form m00_*"), i)
                return None
            if m in out:
                self.add(p, "`%s` is named twice" % m, i)
                return None
            out.append(m)
        return out

    # ---- one operation

    def op(self, i: int, o: object) -> None:
        place = "ops[%d]" % i
        if not isinstance(o, dict):
            self.add(place, "an operation is an object with an `op`", i)
            return
        if _dups(o):
            self.add(place, "a key is given twice", i)
        if "op" not in o:
            self.add(place, "has no `op`", i)
            return
        name = o["op"]
        if not isinstance(name, str) or name not in OPS and not (self.builtin and name in BUILTIN_OPS):
            self.add(place + ".op", _named(name, "is not an operation DataPiler has (%s)" % _OP_LIST,
                                           "not an operation DataPiler has (%s)" % _OP_LIST), i)
            return
        args = ARGS[name]
        for k in o:
            if k != "op" and k not in args:
                self.add(place, _named(k, "is not an argument of %s" % name,
                                       "a key that is not an argument of %s" % name), i)
        missing = [a for a, req in args.items() if req and a not in o]
        for a in missing:
            self.add("%s.%s" % (place, a), "missing - %s needs it" % name, i)
        _CHECKS[name](self, place, i, o)

    def op_fetch_rows(self, place: str, i: int, o: dict) -> None:
        as_ = self.new_table(place + ".as", o.get("as"), i) if "as" in o else None
        param = o.get("param")
        known = param if isinstance(param, str) and param in fields.PARAMS else None
        if "param" in o and known is None:
            self.add(place + ".param", _named(param, "is not a param DataPiler reads (%s)" % _PARAM_LIST,
                                              "not a param DataPiler reads (%s)" % _PARAM_LIST), i)
        cols: list[tuple[str, str]] | None = None
        fl = o.get("fields")
        if "fields" in o:
            if not isinstance(fl, list) or not 1 <= len(fl) <= MAX_FIELDS:
                self.add(place + ".fields", "must be a list of 1 to %d field names" % MAX_FIELDS, i)
            else:
                ok = True
                seen: list[str] = []
                for j, f in enumerate(fl):
                    p = "%s.fields[%d]" % (place, j)
                    if not isinstance(f, str) or not FIELD_RX.fullmatch(f) or \
                            (known is not None and f not in fields.PARAMS[known]
                             and f not in self.checked.get(known, ())):
                        self.add(p, _named(f, "is not a field DataPiler reads (ids and numbers only)",
                                           "not a field DataPiler reads (ids and numbers only)"), i)
                        ok = False
                    elif f in seen:
                        self.add(p, "`%s` is named twice" % f, i)
                        ok = False
                    else:
                        seen.append(f)
                if ok and known is not None:
                    # DP24 (S72): a field an earlier check_fields names takes its type at run time; "number" here.
                    cols = [("id", "int")] + [(f, fields.PARAMS[known].get(f, "number")) for f in seen if f != "id"]
        if "ids" in o:
            self.ids(place + ".ids", o["ids"], i)
        if known is not None:
            self.source_param[i] = known
        unlisted = tuple(f for f in (fl if isinstance(fl, list) else [])
                         if isinstance(f, str) and known is not None and f not in fields.PARAMS[known])
        if as_ is not None:
            self.tables[as_] = cols
            # A field not yet listed might hold ids: a count by it stays raw (DP8), as by a listed reference.
            self.lineage[as_] = _source_lineage("fetch_rows", i, fields.REFERENCES.get(known or "", ()) + unlisted)

    def op_check_fields(self, place: str, i: int, o: dict) -> None:
        # S67: which of the fields named the server's answer has, and their types; never a value. Any field name may
        # be named here, as this is how a field is verified before fields.PARAMS lists it (build plan §10, P4).
        as_ = self.new_table(place + ".as", o.get("as"), i) if "as" in o else None
        param = o.get("param")
        if "param" in o and not (isinstance(param, str) and param in fields.PARAMS):
            self.add(place + ".param", _named(param, "is not a param DataPiler reads (%s)" % _PARAM_LIST,
                                              "not a param DataPiler reads (%s)" % _PARAM_LIST), i)
        fl = o.get("fields")
        if "fields" in o:
            if not isinstance(fl, list) or not 1 <= len(fl) <= MAX_FIELDS:
                self.add(place + ".fields", "must be a list of 1 to %d field names" % MAX_FIELDS, i)
            else:
                seen: set[str] = set()
                for j, f in enumerate(fl):
                    p = "%s.fields[%d]" % (place, j)
                    if not isinstance(f, str) or not FIELD_RX.fullmatch(f):
                        self.add(p, "must be a field name (a letter, then letters, digits or _)", i)
                    elif f in seen:
                        self.add(p, "`%s` is named twice" % f, i)
                    else:
                        seen.add(f)
                if isinstance(param, str) and param in fields.PARAMS:
                    self.checked.setdefault(param, set()).update(seen)
        if as_ is not None:
            self.tables[as_] = list(CHECK_COLUMNS)
            # Holds no row of the game's tables, no id and no value: what a field is, never what it holds.
            self.lineage[as_] = Lineage("aggregate", None, "check_fields", None, (), False, False, "")

    def ids(self, place: str, v: object, i: int) -> None:
        if isinstance(v, list):
            if not 1 <= len(v) <= MAX_IDS:
                self.add(place, "must be a list of 1 to 65,535 row ids, or {\"from\": first, \"to\": last}", i)
                return
            for j, x in enumerate(v):
                if not _is_int(x, *INT32):
                    self.add("%s[%d]" % (place, j), "not a row id (a whole number)", i)
                    return
            return
        if isinstance(v, dict):
            if _dups(v):
                self.add(place, "a key is given twice", i)
            if set(v) != {"from", "to"}:
                self.add(place, "a range is {\"from\": first, \"to\": last}, with no other key", i)
                return
            ok = True
            for k in ("from", "to"):
                if not _is_int(v[k], *INT32):
                    self.add("%s.%s" % (place, k), "not a row id (a whole number)", i)
                    ok = False
            if ok and v["from"] > v["to"]:
                self.add(place, "`from` is above `to`", i)
            return
        self.add(place, "must be a list of 1 to 65,535 row ids, or {\"from\": first, \"to\": last}", i)

    def op_load_maps(self, place: str, i: int, o: dict) -> None:
        if "timeout" in o and not (_is_int(o["timeout"], 5, 900)):
            self.add(place + ".timeout", "must be a whole number of seconds from 5 to 900", i)
        if "maps" in o:
            maps = self.map_list(place + ".maps", o["maps"], i, all_ok=LOAD_ALL_MAPS)
            if isinstance(maps, list):
                self.maps.update(m for m in maps if MAP_RX.fullmatch(m))
                self.families.update(m for m in maps if MAP_FAMILY_RX.fullmatch(m))

    def op_read_placements(self, place: str, i: int, o: dict) -> None:
        as_ = self.new_table(place + ".as", o.get("as"), i) if "as" in o else None
        if "maps" in o:
            self.map_list(place + ".maps", o["maps"], i, all_ok=True)
        if as_ is not None:
            self.tables[as_] = list(PLACEMENT_COLUMNS)
            self.lineage[as_] = _source_lineage("read_placements", i, PLACEMENT_REFERENCES)

    def op_index_places(self, place: str, i: int, o: dict) -> None:
        # S102 (DP39): the same characters without Smithbox, so the same rule for a share file (DP8).
        as_ = self.new_table(place + ".as", o.get("as"), i) if "as" in o else None
        if "maps" in o:
            self.map_list(place + ".maps", o["maps"], i, all_ok=True)
        if as_ is not None:
            self.tables[as_] = list(INDEX_COLUMNS)
            self.lineage[as_] = _source_lineage("index_places", i, PLACEMENT_REFERENCES)

    def op_read_fights(self, place: str, i: int, o: dict) -> None:
        # S118 (DP43): numbers from the event scripts, for a share file that says what it is for.
        as_ = self.new_table(place + ".as", o.get("as"), i) if "as" in o else None
        if as_ is not None:
            self.tables[as_] = list(fights.COLUMNS)
            self.lineage[as_] = Lineage("raw", i, "read_fights", None, (), True, False,
                                        "comes straight from read_fights (ops[%d])" % i, ("entityId", "number"))

    def op_read_flags(self, place: str, i: int, o: dict) -> None:
        # S119 (DP44): the places that set the flags named here, for a share file that says what it is for.
        as_ = self.new_table(place + ".as", o.get("as"), i) if "as" in o else None
        if "flags" in o:
            self.flag_list(place + ".flags", o["flags"], i)
        if as_ is not None:
            self.tables[as_] = list(flags.COLUMNS)
            self.lineage[as_] = Lineage("raw", i, "read_flags", None, (), True, False,
                                        "comes straight from read_flags (ops[%d])" % i, ("flag", "event"))

    def op_read_switches(self, place: str, i: int, o: dict) -> None:
        # S123 (DP50): what the scripts ask before they switch a named character, for a share file that says what it is for.
        as_ = self.new_table(place + ".as", o.get("as"), i) if "as" in o else None
        if "characters" in o:
            self.character_list(place + ".characters", o["characters"], i)
        if as_ is not None:
            self.tables[as_] = list(switches.COLUMNS)
            self.lineage[as_] = Lineage("raw", i, "read_switches", None, (), True, False,
                                        "comes straight from read_switches (ops[%d])" % i, switches.REFERENCES)

    def op_read_talks(self, place: str, i: int, o: dict) -> None:
        # S125 (DP52): the steps of talk scripts that set or clear a flag named here, for a share file that says what it is for.
        # S126 (DP53): or a flag that an earlier step found event scripts to ask, by that step's table.
        as_ = self.new_table(place + ".as", o.get("as"), i) if "as" in o else None
        if ("flags" in o) == ("from" in o):
            self.add(place, "needs `flags`, or `from` with the table of an earlier read_asks, and not both", i)
        if "flags" in o:
            self.flag_list(place + ".flags", o["flags"], i)
        if "from" in o:
            source = self.ref(place + ".from", o["from"], i)
            lin = self.lineage.get(source[0]) if source is not None else None
            if source is not None and not (lin is not None and lin.source_op == "read_asks" and
                                           source[1] == list(event_asks.COLUMNS)):
                self.add(place + ".from", "`%s` is not a table that read_asks made, whole or filtered (DP53)" % source[0], i)
        if as_ is not None:
            self.tables[as_] = list(talks.COLUMNS)
            self.lineage[as_] = Lineage("raw", i, "read_talks", None, (), True, False,
                                        "comes straight from read_talks (ops[%d])" % i, talks.REFERENCES)

    def op_read_asks(self, place: str, i: int, o: dict) -> None:
        # S126 (DP53): what the scripts ask before they set a flag named here, for a share file that says what it is for.
        as_ = self.new_table(place + ".as", o.get("as"), i) if "as" in o else None
        if "flags" in o:
            self.flag_list(place + ".flags", o["flags"], i)
        if "clears" in o and not isinstance(o["clears"], bool):
            self.add(place + ".clears", "must be true or false", i)
        if as_ is not None:
            self.tables[as_] = list(event_asks.COLUMNS)
            self.lineage[as_] = Lineage("raw", i, "read_asks", None, (), True, False,
                                        "comes straight from read_asks (ops[%d])" % i, event_asks.REFERENCES)

    def op_list_talks(self, place: str, i: int, o: dict) -> None:
        # S127 (DP54): the flags of the talk scripts named here, for a share file that says what it is for.
        as_ = self.new_table(place + ".as", o.get("as"), i) if "as" in o else None
        if "talks" in o:
            self.talk_list(place + ".talks", o["talks"], i)
        if as_ is not None:
            self.tables[as_] = list(talk_lists.COLUMNS)
            self.lineage[as_] = Lineage("raw", i, "list_talks", None, (), True, False,
                                        "comes straight from list_talks (ops[%d])" % i, talk_lists.REFERENCES)

    def op_count_images(self, place: str, i: int, o: dict) -> None:
        # S128 (DP55): counts of the images' forms, in two tables, for a share file that says what it is for.
        if self.images:
            self.add(place, "a job counts the images once (DP55)", i)
        self.images = True
        for key, columns in (("forms", images.FORMS), ("packs", images.PACKS)):
            made = self.new_table("%s.%s" % (place, key), o.get(key), i) if key in o else None
            if made is not None:
                self.tables[made] = list(columns)
                self.lineage[made] = Lineage("raw", i, "count_images", None, (), True, False,
                                             "comes straight from count_images (ops[%d])" % i, ())

    def op_game_counts(self, place: str, i: int, o: dict) -> None:
        # S131 (DP57 to DP59): one of the reader's counts, or S135's (DP62), for a share file that says what it is for; and S132 (DP60) and S134
        # (DP61), the steps of a few kinds and what is asked before them, which take the same sheet and the same people.
        op = o["op"]
        if op in self.counted:
            self.add(place, "a job counts these once (DP57 to DP64)", i)
        self.counted.add(op)
        as_ = self.new_table(place + ".as", o.get("as"), i) if "as" in o else None
        if "rows" in o:
            source = self.ref(place + ".rows", o["rows"], i)
            lin = self.lineage.get(source[0]) if source is not None else None
            needs = counts.STEPS[op][3] if op in counts.STEPS else counts.STEPS["count_talks"][3]
            # the table as it was read: with some rows left out the counts would say something else, and the list of steps would
            # tell a line's number
            if source is not None and not (lin is not None and lin.source_op == "fetch_rows" and lin.how.startswith("comes straight")
                                           and self.source_param.get(lin.source) == counts.SHEET and source[1] is not None and
                                           all(c in dict(source[1]) for c in needs)):
                self.add(place + ".rows", "`%s` is not the table of a fetch_rows of %s with the columns %s"
                         % (source[0], counts.SHEET, ", ".join(needs)), i)
        if "people" in o:
            self.people_list(place + ".people", o["people"], i)
        for kinds in ("steps", "behind"):
            if kinds in o:
                self.step_kinds(place + "." + kinds, o[kinds], i)
        if op == talk_ways.STEP:
            self.way_questions(place, o, i)
        if as_ is not None:
            self.tables[as_] = list(counts.COLUMNS if op in counts.STEPS else talk_ways.COLUMNS if op == talk_ways.STEP
                                    else talk_steps.COLUMNS)
            self.lineage[as_] = Lineage("raw", i, op, None, (), True, False, "comes straight from %s (ops[%d])" % (op, i), ())

    def op_movements(self, place: str, i: int, o: dict) -> None:
        # S146 (DP66): which of the job's movements a few bodies have, or where the event scripts have one of the job's characters
        # play a movement; S147 (DP67): which movements turn a body on the spot. For a share file that says what it is for.
        op = o["op"]
        if op in self.counted:
            self.add(place, "a job does this once (DP66)", i)
        self.counted.add(op)
        as_ = self.new_table(place + ".as", o.get("as"), i) if "as" in o else None
        if "bodies" in o:
            v = o["bodies"]
            if not (isinstance(v, list) and 1 <= len(v) <= movements.BODIES_MOST and
                    all(_is_int(n, 0, movements.BODY_MOST) for n in v) and len(set(v)) == len(v)):
                self.add(place + ".bodies", "must be a list of 1 to %d kinds of body, each a number up to %s and named once (DP66)"
                         % (movements.BODIES_MOST, "{:,}".format(movements.BODY_MOST)), i)
        if "characters" in o:
            self.character_list(place + ".characters", o["characters"], i)
        if "movements" in o:
            v = o["movements"]
            if not isinstance(v, list) or not v:
                self.add(place + ".movements", "must be a list of the movements' numbers", i)
            else:
                self.movements.update(n for n in v if type(n) is int)
                if len(v) > movements.NAMED_MOST or len(self.movements) > movements.NAMED_MOST:
                    self.add(place + ".movements", "a job names %d movements at most (DP66)" % movements.NAMED_MOST, i)
                else:
                    self.numbers(place + ".movements", v, i, movements.NUMBER_MOST,
                                 "not a movement's number (a whole number from 1 to %s)" % "{:,}".format(movements.NUMBER_MOST))
        if op == turnings.STEP and isinstance(o.get("bodies"), list) and isinstance(o.get("movements", []), list) and \
                len(o["bodies"]) * (1 + len(o.get("movements", []))) > turnings.ROWS_MOST:
            self.add(place, "a job tells %d rows at most, and these bodies and movements alone could fill more (DP67)" % turnings.ROWS_MOST, i)
        if as_ is not None:
            self.tables[as_] = list(MOVES_COLUMNS[op])
            self.lineage[as_] = Lineage("raw", i, op, None, (), True, False, "comes straight from %s (ops[%d])" % (op, i), ())

    def way_questions(self, place: str, o: dict, i: int) -> None:
        """What list_talk_ways looks for (DP61): steps in its people's scripts, or the steps after a few kinds of question."""
        if "steps" not in o and "questions" not in o:
            self.add(place, "must name `steps` or `questions`", i)
        if "steps" in o and "people" not in o:
            self.add(place + ".steps", "are listed in the scripts of the job's own `people` alone (DP61), and it names none", i)
        if "behind" in o and "questions" not in o:
            self.add(place + ".behind", "goes with `questions` alone", i)
        if "questions" not in o:
            return
        v = o["questions"]
        if not (isinstance(v, list) and 1 <= len(v) <= talk_ways.QUESTIONS_MOST and
                all(type(x) is int and 0 <= x <= talk_ways.QUESTION_MOST for x in v) and len(set(v)) == len(v)):
            self.add(place + ".questions", "must be a list of 1 to %d kinds of question, each a number up to %s and named once"
                     % (talk_ways.QUESTIONS_MOST, "{:,}".format(talk_ways.QUESTION_MOST)), i)
        elif talk_ways.FLAG in v:
            self.add(place + ".questions", "the question for a flag can't be named (DP61)", i)

    def step_kinds(self, place: str, v: object, i: int) -> None:
        """The kinds of step that the job names, each by its bank and its number there (DP60)."""
        if not isinstance(v, list) or not 1 <= len(v) <= talk_steps.KINDS_MOST:
            self.add(place, "must be a list of 1 to %d kinds of step" % talk_steps.KINDS_MOST, i)
            return
        seen: set[tuple[int, int]] = set()
        for j, one in enumerate(v):
            where = "%s[%d]" % (place, j)
            if not (isinstance(one, list) and len(one) == 2 and all(type(x) is int for x in one) and one[0] in talk_steps.BANKS and
                    0 <= one[1] <= talk_steps.KIND_MOST):
                self.add(where, "must be a kind of step as [bank, number], the bank %s and the number up to %s"
                         % (" or ".join(str(b) for b in talk_steps.BANKS), "{:,}".format(talk_steps.KIND_MOST)), i)
            elif one[1] in talk_steps.REFUSED:
                self.add(where, "a step that speaks a line, offers an answer or sets a flag is never listed (DP60)", i)
            elif tuple(one) in seen:
                self.add(where, "is named twice", i)
            else:
                seen.add((one[0], one[1]))

    def people_list(self, place: str, v: object, i: int) -> None:
        """The talks of each of the people that EldenNet has: a list of lists, told by their places alone."""
        if not isinstance(v, list) or not 1 <= len(v) <= counts.PEOPLE_MOST or not all(isinstance(x, list) and x for x in v):
            self.add(place, "must be a list of 1 to %d people, each a list of their talks' numbers" % counts.PEOPLE_MOST, i)
        elif sum(len(x) for x in v) > counts.TALKS_MOST:
            self.add(place, "a job names %s talks at most here" % "{:,}".format(counts.TALKS_MOST), i)
        else:
            for j, theirs in enumerate(v):
                self.numbers("%s[%d]" % (place, j), theirs, i, talks.TALK_MOST,
                             "not a talk's number (a whole number from 1 to 999,999,999)")

    def talk_list(self, place: str, v: object, i: int) -> None:
        if not isinstance(v, list) or not v:
            self.add(place, "must be a list of the talks' numbers", i)
            return
        self.talks += len(v)
        if self.talks > MAX_TALKS:
            self.add(place, "a job names %d talks at most (DP54)" % MAX_TALKS, i)
            return
        self.numbers(place, v, i, talks.TALK_MOST, "not a talk's number (a whole number from 1 to 999,999,999)")

    def character_list(self, place: str, v: object, i: int) -> None:
        if not isinstance(v, list) or not v:
            self.add(place, "must be a list of rows in the table of characters", i)
            return
        self.characters += len(v)
        if self.characters > MAX_CHARACTERS:
            self.add(place, "a job names %d characters at most (DP50)" % MAX_CHARACTERS, i)
            return
        self.numbers(place, v, i, INT32[1], "not a character's row (a whole number from 1 to 2,147,483,647)")

    def flag_list(self, place: str, v: object, i: int) -> None:
        if not isinstance(v, list) or not v:
            self.add(place, "must be a list of the flags' numbers", i)
            return
        self.flags += len(v)
        if self.flags > MAX_FLAGS:
            self.add(place, "a job asks about %d flags at most (DP44)" % MAX_FLAGS, i)
            return
        self.numbers(place, v, i, 2 ** 32 - 1, "not a flag's number (a whole number from 1 to 4,294,967,295)")

    def numbers(self, place: str, v: list, i: int, most: int, wrong: str) -> None:
        """Whole numbers from 1 to `most`, each once."""
        seen: set[int] = set()
        for j, n in enumerate(v):
            if not _is_int(n, 1, most):
                self.add("%s[%d]" % (place, j), wrong, i)
            elif n in seen:
                self.add("%s[%d]" % (place, j), "%d is in the list already" % n, i)
            else:
                seen.add(n)

    def op_read_map_tiles(self, place: str, i: int, o: dict) -> None:
        # S73 (DP25): the map tiles exported from Smithbox, anywhere in DataPiler's folder: numbers from their names
        # and their sizes from their headers. No game table's rows and no image: what files are, never what they hold.
        as_ = self.new_table(place + ".as", o.get("as"), i) if "as" in o else None
        if as_ is not None:
            self.tables[as_] = list(textures.COLUMNS)
            self.lineage[as_] = Lineage("aggregate", None, "read_map_tiles", None, (), False, False, "")

    def op_check_map_tiles(self, place: str, i: int, o: dict) -> None:
        # S78: what the exported tiles of one sheet's level are and how each matches the next level: numbers only,
        # measured on the PC; no image leaves it.
        as_ = self.new_table(place + ".as", o.get("as"), i) if "as" in o else None
        self.sheet_level(place, o, i)
        if as_ is not None:
            self.tables[as_] = list(textures.TILE_CHECK_COLUMNS)
            self.lineage[as_] = Lineage("aggregate", None, "check_map_tiles", None, (), False, False, "")

    def op_check_game_tiles(self, place: str, i: int, o: dict) -> None:
        # S107 (DP39): a level's tiles as the game's own files have them: whether each was read, how it meets its
        # neighbours, how it compares with an export; numbers only.
        as_ = self.new_table(place + ".as", o.get("as"), i) if "as" in o else None
        self.sheet_level(place, o, i)
        if as_ is not None:
            self.tables[as_] = list(maptiles.COLUMNS)
            self.lineage[as_] = Lineage("aggregate", None, "check_game_tiles", None, (), False, False, "")

    def op_read_text(self, place: str, i: int, o: dict) -> None:
        # S101 (DP39): how many texts each table of the game's has, and how they compare with the import before them.
        as_ = self.new_table(place + ".as", o.get("as"), i) if "as" in o else None
        if as_ is not None:
            self.tables[as_] = list(devkit_text.COLUMNS)
            self.lineage[as_] = Lineage("aggregate", None, "read_text", None, (), False, False, "")

    def op_unpack_game_file(self, place: str, i: int, o: dict) -> None:
        # S81 (DP28): a game file Smithbox unpacked into DataPiler's folder, named by its file name alone and opened
        # on the PC; its inner files go to the job's workspace folder, never shared. Its table: numbers only.
        f = o.get("file")
        if "file" in o and (not isinstance(f, str) or not gamefiles.FILE_RX.fullmatch(f) or f.endswith(".")
                            or paths.reserved(f.split(".")[0])):
            self.add(place + ".file", _named(f, "is not a game file's name (letters, digits, _, - and ., up to 128 "
                                                "characters) - never a path",
                                             "not a game file's name (letters, digits, _, - and ., up to 128 "
                                             "characters) - never a path"), i)
        elif "file" in o and gamefiles.KEY_RX.fullmatch(f):
            self.add(place + ".file", "names a key or the regulation, which DataPiler never opens (DP28)", i)
        as_ = self.new_table(place + ".as", o.get("as"), i) if "as" in o else None
        if as_ is not None:
            self.tables[as_] = list(gamefiles.UNPACK_COLUMNS)
            self.lineage[as_] = Lineage("aggregate", None, "unpack_game_file", None, (), False, False, "")

    def sheet_level(self, place: str, o: dict, i: int) -> None:
        for key, lo, hi in (("sheet", 0, 99), ("level", 0, 9)):
            v = o.get(key)
            if key in o and (isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi):
                self.add("%s.%s" % (place, key), "must be a whole number from %d to %d" % (lo, hi), i)

    def op_join_names(self, place: str, i: int, o: dict) -> None:
        as_ = self.new_table(place + ".as", o.get("as"), i) if "as" in o else None
        r = self.ref(place + ".rows", o["rows"], i) if "rows" in o else None
        cols = r[1] if r is not None else None
        ok = r is not None and cols is not None
        if r is not None and cols is not None and any(c in ("named", "layer", "name") for c, _ in cols):
            self.add(place + ".rows", "`%s` has a `named` or `name` column already - a table is joined once" % r[0],
                     i)
            ok = False
        if "key" in o:
            table = r[0] if r is not None else "its table"
            if self.column(place + ".key", o["key"], table, cols, i, ("int",),
                           "the key is a column of whole numbers") is None:
                ok = False
        t = o.get("text")
        if "text" in o and t not in TEXTS:
            self.add(place + ".text", _named(t, "is not a text set DataPiler has (%s)" % ", ".join(TEXTS),
                                             "not a text set DataPiler has (%s)" % ", ".join(TEXTS)), i)
        if as_ is not None:
            self.tables[as_] = (list(cols) + list(JOIN_COLUMNS)) if ok and cols else None
            self.lineage[as_] = _after_join(self.lineage.get(r[0]), i) if ok and cols and r is not None else None

    def op_unused_names(self, place: str, i: int, o: dict) -> None:
        """The entries of a text set that no row of a table names in its key column (S47): a pick for a purpose,
        the names the game sets elsewhere (boss bars among them), so the table is narrowed from the start, measured by
        check 6 against the set's entries."""
        as_ = self.new_table(place + ".as", o.get("as"), i) if "as" in o else None
        r = self.ref(place + ".rows", o["rows"], i) if "rows" in o else None
        cols = r[1] if r is not None else None
        ok = r is not None and cols is not None
        if "key" in o:
            table = r[0] if r is not None else "its table"
            if self.column(place + ".key", o["key"], table, cols, i, ("int",),
                           "the key is a column of whole numbers") is None:
                ok = False
        t = o.get("text")
        if "text" in o and t not in TEXTS:
            self.add(place + ".text", _named(t, "is not a text set DataPiler has (%s)" % ", ".join(TEXTS),
                                             "not a text set DataPiler has (%s)" % ", ".join(TEXTS)), i)
            ok = False
        if as_ is not None:
            self.tables[as_] = list(UNUSED_COLUMNS) if ok else None
            self.lineage[as_] = Lineage("narrowed", i, "unused_names", "nameId", ("nameId",), True, False, "", ()) \
                if ok else None

    def op_check_names(self, place: str, i: int, o: dict) -> None:
        """Whether the names with given numbers hold given words, the job's own (DP38): the numbers are picked one by
        one in the job, so the table is narrowed from the start, and measured by check 6 against the set's entries."""
        as_ = self.new_table(place + ".as", o.get("as"), i) if "as" in o else None
        r = self.ref(place + ".rows", o["rows"], i) if "rows" in o else None
        cols = r[1] if r is not None else None
        ok = r is not None and cols is not None
        if "key" in o:
            table = r[0] if r is not None else "its table"
            if self.column(place + ".key", o["key"], table, cols, i, ("int",),
                           "the key is a column of whole numbers") is None:
                ok = False
        t = o.get("text")
        if "text" in o and t not in TEXTS:
            self.add(place + ".text", _named(t, "is not a text set DataPiler has (%s)" % ", ".join(TEXTS),
                                             "not a text set DataPiler has (%s)" % ", ".join(TEXTS)), i)
            ok = False
        if "questions" in o:
            self.question_list(place + ".questions", o["questions"], i)
        if as_ is not None:
            self.tables[as_] = list(NAME_CHECK_COLUMNS) if ok else None
            self.lineage[as_] = Lineage("narrowed", i, "check_names", "nameId", ("nameId",), True, False, "", ()) \
                if ok else None

    def op_check_items(self, place: str, i: int, o: dict) -> None:
        """S121 (DP47): the lots' places that the questions' flags or item numbers pick, one by one, so the table is narrowed
        from the start; check 6 measures it against all of the lots."""
        as_ = self.new_table(place + ".as", o.get("as"), i) if "as" in o else None
        r = self.ref(place + ".rows", o["rows"], i) if "rows" in o else None
        if "questions" in o:
            self.question_list(place + ".questions", o["questions"], i, ("flag", "item"), o["rows"] if r is not None else "")
        if r is not None and r[1] is not None:
            lin, names = self.lineage.get(r[0]), [c for c, _ in r[1]]
            lots = lin is not None and lin.source_op == "fetch_rows" and lin.per_row and \
                self.source_param.get(lin.source) in fields.LOT_PARAMS
            if not lots or "id" not in names or not items.slots(names):
                self.add(place + ".rows", "check_items reads the rows of %s as fetch_rows made them, with the item and the "
                                          "kind of one place at least (`lotItemId01` and `lotItemCategory01`)"
                         % " or ".join(fields.LOT_PARAMS), i)
            elif not items.has_flags(names) and isinstance(o.get("questions"), list) and \
                    any(isinstance(q, dict) and "flag" in q for q in o["questions"]):
                self.add(place + ".rows", "a question asks about a flag, and these rows have none (`%s`)"
                         % items.ROW_FLAG, i)
        if as_ is not None:
            self.tables[as_] = list(items.COLUMNS)
            self.lineage[as_] = Lineage("narrowed", i, "check_items", None, (), True, False, "")

    def question_list(self, place: str, v: object, i: int, by: tuple[str, ...] = ("id",),
                      among: str | None = None) -> None:
        """DP38's bounds, and DP47's. `by`: the keys a question may name its number with, one of them in each. `among`: the
        table that a question of words alone searches (DP49); None: each question needs a number. A refusal names the place
        and never quotes a word."""
        form = " or ".join("{\"%s\": %s, \"words\": [its words]}" % (k, _ASKED[k]) for k in by)
        if among is not None:
            form += " or {\"words\": [its words]}"
        if not isinstance(v, list) or not v:
            self.add(place, "must be a list of questions, each %s" % form, i)
            return
        self.questions += len(v)
        if self.questions > MAX_QUESTIONS:
            self.add(place, "a job asks about names %d times at most" % MAX_QUESTIONS, i)
            return
        for j, q in enumerate(v):
            at = "%s[%d]" % (place, j)
            key = next((k for k in by if isinstance(q, dict) and set(q) == {k, "words"}), None)
            alone = key is None and among is not None and isinstance(q, dict) and set(q) == {"words"}
            if key is None and not alone or _dups(q):
                self.add(at, "a question is %s, with no other key" % form, i)
                continue
            low = 0 if key == "id" else 1
            if not alone and not _is_int(q[key], low, INT32[1]):
                self.add("%s.%s" % (at, key), "not %s (a whole number, %d or above)" % (_ASKED[key], low), i)
                continue
            words = q["words"]
            if not isinstance(words, list) or not 1 <= len(words) <= MAX_WORDS:
                self.add(at + ".words", "must be a list of 1 to %d words" % MAX_WORDS, i)
                continue
            lo, hi = WORD_LETTERS
            bad = next((k for k, w in enumerate(words) if not isinstance(w, str) or not lo <= len(w) <= hi
                        or [len(x) >= lo for x in textdb.words_of(w)] != [True] or not w.isalpha()), None)
            if bad is not None:
                self.add("%s.words[%d]" % (at, bad), "must be one word of %d to %d letters, with nothing but letters"
                         % (lo, hi), i)
                continue
            folded = frozenset(x for w in words for x in textdb.words_of(w))
            if len(folded) != len(words):
                self.add(at + ".words", "a word is given twice", i)
                continue
            before = self.asked.setdefault(("words", among) if alone else (key, q[key]), [])
            if folded in before:
                self.add(at, "the same question is asked twice", i)
            elif not alone and len(before) >= MAX_ASKS:
                self.add("%s.%s" % (at, key), "a job asks about one number %d times at most" % MAX_ASKS, i)
            else:
                before.append(folded)

    def op_filter(self, place: str, i: int, o: dict) -> None:
        as_ = self.new_table(place + ".as", o.get("as"), i) if "as" in o else None
        r = self.ref(place + ".rows", o["rows"], i) if "rows" in o else None
        if not any(k in o for k in ("where", "ids", "slots", *PICKS)):
            self.add(place, "a filter needs `where`, `ids`, `slots`, `speakers`, `maps` or more than one", i)
        if "where" in o:
            self.where(place + ".where", o["where"], r[0] if r else "its table", r[1] if r else None, i)
        parent = self.lineage.get(r[0]) if r is not None else None
        picked = False
        if "key" in o and "ids" not in o:
            self.add(place + ".key", "`key` names the column `ids` picks by - give `ids` too", i)
        if "ids" in o:
            picked = self.pick(place, o, r, parent, i)
        if "slots" in o:
            if o["slots"] != "boss":
                self.add(place + ".slots", "the only slots a filter knows are \"boss\"", i)
            elif parent is None or parent.source_op not in PLACES or r is None or r[1] is None or \
                    "entityId" not in [c for c, _ in r[1]]:
                self.add(place + ".slots", "boss slots pick placements by their entity id: filter a table of "
                                           "read_placements or index_places that keeps `entityId`", i)
            else:
                picked = True
        if self.pick_placed(place, o, r, parent, i):
            picked = True
        if as_ is not None:
            self.tables[as_] = list(r[1]) if r is not None and r[1] is not None else None
            if parent is not None and r is not None and r[1] is not None:
                named = isinstance(o.get("where"), dict) and parent.joined and _named_true(o["where"].get("named"))
                self.lineage[as_] = _after_filter(parent, i, picked=picked, named=named)
            else:
                self.lineage[as_] = None

    def pick_placed(self, place: str, o: dict, r, parent: Lineage | None, i: int) -> bool:
        """filter's `speakers` and `maps` (DP40): placed characters picked because they can talk, or by up to
        MAX_PICK_MAPS maps the job names one by one. True when the filter has one of them and all of them are usable."""
        given = [k for k in PICKS if k in o]
        ok = bool(given)
        if "speakers" in o and o["speakers"] is not True:
            self.add(place + ".speakers", "must be true, or left out", i)
            ok = False
        if "maps" in o:
            v = o["maps"]
            if not isinstance(v, list) or not 1 <= len(v) <= MAX_PICK_MAPS or len(set(map(str, v))) != len(v) or \
                    not all(isinstance(m, str) and MAP_RX.fullmatch(m) for m in v):
                self.add(place + ".maps", "must be a list of 1 to %d different map ids of the form m00_00_00_00, with no "
                                          "family" % MAX_PICK_MAPS, i)
                ok = False
            elif len(self.pick_maps | set(v)) > MAX_PICK_MAPS:
                self.add(place + ".maps", "a job picks characters by %d maps at most, all its filters together"
                         % MAX_PICK_MAPS, i)
                ok = False
            else:
                self.pick_maps |= set(v)
        for k in given:
            if parent is None or parent.source_op not in PLACES or r is None or r[1] is None or \
                    PICKS[k] not in dict(r[1]):
                self.add("%s.%s" % (place, k), "`%s` picks placed characters: filter a table of read_placements or "
                                               "index_places that keeps `%s`" % (k, PICKS[k]), i)
                ok = False
        return ok

    def pick(self, place: str, o: dict, r, parent: Lineage | None, i: int) -> bool:
        """filter's `ids` and `key`: an explicit list of 1 to 1,000 row ids, matched against the table's row-id
        column, or `key`, one of the columns its source lets rows be picked by. True when the pick is usable."""
        v = o["ids"]
        ok = True
        if not isinstance(v, list) or not 1 <= len(v) <= MAX_PICK:
            self.add(place + ".ids", "must be a list of 1 to 1,000 row ids (whole numbers)", i)
            ok = False
        else:
            for j, x in enumerate(v):
                if not _is_int(x, *INT32):
                    self.add("%s.ids[%d]" % (place, j), "not a row id (a whole number)", i)
                    ok = False
                    break
        if r is None or r[1] is None or parent is None:
            return False
        table, cols = r
        picks = [c for c in parent.picks if c in dict(cols)]
        if not picks:
            self.add(place + ".ids", "`%s` has no row-id column to pick by (`id` from fetch_rows, `entityId` or "
                                     "`npcParamId` from read_placements and index_places) - a count or a distinct "
                                     "keeps none" % table, i)
            return False
        key = o.get("key", picks[0])
        if "key" in o and (not isinstance(key, str) or key not in picks):
            self.add(place + ".key", _named(key, "is not a column ids can pick %s's rows by (%s)" % (table, ", ".join(
                picks)), "not a column ids can pick %s's rows by (%s)" % (table, ", ".join(picks))), i)
            return False
        self.pick_keys[i] = key
        return ok

    def _by(self, place: str, o: dict, r, i: int, lo: int) -> list[str] | None:
        if "by" not in o:
            return [] if lo == 0 else None
        table, cols = (r[0], r[1]) if r is not None else ("its table", None)
        return self.column_list(place + ".by", o["by"], table, cols, i, lo, MAX_BY, ("int", "bool"),
                                "`by` takes columns of whole numbers or flags")

    def op_count(self, place: str, i: int, o: dict) -> None:
        as_ = self.new_table(place + ".as", o.get("as"), i) if "as" in o else None
        r = self.ref(place + ".rows", o["rows"], i) if "rows" in o else None
        by = self._by(place, o, r, i, 0)
        if by is not None and "count" in by:
            self.add("%s.by[%d]" % (place, by.index("count")), "`count` is the column count makes - it cannot "
                                                               "be a `by` column too", i)
            by = None
        if "where" in o:
            self.where(place + ".where", o["where"], r[0] if r else "its table", r[1] if r else None, i)
        cols = None
        if r is not None and r[1] is not None and by is not None:
            types = dict(r[1])
            cols = [(b, types[b]) for b in by] + [("count", "int")]
        if as_ is not None:
            self.tables[as_] = cols
            parent = self.lineage.get(r[0]) if r is not None else None
            self.lineage[as_] = _after_count(parent, i, by) if cols is not None and parent is not None else None

    def op_distinct(self, place: str, i: int, o: dict) -> None:
        as_ = self.new_table(place + ".as", o.get("as"), i) if "as" in o else None
        r = self.ref(place + ".rows", o["rows"], i) if "rows" in o else None
        by = self._by(place, o, r, i, 1)
        cols = None
        if r is not None and r[1] is not None and by is not None:
            types = dict(r[1])
            cols = [(b, types[b]) for b in by]
        if as_ is not None:
            self.tables[as_] = cols
            parent = self.lineage.get(r[0]) if r is not None else None
            self.lineage[as_] = _after_distinct(parent, i, by) if cols is not None and parent is not None else None

    def file_name(self, place: str, v: object, i: int) -> str | None:
        if not isinstance(v, str) or not NAME_RX.fullmatch(v):
            self.add(place, _named(v, "is not a file name (a-z, 0-9, _ and -, up to 64 characters) - never a path",
                                   "not a file name (a-z, 0-9, _ and -, up to 64 characters) - never a path"), i)
            return None
        if paths.reserved(v):
            self.add(place, "`%s` %s - choose another name" % (v, paths.RESERVED_TEXT), i)
            return None
        return v

    def columns_map(self, place: str, v: object, tables: list[tuple[str, list | None]] | None, i: int, *,
                    every: bool, share: bool) -> None:
        if not isinstance(v, dict):
            self.add(place, "must be an object: {table: [column, ...]}", i)
            return
        if _dups(v):
            self.add(place, "a key is given twice", i)
        if tables is None:
            return
        named = dict(tables)
        for t in v:
            if t not in named:
                self.add(place, _named(t, "is not one of this operation's tables",
                                       "a key that is not one of this operation's tables"), i)
        if every:
            for t, _ in tables:
                if t not in v:
                    self.add(place, "`%s` has no list of columns - write_share names the columns of every table" % t,
                             i)
        for t, cols in tables:
            if t not in v:
                continue
            p = "%s.%s" % (place, t)
            chosen = self.column_list(p, v[t], t, cols, i, 1, MAX_COLUMNS)
            if share and chosen is not None and cols is not None:
                types = dict(cols)
                for j, c in enumerate(chosen):
                    if types.get(c) == "text_local":
                        self.add("%s[%d]" % (p, j), "`%s` holds local text (the names) and never goes into a share "
                                                    "file" % c, i)

    def op_write_local(self, place: str, i: int, o: dict) -> None:
        name = self.file_name(place + ".name", o["name"], i) if "name" in o else None
        if name is not None:
            if name in self.local_names:
                self.add(place + ".name", "`%s` is written twice by this job" % name, i)
            self.local_names.add(name)
        tables = self.table_list(place + ".tables", o["tables"], i, MAX_LOCAL_TABLES) if "tables" in o else None
        if "columns" in o:
            self.columns_map(place + ".columns", o["columns"], tables, i, every=False, share=False)

    def image_name(self, place: str, i: int, o: dict) -> None:
        name = self.file_name(place + ".name", o["name"], i) if "name" in o else None
        if name is not None:
            if name in self.local_names:
                self.add(place + ".name", "`%s` is written twice by this job" % name, i)
            self.local_names.add(name)

    def op_draw_heights(self, place: str, i: int, o: dict) -> None:
        # S111 (DP39): the ground of one of the open world's sheets, as an image in the workspace on the PC; never shared
        self.image_name(place, i, o)
        if "sheet" in o and (isinstance(o["sheet"], bool) or o["sheet"] not in heights.SHEETS):
            self.add(place + ".sheet", "must be 0 (the base map), 1 (the underground's) or 10 (the expansion's)", i)
        # S112: maps outside the open world, put on the sheet where the game's own conversion rows have them
        under = o.get("sheet") == heights.UNDER and not isinstance(o.get("sheet"), bool)
        if ("rows" in o) != ("maps" in o) or (under and "maps" not in o):
            self.add(place + ".maps", "goes with rows, a table of WorldMapLegacyConvParam's rows, and sheet 1 needs both: "
                                      "it has no ground but its maps'", i)
        maps = o.get("maps")
        if "maps" in o and (not isinstance(maps, list) or not 0 < len(maps) <= heights.MAPS_MAX or
                            not all(isinstance(m, str) and MAP_RX.fullmatch(m) and int(m[1:3]) < 60 for m in maps) or
                            len(set(maps)) != len(maps)):
            self.add(place + ".maps", "must be 1 to %d different map ids of the form m00_00_00_00 whose area is below 60"
                     % heights.MAPS_MAX, i)
        r = self.ref(place + ".rows", o["rows"], i) if "rows" in o else None
        if r is not None and r[1] is not None:
            has = {c for c, t in r[1] if t in ("int", "number")}
            if not has.issuperset(conversion.FIELDS):
                self.add(place + ".rows", "needs these columns, as WorldMapLegacyConvParam has them: "
                         + ", ".join(conversion.FIELDS), i)

    def op_draw_floor(self, place: str, i: int, o: dict) -> None:
        # S111 (DP39): the floor of one map under the ground, likewise
        self.image_name(place, i, o)
        m = o.get("map")
        if "map" in o and (not isinstance(m, str) or not MAP_RX.fullmatch(m) or int(m[1:3]) >= 60):
            self.add(place + ".map", "must be one map id of the form m00_00_00_00 whose area is below 60: the open "
                                     "world's ground is draw_heights's", i)

    def op_make_map_overview(self, place: str, i: int, o: dict) -> None:
        # S75: one image of a sheet's level of the exported map tiles, in the workspace on the PC; never shared
        self.image_name(place, i, o)
        self.sheet_level(place, o, i)
        if "rows_from" in o and o["rows_from"] not in textures.ROWS_FROM:
            self.add(place + ".rows_from", "must be bottom or top", i)
        if "variant" in o and o["variant"] not in textures.VARIANTS:
            self.add(place + ".variant", "must be revealed, base or code", i)
        code = o.get("code")
        if "code" in o and (isinstance(code, bool) or not isinstance(code, int) or not 0 <= code <= 0xFFFFFFFF):
            self.add(place + ".code", "must be a whole number from 0 to 4294967295", i)
        if (o.get("variant") == "code") != ("code" in o):
            self.add(place + ".code", "is given with variant code, and only then", i)
        for key in ("check", "labels", "masks"):
            if key in o and not isinstance(o[key], bool):
                self.add("%s.%s" % (place, key), "must be true or false", i)
        mm = o.get("min_match")
        if "min_match" in o and (isinstance(mm, bool) or not isinstance(mm, int) or not 0 <= mm <= 1000):
            self.add(place + ".min_match", "must be a whole number from 0 to 1000", i)
        sh = o.get("shrink")
        if "shrink" in o and (isinstance(sh, bool) or sh not in textures.SHRINKS):
            self.add(place + ".shrink", "must be 1, 2, 4 or 8", i)
        if "from" in o:
            if o["from"] not in OVERVIEW_FROM:
                self.add(place + ".from", "must be game or export", i)
            elif o["from"] == "game":
                for key in ("check", "min_match", "masks"):
                    if key in o:                 # they choose among exported variants; the game's files leave no choice
                        self.add("%s.%s" % (place, key), "is for exported tiles, not for the game's own files", i)
        if "area" in o:                          # S110: the map alone, or all that the tiles hold
            if o["area"] not in maptiles.AREAS:
                self.add(place + ".area", "must be map or whole", i)
            elif o.get("from") != "game":
                self.add(place + ".area", "is for the game's own files: exported tiles are laid out as they are", i)

    def op_write_share(self, place: str, i: int, o: dict) -> None:
        if self.share_at is not None:
            self.add(place, "a job writes one share file at most - ops[%d] writes one already" % self.share_at, i)
        else:
            self.share_at = i
        name = self.file_name(place + ".name", o["name"], i) if "name" in o else None
        if name is not None:
            owner = self.share_names.get(name)
            if owner is not None and owner != self.job_id:
                self.add(place + ".name", "`%s` is the share file of the job `%s` already" % (name, owner)
                         if ID_RX.fullmatch(str(owner)) or BUILTIN_ID_RX.fullmatch(str(owner))
                         else "`%s` is the share file of another job already" % name, i)
            elif self.share_at == i:
                self.share_name = name
        tables = self.table_list(place + ".tables", o["tables"], i, MAX_SHARE_TABLES) if "tables" in o else None
        research = research_params(o.get("notes"))
        for j, (t, _) in enumerate(tables or []):
            lin = self.lineage.get(t)
            if lin is not None and lin.source_op in SCRIPT_RULES:         # DP43 and DP44 bound these by the label alone
                label, rule = SCRIPT_RULES[lin.source_op]
                if lin.kind != "aggregate" and not (isinstance(o.get("notes"), list) and label in o["notes"]):
                    self.add("%s.tables[%d]" % (place, j), "`%s` - %s" % (t, rule), i)
                continue
            if lin is not None and lin.source_op == "fetch_rows" and lin.kind != "aggregate" and \
                    self.source_param.get(lin.source) in fields.LOT_PARAMS:
                self.add("%s.tables[%d]" % (place, j), "`%s` - %s" % (t, ITEMS_RULE), i)
                continue
            if lin is not None and lin.kind == "raw":
                if research_rows(lin, self.source_param, research):
                    continue                    # DP21, DP37: its label's table's rows, for research, never committed
                self.add("%s.tables[%d]" % (place, j), "`%s` %s - %s" % (t, lin.how, DP8_RULE), i)
        if "columns" in o:
            self.columns_map(place + ".columns", o["columns"], tables, i, every=True, share=True)
        if "notes" in o:
            notes = o["notes"]
            if not isinstance(notes, list) or len(notes) > len(guard.LABELS):
                self.add(place + ".notes", "must be a list of DataPiler's labels (%s)" % _LABEL_LIST, i)
            else:
                seen: set[str] = set()
                for j, x in enumerate(notes):
                    p = "%s.notes[%d]" % (place, j)
                    if not isinstance(x, str) or x not in guard.LABELS:
                        self.add(p, _named(x, "is not a label DataPiler has (%s)" % _LABEL_LIST,
                                           "not a label DataPiler has (%s)" % _LABEL_LIST), i)
                    elif x in seen:
                        self.add(p, "`%s` is named twice" % x, i)
                    else:
                        seen.add(x)

    def op_probe_exe(self, place: str, i: int, o: dict) -> None:
        # S98 (DP36): the derivation's offline round R0. EldenNet's devkit tool reads the game's executable with the
        # game closed; its report, checked by its own lint and by the guard, is the job's one share file. Nothing in
        # the job names the tool, the game or a path: the folders come from Settings.
        if self.share_at is not None:
            self.add(place, "a job writes one share file at most - ops[%d] writes one already" % self.share_at, i)
        else:
            self.share_at = i
        name = self.file_name(place + ".name", o["name"], i) if "name" in o else None
        if name is not None:
            owner = self.share_names.get(name)
            if owner is not None and owner != self.job_id:
                self.add(place + ".name", "`%s` is the share file of the job `%s` already" % (name, owner)
                         if ID_RX.fullmatch(str(owner)) or BUILTIN_ID_RX.fullmatch(str(owner))
                         else "`%s` is the share file of another job already" % name, i)
            elif self.share_at == i:
                self.share_name = name
        if self.builtin:
            self.add(place, "probe_exe runs in a job of the owner's, never in Extract", i)


# ------------------------------------------------------------------------------------------------ lineage (DP8)

def _source_lineage(op: str, i: int, refs: tuple[str, ...]) -> Lineage:
    return Lineage("raw", i, op, ID_COLUMN[op], PICK_COLUMNS[op], True, False,
                   "comes straight from %s (ops[%d])" % (op, i), tuple(refs))


def research_params(notes: object) -> frozenset[str]:
    """The params whose rows a write_share's notes let through whole (DP21, DP37; S99): each research label's own
    (RESEARCH_LABELS), none for any other note."""
    if not isinstance(notes, list):
        return frozenset()
    return frozenset(p for x in notes if isinstance(x, str) for p in RESEARCH_LABELS.get(x, ()))


def research_rows(lin: Lineage, source_param: Mapping[int, str], params: Collection[str]) -> bool:
    """DP21 and DP37 (S69, S99): rows of one of params, as fetch_rows read them, or a filter of them that keeps one row
    per row read. Such a table may go into a share file whose research label covers its param (research_params)."""
    return (lin.source_op == "fetch_rows" and lin.per_row and lin.source is not None
            and source_param.get(lin.source) in params)


def _from(parent: Lineage) -> str:
    return "rows straight from %s (ops[%d])" % (parent.source_op, parent.source)


def _named_true(cond: object) -> bool:
    """A condition on `named` that keeps the named rows only: true, {"eq": true} or {"ne": false}."""
    if cond is True:
        return True
    if isinstance(cond, dict):
        return cond.get("eq") is True or cond.get("ne") is False
    return False


def _after_join(parent: Lineage | None, i: int) -> Lineage | None:
    if parent is None:
        return None
    how = parent.how if parent.kind != "raw" else (
        "is join_names (ops[%d]) of %s: it keeps every row, named or not" % (i, _from(parent)))
    return replace(parent, joined=True, how=how)


def _after_filter(parent: Lineage, i: int, *, picked: bool, named: bool) -> Lineage:
    if parent.kind == "raw" and (picked or named):
        return replace(parent, kind="narrowed", how="")
    if parent.kind == "raw":
        return replace(parent, how="is a filter (ops[%d]) of %s, never narrowed" % (i, _from(parent)))
    return parent


def _after_distinct(parent: Lineage, i: int, by: list[str]) -> Lineage:
    keep = replace(parent, id_col=parent.id_col if parent.id_col in by else None,
                   picks=tuple(c for c in parent.picks if c in by), per_row=False)
    if parent.kind == "raw":
        return replace(keep, how="is a distinct (ops[%d]) of %s" % (i, _from(parent)))
    return keep


def _after_count(parent: Lineage, i: int, by: list[str]) -> Lineage:
    keep = replace(parent, id_col=parent.id_col if parent.id_col in by else None,
                   picks=tuple(c for c in parent.picks if c in by), per_row=False)
    if parent.kind == "raw" and parent.id_col in by:
        # One group per row id: every row's id, not a summary.
        return replace(keep, how="is a count (ops[%d]) by `%s`, the row id of %s: one row per row id"
                       % (i, parent.id_col, _from(parent)))
    held = [b for b in by if b in parent.refs]
    if parent.kind == "raw" and held:
        # One group per id the column holds: that column of the game's table, with counts (P15).
        return replace(keep, how="is a count (ops[%d]) by `%s`, a column of ids, of %s: one row per id it holds"
                       % (i, held[0], _from(parent)))
    if parent.kind == "raw":
        return replace(keep, kind="aggregate", how="")
    return keep


# The closed set: each operation's own check (a fixed table, never a name looked up from the job).
_CHECKS = {
    "fetch_rows": _Checker.op_fetch_rows,
    "check_fields": _Checker.op_check_fields,
    "load_maps": _Checker.op_load_maps,
    "read_placements": _Checker.op_read_placements,
    "read_map_tiles": _Checker.op_read_map_tiles,
    "check_map_tiles": _Checker.op_check_map_tiles,
    "check_game_tiles": _Checker.op_check_game_tiles,
    "unpack_game_file": _Checker.op_unpack_game_file,
    "join_names": _Checker.op_join_names,
    "unused_names": _Checker.op_unused_names,
    "check_names": _Checker.op_check_names,
    "check_items": _Checker.op_check_items,
    "filter": _Checker.op_filter,
    "count": _Checker.op_count,
    "distinct": _Checker.op_distinct,
    "write_local": _Checker.op_write_local,
    "write_share": _Checker.op_write_share,
    "make_map_overview": _Checker.op_make_map_overview,
    "draw_heights": _Checker.op_draw_heights,
    "draw_floor": _Checker.op_draw_floor,
    "probe_exe": _Checker.op_probe_exe,
    "read_text": _Checker.op_read_text,
    "index_places": _Checker.op_index_places,
    "read_fights": _Checker.op_read_fights,
    "read_flags": _Checker.op_read_flags,
    "read_switches": _Checker.op_read_switches,
    "read_talks": _Checker.op_read_talks,
    "read_asks": _Checker.op_read_asks,
    "list_talks": _Checker.op_list_talks,
    "count_images": _Checker.op_count_images,
    "count_talks": _Checker.op_game_counts,
    "count_voices": _Checker.op_game_counts,
    "count_models": _Checker.op_game_counts,
    "count_colours": _Checker.op_game_counts,
    "count_speakers": _Checker.op_game_counts,
    "list_talk_steps": _Checker.op_game_counts,
    "list_talk_ways": _Checker.op_game_counts,
    "list_movements": _Checker.op_movements,
    "list_turnings": _Checker.op_movements,
    "list_plays": _Checker.op_movements,
}


def _check_id(c: _Checker, v: object, builtin: bool) -> str | None:
    """The id when it is usable; None after a refusal."""
    if builtin:
        if not isinstance(v, str) or not BUILTIN_ID_RX.fullmatch(v):
            c.add("id", "not an id of Extract's own: extract-<row id>")
            return None
    else:
        if not isinstance(v, str) or not ID_RX.fullmatch(v):
            c.add("id", _named(v, "is not an id: a-z, 0-9 and -, 3 to 64 characters, starting with a letter or a "
                                  "digit", "not an id: a-z, 0-9 and -, 3 to 64 characters, starting with a letter "
                                           "or a digit"))
            return None
        if v.startswith("extract-") or v == "extract":
            c.add("id", "`%s`: ids starting `extract` are kept for Extract's own jobs" % v)
            return None
        if v.startswith("refused-"):
            c.add("id", "`%s`: ids starting `refused-` are kept for refused files" % v)
            return None
        if paths.reserved(v):                   # it names jobs/<id>/ and logs/jobs/<id>.log
            c.add("id", "`%s` %s - choose another id" % (v, paths.RESERVED_TEXT))
            return None
    if v in c.known_ids:
        c.add("id", "`%s` is the id of another job here - give this one its own id" % v)
        return None
    return v


def _title_ok(v: object) -> bool:
    return isinstance(v, str) and 1 <= len(v) <= 120 and not _CONTROL_RX.search(v)


def _about_ok(v: object) -> bool:
    return isinstance(v, str) and 1 <= len(v) <= MAX_ABOUT and not _ABOUT_CONTROL_RX.search(v)


def check(raw: bytes, *, known_ids: Collection[str], share_names: Mapping[str, str],
          builtin: bool = False) -> Job:
    """The checks of design §6 at once: a JSON object of at most MAX_BYTES, nesting at most MAX_DEPTH, the
    format, every key known, every op from OPS with its arguments of their types and ranges, names only (never a
    path), the id unique. builtin=True allows the "extract-" prefix (catalogue rows only). Raises JobRefused with
    every refusal found, each naming the field and the rule. A refusal quotes the job's own value only when it
    matches [A-Za-z0-9_.:-]{1,64}; otherwise it names the place alone."""
    c = _Checker(known_ids=known_ids, share_names=share_names, builtin=builtin)
    sha = fileio.sha256_bytes(raw) if isinstance(raw, (bytes, bytearray)) else ""

    def refuse(**kw) -> JobRefused:
        return JobRefused(c.finish(), sha256=sha, **kw)

    if not isinstance(raw, (bytes, bytearray)) or not raw:
        c.add("(file)", "the file is empty")
        raise refuse()
    if len(raw) > MAX_BYTES:
        c.add("(file)", "the file is over 256 KB")
        raise refuse()
    try:
        doc = parse(bytes(raw))
    except UnicodeDecodeError:
        c.add("(file)", "the file is not UTF-8 text")
        raise refuse() from None
    except RecursionError:
        c.add("(file)", "the file nests deeper than %d levels" % MAX_DEPTH)
        raise refuse() from None
    except ValueError:
        c.add("(file)", "the file is not JSON")
        raise refuse() from None
    if not isinstance(doc, dict):
        c.add("(file)", "the file is not a JSON object")
        raise refuse()
    if _depth(doc) > MAX_DEPTH:
        c.add("(file)", "the file nests deeper than %d levels" % MAX_DEPTH)
        raise refuse()

    title = doc.get("title") if _title_ok(doc.get("title")) else None
    about = doc.get("about") if _about_ok(doc.get("about")) else None
    if _dups(doc):
        c.add("(top level)", "a key is given twice")
    for k in doc:
        if k not in TOP_KEYS:
            c.add("(top level)", _named(k, "is not a key of a job (%s)" % _KEY_LIST,
                                        "a key that is not a key of a job (%s)" % _KEY_LIST))
    if "format" not in doc:
        c.add("format", "missing - a job says \"format\": \"datapiler-job/1\"")
    elif doc["format"] != FORMAT:
        c.add("format", _named(doc["format"], "is not a format DataPiler reads (it reads datapiler-job/1)",
                               "not a format DataPiler reads (it reads datapiler-job/1)"))
    format_ok = doc.get("format") == FORMAT

    job_id = None
    if "id" not in doc:
        c.add("id", "missing - a job has an id: a-z, 0-9 and -, 3 to 64 characters")
    else:
        job_id = _check_id(c, doc["id"], builtin)
    c.job_id = job_id

    if "title" not in doc:
        c.add("title", "missing - a job has a title of 1 to 120 characters")
    elif title is None:
        c.add("title", "must be 1 to 120 characters, with no control characters")
    if "about" in doc and about is None:        # S95: optional, and never quoted
        c.add("about", ABOUT_RULE)

    needs = doc.get("needs")
    if "needs" in doc:
        if not isinstance(needs, str) or not NEEDS_RX.fullmatch(needs):
            c.add("needs", "must be a version such as 0.1 or 0.1.0")
            needs = None
        elif version_tuple(needs) > version_tuple(VERSION):
            c.add("needs", "this job needs DataPiler %s or newer; this is %s" % (needs, VERSION))

    if not format_ok:
        raise refuse(id=job_id, title=title, format_ok=False)

    ops = doc.get("ops")
    if "ops" not in doc:
        c.add("ops", "missing - a job has a list of 1 to 64 operations")
        ops = None
    elif not isinstance(ops, list) or not 1 <= len(ops) <= MAX_OPS:
        c.add("ops", "must be a list of 1 to 64 operations")
        ops = None
    if ops is not None:
        for i, o in enumerate(ops):
            if isinstance(o, dict) and isinstance(o.get("as"), str) and o.get("as") not in c.later:
                c.later[o["as"]] = i
        for i, o in enumerate(ops):
            c.op(i, o)

    if c.refusals:
        raise refuse(id=job_id, title=title, format_ok=True)

    assert job_id is not None and title is not None and ops is not None
    plain_ops = tuple(_plain(o) for o in ops)
    for i, key in c.pick_keys.items():         # filter's `ids` without `key`: the row-id column it picks by
        plain_ops[i].setdefault("key", key)
    lineage = {t: lin for t, lin in c.lineage.items() if lin is not None}
    return Job(id=job_id, title=title, sha256=sha, ops=plain_ops, needs=needs if "needs" in doc else None,
               uses_link=any(o["op"] in LINK_OPS for o in plain_ops), maps=len(c.maps), share_name=c.share_name,
               map_families=tuple(sorted(c.families)), lineage=lineage, about=about)


def canonical_sha256(ops: object) -> str:
    """The sha256 of the ops' canonical JSON (sorted keys, no spaces): the built-in jobs' job.sha256."""
    text = json.dumps(ops, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    return fileio.sha256_bytes(text.encode("ascii"))


# ------------------------------------------------------------------------------------------------ the preview

def _num(v: object) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    return repr(v) if isinstance(v, float) else str(v)


_SIGNS = {"lt": "<", "le": "<=", "gt": ">", "ge": ">="}

# unpack_game_file's two sentences, one in Reads and one in Writes; `details` merges them when steps differ only by
# the file (S95), keeping the words after the name.
UNPACK_READ = ("the game file `%s` that Smithbox unpacked, anywhere in DataPiler's folder, opened on the PC: DCX "
               "decompressed (KRAK with the game's own Oodle library, loaded from the game folder, never copied) and "
               "BND4 binders split - never an archive decrypted")
UNPACK_WRITE = "workspace folder `unpacked/%s`: the file's inner files (local, never shared)"
# probe_exe's sentences (S98, DP36): one in Reads, two in Writes.
PROBE_READ = ("the game's executable, eldenring.exe in the game folder, read by EldenNet's devkit tool (probe-exe "
              "--derive, with the leads file of its package) while the game is closed - never the game's memory")
PROBE_WRITE = ("share file `%s.json`: the devkit's derivation report as the tool wrote it - numbers, fixed words, the "
               "leads' labels and patterns of at most 64 bytes - once the devkit's lint and the guard pass it")
PROBE_RUN = "probe-exe-run"         # the workspace file that says which tool and leads made the report
PROBE_LOCAL = ("workspace file `%s.json`: the devkit tool's and the leads file's sha256s and the exit codes (local)"
               % PROBE_RUN)


def conditions(where: Mapping[str, object]) -> str:
    """"named is true", "teamType >= 6", "npcType in 3 values", joined with " and "."""
    parts: list[str] = []
    for col, cond in where.items():
        items = cond.items() if isinstance(cond, dict) else [("eq", cond)]
        for k, v in items:
            if k == "eq":
                parts.append("%s is %s" % (col, _num(v)))
            elif k == "ne":
                parts.append("%s is not %s" % (col, _num(v)))
            elif k == "in":
                parts.append("%s in %s" % (col, _plural(len(v) if isinstance(v, list) else 0, "value", "values")))
            else:
                parts.append("%s %s %s" % (col, _SIGNS.get(k, k), _num(v)))
    return " and ".join(parts)


def _line(o: dict) -> str:
    op = o["op"]
    if op == "fetch_rows":
        flds = ["id"] + [f for f in o["fields"] if f != "id"]
        s = "%s rows: %s" % (o["param"], ", ".join(flds))
        ids = o.get("ids")
        if isinstance(ids, dict):
            s += " - rows %d to %d" % (ids["from"], ids["to"])
        elif isinstance(ids, list):
            s += " - " + _plural(len(set(ids)), "row", "rows")
        return s
    if op == "check_fields":
        return "%s: whether its rows have %s, and their types - no values" % (
            o["param"], _plural(len(o["fields"]), "field named", "fields named"))
    if op == "load_maps":
        s = "loads %s in Smithbox - its view changes, not its data" % _maps_words(o["maps"])
        return s + (", %d s a map before skipping it" % o["timeout"] if o.get("timeout") is not None else "")
    if op == "read_placements":
        of = "the loaded maps" if o["maps"] == "all" else _maps_words(o["maps"])
        return "placed characters of %s: entity, row, dialogue and model ids" % of
    if op == "index_places":
        return ("placed characters of %s, from your game's own files through EldenNet's devkit: entity, row, dialogue and "
                "model ids, and where each stands") % ("every map" if o["maps"] == "all" else _maps_words(o["maps"]))
    if op == "read_fights":
        return ("the great fights, from your game's own event scripts through EldenNet's devkit: whose name stands on each "
                "health bar, and the flags set when the foe falls - numbers only")
    if op == "read_flags":
        return ("where your game's own event scripts set %s that the job names, or take one back, through EldenNet's devkit: "
                "the map, the event's number and which of the two - numbers only" % _plural(len(o["flags"]), "flag", "flags"))
    if op == "read_switches":
        return ("which flags your game's own event scripts ask before they switch %s that the job names on or off, through "
                "EldenNet's devkit: the map, the body, the event, which of the two, and up to eight flags - numbers only"
                % _plural(len(o["characters"]), "character", "characters"))
    if op == "read_talks":
        return ("where your game's own talk scripts set or clear %s, and which of the job's flags and up to eight other "
                "flags they ask on the way there, through EldenNet's devkit - numbers only, nothing that is said, and no talk's own number"
                % (_plural(len(o["flags"]), "flag", "flags") + " that the job names" if "flags" in o else
                   "the flags that the event scripts ask, as `%s` has them" % o["from"]))
    if op == "read_asks":
        return ("which flags your game's own event scripts ask before they set %s that the job names%s, through EldenNet's devkit: "
                "the map, the event's number, and of the flags asked the job's own and up to eight others - numbers only"
                % (_plural(len(o["flags"]), "flag", "flags"), ", or take one back" if o.get("clears") else ""))
    if op == "list_talks":
        return ("which flags %s of your game's own set, clear and ask, through EldenNet's devkit - numbers only, %d rows at most, "
                "nothing that is said, and no talk's own number"
                % (_plural(len(o["talks"]), "talk script", "talk scripts"), talk_lists.ROWS_MOST))
    if op == "count_images":
        return ("in which formats and sizes your game's own icons and characters' textures are stored, through EldenNet's devkit: of "
                "%d packs of each at most, how many images have which - counts only, no picture, and no item's or character's number"
                % images.PACKS_MOST)
    if op == "count_talks":
        return ("what your game's own talk scripts are made of, through EldenNet's devkit: how many steps and questions of each kind, "
                "how far a script can be followed, and whose rows of the talk sheet are whose - counts only, no text and no line's "
                "number")
    if op == "count_voices":
        return ("how your game's own voice recordings are packed, how long they are and how many can be read, through EldenNet's "
                "devkit, and how many of them are silent%s - counts only: nothing is decoded or played, and no sound is written"
                % (", and whether each of %s has enough of them" % _plural(len(o["people"]), "person", "people") if "people" in o else ""))
    if op == "count_speakers":
        return ("whether the numbers of your game's own spoken texts lead to its voice recordings%s, and how long finding them takes, "
                "through EldenNet's devkit - counts only: no text and no line's number, and nothing is decoded or played"
                % (", and whether the lines of each of %s begin as their talks do" % _plural(len(o["people"]), "person", "people")
                   if "people" in o else ""))
    if op == "count_models":
        return ("how large your game's own character models are, through EldenNet's devkit: of %d characters at most, spread evenly "
                "- counts only, no model, no picture and no character's number" % counts.MODELS_MOST)
    if op == "count_colours":
        return ("whether the pieces of your game's own character models lead to a picture with their colours, and in which formats and "
                "sizes those pictures are, through EldenNet's devkit: of %d characters at most, spread evenly - counts only, no "
                "model, nothing of a picture, no name and no character's number" % counts.MODELS_MOST)
    if op == "list_talk_steps":
        whose = ", whose it is of the %s that the job names or that it is another's" % _plural(
            len(o["people"]), "person", "people") if "people" in o else ""
        return ("where your game's own talk scripts take a step of %s that the job names, through EldenNet's devkit%s: the numbers the "
                "step is given and which kinds of question come before it, %d rows at most - no text and no line's number; a step that "
                "speaks a line or offers an answer is refused"
                % (_plural(len(o["steps"]), "kind", "kinds"), whose, talk_steps.ROWS_MOST))
    if op == "list_talk_ways":
        what = []
        if "steps" in o:
            what.append("before a step of %s in the scripts of the %s that the job names"
                        % (_plural(len(o["steps"]), "kind", "kinds"), _plural(len(o["people"]), "person", "people")))
        if "questions" in o:
            what.append("where they ask one of %s that the job names, in whoever's script, and which step follows"
                        % _plural(len(o["questions"]), "kind of question", "kinds of question"))
        return ("what your game's own talk scripts ask, through EldenNet's devkit: %s - whether an answer is to be the same, above or "
                "below, and the number, up to %d flags, and whether a line is spoken in between, %d rows at most; no text and no "
                "line's number" % ("; and ".join(what), talk_ways.FLAGS_MOST, talk_ways.ROWS_MOST))
    if op == movements.STEP:
        return ("which of the %s that the job names your game's characters with %s of body have, and how long they last, through "
                "EldenNet's devkit - numbers only, and nothing of any other movement"
                % (_plural(len(o["movements"]), "movement", "movements"), _plural(len(o["bodies"]), "kind", "kinds")))
    if op == turnings.STEP:
        return ("which movements turn your game's characters with %s of body on the spot, through EldenNet's devkit: how far, how far away "
                "they end and how long they last%s - numbers only, %d rows at most, and nothing of how the limbs move"
                % (_plural(len(o["bodies"]), "kind", "kinds"),
                   ", and the same of %s that the job names" % _plural(len(o["movements"]), "movement", "movements")
                   if o.get("movements") else "", turnings.ROWS_MOST))
    if op == plays.STEP:
        return ("where your game's own event scripts have %s that the job names play a movement or turn to somebody, through EldenNet's "
                "devkit: the map, the event, the body, the movement and whom it turns to - numbers only, %d rows at most"
                % (_plural(len(o["characters"]), "character", "characters"), plays.ROWS_MOST))
    if op == "read_map_tiles":
        return ("the map tiles exported from Smithbox, anywhere in DataPiler's folder: sheet, level, column, row, code "
                "and size - no image is opened beyond its size")
    if op == "check_map_tiles":
        return ("the exported map tiles of sheet %d, level %d, measured on the PC: for each, its folder's number, how much "
                "differs from its base and how well it matches the sheet's reference level - numbers only" % (o["sheet"], o["level"]))
    if op == "check_game_tiles":
        return ("the map pictures of sheet %d, level %d, from your game's own files through EldenNet's devkit, measured on "
                "the PC: whether each was read, how it meets its neighbours, and how it compares with an export where "
                "there is one - numbers only" % (o["sheet"], o["level"]))
    if op == "unpack_game_file":
        return UNPACK_READ % o["file"]
    if op == "probe_exe":
        return PROBE_READ
    if op == "read_text":
        return ("the game's text files, through EldenNet's devkit, into the text database: how many texts each table has "
                "and how many are as the import before them - the texts stay on this PC")
    if op == "unused_names":
        return "the entries of %s that no row of %s names by %s - local" % (TEXT_WORDS[o["text"]], o["rows"], o["key"])
    if op == "check_names":
        return ("whether the names of %s, among %s, hold the words the job gives: yes, no or no text for each, and how "
                "many rows of %s carry it - the names stay on this PC"
                % (_plural(len({q["id"] for q in o["questions"]}), "number", "numbers"), TEXT_WORDS[o["text"]],
                   o["rows"]))
    if op == "check_items":
        flags_, items_ = (len({q[k] for q in o["questions"] if k in q}) for k in ("flag", "item"))
        alone = sum(1 for q in o["questions"] if set(q) == {"words"})
        asks = []
        if flags_ or items_:
            asks.append("which rows of %s carry %s that the job names, with the items' numbers and kinds, and whether an "
                        "item's name holds the words the job gives: yes, no or no text" % (o["rows"], _and(
                            [_plural(n, *w) for n, w in ((flags_, ("flag", "flags")), (items_, ("item", "items"))) if n])))
        if alone:
            asks.append("which items of %s have a name that holds the words of %s: their rows, flags, numbers and kinds, and "
                        "none of them when more than %d do" % (o["rows"], _plural(alone, "question", "questions"),
                                                               items.MOST_FOUND))
        return "; ".join(asks) + " - the names stay on this PC"
    if op == "join_names":
        return "join %s with %s - local" % (o["rows"], TEXT_WORDS[o["text"]])
    if op == "filter":
        parts = []
        if o.get("ids") is not None:
            parts.append("whose %s is one of %s listed" % (o.get("key") or "row id",
                                                          _plural(len(set(o["ids"])), "id", "ids")))
        if o.get("slots") == "boss":
            parts.append("whose entity id is a boss slot (ending %d to %d)" % BOSS_SLOTS)
        if o.get("speakers"):
            parts.append("that can talk (a dialogue number above 0), %s at most" % f"{MAX_PICK:,}")
        if o.get("maps"):
            parts.append("that stand on %s, %s at most" % (_or(o["maps"]), f"{MAX_PICK:,}"))
        if o.get("where"):
            parts.append("where %s" % conditions(o["where"]))
        return "keeps the rows of %s %s" % (o["rows"], " and ".join(parts))
    if op == "count":
        s = "counts the rows of %s" % o["rows"]
        if o.get("by"):
            s += " per %s" % _and(list(o["by"]))
        if o.get("where"):
            s += ", where %s" % conditions(o["where"])
        return s
    if op == "distinct":
        return "distinct %s of %s" % (_and(list(o["by"])), o["rows"])
    if op == "write_local":
        return "workspace file `%s.json`: %s (local)" % (o["name"], _plural(len(o["tables"]), "table", "tables"))
    if op == "write_share":
        return "share file `%s.json`: %s" % (o["name"], _plural(len(o["tables"]), "table", "tables"))
    if op == "make_map_overview":
        if o.get("variant") == "base":
            look = "in its base variant"
        elif o.get("variant") == "code":
            look = "in its code %X variant where %s" % (o["code"], "there is one" if o.get("from") == "game"
                                                        else "exported")
        elif o.get("from") == "game":
            look = "with every piece revealed"
        else:
            look = "with every piece revealed"
            if o.get("masks", True):
                look += " as the game's own masks give it, where DataPiler finds them, else"
            look += " from variants that match the sheet's reference level" if o.get("check", True) else \
                (" from every variant laid" if o.get("masks", True) else "")
        extra = (", shrunk %d times" % o["shrink"] if o.get("shrink", 1) > 1 else "") + (", labelled" if o.get("labels") else "")
        what = "your game's own map pictures" if o.get("from") == "game" else "the exported map tiles"
        if o.get("from") == "game":
            extra += ", with all that lies round the map" if o.get("area") == "whole" else ", the map alone"
        return ("workspace image `%s.png`: %s of sheet %d, level %d, each %s%s (local, never shared)"
                % (o["name"], what, o["sheet"], o["level"], look, extra))
    if op == "draw_heights":
        put = o.get("maps") or []
        return ("workspace image `%s.png`: how high the ground lies under sheet %d of the map%s, from your game's own files "
                "through EldenNet's devkit: the map in relief, the ground by height, and by which models it comes from "
                "(local, never shared)" % (o["name"], o["sheet"], " with %s put on it" % (
                    "%d maps" % len(put) if len(put) > 1 else put[0]) if put else ""))
    if op == "draw_floor":
        return ("workspace image `%s.png`: the floor of %s seen from above, by height, from your game's own files through "
                "EldenNet's devkit (local, never shared)" % (o["name"], o["map"]))
    return op


def _maps_words(maps: list) -> str:
    """"3 maps", "the maps of m10_* and m11_*", or "the maps of m10_* and 2 maps"."""
    ids = [m for m in maps if not MAP_FAMILY_RX.fullmatch(m)]
    fams = [m for m in maps if MAP_FAMILY_RX.fullmatch(m)]
    if not fams:
        return _plural(len(ids), "map", "maps")
    s = "the maps of " + _and(fams)
    return s + (" and " + _plural(len(ids), "map", "maps") if ids else "")


def preview(job: Job) -> dict[str, list[str]]:
    """{"reads": [...], "computes": [...], "writes": [...]} in DataPiler's words (build plan §4.6)."""
    out: dict[str, list[str]] = {"reads": [], "computes": [], "writes": []}
    for o in job.ops:
        op = o["op"]
        key = "reads" if op in READS else "computes" if op in COMPUTES else "writes"
        out[key].append(_line(o))
        if op == "unpack_game_file":
            out["writes"].append(UNPACK_WRITE % o["file"])
        elif op == "probe_exe":
            out["writes"].extend([PROBE_WRITE % o["name"], PROBE_LOCAL])
    return out


# ------------------------------------------------------------------------------------------------ the About block

def _once(items) -> list:
    """The items in order, each once."""
    out: list = []
    for x in items:
        if x not in out:
            out.append(x)
    return out


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def refs(text: str) -> list[str]:
    """The codes a title or an about cites (REF_RX), in order, each once, at most MAX_REFS (S95)."""
    return _once(m.group(0) for m in REF_RX.finditer(text or ""))[:MAX_REFS]


def map_of(name: str) -> str | None:
    """The map a game file is of: m12_07_00_00 for m12_07_00_00_100001.mapbnd.dcx and m12_07_00_00.msb.dcx (the name
    before its first dot, up to its fourth part split at _), when that is a map id; None for any other file."""
    head = "_".join(name.split(".", 1)[0].split("_")[:4])
    return head if MAP_RX.fullmatch(head) else None


def _files_words(files: list[str]) -> str:
    """"40 game files: m12_07_00_00 (31 models and its placement file), m12_04_00_00 (7 and its placement file)": the
    files grouped by map, in order, each map's models, other files and placement file counted; the word "models" is
    said once and left out after, where a map has no other files; files of no map named, up to FILES_LISTED."""
    maps: dict[str, list[int]] = {}               # map -> [models, placement files, other files]
    loose: list[str] = []
    for f in files:
        m = map_of(f)
        if m is None:
            loose.append(f)
            continue
        low = f.lower()
        maps.setdefault(m, [0, 0, 0])[0 if low.endswith(MODEL_END) else 1 if low.endswith(PLACEMENT_END) else 2] += 1
    items = list(maps.items())
    shown = items if len(items) <= MAPS_LISTED else items[:MAPS_LISTED - 1]
    words: list[str] = []
    said = False
    for m, (models, placed, other) in shown:
        bits: list[str] = []
        if models:
            bits.append("{:,}".format(models) if said and not other else _plural(models, "model", "models"))
            said = True
        if other:
            bits.append(_plural(other, "other file", "other files") if models or placed else
                        _plural(other, "file", "files"))
        if placed:
            bits.append("its placement file" if placed == 1 else _plural(placed, "placement file", "placement files"))
        words.append("%s (%s)" % (m, _and(bits)))
    more: list[str] = []
    if len(items) > len(shown):
        more.append(_plural(len(items) - len(shown), "more map", "more maps"))
    if len(loose) <= FILES_LISTED:
        words.extend(loose)
    else:
        words.extend(loose[:FILES_LISTED - 1])
        more.append(_plural(len(loose) - FILES_LISTED + 1, "more file", "more files"))
    # a list after a colon, joined by commas (each map's own words hold an "and"); "and" only before what is counted
    listed = ", ".join(words)
    if more:
        listed = _and(([listed] if listed else []) + more)
    return "%s: %s" % (_plural(len(files), "game file", "game files"), listed)


def _maps_short(maps: list) -> str:
    """As _maps_words, with at most four families named: "the maps of m10_*, m11_*, m12_* and 11 more families"."""
    fams = [m for m in maps if MAP_FAMILY_RX.fullmatch(m)]
    if len(fams) <= 4:
        return _maps_words(maps)
    ids = [m for m in maps if not MAP_FAMILY_RX.fullmatch(m)]
    s = "the maps of %s and %s" % (", ".join(fams[:3]), _plural(len(fams) - 3, "more family", "more families"))
    return s + (" and " + _plural(len(ids), "map", "maps") if ids else "")


def _sheet_levels(ops: list[dict]) -> str:
    """"sheet 0, level 4", "sheet 0, levels 2 and 3 and sheet 10, level 1"."""
    by: dict[int, list[int]] = {}
    for o in ops:
        lv = by.setdefault(o["sheet"], [])
        if o["level"] not in lv:
            lv.append(o["level"])
    return _and(["sheet %d, %s %s" % (s, "level" if len(lv) == 1 else "levels", _and([str(x) for x in lv]))
                 for s, lv in by.items()])


def _some(names: list[str], one: str, many: str) -> str:
    """Up to four names, else their count: "NpcParam and TalkParam", "6 params"."""
    names = _once(names)
    return _and(names) if len(names) <= 4 else _plural(len(names), one, many)


def summary(job: Job) -> str:
    """The About block's line (S95): what the job reads, computes and writes, counted from its steps, which the
    Details columns word one by one, in three sentences. It names only what those columns name: the params, the
    maps' ids, the game files (by map) and the share file."""
    by: dict[str, list[dict]] = {}
    for o in job.ops:
        by.setdefault(o["op"], []).append(o)
    files = _once(o["file"] for o in by.get("unpack_game_file", []))
    loaded = _once(m for o in by.get("load_maps", []) for m in o["maps"])
    clauses: list[str] = []
    if loaded:
        clauses.append("loads %s in Smithbox" % _maps_short(loaded))
    reads: list[str] = []
    for op, ops in by.items():
        if op == "fetch_rows":
            reads.append("rows of " + _some([o["param"] for o in ops], "param", "params"))
        elif op == "check_fields":
            reads.append("the field types of " + _some([o["param"] for o in ops], "param", "params"))
        elif op == "read_placements":
            placed = None if any(o["maps"] == "all" for o in ops) else _once(m for o in ops for m in o["maps"])
            if placed is not None and set(placed) == set(loaded):
                reads.insert(0, "their placed characters")       # right after "loads ... in Smithbox and reads"
            else:
                reads.append("the placed characters of " + ("the loaded maps" if placed is None else
                                                             _maps_short(placed)))
        elif op == "read_map_tiles":
            reads.append("the names and sizes of the exported map tiles")
        elif op == "check_map_tiles":
            reads.append("measurements of the map tiles of " + _sheet_levels(ops))
        elif op == "check_game_tiles":
            reads.append("measurements of the game's own map pictures of %s, through EldenNet's devkit"
                         % _sheet_levels(ops))
        elif op == "probe_exe":
            reads.append("the game's executable through EldenNet's devkit, with the game closed")
        elif op == "read_text":
            reads.append("the game's text through EldenNet's devkit")
        elif op == "read_fights":
            reads.append("the great fights' numbers in the game's event scripts, through EldenNet's devkit")
        elif op == "read_flags":
            reads.append("where the game's event scripts set %s, through EldenNet's devkit" % _plural(
                sum(len(o["flags"]) for o in ops), "flag that the job names", "flags that the job names"))
        elif op == "read_switches":
            reads.append("which flags the game's event scripts ask before they switch %s on or off, through EldenNet's devkit"
                         % _plural(sum(len(o["characters"]) for o in ops), "character that the job names",
                                   "characters that the job names"))
        elif op == "read_asks":
            reads.append("which flags the game's event scripts ask before they set %s, through EldenNet's devkit" % _plural(
                sum(len(o["flags"]) for o in ops), "flag that the job names", "flags that the job names"))
        elif op == "read_talks":
            named = sum(len(o.get("flags", ())) for o in ops)
            reads.append("where the game's talk scripts set or clear %s, through EldenNet's devkit" % _and([
                *([_plural(named, "flag that the job names", "flags that the job names")] if named else []),
                *(["the flags that the event scripts ask"] if any("from" in o for o in ops) else [])]))
        elif op == "list_talks":
            reads.append("which flags %s of the game's set, clear and ask, through EldenNet's devkit" % _plural(
                sum(len(o["talks"]) for o in ops), "talk script", "talk scripts"))
        elif op == "count_images":
            reads.append("in which forms the game's icons and characters' textures are stored, as counts, through EldenNet's devkit")
        elif op in counts.STEPS:
            reads.append({"count_talks": "what the game's talk scripts are made of, as counts, through EldenNet's devkit",
                          "count_voices": "how the game's voice recordings are packed, as counts, through EldenNet's devkit",
                          "count_models": "how large the game's character models are, as counts, through EldenNet's devkit",
                          "count_colours": "where the colours of the game's character models lie, as counts, through EldenNet's devkit",
                          "count_speakers": "whether the numbers of the game's spoken texts lead to its voice recordings, as counts, "
                                            "through EldenNet's devkit"}[op])
        elif op == talk_steps.STEP:
            reads.append("where the game's talk scripts take a step of %s, through EldenNet's devkit" % _plural(
                sum(len(o["steps"]) for o in ops), "kind that the job names", "kinds that the job names"))
        elif op == talk_ways.STEP:
            reads.append("what the game's talk scripts ask before a step, through EldenNet's devkit")
        elif op == movements.STEP:
            reads.append("which of %s the game's characters have, through EldenNet's devkit" % _plural(
                sum(len(o["movements"]) for o in ops), "movement that the job names", "movements that the job names"))
        elif op == turnings.STEP:
            reads.append("which movements turn the game's characters with %s of body on the spot, through EldenNet's devkit" % _plural(
                sum(len(o["bodies"]) for o in ops), "kind", "kinds"))
        elif op == plays.STEP:
            reads.append("where the game's event scripts have %s play a movement, through EldenNet's devkit" % _plural(
                sum(len(o["characters"]) for o in ops), "character that the job names", "characters that the job names"))
        elif op == "index_places":
            reads.append("the placed characters of %s through EldenNet's devkit" % (
                "every map" if any(o["maps"] == "all" for o in ops) else _maps_short(_once(m for o in ops
                                                                                          for m in o["maps"]))))
    if files:
        reads.append(_files_words(files))     # last: its list of maps ends the sentence
    if reads:
        clauses.append("reads " + _and(reads))
    computes: list[str] = []
    for op, ops in by.items():
        n = len(ops)
        if op == "join_names":
            computes.append("%s with %s" % (_plural(n, "join", "joins"),
                                            _and(_once(TEXT_WORDS[o["text"]] for o in ops))))
        elif op == "unused_names":
            computes.append(_plural(n, "list of unused names", "lists of unused names"))
        elif op == "check_names":
            computes.append("the answers to %s about names, yes or no"
                            % _plural(sum(len(o["questions"]) for o in ops), "question", "questions"))
        elif op == "check_items":
            computes.append("the answers to %s about items' names, yes or no"
                            % _plural(sum(len(o["questions"]) for o in ops), "question", "questions"))
        elif op == "filter":
            computes.append(_plural(n, "filter", "filters"))
        elif op == "count":
            computes.append(_plural(n, "count", "counts"))
        elif op == "distinct":
            computes.append(_plural(n, "distinct list", "distinct lists"))
    writes = ["the share file %s.json" % o["name"] for o in by.get("write_share", []) + by.get("probe_exe", [])]
    for op, ops in by.items():
        if op == "probe_exe":
            writes.append(_plural(len(ops), "local file", "local files"))
        elif op == "unpack_game_file":
            writes.append(_plural(len(files), "local folder", "local folders"))
        elif op == "write_local":
            writes.append(_plural(len(ops), "local file", "local files"))
        elif op in IMAGES:
            if not any("image" in w for w in writes):
                writes.append(_plural(sum(len(by[x]) for x in IMAGES if x in by), "local image", "local images"))
    return "%s. %s. %s." % (
        _cap(" and ".join(clauses)) if clauses else "Reads nothing",
        "Computes " + _and(computes) if computes else "Computes nothing",
        ("Writes " + _and(writes) + ("" if "write_share" in by or "probe_exe" in by else ", none shared")) if writes
        else "Writes nothing")


def about_block(job: Job) -> dict:
    """The About block on a job's card (S95, DP34): the job's own `about` (or None), the summary line and the codes
    its title and about cite."""
    return {"text": job.about, "summary": summary(job), "refs": refs(job.title + "\n" + (job.about or ""))}


# The merged forms of unpack_game_file's two sentences, for `details`: (the head, which takes the count of names, and
# the words after the names), the read's words after the name kept as UNPACK_READ has them.
UNPACK_READ_MANY = ("%s game files", UNPACK_READ.split("`%s` ", 1)[1])
UNPACK_WRITE_MANY = ("%s workspace folders in `unpacked/`", "each with its file's inner files (local, never shared)")


def details(job: Job) -> dict[str, list[dict]]:
    """The preview's columns as the card's Details show them (S95): steps whose sentences are the same but for the
    one name they quote are merged into one item {"text": "40 game files", "names": [...], "tail": "that Smithbox
    unpacked, ..."}, the names in order, each once; steps whose sentences are the same word for word into one item
    {"text": "2 steps: ..."}; every other step is {"text": its sentence}. Items keep the place of their first step."""
    out: dict[str, list[dict]] = {"reads": [], "computes": [], "writes": []}
    groups: dict[tuple[str, str], dict] = {}

    def put(col: str, line: str, quoted: str | None = None, name: str | None = None,
            many: tuple[str, str] | None = None) -> None:
        # quoted: what the sentence quotes between backticks; name: how the merged item lists it
        shape = line.replace("`%s`" % quoted, "`\0`", 1) if quoted is not None else line
        g = groups.get((col, shape))
        if g is None:
            g = groups[(col, shape)] = {"line": line, "names": [], "steps": 0, "many": many}
            out[col].append(g)
        g["steps"] += 1
        if name is not None and name not in g["names"]:
            g["names"].append(name)

    for o in job.ops:
        op = o["op"]
        col = "reads" if op in READS else "computes" if op in COMPUTES else "writes"
        line = _line(o)
        if op == "unpack_game_file":
            f = o["file"]
            put(col, line, f, f, UNPACK_READ_MANY)
            put("writes", UNPACK_WRITE % f, "unpacked/" + f, f, UNPACK_WRITE_MANY)
        elif op == "write_local":
            put(col, line, o["name"] + ".json", o["name"] + ".json",
                ("%s workspace files", "each with %s (local)" % _plural(len(o["tables"]), "table", "tables")))
        elif op in IMAGES:
            put(col, line, o["name"] + ".png", o["name"] + ".png",
                ("%s workspace images", "of " + line.split(": ", 1)[1]))
        elif op == "probe_exe":
            put(col, line)
            put("writes", PROBE_WRITE % o["name"])
            put("writes", PROBE_LOCAL)
        else:
            put(col, line)

    def item(g: dict) -> dict:
        if g["steps"] == 1:
            return {"text": g["line"]}
        if len(g["names"]) < 2:                       # the same sentence, word for word
            return {"text": "%s steps: %s" % ("{:,}".format(g["steps"]), g["line"])}
        head, tail = g["many"]
        return {"text": head % "{:,}".format(len(g["names"])), "names": list(g["names"]), "tail": tail}

    return {col: [item(g) for g in items] for col, items in out.items()}


def columns_of(job: Job) -> dict[str, list[tuple[str, str]]]:
    """Every table the job makes, with its columns and their types, in the order the ops make them."""
    tables: dict[str, list[tuple[str, str]]] = {}
    for o in job.ops:
        op = o["op"]
        if op == "fetch_rows":
            tables[o["as"]] = [("id", "int")] + [(f, fields.PARAMS[o["param"]].get(f, "number"))
                                                 for f in o["fields"] if f != "id"]
        elif op == "check_fields":
            tables[o["as"]] = list(CHECK_COLUMNS)
        elif op == "read_placements":
            tables[o["as"]] = list(PLACEMENT_COLUMNS)
        elif op == "read_map_tiles":
            tables[o["as"]] = list(textures.COLUMNS)
        elif op == "check_map_tiles":
            tables[o["as"]] = list(textures.TILE_CHECK_COLUMNS)
        elif op == "check_game_tiles":
            tables[o["as"]] = list(maptiles.COLUMNS)
        elif op == "unpack_game_file":
            if "as" in o:
                tables[o["as"]] = list(gamefiles.UNPACK_COLUMNS)
        elif op == "read_text":
            tables[o["as"]] = list(devkit_text.COLUMNS)
        elif op == "index_places":
            tables[o["as"]] = list(INDEX_COLUMNS)
        elif op == "read_fights":
            tables[o["as"]] = list(fights.COLUMNS)
        elif op == "read_flags":
            tables[o["as"]] = list(flags.COLUMNS)
        elif op == "read_switches":
            tables[o["as"]] = list(switches.COLUMNS)
        elif op == "read_talks":
            tables[o["as"]] = list(talks.COLUMNS)
        elif op == "read_asks":
            tables[o["as"]] = list(event_asks.COLUMNS)
        elif op == "list_talks":
            tables[o["as"]] = list(talk_lists.COLUMNS)
        elif op == "count_images":
            tables[o["forms"]], tables[o["packs"]] = list(images.FORMS), list(images.PACKS)
        elif op in counts.STEPS:
            tables[o["as"]] = list(counts.COLUMNS)
        elif op == talk_steps.STEP:
            tables[o["as"]] = list(talk_steps.COLUMNS)
        elif op == talk_ways.STEP:
            tables[o["as"]] = list(talk_ways.COLUMNS)
        elif op in MOVES_COLUMNS:
            tables[o["as"]] = list(MOVES_COLUMNS[op])
        elif op == "join_names":
            tables[o["as"]] = tables[o["rows"]] + list(JOIN_COLUMNS)
        elif op == "unused_names":
            tables[o["as"]] = list(UNUSED_COLUMNS)
        elif op == "check_names":
            tables[o["as"]] = list(NAME_CHECK_COLUMNS)
        elif op == "check_items":
            tables[o["as"]] = list(items.COLUMNS)
        elif op == "filter":
            tables[o["as"]] = list(tables[o["rows"]])
        elif op == "count":
            types = dict(tables[o["rows"]])
            tables[o["as"]] = [(b, types[b]) for b in o.get("by", [])] + [("count", "int")]
        elif op == "distinct":
            types = dict(tables[o["rows"]])
            tables[o["as"]] = [(b, types[b]) for b in o["by"]]
    return tables
