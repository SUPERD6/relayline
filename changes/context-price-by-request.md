- **`ccx context` and the long-conversation hint price each request by its own length.** Haiku 5.5 takes five times the
  price for a request over 100,000 tokens; a turn that re-reads 200,000 was shown at a fifth of its cost. A model
  without a known price is shown as unknown (`null` in `usd_per_turn` and `usd_total`), not as $0. `ccx trial` prices
  the lead's requests the same way.
