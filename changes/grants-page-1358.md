- Experimental desktop agent mode previews protected actions and chat `ccx run`, verifies the person through the
  system, then checks the child command's one-use grant receipt. Undo lists files it will restore,
  move aside or unstage and rechecks the plan. After verification the server refuses the grant if it cannot
  confirm that the chat role and template still match the preview. The page distinguishes verification errors
  from a failed identity check and its retry delay. A failed status probe leaves the page in copy-only mode.
  If a probe or verifier startup fails during confirmation, the page records the refusal, invalidates
  the confirmation code and offers the prepared command to copy.
  Previews reserve space before drafting and report the grant's lifetime. This build has no verifier and stays copy-only (#1358).
