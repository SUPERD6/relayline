# Contributing

English · [中文](CONTRIBUTING.zh.md)

Thanks for helping. ccx is small on purpose: Python 3.11+, standard library only, and every claim about an external
CLI checked against that CLI. Please keep it that way.

## Before you start

- Read the [engineering standards](docs/engineering-standards.md) before changing defaults, evaluating, publishing numbers or cleaning files.
- Bugs and ideas: open an issue (templates are provided). Security problems: see [SECURITY.md](SECURITY.md), not a
  public issue.
- Bigger changes: open an issue first, so we agree on the shape before you write it.
- Where things stand and what's next: [docs/STATUS.md](docs/STATUS.md). Design and reasons:
  [docs/DESIGN.md](docs/DESIGN.md), [docs/DECISIONS.md](docs/DECISIONS.md). Known issues, the switches that ship off
  and how to run an evaluation: [docs/maintenance.md](docs/maintenance.md).

## Set up

```bash
git clone https://github.com/SUPERD6/relayline
cd relayline
python -m pip install -e . pytest
python -m pytest -q tests            # must pass before every commit
```

To run it faster, on one worker per core as CI does: `python -m pip install pytest-xdist`, then
`python scripts/test_part.py 1/1 --workers auto -q`. A test must not rely on another file's tests, a fixed port or a shared
folder. Mark one that fails when the machine is busy, because it allows the code only a few seconds of real time, with
`@pytest.mark.serial`: it then runs on its own.

Agents sharing one machine have exceptions (an evaluation running, parallel agents): see [AGENTS](AGENTS.md).

The tests never call a real agent: `tests/fakes/` holds stand-in `codex`, `claude` and `gemini` CLIs that speak the
same event formats. A pull request runs them on Windows 3.11 and Ubuntu 3.13 and checks the wheel on Ubuntu. A push
to main that changes more than docs, and every version tag, runs Linux, Windows and macOS × Python 3.11–3.13 and
checks the wheel on all three (it installs the wheel and runs the installed `ccx`, `tests/smoke_installed.py`).
A branch without a pull request runs nothing; start the full matrix by hand with `gh workflow run tests --ref <branch>`.

The `ui-browser` job runs the headless UI tests on Ubuntu and fails on any skip. To run them locally, set
`CCX_UI_BROWSER` to the Chrome or Chromium executable path and `CCX_TEST_REQUIRE_UI_BROWSER=1`, then run
`python -m pytest -q -rs tests -m CCX_UI_BROWSER`. Mark a new test that needs a browser with `CCX_UI_BROWSER`.

The `rust` job runs on full builds and on PRs touching `rs/`, `tests/test_rust_workspace_1415.py` or
`.github/workflows/test.yml`. It checks formatting, Clippy, tests, the release build and the CLI on Linux, Windows
and macOS with Rust 1.100.1. Linux also runs `cargo deny check`. The Python package needs no Rust toolchain.

## Rules

- **Tests with every change.** A fix comes with a test that fails without it.
- **Tests don't depend on the clock, the date or timing.**
  - New code that reads the time takes a `now` parameter (as `tokenflow.since_of(period, now)` does), and the test
    passes a fixed one. A test that used "now − 60 s" as today failed in the first minute after midnight (#193).
  - Don't hard-code a date that a time window is measured against; compute it from the same now the code uses. A
    test with a written-out 2026-10-24 timestamp failed once it fell out of a 7-day window (#190).
  - Concurrent code: mock the slow call, and fix the order of events in the test, as
    `test_the_race_with_another_process_is_tried_again` in `tests/test_worktree_race.py` does. A sleep may only sit
    inside a mock to widen a race window. Never sleep or raise a timeout to wait for a result or hide a race.
    For a background command, see `test_refused_child_does_not_report_background_success` in
    `tests/test_grants_page_1358.py`. It waits for the child to exit before reading the ledger the child can lock.
  - Assert on what happened, not on how long it took. A test may not assume nothing else runs on the machine,
    and it stops any background process it started before it ends.
- **Compare paths through `workspace.canonical()`** (`gitpaths.canonical()`, the same function, in a module of an earlier layer). In this repo, canonicalize paths before comparing, printing
  or saving them in run records; construct test expectations with it too, not raw `tmp_path` values. macOS has
  `/var` symlinks to `/private/var`; Windows has 8.3 short names and `\\?\` prefixes. CI runs on Linux, Windows
  and macOS, so local spelling alone is not portable.
- **Keep the core.** No command or option goes quietly. One goes in four steps, in this order: (1) a PR makes its help
  (`-h`) and its change note say "not recommended" and what to use instead; it still works as before; (2) a release goes
  out saying so; (3) the maintainer says yes to the list it is on, and it goes into `tests/data/cli_may_go.toml` with the
  date; (4) a PR removes it, and its change note says what to use instead. `tests/test_cli_surface.py` fails when a
  command or option in `tests/data/cli_surface.json` is missing and not in that file; a release adds its new ones to
  `cli_surface.json` by hand. The other steps are for the reviewer to check. A PR that changes a command says in a line what it
  kept and how that was checked. Paths not run for real are called experimental where they are described.
- **Nothing personal in the repo**: no names, local paths, e-mail addresses, machine names or data. Personal things live in the
  user's hub. `tests/test_repo_hygiene.py` checks every tracked file (text, and the strings inside images) on every
  push; look at screenshots yourself too, since a path drawn in the pixels is not caught.
- **Two languages for docs**: `x.md` (English) and `x.zh.md` (Chinese), linking to each other. Record real decisions
  in `changes/<PR>.decision.md`; they are folded into `docs/DECISIONS.md` when releasing (see
  [changes/README.md](changes/README.md)). Direct edits to `docs/DECISIONS.md` are still allowed, but parallel PRs can conflict.
- **One change note per PR**: add `changes/<PR number>.md` with the lines for the CHANGELOG instead of editing
  `CHANGELOG.md` (see [changes/README.md](changes/README.md)); they are folded in when releasing, so parallel PRs
  don't conflict. `docs/STATUS.md` is kept by the maintainers.
- **Releasing**: push the `v<version>` tag first, then publish to PyPI. `ccx setup` pins the relayline plugin to that
  tag; when the tag is missing it falls back to an unpinned install and says so.
- **Check external facts**: a flag, event field or price you rely on must be confirmed with `--help` or official docs;
  note the version you checked (`TESTED_VERSIONS` in `ccx/runners.py`, the "External facts" section of [docs/measured.md](docs/measured.md)).
- **Never touch credentials**, and never edit a tool's config outside ccx's marked blocks.
- Small commits with clear messages; behaviour changes go in the PR's change note.

## Adding an adapter for another agent CLI

A CLI that speaks ACP needs no code: describe it in one file ([docs/agent-modules.md](docs/agent-modules.md)). The steps
below are for a tool that does not, or whose quota or earlier conversations ccx should read.

Copy `ccx/agents/_template.py` (a working skeleton with notes) and `tests/fakes/fake_template.py`; Gemini CLI
(`ccx/agents/gemini.py`) is a real example.

1. `ccx/agents/<agent>.py`: the argv for a headless run (resume and permission flags) and the parser of its output
   (status, JSON result, usage in the four buckets of `usage_dict`, session id, failure kind), in an `ADAPTER` with
   `support="community"` and the version you checked in `tested_version`. Fill in what the core reads instead of
   tool names (#1199; each has a default, and an empty one makes ccx skip that item): `label` (the name people
   read), `login_argv` (the login-status command) and `login_how` (how to log in, for `ccx doctor` and `ccx setup`),
   `login_files` / `login_env` (what shows it is logged in, stat'ed or checked for presence, never read),
   `lead_env` / `session_env` (the variables it sets for the commands it runs, also when it cannot lead). The template says
   what each empty value means. What it can do is said by its capability fields, never by its name in the core:
   `can_work` (takes sub-tasks), `can_lead` (sits in the lead's chair: start hook, memory, `ccx turn --as`),
   `quota_readable` (ccx reads its quota: only then does `--to auto` pick it by itself, unless no such tool is
   installed), `pay_per_token` (billed per token: never picked by itself), `needs_tier_model` (ships no model),
   `live_cost`, `turn_hook`, `second_folder` (may write in one more repository, `ccx run --also`:
   write in `ccx/alongside.py` `let_in` how the tool is let in, too).
   `repo_files` / `repo_files_off`: which files of a repository the tool loads by itself that can start programs. To
   find out, run it through `ccx run --mode read` in a throwaway repository, in a folder it trusts and in one it does
   not, with a command that only writes a marker file in every place it might read; write down what started. A tool that
   can leave them out does so in read runs; for one that cannot, ccx asks a person first (`ccx/repofiles.py`).
   `repo_files_always`: the files can also undo the permissions ccx starts it with; then it asks before a write run too.
   `tests/test_repo_files.py` fails for a tool that says nothing.
   Whether a protection is at work is confirmed by evidence from the run itself, never by the option ccx passed or the
   tool's version: without evidence `run.json` says `not confirmed` and why, not `on`. `settle_read_guard` in
   `ccx/agents/claude_start.py` is an example: the check leaves a mark each time it is called. The older `read_*`
   fields of `run.json` still say only what ccx asked for.
2. `ccx/config.py`: add the agent at the end of `DELEGATE_AGENTS`, the one list of agents (`ccx/agents` `NAMES`
   is that list). At the end, the order ties are broken in and the order leads are recognised in stay as they are.
3. `config/tiers.toml`: a model and effort per tier, and `[permissions.<agent>]` for `read` and `write`.
4. `skills/task-routing/data/priors.toml`: rungs (model, effort, ability) and prices, with the source of the prices.
5. `tests/fakes/fake_<agent>.py`: a stand-in that prints the same events as the real CLI, and tests like
   `TestGemini` in `tests/test_adapters.py`.
6. It is wired in when your tests and these pass with no change to the core:
   `python -m pytest -q tests/test_adapters.py tests/test_vendor_literals.py tests/test_vendor_combos.py tests/test_vendor_install.py tests/test_third_vendor.py tests/test_cli_surface.py`.
   `tests/test_third_vendor.py` shows the whole path on a made-up tool (the template): it takes work and reports
   usage, reviews Codex's work when only the two are installed, is listed by `ccx agents` with what it cannot do,
   and is used when a role names it; copy its cases for your tool. `tests/test_vendor_literals.py` fails when the
   core spells out a tool's name (`agent == "codex"`, `("claude", "codex")`): ask an adapter field instead, or,
   when only that tool behaves so, add the place to `tests/data/vendor_literals_allow.toml` with a reason (the
   failure prints the entry to paste). The two `vendor_*` tests keep what people with Claude Code and Codex see
   exactly as recorded; they compare only the tools in the recording, so a new tool needs nothing recorded again.
   `tests/test_cli_surface.py` lets an option's choices grow by your tool's name (`--to`, `--from`, ...), so
   `tests/data/cli_surface.json` is not edited. Only if you change on purpose what people with both tools see, record
   the baselines again (one command, which writes both files) and say why in the PR:
   `CCX_WRITE_VENDOR_BASELINE=1 python -m pytest -q tests/test_vendor_combos.py::test_both_installed_matches_the_baseline tests/test_vendor_install.py::test_both_installed_matches_the_install_baseline`.
7. Run it once against the real CLI and say so in the PR (version, what you ran, what came back).
8. Optional: `sessions` in the adapter names a `ccx.sessions.Sessions` (`"module:NAME"`; `ccx/agents/sessions_codex.py`
   is an example): how ccx finds and reads the tool's own conversations and their usage. With one, the handoff
   (`ccx handoff --from-transcript`), memory suggestions, the lead's usage and the recent-conversations list read it
   with no change to the core (`tests/test_read_sessions_1199.py` shows a made-up format). Without one ccx says it
   cannot read that tool's sessions yet and counts nothing for it.
9. Optional: `takeover` in the adapter names a reader of its session files, so the next lead (another tool) is told
   when it stopped mid-task (`ccx/takeover.py`; `ccx/agents/takeover_codex.py` is an example). Without one the tool
   is skipped. Its read command (`ccx handoff --from-transcript`) reads the tool once `sessions` (step 8) is filled in, or
   `handoff` alone (an object with `find` / `read`, for a tool whose usage is not read yet; `ccx/agents/agy_transcript.py`).
10. Optional: `context` in the adapter names a `ccx.context_share.Reader`, so the other tools can see what its open
   session is about (`ccx run --context`, `ccx peek`, the per-turn line); `live_tokens` in its `sessions` gives the page
   the tokens of a run still going. Without them `ccx peek` and the page say it is not supported
   (`tests/test_tool_lists_1568.py` shows both on a made-up tool).

## Pull requests

A pull request runs two cells (Windows 3.11, in five parts at once, and Ubuntu 3.13, in two:
`scripts/test_part.py`); the full matrix runs after it lands on main. The
maintainer checks main's run (`gh run list --branch main --workflow tests -L 3`). A red main is fixed, or the pull
request reverted, before anything else is merged. A change to platform-specific code (paths, processes, signals,
worktrees, encodings) runs the full matrix before it is merged: `gh workflow run tests --ref <branch>`.

The parts are dealt by how long each test file took when last measured (`tests/data/file_seconds.json`). A new file
needs no entry. When one part keeps taking much longer than the others, measure again: download the logs of the Windows
jobs of a finished run or two and run `python scripts/test_part.py --learn <logs>`. When every part comes near the
job's 120 minutes, add a part; the limit stays.

Main has one full run at a time. A run that has started is never cancelled; of the merges waiting behind it only the
newest keeps its run, and the others show as `cancelled`. So a red run can come from any merge since the last run that
passed:

1. List them: `git log --oneline <last green commit>..<red commit>`; the last green commit is the one in
   `gh run list --branch main --workflow tests --event push --status success -L 1`. The failed test and the files each
   merge changed usually name the one.
2. If not, run that test file on your machine at each of those commits, or ask for a full run of one commit (below).
3. Fix it, or revert that one commit; the others stay.

A full run of one chosen commit (before a release or an evaluation, or to find a red merge): `--ref` takes only a branch
or a tag, so give the commit a branch for as long as the run takes. Don't re-run an older run of main instead,
cancelled or red: it goes back into main's queue, where it could take the place of the newest merge or lose its own to
the next one. A version tag gets its own full run by itself.

```bash
git push origin <commit>:refs/heads/check-<short commit>
gh workflow run tests --ref check-<short commit>
git push origin --delete check-<short commit>      # after the run has ended
```

The `closing-keywords` check (in the `hygiene` workflow) fails a PR whose body says `Refs #N` while its title or a commit
message would close #N on merge. It also fails a PR that would close an umbrella issue (label `umbrella 总单`), whether
the word is in the title, the body or a commit message: write `Refs #N` and name the line. When it is red, look for a
closing keyword (close, fix, resolve and their forms) first; its log names the place. "cannot check" in the log
usually means GitHub did not answer: run the job again, and if it stays red, read the reason in the log.

If the `website` run on main fails, start a new run (push, or `gh workflow run website`) instead of using Re-run failed
jobs: the same run then holds two `github-pages` artifacts and `deploy-pages` stops with "Multiple artifacts named".

Run `python scripts/fail_first.py [--base origin/main] [--all-cases] [TESTS...]` from the repository root and paste
the first line into the PR. By default it selects only test files with committed additions or changes between the
merge base and `HEAD`. Name uncommitted files explicitly. The script never fetches. It runs the current files in a
temporary detached worktree at the merge base, then in your checkout (`-dirty` marks local changes).

The script excludes cases whose pytest node IDs already existed at the merge base. Use `--all-cases` to check
every case, including edits that keep the same ID. Exit 0 means every counted case failed on the base and passed
here. A file that fails to import on the base counts as a failure for each case and is named on the first line.
A setup error on the base, such as a missing fixture introduced by the PR, is reported as a problem and cannot
prove a test failed. Paste the second line too when it says how many existing cases were not counted. Check the following lines for cases that already passed, failed here or did not run.
This script targets this repository. It replaces `PYTHONPATH` and disables third-party pytest plugin autoload.

Describe what changed and why, how you tested it, and anything you could not test. The template asks for exactly
that. By contributing you agree that your work is released under the [MIT license](LICENSE) and that you follow the
[code of conduct](CODE_OF_CONDUCT.md).
