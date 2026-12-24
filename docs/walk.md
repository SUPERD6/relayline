# Going through a changed page before the review (`ccx walk`)

English · [中文](walk.zh.md)

**Experimental, off until you set it up.** Tried with fake AI tools and a real Chromium on Linux; not yet with real AI
tools, nor on a Windows desktop.

An acceptance command and a reviewer both read code. Neither opens the page, so a button that does nothing passes both.
With `ccx walk`, ccx opens the page after the work and before the review, goes through a short list of steps, and keeps a
picture of each.

## Turn it on

1. Install Playwright next to ccx, for example `pipx inject relayline playwright` (or `pip install playwright` where ccx was
   installed with pip). It uses the Chrome or Edge you have; no browser of its own is needed.
2. In a terminal, in the project's folder:

```bash
ccx walk set --start "npm run dev -- --port {port}" --url "http://localhost:{port}/"
```

`{port}` is a free port ccx picks; you may write a fixed one in both instead, and then jobs that run at once go through their pages one after the other. The command has to go on running until ccx ends
it; one that puts the page in the background and returns does not work, and may leave the page running (the result says so when it answers within 5 seconds). It runs at the top of the repository, one page for each
repository. On Windows a script of the project is written `.\serve.bat`. `ccx walk` says how it is set here, `ccx walk off` ends it.

Only a person at a terminal can set it. It is kept in your own ccx folder, and what a file in the project says about it is
not read. A worktree of the project counts as the project.

## What happens

- A write run is asked to leave at most 12 steps: open an address, click a text, fill in a field, a text that must be
  there. Made-up data only.
- If it left steps, or changed page files (HTML, CSS, JavaScript, templates), ccx starts the page and goes through the steps in a
  browser without a window. It stops at the first step that does not work: a name it cannot find, an address that is not there. When only
  something with a longer name was there, or plain text, or an address sent it on to another one, it says that.
- For every step: a picture, whether the address, the text or the picture changed, errors in the page, and requests that failed.
- The page reaches this computer only. Requests to anywhere else (fonts, analytics) are stopped and named.
- A run that goes on with the same task, a fix after the review for example, starts from the steps of the run before and may
  change them; if it did not, the result says "earlier steps".
- The reviewer reads the steps and what came of them, and which buttons and pages the task names, or the change is in, that no step tried.
- ccx ends what it started. If something already answers at the address, it is left alone and nothing is clicked.

`ccx walk show RUN` lists the steps and the pictures.

## The four results

| `state` | What it says |
|---|---|
| `passed` | the agent's own steps went through. Not that the page was reviewed: the agent chose them |
| `stuck` | at which step, and why |
| `not_walked` | nobody clicked through the page, and why: no steps, Playwright missing, the page did not come up |
| `not_needed` | no page file changed, and the agent left no steps |

The run's own result does not change: the reviewer judges what was seen. One exception: if ccx's own settings changed while
the page ran, the check does not count, as when a check did it. What the page's program writes into the project is in the change
the reviewer reads, as with a check.

## What it does not do

- It does not look at the pictures, so it cannot say that something is ugly or in the wrong place. The reviewer gets words, not pictures.
- Which buttons a task names is guessed from its words. It is a hint, and may miss one or name one too many.
- Pages behind a login are not reached: ccx types no password.
- The start command and the page's code run with your rights and outside the sub-agent's sandbox, as your acceptance
  command does ([threat model](threat-model.md)). They get no login variables. The rule about other computers is for
  the page in the browser, not for the program that serves it. Pages may reach other programs on this computer.
