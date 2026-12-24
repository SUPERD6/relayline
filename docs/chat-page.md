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

- **Say it in your own words.** "Fix the export button, Codex writes, Claude reviews", "这次要快"
  (fast this time), "tell me the plan first". Who, which model, who reviews, and fast or cheap are read by a few set
  phrases (`ccx/chatdesk_hear.py`), with no model call. They count when they are a clause of their own ("Claude reviews", "not Codex"),
  or begin the text ("Have Codex fix the …"). A name or model anywhere else is asked about, one question after the other,
  unless it plainly belongs to the task ("the Codex log"); then the plan says that it was taken for that. ("Cursor", "cc", "o3" and "astra"
  count only behind a word like "use" or in a clause of their own ("cc reviews"); in quotes only a name that stands there alone does.) Nothing starts meanwhile. What is not said is left to ccx.
- **Before anything starts** you see the task in your own words (only clauses such as "Claude reviews" are left out), and who
  does it and why, who reviews, whether files change and can be put back, and a rough cost. Asked to split it, it says that ccx cannot do that yet.
  Click a name to change it. **Start** takes only the plan that was shown, once.
- **Four lists:** waiting for you, in progress, in review, finished. Above them, what each AI is doing and what is left
  of its quota, and what today cost.
- **When it is done:** what the AI says it did, which files changed, what the reviewer found, and how it was checked.
  *Checked* means more than its own word: another company's AI reviewed it, or ccx's own check touched the changed lines.
  *Only its own word* and *not reviewed yet* are said as plainly. Then accept, ask for more, or undo
  (and bring back what was undone). A result that changed since you looked is not accepted; the page shows it again.
- **Its plan first:** the AI only says what it would do and touches no file; one click lets it go on and change things.
- **Stop** one piece, one project or everything.
- English and Chinese, light and dark, and phone width.

A text that looks like it holds a key or a password is stopped at the page's server and goes no further, until you take it
out or say that it is none. Only the usual shapes are known: a password that looks like a word is not noticed.

## What it is not

- **It does not choose or start an AI by itself.** The page and its server part (`ccx/chatdesk.py`) make a
  request of what was typed and clicked, and pass it on. Deleting every page of `ccx ui` leaves the command line and the job tools working
  (`tests/test_ui_taken_out.py`). One file of `ui_static` has to stay, `strings.json`: the command line's own hints
  are read from it too.
- **It is not remote yet.** It listens on this machine only, with the same access token and request checks as the other
  `ccx ui` pages; keep its link to yourself. The page itself names no address, so it can be served another way later.
- **It does not check who you are yet.** The page shows where such a check stands (yours to click, being asked, refused); on
  the made-up data it only pretends. The check itself belongs to the computer, never to the page.

## Behind it

The page asks and acts only through `POST /api/v1/<call>`, the shared interface that the command line and the job tools are to
use as well (being written, on trial). What you say is turned into a plain request here, on the page's side
(`ccx/chatdesk_hear.py`), and what is unclear is asked here; ccx itself gets "this task, by that AI" and hears no sentences.
It uses eleven calls: `look`, `changes`, `job`, `plan`, `start`, `go_on`, `stop`, `accept`,
`undo`, `answer`, `confirm`. It shows only the buttons a job's `can` allows, and shows a word it does not know as "cannot tell".

`chatdesk.Page` takes one object with `call(name, asked)`, which answers in the interface's envelope. The made-up one is
`ccx/chatdesk_sample.py`; the real one takes its place later. Until then `ccx/chatdesk.py` looks for
keys itself; `not_secret`, the person's word that a text holds none, is passed on.
