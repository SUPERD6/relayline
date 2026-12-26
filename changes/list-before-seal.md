- Nobody can say `ccx q done` about a piece an AI is at work on: what waited for it began before its work was there. The answer
  names the run to wait for or to stop. A piece whose `ccx q run` was cut off can still be settled by hand.
- The parts of a piece that ccx split keep the files and resources the piece had named, so two of them no longer change one file at
  the same time. A piece that waits for the split one does not hold its parts up.
- The parts of a split piece use one spending cap together, also when it is the usual one (`[run] max_usd`), which each part had for
  itself until now. What one part does not use is there for the next; `ccx q run --retry ID --max-usd N` still gives one part its own.
- On Windows and macOS, `A.py` and `a.py` count as one file when pieces of a list say what they change.
- `ccx way` whose last run did not pass its check ends as failed, with exit code 1 and how to go on; it said done.
- `ccx way --preset`: a docs stage that had done half of its work goes on after its files were put back, instead of counting as done;
  one that could not start (no disk space) starts on `ccx resume` instead of failing for ever.
- `ccx intake list` at the same time as `ccx intake pull` no longer takes back what was pulled.
