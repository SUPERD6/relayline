- Fixed: a run that stopped because the account is out of allowance is now read as a quota stop in the words Claude Code
  ("You've hit your weekly limit"), Codex ("You hit your spend cap"), Antigravity ("prepaid balance is insufficient"),
  Anthropic and DeepSeek use, so ccx can hand the job to another vendor; a full disk ("Disk quota exceeded"), a
  tool-call cap and the OS file-watch limit no longer count as quota. The reset time is also read from Codex's
  time-only form ("try again at 3:05 PM", today) and from a span ("Resets in 111h1m51s", any agent). Fixes #1574.
