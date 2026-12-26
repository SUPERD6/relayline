- A piece of work asks git less often where things are: `git rev-parse` answers all of it in one process, where ccx
  started one for each question. A read run starts 22 git processes instead of 35, a write run 62 instead of 75. Every
  look still asks anew, so what changes while the sub-agent works is seen as before. (#1999)
- The check for undefined names in a write run no longer copies the tree of each Python file that has no
  `if TYPE_CHECKING:`. (#2022)
