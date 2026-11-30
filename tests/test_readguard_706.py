"""#706: Claude read mode checks each Bash command on its shell-split arguments (ccx/readguard.py), so spellings that
split the leading `--` with quotes or a backslash (they got past the text-matching deny of #672) are refused too.
Only ccx's read-mode Claude runs get the hook; write mode is unchanged and the deny list stays."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import b3_capture as B  # noqa: E402

import ccx.runners  # noqa: E402,F401  (ccx.agents.claude and ccx.runners import each other: enter as the product does)
from ccx import readguard  # noqa: E402
from ccx.readguard import check  # noqa: E402

GUARD = Path(readguard.__file__).resolve()

# the four spellings measured to get past the #672 deny on Claude Code 2.1.316 (Windows, 2026-11-30)
BYPASSES = ['git diff HEAD~1 -""-output=x', r"git diff HEAD~1 -\-output=x", "git log -1 -''-output=x",
            'git diff HEAD~1 -"-"output=x']
# the common spellings #650 / #672 measured
COMMON = ["git diff HEAD~1 --output=x", "git diff HEAD~1 --output x", "git diff --out=x", "git log --outpu=x",
          'git diff "--output=x"', "git log '--output=x'", 'git diff --"output"=x', 'git diff --o"utput"=x',
          r"git diff --\output=x", "git show HEAD --output=x", "git diff\t--output=x", "git diff  --output=r  HEAD~1",
          'git diff HEAD~1 "--output" "r 7.txt"', "git diff --o=x", "git.exe diff --outp=x",
          '"C:/Program Files/Git/cmd/git.exe" diff --output=x', "git -C sub diff --output=x",
          "git --no-pager log --output=x", "git diff -- --output=x"]
CHAINED = ["git status; git diff --output=x", "git status && git log --output=x", "ls || git diff --output=x",
           "git log | git diff --output=x", "(git diff --output=x)", "{ git diff --output=x; }",
           "git status & git diff --output=x", "git status\ngit diff --output=x", "cd sub && git diff --output=x",
           'bash -c "git diff --output=x"', "sh -lc 'git log --output=x'", "eval git diff --output=x",
           'sudo -u me bash -c "git diff --output=x"', "f() { git diff --output=x; }; f",
           "git diff \\\n --output=x"]
UNPARSED = ['git diff "--output=x', "git diff '--output=x", "git diff \\", "git diff $(echo --output=x)",
            "git diff `echo --output=x`", "git diff $OUT", 'git diff "$OUT"', "git diff $'\\x2d\\x2doutput=x'",
            "git diff ${OUT}", "git diff <(ls)", "cat <<EOF\n--output=x\nEOF", "git diff >"]
OTHER_REFUSED = ["git diff > x", "git log >> x", "ls > x", "git diff &> x", "git diff >| x", "git diff >&x",
                 "git diff 2> err", "git diff {--output=x,HEAD}", "{git,diff,--output=x}", "git diff --ou*",
                 "/usr/bin/gi? diff", "echo --output=x | xargs git diff", "env -S 'git diff --output=x'",
                 "git format-patch -1", "git diff --ext-diff", "git diff --ext", "git log -p --textconv",
                 "git -c diff.external=x diff", "git --config-env=diff.external=E diff", "git -p log",
                 "git --exec-path=/tmp diff", "GIT_EXTERNAL_DIFF=x git diff", "export GIT_EXTERNAL_DIFF=x; git diff",
                 "PAGER=evil git log", "bash script.sh", "bash"]
ALLOWED = ["git status", "git status --short", "git diff", "git diff HEAD~1", "git diff --stat", "git diff --cached",
           "git log -p", "git log -p -3", "git log --oneline -5", "git log --format='%H %s'",
           'git log --format="%h %an"', "git show HEAD", "git diff HEAD~1 -- '*.py'", "git diff -- *.py",
           "git log @{u}..HEAD", "git log HEAD@{1}", "git diff 2>&1 | head -50", "git log --oneline 2>/dev/null",
           "git diff >/dev/null", "git diff 1>&2", "ls", "ls -la src", "ls sh", "git diff # --output=x",
           "GIT_PAGER=cat git log", "git diff --output-indicator-new=+", "git -C sub status",
           "git --no-pager diff", "git log -c", "git diff --no-ext-diff --no-textconv", "git diff -- a#b",
           "cd sub && git status", "git diff --word-diff", "git log --grep='a$b'"]


@pytest.mark.parametrize("cmd", BYPASSES + COMMON + CHAINED)
def test_git_output_is_refused_in_every_spelling(cmd):
    reason = check(cmd)
    assert reason and "--output" in reason, (cmd, reason)


@pytest.mark.parametrize("cmd", UNPARSED)
def test_what_cannot_be_split_statically_is_refused(cmd):
    assert check(cmd), cmd


@pytest.mark.parametrize("cmd", OTHER_REFUSED)
def test_redirection_and_program_running_options_are_refused(cmd):
    assert check(cmd), cmd


@pytest.mark.parametrize("cmd", ALLOWED)
def test_ordinary_read_commands_pass(cmd):
    assert check(cmd) is None, (cmd, check(cmd))


def test_a_bug_in_the_checker_refuses(monkeypatch):
    def boom(_cmd):
        raise RuntimeError("bug")
    monkeypatch.setattr(readguard, "_lex", boom)
    assert check("git status") == "cannot parse: RuntimeError"


def _hook(payload: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-I", str(GUARD)], input=payload.encode("utf-8"), capture_output=True,
                          timeout=60)


def test_hook_entry_exit_codes():
    deny = _hook(json.dumps({"tool_name": "Bash", "tool_input": {"command": BYPASSES[0]}}))
    assert deny.returncode == 2 and b"--output" in deny.stderr and not deny.stdout
    ok = _hook(json.dumps({"tool_name": "Bash", "tool_input": {"command": "git status"}}))
    assert ok.returncode == 0 and not ok.stdout and not ok.stderr
    assert _hook(json.dumps({"tool_name": "Read", "tool_input": {"file_path": "x"}})).returncode == 0
    assert _hook("not json").returncode == 2
    assert _hook(json.dumps({"tool_name": "Bash", "tool_input": {}})).returncode == 2


def test_hook_settings_shape():
    entry = readguard.hook_settings()["PreToolUse"][0]
    assert entry["matcher"] == "Bash"
    h = entry["hooks"][0]
    # exec form (no shell between Claude Code and the guard) and a failing guard blocks the call
    assert h["type"] == "command" and h["command"] == sys.executable and h["onFailure"] == "block"
    assert h["args"] == ["-I", str(GUARD)] and h["timeout"] > 0


def _capture_settings(mode: str, **kw) -> tuple[dict, dict]:
    got = B.capture("claude", mode, False, **kw)
    return got, json.loads(got["argv"][got["argv"].index("--settings") + 1])


def test_read_run_gets_the_hook_and_keeps_the_deny():
    got, s = _capture_settings("read")
    hook = s["hooks"]["PreToolUse"][0]
    assert hook["matcher"] == "Bash" and hook["hooks"][0]["onFailure"] == "block"
    assert hook["hooks"][0]["args"][-1].endswith("ccx/readguard.py")
    deny = got["argv"][got["argv"].index("--disallowed-tools") + 1]
    assert "Bash(git *--out*)" in deny                                   # the #672 deny stays as a second line


def test_write_run_has_no_hook():
    _, s = _capture_settings("write")
    assert "hooks" not in s


def test_read_fork_gets_the_hook_too():
    got, s = _capture_settings("read", req_kw={"fork_lead": "lead-1", "allow_subagents": False})
    assert "--fork-session" in got["argv"] and s["hooks"]["PreToolUse"][0]["matcher"] == "Bash"


def test_switch_off_drops_the_hook_only():
    got, s = _capture_settings("read", tiers_extra="[claude_subagent]\nread_guard = false\n")
    assert "hooks" not in s and "Bash(git *--out*)" in got["argv"][got["argv"].index("--disallowed-tools") + 1]


def test_hook_merges_with_extra_settings_hooks(tmp_path):
    extra = tmp_path / "s706.json"
    other = {"matcher": "Read", "hooks": [{"type": "command", "command": "x"}]}
    extra.write_text(json.dumps({"hooks": {"PreToolUse": [other]}}), encoding="utf-8")
    _, s = _capture_settings("read", env_extra={"CCX_CLAUDE_SETTINGS": str(extra)})
    pre = s["hooks"]["PreToolUse"]
    assert pre[0] == other and pre[1]["matcher"] == "Bash"


def test_state_says_when_the_guard_cannot_run(tmp_path, monkeypatch):
    from ccx.delegate import read_guard_state
    for var in [k for k in os.environ if k.startswith("CCX_")]:
        monkeypatch.delenv(var)
    assert read_guard_state({}, []) == "on"
    assert read_guard_state({"claude_subagent": {"read_guard": False}}, []).startswith("off")
    assert "--bare" in read_guard_state({}, ["--bare"])
    assert "--settings" in read_guard_state({}, ["--settings", "{}"])
    f = tmp_path / "s706.json"
    f.write_text(json.dumps({"disableAllHooks": True}), encoding="utf-8")
    monkeypatch.setenv("CCX_CLAUDE_SETTINGS", str(f))
    assert "disableAllHooks" in read_guard_state({}, [])
