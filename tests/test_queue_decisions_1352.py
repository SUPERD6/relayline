"""A queue question waits for a person, then travels with the next dispatch."""
import json

from test_adapters import AdapterEnv

from ccx import queue, workbench
from ccx.commands import workqueue
from ccx.config import Paths, load_config


class TestQueueDecisions(AdapterEnv):
    question = "Keep the old parser?"

    def setUp(self):
        super().setUp()
        self.piece = self.j("q", "add", "Update parser", "--minutes", "5")["id"]

    def hold(self, *args):
        return self.j("q", "hold", self.piece, "--question", self.question, *args)["id"]

    def worker_prompt(self):
        # The fake logs version probes too.
        return next(c["prompt"] for c in self.calls() if "Update parser" in c["prompt"]
                    and "[ccx review" not in c["prompt"])

    def test_held_piece_waits_and_lists_its_question(self):
        question_id = self.hold()
        listing = self.ccx("q", "ls")
        self.assertEqual(listing.returncode, 0, listing.stderr)
        self.assertIn(question_id, listing.stdout)
        self.assertIn(self.question, listing.stdout)
        full = self.j("q", "ls", "--long")
        self.assertEqual(full["ready"], [])
        run = self.j("q", "run")
        self.assertEqual(run["results"], [])
        self.assertEqual(run["open"], [self.piece])
        self.assertEqual(self.calls(), [])
        for out in (full, run):
            held = out["held"][self.piece]
            self.assertEqual((held["id"], held["question"]), (question_id, self.question))

    def test_answer_reaches_agent(self):
        question_id = self.hold()
        self.j("q", "decide", question_id, "--answer", "Keep it until August")
        self.assertEqual(self.j("q", "ls", "--long")["ready"], [self.piece])
        run = self.j("q", "run")
        self.assertNotIn("held", run)
        self.assertEqual(run["results"][0]["id"], self.piece)
        self.assertIn(f"Question: {self.question}\nAnswer: Keep it until August", self.worker_prompt())

    def test_question_arrives_after_runner_selected_the_piece(self):
        selected, = queue.ready(queue.load(self.work))
        self.hold()
        p = Paths(self.hub)
        result = workqueue._one(selected, self.work, "claude", p, load_config(p))
        self.assertIn("skipped", result)
        self.assertEqual(result["skipped"], "waiting for an answer")
        self.assertFalse(any(c["prompt"] for c in self.calls()))
        self.assertEqual(queue.load(self.work)["items"][self.piece]["status"], "todo")

    def test_done_requires_answer_before_either_verdict(self):
        question_id = self.hold()
        other = self.j("q", "add", "Unrelated")["id"]
        for ids, ok in [([self.piece], "1"), ([self.piece], "0"), ([other, self.piece], "0")]:
            with self.subTest(ids=ids, ok=ok):
                result = self.ccx("q", "done", *ids, "--ok", ok)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"ccx q decide {question_id} --answer", result.stdout + result.stderr)
        self.assertEqual([it["status"] for it in self.j("q", "ls", "--long")["items"]], ["todo", "todo"])
        self.j("q", "decide", question_id, "--answer", "yes")
        self.j("q", "done", self.piece, "--ok", "1")

    def test_old_completed_piece_does_not_show_a_stale_question(self):
        self.hold()
        queue.update(self.work, self.piece, status="done", verdict=True, worktree=str(self.work))
        self.assertNotIn("held", self.j("q", "ls", "--long"))
        row, = self.j("ui", "--project", str(self.work), "--changes")["changes"]
        self.assertEqual(row["status"], "accepted")
        snapshot = self.work / "completed.html"
        self.j("ui", "--project", str(self.work), "--export", str(snapshot))
        data = snapshot.read_text(encoding="utf-8").split('id="ccx-snapshot">', 1)[1]
        piece = json.loads(data.split("</script>", 1)[0])["projects"][0]["tasks"][0]["pieces"][0]
        self.assertEqual(piece["status"], "done")
        self.assertIsNone(piece["act"])
        self.assertIn("b_q_merge", [button["label"] for button in piece["ctl"]])

    def test_decide_accepts_trimmed_numeric_piece_id(self):
        question_id = self.hold()
        answered = self.j("q", "decide", " 1.1 ", "--answer", "yes")
        self.assertEqual(answered["id"], question_id)
        self.assertTrue(self.j("q", "decide", question_id, "--answer", "yes")["already_answered"])

    def test_retry_explains_which_question_to_answer(self):
        queue.update(self.work, self.piece, status="failed")
        question_id = self.hold()
        result = self.ccx("q", "run", "--retry", self.piece, "--force", "--reason", "fixed")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"waits on {question_id}", result.stdout + result.stderr)
        self.assertIn(f"ccx q decide {question_id} --answer", result.stdout + result.stderr)
        self.assertEqual(self.calls(), [])

    def test_only_first_answer_sticks(self):
        question_id = self.hold("--options", "yes,no")
        self.j("q", "decide", question_id, "--answer", "yes")
        again = self.j("q", "decide", question_id, "--answer", "yes")
        self.assertTrue(again["already_answered"])
        conflict = self.ccx("q", "decide", question_id, "--answer", "no")
        self.assertNotEqual(conflict.returncode, 0)
        self.assertIn("answer_conflict", conflict.stdout + conflict.stderr)
        self.j("q", "run")
        self.assertIn("Answer: yes", self.worker_prompt())

    def test_unlisted_answer_keeps_piece_on_hold(self):
        question_id = self.hold("--options", "yes,no")
        refused = self.ccx("q", "decide", question_id, "--answer", "maybe")
        self.assertNotEqual(refused.returncode, 0)
        self.assertEqual(self.j("q", "ls", "--long")["ready"], [])
        self.j("q", "decide", question_id, "--answer", "no")

    def test_open_question_needs_attention_even_on_a_seen_piece(self):
        changes = ("ui", "--project", str(self.work), "--changes")
        self.j(*changes, "--seen")
        question_id = self.hold()
        row, = self.j(*changes)["changes"]
        self.assertIn(row["status"], workbench.ATTENTION)
        self.assertIn(question_id, row["title"])
        self.assertIn(self.question, row["title"])
        snapshot = self.work / "page.html"
        self.j("ui", "--project", str(self.work), "--export", str(snapshot))
        data = snapshot.read_text(encoding="utf-8").split('id="ccx-snapshot">', 1)[1]
        page = json.loads(data.split("</script>", 1)[0])
        piece = page["projects"][0]["tasks"][0]["pieces"][0]
        self.assertEqual(piece["status"], "decide")
        self.assertIn(self.question, piece["title"])
        self.assertEqual(piece["act"]["held"]["question"], self.question)
        self.j("q", "decide", question_id, "--answer", "yes")
        self.assertFalse(any(r["status"] in workbench.ATTENTION for r in self.j(*changes)["changes"]))
