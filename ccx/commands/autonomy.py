"""ccx autonomy [set|merge] — how much the project manager does without asking (ccx/autonomy.py, K4)."""
from __future__ import annotations

import argparse
from pathlib import Path

from .. import autonomy, ledger, onlyperson, project, projects, queue
from ..config import load_config, paths
from ..gitpaths import canonical
from .common import OneProject, _out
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


def _for_the_person(p, cfg: dict, run_id: str, out: dict) -> dict:
    """A merge into a protected branch goes to the person: when `ccx q accept` would do it with their yes, its line is put on their
    list (an AI in the lead typed this) or said; else what it says is in the way."""
    from .. import automerge
    from ..accept import accept
    repo, into = out.get("repo"), out.get("into")
    if not repo or not into or not autonomy.protected(Path(repo), into, autonomy.settings(cfg)["protected"]):
        return {}
    rec = ledger.load_run(p, run_id)
    given = Path(rec.get("asked_in") or repo)
    given = given if given.is_dir() else Path(repo)
    root = project.find_root(given) or (given if queue.journal(given).is_file() else Path(repo))        # as `ccx q` finds it (root_of)
    if canonical(next(iter(autonomy.git_tops(root)), root)) != canonical(repo):
        return {"next": f"`ccx q accept` cannot do this one: the queue is in {root}, and the run goes into another checkout, {repo}. "
                        f"Only the person merges it; this is for them. {autonomy.by_hand(Path(repo), out['branch'], Path(rec['cwd']))}"}
    seen, _ = accept(p, cfg, root, [run_id], dry_run=True, into_protected=True)
    if not (plan := seen.get("plan")):
        said = "; ".join(str(x.get("why")) for x in seen.get("refused") or []) or "it does not say why"
        done = said.startswith("already accepted") and ", but " not in said
        return {"next": "nothing is left to do: it is in the project already" if done else f"`ccx q accept` would not take it in now either: {said}"}
    # what ccx goes by when it merges by itself and `ccx q accept` does not ask about; as if it had leave to merge: that is theirs to give
    against = [str(x) for s in plan for x in (s.get("check_not_run"), s.get("not_with_it") and "later changes in the same copy stay out") if x]
    against += [x for x in automerge.merge(p, run_id, {"level": "L2", "auto_merge": True}, cfg).get("why_not") or [] if " is protected: " not in x]
    argv = ["q", "accept", run_id, "--into-protected"]
    if onlyperson.who_types() == "user":                   # no `--cwd`: a path inside JSON cannot be copied as it stands
        return {"next": f"when you agree, type in {root}: `ccx {' '.join(argv)}`"}
    if not onlyperson.leave(p, "merge", root, argv, [run_id, *(str(s["run"]) for s in plan if s.get("run"))], against):
        return {"kept_for_the_person": False, "next": "do not try another way: say in your answer what you asked for and why; "
                                                      "ccx could not put it on the person's list"}
    return {"kept_for_the_person": True, "next": "do not try another way: say in your answer that this waits for the person"
            + (", and what speaks against it (`why_not`)" if against else "") + "; `ccx now` shows it to them, with the line that does it"}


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
        if a.apply and not out.get("merged"):
            try:
                out |= _for_the_person(p, cfg, a.run_id, out)
            except Exception as e:  # noqa: BLE001         # a queue that cannot be read: the refusal stands
                out["next"] = f"ccx cannot tell now whether the person could take it in: {type(e).__name__}: {e}"
        _out({"autonomy": {k: info[k] for k in ("level", "source", "project", "auto_merge")}, **out})
        return 0 if out.get("can_merge") or out.get("merged") else 2
    _out(autonomy.overview(p, cfg, a.project))
    return 0


def register(sub) -> None:
    au = sub.add_parser("autonomy", help="how much the project manager does without asking: L0 propose, "
                                         "L1 ask before edits, L2 merge small checked branches")
    au.add_argument("--project", action=OneProject, help="a project from the catalog (default: the overall level)")
    aus = au.add_subparsers(dest="autonomy_cmd", action=_KeepsProject)
    st = aus.add_parser("set", help="set the default level, or one project's level and merge permission")
    st.add_argument("level", nargs="?", choices=list(autonomy.LEVELS))
    st.add_argument("--project", action=OneProject, help="this project only (kept in the hub, on this machine)")
    st.add_argument("--auto-merge", choices=["on", "off"], help="with --project: may L2 merge its small branches")
    mg = aus.add_parser("merge", help="L2: may this worktree run's branch be merged? --apply merges it")
    mg.add_argument("run_id")
    mg.add_argument("--project", action=OneProject, help="also ask this project; the one the run was in is always asked")
    mg.add_argument("--apply", action="store_true")
    au.set_defaults(fn=cmd_autonomy)
