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
    print(json.dumps({{"type": "item.started", "item": {{"type": "tool_call", "id": "c0", "tool": "exec"}}}}), flush=True)
    item = {{"type": "command_execution", "id": "c1", "command": "/bin/bash -lc 'sleep 12.019 --key {secret}'"}}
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

    def test_several_at_once(self):
        other = [self.cmd("ls", "c2"), self.cmd("ls", "c2", "completed")]
        self.assertEqual(self.doing(self.cmd("sleep 9"), *other), "running sleep 9")
        self.assertEqual(self.doing(self.cmd("sleep 9"), other[0]), "running ls")

    def test_a_command_that_codex_starts_from_a_script(self):
        """What codex-cli 0.180.0 printed with gpt-6.3-astra's tools and a made-up model (2026-12-24): its one tool `exec`
        runs a script, the script the command. The answer comes after a second, the command goes on, and so does the turn."""
        def tool(ident, kind, name="exec"):
            return {"type": f"item.{kind}", "item": {"id": ident, "type": "tool_call", "tool": name}}

        def sh(text, ident, kind="started"):
            return self.cmd(f"/bin/bash -lc '{text}'", ident, kind)
        log = [{"type": "turn.started"}, tool("item_0", "started")]

        def then(*more):
            log.extend(more)
            return self.doing(*log)
        self.assertEqual(then(), "")
        self.assertEqual(then(sh("sleep 7; echo hi", "item_1")), "running sleep 7; echo hi")
        self.assertEqual(then(tool("item_0", "completed")), "running sleep 7; echo hi")
        says = {"type": "item.completed", "item": {"id": "item_2", "type": "agent_message", "text": "I wait"}}
        self.assertEqual(then(says, tool("item_3", "started"), sh("sleep 2; ls", "item_4")), "running sleep 2; ls")
        self.assertEqual(then(sh("sleep 2; ls", "item_4", "completed"), tool("item_3", "completed")), "running sleep 7; echo hi")
        self.assertEqual(then(tool("item_5", "completed", "wait")), "running sleep 7; echo hi")
        self.assertEqual(then(sh("sleep 7; echo hi", "item_1", "completed")), "ran sleep 7; echo hi")
        change = {"id": "item_6", "type": "file_change", "changes": [{"path": "/w/x.txt", "kind": "add"}]}
        self.assertEqual(then({"type": "item.started", "item": change}), "changed /w/x.txt")

    def test_the_shell_in_front_is_left_out(self):
        for text, shown in ((r"'C:\Program Files\PowerShell\7\pwsh.exe' -Command 'Get-Content a.txt'", "Get-Content a.txt"),
                            (r'"C:\\WINDOWS\\System32\\powershell.exe" -NoProfile -Command ls', "ls"),
                            ("bash build.sh -c x", "bash build.sh -c x"), ("bash -lc", "bash -lc"), ("/bin/bash -lc ''", "/bin/bash -lc ''"),
                            (r"pwsh -Command C:\tmp\a.ps1", r"pwsh -Command C:\tmp\a.ps1"), ("echo 'open", "echo 'open"),
                            ("git commit -c x", "git commit -c x"), ("bash -c 'make \"$1\"' x y", "bash -c 'make \"$1\"' x y")):
            self.assertEqual(self.doing(self.cmd(text)), f"running {shown}", text)

    def test_it_can_be_printed_anywhere_and_holds_no_secret(self):
        out = self.doing(self.cmd("echo \ud800 \x1b]0;x\x07\u202e --password hunter22 && mysql -uroot -phunter22"))
        self.assertTrue(out.isprintable(), ascii(out))
        self.assertNotIn("hunter22", out)
        out.encode("utf-8")
        self.assertLessEqual(len(self.doing(self.cmd("x" * 500))), 90)

    def test_the_session_that_does_not_know_it_yet_is_not_asked(self):
        """The session file of the same moment: it has the script, and no word of a command that began."""
        import os
        from tempfile import TemporaryDirectory
        from unittest import mock
        sid = "01a2a55d-5b47-7142-b278-0686de1cf95b"
        script = {"timestamp": "2026-12-24T00:04:31.117Z", "type": "response_item", "payload": {
            "type": "custom_tool_call", "call_id": "call_1", "name": "exec", "input": 'text(await tools.exec_command({cmd: "sleep 9"}))'}}
        with TemporaryDirectory() as home, mock.patch.dict(os.environ, {"CODEX_HOME": home, "CODEX_SQLITE_HOME": home}):
            day = Path(home) / "sessions" / "2026" / "12" / "24"
            day.mkdir(parents=True)
            (day / f"rollout-2026-12-24T00-04-31-{sid}.jsonl").write_text(json.dumps(script) + "\n", encoding="utf-8")
            self.assertEqual(self.doing(self.cmd("sleep 9"), to="codex", session_id=sid, ts="2026-12-24T00:04:30Z"), "running sleep 9")

    def test_claude(self):
        def said(kind, **block):
            return {"type": kind, "message": {"content": [block]}}
        begun = said("assistant", type="tool_use", name="Bash", id="t1", input={"command": "make test"})
        self.assertEqual(self.doing(begun), "running make test")
        self.assertEqual(self.doing(begun, said("user", type="tool_result", tool_use_id="t1", content="ok")), "ran make test")
        self.assertEqual(self.doing(said("assistant", type="tool_use", name="Read", id="t2", input={"file_path": "/w/a.py"})), "read /w/a.py")

    def test_a_log_that_makes_no_sense(self):
        for kind in ("started", "completed"):
            self.doing(self.cmd("ls", ["a"], kind))
            self.doing(self.cmd({"x": 1}, None, kind), [], 3, {"type": "item.started", "item": 3})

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
