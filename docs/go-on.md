# Work that goes on by itself

English · [中文](go-on.zh.md)

Experimental, off as shipped. Two switches:

```
ccx config set run.go_on lists       # a queue you said yes to goes on after a usage limit, a restart, a power cut
ccx config set run.go_on true        # single runs too (Windows)
ccx config set run.keep_awake true   # Windows, macOS: no sleep while a run is at work
```

## What goes on, and when

| What stopped it | When it goes on |
|---|---|
| A usage limit whose end the tool named, or that ccx reads from its quota (the fullest window) | two minutes after that; a sleeping computer is woken for it |
| A restart, a shutdown or a power cut while it was at work | when you sign in to Windows |

**A queue goes on too, when you said yes to the whole of it** (`ccx q nod`, [docs/advanced.md](advanced.md)): at the same moments ccx starts
`ccx q run` for that folder again, which finds out by itself what was cut off and what is left; the `--max-usd`, `--max` and `--lanes` you gave hold again (a cap you name later counts instead, for the pieces that call starts: one with `--retry`, or those it gets to with `--approved` or `--grant`; for the whole list: `ccx q run --max-usd N` without these).
With the [person check](grants.md#person-check-windows-hello) on, your yes in its window to a `--max-usd` above what the pieces had holds for these starts too, for the pieces your yes to the list covered when that run began, if the window said so (only when `run.go_on` is on and there are such pieces by then, and the command has no `--once`, `--approved` or `--retry`). A piece that has begun keeps the cap it got. A piece you add or change after that, and say yes to, keeps the cap it has; so does every piece when the check was switched on only later. The same command typed again asks you about them. No window comes up while nobody is there. A tool that did not say when its limit is
back, or another reason why nothing got further: it is tried again after 10 minutes, then after twice as long each time, six times, and the
computer is not woken for that. So it is when the list got further first and then stopped for another reason, a full disk say. A question a piece asks you, and a piece that needs a yes of its own, keep waiting for you. In a project at
level L0 your yes to the list does not cover the pieces that change files: raise the level and run `ccx q run` yourself.
Where nothing is left but pieces that wait for your answer, or for a review that comes later (`review.late`), the list goes on as soon as that is there; that needs no alarm, so it does not depend on `run.go_on` or on Windows.

**A queue goes on as well once somebody is there**, on every system: when you begin or go on with a conversation (in a tool that has ccx's
start hook, `ccx sync`), and while ccx's page (`ccx ui`) is open, which looks every minute. Then a queue whose time has come, or that a restart
cut off, is started as the alarm would have done it, after the same checks. So it goes on where there is no alarm (Linux, macOS) and where Windows refused one;
`ccx q ls` says which of the two it is. It gets the settings of that moment, but no login for Claude, OpenAI, DeepSeek or Gemini of the terminal you happen to be in: a key such as
`ANTHROPIC_API_KEY` only when the queue was started with one. On Linux and macOS, which do not say when they were shut down, one whose window you
closed is taken off the list at the next conversation, page or `ccx q` command; restart before any of these and it looks like one the restart cut off.

It goes on through an ordinary `ccx resume` in the same conversation. The caps, permissions, approvals and allowed models are
those of that moment, and nobody is there to say yes: what needs a yes is refused and waits for you.
When several vendors had the job and all are out of quota, it goes on when the first of them is back: ccx asks the one that had it
last, and if that one is still out, the job moves on as usual. After such a wait each vendor may have one more turn; after a restart or a power cut
those that had theirs do not get another. Nobody goes on that is weaker than the model the job began with (or climbed to), however often it waits. It stays one
job, and what every vendor used counts towards its one cap; without a cap (`--max-usd`, `[run] max_usd`) every wait may cost one more turn of each.
What you held the run to stays (`--no-subagents`, `--subagents`, `--budget`, `--no-escalate`, `--no-fallback`, `--review`, `--context off`).

**A queue waits for its branch.** When another branch is checked out in the folder than when the queue stopped, and one of its open
pieces would change files, it does not go on there, also when you switch while it is at work by itself: it stops before the next
piece. `ccx q ls` says which branch it waits for; ccx looks again every half hour while the computer is on, for a week. To go on
where you are now, run `ccx q run` yourself: from then on it is that branch. On no branch (a detached HEAD) it goes by the commit; commits made right there count as the same place.
Pieces that only read, and folders without git, are not held up. An answer or a review that comes while another branch is there
waits in the same way; with `run.go_on` off nothing looks again, so go back to the branch and run `ccx q run`.

**Only while plugged in.** On battery nothing is woken, started or kept awake; ccx looks again every half hour while the
computer is on. Whether an alarm may wake the computer is decided when it is set. Plugged in then and unplugged while asleep: Windows' own
setting for wake timers on battery decides whether it wakes; no work starts then. On battery then and plugged in later: it is not
woken, and the work goes on once the computer is on. From the alarm until that work ends the computer is kept from going back to
sleep, whatever `run.keep_awake` says. Without a network, or with too little room on a disk (`run.min_free_mb`), ccx also looks again every half hour.

**Never by itself:** a run you stopped, judged or went on with yourself; one whose window you closed; one whose folder
is not as it left it (a file, a commit, another branch, `ccx undo`), or where somebody is at work; a write run that goes on from one whose work `ccx undo` took out of the project and that was not put back by then (the answer names those that wait for a limit in `will_not_go_on`); a queue without that yes, or one you ended yourself (`--once`, Ctrl+C, `ccx stop`, also when the computer went down before the stop was confirmed); work that is done and only waits for its review (`review.late`), and reviews and other runs ccx starts itself; anything billed per token
(`--to deepseek`, `--to dsh` and the like, also when only its reviewer, named in the work or in `[review]`, is; for a queue also when `routing.auto_paid` is on); a run in a project at level L0; after `ccx stop --all`; after a week; after three times in a row that got nowhere.
Nor does it spend money past a plan with nobody there: a tool that is nearly out of quota and would go on for money, or may, waits for its reset, also where you agreed to that
in `quota.paid_overflow` ([features.md](features.md#paid-use-past-the-plan)); a run you start yourself goes by your yes.
For a single run ccx looks again every half hour then and does not wake the computer; for a queue it does, at the reset.
All of this is looked at when the alarm rings and once more right before the work starts. A limit that is back only in more than a week
is not waited for.

You see it in three places: the receipt of the stopped run says when it goes on, or why it will not (`go_on`); the receipt of the
run that went on says when that was, why, and how many times this job has done so (`went_on`), and so does the page's list of what waits for you.
For a queue, the answer of `ccx q run` and `ccx q ls` say it.

## What it leaves on your computer

One entry in the Windows Task Scheduler, `\ccx-go-on-...`, and while a run waits for its limit a second one, `\ccx-go-on-...-wake`
(the only one that may wake the computer). For your account only: no administrator, no password, no
program that keeps running, no window. They are registered when a run starts or begins to wait, and deleted when none is at work or waiting. If ccx
itself is gone, Windows deletes them after 8 days. If Windows refuses one, the receipt says so and the work itself goes on as usual; a queue then goes on once somebody is there.
On Linux and macOS nothing is left: only ccx's own list, `state/go-on.json` in its folder.

- Not this one: `ccx stop <run_id>`; for a queue `ccx q nod --off` in its folder.
- No single runs, but queues: `ccx config set run.go_on lists`.
- All of it: `ccx config set run.go_on false`. The entries are deleted at once.
- What there is now: `ccx doctor`, line "goes on by itself".

`run.keep_awake` asks the system not to sleep by itself while a run is at work and the computer is plugged in. The screen still goes dark, you
can still send it to sleep, and nothing is changed in the system's settings.

## What it does not do

- Linux and macOS: no alarm and no single runs; a queue goes on once somebody is there. `run.keep_awake` does nothing on Linux.
- The entries start ccx with the variables of your Windows account. One set only in the terminal you gave the work from (a proxy, say) is missing.
- A computer that is switched off is not switched on, and after a restart nothing goes on before you sign in.
- A window closed on a run or a queue, followed by a power cut before the next ccx command, or by an orderly shutdown within three minutes,
  looks like one the computer's going down ended, and goes on.
- A run that a power cut ended could not write down how it left its files; there ccx goes by the times of the files.

Evidence: **engineering check**, with fake AI tools. With the real Task Scheduler of GitHub's Windows Server and a fake Claude Code
(2026-12-24, two runs): the entry was registered, started ccx 62 seconds later, the work went on and ended, and nothing was left (one run; a queue went
through this only on Linux, without the Task Scheduler; there also in processes of their own: cut off, "restarted" by dating its sign of life before the start of the computer, begun again by the start hook); registering takes
about 0.08 s, `run.go_on false` 0.15 s. **Unknown:** waking a sleeping computer, going on after a real restart or power cut
(a restart by Windows Update may end the AI tool first, and the run may then look like an ordinary error), a real tool's limit.
