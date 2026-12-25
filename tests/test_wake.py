"""A --bg run that finishes tells its lead in one line (ccx/wake.py, P0-11 item 1): Claude Code's inbox, else the
next turn's hook; nothing while the lead waits on it. Fake CLIs and a fake inbox only; never a real claude/codex."""
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ccx import Env  # noqa: E402

from ccx import wake  # noqa: E402

RID = "20261031-120000-abcd"


def _p(root: Path):
    return SimpleNamespace(state=root / "ccx", runs=root / "ccx" / "runs")


class TestNotify(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = _p(Path(self.tmp.name))
        (self.p.runs / RID).mkdir(parents=True)
        self.sent = []
        real = mock.patch.object(wake, "_trial_hub", return_value=False)      # as a hub outside the temporary folder
        real.start()
        self.addCleanup(real.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def send(self, addr, token, msg):
        self.sent.append((addr, token, msg))

    def notify(self, cfg=None, lead="claude", session="s1", cwd="/w", env=None, send=None):
        return wake.notify(self.p, cfg or {}, RID, "ccx run x: status=done ok=true", lead, session, cwd,
                           env={} if env is None else env, send=send or self.send)

    def test_an_inbox_gets_the_line_there_only(self):
        out = self.notify(env={wake.SOCK: "a", wake.TOKEN: "t"})
        self.assertEqual(out["via"], "claude-inbox")
        (addr, token, msg), = self.sent
        self.assertEqual((addr, token), ("a", "t"))
        self.assertIn("status=done ok=true", msg)
        self.assertIn(f"run {RID} you started", msg)
        self.assertTrue(msg.startswith("[ccx board"))           # the hook knows a person did not type it
        self.assertEqual(wake.take(self.p, "claude", "s1"), [])  # not shown a second time
        self.assertEqual(json.loads((self.p.runs / RID / "wake.json").read_text())["via"], "claude-inbox")

    def test_no_inbox_leaves_it_for_the_hook_once(self):
        out = self.notify()
        self.assertEqual((out["via"], self.sent), ("hook", []))
        self.assertEqual(wake.take(self.p, "claude", "other-session"), [])     # another conversation: not its
        self.assertEqual(wake.take(self.p, "codex", "s1"), [])
        got = wake.take(self.p, "claude", "s1")
        self.assertEqual(len(got), 1)
        self.assertIn("status=done", got[0])
        self.assertEqual(wake.take(self.p, "claude", "s1"), [])                # once

    def test_any_failed_send_falls_back_to_the_hook(self):
        for exc in (OSError("no such pipe"), ValueError("embedded null byte")):
            def broken(*_, e=exc):
                raise e
            out = self.notify(env={wake.SOCK: "a"}, send=broken)
            self.assertEqual(out["via"], "hook")
            self.assertIn(type(exc).__name__, out["socket_error"])
            self.assertEqual(len(wake.take(self.p, "claude", "s1")), 1)

    def test_trust_socket_off_keeps_a_hook_copy(self):
        self.assertEqual(self.notify({"wake": {"trust_socket": False}}, env={wake.SOCK: "a"})["via"],
                         "claude-inbox+hook")

    def test_a_provider_lead_on_claude_code_is_claude_codes(self):
        # Claude Code on DeepSeek records its caller as "deepseek"; its hook still runs `ccx turn --as claude`
        self.notify(lead="deepseek")
        self.assertEqual(len(wake.take(self.p, "claude", "s1")), 1)
        self.notify(lead="deepseek-codex")
        self.assertEqual(wake.take(self.p, "claude", "s1"), [])
        self.assertEqual(len(wake.take(self.p, "codex", "s1")), 1)
        self.notify(lead="dsh")
        self.assertEqual(len(wake.take(self.p, "dsh", "s1")), 1)

    def test_off_and_waited_on_send_nothing(self):
        self.assertEqual(self.notify({"wake": {"enabled": False}}, env={wake.SOCK: "a"})["via"], "off")
        with wake.waiting(self.p, RID):
            self.assertEqual(self.notify(env={wake.SOCK: "a"})["via"], "waiter")
        self.assertEqual(list((self.p.runs / RID).glob("waiting.*")), [])   # the mark is gone after
        self.assertEqual(self.sent, [])

    def test_a_dead_waiters_mark_does_not_count(self):
        (self.p.runs / RID / "waiting.999999999").write_text("x")
        self.assertEqual(self.notify()["via"], "hook")

    def test_a_session_less_notice_goes_to_its_folder_only(self):
        self.notify(session=None, cwd=self.tmp.name)
        self.assertEqual(wake.take(self.p, "claude", None, Path(self.tmp.name) / "elsewhere"), [])
        self.assertEqual(len(wake.take(self.p, "claude", None, Path(self.tmp.name))), 1)

    def test_a_broken_notice_file_is_dropped_and_costs_nothing_else(self):
        d = self.p.state / "wake"
        d.mkdir(parents=True)
        (d / "a.json").write_text('{"ts": "soon", "lead": "claude"}')
        (d / "b.json").write_text("[1, 2]")
        (d / "c.json").write_text("{not json")
        self.notify()
        self.assertEqual(len(wake.take(self.p, "claude", "s1")), 1)
        self.assertEqual(list(d.iterdir()), [])

    def test_a_long_recap_stays_one_short_line(self):
        line = wake.text(RID, "x " * 2000)
        self.assertLess(len(line), wake.MAX_LINE + 200)
        self.assertNotIn("\n", line)

    def test_a_sub_agent_never_gets_the_leads_inbox(self):
        from ccx.delegate import _child_env
        with mock.patch.dict(os.environ, {wake.SOCK: "a", wake.TOKEN: "t"}):
            env = _child_env("codex", RID)
        self.assertNotIn(wake.SOCK, env)
        self.assertNotIn(wake.TOKEN, env)


class TestTrialHub(unittest.TestCase):
    """#829: a run in a throwaway hub wrote "the run you started has finished" into the real conversation whose shell
    it was started from."""

    def test_a_hub_in_the_temporary_folder_never_uses_the_inbox(self):
        sent = []
        with tempfile.TemporaryDirectory() as d:
            p = _p(Path(d) / "hub")
            (p.runs / RID).mkdir(parents=True)
            out = wake.notify(p, {}, RID, "status=done", "claude", "s1", "/w", env={wake.SOCK: "a", wake.TOKEN: "t"},
                              send=lambda *a: sent.append(a))
            self.assertEqual((out["via"], sent), ("hook", []))
            self.assertIn("temporary folder", out["inbox"])
            self.assertEqual(len(wake.take(p, "claude", "s1")), 1)          # who works in that hub still gets it
            self.assertEqual(wake.queue_ended(p, {}, None, "claude", "s1", "/w", env={wake.SOCK: "a"},
                                              send=lambda *a: sent.append(a))["via"], "hook")
        self.assertEqual(sent, [])

    def test_only_the_temporary_folder_counts(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(tempfile, "gettempdir", return_value=d):
            self.assertTrue(wake._trial_hub(_p(Path(d) / "a" / "hub")))
            self.assertFalse(wake._trial_hub(_p(Path(d + "-other") / "hub")))
            self.assertFalse(wake._trial_hub(_p(Path.home() / ".ccx-hub")))


@unittest.skipUnless(hasattr(socket, "AF_UNIX") and os.name != "nt", "a Unix socket inbox (macOS / Linux)")
class TestUnixInbox(unittest.TestCase):
    def test_the_wire_is_an_auth_line_then_one_user_message(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "in.sock")
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(path)
            srv.listen(1)
            got = []

            def serve():
                c, _ = srv.accept()
                buf = b""
                while True:
                    b = c.recv(4096)
                    if not b:
                        break
                    buf += b
                got.append(buf)
                c.close()
            t = threading.Thread(target=serve, daemon=True)
            t.start()
            wake._send_socket(path, "tok", "hello ü")
            t.join(5)
            srv.close()
        a, m = got[0].decode("utf-8").splitlines()
        self.assertEqual(json.loads(a), {"type": "auth", "token": "tok"})
        self.assertEqual(json.loads(m), {"type": "user", "message": {"role": "user", "content": "hello ü"}})


class TestBgRunWakes(Env):
    def wake_of(self, rid, tries=300):
        f = self.hub / "ccx" / "runs" / rid / "wake.json"
        for _ in range(tries):                     # the detached child writes wake.json last
            if f.exists():
                return json.loads(f.read_text())
            time.sleep(0.1)
        self.fail(f"no wake.json for {rid}")

    def turn(self):
        hook = json.dumps({"session_id": "lead-1", "cwd": str(self.work), "prompt": "go on"})
        return self.ccx("turn", "--as", "claude", stdin=hook).stdout

    def test_a_bg_run_leaves_its_line_for_the_leads_next_turn(self):
        env = {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "lead-1"}
        r = self.ccx("run", "--from", "claude", "--tier", "T1", "--mode", "read", "--bg", "explain a.py", env=env)
        rid = json.loads(r.stdout)["run_id"]
        self.assertEqual(self.wake_of(rid)["via"], "hook")
        t = self.turn()
        self.assertIn(f"background ccx run {rid} you started has finished", t)
        self.assertIn("status=done", t)
        self.assertNotIn(rid, self.turn())           # shown once

    def test_a_run_routing_keeps_with_the_lead_still_tells_it(self):
        # the detached child refuses after detaching (routing: do it yourself); the lead hears that too
        r = self.ccx("run", "--bg", "--from", "claude", "fix typo",
                     env={"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "lead-1"})
        rid = json.loads(r.stdout)["run_id"]
        self.assertEqual(self.wake_of(rid)["via"], "hook")
        self.assertIn(rid, self.turn())

    def test_waiting_in_the_same_call_sends_no_notice(self):
        r = self.ccx("run", "--from", "claude", "--tier", "T1", "--mode", "read", "--bg", "--wait", "90",
                     "explain a.py", env={"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "lead-1"})
        rid = json.loads(r.stdout)["run_id"]
        self.assertEqual(self.wake_of(rid, 100)["via"], "waiter")
        self.assertNotIn(rid, self.turn())


class TestQueueWakes(Env):
    """`ccx q run --bg` tells its lead once, when the batch ends: without it, pieces that wait for the lead's accept
    stay where they are (a real "分工去做" run stopped there after 53 s)."""
    LEAD = {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "lead-1"}

    def notices(self, tries=300):
        d = self.hub / "ccx" / "wake"
        for _ in range(tries):
            got = sorted(d.glob("queue-*.json")) if d.is_dir() else []
            if got:
                return [json.loads(f.read_text(encoding="utf-8")) for f in got]
            time.sleep(0.1)
        self.fail("no notice from the queue: " + "".join(
            f.read_text(encoding="utf-8", errors="replace") for f in self.work.glob(".ccx/queue/run-bg-*.log"))[-2000:])

    def said(self, tries=300):
        f = self.work / ".ccx" / "queue" / "last-wake.json"      # written last, whatever became of the line
        for _ in range(tries):
            if f.exists():                                       # and then it is whole
                return json.loads(f.read_text(encoding="utf-8"))
            time.sleep(0.1)
        self.fail("no last-wake.json")

    def turn(self, session="lead-1"):
        hook = json.dumps({"session_id": session, "cwd": str(self.work), "prompt": "go on"})
        return self.ccx("turn", "--as", "claude", stdin=hook).stdout

    def test_the_lead_hears_once_when_the_batch_ends(self):
        self.ccx("q", "add", "first", "--brief", "explain a.py", "--mode", "read", "--minutes", "30", env=self.LEAD)
        r = self.ccx("q", "run", "--bg", env=self.LEAD)
        self.assertIn("one line", json.loads(r.stdout)["next"])
        n = self.notices()
        self.assertEqual([x["lead_session"] for x in n], ["lead-1"])
        self.assertEqual(self.said()["via"], "hook")
        self.assertNotIn("batch of pieces", self.turn("someone-else"))
        t = self.turn()
        self.assertIn("batch of pieces you started (`ccx q run --bg`) has ended", t)
        self.assertIn("q1", t)
        self.assertIn("not the person", t)
        self.assertNotIn("batch of pieces", self.turn())                  # shown once

    def test_unverified_background_write_has_finished_and_needs_acceptance(self):
        self.env["FAKE_WRITE"] = "a.py=x = 2"
        self.ccx("q", "add", "w", "--brief", "change x in a.py", "--mode", "write", "--to", "codex", env=self.LEAD)
        r = self.ccx("q", "run", "--bg", env=self.LEAD)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.said()["via"], "hook")
        ls = json.loads(self.ccx("q", "ls", "--long").stdout)
        self.assertNotIn("runner", ls)
        self.assertEqual(ls["items"][0]["status"], "unverified")
        self.assertEqual(ls["last_run"]["open"], [])
        self.assertEqual(ls["last_run"]["unverified"], ["q1"])
        rid = ls["items"][0]["run"]
        show = json.loads(self.ccx("show", rid, "--any", "--wait", "1").stdout)
        self.assertEqual(show["running"], [])
        self.assertEqual(len(show["finished"]), 1)
        notice = self.turn()
        self.assertIn("unverified: q1", notice)
        self.assertIn("ccx q accept q1", notice)
        self.assertNotIn("still open: q1", notice)

    def test_background_notice_names_the_question_before_pending_acceptance(self):
        self.env["FAKE_WRITE"] = "a.py=x = 2"
        self.ccx("q", "add", "writer", "--mode", "write", "--to", "codex", env=self.LEAD)
        self.ccx("q", "add", "reader", "--mode", "read", "--dep", "q1", env=self.LEAD)
        held = self.ccx("q", "hold", "q2", "--question", "Which version?", env=self.LEAD)
        question_id = json.loads(held.stdout)["id"]
        result = self.ccx("q", "run", "--bg", env=self.LEAD)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.said()["via"], "hook")
        notice = self.turn()
        self.assertIn(f"ccx q decide {question_id} --answer", notice)
        self.assertIn("ccx q accept q1", notice)
        self.assertLess(notice.index("ccx q decide"), notice.index("ccx q accept"))
        self.assertNotIn("Which version?", notice)

    def test_a_run_in_the_foreground_sends_nothing(self):
        self.ccx("q", "add", "first", "--brief", "explain a.py", "--mode", "read", "--minutes", "30", env=self.LEAD)
        self.ccx("q", "run", env=self.LEAD)
        self.assertEqual(list((self.hub / "ccx" / "wake").glob("queue-*.json")), [])

    def test_off_sends_nothing(self):
        self.ccx("config", "set", "wake.enabled", "false")
        self.ccx("q", "add", "first", "--brief", "explain a.py", "--mode", "read", "--minutes", "30", env=self.LEAD)
        self.ccx("q", "run", "--bg", env=self.LEAD)
        self.assertEqual(self.said()["via"], "off")
        self.assertEqual(list((self.hub / "ccx" / "wake").glob("queue-*.json")), [])


class TestQueueEndsBadly(unittest.TestCase):
    """The detached child tells its lead too when the batch crashes or another runner has the queue, and only once its
    own lock is gone, so the lead can start the next batch at once."""

    def run_child(self, root, **patches):
        from ccx.commands import workqueue as w
        told = []
        with mock.patch.dict(os.environ, {w.BG: "1"}), mock.patch.object(w, "_out"), \
                mock.patch.object(w, "_tell_lead",
                                  side_effect=lambda a, r, out, crash=None: told.append((out, crash, w.runner(r)))):
            with mock.patch.multiple(w, **patches):
                try:
                    w._run(SimpleNamespace(bg=False, caller=None), root)
                except RuntimeError:
                    pass
            self.assertNotIn(w.BG, os.environ)
        return told

    def test_a_crash_is_told_after_the_lock_is_released(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / ".ccx" / "queue").mkdir(parents=True)
            (out, crash, held), = self.run_child(Path(d), _locked_run=mock.Mock(side_effect=RuntimeError("boom")))
        self.assertEqual((out, str(crash), held), (None, "boom", None))

    def test_a_queue_another_runner_holds_is_told(self):
        with tempfile.TemporaryDirectory() as d:
            (out, crash, _), = self.run_child(Path(d), _claim=mock.Mock(return_value={"pid": 1}))
        self.assertEqual((out["stopped"], crash), ("already running", None))


class TestQueueLine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = _p(Path(self.tmp.name))
        self.sent = []
        real = mock.patch.object(wake, "_trial_hub", return_value=False)
        real.start()
        self.addCleanup(real.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def ended(self, out, **kw):
        return wake.queue_ended(self.p, {}, out, "claude", "s1", "/w", env={wake.SOCK: "x"},
                                send=lambda a, t, m: self.sent.append(m), **kw)

    def test_it_says_what_is_done_what_waits_and_what_to_do(self):
        self.ended({"results": [{"id": "q1", "status": "done"}, {"id": "q2", "status": "failed"}], "open": ["q4"],
                    "next": "land them with `ccx q accept <id>`; then `ccx q run` again"})
        line, = self.sent
        for w in ("done: q1", "failed: q2", "still open: q4", "next: land them with `ccx q accept <id>`", "`ccx q ls`"):
            self.assertIn(w, line)
        self.assertNotIn("\n", line)

    def test_a_stop_and_a_crash_are_said(self):
        self.ended({"results": [], "open": ["q1"], "stopped": "backpressure", "kind": "quota", "ask": "wait for the reset"})
        self.ended(None, crash=RuntimeError("boom"))
        self.assertIn("stopped: backpressure (quota)", self.sent[0])
        self.assertIn("wait for the reset", self.sent[0])
        self.assertIn("has ended] it ended without a result", self.sent[1])
        self.assertIn("boom", self.sent[1])

    def test_waiting_on_the_run_does_not_hide_pending_acceptance(self):
        with wake.waiting(self.p, RID):
            self.ended({"results": [{"id": "q1", "status": "unverified", "run": RID}], "open": []})
        line, = self.sent
        self.assertIn("unverified: q1", line)
        self.assertIn("ccx q accept q1", line)

    def test_a_waiting_lead_is_told_only_what_its_wait_does_not_show(self):
        done = {"results": [{"id": "q1", "status": "done", "run": RID}], "open": []}
        with wake.waiting(self.p, RID):
            self.assertEqual((self.ended(done)["via"], self.sent), ("waiter", []))
            for more in ({"open": ["q4"]}, {"next": "land it"}, {"stopped": "backpressure"}):     # #1300: its wait on q1
                self.sent.clear()                                                              # says nothing of these
                self.ended({**done, **more})
                self.assertEqual(len(self.sent), 1, more)
                self.assertIn("done: q1", self.sent[0])

    def test_split_and_skipped_pieces_are_named_as_such(self):
        self.ended({"results": [{"id": "q1", "split_into": ["q5"]}, {"id": "q2", "skipped": "quota"}], "open": ["q2"]})
        self.assertIn("split: q1", self.sent[0])
        self.assertIn("skipped: q2", self.sent[0])
        self.assertNotIn("None", self.sent[0])

    def test_a_long_list_never_pushes_out_what_to_do(self):
        ids = [f"q{i}" for i in range(400)]
        self.ended({"results": [{"id": i, "status": "done"} for i in ids], "open": ids, "settle": "settle these first",
                    "next": "land them; then `ccx q run` again"})
        self.assertIn("settle these first", self.sent[0])
        self.assertIn("then `ccx q run` again", self.sent[0])
        self.assertLess(len(self.sent[0]), 2000)

    def test_question_and_acceptance_survive_a_long_dependency_list(self):
        actions = "answer: ccx q decide q2.1 --answer <text>; review the unverified work, then `ccx q accept q1`"
        self.ended({"held": {"q2": {"id": "q2.1"}}, "next": actions, "settle": "fix " + "q3, " * 400})
        self.assertIn(actions, self.sent[0])

    def test_nothing_ready_says_not_to_start_it_again_as_it_is(self):
        self.ended({"results": [], "open": ["q4"]})
        self.assertIn("nothing was ready to run", self.sent[0])
        self.assertIn("starting it again as it is changes nothing", self.sent[0])

    def test_what_became_of_the_line_is_kept(self):
        f = Path(self.tmp.name) / "last-wake.json"
        self.ended({"results": [], "open": []}, record=f)
        self.assertEqual(json.loads(f.read_text(encoding="utf-8"))["via"], "claude-inbox")

    def test_two_batches_leave_two_notices(self):
        for _ in range(2):
            wake.queue_ended(self.p, {}, {"results": [], "open": []}, "claude", "s1", "/w", env={})
        self.assertEqual(len(wake.take(self.p, "claude", "s1", Path("/w"))), 2)


class TestFixRoundChain(unittest.TestCase):
    """The notice names the run the lead started and is skipped while the lead waits on that id, even when a review
    fix round (another run id) is the final result."""

    def test_the_chain_is_reported_under_the_started_id(self):
        with tempfile.TemporaryDirectory() as d:
            p = _p(Path(d))
            first, fix = RID, "20261031-120001-ef01"
            with mock.patch("ccx.ledger.load_run", side_effect=lambda _p, rid: {"run_id": rid, "caller": "claude"}), \
                    mock.patch("ccx.fixrounds.follow_chain",
                               side_effect=lambda _p, rec: ({"run_id": fix, "state": "done"}, fix)), \
                    mock.patch("ccx.receipt.compact", return_value={}), \
                    mock.patch("ccx.receipt.recap", return_value=f"ccx run {fix}: status=done"), \
                    mock.patch("ccx.config.load_config", return_value={}), \
                    mock.patch.object(wake, "notify") as n:
                with wake.after_bg(p, first):
                    pass
            self.assertEqual(n.call_args[0][2], first)                # waiter marks and wake.json: the started id
            self.assertIn(fix, n.call_args[0][3])                     # its line: the fix round's final result


if __name__ == "__main__":
    unittest.main()
