"""#1589: the same thing is said whichever way a session starts. Every way of stopping, by every tool, taken over by every
tool, at each of the four places that put a session start together: `ccx mem delta` for Claude Code and Codex, the same
with `lead.slim_context`, and Antigravity's hook. Synthetic records, isolated homes and hub; no real CLI is started."""
import json
import re

import test_takeover_antigravity as agy
from test_start_notice_610 import Base
from test_takeover import (DONE_CLAUDE, DONE_CODEX, QUOTA_CLAUDE, QUOTA_CODEX, TOOL, WORK, claude_lines,
                           codex_lines)

TOOLS = ("claude", "codex", "antigravity")
ESC_CLAUDE = {"type": "user", "message": {"role": "user", "content": [
    {"type": "text", "text": "[Request interrupted by user]"}]}}
ERROR_CLAUDE = {**QUOTA_CLAUDE, "error": "server_error", "message": {"role": "assistant", "content": [
    {"type": "text", "text": "API Error: 529 Overloaded"}]}}


def _abort(reason, **more):
    return {"type": "event_msg", "payload": {"type": "turn_aborted", "reason": reason, **more}}


# way of stopping -> what the records of each tool end on
ENDS = {
    "usage limit": {"claude": [QUOTA_CLAUDE], "codex": [QUOTA_CODEX],
                    "antigravity": [agy.step(agy.RUN, i=3), agy.result(i=4, error="Individual quota reached. Resets in 2h.")]},
    "error": {"claude": [ERROR_CLAUDE], "codex": [_abort("replaced", error={"message": "stream disconnected"})],
              "antigravity": [agy.step(agy.RUN, i=3), agy.result(i=4, error="exit 1: 2 failed")]},
    "window closed": {"claude": [], "codex": [], "antigravity": []},
    "stopped by the person": {"claude": [ESC_CLAUDE], "codex": [_abort("interrupted")], "antigravity": []},
    "finished": {"claude": [DONE_CLAUDE], "codex": [DONE_CODEX], "antigravity": [agy.step(text="Done, tests pass.", i=3)]},
}
SAID = {}
for _tool in TOOLS:
    SAID["usage limit", _tool] = SAID["error", _tool] = "stopped mid-task"
    SAID["window closed", _tool] = SAID["stopped by the person", _tool] = "is mid-task with no finish mark"
    SAID["finished", _tool] = ""
SAID["stopped by the person", "claude"] = ""       # Claude Code marks the person's own stop: nothing to take over
# Antigravity writes no mark for a stop, so it is never called one
SAID["usage limit", "antigravity"] = SAID["error", "antigravity"] = "is mid-task with no finish mark"


class Table(Base):
    def stopped(self, tool, tail):
        if tool == "claude":
            self.claude(claude_lines(*TOOL, *tail))
        elif tool == "codex":
            self.codex(codex_lines(*WORK, *tail, cwd=self.cwd))
        else:
            self.conversation(agy.user(agy.ASK), agy.step(agy.EDIT), agy.result(), *tail, age=2 * 3600)

    def slim(self, on):
        r = self.ccx("config", "set", "lead.slim_context", "true" if on else "false")
        self.assertEqual(r.returncode, 0, r.stderr)

    def begin(self, me, *extra, cid="conv-0001"):
        """What a new session of `me` is told."""
        if me != "antigravity":
            return self.delta(me, *extra, hook={"source": "startup", "session_id": cid})
        r = self.ccx("mem", "delta", "--as", me, *extra, stdin=json.dumps({"conversationId": cid, "cwd": self.cwd}))
        self.assertEqual(r.returncode, 0, r.stderr)
        return self.told(r.stdout) if r.stdout else ""


class TestEveryStop(Table):
    def cell(self, way, tool):
        self.stopped(tool, ENDS[way][tool])
        told = {me: self.begin(me, "--peek") for me in TOOLS}
        self.slim(True)
        told["claude, slim"] = self.begin("claude", "--peek")
        texts = set()
        for start, out in told.items():
            with self.subTest(start=start):
                me = start.split(",")[0]
                if not SAID[way, tool]:
                    self.assertNotRegex(out, "mid-task|--from-transcript")
                    continue
                lines = [x for x in out.splitlines() if "mid-task" in x]
                self.assertEqual(len(lines), 1, out)
                self.assertIn(f"--from-transcript {tool} ", out)
                self.assertIn(f"--to {me} --print", out)
                if me != tool:                               # a tool's own earlier session is said in other words
                    self.assertIn(f"{tool}'s session in this folder {SAID[way, tool]}", out)
                    texts.add(re.sub(r"--to \w+ ", "--to X ", out[out.index(lines[0]):]).strip())
        self.assertLessEqual(len(texts), 1)                  # the same words at every start


def _cell(way, tool):
    return lambda self: self.cell(way, tool)


for _way, _tool in SAID:
    setattr(TestEveryStop, f"test_{_tool}_{_way.replace(' ', '_')}", _cell(_way, _tool))


class TestHandoffAtEveryStart(Table):
    NOTE = "parser half done; run the tests next"

    def setUp(self):
        super().setUp()
        self.assertEqual(self.ccx("project", "init").returncode, 0)

    def hand(self, to, text=NOTE, by="codex"):
        r = self.ccx("handoff", "--by", by, "--to", to, text)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)

    def covers(self, me):
        """The handoff alone at the first start; the stop it covered at the next one."""
        self.stopped("codex", [QUOTA_CODEX])
        self.hand("any")
        out = self.begin(me)
        self.assertIn(self.NOTE, out)
        self.assertNotIn("mid-task", out)
        out = self.begin(me, cid="conv-0002")
        self.assertNotIn(self.NOTE, out)
        self.assertIn("mid-task", out)

    def test_it_covers_the_stop_for_claude(self):
        self.covers("claude")

    def test_it_covers_the_stop_for_antigravity(self):
        self.covers("antigravity")

    def test_a_line_on_it_does_not_cover_the_stop(self):
        """A slim start says both: the handoff itself is not there, and it may be about other work."""
        self.slim(True)
        self.stopped("codex", [QUOTA_CODEX])
        alone = self.begin("claude", "--peek")
        self.assertIn("mid-task", alone)
        self.hand("any")
        first, rest = self.begin("claude").split("\n\n", 1)
        self.assertIn(self.NOTE, first)
        self.assertEqual(rest, alone)

    def test_a_slim_start_names_it_in_one_line_once(self):
        self.slim(True)
        self.hand("claude", self.NOTE + "\n\n" + "a long plan line\n" * 40)
        out = self.begin("claude", "--peek")
        self.assertEqual(self.begin("claude"), out)                          # --peek marked nothing
        self.assertEqual(out.strip().count("\n"), 0, out)
        self.assertLess(len(out), 300)
        self.assertRegex(out, r"^\[ccx: a handoff to you from codex waits in \.ccx/handoffs/\S+\.md: " + self.NOTE)
        self.assertEqual(self.begin("claude", cid="conv-0002"), "")
        full = self.begin("claude", "--full", cid="conv-0003")               # said, not read: still whole on request
        self.assertIn("a long plan line", full)

    def test_a_slim_start_counts_the_older_ones(self):
        self.slim(True)
        self.hand("claude", "first one")
        self.hand("any", "second one")
        out = self.begin("claude")
        self.assertEqual(out.strip().count("\n"), 0, out)
        self.assertIn("second one", out)
        self.assertIn("(1 older too, in .ccx/handoffs/)", out)
        self.hand("claude", "third one")
        out = self.begin("claude", cid="conv-0002")
        self.assertIn("third one", out)
        self.assertNotIn("older", out)                                       # those were named before

    def test_a_slim_start_says_nothing_of_those_to_others_or_read_before(self):
        self.hand("claude")
        self.assertIn(self.NOTE, self.begin("claude"))                       # read whole at a normal start
        self.hand("codex", by="claude")
        self.slim(True)
        self.assertEqual(self.begin("claude", cid="conv-0002"), "")

    def test_naming_it_is_no_reading_in_the_record(self):
        self.slim(True)
        self.hand("any", "## Next\n- run the tests\n")
        self.begin("claude")
        st = self.ccx("project", "status")
        self.assertEqual(st.returncode, 0, st.stderr)
        row = json.loads(st.stdout)["handoffs"][-1]["start_text"]
        self.assertEqual([(x["to"], x["status"]) for x in row], [("any", "not in any start text yet")])
        self.assertIn("one line", row[0]["why"])
