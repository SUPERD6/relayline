"""#1232: in a repository with no commit yet, a new file the run staged was in no list (name check and review saw
nothing, and nothing said so), a `git diff` that failed there was not told either, and the review brief did not name
the files the name check could not do. Fake CLIs only."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import namecheck, review, workspace  # noqa: E402
from ccx.cli import main as ccx_main  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_ccx import Env  # noqa: E402

GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.autocrlf=false"]
CLEAN = "def f():\n    return 1\n"
BAD = "def f():\n    return nowhere\n"


def git(w, *args):
    return subprocess.run([*GIT, *args], cwd=w, check=True, capture_output=True, text=True).stdout


def write(w, name, text):
    (w / name).write_bytes(text.encode("utf-8"))


def stage(w, name, text):
    write(w, name, text)
    git(w, "add", name)


@pytest.fixture
def repo(tmp_path):
    w = tmp_path / "repo"
    w.mkdir()
    git(w, "init", "-q")
    return w


def seen(w, snap):
    failed = []
    names, diff = review.changes(w, snap, failed)
    assert failed == []
    return sorted(names), diff


def hit_names(res):
    return sorted((h["file"], h["name"]) for h in res["hits"])


def test_a_staged_new_file_is_listed_and_checked(repo):
    snap = workspace.undo_snapshot(repo)
    stage(repo, "staged.py", BAD)
    write(repo, "loose.py", BAD)
    names, diff = seen(repo, snap)
    assert names == ["loose.py", "staged.py"]
    assert "+    return nowhere" in diff
    res = namecheck.scan(repo, snap)
    assert (res["files"], hit_names(res)) == (2, [("loose.py", "nowhere"), ("staged.py", "nowhere")])


def test_the_first_commit_made_during_the_run_hides_nothing(repo):
    snap = workspace.undo_snapshot(repo)
    stage(repo, "committed.py", BAD)
    git(repo, "commit", "-qm", "first")
    assert seen(repo, snap)[0] == ["committed.py"]
    assert hit_names(namecheck.scan(repo, snap)) == [("committed.py", "nowhere")]


def test_what_was_there_before_the_run_is_not_counted_as_its_work(repo):
    stage(repo, "untouched.py", BAD)
    stage(repo, "edited.py", "def old():\n    return older\n")
    stage(repo, "half.py", CLEAN)
    write(repo, "half.py", BAD)                       # edited after `git add`, before the run
    snap = workspace.undo_snapshot(repo)
    write(repo, "edited.py", "def old():\n    return older\n\n\ndef new():\n    return nowhere\n")
    assert seen(repo, snap)[0] == ["edited.py"]
    res = namecheck.scan(repo, snap)
    assert hit_names(res) == [("edited.py", "nowhere")]      # not `older`: old()'s lines did not change


def test_the_snapshot_leaves_the_index_alone_and_undo_reads_what_it_read(repo):
    stage(repo, "half.py", CLEAN)
    write(repo, "half.py", BAD)
    index = (repo / ".git" / "index").read_bytes()
    snap = workspace.undo_snapshot(repo)
    assert (repo / ".git" / "index").read_bytes() == index
    assert (snap["base"], snap["head"], snap["untracked"]) == ("HEAD", "HEAD", [])


def test_a_record_without_a_start_tree_lists_all_it_tracks(repo):
    """An undo.json an earlier ccx wrote: too much is better than nothing."""
    stage(repo, "a.py", CLEAN)
    snap = {k: v for k, v in workspace.undo_snapshot(repo).items() if k != "start_tree"}
    stage(repo, "b.py", CLEAN)
    assert seen(repo, snap)[0] == ["a.py", "b.py"]


def test_a_diff_that_fails_is_told(repo):
    snap = {**workspace.undo_snapshot(repo), "start_tree": "1" * 40}
    stage(repo, "a.py", BAD)
    failed = []
    review.changes(repo, snap, failed)
    assert failed and failed[0].startswith("git diff: ")
    res = namecheck.scan(repo, snap)
    assert res["skipped"].startswith("the change could not be read: git diff")
    assert namecheck.unchecked(res)["reason"] == res["skipped"]


def test_the_test_review_gets_the_interfaces_from_before_the_run(repo, monkeypatch):
    from ccx import review_contract
    stage(repo, "a.py", "def old(x):\n    return x\n")
    snap = workspace.undo_snapshot(repo)
    write(repo, "a.py", "def renamed(y):\n    return y\n")
    git(repo, "commit", "-qam", "first")                 # the run's own first commit: HEAD is now the change
    monkeypatch.setattr(workspace, "run_snapshot", lambda p, record: snap)
    said = review_contract.before_change(None, {}, repo)
    assert "def old(x)" in said and "renamed" not in said


def test_by_hand_it_lists_the_staged_file(repo, monkeypatch, capsys):
    stage(repo, "staged.py", BAD)
    monkeypatch.chdir(repo)
    rc = ccx_main(["namecheck"])
    assert (rc, capsys.readouterr().out) == (1, "staged.py:2 f() uses undefined name 'nowhere'\n")


def test_a_repo_with_commits_is_read_as_before(repo):
    stage(repo, "a.py", CLEAN)
    git(repo, "commit", "-qm", "init")
    clean = workspace.undo_snapshot(repo)
    assert sorted(clean) == ["base", "head", "index_began", "programs", "repo", "untracked"]      # no field of its own
    assert clean["index_began"] == clean["base"] == clean["head"] == git(repo, "rev-parse", "HEAD").strip()
    stage(repo, "b.py", CLEAN)
    by_hand = {"repo": str(repo), "base": "HEAD", "untracked": []}      # `ccx namecheck` without --run
    for snap in (clean, by_hand):
        names, diff = seen(repo, snap)
        assert names == ["b.py"]
        assert diff == git(repo, "diff", snap["base"])


def test_the_review_brief_says_what_the_check_could_not_do():
    hit = {"file": "a.py", "line": 2, "func": "f", "name": "nowhere"}
    # a run with nothing the check could not do reads exactly as it did before #1232 (the old line compared the
    # function with itself, so it could not fail); #1237
    before = ("\nA static check (`ccx namecheck`, weak evidence: confirm by reading the code) found names that no scope "
              "defines in the changed functions:\n- a.py:2 f() uses undefined name 'nowhere'\n")
    assert namecheck.brief_note({"hits": [hit]}) == before
    assert namecheck.brief_note({"hits": [hit], "files": 1}) == before
    assert namecheck.brief_note({"hits": [], "files": 1, "not_checked": ["m.py: star import"]}) == ""
    assert namecheck.brief_note({"hits": [], "files": 0, "skipped": "no undo snapshot (not a git repo?)"}) == ""
    some = namecheck.brief_note({"hits": [], "files": 9, "could_not_check": 7,
                                 "not_checked": [f"{i}.py: unparsed: SyntaxError line 1" for i in range(7)]
                                 + ["z.py: star import"]})
    assert "could not check 7 changed file(s)" in some
    assert "- 4.py: unparsed: SyntaxError line 1\n" in some and "5.py" not in some and "star import" not in some
    assert "(2 more)" in some
    both = namecheck.brief_note({"hits": [hit], "could_not_check": 1, "not_checked": ["b\nc.py: denied"]})
    assert "a.py:2 f() uses undefined name 'nowhere'" in both and "- b c.py: denied\n" in both
    whole = namecheck.brief_note({"hits": [], "files": 0, "error": "OSError: no"})
    assert "could not run" in whole and "OSError: no" in whole


class NoCommit(Env):
    """A run in a repository with no commit: the sub-agent writes and stages, the other vendor reviews."""

    def setUp(self):
        super().setUp()
        git(self.work, "init", "-q")

    def go(self, files, *extra):
        env = {"FAKE_WRITE": ";".join(f"{self.work / n}={c}" for n, c in files.items()),
               "FAKE_STAGE": ";".join(str(self.work / n) for n in files), "FAKE_REVIEW": "pass"}
        r = self.ccx("run", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "--mode", "write",
                     "--no-fallback", "--review", "on", *extra, "add the functions", env=env)
        self.assertIn(r.returncode, (0, 2), r.stderr)
        out = json.loads(r.stdout)
        rec = json.loads((Paths(self.hub).runs / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        prompts = [c["prompt"] for c in self.calls() if "[ccx review" in c["prompt"]]
        return r, out, rec, prompts

    def test_the_review_runs_and_is_given_the_staged_file(self):
        r, out, rec, prompts = self.go({"new.py": BAD, "broken.py": "def f(:\n"})
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(rec["review"]["verdict"], "pass", rec.get("review"))
        self.assertEqual(out["namecheck"], ["new.py:2 f() uses undefined name 'nowhere'"])
        self.assertEqual(len(prompts), 1)
        self.assertIn("+    return nowhere", prompts[0])
        self.assertIn("could not check 1 changed file(s)", prompts[0])
        self.assertIn("- broken.py: unparsed: SyntaxError line 1", prompts[0])


if __name__ == "__main__":
    unittest.main()
