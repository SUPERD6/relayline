"""Which working tree a conversation's unfinished work was in, for a command that acts on the answer (`ccx run
--carry-on`): starting a second AI in the wrong folder leaves the half-done work where it is and does it again
elsewhere. The rule is short because reading a shell command never tells everything: every command that may change
something, and every file changed, since the last turn that was finished, must have been in one tree and name nothing in
another repository. Anything else, and any place that cannot be told, makes the whole answer "not known", and the person
says where. The notice at a session's start (ccx/takeover.py) only offers, so it says a hint less in such a case.

What stays unseen: a command that changes files elsewhere without its words saying so, a plain folder (no repository)
named by a path, a place written without a slash, what a sub-agent did beyond what it was told, and tools other than
those a reader takes for work. So the next AI is given the last commands (`commands`) and told to look where they ran
before it changes anything (ccx/commands/carry_on.py)."""
from __future__ import annotations

import os
import re
import tempfile
import time
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

from . import shelltext
from . import takeover as tk

FIND_S = 60.0                   # a person waits for it, and it looks through every session file once
_WORD = r"""((?:"[^"\n]*"|'[^'\n]*'|\\[ ]|[^\s"'`;&|()<>])+)"""      # one word as a shell takes it, quotes in it too
_CD = re.compile(r"(?<![\w./\\$-])(?:cd|chdir|pushd|Set-Location|Push-Location)"
                 r"(?:\s+(?:/d\s+|-(?:Literal)?Path\s+)?(?!=)" + _WORD + r")?(?![\w.-])", re.I)
_BACK = re.compile(r"(?<![\w./\\$-])(?:popd|Pop-Location)(?![\w.-])", re.I)
_IN = re.compile(r"""(?:\b(?:git|g?make|ninja|tar)\b[^\n;&|]*?\s-C|--(?:prefix|cwd|directory|work-tree|git-dir)"""
                 r"""|\b(?:workdir|cwd)["']?\s*:)[ =]*""" + _WORD)
_QUOTED = re.compile(r""""([^"\n]+)"|'([^'\n]+)'""")
_BARE = re.compile(r"""(?:\\ |[^\s"'`;&|()<>,=，。；：、！？（）“”])+""")
_HOME = re.compile(r"^(?:~|\$HOME|\$\{HOME\}|\$env:USERPROFILE|%USERPROFILE%)(?=$|[\\/])", re.I)
_TEMP = re.compile(r"^(?:\$(?:TMPDIR|TEMP|TMP)|\$\{(?:TMPDIR|TEMP|TMP)\}|(?i:\$env:(?:TEMP|TMP)|%(?:TEMP|TMP)%))(?=$|[\\/])")
_SETS = re.compile(r"(?<![\w$.-])(?:(?i:HOME)|TMPDIR|TEMP|TMP)=|(?i:\$env:(?:TEMP|TMP|USERPROFILE)\s*=|"
                   r"\bset\s+\"?(?:TEMP|TMP|USERPROFILE)=)")
_TOP = re.compile(r"\$\(git rev-parse --show-toplevel\)|`git rev-parse --show-toplevel`")
_PWD = re.compile(r"\$\(pwd\)|`pwd`|\$PWD\b|\$\{PWD\}")
# what a tool keeps for itself, named by a variable: no place of work
_OWN = re.compile(r"\$(?:env:)?\{?(?:NVM_DIR|PYENV_ROOT|CONDA_PREFIX|VIRTUAL_ENV|(?:LOCAL)?APPDATA)\}?"
                  r"(?=[\\/])", re.I)
_TOOLS = (".nvm", ".pyenv", ".rbenv", ".asdf", ".cargo", ".rustup", ".volta", ".sdkman", ".oh-my-zsh", ".linuxbrew")
_PROSE = re.compile(r"(?:[A-Za-z]:|~|\.\.)?[\\/][\w./\\~-]+", re.A)
# commands that only look, however they are put together. P: a sed script that only prints lines
_LOOKS = re.compile(r"""\s*(?:(?:cat|head|tail|ls|dir|pwd|wc|stat|file|du|which|type|echo|true|rg|e?grep|cut|tr|jq
    |cd|Set-Location|Get-Content|gc|Get-ChildItem|gci|Select-String|Select-Object|Sort-Object|Measure-Object|Test-Path
    |Get-Item|Get-Location|Resolve-Path|Out-String)(?=\s|$)
    |sort(?=\s|$)(?!.*\s-\w*o|.*\s--o)|uniq(?=\s*$|\s+-\w+\s*$)|sed\s+-n\s+P(?=\s|$)(?!.*\s-)
    |find(?=\s|$)(?!.*\s-(?:exec|ok|delete|fprint|fls))
    |git\s+(?:--no-pager\s+|-C\s+\S+\s+)*(?:status|log|diff|show|blame|ls-files|rev-parse|grep)(?=\s|$)(?!.*\s--output)
    |$)""", re.X | re.I)
_PRINTS = re.compile(r"""(["']?)(?<![\w,])\d+(?:,(?:\d+|\$))?p\1(?=\s|$)""")


class _Unknown(Exception):
    """One of the places cannot be told."""


def stands(tool: str, f: Path, cwd: Path) -> tuple[dict | None, bool | None, Path | None]:
    """(where the last turn in this session file stands, as `takeover.Reader.read` has it but from the whole file;
    whether its unfinished work was in the working tree of `cwd`; the tree that was in). None for what cannot be told:
    no reader for the tool, not its format, a file that cannot be read, one that does not say where it was, or work in
    several trees."""
    rd, folders = dict(tk.readers(tool, own=True)).get(tool), tk.scope(cwd) or [Path(cwd).resolve()]
    _top.cache_clear()
    try:
        st = _whole(rd, f) if rd and rd.state else None
        if not st or not st["marks"]:
            return None, None, None
    except Exception:  # noqa: BLE001 - not known is an answer here
        return None, None, None
    try:
        at = _tree(rd, f, st, folders)
    except Exception:  # noqa: BLE001 - the same
        at = None
    return st, tk._same(at, folders[-1]) if at else None, at


def _whole(rd: tk.Reader, f: Path) -> dict:
    """The last turn with nothing of it left out, however long it was."""
    def upto(end: int) -> tuple[dict, None]:
        def lines():
            with open(f, "rb") as fh:
                while fh.tell() < end and (line := fh.readline()):
                    yield line.decode("utf-8", "replace")
        return rd.state(lines()), None
    with open(f, "rb") as fh:                           # `blank`: the glance at the end alone settles nothing
        return tk.last_turn(fh, f.stat().st_size, float("inf"), lambda _: tk.blank(), upto,
                            settle=rd.settle and (lambda st: rd.settle(f, st, float("inf"))))


def likely(tool: str, f: Path, cwd: Path, st: dict | None, n: int = 2) -> list[Path]:
    """For when `stands` cannot tell: the trees most of what it did was in, as far as that can be seen, the one of
    `cwd` first when it is among them. The person picks; nothing is started on this."""
    rd, folders, score = dict(tk.readers(tool, own=True)).get(tool), tk.scope(cwd) or [Path(cwd).resolve()], {}
    try:
        _tree(rd, f, st, folders, score)
    except Exception:  # noqa: BLE001 - what was seen until then
        pass
    return sorted(reversed(score), key=lambda x: (not tk._same(x, folders[-1]), -score[x]))[:n]


def _tree(rd: tk.Reader, f: Path, st: dict, folders: list[Path], score: dict | None = None) -> Path | None:
    """The one tree everything it did was in; `_Unknown` when there is no such one. With `score` nothing is given and
    nothing stops it: each tree it seems to have been at work in is counted there."""
    here, turns = folders[-1], [*st["past"], st]
    if "opened" not in st:
        # how the readers write a place: from the folder the turn began in, else from the one the session was opened in
        opened = None if any(not t["base"] and any(not s for s, _, _ in t["ran"]) for t in turns) else tk._folder(st["cwd"])
        st["opened"] = opened or next((tk._folder(o) for g, _, _, _, o in rd.find(
            folders, time.monotonic() + FIND_S, frozenset(), tk.above(folders), every=True) if tk._same(Path(g), f)), None)
    opened = st["opened"]
    if not opened:
        raise _Unknown("not said where it was opened")

    def fail(why: str) -> None:
        if score is None:
            raise _Unknown(why)

    def top(d: Path | None, command: bool = True) -> Path | None:
        """The tree a folder is in; None for one that says nothing: the temp folder, a tool's own (`_scratch`)."""
        if not d:
            return fail("a folder only the shell knows")
        if not d.is_dir():                  # gone, or not what was meant. A note's folder in the temp folder is no loss
            return fail("a folder that is not there") if command or not tk._scratch(d, opened) else None
        x = _top(d)
        if tk._repo(x):
            return x                        # also in the temp folder: a worktree or a copy may well be there
        if tk._scratch(d, opened):
            return None
        # a folder that is no repository goes with all below it that is none either
        return here if not tk._repo(here) and tk._within(d, here) else x

    def trees(said: str, first: Path | None, shell: bool) -> list[Path | None]:
        if _SETS.search(said):
            fail("a home or temp folder of its own")    # `TMP=$(mktemp -d); cd "$TMP"`: not the folder it usually is
            return []
        said = said.replace('\\"', '"')
        stood = _stood(said, first, fail) if shell else [first]
        out = [top(x) for x in stood]
        other = [x for x in _named(said, stood, shell, fail) if not any(tk._same(x, y) for y in out if y)]
        other = [x for x in other if not _tools_own(x, here)]
        if other:
            fail("it names another repository")         # worked on, or only read, not told
        return [*out, *other]

    def was_in(found: list[Path | None], weight: int = 1) -> None:
        was.extend(x for x in found if x)
        for x in {os.path.normcase(x): x for x in found if x}.values() if score is not None else ():
            score[x] = score.pop(x, 0) + weight         # the last one named stands last

    was, did, looked = [], False, []
    for t in turns:
        if t["gap"]:
            fail("more files than are noted")
        base = tk._folder(t["base"] or ".", str(opened)) or opened
        for x in t["files"]:
            was_in([top(tk._folder(os.path.dirname(x) or ".", str(base)), False)], 3)
        did |= bool(t["files"])
        for start, said, shell in dict.fromkeys(t["ran"]):
            if said is None:
                fail("a tool that does not say where")
                continue
            first = tk._folder(start or ".", str(base))
            said = shelltext.filled(_plain(said)) if shell else _plain(said)
            said = _PWD.sub(".", _TOP.sub(lambda _: str(_top(first)) if first else ".", said))  # noqa: B023
            if shell and said.strip() and _only_looks(said):
                looked.append((said, first))
                continue
            did = True
            was_in(trees(said, first, shell))
    if not did:                             # it changed nothing: where it looked. No sign at all is no answer
        if st["work"] and not looked:       # work a reader saw without seeing where
            fail("work that does not say where")
        for said, first in looked:
            was_in(trees(said, first, True))
        for t in turns:
            base = tk._folder(t["base"] or ".", str(opened)) or opened
            was_in([top(tk._folder(x or ".", str(base))) for x in dict.fromkeys(t["dirs"])])
    if not was:
        fail("nothing says where")
    if not all(tk._same(x, was[0]) for x in was):
        fail("several folders")
    return was[0] if was else None


@lru_cache(maxsize=None)
def _top(d: Path) -> Path:
    return (tk.scope(d) or [d])[-1]


def _tools_own(top: Path, here: Path) -> bool:
    """A repository some tool is installed in (`~/.nvm`, Homebrew), not a worktree of this project."""
    home = Path.home().resolve()
    first = top.relative_to(home).parts[:1] if tk._within(top, home) else ()
    own = bool(first) and first[0] in _TOOLS or top.name == ".linuxbrew" or str(top) in ("/opt/homebrew", "/usr/local")
    return own and not tk._same(tk._main_tree(top), tk._main_tree(here))


def _spelt(word: str) -> str:
    """With the home and the temp folder written out."""
    return _TEMP.sub(lambda _: tempfile.gettempdir(), _HOME.sub(lambda _: str(Path.home()), word))


def _path(word: str, base: Path) -> Path | None:
    """A place as a command writes it; None when only the shell could tell (a variable, a pattern)."""
    word = _spelt(re.sub(r"[\"']", "", word).replace("\\ ", " "))
    if os.name == "nt":                                 # as Git Bash writes them: /d/x, /tmp/x
        word = re.sub(r"^/([A-Za-z])(?=/|$)", r"\1:/", word)
        word = re.sub(r"^/tmp(?=/|$)", lambda _: tempfile.gettempdir(), word)
        if re.match(r"[\\/]{2}", word):                 # a computer's name, which must not be asked for
            return None
    return None if re.search(r"[$%*?`]|^~|^-", word) else tk._folder(word, str(base))


def _stood(said: str, first: Path | None, fail: Callable[[str], None]) -> list[Path | None]:
    """The folders a command stood in, one after the other. One that begins with `cd` did nothing where it began."""
    if _BACK.search(said):
        fail("popd")
    out, at = [first], first
    for i, m in enumerate(_CD.finditer(said)):
        at = _path(m[1], at) if at and m[1] else None
        out = [at] if not i and not said[:m.start()].strip() else [*out, at]
    return out


def _named(said: str, stood: list[Path | None], shell: bool, fail: Callable[[str], None]) -> list[Path]:
    """The repositories a command (or, not `shell`, what a sub-agent was told) names something in by a path; `fail`
    when it names a place only the shell knows."""
    going = [m[1] for m in _IN.finditer(said)]
    words = [m[0] for m in re.finditer(_WORD, said)] + [a or b for a, b in _QUOTED.findall(said)] + _BARE.findall(said)
    words = [x for x in words if "/" in x or "\\" in x] + ([] if shell else _PROSE.findall(said))
    out = {}
    for w in dict.fromkeys((*going, *words)):
        bare = w.replace('"', "").replace("'", "")
        if _OWN.match(bare) and w not in going:
            continue
        if os.name == "nt" and re.match(r"\\\\\w", bare):         # \\server\share
            fail("another computer")
            continue
        for base in dict.fromkeys(x for x in stood if x):
            d = _path(w, base)
            if w in going and not (d and d.is_dir()):
                fail("a folder that is not there" if d else "a folder only the shell knows")
            if d is None:                               # `../wt/*.py`, `$DIR/a.py`: as far as it can be told
                known = re.split(r"[^\\/\s]*[$%*?`]", _spelt(bare), maxsplit=1)[0]
                if not known.strip() and re.match(r"\$(?:\{?\w+\}?|\{\w+[%#][^}]*\}|env:\w+)[\\/]", bare):
                    fail("a variable")
                d = _path(known, base) if known.strip() else None
                if d and re.match(r"\.\.(?![^\\/])", bare) and not tk._within(d, _top(base)):
                    fail("a pattern")                   # `../*/a.py`
            if not d or not d.name:
                continue
            at = _path(os.path.dirname(bare), base) if os.path.dirname(bare) else None      # a link in here, wherever it
            for x in {_top(at / d.name) if at else _top(d), _top(d) if d.is_dir() else None,  # leads: .venv/bin/python
                      _top(d.with_name(d.name.rstrip(".:!?") or d.name))} - {None}:   # a sentence's full stop is not its
                if tk._repo(x):
                    out[os.path.normcase(x)] = x
    return list(out.values())


def _only_looks(said: str) -> bool:
    """A command that can change nothing, wherever it was: it is no sign of where the work is. `cd` alone is: the next
    command may be there."""
    if re.search(r"""\$\(|`|<\(|<<|\\["']""", said):
        return False
    said = re.sub(r""""[^"\n]*"|'[^'\n]*'""", "Q", _PRINTS.sub("P", said))
    said = re.sub(r"(?:[12&]?>|2>>)\s*(?:/dev/null|\$null|&[12])", "", said)
    parts = [x for x in re.split(r"[\n;|&]+", said) if x.strip()]
    return not re.search("[>\"']", said) and all(_LOOKS.match(x) for x in parts) and \
        any(not re.match(r"\s*(?:cd|Set-Location)\b", x, re.I) for x in parts)


def commands(st: dict) -> list[tuple[str, str]]:
    """(the folder it began in, the command) of what it ran since a turn was finished, and what it told sub-agents, each
    once, for the next AI to see where the work was; those that only look when there are no others. Nothing is
    masked or cut here."""
    out, looks = {}, {}
    for t in (*st["past"], st):
        for start, said, shell in t["ran"]:
            if said and (line := " ".join(_plain(said).split())):
                at = start or t["base"] or "the folder it was opened in"
                line = at, ("" if shell else "told a sub-agent: ") + line
                to = looks if shell and _only_looks(_plain(said)) else out
                to.pop(line, None)                      # said again: where it was said last
                to[line] = True
    return list(out or looks)


def _plain(said: str) -> str:
    """The command itself, out of the arguments a tool call wraps it in."""
    args = tk.parse_line(said) if said.lstrip().startswith("{") else None
    if not isinstance(args, dict):
        return said
    cmd = args.get("cmd") or args.get("command")
    if not isinstance(cmd, (str, list)) or not cmd:
        cmd = "\n".join(x if isinstance(x, str) else " ".join(map(str, x)) for x in args.values()
                        if isinstance(x, (str, list)))
    elif isinstance(cmd, list):                         # ["bash", "-lc", "cd x && make"], ["git", "-C", "x", ...]
        cmd = str(cmd[-1]) if len(cmd) > 1 and re.fullmatch(r"-\w*c|/c|-Command", str(cmd[-2]), re.I) else \
            " ".join(f'"{x}"' if re.search(r"\s", str(x)) else str(x) for x in cmd)
    return cmd
