"""#1407: copied session metadata can have a new envelope time and an older payload time."""
import json

from ccx import rolloutcache, usage
from ccx.agents import rollout_codex
from test_zstd_usage_904 import UUID, cache_files, fake, iso, tokens, zst  # noqa: F401 (fake is a fixture)


START = 1_790_000_000


def test_payload_start_protects_the_current_session_but_allows_a_later_switch():
    folder = rollout_codex.RolloutFolder("fallback")
    rows = [
        {"type": "session_meta", "payload": {"id": "child", "timestamp": iso(START)}},
        {"type": "session_meta", "timestamp": iso(START + 1),
         "payload": {"id": "parent", "timestamp": iso(START - 30)}},
        tokens(START - 20, 100, 10, 20),
        tokens(START - 10, 150, 20, 30),
        tokens(START, 175, 25, 33),
        {"type": "session_meta", "payload": {"id": "next", "timestamp": iso(START + 10)}},
        tokens(START + 9, 200, 40, 35),
        tokens(START + 11, 215, 41, 37),
    ]
    for row in rows:
        folder.feed(json.dumps(row))

    assert folder.events == [(START, "child", None, "?", 20, 5, 3),
                             (START + 11, "next", None, "?", 14, 1, 2)]


def test_recompute_cached_parent_charges_once(fake):
    child, parent = UUID.format(1), UUID.format(2)
    path = zst(1, [{"type": "session_meta", "timestamp": iso(START), "payload": {"id": child}},
                   {"type": "session_meta", "payload": {"id": parent, "timestamp": iso(START - 30)}},
                   tokens(START - 10, 100, 0, 10), tokens(START, 125, 0, 13)])
    usage.codex_events(0, set(), compressed=True)
    [cache] = cache_files()
    old = json.loads(cache.read_text(encoding="utf-8"))
    old["v"] = 2
    old["events"] = [[START - 10, parent, None, "?", 100, 0, 10], [START, parent, None, "?", 25, 0, 3]]
    cache.write_text(json.dumps(old), encoding="utf-8")

    for _ in range(2):
        rolloutcache.forget()
        events, _ = usage.codex_events(0, set(), compressed=True)
        assert [(e["session"], e["usage"]["input_tokens"]) for e in events] == [(child, 25)]
    assert fake.decoded() == [path.name, path.name]
