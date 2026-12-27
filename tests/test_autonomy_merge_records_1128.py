"""#1128 and what goes with it in `ccx autonomy merge`: a value in a run record that is not what it should be is a
readable refusal; the reasons show names in a form that can be copied with the text around them; a `--base upstream`
run that was merged before is measured by what a merge would bring in; and the review, the check's fingerprint and the
merge all read the objects themselves. Git in temp folders, no CLI but the fake ones."""
import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_autonomy import (L2, _git_identity, git, record_of, repo_behind_upstream, repo_with_run,  # noqa: E402,F401
                           resume_of, run_ccx, run_env, work_repo, worktree_run)
from test_autonomy_merge_commits import edit_record, snapshot  # noqa: E402

from ccx import automerge, autonomy, review, timeouts  # noqa: E402
from ccx.config import paths  # noqa: E402
from ccx.workspace import full_tree, run_snapshot, unchanged, undo_snapshot  # noqa: E402

ODD = "work;part&2'b"             # an ordinary git branch name, no plain word in a command
SHOWN = "work?part?2?b"
NO_ID = "is not a run id (记录里写的续跑来源不是一个运行 id)"


def blob(d, data):
    r = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=d, input=data, capture_output=True, check=True)
    return r.stdout.decode().strip()


# ---- values in a record ----

@pytest.mark.parametrize("value", [7, ["x"], {"a": 1}, True, "../other", "a/b", "..", "one two", "a;b", "-x"], ids=repr)
def test_a_resumed_from_that_is_no_run_id_is_a_readable_refusal(tmp_path, value):
    repo, first = repo_with_run(tmp_path)
    last = resume_of(first, "20261025-000100-r1")["run_id"]
    edit_record(last, resumed_from=value)
    before = git(repo, "rev-parse", "HEAD")
    for apply in (False, True):
        out = automerge.merge(paths(), last, L2, apply=apply)
        assert out["can_merge"] is False and out["merged"] is False, out
        why = "\n".join(out["why_not"])
        assert f"the record of run {last} says it resumed" in why and NO_ID in why, out
        assert "Error" not in why and "a;b" not in why, out
    assert git(repo, "rev-parse", "HEAD") == before


def test_the_command_gives_json_for_such_a_record(tmp_path):
    repo, first = repo_with_run(tmp_path)
    last = resume_of(first, "20261025-000100-r1")["run_id"]
    edit_record(last, resumed_from=7)
    code, out = run_ccx(run_env(tmp_path), "autonomy", "merge", last, "--apply")
    assert code == 2 and out["can_merge"] is False and any(NO_ID in x for x in out["why_not"]), out


def test_a_branch_named_after_such_a_value_is_not_taken_for_the_runs(tmp_path):
    repo, first = repo_with_run(tmp_path)
    last = resume_of(first, "20261025-000100-r1")["run_id"]
    edit_record(last, resumed_from="a;b")
    git(Path(record_of(last)["cwd"]), "checkout", "-qb", "ccx/a;b")
    out = automerge.merge(paths(), last, L2, apply=True)
    assert out["merged"] is False and out["branch"] == f"ccx/{last}", out
    assert not any("a;b" in x for x in out["why_not"]), out


def test_a_record_of_the_resumed_run_that_json_cannot_read_is_a_refusal(tmp_path):
    _, first = repo_with_run(tmp_path)
    last = resume_of(first, "20261025-000100-r1")["run_id"]
    (paths().runs / first / "run.json").write_text("[" * 200_000, encoding="utf-8")
    out = automerge.merge(paths(), last, L2, apply=True)
    assert out["merged"] is False and any(f"the record of run {first}, which it resumed, cannot be read" in x
                                          for x in out["why_not"]), out


@pytest.mark.parametrize("value", [7, ["x"], {"a": 1}, "a;b", "HEAD", "work", "ab12", "a" * 41], ids=repr)
def test_a_base_sha_that_is_no_commit_id_is_a_readable_refusal(tmp_path, value):
    repo, run_id = repo_behind_upstream(tmp_path)
    edit_record(run_id, base_sha=value)
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert out["can_merge"] is False and out["merged"] is False, out
    assert any("the base_sha it records is not a commit id" in x for x in out["why_not"]), out
    assert not any("a;b" in x for x in out["why_not"]), out


# ---- names in the reasons ----

def test_names_in_the_reasons_are_shown_not_written_out(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)
    git(repo, "branch", "-m", ODD)
    texts = automerge.merge(paths(), run_id, L2, {"autonomy": {"protected": ["work*"]}})
    assert texts["into"] == ODD                                            # the exact name stays in the result
    head = git(repo, "rev-parse", "HEAD")
    said = [*texts["why_not"], autonomy.already_in(repo, head, ODD, head), autonomy.already_in(repo, "0" * 40, ODD, head),
            autonomy.project_moved(repo, ODD, "0" * 40), autonomy.project_moved(repo, "other;one", head)]
    assert "is protected" in said[0] and len(said) == 5 and all(said), said
    assert not any(ODD in x or "other;one" in x for x in said) and all(SHOWN in x for x in said), said


def test_names_of_the_upstream_and_of_the_worktrees_branch_are_shown_too(tmp_path):
    repo, run_id = repo_behind_upstream(tmp_path)
    git(repo, "branch", "-m", ODD)
    edit_record(run_id, base_ref="origin/" + ODD)
    git(Path(record_of(run_id)["cwd"]), "checkout", "-qb", "side;one")
    why = automerge.merge(paths(), run_id, L2)["why_not"]
    assert any(f"{SHOWN} is missing 1 commit(s)" in x and f"(origin/{SHOWN} at " in x for x in why), why
    assert any("the worktree is on side?one, not a branch of this run" in x for x in why), why
    assert not any(ODD in x or "side;one" in x for x in why), why


def test_plain_names_read_as_before(tmp_path):
    repo, run_id = repo_behind_upstream(tmp_path)
    assert any("work is missing 1 commit(s) that this run started from (origin/work at " in x
               for x in automerge.merge(paths(), run_id, L2)["why_not"])


@pytest.mark.parametrize("theirs", ["changed", "deleted"])
@pytest.mark.parametrize("name, says", [("说明.md", "说明.md"), ("a;b.txt", "a?b.txt")])
def test_files_in_conflict_are_named_readably(tmp_path, name, says, theirs):
    """The work branch changes `name` after the run started from it; the run changes or deletes it."""
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    (repo / name).write_text("one\n", encoding="utf-8")
    git(repo, "add", "--", name)
    git(repo, "commit", "-qm", "the file")
    git(wt, "merge", "-q", "--ff-only", "work")
    snapshot(run_id, wt)
    (wt / "a.py").write_text("x = 1\n", encoding="utf-8")
    if theirs == "changed":
        (wt / name).write_text("theirs\n", encoding="utf-8")
    else:
        (wt / name).unlink()
    edit_record(run_id, checked_tree=full_tree(wt))
    (repo / name).write_text("ours\n", encoding="utf-8")
    git(repo, "commit", "-qam", "ours")
    before = git(repo, "rev-parse", "HEAD")
    out = automerge.merge(paths(), run_id, L2, apply=True)
    kind = "content" if theirs == "changed" else "modify/delete"
    assert out["why_not"] == [f"merge failed, aborted: conflict ({kind}) in {says} (这些文件和项目里的改动冲突)"], out
    assert git(repo, "rev-parse", "HEAD") == before and git(repo, "status", "--porcelain") == ""
    again = autonomy.merge_branch(repo, f"ccx/{run_id}", "m")              # what `ccx q accept` reads
    assert again["conflicts"] == [name] and "CONFLICT" in again["error"] and again["merged"] is False, again


def test_a_file_in_the_way_is_named(tmp_path):
    repo, run_id = repo_with_run(tmp_path, lines=0)
    wt = Path(record_of(run_id)["cwd"])
    (wt / "new.txt").write_text("theirs\n", encoding="utf-8")
    edit_record(run_id, checked_tree=full_tree(wt))
    (repo / "new.txt").write_text("not tracked\n", encoding="utf-8")
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert out["merged"] is False and "new.txt: there in the project folder and not in git" in out["why_not"][0], out
    assert (repo / "new.txt").read_text(encoding="utf-8") == "not tracked\n"


# ---- an upstream-based run that was merged before ----

def merged_then_resumed(tmp_path, upstream, change):
    """The first run's 3 lines are merged; its resume starts there and makes `change` in the worktree."""
    repo, first = repo_behind_upstream(tmp_path) if upstream else repo_with_run(tmp_path)
    if upstream:
        git(repo, "merge", "-q", "--ff-only", "origin/work")
    assert automerge.merge(paths(), first, L2, apply=True)["merged"]
    wt = Path(record_of(first)["cwd"])
    last = resume_of(first, "20261117-000100-r1")["run_id"]
    snapshot(last, wt)
    change(wt)
    edit_record(last, checked_tree=full_tree(wt))
    return repo, last


def adds(wt):
    (wt / "more.py").write_text("m = 1\n", encoding="utf-8")


def takes_back(wt):
    (wt / "a.py").write_text("x = 1\n", encoding="utf-8")


def rewrites(wt):
    (wt / "a.py").write_text("x = 1\n" + "".join(f"z{i} = {i}\n" for i in range(3)), encoding="utf-8")


@pytest.mark.parametrize("change, lines, files", [(adds, 1, ["more.py"]), (takes_back, 3, ["a.py"]), (rewrites, 6, ["a.py"])])
@pytest.mark.parametrize("upstream", [False, True], ids=["from HEAD", "from the upstream"])
def test_the_size_is_that_of_what_a_merge_brings_in(tmp_path, upstream, change, lines, files):
    repo, last = merged_then_resumed(tmp_path, upstream, change)
    out = automerge.merge(paths(), last, L2, apply=True)
    assert out["merged"] and (out["lines"], out["files"]) == (lines, files), out
    assert git(repo, "diff", "--name-only", "HEAD^1", "HEAD").split() == files
    assert json.loads((paths().runs / last / "merge.json").read_text(encoding="utf-8"))["lines"] == lines


@pytest.mark.parametrize("upstream", [False, True], ids=["from HEAD", "from the upstream"])
def test_the_limit_counts_a_rewrite_of_merged_lines_in_full(tmp_path, upstream):
    _, last = merged_then_resumed(tmp_path, upstream, rewrites)
    out = automerge.merge(paths(), last, L2, {"autonomy": {"max_lines": 5}}, apply=True)
    assert out["merged"] is False and any("too big" in x and "6 lines in 1 files" in x for x in out["why_not"]), out


@pytest.mark.parametrize("asked", ["merge-base HEAD", "merge-base --is-ancestor"])
def test_a_size_git_gives_no_start_for_is_not_guessed(tmp_path, monkeypatch, asked):
    repo, last = merged_then_resumed(tmp_path, True, adds)
    real = autonomy._git
    monkeypatch.setattr(autonomy, "_git", lambda cwd, *args, **kw: (128, "fatal: no answer") if " ".join(args).startswith(
        asked) else real(cwd, *args, **kw))
    before = git(repo, "rev-parse", "HEAD")
    out = automerge.merge(paths(), last, L2, apply=True)
    assert out["can_merge"] is False and out["merged"] is False and git(repo, "rev-parse", "HEAD") == before, out
    assert any(x.startswith("cannot measure the change") and "fatal: no answer" in x for x in out["why_not"]), out
    assert "nothing changed" not in out["why_not"] and out["lines"] == 0, out


def test_an_upstream_run_that_did_nothing_is_nothing_changed(tmp_path):
    repo, run_id = repo_behind_upstream(tmp_path)
    git(repo, "merge", "-q", "--ff-only", "origin/work")
    wt = Path(record_of(run_id)["cwd"])
    git(wt, "checkout", "-q", "--", "a.py")
    edit_record(run_id, checked_tree=full_tree(wt))
    assert automerge.merge(paths(), run_id, L2)["why_not"] == ["nothing changed"]


# ---- the objects themselves ----

def test_the_review_is_given_the_whole_change_with_a_replace_ref_on_a_file(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    git(wt, "replace", git(repo, "rev-parse", "HEAD:a.py"), blob(wt, b"x = 1\ny0 = 0\n"))
    _, diff = review.changes(wt, run_snapshot(paths(), record_of(run_id)))
    assert [x for x in diff.splitlines() if x.startswith("+y")] == ["+y0 = 0", "+y1 = 1", "+y2 = 2"], diff
    assert automerge.merge(paths(), run_id, L2)["lines"] == 3


def test_what_is_merged_is_the_checked_tree_with_a_replace_ref_on_it(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    tree = full_tree(wt)
    row = f"100644 blob {blob(wt, b'x = 2')}\ta.py\n".encode()
    other = subprocess.run(["git", "mktree"], cwd=wt, input=row, capture_output=True, check=True).stdout.decode().strip()
    git(wt, "replace", tree, other)
    assert automerge.merge(paths(), run_id, L2, apply=True)["merged"]
    git(repo, "replace", "-d", tree)
    assert git(repo, "show", "HEAD:a.py") == "x = 1\ny0 = 0\ny1 = 1\ny2 = 2"
    assert "y2 = 2" in (repo / "a.py").read_text(encoding="utf-8")


def test_a_project_that_joins_its_old_history_with_a_replace_ref_still_merges(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    root = git(repo, "rev-parse", "HEAD")
    old = git(repo, "commit-tree", f"{root}^{{tree}}", "-m", "years ago")
    git(repo, "replace", "--graft", root, old)
    assert git(repo, "log", "--format=%s").splitlines()[-1] == "years ago"
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert out["merged"] and out["lines"] == 3, out


def other_file(repo, what):
    """A replace ref on HEAD's a.py, its tree or the commit, whose a.py has one more line -> the real HEAD."""
    head, fake = git(repo, "rev-parse", "HEAD"), blob(repo, b"x = 1\nearlier = 1\n")
    if what == "file":
        git(repo, "replace", git(repo, "rev-parse", "HEAD:a.py"), fake)
        return head
    row = f"100644 blob {fake}\ta.py\n".encode()
    tree = subprocess.run(["git", "mktree"], cwd=repo, input=row, capture_output=True, check=True).stdout.decode().strip()
    if what == "tree":
        git(repo, "replace", git(repo, "rev-parse", "HEAD^{tree}"), tree)
    else:
        git(repo, "replace", head, git(repo, "commit-tree", tree, "-m", "other"))
    return head


@pytest.mark.parametrize("what", ["file", "tree", "commit"])
def test_a_worktree_is_made_from_the_commit_itself_with_a_replace_ref_on_it(tmp_path, what):
    repo = work_repo(tmp_path)
    head = other_file(repo, what)
    code, res = run_ccx({**run_env(tmp_path), "FAKE_WRITE": "new.py=n"}, *worktree_run(repo))
    rec = record_of(res["run_id"])
    snap = run_snapshot(paths(), rec)
    assert code == 0 and snap["base"] == head, (res, snap)                 # nothing uncommitted when the run began
    out = automerge.merge(paths(), res["run_id"], L2, apply=True)
    assert out["merged"] and out["files"] == ["new.py"] == review.changes(Path(rec["cwd"]), snap)[0], out
    git(repo, "replace", "-d", *git(repo, "replace", "-l").split())
    assert git(repo, "show", "HEAD:a.py") == "x = 1"


def test_what_a_run_changed_is_told_by_the_objects_themselves(tmp_path):
    repo = work_repo(tmp_path)
    snap = undo_snapshot(repo)
    other_file(repo, "tree")
    assert unchanged(snap) is True and timeouts.changed_paths(snap) == []
    (repo / "a.py").write_text("x = 1\nearlier = 1\n", encoding="utf-8")
    assert unchanged(snap) is False and timeouts.changed_paths(snap) == ["a.py"]


def test_every_git_call_of_these_modules_reads_the_objects_themselves():
    """The modules that make a run's worktree, record its start, compare, show and merge it: each git they start gets
    the environment of `runners.real_objects`. A fetch only talks to the remote."""
    calls = 0
    for name in ("autonomy", "check_baseline", "review", "timeouts", "ui", "workspace"):
        source = (Path(autonomy.__file__).parent / f"{name}.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        named = {t.id for a in ast.walk(tree) if isinstance(a, ast.Assign) and "real_objects(" in ast.unparse(a.value)
                 for t in a.targets if isinstance(t, ast.Name)}
        for c in ast.walk(tree):
            if not (isinstance(c, ast.Call) and ast.unparse(c.func) in ("subprocess.run", "subprocess.Popen")):
                continue
            argv = ast.unparse(c.args[0]) if c.args else ""
            if "git_exe(" not in argv or "'fetch'" in argv:
                continue
            calls += 1
            env = next((ast.unparse(k.value) for k in c.keywords if k.arg == "env"), "")
            assert env.startswith("real_objects(") or env in named, f"ccx/{name}.py:{c.lineno}"
    assert calls >= 10


# ---- protected branches ----

@pytest.mark.parametrize("name, kept", [("main", True), ("release/1.2", True), ("dev", True), ("work", False),
                                        ("feature/main", False)])
def test_protected_branches_are_told_by_their_name(tmp_path, name, kept):
    repo = work_repo(tmp_path)
    git(repo, "update-ref", "refs/remotes/origin/dev", "HEAD")
    git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/dev")
    for form in (name, f"refs/heads/{name}"):
        assert autonomy.protected(repo, form, autonomy.DEFAULTS["protected"]) is kept, form
    assert autonomy.protected(repo, "wip/x", ["wip/*"]) and not autonomy.protected(repo, "wip", ["wip/*"])
