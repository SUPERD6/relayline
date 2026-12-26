"""`ccx report --publish` sends its two files and nothing else that happens to wait in that repository."""
from pathlib import Path
import subprocess

import pytest

from ccx import ghpriv, report
from ccx.config import Paths


def git(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()


@pytest.fixture
def usage(tmp_path, monkeypatch):
    """(what publishes, the clone, the remote)"""
    remote, clone, made = tmp_path / "remote.git", tmp_path / "clone", tmp_path / "made"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    git(tmp_path, "clone", "-q", str(remote), str(clone))
    for k, v in (("user.email", "t@example.com"), ("user.name", "t"), ("core.autocrlf", "false")):
        git(clone, "config", k, v)
    (clone / "mine.txt").write_text("1", encoding="utf-8")
    git(clone, "add", "mine.txt")
    git(clone, "commit", "-qm", "mine")
    git(clone, "push", "-q", "-u", "origin", "HEAD")
    made.mkdir()
    monkeypatch.setattr(report, "load_config", lambda p: {"report": {"publish_dir": str(clone)}})

    def publish(text="a", name="index.html"):
        (made / name).write_text(text, encoding="utf-8")
        (made / "summary.json").write_text("{}", encoding="utf-8")
        return report.publish(Paths(tmp_path / "hub"), made / name, made / "summary.json")
    return publish, clone, remote


def sent(remote: Path, since: str) -> set[str]:
    return set(git(remote, "log", "--name-only", "--format=", f"{since}..HEAD").split("\n")) - {""}


TWO = {"usage/index.html", "usage/summary.json"}


def test_the_two_files_and_no_other(usage):
    publish, clone, remote = usage
    before = git(remote, "rev-parse", "HEAD")
    (clone / "mine.txt").write_text("changed, not staged", encoding="utf-8")
    (clone / "new.txt").write_text("new", encoding="utf-8")
    git(clone, "tag", "-a", "note", "-m", "x")
    git(clone, "config", "push.followTags", "true")
    out = publish()
    assert (out["committed"], out["pushed"]) == (True, True) and sent(remote, before) == TWO
    assert git(remote, "tag") == "" and out["private"].startswith("not checked")
    assert publish() == {**out, "committed": False, "pushed": False}         # nothing new to send
    assert publish("b")["pushed"]


def test_another_name_for_the_page_is_that_page(usage):
    publish, clone, remote = usage
    publish("old")
    publish("the one asked for", "week.html")
    assert git(remote, "show", "HEAD:usage/index.html") == "the one asked for"


def test_what_somebody_staged_or_did_not_push_stops_it(usage):
    publish, clone, remote = usage
    before = git(remote, "rev-parse", "HEAD")
    (clone / "secret.txt").write_text("x", encoding="utf-8")
    git(clone, "add", "secret.txt")
    with pytest.raises(ValueError, match="staged .secret.txt."):
        publish()
    assert not (clone / "usage").exists() and git(clone, "diff", "--cached", "--name-only") == "secret.txt"
    git(clone, "commit", "-qm", "usage report of my own")
    with pytest.raises(ValueError, match="not pushed yet"):
        publish()
    assert git(remote, "rev-parse", "HEAD") == before and not (clone / "usage").exists()


def test_a_merge_or_an_empty_commit_of_somebody_else_stops_it(usage):
    publish, clone, remote = usage
    git(clone, "commit", "-q", "--allow-empty", "-m", "a note")
    with pytest.raises(ValueError, match="not pushed yet"):
        publish()


def test_its_own_report_that_could_not_be_pushed_goes_with_the_next(usage, tmp_path):
    publish, clone, remote = usage
    before = git(remote, "rev-parse", "HEAD")
    remote.rename(tmp_path / "away")
    out = publish("a")
    assert out["committed"] and not out["pushed"] and out["push_error"]
    (tmp_path / "away").rename(remote)
    out = publish("a")
    assert not out["committed"] and out["pushed"] and sent(remote, before) == TWO


def test_what_a_hook_adds_is_not_sent(usage):
    publish, clone, remote = usage
    before = git(remote, "rev-parse", "HEAD")
    hook = clone / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_bytes(b"#!/bin/sh\necho x > extra.txt\ngit add extra.txt\n")
    hook.chmod(0o755)
    with pytest.raises(ValueError, match="not pushed yet"):
        publish()
    assert git(remote, "rev-parse", "HEAD") == before


def test_a_file_git_will_not_take_stops_it(usage):
    publish, clone, remote = usage
    (clone / ".git" / "info").mkdir(exist_ok=True)
    (clone / ".git" / "info" / "exclude").write_text("usage/\n", encoding="utf-8")
    with pytest.raises(ValueError, match="`git add` failed"):
        publish()


def test_no_branch_to_push_to(usage):
    publish, clone, remote = usage
    git(clone, "checkout", "-q", "--detach")
    with pytest.raises(ValueError, match="git push -u"):
        publish()


@pytest.mark.parametrize("url", ["https://github.com/me/usage.git", "git@github.com:me/usage", "ssh://git@github.com:22/me/usage.git/",
                                 "https://name@GitHub.com/me/usage"])
def test_github_is_asked_whether_it_is_private(usage, monkeypatch, url):
    publish, clone, remote = usage
    git(clone, "remote", "set-url", "--push", "origin", url)
    asked = []

    def gh(args, **kw):
        asked.append(args[2])
        return subprocess.CompletedProcess(args, 0, "PUBLIC\n", "")
    monkeypatch.setattr(ghpriv, "gh", gh)
    with pytest.raises(ValueError, match="is PUBLIC"):
        publish()
    assert asked == ["me/usage"] and not (clone / "usage").exists()
