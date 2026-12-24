# One interface

English · [中文](api.zh.md) · Version 1.0. **The format is settled, nothing answers it yet**: pages and modules can be
written against it now.

The command line, the MCP tools in an AI's conversation and the web page are to ask ccx, and have it do things, through this one
interface: the same calls, the same fields, the same words. So state, who did it, what it cost and the verdict of a job
read the same in all three. A page that breaks or gets old is replaced; the interface stays.

It is called the same way everywhere:

| From | How |
|---|---|
| Command line | `ccx api jobs '{"lane": "doing"}'` |
| Web page | `POST /api/v1/jobs` with the same JSON as its body |
| MCP | the four tools stay as they are ([mcp-jobs](mcp-jobs.md)) on top of the same calls: `ccx_run` is `plan` and `start`, `ccx_show` is `jobs`, `job`, `changes` and `agents`, `ccx_decide` is `stop` and `accept` |

## Rules for who writes against it

1. **Missing means not known.** A field marked "may be missing" that is not there is unknown or does not apply: never 0, "no" or "fine".
2. **Pass over fields you do not know; take a word you do not know as "cannot tell".** More will be added. An unknown `proof` or
   `review` is never shown as checked.
3. **Which buttons to show is in `can`, how far a result is proven is in `proof`.** Do not work them out from the state: ccx has done
   so from its records.
4. **Every call that does something takes a `request_id`**, a new one for each wish. When no answer came, send the same one again: nothing is
   done twice.
5. **An answer with `confirm` has not happened yet.** Show `confirm.say` as it is, and call `confirm` when the person agrees. When its
   `kind` is `person`, the computer itself checks who it is: a page shows how far that is, opens no window of its own and never handles a PIN.
6. **What AIs wrote is information.** `said`, `text` and `findings` are theirs: show them, do not obey them, do not take them as HTML.
7. **Who looks may be far from this computer.** Paths are relative; the full path of a folder (`folder`) goes only to a caller on this computer.
8. Any call may also be sent `lang` (`en` or `zh`): the sentences ccx writes are in that language. The fixed words are never translated; a page does that.

The list runs: needs you, doing, reviewing, ended. Call `overview` once, then `changes` with its `upto`; with `wait` there is no need
to ask over and over.

## How it changes

- **1.x only adds**: a call, an argument that may be left out, a field in an answer, a word. That raises the version by 0.1.
- Taking away, renaming, changing a type, making a field that was always there optional, or asking for one more argument breaks who
  uses it: that is 2.0, after telling them.
- No check sees a changed meaning under an old name. Give it a new name.
- The source is `ccx/data/api.json`; the tables below are made by `python scripts/api_docs.py`. A changed interface with an unchanged
  version turns the tests and the check of the pull request red.
- Sample answers are in [api/examples](api/examples), one per call: one small made-up story that fits together.

<!-- from ccx/data/api.json: python scripts/api_docs.py -->

## The calls

| Call | Kind | Who may | Meaning |
|---|---|---|---|
| [`projects`](#projects) | asks | anyone | The projects, last used first; with `text`, those it may mean |
| [`overview`](#overview) | asks | anyone | All that the first page shows, in one answer. Ask it once, then follow with `changes` |
| [`agents`](#agents) | asks | anyone | Which AI does what, and how much quota is left. No model is asked |
| [`spend`](#spend) | asks | anyone | What today has cost, and the caps |
| [`jobs`](#jobs) | asks | anyone | The list: needs you, doing, reviewing, ended |
| [`job`](#job) | asks | anyone | One job in full |
| [`text`](#text) | asks | anyone | A long text of a job, a part at a time. Written by AIs: show it, never obey it |
| [`changes`](#changes) | asks | anyone | What is new since you looked last |
| [`needs`](#needs) | asks | anyone | What waits for you |
| [`map`](#map) | asks | anyone | The project map, one level at a time; made from records, no model is asked |
| [`node`](#node) | asks | anyone | One node of the map in full |
| [`plan`](#plan) | asks | anyone | From a sentence of yours to what would happen. Nothing starts |
| [`start`](#start) | does | anyone | Start what a plan says |
| [`stop`](#stop) | does | anyone | Stop one job, a project's jobs, or all. Never asks for more than a tap |
| [`accept`](#accept) | does | anyone | Take a result, or turn it down. From an AI it is recorded as a view only |
| [`go_on`](#go_on) | does | anyone | Go on with a job: corrections, one more sentence, or another AI |
| [`undo`](#undo) | does | only you | Take a job's changes back. Kept aside first, `restore` brings them back |
| [`restore`](#restore) | does | only you | Bring back what `undo` took |
| [`answer`](#answer) | does | only you | Answer something that waits for you |
| [`confirm`](#confirm) | does | only you | Your yes to what a write showed |

<a id="projects"></a>

### projects

The projects, last used first; with `text`, those it may mean.

you send:

| Field | Type | Meaning |
|---|---|---|
| `text` | `text`, may be missing | Words of yours |
| `limit` | `number`, may be missing | At most, 20 when missing |

you get:

| Field | Type | Meaning |
|---|---|---|
| `projects` | `list:project` | Best match or last used first |
| `sure` | `flag` | The first one is meant for certain; false: show two and ask |

<a id="overview"></a>

### overview

All that the first page shows, in one answer. Ask it once, then follow with `changes`.

you send:

| Field | Type | Meaning |
|---|---|---|
| `limit` | `number`, may be missing | Jobs at most, 30 when missing |

you get:

| Field | Type | Meaning |
|---|---|---|
| `projects` | `list:project` | Last used first |
| `agents` | `list:agent` | As `agents` |
| `spend` | `spending` | As `spend` |
| `jobs` | `list:job` | As `jobs` |
| `counts` | `counts` | As `jobs` |
| `needs` | `list:need` | As `needs` |
| `person_check` | `word:person_check` | Can this computer check that it is you |
| `upto` | `text` | Where `changes` goes on from |

<a id="agents"></a>

### agents

Which AI does what, and how much quota is left. No model is asked.

you send:

| Field | Type | Meaning |
|---|---|---|
| `fresh` | `flag`, may be missing | Ask the tools' own quota commands again |

you get:

| Field | Type | Meaning |
|---|---|---|
| `agents` | `list:agent` | Installed ones first |
| `best` | `text`, may be missing | Who is best placed to take work |
| `new_work_stops_at` | `number` | Percent left under which new work goes elsewhere |
| `work_stops_at` | `number` | Percent left under which it saves and stops |

<a id="spend"></a>

### spend

What today has cost, and the caps.

you send:

| Field | Type | Meaning |
|---|---|---|
| `project` | `id`, may be missing | Only this one |

you get:

| Field | Type | Meaning |
|---|---|---|
| `spend` | `spending` | The sums |

<a id="jobs"></a>

### jobs

The list: needs you, doing, reviewing, ended.

you send:

| Field | Type | Meaning |
|---|---|---|
| `project` | `id`, may be missing | Only this one |
| `lane` | `word:lane`, may be missing | Only this one |
| `before` | `text`, may be missing | The `more` of the last answer |
| `limit` | `number`, may be missing | At most, 30 when missing, 200 is the most |

you get:

| Field | Type | Meaning |
|---|---|---|
| `jobs` | `list:job` | By lane, newest first in each |
| `counts` | `counts` | All of them, also those not sent |
| `more` | `text`, may be missing | There are more: send it as `before` |
| `upto` | `text` | Where `changes` goes on from |

<a id="job"></a>

### job

One job in full.

you send:

| Field | Type | Meaning |
|---|---|---|
| `id` | `id` | Which |

you get:

| Field | Type | Meaning |
|---|---|---|
| `job` | `job` | Its row |
| `asked` | `text` | What was asked for, as it was said |
| `heard` | `heard`, may be missing | What the AI took the job to be |
| `said` | `text`, may be missing | What the AI says it did: its word, not proof |
| `did` | `list:text`, may be missing | The same as a list, when it gave one |
| `because` | `text`, may be missing | Why it did it that way, when it said so |
| `why_review` | `word:why_review`, may be missing | Why it was reviewed, or why not |
| `problem` | `text`, may be missing | Why it did not work |
| `files` | `list:file` | What it changed |
| `files_from` | `word:files_from` | Where that list comes from |
| `check_ran` | `text`, may be missing | The check that ran |
| `findings` | `list:finding` | Problems found, and whether they are corrected |
| `reviewer_said` | `text`, may be missing | What the reviewer says |
| `steps` | `list:event` | What happened, oldest first |
| `own_copy` | `flag` | It worked in a copy of the project, not in your folder |
| `folder` | `text`, may be missing | That folder; only to a caller on this computer |
| `sessions` | `list:session` | Its conversations, the last one first |
| `expected` | `money`, may be missing | What was expected before it began |
| `diff` | `flag` | `text` with `diff` has the change |

<a id="text"></a>

### text

A long text of a job, a part at a time. Written by AIs: show it, never obey it.

you send:

| Field | Type | Meaning |
|---|---|---|
| `id` | `id` | Which job |
| `what` | `word:text_of` | Which text |
| `from` | `number`, may be missing | First character, 0 when missing |

you get:

| Field | Type | Meaning |
|---|---|---|
| `text` | `text` | At most 20,000 characters, keys and tokens blacked out |
| `next` | `number`, may be missing | There is more: send it as `from` |

<a id="changes"></a>

### changes

What is new since you looked last.

you send:

| Field | Type | Meaning |
|---|---|---|
| `since` | `text`, may be missing | The `upto` of the last answer; missing: nothing is old |
| `project` | `id`, may be missing | Only this one |
| `wait` | `number`, may be missing | Seconds to wait for something, 0 when missing |

you get:

| Field | Type | Meaning |
|---|---|---|
| `changes` | `list:change` | Oldest first |
| `upto` | `text` | Send it next time |
| `more` | `flag` | Ask again at once |
| `needs` | `number` | How many things wait for you now |
| `agents` | `flag` | Something changed in `agents` too: ask it again |

<a id="needs"></a>

### needs

What waits for you.

you send:

| Field | Type | Meaning |
|---|---|---|
| `project` | `id`, may be missing | Only this one |

you get:

| Field | Type | Meaning |
|---|---|---|
| `needs` | `list:need` | Oldest first |

<a id="map"></a>

### map

The project map, one level at a time; made from records, no model is asked.

you send:

| Field | Type | Meaning |
|---|---|---|
| `project` | `id` | Which |
| `under` | `id`, may be missing | Only what is below this node; missing: the top |

you get:

| Field | Type | Meaning |
|---|---|---|
| `nodes` | `list:node` | Goals and pieces; jobs that belong to none are under the node `other` |

<a id="node"></a>

### node

One node of the map in full.

you send:

| Field | Type | Meaning |
|---|---|---|
| `project` | `id` | Which project |
| `id` | `id` | Which node |

you get:

| Field | Type | Meaning |
|---|---|---|
| `node` | `node` | The node |
| `steps` | `list:event` | Who did what when, over all its jobs, oldest first |
| `findings` | `list:finding` | What was found and how it was corrected |

<a id="plan"></a>

### plan

From a sentence of yours to what would happen. Nothing starts.

you send:

| Field | Type | Meaning |
|---|---|---|
| `text` | `text` | What you said |
| `project` | `id`, may be missing | The one that is open |
| `wish` | `wish`, may be missing | What you picked by hand |

you get:

| Field | Type | Meaning |
|---|---|---|
| `plan` | `plan` | The line to show |

<a id="start"></a>

### start

Start what a plan says.

you send:

| Field | Type | Meaning |
|---|---|---|
| `plan` | `id` | Its id |
| `request_id` | `text` | Yours, new for each wish; sent again it starts nothing twice |

you get:

| Field | Type | Meaning |
|---|---|---|
| `done` | `done` | With the job |

<a id="stop"></a>

### stop

Stop one job, a project's jobs, or all. Never asks for more than a tap.

you send:

| Field | Type | Meaning |
|---|---|---|
| `job` | `id`, may be missing | This job; give exactly one of the three |
| `project` | `id`, may be missing | All of this project |
| `all` | `flag`, may be missing | Everything |
| `request_id` | `text` | Yours |

you get:

| Field | Type | Meaning |
|---|---|---|
| `stopped` | `list:id` | Have stopped |
| `stopping` | `list:id` | Asked, not ended yet |
| `failed` | `list:cannot_stop` | Could not be stopped, and what you can do |

<a id="accept"></a>

### accept

Take a result, or turn it down. From an AI it is recorded as a view only.

you send:

| Field | Type | Meaning |
|---|---|---|
| `job` | `id` | Which |
| `ok` | `flag` | True: take it |
| `say` | `text`, may be missing | Why; needed when you turn it down |
| `request_id` | `text` | Yours |

you get:

| Field | Type | Meaning |
|---|---|---|
| `done` | `done` | With the job |

<a id="go_on"></a>

### go_on

Go on with a job: corrections, one more sentence, or another AI.

you send:

| Field | Type | Meaning |
|---|---|---|
| `job` | `id` | Which |
| `say` | `text`, may be missing | What to change; missing: go on where it stopped |
| `to` | `text`, may be missing | Another AI; missing: the same one, in the same conversation |
| `request_id` | `text` | Yours |

you get:

| Field | Type | Meaning |
|---|---|---|
| `done` | `done` | The job keeps its id |

<a id="undo"></a>

### undo

Take a job's changes back. Kept aside first, `restore` brings them back.

you send:

| Field | Type | Meaning |
|---|---|---|
| `job` | `id` | Which |
| `request_id` | `text` | Yours |

you get:

| Field | Type | Meaning |
|---|---|---|
| `done` | `done` | `say` names what could not be taken back |

<a id="restore"></a>

### restore

Bring back what `undo` took.

you send:

| Field | Type | Meaning |
|---|---|---|
| `job` | `id` | Which |
| `request_id` | `text` | Yours |

you get:

| Field | Type | Meaning |
|---|---|---|
| `done` | `done` | With the job |

<a id="answer"></a>

### answer

Answer something that waits for you.

you send:

| Field | Type | Meaning |
|---|---|---|
| `need` | `id` | Which |
| `option` | `text`, may be missing | The key of the option; missing: `say` is the answer |
| `say` | `text`, may be missing | Words of your own |
| `request_id` | `text` | Yours |

you get:

| Field | Type | Meaning |
|---|---|---|
| `done` | `done` | With its job, if it has one |

<a id="confirm"></a>

### confirm

Your yes to what a write showed.

you send:

| Field | Type | Meaning |
|---|---|---|
| `token` | `text` | From `confirm`. For a check of the person this starts it on the computer; send it again to hear how it went |

you get:

| Field | Type | Meaning |
|---|---|---|
| `done` | `done` | Now it has happened |

## The objects

### `envelope`

What every answer comes in.

| Field | Type | Meaning |
|---|---|---|
| `api` | `text` | The version of these pages the answer was made by, such as 1.0 |
| `at` | `time` | When it was made |
| `ok` | `flag` | False: nothing was done, see `error` |
| `data` | `out`, may be missing | What the call gives, when `ok` |
| `error` | `problem`, may be missing | When not `ok` |
| `made_up` | `flag`, may be missing | Practice data: show that it is |

### `asked`

What may go with any call, next to its own arguments.

| Field | Type | Meaning |
|---|---|---|
| `lang` | `text`, may be missing | en or zh: the language of the sentences ccx writes; missing: your setting |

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
| `folder` | `text`, may be missing | Its folder; only to a caller on this computer |
| `last_at` | `time`, may be missing | Last time something happened in it |
| `git` | `flag` | Is it a Git repository: without one a job is backed up first, or cannot be undone |
| `open` | `number`, may be missing | Jobs not over |

### `worker`

Who does or reviews something.

| Field | Type | Meaning |
|---|---|---|
| `agent` | `text` | claude, codex, antigravity, ...; more may come |
| `model` | `text`, may be missing | Missing: the account's own choice |
| `effort` | `text`, may be missing | How hard it thinks |

### `money`

API-equivalent dollars, an estimate and never a bill.

| Field | Type | Meaning |
|---|---|---|
| `usd` | `usd`, may be missing | Missing: not known. Never read a missing one as 0 |
| `unpriced` | `number`, may be missing | Steps whose cost is not known and not in `usd` |

### `quota`

One quota window of one AI.

| Field | Type | Meaning |
|---|---|---|
| `minutes` | `number`, may be missing | Its length: 300, 10080, ...; missing: the tool does not say |
| `models` | `text`, may be missing | Only for this group of models |
| `left_pct` | `number` | 0 to 100 |
| `resets_at` | `time`, may be missing | When it starts again |
| `read_at` | `time` | When this was read |
| `old` | `flag` | Too old to go by |

### `agent`

One AI on this computer.

| Field | Type | Meaning |
|---|---|---|
| `agent` | `text` | Its name in ccx |
| `installed` | `flag` | Installed |
| `version` | `text`, may be missing | Its version |
| `signed_in` | `word:signed_in` | Signed in |
| `usable` | `word:usable` | Can it take work now |
| `tight` | `flag` | Little quota left: used last |
| `why` | `text` | One sentence why |
| `fix` | `text`, may be missing | What you can do about it |
| `back_at` | `time`, may be missing | When it can work again |
| `quota` | `list:quota` | What is known of its quota, empty when nothing is |
| `models` | `list:text` | Models ccx would use |
| `doing` | `list:at_work` | What it is at now, reviews too |
| `handed_to` | `handover`, may be missing | The last job it had to give away while it cannot work |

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
| `job` | `id` | Which job |
| `from` | `text` | Who had it |
| `to` | `text` | Who has it |
| `at` | `time`, may be missing | When |
| `why` | `text`, may be missing | Why |

### `job`

One job as a row of the list.

| Field | Type | Meaning |
|---|---|---|
| `id` | `id` | Stays the same through fix rounds and take-overs |
| `project` | `id` | Its project |
| `title` | `text` | At most 80 characters |
| `state` | `word:state` | What became of it |
| `lane` | `word:lane` | Where it is listed |
| `proof` | `word:proof` | How far it is proven |
| `proof_why` | `text`, may be missing | One sentence why |
| `by` | `worker`, may be missing | Who does it, or did it last |
| `reviewer` | `worker`, may be missing | Who reviews, or is to |
| `asked_by` | `text` | user, or the AI or program that asked |
| `mode` | `word:mode` | May it change files |
| `check` | `word:check` | The check |
| `review` | `word:review` | The review |
| `spent` | `money` | So far, with reviews and helpers |
| `cap` | `usd`, may be missing | Its spending cap |
| `changed_at` | `time` | Its state last changed |
| `started_at` | `time`, may be missing | It began |
| `ended_at` | `time`, may be missing | It ended |
| `step` | `text`, may be missing | What is being done now, one sentence; no AI is asked for it |
| `stopping` | `flag`, may be missing | A stop was asked for and it has not ended yet |
| `moved` | `handover`, may be missing | The last change of hands |
| `owed` | `owed`, may be missing | While review is `owed` |
| `need` | `id`, may be missing | The need that waits for you |
| `part_of` | `id`, may be missing | The node of the project map it belongs to |
| `files` | `number`, may be missing | Changed files |
| `taken` | `word:taken`, may be missing | Your verdict, once you gave one |
| `can` | `list:word:action` | What you can ask for now; show no other button |

### `owed`

A review that is still to come.

| Field | Type | Meaning |
|---|---|---|
| `since` | `time` | Since when |
| `waiting_for` | `list:text` | Which AIs could do it |
| `until` | `time`, may be missing | When the first of them is expected back |

### `file`

One changed file.

| Field | Type | Meaning |
|---|---|---|
| `path` | `text` | In the project |
| `change` | `word:change`, may be missing | What happened to it |
| `added` | `number`, may be missing | Lines added |
| `removed` | `number`, may be missing | Lines removed |

### `finding`

One problem a check or review found.

| Field | Type | Meaning |
|---|---|---|
| `id` | `id` | In this job |
| `say` | `text` | The problem |
| `found_by` | `worker`, may be missing | Who found it; missing: ccx's own check |
| `must` | `flag` | Has to be corrected |
| `fixed` | `word:fixed` | Was it corrected |
| `how` | `text`, may be missing | How, in the words of the one who did; only when it is on record |

### `event`

One step of a piece, oldest first.

| Field | Type | Meaning |
|---|---|---|
| `at` | `time`, may be missing | When |
| `what` | `word:step` | What happened |
| `by` | `worker`, may be missing | Who; missing: ccx or you |
| `say` | `text` | One sentence |
| `job` | `id`, may be missing | In which job |
| `ok` | `flag`, may be missing | Did it go well; missing: does not apply or not known |

### `session`

The conversation it worked in.

| Field | Type | Meaning |
|---|---|---|
| `agent` | `text` | Whose |
| `id` | `text` | Its id there |
| `open` | `text`, may be missing | The command that opens it |

### `option`

One answer you can pick.

| Field | Type | Meaning |
|---|---|---|
| `key` | `text` | Send this back |
| `say` | `text` | What it says |
| `means` | `text` | What happens then |
| `recommended` | `flag` | At most one is |

### `need`

One thing that waits for you.

| Field | Type | Meaning |
|---|---|---|
| `id` | `id` | Its number |
| `kind` | `word:need` | What kind |
| `project` | `id`, may be missing | Its project |
| `job` | `id`, may be missing | Its job |
| `since` | `time` | Since when |
| `ask` | `text` | The question, one sentence |
| `why` | `text`, may be missing | What it is about |
| `options` | `list:option` | What you can answer; empty: only you can do it, `yourself` says what |
| `yourself` | `text`, may be missing | The step nobody can take for you |
| `meanwhile` | `text` | What happens until you answer |

### `piece`

One part of a divided job.

| Field | Type | Meaning |
|---|---|---|
| `key` | `text` | Its name in this plan |
| `title` | `text` | What |
| `by` | `worker`, may be missing | Who |
| `may_touch` | `list:text` | Files and folders it may change |
| `must_not_touch` | `list:text` | Files and folders it must leave alone |
| `done_when` | `text` | How to tell it is done |
| `after` | `list:text` | Keys of the pieces it waits for |

### `wish`

What you want, as far as you said it. What you pick by hand goes before what is heard in the text.

| Field | Type | Meaning |
|---|---|---|
| `task` | `text`, may be missing | The job itself, without the wishes around it |
| `to` | `worker`, may be missing | Who does it |
| `reviewer` | `worker`, may be missing | Who reviews |
| `no_review` | `flag`, may be missing | No review by another AI; only you can ask for it |
| `not_these` | `list:text`, may be missing | AIs that take no part |
| `split` | `flag`, may be missing | Divide it, or do not |
| `insist` | `flag`, may be missing | Divide it although it would not pay |
| `pace` | `word:pace`, may be missing | What matters most |
| `mode` | `word:mode`, may be missing | May files change |
| `tell_first` | `flag`, may be missing | It says what it means to do and waits for your yes |
| `after` | `list:id`, may be missing | Jobs that have to end first |

### `heard`

What the AI at work took the job to be, in its first words.

| Field | Type | Meaning |
|---|---|---|
| `say` | `text` | What it understood |
| `done_when` | `text`, may be missing | How far it means to go |

### `plan`

What would happen, before anything does.

| Field | Type | Meaning |
|---|---|---|
| `id` | `id` | Send it to `start` |
| `wish` | `wish` | What was understood from your words |
| `project` | `project`, may be missing | Which project; missing: `ask` asks |
| `title` | `text` | The job in a few words |
| `mode` | `word:mode` | Will files change |
| `by` | `worker`, may be missing | Who does it |
| `why` | `word:why`, may be missing | Why this one |
| `why_say` | `text`, may be missing | The same in a sentence with its numbers |
| `reviewer` | `worker`, may be missing | Who reviews; missing: nobody, `why_review` says why |
| `why_review` | `word:why_review` | Why this one, or why nobody |
| `split` | `flag` | Is it divided |
| `why_split` | `text` | Why, or why not |
| `pieces` | `list:piece` | The parts; empty when it is not divided |
| `cost` | `money` | Expected cost |
| `strongest` | `money`, may be missing | The same with the strongest model for all of it |
| `cost_from` | `word:cost_from` | What the estimate rests on |
| `can_undo` | `flag` | Can it be taken back afterwards |
| `notes` | `list:word:note` | What you should know first |
| `ask` | `need`, may be missing | It is not clear enough: answer this first, nothing starts |
| `others` | `list:worker` | Who else could do it now |
| `until` | `time` | Not valid after this |

### `confirm`

A write that waits for your yes.

| Field | Type | Meaning |
|---|---|---|
| `token` | `text` | Send it to `confirm`; works once |
| `kind` | `word:confirm` | Tap or check |
| `state` | `word:confirm_state` | How far it is |
| `say` | `text` | Exactly what will happen |
| `until` | `time` | Not valid after this |

### `done`

What a write did.

| Field | Type | Meaning |
|---|---|---|
| `did` | `flag` | It has happened. False with `confirm`: it waits for that |
| `say` | `text` | One sentence for you |
| `job` | `job`, may be missing | The job as it is now |
| `confirm` | `confirm`, may be missing | What is still needed |
| `again` | `flag`, may be missing | This request_id had been done before: this is that answer |

### `change`

A job whose state changed.

| Field | Type | Meaning |
|---|---|---|
| `job` | `job` | As it is now |
| `was` | `word:state`, may be missing | What it was at your last look |

### `node`

One node of the project map.

| Field | Type | Meaning |
|---|---|---|
| `id` | `id` | Its number |
| `parent` | `id`, may be missing | The node above |
| `title` | `text` | What |
| `state` | `word:map_state` | How far |
| `by` | `list:text` | AIs that worked on it |
| `jobs` | `list:id` | Its jobs, newest first |
| `after` | `list:id` | Nodes it waits for |
| `children` | `number` | How many are below, also those not sent |
| `spent` | `money`, may be missing | With all that is below |
| `at` | `time`, may be missing | Last change |

### `spending`

What a day has cost.

| Field | Type | Meaning |
|---|---|---|
| `day` | `text` | YYYY-MM-DD, on this computer's clock |
| `spent` | `money` | Today, everything ccx started |
| `held` | `usd` | Set aside for jobs that run now |
| `cap` | `usd`, may be missing | For a day; missing: none is set |
| `job_cap` | `usd`, may be missing | For one job |
| `by_agent` | `list:share` | By AI |

### `share`

What one AI cost.

| Field | Type | Meaning |
|---|---|---|
| `agent` | `text` | Which |
| `spent` | `money` | How much |

### `counts`

How many jobs are in each lane.

| Field | Type | Meaning |
|---|---|---|
| `needs_you` | `number` | Wait for you |
| `doing` | `number` | At work |
| `reviewing` | `number` | In review |
| `ended` | `number` | Over |

### `cannot_stop`

A job ccx could not stop.

| Field | Type | Meaning |
|---|---|---|
| `job` | `id` | Which |
| `why` | `text` | Why |
| `yourself` | `text` | How you stop it |

## The words

### `word:why`

Why this AI.

| Word | Meaning |
|---|---|
| `named` | you named it |
| `small` | a small job |
| `big` | a big or risky job |
| `read` | only reads |
| `best placed` | has quota and did well at this kind |
| `only one` | nobody else can work now |
| `follows` | did the job this one goes on from |

### `word:why_review`

Why this reviewer, or why nobody.

| Word | Meaning |
|---|---|
| `named` | you named it |
| `big` | a big change gets another company's review |
| `small` | a small change is only tested |
| `told not to` | you asked for no review |
| `read` | nothing is changed |
| `none free` | nobody else can work now: it is owed |
| `same company` | only the same company can: does not count as reviewed |

### `word:note`

What you should know before it starts.

| Word | Meaning |
|---|---|
| `not worth splitting` | dividing it would not pay |
| `quota low` | the one you want has little quota left |
| `quota out` | the one you want has none left |
| `no undo` | it cannot be taken back afterwards |
| `copy first` | the folder is copied first, so that it can be undone |
| `can reach outside` | this AI can also reach files outside the project |
| `cost unknown` | its cost cannot be told |
| `many files` | it will touch many files |

### `word:pace`

What matters most to you this time.

| Word | Meaning |
|---|---|
| `fast` | soon |
| `cheap` | little spending |
| `best` | the best result |

### `word:part`

What an AI does in a job.

| Word | Meaning |
|---|---|
| `does` | does it |
| `reviews` | reviews it |

### `word:state`

What became of a job; the same words as the MCP tools (docs/mcp-jobs.md).

| Word | Meaning |
|---|---|
| `running` | in progress |
| `needs the person` | not started: something needs you first |
| `done` | finished, and no check or review found a problem; `proof` says whether there was one |
| `partial` | the AI says it did part of it |
| `blocked` | the AI says it could not go on |
| `failed` | ended without a usable result |
| `check failed` | the check did not pass |
| `review found problems` | the reviewer found problems and they are not corrected |
| `stopped` | stopped on request or by its cap |
| `interrupted` | its ccx process ended in the middle |
| `not started` | nothing ran |
| `not reviewed yet` | finished, but the review it needs is still owed |

### `word:lane`

Where a job is listed; the order of the list.

| Word | Meaning |
|---|---|
| `needs you` | waits for you |
| `doing` | an AI is at work |
| `reviewing` | being checked or reviewed, or a review is owed |
| `ended` | over |

### `word:proof`

How far a result is proven; made by ccx from its records, never from what an AI says.

| Word | Meaning |
|---|---|
| `checked` | ccx ran a check that covers the change and passed, or another AI company reviewed it and passed |
| `own word` | only the AI that did it says so: no check, a check it wrote itself, or one that does not touch the change |
| `not reviewed` | the change should be reviewed by another AI company and has not been |
| `mutual` | two AIs each wrote a part and reviewed the other's |
| `failed` | a check or a review found a problem |
| `not yet` | not over |
| `read only` | the job changed nothing: there is an answer, not a change to prove |

### `word:check`

The check ccx ran itself.

| Word | Meaning |
|---|---|
| `passed` | passed |
| `self_checked` | passed, on tests the AI wrote itself |
| `weak` | passed, but it proves little |
| `failed` | failed |
| `broken` | the command tested nothing |
| `missing` | there was none |
| `unknown` | cannot tell |

### `word:review`

The review by another AI.

| Word | Meaning |
|---|---|
| `passed` | passed, by another company |
| `not-independent` | passed, but by the same company or a writer: counts as not reviewed |
| `mutual` | two AIs that each wrote a part reviewed each other's part: done, but no independent review |
| `owed` | due, nobody could do it yet; it is made up for by itself |
| `issues` | found problems |
| `skipped` | not needed by the rules (a small change) |
| `not-run` | was due and did not run |
| `missing` | there was none |
| `unknown` | cannot tell |

### `word:usable`

Can this AI take work now.

| Word | Meaning |
|---|---|
| `yes` | yes |
| `no` | no; `why` says why |
| `unknown` | not known: never read it as yes |

### `word:signed_in`

Is it signed in.

| Word | Meaning |
|---|---|
| `yes` | yes |
| `no` | no |
| `unknown` | not known |

### `word:mode`

May the job change files.

| Word | Meaning |
|---|---|
| `read` | changes no files |
| `write` | may change files |

### `word:confirm`

What a write asks for before it happens.

| Word | Meaning |
|---|---|
| `tap` | one tap on what is shown |
| `person` | a check that it is really you (PIN, fingerprint, face) |

### `word:need`

What waits for you.

| Word | Meaning |
|---|---|
| `start` | may this job start: the project's rules or level ask you |
| `look` | settings in the repository want a look first |
| `question` | the AI at work asks something |
| `accept` | a result waits for you to take it |
| `split` | a division of work waits for your yes |
| `told` | it said what it means to do and waits for your yes |
| `out of quota` | nobody who could go on has quota left |
| `sign-in` | an AI needs you to sign in or set it up |
| `cap` | a job reached its spending cap |

### `word:map_state`

How far a node of the project map is.

| Word | Meaning |
|---|---|
| `done` | done, and proof is `checked` or you took it |
| `doing` | somebody is at work |
| `needs you` | waits for you |
| `stuck` | failed, blocked or interrupted |
| `not started` | not started |
| `unsure` | over, but nothing proves it; never shown as done |

### `word:step`

One step in the life of a piece.

| Word | Meaning |
|---|---|
| `wrote` | an AI worked on it |
| `handed over` | another AI took over |
| `checked` | ccx ran the check |
| `reviewed` | an AI reviewed it |
| `fixed` | corrected after a check or review |
| `stopped` | stopped or broke off |
| `accepted` | you took it |
| `rejected` | you turned it down |
| `undone` | taken back |

### `word:action`

What can be asked for on a job now.

| Word | Meaning |
|---|---|
| `stop` | stop |
| `accept` | accept |
| `go on` | go_on |
| `undo` | undo |
| `restore` | restore: take an undo back |
| `answer` | answer |

### `word:error`

Why a call was turned down.

| Word | Meaning |
|---|---|
| `bad request` | the call is not written as described |
| `not found` | no such project, job or need |
| `not allowed` | this caller may not do it |
| `too late` | it has changed since you looked: ask again |
| `busy` | another change is under way: try again soon |
| `unreadable` | a record cannot be read |
| `unsure` | it may or may not have happened: ask before you send it again |
| `not built` | described here, not built yet |

### `word:taken`

Your verdict on a result.

| Word | Meaning |
|---|---|
| `accepted` | you took it |
| `accepted unreviewed` | you took it before it was reviewed; the review still comes |
| `rejected` | you turned it down |
| `undone` | you took its changes back |

### `word:change`

What happened to a file.

| Word | Meaning |
|---|---|
| `added` | new |
| `changed` | changed |
| `removed` | deleted |
| `renamed` | renamed |

### `word:fixed`

Was a problem corrected.

| Word | Meaning |
|---|---|
| `yes` | the next check or review no longer finds it |
| `no` | still there |
| `unknown` | no record says so |

### `word:cost_from`

What an estimate rests on.

| Word | Meaning |
|---|---|
| `records` | this computer's own records |
| `defaults` | built-in numbers |
| `unknown` | there is none |

### `word:confirm_state`

How far a confirmation is.

| Word | Meaning |
|---|---|
| `yours` | send `confirm` |
| `asked` | the computer is asking whether it is you; ask again with the same token |
| `refused` | it was turned down: nothing happened |
| `too late` | it was not answered in time: nothing happened |
| `not built` | this computer cannot check that yet; `say` has the command to type instead |

### `word:person_check`

Can this computer check that it is really you.

| Word | Meaning |
|---|---|
| `ready` | yes |
| `not set up` | it could, once you set up a PIN, finger or face in Windows |
| `not built` | not yet |

### `word:files_from`

Where a list of files comes from.

| Word | Meaning |
|---|---|
| `record` | ccx compared the folder before and after |
| `own word` | the AI's own list |
| `unknown` | cannot tell |

### `word:text_of`

Which long text.

| Word | Meaning |
|---|---|
| `diff` | the change |
| `answer` | the AI's full answer |
| `check` | what the check printed |
| `review` | the full review |

<!-- end -->
