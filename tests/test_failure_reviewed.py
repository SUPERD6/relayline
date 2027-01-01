"""A check whose report says that a test failed, though the command ended with exit code 0 (`pytest -q | tail -5`), is no pass,
and a review that passed the work does not make it one: somebody looks, and until then nothing that builds on the work starts.
Real Git and commands in disposable folders, fake agent CLIs."""
import json
import subprocess

from ccx import assessment, lang, leadview, needsyou, queuerules, verdicts
from ccx.delegate import _settled
from test_not_tested import FILES, FOOTER, OWN, PY, Env as NotTested
from test_queue_rejected_1224 import RejectEnv

FAILS = "import unittest\n\n\nclass A(unittest.TestCase):\n    def test_a(self):\n        self.fail('no')\n\n\nunittest.main()\n"
HIDES = f'{PY} -B test_bad.py || {PY} -c "pass"'          # as `|| true`, where there is no `true`
SAID = "its report says that a test failed (FAILED (failures=1)"


class Env(NotTested):
    def setUp(self):
        super().setUp()
        (self.work / "test_bad.py").write_text(FAILS, encoding="utf-8", newline="")
        self.j("config", "set", "check.sensitivity", "off")


class TestARun(Env):
    def test_a_review_that_passed_does_not_make_up_for_it(self):
        for review in ("on", "off"):
            with self.subTest(review=review):
                out, rec = self.go(check=HIDES, review=review)
                self.assertEqual((rec["check"]["exit"], rec["check"]["passed"]), (0, True))
                self.assertEqual(assessment.review_status(rec), "passed" if review == "on" else "missing")
                self.assertIsNone(assessment.evidence_source(rec))
                self.assertEqual((out["headline"], out["ok"]), ("UNVERIFIED", True))                # no failure: nobody does it again
                self.assertEqual(self.told(rec)[:5], ("UNVERIFIED", "UNVERIFIED", "not verified", "said_done", "not_tested"))
                self.assertIn(SAID, out["needs_lead"])
                self.assertIn(f"ccx verify {rec['run_id']} --ok 1", out["needs_lead"])
                self.j("verify", rec["run_id"], "--ok", "1")
                self.assertEqual(self.told(self.rec(rec["run_id"]))[:3], ("DONE", "DONE", "done"))
                # what its piece of a queue becomes when that is written down later (`ccx q resume`)
                self.assertEqual([verdicts.how_it_ended(r)[0] for r in (rec, self.rec(rec["run_id"]))], ["unverified", "done"])

    def test_each_place_says_why(self):
        _, rec = self.go(check=HIDES)
        job = self.api(rec)
        self.assertEqual((job["check"], job["review"], job.get("reached")), ("unconfirmed", "passed", None))
        self.assertIn("the check reports a failed test", job["proof_why"])
        self.assertIn("有测试没过", self.api(rec, "zh")["proof_why"])
        act = needsyou._act(rec, None, rec["ts"], None)
        self.assertEqual((act["kind"], act["why"]), ("review", ["w_failed_anyway", {}]))
        for words in json.loads(lang.STRINGS.read_text(encoding="utf-8")).values():
            self.assertTrue(words["w_failed_anyway"] and words["api_why_failed_anyway"])
        self.assertIn("有测试没过", self.desk(rec)[1]["summary"])
        self.assertTrue(_settled(rec))                       # another company looked at it: the next review need not begin there

    def test_the_same_check_where_the_test_passes_is_done(self):
        (self.work / "test_bad.py").write_text(FAILS.replace("self.fail('no')", "pass"), encoding="utf-8", newline="")
        out, rec = self.go(check=HIDES)
        self.assertEqual((out["headline"], rec["check"]["passed"]), ("DONE", True))
        self.assertEqual(self.told(rec)[:5], ("DONE", "DONE", "done", "done", "reviewed"))


class TestSeveral(Env):
    def batch(self, *pieces, **env):
        brief = {"to": "codex", "tier": "T1", "mode": "write", "review": "on", "minutes": 2, "cwd": str(self.work)}
        self.p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
        self.p.user_tiers.write_text(f"[check]\nplan_commands = [{json.dumps(HIDES)}, {json.dumps(OWN)}]\n", encoding="utf-8")
        tasks = self.hub.parent / "tasks.json"
        tasks.write_text(json.dumps({"tasks": [{"id": i, "brief": i, "check": check, "paths": [path], **brief} for i, check, path in pieces]}),
                         encoding="utf-8")
        self.env.update(FAKE_SUMMARY="\n".join(f"[{i}] done: x" for i, *_ in pieces), **env)
        r = self.ccx("batch", str(tasks), "--from", "claude", "--merge")
        return json.loads(r.stdout)["results"]

    def test_pieces_done_together_say_it_each_for_itself(self):
        a, b = self.batch(("a", HIDES, "side.py"), ("b", OWN, "page.py"), FAKE_WRITE=FOOTER + ";side.py=x = 1")
        self.assertEqual((a["merged_run"], a["ok"], b["ok"], a["kind"]), (b["merged_run"], False, True, "unverified"))
        self.assertIn(SAID, a["hint"])
        self.assertEqual((a["merged_with"], b["merged_with"]), (["a", "b"], ["a", "b"]))
        self.assertEqual(leadview.receipt_headline(b), "DONE")
        rec = self.rec(a["merged_run"])
        self.assertEqual((assessment.review_status(rec), rec["pieces_failed_anyway"]), ("passed", ["a"]))
        self.assertEqual(self.told(rec)[:5], ("UNVERIFIED", "UNVERIFIED", "not verified", "said_done", "not_tested"))
        self.assertIn("the check of a reports a failed test", assessment.not_verified(rec))
        self.j("verify", rec["run_id"], "--ok", "1")
        self.assertEqual(self.told(self.rec(rec["run_id"]))[:3], ("DONE", "DONE", "done"))

    def test_put_right_by_the_run_that_went_on_nothing_of_it_stays(self):
        """`b` fails and sends the work back once; the tests of `a` pass from then on."""
        right = FAILS.replace("self.fail('no')", "pass").replace("\n\n\n", "\n")
        a, b = self.batch(("a", HIDES, "test_bad.py"), ("b", OWN, "page.py"), FAKE_WRITE="side.py=x = 1", FAKE_WRITE_RESUMED=FOOTER + ";test_bad.py=" + right)
        self.assertEqual((a["ok"], b["ok"]), (True, True), (a, b))
        fix = self.rec(b["piece_fix"])
        self.assertNotIn("pieces_failed_anyway", fix)
        self.assertEqual(self.told(fix)[2:5], ("done", "done", "reviewed"))            # its headline names the edited test

    def test_the_run_that_put_another_piece_right_says_it_too(self):
        a, b = self.batch(("a", HIDES, "side.py"), ("b", OWN, "page.py"), FAKE_WRITE="side.py=x = 1", FAKE_WRITE_RESUMED=FOOTER)
        self.assertEqual((a["ok"], b["ok"]), (False, True))
        fix = self.rec(b["piece_fix"])
        self.assertEqual(fix["pieces_failed_anyway"], ["a"])
        self.assertEqual(self.told(fix)[:5], ("UNVERIFIED", "UNVERIFIED", "not verified", "said_done", "not_tested"))
        self.assertIn(f"ccx verify {fix['run_id']} --ok 1", a["needs_lead"])


class TestQueue(RejectEnv):
    def setUp(self):
        super().setUp()
        for name, text in {**FILES, "test_bad.py": FAILS}.items():
            (self.work / name).write_text(text, encoding="utf-8", newline="")
        for args in (["init", "-q"], ["config", "core.autocrlf", "false"], ["add", "."],
                     ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "start"], ["checkout", "-qb", "work"]):
            subprocess.run(["git", *args], cwd=self.work, check=True, capture_output=True)
        self.env["FAKE_WRITE"] = FOOTER

    def add(self, name, *more, check=HIDES):
        return self.q("add", name, "--brief", f"do {name}", "--mode", "write", "--to", "codex", "--check", check, *more)["id"]

    def test_what_waits_for_it_does_not_start(self):
        a = self.add("one")
        b = self.add("two", "--dep", a)
        self.q("run")
        rec = self.rec(self.items()[a]["run"])
        self.assertEqual(assessment.review_status(rec), "passed")
        self.assertEqual((self.items()[a]["status"], self.items()[b]["status"]), ("unverified", "todo"))
        self.assertNotIn("run", self.items()[b])
        self.assertIn(SAID, self.row(a))
        self.assertIn(f"ccx q accept {a}", self.row(a))
        self.assertEqual(self.ready(), [])
        # a review that comes later says no more than one that came at once
        queuerules.late_review(rec)
        self.assertEqual(self.items()[a]["status"], "unverified")
        # somebody looked
        self.j("verify", rec["run_id"], "--ok", "1")
        self.assertEqual((self.items()[a]["status"], self.ready()), ("done", [b]))

    def test_gone_on_with_after_it_was_done_the_list_says_what_failed(self):
        a, b = self.add("one", check=OWN), self.add("two", check=OWN)
        self.q("run")
        self.assertEqual(self.items()[a]["status"], "done")
        self.j("resume", self.items()[a]["run"], "--check", HIDES, "go on", env={"FAKE_WRITE": FOOTER + "# more\n"})
        self.assertIn("not verified: its check reports a failed test", self.row(a))
        self.assertIn(f"{a}: done, but not verified: its check reports a failed test", self.q("run")["next"])
        out = self.accept("--all-ready")
        self.assertEqual([x["id"] for x in out["accepted"]], [b])
        left, = out["left_unverified"]
        self.assertEqual((left["id"], left["why"].split(";")[0]), (a, "its check reports a failed test"))

    def test_named_it_is_accepted_and_with_all_that_is_ready_it_is_not(self):
        a, b = self.add("one"), self.add("two", check=OWN)
        self.q("run")
        out = self.accept("--all-ready")
        self.assertEqual(([x["id"] for x in out["accepted"]], [x["id"] for x in out["left_unverified"]]), ([b], [a]))
        self.assertEqual([x["id"] for x in self.accept(a)["accepted"]], [a])
