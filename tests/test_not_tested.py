"""`[check] sensitivity = "reach"`: work whose check passes without it too is not called done, whoever reviewed it, and
every place that shows a job says the same. Real Git and commands in disposable folders, fake agent CLIs."""
import json
import os
import subprocess
import sys
from types import SimpleNamespace
from unittest import mock

import pytest

from ccx import api as interface
from ccx import apispec, assessment, desk_events, lang, leadview, mcp_jobs, needsyou, workbench
from ccx.api import Caller
from ccx.config import Paths
from test_adapters import AdapterEnv
from test_check_baseline import git
from test_mcp_jobs import SERVER
from test_queue_rejected_1224 import RejectEnv

PY = f'"{sys.executable}"'
FILES = {".gitignore": ".ccx/\n__pycache__/\n", "README.md": "Shop\n",
         "page.py": "def page():\n    return 'hello'\n",
         "check_total.py": "from total import total\nassert total([1, 2]) == 3\nprint('1 test passed')\n",
         "check_page.py": "from page import page\nassert 'footer' in page()\nprint('1 test passed')\n",
         "total.py": "def total(xs):\n    n = 0\n    for x in xs:\n        n = n + x\n    return n\n"}
FOOTER = "page.py=def page():\n    return 'hello footer'\n"
TIDY = "total.py=def total(xs):\n    return sum(xs)\n"
UNRELATED, OWN = f"{PY} check_total.py", f"{PY} check_page.py"


class Env(AdapterEnv):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        self.fresh()
        self.state = self.hub.parent / "state"
        subprocess.run([*SERVER, "init", "--state", str(self.state), "--project", str(self.work), "--room", "one", "--members", "claude", "x"],
                       check=True, capture_output=True)
        self.j("config", "set", "check.sensitivity", "reach")

    def fresh(self):
        self.work.mkdir(parents=True, exist_ok=True)
        for name, text in FILES.items():
            (self.work / name).write_text(text, encoding="utf-8", newline="")
        if not (self.work / ".git").exists():
            git(self.work, "init", "-q")
            git(self.work, "config", "core.autocrlf", "false")
            git(self.work, "add", ".")
            git(self.work, "commit", "-qm", "start")

    def go(self, write=FOOTER, check=UNRELATED, review="on", **env):
        self.fresh()
        out = self.j("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--mode", "write", "--review", review, "--no-fallback",
                     *(("--check", check) if check else ()), "do it", env={"FAKE_WRITE": write, **env})
        return out, self.rec(out["run_id"])

    def mcp(self, rec):
        with mock.patch.dict(os.environ, self.env, clear=True):
            return mcp_jobs.Jobs(self.state, "one", "claude", "write")._short(rec["run_id"], rec, False)

    def api(self, rec, lang="en"):
        answer = interface.Api(self.p).call("job", {"id": rec["run_id"], "trial": True, "lang": lang}, Caller("person"))
        self.assertEqual(apispec.answer_faults(apispec.load(), "job", answer), [])
        return answer["data"]["job"]

    def desk(self, rec):
        task, = [t for t in workbench.Desk(self.p, self.work, 7).snapshot()["tasks"] if t["run_id"] == rec["run_id"]]
        entry = SimpleNamespace(row=task, record=rec, item=None, parent=None, verdict=None)
        return task["status"], desk_events._state(self.p, entry, rec["ts"])

    def told(self, rec):
        """What each place calls it: command line, overview, MCP, the interface behind the chat page, workbench."""
        shown = self.j("show", rec["run_id"])
        job = self.api(rec)
        return (shown["headline"], leadview.record_headline(rec), self.mcp(rec)["state"], job["state"], job["proof"], *self.desk(rec)[0:1],
                self.desk(rec)[1]["state"])


class TestOneJob(Env):
    def test_a_footer_its_check_never_looks_at_is_not_verified_whoever_reviewed_it(self):
        for review in ("on", "off"):
            with self.subTest(review=review):
                out, rec = self.go(review=review)
                self.assertEqual((out["check"]["passed"], out["check"]["reached"]), (True, "no"))
                self.assertEqual(assessment.review_status(rec), "passed" if review == "on" else "missing")
                self.assertEqual(out["headline"], "UNVERIFIED")
                self.assertEqual(self.told(rec), ("UNVERIFIED", "UNVERIFIED", "not verified", "said_done", "not_tested", "unverified", "said_done"))
                # not a failure: it ends well, nobody is sent to do it again, and the person is told what to do
                self.assertEqual((out["ok"], out["status"], len(rec["attempts"])), (True, "done", 1))
                self.assertTrue(out["needs_lead"].startswith("not_tested: "), out["needs_lead"])
                for said in (out["needs_lead"], self.mcp(rec)["not_verified"]):
                    self.assertIn("without this change", said)
                    self.assertIn(f"ccx verify {rec['run_id']} --ok 1", said)
                self.assertIn("needs_lead=not_tested", out["recap"])

    def test_the_interface_says_why_and_who_reviewed_it(self):
        _, rec = self.go()
        for lang, name, why in (("en", "claude", "passes without this change too"), ("zh", "claude", "拿掉这次改动")):
            said = self.api(rec, lang)["proof_why"]
            self.assertIn(name, said)
            self.assertIn(why, said)
        _, rec = self.go(review="off")
        self.assertIn("nobody reviewed it", self.api(rec)["proof_why"])
        self.assertIn("没有别人审", self.api(rec, "zh")["proof_why"])

    def test_the_person_is_told_what_to_look_at(self):
        _, rec = self.go()
        act = needsyou._act(rec, None, rec["ts"], None)
        self.assertEqual((act["kind"], act["why"]), ("review", ["w_not_tested", {}]))
        self.assertIn(["ccx", "verify", rec["run_id"], "--ok", "1"], [b["cmd"].split() for b in act["buttons"]])
        words = json.loads(lang.STRINGS.read_text(encoding="utf-8"))
        self.assertTrue(all("w_not_tested" in words[k] for k in ("zh", "en")))

    def test_the_lines_for_a_person_do_not_begin_with_done_alone(self):
        from ccx.receipt import human_summary
        out, rec = self.go()
        first, _, after = human_summary(rec, out)
        self.assertTrue(first.startswith("Result: done, but not verified"), first)
        self.assertIn(f"ccx verify {rec['run_id']} --ok 1", after)

    def test_tidying_is_no_failure_and_the_persons_yes_finishes_it(self):
        out, rec = self.go(TIDY)
        self.assertEqual((out["ok"], out.get("kind"), out["headline"], len(rec["attempts"])), (True, None, "UNVERIFIED", 1))
        self.assertIn("normal", out["needs_lead"])
        for text in (out["recap"], out["needs_lead"], self.api(rec)["proof_why"], self.mcp(rec)["not_verified"]):
            self.assertNotIn("fail ", text.lower())
        self.j("verify", rec["run_id"], "--ok", "1")
        rec = self.rec(rec["run_id"])
        self.assertEqual((self.j("show", rec["run_id"])["headline"], self.mcp(rec)["state"], self.api(rec)["taken"]), ("DONE", "done", "yes"))
        self.assertNotIn("not_verified", self.mcp(rec))

    def test_a_check_that_tests_it_is_done_as_before(self):
        out, rec = self.go(check=OWN)
        self.assertEqual((out["check"]["reached"], out["headline"]), ("yes", "DONE"))
        self.assertEqual(self.told(rec), ("DONE", "DONE", "done", "done", "reviewed", "review", "checked"))
        self.assertNotIn("needs_lead", out)

    def test_what_could_not_be_told_is_never_called_not_tested(self):
        """Only documents changed, or no check at all: another thing than a check that missed the change."""
        out, rec = self.go("README.md=Our shop\n")
        self.assertEqual((out["check"]["reached"], out["headline"], self.api(rec)["proof"], self.mcp(rec)["state"]),
                         ("unknown", "DONE", "reviewed", "done"))
        self.assertNotIn("needs_lead", out)
        for review, headline, proof in (("on", "DONE", "reviewed"), ("off", "UNVERIFIED", "not_reviewed")):
            out, rec = self.go(check=None, review=review)
            self.assertEqual((out["ok"], out["headline"], self.api(rec)["proof"], self.mcp(rec)["state"]), (True, headline, proof, "done"))
            self.assertNotIn("not_tested", str(out.get("needs_lead")))

    def test_as_shipped_nothing_changes(self):
        self.j("config", "set", "check.sensitivity", "off")
        out, rec = self.go()
        self.assertNotIn("reached", out["check"])
        self.assertEqual(self.told(rec), ("DONE", "DONE", "done", "done", "reviewed", "review", "checked"))

    def test_only_the_check_runs_again_and_no_ai(self):
        """What it costs: one more run of the check when it says no, two when it says yes. The same AIs are asked as without it."""
        for check, more in ((UNRELATED, 1), (OWN, 2)):
            asked = {}
            for setting, extra in (("off", 0), ("reach", more)):
                with self.subTest(check=check, setting=setting):
                    self.j("config", "set", "check.sensitivity", setting)
                    count = self.root_file("ran.txt")
                    self.fresh()
                    (self.work / "count.py").write_text(
                        f"open({str(count)!r}, 'a').write('x')\nexec(open({check.split()[-1]!r}).read())\n", encoding="utf-8")
                    before = len(self.calls())
                    self.go(check=f"{PY} count.py")
                    asked[setting] = [c["agent"] for c in self.calls()[before:]]
                    self.assertEqual(len(count.read_text()), 1 + extra)
            self.assertEqual(asked["off"], asked["reach"])

    def test_it_has_no_other_ai_review_the_work(self):
        """`--review auto`: who reviews is settled while the check runs. Only where the review waits for the check is one asked."""
        (self.work / "test_page.py").write_text("import unittest\nimport page\nclass T(unittest.TestCase):\n    def test(self):\n"
                                                "        self.assertTrue(page.page())\n", encoding="utf-8", newline="")
        git(self.work, "add", "test_page.py")
        git(self.work, "commit", "-qm", "a test that names the page and does not look for a footer")
        for baseline, setting, asked in (("off", "off", ["codex"]), ("off", "reach", ["codex"]), ("on_fail", "off", ["codex"]),
                                         ("on_fail", "reach", ["codex", "claude"])):
            with self.subTest(baseline=baseline, setting=setting):
                self.j("config", "set", "check.baseline", baseline)
                self.j("config", "set", "check.sensitivity", setting)
                before = len(self.calls())
                out, _ = self.go(check=f"{PY} -m unittest test_page.py", review="auto", FAKE_FILES_CHANGED="page.py")
                self.assertEqual(out["headline"], "UNVERIFIED" if setting == "reach" else "DONE")
                self.assertEqual(list(dict.fromkeys(c["agent"] for c in self.calls()[before:])), asked)

    def root_file(self, name):
        path = self.hub.parent / name
        path.unlink(missing_ok=True)
        return path


class TestSeveral(Env):
    def test_pieces_done_together_say_it_each_for_itself(self):
        brief = {"to": "codex", "tier": "T1", "mode": "write", "review": "on", "minutes": 2, "cwd": str(self.work)}
        self.p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
        self.p.user_tiers.write_text(f"[check]\nplan_commands = [{json.dumps(UNRELATED)}, {json.dumps(OWN)}]\n", encoding="utf-8")
        tasks = self.hub.parent / "tasks.json"
        tasks.write_text(json.dumps({"tasks": [{"id": "a", "brief": "a footer", "check": UNRELATED, "paths": ["page.py"], **brief},
                                               {"id": "b", "brief": "its words", "check": OWN, "paths": ["words.py"], **brief}]}), encoding="utf-8")
        self.env.update(FAKE_WRITE=FOOTER, FAKE_SUMMARY="[a] done: x\n[b] done: y")
        a, b = self.j("batch", str(tasks), "--from", "claude", "--merge")["results"]
        self.assertEqual((a["merged_run"], a["ok"], b["ok"]), (b["merged_run"], True, True))
        self.assertEqual((a["check"].get("reached"), b["check"].get("reached")), ("no", "yes"))
        self.assertEqual((leadview.receipt_headline(a), leadview.receipt_headline(b)), ("UNVERIFIED", "DONE"))
        self.assertEqual((a["needs_lead"].split(":")[0], b.get("needs_lead")), ("not_tested", None))


class TestQueue(RejectEnv):
    def test_the_list_goes_on_and_its_end_names_what_was_not_tested(self):
        for name, text in FILES.items():
            (self.work / name).write_text(text, encoding="utf-8", newline="")
        for args in (["init", "-q"], ["config", "core.autocrlf", "false"], ["add", "."],
                     ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "start"]):
            subprocess.run(["git", *args], cwd=self.work, check=True, capture_output=True)
        self.j("config", "set", "check.sensitivity", "reach")
        self.env["FAKE_WRITE"] = FOOTER
        a = self.q("add", "footer", "--brief", "add a footer", "--mode", "write", "--to", "codex", "--check", UNRELATED)["id"]
        b = self.q("add", "next", "--brief", "read it", "--mode", "read", "--dep", a, "--to", "codex")["id"]
        out = self.q("run")
        self.assertEqual([(r["id"], r["status"]) for r in out["results"]], [(a, "done"), (b, "done")])     # what waits for it goes on
        self.assertEqual(out["not_tested"], [a])
        self.assertIn(f"`ccx q done {a} --ok 1`", out["next"])
        self.assertIn("not verified", self.row(a))
        self.assertIn(f"ccx q done {a} --ok 1", self.row(a))
        self.assertNotIn("not verified", self.row(b))
        self.q("done", a, "--ok", "1")
        self.assertNotIn("not verified", self.row(a))
        self.assertNotIn("not_tested", self.q("run"))


if __name__ == "__main__":
    pytest.main([__file__])
