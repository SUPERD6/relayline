"""#1018: four more readers of git's `-z` output keep a CR inside a name (same cause as #1007: text mode turns CR and
CR LF into LF).

The first group feeds made-up `-z` bytes through a fake `subprocess.run` and runs on every system. The last test uses
a real git and real files, only where such a name can exist (Linux; Windows refuses CR, macOS is not run in the PR's
CI and treats special names differently)."""
import subprocess
import sys

import pytest

from ccx import check_baseline, gitstate, relay_state, timeouts
from ccx.workspace import undo_snapshot

LINUX_ONLY = pytest.mark.skipif(not sys.platform.startswith("linux"),
                                reason="a file name with CR: Windows refuses it, macOS is left out on purpose")


def _fake_run(monkeypatch, answers):
    """`answers(argv)` gives the bytes (or None for an empty answer) a real git would print. A caller that asks for
    text mode gets what text mode makes of them: CR LF and lone CR become LF. Returns the list of calls."""
    calls = []

    def run(argv, **kw):
        calls.append((argv, kw))
        out = answers(argv) or b""
        if kw.get("text") or kw.get("universal_newlines") or kw.get("encoding"):
            out = out.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")
            return subprocess.CompletedProcess(argv, 0, out, "")
        return subprocess.CompletedProcess(argv, 0, out, b"")

    monkeypatch.setattr(subprocess, "run", run)
    return calls


def test_timeouts_changed_paths_keeps_cr_and_skips_a_name_that_was_there_before(monkeypatch, tmp_path):
    def answers(argv):
        if "diff" in argv:
            return b"t\rracked.txt\0c\r\nd.txt\0"
        if "ls-files" in argv:
            return b"was\rthere.txt\0new\rfile.txt\0.ccx/x\0"

    _fake_run(monkeypatch, answers)
    snap = {"repo": str(tmp_path), "base": "abc", "untracked": ["was\rthere.txt"]}
    assert timeouts.changed_paths(snap) == sorted(["t\rracked.txt", "c\r\nd.txt", "new\rfile.txt"])


def test_check_baseline_git_returns_the_z_output_as_it_is_and_cleans_up_the_rest(monkeypatch, tmp_path):
    def answers(argv):
        if "-z" in argv:
            return b"a\rb.txt\0c\r\nd.txt\0"
        return b"abc\r\n"

    _fake_run(monkeypatch, answers)
    assert check_baseline._git(tmp_path, "ls-files", "-z").split("\0") == ["a\rb.txt", "c\r\nd.txt", ""]
    # a command without -z: the same result as before (text mode, then strip)
    assert check_baseline._git(tmp_path, "rev-parse", "HEAD") == "abc"


def test_non_z_commands_get_exactly_what_text_mode_gave(monkeypatch, tmp_path):
    """No `-z`: CR LF and a lone CR become LF as before, then (check_baseline only) the ends are stripped."""
    _fake_run(monkeypatch, lambda argv: b"a\rb\r\r\nc\r")
    assert check_baseline._git(tmp_path, "rev-parse", "HEAD") == "a\nb\n\nc"
    assert relay_state.git(tmp_path, "rev-parse", "HEAD") == "a\nb\n\nc\n"


def test_gitstate_clean_reads_a_name_with_cr_as_it_is(monkeypatch, tmp_path):
    """A skipped file is matched by its real path: with CR turned into LF the match fails and the tree looks dirty."""
    def answers(argv):
        if "-z" in argv:
            return b"?? a\rb.txt\0"
        if "--show-toplevel" in argv:
            return (str(tmp_path) + "\n").encode()

    _fake_run(monkeypatch, answers)
    assert gitstate.clean(tmp_path, ignore=(tmp_path / "a\rb.txt",)) is True
    assert gitstate.clean(tmp_path, ignore=(tmp_path / "a\nb.txt",)) is False
    assert gitstate.clean(tmp_path) is False


def test_gitstate_clean_reads_the_old_name_of_a_rename_with_cr(monkeypatch, tmp_path):
    def answers(argv):
        if "-z" in argv:
            return b"R  new\rname.txt\0old\rname.txt\0"
        if "--show-toplevel" in argv:
            return (str(tmp_path) + "\n").encode()

    _fake_run(monkeypatch, answers)
    assert gitstate.clean(tmp_path, ignore=(tmp_path / "new\rname.txt", tmp_path / "old\rname.txt")) is True
    assert gitstate.clean(tmp_path, ignore=(tmp_path / "new\rname.txt",)) is False


def test_relay_state_snapshot_keeps_cr_in_the_rows_and_in_the_names_it_fingerprints(monkeypatch, tmp_path):
    def answers(argv):
        if "status" in argv:
            return b" M a\rb.txt\0R  new\r.txt\0old\r.txt\0"
        if "rev-parse" in argv:
            return b"abc123\n"

    _fake_run(monkeypatch, answers)
    seen = []
    monkeypatch.setattr(relay_state, "fingerprint", lambda cwd, names, deadline: seen.append(list(names)) or "fp")
    out = relay_state.snapshot(tmp_path)
    assert out["uncommitted"] == [" M a\rb.txt", "R  new\r.txt"]
    assert seen == [["a\rb.txt", "new\r.txt", "old\r.txt"]]
    assert out["head"] == "abc123" and "snapshot_status" not in out


# --- real git, real files --------------------------------------------------------------------------------------
def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, stdin=subprocess.DEVNULL)


@LINUX_ONLY
def test_real_changed_paths_does_not_count_a_cr_named_file_that_was_there_before(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "gc.auto", "0")
    _git(repo, "config", "maintenance.auto", "false")
    (repo / "t\rracked.txt").write_text("one\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    (repo / "was\rthere.txt").write_text("before the run\n", encoding="utf-8")
    snap = undo_snapshot(repo)
    (repo / "t\rracked.txt").write_text("changed by the run\n", encoding="utf-8")
    (repo / "new\rfile.txt").write_text("made by the run\n", encoding="utf-8")
    assert timeouts.changed_paths(snap) == ["new\rfile.txt", "t\rracked.txt"]
