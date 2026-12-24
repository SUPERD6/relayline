"""#1016 / #1019: reading a lead's session file (ccx/context_share.py) and Codex / Claude run logs (ccx/quota.py).

#1016: the files are cut into lines at "\\n" and nowhere else. `str.splitlines()` also cut at U+2028, U+2029, U+0085,
\\x0b, \\x0c and \\x1c-\\x1e, which the tools that write these files leave as they are inside a JSON string, so an event
with one of them in its text was read as two halves, neither of them JSON, and vanished.
#1019: a line that is valid JSON but not an object (`[]`, `"x"`, `3`, `null`) is skipped like a damaged line, instead of
raising AttributeError and failing the whole read.

Made-up data in temporary directories only. Every special character is written as an escape."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from ccx import context_share as cs
from ccx import quota, zstdlines
from ccx.config import Paths

SEPARATORS = {
    "U+2028": "\u2028", "U+2029": "\u2029", "U+0085": "\u0085",
    "x0b": "\x0b", "x0c": "\x0c", "x1c": "\x1c", "x1d": "\x1d", "x1e": "\x1e",
}
NOT_OBJECTS = ["[]", '"x"', "3", "null"]


def dump(rec: dict) -> str:
    """One line the way a writer writes it (ensure_ascii=False: U+2028, U+2029 and U+0085 stay as they are)."""
    return json.dumps(rec, ensure_ascii=False)


def claude_line(text: str, ts: str = "2026-01-01T00:00:00Z") -> dict:
    return {"type": "user", "timestamp": ts, "message": {"content": text}}


def codex_line(text: str, ts: str = "2026-01-01T00:00:00Z") -> dict:
    return {"timestamp": ts, "type": "event_msg", "payload": {"type": "item_completed", "item": {
        "type": "UserMessage", "content": [{"text": text}]}}}


def dsh_line(text: str, ms: int = 1_792_000_000_000) -> dict:
    return {"type": "user/message", "time": ms, "data": {"content": [{"type": "text", "text": text}]}}


FORMATS = {
    "claude": (claude_line, lambda lines: cs.events_claude_text("".join(x + "\n" for x in lines))),
    "codex": (codex_line, lambda lines: cs.events_codex_text("".join(x + "\n" for x in lines))),
    "dsh": (dsh_line, cs.events_dsh),
}


def asks(evs: list[dict]) -> list[str]:
    return [e["text"] for e in evs if e["kind"] == "ask"]


# ---------------------------------------------------------------- #1016: only "\n" cuts a line
@pytest.mark.parametrize("fmt", ["claude", "codex"])
@pytest.mark.parametrize("name", sorted(["U+2028", "U+2029", "U+0085"]))
def test_a_separator_inside_a_text_does_not_cut_the_event(fmt, name):
    make, read = FORMATS[fmt]
    sep = SEPARATORS[name]
    lines = [dump(make("first ask before")), dump(make(f"middle{sep}ask after the separator")),
             dump(make("last ask after"))]
    got = asks(read(lines))
    assert len(got) == 3
    assert got[0] == "first ask before" and got[2] == "last ask after"
    assert "middle" in got[1] and "after the separator" in got[1]


@pytest.mark.parametrize("name", sorted(SEPARATORS))
def test_only_a_newline_cuts_a_line(name):
    """Every character `str.splitlines()` cuts at (raw, as a lenient writer leaves it) stays inside its line."""
    sep = SEPARATORS[name]
    assert cs.log_lines(f"a{sep}b\nc") == [f"a{sep}b", "c"]


@pytest.mark.parametrize("fmt", ["claude", "codex"])
@pytest.mark.parametrize("name", sorted(["U+2028", "U+2029", "U+0085"]))
def test_the_file_readers_read_it_whole(fmt, name, tmp_path):
    make, _ = FORMATS[fmt]
    sep = SEPARATORS[name]
    f = tmp_path / "s.jsonl"
    f.write_bytes((dump(make("one")) + "\n" + dump(make(f"two{sep}parts")) + "\n" + dump(make("three")) + "\n")
                  .encode("utf-8"))
    reader = cs.events_claude if fmt == "claude" else cs.events_codex
    got = asks(reader(f))
    assert len(got) == 3 and got[0] == "one" and got[2] == "three" and "parts" in got[1]


def _node_ok() -> bool:
    node = zstdlines._node()
    if not node:
        return False
    try:
        r = subprocess.run([*node[0], "-e", "process.exit(typeof require('zlib').zstdDecompressSync==='function'?0:1)"],
                           capture_output=True, timeout=60, stdin=subprocess.DEVNULL, cwd=str(Path.home()),
                           env={**os.environ, **node[1]})
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def _raw_zstd(data: bytes) -> bytes:
    """A valid zstd frame made of raw (stored) blocks, as tests/test_dsh_frames_994.py makes them."""
    out = bytearray(b"\x28\xb5\x2f\xfd\x00\x38")
    pos = 0
    while True:
        part = data[pos:pos + 65536]
        pos += len(part)
        last = pos >= len(data)
        out += (int(last) | len(part) << 3).to_bytes(3, "little") + part
        if last:
            return bytes(out)


@pytest.mark.parametrize("name", sorted(["U+2028", "U+2029", "U+0085"]))
def test_dsh_lines_keeps_a_separator_inside_a_line(name, tmp_path):
    if not _node_ok():
        if os.environ.get("CCX_TEST_REQUIRE_NODE_ZSTD"):
            pytest.fail("CCX_TEST_REQUIRE_NODE_ZSTD is set but there is no Node with zlib zstd")
        pytest.skip("no Node with zlib zstd")
    sep = SEPARATORS[name]
    raw = "\n".join([dump(dsh_line("one")), dump(dsh_line(f"two{sep}parts")), dump(dsh_line("three"))]) + "\n"
    f = tmp_path / "session.v4.jsonl.zstd"
    f.write_bytes(_raw_zstd(raw.encode("utf-8")))
    lines = cs.dsh_lines(f)
    assert len(lines) == 3 and lines.unreadable_frames == 0
    got = asks(cs.events_dsh(lines))
    assert len(got) == 3 and got[0] == "one" and got[2] == "three" and "parts" in got[1]


# ---------------------------------------------------------------- #1019: a line that is not an object is skipped
@pytest.mark.parametrize("fmt", sorted(FORMATS))
@pytest.mark.parametrize("bad", NOT_OBJECTS)
def test_a_line_that_is_not_an_object_is_skipped(fmt, bad):
    make, read = FORMATS[fmt]
    lines = [dump(make("before")), bad, dump(make("after"))]
    assert asks(read(lines)) == ["before", "after"]


@pytest.mark.parametrize("fmt", sorted(FORMATS))
def test_plain_session_reads_as_before(fmt):
    make, read = FORMATS[fmt]
    lines = [dump(make("Keep the header; 别再改列名。")), "not json at all", dump(make("done"))]
    assert asks(read(lines)) == ["Keep the header; 别再改列名。", "done"]


# ---------------------------------------------------------------- ccx/quota.py
def _rate_line(ts: str, used: float, extra: str = "") -> str:
    return json.dumps({"timestamp": ts, "type": "event_msg", "extra": extra, "payload": {
        "type": "token_count", "rate_limits": {"primary": {"used_percent": used, "window_minutes": 10080,
                                                           "resets_at": 1_900_000_000}}}}, ensure_ascii=False)


def test_tail_readings_keeps_a_line_with_a_separator(tmp_path):
    f = tmp_path / "rollout-1.jsonl"
    f.write_bytes("\n".join([_rate_line("2026-01-01T00:00:00Z", 10), _rate_line("2026-01-01T01:00:00Z", 20, "a\u2028b"),
                             _rate_line("2026-01-01T02:00:00Z", 30)]).encode("utf-8") + b"\n")
    assert [r["used"] for r in quota._tail_readings(f)] == [0.1, 0.2, 0.3]


def test_tail_readings_skips_a_line_that_is_not_an_object(tmp_path):
    f = tmp_path / "rollout-1.jsonl"
    # a non-object has to contain the text "rate_limits" (with its quotes) to get past the substring filter: an array
    bad = json.dumps(["rate_limits"])
    assert '"rate_limits"' in bad
    f.write_bytes("\n".join([_rate_line("2026-01-01T00:00:00Z", 10), bad,
                             _rate_line("2026-01-01T02:00:00Z", 30)]).encode("utf-8") + b"\n")
    assert [r["used"] for r in quota._tail_readings(f)] == [0.1, 0.3]


def _run_log(p: Paths, lines: list[str]) -> None:
    d = p.runs / "r1"
    d.mkdir(parents=True)
    (d / "events.claude.log").write_bytes(("\n".join(lines) + "\n").encode("utf-8"))


def _rl_event(util: float, extra: str = "") -> str:
    return json.dumps({"type": "rate_limit_event", "extra": extra,
                       "rate_limit_info": {"unifiedWindows": {"5h": {"utilization": util, "resetsAt": 1}}}},
                      ensure_ascii=False)


def test_backfill_keeps_a_line_with_a_separator(tmp_path):
    p = Paths(tmp_path / "hub")
    _run_log(p, [_rl_event(0.1), _rl_event(0.2, "a\u2029b"), _rl_event(0.3)])
    assert quota.backfill(p) == 3


def test_backfill_skips_a_line_that_is_not_an_object(tmp_path):
    p = Paths(tmp_path / "hub")
    bad = json.dumps(["rate_limit_event"])             # has to hold the text "rate_limit_event" to pass the filter
    assert '"rate_limit_event"' in bad
    _run_log(p, [_rl_event(0.1), bad, _rl_event(0.3)])
    assert quota.backfill(p) == 2


def test_tail_readings_drops_the_half_line_the_read_starts_in(tmp_path, monkeypatch):
    """The file is bigger than the tail read, so the read starts inside a line (here one with U+2028 in it): that half
    line is dropped and the complete records after it are all read, none twice."""
    lines = [_rate_line("2026-01-01T00:00:00Z", 10), _rate_line("2026-01-01T01:00:00Z", 20, "a\u2028b"),
             _rate_line("2026-01-01T02:00:00Z", 30), _rate_line("2026-01-01T03:00:00Z", 40)]
    data = ("\n".join(lines) + "\n").encode("utf-8")
    start = len(lines[0].encode("utf-8")) + 1 + 5          # five bytes into the second record
    monkeypatch.setattr(quota, "TAIL_BYTES", len(data) - start)
    monkeypatch.setattr(quota, "SAMPLE_BYTES", 1)          # no earlier pieces: only the tail read counts
    assert len(data) < 2 * quota.TAIL_BYTES
    f = tmp_path / "rollout-1.jsonl"
    f.write_bytes(data)
    assert [r["used"] for r in quota._tail_readings(f)] == [0.3, 0.4]
