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
        self.assertFalse(any(c["prompt"] for c in self.calls()))
        self.assertEqual(queue.load(self.work)["items"][self.piece]["status"], "todo")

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
