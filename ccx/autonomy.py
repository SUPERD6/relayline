"""How much the project manager may do without asking (K4): L0 only proposes, L1 dispatches read-only work and
stops before a sub-agent edits files, L2 also dispatches write work and merges a small, checked, reviewed
worktree branch into a working branch the project allowed.

Where the level comes from (later wins): [autonomy] level in tiers.toml (or `ccx config set autonomy.level`) ->
the hub's per-project setting (`ccx autonomy set L2 --project X`, <hub>/ccx/autonomy.json) -> the project's own
`.ccx/autonomy.toml`, which may only lower it (a sub-agent can write into the project, so it can't raise it) ->
`ccx run --autonomy L?` for one run. Merging may only be switched on per project, in the hub. A setting that is there
but cannot be read counts as L0, never as "nothing set": the hub's file for each catalog project, a project's own file
for that project. A level belongs to a folder: `ccx autonomy set` writes it down. One without a folder (set by an older
ccx) goes by the name in the catalog, and without the catalog it counts for every folder. An entry on another name than
the project's may only make the level stricter.
A folder that a readable catalog does not have goes by the default while autonomy.json itself cannot be read.

Whatever the level, these always go to the person (ALWAYS_ASK): sending outside this machine, merging into a
protected branch (main and the like), spending over a cap, research approval. ccx already refuses or stops on the
caps and approval rules (daily_usd, --budget, `ccx way --yes`, `ccx run --project` + approval_rules); this module
does not repeat those, it only decides dispatching and the L2 merge."""
from __future__ import annotations

import fnmatch
import json
import os
import re
import subprocess
import tempfile
import time
import tomllib
from pathlib import Path

from . import ledger, oslock, projects, staging
from .assessment import assess
from .config import Paths, load_config, paths
from .jsonfile import atomic_json
from .printed import _is_run_id, plain_name, shown
from .runners import git_exe, real_objects

LEVELS = ("L0", "L1", "L2")
DEFAULTS = {"level": "L1", "max_lines": 80, "max_files": 5, "protected": ["main", "master", "trunk", "release/*"]}
MEANS = {
    "L0": "propose only: say what would be sent where, how, and what it would cost; dispatch nothing",
    "L1": "dispatch read-only work by itself; stop before a sub-agent may edit files and ask the person",
    "L2": "dispatch read and write work; merge a small worktree branch whose check passed and whose review found "
          "nothing into the working branch, only where the project allowed merging and never into a protected branch",
}
ALWAYS_ASK = (
    "sending anything outside this machine: email, chat, issues, PR comments to others, publishing",
    "merging into the main branch (or any protected branch)",
    "spending over a cap: a provider's daily_usd, --budget, `ccx way --risk critical`, `ccx discuss`",
    "research approval: a project's approval_rules",
)


def settings(cfg: dict) -> dict:
    return {**DEFAULTS, **(cfg.get("autonomy") or {})}


def _norm(level) -> str:
    v = str("" if level is None else level).strip().upper()
    if v in ("0", "1", "2"):
        v = "L" + v
    if v not in LEVELS:
        raise ValueError(f"autonomy level must be one of {', '.join(LEVELS)}, not {level!r}")
    return v


def store(p: Paths) -> Path:
    return p.state / "autonomy.json"


# the `source` of a level that was set but cannot be read: the whole file, or one project's entry in it
UNREADABLE, ODD_ENTRY = "hub autonomy.json, which cannot be read", "hub project, which cannot be read"
LOST = "hub project, and the catalog does not say which folder that is"        # the strictest that could be meant


def hub_levels(p: Paths) -> tuple[dict, str]:
    """(<hub>/ccx/autonomy.json, "") or ({}, why it cannot be read). No file: nothing was set, no problem."""
    f = store(p)
    for i in range(10):
        try:
            data = json.loads(f.read_text(encoding="utf-8-sig"))         # -sig: an editor may put a BOM there
            break
        except FileNotFoundError:
            return {}, "it is a link that leads nowhere" if os.path.lexists(f) else ""
        except PermissionError as e:             # Windows, for the moment another ccx replaces the file
            if i == 9 or os.name != "nt":
                return {}, type(e).__name__
            time.sleep(0.05)
        except (OSError, ValueError, RecursionError) as e:
            return {}, " ".join(f"{type(e).__name__}: {e}".split())[:120]
    if not isinstance(data, dict) or not isinstance(data.get("projects", {}), dict):
        return {}, "it does not hold a table of projects"
    return data, ""


def _mend(p: Paths, wrong: str) -> str:
    return (f"{store(p)} cannot be read ({wrong}), so ccx does not know what was set for any project in it and takes "
            "each as L0. Put the file right by hand. If that cannot be done, move it away and set the level of every "
            "project again with `ccx autonomy set` (级别文件读不出：先手动修好；修不好就移走，再逐个项目重设)")


def _row(p: Paths, name: str, own) -> tuple[dict, str, str]:
    try:
        if own is None:
            return {}, "", ""
        return {**own, **({"level": _norm(own["level"])} if own.get("level") is not None else {})}, "", ""
    except (TypeError, AttributeError, ValueError):
        return {}, ODD_ENTRY, (
            f"what {store(p)} holds for {name} is not a level ccx knows, so it counts as L0: set it again with "
            f'`ccx autonomy set LEVEL --project "{_folder(own) or name}"` (这个项目的级别读不懂，按 L0 算，重设一次就行)')


def _place(path) -> str:
    return os.path.normcase(os.path.realpath(path))


def _home(e: dict | None) -> str | None:
    """The folder a level is written down for: the project's own; for a linked worktree its repository's."""
    at = (e or {}).get("worktree_of") or (e or {}).get("path")
    return os.path.realpath(at) if at else None


def _places(e: dict | None) -> list[str]:
    """The folder of a project; for a linked worktree also its repository's, whose level it has, as the last."""
    return list(dict.fromkeys(_place(x) for x in ((e or {}).get("path"), (e or {}).get("worktree_of")) if x))


def in_folder(e: dict | None, folder) -> dict:
    """The project `e` as it is worked on in `folder`: its level, and the .ccx/autonomy.toml that is there."""
    of = {**e, "worktree_of": e.get("worktree_of") or e["path"]} if e else {"name": None}
    return {**of, "path": str(folder)}


def listed_in(p: Paths, folder, otherwise: dict | None = None) -> dict:
    """`in_folder` of the project the catalog has for this very folder; where it has none, of `otherwise`."""
    return in_folder(_entry(p, str(folder)) or otherwise, folder)


def _folder(own) -> str | None:
    """The folder a level was set for. None when that is not known: set by an older ccx or by hand, or moved away since."""
    at = own.get("folder") if isinstance(own, dict) else None
    return at if isinstance(at, str) and os.path.isabs(at) and os.path.isdir(at) else None


def _rows_of(rows: dict, name: str | None, places: list[str]) -> tuple[list[str], list[str]]:
    """The entries about one project: (its own, the others for a folder of its). Its own is the one of its name, unless
    that says another folder; and one that is for exactly its folder (the last of `places`) and has no other project's
    name: the folder is its label, or the project has no name. The others may only make the level stricter: the project
    was called differently then, or the folder is a link by now, which whoever may write there can make."""
    own, others = [], []
    for n, row in rows.items():
        at = _folder(row)
        here, exact = at and _place(at) in places, at and os.path.normcase(at) in places[-1:]
        if n == name and (here or not at or not places) or exact and (n == at or not name):
            own.append(n)
        elif here:
            others.append(n)
    return own, others


HOW = ("`ccx projects scan` lists them again; if it says there are no roots, set them first: `ccx config set projects.roots "
       '"DIR;DIR"`, the folders your projects are in')


def lost(p: Paths, names: list[str] | None = None, wrong: str = "") -> str:
    """Why the catalog cannot say which folder is which project, and what to do; "" when it can, or when there never was
    one as far as can be told: no file, and no level set for a project. `names`: whose levels count for that reason;
    `wrong`: what `projects.read` said, when that was asked already."""
    wrong, (data, unread) = wrong or projects.read(p)[1], hub_levels(p)
    if not wrong or not (names or data.get("projects") or unread or os.path.lexists(projects.store(p))):
        return ""
    of = ", ".join(shown(n) for n in (names or [])[:5]) + (" ..." if len(names or []) > 5 else "")
    return (f"{projects.store(p)} cannot be used ({wrong}), so ccx does not know which folder is which project"
            f"{f', and the strictest level set for {of} counts here' if of else ''}. {HOW} "
            "(项目清单读不出或不见了，分不清哪个文件夹是哪个项目，先按最严的算；运行 ccx projects scan 重建清单就恢复)")


def hub_level(p: Paths, e: dict | None, name: str | None) -> dict:
    """What the hub sets for the project `e` (a catalog entry, or `in_folder`) or, without one, for `name`: {} for nothing,
    else {level?, auto_merge?, source, project: whom it was set for, folder?, problem?, lowers?}. `lowers`: not known to be
    about this folder, so it may only make the level stricter."""
    data, wrong = hub_levels(p)
    rows, places = data.get("projects") or {}, _places(e)
    if wrong:
        maybe = name or places and projects.read(p)[1]                     # it is a project, or nothing says it is none
        return {"level": "L0", "source": UNREADABLE, "problem": _mend(p, wrong)} if maybe else {}
    own, others = _rows_of(rows, name, places)
    got, less = _strictest(p, rows, own), _strictest(p, rows, others)
    if less.get("level") and not (got.get("level") and got["level"] <= less["level"]):
        return {**less, "lowers": True}
    if own:
        return got
    named, known = name in rows, {n: _folder(own) for n, own in rows.items()}
    if not places or not (named or None in known.values()):
        return {}
    cat, odd = projects.read(p)                    # some level has no folder, or its folder may have been left behind
    listed = {x["name"] for x in cat.get("projects") or []}
    there = projects.by_folder(cat) if odd or named else {}
    loose = [n for n, at in known.items() if not at and n not in listed]
    if odd and places[0] not in there:
        got = _strictest(p, rows, loose)
        return {"level": got["level"], "source": LOST, "project": None, "lowers": True,
                "problem": lost(p, loose, odd)} if got.get("level") else {}
    here = {os.path.basename(x).casefold() for x in places}
    near = [n for n in loose if re.split(r"[\\/]", n)[-1].casefold() in here]
    got = _strictest(p, rows, near + ([name] if named and _place(known[name]) not in there else []))
    return {**got, "lowers": True} if got else {}


def _strictest(p: Paths, rows: dict, names: list[str]) -> dict:
    """The strictest of these entries, as `hub_level` gives it; merging by itself only where each of them allows it."""
    out = {}
    for n in names:
        own, bad, said = _row(p, n, rows[n])
        one = ({"level": "L0", "source": bad, "problem": said} if bad
               else {"level": own.get("level"), "source": "hub project"})
        if not out or one["level"] and (not out["level"] or one["level"] < out["level"]):
            out = {**one, "project": n, "folder": _folder(rows[n]),
                   "auto_merge": own.get("auto_merge") is True and out.get("auto_merge", True)}
        else:
            out["auto_merge"] = out["auto_merge"] and own.get("auto_merge") is True
    return out


def problem(p: Paths) -> str:
    """For `ccx doctor`: what is wrong with the levels the hub holds; "" when they can all be read."""
    data, wrong = hub_levels(p)
    if wrong:
        return _mend(p, wrong)
    said = [_row(p, n, own)[2] for n, own in (data.get("projects") or {}).items()]
    return "; ".join(x for x in [*said, lost(p)] if x)


def _entry(p: Paths, project) -> dict | None:
    if isinstance(project, dict) or not project:
        return project or None
    cat = projects.load(p)
    return projects.find(cat, project) if cat else None


def _project_file(path: str | None) -> dict:
    if not path:
        return {}
    f = Path(path) / ".ccx" / "autonomy.toml"
    try:
        return tomllib.loads(f.read_text(encoding="utf-8"))
    except (FileNotFoundError, NotADirectoryError):
        ccx = f.parent                         # really no file, or a link / a plain file in its place that leads nowhere
        return {"level": "L0"} if os.path.lexists(ccx) and not ccx.is_dir() or os.path.lexists(f) else {}
    except (OSError, ValueError):              # there but unreadable, not text, not TOML (a folder too): the strictest
        return {"level": "L0"}


def level_for(project=None, p: Paths | None = None, cfg: dict | None = None, flag: str | None = None) -> dict:
    """The level that applies to `project` (a catalog name or entry; None = no project) and where it came from.
    -> {level, source, auto_merge, project, means}. Also what `ccx ui` shows."""
    p = p or paths()
    cfg = cfg if cfg is not None else load_config(p)
    st = settings(cfg)
    level, source = _norm(st["level"]), "config"
    e = _entry(p, project)
    name = e["name"] if e else (project if isinstance(project, str) else None)
    if name and not e and os.path.isabs(name):
        e = in_folder(None, name)
    own = hub_level(p, e, e["name"] if e else name)
    if own.get("level") and not (own.get("lowers") and LEVELS.index(own["level"]) >= LEVELS.index(level)):
        level, source = own["level"], own["source"]
    for at in (e["path"], e.get("worktree_of")) if e and e.get("path") else ():     # a linked worktree: its repository's too
        pf = _project_file(at)
        if pf.get("level") is not None:
            try:
                lower = _norm(pf["level"])
            except ValueError:
                lower = "L0"                   # unreadable means the strictest, not the default
            if LEVELS.index(lower) < LEVELS.index(level):
                level, source = lower, "project .ccx/autonomy.toml"
    if flag:
        level, source = _norm(flag), "--autonomy"
    told = own if own and source == own["source"] else {}
    return {"level": level, "source": source, "means": MEANS[level],
            "auto_merge": own.get("auto_merge") is True and level == "L2" and not own.get("lowers"),
            "project": _called(p, e, name, own) if told else name,
            **({"problem": own["problem"]} if told.get("problem") else {})}


def _called(p: Paths, e: dict | None, name: str | None, own: dict) -> str | None:
    """What `ccx autonomy set --project` takes for the project whose level counts: its name where that leads to its folder,
    else the folder. None: ccx cannot tell."""
    if own["source"] == LOST:
        return None
    at = own.get("folder")
    if not at or own.get("lowers") and _place(at) not in _places(e):
        at = _home(e)
    if not at:
        return own.get("project") or name
    listed = _entry(p, at)
    at, called = _home(listed) or at, (listed or {}).get("name")
    return called if called and _place(_home(_entry(p, called)) or "") == _place(at) else at


def typed(p: Paths, project: str) -> str:
    """`--project` as `level_for` and `set_level` take it: a name that is known, or the full path of a folder."""
    if not os.path.isdir(project) or not re.match(r"\.\.?($|[\\/])", project) and (
            project in (hub_levels(p)[0].get("projects") or {}) or _entry(p, project)):
        return project
    return os.path.realpath(project)


def set_level(p: Paths, level: str | None, project: str | None = None, auto_merge: bool | None = None) -> dict:
    """`ccx autonomy set`: the default (in the hub's settings) or one project's level and merge permission."""
    if not project:
        if auto_merge is not None:
            raise ValueError("--auto-merge is per project: add --project NAME")
        from .settings import set_setting
        return set_setting(p, "autonomy.level", _norm(level))
    e, held = _entry(p, project), hub_levels(p)[0].get("projects") or {}
    if e:
        home = _home(e)
    elif project in held and not any(x["name"] == project for x in projects.load(p).get("projects") or []):
        home = _folder(held[project])          # not in the catalog, but a level is there: that one can be changed
    elif os.path.isabs(project) and os.path.isdir(project) and hub_level(p, in_folder(None, project), None):
        home = os.path.realpath(project)
    else:
        raise ValueError(f"no single project named {project!r} in the catalog; `ccx projects` lists them. Where several "
                         "have one name, give the folder")
    name = e["name"] if e else project
    label = name if e or project in held else None                         # without an entry the one that is there stays
    trees = [w["path"] for w in (e or {}).get("worktrees") or []]
    places = [_place(x) for x in (*trees, (e or {}).get("path"), home) if x]
    with oslock.hold(p.state / "autonomy.lock", 10, "the projects' autonomy levels"):
        data, wrong = hub_levels(p)
        if wrong:                              # writing now would drop what it holds for the other projects
            raise ValueError(f"nothing was set. {_mend(p, wrong)}")
        rows = data.setdefault("projects", {})
        own, others = _rows_of(rows, label, places)
        had, now = _strictest(p, rows, own), hub_level(p, e or (in_folder(None, home) if home else None), label)
        if not level and (others or now.get("lowers")):
            by = shown(", ".join(others) or now["project"] or "a project")
            raise ValueError(f"nothing was set. The level set for {by} counts here too: give the level as well, `ccx autonomy "
                             f'set LEVEL --project "{name}" --auto-merge on|off` (请把级别一起写上)')
        if had.get("problem") and not level:   # dropping it would loosen the level
            raise ValueError(f"nothing was set. {had['problem']}")
        row = dict(rows[own[0]]) if own and isinstance(rows[own[0]], dict) else {}
        for n in own:                          # one project has one entry
            del rows[n]
        for n in others:
            if os.path.normcase(_folder(rows[n])) in places:
                del rows[n]
            else:                              # a link by now: the level stays for its name, and no longer counts here
                del rows[n]["folder"]
        if level or had.get("level"):
            row["level"] = _norm(level or had["level"])
        if auto_merge is not None or row.get("auto_merge") and not had["auto_merge"]:
            row["auto_merge"] = bool(auto_merge)
        if home:
            row["folder"] = home
        key = name if e or not own else own[0]
        rows[home if key in rows else key] = row                           # the name may be on another folder's level
        atomic_json(store(p), data)
    return {"project": name, **{k: v for k, v in row.items() if k != "folder"}}


def overview(p: Paths, cfg: dict, project=None) -> dict:
    data, wrong = hub_levels(p)
    return {**level_for(project, p, cfg), "default": _norm(settings(cfg)["level"]),
            "projects": data.get("projects") or {}, **({"problem": _mend(p, wrong)} if wrong else {}),
            "always_ask": list(ALWAYS_ASK), "levels": MEANS}


def gate(info: dict, mode: str, approved: bool, plan: dict) -> dict | None:
    """Before a manager's dispatch: None = go on; else what to tell the lead instead of running."""
    lv = info["level"]
    if approved or lv == "L2" or (lv == "L1" and mode == "read"):
        return None
    why = ("L0, because the level set for this project cannot be read (级别读不出，按最严算): `ccx doctor` says what is wrong"
           if info["source"] in (UNREADABLE, ODD_ENTRY)
           else (f"{lv}{'' if lv == 'L0' else ' (edits wait for the person)'}, because {info['problem']}")
           if info["source"] == LOST
           else "L0: the manager only proposes" if lv == "L0"
           else "L1: this run may edit files, and edits wait for the person")
    return {"delegated": False, "autonomy": {k: info[k] for k in ("level", "source", "project")}, "why": why,
            "plan": plan,
            "next": "tell the person in a line what would run and its estimate; if they say yes, run the same "
                    "command again with --approved"}


# ---------------------------------------------------------------- the L2 merge
def _git(cwd, *args, env=None) -> tuple[int, str]:
    r = subprocess.run([git_exe(cwd), *args], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8",
                       errors="replace", stdin=subprocess.DEVNULL, env=real_objects(env))
    return r.returncode, (r.stdout if r.returncode == 0 else r.stdout + r.stderr).strip()


def _confirmed(root: Path) -> tuple[str, str, str]:
    """What the project has checked out: (branch as `symbolic-ref --short` gives it, full ref, its commit), all from one
    read of HEAD; empty without a branch."""
    rc, ref = _git(root, "symbolic-ref", "-q", "HEAD")
    rc2, out = _git(root, "-c", "core.warnAmbiguousRefs=false", "for-each-ref",
                             "--format=%(objectname) %(refname:short)", ref)
    tip, _, name = out.partition(" ")
    return (name, ref, tip) if rc == 0 and rc2 == 0 and name else ("", "", "")


def _repo_of(wt: Path) -> Path | None:
    """The working tree the run's worktree `wt` was made from, as the worktree's own path says (#1289). The folder git
    keeps the repository in does not tell: a linked worktree shares that of the main checkout, a submodule has it
    inside the repository above. None when that is no working tree of the same repository (any more): what ccx cannot
    tell it does not merge. A run without a worktree of its own: where the repository is."""
    from .workspace import canonical, worktree_repo
    ask = ("rev-parse", "--path-format=absolute", "--git-common-dir")
    rc, common = _git(wt, *ask)
    if rc != 0 or not common:
        return None
    owner = worktree_repo(wt)
    if owner is None:
        return canonical(common).parent
    rc, out = _git(owner, *ask, "--show-toplevel") if owner.is_dir() else (1, "")
    said = out.splitlines()
    try:
        same = (rc == 0 and len(said) == 2 and os.path.samefile(said[0], common) and os.path.samefile(said[1], owner))
    except OSError:
        same = False
    return owner if same else None


def protected(repo: Path, branch: str, patterns: list[str]) -> bool:
    """Is `branch` one of `patterns` or the remote's default branch? Compared by the name its full ref has after
    `refs/heads/`, in whatever form git gave it."""
    rc, head = _git(repo, "symbolic-ref", "refs/remotes/origin/HEAD")
    parts = head.split("/", 3)          # refs/remotes/origin/<name>
    names = list(patterns) + ([parts[3]] if rc == 0 and len(parts) == 4 and parts[1] == "remotes" else [])
    plain = branch.removeprefix("refs/").removeprefix("heads/")
    return any(fnmatch.fnmatchcase(b, x) for b in (branch, plain) for x in names)


def _numstat(wt: Path, base: str) -> tuple[int, list[str]]:
    """Changed lines and files of the worktree (committed, edited and new files) against base, without touching
    its index: a throwaway index file. The lines are counted by base's .gitattributes and by the worktree's, and the
    larger count is taken."""
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(d) / "index")}
        rc, out = _git(wt, "read-tree", "HEAD", env=env)       # #1096: a failed step leaves a too-small count
        step = "read-tree"
        if rc == 0:
            step, (rc, out, _) = "add", staging.add_all(_git, wt, env)
        if rc != 0:
            raise RuntimeError(f"git {step} failed: {' '.join(out.split())[-150:]}")   # git's fatal: comes last
        counts = [_git(wt, "diff", "--cached", "--numstat", base, env=real_objects(env, at)) for at in (None, base)]
    if any(rc != 0 for rc, _ in counts):
        return 0, []
    lines, files = 0, []
    for _, out in counts:
        rows = [(row.split("\t", 2) + ["", ""])[:3] for row in out.splitlines()]
        lines = max(lines, sum((int(a) if a.isdigit() else 1) + (int(b) if b.isdigit() else 0) for a, b, _ in rows))
        files = files or [f for *_, f in rows]
    return lines, files


def _next_step(wt: Path, run_id: str) -> str:
    return (f"see what changed with `git -C \"{wt}\" status`, then merge it yourself. `ccx resume {run_id} "
            "--brief-file FILE --review on` runs the check and a review again, but after an edit or a commit made outside a "
            "run the merge is still yours: that review sees only what the resume itself changes (#1071)")


def _retry(run_id: str, when: str = "once that is settled", when_zh: str = "处理好之后重新合并这次运行就行") -> str:
    """The next step where ccx made the run's commit and the merge did not happen, for a reason other than that
    commit's content: the same command again, which looks at everything anew."""
    return (f"{when}, run `ccx autonomy merge {run_id} --apply` again ({when_zh}). Do not "
            "resume it for this: a resume counts from a start of its own, after that commit, and is then yours to merge "
            "(#1071)")


def _unverified(rec: dict, wt: Path, base: str | None, run_id: str, seen: dict | None = None) -> list[str]:
    """#1054: why the run's check and review don't speak for what a merge would bring in; [] when nothing says so.
    #1134: whether the content moved is assessment.assess's `revision`, on the fingerprint read here; `seen`, when
    given, gets that assessment (the merge preview shows it)."""
    from .workspace import full_tree
    why = []
    # `git add -A` commits what changed under a .ccx/ git does not ignore, and checked_tree leaves .ccx/ out
    spec = ("--", ".ccx", ":(glob)**/.ccx/**")
    rc, dirty = _git(wt, "status", "--porcelain", "--untracked-files=all", *spec)
    rc2, done = _git(wt, "diff", "--name-only", "--no-renames", base, "HEAD", *spec) if base else (0, "")
    if rc != 0 or rc2 != 0:
        why.append("cannot tell whether anything under .ccx/ changed: the person merges it")
    elif dirty or done:
        why.append("there are changes under .ccx/ that were not compared (.ccx/ 下有没被比对的改动，先忽略它或自己看过再合): "
                   "ignore it (a `.ccx/` line in the file `git rev-parse --git-path info/exclude` points to changes "
                   "nothing in the worktree), or look them over and merge it yourself")
    next_step = _next_step(wt, run_id)
    checked = rec.get("checked_tree")
    now, err = None, ""
    if checked:
        try:        # #1078: as delegate._seen_tree does: Exception only, an interrupt still gets through
            now = full_tree(wt)
        except Exception as e:  # noqa: BLE001
            err = " ".join(f"{type(e).__name__}: {e}".split())[:200]
    said = assess(rec, current_tree=now)
    if seen is not None:
        seen["assessment"] = said
    if said["revision"] == "unknown":           # no checked_tree, or no fingerprint now: never taken as the same
        note = f" (read error, 读取出错: {err})" if err else ""
        why.append(f"cannot tell whether the content changed since the check (无法确认检查之后内容有没有变){note}: "
                   f"{next_step}")
    elif said["revision"] == "changed":
        why.append("the worktree changed after the run's check and review (检查之后内容变了，先重新验收): "
                   f"{next_step}")
    return why


def _assessed(said: dict, told: set[str]) -> list[str]:
    """#1134: what assessment.assess says against an automatic merge, for each of its keys the record's own fields
    have not refused already (`told`: "check", "review", "delivery"); [] for a run that ended finished and done
    with its check and review passed. The stricter reading wins, with one exception kept as before: a check that
    is weak only because the run edited the tests it runs (basis_changed) is not refused here, as an edited test
    is an ordinary run (its headline says UNVERIFIED). A J7 weak check is refused by the record's own `weak`."""
    out = []
    if said["execution"] != "finished":
        out.append(f"the run did not finish (execution: {said['execution']})")
    if said["delivery"] != "done" and "delivery" not in told:
        out.append(f"the sub-agent did not report done (delivery: {said['delivery']})")
    if said["check"] not in ("passed", "weak") and "check" not in told:
        out.append(f"the check did not pass ({said['check']})")
    if said["review"] == "not-independent" and "review" not in told:
        out.append("the review was done by the same vendor as the sub-agent, not an independent one: "
                   "merge it yourself, or have another vendor review it")
    elif said["review"] != "passed" and "review" not in told:
        out.append(f"the independent review did not pass ({said['review']}): use --review on")
    if said["decision"] == "rejected":
        out.append("you rejected this run (`ccx verify --ok 0`): the person decides")
    return out


def _merge_commits(repo: Path, ref: str, branch: str, wt: Path) -> list[str]:
    """Why the person merges it: `ref` (the run's branch, or the commit about to be merged) has merge commits that the
    project's HEAD does not have, and what came in with one is not easy to review in a diff; [] when there are none. A
    git that cannot count them is a refusal too."""
    rc, n = _git(repo, "rev-list", "--merges", "--count", f"HEAD..{ref}")
    if rc != 0 or not n.isdigit():
        return [f"cannot tell whether {branch} has merge commits (无法确认分支里有没有合并提交；看过之后可以手动合), so the "
                f"person merges it: {n[-200:] or 'no output'}. {_by_hand(repo, branch, wt)}"]
    if int(n) == 0:
        return []
    return [f"{branch} has {n} merge commit(s), and the automatic merge only takes a branch without any: what came in "
            "with one is not easy to review in a diff (分支里有合并提交，自动合并只接受不带合并提交的分支；看过之后可以手动合). "
            + _by_hand(repo, branch, wt)]


def key_commits(repo: Path, tip: str, own: str, branch: str, wt: Path) -> tuple[str, str] | None:
    """(Why the person looks before `own` is merged into `tip`, how to go on then): its commits add files that look like
    keys, or other content to one that ccx took for moved. None when there is none."""
    keys = staging.committed(repo, tip, own)
    if keys == []:
        return None
    if keys is None:
        return (f"git cannot list what the commits of {branch} add (列不出分支的提交加了哪些文件), so the person merges it",
                _by_hand(repo, branch, wt))

    def named(names: list[str]) -> str:
        more = len(names) - staging.SHOWN
        return ", ".join(map(shown, names[:staging.SHOWN])) + (f" and {more} more" if more > 0 else "")
    rc, meet = _git(repo, "merge-base", tip, own)
    there = staging.changed(repo, meet, own) if rc == 0 and meet else None
    without = "" if there is None else (
        "If not: " + (f"the project has {named(both)} too, so put the project's one back in the worktree first, or ccx "
                      "commits this one as a change to it (项目里也有同名文件，先换回项目的那份). Then "
                      if (both := [n for n in keys if n in there]) else "")
        + f"`git -C \"{wt}\" reset --soft {meet[:12]}` turns the commits, all that are not in the project yet, back into "
        "uncommitted work; then the same command again, and ccx commits that as one, without them (of a file that was "
        "moved and changed, the old place is deleted all the same). ")
    return (f"the commits of {branch} add {named(keys)}, which by the name may hold a key; a merge brings the whole "
            "history, so also one that a later commit took out again (分支的提交里加了名字像密钥的文件，合进去连历史一起带进来，"
            "后来删掉的也算). The person looks first whether they belong in the project (先请人看过再合)",
            f"{without}If they do: {_by_hand(repo, branch, wt)}")


def _resumed(p: Paths, child, parent) -> tuple[dict, None] | tuple[None, str]:
    """The record of run `parent`, which the record of run `child` says it resumed -> (record, None), or (None, why
    there is none to go on from)."""
    name = shown(str(parent)[:80])
    if not _is_run_id(parent):
        return None, (f"the record of run {shown(str(child))} says it resumed {name}, which is not a run id "
                      "(记录里写的续跑来源不是一个运行 id)")
    try:
        rec = ledger.load_run(p, parent)
    except FileNotFoundError:
        return None, f"the record of run {name}, which it resumed, is missing"
    except (OSError, ValueError, RecursionError) as e:
        return None, f"the record of run {name}, which it resumed, cannot be read ({type(e).__name__})"
    if not isinstance(rec, dict):
        return None, f"the record of run {name}, which it resumed, cannot be read (not an object)"
    return rec, None


def _run_chain(p: Paths, rec: dict, run_id: str, hops: int = 20) -> list[str]:
    """`run_id` and the runs it resumed, back to the first one; [] when the records break off before it (one missing
    or unreadable, not a run id, a loop, more than `hops` resumes)."""
    ids = [run_id]
    while rec.get("resumed_from"):
        parent = rec["resumed_from"]
        if parent in ids or len(ids) > hops:
            return []
        rec, why = _resumed(p, ids[-1], parent)
        if why:
            return []
        ids.append(parent)
    return ids


def _run_head(p: Paths, run_id: str, name: str) -> str | None:
    """`head` in one of the small JSON records of a run's folder, or None."""
    try:
        return json.loads((p.runs / run_id / name).read_text(encoding="utf-8"))["head"]
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None


def _merged_before(p: Paths, chain: list[str], repo: Path) -> set[str]:
    """The commits ccx's own earlier merges of this work brought in: the second parent of the merge commit in the
    merge.json of the run and of the runs it resumed. A resume after such a merge goes on from there, which says
    nothing yet about what its review was given: see `_counts_from`."""
    heads = [h for h in (_run_head(p, i, "merge.json") for i in chain) if h]
    got = [_git(repo, "rev-parse", "--verify", "-q", f"{h}^2") for h in heads]
    return {sha for rc, sha in got if rc == 0 and sha}


def keep_merge(p: Paths, run_id: str, row: dict) -> None:
    """Write the run's merge.json: where its work was merged (the row that also went into the ledger). Written only
    here; `ccx q accept` and `ccx autonomy merge` both call it."""
    (p.runs / run_id / "merge.json").write_text(json.dumps(row), encoding="utf-8")


def _counts_from(p: Paths, run_id: str, sha: str) -> bool:
    """Whether run `run_id`'s review looked at everything since the commit `sha`: its own undo.json, the start the
    review is measured from, is that commit with nothing uncommitted and no untracked file beside it. With several
    resumes it carries on the start of the ones before it while the worktree stayed as they left it, and is a new one
    otherwise, so this one record is enough. Never read from another run of the chain instead: False when it is
    missing or unreadable."""
    try:
        snap = json.loads((p.runs / run_id / "undo.json").read_text(encoding="utf-8"))
        return snap["head"] == sha and snap["base"] == sha and snap["untracked"] == []
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return False


def _not_straight(p: Paths, rec: dict, run_id: str, start: dict | None, repo: Path, ref: str, branch: str,
                  wt: Path) -> list[str]:
    """Why the person merges it: `ref` did not grow straight from where its run started; [] when it did. What
    `git merge` brings in is merge-base..ref; the automatic merge takes it only when the merge-base is the start, or
    what ccx already merged of this branch (below). The start: base_sha of a --base upstream run, else the
    HEAD in the undo.json of the first run of the resume chain, written when it made this worktree (which is named
    after it); never the record of a resume, whatever branch that is on. After ccx merged this branch once the
    merge-base is the commit it merged: that one counts only when the start this run itself recorded is that commit
    too (`_counts_from`), whichever of the two the start came from. A run that is not the first of its chain needs the
    same when the merge-base is the start (#1071): it carries on the first run's start while the worktree stayed
    as that one left it, and has one of its own otherwise. Merge commits are said first; what git or the records
    cannot answer is a refusal."""
    rc, meet = _git(repo, "merge-base", "HEAD", ref)
    if rc == 1 and not meet:
        return [f"{branch} and the project's branch have no commit in common (运行分支和项目分支没有共同的提交), so it cannot "
                "be merged as it is, by ccx or by hand: look at it with "
                f"`git -C \"{repo}\" log {branch}` and decide what to do with its work"]
    merges = _merge_commits(repo, ref, branch, wt)
    if merges or (start and start.get("unknown")):       # an unknown start is refused with its own reason already
        return merges
    if rc != 0 or not meet:
        return [f"cannot tell whether {branch} still grows from where its run started (无法确认运行分支是不是还接在原来的起点上；"
                f"看过之后可以手动合), so the person merges it: {meet[-200:] or 'no output'}. {_by_hand(repo, branch, wt)}"]
    chain = _run_chain(p, rec, run_id)
    began = (start or {}).get("sha")
    if not began and chain and wt.name == chain[-1]:
        began = _run_head(p, chain[-1], "undo.json")
    again = meet != began and meet in _merged_before(p, chain, repo)
    if (meet == began and chain == [run_id]) or ((meet == began or again) and _counts_from(p, run_id, meet)):
        return []
    rc, tip = _git(repo, "rev-parse", f"{ref}^{{commit}}")
    rc2, dirty = _git(wt, "status", "--porcelain", "--untracked-files=all")
    if rc == 0 and rc2 == 0 and tip == meet and (not dirty or staging.dirty(wt) is False):
        return []                       # the project has all of it: there is nothing a merge would bring in
    if again:
        return [f"ccx already merged {branch} once, up to {meet[:12]}, and the start recorded for this run is not that "
                "commit (or cannot be read), so what was reviewed and what a merge would bring in are not the same "
                "changes; an uncommitted file that was in the worktree when it started counts too, one that ccx left out "
                "of the merge as well (这条分支已经自动合过一次，这次运行记录的起点不是合过的那个提交，或者读不出来，审过的改动和"
                "实际会合进去的改动不是同一份；开始时 worktree 里就有没提交的文件也算，包括上次合并没提交的那种；"
                f"看过之后可以手动合). {_by_hand(repo, branch, wt)}"]
    if meet == began:
        return [f"the worktree of {branch} had changes before this run that its review did not look at (an edit, a "
                "commit, or a new file git does not ignore), or the start recorded for this run cannot be read (#1071; "
                "续跑前 worktree 里已有这一轮审查没看过的改动：改过、提交过，或者多了 git 没忽略的新文件；也可能是读不出这次运行"
                "的起点记录。看过之后可以手动合). Of what the status below lists, commit only what belongs to the work, not a "
                f"cache, say (先看一眼列出的是不是都该提交). {_by_hand(repo, branch, wt)}"]
    if not began:
        return [f"there is no record of where {branch} started (找不到运行起点的记录), so what was reviewed cannot be "
                f"matched with what a merge would bring in. {_by_hand(repo, branch, wt)}"]
    return [f"{branch} does not grow straight from where its run started ({shown(str(began)[:12])}): it meets the project's "
            f"branch at {meet[:12]}, so what was reviewed and what a merge would bring in are not the same changes "
            "(运行分支不是从记录的起点直接往前长出来的，审过的改动和实际会合进去的改动不是同一份；看过之后可以手动合). "
            + _by_hand(repo, branch, wt)]


def _by_hand(repo: Path, branch: str, wt: Path) -> str:
    return (f"To merge it yourself: commit what `git -C \"{wt}\" status` still lists (no file with keys in it), run "
            f"`git -C \"{repo}\" merge --no-ff --no-commit {branch}`, look at what it changes with `git -C \"{repo}\" diff --cached`, then "
            f"`git -C \"{repo}\" commit`, or `git -C \"{repo}\" merge --abort` to leave it")


def _failed(m: dict) -> str:
    """Why `merge_branch` could not merge: the files in conflict by name (`shown`) with the kinds git gives
    (`content`, `modify/delete`, as far as the end of its output that is kept has them), else git's own words as they
    are, e.g. when an untracked file of the project would be overwritten: free text, not one of ccx's commands."""
    if not m["conflicts"]:
        return m["error"]
    kinds = list(dict.fromkeys(re.findall(r"^CONFLICT \(([a-z/ -]+)\)", m["error"], re.M)))
    return (f"conflict{' (' + ', '.join(kinds) + ')' if kinds else ''} in {', '.join(map(shown, m['conflicts']))} "
            "(这些文件和项目里的改动冲突)")


PLACEHOLDER = "<branch>"      # in a command, for a name that is not `plain_name`: no quoting is right in every shell


def back_out_text(repo: Path, name: str, word: str, head: str, frm: str) -> str:
    """#1125: how to take a merge back, for the person to read (nothing here runs it); shared by `undo` and by the
    warning of a merge that landed elsewhere than confirmed. `name` is the branch as the notes show it (`shown`),
    `word` what the commands have (the plain name, or `<branch>` for the person to fill in). Text and commands are
    one string that may be pasted whole, so each note line starts with `#` (a comment in bash and PowerShell; in cmd
    an unknown command, after which `&&` runs nothing) and has no `<`, `>`, `|`, `^`, `%`, `!` or single `&`. It
    continues a note line the caller began with `# `. Two lines, one of them: each is one line joined by `&&`,
    because pasted lines run one after the other whatever the one before did, and a bare `reset --keep` acts on
    whatever is checked out; both `switch` with `--no-guess` (no tracking branch made from a remote one). Line 1,
    `revert -m 1`, drops no commit whatever came since, but git counts the branch as merged afterwards, and a
    conflict with later commits stops it (`git revert --abort`). Line 2, `reset --keep` to `frm` (the merge's first
    parent), checks first that HEAD is an ancestor of the merge commit `head`: it stops at that check when the branch
    has commits after the merge (line 1's revert is one), at the switch while line 1's revert is stopped on a
    conflict (git refuses to switch then), and moves a branch already put back before the merge to `frm`."""
    g, h, f = f'git -C "{repo}"', head[:12], frm[:12]
    return (f"run ONE of the two git lines below, not both (lines starting with # are notes); they join commands "
            f"with `&&`, which Windows PowerShell 5.1 does not take: there split the line at each `&&`, run the first "
            f"part, then each next part only when the one before worked (只运行下面两行 git 命令里的一行，二选一，"
            f"以 # 开头的是说明；用了 `&&`，Windows PowerShell 5.1 不认它，在那里把这一行在每个 `&&` 处拆开，"
            f"先跑前一段，成功了再跑后一段). Line 1 loses no commit, also if {name} has new commits since; but git "
            f"then still counts the merged branch as merged, so merging it again later does not bring these changes "
            f"back until this revert is reverted; if it stops on a conflict, `git revert --abort` goes back "
            f"(第一行不丢提交，{name} 之后有新提交也行；但之后 git 仍认为那个分支已合入，再合同一个分支不会带回"
            f"这批改动，要先撤销这次 revert；因冲突停住时用 `git revert --abort` 退回去):\n"
            f"{g} switch --no-guess {word} && {g} revert --no-edit -m 1 {head}\n"
            f"# Line 2 puts {name} back at {f}, the commit before the merge, and keeps uncommitted edits. It checks "
            f"first that {name} is not past the merge commit {h}: when it has commits after the merge (the revert of "
            f"line 1 is one), the check fails and nothing is reset; while the revert of line 1 is stopped on a "
            f"conflict, its switch fails already. If {name} was put back to before the merge already, the check "
            f"passes and the line moves it to {f}, which drops none of its commits "
            f"(第二行把 {name} 放回合并之前的提交 {f}，未提交的改动保留。它先检查 {name} 没有越过合并提交 {h}："
            f"合并之后有了提交（第一行的 revert 也算）时检查不通过，什么也不重置；第一行的 revert 因冲突停着时，"
            f"它的 switch 就会失败。{name} 已经被退回到合并之前时，检查会通过，这一行把它挪到 {f}，"
            f"不丢它已有的提交):\n"
            f"{g} switch --no-guess {word} && {g} merge-base --is-ancestor HEAD {head} && {g} reset --keep {frm}")


def _name_note(name: str) -> str:
    """The note for a branch name that does not go into the commands (see `plain_name`, `shown`)."""
    odd = shown(name) != name
    return ("the name of the branch is not only ASCII letters, digits and `. _ / -` (or it starts with `-`), so the "
            "commands do not have it: the word after `--no-guess` is a placeholder; put the exact name there, quoted "
            "for the shell you use; the exact name is `into` of this result"
            + (", and here its other characters show as ?" if odd else "")
            + " (分支名不只由 ASCII 字母、数字和 `. _ / -` 组成，或以 `-` 开头，所以没写进命令：命令里 `--no-guess` "
            "后面那个词是占位；请把准确的分支名按你用的 shell 加好引号填进去，准确的名字就是这份结果的 `into`"
            + ("，这里名字里的其余字符显示成 ?" if odd else "") + "); ")


def _confirmed_note(target: str) -> str:
    """Where the exact name of the confirmed branch is when `shown` changed it (the result's `into` is where the
    merge went, which is not it then)."""
    return ("" if shown(target) == target else
            " (the exact name of the confirmed branch is `confirmed_into` in `merge.json` of this run; "
            "确认过的分支的准确名字见这次运行 `merge.json` 里的 `confirmed_into`)")


def way_back(repo: Path, into: str, head: str, frm: str) -> str:
    """`back_out_text` for one branch `into`: its name in the commands when it is plain, else `<branch>` and a note."""
    if plain_name(into):
        return back_out_text(repo, into, into, head, frm)
    return _name_note(into) + back_out_text(repo, shown(into), PLACEHOLDER, head, frm)


def undo_text(repo: Path, into: str, head: str, frm: str) -> str:
    """#1125: the `undo` of a merge that went where it was confirmed: it names the branch (`shown`) and the merge
    commit, then `way_back`. Starts with `# ` (a note line, see `back_out_text`); ends with the `reset --keep` line."""
    s = shown(into)
    return (f"# merged into branch {s} as merge commit {head[:12]} "
            f"(这次合并落在分支 {s} 上，合并提交 {head[:12]}); to take it back, " + way_back(repo, into, head, frm))


def already_in(repo: Path, sha: str, target: str, head0: str) -> str | None:
    """#1086: is commit `sha` already in `target` at `head0`? -> why not to merge it (it is, or git cannot say), or
    None when it is not. Both are fixed commits: the answer does not depend on what the project has checked out."""
    rc, _ = _git(repo, "merge-base", "--is-ancestor", sha, head0)
    if rc == 1:
        return None
    if rc == 0:
        return (f"the commit {sha[:12]} is already in {shown(target)}, so there is nothing to merge "
                f"(这个提交已经在 {shown(target)} 里，没有可合并的)")
    return (f"cannot tell whether the commit {sha[:12]} is already in {shown(target)} "
            f"(无法确认这个提交是不是已经在 {shown(target)} 里，没合并)")


def merges_of(repo: Path, sha: str, head0: str) -> set[str] | None:
    """#1086: the merge commits whose second parent is `sha` that the local branches or HEAD have now (normally
    none: `sha` was just committed). None when git cannot say."""
    rc, rows = _git(repo, "rev-list", "--parents", "--min-parents=2", "--branches", "HEAD", f"^{sha}", f"^{head0}")
    if rc != 0:
        return None
    return {ids[0] for ids in (r.split() for r in rows.splitlines()) if len(ids) == 3 and ids[2] == sha}


def landed(repo: Path, sha: str, target: str, head0: str, patterns: list[str], m_head: str = "",
           old: set[str] | frozenset = frozenset()) -> dict | None:
    """#1086: where did the merge of commit `sha` land? Only the merge commit's own facts count: its second parent
    is `sha`, its first parent is what the branch had before, and the local branches that contain it are where it
    went; a merge commit in `old` (there before this merge) is not this one. -> {into, from, head, warning};
    warning None when it went into `target` on top of `head0` (the confirmed state). None when there is no new merge
    commit of `sha` and HEAD right after the merge has `sha` already: `git merge` had nothing to merge. Nothing is
    undone: a reset could drop a commit somebody else made there since. What git cannot answer is said so, with
    `head` and `from` None when unknown."""
    # `m_head` (what merge_branch read after the merge) is the merge commit unless the project was switched away
    # first; else it is looked for among the merge commits the local branches and HEAD have and neither `sha` nor
    # `head0` has
    found = []
    if m_head and m_head != head0 and m_head not in old:
        rc, row = _git(repo, "rev-list", "--parents", "-n1", m_head)
        ids = row.split() if rc == 0 else []
        if len(ids) == 3 and ids[2] == sha:
            found = [ids]
    if not found:
        rc, rows = _git(repo, "rev-list", "--parents", "--min-parents=2", "--branches", "HEAD", f"^{sha}",
                        f"^{head0}")
        found = [ids for ids in (r.split() for r in rows.splitlines())
                 if rc == 0 and len(ids) == 3 and ids[2] == sha and ids[0] not in old]
        # no new merge commit anywhere, and what was checked out right after `git merge` has `sha` already (it is not
        # head0, which does not): `--no-ff` found nothing to merge there. A merge made and then reset away leaves
        # HEAD somewhere without `sha`, and is "cannot confirm" below, not "nothing merged"
        if rc == 0 and not found and m_head and m_head != head0:
            if _git(repo, "merge-base", "--is-ancestor", sha, m_head)[0] == 0:
                return None
    # #1125: each warning is one string that may be pasted whole, like `undo`: it starts with `# ` (a note line, see
    # `back_out_text`) and shows branch names through `shown`
    log = f"`git -C \"{repo}\" log --graph -5 --oneline --all`"
    meant = f"it was meant for {shown(target)} at {head0[:12]}"
    if len(found) != 1:
        return {"into": "?", "from": None, "head": None, "warning": (
            f"# cannot confirm where the merge went ({meant}){_confirmed_note(target)}: git does not show one merge "
            f"commit made by this run (无法确认合并落在哪个分支，请自己看一眼): {log}")}
    head, p1 = found[0][0], found[0][1]
    rc, refs = _git(repo, "for-each-ref", "--contains", head, "--format=%(refname:short)", "refs/heads/")
    branches = [x.strip() for x in refs.splitlines() if x.strip()] if rc == 0 else []
    if not branches:
        return {"into": "?", "from": p1, "head": head, "warning": (
            f"# cannot confirm where the merge went ({meant}){_confirmed_note(target)}: no branch holds the merge "
            f"commit {head[:12]}, which sits on {p1[:12]} (无法确认合并落在哪个分支，没有分支包含这个合并提交，"
            f"请自己看一眼): {log}")}
    if target in branches and p1 == head0:
        return {"into": target, "from": p1, "head": head, "warning": None}
    names = [target] if target in branches else branches
    into = ", ".join(names)       # the result's `into`: the exact names
    prot = [b for b in branches if protected(repo, b, patterns)] if target not in branches else []
    listed = ", ".join(shown(b) for b in names)
    if len(names) == 1:   # by the count, not by a comma: a branch name may have one
        way = way_back(repo, names[0], head, p1)
    else:    # several branches hold it: the person says which, and puts its name in place of the placeholder
        way = (f"check out the one of {listed} you mean; the word after `--no-guess` in the lines below is a "
               f"placeholder: put the exact name of that branch there, quoted for the shell you use (the exact "
               f"names are `into` of this result, joined by a comma and a space; 选出你指的那个分支并检出；下面命令里 "
               f"`--no-guess` 后面那个词是占位，请把那个分支的准确名字按你用的 shell 加好引号填进去，准确的名字见"
               f"这份结果的 `into`，用逗号加空格隔开); " + back_out_text(repo, "that branch", PLACEHOLDER, head, p1))
    return {"into": into, "from": p1, "head": head, "warning": (
        f"# the merge went into {listed} on top of {p1[:12]}, not into {shown(target)} on top of {head0[:12]} as "
        f"confirmed" + _confirmed_note(target) + " "
        + (f"(branch {', '.join(shown(b) for b in prot)} is protected) " if prot else "")
        + "(合并落在的分支或提交和确认过的不一样"
        + ("，落在了受保护的分支上" if prot else "")
        + f"，没有自动撤回，请自己看一眼): {log}; to undo it, {way}")}


def project_moved(repo: Path, target: str, head0: str) -> str | None:
    """#1086: has the project changed since `merge` confirmed it? None when it still stands on branch `target` at
    commit `head0` with no uncommitted change to tracked files; otherwise why not (refusing is the safe side, so a
    git that cannot answer counts as a change)."""
    # the slowest look first and the branch name last, so the name is read as close to `git merge` as it can be
    rc, dirty = _git(repo, "status", "--porcelain", "--untracked-files=no")
    if rc != 0:
        return "cannot tell whether the project has uncommitted changes (无法确认项目有没有未提交的改动，没合并)"
    if dirty:
        return ("the project got uncommitted changes while the merge was being prepared "
                "(准备合并期间项目里出现了未提交的改动，没合并)")
    rc, tip = _git(repo, "rev-parse", "HEAD")
    rc2, now = _git(repo, "symbolic-ref", "--short", "HEAD")
    if rc2 != 0 or now != target:       # said first: a switch moves HEAD too, and the branch is the news
        return (f"the project's branch changed while the merge was being prepared: it was on {shown(target)}, it is on "
                f"{shown(now[:80]) if rc2 == 0 and now else 'no branch'} now "
                "(准备合并期间项目检出的分支变了，没合并)")
    if rc != 0 or not head0:
        return "cannot tell whether the project's branch moved (无法确认项目的分支有没有动，没合并)"
    if tip != head0:
        return (f"{shown(target)} moved while the merge was being prepared: {head0[:12]} -> {tip[:12]} "
                f"({shown(target)} 在准备合并期间多了提交，没合并)")
    return None


# ---------------------------------------------------------------- merge steps shared with `ccx q accept`
def upstream_start(p: Paths, rec: dict, hops: int = 20) -> dict | None:
    """Where a `--base upstream` run's worktree started (#341): {sha, ref} from its record, or from the run it
    resumed (a resume works in the same worktree but records no base of its own). None = a head-based run (its own
    record, or the first one up the resume chain, says head or nothing), whose merge-base with the project's branch
    is its start point as before. {unknown: why} = the chain breaks before saying (a record missing or unreadable, a
    loop, more than `hops` resumes, an upstream run without base_sha): the caller refuses instead of guessing head."""
    seen: list = []       # not a set: a record can hold anything, also what has no hash
    while True:
        rid = rec.get("run_id")
        if rec.get("worktree_base") == "upstream":
            sha, name = rec.get("base_sha"), shown(str(rid)[:80])
            if not sha:
                return {"unknown": f"run {name} started from the upstream but records no base_sha"}
            if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-fA-F]{40}(?:[0-9a-fA-F]{24})?", sha):
                return {"unknown": f"run {name} started from the upstream, but the base_sha it records is not a commit "
                                   "id (记录里的起点不是一个提交编号)"}
            return {"sha": sha, "ref": rec.get("base_ref") or "the upstream"}
        if rec.get("worktree_base") or not rec.get("resumed_from"):
            return None
        seen.append(rid)
        parent = rec["resumed_from"]
        if parent in seen:
            return {"unknown": f"the resume chain loops back to run {shown(str(parent)[:80])}"}
        if len(seen) > hops:
            return {"unknown": f"the resume chain is too long (over {hops} runs)"}
        rec, why = _resumed(p, rid, parent)
        if why:
            return {"unknown": why}


def run_branch(p: Paths, rec: dict, wt: Path, run_id: str | None = None,
               hops: int = 20) -> tuple[str | None, str | None]:
    """#374: the branch run `rec` worked on -> (branch, None), or (None, why not). A resume works in the worktree of
    the run it resumed, so a resumed run's branch is ccx/<first run_id>, not ccx/<its own>. The worktree's checked-out
    branch is what its changes get committed to; it must be ccx/<id> of this run or of a run up its resume chain,
    else (detached, moved to another branch) nothing is merged. A chain that breaks before reaching that branch (a
    record missing or unreadable, a loop, more than `hops` resumes) is refused with the reason, never guessed."""
    rc, cur = _git(wt, "symbolic-ref", "--short", "-q", "HEAD")
    if rc != 0 or not cur:
        return None, "the worktree is not on a branch (detached HEAD): the person merges it"
    rid = run_id or rec.get("run_id")
    ids, broken = [rid], None
    while rec.get("resumed_from") and f"ccx/{ids[-1]}" != cur:
        parent = rec["resumed_from"]
        if parent in ids:
            broken = f"the resume chain loops back to run {shown(str(parent)[:80])}"
            break
        if len(ids) > hops:
            broken = f"the resume chain is too long (over {hops} runs)"
            break
        rec, broken = _resumed(p, ids[-1], parent)
        if _is_run_id(parent):         # its branch counts also when its record is gone; what is no id names no branch
            ids.append(parent)
        if broken:
            break
    if cur in {f"ccx/{i}" for i in ids if i}:
        return cur, None
    if broken:
        return None, f"cannot tell which branch this run worked on ({broken}): the person merges it"
    mine = ", ".join(f"ccx/{shown(str(i))}" for i in ids if i)
    return None, (f"the worktree is on {shown(cur)}, not a branch of this run or of the runs it resumed ({mine}): "
                  "the person merges it")


def unknown_start(start: dict) -> str:
    return f"cannot tell where this run started ({start['unknown']}): the person merges it"


def behind_start(repo: Path, target: str, start: dict) -> str | None:
    """#349: merging an upstream-based branch into a branch that lacks the commit it started from would bring the
    commits up to that one in too: a pull nobody asked for. -> why not, or None when `target` has the start point.
    N counts the commits of the run's start point (base_sha) that `target` lacks, not the upstream as it is now."""
    sha, name, ref = start["sha"], shown(target), shown(str(start["ref"]))
    rc, n = _git(repo, "rev-list", "--count", f"{target}..{sha}")
    if rc != 0:
        return f"cannot tell whether {name} has {sha[:12]} ({ref}), where this run started"
    if not n.isdigit() or int(n) == 0:
        return None
    head = (f"{name} is missing {n} commit(s) that this run started from ({ref} at {sha[:12]}): merging "
            "would bring them in too; ")
    rc, mine = _git(repo, "rev-list", "--count", f"{sha}..{target}")
    if rc == 0 and mine.isdigit() and int(mine) > 0:
        return head + (f"{name} and {ref} have diverged ({mine} local commit(s) not in it): bring "
                       f"{ref} into {name} yourself (`git pull --rebase` or `git pull`), then merge")
    return head + "pull first (`git pull`), then merge"


def _ident(repo: Path) -> list[str]:
    """`-c user.name/-c user.email` for a merge commit only where git has no identity (a fresh CI machine);
    otherwise the person's own identity signs it."""
    rc, email = _git(repo, "config", "user.email")
    return [] if rc == 0 and email else ["-c", "user.name=ccx", "-c", "user.email=ccx@localhost"]


def commit_sha(wt: Path, message: str, ident: bool = False, *, approved: dict | None = None,
               out: list[str] | None = None) -> tuple[str | None, str | None]:
    """Commit whatever the worktree still has uncommitted (a piece's work is normally committed already) and say
    which commit that leaves it on. -> (sha of the worktree's HEAD, None), or (None, why it could not: never empty).
    #1077: the untracked files are listed with --untracked-files=all, so `status.showUntrackedFiles=no` cannot hide a
    new file from the commit; a failed `git add -A` stops here instead of committing what it left staged. HEAD is
    read before anything is committed: with nothing to commit that is the answer, otherwise the new commit's parent
    must be it (a commit that came and went on the branch meanwhile would leave its history in the merge). New files
    that look like keys stay out (ccx/staging.py): their paths are added to `out`, for the caller to name."""
    rc, pre = _git(wt, "rev-parse", "HEAD")
    if rc != 0 or not pre:
        return None, f"cannot read the worktree's HEAD: {pre[-300:] or 'no output'}"
    rc, wdirty = _git(wt, "status", "--porcelain", "--untracked-files=all")
    if rc != 0:
        return None, f"cannot read the worktree's status: {wdirty[-300:] or 'no output'}"
    if approved is not None and (pre != approved["head"] or bool(wdirty) != approved["dirty"]):
        return None, "the approved worktree changed before staging"
    if not wdirty:
        return pre, None
    rc, msg, left = staging.add_all(_git, wt)
    if out is not None:
        out += left
    if rc != 0:
        return None, f"git add -A failed: {msg[-300:] or f'exit {rc}, no output'}"
    if approved is not None:
        rc, tree = _git(wt, "write-tree")
        if rc != 0 or not staging.same_but(wt, approved["tree"], tree, left):
            return None, "the worktree changed during staging. Changes are staged, nothing committed"
    if left and _git(wt, "diff", "--cached", "--quiet", "HEAD")[0] == 0:
        return pre, None                      # they were all there was
    rc, msg = _git(wt, *(_ident(wt) if ident else []), "commit", "-qm", message)
    if rc != 0:
        return None, msg[-300:] or f"git commit failed (exit {rc}, no output)"
    rc, sha = _git(wt, "rev-parse", "HEAD")
    if rc != 0 or not sha:
        return None, f"cannot read the worktree's HEAD after committing: {sha[-300:] or 'no output'}"
    # the new commit must have exactly one parent, the HEAD read before committing; asked of `sha` itself, not of
    # whatever HEAD is by now
    rc, row = _git(wt, "rev-list", "--parents", "-n", "1", sha)
    ids = row.split() if rc == 0 else []
    if not ids:
        return None, f"cannot read the new commit's parents: {row[-300:] or f'exit {rc}, no output'}"
    if ids != [sha, pre]:
        n = len(ids) - 1
        what = f"the new commit has {n} parents" if n > 1 else f"the new commit {sha[:12]} does not sit on {pre[:12]}"
        return None, (f"the branch moved while the worktree was being committed, or a commit hook made another commit "
                      f"({what}): the commit stays, nothing is merged")
    return sha, None


def committed_matches(wt: Path, sha: str, checked: str, out: list[str] | None = None) -> bool | None:
    """#1077: is what commit `sha` holds the content the run's check and review saw (`checked` = checked_tree)?
    True / False, or None when git cannot say. Only the whole tree's id counts: `_unverified` has already refused
    anything under `.ccx/` that differs (before the commit), and checked_tree keeps a tracked `.ccx/` file as
    indexed, so a tree that passed it is the same id as the commit unless something was written since; a write under
    `.ccx/` in that window is committed by `git add -A` and must not be excused. `out`: the files ccx left out of the
    commit (commit_sha says which), the only ones it may lack."""
    rc, tree = _git(wt, "rev-parse", f"{sha}^{{tree}}")
    if rc != 0 or not tree:
        return None
    return staging.same_but(wt, checked, tree, out or [])


def merge_branch(repo: Path, branch: str, message: str, ident: bool = False, ref: str | None = None) -> dict:
    """`git merge --no-ff branch` into what repo has checked out; on failure the merge is aborted, so the
    project is as it was. `ref` (a commit sha) merges that commit instead of whatever the branch is at by then, the
    message still names the branch (#1077). -> {merged, prev, head, conflicts: [files], error}"""
    _, prev = _git(repo, "rev-parse", "HEAD")
    rc, msg = _git(repo, *(_ident(repo) if ident else []), "merge", "--no-ff", "-m", message, ref or branch)
    if rc != 0:
        from .workspace import _git_z
        _, unmerged = _git_z(repo, "diff", "--name-only", "--diff-filter=U")        # the real names, not C-quoted
        _git(repo, "merge", "--abort")
        return {"merged": False, "prev": prev, "head": prev, "error": msg[-300:],
                "conflicts": unmerged}
    _, head = _git(repo, "rev-parse", "HEAD")
    return {"merged": True, "prev": prev, "head": head, "error": None, "conflicts": []}
