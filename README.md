# community-bench: one contribution flow for benchmark leaderboards

People send results of their own runs to a public leaderboard as a pull request. A bot checks every submission in a sandbox, a gray "pending" entry appears on the board, and a maintainer accepts or rejects it. Nothing a contributor sends is ever run.

This repo is that flow, once, for more than one benchmark:

- `cbench/`: the core. It knows pull requests, fetching, the sandbox, reports, the board and approval. It knows no benchmark.
- `adapters/<name>/`: everything one benchmark needs: its contract, its checks, its board fields.
  - `adapters/mobile/`: the Mobile Harness Leaderboard (phone agents on AndroidWorld and MobileWorld).
  - `adapters/weightbench/`: WeightBench. A thin adapter that calls the code of `weightbench-community` at a pinned commit.

Status, 2027-01-01: live for the mobile adapter. The inbox, runs and results datasets are public on Hugging Face under `CKL/mobile-harness-leaderboard-*` and the check bot runs. Tried on the real Hub with a dummy submission only (submit, sandboxed check, bot answer, reject with file removal); a full entry, approval and reruns have run on the local stand-in only. The bench runner for real entries is not public yet. The weightbench adapter has run on the local stand-in only.

## The way of a submission

```
contributor machine                      maintainer side
-------------------                      ---------------
run the benchmark's public runner
pack   (python -m cbench pack)
check  (python -m cbench check)  ----->  same checks again at intake; only that result counts
submit (one pull request on the
        public inbox dataset)    ----->  watch      finds the new commit (limits per author, dead letters, one watcher)
                                         fetch      downloads exactly that commit: bytes only, names and sizes checked
                                         verify     in the sandbox: no network, empty environment, read-only inputs
                                         last check one small, valid report, or "it did not finish"
                                         prepublish gray "pending approval" entry + the bot's answer in the pull request
                                         approve    a maintainer: files compared with the checked ones again,
                                                    copied to the runs dataset, entry turns "approved"
```

## Where a verdict comes from

Every board row says it, and rows of different kinds never share a ranking:

| `verdict_source` | Meaning | Example |
|---|---|---|
| `rescored` | intake computes the score itself from the submitted files | WeightBench: the submitted weights are graded again |
| `claimed` | the pass or fail is the one the contributor's own run reported; intake recomputed everything else | Mobile: a trajectory does not hold the end state of the emulator |
| `sample_rerun` | a maintainer reran a random sample of cells, drawn after acceptance; the row shows "k of n agreed" | Mobile, needed for a rank |

## Try it (2 minutes, no account, no model)

```bash
H=local:$PWD/../cb-hub; W=$PWD/../cb-work
python3 -m cbench --adapter mobile dummy --send --hub $H --author alice          # the dry run
python3 -m cbench.watch --adapter mobile --hub $H --state $W/state.json --once \
  --run "python3 -m cbench.run_local --adapter mobile --hub $H --pr {num} --sha {sha} --author {author} --work $W --allow-fake"
cat ../cb-hub/inbox/prs/1/comments.jsonl                                         # the bot's answer
```

Needs Python 3.10+ and bubblewrap (`bwrap`). The core and the mobile adapter use the standard library only; `huggingface_hub==2.7.0` is needed only for `--hub hf:<owner>`.

Tests: `python -m pytest tests` (53 tests; two run the real sandbox). `tests/compare_weightbench.sh` runs one submission through the original WeightBench pipeline and through this core and compares what both store.

## Maintainer commands

| Step | Command |
|---|---|
| watch the inbox | `python -m cbench.watch --adapter A --hub H --state FILE --run "<runner command with {num} {sha} {author}>"` |
| check on this machine | `python -m cbench.run_local --adapter A --hub H --pr N --sha S --author U --work DIR` |
| check on GitHub (clean machine, no login there) | `python -m cbench.run_github ... --repo OWNER/REPO` with `docs/verify.workflow.yml` |
| accept, reject | `python -m cbench.approve --adapter A --hub H --pr N --by YOU [--own-runs]`, `... --reject "reason" [--secret]` |
| mobile: rerun sample | `python -m cbench --adapter mobile rerun-draw --hub H --pr N --by YOU`, then `rerun-record --hub H --pr N --by YOU --agreed K` |

## A new benchmark

Write `adapters/<name>/adapter.py` with one subclass of `cbench.adapter.Adapter` (the class documents every method), two strict schemas (report and board), and your checks. Rules the core keeps for every adapter: kind, level and every number are computed from the files, never taken from the contributor; the privacy patterns are a floor an adapter can only add to; the check loads the adapter from the maintainer's checkout, never from a pull request.

## Files

`adapters/mobile/CONTRACT.md` (what a submission must look like), `adapters/mobile/skill/SKILL.md` (the skill a contributor gives to their agent), `KNOWN-LIMITS.md` (what the checks cannot see), `skill/install-community-bench/SKILL.md` (sets this flow up for a benchmark).

License: MIT. Parts of the core come from github.com/C-K-Loan/weightbench-community (MIT).
