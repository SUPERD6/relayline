"""All the JSON files ccx goes by, together: which of them cannot be read (`ccx doctor`), and what a killed write left."""
from __future__ import annotations

import re
import stat
import time

from .hookbudget import check
from .jsonfile import LEFT_S, read_json

NOT_OURS = {"agent-home", "skill-backups", "ab", "runs"}          # copies, other programs' folders, and the runs
OWN_ROW = {"projects.json", "autonomy.json", "version.json"}      # `ccx doctor` has a row for each of them
OF_A_RUN = ("run.json", "undo.json", "end.json", "undone.json", "merge.json")
LOOK_AT_RUNS = 200                 # the newest ones: an older one is read when somebody asks for it, and says so then


def row(p) -> tuple[str, str]:
    """For `ccx doctor`: (state, what to say) about the files that are there and cannot be read."""
    bad, looked = [], 0
    try:
        folders = [p.state, *(d for d in sorted(p.state.iterdir()) if d.is_dir() and d.name not in NOT_OURS)]
        files = [f for d in folders for f in sorted(d.glob("*.json")) if f.name not in OWN_ROW]
        runs = sorted((d.name for d in p.runs.iterdir()), reverse=True)[:LOOK_AT_RUNS] if p.runs.is_dir() else []
    except FileNotFoundError:
        return "ok", "none yet"
    except OSError as e:
        return "WARN", f"{p.state} cannot be looked through ({type(e).__name__})"
    for f in files + [p.runs / r / n for r in runs for n in OF_A_RUN]:
        value, why = read_json(f, object)
        looked += value is not None or bool(why)
        if why:
            bad.append(f"{f} ({why})")
    if not bad:
        return "ok", f"{looked} looked at, each can be read"
    return "WARN", (f"{len(bad)} cannot be read, and where something hangs on one ccx takes the strictest: " + "; ".join(bad[:5])
                    + (f"; and {len(bad) - 5} more" if len(bad) > 5 else "")
                    + ". Put it right by hand, or move it away when what it said is no longer needed "
                      "(状态文件读不出，凡是要靠它判断的都按最严算：手动修好，或确认没用了再移走)")


def clear_left(p) -> None:
    """What a ccx that was killed while writing left (`<name>.<32 hex>.tmp`, jsonfile), in ccx's folder and those right in
    it. Never another program's, and never one that may still be written. OSError when one cannot be removed."""
    failed = None
    for pattern in ("*.tmp", "*/*.tmp"):
        for f in p.state.glob(pattern):
            check()
            if not re.search(r"\.[0-9a-f]{32}\.tmp$", f.name):
                continue
            try:
                st = f.lstat()
                if stat.S_ISREG(st.st_mode) and time.time() - st.st_mtime > LEFT_S:
                    f.unlink()
            except FileNotFoundError:
                pass
            except OSError as e:
                failed = e
    if failed:
        raise failed
