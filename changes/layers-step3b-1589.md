- Internal: the part that reads files for a page that stays open (`Reader`, its fallback for a broken settings file, and
  the project's board) moved from the web page (`ccx/ui.py`) to the new `ccx/viewreader.py`; the workbench, `ccx now`,
  the desk events and the notifier read through it and no longer import the page themselves (the command line still loads
  it, for `ccx ui`). The limits of one button and one reply (`ACT_TTL_S`, `SAY_MAX`) are in `ccx/uiactions.py`.
  Behaviour unchanged, three wrong-way imports fewer (#1589).
