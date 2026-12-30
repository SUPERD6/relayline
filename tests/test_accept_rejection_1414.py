"""An ordinary q accept must respect a later no, including while Git or a check runs (#1414)."""
import json
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from ccx import accept, cli, ledger, queue as wq, verdicts, workspace
from ccx.config import Paths, load_config
from test_queue_accept import git
from test_queue_rejected_1224 import RejectEnv


class TestConcurrentDecision(RejectEnv):
    def setUp(self):
        super().setUp()
        self.repo()
        self.p = Paths(self.hub)

    def item(self, i):
        return wq.load(self.work)["items"][i]

    def ccx(self, *args, env=None, stdin=None):
        # A competing process must finish even if a lock regression makes it wait forever.
        return subprocess.run([sys.executable, str(self.ccx_entrypoint), *args], cwd=self.work,
                              env={**self.env, **(env or {})}, input=stdin, capture_output=True,
                              encoding="utf-8", timeout=30)

    def reject(self, i, *, queue=False, run=None):
        args = ("q", "done", i) if queue else ("verify", run or self.item(i)["run"])
        r = self.ccx(*args, "--ok", "0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def still_rejected(self, i):
        it = self.item(i)
        self.assertIs(ledger.load_run(self.p, it["run"])["verdict"]["ok"], False)
        self.assertIsNot(it.get("verdict"), True)
        self.assertFalse(it.get("merged"))

    def during(self, ids, turn, act, *, expected=2):
        calls = []

        def check(*args, **kw):
            calls.append(git(self.work, "rev-parse", "HEAD"))
            if len(calls) == turn:
                act()
            return {"cmd": "joint", "passed": True, "exit": 0, "seconds": 0.1, "tail": ""}

        with mock.patch.object(accept, "run_check", check):
            out, code = accept.accept(self.p, load_config(self.p), self.work, ids, check="joint")
        self.assertGreaterEqual(len(calls), turn)
        self.assertEqual(code, expected, out)
        return out, calls

    def test_a_review_that_ends_meanwhile_with_issues_takes_the_piece_out_again(self):
        i = self.piece("first", {"a": "a"})
        f = self.p.runs / self.item(i)["run"] / "run.json"

        def reviewed():
            f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "fix_round_not_started": "x", "review": {
                "verdict": "issues", "late": True, "issues": ["wrong"], "at": time.time()}}), encoding="utf-8")
        out, _ = self.during([i], 1, reviewed)
        self.assertIn("ended during acceptance found issues", json.dumps(out))
        self.assertFalse((self.work / "a").exists() or self.item(i).get("merged"))
        self.assertNotIn("verdict", self.rec(self.item(i)["run"]))

    def test_a_later_run_of_it_put_aside_meanwhile_stops_it_too(self):
        i = self.piece("first", {"a": "a"})
        first = self.rec(self.item(i)["run"])
        d = self.p.runs / (first["run_id"] + "-again")
        d.mkdir()
        (d / "run.json").write_text(json.dumps({**first, "run_id": d.name, "resumed_from": first["run_id"], "resume_chain": 1, "ts": 5.0}), encoding="utf-8")
        out, _ = self.during([i], 1, lambda: self.assertEqual(self.ccx("verify", d.name, "--dismiss").returncode, 0))
        self.assertIn(f"you put run {d.name} aside during acceptance", json.dumps(out))
        self.assertFalse((self.work / "a").exists() or self.item(i).get("merged"))

    def test_so_does_one_that_ends_after_the_yes(self):
        i = self.piece("first", {"a": "a"})
        f = self.p.runs / self.item(i)["run"] / "run.json"
        said = {"ok": True, "note": "looked", "ts": time.time() - 60}

        def write(**more):
            f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "verdict": said, **more}), encoding="utf-8")
        write()
        out, _ = self.during([i], 1, lambda: write(fix_round_not_started="x", review={
            "verdict": "issues", "late": True, "issues": ["wrong"], "at": time.time()}))
        self.assertIn("ended during acceptance found issues", json.dumps(out))
        self.assertFalse((self.work / "a").exists() or self.item(i).get("merged"))

    def test_work_put_aside_meanwhile_is_not_taken_in(self):
        for turn, name in ((1, "own"), (2, "next")):              # while it is checked, and before its turn
            with self.subTest(name):
                a, b = self.piece(f"{name} one", {f"{name}-a": "a"}), self.piece(f"{name} two", {f"{name}-b": "b"})
                gone = [a, b][turn - 1]
                run = self.item(gone)["run"]
                out, _ = self.during([a, b], 1, lambda: self.assertEqual(self.ccx("verify", run, "--dismiss").returncode, 0))
                self.assertIn(f"you put run {run} aside during acceptance", json.dumps(out))
                self.assertFalse((self.work / f"{name}-{'a' if gone == a else 'b'}").exists() or self.item(gone).get("merged"))
                self.assertTrue(self.rec(run)["dismissed"])
                # said before the accept, the person's accept goes over it
                out, code = accept.accept(self.p, load_config(self.p), self.work, [gone])
                self.assertEqual((code, [x["id"] for x in out["accepted"]]), (0, [gone]), out)

    def test_a_later_rejection_skips_the_piece_but_not_unrelated_work(self):
        a = self.piece("first", {"a": "a"})
        b = self.piece("second", {"b": "b"})
        c = self.piece("third", {"c": "c"})
        out, calls = self.during([a, b, c], 1, lambda: self.reject(b))
        self.assertEqual([row["id"] for row in out["accepted"]], [a, c])
        self.assertEqual([row["id"] for row in out["refused"]], [b])
        self.assertEqual(len(calls), 2)
        self.assertFalse((self.work / "b").exists())
        self.still_rejected(b)

    def test_queue_rejection_during_own_check_takes_back_just_this_merge(self):
        a = self.piece("first", {"a": "a"})
        b = self.piece("second", {"b": "b"})
        out, calls = self.during([a, b], 2, lambda: self.reject(b, queue=True))
        self.assertEqual([row["id"] for row in out["rolled_back"]], [b])
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), calls[0])
        self.assertEqual(self.item(b)["status"], "failed")
        self.still_rejected(b)

    def test_same_delivery_approved_during_check_keeps_the_manual_verdict(self):
        self.confirm_during_check("done")

    def test_same_unverified_delivery_approved_during_check_keeps_its_merge(self):
        self.confirm_during_check("unverified")

    def confirm_during_check(self, status):
        i = self.piece("one", {"a": "a"}, status=status)
        rid = self.item(i)["run"]
        approved = []

        def confirm():
            self.q("done", i, "--ok", "1", "--note", "checked by hand")
            approved.append(self.rec(rid)["verdict"])

        out, heads = self.during([i], 1, confirm, expected=0)
        self.assertEqual([r["id"] for r in out["accepted"]], [i])
        self.assertEqual(self.item(i)["merged"], heads[0])
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), heads[0])
        self.assertEqual(self.rec(rid)["verdict"], approved[0])
        self.assertEqual(len(self.ledger_rows("verify")), 1)

    def test_approval_of_the_next_piece_keeps_the_manual_verdict(self):
        self.approve_next("done")

    def test_approval_of_the_next_unverified_piece_keeps_the_manual_verdict(self):
        self.approve_next("unverified")

    def approve_next(self, status):
        first = self.piece("first", {"a": "a"})
        second = self.piece("second", {"b": "b"}, status=status)
        rid = self.item(second)["run"]
        approved = []

        def confirm():
            self.q("done", second, "--ok", "1", "--note", "reviewed while first was checked")
            approved.append(self.rec(rid)["verdict"])

        out, heads = self.during([first, second], 1, confirm, expected=0)
        self.assertEqual([r["id"] for r in out["accepted"]], [first, second])
        self.assertEqual([self.item(i)["merged"] for i in (first, second)], heads)
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), heads[1])
        self.assertEqual(self.rec(rid)["verdict"], approved[0])
        self.assertEqual(len(self.ledger_rows("verify")), 2)

    def test_approval_of_the_next_piece_does_not_excuse_a_changed_brief(self):
        first = self.piece("first", {"a": "a"})
        second = self.piece("second", {"b": "b"})

        def change():
            self.q("done", second, "--ok", "1")
            wq.update(self.work, second, brief="new work")

        out, heads = self.during([first, second], 1, change)
        self.assertEqual([r["id"] for r in out["refused"]], [second])
        self.assertEqual(heads, [self.item(first)["merged"]])
        self.assertFalse((self.work / "b").exists())

    def test_approval_of_the_next_piece_does_not_hide_a_later_rejection(self):
        first = self.piece("first", {"a": "a"})
        second = self.piece("second", {"b": "b"})

        def reverse():
            self.q("done", second, "--ok", "1")
            self.reject(second)

        out, heads = self.during([first, second], 1, reverse)
        self.assertEqual([r["id"] for r in out["refused"]], [second])
        self.assertEqual(heads, [self.item(first)["merged"]])
        self.assertFalse((self.work / "b").exists())
        item = wq.judged(self.p, wq.load(self.work))["items"][second]
        self.assertIs(self.rec(item["run"])["verdict"]["ok"], False)
        self.assertTrue(item.get("rejected"))
        self.assertFalse(item.get("merged"))

    def test_concurrent_yes_does_not_excuse_a_changed_piece(self):
        i = self.piece("one", {"a": "a"})

        def change():
            self.q("done", i, "--ok", "1")
            wq.update(self.work, i, brief="different instructions")

        out, _ = self.during([i], 1, change)
        self.assertEqual([r["id"] for r in out["rolled_back"]], [i])
        self.assertFalse(self.item(i).get("merged"))

    def test_concurrent_yes_does_not_hide_a_later_no(self):
        i = self.piece("one", {"a": "a"})

        def reverse():
            self.q("done", i, "--ok", "1")
            self.reject(i)

        out, _ = self.during([i], 1, reverse)
        self.assertEqual([r["id"] for r in out["rolled_back"]], [i])
        self.assertIs(self.rec(self.item(i)["run"])["verdict"]["ok"], False)
        self.assertFalse(self.item(i).get("merged"))

    def test_same_delivery_yes_still_requires_accepted_dependencies(self):
        a = self.piece("base", {"a": "a"})
        b = self.piece("dependent", {"b": "b"}, deps=[a])

        def reverse_dependency():
            self.q("done", b, "--ok", "1")
            self.reject(a)

        out, heads = self.during([a, b], 2, reverse_dependency)
        self.assertEqual([r["id"] for r in out["rolled_back"]], [b])
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), heads[0])
        self.assertIs(self.rec(self.item(a)["run"])["verdict"]["ok"], False)

    def test_project_folder_accept_keeps_a_concurrent_no(self):
        i = self.piece("local", {}, status="unverified")
        wq.update(self.work, i, worktree=None, branch=None)
        out, _ = self.during([i], 1, lambda: self.reject(i))
        self.assertEqual([row["id"] for row in out["refused"]], [i])
        self.still_rejected(i)

    def test_unverified_redo_rejected_during_its_check_rolls_back_only_this_piece(self):
        i = self.piece("pending", {"a": "a"}, status="unverified", check=None)
        other = self.piece("independent", {"b": "b"})
        first = self.item(i)["run"]
        redo = self.redo(first, "20990101-000000-redo")
        ledger.append(self.p, self.rec(redo))
        out, _ = self.during([i, other], 1, lambda: self.reject(i, run=redo))
        self.assertEqual([r["id"] for r in out["rolled_back"]], [i])
        self.assertEqual([r["id"] for r in out["accepted"]], [other])
        self.assertFalse((self.work / "a").exists())
        self.assertTrue((self.work / "b").exists())
        self.assertEqual(self.item(i)["status"], "unverified")
        self.assertNotIn("verdict", self.rec(first))
        self.assertIs(self.rec(redo)["verdict"]["ok"], False)

    def test_named_project_piece_uses_the_repair_but_not_a_different_task_in_its_session(self):
        i = self.piece("pending", {}, status="unverified", check=None)
        wq.update(self.work, i, worktree=None, branch=None)
        first = self.item(i)["run"]
        rejected = self.redo(first, "20990101-000000-redo")
        self.reject(i, run=rejected)
        self.assertIn(rejected, self.accept(i, "--dry-run", code=2)["refused"][0]["why"])
        fixed = self.redo(rejected, "20990101-000001-fixed")
        lane = self.redo(fixed, "20990101-000002-lane", continued=True, label="q:q9")
        self.reject(i, run=lane)
        with ledger.verdict_lock(self.p, lane):
            self.assertEqual([r["id"] for r in self.accept(i)["accepted"]], [i])
        self.assertNotIn("verdict", self.rec(first))
        self.assertIs(self.rec(rejected)["verdict"]["ok"], False)
        self.assertIs(self.rec(fixed)["verdict"]["ok"], True)
        self.assertIs(self.rec(lane)["verdict"]["ok"], False)

    def test_dependency_rejected_after_landing_holds_the_next_piece(self):
        a = self.piece("first", {"a": "a"})
        b = self.piece("second", {"b": "b"})
        c = self.piece("third", {"c": "c"}, deps=[a])
        out, calls = self.during([a, b, c], 2, lambda: self.reject(a, queue=True))
        self.assertEqual([row["id"] for row in out["skipped"]], [c])
        self.assertEqual(len(calls), 2)
        self.assertTrue((self.work / "a").exists())
        self.assertFalse((self.work / "c").exists())
        self.assertIs(self.item(a)["verdict"], False)
        self.assertIs(ledger.load_run(self.p, self.item(a)["run"])["verdict"]["ok"], False)

    def test_rejected_dependency_during_check_is_not_silently_accepted(self):
        a = self.piece("first", {"a": "a"})
        b = self.piece("second", {"b": "b"}, deps=[a])
        out, calls = self.during([a, b], 2, lambda: self.reject(a))
        self.assertEqual([row["id"] for row in out["rolled_back"]], [b])
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), calls[0])
        self.assertIs(ledger.load_run(self.p, self.item(a)["run"])["verdict"]["ok"], False)
        self.assertFalse(self.item(b).get("merged"))

    def test_dependency_redo_rejection_survives_a_failed_ledger_append(self):
        a = self.piece("base", {"a": "a"})
        b = self.piece("dependent", {"b": "b"}, deps=[a])
        first = self.item(a)["run"]
        redo = self.redo(first, "20990101-000000-redo")
        ledger.append(self.p, self.rec(redo))

        def reject_redo():
            # verify saves the run record before appending the verdict to the ledger.
            with mock.patch.object(ledger, "append_event", side_effect=OSError("ledger full")):
                with self.assertRaisesRegex(OSError, "ledger full"):
                    verdicts.verify(self.p, redo, False)

        out, calls = self.during([a, b], 2, reject_redo)
        self.assertEqual([r["id"] for r in out["rolled_back"]], [b])
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), calls[0])
        self.assertIs(self.rec(first)["verdict"]["ok"], True)
        self.assertIs(self.rec(redo)["verdict"]["ok"], False)
        self.assertIsNone(self.item(b)["verdict"])

    def unreadable_dependency(self, *, resumed):
        a = self.piece("base", {"a": "a"})
        b = self.piece("dependent", {"b": "b"}, deps=[a])
        run = self.item(a)["run"]
        if resumed:
            run = self.redo(run, "20990101-000000-redo")
            ledger.append(self.p, self.rec(run))
        read = ledger.read_record
        denied = set()

        def read_record(path, *how):
            if path.parent.name in denied:
                raise PermissionError("cannot read the run")
            return read(path, *how)

        def reject_dependency():
            self.reject(a, run=run)
            denied.add(run)  # both discovery of the locks and the locked read would miss the no

        with mock.patch.object(ledger, "read_record", read_record):
            out, calls = self.during([a, b], 2, reject_dependency)
        self.assertEqual([r["id"] for r in out["rolled_back"]], [b])
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), calls[0])
        self.assertIs(self.rec(run)["verdict"]["ok"], False)
        self.assertNotIn("verdict", self.rec(self.item(b)["run"]))
        self.assertIsNone(self.item(b)["verdict"])

    def test_unreadable_dependency_redo_after_the_check_cannot_disappear(self):
        self.unreadable_dependency(resumed=True)

    def test_unreadable_dependency_run_after_the_check_cannot_disappear(self):
        self.unreadable_dependency(resumed=False)

    def test_missing_redo_before_its_turn_blocks_only_its_piece(self):
        a = self.piece("first", {"a": "a"})
        b = self.piece("second", {"b": "b"})
        c = self.piece("independent", {"c": "c"})
        redo = self.redo(self.item(b)["run"], "20990101-000000-redo")
        # A different task in c's session and an unrelated old row with the same label as c.
        lane = self.redo(self.item(c)["run"], "20990101-000001-lane", continued=True)
        wt = Path(self.item(c)["worktree"])
        workspace.keep_start(self.p.runs / lane, workspace.undo_snapshot(wt), wt)              # as every write run does
        ledger.append(self.p, {"run_id": "20990101-000002-other", "label": f"q:{c}"})

        def lose_records():
            self.reject(b, run=redo)
            for run in (redo, lane):
                path = self.p.runs / run / "run.json"
                path.rename(path.with_name("unavailable.json"))

        out, calls = self.during([a, b, c], 1, lose_records)
        self.assertEqual([r["id"] for r in out["accepted"]], [a, c])
        self.assertEqual([r["id"] for r in out["refused"]], [b])
        self.assertEqual(len(calls), 2)
        self.assertFalse((self.work / "b").exists())
        self.assertNotIn("verdict", self.rec(self.item(b)["run"]))

    def repaired_after_unlogged_rejection(self):
        i = self.piece("fixed", {"a": "a"})
        first = self.item(i)["run"]
        rejected = self.redo(first, "20990101-000000-redo")
        ledger.append(self.p, self.rec(rejected))
        with mock.patch.object(ledger, "append_event", side_effect=OSError("ledger full")):
            with self.assertRaisesRegex(OSError, "ledger full"):
                verdicts.verify(self.p, rejected, False)
        fixed = self.redo(rejected, "20990101-000001-fixed")
        ledger.append(self.p, self.rec(fixed))
        return i, first, rejected, fixed

    def test_manual_no_before_queue_update_blocks_a_repaired_merge(self):
        from ccx.commands import workqueue

        i, first, rejected, fixed = self.repaired_after_unlogged_rejection()
        prior = self.item(i)

        def manual_no():
            # Stop q done between the real verdict write and its queue append.
            args = mock.Mock(q_cmd="done", id=[i], ok=0, grant=None, note=[])
            with (mock.patch.object(workqueue, "root_of", return_value=self.work),
                  mock.patch.object(workqueue, "paths", return_value=self.p),
                  mock.patch.object(wq, "_append_many", side_effect=RuntimeError("queue append paused"))):
                with self.assertRaisesRegex(RuntimeError, "queue append paused"):
                    workqueue.cmd_q(args)
            self.assertEqual(self.item(i), prior)

        out, _ = self.during([i], 1, manual_no)
        self.assertEqual([r["id"] for r in out["rolled_back"]], [i])
        self.assertFalse((self.work / "a").exists())
        self.assertNotIn("verdict", self.rec(first))
        self.assertIs(self.rec(rejected)["verdict"]["ok"], False)
        self.assertIs(self.rec(fixed)["verdict"]["ok"], False)
        self.assertFalse(self.item(i).get("merged"))

    def test_a_manual_decision_and_its_preview_select_the_same_repair(self):
        from ccx import grant_actions

        i, first, rejected, fixed = self.repaired_after_unlogged_rejection()
        _, selected = grant_actions._items(self.p, self.work, [i], merge=False)
        self.assertEqual(selected[i].get("latest_run"), fixed)
        self.reject(i, queue=True)
        self.assertNotIn("verdict", self.rec(first))
        self.assertIs(self.rec(rejected)["verdict"]["ok"], False)
        self.assertIs(self.rec(fixed)["verdict"]["ok"], False)

    def test_same_delivery_yes_for_repair_keeps_earlier_no(self):
        i, first, rejected, fixed = self.repaired_after_unlogged_rejection()
        no = self.rec(rejected)
        out, _ = self.during([i], 1, lambda: self.q("done", i, "--ok", "1", "--note", "repair only"), expected=0)
        self.assertEqual([r["id"] for r in out["accepted"]], [i])
        self.assertEqual(self.item(i)["verdict_run"], fixed)
        self.assertEqual(self.rec(fixed)["verdict"]["note"], "repair only")
        self.assertEqual(self.rec(rejected), no)
        self.assertNotIn("verdict", self.rec(first))

    def done(self, i, ok):
        return cli.main(["q", "done", i, "--ok", str(ok), "--cwd", str(self.work)])

    def preview_unbooked_repair(self, *, legacy_row=False):
        from ccx import grant_actions

        i = self.piece("base", {"a": "a"})
        first = self.item(i)["run"]
        rejected = self.redo(first, "20990101-000000-redo")
        ledger.append(self.p, self.rec(rejected))
        verdicts.verify(self.p, rejected, False)
        fixed = self.redo(rejected, "20990101-000001-fixed")
        if legacy_row:
            # This row can find the readable repair, but cannot place it once run.json is gone.
            ledger.append_event(self.p, {"run_id": fixed, "label": f"q:{i}"})
            before = set(self.p.runs.rglob("*"))
            self.assertEqual([r["id"] for r in self.accept(i, "--dry-run")["plan"]], [i])
            self.assertEqual(set(self.p.runs.rglob("*")), before)
        _, preview = grant_actions._items(self.p, self.work, [i], merge=False)
        self.assertEqual(preview[i]["latest_run"], fixed)
        return i, rejected, fixed

    def test_accept_dry_run_leaves_legacy_run_folders_alone(self):
        i = self.piece("base", {"a": "a"})
        first = self.item(i)["run"]
        self.reject(i)
        self.redo(first, "20990101-000000-redo")
        before = set(self.p.runs.rglob("*"))
        self.assertEqual([r["id"] for r in self.accept(i, "--dry-run")["plan"]], [i])
        self.assertEqual(set(self.p.runs.rglob("*")), before)

    def test_done_keeps_the_no_when_an_unbooked_repair_stays_unreadable(self):
        i, rejected, fixed = self.preview_unbooked_repair()
        before, no = self.item(i), self.rec(rejected)
        read = ledger.read_record

        def deny(path, *how):
            if path.parent.name == fixed:
                raise PermissionError("repair busy")
            return read(path, *how)

        with mock.patch.object(ledger, "read_record", deny):
            code = self.done(i, 1)
        self.assertEqual(self.rec(rejected), no)
        self.assertEqual(self.item(i), before)
        self.assertNotEqual(code, 0)
        self.assertNotIn("verdict", self.rec(fixed))
        self.assertEqual(self.done(i, 1), 0)
        self.assertIs(self.rec(fixed)["verdict"]["ok"], True)
        self.assertEqual(self.rec(rejected), no)

    def test_new_process_remembers_an_unbooked_repair_only_for_its_piece(self):
        self.missing_previewed_repair(legacy_row=False)

    def test_new_process_remembers_a_repair_with_no_ledger_cwd(self):
        self.missing_previewed_repair(legacy_row=True)

    def missing_previewed_repair(self, *, legacy_row):
        i, rejected, fixed = self.preview_unbooked_repair(legacy_row=legacy_row)
        other = self.piece("independent", {"b": "b"})
        self.reject(other)
        before, no = self.item(i), self.rec(rejected)
        path = self.p.runs / fixed / "run.json"
        hidden = path.rename(path.with_name("unavailable.json"))
        self.q("done", other, "--ok", "1")
        result = self.ccx("q", "done", i, "--ok", "1")
        self.assertEqual(self.rec(rejected), no)
        self.assertEqual(self.item(i), before)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(fixed, result.stdout + result.stderr)
        hidden.rename(path)
        self.q("done", i, "--ok", "1")
        self.assertIs(self.rec(fixed)["verdict"]["ok"], True)
        self.assertEqual(self.rec(rejected), no)

    def test_unbooked_repair_is_protected_even_before_a_preview(self):
        i, _, first = self.first_done_second_waiting("--mode", "read")
        self.reject(i)
        no = self.rec(first)
        # Run the normal resume path with the fake CLI, stopping short of its ledger row.
        with mock.patch.dict("os.environ", self.env), mock.patch.object(ledger, "append") as append:
            self.assertEqual(cli.main(["resume", first, "repair", "--review", "off"]), 0)
        fixed = append.call_args.args[1]["run_id"]
        self.assertEqual(self.rec(fixed)["resumed_from"], first)
        path = self.p.runs / fixed / "run.json"
        hidden = path.rename(path.with_name("unavailable.json"))
        result = self.ccx("q", "done", i, "--ok", "1")
        self.assertEqual(self.rec(first), no)
        self.assertNotEqual(result.returncode, 0)
        hidden.rename(path)
        self.q("done", i, "--ok", "1")
        self.assertIs(self.rec(fixed)["verdict"]["ok"], True)
        self.assertEqual(self.rec(first), no)

    def test_done_cannot_fall_back_to_a_rejected_run_on_one_failed_read(self):
        from ccx import grant_actions

        i, first, rejected, fixed = self.repaired_after_unlogged_rejection()
        _, preview = grant_actions._items(self.p, self.work, [i], merge=False)
        self.assertEqual(preview[i]["latest_run"], fixed)
        before, no = self.item(i), self.rec(rejected)
        read, missed = ledger.read_record, []

        def once(path):
            if path.parent.name == fixed and not missed:
                missed.append(fixed)
                raise PermissionError("repair busy")
            return read(path)

        with mock.patch.object(ledger, "read_record", once), \
                mock.patch("ccx.nested.inside_job", return_value=None):       # it reads the records too, and before
            code = self.done(i, 1)
        self.assertEqual(missed, [fixed])
        self.assertEqual(self.rec(rejected), no)
        self.assertEqual(self.item(i), before)
        self.assertNotIn("verdict", self.rec(first))
        self.assertNotIn("verdict", self.rec(fixed))
        self.assertNotEqual(code, 0)
        self.assertEqual(self.done(i, 1), 0)
        self.assertIs(self.rec(fixed)["verdict"]["ok"], True)
        self.assertEqual(self.rec(rejected), no)

    def test_done_rechecks_its_target_after_taking_the_verdict_locks(self):
        i, _, rejected, fixed = self.repaired_after_unlogged_rejection()
        before, lock, later = self.item(i), ledger.verdict_lock, []

        @contextmanager
        def resume_while_waiting(p, run_id, **kw):
            with lock(p, run_id, **kw):
                if run_id == fixed and not later:
                    later.append(self.redo(fixed, "20990101-000002-later"))
                yield

        with mock.patch.object(ledger, "verdict_lock", resume_while_waiting):
            code = self.done(i, 0)
        self.assertNotIn("verdict", self.rec(fixed))
        self.assertNotIn("verdict", self.rec(later[0]))
        self.assertIs(self.rec(rejected)["verdict"]["ok"], False)
        self.assertEqual(self.item(i), before)
        self.assertNotEqual(code, 0)
        self.assertEqual(self.done(i, 0), 0)
        self.assertIs(self.rec(later[0])["verdict"]["ok"], False)

    def test_unreadable_rejected_resume_cannot_hide_a_repair_from_both_commands(self):
        from ccx import grant_actions

        i, first, rejected, fixed = self.repaired_after_unlogged_rejection()
        other = self.piece("independent", {"other": "ok"})
        read, before = ledger.read_record, self.item(i)

        def deny(path, *how):
            if path.parent.name == rejected:
                raise PermissionError("record busy")
            return read(path, *how)

        with mock.patch.object(ledger, "read_record", deny):
            out, code = accept.accept(self.p, load_config(self.p), self.work, [i, other])
            self.assertNotEqual(self.done(i, 1), 0)
            with self.assertRaises(ValueError):
                grant_actions._items(self.p, self.work, [i], merge=False)
        self.assertEqual(code, 2, out)
        self.assertEqual([r["id"] for r in out["accepted"]], [other])
        self.assertEqual(self.item(i), before)
        self.assertFalse((self.work / "a").exists())
        self.assertNotIn("verdict", self.rec(first))
        self.assertIs(self.rec(rejected)["verdict"]["ok"], False)
        self.assertNotIn("verdict", self.rec(fixed))
        self.assertEqual([r["id"] for r in self.accept(i)["accepted"]], [i])

    def test_an_unbooked_missing_link_cannot_redirect_a_verdict(self):
        i = self.piece("base", {"a": "a"})
        first = self.item(i)["run"]
        rejected = self.redo(first, "20990101-000000-redo")
        verdicts.verify(self.p, rejected, False)
        fixed = self.redo(rejected, "20990101-000001-fixed")
        # Neither resume has a run row. The repair still names its unreadable parent.
        path = self.p.runs / rejected / "run.json"
        hidden = path.rename(path.with_name("unavailable.json"))
        before = self.item(i)
        self.assertNotEqual(self.done(i, 1), 0)
        self.assertEqual(self.item(i), before)
        self.assertNotIn("verdict", self.rec(first))
        hidden.rename(path)
        self.assertEqual(self.done(i, 1), 0)
        self.assertIs(self.rec(rejected)["verdict"]["ok"], False)
        self.assertIs(self.rec(fixed)["verdict"]["ok"], True)

    def test_a_repair_cannot_borrow_the_original_check_on_a_failed_read(self):
        i = self.piece("base", {"a": "a"})
        first = self.item(i)["run"]
        rejected = self.redo(first, "20990101-000000-redo")
        verdicts.verify(self.p, rejected, False)
        fixed = self.redo(rejected, "20990101-000001-fixed", check=None)
        read, missed = accept._rec, []

        def once(p, run):
            if run == fixed and not missed:
                missed.append(run)
                return None
            return read(p, run)

        with mock.patch.object(accept, "_rec", once):
            out, code = accept.accept(self.p, load_config(self.p), self.work, [i])
        self.assertEqual(missed, [fixed])
        self.assertEqual(code, 2, out)
        self.assertFalse((self.work / "a").exists())
        self.assertNotIn("verdict", self.rec(fixed))
        self.assertIs(self.rec(rejected)["verdict"]["ok"], False)
        self.assertIn("not verified", self.accept(i, code=2)["refused"][0]["why"])

    def changed_nothing(self, run):
        """What a resume in a worktree writes down that left the files as it found them."""
        (self.p.runs / run / "undo.json").write_text(json.dumps({"began": "commit tree", "ended": "commit tree"}), encoding="utf-8")

    def test_manual_no_cannot_move_dependency_approval_to_a_passing_redo(self):
        a = self.piece("base", {"a": "a"})
        first = self.item(a)["run"]
        redo = self.redo(first, "20990101-000000-redo")
        self.changed_nothing(redo)
        ledger.append(self.p, self.rec(redo))
        self.accept(a)
        prior = self.item(a)
        self.assertIs(self.rec(first)["verdict"]["ok"], True)
        self.assertNotIn("verdict", self.rec(redo))
        b = self.piece("dependent", {"b": "b"}, deps=[a])
        c = self.piece("independent", {"c": "c"})

        def pause():
            # The run already says no. A crash here leaves the queue saying yes to the original run.
            with mock.patch.object(wq, "_append_many", side_effect=RuntimeError("queue append paused")):
                self.assertNotEqual(self.done(a, 0), 0)
            self.assertIs(self.rec(first)["verdict"]["ok"], False)
            self.assertEqual(self.item(a), prior)

        out, _ = self.during([b, c], 1, pause)
        self.assertEqual([r["id"] for r in out["rolled_back"]], [b])
        self.assertEqual([r["id"] for r in out["accepted"]], [c])
        self.assertFalse((self.work / "b").exists())
        self.assertTrue((self.work / "a").exists())
        self.assertNotIn("verdict", self.rec(self.item(b)["run"]))
        # Starting a fresh accept in the same window cannot borrow that approval either.
        self.assertEqual(self.accept(b, code=2)["accepted"], [])
        self.assertEqual(self.done(a, 1), 0)
        self.assertIs(self.rec(redo)["verdict"]["ok"], True)
        self.assertIs(self.rec(first)["verdict"]["ok"], False)
        self.assertEqual([r["id"] for r in self.accept(b)["accepted"]], [b])

    def test_fresh_accept_cannot_combine_queue_approval_with_an_old_yes_on_another_run(self):
        a = self.piece("base", {"a": "a"})
        first = self.item(a)["run"]
        redo = self.redo(first, "20990101-000000-redo")
        self.changed_nothing(redo)
        ledger.append(self.p, self.rec(redo))
        verdicts.verify(self.p, redo, True)
        earlier = self.rec(redo)
        self.accept(a)
        prior = self.item(a)
        self.assertIs(self.rec(first)["verdict"]["ok"], True)
        self.assertEqual(self.rec(redo), earlier)
        b = self.piece("dependent", {"b": "b"}, deps=[a])

        with mock.patch.object(wq, "_append_many", side_effect=RuntimeError("queue append paused")):
            self.assertNotEqual(self.done(a, 0), 0)
        self.assertEqual(self.item(a), prior)
        self.assertIs(self.rec(first)["verdict"]["ok"], False)
        self.assertEqual(self.accept(b, code=2)["accepted"], [])
        self.assertFalse((self.work / "b").exists())
        self.assertNotIn("verdict", self.rec(self.item(b)["run"]))
        self.q("done", a, "--ok", "1")
        self.assertIs(self.rec(first)["verdict"]["ok"], False)
        self.assertEqual([r["id"] for r in self.accept(b)["accepted"]], [b])

    def test_legacy_queue_yes_needs_confirmation_only_when_the_run_changes(self):
        a = self.piece("base", {})
        first = self.item(a)["run"]
        verdicts.verify(self.p, first, True)
        wq.update(self.work, a, status="done", worktree=None, branch=None, verdict=True)
        redo = self.redo(first, "20990101-000000-redo")
        verdicts.verify(self.p, redo, True)
        b = self.piece("dependent", {"b": "b"}, deps=[a])
        self.assertEqual([r["id"] for r in self.accept(b, "--dry-run")["plan"]], [b])
        self.reject(a)
        preview = self.accept(b, "--dry-run", code=2)
        self.assertEqual([r["id"] for r in preview["refused"]], [b])
        self.assertIn(redo, preview["refused"][0]["why"])
        self.q("done", a, "--ok", "1")
        self.assertEqual([r["id"] for r in self.accept(b)["accepted"]], [b])

    def test_reapproving_the_only_rejected_resume_keeps_it_as_the_target(self):
        i = self.piece("base", {"a": "a"})
        first = self.item(i)["run"]
        redo = self.redo(first, "20990101-000000-redo")
        verdicts.verify(self.p, redo, False)
        self.q("done", i, "--ok", "1")
        self.assertIs(self.rec(redo)["verdict"]["ok"], True)
        self.q("done", i, "--ok", "0")
        self.assertNotIn("verdict", self.rec(first))
        self.assertIs(self.rec(redo)["verdict"]["ok"], False)

    def test_fresh_attempt_does_not_inherit_the_verdict_on_a_repair(self):
        i, _, fixed = self.preview_unbooked_repair()
        self.reject(i, queue=True)
        retry = self.redo(fixed, "20990101-000002-retry", resumed_from=None)
        wq.update(self.work, i, run=retry, status="done", verdict=None, worktree=None, branch=None)
        self.q("done", i, "--ok", "1")
        self.assertIs(self.rec(retry)["verdict"]["ok"], True)
        self.assertIs(self.rec(fixed)["verdict"]["ok"], False)

    def test_verifying_the_original_again_does_not_replace_an_accepted_repair(self):
        a = self.piece("pending", {"a": "a"}, status="unverified")
        first = self.item(a)["run"]
        self.reject(a)
        self.assertEqual(self.item(a)["verified_run"], first)
        fixed = self.redo(first, "20990101-000000-fixed")
        self.accept(a)
        b = self.piece("dependent", {"b": "b"}, deps=[a])
        self.reject(a, run=first)
        self.assertIs(self.rec(fixed)["verdict"]["ok"], True)
        self.assertEqual([r["id"] for r in self.accept(b)["accepted"]], [b])

    def test_dependency_must_not_switch_runs_even_if_both_had_a_yes(self):
        a = self.piece("base", {"a": "a"})
        b = self.piece("dependent", {"b": "b"}, deps=[a])
        first = self.item(a)["run"]
        redo = self.redo(first, "20990101-000000-redo")
        verdicts.verify(self.p, redo, True)
        lock, checked = ledger.verdict_lock, []

        @contextmanager
        def reject_before_lock(p, run_id, **kw):
            if checked and run_id == first:
                self.reject(a)
            with lock(p, run_id, **kw):
                yield

        with mock.patch.object(ledger, "verdict_lock", reject_before_lock):
            out, calls = self.during([a, b], 2, lambda: checked.append(b))
        self.assertEqual([r["id"] for r in out["rolled_back"]], [b])
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), calls[0])
        self.assertIs(self.rec(first)["verdict"]["ok"], False)
        self.assertIs(self.rec(redo)["verdict"]["ok"], True)

    def test_dependency_already_accepted_on_a_repair_still_releases_work(self):
        a, first, rejected, fixed = self.repaired_after_unlogged_rejection()
        self.accept(a)
        b = self.piece("dependent", {"b": "b"}, deps=[a])
        self.assertEqual([r["id"] for r in self.accept(b)["accepted"]], [b])
        self.assertNotIn("verdict", self.rec(first))
        self.assertIs(self.rec(rejected)["verdict"]["ok"], False)
        self.assertIs(self.rec(fixed)["verdict"]["ok"], True)

    def test_repaired_redo_after_an_unlogged_rejection_is_accepted(self):
        i, first, rejected, fixed = self.repaired_after_unlogged_rejection()

        self.assertEqual([r["id"] for r in self.accept(i)["accepted"]], [i])
        self.assertNotIn("verdict", self.rec(first))
        self.assertIs(self.rec(rejected)["verdict"]["ok"], False)
        self.assertIs(self.rec(fixed)["verdict"]["ok"], True)
        self.assertIs(self.item(i)["verdict"], True)

    def test_a_verdict_while_finishing_the_worktree_stops_before_merge(self):
        i = self.piece("one", {"a": "a"})
        commit = accept.autonomy.commit_sha

        def finish(*args, **kwargs):
            sha, err = commit(*args, **kwargs)
            verdicts.verify(self.p, self.item(i)["run"], False)
            return sha, err

        with mock.patch.object(accept.autonomy, "commit_sha", finish), \
                mock.patch.object(accept.autonomy, "merge_branch") as merge:
            out, code = accept.accept(self.p, load_config(self.p), self.work, [i])
        merge.assert_not_called()
        self.assertEqual(code, 2, out)
        self.still_rejected(i)

    def at_commit(self, dependency):
        a = self.piece("first", {"a": "a"})
        b = self.piece("second", {"b": "b"}, deps=[a])
        c = self.piece("third", {"c": "c"}, deps=[b])
        rid, target = self.item(c)["run"], self.item(a if dependency else c)["run"]
        original, attempts = verdicts.verify_locked, []

        def pause(p, run_id, *args, **kwargs):
            if run_id == rid:
                # A separate process waits out the normal timeout while the writer holds its final locks.
                attempts.append(self.ccx("verify", target, "--ok", "0"))
            return original(p, run_id, *args, **kwargs)

        with mock.patch.object(verdicts, "verify_locked", pause):
            out, code = accept.accept(self.p, load_config(self.p), self.work, [a, b, c])
        self.assertEqual(code, 0, out)
        attempt, = attempts
        self.assertEqual(attempt.returncode, 3, attempt.stdout + attempt.stderr)
        self.assertIn("retry", attempt.stdout.lower())
        self.assertIs(ledger.load_run(self.p, target)["verdict"]["ok"], True)
        self.assertIs(self.item(c)["verdict"], True)
        # After the commit, a new decision can actually be saved.
        self.reject(a if dependency else c)
        self.assertIs(ledger.load_run(self.p, target)["verdict"]["ok"], False)

    def test_no_unlocked_rejection_during_final_write(self):
        self.at_commit(False)

    def test_final_write_also_locks_transitive_dependencies(self):
        self.at_commit(True)

    def test_dependency_redo_cannot_be_rejected_during_the_final_write(self):
        a = self.piece("base", {"a": "a"})
        b = self.piece("dependent", {"b": "b"}, deps=[a])
        redo = self.redo(self.item(a)["run"], "20990101-000000-redo")
        ledger.append(self.p, self.rec(redo))
        rid = self.item(b)["run"]
        original, attempts = verdicts.verify_locked, []

        def pause(p, run_id, *args, **kwargs):
            if run_id == rid:
                # Exercise the verdict writer alone. The CLI's subsequent queue update would wait on our queue lock.
                script = ("import sys; from ccx.config import paths; from ccx.verdicts import verify; "
                          "verify(paths(), sys.argv[1], False)")
                env = {**self.env, "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
                attempts.append(subprocess.run([sys.executable, "-c", script, redo], cwd=self.work, env=env,
                                               capture_output=True, encoding="utf-8", timeout=30))
            return original(p, run_id, *args, **kwargs)

        with mock.patch.object(verdicts, "verify_locked", pause):
            out, code = accept.accept(self.p, load_config(self.p), self.work, [a, b])
        self.assertEqual(code, 0, out)
        attempt, = attempts
        self.assertNotEqual(attempt.returncode, 0, self.rec(redo))
        self.assertIn("retry", attempt.stderr.lower())
        self.assertNotIn("verdict", self.rec(redo))
        self.assertIs(self.item(b)["verdict"], True)
        self.reject(a, run=redo)
        self.assertIs(self.rec(redo)["verdict"]["ok"], False)

    def test_new_dependency_resume_cannot_cross_the_final_write(self):
        a, _, first = self.first_done_second_waiting("--mode", "read")
        b = self.piece("dependent", {"b": "b"}, deps=[a])
        rid = self.item(b)["run"]
        verify, attempts, rejected = verdicts.verify_locked, [], []
        records = set(self.p.runs.glob("*/run.json"))
        before = len(self.calls())

        def pause(p, run_id, *args, **kwargs):
            if run_id == rid:
                # The locked recheck just passed. A new child would not be among the locked runs.
                attempt = self.ccx("resume", first, "repair", "--review", "off")
                attempts.append(attempt)
                if attempt.returncode == 0:
                    child = json.loads(attempt.stdout)["run_id"]
                    verdicts.verify(p, child, False)
                    self.assertIs(self.rec(child)["verdict"]["ok"], False)
                    rejected.append(child)
            return verify(p, run_id, *args, **kwargs)

        with mock.patch.object(verdicts, "verify_locked", pause):
            out, code = accept.accept(self.p, load_config(self.p), self.work, [b])
        self.assertFalse(rejected and self.item(b)["verdict"], (rejected, out))
        self.assertEqual(code, 0, out)
        attempt, = attempts
        self.assertEqual(attempt.returncode, 3, attempt.stdout + attempt.stderr)
        self.assertIn("retry", attempt.stdout.lower())
        self.assertEqual(set(self.p.runs.glob("*/run.json")), records)
        # Preparation can probe the fake CLI's version. No task may reach it.
        self.assertFalse(any(c.get("prompt") for c in self.calls()[before:]))
        self.assertIs(self.item(b)["verdict"], True)
        child = self.j("resume", first, "repair", "--review", "off")["run_id"]
        self.assertEqual(self.rec(child)["resumed_from"], first)

    def test_queue_resume_holds_parent_before_archive_but_not_during_execution(self):
        from ccx import archive, delegate, oslock

        _, _, first = self.first_done_second_waiting("--mode", "read")
        start, execute = archive.start_resumed, delegate.execute
        observed = []

        def parent_locked():
            try:
                lock = oslock.take(self.p.runs / first / "verdict.lock", 0, lambda: oslock.Unlockable("busy"))
            except oslock.Unlockable as exc:
                self.assertEqual(str(exc), "busy")
                return True
            oslock.let_go(lock)
            return False

        def publish(*args, **kwargs):
            observed.append(("before archive", parent_locked()))
            return start(*args, **kwargs)

        def run_agent(*args, **kwargs):
            observed.append(("execute", parent_locked()))
            return execute(*args, **kwargs)

        with (mock.patch.dict("os.environ", self.env), mock.patch.object(archive, "start_resumed", publish),
              mock.patch.object(delegate, "execute", run_agent)):
            self.assertEqual(cli.main(["resume", first, "repair", "--review", "off"]), 0)
        self.assertEqual(observed, [("before archive", True), ("execute", False)])

    def test_unavailable_verdict_lock_never_allows_an_unlocked_write(self):
        from ccx import oslock
        i = self.piece("one", {"a": "a"})
        rid = self.item(i)["run"]
        old = ledger.load_run(self.p, rid)
        with mock.patch.object(oslock, "take", side_effect=oslock.Unlockable("busy")):
            with self.assertRaisesRegex((ValueError, RuntimeError), "retry"):
                verdicts.verify(self.p, rid, False)
            with self.assertRaisesRegex((ValueError, RuntimeError), "retry"):
                verdicts.dismiss(self.p, rid)
            self.assertFalse(verdicts._soft_verdict(self.p, old.copy(), True, "", "soft"))
        self.assertEqual(ledger.load_run(self.p, rid), old)

    def test_record_write_failed_before_the_verdict_rolls_back_and_can_retry(self):
        i = self.piece("one", {"a": "a"})
        rid, tip = self.item(i)["run"], git(self.work, "rev-parse", "HEAD")
        old = ledger.load_run(self.p, rid)
        with mock.patch.object(verdicts, "_write_record", side_effect=OSError("disk full")):
            out, code = accept.accept(self.p, load_config(self.p), self.work, [i])
        self.assertEqual(code, 2, out)
        self.assertEqual([row["id"] for row in out["rolled_back"]], [i])
        self.assertIn("disk full", str(out))
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), tip)
        self.assertEqual(ledger.load_run(self.p, rid), old)
        self.assertFalse(self.item(i).get("merged"))
        out, code = accept.accept(self.p, load_config(self.p), self.work, [i])
        self.assertEqual(code, 0, out)
        self.assertEqual([row["id"] for row in out["accepted"]], [i])

    def test_rejection_on_unlock_does_not_hide_a_failed_write(self):
        i = self.piece("one", {"a": "a"})
        tip = git(self.work, "rev-parse", "HEAD")
        lock = ledger.verdict_lock

        @contextmanager
        def reject_after_unlock(*args, **kwargs):
            try:
                with lock(*args, **kwargs):
                    yield
            finally:
                self.reject(i)

        with mock.patch.object(ledger, "verdict_lock", reject_after_unlock), \
                mock.patch.object(verdicts, "_write_record", side_effect=OSError("disk full")):
            out, code = accept.accept(self.p, load_config(self.p), self.work, [i])
        self.assertEqual(code, 2, out)
        self.assertEqual([r["id"] for r in out["rolled_back"]], [i])
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), tip)
        self.still_rejected(i)

    def test_error_after_verdict_keeps_the_merge_for_recovery(self):
        i = self.piece("one", {"a": "a"})
        rid = self.item(i)["run"]
        write = ledger.append_event

        def fail(p, event, *args, **kwargs):
            if event.get("type") == "verify" and event.get("run_id") == rid:
                raise OSError("ledger unavailable")
            return write(p, event, *args, **kwargs)

        with mock.patch.object(ledger, "append_event", fail):
            with self.assertRaisesRegex(RuntimeError, "before retrying"):
                accept.accept(self.p, load_config(self.p), self.work, [i])
        head = git(self.work, "rev-parse", "HEAD")
        self.assertTrue((self.work / "a").exists())
        self.assertIs(ledger.load_run(self.p, rid)["verdict"]["ok"], True)
        self.assertFalse(self.item(i).get("merged"))
        out, code = accept.accept(self.p, load_config(self.p), self.work, [i])
        self.assertEqual(code, 0, out)
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), head)
        self.assertEqual(self.item(i)["merged"], head)
