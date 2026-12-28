"""The page and `ccx api` beside a list of work under one yes (`ccx q nod`): one question is asked once and answered in one
place, and a stop reaches a list between two pieces. Fake AI tools only."""
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

from _own_procs import end_own
from ccx import holds, ledger, nod, queue as wq, stop
from test_api_starts import ME
from test_api_writes import Writes
from test_ccx import ROOT
from test_nod import DONE, NodEnv

ASKS = {"status": "blocked", "summary": "cannot tell", "open_questions": ["Which currency?"]}


class TestBesideAList(NodEnv, Writes):
    def setUp(self):
        super().setUp()
        more = mock.patch.dict(os.environ, {"FAKE_LIST": str(self.plan_file)})
        more.start()
        self.addCleanup(more.stop)
        os.environ.pop("CCX_PARENT_RUN", None)

    def test_a_question_of_a_piece_is_asked_once_and_the_list_gets_the_answer(self):
        self.answers(asks=[ASKS, DONE])
        piece = self.add("asks")
        self.q("nod")
        self.run_list()
        look = self.ask("look")
        [need], [row] = look["needs"], look["jobs"]
        self.assertEqual((need["ask"], need["job"], "decide q1.1" in need["yourself"], "go_on" in row["can"]),
                         ("Which currency?", row["id"], True, False))
        self.assertIn("list", self.no("cannot", "go_on", job=row["id"], seen=row["rev"], request_id="g", say="euro"))
        self.assertIn(" run`", self.ask("answer", need=need["id"], say="euro", request_id="a")["done"]["say"])
        look = self.ask("look")
        self.assertEqual((look["needs"], " run`" in look["jobs"][0]["proof_why"]), ([], True))
        self.run_list()
        self.assertEqual((self.item(piece)["status"], [r["resuming"] for r in self.asked("asks")]), ("done", [False, True]))

    def test_a_partial_queue_never_turns_its_question_into_a_separate_resume(self):
        self.answers(asks=[ASKS, DONE])
        self.add("asks")
        self.q("nod")
        self.run_list()
        [need] = self.ask("look")["needs"]
        journal = wq.journal(self.work, self.p)
        whole = journal.read_bytes()
        with journal.open("ab") as f:
            f.write(b'{"ev":"update","id":"q1","status":\n')
        look = self.ask("look")
        [row] = look["jobs"]
        self.assertIn("needs", look["unread"])
        self.assertEqual(("go_on" in row["can"], "ccx resume" in str(look["needs"])), (False, False))
        self.assertEqual(look["needs"], [])
        self.no("changed", "answer", need=need["id"], say="euro", request_id="old")
        self.no("cannot", "go_on", job=row["id"], seen=row["rev"], request_id="g", say="euro")
        self.assertEqual(len(self.asked("asks")), 1)
        journal.write_bytes(whole)
        self.assertEqual(self.ask("look")["needs"], [need])
        self.ask("answer", need=need["id"], say="euro", request_id="recovered")
        self.assertEqual(self.item("q1")["questions"][0]["answer"], "euro")

    def test_and_a_list_that_was_started_goes_on_by_itself_with_it(self):
        self.answers(asks=[ASKS, DONE])
        self.add("asks")
        self.q("nod")
        self.run_list()
        [need] = self.ask("look")["needs"]
        started = []
        with mock.patch.dict(os.environ), mock.patch("ccx.commands.common.detach", lambda args, *more, **k: started.append(args)):
            del os.environ["CCX_NO_ALARM"]
            said = self.ask("answer", need=need["id"], say="euro", request_id="a")["done"]["say"]
        self.assertNotIn("`", said)
        self.assertEqual([x[:2] for x in started], [["q", "run"]])

    def test_an_answer_cannot_restart_a_different_queue_after_a_context_change(self):
        from ccx import projects

        main = self.work.resolve()
        side = main.parent / "side"
        subprocess.run(["git", "worktree", "add", "-q", "--detach", str(side)], cwd=main, check=True, capture_output=True)
        projects.save(self.p, projects.scan([str(main.parent)]))
        self.answers(asks=[ASKS, DONE])
        with mock.patch.object(self, "work", side):
            self.add("asks")
            self.q("nod")
            self.run_list()
        before = self.ask("look")
        self.assertIn(" run`", before["jobs"][0]["proof_why"])
        wq.add(main, "different", "another task")
        (main / ".ccx" / "context.md").write_text("main", encoding="utf-8")
        look = self.ask("look")
        [need], [job] = look["needs"], look["jobs"]
        self.assertEqual(need["job"], job["id"])
        self.assertNotIn("go_on", job["can"])
        self.assertNotIn("yourself", need)
        with self.subTest("guidance"):
            self.assertNotIn("--cwd", job["proof_why"])
            [refresh] = self.ask("changes", since=before["upto"])["jobs"]
            self.assertEqual((refresh["id"], refresh["proof_why"]), (job["id"], job["proof_why"]))
        with self.subTest("a separate resume stays blocked"):
            result = self.api.call("go_on", {"job": job["id"], "seen": job["rev"], "request_id": "g"}, ME)
            self.assertEqual(result["error"]["code"], "cannot")
            self.assertNotIn("--cwd", str(result["error"]))
        with mock.patch.dict(os.environ), mock.patch("ccx.commands.common.detach") as start:
            os.environ.pop("CCX_NO_ALARM", None)
            said = self.ask("answer", need=need["id"], say="euro", request_id="a")["done"]["say"]
        self.assertEqual(wq.load(side)["items"]["q1"]["questions"][0]["answer"], "euro")
        self.assertNotIn("questions", wq.load(main)["items"]["q1"])
        start.assert_not_called()
        self.assertIn("original queue", said)

    def test_a_piece_that_was_cut_off_goes_on_with_its_list_only(self):
        self.answers(slow=[{**DONE, "hang": 60}, DONE])
        piece = self.add("slow")
        self.q("nod")
        run = subprocess.Popen([sys.executable, str(ROOT / "ccx.py"), "q", "run", "--from", "claude"], cwd=self.work, env=self.env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        until, rec = time.time() + 60, {}
        while not ((row := next(iter(self.ask("look")["jobs"]), {})) and self.asked("slow") and rec.get("session_id") and rec.get("pid")) and time.time() < until:
            time.sleep(0.1)
            rec = ledger.look_record(self.p.runs / str(self.item(piece).get("live")) / "run.json")[0] or {}
        self.assertEqual((row["lane"], row.get("proof_why")), ("doing", None))         # at work: nothing to say yet
        run.kill()
        run.wait()
        end_own(rec["pid"], rec.get("pid_start"))
        until = time.time() + 20
        while (row := self.ask("look")["jobs"][0])["lane"] == "doing" and time.time() < until:
            time.sleep(0.2)
        self.assertNotIn("go_on", row["can"])
        self.assertIn(" run`", row["proof_why"])
        self.no("cannot", "go_on", job=row["id"], seen=row["rev"], request_id="g")
        self.run_list()
        self.assertEqual((self.item(piece)["status"], len(self.asked("slow"))), ("done", 2))

    def test_a_failed_piece_is_tried_again_by_its_list_only(self):
        self.answers(bad=[{"status": "failed", "summary": "no"}, DONE])
        piece = self.add("bad")
        self.ccx("q", "run", "--from", "claude")
        self.assertEqual(self.item(piece)["status"], "todo")
        [row] = self.ask("look")["jobs"]
        self.assertEqual(("go_on" in row["can"], " run`" in row["proof_why"]), (False, True))
        wq.update(self.work, piece, status="doing", live="20990101-000000-0000")         # its list is at work on the next try
        self.assertNotIn("go_on", self.ask("look")["jobs"][0]["can"])
        wq.update(self.work, piece, status="todo", live=None)
        self.q("nod")
        upto = self.ask("look")["upto"]
        nod.stopped(self.work)                              # as `ccx stop` does: it asks for a new yes, and that is news
        [row] = self.ask("changes", since=upto)["jobs"]
        self.assertIn(" nod`", row["proof_why"])
        self.q("nod")
        self.answers(bad=[{"status": "failed", "summary": "never"}] * 2)
        self.ccx("q", "run", "--from", "claude")
        wq.update(self.work, piece, status="todo")          # to be done once more: neither try is gone on with here
        rows = self.ask("look")["jobs"]
        self.assertEqual([(len(rows) > 1, "go_on" in r["can"]) for r in rows], [(True, False)] * len(rows))

    def test_a_piece_that_could_not_begin_says_why_in_words(self):
        there = self.work / ".claude" / "settings.json"
        there.parent.mkdir()
        there.write_text("{}", encoding="utf-8")
        holds.hold("claude", self.work, look_at=there, names=[".claude/settings.json"], why="changed", run_id="20261225-000000-abcd")
        piece = self.add("one", mode="write")
        self.ccx("q", "run", "--from", "claude")
        self.assertEqual(self.item(piece)["status"], "todo")
        for lang in "en", "zh":
            [row] = self.ask("look", lang=lang)["jobs"]
            self.assertIn(" run`", row["proof_why"])
            self.assertNotIn("None", row["proof_why"])

    def test_a_question_of_a_piece_changed_since_names_the_new_yes(self):
        self.answers(asks=[ASKS, DONE])
        piece = self.add("asks")
        self.q("nod")
        self.run_list()
        wq.update(self.work, piece, brief="look at <asks>, and more")
        [need] = self.ask("look")["needs"]
        self.assertIn(" nod`", self.ask("answer", need=need["id"], say="euro", request_id="a")["done"]["say"])

    def test_a_piece_cut_off_in_its_fix_round_is_its_list_s_too(self):
        # Run an actual queue review with fake assistants so the correction
        # has its own attempts and run id, but the first round's queue launch.
        (self.hub / "ccx" / "tiers.toml").write_text('[review]\nmode = "on"\n', encoding="utf-8")
        self.env.update(FAKE_REVIEW="issues,pass", FAKE_REVIEW_BY="codex")
        self.answers(one=[{**DONE, "write": {"a.py": "1\n"}}, {**DONE, "write": {"a.py": "2\n"}}])
        piece = self.add("one", mode="write")
        self.q("nod")
        self.run_list()
        rid = self.item(piece)["run"]
        fix = ledger.load_run(self.p, rid)
        first = fix["resumed_from"]
        self.assertEqual((fix["review_round"], fix["resume_chain"], fix["queue_dispatch_id"]), (1, 1, first))
        self.assertEqual((fix["dispatch_id"], fix["attempts"][0]["dispatch_id"]), (rid, rid))
        fix.update(state="interrupted", kind="interrupted", ok=False, result=None)
        fix.pop("review_of")  # the parent did not get to tag the fix or write its id back to the list
        ledger.write_record(self.p.runs / rid, fix)
        os.utime(self.p.runs / rid / "run.json", (time.time() - 60,) * 2)
        wq.update(self.work, piece, status="doing", run=first, live=first)
        [row] = self.ask("look")["jobs"]
        self.assertEqual(("go_on" in row["can"], " run`" in row["proof_why"]), (False, True))
        self.assertEqual(row["id"], first)
        self.no("cannot", "go_on", job=first, seen=row["rev"], request_id="second-start")
        ledger.write_record(self.p.runs / rid, {**fix, "dispatch_id": first})
        self.no("unreadable", "job", id=rid)

    def test_without_a_yes_the_question_is_the_run_s_own(self):
        self.answers(asks=[ASKS, DONE])
        self.add("asks")
        self.q("run", "--from", "claude")
        look = self.ask("look")
        [need], [row] = look["needs"], look["jobs"]
        self.assertEqual(("ccx resume" in need["yourself"], "go_on" in row["can"]), (True, True))
        self.assertTrue("FILE" in need["yourself"] and "in place of the dots" not in need["yourself"], need["yourself"])

    def test_retrying_an_unstarted_answer_still_requires_a_readable_queue(self):
        self.answers(asks=[ASKS, DONE])
        self.add("asks")
        self.q("run", "--from", "claude")
        [need] = self.ask("look")["needs"]
        answer = {"need": need["id"], "say": "euro", "request_id": "interrupted"}
        with mock.patch("ccx.apistart.Starts.run", return_value={"state": "not started", "why": "interrupted"}) as start:
            self.no("cannot", "answer", **answer)
            start.assert_called_once()
            with wq.journal(self.work, self.p).open("ab") as f:
                f.write(b'{"ev":"update","id":"q1","status":\n')
            self.no("cannot", "answer", **answer)
            start.assert_called_once()

    def test_a_piece_at_its_limit_goes_on_with_its_list(self):
        self.nobody_else()
        self.env["FAKE_STATUS_CLAUDE"] = "quota"
        self.answers(one=[DONE])
        self.add("one")
        self.q("nod")
        self.run_list(2)
        look = self.ask("look")
        [need] = [n for n in look["needs"] if n["kind"] == "out_of_quota"]
        self.assertIn(" run`", need["yourself"])
        self.assertNotIn("resume", need["yourself"])

    def test_a_list_between_two_pieces_is_stopped_with_its_project(self):
        self.add("one")
        self.q("nod")
        qid = "q-" + "4" * 32
        going = subprocess.Popen([sys.executable, "-c", f"""if 1:
            import sys, time
            from pathlib import Path
            sys.path.insert(0, {str(ROOT)!r})
            from ccx import stop
            from ccx.config import paths
            with stop.queue_runner(paths(), {qid!r}, Path({str(self.work)!r})) as asked:
                print("up", flush=True)
                while not asked.exists():
                    time.sleep(0.05)
            """], env=self.env, stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: going.poll() is None and going.kill())
        self.assertEqual(going.stdout.readline().strip(), "up")
        self.assertEqual(self.ask("stop", project=self.pid, request_id="s"), {"stopped": [], "stopping": [], "failed": []})
        going.wait(30)
        going.stdout.close()
        self.assertTrue(wq.load(self.work)["meta"]["stopped"])
        with mock.patch.object(stop, "queue_runners", lambda p: {qid: self.work}), mock.patch.object(stop, "queue_runs", lambda p, q: True), \
                mock.patch.object(stop, "stop_for_cli", side_effect=OSError("no")):
            for which in {"project": self.pid}, {"all": True}:
                for _ in range(2):                          # it still works, and the answer has no place for it, sent again neither
                    self.no("cannot", "stop", **which, request_id=f"t{len(which)}{[*which][0]}")


if __name__ == "__main__":
    unittest.main()
