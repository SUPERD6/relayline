# Late review (experimental, off)

English · [中文](late-review.zh.md)

Work that is due an independent review can end when nobody from another company is able to give one: their quota is used
up. As shipped, such work ends with no review, or with one by a fresh session of the company that wrote it, which counts
as not reviewed. With

```bash
ccx config set review.late true
```

it is marked **not reviewed yet** instead, and ccx reviews it by itself once somebody can. Tested with stand-in agents
only, never with the real ones.

| What it says | When | What it means |
|---|---|---|
| `not reviewed yet` | a review was due and nobody without a hand in the work could give it | Not finished. `ccx autonomy` and `ccx q accept --all-ready` leave it alone. You may still accept it: that is recorded as accepted unreviewed, and the review still comes |
| `pass` | an agent of a company that wrote none of it reviewed the whole change, now or later | The same as any independent review |
| `reviewed by each other` | two companies (or more) wrote the change, one after the other, there is no other one that can review it, and each part passed with a company that did not write it | Finished, but nobody without a hand in it has seen the whole. An automatic merge refuses it: it goes in on your word. In a list you said yes to it counts as reviewed, see [below](#in-a-list-you-said-yes-to) |

Work that is not due a review (a small change with a check that covers it) is never marked.

**When it happens.** ccx keeps no program running for this. A command of ccx, the start of a session that has the ccx
hooks, and an open `ccx ui` each look whether a review is owed, at most every two minutes, and then make it in the
background. If you do none of these, nothing happens until you do. Whether to wait it decides by what is on record on
this machine (only Antigravity, which keeps no such record, is asked for its numbers when it may go on for money past
its plan). Right before a review, an old reading is refreshed as before any run (`quota.auto_refresh_min`), and after a
refusal it waits at least ten minutes. When this computer has no network or too little space, ccx stops looking for
that moment and tries again later; that is no failure. One that fails five times for another reason (its own copy fills
the disk, say) waits for you, and says so.

```bash
ccx owed              # what is not reviewed yet, why, and whom it waits for
ccx owed --run [ID]   # make the reviews that can be made now
```

A sub-agent may look, not start them: that is refused, and does not count as one that failed.

An agent billed per token gives late reviews only where you wrote it as a reviewer in `[review]`, and within its
`daily_usd`, like any review by it. When that is used up for today and nobody else can, the work waits for tomorrow. When a late review runs into
its share of the day's money, that agent is not asked again before the next day, for no review at all, unless you raise
the limit it ran into (`daily_usd` or `run.paid_daily_usd`); another one that can work again is.

A review of a piece of the queue also waits while the budget of its queue or piece is used up or its list is stopped.

**What is reviewed.** The files as the run left them, in a temporary copy: work that goes on in the folder is neither
stopped nor mixed in. The mark, the files, the run's record, its session and its worktree are kept until then, over a
restart too; `ccx project close` counts such work as unfinished ([tidy.md](tidy.md)).

**When it finds problems.** They go back to the agent that wrote the change, once, as after any review, and the fix is
reviewed again. ccx asks you instead, and starts nothing, when the files were changed since, when you already accepted or
rejected the work, when it had its round of fixes before, when the run's spending cap is reached or the budget of its
queue or piece is used up, when its list was stopped, when it is not known whether the run changed settings of the
repository that start programs, or when ccx only proposes in that folder by now: its autonomy level is L0, or cannot be
read. The level is looked at right before the fix, not when the work was given out; the review itself is made at any
level. A review that comes to no clear answer ends the wait too, as it does right after a run: it says so and never
counts as a pass. A piece of the queue you had accepted before is held back by `ccx q accept` until you say again that it
is ok (`ccx verify RUN --ok 1`).

**When the work went on meanwhile.** A resume that carried on from exactly what the run left is reviewed together with it,
once for both; where that one waits to go on by itself ([go-on.md](go-on.md)), the review waits for it. A new task in the same session, or a resume after somebody else's commit or edit, settles nothing for the
run before: that one gets its own review.

**To stop one that is being made:** `ccx stop ID` with the run's id. The work stays as it is and not reviewed, and ccx does not try
again by itself; `ccx owed --run ID` does. `ccx owed` says `being_reviewed` while it lasts. If the review is over and the
fix after it has begun, the stop goes to the fix: the answer names that run, and it may have changed files halfway.

**When two companies wrote it** (or more: the same holds for each part)**.** Any third company that can work reviews the whole. If there is none, or it has no quota
either, whoever comes back first decides: the third one reviews the whole, or, once both writers can work, each reviews
the part of the other. ccx keeps the state of the files at the moment of the hand-over for this. If that is missing it
does not guess who wrote what: the work stays `not reviewed yet` until a third company can look, or you do. The same when
somebody edited a new, uncommitted file of the job between two of its runs, or any file while a run was being reviewed as it
ended, and when a file that `.gitignore` left out at the hand-over is in the change later. Where only one of the two changed
something in the end, the other reviews that once both can work again, and it still counts as reviewed by each other, not as independent.

<a id="in-a-list-you-said-yes-to"></a>
**In a list you said yes to** (`ccx q nod`)**.** There, reviewed by each other counts as reviewed: when the piece's check passed too, it is done, the next
piece goes on from it, and `ccx q accept --all-ready` takes it with the others. The price: no third company saw the whole. `ccx q ls` and the answer of
`ccx q accept` say so in its line (`each part was reviewed by a company that did not write it, no third company saw the whole`), and the receipt of the run names who
wrote and who reviewed each part. Every part has to be reviewed by a company that did not write it, a fix after such a review too: one that nobody
reviewed again, or of which the record does not say who reviewed what, waits for you. So does a piece without a check, one of which an earlier
run or try left changes that nobody reviewed (see [below](#what-a-review-did-not-see)), one you changed or turned down, every piece that was not
done yet when you stopped the list or took your yes back, every piece of a list run with `--gate`, and one that was finished before you said yes, also when only its
review was still to come and you say yes anew meanwhile. Accept those by name. What was done before you took the yes back stays done; of a piece done in a copy of its own, no other one goes on any more until you accept it. Without a yes nothing changes: such work waits for your word.

<a id="what-a-review-did-not-see"></a>
**What a review did not see.** A piece of a list (`ccx q`) that works in a copy of its own and meets a usage limit in the middle goes on there in the same conversation; in a list you said
yes to, so does one that needed an answer of yours or still has a rest to do; in any list, so does one you stopped and sent on again (`ccx q run --retry`). ccx commits such a piece only once it does not
go on there any more, so the size of all of it decides whether a review is due, and the review sees all of it, whoever wrote which part. Until then the work of a piece you stopped is in its copy, not committed.
The count begins later when ccx had committed in between all the same (a piece that ended unfinished and went on with `ccx resume`, work of an earlier
version of ccx) or when somebody changed or committed something in the copy meanwhile. A pass then reads `pass (only what this run changed: …)`. If no review saw the part before, the piece is not done,
also when what came after was too small for a review or its reviewer did not say that it saw everything. Only a part that was finished, checked and itself too small for a review is no reason to wait, nor is anything when reviews are switched off.
`ccx q accept --all-ready` leaves a piece that waits, no other piece goes on from it, and `ccx q ls` names the run and the files (`nobody reviewed what run … changed before: …`). Look at that part, then accept the piece by name.
`--all-ready` also leaves a piece that stands as done when nobody saw a part of it: an earlier version of ccx called it done, or you went on with it by hand (`ccx resume`) and what was added still waits for its review.
What you committed there yourself counts as seen by you. In the project folder nothing of this changes the piece: only the words of the pass say it. A try that is begun anew there finds what the
last one wrote, and its review does not say so.

**Limits**

- With only one company's agent installed nothing changes: there is nobody to wait for.
- The kept files are objects in the repository that no branch names, and git removes those after about two weeks (`git
  gc`). A review that comes later than that cannot be made; the work stays marked. Outside git nothing can be kept.
- `review.mode tests` is not covered.
- What somebody else edits in the same folder while a run works, or while its check runs, counts as the run's own.
- New repositories inside this one, and files outside the folder it worked in that git does not track and
  that it did not name as its own are not in the diff of a late review: the text of another session's file goes to nobody. The reviewer is
  told their names, and the review names them too. When one of them may be part of the work, a pass is in doubt and does not count: look at
  those files yourself. (A new file outside the folder is taken for somebody else's when the run said what it changed and did not name it.)
- Of a large untracked file that changed, and of those after the first 5000, the reviewer is given the beginning as it is now; what was in it before is not known. When two
  companies wrote the change and it changed again after the first one, the reviewer of the first part is told its name only, and a pass is in doubt.
- An ignored file that the second company moves or copies into the work under another name counts as written by that one.
- While it is on, every run that may write files has git store the new and changed ones at least twice, and once more
  for each run it goes on from or agent that takes over (at most a minute each): noticeable with big files that `.gitignore` does not leave out.
- A late review uses quota like any other, without asking again. It counts against the run's own `--max-usd`
  and, for a piece of the queue, in what the piece has cost.
- Nobody clicks through a user interface as a user would: only the change is read.
- To switch it off for one command, set `CCX_NO_LATE_REVIEW=1`. Work already marked stays listed in `ccx owed`.
