"""Before an AI changes files in a project for the first time the person is asked, once (ccx/firstchange.py), whichever way the
job starts. Fake AIs and a fake Windows Hello; the other tests take that yes for given (conftest.py, tests/agreed/)."""
import contextlib
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

from ccx import cli, delegate, firstchange, holds, ledger, onlyperson, personcheck, queue, waiting
from ccx.api import Caller
from ccx.commands import ui, workqueue
from ccx.config import Paths, paths
from ccx.delegate import Request
from test_adapters import FAKES, AdapterEnv
from test_api_starts import Calls
from test_mcp_jobs import JobsEnv

NEEDED = firstchange.needed                 # before conftest answers for the person
LINE = "ccx held .* --kind first --ok"
WRITE = ("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "write", "--review", "off", "add a line to it")


@pytest.fixture(autouse=True)
def asked(monkeypatch):
    monkeypatch.setattr(firstchange, "needed", NEEDED)
    monkeypatch.delenv("PYTHONPATH", raising=False)
    monkeypatch.setattr(personcheck, "_passed", [])


@pytest.fixture
def root(tmp_path, monkeypatch):
    folder = tmp_path / "my example"
    folder.mkdir()
    monkeypatch.chdir(folder)
    return folder.resolve()


def git(folder, *argv):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *argv], cwd=folder, check=True, capture_output=True)


def repo(folder):
    folder.mkdir(parents=True, exist_ok=True)
    git(folder, "init", "-q")
    git(folder, "commit", "-q", "--allow-empty", "-m", "start")
    return folder.resolve()


@pytest.fixture
def sits(monkeypatch):
    """Somebody sits at the terminal and types this."""
    for name in ("ccx.commands.held.a_person", "ccx.lead.a_person"):            # in this order: the first may only now be loaded
        monkeypatch.setattr(name, lambda: True)
    return lambda text: monkeypatch.setattr(sys, "stdin", io.StringIO(text))


def window(monkeypatch, answer, why=""):
    seen = []
    monkeypatch.setattr(personcheck, "check", lambda what, argv, folder: seen.append((what, argv, folder)) or (answer, why))
    return seen


# -- what a yes is for

def test_a_yes_holds_for_the_repository_with_its_folders_and_worktrees_and_for_no_other(root, tmp_path):
    one, two = repo(root / "one"), repo(root / "two")
    (one / "deep").mkdir()
    git(one, "worktree", "add", "-q", str(tmp_path / "copy"))
    assert all(firstchange.needed(x) for x in (one, one / "deep", tmp_path / "copy", two))
    firstchange.agree(tmp_path / "copy")
    assert [firstchange.needed(x) for x in (one, one / "deep", tmp_path / "copy", two)] == [False, False, False, True]


def test_outside_git_it_holds_below_the_folder_and_after_it_became_a_repository(root):
    (root / "a" / "b").mkdir(parents=True)
    firstchange.agree(root / "a")
    assert not firstchange.needed(root / "a" / "b") and firstchange.needed(root)
    repo(root / "a")
    assert not firstchange.needed(root / "a")
    assert firstchange.needed(repo(root / "a" / "b" / "other"))         # a project of its own


def test_projects_in_use_before_are_not_asked_about_and_only_looked_for_once(root):
    p, used, read, late = paths(), repo(root / "used"), repo(root / "read"), repo(root / "late")
    p.ledger.parent.mkdir(parents=True, exist_ok=True)

    def ran(folder, mode):
        with p.ledger.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"run_id": folder.name, "ts": "2026-12-01T00:00:00", "cwd": str(folder), "mode": mode, "ok": True}) + "\n")
    ran(used, "write"), ran(read, "read"), ran(root / "gone", "write")
    assert [firstchange.needed(x) for x in (used, read, late, root)] == [False, True, True, True]
    ran(late, "write")
    assert firstchange.needed(late)


def test_a_folder_nobody_may_look_into_keeps_no_other_from_counting(root, monkeypatch):
    p, used = paths(), [repo(root / x) for x in ("one", "shut", "two")]
    p.ledger.parent.mkdir(parents=True, exist_ok=True)
    p.ledger.write_text("".join(json.dumps({"run_id": x.name, "ts": "2026-12-01T00:00:00", "cwd": str(x), "mode": "write", "ok": True}) + "\n"
                                for x in used), encoding="utf-8")
    look = Path.is_dir

    def is_dir(self, **k):
        if self.name == "shut":
            raise PermissionError(13, "Access is denied", str(self))
        return look(self, **k)
    monkeypatch.setattr(Path, "is_dir", is_dir)
    assert not firstchange.needed(used[0]) and not firstchange.needed(used[2])
    assert (firstchange._yes() / firstchange.SINCE).is_file()


def test_a_yes_for_the_home_folder_is_for_that_folder_alone(root, monkeypatch):
    home, work = root / "home", root / "home" / "work"
    (work / "deep").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: home)
    firstchange.agree(home)
    assert not firstchange.needed(home) and firstchange.needed(work) and not firstchange.below(home)
    assert firstchange._wide(Path(str(home).upper()))       # a disk may take that for the same folder
    firstchange.agree(root)                                 # what the home folder is in
    assert firstchange.needed(work)
    assert "and the folders below it" in firstchange.stop(work) and "folders below" not in firstchange.stop(home)
    firstchange.settle(work)
    assert not firstchange.needed(work / "deep")
    assert not firstchange.below(repo(root / "one"))


def test_a_yes_takes_what_waited_for_the_same_project_off_the_list(root, tmp_path):
    one, other = repo(root / "one"), repo(root / "other")
    git(one, "worktree", "add", "-q", str(tmp_path / "copy"))
    (root / "notes" / "deep").mkdir(parents=True)
    for x in (one, tmp_path / "copy", other, root / "notes" / "deep"):
        firstchange.stop(x)
    firstchange.settle(tmp_path / "copy")
    firstchange.settle(root / "notes")
    assert [h["cwd"] for h in holds.holds("first")] == [str(other)]


# -- at the bottom, whatever led there

@pytest.mark.parametrize("more", [{}, {"label": "q:q1"}, {"label": "review:r1"}, {"no_copy": True}])
def test_no_job_starts_before_the_yes_and_reading_needs_none(root, monkeypatch, more):
    monkeypatch.setenv("CCX_CODEX_BIN", str(FAKES / "fake_codex.py"))
    with pytest.raises(holds.Held, match=LINE) as e:
        delegate.run(Request(to="codex", brief="x", mode="write", cwd=root, **more), paths())
    assert firstchange.about(str(e.value)) and list(ledger.record_files(paths())) == []
    firstchange.free(root, "read")
    firstchange.settle(root)
    firstchange.free(root, "write")
    assert not holds.holds("first")


def test_what_waits_is_listed_with_its_line_and_gone_after_three_days(root, monkeypatch):
    for _ in range(2):
        assert firstchange.about(firstchange.stop(root))
    (row,), lost = waiting.asks(paths())
    assert (row["kind"], row["need"], row["cmd"], lost) == ("held", "held_first", firstchange.line(root), 0)
    later = time.time() + firstchange.DAYS * 86400 + 60
    monkeypatch.setattr(time, "time", lambda: later)
    assert waiting.asks(paths())[0] == [] and firstchange.needed(root)


# -- at a terminal

@pytest.mark.parametrize("word, yes", [("y\n", True), ("yes\n", True), ("n\n", False), ("\n", False), ("\n", False)])
def test_whoever_sits_at_the_terminal_is_asked_once(root, sits, capsys, word, yes):
    sits(word)
    if yes:
        onlyperson.first_change(root)
        assert root.name in capsys.readouterr().err
        sits("")
        onlyperson.first_change(root)
    else:
        with pytest.raises(holds.Held, match="did not agree"):
            onlyperson.first_change(root)
    assert firstchange.needed(root) is not yes


def test_an_ai_in_the_lead_cannot_say_it(root, monkeypatch):
    monkeypatch.setenv("CCX_LEAD", "claude")
    monkeypatch.setattr(sys, "stdin", io.StringIO("y\n"))
    with pytest.raises(holds.Held, match=LINE):
        onlyperson.first_change(root)
    assert cli.main(["held", str(root), "--kind", "first", "--ok"]) != 0
    assert firstchange.needed(root)


@pytest.mark.parametrize("answer, yes", [("ok", True), ("no", False), ("unavailable", False)])
@pytest.mark.parametrize("leads", ["claude", "user"])
def test_where_windows_hello_is_on_its_window_asks_whoever_typed(root, sits, monkeypatch, answer, yes, leads):
    if leads == "claude":
        monkeypatch.setenv("CCX_LEAD", "claude")
        monkeypatch.setattr("ccx.lead.a_person", lambda: False)
    sits("y\n")
    seen = window(monkeypatch, answer, "why not")
    if yes:
        onlyperson.first_change(root)
    else:
        with pytest.raises(holds.Held, match="why not"):
            onlyperson.first_change(root)
    assert firstchange.needed(root) is not yes and [x[0] for x in seen] == ["write"]
    assert seen[0][1] == ["held", str(root), "--kind", "first", "--ok"]


def test_from_inside_a_job_no_window_opens(root, monkeypatch):
    seen = window(monkeypatch, "ok")
    monkeypatch.setattr("ccx.lead.a_person", lambda: False)
    monkeypatch.setattr("ccx.nested.inside_job", lambda *a, **k: "this runs inside a job")
    with pytest.raises(holds.Held, match=LINE):
        onlyperson.first_change(root)
    assert seen == [] and firstchange.needed(root)


def test_where_no_answer_can_be_read_it_waits_with_the_line(root, sits):
    """NUL on Windows says that it is a terminal."""
    sits("")
    with pytest.raises(holds.Held, match="--kind first --ok"):
        onlyperson.first_change(root)
    assert firstchange.needed(root) and len(holds.holds("first")) == 1
    assert cli.main(["held", str(root), "--kind", "first", "--ok"]) == 2 and firstchange.needed(root)


# -- `ccx held`

def test_the_line_it_names_is_the_yes(root, sits, capsys):
    firstchange.stop(root)
    sits("n\n")
    assert cli.main(["held", str(root), "--kind", "first", "--ok"]) == 2 and firstchange.needed(root)
    sits("y\n")
    assert cli.main(["held", str(root), "--kind", "first", "--ok"]) == 0
    assert not firstchange.needed(root) and not holds.holds("first")
    assert root.name in capsys.readouterr().out


def test_a_yes_to_other_things_is_not_this_one(root, sits, capsys):
    firstchange.stop(root)
    sits("y\ny\ny\n")
    assert cli.main(["held", "--ok"]) == 2 and "--kind first --ok" in capsys.readouterr().out
    assert cli.main(["held", str(root), "--ok"]) == 2
    holds.hold("git", root, look_at=root, names=["core.pager"], why="changed")
    cli.main(["held", str(root), "--ok"])
    assert firstchange.needed(root) and [h["kind"] for h in holds.holds()] == ["first"]


# -- the ways a job starts, with the real command

class TestCommands(AdapterEnv):
    def setUp(self):
        super().setUp()
        self.env.pop("PYTHONPATH", None)
        self.env["CCX_HUB"] = str(self.hub)
        repo(Path(self.work))

    def agreed(self):
        firstchange.agree(self.work, hub=Path(self.hub))
        (firstchange._yes(Path(self.hub)) / firstchange.SINCE).write_text("{}", encoding="utf-8")

    def refused(self, *args, **env):
        r = self.ccx(*args, env=env or None)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(r.stdout + r.stderr, "--kind first --ok")
        self.assertEqual(self.calls(), [])

    def test_run_in_front_and_behind_the_same_and_no_flag_says_yes(self):
        for more in ((), ("--bg",), ("--approved",), ("--autonomy", "L2"), ("--worktree",)):
            self.refused(*WRITE[:1], *more, *WRITE[1:])
        self.agreed()
        self.assertEqual(self.j(*WRITE, env={"FAKE_WRITE": "a.py=x = 1"})["status"], "done")

    def test_a_job_that_read_first_waits_when_it_is_to_change_files_and_one_that_goes_on_does_too(self):
        said = self.j(*(x if x != "write" else "read" for x in WRITE))
        self.agreed()
        wrote = self.ccx(*WRITE)
        for f in firstchange._yes(Path(self.hub)).glob("*.json"):
            if f.name != firstchange.SINCE:
                f.unlink()
        n = len(self.calls())
        for argv in ((*WRITE[:-1], "--after", said["run_id"], "now do it"), ("resume", json.loads(wrote.stdout)["run_id"], "one more"),
                     ("resume", "--bg", json.loads(wrote.stdout)["run_id"], "one more")):
            r = self.ccx(*argv)
            self.assertNotEqual(r.returncode, 0, r.stdout)
            self.assertRegex(r.stdout + r.stderr, "--kind first --ok")
        self.assertEqual(len(self.calls()), n)

    def test_a_task_from_a_pipe_waits_too_and_arrives_whole_after_the_yes(self):
        text = "add half.py\n第二行 \"quoted\" $HOME\n"
        behind = [*WRITE[:1], "--bg", "--wait", "90", *WRITE[1:-1], "-"]
        r = self.ccx(*behind, stdin=text)
        self.assertRegex(r.stdout + r.stderr, "--kind first --ok")
        self.assertEqual(self.calls(), [])
        self.agreed()
        r = self.ccx(*behind, stdin=text)
        self.assertEqual(json.loads(r.stdout)["status"], "done", r.stdout + r.stderr)
        self.assertIn("第二行 \"quoted\" $HOME", self.calls()[-1]["prompt"])

    def test_nobody_is_asked_for_a_follow_up_that_is_not_there(self):
        self.agreed()
        first = json.loads(self.ccx(*WRITE).stdout)["run_id"]
        with mock.patch.object(onlyperson, "first_change", side_effect=AssertionError("asked")), mock.patch.dict(os.environ, self.env), \
                mock.patch("sys.stdin") as sits, contextlib.chdir(self.work), mock.patch.object(sys, "argv", ["ccx"]):
            sits.isatty.return_value = True
            with self.assertRaises((ValueError, SystemExit)) as e:
                raise SystemExit(cli.main(["resume", "--bg", first, "-"]))
        self.assertNotIn(e.exception.args, ((0,), (None,)))

    def test_nobody_is_asked_for_a_check_that_cannot_run(self):
        for argv in (("way", "--preset", "code", "--yes"), ("way", "--yes")):
            r = self.ccx(*argv, "--from", "claude", "--check", "echo 'a\necho b", "add a line to it")
            self.assertNotEqual(r.returncode, 0, r.stdout)
            self.assertIn("cannot run every line", r.stdout + r.stderr)
            self.assertNotIn("--kind first", r.stdout + r.stderr)

    def test_a_list_of_pieces(self):
        self.assertEqual(self.ccx("q", "add", "add a line", "--to", "codex", "--mode", "write").returncode, 0)
        r = self.ccx("q", "run")
        self.assertRegex(r.stdout + r.stderr, "--kind first --ok")
        self.assertEqual(self.calls(), [])

    def test_a_list_that_only_reads_asks_nobody_who_sits_there(self):
        """Its mode comes from its words, as when it runs."""
        self.assertEqual(self.ccx("q", "add", "explain what a.py does", "--to", "codex").returncode, 0)
        with mock.patch.object(onlyperson, "first_change", side_effect=AssertionError("asked")), \
                mock.patch("ccx.lead.a_person", return_value=True), mock.patch.dict(os.environ, self.env), \
                mock.patch("ccx.commands.workqueue.run", side_effect=ValueError("far enough")) as ran, contextlib.chdir(self.work):
            cli.main(["q", "run", "--once"])
        ran.assert_called()

    def test_one_that_was_agreed_goes_on_by_itself(self):
        self.agreed()
        self.assertEqual(self.ccx("q", "add", "add a line", "--to", "codex", "--mode", "write").returncode, 0)
        r = self.ccx("q", "run", env={"CCX_WENT_ON": "1"})
        self.assertNotRegex(r.stdout + r.stderr, "--kind first")
        self.assertEqual(len(self.calls()), 1, r.stdout + r.stderr)

    def test_one_that_starts_by_itself_asks_nobody(self):
        """Windows Hello is on and the project is new: what only reads goes on, what changes files waits."""
        self.assertEqual(self.ccx("q", "add", "add a line", "--to", "codex", "--mode", "write").returncode, 0)
        a = mock.Mock(grant=None, approved=False, max_usd=None, q_cmd="run", came={"why": "news"}, nod=None)
        with mock.patch.object(onlyperson, "first_change", side_effect=AssertionError("asked")), mock.patch.dict(os.environ, self.env), \
                mock.patch.object(workqueue.personcheck, "asks", return_value=True), mock.patch.object(workqueue, "_run", return_value=7), \
                contextlib.chdir(self.work):
            self.assertEqual(workqueue._start(a, Path(self.work)), 7)
            a.came = None
            self.assertRaises(AssertionError, workqueue._start, a, Path(self.work))

    def test_a_way_of_working_together(self):
        self.refused("way", "--preset", "code", "--yes", "--from", "claude", "add a line to it")


@pytest.mark.usefixtures("asked")
class TestConnected(JobsEnv):
    agreed = False

    def test_an_ai_connected_over_mcp_is_told_who_can_say_yes_and_goes_on_after(self):
        self.env.pop("PYTHONPATH", None)
        c = self.client("write")
        out = c.call("run", task="add half.py", to="codex", reviewer="claude")
        self.assertEqual(out["state"], "needs the person", out)
        self.assertRegex(out["why"], LINE)
        self.assertIn("in a terminal", out["only_the_person"])
        self.assertEqual(self.runs(), [])
        firstchange.agree(self.repo, hub=Path(self.hub))
        self.assertEqual(c.call("run", task="add half.py", to="codex", reviewer="claude")["state"], "running")


class TestOnThePage(Calls):
    WISH = {"task": "add a line to the readme", "to": {"agent": "codex"}, "mode": "write", "no_review": True}

    def setUp(self):
        super().setUp()
        os.environ.pop("PYTHONPATH", None)

    def plan(self, caller=Caller("person"), **more):
        return self.ask("plan", caller, wish={**self.WISH, **more})["plan"]

    def test_the_plan_says_it_and_starting_it_is_the_yes(self):
        plan = self.plan()
        self.assertIn("first_change", plan["notes"])
        self.assertTrue(firstchange.needed(self.work))
        self.ended(self.ask("start", plan=plan["id"], request_id="one-start-1")["done"]["job"]["id"])
        self.assertFalse(firstchange.needed(self.work))
        self.assertNotIn("first_change", self.plan()["notes"])

    def test_one_that_only_reads_says_nothing_of_it(self):
        self.assertNotIn("first_change", self.plan(mode="read", task="what is in the readme?")["notes"])

    def test_a_plan_that_did_not_say_so_is_no_yes(self):
        firstchange.agree(self.work)
        plan = self.plan()
        for f in firstchange._yes().glob("*.json"):
            if f.name != firstchange.SINCE:
                f.unlink()
        self.no("changed", "start", plan=plan["id"], request_id="one-start-2")
        self.assertEqual(self.runs(), [])

    def test_the_window_asks_where_it_is_on(self):
        for answer in ("no", "ok"):
            with mock.patch.object(personcheck, "check", return_value=(answer, "cancelled")):
                plan = self.plan()
                if answer == "no":
                    self.assertIn("cancelled", self.no("cannot", "start", plan=plan["id"], request_id="one-start-3"))
                    self.assertTrue(firstchange.needed(self.work))
                else:
                    self.ended(self.ask("start", plan=plan["id"], request_id="one-start-4")["done"]["job"]["id"])

    def test_a_page_that_an_ai_opened_is_no_yes(self):
        page = Caller("person", opened_by="claude")
        plan = self.plan(page)
        self.assertIn("first_typed", plan["notes"])
        self.assertNotIn("first_change", plan["notes"])
        said = self.no("cannot", "start", page, plan=plan["id"], request_id="one-start-6")
        self.assertIn(firstchange.line(Path(self.work).resolve()), said)
        self.assertEqual((self.runs(), len(holds.holds("first"))), ([], 1))
        with mock.patch.object(personcheck, "_on", return_value=True), mock.patch.object(personcheck, "check", return_value=("ok", "")):
            plan = self.plan(page)                          # the window shows that it is them, whoever opened the page
            self.assertIn("first_change", plan["notes"])
            self.ended(self.ask("start", page, plan=plan["id"], request_id="one-start-7")["done"]["job"]["id"])

    def test_a_plan_made_on_such_a_page_is_no_yes_on_another(self):
        plan = self.plan(Caller("person", opened_by="claude"))
        self.no("changed", "start", plan=plan["id"], request_id="one-start-8")
        self.assertEqual(self.runs(), [])
        self.assertTrue(firstchange.needed(self.work))

    def test_who_opened_the_page_is_known(self):
        for env, who in (({}, ""), ({"CLAUDECODE": "1"}, "claude"), ({"CCX_LEAD": "codex"}, "codex"), ({"CCX_LEAD": "user", "CLAUDECODE": "1"}, "claude")):
            with mock.patch.dict(os.environ):
                for k in [k for k in os.environ if k.startswith(("CLAUDE", "CODEX", "CCX_LEAD"))]:
                    del os.environ[k]
                os.environ.update(env)
                self.assertEqual(ui._interface(self.p, None).caller.opened_by, who)

    def test_from_the_command_line_it_waits(self):
        line = Caller("line")
        plan = self.plan(line)
        self.assertIn("first_typed", plan["notes"])
        self.assertRegex(json.dumps(self.api.call("start", {"plan": plan["id"], "request_id": "one-start-5"}, line)), "kind first --ok|terminal|终端")
        self.assertEqual(self.runs(), [])
        self.assertTrue(firstchange.needed(self.work))
