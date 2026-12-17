- A page on the fixed pipeline from one sentence, `ccx way --preset` (experimental, effect Unknown; #917 step 6):
  [docs/pipeline.md](docs/pipeline.md) / [pipeline.zh.md](docs/pipeline.zh.md). It covers what it is, where a lineup
  of your own goes (`<hub>/ccx/tiers.toml`), two lineups to copy (Claude with Codex; no Claude: GPT through Codex with
  Gemini, which has never run on a real machine), looking with `--dry-run` before `--yes`, `ccx stop` / `ccx resume`,
  the spending cap (from `[run] max_usd` only: `ccx way` has no `--max-usd`, #1262), what the docs stage cannot see,
  the snapshot cost in a repository of tens of thousands of files, and `ccx undo`. Every command and lineup on the
  page is run with the fake CLIs by `tests/test_way_guide_917.py`. Linked from the documentation index, `features`
  and both READMEs.
- The `project-manager` skill says when to use a lineup: only when the person has one of their own and asks for it
  (`ccx way --preset <name> --dry-run`, then `--yes`; `ccx resume w-<id>` after a stop), and not to mention it
  otherwise. Its description is unchanged; its body grows by about 143 tokens (read only when the skill is loaded).
- `ccx stop -h`, `ccx resume -h` and `ccx way -h` say what they do with a pipeline id: what stops, what goes on,
  what `--yes` and `--max-usd` mean there, and where the cap comes from. Wording only: no option added or removed.
