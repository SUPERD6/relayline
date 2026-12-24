- New `ccx q add --request-id KEY` (also with `--plan`): the same request asked again returns what is already queued
  instead of adding it twice, and a plan that was cut off half-way is completed (#1573).
