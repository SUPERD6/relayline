"""What a handoff file looks like: its first line, its order among the others, which ones an assistant was shown, its list
items and which headings come first. ccx/project.py writes and shows handoffs, ccx/handoff_items.py compares their items."""
from __future__ import annotations

import json
import re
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


def _seen(root: Path) -> dict:
    f = root / ".ccx" / "handoff.seen.json"
    try:
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    except json.JSONDecodeError:
        return {}


def is_first_heading(heading: str) -> bool:
    """A "## " heading of a decision / constraint / must-keep section; "not decided yet" ones are open questions."""
    low = heading.lower()
    if any(k in low for k in HANDOFF_KEEP[-5:]):
        return False
    return bool(_FIRST_EN.search(heading)) or any(k in heading for k in _FIRST_ZH)
