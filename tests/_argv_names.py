"""Platform-independent view of an argv for tests that match what ccx started (#727).

On Windows ccx starts `git`, `taskkill` and `tasklist` by the absolute path of their `.exe` (`ccx.runners.exe_path`);
on Linux and macOS it keeps the bare name. A fake `subprocess.run` / `Popen` that routes on `args[:3] == ["git",
"worktree", "add"]` would then silently never match on Windows. `bare(argv)` turns `C:\\...\\git.exe` back into `git`
so such a test keeps checking the rest of the argument list, the count and the order exactly as before."""
from __future__ import annotations

from pathlib import PureWindowsPath

HELPERS = {"git", "taskkill", "tasklist"}


def bare(argv):
    """argv as a list with a helper program's first element reduced to its bare name; anything else unchanged."""
    out = list(argv)
    if out and isinstance(out[0], str):
        stem = PureWindowsPath(out[0]).stem.lower()
        if stem in HELPERS and (stem == out[0].lower() or PureWindowsPath(out[0]).suffix.lower() in (".exe", ".com")):
            out[0] = stem
    return out
