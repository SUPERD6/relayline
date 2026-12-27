- **A verdict counts for the task it was given to.** With a session kept between tasks (`--seat`, `--lanes`),
  the verdict on the second task was also counted for the first one, in who gets what right and in how often routing's
  estimate held. They are apart now. A verdict on the second or a later follow-up of a task was not counted at all; it is.
  Routing's estimate is compared with what the first round achieved: a task that failed first and was put right in a
  resume no longer counts as a hit.
