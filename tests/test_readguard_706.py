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
          "git -C sub diff --output=x", "git --no-pager log --output=x"]
# chained: the git part is reached and refused for --output
CHAINED = ["git status; git diff --output=x", "git status && git log --output=x", "ls || git diff --output=x",
           "git log | git diff --output=x", "(git diff --output=x)", "git status & git diff --output=x",
           "git status\ngit diff --output=x", "cd sub && git diff --output=x", "git diff \\\n --output=x"]
UNPARSED = ['git diff "--output=x', "git diff '--output=x", "git diff \\", "git diff $(echo --output=x)",
            "git diff `echo --output=x`", "git diff $OUT", 'git diff "$OUT"', "git diff $'\\x2d\\x2doutput=x'",
            "git diff ${OUT}", "git diff <(ls)", "cat <<EOF\n--output=x\nEOF", "git diff >", "", "   ",
            'git log --grep="a$"']
# PR #715 review: inputs that got through the first version and made real git write a file (Git Bash 5.3.9, git 2.54)
REVIEW_715 = [
    # 1. nested braces
    'git diff HEAD~1 {-""-output=w.txt,@{0}}', "git log -1 {--output=w.txt,@{0}}", "git diff -{-output=x,{b}}",
    "git log {--output=x,{}}", "git diff {--ext-diff,{}}", "git diff {--output=x,HEAD{}}", "git diff {a..b}",
    # 2. globs that a file named `--output=x` would expand into
    "git log -1 *", "git log -p *", "git diff ?-output=x", "git diff [-]-output=x",
    # 3. control characters
    "git log -1 -\r-output=w.txt", "git diff -\x00-output=x", "git diff --out\rput=x", "git diff -\x1b-output=x",
    "git diff -\x7f-output=x",
    # 6. environment assignments
    "HOME=. git diff", "XDG_CONFIG_HOME=. git diff", "'GIT_DIR=x' git status", "HOME=.; git diff",
    "GIT_PAGER+=cat git log",
    # 7. wrappers, aliases, zsh
    "exec -a git bash -c 'touch pwn'", "nice -n git bash -c 'touch pwn'", "alias q='touch pwn'\nq",
    "git diff *(e:'touch pwn':)", "git diff =(touch pwn)", "git grep -Ocat foo", "git grep --open-files-in-pager=cat x",
]
OTHER_REFUSED = ["git diff > x", "git log >> x", "ls > x", "git diff &> x", "git diff >| x", "git diff >&x",
                 "git diff 2> err", "git diff {--output=x,HEAD}", "{git,diff,--output=x}", "git diff --ou*",
                 "gi? diff", "/usr/bin/git diff", "./cat a", '"C:/Program Files/Git/cmd/git.exe" diff --output=x',
                 "echo --output=x | xargs git diff", "env -S 'git diff --output=x'", "git format-patch -1",
                 "git diff --ext-diff", "git diff --ext", "git log -p --textconv", "git -c diff.external=x diff",
                 "git --config-env=diff.external=E diff", "git -p log", "git --exec-path=/tmp diff",
                 "GIT_EXTERNAL_DIFF=x git diff", "export GIT_EXTERNAL_DIFF=x; git diff", "PAGER=evil git log",
                 "bash script.sh", "bash", 'bash -c "git diff --output=x"', "sh -lc 'git log --output=x'",
                 "eval git diff --output=x", 'sudo -u me bash -c "git diff --output=x"',
                 "f() { git diff --output=x; }; f", "{ git diff --output=x; }", "git commit -m x", "git checkout .",
                 "python -c 1", "rg --pre cat x", "sort -o out a", "touch x"]
# PR #715 second review: real bash / git 2.54 ran a command or wrote a file for each of these on the previous version
REVIEW_715_R2 = [
    # H1: shell builtins evaluate array subscripts
    "printf -v 'a[$(touch PWN)]' x", "test -v 'b[$(touch PWN)]'", "test -n x -a -v 'e[$(touch PWN)]'",
    "[ -v 'c[$(touch PWN)]' ]", "cd 'x[$(touch PWN)]'", "echo hi", "pwd",
    # H2: abbreviations of --open-files-in-pager and friends
    "git grep --op='touch PWN' -e x", "git grep --ope=cat -e x", "git grep -e x", "git log --outp=x",
    "git log --ext", "git diff --textc", "git show --show-sig", "git log --form='%G?'", "git log --format='%G?'",
    "git log --pretty='%GS'",
    # H3: global options that eat the next word
    "git --attr-source log config core.pager pwned", "git --shallow-file log config core.editor x",
    "git --namespace log config x y", "git --super-prefix=x log", "git --list-cmds=main",
    # M1: parse-options takes `--` as the value of -e, then a glob expands into an option
    "git grep -e -- *", "git log -n -- *", "git log -1 -- *", "git diff -- *.py",
    # M2: another repository or config
    "git --git-dir=evil.git --work-tree=. status", "git -C sub status", "git --exec-path=. log",
    "git -c core.pager=x log", "git --config-env=a=b log", "git --work-tree=. status",
    # L2 / L3
    "git help log", "git cat-file --filters HEAD:a", "git cat-file -p HEAD", "git log --show-signature",
    # separate values that look like options
    "git log -n --output=x", "git blame -L --output=x a.py",
]
# PR #761: zsh with EXTENDED_GLOB (a user's ~/.zshrc may set it) expands these into the names of the files in the
# directory, a file named `--output=globhit.txt` among them; each wrote a file on Ubuntu and macOS CI (zsh 5.9) while
# readguard let it through. `ls ^a.txt` stays allowed on purpose: ls has no option that writes (the same reason
# globs after readers were never refused).
ZSH_PATTERNS = ["git log ^a.txt", "git log HEAD ^a.txt", "git diff ^a.txt", "git diff HEAD ^HEAD", "git log ^HEAD",
                "git show ^b.py", "git blame ^dir", "git diff ^--output=x", "git diff ^-c", "git diff ^-", "git diff ^a.txt~b",
                "git diff a#--output=globhit.txt", "git diff HEAD~1 ^--ext-diff", "git diff -- ^dir", "git diff HEAD~1 -- ^a.txt",
                "git log HEAD ^", "git diff ''^a.txt", "git diff a#", "git diff -#-output=x", "git status ^x",
                "git ls-files ^a.txt", "git rev-parse ^HEAD"]
# zsh reads a `(` after a word as a glob group, and the `#` after it as an ordinary character, so "comment" text may be a
# second command (bash: syntax error); the same inputs wrote files / ran `touch` in zsh on CI before #780 was fixed
ZSH_H1 = ["git diff (#|*)", "git status (#|*) ; touch pwn", "git log (#i)* ; touch pwn", "git diff (ls)# --output=x",
          "git diff --no-ext-diff --no-textconv (#|*)", "cat (ls)# ; touch pwn", "ls (#|*)", "head -n 1 (a|b)# ; touch pwn",
          "wc -l (a|b)", "git diff (a|b)", "ls ( a )", "git diff # --output=x", "git status # ; touch pwn",
          "git status #x", "git log -1 # a\ngit status", "ls #x", "cat a#b", "ls a#", "git diff a#--output=x"]
# a `^` or `~` inside a word that starts with `-` lets zsh (extendedglob) turn a --format / --pretty value into a file name
# such as `--format=%G?`, which makes git run gpg; the other characters have no business unquoted in a git word
ZSH_M1 = ["git log --format=%^y -1", "git log --pretty=format:^y -1", "git show --format=^x", "git log --format=%^G -1",
          "git log -1 --format=^%G?", "git log --pretty=^x -1", "git log -^1", "git log --max-count=~1",
          "git log ~-", "git log ~+", "git log ~root", "git log =ls", "git diff HEAD =(ls)", "git log !HEAD",
          "git diff {-a}-output=globhit.txt", "git diff {-}-output=x", "git diff {-,}-output=x", "git diff -{-}output=x",
          "git diff {a-c}-output=x", "git diff {--}output=x", "git log HEAD^{a,b}", "git log HEAD^{1..2}", "git log x{y}",
          "git diff -<1-9>/dev/null", "git diff <-> /dev/null"]
# PR #761 review: a command left running in the background is one the guard did not see to the end
BACKGROUND = ["git status &", "git log -1 & git status", "git diff &", "ls & ls", "git status\ngit diff &",
              "(git status) &", "git status && git log &", "git diff 2>&1 &"]
# a `(` after a redirection is as much in argument position as one after a word
REDIRECT_THEN_PAREN = [">/dev/null (ls)#", "2>/dev/null (cat)", "git diff >/dev/null (a|b)", "> /dev/null (ls)", "2>&1 (ls)",
                       "git status 2>&1 (ls)#"]
ALLOWED = ["git status", "git status --short", "git status --porcelain", "git diff --no-ext-diff --no-textconv", "git diff --no-ext-diff --no-textconv HEAD~1",
           "git diff --no-ext-diff --no-textconv --stat", "git diff --no-ext-diff --no-textconv --cached", "git log -p --no-textconv", "git log -p --no-textconv -3", "git log --oneline -5",
           "git log --format='%H %s'", "git log --format='%H'", "git log --format='%H' | head",
           "git show --no-textconv HEAD", "git show --no-textconv HEAD:README.md", "git diff --no-ext-diff --no-textconv HEAD~1 -- '*.py'", "git diff --no-ext-diff --no-textconv HEAD~1 -- path", "git log -p --no-textconv --stat -n 5", "git diff --no-ext-diff --no-textconv HEAD~1 -- 'a b/中文.py'",
           "git diff --no-ext-diff --no-textconv -- 'dir with space/文件.txt'", "git log @{u}..HEAD", "git log HEAD@{1}",
           "git diff --no-ext-diff --no-textconv 2>&1 | head -50", "git log --oneline 2>/dev/null", "git diff --no-ext-diff --no-textconv >/dev/null", "git diff --no-ext-diff --no-textconv 1>&2", "ls",
           "ls -la src", "ls sh", "git diff --no-ext-diff --no-textconv #", "GIT_PAGER=cat git log", "PAGER=cat git log",
           "git --no-pager diff --no-ext-diff --no-textconv", "git diff --no-ext-diff --no-textconv", "git diff --no-ext-diff --no-textconv -- 'a#b'", "git log '^HEAD'", "git log HEAD^ HEAD^^",
           "git diff --no-ext-diff --no-textconv HEAD~2 HEAD^{commit}", "ls ^a.txt", "git diff --no-ext-diff --no-textconv --word-diff",
           "git log --grep='a$b'", "git blame --no-textconv a.py", "git diff --no-ext-diff --no-textconv ~/x", "wc -l a.py && head -20 a.py", "git log --oneline -n 3", "git diff --no-ext-diff --no-textconv --name-only", "ls -la",
           "git diff --no-ext-diff --no-textconv -- --output=x", "git log -n 5 --stat", "git log -5", "git log -n5", "git diff --no-ext-diff --no-textconv -U3",
           "git blame --no-textconv -L 10,20 a.py", "git blame --no-textconv -L10,20 a.py", "git ls-files", "git ls-files -o --exclude-standard",
           "git rev-parse --show-toplevel", "git rev-parse --abbrev-ref HEAD", "git status --porcelain=v2",
           "git log --since='2 weeks ago' --author='A B'", "git --no-pager log -1", "git -P diff --no-ext-diff --no-textconv",
           "git log --date=iso --format='%h %ad %s'", "git diff --no-ext-diff --no-textconv --color=never", "git diff --no-ext-diff --no-textconv --stat=200",
           "cat README.md | head -5", "tail -n 20 a.log"]


@pytest.mark.parametrize("cmd", BYPASSES + COMMON + CHAINED)
def test_git_output_is_refused_in_every_spelling(cmd):
    assert check(cmd), cmd


@pytest.mark.parametrize("cmd", UNPARSED)
def test_what_cannot_be_split_statically_is_refused(cmd):
    assert check(cmd), cmd


@pytest.mark.parametrize("cmd", REVIEW_715)
def test_review_715_inputs_are_refused(cmd):
    assert check(cmd), repr(cmd)


@pytest.mark.parametrize("cmd", REVIEW_715_R2)
def test_review_715_second_round_inputs_are_refused(cmd):
    assert check(cmd), repr(cmd)


@pytest.mark.parametrize("cmd", ZSH_PATTERNS)
def test_zsh_pattern_characters_in_a_git_word_are_refused(cmd):
    reason = check(cmd)
    assert reason and "unquoted" in reason, (cmd, reason)


@pytest.mark.parametrize("cmd", BACKGROUND)
def test_background_runs_are_refused(cmd):
    reason = check(cmd)
    assert reason and "background" in reason, (cmd, reason)


def test_and_and_redirections_with_ampersands_still_pass():
    for ok in ("git status && git log", "git diff --no-ext-diff --no-textconv &> /dev/null", "git diff --no-ext-diff --no-textconv 2>&1 | head -3", "git status |& head -2",
               "git diff --no-ext-diff --no-textconv 1>&2", "wc -l a.py && head -20 a.py"):
        assert check(ok) is None, ok


@pytest.mark.parametrize("cmd", REDIRECT_THEN_PAREN)
def test_a_paren_after_a_redirection_is_refused(cmd):
    assert check(cmd), cmd


@pytest.mark.parametrize("cmd", ZSH_H1)
def test_zsh_group_and_hash_differences_are_refused(cmd):
    assert check(cmd), cmd


@pytest.mark.parametrize("cmd", ZSH_M1)
def test_characters_zsh_reads_as_patterns_are_refused_in_a_git_word(cmd):
    assert check(cmd), cmd


def test_the_refusal_of_a_leading_caret_says_what_to_write():
    reason = check("git log ^main feature")
    assert "'^main'" in reason and "main..feature" in reason
    assert check("git log '^main' feature") is None and check("git log main..feature") is None


@pytest.mark.parametrize("cmd", OTHER_REFUSED)
def test_redirection_wrappers_and_program_running_options_are_refused(cmd):
    assert check(cmd), cmd


@pytest.mark.parametrize("cmd", ALLOWED)
def test_ordinary_read_commands_pass(cmd):
    assert check(cmd) is None, (cmd, check(cmd))


def test_the_acceptance_check_is_allowed_exactly():
    assert check("python -m pytest -q", allow=("python -m pytest -q",)) is None
    assert check("python -m pytest -q; touch x", allow=("python -m pytest -q",))
    assert check("python -m pytest -q")


def test_a_bug_in_the_checker_refuses(monkeypatch):
    def boom(_cmd):
        raise RuntimeError("bug")
    monkeypatch.setattr(readguard, "_lex", boom)
    assert check("git status") == f"cannot parse: RuntimeError. {readguard.HINT}"


@pytest.mark.parametrize("cmd", ["git diff --output=x", "cd sub && git status", "grep -rn x .", "git diff > x", ""])
def test_every_refusal_ends_with_the_way_out(cmd):
    reason = check(cmd)
    assert reason.endswith(readguard.HINT) and "Grep, Glob and Read" in reason and "without cd" in reason


def _hook(payload: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-I", str(GUARD)], input=payload.encode("utf-8"), capture_output=True,
                          timeout=60)


def test_hook_entry_exit_codes():
    deny = _hook(json.dumps({"tool_name": "Bash", "tool_input": {"command": BYPASSES[0]}}))
    assert deny.returncode == 2 and b"--output" in deny.stderr and not deny.stdout
    assert readguard.HINT.encode("utf-8") in deny.stderr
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
    seen = readguard.hook_settings(("git status",), Path("x.seen"))["PreToolUse"][0]["hooks"][0]["args"]
    assert seen == ["-I", str(GUARD), "--seen", "x.seen", "--allow", "git status"]


def _capture_settings(mode: str, **kw) -> tuple[dict, dict]:
    got = B.capture("claude", mode, False, **kw)
    return got, json.loads(got["argv"][got["argv"].index("--settings") + 1])


def test_read_run_gets_the_hook_and_keeps_the_deny():
    got, s = _capture_settings("read")
    hook = s["hooks"]["PreToolUse"][0]
    assert hook["matcher"] == "Bash" and hook["hooks"][0]["onFailure"] == "block"
    assert hook["hooks"][0]["args"][1].endswith("ccx/readguard.py")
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
    from ccx.agents import claude_start
    from ccx.agents.claude_start import read_guard_state
    for var in [k for k in os.environ if k.startswith("CCX_")]:
        monkeypatch.delenv(var)
    monkeypatch.setattr(claude_start, "_claude_version", lambda: "2.1.316 (Claude Code)")
    assert read_guard_state({}, []) == "on"
    assert read_guard_state({"claude_subagent": {"read_guard": False}}, []).startswith("off")
    assert "--bare" in read_guard_state({}, ["--bare"])
    assert "--settings" in read_guard_state({}, ["--settings", "{}"])
    monkeypatch.setattr(claude_start, "_claude_version", lambda: "2.1.294 (Claude Code)")
    assert read_guard_state({}, []) == "off: Claude Code 2.1.294 is older than 2.1.295"
    monkeypatch.setattr(claude_start, "_claude_version", lambda: "")
    assert read_guard_state({}, []).startswith("off: Claude Code version unknown")
    monkeypatch.setattr(claude_start, "_claude_version", lambda: "2.1.295 (Claude Code)")
    f = tmp_path / "s706.json"
    f.write_text(json.dumps({"disableAllHooks": True}), encoding="utf-8")
    monkeypatch.setenv("CCX_CLAUDE_SETTINGS", str(f))
    assert "disableAllHooks" in read_guard_state({}, [])


def test_hook_entry_refuses_missing_input():
    assert _hook("").returncode == 2
    assert _hook(json.dumps({"tool_input": {"command": "git status"}})).returncode == 2
    assert _hook(json.dumps({"tool_name": "Bash"})).returncode == 2
    assert _hook(json.dumps({"tool_name": "Bash", "tool_input": {"command": ""}})).returncode == 2


def test_hook_entry_takes_the_allowed_check():
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "python -m pytest -q"}}).encode("utf-8")
    base = [sys.executable, "-I", str(GUARD)]
    run = lambda extra: subprocess.run(base + extra, input=payload, capture_output=True, timeout=60)  # noqa: E731
    assert run([]).returncode == 2
    assert run(["--allow", "python -m pytest -q"]).returncode == 0
    assert readguard.hook_settings(("python -m pytest -q",))["PreToolUse"][0]["hooks"][0]["args"][-2:] == \
        ["--allow", "python -m pytest -q"]


def test_read_settings_turn_hooks_back_on():
    # --settings sits above project/local settings: a repo's `disableAllHooks: true` cannot switch the guard off
    _, s = _capture_settings("read")
    assert s["disableAllHooks"] is False


def test_read_run_with_a_check_allows_exactly_that_command():
    _, s = _capture_settings("read", req_kw={"check": "python -m pytest -q"})
    assert s["hooks"]["PreToolUse"][0]["hooks"][0]["args"][-2:] == ["--allow", "python -m pytest -q"]


def test_guard_off_warns_on_stderr(capsys):
    B.capture("claude", "read", False, tiers_extra="[claude_subagent]\nread_guard = false\n")
    err = capsys.readouterr().err
    assert "read-mode guard is off: [claude_subagent] read_guard = false" in err


def test_old_claude_turns_the_guard_off_and_warns(monkeypatch, capsys):
    from ccx.agents import claude_start
    monkeypatch.setattr(claude_start, "_claude_version", lambda: "2.1.200 (Claude Code)")
    got, s = _capture_settings("read")
    assert "hooks" not in s and "older than 2.1.295" in capsys.readouterr().err
