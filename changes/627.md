- eval(p4): the fat arms' default filler ratio `--fill-chars-per-token` is 3.12 instead of 4.0. Measured once on
  2026-11-29 (Claude Code 2.1.316, claude-sonnet-5-5, main tier 225k, n=1): the filler is about 3.19 chars/token, so 4.0
  filled 287,027 tokens (+27.6%, outside the 15% tolerance) and stopped the first unit; 3.12 filled 225,547 (+0.2%).
  The heavy tier (360k) uses the same ratio by extrapolation, not measured. An explicit `--fill-chars-per-token` is used
  as given; no option was removed. This is an evaluation-script default, not a product default (Fixes #617).
