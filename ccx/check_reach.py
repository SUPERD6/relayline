"""Did the acceptance command test what the run changed ([check] sensitivity = "reach", off as shipped)?

After a check that passed, the same command runs again in a copy of the folder where the changed files are as they were
before the run; the tests the run wrote or changed stay as they are now. No AI is asked, and the folder the work is in is
not touched. In the run's record, `check`:

    reached      "yes"      the check does not pass without the change (and in such a copy, with the change, it does)
                 "no"       it passes without the change, so passing says nothing about it: `weak` too
                 "unknown"  could not be told, or nobody looked
    reached_why  one sentence: how that is known, or why it is not
    reached_seconds

"yes" is about the change as a whole: some of it is tested, maybe not all, and the tests may still ask for the wrong
thing. A command that fails now and then can give a wrong answer."""
from __future__ import annotations

import subprocess
import time
from pathlib import Path

from . import own_files
from .changed import changes, diff_base, is_test_file
from .check_baseline import Checks, differing, pinned
from .testrules import is_test_settings
from .untracked import untracked_changed
from .workspace import full_tree

NOT_LOOKED = 'nobody looked ([check] sensitivity = "reach" does)'
WEAK, NOTE = "it passes without this change too", "it says nothing about this change: add a test that fails without it"
DOCUMENTS = (".md", ".rst", ".adoc")             # not .txt: requirements.txt


def of(check: dict | None) -> tuple[str, str] | None:
    """(reached, why) of a check that passed, "unknown" where nobody looked; None when there is none to ask about."""
    if not check or check.get("passed") is not True:
        return None
    return check.get("reached") or "unknown", check.get("reached_why") or NOT_LOOKED


def _a_test(name: str) -> bool:
    return is_test_file(name) or is_test_settings(name)


def _look(check: dict, checks: Checks, cwd: Path, snap: dict | None) -> tuple[str, str]:
    if not snap:
        return "unknown", "no snapshot from before the run"
    if not all(_a_test(n) for n in untracked_changed(snap)):
        return "unknown", "files Git did not track were changed, and their old text is not known"
    tree = checks.tree or full_tree(cwd)
    names, _ = changes(cwd, snap, failed := [], names_only=True)
    if not tree or failed:
        return "unknown", "Git could not say what changed"
    base, start = diff_base(cwd, snap), pinned(cwd, tree)
    code = {n: had for n, had in differing(start, base).items()
            if n in names and not _a_test(n)}
    if not code:
        return "unknown", "nothing but tests was changed" if names else "nothing was changed"

    def passes(name: str, **kwargs) -> tuple[bool | None, str, list[str]]:
        """(does it, or None; why it cannot be told; the files its Python programs came from)."""
        out = checks.run_there(check["cmd"], start, name, **kwargs)
        ran = out.get("check") or {}
        if ran.get("own_files_changed"):
            own_files.spoil(check, ran["own_files_changed"])
        if type(ran.get("passed")) is not bool or ran.get("exit") == -1 or checks.record.get("git_held"):
            return None, out.get("reason") if ran.get("exit") != -1 and out.get("reason") else "the command did not run to its end", []
        return ran["passed"], "", out.get("import_origins") or []

    put_back = f"with {len(code)} changed file{'s' if len(code) > 1 else ''} as before the run"
    without, why, origins = passes("check.without", put_back=(base, code))
    if without is None:
        return "unknown", f"not run without the change: {why}"
    if without:
        if any(Path(p).resolve().is_relative_to(Path(start["repo"])) for p in origins):
            return "unknown", "in the copy it still ran code of the folder itself"
        if all(n.lower().endswith(DOCUMENTS) for n in code):
            return "unknown", "nothing but documents and tests was changed"
        return "no", f"it passes {put_back} too"
    if check.get("passed") is not True:
        return "unknown", "the check does not count"
    with_it, why, _ = passes("check.with")
    if with_it is None:
        return "unknown", f"not run in a copy: {why}"
    if not with_it:
        return "unknown", "in a copy of the folder it does not pass with the change either"
    return "yes", f"it does not pass {put_back}"


def look(check: dict, checks: Checks, cwd: Path, snap: dict | None) -> None:
    """Write `reached` and why into `check`. Never fails a run."""
    began = time.monotonic()
    try:
        reached, why = _look(check, checks, cwd, snap)
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as e:
        reached, why = "unknown", f"could not be looked at: {' '.join(str(e).split())[:160]}"
    check.update(reached=reached, reached_why=why, reached_seconds=round(time.monotonic() - began, 1))
    if reached == "no" and not check.get("weak"):
        check.update(weak=WEAK, note=NOTE)
