- A handoff's decision / next / in-progress / open items are now numbered (a stable id from the sentence, so the same
  sentence keeps its id in the next handoff) and checked against what the incoming assistant was actually given at
  session start (#1258). When some are not in the start text (a long handoff cut for length, or an older one shown as
  one line) the start text ends with one short paragraph naming them; when all are in it, not a character is added.
  `ccx project status` gains a `handoffs` field (only when a handoff exists): per handoff how many items, what is new /
  gone / reworded since the one before, and per assistant whether its items were in the start text ("all in", "partly
  in", "not in any start text yet", or "unknown: shown before items were tracked"). ccx can only say an item was put in
  the start text, never that it was read; a handoff with no list items (hand-written, auto-assembled) is reported as
  "no item-by-item check was made". Each new handoff also writes `<handoff>.items.json`, and the start text records
  per assistant in `.ccx/handoff.shown.json`; a missing or outdated list file is read again from the handoff text.
