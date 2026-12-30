- Test cleanup on Windows preserves empty environment variables for child processes, so an inherited empty Git
  setting no longer breaks later tests that start Git (#2182).
