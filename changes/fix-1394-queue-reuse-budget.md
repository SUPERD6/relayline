- A queue running several pieces in one reused session now checks its total budget before each piece, not only
  before the batch: once the budget is spent the next piece does not start, stays `todo`, and the receipt says
  `budget reached` (#1394).
