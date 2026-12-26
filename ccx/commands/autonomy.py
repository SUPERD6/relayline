"""ccx autonomy [set|merge] — how much the project manager does without asking (ccx/autonomy.py, K4)."""
from __future__ import annotations

import argparse

from .. import autonomy, projects
from ..config import load_config, paths
from .common import _out
from .delegation import merge_asking


def _onoff(v: str | None) -> bool | None:
    return None if v is None else v == "on"


class _KeepsProject(argparse._SubParsersAction):
    """argparse has the subcommand write its own `--project` over the one before it, also when it was not given: keep that one."""

    def __call__(self, parser, namespace, values, option_string=None):
        namespace.project_before = namespace.project
        super().__call__(parser, namespace, values, option_string)


def _which(a) -> None:
    """`--project` before the subcommand and after it name the same thing; two different ones are nobody's meaning."""
    before = getattr(a, "project_before", None)
    if None not in (before, a.project) and before != a.project:
        raise ValueError(f"--project is given twice, as {before!r} and as {a.project!r}: name one; nothing was changed")
    a.project = before if a.project is None else a.project


def cmd_autonomy(a) -> int:
    _which(a)
    p = paths()
    cfg = load_config(p)
    sub = getattr(a, "autonomy_cmd", None)
    if sub == "set":
        if not a.level and a.auto_merge is None:
            raise ValueError("give a level (L0, L1, L2) and/or --auto-merge on|off")
        _out({"set": autonomy.set_level(p, a.level, a.project, _onoff(a.auto_merge)),
              "now": autonomy.level_for(a.project, p, load_config(p))})
        return 0
    if sub == "merge":
        e = autonomy._entry(p, a.project) if a.project else None
        if a.project and not e:
            if lost := projects.problem(p) or autonomy.gone(p):
                raise ValueError(f"nothing was merged. {lost}")
            raise ValueError(f"no single project named {a.project!r} in the list of projects; nothing was merged. "
                             "`ccx projects` shows them")
        info, out = merge_asking(p, a.run_id, cfg, e, apply=a.apply)
        _out({"autonomy": {k: info[k] for k in ("level", "source", "project", "auto_merge")}, **out})
        return 0 if out.get("can_merge") or out.get("merged") else 2
    _out(autonomy.overview(p, cfg, a.project))
    return 0


def register(sub) -> None:
    au = sub.add_parser("autonomy", help="how much the project manager does without asking: L0 propose, "
                                         "L1 ask before edits, L2 merge small checked branches")
    au.add_argument("--project", help="a project from the catalog (default: the overall level)")
    aus = au.add_subparsers(dest="autonomy_cmd", action=_KeepsProject)
    st = aus.add_parser("set", help="set the default level, or one project's level and merge permission")
    st.add_argument("level", nargs="?", choices=list(autonomy.LEVELS))
    st.add_argument("--project", help="this project only (kept in the hub, on this machine)")
    st.add_argument("--auto-merge", choices=["on", "off"], help="with --project: may L2 merge its small branches")
    mg = aus.add_parser("merge", help="L2: may this worktree run's branch be merged? --apply merges it")
    mg.add_argument("run_id")
    mg.add_argument("--project", help="also ask this project; the one the run was in is always asked")
    mg.add_argument("--apply", action="store_true")
    au.set_defaults(fn=cmd_autonomy)
