# relayline (formerly claude-codex-bridge) — instructions for coding agents (Claude Code, Codex, DeepSeek, Gemini CLI)

`ccx` lets Claude Code, Codex and DeepSeek be each other's lead / sub-agent (Gemini CLI: sub-agent adapter,
not run for real), with shared skills, MCP, incremental memory, resumable runs and token accounting. Python 3.11+, standard library only.

**When you need to know where things stand** (picking the next item, not for a small fix): `docs/STATUS.md` is one
page (now, next three, how sure we are); history is in `docs/STATUS-archive.md`, changes in CHANGELOG.md (plus `changes/*.md` not yet folded in).
`.ccx/handoff.md`, if it exists, is the previous session's local notes. Don't read these up front for an unrelated
task: whatever you read is re-read on every later turn. Keep STATUS one page (EN + ZH) when you finish an item.

## Layout
- `rs/` — standalone Rust helper (run `cargo build --locked` and `cargo test --locked` there). The ccx CLI stays standard-library Python.
- `ccx/` — the CLI (`python ccx.py -h`): `cli.py` (parser + `main`), `commands/` (one module per command group,
  each with `register(sub)`: `delegation`, `memory`, `install`, `records`, `relay`, `board`, `discuss`, `intake`,
  `projects`, `ui`, `ways`, `workqueue`, `ability`, `autonomy`,
  `models`; shared helpers in `common`; see `ls ccx/commands`),
  `setup.py` (the `ccx setup` wizard), `delegate.py` (run loop for one `request.py`) with `prompts.py` (what a sub-agent is told),
  `receipt.py` (what a run says when it is over), `envfail.py` (a broken machine or a failed task),
  `plan.py` (which rungs, fallback), `workspace.py` (worktree, check, undo), `verdicts.py` (verify, probable
  verdicts), `review.py` (independent review, with `writers.py`: who wrote the change), `agents/<name>.py` (one adapter per CLI: argv,
  parser, files, vendor, capabilities), `runners.py` (running a CLI), `cliparts.py` (what an
  adapter builds and hands back: command, outcome, refusal words),
  `learn.py` (bridge to the skills), `memory.py` / `project.py` (shared + project memory, handoff),
  `sync.py` (wiring into both tools), `ledger.py` / `usage.py` / `report.py` (accounting, dashboard),
  `console/` (read-only panels of `ccx ui`, docs/panels.md),
  `board.py` (open sessions writing to each other, docs/board.md), `archive.py` (session archiving), `stop.py` (`ccx stop`), `doctor.py`.
- `skills/` — standalone skills: `agent-delegate`, `task-routing`, `task-split`, `task-checkpoint`, `project-manager`.
- `config/tiers.toml` — defaults (tiers, permissions, slim start-up, sessions, providers).
- `tests/` — fake CLIs in `tests/fakes/`; never call real CLIs in tests.
- `docs/` — DESIGN, DECISIONS (bilingual table), STATUS (one page) + STATUS-archive, research.

## Rules
- Before changing defaults, running evaluations, publishing numbers or cleaning files, read [docs/engineering-standards.md](docs/engineering-standards.md).
- Run `python -m pytest -q tests` before every commit; all must pass (CI: a PR runs Windows 3.11 + Ubuntu 3.13, a push to
  main runs Linux/Windows/macOS × 3.11–3.13, one run at a time, only the newest merge waits; check main's run after a
  merge, see CONTRIBUTING). Exceptions on a
  shared machine: when the maintainer or the lead session has announced that a real evaluation is running on this
  machine, no other session runs any pytest until it ends; with several agents working in parallel on it, run only the
  related test files locally and take the full result from CI.
- End only processes you started and whose PID you recorded; never kill by name or keyword.
- Generic only: no personal paths, names or data in the repo. Personal things live in the user's hub.
- Links and images in README.md must be absolute URLs: it is also the PyPI page, which resolves no relative link
  (`tests/test_packaging.py` checks it; README.zh.md is not on PyPI and may keep relative links).
- Keep the core: a command or option goes only after its help said "not recommended" for a release and the maintainer
  said yes to the list it is on (`tests/data/cli_may_go.toml`; the four steps: CONTRIBUTING, "Keep the core"). Until
  then it works as before. A PR that changes a command says in a line what it kept and how that was checked. Paths not
  run for real are called experimental where they are described.
- Problems go to GitHub issues first; search before opening one. An important problem gets its own issue, a small one
  is added as a line to its area's umbrella issue. Small fixes of the same kind may share one PR, with one `Fixes #N`
  line per issue in its body (`Refs #N` for an issue it does not fully fix, and for a line of an umbrella issue, naming
  the line). A change of the heavy tier below, or a large one, gets a PR of its own. A new problem found while
  fixing, reviewing, in CI or in an evaluation goes to an issue the same way instead of growing the current PR (unless
  the current change caused it). Cutting something back means a switch, a default-off option or a "not recommended"
  note in the docs; deleting the feature takes the four steps of "Keep the core" above; a default changes only
  after a measured result clears its bar
  (the one exception: security fixes, [docs/engineering-standards.md](docs/engineering-standards.md) section 4).
- A newly found security problem that someone else could exploit goes to the lead session first, which asks the
  maintainer before any public issue is opened; ones already public are fixed as usual (maintainer, 2026-12-05).
  For such a finding this comes before "issues first" above.
- The plan lives in [docs/ROADMAP.md](docs/ROADMAP.md) (tracker issue #528). Every task and phase hand-off goes through an issue or
  PR; when a result changes the plan, a PR updates `docs/ROADMAP*.md` and adds the reason to its adjustment log; the lead
  checks the roadmap once at the end of each phase.
- Every PR made by an agent gets an independent read-only review by a fresh agent that did not write the change;
  the author answers each finding before merging. How deep it goes depends on the change (maintainer, 2026-12-30):
  - Light: only docs, comments or tests. Several PRs may share one quick review. Rules that agents read, CI
    configuration and dependency versions are never light.
  - Medium: an ordinary small fix. One review per PR, also when it holds several fixes of the same kind.
  - Heavy: spending, permissions, security, credentials or sign-in, deleting data, data formats, releases, shared
    rules, a changed default, or one change across three or more source files (in a combined PR, count each change by
    itself). A careful review of its own, by another vendor's agent when one is available.
  - One heavy change makes the whole PR heavy. When unsure, take the heavier tier. A kind of change that has caused
    trouble goes one tier up from then on.
- The maintainer decided on 2026-12-05: agents may push feature branches, open PRs and post plans and replies on
  issues/PRs without asking each time. Merging
  keeps the existing rules (independent review and the required checks pass). Pushing to main, pushing tags, releasing
  and force-pushing are still asked for every time.
- Run evaluations after the features have settled, all in one go. Before starting one, say what it is expected to
  cost; above the spend lines in [docs/STATUS.md](docs/STATUS.md), ask the maintainer first.
- The lead session keeps a daily digest of the day's changes in `.ccx/reports/daily-digest/<date>.md` (local, not committed).
- Docs are bilingual: `x.md` (English) + `x.zh.md` (Chinese), linking to each other. For real decisions, update
  `changes/<PR>.decision.md`; it is folded into `docs/DECISIONS.md` when releasing (see `changes/README.md`).
  Direct edits to `docs/DECISIONS.md` are still allowed, but parallel PRs can conflict.
- A PR adds one `changes/<PR>.md` with its CHANGELOG lines and does not edit CHANGELOG.md or docs/STATUS.md:
  the lead session updates STATUS and folds the notes in when releasing (`scripts/collect_changes.py`,
  see `changes/README.md`). This keeps parallel PRs from conflicting.
- Verify external CLI facts against `--help` / official docs before relying on them; note the version checked.
- Never touch credentials; never hand-edit the tools' config files outside ccx's marked blocks.
- Small commits with clear messages; bump `ccx/__init__.py`, `pyproject.toml` and both `plugin.json`
  (`.claude-plugin/`, `.codex-plugin/`) for releases. Push the `v<version>` tag before publishing to PyPI: `ccx setup`
  pins the plugin to that tag and falls back to unpinned (with a note) when it is missing.
