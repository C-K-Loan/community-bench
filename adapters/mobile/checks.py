"""The checks of the Mobile Harness Leaderboard contract (CONTRACT.md). One code base for the contributor
(`python -m cbench --adapter mobile check DIR`) and for intake (the verifier calls analyse()).

analyse(root) reads a submission folder and returns an Analysis: the findings, the cells with the one attempt
that counts, the numbers per benchmark, kind and level. Nothing is taken from the contributor that the files
allow us to compute: kind, level, which attempt counts, passed and scored counts, tokens and cost are ours.
What we cannot compute is said out loud: the pass or fail of an attempt comes from the evaluator on the
contributor's machine (verdict_source "claimed").

Every check is a function (an) -> None that adds findings. A check that crashes is a fail of its own id.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from cbench import redact
from cbench.adapter import FAIL, FLAG, PASS, SKIP, Finding
from cbench.schema import validate

HERE = Path(__file__).resolve().parent
REGISTRY = json.loads((HERE / "registry.json").read_text())
BENCHES = tuple(REGISTRY["benches"])
FAKE_PREFIX = "FAKE-"
ATTESTATION = ("all_started_attempts_included", "evidence_unchanged", "no_private_data", "may_share",
               "did_not_read_checkers", "emulator_only", "no_rerun_of_agent_failures")

MAX_FILE = 100_000_000   # the biggest recorder log of our own four full entries is 76 MB
MAX_JSON = 16 * 1024 * 1024
MAX_FILES = 25_000
MAX_BYTES = 4_000_000_000
MAX_ROWS = 2_000           # rows of one results.jsonl
MAX_LINE = 64 * 1024 * 1024
SUFFIXES = (".json", ".jsonl", ".md", ".png", ".jpg", ".jpeg")

TASK_RE = r"[A-Za-z0-9]{2,80}"
TOP_FILES = {"submission.json", "harness.json", "MANIFEST.sha256.json", "notes.md"}
PATH_RES = [re.compile(p) for p in (
    rf"^runs/({'|'.join(BENCHES)})/(results\.jsonl|launch-record\.json)$",
    rf"^runs/({'|'.join(BENCHES)})/recorder/{TASK_RE}-\d{{1,6}}-r\d{{1,2}}\.llm\.jsonl$",
    rf"^atif/({'|'.join(BENCHES)})/{TASK_RE}__s\d{{1,6}}-r\d{{1,2}}/trajectory\.json$",
    rf"^atif/({'|'.join(BENCHES)})/{TASK_RE}__s\d{{1,6}}-r\d{{1,2}}/images/[A-Za-z0-9._-]{{1,80}}\.(png|jpg|jpeg)$",
)]
MAGIC = {".png": (b"\x89PNG\r\n\x1a\n",), ".jpg": (b"\xff\xd8\xff",), ".jpeg": (b"\xff\xd8\xff",)}

# what an agent has no business touching: the evaluators of the two benchmarks
CHECKER_RE = re.compile(r"is_successful|initialize_task|generate_random_params|task_evals|android_world[./]|mobile_world[./]|"
                        r"androidworld[./]env|get_expected|expected_answer")
STATE_RE = re.compile(r"\bsqlite3\b|\bcontent\s+(insert|update|delete)\b|/data/data/|\bpm\s+clear\b|\brun-as\b")


def allowed_path(rel: str) -> bool:
    return rel in TOP_FILES or any(rx.match(rel) for rx in PATH_RES)


def stem(task, seed, attempt) -> str:
    return f"{task}-{seed}-r{attempt}"


def trial(task, seed, attempt) -> str:
    return f"{task}__s{seed}-r{attempt}"


def is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float("inf")


def _no_constant(name):
    raise ValueError(f"{name} is not JSON")


def load_json(path: Path, limit: int = MAX_JSON):
    """(value, None) or (None, why). Never raises for bad content."""
    try:
        if path.is_symlink() or not path.is_file():
            return None, "not a regular file"
        if path.stat().st_size > limit:
            return None, "too large"
        return json.loads(path.read_text(encoding="utf-8"), parse_constant=_no_constant), None
    except (ValueError, UnicodeDecodeError, RecursionError, OSError) as e:
        return None, type(e).__name__


def read_jsonl(path: Path, max_rows: int):
    """(rows, problem or None). Rows that are not objects are a problem."""
    rows = []
    try:
        if path.is_symlink() or not path.is_file():
            return [], "not a regular file"
        with open(path, "rb") as f:
            for n, raw in enumerate(f, 1):
                if len(raw) > MAX_LINE:
                    return rows, f"line {n} is over {MAX_LINE // (1024 * 1024)} MB"
                if not raw.strip():
                    continue
                if len(rows) >= max_rows:
                    return rows, f"more than {max_rows} rows"
                try:
                    row = json.loads(raw.decode("utf-8"), parse_constant=_no_constant)
                except (ValueError, UnicodeDecodeError, RecursionError) as e:
                    return rows, f"line {n}: {type(e).__name__}"
                if not isinstance(row, dict):
                    return rows, f"line {n} is not an object"
                rows.append(row)
    except OSError as e:
        return rows, type(e).__name__
    return rows, None


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class Cell:
    bench: str
    task: str
    seed: int
    attempts: list = field(default_factory=list)   # rows, sorted by attempt
    counted: dict | None = None                    # the row that counts
    passed: bool = False
    scored: bool = False
    flags: list = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    cache_read: int = 0
    cost: float | None = None
    seconds: float = 0.0
    has_log: bool = False
    has_traj: bool = False
    traj_sha: str | None = None


@dataclass
class Analysis:
    root: Path
    allow_fake: bool = False
    findings: list = field(default_factory=list)
    files: dict = field(default_factory=dict)      # rel -> (path, size)
    sub: dict = field(default_factory=dict)
    harness: dict = field(default_factory=dict)
    rows: dict = field(default_factory=dict)       # bench -> rows
    cells: dict = field(default_factory=dict)      # (bench, task, seed) -> Cell
    benches: list = field(default_factory=list)    # benches in the submission, in registry order
    kind: str = "test"
    level: str = "R0"
    fake: bool = False
    price: dict | None = None
    incomplete: bool = False
    unsafe: bool = False                           # names or sizes failed: nothing else is opened

    def add(self, id_: str, status: str, note: str = "") -> None:
        self.findings.append(Finding(id_, status, redact.strip_blobs(str(note))[:300]))

    def failed(self, id_: str) -> bool:
        return any(f.id == id_ and f.status == FAIL for f in self.findings)


CHECKS: list = []


def check(fn):
    CHECKS.append(fn)
    return fn


def some(items, n: int = 4) -> str:
    items = list(items)
    return ", ".join(str(i) for i in items[:n]) + (f" and {len(items) - n} more" if len(items) > n else "")


# ---- 1. what is in the folder ----------------------------------------------------------------------------------------
@check
def c_names(an: Analysis) -> None:
    bad, links, total = [], [], 0
    for dirpath, dirnames, filenames in __import__("os").walk(an.root, followlinks=False):
        here = Path(dirpath)
        for name in list(dirnames):
            if (here / name).is_symlink():
                links.append((here / name).relative_to(an.root).as_posix())
                dirnames.remove(name)
        for name in filenames:
            p = here / name
            rel = p.relative_to(an.root).as_posix()
            if p.is_symlink() or not p.is_file():
                links.append(rel)
                continue
            size = p.stat().st_size
            total += size
            if not allowed_path(rel) or not name.endswith(SUFFIXES):
                bad.append(rel)
            an.files[rel] = (p, size)
    big = [r for r, (_, s) in an.files.items() if s > MAX_FILE]
    if links:
        an.add("names", FAIL, f"links or special files: {some(links)}")
    if bad:
        an.add("names", FAIL, f"{len(bad)} files with a name or place the contract does not allow: {some(bad)}")
    if big or len(an.files) > MAX_FILES or total > MAX_BYTES:
        an.add("sizes", FAIL, f"over the limits ({MAX_FILE // 1_000_000} MB a file, {MAX_FILES:,} files, {MAX_BYTES // 1_000_000_000} GB): "
                              f"{len(an.files):,} files, {total // 1_000_000:,} MB" + (f", too big: {some(big)}" if big else ""))
    else:
        an.add("sizes", PASS, f"{len(an.files):,} files (the manifest included), {total // 1_000_000:,} MB")
    if links or bad:
        an.unsafe = True
    else:
        an.add("names", PASS, "only names and places the contract allows")
    wrong = []
    for rel, (p, _) in an.files.items():
        want = MAGIC.get(p.suffix)
        if want:
            with open(p, "rb") as f:
                head = f.read(8)
            if not head.startswith(want):
                wrong.append(rel)
    if wrong:
        an.unsafe = True
        an.add("images", FAIL, f"{len(wrong)} image files are not what their name says: {some(wrong)}")
    elif any(p.suffix in MAGIC for p, _ in an.files.values()):
        an.add("images", PASS, "every image file starts like a PNG or JPEG")


@check
def c_manifest(an: Analysis) -> None:
    man, why = load_json(an.root / "MANIFEST.sha256.json", 32 * 1024 * 1024)
    if why or not isinstance(man, dict) or not isinstance(man.get("entries"), dict):
        return an.add("manifest", FAIL, f"MANIFEST.sha256.json cannot be used ({why or 'no entries'}); write it with the packer")
    want = man["entries"]
    have = {r: v for r, v in an.files.items() if r != "MANIFEST.sha256.json"}
    missing, extra = sorted(set(want) - set(have)), sorted(set(have) - set(want))
    changed = []
    for rel in sorted(set(want) & set(have)):
        e = want[rel]
        if not isinstance(e, dict) or e.get("bytes") != have[rel][1] or e.get("sha256") != sha256_file(have[rel][0]):
            changed.append(rel)
    if missing or extra or changed:
        return an.add("manifest", FAIL, f"manifest and folder differ: {len(missing)} missing, {len(extra)} not listed, {len(changed)} changed; "
                                        f"first: {some((missing + extra + changed), 2)}")
    an.add("manifest", PASS, f"all {len(have):,} files are as the manifest lists them")


# ---- 2. the two files the contributor writes -------------------------------------------------------------------------
@check
def c_fields(an: Analysis) -> None:
    for name, schema in (("submission.json", "submission.schema.json"), ("harness.json", "harness.schema.json")):
        obj, why = load_json(an.root / name)
        if why or not isinstance(obj, dict):
            an.add("fields", FAIL, f"{name}: {why or 'not an object'}")
            continue
        errs = validate(obj, json.loads((HERE / "schemas" / schema).read_text()))
        if errs:
            an.add("fields", FAIL, f"{name}: {len(errs)} problems, first: {errs[0]}")
        if name == "submission.json":
            an.sub = obj
        else:
            an.harness = obj
    if not an.failed("fields"):
        an.add("fields", PASS, "submission.json and harness.json have every field of the contract")
    s = an.sub
    user, sid = an.root.parent.name, an.root.name
    if s and (s.get("submitter") != user or s.get("submission_id") != sid):
        an.add("ids", FAIL, "submitter and submission_id must be the names of the two folders")
    elif s:
        an.add("ids", PASS, f"{user}/{sid}")
    model = s.get("model") if isinstance(s.get("model"), dict) else {}
    an.fake = str(model.get("id", "")).startswith(FAKE_PREFIX)
    if an.fake:
        an.add("fake_model", FLAG if an.allow_fake else FAIL,
               "FAKE- model id, allowed for test data" if an.allow_fake else "a FAKE- model id is test data and is refused")
    cost = s.get("cost") if isinstance(s.get("cost"), dict) else {}
    p = cost.get("price_per_million")
    if isinstance(p, dict) and all(is_num(p.get(k)) and 0 <= p[k] <= 10_000 for k in ("input", "cached_input", "output")):
        an.price = p
        if not isinstance(cost.get("price_source"), dict):
            an.add("price_source", FLAG, "prices without price_source (the provider's page and the day you read it): a maintainer looks them up")
    h = an.harness or {}
    if h.get("public") is True and not (h.get("repo") and h.get("commit")):
        an.add("harness_code", FLAG, "harness.json says public but gives no repo or no commit: nobody can read the code that ran; no rank until both are there")
    elif an.harness is not None and h.get("public") is not True:
        an.add("harness_code", FLAG, "harness code is not public: the row is marked 'code not checked' and cannot be ranked")


@check
def c_attestation(an: Analysis) -> None:
    if not an.sub:
        return an.add("attestation", SKIP, "no submission.json")
    att = an.sub.get("attestation") if isinstance(an.sub.get("attestation"), dict) else {}
    no = [k for k in ATTESTATION if att.get(k) is not True]
    if no:
        an.add("attestation", FAIL, f"not confirmed: {some(no, 7)}")
    else:
        an.add("attestation", PASS, "all seven statements confirmed by the submitter")
    model = an.sub.get("model") if isinstance(an.sub.get("model"), dict) else {}
    if model.get("share_allowed") != "yes":
        an.add("terms", FAIL, "model.share_allowed must be yes: read the provider's terms on sharing outputs first")
    else:
        an.add("terms", PASS, "the submitter says the provider's terms allow sharing the outputs")
    if an.harness and an.harness.get("changes_to_runner") != "none":
        an.add("runner_unchanged", FAIL, "harness.json changes_to_runner must be none")
    if an.harness and an.harness.get("action_budget_rule") != "runner":
        an.add("runner_unchanged", FAIL, "harness.json action_budget_rule must be runner")
    if an.sub.get("task_specific_assets") is True:
        an.add("task_specific", FAIL, "task_specific_assets is true: a harness with skills or prompts written for named benchmark tasks is not accepted")


# ---- 3. the runner's record ------------------------------------------------------------------------------------------
@check
def c_runner_pin(an: Analysis) -> None:
    listed = [b["bench"] for b in an.sub.get("benchmarks", []) if isinstance(b, dict) and b.get("bench") in BENCHES] if an.sub else []
    an.benches = [b for b in BENCHES if b in listed]
    if not an.benches:
        return an.add("runner_pin", SKIP, "no benchmark listed in submission.json")
    registered = REGISTRY["runner"]["commits"]
    problems, unregistered = [], []
    for bench in an.benches:
        reg = REGISTRY["benches"][bench]
        rec, why = load_json(an.root / "runs" / bench / "launch-record.json")
        launches = rec.get("launches") if isinstance(rec, dict) else None
        if why or not isinstance(launches, list) or not launches or len(launches) > 20:
            problems.append(f"{bench}: launch-record.json cannot be used ({why or 'no launches'})")
            continue
        seeds = set()
        for n, launch in enumerate(launches, 1):
            where = f"{bench} launch {n}"
            if not isinstance(launch, dict):
                problems.append(f"{where}: not an object")
                continue
            if launch.get("tree_clean") is not True:
                problems.append(f"{where}: the runner checkout was not clean")
            if launch.get("tasks_sha256") != reg["tasks_sha256"] or launch.get("tasks") != len(reg["tasks"]):
                problems.append(f"{where}: the task list is not the registered one")
            if launch.get("budget_cap") != reg["budget"]["cap"]:
                problems.append(f"{where}: the action budget cap is {launch.get('budget_cap')!r}, registered is {reg['budget']['cap']}")
            if launch.get("test_switches_off") is not True:
                problems.append(f"{where}: a test switch of the runner was on")
            head = launch.get("repo_head")
            if not (isinstance(head, str) and re.fullmatch(r"[0-9a-f]{40}", head)):
                problems.append(f"{where}: no runner commit")
            elif head not in registered:
                unregistered.append(head[:12])
            if head not in ((an.sub.get("runner") or {}).get("commits") or []):
                problems.append(f"{where}: its runner commit is not listed in submission.json runner.commits")
            seeds |= {s for s in launch.get("seeds", []) if is_int(s)} if isinstance(launch.get("seeds"), list) else set()
        if seeds - set(reg["seeds"]):
            problems.append(f"{bench}: seeds {sorted(seeds - set(reg['seeds']))} are not registered seeds")
    if problems:
        an.add("runner_pin", FAIL, f"{len(problems)} problems, first: {problems[0]}")
    elif unregistered:
        an.add("runner_pin", FLAG, "runner commit " + some(sorted(set(unregistered)), 3) + " is not a registered commit"
               + ("" if registered else " (no commit is registered yet: the public runner is not released)") + "; no rank until it is")
    else:
        an.add("runner_pin", PASS, "registered runner commit, clean checkout, registered task lists and budget cap")


# ---- 4. rows, cells, the one try ---------------------------------------------------------------------------------------
@check
def c_rows(an: Analysis) -> None:
    problems = []
    for bench in an.benches:
        reg = REGISTRY["benches"][bench]
        rows, why = read_jsonl(an.root / "runs" / bench / "results.jsonl", MAX_ROWS)
        if why:
            problems.append(f"{bench}: results.jsonl: {why}")
            continue
        tasks, seen = set(reg["tasks"]), set()
        for n, r in enumerate(rows, 1):
            key = (r.get("task"), r.get("seed"), r.get("attempt"))
            if r.get("task") not in tasks or r.get("seed") not in reg["seeds"] or not is_int(r.get("attempt")) or not 1 <= r["attempt"] <= 9:
                problems.append(f"{bench} row {n}: task, seed or attempt is not in the registered lists")
            elif key in seen:
                problems.append(f"{bench}: two rows for {stem(*key)}")
            else:
                seen.add(key)
                an.cells.setdefault((bench, r["task"], r["seed"]), Cell(bench, r["task"], r["seed"])).attempts.append(r)
            if r.get("success") not in (True, False, None) or not (r.get("excluded") is None or isinstance(r.get("excluded"), str)):
                problems.append(f"{bench} row {n}: success or excluded has a value the runner never writes")
        an.rows[bench] = rows
    if problems:
        return an.add("rows", FAIL, f"{len(problems)} problems, first: {problems[0]}")
    an.add("rows", PASS, f"{sum(len(r) for r in an.rows.values())} attempt rows, all of registered tasks and seeds")


def excluded_row(r: dict) -> bool:
    return bool(r.get("excluded"))


@check
def c_one_try(an: Analysis) -> None:
    """Which attempt counts is decided here, by the contract's rules 1 to 4, never by the submitter."""
    if an.failed("rows"):
        return an.add("one_try", SKIP, "rows could not be read")
    problems, odd = [], []
    for key, cell in sorted(an.cells.items()):
        cell.attempts.sort(key=lambda r: r["attempt"])
        name = f"{cell.bench} {cell.task} seed {cell.seed}"
        if [r["attempt"] for r in cell.attempts] != list(range(1, len(cell.attempts) + 1)):
            problems.append(f"{name}: attempts are not 1, 2, ... without a gap (an attempt is missing)")
            continue
        for i, r in enumerate(cell.attempts):
            if not excluded_row(r):
                cell.counted = r
                if i + 1 < len(cell.attempts):
                    problems.append(f"{name}: another attempt after the one that counts (a rerun after an agent result)")
                break
        if len(cell.attempts) > 2:
            odd.append(f"{name}: {len(cell.attempts)} attempts")
        for r in cell.attempts:
            if excluded_row(r) and r.get("success") is not None:
                problems.append(f"{name}: attempt {r['attempt']} is excluded but has a verdict")
            if excluded_row(r) and (r.get("llm_calls") or 0) > 0 and (r.get("actions") or 0) > 0:
                cell.flags.append("excluded_after_actions")
        if cell.counted is not None:
            r = cell.counted
            cell.scored = r.get("success") is not None
            cell.passed = r.get("success") is True
            if not cell.scored:
                problems.append(f"{name}: the attempt that counts has no verdict and is not excluded")
    if problems:
        return an.add("one_try", FAIL, f"{len(problems)} cells break the one-try rule, first: {problems[0]}")
    acted = [c for c in an.cells.values() if "excluded_after_actions" in c.flags]
    if acted:
        an.add("excluded_attempts", FLAG, f"{len(acted)} excluded attempts in which the agent had already acted; a maintainer reads why: "
               + some(f"{c.task} s{c.seed}" for c in acted))
    if odd:
        an.add("one_try", FLAG, f"more than one rerun for a bench fault: {some(odd, 3)}")
    else:
        an.add("one_try", PASS, f"one counted attempt in each of {sum(c.counted is not None for c in an.cells.values())} cells; "
                                f"{sum(len(c.attempts) > 1 for c in an.cells.values())} cells rerun after a bench fault")


@check
def c_coverage(an: Analysis) -> None:
    if not an.sub or an.failed("rows"):
        return an.add("coverage", SKIP, "rows could not be read")
    problems, partial = [], []
    for b in an.sub.get("benchmarks", []):
        bench = b.get("bench")
        if bench not in an.benches:
            continue
        reg = REGISTRY["benches"][bench]
        full = len(reg["tasks"]) * len(reg["seeds"])
        started = sum(1 for k in an.cells if k[0] == bench)
        planned = b.get("cells_planned")
        if not is_int(planned) or not 1 <= planned <= full:
            problems.append(f"{bench}: cells_planned must be between 1 and {full}")
            continue
        if b.get("cells_started") != started and is_int(b.get("cells_started")) and b["cells_started"] > started:
            an.incomplete = True
            problems.append(f"{bench}: cells_started says {b['cells_started']}, the folder has rows for {started}")
        elif started > planned:
            problems.append(f"{bench}: rows for {started} cells, but only {planned} were planned")
        elif started < planned:
            problems.append(f"{bench}: {planned} cells planned, rows for only {started}: hand in every cell you planned, also the fails")
        if planned < full:
            partial.append(f"{bench} {planned} of {full}")
    if problems:
        return an.add("coverage", FAIL, f"first: {problems[0]}")
    if partial:
        an.add("coverage", FLAG, f"partial entry, shown without a rank: {some(partial)}")
    else:
        an.add("coverage", PASS, "every cell of every listed benchmark has its attempt")


def recompute_outcome(row: dict) -> str:
    """The runner's own rule (run_v4.outcome), on the row as submitted."""
    if row.get("excluded"):
        return "infra_excluded"
    if row.get("success"):
        return "pass"
    if row.get("outcome") in ("fail_timeout", "harness_error"):
        return row["outcome"]
    scored = row.get("success") is not None
    if not scored and (row.get("agent_error") or row.get("agent_status") in ("agent-error", "error")):
        return "harness_error"
    if (row.get("budget") if isinstance(row.get("budget"), dict) else {}).get("budget_terminated") or row.get("forced_stop"):
        return "fail_budget_exhausted"
    return "fail"


@check
def c_outcome(an: Analysis) -> None:
    if an.failed("rows"):
        return an.add("outcome", SKIP, "rows could not be read")
    bad = [stem(r["task"], r["seed"], r["attempt"]) for rows in an.rows.values() for r in rows
           if r.get("outcome") is not None and r.get("outcome") != recompute_outcome(r)]
    if bad:
        an.add("outcome", FAIL, f"the outcome label of {len(bad)} rows is not what the runner's rule gives for that row: {some(bad)}")
    else:
        an.add("outcome", PASS, "outcome labels are the ones the runner's rule gives")


@check
def c_budget(an: Analysis) -> None:
    if an.failed("rows"):
        return an.add("budget", SKIP, "rows could not be read")
    over, wrong = [], []
    for cell in an.cells.values():
        r = cell.counted
        if r is None:
            continue
        reg = REGISTRY["benches"][cell.bench]["budget"]
        budget, actions = r.get("action_budget"), r.get("actions")
        if r.get("ran_agent") is False or (budget is None and actions is None and not r.get("llm_calls")):
            continue  # the agent never started: nothing to count
        if not is_int(budget) or not 1 <= budget <= reg["max"] or r.get("budget_cap") not in (None, reg["cap"]):
            wrong.append(f"{cell.task} s{cell.seed}")
        elif is_int(actions) and actions > budget:
            over.append(f"{cell.task} s{cell.seed}")
            if cell.passed:
                cell.passed = False
            cell.flags.append("over_budget")
    if wrong:
        an.add("budget", FAIL, f"{len(wrong)} rows with an action budget the runner's rule cannot give: {some(wrong)}")
    elif over:
        an.add("budget", FLAG, f"{len(over)} cells used more actions than their budget and count as fail: {some(over)}")
    else:
        an.add("budget", PASS, "no counted attempt used more actions than its budget")


# ---- 5. the recorder logs: tokens, model, cost ---------------------------------------------------------------------------
@check
def c_recorder(an: Analysis) -> None:
    if an.failed("rows") or an.unsafe:
        return an.add("recorder", SKIP, "rows could not be read")
    model_id = (an.sub.get("model") or {}).get("id") if an.sub else None
    mismatch, models, missing, unreadable, cost_off, n = [], set(), [], [], [], 0
    for cell in an.cells.values():
        for r in cell.attempts:
            name = stem(r["task"], r["seed"], r["attempt"])
            path = an.root / "runs" / cell.bench / "recorder" / f"{name}.llm.jsonl"
            counted = r is cell.counted
            if not path.is_file():
                if counted and (r.get("llm_calls") or 0) > 0:
                    missing.append(name)
                continue
            rows, why = read_jsonl(path, 5_000)
            if why:
                unreadable.append(f"{name}: {why}")
                continue
            n += 1
            use = [x.get("usage") if isinstance(x.get("usage"), dict) else {} for x in rows]

            def total(key):
                return sum(u[key] for u in use if is_int(u.get(key)) and u[key] >= 0)
            t_in, t_out, t_cache = total("input_tokens"), total("output_tokens"), total("cache_read")
            for what, want, got in (("tokens_in", r.get("tokens_in"), t_in), ("tokens_out", r.get("tokens_out"), t_out), ("cache_read_tokens", r.get("cache_read_tokens"), t_cache)):
                if want is not None and want != got:
                    mismatch.append(f"{name} ({what}: row {want}, log {got})")
                    break
            else:
                # the runner counts the log's lines when it writes the row; a request that was cut off after that is logged later, with an error and no tokens
                calls, ended = r.get("llm_calls"), sum(1 for x in rows if not x.get("error"))
                if calls is not None and not (ended <= calls <= len(rows)):
                    mismatch.append(f"{name} (llm_calls: row {calls}, log {len(rows)} requests, {ended} without error)")
            models |= {x[k] for x in rows for k in ("requested_model", "model_used") if isinstance(x.get(k), str)}
            if counted:
                cell.has_log = True
                cell.tokens_in, cell.tokens_out, cell.cache_read = t_in, t_out, t_cache
                if an.price:
                    cell.cost = round((max(t_in - t_cache, 0) * an.price["input"] + t_cache * an.price["cached_input"] + t_out * an.price["output"]) / 1e6, 6)
                    claimed = r.get("cost_usd")
                    if is_num(claimed) and abs(claimed - cell.cost) > 1e-5 + 1e-3 * cell.cost:
                        cost_off.append(name)
        if cell.counted is not None and is_num(cell.counted.get("seconds")) and cell.counted["seconds"] >= 0:
            cell.seconds = float(cell.counted["seconds"])
    if unreadable:
        return an.add("recorder", FAIL, f"{len(unreadable)} recorder logs cannot be read: {some(unreadable, 2)}")
    if mismatch:
        an.add("recorder", FAIL, f"tokens or request counts of {len(mismatch)} rows differ from their recorder log: {some(mismatch)}")
    elif missing:
        an.add("recorder", FLAG, f"{len(missing)} counted attempts with model requests have no recorder log; level stays R1: {some(missing)}")
    else:
        an.add("recorder", PASS, f"tokens and request counts of {n} attempts equal their recorder logs")
    others = sorted(m for m in models if m != model_id)
    if others:
        an.add("model", FAIL, f"the recorder logs name models other than model.id: {some(others, 3)}")
    elif models:
        an.add("model", PASS, "every recorded request went to model.id")
    row_models = {r.get("model") for rows in an.rows.values() for r in rows if r.get("model")}
    if row_models - {model_id}:
        an.add("model", FAIL, f"results rows name models other than model.id: {some(sorted(map(str, row_models - {model_id})), 3)}")
    if cost_off:
        an.add("cost", FLAG, f"cost of {len(cost_off)} rows is not tokens times the declared prices; the board shows our sum: {some(cost_off)}")
    elif an.price:
        an.add("cost", PASS, "cost recomputed from recorder tokens and the declared prices")
    else:
        an.add("cost", SKIP, "no price table: no cost is shown")


# ---- 6. trajectories -----------------------------------------------------------------------------------------------------
def _tool_text(step: dict) -> str:
    calls = step.get("tool_calls") if isinstance(step.get("tool_calls"), list) else []
    native = (step.get("extra") or {}).get("native_tool_calls") if isinstance(step.get("extra"), dict) else None
    try:
        return json.dumps([calls, native if isinstance(native, list) else []])[:200_000]
    except (TypeError, ValueError):
        return ""


@check
def c_atif(an: Analysis) -> None:
    if an.failed("rows") or an.unsafe:
        return an.add("atif", SKIP, "rows could not be read")
    bad, missing, wrong_verdict, checker, state, n = [], [], [], [], [], 0
    last_image: dict[str, set] = {}
    known = set()
    for cell in an.cells.values():
        for r in cell.attempts:
            name = trial(r["task"], r["seed"], r["attempt"])
            folder = an.root / "atif" / cell.bench / name
            known.add(f"atif/{cell.bench}/{name}")
            if not (folder / "trajectory.json").is_file():
                if r is cell.counted and (r.get("llm_calls") or 0) > 0:
                    missing.append(name)
                continue
            t, why = load_json(folder / "trajectory.json", MAX_FILE)
            steps = t.get("steps") if isinstance(t, dict) else None
            if why or not isinstance(steps, list) or not str(t.get("schema_version", "")).startswith("ATIF-v1.") or t.get("session_id") != name \
                    or not all(isinstance(s, dict) for s in steps):
                bad.append(f"{name}: {why or 'not an ATIF v1 trajectory of this trial'}")
                continue
            n += 1
            extra = t.get("extra") if isinstance(t.get("extra"), dict) else {}
            if ("verdict" in extra and r.get("success") is not None and (extra["verdict"] == "pass") != (r["success"] is True)) or \
                    any(k in extra and extra[k] != r[k] for k in ("task", "seed", "attempt")):
                wrong_verdict.append(name)
            refs = set(re.findall(r"images/[A-Za-z0-9._-]{1,80}\.(?:png|jpg|jpeg)", json.dumps(steps)))
            lost = [x for x in refs if not (folder / x).is_file()]
            if lost:
                bad.append(f"{name}: {len(lost)} images the trajectory points to are not there")
                continue
            tools = [_tool_text(s) for s in steps if s.get("source") == "agent"]
            if any(CHECKER_RE.search(x) for x in tools):
                checker.append(name)
            if any(STATE_RE.search(x) for x in tools):
                state.append(name)
            if r is cell.counted:
                cell.has_traj = True
                cell.traj_sha = sha256_file(folder / "trajectory.json")
                imgs = sorted(p for p in (folder / "images").iterdir()) if (folder / "images").is_dir() else []
                if imgs:
                    last_image.setdefault(sha256_file(imgs[-1]), set()).add(cell.task)
    stray = sorted({"/".join(rel.split("/")[:3]) for rel in an.files if rel.startswith("atif/")} - known)
    if stray:
        bad.append(f"{len(stray)} trajectory folders without a results row, first {stray[0]}")
    if bad:
        return an.add("atif", FAIL, f"{len(bad)} problems, first: {bad[0]}")
    if wrong_verdict:
        return an.add("atif", FAIL, f"{len(wrong_verdict)} trajectories name another task, seed, attempt or verdict than their row: {some(wrong_verdict)}")
    if missing:
        an.add("atif", FLAG, f"{len(missing)} counted attempts have no trajectory; level stays R1: {some(missing)}")
    else:
        an.add("atif", PASS, f"{n} trajectories read; each belongs to its row and its images are there")
    if checker:
        an.add("cheat_checker_access", FAIL, f"tool calls in {len(checker)} trajectories name evaluator code or task definitions: {some(checker)}")
    elif n:
        an.add("cheat_checker_access", PASS, "no tool call names evaluator code or task definitions")
    if state:
        an.add("cheat_state_edit", FLAG, f"tool calls in {len(state)} trajectories touch app data directly (sqlite3, content provider, /data/data): {some(state)}")
    reused = [tasks for tasks in last_image.values() if len(tasks) > 3]
    if reused:
        an.add("cheat_reused_screen", FLAG, f"the same last screenshot in {sum(map(len, reused))} trajectories of different tasks")


# ---- 7. private data -------------------------------------------------------------------------------------------------------
HARD = ("api key", "hugging face token", "github token", "aws key", "slack token", "google key", "private key", "bearer token",
        "secret assignment", "not UTF-8 text", "home path")


@check
def c_privacy(an: Analysis) -> None:
    """Keys and home paths are a fail in every file. An email address or a private IP in the evidence (logs, trajectories) is a
    flag: the apps of the emulator are full of made-up contacts, and a person has to look. In the two files the submitter
    writes, they are a fail."""
    if an.unsafe:
        return an.add("privacy", SKIP, "names or sizes failed")
    hard, soft = {}, {}
    for rel, (p, _) in sorted(an.files.items()):
        if p.suffix not in (".json", ".jsonl", ".md") or rel == "MANIFEST.sha256.json":
            continue
        own = rel in ("submission.json", "harness.json", "notes.md")
        for kind in redact.scan_file(p):
            (hard if kind in HARD or own else soft).setdefault(kind, []).append(rel)
    if hard:
        an.add("privacy", FAIL, "; ".join(f"{kind} in {len(v)} files (first {v[0]})" for kind, v in sorted(hard.items()))
               + ". A real key must be replaced at its provider, not only removed here")
    else:
        an.add("privacy", PASS, "no key, token or home folder in any text file")
    if soft:
        an.add("privacy_review", FLAG, "; ".join(f"{kind} in {len(v)} evidence files (first {v[0]})" for kind, v in sorted(soft.items()))
               + ": made-up data of the emulator's apps is fine, a real person's is not")


# ---- 8. kind and level: computed, never declared --------------------------------------------------------------------------
@check
def c_kind_level(an: Analysis) -> None:
    fixed = REGISTRY["fixed_model"]
    model = an.sub.get("model") if isinstance(an.sub.get("model"), dict) else {}
    declared = an.sub.get("kind")
    if declared == "test" or an.fake:
        an.kind = "test"
    elif all(model.get(k) == fixed[k] for k in ("id", "endpoint_type", "thinking")):
        an.kind = "fixed"
    else:
        an.kind = "other_model"
    if declared not in (None, an.kind):
        an.add("kind", FLAG, f"declared kind {declared!r}, the files say {an.kind}: the board shows {an.kind}")
    else:
        an.add("kind", PASS, f"kind {an.kind}")
    counted = [c for c in an.cells.values() if c.counted is not None]
    if not counted or an.failed("rows") or an.failed("manifest") or an.failed("runner_pin"):
        an.level = "R0"
    elif all(c.has_log and c.has_traj for c in counted if (c.counted.get("llm_calls") or 0) > 0) and not an.failed("atif") and not an.failed("recorder"):
        an.level = "R2"
    else:
        an.level = "R1"
    why = ("the recorder check failed" if an.failed("recorder") else "the trajectory check failed" if an.failed("atif")
           else "a counted attempt has no recorder log or no trajectory")
    an.add("level", PASS, {"R0": "level R0: rows, manifest or launch records could not be checked", "R1": f"level R1: rows are consistent, but {why}",
                           "R2": "level R2: every counted attempt has its recorder log and trajectory"}[an.level])


def analyse(root, *, allow_fake: bool = False) -> Analysis:
    an = Analysis(Path(root), allow_fake=allow_fake)
    for fn in CHECKS:
        try:
            fn(an)
        except Exception as e:  # a check that crashes is a fail, and what it guards is not trusted
            an.unsafe = an.unsafe or fn is c_names
            an.add(fn.__name__[2:], FAIL, f"the check itself failed: {type(e).__name__}: {e}")
    return an


def bench_numbers(an: Analysis) -> list[dict]:
    out = []
    declared = {b.get("bench"): b for b in an.sub.get("benchmarks", []) if isinstance(b, dict)} if an.sub else {}
    for bench in an.benches:
        reg = REGISTRY["benches"][bench]
        cells = [c for k, c in an.cells.items() if k[0] == bench]
        full = len(reg["tasks"]) * len(reg["seeds"])
        costs = [c.cost for c in cells if c.cost is not None]
        planned = declared.get(bench, {}).get("cells_planned")
        out.append({"bench": bench, "cells_full": full, "planned": planned if is_int(planned) else 0, "started": len(cells),
                    "scored": sum(c.scored for c in cells), "passed": sum(c.passed for c in cells),
                    "excluded": sum(1 for c in cells if not c.scored),
                    "full": len(cells) == full and planned == full,
                    "tokens_in": sum(c.tokens_in for c in cells), "tokens_out": sum(c.tokens_out for c in cells),
                    "cost_usd": round(sum(costs), 4) if costs and an.price else None,
                    "seconds": round(sum(c.seconds for c in cells), 1)})
    return out
