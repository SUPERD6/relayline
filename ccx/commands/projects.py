"""ccx projects [scan|show|pair] — the person's project catalog (ccx/projects.py), kept in the hub on this machine."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from .. import autonomy, closing, projects
from ..config import load_config, paths
from .common import _out


def _catalog(p) -> dict:
    """The catalog, {} when there is none yet. ValueError for one that is there and cannot be read."""
    if wrong := projects.problem(p):
        raise ValueError(wrong)
    return projects.load(p)


def cmd_projects(a) -> int:
    p = paths()
    sub = getattr(a, "projects_cmd", None)
    if sub == "pair":
        from ..two_repos import preflight
        if a.closed or len(a.budget) != 1 or len(a.expect_plan) > 1:
            raise ValueError("pair takes one --budget, at most one --expect-plan and no --closed")
        _out(preflight(p, a.repo, brief=a.brief, budget_usd=a.budget[0],
                       expect_plan=a.expect_plan[0] if a.expect_plan else None))
        return 0
    cfg = load_config(p)
    if sub == "scan":
        cat = projects.refresh(p, cfg, roots=a.root or None)
        out = {"catalog": str(projects.store(p)), "roots": cat["roots"], "missing_roots": cat["missing_roots"],
               "projects": len(cat["projects"]), "newest": [projects.brief_row(e) for e in cat["projects"][:10]]}
        if cat.get("ignored_exclude"):
            out["ignored_exclude"] = cat["ignored_exclude"]
            out["note"] = "projects.exclude takes absolute paths (or ~/...): these entries were not used"
        names = {e["name"] for e in cat["projects"]}
        if gone := [n for n in autonomy.hub_levels(p)[0].get("projects") or {} if n not in names]:
            out["levels_of_no_project"] = gone
            out["levels_next"] = ("a level is set for each of these names and no project here has it: when one is called "
                                  "something else now, set its level again (`ccx autonomy set LEVEL --project NAME`)"
                                  "; one that is gone needs nothing (这些名字设过级别，但目录里没有：改了名的要重设一次，删掉了的不用管)")
        _out(out)
        return 0
    cat = _catalog(p)
    if not cat:
        _out({"projects": [], "next": 'set the folders your projects live in: `ccx config set projects.roots '
                                      '"DIR;DIR"`, then `ccx projects scan`'})
        return 0
    if sub == "show":
        e, refusal = projects.lookup_exact(cat, a.name)
        if refusal:
            raise ValueError(refusal)
        if not e:
            raise ValueError(f"no project named {a.name!r} in the catalog; `ccx projects` lists them")
        _out(e)
        return 0
    rows, hidden = [], 0
    listed = projects.fold(cat, live=False)["projects"]      # worktrees under their repository; gone folders shown
    over = closing.closed(p, listed)
    for e in listed:
        at = over.get(e["path"])
        if (at is None) is a.closed:
            hidden += at is not None
            continue
        row = projects.brief_row(e)
        if at is not None:
            row["closed"] = time.strftime("%Y-%m-%d", time.localtime(at))
        if not os.path.isdir(e["path"]):
            row["missing"] = True
        rows.append(row)
    _out({"scanned_at": cat.get("scanned_at"), "projects": rows,
          **({"closed": hidden, "next": "`ccx projects --closed` lists those"} if hidden else {})})
    return 0


def cmd_where(a) -> int:
    p = paths()
    cat = _catalog(p)
    if not cat:
        raise ValueError('no project catalog yet: `ccx config set projects.roots "DIR;DIR"`, then `ccx projects scan`')
    cat = projects.fold(cat)                  # once: where and find both read it
    r = projects.where(cat, " ".join(a.words), limit=a.limit)
    if r["pick"]:
        e = projects.find(cat, r["pick"]) or {}
        e = projects.with_rules_now(e, e["path"], cat) if e else e
        r["path"] = e.get("path")
        r["read_first"] = e.get("rules", []) + [str(Path(e["path"]) / s) for s in e.get("state", [])
                                                 if s != "topics/"]
        rules = projects.approval_rules(e)
        if rules:
            r["approval_rules"] = rules     # the project's own words on approval; the lead decides
    else:
        r["next"] = ("several projects fit: ask which one (or use the name from the list)" if r["candidates"]
                     else "nothing in the catalog fits; `ccx projects` lists them, `ccx projects scan` refreshes")
    _out(r)
    return 0


def for_run(a) -> tuple[dict | None, dict | None]:
    """`ccx run --project X`: (the project, None) after pointing the run at its folder, or (None, what to tell
    the lead) when the project's rules speak of approval and the lead has not said it read them (--rules-ok)."""
    if a.cwd:
        raise ValueError("give --project or --cwd, not both")
    cat = _catalog(paths())
    if not cat:
        raise ValueError('--project needs the project catalog: `ccx config set projects.roots "DIR;DIR"`, then '
                         "`ccx projects scan`")
    e = projects.resolve(cat, a.project)
    if not os.path.isdir(e["path"]):
        raise ValueError(f"project {e['name']!r}: its folder {e['path']} is not there (the disk may not be "
                         "connected); nothing was started")
    if e.get("worktrees") and not e.get("worktree_of"):
        sys.stderr.write("note: running in the repository folder; to run in one of its worktrees give its name or "
                         f"path with --project ({', '.join(w['name'] for w in e['worktrees'])})\n")
    e = projects.with_rules_now(e, e["path"], cat)
    rules = projects.approval_rules(e)
    if rules and not a.rules_ok:
        return None, {"delegated": False, "project": e["name"], "path": e["path"], "approval_rules": rules,
                      "note": "the project's own rules on approval, quoted as written; ccx does not judge whether "
                              "this task is allowed",
                      "next": "read them; if they allow this task (or the person approved it), run again with "
                              "--rules-ok; otherwise ask the person first"}
    a.cwd = e["path"]
    return {"name": e["name"], "path": e["path"], "worktree_of": e.get("worktree_of"), "header": projects.brief_header(e),
            "approval_rules": rules}, None


def register(sub) -> None:
    wh = sub.add_parser("where", help='which project a sentence is about: ccx where "the desk pet" (code only, free)')
    wh.add_argument("words", nargs="+")
    wh.add_argument("--limit", type=int, default=5)
    wh.set_defaults(fn=cmd_where)
    pj = sub.add_parser("projects", help="your projects on this machine (catalog in the hub): list, scan, show, pair")
    pj.add_argument("--closed", action="store_true", help="only those put away with `ccx project close`")
    pjs = pj.add_subparsers(dest="projects_cmd")
    sc = pjs.add_parser("scan", help="find every project under projects.roots (full rescan)")
    sc.add_argument("--root", action="append", help="scan this folder instead of projects.roots (repeatable)")
    sh = pjs.add_parser("show", help="one project: path, summary, aliases, rule and state files, recent work")
    sh.add_argument("name")
    pair = pjs.add_parser("pair", allow_abbrev=False, help="preview a task in two Git repositories (experimental)",
                          description="Read-only preview. Starts no work, runs no checks and grants no permission.")
    pair.add_argument("brief", help="one shared task, in quotes")
    pair.add_argument("--repo", metavar=("NAME", "CHECK"), nargs=2, required=True, action="append",
                      help="exact catalog name and quoted check command. Give this twice.")
    pair.add_argument("--budget", metavar="USD", required=True, action="append", type=float,
                      help="one positive total for both repositories together")
    pair.add_argument("--expect-plan", metavar="ID", action="append", default=[],
                      help="refuse if the preview no longer matches this plan_id")
    pj.set_defaults(fn=cmd_projects)
