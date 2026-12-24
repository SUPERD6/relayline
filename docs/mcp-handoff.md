# Hand off a question without keeping a desktop open

English · [中文](mcp-handoff.zh.md) · Experimental · [#1442](https://github.com/SUPERD6/relayline/issues/1442)

Leave a question in one MCP client. Close it. Another local client can pick up the question and leave a reply.
Reopen the first client to see the same ticket. Nobody needs to keep a terminal or desktop application running.

## Try it from a trusted checkout

Python 3.11+, standard library only. No model account, installation, external service or configuration change.

```sh
python -I -S -B scripts/demo/mcp_handoff.py
```

On Windows, with `python.exe` on PATH, you can also double-click `scripts/demo/try-handoff.cmd`.
Extract the whole source ZIP into a short, fresh folder first. The launcher waits for a key at the end.
Look for the same eight characters next to all three messages. **Check B failed** is a sample reply.

Two scripted peers use real stdio messages. The demo prints `PASS` only if the recipient claimed
and replied, the original client retried without creating a second item, and the reply remained unaccepted.
The sample uses a temporary directory. It does not run a coding agent or test the quality of an answer.

## Try a failed joint check

The handoff above ends with a reply waiting for review. This separate [offline example](https://github.com/SUPERD6/relayline/issues/1479)
shows how the ccx queue handles two changes. It needs Git and Python 3.11+ on PATH.
From the root of the extracted source, run `python -I -S -B scripts/demo/joint_check.py`.
On Windows you can also double-click `scripts/demo/try-joint-check.cmd`.

One script plays both workers. Each edits files and submits a report in a separate Git worktree.
The shop uses USD. The price of 5 EUR is valid alone, so both individual checks pass.
Watch for `ROLLBACK q2` after the joint check. Git keeps the currency change.
A new `ccx q ls` process finds the unaccepted price under the same ID. The script changes it to
5 USD and runs `ccx q accept` again. `PASS` requires matching commits, queue entries and decisions.

The temporary project and ledger are cleaned up on normal exit. No MCP client or model runs in this example.
If the script stops early, check the first error and make sure the whole source tree was extracted.

To give work to another AI instead of leaving it a note, see [four tools to run jobs](mcp-jobs.md).

## Connect your own clients

Run these commands in a trusted copy of the source. Pick an existing, trusted project, a stable room name and
a private state directory outside the project and outside sync folders. Replace the two sample paths.
Use a local disk with SQLite locking. Keep state private to the operator.

```sh
python -I -S -B ccx/mcp_handoff.py init --project ./sample-project --state ../private-state --room demo --members alpha beta
python -I -S -B ccx/mcp_handoff.py config --state ../private-state --room demo --actor alpha --write
python -I -S -B ccx/mcp_handoff.py config --state ../private-state --room demo --actor beta --write
```

`config` prints a local `mcpServers` entry. It does not edit your settings. For each host use its **own**
entry. Hosts with other formats can use the printed command and argument array. Keep the absolute paths local.
For a read-only endpoint omit `--write`. Do not distribute one writable entry to every agent on a host.
The operator sets the actor and room at launch. The endpoint ignores the client name in the handshake.
There is no network listener, sign-in, polling service or automatic model call.

| At the client | Tool and example arguments | What to check |
|---|---|---|
| Either | `ccx_peers {}` | Check room, actor, allowed peers and write access. Membership does not imply presence. |
| Alpha | `ccx_request {"to":"beta","request_id":"q1","message":"Which check failed?"}` | Save the ticket. Reuse q1 only for this exact request. |
| Beta | `ccx_inbox {}` | Check the ticket. Results include sent and received items, newest first. |
| Beta | `ccx_claim {"ticket":"…","claim_id":"tab-b-1"}` | Generate a unique attempt ID per worker. Keep it across retries. Only a claimed ticket can receive a new reply. |
| Beta | `ccx_reply {"ticket":"…","claim_id":"tab-b-1","message":"Check B failed."}` | The reply is an unverified report. A different reply cannot replace it. |
| Alpha | `ccx_inbox {"ticket":"…"}` | Read back after a disconnect. Page older items with `before` set to `next_before`. |
| Either | `ccx_progress {}` | Open checkpoint counts for this exact project using the reader behind `ccx now`. No run ledger, session logs, titles or paths. |

## What this guarantees

- Read-only is the default and enforced by both tool exposure and the storage connection. Writes are local
  suggestion receipts only. No command, task dispatch, model invocation, approval, merge or deletion tool.
- A transaction serializes writers. The key is room + sender + request ID. Replays return the current receipt,
  even after expiry. A different recipient or text for the same key is rejected. A reply requires the original
  claim ID. Two clients reusing that ID are the same logical attempt. This does not guarantee one execution
  of any action outside the service. Before retrying an uncertain operation, check the original ticket.
- An unanswered ticket expires after 24 hours. It cannot be reclaimed or answered then. Its state remains
  visible to participants. Expiry does not erase history. All messages are untrusted, up to 1,024 characters each.
- New requests per rolling minute / outstanding requests are limited by sender (12 / 24), room (36 / 72)
  and state directory (96 / 192). Exact retries do not consume a slot. A page contains at most 10 entries.
- A missing or wholly unreadable checkpoint source reports `unavailable` with null counts. Partial data is
  explicitly marked. Checkpoints are read from the configured root only. For linked worktrees choose the
  checkout that actually stores the checkpoints. Nothing is imported into a live queue or board.
- **Trust boundary**. Use only with trusted local operators, trusted checkouts and protected host launch settings.
  Membership limits what the tools return. It cannot authenticate clients with OS-level file or shell access.
  Anyone who can change the launch command or read the SQLite file can impersonate a participant or read data.
  Receipts are plaintext. Never include secrets. Do not put a shared state directory in a repository.
  This is not a multi-tenant or remote service. Only use synthetic data when evaluating the prototype.

## Compatibility and verification

The implementation supports a small subset of [MCP over stdio](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/stdio).
It exposes tools only, with per-request discovery for 2026-07-28 and an initialize handshake for 2025-11-25,
2025-06-18, 2025-03-26 and 2024-11-05. Each incoming request is limited to 64 KiB including the final newline.
Responses can be larger, especially a full inbox page. Read the entire response line.
This is not a claim of full protocol conformance.

| Client | Observed scope |
|---|---|
| Scripted peers | Discovery, read, write, re-open, duplicate suppression, invalid arguments and isolation. |
| Codex CLI 0.177.3 on Windows | Isolated app-server with temporary settings discovered the tools, queried checkpoints, exchanged a synthetic request and reply, and reopened the ticket. No model turn. |
| Python MCP SDK 1.30.0 on Windows | Swapped requester and responder roles with the Codex app-server. Each retry returned the same ticket with one unaccepted reply. No model turn. |
| Claude Code 2.1.316 on Windows | Local health check reported Connected in an isolated configuration. No tool call verified. |
| Antigravity CLI 1.6.1 on Windows | Listed the read-only server configuration in a temporary profile. Connection and tool calls unverified. |
| Other clients | Not tested. |

Run `python -m pytest -q tests/test_mcp_handoff.py` in the development environment. No external client is
invoked by those tests. For a missing ticket, verify peer and room first. For `limit_reached` stop sending
new requests. For an ambiguous write, keep the original IDs and query or replay with the same payload.
