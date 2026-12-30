"""H10: how much the lead's own conversation re-reads each turn, and the one-line hint (fake transcripts only)."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import context  # noqa: E402
from ccx.config import Paths  # noqa: E402
from ccx.sync import sync_all, uninstall  # noqa: E402
from test_ccx import Env  # noqa: E402


def transcript(path: Path, turns: int, cached: int, model: str = "claude-opus-5-5") -> Path:
    lines = [{"type": "user", "message": {"content": "hi"}}]
    for i in range(turns):
        lines.append({"type": "assistant", "sessionId": "s1", "timestamp": "2026-10-24T10:00:00Z",
                      "message": {"id": f"m{i}", "model": model,
                                  "usage": {"input_tokens": 10, "cache_creation_input_tokens": 500,
                                            "cache_read_input_tokens": cached, "output_tokens": 200}}})
    lines.append({"type": "assistant", "isSidechain": True, "message": {"id": "side", "usage": {"input_tokens": 9}}})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
    return path


class TestHint(Env):
    def test_quiet_when_short_then_the_gap_doubles(self):
        p = Paths(self.hub)
        f = transcript(self.work / "t.jsonl", 3, 20_000)
        hook = {"session_id": "s1", "transcript_path": str(f), "prompt": "hi"}
        self.assertEqual(context.hint(p, "claude", hook), "")                 # 20.5k a turn: nothing
        transcript(f, 30, 400_000)
        text = context.hint(p, "claude", hook)
        self.assertIn("re-reads about 401k tokens every turn", text)
        self.assertIn("30 turns", text)
        self.assertEqual(context.hint(p, "claude", hook), "")                 # just said it
        shown = [30]
        for n in range(31, 331):                                              # gaps of 20, 40, 80, 160 turns
            transcript(f, n, 400_000)
            if context.hint(p, "claude", hook):
                shown.append(n)
        self.assertEqual(shown, [30, 50, 90, 170, 330])
        self.assertEqual(context.hint(p, "codex", hook), "")                  # no per-turn hook for Codex yet

    def test_the_price_of_a_long_request_and_of_a_model_without_one(self):
        """Haiku 5.5 takes five times the price for a request over 100k; no known price is not $0."""
        import time
        from unittest import mock
        from ccx import usage
        p = Paths(self.hub)
        hook = {"session_id": "s1", "transcript_path": str(self.work / "t.jsonl"), "prompt": "hi"}
        transcript(self.work / "t.jsonl", 30, 200_000, "claude-haiku-5-5")
        self.assertIn("≈ $0.010 a turn", context.hint(p, "claude", hook))            # 200k cached: not $0.002
        for old, new in (('"cache_creation_input_tokens": 500', '"cache_creation_input_tokens": 200000'),
                         ('"cache_read_input_tokens": 200000', '"cache_creation": {"ephemeral_1h_input_tokens": 200000}')):
            f = self.work / "t.jsonl"
            f.write_text(f.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
        from ccx.agents.sessions_claude import _last_turn_claude_whole
        for got in (context.hint(p, "claude", {**hook, "session_id": "s2"}),
                    context.advice({"agent": "claude", "turns": 1, "last_turn_tokens": 200_000,
                                    "usd_per_turn": context.request_usd(p, "claude", "claude-haiku-5-5",
                                                                        _last_turn_claude_whole(f)[0])})):
            self.assertIn("≈ $0.20", got)                                     # written to be kept for an hour: not $0.125
        transcript(self.work / "t.jsonl", 60, 200_000, "claude-unheard-of-9")
        text = context.hint(p, "claude", hook)
        self.assertIn("what a turn costs is not known, 60 turns", text)
        self.assertNotIn("$", text)
        e = {"agent": "claude", "role": "lead", "ts": time.time(), "usage": usage.usage_dict(cached=200_000)}
        rows = [{**e, "session": "a", "model": "claude-haiku-5-5"}, {**e, "session": "a", "model": "claude-haiku-5-5"},
                {**e, "session": "b", "model": "claude-unheard-of-9"},
                {**e, "session": "a", "model": "<synthetic>", "usage": usage.usage_dict()}]        # an API error's line
        with mock.patch.object(usage, "lead_events", return_value=(rows, [])):
            got = {s["session"]: (s["usd_per_turn"], s["usd_total"]) for s in context.sessions(p)}
        self.assertEqual(got, {"a": (0.0, 0.02), "b": (None, None)})

    def test_a_machine_turn_gets_no_hint_and_does_not_count(self):
        from ccx.board import MARK
        p = Paths(self.hub)
        f = transcript(self.work / "t.jsonl", 30, 400_000)
        hook = {"session_id": "s1", "transcript_path": str(f)}
        notices = [None, "", " \n\t", ["hi"], "<task-notification>\n<task-id>b1</task-id>\n</task-notification>",
                   " \t<task-notification/>", '<cross-session-message from="other">hi</cross-session-message>',
                   "Another Claude session sent a message: hello", "[SYSTEM NOTIFICATION - NOT USER INPUT] done",
                   "[SYSTEM NOTIFICATION] complete", "Another Claude session sent a message\nhello",
                   f"  {MARK}: the background ccx run r1 you started has finished] ok"]
        state = p.state / "context-hints.json"
        for turns, before in ((30, None), (50, {"s1": 30, "#shown": {"s1": 1}})):   # before the first, and when due
            transcript(f, turns, 400_000)
            self.assertEqual(context.hint(p, "claude", hook), "")      # missing prompt
            for prompt in notices:
                self.assertEqual(context.hint(p, "claude", {**hook, "prompt": prompt}), "")
            self.assertEqual(json.loads(state.read_text(encoding="utf-8")) if state.exists() else None, before)
            self.assertNotEqual(context.hint(p, "claude", {**hook, "prompt": "go on"}), "")
        transcript(f, 90, 400_000)                                            # a mention further in is a person's turn
        self.assertNotEqual(context.hint(p, "claude", {**hook, "prompt": "why <task-notification> here?"}), "")

    def test_similar_prefixes_still_get_a_hint(self):
        p = Paths(self.hub)
        f = transcript(self.work / "t.jsonl", 30, 400_000)
        for i, prompt in enumerate(("<task-notificationX> syntax?", "<cross-session-messagebook> example",
                                    "[SYSTEM NOTIFICATIONS] explain", "[CCX BOARD #1]", "Another Claude session sent a messenger",
                                    "Another Claude session sent a message yesterday. Why?")):
            hook = {"session_id": f"s{i}", "transcript_path": str(f), "prompt": prompt}
            self.assertNotEqual(context.hint(p, "claude", hook), "", prompt)

    def test_state_saved_before_the_back_off_counts_as_one_hint(self):
        p = Paths(self.hub)
        f = transcript(self.work / "t.jsonl", 49, 400_000)
        hook = {"session_id": "s1", "transcript_path": str(f), "prompt": "hi"}
        state = p.state / "context-hints.json"
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text('{"s1": 30, "other": 7}', encoding="utf-8")
        self.assertEqual(context.hint(p, "claude", hook), "")                 # 19 turns after it
        transcript(f, 50, 400_000)
        self.assertNotEqual(context.hint(p, "claude", hook), "")
        # the entry stays a bare number (an older ccx does int() on it); the count sits beside it
        self.assertEqual(json.loads(state.read_text(encoding="utf-8")), {"s1": 50, "other": 7, "#shown": {"s1": 2}})

    def test_two_conversations_keep_their_own_count(self):
        p = Paths(self.hub)
        a = transcript(self.work / "a.jsonl", 30, 400_000)
        b = transcript(self.work / "b.jsonl", 30, 400_000)
        shown = {"a": [], "b": []}
        for n in range(30, 131):                                              # b starts 10 turns behind a
            for sid, f, turns in (("a", a, n), ("b", b, n - 10)):
                if turns < 30:
                    continue
                transcript(f, turns, 400_000)
                if context.hint(p, "claude", {"session_id": sid, "transcript_path": str(f), "prompt": "hi"}):
                    shown[sid].append(turns)
        self.assertEqual(shown, {"a": [30, 50, 90], "b": [30, 50, 90]})
        saved = json.loads((p.state / "context-hints.json").read_text(encoding="utf-8"))
        self.assertEqual(saved, {"a": 90, "b": 90, "#shown": {"a": 3, "b": 3}})

    def test_an_older_ccx_can_share_the_state_file(self):
        p = Paths(self.hub)
        f = transcript(self.work / "t.jsonl", 30, 400_000)
        state = p.state / "context-hints.json"
        for sid in ("s1", "s2"):
            for n in (30, 50):
                transcript(f, n, 400_000)
                hook = {"session_id": sid, "transcript_path": str(f), "prompt": "hi"}
                self.assertNotEqual(context.hint(p, "claude", hook), "")
        saved = json.loads(state.read_text(encoding="utf-8"))
        for sid in ("s1", "s2"):                                              # an older ccx does int(state[sid])
            self.assertIs(type(saved[sid]), int)
            self.assertEqual(int(saved[sid]), 50)
        saved["s1"] = 70                                                      # what it does: set its turn, write all back
        state.write_text(json.dumps(saved), encoding="utf-8")
        self.assertEqual(json.loads(state.read_text(encoding="utf-8"))["#shown"], {"s1": 2, "s2": 2})
        hook = {"session_id": "s1", "transcript_path": str(f), "prompt": "hi"}
        transcript(f, 109, 400_000)                                           # upgraded again: 40 turns from there
        self.assertEqual(context.hint(p, "claude", hook), "")
        transcript(f, 110, 400_000)
        self.assertNotEqual(context.hint(p, "claude", hook), "")

    def test_a_damaged_state_never_fails_the_turn(self):
        p = Paths(self.hub)
        f = transcript(self.work / "t.jsonl", 40, 400_000)
        hook = {"session_id": "s1", "transcript_path": str(f), "prompt": "hi"}
        state = p.state / "context-hints.json"
        state.parent.mkdir(parents=True, exist_ok=True)
        fresh = {"s1": 40, "#shown": {"s1": 1}}
        for text in ("[]", "null", "7", "not json", '{"s1": "x"}', '{"s1": [30, 0]}', '{"s1": [true, 1]}',
                     '{"s1": [1, 2, 3]}', '{"s1": true}', '{"s1": -5}', '{"s1": null, "#shown": []}'):
            with self.subTest(text):                                          # no usable last turn: as never shown
                state.write_text(text, encoding="utf-8")
                self.assertNotEqual(context.hint(p, "claude", hook), "")
                self.assertEqual(json.loads(state.read_text(encoding="utf-8")), fresh)
        for count in ("0", "-1", "true", '"x"', "[2]"):                       # a bad count: one hint so far
            with self.subTest(count=count):
                state.write_text('{"s1": 20, "#shown": {"s1": %s}}' % count, encoding="utf-8")
                self.assertNotEqual(context.hint(p, "claude", hook), "")      # 20 turns later: due
                self.assertEqual(json.loads(state.read_text(encoding="utf-8")), {"s1": 40, "#shown": {"s1": 2}})
        state.write_text('{"s1": 20, "#shown": {"s1": 1000000000000}}', encoding="utf-8")
        self.assertEqual(context.hint(p, "claude", hook), "")                 # a huge count: quiet, not a crash

    def test_a_sub_agent_gets_no_hint(self):
        from unittest import mock
        f = transcript(self.work / "t.jsonl", 30, 400_000)
        hook = {"session_id": "sub", "transcript_path": str(f), "prompt": "hi"}
        with mock.patch.dict("os.environ", {"CCX_DEPTH": "1"}):
            self.assertEqual(context.hint(Paths(self.hub), "claude", hook), "")
        r = self.ccx("lead", "--hint", "--as", "claude", stdin=json.dumps(hook), env={"CCX_DEPTH": "1"})
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        r = self.ccx("turn", "--as", "claude", stdin=json.dumps(hook), env={"CCX_DEPTH": "1"})
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.assertIn("re-reads about", context.hint(Paths(self.hub), "claude", hook))   # the lead still does

    def test_cli_hint_reads_the_hook_json_and_never_fails(self):
        f = transcript(self.work / "t.jsonl", 5, 300_000)
        hook = {"session_id": "x", "transcript_path": str(f), "prompt": "hi"}
        r = self.ccx("lead", "--hint", "--as", "claude", stdin=json.dumps(hook))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("[ccx]", r.stdout)
        r = self.ccx("lead", "--hint", "--as", "claude", stdin="not json")
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def hint_bytes(self, raw: bytes, codepage: str = "gbk"):
        """`lead --hint` with raw stdin bytes, in a child whose text stdin is `codepage` (a Windows console)."""
        import subprocess
        e = {**self.env, "PYTHONIOENCODING": codepage}
        return subprocess.run([sys.executable, str(self.ccx_entrypoint), "lead", "--hint", "--as", "claude"],
                              cwd=self.work, env=e, capture_output=True, input=raw)

    def test_hint_reads_utf8_hook_json_whatever_the_console_code_page(self):
        d = self.work / "项目-中文"
        d.mkdir()
        f = transcript(d / "t.jsonl", 5, 300_000)
        def hook(sid):                      # a new session each time: a session is hinted once
            return json.dumps({"session_id": sid, "transcript_path": str(f), "prompt": "你好，世界"},
                              ensure_ascii=False).encode("utf-8")
        for cp in ("gbk", "cp1252"):
            with self.subTest(codepage=cp):
                r = self.hint_bytes(hook(cp), cp)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn(b"[ccx]", r.stdout)
        r = self.hint_bytes(b"\xef\xbb\xbf" + hook("bom"))                                # a BOM is dropped
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(b"[ccx]", r.stdout)

    def test_hint_empty_or_bad_input_stays_quiet(self):
        for raw in (b"", b"not json", b"\xef\xbb\xbf", "{\"p\": \"你\"".encode("utf-8")):
            with self.subTest(raw=raw):
                r = self.hint_bytes(raw)
                self.assertEqual((r.returncode, r.stdout), (0, b""), r.stderr)

    def test_lead_sessions_and_uninstall(self):
        transcript(self.home_claude / "projects" / "proj" / "s1.jsonl", 4, 250_000)
        r = self.ccx("lead", "--hours", "100000")
        self.assertEqual(r.returncode, 0, r.stderr)
        s = json.loads(r.stdout)["sessions"][0]
        self.assertEqual((s["turns"], s["last_turn_tokens"]), (4, 250_510))
        self.assertTrue(s["advice"])
        p = Paths(self.hub)
        sync_all(p, apply=True, parts=["hooks"])
        uninstall(p, apply=True)
        st = json.loads((self.home_claude / "settings.json").read_text(encoding="utf-8"))
        self.assertNotIn("UserPromptSubmit", st.get("hooks", {}))


if __name__ == "__main__":
    unittest.main()
