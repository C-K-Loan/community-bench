"""One submission through GitHub, started by watch.py on the maintainer's machine.

    HF_TOKEN=... python -m cbench.run_github --adapter A --hub hf:OWNER --pr N --sha S --author U --repo OWNER/NAME --work DIR
        [--workflow verify.yml] [--wait 2700]

fetch here (the token stays here) -> hand the files to GitHub as a release file -> the verify job checks them, without any
login -> take back only its report -> gray entry. The release file is removed at the end.
Use it when the check needs a clean machine or a secret that only opens trusted inputs. The workflow is the adapter's
(a template is in docs/verify.workflow.yml): it must check out the core and the adapter at a pinned commit, never from the
pull request, run cbench/sandbox.sh and then cbench.last_check, and upload report.json as the artifact `report`.
Exit 0: the contributor has an answer (ok, refused, incomplete). Exit 1: something of ours failed; the watcher tries again.
--wait must be longer than the job's own time limit plus the time it may wait in the queue: a job that is still running
when we stop waiting would be tried again for a day at the contributor's cost of nothing.
"""
import argparse
import json
import re
import subprocess
import sys
import tarfile
import time
from datetime import datetime
from pathlib import Path

from . import common, fetch, intake, prepublish

DEADLINE_SLACK = 300


def gh(*args) -> str:
    r = subprocess.run(["gh", *args], text=True, capture_output=True)
    if r.returncode:
        raise RuntimeError(f"gh {' '.join(args[:2])}: {r.stderr.strip()[:300]}")
    return r.stdout.strip()


def cleanup(repo: str, work: Path) -> list[str]:
    """Remove what cut off runs left: the files in our work folder and our intake releases, both only if older than 2 hours."""
    gone, old = intake.cleanup_work(work), time.time() - intake.LEFTOVER_AGE
    for r in json.loads(gh("release", "list", "--repo", repo, "--limit", "100", "--json", "tagName,publishedAt")):
        tag, at = r["tagName"], r.get("publishedAt")  # createdAt is the date of the commit, not of the release
        if re.fullmatch(r"intake-\d+-[0-9a-f]{12}", tag) and at and datetime.fromisoformat(at.replace("Z", "+00:00")).timestamp() < old:
            gh("release", "delete", tag, "--repo", repo, "--yes", "--cleanup-tag")
            gone.append(tag)
    return gone


def plain(info: tarfile.TarInfo) -> tarfile.TarInfo:
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    return info


def run(hub, pr: int, sha: str, author: str, repo: str, work: Path, workflow: str = "verify.yml", wait: int = 2700, step: int = 10) -> dict:
    d = intake.try_dir(work, pr, sha)
    try:
        return _run(hub, pr, sha, author, repo, d, workflow, wait, step)
    finally:
        intake.clean_try(d)


def _run(hub, pr, sha, author, repo, work: Path, workflow, wait, step) -> dict:
    try:
        fetch.fetch(hub, pr, sha, work / "in")
    except common.Incomplete as e:
        return intake.answer(hub, pr, sha, author, "incomplete", str(e), work)
    except common.Refused as e:
        return intake.answer(hub, pr, sha, author, "refused", str(e), work)
    pack = work / "submission.tar.gz"
    with tarfile.open(pack, "w:gz") as t:
        t.add(work / "in", arcname=".", filter=plain)
    tag, title, wf = f"intake-{pr}-{sha[:12]}", f"verify pr {pr} {sha}", ("--repo", repo)
    before = {r["databaseId"] for r in json.loads(gh("run", "list", *wf, "--workflow", workflow, "--limit", "50", "--json", "databaseId"))}
    subprocess.run(["gh", "release", "delete", tag, *wf, "--yes", "--cleanup-tag"], capture_output=True)  # left over from a try that was cut off
    gh("release", "create", tag, str(pack), *wf, "--prerelease", "--title", tag, "--notes", "one submission on its way to the check; removed afterwards")
    job = None
    try:
        gh("workflow", "run", workflow, *wf, "-f", f"pr={pr}", "-f", f"sha={sha}", "-f", f"author={author}")
        end = time.time() + wait
        while time.time() < end:
            rows = json.loads(gh("run", "list", *wf, "--workflow", workflow, "--limit", "20", "--json", "databaseId,displayTitle,status,conclusion,url"))
            job = next((r for r in rows if r["displayTitle"] == title and r["databaseId"] not in before), None)
            if job and job["status"] == "completed":
                break
            time.sleep(step)
        if not job or job["status"] != "completed" or job["conclusion"] != "success":
            return {"status": "failed", "job": job}
        gh("run", "download", str(job["databaseId"]), *wf, "--name", "report", "--dir", str(work / "out"))
    finally:
        try:  # a delete that fails must not throw away a finished check; the next cleanup removes the release
            gh("release", "delete", tag, *wf, "--yes", "--cleanup-tag")
        except RuntimeError as e:
            print(f"release {tag} not removed: {e}", file=sys.stderr)
    rep = common.read_json_file(work / "out" / "report.json", limit=prepublish.REPORT_LIMIT)
    if not isinstance(rep, dict) or (rep.get("pr"), rep.get("sha"), rep.get("author")) != (pr, sha, author):
        return {"status": "failed", "note": "the report is for another submission", "job": job["url"]}
    try:
        return {"status": "ok", "job": job["url"], **prepublish.prepublish(hub, work / "out" / "report.json", work / "board")}
    except common.StoredBroken:  # ours: exit 1, tried again
        raise
    except common.Refused as e:  # for example a newer commit came in during the check: the watcher starts that one next
        return intake.answer(hub, pr, sha, author, "refused", str(e), work, job=job["url"])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--adapter", default=None)
    ap.add_argument("--hub", required=True); ap.add_argument("--pr", type=int, required=True); ap.add_argument("--sha", required=True)
    ap.add_argument("--author", required=True); ap.add_argument("--repo", required=True); ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--workflow", default="verify.yml"); ap.add_argument("--wait", type=int, default=2700)
    a = ap.parse_args(argv)
    common.use(a.adapter)
    intake.alarm(a.wait + DEADLINE_SLACK)
    try:
        out = run(common.make_hub(a.hub), a.pr, a.sha, a.author, a.repo, a.work, a.workflow, a.wait)
    except intake.Deadline:
        out = {"status": "failed", "note": f"not done after {a.wait + DEADLINE_SLACK} seconds"}
    finally:
        intake.signal.alarm(0)
    print(json.dumps(out, sort_keys=True))
    return 0 if out["status"] in ("ok", "refused", "incomplete") else 1


if __name__ == "__main__":
    sys.exit(main())
