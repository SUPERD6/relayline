"""Text another model wrote, or a change it made, put into a brief as data (#917): between an opening and a closing
line that carry a new random marker each time."""
from __future__ import annotations

import secrets


def block(text: str) -> str:
    """`text`, as it is, between `<<<ccx-ref TAG` and `ccx-ref TAG>>>`, TAG a new random one `text` does not hold."""
    tag = secrets.token_hex(4)
    while tag in text:
        tag = secrets.token_hex(4)
    return f"<<<ccx-ref {tag}\n{text}\nccx-ref {tag}>>>"
