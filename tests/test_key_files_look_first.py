"""A file that looks like a key and that somebody else than ccx committed on a piece's branch: the merge waits until a
person looked, also when a later commit took the file out again. Git in temp folders."""
import json
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_accept_own_changes import OwnEnv  # noqa: E402
from test_autonomy import L2, _git_identity, git, record_of, repo_with_run  # noqa: E402,F401
from test_key_files_left_out import FAKE, names_in, put, see_again  # noqa: E402

from ccx import automerge, autonomy, queue as wq, staging  # noqa: E402
from ccx.config import paths  # noqa: E402
from ccx.queuerules import finish_done  # noqa: E402


@pytest.fixture
def repo(tmp_path):
    d = tmp_path / "r"
    d.mkdir()
    git(d, "init", "-q")
    put(d, "a.py", "x = 1\n"), put(d, "server.pem", "old\n"), put(d, "empty.pem", ""), put(d, ".env.example", "A=\n")
    git(d, "add", "."), git(d, "commit", "-qm", "init"), git(d, "branch", "project")
    return d


def save(d, *gone, **files):
    for name in gone:
        (d / name).unlink()
    git(d, "add", "-A"), git(d, "commit", "-qm", "work")


def found(d):
    return staging.committed(d, "project", "HEAD")


def test_nothing_new_is_nothing_to_look_at(repo):
    assert found(repo) == []
    put(repo, "server.pem", "new\n"), put(repo, "b.py", "y = 1\n"), put(repo, "c/id_rsa.pub"), put(repo, "x/.env.example")
    save(repo)
    (repo / "server.pem").unlink(), save(repo)
    assert found(repo) == []


@pytest.mark.parametrize("name", [".env", "sub dir/秘密.pem", "[a].key", ".ssh/config"])
def test_one_that_was_added_is_found_also_after_it_was_taken_out(repo, name):
    put(repo, name), save(repo)
    assert found(repo) == [name]
    save(repo, name)
    assert name not in names_in(repo) and found(repo) == [name]


def test_one_that_was_only_moved_is_not_new(repo):
    git(repo, "mv", "server.pem", "tls.pem"), save(repo)
    git(repo, "mv", "tls.pem", "certs.pem"), save(repo)
    assert found(repo) == []


def test_one_that_had_other_content_on_the_way_is_new(repo):
    git(repo, "mv", "server.pem", "tls.pem"), save(repo)
    put(repo, "tls.pem"), save(repo)
    put(repo, "tls.pem", "old\n"), save(repo)
    assert found(repo) == ["tls.pem"]


def test_a_copy_and_an_empty_one_are_new(repo):
    put(repo, "copy.pem", "old\n"), put(repo, ".env", ""), save(repo, "empty.pem")
    assert found(repo) == [".env", "copy.pem"]
    save(repo, "server.pem")                    # one of the two is the moved one then
    put(repo, "copy2.pem", "old\n"), save(repo)
    assert found(repo) == [".env", "copy2.pem"]


def test_what_the_project_has_since_is_not_new_and_what_a_merge_added_by_itself_is(repo):
    git(repo, "checkout", "-q", "-b", "piece"), put(repo, "b.py", "y = 1\n"), save(repo)
    git(repo, "checkout", "-q", "project"), put(repo, "theirs.pem", "theirs\n"), save(repo)
    git(repo, "checkout", "-q", "piece"), git(repo, "merge", "-q", "--no-commit", "--no-ff", "project")
    git(repo, "commit", "-qm", "sync")
    assert found(repo) == []
    put(repo, "late.pem"), git(repo, "add", "-A"), git(repo, "commit", "-q", "--amend", "-m", "sync")
    assert found(repo) == ["late.pem"]


def test_what_the_project_added_under_the_same_name_does_not_hide_it(repo):
    """Settled for the project's one, or taken out before: the other content is in the history all the same."""
    git(repo, "checkout", "-q", "-b", "piece"), put(repo, ".npmrc"), save(repo)
    git(repo, "checkout", "-q", "project"), put(repo, ".npmrc", "color=false\n"), save(repo)
    git(repo, "checkout", "-q", "piece"), git(repo, "merge", "-q", "-X", "theirs", "--no-edit", "project")
    assert (repo / ".npmrc").read_text(encoding="utf-8") == "color=false\n" and found(repo) == [".npmrc"]
    git(repo, "checkout", "-q", "-B", "piece", "project~1"), put(repo, ".npmrc"), save(repo), save(repo, ".npmrc")
    assert found(repo) == [".npmrc"]
    git(repo, "checkout", "-q", "-B", "piece", "project~1"), put(repo, ".npmrc", "color=false\n"), save(repo)
    assert found(repo) == []                    # the very same, as after a cherry-pick


def test_one_git_had_from_the_start_is_changed_not_new(repo):
    save(repo, "server.pem"), put(repo, "server.pem", "new\n"), save(repo)
    assert found(repo) == []
    git(repo, "checkout", "-q", "-B", "piece", "project")
    git(repo, "mv", "server.pem", "tls.pem"), save(repo), git(repo, "mv", "tls.pem", "server.pem"), save(repo)
    assert found(repo) == []


def test_one_from_another_branch_is_not_hidden_by_a_change_to_the_projects(repo):
    git(repo, "checkout", "-q", "-b", "older"), put(repo, ".npmrc"), save(repo)
    git(repo, "checkout", "-q", "project"), put(repo, ".npmrc", "color=false\n"), save(repo)
    git(repo, "checkout", "-q", "-b", "piece"), put(repo, ".npmrc", "color=true\n"), save(repo)
    assert found(repo) == []
    git(repo, "merge", "-q", "-X", "ours", "--no-edit", "older")
    assert found(repo) == [".npmrc"]


def test_one_that_was_moved_while_the_project_renewed_it_is_not_new(repo):
    git(repo, "checkout", "-q", "-b", "piece"), git(repo, "mv", "server.pem", "tls.pem"), save(repo)
    git(repo, "checkout", "-q", "project"), put(repo, "server.pem", "renewed\n"), save(repo)
    git(repo, "checkout", "-q", "piece")
    assert found(repo) == []


def test_the_way_on_without_it_holds_where_the_project_has_one_of_that_name_too(repo):
    git(repo, "checkout", "-q", "-b", "piece"), put(repo, ".npmrc"), save(repo)
    git(repo, "checkout", "-q", "project"), put(repo, ".npmrc", "color=false\n"), save(repo)
    git(repo, "checkout", "-q", "piece"), git(repo, "merge", "-q", "-X", "ours", "--no-edit", "project")
    way = autonomy.key_commits(repo, "project", "HEAD", "piece", repo)[1]
    assert found(repo) == [".npmrc"] and "the project has .npmrc too" in way
    put(repo, ".npmrc", "color=false\n"), git(repo, "reset", "--soft", way.split("reset --soft ")[1].split("`")[0])
    assert staging.add_all(autonomy._git, repo) == (0, "", []) and git(repo, "diff", "--cached", "--name-only") == ""
    assert found(repo) == []


def test_a_branch_with_no_common_start_counts_from_its_first_commit(repo):
    git(repo, "checkout", "-q", "--orphan", "alone"), put(repo), git(repo, "add", "-A"), git(repo, "commit", "-qm", "all")
    assert found(repo) == [".env"]


def test_no_answer_from_git_is_none(repo):
    assert staging.committed(repo, "project", "no-such-commit") is None
    said = " ".join(autonomy.key_commits(repo, "project", "no-such-commit", "b", repo))
    assert "cannot list" in said and "merge --no-ff --no-commit b" in said


def commit_it(wt):
    put(wt), git(wt, "add", "-A"), git(wt, "commit", "-qm", "with it")


def commit_and_take_out(wt):
    commit_it(wt), git(wt, "rm", "-q", ".env"), git(wt, "commit", "-qm", "without it")


@pytest.mark.parametrize("steps", [commit_it, commit_and_take_out])
def test_the_automatic_merge_waits_and_goes_on_without_it(tmp_path, steps):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    before = git(repo, "rev-parse", "HEAD")
    steps(wt), see_again(run_id)
    for apply in (False, True):
        out = automerge.merge(paths(), run_id, L2, apply=apply)
        assert not out["can_merge"] and not out["merged"] and len(out["why_not"]) == 1 and ".env" in out["why_not"][0], out
    assert git(repo, "rev-parse", "HEAD") == before
    assert f"reset --soft {before[:12]}`" in out["why_not"][0]
    git(wt, "reset", "--soft", before[:12])
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert out["merged"], out
    assert names_in(repo) == ["a.py"] and ".env" not in git(repo, "log", "--name-only", "--format=").split()


def test_one_that_comes_with_the_last_commit_is_seen_too(tmp_path, monkeypatch):
    """Between the look at the branch and the commit that gets merged."""
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    before, real = git(repo, "rev-parse", "HEAD"), autonomy.commit_sha

    def late(*args, **kw):
        commit_it(wt)
        return real(*args, **kw)
    monkeypatch.setattr(autonomy, "commit_sha", late)
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert not out["merged"] and any(".env" in x for x in out["why_not"]) and git(repo, "rev-parse", "HEAD") == before


class TestAccept(OwnEnv):
    def stopped(self, q):
        head = git(self.work, "rev-parse", "HEAD")
        for dry in (True, False):
            out, code = self.take(q, dry_run=dry)
            self.assertEqual(code, 2, out)
            why = {x["id"]: x["why"] for x in out["refused"]}[q]
            self.assertIn(".env", why)
            self.assertIn(f"`ccx q done {q} --ok 1`", why)
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), head)
        return why

    def goes_on_without_the_file(self, steps):
        q, wt = self.one(steps)
        why = self.stopped(q)
        git(wt, *why.split(f'git -C "{wt}" ')[1].split("`")[0].split())
        out, code = self.take(q)
        self.assertEqual((code, [x["id"] for x in out["accepted"]]), (0, [q]), out)
        self.assertNotIn(".env", git(self.work, "log", "--name-only", "--format=").split())
        self.assertFalse((self.work / ".env").exists())
        self.assertTrue((self.work / "piece.txt").exists())

    def test_it_waits_and_goes_on_without_the_file(self):
        self.goes_on_without_the_file(commit_it)

    def test_it_waits_too_when_the_file_was_taken_out_again(self):
        self.goes_on_without_the_file(commit_and_take_out)

    def test_it_goes_on_after_a_sync_and_a_resume_too(self):
        q, wt = self.one(lambda wt: git(wt, "add", "-A") or git(wt, "commit", "-qm", "its own"))
        git(wt, "merge", "-q", "--no-edit", git(self.work, "rev-parse", "HEAD"))
        self.assertTrue(self.take(q, dry_run=True)[0].get("plan"))                     # nothing to look at so far
        self.resume(q, commit_and_take_out)
        self.stopped(q)
        git(wt, "reset", "--soft", git(self.work, "rev-parse", "HEAD"))
        out, code = self.take(q)
        self.assertEqual((code, [x["id"] for x in out["accepted"]]), (0, [q]), out)
        self.assertNotIn(".env", git(self.work, "log", "--name-only", "--format=").split())

    def test_two_pieces_in_one_worktree(self):
        q, wt = self.one()
        q2 = self.another(q, "continued", commit_it)

        def in_the_project():
            return ".env" in git(self.work, "log", "--name-only", "--format=").split() or (self.work / ".env").exists()
        why = self.stopped(q2)
        self.assertLess(why.index(".env"), why.index("settle that one first"))        # what it is about comes first
        self.assertNotIn("reset --soft", why)                # that would undo the commits of `q` too
        out, code = self.take(q)                             # as it ended: the later piece's commit stays out
        self.assertEqual((code, [x["id"] for x in out["accepted"]]), (0, [q]), out)
        self.assertEqual(out["accepted"][0]["not_with_it"], self.item(q2)["run"])
        self.assertFalse(in_the_project())
        why = self.stopped(q2)
        self.assertIn(".env", why)
        self.assertIn("not in the project yet", why)
        self.assertFalse(in_the_project())
        git(wt, *why.split(f'git -C "{wt}" ')[1].split("`")[0].split())
        out, code = self.take(q2)
        self.assertEqual((code, [x["id"] for x in out["accepted"]]), (0, [q2]), out)
        self.assertFalse(in_the_project())

    def test_the_first_of_two_pieces_has_it(self):
        """Its own steps, one after the other, lead on: both come in without the file once the later run is right too."""
        q, wt = self.one(commit_it)
        q2 = self.another(q, "continued", lambda wt: (Path(wt) / "two.py").write_text("t = 2\n", encoding="utf-8"))
        why = self.stopped(q)
        git(wt, *why.split(f'git -C "{wt}" ')[1].split("`")[0].split())
        out, code = self.take(q)
        self.assertEqual(code, 2, out)
        run = self.item(q2)["run"]
        self.assertIn("not there as a commit of its own", out["refused"][0]["why"])
        self.assertIn(f"`ccx verify {run} --ok 1`", out["refused"][0]["why"])
        f = self.p.runs / run / "run.json"
        f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "verdict": {"ok": True}}), encoding="utf-8")
        out, code = self.take(q)
        self.assertEqual((code, [x["id"] for x in out["accepted"]]), (0, [q]), out)
        self.assertNotIn(".env", git(self.work, "log", "--name-only", "--format=").split())
        self.assertEqual(((self.work / ".env").exists(), (self.work / "two.py").exists()), (False, True))

    def test_an_earlier_piece_you_rejected_does_not_hide_it(self):
        q, wt = self.one()
        q2 = self.another(q, "continued", commit_it)
        f = self.p.runs / self.item(q)["run"] / "run.json"
        f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "verdict": {"ok": False}}), encoding="utf-8")
        why = {x["id"]: x["why"] for x in self.take(q2, dry_run=True)[0]["refused"]}[q2]
        self.assertIn("an earlier piece", why)
        self.assertIn(".env", why)
        self.assertNotIn("reset --soft", why)               # that one is settled first

    def test_one_that_comes_with_the_last_commit_is_seen_too(self):
        q, wt = self.one()
        head, real = git(self.work, "rev-parse", "HEAD"), autonomy.commit_sha

        def late(*args, **kw):
            commit_it(wt)
            return real(*args, **kw)
        with mock.patch.object(autonomy, "commit_sha", late):
            out, code = self.take(q)
        self.assertEqual((code, git(self.work, "rev-parse", "HEAD")), (2, head), out)
        self.assertIn(".env", out["refused"][0]["why"])

    def test_the_person_can_merge_it_by_hand(self):
        q, wt = self.one(commit_it)
        self.stopped(q)
        git(self.work, "merge", "-q", "--no-edit", git(wt, "rev-parse", "--abbrev-ref", "HEAD"))
        wq.update(self.work, q, verdict=True)
        self.assertNotIn("not_merged", finish_done(self.work, [q], []))
        self.assertTrue(wq.accepted(self.item(q)))
        self.assertEqual((self.work / ".env").read_text(encoding="utf-8"), FAKE)
