- A piece of the queue that waited for others is told what they left: how each stands by ccx's own record (check failed
  or not run, not reviewed, accepted by you), the files it changed and its closing words, marked as data and not
  instructions, at most about 2,400 characters, with the `ccx show <run>` that has the rest (#1834). Before, it got only
  its own brief and had to find out by itself. A piece that was redone is told as its newest run left it, one taken
  back with `ccx undo` as undone. Tried with fake CLIs only.
