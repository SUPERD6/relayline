- `python scripts/perf.py now=. before=../old` measures ccx itself, several checkouts side by side with fake AIs: how long
  each step takes with many finished jobs in the hub, the page, memory, programs started, jobs at the same time, and the
  words an AI has to read because of ccx.
- Quicker, with the same answers: the settings are parsed once per command (the hook at every message takes about an eighth
  less time), git is asked once about a config file that stays as it is (a job that writes starts some ten programs fewer),
  an acceptance command is looked up among all earlier runs only when one of them was judged wrong (a job that writes, with
  5,000 finished jobs: about a fifth less), and the page keeps the titles it has made (its refresh then: about two fifths less).
