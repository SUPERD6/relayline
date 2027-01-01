# Everyday settings

English · [中文](settings.zh.md) · back to the [README](../README.md)

These are the settings used day to day. Nothing else has to be set: every command, option and config key is on the
[advanced](advanced.md) page, and the shipped values with their comments are in
[`config/tiers.toml`](../config/tiers.toml).

Change one with `ccx config set <key> <value>` (`ccx config get <key>` shows it). It does not take these: the two
`daily_usd` caps, `defaults.auto_escalate`, `subagent.clean`, `subagent.codex_lean_tools`, `review.fix_rereview` and
`review.context`. Write them in `<hub>/ccx/tiers.toml`, only the keys you change.

On Windows, another command saving `<hub>/ccx/settings.toml` can briefly block a reader. If access is denied,
ccx tries to open the file up to three more times, waiting 10 ms each time. If access stays blocked or the TOML
is invalid, normal configuration loading reports the error.

## The everyday ones

| Setting | What it does | Default | Change it when |
|---|---|---|---|
| `routing.mode` | the main switch for delegating | `auto` | `off` to delegate no new work; review and `ccx ask` still work |
| `defaults.tradeoff` | which way models are picked: `save`, `balanced`, `fast`, `cheapest`, or 0 to 1 | `save` | you would rather pay more for speed |
| `policy.picked` | your standing choice of tier: `save`, `balanced`, `fast`, `cheapest` or `none`. Work that tier delegates is authorised without being proposed first; a [small task](small-tasks.md) stays with your AI in every tier. The autonomy level still applies: a run sent with `--project` or `--autonomy` stops before edits at `L0` or `L1` (the default is `L1`); a plain `ccx run` stops only at `L0` | empty | you are tired of confirming each proposal |
| `review.mode` | independent review of a change (see below) | `read` | `on` to review every change, `off` for none |
| `autonomy.level` | how much the project manager does without asking: `L0` advise only, `L1` read-only work alone, `L2` may also write and merge small branches (experimental) | `L1` | you want to approve everything, or less |
| `run.max_usd` | spending cap of every job, whichever command or connection starts it, in API-equivalent dollars, checked between steps and while an attempt works. It can be passed a little: requests under way finish, and usually a running review. It does not see a model without a price, and cannot stop a tool that reports its use only at the end while an attempt works ([features](features.md)). Write a plain number: with `"$5"` nothing starts but a new `ccx run` with a `--max-usd` of its own, and `ccx doctor` says why. | `0` (no cap) | you pay per token or want a limit |
| `defaults.timeout_sec` | time limit of each attempt, in seconds | `1800` | long tasks time out |
| `security.allowed_models` | limits the agents it names to the models listed for them (`agent:model`, `;` between). An agent it does not name is **not** limited: with only `codex:` entries, `claude` and `dsh` may use any model. Nor does it limit sub-agents that a sub-agent starts itself | empty (no limit) | some models must not be used |
| `projects.roots` | folders searched for your projects (`;` between) | empty | you want `ccx projects` and `ccx where` to find them |
| `ui.lang` | `zh` or `en` for `ccx ui` and the lines ccx writes into conversations | unset (the page follows the browser, the lines are English) | you want Chinese, or one fixed language |
| `providers.<name>.daily_usd` | most a pay-per-token provider may spend in a day; for dsh with your own key it is `pay_per_token.dsh.daily_usd`; 0 to 10000 | `1.0` | you use such a provider and want another limit |

## Three that are easy to misread

- `review.mode`: `read` and `tests` start a review in the same cases as `auto`; they differ in what the reviewer does
  (reads the change, or writes and runs tests). `tests` is **not recommended**: it confirmed none of 15 wrong results
  ([test review](test-review.md)).
- `review.skip_when_clean` skips nothing on its own: `check.sensitivity` must be `warn` or `escalate` as well, because
  a run only counts as clean when its `--check` was shown to fail before the change.
- `defaults.auto_escalate` set to `false` stops a run from climbing to a stronger model, like
  `defaults.max_escalations` set to `0`. One difference: the routing that picks the first model reads only
  `defaults.max_escalations`.

## Measured and not recommended

These stay available and off. Each was measured and did not do well enough:

| Setting | What the measurement found |
|---|---|
| `dispatch.cheap_first` = `true` | **not recommended**: Fail, right 2/6 against 3/6 doing it yourself ([measured](measured.md#unified-round-1)) |
| `subagent.clean` = `true` | **not recommended**: Fail, right 27/30 against 30/30 ([measured](measured.md#experimental-switches)) |
| `review.fix_rereview` = `focus` | **not recommended**: replay gate not met ([measured](measured.md#other-experimental)) |
| `subagent.codex_lean_tools` = `true` | **not recommended**: Fail under the registered rule, right 29/30 against 30/30; the later, post hoc reading is undecided ([measured](measured.md#experimental-switches)) |
| `review.context` = `true` | **not recommended**: in a replay it caught a known bug 11 of 28 times against 19 without it ([decision log](DECISIONS.md), 2026-10-26; [maintenance](maintenance.md)) |
