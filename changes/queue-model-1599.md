- **A queue piece can name its model** (#1599, #941): `ccx q add --model M [--effort E]`, or `model` and `effort` in a plan.
  It runs on exactly that model; when the account cannot use it or its quota is used up, the piece stops and says so
  instead of going on with another model or agent. Before, a plan's `model` was dropped with a warning. An `effort`
  without a `model` is still dropped from a plan, with the warning, and refused on the command line. The parts of a
  piece that splits itself keep its model. With `--lanes`, pieces that name different models do not share a session, and
  a batch shown for approval lists each named model. Run with fake CLIs only.
