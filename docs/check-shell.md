# Acceptance command shells

English · [中文](check-shell.zh.md)

On Windows, ordinary `--check` commands keep using `cmd.exe`, including its existing
single-quote and glob compatibility handling. `&&` alone is valid in cmd.exe and does
not change the shell. No command, option, configuration default or exit-code convention changes.

Commands with shell-level `export`, leading `NAME=value`, or `$VAR`, `${VAR}` or
`$(...)` expansion use Bash from PATH, or Git Bash found beside Git. Bash receives
the command without cmd.exe quote/glob rewrites and runs without profile/rc files.
Single-quoted literals and quoted program text containing `export` do not select Bash.
PowerShell `$env:NAME` expressions and dollars embedded in literal paths do not select
Bash. This is syntax detection, not a complete shell parser; write complex scripts in
a file and invoke their interpreter explicitly. WSL launchers under `System32`,
`SysWOW64`, `Sysnative` and `WindowsApps` are not treated as Git Bash. Git discovery
also checks ancestor directories for `mingw64/bin` and standard Scoop layouts.

If Bash is needed but unavailable (including a binary disappearing after discovery),
the existing `check_broken` result includes the reason and the full install/rewrite
remedy. Other OS errors retain their existing behavior. It does not classify the work as
`check_failed` or trigger escalation. A command that starts and exits with a test
failure retains the existing verdict. Linux/macOS keep their existing shell path.
Checks selected for Bash that contain backslash paths add a `shell_warning` field:
use forward slashes or quote Windows paths carefully because Bash interprets escapes.

## A check of several lines

Every line runs, from the top, until one fails; the check then fails with that line's exit code, and the lines after it
do not run. The folder and the variables one line sets hold for the next. A command that goes on over several lines (a
loop, a quotation, a here-document, a line that ends with `\`, in cmd.exe with `^`) stays one command. In a POSIX shell
the check runs with `set -e`, so a line inside a loop or a group that fails ends it too, and so does the `rm x` in `rm
x; pytest`. Empty lines and remarks are passed over. A command that may fail says so itself: `ruff check . || true`;
looking at `$?` in the next line is too late.

Not judged, because the shell itself does not tell:

- in a loop, a group, a function or an `if`, or with `;` and more behind it: what fails left of `&&` or `||`
  (`pytest $t && echo ok`), and a command that begins with `!` (`! grep -q word $f`; with
  `if grep -q word $f; then exit 1; fi` it counts);
- all but the last command that runs in a group, loop or function that has `&&` or `||` behind it (`( ... ) || exit 1`: leave the
  `|| exit 1` out) or is the condition of an `if`, `while` or `until`;
- a program of a pipeline before the last (`pytest | tee log`), and what fails inside `$( ... )` when it is part of a command
  (`echo "$(pytest)"`); `x=$( ... )` by itself counts, in Bash by its last command;
- a program put in the background with `&`; in cmd.exe `a & b` runs both and goes by `b`, and a `for` goes by its last
  round;
- the lines after one that ends the check itself (`exit 0`, `exec ...`).

Where one of these matters, use a script file. A check of one line runs exactly as before, so a loop written on one line
still counts by its last round. A check with nothing but blanks is refused.

What cannot be run that way is refused with the reason before any agent is paid, or reported as `check_broken` where
the check is met later (`ccx q accept --check`). In a POSIX shell that is text the shell cannot read to its end.
cmd.exe can do less, so there it is also: a quotation or a bracket that goes on in the next line (`python -c "..."` of
two lines), a line that ends with `&&`, `|` or a space and `\`, a `rem` behind `&`, and a `%NAME%` that an earlier line
set or changed, such as `%ERRORLEVEL%`: cmd.exe fills those in before the first line runs (programs do see the new
value). Put such steps in a script file and let the check run it. ccx knows only what the lines themselves `set`: a
`%NAME%` that a batch file sets keeps its old value in the lines after it.

## Check program not found

If the first word of `--check` is a bare program name (`node`, `ruff`) that cannot be found, the check never ran, so
its failure says nothing about the work. ccx then reports `check_broken` ("check program not found: node (not on
PATH); fix the check or PATH, not the code") instead of `check_failed`, and does not climb to a stronger rung or
start a review: more spending cannot put a program on PATH. The fix is the check command or the PATH of the shell that
started ccx (`ccx resume <run_id> --check "..."`).

How it is decided: before the run, ccx looks the first word up on the check's PATH (on Windows with cmd.exe also in
the task directory, unless `NoDefaultCurrentDirectoryInExePath` is set, as `[check] no_cwd_exe` does). The check is
marked broken only if it then also failed with a nonzero exit, and cmd.exe's own "not recognized" has exit 1 in the
system's language, so there the unfound word is the evidence. A POSIX shell must also exit 127. Git Bash on Windows
is never judged: it adds its own `usr/bin` (`sh`, `env`, ...) to PATH, which a Windows PATH lookup cannot see.

Deliberately **not** judged (stays `check_failed`; a miss is cheaper than calling a real test failure "broken"):
a program found on PATH whose tests fail (any exit code); a path (`./tool`, `.\tool`, `C:\...`, `dir/tool`); a quoted
first word; a PATH entry that is not absolute (`.`, `node_modules/.bin`, `C:sub`, an empty entry on POSIX),
because the shell resolves it in the task directory and ccx cannot; `NAME=value prog`; shell commands (cmd.exe's internal commands from `cmd /?`, such as `echo`, `dir`,
`cd`, `set`, `if`, `for`, `call`, `type`, `rem`, also written without a space such as `cd..` or `echo.`; the builtins and reserved words of POSIX sh/bash, such as `cd`,
`export`, `exit`, `test`); a command with `|`, `||`, `&`, `;` or a newline after the first word (`a && b` is judged by
`a` only); `python -m missing_module` and a missing script (`ModuleNotFoundError` may be what the sub-agent's change
did); a program that is missing only later in the command.

## Bare program names in the task directory (Windows, off by default)

cmd.exe looks for a bare program name (`git`, `ruff`) in the current directory, which for a check is the task repo or
worktree, before PATH. So a `git.bat` the repo carries runs instead of the real `git`. With `[check] no_cwd_exe = true`
(`ccx config set check.no_cwd_exe true`) ccx starts the check with `NoDefaultCurrentDirectoryInExePath=1` in its
environment (the one handed to cmd.exe; ccx's own is not read for this) and cmd.exe no longer searches the directory.
Turn it on for repos you do not trust. Experimental: engineering checks only, no measured effect.

The variable is inherited by the **whole process tree** under the check, not just the first program: anything the check
runs that starts a program by its bare name (`subprocess.run([...])`, `shell=True`, a batch file) now looks on PATH
only. Measured by the independent review: any value of the variable turns this on, `=0` included, so it cannot be
switched back off further down. Cost, so what breaks when it is on:

- a bare name for a script or program in the repo root: `gradlew build`, `mvnw test`, `make html` (Sphinx's
  `make.bat`), `build.bat`, `test.cmd`; write `.\gradlew build` and so on;
- `cd sub && tool`: the first word is `cd`, so the hint below does not appear;
- test code that starts a program in the repo root by its bare name;
- an npm script that calls a `.cmd` in the package root by its bare name (`node_modules/.bin` is on PATH, so
  programs there are not affected).

When such a check fails and its first word is a file in the directory that is not on PATH, ccx adds a line to the
check's stderr naming the file as it is on disk (`.\MyTool.bat`) and using the PATHEXT of the environment given to the
check. That is the only case it explains: a built-in command as the first word, or a program started further down
the tree, gets no hint. Most checks (`pytest`, `npm test`) run the repo's code anyway, so the switch matters mostly for
`git diff --check`, `ruff check` and similar. Linux, macOS and the Bash path (`export ...` checks, found by absolute
path) are unchanged.

Default off, and why: no README or `docs/` line promised that a check is immune to a same-named program in the repo,
and the cost above is real and not measured (see [DECISIONS](DECISIONS.md)).

**New files are another matter (on by default, [#774](https://github.com/SUPERD6/relayline/issues/774)).** A program
file that came in during the run and is named like a program on PATH is not the one the check finds: that check runs as
with `no_cwd_exe`, and the receipt lists the file (`programs_passed_over`). A check that is meant to run such a new file
(a new `make.bat` where `make` is on PATH) needs `.\make`. Scripts the project already had (`gradlew build`) run as
before. `ccx config set check.skip_new_programs false` goes back to a label only. What is and is not covered:
[threat model](threat-model.md).

Evidence: **engineering check** with isolated tests and fake agent CLIs; real-agent
evaluation: **not run**.

**Windows, Claude write sub-agent (#834).** `--check` is run by cmd.exe, so it spells paths with backslashes, but the
sub-agent's Git Bash can only write slashes, and Claude Code matches a `Bash(<check>)` allow rule against the exact
command text. When every backslash of the check sits in a plain file path (`.venv\Scripts\python.exe`), ccx also allows
the same command spelled with slashes and shows the sub-agent that spelling; any quote, escape, UNC path, glob or
operator leaves the check as written and adds no rule. Not run against a real Claude; rule matching read from the docs
(Claude Code 2.1.316).

**Compound checks and the Claude write sub-agent (#852).** A `--check` with `&&`, `||`, `;` or a pipe is split into
sub-commands, each matched on its own; ccx adds no rule per part, only the one `Bash(<check>)` rule for the whole text
(and, for a Windows check, no slash spelling). A single command with a quoted path is not split, but likewise gets only
that one whole-text rule, with no extra slash-spelling rule. The Claude Code permissions page (Claude Code 2.1.316, read 2026-12-02) says it splits a compound command at
`&&`, `||`, `;`, `|`, `|&`, `&` and newlines, and that every part must be allowed before the command runs without a
prompt. So a write sub-agent may be blocked when it tries to run such a check itself, for any part its own allow list
(`git`, `python`, `pytest`, `npm`, `node` prefixes) does not already cover, such as a full `python.exe` path or `make`.
ccx still runs the check itself afterwards, so the verdict does not depend on this. Not verified against a real Claude:
whether the whole-text rule matches a compound command at all, and how the parts are matched when they contain quotes,
backslashes or redirects. If you want the sub-agent to be able to self-check, put the steps in a script and pass one
command: `--check "python scripts/check.py"`. Tracked in #852; no code change is planned until that matching is checked
with a real Claude.
