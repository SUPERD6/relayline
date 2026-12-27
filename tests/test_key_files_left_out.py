"""ccx never commits a file that looks like it holds a key and that git does not have yet: it stays on disk, every
answer names it, and what was checked before a merge still counts as the same content. Git in temp folders."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_accept_own_changes import OwnEnv, line  # noqa: E402
from test_autonomy import L2, _git_identity, git, record_of, repo_with_run  # noqa: E402,F401
from test_queue_pipeline import QEnv  # noqa: E402

from ccx import automerge, autonomy, holds, lanes, queue as wq, staging  # noqa: E402
from ccx.config import paths  # noqa: E402
from ccx.keyfiles import is_key  # noqa: E402
from ccx.leadview import compact_commit_state  # noqa: E402
from ccx.queuerules import finish_done  # noqa: E402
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


@pytest.mark.parametrize("way", ["lane", "merge"])
def test_the_title_of_the_commit_only_says_which_files(tmp_path, way):
    _, run_id = repo_with_run(tmp_path)
    rec = {**record_of(run_id), "mode": "write", "label": "the client with the unpaid bill"}
    wt = Path(rec["cwd"])
    for name in ("b 二.py", "c.py", "d.py"):
        put(wt, name, "x\n")
    end = " (ok)" if way == "lane" else ""
    assert lanes.commit_block(rec) if way == "lane" else autonomy.commit_sha(wt, run_id)[0]
    said = git(wt, "log", "-1", "--format=%B").strip()
    assert said == f"ccx run {run_id}: a.py, b 二.py, c.py and 1 more{end}"


LIM = {"max_blocks": 3, "max_tokens": 1}


def test_what_a_lane_and_the_queue_say_about_it(tmp_path):
    _, run_id = repo_with_run(tmp_path)
    rec = {**record_of(run_id), "mode": "write"}
    put(rec["cwd"])
    row, = lanes.walk([{"id": "q1"}], lambda it, warm: ({"id": "q1"}, rec), LIM)
    assert row["commit"] and row["left_out"]["files"] == [".env"] and "not_committed" not in row
    assert lanes.commit_said(rec) == {"left_out": row["left_out"]}
    assert lanes.commit_block(rec) is None and "not_committed" not in rec        # nothing else is there: no failure


def test_a_piece_that_could_not_be_committed_says_why(tmp_path, monkeypatch):
    _, run_id = repo_with_run(tmp_path)
    rec = {**record_of(run_id), "mode": "write"}
    monkeypatch.setattr(staging, "add_all", lambda git, wt: (1, "too many to leave out", [".env"]))
    row, = lanes.walk([{"id": "q1"}], lambda it, warm: ({"id": "q1"}, rec), LIM)
    assert "commit" not in row and "too many to leave out" in row["not_committed"] and row["left_out"]["files"] == [".env"]


def test_the_short_receipt_names_it_too():
    out, _ = compact_commit_state({"state": "committed", "files": [], "left_out": staging.said([".env"])})
    assert out["left_out"]["files"] == [".env"]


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
    ("x/oauth_creds.json", True), (".claude.json", True), ("ci/deploy.token", True), (".config/gh/hosts.yml", True),
    ("GitHub CLI/hosts.yml", True), ("inventory/hosts.yml", False), ("docs/secret-santa.txt", False),
    ("tokens.json", False),
    (".env.example", False), ("id_rsa.pub", False), ("env.py", False), ("credentials.py", False),
    ("docs/secrets.yaml.md", False), ("keys.txt", False), ("environment.yml", False), ("ssh/config", False)])
def test_names(name, key):
    assert is_key(name) is key


def test_every_sign_in_sub_agents_may_not_read_is_a_key_here_too():
    from ccx.credential_guard import LOGINS_BY_VARIABLE, OTHER_LOGINS
    bare = {"hosts.yml"}                     # GH_CONFIG_DIR's own file: which folder that is, only the variable says
    names = {*OTHER_LOGINS, *(name for _, name in LOGINS_BY_VARIABLE)} - bare
    assert [n for n in sorted(names) if not is_key(n.replace("*", "x"))] == []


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


@pytest.mark.parametrize("new", ["certs/server.pem", "tls.pem"])
def test_one_git_has_that_was_only_moved_is_not_lost(repo, new):
    put(repo, new, "old\n"), (repo / "server.pem").unlink()
    assert staging.left_out(repo) == []
    assert staging.add_all(autonomy._git, repo) == (0, "", [])
    assert sorted(staged(repo)) == [f"A\t{new}", "D\tserver.pem"]


def test_a_move_lets_nothing_else_in(repo):
    """Not a second copy, not another one under the same name, whether it was staged already or not."""
    put(repo, "a.pem", "old\n"), put(repo, "b.pem", "old\n"), put(repo, "certs/server.pem", "another\n"), put(repo)
    (repo / "server.pem").unlink()
    out = [".env", "b.pem", "certs/server.pem"]
    assert staging.left_out(repo) == out
    git(repo, "add", "-A")
    assert staging.add_all(autonomy._git, repo) == (0, "", out)
    assert staged(repo) == ["A\ta.pem", "D\tserver.pem"]


def test_one_moved_with_git_and_filled_in_later_is_named_every_time(repo):
    """What is staged is the moved file still, what is on disk is not: committing that one lets the next one in."""
    (repo / "certs").mkdir(), git(repo, "mv", "server.pem", "certs/server.pem"), put(repo, "certs/server.pem", "real\n")
    for text in ("real\n", "real too\n"):
        put(repo, "certs/server.pem", text), put(repo, "b.py", text)
        assert staging.add_all(autonomy._git, repo) == (0, "", ["certs/server.pem"])
        git(repo, "commit", "-qm", "piece")
        assert names_in(repo) == ["a.py", "b.py"]


def test_a_name_that_only_changed_its_case_is_moved(repo):
    """Where a disk does not tell the two apart, the old name is still found there."""
    git(repo, "mv", "server.pem", "Server.pem"), put(repo, "server.pem", "old\n")
    assert staging._new_to_git(repo, {"Server.pem"}, None) == set()


@pytest.mark.parametrize("first", ["TOKEN=\n", ""])
def test_one_made_from_the_sample_stays_out_before_and_after_it_is_filled_in(repo, first):
    put(repo, ".env.example", first), put(repo, "empty.pem", ""), git(repo, "add", "."), git(repo, "commit", "-qm", "sample")
    (repo / "empty.pem").unlink()
    for text in (first, FAKE):
        put(repo, ".env", text), put(repo, "b.py", text)
        assert staging.add_all(autonomy._git, repo) == (0, "", [".env"])
        git(repo, "commit", "-qm", "piece")
        assert ".env" not in names_in(repo)


def test_a_file_that_is_not_checked_out_is_not_gone(repo):
    git(repo, "update-index", "--skip-worktree", "server.pem"), (repo / "server.pem").unlink()
    put(repo, "b.pem", "old\n")
    assert staging.left_out(repo) == ["b.pem"]


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="every file can be read here")
def test_one_that_cannot_be_read_does_not_hide_a_move(repo):
    put(repo, "tls.pem", "old\n"), (repo / "server.pem").unlink(), put(repo, "a.pem").chmod(0)
    assert staging.left_out(repo) == ["a.pem"]


def test_one_that_was_taken_out_of_git_does_not_come_back(repo, tmp_path):
    wt = tmp_path / "w"
    git(repo, "worktree", "add", "-q", "-b", "piece", str(wt))
    git(wt, "rm", "-q", "--cached", "server.pem"), git(wt, "commit", "-qm", "it should not have been there")
    put(wt, "server.pem", "changed since\n"), put(wt, "x/server.pem"), put(wt, "b.py", "y = 1\n")
    assert staging.add_all(autonomy._git, wt) == (0, "", ["server.pem", "x/server.pem"]) and staged(wt) == ["A\tb.py"]


def test_one_that_a_merge_brings_in_is_not_new(repo):
    git(repo, "checkout", "-q", "-b", "other")
    put(repo, "theirs.pem", "theirs\n"), git(repo, "add", "."), git(repo, "commit", "-qm", "theirs")
    git(repo, "checkout", "-q", "-"), put(repo, "b.py", "y = 1\n"), git(repo, "add", "."), git(repo, "commit", "-qm", "ours")
    git(repo, "merge", "-q", "--no-commit", "--no-ff", "other")
    assert staging.add_all(autonomy._git, repo) == (0, "", []) and staged(repo) == ["A\ttheirs.pem"]


def test_more_than_one_command_line_holds_stages_nothing(repo, monkeypatch):
    put(repo), put(repo, "b.py", "y = 1\n")
    monkeypatch.setattr(staging, "ARGS_MAX", len(":(top,exclude,literal).env") + 2)      # the whole argument counts
    rc, why, out = staging.add_all(autonomy._git, repo)
    assert rc == 1 and "too many to leave out" in why and out == [".env"] and staged(repo) == [""]


def test_an_ignored_one_that_was_staged_by_force_is_still_named(repo):
    """Once it is out of the index git does not list it any more, so nobody can ask afterwards."""
    put(repo, ".gitignore", ".env\n"), put(repo), put(repo, "b.py", "y = 1\n")
    git(repo, "add", "-f", ".env")
    pin = {"head": git(repo, "rev-parse", "HEAD"), "dirty": True, "tree": full_tree(repo)}
    out = []
    sha, why = autonomy.commit_sha(repo, "m", approved=pin, out=out)
    assert sha and why is None and out == [".env"] and ".env" not in names_in(repo)
    assert staging.left_out(repo) == [] and autonomy.committed_matches(repo, sha, pin["tree"], out) is True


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

    def test_a_piece_you_merged_yourself_names_it_when_you_say_so(self):
        q, wt = self.one(put)
        git(self.work, "merge", "-q", "--no-edit", git(wt, "rev-parse", "--abbrev-ref", "HEAD"))
        wq.update(self.work, q, verdict=True)
        self.assertEqual(finish_done(self.work, [q], [])["left_out"][q]["files"], [".env"])
        with mock.patch.object(staging, "left_out", side_effect=holds.Held({})):     # git may not be asked here
            self.assertNotIn("left_out", finish_done(self.work, [q], []))
        with mock.patch.object(wq, "load", side_effect=wq.QueueUnreadable("busy")), \
                mock.patch.object(wq, "settle", return_value={}):                        # the verdict is written already
            self.assertEqual(finish_done(self.work, [q], []), {"id": q})
        wq.update(self.work, q, verdict=False)
        with mock.patch.object(staging, "left_out", side_effect=AssertionError):     # nor is there a need to
            self.assertNotIn("left_out", finish_done(self.work, [q], []))


class TestQueueRun(QEnv):
    """The whole command, with a fake agent that writes one."""
    def setUp(self):
        super().setUp()
        self.git_init()

    def piece(self, to, *more):
        return self.q("add", "piece", "--brief", "BIG: write a piece", "--minutes", "5", "--mode", "write", "--to", to, *more)["id"]

    def test_the_answer_of_a_run_names_it(self):
        self.piece("codex"), self.piece("codex", "--again")             # two writers at a time: each in a worktree
        rows = self.q("run", env={"FAKE_WRITE": ".env=" + FAKE, "FAKE_TOUCH": "1"})["results"]
        self.assertEqual([r["left_out"]["files"] for r in rows], [[".env"]] * 2, rows)
        for r in rows:
            self.assertNotIn(".env", names_in(r["worktree"]))
            self.assertTrue(r["commit"] and (Path(r["worktree"]) / ".env").exists())

    def test_the_answer_of_a_piece_that_was_split_names_it(self):
        i = self.piece("claude")
        self.q("add", "other", "--brief", "small", "--minutes", "5", "--mode", "write", "--to", "claude")
        parts = json.dumps([{"title": "one", "brief": "port one"}, {"title": "two", "brief": "port two", "deps": [0]}])
        rows = self.q("run", env={"FAKE_WRITE": ".env=" + FAKE, "FAKE_SPLIT_IF": "BIG", "FAKE_NEXT_STEP": parts})["results"]
        row, = [r for r in rows if r["id"] == i]
        self.assertEqual((len(row["split_into"]), row["left_out"]["files"]), (2, [".env"]), row)

    def test_the_answer_of_a_resume_names_it(self):
        i = self.piece("codex")
        wq.update(self.work, i, status="doing")
        rid = time.strftime("%Y%m%d-%H%M%S") + "-keys"
        wt = self.work.parent / ".ccx-worktrees" / self.work.name / rid
        git(self.work, "worktree", "add", "-q", "-b", f"ccx/{rid}", str(wt))
        put(wt), put(wt, "made.txt", "x")
        d = self.hub / "ccx" / "runs" / rid
        d.mkdir(parents=True)
        (d / "run.json").write_text(json.dumps({
            "run_id": rid, "label": f"q:{i}", "cwd": str(wt), "ok": True, "state": "finished", "kind": "ok",
            "mode": "write", "to": "codex", "attempts": [], "result": {"status": "done", "summary": "made it"}}),
            encoding="utf-8")
        row = self.q("resume")["results"][0]
        self.assertEqual((row["restored"], row["left_out"]["files"]), ("finished", [".env"]), row)
        self.assertTrue(row["commit"])
