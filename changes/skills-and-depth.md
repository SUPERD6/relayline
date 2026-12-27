- With `[claude_subagent] skills = true` (the default) a Claude write run now sees and uses the project's skills and
  yours. Before, it was told of none: `Skill` was missing from the tools ccx names. A skill that gives itself tools or
  hooks is refused, unless an allow rule lets it. This adds about 2,000 tokens to each request, about 4,000 with 30
  skills of your own, mostly read from the cache after the first (estimated from the text's length); `skills = false`
  turns it off. Read runs, the rungs with a small start, `[subagent] clean` and runs that may start no sub-agent
  (`--no-subagents`, the steps of `ccx way --preset`, `ccx batch --merge`) are as before.
- With `[defaults] max_depth` above 1 (experimental) a sub-agent that may delegate again is no longer told that it may
  not: its task says that it goes through `ccx run`, and how many levels are left. Its other permissions stay as they
  are (docs/features.md says what `ccx run` needs). At the default, 1, the text is unchanged.
