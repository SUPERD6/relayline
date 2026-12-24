- Desktop agent mode checks the project folder before showing copy-only commands for a new task or board reply.
  The reply must still match the original sender and complete message. Chat previews check that the selected
  directory is still the same folder before confirmation and manual copying. When a project is replaced at
  the same location, the page keeps the text and clears the old selection. Action previews and receipts
  show literal arguments separately when they cannot be copied as a command.
  If the folder or reply target is unavailable, the page keeps the draft and explains why the command is missing (#1481).
