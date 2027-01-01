"""Work on a piece of a list that `ccx q run` did not start itself (`ccx resume`, `ccx run --after`, a late review) has the
list's money: it does not begin once that is used up, its cost is counted there once, and a part of a split piece keeps its
share (ccx/piececost.py). Fake CLIs only."""
import json
import os
import time
from unittest import mock

from ccx import cli, hookbudget, jobcost, ledger, mcp_jobs, owed, piececost, queuecopy, recover
from ccx import queue as wq
from ccx.commands import delegation
from ccx.config import load_config
from ccx.receipt import _spent
from ccx.request import Request
from test_late_review import ONE, TWO, Late as _Late


class _Piece(_Late):
    late = False

    def setUp(self):
        super().setUp()
        self.conf()

    def conf(self, more="", mode="off"):
        (self.hub / "ccx" / "tiers.toml").write_text(f'[review]\nlate = {str(self.late).lower()}\nmode = "{mode}"\n{more}', encoding="utf-8")

    def q(self, *args, code=0):
        r = self.ccx("q", "--cwd", str(self.repo), *args)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r.stdout

    def piece(self, *more):
        self.id = json.loads(self.q("add", "one", "--brief", "write one.py", "--minutes", "5", "--mode", "write", "--to", "claude", *more))["id"]
        return self.id

    def it(self, i=None):
        return wq.load(self.repo)["items"][i or self.id]

    def spent(self):
        return wq.spent(wq.load(self.repo))

    def all_cost(self):
        """What every AI that ran here cost, once each."""
        runs = [ledger.look_record(d / "run.json")[0] for d in self.p.runs.iterdir()]
        return sum(a.get("ae_usd") or 0 for r in runs if r for a in ledger.attempts_of(r))

    def ran(self):
        """The piece is done once by `ccx q run`; the run."""
        self.steps("claude", {"files": {"one.py": ONE}})
        self.q("run")
        rec = self.rec(self.it()["run"])
        self.assertGreater(_spent(rec), 0)
        self.assertAlmostEqual(self.spent(), self.all_cost(), 6)
        return rec

    def resume(self, rid, *args, code=0):
        """It goes on, and changes something: a new file, when nothing is planned."""
        if not code and not list(self.plan.glob("claude.*.json")):
            self.steps("claude", {"files": {f"more{self.count()}.py": TWO}})
        r = self.ccx("resume", rid, "go on", "--review", "off", *args)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r

    def after(self, rid, *args, code=0):
        r = self.ccx("run", "--from", "claude", "--after", rid, "--to", "codex", "--mode", "write", "--review", "off", *args, "go on")
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r

    def count(self):
        return len(list(self.p.runs.iterdir()))

    def went_on(self, rec, name, cost, **more):
        """Another run with this record's work, written down and not yet in the ledger."""
        d = self.p.runs / name
        d.mkdir()
        got = {**{k: v for k, v in rec.items() if k not in ("queue_run", "parent_run", "queue_dispatch_id", "attempts", "review", "label", "finished_at")},
               "run_id": d.name, "ts": time.time(), "attempts": [{**ledger.attempts_of(rec)[-1], "ae_usd": cost}], **more}
        ledger.write_record(d, got)
        return got


class TestGoingOnWithAPieceByHand(_Piece):
    def test_its_cost_is_counted_in_the_list_once(self):
        self.piece()
        rec = self.ran()
        before = self.spent()
        self.steps("claude", {"files": {"two.py": TWO}})
        out = json.loads(self.resume(rec["run_id"]).stdout)
        self.assertGreater(self.spent(), before)
        self.assertAlmostEqual(self.spent(), self.all_cost(), 6)
        json.loads(self.after(out["run_id"]).stdout)                   # from a run that went on itself
        self.assertAlmostEqual(self.spent(), self.all_cost(), 6)

    def test_nothing_begins_when_the_budget_of_the_list_is_used_up(self):
        self.piece()
        rec = self.ran()
        self.q("budget", str(round(self.spent() / 2, 6)))
        n = self.count()
        for went in (self.resume(rec["run_id"], code=3), self.after(rec["run_id"], code=3), self.resume(rec["run_id"], "--max-usd", "50", code=3)):
            said = went.stdout + went.stderr
            self.assertIn("the budget of the list", said)
            self.assertIn("budget N", said)
        self.assertEqual(self.count(), n)
        self.q("budget", "50")
        self.steps("claude", {"files": {"two.py": TWO}})
        self.resume(rec["run_id"])
        self.assertEqual(self.count(), n + 1)

    def test_a_piece_with_a_budget_of_its_own(self):
        self.piece()
        rec = self.ran()
        wq.update(self.repo, self.id, budget_usd=self.it()["cost_usd"] / 2)
        said = self.resume(rec["run_id"], code=3).stdout
        self.assertIn("the budget of the piece", said)
        self.assertNotIn("budget N", said)

    def test_a_list_without_a_budget_and_a_run_of_no_list_go_on_as_before(self):
        self.piece()
        rec = self.ran()
        self.resume(rec["run_id"])
        self.steps("claude", {"files": {"alone.py": ONE}})
        alone, _ = self.write("--no-worktree", "--review", "off", to="claude")
        before = self.spent()
        self.q("budget", str(round(before / 2, 6)))
        self.resume(alone["run_id"])
        self.assertEqual(self.spent(), before)

    def test_a_new_task_in_its_conversation_is_no_work_on_the_piece(self):
        self.piece()
        rec = self.ran()
        new = {**{k: v for k, v in rec.items() if k not in ("label", "parent_run", "queue_run")}, "run_id": "20270101-000000-claude-bbbbbb",
               "resumed_from": rec["run_id"], "resume_chain": 1}
        with mock.patch.dict(os.environ, self.env):
            self.assertEqual([it["id"] for _, _, it in piececost.pieces_of(self.p, new)], [self.id])
            self.assertEqual(list(piececost.pieces_of(self.p, {**new, "continued": True})), [])
            self.assertEqual(list(piececost.pieces_of(self.p, {**new, "resume_chain": 0})), [], "a message answered there")
            told = self.went_on(rec, "20270101-000000-claude-dddddd", 0.25, resumed_from=rec["run_id"], resume_chain=0, label=rec["label"])
            again = {**told, "run_id": "20270101-000000-claude-eeeeee", "resumed_from": told["run_id"], "resume_chain": 1}
            self.assertEqual(list(piececost.pieces_of(self.p, again)), [], "what went on from that answer")

    def test_one_that_took_over_the_conversation_is_work_on_the_piece(self):
        """`ccx run --carry-on`: no run it is resumed from, only the conversation (delegate.carried_on names the run in it)."""
        self.piece()
        rec = self.ran()
        before = self.spent()
        got = self.went_on(rec, "20270101-000000-claude-aaaaaa", 0.25, resumed_from=None,
                           route={"carried_on": {"session": rec["session_id"], "run": rec["run_id"]}})
        with mock.patch.dict(os.environ, self.env):
            piececost.count_apart(got)
        self.assertAlmostEqual(self.spent(), before + 0.25, 6)
        self.q("budget", str(round(before / 2, 6)))
        self.assertIn("the budget of the list", self.resume(got["run_id"], code=3).stdout)

    def test_one_that_is_owed_its_row_is_counted_with_it_and_once(self):
        self.piece()
        rec = self.ran()
        before = self.spent()
        got = self.went_on(rec, "20270101-000000-claude-aaaaaa", 0.25, resumed_from=rec["run_id"], resume_chain=1)
        with mock.patch.dict(os.environ, self.env):
            for _ in range(2):                              # the ccx that did it was gone before the row, or just after the sum
                recover._owed_row(self.p, got)
                self.assertAlmostEqual(self.spent(), before + 0.25, 6)

    def test_a_session_hook_leaves_it_to_the_next_command(self):
        self.piece()
        rec = self.ran()
        before = self.spent()
        got = self.went_on(rec, "20270101-000000-claude-aaaaaa", 0.25, resumed_from=rec["run_id"], resume_chain=1)
        rows = len(ledger.rows(self.p))
        with mock.patch.dict(os.environ, self.env):
            with mock.patch.object(hookbudget, "in_hook", return_value=True):
                self.assertFalse(recover._guarded(recover._owed_row, self.p, got))
            self.assertEqual((self.spent(), len(ledger.rows(self.p))), (before, rows))

    def test_a_piece_of_a_list_begun_anew_is_another_one(self):
        self.piece()
        rec = self.ran()
        with mock.patch.dict(os.environ, self.env):
            self.assertEqual(len(list(piececost.pieces_of(self.p, rec))), 1)
        ledger.write_record(self.p.runs / rec["run_id"], {**rec, "ts": self.it()["added"] - 3600})       # of the list that was here before
        before = self.spent()
        out = json.loads(self.resume(rec["run_id"]).stdout)             # it keeps the label of the old piece
        self.q("budget", str(round(before / 2, 6)))
        self.resume(out["run_id"])
        self.assertEqual(self.spent(), before)

    def test_a_run_that_was_only_accepted_into_a_list_is_not_its_work(self):
        self.piece()
        self.ran()
        self.steps("claude", {"files": {"alone.py": ONE}})
        alone, rec = self.write("--worktree", "--review", "off", to="claude")
        wq.update(self.repo, self.id, adopted=True, run=alone["run_id"])
        self.q("budget", str(round(self.spent() / 2, 6)))
        before = self.spent()
        self.resume(alone["run_id"])
        self.assertEqual(self.spent(), before)

    def test_the_list_itself_counts_once_also_with_a_try_again(self):
        self.piece()
        self.ran()
        wq.update(self.repo, self.id, status="failed", failures=1)
        self.steps("claude", {"files": {"two.py": TWO}})
        self.q("run", "--retry", self.id, "--force", "--reason", "again")
        self.assertEqual(self.count(), 2)
        self.assertAlmostEqual(self.spent(), self.all_cost(), 6)

    def test_a_fix_round_of_a_run_that_went_on_is_counted_once(self):
        self.piece()
        rec = self.ran()
        self.steps("claude", {"files": {"two.py": "two = 2\n"}}, {"files": {"two.py": TWO}})
        self.says("codex", "issues", "pass")
        r = self.ccx("resume", rec["run_id"], "go on", "--review", "on")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(self.reviews()), 2)
        self.assertAlmostEqual(self.spent(), self.all_cost(), 6)

    def test_a_fix_round_of_the_list_is_counted_once(self):
        self.conf(mode="on")
        self.piece()
        self.says("codex", "issues", "pass")
        self.steps("claude", {"files": {"one.py": "one = 1\n"}}, {"files": {"one.py": ONE}})
        self.q("run")
        self.assertEqual(len(self.reviews()), 2)
        self.assertAlmostEqual(self.spent(), self.all_cost(), 6)

    def test_one_whose_ccx_was_killed_is_counted_when_it_is_closed(self):
        self.piece()
        rec = self.ran()
        before = self.spent()
        d = self.p.runs / "20270101-000000-claude-aaaaaa"
        d.mkdir()
        dead = {**{k: v for k, v in rec.items() if k not in ("queue_run", "parent_run", "attempts", "review", "finished_at")}, "run_id": d.name, "state": "running",
                "resumed_from": rec["run_id"], "resume_chain": 1, "attempts": [{**ledger.attempts_of(rec)[-1], "ae_usd": 0.25}]}
        ledger.write_record(d, dead)
        with mock.patch.dict(os.environ, self.env):
            recover.close_dead(self.p, d.name, "interrupted", "interrupted", "gone", "test")
        self.assertAlmostEqual(self.spent(), before + 0.25, 6)


class TestAPartOfASplitPiece(_Piece):
    def parts(self, whole, *more):
        self.conf(f"[run]\nmax_usd = {whole}\n")
        self.piece()
        i, root = self.id, self.repo
        self.a, self.b = wq.add_split(root, wq.load(root)["items"][i], [{"title": x, "brief": f"write {x}.py", "deps": [], "files": [f"{x}.py"]}
                                                                        for x in ("one", "two")])
        self.steps("claude", {"files": {"one.py": ONE}}, {"files": {"two.py": TWO}})
        self.q("run", *more)

    def test_it_keeps_its_share_when_it_goes_on(self):
        self.parts(1.0)
        got = self.it(self.a)
        self.assertTrue(got["run"], got)
        others = self.it(self.b)["cost_usd"]
        rec = json.loads(self.resume(got["run"]).stdout)
        now = self.rec(rec["run_id"])
        self.assertLessEqual(now["max_usd_cap"], 1.0 - others + 1e-9)
        self.assertAlmostEqual(self.spent(), self.all_cost(), 6)

    def test_it_does_not_begin_when_the_others_used_up_the_rest(self):
        self.parts(1.0)
        wq.update(self.repo, self.b, cost_usd=1.0)
        n = self.count()
        said = self.resume(self.it(self.a)["run"], code=3).stdout
        self.assertIn("nothing was started", said.lower())
        self.assertEqual(self.count(), n)
        self.resume(self.it(self.a)["run"], "--max-usd", "3")          # a person's own cap for this work holds
        self.assertEqual(self.count(), n + 1)

    def asked(self, rid, **caps):
        """What a run that goes on with this one may cost; what the person is asked about."""
        req = Request(to="", brief="", **caps)
        with mock.patch.dict(os.environ, self.env), mock.patch.object(jobcost, "_tell") as tell:
            jobcost.take_over(self.p, req, self.rec(rid))
        return req.max_usd, tell.call_args[0][3]

    def test_the_cap_of_a_connection_still_holds(self):
        self.parts(0)                                                  # no cap here
        rid = self.it(self.a)["run"]
        self.assertEqual(self.asked(rid, max_usd=2.0, usual_cap=True)[0], 2.0)
        self.conf("[run]\nmax_usd = 8\n")
        self.assertEqual(self.asked(rid, max_usd=2.0, usual_cap=True)[0], 2.0)
        wq.update(self.repo, self.b, cost_usd=7.0)
        self.assertAlmostEqual(self.asked(rid, max_usd=2.0, usual_cap=True)[0], 1.0, 2)

    def test_its_share_of_a_cap_typed_for_the_list_is_the_one_of_now(self):
        self.parts(0, "--max-usd", "1")
        got, other = self.it(self.a), self.it(self.b)
        self.assertLessEqual(self.rec(got["run"])["max_usd_cap"], 0.5)
        self.assertAlmostEqual(self.asked(got["run"])[0], 1.0 - other["cost_usd"], 6)

    def test_no_limit_typed_for_the_list_is_none_for_a_part(self):
        self.parts(1.0, "--max-usd", "0")
        rid = self.it(self.a)["run"]
        self.assertIsNone(self.asked(rid)[0])
        req = Request(to="", brief="")
        with mock.patch.dict(os.environ, self.env):
            jobcost.later(self.p, req, self.rec(rid), self.rec(rid))
        self.assertIsNone(req.max_usd)
        self.resume(rid)

    def connection(self, rid, own=None):
        """What an MCP connection whose entry says `own` passes for going on with this run, taken over as that command does."""
        jobs = mcp_jobs.Jobs.__new__(mcp_jobs.Jobs)
        jobs.p, jobs._max_usd, jobs._started_here = self.p, own, lambda run: False
        with mock.patch.dict(os.environ, self.env), mock.patch.object(delegation.lead, "by_connection", return_value=True):
            args = jobs._limits(self.rec(rid))
            a = cli.build_parser().parse_args(["resume", rid, "go on", *args])
            return self.asked(rid, **{k: v for k, v in delegation.caps(a, load_config(self.p)).items() if v is not None})

    def test_a_connection_goes_on_with_what_the_part_may_cost_now(self):
        """No question of a raised cap: it asks for no more than there is."""
        self.parts(0, "--max-usd", "1")
        rid = self.it(self.a)["run"]
        for own, spent, cap in ((None, 0.3, 0.7), (None, 0.9, 0.1), (5, 0.3, 0.7), (5, 0.9, 0.1), (0.05, 0.3, 0.05)):
            with self.subTest(own=own, spent=spent):
                wq.update(self.repo, self.b, cost_usd=spent)
                got, raised = self.connection(rid, own)
                self.assertAlmostEqual(got, cap, 6)
                self.assertEqual(raised, [])

    def on(self, prev, name, own):
        """That connection's run, written down: what it was held to, as `ccx` records it. (its id, its cap)"""
        cap, raised = self.connection(prev, own)
        self.assertEqual(raised, [])
        rec = self.rec(prev)
        self.went_on(rec, name, 0.01, resumed_from=prev, resume_chain=1, label=rec["label"], max_usd_cap=cap, usual_cap=True,
                     caps_given=["max_usd"], caps_named=["max_usd"] if own else [])
        return name, cap

    def test_a_connection_goes_on_twice_and_the_share_has_grown(self):
        self.parts(0, "--max-usd", "1")
        rid = self.it(self.a)["run"]
        for own in (None, 5):
            with self.subTest(own=own):
                wq.update(self.repo, self.b, cost_usd=0.45)
                first, cap = self.on(rid, f"20270101-00000{own or 0}-claude-aaaaaa", own)
                self.assertAlmostEqual(cap, 0.55, 6)
                wq.update(self.repo, self.b, cost_usd=0.2)
                self.assertAlmostEqual(self.connection(first, own)[0], 0.8, 6)
                self.assertEqual(self.connection(first, own)[1], [])
                self.assertAlmostEqual(self.asked(first)[0], 0.8, 6)                # and a plain resume after it

    def test_the_review_of_a_connections_run_is_held_by_what_the_connection_allowed(self):
        self.parts(0, "--max-usd", "5")
        first, cap = self.on(self.it(self.a)["run"], "20270101-000009-claude-cccccc", 0.5)
        self.assertEqual(cap, 0.5)
        rec, req = self.rec(first), Request(to="", brief="", max_usd=0.5)
        with mock.patch.dict(os.environ, self.env):
            jobcost.later(self.p, req, rec, rec)
        self.assertEqual(req.max_usd, 0.5)

    def given(self, rid, **named):
        """Is the cap of a run that goes on with this one somebody's own, for the day's money (daymoney.start)?"""
        req = Request(to="", brief="", **named)
        with mock.patch.dict(os.environ, self.env):
            jobcost.take_over(self.p, req, self.rec(rid))
        return "max_usd" in req.caps_given and not req.usual_cap

    def test_a_share_is_no_cap_that_somebody_named(self):
        self.parts(1.0)
        rid = self.it(self.a)["run"]
        self.assertFalse(self.given(rid))
        named = json.loads(self.resume(rid, "--max-usd", "3").stdout)["run_id"]
        self.assertTrue(self.given(named))

    def test_runs_that_cannot_be_read_leave_the_cap_a_person_named(self):
        self.parts(1.0)
        rid = json.loads(self.resume(self.it(self.a)["run"], "--max-usd", "0.1").stdout)["run_id"]
        with mock.patch.object(jobcost, "runs", side_effect=TypeError("a damaged row")):
            try:
                self.assertEqual(self.asked(rid)[0], 0.1)
            except jobcost.JobSpent as e:
                self.assertEqual(e.hit["cap"], 0.1)

    def test_a_cap_that_a_person_named_outlives_a_connection(self):
        self.parts(1.0)
        wq.update(self.repo, self.b, cost_usd=1.0)
        rid = json.loads(self.resume(self.it(self.a)["run"], "--max-usd", "3").stdout)["run_id"]
        for own, cap in ((5, 3), (2, 2), (None, 1.0)):                  # without an entry of its own: the usual cap, as for any job
            with self.subTest(own=own):
                first, got = self.on(rid, f"20270101-00000{own or 0}-claude-bbbbbb", own)
                self.assertEqual(got, cap)
                self.assertEqual(self.connection(first, own), (cap, []))
                self.assertEqual(self.asked(first)[0], 3)

    def test_a_connection_and_the_share_of_the_usual_cap(self):
        self.parts(8)
        wq.update(self.repo, self.b, cost_usd=7.0)
        for own, cap in ((None, 1.0), (2, 1.0), (0.5, 0.5)):
            got, raised = self.connection(self.it(self.a)["run"], own)
            self.assertEqual((round(got, 6), raised), (cap, []), own)

    def test_a_connection_keeps_the_cap_typed_for_a_whole_piece(self):
        self.piece()
        self.steps("claude", {"files": {"one.py": ONE}})
        self.q("run", "--max-usd", "1")
        for own, cap in ((None, 1), (5, 1), (0.5, 0.5)):
            self.assertEqual(self.connection(self.it()["run"], own), (cap, []), own)

    def test_what_a_person_named_for_this_work_goes_with_it(self):
        self.parts(1.0)
        wq.update(self.repo, self.b, cost_usd=1.0)
        out = json.loads(self.resume(self.it(self.a)["run"], "--max-usd", "3").stdout)
        self.assertEqual(self.asked(out["run_id"])[0], 3)

    def test_more_than_its_share_is_a_raised_cap(self):
        self.parts(1.0)
        wq.update(self.repo, self.b, cost_usd=0.9)
        rid = self.it(self.a)["run"]
        self.assertEqual(self.asked(rid, max_usd=1.0, caps_named=("max_usd",))[1], ["--max-usd 1.0"])
        self.assertEqual(self.asked(rid, max_usd=0.05, caps_named=("max_usd",))[1], [])


class TestALateReview(_Piece):
    late = True

    def owing(self):
        self.conf(mode="on")
        self.piece()
        self.quota("codex", 1)
        self.steps("claude", {"files": {"one.py": ONE}})
        self.q("run")
        rec = self.rec(self.it()["run"])
        self.assertTrue(owed.is_owed(rec), rec.get("review"))
        self.quota("codex", 0.1)
        self.assertAlmostEqual(self.spent(), self.all_cost(), delta=5e-5)          # what a review cost is rounded
        return rec

    def test_it_waits_while_there_is_no_money_for_its_piece(self):
        rec = self.owing()
        self.q("budget", str(round(self.spent() / 2, 6)))
        self.ccx("owed", "--run", rec["run_id"])
        self.assertEqual(self.reviews(), [])
        self.assertTrue(owed.is_owed(self.rec(rec["run_id"])))
        self.q("budget", "50")
        self.pay(rec["run_id"])
        self.assertEqual(len(self.reviews()), 1)
        self.assertAlmostEqual(self.spent(), self.all_cost(), delta=5e-5)          # what a review cost is rounded

    def test_it_is_not_made_for_a_list_that_was_stopped(self):
        rec = self.owing()
        wq.set_meta(self.repo, "stopped", lambda q: "now")
        self.ccx("owed", "--run", rec["run_id"])
        self.assertEqual(self.reviews(), [])

    def test_it_is_made_as_before_when_the_list_is_gone(self):
        rec = self.owing()
        with mock.patch.dict(os.environ, self.env, clear=True):
            queuecopy.file_for(self.p, self.repo).unlink()
        self.pay(rec["run_id"])
        self.assertEqual(len(self.reviews()), 1)

    def test_the_fix_after_it_is_counted_once(self):
        rec = self.owing()
        self.says("codex", "issues", "pass")
        self.steps("claude", {"files": {"one.py": ONE + "\n"}})
        self.pay(rec["run_id"])
        self.assertAlmostEqual(self.spent(), self.all_cost(), delta=5e-5)          # what a review cost is rounded

    def test_one_of_a_piece_whose_list_was_killed_is_counted_once(self):
        rec = self.owing()
        was = self.it()["cost_usd"]
        wq.update(self.repo, self.id, status="doing", live=rec["run_id"], cost_usd=0)        # killed before it wrote this down
        self.pay(rec["run_id"])
        self.assertEqual(len(self.reviews()), 1)
        self.assertEqual(self.it()["cost_usd"], 0)
        self.q("resume")
        self.assertGreater(self.spent(), was)
        self.assertAlmostEqual(self.spent(), self.all_cost(), delta=5e-5)


del _Piece
