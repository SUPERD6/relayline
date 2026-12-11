- Fix: the legacy per-turn hook `ccx lead --hint` now reads its stdin as UTF-8 bytes (a BOM dropped), like `ccx turn`.
  Before, on Windows it was decoded with the console code page (GBK etc.), so a non-ASCII path or prompt in the hook
  JSON came out garbled and the long-conversation hint silently did not show (#992).
