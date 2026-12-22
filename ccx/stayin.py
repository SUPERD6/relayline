"""[claude_subagent] stay_in_folder: a Claude sub-agent's file tools keep to the task's repository.

By default ccx pre-approves Claude's file tools by their bare names, and a bare name covers every path you can open,
your keys and other projects too (code.claude.com/docs/en/permissions, "Allow a file tool outside the working
directories"). On: the names are left out of --allowed-tools, so a path outside is a question nobody answers, which a
`-p` run counts as no; inside nothing changes, reads need no approval there and the write mode accepts edits. Claude
Code's own `blockWritesOutsideWorkingDirectories` is set as well: it holds whatever your settings allow.

Not a sandbox: a program Claude starts (`python x.py`, `npm test`) does what you can do.

Its twin `blockReadsOutsideWorkingDirectories` is left alone: with it Claude Code also refuses every command it cannot
trace, inside the folder too (`python -c`, a here-document, `node -e`, `cd tests && pytest`; measured with 2.1.355)."""
from __future__ import annotations

import os
import re
from pathlib import Path

_TOOLS = ("Read", "Grep", "Glob", "Edit", "Write", "NotebookEdit")
# before Claude Code 2.1.317 `Read(*)` meant the same as `Read`
BARE = {f"{t}{end}" for t in _TOOLS for end in ("", "(*)", "(**)")}
ALLOWED = ("--allowed-tools", "--allowedTools")
OPEN = ("bypassPermissions", "auto")      # the permission modes that do not leave a path outside unanswered
BLOCKS_WRITES = (2, 1, 314)       # the first Claude Code with blockWritesOutsideWorkingDirectories


def wanted(cfg: dict) -> bool:
    return (cfg.get("claude_subagent") or {}).get("stay_in_folder", False) is True


def also_read(cfg: dict) -> list[str]:
    """[claude_subagent] also_read: folders outside the repository that stay readable, as Claude's Read rules."""
    raw = (cfg.get("claude_subagent") or {}).get("also_read") or []
    if not isinstance(raw, list) or any(not isinstance(x, str) for x in raw):
        raise ValueError("[claude_subagent] also_read must be a list of folders")
    rules = []
    for x in raw:
        folder = os.path.expanduser(x)
        if not os.path.isabs(folder) or not (rule := _rule(folder)):
            raise ValueError(f"[claude_subagent] also_read: {x!r} must be a full path on this computer, without any of ()[]*?!")
        rules.append(rule)
    return rules


def _rule(path: str, inside: str = "/**") -> str:
    """Claude's rule for reading what is in the folder (inside="": one file); "" for a path no rule can say: a network
    share, or a name with a character that rules give a meaning."""
    path = Path(path).as_posix().rstrip("/")
    if re.search(r"[()\[\]*?!]", path) or path.startswith("//"):
        return ""
    return f"Read({'//' + path[0].lower() + path[2:] if path[1:2] == ':' else '/' + path}{inside})"


def _split(value: str) -> list[str]:
    """The rules in a value of --allowed-tools: apart at spaces and commas, not at those inside brackets. Like Claude
    Code it does not count brackets, the first `)` closes: a name it would read as bare is taken out here too."""
    out, inside = [""], False
    for ch in value:
        if not inside and ch in " \t\r\n,":
            out.append("")
            continue
        out[-1] += ch
        inside = ch != ")" and (inside or ch == "(")
    return [x for x in out if x]


def narrow(perm: list[str], cfg: dict, files: list[Path]) -> None:
    """Take the bare file tools out of every --allowed-tools in perm (the flag takes several values, and may come
    twice). Rules for your skills (a skill's text sends Claude to files beside it), for `files` (what ccx itself tells
    the sub-agent to read) and for also_read go in."""
    from .config import claude_home
    kept, rest, i = [], [], 0
    while i < len(perm):
        flag, _, joined = perm[i].partition("=")
        if flag not in ALLOWED:
            rest.append(perm[i])
            i += 1
            continue
        kept += _split(joined)
        i += 1
        while i < len(perm) and not perm[i].startswith("-"):
            kept += _split(perm[i])
            i += 1
    more = [_rule(str(claude_home() / "skills")), *(_rule(str(f), "") for f in files), *also_read(cfg)]
    rules = [x for x in (*(k for k in kept if k not in BARE), *more) if x]
    perm[:] = [*rest, *(["--allowed-tools", " ".join(rules)] if rules else [])]


def holds(perm: list[str], version: tuple[int, ...] | None) -> str:
    """What run.json says of it: "on", with what it does not hold here."""
    not_held = []
    if "--dangerously-skip-permissions" in perm or \
            any(a.partition("=")[2] in OPEN or a in OPEN and perm[i - 1] == "--permission-mode" for i, a in enumerate(perm)):
        not_held.append("reading: your permissions let every question through")
    if "--settings" in perm:
        not_held.append("writing by Claude Code's own block: your permissions pass --settings themselves")
    elif version is None or version < BLOCKS_WRITES:
        not_held.append(f"writing by Claude Code's own block: needs {'.'.join(map(str, BLOCKS_WRITES))}, "
                        f"this is {'.'.join(map(str, version)) if version else 'an unknown version'}")
    return "on" + (", without " + "; ".join(not_held) if not_held else "")
