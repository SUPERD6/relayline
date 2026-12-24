"""ccx never commits a file that looks like it holds a key and that git does not have yet: it stays on disk, every
answer names it, and what was checked before a merge still counts as the same content. Git in temp folders."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_accept_own_changes import OwnEnv, line  # noqa: E402
from test_autonomy import L2, _git_identity, git, record_of, repo_with_run  # noqa: E402,F401

from ccx import automerge, autonomy, lanes, staging  # noqa: E402
from ccx.config import paths  # noqa: E402
from ccx.keyfiles import is_key  # noqa: E402
from ccx.receipt import commit_note  # noqa: E402
from ccx.workspace import commit_state, full_tree  # noqa: E402

FAKE = "TOKEN=not-a-real-one\n"


def put(folder, name=".env", text=FAKE):
    f = Path(folder) / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")
    return f


def names_in(folder, ref="HEAD"):
    return git(folder, "ls-tree", "-r", "--name-only", ref).splitlines()


def see_again(run_id):
    """The run's check and review saw the worktree as it is now."""
    f = paths().runs / run_id / "run.json"
    rec = json.loads(f.read_text(encoding="utf-8"))
    rec["checked_tree"] = full_tree(Path(rec["cwd"]))
    f.write_text(json.dumps(rec), encoding="utf-8")
    return rec


def test_a_piece_is_committed_without_it(tmp_path):
    _, run_id = repo_with_run(tmp_path)
    rec = {**record_of(run_id), "mode": "write"}
    wt = Path(rec["cwd"])
    put(wt), put(wt, "sub dir/server.pem"), put(wt, ".env.example", "TOKEN=\n")
    assert lanes.commit_block(rec)
    assert names_in(wt) == [".env.example", "a.py"]
    assert (wt / ".env").read_text(encoding="utf-8") == FAKE and (wt / "sub dir/server.pem").exists()


def test_the_automatic_merge_leaves_it_out_and_names_it(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    put(wt)
    see_again(run_id)
    dry = automerge.merge(paths(), run_id, L2)
    assert dry["can_merge"] and dry["files"] == ["a.py"] and dry["left_out"]["files"] == [".env"], dry
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert out["merged"] and out["left_out"]["files"] == [".env"], out
    assert names_in(repo) == ["a.py"] and not (repo / ".env").exists()
    assert (wt / ".env").read_text(encoding="utf-8") == FAKE


@pytest.mark.parametrize("name, key", [
    (".env", True), ("a/b/.ENV.local", True), ("prod.env", True), ("Server.PEM", True), ("id_ed25519", True),
    ("deploy/id_rsa_new", True), (".ssh/config", True), (".aws/anything", True), ("credentials.json", True),
    ("conf/secrets.yaml", True), ("钥匙/服务器.key", True),
    (".env.example", False), ("id_rsa.pub", False), ("env.py", False), ("credentials.py", False),
    ("docs/secrets.yaml.md", False), ("keys.txt", False), ("environment.yml", False), ("ssh/config", False)])
def test_names(name, key):
    assert is_key(name) is key


@pytest.fixture
def repo(tmp_path):
    d = tmp_path / "r"
    d.mkdir()
    git(d, "init", "-q")
    put(d, "a.py", "x = 1\n"), put(d, "server.pem", "old\n")
    git(d, "add", "."), git(d, "commit", "-qm", "init")
    return d


def staged(d):
    return git(d, "-c", "core.quotepath=false", "diff", "--cached", "--no-renames", "--name-status").split("\n")


def test_a_file_git_has_already_is_committed_as_before(repo):
    put(repo, "server.pem", "new\n"), put(repo, "new.pem")
    assert staging.add_all(autonomy._git, repo) == (0, "", ["new.pem"])
    assert staged(repo) == ["M\tserver.pem"]
    git(repo, "commit", "-qm", "changed")
    (repo / "server.pem").unlink()
    assert staging.add_all(autonomy._git, repo) == (0, "", ["new.pem"]) and staged(repo) == ["D\tserver.pem"]


@pytest.mark.parametrize("name", [".env", "sub dir/秘密.pem", "[a]*?.key" if os.name != "nt" else "[a].key"])
def test_one_that_was_staged_already_is_taken_out_again(repo, name):
    put(repo, name), put(repo, "b.py", "y = 1\n")
    git(repo, "add", "--", ":(literal)" + name)
    assert staging.add_all(autonomy._git, repo) == (0, "", [name])
    assert staged(repo) == ["A\tb.py"] and (repo / name).read_text(encoding="utf-8") == FAKE


def test_one_that_comes_while_git_is_adding_is_taken_out_again(repo):
    put(repo, "b.py", "y = 1\n")

    def late(wt, *args, **kw):
        if args[0] == "add":
            put(wt)
        return autonomy._git(wt, *args, **kw)
    assert staging.add_all(late, repo) == (0, "", [".env"]) and staged(repo) == ["A\tb.py"]


def test_from_a_subfolder_the_whole_worktree_counts(repo):
    put(repo), put(repo, "sub/c.py", "z = 1\n"), put(repo, "b.py", "y = 1\n")
    assert staging.add_all(autonomy._git, repo / "sub") == (0, "", [".env"])
    assert staged(repo) == ["A\tb.py", "A\tsub/c.py"]


def test_an_ignored_one_is_not_named(repo):
    put(repo, ".gitignore", ".env\n"), put(repo)
    assert staging.left_out(repo) == []


def test_nothing_is_staged_when_git_cannot_say(tmp_path):
    rc, why, out = staging.add_all(autonomy._git, tmp_path)
    assert (rc, out) == (1, []) and why
    assert staging.left_out(tmp_path) is None and staging.dirty(tmp_path) is None


def test_only_such_files_left_is_a_clean_worktree_and_makes_no_commit(repo):
    put(repo)
    head = git(repo, "rev-parse", "HEAD")
    assert staging.dirty(repo) is False
    assert autonomy.commit_sha(repo, "m") == (head, None) and git(repo, "rev-parse", "HEAD") == head
    put(repo, "b.py", "y = 1\n")
    assert staging.dirty(repo) is True


def test_the_content_that_was_approved_still_counts_without_it(repo):
    put(repo), put(repo, "b.py", "y = 1\n")
    pin = {"head": git(repo, "rev-parse", "HEAD"), "dirty": True, "tree": full_tree(repo)}
    sha, why = autonomy.commit_sha(repo, "m", approved=pin)
    assert sha and why is None and names_in(repo) == ["a.py", "b.py", "server.pem"]
    assert autonomy.committed_matches(repo, sha, pin["tree"], [".env"]) is True
    assert autonomy.committed_matches(repo, sha, pin["tree"]) is False       # nobody said it was left out
    put(repo, "b.py", "y = 2\n")
    git(repo, "commit", "-qam", "other content")
    assert autonomy.committed_matches(repo, "HEAD", pin["tree"], [".env"]) is False


def test_what_was_approved_and_then_changed_is_not_committed(repo):
    put(repo), put(repo, "b.py", "y = 1\n")
    pin = {"head": git(repo, "rev-parse", "HEAD"), "dirty": True, "tree": full_tree(repo)}
    put(repo, "b.py", "y = 2\n")
    sha, why = autonomy.commit_sha(repo, "m", approved=pin)
    assert sha is None and "changed during staging" in why


def test_the_receipt_does_not_ask_the_lead_to_commit_it(tmp_path):
    _, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    put(wt)
    note = commit_note(str(wt), commit_state(wt, None))
    assert note["files"] == ["a.py"] and note["left_out"]["files"] == [".env"]
    git(wt, "checkout", "-q", "a.py")
    note = commit_note(str(wt), commit_state(wt, None))
    assert note["state"] == "committed" and "next" not in note and note["left_out"]["files"] == [".env"]


class TestAccept(OwnEnv):
    def test_an_accept_leaves_it_out_and_names_it(self):
        q, wt = self.one(put)
        self.assertNotIn(".env", names_in(wt))
        out, code = self.take(q)
        self.assertEqual((code, [x["id"] for x in out["accepted"]]), (0, [q]), out)
        self.assertEqual(out["accepted"][0]["left_out"]["files"], [".env"])
        self.assertNotIn(".env", names_in(self.work))
        self.assertFalse((self.work / ".env").exists())
        self.assertTrue((Path(wt) / ".env").exists())
