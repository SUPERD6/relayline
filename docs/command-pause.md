# One command at a time

English · [中文](command-pause.zh.md)

**Offline experiment.** Only the test adapter can stop for a decision. No installed agent can obtain new permissions
through this channel. A normal conversation, a later message, an entry in a log and a preflight estimate cannot
approve an operation.

| Adapter | What happens before execution |
| --- | --- |
| Local fixture with explicit opt-in | Pauses for one exact operation. The check and list operations take no arguments. |
| Built-in agent CLIs | No per-command channel. The trial refuses before dispatch. Normal permissions still apply. |
| ACP modules | No verified channel. The production client still refuses permission requests. Questions have no approval option. |
| Other or unknown adapters | Refused before dispatch. |

## Verify it locally

Run `python -m pytest -q tests/test_command_pause_2252.py`. A local worker announces `fixture check` and waits on a pipe.
The test checks that the marker file does not exist during the pause. Only a one-time approval lets the worker create
it. The other cases include an explicit refusal, loss of the connection, cancellation, timeout and a restart with a
new channel. No cloud calls, real shell commands from a model or desktop approval prompts are involved.

## What the host must do

Create one `ccx.command_pause.Channel` per test connection and job with the adapter name `fixture`, `trial=True`,
public project and job IDs, and an existing policy check. The adapter calls `request` with a fresh request ID,
an exact pair of fixed words and a timeout of at most 300 seconds. The host takes a preview with `next` on another
thread. Its trusted decision handler can call `answer` on that exact preview. It must call `cancel` when a request
is withdrawn and `close` on disconnect. A connection accepts at most 4,096 different request IDs and only one
pending operation at a time. Starting over requires a fresh decision.

An accepted reply means only that the host recorded the answer. The worker waits for `request` to recheck the
policy and return true before acting. It reports the outcome separately. Cancellation can still win during the
recheck. Once the reply has been handed to the worker, closing the channel cannot undo a command already started.
The channel keeps request fingerprints in memory and writes no decisions to disk. A real adapter still needs verified
operator identity, trustworthy operation data and a live cancellation path before it can offer this feature.
