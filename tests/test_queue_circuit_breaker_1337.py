"""#1337: one failed dispatch per queue invocation, then an explicit override."""
from unittest import mock

from ccx import queue as wq
from ccx.commands import workqueue
from test_adapters import AdapterEnv
from test_queue_accept import AcceptEnv


ALONE = "[defaults]\nauto_escalate = false\n"           # one round of an AI in each `q run`


def fails(n=0):
    return {"FAKE_STATUS": "failed", "FAKE_SUMMARY": f"broken {'abc'[n]}"}          # another error each time


class TestCircuitBreaker(AdapterEnv):
    def alone(self, more=""):
        (self.hub / "ccx").mkdir(exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text(ALONE + more, encoding="utf-8", newline="")

    def test_retry_refusals(self):
        first = wq.add(self.work, "first", "look")["id"]
        second = wq.add(self.work, "second", "look", deps=[first])["id"]
        wq.update(self.work, second, status="failed")

        def refused(i, message, *extra):
            r = self.ccx("q", "run", "--retry", i, "--force", "--reason", "fixed", *extra)
            self.assertNotEqual(r.returncode, 0, r.stdout)
            self.assertIn(message, r.stderr + r.stdout)

        refused("q999", "q999")
        refused(first, "not a failed dispatch")
        refused(second, "not ready")
        wq.update(self.work, first, status="done")
        refused(first, "not a failed dispatch")
        self.j("q", "done", first, "--ok", "0")
        refused(first, "not a failed dispatch")
        wq.update(self.work, first, status="split", verdict=None)
        wq.add(self.work, "child", "look", parent=first, status="failed")
        wq.close_parents(self.work)
        self.assertEqual(wq.load(self.work)["items"][first]["status"], "failed")
        refused(first, "child")
        r = self.ccx("q", "run", "--reason", "why")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--retry", r.stderr + r.stdout)
        refused("q999", "q999", "--bg")
        self.assertEqual(self.calls(), [])

    def test_invalid_limit(self):
        self.j("q", "add", "inspect parser", "--minutes", "5")
        (self.hub / "ccx").mkdir(exist_ok=True)
        for value in ("0", "-1", '"3"', "3.0", "true"):
            with self.subTest(value=value):
                (self.hub / "ccx" / "tiers.toml").write_text(
                    f"[defaults]\nqueue_failure_limit = {value}\n", encoding="utf-8", newline="")
                r = self.ccx("q", "run")
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("queue_failure_limit", r.stderr + r.stdout)
        self.assertEqual(self.calls(), [])

    def test_exception_clears_resume_and_routing_skip_keeps_failed(self):
        it = wq.add(self.work, "look", "look", resume=True, to="codex", mode="read")
        with mock.patch.object(workqueue, "resolve", side_effect=RuntimeError("boom")):
            row = workqueue._one(it, self.work, "claude", None, {})
        self.assertIn("failure 1 of 3", row["retry"])
        self.assertFalse(wq.load(self.work)["items"][it["id"]]["resume"])
        wq.update(self.work, it["id"], status="failed", failures=3)
        it = wq.load(self.work)["items"][it["id"]]
        with mock.patch.object(workqueue, "resolve", return_value=(None, {"advice": "skip"})):
            row = workqueue._one(it, self.work, "claude", None, {})
        self.assertEqual(row["status"], "failed")

    def test_dependent_waits_until_retry_succeeds(self):
        first = self.j("q", "add", "inspect parser", "--minutes", "5", "--to", "claude")["id"]
        second = self.j("q", "add", "inspect tests", "--minutes", "5", "--dep", first)["id"]
        self.alone()
        out = self.j("q", "run", env={"FAKE_STATUS": "vanish"})
        self.assertEqual(out["dep_blocked"], {second: [first]})
        self.assertIn("next q run", out["settle"])
        self.assertEqual(self.j("q", "ls", "--long")["ready"], [first])
        out = self.j("q", "run")
        self.assertEqual([(r["id"], r["status"]) for r in out["results"]], [(first, "done"), (second, "done")])
        self.assertNotIn("dep_blocked", out)

    def test_three_failures_then_manual_retry(self):
        piece = self.j("q", "add", "inspect parser", "--minutes", "5", "--to", "claude")["id"]
        self.alone()
        for count in (1, 2, 3):
            out = self.j("q", "run", env=fails(count - 1))
            self.assertEqual([r["id"] for r in out["results"]], [piece])
            self.assertEqual(out["results"][0]["status"], "failed")
            if count < 3:
                self.assertEqual(out["results"][0]["retry"], f"next q run (failure {count} of 3)")
            else:
                self.assertNotIn("retry", out["results"][0])
                self.assertIn("given up", out["results"][0]["try_again"])
            q = self.j("q", "ls", "--long")
            self.assertEqual(q["ready"], [piece] if count < 3 else [])
            self.assertEqual(q["items"][0]["failures"], count)
        self.assertEqual(q["items"][0]["status"], "failed")
        calls = len(self.calls())
        self.assertEqual(self.j("q", "run")["results"], [])
        for args in ([], ["--force"], ["--force", "--reason", "  "],
                     ["--force", "--reason", "one\ntwo"]):
            refusal = self.ccx("q", "run", "--retry", piece, *args)
            self.assertNotEqual(refusal.returncode, 0)
            self.assertIn("--reason", refusal.stderr + refusal.stdout)
        self.assertEqual(len(self.calls()), calls)
        out = self.j("q", "run", "--retry", piece, "--force", "--reason", "fixed parser")
        self.assertEqual(out["results"][0]["status"], "done")
        self.assertGreater(len(self.calls()), calls)
        item = self.j("q", "ls", "--long")["items"][0]
        self.assertEqual(item["retry_reason"], "fixed parser")
        self.assertEqual(item["failures"], 0)

    def test_config_limit(self):
        self.j("q", "add", "inspect parser", "--minutes", "5", "--to", "claude")
        (self.hub / "ccx").mkdir(exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text(
            "[defaults]\nqueue_failure_limit = 1\n", encoding="utf-8", newline="")
        self.j("q", "run", env={"FAKE_STATUS": "vanish"})
        item = self.j("q", "ls", "--long")["items"][0]
        self.assertEqual((item["status"], item["failures"]), ("failed", 1))

    def test_lowered_limit_and_failed_override_in_warm_lane(self):
        piece = self.j("q", "add", "inspect parser", "--minutes", "5", "--to", "claude")["id"]
        self.assertEqual(self.j("q", "ls", "--long")["items"][0]["failures"], 0)
        self.alone()
        self.j("q", "run", "--lanes", "1", env=fails())
        self.alone("queue_failure_limit = 1\n")
        self.assertEqual(self.j("q", "ls", "--long")["ready"], [])
        self.assertEqual(self.j("q", "run", "--lanes", "1")["results"], [])
        other = self.j("q", "add", "inspect tests", "--minutes", "5")["id"]
        out = self.j("q", "run", "--lanes", "1", "--retry", piece, "--force", "--reason", "fixed",
                     env=fails(1))
        self.assertEqual([r["id"] for r in out["results"]], [piece])
        q = self.j("q", "ls", "--long")
        self.assertEqual(q["ready"], [other])
        self.assertEqual(q["items"][0]["failures"], 2)


class TestRetryBranch(AcceptEnv):
    def test_park_before_manual_resume_prevents_duplicate_dispatch(self):
        self.repo()
        i = self.piece("inspect parser", {}, status="todo")
        wq.update(self.work, i, failures=1)
        before = wq.load(self.work)["items"][i]
        self.j("q", "done", i, "--ok", "0", "--note", "taking over manually")
        other = self.j("q", "add", "independent", "--minutes", "5", "--to", "claude")["id"]
        out = self.j("q", "run")
        self.assertEqual([r["id"] for r in out["results"]], [other])
        parked = wq.load(self.work)["items"][i]
        self.assertEqual((parked["status"], parked["run"], parked["branch"]),
                         ("failed", before["run"], before["branch"]))

    def test_retry_keeps_previous_branch_visible(self):
        self.repo()
        i = self.piece("inspect parser", {"a.txt": "a\n"}, status="todo")
        wq.update(self.work, i, failures=1, minutes=5, mode="read", to="claude")
        old = wq.load(self.work)["items"][i]
        self.assertIn(old["branch"], self.ccx("q", "ls").stdout)
        out = self.j("q", "run")
        self.assertEqual(out["results"][0]["status"], "done")
        self.assertEqual(out["unfinished"][0]["branch"], old["branch"])
        current = wq.load(self.work)["items"][i]
        self.assertEqual(current["left_branches"][0]["run"], old["run"])
        self.assertFalse(current.get("branch"))
        for hint in (self.ccx("q", "ls").stdout, out["next"]):
            self.assertIn(old["branch"], hint)
            self.assertIn(f'git worktree remove "{old["worktree"]}"', hint)
            self.assertNotIn("ccx resume", hint)
            self.assertNotIn("ccx q done", hint)
