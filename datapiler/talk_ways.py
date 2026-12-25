"""What the game's talk scripts ask last before a step, listed by EldenNet's devkit (DP61, settled S134): for each way there what
the questions' answers are held against, the flags among them, and whether a line is spoken in between. For finding out when a
character turns to face somebody, and which of two animations is for which side.

A job names the kinds of step to list in the scripts of its people (`steps`, as list_talk_steps does and with the same kinds
refused), or up to QUESTIONS_MOST kinds of question (`questions`), for which the list holds, in whoever's script, the steps of the
kinds `behind` that come right after one, and the places where none does. The reader (`en_dk_talk_ways`) holds back any number
that is a row of the talk sheet or a text of the menus, other than the 0 and 1 of a no and a yes, and says that it did. So no text
and no line's number reaches DataPiler; it hands over what is left as numbers (`devkit_helper.py`).

A person is told by the place in the job's list, from 1, or 0 when the script is none of theirs; no script and no talk is told. A
job gives ROWS_MOST rows at most, one for each question on a way and never a part of a way; the log counts the rest.

They may go to a share file for research that carries the label LABEL. Such a file is never committed."""

from __future__ import annotations

import struct
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

from . import counts, devkit_text, talk_steps
from .devkit_text import OK, _Wrong

STEP, LABEL = "list_talk_ways", "talk_ways"
QUESTIONS_MOST = 3                       # that a job names: EN_DK_WAY_QUESTIONS_MOST
QUESTION_MOST = 9999
FLAG = 15                                # the question for a flag, which is never named (DP52 to DP54 have rules of their own)
ROWS_MOST = 500                          # of a job (DP61)
ASKS, FLAGS_MOST = 24, 8                 # EN_DK_WAY_ASKS, EN_DK_WAY_FLAGS
PARTS, HOWS, AGAINST = (1, 2, 3), range(8), range(4)    # EN_DK_WAY_, EN_DK_HOW_ and EN_DK_WITH_ of eldennet_devkit.h
TOO_MANY, NOT_KNOWN, HELD_BACK = 7, 0, 3

# What list_talk_ways makes: a row for each question of a way, in the order they are asked, and one with `part` 0 for a way on
# which nothing is asked. The first columns are the way's own and stand in each of its rows: `way` counts them from 1; `bank`, `kind`
# and what follows up to `number4` are as in list_talk_steps, and bank 0 says that none of the steps comes right after the named
# question; `said` is 1 when a line is spoken between these questions and the step; `more` is how many questions are left out; `scripts`
# and `times` say how often the way is there. Then the question's: `part` 1 when the way itself asks it, 2 when a way tried before it
# does, which wasn't taken, 3 when the step does; `question`, its kind; `flag`; `how` 1 the same, 2 not the same, 3 above, 4 at least, 5
# below, 6 at most, 7 for more than FLAGS_MOST flags, which `value` counts, and 0 for anything else; `against` 1 when `value` is the
# number it is held against, 2 when it is a thousand times that, 3 when it is held back, and 0 when it isn't known; `either` 1 when
# another question of the same part may hold instead.
WAY: tuple[str, ...] = ("way", "bank", "kind", "person", "given", "known", "held", *("number%d" % k for k in range(1, 5)),
                        "said", "more", "scripts", "times")
QUESTION: tuple[str, ...] = ("part", "question", "flag", "how", "against", "value", "either")
COLUMNS: tuple[tuple[str, str], ...] = tuple((c, "int") for c in (*WAY, *QUESTION))
HEAD, ASK = struct.Struct("<2i5I4i5I"), struct.Struct("<IiIIIiI")      # the library's en_dk_talk_way, and an en_dk_way_ask in it
SIZE = HEAD.size + ASKS * ASK.size


@dataclass(frozen=True)
class Way:
    head: tuple[int, ...]                # bank, kind, mine, person, given, known, held, four numbers, said, asks, more, scripts, times
    asks: tuple[tuple[int, ...], ...]    # each as QUESTION


@dataclass
class Reading:
    version: tuple[int, ...] | None = None
    archives: int = 0
    usable: int = 0
    answer: int = OK
    maps: int = 0
    took: int = 0                        # seconds
    texts: dict[int, int] = field(default_factory=dict)
    scripts: int = 0                     # that could be read
    having: int = 0                      # of them, those with such a way
    unread: int = 0
    cut_short: bool = False
    others: int = 0                      # steps in scripts that are none of the people's, which aren't told
    ways: list[Way] = field(default_factory=list)


def ask(lines: Sequence[Sequence[int]], people: Sequence[Sequence[int]], steps: Sequence[Sequence[int]], questions: Sequence[int],
        behind: Sequence[Sequence[int]]) -> dict:
    """What the helper is told, as counts.ask, with the kinds of step and of question."""
    return {**counts.ask("count_talks", lines, people), "count": "ways", "kinds": [list(k) for k in steps],
            "behind": [list(k) for k in behind], "questions": list(questions)}


def read(library: devkit_text.Library, executable: Path, lines: Sequence[Sequence[int]], people: Sequence[Sequence[int]],
         steps: Sequence[Sequence[int]], questions: Sequence[int], behind: Sequence[Sequence[int]], *, cancel: threading.Event,
         timeout: float = counts.TIMEOUT, launch: Callable[[], Sequence[str]] = devkit_text.command,
         game_running: Callable[[], bool] = lambda: False) -> Reading:
    """Raises as devkit_text.session does. A list that could not be made has the reader's answer."""
    return devkit_text.session(library, executable, ask(lines, people, steps, questions, behind),
                               lambda stream: gather(devkit_text.steps(stream, (b"D",)), steps, questions, behind, len(people)),
                               cancel=cancel, timeout=timeout, launch=launch, game_running=game_running)


def gather(steps, kinds: Sequence[Sequence[int]], questions: Sequence[int], behind: Sequence[Sequence[int]], people: int) -> Reading:
    out, listed = Reading(), False
    wanted, after = {tuple(k) for k in kinds}, {tuple(k) for k in behind} if questions else set()
    for kind, data in steps:
        if kind == b"D":
            if len(data) % SIZE:
                raise _Wrong
            for at in range(0, len(data), SIZE):
                head = HEAD.unpack_from(data, at)
                if head[12] > ASKS:
                    raise _Wrong
                asks = tuple(ASK.unpack_from(data, at + HEAD.size + k * ASK.size) for k in range(head[12]))
                out.ways.append(Way(head, asks))
        elif data["step"] == "open":
            out.version = devkit_text.version_of(data)
            out.archives, out.usable = int(data["archives"]), int(data["usable"])
        elif data["step"] == "count" and data["count"] == "ways" and not listed:
            listed = True
            out.answer, out.maps, out.took = (int(data[k]) for k in ("answer", "maps", "took"))
            out.texts = {int(table): int(n) for table, n in data["texts"]}
            out.scripts, out.having, out.unread, cut, out.others, ways = (int(data[k]) for k in (
                "scripts", "having", "unread", "cut_short", "others", "ways"))
            out.cut_short = cut != 0
            if out.answer == OK and ways != len(out.ways):
                raise _Wrong
        else:
            raise _Wrong
    if not listed or (out.answer != OK and out.ways) or not all(_right(w, wanted, set(questions), after, people) for w in out.ways):
        raise _Wrong
    return out


def _right(w: Way, kinds: set, questions: set, behind: set, people: int) -> bool:
    bank, kind, mine, person, _given, known, held, *rest = w.head
    numbers, said = rest[:4], rest[4]
    asks_one = any(a[1] in questions for a in w.asks) or w.head[13] != 0
    if (bank, kind) == (0, 0):
        fits = asks_one and known == held == 0
    else:
        fits = (mine == 1 and (bank, kind) in kinds) or ((bank, kind) in behind and asks_one)
    return (fits and (1 <= person <= people if mine == 1 else mine == person == 0) and said in (0, 1) and
            known | held < 1 << 4 and not known & held and all(known >> k & 1 or n == 0 for k, n in enumerate(numbers)) and
            len({a[2] for a in w.asks if a[1] == FLAG}) <= FLAGS_MOST and
            all(part in PARTS and how in HOWS and against in AGAINST and either in (0, 1) and (question == FLAG or flag == 0) and
                (value == 0 or against not in (NOT_KNOWN, HELD_BACK))
                for part, question, flag, how, against, value, either in w.asks))


@dataclass
class Listed:
    """The rows as COLUMNS, and what the log says of them."""
    rows: list[tuple] = field(default_factory=list)
    found: int = 0                       # ways there are
    told: int = 0                        # and of them those in the rows
    steps: int = 0                       # of those told: with a step of the job's people
    after: int = 0                       # with a step after a named question, in another's script
    none: int = 0                        # with a named question and no step after it
    held: int = 0                        # with a number that is held back


def settle(got: Reading) -> Listed:
    """The people's steps first, then the places in their scripts with no step, then the same for the others."""
    out = Listed(found=len(got.ways))
    for w in sorted(got.ways, key=lambda w: (w.head[2] == 0, w.head[:2] == (0, 0))):
        if len(out.rows) + max(1, len(w.asks)) > ROWS_MOST:
            break
        out.told += 1
        bank, kind, mine, person, given, known, held, *numbers, said, _asks, more, scripts, times = w.head
        way = (out.told, bank, kind, person, given, known, held, *numbers, said, more, scripts, times)
        out.rows += [(*way, *a) for a in w.asks] or [(*way, *(0,) * len(QUESTION))]
        out.none += (bank, kind) == (0, 0)
        out.steps += mine == 1 and (bank, kind) != (0, 0)
        out.after += mine == 0 and (bank, kind) != (0, 0)
        out.held += held != 0 or any(a[4] == HELD_BACK for a in w.asks)
    return out
