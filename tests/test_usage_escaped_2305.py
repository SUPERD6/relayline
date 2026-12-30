"""#2305: JSON Unicode escapes in Codex event names must not change usage or its timing."""
import json
from types import SimpleNamespace

import pytest

from ccx import rolloutcache, usage, zstdlines
from ccx.agents import rollout_codex
from test_codex_sessions_904_961 import put
from test_zstd_rollouts_904 import _need_node, raw_zstd
from test_zstd_usage_904 import UUID, cache_files, iso, text, tokens


START = 1_760_000_000
META = text([{"type": "session_meta", "timestamp": iso(START), "payload": {"id": UUID.format(1)}},
             {"type": "turn_context", "payload": {"model": "m1"}}])


def request_line(at, inp, cached, out):
    return text([{"timestamp": iso(START + at), "type": "token_usage_record", "payload": {
        "usage": {"input_tokens": inp, "cached_input_tokens": cached, "output_tokens": out}}}])


FIRST = request_line(1, 120, 40, 12)
SECOND = request_line(3, 80, 10, 8)
SUBTOTAL = text([tokens(START + 2, 120, 40, 12)])
TOTAL = text([tokens(START + 4, 200, 50, 20)])
ESC_FIRST = FIRST.replace("token_usage_record", r"to\u006ben\u005Fusage_record")
ESC_SECOND = SECOND.replace("token_usage_record", "".join(r"\u%04X" % ord(c) for c in "token_usage_record"))
ESC_TOTAL = TOTAL.replace("token_count", r"\u0074oken\u005fcount")
NOISE = r'{"type":"message","text":"unrelated \u00e9, token\u005fcount here","note":"\\u0074oken_count"}' + "\n"


@pytest.fixture(params=["plain", "python", "node"])
def write_session(request, monkeypatch):
    """Exercise the Python line reader even before 3.14, with the file already decompressed."""
    pack = bytes
    if request.param == "node":
        _need_node()
        monkeypatch.setattr(zstdlines, "_py_zstd", lambda: None)
        pack = raw_zstd
    elif request.param == "python":
        if zstdlines._py_zstd() is None:
            monkeypatch.setattr(zstdlines, "_py_zstd", lambda: SimpleNamespace(ZstdFile=lambda p: p.open("rb")))
        else:
            pack = raw_zstd
    monkeypatch.setenv("CCX_ZSTD_DECODER", "auto")
    rolloutcache.forget()
    yield lambda body: put("sessions", 1, packed=request.param != "plain", raw=pack(body.encode()))
    rolloutcache.forget()


def read(since=0):
    unread = []
    events, _ = usage.codex_events(START + since, set(), compressed=True, unread=unread)
    assert not unread
    assert all(e["session"] == UUID.format(1) and e["model"] == "m1" for e in events)
    return [(e["ts"] - START, e["usage"]["input_tokens"], e["usage"]["cached_input_tokens"],
             e["usage"]["output_tokens"]) for e in events]


@pytest.mark.parametrize("body, expected", [
    (ESC_FIRST + ESC_SECOND, [(1, 80, 40, 12), (3, 70, 10, 8)]),
    (SUBTOTAL + ESC_SECOND, [(2, 80, 40, 12), (3, 70, 10, 8)]),
    (FIRST + SUBTOTAL + ESC_SECOND, [(1, 80, 40, 12), (3, 70, 10, 8)]),
    (ESC_FIRST + ESC_SECOND + TOTAL, [(1, 80, 40, 12), (3, 70, 10, 8)]),
    (ESC_TOTAL, [(4, 150, 50, 20)]),
], ids=["requests", "subtotal_then_request", "tail", "requests_and_total", "total"])
def test_usage_keeps_its_time_across_windows_and_reads(write_session, body, expected):
    path = write_session(META + body.replace('"type"', r'"\u0074ype"', 1))
    assert read() == expected
    rolloutcache.forget()                       # another command, reading the cache from disk
    for since in (0, 2, 4):
        assert read(since) == [row for row in expected if row[0] >= since]
    if path.suffix == ".zst":
        assert rolloutcache.anything_read() and not rolloutcache.decoded()


def test_escaped_metadata_and_mentions(write_session, monkeypatch):
    meta = META.replace("session_meta", r"sess\u0069on_meta").replace("turn_context", r"turn_contex\u0074")
    mentions = FIRST.replace("token_usage_record", "message").replace(
        '"payload":', r'"text":"token\u005fusage_record","payload":')
    write_session(meta + mentions + NOISE + TOTAL)
    load = rollout_codex.loads_deep_safe

    def checked(line):
        assert "unrelated" not in line                      # keep the cheap filter before JSON parsing
        return load(line)

    monkeypatch.setattr(rollout_codex, "loads_deep_safe", checked)
    assert read() == [(4, 150, 50, 20)]


@pytest.mark.parametrize("write_session", ["python", "node"], indirect=True)
def test_only_the_matching_line_uses_the_output_budget(write_session):
    long_line = ESC_TOTAL.replace('"info":', '"padding":"' + "x" * 500 + '","info":')
    path = write_session(NOISE + long_line + ESC_FIRST)
    limits = zstdlines.Limits(max_line=300, out_bytes=len(ESC_FIRST))
    [result] = zstdlines.iter_rollouts([path], rolloutcache.NEEDLES, limits=limits)
    assert (result.status, result.why, result.dropped_long) == ("partial", "long_needle", 0)
    assert result.lines == [ESC_FIRST.rstrip()]


@pytest.mark.parametrize("write_session", ["python"], indirect=True)
def test_recompute_a_v6_cache_that_missed_usage(write_session):
    write_session(META + FIRST + ESC_SECOND)
    read()
    [cache] = cache_files()
    old = json.loads(cache.read_text(encoding="utf-8"))
    old.update(v=6, events=old["events"][:1])
    cache.write_text(json.dumps(old), encoding="utf-8")
    rolloutcache.forget()
    assert read() == [(1, 80, 40, 12), (3, 70, 10, 8)]
