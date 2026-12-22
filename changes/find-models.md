- `ccx models --check` (experimental): asks Codex's and Antigravity's own programs which models the account has, without
  asking a model. `ccx models` shows one that turned up since as "to try"; nothing new is used by itself.
  `routing.find_models` (off) does it once a day at session start and says a new one once.
  `ccx agents --now --refresh` now asks Codex too for its list, once a day, as it did Antigravity.
