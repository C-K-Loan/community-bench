"""The contract checks of the mobile adapter, on made-up submissions."""
import json
import os

from conftest import edit_json, edit_rows, findings, make, remanifest, sub_dir


def test_clean_submission_has_no_fail(tmp_path):
    f = findings(make(tmp_path))
    assert not [k for k, v in f.items() if "fail" in v], f
    assert f["level"] == ["pass"] and f["runner_pin"] == ["flag"]  # no runner commit is registered yet


def test_fake_model_refused_without_allow_fake(tmp_path):
    assert "fail" in findings(make(tmp_path), allow_fake=False)["fake_model"]


def test_file_changed_after_the_manifest(tmp_path):
    stage = make(tmp_path)
    edit_rows(stage, "androidworld", lambda rows: rows[0].update(success=True, outcome="pass"))
    p = sub_dir(stage) / "runs/androidworld/results.jsonl"
    p.write_text(p.read_text() + "\n")
    assert findings(stage)["manifest"] == ["fail"]


def test_link_and_unknown_name_refused(tmp_path):
    stage = make(tmp_path)
    os.symlink("/etc/passwd", sub_dir(stage) / "notes.md")
    (sub_dir(stage) / "run.sh").write_text("echo hi")
    f = findings(stage)
    assert f["names"] == ["fail", "fail"] and "skip" in f["privacy"]  # nothing else is opened


def test_image_that_is_not_an_image(tmp_path):
    stage = make(tmp_path)
    img = next((sub_dir(stage) / "atif").rglob("*.png"))
    img.write_bytes(b"PK\x03\x04 not a picture")
    remanifest(stage)
    assert findings(stage)["images"] == ["fail"]


def test_second_attempt_after_an_agent_fail_is_refused(tmp_path):
    stage = make(tmp_path, passed=lambda b, t, s: False)

    def rerun(rows):
        rows.append({**rows[0], "attempt": 2, "success": True, "outcome": "pass"})
    edit_rows(stage, "androidworld", rerun)
    remanifest(stage)
    assert findings(stage)["one_try"] == ["fail"]


def test_rerun_after_a_bench_fault_counts(tmp_path):
    stage = make(tmp_path)

    def fault(rows):
        first = {**rows[0], "success": None, "excluded": "our setup: device: not responding", "outcome": "infra_excluded", "llm_calls": 0, "actions": 0}
        rows[0]["attempt"] = 2
        rows.insert(0, first)
    edit_rows(stage, "androidworld", fault)
    d = sub_dir(stage)
    t, s = json.loads((d / "runs/androidworld/results.jsonl").read_text().splitlines()[0])["task"], 186
    (d / f"runs/androidworld/recorder/{t}-{s}-r1.llm.jsonl").rename(d / f"runs/androidworld/recorder/{t}-{s}-r2.llm.jsonl")
    (d / f"atif/androidworld/{t}__s{s}-r1").rename(d / f"atif/androidworld/{t}__s{s}-r2")
    edit_json(d / f"atif/androidworld/{t}__s{s}-r2/trajectory.json", lambda o: (o.update(session_id=f"{t}__s{s}-r2"), o["extra"].update(attempt=2)))
    remanifest(stage)
    f = findings(stage)
    assert f["one_try"] == ["pass"] and f["atif"] == ["pass"] and f["recorder"] == ["pass"], f


def test_missing_attempt_number_is_refused(tmp_path):
    stage = make(tmp_path)
    edit_rows(stage, "mobileworld", lambda rows: rows[0].update(attempt=2))
    remanifest(stage)
    assert findings(stage)["one_try"] == ["fail"]


def test_tokens_must_equal_the_recorder_log(tmp_path):
    stage = make(tmp_path)
    edit_rows(stage, "androidworld", lambda rows: rows[0].update(tokens_in=5))
    remanifest(stage)
    assert findings(stage)["recorder"] == ["fail"]


def test_another_model_in_the_log_is_refused(tmp_path):
    stage = make(tmp_path)
    log = next((sub_dir(stage) / "runs/androidworld/recorder").iterdir())
    log.write_text(json.dumps({**json.loads(log.read_text()), "model_used": "a-bigger-model"}) + "\n")
    remanifest(stage)
    assert "fail" in findings(stage)["model"]


def test_over_budget_counts_as_fail_and_is_flagged(tmp_path):
    import checks
    stage = make(tmp_path)
    edit_rows(stage, "androidworld", lambda rows: rows[0].update(actions=11))
    remanifest(stage)
    an = checks.analyse(sub_dir(stage), allow_fake=True)
    assert [f.status for f in an.findings if f.id == "budget"] == ["flag"]
    assert sum(c.passed for c in an.cells.values()) == len(an.cells) - 1


def test_budget_the_rule_cannot_give(tmp_path):
    stage = make(tmp_path)
    edit_rows(stage, "androidworld", lambda rows: rows[0].update(action_budget=200))
    remanifest(stage)
    assert findings(stage)["budget"] == ["fail"]


def test_tool_call_that_names_the_evaluator(tmp_path):
    stage = make(tmp_path)
    t = next((sub_dir(stage) / "atif").rglob("trajectory.json"))
    edit_json(t, lambda o: o["steps"][1]["tool_calls"][0]["arguments"].update(cmd="python -c 'import android_world.task_evals; print(task.is_successful(env))'"))
    remanifest(stage)
    assert findings(stage)["cheat_checker_access"] == ["fail"]


def test_direct_app_data_edit_is_a_flag(tmp_path):
    stage = make(tmp_path)
    t = next((sub_dir(stage) / "atif").rglob("trajectory.json"))
    edit_json(t, lambda o: o["steps"][1]["tool_calls"][0]["arguments"].update(cmd="adb shell sqlite3 /data/data/app/db 'insert ...'"))
    remanifest(stage)
    assert findings(stage)["cheat_state_edit"] == ["flag"]


def test_trajectory_of_another_verdict(tmp_path):
    stage = make(tmp_path)
    t = next((sub_dir(stage) / "atif").rglob("trajectory.json"))
    edit_json(t, lambda o: o["extra"].update(verdict="fail"))
    remanifest(stage)
    assert findings(stage)["atif"] == ["fail"]


def test_key_in_a_log_is_a_fail_and_the_key_is_not_printed(tmp_path):
    import checks
    stage = make(tmp_path)
    key = "sk-" + "a1B2" * 8
    log = next((sub_dir(stage) / "runs/androidworld/recorder").iterdir())
    log.write_text(json.dumps({**json.loads(log.read_text()), "request": {"headers": {"authorization": key}}}) + "\n")
    remanifest(stage)
    an = checks.analyse(sub_dir(stage), allow_fake=True)
    notes = [f for f in an.findings if f.id == "privacy"]
    assert notes[0].status == "fail" and key not in " ".join(f.note for f in an.findings)


def test_escaped_home_path_and_email_are_found(tmp_path):
    """Review finding 8: a home folder written as \\/home\\/x and an address written with \\u0040."""
    stage = make(tmp_path)
    d = sub_dir(stage)
    (d / "harness.json").write_text((d / "harness.json").read_text().replace('"retries_on_provider_error": null', r'"retries_on_provider_error": "see \/home\/alice\/notes, ask alice\u0040corp.com"'))
    remanifest(stage)
    assert findings(stage)["privacy"] == ["fail"]


def test_email_in_evidence_is_a_flag_not_a_fail(tmp_path):
    stage = make(tmp_path)
    t = next((sub_dir(stage) / "atif").rglob("trajectory.json"))
    edit_json(t, lambda o: o["steps"][0].update(message="Send an email to jane.doe@madeup-contacts.org"))
    remanifest(stage)
    f = findings(stage)
    assert f["privacy"] == ["pass"] and f["privacy_review"] == ["flag"]


def test_utf16_file_cannot_be_scanned(tmp_path):
    stage = make(tmp_path)
    (sub_dir(stage) / "notes.md").write_bytes("my key is secret".encode("utf-16"))
    remanifest(stage)
    assert findings(stage)["privacy"] == ["fail"]


def test_kind_is_computed_not_declared(tmp_path):
    import checks
    stage = make(tmp_path, model="some/other-model", kind="fixed")
    an = checks.analyse(sub_dir(stage))
    assert an.kind == "other_model" and [f.status for f in an.findings if f.id == "kind"] == ["flag"]


def test_planned_more_than_handed_in(tmp_path):
    stage = make(tmp_path, planned={"androidworld": 10, "mobileworld": 2})
    assert findings(stage)["coverage"] == ["fail"]


def test_nan_is_not_json(tmp_path):
    """Review finding 7."""
    stage = make(tmp_path)
    p = sub_dir(stage) / "runs/androidworld/results.jsonl"
    p.write_text(p.read_text().replace('"seconds": 12.5', '"seconds": NaN', 1))
    remanifest(stage)
    assert findings(stage)["rows"] == ["fail"]


def test_task_specific_assets_are_refused(tmp_path):
    stage = make(tmp_path)
    edit_json(sub_dir(stage) / "submission.json", lambda o: o.update(task_specific_assets=True))
    remanifest(stage)
    assert findings(stage)["task_specific"] == ["fail"]


def test_request_cut_off_after_the_row_was_written_is_not_a_fail(tmp_path):
    """Seen in a real run: the runner wrote llm_calls, then one more request was logged with an error and no tokens."""
    stage = make(tmp_path)
    log = next((sub_dir(stage) / "runs/androidworld/recorder").iterdir())
    log.write_text(log.read_text() + json.dumps({"requested_model": "FAKE-model-a", "error": {"type": "client_abort"}, "usage": {}}) + "\n")
    remanifest(stage)
    assert findings(stage)["recorder"] == ["pass"]
    log.write_text(log.read_text() + json.dumps({"requested_model": "FAKE-model-a", "error": None, "usage": {}}) + "\n")   # a request that ended and is not counted
    remanifest(stage)
    assert findings(stage)["recorder"] == ["fail"]


def test_public_harness_without_commit_is_flagged(tmp_path):
    stage = make(tmp_path)
    edit_json(sub_dir(stage) / "harness.json", lambda o: o.update(public=True, repo="https://example.org/h", commit=None))
    remanifest(stage)
    assert findings(stage)["harness_code"] == ["flag"]
