- Internal: a test refuses a new import from an earlier layer of `ccx/` to a later one. `scripts/layers.toml` puts every
  module in one of six layers and lists the 50 old wrong-way imports; `python scripts/layers.py --stats` prints the
  numbers. Nothing in ccx itself changes (#1589).
