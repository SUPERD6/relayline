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
import time
from pathlib import Path
from unittest import mock

import pytest

from ccx import accept, autonomy, cli, events, grant_actions, grantcheck, grants, landing, ledger, onlyperson, ui_grants, workspace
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
        q1 = self.piece(f"piece for {name}", {f"{name}.txt": "a\n"}, record={"started_by": {"who": "line"}})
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
        op = ui_grants.op_for(self.p, ["ccx", *argv], cli.parse)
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
        from ccx import pagebuttons
        for name, kind in ENTRY.items():
            with self.subTest(name):
                argv = ["ccx", *self.argv(name)]
                self.assertEqual(ui_grants.op_for(self.p, argv, cli.parse)["kind"], kind)
                if name != "budget":                                # the page's budget button only ever lowers
                    self.assertEqual(pagebuttons.person_kind(argv), kind)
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
                told = {r["kind"] for d in self.p.runs.iterdir() for r in events.read(d)[0] if r["data"].get("grant") == gid}
                self.assertEqual(told, {"verify": {"verdict"}, "done": {"verdict"}, "accept": {"accept", "verdict"},
                                        "undo": {"undo"}, "budget": set()}[name], "the run says by whose yes it was")
                after = self.state()
                self.refused(self.run_it(argv, gid), gid, "used", after)

    def test_a_request_for_the_same_run_is_gone_after_an_accept(self):
        argv = self.argv("accept")
        run = next(it["run"] for it in wq.load(self.work)["items"].values() if it["id"] in argv)
        onlyperson._keep(self.p, {"id": "0123456789ab", "what": "merge", "line": "ccx q", "said": "ccx q", "folder": "x", "at": time.time(), "about": [run]}, "")
        self.assertEqual(len(onlyperson.waiting(self.p)[0]), 1)
        self.assertEqual(self.run_it(argv, self.issue(argv))[0], 0)
        self.assertEqual(onlyperson.waiting(self.p), ([], 0))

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
        return mock.patch.object(landing, "_take_landing", side_effect=landing._Unlockable("no locks here"))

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
        with mock.patch("ccx.workspace.undo_blocked_by", return_value=(argv[1], True, None, None)):
            code, out = self.in_process(argv, gid)
        self.assertEqual((code, out["running"]), (2, argv[1]), out)
        self.assertEqual(self.row(gid)["state"], "approved")

    def test_undo_while_a_record_cannot_be_read(self):
        """#1566: whether that run works on these files is not known. Turned away before the yes is used."""
        argv = self.argv("undo")
        gid = self.issue(argv)
        other = self.p.runs / "20261211-100009-gone"
        other.mkdir()
        (other / "run.json").write_text("{", encoding="utf-8")
        (other / "beat").write_text("1", encoding="utf-8")
        before = self.state()
        code, out = self.in_process(argv, gid)
        self.assertEqual((code, out["applied"], out["unreadable"]), (2, False, other.name), out)
        self.assertIn(f"the record of run {other.name} cannot be read", out["refused"])
        self.assertNotIn("running", out)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.row(gid)["state"], "approved")

    def test_verify_of_a_run_whose_queue_cannot_be_read(self):
        argv = self.argv("verify")
        gid = self.issue(argv)
        with wq.journal(self.work).open("ab") as f:
            f.write(b"null\n")
        self.assertIn(f"{wq.journal(self.work).name} line", self.kept(argv, gid).stdout)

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


class TestBatchMerge(GrantEnv):
    """One grant for several pieces: each is looked at again right before it lands, and before it is called accepted."""
    def two(self):
        q1, q2 = self.piece("first", {"a.txt": "a\n"}), self.piece("second", {"b.txt": "b\n"})
        cmd, _ = self.joint()
        return q1, q2, ["q", "accept", q1, q2, "--check", cmd, "--cwd", str(self.work)]

    def item(self, i):
        return wq.load(self.work)["items"][i]

    def landed(self):
        return git(self.work, "ls-tree", "--name-only", "HEAD").split()

    def during_check(self, argv, gid, act, at=1):
        """Run it; `act` happens while the joint check of the `at`-th merge runs."""
        real, seen = accept.run_check, []

        def check(*a, **k):
            seen.append(1)
            if len(seen) == at:
                act()
            return real(*a, **k)
        with mock.patch.object(accept, "run_check", check):
            return self.in_process(argv, gid)

    def test_both_land(self):
        q1, q2, argv = self.two()
        gid = self.issue(argv)
        code, out = self.run_it(argv, gid)
        self.assertEqual((code, [x["id"] for x in out["accepted"]]), (0, [q1, q2]), out)
        self.assertEqual(self.row(gid)["state"], "done")

    def test_a_later_piece_that_waits_on_the_first_lands_too(self):
        q1 = self.piece("first", {"a.txt": "a\n"})
        q2 = self.piece("second", {"b.txt": "b\n"}, deps=[q1])
        cmd, _ = self.joint()
        argv = ["q", "accept", q1, q2, "--check", cmd, "--cwd", str(self.work)]
        code, out = self.run_it(argv, self.issue(argv))
        self.assertEqual((code, [x["id"] for x in out["accepted"]]), (0, [q1, q2]), out)

    def rejected_meanwhile(self, no):
        q1, q2, argv = self.two()
        run = self.item(q2)["run"]
        code, out = self.during_check(argv, self.issue(argv), lambda: self.ccx(*no(q2, run)))
        self.assertEqual((code, [x["id"] for x in out["accepted"]]), (2, [q1]), out)
        self.assertFalse(ledger.load_run(self.p, run)["verdict"]["ok"])                 # the person's no stands
        self.assertNotEqual(self.item(q2).get("verdict"), True)
        self.assertFalse(self.item(q2).get("merged"))
        self.assertNotIn("b.txt", self.landed())

    def test_a_piece_rejected_while_an_earlier_one_is_checked(self):
        self.rejected_meanwhile(lambda i, run: ["verify", run, "--ok", "0"])

    def test_a_piece_failed_while_an_earlier_one_is_checked(self):
        self.rejected_meanwhile(lambda i, run: ["q", "done", i, "--ok", "0", "--cwd", str(self.work)])

    def test_a_piece_rejected_while_it_is_checked_itself(self):
        q1 = self.piece("first", {"a.txt": "a\n"})
        cmd, _ = self.joint()
        argv = ["q", "accept", q1, "--check", cmd, "--cwd", str(self.work)]
        run, head = self.item(q1)["run"], git(self.work, "rev-parse", "HEAD")
        code, out = self.during_check(argv, self.issue(argv), lambda: self.ccx("verify", run, "--ok", "0"))
        self.assertEqual((code, out.get("accepted")), (2, []), out)
        self.assertFalse(ledger.load_run(self.p, run)["verdict"]["ok"])
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), head)                     # its merge was taken back

    def test_unfinished_edits_are_not_committed_to_be_refused_after(self):
        q1, q2, argv = self.two()
        wt = Path(self.item(q2)["worktree"])
        head = git(wt, "rev-parse", "HEAD")
        code, out = self.during_check(
            argv, self.issue(argv), lambda: (wt / "half.txt").write_text("half\n", encoding="utf-8"))
        self.assertEqual((code, [x["id"] for x in out["accepted"]]), (2, [q1]), out)
        self.assertEqual(git(wt, "rev-parse", "HEAD"), head)
        self.assertIn("half.txt", git(wt, "status", "--porcelain"))

    def test_edits_the_person_saw_uncommitted_land_as_without_a_grant(self):
        q1 = self.piece("first", {"a.txt": "a\n"})
        (Path(self.item(q1)["worktree"]) / "more.txt").write_text("more\n", encoding="utf-8")
        argv = ["q", "accept", q1, "--cwd", str(self.work)]
        plain = self.ccx(*argv, "--dry-run").returncode
        gid = self.issue(argv)
        code, out = self.run_it(argv, gid)
        self.assertEqual(code, plain, out)
        self.assertEqual("more.txt" in self.landed(), plain == 0)
        self.assertEqual(self.row(gid)["state"], "done" if plain == 0 else "approved")

    def test_ccx_files_git_does_not_ignore_never_waste_the_grant(self):
        git(self.work, "rm", "-q", ".gitignore")
        git(self.work, "commit", "-qm", "nothing ignored")
        q1 = self.piece("first", {"a.txt": "a\n"})
        wt = Path(self.item(q1)["worktree"])
        (wt / ".ccx").mkdir(exist_ok=True)
        (wt / ".ccx" / "note.txt").write_text("x\n", encoding="utf-8")
        argv = ["q", "accept", q1, "--cwd", str(self.work)]
        gid = self.issue(argv)
        code, out = self.run_it(argv, gid)
        self.assertEqual((self.row(gid)["state"], "a.txt" in self.landed()),
                         ("done", True) if code == 0 else ("approved", False), out)


class TestHonest(GrantEnv):
    """What the answer says is what happened."""
    def test_slow_reads_hold_no_lock_others_need(self):
        real = workspace.full_tree
        for name in ("done", "accept", "undo"):
            with self.subTest(name):
                argv = self.argv(name)
                gid, seen = self.issue(argv), []

                def slow(*a, **k):
                    with grants.ledger_lock(grants.ledger_path(self.p)):       # refused while this process holds it
                        pass
                    with wq._lock(self.work, timeout=0.5):
                        pass
                    seen.append(1)
                    return real(*a, **k)
                with mock.patch.object(workspace, "full_tree", slow):
                    code, out = self.in_process(argv, gid)
                self.assertEqual(code, 0, out)
                self.assertTrue(seen)

    def test_done_but_not_written_down_is_said(self):
        for name in ENTRY:
            with self.subTest(name):
                argv = self.argv(name)
                gid, real = self.issue(argv), grants.append_row

                def full(path, row):
                    if row.get("state") == "done":
                        raise OSError("disk full")
                    real(path, row)
                with mock.patch.object(grants, "append_row", full):
                    code, out = self.in_process(argv, gid)
                self.assertEqual(code, 0, out)
                self.assertEqual(out["grant"], {"id": gid, "state": "done_unrecorded"})

    def test_the_queue_lock_lost_after_the_claim_is_not_called_unused(self):
        for name in ("budget", "done"):
            with self.subTest(name):
                argv = self.argv(name)
                gid, before, real = self.issue(argv), self.state(), grants.append_row

                def taken_over(path, row):
                    real(path, row)
                    if row.get("state") == "consuming":
                        for f in self.work.rglob("*.lock"):
                            if "queue" in f.name:
                                f.write_bytes(b"somebody else")
                with mock.patch.object(grants, "append_row", taken_over):
                    got = self.in_process(argv, gid)
                for f in self.work.rglob("*.lock"):
                    if f.read_bytes() == b"somebody else":
                        f.unlink()
                self.refused(got, gid, "outcome_unknown", before)
                self.assertEqual(self.row(gid)["state"], "unknown")

    def test_a_mistyped_run_is_named(self):
        gid = self.issue(self.argv("verify"))
        for argv in (["verify", "20260101-000000-none", "--ok", "1"], ["undo", "20260101-000000-none", "--apply"]):
            with self.subTest(argv[0]):
                code, out = self.run_it(argv, gid)
                self.assertEqual((code, out["grant"]["refused"]), (2, "invalid"), out)
                self.assertIn("20260101-000000-none", out["why"])
                self.assertEqual(self.row(gid)["state"], "approved")

    def test_a_target_that_moved_stays_refused_also_when_it_could_not_land_anyway(self):
        argv = self.argv("accept")
        gid, head = self.issue(argv), git(self.work, "rev-parse", "HEAD")
        git(self.work, "checkout", "-q", "-B", "main")                       # protected, and not what was seen
        self.refused(self.run_it(argv, gid), gid, "changed")
        git(self.work, "checkout", "-q", "work")
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), head)
        self.refused(self.run_it(argv, gid), gid, "not_approved")

    def test_undo_leaves_an_edit_made_after_the_last_look(self):
        argv = self.argv("undo")
        gid, real = self.issue(argv), grants.append_row

        def edit(path, row):
            real(path, row)
            if row.get("state") == "consuming":
                (self.work / "shared.txt").write_text("my own edit\n", encoding="utf-8")
        with mock.patch.object(grants, "append_row", edit), contextlib.suppress(Exception):
            self.in_process(argv, gid)
        self.assertEqual((self.work / "shared.txt").read_text(encoding="utf-8"), "my own edit\n")

    def test_done_when_the_worktree_is_gone(self):
        argv = self.argv("done")
        git(self.work, "worktree", "remove", "--force", wq.load(self.work)["items"]["q1"]["worktree"])
        gid = self.issue(argv)
        self.assertEqual(self.run_it(argv, gid)[0], 0)
        self.assertEqual(wq.load(self.work)["items"]["q1"]["status"], "done")

    def test_a_merge_that_is_going_on_answers_busy(self):
        argv = self.argv("accept")
        gid, before = self.issue(argv), self.state()
        with landing.landing(self.p, self.work, "another accept"):
            r = self.ccx(*argv, "--grant", gid)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("busy", json.loads(r.stdout))
        self.assertEqual((self.state(), self.row(gid)["state"]), (before, "approved"))
        self.assertEqual(self.run_it(argv, gid)[0], 0)


class TestSecondReview(GrantEnv):
    def in_folder(self, root, title):
        """A finished, unverified piece whose run worked in the project folder itself."""
        it = wq.add(root, title, title)
        rid = f"20261030-1200{len(wq.load(root)['order']):02d}-{it['id']}"
        d = self.p.runs / rid
        d.mkdir(parents=True)
        (d / "run.json").write_text(json.dumps({
            "run_id": rid, "label": f"q:{it['id']}", "cwd": str(root), "mode": "write", "to": "codex", "ok": True,
            "kind": "ok", "state": "finished", "result": {"status": "done", "summary": "x"}, "attempts": []}),
            encoding="utf-8")
        wq.update(root, it["id"], status="unverified", run=rid, agent="codex")
        return it["id"]

    def test_project_folder_pieces_are_accepted_one_at_a_time(self):
        """Their content is the whole project folder, which the checks and merges of a batch change."""
        q1, q2 = self.in_folder(self.work, "first"), self.in_folder(self.work, "second")
        here = ("--cwd", str(self.work))
        both = ["q", "accept", q1, q2, *here]
        gid, before = self.issue(both), self.state()
        code, out = self.run_it(both, gid)
        self.assertEqual(code, 2, out)
        self.assertIn("one at a time", json.dumps(out))
        self.assertEqual((self.state(), self.row(gid)["state"]), (before, "approved"))
        for i in (q1, q2):
            argv = ["q", "accept", i, *here]
            code, out = self.run_it(argv, self.issue(argv))
            self.assertEqual((code, [x["id"] for x in out["accepted"]]), (0, [i]), out)

    def test_a_folder_piece_beside_a_worktree_piece_refuses_the_batch(self):
        q1, q2 = self.piece("first", {"a.txt": "a\n"}), self.in_folder(self.work, "second")
        argv = ["q", "accept", q1, q2, "--cwd", str(self.work)]
        gid, before = self.issue(argv), self.state()
        code, out = self.run_it(argv, gid)
        self.assertEqual(code, 2, out)
        self.assertEqual({x["id"] for x in out["refused"]}, {q1, q2})
        self.assertIn("one at a time", json.dumps(out))
        self.assertEqual((self.state(), self.row(gid)["state"]), (before, "approved"))

    def test_done_outside_git(self):
        away = self.work.parent / "plain"
        away.mkdir()
        argv = ["q", "done", self.in_folder(away, "piece"), "--ok", "1", "--cwd", str(away)]
        code, out = self.run_it(argv, self.issue(argv))
        self.assertEqual((code, wq.load(away)["items"]["q1"]["status"]), (0, "done"), out)

    def test_a_slow_tree_is_named_and_spends_nothing(self):
        for name in ("done", "accept", "undo"):
            with self.subTest(name):
                argv = self.argv(name)
                gid, before = self.issue(argv), self.state()
                with mock.patch.object(workspace, "full_tree", return_value=None), \
                        mock.patch.object(grantcheck, "TREE_TIMEOUT_S", 0):
                    got = self.in_process(argv, gid)
                self.refused(got, gid, "invalid", before)
                self.assertIn("timed out", got[1]["why"])
                self.assertEqual(self.row(gid)["state"], "approved")

    def test_verify_when_only_the_grant_ledger_is_locked(self):
        argv = self.argv("verify")
        gid, before = self.issue(argv), self.state()
        with mock.patch.object(grants, "ledger_lock", side_effect=grants.Refused("lock", why="busy")):
            self.refused(self.in_process(argv, gid), gid, "lock", before)
        self.assertEqual(self.row(gid)["state"], "approved")

    def test_content_that_changed_while_staging_is_not_committed(self):
        q1 = self.piece("first", {"a.txt": "a\n"})
        wt = Path(wq.load(self.work)["items"][q1]["worktree"])
        (wt / "more.txt").write_text("more\n", encoding="utf-8")
        head = git(wt, "rev-parse", "HEAD")
        for approved, why in (({"head": head, "dirty": True, "tree": "0" * 40}, "staged"),
                              ({"head": head, "dirty": False, "tree": "0" * 40}, "changed")):
            sha, err = autonomy.commit_sha(wt, "x", ident=True, approved=approved)
            self.assertIsNone(sha)
            self.assertIn(why, err)
            self.assertEqual(git(wt, "rev-parse", "HEAD"), head)
            git(wt, "reset", "-q")

    def test_a_commit_a_hook_rewrote_is_not_merged_and_is_named(self):
        q1 = self.piece("first", {"a.txt": "a\n"})
        wt = Path(wq.load(self.work)["items"][q1]["worktree"])
        (wt / "more.txt").write_text("more\n", encoding="utf-8")
        argv = ["q", "accept", q1, "--cwd", str(self.work)]
        gid, head = self.issue(argv), git(self.work, "rev-parse", "HEAD")
        hook = self.work / ".git" / "hooks" / "pre-commit"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\necho rewritten > more.txt\ngit add more.txt\n", encoding="utf-8", newline="\n")
        hook.chmod(0o755)
        _, out = self.run_it(argv, gid)
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), head)
        said = json.dumps(out)
        self.assertIn("remains on the piece's branch", said)
        self.assertIn(git(wt, "rev-parse", "HEAD")[:12], said)

    def test_a_merge_that_could_not_be_written_down_says_where_it_is(self):
        argv = self.argv("accept")
        gid = self.issue(argv)
        with mock.patch("ccx.verdicts.verify_locked", side_effect=OSError("disk full")):
            code, out = self.in_process(argv, gid)
        self.assertEqual(code, 3, out)
        self.assertEqual(self.row(gid)["state"], "unknown")
        self.assertIn("accept.txt", git(self.work, "ls-tree", "--name-only", "HEAD").split())
        said = out["error"]
        for word in ("disk full", "merged into work", git(self.work, "rev-parse", "HEAD")[:12], "grant was used"):
            self.assertIn(word, said)


def test_reading_a_command_never_swaps_the_output_of_other_threads(capsys):
    """The dashboard answers several requests at once: op_for must not redirect the process-wide streams."""
    from ccx.config import paths
    real, seen, streams = cli.parse, [], (sys.stdout, sys.stderr)

    def parse(argv, *a, **k):
        seen.append((sys.stdout, sys.stderr))
        return real(argv, *a, **k)
    with mock.patch.object(cli, "parse", parse):
        for argv in (["nonsense"], ["q", "budget", "x"], ["verify", "--help"], ["--help", "--all"]):
            with pytest.raises(ValueError):
                ui_grants.op_for(paths(), ["ccx", *argv], cli.parse)
    assert not seen or set(seen) == {streams}
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize("argv", [["stop", "r1"], ["q", "ls"], ["review"], ["config", "ls"], ["nonsense"], []])
def test_no_op_for_other_commands(argv):
    from ccx.config import paths
    with pytest.raises(ValueError):
        ui_grants.op_for(paths(), ["ccx", *argv], cli.parse)
