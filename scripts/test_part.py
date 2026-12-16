"""Run one part of the test suite, for CI (#1192): `python scripts/test_part.py 1/2 [pytest options]`.

The test files are sorted by name and dealt out in turn, so every file is in exactly one part and a new file needs no
list to be kept. `1/1` is the whole suite. The exit code is pytest's.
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


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        mine = files(argv[0])
    except ValueError as e:
        print(f"test_part: {e}", file=sys.stderr)
        return 2
    print(f"test_part: part {argv[0]}, {len(mine)} files", flush=True)
    return subprocess.call([sys.executable, "-m", "pytest", *argv[1:], *mine], cwd=ROOT)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
