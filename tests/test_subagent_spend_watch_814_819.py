"""#814 / #819: the `[subagents] max_usd` watch prices a sub-agent request by its own prompt length (Haiku's long
tier) and counts only this attempt's sub-agent requests (fake transcripts only, no CLI)."""
import json
import re
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import subagents  # noqa: E402
from ccx.config import Paths, load_config  # noqa: E402
from ccx.delegate import _spend_watch  # noqa: E402
from ccx import learn  # noqa: E402
from test_ccx import Env  # noqa: E402

T0 = 1_800_000_000.0


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def row(mid, model, t=None, fresh=0, cached=0, out=0, write=0):
    e = {"type": "assistant", "isSidechain": True,
         "message": {"id": mid, "model": model, "usage": {
             "input_tokens": fresh, "cache_creation_input_tokens": write,
             "cache_read_input_tokens": cached, "output_tokens": out}}}
    if t is not None:
        e["timestamp"] = iso(t)
    return json.dumps(e)


class TestSpendWatch(Env):
    def folder(self, sid):
        slug = re.sub(r"[^A-Za-z0-9]", "-", str(self.work.resolve()))
        d = self.home_claude / "projects" / slug / sid / "subagents"
        d.mkdir(parents=True)
        return d

    def usd(self, model, **u):
        from ccx.cliparts import usage_dict
        p = Paths(self.hub)
        return learn.price_usd(p, "claude", model, usage_dict(
            fresh=u.get("fresh", 0), write=u.get("write", 0), cached=u.get("cached", 0), out=u.get("out", 0)))

    def check(self, sid, cap, since=0.0, model="haiku"):
        p = Paths(self.hub)
        return _spend_watch(p, load_config(p), "claude", {"model": model}, {"run_id": "r1", "session_id": sid},
                            since, cap, self.work)()

    # ---- #814: the request's own prompt length --------------------------------------------------------------

    def test_814_long_haiku_prompt_costs_five_times(self):
        d = self.folder("s814")
        (d / "agent-a.jsonl").write_text(row("m1", "claude-haiku-5-5", T0, cached=100_001, out=1000) + "\n",
                                         encoding="utf-8")
        flat = self.usd("claude-haiku-5-5", cached=100_001, out=1000)
        self.assertIn("stopped", self.check("s814", flat * 1.5))          # the flat price alone would stay under
        self.assertIn("stopped", self.check("s814", flat * 4.9))          # still under 5x: stops
        self.assertIsNone(self.check("s814", flat * 5.1))

    def test_814_exactly_100000_is_not_long_and_other_models_do_not_change(self):
        d = self.folder("s814b")
        (d / "agent-a.jsonl").write_text(row("m1", "claude-haiku-5-5", T0, cached=100_000, out=1000) + "\n"
                                         + row("m2", "claude-sonnet-5-5", T0, cached=150_000, out=1000) + "\n",
                                         encoding="utf-8")
        flat = (self.usd("claude-haiku-5-5", cached=100_000, out=1000)
                + self.usd("claude-sonnet-5-5", cached=150_000, out=1000))
        self.assertIsNone(self.check("s814b", flat * 1.01))
        self.assertIn("stopped", self.check("s814b", flat * 0.99))

    def test_814_each_request_is_priced_on_its_own_prompt(self):
        d = self.folder("s814c")
        (d / "agent-a.jsonl").write_text(row("m1", "claude-haiku-5-5", T0, cached=60_000) + "\n"
                                         + row("m2", "claude-haiku-5-5", T0, cached=60_000) + "\n",
                                         encoding="utf-8")                # two short requests: 120k together, not long
        flat = 2 * self.usd("claude-haiku-5-5", cached=60_000)
        self.assertIsNone(self.check("s814c", flat * 1.01))

    # ---- #819: only this attempt's requests ------------------------------------------------------------------

    def test_819_requests_before_the_attempt_start_are_left_out(self):
        d = self.folder("s819")
        (d / "agent-a.jsonl").write_text(
            row("old", "claude-sonnet-5-5", T0 - 600, fresh=200_000, out=20_000) + "\n"
            + row("new", "claude-sonnet-5-5", T0 + 5, fresh=1000, out=100) + "\n", encoding="utf-8")
        self.assertIn("stopped", self.check("s819", 0.10, since=0.0))      # default: everything, as before
        self.assertIsNone(self.check("s819", 0.10, since=T0))              # this attempt only
        kids = subagents.claude_children("s819", self.work, self.home_claude)
        self.assertEqual(len(kids), 2)                                     # other callers: unchanged
        kids = subagents.claude_children("s819", self.work, self.home_claude, since=T0)
        self.assertEqual([k["usage"]["input_tokens"] for k in kids], [1000])

    def test_819_equal_to_since_is_kept_and_rows_without_a_timestamp_are_kept(self):
        d = self.folder("s819b")
        (d / "agent-a.jsonl").write_text(
            row("eq", "claude-sonnet-5-5", T0, fresh=11) + "\n"
            + row("none", "claude-sonnet-5-5", None, fresh=22) + "\n"
            + json.dumps({"type": "assistant", "timestamp": "garbage", "message": {
                "id": "bad", "model": "claude-sonnet-5-5", "usage": {"input_tokens": 33}}}) + "\n"
            + row("old", "claude-sonnet-5-5", T0 - 1, fresh=44) + "\n", encoding="utf-8")
        kids = subagents.claude_children("s819b", self.work, self.home_claude, since=T0)
        self.assertEqual(sorted(k["usage"]["input_tokens"] for k in kids), [11, 22, 33])

    # ---- one message on several lines: the last line has the final output ----------------------------------------

    def test_a_message_on_several_lines_counts_once_with_its_last_output(self):
        d = self.folder("s811")
        (d / "agent-a.jsonl").write_text(
            row("m1", "claude-haiku-5-5", T0, cached=1000, out=4) + "\n"
            + row("m1", "claude-haiku-5-5", T0 + 2, cached=1000, out=771) + "\n", encoding="utf-8")
        kids = subagents.claude_children("s811", self.work, self.home_claude)
        self.assertEqual(len(kids), 1)
        self.assertEqual(kids[0]["usage"]["output_tokens"], 771)

    def test_rows_without_a_message_id_each_count(self):
        d = self.folder("noid")
        (d / "agent-a.jsonl").write_text(
            row(None, "claude-sonnet-5-5", T0, fresh=10) + "\n" + row(None, "claude-sonnet-5-5", T0, fresh=20) + "\n",
            encoding="utf-8")
        kids = subagents.claude_children("noid", self.work, self.home_claude)
        self.assertEqual(sorted(k["usage"]["input_tokens"] for k in kids), [10, 20])


if __name__ == "__main__":
    unittest.main()
