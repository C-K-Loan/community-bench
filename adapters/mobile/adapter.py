"""The Mobile Harness Leaderboard (AndroidWorld and MobileWorld) as a cbench adapter.

The pass or fail of an attempt comes from the benchmark's evaluator on the contributor's machine: a trajectory has no
device state, so nobody can compute it again from files. verdict_source is therefore "claimed", every row says so, and
a row can be ranked only after a maintainer reran a random sample of its cells (then the row says "sample_rerun",
with how many were rerun and how many agreed).
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from cbench import common, verify  # noqa: E402
from cbench.adapter import Adapter, Limits  # noqa: E402
from cbench.common import Refused, clean_text  # noqa: E402

import checks as mc  # noqa: E402


def tree_sha(hashes: dict[str, str]) -> str:
    h = hashlib.sha256()
    for rel in sorted(hashes):
        h.update(f"{rel}\t{hashes[rel]}\n".encode())
    return h.hexdigest()


class Mobile(Adapter):
    name = "mobile"
    title_prefix = "[mhl] "
    verifier_version = "mhl-intake-0.2"
    verdict_source = "claimed"
    maintainers = ("CKL",)
    writes_page = False   # the leaderboard page is not written by the bot: the board is results:board.json, the page may read it from there
    board_url = "https://huggingface.co/spaces/CKL/mobile-harness-leaderboard"
    limits = Limits(max_files=mc.MAX_FILES, max_tree_bytes=mc.MAX_BYTES, max_file_bytes=mc.MAX_FILE,
                    max_json_bytes=mc.MAX_JSON, allowed_suffixes=mc.SUFFIXES)
    hf_repos = {"inbox": ("dataset", "{owner}/mobile-harness-leaderboard-inbox"),
                "runs": ("dataset", "{owner}/mobile-harness-leaderboard-community"),
                "results": ("dataset", "{owner}/mobile-harness-leaderboard-community-results"),
                "board": ("space", "{owner}/mobile-harness-leaderboard")}
    schema_dir = HERE / "schemas"
    report_schema_id = "mhl-report/0.2"
    board_schema_id = "mhl-board/0.2"

    # ---- intake ---------------------------------------------------------------------------------------------------------
    def listed_units(self, sub: dict) -> list[str]:
        benches = sub.get("benchmarks")
        if not isinstance(benches, list) or not benches or len(benches) > len(mc.BENCHES):
            raise Refused("submission.json has no benchmarks list")
        out = ["harness.json", "MANIFEST.sha256.json"]
        for b in benches:
            if not isinstance(b, dict) or b.get("bench") not in mc.BENCHES:
                raise Refused("submission.json lists a benchmark we do not have")
            out += [f"runs/{b['bench']}/results.jsonl", f"runs/{b['bench']}/launch-record.json"]
        return out

    def prepare(self, ctx) -> None:
        for bench, reg in mc.REGISTRY["benches"].items():
            if hashlib.sha256("\n".join(reg["tasks"]).encode()).hexdigest() != reg["tasks_sha256"]:
                raise RuntimeError(f"our own registry is damaged: the task list of {bench} does not match its hash")

    def empty_report(self) -> dict:
        return {"level": "R0", "system": self._system({}, {}), "benches": [], "cells": [], "n_files": 0, "tree_sha256": "0" * 64,
                "flags": 0, "runner_registered": False}

    @staticmethod
    def _system(sub: dict, har: dict) -> dict:
        model = sub.get("model") if isinstance(sub.get("model"), dict) else {}
        tuned = sub.get("tuned_on_benchmark") if isinstance(sub.get("tuned_on_benchmark"), dict) else {}

        def text(v, n, default="unknown"):
            return clean_text(v, n) if isinstance(v, str) and v else default

        def opt(v, n):
            return clean_text(v, n) if isinstance(v, str) and v else None
        return {"system_id": text(sub.get("system_id"), 40), "harness": text(har.get("name"), 60), "harness_version": text(har.get("version"), 40),
                "harness_public": har.get("public") is True, "harness_repo": opt(har.get("repo"), 200), "harness_commit": opt(har.get("commit"), 40),
                "model": text(model.get("id"), 120), "provider": text(model.get("provider"), 60), "endpoint_type": text(model.get("endpoint_type"), 50),
                "thinking": model.get("thinking") if model.get("thinking") in ("on", "off") else None,
                "tuned": tuned.get("value") is not False, "tuned_n_tasks": tuned["n_tasks"] if mc.is_int(tuned.get("n_tasks")) and 0 <= tuned["n_tasks"] <= 1000 else 0,
                "display_name": opt(sub.get("display_name"), 80), "affiliation": opt(sub.get("affiliation"), 80)}

    def build_report(self, ctx) -> dict:
        checks, sub_dir, sub = verify.prelude(ctx)
        if sub_dir is None or sub is None:
            return {**self.empty_report(), **verify.core_fields(ctx, submission_id=sub_dir.name if sub_dir else None, kind="test", fake=False, checks=checks)}
        model = sub.get("model") if isinstance(sub.get("model"), dict) else {}
        dry = model.get("id") == "FAKE-dry-run" and sub_dir.name.split("-", 1)[-1].startswith("dummy-")  # never reaches the board
        an = mc.analyse(sub_dir, allow_fake=ctx.allow_fake or dry)
        for f in an.findings:
            verify.add(checks, re.sub(r"[^a-z0-9_]", "_", f.id.lower())[:64], f.status, f.note)
        hashes = {rel: mc.sha256_file(p) for rel, (p, _) in an.files.items()} if not an.unsafe else {}
        cells = [{"bench": c.bench, "task": c.task, "seed": c.seed, "attempt": c.counted["attempt"] if c.counted else len(c.attempts),
                  "outcome": clean_text((c.counted or c.attempts[-1]).get("outcome") or "none", 40), "passed": bool(c.passed), "scored": bool(c.scored),
                  "flags": sorted(set(c.flags))[:10], "traj_sha256": c.traj_sha} for _, c in sorted(an.cells.items())]
        rep = {**verify.core_fields(ctx, submission_id=sub_dir.name, kind=an.kind, fake=an.fake, checks=checks, incomplete=an.incomplete),
               "level": an.level, "system": self._system(an.sub, an.harness), "benches": mc.bench_numbers(an), "cells": cells,
               "n_files": len(hashes), "tree_sha256": tree_sha(hashes), "flags": sum(c["status"] == "flag" for c in checks),
               "runner_registered": not any(c["id"] == "runner_pin" and c["status"] != "pass" for c in checks)}
        return rep

    def report_limits_errors(self, rep: dict) -> list[str]:
        errs = []
        if len(rep["cells"]) > 2000 or len(rep["benches"]) > len(mc.BENCHES) or not 0 <= rep["n_files"] <= mc.MAX_FILES or not 0 <= rep["flags"] <= 1000:
            errs.append("too many cells, benches, files or flags")
        errs += self._bench_errors(rep["benches"])
        for c in rep["cells"]:
            if c["task"] not in mc.REGISTRY["benches"][c["bench"]]["tasks"] or c["seed"] not in mc.REGISTRY["benches"][c["bench"]]["seeds"] \
                    or not 0 <= c["attempt"] <= 9 or len(c["flags"]) > 10 or (c["passed"] and not c["scored"]):
                errs.append("a cell is not of the registered tasks and seeds")
                break
        return errs

    @staticmethod
    def _bench_errors(benches: list) -> list[str]:
        for b in benches:
            full = len(mc.REGISTRY["benches"][b["bench"]]["tasks"]) * len(mc.REGISTRY["benches"][b["bench"]]["seeds"])
            if not (b["cells_full"] == full and 0 <= b["passed"] <= b["scored"] <= b["started"] <= full and 0 <= b["planned"] <= full
                    and b["excluded"] == b["started"] - b["scored"] and 0 <= b["tokens_in"] <= 10**13 and 0 <= b["tokens_out"] <= 10**13
                    and (b["cost_usd"] is None or 0 <= b["cost_usd"] <= 10**7) and 0 <= b["seconds"] <= 10**9):
                return [f"numbers of {b['bench']} do not fit together"]
        if len({b["bench"] for b in benches}) != len(benches):
            return ["a benchmark is listed twice"]
        return []

    def board_limits_errors(self, board: dict) -> list[str]:
        for e in board["entries"]:
            errs = self._bench_errors(e["benches"])
            r = e["rerun"]
            if r is not None and not (0 <= r["agreed"] <= r["n"] <= 500):
                errs.append("rerun numbers do not fit together")
            if e["rank_eligible"] and not (e["status"] == "approved" and e["verdict_source"] == "sample_rerun" and e["kind"] == "fixed"):
                errs.append("an entry is marked for the ranking without an approval and a rerun sample")
            if (e["verdict_source"] == "sample_rerun") != (r is not None):
                errs.append("verdict_source and the rerun record do not fit together")
            if errs:
                return [f"entry {clean_text(e['id'], 60)}: {errs[0]}"]
        return []

    # ---- board ------------------------------------------------------------------------------------------------------------
    def pending_entry(self, rep: dict, now: str) -> dict:
        return {"level": rep["level"], "system": rep["system"], "benches": rep["benches"], "flags": rep["flags"],
                "runner_registered": rep["runner_registered"], "verdict_source": "claimed", "rerun": None,
                "rank_eligible": False, "own_runs": False}

    def passed_lines(self, rep: dict) -> list[str]:
        out = []
        for b in rep["benches"]:
            label = mc.REGISTRY["benches"][b["bench"]]["label"]
            line = f"{label}: {b['passed']} of {b['scored']} scored cells passed"
            if b["excluded"]:
                line += f", {b['excluded']} cells without a scored attempt (bench faults, listed)"
            if not b["full"]:
                line += f"; partial entry ({b['started']} of {b['cells_full']} cells), shown without a rank"
            out.append(line + ".")
        out.append(f"Kind {rep['kind']}, level {rep['level']}.")
        if not rep["runner_registered"]:
            out.append("The runner commit is not a registered one, so the row cannot be ranked.")
        return out

    def already_in(self, rep: dict, rows: list[dict]) -> str | None:
        seen = {r.get("traj_sha256"): r["path"] for r in rows if r.get("traj_sha256")}
        cells = {(r.get("author"), r.get("system_id"), r.get("model"), r.get("bench"), r.get("task"), r.get("seed")): r["path"] for r in rows}
        for c in rep["cells"]:
            if c["traj_sha256"] in seen:
                return f"the trajectory of {c['task']} seed {c['seed']} is already in the dataset: {common.quoted(seen[c['traj_sha256']])}"
            key = (rep["author"], rep["system"]["system_id"], rep["system"]["model"], c["bench"], c["task"], c["seed"])
            if key in cells:
                return (f"{c['bench']} {c['task']} seed {c['seed']} of this system and model is already in the dataset: {common.quoted(cells[key])}. "
                        "One try per cell: a second submission of the same system needs a new system_id (a new version)")
        return None

    def report_files(self, rep: dict) -> dict:
        raise NotImplementedError  # the report vouches for the whole tree by one hash, see files_differ

    def files_differ(self, rep: dict, have: dict) -> list[str]:
        if len(have) != rep["n_files"] or tree_sha(have) != rep["tree_sha256"]:
            return [f"{len(have)} files now, {rep['n_files']} when it was verified"]
        return []

    def vouched(self, rep: dict) -> int:
        return rep["n_files"]

    def index_rows(self, rep: dict, sub_dir: Path, rel_root: str, now: str) -> list[dict]:
        s = rep["system"]
        return [{"path": f"{rel_root}/atif/{c['bench']}/{mc.trial(c['task'], c['seed'], c['attempt'])}", "author": rep["author"],
                 "submission": rep["submission_id"], "system_id": s["system_id"], "harness": s["harness"], "harness_version": s["harness_version"],
                 "model": s["model"], "kind": rep["kind"], "bench": c["bench"], "task": c["task"], "seed": c["seed"], "attempt": c["attempt"],
                 "outcome": c["outcome"], "passed": c["passed"], "scored": c["scored"], "flags": c["flags"], "traj_sha256": c["traj_sha256"],
                 "verdict_source": "claimed", "accepted_at": now} for c in rep["cells"]]

    def on_approve(self, entry: dict, rep: dict, sub_dir: Path, rows: list[dict], *, own_runs: bool) -> None:
        entry["own_runs"] = bool(own_runs)
        entry["rank_eligible"] = self.rank_eligible(entry)

    @staticmethod
    def rank_eligible(entry: dict) -> bool:
        """Only what every rule allows: approved, the board's fixed model, both benchmarks in full, level R2 or better, a
        registered runner commit, public harness code and a rerun sample by a maintainer."""
        return (entry["status"] == "approved" and entry["kind"] == "fixed" and entry["rerun"] is not None and entry["runner_registered"]
                and entry["system"]["harness_public"] and entry["system"]["harness_commit"] and entry["level"] in ("R2", "R3")
                and {b["bench"] for b in entry["benches"] if b["full"]} == set(mc.BENCHES))

    # ---- the maintainer's rerun sample ---------------------------------------------------------------------------------------
    def draw_sample(self, hub, pr: int, by: str, tmp_dir: Path) -> dict:
        """Draw the cells to rerun, at random, AFTER the submission is approved, and store the draw before anything is rerun."""
        rep = json.loads(hub.read(common.BOARD_REPO, f"reports/{pr}.json") or b"null")
        if not isinstance(rep, dict) or common.report_errors(rep) or rep["verdict"] != "pass":
            raise Refused("no stored pass report for this pull request")
        if hub.read(common.BOARD_REPO, f"reruns/{pr}.json") is not None:
            raise Refused(f"a sample was drawn for this pull request already (stored as reruns/{pr}.json in the results repo; "
                          "`rerun-show` prints it); a second draw would let somebody pick")
        rng = secrets.SystemRandom()
        cells = []
        for bench, n in mc.REGISTRY["rerun_sample"].items():
            pool = sorted(f"{c['bench']}/{c['task']}/s{c['seed']}" for c in rep["cells"] if c["bench"] == bench and c["scored"])
            cells += rng.sample(pool, min(n, len(pool)))
        draw = {"pr": pr, "sha": rep["sha"], "drawn_at": common.utc_now(), "by": by, "cells": sorted(cells)}
        tmp_dir.mkdir(parents=True, exist_ok=True)
        local = tmp_dir / "draw.json"
        local.write_text(json.dumps(draw, indent=1, sort_keys=True) + "\n")
        hub.commit(common.BOARD_REPO, {f"reruns/{pr}.json": local}, f"rerun sample drawn for pull request {pr}")
        return draw

    def record_rerun(self, hub, pr: int, by: str, agreed: int, tmp_dir: Path) -> dict:
        draw = json.loads(hub.read(common.BOARD_REPO, f"reruns/{pr}.json") or b"null")
        if not isinstance(draw, dict):
            raise Refused("no sample was drawn for this pull request")
        n = len(draw["cells"])
        if not 0 <= agreed <= n:
            raise Refused(f"agreed must be between 0 and {n}")

        def step():
            rev = hub.head(common.BOARD_REPO)
            board = common.read_board(hub, rev)
            entry = next((e for e in board["entries"] if e["pr"] == pr and e["status"] == "approved"), None)
            if entry is None:
                raise Refused("no approved entry for this pull request")
            entry["rerun"] = {"n": n, "agreed": agreed, "drawn_at": draw["drawn_at"], "by": by}
            entry["verdict_source"] = "sample_rerun"
            if entry["level"] == "R2":
                entry["level"] = "R3"
            entry["rank_eligible"] = self.rank_eligible(entry)
            common.add_change(board, f"rerun sample for {entry['id']}: {agreed} of {n} cells agreed, by {by}")
            common.write_board(hub, board, f"rerun recorded: {entry['id']}", tmp_dir / "board", parent=rev)
            return {"action": "rerun_recorded", "id": entry["id"], "n": n, "agreed": agreed, "rank_eligible": entry["rank_eligible"]}

        with common.board_lock():
            out = common.retry_moved(step)
        try:   # the contributor hears it where they look: in their pull request
            hub.comment(common.INBOX, pr, f"A maintainer reran a random sample of this submission: {agreed} of {n} cells gave the same pass or fail. "
                                          "The board row now says so." + (" The row can be ranked." if out["rank_eligible"] else ""))
        except Exception as e:
            out["comment"] = f"not posted: {type(e).__name__}"
        return out

    def show_sample(self, hub, pr: int) -> dict:
        draw = json.loads(hub.read(common.BOARD_REPO, f"reruns/{pr}.json") or b"null")
        if not isinstance(draw, dict):
            raise Refused("no sample was drawn for this pull request")
        return draw

    # ---- contributor side ------------------------------------------------------------------------------------------------------
    def run_checks(self, root: Path, **opts) -> list:
        return mc.analyse(root, allow_fake=bool(opts.get("allow_fake"))).findings

    def is_dry_run(self, rep: dict) -> bool:
        return rep["system"]["model"] == "FAKE-dry-run" and rep["submission_id"].split("-", 1)[-1].startswith("dummy-")

    def make_title(self, sub: dict) -> str:
        return f"{self.title_prefix}{sub['submitter']}/{sub['submission_id']}: {sub['system_id']}, {clean_text(sub['model']['id'], 80)}, {sub['kind']}"

    def pack(self, args) -> dict:
        import pack
        return pack.pack(args)

    def make_dummy(self, user: str, out: Path) -> Path:
        import pack
        return pack.make_dummy(user, out)

    def add_cli(self, sub) -> None:
        import pack
        pack.add_cli(sub)
        p = sub.add_parser("rerun-draw", help="maintainer: draw the random sample of cells to rerun (once per pull request)")
        p.add_argument("--hub", required=True); p.add_argument("--pr", type=int, required=True); p.add_argument("--by", required=True)
        p.set_defaults(fn=lambda a: self._cli(a, lambda hub, tmp: self.draw_sample(hub, a.pr, a.by, tmp)))
        p = sub.add_parser("rerun-show", help="maintainer: print the stored sample of a pull request")
        p.add_argument("--hub", required=True); p.add_argument("--pr", type=int, required=True); p.add_argument("--by", required=True)
        p.set_defaults(fn=lambda a: self._cli(a, lambda hub, tmp: self.show_sample(hub, a.pr)))
        p = sub.add_parser("rerun-record", help="maintainer: record how many rerun cells agreed with the submission")
        p.add_argument("--hub", required=True); p.add_argument("--pr", type=int, required=True); p.add_argument("--by", required=True)
        p.add_argument("--agreed", type=int, required=True)
        p.set_defaults(fn=lambda a: self._cli(a, lambda hub, tmp: self.record_rerun(hub, a.pr, a.by, a.agreed, tmp)))

    def _cli(self, a, fn) -> int:
        import tempfile
        if a.by.lower() not in [m.lower() for m in self.maintainers]:
            print(json.dumps({"status": "refused", "note": f"{a.by} is not a maintainer of this board"}))
            return common.EXIT_REFUSED
        try:
            with tempfile.TemporaryDirectory(prefix="mhl-") as tmp:
                print(json.dumps({"status": "ok", **fn(common.make_hub(a.hub), Path(tmp))}, sort_keys=True))
        except Refused as e:
            print(json.dumps({"status": "refused", "note": str(e)}))
            return common.EXIT_REFUSED
        return common.EXIT_OK


ADAPTER = Mobile()
