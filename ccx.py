#!/usr/bin/env python3
"""Entry point: `python ccx.py <command>` (or the ccx / ccx.cmd shims in bin/)."""
import sys

if sys.argv[1:2] == ["now"]:
    sys.dont_write_bytecode = True  # keep a source checkout read-only even on its first invocation

from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ccx.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
