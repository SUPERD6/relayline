"""All the JSON files ccx goes by, together: which of them cannot be read (`ccx doctor`), and what a killed write left."""
from __future__ import annotations

import re
import stat
import time

from .hookbudget import check
from .jsonfile import LEFT_S, read_json

NOT_OURS = {"agent-home", "skill-backups", "runs"}                # another program's folder, copies, and the runs
OWN_ROW = {"projects.json", "autonomy.json", "version.json"}      # `ccx doctor` has a row for each of them
MADE_AGAIN = {"codex-zst-usage", "ability.json", "agent-readiness.json", "codex-quota-cache.json"}      # by the next command
OF_A_RUN = ("run.json", "undo.json", "end.json", "undone.json", "merge.json", "taken.json", "taken-with.json")
LOOK_AT_RUNS = 200                 # the newest ones: an older one is read when somebody asks for it, and says so then


def _folders(p) -> list:
    """ccx's folder, those right in it, and each pipeline's own in `ways`."""
    return [p.state, *(d for d in sorted(p.state.iterdir()) if d.is_dir() and d.name not in NOT_OURS),
            *(d for d in sorted((p.state / "ways").glob("*")) if d.is_dir())]


def _runs(p) -> list:
    if not p.runs.is_dir():
        return []
    return [d for d in sorted(p.runs.iterdir(), key=lambda d: d.name, reverse=True)[:LOOK_AT_RUNS] if d.is_dir()]


def row(p) -> tuple[str, str]:
    """For `ccx doctor`: (state, what to say) about the files that are there and cannot be read."""
    bad, looked = [], 0
    try:
        files = [f for d in _folders(p) if d.name not in MADE_AGAIN for f in sorted(d.glob("*.json"))
                 if f.name not in OWN_ROW | MADE_AGAIN]
        runs = _runs(p)
    except FileNotFoundError:
        return "ok", "none yet"
    except OSError as e:
        return "WARN", f"{p.state} cannot be looked through ({type(e).__name__})"
    for f in files + [r / n for r in runs for n in OF_A_RUN]:
        value, why = read_json(f, object)
        looked += value is not None or bool(why)
        if why:
            bad.append(f"{f} ({why})")
    if not bad:
        return "ok", f"{looked} looked at, each can be read"
    return "WARN", (f"{len(bad)} cannot be read, and where one says what may be done ccx takes the strictest: " + "; ".join(bad[:5])
                    + (f"; and {len(bad) - 5} more" if len(bad) > 5 else "")
                    + ". Put it right by hand, or move it away when what it said is no longer needed "
                      "(状态文件读不出，凡是靠它决定准不准做的都按最严算：手动修好，或确认没用了再移走)")


def clear_left(p) -> None:
    """What a ccx that was killed while writing left, in `_folders`, the pipelines' lists of files and the newest runs:
    `<name>.<32 hex>.tmp` (jsonfile), and in `queues` and the two folders of older copies in it also `<32 hex>.tmp`
    (queuecopy). Never another program's, and never one that may still be written. OSError when one cannot be removed."""
    failed, queues = None, p.state / "queues"
    older = [queues / "old", queues / "set-aside"]
    for folder in [*_folders(p), *older, *(p.state / "ways").glob("*/trees"), *_runs(p)]:
        check()
        name = r"(^|\.)[0-9a-f]{32}\.tmp$" if folder in (queues, *older) else r"\.[0-9a-f]{32}\.tmp$"
        for f in folder.glob("*.tmp"):
            if not re.search(name, f.name):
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
