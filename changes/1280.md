- `security.allowed_models` now holds on the paths that still started an unlisted model or only found out late (#1059).
  With the list empty nothing changes.
  - Started a model outside the list before: the quota probe (it ran the T1 model of an agent whose list excluded it;
    it is now skipped with a line on stderr), `ccx relay continue` (passes no model, so it is refused for a limited
    target, in the preview and with `--launch`), and the semantic-contract call (starts nothing for an unlisted model).
  - Refused late or by half: `ccx way` and `ccx discuss` check every step / taker before the first one starts (the
    planner no longer runs before the builder is refused); `ccx batch` leaves the refused task out as `do_yourself`
    (with `refused: "security.allowed_models"`) and runs the others; a pre-authorised `--proposal` is checked before
    its one use is taken.
  - Picked, then refused: the difficulty pick, `--to auto` by tier, the quota fallback and the independent reviewer
    now choose among the listed models (nothing listed that task-routing can rank: "not delegated", with the reason).
  - Wording: the plain receipt now carries `model_allowlist` (and `model_allowlist_earlier` when the list stopped a run
    twice); `ccx show` no longer waits 30 s for a fix round the list refused; a refused `resume --model X` says it was
    the model asked for, not "the last attempt's model".
  - Not covered, as before: sub-agents a sub-agent starts itself; `ccx fresh --launch` / `ccx send` are not
    sub-agent starts.
