"""An agent that gives no output any more and is ended for it (run.stall_minutes): another vendor's agent goes on from the
files as they are, once ccx is certain that nothing of the first one is at work; otherwise the job stops, and says why. Fake CLIs only."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pytest

from _own_procs import end_own, noted
from ccx import apijobs, leadview, mcp_jobs, takeover_run
from ccx.cliparts import Outcome
from ccx.runners import pid_alive, proc_start
from test_adapters import AdapterEnv
from test_ccx import FAKES
from test_stop import wait_for

# Writes one of three files, says one thing and then stands still: stopped by a signal where there is one, so that it cannot
# end itself when asked. FREEZE_CHILD: it leaves a program in a session of its own, which writes on.
FROZEN = '''import json, os, runpy, signal, subprocess, sys, time
from pathlib import Path
name = {name!r}
if any(a in sys.argv for a in ("exec", "-p", "--print", "--json-schema", "stream-json")) and "--version" not in sys.argv:
    with open(Path(os.environ["FREEZE_LOG"]) / "order", "a") as f:
        f.write(name + "\\n")
    if name in os.environ["FROZEN"].split(","):
        sys.stdin.buffer.read()
        Path("one.txt").write_text("written by " + name, encoding="utf-8")
        if os.environ.get("FREEZE_CHILD"):
            q = subprocess.DEVNULL
            child = subprocess.Popen([sys.executable, "-c", "import time\\nwhile True:\\n    open('late.txt', 'a').write('x'); time.sleep(0.2)"],
                                     stdin=q, stdout=q, stderr=q, start_new_session=True)
            Path(os.environ["FREEZE_CHILD"]).write_text(str(child.pid))
        print(json.dumps({{"type": "system", "subtype": "init", "session_id": "11111111-2222-4333-8444-555555555555"}} if name == "claude" else
                         {{"type": "thread.started", "thread_id": "0199-frozen"}}), flush=True)
        if hasattr(signal, "SIGSTOP"):
            os.kill(os.getpid(), signal.SIGSTOP)
        time.sleep(300)
sys.path.insert(0, {fakes!r})
sys.argv[0] = str(Path({fakes!r}) / {fake!r})
runpy.run_path(sys.argv[0], run_name="__main__")
'''


class Frozen(AdapterEnv):
    """Claude, Codex and Antigravity are set up; those named in FROZEN stand still."""
    fallback = "true"

    def setUp(self):
        super().setUp()
        self.env.pop("CCX_GEMINI_BIN")
        self.tmp2 = Path(tempfile.mkdtemp())
        self.env["FREEZE_LOG"] = str(self.tmp2)
        for name in ("claude", "codex", "antigravity"):
            f = self.tmp2 / f"{name}_frozen.py"
            f.write_text(FROZEN.format(name=name, fakes=str(FAKES), fake=f"fake_{name}.py"), encoding="utf-8")
            self.env[f"CCX_{name.upper()}_BIN"] = str(f)
        self.repo = self.tmp2 / "repo"
        self.repo.mkdir()
        for args in (["init", "-q"], ["config", "user.email", "t@example.invalid"], ["config", "user.name", "t"],
                     ["commit", "-q", "--allow-empty", "-m", "start"]):
            subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True)
        (self.hub / "ccx").mkdir(parents=True, exist_ok=True)
        self.settings()

    def settings(self, more="", stall=0.1):
        (self.hub / "ccx" / "tiers.toml").write_text(
            f"[defaults]\ntimeout_sec = 90\ncrash_fallback = {self.fallback}\n[run]\nstall_minutes = {stall}\n{more}" + "".join(
                f'[tiers.{t}]\nantigravity = {{ model = "gemini-x-high", effort = "default" }}\n' for t in ("T1", "T2", "T3", "T4")),
            encoding="utf-8")

    def job(self, *args, frozen="claude", **env):
        """(the answer, the record) of a write job that is Claude's first."""
        r = self.ccx("run", "--from", "user", "--to", "claude", "--tier", "T2", "--mode", "write", "--no-worktree", "--review", "off",
                     "--cwd", str(self.repo), *args, "write three files", env={"FROZEN": frozen, **env})
        self.assertTrue(r.stdout.strip().startswith("{"), r.stdout + r.stderr)
        out = json.loads(r.stdout)
        return out, self.rec(out["run_id"])

    def order(self):
        f = self.tmp2 / "order"
        return f.read_text().split() if f.exists() else []

    def went(self, rec):
        return [(a["agent"], a["kind"], bool(a.get("stalled"))) for a in rec["attempts"]]


class TestWholeRuns(Frozen):
    @pytest.mark.serial
    def test_the_next_ones_go_on_from_its_files_each_once_and_it_stays_one_job(self):
        out, rec = self.job("--max-usd", "5", frozen="claude,codex")
        self.assertEqual(self.went(rec), [("claude", "timeout", True), ("codex", "timeout", True), ("antigravity", "ok", False)], rec.get("takeover"))
        self.assertTrue(out["ok"])
        self.assertEqual(self.order(), ["claude", "codex", "antigravity"])
        self.assertNotIn("stalled", rec)                                 # the job is done; who was stuck is in its attempts
        self.assertEqual((rec["takeover"]["from"], rec["takeover"]["to"], rec["takeover"]["stalled"]), ("codex", "antigravity", True))
        self.assertEqual(out["went_through"], ["claude (stuck without output)", "codex (stuck without output)", "antigravity"])
        self.assertIn("claude (stuck without output)→codex (stuck without output)→antigravity", out["recap"])
        self.assertEqual(rec["max_usd_cap"], 5)
        prompt = self.calls()[-1]["prompt"]
        for words in ("write three files", "- one.txt", "stalled: no event from codex"):
            self.assertIn(words, prompt)
        self.assertEqual(mcp_jobs._path(rec, mcp_jobs._moved(rec)), "claude (stuck without output) -> codex (stuck without output) -> antigravity")

    @pytest.mark.serial
    def test_one_change_is_told_and_what_it_wrote_stays(self):
        out, rec = self.job()
        self.assertEqual(self.went(rec), [("claude", "timeout", True), ("codex", "ok", False)], rec.get("takeover"))
        self.assertEqual((self.repo / "one.txt").read_text(encoding="utf-8"), "written by claude")
        self.assertIn("claude was stuck without output, codex went on", out["recap"])
        self.assertIn("claude was stuck without output", leadview.who_changed(rec, "codex", rec["model"]))

    @pytest.mark.serial
    def test_only_this_agent_stays_with_it(self):
        out, rec = self.job("--no-fallback")
        self.assertEqual((self.order(), rec["kind"], rec["stalled"]), (["claude"], "timeout", True))
        self.assertIn("--no-fallback", rec["takeover"]["not_switched"])
        self.assertIn("ccx resume", out["hint"])

    @pytest.mark.serial
    @unittest.skipIf(os.name == "nt", "the Job Object ends it there")
    def test_nobody_goes_on_beside_a_program_that_the_stop_did_not_reach(self):
        f = self.tmp2 / "child"
        started = {}

        def end():
            for pid in noted(f):
                end_own(pid, started.get(pid))
                wait_for(lambda: not pid_alive(pid), 30)
        self.addCleanup(end)
        # also not the next rung of its own ladder, whoever may take over; with nothing held back no reason is given
        for cheap, fallback in ((False, "true"), (True, "false"), (False, "false")):
            with self.subTest(cheap_first=cheap, fallback=fallback):
                (self.tmp2 / "order").unlink(missing_ok=True)
                self.fallback = fallback
                self.settings("[dispatch]\ncheap_first = true\n" if cheap else "")
                out, rec = self.job(*(["--check", "python -m pytest -q", "--no-fallback"] if cheap else []), FREEZE_CHILD=str(f))
                self.assertEqual("dispatch" in rec, cheap)
                pid = int(f.read_text())
                started[pid] = proc_start(pid)
                self.assertTrue(pid_alive(pid), "ccx ended it")
                self.assertEqual((self.order(), rec["kind"], rec["stalled"]), (["claude"], "timeout", True))
                if not cheap and fallback == "false":
                    self.assertNotIn("takeover", rec)
                else:
                    self.assertRegex(rec["takeover"]["not_switched"], rf"\({pid}\) still runs and may edit the files")
                    self.assertRegex(out["recap"], rf"claude was stuck without output; nobody took over: .*\({pid}\) still runs")
                    self.assertEqual("--no-fallback" in rec["takeover"]["not_switched"], cheap)
                self.assertRegex(out["needs_lead"], rf"still running after its AI had ended.* {pid} \(")
                self.assertIn("ccx resume", out["hint"])
                end()

    @pytest.mark.serial
    def test_one_still_busy_when_its_time_is_up_is_not_replaced(self):
        self.settings(stall=0)
        with open(self.hub / "ccx" / "tiers.toml", encoding="utf-8") as f:
            text = f.read().replace("timeout_sec = 90", "timeout_sec = 5")
        (self.hub / "ccx" / "tiers.toml").write_text(text, encoding="utf-8")
        _, rec = self.job()
        self.assertEqual((self.order(), self.went(rec)), (["claude"], [("claude", "timeout", False)]))
        self.assertNotIn("takeover", rec)


class TestOnlyThoseNamed(Frozen):
    fallback = '["claude", "antigravity"]'          # as shipped

    @pytest.mark.serial
    def test_the_one_named_goes_on(self):
        _, rec = self.job()
        self.assertEqual(self.went(rec), [("claude", "timeout", True), ("antigravity", "ok", False)], rec.get("takeover"))


def silent(**kw):
    return Outcome(**{"ok": False, "kind": "timeout", "stalled": True, "exit_code": -9, **kw})


@pytest.mark.parametrize("oc,agent,way", [
    (silent(), "claude", "crash"), (silent(), "codex", None), (silent(stalled=False), "claude", None),
    (silent(result={"status": "blocked"}), "claude", None), (silent(kind="user_stopped"), "claude", None),
    (silent(kind="capacity"), "claude", None)])
def test_who_goes_on_after_silence(oc, agent, way):
    assert takeover_run.way_on({"defaults": {"crash_fallback": ["claude", "antigravity"]}}, agent, oc) == way
    assert takeover_run.way_on({"defaults": {"crash_fallback": False}}, agent, oc) is None
    assert takeover_run.way_on({"defaults": {"crash_fallback": True}}, agent, oc, ephemeral=True) is None


def not_over(oc, rec, *looks, cfg=None):
    """What it says when ccx's looks at what still runs give this, one after the other, the last one again and again."""
    looks = [*looks]
    with mock.patch("ccx.runners.left_others", return_value=[]), mock.patch.object(takeover_run, "WAIT_S", 0.6), \
            mock.patch("ccx.runners.still_at_work", side_effect=lambda run, *a, **kw: looks.pop(0) if len(looks) > 1 else looks[0]):
        return takeover_run.not_over(oc, (1, None, rec), cfg or {})


@pytest.mark.parametrize("job,at_work,says", [
    ("", [], None),
    ("ccx could not look at all programs it may have left running", [], "not certain that all of it has ended (ccx could not look at all"),
    ("", [(7, "node", "t")], "node (7) still runs and may edit the files"),
    ("", [(5, "node", "t")], None)])                                                 # the job went on beside that one before
def test_when_it_is_certain_that_nothing_of_it_is_at_work(job, at_work, says):
    rec = {"run_id": "r1", "attempts": [
        {"agent": "codex", "left_running": [{"pid": 5, "name": "node", "started": "t"}]},
        {"agent": "claude", "left_running": [{"pid": 7, "name": "node", "started": "t"}]}]}
    got = not_over(silent(tree_job=job), rec, (at_work, True))
    assert got is None if says is None else says in got


def test_a_look_that_was_cut_short_says_of_nobody_that_they_have_ended():
    rec, node = {"run_id": "r1", "attempts": [{"agent": "claude"}]}, [(7, "node", "t")]
    assert "node (7) still runs" in not_over(silent(), rec, (node, True), ([], False))
    assert "not certain that all of it has ended (ccx could not look at all" in not_over(silent(), rec, ([], False))
    assert not_over(silent(), rec, (node, True), ([], False), ([], True)) is None             # looked again, and it was gone


def test_what_it_was_told_of_by_the_stop_is_asked_for_again():
    rec = {"run_id": "r1", "attempts": [{"agent": "claude", "left_running": [{"pid": 7, "name": "node", "started": "t"}]}]}
    with mock.patch("ccx.runners.left_others", return_value=[]), mock.patch.object(takeover_run, "WAIT_S", 0), \
            mock.patch("ccx.runners.still_at_work", side_effect=lambda run, *a, told=(), **kw: (list(told), True)):
        assert "node (7)" in takeover_run.not_over(silent(), (1, None, rec), {})


@pytest.mark.skipif(os.name == "nt", reason="the Job Object there")
def test_a_look_before_the_stop_that_was_cut_short_leaves_it_in_doubt(tmp_path):
    from ccx import runners
    cli = tmp_path / "cli.py"
    cli.write_text("import time\nprint('{}', flush=True)\ntime.sleep(60)\n", encoding="utf-8")
    for whole in (True, False):
        with mock.patch.object(runners, "look_under", return_value=({}, whole, {})):
            oc = runners.execute("codex", runners.Invocation([sys.executable, str(cli)], "", tmp_path), 60, dict(os.environ), stall_sec=1)[0]
        assert oc.stalled and bool(oc.tree_job) is not whole, oc


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_a_command_it_ran_through_ccx_counts_too(tmp_path):
    """`ccx sum -- <tests>` in a session of its own; a list of what an agent left names no ccx."""
    (tmp_path / "ccx.py").write_text("import subprocess, sys\nsubprocess.run([sys.executable, '-c', 'import time; print(1, flush=True); time.sleep(60)'])\n",
                                     encoding="utf-8")
    p = subprocess.Popen([sys.executable, "ccx.py", "sum"], cwd=tmp_path, env={**os.environ, "CCX_PARENT_RUN": "r-sum"}, stdout=subprocess.PIPE,
                         start_new_session=True)
    ended = (None, None, {"run_id": "r-sum", "attempts": [{"agent": "claude"}]})
    try:
        p.stdout.readline()
        with mock.patch.object(takeover_run, "WAIT_S", 0):
            assert f"({p.pid})" in takeover_run.not_over(silent(), ended, {})
            assert takeover_run.still_running(*ended) == []
    finally:
        os.killpg(p.pid, 9)
        p.wait()
        p.stdout.close()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_what_a_ccx_of_its_started_is_known_from_before_the_stop(tmp_path):
    """Its environment does not say whose it is, and that ccx has ended: only the look before the stop had it."""
    from ccx import runners
    (tmp_path / "ccx.py").write_text(
        "import subprocess, sys\np = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], env={}, start_new_session=True,"
        " stdin=-3, stdout=-3, stderr=-3)\nopen('pid', 'w').write(str(p.pid))\np.wait()\n", encoding="utf-8")
    (tmp_path / "cli.py").write_text("import subprocess, sys\nprint('{}', flush=True)\nsubprocess.run([sys.executable, 'ccx.py', 'sum'])\n", encoding="utf-8")
    oc = runners.execute("codex", runners.Invocation([sys.executable, str(tmp_path / "cli.py")], "", tmp_path), 60,
                         {**os.environ, "CCX_PARENT_RUN": "r-under"}, stall_sec=3)[0]
    pid = int((tmp_path / "pid").read_text())
    try:
        assert (oc.stalled, oc.left_running, oc.tree_job, pid_alive(pid)) == (True, [], "", True)
        with mock.patch.object(takeover_run, "WAIT_S", 0):
            assert f"({pid})" in takeover_run.not_over(oc, (None, None, {"run_id": "r-under", "attempts": [{"agent": "claude"}]}), {})
    finally:
        os.kill(pid, 9)


def test_one_that_may_have_delegated_is_never_over_for_certain(monkeypatch):
    rec = {"run_id": "r1", "attempts": [{"agent": "claude"}]}
    for depth, deepest, sure in (("", 1, True), ("", 2, False), ("1", 2, True), ("1", 3, False)):      # how deep ccx is itself, how deep it may go
        monkeypatch.setenv("CCX_DEPTH", depth)
        said = not_over(silent(), rec, ([], True), cfg={"defaults": {"max_depth": deepest}})
        assert said is None if sure else "it may have delegated part of the job" in said


def test_the_list_of_moves_has_words_for_it():
    for lang in ("zh", "en"):
        words = json.loads((Path(apijobs.__file__).parent / "ui_static" / "strings.json").read_text(encoding="utf-8"))[lang]
        assert not {f"api_left_{x}" for x in takeover_run.LEFT} - set(words)


if __name__ == "__main__":
    unittest.main()
