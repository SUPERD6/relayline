- What the person said of a job on the page (an AI that takes no part, the reviewer, no review, the check) now also holds when the job goes on from a terminal (`ccx run --after`,
  `ccx run --carry-on`, `ccx resume`) or through an AI's `ccx_run`, and is kept in the record of each later run (`job_limits`). An AI named with `--to` takes part again; one that takes no part cannot be
  named as the reviewer. Without `--to`, the AI that was at the job goes on with it when another one is to stay out.
  An AI's `ccx_run` cannot name it, and `ccx task resume` does not pick it when the one at work is out of quota, also when it starts a step anew. A reviewer of whom only the effort was chosen reviews what goes on elsewhere
  too; before, that review did not run. `--dry-run` shows what holds (`job_limits`). A run of the job whose record cannot be read hides none of it.
