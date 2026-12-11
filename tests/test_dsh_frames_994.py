"""#994: dsh_lines (ccx/context_share.py) finds the end of each zstd frame by walking the frame format, not by
searching the whole file for the magic number, so a frame whose compressed data happens to hold 28 b5 2f fd is not
cut in two; and a frame that cannot be read is counted for the caller instead of vanishing.

The frames are made here out of raw (stored) blocks, so no compressor is needed; the made-up lines carry no real
session data. Tests that decode need a real Node with zlib zstd and skip without one (the `zstd-node` CI job sets
CCX_TEST_REQUIRE_NODE_ZSTD, and there having none is a failure)."""
from __future__ import annotations

import functools
import json
import os
import subprocess
from pathlib import Path

import pytest

from ccx import context_share as cs

MAGIC = b"\x28\xb5\x2f\xfd"


@functools.lru_cache(maxsize=None)
def _node_has_zstd() -> bool:
    node = cs._node()
    if not node:
        return False
    try:
        r = subprocess.run([*node[0], "-e", "process.exit(typeof require('zlib').zstdDecompressSync==='function'?0:1)"],
                           capture_output=True, timeout=60, stdin=subprocess.DEVNULL, cwd=str(Path.home()),
                           env={**os.environ, **node[1]})
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


@pytest.fixture
def need_node():
    if _node_has_zstd():
        return
    if os.environ.get("CCX_TEST_REQUIRE_NODE_ZSTD"):
        pytest.fail("CCX_TEST_REQUIRE_NODE_ZSTD is set but there is no Node with zlib zstd")
    pytest.skip("no Node with zlib zstd")


def raw_zstd(data: bytes) -> bytes:
    """A valid zstd frame made of raw (stored) blocks."""
    out = bytearray(b"\x28\xb5\x2f\xfd\x00\x38")        # magic, no flags, a 128 KiB window
    pos = 0
    while True:
        part = data[pos:pos + 65536]
        pos += len(part)
        last = pos >= len(data)
        out += (int(last) | len(part) << 3).to_bytes(3, "little") + part
        if last:
            return bytes(out)


def garbage_frame() -> bytes:
    """A frame whose structure is fine (one compressed block of the announced size) but whose block cannot be decoded."""
    body = b"\xff" * 8
    return b"\x28\xb5\x2f\xfd\x00\x38" + (1 | 2 << 1 | len(body) << 3).to_bytes(3, "little") + body


def jl(n: int) -> bytes:
    return (json.dumps({"type": "session", "id": f"line-{n}"}) + "\n").encode()


# a line whose stored bytes hold the magic number (the made-up text is not valid UTF-8 there: decoded with replacement)
MAGIC_LINE = b'{"type":"session","id":"magic-' + MAGIC + b'-inside"}\n'
MAGIC_WANT = MAGIC_LINE.decode("utf-8", errors="replace").rstrip("\n")


def write(tmp_path, data: bytes) -> Path:
    p = tmp_path / "session.v4.jsonl.zstd"
    p.write_bytes(data)
    return p


def test_the_magic_inside_a_frame_does_not_cut_it(need_node, tmp_path):
    data = raw_zstd(jl(1)) + raw_zstd(MAGIC_LINE) + raw_zstd(jl(3))
    assert data.count(MAGIC) == 4                      # three real frame starts and one inside the second frame
    got = cs.dsh_lines(write(tmp_path, data))
    assert list(got) == [jl(1).decode().rstrip("\n"), MAGIC_WANT, jl(3).decode().rstrip("\n")]
    assert got.unreadable_frames == 0


def test_normal_files_read_as_before(need_node, tmp_path):
    f = write(tmp_path, raw_zstd(jl(1) + jl(2)) + raw_zstd(jl(3)))
    got = cs.dsh_lines(f)
    assert list(got) == [jl(n).decode().rstrip("\n") for n in (1, 2, 3)] and got.unreadable_frames == 0
    assert cs.dsh_lines(write(tmp_path, b"")) == []


def test_one_bad_frame_does_not_take_the_others_with_it(need_node, tmp_path):
    got = cs.dsh_lines(write(tmp_path, raw_zstd(jl(1)) + garbage_frame() + raw_zstd(jl(3))))
    assert list(got) == [jl(1).decode().rstrip("\n"), jl(3).decode().rstrip("\n")]
    assert got.unreadable_frames == 1


def test_a_file_cut_inside_its_last_frame_is_counted(need_node, tmp_path):
    cut = raw_zstd(jl(2) + jl(3))[:-5]
    got = cs.dsh_lines(write(tmp_path, raw_zstd(jl(1)) + cut))
    assert list(got) == [jl(1).decode().rstrip("\n")] and got.unreadable_frames == 1


def test_read_events_and_peek_pass_the_count_on(need_node, tmp_path, monkeypatch):
    line = json.dumps({"type": "user/message", "time": 1_792_000_000_000, "data": {"content": [
        {"type": "text", "text": "Keep the CSV header."}]}}).encode() + b"\n"
    f = write(tmp_path, raw_zstd(line) + garbage_frame())
    evs = cs.read_events("dsh", f)
    assert [e["text"] for e in evs if e["kind"] == "ask"] == ["Keep the CSV header."]
    assert evs.unreadable_frames == 1
    sessions = Path(os.environ["DSH_HOME"]) / "sessions"
    work = tmp_path / "work"
    work.mkdir()
    d = sessions / ("--" + "".join(c if c.isalnum() or c == "_" else "-" for c in str(work.resolve())) + "--") / "s-1"
    d.mkdir(parents=True)
    (d / "session.v4.jsonl.zstd").write_bytes(f.read_bytes())
    monkeypatch.setattr(cs, "_sub_sessions", lambda p: set())
    out = cs.peek(None, "dsh", work)
    assert out["ok"] and out["unreadable_frames"] == 1 and "could not read 1 compressed block" in out["text"]


def test_without_a_node_nothing_changes(tmp_path, monkeypatch):
    monkeypatch.setattr(cs, "_node", lambda: None)
    assert cs.dsh_lines(write(tmp_path, raw_zstd(jl(1)))) is None


def test_the_script_is_one_plain_line():
    s = cs._DECODE_JS
    assert not any(c in s for c in '\n"%!')
