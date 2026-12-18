"""#1337: one failed dispatch per queue invocation, then an explicit override."""
from test_adapters import AdapterEnv


class TestCircuitBreaker(AdapterEnv):
    def test_dependent_waits_until_retry_succeeds(self):
        first = self.j("q", "add", "inspect parser", "--minutes", "5", "--to", "claude")["id"]
        second = self.j("q", "add", "inspect tests", "--minutes", "5", "--dep", first)["id"]
        out = self.j("q", "run", env={"FAKE_STATUS": "vanish"})
        self.assertEqual(out["dep_blocked"], {second: [first]})
        self.assertEqual(self.j("q", "ls", "--long")["ready"], [first])
        out = self.j("q", "run")
        self.assertEqual([(r["id"], r["status"]) for r in out["results"]], [(first, "done"), (second, "done")])
        self.assertNotIn("dep_blocked", out)

    def test_three_failures_then_manual_retry(self):
        piece = self.j("q", "add", "inspect parser", "--minutes", "5", "--to", "claude")["id"]
        for count in (1, 2, 3):
            out = self.j("q", "run", env={"FAKE_STATUS": "vanish"})
            self.assertEqual([r["id"] for r in out["results"]], [piece])
            self.assertEqual(out["results"][0]["status"], "failed")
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
        fail = {"FAKE_STATUS": "vanish"}
        self.j("q", "run", "--lanes", "1", env=fail)
        (self.hub / "ccx" / "tiers.toml").write_text(
            "[defaults]\nqueue_failure_limit = 1\n", encoding="utf-8", newline="")
        self.assertEqual(self.j("q", "ls", "--long")["ready"], [])
        self.assertEqual(self.j("q", "run", "--lanes", "1")["results"], [])
        other = self.j("q", "add", "inspect tests", "--minutes", "5")["id"]
        out = self.j("q", "run", "--lanes", "1", "--retry", piece, "--force", "--reason", "fixed",
                     env=fail)
        self.assertEqual([r["id"] for r in out["results"]], [piece])
        q = self.j("q", "ls", "--long")
        self.assertEqual(q["ready"], [other])
        self.assertEqual(q["items"][0]["failures"], 2)
