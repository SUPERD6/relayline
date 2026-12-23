- Internal: finding a helper program on PATH (`which`, `exe_path`) and asking whether a process still runs (`pid_alive`)
  moved from `runners` to the new `ccx/osproc.py` at the bottom layer, behaviour unchanged; `runners` keeps the names.
  Two wrong-way imports fewer (#1589).
