"""WeightBench on the shared core: a thin adapter. Every rule of the benchmark stays in the weightbench-community repo; this
file only hands the core's calls to that code. It has no copy of a check, a schema or a text.

Where the code comes from: a CLEAN checkout of github.com/C-K-Loan/weightbench-community at the commit PINNED below, in
adapters/weightbench/upstream (a folder or a link; not part of this repo). Never a work tree somebody edits.
The verify job also needs the benchmark itself and the maintainer's start networks:
    --ro <every top-level entry of BENCH except runs/> --opt bench=BENCH --opt artifacts=BENCH/artifacts
(the benchmark's own runs are private and the check has no use for them; tests/compare_weightbench.sh shows the call)
State of this adapter: compared with the original pipeline on a local stand-in hub only. It has no Hugging Face repos on
purpose: the live WeightBench intake stays on its own pipeline until its owner moves it.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from cbench.adapter import Adapter, Finding, Limits

HERE = Path(__file__).resolve().parent
PINNED = "c33bdc64dfa479f37dad8e4fb1ef39be3a82eb76"
UPSTREAM = Path(os.environ.get("WEIGHTBENCH_COMMUNITY") or HERE / "upstream").resolve()
if not (UPSTREAM / "pipeline" / "verify.py").is_file():
    raise ValueError(f"weightbench adapter: no weightbench-community checkout at {UPSTREAM} (clone it there at commit {PINNED[:7]})")
if str(UPSTREAM) not in sys.path:
    sys.path.insert(0, str(UPSTREAM))

from pipeline import approve as w_approve, common as w_common, prepublish as w_prepublish, rescore as w_rescore, verify as w_verify  # noqa: E402
from wbc import checks as w_checks, dummy as w_dummy, submit as w_submit  # noqa: E402


class WeightBench(Adapter):
    name = "weightbench"
    title_prefix = "[wb-arxiv] "
    verifier_version = w_common.VERIFIER_VERSION
    verdict_source = "rescored"          # intake grades every submitted folder again with the benchmark's grader
    names_verdict_source = False         # the schemas are the live ones of weightbench-community, unchanged
    maintainers = ("CKL",)
    board_url = w_prepublish.BOARD_URL
    limits = Limits(max_files=w_common.MAX_FILES, max_tree_bytes=w_common.MAX_TREE_BYTES, max_file_bytes=w_common.MAX_FILE_BYTES,
                    max_json_bytes=w_common.MAX_JSON_BYTES, allowed_suffixes=tuple(w_common.ALLOWED_SUFFIXES))
    hf_repos = {}
    schema_dir = UPSTREAM / "schemas"
    report_schema_id = "wbc-report/0.1"
    board_schema_id = "wbc-board/0.1"
    sandbox_ro = (str(UPSTREAM),)

    # ---- intake ----
    def listed_units(self, sub: dict) -> list[str]:
        runs = sub.get("runs")
        if not isinstance(runs, list) or not all(w_common.run_id_ok(r) for r in runs):
            from cbench.common import Refused
            raise Refused("submission.json has no runs list, or lists a run id with a bad name")
        return [f"runs/{r}" for r in runs]

    def prepare(self, ctx) -> None:
        at = w_rescore.bench_commit(UPSTREAM)
        if at != PINNED and not os.environ.get("WEIGHTBENCH_COMMUNITY_ANY_COMMIT"):
            raise RuntimeError(f"weightbench-community checkout is at {at}, this adapter is pinned to {PINNED}")
        for key in ("bench", "artifacts"):
            if not ctx.opts.get(key) or not Path(ctx.opts[key]).is_dir():
                raise RuntimeError(f"--opt {key}=DIR is missing or not a folder")

    def build_report(self, ctx) -> dict:
        args = argparse.Namespace(in_dir=str(ctx.in_dir), out=str(ctx.out), bench=ctx.opts["bench"], artifacts=ctx.opts["artifacts"],
                                  work=str(ctx.work), pr=ctx.pr, sha=ctx.sha, author=ctx.author, allow_fake=ctx.allow_fake)
        return w_verify.finalize(w_verify.verify_submission(args), args)

    def empty_report(self) -> dict:
        return {"benchmark_commit": w_rescore.EXPECTED_BENCH_COMMIT, "level": "L0", "runs": [], "summary": w_verify.summarize([]),
                "system": {"model": "unknown", "harness": "unknown", "harness_version": "unknown", "reasoning_effort": None}}

    def report_limits_errors(self, rep: dict) -> list[str]:
        return w_common.report_limits_errors(rep)

    def board_limits_errors(self, board: dict) -> list[str]:
        return w_common.board_limits_errors(board)

    # ---- board ----
    def is_dry_run(self, rep: dict) -> bool:
        return bool(rep["runs"]) and all(w_dummy.is_dummy(r["files"]) for r in rep["runs"])

    def pending_entry(self, rep: dict, now: str) -> dict:
        return w_prepublish.pending_entry(rep, now)

    def dry_run_text(self, rep: dict) -> str:
        return w_prepublish.DRY_RUN.format(user=rep["author"], n=sum(c["status"] == "pass" for c in rep["checks"]))

    def pending_note(self, rep: dict) -> str:
        return f"{len(rep['runs'])} runs, {rep['kind']}"

    def passed_text(self, rep: dict) -> str:
        return w_prepublish.passed_text(rep)

    def already_in(self, rep: dict, rows: list[dict]) -> str | None:
        return w_approve.already_in(rep, [json.dumps(r).encode() for r in rows])

    def report_files(self, rep: dict) -> dict[str, str]:
        return {f"runs/{r['run_id']}/{name}": sha for r in rep["runs"] for name, sha in r["files"].items()}

    def files_differ(self, rep: dict, have: dict) -> list[str]:
        """As the original approve: every file of every reported run folder is as the report says, and none is extra there."""
        want = self.report_files(rep)
        mine = tuple(f"runs/{r['run_id']}/" for r in rep["runs"])
        return sorted(k for k in want if have.get(k) != want[k]) + sorted(k for k in have if k.startswith(mine) and k not in want)

    def vouched(self, rep: dict) -> int:
        return len(rep["runs"])

    def index_rows(self, rep: dict, sub_dir: Path, rel_root: str, now: str) -> list[dict]:
        return [w_approve.index_row(run, rep, sub_dir, rel_root, now) for run in rep["runs"]]

    def on_approve(self, entry: dict, rep: dict, sub_dir: Path, rows: list[dict], *, own_runs: bool) -> None:
        entry |= w_approve.entry_taxonomy([json.loads((sub_dir / "runs" / r["run_id"] / "run.json").read_text()) for r in rep["runs"]])
        sides = w_approve.experiment_sides(rows)
        if sides:
            entry["experiment"] = sides

    # ---- contributor side: the contributor's tool stays `python -m wbc` of weightbench-community ----
    def run_checks(self, root: Path, allow_fake: bool = False, bench_root=None, **_) -> list[Finding]:
        return [Finding(f.id, f.status, f.note) for f in w_checks.run_checks(root, allow_fake=allow_fake, bench_root=bench_root)]

    def make_dummy(self, user: str, out: Path) -> Path:
        return w_dummy.make(user, out)

    def make_title(self, sub: dict) -> str:
        return w_submit.make_title(sub)

    def pack(self, args) -> dict:
        raise NotImplementedError("pack with `python -m wbc pack` of weightbench-community")


ADAPTER = WeightBench()
