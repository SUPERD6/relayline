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

What the command runs (one step further too, when a recipe or shell script hands on): a script it names, the scripts in package.json for `npm test`, the Makefile for `make` and the like,
pytest's settings for pytest, and a check script that one of these names. Not: new files, test files (testrules.edited_tests
is about those), what such a script imports. A program is not a check script (`python app.py --selftest`): see _checks.
`since` in the record: the earlier run of this job that made the change, when this one only went on from it."""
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
from .check_baseline import at_home, below, pinned, show_file
from .coverage import _runner, parts_of
from .printed import file_name
from .runners import git_exe, real_objects
from .testsran import bare, one_failed, words_of
from .timeouts import touched_by
from .untracked import file_text, left_as_it_was, unquoted, untracked_changed
from .workspace import full_tree

SHOWN = 20
NOTE = "the check is part of this change: look at that file before you trust that it passed"
_SCRIPT = r"(?:py|sh|bash|ps1|bat|cmd|js|mjs|cjs|ts|mts|rb|pl|php|lua|r)"
_IS_SCRIPT = re.compile(rf"\.{_SCRIPT}$", re.I)
_NAMED = re.compile(rf"(?<![\w@.\-/\\])[\w@.\-/\\]+\.{_SCRIPT}\b", re.I)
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
_HERE = re.compile(r"(\$PWD|\$\{PWD\}|\$\(pwd\)|%CD%)/", re.I)
_CALLS = re.compile(r"\b(make|just|task|tox|nox|npm|pnpm|yarn|bun|pytest|py\.test)\b")       # a recipe that hands on to another
_UNREADABLE = (ValueError, AttributeError, TypeError, RecursionError)
_FAILS = (OSError, ValueError, KeyError, TypeError, RecursionError, subprocess.SubprocessError)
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


def _asked(cmd: str, top: Path, cwd: Path) -> tuple[dict[str, None], dict[str, list[list[str]]], list[str] | None]:
    """(the files the command names; those that say what it does, by its program, each with what every call asks of it; the settings files
    that pytest is told of, None when it is not run), from the top of the repository. They need not be there."""
    tops = sorted({top.as_posix(), top.resolve().as_posix()}, key=len, reverse=True)

    def seen(base: str, name: str) -> str | None:
        name = _HERE.sub("", name.split("::")[0], count=1) if _HERE.match(name) else name.split("::")[0]
        for one in tops:
            if name.lower().startswith(one.lower() + "/"):
                return _joined("", name[len(one) + 1:])
        if name.startswith("/") or name[1:2] == ":":
            return below(name, top)
        return None if name.startswith(("~", "$", "%")) else _joined(base, name)
    base = cwd.resolve().relative_to(top.resolve()).as_posix()
    named, recipes, pytest, outside = {}, {}, None, []
    for raw in ([at_home(t) for t in one] for one in _commands(cmd)):       # by word: that folder's name may have a space
        if raw[0].startswith("("):                                 # what is in brackets leaves the folder as it was
            outside.append(base)
        toks, started = [x for t in raw if (x := t.strip("()") if not _HERE.match(t) else t.rstrip(")"))], bare(raw)
        if not started:
            continue
        if started[0] in ("cd", "pushd"):
            base = seen(base, started[-1]) or base if len(started) > 1 else base
            continue
        run = _runner(toks)
        if run and run[0] == "pytest":
            pytest = [*(pytest or []), *(x for a, b in zip(run[1], [*run[1][1:], ""]) if a in ("-c", "--config-file") and (x := seen(base, b))),
                      *(x for a in run[1] if a.startswith("--config-file=") and (x := seen(base, a.partition("=")[2])))]
        for i, t in enumerate(toks):
            if t == "-m" and i + 1 < len(toks):                    # python -m tools.verify
                path = toks[i + 1].replace(".", "/")
                names = [path + ".py", path + "/__main__.py"]
            else:
                names = [t, *([t.split("=", 1)[1]] if "=" in t else []), *([t + end for end in (".bat", ".cmd", ".ps1")] if i == 0 and "." not in t else [])]
            named |= dict.fromkeys(filter(None, (seen(base, n) for n in names if n and not n.startswith("-"))))
        program = started[0].rsplit("/", 1)[-1].lower().removesuffix(".exe").removesuffix(".cmd")
        program = next((t for t in started[1:] if t in ("tox", "nox")), program) if program.startswith("python") else program
        at = next((seen(base, v) for i, t in enumerate(toks) for f in _FOLDER
                   if (v := toks[i + 1] if t == f and i + 1 < len(toks) else t.partition("=")[2] if t.startswith(f + "=") else "")), None) or base
        files = _RECIPES.get(program, ())
        if files == _MAKE and (own := next((b for a, b in zip(started, started[1:]) if a in ("-f", "--file")), None)):
            files = (own,)
        recipes |= {x: [*recipes.get(x, []), words_of(started[1:])] for n in files if (x := _joined(at, n))}
        if raw[-1].endswith(")") and outside and not _HERE.match(raw[-1]):
            base = outside.pop()
    return named, recipes, pytest


def _scripts(text: str | None) -> dict | None:
    """`scripts` of a package.json. None when it cannot be read."""
    try:
        got = json.loads((text or "").removeprefix("\ufeff")).get("scripts") or {}
        return got if isinstance(got, dict) else None
    except _UNREADABLE:
        return None


def _with_old_scripts(asked: list[list[str]], was: str | None, now: str | None) -> dict | None:
    """The `scripts` of a package.json as they were, with those that the command asks for and that were not there yet, which are as new as a
    new script: `npm run typecheck`, when the task is to add that. None when one of the two cannot be read."""
    old, new = _scripts(was), _scripts(now)
    if old is None or new is None:
        return None
    wanted = [next((w for w in call if w not in ("run", "run-script")), "") for call in asked]
    return {**old, **{w: new[w] for w in wanted if w in new and w not in old}}


def _new_targets(asked: list[list[str]], was: str | None, now: str | None) -> bool:
    """Did the Makefile have none of the targets that the command asks for? Not where one may come from elsewhere."""
    targets = [w for call in asked for w in call if "=" not in w and not w.isdigit()]
    if not targets or was is None or not all(asked) or re.search(r"^[ \t]*[-s]?include\b|^[^\t\n#=]*[%$][^\n=]*:(?!=)", was, re.M):
        return False

    def has(text: str | None, target: str) -> bool:
        return bool(re.search(rf"^(?:[^\t\n#:=]*[ ])?{re.escape(target)}(?:[ ][^\n:=]*)?:(?!=)", text or "", re.M))
    return not any(has(was, t) for t in targets) and all(has(now, t) for t in targets)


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
    except (*_UNREADABLE, configparser.Error):
        return text


def _named_inside(name: str, text: str) -> dict[str, None]:
    """The check scripts that a script, or the recipe of `make` or `npm`, runs, as far as its text says it."""
    if name.endswith("package.json"):
        text = "\n".join(map(str, (_scripts(text) or {}).values()))
    words = [w.replace("\\", "/") for w in _NAMED.findall(text[:200_000])]
    return dict.fromkeys(filter(None, (_joined(base, w) for w in words if _for_checks(w) for base in dict.fromkeys(("", posixpath.dirname(name))))))


def _handed_on(name: str, text: str, top: Path, cwd: Path) -> tuple[dict[str, list[list[str]]], list[str] | None]:
    """The recipe files that a recipe or a shell script hands on to (`test: ; npm test`), and the same of pytest as in _asked."""
    lines = map(str, (_scripts(text) or {}).values()) if name.endswith("package.json") else text[:200_000].splitlines()
    at = cwd if _SHELL.search(name) else (top / name).parent
    got, pytest = {}, None
    for line in [x for x in lines if len(x) < 2000 and _CALLS.search(x)][:100]:
        _, recipes, settings = _asked(line.strip().lstrip("-@ \t"), top, at)
        got |= dict.fromkeys(recipes, [])
        pytest = pytest if settings is None else [*(pytest or []), *settings]
    return got, pytest


def _checks(name: str) -> bool:
    """Is a script that the command names there to check? Yes by its name or folder, and for a shell script; any other unless it is named or
    kept like a program, which is then the work itself. That the task names it is said in the receipt, and no more: it may quote the check."""
    if _TEST.search(name) and not _SHELL.search(name):
        return False
    return _for_checks(name) or bool(_SHELL.search(name)) or not _PROGRAM.search(name)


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


def _runs(cmd: str, top: Path, cwd: Path) -> tuple[list[str], dict[str, list[list[str]]], list[str] | None]:
    """_asked, and one step further: what a recipe or a shell script names or hands on to."""
    named, recipes, pytest = _asked(cmd, top, cwd)
    inside: dict[str, None] = {}
    for n in [*named, *recipes]:
        f = top / n
        if (n in recipes or _SHELL.search(n)) and f.is_file():
            inside |= _named_inside(n, text := file_text(f))
            further, told = _handed_on(n, text, top, cwd)
            recipes = {**further, **recipes}
            pytest = pytest if told is None else [*(pytest or []), *told]
    return [*named, *recipes, *inside], recipes, pytest


def changed(cmd: str, cwd: Path, snap: dict | None) -> dict[str, bool]:
    """{file the command runs, that was there before the run and is not as it was: does `snap` have its old text}. {} when nothing says
    so. Raises OSError, ValueError or subprocess.SubprocessError when Git cannot tell."""
    if not cmd or not snap:
        return {}
    top = Path(snap["repo"])
    names, recipes, pytest = _runs(cmd, top, cwd)
    told = {n.casefold() for n in pytest or []}
    settings = [*(f"**/{n}" for n in _SETTINGS), *pytest] if pytest is not None else []
    base = diff_base(cwd, snap)
    if not names and not settings:
        return {}
    keys, by_recipe = {n.casefold() for n in names}, {n.casefold(): asked for n, asked in recipes.items()}
    pytest = pytest is not None
    found = {n: how != "A" for n, how in _differs(top, base, [*names, *settings]).items()}
    # Git did not track these: their old text is not known
    loose = {n for raw in snap.get("untracked") or [] if (n := unquoted(raw)).casefold() in keys or pytest and n.rpartition("/")[2].lower() in _SETTINGS}
    found = {n: old for n, old in found.items() if old or n in loose}                                  # the others are new
    if loose:
        found = {n: old for n, old in found.items() if old or n not in left_as_it_was(snap, loose)}
        found |= dict.fromkeys((n for n in untracked_changed(snap) if n in loose and n not in found), False)

    def counts(n: str) -> bool:
        last = n.rpartition("/")[2].lower()
        if n.casefold() in told:
            return True
        if pytest and last in _SETTINGS:
            return not found[n] or _section(n, show_file(top, base, n)) != _section(n, _now(top / n))
        if n.casefold() in by_recipe:
            if not found[n]:
                return True
            was, now = show_file(top, base, n), _now(top / n)
            if last == "package.json":
                return (kept := _with_old_scripts(by_recipe[n.casefold()], was, now)) is None or kept != _scripts(now)
            return not (last.endswith("makefile") and _new_targets(by_recipe[n.casefold()], was, now))
        # not one that only lies in a folder which the command names
        return n.casefold() in keys and (_checks(n) if _IS_SCRIPT.search(n) or "." not in last else _for_checks(last) and not _TEST.search(n))
    return {n: old for n, old in found.items() if not n.startswith(".ccx/") and counts(n)}


def _now(file: Path) -> str | None:
    return file_text(file) if file.is_file() else None


def left_by(cmd: str, cwd: Path, snap: dict | None) -> list[str]:
    """Of `changed` since an earlier run began: what that run changed, as far as its end was written down. Else all of it."""
    try:
        found = changed(cmd, cwd, snap)
    except _FAILS:
        return []
    names = touched_by(snap) if found else None
    return [_written(n) for n in found if names is None or n in names]


def from_the_yes(snap: dict | None, yes: dict | None) -> dict | None:
    """`snap`, which may begin before the run that a person said yes to (`yes`, its snapshot), as if it began where that one ended: what
    the yes was for is how the files should be, and what is put back. As it is when it began later, or when Git threw that tree away."""
    tree = ((yes or {}).get("after") or {}).get("tree")
    if not snap or not tree or snap.get("store") or snap.get("began_in") != yes.get("began_in"):
        return snap
    try:
        if subprocess.run([git_exe(Path(snap["repo"])), "cat-file", "-e", f"{tree}^{{tree}}"], cwd=snap["repo"], capture_output=True,
                          stdin=subprocess.DEVNULL, timeout=60, env=real_objects()).returncode:
            return snap
    except _FAILS:
        return snap
    was, marks = yes.get("untracked_marks") or {}, snap.get("untracked_marks") or {}         # the others: as they were when `snap` was taken
    return {**snap, "base": tree, "start_tree": tree, "untracked_marks": {**marks, **{n: m for n, m in (yes.get("end_marks") or {}).items() if m != was.get(n)}}}


def noted(cmd: str, cwd: Path, snap: dict | None, earlier: tuple[str, dict, list[str]] | None = None) -> dict:
    """What the record of a check holds before anybody knows what came of it, for a review that starts beside it."""
    try:
        files = [*map(_written, _since(cmd, cwd, snap, earlier)[1])]
    except _FAILS:
        return {}
    return {"script_changed": {"files": files[:SHOWN]}} if files else {}


def _written(name: str) -> str:
    """A file's name as a record and a brief can hold it: in one that is not UTF-8, `?` for what is not."""
    return name.encode("utf-8", "replace").decode("utf-8")


def _since(cmd: str, cwd: Path, snap: dict | None, earlier: tuple[str, dict, list[str]] | None) -> tuple[dict | None, dict[str, bool], str | None]:
    """(what to compare with, `changed` since then, the earlier run when it is that one's start). See `before`."""
    found = changed(cmd, cwd, snap)
    if earlier:
        whole = changed(cmd, cwd, earlier[1])
        if any(_written(n) in earlier[2] for n in whole):
            return earlier[1], {n: old for n, old in whole.items() if n in found or _written(n) in earlier[2]}, earlier[0]
    return snap, found, None


def before(checks, cmd: str, cwd: Path, snap: dict | None, task: str = "", *, second: Path | None = None,
           earlier: tuple[str, dict, list[str]] | None = None) -> Callable[[dict], None] | None:
    """To be called before the check runs: None when it is not about this, else what looks at the check once it passed. The folder is
    taken as it is now. `second`: the other folder of a job in two repositories, which lies beside the copy as it is. `earlier`: (the run
    before this one in the job that changed such files and that nobody said yes to, how the folder was before it, those files): where
    this run began is not where they were right."""
    try:
        snap, found, since = _since(cmd, cwd, snap, earlier)
        if not found:
            return None
    except _FAILS:
        return None                              # nothing says that such a file was changed
    try:
        tree, along = full_tree(cwd), second and full_tree(second)
    except (OSError, ValueError, subprocess.SubprocessError):
        tree, along = None, None
    return lambda check: _write(check, checks, cwd, snap, found, task, tree, second and (second, along), since)


def _write(check: dict, checks, cwd: Path, snap: dict, found: dict[str, bool], task: str, tree: str | None, second, since: str | None) -> None:
    began, left = time.monotonic(), []
    try:
        how, why = _again(check, checks, cwd, snap, found, tree, second, left)
    except _FAILS as e:
        how, why = "unknown", f"could not be looked at: {' '.join(str(e).split())[:160]}"
    why += "".join(f"; a copy could not be removed: {path}" for path in left)
    files = [*map(_written, found)][:SHOWN]
    task = task.replace(check.get("cmd") or "\0", " ")                # a task often quotes its check: that asks for no change to it
    asked = [f for f in files if in_task(f, task)]
    check["script_changed"] = {"files": files, "before": how, "why": why, **({"asked": asked} if asked else {}), **({"since": since} if since else {}),
                               "seconds": round(time.monotonic() - began, 1)}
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
    _, recipes, pytest = _runs(check["cmd"], top, cwd)
    asked = {n.casefold(): calls for n, calls in recipes.items()}
    texts = {}
    for n in found:                       # its other lines may be what the work needs: new dependencies
        if n.lower().endswith("package.json") and (old := _with_old_scripts(asked.get(n.casefold(), []), show_file(top, base, n), now := _now(top / n))) is not None:
            texts[n] = json.dumps({**json.loads(now.removeprefix("\ufeff")), "scripts": old}, indent=2, ensure_ascii=False) + "\n"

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
            return None, "there the command could not test anything", ran
        said = str(ran.get("tail") or "")
        return ran["passed"] and not (one_failed(said) and not one_failed(str(check.get("tail") or ""))), "", ran
    back = {n: True for n in found if n not in texts}
    old, why, ran = run("old-script", put_back=(base, back), texts=texts)
    fine = "it passes with them as they were too"
    if not old and ran and pytest is not None:               # new tests may need what the run added to the settings, a fixture: without them
        new, other, gone = _tests_since(top, base, snap, tree)
        empty = dict.fromkeys(new, "def test_nothing_here():\n    pass\n")           # not without any: pytest would stop what comes after it
        for name, files in [*([("no-new-tests", {})] if new and not gone else []), *([("old-tests", dict.fromkeys(other, True))] if other else [])]:
            got, *_ = run(f"old-script.{name}", put_back=(base, {**back, **files}), texts={**texts, **empty})
            if got:
                old, fine = True, "with them as they were, no test fails but those the run added or changed"
                break
            old = old if got is None else False
    if old is None:
        return "unknown", why
    if old:
        if _AWAY.search(check["cmd"]):
            return "unknown", "the command reaches outside the copy, so it may have run the new one"
        return "passes", fine
    now, why, _ = run("new-script")
    if not now:
        return "unknown", why or "in a copy of the folder it does not pass with the change either"
    return "fails", "it does not pass with them as they were"


_TESTS = re.compile(r"^[ \t]*(?:async[ \t]+)?(?:def[ \t]+(test\w*)|class[ \t]+(Test\w*))", re.M)


def _tests_since(top: Path, base: str, snap: dict, tree: str) -> tuple[list[str], list[str], bool]:
    """(the test files that the run added, those that it changed or deleted, did a test go from where it was): a test that only moved or has
    another name is no new one."""
    got = subprocess.run([git_exe(top), "diff", "--name-status", "--no-renames", "--no-ext-diff", "-z", base, tree, "--", ":(top,icase)*.py"], cwd=top,
                         capture_output=True, text=True, encoding="utf-8", errors="surrogateescape", stdin=subprocess.DEVNULL, timeout=60, env=real_objects())
    if got.returncode:
        raise OSError("Git could not say what changed")
    parts = got.stdout.split("\0")
    how = {n: x for n, x in zip(parts[1::2], parts[::2]) if _TEST.search(n)}
    loose = {unquoted(raw) for raw in snap.get("untracked") or []}               # they were there, and may fail on purpose
    new, old = [n for n, x in how.items() if x == "A" and n not in loose], [n for n, x in how.items() if x != "A"]
    gone = any(set(_TESTS.findall(show_file(top, base, n) or "")) - set(_TESTS.findall(_now(top / n) or "")) for n in old)
    return new, old, gone or any(_TEST.search(n) and not (top / n).is_file() for n in loose)
