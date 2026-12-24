- Experimental `ccx ui --changes --reader NAME` keeps separate per-machine receipts for assistants.
  Use `--ack EVENT_ID` for a single delivered event or `--seen` for the page just listed. Changes include a
  recorded state, a short Chinese summary and available question or failure evidence. A review alone needs
  explicit independence to count as checked. Both feeds restart at offset zero after marking when news remains.
  A reader that acknowledged a stall gets a fresh ID on recovery. The person's last-look position and comparison
  rules stay separate. Tested with synthetic hubs only (#1316).
