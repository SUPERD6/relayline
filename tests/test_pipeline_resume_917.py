"""#917 PR E: `ccx stop w-...` stops a `ccx way --preset` pipeline, `ccx resume w-...` goes on from where it stopped.

Only fake CLIs run, as real processes: a stage's `note` carries HANGONCE[key] (tests/fakes/fake_marks.py), so that
stage's first call waits until `ccx stop` ends it, or until the test ends the ccx process it started itself (its pid
is the Popen's). The stages that passed must not run again: the runs of each stage are counted from the run records."""
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ccx import pipeline, pipeline_lock, pipeline_resume  # noqa: E402
from ccx.config import Paths  # noqa: E402
from ccx.runners import pid_alive  # noqa: E402
from test_pipeline_run_917 import Base  # noqa: E402

PY_OK = f'"{sys.executable}" -c 0'


def preset(plan="", build="", review="", docs="") -> str:
    def stage(kind, note):
        return f'{{ kind = "{kind}"' + (f', note = "{note}"' if note else "") + " }"
    return (f'[presets.s]\nstages = [{stage("plan", plan)}, {stage("build", build)}, {stage("review", review)}, '
            f'{stage("docs", docs)}]\n')


class StopResume(Base):
    def setUp(self):
        super().setUp()
        self.env["FAKE_HANG_ONCE_S"] = "60"
        self.procs: list[subprocess.Popen] = []

    def tearDown(self):
        for proc in self.procs:                   # only what this test started, by its recorded process
            if proc.poll() is None:
                proc.kill()
            proc.communicate(timeout=60)
        super().tearDown()

    def start(self, *args, env=None):
        proc = subprocess.Popen([sys.executable, str(self.ccx_entrypoint), "way", "--from", "claude", "--cwd",
                                 str(self.work), "--preset", "s", "--yes", *args, "change x to 2"], cwd=self.work,
                                env={**self.env, **(env or {})}, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8")
        self.procs.append(proc)
        return proc

    def wait_for(self, what, timeout=90.0):
        end = time.time() + timeout
        while time.time() < end:
            got = what()
            if got:
                return got
            time.sleep(0.2)
        self.fail(f"waited {timeout}s for {what}")

    def hanging(self, key):
        self.wait_for(lambda: (self.log.parent / f"fake-hang-{key}").exists())
        time.sleep(0.5)                           # it is in the wait now (the files before it are written)

    def wid(self):
        d = self.hub / "ccx" / "ways"
        return self.wait_for(lambda: next((x.name for x in d.iterdir()), None) if d.exists() else None)

    def ended(self, proc, code=1):
        out, err = proc.communicate(timeout=120)
        self.assertEqual(proc.returncode, code, out + err)
        return json.loads(out)

    def cli(self, *args, code=0):
        r = self.ccx(*args, env=self.env)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        return json.loads(r.stdout)

    def per_stage(self, wid):
        n = Counter()
        for f in (self.hub / "ccx" / "runs").glob("*/run.json"):
            rec = json.loads(f.read_text(encoding="utf-8"))
            if (rec.get("pipeline") or {}).get("id") == wid:
                n[rec["pipeline"]["stage"]] += 1
        return dict(n)

    def stop_at(self, stage, key, **conf):
        """Start the pipeline, stop it with `ccx stop w-...` while `stage` waits, and return its id."""
        self.conf(preset(**{stage: f"HANGONCE[{key}]", **conf}))
        proc = self.start()
        self.hanging(key)
        wid = self.wid()
        res = self.cli("stop", wid)
        self.assertEqual((res["stopped"], res["stage"], res["state"]), (True, stage, "stopped"), res)
        self.assertEqual(res["resume"], f"ccx resume {wid}")
        out = self.ended(proc)
        self.assertEqual((out["state"], out["stopped_at"], out["resume"]), ("stopped", stage, f"ccx resume {wid}"))
        return wid

    def costs_add_up(self, out):
        self.assertAlmostEqual(out["usd"], round(sum(s["usd"] for s in out["stages"]), 6), places=6)
        self.assertEqual(len({s["run_id"] for s in out["stages"]}), len(out["stages"]))    # no run counted twice


class TestEachStage(StopResume):
    def check_stage(self, stage, key):
        wid = self.stop_at(stage, key)
        before = self.per_stage(wid)
        out = self.cli("resume", wid)
        self.assertEqual((out["state"], out["pipeline"]), ("done", wid))
        after = self.per_stage(wid)
        order = ["plan", "build", "review", "docs"]
        for s in order[:order.index(stage)]:
            self.assertEqual(after[s], 1, after)              # the stages that passed did not run again
        self.assertEqual(after[stage], before[stage] + 1, after)        # the stopped one went on once
        row = [s for s in out["stages"] if s["stage"] == stage][-1]
        self.assertEqual(self.rec(row["run_id"])["resumed_from"], row["continued_from"])
        self.costs_add_up(out)
        return out

    def test_plan(self):
        self.check_stage("plan", "p")

    def test_build(self):
        out = self.check_stage("build", "b")
        self.assertEqual((self.work / "a.py").read_text(encoding="utf-8"), "x = 2\n")
        self.assertTrue(out["undo"][0].startswith("ccx undo "))

    def test_review(self):
        self.check_stage("review", "r")

    def test_docs(self):
        wid = self.stop_at("docs", "d", docs="WRITE[README.md=x is 2] HANGONCE[d]")
        out = self.cli("resume", wid)
        self.assertEqual(out["state"], "done")
        self.assertEqual(self.per_stage(wid), {"plan": 1, "build": 1, "review": 1, "docs": 2})


class TestCutOff(StopResume):
    def test_the_ccx_process_killed_mid_stage_can_go_on(self):
        self.env["FAKE_HANG_ONCE_S"] = "8"
        self.conf(preset(build="HANGONCE[b]"))
        proc = self.start()
        self.hanging("b")
        wid = self.wid()
        def builder_pid():                         # waited for: run.json may be there before the pid is in it
            for f in (self.hub / "ccx" / "runs").glob("*/run.json"):
                try:
                    rec = json.loads(f.read_text(encoding="utf-8"))
                except ValueError:                 # being written
                    continue
                if (rec.get("pipeline") or {}).get("stage") == "build" and rec.get("pid"):
                    return rec["pid"]
            return None
        pid = self.wait_for(builder_pid)
        proc.kill()                                # the ccx process this test started, by its own handle
        proc.communicate(timeout=60)
        self.wait_for(lambda: not pid_alive(pid), timeout=60)   # the fake builder ends after its wait
        saved = json.loads((self.hub / "ccx" / "ways" / wid / "pipeline.json").read_text(encoding="utf-8"))
        self.assertEqual((saved["state"], saved["progress"]["running"]["stage"]), ("running", "build"))
        for f in (self.hub / "ccx" / "runs").glob("*/run.json"):     # #1656: what a run ended with Ctrl+C notes
            rec = json.loads(f.read_text(encoding="utf-8"))
            if (rec.get("pipeline") or {}).get("stage") == "build":
                f.write_text(json.dumps({**rec, "git_config_changed": ["core.hookspath"]}), encoding="utf-8")
        # the builder wrote a.py before it was cut off: that is not as the pipeline left the tree, so it asks first
        ask = self.cli("resume", wid, code=1)
        self.assertEqual((ask["ran"], ask["needs_yes"]), (False, True))
        self.assertEqual(ask["to_agree"][0]["files"], ["a.py"])
        self.assertIn("cut off", ask["to_agree"][0]["why"])
        self.assertEqual(self.per_stage(wid), {"plan": 1, "build": 1})
        out = self.cli("resume", wid, "--yes")
        self.assertEqual(out["state"], "done")
        self.assertEqual(self.per_stage(wid), {"plan": 1, "build": 2, "review": 1, "docs": 1})
        cut = [s for s in out["stages"] if s.get("cut_off")]
        self.assertEqual(cut[0]["git_config_changed"], ["core.hookspath"])
        self.assertEqual([s["stage"] for s in cut], ["build"])
        self.assertEqual(out["resumes"][0]["accepted_changes"], ["a.py"])
        self.assertTrue(out["outside_changes_accepted"])
        self.assertTrue(any("accepted changes made outside the pipeline" in x for x in pipeline.receipt_lines(out)))
        self.costs_add_up(out)


class TestWhatChangedMeanwhile(StopResume):
    def test_a_hand_edit_stops_it_until_yes_and_the_check_runs_first(self):
        wid = self.stop_at("review", "r")
        (self.work / "a.py").write_text("x = 3\n", encoding="utf-8")
        ask = self.cli("resume", wid, code=1)
        self.assertEqual((ask["needs_yes"], ask["to_agree"][0]["files"]), (True, ["a.py"]))
        self.assertEqual(self.per_stage(wid), {"plan": 1, "build": 1, "review": 1})
        out = self.cli("resume", wid, "--yes")
        self.assertEqual(out["state"], "done")
        self.assertEqual(out["resumes"][0]["accepted_changes"], ["a.py"])

    def test_the_reviewer_gets_their_names_on_one_line(self):
        wid = self.stop_at("review", "r")
        (self.work / "c`.py").write_text("x = 3\n", encoding="utf-8")
        out = self.cli("resume", wid, "--yes")
        self.assertEqual(out["resumes"][0]["accepted_changes"], ["c`.py"])
        said = (self.hub / "ccx" / "ways" / wid / "review.continued.brief.md").read_text(encoding="utf-8")
        self.assertIn("(review the builder's change, not these): c'.py", said)

    def test_with_a_check_a_failing_tree_stops_before_anything_runs(self):
        check = f'"{sys.executable}" -c "import os,sys; sys.exit(os.path.exists(\'BAD\') and \'no ZAI_API_KEY\')"'
        self.env["ZAI_API_KEY"] = "fake-zai"
        self.conf(preset(review="HANGONCE[r]"))
        proc = self.start("--check", check)
        self.hanging("r")
        wid = self.wid()
        self.cli("stop", wid)
        self.ended(proc)
        (self.work / "BAD").write_text("x", encoding="utf-8")
        out = self.cli("resume", wid, "--yes", code=1)
        self.assertEqual((out["state"], out["stopped_at"]), ("failed", "review"))
        self.assertIn("the check failed on the working tree", out["why"])
        self.assertIn("failed without ZAI_API_KEY", out["why"])       # what ccx took out, and how to pass it
        self.assertEqual(out["resumes"][-1]["check"], "failed")
        self.assertEqual(self.per_stage(wid), {"plan": 1, "build": 1, "review": 1})
        (self.work / "BAD").unlink()               # put back: the tree is as the pipeline left it, no --yes needed
        out = self.cli("resume", wid)
        self.assertEqual((out["state"], out["headline"]), ("done", "DONE"))

    def test_a_stage_still_to_come_set_up_otherwise_needs_yes(self):
        wid = self.stop_at("plan", "p")
        self.conf(preset(plan="HANGONCE[p]").replace('{ kind = "build" }',
                                                     '{ kind = "build", use = "codex:gpt-6.1-sol:high" }'))
        ask = self.cli("resume", wid, code=1)
        self.assertEqual(ask["to_agree"][0]["changes"], ["build: codex:gpt-6.1-sol:medium -> codex:gpt-6.1-sol:high"])
        out = self.cli("resume", wid, "--yes")
        self.assertEqual(next(s["who"] for s in out["stages"] if s["stage"] == "build"), "codex:gpt-6.1-sol:high")


CHECK = """import os, time
mark, slow = os.environ.get("CHECK_MARK"), os.environ.get("CHECK_SLOW")
if os.path.exists("README.md") and slow and os.path.exists(slow):   # only the check after the docs stage waits
    open(mark, "w").close()
    end = time.time() + 60
    while os.path.exists(slow) and time.time() < end:
        time.sleep(0.2)
"""


class TestStopDuringTheCheckAfterDocs(StopResume):
    def test_only_the_check_runs_again(self):
        (self.work / "chk.py").write_text(CHECK, encoding="utf-8")
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run([*g, "add", "chk.py"], cwd=self.work, check=True)
        subprocess.run([*g, "commit", "-qm", "check"], cwd=self.work, check=True)
        mark, slow = self.log.parent / "checking", self.log.parent / "slow"      # outside the working tree
        slow.write_text("x", encoding="utf-8")
        self.env.update(CHECK_MARK=str(mark), CHECK_SLOW=str(slow))
        self.conf(preset(docs="WRITE[README.md=x is 2]"))
        proc = self.start("--check", f'"{sys.executable}" chk.py')
        self.wait_for(mark.exists)
        wid = self.wid()
        docs_run = json.loads((self.hub / "ccx" / "ways" / wid / "pipeline.json").read_text(
            encoding="utf-8"))["progress"]["runs"]["docs"]
        self.assertEqual(self.rec(docs_run)["state"], "finished")    # `ccx stop <run id>` would find nothing to stop
        res = self.cli("stop", wid)
        self.assertEqual((res["stopped"], res["stage"], res["state"]), (True, "docs", "stopped"), res)
        out = self.ended(proc)
        self.assertEqual((out["state"], out["stopped_at"], out["stages"][-1]["check"]), ("stopped", "docs", "stopped"))
        slow.unlink()
        out = self.cli("resume", wid)
        self.assertEqual((out["state"], out["headline"]), ("done", "DONE"))
        self.assertEqual(self.per_stage(wid), {"plan": 1, "build": 1, "review": 1, "docs": 1})   # docs not run again
        self.assertEqual(out["stages"][-1]["check"], "passed")


class TestDocsAcrossRuns(StopResume):
    def test_a_code_file_from_before_the_cut_is_still_caught_and_put_back_it_passes(self):
        note = "WRITE[README.md=x is 2] WRITE[a.py=x = 9] HANGONCE[d]"
        wid = self.stop_at("docs", "d", docs=note)
        out = self.cli("resume", wid, code=1)
        self.assertEqual((out["state"], out["stopped_at"]), ("failed", "docs"))
        self.assertEqual(out["stages"][-1]["outside_paths"], ["a.py"])
        self.assertEqual(out["stages"][-1]["changed_files"], [])           # the run after the cut changed nothing
        self.assertEqual(self.per_stage(wid)["docs"], 2)
        (self.work / "a.py").write_text("x = 2\n", encoding="utf-8")       # put back as the build stage left it
        ask = self.cli("resume", wid, code=1)
        self.assertEqual(ask["to_agree"][0]["files"], ["a.py"])
        out = self.cli("resume", wid, "--yes")
        self.assertEqual(out["state"], "done")
        self.assertEqual(self.per_stage(wid)["docs"], 2)                    # looked at again, not run again

    def test_the_receipt_s_undo_puts_back_both_docs_runs_and_not_the_build(self):
        self.env["FAKE_MARKS_WHEN_CONTINUED"] = "WRITE[NOTES.md=more]"     # the continued docs run writes too
        readme = (self.work / "README.md").read_text(encoding="utf-8") if (self.work / "README.md").exists() else None
        wid = self.stop_at("docs", "d", docs="WRITE[README.md=x is 2] HANGONCE[d]")
        out = self.cli("resume", wid)
        self.assertEqual(out["state"], "done")
        self.assertEqual(self.per_stage(wid)["docs"], 2)
        self.assertEqual((self.work / "NOTES.md").read_text(encoding="utf-8"), "more")
        docs = {s["run_id"] for s in out["stages"] if s["stage"] == "docs"}
        listed = [c.split()[2] for c in out["undo"]]
        for rid in [r for r in listed if r in docs]:                        # in the receipt's order
            r = self.ccx("undo", rid, "--apply", env=self.env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((self.work / "NOTES.md").exists())
        now = (self.work / "README.md").read_text(encoding="utf-8") if (self.work / "README.md").exists() else None
        self.assertEqual(now, readme)
        self.assertEqual((self.work / "a.py").read_text(encoding="utf-8"), "x = 2\n")    # the build's change stays


class TestOneAtATime(StopResume):
    def test_a_second_resume_is_refused_while_one_runs(self):
        self.conf(preset(build="HANGONCE[b]", review="HANGONCE[r]"))
        proc = self.start()
        self.hanging("b")
        wid = self.wid()
        busy = self.cli("resume", wid, code=3)                    # the first run itself is still going
        self.assertIn("already running", busy["error"])
        self.cli("stop", wid)
        self.ended(proc)
        first = subprocess.Popen([sys.executable, str(self.ccx_entrypoint), "resume", wid], cwd=self.work,
                                 env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                 encoding="utf-8")
        self.procs.append(first)
        self.hanging("r")
        runs = self.per_stage(wid)
        busy = self.cli("resume", wid, code=3)
        self.assertIn("already running", busy["error"])
        self.assertEqual(self.per_stage(wid), runs)               # the second one started nothing
        res = self.cli("stop", wid)
        self.assertEqual(res["stage"], "review")
        self.assertEqual(self.ended(first)["stopped_at"], "review")


class TestRefusals(StopResume):
    def test_stop_when_nothing_runs_says_so(self):
        out = self.go("change x to 2", preset="full")
        res = self.cli("stop", out["pipeline"], code=2)
        self.assertEqual((res["stopped"], res["state"]), (False, "done"))
        self.assertIn("not running", res["why"])
        res = self.cli("resume", out["pipeline"], code=0)
        self.assertIn("nothing to go on with", res["why"])

    def test_a_result_is_not_resumed(self):
        out = self.go("change x to 2", env={"FAKE_REVIEW": "issues,issues"}, code=1)
        res = self.cli("resume", out["pipeline"], code=1)
        self.assertIn("not an interruption", res["why"])
        self.assertEqual(len(self.runs()), 5)

    def test_a_damaged_record_is_said_in_words(self):
        d = self.hub / "ccx" / "ways" / "w-20261216-101500-ab12"
        d.mkdir(parents=True)
        (d / "pipeline.json").write_text('{"pipeline": "w-2026', encoding="utf-8")
        for cmd in ("resume", "stop"):
            res = self.cli(cmd, d.name, code=3)
            self.assertIn("cannot be read", res["error"])
        (d / "pipeline.json").write_text(json.dumps({"pipeline": d.name, "stages": []}), encoding="utf-8")
        self.assertIn("nothing to continue from", self.cli("resume", d.name, code=3)["error"])
        self.assertIn("no pipeline w-nope", self.cli("resume", "w-nope", code=3)["error"])

    def test_yes_only_with_a_pipeline_and_a_pipeline_only_with_yes(self):
        self.assertIn("--yes goes only with a pipeline id",
                      self.cli("resume", "20261216-101500-ab12", "--yes", code=3)["error"])
        err = self.cli("resume", "w-20261216-101500-ab12", "--model", "m", "--check", "x", code=3)["error"]
        self.assertIn("--model, --check can't go with a pipeline id", err)
        err = self.cli("resume", "w-20261216-101500-ab12", "--auto-escalate", "--subagents", "auto", "--context", "on", code=3)["error"]
        self.assertIn("--auto-escalate, --subagents, --context can't go with a pipeline id", err)
        err = self.cli("resume", "w-20261216-101500-ab12", "--yes", "--max-usd", "2", code=3)["error"]
        self.assertIn("no pipeline w-20261216-101500-ab12", err)          # taken: only the id is unknown

    def test_a_usage_limit_says_when_it_resets_and_how_to_go_on(self):
        out = self.go("change x to 2", preset="full", env={"FAKE_STATUS_CODEX": "quota_real"}, code=1)
        self.assertEqual((out["stopped_at"], out["resume"]), ("build", f"ccx resume {out['pipeline']}"))
        self.assertIn("resets at", out["why"])
        self.assertIn(f"ccx resume {out['pipeline']}", out["next"])
        self.assertIn("does not hand the stage to another agent", out["next"])
        self.assertEqual(len([c for c in self.calls() if c.get("agent") == "claude" and c.get("prompt")]), 1)


# ---- what it cost, with a stand-in for delegate.run (no process): each run once, none left out ----

def test_costs_add_up_across_a_stop_and_a_resume():
    with tempfile.TemporaryDirectory() as tmp:
        cwd = Path(tmp) / "w"
        cwd.mkdir()
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q"], cwd=cwd, check=True)
        (cwd / "a.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run([*g, "add", "a.py"], cwd=cwd, check=True)
        subprocess.run([*g, "commit", "-qm", "init"], cwd=cwd, check=True)
        p = Paths(Path(tmp) / "hub")
        seats = {"plan": "read", "build": "write", "review": "read"}
        lineup = pipeline.Lineup("t", cwd, "claude", tuple(
            pipeline.Seat(k, m, "T2", "test", "codex", "gpt-6.1-sol", "low") for k, m in seats.items()), (), ())
        asked, n, ids = [], Counter(), {}

        def runner(**req):
            stage = req["pipeline"]["stage"]
            n[stage] += 1
            rid = req["run_id"]
            ids[f"{stage}-{n[stage]}"] = rid
            asked.append((stage, req.get("resume_run") and next(k for k, v in ids.items() if v == req["resume_run"])))
            stopped = stage == "review" and n[stage] == 1
            (p.runs / rid).mkdir(parents=True, exist_ok=True)
            rec = {"run_id": rid, "to": "codex", "tier": "T2", "cwd": str(cwd), "status": "done", "ok": not stopped,
                   "kind": "user_stopped" if stopped else "ok", "state": "stopped" if stopped else "finished",
                   "session_id": "s", "pipeline": req["pipeline"],
                   "result": {"status": "done", "summary": "REVIEW: pass" if stage == "review" else "s",
                              "files_changed": [], "open_questions": ["[step] a"]},
                   "planned_first_rung": "codex:x:low", "rung_why": "",
                   "attempts": [{"ae_usd": 0.01, "started_at": 1, "kind": "ok"}]}
            (p.runs / rid / "run.json").write_text(json.dumps(rec), encoding="utf-8")
            return rec
        out = pipeline.run(p, {}, lineup, "change x", runner=runner)
        assert (out["state"], out["stopped_at"], out["usd"]) == ("stopped", "review", 0.03)
        out = pipeline_resume.resume(p, {}, out["pipeline"], runner=runner)
    assert asked == [("plan", None), ("build", None), ("review", None), ("review", "review-1")]
    assert (out["state"], out["usd"], out["cost"]) == ("done", 0.04, "$0.0400")
    assert "missing_cost_n" not in out


# ---- #1256's first review: each case where it happens, with the same stand-in (no process, fast) ----

G = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
MODES = {"plan": "read", "build": "write", "review": "read", "docs": "write"}
NOWHERE = "0" * 40                               # a tree id in the right form that git does not have


def stopped(rec):
    rec.update(ok=False, kind="user_stopped", state="stopped")


class Unit(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.cwd = self.root / "w"
        self.cwd.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=self.cwd, check=True)
        (self.cwd / "a.py").write_text("x = 1\n", encoding="utf-8")
        self.git("add", "a.py")
        self.git("commit", "-qm", "init")
        self.p = Paths(self.root / "hub")
        self.asked, self.briefs, self.n, self.ids = [], [], Counter(), {}
        self.act = {}            # stage -> fn(n, rec, req): changes the record or the files; an exception it returns is
        #                          raised once run.json is written (the stage ended, its ccx did not get to record it)
        patcher = mock.patch.object(pipeline_resume, "_reseat", lambda *a: ([], [], {}))    # no [presets] here
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self._tmp.cleanup()

    def git(self, *args):
        return subprocess.run([*G, *args], cwd=self.cwd, check=True, capture_output=True, text=True).stdout.strip()

    def runner(self, **req):
        stage = req["pipeline"]["stage"]
        self.n[stage] += 1
        rid = req["run_id"]
        self.ids[f"{stage}-{self.n[stage]}"] = rid
        prior = req.get("resume_run")
        self.asked.append((stage, prior and next(k for k, v in self.ids.items() if v == prior)))
        self.briefs.append((stage, req["brief"]))
        rec = {"run_id": rid, "to": "codex", "tier": "T2", "cwd": str(self.cwd), "status": "done", "ok": True,
               "kind": "ok", "state": "finished", "session_id": "s", "pipeline": req["pipeline"],
               "result": {"status": "done", "summary": "REVIEW: pass" if stage.startswith("review") else "s",
                          "files_changed": [], "open_questions": ["[step] a"]},
               "planned_first_rung": "codex:x:low", "rung_why": "",
               "attempts": [{"ae_usd": 0.01, "started_at": 1, "kind": "ok"}]}
        if prior:
            rec["resumed_from"] = prior
        then = self.act[stage](self.n[stage], rec, req) if stage in self.act else None
        (self.p.runs / rid).mkdir(parents=True, exist_ok=True)
        (self.p.runs / rid / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        if isinstance(then, BaseException):
            raise then
        return rec

    def go(self, kinds=("plan", "build", "review"), **kw):
        lineup = pipeline.Lineup("t", self.cwd, "claude", tuple(
            pipeline.Seat(k, MODES[k], "T2", "test", "codex", "gpt-6.1-sol", "low") for k in kinds), (), ())
        return pipeline.run(self.p, {}, lineup, "change x", runner=self.runner, **kw)

    def resume(self, wid, **kw):
        return pipeline_resume.resume(self.p, {}, wid, runner=self.runner, **kw)

    def folder(self, wid):
        return self.p.state / "ways" / wid

    def doc(self, wid):
        return json.loads((self.folder(wid) / "pipeline.json").read_text(encoding="utf-8"))

    def edit(self, wid, fn):
        d = self.doc(wid)
        fn(d)
        (self.folder(wid) / "pipeline.json").write_text(json.dumps(d), encoding="utf-8")

    def stop_file(self, wid):
        return self.folder(wid) / pipeline.STOP_FILE

    def stopped_at_review(self, **kw):
        self.act["review"] = lambda n, rec, req: stopped(rec) if n == 1 else None
        out = self.go(**kw)
        self.assertEqual((out["state"], out["stopped_at"]), ("stopped", "review"))
        return out["pipeline"]


class TestStopRequests(Unit):
    def test_a_stop_during_the_check_before_going_on_starts_nothing_and_is_not_left_for_the_next_resume(self):
        wid = self.stopped_at_review(check=f'"{sys.executable}" -c 0')
        (self.cwd / "b.txt").write_text("by hand", encoding="utf-8")     # a change made outside: checked first
        script = self.root / "slow_check.py"                               # stands in for `ccx stop w-...` meanwhile
        script.write_text(f"import pathlib, time\npathlib.Path({str(self.stop_file(wid))!r}).write_text('x')\n"
                          "time.sleep(30)\n", encoding="utf-8")
        self.edit(wid, lambda d: d.update(check=f'"{sys.executable}" "{script}"'))
        t0 = time.time()
        out = self.resume(wid, yes=True)
        self.assertLess(time.time() - t0, 25)                              # ended by the stop, not waited out
        self.assertEqual((out["state"], out["stopped_at"]), ("stopped", "review"), out.get("why"))
        self.assertEqual(out["resumes"][-1]["check"], "stopped")
        self.assertEqual(self.n["review"], 1)                              # the next stage did not start
        self.assertTrue(self.stop_file(wid).exists())
        self.edit(wid, lambda d: d.update(check=f'"{sys.executable}" -c 0'))
        out = self.resume(wid, yes=True)                                   # the request left behind is not a new one
        self.assertEqual(out["state"], "done", out.get("why"))
        self.assertEqual(self.asked[-1], ("review", "review-1"))

    def test_a_stop_between_two_stages_keeps_the_next_from_starting(self):
        def build(n, rec, req):          # `ccx stop w-...` arrives as the build stage ends
            self.stop_file(req["pipeline"]["id"]).write_text("x", encoding="utf-8")
        self.act["build"] = build
        out = self.go()
        self.assertEqual((out["state"], out["stopped_at"]), ("stopped", "review"))
        self.assertIn("before this stage started", out["why"])
        self.assertEqual(self.n["review"], 0)
        out = self.resume(out["pipeline"])
        self.assertEqual(out["state"], "done")
        self.assertEqual(self.asked, [("plan", None), ("build", None), ("review", None)])

    def test_a_stop_after_the_docs_stage_before_its_check_runs_only_the_check_on_resume(self):
        def docs(n, rec, req):
            (self.cwd / "README.md").write_text("x is 2", encoding="utf-8")
            self.stop_file(req["pipeline"]["id"]).write_text("x", encoding="utf-8")
        self.act["docs"] = docs
        out = self.go(("build", "docs"), check=f'"{sys.executable}" -c 0')
        self.assertEqual((out["state"], out["stopped_at"]), ("stopped", "docs"), out.get("why"))
        self.assertIn("before the check", out["why"])
        done = self.doc(out["pipeline"])["progress"]["done"]
        self.assertIn("docs", done)
        self.assertNotIn("docs check", done)
        out = self.resume(out["pipeline"])
        self.assertEqual((out["state"], out["stages"][-1]["check"]), ("done", "passed"))
        self.assertEqual(self.n["docs"], 1)

    def test_the_docs_stage_hears_after_a_resume_too_that_the_review_is_not_independent(self):          # #1796
        self.act["review"] = lambda n, rec, req: self.stop_file(req["pipeline"]["id"]).write_text("x", encoding="utf-8")
        out = self.go(("build", "review", "docs"))
        self.assertEqual((out["state"], self.n["docs"]), ("stopped", 0), out.get("why"))
        self.resume(out["pipeline"])
        self.assertEqual((self.n["review"], self.n["docs"]), (1, 1))
        self.assertIn("REVIEW: pass (not independent: counts as not reviewed)", self.briefs[-1][1])

    def nothing_to_change(self, out):
        row = out["stages"][-1]
        self.assertEqual((out["state"], row["stage"], row["check"]), ("done", "docs", "passed"), out.get("why"))
        self.assertEqual((row["headline"], row["ok"]), ("NOTHING_TO_CHANGE", True))
        self.assertEqual(self.n["docs"], 1)

    def test_docs_with_nothing_to_change_stopped_as_it_ended_is_no_failure_after_resume(self):      # #1305
        self.act["docs"] = lambda n, rec, req: rec.update(kind="no_changes", no_changes=True, stop_requested=True)
        out = self.go(("build", "docs"), check=f'"{sys.executable}" -c 0')
        self.assertEqual((out["state"], out["stopped_at"]), ("stopped", "docs"), out.get("why"))
        self.assertEqual(out["stages"][-1]["headline"], "NOTHING_TO_CHANGE")
        self.nothing_to_change(self.resume(out["pipeline"]))

    def test_docs_with_nothing_to_change_looked_at_again_is_no_failure_after_resume(self):           # #1305
        self.act["docs"] = lambda n, rec, req: rec.update(kind="no_changes", no_changes=True)
        with mock.patch.object(pipeline, "changes", lambda *a: None):     # git cannot say what the docs run changed
            out = self.go(("build", "docs"), check=f'"{sys.executable}" -c 0')
        self.assertEqual((out["state"], out["stopped_at"]), ("failed", "docs"), out.get("why"))
        self.nothing_to_change(self.resume(out["pipeline"]))              # now it can

    def test_the_same_without_a_check(self):                                                        # #1305
        self.act["docs"] = lambda n, rec, req: rec.update(kind="no_changes", no_changes=True)
        with mock.patch.object(pipeline, "changes", lambda *a: None):
            out = self.go(("build", "docs"))
        self.assertEqual((out["state"], out["stopped_at"]), ("failed", "docs"), out.get("why"))
        out = self.resume(out["pipeline"])
        row = out["stages"][-1]
        self.assertEqual((out["state"], row["headline"], row["ok"]), ("done", "NOTHING_TO_CHANGE", True), out.get("why"))

    def failed_then_passed(self):
        """The check after the docs stage fails; what it looks for is put right outside the tree; `ccx resume`."""
        good, script = self.root / "good", self.root / "chk.py"
        script.write_text(f"import pathlib, sys\nsys.exit(0 if pathlib.Path({str(good)!r}).exists() else 1)\n",
                          encoding="utf-8")
        out = self.go(("build", "docs"), check=f'"{sys.executable}" "{script}"')
        row = out["stages"][-1]
        self.assertEqual((out["state"], row["headline"], row["ok"]), ("failed", "CHECK_FAILED", False), out.get("why"))
        again = self.resume(out["pipeline"])                # still failing: what the run itself was is not lost
        self.assertEqual(again["stages"][-1]["headline"], "CHECK_FAILED")
        good.write_text("x", encoding="utf-8")
        out = self.resume(out["pipeline"])
        rec = json.loads((self.p.runs / out["stages"][-1]["run_id"] / "run.json").read_text(encoding="utf-8"))
        return out, rec

    def test_docs_with_nothing_to_change_whose_check_failed_once_is_no_failure_when_it_passes(self):  # #1305
        self.act["docs"] = lambda n, rec, req: rec.update(kind="no_changes", no_changes=True)
        out, rec = self.failed_then_passed()
        self.nothing_to_change(out)
        self.assertEqual((rec["kind"], rec["check"]["passed"]), ("no_changes", True))

    def test_docs_whose_check_failed_once_is_no_failure_when_it_passes(self):                         # #1305
        self.act["docs"] = lambda n, rec, req: (self.cwd / "README.md").write_text("x is 2", encoding="utf-8") and None
        out, rec = self.failed_then_passed()
        row = out["stages"][-1]
        self.assertEqual((out["state"], row["check"], row["ok"]), ("done", "passed", True), out.get("why"))
        self.assertNotIn(row["headline"], ("CHECK_FAILED", "FAILED", "NOTHING_TO_CHANGE"))
        self.assertEqual(rec["kind"], "ok")

    def test_docs_continued_with_nothing_more_to_change_is_no_failure_after_the_check(self):         # #1265, #1305
        def docs(n, rec, req):
            if n == 1:
                (self.cwd / "README.md").write_text("x is 2", encoding="utf-8")
                stopped(rec)
            else:
                rec.update(kind="no_changes", no_changes=True)
        self.act["docs"] = docs
        out = self.go(("build", "docs"), check=f'"{sys.executable}" -c 0')
        self.assertEqual((out["state"], out["stopped_at"]), ("stopped", "docs"), out.get("why"))
        out = self.resume(out["pipeline"])
        row = out["stages"][-1]
        self.assertEqual((out["state"], row["check"], row["changed_files"]), ("done", "passed", []), out.get("why"))
        self.assertEqual(row["stage_changed"], ["README.md"])
        self.assertNotIn(row["headline"], ("FAILED", "NOTHING_TO_CHANGE"))


class TestCheckThatShowsNoTest(Unit):
    """#2314: the newest check decides: the build's, the one ccx runs after a change by hand, or the one after the docs stage."""

    def setUp(self):
        super().setUp()
        script = self.root / "test_it.py"
        script.write_text("print('' if 'x = 3' in open('a.py').read() else '1 passed in 0.1s')\n", encoding="utf-8")
        self.check = f'"{sys.executable}" "{script}"'
        self.act["build"] = self.act["build (fix)"] = lambda n, rec, req: rec.update(
            check={"cmd": self.check, "passed": True, "exit": 0}, result={**rec["result"], "files_changed": ["a.py"]}, mode="write")

    def after_a_hand_edit(self, review):
        wid = self.stopped_at_review(check=self.check)
        self.act["review"] = review
        (self.cwd / "a.py").write_text("x = 3\n", encoding="utf-8")
        out = self.resume(wid, yes=True)
        self.assertEqual(out["resumes"][0]["check"], "unconfirmed")
        return out

    def test_after_a_hand_edit_it_is_unverified_and_so_it_stays_when_stopped_once_more(self):
        out = self.after_a_hand_edit(lambda n, rec, req: stopped(rec) if n == 2 else None)
        self.assertEqual(out["state"], "stopped")
        out = self.resume(out["pipeline"])                      # nothing changed since: no check runs
        self.assertEqual((out["state"], len(out["resumes"]), out["headline"]), ("done", 2, "UNVERIFIED"), out.get("why"))
        self.assertIn("does not count", out["unverified"])

    def test_the_check_of_a_later_build_counts_again(self):
        issues = {"status": "done", "summary": "REVIEW: issues", "files_changed": [], "open_questions": ["[must] a.py:1 wrong"]}
        out = self.after_a_hand_edit(lambda n, rec, req: rec.update(result=issues))
        self.assertIn("build (fix)", [s["stage"] for s in out["stages"]])
        self.assertEqual((out["state"], out["headline"]), ("done", "DONE"), out.get("why"))

    def test_a_build_that_ended_before_the_hand_edit_does_not_make_it_count(self):
        """Its ccx was cut off before it noted the build's end: `ccx resume` reads that record after its own, newer, check."""
        build = self.act["build"]
        self.act["build"] = lambda n, rec, req: build(n, rec, req) or KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.go(check=self.check)
        wid = next(self.folder("x").parent.iterdir()).name
        (self.cwd / "a.py").write_text("x = 3\n", encoding="utf-8")
        out = self.resume(wid, yes=True)
        self.assertEqual((out["state"], self.n["build"], out["resumes"][0]["check"], out["headline"]), ("done", 1, "unconfirmed", "UNVERIFIED"))

    def test_without_the_hand_edit_it_is_done(self):
        wid = self.stopped_at_review(check=self.check)
        self.assertEqual(self.resume(wid)["headline"], "DONE")


class TestFinishedButNotRecorded(Unit):
    def test_a_stage_that_ended_before_its_ccx_was_cut_off_is_not_run_again(self):
        self.act["build"] = lambda n, rec, req: KeyboardInterrupt() if n == 1 else None
        with self.assertRaises(KeyboardInterrupt):
            self.go()
        wid = next(self.folder("x").parent.iterdir()).name
        self.assertEqual(self.doc(wid)["progress"]["running"]["stage"], "build")
        out = self.resume(wid)
        self.assertEqual(out["state"], "done", out.get("why"))
        self.assertEqual(self.asked, [("plan", None), ("build", None), ("review", None)])
        self.assertFalse(any(s.get("cut_off") for s in out["stages"]))
        self.assertEqual(out["usd"], 0.03)

    def test_its_result_is_judged_as_it_would_have_been(self):
        def review(n, rec, req):
            if n == 1:
                rec["result"].update(summary="REVIEW: issues", open_questions=["[must] fix it"])
                return KeyboardInterrupt()
        self.act["review"] = review
        with self.assertRaises(KeyboardInterrupt):
            self.go()
        wid = next(self.folder("x").parent.iterdir()).name
        out = self.resume(wid)
        self.assertEqual(out["state"], "done", out.get("why"))
        self.assertEqual(self.asked, [("plan", None), ("build", None), ("review", None), ("build (fix)", "build-1"),
                                      ("review (again)", None)])


class TestOneLock(Unit):
    def test_two_taking_over_a_lock_left_behind_never_both_hold_it(self):
        wid = "w-20261216-101500-ab12"
        folder = self.folder(wid)
        folder.mkdir(parents=True)
        (folder / pipeline_resume.LOCK_FILE).write_text(json.dumps({"pid": 999999, "start": "1", "since": 1}),
                                                        encoding="utf-8")
        for hold in (0.2, 0.2, 0.2, 3.0):
            inside, most, busy, guard = [0], [0], [], threading.Lock()
            gate = threading.Barrier(2)

            def take():
                gate.wait()
                try:
                    with pipeline_resume._Lock(folder, wid):
                        with guard:
                            inside[0] += 1
                            most[0] = max(most[0], inside[0])
                        time.sleep(hold)
                        with guard:
                            inside[0] -= 1
                except pipeline_resume.Busy:
                    busy.append(1)
            ts = [threading.Thread(target=take) for _ in range(2)]
            for t in ts:
                t.start()
            for t in ts:
                t.join(60)
            self.assertEqual(most[0], 1)
            if hold > 2:                     # held longer than the other one waits: it is turned away
                self.assertEqual(len(busy), 1)


class TestCap(Unit):
    def test_the_cap_is_kept_and_going_on_past_it_takes_a_higher_one(self):
        out = self.go(max_usd=0.015)
        wid = out["pipeline"]
        self.assertEqual((out["state"], out["stopped_at"]), ("stopped", "review"))
        self.assertIn(f"ccx resume {wid} --max-usd", out["next"])
        self.assertIn("--max-usd", out["resume"])
        self.assertEqual(self.doc(wid)["progress"]["max_usd"], 0.015)
        for given in (pipeline_resume.KEEP, 0.01):         # the cap it was given; a lower one
            res = self.resume(wid, max_usd=given)
            self.assertFalse(res["ran"], res)
            self.assertIn("--max-usd", res["why"])
        self.assertEqual(self.n["review"], 0)
        out = self.resume(wid, max_usd=1.0)
        self.assertEqual(out["state"], "done", out.get("why"))
        self.assertEqual(self.doc(wid)["progress"]["max_usd"], 1.0)

    def test_a_cap_lowered_since_the_line_was_looked_at_stays(self):
        wid = self.go(max_usd=0.015)["pipeline"]
        for given in (1.0, None):
            res = self.resume(wid, max_usd=given, no_lift=True)
            self.assertFalse(res["ran"], res)
            self.assertIn("its cap is lower now ($0.015)", res["why"])
        self.assertEqual((self.n["review"], self.doc(wid)["progress"]["max_usd"]), (0, 0.015))


class TestRecordChecked(Unit):
    def test_a_damaged_field_inside_the_progress_is_refused(self):
        wid = self.stopped_at_review()
        good = self.doc(wid)
        for bad in (lambda d: d["progress"]["runs"].update(build="../../x"),
                    lambda d: d["progress"].update(running="build"),
                    lambda d: d["progress"]["docs"].update(runs=[["a"]]),
                    lambda d: d["progress"]["unsettled"].update({"..": "build"}),
                    lambda d: d["progress"].update(head={"sha": "--upload-pack=x", "branch": None})):
            self.edit(wid, bad)
            for call in (lambda: self.resume(wid), lambda: pipeline_resume.stop(self.p, wid, wait=0)):
                with self.assertRaises(ValueError) as e:
                    call()
                self.assertIn("damaged", str(e.exception))
            self.edit(wid, lambda d: d.update(good))
        self.assertEqual(self.n["review"], 1)

    def test_a_run_of_another_pipeline_is_refused(self):
        wid = self.stopped_at_review()
        other = "20261216-101500-beef"
        (self.p.runs / other).mkdir(parents=True)
        (self.p.runs / other / "run.json").write_text(json.dumps(
            {"run_id": other, "state": "finished", "pipeline": {"id": "w-20261216-101500-ffff", "stage": "review"}}),
            encoding="utf-8")
        self.edit(wid, lambda d: d["progress"]["runs"].update(review=other))
        for call in (lambda: self.resume(wid), lambda: pipeline_resume.stop(self.p, wid, wait=0)):
            with self.assertRaises(ValueError) as e:
                call()
            self.assertIn("not a run of this pipeline", str(e.exception))
        self.assertEqual(self.n["review"], 1)


class TestWhatChangedMeanwhileUnit(Unit):
    def test_a_tree_that_cannot_be_compared_with_yes_still_runs_the_check(self):
        wid = self.stopped_at_review(check=f'"{sys.executable}" -c 0')
        self.edit(wid, lambda d: d["progress"].update(tree=NOWHERE))
        ask = self.resume(wid)
        self.assertTrue(ask["needs_yes"])
        out = self.resume(wid, yes=True)
        self.assertEqual(out["state"], "done", out.get("why"))
        self.assertEqual(out["resumes"][-1]["check"], "passed")
        self.assertIn("not_compared", out["resumes"][-1])

    def test_the_check_compares_programs_with_the_start_of_the_pipeline(self):
        """#774: not with the tree a stage left, which holds what that stage brought in."""
        from ccx import workspace
        real, seen = workspace.run_check, []

        def run_check(*a, **kw):
            seen.append(kw.get("base"))
            return {**real(*a, **kw), "programs_passed_over": ["ruff.cmd"]}
        began = workspace.full_tree(self.cwd)
        self.act["build"] = lambda n, rec, req: (self.cwd / "ruff.cmd").write_text("x", encoding="utf-8") and None
        wid = self.stopped_at_review(check=f'"{sys.executable}" -c 0')
        (self.cwd / "a.py").write_text("x = 9\n", encoding="utf-8")
        with mock.patch.object(workspace, "run_check", run_check):
            out = self.resume(wid, yes=True)
        self.assertEqual({(b.ref, b.untracked) for b in seen}, {(began, ())})
        self.assertIn("ruff.cmd", out["resumes"][-1]["check_note"])

    def test_a_commit_made_meanwhile_is_said_as_one_and_needs_yes(self):
        self.act["build"] = lambda n, rec, req: (self.cwd / "a.py").write_text("x = 2\n", encoding="utf-8") and None
        wid = self.stopped_at_review()
        self.git("commit", "-qam", "mine")                    # the person commits what the build stage changed
        ask = self.resume(wid)
        self.assertTrue(ask["needs_yes"], ask)
        item = next(a for a in ask["to_agree"] if a["what"] == "HEAD")
        self.assertIn("1 new commit", item["why"])
        self.assertIn("the files are as the pipeline left them", item["why"])
        self.assertFalse(any(a["what"] == "working tree" for a in ask["to_agree"]))
        out = self.resume(wid, yes=True)
        self.assertEqual(out["state"], "done", out.get("why"))

    def test_an_open_run_resume_names_is_one_stop_stops(self):
        wid = self.stopped_at_review()
        f = self.p.runs / self.ids["review-1"] / "run.json"
        rec = json.loads(f.read_text(encoding="utf-8"))
        f.write_text(json.dumps({**rec, "state": "running"}), encoding="utf-8")
        res = self.resume(wid)
        self.assertIn(f"ccx stop {wid}", res["why"])
        s = pipeline_resume.stop(self.p, wid, wait=0)
        self.assertEqual(s.get("run_id"), self.ids["review-1"], s)
        self.assertNotIn("nothing to stop", s["why"])
        f.write_text(json.dumps({**rec, "state": "running"}), encoding="utf-8")
        some_go_on = {"status": "stop_unknown", "stopped": False, "resume": f"ccx resume {rec['run_id']}"}      # #2037
        with mock.patch("ccx.stop.stop_for_cli", return_value=some_go_on):
            s = pipeline_resume.stop(self.p, wid, wait=0)
        self.assertEqual((s["status"], s["resume"]), ("stop_unknown", f"ccx resume {wid}"))


class TestContinuedReview(Unit):
    def test_the_review_after_the_fix_is_told_the_fix_round_s_run(self):
        def review(n, rec, req):
            rec["result"].update(summary="REVIEW: issues", open_questions=["[must] fix it"])
        self.act["review"] = review
        self.act["review (again)"] = lambda n, rec, req: stopped(rec) if n == 1 else None
        out = self.go()
        self.assertEqual(out["stopped_at"], "review (again)")
        out = self.resume(out["pipeline"])
        self.assertEqual(out["state"], "done", out.get("why"))
        brief = [b for s, b in self.briefs if s == "review (again)"][-1]
        self.assertIn(f"of run {self.ids['build (fix)-1']}]", brief)


class TestDocsSnapshots(Unit):
    def listings(self, wid):
        d = self.folder(wid) / pipeline.LISTINGS
        return sorted(f.name for f in d.iterdir()) if d.is_dir() else []

    def test_kept_in_its_own_folder_not_in_the_repository_until_the_pipeline_is_done(self):
        def docs(n, rec, req):
            if n == 1:
                (self.cwd / "README.md").write_text("x is 2", encoding="utf-8")
                stopped(rec)
        self.act["docs"] = docs
        out = self.go(("build", "docs"))
        wid = out["pipeline"]
        self.assertEqual(out["stopped_at"], "docs")
        self.assertTrue(self.listings(wid))
        self.assertEqual(self.git("for-each-ref", "refs/ccx/"), "")           # nothing left in the repository
        self.git("gc", "-q", "--prune=now")                                    # what git cleans up does not matter
        out = self.resume(wid)
        self.assertEqual(out["state"], "done", out.get("why"))
        self.assertFalse(out["stages"][-1].get("docs_unchecked"))
        self.assertEqual(self.listings(wid), [])

    def test_a_code_file_is_still_caught_after_git_cleaned_up(self):
        def docs(n, rec, req):
            if n == 1:
                (self.cwd / "README.md").write_text("x is 2", encoding="utf-8")
                (self.cwd / "b.py").write_text("y = 1\n", encoding="utf-8")
                stopped(rec)
        self.act["docs"] = docs
        out = self.go(("build", "docs"))
        wid = out["pipeline"]
        self.git("gc", "-q", "--prune=now")
        out = self.resume(wid, yes=True)
        self.assertEqual((out["state"], out["stages"][-1]["outside_paths"]), ("failed", ["b.py"]), out.get("why"))

    def test_one_lost_is_said_and_can_be_agreed_to(self):
        def docs(n, rec, req):
            (self.cwd / "README.md").write_text("x is 2", encoding="utf-8")
            (self.cwd / "b.py").write_text("y = 1\n", encoding="utf-8")
        self.act["docs"] = docs
        out = self.go(("build", "docs"))
        wid = out["pipeline"]
        self.assertEqual((out["state"], out["stages"][-1]["outside_paths"]), ("failed", ["b.py"]))
        self.edit(wid, lambda d: d["progress"]["docs"].update(start=NOWHERE))
        ask = self.resume(wid)
        item = next(a for a in ask["to_agree"] if a["what"] == "docs check")
        self.assertIn("is gone", item["why"])
        out = self.resume(wid, yes=True)
        self.assertEqual(out["state"], "done", out.get("why"))
        self.assertTrue(out["stages"][-1]["docs_unchecked"])
        self.assertEqual(self.n["docs"], 1)


class TestStopAsItEnds(Unit):
    def hold(self, wid, seconds):
        """Hold the pipeline's lock for `seconds` in a thread, as its ccx would while it runs."""
        folder = self.folder(wid)
        ready = threading.Event()

        def run():
            with pipeline_resume._Lock(folder, wid):
                ready.set()
                time.sleep(seconds)
        t = threading.Thread(target=run)
        t.start()
        ready.wait(10)
        return t

    def test_a_stop_as_the_last_stage_ends_says_it_had_already_ended(self):
        said = {}

        def review(n, rec, req):           # `ccx stop w-...` while the last stage ends
            wid = req["pipeline"]["id"]
            t = threading.Thread(target=lambda: said.update(pipeline_resume.stop(self.p, wid, wait=20)))
            t.start()
            time.sleep(0.5)
            said["thread"] = t
        self.act["review"] = review
        out = self.go()
        said.pop("thread").join(30)
        self.assertEqual(out["state"], "done", out.get("why"))
        self.assertFalse(said["stopped"], said)
        self.assertEqual(said["state"], "done")
        self.assertIn("already ended by itself", said["why"])
        self.assertNotIn("resume", said)
        self.assertFalse(self.stop_file(out["pipeline"]).exists())

    def test_a_check_that_just_ended_keeps_no_stop_request_in_the_docs_run(self):
        self.act["docs"] = lambda n, rec, req: (self.cwd / "README.md").write_text("x", encoding="utf-8") and None
        out = self.go(("build", "docs"), check=PY_OK)
        wid = out["pipeline"]
        self.assertEqual(out["state"], "done", out.get("why"))
        docs_run = self.ids["docs-1"]
        self.edit(wid, lambda d: d["progress"].update(checking=docs_run))   # as read just before its check ended
        t = self.hold(wid, 1.0)
        said = pipeline_resume.stop(self.p, wid, wait=10)
        t.join(10)
        self.assertFalse((self.p.runs / docs_run / "stop.request").exists())
        self.assertFalse(said["stopped"], said)
        self.assertIn("already ended by itself", said["why"])


class TestEndedButNotRecorded(Unit):
    def cut(self, stage, fn, **kw):
        def act(n, rec, req):
            if n == 1:
                fn(rec)
                return KeyboardInterrupt()
        self.act[stage] = act
        with self.assertRaises(KeyboardInterrupt):
            self.go(**kw)
        return next(self.folder("x").parent.iterdir()).name

    def test_partial_and_failed_are_judged_not_run_again(self):
        for kind in ("partial", "failed"):
            with self.subTest(kind=kind):
                self.n.clear()
                self.ids.clear()
                for d in list(self.folder("x").parent.iterdir()) if self.folder("x").parent.is_dir() else []:
                    shutil.rmtree(d)
                wid = self.cut("build", lambda rec: rec.update(ok=False, kind=kind, status=kind,
                                                               result={"status": kind, "summary": "half",
                                                                       "files_changed": [], "open_questions": []}))
                out = self.resume(wid)
                self.assertEqual(self.n["build"], 1, out)
                self.assertNotEqual(out.get("state"), "done", out)
                self.assertEqual(out.get("stopped_at"), "build", out)
                self.assertEqual(self.n["review"], 0)

    def test_a_run_its_cap_stopped_goes_on_at_the_first_resume_that_allows_it(self):
        def capped(rec):
            rec.update(ok=False, kind="max_usd", state="stopped", status="stopped",
                       max_usd={"cap": 0.015, "spent": 0.02, "stopped_before": "attempt"})
            rec["attempts"][0]["ae_usd"] = 0.02
        for given in (0, 1.0):          # no cap (TypeError before), and a higher one (took two resumes before)
            with self.subTest(given=given):
                self.n.clear()
                self.ids.clear()
                self.asked.clear()
                for d in list(self.folder("x").parent.iterdir()) if self.folder("x").parent.is_dir() else []:
                    shutil.rmtree(d)
                wid = self.cut("build", capped, max_usd=0.015)
                out = self.resume(wid, max_usd=given)
                self.assertEqual(out["state"], "done", out.get("why"))
                self.assertIn(("build", "build-1"), self.asked)          # went on in that run's session


class TestNoLock(Unit):
    def test_said_on_the_receipt_and_stop_cannot_tell(self):
        said = {}

        def build(n, rec, req):         # `ccx stop w-...` while it runs without a lock
            said.update(pipeline_resume.stop(self.p, req["pipeline"]["id"], wait=0.5))

        def no(*a, **k):
            raise pipeline_lock.oslock.Unlockable("no locks here")
        self.act["build"] = build
        with mock.patch.object(pipeline_lock.oslock, "take", no):
            out = self.go()
            self.assertIn("no lock", out["lock_note"])
            self.assertEqual(said["state"], "unknown", said)
            self.assertIn("cannot be confirmed", said["why"])
            self.assertEqual((out["state"], out["stopped_at"]), ("stopped", "review"), out.get("why"))
            out = self.resume(out["pipeline"])
            self.assertEqual(out["state"], "done", out.get("why"))
            self.assertIn("no lock", out["lock_note"])
            self.assertTrue(out["resumes"][-1]["no_lock"])


class TestStopMadeWhileWaiting(Unit):
    def test_a_stop_newer_than_the_resume_is_obeyed_not_cleared(self):
        wid = self.stopped_at_review()
        self.stop_file(wid).write_text(json.dumps({"ts": time.time() + 60}), encoding="utf-8")
        out = self.resume(wid)
        self.assertEqual((out["state"], out["stopped_at"]), ("stopped", "review"), out.get("why"))
        self.assertEqual(self.n["review"], 1)
        self.stop_file(wid).write_text(json.dumps({"ts": time.time() - 60}), encoding="utf-8")
        out = self.resume(wid)                                   # an old one is cleared
        self.assertEqual(out["state"], "done", out.get("why"))


class TestOtherRepositories(Unit):
    def test_a_linked_worktree_compares_its_own_files(self):
        other = self.root / "linked"
        self.git("worktree", "add", "-q", "-b", "side", str(other))
        self.cwd = other
        wid = self.stopped_at_review()
        (other / "a.py").write_text("x = 3\n", encoding="utf-8")
        ask = self.resume(wid)
        item = next(a for a in ask["to_agree"] if a["what"] == "working tree")
        self.assertIn("a.py", item.get("files") or item.get("changes") or [])
        self.assertEqual(self.resume(wid, yes=True)["state"], "done")

    def test_a_repository_with_no_commit_yet(self):
        bare = self.root / "fresh"
        bare.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=bare, check=True)
        (bare / "a.py").write_text("x = 1\n", encoding="utf-8")
        self.cwd = bare
        wid = self.stopped_at_review()
        self.assertIsNone(self.doc(wid)["progress"]["head"])
        self.assertEqual(self.resume(wid)["state"], "done")                 # nothing changed: no question
        self.n.clear()                                                      # a second pipeline, counted afresh
        wid = self.stopped_at_review()
        (bare / "a.py").write_text("x = 3\n", encoding="utf-8")
        ask = self.resume(wid)
        self.assertTrue(ask["needs_yes"], ask)
        self.assertTrue(any(a["what"] == "working tree" for a in ask["to_agree"]))
