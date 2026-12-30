"""#2179: one queue per conversation. Only fake agents, a private hub and made-up projects."""
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

from test_adapters import AdapterEnv
from test_ccx import FAKES

from ccx import cli, ledger, queue
from ccx.config import Paths
from ccx.runners import pid_alive, proc_start, same_process, unreaped
from ccx.winproc import BACKGROUND


class TestWhenDone(AdapterEnv):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        self.rid = self.j("run", "--from", "claude", "--to", "codex", "--mode", "read", "--tier", "T2",
                          "--no-ab", "--review", "off", "first task")["run_id"]
        self.done = self.rec(self.rid)
        # A live owner until this test publishes the result. No races with a fixed-duration sleep.
        self.owner = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"],
                                      stdin=subprocess.PIPE, **BACKGROUND)
        self.waiters = []
        self.write(dict(self.done, state="running", ok=False, result=None, kind=None,
                        ccx_pid=self.owner.pid, ccx_start=proc_start(self.owner.pid)))

    def tearDown(self):
        self.owner.communicate(timeout=10)
        if self.rec(self.rid)["state"] == "running":
            self.write(dict(self.done, state="stopped", ok=False, kind="user_stopped"))
        self.wait_until_idle()
        super().tearDown()

    def submit(self, brief):
        out = self.j("resume", self.rid, brief, "--when-done")
        if not out.get("already_queued"):
            self.waiters.append((out["waiter"], proc_start(out["waiter"]), Path(out["log"])))
        return out

    def wait_until_idle(self):
        deadline = time.monotonic() + 30
        for pid, start, log in self.waiters:
            while pid_alive(pid) and same_process(pid, start) and not unreaped(pid):
                if time.monotonic() >= deadline:
                    self.fail(log.read_text(encoding="utf-8"))
                time.sleep(.05)

    def write(self, rec):
        ledger.write_record(self.p.runs / self.rid, rec)

    def test_busy_only_queues_when_requested(self):
        said = self.j("resume", self.rid, "second task", code=3)
        self.assertIn("still working", said["error"])
        queued = self.submit("second task")
        self.assertEqual(queued["state"], "queued")
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(self.j("show", self.rid)["follow_ups"][0]["brief"], "second task")
        self.assertEqual(self.j("show", self.rid, "--wait", "0")["follow_ups"][0]["id"], queued["id"])
        self.assertEqual(self.j("q", "ls", "--long")["follow_ups"][0]["id"], queued["id"])
        self.j("resume", self.rid, "--cancel-follow-up", queued["id"])
        self.write(self.done)
        self.wait_until_idle()
        self.assertEqual(len(self.calls()), 1)

    def test_reserved_background_run_asks_for_retry_without_claiming_success(self):
        rid = ledger.new_run_id(self.p)
        (self.p.runs / rid / "bg.log").touch()
        reply = self.j("resume", rid, "next", "--when-done", code=3)
        self.assertFalse(reply["queued"])
        self.assertTrue(reply["retryable"])
        self.assertIn("--when-done", reply["next"])
        self.assertFalse(queue.follow_ups(self.p)["items"])
        self.assertEqual(len(self.calls()), 1)
        unknown = self.j("resume", "unknown", "next", "--when-done", code=3)
        self.assertNotIn("retryable", unknown)

    def test_live_background_job_publishes_its_session_after_enqueue(self):
        self.write(self.done)
        gate = self.work.parent / "gated.py"
        gate.write_text(f"""import runpy, sys, time
from pathlib import Path
here = Path(__file__).parent
if sys.argv[1:2] == ["exec"] and "resume" not in sys.argv:
    (here / "ready").touch()
    end = time.monotonic() + 30
    while not (here / "release").exists() and time.monotonic() < end:
        time.sleep(.02)
sys.path.insert(0, {str(FAKES)!r})
runpy.run_path({str(FAKES / "fake_codex.py")!r}, run_name="__main__")
""", encoding="utf-8")
        self.env["CCX_CODEX_BIN"] = str(gate)
        self.rid = self.j("run", "--bg", "--from", "claude", "--to", "codex", "--mode", "read",
                          "--tier", "T2", "--no-ab", "--review", "off", "live task")["run_id"]
        try:
            end = time.monotonic() + 15
            while not (gate.parent / "ready").exists() and time.monotonic() < end:
                time.sleep(.05)
            self.assertTrue((gate.parent / "ready").exists(), self.rec(self.rid))
            self.assertEqual(self.submit("continue live task")["state"], "queued")
            self.assertEqual(self.rec(self.rid)["state"], "running")
        finally:
            (gate.parent / "release").touch()
            self.j("show", self.rid, "--wait", "30")
        self.wait_until_idle()
        turn = self.j("show", self.rid)["follow_ups"][0]
        self.assertEqual(turn["status"], "done", turn)
        self.assertEqual(self.calls()[-1]["argv"][1:3], ["resume", self.rec(self.rid)["session_id"]])
        self.assertIn("continue live task", self.calls()[-1]["prompt"])

    def test_concurrent_submissions_follow_the_journal_order_once(self):
        with ThreadPoolExecutor(3) as pool:
            submitted = list(pool.map(self.submit, ("apple", "orange", "apple")))
        self.assertEqual(submitted[0]["id"], submitted[2]["id"])
        self.assertEqual(len(self.calls()), 1)
        self.write(self.done)
        self.wait_until_idle()
        items = self.j("show", self.rid)["follow_ups"]
        self.assertEqual([it["status"] for it in items], ["done", "done"], items)
        self.assertEqual(len(self.calls()), 3)
        for call, it, before in zip(self.calls()[1:], items, [self.rid, items[0]["run"]]):
            self.assertIn(it["brief"], call["prompt"])
            self.assertEqual(call["argv"][1:3], ["resume", self.done["session_id"]])
            self.assertEqual(self.rec(it["run"])["resumed_from"], before)
        self.j("resume", self.rid, "--drain-follow-ups")
        self.assertEqual(len(self.calls()), 3)

    def test_duplicate_across_session_publication(self):
        running = self.rec(self.rid)
        self.write(dict(running, session_id=None))
        first = self.submit("one request")
        self.write(running)
        second = self.submit("one request")
        self.write(self.done)
        self.wait_until_idle()
        self.assertEqual(first["id"], second["id"])
        self.assertTrue(second["already_queued"])
        self.assertEqual(len(self.calls()), 2)
        self.assertEqual(self.calls()[-1]["argv"][1:3], ["resume", self.done["session_id"]])

    def test_pending_turn_deduplicates_when_submitted_again_via_its_predecessor(self):
        live = self.rec(self.rid)
        first = self.without_waiter("first turn")
        second = self.without_waiter("same next turn")
        self.write(self.done)
        run = self.j("resume", self.rid, "first turn")["run_id"]
        child = dict(self.rec(run), held_to={"required_session": True})
        queue.follow_ups(self.p, lambda q: {"ev": "update", "id": first, "status": "doing",
                                            "run": run, "predecessor": self.rid})
        ledger.write_record(self.p.runs / run, dict(child, state="running", kind=None, ok=False, result=None,
                                                   ccx_pid=live["ccx_pid"], ccx_start=live["ccx_start"]))
        again = self.saved_reply("same next turn", rid=run)
        self.assertEqual(again["id"], second)
        self.assertTrue(again["already_queued"])
        other = self.without_waiter("same next turn", "--max-tokens", "1", rid=run)
        items = queue.follow_ups(self.p)["items"]
        self.assertEqual([items[i]["source"] for i in (second, other)], [self.rid, run])
        self.assertNotEqual(items[second]["target"], items[other]["target"])
        self.j("resume", run, "--cancel-follow-up", other)
        ledger.write_record(self.p.runs / run, child)
        turns = self.j("resume", self.rid, "--drain-follow-ups")["follow_ups"]
        self.assertEqual([t["status"] for t in turns], ["done", "done", "cancelled"])
        self.assertEqual(len(self.calls()), 3)
        self.assertIn("same next turn", self.calls()[-1]["prompt"])

    def test_original_and_running_review_fix_share_one_queue(self):
        first = self.without_waiter("first turn")
        live = self.rec(self.rid)
        self.write(self.done)
        fix = self.j("resume", self.rid, "address review")["run_id"]
        child = dict(self.rec(fix), review_round=1)
        self.write(dict(self.done, kind="review_issues", ok=False))
        ledger.write_record(self.p.runs / fix, dict(child, state="running", kind=None, ok=False, result=None,
                                                   ccx_pid=live["ccx_pid"], ccx_start=live["ccx_start"]))
        second = self.without_waiter("second turn", rid=fix)
        self.assertEqual([it["id"] for it in self.j("show", self.rid)["follow_ups"]], [first, second])
        third = self.without_waiter("third turn")
        self.assertEqual([it["id"] for it in self.j("show", fix)["follow_ups"]], [first, second, third])
        self.j("resume", fix, "--cancel-follow-up", third)
        self.assertEqual(len(self.calls()), 2)
        ledger.write_record(self.p.runs / fix, dict(child, review_of=self.rid))
        out = self.j("resume", fix, "--drain-follow-ups")
        turns = out["follow_ups"]
        self.assertEqual([it["status"] for it in turns], ["done", "done", "cancelled"])
        self.assertEqual([self.rec(it["run"])["resumed_from"] for it in turns[:2]], [fix, turns[0]["run"]])
        self.assertEqual(len(self.calls()), 4)
        self.assertIn("first turn", self.calls()[2]["prompt"])
        self.assertIn("second turn", self.calls()[3]["prompt"])

    def test_finished_is_an_ordinary_resume(self):
        self.write(self.done)
        result = self.j("resume", self.rid, "--when-done", "already free")
        self.assertTrue(result["ok"])
        self.assertEqual(self.rec(result["run_id"])["resumed_from"], self.rid)
        self.assertFalse(queue.follow_ups(self.p)["items"])

    def saved_reply(self, *args, rid=None):
        a = cli.parse(["resume", rid or self.rid, "--when-done", *args])
        with mock.patch("ccx.commands.follow_ups.detach", side_effect=OSError("interrupted")), redirect_stdout(StringIO()) as buf:
            self.assertEqual(a.fn(a), 0)
        return json.loads(buf.getvalue())

    def without_waiter(self, *args, rid=None):
        saved = self.saved_reply(*args, rid=rid)
        self.assertIn("--drain-follow-ups", saved["next"])
        return saved["id"]

    def test_after_restart_reads_the_original_words_once(self):
        f = self.work / "next.md"
        f.write_text("ORIGINAL", encoding="utf-8")
        self.without_waiter("--brief-file", str(f))
        f.write_text("REPLACEMENT", encoding="utf-8")
        self.write(self.done)
        self.j("resume", self.rid, "--drain-follow-ups")
        self.assertEqual(len(self.calls()), 2)
        self.assertIn("ORIGINAL", self.calls()[1]["prompt"])
        self.assertNotIn("REPLACEMENT", self.calls()[1]["prompt"])

    def test_an_incomplete_result_is_never_permission(self):
        cases = [
            (dict(kind="error", ok=False), "not end ok"),
            (dict(stop_requested=True), "stopped"),
            (dict(max_usd={"cap": 1, "spent": 1}), "cap"),
            (dict(result={**self.done["result"], "open_questions": ["Which file?"]}), "unanswered"),
            (dict(result={**self.done["result"], "status": "partial"}, verdict={"ok": True}), "partial"),
            (dict(session_id=None), "no saved conversation"),
            (dict(verdict={"ok": False}), "rejected"),
            (dict(state="interrupted"), "did not finish"),
        ]
        for fields, reason in cases:
            with self.subTest(reason=reason):
                from ccx.commands.follow_ups import _complete
                with self.assertRaisesRegex(ValueError, reason):
                    _complete(self.p, {**self.done, **fields})

    def test_spent_job_does_not_start(self):
        self.without_waiter("next", "--max-tokens", "1")
        self.write(self.done)
        out = self.j("resume", self.rid, "--drain-follow-ups", code=2)
        self.assertIn("cap", out["follow_ups"][0]["why"])
        self.assertEqual(len(self.calls()), 1)

    def test_a_persons_paid_overflow_permission_does_not_travel(self):
        from test_available import codex_quota
        self.p.settings.write_text('[quota]\npaid_overflow = ["codex=ok"]\n', encoding="utf-8")
        self.without_waiter("next")
        self.write(self.done)
        codex_quota(100, paid=True)
        out = self.j("resume", self.rid, "--drain-follow-ups", code=2)
        self.assertIn("nobody is there", out["follow_ups"][0]["why"])
        self.assertEqual(len(self.calls()), 1)

    def test_no_old_permission_after_settings_change(self):
        self.without_waiter("next")
        self.p.settings.write_text("[run]\nmax_tokens = 123456\n", encoding="utf-8")
        self.write(self.done)
        out = self.j("resume", self.rid, "--drain-follow-ups", code=2)
        self.assertIn("settings changed", out["follow_ups"][0]["why"])
        self.assertEqual(len(self.calls()), 1)

    def test_approval_required_now(self):
        self.without_waiter("next")
        (self.work / ".ccx").mkdir(exist_ok=True)
        (self.work / ".ccx/autonomy.toml").write_text('level = "L0"\n', encoding="utf-8")
        self.write(self.done)
        out = self.j("resume", self.rid, "--drain-follow-ups", code=2)
        self.assertIn("approval", out["follow_ups"][0]["why"])
        self.assertEqual(len(self.calls()), 1)

    def test_another_folder_cannot_take_over(self):
        self.without_waiter("next")
        self.write(dict(self.done, cwd=str(self.home_codex)))
        out = self.j("resume", self.rid, "--drain-follow-ups", code=2)
        self.assertIn("project", out["follow_ups"][0]["why"])
        self.assertEqual(len(self.calls()), 1)

    def test_queue_list_in_git_subfolder_without_context(self):
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True, **BACKGROUND)
        sub = self.work / "src"
        sub.mkdir()
        self.write(dict(self.rec(self.rid), cwd=str(sub)))
        turn = self.without_waiter("in this project")
        for cwd in (sub, self.work):
            listing = self.j("q", "ls", "--long", "--cwd", str(cwd))
            self.assertEqual([it["id"] for it in listing.get("follow_ups", [])], [turn])
        self.assertNotIn("follow_ups", self.j("q", "ls", "--long", "--cwd", str(self.home_codex)))

    def linked_checkout(self):
        linked = self.work.parent / "outside"
        for args in (["init", "-q"], ["commit", "-qm", "start", "--allow-empty"],
                     ["worktree", "add", "-q", "--detach", str(linked), "HEAD"]):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                           cwd=self.work, check=True, **BACKGROUND)
        (self.work / ".ccx").mkdir(exist_ok=True)
        (self.work / ".ccx/context.md").write_text("project", encoding="utf-8")
        self.write(self.done)
        self.rid = self.j("run", "--from", "claude", "--to", "codex", "--mode", "read", "--tier", "T2",
                          "--cwd", str(linked), "--no-ab", "--review", "off", "linked checkout")["run_id"]
        self.done = self.rec(self.rid)
        self.write(dict(self.done, state="running", result=None, kind=None, ok=False,
                        ccx_pid=self.owner.pid, ccx_start=proc_start(self.owner.pid)))
        return linked

    def test_linked_checkout_uses_primary_queue_and_keeps_execution_directory(self):
        linked = self.linked_checkout()
        turn = self.without_waiter("keep the checkout")
        for cwd in (linked, self.work):
            listing = self.j("q", "ls", "--long", "--cwd", str(cwd))
            self.assertEqual([it["id"] for it in listing.get("follow_ups", [])], [turn])
        self.assertNotIn("follow_ups", self.j("q", "ls", "--long", "--cwd", str(self.home_codex)))
        self.write(self.done)
        item = self.j("resume", self.rid, "--drain-follow-ups")["follow_ups"][0]
        self.assertEqual(item["status"], "done")
        self.assertEqual(Path(self.rec(item["run"])["cwd"]), linked.resolve())

    def test_linked_checkout_switching_to_its_own_queue_needs_new_approval(self):
        linked = self.linked_checkout()
        self.without_waiter("stay in project")
        (linked / ".ccx").mkdir(exist_ok=True)
        (linked / ".ccx/context.md").write_text("different project", encoding="utf-8")
        self.write(self.done)
        item = self.j("resume", self.rid, "--drain-follow-ups", code=2)["follow_ups"][0]
        self.assertIn("project", item["why"])
        self.assertEqual(len(self.calls()), 2)

    def test_a_different_branch_cannot_take_over(self):
        subprocess.run(["git", "init", "-q", "-b", "starting"], cwd=self.work, check=True, **BACKGROUND)
        self.without_waiter("next")
        subprocess.run(["git", "symbolic-ref", "HEAD", "refs/heads/changed"], cwd=self.work, check=True, **BACKGROUND)
        self.write(self.done)
        out = self.j("resume", self.rid, "--drain-follow-ups", code=2)
        self.assertIn("branch", out["follow_ups"][0]["why"])
        self.assertEqual(len(self.calls()), 1)

    def test_relaxing_project_rules_does_not_approve_an_earlier_brief(self):
        rule = self.work / ".ccx/autonomy.toml"
        rule.parent.mkdir(exist_ok=True)
        rule.write_text('level = "L0"\n', encoding="utf-8")
        self.without_waiter("next")
        rule.write_text('level = "L1"\n', encoding="utf-8")
        self.write(self.done)
        out = self.j("resume", self.rid, "--drain-follow-ups", code=2)
        self.assertIn("approval", out["follow_ups"][0]["why"])
        self.assertEqual(len(self.calls()), 1)

    def test_a_claim_without_a_receipt_is_not_replayed(self):
        item = self.without_waiter("never send again")
        queue.follow_ups(self.p, lambda q: {"ev": "update", "id": item, "status": "doing",
                                            "run": ledger.new_run_id(self.p), "predecessor": self.rid})
        self.write(self.done)
        out = self.j("resume", self.rid, "--drain-follow-ups", code=2)
        self.assertEqual(out["follow_ups"][0]["status"], "blocked")
        self.assertEqual(len(self.calls()), 1)

    def test_completed_claim_is_recovered_from_the_receipt(self):
        item = self.without_waiter("one send")
        self.write(self.done)
        child = self.j("resume", self.rid, "one send")["run_id"]
        queue.follow_ups(self.p, lambda q: {"ev": "update", "id": item, "status": "doing", "run": child,
                                            "predecessor": self.rid})
        out = self.j("resume", self.rid, "--drain-follow-ups")
        self.assertEqual(out["follow_ups"][0]["last"], child)
        self.assertEqual(self.j("show", child, "--wait", "1")["follow_ups"][0]["status"], "done")
        self.assertEqual(len(self.calls()), 2)

    def test_damaged_claim_does_not_revert_to_todo(self):
        item = self.without_waiter("unsafe to repeat")
        self.write(self.done)
        with (self.p.state / "follow-ups.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps(dict(ev="update", id=item, status="doing", ts=time.time())) + "\n")
        self.j("resume", self.rid, "--drain-follow-ups", code=3)
        self.assertEqual(self.j("show", self.rid)["follow_ups"][0]["status"], "unknown")
        self.assertEqual(len(self.calls()), 1)

    def test_finished_receipt_can_precede_its_ledger_row(self):
        from ccx.commands import follow_ups
        running = self.rec(self.rid)
        self.write(self.done)
        self.rid = ledger.new_run_id(self.p)
        fields = dict(run_id=self.rid, dispatch_id=self.rid, ts=time.time())
        self.done = {**self.done, **fields}
        self.write({**running, **fields})
        self.without_waiter("after booking")
        self.assertTrue(ledger.claim_final(self.p.runs / self.rid, "run"))
        self.write(self.done)
        # One poll sees the preceding row in this session. Publish the current row at the first wait.
        def publish(_):
            self.assertEqual(len(self.calls()), 1)
            self.assertFalse((self.p.runs / self.rid / "final.row").exists())
            ledger.append(self.p, self.done)

        a = cli.parse(["resume", self.rid, "--drain-follow-ups"])
        with mock.patch.dict("os.environ", self.env, clear=True), redirect_stdout(StringIO()) as out:
            with mock.patch.object(follow_ups, "time", wraps=time) as clock:
                clock.sleep.side_effect = publish
                self.assertEqual(a.fn(a), 0, out.getvalue())
                clock.sleep.assert_called_once()
        self.assertEqual(len(self.calls()), 2)
        self.assertEqual(self.rec(json.loads(out.getvalue())["follow_ups"][0]["run"])["resumed_from"], self.rid)

    def test_missing_booked_receipt_stays_blocked(self):
        self.write(dict(self.rec(self.rid), session_id="missing"))
        self.without_waiter("never send")
        self.write(dict(self.done, session_id="missing"))
        out = self.j("resume", self.rid, "--drain-follow-ups", code=2)
        self.assertEqual(out["follow_ups"][0]["status"], "blocked")
        self.assertIn("missing from the ledger", out["follow_ups"][0]["why"])
        self.assertEqual(len(self.calls()), 1)

    def test_a_manual_resume_prevents_replaying_older_instructions(self):
        self.without_waiter("old instructions")
        self.write(self.done)
        self.j("resume", self.rid, "new instructions")
        out = self.j("resume", self.rid, "--drain-follow-ups", code=2)
        self.assertIn("moved on", out["follow_ups"][0]["why"])
        self.assertEqual(len(self.calls()), 2)

    def test_partial_turn_blocks_the_tail_even_after_restart(self):
        self.without_waiter("only partly done")
        self.without_waiter("must wait")
        self.write(self.done)
        out = self.j("resume", self.rid, "--drain-follow-ups", code=2, env={"FAKE_STATUS": "partial"})
        self.assertEqual([t["status"] for t in out["follow_ups"]], ["blocked", "todo"])
        self.assertEqual(self.rec(out["follow_ups"][0]["run"])["result"]["status"], "partial")
        self.j("resume", self.rid, "--drain-follow-ups", code=2)
        self.assertEqual(len(self.calls()), 2)

    def test_automatic_recovery_cannot_take_a_claimed_follow_up(self):
        from contextlib import nullcontext
        from types import SimpleNamespace
        from ccx import standby, waitlist
        from ccx.config import load_config

        self.without_waiter("stay on the queue")
        self.write(self.done)
        turn = self.j("resume", self.rid, "--drain-follow-ups")["follow_ups"][0]
        child = self.rec(turn["run"])
        self.assertEqual(child["started_by"]["who"], "ccx")
        self.assertTrue(standby.own(self.done))
        cfg = load_config(self.p)
        cfg = {**cfg, "run": {**cfg.get("run", {}), "go_on": True, "keep_awake": False}}
        # Never reach the OS scheduler. Exercise both registration and a stale entry after a power cut.
        beat = SimpleNamespace(record=dict(child, state="running"))
        with mock.patch.object(standby, "may", return_value=True), mock.patch.object(standby, "load_config", return_value=cfg), \
                mock.patch.object(waitlist, "arm") as arm, mock.patch.object(waitlist, "clear"):
            watch = standby.Watch(self.p, beat)
            beat.record = child
            watch.end()
            arm.assert_not_called()
        ledger.write_record(self.p.runs / turn["run"], dict(child, state="interrupted", kind="interrupted", ok=False))
        with mock.patch.object(waitlist, "listed", return_value={turn["run"]: {"cut": time.time()}}):
            due, never = standby.due(self.p, cfg, lambda _: nullcontext())
        self.assertFalse(due)
        self.assertIn(turn["run"], never)
        self.assertFalse(standby.own(child))
        self.assertEqual(len(self.calls()), 2)

    def test_model_replacement_cannot_start_a_new_session(self):
        self.without_waiter("stay in this conversation")
        self.write(self.done)
        out = self.j("resume", self.rid, "--drain-follow-ups", code=2,
                     env={"FAKE_UNSUPPORTED": self.done["model"]})
        self.assertEqual(out["follow_ups"][0]["status"], "blocked")
        self.assertEqual([c["argv"][1:3] for c in self.calls()[1:]], [["resume", self.done["session_id"]]])

    def test_no_grant_or_changed_check_deferred(self):
        for flag in ("--grant", "--check", "--user-task-file"):
            self.j("resume", self.rid, "go", "--when-done", flag, "unused", code=3)
        self.assertFalse(queue.follow_ups(self.p)["items"])
        self.assertEqual(len(self.calls()), 1)
