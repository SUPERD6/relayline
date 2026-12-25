# Manual-trigger relay demo

[中文](relay-demo.zh.md)

The relay is not recommended any more: use `ccx run --carry-on` ([relay](relay.md)).

> **This is a manual trigger, not a natural quota event.** Nobody hit a usage limit: the old side's handoff packet
> was saved by hand with `ccx relay capture`, and the new lead was started by hand with `ccx relay continue --launch`.
> It shows that the **handover path works end to end** (packet → new vendor → ccx's own check → receipt → two ledger
> rows). It does **not** show that a real usage-limit hook fires, and it does **not** count toward the "5 real events"
> of cell 10 in the [roadmap](ROADMAP.md). Real events go in the [quota event log](quota-event-log.md).

| | |
|---|---|
| Run date | 2026-11-29 (local time, UTC-5) |
| relayline | commit `ef08fcd9` (main at the time) |
| Claude Code | 2.1.316 |
| Codex CLI | codex-cli 0.172.0 |
| Direction 1 | Claude → Codex: **really run, success** (51 s from `--launch` to receipt) |
| Direction 2 | Codex → Claude: **really run, success** (20 s from `--launch` to receipt) |
| Cost | subscription quota only, one tiny task each; no API key, no login touched |

What "old side" means here: there was **no real old session**. We only recorded the source vendor (`--source`) in the
packet. So the old side's ledger row is `Unknown` ("old lead's session id is Unknown"), which is the honest answer.
With a real session, `--session-id` lets ccx read that session's usage from the CLI's own files.

## The task

A three-line Python project in a temporary folder. `calc.add` subtracts by mistake; `check_calc.py` fails until it
returns `a + b`. The old lead's unfinished state is one untracked note, `OLD_LEAD_NOTES.md`.

One command builds it and prints every command to type (standard library only, Windows / macOS / Linux):

```text
python scripts/demo/relay_manual_demo.py setup DEMO_DIR                  # Claude -> Codex
python scripts/demo/relay_manual_demo.py setup --source codex DEMO_DIR2  # Codex -> Claude (a new folder)
```

It also gives the demo its own hub and config (`CCX_HUB`, `CCX_CONFIG` inside `DEMO_DIR`), so your real `~/.ccx` is
untouched, and it turns `relay.enabled` on in that private config only. It starts no model. Set the two variables it
prints in your shell, then follow the steps. Below, `$D` is `DEMO_DIR`; paths are shortened.

## Step by step (Claude → Codex, real output)

The commands below are shown bash-style (`\` continuation, `$D`); the script prints the same commands on one line.

**0. The check fails on purpose.**

```text
$ cd $D/repo && python check_calc.py
AssertionError: add(2, 3) = -1, expected 5
```

**1. Old side (Claude): save the handoff packet.** Copy the packet id.

```text
$ python ccx.py relay capture --cwd $D/repo --source claude \
    --goal "Fix calc.add so that python check_calc.py passes (add must return a + b)" \
    --progress "Found it: add() in calc.py subtracts. Not fixed yet. sub() is correct, do not touch it." \
    --next-step "Edit calc.add, then run python check_calc.py" --check "python check_calc.py"
{
  "packet": "974709f60add463c8caabfa7b664a7f2",
  "state": "captured",
  "message": "Quota relay captured; stop the old session before continuing.",
  ...
}
```

**2. Preview (no model started).**

```text
$ python ccx.py relay continue 974709f60add463c8caabfa7b664a7f2 --cwd $D/repo --to codex \
    --budget-seconds 300 --old-stopped --check "python check_calc.py"
{ "to": "codex", "state": "prepared", "verification": "not-run", "git_checked": true,
  "argv": ["codex", "exec", "--json", "--sandbox", "workspace-write", "-"], ... }
```

`--old-stopped` is only your statement that the old session is stopped; here it is true because there was none.

**3. New side (Codex): start for real.** Same command plus `--launch`.

```text
$ python ccx.py relay continue 974709f60add463c8caabfa7b664a7f2 --cwd $D/repo --to codex \
    --budget-seconds 300 --old-stopped --check "python check_calc.py" --launch
{
  "to": "codex", "state": "exited", "exit_code": 0,
  "started_at": "2026-11-30T03:27:12Z", "ended_at": "2026-11-30T03:28:03Z",
  "changes_observed": true,
  "verification": "pass",
  "check_result": { "exit": 0, "seconds": 0.1, "tail": "check ok\n", "timed_out": false },
  "usage_ledger": { "new": "known", "old": "Unknown" },
  "ledger": "written", ...
}
```

`verification: pass` comes from the check that **ccx itself ran** after Codex stopped, not from Codex saying so.

**4. What changed in the repo.**

```text
$ git diff
-    return a - b          # BUG: should be a + b
+    return a + b
$ python check_calc.py
check ok
```

**5. The two ledger rows** (`python scripts/demo/relay_manual_demo.py ledger $D`, trimmed):

```text
{"type": "relay_usage", "side": "new", "agent": "codex",
 "usage4": {"input_tokens": 32137, "cached_input_tokens": 168448, "output_tokens": 811}, "quota_units": 201396.0}
{"type": "relay_usage", "side": "old", "agent": "claude",
 "usage": "Unknown", "reason": "old lead's session id is Unknown"}
```

Wall time from `capture` to receipt: about 56 s (capture 22:27:07, receipt 22:28:03, local time), of which the
Codex run was 51 s.

## Codex → Claude (real output)

Same steps with `--source codex` / `--to claude` in a fresh folder. Claude Code 2.1.316 ran as `claude -p` with
`--permission-mode acceptEdits --permission-prompts none`.

```text
{ "to": "claude", "state": "exited", "exit_code": 0,
  "started_at": "2026-11-30T03:28:15Z", "ended_at": "2026-11-30T03:28:35Z",
  "changes_observed": true, "verification": "pass",
  "check_result": { "exit": 0, "seconds": 0.1, "tail": "check ok\n", "timed_out": false },
  "usage_ledger": { "new": "known", "old": "Unknown" } }
```

```text
{"type": "relay_usage", "side": "new", "agent": "claude",
 "usage4": {"input_tokens": 10, "cache_write_tokens": 46721, "cached_input_tokens": 182821, "output_tokens": 1216},
 "quota_units": 230768.0}
{"type": "relay_usage", "side": "old", "agent": "codex", "usage": "Unknown", "reason": "old lead's session id is Unknown"}
```

Wall time `capture` → receipt: about 21 s. The diff was the same one-line fix.

## What this does and does not show

- **Shows:** on this Windows machine, with these CLI versions, the handoff path runs in both directions: the packet
  carries goal, progress, next step and the untracked note; the new vendor starts, edits the workspace, stops; ccx runs
  the check itself and records `pass`; two `relay_usage` ledger rows are written.
- **Does not show:** that a real `StopFailure` / usage-limit event reaches the hook (still **Unknown**, see
  [relay.md](relay.md)); that the old side's usage is read (it is `Unknown` without a real session id); that a
  larger task survives a handover. One tiny task, one run per direction, no repeats: no success rate can be read from it.
- Sources of variation: model choice and CLI defaults of the day; the two timings above are single runs.

Back to [relay.md](relay.md).
