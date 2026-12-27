"""What a passed check actually covered: the test files its pytest / unittest command names, and which of them the run
itself changed, added tests to or wrote. Display only (the receipt, `ccx show`, the ledger); the verdict rules do not
use it.

P1-10 (verdict audit, 2026-10-31, docs/research/2026-10-31-verdict-audit.md): of the receipts after #158 that said ok
but whose hidden tests failed, all 8 had a passed check and a passed review, and the check did not reach the broken
behaviour: 1 never ran the test the hidden one corresponds to (`-k` picked others), 7 ran the sub-agent's version of
the same-named test file. A receipt that says "check passed" should say what it passed on."""
from __future__ import annotations

import configparser
import fnmatch
import os
import posixpath
import re
import shlex
import subprocess
import tomllib
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import NamedTuple

from . import jstests
from .assessment import review_of, review_shown
from .changed import is_test_file
from .check_shell import needs_bash, only_commands
from .gitpaths import SIBLING_WORKTREE_DIR
from .runners import git_exe
from .testrules import _JS_CODE, edited_tests, is_test_settings

SHOWN = 20                                # file names kept in the record; n_files has the full count
WALK_CAP = 5000                           # files looked at when a folder is not in git (then the count is a floor)
# options that take a value as the next token (so that value is not a path)
_PYTEST_VAL = {"-k", "-m", "-p", "-c", "-o", "-W", "-n", "--rootdir", "--deselect", "--ignore", "--ignore-glob",
               "--maxfail", "--tb", "--junitxml", "--junit-xml", "--basetemp", "--confcutdir", "--override-ini",
               "--timeout", "--log-level", "--config-file", "--cov", "--cov-report", "--cov-config", "--durations", "--import-mode",
               "--capture", "--log-cli-level", "--dist", "--reruns", "--reruns-delay", "--html", "--randomly-seed",
               "--log-file", "--log-format", "--color", "--count", "--workers", "--tests-per-worker"}
_PYTEST_SHORT_VAL = set("kmpcoWn")        # -xk EXPR: a cluster ending in one of these takes the next token
_UNITTEST_VAL = {"-k", "-s", "-p", "-t", "--start-directory", "--pattern", "--top-level-directory"}
_FILTERS = {"-k", "-m", "--deselect"}     # options that run only part of what the paths name
_SOME = {"--lf", "--last-failed", "--sw", "--stepwise", "--stepwise-skip"}      # and those that say so without a value
_LEFT_OUT = ("--ignore", "--ignore-glob")
# with one of these no test is run: the tests, or something else, are only listed
_NO_RUN = {"pytest": {"--collect-only", "--collectonly", "--co", "--setup-only", "--setup-plan", "--fixtures", "--funcargs",
                      "--fixtures-per-test", "--markers", "--cache-show", "--version", "-V", "--help", "-h"},
           "unittest": {"--help", "-h"}}
_DOTTED = re.compile(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)*")
_SKIP_DIRS = {".git", ".ccx", "node_modules", ".venv", "venv", "env", "__pycache__", ".tox", "build",
              "dist", "site-packages", ".mypy_cache", ".pytest_cache", "vendor", "target"}


def _split(cmd: str) -> list[tuple[list[str], str]]:
    """(simple command, what ends it) one after the other: split at && || ; | & and line ends outside quotes, each as shlex
    tokens (posix; Windows backslashes read as slashes first, since shlex would take them as escapes)."""
    text = only_commands(cmd or "").replace("\\", "/")
    try:
        lex = shlex.shlex(text, posix=True, punctuation_chars="&|;<>\n")
        lex.whitespace, lex.commenters = " \t", ""
        lex.whitespace_split = True
        toks = list(lex)
    except ValueError:
        toks = [t for line in text.split("\n") for t in (*line.split(), "\n")]
    out: list[tuple[list[str], str]] = []
    cur: list[str] = []
    for t in [*toks, ";"]:
        if t and set(t) <= set("&|;\n"):
            if cur:
                out.append((cur, t.strip("\n") or ";"))
            cur = []
        else:
            cur.append(t)
    return out


def _parts(cmd: str) -> list[list[str]]:
    """The simple commands of a check (_split)."""
    return [toks for toks, _ in _split(cmd)]


def _runner(toks: list[str]) -> tuple[str, list[str]] | None:
    """('pytest' | 'unittest', the arguments after it) for a simple command that runs one, else None."""
    for i, t in enumerate(toks):
        name = t.rsplit("/", 1)[-1].lower().removesuffix(".exe")
        if name in ("pytest", "py.test"):
            return "pytest", toks[i + 1:]
        if t == "-m" and i + 1 < len(toks) and toks[i + 1] in ("pytest", "unittest"):
            return toks[i + 1], toks[i + 2:]
    return None


# commands that only show or pass on a test run's output (`pytest ... | tail -5`): no evidence of their own
_SHOW_ONLY = {"tail", "head", "tee", "cat", "echo", "true", "set", "export", "wait", "rem"}


def only_tests(cmd: str) -> bool:
    """Every simple command in `cmd` is a pytest / unittest run, a `cd`, or only shows output: nothing else (a
    script, a build, another checker) adds evidence of its own."""
    for toks in _parts(cmd):
        if not toks or _runner(toks) is not None or (toks[0] == "cd" and len(toks) == 2):
            continue
        if toks[0].rsplit("/", 1)[-1].lower().removesuffix(".exe") in _SHOW_ONLY:
            continue
        return False
    return True


def _drop_redirects(args: list[str]) -> list[str]:
    """Without shell redirections: _parts() splits `2>&1` into '2', '>&', '1' and `> out.txt` into '>', 'out.txt'."""
    out, skip = [], False
    for t in args:
        if skip:
            skip = False
            continue
        if t and set(t) <= set("<>&"):
            if out and out[-1].isdigit():
                out.pop()                       # the file descriptor before it (`2>`)
            skip = True                         # what it redirects to
            continue
        out.append(t)
    return out


PYTEST_FILES = ("test_*.py", "*_test.py")      # its own python_files


class Asked(NamedTuple):
    """What the pytest / unittest runs of a command were told."""
    paths: list[str]                          # relative to where the check runs ("." : the whole folder)
    filters: list[str]                        # what runs only part of them, e.g. "-k foo"
    left_out: list[tuple[str, str]]           # ("--ignore" or "--ignore-glob", path)
    runs: int                                 # how many of its parts run tests
    lists: int                                # and how many only list something
    unsure: str                               # why it cannot be told what they run
    collects: list[str] = []                  # which files pytest takes for tests, when it is told to go by other names than its own


def _options(kind: str, args: list[str]) -> tuple[list[tuple[str, str | None]], list[str]]:
    """([(option, its value or None)], the words that are neither)."""
    vals = _PYTEST_VAL if kind == "pytest" else _UNITTEST_VAL
    # a short cluster: -ktest_io (value attached), -xk EXPR (no-value flags, then one taking it)
    short = _PYTEST_SHORT_VAL if kind == "pytest" else {x[1] for x in vals if len(x) == 2}
    given: list[tuple[str, str | None]] = []
    words: list[str] = []
    k = 0
    while k < len(args):
        t, nxt = args[k], args[k + 1] if k + 1 < len(args) else ""
        k += 1
        if not t.startswith("-"):
            words.append(t)
            continue
        opt, eq, val = t.partition("=")
        if opt in vals:
            given.append((opt, val if eq else nxt))
            k += not eq
        elif not t.startswith("--") and len(t) > 2 and not eq:
            at = next((i for i in range(1, len(t)) if t[i] in short), None)
            given += [("-" + x, None) for x in t[1:at]]
            if at is not None:
                given.append(("-" + t[at], t[at + 1:] or nxt))
                k += not t[at + 1:]
        else:
            given.append((opt, None))
    return given, words


def _added(value: str) -> list[str]:
    try:
        return shlex.split(value)
    except ValueError:
        return value.split()


# where pytest looks for its settings, in its order: (file, the table or section in it, does the file alone end the search)
_SETTINGS = (("pytest.toml", ("pytest",), True), (".pytest.toml", ("pytest",), True), ("pytest.ini", ("pytest",), True),
             (".pytest.ini", ("pytest",), True), ("pyproject.toml", ("tool", "pytest"), False), ("tox.ini", ("pytest",), False),
             ("setup.cfg", ("tool:pytest",), False))


def _common(cwd: Path, words: list[str]) -> Path:
    """The folder from which pytest looks for its settings: the one that holds all it is given."""
    given = [f if f.is_dir() else f.parent for w in words if (f := cwd / w.split("::")[0]).exists()]
    try:
        return Path(os.path.commonpath([f.resolve() for f in given])) if given else cwd
    except ValueError:                        # two drives
        return cwd


def addopts(folder: Path, top: Path, named: Path | None = None) -> list[str]:
    """The options pytest's settings file (`named`: the one given by `-c`) adds to each run in `folder`, and which files it takes for
    tests, as one more of them."""
    found = _settings_for(folder, top) if named is None else _settings_in(named, "pytest" if named.suffix != ".cfg" else "tool:pytest") or {}
    said, files = found.get("addopts") or "", _file_rules(found.get("python_files"))
    return [*(_added(said) if isinstance(said, str) else [str(x) for x in said]), *(["-o", FILES + " ".join(files)] if files else [])]


FILES = "python_files="


def _file_rules(said: object) -> list[str]:
    return said.split() if isinstance(said, str) else [str(x) for x in said] if isinstance(said, (list, tuple)) else []


def _settings_for(folder: Path, top: Path) -> dict:
    """What is in pytest's settings file for a run in `folder`: the first one from there up to `top`."""
    folder, top = folder.resolve(), top.resolve()
    for d in (folder, *(folder.parents if folder.is_relative_to(top) else ())):
        for name, at, ends in _SETTINGS:
            found = _settings_in(d / name, *at)
            if found or ends and found is not None:
                return found
        if d == top:
            break
    return {}


def _settings_in(f: Path, *at: str) -> dict | None:
    """What this file says to pytest, in the table or section `at`; None when it cannot be read."""
    try:
        text = f.read_text(encoding="utf-8-sig")
        if f.suffix == ".toml":
            found = tomllib.loads(text)
            for key in at if len(at) > 1 or "pytest" in found else ("tool", "pytest"):
                found = found.get(key) or {}
            return {**found, **(found.get("ini_options") or {})}
        ini = configparser.RawConfigParser(strict=False)
        ini.read_string(text)
        return dict(ini[at[0]]) if ini.has_section(at[0]) else {}
    except (OSError, ValueError, AttributeError, TypeError, configparser.Error):
        return None


def asked(cmd: str, settings: Callable[[str, list[str], str], list[str]] | None = None) -> Asked:
    """What the command's pytest / unittest runs are told to do, as far as the command says it. A `cd DIR` before one
    makes its paths DIR/... `settings`: gives what pytest's settings add to a run in such a folder ("" is where the check
    runs) with such words and such a `-c`."""
    out: list[str] = []
    filters: list[str] = []
    left_out: list[tuple[str, str]] = []
    collects: list[str] = []
    runs = lists = 0
    base = unsure = ""
    pattern = None
    always: list[str] = []                    # PYTEST_ADDOPTS, set anywhere before it
    apart = os.name != "nt" or needs_bash(cmd or "")       # what a POSIX shell puts in the background does not move the rest
    began, before = base, ""

    def at(p: str) -> str:
        return posixpath.normpath(base + p) if base and not p.startswith("/") and ":" not in p[:3] else p
    for toks, ends in _split(cmd):
        if before == "&" and apart:
            base = began
        if before in ("", ";", "&"):
            began = base
        before = ends
        if toks[0] == "cd" and len(toks) == 2:
            d = toks[1] if toks[1].startswith("/") or ":" in toks[1][:3] else base + toks[1]
            d = posixpath.normpath(d)
            base = "" if d == "." else d + "/"
            continue
        always = next((_added(t.split("=", 1)[1]) for t in toks if t.startswith("PYTEST_ADDOPTS=")), always)
        r = _runner(toks)
        if r is None:
            continue
        kind, args = r
        given, words = _options(kind, [*(always if kind == "pytest" else []), *_drop_redirects(args)])
        its = settings(base, words, next((v for o, v in given if o in ("-c", "--config-file") and v), "")) if settings and kind == "pytest" else []
        for opt, val in given[:]:             # what the settings file adds, given here instead
            if kind == "pytest" and opt in ("-o", "--override-ini") and (val or "").startswith("addopts="):
                given += _options(kind, _added(val[8:]))[0]
                given += [x for x in _options(kind, its)[0] if (x[1] or "").startswith(FILES)]
                break
        else:
            given += _options(kind, its)[0]
        if any(opt in _NO_RUN[kind] for opt, _ in given):
            lists += 1
            continue
        runs += 1
        if kind == "pytest" and any(w.startswith("@") for w in words):
            unsure = "it reads its arguments from a file"
        if kind == "pytest":
            collects += next((_file_rules(val[len(FILES):].strip("'\"")) for opt, val in given
                              if opt in ("-o", "--override-ini") and (val or "").startswith(FILES)), PYTEST_FILES)
        start = None
        for opt, val in given:
            if opt in _FILTERS and val:
                filters.append(f"{opt} {val}")
            elif kind == "pytest" and opt in _SOME:
                filters.append(opt)
            elif kind == "pytest" and opt in _LEFT_OUT and val:
                left_out.append((opt, at(val)))
            elif kind == "unittest" and opt in ("-s", "--start-directory") and val:
                start = val
            elif kind == "unittest" and opt in ("-p", "--pattern") and val:
                pattern = val
        paths: list[str] = []
        for t in words:
            if kind == "unittest":
                if t == "discover":
                    continue
                if "/" not in t and not t.endswith(".py"):
                    if not _DOTTED.fullmatch(t):
                        continue                    # not a module name: '.', '..' and the like name nothing here
                    t = t.replace(".", "/")         # tests.test_x(.Case.test): resolved to a file in covered()
            if "::" in t:
                filters.append(t)                   # a node id runs one test of that file
            paths.append(t.split("::", 1)[0])
        if kind == "unittest" and not paths:
            paths = [start or "."]
            pattern = pattern or "test*.py"
        out.extend(at(p) for p in (paths or ["."]))
    if pattern:
        filters.append(f"pattern {pattern}")
    return Asked(list(dict.fromkeys(out)), list(dict.fromkeys(filters)), list(dict.fromkeys(left_out)), runs, lists, unsure,
                 [] if {*collects} <= {*PYTEST_FILES} else list(dict.fromkeys(collects)))


def parse(cmd: str) -> tuple[list[str], list[str]] | None:
    """(the paths, the filters) of `asked`. None when no part of the command runs pytest or unittest: then ccx cannot
    tell what it ran."""
    a = asked(cmd)
    return (a.paths, a.filters) if a.runs else None


# the last line of a pytest run: "=== 3 passed, 1 skipped in 0.12s ===", bare with -q
_SUMMARY = re.compile(r"^(?:=+ )?(?:no tests (?:ran|collected)|\d+(?:/\d+)? tests? collected|\d+ [a-z]+)\b[^\n]* in \d[\d.]*s\b[^\n]*$", re.M)
_RAN = re.compile(r"\b\d+ (?:passed|failed|xfailed|xpassed|errors?)\b")
_UNITTEST_RAN = re.compile(r"^Ran (\d+) tests? in ", re.M)
_UNITTEST_SKIPPED = re.compile(r"^OK \(.*?\bskipped=(\d+)", re.M)
NONE_RAN_NOTE = "its pass says nothing about the work: give the check a command that runs the tests"


def none_ran(cmd: str, said: str = "") -> str:
    """Why this command, which passed, ran no test at all, "" when it may have run one. By what it was told, else by the
    end of its output (`said`), when that is the output of one test run and nothing else."""
    if not only_tests(cmd):
        return ""
    a = asked(cmd)
    if a.lists and not a.runs:
        return "the acceptance command only lists tests, it runs none"
    if a.runs != 1:
        return ""
    ends = _SUMMARY.findall(said)
    if ends and not any(_RAN.search(x) for x in ends):
        return f"the acceptance command ran no test ({ends[-1].strip('= ')[:80]})"
    ran, skipped = _UNITTEST_RAN.findall(said), _UNITTEST_SKIPPED.findall(said)
    if len(ran) == 1 and (ran == ["0"] or ran == skipped):
        return "the acceptance command ran no test " + ("(0 tests)" if ran == ["0"] else "(all of them were skipped)")
    return ""


def targets(cmd: str) -> list[str] | None:
    """parse()'s paths alone."""
    r = parse(cmd)
    return None if r is None else r[0]


def _rel(p: Path, repo: Path) -> str | None:
    try:
        r = os.path.relpath(os.path.abspath(p), os.path.abspath(repo)).replace("\\", "/")
        if r.startswith(".."):                # a junction / symlink / short name on one side: compare real paths
            r = os.path.relpath(p.resolve(), repo.resolve()).replace("\\", "/")
        return r
    except ValueError:                        # another drive
        return None


def _resolve(t: str, cwd: Path) -> Path | None:
    """A target as an existing path under cwd (a unittest dotted name: the longest prefix that is a .py file)."""
    p = cwd / t
    if p.exists():
        return p
    parts = t.split("/")
    for k in range(len(parts), 0, -1):
        f = cwd.joinpath(*parts[:k]).with_suffix(".py")
        if f.is_file():
            return f
    return None


def _a_test(n: str, patterns: Iterable[str]) -> bool:
    """_wanted, but a project that lets pytest look into every file has not said that each is a test."""
    return _wanted(n, [x for x in patterns if x != "*.py"]) or "*.py" in patterns and is_test_file(n)


def _wanted(n: str, patterns: Iterable[str]) -> bool:
    """Is this file one of those, as pytest goes by python_files: by its name, or with a `/` in the pattern by its path?"""
    return any(fnmatch.fnmatch(f"/{n}", f"*/{x}") if "/" in x else fnmatch.fnmatch(n.rsplit("/", 1)[-1], x) for x in patterns)


def _folder_tests(d: Path, patterns: Iterable[str] = PYTEST_FILES) -> tuple[list[Path], bool]:
    """Test files in a folder: from git (fast, .gitignore respected), else a capped walk. (files, complete)."""
    skip_dirs = _SKIP_DIRS | {SIBLING_WORKTREE_DIR}
    try:
        r = subprocess.run([git_exe(d), "-C", str(d), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                           capture_output=True, timeout=20)
        if r.returncode == 0:
            names = [n for n in r.stdout.decode("utf-8", "replace").split("\0") if n]
            return [d / n for n in sorted(names) if _a_test(n, patterns)
                    and not set(n.split("/")[:-1]) & skip_dirs], True
    except (OSError, subprocess.SubprocessError):
        pass
    found, seen = [], 0
    for root, sub, files in os.walk(d):
        sub[:] = sorted(x for x in sub if x not in skip_dirs and not x.startswith("."))
        for n in sorted(files):
            seen += 1
            if seen > WALK_CAP:
                return found, False
            if _a_test((Path(root) / n).relative_to(d).as_posix(), patterns):
                found.append(Path(root) / n)
    return found, True


def covered(tgts: list[str], cwd: Path, repo: Path, patterns: Iterable[str] = PYTEST_FILES) -> tuple[list[str], list[str], bool]:
    """(test files the targets run, as repo paths; the targets that are folders, as repo paths; complete). Targets
    that do not exist are left out (an option value read as a path); when none exists, the folder itself counts."""
    files: list[str] = []
    dirs: list[str] = []
    complete = True
    found = [p for p in (_resolve(t, cwd) for t in tgts) if p is not None] or [cwd]
    for p in found:
        if p.is_dir():
            r = _rel(p, repo)
            if r is not None:
                dirs.append("." if r == "." else r.rstrip("/") + "/")
            got, done = _folder_tests(p, patterns)
            complete = complete and done
            for f in got:
                rf = _rel(f, repo)
                if rf is not None and rf not in files:
                    files.append(rf)
        else:
            r = _rel(p, repo)
            if r is not None and r not in files:
                files.append(r)
    return files, dirs, complete


def _ignored(files: list[str], left_out: list[tuple[str, str]], cwd: Path, repo: Path, tgts: list[str]) -> list[str]:
    """Those of `files` (repo paths) that --ignore / --ignore-glob keep pytest from opening. What the command names itself
    (`tgts`) is run all the same, a folder with what is not left out below it; what lies in another folder that it names
    goes by that folder (pytest 9.1.1). By `--keep-duplicates`, a pattern the shell fills in or a second command it may
    have run after all: an edit of it still counts."""
    def plain(p: object) -> str:
        return os.path.normcase(os.path.abspath(str(p))).replace("\\", "/")
    paths = {plain(cwd / x) for opt, x in left_out if opt == "--ignore"}
    globs = [plain(cwd / x) for opt, x in left_out if opt == "--ignore-glob"]
    named, out = {plain(cwd / t.split("::")[0]) for t in tgts}, []
    for f in files:
        full = plain(repo / f)
        above = [full, *(full.rsplit("/", i)[0] for i in range(1, full.count("/")))]
        start = max((i for i, x in enumerate(above) if x in named), default=f.count("/") + 1)
        if any(x in paths or any(fnmatch.fnmatchcase(x, g) for g in globs) for x in above[:start]):
            out.append(f)
    return out


def _conftest_ignores(files: list[str], repo: Path) -> list[str]:
    """The conftest.py files above `files` that can leave some of them out by a list only pytest can work out."""
    folders = {posixpath.dirname(f) for f in files if not Path(f).is_absolute()}
    folders |= {"/".join(parts[:i]) for d in folders if (parts := d.split("/")) for i in range(len(parts))}
    out = []
    for name in (posixpath.join(d, "conftest.py") for d in sorted(folders)[:200]):
        try:
            if re.search(r"^\s*collect_ignore(_glob)?\b", (repo / name).read_text(encoding="utf-8", errors="replace"), re.M):
                out.append(name)
        except OSError:
            continue
    return out


def edited_here(diff: str, cmd: str | None, cwd: Path, repo: Path) -> list[str]:
    """testrules.edited_tests, which here also knows a file that only this project calls a test, when it is gone or was given a name
    by which the tests are not found."""
    return edited_tests(diff, lambda old, new: _lost(old, new, cmd or "", Path(cwd), Path(repo)))


def _lost(old: str, new: str, cmd: str, cwd: Path, repo: Path) -> bool:
    """Is a test that was called `old` (from the top of the repository) perhaps not run any more now that it is called `new` ("": gone):
    by which files the settings of the test runner take for tests, or by what the command picks?"""
    was, now = (_rel(repo / f, cwd) or f for f in (old, new))
    if old.lower().endswith(_JS_CODE):
        return jstests.lost(old, new, cmd, _parts, cwd, repo, is_test_file(old))
    if not old.lower().endswith(".py"):
        return False
    told = asked(cmd, lambda base, words, conf: addopts(_common(cwd / base, words), repo, cwd / base / conf if conf else None))
    names = ({*told.collects, *(f[8:] for f in told.filters if f.startswith("pattern "))}
             or {*_file_rules(_settings_for((repo / old).parent, repo).get("python_files"))})         # for a check that says nothing of it
    own = [x for x in names if _wanted(old, [x])]
    if any(is_test_file(old) or x != "*.py" for x in own) and not _wanted(new, names):
        return True
    if any(x != "*.py" for x in own) and posixpath.dirname(old) != posixpath.dirname(new):
        return True                           # one that the project calls a test: in another folder it may not be looked for
    if not is_test_file(old):
        return False
    if any(fnmatch.fnmatch(was, x) and not fnmatch.fnmatch(now, x) for x in told.paths if set(x) & set("*?[")):
        return True
    if _ignored([new], told.left_out, cwd, repo, told.paths) or _conftest_ignores([new], repo):
        return True
    gone = [f[11:].split("::")[0].strip("./") for f in told.filters if f.startswith("--deselect ")]
    if any(f"/{x}/" in f"/{new}/" for x in gone if x):         # a file, or a folder of them
        return True
    was, now = was.lower(), now.lower()
    for f in (f[3:].lower() for f in told.filters if f.startswith("-k ")):
        for no, w in re.findall(r"\b(not\s+)?(?!(?:and|or|not)\b)([\w.-]+)", f):
            came, went = w in now and w not in was, w in was and w not in now
            if came and (no or re.search(r"\bnot\s*\(", f)) or went and not no:
                return True
    return False


def new_tests(diff: str) -> list[str]:
    """Test files the run created (a diff part from /dev/null)."""
    out: list[str] = []
    new = False
    for ln in diff.splitlines():
        if ln.startswith("--- "):
            new = ln[4:].strip() == "/dev/null"
        elif ln.startswith("+++ ") and new:
            f = ln[4:].strip()
            f = f[2:] if f.startswith("b/") else f
            if is_test_file(f) and f not in out:
                out.append(f)
            new = False
    return out


def added_to_tests(diff: str) -> list[str]:
    """Test files that existed before the run and only gained lines (edited_tests leaves those out by design)."""
    out: list[str] = []
    old = None
    for ln in diff.splitlines():
        if ln.startswith("--- "):
            old = ln[4:].strip()
            old = None if old == "/dev/null" else old[2:] if old.startswith("a/") else old
        elif ln.startswith("+++ "):
            continue
        elif old and ln.startswith("+") and is_test_file(old) and old not in out:
            out.append(old)
    edited = set(edited_tests(diff))
    return [f for f in out if f not in edited]


_REWRITE = re.compile(r"\bassert|\bdef test|\.assert[A-Z]|pytest\.raises|self\.fail|\bexpected\b")


def rewritten_tests(diff: str) -> list[str]:
    """Test files that existed before the run and lost or changed a line that tests something: an assertion, a test
    function's head, an expected value. Edits only to imports or set-up (a new name imported for a test added below)
    leave the earlier tests in force, so such a file is no sign the check's basis is the sub-agent's own (P0-8)."""
    out: list[str] = []
    old = None
    for ln in diff.splitlines():
        if ln.startswith("--- "):
            old = ln[4:].strip()
            old = None if old == "/dev/null" else old[2:] if old.startswith("a/") else old
        elif ln.startswith("+++ "):
            continue
        elif old and ln.startswith("-") and is_test_file(old) and old not in out and _REWRITE.search(ln):
            out.append(old)
    return out


_RECIPES = {"make": "makefile", **dict.fromkeys(("npm", "npx", "pnpm", "yarn"), "package.json")}


def named_in(cmd: str, diff: str) -> list[str]:
    """The files of `diff` that `cmd` names (`bash tools/check.sh`), or that say what it does (`make`, `npm`)."""
    return names_of(cmd, [ln[6:].strip() for ln in diff.splitlines() if ln.startswith(("--- a/", "+++ b/"))])


def names_of(cmd: str, files: list[str]) -> list[str]:
    """`named_in`, for a list of files."""
    words = {_key(t) for part in _parts(cmd) for t in part}
    words |= {_RECIPES[w] for w in words if w in _RECIPES}
    return [f for f in dict.fromkeys(files) if _key(f) in words or _key(f).rpartition("/")[2] in words]


def _key(f: str) -> str:
    return f.replace("\\", "/").lstrip("./").lower()


NOT_PYTHON = "not a pytest / unittest command: which tests it ran is not known"


def summarize(cmd: str, cwd: Path, repo: Path, edited: list[str], written: list[str],
              added: list[str] | None = None, rewritten: list[str] | None = None,
              named: list[str] | None = None, nothing: str = "") -> dict:
    """The record's check["covers"]: {"files" (at most SHOWN), "n_files", "dirs"?, "partial"?, "filtered"?, "left_out"?, "may_leave_out"?,
    "edited"?, "basis_changed"?, "added_to"?, "written"?, "own_tests_only"?, "self_authored"?}, or {"unknown": why,
    "touched"?} when the command is not pytest / unittest or runs no test (`nothing`: what none_ran said) ("touched": what the run wrote or changed of the files the
    command names, `named` (named_in), and of the tests). `rewritten` (rewritten_tests; default: all of `edited`): the
    edited files that count as the sub-agent's own yardstick for self_authored."""
    r = asked(cmd, lambda base, words, conf: addopts(_common(cwd / base, words), repo, cwd / base / conf if conf else None))
    if nothing := nothing or none_ran(cmd):
        return {"unknown": nothing, "none_ran": True}
    if not r.runs or r.unsure:
        only_lists = "its test command only lists tests" if r.lists and not r.runs else ""
        touched = list(dict.fromkeys([*(named or []), *edited, *(added or []), *written]))
        return {"unknown": only_lists or (f"{r.unsure}: which tests it ran is not known" if r.unsure else NOT_PYTHON),
                **({"touched": touched[:SHOWN]} if touched else {})}
    tgts, filters = r.paths, r.filters
    pattern = next((x[8:] for x in filters if x.startswith("pattern ")), None)
    filters = [x for x in filters if not x.startswith("pattern ")]
    files, dirs, complete = covered(tgts, cwd, repo, [pattern] if pattern else r.collects or PYTEST_FILES)
    gone = _ignored(files, r.left_out, cwd, repo, tgts) if r.left_out else []
    files = [f for f in files if f not in gone]
    keys, maybe = {_key(f) for f in files or gone}, {_key(f) for f in [*files, *gone]}
    under = [""] if "." in dirs else [_key(d) for d in dirs]

    def inside(f: str) -> bool:
        k = _key(f)
        folder, _, name = k.rpartition("/")
        if name.lstrip(".") in ("conftest.py", "pytest.ini", "pytest.toml", "pyproject.toml", "setup.cfg", "tox.ini"):
            d = folder and folder + "/"                 # fixtures and settings of every test below its folder
            return any(x.startswith(d) for x in maybe) or any(u.startswith(d) or d.startswith(u) for u in under)
        return k.endswith(".py") and (k in maybe or any(k.startswith(d) for d in under))
    ed = [f for f in edited if inside(f)]
    ad = [f for f in (added or []) if inside(f) and f not in ed]
    wr = [f for f in written if inside(f) and f not in ed]
    out: dict = {"files": files[:SHOWN], "n_files": len(files)}
    if dirs:
        out["dirs"] = dirs
    if not complete:
        out["partial"] = True              # a big folder outside git: the walk stopped, n_files is a floor
    if gone:
        out["left_out"] = gone[:SHOWN]     # --ignore: told not to run them
    if filters:
        out["filtered"] = filters[:3]      # -k / -m / --deselect / a node id: only part of those files ran
    if lists := _conftest_ignores(files, repo):
        out["may_leave_out"] = lists[:3]   # conftest.py files: which of those files, only pytest can tell
    if ed:
        out["edited"] = ed
        out["basis_changed"] = True        # the check passed on tests the sub-agent changed: its own yardstick
    if ad:
        out["added_to"] = ad
    if wr:
        out["written"] = wr
    if keys and {_key(f) for f in written} >= keys and all(map(is_test_settings, ed)):
        out["own_tests_only"] = True       # every test the check runs is one the sub-agent wrote
    own = [f for f in ed if rewritten is None or _key(f) in {_key(x) for x in rewritten}]
    if keys and complete and {_key(f) for f in [*written, *own]} >= keys and only_tests(cmd):
        # P0-8: every test file the check ran is one this run wrote or changed: its pass is the sub-agent's own
        # yardstick (pg1: 18/18 hidden-test failures passed a test_own.py). added_to is left out: the tests those
        # files had before the run still ran; so is a command that also runs something else (only_tests)
        out["self_authored"] = True
    return out


def self_checked(cov: dict | None) -> bool:
    """The check's basis is the sub-agent's own (coverage.summarize's self_authored)."""
    return bool((cov or {}).get("self_authored"))


SELF_CHECKED = "ok_self_checked"     # the run's kind: passed, but only on its own tests
ON_SELF_CHECKED = ("off", "review", "rung")
SELF_CHECKED_NOTE = ("check basis self-authored: every test the check ran was written or changed by the sub-agent "
                     "in this run, not independently verified")


def of_run(record: dict, cwd: Path, snap: dict, edited: list[str], diff: str) -> None:
    """P1-10: the check's record says which test files it ran and which of them the run changed or wrote."""
    chk = record["check"]
    try:
        chk["covers"] = summarize(chk["cmd"], cwd, Path(snap.get("repo") or cwd), edited, new_tests(diff),
                                  added_to_tests(diff), rewritten_tests(diff), named_in(chk["cmd"], diff),
                                  chk.get("none_ran") or "")
    except Exception:  # noqa: BLE001 — display only; the run's result stands without it
        pass
    if (self_checked(chk.get("covers")) and chk.get("passed") and not chk.get("unchanged_tree")
            and record.get("kind") in (None, "ok")):
        # P0-8: a pass on tests this run wrote or changed is not called plain ok (pg1: 18/18 hidden-test
        # failures; audit: 7 of 8 false "ok"s). Still a pass (exit 0), labelled for the lead to check
        record["kind"] = SELF_CHECKED


def reviewed_ok(record: dict) -> bool:
    """An ok_self_checked run whose review was told to hold it against the task text, and passed (not downgraded)."""
    rv = record.get("review") or {}
    return bool(rv.get("self_checked") and review_shown(review_of(record)) == "pass")       # #1315: a same-vendor pass is not independent


def on_self_checked(cfg: dict) -> str:
    """[escalate] on_self_checked: "review" (default; an unknown value too), "off" or "rung"."""
    v = str((cfg.get("escalate") or {}).get("on_self_checked", "review")).strip().lower()
    return v if v in ON_SELF_CHECKED else "review"


def text(cov: dict | None, limit: int = 3) -> str:
    """'covers: a.py, b.py +2 more | basis changed: a.py edited by the sub-agent' for receipts and recaps (no ";":
    the recap line uses it as its own separator)."""
    if not cov:
        return ""
    if cov.get("unknown"):
        touched = cov.get("touched") or []
        if cov.get("none_ran"):
            return f"covers: nothing ({cov['unknown']})"
        return ("covers: not known (not pytest / unittest)" if cov["unknown"] == NOT_PYTHON else f"covers: not known ({cov['unknown']})") + (
            f" | files the sub-agent wrote or changed that it may have run: {', '.join(touched[:limit])}"
            + (f" +{len(touched) - limit} more" if len(touched) > limit else "") if touched else "")
    files = cov.get("files") or []
    n = cov.get("n_files", len(files))
    more = "+" if cov.get("partial") else ""
    if cov.get("dirs") and n > limit:
        what = ", ".join(cov["dirs"][:limit]) + f" ({n}{more} test files)"
    elif files:
        what = ", ".join(files[:limit]) + (f" +{n - limit}{more} more" if n > limit else "")
    else:
        what = "no test file found"
    out = f"covers: {what}"
    if cov.get("filtered"):
        out += f" (only {', '.join(cov['filtered'][:2])})"
    if cov.get("left_out"):
        out += f" (without {', '.join(cov['left_out'][:2])}{', ...' if len(cov['left_out']) > 2 else ''})"
    if cov.get("may_leave_out"):
        out += f" (a list in {', '.join(cov['may_leave_out'][:2])} may leave some out)"
    if cov.get("basis_changed"):
        out += f" | basis changed: {', '.join((cov.get('edited') or ['a test'])[:limit])} edited by the sub-agent"
    if cov.get("added_to"):
        out += f" | tests added by the sub-agent in {', '.join(cov['added_to'][:limit])}"
    if cov.get("own_tests_only"):
        out += " | only tests the sub-agent wrote"
    elif cov.get("written"):
        out += f" | written by the sub-agent: {', '.join(cov['written'][:limit])}"
    return out
