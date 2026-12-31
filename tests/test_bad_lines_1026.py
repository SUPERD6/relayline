"""#1026, #1037: one line of a session file that is damaged, nested too deep or of a form ccx does not know costs what that line
says, never the rest of the file, and whoever reads the result is told how many there were."""
import copy
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from ccx import context, context_share, leadcost, logfile, relay_usage, report, sessions, transcript, trial, usage
from ccx.agents import sessions_claude
from ccx.config import Paths

NOW = time.time()
SID = "11111111-2222-3333-4444-555555555555"
DEEP = "[" * 200_000
WRONG = (None, 3, float("nan"), float("inf"), 10 ** 400, "x", True, [], [1], ["x"], {}, {"a": 1}, [[]], [{}], [{"type": []}])


def at(ago: float) -> str:
    return datetime.fromtimestamp(NOW - ago, timezone.utc).isoformat().replace("+00:00", "Z")


def claude_user(text, ago=100):
    return {"type": "user", "timestamp": at(ago), "sessionId": SID, "message": {"role": "user", "content": [{"type": "text", "text": text}]}}


def claude_turn(mid, text, file=None, ago=90, **use):
    blocks = [{"type": "text", "text": text}]
    if file:
        blocks.append({"type": "tool_use", "id": "t" + mid, "name": "Edit", "input": {"file_path": file}})
    return {"type": "assistant", "timestamp": at(ago), "sessionId": SID, "uuid": "u" + mid, "message": {
        "id": mid, "role": "assistant", "model": "claude-opus-5-6", "content": blocks,
        "usage": {"input_tokens": 10, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 1, **use}}}


CLAUDE_BEFORE = [claude_user("we use sqlite from now on"), claude_turn("m1", "started on it", "a.py")]
CLAUDE_AFTER = [claude_turn("m3", "now the last words", "z.py", ago=10)]
CLAUDE_SAMPLES = [
    claude_user("in between", 50), {**claude_user("", 50), "message": {"role": "user", "content": "in between"}},
    {"type": "user", "timestamp": at(50), "message": {"content": [
        {"type": "tool_result", "tool_use_id": "tm2", "is_error": True, "content": "it failed"}]}},
    claude_turn("m2", "in between", "b.py", ago=50, cache_creation={"ephemeral_1h_input_tokens": 0, "ephemeral_5m_input_tokens": 0}),
    *({"type": "assistant", "timestamp": at(50), "message": {"id": "m2", "content": [{"type": "tool_use", "id": "tm2", "name": n, "input": i}]}}
      for n, i in (("TodoWrite", {"todos": [{"content": "one", "status": "pending"}]}), ("Bash", {"command": "make"}),
                   ("mcp__x__update_plan", {"items": [{"content": "one", "status": "pending"}]}),
                   ("mcp__x__update_plan", {"advance": True, "done": [1], "start": 1})))]


def codex_item(kind, ago=50, **item):
    return {"timestamp": at(ago), "type": "event_msg", "payload": {"type": "item_completed", "item": {"type": kind, **item}}}


def codex_says(kind, text, ago=50, **more):
    return codex_item(kind, ago, content=[{"type": "text", "text": text}], **more)


CODEX_BEFORE = [{"timestamp": at(200), "type": "session_meta", "payload": {"id": SID, "cwd": "/w", "originator": "codex_cli_rs"}},
                codex_says("UserMessage", "we use sqlite from now on", 100), codex_item("FileChange", 90, changes={"a.py": {}})]
CODEX_AFTER = [codex_says("AgentMessage", "now the last words", 10, phase="final_answer"), codex_item("FileChange", 9, changes={"z.py": {}})]
CODEX_SAMPLES = [
    codex_says("UserMessage", "in between"), codex_says("AgentMessage", "in between", phase="final_answer"),
    codex_item("FileChange", changes={"b.py": {}}),
    codex_item("CommandExecution", command=["bash", "-lc", "make"], exit_code=2, aggregated_output="it failed"),
    *({"timestamp": at(50), "type": "event_msg", "payload": p} for p in (
        {"type": "user_message", "message": "in between"}, {"type": "agent_message", "message": "in between"},
        {"type": "task_complete", "last_agent_message": "in between"}, {"type": "task_started"})),
    *({"timestamp": at(50), "type": "response_item", "payload": p} for p in (
        {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "in between"}]},
        {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "in between"}]},
        {"type": "function_call", "name": "update_plan", "arguments": json.dumps({"plan": [{"step": "one", "status": "pending"}]})},
        {"type": "function_call", "name": "apply_patch", "arguments": json.dumps({"input": "*** Update File: b.py\n"})},
        {"type": "custom_tool_call", "name": "apply_patch", "input": "*** Update File: b.py\n"})),
    {"timestamp": at(50), "type": "session_meta", "payload": {"id": SID, "cwd": "/w", "source": {"subagent": {"thread_spawn": {"parent_thread_id": "p"}}}}}]


def dsh(kind, ago=50, **data):
    return {"time": (NOW - ago) * 1000, "type": kind, "data": data}


def dsh_said(kind, text, ago=50):
    blocks = [{"type": "text", "text": text}]
    return dsh(kind, ago, content=blocks) if kind == "user/message" else dsh(kind, ago, message={"content": blocks})


DSH_BEFORE = [{"cwd": "/w"}, dsh_said("user/message", "we use sqlite from now on", 100),
              dsh("tool/call", 90, name="edit", arguments=json.dumps({"file_path": "a.py"}))]
DSH_AFTER = [dsh_said("assistant/message", "now the last words", 10), dsh("tool/call", 9, name="write", arguments=json.dumps({"file_path": "z.py"}))]
DSH_SAMPLES = [dsh_said("user/message", "in between"), dsh_said("assistant/message", "in between"),
               dsh("tool/call", name="edit", arguments=json.dumps({"file_path": "b.py"})),
               dsh("tool/call", name="todo_write", arguments=json.dumps({"todos": [{"content": "one", "status": "pending"}]}))]

# a line in no form anybody knows, whatever tool wrote the file
NO_RECORD = {"a list": "[1, 2]", "a number": "3", "null": "null", "a text": '"assistant \\"usage\\""', "too deep": DEEP,
             "too deep inside": '{"type":"assistant","timestamp":"' + at(50) + '","message":{"usage":' + DEEP,
             "a number too long": '{"type":"assistant","message":{"usage":{"input_tokens":' + "9" * 5000 + "}}}",
             "cut off": json.dumps(CLAUDE_SAMPLES[3])[:-30], "cut off early": '{"typ', "two in one": json.dumps(CLAUDE_SAMPLES[3])[:-30] + '{"type": "x"}'}


def places(x, way=()):
    """The way to every value in a record, itself included."""
    yield way
    for k, v in x.items() if isinstance(x, dict) else enumerate(x) if isinstance(x, list) else ():
        yield from places(v, (*way, k))


def with_other_values(record: dict):
    """The record again and again, each time with one value of it, at any depth, of another form, or gone."""
    for way in places(record):
        for value in (*WRONG, "gone"):
            new = copy.deepcopy(record)
            if not way:
                if value != "gone":
                    yield way, value
                continue
            inner = new
            for k in way[:-1]:
                inner = inner[k]
            if value == "gone":
                del inner[way[-1]]
            else:
                inner[way[-1]] = value
            yield way, new


def text_of(*lines) -> str:
    return "\n".join(x if isinstance(x, str) else json.dumps(x) for x in lines) + "\n"


def other_forms(samples):
    """One text per sample, its odd lines each between two good ones: a file each would take minutes."""
    return [[line for _, line in with_other_values(s)] for s in samples]


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setenv("CCX_HOME", str(tmp_path / "hub"))
    return tmp_path


def claude_file(home, *lines, name=SID) -> Path:
    f = home / "claude" / "projects" / "-w" / f"{name}.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes((lines[0] if isinstance(lines[0], str) and len(lines) == 1 else text_of(*lines)).encode("utf-8"))
    return f


def codex_file(home, *lines) -> Path:
    f = home / "codex" / "sessions" / "2026" / "12" / "31" / f"rollout-2026-12-31T00-00-00-{SID}.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(text_of(*lines).encode("utf-8"))
    return f


VENDORS = {"claude": (CLAUDE_BEFORE, CLAUDE_AFTER, CLAUDE_SAMPLES), "codex": (CODEX_BEFORE, CODEX_AFTER, CODEX_SAMPLES),
           "deepseek": (DSH_BEFORE, DSH_AFTER, DSH_SAMPLES)}
READERS = {"claude": context_share.events_claude_text, "codex": context_share.events_codex_text,
           "deepseek": lambda text: context_share.events_dsh(text.splitlines())}


class TestTheHelper:
    def test_each_bad_line_is_counted_and_the_rest_taken(self):
        got = []
        lines = ['{"a": 1}', "", "  ", *NO_RECORD.values(), '{"a": 2}']
        assert logfile.read_records(lines, lambda e: got.append(e["a"]) if "a" in e else e["message"]["usage"]["nothing"]) == len(NO_RECORD)
        assert got == [1, 2]

    def test_an_error_of_the_disk_or_of_ccx_itself_is_not_hidden(self):
        def full(_):
            raise OSError("disk")
        with pytest.raises(OSError):
            logfile.read_records(['{"a": 1}'], full)

    def test_a_bad_piece_does_not_cost_the_pieces_after_it(self):
        got = []
        with pytest.raises(TypeError):
            logfile.take_each([1, None, 3], lambda x: got.append(x + 1))
        assert got == [2, 4]


@pytest.mark.parametrize("agent", VENDORS)
class TestWhatASessionIsAbout:
    @pytest.mark.parametrize("bad", NO_RECORD.values(), ids=NO_RECORD)
    def test_a_line_that_is_no_record(self, agent, bad):
        before, after, _ = VENDORS[agent]
        got, plain = READERS[agent](text_of(*before, bad, *after)), READERS[agent](text_of(*before, *after))
        assert list(got) == list(plain) and len(plain) > 3
        assert (got.unreadable_lines, plain.unreadable_lines) == (1, 0)

    def test_the_samples_themselves_are_read(self, agent):
        for sample in VENDORS[agent][2]:
            assert READERS[agent](text_of(sample)).unreadable_lines == 0, sample

    def test_any_value_of_another_form(self, agent, tmp_path):
        before, after, samples = VENDORS[agent]
        for odd in other_forms(samples):
            got = READERS[agent](text_of(*before, *odd, *after))
            plain = READERS[agent](text_of(*before, *after))
            assert [e for e in got if e in plain] == list(plain)
            assert got.unreadable_lines
            assert "z.py" in context_share.summary(got, agent, SID, tmp_path, "x", 10 ** 6)          # and what was read can be shown
            assert context_share._valid_events(json.loads(json.dumps(context_share._compact(got))))


@pytest.mark.parametrize("agent", ["claude", "codex"])
class TestTheHandoff:
    def read(self, agent, home, *lines):
        f = (claude_file if agent == "claude" else codex_file)(home, *lines)
        d = sessions.of(agent).read(f)
        return d, transcript.build(d, home, f, max_chars=10 ** 6, on_disk=False)

    @pytest.mark.parametrize("bad", NO_RECORD.values(), ids=NO_RECORD)
    def test_a_line_that_is_no_record(self, agent, home, bad):
        before, after, _ = VENDORS[agent]
        d, page = self.read(agent, home, *before, bad, bad, *after)
        plain, page0 = self.read(agent, home, *before, *after)
        assert d.pop("lines_not_read") == 2 and d == plain
        assert plain["users"] == ["we use sqlite from now on"] and plain["files"] == ["a.py", "z.py"] and plain["final"] == "now the last words"
        assert "2 line(s) of the session file are damaged" in page and "damaged" not in page0

    def test_any_value_of_another_form(self, agent, home):
        before, after, samples = VENDORS[agent]
        for odd in other_forms(samples):
            d, page = self.read(agent, home, *before, *odd, *after)
            assert d["users"][0] == "we use sqlite from now on" and d["files"][0] == "a.py" and d["files"][-1] == "z.py"
            assert d["final"] == "now the last words" and d["session"] == SID and d["lines_not_read"]
            assert "z.py" in page

    def test_a_text_with_a_line_separator_in_it_is_one_line(self, agent, home):
        before, after, samples = VENDORS[agent]
        odd = json.dumps(samples[0], ensure_ascii=False).replace("in between", "in\u2028be\u2029tw\x85een")
        d, _ = self.read(agent, home, *before, odd, *after)
        assert len(d["users"]) == 2 and d["users"][1].endswith("een") and "lines_not_read" not in d

    def test_a_piece_of_a_message_that_is_odd_does_not_cost_the_rest_of_it(self, agent, home):
        if agent == "codex":
            pytest.skip("Codex has a line for each")
        both = claude_turn("m2", "said beside it", "b.py", ago=50)
        both["message"]["content"][1:1] = [{"type": "text", "text": 7}, {"type": "tool_use", "name": "Edit", "input": [1]}, "x"]
        d, _ = self.read(agent, home, *CLAUDE_BEFORE, both)
        assert d["final"] == "said beside it" and d["files"] == ["a.py", "b.py"] and d["lines_not_read"] == 1


def whole(ev):
    return sorted((e["session"], e["usage"]["input_tokens"], e["model"]) for e in ev)


USAGE_BAD = {k: v for k, v in NO_RECORD.items() if '"assistant' in v and 'usage"' in v}
USAGE_BAD |= {k: json.dumps(e) for k, e in {
    "message a text": {"type": "assistant", "message": "usage"}, "usage a list": {"type": "assistant", "message": {"usage": [1]}},
    "tokens a word": claude_turn("m2", "x", ago=50, input_tokens="many"), "tokens a table": claude_turn("m2", "x", ago=50, output_tokens={"a": 1}),
    "tokens without end": claude_turn("m2", "x", ago=50, input_tokens=float("inf")), "no time": {**claude_turn("m2", "x"), "timestamp": 5},
    "session a list": {**claude_turn("m2", "x"), "sessionId": [1]}}.items()}


class TestClaudesUsage:
    def events(self, since=NOW - 3600, exclude=frozenset()):
        unread, skipped = [], []
        ev = sessions.events("claude", since, set(exclude), unread=unread, skipped=skipped)[0]
        assert not skipped
        return ev, unread

    @pytest.mark.parametrize("bad", USAGE_BAD.values(), ids=USAGE_BAD)
    def test_one_line_costs_one_turn_and_is_said(self, home, bad):
        claude_file(home, *CLAUDE_BEFORE, *CLAUDE_AFTER)
        other = "99999999-2222-3333-4444-555555555555"
        claude_file(home, {**claude_turn("m9", "x"), "sessionId": other}, name=other)
        plain, none = self.events()
        assert len(plain) == 3 and not none
        claude_file(home, *CLAUDE_BEFORE, bad, *CLAUDE_AFTER)
        got, unread = self.events()
        assert whole(got) == whole(plain)
        assert usage.unread_fields(unread) == {"claude_lines_unread": 1}
        assert "1 Claude session file" in usage.unread_said(usage.unread_fields(unread))["claude_unread_note"]
        assert usage.claude_lost(NOW - 3600, NOW, set()) == [f"{SID}.jsonl"]
        assert not usage.claude_lost(NOW - 3600, NOW, set(), other) and usage.claude_lost(NOW - 3600, NOW, set(), SID)

    def test_any_value_of_another_form(self, home):
        for odd in other_forms(CLAUDE_SAMPLES[3:4]):
            claude_file(home, *CLAUDE_BEFORE, *odd, *CLAUDE_AFTER)
            got, unread = self.events()
            assert {e["session"] for e in got} >= {SID} and len(got) >= 2 and unread
            json.dumps([e["usage"] for e in got], allow_nan=False)
            assert leadcost._lines(claude_file(home, *CLAUDE_BEFORE, *odd, *CLAUDE_AFTER))[-1]["message"]["id"] == "m3"

    def test_only_a_bad_line_in_the_time_asked_about_is_said(self, home):
        old = [claude_turn("m0", "x", ago=9000), DEEP.join(('{"type":"assistant","usage":', "")), claude_turn("m1", "x", ago=8000)]
        claude_file(home, *old, *CLAUDE_AFTER)
        assert self.events()[1] == [] and self.events(NOW - 10000)[1]
        assert not usage.claude_lost(NOW - 3600, NOW, set()) and usage.claude_lost(NOW - 8500, NOW, set())
        assert not usage.claude_lost(NOW - 9500, NOW - 9100, set())

    def test_the_line_being_written_is_none(self, home):
        claude_file(home, text_of(*CLAUDE_BEFORE) + json.dumps(CLAUDE_AFTER[0])[:-40])
        got, unread = self.events()
        assert len(got) == 1 and not unread
        claude_file(home, text_of(*CLAUDE_BEFORE) + json.dumps(CLAUDE_AFTER[0]))             # it is whole, only the end is not there
        assert len(self.events()[0]) == 2

    def test_a_run_of_ccx_itself_is_not_said(self, home):
        claude_file(home, *CLAUDE_BEFORE, USAGE_BAD["usage a list"], *CLAUDE_AFTER)
        assert self.events(exclude={SID}) == ([], [])

    def test_the_report_and_the_trial_say_it(self, home):
        claude_file(home, *CLAUDE_BEFORE, USAGE_BAD["usage a list"], *CLAUDE_AFTER)
        p = Paths(home / "hub")
        s = report.summarize(p, report.collect(p, 1))
        assert s["claude_lines_unread"] == 1 and "lead_not_read" not in s and s["totals"]
        assert "1 Claude session file(s) have a line about usage that is damaged" in report.render_html(s)
        unread: list = []
        assert context.sessions(p, 1, unread)[0]["turns"] == 2 and usage.unread_said(usage.unread_fields(unread))
        w = usage.window_usage("claude", NOW - 3600, NOW, set(), SID)
        assert (w["usage"], w["unread"], w["messages"]) == ({}, 1, 2)                         # a sample with a hole in it is none
        claude_file(home, *CLAUDE_BEFORE, *CLAUDE_AFTER)
        assert "claude_lines_unread" not in report.summarize(p, report.collect(p, 1))
        assert usage.window_usage("claude", NOW - 3600, NOW, set(), SID)["usage"]["input_tokens"] == 20
        assert trial.session_cost(p, SID)["turns"] == 2


class TestTheLastTurn:
    @pytest.mark.parametrize("state", [False, True])
    @pytest.mark.parametrize("bad", [*USAGE_BAD.values()], ids=USAGE_BAD)
    def test_a_bad_line_costs_only_itself(self, home, state, bad):
        for lines in ((*CLAUDE_BEFORE, bad, *CLAUDE_AFTER), (*CLAUDE_BEFORE, *CLAUDE_AFTER, bad)):
            f = claude_file(home, *lines)
            got = sessions_claude._last_turn(f, home / "state.json") if state else sessions_claude._last_turn(f)
            assert got[1] == "claude-opus-5-6" and got[0]["input_tokens"] in (0, 10)
            if '"id": "m2"' in bad and bad not in NO_RECORD.values():      # an answer all the same: its number, time or session is odd
                assert got[2] == 3 and (got[0]["input_tokens"] == 10 or lines[-1] is bad)
            else:
                assert got[2] == 2 and got[0]["input_tokens"] == 10

    @pytest.mark.parametrize("state", [False, True])
    def test_a_text_with_a_line_separator_in_it(self, home, state):
        odd = json.dumps(claude_turn("m2", "a\u2028b", ago=50), ensure_ascii=False)
        f = claude_file(home, *CLAUDE_BEFORE, odd)
        assert (sessions_claude._last_turn(f, home / "s.json") if state else sessions_claude._last_turn(f))[2] == 2
        assert sessions_claude.claude_stream_floor(text_of(*CLAUDE_BEFORE, odd))["input_tokens"] == 20

    def test_what_a_run_used_so_far(self):
        state = {"tokens": 0}
        for odd in (*USAGE_BAD.values(), *map(json.dumps, other_forms(CLAUDE_SAMPLES[3:4])[0])):
            state = sessions_claude._live_tokens(state, odd)
        before = state["tokens"]
        assert sessions_claude._live_tokens(state, json.dumps(CLAUDE_AFTER[0]))["tokens"] == before + 11


class TestACodexConversation:
    @pytest.mark.parametrize("bad", [*NO_RECORD.values(), '{"type":"event_msg","payload":"event_msg"}', '["event_msg"]'])
    def test_whether_somebody_is_in_it(self, home, bad):
        now = [{"timestamp": at(5), "type": "event_msg", "payload": {"type": "task_started"}}]
        codex_file(home, *CODEX_BEFORE, bad, *now, bad)
        assert usage.thread_activity(SID)["busy"] is True

    def test_the_list_of_conversations(self, home):
        f = codex_file(home, *CODEX_BEFORE)
        for first in NO_RECORD.values():
            other = f.with_name(f.name.replace("1111", "9999"))
            other.write_text(first + "\n", encoding="utf-8", newline="")
            assert SID in [r["thread"] for r in usage.codex_threads()]


class TestWhatALeadPrinted:
    def test_a_bad_line_in_the_output(self):
        result = {"type": "result", "subtype": "success", "is_error": False, "result": "a\u2028b", "session_id": SID,
                  "usage": {"input_tokens": 7, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 2}}
        for bad in ("{" + DEEP, '{"a":' + DEEP, '{"cut', "[1]"):
            got = relay_usage.child_usage("claude", text_of(bad, json.dumps(result)))
            assert got["input_tokens"] == 7 and got["output_tokens"] == 2


class TestLookingAtAnothersConversation:
    def test_it_is_said(self, home):
        root = home / "w"
        root.mkdir()
        f = codex_file(home, {**CODEX_BEFORE[0], "payload": {**CODEX_BEFORE[0]["payload"], "cwd": str(root)}}, *CODEX_BEFORE[1:], "[1]", *CODEX_AFTER)
        os.utime(f)
        p = Paths(home / "hub")
        got = context_share.peek(p, "codex", root, SID)
        assert got["unreadable_lines"] == 1 and "could not read 1 line(s)" in got["text"] and "z.py" in got["text"]
        assert "unreadable_frames" not in got
        text, meta = context_share.for_run(p, {}, "codex", SID, root)
        assert meta["unreadable_lines"] == 1 and "z.py" in text
