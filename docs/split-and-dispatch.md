# Split it up and get it done

English · [中文](split-and-dispatch.zh.md) · [#1200](https://github.com/SUPERD6/relayline/issues/1200)

Once relayline is installed you can ask for split work in one sentence, without naming ccx or any command. The
assistant in Claude Code or Codex uses the bundled `project-manager` skill: it splits the job into pieces, picks who
does each piece, works out which pieces can run side by side, shows you a split table, then
dispatches the pieces, collects them, checks them and reports.

## Two ways to use it

**You decide the split.** Say how: "split it into 4 sub-sessions, Codex writes the backend, Claude the UI, then they
review each other". The assistant keeps your number of pieces, who does what and the order. What it cannot do (a
vendor that is not installed, two of your pieces on the same file, a pinned model the queue does not keep yet, #941)
it says at once and writes the replacement into the table.

**You let it decide.** Say only "split this up and get it done" (or "这个项目分工去做", "几个一起做"). The assistant splits,
assigns (by the usual routing and what this machine has recorded; no vendor is assumed stronger), shows the table
and starts without asking again: asking for the split is the go-ahead. It still stops and asks first when a piece
would go to a pay-per-token vendor you did not name, the estimate is over a cap you set, something cannot be undone,
the work would be merged into the main branch, or the project's rules require approval. With
`routing.mode off` nothing is dispatched; the assistant does the pieces itself.

**Who does what is never fixed.** The order is: what you say this time; what you asked it to remember; routing
(the tiers and this machine's record); which vendors are installed. Say "from now on reviews go to Gemini" or "UI work
goes to Claude" and it records that as a role (`ccx roles set review gemini:auto`; `--project` for this project
only, which wins over your own), tells you what it recorded, and uses it next time. `ccx roles` shows what is
recorded, `ccx roles unset <role>` removes it (`--project` for one recorded with it); a habit it only notices in past runs is suggested, never recorded by
itself. A vendor that is not installed is said in a line and replaced by one that is; reviews go to another vendor
when there is one, otherwise to a fresh session of the same vendor, marked as not cross-vendor. Any mix works,
including none with Claude (Codex builds, Gemini CLI reviews; Gemini CLI is a sub-agent adapter not run for real).

A large task with no word about splitting gets the existing one-line offer (`ccx propose`); a small one is just
done. "How should I split this?" only gets a plan.

## What you see

```text
| Wave | Piece | What | Who (picked by) | Waits on | Files | Done when | Est. cost |
|---|---|---|---|---|---|---|---|
| 1 | api | Login API and its tests | codex (you) | — | server/auth.py, tests/test_auth.py | `python -m pytest -q tests/test_auth.py` | $0.22 |
| 1 | ui | Login form | claude (you) | — | web/login.tsx | `npm test -- login` | $0.18 |
| 2 | docs | Docs for login | claude:haiku:low (route) | api, ui | README.md | no check | $0.03 |

At most 2 at once (lanes 3; widest wave without a shared file: 2).
Total est. cost: $0.43.
No check (done is judged by reading): docs.
Critical path: api -> docs (about 56.0 min of work).
```

What the table guarantees is the vendor: the queue keeps only that and picks the model inside it when the piece
starts (a model shown, like `claude:haiku:low`, is routing's estimate, #941); the report at the end says which model
each piece actually ran on. The table comes from
`python skills/task-split/scripts/split_plan.py check .ccx/split-plan.json --table` (`--table zh` for Chinese
headings); the plan lives under `.ccx/` so it does not make the project folder look changed. The same plan goes to `ccx q add --plan`, and `ccx q run` keeps pieces that share a file apart. At
the end the assistant reports the same table with a result column and what was not verified. Every step and what
happens when a piece fails, a quota runs out or you change your mind: `skills/project-manager/SKILL.md`, section 7.

Experimental: checked with fake CLIs only (all pieces succeed, one fails, two share a file, one vendor installed);
whether a real model picks the skill from your sentence has not been measured yet.
