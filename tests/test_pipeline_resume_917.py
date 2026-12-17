"""#917 PR E: `ccx stop w-...` stops a `ccx way --preset` pipeline, `ccx resume w-...` goes on from where it stopped.

Only fake CLIs run, as real processes: a stage's `note` carries HANGONCE[key] (tests/fakes/fake_marks.py), so that
stage's first call waits until `ccx stop` ends it, or until the test ends the ccx process it started itself (its pid
is the Popen's). The stages that passed must not run again: the runs of each stage are counted from the run records."""
import json
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ccx import pipeline, pipeline_resume  # noqa: E402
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
        run = self.wait_for(lambda: next((json.loads(f.read_text(encoding="utf-8"))
                                          for f in (self.hub / "ccx" / "runs").glob("*/run.json")
                                          if '"build"' in f.read_text(encoding="utf-8")), None))
        proc.kill()                                # the ccx process this test started, by its own handle
        proc.communicate(timeout=60)
        self.wait_for(lambda: not pid_alive(run.get("pid")), timeout=60)   # the fake builder ends after its wait
        saved = json.loads((self.hub / "ccx" / "ways" / wid / "pipeline.json").read_text(encoding="utf-8"))
        self.assertEqual((saved["state"], saved["progress"]["running"]["stage"]), ("running", "build"))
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

    def test_with_a_check_a_failing_tree_stops_before_anything_runs(self):
        check = f'"{sys.executable}" -c "import os,sys; sys.exit(os.path.exists(\'BAD\'))"'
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
        asked, n = [], Counter()

        def runner(**req):
            stage = req["pipeline"]["stage"]
            asked.append((stage, req.get("resume_run")))
            n[stage] += 1
            rid = f"r-{stage}-{n[stage]}"
            stopped = stage == "review" and n[stage] == 1
            (p.runs / rid).mkdir(parents=True)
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
    assert asked == [("plan", None), ("build", None), ("review", None), ("review", "r-review-1")]
    assert (out["state"], out["usd"], out["cost"]) == ("done", 0.04, "$0.0400")
    assert "missing_cost_n" not in out
