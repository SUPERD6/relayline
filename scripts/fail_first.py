"""Check that the same pytest cases fail at the merge base and pass in this checkout."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


# Also loaded as a pytest plugin in each child. Keep full node IDs (including
# parameters) and distinguish import errors from an interrupted or empty run.
_cases: dict[str, str] = {}
_collection: dict[str, str] = {}


def pytest_collection_modifyitems(config, items):
    # Deselect old cases in both runs so their outcomes cannot affect pytest's exit code.
    saved = Path(os.environ["FAIL_FIRST_REPORT"]).with_name("existing.json")
    existing = set(json.loads(saved.read_text(encoding="utf-8"))) if saved.exists() else set()
    excluded = [item for item in items if item.nodeid in existing]
    if excluded:
        _cases.update((item.nodeid, "existing") for item in excluded)
        items[:] = [item for item in items if item.nodeid not in existing]
        config.hook.pytest_deselected(items=excluded)
    _cases.update((item.nodeid, "not run") for item in items)


def pytest_exception_interact(call, report):
    if call.when == "collect":
        # pytest wraps a failed test module import in a CollectError.
        exc = call.excinfo.value
        if isinstance(exc, ImportError) or isinstance(exc.__cause__, ImportError):
            _collection[report.nodeid] = "import error"


def pytest_collectreport(report):
    if report.failed:
        _collection.setdefault(report.nodeid, "collection error")
    elif report.skipped:
        _collection[report.nodeid] = "skipped"


def pytest_runtest_logreport(report):
    if report.failed and report.when != "call":
        _cases[report.nodeid] = f"{report.when} error"
    elif _cases.get(report.nodeid) == "failed":
        # Subtests share the method's node ID. Its final call can pass after a subtest failed.
        return
    elif report.when == "call" or report.skipped:
        _cases[report.nodeid] = "skipped" if hasattr(report, "wasxfail") else report.outcome


def pytest_sessionfinish(session):
    Path(os.environ["FAIL_FIRST_REPORT"]).write_text(json.dumps([_cases, _collection]), encoding="utf-8")


def git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", *args], cwd=root, capture_output=True,
        env=dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_LFS_SKIP_SMUDGE="1", GIT_ALLOW_PROTOCOL=""),
    )
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", "replace").strip() or f"git {args[0]} failed")
    return result.stdout.decode("utf-8").rstrip("\n")


def select(root: Path, base: str, names: list[str]) -> list[Path]:
    from ccx.workspace import canonical

    if names:
        paths = [canonical(name) for name in names]
    else:
        changed = git(root, "diff", "--no-renames", "--name-only", "-z", "--diff-filter=AM", base, "HEAD", "--")
        paths = [root / name for name in changed.split("\0")
                 if Path(name).match("test_*.py") or Path(name).match("*_test.py")]
    selected = []
    for path in paths:
        if not path.is_file() or canonical(path) != path or not path.is_relative_to(root):
            raise ValueError(f"expected a test file inside the checkout: {path}")
        rel = path.relative_to(root)
        if any(part.lower() == ".git" for part in rel.parts) or rel.suffix != ".py":
            raise ValueError(f"expected a Python test file: {rel}")
        selected.append(rel)
    if not selected:
        raise ValueError("no changed test files; specify test files explicitly")
    return list(dict.fromkeys(selected))


def run_tests(root: Path, files: list[Path], scratch: Path, *, collect_only=False) -> tuple[dict, dict, int]:
    report = scratch / "results.json"
    # Only the reporter goes on PYTHONPATH. The caller's checkout (including
    # its ccx package) must not supply missing modules to the detached tree.
    env = dict(os.environ, PYTHONPATH=str(scratch), FAIL_FIRST_REPORT=str(report),
               PYTEST_ADDOPTS="", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    # Don't leave bytecode for the original files when replacing them in the same second.
    args = [sys.executable, "-B", "-X", "utf8", "-m", "pytest", "-p", "_fail_first_report", "-p", "no:cacheprovider",
            "-q", "--rootdir=.", "--continue-on-collection-errors", "-o", "addopts="]
    if collect_only:
        args.append("--collect-only")
    result = subprocess.run(
        [*args, "--", *(file.as_posix() for file in files)],
        cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
    )
    if result.returncode not in (0, 1, 5) or not report.is_file():
        raise RuntimeError(f"pytest exited {result.returncode}\n{result.stdout.strip()}")
    cases, collection = json.loads(report.read_text(encoding="utf-8"))
    report.unlink()
    return cases, collection, result.returncode


def compare(base, head, before, after, files) -> int:
    old, base_errors, base_code = before
    new, head_errors, head_code = after
    imports = {file for file, error in base_errors.items() if error == "import error"}
    problems = [f"{error} on base: {file}" for file, error in base_errors.items() if file not in imports]
    problems.extend(f"{error} on head: {file}" for file, error in head_errors.items())
    nodes = old.keys() | new.keys()
    seen = {node.partition("::")[0] for node in nodes}
    for file in files:
        if file.as_posix() not in seen and file.as_posix() not in head_errors:
            problems.append(f"no tests collected: {file.as_posix()}")
    existing = {node for node in nodes if old.get(node) == "existing" or new.get(node) == "existing"}
    nodes -= existing
    incomplete = bool(problems)
    good = 0
    for node in sorted(nodes):
        prior = "failed" if node.partition("::")[0] in imports else old.get(node, "not collected")
        current = new.get(node, "not collected")
        if prior == "failed" and current == "passed":
            good += 1
        if prior != "failed":
            label = "already passed" if prior == "passed" else prior
            problems.append(f"{label} on base: {node}")
        if current != "passed":
            problems.append(f"{current} on head: {node}")
    note = f" (import error on base: {', '.join(sorted(imports))})" if imports else ""
    if nodes and not problems and (base_code, head_code) != (1, 0):
        problems.append(f"unexpected pytest exit codes: base {base_code}, head {head_code}")
        incomplete = True
    if incomplete:
        note += " (incomplete)"
    print(f"fail-first: {good}/{len(nodes)} new tests fail on {base} and pass on {head}{note}")
    if existing:
        print(f"existing tests not counted: {len(existing)}")
        if not nodes:
            print("only cases that already existed at the base were selected; rerun with --all-cases to check them")
    for problem in problems:
        print(problem)
    return 1 if problems or not nodes else 0


def main() -> int:
    from ccx.workspace import canonical

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="origin/main", help="local revision (default: origin/main)")
    parser.add_argument("--all-cases", action="store_true", help="also require cases already present at the merge base")
    parser.add_argument("tests", nargs="*", help="test files (default: committed additions or changes on this branch)")
    args = parser.parse_args()
    root = canonical(git(Path.cwd(), "rev-parse", "--show-toplevel"))
    ref = git(root, "rev-parse", "--verify", "--end-of-options", args.base + "^{commit}")
    base = git(root, "merge-base", ref, "HEAD")
    files = select(root, base, args.tests)
    head = git(root, "rev-parse", "--short", "HEAD")
    if git(root, "status", "--porcelain"):
        head += "-dirty"
    with tempfile.TemporaryDirectory(prefix="fail-first-") as tmp:
        scratch = canonical(tmp)
        shutil.copyfile(__file__, scratch / "_fail_first_report.py")
        tree = scratch / "base"
        try:
            git(root, "worktree", "add", "--detach", str(tree), base)
            if not args.all_cases:
                originals = [file for file in files if canonical(tree / file) == tree / file and (tree / file).is_file()]
                if originals:
                    cases, _, _ = run_tests(tree, originals, scratch, collect_only=True)
                    (scratch / "existing.json").write_text(json.dumps(list(cases)), encoding="utf-8")
            for file in files:
                dest = tree / file
                if canonical(dest) != dest:
                    raise ValueError(f"refusing to copy through a symlink: {file}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(root / file, dest)
            before = run_tests(tree, files, scratch)
        finally:
            if tree.exists():
                git(root, "worktree", "remove", "--force", str(tree))
        after = run_tests(root, files, scratch)
    return compare(git(root, "rev-parse", "--short", base), head, before, after, files)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("fail-first: interrupted", file=sys.stderr)
        sys.exit(130)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"fail-first: {exc}", file=sys.stderr)
        sys.exit(2)
