"""The tests of a project as the chat page runs them: ccx looks for the command, the person clicks it once, and every later
job from that page is checked with it.

Nothing runs before that click. It holds for the command and for what the project's own files make of it (`means`): when those
say something else, it waits for another click, also when the AI at work rewrote them a moment ago. The tests themselves are the
work's own and may change. Kept in the hub (a file for each project in ccx/project-tests), never in the project, so nothing in
a repository can switch its own command on. No model is asked."""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import subprocess
import time
import tomllib
from collections import deque
from pathlib import Path

from . import ownwrites
from .check_shell import refuse_unless_every_line_runs
from .config import Paths
from .coverage import parts_of
from .jsonfile import atomic_json
from .lang import Keyed
from .printed import in_a_window
from .runners import git_exe, which
from .testrules import is_test_file
from .testsran import named
from .transcript import COMMAND_SECRETS, redact

NAME = "project-tests"               # what the plan and the job call this check, and the folder of what was clicked
NEED, OFF = "tests-", "off"          # the question about it, with the project's id behind; the answer that stops it
PLACE = "(where it is in its repository)"
SHOWN, LONG = 3, 400                 # commands to pick from; characters of one
SAYS = ("AGENTS.md", "CLAUDE.md", "CONTRIBUTING.md", "README.md")          # where a project says how it is tested, the best first
READ = 400_000                       # characters read of one of those
LOOKED, EVERY = 4000, 100_000        # names looked at for a test file, and for scripts
SKIP = {"node_modules", "venv", "env", "__pycache__", "site-packages", "dist", "build", "target", "vendor", "coverage"}
LOCKS = (("pnpm-lock.yaml", "pnpm test"), ("yarn.lock", "yarn test"), ("bun.lock", "bun run test"), ("bun.lockb", "bun run test"))
PACKAGES = {"npm", "pnpm", "yarn", "bun"}
STARTERS = PACKAGES | {"npm-run-all", "npm-run-all2", "run-s", "run-p", "concurrently"}          # what starts scripts of package.json
OWN = {"ci", "install", "i", "add", "remove", "update", "up", "upgrade", "pack", "publish", "link", "rebuild", "exec", "x", "dlx", "create", "init", "audit"}
# these get what the project depends on, and start of the project's own what HOOKS and its build files say (`_install`); "": `yarn`
INSTALLS = {"ci", "install", "i", "clean-install", "install-clean", "sync", ""}
PY_INSTALLS = {"pip", "pip3", "uv", "poetry", "pdm", "pipenv", "rye", "pixi", "hatch"}
ON_WINDOWS = (".cmd", ".bat", ".exe", ".com", ".ps1")          # it takes such a one from the folder it is in first
PARTS = {"package.json", "pyproject.toml", "setup.py", "setup.cfg", "binding.gyp"}          # a folder with one of these can be installed
SETTINGS = (".npmrc", ".yarnrc", ".yarnrc.yml", "bunfig.toml", "pnpm-workspace.yaml", ".pnpmfile.cjs", "pnpmfile.js", "binding.gyp",
            "setup.py", "setup.cfg", "hatch_build.py", "hatch.toml", "uv.toml", "pip.conf", "pip.ini")          # an install takes orders from these too
MORE_HOOKS = {"dependencies", "predependencies", "postdependencies", "pnpm:devPreinstall"}          # beside HOOKS
HOOKS_KNOWN = {"husky", "patch-package", "simple-git-hooks", "is-ci"}          # started by such a script, these start none of the project's
NO_BUILD = {"ruff", "pytest", "mypy", "pyright", "black", "isort", "coverage", "pylint", "bandit", "codespell", "tox", "nox"}          # [tool.x] of a pyproject.toml
NO_BUILD_IN = {"poetry": {"scripts", "plugins", "version", "dependencies", "group", "extras"}, "hatch": {"envs", "publish"}}          # and [tool.x.y]
HOOKS = {"preinstall", "install", "postinstall", "prepublish", "preprepare", "prepare", "postprepare"}          # what an install starts by itself
NPM = {"run", "run-script", "test", "t", "tst", "start", "stop", "restart"}          # and of npm, the only words that start a script
FOLDER = {"--prefix", "-C", "--cwd", "--dir", "--directory"}               # of a package manager or make: where its file is
MANY = {"-w", "--workspace", "--workspaces", "-ws", "--filter", "-F", "-r", "--recursive", "workspace", "workspaces", "turbo", "nx", "lerna", "wireit"}          # scripts of the parts of a project
# what these do is written in one file of the folder
WRITTEN = {**dict.fromkeys(("make", "gmake"), ("GNUmakefile", "makefile", "Makefile")), "just": ("justfile", "Justfile", ".justfile"),
           "task": ("Taskfile.yml", "Taskfile.yaml", "taskfile.yml", "taskfile.yaml"), "rake": ("Rakefile", "rakefile"),
           "tox": ("tox.ini", "tox.toml"), "nox": ("noxfile.py",), "mix": ("mix.exs",), "turbo": ("turbo.json",), "nx": ("nx.json",), "lerna": ("lerna.json",),
           **dict.fromkeys(("docker", "docker-compose", "podman"), ("compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml")), "pre-commit": (".pre-commit-config.yaml",)}
TARGETS = {"make", "gmake", "just"}
DOCKER = re.compile(r"(?:docker-)?compose[\w.-]*\.ya?ml|(?:[\w-]+\.)?(?:docker|container)file(?:[.-][\w.-]+)?", re.I)          # it may name another one with -f, and takes an `override` by itself
OVERRIDE = re.compile(r"(?:.*/)?(?:docker-)?compose\.override\.ya?ml")
# and of these, the lines that somebody gave a name: (file, the way to them)
NAMED = {"composer": (("composer.json", "scripts"),), "tox": (("pyproject.toml", "tool.tox"),), "deno": (("deno.json", "tasks"), ("deno.jsonc", "tasks")), "pdm": (("pyproject.toml", "tool.pdm.scripts"),),
         "pixi": (("pixi.toml", "tasks"), ("pyproject.toml", "tool.pixi.tasks")), "rye": (("pyproject.toml", "tool.rye.scripts"),), "pipenv": (("Pipfile", "scripts"),),
         "hatch": (("hatch.toml", "envs"), ("pyproject.toml", "tool.hatch.envs")), "poe": (("pyproject.toml", "tool.poe.tasks"), ("poe_tasks.toml", "tasks")), "task": (("pyproject.toml", "tool.taskipy.tasks"),)}
# These run the tests by their own rules and start no script of the project that they are not told of in their settings; a set: only
# with one of these words. Whatever is not one of them, and not followed to its end, is taken to run any script there is (`_Behind.open`)
SURE: dict[str, set[str] | None] = {**dict.fromkeys(("pytest", "py.test", "unittest", "jest", "vitest", "mocha", "ava", "playwright", "cypress", "mvn", "gradle", "sbt", "rspec", "phpunit",
    "ctest", "tsc", "eslint", "prettier", "biome", "ruff", "mypy", "pyright", "black", "flake8", "echo", "true", "set", "export", "exit", "fi", "done", "rm", "mkdir", "rimraf")),
    "cargo": {"test", "nextest", "build", "check", "clippy", "fmt"}, "go": {"test", "vet", "build"}, "dotnet": {"test", "build", "restore"}, "swift": {"test", "build"},
    "flutter": {"test", "analyze"}, "dart": {"test", "analyze"}, "bun": {"test"}, "node": {"--test"}}
BEFORE = {"npx", "exec", "time", "cross-env", "command", "then", "do", "else", "if", "while", "!"}          # and `uv run`, `poetry run`
SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "source", ".", "cmd", "pwsh", "powershell", "call"}
PYTHON, NODES = re.compile(r"py(?:thon)?[\d.]*"), {"node", "tsx", "ts-node", "bun", "deno"}
SCRIPT = {".sh", ".bash", ".zsh", ".bat", ".cmd", ".ps1", ".mk"}
CODE = SCRIPT | {".py", ".js", ".mjs", ".cjs", ".ts", ".mts", ".cts", ".rb", ".pl", ".php", ".r", ".jl", ".jsx", ".tsx"}
INSTALLED = {".git", ".ccx", ".venv", "node_modules", "site-packages"}             # not the project's own words
A_TEST = re.compile(r"(?:test_.*|.*_test|.*[.-](?:test|spec))\.(?:py|[mc]?[jt]sx?|rb)", re.I)          # by its own name: it is the work's to change
UNKNOWN = re.compile(r"[$`]|%\w+%|%~|\{\{")                               # what is only known when it runs
ITSELF = re.compile(r"""\$\(dirname (?:-- )?"?\$\{?(?:0|BASH_SOURCE(?:\[0\])?)\}?"?\)|%~dp0""")          # the folder of the script that says it
UNSURE = re.compile(r"\$[({](?:shell|eval)|!=|`|^[ \t]*(?:-?include|sinclude|load|import|mod|ifn?def|ifn?eq)\b|^\.(?:DEFAULT_GOAL|RECIPEPREFIX)|working-directory|^[^\t#=]*%[^=]*:", re.M)          # in a Makefile or a justfile
IFS = re.compile(r"[ \t]*(?:ifn?def|ifn?eq|else|endif)\b")
MOST, DEEP = 6000, 30                                                      # characters shown of what stands behind a command; how far it is followed
# a command that a text of the project names is only taken from one of these: a script of its own that is called like a test may
# as well be the one that asks a paid service (`python tools/test_live.py`). `python` only with `-m`
TOOLS = {"pytest", "py.test", "tox", "nox", "npm", "pnpm", "yarn", "bun", "npx", "node", "deno", "make", "gmake", "just", "task", "rake", "cargo", "go",
         "dotnet", "mvn", "mvnw", "gradle", "gradlew", "sbt", "bundle", "rspec", "phpunit", "composer", "swift", "flutter", "dart", "mix", "ctest",
         "uv", "poetry", "pdm", "pipenv", "hatch", "pixi", "rye"}
NEEDS = {"cargo": "Cargo.toml", "go": "go.mod"}
PLAIN = re.compile(r"""[\w./\\:=@+,*\-"' ]+""")                            # no other shell signs, no placeholder, no hidden character
NEVER = re.compile(r"(?i)\b(?:don['’]?t|do not|never|avoid|instead of|rather than)\b|不要|不许|不准|不能|禁止|别|勿")
FIRST = {"-k", "-m", "--lf", "--last-failed", "--co", "--collect-only", "--watch", "-t", "--list", "--listTests"}          # only some of the tests, or none
PART = {"-p", "--package", "-w", "--workspace", "--filter", "-F"}          # the same for every tool but pytest, whose -p is a plug-in


# ---- what the person clicked

def folder(p: Paths) -> Path:
    return p.state / NAME


def store(p: Paths, root: Path, of: str = "") -> Path:
    """A file of its own for each project: two clicks at once do not lose one, and one that is broken stops no other.
    of: "" for the tests, or another command that the person said yes to for the project (prepare.py)."""
    return folder(p) / f"{hashlib.sha256(_key(root).encode()).hexdigest()[:32]}{of}.json"


def _key(root: Path) -> str:
    return os.path.normcase(str(root.resolve()))


def agree(p: Paths, root: Path, cmd: str, means: dict[str, str], of: str = "", **more) -> None:
    folder(p).mkdir(parents=True, exist_ok=True)
    atomic_json(store(p, root, of), {"root": _key(root), "cmd": cmd, "means": means, "at": round(time.time()), **more})


def forget(p: Paths, root: Path, of: str = "") -> None:
    ownwrites.about(f := store(p, root, of), None)
    f.unlink(missing_ok=True)


def clicked(p: Paths, root: Path, of: str = "") -> dict | None:
    """{"cmd", "means"} as the person clicked it, None when nothing was. A file that cannot be read is an error (Keyed), not that."""
    f = store(p, root, of)
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError) as e:
        raise Keyed(f"{f} cannot be read ({type(e).__name__}): put it right or delete it", "tests_unreadable", file=str(f)) from e
    if not isinstance(d, dict) or not isinstance(d.get("cmd"), str) or not isinstance(d.get("means"), dict):
        raise Keyed(f"{f} is not as ccx writes it: delete it and click again", "tests_unreadable", file=str(f))
    return d


def agreed(p: Paths, root: Path) -> dict | None:
    """`clicked`, None also when the project makes something else of that command by now."""
    was = clicked(p, root)
    return was if was and not moved(was["means"], means(was["cmd"], root).held) else None


def typed(text: str) -> str:
    """A command in the person's own words, as it is kept; Keyed when it cannot be one."""
    cmd = text.strip()
    if not cmd or "\n" in cmd or len(cmd) > LONG or not cmd.isprintable():
        raise Keyed("give one command, on one line", "tests_one_line")
    refuse_unless_every_line_runs(cmd)
    return cmd


def moved(was: dict[str, str], now: dict[str, str]) -> list[str]:
    """What is not as it was clicked, by name. "=x" stands in the way of the command itself: it has to be there, and the same.
    "~x" is only watched: gone or new it changes nothing by itself, for what starts it would be another one then. Unless it is
    one that `was["*"]` starts wherever there is one."""
    words = [w.rsplit("/", 1)[-1] for w in was.get("*", "").split("\n") if w]          # of a command for every part of the project, or every file like it
    had, has = ({k[1:]: v for k, v in x.items() if k != "*"} for x in (was, now))
    out = [n for k, v in was.items() if k != "*" and ((n := k[1:]) not in has and k[0] == "=" or has.get(n, v) != v)]
    out += [n for n in has if n not in had and ("=" + n in now or (m := re.fullmatch(r"(.* )(?:pre|post)(.+)", n)) and m[1] + m[2] in had          # npm runs them by itself
                                                or OVERRIDE.fullmatch(n) and any(DOCKER.fullmatch(h.rpartition("/")[2]) and h.rpartition("/")[0] == n.rpartition("/")[0] for h in had)          # and compose this
                                                or "package.json " in n and n.rsplit(" ", 1)[-1] in HOOKS
                                                or any(fnmatch.fnmatchcase(re.split(r"[ /]", n)[-1], w) for w in words))]
    return list(dict.fromkeys(out))


def refused(record: dict, cmd: str, cwd: Path, place: bool = True, then: str = "when they are right, it is agreed to again at the chat page") -> dict | None:
    """The result of a check that is not run: it is another command than the one that was clicked for this job, or it does
    something else in this folder. None: it is run. Asked right before a check of a run runs (check_baseline.Checks, accept).
    `not_agreed` says which: other | place | moved."""
    held = record.get("job_limits")
    if not isinstance(held, dict) or not held.get("check_means"):
        return None
    if cmd != held.get("check_cmd"):
        no, why = "other", f"not run: the person agreed to `{held.get('check_cmd')}` at the chat page, and this is another command"
    elif not (names := moved(held["check_means"], means(cmd, cwd).held)) or names == [PLACE] and not place:
        return None
    elif PLACE in names:
        no, why = "place", f"not run: the project is a part of a repository, and {cwd} is a copy of all of it: `{cmd}` would do something else there"
    else:
        no, why = "moved", (f"not run: what stands behind `{cmd}` is not the same in {cwd} as where the person agreed to it: "
                            f"{', '.join(names[:SHOWN])}{f' (+{len(names) - SHOWN})' if len(names) > SHOWN else ''}. Look at that; {then}")
    return {"cmd": cmd, "exit": None, "passed": False, "seconds": 0.0, "tail": why, "status": "check_broken", "broken": why, "not_agreed": no}


# ---- what a command does here

def _written(tool: str, at: Path) -> list[Path]:
    """The files in this folder that say what `tool` does, each by its name there: Windows finds a `Makefile` as `makefile` too."""
    found = [x for x in WRITTEN.get(tool, ()) if os.path.isfile(at / x)]
    try:
        there = os.listdir(at) if found else []
    except OSError:
        there = []
    return [at / x for x in dict.fromkeys(x if x in there else next((n for n in there if n.casefold() == x.casefold()), x) for x in found)]


def _text(f: Path) -> str:
    try:
        with f.open(encoding="utf-8", errors="replace") as h:             # line ends as \n: a copy may have others
            return h.read(READ)
    except OSError:
        return ""


def _scripts(folder: Path) -> dict[str, str]:
    said = _json(folder / "package.json").get("scripts")
    return {str(k): v for k, v in said.items() if isinstance(v, str)} if isinstance(said, dict) else {}


def _installed(folder: Path | str) -> bool:
    """Not the project's own, by its name or because it is a Python environment or another working copy (git worktree) in the project."""
    link = Path(folder, ".git")
    return os.path.basename(folder).casefold() in INSTALLED or os.path.isfile(os.path.join(folder, "pyvenv.cfg")) or os.path.isfile(link) and re.search(r"/worktrees/[^/]+\s*$", _text(link).replace("\\", "/")) is not None


def _walk(root: Path, every: bool = False):
    """(folder, file names) under the project, the nearest first, up to LOOKED names. every: up to EVERY, in all but what was installed."""
    left, todo = EVERY if every else LOOKED, deque([root])
    while todo and left > 0:
        folder = todo.popleft()
        try:
            found = sorted(os.scandir(folder), key=lambda e: e.name)
        except OSError:
            continue
        left -= len(found)
        yield folder, [e.name for e in found if e.is_file(follow_symlinks=False) or every and e.is_symlink() and os.path.isfile(e.path)]
        todo += [Path(e.path) for e in found if e.is_dir(follow_symlinks=False)
                 and not (_installed(e.path) if every else e.name.startswith(".") or e.name.casefold() in SKIP)]


def _used(scripts: dict[str, str], words: list[str]) -> dict[str, str]:
    """The scripts that these words start, and those that they start in turn. A word that only looks like one is taken in too."""
    out: dict[str, str] = {}
    todo = list(words)
    while todo:
        w = (todo.pop().split() or [""])[0].removeprefix("npm:")          # `run-s "test:unit -- --ci"`
        w = {"t": "test", "tst": "test"}.get(w, w)
        for name in [n for n in scripts if n not in out and (n == w or "*" in w and fnmatch.fnmatchcase(n, w))]:
            out[name] = scripts[name]
            todo += ["pre" + name, "post" + name, *(t for part in parts_of(scripts[name]) for t in part)]
    return out


def means(cmd: str, root: Path, every: dict[str, str] | None = None, installs: bool = False) -> _Behind:
    """every: filled with what `watch` finds, for the next command of the same project. installs: a command that installs is
    followed to what it starts of the project's own; else it counts as one that may start anything."""
    b = _Behind(root.resolve())
    b.installs = installs
    b.follow(cmd, b.root)
    if b.open:
        b.watch({} if every is None else every)
    top = next((d for d in (b.root, *b.root.parents) if (d / ".git").exists()), b.root)
    b.held["=" + PLACE] = b.root.relative_to(top).as_posix()          # a copy is of the whole repository: there, a part of it is another folder
    return b


def _sum(data: bytes | str) -> str:
    return hashlib.sha256((data.encode("utf-8", "replace") if isinstance(data, str) else data).replace(b"\r\n", b"\n")).hexdigest()[:16]


class _Behind:
    """What the project's files make of a command. It is followed through scripts of package.json and their like, targets of a
    Makefile and script files, for what is `shown`. Unless all of that ends in what is known (SURE), it is `open`: then every
    script that the project has now is watched as well.

    held: {"=name" or "~name": digest}, see `moved`; files: those that count as a whole."""

    def __init__(self, root: Path):
        self.root, self.held, self.lines, self.files, self.seen, self.every, self.names, self.open, self.installs, self.hook = root, {}, [], [], set(), set(), set(), False, False, False

    @property
    def shown(self) -> str:
        said = "\n".join(in_a_window(x.replace("\t", "    ")) for x in "\n".join(self.lines).split("\n"))
        return said if len(said) <= MOST else said[:MOST] + f" … (+{len(said) - MOST})"

    def _name(self, f: Path) -> str:
        try:
            return Path(os.path.relpath(f, self.root)).as_posix()
        except ValueError:                                 # Windows: on another drive
            return str(f)

    def _own(self, f: Path) -> bool:
        return not any(_installed(x) for x in f.parents if x != self.root and x not in self.root.parents)

    def _whole(self, f: Path) -> bool:
        """The file counts as it is, whatever its line ends. False: it is not there, or was here before."""
        if f in self.seen or not os.path.isfile(f):
            return False
        self.seen.add(f)
        try:
            self.held["=" + self._name(f)] = _sum(f.read_bytes())
        except OSError as e:
            self.held["=" + self._name(f)] = type(e).__name__
        self.files.append(in_a_window(self._name(f)))
        return True

    def _line(self, f: Path, name: str, said: str, deep: int) -> None:
        """One script of a file that has several, and what it starts."""
        key = f"{self._name(f)} {name}"
        if (key, self.hook) not in self.seen:
            self.seen.add((key, self.hook))
            if "=" + key not in self.held:
                self.lines.append(f"{name}: {said}" if f.parent == self.root else f"{self._name(f.parent)}/ {name}: {said}")
            self.held["=" + key] = _sum(said)
            self.follow(said, f.parent, deep)

    def follow(self, text: str, here: Path, deep: int = 0, script: Path | None = None) -> None:
        if (text, here, self.hook) in self.seen:
            return
        self.seen.add((text, here, self.hook))
        if deep > DEEP:
            self.open = True
            return
        back: list[Path] = []
        for toks in parts_of(ITSELF.sub(lambda m: (script.parent if script else here).as_posix() + "/" * m[0].startswith("%"), text)):
            opened = toks[0].startswith("(")
            closed = toks[-1].endswith(")") and "(" not in toks[-1].lstrip("(")
            toks = [t for t in [toks[0].lstrip("@({"), *toks[1:-1], *([toks[-1].rstrip(")}") if closed else toks[-1]] if toks[1:] else [])] if t]
            if len(toks) == 1 and closed:
                toks = [x for x in [toks[0].rstrip(")}")] if x]
            if opened:
                back.append(here)
            if toks and toks[0] in ("cd", "pushd", "chdir") and len(toks) > 1:
                at = Path(os.path.normpath(here / toks[-1]))
                if toks[0] == "pushd":
                    back.append(here)
                if UNKNOWN.search(toks[-1]) or toks[-1] == "-" or not os.path.isdir(at):
                    self.open = True
                else:
                    here = at
            elif toks and toks[0] == "popd":
                here = back.pop() if back else here
            elif toks and not toks[0].startswith("#"):
                self._one([t.replace("$(MAKE)", "make").replace("${MAKE}", "make") for t in toks], here, deep + 1, script)
            if closed and back:
                here = back.pop()

    def _one(self, toks: list[str], here: Path, deep: int, script: Path | None) -> None:
        """One simple command."""
        i = 0
        while i < len(toks) - 1 and (re.match(r"\w+=", toks[i]) or _bare(toks[i]) in BEFORE or toks[i] in ("uv", "poetry") and toks[i + 1] == "run" or i and toks[i] == "run" and toks[i - 1] in ("uv", "poetry")):
            i += 1
        ran, behind, unknown = _bare(toks[i]), toks[i + 1:], any(UNKNOWN.search(t) for t in toks)
        if not unknown and not any(re.match(r"NODE_OPTIONS=.*(?:require|import|loader|-r\b)", t) for t in toks[:i]) and not (os.path.isfile(here / toks[i]) and self._own(here / toks[i])) and self._sure(ran, behind, here):
            return
        if ran in TARGETS:                                 # `-Cweb` is `-C web`
            behind = [y for t in behind for y in ([t[:2], t[2:]] if re.match(r"-[Cf].", t) else [t])]
        words = {t.partition("=")[0] for t in toks}
        at = Path(os.path.normpath(here / next((b for a, b in zip(behind, behind[1:]) if a in FOLDER), next((t.partition("=")[2] for t in behind if t.partition("=")[0] in FOLDER and "=" in t), "."))))
        if self.hook and not unknown and (ran in HOOKS_KNOWN or ran == "lefthook" and behind == ["install"]) and not any(
                os.path.isfile(here / x) for x in (toks[i], *(ran + y for y in ON_WINDOWS))):
            return
        if self.installs and not unknown and self._install(toks, i, here, deep):
            return
        done = False                                       # followed to its end
        if words & MANY or any("*" in t for t in toks):    # every part of the project that has one, every file that is like it
            self.every |= {y for t in toks for y in re.split(r"[\s=]", t) if y} | ({"project.json"} if "nx" in words else set())
        elif not unknown and ran in STARTERS:
            done = not self._its_own(ran, behind) and self._scripts_only(ran, behind, at)
        for name in dict.fromkeys(_bare(t) for t in toks):
            given = [at / b for a, b in zip(behind, behind[1:]) if name in TARGETS and a in ("-f", "--file", "--makefile", "--justfile")]
            for f in given or _written(name, at)[:1]:
                self._whole(f)
                if name in TARGETS:
                    done = self._targets(f, behind if name == ran else toks[[_bare(t) for t in toks].index(name) + 1:], at, name, deep) and name == ran and not unknown
            for file, way in NAMED.get(name, ()):
                self._named(at / file, way, toks, deep)
        if (ran in STARTERS or "npx" in toks) and not (ran == "npm" and self._its_own(ran, behind)):          # yarn has no `ci`: there it is the script
            for k, v in _used(_scripts(at), toks).items():
                self._line(at / "package.json", k, v, deep)
        if done:
            return
        if self.hook and not unknown and (ran in NODES or PYTHON.fullmatch(ran)) and behind and (f := Path(os.path.normpath(here / behind[0]))).suffix.lower() in CODE and self._own(f):
            self._run_files(toks, i, here, deep)           # `"postinstall": "node scripts/post.js"`: that file counts, whole
            if f in self.seen:
                return
        self.open = True
        for t in toks:
            if " " in t:                                   # `sh -c "…"`, `concurrently "…" "…"`
                self.follow(t, here, deep, script)
        self._run_files(toks, i, here, deep)

    def _install(self, toks: list[str], first: int, here: Path, deep: int) -> bool:
        """`npm ci`, `uv sync` and their like. They start scripts of the project by names of its own and build it by what its files
        say: those count, in every part of the project that can be installed, with the files that they name. Other scripts of the
        project count only when that may start them too (`open`). What a file loads in its turn and what the packages do that it
        gets are not looked at. True: it was one."""
        ran, behind = _bare(toks[first]), toks[first + 1:]
        if module := PYTHON.fullmatch(ran) and behind[:1] == ["-m"] and behind[1:]:
            ran, behind = behind[1], behind[2:]
        words = [t for i, t in enumerate(behind) if not t.startswith("-") and not (i and behind[i - 1] in FOLDER)]
        if words[:1] == ["pip"] and ran == "uv":
            words = words[1:]
        if ran not in PACKAGES | PY_INSTALLS or (words or [""])[0] not in INSTALLS or not words and ran != "yarn":
            return False
        # one of that name in the project itself runs in its place: from the folder it is started in, on Windows also without `./`
        own = [here / toks[first], *(here / (ran + x) for x in ON_WINDOWS), *((here / f"{ran}.py", here / ran / "__main__.py") if module else ())]
        own = [f for x in own if self.root in (f := Path(os.path.normpath(x))).parents and self._own(f)]
        if any([self._whole(f) for f in own]) or any(f in self.seen for f in own):
            self.open = True
        self._run_files(toks, first, here, deep)
        for t in toks[:first]:                             # `npm_config_script_shell=./sh npm ci`
            self._mentioned(t.partition("=")[2], here)
        for d, files in _walk(self.root, every=True):
            if not PARTS.isdisjoint(files):
                self._part(d, ran in PACKAGES, deep)
        return True

    def _part(self, d: Path, node: bool, deep: int) -> None:
        """What an install starts or obeys in one folder of the project."""
        for f in (*(d / n for n in SETTINGS), *sorted(d.glob(".yarn/releases/*")), *sorted(d.glob(".yarn/plugins/**/*.cjs"))):
            if self._whole(f) and f.suffix not in CODE:
                self._mentioned(_text(f), d)
        if node:
            for k, v in _used(_scripts(d), sorted(HOOKS | MORE_HOOKS)).items():
                self.hook, was = True, self.hook
                self._line(d / "package.json", k, v, deep)
                self.hook = was
        f = d / "pyproject.toml"
        try:
            said = tomllib.loads(_text(f))
        except (ValueError, RecursionError):
            self._whole(f)
            return
        # how it is built, not what it depends on nor how it is tested
        said = {k: v for k, v in said.items() if k not in ("project", "dependency-groups")}
        if isinstance(said.get("tool"), dict):
            said["tool"] = {k: v for k, v in said["tool"].items() if k not in NO_BUILD}
            for k in NO_BUILD_IN.keys() & said["tool"].keys():
                if isinstance(v := said["tool"][k], dict):
                    said["tool"][k] = {x: y for x, y in v.items() if x not in NO_BUILD_IN[k]}
            said["tool"] = {k: v for k, v in said["tool"].items() if v}
        if said := {k: v for k, v in said.items() if v}:
            text = json.dumps(said, sort_keys=True, default=str, ensure_ascii=False)
            self.held[f"={self._name(f)} (how it is built)"] = _sum(text)
            # where the version is read, those files are the program's own: only one that hatch is told to run counts. (setuptools
            # runs the one of `attr` when it cannot read the value: said in docs/features.md)
            tool = {k: dict(v) if isinstance(v, dict) else v for k, v in said["tool"].items()} if isinstance(said.get("tool"), dict) else {}
            for k, x in (("hatch", "version"), ("setuptools", "dynamic")):
                if isinstance(tool.get(k), dict) and (k != "hatch" or not isinstance(v := tool[k].get(x), dict) or v.get("source", "regex") == "regex"):
                    tool[k].pop(x, None)
            self._mentioned(json.dumps({**said, "tool": tool}, default=str, ensure_ascii=False), d)
        build = said.get("build-system")
        build = build if isinstance(build, dict) else {}
        name = re.split(r"[.:]", str(build.get("build-backend") or ""))[0]
        for x in build.get("backend-path") or ():          # a builder of its own
            at = d / str(x)
            for g in (*sorted(at.glob("*.py")), *(sorted((at / name).rglob("*.py")) if name else ())):
                self._whole(g)

    def _mentioned(self, text: str, here: Path) -> None:
        """The script files of the project that a text names, by path or as a Python module."""
        for t in dict.fromkeys(re.findall(r"[\w./\\@-]+", text)):
            for x in (t, *(m.replace(".", "/") + ".py" for m in (t, t.rpartition(".")[0]) if m)):          # `tools.build.Build`: a class in one
                f = Path(os.path.normpath(here / x.replace("\\", "/").lstrip("/")))
                if (f.suffix.lower() in CODE or not f.suffix and _starts(f)) and self.root in f.parents and self._own(f):
                    self._whole(f)

    @staticmethod
    def _sure(ran: str, behind: list[str], here: Path) -> bool:
        if PYTHON.fullmatch(ran) and behind[:1] == ["-m"] and behind[1:] and behind[1] not in ("node", "echo"):
            return SURE.get(behind[1], ()) is None
        if any(t.partition("=")[0] in ("--require", "--import", "--loader", "--experimental-loader") for t in behind) or "-r" in behind and {"node", "mocha"} & {ran, *behind[:1]}:
            return False
        if ran in PACKAGES and behind and behind[0] not in _scripts(here) and SURE.get(behind[0], ()) is None:          # `pnpm vitest`
            return True
        need = SURE.get(ran, ())
        return need is None or bool(behind and behind[0] in need) and not (ran == "node" and any(os.path.splitext(t)[1] in CODE and not A_TEST.fullmatch(t.rsplit("/", 1)[-1]) for t in behind))

    @staticmethod
    def _its_own(ran: str, behind: list[str]) -> bool:
        """`npm ci` is npm's own, also where a script is called like that. It starts scripts by names of its own (`prepare`)."""
        first = next((t for i, t in enumerate(behind) if not t.startswith("-") and not (i and behind[i - 1] in FOLDER)), "")
        return ran in PACKAGES and first in OWN or ran == "npm" and first not in NPM and not NPM & set(behind)

    @staticmethod
    def _scripts_only(ran: str, behind: list[str], at: Path) -> bool:
        """Every word is a script of package.json, and that is all it starts."""
        scripts, said = _scripts(at), behind[:behind.index("--")] if "--" in behind else behind
        words = [t for i, t in enumerate(said) if not t.startswith("-") and not (i and said[i - 1] in FOLDER) and not (ran in PACKAGES and t in ("run", "run-script"))]
        return bool(words) and all({"t": "test", "tst": "test"}.get(w, w).split()[0].removeprefix("npm:") in scripts for w in words if w.strip())

    def _targets(self, f: Path, behind: list[str], here: Path, tool: str, deep: int) -> bool:
        """The lines of the targets that are named, else of the first, and of those they need. True: that is all it does."""
        text, just, after = _text(f), tool == "just", {"-C", "-f", "-I", "-o", "-W", "--directory", "--file", "--makefile", "--justfile"}
        sure, targets = not UNSURE.search(text), _rules(text, just)
        for more in re.findall(r"^[ \t]*(?:-?include|sinclude|import)[ \t]+['\"]?([^'\"\n#]+)", text, re.M):
            for x in more.split():
                self._whole(here / x)
                targets = _rules(_text(here / x), just) | targets
        named = [t for i, t in enumerate(behind) if not t.startswith("-") and "=" not in t and not (i and (behind[i - 1] in after or behind[i - 1] == "-j" and t.isdigit()))]
        todo = (named[:1] + [t for t in named[1:] if t in targets] if just else named) or [t for t in targets if not t.startswith(".")][:1]
        sure = sure and bool(todo) and all(t in targets for t in named)          # with just, it may be a word for the one before it
        while todo:
            if (f, t := todo.pop(0), self.hook) in self.seen:
                continue
            again = (f, t, not self.hook) in self.seen
            self.seen.add((f, t, self.hook))
            if t not in targets:
                sure = False
                continue
            lines, needs, does = targets[t]
            if not again:
                self.lines.append(lines)
            todo += needs
            for x in does:
                self.follow(x.strip().lstrip("@-+"), here, deep)
        return sure

    def _named(self, f: Path, way: str, toks: list[str], deep: int) -> None:
        """Which of them a word starts is each tool's own affair: all of them count, those that it names are shown."""
        if not os.path.isfile(f):
            return
        try:
            said = _section(f, way)
        except (ValueError, RecursionError):
            self._whole(f)
            return
        if not said:
            return
        self.held[f"={self._name(f)} {way}"] = _sum(json.dumps(said, sort_keys=True, default=str))
        lines, todo = _lines(said), [t.lstrip("@") for t in toks]
        while todo:
            t = todo.pop(0)
            for name in dict.fromkeys(n for n, _ in lines if n == t or t.endswith(":" + n)):
                if (f, name) not in self.seen:
                    self.seen.add((f, name))
                    every = " && ".join(x for n, x in lines if n == name)
                    self.lines.append(f"{name}: {every}")
                    todo += [y.lstrip("@") for y in every.split()]
                    self.follow(every, f.parent, deep)

    def _run_files(self, toks: list[str], first: int, here: Path, deep: int) -> None:
        """The script files of the project that a command names, wherever: what a program makes of its words is not known here."""
        for i, t in enumerate(toks):
            before = _bare(toks[i - 1]) if i else ""
            t = t.partition("=")[2] if t.startswith("-") and "=" in t else t
            names = [t]
            if t.startswith("NODE_OPTIONS="):
                names = [y + x for z in t.partition("=")[2].split() if (y := z.partition("=")[2] if z[0] == "-" else z) for x in ("", ".js", ".mjs", ".cjs", ".ts", "/index.js")]
            elif before == "-m":
                names = [t.replace(".", "/") + ".py", t.replace(".", "/") + "/__main__.py"]
            elif i == first:                               # Windows takes gradlew.bat for `gradlew`
                names += [t + x for x in (".bat", ".cmd", ".ps1")]
            elif (NODES | {"mocha"}) & {_bare(x) for x in toks[:i]}:
                names += [t + x for x in (".js", ".mjs", ".cjs", ".ts", "/index.js")]
            if before != "-m" and os.path.splitext(t)[1].lower() in CODE - SCRIPT and not os.path.isfile(here / t) and not UNKNOWN.search(last := t.rsplit("/", 1)[-1]) and not A_TEST.fullmatch(last):
                self.names.add(last)                       # `python "$DIR/run.py"`, or from a folder that is not known here: every file of that name
            for f in (Path(os.path.normpath(here / x)) for x in names if x):
                end = f.suffix.lower()
                if not os.path.isfile(f) or not (end in CODE or i == first or before in SHELLS or not end and _starts(f)) or A_TEST.fullmatch(f.name) or not self._own(f):
                    continue
                if Path(t).is_absolute() and self.root not in f.parents or f.name.startswith(("activate", ".env")):
                    continue
                shell = before in SHELLS or end in SCRIPT or re.match(r"#!.*sh\b", _text(f)[:80])
                if not shell and self._ignored(f):
                    if f not in self.seen:                 # built from the sources: it is another one after each build, and in no copy
                        self.seen.add(f)
                        self.files.append(in_a_window(self._name(f)))
                elif self._whole(f) and shell:
                    self.follow(_text(f), here, deep, f)


    def _ignored(self, f: Path) -> bool:
        return bool(self._built([f]))

    def _built(self, files: list[Path]) -> set[str]:
        """Those that Git ignores, by name; asked for all at once."""
        names = {str(f).encode("utf-8", "surrogateescape"): self._name(f) for f in files}
        try:
            out = subprocess.run([git_exe(self.root), "check-ignore", "--stdin", "-z"], input=b"\0".join([*names, b""]), cwd=self.root, capture_output=True).stdout if names else b""
        except OSError:
            return set()
        return {names[x] for x in out.split(b"\0") if x in names}

    def watch(self, found: dict[str, str]) -> None:
        """Every script that the project has, by what it is called and where: package.json line by line."""
        whole = {x for names in WRITTEN.values() for x in names} | {"project.json"}
        ways: dict[str, set[str]] = {}
        for f, way in (x for y in NAMED.values() for x in y):
            ways.setdefault(f, set()).add(way)
        for folder, files in () if found else _walk(self.root, every=True):
            for n in files:
                f = folder / n
                try:
                    if n == "package.json":
                        found |= {f"{self._name(f)} {k}": _sum(v) for k, v in _scripts(folder).items()}
                        if more := _json(f).get("wireit"):
                            found[f"{self._name(f)} wireit"] = _sum(json.dumps(more, sort_keys=True))
                    elif n in ways:
                        found |= {f"{self._name(f)} {way}": _sum(json.dumps(said, sort_keys=True, default=str)) for way in ways[n] if (said := _section(f, way))}
                    elif n in whole or DOCKER.fullmatch(n) or f.suffix.lower() in SCRIPT or not f.suffix and _starts(f):
                        found[self._name(f)] = _sum(f.read_bytes())
                except (OSError, ValueError, RecursionError):
                    continue
        like = [folder / n for folder, files in (_walk(self.root, every=True) if self.names else ()) for n in files if n in self.names]
        built = self._built(like)
        extra = {self._name(f): _sum(_text(f)) for f in like if self._name(f) not in built}
        self.held |= {"~" + k: v for k, v in (found | extra).items() if "=" + k not in self.held}
        if self.every:
            self.held["*"] = "\n".join(sorted(self.every))


def _starts(f: Path) -> bool:
    try:
        with f.open("rb") as h:
            return h.read(2) == b"#!"
    except OSError:
        return False


def _json(f: Path) -> dict:
    try:
        d = json.loads(_text(f).lstrip("\ufeff") or "{}")
    except (ValueError, RecursionError):
        return {}
    return d if isinstance(d, dict) else {}


def _section(f: Path, way: str) -> dict:
    """The named commands in a tool's file; ValueError when it cannot be read as what it is."""
    d = json.loads(_text(f).lstrip("\ufeff")) if f.suffix in (".json", ".jsonc") else tomllib.loads(_text(f))
    for k in way.split("."):
        d = d.get(k) if isinstance(d, dict) else None
    return d if isinstance(d, dict) else {}


def _lines(d) -> list[tuple[str, str]]:
    """(name, command), however deep: "x", ["x", "y"], {"cmd": "x"}, {"composite": ["x"]}."""
    out = []
    for k, v in d.items() if isinstance(d, dict) else ():
        for x in v if isinstance(v, list) else [v]:
            if isinstance(x, str):
                out.append((str(k), x))
            elif isinstance(x, dict):
                got = [y for z in ("cmd", "shell", "command", "composite", "call", "script", "sequence") for y in (x.get(z) if isinstance(x.get(z), list) else [x.get(z)]) if isinstance(y, str)]
                out += [(str(k), y) for y in got] or _lines(x)
    return out


def _rules(text: str, just: bool = False) -> dict[str, tuple[str, list[str], list[str]]]:
    """{target: (its lines, the targets it needs, what it runs)} of a Makefile, or a justfile."""
    out: dict[str, tuple[str, list[str], list[str]]] = {}
    now: list[str] = []
    gap = 0
    for raw in text.replace("\\\n", " ").split("\n"):
        if not raw.strip():
            gap += 1
            continue
        if raw[0] in " \t" and now:
            for t in now:
                lines, needs, does = out[t]
                out[t] = lines + "\n" * (gap + 1) + raw.rstrip(), needs, [*does, raw]
            gap = 0
            continue
        gap = 0
        if raw[0] == "#" or just and raw[0] == "[" or not just and IFS.match(raw):   # inside a recipe it goes on behind that
            continue
        bare = re.sub(r"'[^']*'|\"[^\"]*\"", lambda m: "_" * len(m[0]), raw) if just else raw          # a justfile may say ":" in a word of an argument
        at = bare.find(":")
        head, colon, behind = (raw[:at].split() or [""])[0].lstrip("@") if just else raw[:at], at >= 0, raw[at + 1:]
        now = []
        if not colon or behind.startswith(("=", ":=")) or "=" in head or not just and re.match(r"\s*[\w.-]+\s*[:?+]?=", behind):
            continue                                       # a variable, also one of a target
        needs, _, first = behind.lstrip(":").partition(";")
        now = head.split()
        for t in now:
            had = out.get(t, ("", [], []))
            out[t] = (had[0] + "\n" if had[0] else "") + raw.rstrip(), [*had[1], *(x.strip("()") for x in needs.partition("#")[0].split() if x != "|")], [*had[2], *([first] if first.strip() else [])]
    return out


# ---- looking for it

def find(root: Path) -> list[dict]:
    """[{"cmd", "where"}], the best first: what the project's own words say, then what its build files say."""
    never: set[str] = set()
    said = _said(root, never)
    known = {_tool(x["cmd"]) for x in said}                # the project's own words go before a guess about the same tool
    out = [*said, *(x for x in _built(root) if _tool(x["cmd"]) not in known)]
    if not out:                                            # nothing at the top: a part of the project right below it
        for d in sorted(x for x in root.iterdir() if x.is_dir() and not x.name.startswith(".") and x.name.casefold() not in SKIP and PLAIN.fullmatch(x.name) and " " not in x.name)[:50]:
            out += [{"cmd": f"cd {d.name} && {x['cmd']}", "where": f"{d.name}/{x['where']}"} for x in _built(d)]
    seen: dict[tuple, dict] = {}
    for x in out:                                          # one for each tool and folder: a second one is mostly a part of the first
        if x["cmd"] not in never and redact(x["cmd"], *COMMAND_SECRETS) == x["cmd"]:
            seen.setdefault((x["cmd"].partition(" && ")[0] if " && " in x["cmd"] else "", _tool(x["cmd"])), x)
    return list(seen.values())[:SHOWN]


def _tool(cmd: str) -> str:
    """The name of what runs the tests: pytest for `python -m pytest -q`, npm for `npm test`."""
    toks = parts_of(cmd)[-1]
    first = _bare(toks[0])
    return toks[2] if len(toks) > 2 and toks[1] == "-m" and re.fullmatch(r"py(?:thon)?[\d.]*", first) else first


def _bare(tok: str) -> str:
    return tok.rsplit("/", 1)[-1].lower().removesuffix(".exe").removesuffix(".cmd").removesuffix(".bat")


def _said(root: Path, never: set[str]) -> list[dict]:
    out = []
    for name in SAYS:
        fence, inside = False, ""
        for raw in _text(root / name).splitlines():
            if raw.lstrip().startswith(("```", "~~~")):
                fence, inside = not fence, ""
                continue
            if fence:
                cmd = re.sub(r"\s+#.*$", "", raw.strip().removeprefix("$ ").removeprefix("> ")).strip()
                if (m := re.fullmatch(r"cd ([\w./-]+)", cmd)) and not NEVER.search(raw):
                    inside = m[1] if _within(root, m[1]) else ""
                    continue
                found = [(cmd, bool(NEVER.search(raw)))]
            else:
                found = [(m[1].strip(), bool(NEVER.search(s, 0, m.start()))) for s in re.split(r"(?<=[.!?;])\s+|(?<=[。！？；])", raw)
                         for m in re.finditer(r"`([^`]+)`", s)]
            for cmd, no in found:
                if not (cmd := _fits(root, cmd, inside)):
                    continue
                never.add(cmd) if no else out.append({"cmd": cmd, "where": name})
    return out


def _within(root: Path, sub: str) -> bool:
    try:
        return (root / sub).is_dir() and (root / sub).resolve().is_relative_to(root.resolve())
    except (OSError, ValueError):
        return False


def _fits(root: Path, cmd: str, inside: str) -> str | None:
    """The command when it runs all tests as it stands: one simple command, and what it needs is there."""
    if not cmd or len(cmd) > LONG or not PLAIN.fullmatch(cmd) or in_a_window(cmd) != cmd or not named(cmd):
        return None
    toks = parts_of(cmd)[0]
    name, here = _bare(toks[0]), root / inside
    if name not in TOOLS and _tool(cmd) == name or "/" in toks[0] and not os.path.isfile(here / toks[0]):
        return None
    behind = toks[2:] if len(toks) > 2 and toks[1] == "-m" else toks[1:]          # `python -m pytest` is no `-m` of pytest's
    asks = {t.partition("=")[0] for t in behind}
    single = [t for t in behind if is_test_file(t.partition("::")[0]) and re.search(r"\.\w+$", t.partition("::")[0]) and "*" not in t]
    if asks & FIRST or _tool(cmd) not in ("pytest", "unittest") and asks & PART or "::" in cmd or 0 < len(single) < 3:          # a part of them
        return None
    if name in PACKAGES and not _used(_scripts(here / next((b for a, b in zip(toks, toks[1:]) if a in FOLDER), ".")), toks):
        return None
    if name in TARGETS and not UNSURE.search(text := "\n".join(map(_text, _written(name, here)))) and not {t for t in toks[1:] if t[0] != "-" and "=" not in t} <= _rules(text, name == "just").keys():
        return None
    if name in WRITTEN and not _written(name, here) or name in NEEDS and not (here / NEEDS[name]).is_file():
        return None
    return (f"cd {inside} && " if inside else "") + _program(cmd)


def _program(cmd: str) -> str:
    """cmd.exe takes no `/` in the name of a program."""
    first, sep, rest = cmd.partition(" ")
    return first.replace("/", "\\") + sep + rest if os.name == "nt" and "/" in first else cmd


def _python(root: Path) -> str:
    for own in (".venv", "venv"):
        for exe in ("Scripts/python.exe", "bin/python"):
            if (root / own / exe).is_file():
                return _program(f"{own}/{exe}")
    return "python" if which("python") or not which("python3") else "python3"


def _built(root: Path) -> list[dict]:
    out = []
    if (said := _scripts(root).get("test")) and "no test specified" not in said:
        out.append({"cmd": next((c for f, c in LOCKS if (root / f).is_file()), "npm test"), "where": "package.json"})
    if py := _python_tests(root):
        out.append(py)
    for f, cmd in (("Cargo.toml", "cargo test"), ("go.mod", "go test ./...")):
        if (root / f).is_file():
            out.append({"cmd": cmd, "where": f})
    if (f := next(iter(_written("make", root)), None)) and "test" in _rules(_text(f)):
        out.append({"cmd": "make test", "where": f.name})
    return out


def _python_tests(root: Path) -> dict | None:
    for f, has in (("pytest.ini", ""), ("pytest.toml", ""), ("pyproject.toml", "[tool.pytest"), ("setup.cfg", "[tool:pytest]"), ("tox.ini", "[pytest]"), ("conftest.py", "")):
        if (root / f).is_file() and has in _text(root / f):
            return {"cmd": f"{_python(root)} -m pytest -q", "where": f}
    for folder, files in _walk(root):
        for name in files:
            if name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py")):
                where = (folder / name).relative_to(root).as_posix()
                text = _text(folder / name)
                if "TestCase" not in text or "pytest" in text or re.search(r"^def test_", text, re.M):
                    return {"cmd": f"{_python(root)} -m pytest -q", "where": where}
                sub = folder.relative_to(root).as_posix()
                if name.startswith("test_") and PLAIN.fullmatch(sub) and " " not in sub:          # as unittest finds them by itself
                    return {"cmd": f"{_python(root)} -m unittest discover" + ("" if sub == "." else f" -s {sub}"), "where": where}
    return None


# ---- what the page shows

def key(cmd: str, held: dict[str, str]) -> str:
    return "t-" + hashlib.sha256(json.dumps([cmd, held], sort_keys=True).encode()).hexdigest()[:12]


def look(p: Paths, root: Path) -> dict:
    """{"state": agreed | changed | found | none, "pick": [{"key", "cmd", "behind", "where"}], "moved": what changed}. The first
    of `pick` is the one the state is about."""
    was = clicked(p, root)
    try:
        pick = find(root)
    except OSError:
        pick = []
    if was:
        pick = [next((x for x in pick if x["cmd"] == was["cmd"]), {"cmd": was["cmd"]}), *(x for x in pick if x["cmd"] != was["cmd"])]
    every: dict[str, str] = {}
    for x in pick:
        x["behind"] = means(x["cmd"], root, every)
        x["key"] = key(x["cmd"], x["behind"].held)
    other = moved(was["means"], pick[0]["behind"].held) if was else []
    state = ("changed" if other else "agreed") if was else "found" if pick else "none"
    return {"state": state, "pick": pick, "moved": other}
