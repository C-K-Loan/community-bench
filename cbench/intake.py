"""What both runners share: the answer to a submission that was refused or is incomplete, the work folder of one try,
and the removal of what a killed try left behind."""
from __future__ import annotations

import re
import shutil
import signal
import time
from pathlib import Path

from . import common, prepublish

LEFTOVER_AGE = 7200
WORK_RE = re.compile(r"pr-\d+-[0-9a-f]{12}-(\d+)")


class Deadline(BaseException):  # no "except Exception" on the way may swallow it
    pass


def alarm(seconds: int) -> None:
    def out_of_time(*_):
        raise Deadline()
    signal.signal(signal.SIGALRM, out_of_time)
    signal.alarm(seconds)


def answer(hub, pr: int, sha: str, author: str, status: str, note: str, work: Path, **more) -> dict:
    """Refused or incomplete: tell the contributor why, once per commit, and take a gray entry of an older commit off the
    board (it no longer stands for what is in the pull request). If telling is not possible the run has failed."""
    out = {"status": status, "note": note, **more}
    try:
        prepublish.open_pr_at(hub, pr, sha, author)
    except common.Refused:
        return out  # closed or a newer commit: nobody waits for an answer about this one
    prepublish.drop_pending(hub, pr, work / "board")
    text = f"{status} at {sha[:12]}: {common.quoted(note)}"
    if status == "incomplete":
        text += "\n\nPush what is missing; the new commit is checked by itself."
    if prepublish.tell_once(hub, pr, sha, text, work / "told", "told") == "failed":
        out["status"] = "failed"
    return out


def try_dir(work: Path, pr: int, sha: str) -> Path:
    d = Path(work) / f"pr-{pr}-{sha[:12]}-{int(time.time())}"
    d.mkdir(parents=True, exist_ok=False)
    return d


def clean_try(d: Path) -> None:
    """Only the report stays; the submission itself would fill the disk."""
    shutil.rmtree(d / "in", ignore_errors=True)
    shutil.rmtree(d / "out" / "work", ignore_errors=True)
    (d / "submission.tar.gz").unlink(missing_ok=True)


def cleanup_work(work: Path) -> list[str]:
    """Remove the big files of tries that were cut off, only if older than 2 hours."""
    gone, old = [], time.time() - LEFTOVER_AGE
    for d in sorted(work.iterdir()) if work.is_dir() else []:
        m = WORK_RE.fullmatch(d.name)
        if m and int(m[1]) < old and not d.is_symlink() and d.is_dir() and (
                (d / "in").exists() or (d / "submission.tar.gz").exists() or (d / "out" / "work").exists()):
            clean_try(d)
            gone.append(d.name)
    return gone
