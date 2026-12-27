"""`ccx report --publish` sends its two files and nothing else that happens to wait in that repository."""
import json
import os
import shlex
from pathlib import Path
import subprocess

import pytest

from ccx import publish as publishing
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
    monkeypatch.setattr(publishing, "load_config", lambda p: {"report": {"publish_dir": str(clone)}})

    def publish(text="a", name="index.html"):
        (made / name).write_text(text, encoding="utf-8")
        (made / "summary.json").write_text("{}", encoding="utf-8")
        return publishing.publish(Paths(tmp_path / "hub"), made / name, made / "summary.json")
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
    assert git(remote, "tag") == "" and out["private"] == "a folder"
    assert publish() == {**out, "committed": False, "pushed": False}         # nothing new to send
    assert publish("b")["pushed"]


@pytest.mark.parametrize("name", ["summary.json", "Summary.JSON", "summary.json. "])
@pytest.mark.parametrize("publish", [True, False])
def test_the_page_does_not_take_the_name_of_the_numbers(tmp_path, monkeypatch, usage, capsys, name, publish):
    from ccx import cli
    monkeypatch.setenv("CCX_HUB", str(tmp_path / "hub"))
    before, out = git(usage[2], "rev-parse", "HEAD"), tmp_path / "page"
    assert cli.main(["report", "--no-lead", "--out", str(out / name), *(["--publish"] if publish else [])]) != 0
    assert "another name" in "".join(capsys.readouterr()) and not out.exists() and git(usage[2], "rev-parse", "HEAD") == before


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


def test_a_merge_that_brings_other_files_stops_it(usage):
    publish, clone, remote = usage
    git(clone, "checkout", "-q", "-b", "side")
    (clone / "side.txt").write_text("x", encoding="utf-8")
    git(clone, "add", "side.txt")
    git(clone, "commit", "-qm", "side")
    git(clone, "checkout", "-q", "main")
    git(clone, "merge", "-q", "--no-ff", "-m", "both", "side")
    git(clone, "push", "-q", "origin", "side")
    with pytest.raises(ValueError, match="not pushed yet.*side.txt"):
        publish()
    git(clone, "push", "-q")
    git(clone, "checkout", "-q", "side")
    git(clone, "commit", "-q", "--allow-empty", "-m", "more")
    git(clone, "checkout", "-q", "main")
    git(clone, "merge", "-q", "--no-ff", "--no-commit", "side")
    (clone / "slipped.txt").write_text("x", encoding="utf-8")                # in the merge itself, in neither side
    git(clone, "add", "slipped.txt")
    git(clone, "commit", "-qm", "both again")
    with pytest.raises(ValueError, match="not pushed yet.*slipped.txt"):
        publish()


def test_a_file_moved_to_the_reports_place_stops_it(usage):
    publish, clone, remote = usage
    (clone / "index.html").write_text("a page of the person's own\n" * 9, encoding="utf-8")
    git(clone, "add", "index.html")
    git(clone, "commit", "-qm", "page")
    git(clone, "push", "-q")
    (clone / "usage").mkdir()
    git(clone, "mv", "index.html", "usage/index.html")
    with pytest.raises(ValueError, match="other files staged .index.html."):
        publish()
    git(clone, "commit", "-qm", "moved")
    with pytest.raises(ValueError, match="not pushed yet.*index.html"):
        publish()


def test_a_merge_that_takes_somebody_elses_work_back_stops_it(usage):
    publish, clone, remote = usage
    git(clone, "checkout", "-q", "-b", "theirs")
    (clone / "theirs.txt").write_text("x", encoding="utf-8")
    git(clone, "add", "theirs.txt")
    git(clone, "commit", "-qm", "theirs")
    git(clone, "push", "-q", "origin", "theirs:main")
    git(clone, "checkout", "-q", "main")
    git(clone, "commit", "-q", "--allow-empty", "-m", "mine")
    git(clone, "merge", "-q", "-s", "ours", "-m", "ours", "theirs")
    with pytest.raises(ValueError, match="not pushed yet.*theirs.txt"):
        publish()


def test_the_remote_is_asked_how_far_it_is(usage, tmp_path):
    publish, clone, remote = usage
    publish("a")
    new = tmp_path / "new.git"                                   # another repository in the place of the first
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(new))
    git(clone, "remote", "set-url", "origin", str(new))
    with pytest.raises(ValueError, match="not pushed yet.*mine.txt"):
        publish("b")
    assert git(new, "for-each-ref") == ""
    git(clone, "remote", "set-url", "origin", str(remote))       # somebody else's commit there
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(remote), str(other))
    git(other, "config", "user.name", "o")
    git(other, "config", "user.email", "o@example.com")
    (other / "README.md").write_text("x", encoding="utf-8")
    git(other, "add", "README.md")
    git(other, "commit", "-qm", "o")
    git(other, "push", "-q")
    with pytest.raises(ValueError, match="git pull"):
        publish("b")
    git(clone, "fetch", "-q")                                    # known here, but not in the branch
    with pytest.raises(ValueError, match="git pull"):
        publish("b")
    (clone / "usage" / "summary.json").write_text("{ }", encoding="utf-8")        # a report of its own that waits, then the pull
    git(clone, "commit", "-qm", "usage report", "usage/summary.json")
    git(clone, "pull", "-q", "--no-rebase", "--no-edit")
    assert publish("b")["pushed"]


def test_where_git_push_goes_by_itself(usage, tmp_path):
    publish, clone, remote = usage
    mine = tmp_path / "mine.git"
    git(tmp_path, "clone", "-q", "--bare", str(remote), str(mine))
    git(clone, "remote", "add", "mine", str(mine))
    git(clone, "config", "remote.pushDefault", "mine")
    before = git(remote, "rev-parse", "HEAD")
    assert publish()["pushed"] and git(remote, "rev-parse", "HEAD") == before and sent(mine, before) == TWO


def test_its_own_report_that_could_not_be_pushed_goes_with_the_next(usage):
    publish, clone, remote = usage
    before = git(remote, "rev-parse", "HEAD")
    no = remote / "hooks" / "pre-receive"
    no.parent.mkdir(exist_ok=True)
    no.write_bytes(b"#!/bin/sh\nexit 1\n")
    no.chmod(0o755)
    out = publish("a")
    assert out["committed"] and not out["pushed"] and out["push_error"]
    no.unlink()
    out = publish("a")
    assert not out["committed"] and out["pushed"] and sent(remote, before) == TWO


def test_a_remote_that_cannot_be_reached_leaves_everything_as_it_was(usage, tmp_path):
    publish, clone, remote = usage
    remote.rename(tmp_path / "away")
    with pytest.raises(ValueError, match="nothing was published: `git ls-remote` failed"):
        publish()
    assert not (clone / "usage").exists()


def test_a_hook_that_only_changes_the_title_is_fine(usage):
    publish, clone, remote = usage
    hook = clone / ".git" / "hooks" / "commit-msg"
    hook.parent.mkdir(exist_ok=True)
    hook.write_bytes(b"#!/bin/sh\necho 'chore: x' > \"$1\"\n")
    hook.chmod(0o755)
    assert publish("a")["pushed"] and publish("b")["pushed"]


def test_what_a_hook_adds_is_not_sent(usage):
    publish, clone, remote = usage
    before = git(remote, "rev-parse", "HEAD")
    hook = clone / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_bytes(b"#!/bin/sh\necho x > extra.txt\ngit add extra.txt\n")
    hook.chmod(0o755)
    with pytest.raises(ValueError, match="a hook of .*extra.txt"):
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


def test_the_page_of_that_command(tmp_path, monkeypatch, usage, capsys):
    """`--out` with another name: that page, not one an earlier report left beside it."""
    from ccx import cli
    _, clone, remote = usage
    monkeypatch.setenv("CCX_HUB", str(tmp_path / "hub"))
    out = tmp_path / "out"
    out.mkdir()
    (out / "index.html").write_text("an old page", encoding="utf-8")
    assert cli.main(["report", "--no-lead", "--out", str(out / "week.html"), "--publish"]) == 0
    assert git(remote, "show", "HEAD:usage/index.html") == (out / "week.html").read_text(encoding="utf-8").strip()


SEEN = {"gh-work": "github.com", "g": "github.com", "github.com-work": "github.com", "box": "box.example.com", "one": "localhost", "two": "localhost"}
PORTS = {"one": 2201, "two": 2202}


@pytest.fixture
def github(monkeypatch):
    """(what `gh` was asked, its answer)"""
    asked, says = [], ["PRIVATE"]

    def check(name, *_, at):
        assert at == "github.com/"                     # not the site `gh` is signed in to
        asked.append(name)
        if says[0] is None:
            raise FileNotFoundError("gh CLI not found")
        if says[0] != "PRIVATE":
            raise ValueError(f"{name} is {says[0]}")
    monkeypatch.setattr(publishing, "check_private", check)
    monkeypatch.setattr(publishing, "which", lambda name: name)
    run = subprocess.run

    def ssh(argv, **kw):
        if argv[0] != "ssh":
            return run(argv, **kw)
        assert argv[1:3] == ["-G", "--"]
        return subprocess.CompletedProcess(argv, 0, f"user git\nhostname {SEEN.get(argv[3], argv[3])}\nport {PORTS.get(argv[3], 22)}\n", "")
    monkeypatch.setattr(subprocess, "run", ssh)
    return asked, says


@pytest.mark.parametrize("url", ["https://github.com/me/usage.git", "git@github.com:me/usage", "ssh://git@github.com:22/me/usage.git/",
                                 "https://name@GitHub.com/me/usage", "git@github.com-work:me/usage.git", "gh-work:me/usage.git", "g:me/usage",
                                 "ssh://git@ssh.github.com:443/me/usage.git", "https://me:p@ss" + "@github.com/me/usage",
                                 "[github.com]:me/usage", "https://github.com./me/usage", "git@github.com.:me/usage", "ssh+git://gh-work/me/usage"])
def test_github_is_asked(github, url):
    asked, says = github
    assert publishing._place(url) == "" and asked == ["me/usage"]


@pytest.mark.parametrize("url", ["/srv/github.com/me/usage.git", *(["C:\\github.com\\me", "C:/x/usage.git"] if os.name == "nt" else []),
                                 "file:///srv/github.com/me/x", "file:///C:/x", "file://localhost/srv/x", *(["file://C:/x"] if os.name == "nt" else []), "../usage", "./a:b", "/srv/a:b"])
def test_a_folder_on_this_machine(github, url):
    assert publishing._place(url) == publishing.FOLDER and github[0] == []


@pytest.mark.parametrize("url, address", [
    *[(x, x) for x in ("https://mygithub.com/me/usage", "https://mirror.example/github.com/me/usage.git", "nas:me/usage", "x:me/usage",
                       "git@github.company.com:me/usage", "\\\\nas\\me", "//nas/me", "file://nas/me", "file:////nas/me", "https://host", "file:/srv/x.git", "file:srv", "file:///%2Fnas/me", "file:///\\nas\\me", *(["n:/srv/x.git"] if os.name != "nt" else []),
                       "gcrypt::git@github.com:me/x", "codecommit::us-east-1://x")],
    ("https://else?" + "@github.com/me/x", "https://else?" + "@github.com/me/x"), ("box:me/usage", "box.example.com:me/usage"), ("one:me/x", "ssh://localhost:2201/~/me/x"), ("one:/me/x", "ssh://localhost:2201/me/x"), ("[one]:me/x", "ssh://localhost:2201/~/me/x"),
    ("git@two:me/x", "ssh://git@localhost:2202/~/me/x"), ("ssh://git@two/me/x", "ssh://git@localhost:2202/me/x"), ("https://me:word" + "@[::1]:3000/x", "https://[::1]:3000/x"), ("https://me:p@ss" + "@Git.example/me/x", "https://git.example/me/x"),
    ("https://word" + "@git.example/me/x", "https://git.example/me/x"), ("ssh://me:word" + "@box/me/x", "ssh://me@box.example.com/me/x")])
def test_what_is_not_on_github(github, url, address):
    assert publishing._place(url) == address and github[0] == []


@pytest.mark.parametrize("url, address", [("https://me:word" + "@git.example/me/x", "https://git.example/me/x"),
                                          ("ssh://git:word" + "@git.example:2222/me/x", "ssh://git@git.example:2222/me/x"),
                                          ("ssh+git://git@git.example/x", "ssh+git://git@git.example/x"), ("git@box:me/x", "git@box.example.com:me/x")])
def test_elsewhere_the_person_says_that_it_is_private(usage, github, monkeypatch, url, address):
    publish, clone, remote = usage
    said = {"report": {"publish_dir": str(clone)}}
    monkeypatch.setattr(publishing, "load_config", lambda p: said)
    place, now = publishing._place, [url]
    monkeypatch.setattr(publishing, "_place", lambda url: place(now[0]))
    before = git(remote, "rev-parse", "HEAD")
    with pytest.raises(ValueError) as e:
        publish()
    value = f"{clone}#private={address}"
    assert f"nothing was published: {address} is no repository on GitHub" in str(e.value) and "word" not in str(e.value)
    line = json.dumps(str(e.value), ensure_ascii=False).split("`ccx ")[1].split("`")[0]                                          # as it is printed
    assert shlex.split(line) == ["config", "set", "report.publish_dir", value.replace("\\", "/") if os.name == "nt" else value]
    assert not (clone / "usage").exists()
    said["report"]["publish_dir"] = value
    assert publish()["private"] == "you said so" and sent(remote, before) == TWO
    before, now[0] = git(remote, "rev-parse", "HEAD"), url + "2"
    with pytest.raises(ValueError, match="/x2 is no repository on GitHub"):
        publish("b")
    assert git(remote, "rev-parse", "HEAD") == before


def test_a_folder_with_spaces_stands_behind_the_line():
    assert publishing._unsaid("/srv/my usage", ["https://git.example/x"]).endswith(
        "report.publish_dir <the value>`; the value, in double quotes, is `/srv/my usage#private=https://git.example/x`")


def test_every_address_of_the_remote_needs_that_word(usage, github, monkeypatch):
    publish, clone, _ = usage
    for n in ("one", "two"):
        git(clone, "remote", "set-url", "--add", "--push", "origin", f"https://{n}.example/x")
    monkeypatch.setattr(publishing, "load_config", lambda p: {"report": {"publish_dir": f"{clone}#private=https://one.example/x"}})
    with pytest.raises(ValueError, match="private=https://one.example/x#private=https://two.example/x"):
        publish()


@pytest.mark.parametrize("url", ["https://git.example/$(x)/y", "https://git.example/x?token=abcd1234efgh", "https://git.example/x?pwd=abcd1234efgh", "https://git.example/x?APP_KEY=abcd1234efgh"])
def test_an_address_that_cannot_be_copied_gives_no_line(usage, github, url):
    publish, clone, _ = usage
    git(clone, "remote", "set-url", "--push", "origin", url)
    with pytest.raises(ValueError, match="private=<the address>") as e:
        publish()
    assert "abcd1234efgh" not in str(e.value)


@pytest.mark.parametrize("answer, said", [("PUBLIC", "me/usage is PUBLIC"), (None, "needs `gh`, signed in")])
def test_not_private_or_not_known(usage, github, answer, said):
    publish, clone, remote = usage
    git(clone, "remote", "set-url", "--push", "origin", "https://github.com/me/usage.git")
    github[1][0] = answer
    with pytest.raises(ValueError, match=f"nothing was published: .*{said}"):
        publish()
    assert not (clone / "usage").exists()


def test_a_private_one_gets_it(usage, github, monkeypatch):
    publish, clone, remote = usage
    monkeypatch.setattr(publishing, "_place", lambda url: "")
    out = publish()
    assert out["pushed"] and out["private"] == "yes"


def test_a_name_ssh_does_not_know(github, monkeypatch):
    for host in ("github.com-other", "my-github", "my-github."):               # ssh gives it back as it is
        with pytest.raises(RuntimeError, match="which site"):
            publishing._place(f"git@{host}:me/usage.git")
    monkeypatch.setattr(publishing, "which", lambda name: None)
    with pytest.raises(RuntimeError, match="which site"):
        publishing._place("git@github.com-work:me/usage.git")
    assert publishing._place("git@github.com:me/usage.git") == "" and publishing._place("git@gitlab.com:me/usage.git")
