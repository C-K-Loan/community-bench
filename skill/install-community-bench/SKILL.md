---
name: install-community-bench
description: Set up the shared community contribution flow (pull request, sandboxed check, pending board entry, maintainer approval) for a benchmark leaderboard, from the community-bench repo. Use when asked to install, set up, test or operate the community hub or contribution flow of the Mobile Harness Leaderboard or of WeightBench, to add a new benchmark to it, or to run its watcher, approve or reject a submission.
metadata:
  version: "0.1.0"
---

# Install the community contribution flow

One flow for several leaderboards: a contributor opens a pull request on a public inbox, a bot checks it in a sandbox, a gray "pending" entry appears, a maintainer accepts or rejects. The code is `community-bench` (`cbench/` = core, `adapters/<name>/` = one benchmark). This skill installs and runs the **maintainer side**. Contributors get another skill: `adapters/mobile/skill/SKILL.md`.

Work in this order: **Get, Test, Local rehearsal, Ask, Go live, Operate.** Steps 1 to 3 change nothing outside your machine. Step 5 is public: never do it without a clear yes from the owner of the leaderboard, one yes per public step.

## Hard rules

1. **Nothing a contributor sends is ever run.** Not a script, not a notebook, not "just to see". The check reads bytes.
2. **The check runs only through `cbench/sandbox.sh`** (no network, empty environment, read-only inputs). Never run `cbench.verify` on a real submission outside it.
3. **No token near the check.** The machine that runs the sandbox job needs no login. Tokens live only where the watcher and `approve` run, and are never printed, pasted into a command line or written to a log.
4. **The adapter comes from your checkout, never from a pull request.**
5. **Never approve your own submission silently.** `--own-runs` exists for maintainers' own runs and is shown on the board.
6. **Never make the board say more than the check proved.** Do not change `verdict_source`, do not rank a "claimed" row, do not clear a flag without reading it.
7. **No deletes of accepted runs.** The board refuses to lose approved entries; do not work around it.

## 1. Get

```bash
git clone https://github.com/C-K-Loan/community-bench community-bench && cd community-bench     # always a git checkout: the commit you run is the version of the checks
python3 --version        # 3.10 or newer
bwrap --version          # bubblewrap; on Ubuntu: apt-get install bubblewrap
```

Which adapter: `mobile` (Mobile Harness Leaderboard) needs nothing else. `weightbench` also needs a clean clone of `weightbench-community` at the commit named in `adapters/weightbench/adapter.py` (`PINNED`) in `adapters/weightbench/upstream`, plus the benchmark checkout and the maintainer's start networks. Never point it at a work tree somebody edits.

## 2. Test

```bash
python3 -m venv .venv && .venv/bin/pip install pytest     # the only download; skip the tests if the machine has no network
.venv/bin/python -m pytest tests -q          # all pass; two tests start the real sandbox
```

If the sandbox tests are skipped, bubblewrap is missing. If they fail with "setting up uid map", the machine blocks user namespaces (Ubuntu 24.04: `sysctl kernel.apparmor_restrict_unprivileged_userns=0`, needs root: ask the owner of the machine).

## 3. Local rehearsal (no account, no network)

`local:<folder>` is a stand-in for the Hub with the same rules (pull requests, revisions, "revision moved").

```bash
H=local:$PWD/../cb-hub; W=$PWD/../cb-work
python3 -m cbench --adapter mobile dummy --send --hub $H --author alice
python3 -m cbench.watch --adapter mobile --hub $H --state $W/state.json --once \
  --run "python3 -m cbench.run_local --adapter mobile --hub $H --pr {num} --sha {sha} --author {author} --work $W --allow-fake"
```

Expected: `{"action": "dry_run", ...}` and the pull request closed with the bot's answer. Then rehearse a real entry with your own benchmark results: `pack`, `check`, `submit --hub $H`, the watcher line again without `--allow-fake`, then `python3 -m cbench.approve --adapter mobile --hub $H --pr N --by <maintainer>`. Read the gray entry in `cb-hub/board/files/data/board.json` before and after.

What lies where on the hub: `inbox` = the pull requests; `results` = `board.json` (the master copy), `reports/<pr>.json` (what the check found) and `reruns/<pr>.json` (the drawn sample); `board` = `data/board.json`, the copy the page reads; `runs` = accepted submissions and `index.jsonl`. The top-level `verdict_source` of a board file is the adapter's default; every entry carries its own, and that one counts.

## 4. Ask

Going live creates public things. Show the owner exactly what will exist and get a yes for each:

| Public step | What appears |
|---|---|
| the code | this repo on GitHub |
| the inbox | a public dataset that anybody can open pull requests on |
| the runs dataset and the results dataset | accepted submissions; reports and the board file |
| the board | a page or a section on the leaderboard Space that reads `data/board.json` |
| the contributor skill | a public link to `adapters/<name>/skill/SKILL.md` |

Also settle before the first real submission: who the maintainers are (`maintainers` in the adapter), the names of the repos (`hf_repos`), and for `mobile` the registered runner commit (`registry.json`, `runner.commits`): without one, every row is flagged and none is ranked.

## 5. Go live (only after the yes)

1. Put the names into the adapter (`hf_repos`, `board_url`, `maintainers`) and commit.
2. Create the repos with the owner's account. The token is read by `huggingface_hub` from its own store; never pass it on a command line.
3. Where the check runs: `run_local` (this machine) or `run_github` (a clean GitHub machine without any login; copy `docs/verify.workflow.yml` to `.github/workflows/verify.yml`).
4. Send the dry-run dummy to the real inbox first and wait for the bot's answer. Only then publish the contributor skill link.
5. Start the watcher as a service, one per state file:

```bash
python3 -m cbench.watch --adapter mobile --hub hf:<owner> --state ~/.local/state/cbench/mobile.json --interval 120 \
  --run "python3 -m cbench.run_local --adapter mobile --hub hf:<owner> --pr {num} --sha {sha} --author {author} --work <work dir>"
```

## 6. Operate

| Situation | Do |
|---|---|
| a gray entry waits | read every flag in the bot's answer, the harness code, a sample of trajectories; then `approve` or `approve --reject "reason"` |
| a key or private data in a pull request | `approve --reject "reason" --secret` at once, tell the author to replace the key. On the Hub the old commit stays readable: see KNOWN-LIMITS.md |
| mobile: a row should be ranked | `python3 -m cbench --adapter mobile rerun-draw --hub H --pr N --by YOU` (drawn once, after acceptance, and stored; `rerun-show` prints it again), rerun those cells with the contributor's harness, then `rerun-record --hub H --pr N --by YOU --agreed K`. K = cells with the same pass or fail; a cell you could not rerun counts as not agreed, say why in the pull request. The contributor gets a comment |
| the bot said "already in the dataset" | nothing is stored; the pull request stays open until the author or you close it (`approve --reject "duplicate"`) |
| approval stored but the pull request stayed open | `approve --close` |
| the watcher says `dead_letter` | our side failed for 24 hours on that commit: read the work folder's `verify.log`, fix, then remove the entry from `dead` in the state file |
| the state file is lost | start the watcher again: it rebuilds from the stored reports and answers nobody twice |
| a check looks wrong | fix the check with a test, never the submission. Reports name `verifier_version` |

## Tempting, and wrong

| Tempting | Instead |
|---|---|
| "I will just run their script to see what happened." | Never. Ask for files the contract allows |
| "The sandbox is slow here, I run verify directly." | Fix the sandbox. No exception |
| "This flag is surely harmless, approve." | Read it. A flag exists because a person must look |
| "They are a big lab, rank them without the rerun." | Same rule for everybody; the board says what was proved |
| "The board lost an entry, I edit board.json by hand." | Use `approve`; the board file is written with checks and a lock |


**Rerunning a contributor's harness runs their code.** A harness runs as the same user as the runner and can read the key file from disk, even though the key is not in its environment. Rerun only on a throwaway machine made for that rerun (never on a lab machine, also not in a container on one), with no lab network and no other secrets, using a low-limit model key made for that rerun and deleted afterwards. See `docs/INBOX-THREAT-MODEL.md`, "Reruns".