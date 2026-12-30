- Keep dependent tasks waiting if a rejected write resumes without evidence. A passing check, an
  independent review or an explicit acceptance can still release the work (#2303).
- With `--gate`, a yes to an older run no longer releases what waits on a piece whose newest run you have
  not judged; a yes to that newest run now reaches the queue also when the work is in the project folder (#2303).
- A repair of a piece that was merged before counts as merged when a commit made since the repair began is in
  the project (a commit after the recorded merge, where that beginning was not written down), or when it changed
  nothing. `ccx project close` names an approved repair that is not merged yet (#2303).
- After `ccx q done <id> --ok 0` for a piece that was done, tasks further down wait too, and `ccx q run` says on
  what. A new yes to the piece in between releases them; a piece that never got done holds nobody (#2303).
