"""What a handoff file looks like: its first line, its order among the others, which ones an assistant was shown, its list
items, which headings come first, and the line to paste for its reader. ccx/project.py writes and shows handoffs,
ccx/handoff_items.py compares their items."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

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
    f = root / ".ccx" / "handoff.seen.json"
    for i in range(3):
        try:
            d = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
            return d if isinstance(d, dict) else {}
        except (ValueError, RecursionError):
            return {}
        except OSError as e:
            if isinstance(e, PermissionError) and i < 2:      # Windows, while another session replaces it
                time.sleep(0.05)
                continue
            if strict:
                raise
            return {}
    return {}


def is_first_heading(heading: str) -> bool:
    """A "## " heading of a decision / constraint / must-keep section; "not decided yet" ones are open questions."""
    low = heading.lower()
    if any(k in low for k in HANDOFF_KEEP[-5:]):
        return False
    return bool(_FIRST_EN.search(heading)) or any(k in heading for k in _FIRST_ZH)


FRESH_PROMPT = "Continue the work described in the handoff at {file} (it was shown at start-up)."
# a tool with no session-start hook from ccx (dsh, gemini) does not see the handoff when it starts: it is told to read it
READ_PROMPT = "Read the handoff at {file} and continue the work it describes."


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
