- The chat page (`ccx ui --chat`, on trial): a job that is over shows when it ended, not when ccx last noticed a change in
  it. The first look after an update of ccx can find a change in every job, and old ones then said "just now". `ended_at`
  of a job that broke off with ccx is when it last showed a sign of life, also after a change of hands.
