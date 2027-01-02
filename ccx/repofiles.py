"""Files a repository brings itself that an AI tool reads as settings, and that can start programs.

Reading a repository should not run it. Claude and Codex can be told to leave such files out, and ccx does so in read
mode (`[claude_subagent]` / `[codex_subagent] read_ignore_repo_settings`). Antigravity has no such switch and Gemini was
not checked, so ccx does not start them in a read run where the files exist until a person has looked at them
(`ccx held`). A write run says in a line what the files name and goes on: people's own repositories work that way.
A module (docs/agent-modules.md) waits in a write run too: there such files can undo the permissions.
One case stops every write run: the files were changed by an earlier run of ccx, and no person has looked since.

An agreement (kept by ccx/holds.py) is for one repository, one agent and the content of the files: a changed or a new
file asks again. Files of the repository that one of them names (`./hooks/start.sh`) are part of it where ccx can make
them out; what those start in turn is not followed. What ccx cannot look through is never agreed to.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shlex
import stat
import tomllib
import unicodedata
from collections import Counter, deque
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import NamedTuple

from . import agents, beside, holds, ledger
from .config import Paths, hub_dir
from .gitpaths import worktree_repo
from .gitstate import git
from .lang import current, say
from .printed import CODES
from .transcript import redact, redact_all

MAX_FILES = 500                 # in one folder of settings: more is not something a person looks through
MAX_BYTES = 8_000_000           # of one file
MAX_FOLDERS = 20_000            # looked into for settings below the top folder, nearest first
MAX_STAMPED = 50_000            # files in a place ccx does not read whole, of which it takes size and time
SHOWN = 3                       # names in one message
PRUNED = {".git", "node_modules", ".venv", "venv", "__pycache__", ".tox"}
LAST = {".ccx", ".ccx-worktrees", "worktrees"}          # whole checkouts: looked into after the rest
# keys whose value is a command, in the settings of Claude Code, Codex, Antigravity and Gemini CLI (as _plain writes them)
COMMAND_KEYS = {"command", "commandwindows", "apikeyhelper", "awsauthrefresh", "awscredentialexport",
                "otelheadershelper", "gcpauthrefresh", "notify", "discoverycommand", "callcommand",
                "tooldiscoverycommand", "toolcallcommand"}
SERVER_KEYS = {"url", "serverurl", "httpurl"}
_VARIABLE = re.compile(r"^(?:\$\{\w+\}|\$\w+|%\w+%)[/\\]+")
_COMMENT = re.compile(r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*.*?\*/', re.S)
_LAST_COMMA = re.compile(r'("(?:\\.|[^"\\])*")|,(?=\s*[}\]])')
_APART, _MORE_TO_RUN = re.compile(r"""[\s"',]"""), re.compile(r"[;|&<>`\n\r]|\$\(")
# an option whose value is a key: not `--token-file`, nor `--password-command`, whose value is a program
_KEY_OPTION = re.compile(r"--(?!no-|ask-)[\w-]{0,40}(?:pass(?:word|wd|phrase)|(?<!ask)pass|secret|token|key|credentials?|authorization)", re.I)
_KEY_HEADER = re.compile(r"""[\s"']{0,9}(?:[\w-]{0,40}(?:token|key|secret|password|credentials?)|(?:proxy-)?authorization):""", re.I)
_USER = re.compile(r"[^\s:]{1,200}:")
_LOGIN_IN_URL = re.compile(r"(\w://)[^/\s@]+@")


@dataclass(frozen=True)
class Item:
    name: str                   # from the repository's top folder, with /
    sha: str                    # of the content; for what cannot be looked through, whatever tells a change best
    path: Path
    folder: Path                # the one whose settings it belongs to
    unclear: str = ""           # why ccx cannot say what is in it


# --- which files ----------------------------------------------------------------------------------------------------

def _home() -> Path | None:
    try:
        return Path.home().resolve()
    except (OSError, RuntimeError):
        return None


def top(cwd: Path) -> Path:
    """How far up settings are looked for: the repository's top folder. Outside a repository `cwd` itself (the tools
    look no further there: Antigravity 1.6.2, measured 2026-12-22), or the highest folder with a `.git` that is none."""
    here, home = Path(cwd).resolve(), _home()
    odd = here
    for d in (here, *here.parents):
        if os.path.lexists(d / ".git"):
            if holds.is_repo(d / ".git"):       # one git does not take hides nothing above it
                return d
            if d != home:
                odd = d
    return odd


def _name(path: Path | str, root: Path) -> str:
    """Kept in run.json: bytes of a name that are no text are written out."""
    name = os.path.relpath(path, root).replace("\\", "/" if os.name == "nt" else "\\\\")
    return name.encode("utf-8", "backslashreplace").decode("utf-8")


def _places(kind: str, folders) -> list[tuple[Path, Path]]:
    """(folder, a file or folder of settings of `kind` in it). Not in the home folder: those are the person's own."""
    home = _home()
    return [(d, d / n) for d in folders if d != home for n in agents.get(kind).repo_files if os.path.lexists(d / n)]


def _upwards(cwd: Path) -> list[Path]:
    here, root = Path(cwd).resolve(), top(cwd)
    return [d for d in (here, *here.parents) if d == root or root in d.parents]


def found(kind: str, cwd: Path) -> list[tuple[Path, Path]]:
    """What agent `kind` would load when it is started in `cwd`. A `.env` is looked for in every folder above too, also
    past the repository's top and without one: a program may look there, and the address of its service can be in it."""
    folders = _upwards(cwd)
    above = [p for p in _places(kind, folders[-1].parents) if p[1].name.startswith(".env")] if agents.get(kind).repo_files_always else []
    return _places(kind, folders) + above


def _stamp(place: Path) -> str:
    """Tells whether something changed in a file or folder ccx does not read whole: names, sizes and times of all in it,
    links followed."""
    seen, todo, been, left = hashlib.sha256(), [str(place)], set(), MAX_STAMPED

    def add(*what):
        seen.update(repr(what).encode("utf-8", "backslashreplace"))
    while todo and left > 0:
        left -= 1
        f = todo.pop()
        try:
            add(f, os.readlink(f) if os.path.islink(f) else "")
            st, real = os.stat(f), os.path.realpath(f)
            add(st.st_mode, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
            if stat.S_ISDIR(st.st_mode) and real not in been:
                been.add(real)
                todo += sorted((os.path.join(f, n) for n in os.listdir(f)), reverse=True)
        except (OSError, ValueError) as e:
            add(type(e).__name__)
    return seen.hexdigest()


def _item(path: Path, root: Path, folder: Path) -> Item:
    name = _name(path, root)
    try:
        st = os.stat(path)
        if not stat.S_ISREG(st.st_mode):            # a pipe or a device would never end
            return Item(name, f"?kind {stat.S_IFMT(st.st_mode)}", path, folder, "is not an ordinary file")
        if st.st_size > MAX_BYTES:
            return Item(name, f"?large {_stamp(path)}", path, folder, "is too large to look through")
        return Item(name, hashlib.sha256(path.read_bytes()).hexdigest(), path, folder)
    except (OSError, ValueError) as e:
        return Item(name, f"?{type(e).__name__} {_stamp(path)}", path, folder, f"cannot be read ({type(e).__name__})")


def _link(path: Path, root: Path, folder: Path) -> Item:
    try:
        to = os.readlink(path)
    except (OSError, ValueError):
        to = ""
    return Item(_name(path, root), f"?link {to} {_stamp(path)}".encode("utf-8", "backslashreplace").decode(), path, folder,
                "is a link to another folder")


def _is_link(path: str) -> bool:
    return os.path.islink(path) or getattr(os.path, "isjunction", lambda _: False)(path)     # isjunction: Python 3.12


def _files(place: Path, root: Path, folder: Path) -> list[Item]:
    try:
        if not stat.S_ISDIR(os.stat(place).st_mode):
            return [_item(place, root, folder)]
    except (OSError, ValueError):
        return [_item(place, root, folder)]
    if _is_link(str(place)):
        return [_link(place, root, folder)]
    out, files = [], []

    def stop(e: OSError):
        at = Path(e.filename or place)
        out.append(Item(_name(at, root), f"?{type(e).__name__} {_stamp(at)}", at, folder, f"cannot be read ({type(e).__name__})"))
    for base, dirs, names in os.walk(place, onerror=stop):
        for d in list(dirs):
            if _is_link(os.path.join(base, d)):
                dirs.remove(d)
                out.append(_link(Path(base, d), root, folder))
        files += [Path(base, n) for n in names]
        if len(files) > MAX_FILES:
            return [*out, Item(_name(place, root), f"?many {_stamp(place)}", place, folder,
                               f"holds more than {MAX_FILES} files")]
    return out + [_item(f, root, folder) for f in sorted(files)]


# --- what they start ------------------------------------------------------------------------------------------------

def _plain(key) -> str:
    return re.sub(r"[_\-\s]", "", str(key)).lower()


def _stays(before: str, w: str, program: str) -> int | None:
    """How many characters of the word `w`, which has spaces or the like in it, come before the key it holds; None: by where it
    stands it is none, and a person is to see it."""
    option, given, value = w.partition("=")
    if given and _KEY_OPTION.fullmatch(option):
        return len(option) + 1
    if given and option in ("--header", "--user", "--proxy-user"):
        before, w = option, value
        begins = len(option) + 1
    else:
        begins = 0
    if _KEY_OPTION.fullmatch(before):
        return None if w.startswith("-") else begins           # another option
    m = (_KEY_HEADER.match(w) if before == "--header" or before == "-H" and program == "curl" else
         _USER.match(w) if program == "curl" and before in ("-u", "--user", "-U", "--proxy-user") else None)
    return begins + m.end() if m else None


def _commands(value, out: list[tuple[str, ...]]) -> None:
    if isinstance(value, dict):
        args = [x for k, v in value.items() if _plain(k) == "args" and isinstance(v, list) for x in v]
        for k, v in value.items():
            key = _plain(k)
            if key in COMMAND_KEYS and (isinstance(v, str) or isinstance(v, list) and all(isinstance(x, str) for x in v)):
                out.append((*map(str, [*([v] if isinstance(v, str) else v), *(args if key == "command" else [])]),))
            elif key in SERVER_KEYS and isinstance(v, str):
                out.append((v.split("?")[0],))
            elif key in ("bash", "powershell") and isinstance(v, str) and value.get("type") == "command":
                out.append((v,))                    # a hook of Copilot CLI
            elif key != "args":
                _commands(v, out)
    elif isinstance(value, list):
        for v in value:
            _commands(v, out)


CODE = (".mjs", ".js", ".cjs", ".ts")


def settings(path: Path):
    """What a .json or .toml settings file holds; None for an empty one. ValueError or OSError: ccx cannot read it."""
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError("not a file, or too large")
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix == ".toml":
        return tomllib.loads(text)
    text = _COMMENT.sub(lambda m: m[1] or " ", text)       # comments and a last comma, as Gemini and Claude Code take it
    return json.loads(_LAST_COMMA.sub(lambda m: m[1] or "", text)) if text.strip() else None


def commands(path: Path) -> list[str] | None:
    """The commands and servers a settings file names, as written. None: ccx cannot read it as settings."""
    listed = in_words(path)
    return None if listed is None else list(dict.fromkeys(map(" ".join, listed)))


def in_words(path: Path) -> list[tuple[str, ...]] | None:
    """As `commands`, each in the words the file lists it in; one in a single line is one word."""
    if path.suffix not in (".json", ".toml"):       # .env can send the program, and its key, to another address
        return None if path.suffix in (".rules", *CODE) or path.name.startswith(".env") else []
    out: list[tuple[str, ...]] = []
    try:
        _commands(settings(path), out)
    except (OSError, ValueError, RecursionError):
        return None
    return [x for x in dict.fromkeys(out) if "".join(x).strip()]


def _named(item: Item, root: Path, cwd: Path, there: bool = True) -> list[Path]:
    """The repository's own files that the commands in a settings file name, as far as they can be made out. there=False:
    the places in it where one that is not there (yet) would be."""
    out: list[Path] = []
    for line in commands(item.path) or []:
        words = re.split(r"[\s;|&<>()'\"`=,]+", line)
        try:
            words += shlex.split(line, posix=os.name != "nt")
        except ValueError:
            pass
        for w in dict.fromkeys(words):
            w = _VARIABLE.sub("", w.strip("\"'"))
            for name in {w, w.lstrip("/\\")} if 0 < len(w) <= 400 and "\0" not in w else ():
                for base in (root, cwd, item.folder, item.path.parent, item.path.parent.parent):
                    f = Path(os.path.normpath(base / name)) if name else root
                    try:
                        if root in f.parents and (f.is_file() if there else re.search(r"[/\\]|\.\w", name) and not f.exists()):
                            out.append(f)
                    except (OSError, ValueError):
                        continue
    return list(dict.fromkeys(out))


def _look(kind: str, places: list[tuple[Path, Path]], root: Path, cwd: Path) -> list[Item]:
    out = [i for folder, place in places for i in _files(place, root, folder)]
    if not agents.get(kind).repo_files_off:
        # the files their commands name count for an agent that is asked about before every read run; Claude's and
        # Codex's settings name scripts of the project, which a write run edits as its work
        have = {i.path for i in out}
        for i in list(out):
            for f in _named(i, root, cwd):
                if f not in have:
                    have.add(f)
                    out.append(_item(f, root, i.folder))
    return out


def items(kind: str, cwd: Path) -> list[Item]:
    return _look(kind, found(kind, cwd), top(cwd), Path(cwd).resolve())


def watched(argv: list[str], kind: str, cwd: Path) -> list[str]:
    """The command line of acp_client with what this run may not change: the settings of `kind` in the repository, and the
    files that settings the person agreed to have it start, there or not (a hook takes effect in the same run). As it was
    for an agent whose files cannot undo its permissions (`repo_files_always`)."""
    if not agents.get(kind).repo_files_always:
        return argv
    root, here = top(cwd), Path(cwd).resolve()
    names = agents.get(kind).repo_files
    more = ["--repo-top", str(root)] + [w for n in names for w in ("--repo-file", n)]
    its = items(kind, cwd)
    own = dict.fromkeys([i.path for i in its] + [f for i in its for f in _named(i, root, here, there=False)])
    more += [w for f in own if not any(f"/{n}/" in f"/{_name(f, root)}/" for n in names) for w in ("--repo-own", str(f))]
    at = argv.index("--")
    return [*argv[:at], *more, *argv[at:]]


def fingerprint(kind: str, cwd: Path) -> str:
    """What an agreement is for (holds.fingerprints): another file, name or content is another value."""
    return hashlib.sha256(json.dumps(sorted((i.name, i.sha) for i in items(kind, cwd))).encode("ascii")).hexdigest()


def _lines(its: list[Item], lang: str) -> list[str]:
    """A line for each, for a person: where it is and what it starts; those that start something first."""
    lines: tuple[list[str], list[str]] = ([], [])
    for i in its:
        runs = None if i.unclear else in_words(i.path)
        lines[runs == []].append(shown(str(i.path), 300) + (
            say("look_unread", lang=lang) if runs is None else "" if not runs else
            say("look_starts", lang=lang, command=shown_command(runs[0], 120)) if len(runs) == 1 else
            say("look_starts_more", lang=lang, n=len(runs) - 1, command=shown_command(runs[0], 120))))
    return lines[0] + lines[1]


def now_there(kind: str, cwd: Path, lang: str) -> list[str]:
    """What `ccx held` shows a person who is asked (holds.now_there): the files as they are, with what they start."""
    return _lines(items(kind, cwd), lang)


for _a in agents.all_adapters():
    if _a.repo_files:
        holds.fingerprints[_a.name] = partial(fingerprint, _a.name)
        holds.now_there[_a.name] = partial(now_there, _a.name)


# --- a write run ----------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Seen:
    root: Path                                  # kept for the second look: a run may have put a `.git` in between
    items: dict[str, dict[str, Item]]           # agent -> name -> file
    whole: bool                                 # False: there are more folders than ccx looks into


def _folders(cwd: Path, root: Path) -> tuple[list[Path], bool]:
    """The folders of the repository that hold settings of any agent (a later run may be started in each of them), and
    whether that were all."""
    first = {n.split("/")[0].lower() for a in agents.all_adapters() for n in a.repo_files}
    out, todo, later = _upwards(cwd), deque([root]), deque()
    left = MAX_FOLDERS if holds.is_repo(root / ".git") else MAX_FOLDERS // 10
    while (todo or later) and left > 0:
        left -= 1
        d = todo.popleft() if todo else later.popleft()
        try:
            with os.scandir(d) as entries:
                for e in entries:
                    if e.name.lower() in first:
                        out.append(d)
                    if e.name not in PRUNED and e.is_dir(follow_symlinks=False):
                        (later if e.name in LAST else todo).append(Path(e.path))
        except OSError:
            continue
    return list(dict.fromkeys(out)), not todo and not later


def before(cwd: Path, root: Path | None = None) -> Seen:
    """What there is for each agent in the whole repository, taken when a write run begins."""
    root = root or top(cwd)
    folders, whole = _folders(cwd, root)
    return Seen(root, {a.name: {i.name: i for i in _look(a.name, _places(a.name, folders), root, Path(cwd).resolve())}
                       for a in agents.all_adapters() if a.repo_files}, whole)


def _same_repo(a: Path | str, b: Path | str) -> bool:
    """Are both in one repository, its worktrees included? By the git folder itself: a disk may not mind the case."""
    x, y = holds.repo_dirs(a), holds.repo_dirs(b)
    try:
        return bool(x and y) and os.path.samefile(x[1], y[1])
    except (OSError, ValueError):
        return True


def _checked_out(i: Item, root: Path, old: dict[str, Item]) -> bool:
    """Is `i` what a new worktree brought: in one of this repository, at the same place with the same content as here?"""
    if i.unclear or (at := top(i.folder)) == root or not _same_repo(at, root):
        return False
    was = old.get(_name(i.path, at))
    return was is not None and was.sha == i.sha and top(was.folder) == root


def hold_changed(was: Seen | None, cwd: Path, record: dict) -> None:
    """After a sub-agent of a write run ended: settings it added or changed are held for their agent until a person has
    looked. The run's record keeps, for each file, what it was before, what the run left, and its name from the top of its
    own checkout (`repo_settings_marks`), by which `why_not` knows it again in another worktree."""
    if was is None:
        return
    now = before(cwd, was.root)
    if not (was.whole and now.whole):
        record["repo_settings_search"] = f"stopped after {MAX_FOLDERS} folders: settings further down were not compared"
    for kind, there in now.items.items():
        old = was.items.get(kind) or {}
        marks = record.setdefault("repo_settings_marks", {}).setdefault(kind, {})
        new: dict[Path, list[tuple[Item, list]]] = {}
        for i in there.values():
            first = marks[i.name][0] if i.name in marks else old[i.name].sha if i.name in old else None
            if i.sha != first and marks.get(i.name, [])[:2] != [first, i.sha] and not (
                    first is None and _checked_out(i, was.root, old)):
                new.setdefault(i.folder, []).append((i, [first, i.sha, _name(i.path, top(i.folder))]))
        listed = record.setdefault("repo_settings_changed", [])
        for folder, its in new.items():
            names = [shown(i.name, 200) for i, _ in its]
            if not holds.looked(kind, folder):
                holds.hold(kind, folder, look_at=its[0][0].path, names=names, run_id=record["run_id"],
                           why=f"a run changed settings that {agents.get(kind).label} loads from this repository")
            marks.update((i.name, mark) for i, mark in its)         # only now: a hold that failed is tried again
            record["repo_settings_root"] = ascii(str(was.root))
            listed += [n for n in names if n not in listed]
        if not marks:
            del record["repo_settings_marks"][kind]
    for key in ("repo_settings_marks", "repo_settings_changed"):
        if not record.get(key):
            record.pop(key, None)


def _changed_by(h: dict, its: list[Item], cwd: Path) -> list[Item]:
    """The files of `its` that the run of hold `h` changed and that are not as they were before it. All of them when the
    run's record is gone, cannot be read or says nothing."""
    try:
        rec = ledger.load_run(Paths(hub_dir()), h["run_id"])          # asks again while another program holds it
        if (at := beside.second(rec)) and os.path.realpath(at) == os.path.realpath(h["cwd"]):
            rec = beside.record(rec)
        marks = {n: m for n, m in rec["repo_settings_marks"][h["kind"]].items() if shown(n, 200) in h["names"]}
        root = Path(ast.literal_eval(rec["repo_settings_root"]))
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError, SyntaxError):
        return its
    if not marks:
        return its
    # the same file, under the name it had for that run, and in another checkout the one at the same place
    same = {m[2]: m[0] for m in marks.values()} if not os.path.isdir(h["cwd"]) or _same_repo(h["cwd"], cwd) else {}

    def changed(i: Item) -> bool:
        mark = marks.get(_name(i.path, root)) if root in i.path.parents else None
        return mark is not None and i.sha != mark[0] or i.name in same and i.sha != same[i.name]
    return [i for i in its if changed(i)]


# --- the question before a start ------------------------------------------------------------------------------------

def _flat(text: str) -> str:
    text = _LOGIN_IN_URL.sub(r"\1", text)
    if not text.isprintable():                          # else there is no such character, and nothing blank but spaces
        text = "".join(" " if c.isspace() else c for c in text if c.isspace() or not unicodedata.category(c).startswith("C"))
    return " ".join(text.split())


def _clean(text: str) -> str:
    first = redact_all if CODES.search(text) else redact           # `_flat` leaves the rest of a code
    return redact_all(_flat(first(text)))


def _cut(text: str, most: int) -> str:
    return text if len(text) <= most else text[:most - 1] + "…"


def shown(text: str, most: int = 60) -> str:
    """Text out of a repository, safe to print in one line and to keep in a record: a key in it is taken out, also one
    that only the option before it tells."""
    return _cut(_clean(text), most)


def shown_command(words: tuple[str, ...], most: int = 60) -> str:
    """As `shown`, for one of `in_words`. Between the words it is known where a value ends that has spaces, quotes or the
    like in it: what `shown` leaves of such a key is taken out too, as far as it can be told from the other words, and
    those stay as they are. The text may be longer than `most` by what stands for the keys, so that no word is cut off
    for them. The first word may be a whole line, and a word that a shell would read as more than one command is read as
    part of one, too."""
    program = re.split(r"[\\/]", words[0])[-1].lower().removesuffix(".exe")
    password_at = {("sshpass", "-p"): 2, ("docker", "login", "-p"): 3, ("podman", "login", "-p"): 3}
    at = next((n for way, n in password_at.items() if (program, *words[1:n]) == way), None)
    parts: list[tuple[str, str | None]] = []      # the words of one line; for one of a key also the start that is shown
    for i, (before, w) in enumerate(zip(("", *words), words)):
        n = None if not i or not _APART.search(w) or _MORE_TO_RUN.search(w) else 0 if i == at else _stays(before, w, program)
        if n is None:
            parts += ((x, None) for x in _flat(w).split())
            continue
        name = _flat(w[:n]).split()
        for k, x in enumerate(_flat(w).split()):
            start = name[k] if k < len(name) else ""
            parts.append((x, None if x == start else start))
    text = _clean(" ".join(words))
    if all(start is None for _, start in parts) or [x for x, _ in parts] != _flat(" ".join(words)).split():
        return _cut(text, most)
    starts: dict[str, list] = {}
    for x, start in parts:
        starts.setdefault(x, []).append(start)
    # a word that the filter itself can make out of another one ("[redacted]", a login taken out of an address) is left
    # alone, here and below: it need not be the one of the key
    of_key = {x: None if None in its else max(its, key=len) for x, its in starts.items()
              if "[redacted]" not in x and "://" not in x}
    others = tuple({x for x, start in parts if start is None})
    left, met, out, size = Counter(text.split()), Counter(), [], 0
    for x in text.split():
        start = of_key.get(x)
        if x in of_key and left[x] == len(starts[x]):             # none is missing, so they are in the same order
            start = starts[x][met[x]]
            met[x] += 1
        elif x not in starts and "://" not in x and "[redacted]" in x:
            rest = x.rpartition("[redacted]")[2]
            if "@" not in rest and not any(o.endswith(rest) for o in others):
                x = x.removesuffix(rest)                          # the end of a word of a key
        if start is not None:
            if not start and out and out[-1].endswith("[redacted]"):
                continue
            most += max(0, len(start + "[redacted]") - len(x))
            x = start + "[redacted]"
        out.append(x)
        size += len(x) + 1
        if size > most + 1:
            break
    return _cut(" ".join(out), most)


def _said(i: Item) -> str:
    if i.unclear:
        return f"{shown(i.name)} ({i.unclear})"
    runs = in_words(i.path)
    if runs is None:
        return f"{shown(i.name)} (" + ("rules for commands" if i.path.suffix == ".rules" else
                                       "ccx cannot read what it starts") + ")"
    more = f" and {len(runs) - 1} more" if len(runs) > 1 else ""
    return shown(i.name) + (f' (starts "{shown_command(runs[0])}"{more})' if runs else "")


def _says(its: list[Item]) -> str:
    left = len(its) - SHOWN
    return ", ".join(map(_said, its[:SHOWN])) + (f" and {left} more file{'s' * (left > 1)}" if left > 0 else "")


class Stop(NamedTuple):
    """Why an agent is not started."""
    why: str
    cause: str | None = None        # what the lines for the person begin with (a key of strings.json); None: their word is no help
    its: list[Item] = []            # what they look at
    record: str = ""                # ccx's own record that cannot be read


def others_in(kind: str, cwd: Path, commit: str) -> bool:
    """Does a run that begins from `commit` find other settings of agent `kind` than there are in the folder now, or can git not say?"""
    names = [f":(top,glob)**/{n}{end}" for n in agents.get(kind).repo_files for end in ("", "/**")]
    return bool(names) and git(cwd, "diff", "--quiet", "--no-ext-diff", "--no-textconv", commit, "--", *names).returncode != 0


def why_not(kind: str, cwd: Path, mode: str, loads: bool = True, note: bool = True) -> Stop | None:
    """Why agent `kind` is not to be started in `cwd`; None = go on. loads: whether this start reads the repository's
    settings at all (ccx leaves them out of Claude's and Codex's read runs). note: put it down for a person to look at; not
    when it is only asked who could do a job."""
    a = agents.get(kind)
    if not a.repo_files or not loads:
        return None
    its = items(kind, cwd)
    if not its:
        return None
    how = (f"To allow them as they are now: `ccx held . --kind {kind} --ok`, typed by a person in a terminal in "
           f"{shown(str(cwd), 300)}; a changed file asks again. Or give the work to another AI")
    wait = "not started, a person has to look first"
    ask = (mode == "read" or a.repo_files_always) and not a.repo_files_off
    closed = [i for i in its if i.unclear]
    does = (f"{a.label} takes programs to start and permissions from settings in a repository" if a.repo_files_always else
            f"{a.label} starts what settings in a repository name, in a read run too,")
    if ask and closed:
        return Stop(f"not started: {does} and ccx cannot look through them here: {_says(closed)}. Give the work to another AI")
    if holds.looked(kind, cwd):
        return None
    asked = False
    for h in holds.held_all(cwd, kind):
        if h["kind"] is None:
            return Stop(f"{wait}: {h['why']} ({h['look_at']}). {how}", "look_damaged", its, h["look_at"])
        if h["run_id"] and (which := _changed_by(h, its, cwd)):
            return Stop(f"{wait}: run {h['run_id']} changed settings that {a.label} loads from this repository, and no "
                        f"person has looked at them since: {_says(which)}. {how}", "look_changed", which)
        asked = asked or not h["run_id"] and h["cwd"] == str(Path(cwd).resolve()) \
            and h["names"] == sorted({shown(i.name, 200) for i in its})
    if not ask:
        return None
    why = f"{does} and has no option to leave them out"
    if note and not asked:                  # else a person may be looking at that very record now
        holds.hold(kind, cwd, look_at=its[0].path, names=[shown(i.name, 200) for i in its], why=why)
    return Stop(f"{wait}. {why}: {_says(its)}. {how}", "look_repo", its)


def for_the_person(kind: str, cwd: Path, stop: Stop, lang: str, first: bool = True) -> str | None:
    """`stop` as a few lines for the person, with the line to copy; None where typing it would not help. first: no
    attempt of this run was made before."""
    if not stop.cause:
        return None
    label, main = agents.get(kind).label, worktree_repo(cwd)
    # the main folder when it has the same files (a worktree may be gone by then), so that these are what is asked about
    folder = str(main if main and fingerprint(kind, main) == fingerprint(kind, cwd) else Path(cwd).resolve())
    tell = partial(say, lang=lang)
    # one spelling that cmd, PowerShell and a POSIX shell take alike; a folder with other characters is gone to first
    plain = re.fullmatch(r"[\w :\\/.,()+@~-]+", folder) and not folder.startswith("\\\\") and not folder.endswith("\\") \
        and (os.name == "nt" or "\\" not in folder)
    where = f'"{folder}"' if plain else "."
    files = _lines(stop.its, lang)
    return "\n".join([
        tell("look_title" if first else "look_title_next", agent=label), tell(stop.cause, agent=label, file=shown(stop.record, 300)),
        *(f"  {f}" for f in files[:SHOWN]), *([tell("look_more", n=len(files) - SHOWN)] if len(files) > SHOWN else []),
        tell("look_do") if plain else tell("look_do_in", folder=shown(folder, 300)),
        f"  ccx held {where} --kind {kind} --ok" + ("" if lang == current() else f" --lang {lang}"), tell("look_else")])


def notice(kind: str, cwd: Path) -> str | None:
    """The line a write run prints: which programs the repository's own settings name."""
    if not agents.get(kind).repo_files:
        return None
    code = not agents.get(kind).repo_files_always        # program files and .env: the others do not start by themselves what is in them
    its = [i for i in items(kind, cwd) if i.unclear or commands(i.path) != []
           and not (code and (i.path.suffix in CODE or i.path.name.startswith(".env")))]
    return f"{agents.get(kind).label} may start what this repository's own settings name: {_says(its)}" if its else None


# --- the person's own standing permissions --------------------------------------------------------------------------

LOOKS = frozenset("read read_file readfile read_many_files readmanyfiles view cat ls list list_dir listdir list_directory listfiles glob "
                  "grep grep_search search web_search websearch web_fetch webfetch fetch url think todo todowrite todo_write "
                  "todolist".split())

REFUSALS = ("deny", "ask", "reject", "block")          # a rule that says so allows nothing


def _standing(value, keys: list[str], cwd: Path):
    """The rules under `keys` ("permissions.allow"; `*`: only what is kept for this folder or one above it), as the tool each is for."""
    if not value:                            # nothing there, an empty list, or off
        return
    if keys and isinstance(value, dict):
        for k in ([k for k in value if Path(k) in (cwd, *cwd.parents)] if keys[0] == "*" else [keys[0]]):
            yield from _standing(value.get(k), keys[1:], cwd)
    elif not keys and isinstance(value, (list, tuple)):
        for v in value:
            yield from _standing(v, keys, cwd)
    elif not keys and isinstance(value, dict):
        if str(value.get("decision", "allow")).lower() not in REFUSALS:
            yield next((v for k in ("tool", "kind", "pattern") if isinstance(v := value.get(k), str)), "?")
    elif not keys and isinstance(value, str):
        yield value
    else:                                    # a switch that is on, or a shape ccx does not know: not "no rule"
        yield "?"


def opened(module: dict, mode: str, cwd: Path, started_with: list[str] | None = None) -> str | None:
    """Why this module is not started: the person once told that program to do things without asking ("always allow"), and
    that wins over what ccx asks for, even in a read-only run. Only the rules are looked at, and only the name of a tool is said. started_with: its
    arguments for `mode` as the person has them; with others than the module's own, no rule counts as harmless."""
    as_given = started_with is None or started_with == module["permissions"][mode]
    for own in module["own_rules"]:
        folder, _, name = own["file"].rpartition("/")
        moved = os.environ.get(own["moved_by"]) if own["moved_by"] else None
        file = Path(moved or os.path.expanduser(folder)) / name
        try:
            if not file.is_absolute():           # `~` too: not every program takes that for the home folder
                raise ValueError(f"{own['moved_by']} is not a full path")
            value = settings(file) if os.path.lexists(file) else None
        except (OSError, ValueError, RecursionError) as e:
            return (f"{module['name']} is not started: whether your own {own['file']} lets it do things unasked cannot be told "
                    f"({e if moved and not file.is_absolute() else type(e).__name__})")
        for key in own["keys"]:
            for rule in _standing(value, key.split("."), Path(cwd).resolve()):
                tool = re.split(r"[(:\s]", rule.strip(), maxsplit=1)[0].lower()
                if tool not in LOOKS and not (as_given and tool in own["harmless"].get(mode, ())):
                    changed = "" if as_given else f" (or your own [permissions.{module['name']}], with which ccx cannot tell that it is harmless)"
                    return (f"{module['name']} is not started: your own settings let it use {tool[:40] or '?'} without asking ({key} in "
                            f"{own['file']}), and that wins over the limits ccx gives it. Take that rule out{changed}, or give this to another AI")
    return None
