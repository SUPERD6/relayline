"""#1358, PR 3b-1: `--grant ID` on the commands that act on one target: verify, undo, q done, q accept, q budget.

The command that acts uses the grant, inside the lock of the action itself, right before acting: at most once, only
for the same command and project, only while the target is what the person saw, and never when that lock cannot be
taken. A refusal says why, leaves a ledger event and changes nothing (design cases 29, 32, 33). Without `--grant`
every command behaves as before (their own test files). Real ccx, git in temp folders; the person check is a fake with
a fixed name: no Windows Hello, no credential."""
import contextlib
import io
import json
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

from ccx import autonomy, cli, grant_actions, grants, ledger
from ccx import queue as wq
from ccx.config import Paths
from test_queue_accept import AcceptEnv, git

ENTRY = {"verify": "verify", "done": "accept", "accept": "merge", "undo": "undo", "budget": "budget_up"}


class Verifier:
    name = "test:fake-person-check"

    def __call__(self, summary):
        return grants.VERIFIED


class GrantEnv(AcceptEnv):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        self.repo()

    def argv(self, name):
        """One ready-to-run command of each kind, with --cwd where it takes one."""
        here = ("--cwd", str(self.work))
        if name == "budget":
            wq.set_budget(self.work, 5)
            return ["q", "budget", "20", *here]
        if name == "undo":
            return ["undo", self.written_run(), "--apply"]
        q1 = self.piece(f"piece for {name}", {f"{name}.txt": "a\n"})
        if name == "verify":
            return ["verify", wq.load(self.work)["items"][q1]["run"], "--ok", "1", "--note", "looked at it"]
        return {"done": ["q", "done", q1, "--ok", "1", *here], "accept": ["q", "accept", q1, *here]}[name]

    def written_run(self):
        """A run that changed shared.txt in the project folder, with a real undo snapshot."""
        r = self.ccx("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--review", "off",
                     "rename foo to bar in shared.txt", env={"FAKE_TOUCH": "1"})
        out = json.loads(r.stdout)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(self.ccx("undo", out["run_id"]).stdout).get("applied"), False)
        return out["run_id"]

    def issue(self, argv, strength="verified"):
        g = grant_actions.guard(self.p)
        op = grant_actions.op_for(self.p, ["ccx", *argv])
        gid = g.draft(**op, strength=strength)["id"]
        if strength == "verified":
            g.approve(gid, Verifier())
        else:
            g.record(gid, "flag:--approved")
        return gid

    def row(self, gid):
        return grants.read_rows(grants.ledger_path(self.p))[gid]

    def state(self):
        """What any of these commands could change: queue, run records, branch, files."""
        runs = {str(f.relative_to(self.p.runs)): f.read_bytes() for f in self.p.runs.rglob("run.json")}
        q = wq._file(self.work)
        return (q.read_bytes() if q.exists() else b"", runs, git(self.work, "rev-parse", "HEAD"),
                git(self.work, "status", "--porcelain"),
                {f.name: f.read_bytes() for f in self.work.iterdir() if f.is_file()})

    def run_it(self, argv, gid):
        r = self.ccx(*argv, "--grant", gid)
        self.assertTrue(r.stdout.strip(), r.stderr)
        return r.returncode, json.loads(r.stdout)

    def in_process(self, argv, gid):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cli.main([*argv, "--grant", gid])
        return code, json.loads(buf.getvalue())

    def refused(self, got, gid, why, before=None):
        code, out = got
        self.assertNotEqual(code, 0, out)
        self.assertEqual(out.get("grant"), {"id": gid, "refused": why}, out)
        self.assertTrue(out["why"])
        if before is not None:
            self.assertEqual(self.state(), before)
        rows = [r for r in ledger.rows(self.p) if r.get("type") == "grant_refused"]
        self.assertEqual((rows[-1]["grant"], rows[-1]["refused"]), (gid, why))


class TestEveryCommand(GrantEnv):
    def test_the_kind_is_what_the_page_asks_for(self):
        from ccx import ui
        for name, kind in ENTRY.items():
            with self.subTest(name):
                argv = ["ccx", *self.argv(name)]
                self.assertEqual(grant_actions.op_for(self.p, argv)["kind"], kind)
                if name != "budget":                                # the page's budget button only ever lowers
                    self.assertEqual(ui.person_kind(argv), kind)
                self.assertEqual(grants.NEEDS[kind], "verified")

    def test_acts_once_and_never_again(self):
        for name in ENTRY:
            with self.subTest(name):
                argv = self.argv(name)
                gid, before = self.issue(argv), self.state()
                code, out = self.run_it(argv, gid)
                self.assertEqual(code, 0, out)
                self.assertNotEqual(self.state(), before)
                self.assertEqual(self.row(gid)["state"], "done")
                after = self.state()
                self.refused(self.run_it(argv, gid), gid, "used", after)

    def test_a_recorded_yes_is_too_weak(self):
        for name in ENTRY:
            with self.subTest(name):
                argv = self.argv(name)
                gid, before = self.issue(argv, strength="recorded"), self.state()
                self.refused(self.run_it(argv, gid), gid, "too_weak", before)

    def test_an_unknown_id_is_refused(self):
        for name in ENTRY:
            with self.subTest(name):
                argv, gid = self.argv(name), "gnot-a-real-one"
                before = self.state()
                self.refused(self.run_it(argv, gid), gid, "no_such_grant", before)

    def test_a_dispatch_grant_does_not_fit(self):
        argv = self.argv("verify")
        g = grants.cli_guard(self.p)
        gid = g.draft(kind="cli_dispatch", project=str(self.work), executor="codex", payload={},
                      strength="recorded")["id"]
        g.record(gid, "flag:--approved")
        before = self.state()
        self.refused(self.run_it(argv, gid), gid, "mismatch", before)
        self.assertEqual(self.row(gid)["state"], "approved")


class TestOtherCommand(GrantEnv):
    """Case 33: a grant for another project or other arguments is refused and stays usable by its own command."""
    def other(self, argv, changed):
        gid, before = self.issue(argv), self.state()
        self.refused(self.run_it(changed, gid), gid, "mismatch", before)
        self.assertEqual(self.row(gid)["state"], "approved")
        self.assertEqual(self.run_it(argv, gid)[0], 0)

    def test_verify(self):
        argv = self.argv("verify")
        self.other(argv, [x if x != "1" else "0" for x in argv])

    def test_verify_note_and_run(self):
        argv = self.argv("verify")
        self.other(argv, [*argv[:-1], "another note"])

    def test_undo(self):
        argv = self.argv("undo")
        self.other(argv, [*argv, "--wrong"])

    def test_q_done(self):
        argv = self.argv("done")
        self.other(argv, [x if x != "1" else "0" for x in argv])

    def test_q_accept_another_piece(self):
        argv = self.argv("accept")
        q2 = self.piece("second", {"b.txt": "b\n"})
        self.other(argv, ["q", "accept", q2, "--cwd", str(self.work)])

    def test_q_accept_another_check(self):
        argv = self.argv("accept")
        self.other(argv, [*argv, "--check", f'"{sys.executable}" -c "print(1)"'])

    def test_q_budget_amount(self):
        argv = self.argv("budget")
        self.other(argv, ["q", "budget", "200", "--cwd", str(self.work)])

    def test_q_budget_project(self):
        argv = self.argv("budget")
        away = self.work.parent / "other"
        (away / ".git").mkdir(parents=True)
        self.other(argv, ["q", "budget", "20", "--cwd", str(away)])
        self.assertFalse(wq._file(away).exists())


class TestTargetMoved(GrantEnv):
    """The target is read again inside the action's own lock: what the person saw is what is acted on."""
    def moved(self, name, change, why="changed"):
        argv = self.argv(name)
        gid = self.issue(argv)
        change(argv)
        before = self.state()
        self.refused(self.run_it(argv, gid), gid, why, before)
        self.refused(self.run_it(argv, gid), gid, "not_approved", before)       # for good: look again, ask again

    def worktree(self):
        return Path(wq.load(self.work)["items"]["q1"]["worktree"])

    def test_verify_the_run_got_another_verdict(self):
        self.moved("verify", lambda argv: self.ccx("verify", argv[1], "--ok", "0", "--note", "no"))

    def test_undo_a_file_was_edited_since(self):
        self.moved("undo", lambda argv: (self.work / "shared.txt").write_text("my own edit\n", encoding="utf-8"))

    def test_done_the_piece_changed(self):
        self.moved("done", lambda argv: wq.update(self.work, "q1", note="something new"))

    def test_done_the_work_changed(self):
        self.moved("done", lambda argv: (self.worktree() / "a.txt").write_text("other\n", encoding="utf-8"))

    def test_accept_the_branch_moved(self):
        def commit(argv):
            (self.work / "shared.txt").write_text("moved on\n", encoding="utf-8")
            git(self.work, "commit", "-qam", "moved on")
        self.moved("accept", commit)

    def test_accept_the_piece_has_another_commit(self):
        def commit(argv):
            (self.worktree() / "late.txt").write_text("late\n", encoding="utf-8")
            git(self.worktree(), "add", "-A")
            git(self.worktree(), "commit", "-qm", "late")
        self.moved("accept", commit)

    def test_budget_somebody_changed_it(self):
        self.moved("budget", lambda argv: wq.set_budget(self.work, 1))

    def test_accept_never_lands_what_came_after_the_check(self):
        """Case 29: the piece gets another commit between the check of the grant and the merge."""
        argv = self.argv("accept")
        gid, wt, real = self.issue(argv), self.worktree(), grants.append_row

        def late(path, row):
            real(path, row)
            if row.get("state") == "consuming":
                (wt / "late.txt").write_text("late\n", encoding="utf-8")
                git(wt, "add", "-A")
                git(wt, "commit", "-qm", "late")
        with mock.patch.object(grants, "append_row", late):
            self.in_process(argv, gid)
        self.assertNotIn("late.txt", git(self.work, "ls-tree", "--name-only", "HEAD").split())
        self.assertIn(self.row(gid)["state"], ("done", "unknown"))


class TestLocks(GrantEnv):
    """Case 32: an action lock that cannot be had refuses, and leaves the grant unused."""
    def stays_usable(self, argv, gid, broken, why="lock"):
        before = self.state()
        with broken:
            self.refused(self.in_process(argv, gid), gid, why, before)
        self.assertEqual(self.row(gid)["state"], "approved")
        self.assertEqual(self.run_it(argv, gid)[0], 0)

    def no_landing(self):
        return mock.patch.object(autonomy, "_take_landing", side_effect=autonomy._Unlockable("no locks here"))

    def test_merge_lock_accept(self):
        argv = self.argv("accept")
        self.stays_usable(argv, self.issue(argv), self.no_landing())

    def test_merge_lock_undo(self):
        argv = self.argv("undo")
        self.stays_usable(argv, self.issue(argv), self.no_landing())

    def test_merge_lock_without_a_grant_is_as_before(self):
        argv = self.argv("accept")
        buf = io.StringIO()
        with self.no_landing(), contextlib.redirect_stdout(buf):
            self.assertEqual(cli.main(argv), 0)
        self.assertIn("without it", json.loads(buf.getvalue())["not_locked"])

    def test_queue_lock(self):
        for name in ("budget", "done"):
            with self.subTest(name):
                argv = self.argv(name)
                self.stays_usable(argv, self.issue(argv),
                                  mock.patch.object(wq, "_lock", side_effect=RuntimeError("queue lock still busy")))

    def test_ledger_lock(self):
        for name in ENTRY:
            with self.subTest(name):
                argv = self.argv(name)
                self.stays_usable(argv, self.issue(argv), mock.patch.object(
                    grants.oslock, "take", side_effect=grants.oslock.Unlockable("no locks here"))
                    if name in ("verify", "budget", "done") else mock.patch.object(
                    grants, "ledger_lock", side_effect=grants.Refused("lock", why="busy")))

    def test_four_processes_one_raise(self):
        argv = self.argv("budget")
        gid = self.issue(argv)
        procs = [subprocess.Popen([sys.executable, str(self.ccx_entrypoint), *argv, "--grant", gid], cwd=self.work,
                                  env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                  encoding="utf-8") for _ in range(4)]
        done = [(x.communicate(timeout=120)[0], x.returncode) for x in procs]
        self.assertEqual(sorted(code == 0 for _, code in done), [False, False, False, True], done)
        metas = [x for x in wq._file(self.work).read_text(encoding="utf-8").splitlines() if '"budget_usd": 20' in x]
        self.assertEqual(len(metas), 1)


class TestNotUsedUp(GrantEnv):
    """A command that would be turned away anyway is turned away before the grant is used."""
    def kept(self, argv, gid):
        before = self.state()
        r = self.ccx(*argv, "--grant", gid)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.row(gid)["state"], "approved")
        return r

    def test_accept_into_a_protected_branch(self):
        argv = self.argv("accept")
        git(self.work, "checkout", "-q", "-B", "main")
        self.kept(argv, self.issue(argv))

    def test_accept_one_of_two_cannot_land(self):
        q1 = self.piece("first", {"a.txt": "a\n"})
        q2 = self.piece("not finished", {"b.txt": "b\n"}, check=None, status="failed")
        argv = ["q", "accept", q1, q2, "--cwd", str(self.work)]
        self.kept(argv, self.issue(argv))                   # yes to these two, not to whichever can land

    def test_undo_while_the_run_goes_on(self):
        argv = self.argv("undo")
        gid = self.issue(argv)
        with mock.patch("ccx.workspace.undo_blocked_by", return_value=(argv[1], "running")):
            code, out = self.in_process(argv, gid)
        self.assertEqual(code, 2, out)
        self.assertEqual(self.row(gid)["state"], "approved")

    def test_only_with_the_form_that_acts_on_one_target(self):
        q1 = self.piece("piece", {"a.txt": "a\n"}, check=None)
        run = wq.load(self.work)["items"][q1]["run"]
        here = ("--cwd", str(self.work))
        gid = self.issue(["verify", run, "--ok", "1"])
        for argv in (["q", "accept", "--all-ready", *here], ["q", "accept", q1, "--dry-run", *here],
                     ["verify", "--sweep"], ["verify", "--list"], ["verify", run, "--dismiss"],
                     ["undo", run], ["q", "budget", "3", "--lower-only", *here]):
            with self.subTest(argv):
                self.assertIn("--grant", self.kept(argv, gid).stdout)      # never silently ignored


class TestOutcome(GrantEnv):
    def test_a_failure_while_acting_is_unknown_and_never_repeated(self):
        argv = self.argv("verify")
        gid = self.issue(argv)
        with mock.patch("ccx.verdicts._write_record", side_effect=OSError("disk full")):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.suppress(OSError):
                self.assertNotEqual(cli.main([*argv, "--grant", gid]), 0)
        self.assertEqual(self.row(gid)["state"], "unknown")
        self.refused(self.run_it(argv, gid), gid, "used")

    def test_a_rolled_back_merge_still_used_the_grant(self):
        q1 = self.piece("breaks", {"a.txt": "a\n"}, check=None)
        cmd, _ = self.joint(fail_if="a.txt")
        argv = ["q", "accept", q1, "--check", cmd, "--cwd", str(self.work)]
        gid, head = self.issue(argv), git(self.work, "rev-parse", "HEAD")
        code, out = self.run_it(argv, gid)
        self.assertEqual(code, 2, out)
        self.assertTrue(out.get("rolled_back"), out)
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), head)
        self.assertEqual(self.row(gid)["state"], "done")
        self.assertEqual(self.row(gid)["receipt"]["exit"], 2)


@pytest.mark.parametrize("argv", [["stop", "r1"], ["q", "run"], ["run", "task"], ["config", "ls"], ["nonsense"], []])
def test_no_op_for_other_commands(argv):
    from ccx.config import paths
    with pytest.raises(ValueError):
        grant_actions.op_for(paths(), ["ccx", *argv])
