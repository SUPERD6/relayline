- After `ccx models use`, ccx compares the new model with the one it replaced from your judged runs: at every tenth
  judged piece `ccx verify` looks once, and says so (`model_note`) when the new one is clearly worse; `ccx models` shows
  the last look: how many pieces were not right the first time and how many it would be of two equally good models.
  Nothing is taken back by itself. Before a look, finished work nobody judged for 12 hours gets the "probably right"
  verdicts a session start gives.
- `ccx models` says how to take each replaced model back: how many times `ccx models back`, and that later changes of
  that tool go back with it. It said `ccx models back` for all of them, which undoes only the latest change.
- `bench/try_model.py` warns when a short name (`opus`) is given as the new model, and when the new model already runs
  in place of the old one.
