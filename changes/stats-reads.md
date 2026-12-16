- `ccx stats --summary` and `ccx report` read less (#844). With a `ccx trial` on record, every delegated run of the
  trial read all session files again; now each plain file is read and parsed once for the whole trial. Lines that
  cannot count are no longer decoded or parsed, and `stats --summary` reads the price table, the config and the
  ledger once. The numbers are unchanged. No disk cache; reading the session files is still the main cost.
