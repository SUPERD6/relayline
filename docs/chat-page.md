# Chat page (experimental)

English · [中文](chat-page.zh.md)

One box to say what you want done, and one screen of who is doing what.

**Experimental, off by default, and on made-up data only so far.** Nothing on it starts an AI, reads your records or
costs anything yet. It will be connected to the same requests that the command line and the [job tools](mcp-jobs.md)
use; until then `ccx ui --chat` without `--demo` only says so.

```sh
ccx ui --chat --demo
```

`ccx ui`, `ccx ui --workbench` and `ccx demo` are unchanged.

## What it does

- **Say it in your own words.** "Fix the export button, Codex writes, Claude reviews", "分工做" (split it), "这次要快"
  (fast this time), "tell me the plan first". Who, which model, who reviews, split or not, and fast or cheap are read
  by fixed rules (`ccx/chatdesk_hear.py`), with no model call. What is not said is left to ccx. When a name is there
  but its part in the work is not clear, the page asks and starts nothing.
- **One line before anything starts:** who does it and why, whether it is split, who reviews, whether files change and
  can be put back, and a rough cost. Click a name to change it. **Start** takes only the plan that was shown, once, within
  15 minutes.
- **Four lists:** waiting for you, in progress, in review, finished. Above them, what each AI is doing and what is left
  of its quota.
- **When it is done:** what changed, why, what the reviewer said, and how it was checked. *Checked* means that ccx ran
  the check itself; *only its own word* and *not reviewed yet* are said as plainly. Then accept, ask for more, or undo
  (and bring back what was undone).
- **Stop** one piece, one project or everything.
- English and Chinese, light and dark, and phone width.

A text that looks like it holds a key or a password is refused before it goes anywhere.

## What it is not

- **It does not choose or start an AI by itself.** The page and its server part (`ccx/chatdesk.py`) pass on what was
  typed and clicked. Deleting every page of `ccx ui` leaves the command line and the job tools working
  (`tests/test_ui_taken_out.py`). One file of `ui_static` has to stay, `strings.json`: the command line's own hints
  are read from it too.
- **It is not remote yet.** It listens on this machine only, with the same access token and request checks as the other
  `ccx ui` pages; keep its link to yourself. The page itself names no address, so it can be served another way later.
- **It does not ask who you are yet.** Confirming that it is really you is a later step.

## The source behind it

`chatdesk.Page` takes one object with five methods; the made-up one is `ccx/chatdesk_sample.py`.

| Method | Answers |
|---|---|
| `overview()` | projects, each AI with its quota and what it is on, every job in short |
| `job(id)` | one job: how it was understood, its steps, its result, what it waits for |
| `plan(text, project, want)` | who would do it and why, the reviewer, the pieces, the cost, whether it can be undone; or a question back |
| `start(plan, tell_first)` | the new job's id |
| `act(what, id, value)` | stop, go on, accept, ask for more, undo, bring back, answer, stop a project or everything |

| Request | Body |
|---|---|
| `GET /api/chat-page`, `GET /api/chat-page/job/ID` | |
| `POST /api/chat-page/plan` | `text`, `project`, `pick` (what was clicked: `to`, `model`, `reviewer`, `split`, `auto`) |
| `POST /api/chat-page/start` | `nonce` from the plan, `tell_first` |
| `POST /api/chat-page/act` | `what`, `id`, `value` |
