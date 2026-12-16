- Routing, quota and wording no longer assume Claude Code and Codex are both installed (#1199, first of four PRs).
  `--to auto` picks among the installed agents whose quota ccx reads (adapter `quota_readable`); when none of those
  is installed it uses an installed one that can work, and says so (Gemini CLI alone used to fail with "no rungs
  available"). With Codex or Claude Code plus Gemini CLI, `--to auto` still picks the former and adds one line on how
  to name Gemini (`--to gemini`, or `ccx roles set build gemini:auto`). `ccx quota --refresh` no longer probes, or
  warns about, a tool that is not installed, and `--refresh --probe` no longer raises KeyError without Claude Code;
  doctor's quota line and the page's quota panel leave out a reader that is not installed and was never read. The
  memory block `ccx sync` writes names only an installed tool to delegate to ("把子任务派出去" when there is none),
  and the page's switch-lead buttons list only installed leads. Reading the lead's own usage (A/B samples, the lead's
  quota) asks the adapter's `lead_events`. With both installed every output is unchanged: tests compare against a
  baseline recorded from the code before this change (`tests/data/vendor_baseline_both.json`).
