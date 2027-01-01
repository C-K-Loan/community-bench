"""A maintainer approves or rejects a pending submission. Run by hand, by a person.

    python -m cbench.approve --adapter A --hub hf:OWNER|local:DIR --pr N --by NAME [--own-runs]
    python -m cbench.approve --adapter A --hub hf:OWNER|local:DIR --pr N --by NAME --reject "REASON" [--secret]

approve: the report stored for the pull request must be a pass at the pull request's current commit. The commit is
downloaded again, and every file is hashed and compared with the report: nothing more, nothing less, nothing changed.
Only then the submission folder is copied to runs:submissions/<user>/<id>/, and the board entry becomes approved with
its trace_path. --by must be one of the adapter's maintainers. The author cannot approve their own submission unless
--own-runs is given; that is recorded in the board's changes and on the entry (own_runs), so the board can show it.
reject: the pending entry is removed, a line goes into changes, the pull request is commented and closed.
--secret: the rejection is for a leaked key or private data: the files of the pull request are removed as well.
"""
from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from . import common, fetch
from .common import Refused, clean_text
from .prepublish import index_rows


def _meta(hub, pr: int) -> dict:
    meta = next((p for p in hub.list_prs(common.INBOX) if p["num"] == pr), None)
    if meta is None:
        raise Refused(f"no pull request {pr}")
    return meta


def approve(hub, pr: int, by: str, *, own_runs: bool, tmp_dir: Path, now: str | None = None, allow_fewer: bool = False) -> dict:
    a = common.adapter()
    now = now or common.utc_now()
    if by.lower() not in [m.lower() for m in a.maintainers]:
        raise Refused(f"{by} is not a maintainer of this board")
    meta = _meta(hub, pr)
    if meta["status"] != "open":
        raise Refused(f"pull request {pr} is {meta['status']}")
    raw = hub.read(common.BOARD_REPO, f"reports/{pr}.json")
    if raw is None:
        raise Refused("no verifier report stored for this pull request")
    try:
        rep = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise Refused("stored report is not valid JSON") from e
    if common.report_errors(rep):
        raise Refused("stored report fails the strict schema")
    if rep["pr"] != pr or rep["sha"] != meta["sha"]:
        raise Refused("stored report is for another commit; wait for the new verification")
    if rep["verdict"] != "pass":
        raise Refused(f"stored report verdict is {rep['verdict']}, not pass")
    author = rep["author"]
    if meta["author"] != author:
        raise Refused("stored report author differs from the pull request author")
    if by.lower() == author.lower() and not own_runs:
        raise Refused("the author cannot approve their own submission (--own-runs records that it was done)")
    if own_runs and by.lower() != author.lower():
        raise Refused("--own-runs is only for a maintainer's own submission")
    board = common.read_board(hub)
    entry_id = f"{author}/{rep['submission_id']}"
    entry = next((e for e in board["entries"] if e["id"] == entry_id), None)
    if entry is None or entry["status"] != "pending" or entry["pr"] != pr:
        raise Refused("no pending board entry for this pull request")
    dl = tmp_dir / "download"
    try:
        hub.download_pr(common.INBOX, pr, meta["sha"], dl)
        fetch.walk(dl)
    except Refused:
        raise
    except Exception as e:
        raise Refused(f"download refused: {clean_text(e, 160)}") from e
    sub = fetch.submission_dir(dl)
    if sub.parent.name != author or sub.name != rep["submission_id"]:
        raise Refused("downloaded submission folder differs from the report")
    have = common.tree_hashes(sub)
    odd = a.files_differ(rep, have)
    if odd:
        raise Refused(f"files differ from the verified report ({len(odd)}), first: {clean_text(odd[0], 100)}")
    rel_root = f"submissions/{author}/{rep['submission_id']}"
    files = {f"{rel_root}/{rel}": sub / rel for rel in have}
    tmp_dir.mkdir(parents=True, exist_ok=True)
    index = tmp_dir / "index.jsonl"  # the table of the dataset

    def add_rows() -> list[dict]:
        rev = hub.head(common.RUNS)
        old = index_rows(hub, rev)
        rows = [r for r in old if not r["path"].startswith(rel_root + "/")]  # a second try replaces its own rows
        why = a.already_in(rep, rows)
        if why:
            raise Refused(why)
        new = a.index_rows(rep, sub, rel_root, now)
        if any(not str(r.get("path", "")).startswith(rel_root + "/") for r in new):
            raise RuntimeError("adapter wrote an index row outside the submission")
        if len(rows) + len(new) < len(old) and not allow_fewer:
            raise Refused(f"the index would shrink from {len(old)} to {len(rows) + len(new)} rows; not written (--allow-fewer)")
        index.write_bytes(b"".join(json.dumps(r, sort_keys=True).encode() + b"\n" for r in rows + new))
        hub.commit(common.RUNS, {**files, "index.jsonl": index}, f"approve {entry_id} (pull request {pr})", parent=rev)
        return new

    new = common.retry_moved(add_rows)

    def mark() -> None:
        rev = hub.head(common.BOARD_REPO)
        board = common.read_board(hub, rev)
        entry = next((e for e in board["entries"] if e["id"] == entry_id), None)
        if entry is None or entry["status"] != "pending" or entry["pr"] != pr:
            raise Refused("the pending board entry changed during the approval; approve again")
        entry["status"] = "approved"
        entry["approved_at"] = now
        entry["approved_by"] = by
        entry["trace_path"] = rel_root
        a.on_approve(entry, rep, sub, new, own_runs=own_runs)
        common.add_change(board, f"approved {entry_id} by {by}" + (" (own runs)" if own_runs else ""))
        common.write_board(hub, board, f"approved: {entry_id}", tmp_dir / "board", parent=rev, allow_fewer=allow_fewer)

    common.retry_moved(mark)
    try:  # the rows and the entry are stored: a close that fails must not make the approval look failed
        hub.close_pr(common.INBOX, pr, clean_text(f"accepted by {by} at {meta['sha'][:12]}: the files are in the dataset, the entry is on the board", 200))
        closed = True
    except Exception:
        closed = False
    return {"action": "approved", "id": entry_id, "pr": pr, "trace_path": rel_root, "own_runs": own_runs, "pr_closed": closed}


def reject(hub, pr: int, by: str, reason: str, *, tmp_dir: Path, now: str | None = None, secret: bool = False) -> dict:
    if by.lower() not in [m.lower() for m in common.adapter().maintainers]:
        raise Refused(f"{by} is not a maintainer of this board")
    reason = clean_text(reason, 200).strip()
    if not reason:
        raise Refused("a rejection needs a reason")
    is_open = any(p["num"] == pr and p["status"] == "open" for p in hub.list_prs(common.INBOX))

    def remove() -> list[str]:
        rev = hub.head(common.BOARD_REPO)
        board = common.read_board(hub, rev)
        if any(e["pr"] == pr and e["status"] == "approved" for e in board["entries"]):
            raise Refused(f"pull request {pr} is approved; use --close to close it, an approved entry is not rejected here")
        gone = [e["id"] for e in board["entries"] if e["pr"] == pr and e["status"] == "pending"]
        if not is_open and not gone:
            raise Refused(f"pull request {pr} is not open and has no pending entry")
        board["entries"] = [e for e in board["entries"] if not (e["pr"] == pr and e["status"] == "pending")]
        common.add_change(board, f"rejected pull request {pr} by {by}: {reason}")
        common.write_board(hub, board, f"rejected: pull request {pr}", tmp_dir / "board", parent=rev)
        return gone

    gone = common.retry_moved(remove)
    wiped = False
    if is_open:
        hub.comment(common.INBOX, pr, f"rejected by {by}: {reason}")
        if secret:
            wiped = bool(hub.delete_pr_files(common.INBOX, pr, reason))
        else:
            hub.close_pr(common.INBOX, pr, reason)
    out = {"action": "rejected", "pr": pr, "removed": gone, "files_removed": bool(secret and is_open and wiped)}
    if secret and is_open and not wiped:
        out["note"] = "the files are out of the head of the pull request, but its earlier commit stays readable on the Hub: the key must be replaced, and the pull request removed by Hugging Face"
    return out


def close_approved(hub, pr: int) -> dict:
    """The approval is stored but closing the pull request failed then: close it now, nothing else."""
    board = common.read_board(hub)
    if not any(e["pr"] == pr and e["status"] == "approved" for e in board["entries"]):
        raise Refused(f"pull request {pr} has no approved entry")
    hub.close_pr(common.INBOX, pr, "accepted: the files are in the dataset, the entry is on the board")
    return {"action": "closed", "pr": pr}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--adapter", default=None)
    ap.add_argument("--hub", required=True)
    ap.add_argument("--pr", type=int, required=True)
    ap.add_argument("--by", required=True)
    ap.add_argument("--own-runs", action="store_true")
    ap.add_argument("--reject", default=None, metavar="REASON")
    ap.add_argument("--secret", action="store_true", help="with --reject: also remove the files of the pull request")
    ap.add_argument("--close", action="store_true", help="only close the pull request of an entry that is approved already")
    ap.add_argument("--allow-fewer", action="store_true", help="allow the index or the approved entries to get fewer")
    a = ap.parse_args(argv)
    common.use(a.adapter)
    try:
        hub = common.make_hub(a.hub)
        with common.board_lock(), tempfile.TemporaryDirectory(prefix="cbench-approve-") as tmp:
            if a.close:
                result = close_approved(hub, a.pr)
            elif a.reject is not None:
                result = reject(hub, a.pr, a.by, a.reject, tmp_dir=Path(tmp), secret=a.secret)
            else:
                result = approve(hub, a.pr, a.by, own_runs=a.own_runs, tmp_dir=Path(tmp), allow_fewer=a.allow_fewer)
    except Refused as e:
        print(json.dumps({"status": "refused", "note": str(e)}))
        return common.EXIT_REFUSED
    print(json.dumps({"status": "ok", **result}, sort_keys=True))
    return common.EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
