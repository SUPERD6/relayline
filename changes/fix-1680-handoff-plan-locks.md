- The list of handoffs already shown (`.ccx/handoff.seen.json`) and task-split's learned state are now read, changed
  and written under an OS lock and replaced in one step, so sessions writing at the same moment no longer overwrite
  each other's updates. A busy lock leaves the handoff to be shown again; `split_plan.py record` exits 3 with the
  reason.
