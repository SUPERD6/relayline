- Fix: a Claude output line nested too deeply for `json.loads` (it raises `RecursionError`, not `ValueError`) no
  longer fails the whole `ccx run` (exit 3), `ccx quota --probe` or `ccx quota --backfill`: the adapter's parser and
  the two quota readers skip that line like any invalid line and read the others as usual (#1148).
