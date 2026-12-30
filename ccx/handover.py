"""The next leg of a job: a run that goes on with an earlier one in a conversation of its own, because another agent does it
or it may now change files (`ccx run --after`, `ccx_run after=...`). It stays the same job: what was given with it goes
on, and `resumed_from` ties the runs together for its review, `ccx undo` and what it cost."""
from __future__ import annotations

from pathlib import Path

from . import relaypack
from .review_task import ASKED_THEN

NOW = "\n\nWhat to do now (asked after the work above):\n"
LOST = "(The task as it was first given can no longer be read. If what is below does not say enough, stop and say so.)"
OWN = ("seat:", "review:", "merge:")        # labels that say what a run is for, not which job it belongs to


def label(prev: dict) -> str:
    """The label the next leg keeps."""
    name = prev.get("label")
    return name if isinstance(name, str) and not name.startswith(OWN) else ""


def reviewer(req, prev: dict) -> str | None:
    """The reviewer named for the job, unless that is who does the work now: then ccx picks another."""
    name = prev.get("reviewer")
    return None if not name or str(name).split(":", 1)[0] == (req.provider or req.to) else name


def texts(p, prev: dict, cwd: Path, words: str, asked: str, agreed: str | None = None) -> tuple[str, str]:
    """(what the new agent is sent, the task as this run's brief.md keeps it for whoever comes after): the task as first
    given with what was `asked` since, what is there now, and then the words of this leg. `agreed`: the task with what was asked since, as a person's yes to this
    command was checked against (ccx/grant_dispatch.py); that is sent, whatever the files say by now."""
    first, words = (relaypack.task_text(p, prev) or ""), words.strip()
    task = (("" if first and first in words else first) + asked).strip()
    if agreed:
        task = "" if agreed.strip() in words else agreed.strip()
    elif not first:
        task = f"{LOST}\n\n{task}".strip()
    pack = relaypack.render(relaypack.build(p, prev, cwd, task=agreed or first), with_task=False)
    sent = "\n\n".join(x for x in (task, pack) if x) + NOW + words
    return sent, f"{task}{ASKED_THEN}{words}" if task else words
