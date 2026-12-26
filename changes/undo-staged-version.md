- Undo keeps a version of a file that is only in git's index. One that was staged after the run, or between two rounds of the same work, before the file
  was put back, stays staged without what the run did when that is in other lines; in the same lines the undo is refused, names the file and touches
  nothing. One that was staged before the run began is staged again; before, undo wrote the text of the file over it. That needs git 2.23 or newer.
