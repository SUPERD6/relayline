"""Did the run change what its acceptance command runs: the check script itself, and not only the code it looks at?

An AI can make `python check.py` pass by rewriting check.py. So after a check that passed, when the run changed or deleted a file
that was there before it and that the command runs, those files are put back as they were in a copy of the folder, with the rest
of the change left in, and the command runs there again. No AI is asked, and the folder the work is in is not touched. In the run's
record, `check["script_changed"]`:

    files    those files, from the top of the repository
    before   "passes"   with them as they were it passes too: the change did not help itself, and nothing else is said
             "fails"    it does not pass with them as they were, and it does in such a copy with them as they are now: not verified,
                        whoever reviewed it, until the person accepts it (assessment.missed)
             "unknown"  that could not be run: the check is `unconfirmed`, like one that shows no test (docs/check-counts.md)
    why      one sentence: how that is known, or why it is not
    asked    those of the files that the task names: the change may be what was asked for
    seconds

What the command runs: a script it names, the scripts in package.json for `npm test`, the Makefile for `make` and the like,
pytest's settings for pytest, and a check script that one of these names. Not: new files, test files (testrules.edited_tests
is about those), what such a script imports. A program is not a check script (`python app.py --selftest`): see _checks."""
from __future__ import annotations

import configparser
import json
import posixpath
import re
import subprocess
import time
import tomllib
from collections.abc import Callable
from pathlib import Path

from . import own_files
from .assessment import script_changed
from .changed import changes, diff_base
from .check_baseline import pinned, show_file
from .coverage import _runner, parts_of
from .printed import file_name
from .runners import git_exe, real_objects
from .testsran import one_failed
from .untracked import file_text, left_as_it_was, unquoted, untracked_changed
from .workspace import full_tree

SHOWN = 20
NOTE = "the check is part of this change: look at that file before you trust that it passed"
_SCRIPT = r"(?:py|sh|bash|ps1|bat|cmd|js|mjs|cjs|ts|mts|rb|pl|php|lua|r)"
_IS_SCRIPT = re.compile(rf"\.{_SCRIPT}$", re.I)
_NAMED = re.compile(rf"[\w@.\-/\\]+\.{_SCRIPT}\b", re.I)
_SHELL = re.compile(r"\.(sh|bash|ps1|bat|cmd)$", re.I)
# a test file by the name its runner finds it under: the rules for changed tests are about those
_TEST = re.compile(r"(^|/)(test_[^/]*|[^/]*(_test|\.test|\.spec))\.\w+$", re.I)
# what a script that checks is called, and the folders it lies in
_CHECKS = re.compile(r"(^|[^a-z])(self|pre|post|re|run)?(checks?|checker|tests?|tester|testing|verify|verifier|verification|validate|validator|validation|smoke"
                     r"|lint|asserts?|accept|acceptance|audit|grade|grader|judge|ci|e2e|qa|specs?|exam|evals?|all)([^a-z]|$)", re.I)
_CHECK_FOLDER = re.compile(r"(^|/)(tests?|checks?|ci|scripts?|tools?)/", re.I)
_PROGRAM = re.compile(r"(^|/)(src|lib|app|pkg|packages|cmd|bin)/|(^|/)(__main__|main|app|index|cli|server|manage|setup|run|start)\.\w+$", re.I)
_MAKE = ("Makefile", "makefile", "GNUmakefile")
_RECIPES = {"make": _MAKE, "gmake": _MAKE, "just": ("justfile", "Justfile", ".justfile"), "task": ("Taskfile.yml", "Taskfile.yaml"),
            "tox": ("tox.ini",), "nox": ("noxfile.py",), **dict.fromkeys(("npm", "pnpm", "yarn", "bun"), ("package.json",))}
_FOLDER = ("-C", "--directory", "--prefix", "--cwd", "--dir")          # of make, npm, pnpm, yarn: where the recipe is
_SETTINGS = {"pytest.ini": (), ".pytest.ini": (), "pytest.toml": (), ".pytest.toml": (), "conftest.py": (),
             "pyproject.toml": ("tool", "pytest"), "tox.ini": ("pytest",), "setup.cfg": ("tool:pytest",)}
# it may run what is there already, and not the copy
_AWAY = re.compile(r"\b(docker|podman|ssh|wsl|kubectl)\b", re.I)


def _for_checks(name: str) -> bool:
    return bool(_CHECKS.search(re.sub(r"([a-z])(?=[A-Z])", r"\1_", name.replace("\\", "/").rpartition("/")[2])) or _CHECK_FOLDER.search(name))


def _commands(cmd: str, deep: int = 2) -> list[list[str]]:
    """The simple commands in it, those in `bash -c "..."` too."""
    out = []
    for toks in parts_of(cmd):
        out.append(toks)
        if deep:
            out += [x for t in toks if " " in t for x in _commands(t, deep - 1)]
    return out


def _joined(base: str, name: str) -> str | None:
    """`name` seen from `base`, both from the top of the repository. None when it is outside."""
    got = posixpath.normpath(posixpath.join(base, name))
    return None if got.startswith(("..", "/")) else got


def _asked(cmd: str, top: Path, cwd: Path) -> tuple[dict[str, None], dict[str, None], bool]:
    """(the files the command names; those that say what it does, by its program; does it run pytest), from the top of the repository.
    They need not be there."""
    tops = sorted({top.as_posix(), top.resolve().as_posix()}, key=len, reverse=True)

    def seen(base: str, name: str) -> str | None:
        name = name.split("::")[0]
        for one in tops:
            if name.lower().startswith(one.lower() + "/"):
                return _joined("", name[len(one) + 1:])
        return None if name.startswith(("/", "~", "$", "%")) or name[1:2] == ":" else _joined(base, name)
    base = cwd.resolve().relative_to(top.resolve()).as_posix()
    named, recipes, pytest = {}, {}, False
    for toks in _commands(cmd):
        if toks[0] in ("cd", "pushd") and len(toks) > 1:
            base = seen(base, toks[-1]) or base
            continue
        run = _runner(toks)
        pytest = pytest or bool(run and run[0] == "pytest")
        for i, t in enumerate(toks):
            if t == "-m" and i + 1 < len(toks):                    # python -m tools.verify
                path = toks[i + 1].replace(".", "/")
                names = [path + ".py", path + "/__main__.py"]
            else:
                names = [t, *([t.split("=", 1)[1]] if "=" in t else []), *([t + end for end in (".bat", ".cmd", ".ps1")] if i == 0 and "." not in t else [])]
            named |= dict.fromkeys(filter(None, (seen(base, n) for n in names if n and not n.startswith("-"))))
        program = toks[0].rsplit("/", 1)[-1].lower().removesuffix(".exe").removesuffix(".cmd")
        program = next((t for t in toks[1:] if t in ("tox", "nox")), program) if program.startswith("python") else program
        at = next((seen(base, v) for i, t in enumerate(toks) for f in _FOLDER
                   if (v := toks[i + 1] if t == f and i + 1 < len(toks) else t.partition("=")[2] if t.startswith(f + "=") else "")), None) or base
        recipes |= dict.fromkeys(filter(None, (_joined(at, n) for n in _RECIPES.get(program, ()))))
    return named, recipes, pytest


def _scripts(text: str | None) -> dict | None:
    """`scripts` of a package.json. None when it cannot be read."""
    try:
        got = json.loads(text or "").get("scripts") or {}
        return got if isinstance(got, dict) else None
    except (ValueError, AttributeError):
        return None


def _section(name: str, text: str | None) -> object:
    """What a file says to pytest; all of it for one that is about nothing else, or that cannot be read."""
    at = _SETTINGS[name.rpartition("/")[2].lower()]
    try:
        if text is None or not at:
            return text
        if name.endswith(".toml"):
            return tomllib.loads(text).get(at[0], {}).get(at[1])
        ini = configparser.RawConfigParser()
        ini.read_string(text)
        return dict(ini[at[0]]) if at[0] in ini else None
    except (ValueError, AttributeError, configparser.Error):
        return text


def _named_inside(name: str, text: str) -> dict[str, None]:
    """The check scripts that a script, or the recipe of `make` or `npm`, runs, as far as its text says it."""
    if name.endswith("package.json"):
        text = "\n".join(map(str, (_scripts(text) or {}).values()))
    words = [w.replace("\\", "/") for w in _NAMED.findall(text[:200_000])]
    return dict.fromkeys(filter(None, (_joined(base, w) for w in words if _for_checks(w) for base in dict.fromkeys(("", posixpath.dirname(name))))))


def _checks(name: str, task: str) -> bool:
    """Is a script that the command names there to check? Yes by its name or folder, and for a shell script. Any other may be the
    program the work is about: no for one that is named or kept like one, or that the task names."""
    if _TEST.search(name) and not _SHELL.search(name):
        return False
    return _for_checks(name) or bool(_SHELL.search(name)) or not (_PROGRAM.search(name) or in_task(name, task))


def in_task(name: str, task: str) -> bool:
    return bool(re.search(rf"(?<![\w.-]){re.escape(name.rpartition('/')[2])}(?![\w-])", task, re.I))


def _differs(top: Path, base: str, names: list[str]) -> dict[str, str]:
    """{file: git's letter} of those of `names` (`**/x` for one in any folder) that are not as `base` has them, in the letters git knows them by."""
    specs = [f":(top,icase,glob){n}" if n.startswith("**/") else f":(top,icase,literal){n}" for n in names]
    out = ""
    for i in range(0, len(specs), 100):
        got = subprocess.run([git_exe(top), "diff", "--name-status", "--no-renames", "--no-ext-diff", "-z", base, "--", *specs[i:i + 100]], cwd=top,
                             capture_output=True, text=True, encoding="utf-8", errors="surrogateescape", stdin=subprocess.DEVNULL, timeout=60, env=real_objects())
        if got.returncode:
            raise OSError("Git could not say what changed")
        out += got.stdout
    parts = out.split("\0")
    return dict(zip(parts[1::2], parts[::2]))


def changed(cmd: str, cwd: Path, snap: dict | None, task: str = "") -> dict[str, bool]:
    """{file the command runs, that was there before the run and is not as it was: does `snap` have its old text}. {} when nothing says
    so. Raises OSError, ValueError or subprocess.SubprocessError when Git cannot tell."""
    if not cmd or not snap:
        return {}
    top = Path(snap["repo"])
    named, recipes, pytest = _asked(cmd, top, cwd)
    inside: dict[str, None] = {}
    for n in [*named, *recipes]:
        f = top / n
        if (n in recipes or _SHELL.search(n)) and f.is_file():
            inside |= _named_inside(n, file_text(f))
    settings = [f"**/{n}" for n in _SETTINGS] if pytest else []
    base = diff_base(cwd, snap)
    names = [*named, *recipes, *inside]
    if not names and not settings:
        return {}
    keys, by_recipe = {n.casefold() for n in names}, {n.casefold() for n in recipes}
    found = {n: how != "A" for n, how in _differs(top, base, [*names, *settings]).items()}
    # Git did not track these: their old text is not known
    loose = {n for raw in snap.get("untracked") or [] if (n := unquoted(raw)).casefold() in keys or pytest and n.rpartition("/")[2].lower() in _SETTINGS}
    found = {n: old for n, old in found.items() if old or n in loose}                                  # the others are new
    if loose:
        found = {n: old for n, old in found.items() if old or n not in left_as_it_was(snap, loose)}
        found |= dict.fromkeys((n for n in untracked_changed(snap) if n in loose and n not in found), False)

    def counts(n: str) -> bool:
        last = n.rpartition("/")[2].lower()
        if pytest and last in _SETTINGS:
            return not found[n] or _section(n, show_file(top, base, n)) != _section(n, _now(top / n))
        if n.casefold() in by_recipe:
            return last != "package.json" or not found[n] or _scripts(show_file(top, base, n)) != _scripts(_now(top / n))
        # not one that only lies in a folder which the command names
        return n.casefold() in keys and (_checks(n, task) if _IS_SCRIPT.search(n) or "." not in last else _for_checks(last) and not _TEST.search(n))
    return {n: old for n, old in found.items() if not n.startswith(".ccx/") and counts(n)}


def _now(file: Path) -> str | None:
    return file_text(file) if file.is_file() else None


def noted(cmd: str, cwd: Path, snap: dict | None, task: str) -> dict:
    """What the record of a check holds before anybody knows what came of it, for a review that starts beside it."""
    try:
        files = list(changed(cmd, cwd, snap, task))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return {}
    return {"script_changed": {"files": files[:SHOWN]}} if files else {}


def before(checks, cmd: str, cwd: Path, snap: dict | None, task: str = "", *, second: Path | None = None) -> Callable[[dict], None] | None:
    """To be called before the check runs: None when it is not about this, else what looks at the check once it passed. The folder is
    taken as it is now. `second`: the other folder of a job in two repositories, which lies beside the copy as it is."""
    try:
        if not (found := changed(cmd, cwd, snap, task)):
            return None
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return None                              # nothing says that such a file was changed
    try:
        tree, along = full_tree(cwd), second and full_tree(second)
    except (OSError, ValueError, subprocess.SubprocessError):
        tree, along = None, None
    return lambda check: _write(check, checks, cwd, snap, found, task, tree, second and (second, along))


def _write(check: dict, checks, cwd: Path, snap: dict, found: dict[str, bool], task: str, tree: str | None, second) -> None:
    began, left = time.monotonic(), []
    try:
        how, why = _again(check, checks, cwd, snap, found, tree, second, left)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as e:
        how, why = "unknown", f"could not be looked at: {' '.join(str(e).split())[:160]}"
    why += "".join(f"; a copy could not be removed: {path}" for path in left)
    files = list(found)[:SHOWN]
    asked = [f for f in files if in_task(f, task)]
    check["script_changed"] = {"files": files, "before": how, "why": why, **({"asked": asked} if asked else {}), "seconds": round(time.monotonic() - began, 1)}
    if how == "passes" or not check.get("passed"):             # the second: the check lost its word meanwhile
        return
    said = script_changed(check)
    if how == "unknown" and not check.get("none_ran"):
        check.setdefault("unconfirmed", said)
    if not check.get("weak"):
        check.update(weak=said, note=NOTE)


def _again(check: dict, checks, cwd: Path, snap: dict, found: dict[str, bool], tree: str | None, second, left: list[str]) -> tuple[str, str]:
    if gone := [n for n, old in found.items() if not old]:
        return "unknown", f"Git did not track {file_name(gone[0])}, so its old text is not known"
    if not tree or second and not second[1]:
        return "unknown", "Git could not say how the folder is"
    start, along = pinned(cwd, tree), second and pinned(*second)
    for x in filter(None, (start, along)):
        if x["status"] != "ready":
            return "unknown", x["reason"]
    top, base = Path(start["repo"]), diff_base(cwd, snap)
    texts = {}
    for n in found:                       # its other lines may be what the work needs: new dependencies
        if n.lower().endswith("package.json") and (old := _scripts(show_file(top, base, n))) is not None and _scripts(now := _now(top / n)) is not None:
            texts[n] = json.dumps({**json.loads(now), "scripts": old}, indent=2, ensure_ascii=False) + "\n"

    def run(name: str, **kwargs) -> tuple[bool | None, str, dict]:
        out = checks.run_there(check["cmd"], start, f"check.{len(checks.record['checks'])}.{name}", **kwargs, **({"beside": (along, None)} if along else {}))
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
        said = str(ran.get("tail") or "")
        return ran["passed"] and not (one_failed(said) and not one_failed(str(check.get("tail") or ""))), "", ran
    old, why, ran = run("old-script", put_back=(base, {n: True for n in found if n not in texts}), texts=texts)
    if old is None:
        return "unknown", why
    if old:
        if _AWAY.search(check["cmd"]):
            return "unknown", "the command reaches outside the copy, so it may have run the new one"
        return "passes", "it passes with them as they were too"
    if all(n.rpartition("/")[2].lower() in _SETTINGS for n in found) and _only_new(ran, top, start["relative_cwd"], base):
        return "passes", "with them as they were, no test fails but those the run added"
    now, why, _ = run("new-script")
    if not now:
        return "unknown", why or "in a copy of the folder it does not pass with the change either"
    return "fails", "it does not pass with them as they were"


def _only_new(ran: dict, top: Path, folder: str, base: str) -> bool:
    """Are all tests that fail with pytest's old settings ones that the run added? They may need what it added there, a fixture."""
    cases = ran.get("failed_cases")
    if not cases:
        return False
    for case in cases:
        file, _, name = case.partition("::")
        name = re.split(r"[\[ ]", name.rpartition("::")[2] or name)[0]
        at = next((x for x in (_joined(folder, file), _joined("", file)) if x and (top / x).is_file()), None)
        old = show_file(top, base, at) if at else None
        if not at or old is not None and re.search(rf"\b{re.escape(name)}\b", old):
            return False
    return True
