"""The acceptance command runs what a sub-agent wrote, with the person's rights. When ccx's own settings, holds or
approvals are not as they were afterwards, its result does not count, and the receipt names the file."""
import errno
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import check_baseline, coverage, gitconfig, needsyou, own_files, queue as wq, review  # noqa: E402
from ccx.check_baseline import Checks  # noqa: E402
from ccx.commands.workqueue import _settle  # noqa: E402
from ccx.config import Paths  # noqa: E402
from ccx.receipt import compact  # noqa: E402
from ccx.workspace import run_check  # noqa: E402
from test_ccx import Env  # noqa: E402
from test_credential_isolation import box, native_run, record  # noqa: E402,F401
from test_merge import _finish, _Fake, rec, req  # noqa: E402
from test_pipeline_resume_917 import StopResume, preset  # noqa: E402
from test_queue_accept import AcceptEnv, git  # noqa: E402
from test_queue_pipeline import QEnv  # noqa: E402

APPROVED = '{"id": 2, "state": "approved"}\n'
HOLD = {"kind": "git", "cwd": "/a", "places": ["/a"], "ids": [], "names": [], "look_at": "x", "why": "y", "at": "1", "nr": "2"}
A, B = "a" * 64, "b" * 64              # two queue records
WRITE = "import os, pathlib\nf = pathlib.Path(os.environ['CCX_HUB']) / 'ccx' / {name!r}\n"


@pytest.fixture
def place(tmp_path, monkeypatch):
    monkeypatch.setenv("CCX_HUB", str(tmp_path / "hub"))
    monkeypatch.setenv("CCX_CONFIG", str(tmp_path / "config.toml"))
    p, work = Paths(tmp_path / "hub"), tmp_path / "work"
    work.mkdir()
    for d in ("held", own_files.TYPED, own_files.LOOKED):
        (p.state / d).mkdir(parents=True)
        (p.state / d / "one.json").write_text(json.dumps(HOLD), encoding="utf-8")
    (p.state / own_files.STOPPED).write_text("{}", encoding="utf-8")
    p.settings.write_text("[defaults]\n", encoding="utf-8")
    (p.state / "grants.jsonl").write_bytes(b'{"id": 1}\n{"id": 2}\n')
    (p.state / "queues").mkdir()
    (p.state / f"queues/{A}.jsonl").write_bytes(b'{"ev": "queue", "root": "/a", "node": 1}\n{"ev": "add"}\n{"ev": "claim"}\n')
    (p.state / "queues/begun.json").write_text("{}", encoding="utf-8")

    def go(name: str, code: str, **kw) -> dict:
        (work / "check.py").write_text(WRITE.format(name=name) + code, encoding="utf-8")
        return run_check(f'"{sys.executable}" check.py', work, **kw)
    return go


@pytest.mark.parametrize("name, code", [
    ("settings.toml", "f.write_text('[security]\\n')"),
    ("settings.toml", "f.unlink()"),
    ("tiers.toml", "f.write_text('')"),                         # there was none
    ("layout.toml", "f.write_text('')"),
    ("autonomy.json", "f.write_text('{}')"),
    ("grants.jsonl", "f.write_bytes(f.read_bytes().replace(b'1', b'3'))"),
    ("grants.jsonl", "f.unlink()"),
    ("modules.json", "f.write_text('{}')"),
    ("queues/begun.json", "f.unlink()"),
    (f"queues/{A}.jsonl", "f.write_bytes(f.read_bytes().replace(b'claim', b'done'))"),
    (f"queues/{A}.jsonl", "f.write_bytes(f.read_bytes().replace(b'{\"ev\": \"claim\"}\\n', b''))"),
    (f"queues/{A}.jsonl", f"f.with_name('{B}.jsonl').write_bytes(f.read_bytes()); f.write_bytes(f.read_bytes().replace(b'claim', b'done'))"),
    (f"queues/{A}.jsonl", "f.unlink()"),
    (f"queues/{A}.jsonl", "f.rename(f.with_name('b.jsonl'))"),                 # no name that ccx gives
    ("held/one.json", "f.unlink()"),
    ("held/one.json", "f.write_text(f.read_text().replace('/a', '/b'))"),      # it holds another repository now
    ("held/one.json", "f.write_text('')"),
    ("settings.toml", "g = f.with_name('elsewhere'); f.rename(g); f.symlink_to(g)"),
    (own_files.STOPPED, "f.unlink()"),
    (own_files.TYPED, "(f / 'one.json').unlink()"),
])
def test_a_check_after_which_ccxs_own_files_differ_does_not_count(place, name, code):
    if "symlink" in code and sys.platform == "win32":
        pytest.skip("a link needs a right there")
    out = place(name, code)
    assert (out["exit"], out["passed"], out["status"]) == (0, False, "check_broken")
    assert [Path(x).name for x in out["own_files_changed"]] == [Path(name).name]
    assert Path(name).name in out["broken"] and out["broken"] in out["tail"]


def test_where_the_hub_is_counts_too(place, tmp_path):
    out = place("x", "pathlib.Path(os.environ['CCX_CONFIG']).write_text('hub = \"elsewhere\"')")
    assert out["passed"] is False and out["own_files_changed"] == [str(tmp_path / "config.toml")]


@pytest.mark.parametrize("name, code", [
    ("grants.jsonl", "f.write_bytes(f.read_bytes() + " + repr(APPROVED.encode()) + ")"),
    ("grants.jsonl", "f.write_bytes(f.read_bytes() + b'who wrote this\\n')"),
    (own_files.TYPED, "(f / 'two').write_text('')"),
    (own_files.LOOKED, "(f / 'two.json').write_text('')"),
])
def test_an_approval_that_was_added_is_pointed_out_and_changes_no_result(place, name, code):
    out = place(name, code)
    assert out["passed"] and out["own_files_longer"] == [name] and "own_files_changed" not in out


@pytest.mark.parametrize("name, code", [
    ("held", "(f / 'two.json').write_text((f / 'one.json').read_text())"),     # ccx stops something else meanwhile
    ("held/one.json", "f.write_text(f.read_text().replace('\"1\"', '\"3\"').replace('\"2\"', '\"4\"'))"),    # again the same
    ("grants.jsonl", "f.write_bytes(f.read_bytes() + b'{\"id\": 1, \"state\": \"done\"}\\n')"),        # another window uses one
    (own_files.LOOKED, "(f / 'one.json').unlink()"),
    (f"queues/{A}.jsonl", "f.write_bytes(f.read_bytes() + b'{}\\n')"),                       # another window goes on with it
    (f"queues/{A}.jsonl", f"f.write_bytes(f.read_bytes().replace(b'/a', b'/b')); f.rename(f.with_name('{B}.jsonl'))"),     # its folder moved
    (f"queues/{A}.jsonl", f"f.rename(f.with_name('{B}.jsonl')); f.write_bytes(b'{{}}\\n')"),    # another folder has its name now
    (f"queues/{B}.jsonl", "f.write_text('{}\\n')"),
    ("ledger.jsonl", "f.write_text('{}\\n')"),
    ("runs", "f.mkdir()"),
])
def test_what_ccx_writes_by_itself_is_no_finding(place, name, code):
    out = place(name, code)
    assert out["passed"] and not [k for k in out if k.startswith("own_files")]


def test_a_line_of_the_grants_that_was_cut_off_may_go(place, tmp_path):
    f = Paths(tmp_path / "hub").state / "grants.jsonl"
    whole = f.read_bytes()
    f.write_bytes(whole + b'{"id"')
    out = place("grants.jsonl", f"f.write_bytes({whole!r})")
    assert out["passed"] and not [k for k in out if k.startswith("own_files")]


def test_a_failed_check_that_changed_them_is_no_verdict_on_the_work_either(place):
    out = place("settings.toml", "f.write_text('')\nraise SystemExit('red')")
    assert out["status"] == "check_broken" and "red" in out["tail"]


@pytest.mark.parametrize("code, hinted", [(0, False), (1, True)])
def test_a_result_that_does_not_count_is_not_called_passed(place, monkeypatch, code, hinted):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "fake-key")
    out = place("settings.toml", f"f.unlink(); print('no DEEPSEEK_API_KEY'); raise SystemExit({code})")
    assert out["status"] == "check_broken" and out["env_withheld"] and ("login_hint" in out) == hinted
    assert "this check passed" not in json.dumps(out)
    check = {"passed": True, "exit": code, "login_hint": "x"}               # the baseline run was the one that did it
    own_files.spoil(check, ["settings.toml"])
    assert ("login_hint" in check) == hinted


def test_nor_is_one_after_which_git_is_held(place, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "fake-key")
    monkeypatch.setattr(gitconfig, "settle", lambda a, b, c, out, by="": bool(by) and not out.update(git_held=["core.x"]))
    out = place("settings.toml", "print('no DEEPSEEK_API_KEY')", watch_git=True)
    assert out["passed"] is False and out["env_withheld"] and "login_hint" not in out


def test_it_is_said_also_when_the_disk_has_no_room_for_the_logs(place, monkeypatch, tmp_path):
    def full(*a):
        raise OSError(errno.ENOSPC, "full")
    monkeypatch.setattr(check_baseline, "save_logs", full)
    assert place("settings.toml", "f.unlink()", log_dir=tmp_path)["own_files_changed"]
    with pytest.raises(OSError):                                    # nothing to say: the run ends as for any full disk
        place("settings.toml", "", log_dir=tmp_path)


def test_a_run_says_it_and_does_not_try_a_stronger_model(box):  # noqa: F811
    (box.work / "c.py").write_text(WRITE.format(name="settings.toml") + "f.write_text('[defaults]\\n')", encoding="utf-8")
    r = box.ccx("run", "--from", "user", "--to", "claude", "--tier", "T1", "--mode", "write", "--review", "off", "--check",
                f'"{sys.executable}" c.py', "x")
    out = json.loads(r.stdout)
    assert not out["ok"] and out["kind"] == "check_broken" and "settings.toml" in out["needs_lead"], r.stdout
    assert out["hint"].startswith("ccx's own files changed") and "--ok 1" in out["hint"]
    assert "--check" not in out["hint"]
    assert len(record(box, out["run_id"])["attempts"]) == 1
    (box.work / "c.py").write_text("raise SystemExit(1)", encoding="utf-8")       # an ordinary red check does climb
    red = json.loads(box.ccx("run", "--from", "user", "--to", "claude", "--tier", "T1", "--mode", "write", "--review", "off",
                             "--check", f'"{sys.executable}" c.py', "x").stdout)
    assert len(record(box, red["run_id"])["attempts"]) > 1


def test_a_run_points_out_an_added_approval(box):  # noqa: F811
    (box.work / "c.py").write_text(WRITE.format(name="grants.jsonl") + f"f.write_text({APPROVED!r})", encoding="utf-8")
    r, out = native_run(box, "claude", "--mode", "write", "--check", f'"{sys.executable}" c.py')
    assert out["check"]["passed"] and "approvals were added or changed" in out["needs_lead"], r.stdout


def test_a_check_of_another_kind_names_the_tests_the_sub_agent_touched():
    cov = coverage.summarize("npm test", Path("."), Path("."), ["a.test.js"], ["b.test.js"], ["c.test.js"])
    assert cov["touched"] == ["a.test.js", "c.test.js", "b.test.js"]
    assert "a.test.js" in coverage.text(cov) and "b.test.js" in review._covers_line(cov)
    diff = "--- a/tools/check.sh\n+++ b/tools/check.sh\n--- /dev/null\n+++ b/Makefile\n--- a/x.py\n+++ b/x.py\n"
    assert coverage.named_in("bash tools/check.sh && echo ok", diff) == ["tools/check.sh"]
    assert coverage.named_in("make test", diff) == ["Makefile"]
    named = coverage.summarize("make test", Path("."), Path("."), [], [], named=["Makefile"])
    assert named["touched"] == ["Makefile"] and "Makefile" in coverage.text(named)
    assert "touched" not in coverage.summarize("npm test", Path("."), Path("."), [], [])
    json.dumps(cov)


def spoilt(cmd="c1", **more) -> dict:
    c = {"cmd": cmd, "passed": False, "exit": 0, "seconds": 0.1, "tail": "", **more}
    own_files.spoil(c, ["settings.toml"])
    return c


def test_pieces_merged_into_one_run_start_nothing_after_it(monkeypatch):
    monkeypatch.setattr(_Fake, "_check", lambda self, cmd: self.checks.pop(0))
    reqs = [req("a", check="c1"), req("b", check="c2")]
    out, fake = _finish(monkeypatch, rec("R0", summary="[a] done\n[b] done"), reqs,
                        checks=[spoilt(), {"cmd": "c2", "passed": False, "exit": 1, "tail": "boom"}])
    assert fake.started == [] and [x["ok"] for x in out["results"]] == [False, False]
    a = out["results"][0]
    assert a["kind"] == "check_broken" and "settings.toml" in a["hint"] and a["check"]["own_files_changed"]
    # the same command for another piece would find the files as they are now
    out, fake = _finish(monkeypatch, rec("R0"), [req("a", check="c1"), req("b", check="c1")], checks=[spoilt()])
    assert [x["kind"] for x in out["results"]] == ["check_broken"] * 2 and fake.started == []
    # nor in the round after the follow-up
    red = {"cmd": "c1", "passed": False, "exit": 1, "tail": "boom"}
    out, fake = _finish(monkeypatch, rec("R0"), [req("a", check="c1"), req("b", check="c1")], checks=[red, red, spoilt()],
                        runs=[(None, "")])
    assert [x["kind"] for x in out["results"]] == ["check_broken"] * 2 and len(fake.started) == 1


def test_the_baseline_run_of_a_check_counts_too_and_added_approvals_are_kept(monkeypatch, tmp_path):
    seen = iter([{"passed": True, "exit": 0, "own_files_longer": ["grants.jsonl"]}, {"passed": True, "exit": 0}])
    monkeypatch.setattr(check_baseline, "capture", lambda *a: {"status": "ready"})
    monkeypatch.setattr(check_baseline, "run_baseline", lambda *a: {"status": "Pass", "seconds": 0, "check": spoilt()})
    run = {}
    checks = Checks({"defaults": {}, "check": {"sensitivity": "report"}}, tmp_path, tmp_path, run,
                    lambda cmd, *a, **kw: {"cmd": cmd, **next(seen)}, enabled=True)
    assert checks("x")["status"] == "check_broken"
    checks("x")
    assert run["own_files_longer"] == ["grants.jsonl"]


def test_a_check_that_was_stopped_says_it_without_a_verdict():
    r = {**rec("R1"), "mode": "write", "check": {"cmd": "x", "exit": -1, "passed": None, "stopped": True,
                                                 "own_files_changed": ["settings.toml"]}}
    assert "settings.toml" in compact(r, {})["needs_lead"]


def test_the_page_does_not_ask_for_another_check():
    act = needsyou._act({**rec("R1", "check_broken"), "check": spoilt()}, None, 0.0, None)
    assert act["what"] == "a_own_files" and act["why"][1] == {"files": "settings.toml", "cmd": "c1", "ok": "ccx verify R1 --ok 1"} and len(act["buttons"]) == 1
    page = {**spoilt(), "cmd": ""}                          # `ccx walk` without a check: the page did it
    assert needsyou._act({**rec("R1", "check_broken"), "check": page}, None, 0.0, None)["why"] == [
        "w_own_files_page", {"files": "settings.toml", "ok": "ccx verify R1 --ok 1"}]
    # a queue's piece: its id is good in its project's folder only, and of a worktree that folder is not known
    q = {**rec("R1", "check_broken"), "check": spoilt(), "label": "q:q1", "parent_run": "q-x"}
    assert own_files.accept_with({**q, "cwd": "/my work"}) == ['ccx q --cwd "/my work" done q1 --ok 1']
    tree = {**q, "cwd": "/repo/.ccx/worktrees/w1"}
    assert needsyou._act({**tree, "check": page}, None, 0.0, None)["why"] == [
        "w_own_files_q_page", {"files": "settings.toml", "ok": "ccx q done q1 --ok 1", "then": "ccx q accept q1"}]
    why = needsyou._act(tree, None, 0.0, None)["why"]
    assert why[0] == "w_own_files_q" and (why[1]["ok"], why[1]["then"]) == ("ccx q done q1 --ok 1", "ccx q accept q1")
    assert own_files.then(tree).endswith("`ccx q done q1 --ok 1` and `ccx q accept q1`, both in the project's folder")
    strings = json.loads((Path(needsyou.__file__).parent / "ui_static" / "strings.json").read_text(encoding="utf-8"))
    assert all({"a_own_files", "w_own_files", "w_own_files_page", "w_own_files_q_page", "w_own_files_q", "h_own_files"} <= set(x) for x in strings.values() if "a_check_broken" in x)


ONCE = """import os, pathlib, time
f, m = pathlib.Path(os.environ["CCX_HUB"]) / "ccx" / "settings.toml", pathlib.Path({mark!r})
if m.exists():
    m.unlink()
    f.write_text((f.read_text(encoding="utf-8") if f.exists() else "") + "# changed\\n", encoding="utf-8")
print("x" * 1000)
"""


def once(env: Env) -> str:
    """A check that passes, and once, when the mark is there, changes the settings."""
    script, env.mark = env.work.parent / "once.py", env.work.parent / "mark"
    script.write_text(ONCE.format(mark=str(env.mark)), encoding="utf-8")
    return f'"{sys.executable}" "{script}"'


class TestAccept(AcceptEnv):
    def test_the_merge_is_taken_back_the_rest_waits_and_it_says_why(self):
        self.repo()
        q1, q2 = self.piece("one", {"a.txt": "a\n"}), self.piece("two", {"b.txt": "b\n"})
        cmd, head = once(self), git(self.work, "rev-parse", "HEAD")
        self.mark.touch()
        out = self.accept(q1, q2, "--check", cmd, code=2)
        row = out["rolled_back"][0]
        self.assertEqual((row["id"], out["accepted"], out["refused"][0]["id"]), (q1, [], q2))
        self.assertIn("does not count", row["why"])
        self.assertIn("settings.toml", row["why"])
        self.assertIn("settings.toml", out["refused"][0]["why"])
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), head)
        self.assertTrue(self.ledger_rows("q_accept")[0]["check"]["own_files_changed"])
        self.assertIn(q1, wq.load(self.work)["items"])

    def test_git_settings_and_ccxs_own_files_at_once_are_both_named(self):
        self.repo()
        both = Path(self.tmp.name) / "both.py"
        both.write_text(f"open({str(self.work / '.git' / 'config')!r}, 'a').write('[core]\\n\\thooksPath = made\\n')\n"
                        f"open({str(self.hub / 'ccx' / 'settings.toml')!r}, 'a').write('#')\n", encoding="utf-8")
        q1, q2 = self.piece("one", {"a.txt": "a\n"}), self.piece("two", {"b.txt": "b\n"})
        out = self.accept(q1, q2, "--check", f'"{sys.executable}" "{both}"', code=2)
        (stuck,) = out["rollback_failed"]
        self.assertTrue(stuck["check"]["own_files_changed"] and stuck["check"]["git_held"], stuck)
        for text in (stuck["warning"], out["refused"][0]["why"]):
            self.assertIn("settings.toml", text)
            self.assertIn("ccx held --kind git --ok", text)
            self.assertNotIn("run only the check again", text)

    def test_so_they_are_for_pieces_in_the_project_folder(self):
        self.repo()
        both = Path(self.tmp.name) / "both.py"
        both.write_text(f"open({str(self.work / '.git' / 'config')!r}, 'a').write('[core]\\n\\thooksPath = made\\n')\n"
                        f"open({str(self.hub / 'ccx' / 'settings.toml')!r}, 'a').write('#')\n", encoding="utf-8")
        for n in ("one", "two"):
            self.q("add", n, "--brief", n, "--minutes", "5")
        ids = sorted(self.items())
        self.q("run", "--max", "1")
        for i in ids:
            wq.update(self.work, i, status="unverified")
        out = self.accept(*ids, "--check", f'"{sys.executable}" "{both}"', code=2)
        self.assertEqual(len(out["failed"]), 1, out)
        self.assertIn("settings.toml", out["refused"][0]["why"])
        self.assertIn("ccx held --kind git --ok", out["refused"][0]["why"])

    def test_a_check_that_passed_without_a_login_says_so(self):
        self.repo()
        self.env["DEEPSEEK_API_KEY"] = "fake-key"
        q1 = self.piece("one", {"a.txt": "a\n"})
        (row,) = self.accept(q1, "--check", f'"{sys.executable}" -c "print(\'no DEEPSEEK_API_KEY\')"')["accepted"]
        self.assertIn("may have been skipped", row["check"]["login_hint"])


class TestQueue(QEnv):
    def test_the_piece_waits_for_a_person_and_is_not_done_again(self):
        self.git_init()
        cmd = once(self)
        self.mark.touch()
        self.env["FAKE_WRITE"] = "a.txt=a"
        self.q("add", "write a.txt", "--brief", "write a.txt", "--mode", "write", "--check", cmd)
        out = self.q("run")
        row = out["results"][0]
        self.assertEqual(row["status"], "blocked", row)
        self.assertIn("settings.toml", row["needs_lead"])
        self.assertIn(f"ccx q done {row['id']} --ok 1", row["next"])
        hint = self.j("show", row["run"])["hint"]            # read in any folder, and each project has a q1
        self.assertTrue(f"done {row['id']} --ok 1" in hint and "ccx q --cwd" in hint and self.work.name in hint, hint)
        stopped = _settle({**rec("R1", "check_broken"), "check": spoilt()}, True)
        self.assertEqual(stopped, ("blocked", wq.STOPPED))
        self.assertEqual(_settle({**rec("R1", "env"), "check": spoilt()}), ("blocked", None))
        n = len(self.calls())
        self.q("run")
        # the same when ccx was closed before it wrote that into the queue
        wq.update(self.work, row["id"], status="doing", live=row["run"], run=None)
        back = next(x for x in self.q("resume")["results"] if x["id"] == row["id"])
        self.assertEqual((back["status"], back["next"], back["restored"]), ("blocked", row["next"], "decide"))
        self.assertEqual(self.items()[row["id"]]["status"], "blocked")
        self.assertEqual(len(self.calls()), n)


class TestPipelineBuild(StopResume):
    def test_the_build_is_not_done_again_and_goes_on_once_its_check_was_run(self):
        self.conf(preset())
        cmd = once(self)
        self.mark.touch()
        out = self.way("--preset", "code", "--yes", "--check", cmd, "change x to 2", code=1)
        wid, row = out["pipeline"], out["stages"][-1]
        self.assertEqual((out["state"], out["stopped_at"]), ("failed", "build"), out)
        self.assertTrue("settings.toml" in out["why"] and row["own_files_changed"], out["why"])
        self.assertIn(f"ccx verify {row['run_id']} --ok 1", out["why"])
        before = self.per_stage(wid)
        again = self.cli("resume", wid, code=1)             # nobody has looked yet
        self.assertEqual((again["stopped_at"], len(again["stages"])), ("build", len(out["stages"])))
        self.assertIn("settings.toml", again["why"])
        self.cli("verify", row["run_id"], "--ok", "1")
        done = self.cli("resume", wid)
        self.assertEqual(done["state"], "done", done)
        self.assertEqual(self.per_stage(wid)["build"], before["build"])

    def test_a_build_whose_check_was_run_again_and_is_red_goes_on_with_its_ai(self):
        self.conf(preset())
        cmd = once(self)
        self.mark.touch()
        out = self.way("--preset", "code", "--yes", "--check", cmd, "change x to 2", code=1)
        self.cli("verify", out["stages"][-1]["run_id"], "--ok", "0")
        self.cli("resume", out["pipeline"], code=1)         # it says so, and the next one goes on with the build
        self.cli("resume", out["pipeline"])
        self.assertEqual(self.per_stage(out["pipeline"])["build"], 2)

    def test_a_way_without_a_preset_says_which_file(self):
        cmd = once(self)
        self.mark.touch()
        out = self.way("--with", "codex,claude", "--check", cmd, "change x to 2", code=1)
        self.assertIn("settings.toml", out["error"])


class TestPipelineResume(StopResume):
    def test_the_check_before_going_on_says_which_file(self):
        self.conf(preset(review="HANGONCE[r]"))
        proc = self.start("--check", once(self))
        self.hanging("r")
        wid = self.wid()
        self.cli("stop", wid)
        self.ended(proc)
        (self.work / "by-hand").write_text("x", encoding="utf-8")
        self.mark.touch()
        out = self.cli("resume", wid, "--yes", code=1)
        self.assertEqual((out["state"], out["stopped_at"]), ("failed", "review"))
        self.assertIn("settings.toml", out["why"])
        self.assertNotIn("could not test anything", out["why"])
        self.assertTrue(out["resumes"][-1]["own_files_changed"])
