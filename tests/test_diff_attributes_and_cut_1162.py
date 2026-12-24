"""The size of a change and the diff a review is given go by the .gitattributes the run started from; a text of which
only the first part is given says so on its last line; a diff git could not give is not reviewed as an empty one.
Git in temp folders, no CLI but the fake ones."""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parent / "scripts" / "eval"))
import fixround_replay  # noqa: E402
import review_replay  # noqa: E402
from test_autonomy import L2, _git_identity, git, record_of, repo_with_run  # noqa: E402,F401
from test_autonomy_merge_commits import edit_record  # noqa: E402

from ccx import automerge, autonomy, changed, namecheck, review, ways  # noqa: E402
from ccx.cli import main as ccx_main  # noqa: E402
from ccx.config import Paths, paths  # noqa: E402
from ccx.delegate import Request  # noqa: E402
from ccx.workspace import fix_delta, full_tree, run_snapshot, undo_snapshot, write_end_tree  # noqa: E402

VERSION = tuple(int(x) for x in re.findall(r"\d+", subprocess.run(["git", "--version"], capture_output=True,
                                                                  text=True).stdout)[:2])
attrs = pytest.mark.skipif(VERSION < (2, 41), reason="git before 2.41 reads only the working tree's .gitattributes")
NEW = "".join(f"z{i} = {i}\n" for i in range(100))


def git_takes_utf16(tmp_path) -> bool:
    """Can this git add a file whose .gitattributes say working-tree-encoding=UTF-16 (a git built with iconv)?"""
    d = tmp_path / "utf16-probe"
    d.mkdir()
    git(d, "init", "-q")
    (d / ".gitattributes").write_text("*.py working-tree-encoding=UTF-16\n", encoding="utf-8")
    (d / "a.py").write_bytes("a = 1\n".encode("utf-16"))
    return subprocess.run(["git", "add", "-A"], cwd=d, capture_output=True).returncode == 0


def run_with(tmp_path, files):
    """A finished run whose worktree has `files` ({name: bytes}) on top of the project's a.py."""
    repo, run_id = repo_with_run(tmp_path, lines=0)
    wt = Path(record_of(run_id)["cwd"])
    for name, data in files.items():
        (wt / name).write_bytes(data)
    edit_record(run_id, checked_tree=full_tree(wt))
    return repo, run_id, wt


def review_diff(run_id, wt):
    return review.changes(wt, run_snapshot(paths(), record_of(run_id)))[1]


# ---- .gitattributes ----

@pytest.mark.parametrize("line, data", [
    pytest.param("*.py -diff", NEW.encode(), marks=attrs), pytest.param("*.py binary", NEW.encode(), marks=attrs),
    ("*.py working-tree-encoding=UTF-16", NEW.encode("utf-16")), ("*.md -diff", NEW.encode())],
    ids=["-diff", "binary", "encoding", "another file"])
def test_the_size_is_counted_in_lines(tmp_path, line, data):
    if "encoding" in line and not git_takes_utf16(tmp_path):
        pytest.skip("this git cannot add a file with working-tree-encoding=UTF-16")
    _, run_id, wt = run_with(tmp_path, {".gitattributes": line.encode() + b"\n", "a.py": data})
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert out["merged"] is False and out["lines"] == 102, out            # 100 new lines, 1 old one, .gitattributes
    assert out["files"] == [".gitattributes", "a.py"] and any("too big" in x for x in out["why_not"]), out


@pytest.mark.parametrize("line", [b"", b"*.bin binary\n"])
def test_a_binary_file_still_counts_as_one_line(tmp_path, line):
    _, run_id, _ = run_with(tmp_path, {".gitattributes": line, "p.bin": bytes(range(256)) * 40})
    out = automerge.merge(paths(), run_id, L2)
    assert out["can_merge"] and out["lines"] == 1 + bool(line), out


@attrs
def test_attributes_the_project_had_are_kept(tmp_path):
    repo, run_id = repo_with_run(tmp_path, lines=0)
    wt = Path(record_of(run_id)["cwd"])
    (wt / ".gitattributes").write_bytes(b"*.lock -diff\n")
    (wt / "x.lock").write_bytes(b"1\n")
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "before the run")
    snap = undo_snapshot(wt)
    (wt / "x.lock").write_bytes(NEW.encode())
    (wt / ".gitattributes").unlink()
    assert autonomy._numstat(wt, snap["base"])[0] == 101 + 1         # never less than by the attributes of now
    assert "Binary files a/x.lock and b/x.lock differ" in review.changes(wt, snap)[1]


@attrs
@pytest.mark.parametrize("line", [b"*.py -diff\n", b"*.py binary\n"])
def test_the_review_is_given_the_lines_by_the_attributes_of_the_start(tmp_path, line):
    _, run_id, wt = run_with(tmp_path, {"a.py": b"y = 1\n"})
    write_end_tree(paths().runs / run_id, wt)
    (wt / ".gitattributes").write_bytes(line)
    (wt / "a.py").write_bytes(NEW.encode())
    diff = review_diff(run_id, wt)
    assert "Binary files" not in diff and all(f"+{x}" in diff.splitlines() for x in NEW.splitlines()), diff
    base = run_snapshot(paths(), record_of(run_id))["base"]
    delta = fix_delta(paths(), run_id, wt, base)                      # the fix alone, [review] fix_rereview = "focus"
    assert "Binary files" not in delta and "+z99 = 99" in delta.splitlines(), delta


def test_the_review_of_a_binary_file_says_it_is_one(tmp_path):
    _, run_id, wt = run_with(tmp_path, {"a.py": bytes(range(256)) * 4})
    assert "Binary files a/a.py and b/a.py differ" in review_diff(run_id, wt)


def test_a_project_without_a_commit_still_gives_the_new_files(tmp_path):
    git(tmp_path, "init", "-q")
    snap = undo_snapshot(tmp_path)
    (tmp_path / "n.py").write_text("x = 1\n", encoding="utf-8")
    names, diff = review.changes(tmp_path, snap)
    assert names == ["n.py"] and "+x = 1" in diff.splitlines()


# ---- a text given in part ----

def note(shown, total):
    return f"\\ ccx: only the first {shown} of {total} characters are shown here; open the file for the rest"


def test_a_long_new_file_says_it_is_shown_in_part(tmp_path):
    text = "".join(f"line_{i} = {i}\n" for i in range(600))
    _, run_id, wt = run_with(tmp_path, {"big.py": text.encode(), "fits.py": b"#" * 4000})
    diff = review_diff(run_id, wt)
    assert [x for x in diff.splitlines() if x.startswith("\\")] == [note(4000, len(text))], diff
    start, end = diff.index("+++ b/big.py"), diff.index("--- /dev/null\n+++ b/fits.py")
    assert diff[start:end].rstrip().endswith(note(4000, len(text))), diff
    shown = len(text[:4000].splitlines())
    assert review.changed_lines(diff) == shown + 1 and len(review._per_file(diff)["big.py"]) == shown
    for split in (fixround_replay.split_new_files, review_replay.split_diff):       # the replays rebuild the tree
        patch, new = split(diff)
        assert "ccx" not in patch and new["big.py"].rstrip("\n") == text[:4000].rstrip("\n"), patch


def test_a_diff_over_the_limit_says_so_at_its_end():
    diff = "diff --git a/a.py b/a.py\n" + "+x = 1\n" * 900
    text = review.brief("r1", "t", "s", diff, 5000)
    change = text.split("## The change (git diff", 1)[1]
    assert note(5000, len(diff)) in change.split("<<<ccx-ref ")[1].split("\nccx-ref ")[0].splitlines()[-2:], text
    assert "\\ ccx" not in review.brief("r1", "t", "s", diff, len(diff))
    focus = review._focus_brief("r1", "t", "s", diff, 5000, None, None, "", {"issues": ["x"], "delta": diff * 2})
    assert note(5000, 2 * len(diff)) in focus


def test_the_two_versions_of_a_way_say_so_too(tmp_path):
    _, run_id, _ = run_with(tmp_path, {"a.py": NEW.encode()})
    whole = ways._diff(paths(), record_of(run_id))
    assert ways._diff(paths(), record_of(run_id), len(whole)) == whole
    assert ways._diff(paths(), record_of(run_id), 300) == whole[:300] + "\n" + note(300, len(whole)) + "\n"


# ---- a diff git could not give ----

def reviewed(run_id, wt, monkeypatch, mode="on"):
    """review_run on the run's record with a reviewer that always passes -> (record["review"], the briefs it got)."""
    briefs = []

    def reviewer(req, p):
        briefs.append(req.brief)
        return {"ok": True, "run_id": "r", "attempts": [], "result": {"status": "done", "summary": "REVIEW: pass",
                                                                      "open_questions": []}}
    monkeypatch.setattr(review, "reviewers", lambda *a, **k: [("claude", "haiku", "low")])
    record = {**record_of(run_id), "review": None, "result": {"status": "done", "summary": "s", "files_changed": ["n.py"]}}
    review.review_run(Request(to="codex", brief="b", mode="write", cwd=wt, review=mode), paths(), {}, record, wt,
                      paths().runs / run_id, run_agent=reviewer)
    return record["review"], briefs


def git_fails(monkeypatch, word, how):
    real = subprocess.run

    def run(argv, *a, **k):
        if word in argv and "--name-only" not in argv:
            if how == "timeout":
                raise subprocess.TimeoutExpired(argv, 30)
            return subprocess.CompletedProcess(argv, 128, *(("", "fatal: no") if k.get("text") else (b"", b"fatal: no")))
        return real(argv, *a, **k)
    monkeypatch.setattr(changed.subprocess, "run", run)


@pytest.mark.parametrize("mode", ["on", "auto"])
@pytest.mark.parametrize("word, how", [("diff", "timeout"), ("diff", "exit"), ("ls-files", "exit"), ("diff", "no start")])
def test_a_diff_git_could_not_give_is_not_sent_to_a_reviewer(tmp_path, monkeypatch, word, how, mode):
    _, run_id, wt = run_with(tmp_path, {"a.py": NEW.encode(), "n.py": b"n = 1\n"})
    if how == "no start":
        start = paths().runs / run_id / "undo.json"
        start.write_text(start.read_text(encoding="utf-8").replace(git(wt, "rev-parse", "HEAD"), "0" * 40), encoding="utf-8")
    else:
        git_fails(monkeypatch, word, how)
    got, briefs = reviewed(run_id, wt, monkeypatch, mode)
    assert briefs == [] and got["verdict"] == "not-run" and f"git {word}" in got["error"], got
    names, diff = review.changes(wt, run_snapshot(paths(), record_of(run_id)))           # the same two for the others
    assert isinstance(names, list) and isinstance(diff, str)


def test_a_diff_git_gives_is_reviewed(tmp_path, monkeypatch):
    _, run_id, wt = run_with(tmp_path, {"a.py": NEW.encode()})
    got, briefs = reviewed(run_id, wt, monkeypatch)
    assert got["verdict"] == "pass" and len(briefs) == 1 and "+z99 = 99" in briefs[0], got


def test_a_run_in_a_project_without_a_commit_is_still_reviewed(tmp_path, monkeypatch):
    _, run_id, _ = run_with(tmp_path, {})
    new = tmp_path / "new"
    new.mkdir()
    git(new, "init", "-q")
    (paths().runs / run_id / "undo.json").write_text(json.dumps(undo_snapshot(new)), encoding="utf-8")
    (new / "n.py").write_text("n = 1\n", encoding="utf-8")
    got, briefs = reviewed(run_id, new, monkeypatch)
    assert got["verdict"] == "pass" and "+n = 1" in briefs[0], got


def test_others_that_read_the_diff_say_it_could_not_be_read(tmp_path, monkeypatch):
    _, run_id, wt = run_with(tmp_path, {"a.py": NEW.encode()})
    git_fails(monkeypatch, "diff", "exit")
    assert "git could not give the whole change: git diff: fatal: no" in ways._diff(paths(), record_of(run_id))
    assert "git diff: fatal: no" in namecheck.scan(wt, run_snapshot(paths(), record_of(run_id)))["skipped"]


@pytest.mark.parametrize("how", ["git fails", "no start"])
def test_namecheck_says_why_nothing_was_checked(tmp_path, monkeypatch, capsys, how):
    _, run_id, wt = run_with(tmp_path, {"a.py": NEW.encode()})
    if how == "git fails":
        git_fails(monkeypatch, "diff", "exit")
        why = "the change could not be read: git diff: fatal: no"
    else:
        (paths().runs / run_id / "undo.json").unlink()
        why = "no undo snapshot (not a git repo?)"
    assert ccx_main(["namecheck", "--run", run_id]) == 0
    assert capsys.readouterr().out == f"namecheck: not checked: {why}\n"


def test_a_way_does_not_give_its_planner_a_change_git_could_not_give(tmp_path, monkeypatch):
    def changes(cwd, snap, failed=None):
        failed.append("git diff: fatal: no")
        return [], ""
    monkeypatch.setattr(review, "changes", changes)
    briefs = []

    def runner(**kw):
        label = kw.get("label") or ""
        if label.startswith("review:"):
            briefs.append(kw["brief"])
        return {"run_id": f"r{len(briefs)}{label[-4:]}", "to": kw["to"], "attempts": [], "cwd": str(tmp_path),
                "ok": True, "session_id": "s", "result": {"status": "done", "summary": "REVIEW: pass"}}
    out = ways.run(Paths(tmp_path / "hub"), "task", {"way": "plan_build", "roles": {"planner": "claude",
                                                                                      "builder": "codex"}},
                   cwd=tmp_path, runner=runner)
    assert briefs == [] and out["acceptance"]["verdict"] == "not-run", out
    assert out["acceptance"]["error"] == "git diff: fatal: no", out


def test_control_characters_in_the_reason_become_spaces(tmp_path, monkeypatch, capsys):
    _, run_id, _ = run_with(tmp_path, {"a.py": NEW.encode()})
    odd = "".join(map(chr, (0x1B, 0x07, 0x08, 0x9B, 0x2028)))
    real = subprocess.run

    def run(argv, *a, **k):
        if "diff" in argv and "--name-only" not in argv:
            return subprocess.CompletedProcess(argv, 128, "", f"fatal:{odd}[31m no")
        return real(argv, *a, **k)
    monkeypatch.setattr(changed.subprocess, "run", run)
    assert ccx_main(["namecheck", "--run", run_id]) == 0
    out = capsys.readouterr().out
    assert out == "namecheck: not checked: the change could not be read: git diff: fatal: [31m no\n", repr(out)
