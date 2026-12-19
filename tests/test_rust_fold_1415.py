"""#1415 step 4: `ccx-rollouts fold` reads compressed Codex session files and adds up what ccx/rolloutcache.py keeps of
them; ccx/rustfold.py runs it. Off by default. The rule the tests are about: for every file the Rust program either
gives exactly the record the Python code gives, or says `defer`, and then the Python code reads that file as before.
It answers only for a file it read in full ("ok"): the two older routes do not agree with each other on what to call a
damaged or over-long file, so there is no one answer to match.
A different answer is never acceptable; a defer only costs time.

The files here are made up. The tests that need the program build it (see tests/test_rust_workspace_1415.py: skipped
without a working cargo, a failure with CCX_TEST_REQUIRE_CARGO=1)."""
from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ccx import rolloutcache, usage, zstdlines
from test_rust_workspace_1415 import cargo  # noqa: F401  (a fixture)
from test_zstd_rollouts_904 import FIXTURE, PLAIN, raw_zstd, route  # noqa: F401  (route is a fixture)

SID = "00000000-0000-4000-8000-000000000001"
LIMITS = zstdlines.Limits()


@pytest.fixture(scope="module")
def exe(cargo):  # noqa: F811
    r = cargo("build", "--release", "--workspace", "--locked")
    assert r.returncode == 0, r.stderr[-3000:]
    return next(p for p in (cargo.target / "release").iterdir()
                if p.stem == "ccx-rollouts" and p.suffix in ("", ".exe"))


def ask(exe, files, **over):
    """One run of the program -> its answers, one per file, in the order of the files."""
    req = {"v": 1, "files": [str(f) for f in files], "threads": 2, "max_line": LIMITS.max_line,
           "file_timeout_ms": int(LIMITS.file_s * 1000), "out_limit": LIMITS.out_bytes, **over}
    r = subprocess.run([str(exe), "fold"], input=json.dumps(req).encode("ascii"), capture_output=True, timeout=120)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")[-2000:]
    rows = [json.loads(x) for x in r.stdout.split(b"\n")[:-1]]
    assert rows[0]["hello"] == "ccx-rollouts" and rows[0]["protocol"] == 1
    assert rows[-1] == {"done": len(files)}
    assert [x["i"] for x in rows[1:-1]] == list(range(len(files)))
    return rows[1:-1]


def python_record(path: Path, plain: bytes) -> dict:
    """What ccx makes of these plain lines today, with no decoder involved."""
    lines = [x.decode("utf-8", "replace") for x in plain.split(b"\n")]
    lines = [x for x in lines if any(n in x for n in rolloutcache.NEEDLES)]
    return rolloutcache._fold(zstdlines.RolloutResult(path, "ok", "", lines, 0, 0))


def exact(rec: dict) -> str:
    """The record as it goes into the cache file: 1 and 1.0 and True are three different things."""
    return json.dumps({k: rec[k] for k in ("status", "why", "events", "quota")}, sort_keys=True)


def line(typ, payload, ts="2026-01-01T00:00:00.000Z", **more):
    return json.dumps({"timestamp": ts, "type": typ, "payload": payload, **more}, separators=(",", ":"))


def meta(ts="2026-01-01T00:00:00.000Z", **more):
    return line("session_meta", {"id": SID, "timestamp": ts, **more}, ts)


def count(total=None, last=None, ts="2026-01-01T00:00:05.000Z", limits=None, **more):
    info = {**({"total_token_usage": total} if total is not None else {}),
            **({"last_token_usage": last} if last is not None else {})}
    return line("event_msg", {"type": "token_count", "info": info, **({"rate_limits": limits} if limits else {})},
                ts, **more)


def tok(i, c, o, **more):
    return {"input_tokens": i, "cached_input_tokens": c, "output_tokens": o, **more}


ORDINARY = {            # shapes Codex writes: each must be answered, not deferred
    "fixture": PLAIN.decode("utf-8"),
    "growth": "\n".join([meta(), line("turn_context", {"model": "m-1"}), count(tok(10, 4, 1)), count(tok(10, 4, 1)),
                         line("turn_context", {"model": "m-2"}), count(tok(25, 14, 3), ts="2026-01-01T00:01:00Z")]) + "\n",
    "counter reset": "\n".join([meta(), count(tok(100, 40, 10)), count(tok(5, 0, 1)), count(tok(9, 2, 2))]),
    "older logs, last only": "\n".join([meta(), count(last=tok(7, 1, 1)), count(last=tok(7, 1, 1)),
                                        count(last=tok(8, 1, 1)), count()]),
    "inherited history": "\n".join([meta("2026-01-02T00:00:00Z"), count(tok(50, 10, 5), ts="2026-01-01T10:00:00Z"),
                                    count(tok(80, 20, 9), ts="2026-01-02T00:00:01Z")]),
    "two metas": "\n".join([meta(), count(tok(1, 0, 1)), meta("2026-01-03T00:00:00Z"), count(tok(9, 0, 2)),
                            count(tok(19, 0, 3), ts="2026-01-03T00:00:09Z")]),
    "sub-agent": "\n".join([meta(source={"subagent": {"thread_spawn": {"parent_thread_id": "p-1"}}}),
                            count(tok(3, 1, 1))]),
    "source is text": "\n".join([meta(source="cli"), count(tok(3, 1, 1))]),
    "quota windows": "\n".join([meta(), count(tok(3, 1, 1), limits={
        "primary": {"used_percent": 3.0, "window_minutes": 300, "resets_at": 1767236400},
        "secondary": {"used_percent": 12, "window_minutes": 10080, "resets_at": None}}),
        count(limits={"primary": {"used_percent": 0.1 + 0.2, "window_minutes": 300}, "secondary": None})]),
    "fractions of a second": "\n".join([meta()] + [count(tok(n, 0, n), ts=f"2026-03-04T05:06:07{f}Z") for n, f in enumerate(
        ("", ".1", ".123", ".123456", ".999999", ".000001"), 1)]),
    "time zones": "\n".join([meta(), count(tok(1, 0, 1), ts="2026-06-01T02:00:00+02:00"),
                             count(tok(2, 0, 2), ts="2026-05-31T23:30:00.5-05:30")]),
    "text around it": "\n".join([meta(cwd="C:\\x\\\u00e9\u4e2d \"q\""), line("response_item", {
        "text": "someone wrote \"token_count\" here \u2028 \U0001f600"}), count(tok(4, 1, 1)), "", ""]),
    "no meta": count(tok(4, 1, 1)),
    "nothing of interest": line("event_msg", {"type": "agent_message", "message": "hi"}) + "\n",
    "empty": "",
}

ODD = {                 # shapes nobody promised: the same record, or a defer
    "not json": "\n".join([meta(), '{"token_count" oops', count(tok(4, 1, 1)), '{"type":"token_count"']),
    "not an object": "\n".join([meta(), '["token_count"]', count(tok(4, 1, 1))]),
    "payload is text": "\n".join([meta(), line("event_msg", "token_count"), count(tok(4, 1, 1))]),
    "payload is null": "\n".join([meta(), line("token_count", None), count(tok(4, 1, 1))]),
    "numbers as text": "\n".join([meta(), count(tok("12", "3", "1")), count(tok(" 14 ", "1_0", "2"))]),
    "fractions and flags": "\n".join([meta(), count(tok(12.9, 3.2, True)), count(tok(20.0, 4, 2))]),
    "nulls": "\n".join([meta(), count(tok(None, None, 3)), count({"output_tokens": 5})]),
    "negative": "\n".join([meta(), count(tok(-5, 0, 1)), count(tok(3, 9, 2))]),
    "huge": "\n".join([meta(), count(tok(2**53 + 1, 2**64 + 3, 10**30)), count(tok(2**70, 2**65, 10**31))]),
    "exponents": "\n".join([meta(), count(tok(1, 0, 1)).replace('"input_tokens":1', '"input_tokens":1e3'),
                            count(tok(2000, 0, 2), limits={"primary": {"used_percent": 5}}).replace(
                                '"used_percent":5', '"used_percent":5E-1')]),
    "nan": "\n".join([meta(), count(tok(1, 0, 1), limits={"primary": {"used_percent": 5}}).replace(
        '"used_percent":5', '"used_percent":NaN')]),
    "used_percent odd": "\n".join([meta(), count(limits={"primary": {"used_percent": "5"}}),
                                   count(limits={"secondary": {"used_percent": True, "resets_at": "soon"}})]),
    "minus zero": "\n".join([meta(), count(limits={"primary": {"used_percent": 5}}).replace(
        '"used_percent":5', '"used_percent":-0.0')]),
    "naive time": "\n".join([meta("2026-01-01T00:00:00"), count(tok(1, 0, 1), ts="2026-01-01 00:00:05")]),
    "odd times": "\n".join([meta()] + [count(tok(n, 0, 1), ts=t) for n, t in enumerate((
        "2026-02-30T00:00:00Z", "20260101T000000Z", "2026-01-01T24:00:00Z", "2026-01-01T00:00:60Z", "", None, 5,
        "2026-01-01T00:00:00,5Z", "2026-01-01T00:00:00.1234567Z", "2026-W01-1T00:00:00Z", "2026-01-01",
        "2026-01-01T00:00:00.5z", "1969-12-31T23:59:59.9Z", "0001-01-01T00:00:00+01:00"), 1)]),
    "keys twice": "\n".join([meta(), count(tok(4, 1, 1)).replace('"output_tokens":1', '"output_tokens":1,"output_tokens":8')]),
    "lone surrogate": "\n".join([meta().replace(SID, "\\ud800"), count(tok(4, 1, 1))]),
    "escaped key": "\n".join([meta(), count(tok(4, 1, 1)).replace('"input_tokens"', '"input\\u005ftokens"')]),
    "nul in the id": "\n".join([meta().replace(SID, "a\\u0000b"), count(tok(4, 1, 1))]),
    "id is a number": "\n".join([meta().replace(f'"{SID}"', "7"), count(tok(4, 1, 1))]),
    "id empty": "\n".join([meta().replace(SID, ""), count(tok(4, 1, 1))]),
    "model is a list": "\n".join([meta(), line("turn_context", {"model": ["x"]}), count(tok(4, 1, 1))]),
    "deep": "\n".join([meta(), count(tok(4, 1, 1), deep=0).replace('"deep":0', '"deep":' + "[" * 3000 + "]" * 3000)]),
    "carriage returns": "\r\n".join([meta(), count(tok(4, 1, 1)), ""]),
    "byte order mark": "\ufeff" + meta() + "\n" + count(tok(4, 1, 1)),
    "space around": "\n".join(["  " + meta() + "\t", "\u00a0" + count(tok(4, 1, 1))]),
    "subagent is text": "\n".join([meta(source={"subagent": "review"}), count(tok(4, 1, 1))]),
    "info is text": "\n".join([meta(), line("event_msg", {"type": "token_count", "info": "x"})]),
    "limits is a list": "\n".join([meta(), line("event_msg", {"type": "token_count", "rate_limits": [1]})]),
}


def _made_up(rng: random.Random) -> str:
    """A session of mostly ordinary lines with a few odd values in odd places."""
    odd = [None, True, False, "", "7", "x", 1.5, -3, 0, 2**63, 1e300, [], {}, [1], {"a": 1}]
    val = lambda good: rng.choice(odd) if rng.random() < 0.02 else good     # noqa: E731
    i = c = o = 0
    rows, t = [meta(source=val("cli"))], 1767225600
    for _ in range(rng.randrange(1, 60)):
        t += rng.randrange(-30, 90)
        ts = val(time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + rng.choice(["Z", ".5Z", ".123Z", "+00:00"]))
        kind = rng.random()
        if kind < 0.15:
            rows.append(line("turn_context", val({"model": val(rng.choice(["m-1", "m-2"]))}), ts))
        elif kind < 0.3:
            rows.append(line("event_msg", {"type": "agent_message", "message": "token_count \"token_count\""}, ts))
        else:
            i, c, o = i + rng.randrange(900), c + rng.randrange(400), o + rng.randrange(90)
            if rng.random() < 0.05:
                i = c = o = 0
            use = val(tok(val(i), val(c), val(o)))
            lim = {"primary": val({"used_percent": val(rng.random() * 100), "window_minutes": val(300),
                                   "resets_at": val(t + 99)})} if rng.random() < 0.3 else None
            rows.append(count(use, ts=ts, limits=lim) if rng.random() < 0.9 else count(last=use, ts=ts))
    return "\n".join(rows) + rng.choice(["", "\n"])


def _files(tmp_path, named: dict[str, str]):
    out = []
    for n, (name, text) in enumerate(named.items()):
        p = tmp_path / f"rollout-{n:04}.jsonl.zst"
        data = text.encode("utf-8")
        p.write_bytes(raw_zstd(data) if data else b"")
        out.append((name, p, data))
    return out


def _compare(exe, files) -> dict[str, str]:
    """name -> "same" or the defer reason; a different record fails the test."""
    out = {}
    for (name, path, plain), got in zip(files, ask(exe, [p for _, p, _ in files])):
        assert got["status"] in ("ok", "defer"), name
        if got["status"] == "defer":
            assert got["why"], name
            out[name] = got["why"]
            continue
        assert exact(got) == exact(python_record(path, plain)), name
        out[name] = "same"
    return out


# ------------------------------------------------------------------------------------------- the program's answers
def test_ordinary_sessions_are_answered_and_equal(exe, tmp_path):
    got = _compare(exe, _files(tmp_path, ORDINARY))
    # a session file without its first record holds no usage; what to call it is left to Python
    assert {k: v for k, v in got.items() if v != "same"} == dict.fromkeys(("empty", "no meta", "nothing of interest"), "no_meta")


def test_odd_sessions_are_equal_or_deferred(exe, tmp_path):
    _compare(exe, _files(tmp_path, ODD))


def test_bytes_that_are_not_utf8_are_equal_or_deferred(exe, tmp_path):
    files = []
    for n, bad in enumerate((b"\xff", b"\xc3", b"\xed\xa0\x80", b"\xf0\x9f\x98", b"\xe4\xb8")):
        plain = (meta() + "\n" + count(tok(4, 1, 1))).encode().replace(SID[:4].encode(), bad)
        p = tmp_path / f"rollout-{n}.jsonl.zst"
        p.write_bytes(raw_zstd(plain))
        files.append((repr(bad), p, plain))
    _compare(exe, files)


def test_made_up_sessions_are_equal_or_deferred(exe, tmp_path):
    rng = random.Random(1415)
    got = _compare(exe, _files(tmp_path, {f"made-up {n}": _made_up(rng) for n in range(400)}))
    assert sum(v == "same" for v in got.values()) > 100, "deferring everything proves nothing"


def test_the_answer_does_not_depend_on_the_number_of_threads(exe, tmp_path):
    rng = random.Random(7)
    paths = [p for _, p, _ in _files(tmp_path, {str(n): _made_up(rng) for n in range(60)})]
    assert ask(exe, paths, threads=1) == ask(exe, paths, threads=8)


def test_damage_is_left_to_the_other_routes(exe, tmp_path):
    def w(name, data):
        (tmp_path / name).write_bytes(data)
        return tmp_path / name
    good, two = w("good.zst", FIXTURE), w("two.zst", FIXTURE + FIXTURE)
    frame = bytes.fromhex("28b52ffd240319000061620a3a098675")                 # "ab\n" with its checksum
    bad = [w("text.zst", b"plain text, not zstd"), tmp_path / "missing.zst", w("tail.zst", FIXTURE + b"junk!"),
           w("cut.zst", FIXTURE[:200]), w("empty.zst", b""), tmp_path,
           w("sum.zst", FIXTURE + frame[:-1] + bytes([frame[-1] ^ 255])),
           w("size.zst", FIXTURE + bytes.fromhex("28b52ffd2001010000"))]      # says 1 byte, holds none
    rows = ask(exe, [good, two, w("sum-ok.zst", FIXTURE + frame), *bad])
    assert [r["status"] for r in rows] == ["ok"] * 3 + ["defer"] * len(bad)
    assert exact(rows[0]) == exact(rows[2]) == exact(python_record(good, PLAIN))
    assert exact(rows[1]) == exact(python_record(two, PLAIN + PLAIN))


def test_damaged_files_are_equal_or_deferred_against_a_real_decoder(exe, route, tmp_path):  # noqa: F811
    """A real compressed session with every single bit flipped in turn, and with one to three bytes changed, cut or
    added, read by the program and by the route ccx uses today. Whatever the program answers is what that route makes
    of the same file."""
    rng, files = random.Random(1422), []
    for bit in range(len(FIXTURE) * 8):
        data = bytearray(FIXTURE)
        data[bit >> 3] ^= 1 << (bit & 7)
        files.append(tmp_path / f"rollout-bit-{bit}.jsonl.zst")
        files[-1].write_bytes(data)
    for n in range(300):
        data = bytearray(FIXTURE * rng.choice((1, 1, 2)))
        for _ in range(rng.randint(1, 3)):
            at = rng.choice((rng.randrange(len(data)), rng.randrange(min(12, len(data)))))
            how = rng.randrange(4)
            if how == 0:
                data[at] = rng.randrange(256)
            elif how == 1:
                data[at] ^= 1 << rng.randrange(8)
            elif how == 2:
                del data[max(at, 1):]
            else:
                data[at:at] = rng.randbytes(rng.randint(1, 9))
        files.append(tmp_path / f"rollout-{n:03}.jsonl.zst")
        files[-1].write_bytes(data)
    for name, data in (("size", FIXTURE + bytes.fromhex("28b52ffd2001010000")), ("good", FIXTURE)):
        files.append(tmp_path / f"rollout-{name}.jsonl.zst")
        files[-1].write_bytes(data)
    old = [rolloutcache._fold(r) for r in zstdlines.iter_rollouts(files, rolloutcache.NEEDLES, decoder=route)]
    new = ask(exe, files)
    assert old[-1]["status"] == new[-1]["status"] == "ok"
    wrong = [(f.name, n, o) for f, n, o in zip(files, new, old) if n["status"] != "defer" and exact(n) != exact(o)]
    assert wrong == []


def test_blocks_at_their_size_limit_are_equal_or_deferred(exe, route, tmp_path):  # noqa: F811
    """A block may unpack to 128 KB, or to the window if that is smaller. zstd refuses more; ruzstd does not look."""
    def block(kind, n, body):
        return (1 | kind << 1 | n << 3).to_bytes(3, "little") + body

    def literals(n):                        # a compressed block: one space n times, no sequences
        return block(2, 5, bytes([1 | 3 << 2 | (n & 15) << 4, n >> 4 & 255, n >> 12]) + b" \0")
    k, small, large = 1024, b"\x28\xb5\x2f\xfd\0\0", b"\x28\xb5\x2f\xfd\0\x58"           # windows of 1 KB and 2 MB
    good = [small + block(0, k, b" " * k), small + block(1, k, b" "), small + literals(k), large + block(1, 128 * k, b" "),
            large + literals(128 * k), large + block(0, 0, b"")]
    bad = [small + block(0, k + 1, b" " * (k + 1)), small + block(1, k + 1, b" "), small + literals(k + 1),
           large + block(1, 128 * k + 1, b" "), large + literals(128 * k + 1), large + literals(200_000),
           large + block(3, 0, b""), large + block(3, 1, b" "),                        # a reserved kind of block
           # in one segment the window is the content, one byte here; the block takes three to say it
           bytes.fromhex("28b52ffd24011d00000861005b6e8ca9")]
    files = []
    for n, frame in enumerate(good + bad):
        files.append(tmp_path / f"rollout-{n}.jsonl.zst")
        files[-1].write_bytes(FIXTURE + frame)
    old = [rolloutcache._fold(r) for r in zstdlines.iter_rollouts(files, rolloutcache.NEEDLES, decoder=route)]
    new = ask(exe, files)
    assert [r["status"] for r in old] == ["ok"] * len(good) + ["fail"] * len(bad)
    assert [r["status"] for r in new] == ["ok"] * len(good) + ["defer"] * len(bad)
    assert [exact(r) for r in new[:len(good)]] == [exact(r) for r in old[:len(good)]]


def test_limits_are_kept(exe, tmp_path):
    """An over-long line without a needle in its first 4 KB is skipped, as zstdlines does; one with a needle there, and
    too much to keep, are left to the other routes."""
    def status(text, **over):
        p = tmp_path / "x.jsonl.zst"
        p.write_bytes(raw_zstd(text.encode()))
        return ask(exe, [p], **over)[0]["status"]
    base = meta() + "\n" + count(tok(4, 1, 1)) + "\n"
    late = base + json.dumps({"pad": "x" * 9000, "token_count": 1})
    early = base + json.dumps({"token_count": 1, "pad": "x" * 9000})
    assert (status(late, max_line=5000), status(early, max_line=5000)) == ("ok", "defer")
    assert (status(base), status(base, out_limit=10)) == ("ok", "defer")


def test_wrong_requests_are_refused(exe):
    for body in (b"", b"[]", b'{"v":2,"files":[]}', b'{"v":1}', b'{"v":1,"files":"x"}'):
        r = subprocess.run([str(exe), "fold"], input=body, capture_output=True, timeout=30)
        assert r.returncode == 2 and r.stdout == b"" and r.stderr.strip(), body


def test_the_program_writes_nothing_and_says_no_paths(exe, tmp_path):
    d = tmp_path / "private-folder"
    d.mkdir()
    p = d / "x.jsonl.zst"
    p.write_bytes(FIXTURE)
    before = {f: f.stat().st_mtime_ns for f in d.rglob("*")}
    r = subprocess.run([str(exe), "fold"], input=json.dumps({"v": 1, "files": [str(p), str(d / "none")]}).encode(),
                       capture_output=True, timeout=30, cwd=d)
    assert r.returncode == 0 and {f: f.stat().st_mtime_ns for f in d.rglob("*")} == before
    assert b"private-folder" not in r.stdout + r.stderr


# ------------------------------------------------------------------------------------------------ the Python side
FAKE = '''
import json, sys, time
req = json.loads(sys.stdin.buffer.read())
mode = {mode!r}
def say(o): sys.stdout.write(json.dumps(o) + "\\n"); sys.stdout.flush()
if mode == "silent": sys.exit(0)
if mode == "hang": time.sleep(600)
say({{"hello": "ccx-rollouts", "protocol": 99 if mode == "protocol" else 1, "version": "0"}})
for i, f in enumerate(req["files"]):
    if mode == "dies" and i == 1: sys.exit(9)
    if mode == "garbage" and i == 1: sys.stdout.write("what is this\\n"); continue
    if mode == "order": i = len(req["files"]) - 1 - i
    if mode == "defer": say({{"i": i, "status": "defer", "why": "test"}}); continue
    row = {{"i": i, "status": "ok", "why": "", "events": [[1.5, "s", None, "from-rust", 1, 2, 3]], "quota": []}}
    if mode == "shape": row["events"] = [[1.5, 7]]
    if mode == "verdict": row |= {{"status": "fail", "why": "corrupt", "events": []}}
    say(row)
say({{"done": len(req["files"])}})
'''


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """ccx with the Rust reader switched on and a stand-in program; the old route is a stand-in too, and counted."""
    from ccx import rustfold
    old: list[Path] = []

    def iter_rollouts(paths, needles, **kw):
        for p in paths:
            old.append(Path(p))
            yield zstdlines.RolloutResult(Path(p), "ok", "", [meta(), line("turn_context", {"model": "from-python"}),
                                                              count(tok(5, 1, 1))], 3, 0)
    monkeypatch.setattr(zstdlines, "decoder_available", lambda: "node")
    monkeypatch.setattr(zstdlines, "iter_rollouts", iter_rollouts)
    root = tmp_path / "sessions"
    root.mkdir()
    files = []
    for n in range(4):
        f = root / f"rollout-{n}.jsonl.zst"
        f.write_bytes(FIXTURE)
        files.append(f)

    def go(mode, **kw):
        rolloutcache.forget()
        old.clear()
        prog = tmp_path / f"fake-{mode}.py"
        prog.write_text(FAKE.format(mode=mode), encoding="utf-8")
        monkeypatch.setattr(rustfold, "program", lambda: [sys.executable, str(prog)])
        got = list(rolloutcache.read(root, files, tmp_path / "cache" / mode))
        assert [f for f, _ in got] == files
        return [rec["events"][0][3] if rec["events"] else rec["why"] for _, rec in got], list(old)
    go.files = files
    return go


def test_good_answers_are_used_and_cached_like_the_others(fake, tmp_path):
    models, old = fake("ok")
    assert models == ["from-rust"] * 4 and old == []
    kept = [json.loads(f.read_text(encoding="utf-8")) for f in (tmp_path / "cache" / "ok").glob("*.json")]
    assert len(kept) == 4 and all(k["v"] == rolloutcache.FOLD_VERSION and k["status"] == "ok" for k in kept)


@pytest.mark.parametrize("mode", ["silent", "protocol", "defer"])
def test_without_a_usable_answer_every_file_is_read_the_old_way(fake, mode):
    models, old = fake(mode)
    assert models == ["from-python"] * 4 and old == fake.files


@pytest.mark.parametrize("mode", ["dies", "garbage", "order", "shape", "verdict"])
def test_what_is_wrong_is_read_again_the_old_way_and_nothing_is_lost(fake, mode):
    models, old = fake(mode)
    assert set(models) <= {"from-rust", "from-python"} and len(models) == 4
    assert models.count("from-python") == len(old) >= 1
    if mode in ("dies", "garbage"):
        assert models == ["from-rust"] + ["from-python"] * 3


def test_relative_paths_are_read_the_old_way(tmp_path, monkeypatch):
    """The Node route starts in the home folder, so a relative path means another file there."""
    from ccx import rustfold
    monkeypatch.setattr(rustfold, "program", lambda: [sys.executable])
    monkeypatch.setattr(rustfold, "read", lambda *a: pytest.fail("the program was asked"))
    monkeypatch.setattr(rolloutcache, "_legacy", lambda files: ((f, {"why": "old"}) for f in files))
    monkeypatch.setattr(zstdlines, "decoder_available", lambda: "node")
    files = [Path("rollout-0.jsonl.zst"), tmp_path / "rollout-1.jsonl.zst"]
    assert [f for f, _ in rolloutcache._records(files)] == files


def test_a_node_that_is_not_there_is_still_reported(exe, tmp_path, monkeypatch):
    """CCX_NODE names a missing program: what the Rust reader cannot answer keeps the reason the person needs."""
    from ccx import rustfold
    monkeypatch.setenv("CCX_NODE", str(tmp_path / "no-such-node.exe"))
    monkeypatch.setattr(zstdlines, "decoder_available", lambda: "node")
    monkeypatch.setattr(rustfold, "program", lambda: [str(exe)])
    good, empty = tmp_path / "good.jsonl.zst", tmp_path / "empty.jsonl.zst"
    good.write_bytes(FIXTURE)
    empty.write_bytes(b"")
    got = dict(rolloutcache._records([good, empty]))
    assert (got[good]["status"], got[empty]["why"]) == ("ok", "no_decoder")


@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
def test_a_file_left_out_is_said_wherever_it_stands(tmp_path, monkeypatch, order):
    """With anything read, a file no decoder could read makes the numbers partial, also when it came first."""
    day = tmp_path / "home" / "sessions" / "2026" / "01" / "01"
    day.mkdir(parents=True)
    for n in (0, 1):
        (day / f"rollout-2026-01-01T00-00-0{n}-{SID}.jsonl.zst").write_bytes(FIXTURE)
    answers = [{"status": "ok", "why": "", "events": [], "quota": []}, rolloutcache._fail("no_decoder")]
    monkeypatch.setattr(zstdlines, "decoder_available", lambda: "node")
    monkeypatch.setattr(rolloutcache, "_records", lambda files: ((f, answers[i]) for f, i in zip(files, order)))
    rolloutcache.forget()
    skipped, unread = [], []
    usage.codex_events(0, set(), home=tmp_path / "home", skipped=skipped, unread=unread, compressed=True)
    assert len(unread) == 1 and [Path(f).name for f, _ in skipped] == unread


@pytest.mark.parametrize("answers", [False, True])
def test_a_child_left_behind_is_ended(tmp_path, monkeypatch, answers):
    """The program exits, at once or after a complete reply; its child holds the output open and keeps writing."""
    from ccx import rustfold
    beat, prog = tmp_path / "beat", tmp_path / "prog.py"
    child = f"import time\nwhile True: open({str(beat)!r}, 'a').write('x'); time.sleep(0.05)"
    reply = [{"hello": "ccx-rollouts", "protocol": 1, "version": "0"}, {"i": 0, "status": "defer", "why": "test"},
             {"done": 1}]
    prog.write_text(f"""import os, subprocess, sys, time
subprocess.Popen([sys.executable, '-c', {child!r}])
while not os.path.exists({str(beat)!r}): time.sleep(0.02)
if {answers}: print({chr(10).join(map(json.dumps, reply))!r}, flush=True)
""", encoding="utf-8")
    monkeypatch.setattr(rustfold, "TOTAL_S", 10)
    assert list(rustfold.read([sys.executable, str(prog)], [tmp_path / "x"])) == ([None] if answers else [])
    size = beat.stat().st_size
    time.sleep(0.5)
    assert beat.stat().st_size == size > 0


def test_a_program_that_hangs_is_ended_in_time(fake, monkeypatch):
    from ccx import rustfold
    monkeypatch.setattr(rustfold, "TOTAL_S", 1.5, raising=True)
    t = time.monotonic()
    models, old = fake("hang")
    assert models == ["from-python"] * 4 and time.monotonic() - t < 30


def test_off_unless_the_person_switches_it_on(monkeypatch, tmp_path):
    """Off by default; on only with the setting and a program at a fixed absolute path. PATH and the current folder
    are never searched."""
    from ccx import rustfold
    from ccx.config import load_config, paths
    assert load_config()["usage"]["rust_reader"] == "off" and rustfold.program() is None
    name = "ccx-rollouts.exe" if os.name == "nt" else "ccx-rollouts"
    prog = tmp_path / name
    prog.write_bytes(b"x")
    prog.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    monkeypatch.chdir(tmp_path)
    cfg = paths().user_tiers                # <hub>/ccx/tiers.toml, the person's own settings
    cfg.parent.mkdir(parents=True, exist_ok=True)

    def with_config(text):
        cfg.write_text(text, encoding="utf-8")
        return rustfold.program()
    assert with_config('[usage]\nrust_reader = "on"\n') in (None, [str(rustfold.SHIPPED)])
    assert with_config(f'[usage]\nrust_reader = "on"\nrust_reader_path = "{name}"\n') is None
    assert with_config(f'[usage]\nrust_reader = "off"\nrust_reader_path = {json.dumps(str(prog))}\n') is None
    assert with_config(f'[usage]\nrust_reader = "on"\nrust_reader_path = {json.dumps(str(prog))}\n') == [str(prog)]
    monkeypatch.setenv("CCX_ZSTD_DECODER", "none")
    rolloutcache.forget()
    assert rolloutcache.available() is False, "the switch that turns compressed sessions off keeps its meaning"


def test_both_programs_agree_from_end_to_end(exe, tmp_path, monkeypatch):
    """usage.codex_events over a made-up home: the Rust reader on, then off with lines handed over in plain."""
    from ccx import rustfold
    home = tmp_path / "home"
    day = home / "sessions" / "2026" / "01" / "01"
    day.mkdir(parents=True)
    rng, plain = random.Random(3), {}
    for n in range(40):
        f = day / f"rollout-2026-01-01T00-00-{n:02}-{n:08}-0000-4000-8000-000000000000.jsonl.zst"
        plain[f] = _made_up(rng).encode("utf-8")
        f.write_bytes(raw_zstd(plain[f]))

    def iter_rollouts(paths, needles, **kw):
        for p in paths:
            rows = [x.decode("utf-8", "replace") for x in plain[Path(p)].split(b"\n")]
            yield zstdlines.RolloutResult(Path(p), "ok", "", [x for x in rows if any(n in x for n in needles)], len(rows), 0)
    monkeypatch.setattr(zstdlines, "decoder_available", lambda: "node")
    monkeypatch.setattr(zstdlines, "iter_rollouts", iter_rollouts)

    def go(prog, hub):
        (tmp_path / hub).mkdir()
        monkeypatch.setenv("CCX_HUB", str(tmp_path / hub))
        monkeypatch.setattr(rustfold, "program", lambda: prog)
        rolloutcache.forget()
        return json.dumps(usage.codex_events(0, set(), home=home, skipped=[], unread=[], compressed=True))
    assert go([str(exe)], "hub-rust") == go(None, "hub-python")
