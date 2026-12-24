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
| Command line | `ccx api v1 look '{"lane": "doing"}' --trial`; `-` for the arguments reads them from standard input; exit 0 when it was answered or done, 3 when it still waits for a yes (`done.did` is false), 1 when it was not |
| Web page | `POST /api/v1/look` with the same JSON as its body and the page's key in `X-CCX-Token`. HTTP 200 whenever ccx answered; `ok` says whether it was done |
| MCP | Not connected yet. The four tools stay as they are ([mcp-jobs](mcp-jobs.md)) and will be on top of the same calls: `ccx_run` is `plan` with `start`, or `go_on` when it follows a job; `ccx_show` is `look`, `job` and `changes`; `ccx_decide` is `stop` and `accept`; `ccx_note` is not part of it |

## Rules for who writes against it

1. **Missing means not known.** A field marked "may be missing" that is not there is unknown or does not apply: never 0, "no" or "fine".
2. **Pass over fields you do not know; take a word you do not know as "cannot tell".** More will be added. An unknown `proof` or
   `review` is never shown as checked. The other way round ccx is strict: it turns down an argument it does not know.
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
   never `all`. MCP calls are an AI's, and so is a command typed inside a job or in an AI's
   conversation. **Neither the page nor the command line proves that it
   is you**: "only you" means that ccx turns down an AI it recognizes. So ccx notes where each yes came from, and shows it (`event.who`).
9. **Who looks may be far from that computer.** Paths are relative to the project; a full path (`folder`) never goes to another computer.
10. When `plan` answers `ask`, call `plan` again with the `wish` and `project` it gave and the key in `picked`. Nothing waits in between.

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
- `back` brings back only what was undone from here, not what `ccx undo` undid, and does not stage the files again.

<!-- from ccx/data/api.json: python scripts/api_docs.py -->

## The calls

| Call | Kind | Who may | Stage | Meaning |
|---|---|---|---|---|
| [`look`](#look) | asks | anyone | trial | The first page: what each AI does, quota, spending, the list, what waits for you. No model is asked |
| [`changes`](#changes) | asks | anyone | trial | What is new since then. After one `look`, this is enough to keep a page right |
| [`job`](#job) | asks | anyone | trial | One job in full |
| [`text`](#text) | asks | anyone | trial | A long text of a job, a part at a time |
| [`plan`](#plan) | asks | anyone | trial | From a sentence of yours to what would happen. Nothing starts |
| [`start`](#start) | does | anyone | trial | Start exactly what the plan showed. If that is not possible any more, or its time is over, the answer is `changed` and nothing starts. When the rules want your yes, your own call gets `confirm`; an AI's call gets a job that waits, with a `need` |
| [`go_on`](#go_on) | does | anyone | trial | Go on with a job: corrections, one more sentence, or another AI. It keeps its id; the ids ccx gave the later rounds mean the same job. Changing files, another AI, another reviewer or another check goes by the same rules as `start` |
| [`stop`](#stop) | does | anyone | trial | Stop a job, a project's jobs, or all; those that wait for another job too. Never asks for a check of the person. Every job meant is in exactly one of the three lists |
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
| `fresh` | `flag`, may be missing | Have the tools' own commands say their quota again |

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

It may be turned down with: `bad_request`, `not_allowed`, `unreadable`, `not_built`, `not_found`, `changed`.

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
| `again` | `list:word:list` | Parts of `look` that changed too: ask for these again. With `jobs` in it `since` was too old: ask for the list again as well |
| `upto` | `text` | Send it next time |
| `more` | `flag` | Ask again at once |

It may be turned down with: `bad_request`, `not_allowed`, `unreadable`, `not_built`, `not_found`.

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
| `why_review` | `word:why_review`, may be missing | Why it was reviewed, or why not |
| `files` | `list:file`, may be missing | At most 200, `job.files` has the number; missing: not known, not none |
| `files_from` | `word:files_from`, may be missing | Where that list comes from |
| `check_ran` | `text`, may be missing | The check that ran |
| `findings` | `list:finding`, may be missing | Problems found, also the corrected ones. Empty: it was looked at and none was found. Missing: nobody looked |
| `reviewer_said` | `text`, may be missing | What the reviewer says |
| `views` | `list:view`, may be missing | What other AIs said to it |
| `steps` | `list:event`, may be missing | What happened, oldest first |
| `folder` | `text`, may be missing | The copy it worked in; never to a caller from another computer |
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

From a sentence of yours to what would happen. Nothing starts.

you send:

| Field | Type | Meaning |
|---|---|---|
| `text` | `text`, may be missing | What you said. Not needed with a `wish` that holds the task |
| `wish` | `wish`, may be missing | What you picked by hand; it goes before what is heard in the text. To change one thing, send the last answer's `wish` back with that thing changed or left out |
| `project` | `id`, may be missing | Picked by hand, or from the last answer: goes before the text |
| `open` | `id`, may be missing | The project the page has open: counts only when the text names none |
| `picked` | `text`, may be missing | The key you picked from `ask`, sent with the `wish` and `project` of that answer |
| `not_secret` | `flag`, may be missing | You looked: what was taken for a key is none. Not taken from an AI |

you get:

| Field | Type | Meaning |
|---|---|---|
| `wish` | `wish` | What was understood, whole |
| `project` | `id`, may be missing | Which project, when that is clear |
| `plan` | `plan`, may be missing | The line to show; missing: `ask` has to be answered first |
| `ask` | `need`, may be missing | It is not clear: pick one and send `plan` again with `picked`. It is in no list and nothing waits for it |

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

Go on with a job: corrections, one more sentence, or another AI. It keeps its id; the ids ccx gave the later rounds mean the same job. Changing files, another AI, another reviewer or another check goes by the same rules as `start`.

you send:

| Field | Type | Meaning |
|---|---|---|
| `job` | `id` | Which |
| `seen` | `text` | The `rev` you saw |
| `say` | `text`, may be missing | What to change; missing: go on where it stopped |
| `not_secret` | `flag`, may be missing | You looked: what was taken for a key is none. Not taken from an AI |
| `to` | `worker`, may be missing | Another AI or model; missing: the same one in the same conversation |
| `reviewer` | `worker`, may be missing | Another reviewer |
| `mode` | `word:mode`, may be missing | Another mode: read first, then write |
| `check` | `text`, may be missing | Another check, by its name |
| `request_id` | `text` | Yours, a new one for each wish; ccx keeps it apart for each caller |

you get:

| Field | Type | Meaning |
|---|---|---|
| `done` | `done` | With the job |

It may be turned down with: `bad_request`, `not_allowed`, `unreadable`, `not_built`, `not_found`, `changed`, `secret`, `cannot`, `busy`, `unsure`. It may ask for a yes: `person`.

<a id="stop"></a>

### stop

Stop a job, a project's jobs, or all; those that wait for another job too. Never asks for a check of the person. Every job meant is in exactly one of the three lists.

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
| `failed` | `list:cannot_stop` | Were not stopped, or the one you named was over already |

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
| `folder` | `text`, may be missing | Its folder; never to a caller from another computer |
| `last_at` | `time`, may be missing | Last time something happened in it |
| `git` | `flag`, may be missing | Is it a Git repository |
| `open` | `number`, may be missing | Jobs not over |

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
| `unpriced` | `number`, may be missing | Steps whose cost is not known and not in `usd` |

### `quota`

One quota window of one AI.

| Field | Type | Meaning |
|---|---|---|
| `minutes` | `number`, may be missing | Its length: 300, 10080, ...; missing: the tool does not say |
| `models` | `text`, may be missing | Only for this group of models |
| `left_pct` | `number`, may be missing | 0 to 100; missing: not known, also when it has started again since it was read |
| `resets_at` | `time`, may be missing | When it starts again |
| `read_at` | `time` | When this was read |
| `old` | `flag` | Too old to go by |

### `agent`

One AI on that computer.

| Field | Type | Meaning |
|---|---|---|
| `agent` | `text` | Its name in ccx |
| `installed` | `flag` | Installed |
| `version` | `text`, may be missing | Its version |
| `signed_in` | `word:yes_no` | `yes` only when it answered itself or a job of it worked since; a login file alone is `unknown` |
| `checked_at` | `time`, may be missing | When `signed_in` was last seen to be so. A job that ends signed out or out of quota counts at once |
| `usable` | `word:yes_no` | Can it take work now |
| `last` | `flag` | Used only when nobody else can: little quota left, or running out too fast |
| `why` | `text` | Why, in one sentence |
| `fix` | `text`, may be missing | What you can do about it |
| `back_at` | `time`, may be missing | When it can work again |
| `quota` | `list:quota` | Empty: nothing is known, not nothing left |
| `no_new_work_below` | `number`, may be missing | Percent left under which new work goes elsewhere |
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
| `owed` | `owed`, may be missing | While `review` is `owed` |
| `spent` | `money` | So far, with reviews and the AI's own helpers |
| `cap` | `usd`, may be missing | Its spending cap |
| `changed_at` | `time`, may be missing | This row last changed |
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

### `owed`

A review that is still to come.

| Field | Type | Meaning |
|---|---|---|
| `since` | `time` | Since when |
| `waiting_for` | `list:text` | Which AIs could do it |
| `until` | `time`, may be missing | When the first of them is expected back |

### `need`

One thing that waits for you.

| Field | Type | Meaning |
|---|---|---|
| `id` | `id` | Its number |
| `kind` | `word:need` | What kind |
| `ask` | `text` | The question, one sentence |
| `options` | `list:option` | What you can pick; empty: answer in words, or see `yourself` |
| `project` | `id`, may be missing | Its project |
| `job` | `id`, may be missing | Its job |
| `since` | `time`, may be missing | Since when |
| `why` | `text`, may be missing | What it is about |
| `yourself` | `text`, may be missing | The step only you can take, and where |
| `meanwhile` | `text`, may be missing | What happens until you answer |

### `option`

One answer you can pick.

| Field | Type | Meaning |
|---|---|---|
| `key` | `text` | Send this back |
| `say` | `text` | What it says |
| `means` | `text`, may be missing | What happens then |
| `recommended` | `flag`, may be missing | At most one is |

### `wish`

What you want, as far as you said it.

| Field | Type | Meaning |
|---|---|---|
| `task` | `text`, may be missing | The job itself, without the wishes around it. With it a wish is whole: `plan` takes it as it stands and does not listen to the text again |
| `to` | `worker`, may be missing | Who does it |
| `reviewer` | `worker`, may be missing | Who reviews. The same company as `to`: `plan` asks, it does not just go without a review |
| `no_review` | `flag`, may be missing | No review by another AI; not taken from an AI |
| `not_these` | `list:text`, may be missing | AIs that take no part |
| `split` | `flag`, may be missing | Divide it, or do not |
| `pace` | `word:pace`, may be missing | What matters most |
| `mode` | `word:mode`, may be missing | May files change |
| `check` | `text`, may be missing | The name of a check you registered, never a command |
| `tell_first` | `flag`, may be missing | It says what it means to do and waits for your yes |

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
| `cost` | `money` | Expected cost |
| `cost_from` | `word:cost_from` | What the estimate rests on |
| `can_undo` | `word:yes_no` | Can it be taken back afterwards |
| `notes` | `list:word:note` | What you should know first |
| `others` | `list:worker` | Who else could do it now |
| `until` | `time` | Not valid after this |

### `spending`

What today has cost, for all projects on that computer.

| Field | Type | Meaning |
|---|---|---|
| `day` | `text` | YYYY-MM-DD, on that computer's clock |
| `spent` | `money` | Everything ccx started today |
| `job_cap` | `usd`, may be missing | For one job |
| `by_agent` | `list:share` | By AI |

### `share`

What one AI cost.

| Field | Type | Meaning |
|---|---|---|
| `agent` | `text` | Which |
| `spent` | `money` | How much |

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
| `change` | `word:change`, may be missing | What happened to it |
| `added` | `number`, may be missing | Lines added |
| `removed` | `number`, may be missing | Lines removed |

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

### `word:why_review`

Why this reviewer, or why nobody. Words may be added.

| Word | Meaning |
|---|---|
| `named` | you named it |
| `big` | a big change gets another company's review |
| `if_big` | a small change is only tested, a big one gets the reviewer named here |
| `always` | your settings have every change reviewed |
| `small` | a small change is only tested |
| `told_not_to` | you asked for no review |
| `read` | nothing is changed |
| `none_free` | nobody else can work now: it is owed |
| `same_company` | only the same company can: does not count as reviewed |

### `word:note`

What you should know before it starts. Words may be added.

| Word | Meaning |
|---|---|
| `quota_low` | the one you want has little quota left |
| `quota_out` | the one you want has none left |
| `no_undo` | it cannot be taken back afterwards |
| `copy_first` | the folder is copied first, so that it can be undone |
| `cost_unknown` | its cost cannot be told |
| `not_split` | you asked to divide it: ccx cannot do that yet, one AI does all of it |
| `says_first` | it only says what it means to do and changes nothing; when you agree, go on from there |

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
| `done` | over, and somebody other than the AI at work found it right, or nothing was to be changed |
| `said_done` | the AI at work calls it done, and that is not proven: `proof` says what is missing |
| `partial` | the AI says it did part of it |
| `blocked` | it could not go on, or it waits for your answer (see `need`) |
| `failed` | ended without a usable result |
| `check_failed` | the check did not pass |
| `review_found_problems` | the reviewer found problems and they are not corrected |
| `stopped` | stopped on request or by its cap |
| `interrupted` | its ccx process ended in the middle |
| `not_started` | nothing ran |
| `not_reviewed_yet` | over, but the review it needs is still owed, or is being made up for just now. A stop then ends that review only: it is owed again |
| `unreadable` | its record cannot be read: nothing else about it is certain |

### `word:lane`

Where a job is listed; also the order of the list. No word will be added.

| Word | Meaning |
|---|---|
| `needs_you` | it has a `need` |
| `doing` | an AI is at work on it |
| `reviewing` | being checked or reviewed, or its review is owed |
| `ended` | over, taken or not |

### `word:proof`

How sure a result is. ccx works it out from its records, never from what an AI says. When two fit, the one further up counts. Words may be added.

| Word | Meaning |
|---|---|
| `not_yet` | not over |
| `unknown` | the records do not say |
| `unfinished` | it ended without being finished: stopped, broke off, blocked, partial or failed |
| `failed` | a check or a review found a problem that is not corrected |
| `mutual` | two AIs each wrote a part and each reviewed the other's; no independent review |
| `not_reviewed` | a change like this needs a review by another AI company and has none that counts, also when you asked for none, whatever the check says |
| `checked` | another company reviewed it and passed it, or a check ccx ran passed that is known to run the changed lines and that the AI did not write itself |
| `own_word` | only the AI that did it says so. Also a passed check it wrote itself, or one not known to run the changed lines (ccx does not record that yet) |

### `word:check`

The check ccx ran itself. Words may be added.

| Word | Meaning |
|---|---|
| `not_yet` | there is one and it has not run yet |
| `passed` | passed |
| `self_checked` | passed, on tests the AI wrote itself |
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
| `mutual` | two AIs each reviewed the part the other wrote |
| `owed` | due, nobody could do it yet; ccx makes up for it by itself |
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
| `start` | may this job start: an AI asked for it and the rules leave it to you |
| `look` | settings in the repository want a look first |
| `question` | the AI at work asks something. The answer goes back to it as words: it never permits anything |
| `found_late` | a late review found a problem in something you had taken |
| `out_of_quota` | nobody who could go on has quota left |
| `sign_in` | an AI needs you to sign in or set it up |
| `cap` | a job reached its spending cap |
| `unclear` | only in an answer of `plan`: it is not clear what you mean |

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

### `word:change`

What happened to a file. Words may be added.

| Word | Meaning |
|---|---|
| `added` | new |
| `changed` | changed |
| `removed` | deleted |
| `renamed` | renamed |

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
| `brought_back` | the undo was taken back |

### `word:text_of`

Which long text. Words may be added.

| Word | Meaning |
|---|---|
| `diff` | the change |
| `answer` | the AI's full answer |
| `check` | what the check printed |
| `review` | the full review |

### `word:cost_from`

What an estimate rests on. Words may be added.

| Word | Meaning |
|---|---|
| `records` | this computer's own records |
| `defaults` | built-in numbers |
| `unknown` | there is none |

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
| `too_late` | not answered in time: nothing happened |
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
| `unreadable` | a record cannot be read |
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
