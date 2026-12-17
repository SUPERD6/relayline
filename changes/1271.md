- The session start (`ccx mem delta`) adds one line when the person has set up lineups of their own
  (`[presets.<name>]` other than the built-in `code` and `full`): their names, and to preview with
  `ccx way --preset <name> --dry-run` and run with `--yes` once the person agreed to the cost (#1269, experimental).
  So "照我的阵容做" / "use my lineup" works without naming ccx. Nothing for someone with no lineup of their own; a
  lineup written wrong is left out without an error. About 72–75 tokens in English, 86–89 in Chinese, only for those
  who have one. Not added to the experimental slim start (`[lead] slim_context`).
