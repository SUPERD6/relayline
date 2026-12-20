- Independent reviews exclude every vendor that contributed to the patch, including across handovers, resumes and
  automatic fixes (#1475). Plain, confirming and test reviews use each attempt's recorded vendor even if a provider
  alias changes. A verified return to the review base clears earlier writers for later rounds. A preserved timestamp
  on an untracked file, hidden Git edits or content left only in the index or a commit cannot clear a writer.
  A missing starting commit or an unverified submodule also keeps possible writers. Submodule checks look for
  hidden changes and ignored files at the tracked path even if Git is configured to look elsewhere.
  Saved summaries after a reset still exclude known vendors when earlier attempts are missing. Interrupted attempts
  keep known vendors even if the agent name is missing or the records disagree. Same-vendor reviews, incomplete
  histories and unidentified reviewers give `independent: false`. Test reviews check all contributors to the tests
  and stop with `unknown` if ccx cannot establish their independence.
