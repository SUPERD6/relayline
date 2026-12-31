"""The records of the second folder of a job that works in two (`ccx run --also`, ccx/alongside.py).

It is one run with one record. What is kept per folder (how the files were before and after, `undo.json` and what goes with
it) lies for the second one in `alongside/runs/<the run's own id>/` of ccx's state folder, laid out as a run folder, so that
undo, the copies and "who changed this file" read it with the code they have. Its `run.json` is no second record: it is
written anew from the run's own before it is read (`fresh`)."""
from __future__ import annotations

import contextlib
import os
from dataclasses import dataclass
from pathlib import Path

from . import ledger
from .config import Paths, provider_of
from .jsonfile import atomic_json

FOLDER = "alongside"
KEY = "also"                    # in the run's record: {"cwd": the second folder, "goes_on_from", what changed there, ...}
# of the second folder, but kept under its own name in there
ITS_OWN = ("copies", "repo_settings_marks", "repo_settings_root", "repo_settings_changed", "diffstat")


@dataclass(frozen=True)
class Beside(Paths):
    """The same hub; only the run folders are the second folders' own."""

    @property
    def runs(self) -> Path:
        return self.state / FOLDER / "runs"

    @property
    def ledger(self) -> Path:
        return self.state / FOLDER / "ledger.jsonl"


def second(rec: object) -> str | None:
    """The second folder of the run with this record, also of one that only read and will hand it on."""
    also = rec.get(KEY) if isinstance(rec, dict) else None
    at = also.get("cwd") if isinstance(also, dict) else None
    return at if isinstance(at, str) and at else None


def record(rec: dict) -> dict:
    """The run as it is told of its second folder: who, when and how it ended are the same, where and what are that folder's."""
    also = rec[KEY]
    out = {k: v for k, v in rec.items() if k not in (KEY, "files_by_git", "worktree", *ITS_OWN)}
    return {**out, "cwd": also["cwd"], "resumed_from": also.get("goes_on_from"), **{k: also[k] for k in ITS_OWN if k in also}}


def fresh(p: Paths) -> Beside:
    """Where they are, with every `run.json` in there as the run's own record is now (one that cannot be read stays)."""
    b = Beside(p.hub, p.guessed)
    for d in folders(b):
        rec = ledger.look_record(p.runs / d.name / "run.json", 0)[0]
        if isinstance(rec, dict) and second(rec):
            now = record({**rec, "run_id": d.name})
            if ledger.look_record(d / "run.json", 0)[0] != now:
                with contextlib.suppress(OSError):       # as it was: "running" there refuses an undo, so nothing is taken for ended
                    atomic_json(d / "run.json", now)
    return b


def folders(b: Beside) -> list[Path]:
    try:
        return sorted(d for d in b.runs.iterdir() if d.is_dir())
    except (FileNotFoundError, NotADirectoryError):
        return []


def kept(p: Paths, run_id: str) -> bool:
    """Does ccx know how the second folder of this run was before it?"""
    return os.path.exists(Beside(p.hub).runs / run_id / "undo.json")


def told(rec: dict) -> list[dict]:
    """For a receipt: what git saw change in each of the two folders: {"folder", "changed", "new", "more"}, or `unknown` with why. []: it had one."""
    if not second(rec) or rec.get("mode") != "write" or rec.get("state") == "running":
        return []
    also = rec[KEY]
    return [{"folder": str(also.get(repo) or cwd), **(also.get(files) or {"unknown": "the run ended before git was asked: look there with `git status`"})}
            for repo, files, cwd in (("first_repo", "first_files", rec.get("cwd")), ("repo", "files", also["cwd"]))]


def undo_in_terminal(p: Paths, run_id: str) -> str | None:
    """Why a page or a grant does not undo this run; None when it may."""
    return ("this job changed files in two folders, and only the terminal puts both back "
            f"(改了两个文件夹，要在终端里撤): `ccx undo {run_id}` shows what it would do") if kept(p, run_id) else None


def last_kept(p: Paths, rec: dict | None) -> str | None:
    """Of this run and those it goes on from, the nearest that could change files in the second folder."""
    seen: set[str] = set()
    while isinstance(rec, dict) and second(rec) and (rid := str(rec.get("run_id") or "")) and rid not in seen:
        if kept(p, rid):
            return rid
        seen.add(rid)
        rec = ledger.look_record(p.runs / str(rec.get("resumed_from") or "-") / "run.json", 0)[0]
    return None


def able(agents, cfg: dict) -> list[str]:
    return [x for x in agents if not cannot(x, cfg)]


def cannot(agent: str, cfg: dict) -> str | None:
    """Why this agent cannot be given a second folder; None when it can."""
    from . import agents
    pv = provider_of(cfg, agent)
    cli = pv.get("agent", "claude") if pv else agent
    if cli not in agents.NAMES or not agents.get(cli).second_folder:
        return f"{agent} cannot be let into a second folder: only Claude Code and Codex can (--also)"
    if cli == "codex" and (cfg.get("security") or {}).get("credential_guard", False) is not False:
        return f"{agent} cannot be let into a second folder while security.credential_guard is on: its rules know one folder (--also)"
    if cli == "codex":
        for where, args in (("[permissions.codex] write says itself", ((cfg.get("permissions") or {}).get("codex") or {}).get("write")),
                            ("its args in [providers] say themselves", (pv or {}).get("args"))):
            if "writable_roots" in str(args):
                return f"{agent} cannot be let into a second folder: {where} which folders are open (--also)"
    return None
