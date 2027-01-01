"""python -m cbench --adapter A check|submit|dummy|<adapter commands>   (the contributor's and the maintainer's command line)

    check DIR [--allow-fake] [--json]      the same checks as intake, on your machine; exit 0 only without FAIL
    submit DIR --hub H --author U          check, then open ONE pull request on the inbox
    dummy [--out DIR] [--send --hub H]     the dry run: a ready-made dummy that walks the whole way and never reaches the board
Maintainer side: python -m cbench.watch | run_local | run_github | approve (each has --help).
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

from . import CORE_VERSION, common
from .adapter import FAIL

MARK = {"pass": "ok", "fail": "FAIL", "flag": "FLAG (a maintainer reads it)", "skip": "skipped"}
MAX_COMMENT = 30_000  # the Hub refuses comments over 65,536 characters


def cmd_check(a) -> int:
    findings = common.adapter().run_checks(Path(a.submission).resolve(), allow_fake=a.allow_fake)
    if a.json:
        print(json.dumps([{"id": f.id, "status": f.status, "note": f.note} for f in findings], indent=1))
    else:
        for f in findings:
            print(f"{ {'pass': 'ok  ', 'fail': 'FAIL', 'flag': 'flag', 'skip': 'skip'}[f.status]}  {f.id:<22} {f.note}")
        n = Counter(f.status for f in findings)
        print(f"{n['pass']} ok, {n['flag']} flag, {n['skip']} skip, {n['fail']} FAIL")
    return 1 if any(f.status == FAIL for f in findings) else 0


def checklist(findings, sub: dict) -> str:
    lines = [f"Local check for {sub['submitter']}/{sub['submission_id']} (intake runs the same checks again; its result counts)", ""]
    for f in findings:
        lines.append(f"- {MARK[f.status]} {f.id}: {f.note[:300]}".replace("@", "(at)"))
    text = "\n".join(lines)
    return text if len(text) <= MAX_COMMENT else text[:MAX_COMMENT].rsplit("\n", 1)[0] + "\n- more in the check's output"


def submit(root: Path, hub_spec: str, author: str, allow_fake: bool = False) -> dict:
    a = common.adapter()
    root = root.resolve()
    if not (root / "submission.json").is_file():
        raise common.Refused("submission.json missing")
    sub = json.loads((root / "submission.json").read_text())
    user = root.parent.name
    if author != user or sub.get("submitter") != user or sub.get("submission_id") != root.name or root.parent.parent.name != "submissions":
        raise common.Refused(f"the folder must be submissions/{author}/<submission_id>/ and pull requests come from the submitter")
    findings = a.run_checks(root, allow_fake=allow_fake)
    bad = [f for f in findings if f.status == FAIL]
    if bad:
        raise common.Refused("checks fail: " + "; ".join(f"{f.id}: {f.note}" for f in bad[:6]))
    hub = common.make_hub(hub_spec)
    prs = hub.list_prs(common.INBOX)
    mine = [p for p in prs if p["author"] == author and p["status"] == "open"]
    if len(mine) >= a.max_open_per_author:
        raise common.Refused(f"{author} already has {len(mine)} open pull requests (limit {a.max_open_per_author})")
    key = f"{a.title_prefix}{user}/{sub['submission_id']}:"
    if any(p["title"].startswith(key) for p in prs):
        raise common.Refused(f"a pull request for {user}/{sub['submission_id']} exists: never open a second one")
    title = a.make_title(sub)
    stage = Path(tempfile.mkdtemp(prefix="cbench-stage-"))
    try:
        shutil.copytree(root, stage / "submissions" / user / sub["submission_id"])
        num = hub.open_pr(common.INBOX, stage, title, author)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    try:
        hub.comment(common.INBOX, num, checklist(findings, sub))
    except Exception as e:  # the pull request is open: a comment that fails must not make anybody open a second one
        print(f"the pull request is open, its checklist comment failed: {type(e).__name__}", file=sys.stderr)
    return {"pr": num, "title": title, "url": hub.pr_url(common.INBOX, num), "checks": len(findings)}


def cmd_submit(a) -> int:
    try:
        r = submit(Path(a.submission), a.hub, a.author, a.allow_fake)
    except common.Refused as e:
        print(f"submit refused: {e}", file=sys.stderr)
        return 1
    print(f"opened pull request #{r['pr']}: {r['title']}\n{r['url']}")
    return 0


def cmd_dummy(a) -> int:
    ad = common.adapter()
    if not a.send:
        print(f"wrote {ad.make_dummy(a.author or 'your-name', Path(a.out or '.'))}")
        return 0
    hub = common.make_hub(a.hub)
    if not a.author and not hasattr(hub, "whoami"):
        print("a local hub has no login: add --author <name>", file=sys.stderr)
        return 2
    user = a.author or hub.whoami()
    with tempfile.TemporaryDirectory(prefix="cbench-dummy-") as tmp:
        root = ad.make_dummy(user, Path(tmp))
        bad = [f for f in ad.run_checks(root, allow_fake=True) if f.status == FAIL]
        if bad:
            print(f"the dummy fails its own check ({bad[0].id}): this is a bug of ours, please report it", file=sys.stderr)
            return 1
        sid = root.name
        num = hub.open_pr(common.INBOX, Path(tmp), f"{ad.title_prefix}{user}/{sid}: dry run, no model", user)
    print(f"opened pull request #{num}: {hub.pr_url(common.INBOX, num)}\nThe bot answers there in a few minutes and closes it. Nothing else to do.")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m cbench", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--adapter", default=None, help="adapter name or folder (or CBENCH_ADAPTER)")
    ap.add_argument("--version", action="version", version=f"cbench {CORE_VERSION}")
    first = argparse.ArgumentParser(add_help=False)   # the adapter must be known before its commands can be listed
    first.add_argument("--adapter", default=None)
    pre, _ = first.parse_known_args(argv)
    try:
        ad = common.use(pre.adapter)
    except ValueError as e:
        print(f"{e}\nusage: python -m cbench --adapter NAME check|submit|dummy|... (adapters in this repo: adapters/<NAME>/)", file=sys.stderr)
        return 2
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check"); p.add_argument("submission"); p.add_argument("--allow-fake", action="store_true"); p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_check)
    p = sub.add_parser("submit"); p.add_argument("submission"); p.add_argument("--hub", required=True); p.add_argument("--author", required=True)
    p.add_argument("--allow-fake", action="store_true"); p.set_defaults(fn=cmd_submit)
    p = sub.add_parser("dummy"); p.add_argument("--out", default=None); p.add_argument("--send", action="store_true"); p.add_argument("--hub", default=None)
    p.add_argument("--author", default=None); p.set_defaults(fn=cmd_dummy)
    ad.add_cli(sub)
    a = ap.parse_args(argv)
    if a.cmd == "dummy" and a.send and not a.hub:
        ap.error("dummy --send needs --hub")
    return int(a.fn(a) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
