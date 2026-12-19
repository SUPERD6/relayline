"""#1396: a resumed session inherits cumulative counters, not billable turns."""
import json

import pytest

from ccx import rolloutcache, usage, zstdlines
from test_codex_sessions_904_961 import put
from test_zstd_rollouts_904 import _need_node, raw_zstd
from test_zstd_usage_904 import UUID, cache_files, fake, iso, text, tokens  # noqa: F401 (fake is a fixture)


START = 1_790_000_000


def rows(inherited):
    history = [tokens(START - 3, 100, 20, 10), tokens(START - 2, 250, 70, 40),
               tokens(START - 1, 400, 120, 80)]
    return [{"type": "session_meta", "timestamp": iso(START), "payload": {"id": UUID.format(1)}},
            *history[3 - inherited:], tokens(START, 500, 160, 90), tokens(START + 1, 540, 170, 95)]


def deltas(packed):
    events, _ = usage.codex_events(0, set(), compressed=packed)  # include the entire copied history in the window
    return [(e["ts"], e["usage"]["input_tokens"], e["usage"]["cached_input_tokens"], e["usage"]["output_tokens"])
            for e in events]


@pytest.mark.parametrize("packed", [False, True], ids=["plain", "zstd"])
@pytest.mark.parametrize("inherited", [3, 1, 0])
def test_only_current_session_deltas(monkeypatch, packed, inherited):
    body = text(rows(inherited)).encode("utf-8")
    if packed:
        if zstdlines._py_zstd() is None:
            _need_node()
        monkeypatch.setenv("CCX_ZSTD_DECODER", "auto")
        body = raw_zstd(body)
    put("sessions", 1, packed=packed, raw=body)
    rolloutcache.forget()
    try:
        first = (60, 40, 10) if inherited else (340, 160, 90)
        assert deltas(packed) == [(START, *first), (START + 1, 30, 10, 5)]
    finally:
        rolloutcache.forget()


def test_recompute_zstd_usage_cached_before_1396(fake):
    put("sessions", 1, packed=True, rows=rows(3))
    deltas(True)
    [cache] = cache_files()
    old = json.loads(cache.read_text(encoding="utf-8"))
    old["v"] = 1
    old["events"] = [[START - 2, UUID.format(1), None, "?", 100, 50, 30], *old["events"][-2:]]
    cache.write_text(json.dumps(old), encoding="utf-8")
    rolloutcache.forget()
    assert deltas(True) == [(START, 60, 40, 10), (START + 1, 30, 10, 5)]
