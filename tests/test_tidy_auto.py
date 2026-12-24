"""`tidy.auto` (docs/tidy.md): old files are put away by the worker a session start sets off, once a day per project, more
carefully than by hand, and only when it was turned on."""
import json
import os
import subprocess
import sys
import time
from unittest import mock

import pytest

from ccx import archive_worker, guardrails, project, tidy
from ccx.config import Paths, load_config
from test_guardrails_1500 import _write_handoff
from test_tidy import DAY, REPO, printed, proj, report, text  # noqa: F401 (proj is a fixture)

ON = {"tidy": {"auto": True}}


@pytest.fixture(autouse=True)
def two_handoffs_stay(monkeypatch):
    monkeypatch.setitem(guardrails.prune_project.__kwdefaults__, "keep_handoffs", 2)


def handoffs(root, n: int, by="codex", to="claude", start=0) -> list:
    out = [_write_handoff(root, by, to, f"## Next\n- {i}\n", start + i + 1) for i in range(n)]
    seen = root / ".ccx" / "handoff.seen.json"
    had = json.loads(text(seen)) if seen.exists() else {}
    seen.write_text(json.dumps({**had, to: [*had.get(to, []), *(f.name for f in out)]}), encoding="utf-8")
    return out


def test_off_by_default_and_only_a_plain_true_turns_it_on(proj):  # noqa: F811
    root, p = proj
    a = report(root, "a.log")
    assert load_config(p)["tidy"]["auto"] is False
    for cfg in (load_config(p), {}, {"tidy": None}, {"tidy": {"auto": "false"}}, {"tidy": {"auto": 1}}):
        assert guardrails.tidy_now(p, root, cfg) is None
    assert a.exists() and not tidy.folder(root).exists()


def test_once_a_day_and_never_the_worktrees(proj):  # noqa: F811
    root, p = proj
    hs, a = handoffs(root, 25), report(root, "a.log")
    d = printed(p, root, "r-1")
    with mock.patch.object(guardrails, "_prune_worktrees", side_effect=AssertionError("worktrees")):
        out = guardrails.tidy_now(p, root, ON)
    assert (out["state"], out["handoffs"], out["reports"], out["runs"]) == ("done", 23, 1, 1), out
    assert not a.exists() and not (d / "events.0.log").exists() and [f.exists() for f in hs[-3:]] == [False, True, True]
    assert tidy.auto_last(root) == out
    b = report(root, "b.log")
    assert guardrails.tidy_now(p, root, ON) is None and b.exists()
    for at in (time.time() - DAY - 1, time.time() + 9 * DAY):          # a day later; a date that is wrong
        tidy.note_auto(root, {})
        (tidy.folder(root) / "auto.json").write_text(json.dumps({"at": at}), encoding="utf-8")
        assert guardrails.tidy_now(p, root, ON)["state"] == "done"
    assert not b.exists()


def test_few_handoffs_wait_until_there_are_more(proj):  # noqa: F811
    root, p = proj
    hs, a = handoffs(root, 21), report(root, "a.log")
    out = guardrails.tidy_now(p, root, ON)
    assert out["handoffs"] == 0 and all(f.exists() for f in hs) and not a.exists()      # 19 could go
    more = handoffs(root, 1, start=21)
    (tidy.folder(root) / "auto.json").unlink()
    assert guardrails.tidy_now(p, root, ON)["handoffs"] == 20 and more[0].exists()


@pytest.mark.parametrize("days, gone", [(29, False), (31, True)])
def test_the_limits_are_those_of_the_command(proj, days, gone):  # noqa: F811
    root, p = proj
    a, d = report(root, "a.log", days=days), printed(p, root, "r-1", days=days)
    guardrails.tidy_now(p, root, ON)
    assert (not a.exists(), not (d / "events.0.log").exists()) == (gone, gone)


def test_one_cut_off_is_not_begun_again_at_each_start(proj):  # noqa: F811
    root, p = proj
    with mock.patch.object(guardrails, "prune_project", side_effect=KeyboardInterrupt), pytest.raises(KeyboardInterrupt):
        guardrails.tidy_now(p, root, ON)
    assert tidy.auto_last(root)["state"] == "started" and guardrails.tidy_now(p, root, ON) is None


def test_a_second_start_at_the_same_time_leaves_it_to_the_first(proj):  # noqa: F811
    root, p = proj
    a = report(root, "a.log")
    with tidy.auto_lock(root):
        assert guardrails.tidy_now(p, root, ON) is None
    assert a.exists() and tidy.auto_last(root) is None
    lock = tidy.auto_lock

    def after_the_other(r):                 # the other one got through between the first look and the lock
        tidy.note_auto(r, {"state": "done"})
        return lock(r)
    with mock.patch.object(tidy, "auto_lock", side_effect=after_the_other):
        assert guardrails.tidy_now(p, root, ON) is None and a.exists()


@pytest.mark.parametrize("name", ["GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"])
def test_not_with_another_repository_named_in_the_environment(proj, monkeypatch, name):  # noqa: F811
    root, p = proj
    a = report(root, "a.log")
    monkeypatch.setenv(name, str(root))
    assert guardrails.tidy_now(p, root, ON) is None and a.exists()


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux lets a file name be any bytes")
def test_a_name_that_is_no_utf8_does_not_lose_the_note(proj):  # noqa: F811
    root, p = proj
    report(root, os.fsdecode(b"bad\xff.log"))
    out = guardrails.tidy_now(p, root, ON)
    assert out["state"] == "done" and out["errors_total"] == 1 and tidy.auto_last(root) == out
    assert not list(tidy.folder(root).glob("*.tmp"))


def test_the_newest_of_each_two_tools_stays(proj):  # noqa: F811
    root, p = proj
    old_pair = handoffs(root, 1, by="claude", to="codex")
    handoffs(root, 25, start=5)
    out = guardrails.tidy_now(p, root, ON)
    assert out["handoffs"] == 23 and old_pair[0].exists()
    kept = {k["name"]: k["reason"] for k in guardrails.prune_project(root, p, auto=True, keep_handoffs=2)["handoffs"]["kept"]}
    assert kept[old_pair[0].name] == "newest_of_pair"


def test_what_is_in_git_stays_and_so_does_all_when_git_does_not_say(tmp_path):
    root, p = tmp_path / "proj", Paths(tmp_path / "hub")
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    project.init(root)
    hs, a, b = handoffs(root, 25), report(root, "a.log"), report(root, "b.log")
    subprocess.run(["git", "add", "-f", str(hs[0]), str(a)], cwd=root, check=True)
    with mock.patch.object(guardrails, "_tracked", return_value=None):
        out = guardrails.tidy_now(p, root, ON)
    assert (out["handoffs"], out["reports"]) == (0, 0) and b.exists()
    (tidy.folder(root) / "auto.json").unlink()
    out = guardrails.tidy_now(p, root, ON)
    assert (out["handoffs"], out["reports"]) == (22, 1) and hs[0].exists() and a.exists() and not b.exists()
    assert subprocess.run(["git", "status", "--porcelain"], cwd=root, capture_output=True, text=True).stdout.count(" D ") == 0


def test_a_clone_in_the_reports_and_a_handoff_whose_items_are_in_git_stay(tmp_path):
    root, p = tmp_path / "proj", Paths(tmp_path / "hub")
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    project.init(root)
    hs, src, a = handoffs(root, 25), report(root, "clone/src/a.py"), report(root, "R\u00e9sum\u00e9.log")
    subprocess.run(["git", "init", "-q"], cwd=root / ".ccx" / "reports" / "clone", check=True)
    bare = root / ".ccx" / "reports" / "mirror.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    for f in bare.rglob("*"):
        os.utime(f, (1, 1))
    items = hs[0].with_name(hs[0].stem + ".items.json")
    items.write_text("{}", encoding="utf-8")
    subprocess.run(["git", "add", "-f", str(items)], cwd=root, check=True)
    real = guardrails._tracked          # as git may spell it: other capitals, the accents composed or not
    with mock.patch.object(guardrails, "_tracked", side_effect=lambda d: real(d) | {"re\u0301sume\u0301.log"}):
        out = guardrails.tidy_now(p, root, ON)
    assert (out["handoffs"], out["reports"]) == (22, 0), out
    assert all(f.exists() for f in (hs[0], items, src, a))


def test_a_linked_worktree_is_left_as_it_is(tmp_path):
    root, p, wt = tmp_path / "proj", Paths(tmp_path / "hub"), tmp_path / "wt"
    root.mkdir()

    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=root, check=True, capture_output=True)
    git("init", "-q")
    project.init(root)
    git("add", "-f", ".ccx/context.md")
    git("commit", "-qm", "x")
    git("worktree", "add", "-q", str(wt))
    a, b = report(root, "a.log"), report(wt, "b.log")
    assert guardrails.tidy_now(p, wt, ON) is None
    assert a.exists() and b.exists() and not tidy.folder(wt).exists()
    git("rm", "-q", "--cached", ".ccx/context.md")
    (wt / ".ccx" / "context.md").unlink()                               # then it is the main checkout's project
    assert guardrails.tidy_now(p, wt, ON)["reports"] == 1 and not a.exists() and b.exists()


def test_a_failure_is_noted_and_not_tried_again_at_each_start(proj):  # noqa: F811
    root, p = proj
    with mock.patch.object(guardrails, "prune_project", side_effect=OSError("disk full")) as run:
        out = guardrails.tidy_now(p, root, ON)
        assert out["error"] == "disk full" and tidy.auto_last(root) == out
        assert guardrails.tidy_now(p, root, ON) is None
        assert run.call_count == 1


def test_not_in_a_folder_that_is_no_project(tmp_path):
    assert guardrails.tidy_now(Paths(tmp_path / "hub"), tmp_path, ON) is None
    assert not list(tmp_path.glob("**/archives"))


@pytest.mark.parametrize("on", [True, False])
def test_the_worker_of_a_session_start_does_it_for_the_folder_it_started_in(proj, on):  # noqa: F811
    root, p = proj
    a = report(root, "a.log")
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)      # (the switch for late reviews is another one)
    p.user_tiers.write_text(f"[tidy]\nauto = {str(on).lower()}\n[review]\nlate = {str(not on).lower()}\n", encoding="utf-8")
    with mock.patch.object(archive_worker.subprocess, "Popen") as start, mock.patch.object(archive_worker.threading, "Thread"), \
            mock.patch.dict(os.environ), mock.patch.object(archive_worker.os, "getcwd", return_value=str(root / ".ccx")):
        os.environ.pop("CCX_NO_START_ARCHIVE", None)
        assert archive_worker.schedule(p)
    r = subprocess.run(start.call_args.args[0], cwd=start.call_args.kwargs["cwd"], capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout == r.stderr == ""
    assert a.exists() is not on and (tidy.auto_last(root) is not None) is on
    r = subprocess.run([sys.executable, str(REPO / "ccx.py"), "project", "prune", "--cwd", str(root), "--no-worktrees"],
                       capture_output=True, text=True, encoding="utf-8", env={**os.environ, "CCX_HUB": str(p.hub)})
    auto = json.loads(r.stdout)["auto"]
    assert auto["on"] is on and (auto["last"]["reports"] == 1 if on else "last" not in auto)


@pytest.mark.parametrize("bad", ["{", "", "[]"])
def test_what_came_back_is_not_taken_again_when_the_list_of_it_is_damaged(proj, bad):  # noqa: F811
    root, p = proj
    a, b = report(root, "a.log"), report(root, "b.log")
    name = guardrails.tidy_now(p, root, ON)["pack"]
    tidy.bring_back(root, p.runs, name)
    d = printed(p, root, "r-1")
    listed = tidy.folder(root) / "restored.json"
    listed.write_text(bad, encoding="utf-8")

    def next_day():
        (tidy.folder(root) / "auto.json").unlink()
        return guardrails.tidy_now(p, root, ON)
    out = next_day()
    assert out["state"] == "failed" and str(listed) in out["error"] and "Once you remove" in out["error"], out
    assert a.exists() and b.exists() and (d / "events.0.log").exists() and text(listed) == bad
    looked = guardrails.prune_project(root, p, prune_worktrees=False)       # by hand: said, and the list is there to look at
    assert [e["name"] for e in looked["handoffs"]["errors"]] == ["restored.json"] and len(looked["reports"]["candidates"]) == 2
    # Bringing something back writes the list anew: the damaged one is kept, and what it named is still not known.
    tidy.bring_back(root, p.runs, name)
    (kept,) = tidy.folder(root).glob("restored.json.bad-*")
    assert text(kept) == bad and len(json.loads(text(listed))) == 2
    listed.write_text("{}", encoding="utf-8")
    assert next_day()["state"] == "failed" and a.exists()
    os.utime(kept, (time.time() - 31 * DAY,) * 2)                           # all it can name came back before that
    assert next_day()["state"] == "done" and not a.exists()


@pytest.mark.parametrize("from_call", [1, 2])
def test_what_came_back_is_not_taken_again_while_the_list_of_it_cannot_be_read(proj, monkeypatch, from_call):  # noqa: F811
    root, p = proj
    a = report(root, "a.log")
    tidy.bring_back(root, p.runs, guardrails.tidy_now(p, root, ON)["pack"])
    (tidy.folder(root) / "auto.json").unlink()
    listed, read, asked = tidy.folder(root) / "restored.json", tidy.tailread.read_json, []

    report(root, "b.log")                       # something to put away, so that it is asked a second time

    def refuse(path):                           # from the start, or once the pack is ready
        if path == listed:
            asked.append(1)
            if len(asked) >= from_call:
                raise PermissionError(13, "in use", str(path))
        return read(path)
    monkeypatch.setattr(tidy.tailread, "read_json", refuse)
    out = guardrails.tidy_now(p, root, ON)
    assert a.exists() and (root / ".ccx" / "reports" / "b.log").exists() and len(asked) == from_call, out
    said = out["error"] if from_call == 1 else out["errors"][0]["error"]
    assert out["state"] == ("failed" if from_call == 1 else "done") and "cannot be read" in said and "remove" not in said, out


def test_a_restore_that_is_cut_off_has_named_the_files_already(proj, monkeypatch):  # noqa: F811
    root, p = proj
    a, b = report(root, "a.log"), report(root, "b.log")
    name, back = guardrails.tidy_now(p, root, ON)["pack"], tidy.packs.restore

    def cut(*args, **kw):
        back(*args, **kw)
        raise KeyboardInterrupt
    monkeypatch.setattr(tidy.packs, "restore", cut)
    with pytest.raises(KeyboardInterrupt):
        tidy.bring_back(root, p.runs, name)
    (tidy.folder(root) / "auto.json").unlink()
    assert guardrails.tidy_now(p, root, ON)["state"] == "done" and a.exists() and b.exists()


def test_the_list_is_there_when_the_settings_cannot_be_read(proj):  # noqa: F811
    root, p = proj
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
    p.user_tiers.write_text("[tidy\n", encoding="utf-8")
    r = subprocess.run([sys.executable, str(REPO / "ccx.py"), "project", "prune", "--cwd", str(root)],
                       capture_output=True, text=True, encoding="utf-8", env={**os.environ, "CCX_HUB": str(p.hub)})
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["auto"]["on"] is False and json.loads(r.stdout)["auto"]["error"]
