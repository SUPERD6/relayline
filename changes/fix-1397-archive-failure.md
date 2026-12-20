- A session that could not be archived or restored is no longer logged as done: the next `ccx archive` retries only the
  failed ones, the command exits 1 and lists them under `failed`, and the clean-up at session start gives up after three
  tries. Interrupted transcript copies leave the original and any previous copy intact. A failed Codex archive retry
  keeps a pending restore available, and the harness audit counts only successful archives (#1397).
