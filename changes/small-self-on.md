- **A small task stays with the AI you are using.** `routing.small_self` now ships on: for a task of at most one source
  file `ccx route` and `ccx propose` say do it yourself, and it is not offered to another agent. A task you give to a
  named agent (`ccx run --to`, "let Codex do it", a split you asked for) still goes there. The rule now holds whatever
  tier is picked: `save` and `cheapest` sent small tasks out too, without asking, and `balanced` a one-file
  task with a long brief. It steps aside, and routing goes on as
  before, with `--mode read`, an estimate of 45 minutes or more, a very long conversation, a nearly used-up quota of the
  lead's or `--needs` for what only ccx gives; it now also covers agents without price rows, and a brief that
  names only a document no longer counts as one file. A proposal it keeps with
  the lead is not counted as offered, and sending it out with `--proposal` is not taken as the person's yes. Kept: every
  command and option; `ccx config set routing.small_self off` brings back the old behaviour in every tier, and a file of
  yours that says `small_self = false` stays off.
