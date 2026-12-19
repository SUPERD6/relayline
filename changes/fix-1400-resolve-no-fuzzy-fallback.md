- `ccx run --project NAME` no longer starts in another project that has NAME as an alias when the folder of the project
  with exactly that name is gone: it refuses, names both and starts nothing (#1400).
  A sentence that says that name ("fix the NAME project") is refused too, also when it says the other project's name.
