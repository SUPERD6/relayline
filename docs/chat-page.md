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
  by fixed rules (`ccx/hear.py`), with no model call. A name counts as an order only where the words around it say so;
  when that is not clear, the page asks and starts nothing. What is not said is left to ccx.
- **One line before anything starts:** who does it and why, whether it is split, who reviews, whether files change and
  can be put back, and a rough cost. Click a name to change it. **Start** takes only the plan that was shown, once.
- **Four lists:** waiting for you, in progress, in review, finished. Above them, what each AI is doing and what is left
  of its quota, and what today cost.
- **When it is done:** what changed, why, what the reviewer said, and how it was checked. *Checked* means that ccx ran
  the check itself; *only its own word* and *not reviewed yet* are said as plainly. Then accept, ask for more, or undo
  (and bring back what was undone). A result that changed since you looked is not accepted; the page shows it again.
- **Stop** one piece, one project or everything.
- English and Chinese, light and dark, and phone width.

A text that looks like it holds a key or a password is stopped at the page's server and goes no further, until you take it
out or say that it is none. Only the usual shapes are known: a password that looks like a word is not noticed.

## What it is not

- **It does not choose or start an AI by itself.** The page and its server part (`ccx/chatdesk.py`) pass on what was
  typed and clicked. Deleting every page of `ccx ui` leaves the command line and the job tools working
  (`tests/test_ui_taken_out.py`). One file of `ui_static` has to stay, `strings.json`: the command line's own hints
  are read from it too.
- **It is not remote yet.** It listens on this machine only, with the same access token and request checks as the other
  `ccx ui` pages; keep its link to yourself. The page itself names no address, so it can be served another way later.
- **It does not check who you are yet.** The page shows where such a check stands (yours to click, being asked, refused); on
  the made-up data it only pretends. The check itself belongs to the computer, never to the page.

## Behind it

The page asks and acts only through `POST /api/v1/<call>`, the shared interface that the command line and the job tools are to
use as well (being written, on trial). It uses eleven calls: `look`, `changes`, `job`, `plan`, `start`, `go_on`, `stop`, `accept`,
`undo`, `answer`, `confirm`. It shows only the buttons a job's `can` allows, and shows a word it does not know as "cannot tell".

`chatdesk.Page` takes one object with `call(name, asked)`, which answers in the interface's envelope. The made-up one is
`ccx/chatdesk_sample.py`; the real one takes its place later. The one thing the page adds is `not_secret`: the person's word that
a text holds no key. It ends at `ccx/chatdesk.py`.
