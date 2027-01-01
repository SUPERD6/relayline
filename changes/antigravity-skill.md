- New setting `skills.antigravity` (default false, experimental, #611): `ccx sync --apply` links the agent-delegate skill into
  Antigravity's own skills folder (`~/.gemini/config/skills`), so that "let Claude do it", said in Antigravity, is given out with
  ccx. False and a sync, or `ccx uninstall`, takes the link out again; a folder or link there that ccx did not make stays as it is.
  `ccx setup` and `ccx doctor` say how to turn it on where Antigravity is installed. The skill has a paragraph for Antigravity: one
  command at a time, and out of its sandbox only for that command and when the person says yes.
- The board: a job given out from Antigravity stands there under `antigravity`, no longer as the person's. A board command from
  Antigravity says that it is not on the board and how to read it, instead of `unknown reader/writer`.
