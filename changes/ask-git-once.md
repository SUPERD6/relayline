- A piece of work asks git less often where it is: `git rev-parse` answers all of it in one process, where ccx started
  one for each question. That was 13 of the 35 git processes of a read run. Every look still asks anew, so what changes
  while the sub-agent works is seen as before. (#1999)
- The check for undefined names in a write run no longer copies the tree of each Python file that has no
  `if TYPE_CHECKING:`. (#2022)
