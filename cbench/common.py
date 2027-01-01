"""Shared helpers of the core: the adapter in use, limits, hashing, text limits, schema access, the board file.

Nothing here executes contributor data. Contributor strings that reach a report or a comment go through
`clean_text`, which keeps printable ASCII only and cuts the length.
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import re
import time
from pathlib import Path

from . import adapter as _adapter
from .schema import validate

REPO_ROOT = Path(__file__).resolve().parent.parent

EXIT_OK = 0
EXIT_REFUSED = 2
EXIT_INCOMPLETE = 3

BOARD_REPO = "results"          # results:board.json and results:reports/<pr>.json
PUBLIC_BOARD_REPO = "board"     # board:data/board.json, what the page reads
INBOX = "inbox"
RUNS = "runs"

_SAFE_TEXT = re.compile(r"[^ -~]")
FILE_PATH = re.compile(r"^[A-Za-z0-9._-]{1,120}(/[A-Za-z0-9._-]{1,120}){0,7}$")

A: _adapter.Adapter | None = None


def use(spec: str | None = None) -> _adapter.Adapter:
    """Choose the adapter for this process (once). Without spec: the environment variable CBENCH_ADAPTER."""
    global A
    A = _adapter.load(spec or os.environ.get("CBENCH_ADAPTER", ""))
    return A


def adapter() -> _adapter.Adapter:
    if A is None:
        raise RuntimeError("no adapter chosen: call common.use(spec) first")
    return A


class Refused(Exception):
    """The submission (or a request) is refused: exit code 2."""


class Incomplete(Exception):
    """Not everything listed in submission.json is in the pull request yet: exit code 3."""


class StoredBroken(Refused):
    """What we stored ourselves cannot be used. Our fault, not the contributor's."""


def clean_text(value: object, limit: int = 300) -> str:
    """Printable ASCII only, cut to ``limit`` characters. Used for every contributor-controlled string we show."""
    return _SAFE_TEXT.sub("?", str(value))[:limit]


def quoted(value: object, limit: int = 300) -> str:
    """Contributor text in a comment of ours: in a code span nothing is a link, an image or a mention."""
    return "`" + (clean_text(value, limit).replace("`", "") or "?") + "`"


def user_ok(value: object) -> bool:
    return isinstance(value, str) and bool(adapter().user_re.match(value))


def submission_id_ok(value: object) -> bool:
    return isinstance(value, str) and bool(adapter().submission_id_re.match(value))


def rel_ok(value: object) -> bool:
    """A relative path we are willing to put into a report or look up inside a submission folder."""
    return isinstance(value, str) and bool(FILE_PATH.match(value)) and not any(p in (".", "..") for p in value.split("/"))


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def walk_files(root: Path):
    """Every entry under root that is not a folder, as (path, relative posix path). Links are never followed:
    a link (to a file or to a folder) is yielded as itself, so the caller can refuse it."""
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        here = Path(dirpath)
        for name in list(dirnames):
            if (here / name).is_symlink():
                dirnames.remove(name)
                yield here / name, (here / name).relative_to(root).as_posix()
        for name in sorted(filenames):
            yield here / name, (here / name).relative_to(root).as_posix()


def tree_hashes(root: Path) -> dict[str, str]:
    """{relative path: sha256} of every regular file under root. A link or a special file is refused."""
    out = {}
    for path, rel in walk_files(root):
        if path.is_symlink() or not path.is_file():
            raise Refused(f"not a regular file: {clean_text(rel, 80)}")
        out[rel] = sha256_file(path)
    return out


def read_json_file(path: Path, limit: int | None = None) -> object:
    """Read a small JSON file, refusing big or non-regular files. Raises Refused."""
    limit = limit or adapter().limits.max_json_bytes
    if path.is_symlink() or not path.is_file():
        raise Refused(f"not a regular file: {path.name}")
    if path.stat().st_size > limit:
        raise Refused(f"file too large: {path.name}")
    try:
        return json.loads(path.read_text(encoding="utf-8"), parse_constant=_no_constant)
    except (ValueError, UnicodeDecodeError, RecursionError) as e:
        raise Refused(f"not valid JSON: {path.name}: {type(e).__name__}") from e


def _no_constant(name: str):
    raise ValueError(f"{name} is not JSON")  # NaN and Infinity pass every "0 <= x <= 1" check as False or True by luck


def load_schema(name: str) -> dict:
    return json.loads((Path(adapter().schema_dir) / name).read_text(encoding="utf-8"))


def schema_errors(obj: object, schema_name: str) -> list[str]:
    return list(validate(obj, load_schema(schema_name)))


CORE_REPORT_KEYS = ("schema", "verifier_version", "pr", "sha", "author", "submission_id", "kind", "fake", "verdict",
                    "checks")


def report_errors(rep: object) -> list[str]:
    """Adapter schema, the adapter's bounds, and the bounds of the fields the core itself relies on."""
    errs = schema_errors(rep, "report.schema.json")
    if errs or not isinstance(rep, dict):
        return errs or ["report is not an object"]
    for key in CORE_REPORT_KEYS:
        if key not in rep:
            errs.append(f"{key} missing")
    if errs:
        return errs
    if not (isinstance(rep["pr"], int) and not isinstance(rep["pr"], bool) and 1 <= rep["pr"] <= 1_000_000):
        errs.append("pr out of range")
    if not (isinstance(rep["sha"], str) and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", rep["sha"])):
        errs.append("sha is not a commit id")
    if not user_ok(rep["author"]) or not submission_id_ok(rep["submission_id"]):
        errs.append("author or submission_id not allowed")
    if rep["verdict"] not in ("pass", "reject", "incomplete"):
        errs.append("unknown verdict")
    if adapter().names_verdict_source != ("verdict_source" in rep) or rep.get("verdict_source", adapter().verdict_source) != adapter().verdict_source:
        errs.append("verdict_source is not the adapter's")
    if not isinstance(rep["fake"], bool):
        errs.append("fake is not a boolean")
    checks = rep["checks"]
    if not isinstance(checks, list) or len(checks) > 1000:
        errs.append("too many checks")
    else:
        for c in checks:
            if not (isinstance(c, dict) and re.fullmatch(r"[a-z0-9_]{1,64}", str(c.get("id"))) and c.get("status") in _adapter.STATUSES
                    and isinstance(c.get("note"), str) and len(c["note"]) <= 300 and not _SAFE_TEXT.search(c["note"])):
                errs.append("a check entry is not allowed")
                break
    return errs + list(adapter().report_limits_errors(rep))


def make_hub(spec: str):
    from .hub import make_hub as _make
    return _make(spec, adapter())


@contextlib.contextmanager
def board_lock():
    """One writer of the board at a time on this machine: reading, changing and writing it belong together."""
    path = Path(os.environ.get("CBENCH_BOARD_LOCK") or Path.home() / ".cache" / f"cbench-{adapter().name}-board.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def retry_moved(step, tries: int = 5):
    """step() reads, changes and writes with parent=<the revision it read>. A write that came in between refuses it: again."""
    from .hub import Moved
    for n in range(tries):
        try:
            return step()
        except Moved:
            if n == tries - 1:
                raise
            time.sleep(n)


def empty_board() -> dict:
    board = {"schema": adapter().board_schema_id, "updated": utc_now(), "test_data": False, "entries": [], "changes": []}
    if adapter().names_verdict_source:
        board["verdict_source"] = adapter().verdict_source
    return board


def board_errors(board: object) -> list[str]:
    errs = schema_errors(board, "board.schema.json")
    if errs or not isinstance(board, dict):
        return errs or ["board is not an object"]
    if not isinstance(board.get("entries"), list) or not isinstance(board.get("changes"), list):
        return ["board has no entries or changes list"]
    if len(board["entries"]) > 5000 or len(board["changes"]) > 5000:
        errs.append("too many entries or changes")
    seen = set()
    for e in board["entries"]:
        if not isinstance(e, dict) or e.get("status") not in ("pending", "approved") or not isinstance(e.get("id"), str) \
                or not isinstance(e.get("pr"), int) or isinstance(e.get("pr"), bool) or not isinstance(e.get("fake"), bool):
            errs.append("a board entry lacks id, status, pr or fake")
            break
        if e["id"] in seen:
            errs.append(f"entry {clean_text(e['id'], 60)} is on the board twice")
            break
        seen.add(e["id"])
    return errs + list(adapter().board_limits_errors(board))


def read_board(hub, revision: str | None = None) -> dict:
    """The board as stored in results:board.json, validated. A missing file is an empty board."""
    raw = hub.read(BOARD_REPO, "board.json", revision)
    if raw is None:
        return empty_board()
    try:
        board = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise StoredBroken("stored board.json is not valid JSON") from e
    errors = board_errors(board)
    if errors:
        raise StoredBroken("stored board.json fails its schema: " + clean_text(errors[0], 200))
    return board


def write_board(hub, board: dict, message: str, tmp_dir: Path, *, parent: str, extra: dict | None = None,
                allow_fewer: bool = False) -> None:
    """Write the board to results:board.json (with the files in extra, one commit) and then board:data/board.json. Validated
    first. parent is the revision of results the board was read at. Approved entries never get fewer unless allow_fewer."""
    errors = board_errors(board)
    if errors:
        raise Refused("board would fail its schema: " + clean_text(errors[0], 200))

    def approved(b: dict) -> int:
        return sum(e["status"] == "approved" for e in b["entries"])

    if not allow_fewer and approved(board) < approved(read_board(hub, parent)):
        raise Refused("the new board has fewer approved entries than the stored one; not written")
    tmp_dir.mkdir(parents=True, exist_ok=True)
    local = tmp_dir / "board.json"
    local.write_text(json.dumps(board, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    hub.commit(BOARD_REPO, {"board.json": local, **(extra or {})}, message, parent=parent)
    publish_board(hub, message, tmp_dir)


def publish_board(hub, message: str, tmp_dir: Path) -> None:
    """Copy the newest results:board.json to the page. An older board never lands on top of a newer one."""
    from .hub import HubError, Moved
    if not adapter().writes_page:
        return

    def step():
        page = hub.head(PUBLIC_BOARD_REPO)  # before reading: whoever writes the page after this makes our write fail
        raw = hub.read(BOARD_REPO, "board.json")
        if raw is None:
            raise HubError("results:board.json cannot be read; the page is not touched")
        tmp_dir.mkdir(parents=True, exist_ok=True)
        local = tmp_dir / "public.json"
        local.write_bytes(raw)
        hub.commit(PUBLIC_BOARD_REPO, {"data/board.json": local}, message, parent=page)

    try:
        retry_moved(step)
    except Moved as e:  # not Moved for the caller: the change itself is stored, doing it again would be wrong
        raise HubError("the board is stored but the page was not updated; the next write does it") from e


def add_change(board: dict, text: str) -> None:
    board["changes"].append({"date": utc_now()[:10], "text": clean_text(text, 200)})
    board["updated"] = utc_now()
    board["changes"] = board["changes"][-500:]
    board["test_data"] = any(e["fake"] for e in board["entries"])  # only a local rehearsal has any
