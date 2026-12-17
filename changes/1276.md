- `ccx handoff`: two handoffs of different pairs written in the same second (Codex to Claude, then Claude to Codex) keep
  their order. Their file names carry whole seconds, so the later one could sort first and be taken for "the previous
  handoff"; the second one now waits for the next second (at most about 1.5 s). File names are unchanged (#1264).
