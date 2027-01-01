"""Turn one verifier report into a board entry, or a comment. Never opens a submitted file.

    python -m cbench.prepublish --adapter A --hub hf:OWNER|local:DIR --report report.json

verdict pass: one entry with status pending is added (or the pending entry with the same id is replaced) in
results:board.json and board:data/board.json. The report itself is kept at results:reports/<pr>.json for approve.
Then one comment on the pull request says so; results:reports/<pr>.commented keeps the commit it was posted for.
verdict reject or incomplete: a comment on the pull request only; a gray entry of an older commit is removed.
A report that fails the strict schema, or does not belong to the open pull request at its sha, is refused (exit 2).
An approved entry is never replaced here.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

from . import common
from .common import Refused, clean_text
from .hub import LocalHub

COMMENT_LIMIT = 4000
REPORT_LIMIT = 4 * 1024 * 1024
SOURCE_LINE = {
    "rescored": "How the result came about: we scored your answer again ourselves.",
    "claimed": "How the result came about: the pass or fail of each attempt is the one your own run reported. We recomputed "
               "everything the files allow, but not that. The board says so on your row.",
    "sample_rerun": "How the result came about: the pass or fail of each attempt is the one your own run reported; a maintainer "
                    "reruns a random sample before a rank is given. The board shows how many were rerun and how many agreed.",
}


def open_pr_at(hub, pr: int, sha: str, author: str) -> None:
    """The report must be for the open pull request, at the commit it was verified at."""
    meta = next((p for p in hub.list_prs(common.INBOX) if p["num"] == pr), None)
    if meta is None or meta["status"] != "open":
        raise Refused(f"pull request {pr} is not open")
    if meta["sha"] != sha:
        raise Refused("report is for an older commit of the pull request")
    if meta["author"] != author:
        raise Refused("report author differs from the pull request author")


DRY_RUN = ("Hi {user}, your dry run worked. This is the ready-made dummy, so it does not go on the board, and I close it now.\n\n"
           "What just happened: your pull request was found, its files were fetched and checked in a sandbox ({n} checks passed), "
           "and the result came back here. A real submission takes exactly the same way, and then waits on the board "
           "as \"pending approval\".")


def comment_text(rep: dict) -> str:
    text = clean_text(f"verdict {rep['verdict']} at {rep['sha'][:12]} ({rep['verifier_version']})").replace("@", "(at)")
    for c in rep["checks"]:
        if c["status"] in ("fail", "flag"):
            line = f"- {c['status']} {c['id']}: {common.quoted(c['note'])}".replace("@", "(at)")
            if len(text) + 1 + len(line) > COMMENT_LIMIT:  # whole lines only: a cut code span would be open
                break
            text += "\n" + line
    return text


def passed_text(rep: dict) -> str:
    """The answer to a submission that passed. Ids, notes and the name come from the contributor's side: cleaned, no mentions."""
    a = common.adapter()
    own = a.passed_text(rep)
    if own is not None:
        return own[:COMMENT_LIMIT]

    def clean(line: str) -> str:
        return clean_text(line, 400).replace("@", "(at)")

    n_pass = sum(c["status"] == "pass" for c in rep["checks"])
    head = [f"Hi {rep['author']}, your submission passed the check ({n_pass} check{'' if n_pass == 1 else 's'} passed)."]
    head += list(a.passed_lines(rep)) + [SOURCE_LINE[a.verdict_source]]
    flags = [clean(f"- {common.quoted(c['note'])} (check {c['id']})") for c in rep["checks"] if c["status"] == "flag"]
    if flags:
        head.append("Flags (a flag is a note, not a fail; a maintainer reads each one):")
    tail = ["", "Your submission is now on the board as \"pending approval\"" + (f": {a.board_url}" if a.board_url else "."),
            "Next, a maintainer accepts it. You do not have to do anything."]
    head = [clean(line) for line in head]
    shown = len(flags)
    while True:
        more = [f"- and {len(flags) - shown} more, see the check's report"] if shown < len(flags) else []
        text = "\n".join(head + flags[:shown] + more + tail)
        if len(text) <= COMMENT_LIMIT or not shown:
            return text[:COMMENT_LIMIT]
        shown -= 1


def tell_once(hub, pr: int, sha: str, text: str, tmp_dir: Path, mark: str) -> str:
    """One comment per commit, remembered in results:reports/<pr>.<mark>. It never raises."""
    marker = f"reports/{pr}.{mark}"
    try:
        if (hub.read(common.BOARD_REPO, marker) or b"").decode().strip() == sha:
            return "already posted"
    except Exception as e:  # better twice than never
        print(f"pull request {pr}: cannot tell if the answer was posted: {type(e).__name__}", file=sys.stderr)
    try:
        hub.comment(common.INBOX, pr, text)
    except Exception as e:
        print(f"pull request {pr}: the answer was NOT posted: {type(e).__name__}: {clean_text(e, 200)}", file=sys.stderr)
        return "failed"
    try:
        tmp_dir.mkdir(parents=True, exist_ok=True)
        local = tmp_dir / mark
        local.write_text(sha + "\n", encoding="utf-8")
        hub.commit(common.BOARD_REPO, {marker: local}, f"answered pull request {pr} at {sha[:12]}")
    except Exception as e:
        print(f"pull request {pr}: answered, but that was not recorded: {type(e).__name__}", file=sys.stderr)
    return "posted"


def drop_pending(hub, pr: int, tmp_dir: Path) -> None:
    """a gray entry of an earlier commit no longer stands for anything"""
    def step():
        rev = hub.head(common.BOARD_REPO)
        board = common.read_board(hub, rev)
        keep = [e for e in board["entries"] if not (e["pr"] == pr and e["status"] == "pending")]
        if len(keep) < len(board["entries"]):
            board["entries"] = keep
            common.add_change(board, f"pull request {pr}: pending entry removed, the new version did not pass")
            common.write_board(hub, board, f"pending entry of pull request {pr} removed", tmp_dir, parent=rev)

    with common.board_lock():
        common.retry_moved(step)


def index_rows(hub, revision: str | None = None) -> list[dict]:
    """The rows of runs:index.jsonl. A line of ours that cannot be read stops everything: better than losing rows."""
    rows = []
    for line in (hub.read(common.RUNS, "index.jsonl", revision) or b"").splitlines():
        if line.strip():
            try:
                row = json.loads(line)
                if not isinstance(row, dict) or not isinstance(row.get("path"), str):
                    raise ValueError("row without path")
            except ValueError as e:
                raise common.StoredBroken("runs:index.jsonl has a line that cannot be read") from e
            rows.append(row)
    return rows


def prepublish(hub, report_path: Path, tmp_dir: Path, now: str | None = None) -> dict:
    a = common.adapter()
    now = now or common.utc_now()
    rep = common.read_json_file(report_path, limit=REPORT_LIMIT)
    errors = common.report_errors(rep)
    if errors:
        raise Refused("report fails the strict schema: " + clean_text(errors[0], 200))
    open_pr_at(hub, rep["pr"], rep["sha"], rep["author"])
    if rep["verdict"] == "pass" and a.is_dry_run(rep):
        n = sum(c["status"] == "pass" for c in rep["checks"])
        hub.comment(common.INBOX, rep["pr"], (common.adapter().dry_run_text(rep) or DRY_RUN.format(user=rep["author"], n=n)))
        hub.close_pr(common.INBOX, rep["pr"], "dry run finished, not a real entry")
        return {"action": "dry_run", "pr": rep["pr"]}
    if rep["verdict"] in ("reject", "incomplete"):
        drop_pending(hub, rep["pr"], tmp_dir)
        hub.comment(common.INBOX, rep["pr"], comment_text(rep))
        return {"action": "comment", "verdict": rep["verdict"], "pr": rep["pr"]}
    own = f"submissions/{rep['author']}/{rep['submission_id']}/"
    why = a.already_in(rep, [r for r in index_rows(hub) if not r["path"].startswith(own)])
    if why:
        drop_pending(hub, rep["pr"], tmp_dir)
        hub.comment(common.INBOX, rep["pr"], clean_text(f"not accepted at {rep['sha'][:12]}: {why}", 1000).replace("@", "(at)"))
        return {"action": "comment", "verdict": "already in the dataset", "pr": rep["pr"]}
    if rep["fake"] and not isinstance(hub, LocalHub):
        raise Refused("test data never goes on a real board")
    if not a.vouched(rep):
        raise Refused("a pass without files is not published")
    with common.board_lock():
        result = common.retry_moved(lambda: _add_pending(hub, rep, report_path, tmp_dir, now))
    # never raises: the entry is on the board already, a failed comment must not look like a failed check
    return {**result, "comment": tell_once(hub, rep["pr"], rep["sha"], passed_text(rep), tmp_dir, "commented")}


def _add_pending(hub, rep: dict, report_path: Path, tmp_dir: Path, now: str) -> dict:
    rev = hub.head(common.BOARD_REPO)
    board = common.read_board(hub, rev)
    entry_id = f"{rep['author']}/{rep['submission_id']}"
    old = [e for e in board["entries"] if e["id"] == entry_id]
    if any(e["status"] == "approved" for e in old):
        raise Refused("an approved entry with this id exists; it is not replaced here")
    entry = {**common.adapter().pending_entry(rep, now),
             "id": entry_id, "status": "pending", "pr": rep["pr"], "author": rep["author"], "kind": rep["kind"],
             "fake": rep["fake"], "submitted_at": now, "approved_at": None, "approved_by": None, "trace_path": None}
    # a gray entry of the same pull request under another id (the folder was renamed in a new commit) goes too
    board["entries"] = [e for e in board["entries"] if e["id"] != entry_id and not (e["pr"] == rep["pr"] and e["status"] == "pending")] + [entry]
    common.add_change(board, f"pending approval: {entry_id}, {common.adapter().pending_note(rep)}")
    board["updated"] = now
    common.write_board(hub, board, f"pending: {entry_id}", tmp_dir, parent=rev,
                       extra={f"reports/{rep['pr']}.json": report_path})
    return {"action": "pending", "id": entry_id, "pr": rep["pr"]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--adapter", default=None)
    ap.add_argument("--hub", required=True)
    ap.add_argument("--report", required=True)
    a = ap.parse_args(argv)
    common.use(a.adapter)
    try:
        hub = common.make_hub(a.hub)
        with tempfile.TemporaryDirectory(prefix="cbench-prepublish-") as tmp:
            result = prepublish(hub, Path(a.report), Path(tmp))
    except Refused as e:
        print(json.dumps({"status": "refused", "note": str(e)}))
        return common.EXIT_REFUSED
    print(json.dumps({"status": "ok", **result}, sort_keys=True))
    return common.EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
