"""The size of a change and the diff a review is given go by the .gitattributes the run started from; a text of which
only the first part is given says so on its last line. Git in temp folders, no CLI but the fake ones."""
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

from ccx import autonomy, review, ways  # noqa: E402
from ccx.config import paths  # noqa: E402
from ccx.workspace import fix_delta, full_tree, run_snapshot, undo_snapshot, write_end_tree  # noqa: E402

VERSION = tuple(int(x) for x in re.findall(r"\d+", subprocess.run(["git", "--version"], capture_output=True,
                                                                  text=True).stdout)[:2])
attrs = pytest.mark.skipif(VERSION < (2, 41), reason="git before 2.41 reads only the working tree's .gitattributes")
NEW = "".join(f"z{i} = {i}\n" for i in range(100))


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
def test_the_size_does_not_depend_on_attributes_the_run_added(tmp_path, line, data):
    _, run_id, _ = run_with(tmp_path, {".gitattributes": line.encode() + b"\n", "a.py": data})
    out = autonomy.merge(paths(), run_id, L2, apply=True)
    assert out["merged"] is False and out["lines"] == 102, out            # 100 new lines, 1 old one, .gitattributes
    assert out["files"] == [".gitattributes", "a.py"] and any("too big" in x for x in out["why_not"]), out


@pytest.mark.parametrize("line", [b"", b"*.bin binary\n"])
def test_a_binary_file_still_counts_as_one_line(tmp_path, line):
    _, run_id, _ = run_with(tmp_path, {".gitattributes": line, "p.bin": bytes(range(256)) * 40})
    out = autonomy.merge(paths(), run_id, L2)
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
def test_the_review_is_given_the_lines_whatever_attributes_the_run_added(tmp_path, line):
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
    assert note(5000, len(diff)) in text.split("```diff")[1].split("```")[0].splitlines()[-2:], text
    assert "\\ ccx" not in review.brief("r1", "t", "s", diff, len(diff))
    focus = review._focus_brief("r1", "t", "s", diff, 5000, None, None, "", {"issues": ["x"], "delta": diff * 2})
    assert note(5000, 2 * len(diff)) in focus


def test_the_two_versions_of_a_way_say_so_too(tmp_path):
    _, run_id, _ = run_with(tmp_path, {"a.py": NEW.encode()})
    whole = ways._diff(paths(), record_of(run_id))
    assert ways._diff(paths(), record_of(run_id), len(whole)) == whole
    assert ways._diff(paths(), record_of(run_id), 300) == whole[:300] + "\n" + note(300, len(whole)) + "\n"
