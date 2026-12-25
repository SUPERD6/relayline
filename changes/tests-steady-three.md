- Tests: five that could be red by chance, or miss something, no longer do: `q1` is looked for as a word, not inside the
  name of a temporary folder (#2015); a forged amount cannot be a time or an id (#1937); the writer taken for dead has a
  number no system gives out (#2011); the list of seven pieces is cut off only when one piece is at work (#2000). New: a
  test that `ci-ok` waits for every job and that the two-hour limit of the tests stays (#2013).
