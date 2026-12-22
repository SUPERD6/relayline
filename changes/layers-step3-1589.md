- Internal: what the read-only views share (which project a run belongs to, a run's brief, activity, check and undo
  state, a board's waiting questions, a project's handoffs, whether a hub is a demo) moved from the web page (`ccx/ui.py`) to the new
  `ccx/viewdata.py`; the workbench, `ccx now`, the desk events and the token panel read it there. Behaviour unchanged,
  two wrong-way imports fewer; the reader itself follows later (#1589).
