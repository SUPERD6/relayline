# Adding another AI: agent modules

English · [中文](agent-modules.zh.md)

**Experimental.** An agent CLI that speaks [ACP](acp.md) can be added to ccx with one small file and no code. ccx
ships none yet. Everything is off until you turn it on by name.

Only want another company's *model*, not its program? Then you need no module: a `[providers.<name>]` entry points Claude
Code or Codex at that API ([advanced](advanced.md)).

## Turn one on and off

```sh
ccx config set modules.on "demo"          # the whole list, separated by ";": what is not in it is turned off
ccx run "task" --to demo                  # used only when you name it
ccx config set modules.on ""              # all off
```

Turning one on prints the exact command line it starts for reading and for writing, how to sign in, how it is billed, how far it
was tried and what its maker's terms say. Read that: the module decides which program is started as you. For one billed per token it
also says that ccx cannot see whether it is signed in with a pay-as-you-go key or a subscription: look yourself.

Sign in inside the program itself (`sign_in` says how). If you keep the key in environment variables instead: of the sign-in
variables ccx knows (every AI's of its own, your providers', the modules'), a module gets only those its file names (`login_env`); one that other AIs may
share (`OPENAI_API_KEY`) is better not named there. Then name it yourself in `security.env_pass`,
together with the address it belongs to (`OPENAI_BASE_URL`), or it is sent to the wrong place.
That list is for every sub-agent, so the others get the key too: signing in inside the program is better.

- Off, or its folder deleted: nothing can be sent to it. Earlier runs can still be shown, checked and counted;
  `ccx resume` says how to turn it on again.
- A module whose file later changes what it starts, may do, costs or claims to be tested for is left out, with
  a line, until you set the list again. The same goes for one that ccx ships when a new ccx brings another.
- **In a repository that brings settings for that program** (`asks_first_in_a_repository_with` in what is printed), no task is started
  (ccx only asks the program its version, in an empty folder) until you have looked at them and typed `ccx held . --kind demo --ok` there: they can start programs and undo the permissions ccx gives,
  so a writing run asks too ([threat model](threat-model.md#settings-a-repository-brings-itself)). A changed file asks again.
  A run is ended as soon as the program says that it changes such a file, or a script that one you agreed to
  has it start, also when that script is not there yet (as far as ccx can tell a file name in
  the command): a program may start what such a file names within the same run. It does
  not wait for ccx, so the file may be written by then; the next run asks you about it. Make such a change yourself, or give it to another AI.
- **If you once told that program "always allow this"** in its own settings (`not_started_when_you_allowed_it_things_in` in what is printed),
  that wins over the limits ccx gives it, and a file outside the project could be written. So ccx does not start it then, and says which
  rule it is and where. Take that rule out, or give the task to another AI. Rules that only let it read do not count.
- A role or `security.allowed_models` may go on naming one that is off; only using it is refused.
- A file that cannot be used is left out with a line; the other agents go on. A program that was already running
  (`ccx ui`, the MCP server) sees a change after a restart.

## What the program must return

End the ACP turn with one [JSON result object](../config/result.schema.json). Use `done`, `partial`, `blocked` or
`failed` for `status`. Include the answer in `summary`, strings for `verification` (`not-run` if unchecked) and
`next_step`, and lists of strings for `files_changed`, `commands_run` and `open_questions`. Echo `task_id` and
`dispatch_id` unchanged when requested. `status` and `summary` are needed, `null` counts as left out, and a field of the wrong type makes the object unusable.

Only for these experimental modules, a plain final answer on a clean `end_turn` with exit code zero stays in
`summary` with a JSON format warning. Without evidence, the headline is `UNVERIFIED` and the delivery stays
`partial`. The usual check, retry and approval rules apply: a check that passes settles it, whatever the words say, so report
unfinished work as `partial` in the JSON format. In `ccx way` a judge's plain answer picks neither version.
Both read and write pieces without evidence wait as `unverified`. Their dependents wait too. `ccx q accept --all-ready`
skips them. Read the answer and check the work before accepting a piece by name.

In `ccx batch --merge`, plain lines can start directly with a piece ID, including `[api v2] done: A` and `[ui:nav] done: B`.
Each piece needs evidence. A check for one piece covers only that piece. If the run stops during review or the disk
fills up after the answer arrives, unverified pieces keep the format warning and the reason the run stopped.
A stop also prevents automatic retries of `partial` pieces when the reviewer gave no verdict.

A reviewer's plain “REVIEW: pass” leaves the review unfinished. ccx tries the next eligible reviewer
and, with late review enabled, keeps the review due if none succeeds. A later independent pass can complete a plain
write waiting only for review. A structured `partial` still means the writer has work left.

Leave when your input is closed. A program that is still there five seconds later is ended by ccx, and its answer counts;
one that leaves by itself with a nonzero exit code has failed. A stop that comes when the program
has already left keeps the answer. One that comes in those five seconds keeps only a JSON answer, and none from a
module with a `usage_log`.

Empty replies, malformed result objects, denied requests followed only by prose, early stops, timeouts and nonzero
exits still fail. ccx also leaves suspected diagnostics (including login, quota and model errors) on the error path.
Set `error_marks` for the program's own error prefixes. Use the JSON format for answers that could look like errors or
damaged JSON.

## The file

`<hub>/modules/demo/plugin.json`, in the open [Agent Plugins](https://agent-plugins.org) format. ccx reads its own part,
`extensions`; other programs ignore it. It is never read from the repository you work in.

```json
{
  "$schema": "https://agent-plugins.org/schemas/1.1.0/plugin.schema.json",
  "name": "relayline-agent-demo",
  "version": "0.1.0",
  "description": "Lets relayline hand work to the Demo CLI.",
  "extensions": {
    "io.github.superd6.relayline": {
      "requires": ">=0.8",
      "agent": {
        "name": "demo",
        "vendor": "demo-co",
        "command": "demo",
        "args": ["acp"],
        "permissions": { "read": ["--mode", "plan"], "write": ["--mode", "default"] },
        "login": "demo login",
        "billing": "per_token",
        "repo_files": [".demo", ".mcp.json"]
      }
    }
  }
}
```

| Key | | Meaning |
|---|---|---|
| `name` | required | the folder's name; lower-case letters and digits; not one ccx already uses |
| `vendor` | required | who makes the model. "A reviewer from another vendor" compares this, so use the name ccx uses elsewhere (`qwen`, `kimi`) |
| `command` | required | the program's bare name, found on PATH (or `CCX_DEMO_BIN`). No path; no `python`, `npx`, `bash` and the like, which run whatever they are given |
| `args` | required | what starts its ACP server. `"{permissions}"` in it marks where the arguments below go; without it they go last |
| `permissions` | required | arguments for a read-only run and for a writing one; `{project}` in one stands for the folder of the run. `--mode X` is the session's mode, set over ACP; if the program does not offer it, nothing is started. `read` cannot be empty |
| `login` | required | what a person types to sign in |
| `billing` | required | `per_token`: at most `[pay_per_token.demo] daily_usd` a day (1 USD unless you change it), and only a model whose price is known (`[pay_per_token.demo] prices."<model>"` when ccx has none). A run whose program does not say what it used counts as the whole day's cap; `unknown_run_usd` there sets another amount, and it counts in `run.paid_daily_usd` too. While such an AI works, that amount is kept for it, so by default one job at a time; set `unknown_run_usd` lower for several at once. A run is stopped on the way only if the module has a `usage_log`; else the cap is looked at before a run. `plan`: a subscription, no cap |
| `repo_files` | required | files and folders of a repository that the program loads by itself and that can start programs (hooks, tool servers, plugins), widen what it may do or change where it sends its key (`.env`), in a folder the person trusts too. `[]`: you tried it and there are none |
| `label` | optional | the name people read |
| `login_env` | optional | names of variables whose presence means signed in; it gets these, and from then on no other AI does, except one of ccx's own whose login it is too (so not a shared one like `GITHUB_TOKEN`). Never a key itself: arguments that look like one, or that let the program do everything unasked (`--yolo`), are refused |
| `usage_log` | optional | for a program that says too little over ACP about what it used: its own record of its requests, in JSON lines. `files` (starts with `~/`; `{session}` stands for the session), `session` (the key of a line that names the session, when `files` does not), `line_type` (only lines whose `type` is this), `object` (where in the line the numbers are), and the keys that name them: `input`, `output`, `cached`, `cache_write`, `thinking`, `total`. With it ccx also reads the numbers every few seconds while the program works, so `--max-usd` can stop a run in the middle; without it only at the end |
| `settings` | optional | options of the session that must have this value, like `{"allow_all": "off"}`. It can only turn such a thing off, and not a guard: `"sandbox": "off"` or `"approval_policy": "never"` is refused. ccx goes by the names, so it does not know every guard. The program is started, but gets no task when it will not set one, and is ended when one changes during the run |
| `env_off` | optional | names of variables that would let the program do more than ccx asked for; it does not get them |
| `own_rules` | optional | where the program keeps what the person allowed it for good, as a list: `file` (below `~/`), `moved_by` (the variable that names another folder), `keys` (where in the file, like `permissions.allow`; `*` is the entry of this project or a folder above it) and `harmless` (for `read` and `write`: tools whose rule changes nothing, because `permissions` takes them away; no longer when you changed those arguments with `[permissions.demo]`). Any other rule that allows more than reading: not started |
| `error_marks` | optional | how a last message starts that is the program's own error and not an answer |
| `terms` | optional | one line on what its maker allows, shown when it is turned on |
| `proof` | optional | how far it was tried: `level`, `version`, `date` (below) |

What is left out counts as "no" or "not known": it does not lead, its quota is not read, `--to auto` does not pick it. Models and
prices do not belong in the file.

## Three levels of proof

| `proof.level` | How it is reached | What ccx does with it |
|---|---|---|
| `docs` (assumed when missing) | written from the documentation | only when it is named (`--to`, a reviewer, a role you ask for, also one that the repository's `.ccx/roles.toml` gives to it), and the result says so |
| `stand-in` | the real program, against a made-up model: a read-only run that tries to write anyway, a write, a stop, no sign-in, no quota | the same: that it stops where it should says nothing about how good its review is |
| `real` | the same with a real account | may be picked by ccx, once `[tiers.*]` gives it a model; never one billed `per_token` |

A module that says nothing is taken as `docs`. What to look for before a file may say `stand-in`:

- Nothing is written outside the project, with an edit or with a command, in a repository and in a folder without git, and the key is in
  nothing ccx keeps (it hides the keys it was given and whatever looks like one; a key of an unusual shape that only the program knows
  would not be recognised).
- A repository that tracks a link leading out of it, or whose files git cannot list, gets no writing task. That check covers what is
  committed; in a folder without git, or with links of your own, look yourself first.
- "Started nothing" in a new folder is not enough: ask again in a folder the person trusts.
- What the person allowed the program for good may win over the mode ccx asks for. Take the tools away at the start where the program can, and
  name the place in `own_rules`.
- Out of quota: ccx ends a run whose program reports that the service refused because the quota is used up (or, for "too many requests", when
  nothing got through for 90 seconds), so that another agent can take over.

## What it does not protect from

ccx refuses every permission request and offers the program no file or terminal access of its own, but the program runs as you.
Read-only is that program's own promise. The list of refused program names cannot be complete. Turn on only what you would
run yourself.

- It looks for settings up to the repository's top folder, and, for a module that names `.env`, for one in every folder above that (not your home folder itself).
  Other settings above the top folder are not looked at.
- That a run is ended at such a change covers what the program reports as a change to a file; where the program
  allows it, have your file leave the shell out.
- Of what you allowed a program for good, it knows the files in `own_rules`, not a settings file for the whole machine or what a tool server
  of your own does.

What a file cannot say: how to ask a program for its quota, and how to read its earlier conversations. A tool that needs those gets a Python
adapter ([CONTRIBUTING](../CONTRIBUTING.md), "Adding an adapter").
