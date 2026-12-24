"""A run that worked in a copy of its own (a ccx worktree) and was judged right, while its change is still only in that copy.
The lists keep it, with the command that puts it into the project, `ccx q accept <run id>`. Told from the run's own files,
no git: a branch that the person merged by hand is recognised when the verdict is given or by that command."""
from __future__ import annotations

from pathlib import Path

from . import events
from .gitpaths import worktree_repo


def project_of(rec: dict) -> Path | None:
    """The project the change of this write run goes into; None when it worked in the project itself."""
    cwd = rec.get("cwd")
    return worktree_repo(cwd) if rec.get("mode") == "write" and isinstance(cwd, str) and "worktrees" in cwd else None


def waits(run_dir: Path, rec: dict, verdict: dict | None = None) -> Path | None:
    """The project that this run, judged right, is not in yet. None too for one of an older ccx (no events.jsonl: they are
    not brought up again) and for a piece of a queue, which has its own row."""
    said = verdict if verdict is not None else rec.get("verdict") or {}
    if (said.get("ok") is not True or said.get("soft") or rec.get("state") == "running" or rec.get("kind") == "no_changes"
            or rec.get("left_out") or rec.get("dismissed") or str(rec.get("label") or "").startswith("q:")):
        return None
    project = project_of(rec)
    if not project or not Path(rec["cwd"]).is_dir() or not (run_dir / events.NAME).is_file():
        return None
    return None if any((run_dir / x).exists() for x in ("merge.json", "undone.json")) else project


def tried(run_dir: Path, who: str, data: dict) -> str | None:
    """Write down what became of a try to put it into the project. -> why it could not be written, None when it is."""
    try:
        events.append(run_dir, "accept", who, events.capped(data))
    except (OSError, events.Refused) as e:                  # the ledger and merge.json have it too
        return f"not written down in the run's {events.NAME}: {e}"
    return None


def last_try(run_dir: Path) -> dict:
    """What became of the last try to put it into the project: the data of the `accept` line, {} when there was none."""
    return next((r["data"] for r in reversed(events.read(run_dir)[0])
                 if r["kind"] == "accept" and isinstance(r.get("data"), dict)), {})

