- docs: `docs/engineering-standards.md` (EN + ZH) section 4 now states the exception under which a security fix may be on by
  default without passing thresholds, with its six conditions (measured risk with reproduction, only narrows, a switch
  restores the old behavior, decision row with evidence/cost/unverified scope, independent review, no unrelated default).
  This writes down what #715 and #730 already did. No code, command or option changed.
