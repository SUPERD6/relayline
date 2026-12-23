"""Which files of a merged run (`ccx batch --merge`) belong to one of its pieces."""
from __future__ import annotations

import os


def _norm(f: str) -> str:
    f = str(f).replace("\\", "/").strip()
    while f.startswith("./"):
        f = f[2:]
    return os.path.normcase(f).replace("\\", "/")


def _under(f: str, declared: set[str]) -> bool:
    return f in declared or any(f.startswith(d.rstrip("/") + "/") for d in declared)


def piece_files(rec: dict, piece: str) -> list[str]:
    """`ccx undo <run> --piece <id>`: the paths that piece declared; a ValueError says why there are none."""
    rows = rec.get("pieces") or []
    if not rows:
        raise ValueError(f"run {rec.get('run_id')} is not a merged run (no pieces): undo the whole run")
    row = next((x for x in rows if x.get("id") == piece), None)
    if row is None:
        raise ValueError(f"no piece {piece!r} in run {rec.get('run_id')}: pieces are "
                         + ", ".join(str(x.get("id")) for x in rows))
    if not row.get("paths"):
        raise ValueError(f"piece {piece!r} declared no paths, so its changes cannot be told apart: undo the whole run")
    return list(row["paths"])


def restrict(paths: list[str], declared: list[str]) -> list[str]:
    """The paths that fall under the declared ones (same file or inside a folder). `paths` are real names, as
    `git ... -z` gives them: nothing is unquoted here, so a name that really starts and ends with a double quote is
    matched as it is (#1039)."""
    d = {_norm(x) for x in declared}
    return [f for f in paths if _under(_norm(f), d)]
