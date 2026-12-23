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

**A piece is told what the ones before it left (#1834).** The brief of a piece that waited for others ends with a short
part ccx writes: for each, how it stands by ccx's own record (check failed or not run, not reviewed, accepted by you), the
files it changed, and its closing words. Those are another model's words, so they are marked as data, not instructions.
It holds at most about 2,400 characters, up to 800 of them words of one piece; what is cut names the `ccx show <run>` that
has it all. One that was redone with `ccx resume` is told as its newest run left it; one taken back with `ccx undo` is said to be undone. Nothing is added to a piece that waited for nobody, or that goes on in its own conversation.

## Shared ports, databases and files (experimental, #1259)

A piece that starts a server or uses a test database can say so in the plan: `"uses": ["port:3000", "db:app_test"]`
(also `file:<path>`; a relative path is read from the project folder). Pieces that name the same thing do not run at
the same time: in one queue as for `files`, and across project folders on this machine too. The first one in goes
first; the later one waits and starts by itself when the earlier one has ended, failed, been stopped or lost its
process. Nothing is ended and nobody else's piece is touched. `ccx q run` and `ccx batch` say who waited for whom
under `resource_clash` (printed only when something was shared or could not be told), `ccx q ls` shows "waits for ...",
and a line on stderr tells at once what a waiting piece waits for.

How it holds: a piece that names something takes a claim file in the hub before it starts and removes it when the
piece is over, its review fix rounds and retries included. The claim belongs to the ccx process that made it and its
queue item: it counts while that process is the one that made it; only when the process is gone are the run records
asked (is that run, or a later run on it, still going?). Reading everyone's claims, deciding and writing one's own is
one step under an OS file lock (`ccx/oslock.py`); when the lock cannot be had that is said (`unknown`) and no promise
is made. A piece that has to wait keeps its place in the line (the time it first asked); it holds back only pieces that
asked later, so no two wait for each other, and the place goes when the waiting process does. It also goes when
this run's own parallel places are full and the piece could not start anyway; it is queued afresh when a place frees
up. So first come, first served across folders is not guaranteed to the second.

- Same thing, written differently (case, `./`, relative or absolute path, `\` or `/`, a drive letter's case) is one
  thing. An unknown prefix is refused with how to write it.
- Only what a piece declares is compared: no port is probed, no database opened, no brief read for a number. A piece
  that declares nothing is never held, and ccx cannot see it. The other side must be a piece of `ccx q run` or
  `ccx batch` (that is where a claim is made); a hand-started server is invisible.
- What cannot be told (a claim or run record that cannot be read, a claim from another machine, a process whose start
  time cannot be read, a lock that cannot be had) is listed under `unknown`, and the piece is not held for it: ccx does
  not call it free and does not stall on it. For an unreadable start time the message names the claim file: delete it
  if that ccx has ended. A piece that names what it uses, started beside pieces that name nothing, gets one `unknown`
  line on its own receipt ("N other pieces going at the same time did not say what they use"); two undeclared pieces
  get nothing.
- A held piece is asked about again every few seconds, also while other pieces of the same run are going (with
  `ccx q run --lanes` a round runs to its end first; held pieces give up their place when the round starts).
- `ccx q run` and `ccx batch` stop waiting after 2 hours of waiting added up. What did not start stays as it was and is
  said so (`gave_up`; with `--once` a held piece is not started and not waited for, the receipt says to run `ccx q run`
  again). `ccx batch` keeps the plan's order in its results, lists the tasks it did not run and exits 2; `ccx q run`
  exits as it always did (the two differ, as before). Left-over records are removed when read: a claim whose piece is
  certainly over at once when it names what is asked for, after 1 day when it names something else; `.tmp` files after
  1 day; unreadable ones, ones from another machine (whose process cannot be asked) and ones whose process is gone
  but whose run records cannot be read after 7 days; one whose process is still there never. Only the claims that
  name what is asked for are looked into (their run records read), so an old leftover for another port costs nothing.
- Only `port:`, `db:` and `file:` are known; `dir:` is not (write a folder as `file:<its path>`: only the very same
  path counts, a folder and a file inside it are two things). The error says how to write it.
- Not done: two worktrees of one repository writing the same file (a worktree is there to keep writers apart; the
  clash is settled when merging); same-GPU or same-quota-pool checks.
- Limits: an old leftover for something else is cleared after 1 day without looking at its run chain, and a claim
  cleared that way no longer protects a run that is resumed by hand afterwards; where ccx cannot read when a process started, a claim is `unknown` and holds nothing
  across folders (inside one queue the rule works); a sub-agent that may itself start work (`max_depth` above 1) and
  needs what its parent holds waits for it until the 2 hours end (by default a sub-agent cannot start work);
  `ccx batch --lanes` / `--merge` do not apply `uses` yet; with `--lanes`, `ccx q run` takes the claims of a
  whole round at once although a lane runs its pieces one after another, so a later piece holds its port early; on macOS
  (case-insensitive file system, no case folding here) `file:A.py` and `file:a.py` count as two things.
- Effect on real work: Unknown (fake CLIs only).
