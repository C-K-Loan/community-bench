# Submission contract v0.2: Mobile Harness Leaderboard

What a submitted harness run must look like. The contribution skill, the local check and intake all follow this file. If the skill and this file differ, this file is right. The check (`python -m cbench --adapter mobile check DIR`) is this contract as code: the same functions run on your machine and at intake, and the intake result is the one that counts.

Two benchmarks:
- **AndroidWorld**: 116 tasks, seeds 186, 483 and 567. One try per task and seed: 348 cells.
- **MobileWorld**: 80 tasks, seed 186. One try per task: 80 cells.

Words:
- **cell** = one task on one seed of one benchmark. **attempt** = one run of a cell. Exactly one attempt of a cell counts (section 4).
- **from runner** = written by the public bench runner. **you** = written by you or by the packer from your answers.
- **Unknown = `null`.** A field is never left out and never guessed. A setting the harness does not expose is `"not_settable"`; one you could not find out is `"unknown"`.

## What the check proves, and what it does not

We recompute everything the files allow: which attempt counts, how many cells passed and were scored, tokens, cost, action budgets, the runner's outcome labels, whether every file is as the manifest lists it.

We do **not** recompute whether an attempt passed. That verdict comes from the benchmark's evaluator on your machine, and it needs the emulator in the task's end state; a trajectory does not hold that. So every row says where its verdict is from:
- `claimed`: the verdict is the one your run reported. Shown on the board, never ranked.
- `sample_rerun`: a maintainer drew a random sample of your cells after your submission was accepted, reran them, and the row shows how many were rerun and how many agreed. Only such rows can get a rank.

## 1. Tree and names

```
submissions/<hf_user>/<submission_id>/
├── submission.json                         you (packer)
├── harness.json                            you (packer)
├── MANIFEST.sha256.json                    packer: sha256 and size of every other file
├── notes.md                                optional, you
├── runs/<bench>/                           bench = androidworld | mobileworld
│   ├── results.jsonl                       from runner: one row per attempt, counted or not
│   ├── launch-record.json                  from runner, reduced by the packer (see below)
│   └── recorder/<task>-<seed>-r<n>.llm.jsonl   from runner: one row per model request
└── atif/<bench>/<Task>__s<seed>-r<n>/
    ├── trajectory.json                     from the exporter: ATIF v1.8, one per attempt
    └── images/*.png|jpg                    screenshots the trajectory points to
```

- `hf_user`: the Hugging Face account that opens the pull request. `submission_id`: `<YYYYMMDD>-<slug>`, slug `[a-z0-9-]{3,40}`.
- Allowed files: only these names. Types: `.json`, `.jsonl`, `.md`, `.png`, `.jpg`, `.jpeg`. No links, no archives, nothing executable. An image file must start like a PNG or JPEG.
- Limits, measured on four full entries (about 1.8 GB and 10,600 files each; the biggest single file, a recorder log, was 76 MB): one file at most 100 MB, at most 25,000 files and 4 GB in all.
- Screenshots come from the emulator only. A run on a real phone or a real account is rejected.

**Two declared changes to evidence, made by the packer, nothing else:**
1. `launch-record.json` is reduced to the fields intake reads. The runner's full record holds the paths and the environment of your machine. The sha256 of the original is kept (`original_sha256`).
2. Home folders, mount paths, private IPs and keys inside results rows and recorder logs are replaced by `<redacted>` markers; `submission.json.redactions` says how many lines changed. Tokens and counts are never touched.

## 2. submission.json

| Field | Type | Values, example | Check |
|---|---|---|---|
| `schema_version` | string | `"mhl-submission/0.2"` | |
| `submission_id`, `submitter` | string | section 1 | = folder names = pull request author |
| `display_name`, `affiliation`, `contact` | string or null | shown as credit. `contact` is a public handle, never an email | privacy scan |
| `kind` | string | `fixed`, `other_model`, `test` | **computed by us**; a different declared value is a flag and ours is shown |
| `system_id` | string | `[a-z0-9.-]{3,40}`, the harness and its version, `myharness-1.0` | a cell of one system and model is accepted once |
| `benchmarks` | array | `{"bench", "cells_planned", "cells_started"}` per benchmark | counts recomputed |
| `model` | object | section 3 | = recorder logs |
| `runner` | object | `{"repo", "commits": [40 hex, ...], "clean": true}` | every launch's commit is listed; a registered commit is needed for a rank |
| `cost` | object | `currency` `"USD"`, `price_per_million` `{"input", "cached_input", "output"}` or null, `price_source` `{"url", "checked_at"}` (prices without it are flagged), `cache_discount_applied`, `bench_only_costs_removed` (must be true) | cost recomputed from recorder tokens; null prices = no cost shown |
| `tuned_on_benchmark` | object | `{"value": false, "n_tasks": 0, "note": null}` | shown next to the row, never hidden |
| `task_specific_assets` | boolean | `false` | `true` is rejected |
| `operator` | string | `human`, `agent`, `agent_with_human_approval` | |
| `skill_version` | string or null | version of the contribution skill used | |
| `attestation` | object | all `true`: `all_started_attempts_included`, `evidence_unchanged`, `no_private_data`, `may_share`, `did_not_read_checkers`, `emulator_only`, `no_rerun_of_agent_failures` | a `false` is rejected |
| `redactions` | object or null | written by the packer | |
| `created_at` | string | UTC, `"2027-01-15T09:31:07Z"` | |

`cells_planned` is fixed before the first run. A full entry plans and hands in every cell (348 and 80). Fewer is a partial entry: shown, never ranked; a benchmark you did not run is not listed. You hand in every cell you planned, also the fails. A cell of one system and model is accepted once, so an accepted partial entry blocks a later full one with the same cells.

## 3. model and harness.json

`model`: `id` (exact id as sent), `provider`, `endpoint_type` (`openai_chat_completions`, `anthropic_messages`, `other:<name>`), `thinking` (`off`, `on`, null), `quantization`, `weights` (object or null), `temperature`, `top_p`, `max_output_tokens`, `sampling_seed` (a number, `"not_settable"`, `"unknown"`), `output_terms_url`, `output_terms_checked_at`, `share_allowed` (`yes`; `unknown` is rejected; `no` is not submitted).

`harness.json`:

| Field | Values |
|---|---|
| `schema_version` | `"mhl-harness/0.2"` |
| `name`, `version` | free text, as you call it |
| `public`, `repo`, `commit`, `license` | is the code public, where, at which commit (40 hex). Not public, or no repo or commit: flagged, "code not checked", no rank |
| `agent_kind` | free text: `single_agent`, `planner_executor`, ... |
| `tools` | sorted tool names, or null; `tool_names_public` false if you keep them private |
| `prompt_sha256` | sha256 of the system prompt, or null |
| `screen_input` | what the model sees: `screenshot`, `a11y_tree`, `screenshot+a11y_tree`, ... |
| `action_budget_rule` | must be `"runner"` |
| `retries_on_provider_error` | a number, or null if unknown |
| `changes_to_runner` | must be `"none"` |

## 4. results.jsonl and the one try

One row per attempt, as the runner wrote it. Intake reads: `task`, `seed`, `attempt`, `model`, `success` (true, false, or null = not scored), `excluded` (null, or the runner's reason for a fault of the bench), `outcome`, `actions`, `action_budget`, `budget_cap`, `llm_calls`, `tokens_in`, `tokens_out`, `cache_read_tokens`, `cost_usd`, `seconds`.

**Which attempt counts.** Intake decides, by these rules, never you:
1. The first attempt counts, whatever its outcome, unless the runner excluded it as a fault of the bench (task init, scorer, device, glue).
2. If an attempt is excluded, the next one counts. Attempts are numbered 1, 2, ... without a gap.
3. A harness crash, a give-up, a timeout, a used-up action budget, a model-service error the harness did not survive: all are the agent's result. The cell is a fail and is never rerun. An attempt after the counted one is a rejection.
4. A cell whose attempts are all excluded is listed and left out of the denominator. The board shows "k of n" with the real n.
5. An excluded attempt in which the agent had already made model requests and actions is flagged, and a maintainer reads why.

Also checked per counted attempt: `actions` at most `action_budget` (more = the cell counts as fail, flagged); `action_budget` possible under the runner's rule (AndroidWorld at most 30, MobileWorld at most 50); `outcome` is what the runner's own rule gives for the row; tokens equal the sums of the recorder log; `llm_calls` equals its number of requests (a request that was cut off with an error after the row was written may be extra); every recorded request went to `model.id`.

## 5. Kinds and levels (computed)

| Kind | What it is | Where it shows |
|---|---|---|
| `fixed` | the board's fixed model (today `deepseek-ai/DeepSeek-V4.1-Flash-1017`, thinking off, OpenAI-compatible chat completions) | main list |
| `other_model` | any other model or endpoint type | own list, never ranked against `fixed` |
| `test` | declared as a test, or made-up data | stored, never ranked |

| Level | In the submission | Shows as |
|---|---|---|
| R0 | rows that could not be checked | not accepted |
| R1 | consistent rows, manifest and launch records; logs or trajectories not complete | "partial evidence", no rank |
| R2 | R1 + a recorder log and a valid trajectory for every counted attempt | pending, then approved |
| R3 | R2 + a maintainer's rerun sample | badge, with "k of n agreed" |

**Rerunning a contributor's harness runs their code.** A harness runs as the same user as the runner and can read the key file from disk, even though the key is not in its environment. Rerun only on a throwaway machine made for that rerun (never on a lab machine, also not in a container on one), with no lab network and no other secrets, using a low-limit model key made for that rerun and deleted afterwards. See `docs/INBOX-THREAT-MODEL.md`, "Reruns".

**A rank needs all of:** approved, kind `fixed`, both benchmarks in full, level R2, a registered runner commit, public harness code at a commit, and a rerun sample. A partial entry can get a rerun sample and the R3 badge too; it still has no rank.

## 6. Guardrails

| Found | Result |
|---|---|
| A file with a name, type or place not in section 1; a link; over the limits | rejected |
| Manifest and folder differ | rejected |
| Task list, budget cap or a test switch in a launch record differs from the registered values; checkout not clean | rejected |
| Runner commit not registered | flag; no rank |
| A second attempt after an agent result; a gap in attempt numbers; a counted attempt without verdict | rejected |
| Tokens or request counts differ from the recorder log; another model in the log | rejected |
| A tool call that names evaluator code or task definitions | rejected |
| A tool call that edits app data directly (sqlite3, content provider, `/data/data`) | flag |
| A key, token or home folder in any text file; a file that is not UTF-8 | rejected; a real key must be replaced at its provider |
| An email address or private IP in logs or trajectories | flag: the emulator's apps hold made-up contacts; a person looks |
| The same cell of the same system and model already accepted; a trajectory already in the dataset | not accepted |
| `task_specific_assets` true; an attestation false; `share_allowed` not yes | rejected |
| A FAKE- model id | rejected (test data only) |

What the checks cannot see is listed in KNOWN-LIMITS.md.

## 7. The pull request

- Target: the public inbox dataset, as a pull request, never a push to main. One submission = one pull request = one `submissions/<hf_user>/<submission_id>/` folder and nothing outside it.
- `python -m cbench --adapter mobile submit DIR --hub hf:<owner> --author <you>` runs the check, refuses on any FAIL and opens it. At most 3 open pull requests per author; intake runs at most 12 checks per author in 24 hours.
- Intake starts when every part listed in `submission.json` is in the pull request. Until then it answers "incomplete".
- After opening: evidence is never changed to make a check pass. Everything you send is public at once.
