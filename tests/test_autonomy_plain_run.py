"""L0 ("propose only") also holds for a plain `ccx run` and `ccx q run`: no --project, no --autonomy. At L1 and L2
a plain run goes on as before. Real CLI in a subprocess, fake agents."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pytest  # noqa: E402
from test_ccx import read_fake_calls  # noqa: E402
from test_projects import catalog, run_ccx, run_env  # noqa: E402

from ccx import autonomy, projects  # noqa: E402
from ccx.config import paths  # noqa: E402
from ccx.settings import set_setting  # noqa: E402

RUN = ("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--review", "off")


def calls(tmp_path):
    return read_fake_calls(tmp_path / "calls.jsonl")


def work(tmp_path):
    d = tmp_path / "work"
    d.mkdir()
    return d


def queue_one(env, d):
    code, out = run_ccx(env, "q", "add", "rename foo", "--brief", "rename foo to bar in a.py", "--to", "codex",
                        "--mode", "read", "--minutes", "5", "--cwd", str(d))
    assert code == 0, out


def batch(env, tmp_path, *more, **tasks):
    """`ccx batch` of these tasks, {id: folder}: a medium one that is named and only reads, unless `tasks` says otherwise."""
    f = tmp_path / "plan.json"
    f.write_text(json.dumps({"tasks": [
        {"id": i, "to": "codex", "tier": "T1", "mode": "read", "review": "off", "brief": f"explain a.py for {i}",
         **(t if isinstance(t, dict) else {"cwd": str(t)})} for i, t in tasks.items()]}), encoding="utf-8")
    return run_ccx(env, "batch", str(f), "--from", "claude", *more)


def level(tmp_path, value):
    set_setting(paths(), "autonomy.level", value)


def test_l0_plain_run_dispatches_nothing_in_write_and_read_mode(tmp_path):
    level(tmp_path, "L0")
    env, d = run_env(tmp_path), work(tmp_path)
    for mode in ("write", "read"):
        code, out = run_ccx(env, *RUN, "--mode", mode, "--cwd", str(d), "rename foo to bar in a.py")
        assert code == 0 and out["delegated"] is False and "L0" in out["why"], out
        assert out["autonomy"]["level"] == "L0" and "--approved" in out["next"]
    assert not calls(tmp_path)


def test_l0_plain_run_goes_with_approved(tmp_path):
    level(tmp_path, "L0")
    env, d = run_env(tmp_path), work(tmp_path)
    code, out = run_ccx(env, *RUN, "--mode", "read", "--approved", "--cwd", str(d), "explain a.py")
    assert code == 0 and out.get("delegated") is not False and len(calls(tmp_path)) == 1, out


def test_l0_dry_run_still_shows_the_plan(tmp_path):
    level(tmp_path, "L0")
    env, d = run_env(tmp_path), work(tmp_path)
    code, out = run_ccx(env, *RUN, "--mode", "write", "--dry-run", "--cwd", str(d), "rename foo to bar in a.py")
    assert code == 0 and "autonomy" not in out and not calls(tmp_path), out


def test_l0_q_run_starts_no_item_and_says_why(tmp_path):
    level(tmp_path, "L0")
    env, d = run_env(tmp_path), work(tmp_path)
    queue_one(env, d)
    code, out = run_ccx(env, "q", "run", "--max", "1", "--from", "claude", "--cwd", str(d))
    assert code == 0 and out["delegated"] is False and "L0" in out["why"] and "--approved" in out["next"], out
    assert out["autonomy"]["source"] == "config"
    assert not calls(tmp_path)


def test_l0_q_run_goes_with_approved(tmp_path):
    level(tmp_path, "L0")
    env, d = run_env(tmp_path), work(tmp_path)
    queue_one(env, d)
    code, out = run_ccx(env, "q", "run", "--max", "1", "--from", "claude", "--approved", "--cwd", str(d))
    assert code == 0 and out.get("delegated") is not False and len(calls(tmp_path)) == 1, out


def test_l0_batch_starts_nothing_and_says_what_waits(tmp_path):
    level(tmp_path, "L0")
    env, d = run_env(tmp_path), work(tmp_path)
    code, out = batch(env, tmp_path, a=d, b={"cwd": str(d), "mode": "write"})
    assert code == 0 and out["delegated"] is False and "L0" in out["why"] and "--approved" in out["next"], out
    assert out["autonomy"]["level"] == "L0" and [(t["id"], t["mode"]) for t in out["plan"]["tasks"]] == [("a", "read"), ("b", "write")]
    assert "of its" not in out["why"] and not calls(tmp_path)
    for more in (["--force"], ["--merge"], ["--lanes", "2"]):               # past the size of a task, not past the level
        code, out = batch(env, tmp_path, *more, a=d)
        assert code == 0 and out["delegated"] is False and not calls(tmp_path), out


def test_l0_batch_goes_with_approved_and_the_yes_is_written_down_once(tmp_path):
    level(tmp_path, "L0")
    env, d = run_env(tmp_path), work(tmp_path)
    code, out = batch(env, tmp_path, "--approved", a=d, b=d)
    assert code == 0 and [r["ok"] for r in out["results"]] == [True, True] and len(calls(tmp_path)) == 2, out
    said = (paths().state / "grants.jsonl").read_text(encoding="utf-8")
    assert said.count("flag:--approved") == 1 and "plan_sha256" in said
    code, out = batch(env, tmp_path, "--approved", "--lanes", "2", "--merge", a=d)     # refused before a yes is used
    assert code == 2 and (paths().state / "grants.jsonl").read_text(encoding="utf-8") == said, out


def test_a_batch_waits_whole_when_one_of_its_folders_is_l0(tmp_path):
    level(tmp_path, "L2")
    env, d, other = run_env(tmp_path), work(tmp_path), tmp_path / "other"
    (other / ".ccx").mkdir(parents=True)
    (other / ".ccx" / "autonomy.toml").write_text('level = "L0"\n', encoding="utf-8")
    code, out = batch(env, tmp_path, a=d, b=other)
    assert code == 0 and out["delegated"] is False and "1 of its 2 tasks" in out["why"], out
    assert [t["id"] for t in out["plan"]["tasks"]] == ["b"] and not calls(tmp_path)
    code, out = batch(env, tmp_path, a=d)
    assert code == 0 and "autonomy" not in out and len(calls(tmp_path)) == 1, out


def test_a_batch_of_which_nothing_would_start_asks_for_no_yes(tmp_path):
    level(tmp_path, "L0")
    env, d = run_env(tmp_path), work(tmp_path)
    code, out = batch(env, tmp_path, a={"to": "auto", "tier": "T0", "cwd": str(d), "brief": "fix a typo"})
    assert code == 0 and [t["id"] for t in out["do_yourself"]] == ["a"] and out["results"] == [], out


def test_at_l1_a_batch_goes_as_before_also_to_change_files(tmp_path):
    env, d = run_env(tmp_path), work(tmp_path)
    env["FAKE_TOUCH"] = "1"
    code, out = batch(env, tmp_path, a={"cwd": str(d), "mode": "write"})
    assert code == 0 and "autonomy" not in out and len(calls(tmp_path)) == 1, out


def test_default_l1_plain_write_run_still_goes(tmp_path):
    env, d = run_env(tmp_path), work(tmp_path)
    env["FAKE_TOUCH"] = "1"
    code, out = run_ccx(env, *RUN, "--mode", "write", "--cwd", str(d), "rename foo to bar in a.py")
    assert code == 0 and "autonomy" not in out and len(calls(tmp_path)) == 1, out


def test_project_file_l0_stops_a_plain_run_and_q_run_when_config_is_l2(tmp_path):
    level(tmp_path, "L2")
    env, d = run_env(tmp_path), work(tmp_path)
    (d / ".ccx").mkdir()
    (d / ".ccx" / "autonomy.toml").write_text('level = "L0"\n', encoding="utf-8")
    code, out = run_ccx(env, *RUN, "--mode", "read", "--cwd", str(d), "explain a.py")
    assert code == 0 and out["delegated"] is False and out["autonomy"]["source"] == "project .ccx/autonomy.toml", out
    queue_one(env, d)
    code, out = run_ccx(env, "q", "run", "--max", "1", "--from", "claude", "--cwd", str(d))
    assert code == 0 and out["delegated"] is False and out["autonomy"]["level"] == "L0", out
    assert not calls(tmp_path)


# ---- the folder a run starts in is a subfolder of the project ----

def repo(tmp_path):
    r = tmp_path / "repo"
    (r / "src").mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=r, check=True)
    return r


def both_stop(tmp_path, cwd, source):
    env = run_env(tmp_path)
    code, out = run_ccx(env, *RUN, "--mode", "read", "--cwd", str(cwd), "explain a.py")
    assert code == 0 and out["delegated"] is False and out["autonomy"]["source"] == source, out
    code, out = batch(env, tmp_path, a=cwd)
    assert code == 0 and out["delegated"] is False and out["autonomy"]["source"] == source, out
    queue_one(env, cwd)
    code, out = run_ccx(env, "q", "run", "--max", "1", "--from", "claude", "--cwd", str(cwd))
    assert code == 0 and out["delegated"] is False and out["autonomy"]["level"] == "L0", out
    assert not calls(tmp_path)


def test_project_file_at_the_repo_top_counts_from_a_subfolder(tmp_path):
    level(tmp_path, "L2")
    r = repo(tmp_path)
    (r / ".ccx").mkdir()
    (r / ".ccx" / "autonomy.toml").write_text('level = "L0"\n', encoding="utf-8")
    both_stop(tmp_path, r / "src", "project .ccx/autonomy.toml")


def test_hub_project_level_counts_from_a_subfolder(tmp_path):
    level(tmp_path, "L2")
    catalog(tmp_path)
    autonomy.set_level(paths(), "L0", "desk-pet")
    both_stop(tmp_path, tmp_path / "ws" / "group" / "desk-pet", "hub project")
    sub = tmp_path / "ws" / "group" / "desk-pet" / "src"
    sub.mkdir()
    both_stop(tmp_path, sub, "hub project")


def test_a_relative_cwd_is_not_taken_for_a_project_name(tmp_path):
    level(tmp_path, "L0")
    catalog(tmp_path)
    autonomy.set_level(paths(), "L2", "notes-site")     # the catalog project of that name is at L2
    where = tmp_path / "elsewhere"
    (where / "notes-site").mkdir(parents=True)          # a folder of the same name, not that project
    env = run_env(tmp_path)
    r = subprocess.run([sys.executable, str(Path(__file__).resolve().parent.parent / "ccx.py"), *RUN, "--mode",
                        "read", "--cwd", "notes-site", "x"], capture_output=True, text=True, encoding="utf-8",
                       env=env, cwd=where)
    assert '"delegated": false' in r.stdout and not calls(tmp_path), r.stdout + r.stderr


def commit_repo(r):
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
    (r / "a.txt").write_text("a", encoding="utf-8")
    subprocess.run([*git, "add", "a.txt"], cwd=r, check=True)
    subprocess.run([*git, "commit", "-qm", "init"], cwd=r, check=True)


def worktree(tmp_path):
    r = repo(tmp_path)
    commit_repo(r)
    w = tmp_path / "w"
    subprocess.run(["git", "worktree", "add", "-q", str(w), "-b", "side"], cwd=r, check=True)
    (w / "src").mkdir()
    return r, w


def test_a_worktrees_own_project_file_counts(tmp_path):
    level(tmp_path, "L2")
    r, w = worktree(tmp_path)                           # the main checkout has no file
    (w / ".ccx").mkdir()
    (w / ".ccx" / "autonomy.toml").write_text('level = "L0"\n', encoding="utf-8")
    both_stop(tmp_path, w, "project .ccx/autonomy.toml")
    both_stop(tmp_path, w / "src", "project .ccx/autonomy.toml")


def test_the_main_checkouts_project_file_counts_in_a_worktree(tmp_path):
    level(tmp_path, "L2")
    r, w = worktree(tmp_path)
    (r / ".ccx").mkdir()
    (r / ".ccx" / "autonomy.toml").write_text('level = "L0"\n', encoding="utf-8")
    both_stop(tmp_path, w, "project .ccx/autonomy.toml")


def test_a_project_file_that_is_a_folder_means_l0(tmp_path):
    level(tmp_path, "L2")
    d = work(tmp_path)
    (d / ".ccx" / "autonomy.toml").mkdir(parents=True)
    both_stop(tmp_path, d, "project .ccx/autonomy.toml")


def test_a_whole_number_level_in_the_project_file_counts(tmp_path):
    level(tmp_path, "L2")
    d = work(tmp_path)
    (d / ".ccx").mkdir()
    (d / ".ccx" / "autonomy.toml").write_text("level = 0\n", encoding="utf-8")
    both_stop(tmp_path, d, "project .ccx/autonomy.toml")


# ---- a project file that cannot be read means the strictest level ----

def test_broken_project_file_means_l0(tmp_path):
    level(tmp_path, "L2")
    d = work(tmp_path)
    (d / ".ccx").mkdir()
    (d / ".ccx" / "autonomy.toml").write_text("level = L0\n", encoding="utf-8")   # no quotes: not TOML
    env = run_env(tmp_path)
    code, out = run_ccx(env, *RUN, "--mode", "read", "--cwd", str(d), "explain a.py")
    assert code == 0 and out["delegated"] is False and out["autonomy"]["level"] == "L0", out
    assert not calls(tmp_path)


# ---- --bg ----

def runs(tmp_path):
    d = tmp_path / "hub" / "ccx" / "runs"
    return [x for x in d.iterdir()] if d.exists() else []


@pytest.mark.parametrize("first", [PermissionError(13, "busy"), '{"n":1}\n{"n":'])
def test_plain_log_waits_for_a_complete_read_and_counts_duplicates(tmp_path, first):
    (tmp_path / "calls.jsonl").touch()
    with mock.patch.object(Path, "read_text", side_effect=[first, '{"n":1}\n{"n":1}\n']) as read, \
            mock.patch("time.sleep"):
        assert len(calls(tmp_path)) == 2
    assert read.call_count == 2


def test_plain_log_persistent_denial_is_not_an_empty_log(tmp_path):
    (tmp_path / "calls.jsonl").touch()
    with mock.patch.object(Path, "read_text", side_effect=PermissionError(13, "busy")) as read, \
            mock.patch("time.sleep"), pytest.raises(PermissionError):
        calls(tmp_path)
    assert 1 < read.call_count <= 30


def wait_calls(tmp_path, n, limit=90):
    end = time.time() + limit
    while time.time() < end and len(calls(tmp_path)) < n:
        time.sleep(0.5)
    time.sleep(2)                       # a second dispatch, if there were one, would show by now
    return len(calls(tmp_path))


def test_l0_run_bg_starts_nothing_and_with_approved_once(tmp_path):
    level(tmp_path, "L0")
    env, d = run_env(tmp_path), work(tmp_path)
    code, out = run_ccx(env, *RUN, "--mode", "read", "--bg", "--cwd", str(d), "explain a.py")
    assert code == 0 and out["delegated"] is False, out
    assert not runs(tmp_path) and not calls(tmp_path)
    code, out = run_ccx(env, *RUN, "--mode", "read", "--bg", "--approved", "--cwd", str(d), "explain a.py")
    assert code == 0 and out.get("delegated") is not False, out
    assert wait_calls(tmp_path, 1) == 1


def test_l0_q_run_bg_starts_nothing_and_with_approved_once(tmp_path):
    level(tmp_path, "L0")
    env, d = run_env(tmp_path), work(tmp_path)
    queue_one(env, d)
    code, out = run_ccx(env, "q", "run", "--max", "1", "--from", "claude", "--bg", "--cwd", str(d))
    assert code == 0 and out["delegated"] is False and "state" not in out, out
    assert not runs(tmp_path) and not calls(tmp_path)
    code, out = run_ccx(env, "q", "run", "--max", "1", "--from", "claude", "--bg", "--approved", "--cwd", str(d))
    assert code == 0 and out.get("state") == "started", out
    assert wait_calls(tmp_path, 1) == 1


def test_l0_q_run_names_the_ready_pieces(tmp_path):
    level(tmp_path, "L0")
    env, d = run_env(tmp_path), work(tmp_path)
    queue_one(env, d)
    code, out = run_ccx(env, "q", "run", "--from", "claude", "--cwd", str(d))
    assert out["plan"]["ready"][0]["id"] == "q1", out


def test_l0_q_run_names_a_piece_the_run_would_release(tmp_path):
    """Its dependency was accepted, but the queue was busy before that reached this one (#1629)."""
    from ccx import queue as wq
    level(tmp_path, "L0")
    env, d = run_env(tmp_path), work(tmp_path)
    queue_one(env, d)
    wq.add(d, "after", "look", deps=["q1"])
    wq.update(d, "q2", status="dep_blocked", blocked_by=["q1"])
    wq.update(d, "q1", status="done", verdict=True)
    code, out = run_ccx(env, "q", "run", "--from", "claude", "--cwd", str(d))
    assert [x["id"] for x in out["plan"]["ready"]] == ["q2"], out


def test_l0_q_resume_names_what_it_would_continue(tmp_path):
    from ccx import queue as wq
    level(tmp_path, "L0")
    env, d = run_env(tmp_path), work(tmp_path)
    queue_one(env, d)
    wq.update(d, "q1", status="doing")
    code, out = run_ccx(env, "q", "resume", "--from", "claude", "--cwd", str(d))
    assert code == 0 and out["delegated"] is False and out["plan"]["resume"] == ["q1"], out


def test_a_project_file_that_is_not_utf8_means_l0(tmp_path):
    level(tmp_path, "L2")
    d = work(tmp_path)
    (d / ".ccx").mkdir()
    (d / ".ccx" / "autonomy.toml").write_bytes(b"\xff\xfel\x00e\x00v\x00")   # UTF-16 with a BOM, as PowerShell writes
    env = run_env(tmp_path)
    code, out = run_ccx(env, *RUN, "--mode", "read", "--cwd", str(d), "explain a.py")
    assert code == 0 and out["delegated"] is False and out["autonomy"]["level"] == "L0", out
    assert not calls(tmp_path)


@pytest.mark.parametrize("broken", ["file", "folder"])
def test_a_dangling_link_for_the_project_file_means_l0(tmp_path, broken):
    level(tmp_path, "L2")
    d = work(tmp_path)
    if broken == "file":
        (d / ".ccx").mkdir()
        link = d / ".ccx" / "autonomy.toml"
    else:
        link = d / ".ccx"
    gone = tmp_path / "nowhere"
    try:
        os.symlink(gone, link)
    except (OSError, NotImplementedError):
        if broken == "file" or os.name != "nt":
            pytest.skip("no permission to make a link here")
        gone.mkdir()                    # Windows without the symlink right: a folder junction, then its target goes
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(gone)], check=True, capture_output=True)
        gone.rmdir()
    code, out = run_ccx(run_env(tmp_path), *RUN, "--mode", "read", "--cwd", str(d), "explain a.py")   # no queue here
    assert code == 0 and out["delegated"] is False and out["autonomy"]["level"] == "L0", out
    assert not calls(tmp_path)


def test_git_tops_skips_lines_that_are_not_paths(tmp_path):
    from ccx.autonomy import _tops_from
    top, common = str(tmp_path / "w"), str(tmp_path / "main" / ".git")
    for text in (f"{top}\n{common}\n", f"--path-format=absolute\n{top}\n{common}\n"):    # git before 2.31 echoes it
        assert _tops_from(text) == [Path(top), tmp_path / "main"]
    assert _tops_from(f"{top}\n{tmp_path / 'r' / '.git'}\n") == [Path(top), tmp_path / "r"]
    assert _tops_from("") == []


def test_a_folder_that_was_another_projects_path_gets_no_leave_from_it(tmp_path):
    level(tmp_path, "L0")
    catalog(tmp_path)
    alias = tmp_path / "alias"
    alias.mkdir()
    cat = projects.load(paths())
    for e in cat["projects"]:
        if e["name"] == "desk-pet":
            e["also_at"] = [str(alias)]
    projects.save(paths(), cat)
    autonomy.set_level(paths(), "L2", "desk-pet", True)
    both_stop(tmp_path, alias, "config")
    with pytest.raises(ValueError, match="no single project"):
        autonomy.set_level(paths(), "L1", str(alias))
    now = autonomy.level_for(str(alias), paths())
    assert (now["level"], now["auto_merge"]) == ("L0", False) and now["project"] != "desk-pet"
    assert autonomy.level_for("desk-pet", paths())["level"] == "L2"


def test_a_catalog_entry_found_by_another_path_brings_its_own_project_file(tmp_path):
    level(tmp_path, "L2")
    catalog(tmp_path)
    pet = tmp_path / "ws" / "group" / "desk-pet"
    (pet / ".ccx").mkdir(exist_ok=True)
    (pet / ".ccx" / "autonomy.toml").write_text('level = "L0"\n', encoding="utf-8")
    alias = tmp_path / "alias"
    alias.mkdir()
    cat = projects.load(paths())
    for e in cat["projects"]:
        if e["name"] == "desk-pet":
            e["also_at"] = [str(alias)]
    projects.save(paths(), cat)
    both_stop(tmp_path, alias, "project .ccx/autonomy.toml")
