"""#1358, PR 3b-2: `--grant ID` on the commands that start agents from the dashboard: run, resume, q run, q resume.

A batch is agreed to once: which pieces, what each of them says, and the total the queue may have spent. What turns up
later (a new piece, a split, an answer, an edited brief, a raised limit) needs a new yes (design case 30). Real ccx,
fake agents; the person check is a fake with a fixed name: no Windows Hello, no credential."""
import contextlib
import io
import itertools
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from ccx import cli, decisions, grant_actions, grant_dispatch, grants, ledger, needsyou, ui_grants
from ccx import queue as wq
from ccx.commands import delegation, workqueue
from ccx.config import Paths
from test_queue_pipeline import QEnv

from test_grants_actions_1358 import Verifier

LEAD = ("--from", "claude")


class DispatchEnv(QEnv):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        self.here = ("--cwd", str(self.work))

    def add(self, name, **extra):
        return wq.add(self.work, name, f"inspect {name}", to="codex", mode="read", minutes=5, **extra)["id"]

    def batch(self, *extra, cmd="run", budget=10):
        if budget is not None:
            wq.set_budget(self.work, budget)
        return ["q", cmd, "--max", "1", *LEAD, *extra, *self.here]

    def op(self, argv):
        return ui_grants.op_for(self.p, ["ccx", *argv], cli.parse)

    def issue(self, argv, strength="verified", **change):
        g = grant_actions.guard(self.p)
        gid = g.draft(**{**self.op(argv), **change}, strength=strength)["id"]
        if strength == "verified":
            g.approve(gid, Verifier())
        else:
            g.record(gid, "flag:--approved")
        return gid

    def row(self, gid):
        return grants.read_rows(grants.ledger_path(self.p))[gid]

    def run_it(self, argv, gid, env=None):
        """The grant goes right behind the command words: what follows may be the brief."""
        n = 2 if argv[0] == "q" else 1
        r = self.ccx(*argv[:n], "--grant", gid, *argv[n:], env=env)
        self.assertTrue(r.stdout.strip(), r.stderr)
        return json.loads(r.stdout)

    def asked(self, name):
        return sum(f"inspect {name}" in c["prompt"] for c in self.calls())

    def refused(self, out, gid, why):
        self.assertEqual(out.get("grant"), {"id": gid, "refused": why}, out)
        self.assertIs(out.get("delegated"), False)
        self.assertTrue(out["why"])
        last = [r for r in ledger.rows(self.p) if r.get("type") == "grant_refused"][-1]
        self.assertEqual((last["grant"], last["refused"]), (gid, why))

    def in_process(self, argv, gid, patch):
        buf = io.StringIO()
        with mock.patch.dict(os.environ, self.env), contextlib.redirect_stdout(buf), patch:
            cli.main([argv[0], "--grant", gid, *argv[1:]])
        return json.loads(buf.getvalue())

    def newest(self):
        return max((self.rec(d.name) for d in self.p.runs.iterdir()), key=lambda r: r["ts"])

    def meanwhile(self, argv, gid, act, env=None):
        """Run the batch in this process; `act` happens right after its first agent has ended."""
        real, seen, buf = workqueue.run, [], io.StringIO()

        def run(*a, **k):
            rec = real(*a, **k)
            if not seen:
                seen.append(1)
                act()
            return rec
        with mock.patch.dict(os.environ, {**self.env, **(env or {})}), mock.patch.object(workqueue, "run", run), \
                contextlib.redirect_stdout(buf):
            cli.main([*argv, "--grant", gid])
        return json.loads(buf.getvalue())


class TestBatch(DispatchEnv):
    def test_other_queue_cannot_use_the_grant(self):
        self.add("alpha")
        argv = self.batch()
        gid = self.issue(argv)
        other = self.work.parent / "other"
        other.mkdir()
        wq.add(other, "alpha", "inspect alpha", to="codex", mode="read", minutes=5)
        wq.set_budget(other, 10)
        self.refused(self.run_it([*argv[:-1], str(other)], gid), gid, "mismatch")
        self.assertEqual((self.row(gid)["state"], self.calls()), ("approved", []))

    def test_a_cap_that_was_agreed_to_is_the_one_it_starts_with(self):
        for typed, extra in (("3", ()), ("1", ()), ("3", ("--retry",))):
            with self.subTest(typed, retry=bool(extra)):
                i = self.add(f"piece {typed}{len(extra)}")
                wq.update(self.work, i, max_usd=2, **({"status": "failed", "failures": 1} if extra else {}))
                argv = self.batch("--max-usd", typed, *(("--retry", i, "--force", "--reason", "again") if extra else ()))
                out = self.run_it(argv, self.issue(argv))
                self.assertEqual((wq.load(self.work)["items"][i]["max_usd"], self.asked(f"piece {typed}{len(extra)}")), (float(typed), 1), out)

    def test_no_draft_for_empty_or_spent_batch(self):
        argv = self.batch()
        with self.assertRaisesRegex(ValueError, "q add"):
            self.issue(argv)
        wq.update(self.work, self.add("alpha"), cost_usd=10)
        with self.assertRaisesRegex(ValueError, "q budget"):
            self.issue(argv)

    def test_no_draft_when_what_is_left_covers_none_of_them(self):
        wq.update(self.work, self.add("alpha"), status="done", cost_usd=8)
        self.add("beta")
        with self.assertRaisesRegex(ValueError, "does not cover what a piece usually costs"):
            self.issue(self.batch())
        self.issue(self.batch(budget=20))

    def test_no_draft_for_impossible_retry(self):
        i = self.add("alpha")
        for name, item, fields, hint in (
            ("missing", "q99", {}, "q ls"),
            ("todo", i, {}, "q ls"),
            ("rejected", i, {"status": "failed", "verdict": False}, "q ls"),
            ("question", i, {"status": "failed", "verdict": None}, "q decide"),
        ):
            with self.subTest(name):
                wq.update(self.work, i, **fields)
                if name == "question":
                    decisions.hold(self.work, i, "which?", None)
                with self.assertRaisesRegex(ValueError, hint):
                    self.issue(self.batch("--retry", item, "--force", "--reason", "again"))

    def test_no_draft_without_required_retry_options(self):
        i = self.add("alpha")
        wq.update(self.work, i, status="failed")
        with self.assertRaisesRegex(ValueError, "--force and --reason"):
            self.issue(self.batch("--retry", i))

    def test_the_page_asks_for_the_same_kind(self):
        from ccx import pagebuttons
        self.add("alpha")
        for argv in (self.batch(), self.batch(cmd="resume")):
            self.assertEqual(self.op(argv)["kind"], "spend")
        self.assertEqual(pagebuttons.person_kind(["ccx", *self.batch(cmd="resume")]), "spend")

    def test_the_person_sees_the_pieces_and_the_limit(self):
        ids = [self.add("alpha"), self.add("beta")]
        argv = self.batch()
        draft = grant_actions.guard(self.p).draft(**self.op(argv), strength="verified")
        target = self.row(draft["id"])["target"]
        self.assertEqual(list(target["pieces"]), ids)
        self.assertEqual((target["budget_usd"], target["spent_usd"]), (10, 0))
        for word in ("alpha", "beta", "codex"):
            self.assertIn(word, draft["summary"])

    def test_runs_the_agreed_batch_once(self):
        for name in ("alpha", "beta"):
            self.add(name)
        argv = self.batch()
        gid = self.issue(argv)
        out = self.run_it(argv, gid)
        self.assertEqual([x["status"] for x in out["results"]], ["done", "done"], out)
        self.assertEqual([self.rec(d.name)["started_by"].get("grant") for d in self.p.runs.iterdir()], [gid, gid])
        self.add("gamma")
        lanes = self.batch("--lanes", "1")
        gid2 = self.issue(lanes)
        self.run_it(lanes, gid2)
        self.assertEqual(self.newest()["started_by"].get("grant"), gid2)
        self.assertEqual(self.row(gid)["state"], "done")
        self.refused(self.run_it(argv, gid), gid, "used")
        self.assertEqual((self.asked("alpha"), self.asked("beta")), (1, 1))

    def test_a_batch_without_a_total_limit_cannot_be_agreed_to(self):
        self.add("alpha")
        with self.assertRaisesRegex(ValueError, "q budget"):
            self.issue(self.batch(budget=None))

    def test_only_verified_grants_for_this_command(self):
        self.add("alpha")
        argv = self.batch()
        weak = self.issue(argv, strength="recorded")
        self.refused(self.run_it(argv, weak), weak, "too_weak")
        once = self.issue([*argv[:2], "--once", *argv[2:]])
        self.refused(self.run_it(argv, once), once, "mismatch")
        self.assertEqual(self.row(once)["state"], "approved")
        g = grants.cli_guard(self.p)
        old = g.draft(kind="cli_dispatch", project=str(self.work), executor="q run", payload={},
                      strength="recorded")["id"]
        g.record(old, "flag:--approved")
        self.refused(self.run_it(argv, old), old, "mismatch")
        self.assertEqual(self.calls(), [])

    def test_changed_before_it_starts(self):
        changes = {"a new piece": lambda i: self.add("late"),
                   "another brief": lambda i: wq.update(self.work, i, brief="inspect everything"),
                   "another worker": lambda i: wq.update(self.work, i, to="claude"),
                   "a writer now": lambda i: wq.update(self.work, i, mode="write"),
                   "another check": lambda i: wq.update(self.work, i, check="python -c 1"),
                   "a field of a later ccx": lambda i: wq.update(self.work, i, something_new="x"),
                   "a higher limit": lambda i: wq.set_budget(self.work, 99)}
        for what, change in changes.items():
            with self.subTest(what):
                i = self.add(what)
                argv = self.batch()
                gid = self.issue(argv)
                change(i)
                self.refused(self.run_it(argv, gid), gid, "changed")
                self.refused(self.run_it(argv, gid), gid, "not_approved")
        self.assertEqual(self.calls(), [])

    def test_another_batch_is_running(self):
        self.add("alpha")
        argv = self.batch()
        gid = self.issue(argv)
        self.assertIsNone(workqueue._claim(self.work, "q-other"))
        try:
            self.assertIn("another `ccx q run`", json.dumps(self.run_it(argv, gid)))
        finally:
            workqueue._release(self.work)
        self.assertEqual((self.row(gid)["state"], self.calls()), ("approved", []))
        self.assertEqual(self.run_it(argv, gid)["results"][0]["status"], "done")

    def test_the_queue_launch_line_is_not_part_of_the_grant(self):
        self.add("alpha")
        for cmd in ("run", "resume"):
            line = self.batch(cmd=cmd)
            expected = grant_dispatch.operation(self.p, cli.parse(line))
            for flag in ("--bg", "--b"):
                with self.subTest(cmd=cmd, flag=flag):
                    launch = cli.parse([*line, flag, "--grant", "example"])
                    self.assertEqual(grant_dispatch.operation(self.p, launch), expected)
                    other = cli.parse([*line, flag, "--grant", "example", "--once"])
                    self.assertNotEqual(grant_dispatch.operation(self.p, other), expected)

    def test_in_the_background(self):
        self.add("alpha")
        argv = self.batch("--bg")
        gid = self.issue([x for x in argv if x != "--bg"])
        self.assertEqual(self.run_it(argv, gid).get("state"), "started")
        end = time.time() + 90
        while time.time() < end and not (self.row(gid)["state"] == "done" and workqueue.runner(self.work) is None
                                         and self.asked("alpha")):
            time.sleep(0.5)
        self.assertEqual((self.row(gid)["state"], self.asked("alpha")), ("done", 1))
        self.add("beta")
        self.refused(self.run_it(argv, gid), gid, "used")          # in the foreground: nothing is started
        self.assertEqual(self.asked("beta"), 0)

    def test_without_a_grant_nothing_is_frozen(self):
        self.add("alpha")
        argv = self.batch(budget=None)
        out = json.loads(self.ccx(*argv).stdout)
        self.assertEqual(out["results"][0]["status"], "done")
        self.assertFalse(grants.ledger_path(self.p).exists())


class TestWhileItRuns(DispatchEnv):
    """Case 30: each piece is looked at again, under the queue lock, right before it starts."""
    def test_changed_blocked_piece_is_unblocked_but_needs_approval(self):
        first = self.add("alpha")
        second = self.add("beta", deps=[first])
        wq.update(self.work, second, status="dep_blocked", blocked_by=[first])
        argv = self.batch()

        def changed():
            wq.update(self.work, second, status="dep_blocked", blocked_by=[first], brief="changed")

        out = self.meanwhile(argv, self.issue(argv), changed)
        self.assertEqual(wq.load(self.work)["items"][second]["status"], "todo")
        self.assertEqual(out["needs_approval"], [second])
        self.assertEqual(len(self.calls()), 1)

    def test_question_or_lost_lock_at_start_needs_no_approval(self):
        for reason, lanes in itertools.product(("waiting for an answer", "queue lock"), ((), ("--lanes", "1"))):
            with self.subTest(reason, lanes=lanes):
                i = self.add(reason)
                argv = self.batch(*lanes)
                gid, real = self.issue(argv), wq.update

                def late(root, item_id, *, starting=False, **fields):
                    if starting:
                        if reason == "queue lock":
                            with mock.patch.object(wq, "_lock", return_value=contextlib.nullcontext(lambda: False)):
                                return real(root, item_id, starting=True, **fields)
                        decisions.hold(root, item_id, "which?", None)
                    return real(root, item_id, starting=starting, **fields)

                buf = io.StringIO()
                with mock.patch.dict(os.environ, self.env), mock.patch.object(wq, "update", late), \
                        contextlib.redirect_stdout(buf):
                    cli.main([*argv, "--grant", gid])
                out = json.loads(buf.getvalue())
                skipped = out["results"][0]["skipped"]
                self.assertIn(reason, skipped)
                if reason == "queue lock":
                    self.assertIn("again", skipped)
                self.assertFalse(out.get("needs_approval"), out)
                self.assertEqual(wq.load(self.work)["items"][i]["status"], "todo")
                self.assertEqual((self.calls(), list(self.p.runs.glob("*"))), ([], []))
                wq.update(self.work, i, status="done")                      # out of the way for the next round

    def test_a_piece_added_meanwhile_waits_for_a_new_yes(self):
        for lanes in ((), ("--lanes", "1")):
            with self.subTest(lanes):
                name = f"first{len(lanes)}"
                self.add(name)
                argv = self.batch(*lanes)
                out = self.meanwhile(argv, self.issue(argv), lambda: self.add(f"late{len(lanes)}"))
                self.assertEqual((self.asked(name), self.asked(f"late{len(lanes)}")), (1, 0))
                late = list(self.items())[-1]
                self.assertEqual(self.items()[late]["status"], "todo")
                self.assertEqual(out["needs_approval"], [late])
                wq.update(self.work, late, status="done")                   # out of the way for the second round

    def test_a_piece_changed_meanwhile_waits_for_a_new_yes(self):
        for lanes in ((), ("--lanes", "1")):
            with self.subTest(lanes):
                n = len(lanes)
                self.add(f"first{n}")
                second = self.add(f"second{n}")
                argv = self.batch(*lanes)
                out = self.meanwhile(argv, self.issue(argv),
                                     lambda: wq.update(self.work, second, brief="inspect something else"))
                self.assertEqual(len([c for c in self.calls() if "something else" in c["prompt"]]), 0)
                self.assertEqual(self.items()[second]["status"], "todo")
                self.assertIn(second, out["needs_approval"])
                wq.update(self.work, second, status="done")

    def test_a_piece_changed_at_the_last_moment(self):
        """Between picking it and writing that it starts."""
        one = self.add("alpha")
        argv = self.batch()
        gid, real = self.issue(argv), wq.update

        def late(root, item_id, *, starting=False, **fields):
            if starting:
                real(root, item_id, brief="inspect something else")
            return real(root, item_id, starting=starting, **fields)
        buf = io.StringIO()
        with mock.patch.dict(os.environ, self.env), mock.patch.object(wq, "update", late), \
                contextlib.redirect_stdout(buf):
            cli.main([*argv, "--grant", gid])
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.items()[one]["status"], "todo")
        self.assertFalse(self.items()[one].get("live"))
        self.assertIn(one, json.loads(buf.getvalue())["needs_approval"])

    def test_the_parts_of_a_split_wait_for_a_new_yes(self):
        wq.add(self.work, "big", "BIG job", to="claude", mode="read", minutes=30)
        argv = self.batch()
        parts = json.dumps([{"title": "one", "brief": "inspect part one"}, {"title": "two", "brief": "inspect part two"}])
        out = self.run_it(argv, self.issue(argv), env={"FAKE_SPLIT_IF": "BIG", "FAKE_NEXT_STEP": parts})
        kids = out["results"][0]["split_into"]
        self.assertEqual(len(kids), 2)
        self.assertEqual(out["needs_approval"], kids)
        self.assertEqual((self.asked("part one"), self.asked("part two")), (0, 0))

    def test_what_waits_on_an_agreed_piece_runs(self):
        a = self.add("alpha")
        self.add("beta", deps=[a])
        argv = self.batch()
        out = self.run_it(argv, self.issue(argv))
        self.assertEqual((self.asked("alpha"), self.asked("beta")), (1, 1), out)
        self.assertFalse(out.get("needs_approval"))

    def test_the_limit_is_the_one_agreed_to(self):
        for lanes in ((), ("--lanes", "1")):
            with self.subTest(lanes):
                n = len(lanes)
                self.add(f"first{n}")
                second = self.add(f"second{n}")
                q = wq.load(self.work)                       # no more than one fake call costs: enough for the first alone
                limit = wq.spent(q) + max([it.get("cost_usd") or 0 for it in q["items"].values()] + [0.000001])
                argv = self.batch(*lanes, budget=limit)
                out = self.meanwhile(argv, self.issue(argv), lambda: wq.set_budget(self.work, 1000))
                self.assertEqual((out["stopped"], self.asked(f"second{n}")), ("budget reached", 0), out)
                wq.update(self.work, second, status="done")

    def test_a_lower_limit_counts_at_once(self):
        self.add("alpha")
        self.add("beta")
        argv = self.batch()
        out = self.meanwhile(argv, self.issue(argv), lambda: wq.set_budget(self.work, 0.000001))
        self.assertEqual((out["stopped"], self.asked("beta")), ("budget reached", 0), out)


class TestQResume(DispatchEnv):
    def test_retry_releases_dependents_without_dispatching_them(self):
        first = self.add("alpha")
        second = self.add("beta", deps=[first])
        wq.update(self.work, first, status="failed")
        wq.propagate(self.work)
        argv = self.batch("--retry", first, "--force", "--reason", "again")
        out = self.run_it(argv, self.issue(argv))
        self.assertEqual(out["results"][0]["status"], "done", out)
        self.assertNotIn("dep_blocked", out)
        self.assertEqual(wq.load(self.work)["items"][second]["status"], "todo")
        self.assertEqual(self.asked("beta"), 0)

    def test_a_piece_left_in_progress_is_part_of_the_batch(self):
        one = self.add("alpha")
        self.ccx(*self.batch(), env={"FAKE_STATUS": "blocked"})
        wq.update(self.work, one, status="doing")                          # as if the machine had stopped mid-run
        argv = self.batch(cmd="resume")
        gid = self.issue(argv)
        self.assertEqual(list(self.row(gid)["target"]["pieces"]), [one])
        before = len(self.calls())
        out = self.run_it(argv, gid)
        self.assertEqual((out["results"][0]["status"], len(self.calls())), ("done", before + 1), out)
        self.refused(self.run_it(argv, gid), gid, "used")

    def test_a_refusal_does_not_touch_the_piece(self):
        one = self.add("alpha")
        wq.update(self.work, one, status="doing")
        argv = self.batch(cmd="resume")
        before = wq._file(self.work).read_bytes()
        self.refused(self.run_it(argv, "gnot-a-real-one"), "gnot-a-real-one", "no_such_grant")
        self.assertEqual(wq._file(self.work).read_bytes(), before)

    def test_retry_is_only_that_piece(self):
        one, two = self.add("alpha"), self.add("beta")
        wq.update(self.work, one, status="failed")
        argv = self.batch("--retry", one, "--force", "--reason", "again")
        gid = self.issue(argv)
        self.assertEqual(list(self.row(gid)["target"]["pieces"]), [one])
        self.run_it(argv, gid)
        self.assertEqual((self.asked("alpha"), self.asked("beta"), self.items()[two]["status"]), (1, 0, "todo"))


class TestRunAndResume(DispatchEnv):
    def run_argv(self, *extra, text="inspect alpha"):
        return ["run", *LEAD, "--to", "codex", "--tier", "T1", "--review", "off", *extra, *self.here, text]

    def test_concurrent_commands_share_one_grant(self):
        argv = self.run_argv("--mode", "read")
        gid = self.issue(argv)
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: self.run_it(argv, gid), range(2)))
        # the later one finds the grant used, or (#1588) the first one still at this very task
        late = [r for r in results if r.get("delegated") is False]
        self.assertEqual(len(late), 1, results)
        late = late[0]
        self.assertTrue(late.get("same_task") or late.get("grant", {}).get("refused") == "used", results)
        self.assertEqual((self.asked("alpha"), self.row(gid)["state"]), (1, "done"))

    def test_reuse_fails_before_routing(self):
        argv = self.run_argv("--mode", "read")
        gid = self.issue(argv)
        self.run_it(argv, gid)
        buf = io.StringIO()
        with mock.patch.dict(os.environ, self.env), contextlib.redirect_stdout(buf), \
                mock.patch("ccx.commands.delegation.resolve", side_effect=AssertionError("routed")):
            cli.main(["run", "--grant", gid, *argv[1:]])
        self.refused(json.loads(buf.getvalue()), gid, "used")

    def test_expired_fails_before_routing(self):
        argv = self.run_argv("--mode", "read")
        g = grant_actions.guard(self.p)
        g.clock = grants.Clock(lambda: time.time() - 600, lambda: time.monotonic() - 600)
        gid = g.draft(**self.op(argv), strength="verified")["id"]
        g.approve(gid, Verifier())
        with self.assertRaises(grants.Refused) as caught:
            grant_dispatch.prepare(self.p, cli.parse(["run", "--grant", gid, *argv[1:]]))
        self.assertEqual(caught.exception.code, "expired")

    def test_bad_first_plan_keeps_grant_and_creates_no_folder(self):
        argv = ["run", "--from", "codex", "--provider", "deepseek", "--mode", "read",
                "--review", "off", *self.here, "inspect alpha"]
        gid = self.issue(argv)
        out = self.run_it(argv, gid)
        self.assertIn("DEEPSEEK_API_KEY", out["error"])
        self.assertEqual(self.row(gid)["state"], "approved")
        self.assertEqual(list(self.p.runs.glob("*")), [])
        self.assertEqual(self.calls(), [])

    def test_background_plan_refusal_finishes_reserved_record(self):
        argv = ["run", "--from", "codex", "--provider", "deepseek", "--mode", "read",
                "--review", "off", *self.here, "inspect alpha"]
        gid = self.issue(argv)
        out = self.run_it(["run", "--bg", "--wait", "60", *argv[1:]], gid)
        rec = self.rec(out["run_id"])
        self.assertEqual((rec["state"], rec["kind"]), ("finished", "refused"))
        self.assertIn("DEEPSEEK_API_KEY", rec["error"])
        self.assertEqual((self.row(gid)["state"], self.calls()), ("approved", []))

    def test_unlisted_model_keeps_grant(self):
        from ccx.settings import set_setting
        set_setting(self.p, "security.allowed_models", "codex:only-this")
        argv = self.run_argv("--mode", "read", "--model", "another")
        gid = self.issue(argv)
        out = self.run_it(argv, gid)
        self.assertIn("security.allowed_models", json.dumps(out))
        self.assertEqual((self.row(gid)["state"], self.calls()), ("approved", []))

    def test_role_defaults_are_visible_and_bound_even_with_explicit_mode(self):
        path = self.work / ".ccx" / "roles.toml"
        path.parent.mkdir(exist_ok=True)
        config = '[roles]\nbuild = "codex:gpt-6.1-sol:auto"\n[roles.defaults.build]\nworktree=true\n'
        path.write_text(config, encoding="utf-8")
        argv = self.run_argv("--role", "build", "--mode", "read")
        gid = self.issue(argv)
        row = self.row(gid)
        self.assertTrue(row["op"]["payload"]["effective_defaults"]["worktree"])
        self.assertIn('"worktree": true', row["summary"])
        path.write_text(config.replace("true", "false"), encoding="utf-8")
        self.refused(self.run_it(argv, gid), gid, "mismatch")
        self.assertEqual(self.row(gid)["state"], "approved")

    def test_uses_checked_role_defaults_after_prepare(self):
        path = self.work / ".ccx" / "roles.toml"
        path.parent.mkdir(exist_ok=True)
        config = '[roles]\nbuild = "codex:gpt-6.1-sol:low"\n[roles.defaults.build]\nmode = "read"\n'
        path.write_text(config, encoding="utf-8")
        argv = ["run", *LEAD, "--role", "build", "--review", "off", *self.here, "inspect alpha"]
        gid, real = self.issue(argv), grant_dispatch.prepare

        def after(*args):
            admission = real(*args)
            path.write_text(config.replace('"read"', '"write"'), encoding="utf-8")
            return admission

        self.in_process(argv, gid, mock.patch.object(grant_dispatch, "prepare", after))
        self.assertEqual((self.row(gid)["state"], self.newest()["mode"]), ("done", "read"))

    def test_uses_checked_files_after_prepare(self):
        from ccx.settings import set_setting
        set_setting(self.p, "review.contract_diag", "on")
        argv = self.run_argv("--mode", "read")[:-1]
        files = {}
        for name in ("brief", "user-task", "user-words"):
            path = self.work / f"{name}.md"
            files[path] = f"checked {name} content"
            path.write_text(files[path], encoding="utf-8")
            argv.extend([f"--{name}-file", str(path)])
        gid, real = self.issue(argv), grant_dispatch.prepare

        def after(*args):
            admission = real(*args)
            for path in files:
                path.write_text("changed on disk", encoding="utf-8")
            return admission

        buf = io.StringIO()
        with mock.patch.dict(os.environ, self.env), contextlib.redirect_stdout(buf), \
                mock.patch.object(grant_dispatch, "prepare", after):
            cli.main(["run", "--grant", gid, *argv[1:]])
        prompt = self.calls()[0]["prompt"]
        for name in ("brief", "user-words"):
            with self.subTest(name):
                self.assertIn(files[self.work / f"{name}.md"], prompt)
        # user-task is the review input, not part of the prompt to the worker.
        rec = self.rec(json.loads(buf.getvalue())["run_id"])
        self.assertEqual(rec["user_task"], files[self.work / "user-task.md"])
        self.assertNotIn("changed on disk", prompt)

    def test_run_kinds(self):
        from ccx import pagebuttons
        for extra, kind in ((("--mode", "read"), "spend"), (("--mode", "write"), "write_mode")):
            argv = self.run_argv(*extra)
            self.assertEqual((self.op(argv)["kind"], pagebuttons.person_kind(["ccx", *argv])), (kind, kind))

    def test_run_once(self):
        argv = self.run_argv("--mode", "read")
        gid = self.issue(argv)
        self.assertIsNot(self.run_it(argv, gid).get("delegated"), False)
        self.assertEqual(self.newest()["started_by"].get("grant"), gid)
        self.assertEqual(self.row(gid)["state"], "done")
        self.refused(self.run_it(argv, gid), gid, "used")
        self.assertEqual(self.asked("alpha"), 1)

    def test_run_is_bound_to_its_words_and_options(self):
        argv = self.run_argv("--mode", "read")
        for other in (self.run_argv("--mode", "read", text="inspect beta"), self.run_argv("--mode", "write"),
                      self.run_argv("--mode", "read", "--budget", "50"), self.run_argv("--mode", "read", "--worktree")):
            with self.subTest(other):
                gid = self.issue(argv)
                self.refused(self.run_it(other, gid), gid, "mismatch")
                self.assertEqual(self.row(gid)["state"], "approved")
        self.assertEqual(self.calls(), [])

    def test_words_after_an_option_are_the_same_brief(self):
        """op_for reads a command exactly as ccx does: words left over after an option join the brief."""
        a = self.op(["run", "--to", "codex", "--mode", "read", *self.here, "inspect", "alpha"])
        b = self.op(["run", "inspect", "--to", "codex", *self.here, "--mode", "read", "alpha"])
        self.assertEqual(a, b)
        with self.assertRaises(ValueError):
            self.op(["run", "--to", "codex", *self.here])                  # no text: never waits on stdin

    def test_a_file_the_command_names_is_bound_by_content(self):
        brief, words = self.work / "brief.md", self.work / "words.md"
        brief.write_text("inspect alpha", encoding="utf-8")
        words.write_text("please inspect alpha", encoding="utf-8")
        argv = ["run", *LEAD, "--to", "codex", "--tier", "T1", "--review", "off", "--mode", "read", *self.here,
                "--brief-file", str(brief), "--user-task-file", str(words)]
        for f in (brief, words):
            with self.subTest(f.name):
                gid, old = self.issue(argv), f.read_text(encoding="utf-8")
                f.write_text("inspect everything", encoding="utf-8")
                self.refused(self.run_it(argv, gid), gid, "mismatch")
                f.write_text(old, encoding="utf-8")
        self.assertEqual(self.calls(), [])

    def test_turned_away_before_it_starts_keeps_the_grant(self):
        """Whatever still stops a run after routing (here `ccx stop`) comes before the grant is used."""
        from ccx.stop import DispatchStopped
        argv = self.run_argv("--mode", "read")
        gid = self.issue(argv)
        with mock.patch.dict(os.environ, self.env), contextlib.redirect_stdout(io.StringIO()), \
                mock.patch("ccx.stop.dispatch_guard", side_effect=DispatchStopped("stopped")), \
                contextlib.suppress(DispatchStopped):
            cli.main(["run", "--grant", gid, *argv[1:]])
        self.assertEqual((self.row(gid)["state"], self.calls()), ("approved", []))
        self.assertIsNot(self.run_it(argv, gid).get("delegated"), False)

    def test_a_verified_grant_passes_the_level_that_asks_first(self):
        from ccx.settings import set_setting
        set_setting(self.p, "autonomy.level", "L0")
        argv = self.run_argv("--mode", "read")
        self.assertIsNot(self.run_it(argv, self.issue(argv)).get("delegated"), False)
        self.assertEqual(self.asked("alpha"), 1)

    def test_run_in_the_background_uses_it_once(self):
        argv = self.run_argv("--mode", "read")
        gid = self.issue(argv)
        bg = [argv[0], "--bg", "--wait", "120", *argv[1:]]
        self.assertIsNot(self.run_it(bg, gid).get("delegated"), False)
        self.assertEqual((self.row(gid)["state"], self.asked("alpha")), ("done", 1))
        self.refused(self.run_it(bg, gid), gid, "used")
        self.assertEqual(self.asked("alpha"), 1)

    def finished(self):
        out = json.loads(self.ccx(*self.run_argv("--mode", "read")).stdout)
        return out["run_id"]

    def test_resume_requires_words_even_in_background(self):
        rid = self.finished()
        for extra in ([], ["--bg"], ["-", "--bg"]):
            with self.subTest(extra), self.assertRaisesRegex(ValueError, "--brief-file"):
                self.op(["resume", rid, *extra])

    def test_resume_without_session_binds_original_brief(self):
        rid = self.finished()
        folder = self.p.runs / rid
        ledger.write_record(folder, {**self.rec(rid), "session_id": None})
        argv = ["resume", rid, "now inspect beta"]
        gid = self.issue(argv)
        original = (folder / "brief.md").read_bytes()
        (folder / "brief.md").write_text("changed on disk", encoding="utf-8")
        self.refused(self.run_it(argv, gid), gid, "changed")
        (folder / "brief.md").write_bytes(original)
        (folder / "follow-up.md").write_text("asked since " + "x" * 5000, encoding="utf-8")
        gid = self.issue(argv)
        with (folder / "follow-up.md").open("a", encoding="utf-8") as f:
            f.write("added on disk")
        self.refused(self.run_it(argv, gid), gid, "changed")
        self.assertEqual(len(self.calls()), 1)

    def test_resume_without_session_sends_the_checked_brief(self):
        rid = self.finished()
        folder = self.p.runs / rid
        ledger.write_record(folder, {**self.rec(rid), "session_id": None})
        argv = ["resume", rid, "now inspect beta"]
        gid, brief = self.issue(argv), folder / "brief.md"
        original, prepare, start = brief.read_bytes(), grant_dispatch.prepare, grant_dispatch.Admission.start

        def prepared(*args, **kw):
            admission = prepare(*args, **kw)
            brief.write_text("changed on disk", encoding="utf-8")
            return admission

        def back_for_the_check(*args):
            self.assertEqual(brief.read_text(encoding="utf-8"), "changed on disk")
            brief.write_bytes(original)
            return start(*args)

        with mock.patch.object(grant_dispatch, "prepare", prepared):
            self.in_process(argv, gid, mock.patch.object(grant_dispatch.Admission, "start", back_for_the_check))
        self.assertEqual(self.row(gid)["state"], "done")
        prompt = self.calls()[-1]["prompt"]
        self.assertIn("inspect alpha", prompt)
        self.assertIn("inspect beta", prompt)
        self.assertNotIn("changed on disk", prompt)

    def test_resume_with_a_stricter_start_is_not_a_change(self):
        """The plan made before the grant is spent writes its reasons into the route. Not into the run's record."""
        from ccx.settings import set_setting
        rid = self.finished()
        set_setting(self.p, "routing.strict_escalate", "on")
        argv = ["resume", rid, "inspect beta: f(x) must return an int and must raise ValueError on None"]
        gid = self.issue(argv)
        self.assertIsNot(self.run_it(argv, gid).get("delegated"), False)
        self.assertEqual((self.row(gid)["state"], self.asked("beta")), ("done", 1))
        self.assertIn("strict_escalate", self.newest()["route"])            # the case this test is about

    def test_parent_passes_child_refused_show_returns_with_original_owner(self):
        rid = self.finished()
        original = self.rec(rid)
        argv = ["resume", rid, "now inspect beta"]
        gid = self.issue(argv)
        args = ["resume", "--grant", gid, "--bg", *argv[1:]]
        from ccx.commands import common
        detach = common.detach
        children = []

        def change_then_detach(*a, **kw):
            ledger.write_record(self.p.runs / rid, {**original, "verdict": False})
            with contextlib.chdir(self.work.parent):
                children.append(detach(*a, **kw))
            return children[0]

        buf = io.StringIO()
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(sys, "argv", ["ccx", *args]), \
                mock.patch.object(common, "detach", change_then_detach), contextlib.redirect_stdout(buf):
            cli.main(args)
        self.assertEqual(children[0].wait(timeout=60), 0)
        child = json.loads(buf.getvalue())["run_id"]
        rec = self.rec(child)
        self.assertEqual((rec["state"], rec["kind"]), ("finished", "refused"))
        start = time.monotonic()
        show = json.loads(self.ccx("show", child, "--wait", "30").stdout)
        self.assertEqual(show["status"], "refused", show)
        self.assertLess(time.monotonic() - start, 25)
        self.assertEqual((rec["cwd"], rec["to"]), (original["cwd"], original["to"]))
        self.assertEqual(self.asked("beta"), 0)

    def test_resume_once(self):
        argv = ["resume", self.finished(), "now inspect beta"]
        gid = self.issue(argv)
        op = self.row(gid)["op"]
        self.assertEqual((op["kind"], op["project"]), ("spend", str(grant_actions.canonical(self.work))))
        self.assertIsNot(self.run_it(argv, gid).get("ok"), False)
        self.assertEqual((self.row(gid)["state"], self.asked("beta")), ("done", 1))
        self.refused(self.run_it(argv, gid), gid, "used")
        self.assertEqual(self.asked("beta"), 1)

    def test_resume_is_bound_to_the_run_as_it_was(self):
        rid = self.finished()
        argv = ["resume", rid, "now inspect beta"]
        gid = self.issue(argv)
        self.refused(self.run_it(["resume", rid, "now inspect gamma"], gid), gid, "mismatch")
        self.refused(self.run_it([*argv[:2], "--budget", "50", argv[2]], gid), gid, "mismatch")
        lifted = [*argv, "--subagents", "auto", "--auto-escalate", "--context", "on"]
        shown = grant_actions._describe(self.op(lifted), {"mode": "read"})
        for flag in ("--subagents auto", "--auto-escalate", "--context on"):
            self.assertIn(flag, shown)
            self.refused(self.run_it([*argv, *flag.split()], gid), gid, "mismatch")
        self.ccx("verify", rid, "--ok", "0", "--note", "no")
        self.refused(self.run_it(argv, gid), gid, "changed")
        self.assertEqual((self.asked("beta"), self.asked("gamma")), (0, 0))

    def wants_to_write(self):
        """(the run that stopped because files have to change, the command of its "Let it edit" button)"""
        rid = json.loads(self.ccx("run", *LEAD, "--to", "codex", "--tier", "T1", "--mode", "read", "--review", "off", *self.here,
                                  "inspect alpha", env={"FAKE_STATUS": "blocked", "FAKE_SUMMARY": "NEEDS_WRITE: x.py"}).stdout)["run_id"]
        allow = next(b for b in needsyou._act(self.rec(rid), None, time.time(), None)["buttons"] if b.get("person") == "write_mode")
        return rid, allow["argv"][1:]

    def test_let_it_edit_works_with_a_yes_given_at_the_page(self):
        """#2336: the button goes on with the same job, also where the person is checked first."""
        for extra in ([], ["--bg", "--wait", "60"]):
            with self.subTest(extra=extra):
                rid, argv = self.wants_to_write()
                gid = self.issue(argv)
                op = self.row(gid)["op"]
                self.assertEqual((op["kind"], op["project"]), ("write_mode", str(grant_actions.canonical(self.work))))
                out = self.run_it(["run", *extra, *argv[1:]], gid, env={"FAKE_WRITE": f"new{len(extra)}.py=x = 3"})
                self.assertIsNot(out.get("delegated"), False, out)
                rec = self.rec(out["run_id"])
                self.assertEqual((rec["resumed_from"], rec["mode"], self.row(gid)["state"]), (rid, "write", "done"))
                self.assertTrue((self.work / f"new{len(extra)}.py").exists())
                self.refused(self.run_it(argv, gid), gid, "used")

    def test_let_it_edit_is_bound_to_the_run_as_it_was(self):
        rid, argv = self.wants_to_write()
        other, _ = self.wants_to_write()
        gid, runs = self.issue(argv), len([*self.p.runs.iterdir()])
        self.refused(self.run_it([other if x == rid else x for x in argv], gid), gid, "mismatch")
        self.ccx("verify", rid, "--ok", "0", "--note", "no")
        self.refused(self.run_it(argv, gid), gid, "changed")
        self.assertEqual(len([*self.p.runs.iterdir()]), runs)

    def test_let_it_edit_is_bound_to_the_task_the_person_saw(self):
        for name in ("brief.md", "follow-up.md"):
            with self.subTest(name):
                rid, argv = self.wants_to_write()
                gid, n = self.issue(argv), len(self.calls())
                (self.p.runs / rid / name).write_text("changed on disk", encoding="utf-8")
                self.refused(self.run_it(argv, gid), gid, "changed")
                self.assertEqual(len(self.calls()), n)

    def test_let_it_edit_needs_the_task_to_be_there(self):
        rid, argv = self.wants_to_write()
        gid, brief, n = self.issue(argv), self.p.runs / rid / "brief.md", len(self.calls())
        brief.unlink()
        self.refused(self.run_it(argv, gid), gid, "changed")
        with self.assertRaisesRegex(ValueError, "original brief unavailable"):
            self.issue(argv)
        self.assertEqual(len(self.calls()), n)

    def test_let_it_edit_sends_the_checked_task(self):
        rid, argv = self.wants_to_write()
        gid, brief = self.issue(argv), self.p.runs / rid / "brief.md"
        original, prepare, start = brief.read_bytes(), grant_dispatch.prepare, grant_dispatch.Admission.start

        def prepared(*args, **kw):
            admission = prepare(*args, **kw)
            brief.write_text("changed on disk", encoding="utf-8")
            return admission

        def back_for_the_check(*args):
            brief.write_bytes(original)
            start(*args)
            brief.write_text("changed on disk", encoding="utf-8")

        with mock.patch.object(grant_dispatch, "prepare", prepared):
            self.in_process(argv, gid, mock.patch.object(grant_dispatch.Admission, "start", back_for_the_check))
        self.assertEqual(self.row(gid)["state"], "done")
        prompt = self.calls()[-1]["prompt"]
        self.assertIn("inspect alpha", prompt)
        self.assertNotIn("changed on disk", prompt)

    def test_let_it_edit_says_which_review_holds(self):
        rid, argv = self.wants_to_write()                  # it was started with --review off
        gid = self.issue(argv)
        self.assertIn("--review off (as before)", self.row(gid)["summary"])
        self.refused(self.run_it([*argv[:-1], "--review", "auto", argv[-1]], gid), gid, "mismatch")
        self.assertIsNot(self.run_it(argv, gid).get("delegated"), False)
        self.assertEqual(self.newest()["review_mode"], "off")

    def test_a_reviewer_named_now_is_said_to_review(self):
        _, argv = self.wants_to_write()
        gid = self.issue([*argv[:-1], "--reviewer", "claude", argv[-1]])
        said = self.row(gid)["summary"]
        self.assertIn("--review on", said)
        self.assertNotIn("as before", said)

    def test_a_refused_start_names_the_agent_that_was_asked_for(self):
        rid, argv = self.wants_to_write()
        for to, named in ((["--to", "claude"], "claude"), ([], "codex")):
            with self.subTest(to=to):
                a = cli.parse([*argv[:-1], *to, argv[-1]])
                self.assertEqual(delegation._resumed(self.p, a)["to"], named)

    def test_a_recorded_yes_does_not_go_on_from_a_run(self):
        _, argv = self.wants_to_write()
        g = grants.cli_guard(self.p)
        gid = g.draft(**{**self.op(argv), "kind": "cli_dispatch"}, strength="recorded")["id"]
        g.record(gid, "flag:--approved")
        runs = len([*self.p.runs.iterdir()])
        r = self.ccx("run", "--grant", gid, *argv[1:])
        self.assertIn("does not go with a recorded --grant", r.stdout + r.stderr)
        self.assertEqual((len([*self.p.runs.iterdir()]), self.row(gid)["state"]), (runs, "approved"))

    def test_resume_a_run_whose_ccx_was_killed(self):
        """What the Resume button is for. `ccx resume` closes that run first; the person saw it closed already."""
        rid = self.finished()
        f = self.p.runs / rid / "run.json"
        rec = json.loads(f.read_text(encoding="utf-8"))
        f.write_text(json.dumps({**rec, "state": "running", "ccx_pid": 999999}), encoding="utf-8")
        (self.p.runs / rid / "final.row").unlink(missing_ok=True)
        rows = self.p.ledger.read_text(encoding="utf-8").splitlines(True)
        self.p.ledger.write_text("".join(x for x in rows if rid not in x), encoding="utf-8")
        argv = ["resume", rid, "now inspect beta"]
        gid = self.issue(argv)
        self.assertIsNot(self.run_it(argv, gid).get("delegated"), False)
        self.assertEqual((json.loads(f.read_text(encoding="utf-8"))["state"], self.asked("beta")), ("interrupted", 1))

    def test_resume_turned_away_keeps_the_grant(self):
        rid = self.finished()
        argv = ["resume", rid, "now inspect beta"]
        gid = self.issue(argv)
        from ccx.delegate import SessionBusy
        buf = io.StringIO()
        with mock.patch.dict(os.environ, self.env), contextlib.redirect_stdout(buf), \
                mock.patch("ccx.delegate.refuse_if_busy", side_effect=SessionBusy("busy")) as busy, \
                contextlib.suppress(SessionBusy):
            cli.main(["resume", "--grant", gid, *argv[1:]])
        busy.assert_called_once()
        self.assertEqual((self.row(gid)["state"], self.asked("beta")), ("approved", 0))


class TestLeftFromTheCommandLinePr(DispatchEnv):
    """Two cases the review of #1378 asked for."""
    def approved(self, *extra):
        from ccx.settings import set_setting
        set_setting(self.p, "autonomy.level", "L0")
        return ["run", *LEAD, "--to", "codex", "--tier", "T1", "--review", "off", "--mode", "read", "--approved",
                *extra, *self.here, "inspect alpha"]

    def test_a_bad_subagents_value_uses_no_grant(self):
        r = self.ccx(*self.approved("--subagents", "nonsense"))
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertFalse(grants.ledger_path(self.p).exists())
        self.assertEqual(self.calls(), [])

    def test_a_refusal_stands_when_it_cannot_be_written_down(self):
        argv, buf = self.approved("--grant", "gnot-a-real-one"), io.StringIO()
        real = ledger.append_event

        def full(p, row):
            if row.get("type") == "grant_refused":
                raise OSError("disk full")
            return real(p, row)
        with mock.patch.dict(os.environ, self.env), mock.patch.object(ledger, "append_event", full), \
                contextlib.redirect_stdout(buf):
            cli.main(argv)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["grant"], {"id": "gnot-a-real-one", "refused": "no_such_grant"})
        self.assertIn("could not record", out["why"])
        self.assertEqual(self.calls(), [])


del QEnv
