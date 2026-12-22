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

import re
from pathlib import Path

# before Claude Code 2.1.317 `Read(*)` meant the same as `Read`
_BARE = re.compile(r"(?<![^\s,])(?:Read|Grep|Glob|Edit|Write|NotebookEdit)(?:\(\*\*?\))?(?=[\s,]|$)")


def wanted(cfg: dict) -> bool:
    return (cfg.get("claude_subagent") or {}).get("stay_in_folder", False) is True


def also_read(cfg: dict) -> list[str]:
    """[claude_subagent] also_read: folders outside the repository that stay readable, as Claude's Read rules."""
    raw = (cfg.get("claude_subagent") or {}).get("also_read") or []
    if not isinstance(raw, list) or any(not isinstance(x, str) for x in raw):
        raise ValueError("[claude_subagent] also_read must be a list of folders")
    rules = []
    for x in raw:
        folder = Path(x).expanduser()
        if not folder.is_absolute() or not _rule(folder):
            raise ValueError(f"[claude_subagent] also_read: {x!r} must be a full path without round brackets or *")
        rules.append(_rule(folder))
    return rules


def _rule(folder: Path) -> str:
    """Claude's rule for reading everything in the folder; "" when its name has a character the rule cannot hold."""
    path = folder.as_posix().rstrip("/")
    if re.search(r"[()*]", path):
        return ""
    return f"Read({'//' + path[0].lower() + path[2:] if path[1:3] == ':/' else '/' + path}/**)"


def narrow(allowed: str, cfg: dict) -> str:
    """The value of --allowed-tools without the bare file tools, with a rule for your skills (a skill's text sends Claude
    to files beside it) and the also_read rules."""
    from .config import claude_home
    kept = re.sub(r"\s+", " ", _BARE.sub(" ", allowed)).strip(" ,")
    return " ".join(x for x in (kept, _rule(claude_home() / "skills"), *also_read(cfg)) if x)
