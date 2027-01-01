import json
import os
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "adapters" / "mobile"))

from cbench import common, fetch, prepublish, verify  # noqa: E402
from cbench.hub import LocalHub  # noqa: E402


@pytest.fixture(autouse=True)
def mobile(tmp_path, monkeypatch):
    monkeypatch.setenv("CBENCH_BOARD_LOCK", str(tmp_path / "board.lock"))
    a = common.use("mobile")
    monkeypatch.setattr(a, "maintainers", ("lead",), raising=False)
    monkeypatch.setattr(a, "writes_page", True, raising=False)   # the tests cover the path that also writes the page   # tests do not depend on who maintains the real board
    return a


@pytest.fixture
def hub(tmp_path):
    return LocalHub(tmp_path / "hub")


def reg():
    import checks
    return checks.REGISTRY


def cells(n_aw=3, n_mw=2):
    r = reg()["benches"]
    return {"androidworld": [(t, 186) for t in r["androidworld"]["tasks"][:n_aw]], "mobileworld": [(t, 186) for t in r["mobileworld"]["tasks"][:n_mw]]}


def make(tmp_path, user="alice", slug="run-one", model="FAKE-model-a", stage="stage", **kw) -> Path:
    """A made-up submission in stage/submissions/<user>/<id>/. Returns the stage folder (what a pull request holds)."""
    import pack
    sid = f"20270101-{slug}"
    pack.build_fake(tmp_path / stage / "submissions" / user / sid, user, sid, kw.pop("cells", cells()), model=model, **kw)
    return tmp_path / stage


def sub_dir(stage: Path) -> Path:
    return fetch.submission_dir(stage)


def remanifest(stage: Path) -> None:
    import pack
    pack.write_manifest(sub_dir(stage))


def edit_json(path: Path, fn) -> None:
    obj = json.loads(path.read_text())
    fn(obj)
    path.write_text(json.dumps(obj, indent=1) + "\n")


def edit_rows(stage: Path, bench: str, fn) -> None:
    p = sub_dir(stage) / "runs" / bench / "results.jsonl"
    rows = [json.loads(x) for x in p.read_text().splitlines()]
    rows = fn(rows) or rows
    p.write_text("".join(json.dumps(r) + "\n" for r in rows))


def findings(stage: Path, allow_fake=True) -> dict:
    out = {}
    for f in common.adapter().run_checks(sub_dir(stage), allow_fake=allow_fake):
        out.setdefault(f.id, []).append(f.status)
    return out


def intake(hub, pr: int, tmp_path: Path, allow_fake=True) -> dict:
    """fetch -> verify (in this process, no sandbox) -> prepublish, as a runner does. Returns prepublish's result or the refusal."""
    meta = next(p for p in hub.list_prs("inbox") if p["num"] == pr)
    work = tmp_path / f"work-{pr}-{meta['sha'][:8]}-{len(list(tmp_path.glob('work-*')))}"
    from cbench import intake as it
    try:
        fetch.fetch(hub, pr, meta["sha"], work / "in")
    except common.Incomplete as e:
        return it.answer(hub, pr, meta["sha"], meta["author"], "incomplete", str(e), work)
    except common.Refused as e:
        return it.answer(hub, pr, meta["sha"], meta["author"], "refused", str(e), work)
    argv = ["--adapter", "mobile", "--in", str(work / "in"), "--out", str(work / "report.json"), "--work", str(work / "w"),
            "--pr", str(pr), "--sha", meta["sha"], "--author", meta["author"]] + (["--allow-fake"] if allow_fake else [])
    verify.main(argv)
    return prepublish.prepublish(hub, work / "report.json", work / "board")


def board(hub) -> dict:
    return json.loads(hub.read("board", "data/board.json"))
