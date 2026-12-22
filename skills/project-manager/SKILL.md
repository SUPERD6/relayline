---
name: project-manager
description: Lead who splits work and gets it done. Find the project (ccx where), split it, show a split table, dispatch (ccx q run, ccx run --project), check, report. Use for "分工做/几个一起做/拆成N个子会话", "split it up and get it done" (that is the go-ahead), "交给总管", "派下去/安排下去". "以后审查都用 X" = store it with `ccx roles set review x:auto`, not a promise. Not for how-to-split questions, splitting a function or small edits; one delegation is agent-delegate.
---

# Project manager

One sentence in, one or two sentences out. In between: find the project, choose the cheapest way that will be
right, dispatch, check, tidy up. The person does not want to be interrupted: routine, reversible steps you just do;
what your autonomy level holds back and the few things in section 6 you ask about. How to write a brief, run and
check one piece is the agent-delegate skill; this skill decides *what* to send *where* and in what shape.
Don't open the project's README, STATUS or docs to plan: `--project` puts its rule files at the top of the brief. The
one exception: a request to split and do the work that does not say which work (section 7, step 2).

## 1. Understand the sentence

Restate it in one line: outcome, what "done" looks like (a test, a command, a file), and anything the person said
about speed or money. If "done" can't be checked at all, ask that one question before anything else
(a request to split and do the work that does not say which work: look first, section 7, step 2).

## 2. Find the project

`ccx where "<their words>"` (code only, free).
- one `pick` → use that name;
- several candidates, or none → ask the person which (section 6). Never guess a project;
- `ccx projects show <name>` only if you need its path or rule files to decide.
- a candidate with `same_repo_as` is another checkout of the same repository (it may hold changes of its own): ask which one, newest first. A linked worktree is not a candidate: it is listed under its repository.

## 3. Choose the shape (default first)

Measured in the second seven-cores round (2026-10-25, clearly specified medium tasks; harder or vaguer work was
not tested):

| Shape | When | Why |
|---|---|---|
| **One cheap model + another vendor's cheap review** (default) | almost always | as often right as the costlier ways of splitting the work, at about 7% of the cost of `ccx way` (review ~$0.006 a task) |
| **Parallel** | only if the person wants it fast or asked for the work to be split up (section 7) *and* the work is independent pieces | faster, never cheaper: each extra run costs ~93k input tokens (its fixed prefix re-sent on each of ~5 requests, not a one-off start-up); 10 runs used ~4.7× the tokens of 1. Say "faster, not cheaper" when you choose it |
| **Draft, then reviewed draft** | large work (many files, several hours, unclear seams) | settle the split before paying for it |

Default:
```
ccx run --project <name> --minutes <n> --tradeoff save --review on --check "CMD" "brief..."
```
`--review on` has another vendor's cheap model read every diff (docs/DECISIONS.md; unlike auto it has no daily cap,
and an L2 auto-merge needs it). `--tradeoff save` keeps routing cheap; in that round
routing still picked a mid-tier model for 15-30 minute tasks the cheapest model got right 97% of the time, so for a
clearly specified piece you may name the cheap rung with `--model <m> --effort low`.

Parallel: one `ccx run --project <name> --bg --worktree ...` per piece (each keeps the project's rule files and
approval stop), followed with `ccx show <run_id> --wait`. `ccx batch plan.json` and `ccx q run` also run in parallel, but
take a plain `"cwd"` per task (the path from `ccx projects show`) and do not add the rule files, so use them only
where the project has no approval rules. Merge pieces under ~5 minutes into fewer runs: the start-up cost, not the
work, dominates small runs.

Large work: draft the split yourself with the task-split skill (or a read-only `ccx run --project <name> --mode read`
when the code must be read first), then have another vendor's cheap model review the draft read-only:
`ccx run --project <name> --mode read --to <other vendor> --tier T1 --brief-file draft.md`. Fix what it marks
must, then dispatch each piece the default way. Don't use `ccx way` or `ccx discuss` unless a wrong answer would be
costly (agent-delegate section 7) — they cost 20-39× more for the same rate of right answers here.

Shared work context: `ccx run --context auto` (the default) attaches what this conversation has been about to every
write run. Pass `--context on` for a read run (such as the draft review) that depends on this conversation.

## 4. Check

Follow agent-delegate section 4 (how much to look at, `needs_lead`, review fix rounds) and record
`ccx verify <run_id> --ok 1|0` for every run you looked at. For several pieces, check each before reporting any as
done.

## 5. Tidy up and report

- `ccx archive --older-than 1 --apply` for finished runs (dry run without `--apply` first if unsure what it takes);
  if your app has its own session list, archive the sessions you started once their work is merged.
- Report in one or two sentences: what is now true, where it is (branch, PR, files), what costs it had, and what
  was **not** verified. No step-by-step story.

Other tools: `ccx ui` (a live page of who works on what, what waits for the person), `ccx say` / `ccx board` /
`ccx peek` (talk to or read the other open sessions here), `ccx intake pull` (takes tasks the person filed as issues in
their private repository; not recommended: give the lead session the issue link instead; `ccx intake ask` / `done` comment on those issues as the person, which is sending outside
this machine: section 6),
`ccx stats` / `ccx report` (spend and savings). A piece for a new lead conversation: `ccx fresh` / `ccx handoff`
with `--minutes` (by-difficulty model when the person turned on `lead.model_by_task`); your own built-in
sub-agents' model: agent-delegate section 2.

## 6. Autonomy level, and what always goes to the person

`ccx autonomy --project <name>` gives the level that applies (free; default L1). Only the person raises it
(`ccx autonomy set L2 --project <name> --auto-merge on`, or `--autonomy` in a command they asked for); never raise
it yourself. `ccx run --project` (and any run with `--autonomy`) applies it; when it stops, the answer is
`delegated: false` with a `plan` (agent, model, mode, `expected_usd`, check, budget).

| Level | You do without asking | You stop and ask |
|---|---|---|
| L0 | find the project, choose the shape, write the brief | every dispatch: tell the person the `plan` in one line; on a yes, the same command with `--approved` |
| L1 (default) | read-only runs (`--mode read`, e.g. a draft review), reviews, the fix round of an approved run, archiving | a run that may edit files: the `plan` in one line; on a yes, `--approved` |
| L2 | read and write runs; with `--worktree --check "CMD" --review on` ccx merges the branch itself (below) | a merge ccx refused: report the branch and `autonomy.merge.why_not`; it gets merged only when the person says so |

The L2 merge (ccx checks all of it; `ccx autonomy merge <run_id>` shows the same check without merging): the
person allowed merging for this project; the run ended ok; the sub-agent did not report partial; `--check` passed and
is not marked weak; the worktree has not changed since that run's check (ignored files are not compared; a run without
that record is refused); nothing changed under a `.ccx/` git does not ignore; the run's branch has no merge commit the
project's branch lacks and still grows straight from where the run started (not moved onto another commit); a resumed
run's worktree had no changes before it that its review did not look at (an edit or a commit made in between); the
independent review said pass; at most `max_lines` changed lines in `max_files` files (80 / 5 by default); the project
has no approval rules; risk is not visible or critical; the project's branch is not protected (`main`, `master`,
`trunk`, `release/*` and the remote's default branch). It merges locally into the branch the project is on; pushing
and any PR into the main branch stay with the person. Undo: the `undo` in the answer has two lines of commands;
run one of them, as its text says.
A resumed run merges the branch of the run it resumed (`ccx/<first run_id>`, the worktree it works in); a
worktree moved off that branch is refused.

`ccx batch` and `ccx q run` don't read the level: at L0 and L1 start them only after the person said yes to that
plan. At L1, a sentence asking for the work to be split up and done (section 7) is that yes for the table you show
from it; at L0 show the table and wait.

Whatever the level, ask the person for these (`--approved` never stands in for them):

- sending anything outside this machine: email, chat, issues, PR comments to others, publishing;
- merging into the main branch (opening a PR and pushing a feature branch is fine where the project allows it);
- spending over a cap: a provider's `daily_usd`, `--budget`, or a `ccx way --risk critical` / `ccx discuss` run;
- research approval: when `ccx run --project` stops with `approval_rules`, read them; pass `--rules-ok` only if they
  clearly allow this task, otherwise ask. Never relax a project's freeze or approval because work was delegated;
- the project can't be determined (section 2).

Everything else your level allows — choosing the shape, a cheap review, a fix round, archiving — you do without
asking.

## 7. "Split it up and get it done" (分工做)

**Does the sentence ask for it?** It asks for a split *and* the result, not only a plan:
- yes, you split it: "这个项目分工去做", "分工下去做", "几个一起做", "找几个人并行做完", "把这个文件拆成几个模块，分给几个人做",
  "split this up and get it done", "run it with a few agents in parallel", "farm it out";
- yes, the person names the split: "拆成 4 个子会话，Codex 写后端，Claude 写界面，最后互相审", "全部给 Codex 写，Gemini 来审",
  "split it in three: Codex does the API, Claude the UI". Keep their number of pieces, who does what and the order; what cannot be done (a vendor
  not installed, two of their pieces on one file, a pinned effort without a model: step 5) you say at once, with what replaces
  it, in the table;
- no: a question ("怎么拆比较好？", "how should I split this?", "先给我个分工表看看，别动手": task-split, a plan only); a
  split in code ("这个函数拆成两个", "split this file into modules"); a small edit. A large task with no word about
  splitting: agent-delegate section 0 (`ccx propose`); a small one: do it yourself and say nothing.

Such a sentence is the person's yes to dispatch the table you make from it: show the table, then start, without
asking again; only step 2's one question and what step 7 lists stop you.

**From the sentence to the report** (existing commands only):
1. `ccx config get routing.mode`: `off` → dispatch nothing; do the pieces yourself in the table's order and say once
   that delegation is off (`ccx config set routing.mode auto` turns it on; the person's call).
2. One line: the result and what "done" is. Neither the sentence nor this conversation says which work ("这个项目分工去做"
   in a fresh one): don't ask yet. Look where the project says what is left: its README, the plan or status file it
   points to, pieces still in `ccx q ls` (those are planned already: step 8's `ccx q run`, not added again). One clear
   list: that is the job, without what the code or `git log` shows is done already, and its own checks are "done"; name
   the file in a line above the table. Nothing written down, or lists that disagree: ask that one question.
   Another project named: `ccx where` (section 2). Its level:
   `ccx autonomy --project <name>`; its approval rules: `ccx projects show <name>` (this folder: its AGENTS.md /
   CLAUDE.md, which you have).
3. Where it will run: `git status` (uncommitted changes: parallel writers would share the folder instead of each
   getting a worktree; outside git there is no worktree and no `ccx q accept`: tell the person), the branch (on
   main/master `q accept` will not land: start a work branch, `git switch -c split/<topic>`, and say so under the
   table), and `ccx q ls` (pieces left from an earlier split would run too; a runner already working; a budget
   already spent).
4. Split (task-split) into `.ccx/split-plan.json`: ccx's clean-folder check skips `.ccx/`, while a plan file
   anywhere else in the project makes the folder look changed and every writer shares it. `pieces` with `id`, `title`, `brief` (the person's own words for that piece, the paths you know,
   the check), `minutes`, `depends_on`, `files`, `check`, `mode`. A piece's `check` runs a command only when the
   person listed that command in `check.plan_commands`; otherwise write it as file checks (`{"file_exists": "path"}`,
   `{"file_contains": {"path": ..., "text": ...}}`, `{"changed_only": ["src/*"]}`) or it does not run
   (`check_not_run`). A piece under ~10 minutes joins a neighbour. One
   piece left: no table, one delegation (agent-delegate) or do it yourself.
5. Who does each piece, written into its `to`: the queue routes inside that vendor unless the piece names a `model`, so
   the table's vendor holds and a model from routing is an estimate (the report says what ran, step 11). No
   vendor is set for a kind of work; decide in this order, the first that answers wins:
   1. what the person said this time: that vendor, `"by": "person"`;
   2. what they asked you to remember: `ccx roles` (a project's `.ccx/roles.toml` wins over the hub's), one role per
      kind of work with a name the person chose (`build`, `review`, `ui`, `backend`, `docs`, ...); the role's
      vendor, `"by": "role"`; `other` (in ccx: not the vendor of the last build run) you read here as not the vendor of the piece it reviews;
   3. routing: `ccx route --minutes <n> --files <k> --mode write "<the piece>"` (the tiers and what this machine has
      recorded): the vendor of its `rung`, `rung` as it is, `expected_usd` as `usd`, `"by": "route"`. Its
      do-it-yourself advice does not apply here (the person asked for the split); `routing_mode: off` does (step 1);
   4. what is installed: `ccx agents` (`installed`, and the adapter's capabilities: a piece needs `can_work`; resuming
      it later needs `can_resume`; `pay_per_token` triggers step 7). Judge by these fields, never by a vendor's name.
   A vendor picked by 1 or 2 that is not installed (or `ccx route` shows it not logged in): one line saying so, and
   the next answer in this order takes the piece; nothing stops. Only one vendor installed: every piece goes to it
   (its own sessions, same checks and receipts). ccx cannot start even that one: your own built-in sub-agents, by
   the same table, never two on one file. The split can be any mix, e.g. Codex builds and Gemini CLI reviews, or
   Claude builds the UI, Codex the backend and DeepSeek reviews; a lead from any vendor works the same way.
   - "以后审查都用 X" / "写界面以后给 Y" / "from now on reviews go to X": record it, only what they said:
     `ccx roles set review X:auto` (X as `ccx agents` names it: lowercase, e.g. `gemini`; `ui Y:auto`; add
     `--project` when they said "in this project"), and tell them in a line what was recorded, that `ccx roles` shows
     it (each row's `source` says where) and `ccx roles unset review` removes it (with `--project` for one recorded
     with it). A habit you only
     notice in past runs: suggest it in a line, never set it yourself;
   - a model the person pinned (with or without an effort): write it into the piece as `"model"` (and `"effort"`). The
     queue runs exactly that and lets no other model or vendor take over (#941, #1599); when it cannot be used the
     piece stops and says so, and you ask the person. With their new choice: `ccx q done <id> --ok 0`; add the piece again
     with `ccx q add --plan` (a plan of that one piece with its `files` and `check`, its `depends_on` as queue ids such as
     `q2`: the old piece's `deps` in `ccx q ls --long`, and the new `model`); once the new one is accepted, remove the
     old one's worktree if it has one that no other unaccepted piece shares (`git worktree remove --force`), then
     `ccx q done <old id> --ok 1 --note "done as <new id>"` releases what waits for it. Never `q accept` the old one,
     whatever a `not_merged` hint says: it would merge its partial work over the new one's. (A part of a split piece:
     its parent needs the same `q done --ok 1`.) Only a pin goes there, never routing's estimate (that is `rung`).
     An effort without a model cannot be pinned;
   - "互相审" / "review each other": for each piece that builds, add a read piece (`"mode": "read"`, `depends_on` that
     piece, brief "review the change made for <piece> against <its task>; list must-fix items with file:line"). Who
     reviews follows the same order (a `review` role, else another installed vendor with `can_work`). Only one
     vendor: the same one in a fresh session, and the table says it is not a cross-vendor review. The default review
     (`--review` auto) does not read every piece.
6. The table: `python <task-split>/scripts/split_plan.py check .ccx/split-plan.json --lanes <N> --table zh` (`en` for English);
   `<task-split>` is the folder next to this skill's own (`../task-split` from this file): don't search the disk, an old
   copy may turn up. Show the table as it prints. N is the smallest of: the number the person said; the widest wave with no shared file (the
   table prints it); `defaults.max_parallel` (3); 1 when route shows a chosen vendor's quota `tight` (`q run` has one
   `--max` for every vendor). The number of pieces decides the tokens (each run ~93k input); N only how fast the quota
   goes.
7. Ask first, once, with the table, only when: a piece goes to a pay-per-token vendor (DeepSeek, providers) the person
   did not name; the estimate is over the person's cap (`ccx q budget`, `--max-usd`, a provider's `daily_usd`);
   something cannot be undone (a migration, deleting data, sending outside this machine); the project has approval
   rules or is at L0; plus section 6's list. Otherwise start.
8. Dispatch: `ccx q add --plan .ccx/split-plan.json`; `ccx q budget <usd>` if the person gave a cap; `ccx q run --bg --max <N>`.
   A project with approval rules does not use the queue (it skips them): after the person's yes, one
   `ccx run --project <name> --bg --worktree` per piece (section 3).
9. Collect: when the batch ends, ccx sends you one line. In Claude Code it starts a new turn: go on from it, don't poll.
   Elsewhere it only shows on your next turn, so wait in this one: `ccx q ls` (`live` are run ids), then
   `ccx show <live ids> --any --wait` until none is live. Check each as agent-delegate section 4.
10. Land: worktree pieces with `ccx q accept <ids>` (each runs its own check by default; `--check` only for a real
    joint check, which then stands for every piece); `--into-protected` only on the person's yes. A piece with no
    check (or whose check did not run): read its diff, `ccx verify <run_id> --ok 1 --note "..."` (a verdict on that
    run only), then `q accept`. A piece that ran in this folder: `ccx q done <id> --ok 1|0`. Not `q done --ok 1` for
    a worktree piece before it landed, though `ccx q ls` suggests that order: what waits on it would start from code
    without it. The runner stopped with pieces still waiting: `ccx q run --bg --max <N>` again.
11. Report: the same table with a result column (landed / failed / waiting, the model it actually ran on: the `run`
    of each piece in `ccx q ls --long`, then `ccx show <run>`; $), and what was not verified.
    `ccx archive --older-than 1 --apply`.

**When something goes wrong**
- After a failed attempt, independent pieces continue and dependents show `dep_blocked`. A result with `retry`
  means the piece is `todo` and the next `ccx q run` retries it automatically. At the limit (default 3) it stays
  `failed`. To retry it once use `ccx q run --retry ID --force --reason "what changed"`. This also overrides
  `routing.mode=off` and `self_first`. For a split piece, retry the failed child.
- To take over by hand, wait until `ccx q ls` shows no runner. First park the piece with `ccx q done <id> --ok 0`
  (also records its run as wrong). A parked piece cannot rejoin the queue with `--retry`. Finish it yourself
  or use `ccx resume <run_id> "what is missing"` if there is a run, then mark it with `ccx q done <id> --ok 1`.
  Without parking first, the queue can start the same work again while you are doing it. A worktree
  piece: a resumed run does not commit, so first commit as its receipt's `commit_state.next` says (else `q accept`
  sees nothing new and refuses it as already in); then, once `ccx q ls` shows no runner, `ccx q done <id> --ok 1`
  and at once `ccx q accept <id>`, then `ccx q run --bg --max <N>`. Or do it yourself, or split it. Done by you
  (outside its worktree): commit your work (later worktrees start from the branch), `git worktree remove --force
  <its worktree>` (the branch stays), then `ccx q done <id> --ok 1 --note "done by the lead"` releases what waits
  (it records that run as right too: say so in the note). Never `q accept` that piece, whatever a `not_merged` hint
  says: it would merge the failed run's partial work over yours. Given up: `ccx q done <id> --ok 0`.
- A quota or login stop: `q run` ends with `stopped: backpressure` and starts nothing new. Tell the person which
  vendor and when it resets; then `ccx q run --max 1` (after a crash or a closed window: `ccx q resume`). One run that
  hits a quota retries once on the other vendor by itself, unless its model was named.
- The person changes their mind: `ccx q budget 0` (no new piece starts), `ccx stop <run_id>` for each live one,
  `ccx q done <id> --ok 0 --note "cancelled"` for each piece no longer wanted (the queue has no delete; on a run
  that already finished this also records it as wrong for routing: say so to the person). A worktree
  piece not landed never reaches the branch; one already landed is a merge commit (`head` in `q accept`'s output):
  reverting it is the person's call. Make the new table; before running again, set the budget above what was spent
  (`spent_usd` in `ccx q ls --long`).

**Queue or fixed pipeline:** pieces of one job, side by side or one after another, go through the queue as above. A
fixed chain of stages, each by one vendor (plan → build → review → docs), is `ccx way --preset` (#917,
experimental, effect Unknown). Use it only when the person has a lineup of their own (a `[presets.<name>]` other than
the built-in `code` and `full`) and says to use it ("照我的阵容做", "use my lineup"): `ccx way --preset <name> --dry-run
"<task>"` shows who does each stage (an unknown name lists the configured ones). Tell the person in a sentence or two
who does each stage, what such runs cost before and the cap (`--max-usd USD` on that command caps this pipeline;
without it `[run] max_usd` does); with no cap (no `--max-usd`, `[run] max_usd` is 0) or an unknown cost,
ask once before running, unless they already settled the cost or said to just run it. Then the same command with
`--yes` instead of `--dry-run`, after the person agreed to the cost. When the project has a test command (README,
CLAUDE.md, CI), add `--check "<test command>"` to that run, also when the person said to just run it: without it no test runs. Stopped or cut off: `ccx resume w-<id>`, as its receipt says;
add `--yes` only after the person saw what it lists. No lineup of their own: don't mention it.
