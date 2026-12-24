"""A later copy of the parent's earlier metadata must not charge its usage to a child."""
import time

import pytest

from ccx import usage
from test_zstd_usage_904 import UUID, fake, iso, sessions_dir, text, tokens


@pytest.mark.parametrize("compressed", [False, True])
def test_earlier_copy_does_not_replace_owning_session(fake, compressed):
    now = time.time()
    child, parent = UUID.format(1), UUID.format(2)
    rows = [
        {"timestamp": iso(now - 40), "type": "session_meta",
         "payload": {"id": child, "source": {"subagent": {"thread_spawn": {"parent_thread_id": parent}}}}},
        {"timestamp": iso(now - 80), "type": "session_meta", "payload": {"id": parent}},
        tokens(now - 60, 100, 10, 20),
        tokens(now - 10, 125, 15, 23),
    ]
    directory = sessions_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (f"rollout-{child}.jsonl" + (".zst" if compressed else ""))
    path.write_text(text(rows), encoding="utf-8")

    events, _ = usage.codex_events(now - 90, set(), compressed=compressed)

    assert [(e["session"], e.get("parent"), e["usage"]["input_tokens"],
             e["usage"]["cached_input_tokens"], e["usage"]["output_tokens"])
            for e in events] == [(child, parent, 20, 5, 3)]
    assert fake.decoded() == ([path.name] if compressed else [])
