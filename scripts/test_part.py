"""Run one part of the test suite, for CI (#1192): `python scripts/test_part.py 1/2 [--workers N] [pytest options]`.

The test files are sorted by name and dealt out in turn, so every file is in exactly one part and a new file needs no
list to be kept. `1/1` is the whole suite. The exit code is pytest's.

`--workers N` (`auto`: one per core; needs pytest-xdist) runs the files side by side, each file whole in one worker.
Tests marked `serial` (they hold the code to a few seconds of real time, which a busy machine breaks) then run on
their own afterwards. The two runs are `-m "not serial"` and `-m serial`, so no test is in both or in neither, and
the part passes only when both do. Their pytest options must not hold a `-m` of their own.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def files(part: str, root: Path = ROOT) -> list[str]:
    """The test files of part "i/n" (1-based), as paths from the repository root."""
    m = re.fullmatch(r"([1-9]\d*)/([1-9]\d*)", part)
    if not m or int(m[1]) > int(m[2]):
        raise ValueError(f"not a part: {part!r} (give 1/2, 2/2, ...)")
    i, n = int(m[1]), int(m[2])
    every = sorted(f.relative_to(root).as_posix() for f in (root / "tests").rglob("test_*.py"))
    mine = every[i - 1::n]
    if not mine:
        raise ValueError(f"no test files in part {part}")        # an empty part must not pass
    return mine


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
