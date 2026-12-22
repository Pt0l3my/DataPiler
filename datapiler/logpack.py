"""Save logs on the Terminal tab (settled S104): DataPiler's logs in one small 7z file, to send to whoever helps.

Inside: DataPiler's own log, its older parts included, the newest first up to a limit; the last update's log; each job's
own log; and `about.txt`, a page of numbers and states made at that moment. The logs are masked as they are written. The
owner's rules for copying lines (DP18) hold here too: a line that holds one of the game's names, or a path, an address
or the user's or the PC's name, is not copied. Its time and source stay, so a gap can be seen for what it is."""

from __future__ import annotations

import os
import re
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from . import paths as paths_mod, sevenzip

MAX_MAIN = 4_000_000            # bytes of DataPiler's own log, the newest
MAX_JOBS = 4_000_000            # bytes of the jobs' logs, the newest job first
MAX_JOB_FILES = 200
MAX_LINE = 4_000                # letters: a line of DataPiler's is far shorter
LINE_RX = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}  [A-Z]{4,5} {2,3}[a-z]{2,8} +)(.*)", re.S)
OLDER_RX = re.compile(r"datapiler\.log(?:\.(\d{1,3}))?")
UPDATE = "update.log"           # update-helper.py's
GAME, OWNER = "3", "4"          # the guard's numbers for the two checks
WHY = {GAME: "(left out: it holds a name the text database holds)",
       OWNER: "(left out: it holds a path, a name or an address)"}

Check = Callable[[str], "str | None"]       # why a line may not be copied: GAME, OWNER or None


@dataclass(frozen=True)
class Pack:
    name: str                   # datapiler-logs-20261222-185012.7z
    data: bytes
    files: int
    lines: int
    left_out: dict[str, int]    # by the check
    cut: bool                   # older lines or logs stayed out for their size


def file_name(at: float) -> str:
    return "datapiler-logs-" + time.strftime("%Y%m%d-%H%M%S", time.localtime(at))


class _Cleaner:
    def __init__(self, check: Check):
        self.check = check
        self.known: dict[str, str | None] = {}      # many lines say the same but for their time
        self.lines = 0
        self.left = {GAME: 0, OWNER: 0}

    def clean(self, text: str, spaced: bool = False) -> str:
        """`spaced`: an empty line stays, uncounted."""
        out = []
        for line in text.splitlines():
            if not line.strip():
                out += [""] if spaced else []
                continue
            m = LINE_RX.fullmatch(line)
            head, said = m.groups() if m else ("", line)
            if len(said) > MAX_LINE:
                said = said[:MAX_LINE] + " (cut)"
            why = self.known.get(said, "")
            if why == "":
                why = self.known[said] = self.check(said)
            self.lines += 1
            if why is not None:
                self.left[why] += 1
                said = WHY[why]
            out.append(head + said)
        return "\n".join(out) + ("\n" if out else "")


def _tail(path: Path, most: int) -> tuple[str, bool]:
    """The end of a file as text, from a line's start, and whether its beginning stayed out. "" when it can't be
    read: a log that went away meanwhile is no reason to give nothing."""
    try:
        with open(path, "rb") as f:
            size = f.seek(0, os.SEEK_END)
            f.seek(max(0, size - most))
            data = f.read(most)
    except OSError:
        return "", False
    if size > most:
        data = data.partition(b"\n")[2]
    return data.decode("utf-8", "replace"), size > most


def _main_logs(folder: Path) -> list[Path]:
    """datapiler.log, then its older parts, .1 the newest of them."""
    found = []
    try:
        for e in os.scandir(folder):
            m = OLDER_RX.fullmatch(e.name)
            if m and e.is_file(follow_symlinks=False):
                found.append((int(m.group(1) or 0), Path(e.path)))
    except OSError:
        pass
    return [p for _, p in sorted(found)]


def _job_logs(folder: Path) -> list[Path]:
    """The jobs' logs, the one written last first. A file whose name is no job's stays out."""
    found = []
    try:
        for e in os.scandir(folder):
            if e.name.endswith(".log") and paths_mod.name_ok(e.name[:-4]) and e.is_file(follow_symlinks=False):
                found.append((-e.stat().st_mtime, e.name, Path(e.path)))
    except OSError:
        pass
    return [p for _, _, p in sorted(found)]


def _take(files: Iterable[Path], most: int) -> tuple[list[tuple[Path, str]], bool]:
    out, left, cut = [], most, False
    for p in files:
        if left <= 0:
            return out, True
        text, short = _tail(p, left)
        cut = cut or short
        left -= len(text.encode("utf-8"))
        if text:
            out.append((p, text))
    return out, cut


def job_log(p: paths_mod.Paths, job_id: str, check: Check) -> str:
    """One job's own log, cleaned as the others are, for its pack (settled S109). "" when there is none."""
    if not paths_mod.name_ok(job_id):
        return ""
    return _Cleaner(check).clean(_tail(p.job_logs / (job_id + ".log"), MAX_JOBS)[0])


def make(p: paths_mod.Paths, about: Iterable[str], check: Check, *, at: float) -> Pack:
    """Raises sevenzip.PackError or OSError. Nothing stays in the workspace: the page saves the file."""
    cleaner = _Cleaner(check)
    main, cut_main = _take(_main_logs(p.logs), MAX_MAIN)
    each = _job_logs(p.job_logs)
    taken, cut_jobs = _take(each[:MAX_JOB_FILES], MAX_JOBS)
    texts = [("logs/" + q.name, cleaner.clean(t)) for q, t in main]
    texts += [("logs/" + q.name, cleaner.clean(t)) for q, t in _take([p.logs / UPDATE], MAX_JOBS)[0]]
    texts += [("logs/jobs/" + q.name, cleaner.clean(t)) for q, t in taken]
    cut = cut_main or cut_jobs or len(each) > MAX_JOB_FILES
    lines, left = cleaner.lines, dict(cleaner.left)
    page = cleaner.clean("\n".join(about), spaced=True)
    page += "\nLines in the logs: %d, left out %d for a name of the game's and %d for a path, a name or an address%s.\n" % (
        lines, left[GAME], left[OWNER], "; older lines stayed out for their size" if cut else "")
    texts.insert(0, ("about.txt", page))
    name = file_name(at)
    p.workspace.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".logs-", dir=p.workspace) as work:
        entries = []
        for i, (arc, text) in enumerate(texts):
            src = Path(work) / ("%d.txt" % i)
            src.write_text(text, encoding="utf-8", newline="\n")
            entries.append(("%s/%s" % (name, arc), src))
        parts = sevenzip.write(entries, Path(work) / "out", name)
        if len(parts) != 1:
            raise sevenzip.PackError("larger than one part")
        data = parts[0].read_bytes()
    return Pack(name + ".7z", data, len(texts), lines, left, cut)
