"""Did the acceptance command test what the run changed ([check] sensitivity = "reach", off as shipped)?

After a check that passed, the same command runs again in a copy of the folder where the changed files are as they were
before the run; the tests the run wrote or changed stay as they are now. No AI is asked, and the folder the work is in is
not touched. In the run's record, `check`:

    reached      "yes"      the check does not pass without the change (and in such a copy, with the change, it does)
                 "no"       it passes without the change, so passing says nothing about it: `weak` too
                 "unknown"  could not be told, or nobody looked
    reached_why  one sentence: how that is known, or why it is not
    reached_seconds

For a job in two repositories (ccx/alongside.py) the copies of both lie beside each other as the folders do, and the same is asked
about the second one: `reached_beside`, `reached_beside_why`, and `tests_beside`, the tests, test settings and check scripts
the job wrote or changed there.

"yes" is about the change as a whole: some of it is tested, maybe not all, and the tests may still ask for the wrong
thing. A command that fails now and then can give a wrong answer."""
from __future__ import annotations

import contextlib
import os
import re
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

from . import own_files
from .assessment import not_seen_to_run
from .changed import changes, diff_base, is_test_file
from .check_baseline import Checks, differing, pinned
from .coverage import names_of
from .runners import git_exe, real_objects
from .testrules import is_test_settings
from .testsran import one_failed
from .untracked import file_bytes, file_text, untracked_changed
from .workspace import full_tree

NOT_LOOKED = 'nobody looked ([check] sensitivity = "reach" does)'
WEAK, NOTE = "it passes without this change too", "it says nothing about this change: add a test that fails without it"
_COMPILED = re.compile(r"(^|/)__pycache__/|\.py[co]$")
DOCUMENTS = (".md", ".rst", ".adoc")             # not .txt: requirements.txt
# beside is_test_file: what tests compare with, and .NET's names for test projects
_TESTS = re.compile(r"(^|/)(?i:testdata|__snapshots__)/|\.[Tt]ests?/|(Tests|(^|[/._-])tests)\.\w+$")
# tests in the file they test: taking the file out takes them out too
_INSIDE = re.compile(r"""#\[(\w+::)*test|cfg\(test\)|^\s*>>> |\bdef test_|\bunittest\b|@Test\b|import\.meta\.vitest|^test "|"""
                     r"\[(Fact|Theory|Test|TestMethod)\]", re.M)
# what says which files are built and what is installed: the tests may need its change as much as the code does
_BUILD = re.compile(r"(^|/)(CMakeLists\.txt|go\.(mod|sum|work)|Cargo\.toml|package-lock\.json|pnpm-lock\.yaml|pom\.xml|setup\.py|"
                    r"requirements[^/]*\.txt|environment\.ya?ml|GNUmakefile|Makefile|\.?justfile|Taskfile\.ya?ml|meson\.build|BUILD(\.bazel)?|Gemfile|"
                    r"composer\.json|mix\.exs|Package\.swift|[^/]+\.(lock|sln|slnx|csproj|fsproj|vbproj|cmake|gradle(\.kts)?))$", re.I)
# a command that goes to another folder, or to something that runs already: it may use the folder itself, not the copy
_AWAY = re.compile(r"""\b(docker|podman|ssh|wsl|kubectl|curl|wget)\b|\blocalhost\b|\b127\.0\.0\.1\b|"""
                   r"""\b(cd|pushd)\s+(/d\s+)?["']?([~/$%]|[A-Za-z]:)""", re.I)
# a path in the command that may lead back to the folder itself: /d/work/x, C:\x, ~/x, $HOME/x
_ELSEWHERE = re.compile(r"""(^|[\s"'=(])(~|\$|%\w|/(?!dev/)[^/\s]+/|[A-Za-z]:[\\/])""")


def of(check: dict | None) -> tuple[str, str] | None:
    """(reached, why) of a check that passed, "unknown" where nobody looked; None when there is none to ask about."""
    if not check or check.get("passed") is not True:
        return None
    there = f"; of the second folder: {check['reached_beside']}, {check.get('reached_beside_why')}" if check.get("reached_beside") else ""
    return check.get("reached") or "unknown", (check.get("reached_why") or NOT_LOOKED) + there


def _a_test(name: str) -> bool:
    return is_test_file(name) or is_test_settings(name) or bool(_TESTS.search(name))


def _tests_inside(file: Path) -> bool:
    try:
        return bool(_INSIDE.search(file_text(file)))
    except OSError:                                      # deleted
        return False


def _goes_there(repos: list[dict], folder: str, copied: list[str]) -> str | None:
    """What says where the second repository really is, a file of the two (`copied`: those the copies got besides what Git tracks)
    or a variable: the tests may have gone there, not to the copy. Looked for by its last two folders, however the way to them is written."""
    end = "/".join(Path(folder).parts[-2:]).lstrip("/\\") if len(Path(folder).parts) > 2 else folder.replace("\\", "/")
    for name, value in os.environ.items():
        if name not in ("PWD", "OLDPWD", "PYTHONPATH") and end.casefold() in value.replace("\\", "/").casefold():
            return f"the variable {name}"
    ways = [x for way in (end, end.replace("/", "\\"), end.replace("/", "\\\\")) for x in ("-e", way)]
    for one in repos:
        got = subprocess.run([git_exe(Path(one["repo"])), "grep", "-l", "-i", "-F", *ways, one["head"]], cwd=one["repo"], capture_output=True,
                             text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=60, env=real_objects())
        if got.returncode != 1:                          # 0: there is one, else git could not tell
            return got.stdout.partition("\n")[0].partition(":")[2] or "a file"
    for one in map(Path, copied):
        try:
            raw = file_bytes(one)
            text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8", "replace").replace("\\\\", "/").replace("\\", "/")
        except OSError:                                  # it cannot be told
            return one.name
        if end.casefold() in text.casefold():
            return one.name
    return None


def _printed(check: dict) -> str:
    """All of it that was kept. The end alone may be a long trace, or what was built."""
    out = [str(check.get("tail") or "")]
    for stream in ("stdout_path", "stderr_path"):
        with contextlib.suppress(OSError, KeyError):
            out.append(Path(check[stream]).read_text(encoding="utf-8", errors="replace"))
    return "\n".join(out)


def _count(check: dict) -> int:
    """How many tests passed, by the last lines of what it printed. 0 when they do not say it."""
    return sum(int(n) for n in re.findall(r"\b(\d+) passed\b", str(check.get("tail") or "")))


def _look(check: dict, checks: Checks, cwd: Path, snap: dict | None, found: tuple | None, left: list[str],
          only: Callable[[list[str]], list[str]] | None = None, home: tuple[Path, str | None] | None = None,
          second: tuple[Path, str | None] | None = None) -> tuple[str, str]:
    if not snap:
        return "unknown", "no snapshot from before the run"
    tree, names, untracked = found or (None, [], [])
    if not all(_a_test(n) or _COMPILED.search(n) for n in untracked):
        return "unknown", "files Git did not track were changed, and their old text is not known"
    if not tree:
        return "unknown", "Git could not say what changed"
    base, start = diff_base(cwd, snap), pinned(cwd, tree)
    at = pinned(*home) if home and home[1] else start               # where the command runs
    if home and not home[1]:
        return "unknown", "Git could not say how the first folder is"
    if any(x["status"] != "ready" for x in (start, at)):
        return "unknown", start.get("reason") or at["reason"]
    folders = [Path(x["repo"]) for x in (start, at)]
    along = pinned(second[0], second[1] or "") if second else None
    if along and along["status"] != "ready":
        return "unknown", along["reason"]
    # a new file is the run's when it was not there before; one that was there is, whatever Git calls the change (a rename)
    changed = {n: had for n, had in differing(start, base).items()
               if (had or n in names) and not n.startswith(".ccx/") and not _COMPILED.search(n)}
    if any(not had and n not in untracked and n in (snap.get("untracked") or []) for n, had in changed.items()):
        return "unknown", "Git tracks files now that were there before the run, untracked"
    if only:                                             # one piece of several done as one run: the others' changes stay in
        mine = set(only(list(changed)))
        changed = {n: had for n, had in changed.items() if n in mine}
    if any(_BUILD.search(n) and not is_test_settings(n) for n in changed):
        return "unknown", "a build file or a list of dependencies was changed, and the tests may need that as much as the code"
    if any(not had and not (Path(start["repo"]) / n).is_relative_to(cwd.resolve()) for n, had in changed.items()):
        return "unknown", "there are new files outside the folder of the run, maybe not its own"
    named = names_of(check["cmd"], list(changed))
    for module in re.findall(r"\s-m\s+([\w.]+)", check["cmd"]):              # python -m tools.verify
        path = "/" + module.replace(".", "/")
        named += [n for n in changed if f"/{n}".endswith((path + ".py", path + "/__main__.py"))]
    if home:
        # a new file with tests in it, whatever it is called; those in a file that was there are taken out with it
        if tests := [n for n, had in changed.items() if _a_test(n) or n in named
                     or not had and not n.lower().endswith(DOCUMENTS) and _tests_inside(Path(start["repo"]) / n)]:
            check["tests_beside"] = tests[:20]
    kept = [n for n in named if not _a_test(n)]
    code = {n: had for n, had in changed.items() if not _a_test(n) and n not in named}
    if not code:
        return "unknown", "nothing but tests, or files the command names, was changed" if changed else "nothing was changed" if not only else "of the files this piece names, none was changed"

    def passes(name: str, put_back=None) -> tuple[bool | None, str, dict]:
        """(does it, or None; why it cannot be told; what `run_there` gave)."""
        kwargs = {"beside": (start, put_back)} if home else {"put_back": put_back, **({"beside": (along, None)} if along else {})}
        out = checks.run_there(check["cmd"], at, f"check.{len(checks.record['checks'])}.{name}{'.beside' * bool(home)}", **kwargs)
        ran = out.get("check") or {}
        if out.get("cleanup_path"):
            left.append(out["cleanup_path"])
        if ran.get("own_files_changed"):
            own_files.spoil(check, ran["own_files_changed"])
        if ran.get("stopped") or not ran and out.get("reason"):
            return None, out["reason"], {}
        if type(ran.get("passed")) is not bool or ran.get("exit") == -1 or checks.record.get("git_held"):
            return None, "the command did not run to its end", {}
        if ran.get("broken"):
            return None, "there the command could not test anything", {}
        if ran["passed"] and one_failed(_printed(ran)) and not one_failed(_printed(check)):       # `pytest | tail`
            return None, "there it ended with exit code 0, but its report says that a test failed", {}
        if (home or along) and ran["passed"] and not_seen_to_run(ran) and not not_seen_to_run(check):
            return None, "there no test was seen to run", {}
        if home and ran["passed"] and _count(ran) < _count(check):
            return None, f"there {_count(ran)} tests passed, not {_count(check)}", {}
        # the check may start a program that the job wrote there: that it is missing says nothing about a test
        if home and not ran["passed"] and not one_failed(_printed(ran)):
            return None, "it does not pass there, but no test was seen to fail", {}
        if home and not ran["passed"] and one_failed(_printed(check)):
            return None, "it does not pass there, but it says that a test failed also when it passes", {}
        return ran["passed"], "", out

    new = sum(not had for had in code.values())
    put_back = (f"with {len(code)} changed file{'s' if len(code) > 1 else ''} as before the run"
                + (f" ({new} of them new, so not there)" if new else ""))
    without, why, there = passes("without", put_back=(base, code))
    origins = there.get("import_origins") or []
    if without is None:
        return "unknown", f"not run without the change: {why}"
    if without:
        if any(Path(p).resolve().is_relative_to(folder) for p in origins for folder in folders):
            return "unknown", "in the copy it still ran code of the folder itself"
        if home and (says := _goes_there([at, start], start["repo"], there.get("copied") or [])):
            return "unknown", f"{says} says where the second repository is, so the tests may have gone there and not to the copy"
        if all(n.lower().endswith(DOCUMENTS) for n in code):
            return "unknown", "nothing but documents and tests was changed"
        if _AWAY.search(check["cmd"]) or not origins and _ELSEWHERE.search(check["cmd"]):
            return "unknown", "the command reaches outside the copy, so it may have tested the folder itself"
        if kept:
            return "unknown", f"the command names {kept[0]}, which was changed too and was not taken out"
        if any(_tests_inside(Path(start["repo"]) / n) for n in code):
            return "unknown", "tests and code are in the same changed file, so both were taken out"
        return "no", f"it passes {put_back} too"
    if check.get("passed") is not True:
        return "unknown", "the check does not count"
    with_it, why, _ = passes("with")
    if with_it is None:
        return "unknown", f"not run in a copy: {why}"
    if not with_it:
        return "unknown", "in a copy of the folder it does not pass with the change either"
    return "yes", f"it does not pass {put_back}"


def before(checks: Checks, cwd: Path, snap: dict | None, only: Callable[[list[str]], list[str]] | None = None, *,
           first: Path | None = None, second: Path | None = None) -> Callable[[dict], None]:
    """To be called before the check runs: the folder is taken as it is now. The answer looks at the check once it passed.
    `only`: of the changed files (named from the top of the repository), those whose change is asked about; all when None.
    `first`: `cwd` is the second folder of a job (ccx/alongside.py), and the check runs in this one. Then the answer is under
    `reached_beside` and `reached_beside_why`. `second`: that folder, when `cwd` is the first one; it lies beside the copy, as it is."""
    try:
        failed: list[str] = []
        found = (full_tree(cwd), changes(Path(snap["repo"]), snap, failed, names_only=True)[0], list(untracked_changed(snap))) if snap else None
        found = None if failed else found
        home, along = first and (first, full_tree(first)), second and (second, full_tree(second))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        found, home, along = None, first and (first, None), second and (second, None)
    return lambda check: look(check, checks, cwd, snap, found, only, home, along)


def look(check: dict, checks: Checks, cwd: Path, snap: dict | None, found: tuple[str | None, list[str], list[str]] | None,
         only: Callable[[list[str]], list[str]] | None = None, home: tuple[Path, str | None] | None = None,
         second: tuple[Path, str | None] | None = None) -> None:
    """Write `reached` and why into `check`. `found`: the folder as the check found it, without what the check itself
    wrote: (its tree, the names of the changed files, those of them that Git did not track before the run). Never fails a run."""
    began, left = time.monotonic(), []
    try:
        reached, why = _look(check, checks, cwd, snap, found, left, only, home, second)
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as e:
        reached, why = "unknown", f"could not be looked at: {' '.join(str(e).split())[:160]}"
    why += "".join(f"; a copy could not be removed: {path}" for path in left)
    if home:
        check.update(reached_beside=reached, reached_beside_why=why, reached_seconds=round(check.get("reached_seconds", 0) + time.monotonic() - began, 1))
        return
    check.update(reached=reached, reached_why=why, reached_seconds=round(time.monotonic() - began, 1))
    if reached == "no" and not check.get("weak"):
        check.update(weak=WEAK, note=NOTE)
