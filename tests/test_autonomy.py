"""K4: the project manager's autonomy level (ccx/autonomy.py) — where it comes from, what `ccx run --project` does
at each level, and the conditions of the L2 merge. Fake CLIs only, git in temp folders."""
import json
import os
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_projects import catalog, run_ccx, run_env  # noqa: E402

from ccx import automerge, autonomy, cli, delegate, events, jsonfile, ledger, onlyperson, oslock, queue as wq, waiting  # noqa: E402
from ccx.agents import all_adapters  # noqa: E402
from ccx.config import load_config, paths  # noqa: E402
from ccx.settings import set_setting  # noqa: E402
from ccx.workspace import full_tree, make_worktree, undo_snapshot  # noqa: E402

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch):
    for k, v in GIT_ENV.items():
        monkeypatch.setenv(k, v)


def level(project=None, flag=None):
    p = paths()
    return autonomy.level_for(project, p, load_config(p), flag=flag)


# ---- where the level comes from ----

def test_default_is_l1_and_config_set_changes_it():
    assert level()["level"] == "L1" and level()["source"] == "config"
    set_setting(paths(), "autonomy.level", "L0")
    assert level()["level"] == "L0"
    with pytest.raises(ValueError):
        set_setting(paths(), "autonomy.level", "L3")


def test_hub_project_setting_raises_and_project_file_only_lowers(tmp_path):
    catalog(tmp_path)
    p = paths()
    autonomy.set_level(p, "L2", "desk-pet", auto_merge=True)
    got = level("desk-pet")
    assert (got["level"], got["source"], got["auto_merge"]) == ("L2", "hub project", True)
    assert level("notes-site")["level"] == "L1"                     # other projects keep the default
    pet = tmp_path / "ws" / "group" / "desk-pet"
    (pet / ".ccx").mkdir(exist_ok=True)
    (pet / ".ccx" / "autonomy.toml").write_text('level = "L0"\n', encoding="utf-8")
    got = level("desk-pet")
    assert (got["level"], got["source"], got["auto_merge"]) == ("L0", "project .ccx/autonomy.toml", False)
    autonomy.set_level(p, "L0", "notes-site")
    site = tmp_path / "ws" / "group" / "notes-site"
    (site / ".ccx").mkdir(exist_ok=True)
    (site / ".ccx" / "autonomy.toml").write_text('level = "L2"\n', encoding="utf-8")
    assert level("notes-site")["level"] == "L0"                     # a project's own file can't raise it
    assert level("notes-site", flag="L1")["source"] == "--autonomy"
    with pytest.raises(ValueError):
        autonomy.set_level(p, None, auto_merge=True)                # merging is per project only


BROKEN = ['{"projects": {"desk-pet": {"level": "L0"}, "notes-', "", "[]", '{"projects": []}', "[" * 100_000]


@pytest.mark.parametrize("text", BROKEN, ids=["cut", "empty", "list", "projects-list", "deep"])
def test_a_damaged_levels_file_is_the_strictest_and_says_so(tmp_path, text):
    catalog(tmp_path)
    p = paths()
    set_setting(p, "autonomy.level", "L2")
    autonomy.set_level(p, "L2", "desk-pet", auto_merge=True)
    autonomy.store(p).write_text(text, encoding="utf-8")
    for name in ("desk-pet", "notes-site"):
        got = level(name)
        assert (got["level"], got["source"], got["auto_merge"]) == ("L0", autonomy.UNREADABLE, False)
        assert str(autonomy.store(p)) in got["problem"]
        assert "cannot be read" in autonomy.gate(got, "read", False, {})["why"]
    assert level()["level"] == "L2"                                 # no project: that file says nothing about it
    assert level("desk-pet", flag="L1")["level"] == "L1"            # asked for in this one command
    assert "cannot be read" in autonomy.problem(p) and "problem" in autonomy.overview(p, load_config(p))


@pytest.mark.parametrize("text", ['{"projects": [{"na', "", "[]", '{"projects": {}}', '{"projects": [1]}'],
                         ids=["cut", "empty", "list", "table", "odd-entry"])
def test_a_damaged_catalog_leaves_no_project_without_its_level(tmp_path, capsys, text):
    """Which folder is which project is not known then, so an L0 of one of them could be anybody's."""
    from ccx import projects
    from ccx.autonomy import plain_l0
    catalog(tmp_path)
    p, pet, env = paths(), str(tmp_path / "ws" / "group" / "desk-pet"), run_env(tmp_path)
    set_setting(p, "autonomy.level", "L2")
    autonomy.set_level(p, "L0", "desk-pet")
    run = ("run", "--from", "claude", "--to", "codex", "--mode", "write", "--force", "--cwd", pet, "change it")
    whole, out = projects.store(p).read_bytes(), run_ccx(env, *run)[1]
    assert (out["delegated"], out["autonomy"]["source"]) == (False, "hub project")
    projects.store(p).write_text(text, encoding="utf-8")
    out = run_ccx(env, *run)[1]
    assert (out["delegated"], out["autonomy"]["source"]) == (False, autonomy.NO_CATALOG) and "ccx doctor" in out["why"]
    assert plain_l0(p, load_config(p), tmp_path)["level"] == "L0" and "ccx projects scan" in projects.problem(p)
    assert (level(None, "L1")["level"], level(None)["level"]) == ("L1", "L0")            # said for this one run
    with pytest.raises(ValueError, match="nothing was set"):
        autonomy.set_level(p, "L2", "desk-pet")
    with pytest.raises(ValueError, match="--root DIR"):             # which folders it was made from went with it
        projects.refresh(p, load_config(p))
    for command in (["projects"], ["where", "pet"]):
        assert cli.main(command) and "cannot be read" in capsys.readouterr().out
    projects.store(p).write_bytes(whole)
    assert not projects.problem(p) and level("notes-site")["level"] == "L2"


def test_a_scan_says_which_levels_no_project_has_any_more(tmp_path, capsys):
    catalog(tmp_path)
    autonomy.set_level(paths(), "L0", "desk-pet")
    group = tmp_path / "ws" / "group"
    assert cli.main(["projects", "scan", "--root", str(group)]) == 0
    assert "levels_of_no_project" not in capsys.readouterr().out
    (group / "desk-pet").rename(group / "pet-two")
    assert cli.main(["projects", "scan", "--root", str(group)]) == 0
    assert json.loads(capsys.readouterr().out)["levels_of_no_project"] == ["desk-pet"]


@pytest.mark.parametrize("argv, code, one, all_", [
    (["--project", "desk-pet", "set", "L2"], 0, "L2", "L1"), (["set", "L2", "--project", "desk-pet"], 0, "L2", "L1"),
    (["--project", "desk-pet", "set", "L2", "--project", "desk-pet"], 0, "L2", "L1"),
    (["--project", "notes-site", "set", "L2", "--project", "desk-pet"], 3, "L1", "L1"), (["set", "L2"], 0, "L2", "L2")])
def test_the_project_may_be_named_before_or_after_the_word_set(tmp_path, capsys, argv, code, one, all_):
    catalog(tmp_path)
    assert (cli.main(["autonomy", *argv]) != 0) == (code != 0), capsys.readouterr()
    assert (level("desk-pet")["level"], level("notes-site")["level"], level()["level"]) == (one, all_, all_)


@pytest.mark.parametrize("argv", [
    ["--project=", "set", "L2"], ["set", "L2", "--project", ""], ["set", "L2", "--project= "], ["--project", "", "set", "L2", "--project", "desk-pet"],
    ["--project", "desk-pet", "--project", "notes-site", "set", "L2"], ["set", "L2", "--project", "desk-pet", "--project", "notes-site"],
    ["--project", "notes-site", "--project", "desk-pet", "set", "L2", "--project", "notes-site"],
    ["set", "--auto-merge", "on", "--project="], ["--project=", "merge", "r1"], ["--project="]])
def test_an_empty_name_or_two_of_them_change_nothing(tmp_path, capsys, argv):
    catalog(tmp_path)
    before = [level(x) for x in ("desk-pet", "notes-site", None)]
    with pytest.raises(SystemExit) as e:
        cli.main(["autonomy", *argv])
    assert e.value.code == 2 and "nothing was done" in capsys.readouterr().err
    assert [level(x) for x in ("desk-pet", "notes-site", None)] == before


@pytest.mark.parametrize("name", ["", "  "])
def test_no_level_is_set_for_a_project_without_a_name(tmp_path, name):
    catalog(tmp_path)
    before = level()
    with pytest.raises(ValueError, match="nothing was set"):
        autonomy.set_level(paths(), "L2", name)
    assert level() == before


@pytest.mark.parametrize("argv", [["run", "--project=", "look"], ["run", "--project", " ", "--dry-run", "look"], ["verify", "--sample", "3", "--project="],
                                  ["ui", "--project=", "--no-open"], ["run", "--project", "a", "--project", "b", "look"],
                                  ["run", "--proj", "", "look"], ["run", "--project=a", "look", "--project=b"]])
def test_no_command_takes_an_empty_name_for_none_given(capsys, argv):
    with pytest.raises(SystemExit) as e:
        cli.parse(argv)
    assert e.value.code == 2 and "nothing was done" in capsys.readouterr().err
    assert cli.parse(["run", "--project", "a", "--project", "a", "look"]).project == "a"
    assert cli.parse(["run", "--project", "a", "--", "--project=", "look"]).project == "a"        # words of the brief
    assert cli.parse(["mem", "add", "--project", "kept"]).project is True                        # takes no name there


@pytest.mark.parametrize("argv", [["--", "run", "--project=", "look"], ["--", "run", "--proj", "a", "--project", "b", "look"],
                                  ["autonomy", "--", "merge", "r1", "--project=", "--apply"], ["show", "r1", "--project", "a", "--project", "b"],
                                  ["show", "r1", "--project="], ["plan", "size", "--project", "a", "--project", "b"]])
def test_two_dashes_before_the_command_and_commands_without_the_option(capsys, argv):
    """Before Python 3.13 the dashes there are a usage error of their own; `plan` hands its words on."""
    if argv[0] == "plan":
        assert cli.parse(argv).args == argv[1:]
        return
    with pytest.raises(SystemExit) as e:
        cli.parse(argv)
    assert e.value.code == 2
    assert "unrecognized" in capsys.readouterr().err or argv[0] != "show"


def test_merge_asks_the_project_named_on_either_side():
    from ccx.commands.autonomy import _which
    for argv in (["--project", "desk-pet", "merge", "r1"], ["merge", "r1", "--project", "desk-pet"]):
        a = cli.parse(["autonomy", *argv])
        _which(a)
        assert a.project == "desk-pet"


def test_setting_a_level_leaves_a_damaged_file_as_it_is(tmp_path):
    catalog(tmp_path)
    p = paths()
    autonomy.store(p).parent.mkdir(parents=True, exist_ok=True)
    autonomy.store(p).write_text(BROKEN[0], encoding="utf-8")
    with pytest.raises(ValueError, match="nothing was set"):
        autonomy.set_level(p, "L2", "notes-site")
    assert autonomy.store(p).read_text(encoding="utf-8") == BROKEN[0]
    autonomy.store(p).unlink()                                      # moved away by the person: nothing set, no problem
    autonomy.set_level(p, "L2", "notes-site")
    assert level("notes-site")["level"] == "L2" and level("desk-pet")["source"] == "config" and not autonomy.problem(p)


@pytest.mark.parametrize("entry", ["L0", {"level": "L9"}, {"level": ""}, [], 0, {"level": ["L2"]}])
def test_one_entry_that_cannot_be_read_is_l0_for_that_project_only(tmp_path, entry):
    catalog(tmp_path)
    p = paths()
    autonomy.set_level(p, "L2", "notes-site")
    data = json.loads(autonomy.store(p).read_text(encoding="utf-8"))
    data["projects"]["desk-pet"] = entry
    autonomy.store(p).write_text(json.dumps(data), encoding="utf-8")
    assert (level("desk-pet")["level"], level("desk-pet")["source"]) == ("L0", autonomy.ODD_ENTRY)
    assert level("notes-site")["level"] == "L2" and "desk-pet" in autonomy.problem(p)
    held = autonomy.store(p).read_text(encoding="utf-8")
    if not isinstance(entry, dict):
        with pytest.raises(ValueError, match="nothing was set"):    # its level would be gone
            autonomy.set_level(p, None, "desk-pet", auto_merge=True)
        assert autonomy.store(p).read_text(encoding="utf-8") == held
    autonomy.set_level(p, "L1", "desk-pet")                         # set again: right again, the other one untouched
    assert level("desk-pet")["level"] == "L1" and level("notes-site")["level"] == "L2" and not autonomy.problem(p)


def test_a_level_a_person_typed_into_the_file_counts(tmp_path):
    catalog(tmp_path)
    p = paths()
    autonomy.store(p).parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps({"projects": {"desk-pet": {"level": 0}, "notes-site": {"level": "l2"}}})
    autonomy.store(p).write_text(text, encoding="utf-8-sig")        # with the BOM an editor may add
    assert level("desk-pet")["level"] == "L0" and level("notes-site")["level"] == "L2" and not autonomy.problem(p)


def test_merging_is_allowed_only_by_a_plain_true(tmp_path):
    catalog(tmp_path)
    p = paths()
    autonomy.set_level(p, "L2", "desk-pet", auto_merge=True)
    assert level("desk-pet")["auto_merge"] is True
    text = autonomy.store(p).read_text(encoding="utf-8").replace("true", '"off"')
    autonomy.store(p).write_text(text, encoding="utf-8")
    assert (level("desk-pet")["level"], level("desk-pet")["auto_merge"]) == ("L2", False)


def test_a_write_that_fails_leaves_the_levels_there(tmp_path, monkeypatch):
    catalog(tmp_path)
    p = paths()
    autonomy.set_level(p, "L0", "desk-pet")

    def full(tmp, dst):
        raise OSError(28, "No space left on device")
    with monkeypatch.context() as m:
        m.setattr("ccx.jsonfile.replace", full)
        with pytest.raises(OSError):
            autonomy.set_level(p, "L2", "notes-site")
    assert level("desk-pet")["level"] == "L0" and level("notes-site")["source"] == "config"


def test_a_level_is_set_only_after_another_ccx_is_done_with_the_file(tmp_path):
    catalog(tmp_path)
    p = paths()
    autonomy.set_level(p, "L0", "desk-pet")
    other = threading.Thread(target=autonomy.set_level, args=(p, "L2", "notes-site"))
    with oslock.hold(p.state / "autonomy.lock", 5, "test"):
        other.start()
        other.join(0.5)
        assert other.is_alive() and level("notes-site")["source"] == "config"
        jsonfile.atomic_json(autonomy.store(p), {"projects": {"desk-pet": {"level": "L2"}}})
    other.join(30)
    assert level("desk-pet")["level"] == level("notes-site")["level"] == "L2"         # it read what was written meanwhile


def test_gate():
    plan = {"to": "codex"}
    for lv, mode, approved, stops in (("L0", "read", False, True), ("L0", "read", True, False),
                                      ("L1", "read", False, False), ("L1", "write", False, True),
                                      ("L1", "write", True, False), ("L2", "write", False, False)):
        info = {"level": lv, "source": "config", "project": None}
        got = autonomy.gate(info, mode, approved, plan)
        assert (got is not None) == stops, (lv, mode, approved)
        if got:
            assert got["delegated"] is False and got["plan"] == plan and "--approved" in got["next"]


# ---- ccx run --project at each level ----

def calls(tmp_path):
    f = tmp_path / "calls.jsonl"
    return f.read_text(encoding="utf-8").splitlines() if f.exists() else []


def test_run_project_l1_reads_by_itself_and_waits_before_edits(tmp_path):
    catalog(tmp_path)
    env = run_env(tmp_path)
    env["FAKE_TOUCH"] = "1"            # the write run changes something (else it is kind no_changes)
    base = ("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--project", "desk-pet")
    code, out = run_ccx(env, *base, "--mode", "write", "rename foo to bar in a.py")
    assert code == 0 and out["delegated"] is False and out["autonomy"]["level"] == "L1"
    assert out["plan"]["mode"] == "write" and out["plan"]["to"] == "codex" and out["plan"]["project"] == "desk-pet"
    assert not calls(tmp_path)
    code, out = run_ccx(env, *base, "--mode", "read", "explain what a.py does")
    assert code == 0 and out["autonomy"] == {"level": "L1", "source": "config"} and len(calls(tmp_path)) == 1
    code, out = run_ccx(env, *base, "--mode", "write", "--approved", "--review", "off", "rename foo to bar in a.py")
    assert code == 0 and out["autonomy"]["level"] == "L1" and len(calls(tmp_path)) == 2


def test_a_damaged_levels_file_stops_a_run_in_that_project_and_doctor_names_it(tmp_path):
    catalog(tmp_path)
    env = run_env(tmp_path)
    autonomy.store(paths()).parent.mkdir(parents=True, exist_ok=True)
    autonomy.store(paths()).write_text(BROKEN[0], encoding="utf-8")
    for where in (("--project", "desk-pet"), ("--cwd", str(tmp_path / "ws" / "group" / "desk-pet"))):
        code, out = run_ccx(env, "run", "--from", "claude", "--to", "codex", "--tier", "T1", *where, "--mode", "read",
                            "explain a.py")
        assert code == 0 and out["delegated"] is False and "ccx doctor" in out["why"]
    assert not calls(tmp_path)
    r = subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / "ccx.py"), "doctor"], env=env,
                       capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert "autonomy levels" in r.stdout and "autonomy.json cannot be read" in r.stdout.replace("\n", " ")


def test_run_l0_only_proposes_even_reads_and_bg_stops_too(tmp_path):
    catalog(tmp_path)
    env = run_env(tmp_path)
    code, out = run_ccx(env, "run", "--from", "claude", "--to", "codex", "--tier", "T1", "--project", "desk-pet",
                        "--autonomy", "L0", "--mode", "read", "--bg", "explain a.py")
    assert code == 0 and out["delegated"] is False and "L0" in out["why"] and "run_id" not in out
    assert not calls(tmp_path)


def test_run_without_project_or_flag_is_not_gated(tmp_path):
    env = run_env(tmp_path)
    code, out = run_ccx(env, "run", "--from", "claude", "--to", "codex", "--tier", "T1", "--mode", "write",
                        "--cwd", str(tmp_path), "rename foo to bar in a.py")
    assert code == 0 and "autonomy" not in out and len(calls(tmp_path)) == 1


def test_autonomy_command_shows_and_sets(tmp_path):
    catalog(tmp_path)
    env = run_env(tmp_path)
    code, out = run_ccx(env, "autonomy")
    assert code == 0 and out["level"] == "L1" and len(out["always_ask"]) == 4
    code, out = run_ccx(env, "autonomy", "set", "L2", "--project", "桌宠", "--auto-merge", "on")
    assert code == 0 and out["set"] == {"project": "desk-pet", "level": "L2", "auto_merge": True}
    code, out = run_ccx(env, "autonomy", "--project", "desk-pet")
    assert out["level"] == "L2" and out["auto_merge"] is True and out["default"] == "L1"


# ---- the L2 merge ----

def git(d, *args):
    r = subprocess.run(["git", *args], cwd=d, capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def repo_with_run(tmp_path, branch="work", lines=3, review="pass", check=True):
    """A repo on `branch`, a ccx worktree with `lines` new lines left uncommitted, and the run's record."""
    repo = tmp_path / "proj"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "init")
    if branch != "main":
        git(repo, "checkout", "-qb", branch)
    run_id = "20261025-000000-abcd"
    wt = make_worktree(repo, run_id)
    p = paths()
    (p.runs / run_id).mkdir(parents=True)
    (p.runs / run_id / "undo.json").write_text(json.dumps(undo_snapshot(wt)), encoding="utf-8")   # as a write run does
    (wt / "a.py").write_text("x = 1\n" + "".join(f"y{i} = {i}\n" for i in range(lines)), encoding="utf-8")
    rec = {"run_id": run_id, "ok": True, "kind": None, "state": "finished", "cwd": str(wt), "label": "add ys",
           "result": {"status": "done"},
           "check": {"cmd": "true", "passed": check, "exit": 0 if check else 1}, "review": {"verdict": review},
           "checked_tree": full_tree(wt)}
    (p.runs / run_id / "run.json").write_text(json.dumps(rec), encoding="utf-8")
    return repo, run_id


L2 = {"level": "L2", "auto_merge": True, "source": "hub project", "project": "proj"}


def test_l2_merges_a_small_checked_reviewed_branch_into_a_working_branch(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    p = paths()
    dry = automerge.merge(p, run_id, L2)
    assert dry["can_merge"] and dry["into"] == "work" and dry["lines"] == 3 and dry["files"] == ["a.py"]
    assert not dry["merged"]
    done = automerge.merge(p, run_id, L2, apply=True)
    assert done["merged"] and "reset --keep" in done["undo"]
    assert "y2 = 2" in (repo / "a.py").read_text(encoding="utf-8")
    assert git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "work"
    assert git(repo, "log", "-1", "--format=%s").startswith("Merge ccx/")
    assert any(json.loads(l).get("type") == "auto_merge" for l in p.ledger.read_text(encoding="utf-8").splitlines())
    (line,) = events.read(p.runs / run_id)[0]
    assert (line["kind"], line["who"], line["data"]["into"]) == ("accept", "ccx", "work")


@pytest.mark.parametrize("kw, info, why", [
    ({"branch": "main"}, L2, "protected"),
    ({"lines": 200}, L2, "too big"),
    ({"review": "issues"}, L2, "review did not pass"),
    ({"review": None}, L2, "review did not pass"),
    ({"review": "skipped"}, L2, "review was skipped as clean"),         # #427: no review ran, which is not a failed one
    ({"check": False}, L2, "check failed"),
    ({}, {**L2, "auto_merge": False}, "does not allow merging"),
    ({}, {**L2, "level": "L1"}, "needs L2"),
])
def test_l2_does_not_merge_unless_every_condition_holds(tmp_path, kw, info, why):
    repo, run_id = repo_with_run(tmp_path, **kw)
    before = git(repo, "rev-parse", "HEAD")
    out = automerge.merge(paths(), run_id, info, apply=True)
    assert not out["merged"] and not out["can_merge"] and any(why in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before


def test_l2_never_merges_with_approval_rules_or_into_the_remote_default(tmp_path):
    repo, run_id = repo_with_run(tmp_path, branch="dev")
    out = automerge.merge(paths(), run_id, L2, rules=[{"text": "Approval needed"}])
    assert any("approval rules" in x for x in out["why_not"])
    git(repo, "update-ref", "refs/remotes/origin/dev", "HEAD")
    git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/dev")
    out = automerge.merge(paths(), run_id, L2)
    assert any("dev is protected" in x for x in out["why_not"])


def test_autonomy_merge_command_is_a_dry_run_by_default(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    code, out = run_ccx({**os.environ}, "autonomy", "merge", run_id)
    assert code == 2 and out["autonomy"]["level"] == "L1" and not out["merged"]   # default level: no merge
    assert out["into"] == "work"


def repo_behind_upstream(tmp_path):
    """#349: the project's `work` trails origin/work by one commit (up1..up3.txt, 200 lines each); a
    `--base upstream` worktree run starts from origin/work and adds 3 lines to a.py, left uncommitted."""
    remote, repo, other = tmp_path / "remote.git", tmp_path / "proj", tmp_path / "other"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "init")
    git(repo, "checkout", "-qb", "work")
    git(repo, "remote", "add", "origin", str(remote))
    git(repo, "push", "-qu", "origin", "work")
    git(tmp_path, "clone", "-q", "-b", "work", str(remote), str(other))
    for n in (1, 2, 3):
        (other / f"up{n}.txt").write_text("".join(f"{i}\n" for i in range(200)), encoding="utf-8")
    git(other, "add", ".")
    git(other, "commit", "-qm", "someone else's work")
    git(other, "push", "-q", "origin", "work")
    run_id = "20261116-000000-up01"
    info: dict = {}
    wt = make_worktree(repo, run_id, base="upstream", base_info=info)    # fetches origin/work first
    assert info["worktree_base"] == "upstream" and (wt / "up1.txt").is_file()
    start = json.dumps(undo_snapshot(wt))
    (wt / "a.py").write_text("x = 1\n" + "".join(f"y{i} = {i}\n" for i in range(3)), encoding="utf-8")
    p = paths()
    (p.runs / run_id).mkdir(parents=True)
    (p.runs / run_id / "undo.json").write_text(start, encoding="utf-8")                           # as a write run does
    rec = {"run_id": run_id, "ok": True, "kind": None, "state": "finished", "cwd": str(wt), "label": "add ys",
           "result": {"status": "done"},
           "check": {"cmd": "true", "passed": True, "exit": 0}, "review": {"verdict": "pass"},
           "checked_tree": full_tree(wt), **info}
    (p.runs / run_id / "run.json").write_text(json.dumps(rec), encoding="utf-8")
    return repo, run_id


def test_upstream_based_run_counts_only_the_sub_agents_change(tmp_path):
    repo, run_id = repo_behind_upstream(tmp_path)
    out = automerge.merge(paths(), run_id, L2)
    assert out["lines"] == 3 and out["files"] == ["a.py"], out          # not up1..up3.txt's 600 lines
    assert not any("too big" in x for x in out["why_not"]), out


def test_upstream_based_run_is_not_merged_into_a_branch_that_trails_the_upstream(tmp_path):
    repo, run_id = repo_behind_upstream(tmp_path)
    before = git(repo, "rev-parse", "HEAD")
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert not out["merged"] and not out["can_merge"], out
    assert any("work is missing 1 commit(s) that this run started from (origin/work at " in x
               and "pull first (`git pull`)" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before and not (repo / "up1.txt").exists()   # no silent pull
    git(repo, "merge", "-q", "--ff-only", "origin/work")                # the person pulls; now it merges
    done = automerge.merge(paths(), run_id, L2, apply=True)
    assert done["merged"] and done["lines"] == 3 and done["files"] == ["a.py"], done
    assert "y2 = 2" in (repo / "a.py").read_text(encoding="utf-8")


def test_a_diverged_branch_is_told_to_bring_the_upstream_in_not_just_pull(tmp_path):
    repo, run_id = repo_behind_upstream(tmp_path)
    (repo / "local.txt").write_text("mine\n", encoding="utf-8")
    git(repo, "add", "local.txt")
    git(repo, "commit", "-qm", "local only")
    out = automerge.merge(paths(), run_id, L2)
    why = [x for x in out["why_not"] if "missing 1 commit(s)" in x]
    assert why and "diverged" in why[0] and "1 local commit(s)" in why[0] and "git pull --rebase" in why[0], out


# ---- #349: where a resumed run started (upstream_start follows resumed_from) ----

def write_rec(run_id, **fields):
    p = paths()
    (p.runs / run_id).mkdir(parents=True, exist_ok=True)
    (p.runs / run_id / "run.json").write_text(json.dumps({"run_id": run_id, **fields}), encoding="utf-8")
    return {"run_id": run_id, **fields}


def test_upstream_start_follows_resumed_from_to_the_base():
    write_rec("r1", worktree_base="upstream", base_ref="origin/x", base_sha="a" * 40)
    write_rec("r2", resumed_from="r1")
    rec = write_rec("r3", resumed_from="r2")
    assert autonomy.upstream_start(paths(), rec) == {"sha": "a" * 40, "ref": "origin/x"}


def test_upstream_start_head_runs_and_old_records_are_head_based():
    assert autonomy.upstream_start(paths(), write_rec("h1")) is None                    # default / pre-#341 record
    assert autonomy.upstream_start(paths(), write_rec("h2", worktree_base="head")) is None
    write_rec("u1", worktree_base="upstream", base_ref="origin/x", base_sha="a" * 40)
    rec = write_rec("h3", worktree_base="head", resumed_from="u1")      # the resume's own base wins: it is head
    assert autonomy.upstream_start(paths(), rec) is None
    write_rec("h4", worktree_base="head", worktree_base_fallback="no upstream")
    assert autonomy.upstream_start(paths(), write_rec("h5", resumed_from="h4")) is None


@pytest.mark.parametrize("setup, why", [
    ("missing", "run r0, which it resumed, is missing"),
    ("corrupt", "run r0, which it resumed, cannot be read"),
    ("no_sha", "records no base_sha"),
    ("cycle", "loop"),
    ("long", "too long"),
])
def test_upstream_start_a_broken_chain_is_unknown_not_head(setup, why):
    p = paths()
    if setup == "corrupt":
        (p.runs / "r0").mkdir(parents=True)
        (p.runs / "r0" / "run.json").write_text("{not json", encoding="utf-8")
    elif setup == "no_sha":
        write_rec("r0", worktree_base="upstream", base_ref="origin/x")
    elif setup == "cycle":
        write_rec("r0", resumed_from="r1")
    elif setup == "long":
        for i in range(25):
            write_rec(f"c{i}", resumed_from=f"c{i + 1}")
        write_rec("r0", resumed_from="c0")
    rec = write_rec("r1", resumed_from="r0")
    start = autonomy.upstream_start(p, rec)
    assert start and "sha" not in start and why in start["unknown"], start


def test_a_run_whose_start_cannot_be_told_is_not_merged(tmp_path):
    repo, run_id = repo_with_run(tmp_path)          # a plain run, resumed from a run whose record is gone
    p = paths()
    rec = json.loads((p.runs / run_id / "run.json").read_text(encoding="utf-8"))
    (p.runs / run_id / "run.json").write_text(json.dumps({**rec, "resumed_from": "20261025-gone"}), encoding="utf-8")
    before = git(repo, "rev-parse", "HEAD")
    out = automerge.merge(p, run_id, L2, apply=True)
    assert not out["merged"] and any("cannot tell where this run started" in x for x in out["why_not"]), out
    assert not any("nothing changed" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before


def test_a_resumed_upstream_run_counts_only_the_sub_agents_change(tmp_path):
    repo, run_id = repo_behind_upstream(tmp_path)
    p = paths()
    first = json.loads((p.runs / run_id / "run.json").read_text(encoding="utf-8"))
    resumed = write_rec("20261116-000100-up02", ok=True, kind=None, state="finished", result={"status": "done"}, cwd=first["cwd"], label="add ys",
                        check=first["check"], review=first["review"], checked_tree=first["checked_tree"],
                        resumed_from=run_id)
    out = automerge.merge(p, resumed["run_id"], L2)
    assert out["lines"] == 3 and out["files"] == ["a.py"], out
    assert any("missing 1 commit(s)" in x for x in out["why_not"]), out


# ---- #374: a resumed run works in the first run's worktree, so its branch is ccx/<first run_id> ----

def resume_of(run_id, new_id, **extra):
    """A record of `new_id` resuming `run_id` in the same worktree, as `ccx resume` writes it: no base of its own, and
    the start record (undo.json) of the run it resumed, as when nobody touched the worktree in between."""
    first = json.loads((paths().runs / run_id / "run.json").read_text(encoding="utf-8"))
    start = paths().runs / run_id / "undo.json"
    if start.exists():
        (paths().runs / new_id).mkdir(parents=True, exist_ok=True)
        (paths().runs / new_id / "undo.json").write_text(start.read_text(encoding="utf-8"), encoding="utf-8")
    return write_rec(new_id, ok=True, kind=None, state="finished", result={"status": "done"}, cwd=first["cwd"], label=first["label"],
                     check=first["check"], review=first["review"], checked_tree=first["checked_tree"],
                     resumed_from=run_id, **extra)


def test_a_resumed_run_merges_its_first_runs_branch(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    resume_of(run_id, "20261025-000100-r1")
    last = resume_of("20261025-000100-r1", "20261025-000200-r2")["run_id"]     # resumed twice
    p = paths()
    dry = automerge.merge(p, last, L2)
    assert dry["can_merge"] and dry["branch"] == f"ccx/{run_id}" and dry["lines"] == 3, dry
    done = automerge.merge(p, last, L2, apply=True)
    assert done["merged"], done
    assert "y2 = 2" in (repo / "a.py").read_text(encoding="utf-8")
    assert git(repo, "log", "-1", "--format=%s") == f"Merge ccx/{run_id} (ccx autonomy L2)"


def test_a_resumed_upstream_run_merges_once_the_branch_has_its_start(tmp_path):
    repo, run_id = repo_behind_upstream(tmp_path)
    last = resume_of(run_id, "20261116-000100-up02")["run_id"]
    git(repo, "merge", "-q", "--ff-only", "origin/work")
    done = automerge.merge(paths(), last, L2, apply=True)
    assert done["merged"] and done["branch"] == f"ccx/{run_id}" and done["files"] == ["a.py"], done
    assert "y2 = 2" in (repo / "a.py").read_text(encoding="utf-8")


def test_a_worktree_moved_off_its_run_branch_is_not_merged(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(json.loads((paths().runs / run_id / "run.json").read_text(encoding="utf-8"))["cwd"])
    git(wt, "checkout", "-qb", "elsewhere")             # e.g. the sub-agent switched branches in its worktree
    before = git(repo, "rev-parse", "HEAD")
    for rid in (run_id, resume_of(run_id, "20261025-000100-r1")["run_id"]):
        out = automerge.merge(paths(), rid, L2, apply=True)
        assert not out["merged"] and any("is on elsewhere, not a branch of this run" in x for x in out["why_not"]), out
        assert not any("nothing changed" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before


def test_a_detached_worktree_is_not_merged(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(json.loads((paths().runs / run_id / "run.json").read_text(encoding="utf-8"))["cwd"])
    git(wt, "checkout", "-q", "--detach")
    before = git(repo, "rev-parse", "HEAD")
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert not out["merged"] and any("not on a branch (detached HEAD)" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before


def test_a_resume_chain_broken_before_the_branch_is_not_merged(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    resume_of(run_id, "20261025-000100-r1")
    last = resume_of("20261025-000100-r1", "20261025-000200-r2")["run_id"]
    (paths().runs / "20261025-000100-r1" / "run.json").unlink()        # the middle record is gone
    before = git(repo, "rev-parse", "HEAD")
    out = automerge.merge(paths(), last, L2, apply=True)
    assert not out["merged"], out
    assert any("cannot tell which branch this run worked on" in x and "is missing" in x for x in out["why_not"]), out
    assert not any("nothing changed" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before


# ---- #1054: the check's and the review's verdicts go with the content they looked at ----

def record_of(run_id):
    return json.loads((paths().runs / run_id / "run.json").read_text(encoding="utf-8"))


def refused(repo, run_id, why):
    """Preview and --apply both refuse with `why`, and nothing is committed or merged."""
    wt = Path(record_of(run_id)["cwd"])
    before, tip = git(repo, "rev-parse", "HEAD"), git(wt, "rev-parse", "HEAD")
    status = git(wt, "status", "--porcelain")
    for apply in (False, True):
        out = automerge.merge(paths(), run_id, L2, apply=apply)
        assert not out["can_merge"] and not out["merged"] and any(why in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before and git(wt, "rev-parse", "HEAD") == tip
    assert git(wt, "status", "--porcelain") == status


@pytest.mark.parametrize("change", ["edit", "new file", "delete", "commit"])
def test_a_worktree_changed_after_the_check_is_not_merged(tmp_path, change):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    if change == "new file":
        (wt / "later.py").write_text("z = 1\n", encoding="utf-8")
    elif change == "delete":
        (wt / "a.py").unlink()
    else:
        with (wt / "a.py").open("a", encoding="utf-8") as f:
            f.write("z = 1\n")
        if change == "commit":
            git(wt, "commit", "-qam", "after the check")
    refused(repo, run_id, "the worktree changed after the run's check and review")


def test_the_snapshot_sees_a_same_size_edit_made_in_the_second_git_indexed_it(tmp_path):
    git(tmp_path, "init", "-q")
    f = tmp_path / "a.txt"
    f.write_bytes(b"aaaa\n")
    git(tmp_path, "add", "a.txt")
    f.write_bytes(b"bbbb\n")          # same size, right after the index was written: only git's racy check sees it
    time.sleep(1.1)
    assert git(tmp_path, "ls-tree", full_tree(tmp_path), "a.txt").split()[2] == git(tmp_path, "hash-object", "a.txt")


def test_committing_the_checked_content_unchanged_still_merges(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    git(wt, "commit", "-qam", "the checked content, committed")
    done = automerge.merge(paths(), run_id, L2, apply=True)
    assert done["merged"], done


def test_a_partial_result_is_not_merged(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    write_rec(**{**record_of(run_id), "result": {"status": "partial"}})
    refused(repo, run_id, "reported partial")


def test_a_record_without_a_fingerprint_is_not_merged(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    rec = record_of(run_id)
    del rec["checked_tree"]
    (paths().runs / run_id / "run.json").write_text(json.dumps(rec), encoding="utf-8")
    refused(repo, run_id, "cannot tell whether the content changed since the check")


def work_repo(tmp_path):
    repo = tmp_path / "proj"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "work")
    git(repo, "config", "maintenance.auto", "false")     # left running after a commit it makes and removes files in .git while
    git(repo, "config", "gc.auto", "0")                  # a test reads the whole folder (git 2.56, #2032)
    (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "init")
    return repo


def worktree_run(repo):
    return ["run", "--from", "claude", "--to", "codex", "--tier", "T1", "--mode", "write", "--worktree",
            "--cwd", str(repo), "--check", "python -c pass", "--review", "on", "add a file"]


def test_a_run_records_the_tree_its_check_and_review_saw(tmp_path):
    repo = work_repo(tmp_path)
    env = run_env(tmp_path)
    env["FAKE_TOUCH"] = "1"
    code, out = run_ccx(env, *worktree_run(repo))
    assert code == 0, out
    rec = ledger.load_run(paths(), out["run_id"])
    wt = Path(rec["cwd"])
    assert rec["check"]["passed"] and rec["review"]["verdict"] == "pass", rec
    assert rec["checked_tree"] and rec["checked_tree"] == full_tree(wt)
    got = automerge.merge(paths(), out["run_id"], L2)
    assert got["can_merge"], got                        # a plain run is not held back by anything compared here
    (wt / "later.py").write_text("z = 1\n", encoding="utf-8")
    refused(repo, out["run_id"], "the worktree changed after the run's check and review")


def run_here(tmp_path, monkeypatch, capsys):
    """`ccx run --worktree` in this process (so a test can step into it), with the fake CLIs."""
    repo = work_repo(tmp_path)
    for k, v in {**run_env(tmp_path), "FAKE_TOUCH": "1"}.items():
        if k.startswith(("CCX_", "FAKE_")):
            monkeypatch.setenv(k, v)
    code = cli.main(worktree_run(repo))
    out = json.loads(capsys.readouterr().out)
    assert code == 0, out
    return repo, ledger.load_run(paths(), out["run_id"])


def test_a_change_between_the_check_and_the_end_of_the_run_is_not_verified(tmp_path, monkeypatch, capsys):
    real = delegate.mark_run_end

    def edit_then_mark(run_dir, cwd):                   # a step of the closing, after the check has passed
        (Path(cwd) / "later.py").write_text("z = 1\n", encoding="utf-8")
        real(run_dir, cwd)

    monkeypatch.setattr(delegate, "mark_run_end", edit_then_mark)
    repo, rec = run_here(tmp_path, monkeypatch, capsys)
    assert rec["check"]["passed"] and "checked_tree" in rec and rec["checked_tree"] is None, rec
    refused(repo, rec["run_id"], "cannot tell whether the content changed since the check")


@pytest.mark.parametrize("works", [0, 1])              # fails at once, or only when the run closes
def test_a_snapshot_that_fails_does_not_stop_the_run_from_closing(tmp_path, monkeypatch, capsys, works):
    asked = []

    def gone(cwd):
        asked.append(cwd)
        if len(asked) > works:
            raise OSError("git is gone")
        return full_tree(cwd)

    monkeypatch.setattr(delegate, "full_tree", gone)
    _, rec = run_here(tmp_path, monkeypatch, capsys)
    assert len(asked) == works + 1, asked
    assert rec["state"] == "finished" and rec["checked_tree"] is None, rec
    rows = [json.loads(x) for x in paths().ledger.read_text(encoding="utf-8").splitlines()]
    assert any(x.get("run_id") == rec["run_id"] for x in rows), rows


@pytest.mark.parametrize("change", ["new", "edit", "delete", "committed", "nested"])
def test_changes_under_an_unignored_ccx_folder_are_not_merged(tmp_path, change):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    f = wt / ("sub/.ccx/note.md" if change == "nested" else ".ccx/note.md")
    if change in ("edit", "delete"):                    # the project tracks a file there
        (repo / ".ccx").mkdir()
        (repo / ".ccx" / "note.md").write_text("old\n", encoding="utf-8")
        git(repo, "add", ".ccx/note.md")
        git(repo, "commit", "-qm", "notes")
        git(wt, "merge", "-q", "--ff-only", "work")
    f.parent.mkdir(parents=True, exist_ok=True)
    if change == "delete":
        f.unlink()
    else:
        f.write_text("new\n", encoding="utf-8")
    if change == "committed":
        git(wt, "add", ".ccx/note.md")
        git(wt, "commit", "-qm", "a note", "--", ".ccx/note.md")
    refused(repo, run_id, "changes under .ccx/ that were not compared")


def test_an_ignored_or_untouched_ccx_folder_does_not_hold_a_merge(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    (repo / ".git" / "info" / "exclude").write_text(".ccx/\n", encoding="utf-8")
    (wt / ".ccx").mkdir()
    (wt / ".ccx" / "note.md").write_text("state\n", encoding="utf-8")
    done = automerge.merge(paths(), run_id, L2, apply=True)
    assert done["merged"], done
    assert not (repo / ".ccx" / "note.md").exists()


def test_a_change_made_while_apply_is_deciding_is_not_committed(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    before, tip = git(repo, "rev-parse", "HEAD"), git(wt, "rev-parse", "HEAD")
    real = autonomy._numstat

    def count_then_edit(*a):                            # after the first comparison, before the commit
        got = real(*a)
        (wt / "later.py").write_text("z = 1\n", encoding="utf-8")
        return got

    monkeypatch.setattr(autonomy, "_numstat", count_then_edit)
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert not out["merged"] and not out["can_merge"], out
    assert any("the worktree changed after" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before and git(wt, "rev-parse", "HEAD") == tip


def test_a_refusal_for_content_says_what_to_do_next(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    (wt / "later.py").write_text("z = 1\n", encoding="utf-8")
    why = " ".join(automerge.merge(paths(), run_id, L2)["why_not"])
    assert f'git -C "{wt}" status' in why and f"ccx resume {run_id}" in why and "#1071" in why, why


def typed(capsys, *argv):
    code = cli.main([str(x) for x in argv])
    return code, json.loads(capsys.readouterr().out)


def nobody_leads(monkeypatch):
    for var in {v for ad in all_adapters() for v in ad.lead_env}:
        monkeypatch.delenv(var, raising=False)


def more_in_record(run_id, **more):
    f = paths().runs / run_id / "run.json"
    f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), **more}), encoding="utf-8")


def protected_run(tmp_path, **kw):
    repo, run_id = repo_with_run(tmp_path, branch="main", **kw)
    more_in_record(run_id, mode="write", asked_in=str(repo))
    return repo, run_id


def on_the_list():
    rows, bad = onlyperson.waiting(paths())
    assert not bad
    return rows


def test_a_merge_into_a_protected_branch_that_an_ai_in_the_lead_typed_waits_for_the_person(tmp_path, monkeypatch, capsys):
    """And the line on their list does it once they typed it."""
    repo, run_id = protected_run(tmp_path)
    before = git(repo, "rev-parse", "HEAD")
    monkeypatch.setenv("CLAUDECODE", "1")
    code, out = typed(capsys, "autonomy", "merge", run_id)
    assert code == 2 and "kept_for_the_person" not in out and not on_the_list()       # it only looked
    for _ in range(2):                                                       # asked again: still one
        code, out = typed(capsys, "autonomy", "merge", run_id, "--apply")
        assert code == 2 and not out["merged"] and out["kept_for_the_person"] is True and any("is protected" in x for x in out["why_not"])
        (row,) = on_the_list()
    assert row["what"] == "merge" and row["who"] == "claude" and not row["against"] and "why_not" not in out["next"], (row, out)
    assert git(repo, "rev-parse", "HEAD") == before and not wq.load(repo)["items"]
    assert any(row["line"] in str(v) for x in waiting.asks(paths())[0] for v in x.values())
    nobody_leads(monkeypatch)
    code, out = typed(capsys, *shlex.split(row["line"])[1:])
    assert code == 0 and [x["run"] for x in out["accepted"]] == [run_id], out
    assert "y2 = 2" in git(repo, "show", "main:a.py") and not on_the_list()
    monkeypatch.setenv("CLAUDECODE", "1")
    code, out = typed(capsys, "autonomy", "merge", run_id, "--apply")
    assert code == 2 and "it is in the project already" in out["next"] and not on_the_list(), out


def test_what_speaks_against_a_merge_is_on_the_persons_list_too(tmp_path, monkeypatch, capsys):
    """`ccx q accept` takes in what is named also when the person had stopped it: they have to see that."""
    repo, run_id = protected_run(tmp_path)
    more_in_record(run_id, risk="visible")
    (paths().runs / run_id / "stop.request").write_text("x", encoding="utf-8")
    monkeypatch.setenv("CLAUDECODE", "1")
    code, out = typed(capsys, "autonomy", "merge", run_id, "--apply")
    (row,) = [x for x in waiting.asks(paths())[0] if x["kind"] == "big"]
    assert out["kept_for_the_person"] is True and "why_not" in out["next"]
    assert "a stop was requested" in row["against"] and "risk is visible" in row["against"] and "protected" not in row["against"], row
    monkeypatch.chdir(repo)
    assert cli.main(["now"]) == 0 and f"speaks against it: {row['against']}" in capsys.readouterr().out
    nobody_leads(monkeypatch)
    code, out = typed(capsys, "q", "accept", run_id, "--into-protected", "--cwd", repo, "--check", "exit 0")      # by another line
    assert code == 0 and not on_the_list(), out


def test_a_request_goes_when_another_run_of_the_same_work_is_taken_in(tmp_path):
    p = paths()
    more = ({"about": "r2"}, {"about": [["r2"]]}, {})                        # a damaged file; one of another kind
    for n, x in enumerate(({"about": ["r2", "r1"]}, *more)):
        onlyperson._keep(p, {"id": f"{n}23456789abc", "what": "merge", "line": "ccx q", "said": "ccx q", "folder": "x", "at": time.time(), **x}, "")
    onlyperson.settled(p, {"r1"})
    assert [x["id"][0] for x in on_the_list()] == ["1", "2", "3"]


def test_an_ai_is_not_told_the_line_when_it_could_not_be_kept(tmp_path, monkeypatch, capsys):
    repo, run_id = protected_run(tmp_path)
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setattr(onlyperson, "MOST", 0)
    code, out = typed(capsys, "autonomy", "merge", run_id, "--apply")
    assert code == 2 and out["kept_for_the_person"] is False and "--into-protected" not in json.dumps(out) and not on_the_list()


@pytest.mark.parametrize("own", [False, True], ids=["no context", "own context"])
def test_a_piece_of_a_project_in_a_folder_is_taken_in_there(tmp_path, monkeypatch, capsys, own):
    """The repository has a queue of its own, with a piece of the same name."""
    repo, run_id = protected_run(tmp_path)
    sub = repo / "part b"
    sub.mkdir()
    if own:
        (sub / ".ccx").mkdir()
        (sub / ".ccx" / "context.md").write_text("b", encoding="utf-8")
    for root in (repo, sub):
        assert typed(capsys, "q", "add", "add ys", "--brief", "add ys", "--cwd", root)[0] == 0
    wq.update(sub, "q1", status="done", run=run_id, worktree=json.loads((paths().runs / run_id / "run.json").read_text(encoding="utf-8"))["cwd"])
    more_in_record(run_id, asked_in=str(sub), label="q:q1")
    monkeypatch.setenv("CLAUDECODE", "1")
    code, out = typed(capsys, "autonomy", "merge", run_id, "--apply")
    (row,) = on_the_list()
    assert out["kept_for_the_person"] is True and Path(row["folder"]).name == "part b", out
    nobody_leads(monkeypatch)
    code, out = typed(capsys, *shlex.split(row["line"])[1:])
    assert code == 0 and wq.load(sub)["items"]["q1"]["merged"] and not wq.load(repo)["items"]["q1"].get("merged"), out


def test_what_goes_into_a_linked_worktree_of_the_project_is_said_to_need_a_hand(tmp_path, monkeypatch, capsys):
    repo, run_id = protected_run(tmp_path)
    (repo / ".ccx").mkdir(exist_ok=True)
    (repo / ".ccx" / "context.md").write_text("x", encoding="utf-8")
    git(repo, "checkout", "-qb", "other")
    git(repo, "worktree", "add", "-q", str(linked := tmp_path / "linked"), "main")
    wt = make_worktree(linked, "20261025-000001-abcd")
    (paths().runs / "20261025-000001-abcd").mkdir()
    (wt / "a.py").write_text("x = 2\n", encoding="utf-8")
    rec = json.loads((paths().runs / run_id / "run.json").read_text(encoding="utf-8"))
    (paths().runs / "20261025-000001-abcd" / "run.json").write_text(json.dumps(
        {**rec, "run_id": "20261025-000001-abcd", "cwd": str(wt), "asked_in": str(linked)}), encoding="utf-8")
    monkeypatch.setenv("CLAUDECODE", "1")
    code, out = typed(capsys, "autonomy", "merge", "20261025-000001-abcd", "--apply")
    assert code == 2 and "commit what `git -C" in out["next"] and "merge --no-ff" in out["next"] and not on_the_list(), out


def test_a_queue_that_cannot_be_read_leaves_the_refusal_as_it_was(tmp_path, monkeypatch, capsys):
    repo, run_id = protected_run(tmp_path)
    monkeypatch.setattr(wq, "load", mock.Mock(side_effect=wq.QueueUnreadable("another program has it open")))
    monkeypatch.setenv("CLAUDECODE", "1")
    code, out = typed(capsys, "autonomy", "merge", run_id, "--apply")
    assert code == 2 and any("is protected" in x for x in out["why_not"]) and "cannot tell now" in out["next"] and not on_the_list(), out


def test_who_else_types_a_merge_into_a_protected_branch(tmp_path, monkeypatch, capsys):
    repo, run_id = protected_run(tmp_path)
    nobody_leads(monkeypatch)
    code, out = typed(capsys, "autonomy", "merge", run_id, "--apply")        # the person: told the line, no need to keep it
    assert code == 2 and f"`ccx q accept {run_id} --into-protected`" in out["next"] and "kept_for_the_person" not in out and not on_the_list()


def test_what_the_person_could_not_take_in_either_is_not_put_on_their_list(tmp_path, monkeypatch, capsys):
    repo, run_id = protected_run(tmp_path, check=False)
    monkeypatch.setenv("CLAUDECODE", "1")
    code, out = typed(capsys, "autonomy", "merge", run_id, "--apply")
    assert code == 2 and "did not end well" in out["next"] and not on_the_list(), out


def test_a_refusal_for_another_reason_stays_as_it_was(tmp_path, monkeypatch, capsys):
    repo, run_id = repo_with_run(tmp_path, lines=300)
    monkeypatch.setenv("CLAUDECODE", "1")
    code, out = typed(capsys, "autonomy", "merge", run_id, "--apply")
    assert code == 2 and "next" not in out and not on_the_list(), out
