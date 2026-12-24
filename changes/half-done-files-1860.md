- What an agent left half done when its program ended midway is no longer missing from the receipt (#1860):
  `files_changed` also lists what git sees changed and the agent did not name, when it gave no list or another agent
  worked in the same run before it.
- A run that goes on with such a run's conversation (`ccx run --carry-on`) names in `files_before` what was changed there
  before it took over. The review and the undo still count from the take-over, as documented: the reviewer is told the
  names, and a passed review alone no longer makes such a run `DONE`.
