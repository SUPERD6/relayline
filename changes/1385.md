- Add an experimental Windows 11 Hello verifier for one-use grants (#1358), off by default. Use
  `python -m ccx.hello check` to check availability and `python -m ccx.hello try` for a manual prompt
  without granting anything. No dashboard button uses it yet.
