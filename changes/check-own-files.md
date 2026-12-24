- ccx compares its own settings, holds and approvals before and after an acceptance command. When something that was
  there is different, the result does not count: `check_broken`, with the files in the receipt
  (`check.own_files_changed`); no stronger model is tried, merged pieces get no follow-up, `ccx q accept` takes that
  merge back and stops there, a pipeline ends with the reason. Approvals added meanwhile are pointed out
  (`own_files_longer`) and change no result (`ccx/own_files.py`).
- For a check that is not pytest / unittest, the receipt and the review brief name the files the sub-agent wrote or
  changed that it may have run: those the command names, a `Makefile` or `package.json` behind it, and tests.
