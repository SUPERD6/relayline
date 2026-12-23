"""#1220: Antigravity's own conversation logs feed the takeover notice and `ccx handoff --from-transcript
antigravity`. Synthetic logs in the record shapes counted read-only on a real machine (no content); an isolated
CCX_AGY_HOME, hub and tool homes; no real CLI is started."""
import json
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

from test_ccx import FAKES, Env

CID = "aaaa1111-2222-4333-8444-555566667777"
ASK = "add a custom delimiter to loader.py and tests"
STOPPED = "antigravity's session in this folder stopped mid-task"
OPEN = "antigravity's session in this folder is mid-task with no finish mark"
COLS = ("conversation_id TEXT, title TEXT, last_modified_time TEXT, workspace_uris TEXT, killed INTEGER, "
        "not_fully_idle INTEGER, parent_conversation_id TEXT")


def iso(ago=60):
    return datetime.fromtimestamp(time.time() - ago, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def user(text, i=0):
    return {"type": "USER_INPUT", "status": "DONE", "source": "USER_EXPLICIT", "step_index": i, "created_at": iso(),
            "content": f"<USER_REQUEST>\n{text}\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\nlocal time\n"
                       "</ADDITIONAL_METADATA>"}


def step(*calls, text="", i=1, status="DONE", bare=False):
    """`bare`: the texts among the arguments without the JSON around each that the real logs have (2026-12-23)."""
    e = {"type": "PLANNER_RESPONSE", "status": status, "source": "MODEL", "step_index": i, "created_at": iso(),
         "model": "m", "input_tokens": 1, "output_tokens": 1, "cache_read_tokens": 0}
    if calls:
        e["tool_calls"] = [{"name": n, "args": {k: json.dumps(v) if isinstance(v, str) and not bare else v for k, v in a.items()}}
                           for n, a in calls]
    if text:
        e["content"] = text
    return e


def result(i=2, error=None, status=None):
    e = {"type": "GENERIC", "status": status or ("ERROR" if error else "DONE"), "source": "MODEL", "step_index": i,
         "created_at": iso(), "content": "tool output"}
    if error:
        e["error"] = error
    return e


EDIT = ("edit_file", {"Path": "loader.py", "Target": "a", "Replacement": "b"})
RUN = ("run_command", {"CommandLine": "python -m pytest -q", "WaitMsBeforeAsync": 0, "toolSummary": "tests"})
READ = ("read_file", {"Path": "loader.py"})


class Base(Env):
    ccx_entrypoint = FAKES / "ccx_in_no_hurry.py"

    def setUp(self):
        super().setUp()
        self.agy = Path(self.tmp.name) / "agy"
        self.env["CCX_AGY_HOME"] = str(self.agy)
        os.environ["CCX_AGY_HOME"] = str(self.agy)

    def conversation(self, *records, cid=CID, folder=None, parent="", store="antigravity-cli", age=60):
        d = self.agy / store
        d.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(d / "conversation_summaries.db")
        con.execute(f"CREATE TABLE IF NOT EXISTS conversation_summaries ({COLS})")
        uri = f'["file:///{Path(folder or self.work).resolve().as_posix().lstrip("/")}"]'
        con.execute("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?)",
                    (cid, "", "2026-12-22 08:00:00.0000000+00:00", uri, 0, 1, parent))
        con.commit()
        con.close()
        log = d / "brain" / cid / ".system_generated" / "logs" / "transcript.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8", newline="")
        t = time.time() - age
        os.utime(log, (t, t))
        return log

    def delta(self, as_="claude", source="startup"):
        r = self.ccx("mem", "delta", "--as", as_,
                     stdin=json.dumps({"hook_event_name": "SessionStart", "source": source, "session_id": "s-new"}))
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout


class TestArguments(Base):
    """What a step says it did, with and without the JSON around each text."""

    def state(self, *calls, **more):
        from ccx.agents import agy_transcript
        return agy_transcript.READER.state(json.dumps(x) for x in (user(ASK), *(step(c, **more) for c in calls)))

    def test_a_place_is_read_as_it_is(self):
        win = "C:\\w\\new\\a.py"
        for more in ({}, {"bare": True}):
            for path in (win, "/w/a b.py"):
                st = self.state(("edit_file", {"Path": path, "Target": 'say "hi"'}),
                                ("run_command", {"Cwd": "/w", "CommandLine": '"/w/my tool" "a b"\nmake', "toolSummary": "x"}), **more)
                self.assertEqual((st["files"], st["cwd"]), ([path], "/w"), more)
                self.assertEqual(st["ran"], [("/w", '"/w/my tool" "a b"\nmake', True)], more)

    def test_a_place_cut_off_is_not_known(self):
        for call in (("edit_file", {"Path": '"/w/a'}), ("run_command", {"CommandLine": '"cd /w && ma'}),
                     ("run_command", {"CommandLine": '"make"', "Cwd": '"/w/'}), ("edit_file", {"Target": '"x"'}), ("run_command", {"Cwd": '"/w"'}),
                     ("invoke_subagent", {"Prompt": '"work only in /w/other and'}),
                     ("invoke_subagent", {"Subagents": '[{"Prompt":"work only in /w/oth'})):
            self.assertIn(("", None, True), self.state(call, bare=True)["ran"], call)

    def test_what_a_sub_agent_was_told_is_read_from_any_shape(self):
        many = [{"Role": "x", "Prompt": "work in /w/other\nthen fix"}]
        for told in (many[0]["Prompt"], many, json.dumps(many)):
            (_, said, shell), = self.state(("invoke_subagent", {"Subagents": told}))["ran"]
            self.assertIn("work in /w/other\nthen fix", said)
            self.assertFalse(shell)

    def test_the_project_it_was_at_is_told(self):
        import math
        from ccx import takeover
        up = Path(self.tmp.name).resolve() / "up"
        for x in ("one", "two"):
            (up / x / ".git").mkdir(parents=True)
        one, two = up / "one", up / "two"
        st = self.state(("edit_file", {"Path": str(two / "a.py")}), ("run_command", {"CommandLine": "make", "Cwd": str(two)}))
        self.assertEqual(takeover.projects(st, up), [(two, two)])                   # opened further up
        self.assertEqual(takeover._elsewhere(st, one, math.inf), two)               # opened in the one beside it


class TestNotice(Base):
    def test_cut_off_after_an_edit_is_offered_with_the_read_command(self):
        self.conversation(user(ASK), step(EDIT), result(), step(RUN, i=3))
        out = self.delta()
        self.assertIn(OPEN, out)
        self.assertIn(ASK, out)
        self.assertIn(f"--from-transcript antigravity --session {CID} --to claude --print", out)
        self.assertNotIn("antigravity's session", self.delta())                 # once

    def test_a_tool_error_is_never_taken_as_a_stop(self):
        # the model usually goes on after a failed tool; with no finish mark it may still be running: ask first
        self.conversation(user(ASK), step(EDIT), result(), step(RUN, i=3), result(i=4, error="exit 1: 2 failed"))
        out = self.delta()
        self.assertIn(OPEN, out)
        self.assertNotIn(STOPPED, out)

    def test_an_error_reading_like_a_usage_limit_is_said(self):
        self.conversation(user(ASK), step(EDIT), result(), step(RUN, i=3),
                          result(i=4, error="Individual quota reached. Please upgrade "
                                 "your subscription to increase your limits. Resets in 2h10m19s."))   # a real one's words
        out = self.delta()
        self.assertIn(OPEN, out)
        self.assertIn("usage limit was full", out)

    def test_quota_words_in_a_command_output_the_model_went_past_are_not_said(self):
        self.conversation(user(ASK), step(EDIT), result(), step(RUN, i=3),
                          result(i=4, error="exit 1: test_quota_reset failed"), step(EDIT, i=5), result(i=6))
        out = self.delta()
        self.assertIn(OPEN, out)
        self.assertNotIn("usage limit was full", out)

    def test_a_new_request_is_offered_again_and_a_new_one_with_no_work_is_not(self):
        log = self.conversation(user(ASK), step(EDIT), result())
        self.assertIn(OPEN, self.delta())
        with open(log, "a", encoding="utf-8", newline="") as fh:
            fh.write(json.dumps(step(text="Done.", i=3)) + "\n" + json.dumps(user("now the docs", i=4)) + "\n")
        self.assertNotIn("antigravity", self.delta())                            # asked, nothing done yet
        with open(log, "a", encoding="utf-8", newline="") as fh:
            fh.write(json.dumps(step(EDIT, i=5)) + "\n" + json.dumps(result(i=6)) + "\n")
        out = self.delta()
        self.assertIn(OPEN, out)
        self.assertIn("now the docs", out)

    def test_a_request_far_back_with_work_before_the_tail(self):
        from ccx import takeover as tk
        reads = [step(READ, i=10 + n) for n in range(4)]
        pad = {**step(READ, i=1), "content": "y" * (tk.WINDOW + 4096)}            # the edit: past the request's window
        big = {**result(i=99), "content": "x" * (tk.TAIL + 4096)}                 # and before the tail
        self.conversation(user(ASK), pad, step(EDIT, i=2), big, *reads)
        out = self.delta()
        self.assertIn(OPEN, out)
        self.assertIn(ASK, out)

    def test_a_finished_answer_is_not_offered(self):
        self.conversation(user(ASK), step(EDIT), result(), step(text="Done: delimiter added, tests pass.", i=3))
        self.assertNotIn("antigravity", self.delta())

    def test_reading_only_is_not_offered(self):
        self.conversation(user(ASK), step(READ), result())
        self.assertNotIn("antigravity", self.delta())

    def test_resume_shows_nothing(self):
        self.conversation(user(ASK), step(EDIT), result())
        self.assertNotIn("antigravity", self.delta(source="resume"))
        self.assertIn(OPEN, self.delta())                                         # still offered later

    def test_other_folders_sub_conversations_and_ccx_runs_are_not_offered(self):
        other = Path(self.tmp.name) / "elsewhere"
        other.mkdir()
        self.conversation(user(ASK), step(EDIT), result(), folder=other)
        self.conversation(user(ASK), step(EDIT), result(), cid="kid-0001", parent=CID)
        self.conversation(user("[ccx sub-task] fix it"), step(EDIT), result(), cid="ccxrun-0001")
        self.assertNotIn("antigravity", self.delta())

    def test_damaged_index_or_log_leaves_the_start_alone(self):
        (self.agy / "antigravity-cli").mkdir(parents=True)
        (self.agy / "antigravity-cli" / "conversation_summaries.db").write_bytes(b"not a database")
        self.assertNotIn("antigravity", self.delta())
        log = self.conversation(user(ASK), step(EDIT), result(), store="antigravity")
        log.write_bytes(b"\x00garbage\n{not json\n")
        self.assertNotIn("antigravity", self.delta())


class TestHandoff(Base):
    def handoff(self, *extra):
        return self.ccx("handoff", "--from-transcript", "antigravity", "--to", "claude", "--print", *extra)

    def test_print_gives_goal_last_words_files_and_failures(self):
        self.conversation(user(ASK), step(EDIT, text="Changing loader.py first."), result(),
                          step(RUN, i=3), result(i=4, error="exit 1: 2 failed"),
                          step(("write_file", {"Path": "test_loader.py", "Content": "x"}), text="Writing tests.", i=5))
        r = self.handoff()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(ASK, r.stdout)
        self.assertIn("Writing tests.", r.stdout)
        self.assertIn("loader.py", r.stdout)
        self.assertIn("test_loader.py", r.stdout)
        self.assertIn("python -m pytest -q", r.stdout)
        self.assertNotIn("ADDITIONAL_METADATA", r.stdout)

    def test_the_page_leads_to_the_conversation_it_went_on_with(self):
        self.conversation(user(ASK), step(EDIT), result())
        seen = self.hub / "ccx" / "takeover-seen.json"
        seen.parent.mkdir(parents=True, exist_ok=True)
        seen.write_text(json.dumps({"k": {"from": "claude", "session": "0123-abcd", "by": "antigravity", "by_session": CID,
                                          "at": time.time()}}), encoding="utf-8", newline="")
        self.assertIn("--from-transcript claude --session 0123-abcd", self.handoff().stdout)

    def test_session_by_id_and_none_found(self):
        self.conversation(user(ASK), step(EDIT), result())
        self.assertEqual(self.handoff("--session", CID).returncode, 0)
        r = self.handoff("--session", "no-such-conversation")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no antigravity session file found", r.stdout)

    def test_a_failure_is_tied_only_to_the_command_just_before_it(self):
        self.conversation(user(ASK), step(RUN), result(), result(i=3, error="second result"),
                          step(READ, RUN, i=5), result(i=6, error="exit 1"))
        r = self.handoff()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("second result", r.stdout)                             # not the step just before
        self.assertNotIn("exit 1", r.stdout)                                    # a step of two calls

    def test_mem_suggest_does_not_offer_it(self):
        r = self.ccx("mem", "suggest", "--from-transcript", "antigravity")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("invalid choice", r.stderr)

    def test_listed_among_the_readable_tools_but_its_usage_is_still_not_read(self):
        from ccx import sessions
        from ccx.commands.memory import _readable
        self.assertIn("antigravity", _readable())
        self.assertNotIn("antigravity", sessions.readable())      # spend and stats: still said to be unread
        self.assertIsNone(sessions.of("antigravity"))
