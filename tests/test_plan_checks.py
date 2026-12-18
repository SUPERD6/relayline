"""A check written into a plan or handed back by a sub-agent (`ccx q add --plan`, the pieces of a SPLIT, `ccx batch`,
the piece's own check that `ccx q accept` runs) runs a command only when `check.plan_commands` lists it; otherwise it
may only look at files and at which files changed. A `--check` typed on the command line runs as before. Fakes only."""
import json
import sys
from pathlib import Path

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
        rows = self.split()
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
    def planned_piece(self, title: str, files: dict, check) -> str:
        """As AcceptEnv.piece, but the item comes from a plan, with the plan's check."""
        it_id = wq.add_plan(self.work, {"tasks": [{"id": "x", "title": title, "brief": title, "check": check}]})["added"][0]
        run_id = f"20261029-1200{len(wq.load(self.work)['order']):02d}-{it_id}"
        info: dict = {}
        wt = make_worktree(self.work, run_id, base_info=info)
        for name, text in files.items():
            (wt / name).write_text(text, encoding="utf-8")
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


def test_config_set_takes_a_list(tmp_path, monkeypatch):
    monkeypatch.setenv("CCX_HUB", str(tmp_path))
    from ccx import config
    p = Paths(tmp_path)
    config.set_setting(p, "check.plan_commands", "pytest -q tests ; ruff check .")
    assert config.load_config(p)["check"]["plan_commands"] == ["pytest -q tests", "ruff check ."]
    assert config.load_config(Paths(tmp_path / "fresh"))["check"]["plan_commands"] == []    # the default lists none

