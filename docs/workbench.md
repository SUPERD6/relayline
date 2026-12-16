# Workbench (experimental, read only)

English · [中文](workbench.zh.md)

One page for every project: what each agent is working on, what waits for you, the evidence behind each delivery,
and the [board](board.md) conversations. It reads local ccx runs, queue entries and project boards. Conversations
that never appear in ccx records are outside this view.

**Experimental.** It has been checked only on made-up data (the tests in `tests/test_workbench.py` and `ccx demo
--workbench`), not on real projects over time. **Read only:** this version has no reply, accept or return
button. Reply and decide in the overview (`ccx ui`) or on the command line (`ccx reply`, `ccx verify`, `ccx q done`).
Buttons that write come in a later pull request ([#528](https://github.com/SUPERD6/relayline/issues/528)).

## Open the page

```sh
ccx demo --workbench
ccx ui --workbench
ccx ui --workbench --project . --days 14
```

The first command opens it on made-up projects in a temporary folder. The second opens your projects. The third
shows only the current project and runs from the last 14 days. From a source checkout, use `python ccx.py` in place
of `ccx`. The page listens on this machine only; its link carries an access token, so keep it to yourself.
`--workbench` is a live page only: for a snapshot use `ccx ui --export FILE` without it.

Without `--workbench`, `ccx ui` is unchanged. With it, the server serves only the workbench: its own reads, a run's
recorded diff and the page's heartbeat. It refuses every other request, and it does not post run start and finish
notes to project boards (the overview does), so on your own hub it writes nothing. `ccx demo --workbench` still
writes its made-up data into the temporary demo folder, as `ccx demo` does. The server stops on its own after the
page closes.

- **Left: projects.** Filter by Needs me, Running, Messages, Awaiting review or Accepted. A long project list gets a
  name and path filter. Progress counts recorded human acceptances among the visible work items; messages, superseded
  attempts and split parent items are not counted. Queue entries and open questions can be older than the run window.
- **Middle: tasks.** Search by title, agent, model, run ID, queue ID or project path. Two tasks with the same title
  stay separate. On a narrow screen, choose a project first, then a task. Reloading the tab keeps the selection.
- **Right: the record.** Evidence shows the check command, exit status, review and the recorded diff. Handoff shows
  the working directory, session, related runs and a command to inspect the run. Usage separates this run's attempts
  from a recorded repair chain. Missing readings stay unknown; the API-equivalent cost is an estimate, not a bill.

## Read a status

| Status | What it means |
|---|---|
| Running or check progress | The run record, heartbeat and latest recognized action are shown separately. A process can answer without making progress. An old heartbeat or a missing process means: check for a writer still running. |
| Quota or capacity | The run stopped on quota, budget or capacity. The page never resumes work or switches models. |
| Partial, check evidence or blocked | An incomplete delivery, a failed check or an incomplete review. A queue item whose changes are still on an unmerged branch is blocked. |
| Unverified | A self-report, a provisional verdict or a weak check: no independent pass. |
| Review delivery | Finished, reported done, and the check passed. A person's decision is still missing. |
| Accepted or returned | A person's verdict on that attempt. It says nothing about the current files, merge, CI or release. |
| Records disagree, partly undone or check undo | The run record, the ledger and the queue disagree, or an undo left files behind. Look at the original records first. |
| History | A later attempt took over this task step, or this run answered a side message (a follow-up in the same session, or a repair of one). Look at the latest attempt. |

The page never joins two runs by title, window or session. Two runs belong to one task step only through an explicit
resume or review link, or the same checkpoint step (`task`, `step`) in the same repository, including its linked
Git worktrees. A step that another session took over or that was closed without a person's verdict on this run shows
as "records disagree".
