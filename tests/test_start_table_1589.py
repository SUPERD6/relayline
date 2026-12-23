"""#1589: the same stop is told in the same words whichever way a session starts. Every way of stopping, by every tool,
taken over by every tool, at each of the four places that put a session start together: `ccx mem delta` for Claude Code and Codex, the same
with `lead.slim_context`, and Antigravity's hook. Synthetic records, isolated homes and hub; no real CLI is started."""
import json
import os
import re
import subprocess
import sys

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
LATE = "did not finish checking"
STOP = "codex's session in this folder"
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
        other = "codex" if tool == "claude" else "claude"
        told[f"{other}, slim"] = self.begin(other, "--peek")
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


class Handoffs(Table):
    NOTE = "parser half done; run the tests next"

    def setUp(self):
        super().setUp()
        self.assertEqual(self.ccx("project", "init").returncode, 0)

    def hand(self, to, text=NOTE, by="codex"):
        r = self.ccx("handoff", "--by", by, "--to", to, text)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)


class TestHandoffAtEveryStart(Handoffs):
    def covers(self, me):
        """The handoff alone at the first start; the stop it covered at the next one."""
        self.stopped("codex", [QUOTA_CODEX])
        self.hand("any")
        out = self.begin(me)
        self.assertIn("handoff to you from codex", out)
        self.assertIn(self.NOTE, out)
        self.assertNotIn(STOP, out)
        out = self.begin(me, cid="conv-0002")
        self.assertNotIn(self.NOTE, out)
        self.assertIn(STOP, out)

    def test_it_covers_the_stop_for_claude(self):
        self.covers("claude")

    def test_it_covers_the_stop_for_antigravity(self):
        self.covers("antigravity")

    def test_a_line_on_it_does_not_cover_the_stop(self):
        """A slim start says both: the handoff itself is not there, and it may be about other work."""
        self.slim(True)
        self.stopped("codex", [QUOTA_CODEX])
        alone = self.begin("claude", "--peek")
        self.assertIn(STOP, alone)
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

    def test_a_slim_start_that_only_goes_on_does_not_use_it_up(self):
        self.slim(True)
        self.hand("claude")
        for source in ("compact", "resume", "startup"):
            self.assertIn(self.NOTE, self.delta("claude", hook={"source": source, "session_id": "s-1"}), source)
        self.assertEqual(self.begin("claude", cid="conv-0002"), "")

    def test_one_with_no_words_is_a_whole_sentence(self):
        self.slim(True)
        self.hand("claude", "# Handoff\n")
        self.assertRegex(self.begin("claude"), r"^\[ccx: a handoff to you from codex waits in \S+\.md\. Read it")

    def test_damaged_files_hide_neither_the_stop_nor_the_other_handoffs(self):
        self.stopped("codex", [QUOTA_CODEX])
        self.hand("claude")
        d = self.work / ".ccx" / "handoffs"
        (d / "2099-01-01T000000-codex-to-claude.md").mkdir()                 # cannot be read as a file
        seen = self.work / ".ccx" / "handoff.seen.json"
        for on in (True, False):
            self.slim(on)
            for bad in (b"[]", b"null", b'"x"', b"{", b"\xff\xfe", b'{"said": 1}', b'{"said": {"claude": [{}, 1]}}'):
                with self.subTest(slim=on, seen=bad):
                    seen.write_bytes(bad)
                    out = self.begin("claude", "--peek")
                    self.assertIn(self.NOTE, out)
                    self.assertEqual(STOP in out, on)
        seen.write_bytes(b'{"said": {"claude": [{}, 1]}}')
        self.slim(True)
        self.begin("claude")
        self.assertNotIn(self.NOTE, self.begin("claude", cid="conv-0002"))   # and it is marked all the same


    def test_a_failure_in_the_handoffs_is_said_and_the_stop_still_told(self):
        from unittest import mock
        from ccx import project, start_notice
        from ccx.config import paths
        self.stopped("codex", [QUOTA_CODEX])
        parts, saved = [], []
        with mock.patch.dict(os.environ, self.env), mock.patch.object(project, "commit_handoff") as mark:
            start_notice.carry_on(paths(), "claude", self.work, parts, lambda now, then=None: saved.append(then),
                                  root=lambda: self.work, handoff=mock.Mock(side_effect=ValueError), hook=dict)
        self.assertIn("handoffs in .ccx/handoffs/ could not be read", parts[0])
        self.assertIn(STOP, parts[-1])
        self.assertNotIn(mark, saved)


class TestCutOff(Handoffs):
    """A hook cut off at its own limit: what it had saved is printed, and only that is marked."""

    def cut(self, me, at):
        """The start of `me` stands still in `at` (module, function) until its limit ends it."""
        support = self.work.parent / f"cut-{at[1]}"
        support.mkdir(exist_ok=True)
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        (support / "sitecustomize.py").write_text(
            f"import sys, time\nsys.path.insert(0, {root!r})\nimport ccx.{at[0]} as m\n"
            f"m.{at[1]} = lambda *a, **k: time.sleep(60)\n", encoding="utf-8")
        paths = [str(support), self.env.get("PYTHONPATH") or os.environ.get("PYTHONPATH") or ""]
        hook = {"conversationId": "conv-9", "cwd": self.cwd} if me == "antigravity" else \
            {"source": "startup", "session_id": "conv-9"}
        r = subprocess.run([sys.executable, str(self.ccx_entrypoint), "mem", "delta", "--as", me], cwd=self.work,
                           env={**self.env, "PYTHONPATH": os.pathsep.join(x for x in paths if x),
                                "CCX_HOOK_TIMEOUT_S": "6"},
                           capture_output=True, text=True, input=json.dumps(hook), encoding="utf-8", timeout=40)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def seen(self):
        f = self.work / ".ccx" / "handoff.seen.json"
        return f.read_text(encoding="utf-8") if f.exists() else ""

    def test_slim_before_and_after_the_line_is_saved(self):
        self.slim(True)
        self.stopped("codex", [QUOTA_CODEX])
        self.hand("claude")
        out = self.cut("claude", ("project", "git_dirs"))                    # git stands still: the first thing asked
        self.assertIn(LATE, out)
        self.assertNotIn(self.NOTE, out)
        out = self.cut("claude", ("project", "commit_handoff"))              # saved first, marked after
        self.assertIn(self.NOTE, out)
        self.assertIn(LATE, out)
        self.assertEqual(self.seen(), "")
        out = self.cut("claude", ("takeover", "start_line"))
        self.assertIn(self.NOTE, out)
        self.assertIn(LATE, out)
        self.assertIn('"said"', self.seen())
        out = self.begin("claude", cid="conv-10")
        self.assertNotIn(self.NOTE, out)                                     # it was printed
        self.assertIn(STOP, out)                                             # this was not

    def test_antigravity_before_and_after_the_handoff_is_marked(self):
        self.stopped("codex", [QUOTA_CODEX])
        self.hand("antigravity")
        self.assertIn(self.NOTE, self.told(self.cut("antigravity", ("project", "commit_handoff"))))
        self.assertEqual(self.seen(), "")
        self.assertIn(self.NOTE, self.told(self.cut("antigravity", ("takeover", "start_line"))))
        self.assertIn("antigravity", self.seen())
        out = self.begin("antigravity", cid="conv-9")                        # the cut-off start was not told all
        self.assertNotIn(self.NOTE, out)
        self.assertIn(STOP, out)


class TestTheRecordHeldByAnotherProgram(Handoffs):
    def test_it_is_not_written_over_and_the_rest_is_told(self):
        from unittest import mock
        from ccx import handoff_files, project
        root, f = self.work, self.work / ".ccx" / "handoff.seen.json"
        self.hand("claude")
        kept = json.dumps({"codex": ["a.md"]})
        f.write_text(kept, encoding="utf-8")
        real = type(f).read_text

        def held(path, *a, **k):
            if path.name == f.name:
                raise PermissionError("in use")
            return real(path, *a, **k)
        for show in (project.pending_handoff, project.handoff_line):
            with mock.patch.object(type(f), "read_text", held):
                self.assertEqual(handoff_files._seen(root), {})
                show(root, "claude", True, **({"defer": True} if show is project.pending_handoff else {}))
                project.commit_handoff()
            self.assertEqual(f.read_text(encoding="utf-8"), kept)

    def test_a_new_handoff_is_written_all_the_same(self):
        from unittest import mock
        from ccx import project
        d = self.work / ".ccx"
        self.hand("claude")
        for f in (d / "handoffs").iterdir():
            f.unlink()                                                       # as before handoffs/ existed
        self.assertTrue((d / "handoff.md").exists())
        seen, real = d / "handoff.seen.json", type(d).read_text
        seen.write_text(json.dumps({"claude": ["handoff.md"]}), encoding="utf-8")

        def held(path, *a, **k):
            if path.name == seen.name:
                raise PermissionError("in use")
            return real(path, *a, **k)
        with mock.patch.object(type(d), "read_text", held):
            project._adopt_legacy_latest(self.work, d / "handoffs")
        self.assertEqual(len(list((d / "handoffs").glob("*.md"))), 1)
        self.assertEqual(json.loads(seen.read_text(encoding="utf-8")), {"claude": ["handoff.md"]})

    def test_a_busy_lock_does_not_stop_it_either(self):
        from unittest import mock
        from ccx import oslock, project
        d = self.work / ".ccx"
        self.hand("claude")
        for f in (d / "handoffs").iterdir():
            f.unlink()
        (d / "handoff.seen.json").write_text(json.dumps({"claude": ["handoff.md"]}), encoding="utf-8")
        held = oslock.take(d / "handoff.seen.json.os.lock", 0, RuntimeError)
        try:
            with mock.patch("ccx.hookbudget.lock_wait", return_value=0.1):
                project._adopt_legacy_latest(self.work, d / "handoffs")
        finally:
            oslock.let_go(held)
        self.assertEqual(len(list((d / "handoffs").glob("*.md"))), 1)

    def test_all_marks_of_a_start_are_one_write(self):
        from unittest import mock
        from ccx import handoff_files, project
        self.hand("claude")
        self.hand("codex")
        with mock.patch.object(project, "_write_seen", wraps=project._write_seen) as wrote:
            self.assertIn(self.NOTE, project.pending_handoff(self.work, "claude", True, defer=True))
            project.commit_handoff()
        self.assertEqual(wrote.call_count, 1)
        self.assertEqual(len(handoff_files._seen(self.work)["claude"]), 2)

    def test_one_line_said_of_an_old_handoff_md_is_not_said_again_once_it_has_a_copy(self):
        from ccx import project
        d = self.work / ".ccx"
        self.hand("claude")
        for f in (d / "handoffs").iterdir():
            f.unlink()                                                       # as before handoffs/ existed
        self.assertIn(self.NOTE, project.handoff_line(self.work, "claude"))
        project.commit_handoff()
        project._adopt_legacy_latest(self.work, d / "handoffs")
        self.assertEqual(len(list((d / "handoffs").glob("*.md"))), 1)
        self.assertEqual(project.handoff_line(self.work, "claude"), "")

    def test_a_broken_record_of_what_was_said_does_not_stop_the_old_handoff_md_from_getting_its_copy(self):
        from ccx import project
        d = self.work / ".ccx"
        for said in (7, "handoff.md", {"claude": 3}, {"claude": [{}, None]}):
            with self.subTest(said=said):
                self.hand("claude")
                for f in (d / "handoffs").iterdir():
                    f.unlink()
                (d / "handoff.seen.json").write_text(json.dumps({"said": said}), encoding="utf-8")
                project._adopt_legacy_latest(self.work, d / "handoffs")
                self.assertEqual(len(list((d / "handoffs").glob("*.md"))), 1)

    def test_it_is_given_up_on_soon(self):
        import time
        from unittest import mock
        from ccx import project
        self.hand("claude")
        with mock.patch("ccx.jsonfile.os.replace", side_effect=PermissionError("in use")):
            self.assertIn(self.NOTE, project.handoff_line(self.work, "claude"))
            t0 = time.monotonic()
            project.commit_handoff()
        self.assertLess(time.monotonic() - t0, 1.5)
        self.assertEqual([x.name for x in (self.work / ".ccx").glob("handoff.seen.json*")],
                         ["handoff.seen.json.os.lock"])                      # no half-written copy; the lock file stays
