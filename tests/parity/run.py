"""Compare two ccx commands without installing either in the harness environment."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from harness import CASES, check_expected, diff, run_case


def executable(value: str) -> list[str]:
    if value.lstrip().startswith("["):
        try:
            argv = json.loads(value)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(f"invalid command JSON: {exc}") from exc
    else:
        argv = [value]
    if not argv or not all(isinstance(s, str) and "\0" not in s for s in argv) or not argv[0].strip():
        raise argparse.ArgumentTypeError("expected a path or a nonempty JSON array of strings")
    found = shutil.which(argv[0])
    if not found:
        raise argparse.ArgumentTypeError(f"executable not found: {argv[0]}")
    # Preserve virtual environment symlinks. Commands run with a fresh cwd.
    argv[0] = str(Path(found).absolute())
    return argv


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--a", type=executable, required=True)
    parser.add_argument("--b", type=executable, required=True)
    cases = {case.name: case for case in CASES}
    parser.add_argument("--case", action="append", choices=cases)
    args = parser.parse_args()

    def compare(name):
        case = cases[name]
        errors = []
        with tempfile.TemporaryDirectory(prefix="ccx-parity-") as tmp:
            results = []
            for side, exe in (("A", args.a), ("B", args.b)):
                try:
                    out = run_case(exe, case, Path(tmp) / side)
                except (OSError, ValueError, subprocess.SubprocessError) as exc:
                    errors.append(f"{name} {side}: {exc}")
                    continue
                results.append(out)
                errors.extend(f"{name} {side}: {error}" for error in check_expected(case, out))
            if len(results) == 2:
                errors.extend(f"{name} {d}" for d in diff(*results))
        return errors

    selected = args.case or list(cases)
    failed = 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        for errors in pool.map(compare, selected):
            if errors:
                failed += 1
                print(*errors, sep="\n")
    print(f"{len(selected)} cases, {failed} failed")
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
