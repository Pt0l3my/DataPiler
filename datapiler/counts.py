"""Five counts over the player's own game, made by EldenNet's devkit (DP57 to DP59, settled S131; DP62, S135; DP64, S139; DP65, S140): what
its talk scripts are made of, its voices' recordings, its characters' models, where the colours of those models lie, and whether
the numbers of its spoken texts lead to everybody's recordings.

The reader opens the files, counts, and hands over the counts (`devkit_helper.py`, `en_dk_count_talks`, `_voices`,
`_models`, `_colours` and `_speakers`): no line's number, no text, no number of a script, a recording or a character, no sound, no
model and no picture ever reaches DataPiler. What DataPiler gives it are the rows of the talk sheet, which a step before read
through Smithbox, and the talks of the people that the job names.

Each step makes one table, COLUMNS: `what` says what a row counts, `of1` to `of4` which of it, and `n1` to `n6` how many.
What each means stands in `eldennet_devkit.h` (EN_DK_TALLY_); those from FIRST_OWN up to 69 are DataPiler's own and stand below. A
person is told by the place in the job's list, and a talk by its place among that person's, both from 1.

They may go to a share file for research that carries the step's label (LABELS). Such a file is never committed."""

from __future__ import annotations

import struct
import threading
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

from . import devkit_text, talks
from .devkit_text import NOT_FOUND, OK, _Wrong

TIMEOUT = 1800.0                         # seconds; the voices' banks and LIKELY ten thousand heads take the longest
MODELS_MOST = 200                        # characters whose model is opened (DP57): EN_DK_CHARACTERS_MOST
PEOPLE_MOST = 200                        # that a job names
TALKS_MOST = 1024                        # of theirs, all together: EN_DK_PEOPLE_MOST
LINES_MOST = 65536                       # rows of the talk sheet: EN_DK_LINES_MOST
ROWS_MOST = 10_000                       # of one step's table; the last ones are left out, and the log counts them
SHEET = "TalkParam"
# The texts that an answer in a talk has, by their tables' numbers: the game's own table and, as a lead, the two that add to it
ANSWERS = (33, 366, 466)
FIELDS = ("msgId", "voiceId", "msgId_female", "voiceId_female")      # DP58's four

# By step: what the reader is asked for, the first and the last `what` it answers with, and the columns that the talk sheet's
# table must have
STEPS: dict[str, tuple[str, int, int, tuple[str, ...]]] = {
    "count_talks": ("talks", 1, 19, ("id",)),
    "count_voices": ("voices", 20, 34, ("id", "voiceId", "voiceId_female")),
    "count_models": ("models", 40, 45, ()),
    "count_colours": ("colours", 70, 83, ()),
    "count_speakers": ("speakers", 48, 59, ("id", *FIELDS)),
}
LABELS = {"count_talks": "talk_counts", "count_voices": "voice_counts", "count_models": "model_counts",
          "count_colours": "colour_counts", "count_speakers": "speaker_counts"}
# eldennet_devkit.h: EN_DK_TALLY_OWNER, and EN_DK_TALLY_ENOUGH, _ALIKE and _THEIRS, which are told by the people's places
OWNER, ENOUGH, ALIKE, THEIRS = 9, 30, 54, 49
TOLD = 48                              # EN_DK_TALLY_TOLD: whether the scripts alone tell whose a line is (DP63)
SETTLED = 15                           # EN_DK_TALLY_SETTLED: the answer that each question has where nothing happens
DIGITS, HELD, NAMED = 56, 57, 59      # EN_DK_TALLY_ of the same names: why numbers have no voice (DP63)
WEARERS, WORN, ENDS, HOMES, COLOURS, TIMES_TAKEN = 73, 74, 78, 80, 81, 83      # EN_DK_TALLY_: the models' colours (DP64)
MADE, PACKED, SILENT, LEARNT = 31, 32, 33, 34      # EN_DK_TALLY_: the sounds that nobody hears (DP65)
SOUGHT = 18                            # EN_DK_TALLY_SOUGHT: what brings a line where the talk's key alone brought none
NEAR = 19                              # EN_DK_TALLY_NEAR: where nothing did, how near they come to one, and what stops them there
TALK_KEY, BEHIND = 56, 100               # the question of the talk's key, a lead, and the stir's number for what lies behind a choice

# DataPiler's own. ANSWERED: the reader's answer; n: maps with talk scripts, texts that an answer may have, seconds.
# TEXTS: of: a table; n: its texts. EMPTY: of: for each of FIELDS 1 when a row has a number there, 0 for a nought and -1 for
# less; n: rows. It is told by the step whose table has all four. PAIRS, of count_speakers alone: of: 0 for the first text
# and voice of a row, 1 for the second; n: rows with both numbers, those where they are the same, rows with a text and no
# voice, with a voice and no text. TIMES: of: 0 or 1 as there, how many times the row's own number its voice is, of FACTORS,
# 0 for none of them; n: rows.
FIRST_OWN = 60
ANSWERED, TEXTS, EMPTY, PAIRS, TIMES = 60, 61, 62, 63, 64
FACTORS = (1, 10, 100, 1000)

COLUMNS: tuple[tuple[str, str], ...] = (("what", "int"), *(("of%d" % k, "int") for k in range(1, 5)),
                                        *(("n%d" % k, "int") for k in range(1, 7)))
TALLY = struct.Struct("<I4i6I")          # the library's en_dk_tally


@dataclass
class Reading:
    version: tuple[int, ...] | None = None
    archives: int = 0
    usable: int = 0
    answer: int = OK
    maps: int = 0
    took: int = 0                        # seconds
    texts: dict[int, int] = field(default_factory=dict)
    tallies: list[tuple[int, ...]] = field(default_factory=list)

    def of(self, what: int) -> list[tuple[int, ...]]:
        return [t for t in self.tallies if t[0] == what]

    def n(self, what: int, k: int) -> int:
        """The k-th number, from 1, of the tallies of one kind, together."""
        return sum(t[4 + k] for t in self.of(what))


def ask(op: str, lines: Sequence[Sequence[int]] = (), people: Sequence[Sequence[int]] = ()) -> dict:
    """What the helper is told. `lines`: row, voice and second voice; the talks of each of the people."""
    if op in ("count_models", "count_colours"):
        return {"count": STEPS[op][0], "most": MODELS_MOST}
    return {"count": STEPS[op][0], "candidates": talks.candidates(), "lines": [list(x) for x in lines],
            "people": [[person, talk] for person, theirs in enumerate(people, 1) for talk in theirs],
            "answers": list(ANSWERS) if op == "count_talks" else [], "language": "engus"}


def read(library: devkit_text.Library, executable: Path, op: str, lines: Sequence[Sequence[int]] = (),
         people: Sequence[Sequence[int]] = (), *, cancel: threading.Event, timeout: float = TIMEOUT,
         launch: Callable[[], Sequence[str]] = devkit_text.command,
         game_running: Callable[[], bool] = lambda: False) -> Reading:
    """Raises as devkit_text.session does. A count that could not be made has the reader's answer."""
    return devkit_text.session(library, executable, ask(op, lines, people),
                               lambda stream: gather(devkit_text.steps(stream, (b"A",)), op), cancel=cancel,
                               timeout=timeout, launch=launch, game_running=game_running)


def gather(steps, op: str) -> Reading:
    name, first, last, _ = STEPS[op]
    out, counted = Reading(), False
    for kind, data in steps:
        if kind == b"A":
            out.tallies.extend(TALLY.iter_unpack(data))
        elif data["step"] == "open":
            out.version = devkit_text.version_of(data)
            out.archives, out.usable = int(data["archives"]), int(data["usable"])
        elif data["step"] == "count" and data["count"] == name and not counted:
            counted = True
            out.answer, out.maps, out.took = (int(data[k]) for k in ("answer", "maps", "took"))
            out.texts = {int(table): int(n) for table, n in data["texts"]}
        else:
            raise _Wrong
    if not counted or not all(first <= t[0] <= last for t in out.tallies) or (out.answer != OK and out.tallies):
        raise _Wrong
    return out


def empties(columns: Sequence[str], rows: Sequence[Sequence[object]]) -> list[tuple[int, ...]]:
    """Of the talk sheet's four fields, how many rows have no number in which (DP58), as tallies; none when the job read only
    some of them."""
    if not all(f in columns for f in FIELDS):
        return []
    at = [list(columns).index(f) for f in FIELDS]
    numbers = ([int(r[k] or 0) for k in at] for r in rows)
    seen = Counter(tuple((n > 0) - (n < 0) for n in four) for four in numbers)
    return [(EMPTY, *which, n, 0, 0, 0, 0, 0) for which, n in sorted(seen.items(), reverse=True)]


def paired(columns: Sequence[str], rows: Sequence[Sequence[object]]) -> list[tuple[int, ...]]:
    """Whether a row's voice has its text's number, or one that comes from the row's own (DP62), as tallies."""
    names, out = list(columns), []
    for which, (text, voice) in enumerate(((FIELDS[0], FIELDS[1]), (FIELDS[2], FIELDS[3]))):
        at = [names.index(f) for f in ("id", text, voice)]
        three = [tuple(int(r[k] or 0) for k in at) for r in rows]
        both = [t for t in three if t[1] > 0 and t[2] > 0]
        out.append((PAIRS, which, 0, 0, 0, len(both), sum(m == v for _, m, v in both), sum(m > 0 >= v for _, m, v in three),
                    sum(v > 0 >= m for _, m, v in three), 0, 0))
        times = Counter(next((f for f in FACTORS if row > 0 and v == row * f), 0) for row, _, v in three if v > 0)
        out += [(TIMES, which, f, 0, 0, n, 0, 0, 0, 0, 0) for f, n in sorted(times.items())]
    return out


def settle(got: Reading, people: Sequence[Sequence[int]] = (), more: Sequence[tuple[int, ...]] = ()) -> tuple[list[tuple], int]:
    """The table's rows, and how many are left out. `more`: tallies of DataPiler's own."""
    places = [(person, turn) for person, theirs in enumerate(people, 1) for turn in range(1, len(theirs) + 1)]
    rows = [(ANSWERED, got.answer, 0, 0, 0, got.maps, sum(got.texts.values()), got.took, 0, 0, 0)]
    rows += [(TEXTS, table, 0, 0, 0, n, 0, 0, 0, 0, 0) for table, n in sorted(got.texts.items())]
    rows += more
    for t in got.tallies:
        if t[0] == OWNER:
            if not 0 <= t[1] < len(places):
                raise _Wrong
            t = (t[0], *places[t[1]], *t[3:])
        elif t[0] in (ENOUGH, ALIKE, THEIRS) and not 1 <= t[1] <= len(people):
            raise _Wrong
        rows.append(t)
    return rows[:ROWS_MOST], max(0, len(rows) - ROWS_MOST)


def words(answer: int) -> str:
    return "none lie where the reader looked" if answer == NOT_FOUND else str(devkit_text.words(answer))


def refused(got: Reading) -> str | None:
    """Why nothing could be counted, or None. That they lie elsewhere is an answer too, as in images.py."""
    return None if got.answer in (OK, NOT_FOUND) else words(got.answer)


def lines_of(columns: Sequence[str], rows: Sequence[Sequence[object]]) -> list[tuple[int, ...]]:
    """The talk sheet's rows as the reader takes them, the lowest first: the row, and its two voices or 0."""
    names = list(columns)
    at = [names.index(f) if f in names else None for f in ("id", "voiceId", "voiceId_female")]
    return sorted({int(r[at[0]]): tuple(0 if k is None else int(r[k] or 0) for k in at) for r in rows}.values())
