- A job in two repositories (`ccx run --also FOLDER`) can be done by its check: when `--check` passed and files changed in the second
  folder, ccx runs it once more in copies of both without that change. It counts when a test fails there; when it passes there too, or that
  cannot be told (no test was seen to fail, say), or the job wrote or changed tests, test settings or a script that the command
  names on that side, it stays "unconfirmed" with the reason. This costs one or two more runs of the check, no AI. Tried with fake CLIs (#2250).
