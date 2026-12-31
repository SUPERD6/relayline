"""#1026, #1037: one line of a session file that is damaged, nested too deep or of a form ccx does not know costs what that line
says, never the rest of the file, and whoever reads the result is told how many there were."""
import copy
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from ccx import context, context_share, leadcost, logfile, relay_usage, report, sessionmeta, sessions, transcript, trial, usage
from ccx.agents import sessions_claude
from ccx.config import Paths

NOW = time.time()
SID = "11111111-2222-3333-4444-555555555555"
DEEP = "[" * 200_000
WRONG = (None, 3, -3, float("nan"), float("inf"), 10 ** 400, "x", "\ud83d", "0001-01-01T00:00:00", True, [], [1], ["x"], {}, {"a": 1}, [[]], [{}], [{"type": []}])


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
                    yield way, json.dumps(value) if value == "\ud83d" else value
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
    monkeypatch.setenv("CODEX_SQLITE_HOME", str(tmp_path / "codex"))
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
    def test_what_a_hook_quotes_of_another_tools_conversation(self):
        from ccx.takeover import _quote
        assert _quote("half \ud83d of it, \U0001F600").encode("utf-8").decode("utf-8") == "half \ufffd of it, \U0001F600"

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
            context_share.summary(got, agent, SID, tmp_path, "x", 10 ** 6).encode("utf-8")
            assert context_share._valid_events(json.loads(json.dumps(context_share._compact(got))))


@pytest.mark.parametrize("agent", ["claude", "codex"])
class TestTheHandoff:
    def test_a_line_that_is_only_wrong_as_the_oldest_form_counts_too(self, agent, home):
        if agent == "claude":
            pytest.skip("Codex alone had one")
        user = {"timestamp": at(50), "type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "in between"}]}}
        odd = copy.deepcopy(user)
        odd["payload"]["content"] = 7
        d, _ = self.read(agent, home, CODEX_BEFORE[0], odd, "[1]", user)
        assert d["users"] == ["in between"] and d["lines_not_read"] == 2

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
            assert "z.py" in page and page.encode("utf-8")

    def test_half_a_character_anywhere(self, agent, home):
        """Each alone: of the commands that failed the page shows only the last."""
        before, after, samples = VENDORS[agent]
        call = CLAUDE_SAMPLES[5]
        assert call["message"]["content"][0]["name"] == "Bash"
        half, shown = "in \ud83d", 0
        for sample in samples:
            for way in places(sample):
                line = copy.deepcopy(sample)
                inner = line
                for k in way[:-1]:
                    inner = inner[k]
                if not way or not isinstance(inner[way[-1]], str):
                    continue
                inner[way[-1]] = inner[way[-1]].replace("b.py", half + "b.py") if "b.py" in inner[way[-1]] else inner[way[-1]].replace("one", half) if '"one"' in inner[way[-1]] else half
                _, page = self.read(agent, home, *before, *([call] if agent == "claude" else []), line, *after)
                assert page.encode("utf-8")
                shown += "in \ufffd" in page
        assert shown >= 6
        failed = samples[2 if agent == "claude" else 3]
        text = json.dumps(failed).replace("it failed", "it \\ud83d failed")
        d, page = self.read(agent, home, *before, *([call] if agent == "claude" else []), text, *after)
        assert d["failed"][0]["out"] == "it \ufffd failed" and "it \ufffd failed" in page and "lines_not_read" not in d

    def test_the_end_of_a_file_that_was_cut_off_is_said(self, agent, home):
        before, after, _ = VENDORS[agent]
        f = (claude_file if agent == "claude" else codex_file)(home, *before)
        f.write_bytes(f.read_bytes() + json.dumps(after[0]).encode()[:-20])
        assert sessions.of(agent).read(f)["lines_not_read"] == 1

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
    "tokens below zero": claude_turn("m2", "x", ago=50, input_tokens=-3),
    "session a list": {**claude_turn("m2", "x"), "sessionId": [1]}}.items()} | {"cut in its text": json.dumps(CLAUDE_SAMPLES[3]).split("in between")[0]}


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
        assert usage.unread_fields(unread) == {"claude_format_unread": 1}
        assert "1 Claude session file" in usage.unread_said(usage.unread_fields(unread))["claude_unread_note"]
        assert usage.claude_lost(NOW - 3600, NOW, set()) == [f"{SID}.jsonl"]
        assert not usage.claude_lost(NOW - 3600, NOW, set(), other) and usage.claude_lost(NOW - 3600, NOW, set(), SID)

    def test_any_value_of_another_form(self, home):
        for odd in other_forms(CLAUDE_SAMPLES[3:4]):
            claude_file(home, *CLAUDE_BEFORE, *odd, *CLAUDE_AFTER)
            got, unread = self.events()
            assert {e["session"] for e in got} >= {SID} and len(got) >= 2 and unread
            assert all(0 <= n < 10 ** 15 for e in got for n in e["usage"].values())
            p = Paths(home / "hub")
            assert report.summarize(p, report.collect(p, 1))["claude_format_unread"] == 1 and context.sessions(p, 1)          # priced too
            assert leadcost._lines(claude_file(home, *CLAUDE_BEFORE, *odd, *CLAUDE_AFTER))[-1]["message"]["id"] == "m3"

    def test_only_a_bad_line_in_the_time_asked_about_is_said(self, home):
        old = [claude_turn("m0", "x", ago=9000), DEEP.join(('{"type":"assistant","usage":', "")), claude_turn("m1", "x", ago=8000)]
        claude_file(home, *old, *CLAUDE_AFTER)
        assert self.events()[1] == [] and self.events(NOW - 10000)[1]
        assert not usage.claude_lost(NOW - 3600, NOW, set()) and usage.claude_lost(NOW - 8500, NOW, set())
        assert not usage.claude_lost(NOW - 9500, NOW - 9100, set())

    def test_a_bad_line_that_says_its_time_counts_then(self, home):
        odd = json.dumps(claude_turn("m1", "x", ago=5000, input_tokens="many"))
        claude_file(home, claude_turn("m0", "x", ago=9000), odd, *CLAUDE_AFTER)
        assert not self.events()[1] and usage.claude_lost(NOW - 5100, NOW - 4900, set()) and not usage.claude_lost(NOW - 8000, NOW - 5100, set())

    def test_a_helper_of_its_own(self, home):
        main = claude_file(home, *CLAUDE_BEFORE, *CLAUDE_AFTER)
        helper = main.with_suffix("") / "subagents" / "agent-1.jsonl"
        helper.parent.mkdir(parents=True)
        helper.write_text(text_of(*CLAUDE_BEFORE, USAGE_BAD["usage a list"]), encoding="utf-8", newline="")
        assert usage.claude_lost(NOW - 3600, NOW, set(), SID) == ["agent-1.jsonl"]
        assert usage.window_usage("claude", NOW - 3600, NOW, set(), SID)["unread"] == 1
        assert not usage.claude_lost(NOW - 3600, NOW, {SID}) and not self.events(exclude={SID})[1]      # one of a run of ccx

    @pytest.mark.parametrize("bad", ["usage a list", "too deep inside"])
    def test_the_trial(self, home, bad):
        p, memo = Paths(home / "hub"), {}
        lead = lambda: trial._lead(p, "claude", NOW - 3600, NOW, SID, set(), memo=memo)      # noqa: E731
        claude_file(home, *CLAUDE_BEFORE, *CLAUDE_AFTER)
        assert lead()["turns"] == 2 and "unmeasured" not in trial.session_cost(p, SID)
        memo.clear()
        claude_file(home, *CLAUDE_BEFORE, USAGE_BAD[bad], *CLAUDE_AFTER)
        got = lead()
        assert usage.CLAUDE_LOST in got["unmeasured"] and got["unread"] == [f"claude/{SID}.jsonl"]
        cost = trial.session_cost(p, SID)
        assert cost["turns"] == 2 and usage.CLAUDE_LOST in cost["unmeasured"]                   # not a small spend
        assert "1 Claude session file(s) have a line" in trial.markdown({"trial": {"id": "t", "start": NOW, "end": NOW}, "arms": {}, "claude_format_unread": 1})

    @pytest.mark.parametrize("command", [["stats", "--summary"], ["lead"]])
    def test_on_the_command_line(self, home, command, capsys, monkeypatch):
        from ccx.cli import main
        monkeypatch.setenv("CCX_HUB", str(home / "hub"))
        claude_file(home, *CLAUDE_BEFORE, USAGE_BAD["usage a list"], *CLAUDE_AFTER)
        assert main(command) == 0
        said = json.loads(capsys.readouterr().out)
        assert said["claude_format_unread"] == 1 and "1 Claude session file(s)" in said["claude_unread_note"]

    def test_the_old_lead_of_a_relay(self, home):
        packet = {"source": "claude", "source_session": SID, "captured_at": at(0)}
        claude_file(home, *CLAUDE_BEFORE, *CLAUDE_AFTER)
        assert relay_usage.old_lead_usage(packet)[0]["input_tokens"] == 20
        claude_file(home, *CLAUDE_BEFORE, DEEP.join(('{"type":"assistant","usage":', "")), *CLAUDE_AFTER)
        assert relay_usage.old_lead_usage(packet) == (None, "", f"its session file records {usage.CLAUDE_LOST}")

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
        assert s["claude_format_unread"] == 1 and "lead_not_read" not in s and s["totals"]
        assert "1 Claude session file(s) have a line about usage that is damaged" in report.render_html(s)
        unread: list = []
        assert context.sessions(p, 1, unread)[0]["turns"] == 2 and usage.unread_said(usage.unread_fields(unread))
        w = usage.window_usage("claude", NOW - 3600, NOW, set(), SID)
        assert (w["usage"], w["unread"], w["messages"]) == ({}, 1, 2)                         # a sample with a hole in it is none
        claude_file(home, *CLAUDE_BEFORE, *CLAUDE_AFTER)
        assert "claude_format_unread" not in report.summarize(p, report.collect(p, 1))
        assert usage.window_usage("claude", NOW - 3600, NOW, set(), SID)["usage"]["input_tokens"] == 20
        assert trial.session_cost(p, SID)["turns"] == 2


class TestWhatALeadReadsAgain:
    """`ccx lead --breakdown`, `--suggest`, `--cache` (and the web page's look at one conversation)."""

    def look(self, home, agent, *lines):
        f = (claude_file if agent == "claude" else codex_file)(home, *lines)
        p = Paths(home / "hub")
        got = [leadcost.breakdown(p, agent, f), leadcost.suggest(p, agent, f), leadcost.cache_breaks(p, agent, f)]
        json.dumps(got, allow_nan=False)
        return got

    def test_claude(self, home):
        shape = {"type": "api-request-shape", "timestamp": at(150), "shape": {"system": [{"text": "s" * 400}], "tools": [{"name": "mcp__a__b", "description": "d"}]}}
        request = {"type": "api-request", "timestamp": at(149), "cacheControl": [{"value": {"ttl": "1h"}}], "shapeHash": "h"}
        notes = [{"type": "attachment", "timestamp": at(148), "attachment": a} for a in (
            {"type": "instructions", "files": [{"path": "A.md", "content": "x"}]}, {"type": "skill_listing", "content": "x"},
            {"type": "mcp_instructions_delta", "addedBlocks": ["x"]}, {"type": "agent_listing_delta", "addedLines": ["x"]},
            {"type": "deferred_tools_delta", "addedNames": ["x"]}, {"type": "hook_additional_context", "content": ["x"]},
            {"type": "edited_text_file", "filename": "CLAUDE.md"})]
        first, last = claude_turn("m1", "a", ago=140, cache_creation_input_tokens=90_000), claude_turn("m9", "b", "z.py", ago=5, cache_creation_input_tokens=95_000)
        whole = self.look(home, "claude", first, last)
        assert whole[1]["recent_turns"] == 2 and len(whole[2]["breaks"]) == 1 and not any("unreadable_lines" in g for g in whole)
        for sample in (shape, request, *notes, claude_turn("m5", "c", "a.py", ago=50, cache_creation={"ephemeral_1h_input_tokens": 5})):
            odd = [line for _, line in with_other_values(sample)]
            got = self.look(home, "claude", first, *odd, last)
            assert got[1]["recent_turns"] >= 2 and got[0]["first_turn_tokens"] and (got[2]["breaks"] or sample["type"] == "assistant")
        below = claude_turn("m0", "x", ago=145, input_tokens=-10 ** 6)
        got = self.look(home, "claude", below, first, last)
        assert got[0]["first_turn_tokens"] == 90_010 and [g["unreadable_lines"] for g in got] == [1, 1, 1]
        got = self.look(home, "claude", first, "[1]", USAGE_BAD["usage a list"], last)
        assert [g["unreadable_lines"] for g in got] == [2, 2, 2] and "2 line(s) are damaged" in got[2]["note"]
        assert [{k: v for k, v in g.items() if k not in ("unreadable_lines", "note")} for g in got] == [{k: v for k, v in g.items() if k != "note"} for g in whole]

    def test_codex(self, home):
        def used(n, ago):
            use = {"input_tokens": n, "cached_input_tokens": 0, "output_tokens": 1}
            return {"timestamp": at(ago), "type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": use, "last_token_usage": use}}}
        turn = {"timestamp": at(150), "type": "turn_context", "payload": {"model": "gpt-6.3-astra", "effort": "high", "collaboration_mode": {"settings": {"reasoning_effort": "low"}}}}
        tools = {"timestamp": at(149), "type": "response_item", "payload": {"type": "additional_tools", "tools": [{"name": "mcp__a", "tools": [{"name": "b"}]}]}}
        said = {"timestamp": at(148), "type": "response_item", "payload": {"type": "message", "role": "developer", "content": [{"type": "input_text", "text": "## Skills"}]}}
        state = {"timestamp": at(147), "type": "world_state", "payload": {"state": {"agents_md": {"directory": "/w", "text": "x"}}}}
        ended = {"timestamp": at(100), "type": "event_msg", "payload": {"type": "mcp_tool_call_end", "invocation": {"server": "a"}}}
        head, first, last = CODEX_BEFORE[0], used(90_000, 140), used(95_000, 5)
        whole = self.look(home, "codex", head, turn, first, last)
        assert whole[0]["first_turn_tokens"] == 90_000 and len(whole[2]["breaks"]) == 1
        for sample in (head, turn, tools, said, state, ended, used(50, 50)):
            odd = [line for _, line in with_other_values(sample)]
            got = self.look(home, "codex", head, *odd, turn, first, last)
            assert got[2]["breaks"]


class TestTheLastTurn:
    @pytest.mark.parametrize("state", [False, True])
    @pytest.mark.parametrize("bad", [*USAGE_BAD.values()], ids=USAGE_BAD)
    def test_a_bad_line_costs_only_itself(self, home, state, bad):
        for lines in ((*CLAUDE_BEFORE, bad, *CLAUDE_AFTER), (*CLAUDE_BEFORE, *CLAUDE_AFTER, bad)):
            f = claude_file(home, *lines)
            got = sessions_claude._last_turn(f, home / "state.json") if state else sessions_claude._last_turn(f)
            fine = bad in (USAGE_BAD["no time"], USAGE_BAD["session a list"])           # what is odd in it is not asked for here
            assert got[1] == "claude-opus-5-6" and got[0]["input_tokens"] == 10 and got[2] == 2 + fine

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

    def test_a_bad_header_of_another_conversation(self, home):
        """The newest file is looked at first: one bad header of any project ended the search for this one's."""
        root = home / "w"
        root.mkdir()
        head = {**CODEX_BEFORE[0], "payload": {**CODEX_BEFORE[0]["payload"], "cwd": str(root)}}
        f = codex_file(home, head, *CODEX_BEFORE[1:])
        os.utime(f, (NOW - 60, NOW - 60))
        other = f.with_name(f.name.replace("1111", "9999"))
        odd = [json.dumps(line) for _, line in with_other_values({**head, "payload": {**head["payload"], "cwd": "/elsewhere"}})]
        for first in (*NO_RECORD.values(), *odd):
            other.write_text(first + "\n", encoding="utf-8", newline="")
            sessionmeta._header.cache_clear()
            assert transcript.find_codex_session(root, set()) == f, first[:200]
            rows = usage.codex_threads()
            assert SID in [r["thread"] for r in rows]
            assert all(isinstance(r["thread"], str) and isinstance(r["cwd"], (str, type(None))) for r in rows), first[:200]


class TestWhatALeadPrinted:
    def test_a_bad_line_in_the_output(self):
        result = {"type": "result", "subtype": "success", "is_error": False, "result": "a\u2028b", "session_id": SID,
                  "usage": {"input_tokens": 7, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 2}}
        for bad in ("{" + DEEP, '{"a":' + DEEP, '{"cut', "[1]"):
            got = relay_usage.child_usage("claude", text_of(bad, json.dumps(result, ensure_ascii=False)))
            assert got["input_tokens"] == 7 and got["output_tokens"] == 2

    def test_an_answer_with_a_line_separator_in_it(self):
        from ccx.agents.claude import claude_ended, parse_claude
        from ccx.agents.codex import parse_codex
        said = {"type": "result", "subtype": "success", "is_error": False, "result": "a\u2028b\x85c", "session_id": SID, "usage": {"input_tokens": 7, "output_tokens": 2}}
        out = text_of(json.dumps(said, ensure_ascii=False))
        assert parse_claude(out, "", 0).raw_text == "a\u2028b\x85c" and claude_ended(out)
        item = {"type": "item.completed", "item": {"type": "agent_message", "text": "a\u2028b"}}
        turn = {"type": "turn.completed", "usage": {"input_tokens": 7, "cached_input_tokens": 0, "output_tokens": 2}}
        assert parse_codex(text_of(json.dumps(item, ensure_ascii=False), turn), "", 0, None).raw_text == "a\u2028b"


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
        f.write_text(f.read_text(encoding="utf-8").replace("[1]\n", "") + '{"timestamp": "', encoding="utf-8", newline="")      # going on just now
        assert "unreadable_lines" not in context_share.peek(p, "codex", root, SID)
        f.write_text(f.read_text(encoding="utf-8") + "\n", encoding="utf-8", newline="")
        text, meta = context_share.for_run(p, {}, "codex", SID, root)
        assert meta["unreadable_lines"] == 1 and "z.py" in text
