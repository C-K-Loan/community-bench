"""The whole way on a LocalHub: pull request -> fetch -> verify -> gray entry -> approve or reject -> rerun sample.
Each test that comes from the review of the weightbench pipeline names its finding."""
import json
import os
import shutil
import subprocess
import sys

import pytest

from cbench import approve, common, intake as it, last_check, prepublish, verify, watch
from cbench.common import Refused
from cbench.hub import HubError
from conftest import REPO, board, edit_json, edit_rows, intake, make, remanifest, sub_dir


def open_pr(hub, stage, author="alice"):
    return hub.open_pr("inbox", stage, "[mhl] test", author)


def test_pass_goes_pending_then_approved(hub, tmp_path):
    pr = open_pr(hub, make(tmp_path))
    r = intake(hub, pr, tmp_path)
    assert r["action"] == "pending" and r["comment"] == "posted"
    e = board(hub)["entries"][0]
    assert (e["status"], e["verdict_source"], e["rank_eligible"], e["kind"]) == ("pending", "claimed", False, "test")
    assert [(b["bench"], b["passed"], b["scored"]) for b in e["benches"]] == [("androidworld", 3, 3), ("mobileworld", 2, 2)]
    said = hub.comments("inbox", pr)[-1]
    assert "3 of 3 scored cells passed" in said and "your own run reported" in said  # the answer says where the verdict is from
    out = approve.approve(hub, pr, "lead", own_runs=False, tmp_dir=tmp_path / "ap")
    assert out["action"] == "approved" and out["pr_closed"]
    e = board(hub)["entries"][0]
    assert e["status"] == "approved" and e["approved_by"] == "lead" and not e["own_runs"]
    rows = [json.loads(x) for x in hub.read("runs", "index.jsonl").splitlines()]
    assert len(rows) == 5 and all(r["verdict_source"] == "claimed" for r in rows)
    assert hub.read("runs", rows[0]["path"] + "/trajectory.json")


def test_only_a_maintainer_approves_and_not_the_author(hub, tmp_path):
    pr = open_pr(hub, make(tmp_path, user="lead"), author="lead")
    intake(hub, pr, tmp_path)
    with pytest.raises(Refused, match="not a maintainer"):
        approve.approve(hub, pr, "mallory", own_runs=False, tmp_dir=tmp_path / "a1")
    with pytest.raises(Refused, match="own submission"):
        approve.approve(hub, pr, "lead", own_runs=False, tmp_dir=tmp_path / "a2")
    approve.approve(hub, pr, "lead", own_runs=True, tmp_dir=tmp_path / "a3")
    b = board(hub)
    assert b["entries"][0]["own_runs"] and "(own runs)" in b["changes"][-1]["text"]  # the exception is visible


def test_files_changed_after_the_check_are_not_approved(hub, tmp_path):
    stage = make(tmp_path)
    pr = open_pr(hub, stage)
    intake(hub, pr, tmp_path)
    edit_rows(stage, "androidworld", lambda rows: rows[0].update(seconds=1.0))
    remanifest(stage)
    hub.update_pr("inbox", pr, stage)
    with pytest.raises(Refused, match="another commit"):
        approve.approve(hub, pr, "lead", own_runs=False, tmp_dir=tmp_path / "ap")
    # and a tree that was swapped under the same recorded commit id is caught by the hashes
    meta = hub._meta("inbox", pr)
    rep = json.loads(hub.read("results", f"reports/{pr}.json"))
    meta["sha"] = rep["sha"]
    hub._write_meta("inbox", pr, meta)
    with pytest.raises(Refused):
        approve.approve(hub, pr, "lead", own_runs=False, tmp_dir=tmp_path / "ap2")


def test_reject_verdict_is_a_comment_only(hub, tmp_path):
    stage = make(tmp_path)
    edit_rows(stage, "androidworld", lambda rows: rows[0].update(tokens_in=1))
    remanifest(stage)
    pr = open_pr(hub, stage)
    r = intake(hub, pr, tmp_path)
    assert r == {"action": "comment", "verdict": "reject", "pr": pr}
    assert hub.read("board", "data/board.json") is None and "recorder" in hub.comments("inbox", pr)[-1]


def test_renamed_folder_leaves_one_gray_entry(hub, tmp_path):
    """Finding 1: a new commit that renames the submission folder must replace the gray entry of the pull request."""
    pr = open_pr(hub, make(tmp_path, slug="aaa"))
    intake(hub, pr, tmp_path)
    hub.update_pr("inbox", pr, make(tmp_path, slug="bbb", stage="stage2"))
    intake(hub, pr, tmp_path)
    assert [e["id"] for e in board(hub)["entries"]] == ["alice/20270101-bbb"]


def test_later_commit_that_is_refused_drops_the_gray_entry(hub, tmp_path):
    """Finding 4: the board must not keep showing the numbers of a commit that is no longer in the pull request."""
    stage = make(tmp_path)
    pr = open_pr(hub, stage)
    intake(hub, pr, tmp_path)
    assert len(board(hub)["entries"]) == 1
    (stage / "extra-top-level").mkdir()
    (stage / "extra-top-level" / "x.json").write_text("{}")
    hub.update_pr("inbox", pr, stage)
    r = intake(hub, pr, tmp_path)
    assert r["status"] == "refused" and board(hub)["entries"] == []


def test_incomplete_waits_and_says_so_once(hub, tmp_path):
    stage = make(tmp_path)
    shutil.rmtree(sub_dir(stage) / "runs" / "mobileworld")
    pr = open_pr(hub, stage)
    assert intake(hub, pr, tmp_path)["status"] == "incomplete"
    intake(hub, pr, tmp_path)
    assert len(hub.comments("inbox", pr)) == 1  # once per commit


def test_report_of_another_shape_is_refused_not_a_crash(tmp_path):
    """Finding 6."""
    for odd in ([], {"summary": 1}, {"checks": 5}, "x", None):
        assert common.report_errors(odd)
        p = tmp_path / "r.json"
        p.write_text(json.dumps(odd))
        assert last_check.problem(p, 1, "a" * 40, "alice")


def test_report_cannot_name_another_pull_request(hub, tmp_path):
    ctx = type("C", (), {"pr": 7, "sha": "a" * 40, "author": "alice"})()
    rep = verify.crash_report(ctx, "x")
    other = {**rep, "pr": 8}
    assert verify.finalize(other, ctx)["checks"][0]["id"] == "report_schema"


def test_nan_in_a_json_file_is_refused(tmp_path):
    """Finding 7."""
    p = tmp_path / "x.json"
    p.write_text('{"a": NaN}')
    with pytest.raises(Refused):
        common.read_json_file(p)


def test_reject_on_an_approved_entry_is_refused(hub, tmp_path):
    """Finding 10: approved, but closing the pull request failed. reject must not write 'rejected'."""
    pr = open_pr(hub, make(tmp_path))
    intake(hub, pr, tmp_path)
    real, hub.close_pr = hub.close_pr, lambda *a, **k: (_ for _ in ()).throw(HubError("hub away"))
    out = approve.approve(hub, pr, "lead", own_runs=False, tmp_dir=tmp_path / "ap")
    assert out["action"] == "approved" and not out["pr_closed"]
    hub.close_pr = real
    with pytest.raises(Refused, match="approved"):
        approve.reject(hub, pr, "lead", "oops", tmp_dir=tmp_path / "rj")
    assert approve.close_approved(hub, pr)["action"] == "closed"
    assert board(hub)["entries"][0]["status"] == "approved"


def test_reject_for_a_secret_removes_the_files(hub, tmp_path):
    pr = open_pr(hub, make(tmp_path))
    intake(hub, pr, tmp_path)
    out = approve.reject(hub, pr, "lead", "a key was in a log; replace it at the provider", tmp_dir=tmp_path / "rj", secret=True)
    assert out["files_removed"] and board(hub)["entries"] == []
    assert not any((tmp_path / "hub" / "inbox" / "prs" / str(pr) / "files").iterdir())


def test_page_is_not_written_from_an_empty_read(hub, tmp_path):
    """Finding 12."""
    with pytest.raises(HubError):
        common.publish_board(hub, "x", tmp_path / "t")
    assert hub.read("board", "data/board.json") is None


def test_approved_entries_never_get_fewer_by_accident(hub, tmp_path):
    pr = open_pr(hub, make(tmp_path))
    intake(hub, pr, tmp_path)
    approve.approve(hub, pr, "lead", own_runs=False, tmp_dir=tmp_path / "ap")
    with pytest.raises(Refused, match="fewer approved"):
        common.write_board(hub, common.empty_board(), "oops", tmp_path / "w", parent=hub.head("results"))


def test_same_cells_twice_are_not_accepted(hub, tmp_path):
    pr = open_pr(hub, make(tmp_path, slug="first"))
    intake(hub, pr, tmp_path)
    approve.approve(hub, pr, "lead", own_runs=False, tmp_dir=tmp_path / "ap")
    pr2 = open_pr(hub, make(tmp_path, slug="again", stage="s2"))
    r = intake(hub, pr2, tmp_path)
    assert r["verdict"] == "already in the dataset" and len(board(hub)["entries"]) == 1


def test_rerun_sample_is_drawn_once_and_shown_on_the_row(hub, tmp_path, mobile):
    pr = open_pr(hub, make(tmp_path))
    intake(hub, pr, tmp_path)
    approve.approve(hub, pr, "lead", own_runs=False, tmp_dir=tmp_path / "ap")
    draw = mobile.draw_sample(hub, pr, "lead", tmp_path / "d")
    assert len(draw["cells"]) == 5
    with pytest.raises(Refused, match="already"):
        mobile.draw_sample(hub, pr, "lead", tmp_path / "d2")
    out = mobile.record_rerun(hub, pr, "lead", 4, tmp_path / "r")
    e = board(hub)["entries"][0]
    assert e["verdict_source"] == "sample_rerun" and e["rerun"]["n"] == 5 and e["rerun"]["agreed"] == 4 and e["level"] == "R3"
    assert out["rank_eligible"] is False  # test kind, partial, unregistered runner: never ranked


# ---- the watcher ---------------------------------------------------------------------------------------------------------
def runner(tmp_path, rc=0):
    log = tmp_path / "started.log"
    script = tmp_path / "start.py"
    script.write_text(f"import sys\nopen({str(log)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\nsys.exit({rc})\n")
    return [sys.executable, str(script), "{num}", "{sha}", "{author}"], log


def test_watcher_starts_each_commit_once(hub, tmp_path):
    open_pr(hub, make(tmp_path))
    tpl, log = runner(tmp_path)
    state = watch.load_state(tmp_path / "state.json", hub)
    assert [a["action"] for a in watch.cycle(hub, state, tpl)] == ["checked"]
    assert watch.cycle(hub, state, tpl) == [] and len(log.read_text().splitlines()) == 1


def test_page_stays_untouched_when_the_adapter_says_so(hub, tmp_path, monkeypatch):
    from cbench import common
    monkeypatch.setattr(common.adapter(), "writes_page", False, raising=False)
    pr = open_pr(hub, make(tmp_path))
    intake(hub, pr, tmp_path)
    assert hub.read("board", "data/board.json") is None and hub.read("results", "board.json") is not None


def test_all_authors_together_have_a_daily_limit(hub, tmp_path, monkeypatch):
    import time
    from cbench import common
    monkeypatch.setattr(common.adapter(), "checks_per_day_all", 2, raising=False)
    open_pr(hub, make(tmp_path))
    tpl, log = runner(tmp_path)
    state = watch.load_state(tmp_path / "state.json", hub)
    state.setdefault("checks", {}).update(other_a=[time.time()], other_b=[time.time()])
    acts = watch.cycle(hub, state, tpl)
    assert [x["action"] for x in acts if x["action"] in ("checked", "waits")] == ["waits"] and not log.exists()
    state["checks"] = {"other_a": [time.time() - 90000], "other_b": [time.time()]}
    assert "checked" in [x["action"] for x in watch.cycle(hub, state, tpl)]


def test_fourth_open_pull_request_is_not_started(hub, tmp_path):
    for n in range(4):
        open_pr(hub, make(tmp_path, slug=f"run-{n}", stage=f"s{n}"))
    tpl, log = runner(tmp_path)
    acts = watch.cycle(hub, watch.load_state(tmp_path / "state.json", hub), tpl)
    assert [a["action"] for a in acts].count("checked") == 3 and {"action": "over_limit", "num": 4} in acts


def test_author_name_that_is_not_plain_never_reaches_the_command(hub, tmp_path):
    """Finding 14."""
    open_pr(hub, make(tmp_path), author="--hub=local:/tmp/x")
    tpl, log = runner(tmp_path)
    acts = watch.cycle(hub, watch.load_state(tmp_path / "state.json", hub), tpl)
    assert acts[0]["action"] == "skipped" and not log.exists()


def test_comment_that_fails_does_not_stop_the_cycle(hub, tmp_path):
    """Finding 13."""
    for n in range(4):
        open_pr(hub, make(tmp_path, slug=f"run-{n}", stage=f"s{n}"))
    hub.comment = lambda *a, **k: (_ for _ in ()).throw(HubError("hub away"))
    tpl, log = runner(tmp_path)
    acts = watch.cycle(hub, watch.load_state(tmp_path / "state.json", hub), tpl)
    assert [a["action"] for a in acts].count("checked") == 3


def test_failed_start_is_retried_then_given_up_as_dead_letter(hub, tmp_path, monkeypatch):
    open_pr(hub, make(tmp_path))
    tpl, log = runner(tmp_path, rc=1)
    state = watch.load_state(tmp_path / "state.json", hub)
    watch.cycle(hub, state, tpl)
    key = next(iter(state["failed"]))
    assert state["checks"]["alice"] == []          # our failure is not one of the author's checks
    assert watch.cycle(hub, state, tpl) == []      # waits before the next try
    state["failed"][key].update(next=0, first=0)   # 24 hours later
    acts = watch.cycle(hub, state, tpl)
    assert acts[-1]["action"] == "checked" and {"action": "dead_letter", "num": 1, "sha": key.split(":")[1]} in acts
    assert "1" in state["dead"] and watch.cycle(hub, state, tpl) == []


def test_state_that_cannot_be_saved_costs_the_author_nothing(hub, tmp_path):
    """Finding 9."""
    open_pr(hub, make(tmp_path))
    tpl, log = runner(tmp_path)
    state = watch.load_state(tmp_path / "state.json", hub)
    with pytest.raises(OSError):
        watch.cycle(hub, state, tpl, save=lambda: (_ for _ in ()).throw(OSError("disk full")))
    assert state["checks"]["alice"] == [] and "alice" not in state["served"] and not log.exists()


def test_lost_state_file_is_rebuilt_from_the_hub(hub, tmp_path):
    """Finding 5: nobody is checked and answered a second time because a file was lost."""
    pr = open_pr(hub, make(tmp_path))
    intake(hub, pr, tmp_path)
    state = watch.load_state(tmp_path / "gone.json", hub)
    assert state["started"] == {"1": hub.list_prs("inbox")[0]["sha"]}


def test_state_forgets_closed_pull_requests(hub, tmp_path):
    state = watch.load_state(tmp_path / "s.json", hub)
    state["started"].update({"5": "x"}); state["over_limit"].append("5"); state["failed"]["5:abc"] = {}; state["checks"]["bob"] = [1.0]
    watch.prune(state, set())
    assert state["started"] == {} and state["over_limit"] == [] and state["failed"] == {} and state["checks"] == {}


def test_second_watcher_on_the_same_state_stops(hub, tmp_path):
    import fcntl
    open(tmp_path / "s.json.lock", "w")
    held = open(tmp_path / "s.json.lock", "w")
    fcntl.flock(held, fcntl.LOCK_EX)
    rc = watch.main(["--adapter", "mobile", "--hub", f"local:{tmp_path / 'hub'}", "--state", str(tmp_path / "s.json"), "--run", "true", "--once"])
    assert rc == common.EXIT_REFUSED


# ---- the real thing: watcher -> run_local -> bubblewrap sandbox ------------------------------------------------------------------
@pytest.mark.skipif(shutil.which("bwrap") is None, reason="bubblewrap is not installed")
def test_sandboxed_run_end_to_end(hub, tmp_path):
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "CBENCH_BOARD_LOCK": str(tmp_path / "lock")}
    hubspec = f"local:{tmp_path / 'hub'}"
    open_pr(hub, make(tmp_path))
    cmd = [sys.executable, "-m", "cbench.watch", "--adapter", "mobile", "--hub", hubspec, "--state", str(tmp_path / "st.json"), "--once", "--run",
           f"{sys.executable} -m cbench.run_local --adapter mobile --hub {hubspec} --pr {{num}} --sha {{sha}} --author {{author}} --work {tmp_path / 'work'} --allow-fake"]
    r = subprocess.run(cmd, cwd=REPO, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    stored = json.loads(hub.read("results", "board.json"))   # a real process: the mobile bench keeps the board in the results repo
    assert stored["entries"][0]["status"] == "pending" and hub.read("board", "data/board.json") is None
    left = [p.name for d in (tmp_path / "work").iterdir() for p in d.iterdir()]
    assert "in" not in left and "verify.log" in left  # the submission is not kept, the log is


@pytest.mark.skipif(shutil.which("bwrap") is None, reason="bubblewrap is not installed")
def test_sandbox_has_no_network_no_home_no_environment(tmp_path):
    probe = tmp_path / "probe" / "probe.py"
    probe.parent.mkdir()
    probe.write_text("import os, socket, sys, json\nout = sys.argv[sys.argv.index('--out') + 1]\nres = {'env': sorted(os.environ), 'home': os.path.exists(os.path.expanduser('~'))}\n"
                     "try:\n    socket.create_connection(('1.1.1.1', 53), timeout=3); res['net'] = True\nexcept OSError:\n    res['net'] = False\n"
                     "try:\n    open(sys.argv[sys.argv.index('--in') + 1] + '/x', 'w'); res['write_in'] = True\nexcept OSError:\n    res['write_in'] = False\n"
                     "json.dump(res, open(out, 'w'))\n")
    (tmp_path / "in").mkdir(); (tmp_path / "out").mkdir()
    env = {"PATH": os.environ["PATH"], "PYTHON": sys.executable, "SANDBOX_SCRIPT": str(probe), "SECRET_TOKEN": "hf_should_not_be_seen"}
    r = subprocess.run(["bash", str(REPO / "cbench" / "sandbox.sh"), "--in", str(tmp_path / "in"), "--out", str(tmp_path / "out"), "--adapter", "mobile"],
                       env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    res = json.loads((tmp_path / "out" / "report.json").read_text())
    assert res["net"] is False and res["write_in"] is False and res["home"] is False and "SECRET_TOKEN" not in res["env"]


def test_contributor_hears_of_the_rerun_in_the_pull_request(hub, tmp_path, mobile):
    pr = open_pr(hub, make(tmp_path))
    intake(hub, pr, tmp_path)
    approve.approve(hub, pr, "lead", own_runs=False, tmp_dir=tmp_path / "ap")
    mobile.draw_sample(hub, pr, "lead", tmp_path / "d")
    assert mobile.show_sample(hub, pr)["cells"]
    mobile.record_rerun(hub, pr, "lead", 5, tmp_path / "r")
    assert "5 of 5 cells gave the same pass or fail" in hub.comments("inbox", pr)[-1]
