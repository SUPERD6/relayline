"""`<hub>/ccx/ui-actions.jsonl`: one line for each thing somebody did through the `ccx ui` page. Written only here."""
from __future__ import annotations

import json

ACT_TTL_S = 120               # a prepared action must be confirmed within this long, once
SAY_MAX = 4000                # characters of one reply from the page; longer is refused (never cut)


def note(p, row: dict) -> None:
    """Add one line. Raises OSError when it cannot be written: the caller knows what that means for its answer."""
    p.state.mkdir(parents=True, exist_ok=True)
    with open(p.state / "ui-actions.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")
