"""What a job that is still going runs right now, seen from the command line: `ccx show`, `--full` and `ccx now`.
Fake CLIs only; the test waits for a state, with a deadline."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_same_task_1588 import Busy  # noqa: E402

SECRET = "sk-ant-api03-" + "a" * 40
STARTS = '''import json, os, sys, time
if "exec" in sys.argv:
    print(json.dumps({{"type": "thread.started", "thread_id": "0199a213-0000-7000-8000-00000000abcd"}}), flush=True)
    item = {{"type": "command_execution", "id": "c1", "command": "sleep 12.019 --key {secret}"}}
    print(json.dumps({{"type": "item.started", "item": item}}), flush=True)
    open({seen!r} + "-1", "w").close()
    end = time.monotonic() + 100
    while not os.path.exists({go!r}) and time.monotonic() < end:
        time.sleep(0.05)
    print(json.dumps({{"type": "item.completed", "item": {{**item, "exit_code": 0}}}}), flush=True)
    print(json.dumps({{"type": "item.completed", "item": {{"type": "agent_message", "text": "done"}}}}), flush=True)
    print(json.dumps({{"type": "turn.completed", "usage": {{"input_tokens": 5, "output_tokens": 5}}}}), flush=True)
'''


class TestRunningCommand(Busy):
    def test_show_and_now_name_the_command_until_it_ends(self):
        Path(self.env["CCX_CODEX_BIN"]).write_text(
            STARTS.format(secret=SECRET, seen=str(self.top / "seen"), go=str(self.go_file)), encoding="utf-8")
        job = self.start("look at a.py")
        self.working()
        rid = self.runs()[0]
        self.until(lambda: "running sleep" in self.ccx("show", rid).stdout)
        self.assertTrue(json.loads(self.ccx("show", rid).stdout)["doing"].startswith("running sleep 12.019"))
        self.assertTrue(json.loads(self.ccx("show", rid, "--wait", "1").stdout)["doing"].startswith("running sleep 12.019"))
        for cmd in (("show", rid, "--full"), ("now", "--offline"), ("now", "--offline", "--all")):
            out = self.ccx(*cmd).stdout
            self.assertIn("running sleep 12.019", out, cmd)
            self.assertNotIn(SECRET[:20], out, cmd)
        self.go_file.touch()
        job.communicate(timeout=120)
        for cmd in (("show", rid), ("show", rid, "--full"), ("now", "--offline", "--all")):
            self.assertNotIn("sleep 12.019", self.ccx(*cmd).stdout, cmd)        # it has ended: nothing runs
        rec = json.loads((self.hub / "ccx" / "runs" / rid / "run.json").read_text(encoding="utf-8"))
        self.assertNotIn("doing", rec)


class TestDoing(unittest.TestCase):
    """The words for one log. `log`: the events of the attempt at work."""

    def doing(self, *log, **rec):
        from tempfile import TemporaryDirectory
        from ccx.config import Paths
        from ccx.viewdata import doing
        from ccx.viewreader import Reader
        with TemporaryDirectory() as top:
            d = Path(top)
            (d / "events.0.log").write_text("".join(json.dumps(e) + "\n" for e in log), encoding="utf-8")
            return doing(Reader(Paths(d), keep_last=False), d,
                         {"state": "running", "current": {"agent": "codex", "n": 0}, "attempts": [], **rec})

    @staticmethod
    def cmd(text, ident="c1", kind="started"):
        return {"type": f"item.{kind}", "item": {"type": "command_execution", "id": ident, "command": text}}

    def test_only_while_that_ai_is_at_work(self):
        self.assertEqual(self.doing(self.cmd("sleep 9")), "running sleep 9")
        self.assertEqual(self.doing(self.cmd("sleep 9"), attempts=[{"agent": "codex"}]), "")       # ccx's check, or a review
        self.assertEqual(self.doing(self.cmd("sleep 9"), state="finished"), "")
        self.assertEqual(self.doing(self.cmd("sleep 9"), current=None), "")

    def test_several_at_once_and_one_that_never_ended(self):
        other = [self.cmd("ls", "c2"), self.cmd("ls", "c2", "completed")]
        self.assertEqual(self.doing(self.cmd("sleep 9"), *other), "running sleep 9")
        spoke = {"type": "item.completed", "item": {"type": "agent_message", "text": "next"}}
        self.assertEqual(self.doing(self.cmd("sleep 9"), spoke, *other), "ran ls")

    def test_it_can_be_printed_anywhere_and_holds_no_secret(self):
        out = self.doing(self.cmd("echo \ud800 \x1b]0;x\x07\u202e --password hunter22 && mysql -uroot -phunter22"))
        self.assertTrue(out.isprintable(), ascii(out))
        self.assertNotIn("hunter22", out)
        out.encode("utf-8")
        self.assertLessEqual(len(self.doing(self.cmd("x" * 500))), 90)


    def test_a_command_that_goes_on_after_its_call_was_answered(self):
        """Codex answers a long command early and asks about it later: shapes as in tests/test_runs_on.py."""
        from test_runs_on import OVER, RUNS, ran
        spoke = {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"text": "waiting"}]}}
        begun = [*ran(RUNS), spoke]
        asks = ran(RUNS, 2, "write_stdin", {"session_id": 89678, "chars": ""})
        ends = ran(OVER, 3, "write_stdin", {"session_id": 89678, "chars": ""})
        self.assertEqual(self.doing(*ran(RUNS)), "running make test")
        self.assertEqual(self.doing(*begun), "running make test")
        self.assertEqual(self.doing(*begun, *asks), "running make test")
        self.assertEqual(self.doing(*begun, *asks, *ends), "ran make test")
        self.assertEqual(self.doing(*ran(OVER)), "ran make test")
        from ccx.reqstats import activity_event
        tools = {}
        rows = [e for x in (*begun, *asks, *ends) for e in activity_event(x, tools) if e["kind"] == "command"]
        self.assertEqual([(e["phase"], e["exit_code"]) for e in rows], [("started", None), ("updated", None), ("completed", 0)])

    def test_a_list_of_things_to_do_is_no_change(self):
        use = {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "TodoWrite", "id": "t", "input": {"todos": []}}]}}
        self.assertEqual(self.doing(use), "")

    def test_the_ai_before_it_is_not_quoted(self):
        from tempfile import TemporaryDirectory
        from ccx.config import Paths
        from ccx.viewdata import doing
        from ccx.viewreader import Reader
        with TemporaryDirectory() as top:
            d = Path(top)
            (d / "events.0.log").write_text(json.dumps(self.cmd("sleep 9")) + "\n", encoding="utf-8")
            rec = {"state": "running", "attempts": [{"agent": "codex"}], "current": {"agent": "claude", "n": 1, "t0": 5.0}}
            self.assertEqual(doing(Reader(Paths(d), keep_last=False), d, rec), "")
            (d / "events.1.log").write_text(json.dumps(self.cmd("ls")) + "\n", encoding="utf-8")
            self.assertEqual(doing(Reader(Paths(d), keep_last=False), d, rec), "running ls")

    def test_a_damaged_record_says_nothing(self):
        for now in ({"n": 0}, {"agent": "codex", "n": None}, {"agent": "codex", "n": "x"}, {"agent": "codex", "n": 1, "t0": "x"}, [], 3):
            self.assertEqual(self.doing(self.cmd("sleep 9"), current=now), "", now)


if __name__ == "__main__":
    unittest.main()
