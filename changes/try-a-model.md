- `python bench/try_model.py --to AGENT --model NEW --for OLD` (experimental): prints what trying a new model on five
  small tasks of this repository, next to the old one, would do and roughly cost; with `--budget USD` it runs them and
  says which got more right. It changes no setting. `ccx models` says of a model "to try" that no tier, routing table
  or reviewer names it.
