"""A queue question waits for a person, then travels with the next dispatch."""
import json

from test_adapters import AdapterEnv
from test_ccx import FAKES

from ccx import queue, queuecopy, workbench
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

    def test_manual_hold_keeps_its_internal_id_out_of_cli_items(self):
        question_id = self.hold()
        listed, = self.j("q", "ls", "--long")["items"]
        again = self.j("q", "add", "Update parser")
        self.assertEqual(listed["questions"], [{"id": question_id, "question": self.question, "options": []}])
        self.assertEqual(again["questions"], listed["questions"])
        for item in (listed, again):
            self.assertNotIn("hold_id", item)

    def test_imported_hold_keeps_its_internal_id_out_of_confirmations(self):
        self.hold()
        other = self.work.with_name("copy")
        mirror = queuecopy.in_project(other)
        mirror.parent.mkdir(parents=True)
        mirror.write_bytes(queuecopy.in_project(self.work).read_bytes())
        cmd = ("q", "--cwd", str(other))
        preview = self.j(*cmd, "confirm")
        listing = self.j(*cmd, "ls", "--long")
        confirmed = self.j(*cmd, "confirm", "--all", "--code", preview["next"].split()[-1])
        for rows in (preview["to_confirm"], listing["to_confirm"]["items"], confirmed["confirmed"]):
            self.assertEqual(rows[0]["says"]["questions"][0]["question"], self.question)
            self.assertNotIn("hold_id", rows[0]["says"])

    def test_a_piece_that_waits_for_a_person_says_so(self):
        (self.work / ".agents").mkdir()
        (self.work / ".agents" / "hooks.json").write_text('{"hooks": {"Stop": [{"command": "sh x.sh"}]}}', encoding="utf-8")
        self.env["CCX_ANTIGRAVITY_BIN"] = str(FAKES / "fake_antigravity.py")        # one not installed is refused before this
        piece = self.j("q", "add", "Read the hooks", "--minutes", "5", "--to", "antigravity", "--mode", "read")["id"]
        self.j("q", "hold", self.piece, "--question", self.question)
        out = self.j("q", "run")
        self.assertIn("ccx held", out["results"][0]["for_the_person"])
        self.assertIn(f"{piece}: a person has to look first", out["next"])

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

    def test_unverified_piece_needs_acceptance_instead_of_a_hold(self):
        queue.update(self.work, self.piece, status="unverified")
        result = self.ccx("q", "hold", self.piece, "--question", self.question)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"ccx q accept {self.piece}", result.stdout + result.stderr)
        self.assertNotIn("held", self.j("q", "ls", "--long"))

    def test_both_the_answer_and_upstream_acceptance_are_needed(self):
        queue.update(self.work, self.piece, mode="write", to="codex")
        first, second = [self.j("q", "add", title, "--dep", self.piece, "--mode", "read")["id"]
                         for title in ("Read parser", "Read tests")]
        q1, q2 = [self.j("q", "hold", i, "--question", "Which version?")["id"] for i in (first, second)]
        out = self.j("q", "run", env={"FAKE_WRITE": "parser.py=x = 2"})
        self.assertEqual(out["unverified"], [self.piece])
        self.assertEqual([r["id"] for r in out["results"]], [self.piece])
        self.assertTrue(out["next"].startswith(f"answer: ccx q decide {q1} --answer"), out["next"])
        self.assertLess(out["next"].index(f"ccx q decide {q2} --answer"),
                        out["next"].index(f"ccx q accept {self.piece}"))
        self.assertEqual(self.j("q", "ls", "--long")["last_run"]["held"], out["held"])
        self.assertIn(f"waits on {self.piece} (unverified: see its line); question {q1}: Which version?",
                      self.ccx("q", "ls").stdout)
        (self.work / ".ccx" / "context.md").touch()
        start = self.ccx("mem", "delta", "--as", "claude", "--full", "--peek")
        self.assertEqual(start.returncode, 0, start.stderr)
        self.assertIn(f"ccx q decide {q1}", start.stdout)
        self.assertIn(f"ccx q accept {self.piece}", start.stdout)
        self.j("q", "decide", q1, "--answer", "v1")
        self.assertEqual(self.j("q", "ls", "--long")["ready"], [])
        self.j("q", "accept", self.piece)
        self.assertEqual(self.j("q", "ls", "--long")["ready"], [first])
        self.j("q", "decide", q2, "--answer", "v2")
        self.assertEqual(self.j("q", "ls", "--long")["ready"], [first, second])

    def test_question_on_failed_piece_keeps_conflict_and_session_hint(self):
        queue.update(self.work, self.piece, status="failed", run="missing-run")
        question_id = self.hold()
        row, = self.j("ui", "--project", str(self.work), "--changes")["changes"]
        self.assertEqual(row["status"], "conflict")
        self.assertIn(question_id, row["title"])
        self.assertIn(f"ccx q decide {question_id}", queue.unfinished_line(self.work))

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
