"""A new release of a CLI may give a token count another name or form. What ccx then adds up is too low: it says that the
rest is unknown, as when a CLI says nothing at all (#1564), and a form it cannot read ends the attempt, not ccx. Made-up
output; the fake CLIs for the whole way."""
import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ccx import FAKES, ROOT, Env  # noqa: E402

from ccx import metering, needsyou, relay_usage  # noqa: E402
from ccx.agents import get  # noqa: E402
from ccx.agents.sessions_claude import _claude_usage  # noqa: E402
from ccx.commands import workqueue  # noqa: E402
from ccx.reqstats import claude_request_usages  # noqa: E402
from ccx.cliparts import Outcome, counts, read_back  # noqa: E402

ANSWER = json.dumps({"status": "done", "summary": "s"})
CLAUDE = {"input_tokens": 10, "cache_creation_input_tokens": 2000, "cache_read_input_tokens": 5000, "output_tokens": 300}
MODEL = {"inputTokens": 20, "cacheCreationInputTokens": 2000, "cacheReadInputTokens": 9000, "outputTokens": 600, "webSearchRequests": 1,
         "costUSD": 0.1, "contextWindow": 200000, "maxOutputTokens": 32000}
DSH = {"inputTokens": 1200, "outputTokens": 100, "cacheReadTokens": 3000, "totalTokens": 4300, "reasoningTokens": 40}
AGY = {"input_tokens": 3000, "output_tokens": 300, "thinking_tokens": 200, "cache_read_tokens": 6000, "total_tokens": 9300}
GEMINI = {"total_tokens": 9300, "input_tokens": 9000, "output_tokens": 300, "cached": 6000, "input": 3000, "duration_ms": 900, "tool_calls": 2}


def lines(cli, usage, model=None):
    if cli == "claude":
        return [{"type": "result", "session_id": "s", "result": ANSWER, "usage": usage, **({"modelUsage": model} if model is not None else {})}]
    if cli == "dsh":
        return [{"type": "status", "phase": "step_end", "usage": usage}, {"type": "final", "text": ANSWER}]
    if cli == "gemini":
        return [{"type": "message", "role": "assistant", "content": ANSWER}, {"type": "result", "status": "success", "stats": usage}]
    return [{"event": "init", "conversation_id": "s"},
            {"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": ANSWER, "usage": usage}},
            {"event": "result", "result": {"conversation_id": "s", "status": "SUCCESS", "response": ANSWER, "usage": usage}}]


def said(cli, usage, model=None):
    return get(cli).parse("\n".join(map(json.dumps, lines(cli, usage, model))), "", 0, None)


def renamed(usage, name, new="another_name_for_it"):
    return {(new if k == name else k): v for k, v in usage.items()}


ALL = [("claude", CLAUDE), ("dsh", DSH), ("gemini", GEMINI), ("antigravity", AGY)]


@pytest.mark.parametrize("cli, usage", ALL)
def test_what_they_say_today_is_all_there_is(cli, usage):
    assert not said(cli, usage).usage_short and any(said(cli, usage).usage.values())
    for more in ({"a_new_number": 7}, {"service_tier": "standard", "server_tool_use": {"n": 1}}):
        assert not said(cli, {**usage, **more}).usage_short
    cache = next(k for k in usage if "cache" in k.lower())
    assert not said(cli, {k: v for k, v in usage.items() if k != cache}).usage_short           # nothing from a cache


@pytest.mark.parametrize("cli, usage, name", [
    *[("claude", CLAUDE, k) for k in CLAUDE], *[("dsh", DSH, k) for k in ("inputTokens", "outputTokens", "cacheReadTokens")],
    *[("gemini", GEMINI, k) for k in ("input_tokens", "output_tokens", "cached")],
    *[("antigravity", AGY, k) for k in ("input_tokens", "output_tokens", "cache_read_tokens")]])
def test_a_count_under_another_name_is_not_left_out_without_a_word(cli, usage, name):
    assert said(cli, renamed(usage, name)).usage_short
    assert said(cli, {**usage, name: [usage[name]]}).usage_short                               # or in another form
    assert said(cli, [usage]).usage_short


@pytest.mark.parametrize("name", ["inputTokens", "cacheCreationInputTokens", "cacheReadInputTokens", "outputTokens"])
def test_claudes_totals_by_model(name):
    whole = said("claude", CLAUDE, {"m": MODEL})
    assert not whole.usage_short and whole.usage["cached_input_tokens"] == 9000 and whole.usage["output_tokens"] == 600
    assert said("claude", CLAUDE, {"m": renamed(MODEL, name)}).usage_short
    assert said("claude", CLAUDE, [MODEL]).usage_short


def test_counts():
    assert counts({"a": 1, "b": "2", "c": 3.0}, "a", "b", "c", "d") == ([1, 2, 3, 0], True)
    assert counts(None, "a") == counts({}, "a") == ([0], True)
    assert counts({"a": 1, "x": 0}, "a", "b") == ([1, 0], True)
    assert counts({"a": 1.5}, "a") == ([1], False)
    for odd in (True, -1, "many", float("nan"), {"n": 1}):
        assert counts({"a": odd}, "a") == ([0], False), odd


@pytest.mark.parametrize("more, whole", [
    ({"request_tokens": 5}, False), ({"returned_tokens": "5"}, False), ({"totalInputTokens": 5}, False),
    ({"input_details": {"cached": 5}}, False), ({"input_details": {"cached": 0}}, True), ({"reasoning_tokens": 5}, True),
    ({"total_tokens": 5}, True), ({"costUSD": 5}, True), ({"num_turns": 5}, True), ({"server_tool_use": {"n": 5}}, True),
    ({"output_details": {"reasoning_tokens": 5}}, True)])
def test_which_numbers_may_be_the_one_that_is_not_there(more, whole):
    assert counts({"a": 1, **more}, "a", "b") == ([1, 0], whole)
    assert counts({"a": 1, "b": 2, **more}, "a", "b") == ([1, 2], True)


def test_claude_through_a_service_that_leaves_one_out():
    use = {"input_tokens": 1, "cache_creation_input_tokens": 10, "output_tokens": 5, "cache_creation": {"ephemeral_1h_input_tokens": 10}}
    assert not said("claude", use).usage_short
    assert said("claude", renamed(use, "cache_creation_input_tokens")).usage_short


def test_a_transcript_in_another_form():
    short = []
    rows = [{"type": "assistant", "message": {"id": {"n": 1}, "usage": CLAUDE}}, {"type": "assistant", "message": "x", "usage": CLAUDE}]
    assert _claude_usage(map(json.dumps, rows[:1]), short)["output_tokens"] == 300 and not short
    assert _claude_usage(map(json.dumps, rows), short)["output_tokens"] == 300 and short
    assert [u["output_tokens"] for u in claude_request_usages(map(json.dumps, rows))] == [300]


def test_claudes_writes_kept_for_an_hour_cost_more():
    hour = {"ephemeral_1h_input_tokens": 2000, "ephemeral_5m_input_tokens": 0}
    assert said("claude", {**CLAUDE, "cache_creation": hour}).usage["cache_write_1h_tokens"] == 2000
    assert not said("claude", {**CLAUDE, "cache_creation": hour}).usage_short
    for odd in ([hour], renamed(hour, "ephemeral_1h_input_tokens")):
        assert said("claude", {**CLAUDE, "cache_creation": odd}).usage_short


def test_claudes_answer_and_price_in_another_form():
    def end(**more):
        return get("claude").parse(json.dumps({**lines("claude", CLAUDE)[0], "result": "", **more}), "", 0, None)
    for answer in ({"status": "done"}, '{"status": "done"}'):
        assert end(structured_output=answer).result == {"status": "done"}
    assert end(structured_output=[1]).result is None
    assert end(structured_output="", result='{"status": "done"}').result == {"status": "done"}
    assert [end(total_cost_usd=x).cost_usd for x in (0.1, "0.1", {"usd": 0.1}, True)] == [0.1, None, None, None]


def test_geminis_error_in_words():
    out = get("gemini").parse('{"type":"result","status":"error","error":"429 RESOURCE_EXHAUSTED: quota"}', "", 1, None)
    assert out.kind == "quota" and "RESOURCE_EXHAUSTED" in out.error


def test_the_leads_usage_is_unknown_then():
    assert relay_usage.child_usage("claude", json.dumps(lines("claude", CLAUDE)[0]))
    assert relay_usage.child_usage("claude", json.dumps(lines("claude", renamed(CLAUDE, "output_tokens"))[0])) is None


def test_a_form_that_cannot_be_read_ends_the_attempt_only():
    def parse(*a):
        raise AttributeError("'str' object has no attribute 'get'")
    out = read_back(parse, "", "", 0)
    assert not out.ok and out.kind == "error" and out.usage_short and "newer than this ccx" in out.error
    assert read_back(parse, "", "", 0, None, "s").session_id == "s"
    assert read_back(lambda *a: Outcome(ok=True, session_id=["s"]), "", "", 0, None, "t").session_id == "t"
    codex = get("codex").parse('{"type":"item.completed","item":"x"}\n{"type":"turn.failed","error":"model overloaded"}', "", 1, None)
    assert codex.error == "model overloaded"


class TestTheReceipt(Env):
    def newer(self, cli, change="", after="", more=("--tier", "T1", "--no-escalate"), **env):
        """A run with the fake CLI of that name; `change` changes each event `e`, `after` runs at its end."""
        shim = self.work.parent / "newer.py"
        shim.write_text("import glob, json, os, subprocess, sys\n"
                        f"r = subprocess.run([sys.executable, {str(FAKES / f'fake_{cli}.py')!r}, *sys.argv[1:]], capture_output=True)\n"
                        "for x in r.stdout.decode('utf-8').splitlines():\n"
                        "    e = json.loads(x) if x.startswith('{') else None\n"
                        "    if e:\n"
                        f"        {change or 'pass'}\n"
                        "    print(json.dumps(e) if e else x)\n"
                        f"{after}\nsys.stderr.buffer.write(r.stderr)\nsys.exit(r.returncode)\n", encoding="utf-8")
        r = self.ccx("run", "--from", "user", "--to", cli, *more, "--mode", "read", "--no-fallback", "look",
                     env={f"CCX_{cli.upper()}_BIN": str(shim), **env})
        out = json.loads(r.stdout)
        record = json.loads((self.hub / "ccx" / "runs" / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        return r, out, record["attempts"][-1], record

    def test_says_that_the_rest_is_unknown_and_takes_the_whole_of_what_the_day_kept_for_it(self):
        r, out, attempt, record = self.newer("dsh", "if 'usage' in e: e['usage']['promptTokens'] = e['usage'].pop('inputTokens')",
                                             DEEPSEEK_API_KEY="made-up")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(attempt["usage_partial"] and metering.cost_unknown(attempt))
        self.assertEqual(out["usage_unread"]["attempts"], 1)
        self.assertIn("unknown", out["recap"])
        self.assertTrue(metering.day_lost(record), record.get("day_part"))

    def test_nothing_new_for_a_cli_that_says_it_as_ever(self):
        r, out, attempt, record = self.newer("dsh", DEEPSEEK_API_KEY="made-up")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("usage_partial", attempt)
        self.assertNotIn("usage_unread", out)
        self.assertFalse(metering.day_lost(record))

    def test_a_claude_that_was_ended_on_the_way(self):
        """What it used is then read from its transcript."""
        at = ("for f in glob.glob(os.environ['CLAUDE_CONFIG_DIR'] + '/projects/*/*.jsonl'):\n"
              "    s = open(f, encoding='utf-8').read()\n"
              "    open(f, 'w', encoding='utf-8', newline='').write(s.replace(%s))")
        for new, partial in (("'', ''", None), ("'cache_read_input_tokens', 'cached_tokens'", True)):
            with self.subTest(new):
                _, out, attempt, _ = self.newer("claude", after=at % new, FAKE_STATUS="vanish", FAKE_TRANSCRIPT_OUT="1380")
                self.assertEqual((attempt.get("usage_partial"), metering.cost_unknown(attempt)), (partial, bool(partial)))
                self.assertEqual((attempt["usage"]["output_tokens"], attempt["usage"]["cached_input_tokens"] > 0), (1380, not partial))

    def test_out_of_quota_after_work_whose_counts_all_have_other_names(self):
        """Not the $0 of one that was refused at once."""
        for step, unknown in (("", False), ("""print('{"type":"status","phase":"step_end","usage":{"fresh_in":900}}')""", True)):
            with self.subTest(step):
                _, _, attempt, _ = self.newer("dsh", after=step, DEEPSEEK_API_KEY="made-up", FAKE_STATUS_DSH="quota")
                self.assertEqual((attempt["kind"], metering.cost_unknown(attempt)), ("quota", unknown))

    def test_a_form_that_cannot_be_read(self):
        """One receipt, of unknown cost, in its session; no other model is asked, and nothing is learned of this one."""
        entry = self.work.parent / "ccx_older.py"
        entry.write_text(f"import sys\nsys.path.insert(0, {str(ROOT)!r})\nfrom ccx import cli, runners\n"
                         "def parse(*a):\n    return 'x'.get('y')\n"
                         "runners.PARSERS['claude'] = parse\nsys.exit(cli.main())\n", encoding="utf-8")
        self.ccx_entrypoint = entry
        r, out, attempt, record = self.newer("claude", more=("--tier", "T1"))
        self.assertNotIn("Traceback", r.stderr)
        self.assertEqual((out["ok"], out["kind"], len(record["attempts"])), (False, "env", 1))
        self.assertIn("newer than this ccx knows", attempt["error"])
        self.assertTrue(attempt["session_id"] and record["session_id"] == attempt["session_id"])
        self.assertTrue(metering.cost_unknown(attempt))
        self.assertIn("Update ccx", out["hint"])
        self.assertNotIn("could not start a process", out["hint"] + out["needs_lead"])
        self.assertIn("does not know the form", workqueue._backpressure("env", record)["ask"])
        self.assertIsNone(record.get("learned"))
        act = needsyou._act(record, None, time.time(), None)
        self.assertEqual((act["what"], act["why"][0]), ("a_env_newer", "w_env_newer"))

    def test_a_session_number_in_another_form(self):
        for cli, change in (("codex", "e['thread_id'] = {'id': 'x'}"), ("claude", "e['session_id'] = ['x']")):
            with self.subTest(cli):
                r, out, attempt, _ = self.newer(cli, f"if 'thread_id' in e or 'session_id' in e: {change}")
                self.assertNotIn("Traceback", r.stderr)
                self.assertEqual((out["ok"], attempt["session_id"]), (True, None))

    def test_a_list_where_an_object_was(self):
        r, out, attempt, _ = self.newer("claude", "if 'usage' in e: e['usage'] = [e['usage']]")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((out["ok"], attempt["usage"], metering.cost_unknown(attempt)), (True, {}, True))
