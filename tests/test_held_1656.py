"""What ccx stopped until a person has looked (ccx/holds.py, `ccx held`). No git is started: the repositories are made
by hand."""
import io
import json
import os
import re
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import cli, holds  # noqa: E402

MORE = {"look_at": "the/file", "names": ["core.pager"], "why": "a run changed it"}


def git_folder(path):
    """What git takes for one."""
    for d in ("objects", "refs"):
        (path / d).mkdir(parents=True)
    (path / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("CCX_HUB", str(tmp_path / "hub"))
    for k in [k for k in os.environ if re.match(r"CLAUDE|CODEX|CCX_(?!HUB)", k)]:
        monkeypatch.delenv(k)
    root = tmp_path / "work"
    (root / "deep" / "er").mkdir(parents=True)
    own = root / ".git" / "worktrees" / "wt"
    own.mkdir(parents=True)
    (own / "HEAD").write_text("0" * 40 + "\n", encoding="utf-8")
    git_folder(root / ".git")
    (own / "commondir").write_text("../..\n", encoding="utf-8")
    (tmp_path / "wt").mkdir()
    (tmp_path / "wt" / ".git").write_text(f"gitdir: {own}\n", encoding="utf-8")
    git_folder(tmp_path / "other" / ".git")
    return root


def typed(*argv, answer="y\n", tty=True):
    line = io.StringIO(answer)
    line.isatty = lambda: tty
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(sys, "stdin", line), redirect_stdout(out), redirect_stderr(err):
        rc = cli.main(["held", *argv])
    return rc, out.getvalue(), err.getvalue()


def test_a_hold_is_for_one_kind_in_one_repository_with_its_worktrees(repo):
    holds.hold("git", repo / "deep", run_id="r1", **MORE)
    for place in (repo, repo / "deep" / "er", repo / ".git", repo.parent / "wt"):
        assert holds.held(place, "git")["run_id"] == "r1", place
    assert not holds.held(repo.parent / "other", "git")
    assert not holds.held(repo, "another kind")
    with pytest.raises(holds.Held, match=r"a run changed it \(core.pager\).*the/file.*ccx held .*work.* --ok"):
        holds.free(repo, "git")
    holds.free(repo.parent / "other")


def test_outside_git_it_is_for_the_folder(repo):
    plain = repo.parent / "plain"
    plain.mkdir()
    holds.hold("git", plain, **MORE)
    assert holds.held(plain) and not holds.held(repo.parent)


def test_a_worktree_led_elsewhere_is_held_with_the_repository_it_was_in(repo):
    wt = repo.parent / "wt"
    (wt / ".git").write_text(f"gitdir: {repo.parent / 'other' / '.git'}\n", encoding="utf-8")
    holds.hold("git", wt, repo=(repo / ".git").resolve(), **MORE)
    assert all(holds.held(x) for x in (wt, repo, repo.parent / "other"))


def test_a_git_folder_that_is_no_repository_does_not_hide_the_held_one_around_it(repo):
    holds.hold("git", repo, **MORE)
                            # git passes over it, also with a HEAD
    git_folder(repo / "deep" / ".git")
    (repo / "deep" / ".git" / "HEAD").write_text("refs/heads/main\n", encoding="utf-8")
    (repo / "deep" / "er" / ".git").write_bytes(b"\xff\xfe")
    assert holds.held(repo / "deep" / "er")
    holds.holds()[0]["file"].unlink()
    holds.hold("git", repo / "deep" / "er", **MORE)          # and the hold is for the one git takes
    assert holds.held(repo) and holds.repo_dirs(repo / "deep" / "er")[0] == repo.resolve()


def test_a_linked_git_folder_and_another_case_are_the_same_place(repo):
    (repo / ".git").rename(repo.parent / "store")
    try:
        (repo / ".git").symlink_to(repo.parent / "store", target_is_directory=True)
    except OSError:
        pytest.skip("this system makes no symbolic links")
    wt = repo.parent / "wt"
    (wt / ".git").write_text(f"gitdir: {repo.parent / 'store' / 'worktrees' / 'wt'}\n", encoding="utf-8")
    for here, there in ((repo, wt), (wt, repo)):
        holds.hold("git", here, **MORE)
        assert holds.held(there)
        holds.holds()[0]["file"].unlink()
    f = holds.hold("git", repo, **MORE) or holds.holds()[0]["file"]
    f.write_text(f.read_text(encoding="utf-8").replace("work", "WORK").replace("store", "STORE"), encoding="utf-8")
    assert holds.held(repo)


def test_a_git_file_that_leads_nowhere_can_be_held_too(repo):
    (repo / "deep" / ".git").write_bytes(b"gitdir: a\0b")
    holds.hold("git", repo / "deep", **MORE)
    assert holds.held(repo / "deep")


def test_git_dir_in_the_environment_and_a_submodule_count(repo, monkeypatch):
    sub = repo / ".git" / "modules" / "lib"
    git_folder(sub)
    (repo / "lib").mkdir()
    (repo / "lib" / ".git").write_text("gitdir: ../.git/modules/lib\n", encoding="utf-8")
    holds.hold("git", repo / "lib", **MORE)
    assert holds.held(repo)                                  # `git status` there starts git in the submodule
    assert not holds.held(repo.parent / "other")
    monkeypatch.setenv("GIT_DIR", str(sub))
    assert holds.held(repo.parent / "other")
    holds.holds()[0]["file"].unlink()
    monkeypatch.setenv("GIT_DIR", str(repo.parent / "wt" / ".git"))
    assert not holds.held(repo.parent / "other")
    holds.hold("git", repo.parent, **MORE)                   # for the repository git takes by the variable
    monkeypatch.delenv("GIT_DIR")
    assert holds.held(repo)
    monkeypatch.setenv("GIT_DIR", str(repo.parent / "wt" / ".git"))
    assert holds.held(repo.parent.parent)


def test_a_renamed_repository_stays_held(repo):
    holds.hold("git", repo, **MORE)
    repo.rename(repo.parent / "work-old")
    assert holds.held(repo.parent / "work-old") and not holds.held(repo.parent / "other")


@pytest.mark.skipif(os.name == "nt" or sys.platform == "darwin", reason="a name there is always text")
def test_a_folder_name_that_is_no_text(repo):
    odd = repo.parent / os.fsdecode(b"caf\xe9")
    odd.mkdir()
    holds.hold("git", odd, **MORE)
    assert holds.held(odd)
    assert json.loads(typed(str(odd))[1])["held"]
    assert typed("--ok")[0] == 0 and not holds.holds()


@pytest.mark.parametrize("closed", [".", ".git"])
def test_a_folder_that_cannot_be_searched(repo, monkeypatch, closed):
    """As Python 3.11 to 3.13 do it: is_dir and is_file raise there."""
    inside = str((repo / closed).resolve())
    for name in ("is_dir", "is_file"):
        real = getattr(Path, name)

        def refuse(self, *a, real=real, **k):
            if str(self).startswith(inside + os.sep):
                raise PermissionError(13, "no", str(self))
            return real(self, *a, **k)
        monkeypatch.setattr(Path, name, refuse)
    holds.hold("git", repo, repo=repo / ".git", **MORE)
    assert len(holds.holds()) == 1 and holds.held(repo)
    monkeypatch.undo()


def test_the_command_in_the_message_finds_the_hold(repo):
    wt = repo.parent / "wt"
    (wt / ".git").unlink()                                   # the sub-agent took it away
    holds.hold("git", wt, repo=repo / ".git", **MORE)
    with pytest.raises(holds.Held) as e:
        holds.free(repo)
    where = str(e.value).split('`ccx held "')[1].split('"')[0]
    assert typed(where, "--ok")[0] == 0 and not holds.held(repo)


def test_a_renamed_repository_with_a_held_submodule(repo):
    sub = repo / ".git" / "modules" / "lib"
    git_folder(sub)
    (repo / "lib").mkdir()
    (repo / "lib" / ".git").write_text("gitdir: ../.git/modules/lib\n", encoding="utf-8")
    holds.hold("git", repo / "lib", **MORE)
    repo.rename(repo.parent / "work-old")
    assert holds.held(repo.parent / "work-old")


def test_a_second_one_replaces_nothing_of_the_first(repo):
    wt = repo.parent / "wt"
    (wt / ".git").write_text(f"gitdir: {repo.parent / 'other' / '.git'}\n", encoding="utf-8")
    holds.hold("git", wt, repo=repo / ".git", **MORE)
    holds.hold("git", repo, look_at="another/file", names=["alias.x"], why="another run")
    holds.hold("git", repo, look_at="another/file", names=["alias.x"], why="another run")        # the same: once
    assert [h["look_at"] for h in holds.held_all(repo)] in (["the/file", "another/file"], ["another/file", "the/file"])
    assert holds.held(wt) and holds.held(repo.parent / "other")


def test_one_that_cannot_be_read_holds_everything_until_it_is_let_go(repo):
    holds.hold("git", repo, **MORE)
    holds.holds()[0]["file"].write_text("{", encoding="utf-8")
    assert holds.held(repo.parent / "other", "anything")
    assert typed("--ok")[0] == 0
    assert not holds.holds()


def test_a_folder_or_a_record_ccx_cannot_make_sense_of_holds(repo):
    folder = Path(os.environ["CCX_HUB"]) / "ccx" / "held"
    folder.mkdir(parents=True)
    good = {"kind": "git", "cwd": "x", "places": ["x"], "ids": [], "look_at": "x", "why": "x", "names": []}
    for bad in ({**good, "places": []}, {**good, "names": [1]}, {k: v for k, v in good.items() if k != "why"}, []):
        (folder / "a.json").write_text(json.dumps(bad), encoding="utf-8")
        with pytest.raises(holds.Held, match="cannot read"):
            holds.free(repo, "git")
    (folder / "a.json").unlink()
    (folder / "a.json").mkdir()                              # nothing `--ok` can remove: it says so
    rc, out, err = typed("--ok")
    assert rc == 3 and "by hand" in out + err
    (folder / "a.json").rmdir()
    folder.rmdir()
    folder.write_text("", encoding="utf-8")
    assert holds.held(repo)


@pytest.fixture
def tool(repo, monkeypatch):
    f = repo / "tool.json"
    f.write_text("one", encoding="utf-8")
    monkeypatch.setitem(holds.fingerprints, "tool", lambda cwd: (repo / "tool.json").read_text(encoding="utf-8"))
    return f


def test_a_yes_is_for_the_content_as_it_was_when_asked(repo, tool):
    holds.hold("tool", repo, **MORE)
    assert not holds.looked("tool", repo)
    tool.write_text("put right", encoding="utf-8")           # by the person, before they say so
    assert typed("--ok")[0] == 0
    assert holds.looked("tool", repo / "deep") and holds.looked("tool", repo.parent / "wt")
    tool.write_text("one", encoding="utf-8")                 # what they did not want comes back
    assert not holds.looked("tool", repo)
    tool.write_text("put right", encoding="utf-8")
    assert holds.looked("tool", repo) and not holds.looked("tool", repo.parent / "other")


def test_a_file_that_is_gone_can_be_let_go_and_blocks_no_other(repo, tool):
    holds.hold("tool", repo, **MORE)
    holds.hold("git", repo, **MORE)
    tool.unlink()                                            # one way to put it right
    assert typed("--ok")[0] == 0 and not holds.holds()
    tool.write_text("one", encoding="utf-8")
    assert not holds.looked("tool", repo)


def test_the_command_keeps_what_changed_during_the_question(repo, tool):
    holds.hold("tool", repo, **MORE)
    holds.hold("git", repo, **MORE)

    class Late(io.StringIO):
        def isatty(self):
            return True

        def readline(self, *_):
            tool.write_text("two", encoding="utf-8")
            return "y\n"
    out = io.StringIO()
    with mock.patch.object(sys, "stdin", Late()), redirect_stdout(out), redirect_stderr(io.StringIO()):
        assert cli.main(["held", "--ok"]) == 2
    said = json.loads(out.getvalue())
    assert [h["kind"] for h in said["held"]] == ["tool"] and [h["kind"] for h in said["released"]] == ["git"]
    assert [h["kind"] for h in holds.holds()] == ["tool"] and not holds.looked("tool", repo)


def test_a_hold_written_again_during_the_question_stays(repo):
    holds.hold("git", repo, **MORE)
    (seen,) = holds.holds()
    holds.hold("git", repo, **MORE)
    assert not holds.let_go(seen) and holds.held(repo)


def test_what_changes_while_the_person_is_asked_stays_held(repo, tool):
    holds.hold("tool", repo, **MORE)
    h, shown = holds.holds()[0], "one"
    tool.write_text("two", encoding="utf-8")
    assert not holds.let_go(h, shown) and holds.held(repo)
    assert not holds.looked("tool", repo)
    tool.write_text("one", encoding="utf-8")
    assert not holds.looked("tool", repo)


def test_a_name_cannot_rewrite_the_terminal(repo):
    holds.hold("git", repo, **{**MORE, "names": ["alias.x\x1b[2K\ry"]})
    _, _, err = typed("--ok", answer="n\n")
    assert "\x1b" not in err and "\r" not in err and "alias.x\\x1b" in err
    holds.hold("git", repo, **{**MORE, "names": ["alias.\u202ex\x9b"]})
    assert not {"\u202e", "\x9b"} & set(typed()[1])
    assert "\x1b" not in holds.said(holds.held(repo))


@pytest.mark.parametrize("around", [{"CLAUDECODE": "1"}, {"CCX_LEAD": "codex"}, {"CCX_PARENT_RUN": "r"},
                                    {"CCX_ROLE": "subagent"}, {"CCX_DEPTH": "1"},
                                    {"CLAUDECODE": "1", "CCX_LEAD": "user"}, None])
def test_only_a_person_at_a_terminal_says_ok(repo, monkeypatch, around):
    holds.hold("git", repo, **MORE)
    for k, v in (around or {}).items():
        monkeypatch.setenv(k, v)
    rc, out, err = typed("--ok", tty=around is not None)
    if {"CCX_ROLE", "CCX_DEPTH"} & set(around or {}):        # a job of ccx: turned down before `held` itself asks
        assert rc == 2 and "only the person" in out
    else:
        assert rc == 3 and "only a person" in out + err
    assert holds.held(repo)
    assert json.loads(typed(tty=False)[1])["held"][0]["names"] == ["core.pager"]         # anybody may read the list


def test_the_command_shows_first_and_asks(repo):
    holds.hold("git", repo, run_id="r1", **MORE)
    holds.hold("tool", repo.parent / "other", **{**MORE, "look_at": "second"})
    assert typed("--ok", answer="n\n")[0] == 3 and typed("--ok", answer="")[0] == 3
    assert len(holds.holds()) == 2
    rc, out, err = typed(str(repo / "deep"), "--ok")
    assert (rc, [x["look_at"] for x in json.loads(out)["released"]]) == (0, ["the/file"])
    assert "core.pager" in err and "second" not in err
    holds.hold("tool", repo, **MORE)
    holds.hold("git", repo / "deep", **MORE)
    assert len(json.loads(typed(str(repo))[1])["held"]) == 2           # whatever they were written for
    assert typed(str(repo), "--ok")[0] == 0
    assert json.loads(typed("--kind", "git")[1]) == {"held": []}
    assert typed("--kind", "tool", "--ok")[0] == 0 and not holds.holds()
