- Independent reviews exclude every vendor that contributed to the patch, including across handovers, resumes and
  automatic fixes (#1475). Plain, confirming and test reviews use each attempt's recorded vendor even if a provider
  alias changes. A verified return to the review base clears earlier writers for later rounds. A preserved timestamp
  on an untracked file or a Git index flag that hides edits cannot clear a writer. Saved writer summaries still
  exclude known vendors when older records are lost. Same-vendor reviews, incomplete writer histories and unidentified
  reviewers give `independent: false`. A test review without a verifiably independent reviewer returns `unknown`.
