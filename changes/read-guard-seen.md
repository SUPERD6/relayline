- A read-only Claude run's record says that ccx's check on its shell commands was `on` only when the check was called in
  that run. Otherwise `read_guard` says `not confirmed` and why. When shell commands were asked for and nothing shows
  that the check looked at them, stderr and the receipt say so (`read_guard_unchecked`); the result itself is unchanged.
