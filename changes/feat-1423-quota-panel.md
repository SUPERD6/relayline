- The live `ccx ui` overview reads quota independently of the rest of the page. It shows when readings are
  old, unavailable or incomplete, counts damaged records and retries failed reads. The offline export
  remains a single self-contained file without live panels. A stalled panel script no longer blocks
  the overview. Invalid or older responses leave the last reading visible, and malformed window
  labels or durations are omitted from the display (#1423, #1421).
