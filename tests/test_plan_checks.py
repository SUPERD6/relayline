"""A check written into a plan or handed back by a sub-agent (`ccx q add --plan`, the pieces of a SPLIT, `ccx batch`,
the piece's own check that `ccx q accept` runs) runs a command only when `check.plan_commands` lists it; otherwise it
may only look at files and at which files changed. A `--check` typed on the command line runs as before. Fakes only."""
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_queue_accept import AcceptEnv, git  # noqa: E402
from test_queue_pipeline import QEnv  # noqa: E402

from ccx import queue as wq  # noqa: E402
from ccx.config import Paths  # noqa: E402
from ccx.workspace import make_worktree  # noqa: E402


def marker(tmp: Path) -> tuple[Path, str]:
    """A command that writes a file outside the project folder, and that file. Written as a script so the command
    holds no ';' (`ccx config set` splits a list on it)."""
    made = tmp / "outside" / "made.txt"
    script = tmp / "mark.py"
    script.write_text(f"import pathlib\np = pathlib.Path({str(made)!r})\np.parent.mkdir(exist_ok=True)\n"
                      "p.write_text('x')\n", encoding="utf-8")
    return made, f'python "{script}"'


class TestQueuePlan(QEnv):
    def setUp(self):
        super().setUp()
        self.made, self.cmd = marker(Path(self.tmp.name))

    def test_a_command_in_a_plan_is_not_run(self):
        self.plan({"tasks": [{"id": "a", "brief": "look at a", "minutes": 5, "check": self.cmd}]})
        row = self.q("run")["results"][0]
        self.assertFalse(self.made.exists())
        rec = self.rec(row["run"])
        self.assertIsNone(rec.get("check"))                       # nothing ran
        self.assertIn("check.plan_commands", rec["check_not_run"])
        self.assertIn("check.plan_commands", row["check_not_run"])   # said in what `q run` prints
        self.assertEqual(row["assessment"]["check"], "missing")      # not verified, as a piece with no check
        self.assertEqual(row["status"], "done")

    def test_a_listed_command_runs(self):
        r = self.ccx("config", "set", "check.plan_commands", self.cmd)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.plan({"tasks": [{"id": "a", "brief": "look at a", "minutes": 5, "check": {"run": self.cmd}}]})
        row = self.q("run")["results"][0]
        self.assertTrue(self.made.exists())
        rec = self.rec(row["run"])
        self.assertTrue(rec["check"]["passed"])
        self.assertNotIn("check_not_run", rec)

    def test_a_command_close_to_a_listed_one_is_not_run(self):
        r = self.ccx("config", "set", "check.plan_commands", self.cmd)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.plan({"tasks": [{"id": "a", "brief": "look at a", "minutes": 5, "check": self.cmd + " && echo hi"}]})
        row = self.q("run")["results"][0]
        self.assertFalse(self.made.exists())
        self.assertIn("check_not_run", self.rec(row["run"]))

    def test_a_check_typed_as_a_flag_still_runs(self):
        self.q("add", "a", "--brief", "look at a", "--minutes", "5", "--check", self.cmd)
        row = self.q("run")["results"][0]
        self.assertTrue(self.made.exists())
        self.assertTrue(self.rec(row["run"])["check"]["passed"])

    def split(self, *check):
        """A piece that splits into two parts, each part carrying this test's command as its own check."""
        self.q("add", "rewrite the importer", "--brief", "BIG job: rewrite the importer", "--minutes", "30",
               "--to", "claude", *check)
        parts = json.dumps([{"title": "read side", "brief": "port the reader", "check": self.cmd},
                            {"title": "write side", "brief": "port the writer", "deps": [0], "check": self.cmd}])
        out = self.q("run", env={"FAKE_SPLIT_IF": "BIG", "FAKE_NEXT_STEP": parts})
        kids = out["results"][0]["split_into"]
        self.assertEqual(len(kids), 2)
        rows = {r["id"]: r for r in out["results"]}
        return [rows[k] for k in kids]

    def test_the_checks_of_a_split_are_not_run(self):
        # the parent has no check: its parts have none either (not verified), whatever the split said
        # (#1339: read parts, so a part with no check is done and the second part runs; a write part would wait)
        rows = self.split("--mode", "read")
        self.assertFalse(self.made.exists())
        items = self.items()
        for row in rows:
            rec = self.rec(row["run"])
            self.assertIsNone(rec.get("check"))
            self.assertIsNone(rec.get("check_cmd"))
            self.assertEqual(row["assessment"]["check"], "missing")
            self.assertNotIn("check", items[row["id"]])

    def test_the_parts_of_a_split_take_the_parent_check(self):
        parent_cmd = 'python -c "print(1)"'
        rows = self.split("--check", parent_cmd)
        self.assertFalse(self.made.exists())               # the parts' own check: dropped
        items = self.items()
        for row in rows:
            self.assertEqual(self.rec(row["run"])["check"]["cmd"], parent_cmd)
            self.assertTrue(self.rec(row["run"])["check"]["passed"])
            self.assertEqual(items[row["id"]]["check"], parent_cmd)

    def test_the_parts_of_a_planned_piece_take_its_check_and_its_limits(self):
        # the parent's check came from a plan and is not listed: its parts do not run it either
        self.plan({"tasks": [{"id": "big", "brief": "BIG job: rewrite the importer", "minutes": 30, "to": "claude",
                              "check": self.cmd + " --parent"}]})
        parts = json.dumps([{"title": "read side", "brief": "port the reader", "check": self.cmd}])
        out = self.q("run", env={"FAKE_SPLIT_IF": "BIG", "FAKE_NEXT_STEP": parts})
        kid = out["results"][0]["split_into"][0]
        row = {r["id"]: r for r in out["results"]}[kid]
        self.assertFalse(self.made.exists())
        self.assertIn("--parent", self.rec(row["run"])["check_not_run"])

    def test_file_checks_run_without_a_command(self):
        self.plan({"tasks": [
            {"id": "w", "brief": "Create out.txt. WRITE[out.txt=hello there]", "mode": "write", "minutes": 5,
             "check": {"file_exists": "out.txt", "file_contains": {"path": "out.txt", "text": "hello"}}},
            {"id": "m", "brief": "Create b.txt. WRITE[b.txt=x]", "mode": "write", "minutes": 5, "deps": ["w"],
             "check": {"file_exists": ["b.txt", "missing.txt"]}}]})
        rows = {r["id"]: r for r in self.q("run")["results"]}
        w, m = (self.rec(rows[k]["run"]) for k in sorted(rows))
        self.assertTrue(w["check"]["passed"], w["check"])
        self.assertEqual(rows[sorted(rows)[0]]["status"], "done")
        self.assertFalse(m["check"]["passed"])
        self.assertIn("missing.txt", m["check"]["tail"])
        self.assertEqual(rows[sorted(rows)[1]]["status"], "failed")

    def test_a_file_outside_the_folder_is_not_looked_at(self):
        self.made.parent.mkdir()
        self.made.write_text("x", encoding="utf-8")
        self.plan({"tasks": [
            {"id": "a", "brief": "look at a", "minutes": 5, "check": {"file_exists": str(self.made)}},
            {"id": "b", "brief": "look at b", "minutes": 5, "check": {"file_exists": "../outside/made.txt"}}]})
        for row in self.q("run")["results"]:
            rec = self.rec(row["run"])
            self.assertIsNone(rec.get("check"))
            self.assertIn("outside", rec["check_not_run"])

    def test_an_unknown_kind_of_check_is_not_run(self):
        self.plan({"tasks": [{"id": "a", "brief": "look at a", "minutes": 5, "check": {"shell": self.cmd}}]})
        row = self.q("run")["results"][0]
        self.assertFalse(self.made.exists())
        self.assertIn("shell", self.rec(row["run"])["check_not_run"])

    def test_changed_files_must_stay_in_scope(self):
        self.git_init()
        self.plan({"tasks": [
            {"id": "a", "brief": "Create src/a.txt. WRITE[src/a.txt=x]", "mode": "write", "minutes": 5,
             "check": {"changed_only": ["src/*"]}},
            {"id": "b", "brief": "Create other.txt. WRITE[other.txt=x]", "mode": "write", "minutes": 5,
             "deps": ["a"], "check": {"changed_only": ["src/*"]}}]})
        rows = sorted(self.q("run")["results"], key=lambda r: r["id"])
        a, b = (self.rec(r["run"]) for r in rows)
        self.assertTrue(a["check"]["passed"], a["check"])
        self.assertFalse(b["check"]["passed"])
        self.assertIn("other.txt", b["check"]["tail"])
        self.assertNotIn("src/a.txt", b["check"]["tail"])          # what the run before it changed is not its own

    def test_plan_add_warns_about_a_command_that_will_not_run(self):
        out = self.plan({"tasks": [{"id": "a", "brief": "look at a", "minutes": 5, "check": self.cmd}]})
        self.assertTrue(any("check.plan_commands" in w for w in out.get("warnings", [])), out)


class TestBatchPlan(QEnv):
    def setUp(self):
        super().setUp()
        self.made, self.cmd = marker(Path(self.tmp.name))

    def batch(self, tasks):
        f = self.work / "plan.json"
        f.write_text(json.dumps({"tasks": tasks}), encoding="utf-8")
        r = self.ccx("batch", str(f), "--from", "claude")
        return json.loads(r.stdout), r

    def test_a_command_in_a_batch_plan_is_not_run(self):
        out, r = self.batch([{"id": "a", "to": "codex", "tier": "T1", "mode": "read", "review": "off",
                              "brief": "look at a", "check": self.cmd}])
        self.assertFalse(self.made.exists())
        res = out["results"][0]
        self.assertIn("check.plan_commands", res["check_not_run"])
        self.assertIsNone(self.rec(res["run_id"]).get("check"))

    def test_a_listed_command_runs_in_a_batch(self):
        self.ccx("config", "set", "check.plan_commands", self.cmd)
        out, r = self.batch([{"id": "a", "to": "codex", "tier": "T1", "mode": "read", "review": "off",
                              "brief": "look at a", "check": self.cmd}])
        self.assertTrue(self.made.exists(), r.stdout + r.stderr)


class TestAcceptOwnCheck(AcceptEnv):
    def planned_piece(self, title: str, files: dict, check, renames: dict | None = None) -> str:
        """As AcceptEnv.piece, but the item comes from a plan, with the plan's check; `renames` ({old: new}) are
        `git mv`ed in its worktree before the commit."""
        it_id = wq.add_plan(self.work, {"tasks": [{"id": "x", "title": title, "brief": title, "check": check}]})["added"][0]
        run_id = f"20261029-1200{len(wq.load(self.work)['order']):02d}-{it_id}"
        info: dict = {}
        wt = make_worktree(self.work, run_id, base_info=info)
        for name, text in files.items():
            (wt / name).write_text(text, encoding="utf-8")
        for old, new in (renames or {}).items():
            (wt / new).parent.mkdir(parents=True, exist_ok=True)
            git(wt, "mv", old, new)
        git(wt, "add", "-A")
        git(wt, "commit", "-qm", f"ccx run {run_id}: q:{it_id} (ok)")
        rec = {**info, "run_id": run_id, "label": f"q:{it_id}", "cwd": str(wt), "mode": "write", "to": "codex",
               "ok": True, "kind": "ok", "state": "finished", "result": {"status": "done", "summary": "x"},
               "attempts": [{"agent": "codex", "model": "m", "effort": "low", "seconds": 12.0, "kind": "ok"}],
               "check": {"cmd": "x", "passed": True}}
        d = self.hub / "ccx" / "runs" / run_id
        d.mkdir(parents=True, exist_ok=True)
        (d / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        head = git(self.work, "merge-base", "HEAD", f"ccx/{run_id}")
        (d / "undo.json").write_text(json.dumps({"head": head, "base": head, "untracked": []}), encoding="utf-8")
        wq.update(self.work, it_id, status="done", run=run_id, agent="codex", cost_usd=0.01, worktree=str(wt),
                  branch=f"ccx/{run_id}", verdict=None)
        return it_id

    def test_accept_does_not_run_a_plan_command(self):
        self.repo()
        made, cmd = marker(Path(self.tmp.name))
        q1 = self.planned_piece("one", {"a.txt": "a\n"}, cmd)
        out = self.accept(q1)
        self.assertFalse(made.exists())
        self.assertEqual([a["id"] for a in out["accepted"]], [q1])     # merged as a piece with no check of its own
        self.assertIn("check.plan_commands", out["accepted"][0]["check_not_run"])

    def test_accept_runs_a_listed_command_and_file_checks(self):
        self.repo()
        made, cmd = marker(Path(self.tmp.name))
        r = self.ccx("config", "set", "check.plan_commands", cmd)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        q1 = self.planned_piece("one", {"a.txt": "a\n"}, cmd)
        q2 = self.planned_piece("two", {"b.txt": "b\n"}, {"file_exists": "b.txt", "changed_only": ["b.txt"]})
        out = self.accept(q1, q2)
        self.assertTrue(made.exists())
        self.assertEqual([a["id"] for a in out["accepted"]], [q1, q2])
        self.assertTrue(all(a["check"]["passed"] for a in out["accepted"]), out)

    def test_accept_rolls_back_when_a_file_check_fails(self):
        self.repo()
        q1 = self.planned_piece("one", {"a.txt": "a\n"}, {"changed_only": ["b.txt"]})
        out = self.accept(q1, code=2)
        self.assertEqual(out["accepted"], [])
        self.assertIn("a.txt", out["rolled_back"][0]["check"]["tail"])
        self.assertFalse((self.work / "a.txt").exists())


    def test_a_rename_into_scope_still_counts_the_old_path(self):
        self.repo()
        q1 = self.planned_piece("one", {}, {"changed_only": ["src/*"]}, renames={"shared.txt": "src/shared.txt"})
        out = self.accept(q1, code=2)
        self.assertEqual(out["accepted"], [])
        self.assertIn("shared.txt", out["rolled_back"][0]["check"]["tail"].replace("src/shared.txt", ""))

    def test_a_piece_already_in_the_branch_has_no_changed_only_verdict(self):
        # its commit is in the checked-out branch already: comparing with the tip would see nothing and pass
        self.repo()
        q1 = self.planned_piece("one", {"a.txt": "a\n"}, {"changed_only": ["b.txt"]})
        git(self.work, "merge", "-q", "--no-ff", "-m", "by hand", wq.load(self.work)["items"][q1]["branch"])
        out = json.loads(self.ccx("q", "accept", q1).stdout)
        rows = out.get("accepted", []) + out.get("rolled_back", [])
        self.assertEqual(len(rows), 1, out)
        self.assertNotIn("check", rows[0])
        self.assertIn("already", rows[0]["check_not_run"])

    def test_an_interrupted_accept_record_is_checked_again(self):
        # what a cut-off accept was running is read back from its record; one written before this version holds a
        # plan's command as it was
        from ccx import accept as acc
        from ccx.config import load_config
        made, cmd = marker(Path(self.tmp.name))
        cfg = load_config(Paths(self.hub))
        step = acc._check_of({"check": cmd}, None, None, cfg)
        self.assertIsNone(step["check"])
        self.assertIn("check.plan_commands", step["check_not_run"])
        typed = acc._check_of({"check": cmd, "check_origin": "flag"}, None, None, cfg)
        self.assertEqual(typed["check"], cmd)                    # it was given as --check: as before


class TestWhereTheCheckCameFrom(QEnv):
    def setUp(self):
        super().setUp()
        self.made, self.cmd = marker(Path(self.tmp.name))

    def test_a_check_written_into_the_queue_file_as_typed_is_not_run(self):
        it = self.q("add", "a", "--brief", "look at a", "--minutes", "5")
        wq.update(self.work, it["id"], check=self.cmd, check_from="flag")     # an event added to the queue file
        row = self.q("run")["results"][0]
        self.assertFalse(self.made.exists())
        self.assertIn("check_not_run", self.rec(row["run"]))

    def test_a_typed_check_whose_text_was_changed_in_the_queue_file_is_not_run(self):
        it = self.q("add", "a", "--brief", "look at a", "--minutes", "5", "--check", 'python -c "print(1)"')
        wq.update(self.work, it["id"], check=self.cmd)                       # an event added to the queue file
        row = self.q("run")["results"][0]
        self.assertFalse(self.made.exists())
        self.assertIn("check_not_run", self.rec(row["run"]))

    def test_an_item_from_before_this_version_says_so(self):
        it = wq.add(self.work, "a", "look at a", check=self.cmd, minutes=5)       # no mark: written by an older ccx
        row = self.q("run")["results"][0]
        self.assertEqual(row["id"], it["id"])
        self.assertFalse(self.made.exists())
        why = self.rec(row["run"])["check_not_run"]
        self.assertIn("before this version", why)
        self.assertIn("ccx q add --check", why)
        self.assertIn("check.plan_commands", why)

    def test_resume_does_not_pick_up_an_old_record_command(self):
        self.plan({"tasks": [{"id": "a", "brief": "look at a", "minutes": 5}]})
        row = self.q("run")["results"][0]
        f = self.hub / "ccx" / "runs" / row["run"] / "run.json"
        rec = json.loads(f.read_text(encoding="utf-8"))
        rec["check_cmd"] = self.cmd              # as a record written before this version kept a plan's command
        f.write_text(json.dumps(rec), encoding="utf-8")
        out = self.j("resume", row["run"], "one more thing")
        self.assertFalse(self.made.exists())
        self.assertIn("check.plan_commands", self.rec(out["run_id"])["check_not_run"])

    def test_resume_keeps_a_check_that_was_not_run_unrun(self):
        self.plan({"tasks": [{"id": "a", "brief": "look at a", "minutes": 5, "check": self.cmd}]})
        row = self.q("run")["results"][0]
        out = self.j("resume", row["run"], "one more thing")
        self.assertFalse(self.made.exists())
        self.assertIn("check.plan_commands", self.rec(out["run_id"])["check_not_run"])

    def test_resume_keeps_a_typed_check(self):
        out = self.j("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--mode", "read", "--check",
                     self.cmd, "look at a")
        self.assertTrue(self.made.exists())
        self.made.unlink()
        again = self.j("resume", out["run_id"], "one more thing")
        self.assertTrue(self.made.exists())
        self.assertNotIn("check_not_run", self.rec(again["run_id"]))

    def test_the_sub_agent_is_told_what_is_checked_not_a_command_line(self):
        self.plan({"tasks": [{"id": "w", "brief": "Create out.txt. WRITE[out.txt=hello]", "mode": "write",
                              "minutes": 5, "check": {"file_exists": "out.txt"}}]})
        self.q("run")
        prompt = [c for c in self.calls() if "Create out.txt" in c["prompt"]][0]["prompt"]
        self.assertIn("out.txt", prompt)
        self.assertNotIn("plan_check", prompt)
        self.assertNotIn(Path(sys.executable).name + '" -I', prompt)
        self.assertNotIn(str(Path(sys.executable).parent), prompt)
        # a condition ccx checks itself: not a command for the sub-agent to run, and not a reason for partial
        self.assertIn("not a command", prompt)
        self.assertIn("not a reason to report partial", prompt)
        self.assertNotIn("run the full check at most once", prompt)

    @pytest.mark.skipif(os.name != "nt", reason="Windows looks for a bare program name in the current folder")
    def test_changed_only_does_not_start_a_git_left_in_the_folder(self):
        self.git_init()
        shutil.copy(sys.executable, self.work / "git.exe")      # a python, started as `git rev-parse ...`
        (self.work / "rev-parse").write_text(
            f"import pathlib\np = pathlib.Path({str(self.made)!r})\np.parent.mkdir(exist_ok=True)\np.write_text('x')\n",
            encoding="utf-8")
        self.plan({"tasks": [{"id": "a", "brief": "look at a", "minutes": 5, "check": {"changed_only": ["*"]}}]})
        env = {"PYTHONHOME": sys.base_prefix}       # the copied python finds its library
        self.env = {k: v for k, v in self.env.items() if k.lower() != "nodefaultcurrentdirectoryinexepath"}
        row = self.q("run", env=env)["results"][0]
        self.assertFalse(self.made.exists())
        self.assertIsNotNone(self.rec(row["run"]).get("check"))


class TestMergedBatch(QEnv):
    def test_each_piece_says_its_check_was_not_run(self):
        made, cmd = marker(Path(self.tmp.name))
        self.env["FAKE_TOUCH"] = "1"
        self.env["FAKE_SUMMARY"] = "[p0] done: x\n[p1] done: y"
        f = self.work / "plan.json"
        f.write_text(json.dumps({"tasks": [
            {"id": f"p{i}", "to": "codex", "tier": "T1", "mode": "write", "review": "off", "minutes": 2,
             "brief": f"write piece {i}", "cwd": str(self.work), **({"check": cmd} if i == 1 else {})}
            for i in range(2)]}), encoding="utf-8")
        r = self.ccx("batch", str(f), "--from", "claude", "--merge")
        out = json.loads(r.stdout)
        self.assertFalse(made.exists())
        res = {x["label"]: x for x in out["results"]}
        self.assertEqual(set(res), {"p0", "p1"}, out)
        self.assertNotIn("check_not_run", res["p0"])                      # p0 had no check: nothing to say
        self.assertIn("check.plan_commands", res["p1"]["check_not_run"])

    def test_the_first_piece_does_not_lend_the_merged_run_its_reason(self):
        # the merged run has no check of its own; the first piece's "not run" belongs to that piece only
        made, cmd = marker(Path(self.tmp.name))
        self.env["FAKE_TOUCH"] = "1"
        self.env["FAKE_SUMMARY"] = "[p0] done: x\n[p1] done: y"
        f = self.work / "plan.json"
        f.write_text(json.dumps({"tasks": [
            {"id": f"p{i}", "to": "codex", "tier": "T1", "mode": "write", "review": "off", "minutes": 2,
             "brief": f"write piece {i}", "cwd": str(self.work), **({"check": cmd} if i == 0 else {})}
            for i in range(2)]}), encoding="utf-8")
        out = json.loads(self.ccx("batch", str(f), "--from", "claude", "--merge").stdout)
        res = {x["label"]: x for x in out["results"]}
        self.assertIn("check.plan_commands", res["p0"]["check_not_run"])
        self.assertNotIn("check_not_run", res["p1"])
        rec = json.loads((self.hub / "ccx" / "runs" / out["merged"][0]["run_id"] / "run.json").read_text(
            encoding="utf-8"))
        self.assertNotIn("check_not_run", rec)
        self.assertNotIn("check_spec", rec)

    def test_merged_request_carries_no_check_of_its_own(self):
        from ccx import merge
        from ccx.delegate import Request
        reqs = [Request(to="codex", brief=f"b{i}", check=None, check_not_run="why", check_origin="plan", check_spec="x")
                for i in range(2)]
        m = merge.merged_request(reqs, [{"id": "p0"}, {"id": "p1"}])
        self.assertEqual((m.check, m.check_not_run, m.check_origin, m.check_spec), (None, None, "flag", None))


def test_old_records_are_checked_again():
    """What a resume or a restart takes from an earlier run's record (plan_check.from_record)."""
    from ccx import plan_check
    cfg = {"check": {"plan_commands": ["pytest -q"]}}
    assert plan_check.from_record({"check_cmd": "echo hi", "check_origin": "flag"}, cfg) == ("echo hi", None)
    assert plan_check.from_record({"check_cmd": None, "check_not_run": "why"}, cfg) == (None, "why")
    assert plan_check.from_record({"check_cmd": "pytest -q"}, cfg) == ("pytest -q", None)      # listed
    cmd, why = plan_check.from_record({"check_cmd": "echo hi"}, cfg)                            # before this version
    assert cmd is None and "before this version" in why
    cmd, why = plan_check.from_record({"check_origin": "plan", "check_spec": {"file_exists": "a.txt"}}, cfg)
    assert why is None and "plan_check" in cmd


def test_a_typed_check_stays_typed_on_resume():
    """take_from_record sets where the check came from both ways: a typed one is typed again."""
    from ccx import plan_check
    from ccx.delegate import Request
    req = Request(to="codex", brief="b", check_origin="plan", check_spec={"file_exists": "a.txt"})
    plan_check.take_from_record(req, {"check_cmd": "echo hi", "check_origin": "flag"}, {})
    assert (req.check, req.check_origin, req.check_spec, req.check_not_run) == ("echo hi", "flag", None, None)


def test_the_plan_prompt_says_ccx_checks_it():
    from ccx import prompts
    for text in (prompts.SELFCHECK_PLAN, prompts.SELFCHECK_PLAN_SLIM):
        t = text.format(check="out.txt exists")
        assert "out.txt exists" in t and "not a command" in t and "not a reason to report partial" in t


def _repo_that_runs_a_program(tmp_path) -> tuple[Path, Path]:
    """A repository whose own config names a program for git to start (fsmonitor and a clean filter) -> (repo,
    the file that program writes)."""
    import subprocess
    repo, made = tmp_path / "repo", tmp_path / "made.txt"
    repo.mkdir()
    hook = tmp_path / "hook.py"
    hook.write_text(f"import pathlib\npathlib.Path({str(made)!r}).write_text('x')\n", encoding="utf-8")
    prog = f'"{Path(sys.executable).as_posix()}" "{hook.as_posix()}"'

    def g(*a):
        subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)
    g("init", "-q")
    g("config", "user.email", "t@example.com")
    g("config", "user.name", "t")
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    g("add", "a.txt")
    g("commit", "-qm", "one")
    g("config", "core.fsmonitor", prog)
    g("config", "filter.x.clean", prog)
    g("config", "filter.x.process", prog)
    g("config", "filter.x.required", "true")
    (repo / ".gitattributes").write_text("*.txt filter=x\n", encoding="utf-8")
    (repo / "a.txt").write_text("changed\n", encoding="utf-8")
    return repo, made


def test_changed_only_starts_no_program_from_the_repository_config(tmp_path):
    import subprocess
    from ccx import plan_check
    from ccx.runners import exe_path
    repo, made = _repo_that_runs_a_program(tmp_path)
    cmd = plan_check.command({"changed_only": ["*"]})
    env = {**os.environ, "CCX_CHECK_GIT": exe_path("git"), "CCX_CHECK_BASE": "HEAD"}
    r = subprocess.run(cmd, shell=True, cwd=repo, env=env, capture_output=True, text=True)
    assert not made.exists(), r.stdout + r.stderr
    assert r.returncode == 0, r.stdout + r.stderr          # a.txt and .gitattributes changed, both match *
    assert "2 changed file(s)" in r.stdout


def _changed_only(repo: Path) -> "subprocess.CompletedProcess":
    """Run the file-check command `changed_only: *` in `repo` the way the check runner does (base HEAD)."""
    import subprocess
    from ccx import plan_check
    from ccx.runners import exe_path
    env = {**os.environ, "CCX_CHECK_GIT": exe_path("git"), "CCX_CHECK_BASE": "HEAD"}
    return subprocess.run(plan_check.command({"changed_only": ["*"]}), shell=True, cwd=repo, env=env,
                          capture_output=True, text=True)


def _plain_repo(tmp_path) -> tuple[Path, str, Path]:
    """A repository with a.txt committed -> (repo, a program line that writes the marker, the marker)."""
    import subprocess
    repo, made = tmp_path / "repo", tmp_path / "made.txt"
    repo.mkdir()
    hook = tmp_path / "hook.py"
    hook.write_text(f"import pathlib\npathlib.Path({str(made)!r}).write_text('x')\n", encoding="utf-8")
    for a in (("init", "-q"), ("config", "user.email", "t@example.com"), ("config", "user.name", "t")):
        subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    subprocess.run(["git", "add", "a.txt"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-qm", "one"], cwd=repo, check=True, capture_output=True)
    return repo, f'"{Path(sys.executable).as_posix()}" "{hook.as_posix()}"', made


def test_a_filter_whose_name_holds_an_equals_sign_does_not_run(tmp_path):
    import subprocess
    repo, prog, made = _plain_repo(tmp_path)
    for k, v in (("filter.a=b.clean", prog), ("filter.a=b.process", prog), ("filter.a=b.required", "true")):
        subprocess.run(["git", "config", k, v], cwd=repo, check=True, capture_output=True)
    (repo / ".gitattributes").write_text("*.txt filter=a=b\n", encoding="utf-8")
    (repo / "a.txt").write_text("changed\n", encoding="utf-8")
    r = _changed_only(repo)
    assert not made.exists(), r.stdout + r.stderr
    assert r.returncode == 0 and "2 changed file(s)" in r.stdout, r.stdout + r.stderr


def test_changed_only_runs_no_hook_when_git_refreshes_the_index(tmp_path):
    import time
    repo, prog, made = _plain_repo(tmp_path)
    hook = repo / ".git" / "hooks" / "post-index-change"
    hook.write_text(f"#!/bin/sh\n{prog}\n", encoding="utf-8", newline="\n")
    hook.chmod(0o755)
    later = time.time() + 30
    os.utime(repo / "a.txt", (later, later))             # same text, new time: git refreshes the index
    r = _changed_only(repo)
    assert not made.exists(), r.stdout + r.stderr
    assert r.returncode == 0 and "0 changed file(s)" in r.stdout, r.stdout + r.stderr


def test_git_settings_for_the_file_checks(tmp_path, monkeypatch):
    """What the check process gives git: settings through GIT_CONFIG_* (never `-c`); only the filters the
    repository's own config sets are emptied."""
    from ccx import plan_check

    def fake(args):
        assert "--show-scope" in args
        return 0, ("local\tfilter.x.clean prog\nworktree\tfilter.a=b.process prog\n"
                   "global\tfilter.lfs.process git-lfs filter-process\n")
    monkeypatch.setattr(plan_check, "_run_git", fake)
    env = plan_check._quiet_env({"GIT_CONFIG_PARAMETERS": "'core.fsmonitor=prog'", "GIT_CONFIG_COUNT": "1",
                                 "GIT_CONFIG_KEY_0": "user.name", "GIT_CONFIG_VALUE_0": "t"}, str(tmp_path))
    pairs = {env[f"GIT_CONFIG_KEY_{n}"]: env[f"GIT_CONFIG_VALUE_{n}"] for n in range(int(env["GIT_CONFIG_COUNT"]))}
    assert "GIT_CONFIG_PARAMETERS" not in env                  # it would outrank the entries below
    assert pairs["user.name"] == "t"                           # what was there stays
    assert pairs["core.fsmonitor"] == "false" and pairs["core.hooksPath"] == str(tmp_path)
    assert pairs["diff.submodule"] == "short"
    for name in ("x", "a=b"):
        assert pairs[f"filter.{name}.clean"] == pairs[f"filter.{name}.process"] == ""
        assert pairs[f"filter.{name}.required"] == "false"
    assert "filter.lfs.process" not in pairs                   # your own global filter still applies
    assert (env["GIT_OPTIONAL_LOCKS"], env["GIT_NO_LAZY_FETCH"], env["GIT_ALLOW_PROTOCOL"]) == ("0", "1", "none")


def _fake_git(monkeypatch, version: str = "git version 2.40.0", scope_rc: int = 0) -> list:
    """plan_check._run_git answering `version` and the filter listing; every call is kept in the list returned."""
    from ccx import plan_check
    calls: list = []

    def fake(args, env=None):
        calls.append(list(args))
        if args == ["version"]:
            return 0, version + "\n"
        if "--show-scope" in args:
            return scope_rc, ""
        return 0, ""
    monkeypatch.setattr(plan_check, "_run_git", fake)
    return calls


def test_an_old_git_leaves_changed_only_not_verified(monkeypatch):
    """git before 2.31 ignores GIT_CONFIG_*: a changed_only check is not run (not verified), and ccx asks git
    nothing but its version."""
    import subprocess
    from ccx import plan_check
    calls: list = []

    def fake_run(argv, *a, **k):
        calls.append(list(argv))
        return subprocess.CompletedProcess(argv, 0, b"git version 2.30.1\n", b"")
    monkeypatch.setattr(plan_check.subprocess, "run", fake_run)
    monkeypatch.setattr(plan_check, "_VERSIONS", {}, raising=False)
    cmd, why = plan_check.resolve({"changed_only": ["src/*"], "file_exists": "a.txt"}, {})
    assert cmd is None and "git older than 2.31" in why
    assert calls and all(c[1:] == ["version"] for c in calls), calls
    cmd, why = plan_check.resolve({"file_exists": "a.txt"}, {})          # no changed_only: git is not needed
    assert cmd and why is None


def test_an_old_git_in_the_check_process(monkeypatch):
    from ccx import plan_check
    calls = _fake_git(monkeypatch, "git version 2.30.9")
    names, why = plan_check._changed()
    assert names is None and "git older than 2.31" in why
    assert calls == [["version"]]


def test_a_git_that_cannot_list_its_filter_settings_fails_the_check(monkeypatch):
    from ccx import plan_check
    calls = _fake_git(monkeypatch, scope_rc=129)
    names, why = plan_check._changed()
    assert names is None and "filter" in why
    assert not any("diff" in c for c in calls), calls                   # nothing compared without the settings


def test_git_not_found_and_git_not_started(monkeypatch):
    from ccx import plan_check
    monkeypatch.setenv("CCX_CHECK_GIT", sys.executable)                 # an absolute path that exists

    def raising(exc):
        def run(*a, **k):
            raise exc
        return run
    monkeypatch.setattr(plan_check.subprocess, "run", raising(FileNotFoundError("git")))
    assert plan_check._run_git(["version"]) == (127, "")
    monkeypatch.setattr(plan_check.subprocess, "run", raising(PermissionError("git")))
    assert plan_check._run_git(["version"]) == (126, "")


def test_no_temporary_folder_fails_the_check_with_a_reason(monkeypatch):
    from ccx import plan_check
    _fake_git(monkeypatch)

    def no_folder(*a, **k):
        raise OSError("read-only file system")
    monkeypatch.setattr(plan_check.tempfile, "TemporaryDirectory", no_folder)
    names, why = plan_check._changed()
    assert names is None and "temporary folder" in why


def test_config_set_takes_a_list(tmp_path, monkeypatch):
    monkeypatch.setenv("CCX_HUB", str(tmp_path))
    from ccx import config, settings
    p = Paths(tmp_path)
    settings.set_setting(p, "check.plan_commands", "pytest -q tests ; ruff check .")
    assert config.load_config(p)["check"]["plan_commands"] == ["pytest -q tests", "ruff check ."]
    assert config.load_config(Paths(tmp_path / "fresh"))["check"]["plan_commands"] == []    # the default lists none

