# Known limits

What the flow does not prove. Said here so that nobody reads more into a board row than is in it.

## Mobile Harness Leaderboard

1. **Pass or fail is not recomputed.** It comes from the benchmark's evaluator on the contributor's machine. Rows say "verdict reported by the submitter" until a maintainer's rerun sample is on the row. A contributor who edits verdicts and keeps every file consistent is only caught by that sample.
2. **The rerun sample is small** (30 of 348 AndroidWorld cells, 10 of 80 MobileWorld cells) and agents are not deterministic: a rerun can differ without any cheating. The row shows "k of n agreed"; it is evidence, not proof. There is no fixed threshold yet; a maintainer decides.
3. **A rerun needs the harness.** A closed harness cannot be rerun by us, so it never gets a rank.
4. **The runner cannot be pinned yet.** No commit of a public runner is registered, so every submission is flagged "runner commit not registered" and nothing is ranked. Launch records are reduced by the packer; intake sees the hash of the original, not the original.
5. **Recorder logs come from the contributor's machine.** Tokens and cost are recomputed from them, so they are as honest as the logs.
6. **The scan for evaluator access reads tool calls in trajectories.** A harness that reads checker code outside of tool calls is not seen. That is what reading the harness code at approval is for.
7. **Private data:** keys, tokens and home folders are found by patterns; a key of an unknown shape is not. Emails and names inside screenshots are not read at all. Everything in a pull request is public the moment it is opened; a rejected pull request stays readable on the Hub.
8. **Same cells twice:** a second submission of the same system and model is refused by name. A renamed system is a new system to the check. The other way round, an accepted partial entry blocks a later full entry of the same system; a maintainer has to take the old one out by hand, there is no command for it yet.

## The core

9. **Real Hub: rehearsed once.** On 2027-01-01 a dummy pull request went through submit, watcher, sandboxed check, bot answer and a reject with file removal on the real Hub. A full non-dummy entry, approve and the rerun commands have run on the local stand-in hub only. After a removal the earlier commit of a pull request stays readable by its id (`docs/INBOX-THREAT-MODEL.md`, "Takedown").
10. **Removing a leaked key:** the files can be taken out of the head of a pull request, but the earlier commit stays readable by its id. The key must be replaced at its provider.
11. **One watcher per state file**, and the board lock is a file lock on one machine. Two maintainers' machines writing one board at the same time are kept apart only by the Hub's "revision moved" refusal.
12. **The sandbox is bubblewrap**: no network, empty environment, read-only inputs, limits on time, memory and processes. The mobile check parses JSON and reads the first bytes of images; it opens no archive and runs nothing from a submission.

## WeightBench adapter

13. Compared with the original pipeline on three submissions (report, board, index and comments the same). The live WeightBench intake does not use this core.
14. The original's audit of logs has a total time limit, so its note can differ between two runs of the same submission. Scores do not.
