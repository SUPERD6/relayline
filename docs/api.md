# One interface

English · [中文](api.zh.md) · Version 1. **On trial**: the command line and the server of `ccx ui` answer it, and it may still
change.

The command line, the MCP tools in an AI's conversation and the web page are to ask ccx, and have it do things, through this one
interface (how far that is: "Not there yet"). So what became of a job, who did it, what it cost and how sure the result is read the same in all three. A page that
breaks or gets old is replaced; the interface stays.

| What for | Calls |
|---|---|
| Give out work | `plan`, `start`, `go_on` |
| See how it goes | `look`, `job`, `text` |
| Hear what is new | `changes` |
| Stop | `stop` |
| What only you decide | `answer`, `accept`, `undo`, `confirm` |

| From | How it is called |
|---|---|
| Command line | `ccx api v1 look '{"lane": "doing"}' --trial`. `-` reads arguments from standard input. Exit 0 for success, 4 for a pending decision (`done.did` is false), 1 for failure. Exits 2 and 3 are command errors outside the v1 format |
| Web page | `POST /api/v1/look` with JSON including `"trial": true` and the page's key in `X-CCX-Token`. Send JSON from the same origin. For HTTP 200 check `ok` |
| MCP | Not connected yet. The four tools stay as they are ([mcp-jobs](mcp-jobs.md)) and will be on top of the same calls: `ccx_run` is `plan` with `start`, or `go_on` when it follows a job; `ccx_show` is `look`, `job` and `changes`; `ccx_decide` is `stop` and `accept`; `ccx_note` is not part of it |

## Compatibility of existing reads

Compare the same caller, project and time range. The [v1 reads](../ccx/apiread.py) share code between CLI and page.
The older [commands](../ccx/commands/ui.py), [page responses](../ccx/ui.py) and [MCP tools](mcp-jobs.md) keep their own formats.
Use `ccx ui --workbench` for `GET /api/workbench`. The workbench serves neither panels nor v1.

| Read | Existing CLI and page | MCP today | Comparison with v1 |
|---|---|---|---|
| Projects | [`ccx projects`](../ccx/commands/projects.py) lists the local catalog, hiding closed projects by default. `GET /api/data` groups work under `projects` and samples quiet projects in `others`. | No project list. | `look` with `only: ["projects"]` also finds projects from jobs. Match folders where available. Workbench project `key` and v1 `id` differ. |
| Status | `ccx now --json` lists current project `items`, including checkpoints, sessions and pull requests. The overview and workbench both list `asks`. | `ccx_show` lists jobs that still need attention in the bound project, including some stopped or failed jobs, and notes for the caller. The separate [handoff tool](mcp-handoff.md) `ccx_progress` counts only open checkpoints. | Compare individual `look` rows (`jobs`, `needs`). Totals cover different work. `ccx_show` with `id` can say `done` without independent review. In v1 `job`, `done` requires `proof: reviewed`. |
| Changes | `ccx ui --changes` pages through new rows and changes to decisions, checks and files. It shares this machine's last look with [workbench](workbench.md) `tasks[].changed`. `--reader NAME` uses separate receipts. | With `since`, `ccx_show` reports the latest state it observed for each changed job and any new notes for the caller. | [`changes`](#changes) gives current job rows and parts to reread (`again`). Both calls notify you of changes. Several updates to one job can appear as a single row. Neither guarantees a complete event history. |
| Read a panel | No panel command. [`ccx quota`](../ccx/commands/delegation.py) reports `windows`. `GET /api/quota` and the overview share `quota` rows. Only `GET /api/panel/quota` gives the [panel](panels.md) format. | No panel. `ccx_show` with `part: "agents"` reports availability. | No panel call. For the same vendor and window, `used` is the fraction used. `look` gives percent left in `agents[].quota[].left_pct` when known. |

For one job, the optional `data.steps` in the [`job`](#job) response lists only the steps on record.
Keep MCP and v1 cursors separate. Send each interface's own `upto` back as `since`. Neither advances the workbench position.

In v1 an AI sees project and job rows only for its own project. For a person, `look.project` filters jobs and needs, leaving projects,
quota and spending unfiltered. For changes since a v1 read, pass the `upto` from `look` to `ccx api v1 changes '{"since":"<upto>"}' --trial`
or `POST /api/v1/changes` with `"trial": true`. Keep the same project filter. The workbench and `--changes` use `--project` and `--days` instead.

| Case | What to check |
|---|---|
| Normal | A successful read exits 0 on the CLI. Separate v1 `ok` from delivery (`state`), checks (`check`), independent review (`review`) and the recorded acceptance decision (`taken`). Both the person and the lead AI can make that decision. `taken` alone does not identify who made it. |
| Empty | No catalog gives `projects: []` and `next`. No news gives v1 `jobs: []`, `again: []`, `more: false`. MCP can return just `upto`. With all sources `empty`, the panel returns `ok: true`, `state: unknown`. |
| Partial | Keep usable rows. Check `incomplete` in `now` and workbench, `unreadable_lines` in the overview, `unread` in `look` and `partial` or `unreadable` in panel `data.sources`. A missing checkpoint count (`counts: null`) means unavailable. |
| Stale | An obsolete v1 cursor triggers a reread via `again`. A stale event ID with `--reader NAME --ack EVENT_ID` gives `mark_error: UnknownEvent`, exit 1. From the moment in `resets_at` on, a reading of the previous window gives `used: null`, in cached rows of `/api/quota` and `/api/data` too. Their `stale` flags age only, so `used: null` can come with `stale: false`. Panel `stale` means reuse with the original `as_of`. Such a snapshot keeps the `used` it was taken with, so treat that as unknown once `resets_at` has passed. |
| Refused | Bad CLI syntax exits 2. A v1 refusal gives `ok: false` and `error.code` (CLI 1, HTTP 200). A wrong page token gets 403, an unknown panel 404. Rejected `ccx_show` calls set `isError` with `error` in the JSON text. |
| Damaged | For a truncated catalog `ccx projects` [exits 3](../ccx/cli.py) with `error`. `look` can list `projects` in `unread` and still show jobs. With `baseline: unreadable`, `--changes` lists by time without marking rows new. The panel can return HTTP 200 even on failure. Check `state` (`loading` or `read_error`) and `why_code` (`timeout`, `read_error`, `bad_shape`, `config`). No v1 mapping exists. |

## Rules for who writes against it

1. **Missing means not known.** A field marked "may be missing" that is not there is unknown or does not apply: never 0, "no" or "fine".
   `look` names in `unread` the parts in which something could not be read: there a job or a sum may be missing. A job sent to the background a moment ago is in `starting`, not in `jobs`.
2. **Pass over fields you do not know; take a word you do not know as "cannot tell".** More will be added. An unknown `proof` or
   `review` is never shown as reviewed. The other way round ccx is strict: it turns down an argument it does not know.
3. **`lane`, `can` and `proof` are all a list needs**: where a row goes, which buttons it has, how sure the result is. ccx worked them out
   from its records, for the one who asks. Only `proof` may turn a row green; `state`, `check` and `review` are there to explain it. A `check`
   that passed may never have touched the lines that changed, and a job that only its own AI calls finished is `said_done`, not `done`.
4. **What does something takes a `request_id`**, a new one for each wish. When no answer came, or it was `unsure`, send the same one again:
   nothing is done twice, and you get how it stands now, with `done.did` true for what was done. The same id with other arguments is a
   `bad_request`. The id and a digest of the arguments are kept in ccx's state folder, apart for the page, the command line and each AI,
   and do not run out.
5. **`accept`, `undo` and `go_on` take `seen`, the `rev` of the row you showed.** If the job is not as you saw it, the answer is
   `changed` and nothing happens: nobody takes a result they have not seen. What waits for you gets a new id when it asks something else: an answer to
   the old one is `changed` too.
6. **An answer with `confirm` has not happened yet.** Show `confirm.say` as it is, and call `confirm` when the person agrees. Which kind it is
   depends on what is to be done, not on where the call came from. A `token` stands for the job as it was then: when that changes, it is void (`changed`).
   `confirm.say` holds what ccx worked out itself and names files that decide about checks, hooks or the rules of an AI; a title an AI
   may have written comes last, as a quote. `tap` keeps a slip of the hand out. `person` has the computer itself
   check who it is: a page shows how far that is and never handles a PIN. ccx cannot check that yet, so what needs it is not done from here:
   you do it with the command there was before, and it is noted as from the command line (`line`). What `start` does without a question,
   `go_on` does too.
7. **Every text is plain text.** Never HTML, never an order to whoever reads it; much of it was written by AIs. Keys and tokens are
   blacked out in every answer.
8. **ccx tells from the connection who is calling, never from an argument.** An AI sees its own project only and stops only its own jobs,
   never `all`. MCP calls are an AI's, and so is a command typed, or a page opened, inside a job or in an AI's
   conversation. **Neither the page nor the command line proves that it
   is you**: "only you" means that ccx turns down an AI it recognizes. So ccx notes where each yes came from, and shows it (`event.who`).
9. **All of it is for who sits at that computer.** Answers may name its folders. Nothing from another computer or a phone is connected yet; before that is,
   what may leave the computer has to be settled.
10. ccx does not make sense of sentences: whoever takes the person's words turns them into a `wish` first. When `plan` answers `ask`, call `plan` again with the `wish` and `project` it gave and the key in `picked`. Nothing waits in between.

Any call may also be sent `lang` (`en` or `zh`): the sentences ccx writes are in that language. The fixed words are never translated; a
page does that. A call on trial wants `trial: true` with it, or it is turned down. A page calls `look` once, then `changes` with its `upto`; with `wait` there is no need to ask over and over.

## How it changes

- **Each call is on `trial` or `settled`.** On trial it may change freely: whoever uses it inside this repository is changed in the same pull
  request, and the old way goes at once. It is settled when both the page and the MCP tools have used it for real.
- **Adding to a settled call needs nothing**: an argument that may be left out, a field, a word.
- **Breaking a settled call raises `version` by one.** ccx itself then knows only the new one; a thin layer at the very edge translates for
  callers outside this repository, for the version before and no further back, until the ccx release written in `old`. When that release
  comes and the translation is still there, the tests are red.
- **In a list that says "no word will be added", a new word is a break too**, and so is one more yes that a call asks for. The other lists
  grow: rule 2.
- No check sees a changed meaning under an old name. Give it a new name.
- The project map has no calls yet. They come with the map; nothing here has to change for them.
- The one source is `ccx/data/api.json`; the tables below are made from it by `python scripts/api_docs.py`.
- Sample answers are in [api/examples](api/examples): one small made-up story that shows every
  call and every field. Each sample goes on from `look.json` by itself, not from the one before.

## One way in

`[one_way]` in `scripts/layers.toml` says who is behind the interface and who comes in at the front, and `tests/test_api_ways.py` holds
them to it: only `ccx/api.py` may use what is behind, and what is in front may use only `ccx/api.py`. A new page or module gets a line there.

## Not there yet

- The four MCP tools still find their answers themselves. Starting, stopping and going on are the same code already; what an AI is told is
  not. `plan`, `start` and `go_on` answer an AI `not_built` here.
- Pieces of a queue that have not begun are not in the list; what they ask you is.
- A job done in a copy comes into your project folder as uncommitted changes when you take it: committing them is up to you.
- `undo` takes back a job as a whole, over all its rounds and AIs, or everything it brought in from a copy. When somebody committed or
  edited in between, it takes back what came after that; its question says what stays. What was changed since in other lines of the
  same files stays too; in the same place, and it answers `cannot` and touches nothing. A job that you accepted, had changed and accepted
  once more goes out from the last round back, all of them or none, and `back` brings all of them in again.
  When ccx was killed while a later round came in over one that was there already (or while `back` brought them in), `can` has only `accept`: that finishes it, and then all of it can go out.
  When the note of an earlier accept is damaged or gone, `in_folder` is `unknown`, `can` has neither `accept`, `undo` nor `bring_back`, `heed` says why, and both calls answer `cannot` with the name of the note.
- What git merged into the project (a piece of a queue, or `ccx q accept`) is not taken back here: the answer names `ccx undo RUN`,
  which does it in a terminal with one new commit. The row then says `undone`, and to have it back you revert that commit.
- `back` brings back only what was undone from here, not what `ccx undo` undid, and does not stage the files again. If ccx is killed
  just as an undo ends, `back` is not offered either; killed while `back` puts files into the folder it worked in, the row does not tell; the files are then still under `.ccx/undo/`.
- What git ignores, and a repository inside the project, is not brought in from a copy: a repository inside is named and turned down,
  ignored files stay in the copy without a word.
- Taking a piece of a queue merges its branch, which is a commit, and may take minutes: when the answer is `unsure`, send the same again.
- A review that is only owed or comes later has no words of its own yet; it reads as `not_reviewed`.

<!-- from ccx/data/api.json: python scripts/api_docs.py -->

## The calls

| Call | Kind | Who may | Stage | Meaning |
|---|---|---|---|---|
| [`look`](#look) | asks | anyone | trial | The first page: what each AI does, quota, spending, the list, what waits for you. No model is asked |
| [`changes`](#changes) | asks | anyone | trial | What is new since then. After one `look`, this is enough to keep a page right |
| [`job`](#job) | asks | anyone | trial | One job in full |
| [`text`](#text) | asks | anyone | trial | A long text of a job, a part at a time |
| [`plan`](#plan) | asks | anyone | trial | From what you want to what would happen. Nothing starts |
| [`start`](#start) | does | anyone | trial | Start exactly what the plan showed. If that is not possible any more, or its time is over, the answer is `changed` and nothing starts. When the rules want your yes, your own call gets `confirm`; an AI's call gets a job that waits, with a `need` |
| [`go_on`](#go_on) | does | anyone | trial | Go on with a job: corrections, one more sentence, or another AI. It keeps its id; the ids ccx gave the later rounds mean the same job. Changing files, another AI, another reviewer or another check goes by the same rules as `start`. What was said when it began holds for all of it: who takes no part, who reviews, what checks it. What you say now goes before that, and an AI you name in `to` takes part again. A job that is at work answers `cannot`: what you say cannot reach it before it ends, and ccx does not pretend it did. Stop it first, then go on with what you say. A later version may let it through |
| [`stop`](#stop) | does | anyone | trial | Stop a job, a project's jobs, or all; those that wait for another job too, and lists (`ccx q`) with their project. What was stopped does not go on by itself later either. Never asks for a check of the person. Every job meant is in exactly one of the three lists |
| [`accept`](#accept) | does | anyone | trial | Take a result, or turn it down. What was done in a copy comes into your project folder; nothing is ever pushed. From an AI it is only a view (`views`): nothing is taken or moved |
| [`undo`](#undo) | does | only you | trial | Take a job's changes back. They are kept aside first; `back` brings them back |
| [`answer`](#answer) | does | only you | trial | Answer something that waits for you |
| [`confirm`](#confirm) | does | only you | trial | Your yes to what was shown |

<a id="look"></a>

### look

The first page: what each AI does, quota, spending, the list, what waits for you. No model is asked.

you send:

| Field | Type | Meaning |
|---|---|---|
| `only` | `list:word:list`, may be missing | Only these parts; missing: all |
| `project` | `id`, may be missing | Jobs and needs of this one only; quota and spending stay for all |
| `lane` | `word:lane`, may be missing | Jobs of this lane only |
| `before` | `text`, may be missing | The `more` of the last answer |
| `limit` | `number`, may be missing | Jobs at most: 30 when missing, 200 is the most |

you get:

| Field | Type | Meaning |
|---|---|---|
| `projects` | `list:project`, may be missing | Last used first |
| `agents` | `list:agent`, may be missing | The best placed to take work first, those not installed last |
| `spend` | `spending`, may be missing | Today |
| `jobs` | `list:job`, may be missing | By lane, newest first in each |
| `counts` | `counts`, may be missing | For the same project |
| `more` | `text`, may be missing | There are more jobs: send it as `before` |
| `needs` | `list:need`, may be missing | Oldest first |
| `upto` | `text` | Where `changes` goes on from |
| `unread` | `list:word:list`, may be missing | Something in these parts could not be read: what is there may not be all |
| `starting` | `list:beginning`, may be missing | Sent to the background a moment ago and not in `jobs` yet; ten minutes at most |

It may be turned down with: `bad_request`, `not_allowed`, `unreadable`, `not_built`, `not_found`, `changed`, `cannot`.

<a id="changes"></a>

### changes

What is new since then. After one `look`, this is enough to keep a page right.

you send:

| Field | Type | Meaning |
|---|---|---|
| `since` | `text` | The `upto` of the last answer |
| `project` | `id`, may be missing | Only this one |
| `wait` | `number`, may be missing | Seconds to wait for something, 0 when missing, 50 is the most |

you get:

| Field | Type | Meaning |
|---|---|---|
| `jobs` | `list:job` | Rows that changed in any way, as they are now, oldest change first |
| `again` | `list:word:list` | Parts of `look` that changed too: ask for these again. With `jobs` in it, a job is gone or `since` was too old: ask for the list again as well |
| `upto` | `text` | Send it next time |
| `more` | `flag` | Ask again at once |

It may be turned down with: `bad_request`, `not_allowed`, `unreadable`, `not_built`, `not_found`, `cannot`.

<a id="job"></a>

### job

One job in full.

you send:

| Field | Type | Meaning |
|---|---|---|
| `id` | `id`, may be missing | Which |
| `request_id` | `text`, may be missing | Yours, a new one for each wish; ccx keeps it apart for each caller |

you get:

| Field | Type | Meaning |
|---|---|---|
| `job` | `job` | Its row |
| `asked` | `text`, may be missing | What was asked for, as it was said |
| `said` | `text`, may be missing | What the AI says it did: its word, not proof |
| `problem` | `text`, may be missing | Why it did not work |
| `heed` | `text`, may be missing | What else to know: it may have cost real money past a plan, an AI nobody has tried with a real account, a limit that did not hold, the remote's main branch that moved meanwhile or that nobody looked at, the note of an accept that is damaged or gone, files that an older ccx left out when it brought the rest in |
| `why_review` | `word:why_review`, may be missing | Why it was reviewed, or why not |
| `acceptance_hint` | `word:acceptance_hint`, may be missing | Suggested next step for the recorded work. Allowed actions still come from job.can. |
| `review_gap` | `flag`, may be missing | Whether the review needs attention before acceptance. A write needs a passing review, a recorded skip, or a passed check when no review was started or asked for. This hint leaves allowed actions unchanged. |
| `files` | `list:file`, may be missing | At most 200, `job.files` has the number; missing: not known, not none |
| `files_from` | `word:files_from`, may be missing | Where that list comes from |
| `check_ran` | `text`, may be missing | The check that ran |
| `reached` | `word:reached`, may be missing | Whether that check ran what was changed; missing when nobody looked (`[check] sensitivity = "reach"` has ccx look) |
| `findings` | `list:finding`, may be missing | Problems found, also the corrected ones. Empty: it was looked at and none was found. Missing: nobody looked |
| `reviewer_said` | `text`, may be missing | What the reviewer says |
| `views` | `list:view`, may be missing | What other AIs said to it |
| `steps` | `list:event`, may be missing | What happened, oldest first |
| `folder` | `text`, may be missing | The copy it worked in |
| `sessions` | `list:session`, may be missing | Its conversations, the last one first |

It may be turned down with: `bad_request`, `not_allowed`, `unreadable`, `not_built`, `not_found`, `cannot`.

<a id="text"></a>

### text

A long text of a job, a part at a time.

you send:

| Field | Type | Meaning |
|---|---|---|
| `id` | `id` | Which job |
| `what` | `word:text_of` | Which text |
| `from` | `text`, may be missing | `next` of the part before; missing: from the start |

you get:

| Field | Type | Meaning |
|---|---|---|
| `text` | `text` | At most 20,000 characters |
| `next` | `text`, may be missing | There is more: send it as `from`, as it is |

It may be turned down with: `bad_request`, `not_allowed`, `unreadable`, `not_built`, `not_found`, `cannot`.

<a id="plan"></a>

### plan

From what you want to what would happen. Nothing starts.

you send:

| Field | Type | Meaning |
|---|---|---|
| `wish` | `wish` | What you want. ccx takes it as it stands and does not listen to sentences: a page that lets you just say it makes a `wish` of that first. To change one thing, send the last answer's `wish` back with that thing changed or left out |
| `project` | `id`, may be missing | Which project; goes before what the task says |
| `open` | `id`, may be missing | The project the page has open: counts only when the task names none |
| `picked` | `text`, may be missing | The key you picked from `ask`, sent with the `wish` and `project` of that answer |
| `not_secret` | `flag`, may be missing | You looked: what was taken for a key is none. Not taken from an AI |

you get:

| Field | Type | Meaning |
|---|---|---|
| `wish` | `wish` | The wish, with what you picked |
| `project` | `id`, may be missing | Which project, when that is clear |
| `plan` | `plan`, may be missing | The line to show; missing: `ask` has to be answered first |
| `ask` | `need`, may be missing | It cannot be done as it stands (somebody or a model that is not here, one reviewing its own work), or the project is not clear: pick one and send `plan` again with `picked`. It is in no list and nothing waits for it |

It may be turned down with: `bad_request`, `not_allowed`, `unreadable`, `not_built`, `not_found`, `secret`, `cannot`.

<a id="start"></a>

### start

Start exactly what the plan showed. If that is not possible any more, or its time is over, the answer is `changed` and nothing starts. When the rules want your yes, your own call gets `confirm`; an AI's call gets a job that waits, with a `need`.

you send:

| Field | Type | Meaning |
|---|---|---|
| `plan` | `id` | Its id |
| `request_id` | `text` | Yours, a new one for each wish; ccx keeps it apart for each caller |

you get:

| Field | Type | Meaning |
|---|---|---|
| `done` | `done` | With the job |

It may be turned down with: `bad_request`, `not_allowed`, `unreadable`, `not_built`, `not_found`, `changed`, `secret`, `cannot`, `busy`, `unsure`. It may ask for a yes: `person`.

<a id="go_on"></a>

### go_on

Go on with a job: corrections, one more sentence, or another AI. It keeps its id; the ids ccx gave the later rounds mean the same job. Changing files, another AI, another reviewer or another check goes by the same rules as `start`. What was said when it began holds for all of it: who takes no part, who reviews, what checks it. What you say now goes before that, and an AI you name in `to` takes part again. A job that is at work answers `cannot`: what you say cannot reach it before it ends, and ccx does not pretend it did. Stop it first, then go on with what you say. A later version may let it through.

you send:

| Field | Type | Meaning |
|---|---|---|
| `job` | `id` | Which |
| `seen` | `text` | The `rev` you saw |
| `say` | `text`, may be missing | What to change; missing: go on where it stopped |
| `not_secret` | `flag`, may be missing | You looked: what was taken for a key is none. Not taken from an AI |
| `to` | `worker`, may be missing | Another AI or model; missing: the same one in the same conversation |
| `reviewer` | `worker`, may be missing | Another reviewer |
| `mode` | `word:mode`, may be missing | Another mode: read first, then write; missing: as the last round when that waits for an answer, only read and asked to change files, only read and was stopped at its question, or broke off and `say` is missing too; else as the work |
| `check` | `text`, may be missing | Another check, by its name |
| `request_id` | `text` | Yours, a new one for each wish; ccx keeps it apart for each caller |

you get:

| Field | Type | Meaning |
|---|---|---|
| `done` | `done` | With the job |

It may be turned down with: `bad_request`, `not_allowed`, `unreadable`, `not_built`, `not_found`, `changed`, `secret`, `cannot`, `busy`, `unsure`. It may ask for a yes: `person`.

<a id="stop"></a>

### stop

Stop a job, a project's jobs, or all; those that wait for another job too, and lists (`ccx q`) with their project. What was stopped does not go on by itself later either. Never asks for a check of the person. Every job meant is in exactly one of the three lists.

you send:

| Field | Type | Meaning |
|---|---|---|
| `job` | `id`, may be missing | This job. Give exactly one of the three; none is turned down, never read as all |
| `project` | `id`, may be missing | The jobs of this project |
| `all` | `flag`, may be missing | True: everything |
| `request_id` | `text` | Yours, a new one for each wish; ccx keeps it apart for each caller |

you get:

| Field | Type | Meaning |
|---|---|---|
| `stopped` | `list:id` | Have stopped |
| `stopping` | `list:id` | Asked, not ended yet |
| `failed` | `list:cannot_stop` | Were not stopped, or the one you named was over already; when everything is stopped, also those that were over before and of which a program still runs |

It may be turned down with: `bad_request`, `not_allowed`, `unreadable`, `not_built`, `not_found`, `cannot`.

<a id="accept"></a>

### accept

Take a result, or turn it down. What was done in a copy comes into your project folder; nothing is ever pushed. From an AI it is only a view (`views`): nothing is taken or moved.

you send:

| Field | Type | Meaning |
|---|---|---|
| `job` | `id` | Which |
| `seen` | `text` | The `rev` you saw |
| `ok` | `flag` | True: take it |
| `say` | `text`, may be missing | Why; needed when you turn it down |
| `request_id` | `text` | Yours, a new one for each wish; ccx keeps it apart for each caller |

you get:

| Field | Type | Meaning |
|---|---|---|
| `done` | `done` | With the job |

It may be turned down with: `bad_request`, `not_allowed`, `unreadable`, `not_built`, `not_found`, `changed`, `cannot`, `secret`, `busy`, `unsure`. It may ask for a yes: `person`.

<a id="undo"></a>

### undo

Take a job's changes back. They are kept aside first; `back` brings them back.

you send:

| Field | Type | Meaning |
|---|---|---|
| `job` | `id` | Which |
| `seen` | `text` | The `rev` you saw |
| `back` | `flag`, may be missing | True: take the undo back |
| `request_id` | `text` | Yours, a new one for each wish; ccx keeps it apart for each caller |

you get:

| Field | Type | Meaning |
|---|---|---|
| `done` | `done` | `say` names what could not be taken back |

It may be turned down with: `bad_request`, `not_allowed`, `unreadable`, `not_built`, `not_found`, `changed`, `cannot`, `busy`, `unsure`. It may ask for a yes: `tap`, `person`.

<a id="answer"></a>

### answer

Answer something that waits for you.

you send:

| Field | Type | Meaning |
|---|---|---|
| `need` | `id` | Which |
| `option` | `text`, may be missing | The key you picked; missing: `say` is the answer |
| `say` | `text`, may be missing | Words of your own |
| `not_secret` | `flag`, may be missing | You looked: what was taken for a key is none. Not taken from an AI |
| `request_id` | `text` | Yours, a new one for each wish; ccx keeps it apart for each caller |

you get:

| Field | Type | Meaning |
|---|---|---|
| `done` | `done` | With its job, if it has one |

It may be turned down with: `bad_request`, `not_allowed`, `unreadable`, `not_built`, `not_found`, `changed`, `secret`, `cannot`, `busy`, `unsure`. It may ask for a yes: `person`.

<a id="confirm"></a>

### confirm

Your yes to what was shown.

you send:

| Field | Type | Meaning |
|---|---|---|
| `token` | `text` | From `confirm`. With kind `person` the first one makes that computer ask; the next ones tell how it went |

you get:

| Field | Type | Meaning |
|---|---|---|
| `done` | `done` | How it stands now |

It may be turned down with: `bad_request`, `not_allowed`, `unreadable`, `not_built`, `not_found`, `changed`, `cannot`, `busy`, `unsure`. It may ask for a yes: `tap`, `person`.

## The objects

### `envelope`

What every answer comes in.

| Field | Type | Meaning |
|---|---|---|
| `version` | `number` | The version of the interface |
| `at` | `time` | When it was made |
| `stage` | `word:stage`, may be missing | Of the call. Missing: there is no such call |
| `ok` | `flag` | False: it was turned down, see `error` |
| `data` | `out`, may be missing | What the call gives, when `ok` |
| `error` | `problem`, may be missing | When not `ok` |
| `made_up` | `flag`, may be missing | Practice data: show that it is |

### `asked`

What may go with any call, next to its own arguments.

| Field | Type | Meaning |
|---|---|---|
| `lang` | `text`, may be missing | en or zh: the language of the sentences ccx writes; missing: your setting |
| `trial` | `flag`, may be missing | Send true with a call on trial, or it is turned down: so whoever leans on one can find it in their own code |

### `problem`

Why a call was turned down.

| Field | Type | Meaning |
|---|---|---|
| `code` | `word:error` | Which kind |
| `say` | `text` | One sentence |
| `next` | `text`, may be missing | What to do now |

### `project`

A project ccx knows.

| Field | Type | Meaning |
|---|---|---|
| `id` | `id` | Stays the same while the folder does |
| `name` | `text` | Short name |
| `folder` | `text`, may be missing | Its folder on this computer |
| `last_at` | `time`, may be missing | Last time something happened in it |
| `git` | `flag`, may be missing | Is it a Git repository |
| `open` | `number`, may be missing | Jobs not over |
| `here` | `flag`, may be missing | The page was opened in this one |

### `worker`

Who does or reviews something.

| Field | Type | Meaning |
|---|---|---|
| `agent` | `text` | claude, codex, antigravity, ...; more may come |
| `model` | `text`, may be missing | Missing: the account's own choice, or not known |
| `effort` | `text`, may be missing | How hard it thinks |

### `money`

API-equivalent dollars: an estimate, never a bill.

| Field | Type | Meaning |
|---|---|---|
| `usd` | `usd`, may be missing | Missing: not known, never 0 |
| `unpriced` | `number`, may be missing | Steps whose cost is not known, or not all of it: `usd` has only the part that is |

### `quota`

One quota window of one AI.

| Field | Type | Meaning |
|---|---|---|
| `minutes` | `number`, may be missing | Its length: 300, 10080, ...; missing: the tool does not say |
| `models` | `text`, may be missing | Only for this group of models |
| `left_pct` | `number`, may be missing | 0 to 100; missing: not known, also when it has started again since it was read |
| `resets_at` | `time`, may be missing | When it starts again |
| `old` | `flag` | Too old to go by |

### `agent`

One AI on that computer.

| Field | Type | Meaning |
|---|---|---|
| `agent` | `text` | Its name in ccx |
| `installed` | `flag` | Installed |
| `version` | `text`, may be missing | Its version |
| `signed_in` | `word:yes_no` | `yes` only when it answered itself or a job of it worked since; a login file alone is `unknown` |
| `usable` | `word:yes_no` | Can it take work now |
| `last` | `flag` | Used only when nobody else can: little quota left, or running out too fast |
| `why` | `text` | Why, in one sentence |
| `fix` | `text`, may be missing | What you can do about it |
| `back_at` | `time`, may be missing | When it can work again |
| `left_pct` | `number`, may be missing | What is left for the models ccx would use, 0 to 100: the tightest window that counts. Missing: not known |
| `quota` | `list:quota` | Empty: nothing is known, not nothing left |
| `models` | `list:text` | Models ccx would use |
| `doing` | `list:at_work` | What it is at now, reviews too |
| `handed_to` | `handover`, may be missing | While it cannot work: the last job that went to another AI |

### `at_work`

A job an AI is at.

| Field | Type | Meaning |
|---|---|---|
| `job` | `id` | Which |
| `title` | `text` | Its title |
| `part` | `word:part` | Does it or reviews it |

### `handover`

A job that changed hands.

| Field | Type | Meaning |
|---|---|---|
| `job` | `id`, may be missing | Which job; missing: the one this is in |
| `from` | `worker` | Who had it |
| `to` | `worker` | Who has it. When you had named the first one, say so: the rest was not done by the one you named |
| `named` | `flag`, may be missing | You had named the first one |
| `at` | `time`, may be missing | When |
| `why` | `text`, may be missing | Why |

### `job`

One job as a row of the list.

| Field | Type | Meaning |
|---|---|---|
| `id` | `id` | Stays the same through fix rounds and take-overs |
| `rev` | `text` | Changes when its state, files, check, review, `taken` or `undone` do, not with the time, the spending or somebody's quota; send it back as `seen` |
| `state` | `word:state` | What became of it |
| `lane` | `word:lane` | Where it is listed |
| `proof` | `word:proof` | How sure the result is |
| `title` | `text` | At most 80 characters; its id when nothing is known |
| `can` | `list:word:action` | What the one who asks may do now; show no other button |
| `project` | `id`, may be missing | Its project |
| `proof_why` | `text`, may be missing | Why that sure, in one sentence |
| `by` | `worker`, may be missing | Who does it, or did it last |
| `reviewer` | `worker`, may be missing | Who reviews or reviewed it, or is to |
| `asked_by` | `text`, may be missing | Who asked for it, by the name the records have: no proof |
| `mode` | `word:mode`, may be missing | May it change files |
| `check` | `word:check` | The check |
| `review` | `word:review` | The review |
| `spent` | `money` | So far, with reviews and the AI's own helpers |
| `cap` | `usd`, may be missing | Its spending cap |
| `changed_at` | `time`, may be missing | ccx last noticed a change in this row. The first look of all, and the first after an update of ccx, can find one in every row: for when a job ended, take `ended_at` |
| `started_at` | `time`, may be missing | It began |
| `ended_at` | `time`, may be missing | It ended |
| `step` | `text`, may be missing | What is being done now, one sentence from the records; no AI is asked for it |
| `stopping` | `flag`, may be missing | A stop was asked for and it has not ended yet |
| `moved` | `handover`, may be missing | The last change of hands |
| `need` | `id`, may be missing | What waits for you |
| `files` | `number`, may be missing | How many files it changed |
| `in_folder` | `word:yes_no`, may be missing | Are all its changes in your project folder; `no`: the last ones are in a copy until you take it, or were taken back |
| `taken` | `word:taken`, may be missing | What you said to it |
| `undone` | `flag`, may be missing | You took its changes back, all of them: do not show them as there. Were some left, this stays away, `in_folder` stays `yes` and a step names them |
| `as_before` | `flag`, may be missing | Goes with `undone`: nothing is left of the work, and every file that was put back was compared: it is byte for byte as it was before. Files that git ignores are not looked at. Without this flag do not say so; a step names files whose line ends may differ |

### `need`

One thing that waits for you.

| Field | Type | Meaning |
|---|---|---|
| `id` | `id` | Its number |
| `kind` | `word:need` | What kind |
| `ask` | `text` | The question, one sentence |
| `options` | `list:option` | What you can pick and nothing else, with the call `answer`; empty: see `in_words` |
| `in_words` | `flag`, may be missing | The call `answer` takes your own words for it (yours, not an AI's). Missing, and no `options`: it cannot be answered from here, see `yourself` |
| `project` | `id`, may be missing | Its project |
| `job` | `id`, may be missing | Its job |
| `since` | `time`, may be missing | Since when |
| `why` | `text`, may be missing | What it is about |
| `yourself` | `text`, may be missing | The step only you can take, and where |

### `option`

One answer you can pick.

| Field | Type | Meaning |
|---|---|---|
| `key` | `text` | Send this back |
| `say` | `text` | What it says |

### `wish`

What you want.

| Field | Type | Meaning |
|---|---|---|
| `task` | `text` | The job itself, without who is to do it |
| `to` | `worker`, may be missing | Who does it |
| `reviewer` | `worker`, may be missing | Who reviews. The same company as `to`: `plan` asks, it does not just go without a review |
| `no_review` | `flag`, may be missing | No review by another AI; not taken from an AI |
| `not_these` | `list:text`, may be missing | AIs that take no part |
| `split` | `flag`, may be missing | Divide it, or do not |
| `pace` | `word:pace`, may be missing | What matters most |
| `mode` | `word:mode`, may be missing | May files change |
| `check` | `text`, may be missing | The name of a check you registered, never a command |
| `tell_first` | `flag`, may be missing | It says what it means to do and waits for your yes |

### `tests`

The command that tests the project. It runs only once the person clicked it, and only while the project makes the same of it.

| Field | Type | Meaning |
|---|---|---|
| `state` | `word:tests` | How far that is |
| `cmd` | `text`, may be missing | The command itself |
| `means` | `text`, may be missing | What the project's files make of it: the script of package.json, the lines of the Makefile |
| `files` | `list:text`, may be missing | Files that it runs or reads as a whole, such as a script. When one changes it has to be clicked again, except for what Git ignores because it is built |
| `all_scripts` | `flag`, may be missing | ccx cannot follow it to the end: every script that the project has now counts as well (shell and batch files, Makefiles, compose and Docker files, the scripts of package.json and its like) |
| `moved` | `list:text`, may be missing | With `changed`: what is not as it was clicked |
| `where` | `text`, may be missing | The file it was found in |
| `ask` | `need`, may be missing | Click or write it, with the call `answer`, then `plan` again. It is in no list. Missing: whoever asks here cannot be told from an AI |

### `plan`

What would happen, before anything does.

| Field | Type | Meaning |
|---|---|---|
| `id` | `id` | Send it to `start` |
| `project` | `project` | Which project |
| `title` | `text` | The job in a few words |
| `mode` | `word:mode` | Will files change |
| `by` | `worker` | Who does it |
| `why` | `word:why` | Why this one |
| `why_say` | `text`, may be missing | The same in a sentence with its numbers |
| `reviewer` | `worker`, may be missing | Who reviews; missing: nobody, `why_review` says why |
| `why_review` | `word:why_review` | Why this one, or why nobody |
| `check` | `text`, may be missing | The check ccx runs when the work is done, by its name; missing: none, so ccx tests nothing itself |
| `tests` | `tests`, may be missing | The command that tests the project; there when files may change and the wish names no check |
| `cost` | `money` | Expected cost, without the review |
| `why_cost` | `word:why_cost` | Where that comes from, or why it is missing |
| `cost_low` | `usd`, may be missing | With `earlier`: a quarter of those runs cost less |
| `cost_high` | `usd`, may be missing | With `earlier`: a quarter of those runs cost more |
| `cost_runs` | `number`, may be missing | With `earlier`: how many runs, the latest ones; going on with a job is another run |
| `can_undo` | `word:yes_no` | Can it be taken back afterwards |
| `notes` | `list:word:note` | What you should know first |
| `same_as` | `id`, may be missing | With `same_running` or `same_done`: that job. Ask whether it is to be done once more |
| `until` | `time` | Not valid after this |

### `spending`

What today has cost, for all projects on that computer.

| Field | Type | Meaning |
|---|---|---|
| `day` | `text` | YYYY-MM-DD, on that computer's clock |
| `spent` | `money` | Everything ccx started today |

### `beginning`

A job that was sent to the background and has no record yet.

| Field | Type | Meaning |
|---|---|---|
| `id` | `id` | What it will be listed as |
| `project` | `id` | Its project; it may not be among `projects` yet |
| `gone` | `flag`, may be missing | Its process has ended without a record: look at what is there before it is sent again |

### `counts`

How many jobs are in each lane, also those not sent.

| Field | Type | Meaning |
|---|---|---|
| `needs_you` | `number` | Wait for you |
| `doing` | `number` | At work |
| `reviewing` | `number` | In review |
| `ended` | `number` | Over |

### `file`

One changed file.

| Field | Type | Meaning |
|---|---|---|
| `path` | `text` | In the project |

### `finding`

One problem a check or review found.

| Field | Type | Meaning |
|---|---|---|
| `say` | `text` | The problem |
| `found_by` | `worker`, may be missing | Who found it; missing: the check |
| `must` | `flag`, may be missing | Has to be corrected |
| `fixed` | `word:yes_no` | Was it corrected; `yes` only when a later check or review says so |

### `event`

One step of a job.

| Field | Type | Meaning |
|---|---|---|
| `what` | `word:step` | What happened |
| `who` | `word:who` | Where it came from |
| `say` | `text` | One sentence |
| `at` | `time`, may be missing | When |
| `by` | `worker`, may be missing | Which AI |
| `ok` | `flag`, may be missing | Did it go well; missing: does not apply or not known |

### `session`

A conversation it worked in.

| Field | Type | Meaning |
|---|---|---|
| `agent` | `text` | Whose |
| `id` | `text` | Its id there |

### `view`

What an AI said to a result; never your verdict.

| Field | Type | Meaning |
|---|---|---|
| `by` | `text` | Which |
| `ok` | `flag` | For or against |
| `say` | `text`, may be missing | Why |

### `done`

What came of a call that does something.

| Field | Type | Meaning |
|---|---|---|
| `did` | `flag` | It has happened. False only with `confirm`: not yet, it waits for your yes. What cannot be done is an `error` |
| `say` | `text` | One sentence |
| `job` | `job`, may be missing | The job as it is now |
| `confirm` | `confirm`, may be missing | What is still needed |

### `confirm`

A yes that is still needed.

| Field | Type | Meaning |
|---|---|---|
| `token` | `text` | Send it to `confirm`. It acts once; sent again it tells what came of it |
| `kind` | `word:confirm` | Tap or check. A `start` from the page never comes back with `tap`: the tap was the one on the plan |
| `state` | `word:confirm_state` | How far it is |
| `say` | `text` | Exactly what will happen |
| `until` | `time` | Not valid after this |

### `cannot_stop`

A job that was not stopped.

| Field | Type | Meaning |
|---|---|---|
| `job` | `id` | Which |
| `why` | `text` | Why |
| `yourself` | `text`, may be missing | How you stop it |

## The words

### `word:why`

Why this AI. Words may be added.

| Word | Meaning |
|---|---|
| `named` | you named it |
| `small` | a small job |
| `big` | a big or risky job |
| `read` | only reads |
| `best_placed` | has quota and did well at this kind |
| `only_one` | nobody else can work now |

### `word:acceptance_hint`

Advice before accepting a delivery. Words may be added.

| Word | Meaning |
|---|---|
| `ready` | ready for a decision |
| `verify` | check the evidence first |
| `coverage` | check which changes the tests cover |
| `edited_tests` | inspect changes to existing tests |

### `word:why_review`

Why this reviewer, or why nobody. Words may be added.

| Word | Meaning |
|---|---|
| `named` | you named it |
| `big` | a big change gets another company's review |
| `if_big` | a small change gets no review, a big one gets the reviewer named here |
| `no_check` | no check says whether it is right, so a small change is reviewed too |
| `always` | your settings have every change reviewed |
| `small` | a small change gets no review |
| `told_not_to` | you asked for no review |
| `read` | nothing is changed |
| `no_git` | the project is not in git, so ccx cannot show a reviewer what changed |
| `none_free` | nobody else can review it now |
| `same_company` | only the same company can: does not count as reviewed |

### `word:why_cost`

Where the cost comes from, or why there is none. Words may be added.

| Word | Meaning |
|---|---|
| `expected` | estimated from how hard the task looks |
| `earlier` | from what this model's last runs cost |
| `too_few` | too few earlier runs of this model to tell |
| `no_price` | ccx has no price for this model |

### `word:note`

What you should know before it starts. Words may be added.

| Word | Meaning |
|---|---|
| `quota_low` | the one you want has little quota left |
| `quota_out` | the one you want has none left |
| `signed_out` | nobody is signed in, on this computer, to the one that would do it |
| `first_change` | no AI has changed files in this project before; when you start it, you agree to that, and are not asked again for this project. AIs are told not to push; where it can, ccx also stops an ordinary git push, and it looks afterwards whether the remote's main branch moved. That is no wall |
| `first_typed` | no AI has changed files in this project before, and starting it from here does not show that it is you who agrees: it waits until you have typed the line that `start` answers |
| `no_undo` | it cannot be taken back afterwards |
| `cost_unknown` | its cost cannot be told |
| `not_split` | you asked to divide it: ccx cannot do that yet, one AI does all of it |
| `says_first` | it only says what it means to do and changes nothing; when you agree, go on from there |
| `same_running` | a job that was asked for in the same words is at work now: see `same_as`. Starting does it a second time, beside that one |
| `same_done` | a job was asked for in the same words within a day: see `same_as`. Starting does it once more |

### `word:pace`

What matters most to you this time. Words may be added.

| Word | Meaning |
|---|---|
| `fast` | soon |
| `cheap` | little spending |
| `best` | the best result |

### `word:part`

What an AI does in a job. Words may be added.

| Word | Meaning |
|---|---|
| `does` | does it |
| `reviews` | reviews it |

### `word:state`

What became of a job. Words may be added.

| Word | Meaning |
|---|---|
| `running` | in progress |
| `needs_the_person` | not started: something needs you first |
| `done` | over, and `proof` is `reviewed` |
| `said_done` | the AI at work calls it done, and that is not proven: `proof` says what is missing |
| `partial` | the AI says it did part of it |
| `blocked` | it could not go on, or it waits for your answer (see `need`) |
| `failed` | ended without a usable result |
| `check_failed` | the check did not pass |
| `review_found_problems` | the reviewer found problems and they are not corrected |
| `stopped` | stopped on request or by its cap |
| `interrupted` | its ccx process ended in the middle |
| `not_started` | nothing ran |
| `unreadable` | its record cannot be read: nothing else about it is certain |

### `word:lane`

Where a job is listed; also the order of the list. No word will be added.

| Word | Meaning |
|---|---|
| `needs_you` | it has a `need` |
| `doing` | an AI is at work on it |
| `reviewing` | being checked or reviewed |
| `ended` | over, taken or not |

### `word:proof`

How sure a result is. ccx works it out from its records, never from what an AI says. When two fit, the one further up counts. Words may be added.

| Word | Meaning |
|---|---|
| `not_yet` | not over |
| `unknown` | the records do not say |
| `unfinished` | it ended without being finished: stopped, broke off, blocked, partial or failed |
| `failed` | a check or a review found a problem that is not corrected |
| `not_tested` | not verified: the check that passed passes without the change too, whoever reviewed it (`reached` is `no`). Not a failure, and normal when the change is not meant to alter what the program does: look at it, then accept it. Or its check reports a failed test although the command ended well (`check` is `unconfirmed`): look at the failure. `proof_why` says which |
| `not_reviewed` | a change like this needs a review by another AI company and has none that counts, also when you asked for none, whatever the check says |
| `reviewed` | another company reviewed it and passed it. That says nothing of tests: `check` says whether any ran |
| `own_word` | no other company reviewed it: the AI that did it says so. `check` says whether a check passed, `reached` whether that ran what was changed |

### `word:reached`

Did the check that passed run what was changed? ccx takes the change out in a copy and runs it once more. Words may be added.

| Word | Meaning |
|---|---|
| `yes` | yes: without the change it fails |
| `no` | no: it passes without the change too |
| `unknown` | ccx could not tell |

### `word:check`

The check ccx ran itself. Words may be added.

| Word | Meaning |
|---|---|
| `not_yet` | there is one and it has not run yet |
| `passed` | passed |
| `self_checked` | passed, on tests the AI wrote itself |
| `unconfirmed` | it ended well, but it ran no test, nothing shows that one ran, or its report says that one failed: somebody looks before it counts |
| `weak` | passed, but it proves little |
| `failed` | failed |
| `broken` | the command tested nothing |
| `missing` | none was asked for |
| `unknown` | cannot tell |

### `word:review`

The review by another AI. Words may be added.

| Word | Meaning |
|---|---|
| `not_yet` | there will be one, or it is under way |
| `passed` | an AI of another company read the change and found no problem. Whether it ran anything is not recorded |
| `not_independent` | passed, but by the same company or by one that wrote part of it: counts as not reviewed |
| `part` | passed, but it saw only the last part of the change: what was changed before somebody edited or committed in between was not in it |
| `issues` | found problems |
| `skipped` | the rules did not ask for one (a small change, no change) |
| `not_run` | was due and did not run |
| `missing` | nobody was asked, and no rule skipped it |
| `unknown` | cannot tell |

### `word:yes_no`

Yes, no, or not known; never read the last as one of the others. No word will be added.

| Word | Meaning |
|---|---|
| `yes` | yes |
| `no` | no |
| `unknown` | not known |

### `word:mode`

May the job change files. No word will be added.

| Word | Meaning |
|---|---|
| `read` | changes no files |
| `write` | may change files |

### `word:need`

What waits for you. Words may be added.

| Word | Meaning |
|---|---|
| `look` | settings in the repository want a look first |
| `question` | the AI at work asks something. The answer goes back to it as words: it never permits anything |
| `out_of_quota` | nobody who could go on has quota left |
| `sign_in` | an AI needs you to sign in or set it up |
| `cap` | a job reached its spending cap |
| `only_you` | an AI asked for something only you may do: pick one of `options` where there are any; else `yourself` says what to do if you agree |
| `tests` | only in `tests` of a plan: which command tests the project. The person clicks it once |
| `unclear` | only in an answer of `plan`: it cannot be done as you want it, or the project is not clear |

### `word:tests`

What ccx knows of the command that tests a project. Words may be added.

| Word | Meaning |
|---|---|
| `agreed` | the person clicked it: it runs when the work is done |
| `changed` | the person clicked it, and the project makes something else of it by now: it does not run until it is clicked again |
| `found` | ccx found it and nobody clicked it: it does not run |
| `none` | none was found, which does not mean that there is none |

### `word:action`

What the one who asks may do with a job now. Words may be added.

| Word | Meaning |
|---|---|
| `stop` | stop |
| `accept` | accept |
| `go_on` | go_on |
| `undo` | undo |
| `bring_back` | undo with `back` |
| `answer` | answer |

### `word:taken`

What you said to a result. No word will be added.

| Word | Meaning |
|---|---|
| `yes` | you took it |
| `unreviewed` | you took it before it was reviewed; `review` says what came of that |
| `no` | you turned it down |

### `word:files_from`

Where a list of files comes from. Words may be added.

| Word | Meaning |
|---|---|
| `record` | ccx compared the folder before and after |
| `now` | how the folder is now: later edits may be in it |
| `own_word` | the AI's own list |

### `word:step`

One step of a job. Words may be added.

| Word | Meaning |
|---|---|
| `wrote` | an AI worked on it |
| `handed_over` | another AI took over |
| `checked` | ccx ran the check |
| `reviewed` | an AI reviewed it |
| `fixed` | corrected after a check or review |
| `stopped` | stopped or broke off |
| `taken` | you took it |
| `turned_down` | you turned it down |
| `undone` | taken back; `ok` false: not all of it |

### `word:text_of`

Which long text. Words may be added.

| Word | Meaning |
|---|---|
| `diff` | the change |
| `answer` | the AI's full answer |
| `check` | what the check printed |
| `review` | the full review |

### `word:list`

Parts of the first page. Words may be added.

| Word | Meaning |
|---|---|
| `projects` | projects |
| `agents` | agents |
| `spend` | spend |
| `jobs` | jobs |
| `needs` | needs |

### `word:confirm`

How your yes is given. No word will be added.

| Word | Meaning |
|---|---|
| `tap` | one tap on what is shown. It keeps a slip of the hand out, not an AI that works on this computer |
| `person` | the computer checks that it is you (PIN, finger, face) |

### `word:confirm_state`

How far a confirmation is. Words may be added.

| Word | Meaning |
|---|---|
| `yours` | send `confirm` |
| `asked` | the question is on the screen of that computer; send the same token again to hear how it went |
| `refused` | turned down: nothing happened |
| `not_built` | that computer cannot check it yet, so it is not done, and there is no command that does it instead |

### `word:error`

Why a call was turned down; nothing happened, except with `unsure`. Words may be added.

| Word | Meaning |
|---|---|
| `bad_request` | not written as described, or a request_id used before for something else |
| `not_found` | no such project, job or need |
| `not_allowed` | this caller may not do it |
| `changed` | it is not as you saw it any more: look again |
| `cannot` | it cannot be done as things are, `say` has why: the files were changed since, there is no copy, ... |
| `busy` | another change is under way: try again soon |
| `secret` | the text holds what looks like a key; it was not kept and not sent on |
| `unreadable` | a record cannot be read, or a job that was just sent has none yet: `say` tells which |
| `unsure` | it may have happened: send the same request_id again to hear |
| `not_built` | described here, not built yet |

### `word:who`

Where a step came from, as far as ccx can tell. It is no proof of who it was. Words may be added.

| Word | Meaning |
|---|---|
| `ai` | an AI |
| `ccx` | ccx itself |
| `page` | a click on ccx's own page |
| `line` | a command typed on that computer, by you or by an AI |
| `unknown` | not recorded |

### `word:stage`

May a call still change. No word will be added.

| Word | Meaning |
|---|---|
| `trial` | on trial: it may change with any release |
| `settled` | settled: what is there stays |

<!-- end -->
