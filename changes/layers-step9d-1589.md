- Internal: the web page and the command line lean on each other less; behaviour unchanged. The runs of a queue piece and
  "is a `ccx q run` working on this queue" moved from `ccx/commands/workqueue.py` to the new `ccx/queueruns.py`; the
  line to paste for a new lead to `ccx/handoff_files.py`; reading a page button's command (`op_for`) from
  `ccx/grant_actions.py` to `ccx/ui_grants.py`; `month_start` to `ccx/viewdata.py`. The empty overview no longer builds
  the whole command line to see whether `ccx demo` exists: it does (#1589).
