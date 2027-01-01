# Inbox threat model (Mobile Harness Leaderboard community flow)

State: tested locally and rehearsed once on the real Hub with a dummy pull request (2027-01-01).

## What the inbox is
One public Hugging Face dataset. A contributor opens one pull request that adds one folder
`submissions/<hub user>/<id>/` with result rows (JSONL), recorder logs (JSONL), ATIF trajectories (JSON),
a manifest and a meta file. Two more public datasets hold what we accept (runs, board file).

## Rules
1. **Submissions are data.** Nothing from a submission is run, imported, unpickled or evaluated. The checks parse
   JSON and JSONL and compare numbers. Allowed file endings only (json, jsonl, md, png, jpg, jpeg); links and
   non-regular files are refused; any other layout than the one folder is refused.
2. **Two steps, two privilege levels.**
   - Fetch (has the Hub token, has network): downloads exactly the commit of the pull request into a fresh
     folder, counts files and bytes, refuses over-limit trees. It parses nothing.
   - Check (no token, no network): runs in a bubblewrap sandbox with an empty environment, its own /tmp, the
     submission mounted read-only, one output folder, a time limit, and memory and process limits. The home folder,
     the lab network and every secret are outside its view. Tests prove: no network, no home, no environment, input read-only.
3. **Limits.** Per submission: 25,000 files, 4 GB in all, 100 MB per file, 16 MB per JSON document, 2,000 rows per result file (values in
   `adapters/mobile/checks.py`). Per author: at most 3 open pull requests, 12 checks in 24 hours. All authors together: 60 checks in 24 hours.
   What is over a limit gets one answer and waits or is not checked. One check at a time.
4. **No route into the lab.** The watcher only makes outgoing calls to the Hub API. It opens no port and takes no
   webhooks. It runs as a plain user process, niced.
5. **One secret.** A fine-grained Hub token that can write to the three datasets and nothing else, read by name
   from the secret store, never printed, never passed to the check step. If it leaks, the damage is limited to those
   three datasets, which are restorable from their history.
6. **What we collect.** The contributor's Hub user name (public anyway) and the files they chose to send. No
   e-mail, no forms. The guide says so and tells them what gets published.
7. **What we show.** Every contributor-controlled string is cut to printable ASCII and a length limit before it
   reaches a comment or the board. The board file is data (JSON); the page must insert it as text, never as HTML.
8. **Publishing needs a person.** The bot only writes a gray "pending" entry and one comment. A maintainer approves
   or rejects; only named maintainers can. A pass/fail number stays marked "claimed" until a maintainer rerun.
9. **Secrets in a submission.** The contributor's packer scrubs home paths, private addresses and key-shaped strings;
   the intake checks again and refuses. Reject with the secret flag removes the files from the pull request head.

## Open points (honest)
- A pull request on a public dataset is visible to everyone the moment it is opened, before any check. A leaked
  key in it is public; our removal only cleans the head, the Hub keeps history. The guide warns about this.
- The GitHub workflow variant is written but never tried. The Hub-side removal is tried; its limit is in "Takedown".
- bubblewrap needs unprivileged user namespaces on the host; the watcher refuses to check without the sandbox.
- Maintainer reruns of a sample run a contributor's harness code. That is a separate step, by hand, and must
  happen in a throwaway machine without lab access. No policy for it is written yet.

## Takedown (abusive or illegal content, leaked secrets)
A pull request is public from the moment it is opened. The three datasets hold nothing private, so a takedown never has to protect
our own data, only to remove theirs. Steps, fastest first:
1. Close the pull request and hide it: `python -m cbench.approve --adapter mobile --hub hf:<owner> --pr <num> --by <maintainer> --reject "..." --secret`
   removes the files from the head of the pull request and closes it. The bot's comment says why, without repeating the content.
2. What step 1 does not do (tried on the real Hub, 2027-01-01, private dataset, dummy pull request): the earlier commit of the
   pull request stays readable by its commit id, also after the history of its ref was squashed. The Hub offers the owner no call
   that removes it. So for content that must be gone (illegal content, a live key): report it to the Hub (`Report` on the
   discussion), and use step 3 until they have removed it.
3. Emergency brake: set the inbox dataset to private (one setting, as the owner). Nothing in it is readable from outside then.
   This stops the flow for everyone until it is public again. Last resort: delete the inbox dataset and create it again; it holds
   only pull requests, accepted runs live in the other two datasets.
4. A leaked key is told to its owner in the comment ("replace it at the provider"); removal does not make a key safe again.
Tried on the real Hub before the inbox was made public: step 1 (works as described) and the limits of step 2 (as described).

## Reruns of a contributor's harness
A rerun runs code we did not write. Rules:
1. Only on a throwaway machine made for this rerun (a rented or local virtual machine that is deleted afterwards). Never on a lab
   machine, never in a container on one.
2. That machine has no lab network, no tailnet, no shared folders, and no secret except one model key made for this rerun, with a
   spend limit, deleted afterwards.
   Reason: an arm runs as the same user as the runner and can read the key file from disk, so the key must be one that is cheap to lose.
3. The harness is fetched at the commit named in the submission. Nothing is copied back except the result rows and logs, as data.
4. Who pays for the model calls of a rerun is an open decision of the owner. Until it is made, no rerun is run, and community rows
   stay "reported by the submitter, not ranked".
