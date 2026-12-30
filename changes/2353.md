- **Internal:** The stand-in for Antigravity in the tests no longer takes the process id as the id of a new conversation.
  Windows gives an id to the next process soon, which could count an earlier conversation's tokens again and fail a test by chance.
