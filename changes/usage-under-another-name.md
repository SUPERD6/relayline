- When a new release of Claude Code, DeepSeek Harness, Gemini CLI or Antigravity gives one of its token counts another
  name or form, the receipt says that a part of the use is unknown (`usage_unread`), and the day's limit counts the run
  like any other of unknown cost, also for a Claude Code that was stopped on the way. Before, that count was left out
  without a word. Not yet for a CLI that ccx talks to over ACP, nor for DeepSeek Harness's cache writes alone, which it
  often leaves out.
- Output in a form ccx cannot read ends that run with a receipt (kind `env`) that says to update ccx, instead of ending
  ccx itself. No other model is asked: it would answer in the same form.
