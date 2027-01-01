"""What a benchmark has to bring: one Adapter. The core (hub, watch, fetch, verify shell, prepublish, approve, CLI)
never looks inside a run; everything that knows the benchmark lives in a subclass of Adapter.

    adapter = load("mobile")                    # adapters/mobile/adapter.py in this repo
    adapter = load("/abs/path/to/adapter_dir")  # a folder with adapter.py that defines ADAPTER

Rules the core keeps for every adapter:
- kind, level and every number on the board are computed by the adapter from the files, never taken from the contributor;
- the privacy patterns of the core are a floor: an adapter adds patterns, it cannot remove one;
- the verify job loads the adapter from the maintainer's checkout, never from a pull request.
"""
from __future__ import annotations

import importlib.util
import re
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PASS, FAIL, FLAG, SKIP = "pass", "fail", "flag", "skip"
STATUSES = (PASS, FAIL, FLAG, SKIP)
VERDICT_SOURCES = ("rescored", "claimed", "sample_rerun")


@dataclass(frozen=True)
class Finding:
    id: str
    status: str
    note: str = ""

    def __post_init__(self):
        if self.status not in STATUSES:
            raise ValueError(f"bad status {self.status!r}")


@dataclass(frozen=True)
class Limits:
    max_files: int = 2000
    max_tree_bytes: int = 500_000_000
    max_file_bytes: int = 25_000_000
    max_json_bytes: int = 8 * 1024 * 1024
    allowed_suffixes: tuple = (".json", ".jsonl", ".md")


class Adapter:
    # identity
    name: str = ""                       # [a-z0-9-], used in lock and state file names
    title_prefix: str = ""               # start of every pull request title, e.g. "[mhl] "
    verifier_version: str = "cbench-0.1"
    # how the pass/fail or score on the board came about. Rows with different sources never share one ranking.
    verdict_source: str = "claimed"
    # False only for report and board schemas that are older than the core and have no verdict_source field: the core then
    # does not add the field, and the adapter's board page has to say where the verdict is from.
    names_verdict_source: bool = True
    # people and limits
    writes_page: bool = True             # False: the board stays in the results repo, the bot never writes to the page
    maintainers: tuple = ()              # hub user names; the first is the one whose own tests do not wait
    max_open_per_author: int = 3
    checks_per_day: int = 12
    checks_per_day_all: int = 60         # all authors together in 24 hours (the first maintainer does not count)
    maintainer_checks_per_day: int = 40
    board_url: str = ""
    limits: Limits = Limits()
    # hub: role -> (repo type, repo id with {owner})
    hf_repos: dict = {}
    # files
    schema_dir: Path = REPO_ROOT / "schemas"     # must hold report.schema.json and board.schema.json
    report_schema_id: str = "cbench-report/1"
    board_schema_id: str = "cbench-board/1"
    # extra privacy patterns, (kind, compiled regex); added to the core list
    extra_privacy: tuple = ()
    # folders the sandbox needs read-only besides the core and this adapter (absolute paths)
    sandbox_ro: tuple = ()
    user_re = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
    submission_id_re = re.compile(r"^[0-9]{8}-[a-z0-9-]{3,40}$")

    # ---- intake -------------------------------------------------------------------------------------------------
    def listed_units(self, sub: dict) -> list[str]:
        """Relative paths (inside the submission folder) that submission.json says must be there. Raise
        common.Refused for a list that cannot be read. Fetch waits (incomplete) until all exist."""
        raise NotImplementedError

    def prepare(self, ctx) -> None:
        """Check the trusted inputs of the verify job (benchmark at its pinned commit, registered hashes, pinned
        packages). Raise RuntimeError when something of ours is not as registered: then nothing is judged."""

    def build_report(self, ctx) -> dict:
        """The whole report for the fetched folder ctx.in_dir. ctx has in_dir, work, pr, sha, author, allow_fake,
        opts (adapter options from the command line). Use verify.prelude(ctx) for the common first checks."""
        raise NotImplementedError

    def empty_report(self) -> dict:
        """The adapter's own report fields with empty values: used for a crash report. Core fields are added."""
        return {}

    def report_limits_errors(self, rep: dict) -> list[str]:
        return []

    def board_limits_errors(self, board: dict) -> list[str]:
        return []

    # ---- board --------------------------------------------------------------------------------------------------
    def is_dry_run(self, rep: dict) -> bool:
        return False

    def pending_entry(self, rep: dict, now: str) -> dict:
        raise NotImplementedError

    def dry_run_text(self, rep: dict) -> str | None:
        """The bot's answer to the dry-run dummy, for an adapter with its own text. None: the core's text."""
        return None

    def pending_note(self, rep: dict) -> str:
        """The end of the board's change line for a new gray entry."""
        return str(rep["kind"])

    def passed_text(self, rep: dict) -> str | None:
        """The whole answer to a pass, for an adapter that has its own text. None: the core's text with passed_lines."""
        return None

    def passed_lines(self, rep: dict) -> list[str]:
        """Lines of the bot's answer to a pass, between the greeting and the board link."""
        return []

    def already_in(self, rep: dict, rows: list[dict]) -> str | None:
        """Why this submission cannot stand next to the accepted rows (its own older rows are not passed in)."""
        return None

    def report_files(self, rep: dict) -> dict[str, str]:
        """{path inside the submission folder: sha256} of every file the report vouches for."""
        raise NotImplementedError

    def files_differ(self, rep: dict, have: dict) -> list[str]:
        """What differs between the downloaded submission folder ({path: sha256}) and what the report vouches for."""
        want = dict(self.report_files(rep))
        return sorted(k for k in want if have.get(k) != want[k]) + sorted(k for k in have if k not in want and not self.unvouched_ok(k))

    def vouched(self, rep: dict) -> int:
        """How many files the report vouches for. A pass with none is never published."""
        return len(self.report_files(rep))

    def unvouched_ok(self, rel: str) -> bool:
        """May a file be in the submission folder that the report has no hash for? Default: no file may."""
        return False

    def index_rows(self, rep: dict, sub_dir: Path, rel_root: str, now: str) -> list[dict]:
        """Rows for runs:index.jsonl. Every row needs `path` (starts with rel_root + "/") and `author`."""
        raise NotImplementedError

    def on_approve(self, entry: dict, rep: dict, sub_dir: Path, rows: list[dict], *, own_runs: bool) -> None:
        """Last changes to the board entry when it becomes approved."""

    # ---- contributor side ---------------------------------------------------------------------------------------
    def run_checks(self, root: Path, **opts) -> list[Finding]:
        raise NotImplementedError

    def pack(self, args) -> dict:
        raise NotImplementedError

    def make_dummy(self, user: str, out: Path) -> Path:
        raise NotImplementedError

    def make_title(self, sub: dict) -> str:
        return f"{self.title_prefix}{sub['submitter']}/{sub['submission_id']}"

    def add_cli(self, sub_parsers) -> None:
        """Extra arguments or commands for `python -m cbench`."""


def check_adapter(a: Adapter) -> Adapter:
    if not re.fullmatch(r"[a-z0-9-]{2,40}", a.name or ""):
        raise ValueError(f"adapter name {a.name!r} must be [a-z0-9-]")
    if a.verdict_source not in VERDICT_SOURCES:
        raise ValueError(f"verdict_source {a.verdict_source!r} is not one of {VERDICT_SOURCES}")
    if not a.title_prefix or not a.maintainers:
        raise ValueError("an adapter needs title_prefix and at least one maintainer")
    for need in ("report.schema.json", "board.schema.json"):
        if not (Path(a.schema_dir) / need).is_file():
            raise ValueError(f"adapter {a.name}: {need} missing in {a.schema_dir}")
    return a


def load(spec: str) -> Adapter:
    """`name` -> adapters/<name>/adapter.py of this repo; a path -> <path>/adapter.py. The module defines ADAPTER."""
    if not spec:
        raise ValueError("no adapter given: use --adapter NAME or set CBENCH_ADAPTER")
    folder = Path(spec) if ("/" in spec or Path(spec).is_dir()) else REPO_ROOT / "adapters" / spec
    path = folder / "adapter.py"
    if not path.is_file():
        raise ValueError(f"no adapter at {path}")
    mod_name = "cbench_adapter_" + re.sub(r"[^a-z0-9_]", "_", folder.resolve().name.lower())
    import sys
    if mod_name in sys.modules:
        return sys.modules[mod_name].ADAPTER
    if str(folder.resolve()) not in sys.path:
        sys.path.insert(0, str(folder.resolve()))
    mod_spec = importlib.util.spec_from_file_location(mod_name, path)
    mod = importlib.util.module_from_spec(mod_spec)
    sys.modules[mod_name] = mod
    try:
        mod_spec.loader.exec_module(mod)
    except BaseException:
        sys.modules.pop(mod_name, None)
        raise
    return check_adapter(mod.ADAPTER)
