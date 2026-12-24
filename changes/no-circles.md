- Inside: `hookbudget`, `hooktimeout` and `oslock` no longer import each other, and `tests/test_layers.py` now fails on
  modules that import each other in a circle and names the imports in it. No command or output changes (#1824).
