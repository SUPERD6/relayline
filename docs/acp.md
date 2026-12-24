# Driving an agent over ACP

English · [中文](acp.zh.md)

**Experimental.** `[acp] agents` in tiers.toml names the agents ccx drives over ACP instead of their own headless flags.
Shipped: none. Only `antigravity` can be named today:

```sh
ccx config set acp.agents antigravity      # agy over ACP
ccx config set acp.agents ""               # back to its own flags (as shipped)
```

## What ACP is

The Agent Client Protocol is an open protocol for programs that drive a coding agent: JSON-RPC, one message per line,
over the agent's stdin and stdout ([specification](https://agentclientprotocol.com)). It was started by the makers of the Zed editor;
it is not a standard of the three AI vendors. Google ships it inside its own CLIs (`agy acp`). For Claude Code and Codex it
exists as separate adapter programs, which ccx does not use.

ccx has its own small client (`ccx/agents/acp_client.py`, standard library only, no code taken from another project).
It is one replaceable way of driving a CLI, not something ccx is built on: only `ccx/agents/acp.py` and `acp_client.py` know
the protocol. Dispatching, handover, checks and reviews see the same `Invocation` and `Outcome` either way, and a way is
kept because it does better on the comparison below, not because it is a public protocol.

## What it does differently

| | agy's own flags | over ACP |
|---|---|---|
| A request agy asks permission for | refused by agy itself, which then ends the turn with status `SUCCESS` and an empty answer | refused by ccx, which then tells the agent what was refused and asks it to finish without it (twice at most) |
| What was refused | only named at the end (`denied_actions`) | named as it happens |
| The model | `--model`, checked by agy | set for the session and read back; a name it does not offer stops before anything is sent, and so does a named model that changes during the run (without `--model` a change is not noticed) |
| The mode (`plan`, `accept-edits`, `auto`) | `auto` falls back to the default mode with a warning | `auto`, or `accept-edits` where the account is not offered `auto`; with neither, nothing is started; a mode that changes ends the run |
| Result format | `--json-schema` | asked for in the task's text |
| A key a service repeats in an error | kept in the run's log as the program wrote it | in the run's log and its error, most keys become `[key]`: the ones ccx gave it, and what looks like one |

**Permission requests are never approved.** The answer is the one-time "reject" the agent offers, or "cancelled" when it
offers none; never an "allow", never "always". A question for the person is cancelled, and a flag that approves everything
(`--dangerously-skip-permissions`, `--yolo`) in `[permissions.antigravity]` starts nothing. ccx offers the agent no file or
terminal access of its own. In a repository that brings settings for agy (`.agents/` and the like) a read run waits until you have looked,
over ACP too: see the [threat model](threat-model.md#settings-a-repository-brings-itself). What agy does without asking is decided by its mode, not by ccx: see the limits.
`security.allowed_models`, time limits, `ccx stop`, `--check` and the review work as for every other agent.

## No model needed

`ccx run "task" --to antigravity` now runs on the model the account is set to; with or without ACP. The run shows as
`default/default`; over ACP the model agy reports is in the run's own log (`events.<n>.log`, the `acp.session` line), and in
the run record only for a pinned run. `--model <slug>` (from `agy models`) still picks one, and
`[tiers.*]` rows still win over the account's choice, each for its own tier: a task that lands on a tier without a row
runs on the account's model. With `security.allowed_models` naming antigravity models, a run without `--model` is refused, because ccx cannot
know beforehand which model it would be; list `antigravity:default` to allow it. ccx still never picks Antigravity by
itself without a tier row.

## Comparing the two ways

```sh
python scripts/compare_ways.py             # says what it would start, starts nothing
python scripts/compare_ways.py --yes       # one small task and one stopped run per way, on your account
```

It prints, side by side: finished and file right, seconds, tokens in and out, requests refused, and after a stop whether
any process of the run was still there. It spends quota, so it wants `--yes`.

What it gave on 2026-12-22 (3 runs per way, Linux, agy 1.6.2, medians). The model was a local stand-in that answers at
once, so this measures the way itself, not a model, and says nothing about quality or a real account:

| | agy's own flags | over ACP |
|---|---|---|
| Finished, file right | 3/3 | 3/3 |
| Seconds in all / until the session was open | 1.0 / 0.5 | 1.0 / 0.5 |
| First request to the model, bytes | 51,939 | 50,764 |
| Extra request for a conversation title (small model), bytes | 2,659 | 2,665 |
| Stopped, nothing left running | 3/3 | 3/3 |
| Seconds from stop to control back | 0.5 | 0.5 |

So neither is faster or lighter in a way that matters: about 50 kB of each request is agy's own instructions and tools,
whichever way it is started. The difference is that a refused request no longer ends the task with nothing.

## Limits

- Over ACP: not run with a signed-in account and not on Windows (#613). Linux only, against the stand-in.
- **Out of quota, agy over ACP does not say so.** With a hard HTTP 429 from the stand-in it kept retrying for more than 280
  seconds without a word; on its own flags it gave up after about 22 seconds. This is why ACP is off as shipped. ccx makes
  up for it: after a minute of silence with no tool running it asks `agy usage` (no model, no tokens), and when that says
  the model's quota is used up, twice, a minute apart, the run ends as `quota`, so another agent can go on: about two
  minutes instead of 22 seconds. Silence alone, quota that is left or an answer it cannot read never ends a run; an answer still being thought out for two silent minutes on the last of the quota does get lost. Checked
  with fakes only; `agy usage` does not work with an API key, and there the time limit is what ends the run
  (`defaults.timeout_sec`, 30 minutes as shipped; `run.stall_minutes` is off unless you set it; at 2 or less it ends such a run first, as `timeout`).
- agy writes to the system's temporary folder without asking in every mode, `plan` included. `plan` is not a read-only
  guarantee; ccx does not check whether a read run changed files.
- In `accept-edits`, edits inside the task's folder go through and commands are refused, tests included.

## Still to check with an account (#613)

From a clone, signed in to `agy`. One request to the model carries about 50 kB, roughly 13,000 tokens, most of it agy's
own text and cached after the first; the totals below are estimates from that, not measured.

| Step | What to look at | Tokens in, about |
|---|---|---|
| `python ccx.py config set acp.agents antigravity`, then `python ccx.py run --to antigravity --mode read "Say in one sentence what the README is about"` | a result comes back, without `--model` | 40,000 |
| `python scripts/compare_ways.py --yes` | the table: time, tokens, and nothing left running after the stop | 110,000 |
| when the quota happens to run out during a run over ACP | does it say so, and after how long does the run end | nothing extra |

Then `python ccx.py config set acp.agents ""`. Do not use a quota up for the last step.

## Adding another agent

One `acp.Spec` in its adapter (what starts its ACP server, its mode names, how to sign in), `over_acp=True`, a fake for the
tests, and one more line in `WAYS` in `tests/test_adapter_contract.py`: the questions every way of driving an agent must
answer (a finished run gives its result, a read run changes no file, a run cut midway is not done, a stop leaves nothing running, quota and login are recognised, ...).
A new way that passes them can replace an old one without a change above `ccx/agents`.
