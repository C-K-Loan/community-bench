"""`pack`: turn run folders of the public bench runner into one submission folder in contract layout.

    python -m cbench --adapter mobile pack --submitter U --slug S --out DIR --meta meta.json \
        --source androidworld:RUN_DIR:ARM:ATIF_DIR [--source ...]

A source is one launch of the runner for one benchmark: RUN_DIR holds launch-record.json and ARM/results.jsonl with
ARM/<task>-<seed>-r<n>.llm.jsonl; ATIF_DIR holds the exporter's <Task>__s<seed>-r<n>/ folders for that benchmark.
Several sources for one benchmark are put together (for example seed 186 and seeds 483, 567 from two launches).

Nothing is guessed: what the runner's files do not say comes from meta.json (`meta-template` writes an empty one).
Evidence is copied byte for byte with two declared exceptions:
- launch-record.json is reduced to the fields intake reads (the full record holds the paths and environment of your
  machine); the sha256 of the original is kept.
- home folders, mount paths, private IPs and keys inside results rows and recorder logs are replaced by <redacted>
  markers. How many lines were changed is written into submission.json (`redactions`). Tokens and counts are not touched.
Emails are not replaced: the apps of the emulator are full of made-up addresses; look through them yourself.
Also here: the dry-run dummy (`dummy`), a tiny made-up submission that walks the whole way and never reaches the board.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import struct
import time
import zlib
from pathlib import Path

from cbench import redact

import checks as mc

TOOL = "cbench-mobile 0.2"
KEEP_LAUNCH = ("written", "kind", "suite", "launch_mode")


class PackError(Exception):
    pass


def meta_template() -> dict:
    return {
        "display_name": None, "affiliation": None, "contact": None, "kind": "fixed", "system_id": "myharness-1.0", "operator": "agent_with_human_approval",
        "skill_version": None,
        "model": {"id": mc.REGISTRY["fixed_model"]["id"], "provider": "", "endpoint_type": "openai_chat_completions", "thinking": "off", "quantization": None,
                  "weights": None, "temperature": "unknown", "top_p": "unknown", "max_output_tokens": "unknown", "sampling_seed": "unknown",
                  "output_terms_url": None, "output_terms_checked_at": None, "share_allowed": "unknown"},
        "cost": {"currency": "USD", "price_per_million": None, "price_source": None, "cache_discount_applied": True, "bench_only_costs_removed": True},
        "tuned_on_benchmark": {"value": False, "n_tasks": 0, "note": None}, "task_specific_assets": False,
        "cells_planned": {"androidworld": 348, "mobileworld": 80},
        "attestation": {k: False for k in mc.ATTESTATION},
        "harness": {"schema_version": "mhl-harness/0.2", "name": "myharness", "version": "1.0", "repo": None, "commit": None, "public": False, "license": None,
                    "agent_kind": "single_agent", "tools": None, "tool_names_public": True, "prompt_sha256": None, "screen_input": "screenshot",
                    "action_budget_rule": "runner", "retries_on_provider_error": None, "changes_to_runner": "none"},
    }


_PRIVATE = [redact.HOME_ANY, redact.MOUNT_RE, redact.WIN_HOME_RE]


def scrub_text(s: str) -> str:
    """Home folders, mount paths, private IPs and keys out of one string. Long runs without spaces (images) are left alone."""
    if len(s) < 6:
        return s
    parts, last = [], 0
    for m in redact._BLOB_RE.finditer(s):
        parts += [_scrub_plain(s[last:m.start()]), m.group()]
        last = m.end()
    return "".join(parts) + _scrub_plain(s[last:])


def _scrub_plain(s: str) -> str:
    s = redact.HOME_ANY.sub(lambda m: f"/{m.group(1)}/<redacted>", s)
    s = redact.MOUNT_RE.sub(lambda m: f"/{m.group(1)}/<redacted>", s)
    s = redact.WIN_HOME_RE.sub("<redacted-home>", s)
    s = redact.IP_RE.sub(lambda m: "<redacted-ip>" if redact._ip_is_private(m.group(1)) else m.group(0), s)
    for kind, rx in redact.KEY_RES:
        s = rx.sub(f"<redacted-{kind.replace(' ', '-')}>", s)
    return s


def scrub(obj):
    if isinstance(obj, str):
        return scrub_text(obj)
    if isinstance(obj, dict):
        return {scrub_text(k): scrub(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [scrub(v) for v in obj]
    return obj


def scrub_line(raw: bytes) -> tuple[bytes, bool]:
    """One JSON line, scrubbed. Unchanged lines come back byte for byte."""
    try:
        obj = json.loads(raw)
    except ValueError:
        raise PackError("a log line is not JSON")
    new = scrub(obj)
    return (raw, False) if new == obj else (json.dumps(new, ensure_ascii=False, separators=(",", ":")).encode() + b"\n", True)


def reduce_launch(path: Path) -> dict:
    lr = json.loads(path.read_text())
    code, scope, budget = lr.get("code") or {}, lr.get("scope") or {}, lr.get("budget") or {}
    switches = lr.get("test_switches") or {}
    profile = (lr.get("backend") or {}).get("profile_def") or {}
    return {**{k: lr.get(k) for k in KEEP_LAUNCH},
            "repo_head": code.get("repo_head"), "tree_clean": code.get("tree_clean"), "runner_files": code.get("files"),
            "tasks": scope.get("tasks"), "tasks_sha256": scope.get("tasks_sha256"), "seeds": scope.get("seeds"), "arms": scope.get("arms"),
            "budget_cap": budget.get("cap"), "budget_rule": budget.get("rule"),
            "test_switches_off": not any(v for v in switches.values()),
            "model_id": profile.get("model_id"), "price_per_m": profile.get("price_per_m"),
            "original_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def write_manifest(root: Path) -> dict:
    """The runner's manifest.py format: every file below root except the manifest itself."""
    files = {p.relative_to(root).as_posix(): {"sha256": mc.sha256_file(p), "bytes": p.stat().st_size}
             for p in sorted(root.rglob("*")) if p.is_file() and not p.is_symlink() and p.name != "MANIFEST.sha256.json"}
    m = {"written": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "files": len(files), "bytes": sum(v["bytes"] for v in files.values()),
         "sha256_of_list": hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest(), "entries": files}
    (root / "MANIFEST.sha256.json").write_text(json.dumps(m, indent=0))
    return m


def parse_source(text: str) -> tuple[str, Path, str, Path | None]:
    parts = text.split(":")
    if len(parts) not in (3, 4) or parts[0] not in mc.BENCHES:
        raise PackError(f"--source must be BENCH:RUN_DIR:ARM[:ATIF_DIR] with BENCH one of {', '.join(mc.BENCHES)}; got {text!r}")
    return parts[0], Path(parts[1]), parts[2], Path(parts[3]) if len(parts) == 4 and parts[3] else None


def _text(content) -> str:
    """Text of a chat message content (a string, or parts of which only the text parts are kept)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(p.get("text", "")) for p in content if isinstance(p, dict) and p.get("type") == "text")
    return ""


def traj_from_recorder(log: Path, row: dict, bench: str, folder: Path) -> bool:
    """A trajectory built from the recorder log alone, for a harness that has no exporter of its own: the task as the first user
    message the model got, then one agent step per answered model call (its text and its tool calls). No screenshots, no tool
    results: the log does not hold them. extra.source says where it comes from. False when the log has no answered call."""
    steps, first, model = [], None, None
    with open(log, "rb") as f:
        for raw in f:
            try:
                rec = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(rec, dict) or rec.get("error"):
                continue
            req, resp = rec.get("request") or {}, rec.get("response") or {}
            if first is None and isinstance(req.get("messages"), list):
                users = [m for m in req["messages"] if isinstance(m, dict) and m.get("role") == "user"]
                first = _text(users[0].get("content")) if users else ""
            choices = resp.get("choices") if isinstance(resp, dict) else None
            msg = (choices[0].get("message") or {}) if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
            model = rec.get("model_used") or rec.get("requested_model") or model
            step = {"step_id": len(steps) + 2, "source": "agent", "model_name": model, "message": _text(msg.get("content"))[:20_000]}
            calls = []
            for n, c in enumerate(msg.get("tool_calls") or []):
                fn = (c.get("function") or {}) if isinstance(c, dict) else {}
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except (TypeError, ValueError):
                    args = {"raw": str(fn.get("arguments"))[:2000]}
                calls.append({"tool_call_id": str(c.get("id") or f"c{len(steps)}_{n}"), "function_name": str(fn.get("name") or "?"),
                              "arguments": args if isinstance(args, dict) else {"value": args}})
            if calls:
                step["tool_calls"] = calls
            steps.append(step)
    if not steps:
        return False
    folder.mkdir(parents=True)
    traj = {"schema_version": "ATIF-v1.8", "session_id": folder.name,
            "agent": {"name": str(row.get("harness") or "unknown"), "version": str(row.get("harness_sha") or "unknown")[:80], "model_name": model},
            "steps": [{"step_id": 1, "source": "user", "message": (first or "")[:20_000]}] + steps,
            "extra": {"benchmark": bench, "task": row.get("task"), "seed": row.get("seed"), "attempt": row.get("attempt"),
                      "verdict": None if row.get("success") is None else ("pass" if row["success"] is True else "fail"),
                      "source": "built by the packer from the recorder log; no screenshots and no tool results"}}
    if traj["extra"]["verdict"] is None:
        del traj["extra"]["verdict"]
    (folder / "trajectory.json").write_text(json.dumps(traj, indent=1) + "\n")
    return True


def pack(a) -> dict:
    user, slug = a.submitter, a.slug
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}", user or "") or not re.fullmatch(r"[a-z0-9-]{3,40}", slug or ""):
        raise PackError("--submitter must be your Hugging Face user name, --slug 3 to 40 of a-z, 0-9 and -")
    meta = json.loads(Path(a.meta).read_text())
    unknown = set(meta) - set(meta_template())
    if unknown:
        raise PackError(f"meta.json has keys this packer does not know: {sorted(unknown)}")
    sid = f"{a.date or time.strftime('%Y%m%d', time.gmtime())}-{slug}"
    root = Path(a.out) / "submissions" / user / sid
    if root.exists():
        raise PackError(f"{root} exists already; an attempt is never overwritten")
    sources = [parse_source(s) for s in a.source]
    if not sources:
        raise PackError("no --source")
    root.mkdir(parents=True)
    redactions = {"results_rows": 0, "recorder_lines": 0}
    started, missing_traj, from_recorder = {}, [], []
    for bench in mc.BENCHES:
        mine = [s for s in sources if s[0] == bench]
        if not mine:
            continue
        out = root / "runs" / bench
        (out / "recorder").mkdir(parents=True)
        launches, lines, cells = [], [], set()
        for _, run_dir, arm, atif_dir in mine:
            if not (run_dir / "launch-record.json").is_file() or not (run_dir / arm / "results.jsonl").is_file():
                raise PackError(f"{run_dir}: launch-record.json or {arm}/results.jsonl is missing")
            launches.append(reduce_launch(run_dir / "launch-record.json"))
            with open(run_dir / arm / "results.jsonl", "rb") as f:
                for raw in f:
                    if not raw.strip():
                        continue
                    row = json.loads(raw)
                    new, changed = scrub_line(raw if raw.endswith(b"\n") else raw + b"\n")
                    redactions["results_rows"] += changed
                    lines.append(new)
                    task, seed, att = row.get("task"), row.get("seed"), row.get("attempt")
                    cells.add((task, seed))
                    log = run_dir / arm / f"{mc.stem(task, seed, att)}.llm.jsonl"
                    if log.is_file():
                        with open(log, "rb") as src, open(out / "recorder" / log.name, "wb") as dst:
                            for line in src:
                                if line.strip():
                                    new, changed = scrub_line(line if line.endswith(b"\n") else line + b"\n")
                                    redactions["recorder_lines"] += changed
                                    dst.write(new)
                    name = mc.trial(task, seed, att)
                    if atif_dir is not None and (atif_dir / name / "trajectory.json").is_file():
                        shutil.copytree(atif_dir / name, root / "atif" / bench / name)
                    elif (out / "recorder" / log.name).is_file() and traj_from_recorder(out / "recorder" / log.name, row, bench, root / "atif" / bench / name):
                        from_recorder.append(name)
                    else:
                        missing_traj.append(name)
        (out / "results.jsonl").write_bytes(b"".join(lines))
        (out / "launch-record.json").write_text(json.dumps({"schema": "mhl-launch/0.2", "launches": launches}, indent=1) + "\n")
        started[bench] = len(cells)
    heads = {l["repo_head"] for b in started for l in json.loads((root / "runs" / b / "launch-record.json").read_text())["launches"]}
    planned = meta.get("cells_planned") or {}
    sub = {"schema_version": "mhl-submission/0.2", "submission_id": sid, "submitter": user,
           **{k: meta.get(k) for k in ("display_name", "affiliation", "contact", "kind", "system_id", "operator", "skill_version", "model", "cost",
                                       "tuned_on_benchmark", "task_specific_assets", "attestation")},
           "benchmarks": [{"bench": b, "cells_planned": planned.get(b, n), "cells_started": n} for b, n in started.items()],
           "runner": {"repo": mc.REGISTRY["runner"]["repo"], "commits": sorted(h for h in heads if h), "clean": True},
           "redactions": redactions, "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "tool": TOOL}
    (root / "submission.json").write_text(json.dumps(sub, indent=1) + "\n")
    (root / "harness.json").write_text(json.dumps(meta.get("harness"), indent=1) + "\n")
    m = write_manifest(root)
    return {"root": str(root), "files": m["files"], "bytes": m["bytes"], "cells": started, "redactions": redactions,
            "attempts_without_trajectory": len(missing_traj), "trajectories_from_recorder": len(from_recorder), "runner_commits": sorted(h for h in heads if h)}


# ---- the dry-run dummy, also the base of the tests' made-up submissions ----------------------------------------------------
def tiny_png() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(b"\x00\x00")) + chunk(b"IEND", b"")


def build_fake(root: Path, user: str, sid: str, cells: dict, *, model: str = "FAKE-dry-run", system_id: str = "dummy-1.0",
               passed=lambda bench, task, seed: True, planned: dict | None = None, kind: str = "test") -> Path:
    """A made-up submission. cells: {bench: [(task, seed), ...]}. One model request and one action per attempt."""
    root.mkdir(parents=True)
    price = {"input": 0.3, "cached_input": 0.006, "output": 1.2}
    for bench, todo in cells.items():
        reg = mc.REGISTRY["benches"][bench]
        out = root / "runs" / bench
        (out / "recorder").mkdir(parents=True)
        rows = []
        for task, seed in todo:
            ok = bool(passed(bench, task, seed))
            t_in, t_out, cache = 1200 + len(task), 40, 200
            row = {"task": task, "seed": seed, "attempt": 1, "harness": "dummy", "harness_arm": "dummy", "harness_sha": "f" * 40, "model": model,
                   "success": ok, "excluded": None, "outcome": "pass" if ok else "fail", "actions": 1, "action_budget": 10, "action_budget_uncapped": 10,
                   "budget_cap": reg["budget"]["cap"], "llm_calls": 1, "tokens_in": t_in, "tokens_out": t_out, "cache_read_tokens": cache,
                   "reasoning_tokens": 0, "cost_usd": round(((t_in - cache) * price["input"] + cache * price["cached_input"] + t_out * price["output"]) / 1e6, 6),
                   "seconds": 12.5, "last_request_class": None}
            rows.append(row)
            (out / "recorder" / f"{mc.stem(task, seed, 1)}.llm.jsonl").write_text(json.dumps({
                "run_tag": f"{mc.stem(task, seed, 1)}-attempt1", "requested_model": model, "model_used": model, "error": None, "attempt": 1,
                "usage": {"input_tokens": t_in, "cache_read": cache, "cache_write": 0, "output_tokens": t_out, "reasoning_tokens": 0}}) + "\n")
            name = mc.trial(task, seed, 1)
            folder = root / "atif" / bench / name
            (folder / "images").mkdir(parents=True)
            (folder / "images" / "s001_0.png").write_bytes(tiny_png())
            (folder / "trajectory.json").write_text(json.dumps({
                "schema_version": "ATIF-v1.8", "session_id": name, "agent": {"name": "dummy", "version": "1.0", "model_name": model},
                "steps": [{"step_id": 1, "source": "user", "message": f"made-up task {task}"},
                          {"step_id": 2, "source": "agent", "model_name": model, "message": "a scripted step, no model was called",
                           "tool_calls": [{"tool_call_id": "c0", "function_name": "tap", "arguments": {"x": 1, "y": 1}}],
                           "observation": {"results": [{"source_call_id": "c0", "content": [{"type": "image", "source": {"media_type": "image/png", "path": "images/s001_0.png"}}]}]}}],
                "extra": {"benchmark": bench, "task": task, "seed": seed, "attempt": 1, "verdict": "pass" if ok else "fail"}}, indent=1) + "\n")
        (out / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        (out / "launch-record.json").write_text(json.dumps({"schema": "mhl-launch/0.2", "launches": [{
            "written": "2027-01-01T00:00:00Z", "kind": "made-up launch record", "suite": bench, "launch_mode": "dummy", "repo_head": "f" * 40,
            "tree_clean": True, "runner_files": None, "tasks": len(reg["tasks"]), "tasks_sha256": reg["tasks_sha256"],
            "seeds": sorted({s for _, s in todo}), "arms": ["dummy"], "budget_cap": reg["budget"]["cap"], "budget_rule": reg["budget"]["rule"],
            "test_switches_off": True, "model_id": model, "price_per_m": None, "original_sha256": "0" * 64}]}, indent=1) + "\n")
    meta = meta_template()
    sub = {"schema_version": "mhl-submission/0.2", "submission_id": sid, "submitter": user, "display_name": None, "affiliation": None, "contact": None,
           "kind": kind, "system_id": system_id, "operator": "agent", "skill_version": None,
           "model": {**meta["model"], "id": model, "provider": "none", "share_allowed": "yes"},
           "cost": {**meta["cost"], "price_per_million": price, "price_source": None},
           "tuned_on_benchmark": meta["tuned_on_benchmark"], "task_specific_assets": False,
           "attestation": {k: True for k in mc.ATTESTATION},
           "benchmarks": [{"bench": b, "cells_planned": (planned or {}).get(b, len(v)), "cells_started": len(v)} for b, v in cells.items()],
           "runner": {"repo": mc.REGISTRY["runner"]["repo"], "commits": ["f" * 40], "clean": True}, "redactions": None,
           "created_at": "2027-01-01T00:00:00Z", "tool": TOOL}
    (root / "submission.json").write_text(json.dumps(sub, indent=1) + "\n")
    (root / "harness.json").write_text(json.dumps({**meta["harness"], "name": "dummy", "version": "1.0"}, indent=1) + "\n")
    write_manifest(root)
    return root


def make_dummy(user: str, out: Path) -> Path:
    sid = time.strftime("%Y%m%d-dummy-%H%M%S", time.gmtime())
    aw, mw = mc.REGISTRY["benches"]["androidworld"], mc.REGISTRY["benches"]["mobileworld"]
    return build_fake(Path(out) / "submissions" / user / sid, user, sid,
                      {"androidworld": [(aw["tasks"][0], 186), (aw["tasks"][1], 186)], "mobileworld": [(mw["tasks"][0], 186)]},
                      passed=lambda bench, task, seed: task != aw["tasks"][1])


def add_cli(sub) -> None:
    p = sub.add_parser("pack", help="put runner output into contract layout")
    p.add_argument("--submitter", required=True); p.add_argument("--slug", required=True); p.add_argument("--out", required=True)
    p.add_argument("--meta", required=True); p.add_argument("--source", action="append", default=[]); p.add_argument("--date", default=None)

    def run(a) -> int:
        try:
            print(json.dumps(pack(a), indent=1))
        except (PackError, OSError, ValueError, KeyError) as e:
            print(f"pack refused: {type(e).__name__}: {e}")
            return 2
        return 0
    p.set_defaults(fn=run)
    p = sub.add_parser("meta-template", help="print an empty meta.json for pack")
    p.set_defaults(fn=lambda a: print(json.dumps(meta_template(), indent=1)) or 0)
