"""A turn that ended with words while something it had started runs on: when that ends the tool wakes the model, which goes
on. The records have the shape the real programs wrote with a made-up model (Claude Code 2.1.357, Antigravity CLI 1.6.3,
codex-cli 0.180.0, 2026-12-23)."""
import itertools
import json
import unittest

import test_takeover
import test_takeover_antigravity
from test_takeover import CSID, DONE_CLAUDE, HOUR, QUOTA_CLAUDE, SID, TOOL, claude_lines, codex_lines
from test_takeover_antigravity import ASK, CID, EDIT, RUN, result, step, user

from ccx import takeover as tk, whereabouts

CHILD = "81afe36c-2600-41ac-941e-b312b14fd6ed"
COUNT = itertools.count()
SAYS = "I wait for the tests, then I write b.py."


def words(text=SAYS):
    return {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}


def call(name, answer, **args):
    n = f"t{next(COUNT)}"
    return [{"type": "assistant", "message": {"role": "assistant", "content": [
                {"type": "tool_use", "id": n, "name": name, "input": args}]}},
            {"type": "user", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": n, "content": "ok"}]}, "toolUseResult": answer}]


def note(key, status="completed", **more):
    head = f"<tool-use-id>toolu_1</tool-use-id>\n<output-file>/t/{key}.output</output-file>\n<status>{status}</status>\n" if status else ""
    text = f"<task-notification>\n<task-id>{key}</task-id>\n{head}<summary>x <status>y</status></summary>\n</task-notification>"
    return {"type": "user", "message": {"role": "user", "content": text}, "turnOrigin": "task_notification", **more}


def expired(key, words="expired after 2m with 3 events delivered. Re-arm it if you still need the watch."):
    text = f'<task-notification>\n<task-id>{key}</task-id>\n<summary>Monitor event: "x"</summary>\n<event>[Monitor {words}]</event>\n</task-notification>'
    return {**note(key), "message": {"role": "user", "content": text}}


def queue(record, operation="enqueue"):
    return {"type": "queue-operation", "operation": operation, "content": record["message"]["content"]}


def many(*keys):
    ids = "\n".join(f"<task-id>{k}</task-id>" for k in keys)
    return {**note(""), "message": {"role": "user", "content": f"<task-notification>\n{ids}\n<status>stopped</status>\n<summary>{len(keys)} background "
                                    "shell command tasks didn't finish before the previous session ended.</summary>\n</task-notification>"}}


def went_off(prompt="go on", **more):
    return {"type": "user", "isMeta": True, "message": {"role": "user", "content": prompt}, "turnOrigin": "scheduled", **more}


BACK = call("Bash", {"stdout": "", "interrupted": False, "backgroundTaskId": "b1"}, command="make test", run_in_background=True)
SUB = call("Agent", {"isAsync": True, "status": "async_launched", "agentId": "a1", "prompt": "do it"}, prompt="do it")
STOPPED = {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "[Request interrupted by user]"}]}}
WAKE = call("ScheduleWakeup", {"scheduledFor": 1798049820000, "clampedDelaySeconds": 60}, delaySeconds=60, prompt="go on")


STOP = {"scheduledFor": 0, "clampedDelaySeconds": 0, "stopped": True, "cancelledWakeups": 1}


def cron(again, key="c1"):
    return call("CronCreate", {"id": key, "humanSchedule": "* * * * *", "recurring": again}, cron="* * * * *", prompt="look")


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
        queued = {"type": "attachment", "attachment": {"type": "queued_command", "prompt": "go on", "commandMode": "prompt"}}
        mate = call("Agent", {"status": "teammate_spawned", "teammate_id": "m@t", "agent_id": "m@t"}, prompt="do it")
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
                  ("open", "", ["timer"], [*TOOL, *cron(True), words(), went_off("look")]),
                  ("open", "left", ["timer"], [*TOOL, *cron(True), *call("CronDelete", "Error: No scheduled job", id="c1"), words()]),
                  ("open", "left", ["timer"], [*TOOL, *cron(False), *cron(False, "c2"), words(), went_off("look"), words()]),   # one of two
                  ("done", "", [], [*TOOL, *WAKE, *call("ScheduleWakeup", STOP, stop=True), words()]),
                  ("open", "left", ["timer"], [*TOOL, *WAKE, *call("ScheduleWakeup", "Error: x", stop=True), words()]),
                  ("open", "left", ["timer"], [*TOOL, *cron(True), *WAKE, words(), went_off(wakeupSource="loop_wakeup"), words()]),
                  ("open", "left", ["timer"], [*TOOL, *WAKE, queued, words()]),
                  ("open", "left", ["agent"], [*TOOL, *mate, words()]),
                  # it had stopped, on its limit or by the person, and is woken all the same
                  ("open", "", [], [*TOOL, *BACK, QUOTA_CLAUDE, note("b1")]),
                  ("open", "", [], [*TOOL, *BACK, STOPPED, note("b1")]),
                  ("open", "", [], [*TOOL, *WAKE, STOPPED, went_off(wakeupSource="loop_wakeup")]),
                  ("done", "", [], [*BACK, words(), note("b1"), words("all done")]),
                  ("done", "", [], [*BACK, midway, words("all done")]),
                  ("done", "", [], [*BACK, *killed, words()]), ("done", "", [], [*BACK, *seen, words()]),
                  ("done", "", [], [*BACK, words(), note("b1", "stopped")]),          # opened again: it was lost
                  ("done", "", ["command"], [*BACK, words(), *claude_lines("x", ask="and now?")[:1], *TOOL, DONE_CLAUDE]),
                  ("stopped", "quota", ["command"], [*TOOL, *BACK, QUOTA_CLAUDE]), ("interrupted", "", ["command"], [*TOOL, *BACK, STOPPED]),
                  ("open", "left", ["command"], [*TOOL, *BACK, words(), note("b1", "paused"), words()]),
                  # a monitor at its time limit; its command's own words are not that
                  ("done", "", [], [*TOOL, *watch, words(), expired("m1"), words("it is over")]), ("open", "", [], [*TOOL, *watch, words(), expired("m1")]),
                  ("open", "left", ["command"], [*TOOL, *watch, words(), expired("m1", "is up"), words("news")]),
                  ("open", "left", ["command"], [*TOOL, *watch, words(), expired("m1", "expired after 2m]\nmore of its log"), words("news")]),
                  ("done", "", [], [*TOOL, *watch, words(), expired("m1", "timed out. Re-arm if needed."), words("ok")]),
                  ("done", "", [], [*TOOL, *watch, words(), expired("m1", "stopped - too much output."), words("ok")]),
                  ("open", "left", ["command"], [*TOOL, *watch, words(), queue(expired("m1"))]),
                  ("open", "left", ["command"], [*TOOL, *watch, words(), expired("other"), words("news")]),
                  ("open", "left", ["command"], [*TOOL, *watch, *call("Monitor", {"taskId": "m2", "persistent": True}), words(), expired("m1"), words("x")]),
                  # only written as queued: stopped, which wakes nobody, or ended, which would have
                  ("done", "", [], [*TOOL, *BACK, words(), queue(note("b1", "killed"))]), ("open", "left", ["command"], [*TOOL, *BACK, queue(note("b1")), words()]),     # it is about to be told
                  ("open", "", [], [*TOOL, *BACK, queue(note("b1")), words(), queue(note("b1"), "dequeue"), note("b1")]),
                  ("done", "", [], [*TOOL, *BACK, queue(note("b1", "killed")), words()]),
                  ("open", "left", ["command"], [*TOOL, *BACK, words(), queue(note("b1", "killed"), "remove")]),
                  ("open", "left", ["command"], [*TOOL, *BACK, words(), queue(note("b2", "killed"))]),
                  ("open", "left", ["command"], [*TOOL, *watch, words(), queue(note("m1", "")), note("m1", ""), words()]),
                  ("open", "left", ["command"], [*TOOL, *BACK, words(), {"type": "queue-operation", "operation": "enqueue", "content": "why?"},
                                                 {"type": "queue-operation", "operation": "dequeue"}]),
                  # opened again: several lost ones in one record, and one that was not among them
                  ("done", "", [], [*BACK, *SUB, words(), many("b1", "a1", "__orphan_summary__:shell")]),
                  ("open", "left", ["agent"], [*TOOL, *BACK, *SUB, words(), many("b1", "b3"), words()]))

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
        said = system("a.py done, going on with b.py", CHILD)
        gone = came("Successfully killed 1 subagent(s) and their descendants.\nKilled roles: r", 5)
        worker = [came(f'{{"status":"{x}","name":"w","conversation_id":"{CHILD}"}}', 4) for x in ("added", "killed")]
        swarm = (step(EDIT), result(), step(("swarm", {"action": "add", "name": "w", "brief": "do it"})), worker[0], step(text=SAYS))
        until = [(step(EDIT), result(), step(("schedule", {"DurationSeconds": 25, "Prompt": "go on", "TimerCondition": x}), RUN),
                  came(f"Tool is running as a background task with task id: {CID}/task-4", 4, "RUNNING", False),
                  came(f"Tool is running as a background task with task id: {CID}/task-5", 5, "RUNNING", False), step(text=SAYS),
                  ended(5), step(text="ok")) for x in ("any", f"{CID}/task-5", "never", CHILD)]
        every = (step(EDIT), result(), step(("schedule", {"CronExpression": "* * * * *", "Prompt": "go on"})), alarm, step(text=SAYS))
        self.told("antigravity",
                  ("open", "left", ["command"], SLOW),
                  ("open", "left", ["agent"], (step(EDIT, SENT), result(i=2), {**MADE, "step_index": 3}, step(text=SAYS))),
                  ("open", "left", ["timer"], (step(EDIT), result(), step(TIMER), alarm, step(text=SAYS))),
                  ("done", "", [], (step(EDIT), result(), step(TIMER), came("Wait cancelled (agent already has undelivered messages).", 4), step(text=SAYS))),
                  ("open", "left", ["agent"], (step(SENT), MADE, step(text=SAYS), idle, *again, step(text=SAYS))),
                  ("open", "left", ["command"], (step(RUN, RUN), background(), background(3), step(text=SAYS), ended(3), step(text="b"))),
                  ("open", "", [], (*SLOW, ended())), ("open", "", [], (step(SENT), MADE, step(text=SAYS), idle)),
                  ("done", "", [], (*SLOW, ended(), step(text="all done"))),
                  ("done", "", [], (step(RUN), background(), step(EDIT), result(), ended(), step(text="all done"))),
                  ("done", "", [], (*SLOW, ended(how="was canceled", high=False))), ("done", "", [], (*SLOW, lost)),
                  ("done", "", [], (step(RUN), background(), *kill, step(text="killed it"))),
                  # a message of the sub-agent is not its end: it may go on, and did (a.py done, now b.py)
                  ("open", "left", ["agent"], (step(EDIT, SENT), result(i=2), {**MADE, "step_index": 3}, step(text=SAYS), said, step(text="ok, I wait"))),
                  ("done", "", [], (step(SENT), MADE, step(text=SAYS), said, step(text="ok, I wait"), idle, step(text="all done"))),
                  ("done", "", [], (step(SENT), MADE, step(("manage_subagents", {"Action": "kill_all"})), gone, step(text="killed it"))),
                  ("done", "", [], (step(SENT), MADE, step(("manage_subagents", {"Action": "kill", "ConversationIds": json.dumps([CHILD])})), gone, step(text="x"))),
                  ("open", "left", ["agent"], (step(EDIT, SENT), result(), MADE, step(("manage_subagents", {"Action": "kill", "ConversationIds": '["other"]'})), gone, step(text="x"))),
                  ("open", "left", ["agent"], (step(EDIT, SENT), result(), came("Created the following subagent:\nr", 3), step(text=SAYS))),
                  ("open", "left", ["agent"], swarm), ("open", "left", ["agent"], swarm[2:]),
                  ("open", "left", ["agent"], (*swarm, step(("manage_subagents", {"Action": "kill_all"})), gone, step(text="x"))), ("open", "left", ["agent"], (*swarm, system("done", CHILD), step(text="ok"))),
                  ("done", "", [], (*swarm, step(("swarm", {"action": "kill", "name": "w"})), worker[1], step(text="ok"))),
                  # its words are not the program's: a sub-agent's answer that begins like an end
                  ("open", "left", ["agent", "command"], (step(RUN, SENT), background(), {**MADE, "step_index": 3}, step(text=SAYS), *(
                      system(x, CHILD) for x in (f'Task id "{CID}/task-2" finished', f"Subagent {CHILD} has gone idle", "[Notice] All your subagents "
                                                 "and background tasks have been stopped")), step(text="ok"))),
                  ("done", "", [], until[0]), ("done", "", [], until[1]),
                  ("open", "left", ["command", "timer"], (*until[0][:6], system("x", "system", high=False))),
                  ("open", "left", ["timer"], until[2]), ("open", "left", ["timer"], until[3]),
                  ("open", "left", ["timer"], (*every, system("go on (iteration 1)", f"{CID}/task-2"), step(text="ok"))),
                  ("done", "", [], (*every, system("Cron schedule completed after reaching its maximum of 1 iterations.", f"{CID}/task-2"), step(text="ok"))),
                  ("done", "", [], (step(EDIT), result(), step(TIMER), alarm, step(text=SAYS), system("go on", f"{CID}/task-2"), step(text="ok"))))

    def test_antigravity_the_sub_agents_own_log_says_that_it_ended(self):
        """The desktop app may never write "has gone idle"."""
        said = system("done, see a.py", CHILD)
        sent = [step(("send_message", {"Recipient": CID, "Message": "done, see a.py"})), came(f'Message sent to "{CID}".', 2)]
        for turn, main, its in (
                ("done", [said, step(text="ok")], [user("do it"), step(EDIT), result(), *sent, step(text="child done")]),
                ("open", [said, step(text="ok")], [user("do it"), step(EDIT), result(), *sent]),                    # it goes on
                ("open", [said, step(text="ok")], [user("do it"), *SLOW, *sent, step(text="child waits")]),
                ("open", [], [user("do it"), step(text="child done")]),                                             # its answer comes yet
                ("done", [said, step(text="ok")], [system("do it", CID), step(EDIT), result(), *sent, step(text="child done")]),
                ("open", [said, step(("send_message", {"Recipient": CHILD, "Message": "more"})), came(f'Message sent to "{CHILD}".', 8), step(text="ok")],
                 [system("do it", CID), step(EDIT), result(), *sent, step(text="child done")]),                    # given more to do
                ("open", [said, step(text="ok")], None)):
            f = self.conversation(user(ASK), step(EDIT, SENT), result(), {**MADE, "step_index": 3}, step(text=SAYS), *main)
            log = f.parents[3] / CHILD / f.relative_to(f.parents[2])
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text("".join(json.dumps(x) + "\n" for x in its or []), encoding="utf-8")
            if its is None:
                log.unlink()
            self.assertEqual(self.last("antigravity", f)["turn"], turn, its)
            self.assertEqual(whereabouts._whole(dict(tk.readers("", own=True))["antigravity"], f)["turn"], turn, its)
            (f.parents[4] / "conversation_summaries.db").unlink()

    def test_antigravity_a_sub_agent_that_answers_waits_for_nobody(self):
        """Named with `--carry-on`: `find` leaves a sub-agent out."""
        told = (step(EDIT), result(), step(("send_message", {"Recipient": CHILD, "Message": "done"})), came(f'Message sent to "{CHILD}".', 4), step(text="ok"))
        for parent, going, more in ((CHILD, [], ()), ("", ["agent"], ()), ("other", ["agent"], ()), (CHILD, ["command"], SLOW), (None, ["agent"], ())):
            f = self.conversation(user(ASK), *told, *more, parent=parent)
            if parent is None:
                (f.parents[4] / "conversation_summaries.db").write_bytes(b"not a database")
            for st in (self.last("antigravity", f), whereabouts._whole(dict(tk.readers("", own=True))["antigravity"], f)):
                self.assertEqual((st["turn"], [x["kind"] for x in st["going"].values()]), ("open" if going else "done", going), parent)
            (f.parents[4] / "conversation_summaries.db").unlink()

    def test_codex_is_not_woken_but_what_it_started_is_known(self):
        def item(n):
            return {"type": "event_msg", "payload": {"type": "item_completed", "item": {
                "type": "CommandExecution", "process_id": n, "status": "completed", "exit_code": 0}}}

        def script(*texts):
            return {"type": "response_item", "payload": {"type": "custom_tool_call_output", "call_id": "c9", "output": [
                {"type": "input_text", "text": "Script completed\nWall time 1.2 seconds\nOutput:\n"}, *({"type": "input_text", "text": x} for x in texts)]}}

        def listed(omitted=0, **sessions):
            each = {k[1:]: v and {"session_id": int(k[1:]), "status": v, "in_use": False} for k, v in sessions.items()}
            return {"type": "world_state", "payload": {"full": False, "state": {"command_sessions": {"sessions": each, "omitted": omitted}}}}

        def got(n, **more):
            return json.dumps({"chunk_id": "a", "wall_time_seconds": 1.0, "session_id": n, "output": "", **more})
        poll = ran(OVER, 2, "write_stdin", {"session_id": 89678, "chars": ""})
        looked = {"type": "event_msg", "payload": {"type": "exec_command_end", "process_id": "89678", "source": "unified_exec_interaction"}}
        cell = "Script running with cell ID 1\nWall time 1.0 seconds\nOutput:\n"
        asks = {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "exec", "call_id": "c9", "input": "..."}}
        over = json.dumps({"chunk_id": "b", "wall_time_seconds": 1.0, "exit_code": 0, "output": ""})
        wait = ("wait", {"cell_id": "1", "yield_time_ms": 1000})
        odd = [{"type": "response_item", "payload": {"type": "function_call_output", "call_id": i, "output": o}} for i, o in ((["x"], RUNS), ("c1", 7), ("c1", None))]
        for n, records in (
                (1, ran(RUNS)), (1, [script(got(89678))]), (0, [*ran(RUNS), *poll]), (0, [*ran(RUNS), item("89678")]), (0, ran(OVER)),
                (0, ran("I read: " + RUNS)), (0, ran('{"session_id": 1, "output": ')), (0, ran('{"session_id": 1, "output": ""}')),
                (2, [script(got(1), got(2))]), (2, [script(got(1) + "\n" + got(2))]), (2, [script(f"[{got(1)}, {got(2)}]")]),
                (1, [script(got(1, exit_code=0), got(2))]), (1, [script(got(1), got(2)), item("1")]), (0, [script(got(1), got(2)), item("1"), item("2")]),
                # the script printed nothing of it: only the list says so
                (1, [script(""), listed(_7="Running")]), (0, [script(""), listed(_7="Running"), listed(_7=None)]),
                (0, [listed(_7="Running"), listed(_7="Exited")]), (1, [listed(_7="Running"), listed(_7="who knows")]), (2, [listed(3, _7="Running")]),
                (1, ran(cell, 3, "exec")), (1, [*ran(cell, 3, "exec"), *ran(cell, 4, *wait)]),
                (0, [*ran(cell, 3, "exec"), *ran("Script completed\nWall time 2.0 seconds\nOutput:\n", 4, *wait)]),
                (0, [*ran(cell, 3, "exec"), *ran("Script terminated\nWall time 0.0 seconds\nOutput:\n", 4, *wait)]),
                (1, [*ran(cell, 3, "exec"), *ran("Script completed\nWall time 2.0 seconds\nOutput:\n", 4, "exec")]), (0, odd),
                # a script that looked twice: "running" is written after the end that came while it was at work
                (0, [*ran(RUNS), asks, item("89678"), script(got(89678), over)]), (0, [asks, item("89678"), *ran(RUNS)[1:]]),
                (1, [*ran(RUNS), asks, script(got(89678), over)]), (1, [*ran(RUNS), asks, item("1"), script(got(89678), over)]),
                (1, [*ran(RUNS), item("89678"), asks, script(got(89678))]),             # a new one that was given the number again
                (1, [*ran(RUNS), asks, item("89678"), script(got(89678), got(2), over)]),
                # as older versions may write it: a look at a command that runs has an end of its own
                (1, [*ran(RUNS), poll[0], looked, {**poll[1], "payload": {**poll[1]["payload"], "output": RUNS}}]),
                (1, [*ran(RUNS), asks, item("89678"), script(got(89678)), listed(_89678="Running")])):
            f = self.codex(codex_lines(*records, FINISHED, cwd=str(self.work.resolve())))
            st = self.last("codex", f)
            self.assertEqual((st["turn"], len(st["going"])), ("done", n), records)

    def test_far_back_in_a_long_turn(self):
        """What it started, and the request, lie before the end that is looked at first."""
        def size(n):                       # as written: every record holds the folder, whose path is long on a Mac
            return self.claude(claude_lines(*BACK, *[words("x" * 1000)] * n, words())).stat().st_size
        one = size(1) - size(0)
        for pad in (tk.GLANCE, tk.TAIL - 8_000):
            n = pad // one + 1
            self.assertTrue(tk.GLANCE < n * one < size(n) < tk.TAIL, (n, one))
            f = self.claude(claude_lines(*BACK, *[words("x" * 1000)] * n, words()))
            st = self.last("claude", f)
            self.assertEqual((st["turn"], st["why"], st["ask"]), ("open", "left", "fix the parser and add tests"), pad)

    def test_the_notice_looks_no_further_back_than_the_end_but_the_next_one_is_still_asked_first(self):
        """Every start would read long logs whole otherwise. `--carry-on` does read all of it."""
        f = self.claude(claude_lines(*BACK, *[words("x" * 1000)] * (tk.TAIL // 1000 + 40), words()))
        self.assertEqual(self.last("claude", f)["turn"], "done")
        whole = dict(tk.readers("", own=True))["claude"].state(f.read_text(encoding="utf-8").splitlines(True))
        self.assertEqual([x["kind"] for x in whole["going"].values()], ["command"])

    def test_the_next_one_is_told(self):
        self.conversation(user(ASK), *SLOW)
        out = self.delta()
        self.assertIn("before a command, sub-agent or timer it had started was seen to end", out)
        self.assertIn(f"--from-transcript antigravity --session {CID}", out)

    def test_one_that_stopped_on_its_limit_is_told_at_once_with_what_runs_on(self):
        again = claude_lines(ask="go on", uuid="u-2")[:1]
        for records in ([*TOOL, *BACK, QUOTA_CLAUDE], [*TOOL, *BACK, QUOTA_CLAUDE, *again, QUOTA_CLAUDE]):      # and tried again, for nothing
            with self.subTest(len(records)):
                f = self.claude(claude_lines(*records))
                st = self.last("claude", f)
                self.assertEqual((st["turn"], st["why"], st["left"], st["ask"]), ("stopped", "quota", True, "fix the parser and add tests"))
        self.assertIn("was not seen to end: that may still change files", out := self.delta())
        self.assertIn('"continue" alone does not', out)
        self.claude(claude_lines(*TOOL, *BACK, note("b1"), QUOTA_CLAUDE))
        self.assertFalse(self.last("claude", f)["left"])

    def test_one_from_a_turn_that_broke_off_counts_after_the_next_one_too(self):
        """That turn went on with it; "I started the tests" and "I wait for them" can be two turns."""
        self.claude(claude_lines(*TOOL, *BACK, QUOTA_CLAUDE, *claude_lines(ask="go on", uuid="u-2")[:1], *TOOL, words()))
        self.assertIn("was seen to end", self.delta())

    def test_a_workflow_and_a_swarm_are_work(self):
        for name, args, said in (("swarm", {"action": "add", "name": "w", "brief": "do it"}, came('{"status":"added","name":"w"}')),
                                 ("run_workflow", {"Script": "x"}, background())):
            f = self.conversation(user(ASK), step((name, args)), said, step(text=SAYS))
            self.assertEqual(tk.verdict(self.last("antigravity", f)), "open", name)
            (f.parents[4] / "conversation_summaries.db").unlink()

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
