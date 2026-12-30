- Keep dependent tasks waiting if a rejected write resumes without evidence. A passing check, an
  independent review or an explicit acceptance can still release the work (#2303).
- With `--gate`, a yes to an older run no longer releases what waits on a piece whose newest run you have
  not judged; a yes to that newest run now reaches the queue also when the work is in the project folder (#2303).
- A repair of a piece that was merged before counts as merged only when a commit made since the repair began
  is in the project, or when it changed nothing. `ccx project close` names an approved repair that is not merged yet, and `ccx q run`
  names what waits behind a piece you judged wrong with `ccx q done` (#2303).
