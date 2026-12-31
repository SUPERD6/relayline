"""A list with a standing yes: a piece that names a tool whose plan is nearly used up begins on another one, as it would go on
there had the limit come while it was at work; and `ccx q ls` says which limit it waits for when nobody else can (fakes only)."""

from ccx import ledger
from ccx.config import paths
from test_nod import DONE, NodEnv
from test_paid_overflow import claude_quota, codex_quota


class TestBeginsElsewhere(NodEnv):
    def setUp(self):
        super().setUp()
        codex_quota(100, paid=True)
        self.env.pop("FAKE_STATUS_CODEX", None)

    def piece(self, *args):
        self.answers(one=[DONE])
        return self.q("add", "one", "--brief", "look at <one>", "--to", "codex", "--mode", "read", *args)["id"]

    def record(self, i):
        return ledger.load_run(paths(), self.item(i)["run"])

    def test_it_begins_on_another_tool_and_the_receipt_says_so(self):
        claude_quota(0.1, paid=False)
        i = self.piece()
        self.q("nod")
        self.run_list()
        rec = self.record(i)
        self.assertEqual((self.item(i)["status"], self.item(i)["agent"], rec["requested_agent"]), ("done", "claude", "codex"))
        self.assertEqual([a["agent"] for a in rec["attempts"]], ["claude"])
        self.assertIn("codex was passed over", rec["passed_over"][0])
        self.assertEqual(self.due()["why"], "done")

    def test_without_the_yes_it_waits_as_before(self):
        claude_quota(0.1, paid=False)
        i = self.piece()
        row = self.run_list()["results"][0]
        self.assertEqual((row["refused"], self.item(i)["status"], self.asked("one")), ("no_quota", "todo", []))

    def test_a_tool_that_does_not_start_is_not_given_it(self):
        claude_quota(0.1, paid=False)
        i = self.piece()
        self.env["CCX_CLAUDE_BIN"] = str(self.work / "gone")
        self.q("nod")
        self.assertEqual(self.run_list()["results"][0]["refused"], "no_quota")
        self.assertEqual((self.item(i)["status"], self.asked("one")), ("todo", []))

    def test_nobody_else_can_and_the_list_says_what_it_waits_for(self):
        claude_quota(1.0, paid=True)
        i = self.piece()
        self.q("nod")
        self.run_list()
        self.assertEqual((self.item(i)["status"], self.asked("one"), self.due()["why"]), ("todo", [], "limit"))
        said = self.ccx("q", "ls").stdout
        self.assertIn(f"{i} waits for a usage limit to end", said)
        self.assertIn("codex", said.split("waits for a usage limit")[1])
