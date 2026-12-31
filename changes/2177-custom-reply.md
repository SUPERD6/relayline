- Experimental agent modules keep a clean plain-text answer with a JSON format warning (#2177). Without evidence,
  read and write queue items stay unverified and hold their dependents. Checks, retries and manual acceptance keep
  their usual rules. Plain piece labels cannot certify a merged batch, even after a stop or a full disk.
  Piece IDs can include spaces and colons. A stop prevents further retries even if the review gave no verdict.
  A plain review remains unfinished, and a later independent pass can complete a plain write. A result object without a
  usable status and summary, or with a field of the wrong type, now fails, and so
  does one from a program that then exits by itself with a nonzero code. Built-in adapters are unchanged.
