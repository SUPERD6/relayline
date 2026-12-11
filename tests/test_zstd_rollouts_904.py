"""#904 step 1: ccx/zstdlines.py reads zstd-compressed session files and nothing calls it yet.

Two kinds of test. The protocol tests run everywhere: a fake Node (tests/fakes/fake_node.py) speaks the framing and
plays whatever each file says, so the Python side (framing, failures, retry, time limit, ending our own process) is
checked without a decoder on the machine. The decoding tests need a real decoder and skip without one: the fixtures
are made-up lines, written out here in plain text next to their compressed bytes, and every route must give back
exactly those lines. Nothing here reads a real session file or calls a real agent CLI (the `ccx doctor` test runs
with an empty PATH and checks that it found no CLI)."""
from __future__ import annotations

import contextlib
import functools
import json
import os
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

from ccx import context_share, zstdlines
from ccx.zstdlines import Limits, iter_rollouts

ROOT = Path(__file__).resolve().parents[1]
FAKE_NODE = ROOT / "tests" / "fakes" / "fake_node.py"
NEEDLES = ['"session_meta"', '"turn_context"', '"token_count"']
win = pytest.mark.skipif(os.name != "nt", reason="a node that is a .cmd shim only exists on Windows")

# --- the fixture: made-up lines (an id of zeros, a model called fake-model), and the same lines compressed by
# Node's zlib.zstdCompressSync (v26.14.0) into 367 bytes
_SID = "00000000-0000-4000-8000-000000000001"
_FAKE = [
    {"timestamp": "2026-01-01T00:00:00.000Z", "type": "session_meta", "payload": {
        "id": _SID, "timestamp": "2026-01-01T00:00:00.000Z", "cwd": "/fake/project", "originator": "fake_cli"}},
    {"timestamp": "2026-01-01T00:00:01.000Z", "type": "turn_context", "payload": {
        "model": "fake-model", "cwd": "/fake/project"}},
    {"timestamp": "2026-01-01T00:00:02.000Z", "type": "event_msg", "payload": {
        "type": "token_count", "info": {"total_token_usage": {
            "input_tokens": 1000, "cached_input_tokens": 400, "output_tokens": 50}},
        "rate_limits": {"primary": {"used_percent": 3.0, "window_minutes": 300, "resets_at": 1767236400}}}},
    {"timestamp": "2026-01-01T00:00:03.000Z", "type": "event_msg", "payload": {
        "type": "agent_message", "message": "hello from a made-up session"}},
    {"timestamp": "2026-01-01T00:00:04.000Z", "type": "event_msg", "payload": {
        "type": "token_count", "info": {"total_token_usage": {
            "input_tokens": 2500, "cached_input_tokens": 1900, "output_tokens": 120}}}},
]
PLAIN = "".join(json.dumps(x, separators=(",", ":")) + "\n" for x in _FAKE).encode("utf-8")
WANT = [x for x in PLAIN.decode("utf-8").splitlines() if any(n in x for n in NEEDLES)]       # 4 of the 5 lines
FIXTURE = bytes.fromhex(
    "28b52ffd60a1022d0b0076543e215087d6012065cc6693d2646355517c59e144666cbd45e0db53024f1067e610b306330036003300c9ee32"
    "49b2aad461fa50eab03f0e7e8a94bfdb72ce62eca84afb395e910eec6e41ed0aa44dd22608651555fa1a7fecc65e1f010ac79cec025fc4b6"
    "deb5412bc9d38eb73fe877de2c07e5a707614e654fb35429f467c7160cba22fda6091c3e4317b0c2d068d2ee0204aca1680b8bd277ddc07e"
    "cbe9281d901b832f3e6bec59fd0c15cdb98797ce2ca7190d378a7637298d2f9f63bde028d7c3efef018439e75c2505a483c2204f26ed7043"
    "18690e15883f4f3354298abde065ce5d06b128094422297d5ef13b365c94c67ee9585b0d775c2b20608241165c79a424980bd2a8a7a8ee66"
    "4812aa8a6bc5c301169cd30bc5646d8c04352e3176afb8ae93a7695dae5c448db3fa9df2b5201605c628cc450410b27c75272f19912800c7"
    "0d9be9ca7ceee0efddeed337dc45806f7f80186845000f0b867b260bb6330f")


def raw_zstd(data: bytes) -> bytes:
    """A valid zstd frame made of raw (stored) blocks: lets a test build any size of data with no compressor."""
    out = bytearray(b"\x28\xb5\x2f\xfd\x00\x38")        # magic, no flags, a 128 KiB window
    pos = 0
    while True:
        part = data[pos:pos + 65536]
        pos += len(part)
        last = pos >= len(data)
        out += (int(last) | len(part) << 3).to_bytes(3, "little") + part
        if last:
            return bytes(out)


def test_the_fixture_is_the_plain_text_it_claims_to_be():
    assert len(FIXTURE) == 367 and len(PLAIN) == 929 and len(WANT) == 4
    assert raw_zstd(PLAIN)[:4] == FIXTURE[:4]


# --- which real decoders this machine has (a test using one skips without it). Looked up when a test needs it, not
# while pytest collects the files; the Node is started the way ccx would (its own environment, a neutral folder).
_REAL_NODE = context_share._node


@functools.lru_cache(maxsize=None)
def _node_has_zstd() -> bool:
    node = _REAL_NODE()
    if not node:
        return False
    try:
        r = subprocess.run([*node[0], "-e", "process.exit(typeof require('zlib').createZstdDecompress==='function'?0:1)"],
                           capture_output=True, timeout=60, stdin=subprocess.DEVNULL, cwd=str(Path.home()),
                           env={**os.environ, **node[1]})
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def _need_node():
    """A test that needs a real Node with zlib zstd: skipped without one, except in the zstd-node CI job, where having
    none is a failure (so that job cannot turn green by skipping everything)."""
    if _node_has_zstd():
        return
    if os.environ.get("CCX_TEST_REQUIRE_NODE_ZSTD"):
        pytest.fail("CCX_TEST_REQUIRE_NODE_ZSTD is set but there is no Node with zlib zstd")
    pytest.skip("no Node with zlib zstd")


@pytest.fixture(params=["node", "py314"])
def route(request):
    if request.param == "node":
        _need_node()
    if request.param == "py314" and zstdlines._py_zstd() is None:
        pytest.skip("no compression.zstd (Python < 3.14)")
    return request.param


def run(paths, needles=NEEDLES, **kw):
    gen = iter_rollouts(paths, needles, **kw)
    with contextlib.closing(gen):
        return list(gen)


def write(tmp_path, name, data: bytes) -> Path:
    p = tmp_path / name
    p.write_bytes(data)
    return p


# --------------------------------------------------------------------------- real decoding, every available route
def test_the_fixture_decodes_to_its_plain_text(route, tmp_path):
    [r] = run([write(tmp_path, "a.jsonl.zst", FIXTURE)], decoder=route)
    assert (r.status, r.why) == ("ok", "")
    assert r.lines == WANT and r.total_lines == 5 and r.dropped_long == 0


def test_several_frames_are_one_file(route, tmp_path):
    [r] = run([write(tmp_path, "a.jsonl.zst", FIXTURE + FIXTURE)], decoder=route)
    assert r.status == "ok" and r.lines == WANT + WANT


def _checksum_frame() -> bytes:
    """Made by Node's zstdCompressSync with the checksum flag on (single segment, 4 checksum bytes at the end)."""
    return bytes.fromhex(
        "28b52ffd2470ed0200a245131880b76dc88848fbf8bbdbeecb279118919be886ce94cb0d1666b13a52249ece706175a438f8a6b2cce2e3"
        "2986e10aa4f3e3d8d9b188c09e88b264114787abe9c19b4b0f209f745df809615d08040047042922e01a619f68cd3104947ae5")


CHECKSUM_LINES = ['{"type":"token_count","note":"made-up line with a checksum frame"}',
                  '{"type":"turn_context","model":"fake-model"}']


def _skippable(payload: bytes) -> bytes:
    return b"\x50\x2a\x4d\x18" + len(payload).to_bytes(4, "little") + payload      # magic 0x184D2A50


def _rle(byte: bytes, count: int) -> bytes:
    """A frame with one RLE block: the one byte stands for `count` bytes."""
    return b"\x28\xb5\x2f\xfd\x00\x38" + (1 | 1 << 1 | count << 3).to_bytes(3, "little") + byte


def test_every_frame_layout_is_walked_the_same_way(route, tmp_path):
    magic_inside = b'{"type":"token_count","m":"\x28\xb5\x2f\xfd"}\n'      # the magic number is only data here
    parts = {
        "checksum": (_checksum_frame(), CHECKSUM_LINES),
        "skippable": (_skippable(b"not data at all") + FIXTURE + _skippable(b"") + FIXTURE, WANT + WANT),
        "magic-in-data": (raw_zstd(magic_inside) + FIXTURE,
                          [magic_inside.decode("utf-8", "replace").rstrip("\n")] + WANT),
        "rle": (_rle(b"\n", 3) + raw_zstd(b'{"type":"token_count"}\n'), ['{"type":"token_count"}']),
        "empty-blocks": (raw_zstd(b"") + FIXTURE, WANT),
    }
    paths = [write(tmp_path, k + ".zst", v[0]) for k, v in parts.items()]
    for r, (k, (_, lines)) in zip(run(paths, decoder=route), parts.items()):
        assert (k, r.status, r.why, r.lines) == (k, "ok", "", lines)


def test_a_file_cut_anywhere_is_ok_only_at_a_frame_boundary(route, tmp_path):
    first, second = raw_zstd(b'{"type":"token_count","n":1}\n{"type":"token_count","n":2}\n'), _checksum_frame()
    data = first + _skippable(b"xyz") + second
    cuts = range(1, len(data))
    paths = [write(tmp_path, f"c{n}.zst", data[:n]) for n in cuts]
    bounds = {len(first), len(first) + 11}                                 # after a frame, after the skippable one
    whole = ['{"type":"token_count","n":1}', '{"type":"token_count","n":2}'] + CHECKSUM_LINES
    for n, r in zip(cuts, run(paths, decoder=route)):
        assert r.status == ("ok" if n in bounds else "partial"), n
        assert r.why == ("" if n in bounds else "truncated"), n
        assert r.lines == whole[:len(r.lines)], n                          # whole lines, in order, nothing invented
    assert run([write(tmp_path, "all.zst", data)], decoder=route)[0].lines == whole


def _flipped(data: bytes, i: int) -> bytes:
    b = bytearray(data)
    b[i] ^= 0xFF
    return bytes(b)


def test_a_damaged_frame_is_corrupt_not_a_wrong_answer(route, tmp_path):
    """The frame layout is fine, the content is not: the stream has to say so (the checksum is wrong, a compressed
    block does not decode). Flipping a byte of a frame without a checksum can also give plausible garbage that no
    decoder notices; the positions below are ones where Node 26 and Python 3.14 both report it (checked)."""
    cases = {"checksum": _flipped(_checksum_frame(), -1),
             "second-frame": FIXTURE + _flipped(FIXTURE, 20),
             "second-checksum-frame": FIXTURE + _flipped(_checksum_frame(), -1)}
    for pos in (12, 20, 40, 271):
        cases[f"block-{pos}"] = _flipped(FIXTURE, pos)
    paths = [write(tmp_path, k + ".zst", v) for k, v in cases.items()]
    for k, r in zip(cases, run(paths, decoder=route)):
        assert (k, r.status, r.why, r.lines) == (k, "fail", "corrupt", [])


def _frame_at(boundary_offset: int, frame: bytes) -> bytes:
    """A file in which `frame` starts so that file offset 65536 (where Node's file stream cuts its first block) falls
    `boundary_offset` bytes into it; what comes before is one skippable frame."""
    pad = 65536 - boundary_offset - 8
    return _skippable(b"\0" * pad) + frame


@pytest.mark.parametrize("which", ["checksum", "fixture"])
def test_a_frame_header_cut_by_the_read_block_edge_at_any_byte_reads_the_same(route, tmp_path, which):
    """Magic number, descriptor, content size, block header, data and checksum each land on the 64 KiB edge once."""
    frame = _checksum_frame() if which == "checksum" else FIXTURE
    want = CHECKSUM_LINES if which == "checksum" else WANT
    offsets = range(1, len(frame)) if which == "checksum" else (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 100, 300, 364, 365, 366)
    paths = [write(tmp_path, f"o{k}.zst", _frame_at(k, frame)) for k in offsets]
    for k, r in zip(offsets, run(paths, decoder=route)):
        assert (k, r.status, r.why, r.lines) == (k, "ok", "", want)


def _dense(lines: int, size: int) -> bytes:
    """`lines` lines of `size` letters 'a', as RLE blocks (a few bytes each): a small file that decodes to a lot."""
    def block(last, kind, n):
        return (last | kind << 1 | n << 3).to_bytes(3, "little")
    body = b"".join(block(0, 1, size) + b"a" + block(0, 0, 1) + b"\n" for _ in range(lines))
    return b"\x28\xb5\x2f\xfd\x00\x38" + body + block(1, 0, 0)


def test_a_dense_file_ends_at_the_size_limit(route, tmp_path):
    f = write(tmp_path, "dense.zst", _dense(3000, 100000))               # a few KB on disk, 300 MB decoded
    [r] = run([f], needles=["aaaa"], decoder=route, limits=Limits(out_bytes=4 << 20))
    assert (r.status, r.why, r.lines) == ("fail", "out_limit", [])


def test_a_node_whose_check_hangs_says_so_instead_of_hanging(tmp_path):
    """The built-in check has a time limit (5 s; a test-only field of the request makes it short here). A stream that
    never finishes must end in `@@nozstd selfcheck`, and the process must end."""
    _need_node()
    argv, extra = _REAL_NODE()
    pre = tmp_path / "hang.js"
    pre.write_text("const z=require('zlib'),{Writable}=require('stream');"
                   "Object.defineProperty(z,'createZstdDecompress',{configurable:true,enumerable:true,writable:true,"
                   "value:function(){return new Writable({write(){}})}});", encoding="utf-8")
    req = json.dumps({"files": [], "needles": [], "max_line": 1000, "file_timeout_ms": 1000, "out_limit": 1000,
                      "sc_ms": 300}).encode() + b"\n"
    env = {k: v for k, v in os.environ.items() if k != "NODE_OPTIONS"}
    cp = subprocess.run([*argv, "-r", str(pre), "-e", zstdlines.SCRIPT], input=req, capture_output=True, timeout=60,
                        cwd=str(Path.home()), env={**env, **extra})
    assert cp.stdout == b"@@nozstd selfcheck\n" and cp.returncode == 3


def test_bytes_after_the_last_frame_are_corrupt(route, tmp_path):
    [r] = run([write(tmp_path, "a.zst", FIXTURE + b"zzzzzzzz")], decoder=route)
    assert (r.status, r.why) == ("fail", "corrupt")


def test_a_node_whose_stream_swallows_every_error_is_caught_by_the_check_and_not_used(tmp_path, monkeypatch):
    """Such a stream reads a damaged frame without a word: the built-in check includes one, so this Node is a Node
    with no decoder (and a cut-off or damaged file is never reported as read)."""
    _need_node()
    quirks = ROOT / "tests" / "fakes" / "node_stream_quirks.js"
    argv, extra = _REAL_NODE()
    monkeypatch.setattr(context_share, "_node", lambda: ([*argv, "-r", str(quirks)], extra))
    monkeypatch.setattr(zstdlines, "_BAD_NODES", {})
    paths = [write(tmp_path, "ok.zst", FIXTURE), write(tmp_path, "cut.zst", FIXTURE[:len(FIXTURE) // 2]),
             write(tmp_path, "bad.zst", _flipped(_checksum_frame(), -1))]
    got = run(paths, decoder="node")
    assert [(r.status, r.why, r.lines) for r in got] == [("fail", "no_decoder", [])] * 3
    assert list(zstdlines._BAD_NODES.values()) == [zstdlines.NOZSTD_WHY["selfcheck"]]


def test_bad_files_each_get_their_own_result_and_the_rest_still_read(route, tmp_path):
    cut = raw_zstd(b"".join(x.encode() + b"\n" for x in WANT))
    paths = [write(tmp_path, "0.zst", b"this is not zstd at all"), write(tmp_path, "1.zst", FIXTURE),
             write(tmp_path, "2.zst", b""), write(tmp_path, "3.zst", FIXTURE[:len(FIXTURE) // 2]),
             tmp_path / "4-missing.zst", write(tmp_path, "5.zst", cut[:len(cut) - 40]),
             write(tmp_path, "6.zst", FIXTURE)]
    got = [(r.path.name, r.status, r.why) for r in run(paths, decoder=route)]
    assert got == [("0.zst", "fail", "corrupt"), ("1.zst", "ok", ""), ("2.zst", "ok", ""),
                   ("3.zst", "partial", "truncated"), ("4-missing.zst", "fail", "unreadable"),
                   ("5.zst", "partial", "truncated"), ("6.zst", "ok", "")]
    res = run(paths, decoder=route)
    assert res[0].lines == [] and res[2].lines == [] and res[6].lines == WANT
    # a cut-off file gives back whole lines only, however many a decoder had out before it ended (it differs)
    assert res[5].lines == WANT[:len(res[5].lines)] and len(res[5].lines) < len(WANT)
    assert res[3].lines == WANT[:len(res[3].lines)]


def _lines_file(tmp_path, max_line):
    ok = '{"type":"token_count","n":%d}'
    exact = ('{"type":"token_count","pad":"' + "p" * 2000)[:max_line - 2] + '"}'
    assert len(exact) == max_line
    long_needle = '{"type":"token_count","pad":"' + "x" * (max_line * 3) + '"}'
    long_far = '{"pad":"' + "y" * 5000 + '","type":"token_count"}'      # its needle starts after the first 4 KB
    long_plain = '{"pad":"' + "z" * (max_line * 3) + '"}'
    rows = [ok % 1, long_plain, exact, long_needle, long_far, ok % 2, "", "no newline at the end " + '"token_count"']
    data = "\n".join(rows).encode("utf-8")
    return write(tmp_path, "long.zst", raw_zstd(data)), [ok % 1, exact, ok % 2, rows[-1]]


def test_over_long_lines_are_judged_by_their_first_4_kb_and_never_read_whole(route, tmp_path):
    f, want = _lines_file(tmp_path, 1000)
    [r] = run([f], decoder=route, limits=Limits(max_line=1000))
    assert (r.status, r.why) == ("partial", "long_needle")       # one over-long line starts with a needle
    assert r.lines == want                                       # a line of exactly max_line is kept, longer is not
    assert r.dropped_long == 2 and r.total_lines == 8            # the plain one and the one whose needle is too far


def test_without_a_needle_in_a_long_line_the_file_is_ok(route, tmp_path):
    rows = ['{"type":"token_count"}', '{"pad":"' + "z" * 5000 + '"}', '{"type":"token_count","n":2}']
    f = write(tmp_path, "a.zst", raw_zstd(("\n".join(rows) + "\n").encode()))
    [r] = run([f], decoder=route, limits=Limits(max_line=1000))
    assert (r.status, r.why, r.dropped_long) == ("ok", "", 1) and r.lines == [rows[0], rows[2]]


def test_time_and_size_limits_are_per_file_and_leave_the_next_file_alone(route, tmp_path):
    f = write(tmp_path, "a.zst", FIXTURE)
    assert [(r.status, r.why) for r in run([f], decoder=route, limits=Limits(file_s=-1))] == [
        ("fail", "file_timeout")]
    assert [(r.status, r.why) for r in run([f], decoder=route, limits=Limits(out_bytes=10))] == [
        ("fail", "out_limit")]
    assert [r.status for r in run([f, f], decoder=route, limits=Limits(total_s=-1))] == ["fail", "fail"]
    assert {r.why for r in run([f, f], decoder=route, limits=Limits(total_s=-1))} == {"total_timeout"}
    assert run([f], decoder=route)[0].lines == WANT                # and the limits were the only reason


def test_the_size_limit_also_counts_a_last_line_without_a_newline(route, tmp_path):
    f = write(tmp_path, "a.zst", raw_zstd(b'{"type":"token_count","pad":"0123456789"}'))
    assert [(r.status, r.why) for r in run([f], decoder=route, limits=Limits(out_bytes=10))] == [
        ("fail", "out_limit")]
    assert run([f], decoder=route)[0].status == "ok"


def test_a_big_file_comes_back_in_several_blocks_unchanged(route, tmp_path):
    rows = ['{"type":"token_count","i":%d,"pad":"%s"}' % (i, "q" * 60) for i in range(40000)]
    f = write(tmp_path, "big.zst", raw_zstd(("\n".join(rows) + "\n").encode()))      # about 3.4 MB of lines
    [r] = run([f], decoder=route)
    assert r.status == "ok" and r.lines == rows


def test_bytes_that_are_not_utf8_are_replaced_like_read_text_does(route, tmp_path):
    f = write(tmp_path, "a.zst", raw_zstd(b'{"type":"token_count","x":"\xff\xfe"}\n'))
    [r] = run([f], decoder=route)
    assert r.lines == ['{"type":"token_count","x":"��"}']


def test_both_routes_give_the_same_answer(tmp_path):
    if not (_node_has_zstd() and zstdlines._py_zstd() is not None):
        pytest.skip("needs both routes")
    f, _ = _lines_file(tmp_path, 1000)
    paths = [f, write(tmp_path, "a.zst", FIXTURE), write(tmp_path, "b.zst", b"not zstd")]
    lim = Limits(max_line=1000)
    key = lambda rs: [(r.status, r.why, r.lines, r.total_lines, r.dropped_long) for r in rs]  # noqa: E731
    assert key(run(paths, decoder="node", limits=lim)) == key(run(paths, decoder="py314", limits=lim))


# --------------------------------------------------------------------------- the framing, with a fake Node
@pytest.fixture
def fake(tmp_path, monkeypatch):
    log = tmp_path / "fake-node.log"
    monkeypatch.setenv("FAKE_NODE_LOG", str(log))
    monkeypatch.delenv("FAKE_NODE_MODE", raising=False)
    monkeypatch.setenv("CCX_ZSTD_DECODER", "auto")              # a machine that has only this "Node"
    monkeypatch.setattr(zstdlines, "_py_zstd", lambda: None)
    monkeypatch.setattr(zstdlines, "_BAD_NODES", {})             # what one test learns about this "Node" stays there
    monkeypatch.setattr(context_share, "_node", lambda: ([sys.executable, str(FAKE_NODE)], {}))

    class Fake:
        started = property(lambda self: len(Path(str(log) + ".started").read_text(encoding="utf-8").split())
                           if Path(str(log) + ".started").exists() else 0)    # processes started, in any mode
        starts = property(lambda self: [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]
                          if log.exists() else [])

        def file(self, name, **spec):
            p = tmp_path / name
            p.write_text(json.dumps(spec), encoding="utf-8")
            return p
    return Fake()


def alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)
        if not h:
            return False
        code = ctypes.c_ulong()
        k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return code.value == 259
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def gone(pid: int) -> bool:
    for _ in range(200):               # the system takes a moment to let go of a killed process; nothing else waits
        if not alive(pid):
            return True
        time.sleep(0.05)
    return False


def test_the_node_script_is_safe_for_cmd_exe():
    s = zstdlines.SCRIPT
    assert not any(c in s for c in '"%!\n\r')
    assert "createZstdDecompress" in s and "@@nozstd" in s


def test_lines_come_back_by_the_length_even_when_they_look_like_protocol(fake):
    tricky = ['{"type":"token_count","m":"@@end 0 ok 9 9 0"}', '{"type":"token_count","m":"@@data 1 5\\nabcde"}']
    a = fake.file("a", lines=tricky)
    b = fake.file("b", lines=['{"type":"turn_context"}', '{"type":"other"}'], end="ok 2 2 0")
    ra, rb = run([a, b])
    assert (ra.status, ra.lines, ra.path) == ("ok", tricky, a)
    assert rb.lines == ['{"type":"turn_context"}']                 # the filter is applied again on our side
    assert len(fake.starts) == 1


def test_a_file_in_several_blocks_is_one_result(fake):
    rows = ['{"type":"token_count","i":%d}' % i for i in range(7)]
    [r] = run([fake.file("a", lines=rows, chunks=[1, 4, 0, 2])])
    assert r.lines == rows and r.total_lines == 7


def test_what_node_says_about_a_file_is_passed_on_and_does_not_touch_the_next(fake):
    rows = ['{"type":"token_count","i":1}']
    got = run([fake.file("a", lines=rows, end="partial truncated 3 1 0"), fake.file("b", end="fail corrupt"),
               fake.file("c", lines=rows, end="partial long_needle 2 1 1"), fake.file("d", end="fail file_timeout"),
               fake.file("e", lines=rows)])
    assert [(r.status, r.why, len(r.lines)) for r in got] == [
        ("partial", "truncated", 1), ("fail", "corrupt", 0), ("partial", "long_needle", 1),
        ("fail", "file_timeout", 0), ("ok", "", 1)]
    assert len(fake.starts) == 1 and got[2].dropped_long == 1


def test_a_crash_in_the_middle_retries_that_file_once_in_a_new_process(fake, tmp_path):
    rows = ['{"type":"token_count","i":1}']
    files = [fake.file("a", lines=rows), fake.file("b", lines=rows, die=True, once=str(tmp_path / "died")),
             fake.file("c", lines=rows)]
    got = run(files)
    assert [(r.path.name, r.status) for r in got] == [("a", "ok"), ("b", "ok"), ("c", "ok")]
    assert [s["files"] for s in fake.starts] == [["a", "b", "c"], ["b"], ["c"]]       # batch, retry, the rest


@pytest.mark.parametrize("breakage", [{"die": True}, {"garble": True}, {"seq": 7}, {"end": "what is this"},
                                      {"end": "ok 5 9 0"}, {"claim_delta": 10},
                                      {"claim_delta": 5 << 20}])
def test_a_file_that_breaks_the_output_every_time_fails_alone(fake, breakage):
    rows = ['{"type":"token_count","i":1}']
    files = [fake.file("a", lines=rows), fake.file("b", lines=rows, **breakage), fake.file("c", lines=rows)]
    got = run(files)
    assert [(r.path.name, r.status, r.why) for r in got] == [("a", "ok", ""), ("b", "fail", "crash"),
                                                              ("c", "ok", "")]
    assert got[0].lines == rows and got[2].lines == rows
    assert [s["files"] for s in fake.starts] == [["a", "b", "c"], ["b"], ["c"]]


def test_the_batch_size_decides_how_many_files_one_process_gets(fake):
    files = [fake.file(f"f{i}") for i in range(5)]
    assert [r.status for r in run(files, limits=Limits(batch=2))] == ["ok"] * 5
    assert [s["files"] for s in fake.starts] == [["f0", "f1"], ["f2", "f3"], ["f4"]]


def test_the_request_carries_the_needles_and_limits_and_not_node_options(fake, monkeypatch):
    monkeypatch.setenv("NODE_OPTIONS", "--max-old-space-size=64")
    run([fake.file("a")], needles=['"x"', '"y"'], limits=Limits(max_line=123, file_s=7, out_bytes=99))
    [s] = fake.starts
    assert s["node_options"] is False
    assert s["req"]["needles"] == ['"x"', '"y"'] and s["req"]["max_line"] == 123
    assert (s["req"]["file_timeout_ms"], s["req"]["out_limit"]) == (7000, 99)
    assert s["script"] == zstdlines.SCRIPT


def test_a_node_without_zstd_or_one_that_says_nothing_is_no_decoder_and_nothing_is_remembered(fake, monkeypatch):
    files = [fake.file("a"), fake.file("b")]
    for n, mode in enumerate(("nozstd", "silent"), 1):
        zstdlines._BAD_NODES.clear()                  # "nozstd" is remembered; without this the second round starts nothing
        monkeypatch.setenv("FAKE_NODE_MODE", mode)
        got = run(files)
        assert [(r.status, r.why, r.lines) for r in got] == [("fail", "no_decoder", [])] * 2
        assert fake.started == n, mode                # a process really was started for this mode
    assert zstdlines.RUN_WHY == ("no_decoder", "total_timeout") and "crash" in zstdlines.FILE_WHY


def test_a_node_that_loses_zstd_after_starting_keeps_what_it_gave_and_the_rest_is_no_decoder(fake):
    rows = ['{"type":"token_count","i":1}']
    got = run([fake.file("a", lines=rows), fake.file("b", lines=rows, nozstd=True), fake.file("c", lines=rows)])
    assert [(r.path.name, r.status, r.why) for r in got] == [("a", "ok", ""), ("b", "fail", "no_decoder"),
                                                              ("c", "fail", "no_decoder")]
    assert got[0].lines == rows and len(fake.starts) == 1


def test_a_node_that_fails_its_own_check_is_remembered_as_no_decoder_and_describe_says_why(fake, monkeypatch):
    assert zstdlines.decoder_available() == "node" and "Node" in zstdlines.describe()
    monkeypatch.setenv("FAKE_NODE_MODE", "nozstd")                 # this fake says `@@nozstd selfcheck` at once
    assert [r.why for r in run([fake.file("a")])] == ["no_decoder"]
    assert zstdlines.decoder_available() == "none"                # no more tries in this process
    assert "built-in check" in zstdlines.describe() and "Node found" in zstdlines.describe()
    assert [r.why for r in run([fake.file("b")])] == ["no_decoder"]
    assert fake.started == 1                                      # the second run started nothing: remembered


def test_no_node_at_all_is_no_decoder(monkeypatch, tmp_path):
    monkeypatch.setattr(context_share, "_node", lambda: None)
    assert [(r.status, r.why) for r in run([tmp_path / "a"], decoder="node")] == [("fail", "no_decoder")]
    assert [(r.status, r.why) for r in run([tmp_path / "a"], decoder="none")] == [("fail", "no_decoder")]


def test_the_total_time_ends_our_node_keeps_what_was_read_and_marks_the_rest(fake, monkeypatch):
    clock = {"jump": 0.0}                         # the clock the module reads, moved by the test: no waiting for time
    monkeypatch.setattr(zstdlines, "time", types.SimpleNamespace(monotonic=lambda: time.monotonic() + clock["jump"]))
    rows = ['{"type":"token_count","i":1}']
    files = [fake.file("a", lines=rows), fake.file("b", lines=rows, hang=True), fake.file("c", lines=rows)]
    gen = iter_rollouts(files, NEEDLES, limits=Limits(total_s=600))
    with contextlib.closing(gen):
        first = next(gen)                         # a is read; b makes the fake wait to be killed
        clock["jump"] = 10_000.0                  # the 10 minutes are over
        got = [first, *gen]
    assert [(r.path.name, r.status, r.why) for r in got] == [("a", "ok", ""), ("b", "fail", "total_timeout"),
                                                              ("c", "fail", "total_timeout")]
    assert got[0].lines == rows
    assert len(fake.starts) == 1 and gone(fake.starts[0]["pid"])


def test_stopping_early_ends_the_process_we_started(fake):
    files = [fake.file("a", lines=['{"type":"token_count"}']), fake.file("b", hang=True)]
    gen = iter_rollouts(files, NEEDLES)
    with contextlib.closing(gen):                 # whatever fails below, the fake Node does not outlive the test
        first = next(gen)
        assert first.status == "ok"
        [start] = fake.starts
        assert alive(start["pid"])
        gen.close()                               # what a caller (or a KeyboardInterrupt unwinding it) does
        assert gone(start["pid"])


def test_a_generator_never_started_starts_nothing(fake):
    iter_rollouts([fake.file("a")], NEEDLES)
    assert fake.starts == []


# --------------------------------------------------------------------------- which decoder, and the off switch
def test_the_tests_start_with_the_decoder_off(monkeypatch):
    assert os.environ["CCX_ZSTD_DECODER"] == "none"           # tests/conftest.py
    assert zstdlines.decoder_available() == "none"
    assert "CCX_ZSTD_DECODER=none" in zstdlines.describe()


@pytest.mark.parametrize("value", ["", "auto", "py314", "node", "NONE", "0", "off"])
def test_only_none_switches_it_off(value, monkeypatch):
    monkeypatch.setenv("CCX_ZSTD_DECODER", value)
    monkeypatch.setattr(zstdlines, "_py_zstd", lambda: None)
    monkeypatch.setattr(context_share, "_node", lambda: (["node"], {}))
    assert zstdlines.decoder_available() == "node"


def test_the_choice_follows_what_is_there_and_starts_no_process(monkeypatch):
    monkeypatch.delenv("CCX_ZSTD_DECODER")
    for name in ("Popen", "run", "check_output"):
        monkeypatch.setattr(subprocess, name, lambda *a, **k: pytest.fail("a process was started"))
    monkeypatch.setattr(context_share, "_node", lambda: (["node"], {}))
    monkeypatch.setattr(zstdlines, "_py_zstd", lambda: object())
    assert zstdlines.decoder_available() == "py314"
    monkeypatch.setattr(zstdlines, "_py_zstd", lambda: None)
    assert zstdlines.decoder_available() == "node"
    assert "Node" in zstdlines.describe()
    monkeypatch.setattr(context_share, "_node", lambda: None)
    assert zstdlines.decoder_available() == "none"
    assert "Node 22.15" in zstdlines.describe()
    monkeypatch.setenv("CCX_ZSTD_DECODER", "none")
    monkeypatch.setattr(zstdlines, "_py_zstd", lambda: object())
    assert zstdlines.decoder_available() == "none"


def test_the_doctor_says_which_decoder_it_would_use(tmp_path):
    """`ccx doctor` runs `--version` and a login check on every agent CLI it finds on PATH; this one is started with an
    empty PATH (and CCX_NO_LOCATE), so it finds none, and the test checks that it found none."""
    empty = tmp_path / "empty-path"
    empty.mkdir()
    env = {**os.environ, "CCX_NO_QUOTA_PROBE": "1", "CCX_NO_BENCH_REFRESH": "1", "PYTHONUTF8": "1",
           "PATH": str(empty), "CCX_NO_LOCATE": "1"}
    for var in [k for k in env if k.startswith("CCX_") and k.endswith("_BIN")] + ["CCX_NODE"]:
        env.pop(var, None)
    # before anything is started: with exactly this environment no agent CLI can be found
    from unittest import mock

    from ccx import runners
    from ccx.agents import NAMES
    with mock.patch.dict(os.environ, env, clear=True):
        assert [n for n in NAMES if runners.find_bin(n) is not None] == []

    def row(e):
        r = subprocess.run([sys.executable, str(ROOT / "ccx.py"), "doctor"], cwd=tmp_path, env=e, timeout=120,
                           capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL)
        out = r.stdout.splitlines()
        why = f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}"
        assert any(x.startswith("claude CLI") and "not on PATH" in x for x in out), why     # so no real CLI was run
        assert any(x.startswith("codex CLI") and "not on PATH" in x for x in out), why
        # a CLI that was found has a row `<name> CLI [(optional)]  ok|WARN|FAIL <version>`; none may have one
        assert [x for x in out if any(x.startswith(f"{n} CLI") and "not on PATH" not in x for n in NAMES)] == [], why
        return [x for x in out if x.startswith("zstd decoder")]
    [off] = row(env)
    assert "info" in off and "CCX_ZSTD_DECODER=none" in off
    del env["CCX_ZSTD_DECODER"]
    [auto] = row(env)
    assert "info" in auto and "CCX_ZSTD_DECODER" not in auto


# --------------------------------------------------------------------------- a node that is a Windows .cmd shim
def _shim(tmp_path, target: list[str]) -> Path:
    p = tmp_path / "shim" / "node.cmd"
    p.parent.mkdir()
    p.write_text("@" + " ".join(f'"{x}"' for x in target) + " %*\r\n", encoding="ascii")
    return p


@win
def test_a_cmd_shim_gets_the_script_whole_and_its_whole_tree_is_ended(fake, tmp_path, monkeypatch):
    shim = _shim(tmp_path, [sys.executable, str(FAKE_NODE)])
    monkeypatch.setattr(context_share, "_node", lambda: ([str(shim)], {}))
    rows = ['{"type":"token_count","i":1}']
    gen = iter_rollouts([fake.file("a", lines=rows), fake.file("b", hang=True)], NEEDLES)
    assert next(gen).lines == rows
    [start] = fake.starts
    assert start["script"] == zstdlines.SCRIPT           # cmd.exe did not change a character of it
    assert alive(start["pid"])                           # the real program, behind cmd.exe, is running
    gen.close()
    assert gone(start["pid"])                            # taskkill /T reached past the shim


@win
def test_a_real_node_behind_a_cmd_shim_decodes_the_fixture(tmp_path, monkeypatch):
    _need_node()
    real = _REAL_NODE()[0]
    monkeypatch.setattr(context_share, "_node", lambda: ([str(_shim(tmp_path, real))], {}))
    [r] = run([write(tmp_path, "a.zst", FIXTURE)], decoder="node")
    assert (r.status, r.lines) == ("ok", WANT)
