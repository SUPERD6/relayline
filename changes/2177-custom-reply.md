- Experimental agent modules keep a clean plain-text answer with a JSON format warning (#2177). Without evidence,
  read and write queue items stay unverified and hold their dependents. Checks, retries and manual acceptance keep
  their usual rules. Malformed result objects fail, and built-in adapters are unchanged.
