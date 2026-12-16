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

from ccx import autonomy, ledger, queue as wq
from ccx.accept import _top
from ccx.config import Paths, paths
from ccx.runners import pid_alive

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
        self.assertEqual(out["refused"], [{"id": q, "why": out["busy"]}])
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
        self.assertEqual([x["id"] for x in out["accepted"]], [q2], out)
        gate.write_text("go")

    def test_a_process_id_in_the_note_is_not_taken_for_a_holder(self):
        # the note names a process that is alive (this one) but holds nothing, as a reused id would
        self.repo()
        q1 = self.piece("one", {"a.txt": "a\n"}, check=None, record={"check": {"cmd": "x", "passed": True}})
        p = Paths(self.hub)
        p.state.mkdir(parents=True, exist_ok=True)
        (p.state / (autonomy._landing_name(_top(self.work)) + ".who")).write_text(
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


HOLD = """import sys, time
sys.path.insert(0, {root!r})
from pathlib import Path
from ccx import autonomy
from ccx.config import paths
with autonomy.landing(paths(), Path({repo!r}), "ccx q accept q1"):
    open({gate!r} + ".held", "w").close()
    end = time.monotonic() + 60
    while not Path({gate!r}).exists() and time.monotonic() < end:
        time.sleep(0.02)
"""


def test_autonomy_merge_meets_the_same_hold(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(ledger.load_run(paths(), run_id)["cwd"])
    # the same name from either side: accept's project folder and autonomy's repository of the run's worktree
    assert autonomy._landing_name(_top(repo)) == autonomy._landing_name(autonomy._repo_of(wt))
    gate = tmp_path / "gate"
    script = tmp_path / "hold.py"
    script.write_text(HOLD.format(root=str(ROOT), repo=str(repo), gate=str(gate)), encoding="utf-8")
    h = subprocess.Popen([sys.executable, str(script)], env=dict(os.environ))
    try:
        assert wait_for(lambda: Path(f"{gate}.held").exists() or h.poll() is not None) and h.poll() is None
        head = agit(repo, "rev-parse", "HEAD")
        out = autonomy.merge(paths(), run_id, L2, apply=True)
        assert out["merged"] is False and out["can_merge"] is False, out
        assert BUSY in out["why_not"][0] and "ccx q accept q1" in out["why_not"][0], out
        assert agit(repo, "rev-parse", "HEAD") == head
        assert agit(wt, "status", "--porcelain")            # its edits were not even committed
        assert autonomy.merge(paths(), run_id, L2)["can_merge"]     # the preview does not hold
    finally:
        gate.write_text("go")
        h.wait(timeout=60)
    done = autonomy.merge(paths(), run_id, L2, apply=True)
    assert done["merged"], done


def test_the_lock_is_kept_by_the_hub_not_the_project(tmp_path):
    # the project folder gets nothing new from it, so `git status` stays as it was
    repo, _ = repo_with_run(tmp_path)
    before = agit(repo, "status", "--porcelain", "--ignored")
    with autonomy.landing(paths(), repo, "ccx q accept q7"):
        said = autonomy.landing_busy(paths(), repo)
        assert BUSY in said and f"process {os.getpid()}" in said and "ccx q accept q7" in said
        # a note a killed holder left behind names nobody
        gone = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True)
        note = paths().state / (autonomy._landing_name(repo) + ".who")
        note.write_text(json.dumps({"pid": int(gone.stdout), "since": time.time(), "what": "ccx q accept q9"}),
                        encoding="utf-8")
        said = autonomy.landing_busy(paths(), repo)
        assert BUSY in said and "q9" not in said and "process" not in said
    assert autonomy.landing_busy(paths(), repo) is None
    assert agit(repo, "status", "--porcelain", "--ignored") == before
