# Chat page (experimental)

English · [中文](chat-page.zh.md)

One box to say what you want done, and one screen of who is doing what.

**Experimental, and what `ccx ui` opens.** It works on your real projects through ccx's [shared interface](api.md), itself on trial.
Two jobs were done with real AIs (2026-12-25, an earlier version); everything else was tried with fake AIs only. With `--demo` everything on it is made up: no AI starts, nothing is read, nothing costs.

```sh
ccx ui               # your projects; a job starts when you click Start
ccx ui --chat --demo # to look around
ccx ui --window      # in a window of its own (Chrome or Edge; without one, a tab)
ccx ui --icon        # Windows: puts an icon on the desktop that opens that window, without a terminal
ccx ui --overview    # the overview, the page that `ccx ui` opened before
```

**The overview** (who works on what across projects, what waits for you, quota, this month's spend) is behind the *Overview* button at the
top right, in a tab and with a port of its own (through an SSH tunnel, use `ccx ui --overview --port N`); `ccx ui --overview` opens it directly. It is itself unchanged. `--days`, `--export` and `--demo` are about the overview, and
open or write it as before; `--chat` can still be typed, and `ccx ui --workbench` and `ccx demo` are unchanged. With `ui.agent_friendly` on (the layout for an AI that
operates the computer), `ccx ui` goes on opening the overview.

## What it does

- **Say it in your own words.** "Fix the export button, Codex writes, Claude reviews", "这次要快"
  (fast this time), "tell me the plan first". Who, which model, who reviews, and fast or cheap are read by a few set
  phrases (`ccx/chatdesk_hear.py`), with no model call. They count when they are a clause of their own ("Claude reviews", "not Codex"),
  or begin the text ("Have Codex fix the …"). A name or model anywhere else is asked about, one question after the other,
  unless it plainly belongs to the task ("the Codex log"); then the plan says that it was taken for that. ("Cursor", "cc", "o3" and "astra"
  count only behind a word like "use" or in a clause of their own ("cc reviews"); in quotes only a name that stands there alone does.) Nothing starts meanwhile. What is not said is left to ccx.
  "No review" in the middle of the task is asked about too: it may be what the task is about.
- **Before anything starts** you see the task in your own words (only clauses such as "Claude reviews" or "no review" are left out), and who
  does it and why, who reviews, whether files change and can be put back, and a rough cost.
  Click a name to change it. **Start** takes only the plan that was shown, once.
  Press **Esc** in the box or plan to dismiss the preview and return to your draft without starting the job.
  If the agent picker is open, **Esc** closes it first. In a job's reply form, **Esc** closes only that form.
  While a previous job is loading, **Esc** cancels opening it and leaves the plan in place. Pressing **Esc**
  in the job list or page header leaves your plan and selections intact.
- **Some sentences are asked about first, not guessed:**
  - "Split it: Codex writes the export, Claude the docs": ccx cannot divide one job between several AIs yet. The page lists the parts it heard and asks which goes
    out first; after that one, the next is put into the box and waits for your click. Files you added, the project and whatever else you clicked before that, and what was said for all ("no review", "not Gemini") go with each part, and parts that are left stay listed, also over a reload. You can also keep it one job for one AI. Asked to split it without saying how, it says that ccx cannot do that yet.
  - "Only Claude: make the title green": Claude does it, and no other is used.
  - "Tonight at twelve, add a footer": ccx cannot start a job at a set time yet, so it asks whether to do it now or to leave it.
  - "Go on with yesterday's job": it lists the latest jobs that can go on, to click one, or to say that this is a new one.
  - "Delete the whole project": it asks first whether you really want that.
- **The same words again:** when a job was asked for in the very same words in that project within a day, the plan says so, and offers to look at that one
  or to do it once more. One that failed, was stopped, turned down or undone does not count: that is to be done again.
- **A reload loses nothing you wrote:** the text in the box, what you picked, a half-written answer and files that were already added are there again,
  in the same tab, as long as this `ccx ui` runs. They are kept by the browser for that tab only; where a key was refused, nothing is kept until
  that text was sent or the box emptied. A file that was still on its way has to be
  added again, and the page names it.
- **Which project:** the folder the page was opened in (`ccx ui --project DIR` names another, and is needed for a folder without any mark of a project such as `.git`, `AGENTS.md` or a readme), one that is picked, or one named in the
  task. A folder made since the last scan counts too, by its name, when it lies beside a project ccx knows or under a root in `projects.roots`: it is taken when it
  looks like a project, and asked about when it does not (beside a project only if something was put in it in the last seven days, or it was made then). When it is not clear which one is
  meant, the page asks; two with one name are shown as `parent/name`. With no project at all it says how to open one.
- **Tested, or not:** ccx looks for the command that tests the project (in `AGENTS.md`, `CLAUDE.md`, `CONTRIBUTING.md` and the readme, then in files such as
  `package.json`, `Cargo.toml` or a `Makefile`, and one folder down). The plan shows it word for word, with what it runs and where it was found. Click
  *Always use this one* once, and ccx runs it after every job that is started here in that project; the result names it. You can pick another one, write
  your own, or stop it for new jobs. When what it runs has changed, ccx does not run it until you
  have looked and clicked again, and the page names what changed. ccx follows the scripts of `package.json` and
  their like, the targets of a `Makefile` and script files through one another. When all of that ends in test tools it knows (`pytest`, `jest`, `cargo test`), that is all it watches. Everywhere else it says so
  and watches every script that the project has now: shell and batch files, `Makefile`s, compose and Docker files, the scripts of each `package.json`, a script file that the command names. So it may ask once more than needed. It does not watch what a
  Python or Node program starts in turn, a `.py` or `.js` file that only a script ccx did not follow names (another package's, or a `.sh` that is run in a loop), the settings of a tool (`pytest.ini`, `.npmrc`), files that Git ignores because they are built, or, in a very large project, scripts behind the first 100,000 names. Finding none is said as that: there may be one that ccx does not recognise, such as a script of your own.
  A command that you did not click is never run by this page. An AI that ccx sent, or a page that an AI opened, gets no button, and a
  job cannot change the command it is tested with. What is clicked is kept in ccx's own folder (`state/project-tests`), not in the project: an AI with your
  rights on this computer could write there, as with every yes that ccx keeps, so each plan shows the command. The tests themselves belong to the
  project, and a job may change them. A job done in a copy of the project has no `.venv` or `node_modules` there, so a command that needs one fails and says so;
  and a change of yours that is not committed is missing there: when it is in one of those scripts, the command is not run, and the page says why.
  Without a command nothing is tested, and
  a change is reviewed even when it is small, up to 20 such reviews a day (`[review] weak_daily`), unless you say "no review".
- **Files:** paste a screenshot, drop files on the page or pick them, 20 MB each and 100 MB together. When the job starts they are put into `.ccx/attached/` of its
  project, which Git does not see, and the task names them there, so an AI that takes over finds them too. Nothing deletes them: that is
  up to you. A text file that looks like it holds a key is not taken until you say it holds none. What is not plain text (pictures, PDF,
  Office files, archives) is not looked through, nor is a text after its first 2 MB.
  Whether each real AI can open them there has not been tried.
- **Five lists:** waiting for you, in progress, in review, stopped or not right yet, finished. Above them, what each AI is doing and what is left
  of its quota, when that would be used up at this pace, and what today cost.
- **When it is done:** first how sure it is, then what the AI says it did, which files changed, what the reviewer found, and how it was checked. The changed lines, its answer, the check and the review are one click away as they are.
  *Reviewed* means just that: another company's AI reviewed it and passed it. Whether tests ran, and passed, stands on its own below;
  when none ran, it says so. With `[check] sensitivity = "reach"` it also says whether the tests fail without the change;
  when they do not, the job reads *Not verified*, whoever reviewed it, until you accept it.
  *Only its own word* and *not reviewed yet* are said as plainly. Then accept, ask for more, or undo
  (and bring back what was undone). A result that changed since you looked is not accepted; the page shows it again.
- **Its plan first:** the AI only says what it would do and touches no file; one click lets it go on and change things.
- **When one of them asks you something** it comes first. Click an option, or *Answer it* and write a line, and it goes on; for a piece in the
  queue the answer is kept until the queue runs on. What cannot be answered on this page (signing in, a higher cap, what only you may
  decide) shows what to do yourself.
- **When one that may only read has to change files** it says what, and you pick *Let it change the files* or *Not needed*. Words alone never
  let it.
- **Stop** one piece, one project or everything. *Stop and say something* stops it and asks what should be different; there, and in *Ask for
  changes*, another AI can be picked to go on. A sentence cannot reach an AI while it works: it has to be stopped first.
- English and Chinese, light and dark, and phone width. Where the Chinese page has no sentence of its own for something that went wrong, it shows the English one and
  calls it that.

A text that looks like it holds a key or a password is refused before a job is made of it, until you take it
out or say that it is none. Only the usual shapes are known: a password that looks like a word is not noticed.

## What it is not

- **It does not choose or start an AI by itself.** The page and its server part (`ccx/chatdesk.py`) make a
  request of what was typed and clicked, and pass it on. Deleting every page of `ccx ui` leaves the command line and the job tools working
  (`tests/test_ui_taken_out.py`). One file of `ui_static` has to stay, `strings.json`: the command line's own hints
  are read from it too.
- **It is not remote yet.** It listens on this machine only, with the same access token and request checks as the other
  `ccx ui` pages; keep its link to yourself. The page itself names no address, so it can be served another way later.
- **It does not check who you are yet.** The page shows where such a check stands (yours to click, being asked, refused); on
  the made-up data it only pretends. The check itself belongs to the computer, never to the page. While
  `ui.agent_friendly` is on (an AI may be clicking here), starting, going on, answering, accepting and undoing are refused: use the command line.
  A page that an AI ccx started has opened counts as that AI, not as you: it shows that AI's project only, and starting,
  going on, answering and undoing are refused.

## Behind it

The page asks and acts only through `POST /api/v1/<call>`, the [shared interface](api.md); its *Overview* button is a link to that page, which its own server starts (`/overview`); a file goes to the page's own server first
(`POST /api/attach`, `ccx/chatdesk_files.py`), which keeps it in memory until the job starts. What you say is turned into a plain request here, on the page's side
(`ccx/chatdesk_hear.py`), and what is unclear is asked here; ccx itself gets "this task, by that AI" and hears no sentences.
It uses all twelve calls: `look`, `changes`, `job`, `text`, `plan`, `start`, `go_on`, `stop`, `accept`,
`undo`, `answer`, `confirm`. It shows only the buttons a job's `can` allows, and shows a word it does not know as "cannot tell".

`chatdesk.Page` stands in front of the interface and has the same `call(name, args)`. With `--demo` the made-up one
(`ccx/chatdesk_sample.py`) stands behind it instead, held to the same specification.
