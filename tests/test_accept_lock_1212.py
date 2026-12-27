"""#1212: one merge at a time into a project's branch. Two `ccx q accept` of the same piece, the first one's joint
check still running when the second starts: the second is turned away and writes nothing, whether the first one's
check then fails or passes; a killed holder leaves nothing behind that blocks the next accept; the workbench's
preview and `ccx autonomy merge --apply` meet the same hold; looking and adding to the queue are not held up.
Real processes, git in temp folders (one with a space and Chinese in its name), signal files instead of sleeps."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from test_autonomy import L2, git as agit, repo_with_run
from test_ccx import FAKES
from test_queue_accept import AcceptEnv, git

from ccx import automerge, autonomy, landing, ledger, queue as wq
from ccx.accept import _top
from ccx.config import Paths, paths
from ccx.runners import pid_alive
from ccx.workspace import keep_snapshot, mark_run_end, undo_snapshot

ROOT = Path(__file__).resolve().parents[1]
BUSY = "another merge into this project is under way"


def gated_check(folder: Path, code: int, tag: str):
    """A check that writes its process id into <gate>.held, waits for the file <gate> (60 s at most) and exits with
    `code`."""
    gate, script = folder / f"gate-{tag}", folder / f"gated-{tag}.py"
    script.write_text("import os, sys, time\n"
                      f"g = {str(gate)!r}\n"
                      "open(g + '.held', 'w').write(str(os.getpid()))\n"
                      "end = time.monotonic() + 60\n"
                      "while not os.path.exists(g) and time.monotonic() < end:\n"
                      "    time.sleep(0.02)\n"
                      f"sys.exit({code})\n", encoding="utf-8")
    return gate, f'"{sys.executable}" "{script}"'


def wait_for(cond, timeout=30.0):
    end = time.monotonic() + timeout
    while True:
        got = cond()
        if got or time.monotonic() > end:
            return got
        time.sleep(0.02)


class LockEnv(AcceptEnv):
    where = "work"

    def setUp(self):
        super().setUp()
        self.held = []
        if self.where != "work":
            self.work = self.work.parent / self.where
            self.work.mkdir()

    def tearDown(self):
        for a, gate in self.held:            # before the temp folder goes: an orphaned check ends too
            gate.write_text("go")
            if a.poll() is None:
                a.kill()
            a.communicate(timeout=60)
            try:                             # a killed accept's check lives on in the project folder for a moment
                pid = int(Path(f"{gate}.held").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            wait_for(lambda: not pid_alive(pid))
        super().tearDown()

    def holding(self, q, code, tag="a"):
        """A `ccx q accept q` in its own process, stopped inside its joint check -> (process, gate)."""
        gate, check = gated_check(self.work.parent, code, tag)
        a = subprocess.Popen([sys.executable, str(self.ccx_entrypoint), "q", "accept", q, "--check", check],
                             cwd=self.work, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, encoding="utf-8")
        self.held.append((a, gate))
        self.assertTrue(wait_for(lambda: Path(f"{gate}.held").exists() or a.poll() is not None))
        if a.poll() is not None:
            self.fail("the first accept ended before its joint check: " + "".join(a.communicate()))
        return a, gate

    def written(self):
        """Everything a second accept could write: the queue, the ledger, the run folders, the project's branch."""
        p = Paths(self.hub)
        runs = sorted(str(f.relative_to(p.runs)) for f in p.runs.rglob("*") if f.is_file()) if p.runs.exists() else []
        return (wq._file(self.work).read_bytes(), p.ledger.read_bytes() if p.ledger.exists() else b"", runs,
                git(self.work, "rev-parse", "HEAD"))

    def turned_away(self, q, holder=None):
        before = self.written()
        b = self.ccx("q", "accept", q)
        self.assertEqual(b.returncode, 2, b.stdout + b.stderr)
        out = json.loads(b.stdout)
        self.assertIn(BUSY, out.get("busy", ""), b.stdout)
        self.assertIn(f"ccx q accept {holder or q}", out["busy"])        # which one holds it
        self.assertEqual([(x["id"], x["why"]) for x in out["refused"]], [(q, out["busy"])])
        self.assertIn("assessment", out["refused"][0])                # the keys of any refusal
        self.assertEqual(out["into"], "work")
        self.assertEqual(out["accepted"], [])
        self.assertEqual(self.written(), before, "the accept that was turned away wrote something")
        return out

    def both(self, first_fails):
        self.repo()
        q1 = self.piece("piece", {"a.txt": "a\n"}, check=None, record={"check": {"cmd": "x", "passed": True}})
        a, gate = self.holding(q1, int(first_fails))
        self.turned_away(q1)
        gate.write_text("go")
        out, err = a.communicate(timeout=120)
        self.assertEqual(a.returncode, 2 if first_fails else 0, out + err)
        return q1, json.loads(out)


class TestTwoAccepts(LockEnv):
    def test_the_first_one_fails_its_check(self):
        q1, first = self.both(first_fails=True)
        self.assertTrue(first.get("rolled_back"), first)
        item = wq.load(self.work)["items"][q1]
        self.assertIsNot(item.get("verdict"), True, item)
        self.assertFalse(item.get("merged"), item)
        self.assertFalse((self.work / "a.txt").exists())
        self.assertEqual([r["result"] for r in self.ledger_rows("q_accept")], ["rolled_back"])
        self.assertTrue(git(self.work, "rev-parse", "--verify", item["branch"]))      # the work is still there
        self.assertNotIn(q1, [x["id"] for x in wq.ready(wq.load(self.work))])

    def test_both_would_pass(self):
        q1, first = self.both(first_fails=False)
        self.assertEqual([x["id"] for x in first["accepted"]], [q1])
        self.assertEqual([r["result"] for r in self.ledger_rows("q_accept")], ["merged"])
        self.assertTrue((self.work / "a.txt").exists())
        again = self.accept(q1, code=2)                    # once the first has finished: an ordinary answer
        self.assertNotIn("busy", again)
        self.assertEqual([r["result"] for r in self.ledger_rows("q_accept")], ["merged"])


class TestOddFolder(LockEnv):
    where = "项目 工作 folder"

    def test_a_space_and_chinese_in_the_project_folder(self):
        q1, _ = self.both(first_fails=True)
        self.assertIsNot(wq.load(self.work)["items"][q1].get("verdict"), True)
        self.assertFalse((self.work / "a.txt").exists())


class TestHolderGone(LockEnv):
    def test_a_killed_holder_does_not_block_the_next_accept(self):
        self.repo()
        q1 = self.piece("one", {"a.txt": "a\n"}, check=None, record={"check": {"cmd": "x", "passed": True}})
        q2 = self.piece("two", {"b.txt": "b\n"}, check=None, record={"check": {"cmd": "x", "passed": True}})
        a, gate = self.holding(q1, 0)
        self.turned_away(q2, holder=q1)
        a.kill()                                           # only ccx: its check is left running on its own
        a.communicate(timeout=60)
        # the system lets go of the lock with the process; how soon after the kill is up to it, so look until then
        out = {}

        def landed():
            nonlocal out
            r = self.ccx("q", "accept", q2, "--check", f'"{sys.executable}" -c "pass"')
            out = json.loads(r.stdout)
            return "busy" not in out
        self.assertTrue(wait_for(landed), out)
        # #1229: not held up by the lock any more, but stopped by the merge the killed one left unchecked
        self.assertEqual(out["accepted"], [], out)
        self.assertEqual(out["unfinished"]["id"], q1, out)
        gate.write_text("go")

    def test_a_process_id_in_the_note_is_not_taken_for_a_holder(self):
        # the note names a process that is alive (this one) but holds nothing, as a reused id would
        self.repo()
        q1 = self.piece("one", {"a.txt": "a\n"}, check=None, record={"check": {"cmd": "x", "passed": True}})
        p = Paths(self.hub)
        p.state.mkdir(parents=True, exist_ok=True)
        (p.state / (landing._landing_name(_top(self.work)) + ".who")).write_text(
            json.dumps({"pid": os.getpid(), "since": time.time(), "what": "ccx q accept q9"}), encoding="utf-8")
        out = self.accept(q1, "--check", f'"{sys.executable}" -c "pass"')
        self.assertEqual([x["id"] for x in out["accepted"]], [q1], out)


class TestWhatIsNotHeld(LockEnv):
    def test_looking_adding_and_a_dry_run_while_an_accept_holds(self):
        self.repo()
        q1 = self.piece("one", {"a.txt": "a\n"}, check=None, record={"check": {"cmd": "x", "passed": True}})
        q2 = self.piece("two", {"b.txt": "b\n"}, check=None, record={"check": {"cmd": "x", "passed": True}})
        a, gate = self.holding(q1, 0)
        self.assertEqual(self.ccx("q", "ls").returncode, 0)
        added = self.q("add", "three")
        self.assertIn(added["id"], wq.load(self.work)["items"])
        dry = self.accept(q2, "--dry-run", code=2)          # says it at once; the workbench's preview too
        self.assertIn(BUSY, dry["refused"][0]["why"])
        from ccx.ui import merge_preview
        with self.assertRaises(LookupError) as e:
            merge_preview(Paths(self.hub), ["ccx", "q", "accept", q2, "--cwd", str(self.work)])
        self.assertIn(BUSY, str(e.exception))
        gate.write_text("go")
        a.communicate(timeout=120)
        self.assertEqual(a.returncode, 0)
        dry = self.accept(q2, "--dry-run")                   # a dry run held nothing for later
        self.assertEqual([x["id"] for x in dry["plan"]], [q2])

    def test_all_ready_turned_away(self):
        self.repo()
        q1 = self.piece("one", {"a.txt": "a\n"}, check=None, record={"check": {"cmd": "x", "passed": True}})
        q2 = self.piece("two", {"b.txt": "b\n"}, check=None, record={"check": {"cmd": "x", "passed": True}})
        self.holding(q1, 0)
        before = self.written()
        r = self.ccx("q", "accept", "--all-ready")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        self.assertIn(BUSY, out["busy"])
        self.assertIn("ccx q accept q1", out["busy"])
        self.assertEqual(out["into"], "work")
        self.assertIn(q2, [x["id"] for x in out["refused"]])
        self.assertTrue(all(x["why"] == out["busy"] and "assessment" in x for x in out["refused"]), out)
        self.assertEqual(self.written(), before)


class TestCannotLock(LockEnv):
    """Where nothing can be locked, merging goes on as before #1212 and says so; a look never fails for it."""
    def test_a_file_system_without_locks_neither_blocks_nor_hides_it(self):
        import errno as en
        from unittest import mock
        p = Paths(self.hub)
        p.state.mkdir(parents=True, exist_ok=True)
        refused = OSError(getattr(en, "ENOLCK", en.EINVAL), "No locks available")
        target = "msvcrt.locking" if os.name == "nt" else "fcntl.flock"
        with mock.patch(target, side_effect=refused):
            with self.assertRaises(landing._Unlockable):
                landing._take_landing(p, landing._landing_name(self.work), 0.1)
        for held in (en.EACCES, en.EWOULDBLOCK):            # what another holder looks like
            with mock.patch(target, side_effect=OSError(held, "held")):
                with self.assertRaises(landing.Busy):
                    landing._take_landing(p, landing._landing_name(self.work), 0.05)

    def test_a_lock_file_that_cannot_be_written_is_cannot_lock_not_a_crash(self):
        """A full disk (or a read-only share) while the lock file gets its first byte: as a file system without
        locks, the merge goes on and says so (the shared ccx/oslock.py, as the session lock of #1216)."""
        import errno as en
        from unittest import mock
        p = Paths(self.hub)
        real = open

        class Full:
            def __init__(self, f):
                self.f = f

            def write(self, b):
                raise OSError(en.ENOSPC, "no space left on device")

            def __getattr__(self, name):
                return getattr(self.f, name)

            def __enter__(self):                    # like a real file: `with open(...)` works (#1527)
                return self

            def __exit__(self, *exc):
                return self.f.__exit__(*exc)
        with mock.patch("ccx.oslock.open", lambda *a, **k: Full(real(*a, **k)), create=True):
            with self.assertRaises(landing._Unlockable):
                landing._take_landing(p, landing._landing_name(self.work), 0.1)
            with landing.landing(p, self.work, "x") as why:
                self.assertIn("no space left on device", why)
                self.assertIn("do not start two accepts", why)

    def test_an_accept_runs_without_the_lock_and_says_so(self):
        from unittest import mock
        from ccx.accept import accept
        from ccx.config import load_config
        self.repo()
        q1 = self.piece("one", {"a.txt": "a\n"}, check=None, record={"check": {"cmd": "x", "passed": True}})
        p = Paths(self.hub)
        why = landing._Unlockable("OSError: [Errno 37] No locks available")
        with mock.patch.object(landing, "_take_landing", side_effect=why):
            out, code = accept(p, load_config(p), self.work, [q1], check=f'"{sys.executable}" -c "pass"')
        self.assertEqual(code, 0, out)
        self.assertEqual([x["id"] for x in out["accepted"]], [q1])
        self.assertIn("No locks available", out["not_locked"])
        self.assertIn("do not start two accepts", out["not_locked"])
        self.assertNotIn("busy", out)

    def test_a_read_only_lock_file_does_not_stop_a_look(self):
        import stat
        self.repo()
        q1 = self.piece("one", {"a.txt": "a\n"}, check=None, record={"check": {"cmd": "x", "passed": True}})
        p = Paths(self.hub)
        with landing.landing(p, self.work, "x"):           # the lock file exists from an earlier merge
            pass
        lock = p.state / landing._landing_name(_top(self.work))
        lock.chmod(stat.S_IREAD)
        try:
            self.assertIsNone(landing.landing_busy(p, _top(self.work)))
            dry = self.accept(q1, "--dry-run")
            self.assertEqual([x["id"] for x in dry["plan"]], [q1])
            from ccx.ui import merge_preview
            it = wq.load(self.work)["items"][q1]
            keep_snapshot(p.runs / it["run"], undo_snapshot(Path(it["worktree"])))
            mark_run_end(p.runs / it["run"], Path(it["worktree"]))          # the page takes only what is known to be as the run left it
            merge_preview(p, ["ccx", "q", "accept", q1, "--cwd", str(self.work)])     # no LookupError
        finally:
            lock.chmod(stat.S_IREAD | stat.S_IWRITE)      # so the temp folder can go

    def test_two_looks_at_once_do_not_call_each_other_busy(self):
        import threading
        p = Paths(self.hub)
        name = landing._landing_name(self.work)
        with landing.landing(p, self.work, "x"):           # the lock file exists
            pass
        mine = landing._take_landing(p, name, 0)           # another look, holding it for a moment
        said = []
        t = threading.Thread(target=lambda: said.append(landing.landing_busy(p, self.work)))
        t.start()
        landing._let_go(mine)
        t.join(timeout=30)
        self.assertEqual(said, [None])


HOLD ="""import sys, time
sys.path.insert(0, {root!r})
from pathlib import Path
from ccx import automerge, autonomy, landing
from ccx.config import paths
with landing.landing(paths(), Path({repo!r}), "ccx q accept q1"):
    open({gate!r} + ".held", "w").close()
    end = time.monotonic() + 60
    while not Path({gate!r}).exists() and time.monotonic() < end:
        time.sleep(0.02)
"""


def test_autonomy_merge_meets_the_same_hold(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(ledger.load_run(paths(), run_id)["cwd"])
    # the same name from either side: accept's project folder and autonomy's repository of the run's worktree
    assert landing._landing_name(_top(repo)) == landing._landing_name(autonomy.repo_of(wt))
    gate = tmp_path / "gate"
    script = tmp_path / "hold.py"
    script.write_text(HOLD.format(root=str(ROOT), repo=str(repo), gate=str(gate)), encoding="utf-8")
    h = subprocess.Popen([sys.executable, str(script)], env=dict(os.environ))
    try:
        assert wait_for(lambda: Path(f"{gate}.held").exists() or h.poll() is not None) and h.poll() is None
        head = agit(repo, "rev-parse", "HEAD")
        out = automerge.merge(paths(), run_id, L2, apply=True)
        assert out["merged"] is False and out["can_merge"] is False, out
        assert BUSY in out["why_not"][0] and "ccx q accept q1" in out["why_not"][0], out
        assert agit(repo, "rev-parse", "HEAD") == head
        assert agit(wt, "status", "--porcelain")            # its edits were not even committed
        assert automerge.merge(paths(), run_id, L2)["can_merge"]     # the preview does not hold
    finally:
        gate.write_text("go")
        h.wait(timeout=60)
    done = automerge.merge(paths(), run_id, L2, apply=True)
    assert done["merged"], done


def test_the_lock_is_kept_by_the_hub_not_the_project(tmp_path):
    # the project folder gets nothing new from it, so `git status` stays as it was
    repo, _ = repo_with_run(tmp_path)
    before = agit(repo, "status", "--porcelain", "--ignored")
    with landing.landing(paths(), repo, "ccx q accept q7"):
        said = landing.landing_busy(paths(), repo)
        assert BUSY in said and f"process {os.getpid()}" in said and "ccx q accept q7" in said
        # a note a killed holder left behind names nobody
        gone = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True)
        note = paths().state / (landing._landing_name(repo) + ".who")
        note.write_text(json.dumps({"pid": int(gone.stdout), "since": time.time(), "what": "ccx q accept q9"}),
                        encoding="utf-8")
        said = landing.landing_busy(paths(), repo)
        assert BUSY in said and "q9" not in said and "process" not in said
    assert landing.landing_busy(paths(), repo) is None
    assert agit(repo, "status", "--porcelain", "--ignored") == before
