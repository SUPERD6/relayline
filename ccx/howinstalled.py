"""How this ccx came onto the machine (pipx, uv, pip, or only a clone), read from what these leave in its environment."""
from __future__ import annotations

import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from .config import data_dir


def clone() -> Path | None:
    """The repository's folder this ccx runs from; None: it runs from an installed copy."""
    top = data_dir("config").parent
    return top if (top / "ccx.py").is_file() else None


def undo() -> str:
    """The command that takes the program away, "" when nothing was installed."""
    env = Path(sys.prefix)
    if (env / "pipx_metadata.json").is_file():
        return f"pipx uninstall {env.name}"                          # `--suffix` is in the name
    if (env / "uv-receipt.toml").is_file():
        return "uv tool uninstall relayline"
    if clone():
        try:
            version("relayline")
        except PackageNotFoundError:
            return ""
    own = ", or delete that folder if you made it for ccx alone" if sys.prefix != sys.base_prefix else ""
    return f"python -m pip uninstall relayline (with the Python in {env}{own})"
