"""Fetch one pull request's tree from the hub: bytes only.

    python -m cbench.fetch --adapter A --hub local:DIR|hf:OWNER --pr N --sha S --out DIR

The pull request must hold exactly one ``submissions/<hf_user>/<submission_id>/`` folder and nothing else. The only
content read is submission.json, to ask the adapter which files or folders it lists and to see whether all are there.
Exit 0: fetched. Exit 2: refused (limits, links, layout, bad hub answer). Exit 3: incomplete, waiting.
The limits (files, bytes in all, bytes per file) are the adapter's. A refused tree is removed again.
"""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

from . import common
from .common import Incomplete, Refused
from .hub import HubError


def walk(root: Path) -> tuple[int, int]:
    """Count files and bytes under root; refuse links, non-regular files and over-limit trees."""
    lim = common.adapter().limits
    n_files, total = 0, 0
    for path, rel in common.walk_files(root):
        if path.is_symlink():
            raise Refused(f"link refused: {common.clean_text(rel, 120)}")
        if not path.is_file():
            raise Refused(f"not a regular file: {common.clean_text(rel, 120)}")
        size = path.stat().st_size
        if size > lim.max_file_bytes:
            raise Refused(f"file over {lim.max_file_bytes // 1_000_000} MB: {common.clean_text(rel, 120)}")
        n_files += 1
        total += size
        if n_files > lim.max_files:
            raise Refused(f"more than {lim.max_files:,} files")
        if total > lim.max_tree_bytes:
            raise Refused(f"more than {lim.max_tree_bytes // 1_000_000:,} MB")
    return n_files, total


def submission_dir(root: Path) -> Path:
    tops = sorted(p.name for p in root.iterdir())
    if tops != ["submissions"] or (root / "submissions").is_symlink() or not (root / "submissions").is_dir():
        raise Refused(f"top level must hold only submissions/, found {[common.clean_text(t, 40) for t in tops[:5]]}")
    users = list((root / "submissions").iterdir())
    if len(users) != 1 or users[0].is_symlink() or not users[0].is_dir() or not common.user_ok(users[0].name):
        raise Refused("expected exactly one submitter folder under submissions/")
    subs = list(users[0].iterdir())
    if len(subs) != 1 or subs[0].is_symlink() or not subs[0].is_dir() or not common.submission_id_ok(subs[0].name):
        raise Refused("expected exactly one submission folder under the submitter")
    return subs[0]


def fetch(hub, pr: int, sha: str, out: Path) -> dict:
    """Download the pull request into ``out`` (must be empty or missing). Returns a summary.

    Raises Refused (the folder is removed again) or Incomplete (the files stay, nothing is judged yet)."""
    out = Path(out)
    if out.exists() and any(out.iterdir()):
        raise Refused("output folder is not empty")
    out.mkdir(parents=True, exist_ok=True)
    try:
        return _fetch_into(hub, pr, sha, out)
    except Refused:
        shutil.rmtree(out, ignore_errors=True)
        raise


def _fetch_into(hub, pr: int, sha: str, out: Path) -> dict:
    try:
        hub.download_pr(common.INBOX, pr, sha, out)     # HubError, sha mismatch, missing pull request
    except HubError as e:  # the submission is at fault; a network error is not, it stops the job and is tried again
        raise Refused(f"download refused: {common.clean_text(e, 200)}") from e
    n_files, total = walk(out)
    sub = submission_dir(out)
    if not (sub / "submission.json").exists():
        raise Incomplete("submission.json not in the pull request yet")
    meta = common.read_json_file(sub / "submission.json")
    if not isinstance(meta, dict):
        raise Refused("submission.json is not an object")
    listed = common.adapter().listed_units(meta)
    if not isinstance(listed, list) or not all(common.rel_ok(r) for r in listed):
        raise Refused("submission.json lists a path with a bad name")
    missing = [r for r in listed if not (sub / r).exists()]
    summary = {"submission": sub.relative_to(out).as_posix(), "files": n_files, "bytes": total,
               "listed": len(listed), "missing": missing[:50], "n_missing": len(missing)}
    if missing:
        raise Incomplete(f"{len(missing)} of {len(listed)} listed parts not in the pull request yet")
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--adapter", default=None)
    ap.add_argument("--hub", required=True)
    ap.add_argument("--pr", type=int, required=True)
    ap.add_argument("--sha", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    common.use(a.adapter)
    try:
        summary = fetch(common.make_hub(a.hub), a.pr, a.sha, Path(a.out))
    except Incomplete as e:
        print(json.dumps({"status": "incomplete", "note": str(e)}))
        return common.EXIT_INCOMPLETE
    except Refused as e:
        print(json.dumps({"status": "refused", "note": str(e)}))
        return common.EXIT_REFUSED
    print(json.dumps({"status": "ok", **summary}, sort_keys=True))
    return common.EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
