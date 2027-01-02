"""How often is a failed check's real error in what a retry is told? Replays saved GitHub Actions job logs, no model.

    gh api repos/<owner>/<repo>/actions/jobs/<job id>/logs > logs/<job id>.log     # for the ids in the jobs file
    python scripts/research/check_errors_replay.py logs/

For every log with a pytest failure section, the truth is the first `E` line of each failed test, read from the test's
own section of the whole log; for one of node's test runner, the first line of `error:` of each `not ok`. Printed for the last N characters alone and with the lines of
`ccx.checkerrors` in front: the logs that show at least one true error (its first 48 characters), the mean share of the failed tests whose error is
shown, and the median length. `narrow` cuts pytest's closing list at 80 columns, as pytest
does when it is not in CI (so in a `--check`)."""
from __future__ import annotations

import re
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ccx.checkerrors import errors, said  # noqa: E402

STAMP = re.compile(r"^\ufeff?\d{4}-\d\d-\d\dT[\d:.]+Z ?")
COLOUR = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def failed_step(log: str) -> str:
    """The output of the step that failed, without the runner's own lines."""
    lines = [COLOUR.sub("", STAMP.sub("", x)) for x in log.splitlines()]
    end = next((i for i, x in enumerate(lines) if x.startswith("##[error]Process completed")), None)
    if end is None:
        return ""
    start = max((i for i in range(end) if lines[i].startswith("##[endgroup]")), default=-1)
    return "\n".join(x for x in lines[start + 1:end] if not x.startswith("##[")) + "\n"


def truth(text: str) -> list[str]:
    """The first error line of each failed test."""
    found, open_ = [], False
    for line in text.split("\n"):
        if re.match(r"=+ (short test summary|warnings summary)", line):
            open_ = False
        elif re.match(r"_+ (\S.*?) _+$", line) and line.strip(" _"):
            open_ = True
        elif open_ and line.startswith("E  ") and line[1:].strip():
            found.append(line[1:].strip())
            open_ = False
    return found


def truth_of_node(text: str) -> list[str]:
    """The first line of what each failed test of `node --test` (TAP) gives as its error."""
    lines, found = text.split("\n"), []
    for i, line in enumerate(lines):
        if re.match(r"\s*not ok \d", line):
            after = "\n".join(lines[i + 1:i + 16]).partition("\n  ...")[0]
            if m := re.search(r"^\s*error: (?:[|>]-?\n\s*)?(.+)", after, re.M):
                found.append(m[1].strip())
    return found


def narrow(text: str) -> str:
    return "\n".join(x[:77] + "..." if re.match(r"(FAILED|ERROR) .*::", x) and len(x) > 80 else x
                     for x in text.split("\n"))


def flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def told(text: str, end: int) -> str:
    tail = text[-max(end, 800):]                       # as run_check keeps it
    return said({"tail": tail, "errors": errors(text, tail)}, end)[1]


def rows(texts: list[str], truth=truth) -> list[tuple]:
    known = [(t, truth(t)) for t in texts]
    known = [(t, e) for t, e in known if e]
    out = []
    for n in (400, 600, 800, 2000):
        for name, view in (("last", lambda t: t[-n:]), ("errors", lambda t: told(t, n))):
            shown = [(flat(view(t)), e) for t, e in known]
            if not shown:
                continue
            share = [sum(flat(x)[:48] in s for x in e) / len(e) for s, e in shown]
            out.append((name, n, sum(x > 0 for x in share), len(share), round(statistics.mean(share), 2),
                        round(statistics.median(len(view(t)) for t, _ in known))))
    return out


def main(folder: str) -> int:
    texts = [failed_step(f.read_text(encoding="utf-8", errors="replace")) for f in sorted(Path(folder).glob("*.log"))]
    for label, change in (("as in CI", str), ("narrow", narrow)):
        print(f"{label}: what, characters, logs with a true error, of, mean share of failures, median length")
        for row in rows([change(t) for t in texts if t]):
            print("  ", *row)
    print("node's test runner, the same numbers:")
    for row in rows([t for t in texts if t and not truth(t)], truth_of_node):
        print("  ", *row)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
