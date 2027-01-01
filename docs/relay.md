# Experimental quota relay (not recommended)

[中文](relay.zh.md)

**Use `ccx run --carry-on` instead**, e.g. `ccx run --carry-on claude --to codex` ([features](features.md)).
It does not matter why the session stopped, no goal is registered beforehand and nothing is turned on. Before you change
over:

- It is experimental too. It went on once each with a real Claude Code and a real Antigravity session whose process was
  ended on purpose, not at a real quota limit; for Codex so far only fake CLIs and a `--dry-run` on a real old session.
- It starts a run of the other agent, not a new lead conversation.
- It reads the old conversation. What you asked for there (secrets masked) and a page on how far it got (plan, last words,
  files changed, last commands) go to the agent that takes over. The relay takes no text from the conversation: it hands over
  the goal, progress and next step registered for it (for a Codex run that ccx started, the task it was given), the git
  status with file names and the branches, and reads the session file only to count tokens.
- A session that wrote no ending (its window was closed, its process killed), waits for your answer, or began something in
  the background that was not seen to end, or whose state cannot be told, needs `--old-stopped`, once you have made sure
  that it stopped. When ccx cannot tell which conversation or folder it was, it starts nothing and says what to give.

The relay stays off by default and is to be removed.

## Three steps

You need a Git workspace and Claude Code or Codex. Relay is **off by default** and **experimental** (details below).

1. **Turn it on**, once:

   ```text
   ccx config set relay.enabled true
   ccx sync --only hooks --apply
   ```

2. **When Claude Code stops on a usage limit, do one thing: stop the old session** (and its native auto-resume wait). Nothing to type: the hook has already saved a handoff packet and a note, `.ccx/relay/<id>.notification.json`, which holds the packet id and a command skeleton for step 3 (you fill in `--budget-seconds`, and add `--launch` to actually start). If the hook ran outside a Git repository (or the Git lookup timed out), the note carries `packet_path` instead of a command, and `continue` must be run from inside a Git repository. A later manual capture of a session whose newest packet is "may just be a rate limit" keeps that guard until a confirmed quota packet exists or `--force-unconfirmed` is given. If that note says "may just be a rate limit", you can wait instead; to launch anyway, step 3 also needs `--force-unconfirmed`. A packet without a goal cannot be continued (the `agent-delegate` skill normally records the goal for you): run `ccx relay capture --session-id SESSION_ID --goal "what to finish"` yourself, which saves a **new** packet, and use its id in step 3.

3. **Continue in the other tool**, with the packet id from the note:

   ```text
   ccx relay continue PACKET_ID --to codex --budget-seconds 300 --old-stopped --launch
   ```

   Leave out `--launch` first to only preview the prompt, with no model started. `--old-stopped` says you did step 2; it is only your statement, ccx cannot verify it. Codex → Claude uses `--to claude`, but only for a Codex session that ccx itself started (`ccx run --to codex`); a Codex session you opened yourself is not covered.

A fresh session of the other tool also prints one start-up line about an unfinished packet and this command (#523); it never continues on its own.

A runnable, honestly labelled **manual-trigger** walkthrough (real Claude↔Codex run, not a natural quota event): [relay-demo.md](relay-demo.md).

## Details

Everything below is the full reference. Nothing in it was dropped by the three-step rewrite; it was only moved.

Evidence: **engineering check**, fake CLIs and captured Claude event replay only.
Default: `[relay] enabled = false`. Existing delegation verdicts, JSON fields, commands and exit codes are unchanged.
This feature captures a handoff and explicitly starts a new lead at another vendor; it does not take over an open terminal or desktop conversation.

### Capture and continue

Run in the Git workspace (replace `SESSION_ID` with the source session id):

```text
ccx config set relay.enabled true
ccx sync --only hooks --apply
ccx relay capture --session-id SESSION_ID --goal "Finish the parser" --progress "Parser partly implemented" --next-step "Review diff and run parser tests"
```

`capture` stores session-scoped context for a later hook. Refresh it at useful milestones; it does not extract goals or progress from private transcripts.
With `relay.enabled=true`, the `agent-delegate` skill tells the lead to run `capture` itself at the start of work and at each milestone (#521), using its own session id (`CLAUDE_CODE_SESSION_ID`; the hook finds context by the event's `session_id`), so the hook's packet has a goal without the person typing it; the skill does nothing while relay is off, and still reads no private transcript.
The Claude `StopFailure` hook has matcher `rate_limit` and invokes `ccx relay capture --hook`.
It saves an atomic packet and a `.notification.json` file under the workspace's `.ccx/relay/`.
Packets include `captured_at` (UTC ISO 8601, fixed form `YYYY-MM-DDTHH:MM:SSZ`, the time capture started, before the Git snapshot is taken; packets saved before this field exists simply lack it and still load). Its meaning depends on who captured: for a `StopFailure` hook it approximates the quota event time (off by a few seconds); for a manual `ccx relay capture` it is when the person ran the command; when a continuing lead hits a limit and saves another handoff it is after that lead ended. To judge a time limit such as "continued within N hours of the event", separate packets by `source` / `quota_signal.source` first. A hook-written packet also carries `by_hook: true`. When the same session's `StopFailure` hook fires again within 30 minutes and the old packet has not been used by `continue` (no `.launch-lock`, no `.continue-*.json`), the hook updates that packet and its notification instead of writing new ones, and the packet gets `repeats` (how many triggers it stands for, absent on a packet that was triggered once), `first_captured_at` (the first trigger) and `last_seen_at` (the latest trigger). `captured_at` always is the time of the `git` snapshot beside it: a later trigger with a complete snapshot at the same HEAD replaces both together, one whose snapshot failed or is incomplete moves only `repeats` and `last_seen_at`. A confirmed quota stop is never lowered to an unconfirmed rate limit by a later trigger. Manual captures and packets without `by_hook` are never merged into. So a packet's file time and `captured_at` no longer tell when the first trigger happened; read `first_captured_at` and `last_seen_at`.

When a hook trigger updates a packet in place, the 30 minutes run from the latest trigger (`last_seen_at`, else `captured_at`), not from the first. A new packet is written instead when: the old packet's snapshot is incomplete and the new one is too; the new capture brings a quota confirmation the old packet lacks, or text (goal/progress/next step) it has no content for, while its snapshot is incomplete; the HEAD differs; the folder lock cannot be taken within 2 seconds; or the old packet cannot be written (the hook's replace retries share about 1.5 seconds). `continue --launch` re-reads the packet once it has claimed it and refuses to start when a hook changed it since `continue` read it (a change of only `repeats`, `last_seen_at` or `first_captured_at` does not count); run `continue` again.
A packet also holds the explicit goal, progress, next step, source session, Git HEAD, bounded staged/unstaged diffstats, the uncommitted file list and the continuation command. Full diff hunks are never stored. The packet's `git` also records the current `branch` (`(detached HEAD)` when detached; the key is left out if the lookup failed, and packets from before it was added lack it). `relay continue` prints `branch_at_capture`, `branch_now` and `branch_changed` (`true` / `false` / `"Unknown"` when either side has no branch) and names both branches in the new lead's prompt; a different branch is reported, never a reason to refuse (#1133).
Missing context is `Unknown`; a missing goal blocks continuation. Untracked files are listed, not copied. No private transcript is read.
Capture installs a local `.ccx/relay/.gitignore` to keep packets out of Git. If the rest of `.ccx/` is not ignored by the repository, capture also warns once per workspace (manual capture: stderr and `warning` in the notice; hook: `warning` in the notice only, so the one-time marker is kept for a manual capture). The files would otherwise risk being committed and take slots in the packet's uncommitted-file list. The fix is up to you: add `.ccx/` to the project's `.gitignore`, or to the file `git rev-parse --git-path info/exclude` points to. ccx never edits either file and stays silent outside a Git repository, and runs started by ccx itself (`capture_from_run`) do not warn, on purpose (#681). Known: with only `.ccx/relay/` present the warning is still shown. File lists are capped at 200 entries (512 characters each), diffstats and context summaries at 4,096 characters each. Dirty-file fingerprints read the bytes of at most 200 paths / 8 MiB within the snapshot deadline and store only SHA256. Private paths (`.ccx`, `.codex`, `.claude`), outside symlinks and files past the 200th are skipped: none of them is opened. Private paths hash the name only, so adding or removing one is seen but editing its contents is not (tool state such as journals changes during a run); outside symlinks and files past the 200th also hash `lstat` size and mtime (and, for a link, its own target string, read from the link without opening the target; a Windows directory junction counts as a link too, and an in-repo junction is likewise hashed by its target string only, never walked into), so editing or re-pointing them is seen too. The fingerprint stays usable instead of becoming Unknown (#647). Hook capture keeps two seconds per Git command and six seconds for its snapshot. Manual capture/continue default to 30 seconds per Git command and 120 seconds per snapshot; `--git-timeout-seconds 60` raises these to 60/240 seconds. This setting also applies when a continuing lead saves another handoff. It does not change the model's wall-time budget or any configuration key. A timeout saves a minimal packet with an Unknown snapshot, reason and retry hint before notification. Unknown Git snapshots block continuation: inspect `git status`, recapture manually with a longer timeout, then continue with that timeout. Sub-agent hooks (`CCX_DEPTH > 0` or `CCX_ROLE=subagent`) are silent no-ops.

Stop the old session, its child tasks and its quota auto-resume wait first. Then use the packet id printed by capture:

```text
ccx relay continue PACKET_ID --to codex --budget-seconds 300 --old-stopped
ccx relay continue PACKET_ID --to codex --budget-seconds 300 --old-stopped --launch
```

Those stop instructions apply to confirmed quota handoffs (`state=quota_stopped`).
A bare StopFailure `rate_limit` instead saves `state=rate_limit_unconfirmed` and
notifies “可能只是限速，可以等一下或手动接续”, without recommending that the old session stop.
Inspect such a packet with `relay continue ... --to codex --budget-seconds 300`;
preparation needs neither force nor a stop attestation. Actual launch requires
explicit `--force-unconfirmed --old-stopped --launch`. Force does not bypass the
workspace lock, live-writer checks, Git reconciliation or budget. Old StopFailure
and rate_limit_event packets without `usage_confirmed=true` also require force.

**What the new lead's process gets (#910).** The same cleanup as a native sub-agent of the target CLI (`ccx/childenv.py`): its own vendor's login, not the other vendors' variables on the fixed list; `security.env_pass` passes a listed variable on. `--to claude` when the caller's `ANTHROPIC_BASE_URL` is a configured provider's is stricter, the same as for a Claude sub-agent under a provider lead: every variable on the list (all Claude and OpenAI logins and addresses, `CLAUDE_CODE_OAUTH_TOKEN` included, Gemini and provider keys) and every other variable whose name ends in `_API_KEY`, `_AUTH_TOKEN` or `_BASE_URL` is removed, so Claude goes to Anthropic; there `security.env_pass` gives back only names that are not a Claude or OpenAI login or address. If your only Claude login is the `CLAUDE_CODE_OAUTH_TOKEN` variable, the new lead then has none: sign in with Claude Code itself first (`/login`), or run `relay continue` from a shell where `ANTHROPIC_BASE_URL` and the provider's key are unset (neither way has been verified on a real Claude). `security.env_scrub = false` restores the old inheritance. The old lead's Claude Code inbox variables are never handed over. The launch record names the rule (`env_rule`) and the variables withheld (`env_withheld`, names only). The new lead's own tools and sub-agents start from this environment, so one that needs a withheld variable needs it in `env_pass`.

The first command prepares a prompt and argv without launching a model. `--launch` explicitly starts supervised `codex exec --json --sandbox workspace-write` (with the arguments of `codex_subagent.write_reach`: no network and no other folders by default, and a note when your `config.toml` opens more) or `claude -p --output-format stream-json --verbose --permission-mode acceptEdits --permission-prompts none` in the same workspace. Claude's native file-edit permission mode is not an OS sandbox equivalent to Codex's sandbox; other tools can still be denied. No permission bypass is enabled. A zero exit without observable workspace changes reports `no_changes`, not success; verification remains `not-run` unless the person gave an explicit `--check` (below). Each `<packet>.continue-*.json` launch record carries `started_at` (same UTC format; later than the workspace-lock claim and earlier than the child process start; absent in older records) and, once the record reaches a final state (including supervisor interrupted / wall-time budget), `ended_at` (same format; absent while the continuation is still running and in records written before #483, where readers fall back to the file modification time).
If relay's own post-processing after the child exits (quota-signal parsing, handoff capture, workspace snapshot) raises, the record is finalized as `state=postprocess_error` with a short `error` and `ended_at` (the child's `exit_code` is kept) and the exception is re-raised, so the record never stays `running`; whether the work finished is then Unknown and the daily quota page judges it `unknown`, not failure (#487).
A zero child exit with Unknown change detection instead reports `changes_unknown`,
asks the person to inspect `git status`, and makes the ccx command exit 2. The saved
`exit_code` still describes the child, so it can remain zero in that record.

Exit codes of `ccx relay continue`:

| Outcome | Exit code |
|---|---|
| Packet prepared (no `--launch`) | `0` |
| Launched child ended in state `exited`, child exit code zero, no check failed | `0` |
| Failing or broken `--check`, `no_changes`, `changes_unknown`, `quota_stopped`, `rate_limit_unconfirmed`, `interrupted` (supervisor stopped, wall-time budget), `check_interrupted`, `postprocess_error`, `main_moved` (commits were pushed from this repository to the remote's main branch meanwhile), or a non-zero child exit | `2` |

A passing check does not turn any of the `2` outcomes into `0`. A usage error (bad argument, missing consent such as `--old-stopped`, no `relay.enabled`) is an error exit from the CLI before anything starts.
Claude Code **2.1.316 --help** was rechecked on 2026-11-05: `--permission-prompts none`
denies anything that would prompt, even with `acceptEdits`. Without an explicit `--check` packets have no
trusted check command, and with one relay still adds no `--allowedTools` grants. Its Claude
prompt explains native edit permission, possible Bash/PowerShell/test denial, and
requires exact blocked commands plus `not-run` tests if checks cannot execute.
The budget is a required positive, finite **wall-time limit in seconds**, not a dollar ceiling. Dollar accounting/caps for this new-lead path are **Unknown / not implemented**; token usage is recorded (next paragraph, #524). Native CLI child-task spending is not bounded separately.

**Usage ledger (#524).** When a `--launch` child ends, ccx appends two `relay_usage` rows to the hub ledger (skipped by run aggregators): `side: new` for the new lead, `side: old` for the old one. The new lead's row holds the usage the CLI itself printed on stdout (Claude `result` event, Codex `turn.completed`), normalized like a sub-agent run's. The old lead's row is read from its own session files, only when the packet names its session id (a 7-day window up to the capture; a longer session is cut off, so the row carries `window_days` and is a lower bound). Anything not readable is `usage: "Unknown"` with a `reason`: nothing is estimated, and a failed write only shows as `usage_ledger: failed: …` in the record. `ccx report` lists both sides per agent (`relay` in `summary.json`, a card in the dashboard); a packet launched twice counts once per side (the last row); they are not added to the totals, because the leads' turns are already counted from the CLIs' session files.
Before either preparation or launch, ccx checks staged/unstaged diffstats, HEAD and current status. A changed HEAD requires manual reconciliation and a fresh packet. A changed dirty workspace is reported to the new lead for inspection, never reset.
The new lead is told to inspect partial work and run relevant checks before editing. This instruction is not proof the model obeys it; `verification` stays `not-run` unless an explicit `--check` was run by ccx.
The supervisor records argv, prompt, PID, exit code and stdout/stderr logs locally; budget expiry stops the child process tree and retains partial files.
An explicit quota refusal in the new lead's output also saves a fresh handoff and notification, even with exit code zero; it never launches another vendor automatically.
An exclusive durable packet claim prevents duplicate launch, while a workspace-wide lock prevents different packets launching together. Locks record PID/time; stale locks require manual orphan-process reconciliation. Failure to spawn releases both claims. Before launch ccx checks known live run PIDs in the same Git workspace (including subdirectories), and takes the same hold on the folder as `ccx run --carry-on`: it does not start while one of those is at work, or where the folder cannot be locked. Native processes without ccx records and native auto-resume remain Unknown: `--old-stopped` is still a required user attestation, not proof that all writers stopped. Killing the supervisor externally may leave its CLI alive; there is no watchdog or automatic recovery.

### A new session is told about an unfinished packet (#523)

With `relay.enabled = true`, the session-start hook that already runs `ccx mem delta` (Claude Code and Codex) adds one
plain-text line when this workspace holds a packet that came from the *other* tool, is in state `quota_stopped` or
`rate_limit_unconfirmed`, and has no `<packet>.continue-*.json` record yet: the packet id, the one-line
goal, and the `ccx relay continue ...` command, with the reminder to make sure the old session is stopped and to ask the
person first. Two kinds of packet are not offered (#646): a manual `ccx relay capture` milestone
(`quota_signal.source=manual`; it is not a stop, so continue it explicitly with `ccx relay continue <id>`), and an older
packet of a `source_session` whose newer packet already has a continue record (treated as handled; packets without a real
session id, or without `captured_at`, are never matched this way). It only looks: it never continues or launches anything, so the old-session-stopped attestation and the
person's yes stay as they were. With relay off, no packet, or a packet from the same tool, the hook prints nothing extra.
Checked against the hooks docs on 2026-11-26 (Claude Code 2.1.316, codex-cli 0.164.0): plain stdout of a SessionStart
hook is added to the context in both tools (`hookSpecificOutput.additionalContext` is the JSON form; ccx keeps plain
text, as for its other start-up lines, and for Codex `hook_text` puts a plain first line before it so the output is not read as JSON).
Not recorded on a real Claude→Codex run yet (fake-CLI tests only).

### Explicit `--check`: verification by a command ccx runs itself (#522)

Default: no `--check`, nothing below happens, and `verification` stays `not-run` exactly as before. The feature is inside the same `relay.enabled` switch; there is no second switch.

```text
ccx relay capture --goal "Finish the parser" --check "python -m pytest -q tests/test_parser.py"
ccx relay continue PACKET_ID --to codex --budget-seconds 300 --old-stopped --launch --check "python -m pytest -q tests/test_parser.py"
```

* The only accepted source is a `--check` the person types, at capture (saved in the packet as `check` = `cmd`, `source` `capture-flag`, `sha256`) or at continue (`source` `continue-flag`; it replaces the packet's own and marks `overrides_packet`). A packet is data, not authorization: it sits in the workspace, which the new lead (and the old one) can write, and a hash or source label anyone can compute proves nothing. So a check stored in a packet is **shown but never run** unless the person also passes `--use-packet-check` (or types `--check` again) at continue; with `--use-packet-check`, a field with no known `source`, a `sha256` that does not match `cmd`, or a malformed value is **refused with a reason, at preparation and at launch, and nothing is run**. The check runs with your permissions outside the new lead's sandbox, on files the lead may have changed (a `conftest.py`, say), and its command line is told to the lead and written (first 200 characters) to the ledger: no secrets in it. The command stays in the session's saved context, so a later capture in that session carries it unless you give another.
* The model is never told to run it and gets no extra permission (no `--allowedTools` change). The prompt only says ccx will run it.
* After the child process has ended (the workspace lock is still held, so no other writer), ccx runs the command in the same workspace with the ordinary check runner (`workspace.run_check`: same shell rules, same tail), then writes `verification` = `pass` / `fail` / `broken` / `unconfirmed` and a `check_result` (exit code, seconds, output tail, `timed_out`) into the launch record, and one `relay_check` row into the ledger (`ccx` hub `ledger.jsonl`, skipped by run aggregators). `fail` includes a timeout (`check_result.timed_out`); `broken` means the command could not test anything (missing Bash, pytest usage error, could not start); `unconfirmed` means it ended well but ran no test, nothing in its output shows that one ran, or its report says that one failed ([when a check counts](check-counts.md)). Anything but `pass` makes `ccx relay continue` exit 2, whatever the child's own exit code was.
* `--check-timeout-seconds` (default 900) bounds the command (on Windows, a hung grandchild process of a `shell` command may outlive the timeout: known limit of the shared check runner, tracked separately). The check runs whatever the child's state was (exited, `no_changes`, budget stop), because it judges the workspace, not the child; it does not run when the supervisor itself was interrupted. Preparation without `--launch` shows the check and runs nothing.
* A quota-stopped child's next handoff packet carries the check that was actually run forward. While it runs the record says `state=checking`; an interrupt writes `check_interrupted`.

### Codex → Claude: only for Codex sessions ccx started (#525)

Checked on 2026-11-26 with codex-cli **0.164.0** (`codex --version`, `codex exec --help`; no model was run) against the
[Codex hooks reference](https://learn.chatgpt.com/docs/hooks): it documents `SessionStart`, `SessionEnd`, `SubagentStart/Stop`,
`PreToolUse`, `PermissionRequest`, `PostToolUse`, `PreModelRequest`, `PostModelRequest`, `PreCompact`, `PostCompact`,
`UserPromptSubmit`, `Stop` and `Interrupt`, and **nothing for usage limits** (no `StopFailure`, no quota or rate-limit event
or matcher). So a Codex session the person started in the app or the terminal gives ccx no signal: it is **not covered**,
and ccx installs no Codex quota hook.

What is covered: a Codex session **ccx itself launches** (`ccx run --to codex`, not DeepSeek on the Codex CLI, not one-shot `ask`/review runs). ccx reads its
`codex exec --json` events; when the run ends on a confirmed usage-limit refusal and no fallback took the task over (`ccx run` falls back to Claude by itself when it can, so in practice: `--no-fallback`, or no other agent available), it saves
a relay packet (`source: codex`, goal = the original task, else the brief, state `quota_stopped`) and a notification, and the result carries a
`relay` field with the `ccx relay continue PACKET --to claude ...` command. Off unless `relay.enabled`; only a confirmed
quota counts (not capacity, auth or an unconfirmed rate limit); it never launches Claude by itself, and a failure here
never fails the delegation. With `--worktree` the packet lives in that worktree's `.ccx/relay`: run the continue command there. A `ccx relay continue --launch` child that hits quota already saved its own next packet (above).

Real shape: the wording is **captured** (codex-cli 0.164.0 log, 2026-11-25: `You've hit your usage limit. Visit
https://chatgpt.com/settings/usage to purchase more credits or try again at <time>.`) and is recognised if it appears in an `error` or
`turn.failed` envelope (both envelopes in the tests are our own construction). The JSON envelope that `exec --json` wraps around it has **not** been captured (the docs name the `error` and
`turn.failed` events but no fields): **Unknown** until a real refusal is recorded; then the synthetic samples are replaced.

### Signals and native overlap

`ccx/quota_signals.py` prioritizes protocol evidence: rejected known usage windows and explicit `usage_limit_reached` or usage-limit wording in error envelopes. StopFailure and rejected rate_limit_event signals without that evidence remain `rate_limit_unconfirmed`; a reset time or requests-per-minute limit alone does not confirm exhausted quota. Authentication/transport/billing errors, normal usage readings and arbitrary tool/user/model prose do not count as quota. Existing delegation quota classification remains unchanged.
Claude fixtures in `tests/data/real_signals` are captured and redacted. **Codex quota samples are synthetic** except the refusal wording (captured, see above); the `exec --json` envelope is still Unknown.

Checked on 2026-11-05: `claude --version` / `claude --help` = **2.1.316**; `codex --version` / `codex exec --help` = **0.164.0**. No real model was invoked.

* [Claude hooks reference](https://code.claude.com/docs/en/hooks#stopfailure): StopFailure output and exit code cannot continue the turn. The implemented terminal bell uses the documented `terminalSequence` exception; it is ignored in `-p`/SDK sessions. The file notification remains available.
* [Claude settings reference](https://code.claude.com/docs/en/settings-reference#autocontinueatusagelimit): native `autoContinueAtUsageLimit` waits for the same account's reset and resumes automatically (default true, since 2.1.234). This overlaps with waiting/recovery, not cross-vendor handoff. ccx does not edit that setting. Stop the native wait before switching vendors to avoid two writers. Exact `quota_auto_resume_*` Notification matcher names were not found in the official pages fetched in this check: **Unknown**.
* [Codex non-interactive mode](https://learn.chatgpt.com/docs/non-interactive-mode): `codex exec --json` exposes events for a separately supervised session. The fetched [Codex hooks reference](https://learn.chatgpt.com/docs/hooks) did not establish an equivalent quota StopFailure hook: **Unknown**. No Codex quota hook is installed.

### One-minute desktop check (2026-11-05; pending user verification)

1. Enable relay and apply hook sync as above in a disposable Git project. The desktop Code tab does not support `/hooks`, so check registration in one of two ways: (a) run interactive `claude` in a terminal and type `/hooks`; or (b) read `hooks.StopFailure` in `~/.claude/settings.json` (ccx writes `~/.claude/settings.json`; on Windows that is `%USERPROFILE%\.claude\settings.json`; whether the desktop app reads the same file has not been verified separately). Either way, look for matcher `rate_limit` → `ccx relay capture --hook`. If a desktop session does not trigger the hook, reopen the session and try again.
2. If a normal session is already at its natural usage limit, submit one harmless prompt. Look for a new `.ccx/relay/*.notification.json` and its packet. Confirm the packet names the desktop session, HEAD and dirty files. If no limit is present, stop after checking hook visibility: real desktop event delivery remains **Unknown**; do not spend tokens to exhaust quota.
3. Stop the old session and its automatic resume. Use `relay continue ...` without `--launch` to inspect the prepared handoff in the other direction.

2026-11-10: a simulated StopFailure event fed to the hook command (stdin) wrote `.ccx/relay/*.notification.json` (state `rate_limit_unconfirmed`). Desktop hook execution on a real usage limit and notification visibility are still **Unknown**. This check can verify hook registration immediately; actual rate-limit delivery needs an already limited session and is not promised within one minute.

When a real quota event happens, record it with the [event log template and steps](quota-event-log.md); "the hook did not fire" is a normal outcome there (native auto-continue may have taken over).

To disable: `ccx config set relay.enabled false`, then `ccx sync --only hooks --apply`. A stale installed capture hook is also a silent no-op while disabled. Uninstall removes only ccx's relay handler and preserves other handlers.
