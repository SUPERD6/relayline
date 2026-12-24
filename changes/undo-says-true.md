- **`ccx undo` no longer says that work was taken back while it is still in the project.** It only ever worked in the run's own
  copy (`--worktree`). When the work was put into the project (`ccx q accept`, a merge by hand, or along with a later run of
  the same copy), it now changes nothing, says where the work is (`in_project`) and gives the git commands that take it out
  (`take_out`); `--apply` ends with exit code 2. The same for a grant and the page's Undo. No option was added or removed;
  when the project has only some of the files as the run left them, the copy is put back and `still_in_project` names them;
  a run that is not in the project, or that worked in the project folder itself, is undone as before.
- `ccx show FILE` no longer says for certain that a change is still in its own copy when the record of a later run of that
  copy cannot be read: it looks for the accept in that run's `events.jsonl`, and otherwise says that it cannot tell. It also
  says when a change was set aside with `ccx verify RUN --dismiss`.
