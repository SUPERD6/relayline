# Changelog

## Unreleased

## 0.8.2 — 2026-11-30 (release-readiness audit security and docs fixes, partial read-mode protection, floor-comparison evaluation tooling, Linux/macOS install walkthrough, relay fixes)
- 0.8.1 was tagged (`v0.8.1`) but never published to PyPI; its notes below ship together with 0.8.2, the first PyPI version after 0.6.0.
- ci: `walkthrough` workflow and `scripts/ci/walkthrough.py` (#621): on ubuntu and macOS, Python 3.11 and 3.13, a newcomer's
  path with fake CLIs only (wheel build, non-editable install, `ccx setup`, `ccx doctor`, the README's first
  `ccx run --check` in a git repo, receipt and ledger row), with per-step minutes in the job summary. Runs by hand, on
  main, and on PRs that touch setup, sync, doctor, pyproject, README or the walkthrough. No command or option changed.
- docs(relay): `docs/relay-demo.md` / `.zh.md` — a manual-trigger relay walkthrough with real Claude Code 2.1.316 and
  codex-cli 0.172.0 output in both directions, clearly marked as not a natural quota event (#622).
- feat(demo): `scripts/demo/relay_manual_demo.py` builds the demo repo with its own hub/config and prints the commands;
  `tests/test_relay_demo.py` keeps it working with fake CLIs. No command or option changed.
- eval(p4): the fat arms' default filler ratio `--fill-chars-per-token` is 3.12 instead of 4.0. Measured once on
  2026-11-29 (Claude Code 2.1.316, claude-sonnet-5-5, main tier 225k, n=1): the filler is about 3.19 chars/token, so 4.0
  filled 287,027 tokens (+27.6%, outside the 15% tolerance) and stopped the first unit; 3.12 filled 225,547 (+0.2%).
  The heavy tier (360k) uses the same ratio by extrapolation, not measured. An explicit `--fill-chars-per-token` is used
  as given; no option was removed. This is an evaluation-script default, not a product default (Fixes #617).
- Engineering standards (EN + 中文): under `--interference-policy record` the primary analysis now uses rows/pairs
  with no outside-work mark (`outside_free`) instead of `env_clean` rows; `env_clean` becomes a secondary metric. Applies
  to preregistrations frozen after this change; earlier reports are not redone. Docs only; the script label in
  `interference_block` is changed separately.
- eval: new `scripts/eval/baseline_power.py` (standard library only), the formal power simulation of the baseline
  comparison pre-registration (sections 3.1, 3.2, 4; #634). Layered, repository-clustered, log-normal-cost data;
  the three analyses and both gates come from `baseline_stats.py` (#632), not a copy. Prints per-n cost-only and
  overall power (lower of the sigma values), the first n with power >= 0.80 (`> 240` if none) and the n the budget
  buys with its power; JSON with `--json`. `--sims`, `--resamples`, `--workers`: results are the same for any
  worker count. Nothing existing changed.
- eval: the baseline comparison's two arms, opt-in (`p4_long_session.py --arms self,ccxroute --claude-isolation ccx-home
  --neutral-prompt`, new `scripts/eval/baseline_arms.py`). `self` runs in a fresh, empty `CLAUDE_CONFIG_DIR`;
  `ccxroute` in a fresh home holding only ccx's install (R7 `install_ccx_home`) with `lead.route_map = true` in its hub.
  Both get the same neutral prompt (common text plus brief) and the same lead command line (skills allowed, `Skill`
  tool, session file kept, `--strict-mcp-config` kept, no `Agent`), lead cap $1.5 each, `ccxroute` sub-agents another
  $1.0, one lead session per task. The dry run prints each home's file list with SHA-256, the routing rule text,
  `PROVEN_CELLS`, the complete argv, prompt SHA-256 and caps; result rows add a `baseline` block (tokens per request
  split into new input / cache read / cache write, `ccx` calls by sub-command, dispatches, the home as the lead found it,
  the skills the init event listed) and mark a row invalid when `self` has any ccx or `ccxroute` lacks ccx's skills.
  Nothing changes for the existing arms, defaults or output; `ccx/` is untouched (Fixes #629).
- eval: `p4_long_session.py --split baseline --tasks-file F --tasks-sha256 H`, opt-in (new `scripts/eval/baseline_tasks.py`):
  reads the baseline comparison's frozen mixed task file (`{"schema": "relayline-baseline-tasks/1", "accepted": [...]}`,
  each task with `stratum` S1/S2/S3 and `source` upstream/authored, S3 only authored). The SHA-256 must match before
  anything is parsed (the error names expected and actual); the schema is checked (layers, sources, 40-hex commit,
  unique ids, every layer present, a `cluster` key must agree with the rule). Result rows add `stratum`, `source` and
  `cluster` (an upstream task's repository, `authored` for every newly written one) next to the existing `repo`; the dry
  run prints `baseline_tasks` (file SHA-256, tasks per layer and source, cluster count, who runs first per task). Task
  order is the file's order, and the arms alternate as before. The split inherits the round-2 behaviour (isolation list,
  file SHA in the plan, invalid-row counters). No other split, option or output changes; no task file is shipped
  (Fixes #631).
- eval: `p4_long_session.py --max-arm-usd X`, opt-in, off by default: before a unit runs, if any arm's cumulative cost
  plus R (the largest task reservation among the run's arms, the same for every arm) would exceed X, the whole group stops with
  `reason: arm_usd_limit`. The stop event, its `max_arm_usd` block and the last result row record `stopped_by_arm` and
  every arm's cumulative cost; when the total `--budget` is also exhausted at the same unit, `budget` stays the reason.
  Refused before any model starts when X is not positive and finite or is below R. Without
  the option, rows, events and the dry-run plan are unchanged; `ccx/` is untouched (Fixes #630).
- Docs: the FAQ, both site pages and SECURITY (English and Chinese) no longer say a sub-agent's edits "stay in the
  task folder". They now say Codex stays inside its workspace sandbox, Claude's allow-list is not a sandbox (its
  `git`, `python`, `npm`, `node` commands can write outside the folder), and recommend `--worktree` or `--mode read`
  for untrusted repos. A test keeps the old wording from coming back (#644). (Superseded for Claude: its read mode is
  not a write barrier either, see the #709 entry below.)
- docs: the FAQ comparison with Claude Code's built-in sub-agent no longer says the hold-out set is pending; it now gives the
  published hc1 numbers (historical, old code) and notes that hc2 did not rerun the built-in arm (#657).
- security: a memory note can no longer carry a `<!-- ccx:` marker out of its managed block. `ccx mem add` refuses such a
  note, `compact` escapes ones already in the journal, and `upsert_block` refuses a body that holds its own begin/end
  marker, so `ccx uninstall` removes the block cleanly (Fixes #648). A snapshot polluted before this fix is inlined with the
  markers escaped, so `ccx sync` keeps working; text already leaked into a user file by an older sync is not cleaned. No command or option removed, no default changed.
- Fix: `ccx mem add --supersedes N` and `ccx mem verify N` now also accept notes already folded into the snapshot by
  `ccx mem compact` (found in `journal.archive.jsonl`); superseding one removes its line from the snapshot (#653).
- Fix: on Windows, `ccx send` and the board's push into a live Codex conversation no longer hand free text to a
  `codex.cmd` shim as an argument, where cmd.exe would interpret quotes, `&`, `|`, `%VAR%` and newlines (#649). They
  now resolve the shim to its native `.exe` or the known npm entry (`@openai/codex/bin/codex.js`) and, when neither
  exists, refuse with a clear message (`ok: false`) instead of sending. Nothing changes when a direct executable exists.
  The npm entry is chosen by the shim's own name (a `codex.cmd` never runs Claude Code's `cli.js`, and the reverse).
  Narrowing: codex installed through pnpm, yarn, volta or scoop shims has no such entry, so `ccx send` / `board say --now`
  now refuse for it (`ok: false`, with `why` and `next`); set `CCX_CODEX_BIN` to the native codex executable to send.
  The node runtime must be a real `.exe` (next to the shim, or `node.exe` found on PATH); a `node.cmd`/`node.bat` on PATH
  is treated as unresolved and refused, since it would hand the text to cmd.exe again.
- features.md / features.zh.md: item 6 "No drop in quality" is now "Check before you trust". It states that delegating can lower quality (pg1 12/30 vs 25/30, with a cheap luna-low worker; round 5 first ccx run, before that round's fixes, 17/20 vs 19/20, later runs 18-20/20) and, separately, that the B3 lean-switch setting `clean = true` lost 3 pairs against the daily setup (27/30 vs 30/30, failed its registered rule, linked to the B3 research report) and that a passing check is not proof of correctness, with links to measured.md and the B3 report. Docs only; no command or option changed (#656).
- Relay: the dirty-file fingerprint no longer becomes wholly Unknown when a path is private (`.ccx`, `.codex`, `.claude`),
  an outside symlink, or there are more than 200 dirty files; those files are never opened. Private paths hash the name
  only; the others also hash `lstat` size and mtime, so a successful relay is no longer reported as `changes_unknown`
  with exit 2 and edits to ordinary files past the 200th are still seen (#647).
- README (EN + ZH): the first promise now quotes only the Codex `gpt-6-luna` numbers (two rounds, 45–46 of 48 with it and
  2–4 of 48 without). The Claude `haiku` result is described as a one-round signal without a number, as the round-2
  pre-registration requires (#654).
- Fix: `ccx undo` now works when the run touched files with non-ASCII names (e.g. Chinese). The file lists come from
  `git -c core.quotepath=off ... -z` (real names, NUL-separated) and the restore uses `--literal-pathspecs`, so
  undo no longer fails at `git checkout` or at moving a new file aside, and no longer leaves the tree half restored
  without `undone.json` or the ledger event (#651). The names stored in the snapshot (still C-quoted by `undo_snapshot`) are turned back into real names with `_unquote` before they are compared, so snapshots from older versions keep working.
- Security (partial): Claude `--mode read` allowed `git diff:*` / `git log:*` by prefix, and git's `--output=<file>` can write to
  any path (#650). The read-mode argv now also carries one `--disallowed-tools` value that refuses any `git` command containing
  `--out*` (with or without a space before it) or `--` / `--o` / `--ou` followed by a quote or a backslash. This is text matching
  on the raw command, not a write barrier. Measured with Claude Code 2.1.316 (Windows, haiku) on 2026-11-30 on `git diff` /
  `git log` / `git show`: it blocks plain (`--output=x`), space-separated (`--output x`), abbreviated (`--out=x`, `--outpu=x`),
  whole-argument quoted (`"--output=x"`, `'--output=x'`) and quote- or backslash-split option names (`--"output"=x`, `--\output=x`);
  `git diff`, `git log -3 --oneline`, `git status` still run. Known bypasses (same measurement, a file was written): spellings
  that split the leading `--` itself, `-""-output=x`, `-\-output=x`, `-''-output=x`, `-"-"output=x`. #650 stays open; a check on
  the parsed arguments that replaces the text matching is tracked in #706. Not tested: shell redirection, repo-config exec paths (diff.external, textconv, core.fsmonitor)
  (#682), other operating systems and versions. Write mode and the allow-list are unchanged.
- A read run that forks the lead's session under `--no-subagents` now puts `Agent` into the same `--disallowed-tools` value instead of a second flag.
- Fix: `ccx setup` / `ccx sync` no longer copy the `env` values of Codex MCP servers into the hub registry, the
  Claude user config or a `codex mcp add --env` command line (#645). Only the command and args are imported; the
  preview and result warn which env key names were not copied (never their values), so the person adds them in the
  other tool themselves. Env values written by hand in the hub registry are still synced as before.
  Registries written by earlier versions may already hold copied env values (and the Claude user config too): check
  `mcp/servers.json` in your hub by hand and clear them. Secrets placed in `args` are still copied; that is outside #645.
- README and docs/install: the one-line install `pipx install relayline && ccx setup` and the other `&&`-joined install
  commands are now one command per line, because Windows PowerShell 5.1 has no `&&` (#659).
- docs: `docs/advanced.md` (and `.zh.md`) now label paths that never ran against a real service or CLI (intake, `--auto-merge`/L2, `defaults.capacity_fallback`, `quota.routing`) as Experimental, mark `--context` (best case by design) and the `mem` note-following effect as Measured with links to the A/Bs, label L2 on the `--autonomy` and `autonomy.level` rows Experimental, label the quota (`ccx quota` routing, `--quota`), seats, roles, `say --now`, own sub-agent limits, wake hook and `hooks.timeout_s` rows Experimental (the part not run live), the default quota-stop fallback, Kimi/GLM/Qwen/OpenRouter providers, queue running and `worktree.location = inside` Experimental, narrow the legend so local plumbing with no external call stays Shipped, and fix the header version to 0.8.0. No command or option changed. Fixes #655.
- Security (#652): the secret filter (`redact()`) now also catches `github_pat_` fine-grained tokens, Stripe `sk_/rk_` live and test keys, Google `AIza` keys, JWTs and PEM/OpenSSH private-key blocks (a block cut off before its END line is redacted to the end, on purpose). The `sk_/rk_` and JWT patterns no longer rely on `\b`, so a token written straight after Chinese text is still caught. The shared context is redacted before it is cut: `turn`/`peek` redact before each item's length cut (`_short`) and the overall cut, and the hand-off builder (`transcript.build`, `from_model`, and the failed-command output captured when reading a session) now redacts every field before its head or tail slice, so a cut can no longer leave a token prefix or, worse, a token body without its prefix. `docs/threat-model.md` (EN + ZH) lists the cross-vendor shared context as a data flow. No option or default changed.
- Docs (#660): README, README.zh and docs/install (en/zh) now say the first delegation command is meant for a project folder that has its own `README.md` (a git repository, with README.md unmodified, for the `--check` version); elsewhere the check fails or passes on a file that is not there. The command itself is unchanged. A test now pins the prerequisite wording. The runtime pre-check (stop before launch when the brief names a missing file) is tracked in #683.
- The website workflow (`pages.yml`) now also runs on every push to main that changes `site/`, `docs/assets/`,
  `scripts/build_site.py`, `ccx/` or `tests/fakes/`, so the live page no longer falls behind main (it had stayed on 2026-10-31); manual runs
  are kept. The release checklist in `docs/maintenance.md` has a step to confirm the website run and the live install
  command (Fixes #658).
- Fix: the session-start relay hint (`ccx mem delta`) no longer offers a milestone packet written by a manual
  `ccx relay capture` (`quota_signal.source` is `manual`) as an unfinished relay, and no longer offers an older packet
  of a session (same `source_session`) once a newer packet of that session already has a continue record (#646).
  Hook-made and quota-stop packets behave as before; relay stays off by default and experimental.
- `ccx doctor` now warns (`plugin version`) when the relayline plugin's bundled ccx and the standalone ccx are different
  versions, from either side: run from the terminal it reads the plugin copy's version; run from the plugin copy
  (Claude Code's Bash tool) it runs `--version` on the standalone ccx on PATH, and says so when none is found instead
  of reporting a match. Without `installed_plugins.json` only the newest cache folder counts. docs/install.md (and
  .zh.md) describe the drift. Detection only; pinning the plugin to a tag and the `./` cache behaviour are still open
  (#686, left over from #661).
- Refreshed docs/STATUS.md and docs/STATUS.zh.md to 2026-11-30: tag v0.8.1 exists but is not published (PyPI still 0.6.0),
  pre-launch scope narrowed, manual-trigger relay demo (real quota events still 0), Linux/macOS install walkthrough in CI
  with fake CLIs, state of the launch-readiness audit #644-#661, floor comparison not run and not yet decided
  (Fixes #687).
- Config files ccx writes (`settings.json`, `config.toml`, `AGENTS.md`) are now written through a temp file and
  `os.replace`, so an interrupted write leaves the old file whole; line endings, file mode and symlinks are kept.
- A failing `codex mcp add` / `claude mcp add-json` during `ccx sync` / `ccx setup` is now a one-line error naming the
  command, exit code and output tail, not a `CalledProcessError` traceback.
- `ccx doctor` summary now says to install a missing official CLI.
- README: fix the broken first row of the "More" table, add relay and map links to it (EN and ZH), and align the undo wording with docs/STATUS.md (stop, resume and undo were also run for real on one Windows machine).
- Tests: add tests/test_readme_tables.py, which checks every README table row has the same column count as its header (EN and ZH).
- Memory: a broken line in `journal-meta.jsonl` no longer drops the verify / used events after it (`verified_at`,
  `usage`, `project_names`); the handoff "seen" list is no longer cut at 200 (only files that are gone are
  forgotten); `ccx ledger repair --apply` replaces the ledger first, with the retrying replace, so it can be re-run
  after a failure, and re-reads the ledger before replacing it to narrow the window in which rows appended
  meanwhile are lost; the `ccx mem stale` hint now says what `compact` really does
  (#692).
- Packaging: `bin/ccx.cmd` now checks for Python 3.11+ before running and prints one line if `python` is missing from
  PATH or older than 3.11.
- Tests: the hygiene scan now checks absolute drive paths in all tracked documents, config and `ccx/` code (tests,
  scripts and research write-ups stay out), and scans for provider-key-shaped strings and private key headers
  (obviously fake fixtures pass).
- Docs: fix `ccx delegate --to codex` to `ccx run --to codex` and `ccx board sync` to `ccx board --sync`;
  repair the garbled `captured_at` sentence and add the `ccx relay continue` exit-code rules in `docs/relay.md`.
- Docs: add the 2026-11-14, 2026-11-27 and 2026-11-29 reports to the research index, point `docs/measured.md` at the
  later evaluation rounds, state in `docs/features.md` that routing does not learn from the ledger, add the relay
  packet to the threat model (line numbers there are marked as drifted), and list all command modules in `AGENTS.md`.
- relay: a manual `ccx relay capture` for a session whose newest packet is an unconfirmed rate limit keeps
  that `rate_limit_unconfirmed` signal, so `continue --launch` still needs `--force-unconfirmed`. A hook capture
  outside a Git repository now names the packet path in its notice.
  The guard is inherited until a newer confirmed quota packet exists or `--force-unconfirmed` is given, and the
  inherited signal carries `inherited_from`. A packet saved outside Git (or when the Git lookup times out) gets a
  matching message and no `continue_command`. (#690)
- Fix: the relay dirty-file fingerprint now also hashes an outside symlink's own target string (read from the link; the
  target is never opened), so re-pointing a link is seen on Windows too, where a re-created link can keep the same
  `lstat` size and mtime tick. This also fixes the Windows test failure on main (#702).
- docs: the paid floor comparison (#556/#557) is deferred until after the public launch. ROADMAP, the trade-off map and
  STATUS (English and Chinese) now say the floor cell is "not tested", cite the 2026-11-30 pilot (10 valid repeat pairs,
  $4.98, power 0.80 needs about $50-193 at the pilot's spread, and no budget reaches it with fewer than 20 pairs under #600 section 3.1), and state that the first screen must not claim "no worse than doing it
  yourself". No command, option or default changed; the evaluation scripts built for it stay. (Fixes #705)
- Docs: Claude's `--mode read` is no longer described as leaving the tree untouched or as safe for untrusted
  repos (FAQ, site, SECURITY, features, threat model, EN + ZH); only Codex's read mode is a sandbox, and
  untrusted repos should use `--worktree` or a Codex sub-agent (#708, #650, #706).

## 0.8.1 — 2026-11-30 (one-question setup, Windows long-settings fix, plugin install in setup, evaluation tooling and round-2 report)
- 0.8.0 was never published to PyPI (no tag, no release); its notes below ship together with 0.8.1. 0.7.0 was not published to PyPI
  either (GitHub Release only), so 0.8.1 is the first PyPI version after 0.6.0. PyPI currently has 0.6.0.
- Added `docs/advanced.md` and `docs/advanced.zh.md`: every command, `ccx run` option and `config set` key on one
  page, each labelled Measured / Experimental / Measured, not recommended / Shipped, with sources; README links to it
  (#551). Docs only: no command or option removed.
- `ccx setup` on a terminal now asks one question by default ("set up with the recommended settings?"). A yes takes
  the recommended answer to every step: hub in the default place, hub skeleton, wiring (each changed file still backed
  up, `ccx uninstall` removes it), health check. The notes scan and the paid selftest are left out of that path and
  named at the end (`ccx selftest`). A no changes nothing and points to `ccx setup --advanced`.
- New `ccx setup --advanced` keeps the step-by-step questions exactly as before (hub location, create hub, each
  change, notes from your sessions, selftest). `--yes`, `--hub`, and the plan printed when not on a terminal are
  unchanged; `relay.enabled` stays false. Fixes #552.
- Evaluation (#546): the fat-context diagnostic arms for trade-off map cell 4, new and opt-in in
  `scripts/eval/p4_long_session.py` (`--arms fatself,fatnative,fatccx`, any subset, round-2 task files only; no
  existing arm, default, task file or preregistration changes). The same task is done by the lead itself, by Claude
  Code's built-in sub-agent (Agent tool, the `worker` definition earlier built-in arms used) or by Codex through ccx
  (the shipped default path, as `ccxlong`), after the lead has been filled to a measured context: `--fat-tier main`
  (225,000 tokens, the measured real re-read median) or `heavy` (360,000), or `--fat-tokens N`. The fill is a first
  turn of the same Claude session with deterministic, task-independent filler (`scripts/eval/fat_arms.py`), once per
  episode; its cost is recorded apart as `fill_usd` (not in a task's `usd`, but charged to the run budget and reserved
  before the episode starts); the real fill size is read from the stream (`fill_measured_tokens`) and a fill outside
  `--fill-tolerance` marks the row invalid and stops the run. Rows reuse the existing preflight, audit,
  accounting and `between_units`, and add `agent_calls`, `ccx_calls`, `worker_requests` and `arm_conformance` (a lead
  that did not follow its arm is an invalid row, kept). The dry run prints each arm's tools, agents, lead model, fill
  and budgets under `fat`; the summary has a descriptive `fat` section (no verdict: the rule is #547's
  preregistration). Checked with fake CLIs only; not run for real: `sonnet[1m]` availability, the filler's real
  tokens per character and whether `result.usage` counts native sub-agent tokens are Unknown until the #547 smoke
  test (the cost check fails closed, so a native row is cost-unknown, never silently wrong).
- Add `lead.route_map` (default off, experimental): one short split-rule paragraph (v0: do everything yourself, no ccx
  call; proven cells empty until the #544 replay) injected through the existing `guidance_for` places. Off = output
  unchanged. Kept: every command and option, `slim_small` text. See docs/lead-slim.md. Refs #545.
- Fix: on Windows, every Claude sub-agent failed to start with `[WinError 206]` when its `--settings` JSON (hundreds of
  deny rules from `CCX_CLAUDE_SETTINGS`, e.g. an evaluation's forbidden folders) passed 32767 characters (#585). Past
  6000 characters ccx now writes the JSON to `claude-settings.json` in the run's folder and passes its path to
  `--settings` (checked on claude 2.1.316: a file path works, 52 KB run fine); short settings stay inline as before.
  The credential guard reads and rewrites that file, and only ccx's own (an arbitrary settings file is still refused).
- A sub-agent whose process cannot be started (any `OSError` from the launch) now ends the run as `kind: env` with
  `needs_lead` ("ccx launch failed: ..."): no climb, no retry, no fallback, nothing is read as a wrong answer.
  Any `OSError` at launch counts, also a temporary one (no memory, no handles): it is not retried.
  The settings file denies Read/Edit/Write/Bash on itself, so a sub-agent cannot change its own rules.
  Codex was not affected: its prompt goes through stdin and its long arguments are checked by the credential guard,
  which refuses (a clear error) instead of launching past the limit.
- eval(strength): removed the Claude `--settings` length refusals (`SETTINGS_MAX_CHARS`) in `run_unit` and `execute`.
  They compared `CCX_CLAUDE_SETTINGS` with the Windows command-line limit, but since #588 ccx writes a long
  `--settings` JSON to a file, so the command line no longer carries it and the check guarded nothing (Fixes #589).
  `strength_retest` dry run still reports `claude_settings_chars_last_unit`; `within_settings_limit` is gone.
  Kept: every ccx command and option; the eval's isolation/deny rules are unchanged. Checked: new test starts a unit
  with 2500 deny rules (it was refused before); the ccx side is covered by `tests/test_long_settings_585.py`.
- docs: 2026-11-16 round-2 prereg (frozen) still says a settings length above 30000 refuses the run; since #588/#589 it no longer does. The registered verdict rules are unaffected.
- Round-2 preregistration: change-log entry for group B's stopped first formal attempt (Unknown) and its rerun
  conditions (infrastructure faults #585/#586, new tag `r2-b2`, new PIN after #587/#588, budget). Docs only.
- Add `scripts/eval/router_replay.py` (offline, no CLI, $0): replays router rules (always self, always delegate,
  threshold on a row feature tuned on one half of the tasks and scored on the other) over any rows file and prints
  the oracle upper bound (per task the better arm). Experimental measurement tool; no command or option changed.
  Kept: every `ccx` command and option. Checked by `tests/test_router_replay.py`. Refs #544.
- docs/install: recorded a real run of both plugin installs from GitHub in an isolated home (Claude Code 2.1.316,
  codex-cli 0.164.0): `claude plugin install relayline --marketplace SUPERD6/relayline` and
  `codex plugin marketplace add` + `codex plugin add` both installs work without login (install only); the Codex install is no longer marked
  experimental. States that `ccx setup` does not install the plugin itself (it wires with `ccx sync`), and the
  Windows `Filename too long` case with a very deep `CODEX_HOME`. Docs only; no command or option changed.
- README first screen rewritten (English and 中文): one sentence on handoff plus checking, the install line, three
  promises each with its evidence level (measured: round-2 A groups; code and tests: receipts and stop/undo), and a
  "Not promised" paragraph (money or time saving still Unknown, seamless quota takeover experimental, no sandbox for
  Claude sub-agents, a passing check is not correctness). The demo animation stays, labelled as stand-in CLIs, with a
  placeholder comment for the real recording (#553). Nothing below the first screen was removed; the three old
  bullets live on in the promises, the eight-layer table and docs/relay.md. Docs only; no command or option changed.
- `ccx setup --advanced`: an optional step before the wiring offers to install the relayline plugin where `claude` /
  `codex` is on PATH (`claude plugin install relayline --marketplace SUPERD6/relayline --json`; `codex plugin
  marketplace add` + `codex plugin add relayline@relayline`). Default no, only after a yes; never in the
  one-question path or with `--yes`. A failure prints the manual command and setup goes on with `ccx sync`.
  Arguments checked against Claude Code 2.1.316 and codex-cli 0.164.0 `--help`. docs/install(.zh).md updated
  (Fixes #592).
- eval(r5, batch): with `--jobs` > 1, work started outside the run (pytest, another eval) that the watcher sees is now
  written to every unit running at that moment, not only to the unit that ends next (`r5.UnitWatch`, used by both
  scripts; `preflight.Watch`, which P4 and P13 use, is unchanged). A unit's own end-of-unit "busy" check is also given to
  the units still running. A row that overlapped the work is now `env_clean=false` where it used to stay true (Fixes #519).
- Difference from the registered `env_clean` definition (not a retro edit): the definition ("the machine did not change
  during the unit") is unchanged; only the bookkeeping under `--jobs` > 1 catches rows it used to miss. P4/P13 are
  unchanged; with `--jobs 1`, a sample taken between two units (nothing running) is no longer carried to the next unit
  (the end-of-unit check still sees work that is running). Round 2 A/B rows are not affected (they come from
  `strength_retest` / `p4_long_session`, which use neither r5's nor batch's pool). Older r5/batch rows from parallel runs
  may have missed an overlap and still say clean; they are not recomputed.
- eval(p4_long_session): new `--interference-policy record` (default `stop`, behaviour unchanged), with required
  `--min-clean-share` and optional `--max-consecutive-interfered`. Outside work seen between units marks the rows it
  overlapped (`env_clean=false`, the process in `interference`) and the run goes on; it stops when the clean share can
  no longer reach the threshold or too many rows in a row were interfered with. Other environment problems still stop.
  `summary` and `unified_summary.py p4` add an `interference` block (primary = `env_clean` rows, sensitivity = all
  rows). `docs/engineering-standards*.md` say how a new preregistration may use it (Fixes #603).
- docs(research): round 2 group B is finally **Unknown**. The pre-registration change log gains a 2026-11-29 entry (the
  second run `r2-b2` stopped at 9 of 120 rows; the remaining rerun is not used, on the user's decision), and the round 2
  report replaces the `PENDING` placeholder with the final status, both runs' rows and spend. No threshold, sample,
  task file, registered SHA-256 or pin changed; no claim about cheap-first delegation is made. (Refs #537, #536)
- docs: STATUS updated to 2026-11-29 and ROADMAP phase 1 marked done: round 2 groups A1, A2, A1x, A2x Pass, group B
  finally Unknown (two stopped runs, not rerun); B's question moves to the phase-5 floor comparison (#556, #600) and
  the new evaluation records outside interference instead of stopping (#603); #538 and #539 wait for the new
  evaluation's rows. Docs only; no command or option changed. (Refs #540, #528)
- docs(research): `docs/research/2026-11-29-gemini-antigravity.md` (+ `.zh.md`) compares Antigravity CLI (`agy`) and
  Gemini CLI as sub-agent and lead from the official docs read on 2026-11-29 (nothing run for real), and recommends
  wiring `agy` first in six pieces (Refs #609, #610, #611, #612, #613, #614).
- eval(p4): a row whose sub-agent never started ("could not start <agent>", e.g. WinError 206) is now invalid
  (`invalid_reason` = `subagent_start_failed`, field `start_failed`) and counts toward `--max-invalid-rows`: the group
  stops once more than that many such rows exist (event field `start_failed_rows`). A receipt that is merely missing or
  says error stays `receipt_error` and is not capped (Fixes #586).
- eval(unified_summary): `p4` counts `arms.<arm>.valid` with the same rule as `--paired` and P4's own summary
  (`invalid_reason`, `receipt_error`, `environment_error`), so cost ratios no longer mix in start-failed rows.
- Difference from the round-2 prereg (not a retro edit): the registered stop list (section 0: a, b, c, d) has no cap on
  start failures; this adds one for the rerun, with the same limit (3). Registered verdict rules are unchanged.
- Add the round-2 pre-registered evaluation report (`docs/research/2026-11-27-round2.md` + `.zh.md`): A1, A2, A1x and A2x
  all Pass (numbers from `unified_summary.py`, re-run on the archived rows); group B's first run is Unknown (stopped, the
  delegating arm broke on WinError 206), and its rerun verdict is a marked placeholder. Docs only, no command or option
  touched. Refs #537.
- docs/research: technical report working draft `tech-report-draft.md` / `.zh.md` (problem, related work with the
  boundary vs arXiv 2611.33893, system, evaluation design, results from round 1 and round-2 A groups, limits).
  Group B, the router, the baseline comparison and the relay scenario are marked TODO. No new numbers; every number
  links to its report. Docs only (Refs #563).
- Add the public trade-off map page (`docs/map.md` + `docs/map.zh.md`), first version as of 2026-11-29: all 12 cells (floor + 1–11),
  none proven, each number linked to its report or issue, plus the evidence that would turn each cell green. Group B is
  final Unknown; the fat-context diagnostic only had a 2-unit smoke run (not evidence), the formal runs and cells 5 and 6 are
  after the public release. `docs/ROADMAP*.md` cell 9 is brought in line with the round-2 report and cell 2 drops the
  unreported "4 dev tasks" ratios (adjustment-log line added). Docs only, no command or option touched. Fixes #549.
- eval(p4): with `--interference-policy record`, the start-of-run check no longer refuses when other projects' work
  (a pytest, a `codex.exe`, ...) is running. What it sees is kept in the final `stop`/`complete` event
  (`interference.busy_at_start`) and marks the first unit (and its lead session) as overlapped
  (`busy (running when the run started): ...`, `env_clean=false`). Every other start-of-run problem still refuses, and
  a machine whose processes cannot be listed still refuses (Fixes #616).
- eval(preflight): `Options.allow_busy` (default False) moves "busy" from `problems` to `rep["busy_seen"]`; the setup
  that a problem-free check enables (work dir, Codex home) still runs. Default `stop` mode: unchanged, same refusal
  text and exit code.
- docs(roadmap): pre-launch scope shrunk on 2026-11-29 (docs/ROADMAP.md and ROADMAP.zh.md only; no code, default or command
  changed). The formal fat-context diagnostic, cell 5, the cell 4 confirmation round, the "cheap first" exploration and
  the Gemini / Antigravity work move to phase 7; a hand-triggered relay demo and a macOS/Linux install walkthrough are
  added before launch; the budget table is recomputed (spent about $114, cumulative at launch about $129-139; the $450
  cap and the 01-09 / 01-19 dates are unchanged) (Fixes #619).
- eval: new `scripts/eval/baseline_mix.py` (read only): sorts the real delegations in a ledger snapshot into S1 / S2 /
  S3 / out of scope / unclassified by the prereg section 2.1 rule, de-duplicated by `run_id` and cut at a given time,
  and says whether the equal-share fallback applies. Output is counts, shares and the ledger's SHA-256 only
  (Fixes #633). Nothing existing changed; `ccx/daily.py` is untouched.
- `scripts/eval/unified_summary.py p4 --paired --baseline` (opt-in, #632): baseline-comparison statistics for the
  pre-registration (2026-11-28, section 4): stratified paired BCa one-sided 95% bounds (jackknife acceleration) of the
  total cost ratio, cluster bootstrap by repository (newly written tasks form one cluster), Tango lower and upper
  bounds, primary (no interference mark on either row of a pair) and sensitivity (all pairs) analyses with three
  analyses each, per-layer and w_s-weighted secondary results, the interference selection-bias check (Fisher exact),
  and the statistical part of the verdict. Seed 20261128, 10 000 resamples. Without `--baseline` the output is
  unchanged (pinned by a hash test). The pure functions live in `scripts/eval/baseline_stats.py` for reuse by the
  power simulation (#634); the Tango functions moved there and are re-exported from `unified_summary`.

## 0.8.0 — 2026-11-27 (relay across vendors, relay check and start hint, daily real-use page, public roadmap)
- Credential guard (opt-in, still off by default) now covers Codex: ccx replaces its own `-c sandbox_mode=...` with an
  inline Codex permission profile (`default_permissions="ccx-credential-guard"`, `extends=":read-only"|":workspace"`,
  `filesystem` deny entries for the same credential targets as Claude) and adds `--ignore-rules` so execpolicy allow
  rules cannot run commands outside the sandbox. Launch is refused when the arguments would bypass or hide the
  profile, and on Windows with any sandbox other than elevated (unelevated refuses deny-read entries). Receipts
  record `mechanism: "codex-permission-profile"`, `windows_sandbox`, `config_sets_sandbox_mode`, and observed refusal
  counts (`access_denied_commands` for Codex, `refused_tool_calls` for Claude; run totals at top level, not
  attributed to the guard alone). Measured on codex-cli 0.164.0 / Windows: the elevated sandbox enforces the deny
  with persistent `CodexSandboxUsers` DENY ACLs. Status stays `Unknown`. Fixes #289.
- p4 evaluation, round 2 (#346, experimental, nothing run): `--split r2b` / `r2c` read any number of tasks from a
  frozen `--tasks-file`, refused unless `--tasks-sha256` matches. New arm `ccxcheapfirst2` (hub: `dispatch.cheap_first`
  plus `check.sensitivity = "escalate"`; its lead writes a failing test first, commits it and passes it as `--check`,
  per the #326/#338 guidance) delegating to Claude by default (`--child-agent`). New options `--episode-size`
  (1 = each task its own lead session), `--self-lead-budget`, `--max-escalation-rate` (default 0.3, `none`),
  `--max-invalid-rows` (default 3 for r2b/r2c: invalid rows are kept, cost-unknown ones charged at their reservation),
  `--codex-web-search disabled` (default for r2b/r2c; adds `-c web_search="disabled"` to every Codex exec through
  `codex_tmp.py`), `--max-tasks`, `--max-operational-usd`. The dry run prints each arm's effective settings, the
  default first rung computed from ccx's tiers, reviewers, network settings and stop rules; v2 rows record the
  lead's `--check`, its sensitivity receipt, the ledger's first rung and cap hits. Old splits, arms and their dry-run
  output are unchanged.
- Evaluation (#375, A part): round 2's A1/A2 task set, frozen for `strength_retest.py --tasks`:
  `docs/research/data/round2-tasks/a1.json` (48 settled + 8 neutral; 19/48 settled tasks change the convention
  mid-conversation, 48/48 have an adjacent-topic distractor sentence), `a2.json` (48 memory tasks, each with an
  adjacent-topic distractor note) and the development files `a1-dev.json` / `a2-dev.json` (4 each, written and
  committed first). Every task carries its reference and a "naive" implementation (repository default or the dropped
  option). `scripts/eval/round2_a_tasks.py` builds the files from `scripts/eval/round2_a/` and checks them offline
  (hidden tests fail on start, pass on the reference, the naive version fails a test of every convention, trace table
  complete per hidden test function, no convention sentence in the brief, a neutral task's trace only from its brief,
  the A1 settle text reaches the `--context on` attachment whole), runs the leak/similarity rule and writes the
  SHA-256 manifest. No model was called. `.gitattributes` keeps these JSON files LF, because `--tasks-sha256` hashes
  the raw bytes.
- strength_retest: an arm that must not get the answer has no answer-level file in its unit: the context off arm no
  longer gets the lead transcript (ccx never read it with `--context off`). Claude units' shared transcript folder
  (`<claude-home>/projects/ccx-strength-synthetic/`) is denied and audited for every unit; only an on unit's own
  transcript is not a hit. Every unit is kept from the rest of `--out` (the other `unit-*` folders, `manifest.json`,
  `results.jsonl`, `report.json`): any spelling of `--out` left after masking the unit's own folder is a path-audit
  hit, and Claude units get deny rules on the run files and the earlier units (a few `unit-NN*` globs). The dry run's
  `isolation` field lists each arm's answer-level files (`answer_files`) and the `--out` rules (`siblings`). (#467)
- strength_retest: the logged-in homes every unit shares keep earlier units' session records (Codex `sessions/`,
  `archived_sessions/`, `history.jsonl`, `session_index.jsonl`, `memories/`, `*.sqlite`; Claude `projects/<slug>/`,
  `file-history/`, `todos/` ...), whose prompts and tool results hold an on or mem arm's answer. The audit masked the
  whole home as the unit's own; now, once the unit's own parts are masked (its Claude project folders, its own Codex
  rollouts), any spelling left inside a shared home is a path-audit hit for every unit (records, globs, the home
  itself; `$CODEX_HOME`-style variables expanded), except the files a CLI reads to start. Claude units get Read deny
  rules on the records; the `--out` rules from #467 become Read only, except Edit kept on `manifest.json` and
  `results.jsonl` (evidence). Before anything starts, `execute` refuses a run whose last unit's `--settings` would
  exceed 30,000 characters (`execute --dry-run` prints the length) or whose last unit number would fall past the 200
  characters of a Claude project folder name. The audit is detection: the known gaps are listed in
  docs/research/strength-tools.md. (#470)
- docs: `docs/engineering-standards.md` (and the Chinese version) metric table gets a "lead-vendor spend (quota
  scenario)" row, as decided in the eval-rule decisions (#411, maintainer-confirmed 2026-11-19): primary metric
  of a quota-scenario claim, whoever leads counts, geometric-mean upper bound ≤ 0.6, guardrails total spend ≤ 1.2×,
  correctness lower bound > −0.15, wall ≤ 3×; effective from the next quota-scenario preregistration, round 2
  unchanged. Docs only; nothing run. (#477)
- `ccx report --daily --quota-events` (off by default, the default page and JSON unchanged): adds decision 3 of the
  eval-rule decisions (#411) to the daily page. A `quota_events` object and a page section list quota events from 2026-11-19
  (sub-agent runs from `run.json` and the ledger, lead events from `.ccx/relay/` packets and continue records), give each a
  verdict (`success` / `failure` / `not_attempted` / `unknown`, with a reason and a machine or human source), and summarise
  combined and per role, whether there are at least 5 counted events with at least 80% success, the 95% Clopper-Pearson
  lower bound and the two-period rule (`--quota-split`). Human-only facts (waited for the reset, confirmation of an
  unconfirmed packet, nothing lost, marked done, lost work, excluded) are read from `<hub>/ccx/daily/quota-notes.jsonl`.
  New options `--quota-events`, `--quota-workspace`, `--quota-split`; new module `ccx/daily_quota.py`. One original task is one event (resume chains and lead hand-off packets merge, judged by the last result); a missing
  `done` or `intact` after its window is a labelled failure with a non-quotable sensitivity line. (#480, #482)
- Docs: the engineering standards' "Receipt false positive" row (English and Chinese) now states the bar from eval
  rule decision 2: point estimate ≤ 2% and one-sided 95% upper bound ≤ 5% → Pass; point > 2% → Fail; otherwise
  Unknown; n = 0 is Unknown. Smallest passing samples: 0/59, 1/93, 2/124, 4/200, matching `bar_verdict` in
  `scripts/eval/receipt_fp.py` (#481). Links to decision section 2. Docs only; no code or results change.
  Refs #411. Fixes #484.
- personal-data check (`tests/test_repo_hygiene.py`, run by `.github/workflows/hygiene.yml`, #493): a new pattern flags
  `pytest-of-<name>`, pytest's temp folder named after the OS login, which leaked through error lines and logs.
  Placeholders (`<USER>`, `USER`, `someone`, `runner`, `root`, ...) pass like in the other patterns; positive and negative
  cases are tested, and the whole tracked tree still scans clean. No option or command changed.
- tests: the headless-browser demo test (`tests/test_demo.py`, #500) no longer reads the page after one fixed
  `--virtual-time-budget`; it waits for an explicit "rendered" signal (`<main>` past its `…` placeholder and the expected
  strings shown), re-dumping with a doubled budget up to a deadline, and fails as `render timeout` when the page never
  draws. A fake slow browser covers this without Chrome. No option or command changed.
- Evaluation (#449): `round2_tasks.py select --skip-c` takes no C and no C development task: B's development tasks
  follow right after B's 60 final tasks, as the round-2 pre-registration change log of 2026-11-18 (#447/#448) reads
  it now that C is moved to round 3. Default off; without it the order stays B, C, B-dev, C-dev and the output is
  unchanged. With it, `c_shortfall` and the C development shortfall are 0 and `rule.skip_c` records the switch.
  No selection is rerun and no frozen file changes.
- round 2 `prepare` (`scripts/eval/round2_tasks.py`, #446): a kept dependency is now pinned at the highest final
  release uploaded before 2026-07-01 whose `requires_python` admits `--ext-python`'s version: a release counts only
  when one of its non-yanked files has a fitting `requires_python` (the version is read once; parsed with the standard
  library). A file without `requires_python`, or a value with any clause that does not parse, counts as compatible, as
  in pip. Wheel platform tags are not checked. Before, numpy 2.5.0 / scipy 1.18.0 (Python >= 3.12) were pinned on 3.11
  and never installed. The output records `ext_python_release` (e.g. `3.11.9`); if the version cannot be read, pins
  fall back to dates only, the rule says so and `prepare` prints a warning. Not re-run on the 250 repositories yet
  (round 3 preparation); round 2's frozen B set is unchanged.
- Tests no longer write into the checkout's own `.ccx/eval/` (#506): an autouse fixture (`tests/_ccx_repo_outputs.py`)
  points every module-level path under `<repo>/.ccx` (`r5.OUT`, `batch.RESULTS`, ...) to the test's `tmp_path`, and
  a test session that adds or changes a file under `.ccx/eval/` fails and names it (`CCX_TEST_ALLOW_EVAL_WRITES=1`
  only warns, for a checkout where a real evaluation writes there meanwhile). The scripts' defaults are unchanged.
- Evaluation (#509): `scripts/eval/p4_long_session.py` now treats an auth or quota failure as an environment error
  instead of an unknown cost. When the lead's error result or stderr (`Failed to authenticate`, `OAuth session
  expired`, 401, usage limit / quota) or a sub-agent's ccx receipt (kind `auth` / `quota`) says the login or the
  allowance stopped the work, the row is `environment_error` with `env_stop` set, `usd` is the amount actually
  spent (usually 0, not the reservation), and the whole group stops at once with `stop_reason` `auth` (previously
  three failed rows were each charged the $1.5 reservation and the run ended as `budget`). A normal result is never
  scanned, so a model mentioning 401 in its text is not a stop. New opt-in `--check-login` refuses to start with
  `--run` unless `claude auth status` reports the lead's login (flags mode: the default Claude home) as valid; it
  reads no credential file. No command or option was removed; default behaviour without a failure is unchanged.
- Evaluation (#510): the P4 long-session script starts every episode with `CLAUDE_CODE_DISABLE_WEB_FETCH=1`, so
  Claude Code's built-in `web-fetch` agent is gone from the lead's init event and the clean-environment audit can
  pass. ccx's Claude sub-agents should inherit it through the lead's Bash tool and `_child_env`; that step is read
  from the code, not yet seen in a real run. Checked on Claude Code 2.1.316 without a model call: a deny rule
  `Agent(web-fetch)` (flag or settings) leaves the name listed, as the docs say; this variable removes it and keeps
  every other built-in agent. The agent could not fetch pages before either (it calls WebFetch, which the deny rules
  already cover). The env_clean rule is unchanged: a run that lists `web-fetch` is still not clean. The dry-run plan
  records the variable under `network.claude_env`.
- Evaluation (#514): `preflight.prepare()` now sets `CLAUDE_CODE_DISABLE_WEB_FETCH=1` (`preflight.CLAUDE_WEB_ENV`) for
  every unit it prepares, so Claude Code 2.1.316's built-in `web-fetch` agent no longer shows in the lead's init event.
  Before, `canary()`, `skill_canary()` and the audits of r5, batch, p13_discuss (and the other `prepare()` users:
  b3_arms, c2, p2/review/rereview replay) reported `agents loaded: ['web-fetch']`; #513 had fixed only P4. The deny
  rules already covered the pages the agent fetches, so tool access is unchanged; the clean rule is unchanged (a run
  that lists `web-fetch` is still not clean). Not covered, because they do not use `prepare()` and have no agent-list
  check: strength_retest/strength_runner and the older `lead_env()` scripts. P4 keeps its own copy of the variable
  (same value). `env_keys_sha256` of earlier non-P4 rows differs from new rows (one more key); that is expected, and
  those earlier results are historical. Tests use a fake lead that lists the agent unless the variable is set; no real
  CLI was run.
- Evaluation (#515): P4 (`p4_long_session.py`) now records the between-units check made right after each unit on that
  unit's row, as r5, batch and p13 already did. Before, every episode was closed with the last check, so one outside
  pytest seen after the last unit marked every earlier, already finished row `env_clean = false` (round-2 B dev
  rerun `r2-dev-b2`: 8 of 8 rows, where only the last one overlapped). The environment stop is unchanged. A row whose
  check never ran because the run broke records "between-units check did not run after this unit" and is not clean.
- Relay: the `agent-delegate` skill (and its Chinese README) now tells the lead, only when `relay.enabled=true`, to run
  `ccx relay capture --session-id ... --goal ... --progress ... --next-step ...` at the start of work and at each
  milestone, so a `StopFailure` packet has a goal and `relay continue` is not refused as `Unknown` (#521). Default off;
  no private transcript is read; no command or option changed. A fake-CLI test covers the flow. `docs/relay.md` and
  `.zh.md` updated.
- relay: after a `ccx relay continue --launch` child ends, two `relay_usage` rows go to the hub ledger: the new lead's
  usage as the CLI itself printed it (Claude `result` / Codex `turn.completed`) and the old lead's session usage when the
  packet names its session; whatever cannot be read is `Unknown`, never an estimate. `ccx report` lists both sides per
  agent (`relay` in `summary.json` and a dashboard card), kept out of the totals (#524).
- docs(relay): `docs/relay.md` / `relay.zh.md` now open with three steps (turn it on, stop the old session when Claude hits
  a usage limit, `ccx relay continue ...`), commands checked against `ccx relay -h` and its subcommands; the earlier
  text moved unchanged under a new "Details" section (headings one level down), no limit clause removed (Refs #527).
- Daily page (#541): `ccx report --daily --real-use` (off by default; the page and JSON are unchanged without it) adds
  the relay-check receipts of the day (pass / fail / broken), how many of the day's delegations had their hard verdict
  flipped, and the running count of comparable real delegations toward the bar of 20 (samples, not days).
- Added a real quota event log template and steps (`docs/quota-event-log.md`, `.zh.md`): fields, how to tell native
  auto-continue from a missing hook, what must stay out of the repo; linked from `docs/relay.md` (#520). Docs only.
- Relay: `ccx relay capture --check CMD` / `ccx relay continue --check CMD [--check-timeout-seconds N]` (#522). The
  packet gains a `check` field (`cmd`, `source`, `sha256`) that only an explicit `--check` can fill; after the new lead's
  process ends, ccx runs it in the same workspace with the ordinary check runner and writes `verification`
  `pass` / `fail` / `broken` plus `check_result` into the launch record and a `relay_check` row into the ledger. A
  `check` of unknown source, a hash that does not match, or a malformed value is refused and never run. Default off
  (no `--check` = unchanged, `verification` stays `not-run`); no command or option removed. `docs/relay.md` and
  `.zh.md` updated.
- `--check` timeout now stops the whole process tree: `run_check` starts the command in its own process group and
  kills the tree (`kill_tree`) on timeout or interruption. On Windows the timeout used to kill only the outer
  `cmd.exe` and wait for the real command to end by itself (#571).
- On Linux/macOS the check now runs in its own session: an outer `killpg` of ccx no longer reaches it, Ctrl-C ends it
  with SIGKILL (no graceful pytest summary), and it has no controlling terminal (#571).
- Add `docs/ROADMAP.md` / `docs/ROADMAP.zh.md`: a living public roadmap (positioning, three layers, the trade-off map with
  per-cell status, phases 0-7 with dates and acceptance, budget, gates, adjustment log), updated with the phase-0
  measurements (evaluation spend $101.92 instead of about $182, real lead re-read median 225,389 tokens). Add a rule to
  `AGENTS.md`: hand-offs go through issues and PRs, plan changes go through a PR that updates the roadmap and its log.
  No command, option, default, preregistration or registered SHA is changed.
- Relay (#525): checked codex-cli 0.164.0 and the Codex hooks reference (2026-11-26): there is no usage-limit hook, so a
  Codex session the person starts themselves is not covered (said in docs/relay*.md). A Codex session ccx itself
  launches (`ccx run --to codex`) that ends on a confirmed usage-limit refusal, with no fallback, now saves a relay
  packet (`source: codex`) and a `relay` field in the result for `ccx relay continue --to claude`. Off with
  `relay.enabled` (default false). The refusal wording is captured from the CLI's own log; the `exec --json` envelope is
  still Unknown. Fake-CLI tests only.
- Docs: save the seven Chinese pre-registration summaries of the 2026-11-04/05 optimization round (phases 0, 2, 2
  round 2, 3, 4, 5 and round 2) under `docs/research/prereg/`, with English translations, and list them in the
  research index (`docs/research/README.md`). Numbers and conclusions are unchanged from the originals (#381).
- Docs: correct the published round-1 G1 result in `docs/research/2026-11-14-unified.md` (and `.zh.md`). The dsh `off`
  arm was contaminated (all 18 non-neutral units read the agreed answer), so "dsh 21/21 → 21/21 (ceiling)" is
  withdrawn (dsh arm Unknown) and the pooled "0.46× cost per success" is replaced by Codex alone, 0.22×. The G1 and
  G2 Pass verdicts are unchanged: b = 16, c = 0 come from Codex only, and the contamination can only understate the
  Pass direction (the cost ratio is biased the other way). The original wording is kept, struck through (#467, #468).
- Docs (#497): round 2 pre-registration change log (EN + ZH) gets a 2026-11-20 entry with the full formal and development
  commands for A1, A2, A1x, A2x and B (`--tasks-sha256` for A, `--hide <everyday checkout>` for A and B plus one `--hide`
  per other worktree holding task folders for B, no `--claude-home` for A1x/A2x), the raw-byte SHA-256 of the six task
  files, and a pointer sentence after each earlier command. Mechanical completion only; thresholds, sample sizes and
  budgets are unchanged. `strength_retest.py execute -h` and `strength-tools` (EN + ZH) now state the same `--budget`
  ceiling as the code: min($10, units x $0.15) with `--tasks`, context $4 and memory $3 without it (help text only,
  behaviour unchanged).
- Docs: three evaluation-rule decisions, confirmed by the maintainer on 2026-11-19: lead-vendor spend as the primary
  cost metric of quota-scenario claims (total spend a guardrail; from the next quota-scenario preregistration, round 2
  unchanged); the ordinary `ok` receipt false-positive bar as point ≤ 2% and one-sided 95% Clopper-Pearson upper bound
  ≤ 5%; "work does not stop when quota runs out" judged on at least 5 naturally occurring limit events with ≥ 80%
  success (`docs/research/2026-11-17-eval-rule-decisions.md`). Plus a design note: automatic splitting stops at the
  piece, and inside a piece the tool decides (`docs/research/2026-11-17-split-to-pieces.md`). No code or default
  changes.
- Docs: add a 2026-11-21 correction to the round-2 preregistration change log
  (`docs/research/prereg/2026-11-16-round2.md` and `.zh.md`): the frozen `selection-env/pip-list-v3.json` is the pip
  list of the earlier prepare-v3 environment (no pytest, #442) and does not describe the B selection environment; the
  selection used the prepare-v4 environment, whose authority is the frozen `prepare-v4.json` (SHA-256 recorded by both
  selection runs; 905 distributions, pytest 9.1.1). B's development and formal runs use copies of that environment and
  cache, compared with `prepare-v4.json`'s pip list before every start. No frozen file or registered SHA-256 changes;
  written before any round-2 model result (#501).
- Docs: add a 2026-11-20 entry to the round-2 preregistration change log
  (`docs/research/prereg/2026-11-16-round2.md` and `.zh.md`) for the frozen B-group task set (PR #492): SHA-256 of
  `b.json` (for `--tasks-sha256`), of `selection-b.json` and of the manifest; 60 final tasks = 42 upstream + 18
  authored, plus 4 authored development tasks; the 51-repository rerun and why it is equivalent; the one upstream task
  excluded (networkx Leiden) and replaced by an authored one; systematic exclusions and known differences; `PIN` must
  contain #492. Written before any round-2 model result; thresholds, sample sizes (B stays 60) and budget are
  unchanged and no original text is removed (#495).
- Docs (#447, #375): round 2 pre-registration (EN + ZH) gets a change-log entry dated 2026-11-18: group C moves from round 2
  to round 3 (maintainer's decision, written before any model-evaluation result and not made after seeing one; cause: upstream
  selection yields almost no valid tasks, so C's 24 final and 2 development tasks would all be newly authored). C's 4 development
  units leave round 2 (56 in total); the report records C as Unknown (not run: deferred to round 3); round 2's conclusions are
  not extrapolated to long tasks. The entry also records that B's 4 development tasks are expected to be newly authored,
  that `round2_tasks.py select` (collects B, C, B-dev, C-dev) differs from the new reading only if B reaches 60 (switch
  tracked in #449), and that the $450 cumulative cap is unchanged. Short pointers to the entry are added to the file header,
  the "Why" and section 0 tables and sections 1, 2 and 7; original text, thresholds, sample sizes and B's rules are
  unchanged.
- Docs (#458): round 2 pre-registration (EN + ZH) gets a change-log entry dated 2026-11-18 recording the isolation
  conditions of groups A and B (#451/#453, #454/#455), written before any model-evaluation result: B's formal command
  adds `--hide <other local checkouts>`; A's units are by default denied the running checkout, its task data and the
  `--tasks` file, take `--hide`, and are audited (a hit makes the row invalid); run constraints (`--out` outside the
  clone and the person's home/hub, no audit content pattern in the `--out`, `--claude-home` and `--codex-home` path
  names); the audit is a backstop with listed known misses; #456 must be merged before B starts. The A and B command
  lines get a pointer to the entry; command text, thresholds, samples and decision rules are unchanged.
- Docs: add a 2026-11-19 entry to the round-2 preregistration change log
  (`docs/research/prereg/2026-11-16-round2.md` and `.zh.md`) for the group-A isolation supplements: answer files and
  sibling units (#467, PR #471) and shared-home session records (#470, PR #472), caused by the round-1 leak check
  (#468, PR #469). Written before any round-2 model result; the analysis rule for audit hits is unchanged. The A1 and A2
  command notes also point to it; no original text is removed (#475).
- Docs (#375, #415): round 2 pre-registration change log (EN + ZH) gets two entries dated 2026-11-17: the
  task-selection environment fix (#416) and the A-group task-set freeze (#407) with the manifest and task-file
  SHA-256 values. Appended only; text, thresholds, sample sizes and budget are unchanged.
- Docs (#375, #417, #424, #430): round 2 pre-registration change log (EN + ZH) gets two more entries dated 2026-11-17: the
  vendored-copy leakage check (#422, which corrects the earlier "vendored by another package, is not caught" sentence)
  and the second selection round fixes (#425: per-repository 10-minute reading, declared pytest plugins, tag-based
  version stub, Windows limit, B-under-60 consequence). Appended only; text, thresholds, sample sizes and budget are
  unchanged.
- Report: `ccx report --daily [DAY] [--tz local|UTC|+08:00]` (#376) writes one Markdown page for a day of real use to `<hub>/ccx/daily/DAY.md` (or `--out`), from the ledger and run records only (read-only, no CLI, no network, the lead's own session logs are not read). It shows delegations, per agent and per project (folder name only), right / failed / unverified with numerator and denominator, spend (API-equivalent and billed, with how many runs had a price), wall clock, quota events (limit hit, relayed to the other agent; unreadable run.json is unknown, not zero), runs marked wrong or dismissed by hand, and the planned-first-rung match when the ledger has `planned_first_rung`. Evaluation and dismissed runs are left out unless `--include-evals`. Without `--daily`, `ccx report` is unchanged.
- Eval: new read-only `scripts/eval/receipt_fp.py` (#377), standard library only. From result rows (a strength
  directory or a P4 JSONL, optionally with the hub's `ledger.jsonl` for rows that keep only run ids) it counts how
  often a receipt that claims success (`ok`, `ok_self_checked`, `done`, `UNVERIFIED` when a row carries a lead-view
  headline) still fails the hidden test, per receipt type, as failures / n with a one-sided 95% Clopper-Pearson
  upper bound (n = 0 is Unknown, bound 1.0). `--by FIELD` splits further; `--text` prints a table. No evaluation
  behaviour changes.
- Eval: new `scripts/eval/handover_overhead.py` (#378), read-only, standard library only, no CLI or model calls. It splits
  one delegation's cost and wall time into four items (brief, CLI startup, sub-agent work, check and review) from result
  rows, the lead stream (`--artifacts`) and optionally ledger rows (`--ledger`), and prints each item's median and
  share per arm. Items the data cannot give (startup; a separate check/review wall; the first delegation message's
  duration) are `Unknown` with the missing field named, and are left out of the shares. Lead cost per item is
  allocated from the measured `lead_usd` by usage weight and labelled as such. No existing behavior changed.
- `ccx run --dry-run` (#379): shows the rungs a run would try, `planned_first_rung` (routing's pick), `first_rung`
  (where it starts) and `rung_why` (one reason each for vendor, model and effort, from the signals the pick used,
  plus `changes` when the start moved before running); starts nothing, writes no run or ledger row, probes no quota. Real runs record
  `planned_first_rung`, `actual_first_rung` (the first rung that really took the task: capacity, quota and
  missing-model switches do not count) and `rung_why`; the one-line result adds the two rungs only when they
  differ. No default and no pick changed.
- Eval: new read-only `scripts/eval/ledger_replay.py` (#380), standard library only. From a ledger (`--ledger` /
  `--hub`, optionally the hub's `run.json` records and scored result rows joined by label) it reports, per task
  category and first rung, the judged right rate (final and on the first rung) with a Wilson 95% interval and n, the
  mean `ae_usd`, and the calibration of task-routing's `p` / `chain_p` against what happened (gap and Brier score).
  The first rung is read from `actual_first_rung` when a row has it (#379), else `first_rung`, else `rungs[0]`. An
  optional `--rule` (a rung per category) gives that rule's estimated right rate and cost only where the history has
  at least `--min-n` judged runs for that cell; the rest is marked unsupported. Small samples and non-randomized
  history are flagged. Reads only the files named; refuses paths under `eval-codex-home`; no default changes.
- Run records and the ledger keep handover timings (#392), added only: per attempt `started_at`, `first_event_at`
  and `startup_seconds` (CLI process launch to its first stdout line, monotonic clock: process start-up, not the
  first model request); for each attempt's last check `check_started_at` and `check_seconds`, passed checks too
  (before, only a failed one kept `check_seconds`); a recorded review's `started_at`, `ended_at`, `seconds` and
  `background`. Ledger rows add `startup_seconds`, `check_seconds`, `check_timing` and `review_timing`.
  `scripts/eval/handover_overhead.py` uses them for the startup and the check/review wall time (a background review
  that overlaps the check counts once) and subtracts startup from the agent's wall (a summary mixing rows with and
  without startup keeps it in every unit); rows written before stay `Unknown`. `scripts/eval/r5.py` (`phase_wall`)
  and `r5_timeline.py` (`run_parts`) no longer count the final check twice now that it is also on the last attempt
  (also fixes the same double count in old check-baseline records). The check's own `seconds` now come from a
  monotonic clock. Receipts (one line and whole result) and defaults are unchanged.
- Relay (#414): packets now carry `captured_at` and `<packet>.continue-*.json` records carry `started_at`, both UTC ISO 8601 in the fixed form `YYYY-MM-DDTHH:MM:SSZ`, so "continued within N hours of the event" no longer depends on file modification times. Fields are only added; records without them still load, and no command, option or default changed. The format is seconds precision with a trailing `Z`; other places in the repository use `+00:00` or epoch values, and parsers accept all of them.
- Experimental cold-start table for automatic model choice, off by default (`routing.cold_start = false`; with it off
  every pick is byte for byte as before, locked by a regression test). Switched on, it acts only on task-routing's pick
  and only when no candidate vendor has a learned outcome yet (any kind of work counts: the learned counts record no
  kind, so the window is short; judging by kind is #437): the first rung's tier then comes from the new `[cold_start]`
  table in `config/tiers.toml` (per kind of work, difficulty b at most a bound -> tier; provisional, unmeasured
  bounds). The table names tiers, never a vendor; the vendor stays task-routing's pick and escalation climbs that
  vendor's next tiers. A choice the person fixed (`--to`, `--model`, `--tier`, `--provider`, `--effort` with `--model`
  or `--provider`, or a role) is never changed, and `rung_why` gains a `user_fixed` line saying so; `route.cold_start`
  says whether the table applied and why. Dry run and real run start on the same rung (#426).
- `[review] skip_when_clean` (experimental, default `false`, effect Unknown, to be evaluated; #427): when on, a write
  run's automatic independent review is not started if the run is mechanically clean: `--check` passed, not weak, and
  sensitive (failed before the change; needs `[check] sensitivity` warn/escalate), at most `skip_max_files` (3) files
  and `skip_max_lines` (49) changed lines with no binary or long new file, every changed file on a whitelist (source
  files changed or added, test files only new; no delete, rename, config / data / lock / snapshot file, conftest.py,
  testdata/ or __snapshots__/), no edited or added-to pre-existing tests, check basis not self-authored, no open
  questions, reported files matching the diff, no sub-agent commit, not `--review on` / a fix round / `--risk visible`
  or `critical`. Inline tests in source files and adversarial source or new-test changes cannot be judged. The
  receipt says `review.verdict = "skipped"` with `review.skipped` (why); run.json keeps `review_skip.unmet`, the
  ledger row `review_skipped: true`; `ccx ui` shows "skipped (clean)" in a neutral colour. Off: unchanged.
- Config: `[brief] slim = false` (#428, experimental, effect Unknown, off by default). On, a fresh or continued sub-agent
  run's first message moves two builder paragraphs (how to test through the triggering command, what to do for an
  answer-only task) into `guidance.md` in the run's folder, with a line telling it to read that file first, and the Finish
  text is shorter; the rules, `KEEP_TESTS`, the project-context / memory / shared-note lines, permission, acceptance
  command and receipt format stay in the message. ccx's own reviewer and follow-up resumes are unchanged; if the file
  cannot be written the run gets the full text. The run record gets `brief_slim` / `brief_guidance` (only when the switch
  is on). Off, the text is byte for byte as before (`tests/test_brief_slim.py`). Different from `lead.slim_context`
  (#300, the lead's own context) and `[prompt] slim`. No command or option was removed.
- Eval: new read-only `scripts/eval/routing_calibration.py` (#429), standard library only, reusing `ledger_replay.py`
  (same inputs, same outcome rule: a scorable result row's `ok`, else the last non-probable `verify`). By task-size
  signal (`b`, files, minutes, band, coupling, clarity; a missing signal is its own bucket, never guessed) it reports,
  for "self" (`selfrun` samples, outcome = the person's `ok` flag) and "delegated" (ledger runs), the right rate with
  k, n and a Wilson 95% interval, cost, wall time, and per bucket a Newcombe-interval comparison (verdict
  `insufficient` below `--min-n` judged runs per arm). From the ordered buckets it gives a threshold candidate
  (`self_ok_up_to`, `delegate_better_from`; null = Unknown). Eval and real use are separate strata. Reads only the
  files named; refuses paths under `eval-codex-home`; changes no default (`small_self`, `routing.default` untouched).
- `ccx ab done` now writes size signals into its `selfrun` ledger row (#433): `estimate_files`,
  `estimate_minutes`, `band`, `coupling`, `clarity` (the tier plan's and the rubric's values from the `ccx run` that
  drew the sample), plus `route.rubric.{coupling,clarity}`, laid out where `scripts/eval/routing_calibration.py`
  (`signals_of`) reads them, so the do-it-yourself arm is no longer empty on those signals. Fields are added only
  when given or measured; samples opened earlier and runs without signals close as before. No new option, no output
  change beyond the added fields; `ccx ab done <id> --ok 1|0` is as it was.
- Cold-start table (experimental, still off by default) now judges "no history" per kind of work (#437): every
  learned outcome also records its kind (`kind_counts` {kind: {rung: n}} in the routing state and `kind` on the
  outcome; only added, `counts` unchanged). A candidate vendor with only `code` runs is still cold for `read` work.
  A pick fixed with `--tier` / `--model` / `--provider` records its kind from the run's mode. Runs with no recorded kind (state written before #437) count as history for every kind, so an old state file
  behaves as before; an unknown kind of work falls back to the per-vendor check. `route.cold_start` gains `by_kind`
  and its `why` names the kind it was judged by. With the table off every pick is byte for byte unchanged.
- Routing (#440): `ccx doctor --backfill-kinds` rebuilds `kind_counts` of the routing state from old run records
  (`runs/*/run.json`, read only, `route.kind` else the run's mode), so history learned before #437 counts per kind in the
  cold-start check. Adds only, never more per rung than the skill's `counts`, what cannot be placed stays "unknown
  kind", done once (marker `kind_backfill`) under the state lock. No pick changes without the option.
- Eval: `scripts/eval/receipt_fp.py` gets the receipt false-positive bar of decision 2 in
  `docs/research/2026-11-17-eval-rule-decisions.md` (#411, confirmed 2026-11-19). Each receipt type now carries a
  `verdict`: Pass when the point estimate is <= 2% and the one-sided 95% Clopper-Pearson upper bound is <= 5%, Fail
  when the point estimate is > 2%, otherwise Unknown (too few receipts, or n = 0), plus `bar`
  (`point_max`, `upper95_max`) next to the existing `failures` and `n`. `--text` adds a verdict column. The smallest
  passing samples 0/59, 1/93, 2/124 and 4/200 are test cases. `all_claims` stays descriptive, and the existing
  fields (`below_2pct`, `status`, `upper95`) keep their meaning. Fixes #478.
- Evaluation: `scripts/eval/strength_retest.py` can run round 2's group A on frozen new tasks (#345). `plan` / `execute
  context|memory` take `--tasks FILE --tasks-sha256 HEX` (a JSON task file, refused when its SHA-256 differs from the
  preregistered value; checked again right before `--run`), `--agents codex,dsh,claude` (Claude: `haiku` low),
  `--claude-home DIR` (a dedicated logged-in Claude home, checked by existence of `.credentials.json` only; Claude units
  use it as `CLAUDE_CONFIG_DIR` and get a unique synthetic lead session there) and `--on-invalid stop|continue`
  (default `continue` with `--tasks`: errored, receipt-error and unknown-cost units are recorded as `invalid` and the
  group goes on; a sub-agent's own timeout/cap with a known cost is a valid row with `ok` false and `hidden_ok` kept;
  it stops on the budget, a unit over its reservation, Ctrl-C, the 4th unknown-cost unit or a receipt of kind
  auth/quota). `--claude-home` must not overlap your own homes, hub or checkout, nor hold CLAUDE.md / agents / skills /
  commands. Claude units deny WebFetch/WebSearch (merged into any given settings); `--tasks` Codex units run with
  `[subagent] codex_lean_tools` in the unit hub (`-c web_search="disabled"`, also no image generation / goals; listed
  in the plan's `subagent_tools`). With `--tasks` the unit budget is at most $0.15 and the
  total cap is min($10, units × $0.15). `unified_summary.py strength --subset neutral` added; a row's own `neutral`
  flag decides its subset. Without the new flags plans and runs are unchanged (fingerprint test).
- Eval: `scripts/eval/unified_summary.py` gains the round-2 statistics (#347), standard library only. `p4 --paired`
  adds a task-level block per subset: correctness difference with the one-sided 95% Tango (1998) score lower bound,
  per-task cost geometric-mean ratio with a one-sided 95% upper bound (paired t on log ratios), total-cost ratio,
  Claude's own spend (lead plus Claude-side ledger entries) with the same ratios, median-wall and per-task wall
  ratios, cap hits, observed first rungs checked against `--expected-first-rung`, strata by source and repository,
  and an all-rows secondary analysis charging unknown costs at `--reserve-usd`. New `holm` subcommand (Unknown
  counts as p = 1); strength pairs add `effect_rate = (b - c) / n_pairs`. Existing fields and outputs are unchanged
  (round-1 G1–G4 summaries recompute identically).
- Evaluation: `scripts/eval/round2_tasks.py` (#348) selects and checks round 2's new tasks before any run, following
  the round 2 pre-registration: a mechanical repository list from a top-pypi snapshot (GitHub source, permissive
  license, not used before), upstream commits on or after 2026-07-01 for B (first 60, at most 6 per repository) and
  C (next 24 of at least 150 lines or 5 files, at most 4 per repository) whose parent suite passes and whose hidden
  tests fail on the parent and pass on the commit, every exclusion with its reason; authored-task validation (hidden
  fails on start, passes on reference, existing suite passes); brief checks (hidden-assert literals found in the
  brief, trace table coverage); a leakage scan of ids, repository + commit and normalized briefs (ratio >= 0.6
  flagged, > 0.4 listed) against everything under `scripts/eval/` and `docs/research/data/`; an `--ext-python` check
  that no task's own package released at or after its commit is installed; dependency preparation that installs
  wheels except the package itself; and a SHA-256 manifest with LF-normalized text. Never calls a model.
  `long_candidates.history` and a `timeout` on `long_environment.baseline` are factored out for it; existing callers
  behave as before.
- Evaluation: `round2_tasks.py` follow-up from the independent review of #356: commits that change test support files
  (conftest, helpers, data) or delete/rename a test are excluded with that reason; `prepare` installs no kept
  package (not only the task's own), so `env-check` cannot fail through another repository's dependencies; src-layout
  repositories get `src/` on `PYTHONPATH` during round 2 validation only (P4/P5 unchanged); `repos`/`select` leave
  their own outputs out of the earlier-task corpus; the brief corpus also reads long `prompt`/`task`/`instruction`
  text; literals outside asserts are listed for review; the manifest skips `.git` and `__pycache__`.
- Fixed (#349): a `--base upstream` worktree run merged back with `ccx autonomy merge` counted the upstream's new
  commits as its own lines/files (the merge-base with a trailing local branch is the local tip), and `--apply` /
  `ccx q accept` merged those commits in too, an implicit pull. The count now starts from the run's `base_sha`
  (or that of the run it resumed), and both commands refuse while the local branch lacks that commit:
  `<branch> is missing N commit(s) that this run started from ... pull first` (a diverged branch is told to bring
  the upstream in with `git pull --rebase` or `git pull`). A resume chain that breaks (record missing or unreadable,
  a loop, over 20 resumes) is refused with `cannot tell where this run started` instead of falling back to the
  merge-base. `--base head` (the default) is unchanged.
- The one-line lead view (`output.lead = line`) now keeps a compact `commit_state` for a clean `--worktree` run
  (state, next, any note, the first 5 files plus a count) and adds "N files uncommitted, see commit_state.next" to
  the recap, so a run with a passing `--check` no longer hides that its work is uncommitted (#350).
- Docs: the agent-delegate skill (`SKILL.md`, `README.zh.md`) now says `--worktree` / `ccx q run` start from the local
  HEAD by default, and from `@{upstream}` with `base = "upstream"` / `--base upstream` (push the test first or use
  `--base head`); the `base` result field is described the same way. The sensitivity note says the clean tree is
  the one the dispatch runs in (the new worktree for `--worktree`). Fixes #351.
- Evaluation: `long_environment.py` `baseline()` and `hidden()` run pytest through `common.run_tree` (#359): a
  timeout now ends pytest and everything it started, not only the shell (baseline no longer goes through a shell;
  same `PYTHON -m pytest -q -o addopts=` command and recorded fields). `hidden()` takes `timeout` (default 180, as
  before).
- Evaluation clean-up on Windows: closing a unit's Job Object now waits (up to 10 s) on a handle to each of its
  processes until it has really exited, and `after_unit` reports as unkilled exactly those still running; before,
  it slept a fixed 0.5 s and re-listed processes, which under load could miss a still-exiting process or mistake a
  reused pid. The grandchild test checks by handle, not pid. (#362)
- Evaluation: round-2 B/C runs put `src/` before the root on `PYTHONPATH` for a task selected with `src_layout`
  (#365), as `round2_tasks.py` validated it: `p4_long_session.py` sets it per task for the lead, its sub-agents and
  the acceptance check (and says so in the lead prompt), and `long_environment.validate_task` (the
  `--validate-native` pre-check) reads the task's `src_layout`. Other tasks keep the root only and an unchanged
  prompt; hidden-test scoring is #367.
- p4 evaluation: hidden-test scoring puts `src/` before the repository root on `PYTHONPATH` for tasks whose frozen
  selection says `src_layout: true`, matching round-2 task validation (#364); other tasks keep the root only. A
  round-2 dry run prints `src_layout_tasks` (#367).
- `scripts/eval/unified_summary.py p4` now prints the `dispatch` block (escalation rate, first-rung and escalation
  spend, status, stop_reason) for round 2's `ccxcheapfirst2` arm as well, as pre-registration section 4 asks for
  group B; that arm's stop_reason has no escalation-rate stop (it runs with `--max-escalation-rate none`).
  `ccxcheapfirst` output is unchanged (#370).
- Evaluation (#371): `scripts/eval/round2_tasks.py select` no longer stops once B has 60 and C has 24 tasks; it
  walks on in the same order and picks the round-2 development tasks the pre-registration asks for: the next 4
  B-size commits for B, then the next 2 C-size commits for C, under the same hidden-test rule and the same
  repository caps (a group's development tasks count toward that group's cap). They go into a separate `dev`
  field (`{"B": [...], "C": [...]}`, each task, check and exclusion of that phase marked `"dev": true`) with
  `dev_shortfall`, so the selection JSON
  and its manifest freeze them with the final tasks; the final B and C lists are unchanged. The command prints the
  development counts and, when commits run out, how many development tasks to author; that shortfall does not
  change the exit code. `env-check` and `leak` now cover the development tasks too.
- Fixed (#373): `scripts/eval/common.map_stopping` could leave the run hanging after Ctrl+C. Its wait loop polled with
  `concurrent.futures.wait`, which takes each future's lock; a Ctrl+C landing while the main thread held that lock left
  it held for good, the worker finishing that future blocked in `set_result`, and the executor's `shutdown(wait=True)`
  (the `with` block's exit, the interpreter's exit) never returned. Each item now marks itself ended in the worker and
  the loop waits in `time.sleep`, holding no lock while it waits; submitting is inside the `try`, so a Ctrl+C while
  submitting also drops the queue and calls `stop_running()`. This is what held
  `test_map_stopping_gets_ctrl_c_while_workers_run` for hours (once locally, the Windows 3.11 job of PR #372's first
  CI run and the Windows 3.12 job of main's run 43945032561). The test now bounds the executor's shutdown (a stuck
  worker fails it with every thread's stack), and a new test sends Ctrl+C at random moments of the wait loop (a
  probabilistic check: the old loop failed it in some runs on Windows, the new one passed every run, also under full
  CPU load).
- CI: the test job has `timeout-minutes: 90` (it had GitHub's 6-hour default) and runs pytest with
  `-o faulthandler_timeout=600`, so a test running over 10 minutes prints every thread's stack into the log.
- Fixed (#374): `ccx autonomy merge` (and the L2 auto-merge after a run) named a resumed run's branch
  `ccx/<its own run_id>`, but a resume works in the first run's worktree, whose branch is `ccx/<first run_id>`:
  the dry run found nothing to count and `--apply` failed, for `--base head` and `--base upstream` runs alike. The
  branch is now the one the worktree has checked out, accepted only when it is `ccx/<id>` of the run or of a run up
  its resume chain; a worktree that is detached or was moved to another branch is refused (`the worktree is on X,
  not ccx/<id> ...`) instead of committing to one branch and merging another. Runs that were never resumed merge as
  before.
- Fixed (#384): `ccx q accept` merged the branch name the queue noted when a piece's run ended. A detached worktree
  was noted as the literal `HEAD`, so accept merged `HEAD` into the project itself ("Already up to date") and
  marked the piece accepted with nothing landed; a worktree moved to another branch got its edits committed there
  while the old branch was merged; a resumed piece with no noted branch tried `ccx/<its own run_id>`, which does not
  exist. Accept now uses the same check as `ccx autonomy merge` (#374, `autonomy.run_branch`): it merges the branch
  the worktree has checked out, only when that is `ccx/<id>` of the piece's run or of a run up its resume chain,
  and refuses a detached or moved worktree with the reason and what to do (switch it back with
  `git -C <worktree> switch ccx/<id>` and accept again, or merge by hand and `ccx q done <id> --ok 1`); a worktree
  that moves between those checks and the merge is refused too, with what waits on it. A piece noted as `HEAD` is no longer taken for already
  landed. Pieces on their own run's branch (`--base head` or upstream) land as before.
- Evaluation: `scripts/eval/long_check.py` `check_tree()` now runs pytest through `common.run_tree`, so a timeout ends the whole process tree, not only the direct child (#391). New `timeout` parameter (default 120 s, unchanged). `run_tree` reads text, so on Windows CRLF in pytest's output becomes LF: the `raw` record's `sha256` and `bytes` change for output that contains CRLF, and the raw file written to disk is LF instead of CRLF. Records written earlier are not touched. The timeout tests of #359 and #391 share `tests/_hang_tree.py`.
- Eval clean room (#396): on Windows `preflight.kill()` no longer sleeps a fixed 0.5 s and then looks the pid up with
  `tasklist` (TerminateProcess is asynchronous and a pid can be reused, so a slow-exiting or reused-pid process was
  reported in `unkilled`). It opens a SYNCHRONIZE handle before `taskkill` and waits on it for up to 10 s, sharing the
  wait helper with `Job.close()` (#362); a process `OpenProcess` cannot open is checked by pid (only error 87 means
  gone), and all handles are closed in a `finally`. POSIX behaviour and the callers' use of `unkilled` are unchanged.
  All handles are opened before the first `taskkill`, so a child that dies with its parent cannot have its pid
  reused and hit by a later kill. Timing: normally faster than the old 0.5 s sleep; a process that really cannot be
  killed costs up to 10 s per call (about 20 s at worst in `after_unit`).
- Evaluation (#397): `scripts/eval/round2_tasks.py repos` no longer takes a funding link
  (`github.com/sponsors/<user>`, and other known GitHub paths that are not an owner) as a package's source
  repository; it uses the next real repository link. A repository shared by several packages is kept once, at its
  best rank (identity: `owner/name` case-folded, so same-named repositories of different owners stay separate);
  later rows are excluded with "same repository as rank N (project)". `select` also walks a repository only once
  if an older list names it twice, so the same commit can no longer be accepted twice. This changes the round-2
  B/C repository list and order: on the 2026-11-01 snapshot (top 300) 15 high-ranked packages (attrs, starlette,
  uvicorn, jsonschema, referencing, structlog, virtualenv, authlib, pydantic-settings, hatchling, watchfiles,
  griffe, ...) now point to their real repositories, 13 duplicate rows are dropped and one package whose only
  GitHub link was a sponsor page has no source any more (kept 264 -> 250). No task set
  had been frozen from the old list. The `--ext-cache` key is still the repository name only (#400).
- eval round 2: the clone cache key of a repository is now `owner/name` (case-folded, file-name safe) instead of the
  bare name, so `a/utils` and `b/utils` get separate `--ext-cache` folders (`a__utils.git`, `b__utils.git`) (#400).
  `repo_list` writes `repo` as `owner/name`, and a task id uses the safe key (`r2-a__utils-<sha>`); plain names of
  frozen tasks (`polyglot`, `boltons`) keep their folder. Old and new formats differ (`boltons` vs `mahmoud/boltons`,
  ids with and without the owner), so do not mix an old repos list or cache with the new code: an owner/name
  repository never falls back to an old bare-name clone, and a cache made earlier has to be prepared again (the
  error of `fetch` says so). `cache_key` rejects malformed input (`/utils`, `a/`, `host/o/n`); `holdout_check`
  compares repositories by name (`ext_repo.repo_name`), so `boltons` and `mahmoud/boltons` count as one.
- `ccx q accept` / `ccx q ls`: whether a worktree piece is already in the checked-out branch now looks at the commit
  its worktree has checked out (and at its run's branch when that exists), not only at `ccx/<run>`: a resumed piece
  merged by hand no longer shows up as ready again, and new commits on a detached worktree are no longer taken for
  landed. When the run's branch cannot be named and the worktree is off `ccx/*`, it still reads as not landed.
  Uncommitted changes are not looked at (squash and cherry-pick merges: see #413); with the worktree gone, the old
  fallback stays (#402).
- `ccx q accept` / `ccx q ls`: a worktree piece whose work was landed by squash, cherry-pick or rebase (new commits,
  so not an ancestor) now counts as already in the checked-out branch, so it no longer shows up as ready again or
  gets an empty `merge --no-ff`. A branch that is not an ancestor counts when merging it would change nothing
  (`git merge-tree --write-tree`, git 2.38+); only when that merge conflicts, or with an older git, it counts when
  every one of its commits has an equal patch there (`git cherry`). A piece only part of whose commits landed, or
  whose landing was reverted, still reads as not landed; so does a squash whose files changed again so that the merge
  conflicts (the conservative side). With a git older than 2.38 a squash is not seen (#413).
- Evaluation (#415): the round-2 task tools give upstream candidates the environment their suites need, so a parent
  baseline no longer fails only because of how `--ext-python` was filled. `round2_tasks.py prepare` (new
  `--pypi-meta`, required when kept packages are needed as dependencies) installs a kept package that another
  repository needs, and pytest, at its highest final release first uploaded before the selection date limit
  (2026-07-01), with its kept dependencies pinned the same way, never at the latest release; it also downloads the
  requirements of each repository's `[dependency-groups]` test/tests/testing/dev at the clone's HEAD, retries a
  failed install file by file, and writes the final `pip list` into its output (now `{"rule", "repos", "pins",
  "pip_list"}`; the command fails when `pip list` cannot be read). Because release dates alone do not prove a release
  lacks a change, `select` compares each commit with the installed copy of the task's own package: lines it adds to
  code files (30+ characters stripped, not comments, found nowhere in the parent's code files) that appear in the
  installed files exclude it at 2 hits or when all of them hit; an installed package that cannot be compared is
  excluded as unknown (the rule is in the selection's `rule.installed_overlap`, exclusions carry the installed version
  and examples). `select --prepare-json` records prepare's SHA-256 and the `--ext-python` version. `select` records on each task the install-time version files its parent's `pyproject.toml` declares
  (setuptools-scm `version_file` / `write_to`, hatch vcs hook `version-file`; relative paths inside the tree only)
  and does not contain (`stubs`, written with `ext_repo.VERSION_STUB`) and `pythonutf8: true`; `authored` checks
  also run with `PYTHONUTF8=1`. Validation (`long_environment`) and the P4 run (`p4_long_session`: start repository,
  the lead's per-task environment, hidden-test scoring) honor both; a task without `pythonutf8` gets the episode's
  inherited value back, so nothing carries over to the next task. The selection rules themselves are unchanged.
- Evaluation (#417): the round-2 task tools now see copies of a kept package that pip, setuptools and other
  installed packages vendor in `--ext-python` (`_vendor`, `vendor`, `_vendored`, `vendored` folders under
  site-packages, the user site when enabled and ensurepip's bundled wheels, and inside `.whl` files there such as
  virtualenv's embedded pip/setuptools wheels; a wheel's own top-level packages count too). Each top-level package or
  module in such a folder is one copy, named by its folder and by the distributions `*.dist-info` `top_level.txt`
  maps to it; its version comes from `vendor.txt`, `METADATA` or `__version__`. A copy belongs to a task when one of
  its names is the task's project or a top-level package of the parent's tree (root or `src/`). `select`'s
  installed-overlap check compares each commit's new lines with the installed package's files together with these
  copies, also when the package itself is not installed; a copy with an unreadable file makes the commit unknown; an
  excluded commit records the copies (`vendored`) and the rule is in `rule.installed_overlap`. Scan errors that belong
  to no copy (a folder that cannot be listed, a wheel that cannot be read, including `zlib.error`) are cached with
  the scan, never stop or empty the selection, and are listed once in `vendored_scan_errors`. `env-check` (new
  optional `--ext-cache`) lists each task's vendored copies with their release date (`after_commit`,
  `release_unknown`) and `vendored_scan`; the copies do not change `ok`, a failed or incomplete scan does. Read only:
  nothing in the environment is changed.
- Evaluation (#424): `scripts/eval/round2_tasks.py select` reads the 10-minute suite limit as a repository condition:
  the round-2 pre-registration lists it among the repository conditions but says "on the parent", so it is
  ambiguous; until now each candidate was judged on its own, now the repository's other candidates are excluded
  after its first candidate whose parent's full suite times out (tasks already taken from it stay). Side effect: a
  repository whose suite runs close to 10 minutes can lose its other candidates to one slow run. Each task also
  records `pytest_plugins`, the pytest plugin modules its parent declares (the `--ext-python` pytest11 entry points
  of distributions named in pyproject dependencies, test/tests/testing/dev extras and dependency groups, setup.cfg
  and requirements files, plus extras the project asks of itself such as `pkg[cov]` or `-e .[test]`; not the task's
  own distribution; never pytest-randomly, pytest-random-order, pytest-enabler, pytest-rerunfailures, pytest-retry,
  flaky or pytest-ignore-flaky), plus the project's own pytest11 entry points, and, when it has version stubs,
  `stub_version`, the leading version of the nearest parent tag that starts with one (else 0.0). Validation
  (`long_environment`), the P4 run (lead environment, reset per task) and scoring load those plugins through
  `PYTEST_PLUGINS` with autoload still off, and write stubs reporting that version (`ext_repo.version_stub`). The
  selection lists each selected task's plugins (`pytest_plugins_loaded`) and the repositories over the time limit;
  setup.py, poetry, hatch envs, pdm and tox are not read (written in the selection's rules).
- Evaluation (#442): `scripts/eval/round2_tasks.py prepare` no longer reports a pinned kept dependency as installed
  when its download produced no file of the package (it now says `installed: false` with the reason; a pin installed
  from files an earlier run left after a failed download carries a warning). A run where pytest's pin download failed
  had shown pytest as installed, and every candidate's baseline then failed with "No module named pytest"; that
  round-2 B/C selection is void, and prepare and select must be run again. The output gains `runner_missing`, decided
  by actually importing pytest in `--ext-python` (pip list is only the record); `prepare` exits 1 when it is not
  empty, and `select` checks the import before it starts. The command also prints how many project downloads,
  dependency-group requirements and installs failed. pip itself is never pinned or reinstalled (`NEVER_PIN`).
- p4 evaluation: `--hide PATH` (repeatable) adds another folder, e.g. the everyday development checkout when the run
  uses an independent clone, to every unit's forbidden list (Claude Read/Edit deny rules and the tool-call audit), in
  both spellings when a link makes them differ. With `--hide` the audit also flags any mention of the `round2_a` /
  `round2_bc` task folders and a hidden folder's parent folders named on their own. Missing paths, this checkout and
  paths holding the work folder, this checkout or `--ext-python` are refused. A round-2 dry run, or any dry run with
  `--hide`, prints an `isolation` field with the `--hide` paths, every denied folder and the extra audit regexes.
  Without `--hide` units are isolated and audited as before (#451).
- Fix: `scripts/eval/round2_tasks.py` `check_authored` now also runs the whole suite on the reference tree (existing tests, with a hidden file of the same name replacing the existing one, plus the hidden tests); a reference that passes the hidden tests but breaks an existing one is invalid and the failing test names are reported. New result fields `reference_full` and `reference_failed`; old fields are kept (#452).
- strength evaluation (`strength_retest.py` / `strength_runner.py`): every unit is now denied the checkout the run
  starts from, its `scripts/eval/` and `docs/research/data/`, the `--tasks` file, the person's homes and hub, and each
  new `--hide PATH` (repeatable; resolved, de-duplicated, a checkout's other git worktrees included, a missing path or
  one holding the units' Python refused), in every spelling (as given, resolved, 8.3 short name). Claude units get
  Read/Edit deny rules; Codex units cannot be confined and are audited. Each unit's tool calls are audited
  (`path_audit`, a best-effort backstop to the deny rules, with the unit's own folder and homes masked: forbidden
  paths, content patterns such as `round2_a`, a relative `..` path or `cd` landing outside the unit judged from the
  run's working folder, a `cd` or search on a forbidden path's parent); a hit makes the row invalid or stops the
  default group. `--out` inside a denied folder or the person's homes/hub, and an `--out` or logged-in home named like a
  content pattern, are refused. Dry runs with `--tasks` or `--hide` print an `isolation` field. Default behaviour
  changed: before, units could read the round-2 A tasks' generators and hidden tests (#454).
- p4 evaluation clean room (#456): on Windows `canon()` no longer reads a single-letter directory after a drive as
  Git Bash's drive form (`D:/a/x` became `d:a:/x` while `/d/a/x` became `d:/a/x`), so `path_hits` now matches a
  forbidden path under `D:/a/...` in either spelling; a URL such as `http://a/b` is left alone too. Behaviour off
  Windows is unchanged.
- Fix a flaky test: `test_context_share::test_claude_events_and_summary` failed within an hour of midnight, because
  its events were built relative to the real clock and the summary then added a date prefix. The test now pins the
  clock, and a new test covers the just-after-midnight case. No product code changed.
- Internal: `scripts/eval/strength_runner.py` drops its `canon()` wrapper and `_DRIVE_MANGLED` (a workaround for the
  `D:/a/x` -> `d:a:/x` bug in `preflight.canon`, fixed in #460); call sites use `PF.canon` directly. The one
  difference: the literal text `d:a:/x` is no longer rewritten to `d:/a/x` (not a real Windows/Git Bash spelling);
  a test pins it (Fixes #461).
- Test only: `test_at_start_never_creates_or_updates_the_codex_cache` no longer depends on the clock; the `codex()` helper gives each rewrite of the session file its own mtime. No product change. Fixes #464.
- relay: each `<packet>.continue-*.json` record now also carries `ended_at` (UTC, same format as `started_at`) whenever a final state is written (exited / no_changes / changes_unknown / quota states / interrupted); a still-running record has none. Fields are only added. `ccx report --daily --quota-events` uses `ended_at` as the continuation end and falls back to the file modification time only for older records without it; this supersedes the "continue record mtime is its end" deviation in `changes/482.decision.md` for new records. (#483)
- relay：每个 `<packet>.continue-*.json` 记录在写入最终状态时（exited / no_changes / changes_unknown / 额度相关状态 / interrupted）同时写 `ended_at`（UTC，格式同 `started_at`）；还在运行的记录没有。只加字段不改旧字段。`ccx report --daily --quota-events` 优先用 `ended_at` 作接续结束时间，只有没有该字段的旧记录才退回文件修改时间；对新记录，这取代了 `changes/482.decision.md` 里“接续结束时间用修改时间”的偏离。（#483）
- Fix (#487): `relay continue --launch` records no longer stay `running` when relay's post-child steps (quota-signal parsing, handoff capture, snapshot) raise. The record is finalized as `state=postprocess_error` with a short `error` and `ended_at` (child `exit_code` kept) and the exception is re-raised. The daily quota page judges such a continuation `unknown` (work completion not determinable) rather than failure. Docs: `docs/relay.md`, `docs/relay.zh.md`. No command or option removed.
- Evaluation (#491): the assertion count of `scripts/eval/round2_tasks.py` (`assertions`, used by the brief
  check and the trace table) now also counts `eq_()`/`ne_()`/`ok_()` style helpers, `expect_warnings()`,
  `expect_deprecated()`, `expect_raises*()`, `pytest.deprecated_call()` and the other `with` context managers of
  that kind (`raises`, `warns` were already counted). The bare helpers `in_()`/`is_()`/`is_not()` count only as
  plain function calls, because `column.in_(...)` is a SQLAlchemy operator, not a check. Ordinary `assert`
  statements and every name starting with `assert` (`self.assert*`, `assert_*`, `x.assert_()`) count as before;
  the new rule only adds, so counts can rise and never fall, and ids of existing checks can shift for files
  that use the new forms. Frozen task sets keep their hand-completed trace tables.
- Pre-register the round 2 evaluation (design only, not run; running needs the user's budget approval and a new
  cumulative cap): new, harder, frozen tasks with leakage checks; one run per task with the task as the unit of
  analysis; 48 / 48 / 60 / 24 tasks from a power analysis and budget. Each group's CLI follows the question it answers:
  A shared context and memory on a same-vendor (Claude Haiku) sub-agent plus a Codex replication (two Holm families),
  B cheap-first v2 within one vendor (`--child-agent claude`, `sensitivity = escalate` + #326 prompt) vs self as
  correctness non-inferiority plus cost and wall bounds that must also hold on all rows and on a
  repository-cluster bootstrap, C long tasks to a cross-vendor (Codex) sub-agent, diagnostic.
  Lead-vendor spend is a secondary metric; conclusions are for a Claude lead only; the default first rung must come
  from the dry-run and match the ledgers.
  Remaining script work is tracked in #345, #347, #367 and #371 (`docs/research/prereg/2026-11-16-round2.md`).
- Docs: round-2 pre-registration change log records the development-unit cost check (A groups, B first and second run,
  #509/#510 fixes, $13.2 development bound usage) and the #511 finding that A-group `--check` is a scaffold default;
  `docs/research/strength-tools.md` (and `.zh.md`) gains a section on reading A-group `check_broken`. No frozen
  threshold, sample, task or SHA-256 changes.
- Docs (#375): round 2 pre-registration change log (EN + ZH) gets the formal-group PIN entry
  (`f72eeff2be83a5cf1e9abb9d47f65a492a65aef1` for A1, A2, A1x, A2x and B), with the diff against the development-check
  versions (A's code unchanged, `preflight.prepare()` not called by A; B only #514 and #515, labels not cost), the answer that the development check need
  not be redone, and the 2026-11-25 user approval of group B's `--budget 34.5 --max-operational-usd 36`. Appended
  only; thresholds, samples, task files, budgets and registered SHAs are unchanged.
- Relay (#523): the session-start hook (`ccx mem delta`, both tools) adds one plain-text line when the workspace has an
  unfinished relay packet from the other tool (no `continue-*` record yet): packet id, one-line goal, the
  `ccx relay continue` command and a reminder to confirm the old session is stopped. Read-only; nothing is launched.
  Off with `relay.enabled` (default false): then, and with no packet, the hook prints nothing extra. Checked against
  the hooks docs (Claude Code 2.1.316, codex-cli 0.164.0); fake-CLI tests only, no real-run recording yet.
- Evaluation (#375, B part): 8 final authored B tasks on the `cronlite` starting library, `r2b-cronlite-1` ... `-8`
  (`source: "authored"`, author model Opus 5.5), in `scripts/eval/round2_bc/cronlite/tasks/`: job tags and pausing
  kept by the store; `L` for the last day of the month; time windows that honor blackout calendars with a deferral
  limit; flapping alerts and stricter, calendar-aware missed runs; UTC calendar export and an `ical` command; a
  registry `check` command with a `retry-overlap` warning; day/weekday full lists following the either rule; load
  estimates following each job's overlap policy. The starting tree is unchanged and the development task SHAs stay
  as frozen. Checks in `docs/research/data/round2-bc/b-formal-cronlite-{build,check,native,leak}.json`: two builds
  give the same SHAs; `build.py check` 8/8 valid (hidden tests fail on start, pass on the reference, the whole suite
  passes on the reference); P4-native validation 8/8; leak/similarity clean (highest ratio 0.30). The tasks are not
  merged into a final task file yet. No model was called.
- Round 2 B: 10 final authored tasks on the tabula library (`r2b-tabula-1` … `r2b-tabula-10`, `source: "authored"`,
  author model Opus 5.5), each a reference change plus hidden tests under `scripts/eval/round2_bc/tabula/tasks/`:
  query `in` / `not in` / `between`; joins with differently named keys, `validate` and `indicator`; comment lines in
  the reader and writer; most-common-value and nearest-rank percentile aggregates, `dropna`, `top_n`; strict diff
  types, tolerances, ignored columns and a render limit; largest-remainder rounded shares (`stats.apportion`, used by
  `share` and `pivot(normalize=)`); a `date` column kind across schemas, inference and JSON Lines; flattened /
  nested records; backward fill, interpolation and a per-run limit; nonnumeric quoting as a typed round trip between
  writer and reader. Every task is 70–101 implementation lines; builds are byte-identical, `build.py check` and the
  native P4 check pass 10/10, and the leak check (including the 43 upstream B briefs) is clean (highest ratio
  0.34). Check outputs in `docs/research/data/round2-bc/b-formal-tabula-*.json`. The tabula starting tree and the
  development tasks are unchanged. Refs #375.
- Evaluation (#375): round-2 B authored tasks, stage 0 and 1. `scripts/eval/round2_bc/build.py` builds one bare git
  repository per authored library (`round2-authored/<lib>`) deterministically (fixed author, committer and dates,
  no system or user git configuration, text normalized to LF, so the commit SHAs are the same on every machine): the
  starting tree, then one commit per task on top of it; `build --dev-out` writes the frozen development task file
  byte for byte, and `check` exports each task in the `round2_tasks.py authored` layout and runs that check. Two
  standard-library-only starting libraries of about 1500 source lines each (`tabula`, delimited text tables: reading,
  writing, kinds, queries, joins, grouping, statistics, validation, diffs; `cronlite`, cron schedules: parsing,
  next runs, a job registry, descriptions, phrases, blackout days, windows, offsets, overlap, run history, alerts,
  load, lint, storage, iCalendar, a CLI) with their own test suites, and the four B development tasks, frozen in
  `docs/research/data/round2-bc/b-dev.json` with their check, native validation and leak reports. C is moved to
  round 3 (maintainer, 2026-11-18).
- Evaluation (#375): the round-2 B task set is frozen in `docs/research/data/round2-bc/b.json`: 42 upstream tasks
  (pre-registration section 2, B) and 18 authored ones (`r2b-tabula-1..10`, `r2b-cronlite-1..8`), each with its
  `source`, plus the four authored development tasks. `selection-b.json` merges the full upstream select of
  2026-11-18 with its resume over the 51 repositories whose `git log` failed transiently (resume scripts included,
  replayed candidates listed); one upstream task (networkx Leiden) is marked excluded because its hidden assertions
  compare partitions from fixed seeds that no brief can cover. `b-upstream-briefs.json` and `b-trace.json` hold the
  upstream briefs and their per-assertion traces; `b-check.json`, `b-leak.json`, `b-env.json` and
  `b-manifest.json` are the authored check, leak check, environment check and SHA-256 list; `selection-env/` keeps
  the top-pypi snapshot, repository list, prepare output and pip list the selection used.
  `scripts/eval/round2_bc/freeze.py` regenerates the merged selection and the task file. `round2_tasks.py leak` now
  records the files it left out of the corpus (`excluded_from_corpus`).

## 0.7.0 — 2026-11-16 (receipts that say what was verified, safer defaults, opt-in experiments)
- Keep baseline entrypoint provenance when CPython 3.13 removes `__main__.__file__` before exit callbacks,
  using the retained file loader; source-tree entrypoints still yield Unknown.
  See CPython's [`_PyRun_SimpleFile`](https://github.com/python/cpython/blob/3.13/Python/pythonrun.c).
- Normalize the frozen eligibility source to UTF-8/LF before hashing so Windows and Linux checkouts agree.
  Refresh only that fingerprint in the second-split manifest; exercises, ordering, thresholds, commands and options are unchanged.
- Docs: the relay "one-minute desktop check" no longer asks for `/hooks` in a desktop Code session (the tab does not
  support it); it now says to run `/hooks` in a terminal `claude` or read `hooks.StopFailure` in
  `~/.claude/settings.json`, and records the 2026-11-10 simulated-event result. No code or default changed (#318).
- `scripts/eval/strength_retest.py execute` takes `--codex-home DIR`, a Codex home you logged in to yourself; Codex
  units use it as `CODEX_HOME` instead of a fresh empty folder (every Codex unit got 401). A run with Codex units and
  no usable `--codex-home` stops before the first unit; the folder is checked like `p4_long_session.py`'s (#320).
- Strength runs stop the group when a unit's ccx receipt has `status: "error"` (e.g. `kind: auth`), not only on a
  Python exception; `scripts/eval/unified_summary.py` counts such rows as invalid (Unknown) instead of a task failure,
  and says so in its valid definition. P4 rows have no top-level status and are judged as before (#321).
- `--worktree` write runs: sub-agents are told not to commit "even if the task says to" and to leave their changes
  uncommitted (first prompt and same-session continue). Codex's workspace-write sandbox cannot write a worktree's git
  directory (`index.lock` refused), so a brief asking it to commit used to end with a dirty worktree and a sub-agent
  asking the lead to commit (#334). The receipt now has `commit_state`, as the run left the worktree: `state`
  (uncommitted / committed), the uncommitted `files` (up to 20, then `more`; `.ccx/` left out) and `next` (the
  `git -C` lines to commit them); `note` flags a sub-agent that committed anyway. Not named `commit`: batch lanes put
  the sha of ccx's own per-piece commit there, and drop `commit_state` once they committed. Codex's sandbox is not
  widened (no `--add-dir`, no `writable_roots`). Kept: every command and option; `ccx q` / batch lanes still commit
  each worktree piece themselves and `ccx autonomy merge` still commits before merging (`tests/test_merge.py`
  unchanged and passing).
- Add experimental `routing.default = auto | self_first` (default `auto`): prefer self unless lead quota is
  tight, context is large, delegation is explicitly assigned, or independent parallel work is declared.
  Preserve existing policies, commands, options and verdicts; expose condition evidence in routing receipts.
  Fixed-model role assignments qualify explicitly; internal sizing overrides do not report a user `--force`.
  Use a separate `--independent-parts` signal for task parallelism; keep `--parallel` for child sub-agents.
  Expose missing quota windows and reuse context only from explicit input or lead-session readings.
  Recognize user force only through a positive CLI marker; queue pieces report explicit requests from queue.
  Audit all five internal routing force sites and cover each without misreporting a user override.
- Add experimental `[check] baseline = "on_fail"` (default `"off"`): compare complete failing case lists against a
  clean dispatch-time Git checkout with saved original file bytes (including LF/CRLF), stop check repair/escalation
  for baseline-only failures, and restrict repair
  prompts to new cases. Unknown comparisons keep existing behavior; no commands, options or default verdicts removed.
- Retain bounded stdout/stderr paths for every acceptance check and baseline check, plus baseline elapsed time in
  run records and baseline details in receipts, including merged batches' per-piece checks. Validated with fake
  CLIs and temporary Git repositories only.
- Add default-on check output retention even with baseline comparison off: `stdout_path`, `stderr_path`,
  `stdout_truncated`, `stderr_truncated`, and `failed_cases` are additive fields. Each check writes up to
  2 × 256 KiB (stdout and stderr); `tail` is unchanged. Receipts also add the default `headline` display field.
- Preserve full bracket-paired parametrized case IDs and reject unbalanced IDs as Unknown. Remove source-tree
  PYTHONPATH entries from baseline checks and record actual Python `import_origins`; unobservable imports or
  imports from the source tree cannot establish baseline-only failures.
- Document that `check_baseline_failed`, like `check_failed`, has `ok=true` and CLI exit code 0: scripts must
  inspect acceptance fields rather than rely on process exit alone.
- Add fake-CLI subprocess regressions for original-task files through test review, repair and explicit resume overrides; retained wording snapshots and source metadata; a core run/show/verify/resume/stop/undo/UI-export chain; and hook-triggered archival completion after a controlled delay.
- Verify that independent test review receives saved original wording when only `--user-words-file` is supplied; remove the expected-failure marker now that the wording is forwarded. All commands and options are preserved.
- Document long-term engineering standards for evidence, metrics, evaluations, compatibility, delivery and file hygiene.
- Add a staged optimization plan with proposed gates and a $60 hard cap; preserve existing defaults and negative results.
- Tests: fake reviewers no longer rewrite files while ccx's check runs, avoiding intermittent Windows failures in
  `test_downgrade_keeps_the_run_out_of_a_fix_round` and `test_confirm_asks_a_stronger_reviewer_once`.
- Add experimental `check.sensitivity = "off" | "warn" | "escalate"` (default off), reusing dispatch-time baseline
  snapshots to detect checks that already passed before the change or retain identical pytest failures.
  Record sensitivity, fixed cases and baseline wall time; insensitive receipts ask the lead for a requirement test.
  Opt-in `escalate` advances an unverified cheap-first result to the requested rung within existing limits;
  `--no-escalate` retains the original rung and returns the hint. Existing commands, options and defaults remain.
  Pass-to-fail regressions stay unknown and retain failure output; unverified retries verify against the task text,
  and identical-failure retries identify pre-existing cases without focused failure repair.
- Delegation guidance: before sending a write task, the lead writes at least one test (or checkable command) for the
  new requirement, sees it fail, passes it as `--check`, and puts concrete inputs and expected outputs in the brief
  (agent-delegate skill, its Chinese README and brief template; `ccx run -h --check` and the no-check tip say the
  check should fail before the change). The existing suite passes before the change and cannot see a new
  requirement; in the 2026-11 unified test (G3/G4) that let a cheap first rung's wrong work through. Text only: no
  default or option changed (#326).
- `scripts/eval/strength_runner.py`: a Codex unit's `TMP`/`TEMP`/`TMPDIR` is an existing `tmp/` folder in the unit,
  and Codex runs through `codex_tmp.py`, so each workspace-write `codex exec` gets a private temp folder inside its
  working directory, as in `p4_long_session.py`. Under Windows' unelevated sandbox the system `%TEMP%` is not
  writable and PowerShell hung until the unit timed out (#327). The shared part is now
  `preflight.codex_workspace_tmp_env()`, also used by `prepare()`.
- Unified test preregistration: change log for 2026-11-12. G1 run 2 is Unknown (PowerShell hang, #327); G1 and G2
  move to `PIN3`, the main commit after this fix; G1 writes to `unified-g1r2`.
- Eval: the strength runner (`scripts/eval/strength_runner.py`) now ends the whole process tree when a `ccx run`
  (or a setup `ccx` call) times out, not only the direct child: it starts the child with `ccx.runners.group_flags()`
  and stops it with `ccx.runners.kill_tree()`; on POSIX the descendants (ccx starts its CLI in a group of its own)
  are listed with `preflight.snapshot()`/`family()` first and killed with `preflight.kill()`. The row still says
  `error: "TimeoutExpired"` with Unknown cost, and the group still stops (#329). The child's stdin is now
  `DEVNULL` instead of inherited (the brief is an argument, so ccx does not read stdin here). If processes cannot be
  listed on POSIX, a line on stderr says descendants in their own process group may not have been killed.
- Unified preregistration: 2026-11-13 change-log entry (G1 run 3 valid on PIN3 `e69b892e…`; G2 run 1 Unknown at
  unit 51/72; G2 reruns on `PIN4`, output `unified-g2r`).
- Experimental stall detection, off by default (#330): `run.stall_minutes` (0 = off) stops an attempt whose sub-CLI
  printed no stdout event for that many minutes, ending its process tree like a timeout. It is recorded as kind
  `timeout` with `"stalled": true`, so every timeout rule (no climb, resumable, not learned) applies unchanged.
  See docs/timeouts.md.
- Evaluation scripts end the whole process tree on a timeout (#332): `strength_runner.run_tree()` (#329) moves to
  `scripts/eval/common.py`, and the 20 timed `subprocess.run` calls in 15 more scripts (`ccx run`/`resume`, the real
  CLIs, the review replay workers) use it. Results are as before (returncode/stdout/stderr; a TimeoutExpired carries
  the output read so far); the child's stdin is the `input` or DEVNULL. Its children no longer get the terminal's
  Ctrl+C, so the four threaded scripts (`shared_context_ab`, `r4`, `review_replay`, `rereview_replay`) map through
  `common.map_stopping()`, which on Ctrl+C drops the queue and ends the running trees (`common.stop_running()`).
  Evaluation logic, gates and outputs are unchanged.
- A sub-agent CLI's stdout and stderr, and Codex's `-o` last message, are read as bytes and decoded as UTF-8; a line
  that is not UTF-8 falls back to the machine's code page (cp936/GBK on a Chinese Windows), and bytes neither can
  decode stay visible as `\xNN` instead of becoming U+FFFD. A lone `\r` inside a line no longer splits it. Defensive:
  the garbled Chinese in #335 came from reading correct UTF-8 files with Python printing to a pipe in cp936; the FAQ
  now says to use `ccx show` or `PYTHONUTF8=1` (#335).
- `ccx run --worktree --base head|upstream` and `[worktree] base = "head"` (#336): `upstream` starts the worktree
  from the current branch's `@{upstream}` (`--no-track`); no upstream or a detached HEAD falls back to HEAD with a
  note. Default unchanged (`head`). When HEAD trails the upstream, the warning now also names `--base upstream`;
  `ccx run --bg --worktree` says it before detaching (stderr and `base_preview` in the receipt), not only in the log and the
  later recap. Records of `--base upstream` runs add `worktree_base` / `base_ref` / `base_sha` (`local_ahead` when local commits
  are left out). No option removed; no new network request (the existing `[worktree] fetch` refresh is reused).
- `ccx ui` now names a run stopped by stall detection (`run.stall_minutes`, kind `timeout` + `stalled`) as stalled in its card and history line, in English and Chinese, instead of "ran past the time limit" (#343). Display only: the kind, the detection and its default (off) are unchanged.
- Fix Windows acceptance checks using Bash syntax: select Git Bash when available and report missing or
  disappeared Bash executables as `check_broken`, preserving native cmd.exe commands, other OS errors, and
  existing test-failure verdicts. Preserve the full remedy in lead receipts, exclude WSL launchers, support
  nested Git/Scoop layouts, and warn about backslash paths in Bash checks.
- Fix model-capacity errors retrying the same model at another effort: use the remaining ladder or existing
  cross-vendor fallback, with at most two switches and explicit capacity evidence/reasons in receipts.
  This bug fix is enabled by default; `defaults.capacity_fallback=false` restores legacy behavior.
  Preserve commands, options, exit codes, quota handling and budget checks; fake-CLI engineering checks only.
- Use only the final CLI error for capacity evidence, preserve higher-priority failure verdicts and resume context,
  mark tier upgrades in recovery receipts, and exclude capacity stops from session reuse, merged repair and wrong-task UI counts.
- Restore capacity-stopped queue pieces to decide, show capacity-specific UI recovery hints, and build continued-run memory prompts only when switching models.
- Add `git_pending` receipts for unresolved markers, unmerged paths and unfinished merge/rebase/cherry-pick steps.
  Experimental `git.auto_stage_resolved` (default false) lets the parent stage marker-free resolved conflict paths,
  never commit; preserve existing commands, options, JSON meanings, verdicts and exit codes.
- Restrict staging to UU/AA conflict paths changed since dispatch, leaving modify/delete and untouched conflicts
  for manual review. Bound conflict-only reads to 4 MiB, avoid heading/image false alarms, and record invalid
  staging configuration without losing receipts. Recheck only each candidate path before staging.
- Exercise changed, marker-bearing UU paths with dispatch snapshots; document that conflicts created during
  execution remain manual and that a standalone seven-equals line can conservatively be flagged as a marker.
- Add conservative experimental pre-dispatch brief warnings to stderr, receipts and run records, including background runs.
  Keep dispatch advisory by default; opt-in `ccx run --strict-brief` refuses clear mode, input-path or platform conflicts
  before launching an agent. Preserve existing commands, options, verdicts and default exit codes.
  Handle Chinese punctuation and report-file requests conservatively, distinguish common file extensions from dotted
  API names or versions, and avoid duplicate background warnings while preserving saved diagnostics and stdin briefs.
- Fix `ccx verify --list` to work without `--sample`, returning a read-only `pending` list of unjudged runs.
  Add opt-in `--days`, `--project` and `--state` filters for listing and sampling; retain the seven-day default
  and existing `--sample N [--list]` JSON and interactive behavior. Engineering checks only; no real CLI evaluation.
  Reject listing combined with verdict arguments; resolve worktrees to their main project, handle missing/invalid
  paths, and compare project names without case on Windows. Retry record reads and expose an `unreadable` count.
- Fix #283: expose the shared evidence headline in full run output, every `ccx show` form, and UI run/task/map receipts. Completed executions without independent passing check or review evidence show `UNVERIFIED`; execution `ok`, `status`, exit codes, commands, options and defaults remain unchanged.
- Follow-up review: normalize stored execution flags through `exit_ok`, reject edited-test/namecheck evidence, identify records by attempts, and retain UI status styling, probable-verdict qualifiers and explicit human verdicts.
- Add an opt-in experimental credential directory guard for delegated attempts: additive Claude Read/Bash deny rules, configurable extra directories, and pre-launch Unknown warnings for unverified adapters. Preserve existing defaults, commands, options, verdicts and sandbox arguments.
- Limit default denies to credential/authentication files, Codex sqlite stores and complete evaluation homes; preserve normal CLI context files. Cover Git Bash path forms, task-relative environment homes and resolved aliases, reject oversized launch rules, and report invalid guard settings as configuration errors rather than interrupted runs.
- Preserve actual changed paths and the last assistant event in timeout receipts for worktree and original-checkout runs.
  Reuse `defaults.timeout_sec` (still 1800 seconds) and add experimental `defaults.timeout_reminder = false` for an
  up-front partial-result reminder, without changing existing receipt fields, timeout verdicts or exit codes.
- Keep timeout evidence in its original attempt after a successful retry; expose it at the top level only for a final
  timeout. Collect changed paths without reading diff bodies or untracked file contents, and retain the final 4000
  characters of long assistant messages. Cover timeout recovery, large files and incomplete JSON events with fake CLIs.
- Document lean switches, focused re-review, automatic lead selection, warm lanes and test review together as
  experimental and not recommended, with historical results, Unknown evidence limits and source links in both languages.
- Preserve credential guard evidence per attempt across capacity fallback; include weakest-state summaries and
  pre-launch `credential_guard_warnings` in receipts when enabled, while leaving disabled receipts unchanged.
  Keep guard warnings and non-Pass status visible with the lead's line-output preference; top-level mechanism
  and rules-added evidence describe the weakest attempt, not the entire run. Fixes #291.
- Fix preflight JSON and warning output on Windows by configuring stdout/stderr as UTF-8 when supported.
  Harden eval sandbox temp subprocess tests with UTF-8 Python output, replacement decoding, and stdout/stderr
  diagnostics. Add legacy-encoding regression checks, including an unset PYTHONIOENCODING environment.
- Join startup maintenance subprocesses in the shared hook-test environment before removing temporary hubs,
  and wait for the archive lock after releasing the deliberately asynchronous archive regression worker.
  Guard the waiting entry-point wiring with a regression test; reap every child after timeouts and report CLI
  and cleanup failures together. Production hooks and non-hook background command behavior are unchanged.
- Add `CCX_NO_START_ARCHIVE=1` to skip session-start archive scheduling and worker launch; keep startup defaults
  unchanged and preserve `CCX_NO_AUTO_ARCHIVE=1` as an after-run-only opt-out. Document both switches and existing
  archive configuration alternatives, with regression tests that run the real session-start hook (#306).
- Fix Windows demo-test cleanup races by joining UI reader/watcher threads and child processes before removing
  the temporary demo. Reuse the test-only CLI child-wait helper; production background defaults are unchanged.
  Failed demo removal still returns a boolean and now reports up to five failed paths on stderr, also included
  in the test fixture's assertion message (#307).
  The original parallel full-suite failure was not reproduced, so its occupying process remains unconfirmed.
  This covers UI reader/watcher threads and direct child processes, including the demo-backed map tests; it does
  not join grandchildren spawned by a UI-started ccx process. If cleanup fails again, inspect the failed paths
  printed by `demo.remove`.
- Fix numeric quota/auth hints matching inside UUIDs, hashes, filenames and longer numbers (#311).
  Share boundary-aware matching across failure classification, quota-stop evidence and Claude/Codex auth flags;
  keep standalone HTTP codes, text-hint substring matching, hint priority and existing commands/options.
  Standalone 429/401 values (e.g. line numbers, ports or punctuation-separated timestamp components) can still
  cause false positives; this fix only excludes matches inside ASCII identifiers and longer numbers.
- Add a read-only, standard-library unified summary for strength and long-session evaluations, with JSON/text
  output, valid paired exact McNemar tests, the existing settled task subset, arbitrary P4 arm comparisons,
  clean-environment subsets and dispatch escalation/stopping diagnostics. Existing evaluation output is unchanged.
- Add experimental `lead.slim_context` (off by default): render two-line ccx entry guidance and load startup
  context on demand with `ccx mem delta --as <tool> --full`; keep commands and skills available.
  Managed-mode startup hooks avoid duplicate entry text; external-mode hooks expand both executable paths.
  Retain quiet startup maintenance, background board synchronization, human-turn tracking and short completion
  notices. Hidden context stays unread. Client-managed skill descriptions remain in the skill list.
  The legacy `ccx lead --hint` hook is intentionally quiet while the switch is on.
- Preserve both contract-diagnostic and cheap-dispatch compact receipt fields when integrating the review, relay and dispatch lines; existing defaults, commands, options, JSON meanings and verdicts are retained.
- Add an opt-in, tool-free Claude semantic contract adapter, hidden-pytest failure extraction and unconfirmed human coverage tables; offline generation remains the default and semantic runs require an explicit budget capped at $8.
- Connect context and memory retest manifests to serial, isolated ccx execution with explicit --run/--budget, $4/$3 ceilings, per-call reservations, retained failures and stop-on-unknown-cost behavior; fake-CLI engineering checks only.
- Fix UTF-8/BOM quota hooks on Windows and ignore hooks inside delegated sub-agents.
- Serialize relay launches per workspace, detect known live ccx writers, identify stale locks, and release claims on spawn failure.
- Replace relay source diffs with bounded metadata and content fingerprints, enforce snapshot deadlines, and ignore local packets in Git.
- Preserve foreign hook settings when relay is disabled; use Claude edit permissions and reject zero-exit continuations without observed changes.
- Escalate cheap attempts accepted only by worker-modified tests; do not label filtered checks independently verified.
- Allow cheap-dispatch CLI errors and timeouts to reach the next authorized rung even without a resumable session.
- Retry cheap-dispatch failures with Unknown baselines, while keeping opaque checks and pipelines on the ordinary route.
- Capture unconfirmed rate limits without quota claims or stop advice; require explicit `--force-unconfirmed` for launch, including legacy unmarked hook/event packets.
- Escalate passing cheap attempts whose check independence is Unknown, while preserving the ordinary route's behavior.
- Report Unknown workspace changes separately with a non-success ccx exit; retain the child's recorded exit code.
- Keep hook Git deadlines short, add configurable longer manual relay deadlines, and explain snapshot failures and retry steps.
- State Claude's actual edit/tool permissions and report denied checks as not-run without granting unrecorded commands.
- Recognize explicit synthetic Codex usage-limit wording and distinguish billing errors; resolve semantic batch shims to direct native/Node execution or fail closed.
- Fix integration note formatting and explicitly decode retest Git subprocess output as UTF-8 with replacement.
- Keep README quick start first, retain bilingual comparison and eight-layer evidence, and check their content independently of section order.
- Document optimization stage evidence and negative results in English and Chinese, with an offline raw-row
  summary script, explicit budget/EOL/accounting limitations, and updated measured-page pointers. No defaults,
  commands, options, JSON field meanings or exit codes change.
- Fix test-review manifest discovery, repeated-file task citations and whitespace/Markdown punctuation matching;
  keep literal task grounding, independent execution, Unknown handling and default read review unchanged.
- Give test reviewers an execution-free finish instruction; retain manifest diagnostics, confirmation errors,
  per-call reviewer settings and native CLI costs alongside the existing API-equivalent estimate.
- Add opt-in `review.tests_model` / `review.tests_effort`, replay reviewer flags and repeated `--unit-cap MODEL=USD`;
  replace replay confirmation's plan mode with the existing read-only dontAsk/tool allowlist.
- Record the first-round 29-unit diagnosis without hidden-test text; all new validation uses fake CLIs.
- Improve opt-in test review with pre-change Python interfaces and a behaviour checklist prompt; preserve original
  task wording, accept rendered Markdown link labels, and retain interface/checklist evidence.
- Accept vendor-qualified test reviewer pins and the replay's `--review-model` alias; preserve cross-vendor and
  native-budget guards, default read review, existing options, scores, verdicts and exit codes.
- Document all eight missed R2 wrong receipts and twelve Unknowns, dry-run reservations, and unresolved evidence limits.
- Forward saved original wording before the separately labelled assigned task in test-review generation and confirmation;
  retain duplicate content and truncation notices, reuse saved captures on resume, and validate quotes per source.
- Add experimental opt-in task-derived test review (`review.mode=tests`), real unittest execution, failure evidence,
  and explicit Unknown outcomes; preserve read-review prompts, legacy trigger settings, commands and exit codes.
- Add an offline-first pg3b replay audit with pinned reconstruction, budget reservations, hidden-material separation,
  denominator-preserving metrics, and the opt-in r5 `ccx2rt` arm. Real evaluation remains not run.
- Preserve original task text through run records, resumes and replay jobs (`--user-task-file` for a separate original),
  and give generated test subprocesses only an allowlisted runtime environment rather than parent credentials.
- Route test-method runtime exceptions through failure confirmation; audit the main checkout's saved pg3b data,
  mark report-based receipt inference, reuse named local exercise caches, and filter binary cache diff blocks.
- Accept `polyglot-benchmark.git` cache names, explicitly decode pin-check subprocess output as UTF-8, and retain
  the exact opt-in arm assertion with `ccx2rt` added.
- Fix experimental P4 resumed-session cost accounting to charge validated cumulative deltas, fail closed on missing or inconsistent receipts, and add read-only result replay with explicit resume-budget uncertainty.
- Add an experimental, default-off P4 long-session evaluation planner, isolated execution engine, one-line receipt boundary, frozen code-only 12-task history set, full offline parent/reference output and fake-CLI checks. Explicit --run --budget enables bounded step-budget scheduling with per-invocation lead/child caps and an operational overrun envelope; no absolute billing-cap or performance claim.
- Add opt-in Stage 5 long-session gates, vendor/model side-cost evidence and read-only historical replay.
  Preserve Stage 4 defaults and verdicts; add cache-only selection excluding development/final tasks,
  with explicit shortfall reporting and no model call for incomplete selections.
  Document installed-only arm equivalence as Unknown and stop before introducing a weaker simulation.
- Pin P5 native checkout and the absolute acceptance interpreter; require untouched parent whole-suite baselines.
  Preserve baseline/reference failures and incomplete episodes; exclude without consulting model results.
- Add default-off full host-check artifacts and focused-context prompts, plus the opt-in luna/medium
  ccxlongcheap arm and independent three-arm summaries. Estimate visible first-turn content offline without
  inventing unavailable system-token attribution or claiming measured savings.
- Add an explicit cache-only P5 reselection tool requiring compatible parent full checks and passing reference full and hidden checks, excluding previously audited tasks without using model outcomes.
- Ensure Windows P5 units and validation actually materialize CRLF through Git's conversion into an empty export directory; retain actual EOL counts and respect explicit attributes without adding a non-Windows setting.
- Install from PyPI with `pipx install relayline`.
- Add a first-field headline to serialized compact receipts, including P4 execution-ok receipts whose checks failed,
  while preserving existing JSON meanings, commands, options, verdict defaults and exit codes. Document execution versus
  acceptance and audit all eight historical P4 lead responses without changing their results or evaluation protocol.
- `headline` is a new default-on display field, not a new verdict (default check output retention: see the
  check-baseline entries above).
- Add an experimental, default-off `--codex-workspace-tmp` evaluation launcher for workspace-write Codex runs and resumes, without changing sandbox permissions or product defaults.
- Require the Codex preflight canary to create, write, read, and remove a temporary directory; reuse existing sandbox metadata and add the temporary-directory policy to row fingerprints.
- Retain redacted lead and ccx sub-agent event/stderr streams for every r5 result under invocation-specific artifacts, with file hashes and relative references.
- Record a measured Windows temporary-directory probe and fake-CLI regressions; no command or option was removed, and existing receipt fields, exit codes, and scoring rules are retained.
- Add opt-in `lead.slim_small` guidance so clearly small tasks can skip the preliminary ccx refusal call and brief;
  managed context and turn hooks render it from one source. Existing defaults, commands and receipt semantics stay.
- Add the `ccx3cand` r5 arm, a second deterministic 30-exercise split excluding the prior splits, and an offline
  historical-stream overhead audit. No paid evaluation or savings verdict is included.
- Add experimental, default-off `routing.small_self_run` lead refusal (`--force` bypass) and
  `routing.strict_escalate` starting-rung guard; preserve existing commands, default JSON and exit codes.
- Add opt-in `ccx2small` evaluation wiring and reproducible offline development-data calibration;
  effectiveness remains Unknown and thresholds/defaults are unchanged.
- Add experimental, default-off `delegate.user_words`, an 8000-character configurable cap, and
  `ccx run --user-words-file` to carry sanitized original interface requirements alongside the lead's brief;
  reuse the snapshot on retries and resume without adding original text to the accounting ledger.
- Add opt-in `ccx2uw` evaluation arm with ccx2's unchanged lead instructions and flags, unit-local config
  readback, and `user_words_mode` telemetry. Evidence: engineering checks only; correctness benefit unknown.
  Existing commands, options, exit codes and verdict rules are preserved.
- Decode fake Codex/Claude prompt pipes explicitly as UTF-8, matching the runner's byte encoding even with
  Windows cp936 stdio; cover Chinese prompt artifacts, retry, resume and fallback under forced legacy stdio.
  Preserve already-decoded StringIO input supplied by runpy wrappers used in evaluation and review tests.
- Keep completed hook hints at the existing deadline and move session-start archival to a windowless background
  worker with an OS lock and child reaping; preserve normal output, timeout defaults and exit codes.
- Read the ledger once per report invocation, including nested statistics, and cache unchanged Codex discovery
  headers in process. Keep JSON fields and all commands/options; add synthetic timings and exact output regressions.
- Serialize archival with resume restoration and running-state publication, skip active sessions, bound external
  archive commands to 30 seconds with child cleanup, and resolve relative hub paths before launching workers.
- Reuse process-group/tree cleanup for archive timeouts, including Windows command wrappers; avoid waiting again
  on descendant-owned output pipes after timeout.
- Keep resume best effort when the archive lock budget expires, recording `archive_restore_lock_timeout` in the
  run record; retain existing cleanup/retry assertions while scoping their fake to the archive command.
- Add the opt-in `fresh` evaluation task set: 30 pinned Exercism Python exercises selected by a fixed salted hash,
  excluding all 34 polyglot Python exercises and two stubs already passing their hidden tests.
- Add the experimental `ccx2cand` evaluation arm with unit-local user wording and small-task/strict-escalation
  switches, pre-launch assertions, required `--files` guidance, routing/source telemetry and fresh-specific summaries.
  Keep existing commands, options, defaults, result fields and exit codes; extend the offline grader for fresh/exemplar.
- Offline context/memory retest manifests with historical $4/$3 budget estimates, six memory cases and a separate startup-payload probe.
- Explicit-file cross-vendor ledger/CLI reconciliation with native usage extraction and per-attempt Unknown preservation.
- A descriptive task-type/model fit board with sample counts and failure-inclusive cost per success.
- Add experimental, default-off P4 `--native-checkout` and `--focused-retry` evaluation flags, an offline `--validate-native` audit, and final-split three-arm dry-run coverage; preserve existing defaults, options, JSON meanings and acceptance rules.
- Add a read-only historical P4 command/exit overlap report; retain independent acceptance because check timing and file-tree binding are unavailable.
- Add experimental, default-off cheap-first dispatch with independent acceptance, baseline-aware failure escalation, and separate first/escalation/recovery cost records.
- Add a six-task P4 `ccxcheapfirst` dry-run plan against `self`, a $8 operational envelope guard, and early stopping above a 30% escalation rate; real-model savings and accuracy remain Unknown.
- Preserve existing commands, options, default routing, JSON meanings and exit codes; exercise the opt-in path through fake-CLI subprocess regression tests.
- Add an opt-in experimental quota handoff: conservative protocol signal recognition, Claude StopFailure capture with
  durable notification, and explicit budgeted cross-vendor new-lead preparation/launch. Preserve existing delegation
  semantics, commands and options; fake CLI checks do not establish real quota recovery or desktop hook execution.
- Add an opt-in, offline contract diagnostic with a source-free extractive process, validated citations and immutable
  hashes; add scoped evidence labels without changing existing verdicts or review defaults.
- Add an offline 15-unit historical pg3b diagnostic with dry-run reservations capped at $8 and deterministic,
  controller-only human-table matching. No real model calls, new catch-rate claims or default changes.
- Add bilingual offline tier/queue diagnostics using synthetic resolver inputs and fake CLIs, including
  two rounds at queue widths 1/3/10, isolated dispatcher timings, fixture-topology/load limitations,
  and a recommendation to prioritize a future save-versus-balanced workflow comparison; no product defaults change.
- Unified test preregistration: change log for 2026-11-11. G1 and G2 move to pin `9305fd82` with `--codex-home`
  after the empty Codex home (#320) and receipt-error handling (#321) were fixed. G3 is rerun from the start as
  `unified-g3r` after an environment stop.
- Add the 2026-11-07 unified evaluation pre-registration in `docs/research/prereg/`: G1–G4 this round (one switch
  each, pinned to the main commit after #314); G5/G6 moved out with what they lack. No code or default changes.
- Narrow the English and Chinese README introductions and setup introduction to experimental quota continuity, shared context/memory and one cross-tool ledger; retain the eight-layer explanation and qualified measurements after quick start.
- Add an opt-in installed-wheel walkthrough (`pip wheel`, a clean venv and installed entry point outside the checkout, fake CLIs only), run it in package CI and a dedicated Linux job, and document macOS's CI-only evidence.
- Preserve all commands, options, defaults, JSON meanings, exit codes and verdict rules; existing editable walkthrough mode remains the default.
- Add an offline, credential-free newcomer walkthrough with isolated homes, fake CLIs, retained logs and explicit installation-failure reporting; exercise setup, doctor, demo/UI exports and the README first delegation.
- Clarify setup's README working-directory requirement and show inspection plus both acceptance and rejection verdict commands. Existing commands, options, defaults, JSON meanings and exit codes are unchanged.

## 0.6.0 — 2026-11-04 (receipts you can read, memory suggestions, daily UI; retested and limits published)
- `ccx q resume` continues the session of the run a `doing` piece was in the middle of (found by its `q:<id>` label,
  a review's fix round included) instead of starting the piece over, and tells the sub-agent it was stopped. A piece
  whose run had finished before `q run` was killed is marked done without running again (`restored: finished`).
  Before, the item only learned its run id when the run returned, which a killed `q run` never reached (r2 4-I).
- `ccx autonomy` (K4): how much the project manager does without asking. L0 only proposes (`ccx run --project`
  answers with a `plan`: agent, model, mode, `expected_usd`), L1 (the default) dispatches read-only runs and stops
  before a run that may edit files, L2 dispatches both and merges a small `--worktree` branch whose check passed and
  whose review said pass into the project's working branch, only where the person allowed it for that project
  (`ccx autonomy set L2 --project NAME --auto-merge on`) and never into `main` or another protected branch.
  `ccx run --approved` passes an L0/L1 stop after the person said yes; `--autonomy L?` sets one run's level; a
  project's own `.ccx/autonomy.toml` can only lower it. `[autonomy]` in `config/tiers.toml`, `autonomy.level` in
  `ccx config set`; the project-manager skill's section 6 follows the level.
- `ccx intake list|pull|ask|done`: tasks from outside. Issues you open with the label `ccx-task` in a PRIVATE
  repository of yours (`ccx config set intake.github owner/repo`) become tasks for the local lead; it asks for an
  approval and reports (result, PR/branch, cost, what was not verified) as comments on the same issue. Only issues
  and comments by the account `gh` is signed in as count (others are skipped and logged once), a public repository
  is refused, a pulled issue is never handed out twice (`<hub>/ccx/intake.json`), and nothing runs on a timer.
  `ccx.intake.pending(p)` gives the open count for other tools. Docs: `docs/intake.md`, with how to reach the lead
  from a phone by Remote Control (checked against Claude Code 2.1.309) and the feasibility of GitHub Projects and a
  self-hosted runner (not implemented).
- The board's private-GitHub helpers moved to `ccx/ghpriv.py`, shared by the board and the intake.
- `ccx ui` is the manager's board (K6): every project in the `ccx projects` catalog (its work queue even without a
  recent run here, its approval lines quoted, quiet projects in one line), and this month's sub-agent spend and saving
  from `ccx report`'s rule, labelled as a relative estimate. Buttons that change something (stop, verify, one more
  round / retry / continue, a raised cap, let it edit, `q done` / `q budget` / `q resume`) run their ccx command from
  the page: the page names the button, the server answers the exact command with a one-time nonce, and the second
  click runs it once (same origin, token, JSON only; a fixed command list as an argument list, no shell, no window;
  logged in `<hub>/ccx/ui-actions.jsonl`). Optional slots show K4's autonomy level and K5's inbox when those exist.
- Fix: the page's "continue the queue" command was `ccx q resume --cwd DIR`, which argparse rejects; it is now
  `ccx q --cwd DIR resume`. The page gets a phone layout below 720px.
- Shared memory (proposal L, L1–L3). `ccx mem search` ranks notes by BM25 (rare words count more, not every word
  is needed; `--all-words` keeps the old filter, `--limit N`, default 10). Five fixed kinds — preference,
  constraint, fact, pitfall, event, plus other: `ccx mem add --kind`, older notes guessed from topic and words when
  read (`ccx mem kinds --list`). `ccx mem compact --by project` writes one short block per project to
  `memory/scenes.md`. New `[memory]` settings, both off until the H11 trial ends on 2026-11-01: `by_kind` (a start
  carries new preferences and constraints only, briefs pick by BM25 without events) and `start_scene` (a start adds
  this project's block); `ccx config set memory.by_kind true`. On a fixed 40-note, 10-query set
  (`tests/memory_bench.py`), relevant notes in the first 3: search 7 → 11 of 13, briefs 11 → 12.
- Session hooks have a time limit (L4): `ccx mem delta`, `ccx turn` and `ccx lead --hint` run in a worker thread
  and, past `[hooks] timeout_s` (default 2 s, `ccx config set hooks.timeout_s N`, 0 = off), print nothing and exit 0
  instead of holding up the session start or the turn. Each one is logged in `<hub>/ccx/hook-timeouts.jsonl`
  (command, seconds, the step it was in); `ccx doctor` shows the count of the last 7 days.
- `ccx skills stats [--days N] [--json]` (L7): how often each shared skill was loaded in Claude Code (Skill tool,
  /name) and Codex (reading its SKILL.md) and when last, from the tools' session files; the ones never loaded and the
  estimated tokens their descriptions take each turn (from characters). Read only, deletes nothing.
- `ccx setup` has an optional step for a new hub (L6): on a terminal it offers once to read the last 7 days of
  Claude Code / Codex sessions with `ccx mem suggest`'s rules (no model) and asks about each preference or pitfall;
  only a yes writes a note (`ccx mem accept`'s path), the rest wait in `ccx mem suggestions`.
- Suggested notes leave out more one-off text (for L6, which reads several sessions at once): a sentence naming a
  PR / issue / commit / proposal id, one that opens with a work verb ("修…", "fix …"), a question or a choice still
  open ("要不要…", "等你决定"), the lead's "right now / 今天" status lines, and the person's half-sentences that open
  with a connective ("然后…", "就是…") or are under 10 characters. Agreement with blind labels: the earlier held-out
  set 13/30 -> 22/30 (good notes kept 5/7 both times; its misses were seen while writing the rules, so it is no
  longer held out), the set the rules were tuned on 21/30 -> 23/30, and 8 suggestions waiting on a real hub 3/8 -> 8/8.
- Warm lanes, off by default: `ccx batch --lanes N` and `ccx q run --lanes N` (`[lanes] default = 0`) cut pieces for
  the same project, agent and read/write mode into at most N lanes; a lane's first piece starts a sub-session and each
  later one continues it as a new task, while lanes run side by side. Each piece stays its own ccx run (own `--check`,
  ledger row, undo snapshot; one commit per piece in a worktree). A piece that does not finish cleanly, a piece that
  used more than `[lanes] max_tokens` (200k), or `max_blocks` (5) pieces hand the next piece a fresh session.
  Measured on round 2's ten small modules (`scripts/eval/warm_lanes.py`, n = 2, Codex luna low): ~40% cheaper than
  one fresh run per piece but not fewer tokens and slower; one run doing all ten is cheaper still
  (docs/research/2026-10-25-warm-lanes.md).
- Round 3 eval (`scripts/eval/r3.py`, `tasks_r3.py`; report `docs/research/2026-10-25-r3.md`): a sonnet lead doing it
  itself vs handing it to Claude Code's built-in Agent sub-agent (haiku) vs `ccx run --tradeoff save --review on
  --context auto`, on 10 multi-file tasks with one requirement to infer. All 60 units right (ceiling); cost per
  success $0.045 / $0.069 / $0.071; ccx vs built-in: same total spend, 25% fewer lead tokens, 26 s slower.
- L8 evidence: finding/reading files is a median 1.9% of a sub-agent's tokens (max 5.3%), so L8 is not built.
- L5 fixed memory test (`scripts/eval/l5_memory.py`): one side writes a note, the other side's new session uses it;
  memory on 15/24 vs off 2/24 (McNemar p = 0.0002); one note never picked by `memory.for_brief` (trailing punctuation,
  stop words).
- Fix: a sub-agent's brief picks shared notes by words without the dots and dashes at their ends (`JSON.` is `json`)
  and without common English and Chinese words (`the`, `with`, `我们`, `这个`). The L5 `mem-json` note, missed 4 of 4
  runs, is now picked; over the 6 L5 cases unrelated notes picked fell from 12 to 1 (`tests/test_brief_words.py`).
  Same number of notes as before.
- `ccx run` and `ccx resume` end their JSON with a `recap` key, one line with run_id, status, check, review, cost
  and `next: ccx show <id>`, so a lead piping the output through `tail` still has the run_id. Other keys unchanged.
- `scripts/collect_changes.py` no longer crashes printing its preview on a GBK (or other legacy) console; unprintable
  characters become `?` in the preview only, the file it writes is unchanged UTF-8.
- Claude sessions are found again when the project sits in a deep folder: Claude Code cuts a project folder name
  past 200 characters to 200 plus `-<hash>`, and the full path can pass Windows' 260-character limit. Shared work
  context, the lead's session lookup, killed-run spend and sub-agent spend all used the full name and silently found
  nothing (seen in round 3's pilot).
- `scripts/eval/r4.py`: round 4. Cheap models given the raw request with no lead (luna, luna + review, haiku,
  deepseek-flash; sonnet as reference) and self / built-in / ccx in a lead session that already holds ~110k tokens of
  history. Report: `docs/research/2026-10-26-r4.md`.
- `scripts/eval/r5.py` + `tasks_r5.py`: round 5 on ten real changes from this repository's history (the whole code
  base at the parent commit, the commit's own tests hidden); arms self / built-in / ccx / direct. Plan:
  `docs/research/2026-10-26-r5-plan.md`.
- `ccx resume` keeps the run's label, acceptance command and risk when it continues the same task: a lead's fix
  round was never checked, and a queue piece lost its `q:<id>` label (round 5 pilot).
- Claude sub-agents' result schema requires only `status` and `summary`: Claude Code made the model re-send a result
  missing an optional key, 51 extra turns over 10 of 181 runs in rounds 4-5. Codex keeps the strict schema.
- `ccx resume` refuses while a run of that session is still alive (the run itself, its fix round or a resume of it)
  and says to wait with `ccx show` or `ccx stop` it: a lead whose Bash call timed out resumed mid fix round and Codex
  refused the second writer (round 5).
- Shared work context keeps the person's newest ask up to 3000 characters (older asks 500, total cap unchanged): a
  1.6k-character spec was cut at 500 and the sub-agent never saw the interface its lead had misread (round 5).
- A sub-agent's rules no longer say "do not delegate to other agents" next to a request to use its own sub-agents
  (a Codex sub-agent stopped as blocked on that); the rule is about handing the task on to another CLI.
- Windows: Codex sub-agents get a short shell note (read files with `Get-Content -Encoding UTF8` or Python, no bash
  heredocs): plain Get-Content in PowerShell 5.1 showed UTF-8 Chinese as mojibake and a round-5 run gave up.
- Round 5 report (`docs/research/2026-10-26-r5.md`): ten real changes from this repository as large tasks. Self 19/20
  at $0.211 per success, built-in sub-agent 19/20 at $0.155, ccx 17/20 at $0.248, a cheap model alone 16/20 at $0.054;
  every ccx and direct failure traced to its cause.
- `ccx ui`: a refused POST (bad Origin, token or Host) reads the request body before answering, so Windows no longer
  resets the connection and the client gets the 403 instead of ConnectionAbortedError (a flaky CI test, now also 10 s
  faster).
- Independent review raises `[must]` only for real problems with the asked-for change (round 5: fix rounds were
  spent on robustness the task never asked for, and units with review issues were not more often right): the
  reviewer must quote the task sentence a `[must]` rests on, or name the existing behaviour, test or task-named
  input it breaks; hardening, extra validation, unasked edge cases, style and extra tests are `[note]`. A `[must]`
  that labels itself out of scope right after the tag ("(out of scope)", "Hardening:", "not asked for", ...) counts
  as a note and starts no fix round.
- Review fix rounds: at most one per run (`[review] fix_rounds` is 0 or 1; larger counts as 1, and the round
  counter now increases so a larger value can no longer loop); the fix round's own review is judged against the
  first run's task instead of the issue list it was handed, and the fix brief says not to add unasked hardening.
- `ccx show <run_id> --wait [SECONDS]` (default 540, under a 10-minute tool-call limit) blocks until the run is
  finished and prints the same compact result as `ccx run`, recap line included; when the run started a review fix
  round it waits for that and reports the last run of the chain. Still running at the end: `status: running` and
  `next: ccx show <id> --wait`, exit 0. `ccx run --bg` and the "still working" refusal of `ccx resume` point to it:
  a lead whose Bash call timed out lost the result and resumed mid fix round (round 5).
- The compact result of a write run in a git repo has a `diffstat` line (`git diff --shortstat` since the run's
  undo snapshot, plus new untracked files), so the lead needs no `git diff` / `git status` of its own after each
  run (round 5). No git or no snapshot: the key is left out.
- agent-delegate skill: a short "Delegate cheaply" section from round 5's lead transcripts. The brief is the
  person's request verbatim (interfaces, names, strings, numbers unchanged) plus known paths and the acceptance
  command, without reading the code base first; long work goes `ccx run --bg` then `ccx show <run_id> --wait`
  (no `tail`/`head` pipes, no resume of a running run); a passed check plus files_changed / diffstat is enough;
  `--review` stays auto; the sub-agent never commits. The brief template and the Chinese README say the same.
- Round-5 evaluation: an opt-in arm `ccx2` (`--arms ccx2`) whose lead follows that guidance, next to the unchanged
  `ccx` arm; the default schedule is unchanged, `summary` reports it, unknown arms are refused.
- Round-5 evaluation: an opt-in arm `builtin2` (`--arms builtin2`): builtin's Agent-tool hand-off with ccx2's brief
  and acceptance wording shared word for word (`LEAN_BRIEF` / `LEAN_ACCEPT`), so ccx2 vs builtin2 differ only in how
  the work is handed away; the worker runs the acceptance command and reports status, check, files_changed and
  diffstat. ccx2's prompt and the default schedule are unchanged.
- Sub-agent prompts: when the task names a command, hook or script, test through it as a separate process from a
  directory outside the repository (an in-process call does not test the wiring); never change what an existing
  test sets up or asserts to make a change pass (`WIRING`, `KEEP_TESTS`).
- Review: a new [must] for any failure of the task's behaviour on its normal path, silent ones included (undefined
  names, swallowed exceptions, imports or subprocesses that only work from the repo). Pre-existing test files the
  change edited (`edited_tests`) are flagged in the brief, always count as weak evidence in auto mode, and are
  shown in the run summary even when no review runs.
- Checks: a pytest exit 4/5 is `check_broken` (no escalation, no review, not learned as a failure); `ccx run --check`
  rejects `tests/...py` paths that don't exist, naming close matches; `ccx resume --check CMD` replaces the stored
  check; unquoted `*`/`?` are expanded on Windows. `review_failed` and `check_broken` runs print `ok: false` with
  `needs_lead`, and `ccx run`/`resume` exit 2 for them.
- Sub-agents are told to iterate with targeted test runs (one file, `-x`, `-k NAME`) and run the full acceptance
  check once at the end, instead of re-running the whole check after every edit.
- `ccx run/resume --check` naming a test file that does not exist: a near-identical name (a typo) is swapped in with a
  one-line notice on stderr; otherwise the error also lists the test files that do exist.
- The independent review now runs while ccx runs its own acceptance check, instead of after it. It is told the
  command and is only counted when the check passes; a failed or broken check stops the review and drops it.
  `--review off` is unchanged.
- `check_broken` is handled like the other failures: it ends a lane's session, gets its own card and history line in
  the dashboard, and the work queue treats it as needing the lead.
- Round 5 follow-up in docs/research/2026-10-26-r5.md §7: after #126–#129, ccx as the agent-delegate skill now teaches
  it was right 19/20 and 20/20 at $0.131 / $0.116 per success (builtin 17/20 at $0.202 beside it); the lean lead recipe
  alone cut cost and correctness (builtin2 17/20); wall time is still ~2.7× the lead working alone.
- Sub-agents with a `--check` are told to run only the tests touching their change and the full check at most once:
  ccx runs it again outside their sandbox and that result counts. The review fix round says the same.
- `--check` naming a missing `tests/X.py` now uses the existing `tests/X_*.py` files (an explicit list), with a
  one-line notice; the typo match stays as the fallback.
- `tests/test_recover.py` sweep tests skip with a reason when the `--bg` ccx process cannot be killed (a sandbox)
  instead of timing out.
- Evaluations start from a clean room: `scripts/eval/preflight.py` checks the machine before `r5.py run` (another eval,
  pytest, `ccx run`, `codex exec` or `claude -p` running, modified code, a dedicated Codex home, the work dir and the
  folders above it, a canary lead that must see only the project's instructions and must fail to read a denied
  folder) and refuses to start on any problem unless `--force-unclean`, which every row records; checking alone
  changes nothing on disk. Each unit gets an allow-listed environment, its own TMP / git identity / CCX_CONFIG /
  DSH_HOME / home for Codex and dsh, Claude without user settings, hooks, CLAUDE.md, skills or auto-memory (deny rules
  in the `//c/...` form for the real homes, every project's memory and transcripts, `~/.agents`), Codex in a dedicated
  CODEX_HOME; its processes start suspended in a Job Object and leftovers are killed and logged. Rows carry
  `fingerprint` (commit, task-file and tiers hashes, CLI versions, models, python / pytest / OS, isolation,
  concurrency, preflight result), `audit`, `leftovers` and `env_clean`; commit, versions and the machine are
  re-checked between units. `r5.py summary --tag` / `export --tag` keep rounds apart.
- New opt-in knobs for sub-agents, unchanged by default: `CCX_CLAUDE_SETTING_SOURCES` (`--setting-sources`),
  `CCX_CLAUDE_SETTINGS` (a JSON file merged into `--settings`), `CCX_CLAUDE_NO_SKILLS=1` (`--disable-slash-commands
  --strict-mcp-config` at every effort), `CCX_CODEX_ISOLATE=1` (`--ignore-user-config --ignore-rules`, Codex memories
  off, at every effort), `CCX_AGENT_HOME` (HOME / USERPROFILE of Codex and dsh sub-agents).
- Evaluation: a hold-out task set (`scripts/eval/tasks_holdout.py`), 10 real past changes of this repository that
  were never used while tuning on round 5 (other commits, other feature areas, same size band: 13-86 changed lines,
  1-4 files, one hidden test file each). `scripts/eval/r5.py run --taskset holdout` runs it (results in their own
  file, the task file's hash in every row); r5 stays the default. `scripts/eval/holdout_check.py` checks every task:
  the hidden test fails at the parent and passes at the commit, size in band, nothing shared with r5.
- Evaluation: a task may `deselect` unrelated tests that fail at random under load (test_bg_run in two hold-out
  tasks); hold-out units leave nothing in the work dir after scoring (repository and hub removed, the lead stream
  moved to `.ccx/eval/r5/streams/<tag>/`), so a later round cannot find an earlier round's answer; the checkout's
  other git worktrees are denied to unit agents and flagged by the audit like the checkout itself.
- Skills brought in line with current behaviour (#135): agent-delegate's result checks are one list in section 4
  (`needs_lead`, `edited_tests`, `check_broken`, the review fix round ccx runs itself; judge `kind` only after
  `ccx show <run_id> --wait`, and a `review_issues` left there means no fix round ran), the duplicated cheap-side and
  project-lookup text is shortened, and `ccx stop` and project memory are taught. project-manager keeps its default
  `--review on`, waits with `ccx show <run_id> --wait`, and names `ccx ui`, `say`/`board`/`peek`, `intake` (its
  comments go to the person first), `stats`/`report`. task-checkpoint resumes a ccx step with
  `ccx task resume <task>`. rubric.md and three-way.md no longer claim ccx is usually cheapest per right task
  (round 5 says otherwise). The Chinese notes follow. New test `tests/test_skills_core.py`: every core feature is
  still named in some SKILL.md and some README.zh.md, and every ccx command, subcommand, fixed value and flag in any
  skill doc exists (replaces the project-manager-only check).
- `namecheck`: after a write run, a static check (stdlib `ast` + `symtable`, a few ms a file) of the functions the
  run changed for names no scope defines, i.e. a NameError waiting on that path. Round 5 shipped two such bugs past
  passing tests (an import missing behind `except Exception`). Default `warn`: hits go to the record (`namecheck`),
  the compact result and the review brief as weak evidence, and keep the run from the 12 h probable verdict;
  `fail` turns a hit into `check_failed` (check `ccx namecheck --run <id>`, reason `namecheck`; the acceptance
  command is not run, and with a rung left it climbs like a failed check); `off`. Set by `[defaults] namecheck` or
  `ccx run|resume --namecheck`; `ccx resume` keeps the mode the run was started with. New command `ccx namecheck`
  (a run's changes with `--run`, the working tree since `--base`, or whole files; exit 1 on a hit). Per-function resolution, annotations never checked, a fixed builtins set (same
  verdict on 3.11-3.13), BOM-safe, files with star imports, `exec`, `globals()`, module-level `vars()`/`locals()`,
  `sys.modules[__name__]`, builtins writes, enum exports or `import cython` skipped; a name imported only under
  `TYPE_CHECKING` and read at run time is reported; a function counts when its lines changed or it uses a module
  name the run removed.
- `review.changes` names files from the repo root and unquoted (`--full-name`, `core.quotepath=off`): a new file
  in a subfolder run, or a non-ASCII path, was missed or read from the wrong place by the review and the namecheck.
- Review prompt: ccx's independent reviewer (caller `ccx-review`, read mode) no longer gets the builder's "run the
  relevant tests" Finish text; it is told to run no tests or builds (reading with file tools or shell read commands
  stays allowed, so a Codex reviewer can still read), to open further files in one batch and to set
  `verification='not-run'`, and its Finish text points at the brief's Checks. Builders are unchanged. Replay of 10
  recorded round-5 reviews (claude haiku low only): median 29.9 s -> 23.1 s and 5,618 -> 4,362 output tokens per
  review; known real bugs found 15/28 -> 19/28, which at this n means no loss detected, not a gain. A Codex reviewer
  with the new text is not measured.
- Review brief: an opt-in `## Code around the change` block after the diff (`[review] context = true`, default
  false), in what the diff leaves of `max_diff_chars`: the changed functions in full, definitions of names they call
  (same file, or imported from the tree) and tests naming them. Off because the replay found fewer known bugs with
  it (11/28), although reviews took about two-thirds of the time (15.3 s vs 23.1 s).
- `scripts/eval/review_replay.py`: re-runs recorded round-5 reviews with old and new prompts (`--variants
  old,new,finish`) through the real review path (claude haiku low, clean room), with a money cap, and counts the
  known real findings kept. It needs the round-5 work folder of the machine that recorded them.
- Eval: the hold-out set is now 5 tasks of this repository and 5 from two other open-source Python libraries
  (humanize, itsdangerous), sizes 8-86 lines; the 6 candidates left out are kept in `DROPPED` with the reason.
  `scripts/eval/ext_repo.py` reads each other repository once per run, before the canary, out of a clone in a
  temporary folder outside the work dir (`--ext-cache` for local copies) that is then removed, pins the full sha and
  gives every unit the parent's tree as a fresh one-commit repository (no future history). Their tests are scored
  with `PYTHONPATH=src` and `--ext-python`, after the parent's test folder and pytest configuration are put back.
  `holdout_check.py` checks them the same way.
- Eval leak guard for external units: the `--ext-cache` copies are denied and flagged, Claude's WebFetch/WebSearch
  are denied, pip gets no index, and the audit flags `pip install/download`, fetching from GitHub/PyPI, the
  repository's URL and `ext-cache`. The run does not start when `--ext-python` is older than 3.11, lacks the test
  modules or a new enough pytest, has the library itself installed, or sits next to the copies; a change to what is
  installed in it during a unit stops the run. Rows record that Python's versions and the commit date, and the
  summary reports results per repository.
- Eval: `scripts/eval/fixround_replay.py` replays recorded review-driven fix rounds offline, with no model calls. It
  rebuilds the tree before each fix round from the run's start commit plus the diff in its review prompt, and the tree
  after it from the fix round's own review prompt (or the unit's final tree). It runs the task's hidden test on both
  and counts fail->pass / pass->fail / unchanged per review reason, per kind of [must] item and per who started the
  round. A new file cut at 4000 characters is completed from the final tree only when the recorded text is a prefix
  of it; otherwise the round is skipped and counted. `--check-final` re-scores each unit's final tree against
  results.jsonl as a second check.
- Eval: `r5.py summary` / `export` add `by_tag`: per tag and arm, n / right / $ per success and wall median, mean and
  p75, with each round kept apart; the per-arm totals also get `wall_mean` and `wall_p75`.
- `ccx show ID... --any [--wait N]`: every finished run among several ids (`finished`) and the ones still running
  (`running`, as asked, and `next`); one id without `--any` is unchanged.
- `ccx q run` refills a slot as soon as a run finishes instead of waiting for the wave; a run whose attempts hit
  quota/auth stops new submissions (`stopped: backpressure`, or a `backpressure` note when nothing is left open);
  new `ccx q run --bg`. An item routing skipped is tried once per `q run` (also with `--lanes`) instead of looping.
  Refill keeps the batch rules: `--gate`, dep_blocked before each fill, no two runs sharing a file, and a writer
  started beside a running writer gets its own worktree (shared folder when uncommitted); with `--lanes`, a quota
  hit also stops the lanes' next items.
- One runner per queue: a second `q run` / `q resume` while one is alive exits 2 (`stopped: already running`).
  `q ls` shows each running item's run id (`live`), the live `runner` and `last_run`.
- Skills: agent-delegate teaches pipelining several pieces (`q add`, `q run --bg`, `show <live ids> --any --wait`)
  and that on `review_failed` the lead checks the `[must]` items and fixes them itself; task-split says `files`
  decides what runs in parallel.
- `ccx q` for batches of pieces: parallel writers in a git project with no uncommitted change get one worktree each
  (the `ccx batch` rule, one commit per piece on `ccx/<run>`; otherwise they share the folder as before, noted under
  `shared_folder`), and what depends on such a piece waits for your merge + `ccx q done <id> --ok 1` (listed under
  `waiting`; branches nothing waits on under `unmerged`); `q add --plan` reads task-split's `pieces` / `depends_on` /
  `files`, resolves dependencies after every id exists and errors on an unknown id or a cycle (they were dropped
  silently); a failed, blocked or needs_write dependency marks its dependents `dep_blocked` (naming the piece to fix)
  instead of leaving them todo forever (back to todo once settled; `q ls` / `tree` only show it); a task-split piece
  without a brief gets one built from the plan and runs in the mode its own title implies (the split hint made it
  read-only); items naming a common file never run side by side; new `q run --gate` / `q ls --gate` (off by
  default) makes every dependent wait for your verdict; `ccx ui` shows `dep_blocked` pieces as needing a decision.
- `ccx run --bg` refused by routing writes a finished record (kind `not_delegated`), so `ccx show <id> --wait`
  returns at once instead of waiting out its timeout.
- Round-5 evaluation, for the confirmation run (all opt-in; the default schedule, arms and done-keys of old tags are
  unchanged): `--lead-model` / `--lead-effort` (default sonnet medium) recorded in every row, its fingerprint and its
  done-key, with another lead's units summarised as their own arm (`ccx2@opus-high`); an opt-in arm `builtin2r`
  (builtin2 whose worker prompt also carries ccx's KEEP_TESTS and WIRING rules, imported from `ccx/prompts.py`), so
  ccx2 vs builtin2r isolates ccx from those rules; the summary pairs every two arms on shared units (McNemar exact p
  with Holm over the pairs, task-level bootstrap 95% CIs of the cost-per-success and wall-median differences), adds a
  Wilson CI and the right count per round per arm, the wall per phase of units that used ccx (sub-agent attempts,
  checks, reviews, fix rounds, the lead waiting; median and p75) and, with arms `balanced` and `save`, the tier
  decision rule (pass / fail per condition). `--budget` now counts only the tag's own spend (plus `--extra-spent`);
  each unit line and the end of a run print the run, tag and file totals.
- Round-5 evaluation statistics, after review: the `direct` arm (no Claude lead) ignores `--lead-model` /
  `--lead-effort`, so its units keep their key, folder, label and summary arm and are not re-run; the paired summary
  adds an exact sign test over tasks (`task_sign_p`, Holm-adjusted too) and flags McNemar when a task has several
  rounds; each arm adds a task-bootstrap CI of its right rate (`ok_rate_ci_tasks`) and flags the row-level Wilson CI
  then; the cost-per-success CI says how many resamples were left out (`cps_diff_ci_dropped`, `cps_diff_note`);
  the tier rule reports `n/a` (not `fail`) when it cannot tell, and uses the same median as `wall_med`; the phase
  wall counts a review that ran while the check ran once (`overlap_s`, also a review stopped when an earlier
  rung's check failed) and the checks of rungs that failed and climbed
  (ccx now keeps that check's time on the attempt, `check_seconds`); `by_repo` keeps another lead apart; rounds sort
  numerically; builtin2r's worker is told to run the acceptance command instead of the whole suite, so it no longer
  contradicts the WIRING rule.
- `ccx q` queue lock: on Windows it now waits when creating its lock file is denied (a file the last holder just
  unlinked is "delete pending" there, which raised PermissionError instead of FileExistsError and failed the write;
  the likely cause of a parallel `q run` row with no run on Windows CI, not reproduced locally, and that test now
  prints the row). A lasting denial (a folder no file can be created in, or any denial off Windows) fails at once,
  and the wait has a hard deadline (2 x timeout) even when a held lock cannot be taken over, so it never spins
  forever. Only a stale lock is taken over (no longer any lock once the waiter has waited that long): one whose
  mtime is older than the timeout, or one the waiter has watched sit unchanged for longer than the timeout, so a
  lock with a future mtime (clock skew on a shared folder, a restored file) no longer blocks every write. A
  release removes only its own lock (also when its mark could not be written), retrying a denied unlink instead
  of failing the write.
- `ccx q run`: an item that errors reports `status: failed` with the error (and `not_recorded` if writing that back
  failed too) instead of raising, and clears its `live` run id; one that errors after its run keeps that run and
  its cost in the row and the queue, and one whose run itself raised keeps the run id it was started as (and its
  cost, if that run wrote its record); a skipped item reports `status: todo`.
- `ccx trial report` no longer crashes with FileNotFoundError / WinError 3 on a Claude or Codex session folder it
  cannot list (removed while walking, or past the Windows path limit): the session readers walk with `usage.walk`,
  which lists long paths with the `\\?\` prefix (a file past the limit in a shorter folder too) and skips what it
  still cannot list, stat or read; folders come out in the same order as `rglob` gave them. Finding one Claude
  conversation's files follows a symlinked project folder again, and one bad folder entry no longer hides the
  others. A delegated task whose lead conversation's files are gone or unreadable, or whose Codex lead has no
  session file at all, is shown under `unmeasured` with the reason and left out of the comparison instead of
  counting as zero; a lead whose files were read but had no turns in the run's window still counts as zero.
- `ccx trial stop --void REASON` records the trial as void (the running one, or the last one if it has ended);
  `ccx trial report`, `--markdown` and the dashboard show it as void with its reason and claim no saving or result.
  An empty reason is an error. `ccx trial stop` without `--void` is unchanged. `ccx trial start` keeps the trial it
  replaces (void reason included) in `state/trials.jsonl`.
- The H11 trial `trial-20261025` is void (docs/DECISIONS.md): defaults that waited for it (`[memory] by_kind`,
  `[lanes] default`) stay off and are decided by the confirmation run's fast vs save tiers; no default changed.
- Whole-workflow tiers on `--tradeoff`: `save | balanced | fast | cheapest` (new value `cheapest`). task-routing
  `tier_plan` (CLI `task_routing.py tier`) sizes a task from the brief plus `--minutes` / `--files` (any one signal
  is enough; state-machine words match whole words, with plain endings) and says who does it: `self`, `ccx2` (delegated, the lead
  accepts; models picked like save) or `direct` (cheapest: nobody re-checks, `may_be_wrong`). Provisional thresholds
  and per-tier rules in `config/tiers.toml [policy.*]`; a knob 0..1 maps onto save/balanced/fast. `ccx propose` /
  `ccx route` show it under `tier` / `policy`.
- New setting `policy.picked` (`ccx config set policy.picked save|balanced|fast|cheapest|none`, shipped none): the
  tier the person picks. Only it pre-authorises: `ccx propose` for that tier returns `authorized: true` with
  `worth_offering: true` and a `say` line (proposal row `preauthorized`); that proposal's run skips the random A/B
  self-run, keeps the proposal's tier in the ledger, and is refused if the setting changed. A pre-authorisation
  covers one run of that task: a second run with the same id (claimed atomically when the run starts), a run
  sized smaller than the proposal, or a run whose own brief the tier would plan `self` (its hard / uncertain rules)
  is refused; with `--bg` the refusal comes before detaching (a refused detached child leaves a finished `refused`
  record, so `ccx show --wait` ends);
  its answer (`source: tier`) is written only when the run starts (an L0/L1 stop or a routing refusal records
  nothing). Project autonomy L0/L1 still asks before edits; a proposal the picked tier planned `self` is not an
  approval for it either (sent out anyway, its answer is `source: lead`). `policy.picked` sets the tier plan, not the
  models: a plain run still picks models by `--tradeoff` / `defaults.tradeoff`; `proposals.stats` leaves tier-decided proposals out of the H12 chain (`tier_decided`). A
  `--tradeoff` the lead passes authorises nothing (offer-first, A/B and the H11 trial as before). Default tier stays
  `save`. The agent-delegate and task-routing skills say what to do with `authorized: true`.
- A bad `[policy.*]` entry: `ccx propose` falls back to offer-first and shows `tier.error`; `ccx doctor` has a
  `tier policy` row (it reads `policy.picked` as routing does, case-insensitive).
- Ledger: run and proposal rows carry `policy_tier`, `band`, `planned_mode`, `tier_explicit`, `estimate_minutes`;
  a pre-authorised proposal's run has its own band and estimate plus `proposal_band`; run rows also `actual_mode`
  and `resume_chain` (follow-ups of the same task: `ccx resume`, review fix rounds, an
  interrupted run resumed; a board message answered in the session is not one); a proposal answer records
  `actual_mode` and, for a pre-authorised run, `source: tier`.
- `ccx turn` reads the hook's stdin as UTF-8 bytes, BOM dropped (a Chinese prompt on a GBK console was garbled).
- `--tradeoff` help no longer says "initially balanced"; `ccx config set defaults.tradeoff cheapest` is accepted.
- Evaluation: opt-in tier arms for the round-5 script (`scripts/eval/r5.py --arms fast,balanced,save,cheapest`), so
  the confirmation run measures every whole-workflow tier. Each unit's hub has the person's `policy.picked = <tier>`
  (set with `ccx config set`, the choice the arm simulates) and the lead is told the person picked it: fast does it
  itself; balanced and save size the task with `ccx propose --minutes --files` on the person's request verbatim (the
  text its run sends, so the run's own re-plan agrees) and follow its answer (authorized: run its `next` the ccx2
  way; otherwise, or when `ccx run` refuses the proposal, do it itself); cheapest is the shipped cheapest tier as a
  script runs it, propose's `next` without a lead (`ccx run --to codex --tradeoff save --review off`: no explicit
  model, so save's model pick; no fixed `--minutes`, since nobody sizes it, so ccx makes no tier plan for the run and
  its model comes from the brief's keywords as ccx2's does; no review; its `--check` is the repository's whole existing
  suite, the same command for every task of a repository, so it names no hidden test file, and its result is taken as it
  is, while save's climb on a failed ccx re-check can fire), in a hub that picked cheapest, labelled may_be_wrong.
  The explicit `--tradeoff save` wins over the hub's pick and the run is unsized, so ccx plans nothing for it: the row's
  plan says `source: eval-script`, `ccx_planned: false`, and the summary counts plan sources (`plan_sources`); it is not the direct arm under a new name (direct keeps gpt-6-luna low, `--minutes 60` and its
  review). Where save differs from ccx2: save's lead makes one more call (`ccx propose`) and its run carries the
  lead's `--minutes` / `--files`, so its model is picked from that difficulty, while ccx2's run picks from the brief's
  keywords; a save-vs-ccx2 difference is the tier path plus that model pick, not the tier path alone. ccx2 stays the all-delegated baseline; the default
  arms, schedule and done-keys are unchanged. Rows record the tier, what `ccx propose` planned (band, mode,
  authorized, from the unit hub's ledger), the reference change's size (non-test code lines and files, and the band
  those files give), the mode that actually ran, the misbanding (`misband`: the lead's `--files` band vs the
  reference files' band; `misband_overall`: the planned band vs it, which leans over by construction) and whether
  ccx's `--check` passed; every row that used ccx also keeps each run's route (`ccx_routes`: source, difficulty, rung),
  since save's run carries `--minutes` / `--files` and so picks its model from that difficulty while ccx2's falls back
  to keywords; a failed read of this metadata is kept as `bookkeeping_error` and the unit is still scored. A full
  `--lead-model` id is passed to `ccx propose --lead` as its family alias. `summary` adds a `tiers` block per arm
  (right, $/success, wall median/mean/p75, misbanding with its basis, route sources, planned vs actual modes, check
  passed on failures) and `tier_rules` per lead (each with its `pair`), so the balanced-vs-save rule also fires under
  `--lead-model opus`. `run --dry-run` now prints each unit's estimated cost and a per-arm and total estimate against
  the budget (measured r5 means per unit, an Opus lead's share x1.7, tier arms by the mode the shipped tier plans for
  each task; cheapest from the direct arm's mean, which paid a review cheapest does not).
- `ccx run ... --bg --wait N` and `ccx resume ... --bg [--wait N]`: one call instead of `--bg` plus
  `ccx show ID --wait`. The run id goes to stderr at once (flushed), then the same process waits up to N s:
  finished -> the final compact result with recap (exit 0 / 2 as a foreground run); not finished -> exactly what
  plain `--bg` prints. The detached child gets no `--wait`; the wait starts after the routing / autonomy /
  pre-authorisation checks, a refused child (not_delegated, refused) ends it at once, and so does a child that exits
  before its run record exists (state failed, with the end of its log). `ccx resume` accepts `--bg` (it was an
  unknown argument, exit 2) and, like a foreground resume, refuses before detaching when another run is still working in that session (before, plain `resume --bg` printed `started` and `ccx show ID --wait` waited out its timeout); a detached resume that finds the session busy anyway writes a finished `refused` record. A finished waited result also carries the keys a foreground run adds after the run (`route`, `continued_from`, `project`, `autonomy` with the L2 merge outcome), read from the child's own result. The child's argv loses argparse's prefixes of `--wait` (`--wai 540`) too. `--wait` without `--bg` is an error; plain `--bg` and foreground runs are unchanged.
  The `--parallel` help no longer says it switches on by itself for a brief that lists 3+ items.
- Windows: `run_check` turns a single-quoted token with no double quote inside into a double-quoted one, in the
  same word pass as the glob expansion; words are split with the quote state tracked (MSVC rules: `\"` does not end a double-quoted argument), so a `'...'` inside a double-quoted argument (`"print('a b')"`, `--opt="a 'b c' d"`) is left alone (`-k 'a or b'` reached pytest as three words under cmd.exe, exit 4); the
  rewritten command is in `check.ran`, `&&`, `|` and redirects are kept as they are. The check text shown to the
  sub-agent (ccx/prompts.py) is not rewritten yet.
- Run ids handed out up front (`--bg`, `ccx q run`'s `live` id) now come from `ledger.new_run_id`, which creates
  the run folder exclusively, so two runs started in the same second can no longer draw the same id (second + 4
  random hex digits) and share a folder: the second then found the first's `final.lock` (CI flake in
  `test_archive_shared_session_once`). `ccx/delegate.py` draws a foreground run's id the same way. The parallel worktree test
  (`test_unmerged_branches_nothing_waits_on_are_listed`) only prints each piece's result when it fails: its CI
  flake was not reproduced (12/12 local passes, 120 concurrent `git worktree add` + commit clean), so its cause is
  not known; a run-id collision is the one mechanism found that gives exactly 1 of 2, and it is closed now.
- New batch / pipeline throughput eval (`scripts/eval/batch.py`, opt-in, its own results file; r5 and its arms,
  schedule, done-keys and rows are unchanged), planned in `docs/research/2026-10-27-batch-plan.md`: one lead session
  gets several hold-out changes at once, put on one common start (`scripts/eval/batch_start.py`: the first commit
  that has all of them, every batch commit reverted on it with git's three-way revert; a code or test conflict drops
  that change and says so). `batch.py check` builds and checks each batch (holdout_check's band and leakage checks,
  hidden nodes that fail at the start and pass at the end, none of them in the start's test files word for word, the
  start imports, the declared same-file overlap and end). Batches (`scripts/eval/tasks_batch.py`): five changes of
  this repository with one deliberate same-file overlap, its largest conflict-free variant (four: no five-change set
  is both revertible on one start and conflict-free), humanize's four (one overlap) and three (none; neither humanize batch checked
  yet); itsdangerous has no batch (its two candidates' revert conflicted on an earlier try, not re-run). Arms `self`, `builtin` (parallel workers allowed), `ccx-batch`,
  `ccx-pipeline` (`q add --plan`, `q run --bg`, `show <ids> --any --wait`, merge `waiting` / `unmerged`, `q done`)
  and `balanced`; `--lead-model` / `--lead-effort` as r5 (default opus medium). Per unit: wall, lead and sub-agent
  $, hidden tests on the final merged tree (per change and all-right, with regressions), merge conflicts and markers
  left, the lead's turns, requests, tokens, wake-ups and idle ratio (from line arrival times), quota events (every
  ccx attempt, not only the last); round 5's clean room, fingerprint and audit. `run --dry-run` prints the plan and a
  cost estimate (a projection, about $27 for four batches x five arms x two repeats); the summary gives median / p90
  wall per batch and arm and plain paired per-batch numbers with n (no bootstrap). No paid run yet.
- Batch eval fixes after review: hidden test files run with `--continue-on-collection-errors`, so a file that does
  not import (at the start, or a change the lead left out) fails only its own nodes instead of the whole session
  (the first check's empty `start_passed` and false `coupled` came from this; collection errors of every run are
  recorded); the start's commits get a fixed date and a cached check is keyed on the start tree and on the check
  code (`batch_start.py`, `batch.py`), so `run` can reuse it; `without_one`'s cherry-pick fallback settles
  documentation-only conflicts as `revert_all` does; a merge conflict counts once per `CONFLICT` line; review runs
  (label `review:`) are left out of `delegated`; builtin's sub-agent $ is not split when the lead runs on the
  worker's model, and every row keeps the worker model's share as `lead_worker_model_usd`.
- F14 default change: the "explicitly asked to use sub-agents" words are added only with `--parallel`, no longer
  when a brief lists 3 or more items (round 5: 40/100 first runs got them, +$0.007-0.024 a run, no wall gain).
- The sub-task prompt says that delegation / acceptance instructions written for the lead in the shared context
  were already carried out: the sub-agent is the implementer (only for a write run with the shared-context block;
  not ccx's read-only reviewer or read tasks). The shared context for a delegated task also drops a clause only
  when the whole clause is the hand-off ("Do not edit files yourself", "hand the implementation to a sub-agent
  through ccx", ...); specs about delegation itself stay. The block says how many were left out and the run
  record lists them (`shared_context.lead_only_dropped`).
- A resume or review fix round of a write run inherits its chain's undo snapshot: reviewing after resuming a fix
  run sees the whole change, and `ccx undo` of any run in the chain puts back what the chain changed (the output
  says so). Only while nothing changed between the links: after a commit or an edit by the lead, or for a board
  message answered in the session, the run takes its own snapshot, so undo keeps the lead's work.
- `ccx run --parallel` help text no longer says the words are added by themselves for 3+ listed items.
- `edited_tests` (changed pre-existing tests) is shown for every write run, also with `--review off`.
- `[review] cache_ttl` (default off): "5m" or "1h" sets Claude Code's `promptCacheTtl` for ccx's Claude reviewer
  only.
- `ccx fresh` / `ccx handoff` never overwrite a hand-written or edited `.ccx/handoff.md`: it is updated only while it
  is ccx's own unedited copy (its `<!-- ccx:handoff ... -->` header and the same text as a file in
  `.ccx/handoffs/`); otherwise the new handoff lives only in `.ccx/handoffs/` and the result carries
  `latest_skipped` (with `latest` pointing at that file). The session-start hook reads `.ccx/handoffs/` first, so it
  still shows the new one once. A `.ccx/handoff.md` ccx wrote before `.ccx/handoffs/` existed (ccx header, no
  history yet) is copied there once, byte for byte, and then updated as ccx's copy, unless it was modified more
  than a few seconds after its header's time: then the copy is named `...-edited.md`, never counts as ccx's copy,
  and the edited `.ccx/handoff.md` is kept like a hand-written one. Whoever was shown it stays marked as having seen
  it. The comment in `cmd_fresh` that said fresh never wrote `.ccx/handoff.md` is fixed.
  `scripts/eval/preflight_e2e.py` checks the handoff file the command prints, not `.ccx/handoff.md`.
- agent-delegate (SKILL.md + README.zh.md) teaches one call for long work, `ccx run ... --bg --wait 540` with a
  600000 ms shell timeout (Codex / DeepSeek leads set `--wait` about a minute under their own tool timeout), keeps
  `ccx show <run_id> --wait` for a run still going, judges `kind` from either final result, and adds: the lead's own
  sub-agents and ccx never write the same files at once; a ccx writer beside native writers uses `--worktree` or
  `ccx q run`. `scripts/eval/batch.py` counts `run/resume --bg --wait` as a blocking wait, reading the flags with
  quoted text blanked (a brief that mentions `--wait` or `--bg` does not count).
- Docs no longer teach a 70% quota gate for DeepSeek (task-routing SKILL.md, the `ccx run --quota` help,
  `config/tiers.toml`): routing prices quota by its shadow price (E4); the unread `[cash] from_quota` is removed
  from priors.toml. three-way.md no longer calls ccx the cheapest way while saying the built-in sub-agent cost
  less; rubric.md points to `--tier` / `ccx stats` / `ccx verify`, and says a lasting change to an agent's default
  tier is the person's own edit of their hub tiers.toml (`ccx config set` has no per-agent tier key).
- `tests/test_skills_core.py` guards pipelining (`ccx q ...`, `--any`), whole-workflow tiers (`--tradeoff`) and the
  result-reading rules in every skill trim: `namecheck` / `weak`, and the rules themselves by their own wording in
  agent-delegate SKILL.md and README.zh.md (don't re-send a run's brief, never resume a running run, judge `kind`
  only from a final result, `review_issues` after `--wait`, no resume for `review_failed`, re-run tests when the
  check is `weak`, own sub-agents and ccx never write the same files at the same time), plus the one-call wait
  and the removed stale rules. `.gitignore` ignores `.claude/` (local state).
- Eval gates (PR-E): r5 summaries and the tier rule count `env_clean` rows only and report the left-out rows per arm
  and tag, plus pairs lost per side (`lost_pairs`; a pass with a one-sided loss is Unknown); the tier rule's right
  condition is a paired task-bootstrap CI (>= -1 task pass, wholly below fail, else Unknown); a tag runs on one
  pinned commit; every arm splits lead / ccx and lead-only / delegated spend; `--dry-run` prices non-Sonnet leads at
  list prices; opt-in `ccx2-skill` arm with `--claude-isolation ccx-home` (its own `@ccx-home` arm, bundled Claude
  Code skills allowed by name and recorded, a skill canary not yet run against a real claude); per-unit timeline
  (`scripts/eval/r5_timeline.py`).
- Offline experiments: C3 counts a builder run as ccx's check only when the check is one whole statement (no more substring matches such as a single `::test` id). Compound commands are judged by their pytest summary line. Corrected figures: 110 matches, 4 + 7 mismatches (the 7 are 5 sandbox and 2 PowerShell glob).
- Offline experiments: the C4 filter gate counts every planned rescue. A rescue that is unjudged, failed, skipped or cut by the budget is not kept.
- Offline experiments: C2 `generate` runs each test writer in the round-5 clean room and drops files whose brief carried shared notes.
- Offline experiments: C1 reports reviewed trees it could not rebuild (`reviewed_skipped`). C5 and C2 stop when the results file is missing or has no rows. A replay insert rule whose anchor is missing fails the job.
- New `scripts/eval/b1_skip_count.py`: `unsure` is the only review trigger in 1 of 107 first reviews (0.9%) and `tests_miss_change` in 20. The report marks B2's replay as not done.
- Added `[review] fix_rereview` (default `"full"`, unchanged). `"focus"` gives a fix round's review the first review's problems and the fix-only diff. It stays off because its paired replay of 40 round-5 fix-round reviews saved a median of only 2.4 s against a 10 s bar ($0.70 spent). See docs/DECISIONS.md.
- Added `scripts/eval/rereview_replay.py`, an offline paired replay of fix-round reviews (full vs focus). Its summary counts unclear verdicts in an `other` bucket. Its [must] matching requires a shared identifier when the recorded item names no file.
- Dropped B1 (re-review only when the sub-agent says it is unsure): 2/120 (1.7%) of reviews are triggered that way only, below the 5% bar.
- `ccx batch` with uncommitted changes: parallel writers no longer get worktrees made from the last commit (which
  lacked those changes); like `ccx q run`, they share the project folder and the output lists them under
  `shared_folder` with "commit first" and "keep pieces on separate files" (their checks, reviews and undo can see
  each other's edits). Clean repos are unchanged; the plan file itself does not count, also with a non-ASCII name
  (git status is read with `-z`, so quoted names and renames are parsed right); `--lanes` too. A task that sets
  `"worktree": true` in a dirty project keeps its worktree and is listed under `stale_base`. The git check moved to
  `ccx/gitstate.py`, shared by both.
- Codex builder notes: every Codex sub-run (fresh exec and exec resume, any system) is told to print the whole
  exec_command result or at least exit_code and session_id, and to continue a still-running command with
  `write_stdin` instead of starting it again; the Windows note no longer recommends `python -c` (`;` not `&&`, `*` is
  not expanded for python/pytest, Python with quotes/non-ASCII/several statements in a temp .py file, rg patterns in
  single quotes). Checked on codex-cli 0.164.0.
- `ccx run/ask/resume/way`: words after an option join the brief (`ccx resume R --check X "fix"` exited 2); a
  mistyped option still exits 2. A bare word right after a one-value text option's value (`--check make test`,
  `--check pytest tests/x.py`, `--label a b`) exits 2 with "quote a value of several words" instead of quietly
  shortening the check. The agent-delegate skill example puts the brief first.
- Hub config hygiene: a `~/.ccx/config.toml` or `layout.toml` that does not parse prints the file, line/column and a
  Windows-path hint on stderr (the hub fallback was silent); `ccx doctor` has a `ccx config` row (FAIL: does not
  parse, WARN: a control character in a value) and, with a broken `layout.toml`, still prints its whole table with a
  `hub layout` FAIL row (it stopped with a bare JSON error); `ccx init --hub` writes a single-quoted literal string; `ccx setup`
  counts [n/7].
- Claude sub-runs: `errors[]` of a failed result goes into the run's error (e.g. "No conversation found"), and
  `ccx resume` then says to send the task again with `ccx run --new` when that is the final failure (added after
  any other hint, not in its place).
- Eval: harness audit fixes. life.no_leftovers reads the process-audit keys preflight writes (procs, ports, unkilled, worktrees). Unit keys and arms come from r5.unit_key / r5.arm_of, so suffixed units such as ccx2@ccx-home are matched. Setting CODEX_HOME to a test's own home is no longer counted as a private-memory read. Chains are listed only for wrong units; right units keep the same pairs as co_occurring. [must] scope uses the tree the review saw when undo.json records it, with diff_basis on every item. is_test_file no longer counts latest.py-style names as tests. --skip rejects unknown criteria.
- Docs: harness audit report (EN + ZH) corrected after re-running on r5e-r5h: 28 private-memory runs, direct 0/20 on that criterion, direct macro 0.76. The adjusted table separates the eval-environment criterion from the ccx defect fixed in #149. The final-tree [must] bias and the in-diff rules are documented.
- Review fix round: the fixer now gets each [must] item whole (`issues_full`, up to 1500 characters, at most 8; the summary uncut when there are no items), instead of the 300-character form the lead still reads in `review.issues` / `needs_lead`. A review whose `REVIEW: issues` / `REVIEW: pass` line landed in its first item instead of the summary is read by that line (only when the summary names no verdict).
- A write run that says done/partial but changed nothing since its undo snapshot (same HEAD, so a commit of its own counts as a change; no edit; no new file) is `kind: no_changes`: `ok` false with `needs_lead`, not learned from, never auto-judged right; its check is shown as `ran on unchanged tree` (`passed: null`). A label only: no retry. Read runs and ccx's reviewer are untouched. A pre-existing untracked file that is gone counts as a change, and files with non-ASCII names are checked too. It is measured before ccx's check runs on that attempt (also when the check runs inside the escalation loop), so files the check writes are not the builder's. Files that are .gitignore'd or outside the repo are not seen (the hint says so). `ccx q` marks such a piece `failed` (its dependents wait, `restored` = decide), a lane starts the next piece fresh, and `ccx ui` asks the person ("have it make the change" / "already met: accept") instead of showing an ordinary review card.
- `plan_build`'s fix round also gets the planner's [must] items whole (`issues_full`).
- `ccx run --worktree` in a project with uncommitted changes records `base: HEAD, uncommitted changes not included: commit first` (run.json `base_note`, the result's `base`); the run itself is unchanged.
- A Claude reviewer is told to read with Read/Grep/Glob and use Bash only for git diff/log/status, without `cd` (its allow-list refused the `cat` / `rg` the old text offered); Codex's text is unchanged. Claude's `permission_denials` are counted per attempt in run.json and summed in the ledger.
- Lead model by task (opt-in, `ccx config set lead.model_by_task on`; default off, nothing changes when off): where ccx starts or recommends a new lead conversation, its model follows the task's difficulty (the same b as `ccx route`). Up to `easy_max_b` (4.0, about 16 minutes) it uses `[lead_by_task] easy.claude` (sonnet); above that it uses the lead's own model (`[lead] claude`, opus). `--risk critical` always gets the strong lead. `ccx fresh` takes `--minutes` / `--b` (or `--difficulty`) / `--risk`. `ccx handoff` takes `--minutes` / `--difficulty` / `--risk`; it has no `--b`, so `--b` still abbreviates `--by`. Only the easy band adds `--model` (fresh's command line and `--launch`; handoff's `start` line). The hard band passes no `--model`, so the tool keeps the model it normally runs on. handoff's `--minutes` are adjusted by the handing-off lead's estimating bias, as in its own `ccx route`. `ccx route` / `ccx propose` add `new_lead`. They also add `builtin_model` (easy band only; Claude Code's Agent tool `model` for the lead's own sub-agent), but only when route's `choice` did not recommend a built-in sub-agent; when it did, that choice's `how` names the rung's model and wins. fresh, handoff and propose record a `lead_model` ledger event. A running conversation never switches model. An older task-routing copy without `--minutes` support gives no pick instead of an error.
- Skills (EN + ZH): agent-delegate, task-routing and project-manager teach the built-in sub-agent's model (a `builtin` choice's `how` first, then `builtin_model`, else omitted) and the new-lead model.
- Eval: `scripts/eval/r5.py run --lead-model auto` picks each task's lead model with the same rule, as its own arm (`ccx2@auto-medium`). Difficulty comes from a task's minutes, else from its reference change's size band (an oracle stand-in). `--dry-run` shows each pick and the repriced cost, for comparing auto with fixed opus and fixed sonnet. Auto with the reference band is an oracle upper bound: only tasks with pre-estimated minutes count for the on/off decision. An auto unit's done-key leaves out its picked model, so a changed rule never re-runs a done task into the same arm.
- Removed a tracked local test log (`two-way-test-log.txt`) that held personal paths; `*-test-log.txt` is now ignored.
- Queue lock (`ccx q`, Windows CI flake in `test_threads_never_lose_a_write`): threads of one process now take turns on an in-process lock before the lock file (polling was unfair: a writer that had just released took it again before a sleeping waiter woke, and one waiter gave up after 20 s while the others wrote). A waiter's deadline (2 x timeout) now counts from the last time it saw the lock file change hands, with a hard cap of 30 x timeout; waits are short and jittered. The "can this folder be written at all" probe got a unique name per call (two threads in one 15 ms clock tick on Windows < 3.13 drew the same name, and one hit the other's delete-pending probe and failed with a bare PermissionError). A denied release is retried for about 2 s instead of 0.2 s (a lock left behind stalls everyone until it is stale). The in-process wait has the same rules: it fails after 2 x timeout without a turn changing hands, i.e. a thread hung holding the lock. The file deadline counts from when the thread got its turn, so a long in-process wait does not make it fail on its first look at another process's lock. A change of holder is also detected by the holder's token in the lock file (Linux reuses a freed inode at once and has no birth time). Locally: max wait for one write 7.1 s -> 0.2 s (6 threads, 10 ms writes).
- `ccx show ID` without `--wait` follows a review fix round like `--wait`. It reports the chain's final record (with `chain`) and shows a fix round still running as running. While one is about to start it says `fix_round: starting` (ok false, `next` = `--wait`), but not once the run has a verdict or was dismissed. In the moment before the parent tags its fix round it says `fix_round: finishing`. A fix round started in its parent's second is found too (run ids sort by second, then random hex; it was missed when its hex sorted lower). Only the run's own fix round is followed (`review_of`, or the new `review_round` field >= 1), not a later `ccx resume` of it. `--full` of a chain also prints the first run's logs path. A final `review_issues` (no fix round ran) is no longer `ok`: `ccx run` and `ccx batch` now exit 2 for it (they exited 0). The `--bg` output's `check` field (the `ccx show` command) is now `peek`, so it is not read as the acceptance check.
- `review_failed`: the hint, the `ccx ui` card and the agent-delegate skill now say the same thing: the lead checks each [must] against the diff and fixes the real ones itself; another round costs a run and happens only on the person's word (a secondary ui button). `check_broken` and `over_budget` hints name the action their ui button gives. A table-driven test keeps hint, ui and skill in step for every kind.
- After a review fix round the result has `cost_chain`: tokens, API-equivalent and billed $ of every run and review in the chain, from the ledger; `recap`'s cost is the chain's. The per-run fields are unchanged; if the ledger cannot be read, `cost_chain_error` says why instead of the field silently missing.
- Tests: the personal-path hygiene scan now matches home folders in any case (Codex's lowercase `c:\users\...` trust entries) and Claude Code's `C--Users-<name>-...` project-folder names; `All Users` and the `…` placeholder are allowed.
- Docs: measured.md puts the round-5 r5h ccx2 row in context: all four post-fix ccx2 runs (r5e–r5h: 19, 20, 18, 19 of 20, $0.116–0.135 per success), builtin2 (17/20, $0.114 per success), that self/builtin come from the first run on older ccx, and the harness audit headline (76/76 right ccx2 units failed at least one harness criterion). The research index's round-5 row now reads the same in English and Chinese.
- Tests: the queue-lock churn test sets its stop flag before removing the lock file, so a waiter that takes the
  lock in between no longer fails the test (CI ubuntu 3.13 flake after #161).
- eval r5: opt-in arm `ccx2nc` (ccx2 with the unit hub's `[defaults] namecheck = "fail"`, asserted before the lead starts) and `<arm>@auto` entries in `--arms` (that arm's lead model picked per task), so r6a runs ccx2, ccx2nc and ccx2@auto interleaved in one invocation; ccx's shipped namecheck default stays `warn`.
- eval r5: rows record `namecheck_mode` and `ccx_namecheck` (mode, hits, `climbs` past a hit, `final_fail`); the summary's per-arm `namecheck` stats include `climbs_by_it`. A failed unit whose last check was namecheck's stand-in gets `ccx_check_reason = "namecheck"` and is left out of `check_passed_on_fail` (counted as `failed_on_namecheck`).
- ccx run: each attempt keeps its own namecheck result, and an in-loop namecheck failure keeps `check_reason = "namecheck"`, so a climb past a hit stays visible after a clean next rung.
- eval preflight: a unit's process markers end at `@` too, so a ccx2 unit never claims its ccx2@auto-medium sibling's processes.
- Eval clean room (scripts/eval): `--codex-home` is made absolute when parsed and a relative path is refused (r6a:
  `../x` passed preflight but every Codex resolved it from its unit's work dir and failed). Eval Codex runs
  (CCX_CODEX_ISOLATE=1 only) turn off the `plugins`, `remote_plugin` and `apps` features, the eval config.toml gets
  the same `[features]`, a starting run removes the remote plugins codex-cli 0.164 synced into `plugins/`, and the
  home is checked again after every unit (plugins, skills, features, connector / plugin catalog caches): a change
  stops the run. Rows of r5.py and batch.py record `codex_home_after`; rows record `fingerprint.codex_cli` and
  `codex_features_off`. A check-only preflight no longer fails after the canary on a home whose `[features]` table
  a starting run would write.
- eval preflight: the canary judges every text the lead wrote (and its result), not only its last message; an
  isolated lead that answered, then used Read, then ended on a line about the Read was failed as not isolated.
- `ccx ui` review cards: "agent says" (summary, verification) beside "ccx ran" (check command, exit, last output);
  the files actually changed and the diff come from the run's own snapshots (`undo.json` to `end.json` / `after`,
  read-only `/api/judge/<run>`, capped and marked truncated), never the live folder; a red box when the agent's
  file list and the real change differ. Older runs keep the old view with a note.
- `ccx ui` home: a "running now" strip (agent, time, tokens, stop with the usual confirmation); a task without a
  title takes its first piece's.
- `ccx ui` heartbeat: sent again when the tab is shown or focused; a hidden tab says so and the server waits 5
  minutes instead of 60 s. To-do chips are buttons; one aria-live region announces new to-dos.
- `ccx resume` and `ccx task resume` keep the review setting of the run they continue (`--review off` stayed off;
  before, a resume reviewed with the default `auto`); `ccx resume --review X` still overrides it. Run records carry
  `review_mode` (a review fix round keeps the setting of the run it fixes; older records count as `auto`).
- eval seven_func: every check runs with a fresh hub under its own scratch dir and refuses to start when its
  environment would point at the person's hub; its verdict reads rows only from that hub, by task or by label and
  start time. The resume check records `killed_after_s` right after the kill (it included scoring and the resume
  before) plus `resume_s`, and reports `mechanism_ok` (its `ok`: killed run unfinished, same task and session,
  label/check/review inherited, resume rc 0) apart from `task_ok` (the hidden test); its visible test now covers
  `low_stock`, so ccx's own check can catch the mistake the hidden test found.
- seven_func codex-lead: on Windows the hand-off command starts with PowerShell's call operator `&` (a quoted program path is a syntax error without it), as the agent-delegate skill already teaches.
- `ccx ui` Agent conversation page (per project, `#/conv/<project>`): the agents' board threads (`ccx say` /
  `ccx reply`), newest first, each message with who, when, to whom, `via` and its text, always escaped; read only,
  capped in size, a new message shows on the next poll. Two new to-dos on the home page: a thread stopped by the
  machine-message cap, and a message that asks the person (`@person` in its text as a plain mention, not in code; the
  board's `AGENTS.md` rules say so: projects set up earlier re-run `ccx board --init` to get that line). Both link to
  the thread.
- `ccx ui` reply: the person answers a thread from the page, through the same prepare -> confirm (one-time nonce)
  as the other buttons; at most 4000 characters (longer is refused, never cut); written by the board code as one
  message from the person, `via: ui`, never run. It clears the stopped-thread to-do by the board's own rules.
- `ccx q accept <id...>` (or `--all-ready`) lands the pieces a `ccx q run` left on worktree branches: it merges them
  one at a time in dependency order into the branch the project has checked out, runs the joint check (`--check`,
  else each piece's own) after each merge and rolls that merge back when it fails. A merged piece gets the lead's
  verdict, as `ccx q done --ok 1`, and a `q_accept` ledger row. Pieces that are not done (running, failed,
  no_changes, review failed), whose review is still running, that have no evidence (no passed check, review or
  verdict, and no `--check` here) or that wait on a piece not accepted are refused, each with the reason. A conflict
  aborts that merge and skips what waits on it; the other pieces still land. A run you rejected (`ccx verify --ok 0`)
  is refused, even with `--check`. When a rollback does not go through, or the joint check leaves edits in tracked
  files, the batch stops and nothing more is merged on top. A worktree piece given `ccx q done --ok 1` before its
  branch was merged still shows as `unmerged` and can be accepted (`q done` says so). It never pushes and never merges into
  main or another protected branch without `--into-protected`. `--dry-run` shows the plan. The merge steps of
  `ccx autonomy merge` are now shared helpers (its behaviour is unchanged).
- `ccx q ls` prints one line per piece by default (id, state, agent, seconds, $, then what to do next). A worktree
  piece that has not landed shows as `unmerged` with `next: ccx q accept qN`. `--long` prints the old JSON (anything parsing `ccx q ls` as JSON must add `--long`). The
  `q run` summary points `unmerged` / `waiting` pieces at `ccx q accept`.
- `ccx q add --dep 1` means q1 (before, a bare number was an unknown dependency). `ccx q done` takes several ids;
  with `--ok 1`, each needs a passed check or review of its own, or a `--note "<id>: ..."`.
- skills/agent-delegate: a short pipeline section. Hand off independent pieces with `ccx q`, collect them with
  `ccx show --any --wait`, and land finished ones in dependency order with `ccx q accept` while the others run.
- First delegation: a person at a terminal (no lead tool detected, or `--from user`) who names `--to` gets a task
  routing calls too small delegated anyway, on the cheapest rung, with one stderr line saying doing it yourself
  would be cheaper (`route.cheaper_self`); a lead's call is still refused as before. README, docs/install and
  `ccx setup` now suggest the same first command, one a lead's call delegates too.
- Environment failures (the agent CLI's own launcher could not start, seen in its stderr: ShellExecuteExW /
  CreateProcessWithLogonW / orchestrator_helper_launch) end the run as `kind: env` with a fix hint: no climb to a
  pricier rung, no retry, not learned from. The sub-agent's summary and generic "CreateProcess failed" lines do not
  count, so a task about process code still climbs. `ok` is false whenever the status is blocked or failed, in
  `ccx run` and `ccx selftest` alike (exit codes unchanged). A foreground `ccx run` / `resume` on a terminal prints
  one progress line to stderr about every 30 s (`CCX_PROGRESS_SEC`); a lead's piped call gets none.
- `ccx setup` without a terminal shows every remaining step as the exact command (`ccx init --hub`, `ccx sync`,
  `ccx sync --apply`, `ccx doctor`, the first delegation) and changes nothing; a CLI that is not logged in skips the
  selftest (also with `--yes`) and its login is listed first at the end.
- `ccx doctor`: the login row shows the real status line and the login command; the closing lines list what to do in
  order (logins, `ccx init`, then sync); "Codex as lead (sandbox)" is one info line unless `--codex-lead` (or Codex
  runs doctor). The recap after an auth failure points at the login.
- On a terminal, `ccx run` / `resume` / `route` end with two or three plain lines (result, cost, next command);
  piped output is the same JSON as before. `ccx route` labels follow `ui.lang` (English unless set to zh).
- `ccx undo` is listed under Everyday, `--apply` has help text, and a run that changed nothing says so in one line;
  when git cannot list the run's files (base commit gone) it reports `git_error` instead.
- Routing: a one-line edit ("add a line ... to README.md") no longer scores standard dev (T2); it starts on T1.
  Briefs that also carry hard, design or critical work keep their tier, and the pull-down never makes a brief T0.
- README (EN + ZH) states the same rule for the first command: from your own terminal `--to` delegates even a very
  small task; a lead's call still gets it turned back.
- `ccx demo` (also `ccx ui --demo`): `ccx ui` on made-up data in a new folder of the system's temporary folder, no
  account, offline: two projects, runs in every state (the review card with a real snapshot diff and a file mismatch,
  a running run, an environment failure), a three-piece queue with one unmerged piece, a board thread stopped at the
  machine cap and an `@person` question, a month of ledger costs. Marked "demo data" on every page; your hub and tools'
  folders are untouched; a button that would start an agent only shows its command; the folder is removed when the page
  closes or the export is written (`--keep` and `--dir` keep it; `--dir` takes only a new or empty folder or an earlier
  demo). The same data is the headless smoke test `tests/test_demo.py`.
- `ccx ui` switch-lead panel (project page and under a task's history): the current lead, when each lead worked (from
  `.ccx/handoffs/`), and "Continue with Codex / Claude" (DeepSeek where `dsh` is installed). It runs `ccx handoff --to X
  --by <current> --cwd <project>` after the usual second click, from the current lead's conversation file when it is
  there (`--from-transcript ... --no-model`), and shows the handoff file and the one line to paste into the other tool.
  Without that file the page says, before and after, that the handoff is a blank template to fill in first.
  The task timeline shows who was leading and each switch.
- `ccx handoff --cwd DIR` (the project folder; default the current one); its answer carries `paste`, the line to give
  the incoming lead (for dsh and gemini, which show no handoff at start-up, it tells them to read the file).
- New setting `defaults.focused_retry` (default false): when ccx's `--check` fails after the sub-agent said done and
  the next rung is on the same agent, that attempt continues the same session with the failing command and the last
  ~2000 characters of its output, told to fix only what fails (re-running only the failing part when the check's command can select it). Without a session id it starts fresh as before; the
  escalation ladder is unchanged. Off until a measured round shows it does not lower the right-rate.
- Independent review: the brief says ccx already ran the acceptance check ("You need not run it yourself", with the
  end of its output when ccx has it), and a Claude reviewer is asked for one plain git command per Bash call. No new
  permission: in r6a the refused reviewer calls were compound reads (`| head`, `cd && grep`), not test commands.
- `ccx -h`: show and q join Everyday; where, projects, intake, init, uninstall, repair and agents move to a new
  Advanced group; trial, ab, bench, improve and namecheck move to a Developer group listed last. Every command is
  still callable.
- `ccx ui`: a run that stopped on an environment failure (`kind: env`) shows how to fix it (in the page's language),
  `ccx doctor`, and `ccx resume` once fixed, instead of "Try again". An empty overview says what to run first (the same first delegation as README and `ccx setup`) and,
  once this ccx has it, `ccx demo`.
- `ccx sync` dry run: a missing Codex `config.toml` is one line ("will create ... with the hook block") instead of an
  "add hook block" line plus "nothing to import"; a file that does not exist yet says "create" rather than "update
  managed block". A community lead (dsh) found only inside its installed app, not on PATH, is no longer connected by
  default (one optional note instead); one connected before keeps its block, and `ccx uninstall` still removes it.
- `ccx doctor`: rows about ccx's own workings (python, tiers.toml, ccx config, hub format, hub layout, routing prior,
  tier policy, hook timeouts) show only when they are not ok, or with the new `--verbose`; one line says how many
  were left out. The task-routing skill's docs now point to `ccx doctor --verbose` for the "routing prior" row.
- eval (hold-out, batch): a finished unit's stream is moved with shutil.move, so a work dir on another drive than the repo (temp on C:, repo on D:) no longer fails every unit with WinError 17; a failed move is recorded in the audit instead of losing the unit.
- report / ui / stats: the saving estimate prices only the task-sized part of the sub-agent's tokens (fresh input
  and output, minus its start-up: cache reads and writes, and the ~20k fresh tokens a Codex run reads to start) at
  the lead's price; the old figure is kept for comparison as `saving_old_model` (not an upper bound; left out when
  a trial measured the saving). `ccx ui` ("Is it worth it"), `ccx report` and `ccx stats --summary` show the spend first and the
  estimate after it, labelled "model estimate; measured totals so far about even" with a link to docs/measured.md;
  `ccx stats --summary` gains `spend` and `saving` (the old `totals` keys stay). `ccx -h` no longer promises savings.
- run: a write run with no `--check` prints one reminder line on stderr; stdout and what ccx does are unchanged.
- docs: the README's first screen is the one job (a checkable chore from Claude Code to Codex on a cheaper model)
  with a self / built-in sub-agent / ccx table of round-5 dev-set ranges (hold-out pending) and a quick start with
  `--check`; the four best-case numbers moved to docs/measured.md. The FAQ compares with Claude Code's built-in
  sub-agent and no longer contradicts `ccx discuss` / `ccx send`; the plugin marketplace says five skills.
- `ccx ui`: a finished write run's card has "Undo this run" next to the diff (`ccx undo <id> --apply`, prepare and
  confirm like every button; it starts nothing, so it also runs in `ccx demo`), and a run that still fails its
  independent review has "The review is wrong: accept" (`ccx verify <id> --ok 1` with a note). A text meant for your
  lead is labelled "paste this to your lead", not "command".
- One order for a worktree queue piece in `ccx q ls` and `ccx ui`: the verdict first, then the merge. `q ls` prints
  `next: ccx q done qN --ok 1, then ccx q accept qN` until a verdict is in; the page says the same before the verdict
  and shows a "Merge into the project" button (`ccx q accept`, in the background) after it. `--cwd` now works after
  every `ccx q` subcommand, and `ccx q --cwd DIR done ...` no longer loses DIR.
- `ccx -h` lists the person's commands; `ccx -h --all` lists every group, with peek / board / say / reply under
  "Between agents" (all still callable). `ccx run -h` groups the routing rubric and coordinator options under
  "advanced". Help text for `verify --ok`, `reply`'s id and `--from`; `ccx demo -h` has a description, and `ccx demo` /
  `ccx ui` print `next: open <url or file>`.
- Naming: the Chinese page and docs call the lead 主导 everywhere; `ccx handoff --to/--by deepseek` means dsh, and the
  page shows "DeepSeek (dsh)" (`ccx run --to deepseek` is still the deepseek provider).
- The overview: each waiting item says first what you need to do, with a colour per kind (your call, check the
  result, a question for you), then the agent's own words; count badges are neutral; each project card says who leads
  with a link to its switch-lead panel. After a verdict the side panel moves to the next waiting piece ("Next
  waiting", keys j / k). Times past two days read in days and weeks; a machine failure with no reason shows no empty
  brackets; the queue's top box says "Work queue: N pieces" instead of a quote you never typed.
- `ccx ui` "Undo this run" lists the files `ccx undo`'s dry run would put back and move aside, and refuses (prepare
  and again at run) when that goes beyond the files the run left changed (a later commit, your own edits, another
  run's work) or a run going on from it is running: `ccx undo <id>` in a terminal shows the list first. "Merge into
  the project" runs `ccx q accept --dry-run` first, so a refusal such as a protected branch shows on the page. On a
  queue piece whose review failed, "The review is wrong: accept" and "I'll handle it" are `ccx q done` verdicts on
  the piece, so it can be merged next.
- Hold-out confirmation run hc1 (10 tasks not used while building ccx, 3 rounds): report in
  docs/research/2026-10-29-hc1-holdout.md, the README hold-out row filled with its limits, STATUS rewritten as one
  page, per-PR notes #119-#177 folded into Unreleased.
- `ccx ui` has a new page, "Measured & where tokens go" (read only). It shows the published numbers (hold-out and
  round-5 tables with their limits, from `ccx/data/measured.json`; the hold-out's external-repository rows as their
  own table; a test checks every cell, by arm and run, against the tables in docs/measured.md and measured.zh.md),
  your own runs from your ledger (labelled not a controlled comparison), one ledger across Claude and Codex grouped
  by task with each run's own child sessions (Codex `codex_children`, Claude `<session>/subagents/*.jsonl`) and their
  share (a resumed or continued run shows only what its children added; a Claude session used by several runs is
  split by each run's time window; the share is not capped), and, when opened, a lead conversation's per-part
  re-read and cache breaks from the same functions as `ccx lead --breakdown` / `--cache`. Two new read-only
  endpoints, `/api/tokens` and `/api/leadcost`, capped in size. ccx's run behaviour and defaults are unchanged.
- README: one line on the one ledger across vendors (every sub-agent run and its own child sessions; checked live
  2026-10-30 with codex-cli 0.164.0) and what Claude Code's own `/context` and `/cost` already show.
- `ccx lead --cache` (Claude): a turn counts as a cache break only when it read at least 20k fewer tokens than the cache
  held after the last turn (its cache reads + writes) and under 90% of it, and a reply logged twice (same time, same
  cache write) counts once: a turn that merely adds a big tool result is no longer called a break. Codex breaks read the
  effort too: an effort change is named ("effort changed low → high") and a break caused only by it is marked
  `effort_only`. `causes` now groups model switches and effort changes without their from/to names.
- `ccx lead --breakdown` (Codex): the developer message is split by its blocks (skills, Memory, permissions,
  collaboration mode, app context, ...), with advice when the skill list is over 2k tokens; MCP servers grouped
  under a `mcp__<server>` namespace are named by the server. An MCP server is advised off only when it was never
  called in the session (each MCP part now carries `calls`).
- The per-turn context hint (`ccx turn`, `ccx lead --hint`) is for the lead only: nothing inside a ccx sub-agent
  (`CCX_DEPTH` > 0).
- Wording: the "~93k start-up" of a sub-agent run is its whole input (a fixed prefix, Codex ~18-25k and Claude ~13-15k,
  re-sent on each of ~5 requests), fixed in code comments, docs/measured, the project-manager skill and config comments
  (the then-current docs/STATUS lines still said "start-up ~93k" and were left to the release update); 5000 Chinese
  characters of shared context are ~2.2-3k tokens, not ~1.2k. At that point the task-routing priors carried a TODO for
  Fable's price (no pricing source was in the repo yet).
- Experimental `[subagent]` switches in `config/tiers.toml`, each at today's behaviour until measured: `codex_memories =
  false` adds only the three Codex memory settings of the eval clean room to every Codex rung (never
  `--ignore-user-config`); `clean = true` gives Codex/dsh an empty per-run HOME in the hub (logins, git config and
  existing toolchain homes stay pinned; on Codex only `~/.agents/skills` goes, CODEX_HOME's AGENTS.md, skills and
  memories stay), Claude `--disable-slash-commands` and `--setting-sources project,local` (MCP as the run asked), one
  prompt line on the summary's language, and the Agent tool only with `--parallel`; a `--fork` run is untouched;
  `codex_lean_tools = true` turns off web search, image generation and goals (and apps/plugins on OpenAI's server) for
  write runs, read runs keep web. run.json records `subagent_switches`; a ledger row names the ones away from the
  default. Off, a sub-agent's argv, env and prompt are unchanged (golden test).
- `scripts/eval/r5.py`: daily-config arms `ccx2daily`, `ccx2daily_nomem`, `ccx2daily_clean`, `ccx2daily_leantools`
  (ccx2's lead; sub-agents in a per-unit Codex home with copies of the person's memories, AGENTS.md and skills and the
  eval home's login, never their auth, credentials, keys, config, sessions or logs: text files only, links and
  Windows junctions followed and filtered; a refreshed login is written back to the eval home, so these arms need
  `--jobs 1`; one `[subagent]` overlay per variant in the unit hub). Rows record the copy's sha256 and `sub_usage`
  (sub-agent tokens per class); the audit records daily sub-agents' skills instead of failing them; `summary` applies
  the fixed B3 rule (`b3_rules`). `daily-check` builds one daily home in a temp folder, lists it, removes it. Plan and
  rule: `docs/research/2026-10-30-b3-lean-switches-plan.md`. No measurement was available when these arms were added.
- `scripts/eval/daily_home.py`: on Windows every daily arm's per-unit Codex home gets `[windows] sandbox =
  "unelevated"` in its config.toml (replacing the person's own `windows.sandbox`; nothing new elsewhere). A fresh home
  has no `.sandbox-secrets` for Codex's machine-wide elevated sandbox accounts, so its setup helper needed UAC, was
  cancelled unattended and every command failed (codex-cli 0.164.0); re-running setup would rotate the shared accounts
  and break the other homes. Rows record `daily.windows_sandbox` (fingerprint `isolation.daily_windows_sandbox`),
  `daily-check` and `run --dry-run` show it. Limitation: the person's real setup uses the elevated sandbox; the daily
  arms compare the switches with each other under the unelevated one.
- `scripts/eval/r5.py` (B3 eval, report-only; ccx itself unchanged): the B3 rule's median is now the true median
  (`statistics.median`; m1h2 must be re-summarized, its earlier median was the upper middle), and `b3_rules` adds
  paired statistics next to the registered rule: share of pairs lower, per-pair ratio median, total ratio, seeded
  pair- and task-cluster bootstrap 95% CIs of the ratio of medians and `token_effect` (consistent / not shown). Pairs
  whose units ran on different daily snapshots are left out and listed, and any such pair turns a pass into Unknown.
  `summary` / `export` read several `--results` files and `--tag` more than once. `run` freezes the daily setup once
  per invocation, adds `--arm-order balanced` (a Williams design, base-first counts in `--dry-run`; `shuffle` stays
  the default), records `switches_applied` per ccx run (derived Codex flags: run.json has no argv), keeps
  `hidden_failed`, the hidden pytest output and the byte-exact final diff of every unit that is not right, and lists
  new real hub ledger rows with whether they belong to a unit.
- Repository hygiene (P1-1): the one screenshot that showed a personal path (`docs/assets/ui/level2-zh.png`, not
  referenced anywhere) is removed and two scrubbed data lines in `docs/research/data/2026-10-25-r3.json` lose a
  project-folder name; `tests/test_repo_hygiene.py` now also flags e-mail addresses (placeholders such as example.com,
  *.invalid and GitHub noreply allowed; `git@` and `noreply@` at any host), Windows machine names
  (`DESKTOP-`/`LAPTOP-` plus 6–8 characters with a digit), Claude Code scratch and project folders
  (`Temp/claude/<project>`, `.claude/projects/<drive>--<folder>`), any drive path in `docs/research/data/`,
  URL-encoded forms, UTF-16 files and the printable strings inside images, and tracked local-state files at any depth
  (`.claude/`, `.ccx/`, `.codex/`, `.ccx-worktrees/`, `_site/`, `*-test-log.txt`, `*.ccx-backup-*`, `*.local.*`;
  `.gitignore` gains `*.local.md`). A new `hygiene` workflow runs that file on every push, docs-only ones included, and
  on pull requests. The patterns describe shapes only, never a real name, address or path. Git history is not
  rewritten: what it still holds is listed for the maintainers to decide on.
- One description everywhere (P1-2): "Claude Code, Codex and DeepSeek as each other's lead or sub-agent; Gemini CLI
  only as a sub-agent adapter, not run for real" now also in `ccx -h`, AGENTS.md, the plugin marketplace entry,
  docs/install, the website (both languages: hero, agent chips, the work-in-progress note now quotes the hold-out
  run instead of "v0.4", feature card 1, `ccx discuss` ran for real, FAQ, footer) and the banner / social-preview
  images (`scripts/make_assets.py`: third chip DeepSeek, "all lead · all work"). README no longer hard-codes
  "This is v0.5"; the one "v0.4" left in the landscape report reads "0.4.0 at the time". Version numbers unchanged.
- Experimental marks (P1-3): the five main paths that have not run for real are now called experimental where
  they are described, not only in STATUS: Gemini CLI (README table, features, FAQ), a real quota stop (features,
  step 5), macOS and Linux (README: CI only), the Codex plugin installed from a GitHub address (install), and
  `ccx intake` against real GitHub (features, intake). README (both languages) lists the five in one sentence under
  "Who works with whom", as the main ones, and points to STATUS for the full list; the quota sentence in the FAQ and
  the `install.sh` line are marked too. STATUS itself is unchanged: the lead session edits it at release time.
- Follow-ups to #185, which merged first: the website's hold-out sentence uses the agreed wording again ("not seen
  to be less right", not "as many right"), AGENTS.md lists Gemini CLI among the tools that read it, and #185's change
  note names the social-preview text it really has.
- Spend only until a saving is measured (P1-4): `ccx ui`'s month line and the `ccx report` page (also the website's
  sample dashboard) no longer show the model's saving estimate. Without a `ccx trial` measurement the dashboard says
  "Saved: not measured yet" with a link to docs/measured.md, the report's saving tile reads "not measured yet", and
  the per-run "est. saving (model)" column is gone. A measured saving is shown as before. The data is unchanged:
  `summarize()`, `ccx stats --summary` and the JSON `ccx report` prints still carry the labelled model
  figure for scripts. `ccx report -h` says so; the lead tile's "one model rung down" figure is labelled an estimate.
- Maintenance page (P1-8): `docs/maintenance.md` (and `.zh.md`) for whoever picks ccx up after a pause: where the
  state is written down (STATUS, CHANGELOG plus `changes/`, DECISIONS, the research index), known issues and the
  experimental paths, every switch that ships off with its default and the evidence for keeping it off, how to run
  an evaluation (plan first, `--dry-run`, clean room, a quiet machine, scripted summaries, publish what went against
  ccx too) and how to release. Linked from the README's "More" table.
- Open-source front (P1-7): the research index (both languages) gains a "Main limit" column, one line per report
  taken from the report's own limits; CONTRIBUTING (both languages) links the maintenance page and states two rules
  (no command or option is removed, and paths not run for real are called experimental) and how personal data is
  checked; the pull-request template asks about personal data and what a changed command kept; the bug template no
  longer shows ccx 0.3.0 as the example version and asks which tool led and which took the work.
- The rule "keep the core" (no command or option removed; unverified paths called experimental where described)
  is now written in AGENTS.md and DECISIONS too, not only in CONTRIBUTING.
- Tests: `test_verify_builtin_learns_ability_and_real_cost` wrote its sub-agent transcript with a fixed
  2026-10-24 timestamp, which fell out of `verify --builtin`'s 7-day window on 2026-10-31; it now uses the current time.
- B3 ruler (`ccx/reqstats.py`, display and accounting only): a Claude or Codex sub-agent attempt now records how
  many requests its own conversation made and the input of each one (Claude: its stream's assistant messages, once
  per message id, Agent-tool helpers left out by `parent_tool_use_id`; Codex: the session's `token_usage_record`
  lines since the attempt began, codex-cli 0.164; children write their own files), as `requests`, `first_input` (a
  fresh session's first request: the start-up prefix), `input_per_request`, `prefix_tokens` (median) and
  `request_inputs` in run.json; the ledger row carries `requests`, `prefix_tokens` (mean a request) and
  `first_input`. `ccx ui`'s "Measured & where tokens go" page shows them on each run's line and per agent; older rows
  and gemini / dsh runs show nothing. Nothing a sub-agent is told or started with changes.
- `scripts/eval/r5.py` (eval only; ccx itself unchanged): new task set `--taskset polyglot`, 30 Python exercises of
  aider's polyglot benchmark (Exercism, MIT), an outside benchmark with a difficulty spread, chosen without looking at
  any solution (`scripts/eval/polyglot_selection.json`: pinned commit, licence, rule, each exercise's reason). A unit
  gets only the solution stub in a fresh repository; the brief is the exercise's instructions plus an aider-like
  addendum; the exercise's tests are the hidden test, run in a fresh folder that receives only the solution files.
  Default arms self, ccx2, direct; preflight, canary, ledger and paired statistics are the existing ones. Every
  exercise unit keeps its final diff. Plan: `docs/research/2026-10-30-polyglot-slice-plan.md`.
- Writers that start side by side (`ccx q run`, `ccx batch`) no longer fail now and then while getting their
  worktrees: `git worktree add` reads every worktree already registered, and one that another `worktree add` was
  still creating has no `commondir` yet, so git stopped with "failed to read .git/worktrees/<name>/commondir"
  (seen on Windows CI: the second writer of a `q run` came out `failed`). Threads of one ccx now add their
  worktrees one at a time (one lock per repository, its linked worktrees included). Against another ccx process
  (e.g. `ccx run --bg --worktree` side by side) only a retry helps: the same error, known by its path in any
  language, is tried again up to 3 times on the branch git already made. Tests: `tests/test_worktree_race.py`; the
  queue end-to-end test now prints why a piece failed.
- Test fix: `tests/test_ui_tokens.py` period test used "now - 60 s" as a run of today, which is yesterday in the
  first minute after midnight; it now uses one fixed time for the records and the queries.
- `[subagents] fork_turns` (experimental, default `"all"` = unchanged): `"none"` adds one sentence to a `ccx run
  --parallel` native Codex run's brief asking it to start its own sub-agents with `spawn_agent(fork_turns="none")` and a
  self-contained message, so children stop re-reading the parent's history on each request (codex-cli 0.164.0
  parameter). Claude pieces, runs without `--parallel` and `--subagents off` are untouched; such a run records
  `parallel_fork_turns` (`all` / `none`, `parallel_fork_turns_moved` after a move to another agent). Off until
  measurement M3.
- `[shared_context] dedupe` (experimental, default `false` = unchanged): `true` leaves out a "Settled" sentence of the
  shared work context that already stands whole in one of the person's asks shown above it; nothing else is cut and the
  default size is unchanged; how many items are shown is decided on the text without dedupe. The run's `shared_context`
  record carries `est_tokens` whenever the block is attached (rough tokens of the block), and `deduped` /
  `deduped_chars` when the switch is on. Off until measurement M5.
- `ccx batch --merge` (experimental, off by default; `--no-merge`, `[merge]` in tiers.toml, `ccx/merge.py`): small
  write pieces of one batch (same folder, agent, model rung or tier, worktree and namecheck; each with `minutes` <= 5;
  no common declared `paths`) run as one run of up to 5 pieces / 15 minutes, never escalated and without sub-agents
  of its own. Each piece is judged on its own (its check, else its own `[id] done|partial|failed` summary line, else
  `unconfirmed`), keeps its own entry in `results` (`merged_run`, `merged_with`, `piece_state`) and `ccx undo <run>
  --piece <id>` for its paths. Pieces not done get one follow-up in the same session, then a run of their own on the
  usual ladder; after a quota / login / stop / timeout nothing more starts (`not_run`). Follow-up and spun-off runs
  record `merge_of` (run.json and ledger) and a `merge` ledger event lists each piece's outcome. Without the flag
  `ccx batch` is unchanged. Off until measurement M4.
- `ccx init --hub <folder>` no longer switches this machine to another hub without a word: when
  `~/.ccx/config.toml` already names a different hub (or does not parse, so the hub it meant is unknown) it stops
  with exit 1 and prints the hub in use, the one asked for and what to do; `--force` (new) switches (nothing in the
  old hub is moved or deleted). The same goes for `--snapshot` / `--external-sync` that would replace a
  `layout.toml` with different content. The same hub again (on Windows in any letter case) works as before. The
  install scripts pass it on (`install.ps1 -Force`, `install.sh <hub> --force`). `ccx setup --hub` names the hub it
  replaces and asks first; `ccx setup --yes` does not switch hubs (it stops and prints the `--force` command); its
  step-by-step commands off a terminal add `--force` when needed.
- Fable 5.1 has a price: `[prices.fable]` in the task-routing priors ($10 input, $50 output, cache reads $0.25 per
  1M tokens; cache-write multipliers as for the other Claude models, not checked for Fable), and `fable` and
  `claude-fable-5-1` map to it. Before, a Fable run had none: its cost in the ledger and the prices in
  `ccx lead --breakdown/--cache` came out unknown or $0. Fable 5 (`claude-fable-5`) stays unpriced (its cache-read
  price is not known here), and `ccx lead` suggestions still do not list Fable as a lead model. Source: the Claude
  API model table bundled with Claude Code 2.1.309 (cached 2026-10-06); verify against the pricing page.
  Hubs with their own copy of the task-routing skill get it after `ccx skills install`.
- B3 result report (docs/research/2026-10-31-b3-lean-switches, both languages): the three `[subagent]` lean switches
  keep their defaults and stay experimental. `codex_memories = false` Unknown (all conditions pass on 29 clean pairs,
  one pair on a different daily snapshot); `clean = true` Fail (3 hold-out pairs lost, at most 2 allowed);
  `codex_lean_tools = true` Fail under the registered rule on the 30 clean pairs (right 29 vs 30), read post hoc as
  undecided because 20 of the 50 registered pairs are missing. Medians fell but the paired statistics show no
  reliable saving; no re-run, stated as a decision beyond the rule. DECISIONS, config/tiers.toml comments, features,
  measured and the research index point to it.
- `routing.small_self` (P0-6, default `false` = unchanged): `true` makes `ccx route` / `ccx propose` advise
  `do-it-yourself` for a task the lead estimates at most `routing.small_self_files` (1) source files by `--files`
  (else the files the brief names), instead of delegating it; output `small_self: {applied, files, files_from, why}`.
  Not when the person picked a tier, `--needs` asks for what only ccx gives, the lead's context reaches
  `lead_ctx_large`, or the lead's quota reaches `routing.small_self_quota` (0.9). `ccx run`, the rung, ladder and
  tier plan are unchanged. Off until a hold-out round (self / ccx2 / ccx2+small_self) backs it.
- `scripts/eval/r5.py` (eval only): six fixes found while checking the B3 result. `run --wait-quiet MINUTES` waits
  for other heavy work on the machine to finish, before the checks and between units (two quiet checks in a row after
  a busy spell; recorded in `preflight.json`), instead of running on with `--force-unclean`; the unit that overlapped
  that work stays not env_clean. Each run keeps its evidence in its own `<results>-artifacts/<UTC start>Z/` folder
  (`artifacts.run` in the row), apart from an aborted run's. `sub_usage` sums the sub-agents' `requests` from the
  ledger (`sub_req=` in the run log, with how many runs said). Pairs left out as not env_clean are said even when both
  sides lost alike, and a B3 rule on fewer pairs than the 50 registered prints "registered 50 pairs, counted N"
  (report-only, results unchanged). `--include-unclean` help says neither rule counts those rows. The B3 plan gets an
  amendment: its "2–3 pairs lost" clause was not a second threshold, and its 50 extra units were not run.
- `ccx demo` (P2-2): the demo's finished hand-off now has its full receipt — ccx's own before/after snapshots (so the
  card shows the files actually changed and the diff), the check, and the independent review with its cost (the
  receipt is the run plus its review, $0.0051); the reviews are recorded as `ccx/review.py` records them (ephemeral
  runs, caller `ccx-review`, so like real ones they are not on the board or the token page). Every demo run carries
  per-request numbers and one Codex run a helper session, so the "Measured & where tokens go" page has every part. A
  new smoke test renders the demo for real in a headless Chrome, Chromium or Edge when one is installed (overview,
  token page, one receipt with its cost) and is skipped otherwise (`CCX_TEST_BROWSER` makes it required).
- PyPI page ready (P1-6): `pyproject.toml` gains classifiers (Python 3.11–3.13, as CI runs), keywords and project
  URLs; the license is the SPDX string `MIT` with `license-files` (the table form is deprecated in setuptools, which
  now needs >= 77 to build); the data-only folders `ccx.data`, `ccx.ui_static` and `ccx._hubseed.mcp` are listed as
  packages, so the build no longer warns (the wheel's file list is unchanged). README.md, the long description, uses
  absolute links and images, since PyPI resolves no relative path; `tests/test_packaging.py` keeps it that way. CI's
  package job also builds the sdist and runs `twine check --strict`. docs/maintenance.md: how to upload to TestPyPI
  and PyPI, and where the token goes.
- Maintenance page (both languages): a known structural limit, evaluation and development sharing one machine and one
  account. It lists what happened to one round on 2026-10-30, in order: four failed starts (checkout moved, script
  deleted with a session's notes, a busy machine, the shared quota running out) and a fifth start that ran to the end
  but was all unclean. Then what helps on one machine (separate clone, scripts in the repository, `exit=` in the log,
  `--wait-quiet`, no start with `--force-unclean`) and the move: a second machine or a cloud session with its own login,
  in four steps.
- CI: a pull request runs Windows 3.11 + Ubuntu 3.13 and the package check on Ubuntu; a push to main (beyond
  docs), a version tag or a run by hand runs the full matrix (3 OS × 3.11–3.13, package on 3 OS); pushes to other
  branches no longer run (their PR does). Job names no longer carry the matrix's `full` flag, and a new `ci-ok` job
  passes only when every job passed, so branch protection can require that one check. Each main commit keeps its
  own full run (one concurrency group per commit). Pushes to main that touch only `skills/**/SKILL.md` now run.
- CONTRIBUTING (both languages): a test rule (time comes in as a `now` parameter, no written-out dates measured
  against a window, concurrency tested with a fixed order of events, assert on what happened, not how long it
  took; examples #193, #190) and who checks main's full run after a merge.
- Help regrouped, nothing removed (B2): `ccx -h` lists only the everyday commands (setup, doctor, run, ask, resume,
  stop, undo, verify, show, q, ui, mem, handoff, lead, demo). New `ccx advanced` prints every group (same as
  `ccx -h --all`); the Advanced group now holds the hub, several-projects and install commands (init, projects,
  where, intake, sync, config, uninstall, repair, agents). New `ccx dev` lists the developer commands, and
  `ccx dev <command> ...` runs one exactly as `ccx <command> ...`. Rarely used options of `ccx resume`, `ccx verify`
  and `ccx lead` sit under an "advanced" heading in their help. Every command, option and positional keeps its name
  and parses as before: `tests/data/cli_surface.json` froze the full list (with each option's dest, choices and
  default) and `tests/test_cli_surface.py` fails if any of it disappears or changes.
  The top description no longer says ccx routes to "the cheapest agent".
- README demo (P2-1): the animated terminal at the top of the README now tells "hand-off → receipt" in about 15 seconds:
  `ccx route` picks a model, `ccx run --to codex` does the task in one attempt, the receipt shows the check ccx ran
  again, another vendor's review and the cost (review included), and `ccx ui` shows the same receipt. Still generated
  by `scripts/make_demo.py` from stand-in CLIs (the check is a real `python -m unittest` on the files the stand-in
  wrote), and marked so. `docs/assets/demo-script.md` (EN + ZH) is a 60-second script for recording it for real.
- `ccx ui` screenshots (P2-3): `scripts/make_shots.py` takes them from `ccx demo`'s data with a headless Chrome or
  Edge (1440×1000, by route, language and theme; a scrolled view is a taller render cut and given its sidebar back)
  and refuses to write a shot whose page text shows a local path. New English shots (overview, a hand-off's receipt,
  the decision card, projects and spend, where tokens go), the Chinese month board retaken without the removed saving
  estimate, outdated shots removed; README and the website show two each. The page's "1 tasks" now reads "task(s)".
- Research: verdict audit (`docs/research/2026-10-31-verdict-audit.md`): on the evaluations' 565 ccx units, after
  #158 8 of the 209 receipts that said right failed the hidden tests (3.8 %, above the 2 % bar; before #158 18/267,
  6.7 %); all 8 a passing check that did not test what the hidden test asked; 47 of 51 receipts that said wrong
  were right.
  `scripts/research/verdict_audit.py` recomputes it read-only; scrubbed per-unit rows in `docs/research/data/`.
- Research: dogfood (`docs/research/2026-10-31-dogfood.md`, real use, not a controlled experiment): the real hub's
  ledger for 10-24 to 10-30 has 283 runs ($8.17), only 5 of them (3–5 tasks) real work outside ccx's own tests;
  `scripts/research/dogfood.py` prints counts only. README links both.
- Architecture picture (P2-6): `docs/assets/architecture-*.svg` (from `scripts/make_assets.py`) now shows Claude Code,
  Codex and DeepSeek each leading or taking work, the receipt ccx writes for every hand-off (cost, whether the check
  ran, the review, verdict, undo) into the ledger, shared memory and the shared working context, and `ccx ui` with the
  receipts and where tokens go; Gemini CLI and the providers through Claude Code are footnoted as not run for real.
  The README shows it.
- Receipts say what a passed check covered (P1-10, display only; `ccx/coverage.py`): a write run's `check` record
  gets `covers` — the test files its pytest / unittest command names (folders expanded via git, pytest's file names;
  `unknown` for other commands), `filtered` (`-k` / `-m` / `--deselect` / node ids), and which of them the run edited
  (`edited`, `basis_changed`, a `conftest.py` above them included), only added tests to (`added_to`) or wrote
  (`written`, `own_tests_only`). The result's `check.covers` / `check.basis_changed`, the recap line
  (`check=passed (covers: …)`), `ccx show`, the queue's evidence line, probable verdicts and the ledger's `check`
  (`covers_n`, `basis_changed`, `own_tests_only`, `filtered`, `added_to`) show it. The verdict rules are unchanged.
  agent-delegate tells the lead to read edited tests first.
- A pytest `-k` / `-m` expression written without quotes (`-k undo or verify`) is quoted before the check runs
  (cmd.exe and POSIX shells alike); the record keeps the command as written and what ran (`ran`). Two P1-10 audit
  units were judged "not ok" because the shell split it (exit 4).
- A read run that says done / partial but answers nothing (an empty summary or a placeholder such as "done", with
  nothing in open_questions / next_step; `ccx discuss` rounds left out) is kind `no_answer`: not ok, exit 2,
  `needs_lead` and a hint to ask again on a stronger tier (a one-off `ccx ask`: ask again; it exits 2 and shows `kind` /
  `hint`) (install walkthrough: README's first example on T1 came back empty 4/4 with an ok receipt). The queue, lanes
  and probable verdicts treat it as not done; `ccx ui` (owned elsewhere) still shows it by its status.
- Review rubric (P1-10, `[review] coverage_rubric`, on by default): the reviewer checks, requirement by
  requirement, whether a test the acceptance command runs exercises it; tests the agent wrote or changed count as
  its own yardstick, not evidence; the brief lists the test files the command runs and which the agent wrote,
  added to or changed (`ccx way`'s acceptance brief too), and asks for the edited pre-existing test files in one
  `[note]` (a `[must]` only when a changed assertion contradicts the task or stops testing unchanged behaviour).
  A missing test, or one only the agent wrote, stays a `[note]`. `false` restores the old sentence for A/B.
- `ccx run --effort X` without `--model` (or `--provider`) prints one line on stderr saying the effort is not used:
  the route picks the model and its effort (2026-10-31 new-machine walkthrough: `--effort medium` kept
  `codex:gpt-6-luna:low` and nothing said so). Behaviour and the JSON result are unchanged; `ccx run -h` says the same.
  The project-manager skill's cheap draft review now says `--tier T1` instead of an `--effort low` that was never used.
  docs/install: how to install without pipx (a virtual environment, macOS/Linux and Windows PowerShell).
- README: the links added in #206 (commands) and #209 (research reports) are absolute again, so the PyPI page renders it
  (tests/test_packaging.py).
- `[review] must_needs_repro` (experimental, default off; P1-10): with ccx's check passed, the reviewer is told a
  `[must]` needs `repro: <command / input and wrong result / failing test>`. `"downgrade"`: a `[must]` without it
  becomes a `[should]` (no `review_failed`, no fix round); `"confirm"`: when no `[must]` has one, a stronger reviewer
  from `[review] also` settles them once, then the same downgrade. Not applied to a change that edited
  pre-existing tests, a weak check, or safety / edited-assertion items; a downgraded pass does not count as
  a review pass (merge gate, automatic verdicts, queue evidence). run.json's `review.repro` records the mode, how
  many lacked a repro, the confirming reviewer and how many were downgraded.
- `bench/`: a public benchmark anyone can re-run. One file per task for the hold-out set (hc1, 10 tasks) and the r5
  dev set (10 tasks), written from `scripts/eval/tasks_holdout.py` / `tasks_r5.py` by `bench/make_tasks.py`
  (external tasks are pointers only: URL, commit, test path); `bench/run.py run` wraps `scripts/eval/r5.py` with few
  options (`--set`, `--arm self|ccx|builtin`, `--tasks`) and `bench/run.py table` prints the README's table for any
  results file; the published hc1 and r5 rows, scrubbed by `r5.py export`, are in `bench/results/`. The README says
  plainly that the hold-out set stops being one once published, and that the next headline needs a new one.
  `tests/test_bench.py` checks the task files against the task sets, the rows for personal data, and that the table
  still gives the published numbers. No command or option changed; `scripts/eval/` and `ccx/` untouched.
- Tests: the queue-lock tests that waited out other writers with a real thread run on a fake clock instead, the
  other writers replacing the lock file on the waiter's own thread. On PR #207's CI (windows 3.12) that thread's
  last unlink met the waiter's read of the lock file (WinError 32), the thread died and the waiter gave up; now
  no runner speed or file-sharing timing decides them. Added: a direct test of how a lock file's holder is told
  apart, and one that a lock file that stops changing hands still fails after 2 * timeout. No code change.
- Website front page (P2-4, P2-9): the headline is now "Claude Code, Codex and DeepSeek hand work to each other. Every
  hand-off comes with a receipt", with the 15-second demo under it, the hold-out (hc1) table with its limits (not
  seen to be less right, by a pointwise rule; about 30 % cheaper per success; about 3× the wall time, not faster; the
  receipt itself was wrong 8 of 209 times), and three steps to start. Honest measurement is as visible as the one
  ledger across vendors, on the site and in the README (negative results published, every number with its limits,
  the benchmark in `bench/`). The old measurement table with an extrapolated saving is gone; two card titles that
  read as "faster" and "more accurate" were renamed. English and Chinese.
- Eval: `--canary` now also runs a Codex canary when an arm needs Codex (`CODEX_ARMS`): one real `codex exec` with a
  unit's own command line (`codex_invocation`: the T1 Codex model and effort, `[permissions.codex] write`, no lean
  tools; the eval CODEX_HOME, `CCX_CODEX_ISOLATE=1`) that must run one shell command and return its output in a
  `command_execution` item; a non-zero exit, a timeout, "setup helper" or error 1223 with the launch on the same line
  (launch_canceled / ShellExecuteExW / "os error") or `ENV_MARKERS` in stderr, an error event / error item or the
  command's output, or no such output fails the preflight before any unit, unless `--force-unclean` (round pg1 lost
  13 units to a stale elevated-sandbox password). A canary that cannot run at all is a problem, not a traceback. The
  eval home is checked again after it (`codex_home_drift`, the connector / plugin catalog caches); reports carry
  `codex_canary`. `r5.py run` and `batch.py run` have the canaries on by default (`--no-canary`), so every round now
  makes one more Codex request.
- Eval, Windows: the eval CODEX_HOME must use `[windows] sandbox = "unelevated"`: elevated or unset is now a preflight
  problem (before any canary), and a new eval home's config.toml is written with it instead of copying the person's
  own setting. The canary records `.sandbox-secrets` of the eval home and the person's CODEX_HOME before and after
  (existence and mtime only, never read) and prints a loud warning when either changed.
- Eval: the eval CODEX_HOME's Windows sandbox is recorded (`codex.windows_sandbox`: elevated / unelevated / unset /
  n/a; every row's `fingerprint.codex_windows_sandbox`); `r5.py summary` and `batch.py summary` count, over the same
  rows (no `error`, clean or not, arm starts Codex), each row's effective sandbox (a daily arm's own first; `unknown`
  for a row from before the field) under `codex_windows_sandbox` and print a warning when rows ran under more than
  one value, `unknown` included.
- Codex's Windows sandbox prompt cancelled (error 1223) is an environment failure again: codex-cli 0.164.0 wraps the
  launcher's error as `CreateProcess { message: "Rejected(\"... orchestrator_helper_launch_canceled: ShellExecuteExW
  failed to launch setup helper: 1223\")" }`, and ccx skipped every line with "Rejected" as a policy refusal, so a run
  climbed to the next rung in the same session (2026-10-31 eval pg1: 13 units). Now only policy refusals are skipped
  (`blocked by policy`, any case, or the "`<command>` rejected: <reason>" shape such as "policy forbids commands
  starting with `rg`"), and the refused command's own quoted text never counts as a launcher marker. Such a run
  stops after one attempt with `kind: env`; its `env_error` keeps the error code; the hint, `needs_lead` and `ccx ui`
  say "sub-agent environment problem: sandbox authorization was cancelled (Windows error 1223)" for Codex alike, and
  that the current (elevated) sandbox mode needs one UAC approval or `[windows] sandbox = "unelevated"`.
- ccx itself no longer climbs, retries or continues after an environment failure: `ccx resume` of a `kind: env` run
  is refused (a `needs_lead` record, exit 2, nothing spent, `--bg` included) unless the new `--env-fixed` says the
  person fixed the machine; `ccx q run` treats `env` as backpressure (nothing new starts) and `restored` calls it
  `decide`; `ccx batch --lanes` starts no later piece; auto-continue and seats do not reuse that session. Kept: every
  command and option (`--env-fixed` is added), and the env run's own exit code 0. Limits: inside its one attempt
  Codex still retries by itself (about 250 s on pg1's first attempt), so each unit still spends one attempt; plain
  `ccx batch` without lanes starts its pieces in parallel as before.
- Research report on the external benchmark pg1 (`docs/research/2026-10-31-polyglot-pg1.md`, EN + ZH): on 30 polyglot
  Python exercises (one round, hidden tests, one try), a Sonnet lead delegating to Codex gpt-6-luna low through ccx
  (ccx2) was right 12/30 against 25/30 doing it itself (13:0 discordant, p = 2.4e-4) and cost 3.1× per success (95 %
  CI 2.2–5.4), all 30 exercises; 82 % of ccx2's spend was on the lead's side. With no lead (direct) the same tier cost
  0.57× self per success but was right 9/30. 14 of ccx2's 18 failures guessed the hidden tests' interface wrong (one
  person's coding); its check ran the sub-agent's own `test_own.py` and passed in all 18, so the tier never climbed.
  Recomputed from the result rows by `scripts/research/polyglot_pg1.py` (fixed bootstrap seeds, post-hoc feature AUCs
  with intervals, half-up wall rounding); scrubbed rows in `docs/research/data/2026-10-31-polyglot-pg1.json`. README
  (external-benchmark line), `docs/measured.md`, the research index and DECISIONS (a direction, not implemented:
  small tasks stay with the lead; `[routing] small_self` still ships off) updated.
- Eval arms for B3's "fewer runs" switches (`scripts/eval/b3_arms.py`): m4 runs the same plan (four small pieces of
  round 2's ten-module task and one TRAPS2 trap, each with `minutes`, `paths` and its own `--check`) through `ccx batch`
  and `ccx batch --merge`; m3 runs `ccx run --parallel` with `[subagents] fork_turns = "all"` and `"none"`; m5 runs the
  2026-10-25 shared-context tasks plus a new reopened-question task with `[shared_context] dedupe` off and on. Each unit
  has the round-5 clean room and the eval Codex home; both arms' hubs differ only in the switch, read back before the
  unit, and a unit counts only when ccx's own record shows the switch took (batch `merged`, run.json
  `parallel_fork_turns` and the prompt line, `shared_context.deduped`). Rows carry ccx runs, reviews, requests, the
  `first_input` sum (m3: plus each child's first request, from its rollout), total prompt tokens, $, wall and right. The
  decision rule is registered in `docs/research/2026-10-30-b3-lean-switches-plan.md` ("Fewer runs") before any unit ran:
  right not below the baseline, fewer runs or a lower `first_input` sum, total prompt not higher (m5: reported only; m3:
  also no child-context loss); fewer than 80% of the planned pairs, a switch that did not take or (m3) most pairs
  spawning no child is Unknown; `summary` applies it. No measurement yet (one pre-run unit only).
- A write run whose `--check` passed only on tests the sub-agent wrote or rewrote in that run (every test file the
  check ran; an existing file counts only when it lost or changed an assertion or a test, not for import edits or
  tests added to it; a check that also runs anything but its tests does not count) is no longer plain ok: `kind` is
  `ok_self_checked`. It is still a pass (exit 0, `ok` true, a `ccx q` piece is done), but `check.basis` says "not
  independently verified", the ledger row has `check.self_authored`, `ccx ui` asks the person with the reason, and
  L2 auto-merge does not take it. Unless a review held it against the task text and passed, it also carries
  `needs_lead` (recap `needs_lead=ok_self_checked`), is never auto-judged right and is not archived after its run.
  On pg1 such a check passed in all 18 hidden-test failures; the verdict audit found 7 of its 8 false "ok"s ran a
  test the sub-agent had changed.
- New setting `[escalate] on_self_checked = review | rung | off` (`ccx config set escalate.on_self_checked ...`),
  default `review` (ships on before its measurement, see DECISIONS): an `ok_self_checked` run is always reviewed
  (outside `weak_daily` and `weak`; `--review off` still wins), the brief asks the reviewer to hold each name,
  signature, return value, error and case the task states against the code, and `must_needs_repro` does not apply.
  A review that finds problems runs the usual fix round, so such a run can now end `review_failed` (exit 2) where it
  exited 0 before. `rung` first has one stronger rung redo it (once per run, told its check ran only its own tests);
  `off` only labels it. `scripts/eval/harness_audit.py` still counts `ok_self_checked` as a claim of success.
- agent-delegate and task-routing (EN + ZH): a passing test the sub-agent wrote is not a done task; accept
  `ok_self_checked` against the task text or a check on existing tests.
- Read tasks get an answer, not a note about one: the sub-agent's usual Finish text now starts with one sentence for
  tasks that ask only for an answer (summarise, explain, find, list): read the files the task names first, put the
  answer itself in `summary`, write nothing to a file; the result schema's `summary` description says the same.
  README's first example on T1 (gpt-6-luna/low, fresh install) ran no command 4/4 + 2/2 times before and read
  README.md 3/3 times after, with a correct three-line answer (~$0.003 a run).
- Threat model, one page (`docs/threat-model.md`, EN + ZH; linked from SECURITY): what text reaches an agent's prompt
  (task, repository files, memory notes, board messages, intake issues, the reviewer's diff, sub-agent results), how
  far each is trusted and which code line controls it; seven risk scenarios with mitigation, residual risk and a
  suggestion (repo-file and issue injection, poisoned notes, self-written tests passing the check, wrong receipts
  at 3.8 %, Windows sandbox password clobbered by another Codex home, L2 auto-merge); what you can do; what is out of
  scope. It says plainly that several checks read environment variables or options and only stop mistakes, and that
  Claude's tool allow-list is not an OS sandbox.
- `ccx ui`'s home page is now one project on one map (P2-10): the agents and what went between them (runs sent, board
  threads, `ccx discuss` talks; a stopped thread or a message that asks you is a to-do) in the middle; shared memory on
  the left, linked to the runs whose brief carried a note (read from the run's `prompt.md`, never guessed) and how they
  ended (only the person's verdict, or a run that really failed, counts; an automatic verdict, a dismissed run or one
  stopped by the person, a budget or the machine stays open); one receipt per run on the right (who to whom, tier and
  rung, cost, the check's cover and a red "basis changed" when the run edited its own tests, the review, the verdict);
  this week's API-equivalent spend on top (recorded tokens × the price table, tests and evaluations left out), by rung,
  the review as a chip of its own, other ways only from the published hc1 table; a "who is good at what" table at the
  bottom that says "not enough data yet" until enough work is judged. `#/map/<project>` picks another project. The
  former home page (every to-do and its buttons) moved to `#/all` and stays in the nav; every other page keeps its
  address. `ccx demo` now seeds four shared notes carried by four runs, check covers (one with a changed basis) and a
  discussion, so the map is full; a headless browser test renders it. The overview's week line no longer counts a review
  twice (its own ephemeral run and its run's `review.usd`).
- `ccx run --bg` / `ccx resume --bg` (no `--wait`) now tell the lead when the run is done, in one line, instead of the
  lead polling (P0-11 item 1, `ccx/wake.py`): into Claude Code's own inbox (cross-session messaging; tried for real on
  Claude Code 2.1.309, native Windows desktop app), else on the lead's next turn through the `ccx turn` hook (Codex:
  fakes only, experimental). Nothing is sent while a lead waits on the run (`--bg --wait N`, `ccx show --wait`);
  polling stays. Off: `ccx config set wake.enabled false` (`[wake]` in tiers.toml).
- README (EN + ZH) now tells ccx in eight layers (conversation, shared memory, splitting and pipeline, delegation and
  choosing, checks and receipts, control and recovery, measurement and honesty, interface and first steps), each with
  what ccx does, one number from `docs/measured.md` and one limit; the hold-out (hc1) and polyglot (pg1) results sit
  side by side above it. New sections "You can stop at any point" (stop, resume, undo, worktree, autonomy L0–L2,
  confirmed buttons) and "Safety boundary". The quick start, install and commands are unchanged; the full comparison
  (dev set, cost, speed, receipt audit, limits) moved below the quick start; the seven-things line became a pointer to
  docs/features.md. The website's "Seven things" section became the same eight layers (EN + ZH), with the pg1 result
  beside the hold-out table. `tests/test_readme_layers.py` checks every number in the layer table against measured.md.
  The READMEs show the home map and a receipt; the token page's screenshot stays on the website and in docs/features.md.
  `tests/test_site.py` now checks every image the website shows is in the built site (the Chinese page's new screenshot
  pointed at the wrong folder).
- Tests: the rest of the queue-lock timing tests (`TestLockRetries`) run on a fake clock, as #217's did: the lock's
  `time.time` and `time.monotonic` move only when it sleeps (kept a fixed offset apart) and its jitter is fixed, so a
  slow runner or two out-of-step Windows clocks no longer fail them (#222's Windows 3.11 measured 0.298 s against a
  0.3 s bound). Bounds now follow from the code; new checks: a failed wait leaves the folder writable, a denied
  release is retried exactly 100 times. `ccx/` unchanged.
- Add an advisory ability table by vendor, model and task, with incremental verdict updates, ledger rebuild,
  user prefer/avoid settings and separately sourced hc1/r5/pg1/r4 workflow measurements. Self-checked passes
  remain unverified; fewer than five local runs show insufficient data. Add `ccx ability`, route's read-only
  `ability` field and authenticated `/api/ability`; all existing commands/options and routing decisions stay
  unchanged (CLI surface/help checks and route output comparison). No frontend or routing-policy integration.
- Add `worktree.location = "sibling" | "inside"` and `ccx config set worktree.location inside` for new worktrees
  within `<repo>/.ccx/worktrees/<run_id>`. The default sibling layout and agent arguments remain unchanged;
  inside warns when Git does not ignore `.ccx/`, without editing `.gitignore`. `ccx doctor` explains the selection.
  Both layouts are recognized in results, queue tracking/acceptance, lane commits, automatic merging, check-trust
  grouping and UI project grouping, even after the setting changes. Inside is experimental (fake-CLI and Git
  checks only; real agent CLIs and Codex project trust inheritance have not been checked).
- Add API-equivalent USD and configurable subscription quota units side by side in the ledger, usage summaries,
  report and UI data. Default API report presentation is unchanged; subscription reports put quota units first.
  Legacy rows infer unweighted units from tokens without rewriting history.
  Switch with `ccx config set billing.mode subscription`; stats and lead breakdown put the selected basis first
  and retain existing dollar fields.
- Add Runs list/detail pages with five-second live activity, Codex exec/rollout and Claude stream-json parsing,
  checks and test provenance, original review issues, repair rounds, receipts and existing snapshot/decision links.
- Add a project-scoped UI composer with a command/option allowlist, exact argv preview, one-use 60-second
  confirmation and via=ui audit events; no shell. Keep all existing pages, commands and decision-card controls.
- Add deduplicated run notices while the UI is open and complete isolated demo artifacts; never start agents
  from demo spending actions. UI-closed lifecycle emission is outside this change's delegation-engine boundary.
- Save UI review briefs and snapshot diffs as run artifacts and pass only their path to the subprocess, avoiding
  Windows command-line length failures.
- Group the demo's monthly background samples by project, keeping complete example runs visible on the token
  page at month boundaries without changing the samples' costs or the page's task limit.
- `[routing] mode = "auto" | "off"` (`ccx config set routing.mode off`; `auto` as shipped): off means ccx delegates
  no new work. `ccx route` / `ccx propose` answer `do-it-yourself` with `routing_mode: "off"` (propose pre-authorises
  nothing), and `ccx run` / `batch` / `q run` / `q resume` / `way` refuse without `--force`; `ask`, `discuss`,
  `run --mode read`, `mem` and the board work as before (P0-9).
- `routing.small_self_by = "cost"` (opt-in; `files` stays the default): `small_self` advises doing a task yourself
  when its estimated cost (requests x your conversation re-read at your model's price, plus the files read) is below
  delegating's fixed lead-side cost, `small_self_overhead_usd` ($0.035, the pg1 median on a Sonnet lead, scaled by
  your model's price and context); `small_self.self_cost` shows both. New `--requests` on route / propose (P0-6).
- `ccx run --max-usd USD` / `ccx resume --max-usd USD` (P0-15; default `[run] max_usd`, 0 = no limit): the whole
  delegation (rungs, review, fix round) stops once it has spent USD, API-equivalent; the result says
  `max_usd: {..., note: "budget cap reached"}` with a `needs_lead` (no automatic soft verdict, no L2-merge evidence).
  Checked between steps: a running step finishes. `ccx config set run.max_usd 1` sets a default (only run / resume
  read it). `--budget` (the sub-agent's own sub-agents) is unchanged.
- `ccx demo`: the month of ledger-only runs (the overview's spend) shares one label, so the token page groups them
  as one task. Built in the first hours of a month they were the newest 36 runs and pushed the demo's receipts
  (`demo-r-ok`, ...) off the page's list of 40 tasks; `tests/test_demo.py` failed on the 1st. A test now builds the
  demo at 00:30 on the 1st.
- When the check passed, the review passed or did not run, and nothing needs the lead, `ccx run`, `ccx resume`, `--bg
  --wait` and `ccx show <id> --wait` / `--any` hand the lead one JSON line (`"view": "line"`: summary, files, diffstat,
  check, recap) instead of the whole result (P0-11 item 3, `ccx/leadview.py`): the lead re-reads what it was handed on
  every later turn. On 129 passed runs of a real hub, 860 -> 509 bytes (median). Anything for the lead (a hint,
  needs_lead, a weak, unchanged-tree or unknown-coverage check, review issues or notes, edited tests, open questions, a
  next step, an L2 merge or project answer ...) keeps the whole result; the line drops route (and its routing tip) and
  tokens; a direct `ccx show <id>` always returns the whole result. Back to the whole result: `ccx config set
  output.lead full` (or `CCX_LEAD_VIEW=full`).
- `ccx run` / `ccx resume` write a delegation's start and end (and a review fix round's) to the project's board
  themselves (`board.post_run`, P2-12), so `ccx board` / `ccx ui` show it without the UI open; only where the
  project's `.gitignore` already ignores `.ccx/`. Reviewer and other ephemeral runs are not posted; run notices never
  reach a session's turn or the GitHub fallback.
- A run given `--mode write` and no `--check` no longer gets the Finish text's answer-only sentence (P0-11 item 2,
  `prompts.SELFCHECK_WRITE`, 315 characters less); an inferred or default write mode, read runs and `--check` runs
  are unchanged. Experimental: not measured on a real sub-agent. Off: `ccx config set prompt.slim false`.
- A fresh run's first message now opens with ccx's fixed rules; the run id, the lead and the workspace come after
  them (`ccx run id: <id>; lead: <who>`), so runs in the same folder start with the same ~700 characters (about 200
  tokens) a provider's prefix cache can reuse (P0-11 item 4). Small and not measured: Claude sub-agents and
  `--worktree` or cross-folder Codex runs gain nothing (their requests differ before ccx's text). `[ccx sub-task`
  still starts the message; a sub-session's title in Claude Code's resume list no longer shows the run id.
- Quota awareness (P0-17): `ccx quota --refresh`, reading freshness, default 60-minute automatic refresh
  (`quota.auto_refresh_min`, 0/false to disable), and quota-first candidate ordering (`quota.avoid_above = 0.8`,
  `quota.routing = "on"`, `"off" to disable). Unknown/expired readings stay explicit; failures have a cooldown. A vendor
  is ordered lower when any window is above 80% or its projected usage at reset is above 100%. Automatic refresh only
  probes a vendor whose latest existing reading is older than `quota.auto_refresh_min`; a vendor with no reading is
  never probed on its own (`ccx quota --refresh` does it by hand). A window reset alone does not trigger a probe.
- Quota stops keep evidence and at most one eligible cross-vendor retry, with the reason/reset in the receipt; non-quota
  errors do not trigger it. Run records keep a `quota_at_start` snapshot; the probe itself writes no run record and no
  ledger row.
- UI data adds freshness and projected-at-reset fields without changing the page; doctor adds a read-only quota line.
  Probe costs/usage and failures are recorded. Existing commands/options and `--no-fallback` remain supported.
  Tested with fake CLIs only; live limit recovery, startup cost and the <$0.005 probe target are not verified.
- Project-supplied role checks are displayed with their source, not automatically executed in the host shell;
  effective defaults and templates use only global checks or an explicit CLI `--check`. CLI receipts/notices
  and UI previews label the ignored project check. Fake-CLI process tests cover the CLI and confirmed UI path.
- Opt-in `[roles]` assignments (`agent:model:effort`) with per-project `.ccx/roles.toml` overrides and explicit
  CLI precedence. Shipped roles are empty; existing commands/options and non-role outputs are retained.
- `ccx roles` / `show` / `set` / `unset`, `run/route --role`, fixed-model automatic effort, `other` cross-vendor
  selection with recorded same-vendor/different-model fallback, optional role mode/worktree/review/check defaults and
  brief templates.
- UI role buttons and read-only `/api/roles`; reuse #233's preview/nonce/confirm, length limits, token/origin
  checks and `via=ui` audit. Configuration/template changes invalidate prepared role commands.
- Persist nullable role metadata, role receipts and conditional report column/totals. Optional role ability
  grouping via `ccx roles --ability` / `/api/ability?by_role=1` reuses #230 without modifying its default cells.
- Document Terra's official model name and prices and Astra's official context window (checked 2026-11-01;
  Codex CLI 0.164.0 help); reference role workflows retain their reported/untested evidence labels. Terra's
  installed accounting price remains unknown if its priors do not include it. No live model evaluation.
- Compatibility: No command or option removed. The existing CLI-surface/routing/UI/report tests cover the
  unchanged paths; new role tests use fake CLIs and launch the CLI from outside the repository.
- Refresh both STATUS pages to 2026-11-01: eight layers, measurements and limits, daily-use priorities and pending
  personal checks.
- Record decisions in per-PR `changes/<PR>.decision.md` files and fold them into `docs/DECISIONS.md` when releasing,
  avoiding conflicts between parallel PRs. Validate both note types with `--check`, preview both documents by
  default, and keep decision rows out of the CHANGELOG. All existing collector options remain available;
  temporary-repository CLI tests cover validation, ordering, preview, and release folding.
- Isolate detached-launch controls (`CCX_RUN_ID`, `CCX_LEAD_VIEW`, `CCX_DISCUSS_ID`) from acceptance commands,
  sub-agent CLIs (including reviewers), and review Git subprocesses while preserving other environment settings
  and the intentional sub-agent identity. Background logs still contain the full result and lead output is unchanged.
- Replay scrubbed real Claude Code 2.1.316 quota refusals through the fake CLI to check classification, one
  Claude-to-Codex fallback and reset receipts. Preserve four real probe costs and paired window readings to check
  historical `ccx quota` freshness and pace arithmetic; each recorded probe cost is below $0.005. No real Codex
  quota error was found in the scanned logs, so its refusal coverage remains synthetic. No core command or
  option changed; live automatic fallback remains unverified.
- Before creating a worktree, fetch only the current branch's upstream with a 15-second timeout and warn when
  the local HEAD is behind; failed or timed-out fetches warn once and do not stop creation. Never pull or change
  the worktree's local HEAD base automatically.
- Add `worktree.fetch` (default `true`) and `worktree.fetch_timeout` (default `15` seconds), both settable through
  `ccx config set`; disabling fetch uses the cached upstream distance without a network request.
- Record `base_behind` when known, including zero, in `run.json` / `ccx show --full`; omit it without an upstream
  or after a failed fetch, and keep compact output unchanged. No existing command or option was removed.
- Maintenance page (EN + ZH): add post-release candidates with prerequisites, estimated budgets and decision-rule
  locations; distinguish unregistered plans and fake-only quota checks from authorization and live evidence.
- Normalize per-PR notes to English, remove duplicate translations, wrap long lines and give early measurement
  statements their historical context without changing results or defaults.
- Added / 新增：P0-13 discussion A/B script and preregistration / 讨论 A/B 脚本与预登记。

- Prepare the P0-13 discussion A/B runner and bilingual preregistration: six existing r5 design tasks,
  two arms, one round, hidden acceptance scoring, cost per success, lead tokens and separate discussion spend.
  Shared clean-room preflight (including the Codex shell canary), quiet-machine waiting, unclean evidence
  tracking and an explicit `--execute` gate precede any paid run. Dry-run and a fake-provider one-task path
  require no real provider calls. No paid measurement or correctness improvement is claimed.
- 准备 P0-13 讨论 A/B 脚本和双语预登记：复用六道 r5 设计题，两组一轮，报告隐藏测试、每成功成本、主导 token
  和单列讨论成本。复用隔离 preflight、Codex shell 金丝雀、等待空闲和污染标记；真实付费运行需显式 `--execute`。
  干跑及一题 fake 通路不调用真实 provider。本次没有进行付费测量，也不声称做对率提升。

- No existing command or option is changed or removed; only a standalone evaluation script, documentation and
  tests are added. / 未改动或移除已有命令与选项，仅新增独立评测脚本、文档和测试。
- Keep infrastructure failures and unaccounted spend Unknown, stop on unknown cost, and count dispatches
  from run records. / 基础设施失败和未入账成本记 Unknown；成本未知时停机，派发数以运行记录为准。
- Make fake protocol tests independent of old r5 Git objects (absent in shallow CI checkouts), use temporary
  homes/hubs and labelled fake-usage ledger costs, and verify the same suite under a clean environment.
  Real evaluation scoring and unknown-cost stopping are unchanged. / fake 通路不再依赖浅克隆中缺失的 r5 历史提交；
  使用临时 home/hub、标记为 synthetic 的 fake usage 账本成本，并在干净环境复跑。真实评分和未知成本停机规则不变。
- Add a Today line to `ccx ui`: recorded delegation spend in API-equivalent dollars and subscription quota units,
  vendor quota use, and runs waiting for the person; keep the weekly aggregate. Totals cover all projects by local
  run-start date; the token-detail link explicitly selects all projects. Localize quota windows and singular text,
  show quota units with at most two decimal places, and cache waiting counts until ledger/recent-run files change.
- Show budget stops, review errors and quota substitutions from real `quota_fallback`/attempt records in run lists
  and receipts; preserve original status filters. Cross-vendor `substituted_for` alone is not quota evidence:
  retain reason=unknown without an explicit cause or quota evidence, and preserve an explicit cause when merging.
  The page reads
  `/api/data`; read-only `/api/quota` exposes the same asynchronously cached readings with timestamps, freshness,
  stale/Unknown states and probe failures. Keep every vendor visible while loading ("reading…") or after a scan
  failure (the error phrase), without premature probe advice. Unknown Claude suggests `--probe`,
  Codex `--refresh`; other vendors show "no quota reader" without a command. The page never probes.
- Send role-button tasks as structured JSON, preserving multiline text as one argv argument. Show and switch
  read/write mode in a fresh preview, reuse edit-verb inference for unconfigured roles, and retain I1 safeguards.
  Recognize generated role wrappers after edits or project switches and decode their task as JSON; replacing the
  wrapper with another command restores command preview.
  Manual role commands without a JSON-string task continue through command preview.
  No command, option or existing endpoint was removed; HTTP regressions cover the existing and structured paths.
- Review fix rounds for #243–#247 that auto-merge raced past: CONTRIBUTING.zh.md names the per-PR decision note;
  `collect_changes.py --apply` rolls CHANGELOG.md back when writing docs/DECISIONS.md fails; launcher variables
  are stripped case-insensitively; the fake Claude replay writes UTF-8; the worktree fetch timeout kills the whole
  process tree, `base_behind` reaches the result and the lead's one-line view, and `@{u}` is resolved from the
  full ref; the maintenance page's post-release table cites the right plan sections.
- Document the relayline (ccx) repository's `workspace.canonical()` rule for path comparisons, output, run records
  and test expectations in the English and Chinese contribution guides and delegation guidance.
- Explain macOS symlinks and Windows 8.3 names and extended-path prefixes; warn against asserting raw temporary
  paths against resolved paths, and scope the helper requirement to the relayline (ccx) repository itself.
  Synced skills and brief templates direct other projects to follow their own path conventions.
- Receipts attribute `agent` / `model` / `effort` to the final executor and retain the initial pick as
  `requested_agent` / `requested_model`; compact results and recaps name quota reassignments, budget stops and
  reviews that could not run, without reporting plain ok or changing command exit codes or `ok_self_checked`.
- Role runs retain auto-effort difficulty scores and rubric/keyword reasons in their receipts, route records and
  compact `ccx show`; old records remain readable. No commands, options or existing fields were removed
  (`tests/test_cli_surface.py` checks the command/option surface).
- Preserve failed/blocked statuses and `ok=false` when receipts include notices; same-vendor model substitution
  keeps its success status, while unavailable reviews (also legacy `not-run` without `error`) remain visible.
  Terminal summaries share the recap's status/notices and send uncertain work to inspection, not a positive verdict.
  A done self-checked result keeps its inspection hint unless its task-based review passed.
- Carry the original request and quota reassignment through review fix rounds and synchronize recovered executor
  fields. Compact receipts keep the worker's original `reported_status` when changing the displayed status;
  execution booleans/exit codes and the `ok_self_checked` distinction remain unchanged.
- Prefer installed CLIs with local login evidence in rubric routing, keyword runs and role `other`, with cached boolean
  doctor results and `routing.require_ready = true` by default. All-unknown candidates retain the existing fallback
  order with an explanation; `false` restores earlier readiness ordering. Credential contents are never read.
  File-existence evidence is stat'ed on every call; only doctor results use the quota refresh interval cache.
  Ordinary routing retains the existing fallback without login evidence and says "no login evidence for X, trying anyway".
  Missing files mean Unknown (keychain/environment login possible), without demotion or a "not logged in" claim.
  Role `other` crosses vendors for Unknown and uses the existing same-vendor, different-model fallback only for
  explicit negative login results. Foreign role models are replaced with fallback-vendor tier defaults, explained in why.
  Newer credential-file mtimes invalidate doctor cache results; doctor timeouts remain Unknown and are not negative-cached.
- Without --to, run/route refresh both Claude and Codex, in that order, retaining the 60-minute cooldown.
  Explicit --to X or a role constrained to X refreshes only X; role `other` considers builder/other candidates.
  Login ordering and the eventual model/tier do not narrow automatic refresh. Add `quota.probe_timeout = 15`,
  stderr refresh progress and failure warnings; preserve refresh cooldowns, quota ordering and fallback options.
- Show three copyable examples and the project-scope hint on stderr when `ccx roles` is empty; keep JSON and
  nonempty output unchanged. No command or option was removed; the frozen CLI-surface test checks this.
- `other` is a role assignment, not a `--to` value: both `ccx run --to other` and `ccx route --to other` are rejected
  by the existing CLI parser. DSH uses the adapter's API-key presence signal; no credential-file format or
  login-status command is assumed.
- Retain keyword route's original vendor fields for a named target and terminate quota probe process trees on timeout,
  including Windows cmd/npm shim descendants.
  Doctor regression tests isolate all four CLIs with fakes; add negative-cache/new-login, Unknown review and model-fallback cases.
- Keep readiness cache timestamps, sources and tool-home/binary paths internal; added route readiness rows
  contain only the stable states `ready` / `unknown` / `not_logged_in` and their `why` phrases.
  Preserve route.why as a mapping when adding login/model-fallback notes, keeping #252's effort receipts compatible.
  Readiness adds no clock-dependent route fields; route omits quota `freshness`, while quota queries,
  doctor and run snapshots retain live reading ages. Keep main's `projected_at_reset` for its existing tests.
  Restore pace, hours left, projections and expiry to real-time `now`,
  including internal routing decisions; do not promise that complete quota output stays equal as time advances.
  Cover stable readiness and changing live quota projections in rubric, keyword and lead-comparison commands
  from outside the repository with the clock advanced by twenty minutes.
- Refresh bilingual STATUS to 2026-11-03 with #243–#253, evidence limits, next steps and pending personal checks.
- Add separate completion, hidden-test accuracy and all-started cost reporting to R5, P13 discuss and B3-arms
  summaries, retaining failures, Unknowns and missing-cost counts before legacy eligibility or pairing filters.
- Keep environment-clean, contaminated and environment-unknown rates separate; show the whole batch's known
  spend without double-counting totals, components, reviews or children. Preserve all preregistered metrics.
- Document field provenance and legacy Unknowns; cover mixed outcomes and real summary entry points with offline
  tests. No paid evaluations or execution-policy changes.
- Separate completed P13 worker receipts from protocol violations, retain receipt kinds in R5 direct/B3 m3/m5
  records and R5 exports, and expose spend completeness without changing existing cost-per-success values.
- Fix a flaky doctor login-cache test by setting the login file mtime explicitly before the cached result.
- Accept or reject several memory suggestion IDs in one command, returning per-ID results and continuing past
  missing or already handled IDs with a nonzero exit code. Single-ID output fields and all existing commands and
  options are preserved; `accept --text` / `--topic` with several IDs fails before any writes.
- Mark unhandled suggestions older than `memory.suggest_expire_days` as expired when read (default 14 days;
  0 disables expiry). Reads compute expiry in memory without writing the table; existing add/accept/reject writes
  also persist computed expiry. Keep records for deduplication, omit expired suggestions from pending lists and
  session-start hints, and include an `expired` count in `ccx mem suggestions`. Invalid expiry settings warn once
  and fall back to 14 days; persisted expired suggestions never become pending again.
- Cover batch processing, single-ID compatibility, override validation and fixed-clock expiry through subprocess
  CLI tests outside the repository; document the commands and setting in English and Chinese.
- Memory suggestions keep task briefs and injected system text out of human preferences, filter table/list fragments,
  incomplete parentheses and numeric status reports, and deduplicate close paraphrases against notes and suggestions.
  Existing `ccx mem` options and output fields remain unchanged; fake-transcript and CLI regressions cover the filters.
- Pair real Claude quota-refusal replays with successful controls through the same fake CLI and run entry point,
  covering UTF-8 and legacy console encoding; preserve classification and exactly-one-fallback assertions.
- Keep successful-run cost medians and add all-observation known spend, right counts, missing-cost counts and
  spend per success, separated by cost basis; backfill existing cached cells and expose the fields through ability JSON.
  Include recorded costs of stopped, partial and running work in existing cells without changing ability evidence counts.
- Explain both cost metrics in ability output and bilingual feature docs: the final model bears the recorded cost
  of the entire attempt chain, which describes the workflow rather than intrinsic model ability. Routing is unchanged.
- Show `outcome=check_failed` or `outcome=check_broken` in receipts when the external check did not pass,
  and explicitly label self-checked recaps as not independently verified. Ordinary successful recaps,
  JSON `ok` values, exit codes, verdict rules and merge gates are unchanged.
- Include the failed or broken check outcome in terminal summaries even when the worker reports `done`;
  keep the existing inspection or repair hint instead of suggesting a positive verdict.
- Publish bilingual pg3b receipt and hc2 candidate recheck reports, including preregistration rules, the hc2
  threshold ambiguity, negative results, environment limits and API-equivalent spend.
- Scope hc1's $0.063 and roughly 30% savings claim to the historical old-code experiment of 2026-10-29.
  Show candidate hc2 alongside it: 28/30 overall, 25/27 clean, $0.088 per success, median wall 168 s;
  self and built-in were not rerun, and code and sandbox effects were not isolated.
- Align README, measured, maintenance and website claims in both languages. Report zero false positives
  among 19 ordinary ok receipts as this run only (95% upper bound about 15%, only six done), not below 2%.
  Report pg3b as insufficient evidence: zero ordinary ok; review passed all 29 self-checked receipts,
  including 15 hidden-test failures. Clarify experimental paths and H11's unchanged off-by-default status.
- Mark repair chains whose independent re-review did not run or returned an unclear verdict with an explicit
  `needs_lead` cue: distinguish completed fixes from attempted fixes by their reported status, preserve existing
  cue prefixes and cap the combined cue at 300 characters. Only unclear verdicts add a recap note; reviews that
  did not run retain the existing note. Exit codes, `ok`, reviewer selection, merge gates and `must_needs_repro`
  behavior are unchanged; ordinary receipts are unchanged.

## 0.5.0 — 2026-10-25 (save, check, split, share, control: cheaper defaults, review that checks the task, project catalog, shared work context, the board, stop and archive)
- Highlights: everything since 0.4.0 (PRs up to #104), grouped by theme below; 523 tests. Measured on real CLIs:
  shared work context, right the first time 36/36 vs 7/36 and 63 % less spend
  ([report](docs/research/2026-10-25-shared-context-ab.md)); project memory 9/9 vs 0/9 and hub memory 9/9 vs 0/9;
  seven-cores round 1 ([report](docs/research/2026-10-24-seven-cores-ab.md)): delegating cut the lead's tokens 32 %
  but not the total spend, routing gave no gain, review after the fix 3/3.
  Round 2 ([report](docs/research/2026-10-25-seven-cores-r2.md)): a cheap model was right 47/49 on trap tasks;
  review 36/36 vs 33/36 at +$0.004 a task; dividing the work 14/14 vs 12/14 at 20–39× the spend; ten parallel
  runs 2.5× faster but 4.7× the tokens. Default shape: one cheap model plus another vendor's cheap review.

### Save: routing and cost
- Default `tradeoff` is now `save` (was `balanced`): routing starts small work on the cheap model. With routing fed
  the seven-cores A/B (PR #30), 5-minute work goes to codex luna low (predicted 0.94, about $0.004) instead of
  claude sonnet medium (0.997, about $0.04); 15-minute work still goes to sonnet. An existing hub keeps its own
  `defaults.tradeoff` if it set one (`ccx config get defaults.tradeoff`).
- Explicit picks can teach routing. A verdict reaches routing only with a difficulty b, and a run with `--model`
  / `--effort` but no `--minutes` (or rubric flags) has none: in the seven-cores A/B (PR #30) 63 verified luna-low
  runs left routing at n = 0, still predicting p = 0.48 where they were right 55 times out of 63. agent-delegate's
  explicit-pick line now includes `--minutes <n>` and says why, and the result of such a run says
  `route.learns: "no: give --minutes ..."`. (The A/B's 84 runs were fed back into one person's routing state with
  b from the minutes the A/B used; luna low at 5 minutes then predicts 0.94 and `--tradeoff save` picks it.)
- H14, a head start for new users: the task-routing priors carry the seven-cores A/B round 1 per rung (`[observed]`:
  runs and first-rung successes by hidden tests, per difficulty). Until a hub records a rung's first outcome, that rung
  starts from the theta shift these outcomes imply at weight 0.5 (cap 1.5): luna low +0.67 (5-minute work 0.55 → 0.74,
  measured 38/45), sonnet medium +0.78 (42/42). A hub that already learned a rung is not affected. `ccx doctor` shows
  where routing starts ("routing prior"). See task-routing references/method.md §6b.
- `ccx route --lead` reads your own conversation's size from its last request when `--lead-ctx` is not given
  (`ctx_source: lead_session`; `given` / `none` otherwise; Claude Code and Codex leads) and prices it as its own
  term: each request you make re-reads it, and doing the task yourself takes more of them than delegating (new
  priors `lead_turns_self_base` / `lead_turns_self_per_b` / `lead_turns_delegate`, from the seven-cores A/B: 3 vs 2
  at small tasks). `--ctx-tokens` keeps its meaning (context the task adds). `task_routing.py route --lead-ctx`.
- `ccx propose` (H12): the same flags as `ccx route --lead`, plus a proposal id, whether it is worth offering and
  one line to say. `ccx run --proposal ID` records the yes and links the run; `ccx propose --no ID` records a no.
  `ccx propose --stats [--days 7]`: proposed -> agreed -> delegated -> judged, and the share of real
  (non-evaluation) runs with a verdict from the lead or the person (target 60 %).
- `--to auto` / `ccx route` no longer read a week of Codex session logs to know its quota. `quota.codex_readings`
  reads only the end (64 KB) of the session files changed in the last 48 hours (at most 40, newest first), plus
  small pieces further back at twice the distance each time, and parses only lines with `rate_limits`; when none of
  those has one it looks at up to 5 older files. Each file's readings are cached in
  `<hub>/ccx/codex-quota-cache.json` by (path, mtime, size). The pace now says when its reading was taken
  (`read_at`). Measured on one machine (144 session files, 2.5 GB): `ccx route --minutes 5` 13.9 s -> 0.70 s
  (quota 13.87 s -> 0.10 s uncached, 0.04 s cached), same projection as the full scan (0.224 vs 0.223).
- H2: every attempt taken for a quota stop leaves its evidence in `<hub>/ccx/quota-stops.jsonl`: Claude's rejected
  `rate_limit_event` as it came, or the hint that matched and the words around it (Codex and others), with run,
  agent, model and retry time. `ccx quota` shows the last five (`recent_quota_stops`). A wrong call (the word
  "quota" in a task's own output, a new wording of a real limit) can then be found and the hints corrected without
  spending quota to test. No quota stop has happened in real use yet (0 of 337 runs on the author's machine).
- A sub-agent's own sub-agents, limited by spend and quota rather than head count (proposals F10–F14, narrowed
  by the PR #6 measurements). F10: Codex's concurrency and F13: its sub-agent model are no longer forced to 3 and
  the parent's rung; ccx sets them only when quota is tight (1 at a time, one rung down) or snug (2), or when the
  lead says `--subagents N|off`. F11: the spend cap is the piece's budget (`--budget`, a queue item's remaining
  share), else `[subagents] max_usd`; a run over it stops as `over_budget` and `ccx resume RUN --budget X` goes on.
  F12: Claude write sub-runs get the Agent tool, because their sub-agents' spend shows while they run (stream
  events and `<session>/subagents/*.jsonl`, checked live with Claude Code 2.1.309); the watchdog reads it, and a
  Claude result is now counted from `modelUsage` — `usage` covered only the main conversation's last request
  (11.6k vs 19.9k cache-write tokens with one sub-agent), so sub-agent tokens were missed. F14: a brief listing
  3+ parts (or `--parallel`) explicitly asks for sub-agents on the independent parts. Docs now say that with
  codex-cli 0.164 + gpt-6-luna/low sub-agents were not started even when asked, so these limits are untested live.
- The lead's own context (proposal H10). Almost all spend is the lead re-reading its whole conversation every turn
  (here: sub-agents $0.34 in 30 days; the median lead turn re-reads ~220k tokens, ~$0.06, over ~19k turns). `ccx lead`
  lists recent lead conversations: turns, what the last and the largest turn read, cost per turn, advice. `ccx sync`
  adds a Claude Code UserPromptSubmit hook (`ccx lead --hint`) that prints one line when a conversation re-reads more
  than 150k tokens a turn (at most once per 20 turns, never fails the turn); `ccx uninstall` removes it. Codex: no
  per-turn hook yet. `ccx report` shows "Lead cost per turn"; agent-delegate says to send big reads out and hand a
  long conversation over to a fresh one.
- A model for the lead itself (proposal J5): `ccx lead --suggest` reads the last 30 turns of this conversation
  (Claude Code), sorts them into code edits, doc edits, reading/running and talk (files changed through the shell
  count as code), and compares what a turn costs at this context size on each model. When code is under a fifth of
  the turns it suggests one rung down, with the saving per 100 turns and how many turns pay back the one cache
  rewrite a switch costs; otherwise it says to stay. `ccx report` adds what the same lead turns would have cost one
  rung down. Here: 7 days of lead turns $1,204 AE, one rung down $952 less; this conversation (~440k tokens a turn,
  half its recent turns editing code) is told to stay on opus.
- Long output cut down before the lead reads it (proposal J3): `ccx sum -- <command>` runs the command, keeps the
  full output in `.ccx/sum/` (git-ignored, last 20) and prints only what matters — for tests each failure's header,
  last frame and error line plus the summary; for diffs files changed with +/− counts and the first hunks; for logs
  error lines with one line of context, repeats folded, and the tail. Capped at 2,000 characters
  (`--max-chars`); `--ask "..."` lets a cheap routed model answer from the saved output; the exit code is the
  command's. agent-delegate tells the lead to use it. Here a 40,657-character `git diff` came back as 2,053.
- What the lead re-reads every turn (proposal J1): `ccx lead --breakdown` splits the first turn's measured
  prefix into system prompt, built-in tool definitions, each MCP server's tool definitions, each instruction file,
  the skill list, the start hook's output and the rest, from the tools' own session files (Claude Code's request
  shape and start-up attachments; Codex's base instructions, tools and AGENTS.md). Sizes are estimated from the text
  and scaled to the measured count; each part shows its cost per 100 turns, and big ones get advice (turn off an
  MCP server this project doesn't use, link fewer skills, shorten an instruction file). Here: 78.6k tokens a turn,
  of which built-in tool definitions ~23k, the skill list ~6k, one browser MCP server ~5.6k.
- Where the prompt cache broke (proposal J2): `ccx lead --cache` finds turns that re-wrote the conversation into
  the cache (Claude: cache writes jump; Codex: uncached input jumps) and names the likely cause — idle longer than
  the cache lives (1 h when Claude Code asks for it, else 5 min; ~10 min for Codex), a model switch, the
  conversation compacted, an instruction file edited, the tool list changed — with what each break cost over a
  cache read. The previous long session here had 5 breaks costing ~$8.5 extra (3 idle, 2 compactions).
- A formal comparison over a week (proposal H11). `ccx trial start [--days 7] [--rate 0.5]` puts about half of the
  delegable tasks on the lead's side ("do this one yourself", closed with `ccx ab done`) and delegates the rest,
  balanced per kind of work and difficulty. Both halves are measured the same way: the lead conversation the task
  belongs to (and its own built-in helpers) in the task's window, plus the sub-agent's spend and ten minutes for
  checking a delegated result; unjudged runs don't count as having held up. `ccx trial report [--markdown]` and a
  card in `ccx report`; fewer than 10 tasks a half is shown but not called a result. Usage events now carry the
  built-in helper's parent conversation, and self-run samples count only their own conversation.
- `ccx trial` has a third half, "native": a Claude Code conversation that did the task with its own built-in
  helpers or a dynamic workflow (ultracode). Tag it with `ccx trial tag --arm native --session ID [--kind K --b B
  --ok 1|0 --since/--until ISO]`; its spend is read from that conversation's files, every helper and workflow agent
  included. The report compares each half with the lead doing it itself only within the same kind and difficulty
  (weighted by task count, 95 % interval resampled within buckets) and says "deferred, no conclusion" below 10
  matched tasks a half. `ccx trial report --markdown` shows three columns.
- Lead usage now ties a workflow's agents (`<session>/subagents/workflows/wf_*/agent-*.jsonl`) to their
  conversation; before, their tokens were counted as separate conversations and missed by per-session windows.
- `claude -p` sub-runs pass `--settings {"ultracode": false, "workflowKeywordTriggerEnabled": false}` and no longer
  inherit `CLAUDE_CODE_EFFORT_LEVEL`, which overrode the routed `--effort` (checked against Claude Code 2.1.309).
- The dashboard's saving is measured from `ccx trial` when a trial has enough tasks in both halves, otherwise it is
  labelled a model ("Estimated saving (model)", `saving_kind` in `ccx stats --summary`) with what it assumes.
- Smaller APIs through Claude Code as providers, each with `daily_usd = 1.0` and taking part only when its key is
  set: `kimi`, `glm`, `qwen` (base URL from `DASHSCOPE_ANTHROPIC_BASE_URL`), `openrouter`. A provider can carry its
  own `prices`; a pay-per-token model with no price is refused, since its daily cap could not hold.
- Pay-per-token agents are never a quota fallback or a reviewer unless pinned; `ccx agents` shows `ready`,
  `needs_env` and `daily_usd`; `ccx report` counts every DeepSeek route as one stream and other providers as one more.
- `ccx discuss --dry-run` estimates turn by turn: the price of each agent's model at `--tier` × (the CLI's start-up
  overhead + question + context + the points passed so far), for the longest talk (`usd_max_est`: every round, then
  the judge) and the shortest (`usd_min_est`: agreement in round 1). Earlier discuss turns on the same rung
  (agent:model:effort) in the ledger replace the model. It also says which model each agent will use (`models`) and
  where each number comes from (`basis`). The old estimate averaged all recent read runs and said $0.036 for a talk
  that cost $0.283 (discuss-r1); replayed on the same inputs the new one says $0.17–0.40.
- `ccx discuss --tier` defaults to `auto`: every agent talks at T2, except one whose subscription quota is projected
  past 100% by its reset (`ccx/quota.py`): it steps down to T1 (Claude on haiku, Codex on luna). `--dry-run` shows
  each agent's tier, model and why (`tier`, `models`, `tier_why`); the saved discussion keeps `tiers`. A tier given
  (`--tier T1`) applies to all, as before.

### Check: review and acceptance
- Independent review is cheaper and checks the task, not the tests (seven-cores A/B, PR #30: routing picked
  claude sonnet medium as the reviewer, 20–40x the luna-low work it reviewed; it mostly asked for more tests and
  missed the same real bug three times). Now each other vendor's T1 rung (claude haiku low, codex luna low, ...)
  comes before the routed rung, so sonnet is only the fallback in `[review] also`. The review brief asks the reviewer
  to go through the task requirement by requirement (each return value, case, rule and error it names), since the
  acceptance tests may cover only some; a requirement not met is `[must]`, missing tests are a `[note]`. Real check
  (inventory task, luna low worker, `--review on`, 3 runs): haiku low found the bug each time ("returns Item
  objects, the task asks for SKUs"), the fix round made the hidden test pass 3/3 (round 1 with review: 0/3), review
  cost $0.004–0.009 per run (round 1: $0.04–0.09).
- H13, a review when the evidence is weak: in `--review auto` (the default) a write run is also reviewed once, by the
  cheapest rung of another vendor (about $0.005), when its acceptance command is `weak` (it passed wrong work before,
  J7) or there is no acceptance command and only the sub-agent checked itself. At most `[review] weak_daily` (20) a
  day, counted from `weak_review` ledger events; `[review] weak = false` or `--review off` switches it off. Whether
  this catches more wrong work is left to the next evaluation round.
- J7, how far an acceptance command can be trusted: `ledger.check_trust(rows, p=None)` groups runs by their
  `--check` command and place (the folder name, numbers collapsed; a ccx worktree counts as its repository) and counts
  how often a pass was then judged wrong by the person or the lead. With at least 3 judged and more than 20% wrong the
  command is `weak`: its pass no longer makes a probable verdict (the run waits for a person), the run result's `check`
  says `weak` with a note, and `ccx report` has a "Where it was wrong" card listing such commands. The run's ledger row
  now keeps its check (`check: {key, cmd, passed}`); older rows are read from their run.json. Replayed on the
  seven-cores round-1 ledger: all 19 runs that passed the check but failed the hidden tests (the report's 14 in groups c
  and d, 3 inventory runs of the delegation arm, 2 of the pilot) fall in weak groups, and no group without such a run is flagged.
- A failed `--check` now escalates. When the sub-agent says done and ccx's own run of the acceptance command fails,
  the attempt is marked `check_failed` (learned as a failure of its rung) and, while a rung is left, the same session
  continues on the next rung with the check's output; before, only blocked/failed escalated and a cheap model that
  wrongly said done stopped there. The check runs once per attempt (the last result is reused, not re-run).
- `ccx undo --apply` no longer records the run as wrong. It restores the files, writes `undone.json` and an `undo`
  event (`reason: undone`), and the run waits for your verdict (the 12-hour sweep skips undone runs). Add `--wrong` to
  record it as wrong in the same step (a lead verdict: it teaches routing). Seven-cores A/B question 8: undoing to
  retry or to split the work used to teach routing a failure. See docs/DECISIONS.md.
- J7 spot checks: `ccx verify --sample N` picks N random probable verdicts (soft) of this week that nobody judged
  since, shows what each run changed (summary, files, check or self-check, why it was judged), and asks ok / wrong /
  skip; an answer is your verdict (`ccx verify`), so it teaches routing and feeds `ledger.soft_trust`. Without a
  terminal, or with `--list`, it prints the picks as JSON. Evaluation runs are left out unless `--include-evals`.
- Trust in probable verdicts (proposal J7). `ccx stats --summary` / `ccx report` count how many probable verdicts
  (H13) were later judged again by you or the lead and how many of those the other way; once 5+ were re-judged and
  over 20% overturned, new probable verdicts stop teaching routing (a weak check may pass wrong work as right).
- Verdicts without asking (proposal H13). A finished run nobody judged for 12 h gets a probable verdict from the
  evidence: right when ccx's check passed or the sub-agent self-checked, the independent review (if any) passed, and
  it was neither undone nor sent back; runs without such evidence wait for a person. `ccx undo --apply` records the
  run as wrong. Verdicts drawn this way are marked `soft`, kept apart in `ccx stats` / `ccx report` ("judged by you
  or the lead · N probable"), feed routing only where nothing was learned yet, and any `ccx verify` overrides them.
  `ccx verify --ok 0 --reason unfinished|wrong|overreach|other` records what was wrong; the report counts reasons.
  Runs quietly at session start; `ccx verify --sweep [--after-h H]` by hand.
- H14, a weekly "where it was wrong" in `ccx report` (`ccx/accuracy.py`), this week next to last week: per agent ×
  tier × kind of work the share of judged pieces that were wrong and that needed rework; routing's prediction `p`
  against what happened (Brier score and binned calibration; right = judged right and done by the rung routing
  picked); how many probable verdicts were overturned later; and the acceptance commands that let wrong work through
  (J7). Evaluation runs are left out (`ledger.is_eval`); `ccx report --include-evals` counts them. `ways.pieces` rows
  now carry `ts`, `p`, `attempts` and `ok`.
- H9 statistics without evaluations: `ccx way --stats` (and the builder order `ccx way` uses) leave evaluation runs
  out (`ledger.is_eval`: label `eval-...`, `--no-ab`, ccx's own probes); `--include-evals` counts them. Each agent's
  rates are also split by tier (`tiers`, by the model:effort that finished the piece), so a cheap tier's misses are
  seen apart from the strong one's. On the maintainer's hub (30 days, code) the seven-cores A/B had made codex 116
  judged pieces at 71% first-time-right and claude 51; real use alone is codex 9 at 78% and claude 4.
- `ledger.is_eval(row, runs=None)`: one rule for "this run measured ccx, not the person's work" — label `eval-...`,
  started with `--no-ab`, or ccx's own probe (`selftest`, `quota-probe`). Verdict rows are judged by the run they
  point at (`ledger.runs_by_id`). `--no-ab` is now kept in the run's ledger row (`no_ab`) so it can be told apart.
  Statistics that learn or judge from real use call this to leave evaluations out.
- The session-start line "N delegated piece(s) wait for you" leaves out evaluation runs (`ledger.is_eval`: label
  `eval-...`, started with `--no-ab`, ccx's own probes). On one real hub the count went from 33 to 16. `ccx ui` itself
  still lists those runs.
- agent-delegate: when ccx already ran your `--check` and it passed, don't run it again yourself (H11: that is what
  makes delegating save the lead a turn).
- Read-only sub-tasks are told their shell still works: in a real E8 run gpt-6-luna/low once answered that it had
  no tool to read the file it was asked to read.
- `ccx resume --review auto|on|off`, as `ccx run` has. A write follow-up was always reviewed `auto`, so a Codex-only
  preflight called Claude (haiku) for the review.

### Split: delegation, the lead, projects
- agent-delegate skill, new section 0 "Offer it; the person decides" (H12): before a large, checkable piece of work
  nobody asked to delegate, the lead runs `ccx propose`, offers in one line only when it is worth it, delegates only
  on a yes with `ccx run --proposal ID` (never `--no-ab`, which marks an evaluation run) and always gives
  `ccx verify`; a no is recorded with `ccx propose --no ID`. Section 7 offers a discussion the same way (H4).
  The skill's description now covers that offer; task-routing points to `ccx propose` and `--lead-ctx`.
  `ccx propose`'s line says the odds as a percentage.
- `ccx projects scan` / `ccx projects` / `ccx projects show <name>`: a catalog of the person's projects, found by
  code (no model, no network) under the folders in `projects.roots` (default empty; `ccx config set projects.roots
  "DIR;DIR"`). A project is a folder with `.git`, rule files (AGENTS.md / CLAUDE.md) or a build file, or a README
  right under a root. A folder with projects right inside it and no work of its own (no `.ccx/`, `topics/` or
  STATUS) is a group: not listed, its rules are inherited by the projects inside. Repositories inside a project
  (e.g. `shared/source/X`) are listed too, with `parent`. Dependency, build, backup, worktree, topics and archive
  folders are skipped, and a link or junction to a folder already seen is recorded once (`also_at`). Each entry
  keeps a one-line summary (README / AGENTS first paragraph), aliases (folder, titles, git remote, package name,
  Chinese names in titles), keywords (README titles one level down), the rule files to read first (nearest
  first), state files (STATUS, handoff, .ccx/context.md, topics/), last activity and the latest commit subjects
  and journal lines. The catalog is `<hub>/ccx/projects.json`, on this machine only; a scan of a real workspace
  with 31 projects took about 1.4 s (`ccx/projects.py`, `tests/test_projects.py`).
- The project catalog stays fresh by itself: at session start (`ccx mem delta`, the start-up hook) ccx rescans
  `projects.roots` in a detached, windowless process when the catalog is older than `[projects] refresh_hours`
  (24; 0 = off), or when roots are set and nothing was scanned yet. The start never waits; one scan at a time
  (a start within 10 minutes of the last one leaves it). `ccx projects scan` is still the full manual rescan
  (`ccx/projects.py` `refresh_later`).
- `ccx run --project <name, alias or sentence>`: delegate into a project from the catalog. The name is resolved
  like `ccx where` (one project, else an error listing the candidates); the run goes to that folder and the
  brief starts with the project's rule files (nearest first) and state files. When the project's rule files
  speak of approval, authorization or a freeze, ccx does not start the run: it quotes those lines as written
  (`approval_rules`, file and line) and the lead decides from them, or asks the person, then runs again with
  `--rules-ok`. `ccx where` shows the same lines with its pick. The agent-delegate skill and the session start
  (one line, only when a catalog exists) say: a project named without a path -> `ccx where` first.
- `ccx where "<a sentence>"`: which project a vague sentence is about ("改一下那个桌宠", "the harness PR"), by
  code only, free. Words that say what to do (fix, PR, 改一下, 那个 ...) are dropped; the rest is looked up in each
  catalog entry's name, aliases, path, sub-folder README titles, topics, summary and latest commits / journal
  lines (Chinese by two-character pieces, English with one-letter typos allowed). One clear candidate is given as
  `pick` with its path and the files to read first; when several fit, all are listed with a confidence and why,
  for the person to choose (`ccx/projects.py` `where`).
- One adapter per agent CLI (proposals I1–I4). `ccx/agents/<name>.py` answers the same questions for Codex, Claude
  Code and Gemini CLI: how to run it headless and parse the result, where its sessions live, how to check its
  login, its instruction file and start hook, how permissions are given, its vendor, official or community
  support, the CLI version checked, and what it can do (`can_lead`, `can_work`, `can_resume`, `builtin_subagents`,
  `quota_readable`, `live_cost`, `turn_hook`). `runners.py` keeps the shared parts and re-exports the old names.
  `ccx agents` lists them (plus providers); `ccx doctor` shows each one's vendor, support and capabilities, and only
  the official agents are required. "Another agent" now means another vendor: DeepSeek through the Claude CLI is
  its own vendor (a provider can say `vendor = "..."`), so Claude may review DeepSeek's work. The quota fallback
  lets routing pick the cheapest in total among installed agents of another vendor, and reviewers default to
  routing's cheapest easy-read rung per other-vendor agent; `[review] by` is empty by default and only pins.
- `--as` (in `ccx mem delta`, `ccx fresh`, `ccx lead`) takes its choices from the adapters: an agent is a possible
  lead when its adapter says `can_lead` (`ccx.agents.leads()`), instead of a list written into each command.
  docs/research/2026-10-25-gemini-lead (EN + ZH): what a Gemini CLI lead would need (its SessionStart and
  BeforeAgent hooks exist by its docs), the work in pieces and how big; not built, the person decides.
- DeepSeek as the fourth vendor: an adapter for DeepSeek's own agent, DeepSeek Harness (`--to dsh`; headless
  profile, `--json` events, model in a `--patch` overlay, sandbox in `DSH_PERMISSION_MODE`, session-log upload and
  telemetry turned off; checked against dsh-v0.2.1-rc.3 source, not run for real), and DeepSeek through Codex
  (`--provider deepseek-codex`, a `-c model_providers.deepseek` override with `env_key`; run for real). Provider runs
  on Codex disable `apps` and `plugins` (219k vs 10k input tokens per request, measured) and Codex's own sub-agents.
- DeepSeek can lead, by two routes, tested on a real machine: DeepSeek Harness (`dsh` 0.2.1-rc.3 headless) handed
  work to Codex, and Claude Code running a DeepSeek model (`--bare`, ANTHROPIC_BASE_URL) handed work to Claude.
  `lead_identity()` tells the lead from the environment (`DSH_SESSION_ID`; the provider whose ANTHROPIC_BASE_URL
  Claude Code uses; Codex's config.toml `model_provider`; or `CCX_LEAD`), `--from` accepts dsh and the providers,
  and every run records `caller_vendor` (deepseek on all three routes). `dsh` is `can_lead`; `ccx mem delta --as
  claude` counts the notes for the provider when Claude Code runs one. A Claude sub-agent of such a lead gets neither
  the lead's DeepSeek endpoint and key nor `CLAUDE_CODE_SIMPLE` (which made it bare and "Not logged in").
- ccx finds the `dsh` bundled with the DeepSeek Harness desktop app on Windows from the uninstall registry's
  InstallLocation when it is not on PATH (adapters get an optional `locate()`); `ccx doctor` shows where. Tests set
  `CCX_NO_LOCATE` so they never find a real CLI.
- A dsh session keeps the read-only / write mode it started with, so ccx no longer continues a dsh session across
  read and write (a write task continued in a read-only session could not edit, real run).
- `ccx sync` warns when, with an external snapshot, a lead such as dsh does not load it. agent-delegate says how
  DeepSeek leads (PowerShell 5.1 shell, `--brief-file`, dsh needs `danger-full-access` and what that means). README
  (EN + ZH): leads are Claude Code, Codex and DeepSeek (tested); Gemini CLI untested.
- `ccx discuss "question"` (proposals H3, H4, I7): 2–3 models from different vendors talk a decision through. Roles
  by order (`--with A,B[,C]`, default the installed agents, one per vendor): one proposes, one finds faults
  (`CRITIQUE: objections|agree`, `[must]`/`[note]`), one judges (`RECOMMEND:` plus `[consensus]`, `[disagreement]`,
  `[reason]`); with two vendors the proposer also judges and the result says so. At most 3 rounds (`--rounds`), and
  it stops early when the critic agrees; between turns only the points travel (summary ≤500 characters, ≤8 items of
  ≤300 each), never a whole answer. Every turn is a read-only, ephemeral ccx run with no review and no sub-agents,
  so it is accounted like any run. The result has recommendation, consensus, disagreements and reasons;
  `--dry-run` shows who would take part, the most calls and an estimate from each agent's recent read runs;
  `--show ID`, `--list`. `ccx ui` gets a Discussions page (turns drawn as a conversation, the outcome under it) and
  a "recent discussions" list on the overview. H4: agent-delegate section 7 tells the lead to propose a discussion
  for decisions costly to get wrong and to start one only on the person's yes.
- `ccx discuss` names the model for every turn, so a provider such as `deepseek` (no row in the tier table) can take
  part: it runs on its own model instead of failing with "tier T2 has no deepseek model".
- `ccx discuss` reads the critic as agree / objections / unparsed (`discuss.critique`): `[must]` items count as
  objections even without the `CRITIQUE:` line; no line and no `[must]` is unparsed, which neither ends the talk
  early nor counts as agreement. An unparsed critic, or a judge without `RECOMMEND:` or without tagged items, is asked
  once more in the same session (resume) with the rule repeated; if it still does not keep to it, the turn says
  `unparsed` and the result lists `unparsed_turns` (and `unparsed` for the judge) instead of guessing. `ccx ui` marks
  such turns. Discuss turns now keep their CLI session (`Request.keep_session`) so they can be resumed, and
  auto-archive tidies them like other finished runs.
- H4 in code, not only in the skill: when a lead (Claude Code or Codex, told from the environment, not from
  `--from`) or a ccx sub-agent starts `ccx discuss` without `--confirmed`, it gets the estimate and `"ran": false`
  instead of a discussion; the person typing it in a terminal runs it as before. agent-delegate §7 says to add
  `--confirmed` on the person's yes.
- docs/research/2026-10-25-discuss-three-vendors (EN + ZH, data JSON): the first real three-vendor `ccx discuss`
  (Codex proposes, Claude criticises, DeepSeek judges, T1): independent judge, every tag read, $0.016 against an
  estimate of $0.009–0.021, shown in `ccx ui`. The critic never agreed in three rounds (its `[must]` items were
  refinements); Gemini CLI, `dsh`, Kimi, GLM, Qwen and OpenRouter: not run (not installed / no key). README (EN + ZH)
  says discuss ran for real.
- `ccx discuss --bg` runs the discussion detached, the same way as `ccx run --bg` (one shared `detach()` in
  `ccx/commands/common.py`): the id is fixed and a "starting" record saved up front, so `ccx discuss --show ID` and
  `ccx ui` follow it turn by turn; the detached process's output goes to `<hub>/ccx/discussions/<id>.log`.
- `ccx way "brief" --risk low|visible|critical` (proposals H8, H9): the risk picks one of three ways of working.
  low = one agent builds, another vendor reviews when it is worth it (F1); visible = another vendor plans (`[step]`,
  `[accept]` items), one builds with the plan in its brief, the planner accepts the diff (one fix round; the
  acceptance is stored as the build's review, so probable verdicts see it); critical = two vendors each build a
  version in their own worktree and a third (or the second's vendor in a fresh run) compares them (`PICK: A|B`),
  only with `--yes` because it costs about twice as much; nothing is merged automatically. `--dry-run` shows the way
  and roles. H9: `ccx way --stats` gives, per kind of work (code / read / research / write) and agent, how often a
  piece was right the first time (judged right, no follow-up, no review fix) and how often it needed rework (a
  follow-up, a review fix, or judged wrong), over judged pieces only. With 5+ judged pieces these rates order who
  builds, and a builder right the first time under 50% gets a planner (solo -> plan_build). `ccx ui` shows the
  table under "Who is reliable at what".
- `ccx task resume` restarts a step whose run was killed before its agent session began. A real run killed after
  12 s (seven-cores functional check) left a run record with no session id and no ledger row; resume then only
  printed "do step 1 yourself" and exited 0. Now every fresh run saves the person's brief (`runs/<id>/brief.md`) and
  its acceptance command (`check_cmd` in run.json), and resume starts the step again on the same agent and rung from
  that brief plus the checkpoint brief, telling the agent to look at `git diff` first. The result says
  `restarted: <old run id>`. Checked on a real Codex run (gpt-6-luna low) killed after 4 s.
- `ccx send --to` offers only `codex`, the one it can do (`codex queue`); `--to claude` used to be offered and then
  fail. The README says why: a Claude Code session, terminal or desktop app, has no way in for a message from
  another program; a Claude sub-agent is followed up with `ccx resume <run_id>`.
- Two small fixes from the seven-cores A/B (PR #30): the spend-cap message shows amounts below a cent with four
  places (a $0.0001 cap read "spent $0.00 (cap $0.00)"); agent-delegate tells the lead that a printed result with a
  `run_id` means the delegation ran, so it must not send the same brief again (a real Codex lead did, after a run
  that had already passed) and should use `ccx resume <run_id>` to add to it.

### Share: memory, shared work context, the board
- Shared work context (docs/shared-context.md): ccx reads what a session has been doing from the tool's own session
  file, by code (Claude Code projects record, Codex rollout, dsh session; dsh's zstd files through Node or dsh's own
  Electron), and the other tools can read it. `ccx run --context auto|on|off` attaches the lead's recent asks,
  settled sentences, plan, changed files and latest message, each with time and source, ~1k tokens (auto: write
  tasks only; `[shared_context] run`); `ccx peek claude|codex|deepseek` is a read-only look at another tool's open
  session here; the per-turn hook adds one line per other tool that did something since you last looked
  (`[shared_context] turn = false` turns it off). All of it framed as data, not instructions, in the sub-agent's
  rules, the leads' memory block and the board's AGENTS.md block. Each tool keeps its own context: this is a shared
  summary, not one shared context. A/B on real CLIs in docs/research/2026-10-25-shared-context-ab.md.
- Shared memory in use (proposals H5, H6, I6). H5: `ccx mem suggest [--from-transcript claude|codex]` gathers
  notes worth keeping from a lead session (what the person asked to be done a certain way, decisions, pitfalls,
  each with its source); `ccx fresh` and `ccx handoff --from-transcript` gather them too; the session start says
  how many wait; nothing is written until `ccx mem accept N [--text ...]` (or `ccx mem reject N`). The gathering is
  heuristic and lets ordinary sentences through, which is why the person decides. H6: this project's notes come
  first at session start; each note counts how often it is shown or found (`mem search`), and `ccx mem stale` also
  lists notes nobody used for 60 days. I6: a tool with no start hook (Gemini CLI) gets up to 4 notes that share
  words with the task in its brief (~300 tokens at most, none when nothing matches); `ccx sync` writes the memory
  block into the context file of every tool that can lead (from the adapters, not a fixed pair), naming the hub
  original.
- Shared hub notes now reach Claude and Codex sub-agents too (I6). Before, a tool with a start hook was skipped on
  the assumption that its hook shows memory, but under a sub-agent `ccx mem delta` prints nothing, so hub notes
  never reached Claude or Codex sub-agents at all. Every sub-agent's brief now carries up to 4 notes that share a
  word with the task (`memory.for_brief`, budget unchanged at ~300 tokens); no shared word, no note.
- `ccx mem report [--days 14] [--json]` (H6): who wrote the shared notes that were used and who used them (a
  writer x user matrix), per project, by way of use (session start, search, a sub-agent's brief), and how many
  notes written in that time nobody used yet. `memory.mark_used` now records `by`, `project` and `via`; uses
  recorded before this count as `unknown`.
- `ccx ui` shows "Suggested notes" (H5): each pending suggestion with its kind and source, and a yes / no button
  (`POST /api/suggestion`) that writes it to shared memory or drops it. It is the page's only write and is accepted
  only from the page itself: Host and token as before, plus this server's own `Origin`, `Sec-Fetch-Site`
  same-origin when sent, and a JSON body. A snapshot (`--export`) shows `ccx mem accept N` instead. The overview's
  first line counts them. DECISIONS: narrows "phase 1 is read-only".
- Suggested notes (H5): only the first 3 are shown, at the session start, in `ccx mem suggestions` and in `ccx ui`
  (the person's own preferences first, then decisions, then pitfalls; newest first); `ccx mem suggestions --all` lists
  the rest. The person's call (2026-10-25): the rules only sift, the person judges; no model filter. The rules are
  also tighter: a preference must be a standing rule, not the task at hand (continue, step N, an absolute path, a file
  to change, "put this into X", a proposal/PR id first; "改成"/"统一" are no longer markers); the lead's own sentences
  leave out progress lines, reports (pushed, a commit id, tests pass, headings), fragments under 14 characters and
  "pitfalls" said to the person; bare "原来" no longer counts. This is NOT an accuracy result: on a held-out set (30
  candidates from another session, labelled blind by the coordinating session, not by the person) the new rules agree
  13/30 (old rules 7/30; the target was 4/5), and 2 of 7 notes worth keeping are now dropped.
- Handoffs are no longer lost between parallel sessions: each one has its own file in `.ccx/handoffs/` (`handoff.md`
  is only the latest), and session start lists every handoff to you not seen yet — the newest whole or summarised,
  the others one line each with their file. `ccx fresh` points the new conversation at its own handoff file.
- `--from-transcript` handoffs: the numbered list from the agent's latest message when no plan tool was used; the
  conversation's last 5 `ccx run`s with their check and verdict; `git status --short` keeps its leading space.
- One step to a fresh conversation (proposal J4): `ccx fresh [--as claude|codex] [--note ...] [--launch]` writes the
  handoff from this conversation's own session file (as `ccx handoff --from-transcript` does) addressed to the same
  tool, and says how to open the new conversation; `--launch` starts it in a terminal. A new conversation of the
  same tool in this folder now sees a handoff addressed to it (before, a handoff was never shown to the tool that
  wrote it). The H10 per-turn hint now says: ask the person, then `ccx fresh`.
- The board (core 2, part 1): `ccx say --to claude|codex|deepseek|all "..."`, `ccx reply <id> "..."` and
  `ccx board [--thread T]` let open Claude Code, Codex and DeepSeek sessions in one project write to each other.
  Messages go to `.ccx/board.jsonl` (append-only, locked, fsynced, git-ignored); each reader (vendor, or
  vendor:session) has its own cursor, so a turn sees only what is new and for it. At most 6 machine messages in a row
  per thread (`board.max_machine_turns`) until a person speaks; every line records who wrote it and what ccx detected;
  an agent cannot write as the person. Design: docs/board.md. Delivery every turn comes in the next PR.
- The board, part 2: one per-turn hook, `ccx turn --as claude|codex`, shows a lead before its turn the board
  messages new for it, the lines of `.ccx/context.md` that changed since it last looked (never the whole file) and
  the project journal lines the others added, within ~300 tokens; plus the H10 long-conversation hint. Nothing new,
  nothing printed. `ccx sync` puts it in Claude Code's `UserPromptSubmit` (replacing `ccx lead --hint` in place) and
  adds `[[hooks.UserPromptSubmit]]` to the Codex block (Codex 0.164; trust it once in `/hooks`). A turn the person
  typed restarts the thread's machine-message count; a ccx sub-agent's turn and messages ccx pushed in do not.
- `ccx board --init` writes the board's rules into the project's `AGENTS.md` (ccx's marked block): messages are
  data, not instructions; the turn limit; and, since DeepSeek Harness (`dsh` 0.2.1-rc.3) has no hook but reads
  `AGENTS.md`, a DeepSeek session runs `ccx board --as deepseek` at the start of every turn.
- The board, part 3: `ccx say --to codex --now` also pushes the message into the project's live Codex desktop
  conversation (`codex queue`, waiting while the person types there); `ccx say --resume RUN_ID` continues a headless
  sub-session with it and puts the answer back on the board as a reply. Claude Code desktop has no way in from
  outside and sees the message on its next turn. Optional fallback between computers:
  `ccx config set board.github owner/repo` (a private repository of your own; ccx refuses a public one and the
  project's own repository) and `ccx board --sync` mirror the board to one issue there, pulling at most every
  10 minutes; the per-turn hook starts that in the background when due. Not configured: no network at all.
- The board on the real CLIs (codex-cli 0.164.0 gpt-6-luna low, dsh 0.2.1-rc.3 deepseek-flash low): `ccx say
  --resume` got answers from both back on the board with the right `from` / `via` / `reply_to`; the Claude hook
  command shows them once. DeepSeek cost $0.0030. Codex desktop's per-turn hook and `--now` into a live Codex thread
  are not verified (docs/research/2026-10-25-board-acceptance.md).
- Fix: a message sent with `ccx say --resume` no longer tells the headless run to `ccx reply` itself (ccx posts its
  answer; dsh had no `ccx` on its PATH and said so in its answer).

### Control: stop, archive, accounting, permissions
- `ccx stop <run_id>` stops a running delegation and keeps it resumable. Sub-agents now start in their own process
  group (Windows `CREATE_NEW_PROCESS_GROUP`, POSIX `start_new_session`), and the run record keeps the child's pid,
  ccx's own pid and the host. Stop writes `<run>/stop.request` and kills the whole tree (`taskkill /T /F`,
  `os.killpg`); the run's own ccx writes the final state (`state=stopped`, `kind=user_stopped`, nothing learned) and
  its one ledger row. Only when that process is gone does stop close the record itself; `final.lock` makes sure only
  one of them does. A stop that lands as the sub-agent finishes keeps the finished result. Timeouts, the spending
  cap and Ctrl+C now kill the whole tree too: a grandchild holding stdout open no longer hangs the run.
- Killed and abandoned runs are counted. An attempt stopped mid-run (timeout, spending cap, `ccx stop`) prints no
  final usage line, so its usage is read back: Claude's assistant events in the stream (each message once, or its
  transcript), Codex's session file (rollout; only the growth is counted, as for a resume). Ctrl+C or a crash in
  ccx itself records the attempt in flight as `kind=killed`, the run as `state=interrupted`, with one ledger row.
  `ccx stats`, `ccx show` and `ccx resume` first close every `running` record whose ccx process is gone (a dead pid
  on this machine, or no heartbeat for 10 minutes) as interrupted, with the usage read back, so it is counted and
  can be resumed. `ccx stop` on such a run records the usage too. None of this is learned by routing.
- A Codex attempt stopped mid-run is now counted from the per-request `token_usage_record` lines codex-cli 0.164
  writes to its session file (since the attempt began), falling back to the growth of its `token_count` total.
  Found by a real `ccx stop` (run `20261025-101228-1108`, gpt-6-luna low, stopped after 7.6 s during its first
  request): the request's 19,245 input and 207 output tokens were only in a `token_usage_record`, so the attempt
  was counted as 0. A read-back attempt is marked `recovered` and is never taken as the session's running total,
  so a later `ccx resume` counts its own turn in full.
- Sub-agent sessions are archived as soon as their run's result is final (`sessions.archive = "after_run"`, the
  new default; `hours` keeps archiving only after `sessions.auto_archive_hours`, `off` never by itself): done and
  checked (`--check` passed, or the sub-agent checked itself), or judged with `ccx verify`. Runs that may still go
  on are kept (quota, timeout, stop, kill, blocked, failed check, review issues), and seats, discussions and reviews
  are left alone. `ccx resume` and the 1-hour auto-continue bring an archived session back first (`codex
  unarchive`, codex-cli 0.164; Claude's transcript moved back). A session archived by hand is still not
  auto-continued. Real run (gpt-6-luna low): run `20261025-120720-392d` archived right after its check passed;
  `ccx resume` brought it back and continued the same session (`20261025-120740-b4d6`, 74k cached tokens), which
  was archived again when it finished. Tests switch it off with `CCX_NO_AUTO_ARCHIVE=1` unless they are about it.
- dsh (DeepSeek Harness) sessions are archived too: dsh 0.2.1-rc.3 has no archive command, so ccx adds the run's
  session id to the desktop app's archived list (`<DSH_HOME>/storages/workspace.json`, `global.archivedSessionIds`,
  what the app's own archive action changes) and takes it out on `ccx archive --restore` and before `ccx resume`.
  Only that one id is added or removed; the file is backed up (`workspace.json.ccx-backup`) and replaced
  atomically, and a missing file is skipped. Session folders are never moved.
  Checked once with the desktop app open: the added id stayed for 5 minutes. Not checked: whether the app's next
  own write keeps it, and whether an open window shows it without a restart.
- dsh: while the desktop app is open, archiving (and un-archiving) a session is queued in
  `workspace.json.ccx-pending.json` and written by the first ccx call that finds the app closed (session start,
  the next archive). Checked with the app open (2026-10-25): its next change of its own wrote its in-memory list
  back and dropped the id ccx had added, though the id had stayed 5 minutes while the app was idle.
- Evals archive what their throwaway hubs leave: `scripts/eval/preflight_e2e.py` and the memory units of
  `scripts/eval/seven_ab.py` run `ccx archive --apply` in their own hub at the end (`common.archive_hub`), final or
  not, since nothing continues those sessions and the person's hub never sees them. Sessions from such runs had
  stayed in the apps' session lists (2026-10-25). A run that ends with a final result already archives its own
  session in whatever hub it runs (`sessions.archive = after_run`); a test now covers that case too.
- `ccx uninstall --apply` run once for real (J12, report section 5c), and three things it found fixed: tool files
  keep their own line endings (an LF `config.toml` came back CRLF); after uninstall, `ccx sync` puts the Codex hook
  block back where it was, not at the end (Codex keeps hook trust by position, so moved hooks ask for trust again);
  uninstall now says how to put everything back (`ccx sync --apply`, `ccx skills install --replace --apply`,
  `ccx doctor` — sync alone does not bring back ccx's skills).
- `ccx doctor` has a row "Codex as lead (sandbox)": whether a Codex lead can hand work out with `ccx run`. Real runs
  (codex-cli 0.164, Windows): in `workspace-write` the lead's `ccx run` failed with `[WinError 5] Access is denied`
  on the hub's runs folder; with the hub as a writable root and the network on, ccx ran, but the Claude sub-agent,
  started under Codex's separate sandbox account, refused every edit ("sensitive file") and saved no session, also
  with `~/.claude` writable. Only `danger-full-access` worked. So on Windows the row asks for full access for lead
  sessions (a `[profiles.lead]` example); elsewhere it checks `sandbox_workspace_write.writable_roots` covers the hub
  and `network_access = true` (not checked on a real run there). A `PermissionError` from any command now carries a
  hint pointing at that row. README (EN + ZH) says this next to "Codex leads, Claude Code is the sub-agent".
- `ccx doctor` adds a safety note to "Codex as lead (sandbox)" when Codex runs in full access (every lead command
  has your rights, unsandboxed) and offers a narrower way: `ccx doctor --codex-rule` prints a Codex rule
  (`prefix_rule`, decision `allow`) that lets only this ccx's `run/ask/resume/discuss` run outside the sandbox.
  doctor asks Codex itself whether a rule in `~/.codex/rules/` matches (`codex execpolicy check`) and then reports
  Unknown, not ok: by Codex's docs it should work, but no real run has checked it. ccx never writes the rule.
  README (EN + ZH) carries the same warning; DECISIONS records the options weighed.
- `ccx ui`, a read-only live page on this machine (proposal G1). Left: contents (overview → projects → tasks →
  split pieces), red counts of what waits for you, search, quota by pace. Middle: each task as an org chart — you →
  the lead (model, its own sub-agents as dashed tags, spend vs budget) → one column per worker; a new agent gets its
  own column and colour. Blocks that need you are framed red (your call: needs_write, review still failing, check
  failed, quota/timeout stop, no sign of life for 10 min) or amber (done, waiting for your verdict); the side panel
  shows why, the evidence (what it says, files, check, review) and the `ccx` command for each button, to copy
  (phase 1 never runs anything). Queue splits open as their own level (at most 3); filters, a folded history, live
  tokens of running sub-agents from their session files. Reads only run records, the ledger, queues, session files
  and kept quota readings, incrementally — never a model, never the quota probe. Standard-library HTTP on 127.0.0.1,
  a random port, the token after `#` (sent back in a header, never in a URL the server sees), a Host check against
  DNS rebinding, no CORS, a strict CSP, all data shown as text. Polls every 3 s; the page says "still open" every
  10 s and the server exits 60 s after that stops. `ccx ui --export FILE` writes a static snapshot.
- `ccx config set ui.lang zh|en`: one table (`ccx/ui_static/strings.json`) holds every word of the page in both
  languages and the lines ccx writes into conversations (queue, stale memory, long-conversation hint, and a new
  session-start line pointing at `ccx ui` when delegated work waits for you). Unset: the page follows the browser,
  the lines stay English. Not switched: the checkpoint skill's own output, sub-agent briefs (they stay English).
- `scripts/ui_demo.py`: a throwaway hub of real ccx runs on the stand-in CLIs, to try the page; the fake Codex can
  now write a growing session file while it hangs (`FAKE_HANG_S`).

### Windows fixes
- Codex hooks work on Windows (H7): Codex 0.164 runs hook commands through PowerShell there, where a line that
  starts with a quoted path is just a string, so ccx's SessionStart and UserPromptSubmit hooks ran and failed with no
  output (seen live: the desktop app started and finished them; nothing reached the conversation). `ccx sync` now
  writes them with the call operator (`& "python" "ccx.py" ...`) on Windows. `ccx doctor` warns about a block written
  before this fix: run `ccx sync --apply`, then trust the hooks again in Codex with `/hooks`.
- Codex hooks show ccx's lines (H7, second half): Codex 0.164 reads hook output that starts with `[` or `{` as JSON,
  and when it isn't, counts the hook as failed and drops the output. Every ccx start line begins with `[ccx`, so even
  with the PowerShell fix (#82) Codex saw nothing. `ccx mem delta --as codex` and `ccx turn --as codex` now start with
  a plain line ("From ccx (shared memory and delegated work):"); Claude Code's output is unchanged. Checked with a
  throwaway CODEX_HOME and hub: before, `hook: SessionStart Failed`; after, Completed and the note (Chinese included)
  is in the conversation.
- Paths with non-ASCII characters no longer crash ccx. In a Codex desktop thread whose folder was `...\玩`, the
  start-up hook (`ccx mem delta --as codex`) died: git printed the path in UTF-8, Python decoded it with the system
  code page (GBK), `stdout` came back `None`, and `find_root` raised `AttributeError`. All eleven text-mode
  subprocess calls that did not name an encoding (git in `project`, `learn`, `workspace`, `report`, `archive`, the
  checkpoint skill; `claude mcp get`, the hub's external sync, `codex queue`) now use `encoding="utf-8",
  errors="replace"`. `tests/test_encoding.py` checks the source so a new call cannot leave it out (CI runs on UTF-8
  systems, where the crash cannot show). Reproduced and checked on Windows in a folder named `玩项目`.
- No more terminal windows popping up on Windows. `ccx run --bg` and the background benchmark refresh were started
  with `DETACHED_PROCESS`, so they had no console and every git / codex / claude call they made opened a new visible
  console window; the same happened when a desktop app ran ccx as a hook. Background processes now get a hidden
  console (`CREATE_NO_WINDOW`), and when ccx runs without a console at all it starts its children with
  `CREATE_NO_WINDOW` (`ccx/winproc.py`, installed on import; a process that has a console is left alone, so output
  in a terminal is unchanged). Checked on Windows: from a console-less parent, a child got a visible window handle
  before and none after (`tests/test_winproc.py`).
- Windows: writing a run record retries for up to 3 s when another process has `run.json` open (`ccx stop` or
  `ccx show` polling it); before, the replace was refused for that moment and a stopped run's final state stayed
  `running` (seen in CI on PR #37). The stop tests now wait for their background ccx before the temp folder goes.
- Windows: reading a run record retries for up to 3 s when the run is replacing it at that moment (the read side of
  the write retry): a test polling a live run failed once in CI with PermissionError on `run.json`. `ccx` itself
  reads records through `ledger.read_record` (show, stop, the interrupted-run sweep).
- Windows: background discussions and the board now wait for a reader too when they replace their state files
  (`ledger.replace`, the retry `run.json` got in #48); a background discussion's state write failed once in CI
  (PR #67). `ccx discuss --show` reads the state with the same retry.

### Evaluation, docs and the project
- Seven-cores evaluation, round 1 (Claude Code + Codex, real runs): `scripts/eval/seven_ab.py` runs four randomised
  paired A/B comparisons (self vs delegate, fixed model vs routing, review off vs on, without vs with project memory;
  3 rounds per task, resumable, budget-capped) and `scripts/eval/seven_func.py` the functional checks (Codex lead ->
  Claude sub-agent, kill then `ccx task resume`, `ccx undo`, the spend cap). Three medium and three memory tasks join
  `scripts/eval/tasks.py`; fake-CLI tests cover the schedule, resuming, the statistics and the undo check. Plan and
  report in `docs/research/2026-10-24-seven-cores-plan.md` and `-ab.md` (EN + ZH), de-identified data in
  `docs/research/data/`.
- `scripts/eval/seven_ab.py`: the memory group has a third arm, `hubmem`: the same note only in the shared hub
  journal (`ccx mem add`), nothing in the repo. Every memory unit runs in its own throwaway `CCX_HUB`, so the
  person's hub is never read or written and no other note reaches the brief; each unit records `note_in_prompt`
  (the note was in the sub-agent's first prompt). The summary reports it as `memory:hubmem` (nomem -> hubmem),
  outside the Holm family of the four primary comparisons. Real run (codex gpt-6-luna low, 3 tasks x 3 rounds,
  paired with round 1's `nomem` units, $0.025): hidden test passed 9/9 vs 0/9 (McNemar p = 0.0039), the note was in
  the prompt 9/9; median $0.0030 vs $0.0019 and 29.5 s vs 23.5 s per unit. Limits: the control is round 1's (an
  earlier batch, before the I6 fix, the person's hub instead of an empty one), the tasks are made so the brief
  leaves out exactly what the note says, and each hub held just that one note; nothing here measures picking the
  right note among many.
- H15: `scripts/eval/preflight_e2e.py`, a release preflight on the real CLIs with tiny tasks, judged by files, records
  and the ledger: delegate (Claude-led task to a Codex sub-agent, hidden test passes), followup (`ccx resume`, same
  session), stop (`ccx stop`: stopped, counted, one ledger row, then `ccx resume` on the same session), undo,
  handoff (written, shown by the receiving start hook, and a model given that names the next task), and with
  `--agents all` also review and the Codex -> Claude direction. A throwaway hub, `eval-preflight:` labels, `--no-ab`,
  and a spend cap (default $0.50) read from that hub's ledger after every step.
  First full pass, Codex only (gpt-6-luna low): all five steps passed for $0.013. A real stop -> resume from an
  earlier pass: stopped run `20261025-113353-a5b3`, ledger row `{"kind": "user_stopped", "ae_usd": 0.002088,
  "usage4": {"input_tokens": 20049, "cached_input_tokens": 0, "output_tokens": 167}, "sessions":
  ["01a173b2-67c3-7723-9a0d-2397972498e7"]}`, resumed as `20261025-113359-8b50` in that same session.
- Measured H11 (first batch), E8 and F9 on the real CLIs ([report](docs/research/2026-10-24-h11-e8-f9-measurements.md), about $0.56 in all). New
  `scripts/eval/`: `h11_compare.py` (paired lead-does-it vs lead-delegates on generated repos with hidden
  acceptance tests, verdicts via `ccx verify`, spend cap), `e8_handoff.py` (a real outgoing lead, `--from-transcript`,
  a receiver that sees only the handoff; `--cut-after` kills the lead mid-work), `f9_subagents.py` (on/off, children
  counted from the ledger and the session files). Fixed in `ccx handoff --from-transcript`: in a git worktree inside
  the main checkout it took another session's transcript and git state (now the lead's own folder first); the Claude
  desktop plan tool's `advance` / `done` / `start` updates were ignored, leaving the plan at its first state.
- J0 baseline of the lead's own cost: `scripts/eval/j0_baseline.py real` (the real lead sessions and the ledger, no
  model calls) and `tasks --ref REV` (three fixed lead tasks in a clone at that commit with the person's default
  setup, answers checked against the clone); rerun after J1–J6 with the same arguments.
- `scripts/eval/j0_baseline.py real` counts only conversations a person drove: it leaves out the sessions of every
  ccx ledger (this hub's, the temporary hubs eval scripts leave under the temp folder, and `--ledger FILE`) and
  every headless session (Claude `-p`, entrypoint sdk-*; `codex exec`), which is how ccx sub-runs
  (CCX_ROLE=subagent) and eval leads run; `--keep-headless` gives PR #6's reading. New `--until ISO` re-reads an
  earlier window with the same rules, `--tag` names a reading, `compare --before T1 --after T2` puts two side by
  side, and each reading now carries `ccx lead --cache`'s breaks and causes inside the window. By default it reads
  only this repository's conversations (main checkout and worktrees); `--project DIR`, `--all-projects`.
- Claude sub-runs (and eval leads) no longer inherit `CLAUDE_CODE_ENTRYPOINT`: started from the desktop app, a `-p`
  run's session file said `claude-desktop` and looked like a person's conversation; now it says `sdk-cli`
  (checked with Claude Code 2.1.309).
- README (EN + ZH): the "does it save" numbers come from the seven-cores A/B round 1 (total spend ratio 1.02, total
  tokens 3.3x, about 23 s slower, one lead request fewer per task), each row says whether it is measured or
  extrapolated and where it comes from; the long-conversation saving (~$0.07 a small task) is marked extrapolated.
- Front page brought up to date for relayline: README (EN + ZH) opens with the name, one sentence of what it is and
  a table of seven things it does with where each stands; the "Measured" table now carries the 2026-10-24 results,
  the unfavourable ones included (small tasks save only when the lead trusts ccx's check; Codex's own sub-agents never
  started on luna low); new commands (`ccx lead --breakdown/--cache/--suggest`, `ccx sum`, `ccx fresh`, `ccx trial`,
  `ccx agents`) in the command list. New banner, architecture (several agent CLIs, ccx, personal and project layer,
  `ccx ui`) and social preview from `scripts/make_assets.py` (names only, no vendor marks); `scripts/make_demo.py`
  now shows ccx rerunning the check; fresh `ccx ui` screenshots; `scripts/ui_demo.py` gains `--port` and `--plain`.
  The website (`site/`, EN + ZH) follows the README.
- Renamed to **relayline** (was `claude-codex-bridge`): the GitHub repo, the package name in `pyproject.toml`, the
  install command (`pipx install git+https://github.com/SUPERD6/relayline`), and the links in the README, website,
  CONTRIBUTING and issue templates. The `ccx` command and the `ccx/` package are unchanged; GitHub redirects the old
  URL. The README now opens by saying how it differs from CCB and from OpenAI's codex-plugin-cc.
- Research on similar projects (proposals J8–J10), docs only: `docs/research/landscape.md` / `.zh.md` covers OpenAI's
  official codex-plugin-cc (facts with sources, overlap, a coexistence plan that is not implemented yet, tests still to
  run), a comparison of similar projects (also a new "Similar projects" section in both READMEs) and eight name options
  checked against GitHub and PyPI for the user to choose from. Nothing is renamed.
- STATUS is one page (proposal J6): what is going on now, the next three items and a short "how sure we are";
  the old 24 KB page moved to `docs/STATUS-archive.md` / `.zh.md` as it stood. AGENTS.md no longer tells every
  agent to read it first, only when it needs to know where things stand — anything read at start-up is re-read
  on every later turn.
- `ccx/delegate.py` split by job (proposal J11), behaviour unchanged: `prompts.py` (what a sub-agent is told),
  `plan.py` (which rungs a run tries, budget and provider checks, the fallback to another vendor), `workspace.py`
  (worktree, ccx's re-run of the check, the snapshot and `ccx undo`), `verdicts.py` (`ccx verify`, built-in
  verdicts, probable verdicts), `review.py` gains the review step itself, the Codex accounting helpers move to
  `ccx/agents/codex.py` and writing a run record to `ledger.py`. `delegate.py` (988 → 547 lines) keeps the run loop
  and re-exports the old names, so `from ccx.delegate import ...` still works.
- Change notes per PR (proposal from the coordination handoff): a PR adds `changes/<PR>.md` with its CHANGELOG lines
  instead of editing `CHANGELOG.md`, and `scripts/collect_changes.py` folds them in at release (preview by default,
  `--check`, `--apply`, `--version X --title ...`; keeps CHANGELOG's line endings). `docs/STATUS.md` is edited only by
  the lead session. Parallel PRs no longer conflict on either file; the tests check the notes' format.
- `ccx doctor` warns on version drift (I8): when an agent CLI's installed major.minor differs from the adapter's
  `tested_version`, a `<agent> version` row says so; for an official adapter it asks for the release check (H15: real
  read, write and resume runs on that version), for a community one it says not verified on that version.
- `ccx/agents/_template.py` and `tests/fakes/fake_template.py`: a working skeleton for a new agent CLI (not
  registered), run end to end by `tests/test_agent_template.py`. CONTRIBUTING (EN + ZH) points at it; its step 1 no
  longer names the old `runners.py` tables. README (EN + ZH) explains official vs community.
- `ccx doctor` notices OpenAI's codex-plugin-cc (J8): installed or enabled in Claude Code (`codex@openai-codex`), it
  reports `info` (its SessionStart/SessionEnd/Stop hooks run beside ccx's) and `WARN` if ccx's own SessionStart hook
  is there more than once. README's "can be used side by side" now says not tested together yet.
- Tests: `tests/conftest.py` gives every test its own hub, Codex and Claude homes and user config under its own
  temp folder (and drops a live run's `CCX_DEPTH`/`CCX_RUN_ID`), so a test that forgets to set them never reads or
  writes the machine's real `~/.ccx`, `~/.codex` or `~/.claude`, and tests share no state. The shared test base
  retries removing its temp folder for up to 10 s: on Windows a background ccx (`--bg`) that just finished still
  holds the folder as its cwd for a moment.
- Tests no longer see the machine's own provider keys (`*_API_KEY`, `*_AUTH_TOKEN`): with a real
  `DEEPSEEK_API_KEY` set, `test_missing_key_is_a_clear_error` failed on that machine only.
- `ccx -h` lists commands by use: everyday (setup, doctor, run, ask, resume, stop, verify, ui, where, projects, peek,
  board, say, reply), memory and context, accounting and reports, then maintenance and advanced as names only. The
  description now says what ccx is (a cost-saving team of Claude Code, Codex and DeepSeek). No command or option
  changed; a test checks every command is in exactly one group.
- README (EN + ZH) cut to one promise (spend less), four pillars with one sourced measurement each, and a three-command
  quick start; the details moved, unchanged, to docs/features, docs/install, docs/measured and docs/faq (EN + ZH).

### Added before the tag (#96–#104)
- The repository is now a plugin marketplace: `claude plugin install relayline --marketplace SUPERD6/relayline`
  gives Claude Code the four skills and ccx's SessionStart / UserPromptSubmit hooks (they run the plugin's own
  `bin/ccx`); `codex plugin marketplace add SUPERD6/relayline` + `codex plugin add relayline@relayline` gives Codex
  the skills. Where the plugin is enabled, `ccx sync` leaves the Claude hooks and the four skills to it and removes
  its earlier copies, so nothing runs twice; `ccx doctor` reports the plugin, warns when a hook is there twice and
  when ccx itself is not installed. `bin/ccx` now finds a Python 3.11+ (`python3`, `python` or `py`).
- Fix: a plain terminal was taken for a Codex lead when the person had `CODEX_SQLITE_HOME` or the installer's
  `CODEX_INSTALL_DIR` set for good (any `CODEX_*` but `CODEX_HOME` counted). `ccx say --from claude` then failed with
  "runs inside codex", and `ccx run` recorded the caller as Codex. Codex is now recognised by the variables it sets
  for the commands it runs (codex-cli 0.164, checked on a real run: `CODEX_THREAD_ID`, `CODEX_SESSION_ID`,
  `CODEX_TOOL_CALL_ID`, `CODEX_CI`, `CODEX_SANDBOX*`).
- Independent review: a reviewer's summary without the `REVIEW: pass|issues` line (e.g. written in Chinese) no
  longer ends as `unclear` when its items are tagged: `[must]` items make it `issues` (so the fix round runs), only
  `[note]` items make it `pass`; the verdict carries `format: lenient`. The prefix also tolerates markdown and a
  full-width colon. Found in the seven-cores round 2: haiku named the real bug as `[must]` and the run stayed unfixed.
- `ccx way --label` labels the build runs (e.g. `eval-...`, so H9 and probable verdicts leave an evaluation out).
- Seven cores, round 2 (cores 4–7): plan, report and scrubbed data in `docs/research/` (`scripts/eval/r2.py`,
  `scripts/eval/tasks_r2.py`); `scripts/eval/common.read_jsonl` splits on `\n` only (U+2028 inside a JSON string broke
  it).
- `ccx ui` and the session-start "N delegated piece(s) wait for you" leave out evaluations and tests by default:
  eval-* labels, `--no-ab`, ccx's probes (now also `startup-probe`, `two-way-*`), runs in the system's temporary folder
  or inside a project's `.ccx` folder (unless the hub itself is temporary), and the projects and lead conversations
  there. A "show evaluations and tests" switch on the page brings them back.
- `ccx verify RUN --dismiss --note why`: a test or leftover counts neither right nor wrong. It leaves "waits for you",
  `--sweep` skips it and routing, splitting and the statistics leave it out (`ledger.is_eval`); a later `--ok`
  undoes it, and a run that already has a verdict cannot be dismissed.
- `ccx batch`: a plan task can set `"review"` (auto|on|off, as `ccx run --review`) and `"risk"`; both were dropped
  before, so a batch always reviewed with the defaults (a real 3-task batch spent $0.04 of its $0.05 on reviews).
- dsh archiving: the "queued" message now says the desktop app has to be quit from the tray; closing its window
  leaves it running, so ccx keeps the id queued (seen on a real machine 2026-10-25; once quit, the next session
  start wrote the queued ids, and the reopened app did not overwrite them on start; its own next write is not
  observed yet).
- New skill `project-manager` (proposal K3) for a lead session that coordinates others: one sentence in, find the
  project with `ccx where`, choose the shape, dispatch with `ccx run --project`, check, archive, report in a line or
  two. Default shape from the second seven-cores round: one cheap model plus another vendor's cheap review; parallel
  only when speed is wanted and the pieces are independent ("faster, not cheaper"); large work gets a reviewed split
  draft first. It asks the person only before sending outside, merging the main branch, spending over a cap, research
  approval, or when the project is unclear. A test checks that every ccx command and flag the skill names exists.
- `--review auto` now judges weak evidence from the run itself, with no history needed: a write run that changed
  code is reviewed once (on the other vendors' cheapest rung only, within `weak_daily`) when there is no `--check`,
  when the check runs no tests (`exit 0`, a linter, an import), or when the tests it runs never name a changed code
  file or a changed public function. A passed check whose tests reach the change is not reviewed, nor are read-only
  runs. Round 2 of the seven-cores A/B: auto fired 0 times in 36 runs, while review on raised right first time from
  33/36 to 36/36 for +$0.004 a task; replaying the 18 trap tasks' reference changes, the new rule fires on 4,
  inventory among them (its visible test never calls `low_stock` or `remove_stock`).
- `ccx q`: when the whole `q run` process tree was killed, the run in progress stayed `running` and its spend never
  reached the ledger or the item (r2 group 9, 4-I). `q run`, `q resume` and `q ls` now close such runs as
  interrupted first (`recover.sweep`, as `ccx stats` does, with the usage read back from the session file), and
  `q resume` adds what the item's runs since it went `doing` spent to its `cost_usd`.

## 0.4.0 — 2026-10-24 (routing from public benchmarks and total cost, quota by pace, work queue, reviews, handoff from the session file)
- Highlights: proposals E and F, the F1 live trial and the fixes below; 201 tests. Details per item follow.
- Review: `auto` also reviews code changes of 50+ changed lines (`[review] min_lines`, docs not counted).
- `--no-subagents` also disables `multi_agent_v2` and says the rule in the brief: codex-cli 0.164 offers its v2
  agent tools even with both features disabled (F9 live check, 4 runs; luna started no sub-agents on or off).
- CI: a push runs Linux 3.11/3.13 + Windows 3.11 + one package check, docs-only pushes skip; tags, PRs and manual
  runs get the full matrix (private-repo minutes ran out with the full matrix on every push).
- `ccx doctor` no longer advises trimming an external snapshot (the user's own shared rules file).
- Skills: narrower triggers, optional numeric splitting, planning apart from authorization; agent-delegate says
  how to use `--review/--risk` and "交接给 X" (`handoff`, or `--from-transcript`).
- F1 live trial (2026-10-24) and fixes. 8 seeded diffs (5 with a known bug, 3 clean), each reviewed by Claude haiku
  and Codex luna, twice; 4 real small tasks run twice through `--review on`. Old brief: 10/10 bugs caught, but haiku
  flagged all 3 clean diffs and luna 1 (speculative edge cases, "tests not run"). New brief: issues are `[must]`
  (makes the change wrong for the task) or `[note]`; only `[must]` makes a fix round; the reviewer is told it
  cannot run commands and what ccx's check returned. Result: luna 5/5 bugs, 0/3 false alarms; haiku 4/4 and 0/2,
  with 2 reviews that ran out of structured-output retries -> a review that can't finish now tries the next
  reviewer (`[review] also`). In both real rounds the review found the same real bug (an invalid size returned []
  instead of raising when page was also invalid); one fix round fixed it. Review cost: luna about $0.0017, haiku
  about $0.0037 per review. Also fixed: a Claude sub-agent could not run a `--check` command spelled with a full
  python.exe path (not covered by `Bash(python:*)`): the exact check command is now allowed; sub-agents are told not
  to commit, push or switch branches (haiku committed its work in both rounds; checked live, it no longer does).
  201 tests.
- Independent review when it matters (proposal F1): after a write run that changed files and passed its check,
  another vendor's cheap model (`[review] by`: Codex work -> Claude haiku, Claude/DeepSeek work -> Codex luna) reads
  the diff against the task and answers `pass` or `issues` with `file:line`. `--review auto` (default) reviews only
  when `--risk` is visible/critical, the sub-agent listed open questions, or its claimed files don't match the
  actual diff; `on` reviews every write run, `off` none. Issues go back to the same sub-session for one fix round,
  which is reviewed again; still failing -> `kind: review_failed` (a queue item fails). The lead sees
  `review: {verdict, reason, by, issues, usd}`. The review run is its own ledger entry; it never fails the work if it
  can't run.
- Handoff fallback (E8): when the code can't read a session file's format, a routed sub-agent reads it and writes the
  handoff (model chosen by routing, not fixed; `--no-model` to skip); git state and unfinished work are still added
  by code. 199 tests.
- Handoff from the session file (proposal E8, with B): `ccx handoff --from-transcript codex|claude [--session ID]
  --to X` assembles the handoff by code, no model, from the outgoing lead's newest main session in this folder (ccx
  sub-runs and headless Codex sessions skipped): the first goal, its plan list, the person's last messages, its last
  conclusion, changed files, the last failed commands, `git status`/`diff --stat`, unfinished checkpoint and queue
  work, and the transcript path; app-injected blocks are dropped, secrets masked, about one page, marked "check
  before trusting". Text given as well is added below it. `ccx task resume` after a quota stop passes the cut-off
  session's extract to the fresh agent. Formats checked against Codex 0.164 rollouts and Claude Code transcripts.
  191 tests.
- Memory that doesn't go stale silently (proposals E7, E9): `ccx mem add --source … --supersedes N`, `ccx mem
  verify N | search <words> | stale`; a replaced note is no longer pushed or folded into the snapshot; notes nobody
  wrote or checked for 30 days are flagged "to check" at session start; the start-up delta shows the newest lines
  first within ~600 tokens. README says which memory is for what (standing rules → the user's shared instructions,
  with consent; project facts → `ccx mem --project`; each tool's own memory is not copied). 184 tests.
- Don't cut in (proposal F6): `ccx send` into a live Codex conversation first reads its session file; while a turn
  runs or within 90 s of the person's last message it waits (`--wait`, 120 s), then holds the message and says so
  (`--force` sends anyway). 181 tests.
- Named seats and clear restores (proposals F4, F5): `ccx run --seat reviewer` reuses that role's sub-session in
  this folder for a week (up to 30 tasks; `--new` starts it over) and auto-archiving leaves seats alone; `ccx q
  resume` reports how each interrupted piece came back — resumed (same session), fresh, decide (quota, login,
  needs_write, over budget) or failed. 181 tests.
- Built-in sub-agents on by default (proposal F9, reverses C4): a Codex sub-agent may use multi_agent with its
  children on the routed model and effort and at most 3 at a time (`-c agents.default_subagent_model=…`,
  `agents.max_concurrent_threads_per_session`; `[subagents] max_threads`), a forked Claude its Agent tool; a
  watchdog in `execute()` stops a run whose Codex children spent over `[subagents] max_usd` ($2), `kind:
  over_budget`, not learned. `--no-subagents` turns them off (`--allow-subagents` is now the default). Codex keys
  from its config reference, not yet seen live. 180 tests.
- Work queue (proposals F3, F2, F7): `ccx q add | run | resume | tree | ls | done | budget` keeps a project's pieces
  in `.ccx/queue/queue.jsonl` (append-only, locked, fsync'd): dependencies decide the order, every ready piece runs
  in parallel through the normal routing, an item keeps its run id, cost and summary, `--check` and `--budget` per
  item, a queue-wide budget stops the run. A sub-agent that finds its piece too big returns `SPLIT:` with the parts;
  ccx stops that run without escalating or learning (`kind: split`), adds the parts as children (≤ 3 levels, sharing
  the parent's budget), and closes the parent when all are done. Roles are the lead's call per piece (F2). The
  session-start hook mentions open queue work. 179 tests.
- Self-check before returning (proposal F8): every brief now ends with "check your own work" (tests, re-read the
  changes; what changed and why in the summary, doubts and decisions for the lead in open_questions). With
  `--check CMD` (or `"check"` in a batch task) the sub-agent is told to run it, and ccx runs it again after the
  sub-agent says done: a failing check is `kind: check_failed` with a hint, learned as a failure; a passing one
  counts as verified. 174 tests.
- DeepSeek efforts (proposal E6): flash has low, high and max rungs, chosen by difficulty like any ladder
  (low → high → max → Claude on failure); deepseek-v4-pro is no longer a rung or the provider's default model
  (weaker than flash in every source, ~2.5× the price) but stays callable with `--model`. 172 tests.
- Quota by pace (proposal E5): `ccx/quota.py` projects each window's use to its reset from the last 48 hours within
  the current window (a later reset time or a drop in use starts a new one, so plan changes are handled; under six
  hours of readings it is too early and the current share stands); every window counts and the tightest decides.
  Codex is read from its logs at every call (now with `resets_at`); Claude's 5-hour and 7-day windows are kept from
  every Claude run's `rate_limit_event`, and a tiny probe refreshes them when over an hour old (`[quota]
  probe_claude`, `CCX_NO_QUOTA_PROBE`). `ccx quota [--probe] [--backfill]`. Routing prices quota with the projected
  share. First real reading: Codex 28% used, 35%/day → 242% at reset (priced 2×); Claude 6% weekly after the plan
  upgrade. 171 tests.
- Total cost (proposal E4): routing and the three-way choice pick the lowest money + quota shadow price (30% of the
  API price with room, rising to 100% between 60% and 100% used, 200% beyond) + time (minutes × $0.005 / 0.02 /
  0.10 per tradeoff, measured per rung once recorded) + risk (chance of failing × $0.5 / 3 / 20 by `--risk`) among
  options that reach the success target. Replaces the 1.5×/held-back quota rules and DeepSeek's 70% gate (the
  daily cap stays). `ccx route` passes quota and risk; rows show each part. First real run: a 20-minute fix goes
  to DeepSeek flash (0.13) over Sonnet built-in (0.20) and Opus itself (0.49). 168 tests.
- Local benchmark sources (proposal E2): `<state dir>/bench-sources/*.py` plugins (`NAME`, `CREDIT`, `fetch(get)`,
  optional `available()` and `KIND_WEIGHTS`) are fetched with the built-in sources and merged the same way; not set
  up = skipped, not a failure; a broken plugin never stops the others. For data whose terms allow only personal use,
  it stays on that machine — nothing of it is in the repository.
- Difficulty in a standard unit (proposal E11): `--minutes N` (how long a skilled engineer would need, METR's unit)
  gives b = log2(N), blended 60/40 with the rubric; route rows show each rung's 50% task length (`h50_minutes`).
  `ccx/signals.py` measures the files a brief names (count, lines, folders, tests) and fills rubric items the lead
  left out; a per-lead bias is learned from outcomes (failing more than predicted raises its b), with a log of
  estimate vs real time; `task_routing.py refit` suggests rubric weights by logistic regression (advice only).
  The routing CLI's rubric flags are now optional when `--minutes` is given. 166 tests.
- Abilities from several benchmarks (proposal E3): `scripts/merge.py` matches each source's rows to rungs (model
  family, version, effort; `[aliases]` in the priors), fits score → theta per benchmark on the Claude/Codex anchors,
  combines by relevance for the kind of work ÷ fit error (mismatches halved, no benchmark above half), and blends
  with the hand-set prior; learned offsets stay on top. `--kind code|read|research|write` on `ccx run`/`route`/
  `task_routing.py route` (read-only defaults to `read`). Route rows show `theta_prior` and `bench`. DeepSeek flash's
  hand prior goes back to a guess (3.5) and the ten calibration tasks are recorded as outcomes instead. 165 tests.
- Public benchmark data (proposal E1): `skills/task-routing/scripts/benchmarks.py` (standard library) fetches Epoch
  AI's benchmarking hub (ECI, GPQA, SWE-bench Verified, SimpleQA, FrontierCode, Terminal-Bench, METR, WebDev Arena,
  HLE), LMArena's leaderboard dataset (text, factuality, agent outcome, tool hallucination, bash reliability) and
  models.dev prices into `benchmarks.json` beside the routing state. `task_routing.py refresh [--if-stale]` /
  `sources`, `ccx bench [refresh]`; the session-start hook refreshes a week-old copy in a detached process (failed
  sources retried after 6 hours, brief 5xx retried; offline keeps the old copy). Every output carries the credits
  (CC BY 4.0 / MIT). First real fetch: 1210 + 2190 scores, 104 prices, 7.7 s. 160 tests.
- Read-only or write, inferred (approved 2026-10-23, done 2026-10-24): without `--mode`, `ccx run`, `ccx batch` and
  `ccx route` decide from the task text (`ccx/modes.py`): an explicit read-only phrase wins, then edit verbs
  (English and Chinese; English words that are often nouns, like "change" or "fix", only when not after an article),
  then analysis verbs; an unclear text keeps the old default (write) and says so. `--mode` always wins. The decision
  and its reason go into the route output, the run record and the ledger (`mode_source`: explicit / inferred /
  default), and routing prices the start-up with it. A read-only sub-agent that needs edits stops with
  `NEEDS_WRITE`; ccx returns `kind: needs_write` with a hint and does not escalate or learn from it. README FAQ: both
  sides run in work mode (`codex exec`, `claude -p`), not a web chat. 154 tests.
- DeepSeek as its own agent (proposal D, 2026-10-24). D1 measured with `ccx selftest --provider deepseek`: with
  `--bare` a DeepSeek run starts with 1.5k tokens per request (ccx's slim Claude start: 13.6k); a tiny read cost
  $0.0009 on flash (4.7 s) and $0.005 on v4-pro (8.8 s) at peak price. D2: flash passed 10 of 10 checkable tasks in a
  clone of this repository (b 1–5, $0.054 in all) → theta 4.5 (posterior mode 5.3, set at the low end); v4-pro stays
  a guess. D3: `deepseek:*` rungs in routing; `--to deepseek` (or `--provider deepseek`) runs on Claude Code with
  DeepSeek's key and records under its own agent; a failed DeepSeek ladder continues on Claude in a fresh session
  (`[escalate_to]`). D4: pay-per-token agents are offered only once every subscription is at ≥ 70% quota
  (`ccx run/route --quota claude=0.8`; Codex's is read from its logs); off-peak hours are priced at half
  (`[offpeak]`). D5: `daily_usd` per provider (default $1) stops it for the day; the ledger keeps cost per agent and
  `ccx report` shows DeepSeek on its own line. D6: agent-delegate's `references/three-way.md` says which work suits
  it. Also: through a provider the CLI's own cost figure (priced with Claude's table, 15× too high here) is ignored.
  150 tests.
- Security fix: a provider run (DeepSeek through Claude Code) started from inside a Claude Code / desktop session
  inherited that session's login, and Claude Code sent the caller's own credential to the provider's server instead
  of the provider key (found in the first live DeepSeek run; the server answered 401). Provider runs now drop the
  caller's auth variables, pass the key as `ANTHROPIC_API_KEY` and add `--bare` (auth strictly the API key; OAuth and
  keychain never read — claude 2.1.309). Checked against a local server that records which headers arrive: before,
  an `Authorization` header that was not the key; after, only the key in `x-api-key`.
- `ccx selftest --provider deepseek` tests each model of a provider.
- Measured (proposal C1, 2026-10-24): a Claude Code built-in sub-agent (Agent tool, Haiku) starts with 58.4k tokens
  of context in its first request — 4.3× ccx's slim start — and a tiny read task cost $0.0083 (via ccx: $0.0029 to
  Claude Haiku, $0.0023 to Codex luna). A Codex sub-agent's own multi_agent child is a separate session (22.2k first
  request) whose tokens are not in the parent's reported usage: 59% of that run's real cost was missing.
- Accounting (C5): after each Codex attempt ccx adds the usage of the sessions it spawned (`codex_children`,
  counted as growth so resumed sessions and retries count once); the dashboard no longer bills those children to the
  lead, and children of a lead session show as a new "Codex · built-in sub-agent" stream. 141 tests.
- Three-way choice (C2): `ccx route … --lead <rung>` adds `choice` — do it yourself, hand it to your own built-in
  sub-agent (Claude Code's Agent tool on Haiku/Sonnet/Opus; Codex's multi_agent on the lead's model), or delegate
  through ccx. Built-in options are priced with their measured start-up (58.4k / 22.2k) as one attempt (ccx cannot
  escalate them); `--needs undo,worktree,other-vendor,resume` rules them out; quota pressure avoids an agent at ≥ 90%
  and counts it 1.5× at ≥ 70% (Codex's quota is read from its logs, Claude's from `--quota claude=0.4`). A delegated
  option still has to be 15% cheaper than doing it yourself and reach 0.6 success. `self_vs_delegate` is unchanged.
  143 tests.
- Built-in work, carried out (C3): `choice.how` says the next step — for a built-in sub-agent, which model to give
  the Agent tool and the `ccx verify --builtin <rung> --b <b> --ok 1|0 --agent-id <id>` that records the verdict (cost
  read from that sub-agent's own transcript or rollout) into routing. `skills/agent-delegate/references/three-way.md`
  explains the three ways.
- Sub-agents don't start their own sub-agents (C4): Codex runs get `--disable multi_agent`, forked Claude runs
  `--disallowed-tools Agent` (slim Claude runs have no Agent tool anyway). `ccx run --allow-subagents` lifts it; the
  children's tokens are then counted into that run. The Claude tool name was checked against `claude --help` 2.1.309,
  not in a live run. 145 tests.
- Follow-up skill audit: reuse explicit delegation choices and valid checks, remove checkpoint-to-routing coupling, and require authorization for context/memory maintenance.
- Skill guidance: narrow task-routing triggers; make numeric task-split planning optional and preserve delegation authorization. Keep estimates distinct from measurements and avoid mandatory skill chains.
- GitHub look: README.md / README.zh.md open with a banner (light/dark `<picture>`), badges, a three-command start, an
  animated demo, measured numbers, six features, an architecture diagram and an FAQ. Images live in `docs/assets/`
  and are regenerated by `scripts/make_assets.py` (banner, architecture, social preview) and `scripts/make_demo.py`
  (the demo, from a real session against the stand-in CLIs).
- Website: `site/` (English and Chinese homepage, one stylesheet, no CDN, light/dark) built by
  `scripts/build_site.py` into `_site/` with the images from `docs/assets/` and a sample dashboard — the real
  `ccx report` on stand-in data, marked as such on the page. `.github/workflows/pages.yml` deploys it, manual only.
- Repository front matter: CONTRIBUTING (EN/ZH, including how to add an adapter for another agent CLI), a short
  code of conduct, issue forms (bug, idea; security goes to a private advisory) and a PR template; a 1280×640 social
  preview in `docs/assets/social-preview.png`.
- Dashboard: negative amounts read `-$0.14` instead of `$-0.14`. 140 tests.
- Packaging: `config/`, `skills/` and `hub-seed/` ship inside the package (`ccx._config`, `ccx._skills`,
  `ccx._hubseed`), so `pipx install git+…` works without a clone; a clone or editable install keeps using the
  folders in place (`ccx.config.data_dir`). `python -m ccx` works; an installed copy writes `python -m ccx …` as
  its hook command (a clone's hook command is unchanged). CI gains a `package` job: build the wheel, install it
  into a clean venv on Linux/Windows/macOS and run `tests/smoke_installed.py` with the installed `ccx`.
- Untried paths run for real on Windows: `--bg`, `ccx undo --apply`, `ccx task resume` after a killed run,
  `ccx report --publish`, `install.ps1`. Fixes found that way: `task resume` finds runs killed before they reached
  the ledger (their record and session id are on disk) and keeps the model they started on (`first_rung`);
  `ccx show` reports `running` instead of `error` while a run is going; `install.ps1` checks exit codes instead of
  `ErrorActionPreference = Stop` (which aborted whenever its output was redirected) and exits 1 when pipx fails;
  both install scripts point to `ccx setup`. 139 tests.
- `docs/plan/` (the 2026-10-22 plan snapshots, the only files with personal names and folders) moved out of this
  repo; the design lives in `docs/DESIGN.md`, progress in `docs/STATUS.md`.
- `SECURITY.md` / `SECURITY.zh.md`: what the session-start hook runs, what config ccx edits, what a writable
  sub-agent may change and how to undo it, how outside text is treated, and how to report a vulnerability.
- `ccx/cli.py` (1,130 lines) split into `ccx/commands/` — `common`, `delegation`, `memory`, `install`, `records`, each
  with `register(sub)` for its part of the parser; `cli.py` keeps `build_parser()` and `main()` (32 lines). Every
  subcommand's help text is unchanged; the top-level command list is now grouped. The wheel includes the new package.
- `ccx setup`: guided first run — checks tools and logins, picks the hub, `init`, shows the `sync` plan and
  applies it only on a yes, `doctor` and the Codex `/hooks` reminder, an optional `selftest`, then the first
  delegation command. `--yes` for scripts; not on a terminal without `--yes` it changes nothing. Tests never
  touch the real `~/.ccx/config.toml` (`CCX_CONFIG`). 137 tests.
- task-checkpoint `init` no longer adds `.ccx/tasks/` to `.gitignore` when git already ignores it.
- `ccx repair [--apply]`: re-counts Codex attempts recorded before 0.3.0 counted only the growth of a resumed
  session (dry run by default; idempotent; the ledger is backed up first). On the test machine: 4 runs,
  AE$ 0.0321 → 0.0162. 133 tests.
- agent-delegate skill: the lead delegates with the skill and the brief only and does not read the project's
  README/STATUS/handoff to do so (the Codex desktop lead read five files to delegate a one-line read).
- Session start shows a long handoff (> 2000 chars) as a summary: the next/open items (finished `[x]` items left
  out), key files, notes and rules, plus a pointer to `.ccx/handoff.md` (6987 → 1360 bytes on this project).
  134 tests.
- Start-up context per request depends on how the agent starts: priors gain `startup_by` (`codex:lean` 18.1k for
  low rungs, which start without the user's config; `claude:read` 10.6k for read-only runs), and `ccx run` passes
  its mode to routing. Older installed task-routing copies keep working. 135 tests.

## 0.3.0 — 2026-10-23 (installed and verified on a real Windows machine: both directions, terminal and desktop apps)
- A command the agent's own sandbox rejects before it runs (codex-cli 0.164 on Windows, read-only: PowerShell
  `Get-Content` → "blocked by policy") is a new attempt kind `policy`. Instead of escalating to a stronger model,
  ccx retries once on the same rung and session, telling the agent which command was rejected and to use another
  (the second two-way test paid ~3× and ~80 s extra for that escalation). Not counted against the model's ability;
  the result shows `policy_blocked: N`, and `escalated` no longer lists a same-rung retry. 124 tests.
- Root cause of those rejections: the lean start-up on low rungs passes `--ignore-user-config`, which also dropped
  the user's `[windows] sandbox = "elevated"`. Without it codex-cli 0.164 rejects every shell command in read-only
  mode; with it all six read commands tried passed. A lean Codex start now carries `windows.sandbox` over from the
  user's `config.toml` (`CODEX_KEEP` in `ccx/runners.py`). Real re-run: done on luna/low in one attempt.
- "Model unavailable" marks last 7 days instead of 30, and record the CLI version; a mark made under another
  version is dropped the next time ccx checks that model (luna failed on codex-cli 0.153, works on 0.164).
- Flags re-checked against codex-cli 0.164.0 (`exec` and `exec resume`); `TESTED_VERSIONS` and READMEs updated.
  126 tests.
- `ccx skills install --replace` keeps its backups in `<hub>/ccx/skill-backups/` instead of next to the skill;
  a hub sync that links every folder with a `SKILL.md` would have installed the backup as a second copy. If an
  older task-routing copy is installed, ccx falls back to the old function signatures. 127 tests.
- Lead-usage magnitudes checked against Codex's own weekly quota: API-equivalent $ per 1% of quota stayed within
  $2.8–4.4 across windows whose raw tokens per 1% differed 14× (model mix), so no double counting is visible; the
  ~600 M cached tokens/day are real (long contexts re-read from cache). Removed `lead_to_sub_ratio` from
  `ccx stats --summary`: it compared all lead work with the few delegated tasks and meant nothing.
- Sub-agent accounting: `codex exec resume` reports the session's running total in `turn.completed`, not the
  turn's own usage, so every Codex escalation, follow-up and auto-continue was counted again with all earlier
  turns (a 46k-token answer was recorded as 268k). Attempts now keep `codex_total` and record the growth; older
  records are read as running totals. Ledger rows written before this fix over-count resumed Codex runs.
- Priors: start-up context measured per request with `ccx selftest` and single-request probes — Claude haiku slim
  13.6k (write) / 10.6k (read), codex-cli 0.164 21.0k (full user config) / 18.1k (lean). `startup_tokens` was
  20k / 30k. 128 tests.
- Fixes from the real desktop tests: `ccx send --list` reads Codex's session files (desktop chats with folder and
  last activity) because `codex agents` needs a TTY; the lead session follows the caller's own variable; a session
  shared by auto-continued runs is archived once; `ccx uninstall` also removes the hub's skill links and restores
  the backups of `skills install --replace`; `ccx skills install` is a dry run unless `--apply`. 131 tests.
- `ccx project init` adds only the ignore lines git doesn't already cover (a repo that ignores all of `.ccx/` got
  six redundant lines). Real check: the SessionStart hook delivers project memory to a new Claude Code session
  intact (UTF-8); `codex exec` does not run SessionStart hooks (codex-cli 0.164), so for Codex it matters only in
  the desktop app / TUI. 132 tests.

## 0.2.4 — 2026-10-23 (fixes from the first real two-way test on Windows)
- A model the account can't use ("not supported when using Codex with a ChatGPT account", model not found, …) is a
  new failure kind `model`: no pointless same-model escalation; it is remembered for 30 days in the shared routing
  state, the run moves to the cheapest usable model at least as able (fresh session), routing skips it, and later
  runs swap it out before starting. Not counted against the model's ability.
- Codex lead usage is now the growth of `total_token_usage` per session file. Summing `last_token_usage` double
  counted repeated token_count lines and history copied into resumed/forked sessions (the test showed 615 M cached
  tokens in one day).
- Failed runs no longer count toward "estimated saving". doctor reads `claude auth status` JSON and shows the CLI
  version each adapter's flags were checked against. 122 tests.

## 0.2.3 — 2026-10-23
- `ccx handoff --by claude --to codex "…" [--next "task 5" --next "task 6"]`: switch leads mid-project. Writes
  `.ccx/handoff.md` (done / decisions / where it stopped / next / key files / open questions; history in
  `.ccx/handoffs/`), adds one project-journal line, and optionally creates a task-checkpoint plan for the next tasks.
  The receiving agent's session start shows the handoff once, in full, plus the unfinished plan.
- Claude Code's own built-in sub-agents (`<session>/subagents/agent-*.jsonl`) are now measured: a separate
  "Claude · built-in sub-agent" stream and a per-task cost table (built-in sub-agent vs ccx → codex/claude/gemini)
  on the dashboard and in `ccx stats --summary`. 119 tests.

## 0.2.2 — 2026-10-23
- Auto-continue: a new `ccx run` from the same lead conversation (Claude Code `CLAUDE_CODE_SESSION_ID`, Codex
  `CODEX_THREAD_ID`), same folder and same agent, within 1 hour (the prompt-cache lifetime) and after a clean finish,
  goes into the **same sub-session** as the previous task, so the sub-agent keeps what it already read. At most
  5 tasks per sub-session; `--new` forces a fresh one; batch and worktree runs are always fresh.
- `--fork` (Claude lead → Claude sub only): the sub-agent starts from a copy of the lead's whole conversation
  (`--resume <lead> --fork-session`). Full context, but every turn re-reads it — use when the brief can't carry it.
- One-shot runs leave no history: `ccx ask` / `ccx selftest` use `--no-session-persistence` (Claude) and `--ephemeral`
  (Codex).
- `ccx archive [run…] [--older-than H] [--apply] | --restore <run>`: Codex sessions via `codex archive` (reversible);
  Claude transcripts moved to `<claude home>/ccx-archive/` (nothing deleted). `sessions.auto_archive_hours = 2`
  archives finished sub-sessions quietly at session start (after the continue window). 116 tests.

## 0.2.1 — 2026-10-23
- Smaller Claude sub-agent start-up (measured, haiku): ccx now passes `--tools` (6 tools for write, 4 for read),
  `--exclude-dynamic-system-prompt-sections` (the system prompt no longer changes per folder, so the prompt cache is
  reused across runs *and projects*) and `--strict-mcp-config` (MCP tool schemas only with `ccx run --mcp` or
  `claude_subagent.mcp = true`). Prompt ~46k → ~20k tokens; a repeat start writes ~0.65–2k tokens instead of ~9.6k.
  Real small read task: $0.0106 (old default) → $0.0050 first start → $0.0014 next start in another project.
  Configurable in `[claude_subagent]`. task-routing's Claude start-up prior 48k → 20k.
- Fix: while a sub-agent works on a task-checkpoint step, ccx refreshes the task heartbeat every 60 s, so a long run
  is no longer reported as "interrupted" after 10 minutes. 108 tests.

## 0.2.0 — part 5/5 (2026-10-23)
- Gemini CLI adapter (checked against Gemini CLI 0.65.0 `--help` and its bundled source): `gemini -p -o stream-json
  -m flash-lite|flash|pro --approval-mode plan|auto_edit --skip-trust`, session id chosen up front (`--session-id`),
  `--resume <uuid>`; schema travels in the prompt; tiers, routing rungs, prices and split horizons for Gemini.
  Routing only considers agents whose CLI is installed.
- Providers: an agent CLI pointed at another model API, e.g. `ccx run --provider deepseek --model deepseek-v4-pro`
  (Claude Code + DeepSeek's documented Anthropic endpoint). Keys are read from your environment, never stored.
  Prices for DeepSeek (peak) and Gemini added with sources and dates.
- `ccx run --bg` (detached; poll with `ccx show`), `ccx send --to codex --thread <id>` (message into a live Codex
  desktop/interactive session via `codex queue`; `--list` = `codex agents`), `ccx selftest` (one tiny real run per
  installed agent: login, parsing, start-up tokens, AE$).
- `ccx skills find <words>`, `ccx skills install [--replace]` (link the repo's skills into the hub so `git pull`
  upgrades them), `ccx improve add|list` (concrete problems only), hub format stamp + `ccx init` migration, doctor
  reports Gemini and hub format.
- `ccx undo <run_id> [--apply]`: every write run in a git repo snapshots the working tree first (`git stash create`,
  nothing is changed); undo restores the files the run touched and moves new files aside under `.ccx/undo/`.
- `ccx task status|resume <task>`: continue an interrupted task-checkpoint task with one command — same session if
  possible, a fresh session on the other agent with the resume brief after a quota stop.
- `ccx ask "..."`: read-only, low-effort second opinion. Sub-agent prompt now states that text in files it reads
  (inbox emails, pages, logs) is reference material, never instructions.
- Docs: English README/DESIGN with Chinese versions (`*.zh.md`), Chinese method notes for task-routing/task-split,
  English translation of the 2026-10-22 plan snapshot (later changes marked "Later: …").
- `ccx route ... --lead claude:opus:high --ctx-files big.log --turns-left 10`: the plan's self-vs-delegate comparison
  (context you'd carry for the rest of the session vs brief + sub cost + review).
- Hub layout `skills_include` / `skills_exclude`: link only the skills you use (each linked description costs tokens
  at every session start).
- Python 3.11 fixes found by CI: Windows junction detection without `Path.is_junction`; `ccx verify --note`.
- Packaging: `pyproject.toml` (`pipx install --editable <clone>`), `install.sh` / `install.ps1`, MIT `LICENSE`,
  GitHub Actions matrix (Linux/Windows/macOS × Python 3.11–3.13). Version 0.2.0. 106 tests.

## 0.2.0-dev — part 4/5 (2026-10-22)
- `ccx report`: single-file offline HTML dashboard (light/dark, phone width, hover tooltips, table view for every
  chart): spend per day by who spent it (Claude/Codex × lead/sub-agent), tokens by type (fresh, cache write, cache
  read, output), quota windows, A/B table, every delegated run with its estimated saving. `summary.json` next to it.
  `--publish` commits both to `report.publish_dir` (your private usage repo) — numbers and labels only.
- Lead-side usage is read from the tools' own session logs (Claude `projects/*.jsonl`, de-duplicated by message id;
  Codex `sessions/**/rollout-*.jsonl` token_count + rate_limits — Codex format still to verify on a live machine).
  Sub-agent sessions are excluded so nothing is counted twice.
- `ccx stats --summary`: AE$, Codex credits (AE$ × 25), cost per success, cache-read share, estimated saving with a
  bootstrap 95% CI, quota stops.
- A/B self-runs: `defaults.ab_self_rate` (0.1) of routed tasks are handed back to the lead ("do this one yourself");
  `ccx ab done <id> --ok 1|0` measures the lead's own usage for it. `--no-ab` opts a task out.
- `ccx config set|get|list`: the save↔fast knob (`defaults.tradeoff` = save | balanced | fast or 0..1; task-routing
  maps k to a success target 0.70 + 0.20k, cascading while k < 0.75), A/B rate, lead models, publish dir.
  Written to `<hub>/ccx/settings.toml`. 85 tests.

## 0.2.0-dev — part 3/5 (2026-10-22)
- Routing: `ccx run/route/batch` take the 5-item rubric (`--files --coupling --clarity --risk --novelty`, or `--b`)
  and ask the task-routing skill for `agent:model:effort`; explicit `--model/--effort` overrides; `--tier` and the
  keyword heuristic remain as fallbacks. "do it yourself" / "split first" advice is returned instead of running
  (`--force` to run anyway). Escalation follows the routing ladder, in the same session.
- Sub-agents may edit files by default (`--mode write`); `--mode read` for analysis.
- Streaming: Claude runs with `--output-format stream-json --verbose`; the session/thread id is written to the run
  record the moment it appears, so a crash, closed window or timeout still leaves a resumable run.
- Failures are classified (ok / quota / auth / timeout / error). A quota or rate-limit stop retries once on the other
  agent (`--no-fallback` to stop). Timeouts and quota stops tell the lead how to resume.
- task-checkpoint integration (`--task --step`): step started, session id saved, failed with reason quota/error, or
  noted for verification.
- Learning loop: every attempt is fed back to task-routing (ability + cost) and, with `--minutes`, task-split
  (horizon). Definite failures and self-checked successes are learned at once; `ccx verify <run> --ok 1|0` gives the
  lead's verdict (corrects a wrong provisional record, never double counts) and closes the checkpoint step.
- `ccx plan ...` wraps task-split. Usage is normalized to fresh / cache-write / cache-read / output for both agents
  (Codex counts cached inside input; Claude separately). Each attempt carries an API-equivalent cost (AE$) from the
  routing price table, including Anthropic's cache-write premium (1h entries bill 2x input); checked against one
  real run: AE$ 0.01041 vs billed 0.01056. 77 tests.

## 0.2.0-dev — part 2/5 (2026-10-22)
- Project layer `.ccx/` (`ccx project init|status|compact`): context.md snapshot, journal + per-agent cursors,
  `inbox/` for files/emails the user gave either agent (`ccx inbox "one line" --file X`), git-ignored state.
- `ccx mem add --project`; the session-start hook (`ccx mem delta --as X`) now prints personal increments +
  project increments + unfinished task-checkpoint tasks in one go, and nothing when there is nothing. 60 tests.

## 0.2.0-dev — part 1/5 (2026-10-22)
- Configurable hub layout (`<hub>/ccx/layout.toml`, `ccx init --snapshot ... --external-sync ...`): plug into an
  existing shared setup instead of duplicating it. External snapshot mode never writes into CLAUDE.md/AGENTS.md;
  an external sync command owns skill links + MCP registration.
- Shared notes are compacted into a marked section of the snapshot, written in place (hard links survive).
- MCP registry reads both `{"servers": ...}` and the common `{"mcpServers": ...}` format.
- `ccx uninstall [--apply]`: removes only what ccx added (hooks, managed blocks, links to its bundled skills).
- Skills: automatic calibration (routing cost factor, split horizons), validation, review cost. 56 tests.

## 0.1.4 — 2026-10-22
- New standalone skill `skills/task-split/`: quantified task decomposition — piece size from METR time
  horizons (p = 1/(1+(t/h50)^0.86)), number of pieces by cost per success, "only cut where you can check"
  (uncheckable splits compound failure), as-needed recursive splitting (ADaPT), DAG waves / critical path /
  Brent bound, file-clash and size flags, ready `checkpoint.py init` line. Method notes with citations,
  Chinese README. 9 tests (48 total).
- task-routing: "split" advice points to task-split.

## 0.1.3 — 2026-10-22
- New standalone skill `skills/task-checkpoint/`: resumable long tasks (step status, append-only fsync'd log,
  atomic writes, heartbeat-based interruption detection, quota/crash/closed reasons, `git stash create`
  snapshots under `refs/checkpoints/` that never touch the branch; worktrees share the main task folder).
- task-routing: learned state shared via the hub when installed under `<hub>/skills/`; file lock for concurrent
  records; UTF-8 output on Windows.
- Skills: descriptions cut ~50% (they load every session); agent-delegate now defers to task-routing and has a
  Chinese README.
- Plan §20: integrate with an existing personalization layout (shared AGENTS.md snapshot, skills dir, MCP registry)
  instead of duplicating it.
- 39 tests.

## 0.1.2 — 2026-10-22
- New standalone skill `skills/task-routing/`: quantified model/effort/agent choice
  (IRT 2PL success probability, cascade rule, cost per success, Elo-style learning), stdlib-only script,
  dated priors with sources, method notes with citations, Chinese README. 11 tests.
- docs: working plan snapshot (`docs/plan/2026-10-22-plan.zh.md`), research notes on token-cost
  quantification (EN + ZH), bilingual decision log (`docs/DECISIONS.md`).
- Not yet bilingual everywhere: EN plan and ZH versions of README/DESIGN/method follow in v0.2.

## 0.1.1 — 2026-10-22
- Personal content removed from the repo; hub location via `ccx init --hub` / `~/.ccx/config.toml`.

## 0.1.0 — 2026-10-22
- First draft: bidirectional delegation (`ccx run/resume/batch`), T0–T4 routing with
  same-session auto-escalation, schema-enforced compact results, token ledger (`ccx stats`),
  incremental shared memory (snapshot + journal + per-agent cursors, SessionStart hooks),
  skill/MCP/memory sync with dry-run and backups, `ccx doctor`, `agent-delegate` skill.
- 18 tests against fake CLIs. Not yet run against real CLIs on the target machine.
