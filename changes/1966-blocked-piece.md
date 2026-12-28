- The shared API now lists a queue piece under `needs` when a spending cap blocks its start and it has no current run.
  The suggested cap for a retry includes earlier spending on that piece. The API offers a retry command only when
  it could read the queue in full and the command selects the original queue (#1966).
