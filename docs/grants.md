# One-use grants

English · [中文](grants.zh.md)

**Experimental.** `ccx run`, `ccx q run` and `ccx q resume` use grants. Dashboard buttons are unchanged.

A grant binds one random ID to an action kind, project, executor, exact payload and the target seen in the
preview (for example, the commit to merge). The guard builds the summary and a SHA-256 digest from that snapshot.
It also records the approval strength, source and deadline. The default lifetime is 120 seconds from drafting.

## Minimum approval strength

| Strength | Action kinds | Evidence |
|---|---|---|
| `verified` | `spend`, `write_mode`, `merge`, `accept`, `verify`, `undo`, `budget_up`, `say`, `memory` | A trusted verifier returns exactly `verified` in time. The guard records its name. |
| `recorded` | `cli_dispatch` | The guard stores `recorded:` plus a citation. It cannot confirm who approved. |

Unknown kinds are refused. A recorded grant cannot be upgraded.

## Person check (Windows Hello)

**Experimental, off by default.** Desktop verification requires Windows 11 build 22000 or later. No grant flow
or dashboard button calls this verifier yet. The prompt has not been tried on a real machine yet.

1. Run `python -m ccx.hello check` to see the switch and system availability separately. It never prompts.
2. If available, run `python -m ccx.hello try` yourself. It asks once, records nothing and approves no grant.
3. A terminal launch can bring the prompt to the foreground. A background service such as the planned dashboard
   usually cannot because of the [Windows foreground lock](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setforegroundwindow).
   Before setting `hello_verifier = true` under `[security]`, also test the prompt through the dashboard's launch path.

PIN, fingerprint and face all count as consent. The dashboard will prompt only after a click to avoid unsolicited
prompts. A click cannot identify who clicked. A desktop AI could start the prompt and a glance could pass facial
recognition. The maintainer accepts that a face match shows presence more clearly than intent.

The fixed PowerShell script receives the summary as data on stdin. An empty summary, one over 512 characters or
one containing hidden or control characters fails with `error:summary` before any prompt. Starting the call proves
nothing. Only a completed `Verified` result counts. The script cancels a pending prompt at its deadline.
Malformed, extra, mismatched or late replies fail.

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
