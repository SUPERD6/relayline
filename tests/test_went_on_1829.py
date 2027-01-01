"""#1829: an old conversation is told, when the person writes in it again, what another tool did in this folder
since they last wrote there. Synthetic session files with times in them, isolated homes and hub; no real CLI is started."""
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import test_takeover_antigravity as agy
from ccx import hookbudget, went_on
from ccx.config import Paths
from test_start_notice_610 import Base as AllThree
from test_takeover import CSID, HOUR, SID, claude_lines, tool

BACK = "after the person last wrote in this conversation"
FIRST = "Begin your answer by telling the person in one line who went on and how far it got"


def iso(ago):
    return datetime.fromtimestamp(time.time() - ago, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def at(ago, *records):
    return [{**x, "timestamp": iso(ago)} for x in records]


def said(text="Done."):
    return {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}


def patch(*files):
    body = "*** Begin Patch\n" + "".join(f"*** Update File: {f}\n@@\n-a\n+b\n" for f in files) + "*** End Patch"
    return {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "apply_patch", "input": body}}


DONE = {"type": "event_msg", "payload": {"type": "task_complete", "last_agent_message": "Done."}}
RAN = {"type": "response_item", "payload": {"type": "function_call", "name": "shell", "arguments": '{"command": ["ls"]}'}}


class Base(AllThree):
    def mine(self, ago=5 * HOUR, *more, sid=CSID):
        """An old Claude Code conversation: a turn that ended `ago` seconds ago."""
        return self.claude(at(ago, *claude_lines(*tool("Edit"), said())) + list(more), age=ago, sid=sid)

    def theirs(self, *records, ago=3 * HOUR, cwd=None, sid=SID, ask="make the parser faster", age=None):
        head = {"timestamp": iso(ago), "type": "session_meta", "payload": {
            "id": sid, "cwd": cwd or self.cwd, "originator": "codex_cli_rs", "source": "cli"}}
        body = [{"type": "event_msg", "payload": {"type": "task_started", "turn_id": "t-1"}},
                {"type": "event_msg", "payload": {"type": "user_message", "message": ask}}, *records]
        name = f"rollout-{sid}.jsonl"
        for before in self.home_codex.rglob(name):      # the same session made older: right after midnight it goes to the folder of
            before.unlink()                             # the day before, and the first file would stay beside it
        return self.codex([head, *at(ago, *body)], age=ago if age is None else age, name=name)

    def turn(self, f, as_="claude", sid=CSID, prompt="go on with the parser", cwd=None, env=None):
        hook = {"session_id": sid, "transcript_path": str(f), "cwd": cwd or self.cwd, "prompt": prompt,
                "hook_event_name": "UserPromptSubmit"}
        r = self.ccx("turn", "--as", as_, stdin=json.dumps(hook), env=env)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return r.stdout


class TestTurn(Base):
    def test_who_went_on_and_what_it_changed_is_said_once(self):
        f = self.mine()
        self.theirs(patch("src/parser.py", "tests/test_parser.py"), DONE)
        text = self.turn(f)
        self.assertIn(BACK, text)
        self.assertIn("- codex, last 3 h ago, where the person asked \"make the parser faster\": "
                      "changed tests/test_parser.py, src/parser.py. ", text)
        self.assertIn(f"`ccx handoff --from-transcript codex --session {SID} --to claude --print`", text)
        self.assertIn(FIRST, text)
        self.assertNotIn("may not have stopped", text)                      # it finished
        self.assertNotIn(BACK, self.turn(f))

    def test_the_command_it_names_reads_that_session(self):
        f = self.mine()
        self.theirs(patch("src/parser.py"), DONE)
        cmd = self.turn(f).split("Details (read-only): `ccx ")[1].split("`")[0]
        r = self.ccx(*cmd.split())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("make the parser faster", r.stdout)

    def test_in_a_project_it_is_not_said_twice(self):
        self.assertEqual(self.ccx("project", "init").returncode, 0)
        f = self.mine()
        self.theirs(patch("src/parser.py"), DONE, ago=20 * 60)
        text = self.turn(f)
        self.assertIn(BACK, text)
        self.assertNotIn("what the other tools did since you last looked", text)
        self.assertEqual(self.turn(f), "")                                  # nor by the other step at the next turn

    def test_a_codex_conversation_is_told_of_claude_code(self):
        f = self.theirs(patch("a.py"), DONE, ago=5 * HOUR)
        self.mine(2 * HOUR)
        text = self.turn(f, "codex", SID)
        self.assertIn("- claude, last 2 h ago", text)
        self.assertIn("changed parser.py. ", text)
        self.assertTrue(text.startswith("From ccx"), text)                  # a first line in brackets is no text to Codex

    def test_one_still_at_work_cut_off_or_stopped(self):
        f = self.mine()
        self.theirs(patch("a.py"), ago=30)
        text = self.turn(f)
        self.assertIn("It may still be at work.", text)
        self.assertIn("ask the person before you change the same files", text)
        for n, (more, words) in enumerate((((), "no finish mark"), (({"type": "event_msg", "payload": {
                "type": "task_complete", "error": {"codex_error_info": "usage_limit_exceeded"}}},), "It stopped midway"))):
            g = self.mine(sid=f"other-window-{n}")
            self.theirs(patch("a.py"), *more, ago=HOUR)
            self.assertIn(words, self.turn(g, sid=g.stem))

    def test_nothing_is_said(self):
        def turn():
            self.wrote(2 * HOUR)
            return self.turn(f)
        f = self.mine(2 * HOUR)
        self.assertEqual(self.turn(f), "")                                  # no other tool at all
        self.theirs(patch("a.py"), DONE, ago=3 * HOUR, age=60)              # only before (its file was touched since)
        self.assertEqual(turn(), "")
        self.theirs({"type": "event_msg", "payload": {"type": "agent_message", "message": "It is fine."}}, DONE, ago=HOUR)
        self.assertEqual(turn(), "")                                        # it only answered
        self.theirs(patch(str(Path(self.tmp.name).resolve() / "elsewhere" / "a.py")), DONE, ago=HOUR)
        self.assertEqual(turn(), "")                                        # it worked somewhere else
        self.theirs(patch("a.py"), DONE, ago=HOUR)
        new = self.claude(at(1, *claude_lines()), age=0, sid="a-new-conversation")
        self.assertEqual(self.turn(new, sid=new.stem), "")                  # nothing was said in this one yet
        self.wrote(2 * HOUR)
        self.assertEqual(self.turn(f, prompt="<task-notification>\n<task-id>1</task-id>"), "")     # no person wrote
        self.assertEqual(self.turn(f, env={"CCX_ROLE": "subagent"}), "")
        self.ccx("config", "set", "hooks.takeover", "false")
        self.assertEqual(turn(), "")
        self.ccx("config", "set", "hooks.takeover", "true")
        self.assertIn(BACK, self.turn(f))                                   # and none of these used it up

    def test_commands_alone_are_said_as_such(self):
        f = self.mine()
        self.theirs(RAN, DONE)
        text = self.turn(f)
        self.assertIn("ran commands; no file change seen in its log.", text)
        self.assertIn("Mention it only if it bears on what the person asks.", text)
        self.assertNotIn(FIRST, text)

    def test_reopening_the_conversation_is_no_turn_of_it(self):
        """The program writes into the file when a cut-off conversation is opened again, and what the person types may be
        in it before the hook runs."""
        f = self.mine(5 * HOUR, *at(5, {"type": "assistant", "message": {
            "role": "assistant", "model": "<synthetic>", "content": [{"type": "text", "text": "No response requested."}]}},
            *claude_lines(ask="go on", uuid="u-9")))
        self.theirs(patch("a.py"), DONE)
        self.assertIn(BACK, self.turn(f))

    def test_again_only_after_the_person_was_away(self):
        f = self.mine(3 * HOUR)
        g = self.theirs(patch("a.py"), DONE, ago=2 * HOUR)
        self.assertIn(BACK, self.turn(f))
        self._append(f, at(20 * 60, said()), age=20 * 60)
        self._append(g, at(10 * 60, patch("b.py"), DONE), age=10 * 60)
        self.assertEqual(self.turn(f), "")                                  # both at work side by side: said already
        self.wrote(HOUR)                                                    # that was an hour ago
        self._append(g, at(60, patch("c.py"), DONE), age=60)
        text = self.turn(f)
        self.assertIn(BACK, text)
        self.assertIn("changed c.py, b.py. ", text)                         # with what was not said then
        self.wrote(HOUR)
        self.assertEqual(self.turn(f), "")                                  # nothing new since

    def test_what_was_not_said_then_is_said_though_it_did_nothing_more(self):
        f = self.mine(3 * HOUR)
        g = self.theirs(patch("a.py"), DONE, ago=2 * HOUR)
        self.assertIn(BACK, self.turn(f))
        self._append(g, at(HOUR, patch("b.py"), DONE), age=0)
        self.assertEqual(self.turn(f), "")
        self.wrote(45 * 60)
        os.utime(g, (time.time() - HOUR,) * 2)                              # its file is older than that message
        text = self.turn(f)
        self.assertIn("changed b.py. ", text)
        self.assertIn("in the last 60 min (with what this conversation was not told at the time)", text)
        self.assertNotIn(BACK, text)

    def test_a_turn_no_person_began_hides_nothing(self):
        """A task in the background ends and wakes the tool: it writes, and nobody was there to be told."""
        f = self.mine()
        self.assertEqual(self.turn(f), "")
        self.wrote(4 * HOUR)
        self.theirs(patch("a.py"), DONE)                                    # 3 hours ago
        self.assertEqual(self.turn(f, prompt="<task-notification>\n<task-id>1</task-id>"), "")
        self._append(f, at(HOUR, said("The task is done.")), age=HOUR)
        self.assertIn("changed a.py. ", self.turn(f))

    def test_a_new_conversation_knows_from_its_first_message(self):
        f = self.claude(at(1, *claude_lines()), age=0)
        self.assertEqual(self.turn(f), "")
        self.wrote(HOUR)
        self.theirs(patch("a.py"), DONE, ago=20 * 60)                       # while this one was at work for long
        self._append(f, at(60, said("Done.")), age=60)
        self.assertIn("changed a.py. ", self.turn(f))

    def test_without_the_name_of_the_conversations_file(self):
        """Codex's `transcript_path` may be null: the first message is only noted, the next one is looked at."""
        self.mine(2 * HOUR)
        hook = {"session_id": SID, "transcript_path": None, "cwd": self.cwd, "prompt": "go on"}
        self.assertEqual(self.ccx("turn", "--as", "codex", stdin=json.dumps(hook)).stdout, "")
        self.wrote(3 * HOUR, f"codex:{SID}")
        self.assertIn("- claude, last 2 h ago", self.ccx("turn", "--as", "codex", stdin=json.dumps(hook)).stdout)

    def test_names_are_given_as_they_are_and_secrets_are_masked(self):
        f, long = self.mine(), "/".join(["a-long-folder-name"] * 7) + "/x.py"
        key = "sk-ant-" + "api03-" + "A1b2C3d4" * 6
        self.theirs(patch("app/[id]/page.tsx", long, f"{key}.txt"), DONE, ask=f"use {key} for it")
        text = self.turn(f)
        self.assertIn("app/[id]/page.tsx", text)
        self.assertIn(long, text)
        self.assertNotIn(key, text)

    def test_many_later_sessions_elsewhere_do_not_hide_it(self):
        f = self.mine()
        self.theirs(patch("a.py"), DONE)
        for i in range(45):
            self.theirs(DONE, ago=HOUR, cwd=str(self.work.resolve().parent / "other"), sid=f"019a0000-1111-7222-8333-{i:012}")
        self.assertIn("changed a.py. ", self.turn(f))

    def test_two_sessions_of_it_and_many_files_are_one_line(self):
        f = self.mine()
        self.theirs(patch(*(f"f{i}.py" for i in range(9))), DONE)
        self.theirs(patch("g.py"), DONE, ago=2 * HOUR, sid="019a0000-1111-7222-8333-999999999999", ask="and the docs")
        text = self.turn(f)
        self.assertEqual(text.count("- codex, "), 1)
        self.assertIn("\"and the docs\": changed g.py, f8.py, f7.py, f6.py, f5.py, f4.py +4. ", text)

    def test_a_session_opened_further_up_counts_by_what_it_changed_here(self):
        f, up = self.mine(), str(self.work.resolve().parent)
        self.theirs(RAN, DONE, cwd=up)
        self.assertEqual(self.turn(f), "")
        self.wrote(4 * HOUR)
        self.theirs(patch(f"{self.work.name}/a.py", "other/b.py"), DONE, cwd=up)
        self.assertIn("changed a.py. ", self.turn(f))

    def test_sessions_that_only_talked_or_worked_further_up_take_no_place(self):
        f, up = self.mine(), str(self.work.resolve().parent)
        self.theirs(patch("a.py"), DONE)
        for i in range(8):
            self.theirs(DONE, ago=HOUR, sid=f"019a0000-1111-7222-8333-{i:012}")
            self.theirs(patch("elsewhere/b.py"), RAN, DONE, ago=HOUR, cwd=up, sid=f"019a0000-1111-7222-8444-{i:012}")
        self.assertIn("changed a.py. ", self.turn(f))

    def test_more_sessions_than_are_told_of_says_so(self):
        f = self.mine()
        for i in range(8):
            self.theirs(patch("a.py"), DONE, ago=HOUR + i, sid=f"019a0000-1111-7222-8333-{i:012}")
        self.assertIn("changed a.py (not all of it was read: maybe more). ", self.turn(f))

    def test_one_of_two_sessions_still_at_work(self):
        f = self.mine()
        self.theirs(patch("a.py"), ago=60, sid="019a0000-1111-7222-8333-999999999999")
        self.theirs(patch("b.py"), DONE, ago=20)
        text = self.turn(f)
        self.assertIn("It may still be at work.", text)
        self.assertIn("ask the person before you change the same files", text)
        self.assertIn("--session 019a0000-1111-7222-8333-999999999999 ", text)          # what it names is that one

    def test_a_long_log_says_that_it_was_not_read_whole(self):
        f = self.mine()
        with mock.patch.object(went_on, "READ", (4096,)):
            g = self.theirs(patch("first.py"), *[RAN] * 60, patch("last.py"), DONE)
            self.assertGreater(g.stat().st_size, 4096)
            told = self.here(f)
        self.assertIn("changed last.py (not all of it was read: maybe more). ", told.text)

    def test_the_hooks_own_limit_leaves_it_owed(self):
        f = self.mine()
        self.theirs(patch("a.py"), DONE)
        with mock.patch.object(went_on, "_of_tool", side_effect=hookbudget.Exhausted), self.assertRaises(hookbudget.Exhausted):
            self.here(f)
        self._append(f, at(5, said("Here is my answer.")), age=5)
        self.assertIn("changed a.py", self.here(f).text)

    def test_what_was_found_before_time_ran_out_is_said(self):
        f, real = self.mine(), went_on._of_tool
        self.theirs(patch("a.py"), DONE)

        def slow(w, *a):
            real(w, *a)
            if w.tool == "antigravity":
                raise went_on.tk.Late
        with mock.patch.object(went_on, "_of_tool", slow):
            told = self.here(f)
            self.assertIn("changed a.py", told.text)
            told.mark()
            again = self.here(f)
            self.assertNotIn("a.py", again.text)
            self.assertIn("not possible to finish checking", again.text)
            again.mark()
        self.assertEqual(self.here(f).text, "")

    def test_a_check_out_of_time_keeps_what_was_not_said_before(self):
        """Told of a session, too soon to tell again, and then a check that does not get to it."""
        f = self.mine(3 * HOUR)
        g = self.theirs(patch("a.py"), DONE, ago=2 * HOUR)
        self.here(f).mark()
        self._append(g, at(HOUR, patch("b.py"), DONE), age=0)
        self.here(f).mark()
        self.wrote(45 * 60)
        os.utime(g, (time.time() - HOUR,) * 2)
        with mock.patch.object(went_on, "_of_tool", side_effect=went_on.tk.Late):
            self.here(f).mark()
        text = self.here(f).text
        self.assertIn("changed b.py. ", text)
        self.assertNotIn(BACK, text)                                        # not since the last message, a moment ago

    def test_a_session_that_cannot_be_opened_is_looked_at_again_and_then_said(self):
        f, real = self.mine(), went_on._since
        self.theirs(patch("a.py"), DONE)
        held = mock.patch.object(went_on, "_since", side_effect=PermissionError("held"))
        with held:
            told = self.here(f)
            self.assertEqual(told.text, "")
            told.mark()
        self.assertIs(went_on._since, real)
        self.assertIn("a.py", self.here(f).text)
        with held:
            told = self.here(f)
            self.assertIn("not possible to finish checking", told.text)
            told.mark()
            self.assertEqual(self.here(f).text, "")                         # said, and left at that

    def test_out_of_time_before_it_is_known_since_when(self):
        """What the person typed now is read first, then time is out: not an old conversation with nothing new."""
        f = self.mine(5 * HOUR, *at(1, *claude_lines(ask="go on", uuid="u-9")))
        self.theirs(patch("a.py"), DONE)
        calls = []

        def check(deadline):
            calls.append(1)
            if len(calls) == 2:
                raise went_on.tk.Late
        with mock.patch.object(went_on.tk, "check", check):
            told = self.here(f)
        self.assertIn("not possible to finish checking", told.text)

    def test_not_known_since_when_is_said(self):
        """An old conversation whose end is one line longer than what is read is no new one."""
        f = self.mine(HOUR, *at(HOUR, said("x" * 9000)))
        self.theirs(patch("a.py"), DONE)
        with mock.patch.object(went_on, "READ", (4096,)), mock.patch.object(went_on.tk, "GLANCE", 1024):
            told = self.here(f)
        self.assertIn("not possible to finish checking", told.text)

    def test_a_look_ahead_keeps_nothing(self):
        f = self.mine()
        self.theirs(patch("a.py"), DONE)
        told = self.here(f, peek=True)
        told.mark()
        self.assertIn("a.py", told.text)
        self.assertFalse(went_on._state(Paths(self.hub)).exists())

    def wrote(self, ago, who=f"claude:{CSID}"):
        """The person's last message that was checked in this conversation, moved to `ago` seconds ago."""
        s = went_on._state(Paths(self.hub))
        d = json.loads(s.read_text(encoding="utf-8"))
        d[who]["checked"] = time.time() - ago
        s.write_text(json.dumps(d), encoding="utf-8")

    def here(self, f, **kw):
        """`went_on.look` in this process."""
        with mock.patch.object(went_on, "STEP_S", 30), mock.patch.dict(os.environ, {
                k: v for k, v in self.env.items() if k.startswith(("CCX", "CODEX", "CLAUDE", "HOME", "USERPROFILE"))}):
            return went_on.look("claude", {"session_id": CSID, "transcript_path": str(f), "cwd": self.cwd}, Paths(self.hub), **kw)

    def test_a_check_out_of_time_is_made_up_for_and_then_said(self):
        f = self.mine()
        self.theirs(patch("a.py"), DONE)
        late = mock.patch.object(went_on, "_of_tool", side_effect=went_on.tk.Late)
        with late:
            told = self.here(f)
        self.assertEqual(told.text, "")
        told.mark()
        self._append(f, at(5, said("Here is my answer.")), age=5)            # that turn went by
        with late:
            told = self.here(f)
        self.assertIn("not possible to finish checking whether another tool (codex, antigravity)", told.text)
        self.assertIn("changed a.py", self.here(f).text)                    # nothing is marked: still owed

    def test_told_only_once_it_is_saved(self):
        f = self.mine()
        self.theirs(patch("a.py"), DONE)
        self.assertIn("a.py", self.here(f).text)
        told = self.here(f)
        self.assertIn("a.py", told.text)
        told.mark()
        self.assertEqual(self.here(f).text, "")

    def test_a_damaged_file_or_state_hides_nothing_else(self):
        f = self.mine()
        self.theirs(patch("a.py"), DONE)
        bad = self.theirs(patch("b.py"), DONE, ago=HOUR, sid="019a0000-1111-7222-8333-aaaaaaaaaaaa")
        with open(bad, "ab") as fh:
            fh.write(b'{"payload": [}\n\xff\xfe{"timestamp": 7, "payload": {"type": 3}}\n')
        p = Paths(self.hub)
        p.state.mkdir(parents=True, exist_ok=True)
        for state in ("not json", "[]", json.dumps({f"claude:{CSID}": 4}), json.dumps({f"claude:{CSID}": {"told": 4, "checked": "x", "late": [], "left": {}}})):
            (p.state / "went-on.json").write_text(state, encoding="utf-8")
            self.assertIn("a.py", self.here(f).text, state)

    def test_the_hooks_own_limit_passes_through(self):
        f = self.mine()
        with mock.patch.object(went_on, "_look", side_effect=hookbudget.Exhausted), self.assertRaises(hookbudget.Exhausted):
            self.here(f)


class TestHandoffs(Base):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.ccx("project", "init").returncode, 0)

    def test_one_it_left_for_an_open_window(self):
        f = self.mine()
        self.theirs(patch("a.py"), DONE)
        self.assertEqual(self.ccx("handoff", "--by", "codex", "--to", "claude", "parser done, docs next").returncode, 0)
        text = self.turn(f)
        self.assertIn("changed a.py. It left you a handoff: .ccx/handoffs/", text)
        self.assertNotIn(BACK, self.turn(f))
        self.assertIn("parser done, docs next", self.delta("claude"))       # still unread for a new conversation

    def test_mine_that_it_took_over_or_could_not(self):
        f = self.mine()
        for state, extra, words in (("accepted", ("--step", "running the tests"), "It took over your handoff"),
                                    ("blocked", ("--reason", "no access"), "It could not take over your handoff")):
            hid = f"job-{state}"
            self.assertEqual(self.ccx("handoff", "--by", "claude", "--to", "codex", "--handoff-id", hid, "do it").returncode, 0)
            self.assertEqual(self.turn(f), "")                              # delivered is not taken over
            r = self.ccx("handoff", "--ack", hid, "--by", "codex", "--state", state, *extra)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            text = self.turn(f)
            self.assertIn(words, text)
            self.assertIn(f"({extra[1]})", text)
            self.assertEqual(self.turn(f), "")


    def ack(self, hid, *args, to="codex", by="codex", sender="claude"):
        self.assertEqual(self.ccx("handoff", "--by", sender, "--to", to, "--handoff-id", hid, f"do {hid}").returncode, 0)
        r = self.ccx("handoff", "--ack", hid, "--by", by, *args)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_its_own_receipt_is_no_answer_to_it(self):
        """Codex takes over Claude Code's handoff and writes a receipt: that is news for Claude Code alone."""
        f = self.theirs(patch("a.py"), DONE, ago=HOUR)
        self.ack("job", "--state", "accepted", "--step", "tests", "--write-receipt")
        self.assertNotIn("took over your handoff", self.turn(f, "codex", SID))
        self.assertIn("It took over your handoff", self.turn(self.mine()))

    def test_each_answer_is_said_with_who_and_why(self):
        f = self.mine()
        self.ack("one", "--state", "accepted", "--step", "running the tests")
        self.ack("two", "--state", "blocked", "--step", "reading", "--reason", "no access")
        self.ack("three", "--state", "accepted", "--step", "on it", to="any")
        self.assertEqual(self.ccx("handoff", "--by", "codex", "--to", "claude", "docs next").returncode, 0)
        text = self.turn(f)
        for words in ("(running the tests)", "(no access)", "(on it)", "It left you a handoff"):
            self.assertIn(words, text)
        self.assertNotIn("- any,", text)
        self.assertEqual(text.count("- codex,"), 1)
        self.assertEqual(self.turn(f), "")

    def test_blocked_again_after_it_was_taken_over(self):
        f = self.mine()
        self.ack("job", "--state", "blocked", "--reason", "no access")
        self.assertIn("(no access)", self.turn(f))
        for state, more, words in (("accepted", ("--step", "tests"), "(tests)"), ("blocked", ("--reason", "disk full"), "(disk full)")):
            time.sleep(1.1)                                                 # their times are whole seconds
            r = self.ccx("handoff", "--ack", "job", "--by", "codex", "--state", state, *more)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn(words, self.turn(f))

    def test_its_answer_does_not_hide_what_it_changed_since(self):
        """Told of a session already, and it is too soon to tell of it again: the per-turn line of a project says it."""
        f = self.mine()
        g = self.theirs(patch("a.py"), DONE, ago=20 * 60)
        self.assertEqual(self.ccx("handoff", "--by", "claude", "--to", "codex", "--handoff-id", "job", "do it").returncode, 0)
        self.assertIn("changed a.py", self.turn(f))
        self._append(g, at(60, patch("b.py"), DONE), age=60)
        self.assertEqual(self.ccx("handoff", "--ack", "job", "--by", "codex", "--state", "accepted", "--step", "docs").returncode, 0)
        text = self.turn(f)
        self.assertIn("It took over your handoff", text)
        self.assertIn("changed b.py", text)


class TestAntigravity(Base):
    """Its start hook, for a conversation it has seen before (made up: whether it fires then is not known)."""

    def old(self, ago=5 * HOUR):
        f = self.conversation(*({**x, "created_at": iso(ago)} for x in (agy.user(agy.ASK), agy.step(agy.EDIT), agy.step(text="Done."))),
                              age=ago)
        self.assertEqual(self.start(agy.CID, transcriptPath=str(f)), "")
        return str(f)

    def test_its_old_conversation_is_told_what_codex_did(self):
        f = self.old()
        self.theirs(patch("a.py"), DONE)
        text = self.told(self.start(agy.CID, transcriptPath=f))
        self.assertIn("- codex, last 3 h ago", text)
        self.assertIn("--to antigravity --print", text)
        self.assertEqual(self.start(agy.CID, transcriptPath=f), "")

    def test_and_shown_a_handoff_written_since(self):
        f = self.old()
        self.assertEqual(self.ccx("project", "init").returncode, 0)
        self.assertEqual(self.ccx("handoff", "--by", "codex", "--to", "antigravity", "parser done, docs next").returncode, 0)
        text = self.told(self.start(agy.CID, transcriptPath=f))
        self.assertIn("parser done, docs next", text)
        self.assertNotIn("It left you a handoff", text)                     # it is there whole
        self.assertNotIn("took over", text)
        self.assertEqual(self.start(agy.CID, transcriptPath=f), "")

    def test_an_answer_is_not_hidden_by_a_handoff(self):
        f = self.old()
        self.assertEqual(self.ccx("project", "init").returncode, 0)
        self.assertEqual(self.ccx("handoff", "--by", "antigravity", "--to", "codex", "--handoff-id", "job", "do it").returncode, 0)
        self.assertEqual(self.ccx("handoff", "--ack", "job", "--by", "codex", "--state", "blocked", "--reason", "no access").returncode, 0)
        self.assertEqual(self.ccx("handoff", "--by", "codex", "--to", "antigravity", "docs next").returncode, 0)
        text = self.told(self.start(agy.CID, transcriptPath=f))
        self.assertIn("docs next", text)
        self.assertIn("It could not take over your handoff", text)

    def test_claude_code_is_told_what_antigravity_did(self):
        f = self.mine()
        self.conversation(*({**x, "created_at": iso(HOUR)} for x in (agy.user("add a delimiter"), agy.step(
            ("edit_file", {"Path": str(self.work.resolve() / "loader.py")})), agy.step(text="Done."))), age=HOUR)
        text = self.turn(f)
        self.assertIn("- antigravity, last 60 min ago, where the person asked \"add a delimiter\": changed loader.py. ", text)
