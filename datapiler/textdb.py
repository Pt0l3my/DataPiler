"""The local text database, `workspace/textdb.sqlite` (design 0001 §2 and §6, build plan §4.9).

It holds the texts of Smithbox's text exports, which may be game text: it stays in the workspace and never leaves the
PC. They come from Smithbox's exports or, since S101, from the game itself through EldenNet's devkit (`SOURCES`). Its
texts serve two ends only: `join_names` (the names, for workspace files) and the guard's check 3, which keeps
every one of them out of share files and shared log lines. Nothing here logs or returns a text but `names()`, and
`take()`, which hands an import's rows to the Deleted bin in the workspace (DP22).

Check 3 compares a string with the texts twice: case-folded as it is, and in a normalised form (`normalise`: accents
dropped, case-folded, and every run of spaces, `_`, `-` and other signs one space), against the texts normalised the
same way. So a name written as a table name or a job id (`white_mask_varre`, `ser-ostrel-vane`) is a text still.

Smithbox's text export (ER08 §4.2): `{Name, SourceContainer, SourceCategory, FmgWrappers: [{Name, ID, Fmg: {Name,
Entries: [{ID, Text}], Version, BigEndian, Unicode}}]}`; `SourceContainer` is missing from older exports."""

from __future__ import annotations

import re
import sqlite3
import threading
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Mapping

from . import events, logbook

# Which wrappers of which containers hold each text set: "character_names" -> ((container, wrapper id), ...).
# ER01's leads (EldenNet's research, §8.2; build plan §10, P3; settled S22): the item containers hold the character
# names in the wrappers 18, 328 and 428 (the base game and the expansion's two layers) and the place names in 19, 329
# and 429. S97 (0.2.40): the weapon names in 11 and the armour names in 12, ER01's leads for the base game, and in 321
# and 421, 322 and 422 by the pattern the character and place names follow (310 and 410 above the base game's), for
# EldenNet's gear names (its game data's gap 3); job en-0041 checks them. They are leads, not facts: join_names uses a set only once at least half (VERIFY_SHARE) of the
# non-negative name numbers of the rows it joins resolve in it, with the owner's own data, and fails with the reason
# otherwise; the share file's provenance records the share that resolved. The live container and the newest layer
# come first, as the game reads them, so the first text for an id is the one the game shows.
LEAD_CONTAINERS = ("item_dlc02", "item_dlc01", "item")
LEADS: dict[str, tuple[int, ...]] = {
    "character_names": (428, 328, 18),
    "place_names": (429, 329, 19),
    "weapon_names": (421, 321, 11),
    "protector_names": (422, 322, 12),
    "area_names": (468, 368, 200),
    # S121 (0.2.63, DP47): the names of goods, talismans and ashes of war, for check_items alone (jobs.TEXTS has no such
    # set): the base game's tables and the expansion's by the same pattern, checked as every set's.
    "goods_names": (420, 320, 10),
    "accessory_names": (423, 323, 13),
    "gem_names": (445, 345, 35),
}
# S117 (0.2.58, DP42): the names of the areas the graces are sorted into. BonfireWarpSubCategoryParam gives each a text
# number, and en-0064 found the 55 to be 241300 to 241354. That they stand among the menus' texts is a lead (200, and
# 368 and 468 by the pattern the menus' other tables follow), checked as every set's; the tables of the place names
# come after them, should they stand there. The menus' table holds their every word, so the set is these numbers alone:
# nothing else in it can be asked about, joined or written.
MENU_CONTAINERS = ("menu_dlc02", "menu_dlc01", "menu")
IN_CONTAINERS: dict[str, tuple[str, ...]] = {"area_names": MENU_CONTAINERS}     # LEAD_CONTAINERS for every other set
WITHIN: dict[str, tuple[int, int]] = {"area_names": (241300, 241354)}           # the first and the last number of a set
VERIFY_SHARE = 0.5
TEXT_SETS: dict[str, tuple[tuple[str, int], ...]] = {
    name: tuple((c, w) for c in IN_CONTAINERS.get(name, LEAD_CONTAINERS) for w in wrappers)
    for name, wrappers in LEADS.items()
}
TEXT_SETS["area_names"] += TEXT_SETS["place_names"]
# Our own names for the layers of each set, in LEADS's order (the newest first), as Smithbox 2.2.6's File List groups
# them (Base, DLC 1, DLC 2); the expansion's layers are the first two.
LAYER_NAMES = ("DLC 2", "DLC 1", "base game")
EXPANSION_LAYERS = 2

# Texts the game keeps in its unused entries: never a name, and never a text for check 3 (S40). FACT on the owner's
# export of 2026-11-08: the item container's unused entries read "[ERROR]". Compared exactly, after strip().
PLACEHOLDERS = frozenset({"[ERROR]"})

# Where an import came from (S101): Smithbox's text export, or the game's files read through EldenNet's devkit
SMITHBOX, GAME = SOURCES = ("smithbox", "game")


def within(text_set: str) -> tuple[int, int]:
    """The first and the last number a text set may hold; every number for a set that is whole tables."""
    return WITHIN.get(text_set, (-2 ** 63, 2 ** 63 - 1))


def is_placeholder(text: str) -> bool:
    return text.strip() in PLACEHOLDERS


def kept_texts(tables: Mapping[int, Iterable[tuple[int, str | None]]]) -> tuple[dict[int, dict[int, str]], int]:
    """What the text database keeps of a reading's tables, as import_export keeps an export's: no empty text and no
    placeholder (S40). ({table: {number: text}}, the placeholders left out)."""
    out: dict[int, dict[int, str]] = {}
    skipped = 0
    for table, numbers in tables.items():
        kept = out.setdefault(int(table), {})
        for number, text in numbers:
            if text is None or not text.strip():
                continue
            if is_placeholder(text):
                skipped += 1
                continue
            kept[int(number)] = text
    return out, skipped


_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS imports (container TEXT NOT NULL, language TEXT NOT NULL, wrappers INTEGER NOT NULL,"
    " entries INTEGER NOT NULL, sha256 TEXT NOT NULL, at REAL NOT NULL, skipped INTEGER NOT NULL DEFAULT 0,"
    " source TEXT NOT NULL DEFAULT 'smithbox',"
    " PRIMARY KEY (container, language))",
    "CREATE TABLE IF NOT EXISTS entries (container TEXT NOT NULL, language TEXT NOT NULL, wrapper_id INTEGER NOT NULL,"
    " wrapper_name TEXT NOT NULL, entry_id INTEGER NOT NULL, text TEXT NOT NULL,"
    " PRIMARY KEY (container, language, wrapper_id, wrapper_name, entry_id))",
)
_SEP = "\x00"
_APART_RX = re.compile(r"[\W_]+")
_LETTERS_RX = re.compile(r"[^\W\d_]+")


def normalise(s: str) -> str:
    """A string as check 3 also compares it: decomposed (NFKD) with its combining marks dropped, case-folded, and each
    run of characters other than letters and digits (spaces, `_`, `-`, punctuation) turned into one space, without
    spaces at either end. "White Mask Varré" and `white_mask_varre` both become "white mask varre"."""
    t = "".join(c for c in unicodedata.normalize("NFKD", s.casefold()) if not unicodedata.combining(c))
    return _APART_RX.sub(" ", t.casefold()).strip()


def words_of(s: str) -> list[str]:
    """A string's words as check_names compares them (DP38): its runs of letters, without accents or case, split at
    anything that is no letter (a space, a sign, a digit)."""
    t = "".join(c for c in unicodedata.normalize("NFKD", s.casefold()) if not unicodedata.combining(c))
    return _LETTERS_RX.findall(t.casefold())


@dataclass(frozen=True)
class ImportResult:
    container: str
    language: str
    wrappers: int
    entries: int
    skipped: int = 0              # placeholder texts left out (S40)


class _Index:
    """The case-folded texts: a set for equality, one joined string for "contained in a text", and the texts of 4 or
    more characters by their first four characters for "contains a text"."""

    def __init__(self, texts: list[str]):
        folded = [t.casefold() for t in texts]
        self.exact = set(folded)
        self.joined = _SEP + _SEP.join(folded) + _SEP
        self.by_four: dict[str, list[str]] = {}
        for t in set(folded):
            if len(t) >= 4:
                self.by_four.setdefault(t[:4], []).append(t)
        for lst in self.by_four.values():
            lst.sort(key=len)

    def contains_text(self, hay: str) -> bool:
        get = self.by_four.get
        for i in range(len(hay) - 3):
            cands = get(hay[i:i + 4])
            if cands:
                for t in cands:
                    if hay.startswith(t, i):
                        return True
        return False


def _hit(idx: _Index, t: str) -> bool:
    """Check 3's three comparisons of one prepared string with one index."""
    if t in idx.exact:
        return True
    if len(t) >= 4 and t in idx.joined:
        return True
    return idx.contains_text(t)


class TextDB:
    def __init__(self, path: Path):
        """sqlite3, one connection behind a lock. Tables imports(container, language, wrappers, entries, sha256, at)
        and entries(container, language, wrapper_id, wrapper_name, entry_id, text), keyed by the first five."""
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db: sqlite3.Connection | None = sqlite3.connect(str(self.path), check_same_thread=False)
        with self._lock:
            for stmt in _SCHEMA:
                self._db.execute(stmt)
            self._migrate()
            self._db.commit()
        self._index: _Index | None = None
        self._nindex: _Index | None = None          # the texts normalised (`normalise`), for check 3

    def _migrate(self) -> None:
        """0.2.0's database: add imports.skipped, then take the placeholder texts out of what it imported (S40), so
        no export has to be made again."""
        db = self._conn()
        cols = {r[1] for r in db.execute("PRAGMA table_info(imports)").fetchall()}
        if "skipped" not in cols:
            db.execute("ALTER TABLE imports ADD COLUMN skipped INTEGER NOT NULL DEFAULT 0")
        if "source" not in cols:                  # S101: every import before 0.2.44 is a Smithbox export
            db.execute("ALTER TABLE imports ADD COLUMN source TEXT NOT NULL DEFAULT 'smithbox'")
        marks = sorted(PLACEHOLDERS)
        qs = ", ".join("?" for _ in marks)
        for container, language, n in db.execute(
                "SELECT container, language, COUNT(*) FROM entries WHERE trim(text) IN (%s) "
                "GROUP BY container, language" % qs, marks).fetchall():
            db.execute("DELETE FROM entries WHERE container = ? AND language = ? AND trim(text) IN (%s)" % qs,
                       [container, language] + marks)
            db.execute("UPDATE imports SET entries = MAX(entries - ?, 0), skipped = skipped + ? "
                       "WHERE container = ? AND language = ?", (int(n), int(n), container, language))

    # ---- writing

    def import_export(self, data: dict, *, container: str, language: str, sha256: str) -> ImportResult:
        """Replace that container's entries for that language. Empty texts and the game's placeholders (S40) are
        skipped. Emits textdb.changed. data has passed inbox.check_export."""
        rows: list[tuple] = []
        wrappers = 0
        skipped = 0
        for w in data.get("FmgWrappers") or []:
            wrappers += 1
            wid = int(w["ID"])
            wname = w.get("Name") if isinstance(w.get("Name"), str) else ""
            for e in (w.get("Fmg") or {}).get("Entries") or []:
                text = e.get("Text")
                if not isinstance(text, str) or not text.strip():
                    continue
                if is_placeholder(text):
                    skipped += 1
                    continue
                rows.append((container, language, wid, wname, int(e["ID"]), text))
        with self._lock:
            kept = self._write(container, language, rows, wrappers=wrappers, sha256=sha256, at=time.time(),
                               skipped=skipped)
            total_containers, total_entries = self._totals()
        events.emit("textdb.changed", containers=total_containers, entries=total_entries)
        return ImportResult(container, language, wrappers, int(kept), skipped)

    def import_tables(self, tables: Mapping[int, Mapping[int, str]], *, container: str, language: str, sha256: str,
                      skipped: int, source: str = GAME) -> ImportResult:
        """S101: replace that container's entries for that language by tables already sifted by `kept_texts`:
        {table: {number: text}}. A table's number is the wrapper id of Smithbox's exports, so every text set finds its
        names as before; it has no wrapper name. Emits textdb.changed."""
        if source not in SOURCES:
            raise ValueError("not a source of imports")
        rows = [(container, language, int(t), "", int(n), text) for t, numbers in tables.items()
                for n, text in numbers.items()]
        with self._lock:
            kept = self._write(container, language, rows, wrappers=len(tables), sha256=sha256, at=time.time(),
                               skipped=skipped, source=source)
            total_containers, total_entries = self._totals()
        events.emit("textdb.changed", containers=total_containers, entries=total_entries)
        return ImportResult(container, language, len(tables), kept, skipped)

    def _write(self, container: str, language: str, rows: list[tuple], *, wrappers: int, sha256: str, at: float,
               skipped: int, source: str = SMITHBOX) -> int:
        """The one write of an import, for import_export, import_tables and put_back (DP22): that container's entries
        for that language replaced by rows, and its record. Under self._lock. Returns the entries kept."""
        db = self._conn()
        with db:
            db.execute("DELETE FROM entries WHERE container = ? AND language = ?", (container, language))
            db.executemany("INSERT OR REPLACE INTO entries VALUES (?, ?, ?, ?, ?, ?)", rows)
            kept = db.execute("SELECT COUNT(*) FROM entries WHERE container = ? AND language = ?",
                              (container, language)).fetchone()[0]
            db.execute("INSERT OR REPLACE INTO imports (container, language, wrappers, entries, sha256, at, "
                       "skipped, source) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       (container, language, wrappers, kept, sha256, at, skipped, source))
        self._index = None
        self._nindex = None
        return int(kept)

    def take(self, container: str, language: str, keep: Callable[[dict], object]) -> object | None:
        """DP22: take one import out, as remove() does, after keep(dump) has kept it (the Deleted bin); keep's answer,
        or None when there is no such import. dump is {"record": {"wrappers", "entries", "sha256", "at",
        "skipped", "source"}, "rows": [[wrapper_id, wrapper_name, entry_id, text], ...]}: all put_back needs to put it back as
        it was. When keep raises, nothing is taken out. Emits textdb.changed."""
        with self._lock:
            db = self._conn()
            rec = db.execute("SELECT wrappers, entries, sha256, at, skipped, source FROM imports WHERE container = ? "
                             "AND language = ?", (container, language)).fetchone()
            if rec is None:
                return None
            rows = db.execute("SELECT wrapper_id, wrapper_name, entry_id, text FROM entries WHERE container = ? AND "
                              "language = ? ORDER BY wrapper_id, wrapper_name, entry_id",
                              (container, language)).fetchall()
            dump = {"record": {"wrappers": int(rec[0]), "entries": int(rec[1]), "sha256": rec[2], "at": float(rec[3]),
                               "skipped": int(rec[4] or 0), "source": rec[5]},
                    "rows": [[int(w), wn, int(i), t] for w, wn, i, t in rows]}
            answer = keep(dump)
            with db:
                db.execute("DELETE FROM imports WHERE container = ? AND language = ?", (container, language))
                db.execute("DELETE FROM entries WHERE container = ? AND language = ?", (container, language))
            self._index = None
            self._nindex = None
            total_containers, total_entries = self._totals()
        events.emit("textdb.changed", containers=total_containers, entries=total_entries)
        return answer

    def put_back(self, container: str, language: str, dump: dict) -> bool:
        """DP22: an import take() kept, back as it was (its rows, its record, its sha256 and its time), through the
        write imports use. False, and nothing written, when the database holds that container in that language now.
        ValueError for a dump not of take's shape. Emits textdb.changed."""
        rec = dump.get("record") if isinstance(dump, dict) else None
        raw = dump.get("rows") if isinstance(dump, dict) else None
        if not isinstance(rec, dict) or not isinstance(raw, list):
            raise ValueError("not an import the Deleted bin kept")

        def whole(v: object) -> bool:
            return isinstance(v, int) and not isinstance(v, bool)

        source = rec.get("source", SMITHBOX)              # none: kept before S101
        if not (source in SOURCES and whole(rec.get("wrappers")) and whole(rec.get("skipped"))
                and isinstance(rec.get("sha256"), str)
                and isinstance(rec.get("at"), (int, float)) and not isinstance(rec.get("at"), bool)):
            raise ValueError("not an import the Deleted bin kept")
        rows = []
        for r in raw:
            if not (isinstance(r, list) and len(r) == 4 and whole(r[0]) and isinstance(r[1], str) and whole(r[2])
                    and isinstance(r[3], str)):
                raise ValueError("not an import the Deleted bin kept")
            rows.append((container, language, r[0], r[1], r[2], r[3]))
        with self._lock:
            if self.has(container, language):
                return False
            self._write(container, language, rows, wrappers=rec["wrappers"], sha256=rec["sha256"],
                        at=float(rec["at"]), skipped=rec["skipped"], source=source)
            total_containers, total_entries = self._totals()
        events.emit("textdb.changed", containers=total_containers, entries=total_entries)
        return True

    def remove(self, container: str, language: str) -> bool:
        """Take one import out: its entries and its record, erased. The export file in workspace/imported/ stays.
        False when there was no such import. Emits textdb.changed. Since DP22 the Imported tab's Remove (S41) goes
        through take() and the Deleted bin instead."""
        with self._lock:
            db = self._conn()
            with db:
                cur = db.execute("DELETE FROM imports WHERE container = ? AND language = ?", (container, language))
                db.execute("DELETE FROM entries WHERE container = ? AND language = ?", (container, language))
            if cur.rowcount <= 0:
                return False
            self._index = None
            self._nindex = None
            total_containers, total_entries = self._totals()
        events.emit("textdb.changed", containers=total_containers, entries=total_entries)
        return True

    # ---- reading

    def _conn(self) -> sqlite3.Connection:
        if self._db is None:
            raise sqlite3.ProgrammingError("the text database is closed")
        return self._db

    def _totals(self) -> tuple[int, int]:
        db = self._conn()
        c = db.execute("SELECT COUNT(*) FROM imports").fetchone()[0]
        e = db.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
        return int(c), int(e)

    def containers(self) -> list[dict]:
        """[{"container", "language", "wrappers", "entries", "skipped", "source", "imported": "YYYY-MM-DD HH:MM"}],
        by container."""
        with self._lock:
            rows = self._conn().execute(
                "SELECT container, language, wrappers, entries, at, skipped, source FROM imports "
                "ORDER BY container, language").fetchall()
        return [{"container": c, "language": lang, "wrappers": int(w), "entries": int(e), "skipped": int(sk or 0),
                 "source": src, "imported": time.strftime("%Y-%m-%d %H:%M", time.localtime(at))}
                for c, lang, w, e, at, sk, src in rows]

    def tables(self, container: str, language: str) -> dict[int, dict[int, str]] | None:
        """Local only, for the comparison with a new reading (S101): one import's texts, {wrapper id: {number:
        text}}; None when there is no such import."""
        with self._lock:
            if not self.has(container, language):
                return None
            rows = self._conn().execute("SELECT wrapper_id, entry_id, text FROM entries WHERE container = ? AND "
                                        "language = ?", (container, language)).fetchall()
        out: dict[int, dict[int, str]] = {}
        for w, i, t in rows:
            out.setdefault(int(w), {})[int(i)] = t
        return out

    def serves(self, container: str, language: str) -> list[dict]:
        """For the Imported tab (S41): each text set this import holds entries of, with its entries per layer
        (LAYER_NAMES), counts only."""
        out = []
        with self._lock:
            db = self._conn()
            for name, wrappers in LEADS.items():
                layers = []
                for label, w in zip(LAYER_NAMES, wrappers):
                    n = db.execute("SELECT COUNT(*) FROM entries WHERE container = ? AND language = ? AND "
                                   "wrapper_id = ? AND entry_id BETWEEN ? AND ?",
                                   (container, language, int(w), *within(name))).fetchone()[0]
                    layers.append({"layer": label, "entries": int(n)})
                if any(x["entries"] for x in layers):
                    out.append({"set": name, "layers": layers})
        return out

    def has(self, container: str, language: str) -> bool:
        with self._lock:
            row = self._conn().execute("SELECT 1 FROM imports WHERE container = ? AND language = ?",
                                       (container, language)).fetchone()
        return row is not None

    def source(self, container: str, language: str) -> str | None:
        """Where that import came from, one of SOURCES; None when there is none."""
        with self._lock:
            row = self._conn().execute("SELECT source FROM imports WHERE container = ? AND language = ?",
                                       (container, language)).fetchone()
        return row[0] if row is not None else None

    def has_source(self, source: str) -> bool:
        with self._lock:
            return self._conn().execute("SELECT 1 FROM imports WHERE source = ?", (source,)).fetchone() is not None

    def _set_rows(self, text_set: str, language: str) -> list[tuple[int, str]]:
        pairs = TEXT_SETS.get(text_set)
        if pairs is None:
            raise KeyError(text_set)
        out: list[tuple[int, str]] = []
        with self._lock:
            db = self._conn()
            for container, wrapper_id in pairs:
                out.extend(db.execute(
                    "SELECT entry_id, text FROM entries WHERE container = ? AND language = ? AND wrapper_id = ? "
                    "AND entry_id BETWEEN ? AND ? ORDER BY entry_id",
                    (container, language, int(wrapper_id), *within(text_set))).fetchall())
        return [(int(i), t) for i, t in out]

    def ids(self, text_set: str, language: str) -> set[int]:
        """The entry ids of a text set that hold a text. KeyError for an unknown set."""
        return {i for i, _ in self._set_rows(text_set, language)}

    def table_size(self, text_set: str, language: str) -> int:
        """How many numbers with a text the game's own tables of a text set hold, for check 6: the set's own, or, for a
        set that is a part of its tables (WITHIN), all of those it has a text in. KeyError for an unknown set."""
        out: set[int] = set()
        with self._lock:
            db = self._conn()
            for c, w in TEXT_SETS[text_set]:
                table = {int(i) for (i,) in db.execute("SELECT entry_id FROM entries WHERE container = ? AND language = ? "
                                                       "AND wrapper_id = ?", (c, language, int(w))).fetchall()}
                lo, hi = within(text_set)
                if any(lo <= i <= hi for i in table):
                    out |= table
        return len(out)

    def standing(self, numbers: set[int], language: str) -> list[tuple[int, int]]:
        """For the log: the tables where these numbers have a text, as (table, how many), the fullest first. Numbers
        only."""
        with self._lock:
            found: dict[int, set[int]] = {}
            for w, i in self._conn().execute("SELECT DISTINCT wrapper_id, entry_id FROM entries WHERE language = ? AND "
                                             "entry_id BETWEEN ? AND ?",
                                             (language, min(numbers, default=0), max(numbers, default=0))).fetchall():
                if int(i) in numbers:
                    found.setdefault(int(w), set()).add(int(i))
        return sorted(((w, len(n)) for w, n in found.items()), key=lambda x: (-x[1], x[0]))

    def wrappers(self, text_set: str) -> list[int]:
        """The wrapper ids of a text set, in TEXT_SETS's order, each once. KeyError for an unknown set."""
        pairs = TEXT_SETS.get(text_set)
        if pairs is None:
            raise KeyError(text_set)
        return list(dict.fromkeys(int(w) for _, w in pairs))

    def layers(self, text_set: str, language: str) -> dict[int, int]:
        """For join_names's `layer` (S43): each entry id of a text set with the earliest layer that holds a text for
        it, 0 the base game, 1 DLC 1, 2 DLC 2 (LEADS's order is the newest first), in any container. Numbers only."""
        pairs = TEXT_SETS.get(text_set)
        if pairs is None:
            raise KeyError(text_set)
        order = list(dict.fromkeys(int(w) for _, w in pairs))     # the set's wrappers, the newest layer first
        n = len(LAYER_NAMES)                                      # and again so in a second family of tables (S117)
        out: dict[int, int] = {}
        with self._lock:
            db = self._conn()
            for container, wrapper_id in pairs:
                layer = min(len(order), n) - 1 - order.index(int(wrapper_id)) % n
                for (i,) in db.execute("SELECT entry_id FROM entries WHERE container = ? AND language = ? AND "
                                       "wrapper_id = ? AND entry_id BETWEEN ? AND ?",
                                       (container, language, int(wrapper_id), *within(text_set))).fetchall():
                    i = int(i)
                    if i not in out or layer < out[i]:
                        out[i] = layer
        return out

    def names(self, text_set: str, language: str) -> dict[int, str]:
        """Local only: for write_local, never for a share file. The first text for an id wins, in TEXT_SETS's
        order (the live container and the newest layer first)."""
        out: dict[int, str] = {}
        for i, t in self._set_rows(text_set, language):
            out.setdefault(i, t)
        return out

    def _check_texts(self) -> list[str]:
        """The texts check 3 compares with (DP18, settled S49): those of the name sets DataPiler uses (TEXT_SETS), the
        only texts it ever writes anywhere; not every text imported, whose ordinary words collide with our own."""
        pairs = sorted({(c, int(w), *within(name)) for name, set_pairs in TEXT_SETS.items() for c, w in set_pairs})
        if not pairs:
            return []
        where = " OR ".join("(container = ? AND wrapper_id = ? AND entry_id BETWEEN ? AND ?)" for _ in pairs)
        args = [x for pair in pairs for x in pair]
        return [t for (t,) in self._conn().execute("SELECT DISTINCT text FROM entries WHERE " + where, args).fetchall()]

    def _idx(self) -> _Index:
        with self._lock:
            if self._index is None:
                self._index = _Index(self._check_texts())
            return self._index

    def _nidx(self) -> _Index:
        """The texts normalised (`normalise`), built when first needed after each import."""
        with self._lock:
            if self._nindex is None:
                self._nindex = _Index([n for n in (normalise(t) for t in self._check_texts()) if n])
            return self._nindex

    def text_hit(self, s: str) -> bool:
        """Check 3 for one string: it equals a text, case-folded; or, at 4 or more characters, it is contained in a
        text; or it contains a text of 4 or more characters. Then the same three in the normalised form, against the
        texts normalised (accents, case and the signs between words aside)."""
        if not isinstance(s, str) or not s:
            return False
        t = s.casefold()
        if _SEP in t:
            if t in self._idx().exact:
                return True
            return any(self.text_hit(part) for part in t.split(_SEP) if part)
        if _hit(self._idx(), t):
            return True
        n = normalise(s)
        return bool(n) and _hit(self._nidx(), n)

    def find_in(self, haystack: str) -> bool:
        """Whether any text of 4 or more characters occurs in haystack, case-folded, or normalised in the haystack
        normalised: an index of texts by their first four characters, probed at each position (for log lines and
        share strings alike)."""
        if not isinstance(haystack, str) or len(haystack) < 4:
            return False
        if self._idx().contains_text(haystack.casefold()):
            return True
        n = normalise(haystack)
        return len(n) >= 4 and self._nidx().contains_text(n)

    def entries(self) -> int:
        with self._lock:
            return self._totals()[1]

    @property
    def closed(self) -> bool:
        return self._db is None

    def close(self) -> None:
        with self._lock:
            db, self._db = self._db, None
            self._index = None
            self._nindex = None
        if db is not None:
            try:
                db.close()
            except sqlite3.Error as e:
                logbook.get("textdb").warn("the text database did not close cleanly: %s", logbook.why(e))
