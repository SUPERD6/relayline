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
from ccx import zstdlines

MAGIC = b"\x28\xb5\x2f\xfd"


@functools.lru_cache(maxsize=None)
def _node_has_zstd() -> bool:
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
    where = json.dumps({"type": "session", "cwd": str(tmp_path / "work")}).encode() + b"\n"
    f = write(tmp_path, raw_zstd(where + line) + garbage_frame())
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
    assert out["ok"] and out["unreadable_frames"] == 1 and "could not read 1 damaged stretch(es)" in out["text"]
    monkeypatch.setattr(zstdlines, "_node", lambda: None)              # nor can it be read where it was opened
    assert "no Node >= 22.15" in cs.peek(None, "dsh", work)["why"]


def test_without_a_node_nothing_changes(tmp_path, monkeypatch):
    monkeypatch.setattr(zstdlines, "_node", lambda: None)
    assert cs.dsh_lines(write(tmp_path, raw_zstd(jl(1)))) is None


def test_the_script_is_one_plain_line():
    s = cs._DECODE_JS
    assert not any(c in s for c in '\n"%!')

# --- the frame format's other branches (header descriptor 0x24, RLE block, skippable frame, cuts) and going on after damage
def L(n: int) -> str:
    return jl(n).decode().rstrip("\n")


def rle_frame(byte: bytes, n: int) -> bytes:
    """One RLE block (type 1, one byte stands for n): the block header says n, the block itself is 1 byte long."""
    return b"\x28\xb5\x2f\xfd\x00\x38" + (1 | 1 << 1 | n << 3).to_bytes(3, "little") + byte


def skippable(content: bytes) -> bytes:
    return b"\x50\x2a\x4d\x18" + len(content).to_bytes(4, "little") + content


def checksum_frame() -> tuple[bytes, list[str]]:
    from test_zstd_rollouts_904 import CHECKSUM_LINES, _checksum_frame     # Single_Segment frame, descriptor 0x24
    return _checksum_frame(), CHECKSUM_LINES


def test_a_single_segment_frame_with_a_checksum(need_node, tmp_path):
    frame, want = checksum_frame()
    assert frame[4] == 0x24
    got = cs.dsh_lines(write(tmp_path, raw_zstd(jl(1)) + frame + raw_zstd(jl(3))))
    assert list(got) == [L(1), *want, L(3)] and got.unreadable_frames == 0


def test_an_rle_block_and_a_skippable_frame_between_good_frames(need_node, tmp_path):
    data = raw_zstd(jl(1)) + skippable(b"made-up " + MAGIC + b" payload") + rle_frame(b"a", 5) + rle_frame(b"\n", 2) + raw_zstd(jl(3))
    got = cs.dsh_lines(write(tmp_path, data))
    assert list(got) == [L(1), "aaaaa", "", L(3)] and got.unreadable_frames == 0


def test_a_cut_inside_the_checksum_or_inside_the_frame_header(need_node, tmp_path):
    frame, want = checksum_frame()
    got = cs.dsh_lines(write(tmp_path, raw_zstd(jl(1)) + frame[:-2]))
    assert list(got) == [L(1)] and got.unreadable_frames == 1
    got = cs.dsh_lines(write(tmp_path, raw_zstd(jl(1)) + MAGIC + b"\x00"))
    assert list(got) == [L(1)] and got.unreadable_frames == 1


def test_bytes_before_the_first_frame_do_not_hide_the_frames(need_node, tmp_path):
    got = cs.dsh_lines(write(tmp_path, b"not a frame" + raw_zstd(jl(1)) + raw_zstd(jl(2))))
    assert list(got) == [L(1), L(2)] and got.unreadable_frames == 1


def test_bytes_between_two_frames_do_not_hide_the_next_one(need_node, tmp_path):
    got = cs.dsh_lines(write(tmp_path, raw_zstd(jl(1)) + b"junk" * 5 + raw_zstd(jl(2)) + raw_zstd(jl(3))))
    assert list(got) == [L(1), L(2), L(3)] and got.unreadable_frames == 1


def half_frame() -> bytes:
    """What a crash in the middle of a write leaves: a compressed block that announces 100 bytes and has 20."""
    return b"\x28\xb5\x2f\xfd\x00\x38" + (1 | 2 << 1 | 100 << 3).to_bytes(3, "little") + b"\xff" * 20


def test_a_half_written_frame_followed_by_later_appends(need_node, tmp_path):
    data = raw_zstd(jl(1)) + half_frame() + raw_zstd(jl(2)) + raw_zstd(jl(3))
    got = cs.dsh_lines(write(tmp_path, data))
    assert list(got) == [L(1), L(2), L(3)] and got.unreadable_frames == 1
    long_next = raw_zstd(b"".join(jl(n) for n in range(10, 30)))             # longer than what the half frame announced
    got = cs.dsh_lines(write(tmp_path, raw_zstd(jl(1)) + half_frame() + long_next))
    assert list(got) == [L(1), *(L(n) for n in range(10, 30))] and got.unreadable_frames == 1


def test_a_bad_block_type_or_two_bad_stretches(need_node, tmp_path):
    bad_type = b"\x28\xb5\x2f\xfd\x00\x38" + (1 | 3 << 1).to_bytes(3, "little")      # reserved block type
    data = raw_zstd(jl(1)) + bad_type + raw_zstd(jl(2)) + b"xx" + raw_zstd(jl(3))
    got = cs.dsh_lines(write(tmp_path, data))
    assert list(got) == [L(1), L(2), L(3)] and got.unreadable_frames == 2
    got = cs.dsh_lines(write(tmp_path, raw_zstd(jl(1)) + b"junk" + garbage_frame() + b"junk"))   # in a row: one count
    assert list(got) == [L(1)] and got.unreadable_frames == 1


def test_for_run_meta_has_the_count_when_every_frame_is_bad(need_node, tmp_path, monkeypatch):
    f = write(tmp_path, garbage_frame() + garbage_frame())
    monkeypatch.setattr(cs, "find", lambda *a, **k: f)
    monkeypatch.setattr(cs, "_sub_sessions", lambda p: set())
    text, meta = cs.for_run(None, {}, "dsh", "s-1", tmp_path)
    assert text == "" and meta["why"] == "nothing readable in the lead's session"
    assert meta["unreadable_frames"] == 1
    f.write_bytes(raw_zstd(b""))                       # nothing wrong, nothing in it: no key
    assert "unreadable_frames" not in cs.for_run(None, {}, "dsh", "s-1", tmp_path)[1]


def test_a_node_without_zlib_zstd_is_no_decoder(need_node, tmp_path, monkeypatch):
    pre = tmp_path / "nozstd.js"
    pre.write_text("require('zlib').zstdDecompressSync=undefined;\n", encoding="ascii")
    f = write(tmp_path, raw_zstd(jl(1)))
    node = zstdlines._node()
    run = lambda env: subprocess.run([*node[0], "-e", cs._DECODE_JS], capture_output=True, timeout=60, cwd=str(Path.home()),
                                     stdin=subprocess.DEVNULL, env={**env, "CCX_DSH_FILE": str(f)}).returncode
    assert run({**os.environ, **node[1]}) == 0            # the same script, the same file: fine with zstd
    monkeypatch.setenv("NODE_OPTIONS", f'--require "{pre.as_posix()}"')
    assert run({**os.environ, **node[1]}) == 3            # exit 3 because the function is gone, not a Node that did not start
    assert cs.dsh_lines(f) is None and cs.read_events("dsh", f) is None
    monkeypatch.setattr(cs, "find", lambda *a, **k: f)
    monkeypatch.setattr(cs, "_sub_sessions", lambda p: set())
    out = cs.peek(None, "dsh", tmp_path)
    assert out["ok"] is False and "no Node >= 22.15" in out["why"]


@pytest.mark.skipif(os.name != "nt", reason="a node that is a .cmd shim only exists on Windows")
def test_a_real_node_behind_a_cmd_shim_reads_the_session(need_node, tmp_path, monkeypatch):
    node = zstdlines._node()
    real = node[0]
    if not all(str(x).isascii() for x in (*real, tmp_path)):
        pytest.skip("cmd.exe reads the shim in the console code page: a non-ASCII path is not safe in it")
    shim = tmp_path / "shim" / "node.cmd"
    shim.parent.mkdir()
    shim.write_text("@" + " ".join(f'"{x}"' for x in real) + " %*\r\n", encoding="ascii")
    monkeypatch.setattr(zstdlines, "_node", lambda: ([str(shim)], node[1]))
    got = cs.dsh_lines(write(tmp_path, raw_zstd(jl(1)) + garbage_frame() + raw_zstd(jl(3))))
    assert list(got) == [L(1), L(3)] and got.unreadable_frames == 1
