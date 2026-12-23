"""#1681: a run held (or stopped) just before its first attempt has reached no sub-agent. The next resume of that
session passes its words on, its receipt does not speak of an answer, and it costs a queue piece no try."""
import json
import os
from unittest import mock

from ccx import delegate, gitconfig, ledger, queue as wq, receipt
from ccx.commands import workqueue
from ccx.config import Paths, load_config
from test_git_config_hold_1656 import Held as _Held, by_somebody_else


class TestHeldFirst(_Held):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        self.f, self.text = by_somebody_else(self.env, self.hub, self.work)
        self.first = self.start(brief="write the parser")

    def start(self, held=False, **kw):
        """One run in this process; `held`: somebody else's hold comes just before its first attempt."""
        real = gitconfig.settle

        def settle(*a, **k):
            if held:
                self.f.write_text(self.text, encoding="utf-8")
            return real(*a, **k)
        req = delegate.Request(**{"to": "codex", "cwd": self.work, "mode": "write", "caller": "user", "review": "off", **kw})
        with mock.patch.dict(os.environ, self.env), mock.patch.object(gitconfig, "settle", settle):
            rec = delegate.run(req, self.p)
        self.f.unlink(missing_ok=True)                          # a person looked
        if held:
            self.assertEqual((rec["attempts"], rec["kind"], rec["git_held"]), ([], "env", ["core.hookspath"]))
        return rec

    def sent(self):
        return [c["prompt"] for c in self.calls() if c["agent"] == "codex"]

    def resume(self, rec, words, **kw):
        return self.start(brief=words, resume_run=rec["run_id"], **kw)

    def test_the_words_reach_the_session_with_the_next_resume(self):
        one = self.resume(self.first, "FIRST WISH: name it parse", held=True)
        two = self.resume(one, "SECOND WISH: add a test", held=True)
        self.assertEqual(len(self.sent()), 1)
        last = self.resume(two, "go on")
        self.assertEqual(last["session_id"], self.first["session_id"])
        text = self.sent()[-1]
        at = [text.index(x) for x in ("so you have not seen it yet", "FIRST WISH", "SECOND WISH", "Asked now", "go on")]
        self.assertEqual(at, sorted(at), text)
        self.resume(last, "and now the docs")
        self.assertNotIn("WISH", self.sent()[-1])                          # told once
        self.assertNotIn("Asked earlier", self.sent()[-1])

    def test_words_that_say_it_again_are_sent_once(self):
        one = self.resume(self.first, "name it parse", held=True)
        self.resume(one, "Please name it parse, thanks")
        self.assertEqual(self.sent()[-1].count("name it parse"), 1)
        self.assertNotIn("Asked earlier", self.sent()[-1])

    def test_a_new_task_for_an_old_session_that_never_started(self):
        one = self.resume(self.first, "NEW TASK: write the docs", continued=True, held=True)
        self.resume(one, "go on")
        self.assertIn("NEW TASK: write the docs", self.sent()[-1])

    def test_a_program_that_did_not_start_heard_nothing_either(self):
        rec = self.resume(self.first, "FIRST WISH", held=True)
        rec["attempts"] = [{"error": "could not start codex (ccx launch failed): [Errno 2] x"}]
        self.assertTrue(ledger.never_sent(rec))
        rec["attempts"].append({"error": "timeout"})
        self.assertFalse(ledger.never_sent(rec))
        self.assertFalse(ledger.never_sent({"attempts": [], "current": {"n": 0}}))          # killed while at work

    def test_stopped_before_the_first_attempt(self):
        real = ledger.new_run_id

        def stopped(p, *a, **k):
            rid = real(p, *a, **k)
            (p.runs / rid).mkdir(parents=True, exist_ok=True)
            (p.runs / rid / "stop.request").write_text("x", encoding="utf-8")
            return rid
        with mock.patch.object(ledger, "new_run_id", stopped):
            one = self.resume(self.first, "FIRST WISH")
        self.assertEqual((one["attempts"], one["kind"]), ([], "user_stopped"))
        self.resume(one, "go on")
        self.assertIn("FIRST WISH", self.sent()[-1])

    def test_the_receipt_does_not_speak_of_an_answer(self):
        one = self.resume(self.first, "FIRST WISH", held=True)
        hint = receipt.compact(one, load_config(self.p))["hint"]
        self.assertIn("no sub-agent was started", hint)
        self.assertIn(f"`ccx resume {one['run_id']}` starts it", hint)
        self.assertNotIn("answer is in the summary", hint)

    def test_the_queue_counts_no_failure(self):
        i = wq.add(self.work, "one", "change one", to="codex", mode="read", minutes=5)["id"]
        real = gitconfig.settle

        def settle(*a, **k):
            self.f.write_text(self.text, encoding="utf-8")
            return real(*a, **k)
        got = {}
        with mock.patch.dict(os.environ, self.env), mock.patch.object(gitconfig, "settle", settle):
            row = workqueue._one(wq.load(self.work)["items"][i], self.work, "claude", self.p, load_config(self.p), got=got)
        self.assertIn("ccx held --kind git --ok", row["skipped"])
        self.assertEqual(got["stop"]["stopped"], "held")
        it = wq.load(self.work)["items"][i]
        self.assertEqual((it["status"], it.get("failures") or 0, it.get("run"), it["live"]), ("todo", 0, None, None))
        self.f.unlink()
        out = json.loads(self.ccx("q", "run", "--max", "1", "--from", "claude").stdout)
        self.assertEqual([x["status"] for x in out["results"]], ["done"], out)

    def test_a_held_fix_round_keeps_the_work_before_it(self):
        """The piece was built and reviewed; only the round that should fix the review's findings was held."""
        i = wq.add(self.work, "one", "change one", to="codex", mode="write", minutes=5)["id"]
        real, looks = gitconfig.settle, []

        def settle(before, cwd, run_id, record, *a, **k):
            if record.get("review_round"):
                looks.append(run_id)
                self.f.write_text(self.text, encoding="utf-8")
            return real(before, cwd, run_id, record, *a, **k)
        env = {**self.env, "FAKE_TOUCH": "1", "FAKE_REVIEW": "issues,pass"}
        got = {}
        with mock.patch.dict(os.environ, env), mock.patch.object(gitconfig, "settle", settle):
            workqueue._one(wq.load(self.work)["items"][i], self.work, "claude", self.p, load_config(self.p), got=got)
        assert looks, "no fix round began"
        rec, it = got["rec"], wq.load(self.work)["items"][i]
        self.assertEqual((rec["attempts"], bool(rec["git_held"]), rec["run_id"]), ([], True, looks[-1]))
        self.assertEqual((it["run"], it["cost_usd"] > 0), (rec["run_id"], True), it)
        self.assertNotIn("no sub-agent was started", receipt.compact(rec, load_config(self.p))["hint"])
