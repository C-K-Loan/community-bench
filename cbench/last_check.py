"""Runs after the sandbox and outside it. The report is the only thing that leaves the job, so it must be a plain small file that
follows the schema. If it is missing (time or memory ran out) or odd, a short reject takes its place and the contributor gets an answer.

    python -m cbench.last_check REPORT --adapter A --pr N --sha S --author U
"""
import argparse
import sys
from pathlib import Path

from . import common, verify

LIMIT = 4 * 1024 * 1024


def problem(path: Path, pr: int, sha: str, author: str) -> str | None:
    if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1)):
        return "the report is not a plain file"
    if not path.exists():
        return "the check did not finish: it ran out of time or memory"
    try:
        rep = common.read_json_file(path, limit=LIMIT)
    except common.Refused as e:
        return str(e)
    if common.report_errors(rep):
        return "the report does not follow the schema"
    if (rep["pr"], rep["sha"], rep["author"]) != (pr, sha, author):
        return "the report is for another submission"
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("report", type=Path); ap.add_argument("--adapter", default=None)
    ap.add_argument("--pr", type=int, required=True)
    ap.add_argument("--sha", required=True); ap.add_argument("--author", required=True)
    a = ap.parse_args(argv)
    common.use(a.adapter)
    why = problem(a.report, a.pr, a.sha, a.author)
    if why:
        if a.report.is_symlink() or a.report.exists():
            a.report.unlink()
        verify.write_report(a.report, verify.crash_report(a, why, check_id="did_not_finish"))
    print(why or "the report is fine")
    return 0


if __name__ == "__main__":
    sys.exit(main())
