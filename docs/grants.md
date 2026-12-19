# One-use grants

English · [中文](grants.zh.md)

**Experimental.** `ccx run`, `ccx q run` and `ccx q resume` use grants. The dashboard does not issue grants yet.

A grant binds one random ID to an action kind, project, executor, exact payload and the target seen in the
preview (for example, the commit to merge). The guard builds the summary and a SHA-256 digest from that snapshot.
It also records the approval strength, source and deadline. The default lifetime is 120 seconds from drafting.

## Minimum approval strength

| Strength | Action kinds | Evidence |
|---|---|---|
| `verified` | `spend`, `write_mode`, `merge`, `accept`, `verify`, `undo`, `budget_up`, `say`, `memory` | A trusted verifier returns exactly `verified` in time. The guard records its name. |
| `recorded` | `cli_dispatch` | The guard stores `recorded:` plus a citation. It cannot confirm who approved. |

Unknown kinds are refused. A recorded grant cannot be upgraded.

## Command line

Keep using `--approved` or, on `run`, a `--proposal` the person accepted. At an autonomy gate, each such
dispatch records the source and immediately consumes a new 15-minute grant. Without a gate these options
create no grant. A tier's automatic decision does not count as a person's yes.

Pass `--grant ID` to use an existing grant once, even without a gate. Only the Python API currently issues
stand-alone grants. No command does so yet. Dashboard issuance is planned.

The grant must match the project, executor and command. Only an explicit `--project` binds a catalog name.
Otherwise the project is the canonical working directory or queue root, independent of the autonomy level.
`run` also binds the mode, brief hash, requested model, effort, tier and check. A queue grant covers one batch
command at that root. It does not freeze individual items.

A foreground grant refusal returns `delegated: false` and `grant.refused` in JSON (exit 0). Nothing is dispatched
and there is no fallback to `--approved` or `--proposal`. Each refusal adds a `grant_refused` event to the hub's
run ledger (`ledger.jsonl`) with the ID if available, reason, command and time. A mismatch leaves `grants.jsonl`
unchanged, so the original command can still use the grant.

With `--bg` the parent only preflights an explicit ID. The child checks again and consumes the grant.
If the `run` child refuses it, `ccx show <run_id>` shows a refused run record and `run --bg --wait N` exits 2
when it receives that record. The parent has no `grant.refused` field in this case. For a queue child, see the
batch log. `run --dry-run` leaves grants untouched.

Admission spends the grant. A later step can still stop dispatch, for example a model check, a proposal claim,
a busy `--seat` session, a busy queue runner or `ccx stop`. The grant stays used even if no agent starts. Check the run or batch outcome before requesting
another grant. A later change will move consumption inside the action's own lock.

## Dashboard

A desktop agent can click both preview and confirm. This cannot prove it is you. With `ui.agent_friendly` on,
the dashboard blocks the following actions while the person check is unavailable. It shows a command to copy
when it can identify the equivalent command. Review it in a terminal before running it.

- Starting or resuming work, including chat, queue resume and granting write mode.
- Verifying or undoing a run, accepting or returning work, and merging a queue item.
- Replying on the board or workbench and accepting a suggested memory. Declining a suggestion still works.

The server checks each request, including direct API calls and confirmations from an earlier preview.
A refusal returns HTTP 403 and records `person_check_refused` in `ledger.jsonl` with the route, action kind,
reason and time. A failed log write still leaves the action blocked.

If the server cannot read or parse the settings, it still serves the ordinary home page and reports the mode
as off in `GET /api/agent-friendly`. For writes it applies the desktop agent restrictions until it can read
the settings again.

Stop and handoff keep their two clicks. Budget buttons use `ccx q budget USD --lower-only`. Under the queue
lock this can set the first limit or keep or lower the current one. A raise leaves the limit unchanged and
returns `refused: raise` with the current budget and a nonzero exit code.

Only a terminal can turn the mode off with `ccx config set ui.agent_friendly off`. With it off, ordinary
controls work as before. PR 4 will add the Windows Hello verifier. Copy-only remains the fallback whenever
verification is unavailable.

## One attempt per ID

```text
drafted → verifying → approved → consuming → done or unknown
drafted → approved (recorded only)
drafted, verifying or approved → refused (permanent)
```

The guard locks `grants.lock` and rereads the append-only `grants.jsonl` in the hub state directory for each
update. A damaged line or an unavailable lock blocks the action. `consume(id)` uses the registered reader to
check the live target and checks the deadline again after the read. A changed target, expiry on either clock
or a difference of more than five seconds between the two remaining times invalidates the grant.

The guard flushes and syncs `consuming` before passing the frozen payload to the registered executor. A crash
can leave `consuming` in the ledger. An executor exception means `unknown`. If the action returns but the receipt
cannot be saved, the caller gets `done_unrecorded`. All three count as used. Check the outcome before requesting
a fresh grant.

## Limits

Once integrated with a trusted person check, verified actions can resist desktop agents clicking buttons,
forged text approvals, stale previews and double clicks. Call `consume(id)` while holding the action's own
lock (merge lock, queue lock), so its target read is the recheck under that lock. Lifetimes are capped at
one hour.

A damaged ledger line (for example half a line written when the disk was full) refuses every grant
update and names the line. A person then opens `grants.jsonl`, checks whether that line's action actually
happened, and removes or repairs the line. If it happened, or you cannot tell, do not let the grant go back to
`approved`: repair the line, or wait until the grant has expired before you remove it. An agent with terminal access under the same OS account can edit the ledger
or code. The module cannot protect against that.
