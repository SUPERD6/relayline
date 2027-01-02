- New: `ccx skills antigravity on --apply` (experimental, #611) links the agent-delegate skill into Antigravity's own skills folder
  (`~/.gemini/config/skills`), so that "let Claude do it", said in Antigravity, is given out with ccx. Nothing is linked unless you
  ask. `off --apply`, or `ccx uninstall`, takes the link out again; a folder or link there that ccx did not make is named and left.
  `ccx sync` points the link to where ccx stands by now. `ccx setup` and `ccx doctor` say how to turn it on where Antigravity is
  installed. The skill has a paragraph for Antigravity: one command at a time, out of its sandbox only for that command, and no
  question asked there is not your yes. Tried with the real `agy` 1.6.7 on Linux and stand-ins for both models.
- The board: a job given out from Antigravity stands there under `antigravity`, no longer as the person's. A board command from
  Antigravity says that it is not on the board and how to read it, instead of `unknown reader/writer`. The same goes for Gemini CLI.
