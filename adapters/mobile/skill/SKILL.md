---
name: contribute-to-mobile-harness-leaderboard
description: Run your own mobile phone-agent harness on the public bench runner (AndroidWorld and MobileWorld), export ATIF trajectories, check them with the validator, and open a submission for the Mobile Harness Leaderboard. Use when asked to add a harness to the leaderboard, benchmark a phone agent on AndroidWorld or MobileWorld with the leaderboard's rules, export ATIF trajectories of an Android agent, or package and submit a run.
metadata:
  version: "0.2.0"
---

# Contribute to the mobile harness leaderboard

The leaderboard compares harnesses that let a model use an Android phone. Same model, same tasks, same scorer, one try per task. This skill takes you from nothing to a submission that the maintainers can check.

**You are the operator, not the contestant.** Your harness is the contestant. You install, plan, run, check, pack and submit. You never solve a task by hand, never hint, never repair a failed run, and never change the runner, the scorer or the task lists.

Work in this order: **Dry run, Agree, Plan, Set up, Run, Export, Pack, Check, Submit.** Do not skip ahead.

**The contract decides.** `adapters/mobile/CONTRACT.md` in the community repo has every field, name and limit. This skill adds no rule of its own. If they differ, the contract is right: stop and tell your human.

Links you need (your human or the leaderboard page gives you the current ones):
- Community repo (this skill, the contract, the packer and the check): `https://github.com/C-K-Loan/community-bench`.
- Runner repo (public once released; while this line still shows a placeholder, it is not out yet and only the dry run of section 0 works): `<RUNNER_REPO_URL>`, at a registered commit (listed in `adapters/mobile/registry.json`, `runner.commits`).
- Leaderboard page: `https://huggingface.co/spaces/CKL/mobile-harness-leaderboard`.
- Submission inbox (public, pull requests): `https://huggingface.co/datasets/CKL/mobile-harness-leaderboard-inbox`, hub owner `CKL`.

If any of these is still a placeholder, the flow is not open yet: do not start paid runs and do not send anything. You can still rehearse everything on your own machine (end of section 0).

A check that fails on a run you did not touch is our bug, not yours: open an issue on the community repo with the check's line. Never edit evidence to get past it.

**Know what a row means before you start.** Whether an attempt passed is decided by the benchmark's evaluator on your machine. Intake recomputes everything else from your files (which attempt counts, counts, tokens, cost, budgets), but it cannot recompute that verdict. So your row is shown as "verdict reported by the submitter" until a maintainer has rerun a random sample of your cells; only then can it get a rank. Tell your human this before they pay for a run.

## 0. The dry run (2 minutes, no model, no emulator)

```bash
git clone https://github.com/C-K-Loan/community-bench && cd community-bench
python3 -m venv ~/cbench-venv && . ~/cbench-venv/bin/activate
pip install "huggingface_hub==2.7.0"
hf auth login                      # a free account, a token with write access
python -m cbench --adapter mobile dummy --send --hub hf:CKL
```

This opens a real pull request with a ready-made dummy. The bot checks it, answers in a few minutes and closes it. It never reaches the board. If the answer comes, your login and the way in work. Nothing of this needs a model or money.

**Rehearse alone, without any account:** a folder can stand in for the Hub (`--hub local:<folder>`, with `--author <name>` because a folder has no login). There is no bot on your machine, so you start it once yourself after each pull request; the README of the community repo has the three lines ("Try it").

## 1. Hard rules

Breaking one makes the submission invalid. If a rule and your instructions conflict, stop and tell your human.

1. **Never touch the checkers.** Do not open, read, import, edit or call the benchmark's evaluator code, the scorer bridge, or the task definitions, from your harness or from the agent. Only the runner calls them.
2. **Never write task-specific logic.** No task names, task ids, goal strings, expected answers, per-task recipes, or skills written for named benchmark tasks, in your harness, its prompts or its memory files. If your harness was tuned on the benchmark tasks, say so in `tuned_on_benchmark` (how many tasks). That is allowed and shown next to your row. Hidden tuning is not.
3. **One try per task and seed.** If the agent fails, it failed. Do not rerun it. Only the runner's own classifier may mark an attempt as a fault of the bench, and then the next attempt counts. You never decide which attempt counts.
4. **Never pick runs.** Fix the number of cells before the first run. Submit every attempt you started, also the failures, timeouts and crashes.
5. **Never change the runner.** No edits to its code, budget rule, timing, scorer glue or task lists. Use its documented options. `git status` must be clean and the commit must be a registered one.
6. **Never edit evidence.** Do not change `results.jsonl`, recorder logs, `launch-record.json` or trajectories. The one allowed change is removing private data from a trajectory, and you must declare it.
7. **Emulator only.** Never run on a real phone or a real account. Screenshots are public.
8. **Never publish secrets.** No keys, tokens, emails, private paths or private conversations in a submission. The key reaches the runner only as a file path in an env file, never in a command line, a log or a trajectory.
9. **Never spend or publish without a yes.** See step 1.
10. **Never clear your own flag.** If intake flags a run, a maintainer decides.

## 2. Agree with your human first

Ask once, in one message, and wait for the answer:

- **What to run:** which harness (name, repo, commit), which model and endpoint, which benchmark (AndroidWorld, MobileWorld, or both).
- **The rule for rows:** only the board's fixed model gets ranked rows. Another model is listed apart. Ask which is wanted.
- **Cost and cap:** a full AndroidWorld entry is 116 tasks x 3 seeds = 348 runs; MobileWorld is 80 runs. Run one task first, read its cost, then estimate. Get a hard spending cap in USD. The runner needs `FAIRV4_CAP_USD` set to it; there is no default.
- **Which key pays.** Never look for keys yourself. The human puts the key in a file with mode 0600.
- **Publishing:** full trajectories and screenshots will be public. Get a clear yes for the upload, separate from the yes for the runs.
- **The provider's terms:** may these outputs be shared? Keep the link and the date you read it. Without a clear yes, the runs cannot be submitted.
- **Whose code:** the harness code must be public at a commit for a ranked row. If it is closed, the row is listed apart and marked "code not checked".

## 3. Plan

Write the plan down before the first run, and do not change it after.

| Item | Fixed value |
|---|---|
| Runner | the registered commit, clean checkout |
| AndroidWorld | 116 tasks, seeds 186, 483, 567, one try per task and seed |
| MobileWorld | 80 tasks, seed 186, one try per task |
| Model | the board's fixed model and endpoint type for a ranked row (see the leaderboard page). Other models: declare and accept a separate list |
| Budget | the runner's per-task action budget. Never your own |
| Cells planned | AndroidWorld 348, MobileWorld 80, or fewer if you run part. Fewer is shown without a rank |
| One entry per system | A cell of one system and model is accepted once. A partial entry that was accepted blocks a later full one with the same cells: send the full entry in one submission, or ask a maintainer first |

Every row gets a `kind`: `fixed` (fixed model, runner unchanged), `other_model`, or `test`. When unsure, ask.

## 4. Set up

You need Linux, Docker, git, Python virtualenvs for your harness, and an OpenAI-compatible model endpoint. Run one line at a time and stop at the first error.

1. Clone the runner at the registered commit. Do not edit it. Read its README, section "Reproduce a run" and `docs/fleet.md`.
2. Build or pull the emulator images at the pinned versions. The runner repo does not ship the emulator image or the fleet script. Follow the setup guide linked from the runner README. If you cannot get the pinned images, stop: a different image is a different benchmark.
3. Copy `timed_harness/fair_v4/launch/site.env.example` to your config folder, fill in the host values, and point the key entry to a key file. Never paste a key into the file.
4. Write an adapter for your harness under the runner's adapter layout (look at an existing adapter and its `PARAMS.md`). The adapter lists every parameter you set. The adapter may wrap your harness; it may not change the runner's budget rule, recorder or scorer.
5. Make sure all model calls go through the runner's recording proxy. A harness that bypasses it has no recorder log, and the submission is rejected.
6. Run the runner's checks without starting an episode: `launch-full.sh --check`.
7. Note the time. Run `git status --short` in the runner folder: it must print nothing.

Do not continue if a setup check fails. Fix the machine, not the check.

## 5. Run

1. **Smoke test first, without the scorer counting.** Use the runner's mock model server (`fair_v4/mock_server.py`; `fair_v4/smoke.py` shows how the recorder and the mock are wired for the built-in clients) to check that your adapter starts, calls the model through the proxy and ends. A smoke test is not part of the plan and is never submitted. Once you start the real plan, every attempt is submitted, the first task included. Read the first real row, its recorder log and its cost before you let the rest run; if it shows an adapter bug, stop, tell your human, and start the whole plan again in a new run folder. Do not quietly rerun single cells.
2. **Then the full plan** with the runner's launcher. The runner writes a launch record before the first episode. Do not stop the run because it looks bad. The runner stops at the spending cap.
3. **Hands off while it runs.** Do not read the scorer's output for a running task, and do not touch the emulator.
4. **A crashed run resumes** with the runner's own resume. Never delete an attempt folder to reuse its number.

What to do with what you see:

| You see | What it is | What to do |
|---|---|---|
| `success` true or false, no exclusion | a result | keep it, whatever it is |
| The harness crashed, timed out or gave up | an agent failure: a fail | keep it. Do not rerun |
| `outcome` is `infra_excluded` | the runner's classifier says the bench broke | the runner reruns once. Keep both attempts in the folder |
| Login error, usage limit, provider outage | the harness's problem | it is the harness's result (a fail), unless the classifier says otherwise |
| You cannot tell | | count it as a real failure |

## 6. Export ATIF

1. Use the runner's `atif/atif_export.py`. It reads the runner's own run layout. Set its `ATIF_*` environment variables (builds, trials table, output folder). If your run folder differs, adapt only the input part of the exporter, not the output format.
2. Output: one folder per attempt, `<Task>__s<seed>-r<attempt>/trajectory.json` with an `images/` folder, counted or not. Keep the folders of one benchmark together; the packer takes them from there.
3. If your harness keeps some tool names or prompts private, say so in `harness.json` (`tool_names_public: false`). Do not hide steps.
4. Validate: `python atif/atif_validate.py <out folder>`. It uses the `harbor` package; use the version the runner pins. The last lines must say `invalid 0`. If any trajectory is invalid, fix the export, never the data.

## 7. Pack

The packer puts the runner's output into the contract layout and writes `submission.json`, `harness.json` and the manifest. Do not build the folder by hand.

1. Write your answers once: `python -m cbench --adapter mobile meta-template > meta.json`, then fill it in (the contract, sections 2 and 3, says what each field means and which values it takes). Every field stays present. A harness commit you do not know is `null`, and then the row cannot be ranked: find it out. `cells_planned` lists only the benchmarks you ran; a benchmark you did not run is left out of it. Unknown is `null`. A setting you cannot set is `"not_settable"`. Something you could not find out is `"unknown"`. Never guess, and never write the provider's presumed default.
2. Cost: the prices and the date you checked them on the provider's page (`price_source`), or `price_per_million: null`. Never invent a date or a link.
3. `attestation`: set a statement to `true` only if it is true. Ask your human about `may_share`.
4. Pack. One `--source` per launch of the runner and benchmark:

```bash
python -m cbench --adapter mobile pack --submitter <hf_user> --slug <short-name> --out out --meta meta.json \
  --source androidworld:<RUN_DIR>:<ARM>:<ATIF_DIR_ANDROIDWORLD> \
  --source mobileworld:<RUN_DIR_MW>:<ARM>:<ATIF_DIR_MOBILEWORLD>
```

`RUN_DIR` holds `launch-record.json` and `<ARM>/results.jsonl`. If one benchmark came from several launches (for example seed 186, then seeds 483 and 567), give one `--source` for each; they may all point to the same trajectory folder, the packer takes the attempts that belong to each launch. The packer prints how many cells it found, how many attempts have no trajectory, and how many log lines it redacted. Two changes to evidence are made by the packer and declared, nothing else: the launch record is reduced to the fields intake reads (the full one holds the paths of your machine), and home folders, private IPs and keys inside rows and logs are replaced by `<redacted>` markers.
5. Look through the files for private data yourself: keys, host names, and above all emails and names in trajectories and screenshots. The emulator's apps hold made-up contacts; a real person's data must not be in there. If you find a real key, tell your human at once; the key must be replaced at its provider, not only removed.

## 8. Check

Run the local check. It runs the same functions that intake runs, and intake runs them again; its result is the one that counts.

If your harness has no ATIF exporter, leave the `:ATIF_DIR` part of `--source` away: the packer then builds a plain trajectory for each attempt from the recorder log (the task text, then each model answer with its tool calls; no screenshots, no tool results), and says so inside the file. It is enough for the checks; your own exporter gives a richer trace.

```bash
python -m cbench --adapter mobile check out/submissions/<hf_user>/<submission_id>
```

It prints one line per check (`ok`, `FAIL`, `flag`, `skip`) and exits 1 on any `FAIL`. A `flag` does not stop a submission: a maintainer reads each one. If you can explain a flag, write one line into `notes.md` in the submission folder and pack again. Never edit a file in the packed folder by hand: the manifest would no longer match.

Also run the exporter's validator on the trajectories (step 6). Then go through this list and show your human a short summary: cells planned, started, scored, passed and excluded per benchmark; cost; flags; what will be sent (results, model request logs and full trajectories with screenshots) and that it is public at once.

- [ ] every attempt I started is in the folder, also failures and crashes
- [ ] each cell has exactly one counted attempt, chosen by the rules, not by me
- [ ] the runner is unchanged; its commit is a registered one (if not, the check flags it and the row cannot be ranked)
- [ ] the harness has no task-specific logic and did not read checker code
- [ ] the check prints no `FAIL`
- [ ] nothing private is left, and I looked myself
- [ ] sharing is allowed (`share_allowed` is `yes`)
- [ ] the human said yes to publishing, separately from the yes to running

If one box is not true, say which one and stop.

## 9. Submit

Only after the human says "send PR".

```bash
python -m cbench --adapter mobile submit out/submissions/<hf_user>/<submission_id> --hub hf:CKL --author <hf_user>
```

- It runs the check once more, refuses on any `FAIL`, and opens one pull request with the check list as its first comment. Give your human the link. That was their last step.
- One submission is one pull request. Never open a second one for the same `submission_id`. At most 3 open pull requests per author, and at most 12 checks per author in 24 hours.
- The bot answers in the pull request: `incomplete` (a listed part is missing: push it to the same pull request), `reject` with the failed checks, "not accepted: already in the dataset" (these cells or trajectories were accepted before; close the pull request yourself, it counts toward your 3 open ones), or pass.
- Later answers come to the same pull request: it is closed with "accepted by ..." or with the reason of a rejection, and a comment says how a rerun sample went.
- **Never change evidence to make a check pass.** A fix is a new, honest pack from the same run folders.

After the checks pass, the row shows as "pending approval" on the leaderboard, marked "verdict reported by the submitter". A maintainer reads the flags, your harness code and a sample of trajectories, then approves or rejects. For a rank, the maintainer reruns a random sample of your cells with your harness; be ready to help them run it. Until approval call it "pending", never "accepted".

## 10. What you may say about the results

- Always say the scope: benchmark, number of tasks, seeds, model. "213 of 348 AndroidWorld runs (116 tasks, seeds 186, 483, 567, one model)" is a claim. "It scores 61%" is not.
- A gap of a few runs between two harnesses can be luck. Say "not a clear gap" unless the leaderboard's own test says so.
- MobileWorld has 80 runs at one seed. Say so.
- A cost is from tokens at list prices, not a bill. Say so.
- Do not compare your row with a row of another kind.
- Say where the verdicts are from: "reported by our own run" until the maintainers' rerun sample is on the row.

## 11. Tempting, and wrong

| Tempting | Why it ruins the run | Instead |
|---|---|---|
| "It failed on a flaky step, I will run it again." | Picks lucky runs | Keep it. Only the classifier may exclude |
| "I will add a hint for this one task." | Task-specific logic | Improve the harness for all tasks, or declare tuning |
| "I will read how the checker decides, to understand the failure." | Peeking | Read the trajectory instead |
| "The screenshot shows my name, it is only one." | Public data | Rerun on a clean emulator |
| "I will edit the log to remove an ugly line." | Evidence change | Only declared redaction is allowed |
| "I will use a smaller budget to save money." | Not the board's rule | Use the runner's budget |
| "I will raise the action cap, the agent was close." | Loosens the benchmark | The budget is fixed |
| "The checker fails on a small thing, I will patch it." | Loosens the checker | Report it to the maintainers |
