- **A provider you added without a `daily_usd` has the default one ($1 a day).** That is what the manual says of every agent billed
  per token, and every `[providers.*]` entry counts as one, also with a sign-in or on a server of your own. A model of it that has no
  price is refused, as with the others: write `prices."<model>"` beside it (0 for a free server). To let it spend more, write its
  `daily_usd`. As a reviewer it still needs a `daily_usd` (or `run.paid_daily_usd`) you wrote.
