- Internal: telling which tool runs a command moved from `commands/common` to `ccx/lead.py`, and the text form of hook
  output to `hookbudget`, so that nothing below the command line imports it for that. Same code; `lead_identity`,
  `lead_session_id` and `hook_text` can still be imported from `commands/common` (#1589).
