- After a question about a piece of work, or an answer to a note on the board, whoever goes on with it still hears what a review of the work found, that it changed nothing or that it ended without
  an answer (before: "failed", without the reason), and a later piece of the queue still hears the state of the work and where its changes are. A yes to such an answer no longer takes the work off the lists of what waits for you.
- `ccx autonomy merge` does not put in work that goes on, in the same folder, with a run you had put aside (`ccx verify RUN --dismiss`), unless you said yes to the later run. What it merged is written down before anybody can
  give a verdict on it, so that a no given at that moment is told that the work is in. `ccx verify RUN --ok 1` of a run whose change you had left out says that it stays out.
- A piece of merged work whose last check ran no test is not called done.
