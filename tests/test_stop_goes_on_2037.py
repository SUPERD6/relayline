"""#2037, Linux and macOS: a command in a session of its own is in no process group that a stop reaches. The sub-agent's CLI is
asked to end first, so that it can end such commands itself; what still runs then is named, never ended, and the run is not
called stopped. Stand-ins only; every process ended here is one whose number a test recorded itself."""
import contextvars
import json
import os
import secrets
import signal
import subprocess
import sys
import threading
from unittest import mock

import pytest

from test_ccx import FAKES
from test_stop import StopEnv, wait_for
from test_stop_kills_check import clean_up, recorded, still_alive

from ccx import guardrails, runners, wholejob
from ccx import ledger, stop as stop_mod
from ccx.cliparts import Invocation
from ccx.config import Paths
from ccx.receipt import compact
from ccx.runners import execute, pid_alive

posix = pytest.mark.skipif(os.name == "nt", reason="Windows: a Job Object holds them (test_stop_agent_orphans_1885)")

RUN = "2037-" + secrets.token_hex(6)          # the look goes over the whole computer: another session may run these too
LATE = """\
import os, time
with open("late.tmp", "w") as f:
    f.write(str(os.getpid()))
os.replace("late.tmp", "late.pid")
time.sleep(90)
"""
# how: "leaves" (dies of the signal), "tidies" (ends its command when asked), "deaf" (has to be killed)
AGENT = """\
import json, os, signal, subprocess, sys, time
how, env = sys.argv[1], dict(os.environ)
sys.stdin.read()
print(json.dumps({"type": "thread.started", "thread_id": "t-2037"}), flush=True)
said = {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps({"status": "done", "summary": "ok"})}}
if "early" in sys.argv:
    print(json.dumps(said), flush=True)
if "bare" in sys.argv:
    del env["CCX_PARENT_RUN"]
kid = subprocess.Popen([sys.executable, "late.py"], start_new_session="group" not in sys.argv, env=env,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
def asked(*_):
    open("asked", "w").close()
    if how == "tidies":
        kid.kill()
        kid.wait()
        os._exit(0)
if how != "leaves":
    signal.signal(signal.SIGTERM, asked)
while not os.path.exists("late.pid"):
    time.sleep(0.02)
open("ready", "w").close()
end = time.time() + (0 if "end" in sys.argv else 90)
while time.time() < end:
    time.sleep(0.1)
print(json.dumps(said), flush=True)
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 1, "output_tokens": 1}}), flush=True)
"""


@pytest.fixture
def work(tmp_path):
    d = tmp_path / "work"
    d.mkdir()
    (d / "late.py").write_text(LATE, encoding="utf-8", newline="")
    (d / "agent.py").write_text(AGENT, encoding="utf-8", newline="")
    yield d
    clean_up(d / "late.pid")


def go(work, *how, timeout=60, **kw):
    stop = work.parent / "stop.request"

    def look():
        if (work / "ready").exists():
            stop.write_text("{}", encoding="utf-8")
    if timeout == 60 and "end" not in how:
        kw = {"watch": look, "watch_every": 0.1, "stop_file": stop}
    inv = Invocation(argv=[sys.executable, "agent.py", *how], stdin="x", cwd=work)
    oc, _, _ = execute("codex", inv, timeout, {**os.environ, "CCX_PARENT_RUN": RUN}, **kw)
    return oc


@posix
@pytest.mark.parametrize("before", ["", "early"])        # early: it had said something that reads like a result
def test_it_is_asked_first_and_can_end_its_own_commands(work, before):
    oc = go(work, "tidies", *[before] * bool(before))
    assert (oc.ok, oc.kind, oc.exit_code, oc.left_running, oc.tree_job) == (False, "user_stopped", 0, [], "")
    assert (work / "asked").exists() and still_alive(recorded(work / "late.pid")) == []


@posix
def test_one_that_does_not_listen_is_killed(work):
    started = []
    stop = work.parent / "stop.request"
    inv = Invocation(argv=[sys.executable, "agent.py", "deaf", "group"], stdin="x", cwd=work)
    oc, _, _ = execute("codex", inv, 60, {**os.environ, "CCX_PARENT_RUN": RUN}, on_start=started.append, stop_file=stop,
                       watch=lambda: (work / "ready").exists() and stop.write_text("{}") and None, watch_every=0.1)
    assert (oc.kind, oc.exit_code, oc.left_running) == ("user_stopped", -signal.SIGKILL, [])
    assert (work / "asked").exists() and not pid_alive(started[0]) and still_alive(recorded(work / "late.pid")) == []


@posix
@pytest.mark.parametrize("how", ["stop", "timeout"])
@pytest.mark.parametrize("env", ["", "bare"])            # bare: it was given an environment without this run in it
def test_what_goes_on_is_named_and_not_ended(work, how, env):
    oc = go(work, "leaves", *[env] * bool(env), timeout=12 if how == "timeout" else 60)
    pid, = recorded(work / "late.pid")
    assert oc.kind == {"stop": "user_stopped"}.get(how, how)
    (n, name, started), = oc.left_running
    assert (n, name.lower()[:6], started[:2]) == (pid, "python", "20")
    assert oc.how_it_went()["left_running"] == [{"pid": pid, "name": name, "started": started}]
    assert pid_alive(pid), "ccx ended it"


@posix
def test_the_same_when_what_the_cli_printed_cannot_be_read(work, monkeypatch):
    monkeypatch.setitem(runners.PARSERS, "codex", lambda *_: None.nothing)
    oc = go(work, "leaves")
    assert (oc.kind, [n for n, _, _ in oc.left_running]) == ("user_stopped", recorded(work / "late.pid"))


def test_what_it_left_on_purpose_is_no_news(work):
    oc = go(work, "leaves", "end")
    assert oc.ok and oc.left_running == [] and "left_running" not in oc.how_it_went()
    assert all(pid_alive(n) for n in recorded(work / "late.pid"))


@posix
def test_a_wait_that_is_broken_off_kills_at_once(work):
    p = subprocess.Popen([sys.executable, "agent.py", "deaf", "group"], cwd=work, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, env={**os.environ, "CCX_PARENT_RUN": RUN}, start_new_session=True)
    assert wait_for((work / "ready").exists)

    def second_ctrl_c():
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        runners.end_tree(p.pid, second_ctrl_c)
    assert p.wait(10) == -signal.SIGKILL


@posix
def test_a_second_ctrl_c_while_it_looks_ends_it_all_the_same(work, monkeypatch):
    def broken_off(*_):
        raise KeyboardInterrupt
    monkeypatch.setattr(runners, "look_under", broken_off)
    started = []
    with pytest.raises(KeyboardInterrupt):
        go(work, "leaves", "end", on_start=started.append, on_line=broken_off)
    assert not pid_alive(started[0]) or runners.unreaped(started[0])


@posix
def test_a_ccx_among_them_is_left_out_with_all_that_is_its(work):
    """Its background work ends by itself, and a delegation that it began has a run of its own: it is stopped as that."""
    (work / "ccx.py").write_text("import subprocess, sys\nsubprocess.run([sys.executable, 'late.py'], start_new_session=True)\n",
                                 encoding="utf-8", newline="")
    # A helper from an earlier stop test can still be exiting during this snapshot.
    run = "2037-nested-" + secrets.token_hex(6)
    env = {**os.environ, "CCX_PARENT_RUN": run}
    shell = subprocess.Popen(["/bin/sh", "-c", f"'{sys.executable}' ccx.py | cat; true"], cwd=work, env=env, start_new_session=True)
    other = None
    try:
        assert wait_for((work / "late.pid").exists)
        below, = recorded(work / "late.pid")                 # what its ccx started, as a check of a delegation
        assert runners.still_at_work(run) == ([], True), (shell.pid, below)
        assert below not in runners.under(os.getpid()) and shell.pid in runners.under(os.getpid())
        # Wait for this interpreter to start, not for the process scan to give the desired answer (#2206).
        separate = work / "other"
        separate.mkdir()
        other = subprocess.Popen([sys.executable, "-c", LATE], cwd=separate, env=env, start_new_session=True)
        ready = separate / "late.pid"
        assert wait_for(lambda: ready.exists() or other.poll() is not None)
        assert recorded(ready) == [other.pid] and other.poll() is None
        assert [n for n, _, _ in runners.still_at_work(run)[0]] == [other.pid]
        assert runners.still_at_work(run[:-1]) == ([], True) == runners.still_at_work(None)
        # a number that another program has now is not the one that was seen
        assert runners.still_at_work(None, {other.pid: ("another start",)}, [(other.pid, "x", "1999-01-01T00:00:00Z")]) == ([], True)
    finally:
        if other:
            other.kill()
            other.wait(10)
        os.killpg(shell.pid, signal.SIGKILL)
        shell.wait(10)


@posix
def test_a_look_that_does_not_come_to_its_end_keeps_what_it_found_and_says_so(work, monkeypatch):
    words_of, programs, stuck = runners._words_of, runners._programs, threading.Event()

    waiting_on_last = threading.Event()
    children = []

    def start(name, env):
        folder = work / name
        folder.mkdir()
        child = subprocess.Popen([sys.executable, "-c", LATE], cwd=folder, env=env, start_new_session=True)
        children.append(child)
        ready = folder / "late.pid"
        assert wait_for(lambda: ready.exists() or child.poll() is not None)
        assert recorded(ready) == [child.pid] and child.poll() is None
        return child

    def words(pid):
        if pid == last.pid:
            waiting_on_last.set()
            stuck.wait(30)
            waiting_on_last.clear()
        return words_of(pid)

    # Wait for both interpreters to report their own PIDs before taking the one snapshot (#2306).
    env = dict(os.environ)
    env.pop("CCX_PARENT_RUN", None)
    try:
        p = start("first", {**env, "CCX_PARENT_RUN": RUN})
        last = start("last", env)
        listed = programs()                    # before the time runs: on a slow machine this alone can take half a second (#2072)
        monkeypatch.setattr(runners, "_programs", lambda: {n: listed[n] for n in (p.pid, last.pid)})
        monkeypatch.setattr(runners, "_words_of", words)
        left, whole = runners.still_at_work(RUN)
        assert waiting_on_last.is_set()
        assert whole is False and [n for n, _, _ in left] == [p.pid]
        monkeypatch.setattr(runners, "_programs", mock.Mock(side_effect=OSError("not readable here")))
        assert runners.still_at_work(RUN) == ([], False)
    finally:
        stuck.set()
        for x in children:
            x.kill()
            x.wait(10)
    oc = go(work, "leaves")
    assert oc.left_running == [] and "could not look" in oc.tree_job


@pytest.mark.parametrize("line, is_ccx", [
    ("python3.13 /x/ccx.py show", True), ("Python -m ccx run", True), ("/usr/bin/python /usr/bin/ccx", True), ("/x/bin/ccx ls", True),
    ("python", False), ("vim ccx.py", False), ("python -m pytest ccx", False), ("bash -c ccx", False), ("", False)])
def test_which_command_lines_are_ccx(line, is_ccx):
    assert runners._is_ccx([w.encode() for w in line.split(" ")]) is is_ccx


def test_how_macos_gives_the_words_of_a_program():
    raw = (3).to_bytes(4, sys.byteorder) + b"/bin/sh\0\0\0\0\0sh\0-c\0sleep 9\0A=1\0CCX_PARENT_RUN=r\0\0"
    argv, env = runners._mac_words(raw)
    assert argv == [b"sh", b"-c", b"sleep 9"] and env[:2] == [b"A=1", b"CCX_PARENT_RUN=r"]


@posix
class TestStopSaysSo(StopEnv):
    def begin(self, *how):
        """A run whose agent has a command going in a session of its own."""
        for name, body in (("late.py", LATE), ("agent.py", AGENT)):
            (self.work / name).write_text(body, encoding="utf-8", newline="")
        cli = self.work / "cli.py"
        cli.write_text(f"import runpy, sys\nif 'exec' in sys.argv:\n    sys.argv = ['agent.py', *{how!r}]\n"
                       f"    runpy.run_path('agent.py', run_name='__main__')\nelse:\n"
                       f"    runpy.run_path({str(FAKES / 'fake_codex.py')!r}, run_name='__main__')\n", encoding="utf-8", newline="")
        self.addCleanup(clean_up, self.work / "late.pid")
        rid = self.start_bg(CCX_CODEX_BIN=str(cli))
        self.assertTrue(wait_for((self.work / "ready").exists, 60), self.record(rid))
        return rid, recorded(self.work / "late.pid")[0]

    def said(self, *args, code):
        r = self.ccx("stop", *args)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def test_the_run_is_not_called_stopped_while_it_goes_on(self):
        rid, pid = self.begin("leaves")
        out = self.said(rid, code=2)
        self.assertEqual((out["status"], out["stopped"], out["state"], out["kind"]), ("stop_unknown", False, "stopped", "user_stopped"))
        self.assertEqual([x["pid"] for x in out["left_running"]["others"]], [pid])
        self.assertIn(str(pid), out["why"])
        self.assertEqual(out["resume"], f"ccx resume {rid}")
        self.assertTrue(pid_alive(pid), "ccx ended it")
        rec = wait_for(lambda: (r := self.record(rid)).get("state") == "stopped" and r)
        self.assertEqual([x["pid"] for x in rec["attempts"][-1]["left_running"]], [pid])
        self.assertIn(f"{pid} (", compact(rec)["needs_lead"])
        # nor by whoever asks what it did, and its folder is not cleared away under that program
        asked = {**rec, "run_id": "r-ask", "mode": "read", "ok": True, "kind": "ok", "state": "finished", "result": {"status": "done", "summary": "x"},
                 "attempts": [{k: v for k, v in a.items() if k != "left_running"} for a in rec["attempts"]]}
        told = compact(wholejob.carried(asked, rec))
        self.assertEqual((told["kind"], told["work_run"]["run"]), ("user_stopped", rid))
        self.assertIn(f"programs that run started were still running after its AI had ended, ccx does not end them: {pid} (", told["needs_lead"])
        failed = compact({**rec, "kind": "review_failed", "review": {"verdict": "issues", "issues": ["off by one"]}})
        self.assertIn("off by one", failed["needs_lead"])
        self.assertIn(f"{pid} (", failed["needs_lead"])
        p = Paths(self.hub)
        self.assertTrue(guardrails._at_work(p, rec, p.runs / rid))
        with mock.patch.object(runners, "still_at_work", return_value=([], False)):        # it could not look at all of them
            self.assertTrue(guardrails._at_work(p, rec, p.runs / rid))
        rec["attempts"][-1].pop("left_running")
        self.assertNotIn("still running after its AI had ended", compact(rec).get("needs_lead") or "")
        # asked again it does not say that there is nothing, until that is so
        self.assertEqual(self.said(rid, code=2)["left_running"]["others"][0]["pid"], pid)
        clean_up(self.work / "late.pid")
        self.assertTrue(wait_for(lambda: not pid_alive(pid)))
        self.assertFalse(guardrails._at_work(p, self.record(rid), p.runs / rid))
        out = self.said(rid, code=2)
        self.assertIn("nothing to stop", out["why"])
        self.assertNotIn("left_running", out)

    def test_one_that_only_the_first_stop_could_see(self):
        """It has another environment, and its parent is gone: known from the record, by its number and start."""
        rid, pid = self.begin("leaves", "bare")
        for again in (False, True):
            out = self.said(rid, code=2)
            self.assertEqual([x["pid"] for x in out["left_running"]["others"]], [pid], again)
        self.assertTrue(out["why"].startswith(stop_mod.NOT_RUNNING + ". "), out["why"])
        # a run of another computer: what its own ccx wrote down is passed on
        rec = self.record(rid)
        ledger.write_record(self.run_dir(rid), {**rec, "host": "another-machine"})
        clean_up(self.work / "late.pid")
        self.assertTrue(wait_for(lambda: not pid_alive(pid)))
        out = self.said(rid, code=2)
        self.assertEqual(out["left_running"]["others"][0]["pid"], pid)
        self.assertIn("still ran on its computer", out["why"])
        # a record of another shape breaks nothing
        for odd in ({"others": []}, [1, {"pid": "x"}, {"pid": 5, "name": "a", "started": None}]):
            ledger.write_record(self.run_dir(rid), {**rec, "attempts": [{**rec["attempts"][-1], "left_running": odd}]})
            self.assertNotIn("left_running", self.said(rid, code=2))
            self.assertEqual(self.ccx("show", rid).returncode, self.ccx("show", rid, "--full").returncode)

    def test_a_look_that_failed_is_said(self):
        rid, _ = self.begin("tidies")
        self.said(rid, code=0)
        with mock.patch.object(runners, "still_at_work", return_value=([], False)):
            out = stop_mod._with_what_goes_on(Paths(self.hub), {"run_id": rid, "stopped": True}, {})
        self.assertTrue(out["stopped"])
        self.assertIn("could not look", out["note"])

    def test_one_that_tidies_up_is_stopped(self):
        rid, pid = self.begin("tidies")
        out = self.said(rid, code=0)
        self.assertEqual((out["stopped"], out["kind"], out.get("status")), (True, "user_stopped", None))
        self.assertFalse(pid_alive(pid))

    def test_stop_all_names_it_too(self):
        rid, pid = self.begin("leaves")
        out = self.said("--all", code=2)
        self.assertEqual([(r["run_id"], r["left_running"]["others"][0]["pid"]) for r in out["stop_unknown"]], [(rid, pid)])

    def test_stop_all_names_it_again_until_it_has_ended(self):
        """No run is left to stop the second time, but the program goes on (#2078)."""
        for how in (("leaves",), ("leaves", "bare")):       # bare: known only from the record, by its number and start
            with self.subTest(how=how):
                for name in ("ready", "late.pid"):
                    (self.work / name).unlink(missing_ok=True)
                self.said("--lift", "--yes", code=0)
                rid, pid = self.begin(*how)
                for again in (False, True, True):
                    out = self.said("--all", code=2)
                    self.assertEqual([(r["run_id"], [x["pid"] for x in r["left_running"]["others"]]) for r in out["stop_unknown"]],
                                     [(rid, [pid])], again)
                    self.assertEqual(out["stopped"], [])
                self.assertTrue(pid_alive(pid), "ccx ended it")
                self.assertTrue(out["stop_unknown"][0]["why"].startswith(stop_mod.NOT_RUNNING + ". "))
                clean_up(self.work / "late.pid")
                self.assertTrue(wait_for(lambda: not pid_alive(pid)))
                out = self.said("--all", code=0)
                self.assertEqual((out["stopped"], out["stop_unknown"]), ([], []))

    def test_which_ended_runs_stop_all_asks_about(self):
        rid, pid = self.begin("leaves")
        self.said("--all", code=2)
        p, rec = Paths(self.hub), self.record(rid)
        row = rec["attempts"][-1]["left_running"][0]

        def named(but=(), **kw):
            ledger.write_record(self.run_dir(rid), {**rec, **kw})
            return [(r["run_id"], [x["pid"] for x in r["left_running"]["others"]]) for r in stop_mod._ended_but_goes_on(p, set(but))[0]]
        last, it = rec["attempts"][-1], [(rid, [pid])]
        bare = [{k: v for k, v in a.items() if k != "left_running"} for a in rec["attempts"]]
        gone = [{**last, "left_running": [{**row, "started": "2001-01-01 00:00:00"}]}]         # the number is in use again
        fine = {"kind": "ok", "ok": True, "state": "finished", "stop_requested": False}
        self.assertEqual(named(), it)
        for kind in ("user_stopped", "killed", "interrupted", "timeout"):       # its own ccx was gone and wrote down nothing
            self.assertEqual(named(kind=kind, attempts=bare), it, kind)
        self.assertEqual(named(**fine, attempts=bare), [])              # it may be meant to stay
        self.assertEqual(named(**{**fine, "stop_requested": True}, attempts=bare), it)          # the stop came when its agent had just ended
        self.assertEqual(named(**fine), it)                             # named when another agent went on after a limit
        self.assertEqual(named(**fine, attempts=gone), [])              # that has ended: what the run left besides is not asked for
        self.assertEqual(named(but=[rid]), [])
        self.assertEqual(named(host="another-machine"), [])
        self.assertEqual(named(state=None), it)
        # a number no process can have: that record is passed over, the others are not
        self.run_dir("a-odd").mkdir()
        ledger.write_record(self.run_dir("a-odd"), {**rec, "run_id": "a-odd", "attempts": [{**last, "left_running": [{**row, "pid": 2 ** 70}]}]})
        self.assertEqual(named(), it)
        with mock.patch.object(runners, "_looked", return_value=([], False)):       # it could not look at all of them
            self.assertEqual(named(), it)
            self.assertIn("could not look", stop_mod.stop_all(p, 0)["note"])
            self.assertEqual(named(attempts=bare), [])
        self.assertNotIn("note", stop_mod.stop_all(p, 0))
        clean_up(self.work / "late.pid")
        self.assertTrue(wait_for(lambda: not pid_alive(pid)))
        self.assertEqual(named(), [])
        self.assertEqual(named(attempts=[{**last, "left_running": [{**row, "pid": os.getppid()}]}]), [])
        (self.run_dir(rid) / "run.json").write_text("[1]", encoding="utf-8")
        self.assertEqual(stop_mod._ended_but_goes_on(p, set()), ([], True))
        ledger.write_record(self.run_dir(rid), rec)

    def test_many_are_stopped_side_by_side(self):
        """Not one after the other, each waited for: the last would work on meanwhile. One that started another waits for
        it: its end takes the other's ccx along, before that has closed its record. One that is being reviewed waits for
        its reviewer, which has no parent."""
        runs = {"a-2037": None, "b-2037": "a-2037", "c-2037": "b-2037", "d-2037": None, "e-2037": None, "f-2037": None}
        for rid, parent in runs.items():
            self.run_dir(rid).mkdir(parents=True)
            ledger.write_record(self.run_dir(rid), {"run_id": rid, "to": "codex", "state": "running", "attempts": [],
                                                    "ts": 1, "parent_run": parent, **({"label": "review:f-2037"} if rid == "e-2037" else {})})
        together, ended = threading.Barrier(3, timeout=20), []

        asker = contextvars.ContextVar("asker", default="")
        asker.set("page")

        def single(p, rid, wait):
            self.assertEqual(asker.get(), "page")
            if rid[0] in "cde":
                together.wait()             # passes only when all three are being stopped at the same time
            ended.append(rid)
            return {"run_id": rid, "stopped": True}
        with mock.patch.object(stop_mod, "_single", side_effect=single):
            out = stop_mod.stop_all(Paths(self.hub), 0)
        self.assertEqual({r["run_id"] for r in out["stopped"]}, set(runs))
        self.assertEqual((set(ended[:3]), set(ended[3:])), ({"c-2037", "d-2037", "e-2037"}, {"b-2037", "a-2037", "f-2037"}))
        self.assertLess(ended.index("b-2037"), ended.index("a-2037"))

    def test_its_own_ccx_gone(self):
        rid, pid = self.begin("leaves")
        rec = self.record(rid)
        os.kill(rec["ccx_pid"], signal.SIGKILL)
        self.wait_ccx_exit(rec)
        out = self.said(rid, code=2)
        self.assertEqual((out["status"], [x["pid"] for x in out["left_running"]["others"]]), ("stop_unknown", [pid]))
        self.assertFalse(pid_alive(rec["pid"]))
        p, rec = Paths(self.hub), self.record(rid)
        self.assertEqual(rec["kind"], "user_stopped")
        # the record does not name them, and the folder still is not cleared away under them
        self.assertTrue(guardrails._at_work(p, rec, p.runs / rid))
        clean_up(self.work / "late.pid")
        self.assertTrue(wait_for(lambda: not guardrails._at_work(p, rec, p.runs / rid)))
