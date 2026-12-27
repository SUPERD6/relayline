- While an AI that ccx started changes files, an ordinary `git push` of that AI to the project's remotes does not go
  through; you and your own sessions push as always, and nothing is written into the repository. ccx also looks before
  and after whether the remote's main branch moved; the AI starts once the remote has answered, or after 5 seconds. When commits were pushed from the project itself, the job is no
  ordinary done (`main_moved`; one that failed keeps its ending): its receipt says so and "waiting for you" lists it until you have looked. When nothing
  shows who moved it, or the remote did not answer, only the receipt says so. `ccx run` says it when it starts, the
  first change of a project and `--dry-run` beforehand. Fetching, committing and pushing to another repository work as
  before. `ccx q resume` leaves a piece that ended `main_moved`, and one whose check already failed before the work, to a person instead of
  doing it again. It is no wall against a program that sets out to push ([threat model](docs/threat-model.md#what-only-you-decide)).
