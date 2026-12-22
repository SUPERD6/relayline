- Context sharing (`ccx run --context`, `ccx peek`, the per-turn line), desktop notifications and the page's live token
  count ask a tool's adapter whether they can read it, instead of a list of names in each file. New optional fields:
  `context` in the adapter and `live_tokens` in its `sessions` reader; a new tool fills them in and nothing else changes.
  The quota relay's two tools and the tools started on a chosen model are now one named list each (#1568).
- What was silent now says "not supported": `ccx peek` for a tool without a reader, a running piece on the page whose
  tool gives no live token count (Gemini CLI, dsh, Antigravity), `ccx handoff` / `ccx fresh` when a cheaper lead model
  was picked but ccx cannot start that tool on it, the plugin step of `ccx setup --advanced`, `ccx relay -h` (#1568).
