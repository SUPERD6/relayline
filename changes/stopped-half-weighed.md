- **A piece of a list that was stopped and went on is reviewed as a whole.** Whether a review is due was decided by what came
  after the stop alone, and a piece could end as `done` with a part in it that nobody had looked at. ccx now leaves a stopped
  piece uncommitted in its copy until it does not go on there any more, so the whole piece counts and the reviewer sees all
  of it. Where that cannot be (somebody was at the copy in between, an older commit of ccx), the piece waits for you and
  `ccx q ls` names the part, also when what came after needed no review or its review was incomplete. `ccx q accept --all-ready`
  leaves such a piece also when it already stands as done. Line of #2354.
