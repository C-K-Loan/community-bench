"""Verify one fetched submission. No token, no network: run it inside cbench/sandbox.sh.

    python -I -B -m cbench.verify --adapter A --in DIR --out report.json --work DIR --pr N --sha S --author U
        [--allow-fake] [--opt key=value ...]

DIR is the fetch output (submissions/<user>/<id>/ inside). The report is always written, also after a crash: then
verdict is reject and the check id is `verifier_crash`. Verdicts: pass, reject, incomplete.
The body of the check is the adapter's build_report(ctx). The shell here owns what must hold for every benchmark:
the adapter's trusted inputs are checked first (prepare), the report always exists, follows the adapter's strict
schema and the core's bounds, and names pr, sha and author as they were given on the command line, never as a
submitted file says.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

if __package__ in (None, ""):  # started as a file inside the sandbox
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = "cbench"

from . import common, fetch  # noqa: E402
from .common import Refused, clean_text  # noqa: E402


def add(checks: list, check_id: str, status: str, note: str) -> None:
    checks.append({"id": check_id, "status": status, "note": clean_text(note, 300)})


def prelude(ctx) -> tuple[list, Path | None, dict | None]:
    """The first checks of every benchmark: one submission folder, a readable submission.json, author = folder.
    Returns (checks, submission folder or None, submission.json or None). None means: stop, the report is a reject."""
    checks: list[dict] = []
    try:
        sub_dir = fetch.submission_dir(Path(ctx.in_dir))
    except Refused as e:
        add(checks, "layout", "fail", str(e))
        return checks, None, None
    add(checks, "layout", "pass", "one submitter folder, one submission folder, nothing else")
    try:
        sub = common.read_json_file(sub_dir / "submission.json")
    except Refused as e:
        add(checks, "submission_json", "fail", str(e))
        return checks, sub_dir, None
    if not isinstance(sub, dict):
        add(checks, "submission_json", "fail", "submission.json is not an object")
        return checks, sub_dir, None
    add(checks, "submission_json", "pass", "submission.json read")
    user = sub_dir.parent.name
    if user != ctx.author or sub.get("submitter") != user or sub.get("submission_id") != sub_dir.name:
        add(checks, "author_match", "fail", "pull request author, submitter and folder names must be the same")
    else:
        add(checks, "author_match", "pass", "pull request author is the submitter")
    return checks, sub_dir, sub


def core_fields(ctx, *, submission_id: str | None, kind: str, fake: bool, checks: list, incomplete: bool = False) -> dict:
    """The fields every report has. pr, sha and author come from the command line."""
    a = common.adapter()
    failed = any(c["status"] == "fail" for c in checks)
    return {"schema": a.report_schema_id, "verifier_version": a.verifier_version, "pr": ctx.pr, "sha": ctx.sha,
            "author": ctx.author if common.user_ok(ctx.author) else "unknown-author",
            "submission_id": submission_id if common.submission_id_ok(submission_id) else "00000000-unknown",
            "kind": kind, "fake": bool(fake), **_source(a),
            "verdict": "reject" if failed else ("incomplete" if incomplete else "pass"), "checks": checks}


def _source(a) -> dict:
    return {"verdict_source": a.verdict_source} if a.names_verdict_source else {}


def crash_report(ctx, reason, check_id: str = "verifier_crash") -> dict:
    """A reject report that needs no contributor data. Used after a crash and for a report that fails its schema."""
    a = common.adapter()
    sha = ctx.sha if isinstance(ctx.sha, str) and len(ctx.sha) in (40, 64) and all(c in "0123456789abcdef" for c in ctx.sha) else "0" * 40
    pr = ctx.pr if isinstance(ctx.pr, int) and 1 <= ctx.pr <= 1_000_000 else 1
    rep = {**a.empty_report(), "schema": a.report_schema_id, "verifier_version": a.verifier_version, "pr": pr, "sha": sha,
           "author": ctx.author if common.user_ok(getattr(ctx, "author", None)) else "unknown-author",
           "submission_id": "00000000-unknown", "kind": "test", "fake": False, **_source(a),
           "verdict": "reject", "checks": [{"id": check_id, "status": "fail", "note": clean_text(reason, 300)}]}
    if common.report_errors(rep):
        rep["checks"] = [{"id": "verifier_crash", "status": "fail", "note": "crash"}]
    return rep


def finalize(rep: dict, ctx) -> dict:
    """Schema and bounds check of the report itself; pr, sha and author must be the ones asked for. A report that
    fails is turned into a reject."""
    errors = common.report_errors(rep)
    if not errors and (rep["pr"], rep["sha"]) != (ctx.pr, ctx.sha):
        errors = ["the adapter's report names another pull request or commit"]
    if errors:
        return crash_report(ctx, "report_schema: " + "; ".join(clean_text(e, 120) for e in errors[:3]), check_id="report_schema")
    return rep


def write_report(path: Path, rep: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(rep, indent=1, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def parse_opts(pairs: list[str]) -> dict:
    out = {}
    for p in pairs or []:
        k, sep, v = p.partition("=")
        if not sep or not k:
            raise SystemExit(f"--opt needs key=value, got {p!r}")
        out[k] = v
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--adapter", default=None)
    ap.add_argument("--in", dest="in_dir", required=True)
    ap.add_argument("--out", required=True, help="report.json to write")
    ap.add_argument("--work", required=True, help="scratch folder")
    ap.add_argument("--pr", type=int, required=True)
    ap.add_argument("--sha", required=True)
    ap.add_argument("--author", required=True)
    ap.add_argument("--allow-fake", action="store_true")
    ap.add_argument("--opt", action="append", default=[], help="adapter option key=value (paths of trusted inputs)")
    ctx = ap.parse_args(argv)
    ctx.opts = parse_opts(ctx.opt)
    common.use(ctx.adapter)
    out = Path(ctx.out)
    try:
        Path(ctx.work).mkdir(parents=True, exist_ok=True)
        common.adapter().prepare(ctx)
        rep = finalize(common.adapter().build_report(ctx), ctx)
    except BaseException as e:                             # a crash is a reject, and the report is still written
        if isinstance(e, KeyboardInterrupt):
            raise
        rep = crash_report(ctx, f"{type(e).__name__}: {e}")
    write_report(out, rep)
    print(f"verdict {rep['verdict']}  checks {len(rep['checks'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
