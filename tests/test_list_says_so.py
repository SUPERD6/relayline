"""What a list says before the person says yes to the result, or walks away: a piece nobody could review, and a project in which
no AI may change files yet (fakes and git only)."""
import re
from unittest import mock

from ccx import accept, firstchange, holds, queue as wq
from ccx.assessment import NO_REVIEWER
from ccx.config import paths
from test_nod import NodEnv
from test_queue_accept import AcceptEnv

LIMIT = {"verdict": "not-run", "issues": [], "error": "not reviewed: claude out of quota and no reviewer on another quota may be asked"}
KEY = "sk-ant-" + "api03-" + "a1B2" * 12


class TestNotReviewed(AcceptEnv):
    def test_the_list_and_the_accept_say_it(self):
        self.repo()
        a = self.piece("a", {"a.txt": "a"}, record={"review": LIMIT})
        b = self.piece("b", {"b.txt": "b"}, record={"review": {"verdict": "pass", "issues": [], "independent": True}})
        c = self.piece("c", {"c.txt": "c"})                                       # none was asked for
        d = self.piece("d", {}, record={"review": LIMIT})
        wq.update(self.work, d, worktree=None, branch=None)                       # it worked in the project folder
        rows = dict(x.split(" ", 1) for x in self.ccx("q", "ls").stdout.splitlines())
        self.assertIn("not reviewed: claude out of quota", rows[a])
        self.assertIn("next: ", rows[a])
        self.assertIn("not reviewed: claude out of quota", rows[d])
        got = {x["id"]: x.get("not_reviewed", "") for x in self.accept("--all-ready")["accepted"]}
        self.assertIn("claude out of quota", got[a])
        for i in b, c:
            self.assertNotIn("not reviewed", rows[i])
            self.assertEqual(got[i], "")

    def said(self, i):
        return next(x for x in self.ccx("q", "ls").stdout.splitlines() if x.startswith(i + " "))

    def test_one_without_a_check_and_one_whose_review_comes_later(self):
        self.repo()
        for review in LIMIT, {"verdict": "not-run", "owed": True}:
            i = self.piece("x", {"x.txt": "x"}, check=None, status="unverified", record={"review": review})
            self.assertRegex(self.said(i), "unverified .*not reviewed: .*; next: ccx q accept")

    def test_the_run_that_went_on_with_it_counts(self):
        self.repo()
        a = self.piece("a", {}, record={"review": LIMIT})
        b = self.piece("b", {}, record={"review": {"verdict": "pass", "issues": [], "independent": True}})
        wq.update(self.work, a, worktree=None, branch=None)
        with mock.patch.object(wq, "run_that_counts", lambda it: self.item(b)["run"]):
            self.assertEqual(accept.not_reviewed(paths(), self.item(a)), "")

    def item(self, i):
        return wq.load(self.work)["items"][i]

    def test_which_reviews_count_as_none(self):
        for rec, said in (({"review": LIMIT}, "claude out of quota"), ({"review": {"verdict": "not-run", "error": NO_REVIEWER}}, NO_REVIEWER[:20]),
                          ({"review": {"verdict": "not-run", "owed": True}}, "not yet"), ({"review_skip": {"stopped": "x"}}, "it was stopped"),
                          ({"review": {"verdict": "not-run", "error": f"key {KEY}\x1b[31m\nred"}}, "red"),
                          ({"review": {"verdict": "skipped"}}, None), ({"review": {"verdict": "issues", "issues": ["x"]}}, None), ({}, None)):
            with self.subTest(rec), mock.patch.object(accept, "_rec", lambda *a: rec):
                got = accept.not_reviewed(paths(), {"id": "q1"})
                self.assertRegex(got, f"^not reviewed.*{re.escape(said)}" if said else "^$")
                self.assertNotRegex(got, f"{KEY}|\x1b|\n")


class TestFirstChange(NodEnv):
    def waits(self):
        return [h for h in holds.held_all(self.work, "first") if h.get("kind") == "first"]

    def test_the_yes_to_the_list_says_what_else_is_needed(self):
        self.env.pop("PYTHONPATH", None)                                          # tests/agreed/ says yes in every other test
        self.add("one")
        self.assertNotIn("first_change", self.q("nod"))                           # it only reads
        self.add("two", mode="write")
        for _ in range(2):
            said = self.q("nod")
            self.assertIn(" --kind first --ok", said["first_change"])
            self.assertEqual((said["next"], len(self.waits())), ("ccx q run --bg", 1))
        firstchange.agree(self.work, hub=self.hub)
        self.assertNotIn("first_change", self.q("nod"))
