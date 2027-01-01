#!/bin/bash
# compare_weightbench.sh STAGE_DIR AUTHOR OUT: the same pull request through the original weightbench pipeline and through the
# shared core with the weightbench adapter, each on its own local stand-in hub; then the stored files are compared.
# Needs: PY (python with the grader's packages), BENCH (benchmark checkout with artifacts/). Nothing is written outside OUT.
set -u; STAGE=$1 AUTHOR=$2 OUT=$3; HERE="$(cd "$(dirname "$0")/.." && pwd)"; UP="$(readlink -f "$HERE/adapters/weightbench/upstream")"
PY="${PY:?}"; BENCH="${BENCH:?}"; F=(); [ "${ALLOW_FAKE:-}" = yes ] && F=(--allow-fake)
rm -rf "$OUT"; mkdir -p "$OUT/tmp"; export TMPDIR="$OUT/tmp" PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1
cd "$HERE" && "$PY" -B - "$OUT/hub-core" "$STAGE" "$AUTHOR" <<'P' || exit 1
import sys
from cbench.hub import LocalHub
print("pull request", LocalHub(sys.argv[1]).open_pr("inbox", sys.argv[2], "[wb-arxiv] comparison", sys.argv[3]))
P
cp -r "$OUT/hub-core" "$OUT/hub-orig"
SHA=$("$PY" -B -c "import json;print(json.load(open('$OUT/hub-core/inbox/prs/1/meta.json'))['sha'])")
echo "== original"; (cd "$UP" && WBC_BOARD_LOCK="$OUT/lock-o" WORK="$OUT/work-orig" PYTHON="$PY" BENCH="$BENCH" ARTIFACTS="$BENCH/artifacts" ALLOW_FAKE="${ALLOW_FAKE:-}" \
  nice -n 10 bash pipeline/local_run.sh "local:$OUT/hub-orig" 1 "$SHA")
RO=(); for e in "$BENCH"/* "$BENCH"/.[!.]*; do [ -e "$e" ] && [ "$(basename "$e")" != runs ] && RO+=(--ro "$e"); done   # the benchmark's own runs stay outside
echo "== core"; (cd "$HERE" && CBENCH_BOARD_LOCK="$OUT/lock-c" CBENCH_PYTHON="$PY" nice -n 10 "$PY" -B -m cbench.run_local --adapter weightbench --hub "local:$OUT/hub-core" \
  --pr 1 --sha "$SHA" --author "$AUTHOR" --work "$OUT/work-core" "${RO[@]}" --opt "bench=$BENCH" --opt "artifacts=$BENCH/artifacts" "${F[@]}")
if [ "${APPROVE:-yes}" = yes ]; then
  echo "== approve"; (cd "$UP" && WBC_BOARD_LOCK="$OUT/lock-o" "$PY" -B -m pipeline.approve --hub "local:$OUT/hub-orig" --pr 1 --by "$AUTHOR" --own-runs 2>&1 | tail -2)
  (cd "$HERE" && CBENCH_BOARD_LOCK="$OUT/lock-c" "$PY" -B -m cbench.approve --adapter weightbench --hub "local:$OUT/hub-core" --pr 1 --by "$AUTHOR" --own-runs 2>&1 | tail -2)
fi
"$PY" -B - "$OUT" <<'P'
import json, sys
from pathlib import Path
out = Path(sys.argv[1])
SKIP = {"updated", "submitted_at", "approved_at", "accepted_at", "at"}   # time stamps
def norm(x):
    if isinstance(x, dict): return {k: norm(v) for k, v in x.items() if k not in SKIP}
    if isinstance(x, list): return [norm(v) for v in x]
    return x
def diff(a, b, path=""):
    if type(a) != type(b): yield f"{path}: {str(a)[:80]!r} != {str(b)[:80]!r}"
    elif isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b: yield f"{path}/{k}: only in {'core' if k in b else 'original'}"
            else: yield from diff(a[k], b[k], f"{path}/{k}")
    elif isinstance(a, list):
        if len(a) != len(b): yield f"{path}: {len(a)} != {len(b)} items"
        for i, (x, y) in enumerate(zip(a, b)): yield from diff(x, y, f"{path}[{i}]")
    elif a != b: yield f"{path}: {str(a)[:80]!r} != {str(b)[:80]!r}"
total = 0
for repo, rel, lines in (("results", "reports/1.json", False), ("results", "board.json", False), ("board", "data/board.json", False), ("runs", "index.jsonl", True)):
    fo, fc = out / "hub-orig" / repo / "files" / rel, out / "hub-core" / repo / "files" / rel
    if not fo.is_file() or not fc.is_file():
        print(f"{repo}:{rel}: original {'there' if fo.is_file() else 'MISSING'}, core {'there' if fc.is_file() else 'MISSING'}"); total += fo.is_file() != fc.is_file(); continue
    load = (lambda p: [json.loads(x) for x in p.read_text().splitlines() if x.strip()]) if lines else (lambda p: json.loads(p.read_text()))
    d = list(diff(norm(load(fo)), norm(load(fc))))
    total += len(d)
    print(f"{repo}:{rel}: {'same' if not d else str(len(d)) + ' differences'}" + ("" if fo.read_bytes() != fc.read_bytes() else " (byte for byte)"))
    for line in d[:15]: print("   ", line)
def tree(hub):
    root = out / hub / "runs" / "files"
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()) if root.is_dir() else []
print("runs dataset files:", "same list" if tree("hub-orig") == tree("hub-core") else "DIFFERENT list", len(tree("hub-core")))
for hub in ("hub-orig", "hub-core"):
    c = out / hub / "inbox" / "prs" / "1" / "comments.jsonl"
    print(hub, "pull request:", json.loads((out / hub / "inbox/prs/1/meta.json").read_text())["status"], "comments", len(c.read_text().splitlines()) if c.is_file() else 0)
co = [json.loads(x)["text"] for x in (out / "hub-orig/inbox/prs/1/comments.jsonl").read_text().splitlines()]
cc = [json.loads(x)["text"] for x in (out / "hub-core/inbox/prs/1/comments.jsonl").read_text().splitlines()]
print("comments:", "same text" if co == cc else "DIFFERENT text"); total += co != cc
print("TOTAL differences:", total); sys.exit(1 if total else 0)
P
