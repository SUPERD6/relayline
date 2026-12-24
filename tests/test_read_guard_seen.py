"""run.json says that the check on a read-only Claude run's shell commands was on only when it was called in that run.
Passing it to Claude Code is no proof that Claude Code ran it. Fake CLI, the real check."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from ccx import readguard
from ccx.agents import claude_start
from ccx.config import Paths
from test_ccx import Env
from test_untracked_edit_1558 import make_repo

NOT_SEEN = "in a read-only run, and nothing shows that ccx's check looked at"


class TestRun(Env):
    def look(self, *extra, mode="read", to="claude", **env):
        r = self.ccx("run", "--to", to, "--mode", mode, "--review", "off", *extra, "look at a.py", env=env)
        out = json.loads(r.stdout)
        run_dir = Paths(self.hub).runs / out["run_id"]
        return out, json.loads((run_dir / "run.json").read_text(encoding="utf-8")), r.stderr

    def test_it_is_on_once_it_looked_at_a_command(self):
        out, rec, err = self.look("--no-fallback", FAKE_BASH="git status;;git push")
        self.assertEqual((rec["read_guard"], rec["read_guard_checked"]), ("on", 2))      # one of them it refused
        self.assertNotIn("read_guard_unchecked", rec)
        self.assertNotIn(NOT_SEEN, out["recap"] + err)

    def test_commands_it_was_not_called_for_are_said_first_and_change_no_result(self):
        out, rec, err = self.look("--no-fallback", FAKE_BASH="git status;;git log --oneline", FAKE_HOOKS="0")
        said = f"2 shell commands were asked for {NOT_SEEN} them"
        self.assertEqual((rec["read_guard"], rec["read_guard_unchecked"]), (f"not confirmed: {said}", 2))
        self.assertIn(said, out["recap"])
        self.assertIn(f"ccx: warning: {said}", err)
        self.assertEqual(out["read_guard_unchecked"], 2)          # the whole receipt, not the one line of a clean run
        self.assertIs(out["ok"], True)

    def test_a_run_without_a_shell_command_is_not_called_on_and_nobody_is_bothered(self):
        out, rec, err = self.look("--no-fallback")
        self.assertEqual(rec["read_guard"], "not confirmed: no Bash call was seen, and the check was not called")
        self.assertNotIn("confirm", out["recap"] + err)
        self.assertNotIn("read_guard_unchecked", out)

    def test_of_a_reviewer_it_is_a_note_in_the_review(self):
        make_repo(self.work)
        r = self.ccx("run", "--from", "claude", "--to", "codex", "--mode", "write", "--review", "on", "--reviewer", "claude",
                     "add a.py", env={"FAKE_WRITE_CODEX": f"{self.work}{os.sep}a.py=x = 1", "FAKE_BASH": "git status", "FAKE_HOOKS": "0"})
        out = json.loads(r.stdout)
        self.assertIn(f"[ccx] the reviewer: 1 shell command was asked for {NOT_SEEN} it", (out["review"].get("notes") or [""])[0], r.stderr)
        self.assertEqual((out["ok"], out["review"]["verdict"]), (True, "pass"))          # a note: the verdict is the reviewer's

    def test_a_write_run_has_none_and_says_nothing(self):
        out, rec, err = self.look("--no-fallback", mode="write", FAKE_BASH="git status")
        self.assertFalse([k for k in rec if k.startswith("read_guard")])
        self.assertNotIn(NOT_SEEN, out["recap"] + err)

    def test_the_second_opinion_says_it_too(self):
        r = self.ccx("ask", "--from", "codex", "--to", "claude", "is a.py right?", env={"FAKE_BASH": "git status", "FAKE_HOOKS": "0"})
        self.assertEqual(json.loads(r.stdout)["read_guard_unchecked"], 1, r.stdout + r.stderr)


def asked(tmp_path, record, monkeypatch, check=None):
    monkeypatch.setattr(claude_start, "_claude_version", lambda: "2.1.316 (Claude Code)")
    monkeypatch.delenv("CCX_CLAUDE_SETTINGS", raising=False)
    return claude_start.ask_read_guard({}, [], record, tmp_path, check, False)


def bash(*ids, name="Bash"):
    return "\n".join(json.dumps({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": i, "name": name, "input": {"command": "ls"}}]}}) for i in ids)


def answers(*ids):
    return "\n" + "\n".join(json.dumps({"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": i, "content": "ok"}]}}) for i in ids)


def test_before_ccx_has_looked_it_is_not_called_on(tmp_path, monkeypatch):
    record = {"attempts": []}
    kw = asked(tmp_path, record, monkeypatch, "pytest -q")
    assert record["read_guard"] == "not confirmed: ccx looks when the agent has ended"
    assert kw["read_guard"] is True and kw["read_guard_allow"] == ("pytest -q",)


def test_an_attempt_without_it_is_not_made_up_for_by_the_next(tmp_path, monkeypatch, capsys):
    record = {"attempts": []}
    claude_start.settle_read_guard(record, asked(tmp_path, record, monkeypatch), bash("a", "b"))
    record["attempts"].append({})
    kw = asked(tmp_path, record, monkeypatch)
    kw["read_guard_seen"].write_bytes(b"..")
    claude_start.settle_read_guard(record, kw, bash("c", "d"))
    assert record["read_guard"].startswith("not confirmed: 2 shell commands were asked for")
    assert record["read_guard_checked"] == 2
    assert capsys.readouterr().err.count(NOT_SEEN) == 1


def test_an_attempt_that_ran_no_command_keeps_what_the_one_before_showed(tmp_path, monkeypatch):
    record = {"attempts": []}
    kw = asked(tmp_path, record, monkeypatch)
    kw["read_guard_seen"].write_bytes(b".")
    claude_start.settle_read_guard(record, kw, bash("a"))
    record["attempts"].append({})
    claude_start.settle_read_guard(record, asked(tmp_path, record, monkeypatch), "")
    assert record["read_guard"] == "on"


def test_fewer_checks_than_answered_calls_is_not_on_and_brings_no_warning(tmp_path, monkeypatch, capsys):
    for marks, said in ((b"..", "on"), (b".", "not confirmed: 2 Bash calls were answered, the check was called 1 times")):
        record = {"attempts": []}
        kw = asked(tmp_path, record, monkeypatch)
        kw["read_guard_seen"].write_bytes(marks)
        claude_start.settle_read_guard(record, kw, bash("a", "b", "c") + answers("a", "b", "r"))     # c: ended before it ran
        assert record["read_guard"] == said
    record["attempts"].append({})
    kw = asked(tmp_path, record, monkeypatch)
    kw["read_guard_seen"].write_bytes(b".")
    claude_start.settle_read_guard(record, kw, bash("d") + answers("d"))
    assert record["read_guard"] == said                        # the next attempt does not make up for it
    assert not capsys.readouterr().err


def test_an_attempt_that_had_a_shell_and_no_check_is_not_hidden_by_the_next(tmp_path, monkeypatch, capsys):
    record = {"attempts": []}
    assert claude_start.ask_read_guard({}, ["--bare"], record, tmp_path, None, False) == {}
    off = record["read_guard"]
    record["attempts"].append({})
    kw = asked(tmp_path, record, monkeypatch)
    kw["read_guard_seen"].write_bytes(b".")
    claude_start.settle_read_guard(record, kw, bash("a") + answers("a"))
    assert off.startswith("off: --bare") and record["read_guard"] == f"{off} (in another attempt of this run)"


@pytest.mark.parametrize("marks, first", [(b"..", "on"), (b".", "not confirmed: 2 Bash calls were answered")])
def test_an_attempt_without_a_shell_changes_nothing_of_the_one_before(tmp_path, monkeypatch, marks, first):
    record = {"attempts": []}
    kw = asked(tmp_path, record, monkeypatch)
    kw["read_guard_seen"].write_bytes(marks)
    claude_start.settle_read_guard(record, kw, bash("a", "b") + answers("a", "b"))
    record["attempts"].append({})
    claude_start.settle_read_guard(record, claude_start.ask_read_guard({}, ["--bare"], record, tmp_path, None, True), "")
    assert record["read_guard"].startswith(first)


def test_a_next_attempt_ccx_never_looked_at_does_not_stay_on(tmp_path, monkeypatch):
    record = {"attempts": []}
    kw = asked(tmp_path, record, monkeypatch)
    kw["read_guard_seen"].write_bytes(b".")
    claude_start.settle_read_guard(record, kw, bash("a"))
    record["attempts"].append({})
    asked(tmp_path, record, monkeypatch)
    assert record["read_guard"].startswith("not confirmed: ccx looks")
    record = {"attempts": []}
    claude_start.ask_read_guard({}, ["--bare"], record, tmp_path, None, False)       # a shell, and no check
    record["attempts"].append({})
    asked(tmp_path, record, monkeypatch)
    assert record["read_guard"].startswith("off: --bare")


def test_an_attempt_without_a_shell_does_not_hide_the_unchecked_one_before(tmp_path, monkeypatch):
    record = {"attempts": []}
    claude_start.settle_read_guard(record, asked(tmp_path, record, monkeypatch), bash("a"))
    record["attempts"].append({})
    claude_start.ask_read_guard({}, ["--bare"], record, tmp_path, None, True)
    assert record["read_guard"].startswith("not confirmed: 1 shell command was asked for")


def test_a_start_without_it_is_left_as_said(tmp_path):
    record = {"attempts": [], "read_guard": "off: why"}
    claude_start.settle_read_guard(record, {}, bash("a"))
    assert record == {"attempts": [], "read_guard": "off: why"}


def test_commands_are_counted_once_and_only_when_asked_for():
    said = json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": 'the "Bash" tool'}]}})
    odd = ['{"tool_use"', '["tool_use"]', '{"message": "tool_use"}', '{"message": {"content": "tool_use"}}',
           '{"message": {"content": ["tool_use"]}}']
    cut = answers("b").replace("ok", "ok\u2028ok")               # a line for some splitters, not for JSON lines
    assert "\u2028" in cut and claude_start.shell_calls(bash("b") + cut) == (1, 1)
    assert claude_start.shell_calls("\n".join([bash("a", "a", "b"), bash("c", name="Read"), answers("b", "c"), said, *odd])) == (2, 1)


@pytest.mark.parametrize("seen", ["mark", "no such folder/mark"])
def test_the_check_judges_the_same_whether_it_can_leave_its_mark_or_not(tmp_path, seen):
    run = lambda cmd, *more: subprocess.run(  # noqa: E731
        [sys.executable, "-I", str(Path(readguard.__file__)), "--seen", str(tmp_path / seen), *more], capture_output=True,
        input=json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}}).encode(), timeout=60).returncode
    assert [run("git status"), run("git push"), run("--seen", "--allow", "--seen"), run("make")] == [0, 2, 0, 2]
    left = tmp_path / seen
    assert (left.read_bytes() if left.exists() else b"") == (b"...." if os.sep not in str(Path(seen)) else b"")
