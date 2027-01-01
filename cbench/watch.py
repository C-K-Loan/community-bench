"""Find new or changed open pull requests and call a local start command once per (number, sha).

    python -m cbench.watch --adapter A --hub hf:OWNER|local:DIR --state FILE --run "CMD {num} {sha} {author}" [--once]
        [--interval 300] [--cycles N]

--run is split into argv without a shell; {num}, {sha} and {author} are replaced inside each argument (an author name
that is not a plain hub user name is never put into a command: that pull request is skipped). Usual start commands:
`python -m cbench.run_local ...` (sandbox on this machine) or `python -m cbench.run_github ...` (a GitHub job without login).
Limits come from the adapter: open pull requests per author (the later ones, by number, are not started; the author is
commented once per pull request) and checks per author in 24 hours (another number for the first maintainer).
Turns: the author served longest ago goes next, with their oldest pull request. The list is read again after every check.
A start that fails is our fault (GitHub, pip, the benchmark repo, the hub): it does not count as one of the author's checks,
and it is tried again after growing pauses for 24 hours.
State: a JSON file {"started": {"<num>": "<sha>"}, "over_limit": ["<num>"], ...}, written atomically. A file that cannot be
read is kept as <name>.broken-<time> and the state is built again from what the hub shows.
Dead letters: a check that could not be started for 24 hours is given up, the author is told once, and the pull
request is listed in state["dead"] with the time, so a maintainer sees it. A new commit starts it again.
Only one watcher per state file: a second one stops at once (lock file next to the state).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import time
from pathlib import Path

import fcntl

from . import common

RETRY_FIRST, RETRY_MAX, RETRY_FOR = 60, 3600, 86400  # seconds: first pause (doubles), longest pause, then we give up
TELL_AFTER = 3  # failures of ours before the contributor is told


def rebuild_state(hub) -> dict:
    """Which open pull requests are done at their commit: a stored report or answer for it, or a comment of ours that
    names it. When in doubt it is checked again. Fails when the hub cannot be reached: then nothing is started."""
    state = {"started": {}, "over_limit": [], "told_to_wait": []}
    for p in hub.list_prs(common.INBOX):
        if p["status"] != "open":
            continue
        num, sha = int(p["num"]), str(p["sha"])
        said = hub.comments(common.INBOX, num)
        report = hub.read(common.BOARD_REPO, f"reports/{num}.json")
        marks = [hub.read(common.BOARD_REPO, f"reports/{num}.{m}") or b"" for m in ("commented", "told")]
        try:
            reported = json.loads(report)["sha"] == sha if report else False
        except (ValueError, KeyError, TypeError):
            reported = False
        if reported or sha.encode() in [m.strip() for m in marks] or any(sha[:12] in t for t in said):
            state["started"][str(num)] = sha
        if any(t.startswith("not checked: more than") for t in said):
            state["over_limit"].append(str(num))
        if any(t.startswith("in the queue:") for t in said):
            state["told_to_wait"].append(str(num))
    return state


def load_state(path: Path, hub=None) -> dict:
    state = None
    if path.exists():
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(state, dict):
                raise ValueError("not an object")
        except ValueError:
            state = None
            os.replace(path, path.with_name(f"{path.name}.broken-{int(time.time())}"))
    if state is None:  # no file (lost, or a broken one was set aside): what is done already is read from the hub, so nobody
        state = rebuild_state(hub) if hub is not None else {}  # is checked and answered a second time
    for key, kind in (("started", dict), ("over_limit", list), ("told_to_wait", list), ("failed", dict), ("served", dict),
                      ("checks", dict), ("dead", dict)):
        if not isinstance(state.get(key), kind):  # a file edited by hand, or written by an older version
            state[key] = kind()
    return state


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(json.dumps(state, indent=1, sort_keys=True) + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def argv_for(template: list[str], num: int, sha: str, author: str = "") -> list[str]:
    put = {"num": str(num), "sha": sha, "author": author}
    return [re.sub(r"\{(num|sha|author)\}", lambda m: put[m[1]], tok) for tok in template]


def cycle(hub, state: dict, template: list[str], timeout: int = 120, save=lambda: None) -> list[dict]:
    """Start every check that is due, authors in turn. Mutates state. Returns what was done (for logs and tests)."""
    a = common.adapter()
    MAX_OPEN_PER_AUTHOR, MAX_CHECKS_PER_DAY = a.max_open_per_author, a.checks_per_day
    MAINTAINER, MAINTAINER_CHECKS_PER_DAY = a.maintainers[0], a.maintainer_checks_per_day
    actions: list[dict] = []
    tried: set[tuple] = set()
    over: set[int] = set()
    for key, kind in (("failed", dict), ("served", dict), ("dead", dict), ("checks", dict), ("told_to_wait", list)):
        state.setdefault(key, kind())
    failed, served = state["failed"], state["served"]
    while True:
        try:
            opened = sorted((p for p in hub.list_prs(common.INBOX) if p["status"] == "open"), key=lambda p: p["num"])
        except Exception as e:
            if not tried:
                raise
            return actions + [{"action": "error", "why": f"{type(e).__name__}: {str(e)[:200]}"}]
        seen_per_author: dict[str, int] = {}
        queue = []
        for p in opened:
            num, sha, author = int(p["num"]), str(p["sha"]), str(p["author"])
            if not common.user_ok(author) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha):
                if (num, sha) not in tried:  # never into a command line; said once per cycle
                    tried.add((num, sha))
                    actions.append({"action": "skipped", "num": num, "why": "author name or commit id not plain"})
                continue
            seen_per_author[author] = seen_per_author.get(author, 0) + 1
            if seen_per_author[author] > MAX_OPEN_PER_AUTHOR:
                if num not in over:
                    over.add(num)
                    if str(num) not in state["over_limit"]:
                        state["over_limit"].append(str(num))
                        save()
                        _say(hub, num, f"not checked: more than {MAX_OPEN_PER_AUTHOR} open pull requests "
                                       "from this author; close one first", actions)
                    actions.append({"action": "over_limit", "num": num})
                continue
            if state["started"].get(str(num)) == sha or (num, sha) in tried:
                continue
            wait = failed.get(f"{num}:{sha}")
            if isinstance(wait, dict) and wait["next"] > time.time():
                continue
            queue.append((served.get(author, 0), num, sha, author))
        if not queue:
            return actions
        _, num, sha, author = min(queue)
        tried.add((num, sha))
        limit = MAINTAINER_CHECKS_PER_DAY if author == MAINTAINER else MAX_CHECKS_PER_DAY
        day = [t for t in state.setdefault("checks", {}).get(author, []) if t > time.time() - 86400]
        total = sum(1 for who, ts in state["checks"].items() if who != MAINTAINER for t in ts if t > time.time() - 86400)
        if author != MAINTAINER and total >= a.checks_per_day_all and len(day) < limit:
            if str(num) not in state.setdefault("told_to_wait", []):
                state["told_to_wait"].append(str(num))
                save()
                _say(hub, num, f"in the queue: we run at most {a.checks_per_day_all} checks in 24 hours for all authors "
                               "together. This one starts by itself later, you do not have to do anything", actions)
                actions.append({"action": "waits", "num": num, "why": "checks per day of all authors used up"})
            continue
        if len(day) >= limit:
            if str(num) not in state.setdefault("told_to_wait", []):
                state["told_to_wait"].append(str(num))
                save()
                _say(hub, num, f"in the queue: we run at most {limit} checks per author in 24 hours. "
                               "This one starts by itself later, you do not have to do anything", actions)
                actions.append({"action": "waits", "num": num, "why": "checks per day used up"})
            continue
        start = time.time()
        was_served = served.get(author)
        state["checks"][author] = day + [start]
        served[author] = start
        try:
            save()  # before the start: when the state cannot be written, nothing is started
        except OSError:
            state["checks"][author] = day  # and the author does not pay for a check that never ran
            served.pop(author, None) if was_served is None else served.__setitem__(author, was_served)
            raise
        argv = argv_for(template, num, sha, author)
        try:
            rc = subprocess.run(argv, shell=False, timeout=timeout, check=False).returncode
        except (OSError, subprocess.TimeoutExpired) as e:
            rc = f"{type(e).__name__}"
        key = f"{num}:{sha}"
        if rc == 0:
            state["started"][str(num)] = sha
            failed.pop(key, None)
            state["dead"].pop(str(num), None)
        else:
            state["checks"][author] = day  # our failure is not one of the author's checks
            was = failed.get(key)
            was = was if isinstance(was, dict) else {"tries": was or 0, "first": start}
            tries = was["tries"] + 1
            failed[key] = {"tries": tries, "first": was["first"],
                           "next": time.time() + min(RETRY_FIRST * 2 ** min(tries - 1, 20), RETRY_MAX)}
            if tries == TELL_AFTER:  # once; the next tries say nothing
                save()
                try:
                    hub.comment(common.INBOX, num, "The check could not run yet. This is a problem on our side, not yours. "
                                                   "We try again by ourselves for 24 hours, you do not have to do anything.")
                except Exception as e:
                    actions.append({"action": "error", "why": f"comment on {num}: {type(e).__name__}"})
            if time.time() - was["first"] >= RETRY_FOR:
                state["started"][str(num)] = sha   # first the state: a comment that fails must not start the 24 hours again
                failed.pop(key, None)
                state["dead"][str(num)] = {"sha": sha, "at": common.utc_now(), "tries": tries}
                save()
                _say(hub, num, f"The check could not run at {sha[:12]}, and this is not your fault. The maintainers "
                               "have to look at it; pushing a new commit starts it again.", actions)
                actions.append({"action": "dead_letter", "num": num, "sha": sha})
        save()
        actions.append({"action": "checked", "num": num, "sha": sha, "rc": rc})


def _say(hub, num: int, text: str, actions: list) -> None:
    """A comment of ours. It never stops the cycle: the state already says it was said."""
    try:
        hub.comment(common.INBOX, num, text)
    except Exception as e:
        actions.append({"action": "error", "why": f"comment on {num}: {type(e).__name__}"})


def prune(state: dict, open_nums: set[str]) -> None:
    """Forget pull requests that are closed, and checks older than a day: the file must not grow for ever."""
    for key in ("started", "dead"):
        for num in [n for n in state[key] if n not in open_nums]:
            state[key].pop(num)
    for key in ("over_limit", "told_to_wait"):
        state[key] = [n for n in state[key] if n in open_nums]
    for k in [k for k in state["failed"] if k.split(":")[0] not in open_nums]:
        state["failed"].pop(k)
    day = time.time() - 86400
    state["checks"] = {a: [t for t in ts if t > day] for a, ts in state["checks"].items() if any(t > day for t in ts)}


def remove_leftovers(template: list[str]) -> None:
    """What a run_github or run_local that was killed left behind, taken from the --repo and --work of the start command."""
    opt = dict(zip(template, template[1:]))
    if "cbench.run_github" in template and "--repo" in opt and "--work" in opt:
        from . import run_github
        gone = run_github.cleanup(opt["--repo"], Path(opt["--work"]))
    elif "cbench.run_local" in template and "--work" in opt:
        from . import run_local
        gone = run_local.cleanup(Path(opt["--work"]))
    else:
        return
    for name in gone:
        print(json.dumps({"action": "removed", "leftover": name}), flush=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--adapter", default=None)
    ap.add_argument("--hub", required=True)
    ap.add_argument("--state", required=True)
    ap.add_argument("--run", required=True, help="start command, e.g. 'gh workflow run verify.yml -f pr={num}'")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--timeout", type=int, default=2400, help="seconds for one start command")
    ap.add_argument("--interval", type=int, default=300)
    ap.add_argument("--cycles", type=int, default=0, help="stop after N cycles (0 = forever)")
    a = ap.parse_args(argv)
    template = shlex.split(a.run)
    if not template:
        ap.error("--run is empty")
    common.use(a.adapter)
    hub = common.make_hub(a.hub)
    state_path = Path(a.state)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    lock = open(state_path.with_name(state_path.name + ".lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print(json.dumps({"action": "error", "why": "another watcher uses this state file"}), flush=True)
        return common.EXIT_REFUSED
    cycles = 1 if a.once else a.cycles
    n = 0
    try:
        remove_leftovers(template)
    except Exception as e:  # tidying up never keeps the watcher from starting
        print(json.dumps({"action": "error", "why": f"leftovers: {type(e).__name__}: {str(e)[:200]}"}), flush=True)
    state = None
    while True:
        actions = []
        try:
            if state is None:  # read again every time, so a change by hand counts
                state = load_state(state_path, hub)
            actions = cycle(hub, state, template, a.timeout, lambda: save_state(state_path, state))
            if not any(x["action"] == "error" for x in actions):  # only with a full list of the open pull requests
                prune(state, {str(p["num"]) for p in hub.list_prs(common.INBOX) if p["status"] == "open"})
            save_state(state_path, state)
            state = None
        except Exception as e:  # the hub is away, the disk is full: the watcher stays up and tries again
            if a.once:
                raise
            actions.append({"action": "error", "why": f"{type(e).__name__}: {str(e)[:200]}"})
            try:
                if state is not None:
                    save_state(state_path, state)
                    state = None
            except OSError:
                pass  # kept in memory until it can be written, so no check is repeated
        try:
            for act in actions:
                print(json.dumps(act, sort_keys=True), flush=True)
        except OSError:
            pass
        n += 1
        if n % 12 == 0:  # about once an hour: what a killed try left behind
            try:
                remove_leftovers(template)
            except Exception as e:
                print(json.dumps({"action": "error", "why": f"leftovers: {type(e).__name__}: {str(e)[:200]}"}), flush=True)
        if cycles and n >= cycles:
            return common.EXIT_OK
        time.sleep(a.interval)


if __name__ == "__main__":
    raise SystemExit(main())
