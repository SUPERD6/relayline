"""What a handoff file looks like: its first line, its order among the others, which ones an assistant was shown, its list
items, which headings come first, and the line to paste for its reader. ccx/project.py writes and shows handoffs,
ccx/handoff_items.py compares their items."""
from __future__ import annotations

import re
from pathlib import Path

from . import tailread

_HEAD = re.compile(r"<!-- ccx:handoff from=(\S+) to=(\S+) ts=(\S+) -->")
# sections a new lead needs to start; finished "- [x]" items are left out
HANDOFF_KEEP = ("next", "stopped", "open question", "key file", "note", "rule", "todo", "to-do",
                "接下来", "下一步", "待办", "停在", "未解决", "问题", "关键文件", "注意", "规则",
                "未决定", "待决定", "undecided", "open decision", "pending decision")   # not yet decided: still open

# What was decided and what must still be obeyed: shown first and kept out of the length cut (a long handoff used
# to lose its "Decisions" section entirely). English words match whole words, so "disagreed" is not "agreed".
_FIRST_EN = re.compile(r"\b(?:decisions?|constraints?|must[- ]keep|agreed)\b", re.I)
_FIRST_ZH = ("决定", "约定", "约束", "必须保留", "已定")
# one list item per line: "- x", "* x", "+ x", "1. x", "1) x", "1、x" (also used to number the items, #1258)
HANDOFF_BULLET = re.compile(r"^(\s*)(?:[-*+]\s+|\d{1,3}(?:[.)]\s+|[、．]\s*))(.*\S)\s*$")


def _order(f: Path) -> tuple[str, int]:
    """Time order of handoff files: name, then the -2, -3 ... of a second handoff in the same second."""
    m = re.match(r"(.*?)(?:-(\d+))?$", f.stem)
    return m.group(1), int(m.group(2) or 1)


def _seen(root: Path, strict: bool = False) -> dict:
    """What each tool was shown: {tool: [file names]}. A damaged file, or one that cannot be read now, counts as nothing
    shown (said again, never lost). `strict`, for writing it back: raise on the latter, whose content is still good (a
    damaged one is kept beside the new one, tailread.save_json)."""
    try:
        return tailread.read_json(root / ".ccx" / "handoff.seen.json")
    except OSError:
        if strict:
            raise
        return {}


def is_first_heading(heading: str) -> bool:
    """A "## " heading of a decision / constraint / must-keep section; "not decided yet" ones are open questions."""
    low = heading.lower()
    if any(k in low for k in HANDOFF_KEEP[-5:]):
        return False
    return bool(_FIRST_EN.search(heading)) or any(k in heading for k in _FIRST_ZH)


FRESH_PROMPT = "Continue the work described in the handoff at {file} (it was shown at start-up). "\
               "Say first in one line how far it got and what is next."
# a tool with no session-start hook from ccx (dsh, gemini) does not see the handoff when it starts: it is told to read it
READ_PROMPT = "Read the handoff at {file}, say in one line how far it got and what is next, and continue the work it describes."
# what whoever goes on with a handoff is asked to do before anything else: the person sees at once whether it was understood
SAY_FIRST = "Before you go on with this work, say in one line how far it got and what is next."


class _StartHooked(tuple):
    """`to in SHOWN_AT_START`: a tool whose adapter has a session-start hook (ccx sync installs `ccx mem delta`
    there), or "any"; read when asked, so a tool added later counts (#1199 step 4)."""

    def __contains__(self, to) -> bool:
        from .agents import NAMES, get
        return to == "any" or (to in NAMES and bool(get(to).start_hook))


SHOWN_AT_START = _StartHooked()


def paste_line(to: str, file: str) -> str:
    """The one line to give the incoming lead `to` about the handoff `file` (relative to the project)."""
    return (FRESH_PROMPT if to in SHOWN_AT_START else READ_PROMPT).format(file=file)


def arrival(to: str, file: str, hook_ran: bool = False) -> dict:
    """How the handoff `file` gets to `to`, for the one who wrote it to tell the person: {"reaches": ...}, nothing to paste,
    when a new conversation is shown it, else {"paste": the line that makes `to` read it}. `hook_ran`: a start hook that shows
    only notices (Antigravity's, off unless it was turned on) ran on this machine lately. Whether a hook is on now, or is
    trusted, cannot be told from here, and that one passes over an old conversation: `reaches` says what to do then."""
    if to not in SHOWN_AT_START and not hook_ran:
        return {"paste": paste_line(to, file)}
    who = "another tool" if to == "any" else to
    return {"reaches": f"a new conversation of {who} in this folder is shown it at its start: nothing to paste, the person only says to "
                       "go on. Only if it does not speak of the handoff (an old conversation, or ccx's start hook is off there), "
                       f'the person says: "{READ_PROMPT.format(file=file)}"'}
