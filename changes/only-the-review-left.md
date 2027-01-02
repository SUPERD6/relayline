- **A piece whose AI had ended when ccx was killed is not written a second time.** When the computer went off or ccx was
  closed while the check or the review of a piece was running, `ccx q resume` had an AI do the whole piece again, although
  only the review was missing. It now runs the check if that was not over, and makes the review; problems it finds go back to
  the AI once, as always. Where a file was changed or came since, where the run was stopped, in a folder without git or with a
  second repository, for `[review] mode = "tests"`, and where the check was missing and the piece had been dispatched cheap,
  goes through a page, or has `[check] sensitivity` or `namecheck = fail` on, the piece goes on as before. The receipt of a
  piece that is finished this way says what nobody could compare any more: the main branches here and on the remote, ccx's settings,
  the yeses and earlier records. Line of #2354.
