- Independent reviews exclude every vendor that contributed to the patch, including across handovers, resumes and
  automatic fixes (#1475). Plain, confirming and test reviews use each attempt's recorded vendor even if a provider
  alias changes. A verified return to the review base clears earlier writers for later rounds. A preserved timestamp
  on an untracked file cannot clear a writer. A same-vendor review or one with incomplete writer history is marked
  `independent: false`. A test review without an independent candidate returns `unknown`.
