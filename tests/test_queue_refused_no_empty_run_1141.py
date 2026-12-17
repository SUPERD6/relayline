"""#1141: a queue piece that stops before its run writes any record (the model list refuses its model, or run() raises
for another reason) is `failed` with its reason in `summary`, and it names no run: the run folder `_one` drew up front
holds nothing, so `ccx show <id>` could not find it and `show --wait` waited on it until the timeout. The empty folder
is removed (only when it is empty); a folder that holds anything, a record or another file, keeps being named (#143).
Fake CLIs only."""
import contextlib
import io
import json
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_adapters import AdapterEnv  # noqa: E402

LUNA, SOL = "gpt-6-luna", "gpt-6.1-sol"


class Base(AdapterEnv):
    def add(self):
        return self.j("q", "add", "fix state", "--brief", "fix state.txt", "--minutes", "5", "--to", "codex")

    def run_dirs(self):
        runs = self.hub / "ccx" / "runs"
        return sorted(d.name for d in runs.iterdir()) if runs.exists() else []

    def queue_rows(self):
        f = next(self.work.rglob("queue.jsonl"))
        return [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()]

    def last_update(self, item_id):
        return [r for r in self.queue_rows() if r.get("ev") == "update" and r.get("id") == item_id][-1]

    def _run_in_process(self, boom, prepare=None, rmdir=None):
        """`q run` in this process with run() replaced by boom; prepare(item) may change the piece first; rmdir:
        what os.rmdir does meanwhile (None: the real one)."""
        item = self.add()
        if prepare:
            prepare(item)
        buf = io.StringIO()
        with mock.patch.dict("os.environ", self.env), mock.patch("ccx.commands.workqueue.run", side_effect=boom), \
                contextlib.redirect_stdout(buf):
            from ccx.cli import main
            if rmdir:
                with mock.patch("ccx.commands.workqueue.os.rmdir", side_effect=rmdir):
                    main(["q", "run", "--max", "1", "--from", "claude", "--cwd", str(self.work)])
            else:
                main(["q", "run", "--max", "1", "--from", "claude", "--cwd", str(self.work)])
        return item, json.loads(buf.getvalue())


class TestRefusedByTheList(Base):
    def test_a_list_that_leaves_nothing_to_pick_delegates_nothing_and_leaves_no_run_or_empty_folder(self):
        # #1059: ccx now picks among the listed models; with none it can rank the piece is not delegated (it stays
        # `todo` with the reason, as for any other "not delegated"), and nothing starts
        self.j("config", "set", "security.allowed_models", "codex:an-unpriced-model")
        item = self.add()
        out = self.j("q", "run", "--max", "1", "--from", "claude")
        res = out["results"][0]
        self.assertEqual(res["status"], "todo")
        self.assertIn("security.allowed_models", res["skipped"])
        self.assertNotIn("run", res)
        last = self.last_update(item["id"])
        self.assertEqual(last["status"], "todo")
        self.assertIn("security.allowed_models", last["summary"])
        self.assertEqual(self.run_dirs(), [])                                    # no empty folder left behind
        self.assertEqual(self.calls(), [])

    def test_a_model_the_list_leaves_out_is_not_picked_the_listed_one_is(self):
        self.j("config", "set", "security.allowed_models", f"codex:{SOL}")      # the default pick is luna: not picked
        item = self.add()
        out = self.j("q", "run", "--max", "1", "--from", "claude")
        self.assertEqual(out["results"][0]["status"], "done", out)
        self.assertEqual([c for c in self.calls() if LUNA in json.dumps(c)], [])

    def test_the_q_commands_cope_with_a_failed_piece_that_names_no_run(self):
        item, _ = self._run_in_process(RuntimeError("refused before any record"))
        ls = self.ccx("q", "ls")
        self.assertEqual(ls.returncode, 0, ls.stdout + ls.stderr)
        self.assertIn("failed", ls.stdout)
        self.assertEqual(self.ccx("q", "ls", "--long").returncode, 0)
        acc = self.ccx("q", "accept", item["id"], "--dry-run")
        self.assertNotIn("Traceback", acc.stderr)
        self.assertEqual(self.ccx("q", "resume", "--max", "1", "--from", "claude").returncode, 0)
        done = self.ccx("q", "done", item["id"], "--ok", "0", "--note", "refused")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_a_model_in_the_list_runs_as_before(self):
        self.j("config", "set", "security.allowed_models", f"codex:{LUNA}")
        item = self.add()
        out = self.j("q", "run", "--max", "1", "--from", "claude")
        res = out["results"][0]
        self.assertEqual(res["status"], "done", res)
        self.assertTrue((self.hub / "ccx" / "runs" / res["run"] / "run.json").exists())
        self.assertEqual(self.last_update(item["id"])["run"], res["run"])


class TestOtherEarlyFailures(Base):
    """run() raising before it wrote a record, for any reason, is the same shape."""

    def test_a_rerun_keeps_naming_the_earlier_run_that_has_a_record(self):
        from ccx import queue as wq
        old = self.hub / "ccx" / "runs" / "20260101-000000-aaaa"

        def prepare(item):
            old.mkdir(parents=True)
            (old / "run.json").write_text('{"run_id": "20260101-000000-aaaa", "to": "codex"}', encoding="utf-8")
            wq.update(self.work, item["id"], run=old.name, agent="codex")
        item, out = self._run_in_process(RuntimeError("boom on the rerun"), prepare=prepare)
        res = out["results"][0]
        self.assertEqual(res["status"], "failed")
        self.assertIn("boom on the rerun", res["error"])
        self.assertNotIn("run", res)
        last = self.last_update(item["id"])
        self.assertEqual(last["status"], "failed")
        self.assertIn("boom on the rerun", last["summary"])
        self.assertEqual(wq.load(self.work)["items"][item["id"]]["run"], old.name)    # still the earlier run
        self.assertTrue((old / "run.json").exists())
        self.assertEqual(self.run_dirs(), [old.name])                                  # the new empty one is gone

    def test_a_folder_that_cannot_be_removed_is_still_named(self):
        def denied(path):
            raise PermissionError("denied")
        item, out = self._run_in_process(RuntimeError("boom"), rmdir=denied)
        res = out["results"][0]
        self.assertEqual(res["status"], "failed")
        self.assertEqual(self.run_dirs(), [res["run"]])                                # still there, and named
        self.assertEqual(self.last_update(item["id"])["run"], res["run"])

    def test_another_exception_before_any_record_leaves_no_run(self):
        item, out = self._run_in_process(RuntimeError("boom before any record"))
        res = out["results"][0]
        self.assertEqual(res["status"], "failed")
        self.assertIn("boom before any record", res["error"])
        self.assertNotIn("run", res)
        last = self.last_update(item["id"])
        self.assertIn("boom before any record", last["summary"])
        self.assertNotIn("run", last)
        self.assertEqual(self.run_dirs(), [])

    def test_a_folder_with_something_in_it_is_kept(self):
        def boom(req, p):
            (p.runs / req.run_id / "beat").write_text("1", encoding="utf-8")        # started, then died
            raise RuntimeError("late boom")
        item, out = self._run_in_process(boom)
        res = out["results"][0]
        self.assertEqual(res["status"], "failed")
        self.assertEqual(self.run_dirs(), [res["run"]])                              # not emptied, not deleted
        self.assertEqual(self.last_update(item["id"])["run"], res["run"])            # and still named (#143)

    def test_a_failure_after_the_record_was_written_still_names_the_run(self):
        from ccx.delegate import run as real_run

        def after(req, p):
            real_run(req, p)
            raise RuntimeError("late failure")
        item, out = self._run_in_process(after)
        res = out["results"][0]
        self.assertEqual(res["status"], "failed")
        run_id = res["run"]
        self.assertTrue((self.hub / "ccx" / "runs" / run_id / "run.json").exists())
        self.assertEqual(self.last_update(item["id"])["run"], run_id)
