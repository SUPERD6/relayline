"""#842: the per-turn hook reads what was appended, not the whole session files, and gives the same answers.

Every comparison is against the whole-file read the hook used to do: `sessions_claude._last_turn_claude(path)`
without a state file, and `context_share.turn_delta` with `_new_events` made to fail (which is the whole-file path it
falls back to)."""
import argparse
import contextlib
import io
import json
import os
import random
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from test_ccx import Env, ROOT
from ccx import board, context, context_share as cs, hookbudget, project, tailread, wake
from ccx.agents import sessions_claude
from ccx.commands import board as cboard
from ccx.config import paths


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")


def claude_msgs(session, first, n, tokens=50_000, lines_per=3, ts=None):
    """n replies written the way Claude Code writes them: several lines with one message id, then a tool result."""
    ts = ts or time.time()
    out = []
    for i in range(first, first + n):
        for part in range(lines_per):
            out.append(json.dumps({"type": "assistant", "sessionId": session, "timestamp": iso(ts + i * 0.01),
                                   "message": {"id": f"msg_{session}_{i}", "model": "claude-sonnet-5-5",
                                               "usage": {"input_tokens": 3, "cache_creation_input_tokens": 400,
                                                         "cache_read_input_tokens": tokens + i, "output_tokens": 250},
                                               "content": [{"type": "text", "text": "x" * 30}]}}, ensure_ascii=False))
        out.append(json.dumps({"type": "user", "sessionId": session, "timestamp": iso(ts + i * 0.01),
                               "message": {"role": "user", "content": [{"type": "tool_result", "content": "y" * 80}]}}))
    return "\n".join(out) + "\n"


class TestTailRead(Env):
    def test_read_lines_pieces_join_to_the_whole(self):
        f = self.work / "a.jsonl"
        data = ("".join(f'{{"n":{i},"t":"{"é" * (i % 7)}"}}\n' for i in range(300))).encode("utf-8")
        f.write_bytes(data)
        for limit in (1, 7, 100, 1000, 10_000_000):
            off, texts, rest = 0, [], ""
            while True:
                text, off, more, rest = tailread.read_lines(f, off, limit)
                texts.append(text)
                if not more:
                    break
            self.assertEqual("".join(texts) + rest, data.decode("utf-8"), limit)
            self.assertEqual(off, len(data))

    def test_unterminated_rest_bad_bytes_empty_and_long_lines(self):
        f = self.work / "b.jsonl"
        f.write_bytes(b'{"a":1}\n{"b":\xff\xfe2}\n{"half')
        text, off, more, rest = tailread.read_lines(f, 0)
        self.assertEqual((text, off, more, rest), ('{"a":1}\n{"b":��2}\n', 18, False, '{"half'))
        self.assertEqual(text + rest, f.read_bytes().decode("utf-8", "replace"))
        f.write_bytes(b"")
        self.assertEqual(tailread.read_lines(f, 0), ("", 0, False, ""))
        f.write_bytes(b"x" * 5000 + b"\n" + b"y" * 10 + b"\n")                      # a line longer than a piece
        text, off, more, rest = tailread.read_lines(f, 0, 100)
        self.assertEqual((len(text), off, rest), (5012, 5012, ""))

    def test_fresh_says_no_to_a_cut_replaced_or_rewritten_file(self):
        f = self.work / "c.jsonl"
        f.write_text("".join(f"line {i} {'z' * 40}\n" for i in range(200)), encoding="utf-8")
        off = f.stat().st_size
        rec = tailread.stamp(f, off)
        self.assertTrue(tailread.fresh(f, rec))
        with open(f, "a", encoding="utf-8") as fh:
            fh.write("more\n")
        self.assertTrue(tailread.fresh(f, rec))                                       # appended: still the same file
        data = f.read_bytes()
        f.write_bytes(data[: off - 10])
        self.assertFalse(tailread.fresh(f, rec))                                      # cut below the offset
        f.write_bytes(data[:off - 3] + b"ABC")
        self.assertFalse(tailread.fresh(f, rec))                                      # same size, other bytes before off
        f.write_bytes(b"Q" + data[1:])
        self.assertFalse(tailread.fresh(f, rec))                                      # other first bytes
        f.write_bytes(data)
        self.assertTrue(tailread.fresh(f, rec))
        self.assertFalse(tailread.fresh(f, {**rec, "ino": rec["ino"] + 1}) if rec["ino"] else False)
        for bad in ({}, {"off": "x"}, {"off": -1}, {**rec, "head": 5}, None, []):
            self.assertFalse(tailread.fresh(f, bad))
        self.assertFalse(tailread.fresh(self.work / "missing", rec))

    def test_fresh_for_a_file_shorter_than_the_fingerprint_that_grows(self):
        f = self.work / "d.jsonl"
        f.write_text("tiny\n", encoding="utf-8")
        rec = tailread.stamp(f, 5)
        with open(f, "a", encoding="utf-8") as fh:
            fh.write("x" * 9000)
        self.assertTrue(tailread.fresh(f, rec))

    def test_region_start_reads_back_to_the_first_old_chunk(self):
        f = self.work / "e.jsonl"
        now = time.time()
        rows = [json.dumps({"timestamp": iso(now - 3600 + i), "pad": "p" * 900}) for i in range(4000)]   # an hour, ~3.7 MB
        rows += [json.dumps({"timestamp": iso(now - 5 + i * 0.001), "pad": "p" * 900}) for i in range(10)]
        f.write_text("\n".join(rows) + "\n", encoding="utf-8")
        size = f.stat().st_size
        for secs in (2, 60, 1800, 4000):
            start = tailread.region_start(f, size, now - secs, chunk=1 << 18)
            text, _, _, _ = tailread.read_lines(f, start)
            got = [json.loads(x)["timestamp"] for x in text.splitlines()]
            want = [r_ for r_ in (json.loads(x)["timestamp"] for x in rows) if r_ > iso(now - secs)]
            self.assertTrue(set(want) <= set(got), secs)
            if secs <= 60:
                self.assertGreater(start, size // 2)                                  # it did not read the whole file
        self.assertEqual(tailread.region_start(f, size, 0.0, chunk=1 << 18), 0)
        e = self.work / "empty.jsonl"
        e.write_bytes(b"")
        self.assertEqual(tailread.region_start(e, 0, 1.0), 0)

    def test_write_json_replaces_in_one_step_and_survives_an_unwritable_folder(self):
        target = self.work / "s" / "state.json"
        tailread.write_json(target, {"a": 1})
        self.assertEqual(json.loads(target.read_text()), {"a": 1})
        self.assertEqual([x.name for x in target.parent.iterdir()], ["state.json"])
        blocker = self.work / "blocker"
        blocker.write_text("a file where a folder should be")
        tailread.write_json(blocker / "x.json", {"a": 1})                           # no exception


class TestHintInc(Env):
    def setUp(self):
        super().setUp()
        self.p = paths()
        self.f = self.work / "t.jsonl"
        self.state = self.p.state / "context-turns.json"

    def whole(self):
        return sessions_claude._last_turn_claude(self.f)

    def inc(self):
        return sessions_claude._last_turn_claude(self.f, self.state)

    def same(self, label):
        a, b = self.whole(), self.inc()
        self.assertEqual(a, b, label)
        return a

    def append(self, text):
        with open(self.f, "ab") as fh:
            fh.write(text.encode("utf-8") if isinstance(text, str) else text)

    def test_every_kind_of_change_gives_the_whole_file_answer(self):
        self.f.write_bytes(b"")
        self.assertIsNone(self.same("empty file"))
        self.append(claude_msgs("s", 0, 20))
        self.assertEqual(self.same("first read")[2], 20)
        self.same("nothing appended")
        self.append(claude_msgs("s", 20, 5))
        self.assertEqual(self.same("appended")[2], 25)
        half = claude_msgs("s", 25, 1)
        self.append(half[:150])
        self.same("the last line half written")
        self.append(half[150:] + claude_msgs("s", 26, 3))
        self.assertEqual(self.same("the half completed")[2], 29)
        self.append(claude_msgs("s", 3, 1))                                           # an old id again, far from its first
        self.same("an old id repeated")
        self.append('{"type":"assistant","message":{"usage":{"input_tokens":1}}}\n' * 2)
        self.same("two lines without an id")
        self.append('{"type":"assistant","message":{"id":"w","usage":{"input_tokens":1}},"n":"a b"}\n')
        self.same("U+2028 inside a line")
        self.append(b'{"type":"assistant","message":{"id":"b\xff\xfe","usage":{"input_tokens":2}}}\n')
        self.same("bytes that are not UTF-8")
        self.append(json.dumps({"type": "assistant", "message": {"id": "big", "usage": {"input_tokens": 9},
                                                                  "content": "q" * 3_000_000}}) + "\n")
        self.same("one very long line")
        data = self.f.read_bytes()
        self.f.write_bytes(data[: len(data) // 2])
        self.same("cut to half")
        self.f.write_bytes(claude_msgs("other", 0, 7).encode())
        self.same("replaced by another transcript")
        self.append(claude_msgs("other", 7, 20))
        self.same("grown again")
        grown = self.f.read_bytes()
        self.f.write_bytes(grown.replace(b'"cache_read_input_tokens": 50', b'"cache_read_input_tokens": 60'))     # same size
        self.assertEqual(self.f.stat().st_size, len(grown))
        self.same("replaced by a file of the same size")
        self.f.write_bytes(b"")
        self.same("emptied")
        self.append(claude_msgs("s", 0, 4))
        self.same("filled again")

    def test_random_edits(self):
        rnd = random.Random(11)
        self.f.write_bytes(b"")
        n = 0
        for step in range(60):
            op = rnd.choice(["append", "append", "append", "half", "cut", "replace", "none", "dup"])
            if op == "append":
                k = rnd.randint(1, 6)
                self.append(claude_msgs("r", n, k)); n += k
            elif op == "half":
                s = claude_msgs("r", n, 1); n += 1
                self.append(s[: rnd.randint(1, len(s) - 2)])
            elif op == "cut" and self.f.exists():
                d = self.f.read_bytes(); self.f.write_bytes(d[: rnd.randint(0, len(d))])
            elif op == "replace":
                self.f.write_bytes(claude_msgs(f"x{step}", 0, rnd.randint(0, 5)).encode())
            elif op == "dup":
                self.append(claude_msgs("r", rnd.randint(0, max(0, n - 1)), 1))
            self.same(f"step {step} {op}")

    def test_a_broken_or_missing_state_is_read_whole(self):
        self.append(claude_msgs("s", 0, 30))
        want = self.whole()
        self.assertEqual(self.inc(), want)
        for junk in ("{not json", "[]", '"x"', json.dumps({str(self.f): "oops"}), json.dumps({str(self.f): {"off": 5}}),
                     json.dumps({str(self.f): {**json.loads(self.state.read_text())[str(self.f)], "ids": "abc"}}), ""):
            self.state.write_text(junk, encoding="utf-8")
            self.assertEqual(self.inc(), want, junk[:30])
        self.state.unlink()
        self.assertEqual(self.inc(), want)
        self.state.unlink()
        with mock.patch.object(tailread, "write_json", side_effect=OSError("disk")):
            self.assertEqual(self.inc(), want)                                        # the state cannot be written
        self.assertEqual(self.inc(), want)

    def test_state_keeps_only_a_few_transcripts(self):
        for i in range(sessions_claude.STATE_KEEP + 3):
            f = self.work / f"m{i}.jsonl"
            f.write_text(claude_msgs(f"m{i}", 0, 3), encoding="utf-8")
            self.assertEqual(sessions_claude._last_turn_claude(f, self.state)[2], 3)
        self.assertEqual(len(json.loads(self.state.read_text())), sessions_claude.STATE_KEEP)

    def test_a_turn_that_runs_out_of_time_moves_the_next_one_on(self):
        self.append(claude_msgs("s", 0, 400))
        want = self.whole()
        calls = []

        def check():
            calls.append(1)
            if len(calls) % 3 == 0:
                raise hookbudget.Exhausted()
        rounds = 0
        real = tailread.read_lines
        with mock.patch.object(tailread, "read_lines", lambda path, off, limit=6000: real(path, off, 6000)), \
                mock.patch("ccx.hookbudget.check", check):
            got = None
            while got is None:
                rounds += 1
                self.assertLess(rounds, 200)
                try:
                    got = sessions_claude._last_turn_claude(self.f, self.state)
                except hookbudget.Exhausted:
                    saved = json.loads(self.state.read_text())[str(self.f)]
                    self.assertGreater(saved["off"], 0)                              # progress was kept
        self.assertGreater(rounds, 2)
        self.assertEqual(got, want)

    def test_two_processes_at_once(self):
        self.append(claude_msgs("s", 0, 200))
        script = ("import sys, json; sys.path.insert(0, sys.argv[1]); from pathlib import Path;"
                  "from ccx.agents import sessions_claude;"
                  "f, st = Path(sys.argv[2]), Path(sys.argv[3]);"
                  "a = sessions_claude._last_turn_claude(f, st); b = sessions_claude._last_turn_claude(f);"
                  "print(json.dumps([a == b, a[2] if a else None]))")
        for rnd in range(5):
            self.append(claude_msgs("s", 1000 + rnd * 10, 10))
            procs = [subprocess.Popen([sys.executable, "-c", script, str(ROOT), str(self.f), str(self.state)], env=self.env,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(3)]
            for pr in procs:
                out, err = pr.communicate(timeout=120)
                self.assertEqual(pr.returncode, 0, err)
                self.assertEqual(json.loads(out), [True, 200 + (rnd + 1) * 10])
        self.same("after the processes")

    def test_known_difference_an_in_place_edit_in_the_middle(self):
        """Declared: an edit that keeps the size, the inode, the first 4 KB and the 64 bytes before the saved offset is
        not seen by the saved state, so `turns` differs from the whole-file count by the messages it touched."""
        self.append(claude_msgs("s", 0, 30))
        self.assertEqual(self.same("built")[2], 30)
        data = bytearray(self.f.read_bytes())
        i = data.find(b"msg_s_15")
        data[i + 6:i + 8] = b"99"                                                    # one of the three lines of reply 15
        self.f.write_bytes(bytes(data))
        self.assertEqual(self.whole()[2], 31)                                         # the file now has one more id
        self.assertEqual(self.inc()[2], 30)                                           # the saved state does not see it


class DeltaBase(Env):
    def setUp(self):
        super().setUp()
        self.p = paths()
        self.root = self.work / "proj"
        (self.root / ".ccx").mkdir(parents=True)
        d = self.home_codex / "sessions" / "2026" / "12" / "02"
        d.mkdir(parents=True)
        self.rollout = d / "rollout-2026-12-02T10-00-00-aaaaaaaa.jsonl"
        self.n = 0
        self.rollout.write_text(json.dumps({"timestamp": iso(time.time() - 60), "type": "session_meta",
                                            "payload": {"id": "aaaaaaaa", "cwd": str(self.root),
                                                        "originator": "codex_cli_rs"}}) + "\n", encoding="utf-8")
        self.tick = 0

    def line(self, kind, text, ts=None):
        self.tick += 1
        ts = ts if ts is not None else time.time() + self.tick * 0.001
        return json.dumps({"timestamp": iso(ts), "type": "event_msg", "payload": {
            "type": "item_completed", "item": {"type": kind, "content": [{"text": text}]}}}, ensure_ascii=False) + "\n"

    def patch_line(self, path):
        self.tick += 1
        return json.dumps({"timestamp": iso(time.time() + self.tick * 0.001), "type": "response_item", "payload": {
            "type": "custom_tool_call", "name": "apply_patch",
            "input": f"*** Update File: {self.root / path}\n"}}) + "\n"

    def noise(self, k, size=400):
        self.tick += 1
        return "".join(json.dumps({"timestamp": iso(time.time() + self.tick * 0.001), "type": "response_item",
                                   "payload": {"type": "function_call_output", "output": "o" * size}}) + "\n"
                       for _ in range(k))

    def add(self, text):
        with open(self.rollout, "ab") as fh:
            fh.write(text.encode("utf-8"))
        os.utime(self.rollout, None)
        time.sleep(0.02)

    def deltas(self, label, reader="claude:inc", ref_reader="claude:ref"):
        a = cs.turn_delta(self.p, self.root, reader)
        with mock.patch.object(cs, "_new_events", side_effect=RuntimeError("whole file")):
            b = cs.turn_delta(self.p, self.root, ref_reader)
        self.assertEqual(a, b, label)
        return a


class TestTurnDeltaInc(DeltaBase):
    def test_codex_session_as_the_other_tool(self):
        self.assertEqual(self.deltas("no events yet"), "")
        self.add(self.line("UserMessage", "请把接口改成新的做法，不要再用旧的") + self.noise(3))
        self.assertIn("person asked", self.deltas("an ask"))
        self.assertEqual(self.deltas("nothing written"), "")
        self.add(self.noise(5) + self.line("AgentMessage", "We decided to use approach Z. Done."))
        self.assertIn("settled", self.deltas("a decision"))
        self.add(self.patch_line("a.py") + self.patch_line("b.py"))
        self.assertIn("changed", self.deltas("files changed"))
        s = self.line("AgentMessage", "We decided to use approach Q. Done.")
        self.add(s[:60])
        self.deltas("half a line")
        self.add(s[60:])
        self.deltas("the half completed")
        self.add(self.noise(2))
        self.deltas("noise only")
        data = self.rollout.read_bytes()
        self.rollout.write_bytes(data[: len(data) // 2])
        os.utime(self.rollout, None)
        time.sleep(0.02)
        self.deltas("cut in half")
        self.add("\n" + self.line("UserMessage", "after the cut, please use the other one instead"))
        self.deltas("then appended")
        self.rollout.write_bytes(data[:5] + b"x" + data[6:])                          # other first bytes, same size
        os.utime(self.rollout, None)
        time.sleep(0.02)
        self.deltas("replaced")
        self.rollout.write_bytes(b"")
        os.utime(self.rollout, None)
        time.sleep(0.02)
        self.deltas("emptied")
        self.add(self.line("UserMessage", "ok we always use this from now on"))
        self.deltas("filled again")

    def test_a_file_replaced_by_one_of_the_same_size(self):
        t0 = time.time()
        meta = self.rollout.read_text(encoding="utf-8")
        self.rollout.write_text(meta + self.line("UserMessage", "aaaa 请用新的做法，不要再用旧的 aaaa", ts=t0 + 1), encoding="utf-8")
        self.assertIn("person asked", self.deltas("first"))
        size = self.rollout.stat().st_size
        self.rollout.write_text(meta + self.line("UserMessage", "bbbb 请用新的做法，不要再用旧的 bbbb", ts=t0 + 2), encoding="utf-8")
        os.utime(self.rollout, None)
        self.assertEqual(self.rollout.stat().st_size, size)
        out = self.deltas("replaced")
        self.assertIn("bbbb", out)

    def test_claude_session_as_the_other_tool(self):
        import re
        slug = re.sub(r"[^A-Za-z0-9]", "-", str(self.root.resolve()))
        d = self.home_claude / "projects" / slug
        d.mkdir(parents=True)
        f = d / "sess-1.jsonl"

        def msg(role, text, extra=None):
            self.tick += 1
            e = {"type": role, "sessionId": "sess-1", "cwd": str(self.root), "timestamp": iso(time.time() + self.tick * 0.001),
                 "message": {"role": role, "content": [{"type": "text", "text": text}]}}
            return json.dumps(e, ensure_ascii=False) + "\n"
        f.write_text(msg("user", "start with the parser, 不要再用旧的"), encoding="utf-8")
        os.utime(f, None)
        for step in range(6):
            a = cs.turn_delta(self.p, self.root, "codex:inc")
            with mock.patch.object(cs, "_new_events", side_effect=RuntimeError("whole")):
                b = cs.turn_delta(self.p, self.root, "codex:ref")
            self.assertEqual(a, b, step)
            self.assertTrue(a or step, "the session was not found")
            with open(f, "ab") as fh:
                fh.write((msg("assistant", "We decided to use approach %d. Done." % step) + msg("user", "ok")).encode())
            os.utime(f, None)
            time.sleep(0.02)

    def test_first_look_reads_only_the_recent_part_of_a_big_file(self):
        self.add(self.noise(6000, 600))                                               # about 3.7 MB of older lines
        old = time.time() - 3 * 3600
        data = self.rollout.read_bytes().decode("utf-8").splitlines(True)
        head, body = data[0], data[1:]
        rewritten = [head] + [json.dumps({**json.loads(x), "timestamp": iso(old + i * 0.01)}) + "\n" for i, x in enumerate(body)]
        self.rollout.write_text("".join(rewritten), encoding="utf-8")
        self.add(self.line("UserMessage", "请用新的做法，不要再用旧的"))
        read = []
        real = tailread.read_lines

        def spy(path, off, limit=tailread.CHUNK):
            read.append(off)
            return real(path, off, limit)
        with mock.patch.object(tailread, "read_lines", spy):
            a = cs.turn_delta(self.p, self.root, "claude:inc")
        self.assertIn("person asked", a)
        self.assertGreater(read[0], self.rollout.stat().st_size // 2)                # it did not start at byte 0
        with mock.patch.object(cs, "_new_events", side_effect=RuntimeError("whole")):
            self.assertEqual(a, cs.turn_delta(self.p, self.root, "claude:ref"))

    def test_an_unusable_cursor_is_read_whole(self):
        self.add(self.line("UserMessage", "请用新的做法，不要再用旧的"))
        cf = self.root / ".ccx" / "seen" / "others.claude_inc.json"
        cf.parent.mkdir(parents=True, exist_ok=True)
        want = None
        for junk in ("{broken", "[]", json.dumps({"codex": "x"}), json.dumps({"codex": {"file": str(self.rollout), "off": "no",
                                                                                      "head": 1, "mid": 2, "ts": "x"}})):
            cf.write_text(junk, encoding="utf-8")
            out = cs.turn_delta(self.p, self.root, "claude:inc")
            with mock.patch.object(cs, "_new_events", side_effect=RuntimeError("whole")):
                ref_cf = cf.with_name("others.claude_ref.json")
                ref_cf.write_text(junk, encoding="utf-8")
                ref = cs.turn_delta(self.p, self.root, "claude:ref")
            self.assertEqual(out, ref, junk)
            cf.unlink()

    def test_a_turn_that_runs_out_of_time_keeps_what_it_read(self):
        """The old behaviour: the cursor was written only after the whole parse, so a parse longer than the budget
        was started again from the cursor every turn, for ever. Now every piece is saved with the events found."""
        self.add(self.line("UserMessage", "请用新的做法，不要再用旧的") + self.noise(300, 500)
                 + self.line("AgentMessage", "We decided to use approach Z. Done.") + self.noise(300, 500))
        cf = self.root / ".ccx" / "seen" / "others.claude_inc.json"
        # an old-style cursor (no offset) from before these events, so everything below counts as new
        cf.parent.mkdir(parents=True, exist_ok=True)
        cf.write_text(json.dumps({"codex": {"file": str(self.rollout), "mtime": 1.0, "ts": time.time() - 100}}), encoding="utf-8")
        with mock.patch.object(cs, "FIRST_LOOK_SEC", 600):
            with mock.patch.object(cs, "_new_events", side_effect=RuntimeError("whole")):
                ref_cf = cf.with_name("others.claude_ref.json")
                ref_cf.write_text(cf.read_text(encoding="utf-8"), encoding="utf-8")
                ref = cs.turn_delta(self.p, self.root, "claude:ref")
        calls = []

        def check():
            calls.append(1)
            if len(calls) % 2 == 0:
                raise hookbudget.Exhausted()
        real = tailread.read_lines
        out, rounds = None, 0
        with mock.patch.object(tailread, "read_lines", lambda path, off, limit=4000: real(path, off, 4000)), \
                mock.patch("ccx.hookbudget.check", check):
            while out is None:
                rounds += 1
                self.assertLess(rounds, 100)
                try:
                    out = cs.turn_delta(self.p, self.root, "claude:inc")
                except hookbudget.Exhausted:
                    rec = json.loads(cf.read_text(encoding="utf-8"))["codex"]
                    self.assertGreater(rec["off"], 0)
                    self.assertTrue(rec["pending"] or rec["off"] < self.rollout.stat().st_size)
        self.assertGreater(rounds, 2)
        self.assertEqual(out, ref)
        self.assertEqual(cs.turn_delta(self.p, self.root, "claude:inc"), "")          # shown once

    def test_known_difference_events_out_of_time_order(self):
        """Declared: finding where the recent part of a file starts assumes it was written in time order. A recent
        event that sits before more than a chunk of older-stamped lines is not found on a first look (the whole-file
        read finds it)."""
        self.add(self.line("UserMessage", "请用新的做法，不要再用旧的"))                      # recent, but early in the file
        old = time.time() - 3 * 3600
        self.add("".join(json.dumps({"timestamp": iso(old + i), "type": "response_item",
                                     "payload": {"type": "function_call_output", "output": "o" * 800}}) + "\n"
                         for i in range(4000)))                                       # 3+ MB stamped hours ago
        a = cs.turn_delta(self.p, self.root, "claude:inc")
        with mock.patch.object(cs, "_new_events", side_effect=RuntimeError("whole")):
            b = cs.turn_delta(self.p, self.root, "claude:ref")
        self.assertEqual(a, "")
        self.assertIn("person asked", b)

    def test_known_difference_cursor_after_events_all_older_than_the_first_look(self):
        """Declared: on a first look where every event is older than the window, the cursor stays at the window start;
        the whole-file read leaves it at the newest (older) event. For an event stamped between the two the outputs
        can differ (see the two-direction test below); a log written in time order has no such event."""
        self.add(self.line("UserMessage", "请用新的做法，不要再用旧的", ts=time.time() - 2 * 3600))
        with mock.patch.object(cs, "_new_events", side_effect=RuntimeError("whole")):
            cs.turn_delta(self.p, self.root, "claude:ref")
        cs.turn_delta(self.p, self.root, "claude:inc")
        seen = lambda r: json.loads((self.root / ".ccx" / "seen" / f"others.{r}.json").read_text())["codex"]["ts"]   # noqa: E731
        self.assertLess(seen("claude_ref"), seen("claude_inc"))
        self.assertAlmostEqual(seen("claude_inc"), time.time() - cs.FIRST_LOOK_SEC, delta=30)

    def test_find_with_a_cutoff_gives_the_same_session_or_none(self):
        self.add(self.line("UserMessage", "x"))
        cutoff = time.time() - cs.RECENT_SEC
        self.assertEqual(cs.find("codex", self.root, since_mtime=cutoff), cs.find("codex", self.root))
        old = time.time() - 5 * 3600
        os.utime(self.rollout, (old, old))
        self.assertIsNotNone(cs.find("codex", self.root))
        self.assertIsNone(cs.find("codex", self.root, since_mtime=cutoff))
        read = []
        from ccx import sessionmeta
        with mock.patch.object(sessionmeta, "header", side_effect=lambda f: read.append(f) or {}):
            cs.find("codex", self.root, since_mtime=cutoff)
        self.assertEqual(read, [])                                                    # an old file's first line is not read


class TestTurnOutput(Env):
    def setUp(self):
        super().setUp()
        self.p = paths()
        self.root = self.work / "proj"
        (self.root / ".ccx").mkdir(parents=True)
        self.wd = wake._dir(self.p)
        self.wd.mkdir(parents=True, exist_ok=True)
        (self.wd / "n0.json").write_text(json.dumps({"ts": time.time(), "lead": "claude", "line": "[ccx: run abc finished]",
                                                     "cwd": str(self.root)}), encoding="utf-8")
        self.data = {"session_id": "sid", "cwd": str(self.root), "prompt": "hi"}

    def test_the_notice_comes_after_the_other_tools_lines_and_before_the_hint(self):
        with mock.patch.object(cs, "turn_delta", return_value="[ccx: delta line]"), \
                mock.patch.object(context, "hint", return_value="[ccx: hint line]"):
            out = cboard.turn_output("claude", self.data, 1)
        self.assertEqual(out, "[ccx: delta line]\n\n[ccx: run abc finished]\n\n[ccx: hint line]")
        self.assertFalse((self.wd / "n0.json").exists())                              # shown once

    def test_a_slow_step_no_longer_costs_the_notice(self):
        def slow(*a, **k):
            raise hookbudget.Exhausted()
        budget = hookbudget.Budget(60)
        with hookbudget.using(budget), mock.patch.object(cs, "turn_delta", side_effect=slow):
            with self.assertRaises(hookbudget.Exhausted):
                cboard.turn_output("claude", self.data, 1)
        self.assertIn("[ccx: run abc finished]", budget.ready)                        # what the hook prints when cut off

    def test_a_failing_step_still_shows_a_notice_that_was_taken(self):
        with mock.patch.object(cs, "turn_delta", side_effect=RuntimeError("boom")):
            out = cboard.turn_output("claude", self.data, 1)
        self.assertEqual(out, "[ccx: run abc finished]")
        (self.wd / "n1.json").write_text(json.dumps({"ts": time.time(), "lead": "codex", "line": "[ccx: other lead]",
                                                     "cwd": str(self.root)}), encoding="utf-8")
        with mock.patch.object(cs, "turn_delta", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):                                    # nothing taken: as before
                cboard.turn_output("claude", self.data, 1)

    def turn(self):
        """`ccx turn` as the hook runs it: (stdout, stderr)."""
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cboard.sys, "stdin", io.StringIO(json.dumps(self.data))), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(cboard.cmd_turn(argparse.Namespace(as_="claude", threshold=1)), 0)
        return out.getvalue(), err.getvalue()

    def test_a_failing_hint_costs_only_the_hint(self):                                # #889
        for late in (True, False):                          # with a finished-run notice, and without (all was lost)
            with self.subTest(late=late):
                if not late:
                    (self.wd / "n0.json").unlink(missing_ok=True)
                board.post(self.root, "codex", "claude", f"msg late={late}")
                with mock.patch.object(context, "hint", side_effect=RuntimeError("secret detail")):
                    out, err = self.turn()
                self.assertIn(f"msg late={late}", out)
                self.assertEqual("[ccx: run abc finished]" in out, late)
                self.assertIn("hint skipped (RuntimeError)", err)           # a trace to look up, type name only
                self.assertNotIn("secret detail", out + err)

    def test_a_later_step_that_fails_keeps_the_messages_already_read(self):           # #889, same root cause
        (self.wd / "n0.json").unlink()
        for target, name in ((cs, "turn_delta"), (project, "delta_text")):
            with self.subTest(name):
                board.post(self.root, "codex", "claude", f"before {name}")
                with mock.patch.object(target, name, side_effect=RuntimeError("boom")):
                    out, err = self.turn()
                self.assertIn(f"before {name}", out)
                self.assertIn("RuntimeError", err)

    def test_with_a_working_hint_the_output_is_the_parts_and_nothing_else(self):
        (self.wd / "n0.json").unlink()
        with mock.patch.object(cs, "turn_delta", return_value="[ccx: delta line]"), \
                mock.patch.object(context, "hint", return_value="[ccx: hint line]"):
            self.assertEqual(self.turn(), ("[ccx: delta line]\n\n[ccx: hint line]\n", ""))

    def test_a_sub_agent_turn_takes_no_notice(self):
        with mock.patch.dict(os.environ, {"CCX_DEPTH": "1"}):
            self.assertEqual(cboard.turn_output("claude", self.data, 1), "")
        self.assertTrue((self.wd / "n0.json").exists())


def within(seconds, fn, *args):
    """fn(*args) with a hard limit: a loop that never ends fails the test instead of hanging it."""
    import threading
    res = {}
    t = threading.Thread(target=lambda: res.setdefault("v", fn(*args)), daemon=True)
    t.start()
    t.join(seconds)
    if t.is_alive():
        raise AssertionError(f"still running after {seconds} s")
    return res["v"]


class TestRegionStartLongLines(Env):
    def lines_for(self, shapes, now):
        """shapes: a list of (age in seconds, bytes of padding); returns the file's bytes, oldest first."""
        return "".join(json.dumps({"timestamp": iso(now - age), "pad": "p" * pad}) + "\n" for age, pad in shapes).encode()

    def check(self, data, now, chunk, label):
        f = self.work / "long.jsonl"
        f.write_bytes(data)
        since = now - 1800
        off = within(10, tailread.region_start, f, len(data), since, chunk)
        self.assertTrue(off == 0 or data[off - 1:off] == b"\n", f"{label}: {off} is not the start of a line")
        pos = 0
        for raw in data.split(b"\n")[:-1]:
            if json.loads(raw)["timestamp"] > iso(since):
                self.assertGreaterEqual(pos, off, f"{label}: a line stamped after since starts before {off}")
            pos += len(raw) + 1
        return off, len(data)

    def test_a_line_not_shorter_than_the_chunk(self):
        now = time.time()
        chunk = 4096
        old = [(7200 - i, 100) for i in range(60)]
        for size in (chunk - 100, chunk - 2, chunk, chunk + 1, chunk * 2, chunk * 3 + 7, chunk * 40):
            for label, shapes in (("alone at the end", old + [(60, size)]),
                                  ("old lines before and a new one after", old + [(90, size), (30, 50)]),
                                  ("an old long line, then a new one", old + [(3000, size), (30, 50)]),
                                  ("two long lines", old + [(500, size), (60, size)]),
                                  ("only the long line", [(60, size)])):
                self.check(self.lines_for(shapes, now), now, chunk, f"{label} {size}")

    def test_the_default_chunk_with_a_screenshot_sized_line(self):
        now = time.time()
        data = self.lines_for([(7200 - i, 200) for i in range(100)] + [(60, (1 << 20) + 100)], now)
        off, size = self.check(data, now, 1 << 20, "default chunk")
        self.assertLess(off, size)


class TestLongLineTurn(DeltaBase):
    def test_a_line_over_the_chunk_on_a_first_look(self):
        self.add(self.line("UserMessage", "请用新的做法，不要再用旧的"))
        huge = json.dumps({"timestamp": iso(time.time() + 1), "type": "response_item",
                           "payload": {"type": "function_call_output", "output": "A" * ((1 << 20) + 500)}}) + "\n"
        self.add(huge + self.line("AgentMessage", "We decided to use approach Z. Done."))
        out = within(30, self.deltas, "huge line, first look", "claude:inc", "claude:ref")
        self.assertIn("settled", out)


class TestReviewFixes(DeltaBase):
    def test_an_interrupted_turn_does_not_move_another_tools_cursor(self):
        import re
        slug = re.sub(r"[^A-Za-z0-9]", "-", str(self.root.resolve()))
        d = self.home_claude / "projects" / slug
        d.mkdir(parents=True)
        (d / "sess-1.jsonl").write_text(json.dumps({"type": "user", "sessionId": "sess-1", "cwd": str(self.root), "timestamp": iso(time.time() + 1),
                                                    "message": {"role": "user", "content": [{"type": "text", "text": "claude side ask 请只用这个"}]}}) + "\n",
                                        encoding="utf-8")
        self.add(self.line("UserMessage", "codex side ask 请只用这个") + self.noise(200, 500))
        cf = self.root / ".ccx" / "seen" / "others.deepseek_x.json"
        real = tailread.read_lines
        calls = []

        def check():
            calls.append(1)
            raise hookbudget.Exhausted()
        with mock.patch.object(tailread, "read_lines", lambda path, off, limit=3000: real(path, off, 3000)), \
                mock.patch("ccx.hookbudget.check", check):
            with self.assertRaises(hookbudget.Exhausted):
                cs.turn_delta(self.p, self.root, "deepseek:x")
        on_disk = json.loads(cf.read_text(encoding="utf-8"))
        self.assertNotIn("claude", on_disk)                    # claude was finished this turn, but nothing was shown yet
        self.assertIn("codex", on_disk)
        out = cs.turn_delta(self.p, self.root, "deepseek:x")  # the next turn shows both
        self.assertIn("claude (", out)
        self.assertIn("codex (", out)

    def test_what_is_kept_between_interrupted_turns_is_the_least_needed(self):
        secret = "SECRET-REPLY-" + "x" * 500
        self.add(self.line("UserMessage", "请用新的做法，不要再用旧的 " + "u" * 400) + self.line("AgentMessage", secret)
                 + self.patch_line("a.py") + self.patch_line("a.py") + self.patch_line("b.py") + self.noise(200, 500))
        cf = self.root / ".ccx" / "seen" / "others.claude_inc.json"
        real = tailread.read_lines
        n = []

        def check():
            n.append(1)
            if len(n) == 2:
                raise hookbudget.Exhausted()
        with mock.patch.object(tailread, "read_lines", lambda path, off, limit=3000: real(path, off, 3000)), \
                mock.patch("ccx.hookbudget.check", check):
            with self.assertRaises(hookbudget.Exhausted):
                cs.turn_delta(self.p, self.root, "claude:inc")
        raw = cf.read_text(encoding="utf-8")
        self.assertNotIn("SECRET-REPLY", raw)                  # a reply is never written down
        pending = json.loads(raw)["codex"]["pending"]
        self.assertEqual(sorted(x["kind"] for x in pending), ["ask", "file", "file", "seen"])
        self.assertTrue(all(len(x["text"]) <= 120 or x["kind"] == "file" for x in pending))
        with mock.patch.object(tailread, "read_lines", lambda path, off, limit=3000: real(path, off, 3000)):
            out = cs.turn_delta(self.p, self.root, "claude:inc")
        with mock.patch.object(cs, "_new_events", side_effect=RuntimeError("whole")):
            ref = cs.turn_delta(self.p, self.root, "claude:ref")
        self.assertEqual(out, ref)

    def test_a_later_tools_save_does_not_write_down_what_was_read_since(self):
        """The first tool's last piece is not cut down to what is kept, and the next tool saves before the turn ends."""
        self.add(self.line("UserMessage", "请用新的做法") + self.noise(200, 500))
        end = self.line("AgentMessage", "SECRET-REPLY-" + "x" * 500) + self.line("UserMessage", "WHOLE-ASK " + "u" * 400 + " the end of it")
        self.add(end)
        cf = self.root / ".ccx" / "seen" / "others.claude_inc.json"
        real, find, step = tailread.read_lines, cs.find, 60_000

        def cut_short(agent, root, *a, places=None, **kw):
            if agent == "codex":
                return find(agent, root, *a, places=places, **kw)
            places["a session"] = True
            raise hookbudget.Exhausted()
        with mock.patch.object(tailread, "read_lines", lambda path, off, limit=step: real(path, off, step)), \
                mock.patch.object(cs, "find", cut_short), self.assertRaises(hookbudget.Exhausted):
            cs.turn_delta(self.p, self.root, "claude:inc", others=["codex", "deepseek"])
        raw = cf.read_text(encoding="utf-8")
        kept = json.loads(raw)
        self.assertEqual(kept["deepseek"], {"opened": {"a session": True}})
        self.assertTrue(kept["codex"]["pending"])                                  # it was saved on its way
        self.assertFalse([w for w in ("SECRET-REPLY", "WHOLE-ASK") if w in raw])

    def test_pending_of_the_wrong_shape_is_dropped_not_an_error(self):
        self.add(self.line("UserMessage", "请用新的做法，不要再用旧的") + self.noise(3))
        cf = self.root / ".ccx" / "seen" / "others.claude_inc.json"
        cs.turn_delta(self.p, self.root, "claude:inc")
        rec = json.loads(cf.read_text(encoding="utf-8"))
        rec["codex"].update({"rebuild": False, "since": rec["codex"]["ts"], "mtime": 0, "evmax": "x",
                             "pending": [None, 5, {"kind": "ask"}, {"ts": "no", "kind": "ask", "text": "t"},
                                         {"ts": 1.0, "kind": 3, "text": "t"}, {"ts": 2.0, "kind": "ask", "text": "kept ask"}]})
        cf.write_text(json.dumps(rec), encoding="utf-8")
        self.add(self.noise(2))
        out = cs.turn_delta(self.p, self.root, "claude:inc")
        self.assertIn("kept ask", out)

    def test_the_cursor_when_a_file_has_no_events_yet_differs_in_both_directions(self):
        """Declared: with no event newer than the window the whole-file read leaves the cursor at `now` (no event at all)
        or at the newest older event; this leaves it at the start of the window. Events stamped earlier than they were
        written, which an ordinary log does not have, then show in one and not the other."""
        # a: no event at all; later an event stamped 10 minutes ago (before the first turn's `now`)
        self.add(self.noise(2))
        cs.turn_delta(self.p, self.root, "claude:inc")
        with mock.patch.object(cs, "_new_events", side_effect=RuntimeError("whole")):
            cs.turn_delta(self.p, self.root, "claude:ref")
        self.add(self.line("UserMessage", "请用新的做法，不要再用旧的", ts=time.time() - 600))
        shown = cs.turn_delta(self.p, self.root, "claude:inc")
        with mock.patch.object(cs, "_new_events", side_effect=RuntimeError("whole")):
            hidden = cs.turn_delta(self.p, self.root, "claude:ref")
        self.assertIn("person asked", shown)
        self.assertEqual(hidden, "")
        # b: only an old event (2 h); later an event stamped 1 h ago (between it and the window)
        for r in ("claude_inc", "claude_ref"):
            (self.root / ".ccx" / "seen" / f"others.{r}.json").unlink()
        self.rollout.write_text(self.rollout.read_text(encoding="utf-8").splitlines()[0] + "\n"
                                + self.line("UserMessage", "an old ask 请只用旧的", ts=time.time() - 7200), encoding="utf-8")
        cs.turn_delta(self.p, self.root, "claude:inc")
        with mock.patch.object(cs, "_new_events", side_effect=RuntimeError("whole")):
            cs.turn_delta(self.p, self.root, "claude:ref")
        self.add(self.line("UserMessage", "请用新的做法，不要再用旧的 later", ts=time.time() - 3600))
        shown = cs.turn_delta(self.p, self.root, "claude:inc")
        with mock.patch.object(cs, "_new_events", side_effect=RuntimeError("whole")):
            other = cs.turn_delta(self.p, self.root, "claude:ref")
        self.assertEqual(shown, "")
        self.assertIn("later", other)

    def test_a_session_file_that_vanishes_after_the_listing_is_skipped(self):
        from ccx import transcript
        self.add(self.line("UserMessage", "x"))
        gone = self.rollout.with_name("rollout-2026-12-02T11-00-00-gone.jsonl")
        real = transcript._codex_sessions
        with mock.patch.object(transcript, "_codex_sessions", lambda home: [gone, *real(home)]):
            found = cs.find("codex", self.root, since_mtime=time.time() - cs.RECENT_SEC)
        self.assertEqual(found, self.rollout)


class TestStaleTmp(Env):
    def test_a_dead_writers_temp_file_is_removed_and_a_live_ones_is_not(self):
        target = self.work / "seen" / "c.json"
        target.parent.mkdir()
        dead = target.with_name("c.json.2147480000.tmp")
        junk = target.with_name("c.json.notapid.tmp")
        other = target.with_name("d.json.2147480000.tmp")
        live = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            mine = target.with_name(f"c.json.{live.pid}.tmp")
            for x in (dead, junk, other, mine):
                x.write_text("x")
            tailread.write_json(target, {"a": 1})
            self.assertFalse(dead.exists())
            self.assertTrue(junk.exists() and other.exists() and mine.exists())
            self.assertEqual(json.loads(target.read_text()), {"a": 1})
        finally:
            live.kill()
            live.wait()
