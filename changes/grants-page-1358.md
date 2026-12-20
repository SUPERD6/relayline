- Experimental desktop agent mode previews protected actions and chat `ccx run`, verifies the person through the
  system, then checks the child command's one-use grant receipt. Undo lists files it will restore,
  move aside or unstage and rechecks the plan. Chat requires a matching role and template before the prompt
  and again before approval. Before offering a prepared chat command to copy, the page rechecks the original
  operation, role and template. Only `run`, `discuss` and `say` can be copied, with the selected project
  and validated arguments, without UI confirmation. The page distinguishes verification errors
  from a failed identity check and its retry delay. A failed status probe leaves the page in copy-only mode.
  If a probe or verifier startup fails during confirmation, the page records the refusal and invalidates
  the confirmation code. Expired chat previews and missing project directories disable copying.
  Previews reserve space before drafting and report the grant's lifetime. This build has no verifier and stays copy-only (#1358).
