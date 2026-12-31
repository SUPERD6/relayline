"""What a list says before the person says yes to the result, or walks away: a piece nobody could review, and a project in which
no AI may change files yet (fakes and git only)."""
import json

from ccx import firstchange, holds, queue as wq
from ccx.assessment import NO_REVIEWER, not_reviewed
from test_nod import NodEnv
from test_queue_accept import AcceptEnv

LIMIT = {"verdict": "not-run", "issues": [], "error": "not reviewed: claude out of quota and no reviewer on another quota may be asked"}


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

    def test_which_reviews_count_as_none(self):
        for review, said in ((LIMIT, True), ({"verdict": "not-run", "error": NO_REVIEWER}, True), ({"verdict": "not-run", "owed": True}, True),
                             ({"verdict": "skipped"}, False), ({"verdict": "issues", "issues": ["x"]}, False), (None, False)):
            with self.subTest(review):
                self.assertEqual(not_reviewed({"review": review}).startswith("not reviewed"), said)


class TestFirstChange(NodEnv):
    def test_the_yes_to_the_list_says_what_else_is_needed(self):
        self.env.pop("PYTHONPATH", None)                                          # tests/agreed/ says yes in every other test
        self.add("one")
        self.assertEqual(self.q("nod")["next"], "ccx q run --bg")                 # it only reads
        self.add("two", mode="write")
        said = self.q("nod")
        self.assertIn(" --kind first --ok", said["next"])
        self.assertTrue(said["next"].endswith("; then ccx q run --bg"), said["next"])
        self.assertTrue(any(h.get("kind") == "first" for h in holds.held_all(self.work, "first")), json.dumps(said))
        firstchange.agree(self.work, hub=self.hub)
        self.assertEqual(self.q("nod")["next"], "ccx q run --bg")
