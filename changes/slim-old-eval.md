- The programs that wrote the tasks of evaluation round 2 (`scripts/eval/round2_a/`, `round2_a_tasks.py` and
  `round2_bc/`: 183 files, 19,396 lines) are no longer on the main branch. They stand, with the tests that build the tasks
  again, at the tag `archive/eval-round2`, and every earlier commit keeps them. The frozen task files, the report and the
  other evaluation scripts stay, and a test still checks each frozen file that a manifest names. ccx itself is unchanged: none
  of these files is in the installed package. The longest path in a source archive is now 77 characters instead of 96 (#1444).
