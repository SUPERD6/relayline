"""Issue #282: standalone pending lists and opt-in filters (no real agent CLIs)."""
import json
from pathlib import Path
from unittest import mock

from _own_sleep import own_sleep
from ccx import ledger, verdicts
from ccx.config import Paths
from ccx.verify_list import matches, pending
from test_ccx import Env


class TestVerifyList(Env):
    NOW = 2000000000

    def record(self, rid, *, age=1, cwd=None, status="done", **extra):
        p = Paths(self.hub)
        rec = {"run_id": rid, "ts": self.NOW - age * 86400, "state": "finished",
               "cwd": str(cwd or self.work), "label": "work", "attempts": [],
               "result": {"status": status, "summary": rid}, **extra}
        directory = p.runs / rid
        directory.mkdir(parents=True, exist_ok=True)
        ledger.write_record(directory, rec)
        ledger.append_event(p, {"run_id": rid, "ts": rec["ts"], "cwd": rec["cwd"],
                                "status": status, "label": rec["label"]})
        return rec

    def listing(self, *args):
        # Env.ccx starts a separate process outside the repository, with an isolated hub.
        result = self.ccx("verify", "--list", *args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)["pending"]

    def test_standalone_cli_lists_pending_without_writing(self):
        self.record("waiting")
        self.record("judged", verdict={"ok": True})
        self.record("soft", verdict={"ok": True, "soft": True})
        self.record("dismissed", dismissed={"note": "probe"})
        self.record("running", state="running")
        self.record("temporary", ephemeral=True)
        self.record("evaluation", label="eval-probe")
        self.record("internal", label="review:waiting")
        self.record("ledger-judged")
        ledger.append_event(Paths(self.hub), {"type": "verify", "run_id": "ledger-judged", "ok": False})
        p = Paths(self.hub)
        before = {str(f): f.read_bytes() for f in p.state.rglob("*") if f.is_file()}
        self.assertEqual([r["run_id"] for r in self.listing("--days", "0")], ["waiting"])
        after = {str(f): f.read_bytes() for f in p.state.rglob("*") if f.is_file()}
        self.assertEqual(before, after)
        self.assertEqual({r["run_id"] for r in self.listing("--days", "0", "--include-evals")},
                         {"waiting", "evaluation", "internal"})

    def test_empty_list_and_filters_through_cli(self):
        self.assertEqual(self.listing(), [])
        self.record("one", status="done")
        self.record("two", status="partial", cwd=self.work / "other")
        self.assertEqual([r["run_id"] for r in self.listing("--days", "0", "--project", "work",
                                                          "--state", "done")], ["one"])
        self.assertEqual([r["run_id"] for r in self.listing("--days", "0", "--project", str(self.work / "other"),
                                                          "--state", "partial")], ["two"])
        self.assertEqual(self.listing("--days", "0", "--state", "failed"), [])

    def test_default_list_finds_a_fake_cli_run(self):
        result = self.ccx("run", "--to", "codex", "--tier", "T1", "--mode", "read", "--review", "off", "look")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        rid = json.loads(result.stdout)["run_id"]
        self.assertEqual([r["run_id"] for r in self.listing()], [rid])

    def test_days_default_extended_and_all(self):
        self.record("recent", age=2)
        self.record("older", age=8)
        self.record("ancient", age=40)
        p = Paths(self.hub)
        with mock.patch("ccx.verify_list.time.time", return_value=self.NOW):
            self.assertEqual([r["run_id"] for r in pending(p)], ["recent"])
            self.assertEqual([r["run_id"] for r in pending(p, days=30)], ["recent", "older"])
            self.assertEqual(len(pending(p, days=0)), 3)
        for invalid in ("-1", "nan", "inf"):
            result = self.ccx("verify", "--list", "--days", invalid)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("finite non-negative", result.stdout + result.stderr)

    def test_sample_filters_and_existing_json_shape(self):
        p = Paths(self.hub)
        for rid, age, cwd in (("old", 10, self.work), ("other", 1, self.work / "other")):
            rec = self.record(rid, age=age, cwd=cwd, verdict={"ok": True, "soft": True})
            ledger.append_event(p, {"type": "verify", "run_id": rid, "ts": rec["ts"], "soft": True, "ok": True})
        with mock.patch("ccx.verdicts.time.time", return_value=self.NOW):
            self.assertEqual([r["run_id"] for r in verdicts.sample_soft(p)], ["other"])
            self.assertEqual([r["run_id"] for r in verdicts.sample_soft(p, days=30, project="work", state="done")],
                             ["old"])
        result = self.ccx("verify", "--sample", "5", "--list", "--days", "0", "--project", "work", "--state", "done")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        output = json.loads(result.stdout)
        self.assertEqual([r["run_id"] for r in output["sample"]], ["old"])
        self.assertEqual(output["sample"][0]["probable"], "right")

    def test_list_rejects_verdict_arguments_without_changing_records(self):
        self.record("waiting")
        p = Paths(self.hub)
        before = {str(f): f.read_bytes() for f in p.state.rglob("*") if f.is_file()}
        for args in (("waiting",), ("--ok", "1"), ("--ok", "0"), ("--dismiss",),
                     ("waiting", "--ok", "1"), ("waiting", "--dismiss"),
                     ("--sample", "5", "waiting", "--ok", "0")):
            result = self.ccx("verify", "--list", *args)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("--list cannot be combined", result.stdout + result.stderr)
        after = {str(f): f.read_bytes() for f in p.state.rglob("*") if f.is_file()}
        self.assertEqual(before, after)

    def test_project_folds_saved_worktrees_back_to_repository(self):
        repo = self.work / "app"
        repo.mkdir()
        (repo / ".git").mkdir()
        sibling = self.work / ".ccx-worktrees" / "app" / "piece-1" / "src"
        inside = repo / ".ccx" / "worktrees" / "piece-2" / "src"
        self.record("sibling", cwd=sibling)
        self.record("inside", cwd=inside)
        for selector in ("app", str(repo)):
            self.assertEqual({r["run_id"] for r in self.listing("--days", "0", "--project", selector)},
                             {"sibling", "inside"})

    def test_project_missing_cwd_and_invalid_paths_do_not_match(self):
        for cwd in (None, ""):
            self.assertFalse(matches({"cwd": cwd}, ".", None))
        with mock.patch("ccx.verify_list.Path.resolve", side_effect=ValueError("bad path")):
            self.assertFalse(matches({"cwd": str(self.work)}, "work", None))
        for error in (OSError("bad path"), RuntimeError("symlink loop")):
            with mock.patch("ccx.runroot.project_root", side_effect=error):
                self.assertFalse(matches({"cwd": str(self.work)}, "work", None))
        self.record("good")
        self.record("bad", cwd="invalid\x00path")
        self.assertEqual([r["run_id"] for r in self.listing("--days", "0", "--project", "work")], ["good"])

    def test_project_same_name_groups_and_path_disambiguates(self):
        first, second = self.work / "one" / "app", self.work / "two" / "app"
        self.record("first", cwd=first)
        self.record("second", cwd=second)
        self.assertEqual({r["run_id"] for r in self.listing("--days", "0", "--project", "app")},
                         {"first", "second"})
        self.assertEqual([r["run_id"] for r in self.listing("--days", "0", "--project", str(first))], ["first"])

    def test_windows_project_name_and_path_are_case_insensitive(self):
        rec = {"cwd": str(self.work / "MyApp")}
        with mock.patch("ccx.verify_list._WINDOWS", True):
            self.assertTrue(matches(rec, "myapp", None))
            self.assertTrue(matches(rec, str(self.work / "MyApp").upper(), None))
        with mock.patch("ccx.verify_list._WINDOWS", False):
            self.assertFalse(matches(rec, "myapp", None))

    def test_unreadable_record_count_is_visible_in_cli(self):
        self.record("good")
        self.record("broken")
        (Paths(self.hub).runs / "broken" / "run.json").write_text("{", encoding="utf-8")
        result = self.ccx("verify", "--list", "--days", "0")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        output = json.loads(result.stdout)
        self.assertEqual([r["run_id"] for r in output["pending"]], ["good"])
        self.assertEqual(output["unreadable"], 1)
        self.assertIn("could not read 1", output["note"])

    def test_record_reader_retries_and_counts_permanent_failure(self):
        self.record("waiting")
        p = Paths(self.hub)
        real_read = Path.read_text
        failures = [True]

        def transient_read(path, *args, **kwargs):
            if path.name == "run.json" and failures:
                failures.pop()
                raise PermissionError("replacing run.json")
            return real_read(path, *args, **kwargs)

        counts = {}
        with mock.patch.object(Path, "read_text", transient_read), mock.patch("ccx.ledger.time.sleep", own_sleep(sleep := mock.Mock())):
            self.assertEqual([r["run_id"] for r in pending(p, days=0, counts=counts)], ["waiting"])
            self.assertEqual(counts["unreadable"], 0)
            sleep.assert_called_once_with(0.05)
        with mock.patch("ccx.ledger.read_record", side_effect=PermissionError("locked")):
            self.assertEqual(pending(p, days=0, counts=counts), [])
            self.assertEqual(counts["unreadable"], 1)


class TestOlderCount(TestVerifyList):
    """Issue #840: the age window stays, but the output says how many matching runs it hid."""

    def record_now(self, rid, age, **extra):
        # the CLI runs in another process on the real clock, so ages are counted back from now, not from NOW
        import time
        rec = self.record(rid, **extra)
        rec["ts"] = time.time() - age * 86400
        ledger.write_record(Paths(self.hub).runs / rid, rec)

    def cli(self, *args):
        result = self.ccx("verify", "--list", *args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout, json.loads(result.stdout)

    def test_older_count_and_note_when_the_window_hides_runs(self):
        self.record_now("recent", 2)
        self.record_now("older", 10)
        self.record_now("ancient", 40)
        _, out = self.cli()
        self.assertEqual([r["run_id"] for r in out["pending"]], ["recent"])
        self.assertEqual((out["older"], out["unreadable"]), (2, 0))
        import time
        self.assertEqual(out["oldest"], time.strftime("%Y-%m-%d", time.localtime(time.time() - 40 * 86400)))
        self.assertIn("2 older unjudged run(s) are not shown", out["note"])
        self.assertIn("--days 0", out["note"])
        _, out30 = self.cli("--days", "30")
        self.assertEqual(out30["older"], 1)

    def test_nothing_hidden_keeps_the_output_exactly_as_before(self):
        self.record_now("recent", 2)
        self.record_now("ancient", 40)
        text, out = self.cli("--days", "0")                     # all history: no window, so nothing hidden
        self.assertEqual(set(out), {"pending", "unreadable"})
        self.assertEqual(text, json.dumps({"pending": out["pending"], "unreadable": 0}, ensure_ascii=False, indent=2) + chr(10))
        self.record_now("judged", 40, verdict={"ok": True})
        (Paths(self.hub).runs / "ancient" / "run.json").unlink()
        (Paths(self.hub).runs / "ancient").rmdir()
        text, out = self.cli()                                  # only a judged run is old
        self.assertEqual(set(out), {"pending", "unreadable"})
        self.assertNotIn("note", out)

    def test_only_runs_that_would_be_listed_are_counted(self):
        self.record_now("old-done", 20)
        self.record_now("old-blocked", 20, status="blocked")
        self.record_now("old-judged", 20, verdict={"ok": False})
        self.record_now("old-dismissed", 20, dismissed=True)
        self.record_now("old-running", 20, state="running")
        self.record_now("old-eval", 20, label="review: x")
        _, out = self.cli()
        self.assertEqual(out["older"], 2)
        _, out = self.cli("--state", "blocked")
        self.assertEqual(out["older"], 1)
        _, out = self.cli("--project", str(self.work / "elsewhere"))
        self.assertNotIn("older", out)

    def test_older_note_and_unreadable_note_both_show(self):
        self.record_now("old", 20)
        self.record_now("broken", 1)
        (Paths(self.hub).runs / "broken" / "run.json").write_text("{", encoding="utf-8")
        _, out = self.cli()
        self.assertIn("1 older unjudged run(s)", out["note"])
        self.assertIn("could not read 1", out["note"])

    def test_pending_returns_the_same_list_and_fills_counts(self):
        self.record("recent", age=2)
        self.record("older", age=8)
        counts = {}
        with mock.patch("ccx.verify_list.time.time", return_value=self.NOW):
            self.assertEqual([r["run_id"] for r in pending(Paths(self.hub), counts=counts)], ["recent"])
        self.assertEqual(counts["older"], 1)

    def test_records_without_a_timestamp_count_but_give_no_oldest_date(self):
        self.record_now("recent", 1)
        self.record_now("no-ts", 1)
        rec = json.loads((Paths(self.hub).runs / "no-ts" / "run.json").read_text(encoding="utf-8"))
        rec["ts"] = 0
        ledger.write_record(Paths(self.hub).runs / "no-ts", rec)
        _, out = self.cli()
        self.assertEqual(out["older"], 1)
        self.assertNotIn("oldest", out)
        self.assertIn("1 older unjudged run(s) are not shown;", out["note"])
        self.assertNotIn("oldest is", out["note"])
        self.record_now("dated", 30)
        _, out = self.cli()
        self.assertEqual(out["older"], 2)
        self.assertRegex(out["oldest"], r"^20\d\d-\d\d-\d\d$")

    def test_project_match_is_cached_per_folder_without_changing_the_result(self):
        other = self.work / "other"
        other.mkdir()
        gone = self.work / "gone"                                   # never created: no project matches it
        for rid, cwd, age in (("a1", self.work, 1), ("a2", self.work, 20), ("a3", self.work, 30),
                              ("b1", other, 1), ("b2", other, 20), ("g1", gone, 1), ("g2", gone, 20)):
            self.record(rid, age=age, cwd=cwd)
        p = Paths(self.hub)
        calls = []
        real = matches

        def counting(rec, project, state):
            if project:
                calls.append(rec.get("cwd"))
            return real(rec, project, state)
        for project in (str(self.work), str(other), str(gone), "nothing"):
            calls.clear()
            with mock.patch("ccx.verify_list.time.time", return_value=self.NOW),                     mock.patch("ccx.verify_list.matches", counting):
                counts = {}
                got = [r["run_id"] for r in pending(p, project=project, counts=counts)]
            with mock.patch("ccx.verify_list.time.time", return_value=self.NOW):
                want_all = [r["run_id"] for r in pending(p, days=0) if real({"cwd": next(
                    r2 for r2 in [self.read_cwd(r["run_id"])])}, project, None)]
            self.assertEqual(len(calls), len(set(calls)), "each folder is resolved once")
            self.assertEqual(got + [None] * counts.get("older", 0), [x for x in want_all if x in got] +
                             [None] * counts.get("older", 0))
            self.assertEqual(len(got) + counts.get("older", 0), len(want_all))
            if project == str(self.work):
                self.assertEqual((got, counts["older"]), (["a1"], 2))
            if project == str(other):
                self.assertEqual((got, counts["older"]), (["b1"], 1))
            if project == str(gone):                                # a folder that no longer exists still matches itself
                self.assertEqual((got, counts["older"]), (["g1"], 1))
            if project == "nothing":
                self.assertEqual((got, counts.get("older", 0)), ([], 0))

    def read_cwd(self, rid):
        return json.loads((Paths(self.hub).runs / rid / "run.json").read_text(encoding="utf-8"))["cwd"]
