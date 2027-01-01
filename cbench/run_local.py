"""One submission, checked on this machine: fetch -> sandbox (no network, no token) -> last check -> gray entry.

    python -m cbench.run_local --adapter A --hub H --pr N --sha S --author U --work DIR [--ro DIR ...] [--opt k=v ...]
        [--allow-fake]

For a benchmark whose check needs no secret and no special machine. The hub login of this process never reaches the
sandbox: it gets an empty environment, no network, the submission read-only and one folder to write its report.
Exit 0: the contributor has an answer (ok, refused, incomplete). Exit 1: something of ours failed; the watcher tries again.
A check that runs out of time or memory is the submission's doing: it is answered as a reject, not retried.
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from . import common, fetch, intake, last_check, prepublish

DEADLINE = 2100  # seconds; the watcher kills after 2400
SANDBOX = Path(__file__).with_name("sandbox.sh")


def cleanup(work: Path) -> list[str]:
    return intake.cleanup_work(work)


def run(hub, adapter_spec: str, pr: int, sha: str, author: str, work: Path, *, ro=(), opts=(), allow_fake=False,
        sandbox_timeout: int = 1500) -> dict:
    d = intake.try_dir(work, pr, sha)
    try:
        return _run(hub, adapter_spec, pr, sha, author, d, ro, opts, allow_fake, sandbox_timeout)
    finally:
        intake.clean_try(d)


def _run(hub, adapter_spec, pr, sha, author, d: Path, ro, opts, allow_fake, sandbox_timeout) -> dict:
    try:
        fetch.fetch(hub, pr, sha, d / "in")
    except common.Incomplete as e:
        return intake.answer(hub, pr, sha, author, "incomplete", str(e), d)
    except common.Refused as e:
        return intake.answer(hub, pr, sha, author, "refused", str(e), d)
    out = d / "out"
    out.mkdir()
    cmd = ["bash", str(SANDBOX), "--in", str(d / "in"), "--out", str(out), "--adapter", adapter_spec]
    for p in list(ro) + list(common.adapter().sandbox_ro):
        cmd += ["--ro", str(p)]
    cmd += ["--pr", str(pr), "--sha", sha, "--author", author]
    for o in opts:
        cmd += ["--opt", o]
    if allow_fake:
        cmd.append("--allow-fake")
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PYTHON": os.environ.get("CBENCH_PYTHON", sys.executable),
           "SANDBOX_TIMEOUT": str(sandbox_timeout)}
    for key in ("SANDBOX_MEM_MB", "SANDBOX_NPROC"):
        if key in os.environ:
            env[key] = os.environ[key]
    with open(d / "verify.log", "wb") as log:
        rc = subprocess.run(cmd, env=env, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL).returncode
    report = out / "report.json"
    if rc == 2 and not report.exists():  # the sandbox could not be set up (no bwrap, bad folder): ours, try again
        return {"status": "failed", "note": "the sandbox did not start, see verify.log", "log": str(d / "verify.log")}
    why = last_check.problem(report, pr, sha, author)
    if why:
        from . import verify
        ctx = argparse.Namespace(pr=pr, sha=sha, author=author)
        if report.is_symlink() or report.is_file():
            report.unlink()
        elif report.exists():
            return {"status": "failed", "note": "report.json is not a file"}
        verify.write_report(report, verify.crash_report(ctx, why, check_id="did_not_finish"))
    try:
        return {"status": "ok", "sandbox_rc": rc, **prepublish.prepublish(hub, report, d / "board")}
    except common.StoredBroken:  # ours: exit 1, tried again
        raise
    except common.Refused as e:  # for example a newer commit came in during the check: the watcher starts that one next
        return intake.answer(hub, pr, sha, author, "refused", str(e), d)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--adapter", default=None); ap.add_argument("--hub", required=True)
    ap.add_argument("--pr", type=int, required=True); ap.add_argument("--sha", required=True)
    ap.add_argument("--author", required=True); ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--ro", action="append", default=[]); ap.add_argument("--opt", action="append", default=[])
    ap.add_argument("--allow-fake", action="store_true")
    ap.add_argument("--deadline", type=int, default=DEADLINE)
    a = ap.parse_args(argv)
    spec = a.adapter or os.environ.get("CBENCH_ADAPTER", "")
    common.use(spec)
    intake.alarm(a.deadline)
    try:
        out = run(common.make_hub(a.hub), spec, a.pr, a.sha, a.author, a.work, ro=a.ro, opts=a.opt, allow_fake=a.allow_fake,
                  sandbox_timeout=max(60, a.deadline - 300))
    except intake.Deadline:
        out = {"status": "failed", "note": f"not done after {a.deadline} seconds"}
    finally:
        intake.signal.alarm(0)
    print(json.dumps(out, sort_keys=True))
    return 0 if out["status"] in ("ok", "refused", "incomplete") else 1


if __name__ == "__main__":
    sys.exit(main())
