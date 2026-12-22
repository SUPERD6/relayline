- `routing.guess_difficulty` (experimental, off): a `ccx run` or `ccx batch` task nobody gave a difficulty gets one from
  the words of its task, so that learned results pick among the models in `[tiers]` for it too, once there are any, and
  its outcome is learned from. No model is asked.
