"""The tests of a project as the chat page runs them: ccx looks for the command, the person clicks it once, and every later
job from that page is checked with it.

Nothing runs before that click. It holds for the command and for what the project's own files make of it (`means`: the scripts
of package.json, a Makefile): when those say something else, it waits for another click, also when the AI at work rewrote them
a moment ago. The tests themselves are the work's own and may change. Kept in the hub (state/tests.json), never in the
project, so nothing in a repository can switch its own command on. No model is asked."""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import shutil
import time
from pathlib import Path

from .check_shell import refuse_unless_every_line_runs
from .config import Paths
from .coverage import parts_of
from .jsonfile import atomic_json
from .lang import Keyed
from .testrules import is_test_file
from .testsran import named
from .transcript import COMMAND_SECRETS, redact

NAME = "project-tests"               # what the plan and the job call this check
NEED, OFF = "tests-", "off"          # the question about it, with the project's id behind; the answer that stops it
SHOWN, LONG = 3, 400                 # commands to pick from; characters of one
SAYS = ("AGENTS.md", "CLAUDE.md", "CONTRIBUTING.md", "README.md")          # where a project says how it is tested, the best first
READ = 400_000                       # characters read of one of those
LOOKED = 4000                        # names looked at for a test file
SKIP = {"node_modules", "venv", "env", "__pycache__", "site-packages", "dist", "build", "target", "vendor", "coverage"}
LOCKS = (("pnpm-lock.yaml", "pnpm test"), ("yarn.lock", "yarn test"), ("bun.lock", "bun run test"), ("bun.lockb", "bun run test"))
PACKAGES = {"npm", "pnpm", "yarn", "bun"}
FOLDER = {"--prefix", "-C", "--cwd", "--dir"}                              # of a package manager: where its package.json is
MANY = {"-w", "--workspace", "--workspaces", "-ws", "--filter", "-F", "-r", "--recursive", "workspace", "workspaces", "turbo", "nx", "lerna"}
# what these do is written in one file of the folder
WRITTEN = {**dict.fromkeys(("make", "gmake"), ("GNUmakefile", "makefile", "Makefile")), "just": ("justfile", "Justfile", ".justfile"),
           "task": ("Taskfile.yml", "Taskfile.yaml", "taskfile.yml", "taskfile.yaml"), "rake": ("Rakefile", "rakefile"),
           "tox": ("tox.ini",), "nox": ("noxfile.py",)}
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

def store(p: Paths) -> Path:
    return p.state / "tests.json"


def _load(p: Paths) -> dict:
    """{project folder: {"cmd", "means", "at"}}. A file that cannot be read is an error (ValueError), not "nothing was clicked"."""
    try:
        d = json.loads(store(p).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError) as e:
        raise Keyed(f"{store(p)} cannot be read ({type(e).__name__}): put it right or delete it", "tests_unreadable", file=str(store(p))) from e
    if not isinstance(d, dict) or not all(isinstance(v, dict) and isinstance(v.get("cmd"), str) and isinstance(v.get("means"), str) for v in d.values()):
        raise Keyed(f"{store(p)} is not as ccx writes it: delete it and click again", "tests_unreadable", file=str(store(p)))
    return d


def _key(root: Path) -> str:
    return os.path.normcase(str(root.resolve()))


def agree(p: Paths, root: Path, cmd: str, means: str) -> None:
    atomic_json(store(p), {**_load(p), _key(root): {"cmd": cmd, "means": means, "at": round(time.time())}})


def forget(p: Paths, root: Path) -> None:
    d = _load(p)
    if d.pop(_key(root), None) is not None:
        atomic_json(store(p), d)


def clicked(p: Paths, root: Path) -> dict | None:
    """{"cmd", "means"} as the person clicked it, None when nothing was."""
    return _load(p).get(_key(root))


def agreed(p: Paths, root: Path) -> dict | None:
    """`clicked`, None also when the project makes something else of that command by now."""
    was = clicked(p, root)
    return was if was and means(was["cmd"], root)[0] == was["means"] else None


def typed(text: str) -> str:
    """A command in the person's own words, as it is kept; Keyed when it cannot be one."""
    cmd = text.strip()
    if not cmd or "\n" in cmd or len(cmd) > LONG or not cmd.isprintable():
        raise Keyed("give one command, on one line", "tests_one_line")
    refuse_unless_every_line_runs(cmd)
    return cmd


def refused(record: dict, cmd: str, cwd: Path) -> dict | None:
    """The result of a check that is not run: in the folder where the work was done, this command now does something else than
    what was clicked. None: it is run. Asked right before each run of a check (check_baseline.Checks)."""
    held = record.get("job_limits")
    if not isinstance(held, dict) or not held.get("check_means") or cmd != held.get("check_cmd") or means(cmd, cwd)[0] == held["check_means"]:
        return None
    why = ("not run: what the project's own files make of this command (a script of package.json, a Makefile) is not what the person "
           "agreed to any more. Look at that change; at the chat page the command can be agreed to again")
    return {"cmd": cmd, "exit": None, "passed": False, "seconds": 0.0, "tail": why, "status": "check_broken", "broken": why, "not_agreed": True}


# ---- what a command does here

def _text(f: Path) -> str:
    try:
        with f.open(encoding="utf-8", errors="replace") as h:             # line ends as \n: a copy may have others
            return h.read(READ)
    except OSError:
        return ""


def _scripts(folder: Path) -> dict[str, str]:
    try:
        said = json.loads(_text(folder / "package.json").lstrip("\ufeff") or "{}").get("scripts")
    except (ValueError, AttributeError, RecursionError):
        return {}
    return {str(k): v for k, v in said.items() if isinstance(v, str)} if isinstance(said, dict) else {}


def _walk(root: Path):
    """(folder, file names) under the project, the nearest first, up to LOOKED names."""
    left, todo = LOOKED, [root]
    while todo and left > 0:
        folder = todo.pop(0)
        try:
            found = sorted(os.scandir(folder), key=lambda e: e.name)
        except OSError:
            continue
        left -= len(found)
        yield folder, [e.name for e in found if e.is_file(follow_symlinks=False)]
        todo += [Path(e.path) for e in found if e.is_dir(follow_symlinks=False) and not e.name.startswith(".") and e.name.casefold() not in SKIP]


def _used(scripts: dict[str, str], words: list[str]) -> dict[str, str]:
    """The scripts that these words start, and those that they start in turn. A word that only looks like one is taken in too."""
    out: dict[str, str] = {}
    todo = list(words)
    while todo:
        w = {"t": "test", "tst": "test"}.get(w := todo.pop(), w)
        for name in [n for n in scripts if n not in out and (n == w or "*" in w and fnmatch.fnmatchcase(n, w))]:
            out[name] = scripts[name]
            todo += ["pre" + name, "post" + name, *(t for part in parts_of(scripts[name]) for t in part)]
    return out


def means(cmd: str, root: Path) -> tuple[str, str]:
    """(a digest of what the project's files make of it, the same to show, "" where the command says it all)."""
    parts: list = []
    shown: list[str] = []
    here = root
    for toks in parts_of(cmd):
        if toks[0] == "cd" and len(toks) == 2:
            here = here / toks[1]
            continue
        names = [_bare(t) for t in toks]
        for name in dict.fromkeys(names):
            if name in WRITTEN:                            # the whole file: a target takes others, and variables, from anywhere in it
                f = next((here / x for x in WRITTEN[name] if (here / x).is_file()), None)
                text = _text(f) if f else ""
                parts.append([name, text])
                if name in ("make", "gmake", "just"):
                    shown += [_target(text, t) for t in toks if _target(text, t)]
        if (set(names) & (PACKAGES | {"npx", "npm-run-all", "run-s", "run-p", "turbo", "nx", "lerna"})):
            at = here / next((b for a, b in zip(toks, toks[1:]) if a in FOLDER), ".")
            used = _used(_scripts(at), toks)
            if MANY & {*toks, *(t for v in used.values() for t in v.split())}:             # those of the parts of the project as well
                for folder, files in _walk(at):
                    if "package.json" in files and folder != at:
                        parts.append([folder.relative_to(at).as_posix(), _scripts(folder)])
            parts.append(["package.json", used])
            shown += [f"{k}: {v}" for k, v in sorted(used.items())]
            toks = [*toks, *(t for v in used.values() for part in parts_of(v) for t in part)]
        for t in dict.fromkeys(toks):                      # a script of the project that is no test itself: `bash tools/check.sh`
            if re.search(r"\.\w+$", t) and not is_test_file(t) and not Path(t).is_absolute() and (here / t).is_file() and t.rsplit("/", 1)[-1] != "package.json":
                parts.append([t, _text(here / t)])
    said = "\n".join(shown)
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:32], said if len(said) <= 600 else said[:600] + f" … (+{len(said) - 600})"


def _target(text: str, name: str) -> str:
    """The lines of a target of a Makefile."""
    m = re.search(rf"^{re.escape(name)}\b[^\n=]*:(?!=)[^\n]*(?:\n[\t ]+[^\n]*)*", text, re.M) if re.fullmatch(r"[\w.-]+", name) else None
    return m[0].strip() if m else ""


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
    if not cmd or len(cmd) > LONG or not PLAIN.fullmatch(cmd) or not named(cmd):
        return None
    toks = parts_of(cmd)[0]
    name, here = _bare(toks[0]), root / inside
    if name not in TOOLS and _tool(cmd) == name or "/" in toks[0] and not (here / toks[0]).is_file():
        return None
    behind = toks[2:] if len(toks) > 2 and toks[1] == "-m" else toks[1:]          # `python -m pytest` is no `-m` of pytest's
    asks = {t.partition("=")[0] for t in behind}
    single = [t for t in behind if is_test_file(t.partition("::")[0]) and re.search(r"\.\w+$", t.partition("::")[0]) and "*" not in t]
    if asks & FIRST or _tool(cmd) not in ("pytest", "unittest") and asks & PART or "::" in cmd or 0 < len(single) < 3:          # a part of them
        return None
    if name in PACKAGES and not _used(_scripts(here / next((b for a, b in zip(toks, toks[1:]) if a in FOLDER), ".")), toks):
        return None
    if name in WRITTEN and not any((here / f).is_file() for f in WRITTEN[name]) or name in NEEDS and not (here / NEEDS[name]).is_file():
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
    return "python" if shutil.which("python") or not shutil.which("python3") else "python3"


def _built(root: Path) -> list[dict]:
    out = []
    if (said := _scripts(root).get("test")) and "no test specified" not in said:
        out.append({"cmd": next((c for f, c in LOCKS if (root / f).is_file()), "npm test"), "where": "package.json"})
    if py := _python_tests(root):
        out.append(py)
    for f, cmd in (("Cargo.toml", "cargo test"), ("go.mod", "go test ./...")):
        if (root / f).is_file():
            out.append({"cmd": cmd, "where": f})
    if (f := next((x for x in WRITTEN["make"] if (root / x).is_file()), None)) and _target(_text(root / f), "test"):
        out.append({"cmd": "make test", "where": f})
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

def key(cmd: str, digest: str) -> str:
    return "t-" + hashlib.sha256(json.dumps([cmd, digest]).encode()).hexdigest()[:12]


def look(p: Paths, root: Path) -> dict:
    """{"state": agreed | changed | found | none, "pick": [{"key", "cmd", "digest", "shown", "where"}]}. The first of `pick` is the
    one the state is about."""
    was = clicked(p, root)
    pick = [{"cmd": was["cmd"]}] if was else []
    try:
        pick += [x for x in find(root) if not was or x["cmd"] != was["cmd"]]
    except OSError:
        pass
    for x in pick:
        x["digest"], x["shown"] = means(x["cmd"], root)
        x["key"] = key(x["cmd"], x["digest"])
    state = ("agreed" if pick[0]["digest"] == was["means"] else "changed") if was else "found" if pick else "none"
    return {"state": state, "pick": pick}
