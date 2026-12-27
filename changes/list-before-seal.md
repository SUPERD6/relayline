- A list of work with your yes (`ccx q nod`) goes on by itself once what it waited for is there: your answer to a
  question, on the page or with `ccx q decide`, or a review that was made later. Until now somebody had to type `ccx
  q run` again. It is started as you started it, with the same caps (while Windows Hello is asked for: a piece that
  had not begun keeps its own cap, when that is lower). One that you stopped, ran with `--once` or whose window was
  closed, one you never started, and one with a piece that is or may be billed per token wait for you, as before.
- Where `run.go_on` is off on Windows, `ccx q run` says how a list that a usage limit stopped can go on by itself.
- Nobody can say `ccx q done` about a piece an AI is at work on: what waited for it began before its work was there.
  The answer names the run to wait for or to stop. A piece whose `ccx q run` was cut off can still be settled by hand.
- The parts of a piece that ccx split keep the files and resources the piece had named, so two of them no longer
  change one file at the same time. A piece that waits for the split one does not hold its parts up.
- The parts of a split piece use one spending cap together, also when it is the usual one (`[run] max_usd`), which
  each part had for itself until now, and parts that are split again still use that one. `ccx q run --max-usd N` is then
  one cap for all the parts of one piece (the piece's own one holds when that is lower), not N for each. A part
  that others wait for may use what there is, and what it does not use is there for the next; `ccx q run --retry ID
  --max-usd N` still gives one part its own. What you typed for the list holds for the parts that are still open until
  you type something else (`0`: no limit).
- On Windows and macOS, `A.py` and `a.py` count as one file when pieces of a list say what they change.
- `ccx way` whose last run did not pass its check ends as failed, with exit code 1 and how to go on; it said done.
- `ccx way --preset`: a docs stage that had done half of its work goes on after its files were put back, instead of
  counting as done; one that could not start (no disk space) starts on `ccx resume` instead of failing for ever.
- `ccx intake list` at the same time as `ccx intake pull` no longer takes back what was pulled.
