# Work that goes on by itself

English · [中文](go-on.zh.md)

Experimental, off as shipped. Two switches:

```
ccx config set run.go_on true        # Windows: go on after a usage limit, a restart, a power cut
ccx config set run.keep_awake true   # Windows, macOS: no sleep while a run is at work
```

## What goes on, and when

| What stopped it | When it goes on |
|---|---|
| A usage limit whose end the tool named | two minutes after that; a sleeping computer is woken for it |
| A restart, a shutdown or a power cut while it was at work | when you sign in to Windows |

It goes on through an ordinary `ccx resume` in the same conversation. The caps, permissions, approvals and allowed models are
those of that moment, and nobody is there to say yes: what needs a yes is refused and waits for you.

**Only while plugged in.** On battery nothing is woken, started or kept awake; ccx looks again every half hour while the
computer is on. If it was plugged in when the alarm was set and is unplugged while asleep, Windows' own setting for wake timers
on battery decides whether it wakes; no work starts then.

**Never by itself:** a run you stopped, judged or went on with yourself; one whose window you closed; one in whose folder
something changed since (a file, a commit), or where somebody is at work; a piece of a queue (`ccx q run` goes on with
those, and what waits there for an answer or a yes keeps waiting); reviews and other runs ccx starts itself; anything billed per token through a
provider (`--to deepseek` and the like); a project at level L0; after `ccx stop --all`; after a week; after three times in a row that got nowhere.

You see it in three places: the receipt of the stopped run says when it goes on, or why it will not (`go_on`); the receipt of the
run that went on says when that was, why, and how many times this job has done so (`went_on`), and so does the page's list of what waits for you.

## What it leaves on your computer

One entry in the Windows Task Scheduler, `\ccx-go-on-...`, for your account only: no administrator, no password, no
program that keeps running, no window. It is registered when a run starts and deleted when none is at work or waiting. If ccx
itself is gone, Windows deletes it after 8 days. If Windows refuses it, the receipt says so and the work itself goes on as usual.

- Not this one: `ccx stop <run_id>`.
- All of it: `ccx config set run.go_on false`. The entry is deleted at once.
- What there is now: `ccx doctor`, line "goes on by itself".

`run.keep_awake` asks the system not to sleep by itself while a run is at work and the computer is plugged in. The screen still goes dark, you
can still send it to sleep, and nothing is changed in the system's settings.

## What it does not do

- Linux: nothing. macOS: only `run.keep_awake`.
- The entry starts ccx with the variables of your Windows account. One set only in the terminal you gave the work from (a proxy, say) is missing.
- A computer that is switched off is not switched on, and after a restart nothing goes on before you sign in.
- A window closed on a run, followed by a power cut before the next ccx command, looks like a run the power cut ended.

Evidence: **engineering check**, with fake AI tools. With the real Task Scheduler of GitHub's Windows Server and a fake Claude Code
(2026-12-24, one run): the entry was registered, started ccx 62 seconds later, the work went on and ended, and nothing was left; registering takes
about 0.08 s, `run.go_on false` 0.15 s. **Unknown:** waking a sleeping computer, going on after a real restart or power cut, a real tool's limit.
