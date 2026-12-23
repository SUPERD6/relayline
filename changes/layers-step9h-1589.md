- Internal: what waits for the person (`waiting`, and which step a finished run asks for) moved from `ccx/ui.py` to
  `ccx/needsyou.py`, and the commands a page button may run to `ccx/pagebuttons.py`; what is said after `ccx q done`
  (`finish_done`) to `ccx/queuerules.py`. A session start that only counts what waits no longer loads the whole
  web page. Behaviour unchanged (#1589).
