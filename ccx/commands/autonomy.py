"""ccx autonomy [set|merge] — how much the project manager does without asking (ccx/autonomy.py, K4)."""
from __future__ import annotations

from pathlib import Path

from .. import automerge, autonomy, projects
from ..config import load_config, paths
from ..ledger import load_run
from .common import _out
from .delegation import _git_tops


def _onoff(v: str | None) -> bool | None:
    return None if v is None else v == "on"


def cmd_autonomy(a) -> int:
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
        at = Path(load_run(p, a.run_id).get("cwd") or ".")
        repo = autonomy._repo_of(at) if at.is_dir() else None               # gone: the merge says so
        cat = projects.load(p)
        mine = next((x for top in ([repo, *_git_tops(repo)] if cat and repo else [])     # the project whose worktree this
                     if (x := projects.find(cat, str(top)))), None)          # run used; a linked worktree: its main checkout
        e = e or mine
        # what is named comes on top of the run's own project, never in its place. A repository inside the named project
        # is part of it; any other that the catalog does not have has no leave to merge
        own = mine or (e if e and repo and Path(e["path"]).resolve() in Path(repo).resolve().parents else None)
        # the working tree it is merged into can set a lower level itself, also when the entry is another one's
        both = [autonomy.level_for(e, p, cfg),
                *([autonomy.level_for(autonomy.in_folder(own, repo), p, cfg)] if e and repo else [])]
        info = {**min(both, key=lambda x: (autonomy.LEVELS.index(x["level"]), x["auto_merge"])),
                "auto_merge": all(x["auto_merge"] for x in both)}
        rules = [x for of in ([e] if e in (own, None) else [e, own]) if of for x in projects.approval_rules(of)]
        out = automerge.merge(p, a.run_id, info, cfg, rules=rules, apply=a.apply)
        if repo and not own and out.get("why_not"):
            out["why_not"].append(f"the project of this run ({repo}) is not in the list of projects: `ccx projects scan` lists it")
        _out({"autonomy": {k: info[k] for k in ("level", "source", "project", "auto_merge")}, **out})
        return 0 if out.get("can_merge") or out.get("merged") else 2
    _out(autonomy.overview(p, cfg, a.project))
    return 0


def register(sub) -> None:
    au = sub.add_parser("autonomy", help="how much the project manager does without asking: L0 propose, "
                                         "L1 ask before edits, L2 merge small checked branches")
    au.add_argument("--project", help="a project from the catalog (default: the overall level)")
    aus = au.add_subparsers(dest="autonomy_cmd")
    st = aus.add_parser("set", help="set the default level, or one project's level and merge permission")
    st.add_argument("level", nargs="?", choices=list(autonomy.LEVELS))
    st.add_argument("--project", help="this project only (kept in the hub, on this machine)")
    st.add_argument("--auto-merge", choices=["on", "off"], help="with --project: may L2 merge its small branches")
    mg = aus.add_parser("merge", help="L2: may this worktree run's branch be merged? --apply merges it")
    mg.add_argument("run_id")
    mg.add_argument("--project")
    mg.add_argument("--apply", action="store_true")
    au.set_defaults(fn=cmd_autonomy)
