"""The marked blocks ccx keeps in files that belong to a person (AGENTS.md, CLAUDE.md): only the text between the two
markers is ccx's to write."""
from __future__ import annotations

import re

BEGIN = "<!-- ccx:begin {id} -->"
END = "<!-- ccx:end {id} -->"


def block_of(block_id: str, body: str) -> str:
    return f"{BEGIN.format(id=block_id)}\n{body.rstrip()}\n{END.format(id=block_id)}"


def upsert_block(text: str, block_id: str, body: str) -> str:
    b, e = BEGIN.format(id=block_id), END.format(id=block_id)
    if re.search(r"<!--\s*ccx:(begin|end) " + re.escape(block_id) + r"\s*-->", body):
        raise ValueError(f"refusing to write block {block_id!r}: its body contains its own begin/end marker "
                         "(a memory note in the snapshot or journal? edit that note and remove the `<!-- ccx:` text)")
    block = block_of(block_id, body)
    pat = re.compile(re.escape(b) + r".*?" + re.escape(e), re.S)
    if pat.search(text):
        return pat.sub(lambda _: block, text, count=1)
    return (text.rstrip() + "\n\n" if text.strip() else "") + block + "\n"
