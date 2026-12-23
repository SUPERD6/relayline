"""The detached half of --bg that ends before its run started leaves a finished record, so that `ccx show ID --wait` in
another call says why at once (#1613)."""
import json
import os
import subprocess
import sys
from types import SimpleNamespace

from ccx.commands import delegation
from ccx.config import Paths
from test_adapters import AdapterEnv

NO_KEY = {"DEEPSEEK_API_KEY": ""}
RUN = ("run", "--new", "--from", "claude", "--to", "deepseek", "--model", "deepseek-flash", "--mode", "read", "--bg")


class TestBgRecord(AdapterEnv):
    def show(self, rid):
        r = subprocess.run([sys.executable, str(self.ccx_entrypoint), "show", rid, "--wait"], cwd=self.work, env=self.env,
                           capture_output=True, encoding="utf-8", timeout=60)
        return json.loads(r.stdout)

    def refused(self, out, word, calls=0):
        self.assertEqual((out["kind"], out["ok"]), ("refused", False), out)
        self.assertIn(word, json.dumps(out))
        self.assertIn("bg.log", json.dumps(out))
        self.assertEqual(len(self.calls()), calls)                  # nobody was paid

    def test_refused_after_its_first_files(self):
        rid = json.loads(self.ccx(*RUN, "look at a.py", env=NO_KEY).stdout)["run_id"]
        self.refused(self.show(rid), "DEEPSEEK_API_KEY")

    def test_refused_before_any_file(self):
        rid = json.loads(self.ccx("run", "--from", "claude", "--to", "claude", "--model", "sonnet", "--effort", "low",
                                  "--fork", "--bg", "implement x").stdout)["run_id"]
        self.refused(self.show(rid), "--fork")

    def test_waiting_in_the_same_call_still_shows_the_log(self):
        r = self.ccx(*RUN, "--wait", "90", "look at a.py", env=NO_KEY)
        out = json.loads(r.stdout)
        self.assertEqual((r.returncode, out["state"], out["ok"]), (2, "failed", False), out)
        self.assertIn("the background ccx process ended before the run started", out["error"])
        self.assertIn("DEEPSEEK_API_KEY", out["error"])
        self.assertIn("DEEPSEEK_API_KEY", out["log_tail"])
        self.assertEqual(out["exit"], 3)
        self.assertTrue(out["log"].endswith("bg.log"))

    def test_a_resume_too(self):
        first = json.loads(self.ccx(*RUN[:-1], "look at a.py", env={"DEEPSEEK_API_KEY": "test-key"}).stdout)["run_id"]
        n = len(self.calls())
        self.assertGreater(n, 0)
        worked_in, self.work = self.work.resolve(), self.work.parent / "elsewhere"
        self.work.mkdir()
        rid = json.loads(self.ccx("resume", first, "--from", "claude", "--bg", "go on", env=NO_KEY).stdout)["run_id"]
        self.refused(self.show(rid), "DEEPSEEK_API_KEY", calls=n)
        rec = self.rec(rid)
        self.assertEqual((rec["to"], rec["cwd"]), ("deepseek", str(worked_in)))      # as the run it goes on from

    def test_the_notice_to_the_lead_gives_the_reason(self):
        from ccx.wake import final_line
        rid = json.loads(self.ccx(*RUN, "look at a.py", env=NO_KEY).stdout)["run_id"]
        self.show(rid)
        self.assertIn("DEEPSEEK_API_KEY", final_line(Paths(self.hub), rid))

    def test_the_notice_of_a_hold_ends_with_what_to_type(self):
        from ccx.wake import final_line
        rid = json.loads(self.ccx(*RUN, "look at a.py", env=NO_KEY).stdout)["run_id"]
        self.show(rid)
        f = Paths(self.hub).runs / rid / "run.json"
        rec = json.loads(f.read_text(encoding="utf-8"))
        why = f"held: {'why ' * 120}type `ccx held --kind git --ok` in a terminal"
        f.write_text(json.dumps({**rec, "error": why}), encoding="utf-8")
        self.assertIn(why, final_line(Paths(self.hub), rid))

    def test_a_stop_that_is_no_error_gives_its_own_reason(self):
        # what `ccx ui` starts has no parent that looked first: it is told in the detached half
        for flags, why, then in ((("--autonomy", "L0", "--mode", "write", "add a.py"), "L0: the manager only proposes", "--approved"),
                                 (("--mode", "read", "--preflight-files", "read `src/none.py`"), "src/none.py", "--no-preflight-files"),
                                 (("--mode", "read", "--strict-brief", "read `src/none.py`"), "src/none.py", "--strict-brief")):
            p, d, _a = self.folder(flags[2])
            self.ccx("run", "--from", "claude", "--to", "codex", "--tier", "T1", *flags, env={"CCX_RUN_ID": d.name})
            rec = json.loads((d / "run.json").read_text(encoding="utf-8"))
            self.assertEqual(rec["kind"], "refused", rec)
            self.assertIn(why, rec["error"])
            self.assertIn(then, rec["result"]["next_step"])
            self.assertEqual(self.calls(), [])

    def folder(self, name="bg"):
        p = Paths(self.hub)
        d = p.runs / f"20260101-000000-{name.strip('-')}"
        d.mkdir(parents=True)
        (d / "bg.log").write_text("", encoding="utf-8")
        return p, d, SimpleNamespace(caller="claude", to="codex", tier="T1", cwd=str(self.work), label="")

    def test_a_crash_is_named_and_passed_on(self):
        p, d, a = self.folder()
        with self.assertRaises(KeyError), delegation._background_ended(p, a, d.name):
            raise KeyError("rung")
        self.assertIn("KeyError: 'rung'", json.loads((d / "run.json").read_text(encoding="utf-8"))["error"])

    def test_a_run_with_its_record_is_left_alone(self):
        p, d, a = self.folder()
        with self.assertRaises(ValueError), delegation._background_ended(p, a, d.name):
            (d / "run.json").write_text("{}", encoding="utf-8")
            raise ValueError("later")
        self.assertEqual(os.listdir(d).count("run.json"), 1)
        self.assertEqual((d / "run.json").read_text(encoding="utf-8"), "{}")
