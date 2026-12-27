"""Which files of a merged run (`ccx batch --merge`) belong to one of its pieces."""
from __future__ import annotations

import os
import posixpath


def _norm(f: str) -> str:
    """The one spelling of a path: `src/./b.py` and `src//b.py` name the file that git calls `src/b.py`."""
    f = str(f).replace("\\", "/").strip()
    return os.path.normcase(posixpath.normpath(f)).replace("\\", "/").rstrip("/") if f else ""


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
    if twice := {_norm(x) for x in row["paths"]} & {_norm(x) for x in of_others(rec, piece)}:
        raise ValueError(f"another piece declared {', '.join(sorted(twice))} too, so the changes of {piece!r} cannot be told apart: undo the whole run")
    return list(row["paths"])


def of_others(rec: dict, piece: str) -> list[str]:
    """The paths that the other pieces declared."""
    return [f for x in rec.get("pieces") or [] if x.get("id") != piece for f in x.get("paths") or []]


def restrict(paths: list[str], declared: list[str], others: list[str] = ()) -> list[str]:
    """The paths that fall under the declared ones (same file or inside a folder), and not under one of `others` that is closer:
    `src/` is one piece's, `src/b.py` another's. `paths` are real names, as `git ... -z` gives them: nothing is unquoted here, so
    a name that really starts and ends with a double quote is matched as it is (#1039)."""
    d, o = {_norm(x) for x in declared}, {_norm(x) for x in others}
    return [f for f in paths if (mine := _closest(_norm(f), d)) and mine >= _closest(_norm(f), o)]


def _closest(f: str, declared: set[str]) -> int:
    return max((len(x) for x in declared if _under(f, {x})), default=0)
