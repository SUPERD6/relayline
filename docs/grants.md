# One-use grants

English · [中文](grants.zh.md)

**Experimental. No entry point uses `ccx/grants.py` yet.** Buttons and commands are unchanged.

A grant binds one random ID to an action kind, project, executor, exact payload and the target seen in the
preview (for example, the commit to merge). The guard builds the summary and a SHA-256 digest from that snapshot.
It also records the approval strength, source and deadline. The default lifetime is 120 seconds from drafting.

## Minimum approval strength

| Strength | Action kinds | Evidence |
|---|---|---|
| `verified` | `spend`, `write_mode`, `merge`, `accept`, `verify`, `undo`, `budget_up`, `say`, `memory` | A trusted verifier returns exactly `verified` in time. The guard records its name. |
| `recorded` | `cli_dispatch` | The guard stores `recorded:` plus a citation. It cannot confirm who approved. |

Unknown kinds are refused. A recorded grant cannot be upgraded.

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
happened, and removes or repairs the line. An agent with terminal access under the same OS account can edit the ledger
or code. The module cannot protect against that.
