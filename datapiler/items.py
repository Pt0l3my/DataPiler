"""Which item goes with a flag that a job names, or which flag with an item, and whether the item's name holds the job's
words (`check_items`; DP47, settled S121); or which item's name holds them, when the job names no number (DP49, S122). The
rows are the game's item lots, read by the same job's fetch_rows.

A lot has up to eight places for an item. Each place has the item's number, its kind (which table the number belongs to)
and a flag of its own, and the row has one flag for them all: the game sets it as the item is handed over, and asks it so
that the item is given once.

Only the places that the job's questions pick are handed on, as numbers. The names stay on the PC."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

SLOTS = 8
# The game's number for a kind of item, and the text set that names it. Leads: the runner uses a set only once at least
# half of all the lots' items of that kind have a name in it. A kind that isn't here has no names that DataPiler knows.
KINDS: dict[int, str] = {1: "goods_names", 2: "weapon_names", 3: "protector_names", 4: "accessory_names", 5: "gem_names"}
ROW_FLAG = "getItemFlagId"

# DP49: when the names of more items than this hold a question's words, none of them is told.
MOST_FOUND = 4
# What check_items makes, no more than DP47 names: a row for each item of a lot that a question picks, once, and one with
# row -1 for a question that picks none. `flag` is the one asked about, or else the item's (0: none). `holds`: as check_names
# has it; for a question of words alone 1 with each item found, and in the row for none found 0, or TOO_MANY.
COLUMNS: tuple[tuple[str, str], ...] = (("question", "int"), ("row", "int"), ("flag", "int"), ("item", "int"),
                                        ("kind", "int"), ("holds", "int"))
NO_ROW = -1
TOO_MANY = -2


def _fields(slot: int) -> tuple[str, str, str]:
    return "lotItemId%02d" % slot, "lotItemCategory%02d" % slot, "getItemFlagId%02d" % slot


def slots(columns: Sequence[str]) -> list[int]:
    """The places of a lot whose item and kind are among a table's columns."""
    return [n for n in range(1, SLOTS + 1) if set(_fields(n)[:2]) <= set(columns)]


def has_flags(columns: Sequence[str]) -> bool:
    """Whether a table has the rows' flag, or that of one of its places."""
    return ROW_FLAG in columns or any(_fields(n)[2] in columns for n in slots(columns))


@dataclass(frozen=True)
class Place:
    row: int
    item: int
    kind: int
    own: int                      # the place's own flag; 0: none, or not read
    whole: int                    # the row's


def places(columns: Sequence[str], rows: Sequence[tuple]) -> list[Place]:
    """Every place that holds an item."""
    at = {c: k for k, c in enumerate(columns)}
    whole = at.get(ROW_FLAG)
    use = [tuple(at.get(f) for f in _fields(n)) for n in slots(columns)]
    out = []
    for r in rows:
        for item, kind, own in use:
            if r[item] > 0 and r[kind] > 0:
                out.append(Place(r[at["id"]], r[item], r[kind], 0 if own is None else max(r[own], 0),
                                 0 if whole is None else max(r[whole], 0)))
    return out


def of_kind(found: Sequence[Place]) -> dict[int, set[int]]:
    """The items' numbers by kind."""
    out: dict[int, set[int]] = {}
    for p in found:
        out.setdefault(p.kind, set()).add(p.item)
    return out


def answer(found: Sequence[Place], questions: Sequence[Mapping], names: Mapping[int, Mapping[int, str]],
           words_of) -> list[tuple]:
    """COLUMNS' rows, by question. `names` has the names of the kinds whose set was borne out."""
    by_flag: dict[int, list[Place]] = {}
    by_item: dict[int, list[Place]] = {}
    for p in found:
        for flag in {p.own, p.whole} - {0}:
            by_flag.setdefault(flag, []).append(p)
        by_item.setdefault(p.item, []).append(p)
    words = {(p.kind, p.item): set(words_of(names[p.kind][p.item])) for p in found if p.item in names.get(p.kind, {})}
    out: list[tuple] = []
    for j, q in enumerate(questions):
        asked = {x for w in q["words"] for x in words_of(w)}
        flag, item = q.get("flag"), q.get("item")
        if flag is None and item is None:
            held = {k for k, w in words.items() if asked <= w}
            if 0 < len(held) <= MOST_FOUND:
                out += [(j, p.row, p.own or p.whole, p.item, p.kind, 1) for p in found if (p.kind, p.item) in held]
            else:
                out.append((j, NO_ROW, 0, 0, 0, TOO_MANY if held else 0))
            continue
        picked = by_flag.get(flag, []) if flag is not None else by_item.get(item, [])
        for p in picked:
            holds = int(asked <= words[p.kind, p.item]) if (p.kind, p.item) in words else -1
            out.append((j, p.row, flag if flag is not None else p.own or p.whole, p.item, p.kind, holds))
        if not picked:
            out.append((j, NO_ROW, flag or 0, item or 0, 0, -1))
    return list(dict.fromkeys(out))


def told(rows: Sequence[tuple], questions: int) -> dict[str, int]:
    """What the log says of the answers: numbers of questions. A question is answered yes when one of its places is."""
    best: dict[int, int] = {}
    for r in rows:
        best[r[0]] = max(best.get(r[0], r[5]), r[5])
    yes, no, without, many = (sum(1 for v in best.values() if v == x) for x in (1, 0, -1, TOO_MANY))
    return {"asked": questions, "yes": yes, "no": no, "without": without, "many": many,
            "nowhere": sum(1 for r in rows if r[1] == NO_ROW and r[5] == -1),
            "lots": len({r[1] for r in rows if r[1] != NO_ROW})}
