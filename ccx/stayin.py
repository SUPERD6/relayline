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
import sys
from pathlib import Path

from . import repofiles
from .agents import claude, claude_start
from .config import claude_home
from .gitpaths import canonical
from .holds import is_repo
from .readguard import parse_version

_TOOLS = ("Read", "Grep", "Glob", "Edit", "Write", "NotebookEdit")
# before Claude Code 2.1.317 `Read(*)` meant the same as `Read`
BARE = {f"{t}{end}" for t in _TOOLS for end in ("", "()", "(*)", "(**)")}
ALLOWED = ("--allowed-tools", "--allowedTools")
BLOCKS_WRITES = (2, 1, 314)       # the first Claude Code with blockWritesOutsideWorkingDirectories


def wanted(cfg: dict) -> bool:
    return (cfg.get("claude_subagent") or {}).get("stay_in_folder", False) is True


def check(cfg: dict) -> None:
    """Raise for a setting it cannot take, before anything is on record: one written wrong is never taken as off."""
    if not isinstance((cfg.get("claude_subagent") or {}).get("stay_in_folder", False), bool):
        raise ValueError("[claude_subagent] stay_in_folder must be true or false")
    if wanted(cfg):
        also_read(cfg)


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
    """Claude's rule for reading what is in the folder (inside="": one file); "" for a path no rule can say."""
    path = Path(path).as_posix().rstrip("/")
    if re.search(r"[()\[\]*?!]", path) or path.startswith("//"):          # a network share, or what rules give a meaning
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
    rules = [x for x in (*(k for k in kept if not _bare(k)), *more) if x]
    perm[:] = [*rest, *(["--allowed-tools", " ".join(rules)] if rules else [])]


def top_of(here: Path) -> Path | None:
    """The top of the repository `here` is in, when that is above it. Looked for on the disk, not asked of git, whose
    answer a repository's own settings and the environment can change. None for your home folder and what is above it:
    a home kept in git is not one task's repository."""
    home = Path.home().resolve()
    for d in (here, *here.parents):
        if is_repo(d / ".git"):
            return None if d == here or d == home or d in home.parents else d
    return None


def _bare(rule: str) -> bool:
    return re.sub(r"\s", "", rule) in BARE


def _opens(rule: str) -> bool:
    """Whether an allow rule may let a file tool out of the folder. When in doubt, yes."""
    name, _, spec = re.sub(r"\s", "", rule).partition("(")
    return name in (*_TOOLS, "*") and (not spec or _bare(rule) or spec[0] in "/~\\" or ".." in spec or spec[1:2] == ":")


def _said(rules: list[str]) -> str:
    """Up to three of them, in one line that can be printed anywhere."""
    text = ", ".join(x[:80] for x in rules[:3]) + (f" and {len(rules) - 3} more" if len(rules) > 3 else "")
    return "".join(c if c.isprintable() else " " for c in text)


OWN, REPO = "your Claude settings", "the repository's Claude settings"
UNREAD = object()          # a settings file that is there and ccx cannot read


def opened_by(perm: list[str], found: list[tuple[str, object]]) -> list[str]:
    """What else opens more than the folder: perm itself (before `narrow`) and the settings in `found` (whose they are,
    what they hold or UNREAD). A repository's own words are not repeated. Not looked at: an organization's managed
    settings, your own hooks, and skills, which can approve a tool too."""
    out, values = [], []
    for i, x in enumerate(perm):
        flag, _, joined = x.partition("=")
        if flag in ALLOWED:
            values += [joined]
            for more in perm[i + 1:]:
                if more.startswith("-"):
                    break
                values.append(more)
        elif flag == "--add-dir":
            out.append("your permissions add folders with --add-dir")
    if named := [r for v in values for r in _split(v) if not _bare(r) and _opens(r)]:
        out.append(f"your permissions allow {_said(named)}")
    for who, data in found:
        if data is UNREAD:
            out.append(f"{who} could not be read")
            continue
        data = data if isinstance(data, dict) else {}
        rules = data.get("permissions")
        rules = rules if isinstance(rules, dict) else {}
        allow, more = ([x for x in v if isinstance(x, str)] if isinstance(v := rules.get(k), list) else []
                       for k in ("allow", "additionalDirectories"))
        if allow := [x for x in allow if _opens(x)]:
            out.append(f"{who} allow {'more than the folder' if who == REPO else _said(allow)}")
        if more:
            out.append(f"{who} count {'other folders' if who == REPO else _said(more)} as inside")
        if rules.get("defaultMode") in ("auto", "bypassPermissions") and not any(a.startswith("--permission-mode") for a in perm):
            out.append(f"{who} set the mode {rules['defaultMode']}")
        if who == REPO and data.get("hooks"):
            out.append(f"{who} have hooks, which can approve a tool")
    return list(dict.fromkeys(out))


def holds(perm: list[str], version: tuple[int, ...] | None, opened: list[str] = ()) -> str:
    """What run.json says of it: "on", "partly: " or "off: " with what it does not hold here. `opened`: opened_by."""
    skips = "--dangerously-skip-permissions" in perm or any("bypassPermissions" in a for a in perm) or \
        re.search(r"--permission-mode[ =]auto\b", " ".join(perm))
    not_held = ["reading: your permissions let such questions through"] if skips else []
    no_block = ""
    if any(x.split("=")[0] == "--settings" for x in perm):
        no_block = "your permissions pass --settings themselves"
    elif version is None or version < BLOCKS_WRITES:
        no_block = f"needs {'.'.join(map(str, BLOCKS_WRITES))}, this is {'.'.join(map(str, version)) if version else 'an unknown version'}"
    if no_block:
        not_held.append(f"writing by Claude Code's own block: {no_block}")
    if opened:
        not_held.append(f"what is opened elsewhere: {'; '.join(opened)}")
    if not not_held:
        return "on"
    return ("off" if skips and no_block else "partly") + ": it does not hold " + "; ".join(not_held)


def start(perm: list[str], cfg: dict, cwd: Path, files: list[Path], repo_settings: bool = True) -> tuple[str, dict]:
    """Takes the bare file tools out of perm, leaving `files` readable; (what run.json says, what the start of Claude
    needs). repo_settings: this start loads the repository's own."""
    here = canonical(cwd)
    top = top_of(here)                 # a task in a part of a repository: all of it is inside
    found = []
    try:
        found.append(("CCX_CLAUDE_SETTINGS", claude.extra_settings()))
    except (OSError, ValueError):      # the start itself says it
        pass
    places = [(OWN, claude_home() / "settings.json")]
    if repo_settings:
        up = [here, *(d for d in here.parents if top and (d == top or top in d.parents))]       # every folder to the top
        places += [(REPO, d / ".claude" / n) for d in up for n in ("settings.json", "settings.local.json")]
    for who, path in places:
        if os.path.lexists(path):
            try:
                found.append((who, repofiles.settings(path)))
            except (OSError, ValueError, RecursionError):
                found.append((who, UNREAD))
    opened = opened_by(perm, found)
    narrow(perm, cfg, files)
    return holds(perm, parse_version(claude_start._claude_version()), opened), {"stay_in": (top,) if top else ()}


def begin(record: dict, cfg: dict, to: str, cli: str, perm: list[str], cwd: Path, files: list[Path], loads_repo) -> dict:
    """One attempt of a run: `start` when the setting is on and Claude runs it, and the record says what came of it, a
    warning too when it does not hold in full. The arguments its start gets. loads_repo(perm): see `start`."""
    more: dict = {}
    if cli == "claude" and wanted(cfg):
        record["stay_in_folder"], more = start(perm, cfg, cwd, files, loads_repo(perm))
        record["stay_in_folder_inside"] = [str(x) for x in (cwd, *more["stay_in"])]
        warn = record["stay_in_folder"] not in ("on", record.get("stay_in_folder_warned"))
        if warn:
            record["stay_in_folder_warned"] = record["stay_in_folder"]
    elif "stay_in_folder" in record:           # Claude had it, another agent goes on
        record["stay_in_folder"] = f"off: {to} went on, and this setting is only for Claude"
        warn = bool(record.pop("stay_in_folder_inside", None))
    else:
        return more
    if warn:
        print(f"ccx: warning: [claude_subagent] stay_in_folder is {record['stay_in_folder']}", file=sys.stderr, flush=True)
    return more
