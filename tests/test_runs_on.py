"""A turn that ended with words while something it had started runs on: when that ends the tool wakes the model, which goes
on. The records have the shape the real programs wrote with a made-up model (Claude Code 2.1.357, Antigravity CLI 1.6.3,
codex-cli 0.180.0, 2026-12-23)."""
import json
import unittest

import test_takeover
import test_takeover_antigravity
from test_takeover import CSID, DONE_CLAUDE, HOUR, QUOTA_CLAUDE, SID, TOOL, claude_lines, codex_lines
from test_takeover_antigravity import ASK, CID, EDIT, RUN, result, step, user

from ccx import takeover as tk

CHILD = "81afe36c-2600-41ac-941e-b312b14fd6ed"
SAYS = "I wait for the tests, then I write b.py."


def words(text=SAYS):
    return {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}


def call(name, answer, **args):
    return [{"type": "assistant", "message": {"role": "assistant", "content": [
                {"type": "tool_use", "id": "t1", "name": name, "input": args}]}},
            {"type": "user", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]}, "toolUseResult": answer}]


def note(key, status="completed", **more):
    head = f"<tool-use-id>toolu_1</tool-use-id>\n<output-file>/t/{key}.output</output-file>\n<status>{status}</status>\n" if status else ""
    text = f"<task-notification>\n<task-id>{key}</task-id>\n{head}<summary>x <status>y</status></summary>\n</task-notification>"
    return {"type": "user", "message": {"role": "user", "content": text}, "turnOrigin": "task_notification", **more}


def went_off(prompt="go on", **more):
    return {"type": "user", "isMeta": True, "message": {"role": "user", "content": prompt}, "turnOrigin": "scheduled", **more}


BACK = call("Bash", {"stdout": "", "interrupted": False, "backgroundTaskId": "b1"}, command="make test", run_in_background=True)
SUB = call("Agent", {"isAsync": True, "status": "async_launched", "agentId": "a1", "prompt": "do it"}, prompt="do it")
WAKE = call("ScheduleWakeup", {"scheduledFor": 1798049820000, "clampedDelaySeconds": 60}, delaySeconds=60, prompt="go on")


def cron(again):
    return call("CronCreate", {"id": "c1", "humanSchedule": "* * * * *", "recurring": again}, cron="* * * * *", prompt="look")


def system(content, sender, high=True, i=9):
    return {"type": "SYSTEM_MESSAGE", "source": "SYSTEM", "status": "DONE", "step_index": i, "content":
            "The following is a <SYSTEM_MESSAGE> not actually sent by the user.\n\n<SYSTEM_MESSAGE>\n[Message] timestamp=2026-12-23T18:11:28Z "
            f"sender={sender} priority=MESSAGE_PRIORITY_{'HIGH' if high else 'LOW'} content={content}\n</SYSTEM_MESSAGE>"}


def came(text, i=2, status="DONE", over=True):
    at = "Created At: 2026-12-23T18:11:16Z\n" + ("Completed At: 2026-12-23T18:11:16Z\n" if over else "")
    return {**result(i=i, status=status), "content": at + text}


def background(i=2):
    return came(f"Tool is running as a background task with task id: {CID}/task-{i}\nTask Description: make test\n", i, "RUNNING", False)


def ended(i=2, how="finished with result:\nDuration: 12s", high=True):
    return system(f'Task id "{CID}/task-{i}" {how}', f"{CID}/task-{i}", high)


SENT = ("invoke_subagent", {"Prompt": "do it", "Role": "r", "TypeName": "self"})
MADE = came('Created the following subagent:\n{\n  "conversationId": "' + CHILD + '",\n  "workspaceUris": []\n}\nThe subagent will')
TIMER = ("schedule", {"DurationSeconds": 5, "Prompt": "go on"})
SLOW = (step(RUN), background(), step(text=SAYS, i=3))


def ran(text, i=1, name="exec_command", args=None):
    return [{"type": "response_item", "payload": {"type": "function_call", "name": name, "call_id": f"c{i}",
                                                  "arguments": json.dumps(args or {"cmd": "make test"})}},
            {"type": "response_item", "payload": {"type": "function_call_output", "call_id": f"c{i}", "output": text}}]


RUNS = "Chunk ID: 68ce54\nWall time: 1.0014 seconds\nProcess running with session ID 89678\nOriginal token count: 0\nOutput:\n"
OVER = "Chunk ID: 0e73e1\nWall time: 0.0000 seconds\nProcess exited with code 0\nOriginal token count: 0\nOutput:\n"
FINISHED = {"type": "event_msg", "payload": {"type": "task_complete", "last_agent_message": SAYS}}


class Base(test_takeover_antigravity.Base, test_takeover.Base):
    pass


class TestRunsOn(Base):
    def last(self, name, f):
        return dict(tk.readers("", own=True))[name].read(f, f.stat().st_size, float("inf"))

    def told(self, name, *cases):
        """Each: (the turn, why, what of it still runs on, the records)."""
        for turn, why, kinds, records in cases:
            f = self.claude(claude_lines(*records)) if name == "claude" else self.conversation(user(ASK), *records)
            st = self.last(name, f)
            self.assertEqual((st["turn"], st["why"], sorted(x["kind"] for x in st["going"].values())), (turn, why, kinds),
                             json.dumps(records)[:1500])
            (f if name == "claude" else f.parents[4] / "conversation_summaries.db").unlink()

    def test_claude(self):
        killed = call("TaskStop", {"message": "Successfully stopped task: b1 (make test)", "task_id": "b1"}, task_id="b1")
        seen = call("TaskOutput", {"retrieval_status": "success", "task": {"task_id": "b1", "status": "completed"}}, task_id="b1")
        midway = {"type": "attachment", "attachment": {"type": "queued_command", "prompt": note("b1")["message"]["content"]}}
        watch = call("Monitor", {"taskId": "m1", "timeoutMs": 60000, "persistent": False}, command="tail -f x")
        self.told("claude",
                  ("open", "left", ["command"], [*TOOL, *BACK, words()]),
                  ("open", "left", ["agent"], [*TOOL, *SUB, words()]),
                  ("open", "left", ["timer"], [*TOOL, *WAKE, words()]),
                  ("open", "left", ["command"], [*TOOL, *watch, words(), note("m1", ""), words("news")]),
                  ("open", "left", ["agent"], [*SUB, words(), note("a1"), *call("SendMessage", {"success": True, "resumedAgentId": "a1"}), words()]),
                  # told that it ended: the model goes on, and has ended the turn only when it says so
                  ("open", "", [], [*BACK, words(), note("b1")]),
                  ("open", "", [], [*TOOL, *WAKE, words(), went_off(wakeupSource="loop_wakeup")]),
                  ("open", "", [], [*TOOL, *WAKE, words(), went_off()]),
                  ("open", "left", ["timer"], [*TOOL, *cron(True), words(), went_off("look"), words()]),
                  ("done", "", [], [*TOOL, *cron(False), words(), went_off("look"), words()]),
                  ("done", "", [], [*TOOL, *cron(True), *call("CronDelete", {"id": "c1"}, id="c1"), words()]),
                  ("done", "", [], [*TOOL, *WAKE, *call("ScheduleWakeup", {}, stop=True), words()]),
                  ("done", "", [], [*BACK, words(), note("b1"), words("all done")]),
                  ("done", "", [], [*BACK, midway, words("all done")]),
                  ("done", "", [], [*BACK, *killed, words()]), ("done", "", [], [*BACK, *seen, words()]),
                  ("done", "", [], [*BACK, words(), note("b1", "stopped")]),          # opened again: it was lost
                  ("done", "", ["command"], [*BACK, words(), *claude_lines("x", ask="and now?")[:1], *TOOL, DONE_CLAUDE]),
                  ("stopped", "quota", ["command"], [*TOOL, *BACK, QUOTA_CLAUDE]))

    def test_words_in_what_was_read_are_not_it(self):
        text = note("b1")["message"]["content"]
        quoted = {"type": "user", "message": {"role": "user", "content": "why this?\n" + text}}
        task = call("TaskUpdate", {"success": True, "taskId": "1", "updatedFields": ["status"]}, taskId="1")
        self.told("claude", ("open", "left", ["command"], [quoted, *BACK, *call("Read", {"file": {"content": text}}), words()]),
                  ("done", "", [], [*TOOL, *task, words()]))
        self.told("antigravity", ("done", "", [], [step(EDIT), came("Output:\nTool is running as a background task with task id: x/task-2"),
                                                   step(text="done")]))

    def test_antigravity(self):
        idle = system(f"Subagent {CHILD} has gone idle. This was the subagent's most recent response: B", "system")
        lost = system("[Notice] All your subagents and background tasks have been stopped due to server restart.", "system", high=False)
        again = (step(("send_message", {"Recipient": CHILD, "Message": "more"}), i=5), came(f'Message sent to "{CHILD}".', 6))
        kill = (step(("manage_task", {"Action": "kill", "TaskId": f"{CID}/task-2"}), i=3), came(f'Task "{CID}/task-2" cancelled.', 4))
        alarm = background()
        self.told("antigravity",
                  ("open", "left", ["command"], SLOW),
                  ("open", "left", ["agent"], (step(EDIT, SENT), result(i=2), {**MADE, "step_index": 3}, step(text=SAYS))),
                  ("open", "left", ["timer"], (step(EDIT), result(), step(TIMER), alarm, step(text=SAYS))),
                  ("open", "left", ["timer"], (step(EDIT), result(), step(TIMER), came("Timer set.", 4), step(text=SAYS))),
                  ("open", "left", ["agent"], (step(SENT), MADE, step(text=SAYS), idle, *again, step(text=SAYS))),
                  ("open", "left", ["command"], (step(RUN, RUN), background(), background(3), step(text=SAYS), ended(3), step(text="b"))),
                  ("open", "", [], (*SLOW, ended())), ("open", "", [], (step(SENT), MADE, step(text=SAYS), idle)),
                  ("done", "", [], (*SLOW, ended(), step(text="all done"))),
                  ("done", "", [], (step(RUN), background(), step(EDIT), result(), ended(), step(text="all done"))),
                  ("done", "", [], (*SLOW, ended(how="was canceled", high=False))), ("done", "", [], (*SLOW, lost)),
                  ("done", "", [], (step(RUN), background(), *kill, step(text="killed it"))),
                  ("done", "", [], (step(SENT), MADE, step(text=SAYS), system("done, see a.py", CHILD), step(text="all done"))),
                  ("done", "", [], (step(EDIT), result(), step(TIMER), alarm, step(text=SAYS), system("go on", f"{CID}/task-2"), step(text="ok"))))

    def test_codex_is_not_woken_but_what_it_started_is_known(self):
        poll = ran(OVER, 2, "write_stdin", {"session_id": 89678, "chars": ""})
        item = {"type": "event_msg", "payload": {"type": "item_completed", "item": {
            "type": "CommandExecution", "process_id": "89678", "status": "completed", "exit_code": 0}}}
        printed = json.dumps({"chunk_id": "a", "wall_time_seconds": 1.0, "session_id": 89678, "output": ""})
        script = {"type": "response_item", "payload": {"type": "custom_tool_call_output", "call_id": "c9", "output": [
            {"type": "input_text", "text": "Script completed\nOutput:\n" + printed}]}}
        for n, records in ((1, ran(RUNS)), (1, [script]), (0, [*ran(RUNS), *poll]), (0, [*ran(RUNS), item]), (0, ran(OVER)),
                           (0, ran("I read: " + RUNS)), (0, ran('{"session_id": 1, "output": '))):
            f = self.codex(codex_lines(*records, FINISHED, cwd=str(self.work.resolve())))
            st = self.last("codex", f)
            self.assertEqual((st["turn"], len(st["going"])), ("done", n), records)

    def test_far_back_in_a_long_turn(self):
        """What it started, and the request, lie before the end that is looked at first."""
        for pad in (tk.GLANCE, tk.TAIL - 40_000):
            filler = [words("x" * 1000)] * (pad // 1000)
            f = self.claude(claude_lines(*BACK, *filler, words()))
            st = self.last("claude", f)
            self.assertEqual((st["turn"], st["why"], st["ask"]), ("open", "left", "fix the parser and add tests"), pad)

    def test_the_next_one_is_told(self):
        self.conversation(user(ASK), *SLOW)
        out = self.delta()
        self.assertIn("a command, sub-agent or timer it had started was still going", out)
        self.assertIn(f"--from-transcript antigravity --session {CID}", out)

    def test_it_is_not_told_of_one_left_from_an_earlier_turn(self):
        self.conversation(user(ASK), *SLOW, user("and now?", i=5),
                          step(EDIT, i=6), result(i=7), step(text="done", i=8))
        self.assertNotIn("antigravity's session", self.delta())


class TestCarriedOn(Base):
    def carry(self, tool, *more):
        r = self.ccx("run", "--from", "user", "--to", "codex" if tool != "codex" else "claude", "--tier", "T1", "--review", "off",
                     "--carry-on", tool, "--cwd", str(self.work), *more)
        return r.returncode, json.loads(r.stdout)

    def test_it_is_refused_until_the_person_says_it_is_stopped(self):
        here, w = str(self.work.resolve()), str(self.work / "a.py")
        self.conversation(user(ASK), step(("edit_file", {"Path": w}), i=0), result(i=0), *SLOW)
        self.claude(claude_lines(*TOOL, *BACK, *SUB, *SUB[:1], *call("Agent", {"status": "async_launched", "agentId": "a2"}), QUOTA_CLAUDE))
        self.codex(codex_lines(*ran(RUNS), FINISHED, cwd=here), age=HOUR)
        for name, what in ((f"antigravity:{CID}", "1 command"), (f"claude:{CSID}", "1 command, 2 agents"), (f"codex:{SID}", "1 command")):
            code, out = self.carry(name)
            self.assertEqual(code, 3, out)
            for x in (f"not seen to end ({what})", "nothing was started", "--old-stopped"):
                self.assertIn(x, out["error"])
        code, out = self.carry(f"antigravity:{CID}", "--old-stopped")
        self.assertEqual((code, out["ok"]), (0, True), out)

    def test_one_left_from_an_earlier_turn_is_asked_about_too(self):
        self.claude(claude_lines(*BACK, words(), *claude_lines(ask="and now?", uuid="u-2"), *TOOL, QUOTA_CLAUDE))
        code, out = self.carry(f"claude:{CSID}")
        self.assertEqual(code, 3, out)
        self.assertIn("(1 command)", out["error"])


if __name__ == "__main__":
    unittest.main()
