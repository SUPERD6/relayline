"""#1079: a piece whose sub-agent reported status=partial (blocked, why partial) also holds back the pieces that share
a file with it (no `--dep`), until the lead settles it; a failed or otherwise blocked one does not (fakes only)."""
from ccx import queue as wq
from test_queue_pipeline import QEnv

PARTIAL = {"FAKE_STATUS_CODEX": "partial"}


class SameFileEnv(QEnv):
    def two(self, b_files=("x.py",)):
        """a and b name x.py (b maybe nothing), no `--dep` between them."""
        pieces = [{"id": "a", "title": "look at a", "minutes": 5, "files": ["x.py"], "to": "codex"},
                  {"id": "b", "title": "look at b", "minutes": 5, "to": "codex"}]
        if b_files:
            pieces[1]["files"] = list(b_files)
        ids = self.plan({"pieces": pieces})["ids"]
        return ids["a"], ids["b"]

    def agent_runs(self):
        return [c for c in self.calls() if "exec" in c["argv"]]

    def ls_line(self, i):
        return next(x for x in self.ccx("q", "ls").stdout.splitlines() if x.startswith(i + " "))

    def assert_b_waits_on_partial_a(self, out, a, b):
        self.assertEqual(len(self.agent_runs()), 1)                          # only a ever started
        self.assertEqual([r["id"] for r in out["results"]], [a])
        self.assertEqual(self.items()[b]["status"], "todo")
        self.assertEqual([(w["id"], w["on"], w["partial"]) for w in out["waiting"]], [(b, [a], [a])])
        self.assertIn(b, out["open"])                                        # not reported as everything done
        self.assertIn(a, out["open"])
        self.assertIn(f"ccx q done {a} --ok 1", out["next"])
        line = self.ls_line(b)
        self.assertIn(f"waits on partial {a}", line)
        self.assertIn(f"ccx q done {a} --ok 1", line)
        self.assertNotIn(b, self.q("ls", "--long")["ready"])

    def assert_b_runs_after_the_verdict(self, a, b, *run_args):
        self.q("done", a, "--ok", "1", "--note", "finished by hand")
        self.assertEqual(self.q("ls", "--long", *run_args)["ready"], [b])
        out = self.q("run", *run_args)
        self.assertEqual([(r["id"], r["status"]) for r in out["results"]], [(b, "done")])
        self.assertEqual(len(self.agent_runs()), 2)


class TestPartialHoldsSameFile(SameFileEnv):
    def test_plain(self):
        a, b = self.two()
        out = self.q("run", env=PARTIAL)
        self.assertEqual(out["results"][0]["why"], "partial")
        self.assert_b_waits_on_partial_a(out, a, b)
        self.assert_b_runs_after_the_verdict(a, b)

    def test_gate(self):
        a, b = self.two()
        out = self.q("run", "--gate", env=PARTIAL)
        self.assert_b_waits_on_partial_a(out, a, b)
        self.assert_b_runs_after_the_verdict(a, b, "--gate")

    def test_worktree_piece(self):
        # a's half-done work sits in a worktree branch: until the lead's verdict b does not start from code without it
        a, b = self.two()
        out = self.q("run", env=PARTIAL)
        wq.update(self.work, a, worktree="/w/a", branch="ccx/a", verdict=None)
        self.assertEqual(self.items()[a]["status"], "blocked")
        out = self.q("run")
        self.assertEqual(out["results"], [])
        self.assertEqual(len(self.agent_runs()), 1)
        self.assertEqual(out["waiting"], [{"id": b, "on": [a], "partial": [a], "worktrees": {a: "/w/a"}}])
        self.assertIn(f"waits on partial {a}", self.ls_line(b))
        self.q("done", a, "--ok", "1", "--note", "finished by hand")
        self.assertEqual(self.items()[a]["verdict"], True)                   # accepted: a done and its verdict is yes
        out = self.q("run")
        self.assertEqual([(r["id"], r["status"]) for r in out["results"]], [(b, "done")])

    def test_run_again_releases_it_too(self):
        a, b = self.two()
        self.q("run", env=PARTIAL)
        wq.update(self.work, a, status="todo", why=None)                     # sent out again (`ccx resume` then `q run`)
        out = self.q("run")
        self.assertEqual([(r["id"], r["status"]) for r in out["results"]], [(a, "done"), (b, "done")])

    def test_the_rest_of_the_queue_is_not_held(self):
        a, b = self.two(b_files=("y.py",))                                   # different file
        out = self.q("run", env=PARTIAL)
        self.assertEqual(len(self.agent_runs()), 2)                          # b started (the fake reports partial for both)
        self.assertEqual({r["id"] for r in out["results"]}, {a, b})
        self.assertNotIn("waiting", out)

    def test_a_piece_without_files_is_not_held(self):
        a, b = self.two(b_files=())
        out = self.q("run", env=PARTIAL)
        self.assertEqual(len(self.agent_runs()), 2)
        self.assertEqual({r["id"] for r in out["results"]}, {a, b})
        self.assertNotIn("waiting", out)


class TestOtherStatesStillDoNotHold(SameFileEnv):
    def test_failed_and_other_blocked_do_not_hold(self):
        for status, why in (("failed", None), ("blocked", None), ("blocked", "other")):
            with self.subTest(status=status, why=why):
                q = {"items": {"a": {"id": "a", "status": status, "why": why, "files": ["x.py"], "deps": []},
                               "b": {"id": "b", "status": "todo", "files": ["x.py"], "deps": []}},
                     "order": ["a", "b"], "budget_usd": None, "meta": {}}
                for gate in (False, True):
                    self.assertEqual(wq.held_by(q, q["items"]["b"], gate), [])
                self.assertEqual(wq.waiting(q), [])
                self.assertEqual([x["id"] for x in wq.ready(q)], ["b"])

    def test_a_failed_piece_does_not_stop_the_next_one(self):
        a, b = self.two()
        wq.update(self.work, a, status="failed")
        out = self.q("run")
        self.assertEqual([(r["id"], r["status"]) for r in out["results"]], [(b, "done")])

    def test_a_blocked_piece_without_why_does_not_stop_the_next_one(self):
        a, b = self.two()
        wq.update(self.work, a, status="blocked")
        out = self.q("run")
        self.assertEqual([(r["id"], r["status"]) for r in out["results"]], [(b, "done")])


class TestPartialHoldIsSeenInTheUnits(SameFileEnv):
    def test_partial_holds_unit(self):
        q = {"items": {"a": {"id": "a", "status": "blocked", "why": "partial", "files": ["x.py"], "deps": []},
                       "b": {"id": "b", "status": "todo", "files": ["./x.py"], "deps": []},
                       "c": {"id": "c", "status": "todo", "deps": []}},
             "order": ["a", "b", "c"], "budget_usd": None, "meta": {}}
        self.assertEqual(wq.held_by(q, q["items"]["b"]), ["a"])
        self.assertEqual([x["id"] for x in wq.ready(q)], ["c"])
        self.assertEqual(wq.waiting(q), [{"id": "b", "on": ["a"], "partial": ["a"]}])
