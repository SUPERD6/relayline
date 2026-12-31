"""Run one part of the test suite, for CI (#1192): `python scripts/test_part.py 1/2 [--workers N] [pytest options]`.

Every test file is in exactly one part. The files are dealt by how long each took when it was last measured
(tests/data/file_seconds.json): the longest first, each to the part that has the least so far. Dealt by name, one new
file moved every later one to another part, and a part could get most of the long files. A file that is not in the table
counts as a middling one, so a new file needs no entry. `1/1` is the whole suite. The exit code is pytest's.

`--learn LOG...` writes the table anew from the logs of CI's Windows jobs, which print the seconds of every file
(`--file-seconds`, tests/conftest.py). Give it every part of a run, better of several: machines differ in speed.

`--workers N` (`auto`: one per core; needs pytest-xdist) runs the files side by side, each file whole in one worker.
Tests marked `serial` (they hold the code to a few seconds of real time, which a busy machine breaks) then run on
their own afterwards. The two runs are `-m "not serial"` and `-m serial`, so no test is in both or in neither, and
the part passes only when both do. Their pytest options must not hold a `-m` of their own.
"""
from __future__ import annotations

import json
import re
import statistics
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TABLE = "tests/data/file_seconds.json"


def files(part: str, root: Path = ROOT) -> list[str]:
    """The test files of part "i/n" (1-based), as paths from the repository root."""
    m = re.fullmatch(r"([1-9]\d*)/([1-9]\d*)", part)
    if not m or int(m[1]) > int(m[2]):
        raise ValueError(f"not a part: {part!r} (give 1/2, 2/2, ...)")
    i, n = int(m[1]), int(m[2])
    every = _every(root)
    took = seconds(root)
    usual = statistics.median(took.values()) if took else 1
    parts: list[list[str]] = [[] for _ in range(n)]
    load = [0] * n
    for f in sorted(every, key=lambda f: (-took.get(f, usual), f)):
        least = load.index(min(load))
        parts[least].append(f)
        load[least] += took.get(f, usual)
    if not parts[i - 1]:
        raise ValueError(f"no test files in part {part}")        # an empty part must not pass
    return sorted(parts[i - 1])


def _every(root: Path) -> list[str]:
    return sorted(f.relative_to(root).as_posix() for f in (root / "tests").rglob("test_*.py"))


def seconds(root: Path = ROOT) -> dict[str, int]:
    """How long each test file took when it was last measured; empty without a table."""
    table = root / TABLE
    return json.loads(table.read_text(encoding="utf-8")) if table.exists() else {}


def learn(logs: list[str], root: Path = ROOT) -> dict[str, int]:
    """Write the table from CI logs: per file the mean of the jobs that ran it. One that none ran keeps its entry."""
    if not logs:
        raise ValueError("--learn takes the logs to read")
    seen: dict[str, list[float]] = {}
    for log in logs:
        jobs: list[dict[str, float]] = []       # one file may hold the logs of several (`gh run view --log`)
        for line in Path(log).read_text(encoding="utf-8", errors="replace").splitlines():
            if "test_part: part " in line:
                jobs.append({})
            _, found, table = line.partition("file seconds: ")
            if found and jobs and table.startswith("{"):        # two a job: the files side by side, the serial tests
                for f, s in json.loads(table).items():
                    jobs[-1][f] = jobs[-1].get(f, 0) + s
        if not jobs or not all(jobs):
            raise ValueError(f"no 'file seconds' line of a job in {log}")
        for f, s in ((f, s) for job in jobs for f, s in job.items()):
            seen.setdefault(f, []).append(s)
    old = seconds(root)
    new = {f: max(1, round(statistics.mean(seen[f]))) if f in seen else old[f]
           for f in _every(root) if f in seen or f in old}
    (root / TABLE).write_text(json.dumps(new, indent=0) + "\n", encoding="utf-8", newline="\n")
    return new


def runs(part: list[str], workers: str | None, options: list[str]) -> list[list[str]]:
    """The pytest arguments of each run, in order."""
    if workers is None:
        return [[*options, *part]]
    return [[*options, "-n", workers, "--dist", "loadfile", "-m", "not serial", *part],
            [*options, "-m", "serial", *part]]


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    if argv[0] == "--learn":
        try:
            print(f"test_part: {len(learn(argv[1:]))} files in {TABLE}")
        except (OSError, ValueError) as e:
            print(f"test_part: {e}", file=sys.stderr)
            return 2
        return 0
    options, workers = argv[1:], None
    if options[:1] == ["--workers"]:
        if len(options) < 2 or not re.fullmatch(r"auto|[1-9]\d*", options[1]):
            print("test_part: --workers takes a number or auto", file=sys.stderr)
            return 2
        workers, options = options[1], options[2:]
        if any(o.startswith("-m") for o in options):
            print("test_part: -m cannot be given with --workers", file=sys.stderr)
            return 2
    try:
        mine = files(argv[0])
    except ValueError as e:
        print(f"test_part: {e}", file=sys.stderr)
        return 2
    print(f"test_part: part {argv[0]}, {len(mine)} files", flush=True)
    failed = 0
    for i, args in enumerate(runs(mine, workers, options)):
        code = subprocess.call([sys.executable, "-m", "pytest", *args], cwd=ROOT)
        if i and code == 5:
            code = 0            # no serial test in this part's files
        failed = failed or code
    return failed


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
