"""Experimental read-only pair preview. A matching plan ID is never permission to write."""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from . import autonomy, grants, holds, projects
from .check_shell import only_commands
from .config import Paths, load_config
from .gitpaths import canonical, is_link_or_reparse
from .runners import git_exe, real_objects


def _text(value, what: str) -> None:
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise ValueError(f"pair needs a nonempty, single-line {what}")


@dataclass(frozen=True)
class _Checkout:
    entry: dict
    root: Path
    scan_root: Path


def _project(cat: dict, name: str) -> _Checkout:
    # Never guess from a sentence, an alias, a missing folder or another checkout of this project.
    hits = [e for e in cat.get("projects", []) if e["name"].casefold() == name.casefold()]
    if len(hits) != 1:
        raise ValueError(f"{name!r} must name exactly one catalog project. See 'ccx projects'.")
    e = hits[0]
    root = Path(e["path"])
    roots = cat.get("roots")
    if not isinstance(roots, list) or not all(isinstance(r, str) for r in roots):
        raise ValueError("pair needs a catalog with scan roots")
    # Reject catalog redirections before reading the repository's settings or invoking Git.
    scan_roots = set(map(Path, roots))
    around = [d for d in root.parents if d in scan_roots]
    if not root.is_absolute() or ".." in root.parts or not around:
        raise ValueError(f"{name!r} is outside the catalog's scan roots")
    if (e.get("git") is not True or e.get("worktree_of")
            or e["name"] not in (root.name, f"{root.parent.name}/{root.name}")
            or root != canonical(root) or not root.is_dir() or is_link_or_reparse(root)):
        raise ValueError(f"{name!r} needs its original Git repository folder. Check the catalog and the path.")
    marker = root / ".git"
    if (not marker.is_dir() or is_link_or_reparse(marker) or os.path.lexists(marker / "commondir")
            or any(is_link_or_reparse(marker / x) for x in ("config", "HEAD", "objects", "refs"))
            or not (marker / "config").is_file() or not (marker / "HEAD").is_file() or not holds.is_repo(marker)):
        raise ValueError(f"{name!r} needs a main checkout with its own .git directory")
    return _Checkout(e, root, around[-1])


def _git_env(root: Path) -> dict:
    # No status/diff (filters, index refresh), fetch, inherited Git directory or trace-file settings.
    env = real_objects({k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")})
    # Pin this exact Git directory. Even if HEAD disappears now, never discover a repository above it.
    env.update(GIT_DIR=str(root / ".git"), GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
               GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="none", GIT_TERMINAL_PROMPT="0")
    return env


def _version(root: Path) -> dict:
    result = subprocess.run([git_exe(root), "-C", str(root), "rev-parse", "--path-format=absolute",
                             "--show-toplevel", "--git-common-dir", "--absolute-git-dir",
                             "HEAD^{commit}", "--symbolic-full-name", "HEAD"],
                            env=_git_env(root), stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
    lines = result.stdout.decode("utf-8").splitlines()
    if (result.returncode or len(lines) != 5 or Path(lines[0]) != root
            or Path(lines[1]) != root / ".git" or Path(lines[2]) != root / ".git"
            or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", lines[3])
            or not lines[4].startswith("refs/heads/")):
        raise ValueError(f"cannot verify the Git root, local branch and base commit of {root}")
    ids = sorted(holds.ids_of([root, root / ".git"]))
    if len(ids) != 2:
        raise ValueError(f"cannot identify both the checkout and Git directory of {root}")
    return {"branch": lines[4].removeprefix("refs/heads/"), "base_commit": lines[3], "directory_ids": ids}


def _rules(repo: _Checkout) -> dict:
    # Re-discover inherited rules. A stale catalog must not send us to a rule file in another project.
    root = repo.root
    files = [d / x for d in (root, *root.parents) if d.is_relative_to(repo.scan_root) for x in projects.RULE_FILES]
    old = repo.entry.get("rules", [])
    if not isinstance(old, list) or any(not isinstance(f, str) or Path(f) not in files for f in old):
        raise ValueError(f"unexpected rule path in the catalog for {root}")
    rules = []
    for f in files:
        if not os.path.lexists(f):
            continue
        if is_link_or_reparse(f) or not f.is_file():
            raise ValueError(f"pair needs a regular rule file at {f}")
        with f.open("rb") as stream:
            rules.append({"path": str(f), "sha256": hashlib.file_digest(stream, "sha256").hexdigest()})
    return {"rules": rules, "approval_rules": projects.approval_rules({"rules": [r["path"] for r in rules]})}


def _side(p: Paths, cfg: dict, repo: _Checkout, check: str) -> dict:
    root = repo.root
    local = root / ".ccx"
    policy = local / "autonomy.toml"
    if (is_link_or_reparse(local) or is_link_or_reparse(policy)
            or os.path.lexists(policy) and not policy.is_file()):
        raise ValueError(f"pair needs regular permission settings for {root}")
    level = autonomy.level_for(repo.entry, p, cfg)
    if level.get("problem"):
        raise ValueError(level["problem"])
    # firstchange.needed can write to the hub. A single-project yes would not cover the pair anyway.
    permission = {"level": level["level"], "source": level["source"], "pair_approval": "required"}
    return {"project": repo.entry["name"], "path": str(root), "check": check, "check_result": None,
            "worktree": "required", "permission": permission, **_rules(repo), **_version(root)}


def preflight(p: Paths, repos: Sequence[Sequence[str]], *, brief: str, budget_usd: float,
              expect_plan: str | None = None) -> dict:
    """Preview exactly two (catalog name, check) pairs or raise ValueError. Re-read both on every call."""
    _text(brief, "brief")
    if type(budget_usd) not in (int, float) or not 0 < budget_usd <= sys.float_info.max:
        raise ValueError("pair needs one positive finite total --budget in USD")
    if expect_plan is not None and (not isinstance(expect_plan, str) or not re.fullmatch("[0-9a-f]{64}", expect_plan)):
        raise ValueError("--expect-plan needs the full plan_id from a pair preview")
    if (not isinstance(repos, (list, tuple)) or len(repos) != 2
            or any(not isinstance(side, (tuple, list)) or len(side) != 2 for side in repos)):
        raise ValueError("give --repo NAME CHECK exactly twice")
    for name, check in repos:
        _text(name, "project name")
        _text(check, "check")
        if not only_commands(check).strip():
            raise ValueError(f"give a check command for {name!r}")
    cat, problem = projects.look(p)
    if problem:
        raise ValueError(problem)
    try:
        entries = [_project(cat, name) for name, _ in repos]
        a, b = (repo.root for repo in entries)
        if a.is_relative_to(b) or b.is_relative_to(a) or a.samefile(b) or (a / ".git").samefile(b / ".git"):
            raise ValueError("pair needs two distinct, non-nested repositories")
        remotes = [projects.local_fetch_identity(repo.root, _git_env(repo.root)) for repo in entries]
        if any(repo.entry.get("remote", "") != key for repo, (key, _) in zip(entries, remotes)):
            raise ValueError("a repository's remote changed since the catalog scan")
        if remotes[0][0] and remotes[0][0] == remotes[1][0]:
            raise ValueError("pair cannot use two checkouts of the same remote")
        cfg = load_config(p)
        plans = [_side(p, cfg, repo, check) for repo, (_, check) in zip(entries, repos)]
    except holds.Held:
        raise
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        raise ValueError(f"could not verify both repositories ({type(exc).__name__})") from exc
    preview = {"kind": "two_repo_preflight", "version": 1, "brief": brief, "budget_usd": float(budget_usd),
               "plans": plans, "authorized": False, "delegated": False, "adapter_boundary": "unverified"}
    plan_id = grants.content_hash(preview, {"remotes": remotes})
    if expect_plan is not None and expect_plan != plan_id:
        raise ValueError("the pair plan does not match --expect-plan. Preview both projects again.")
    return {**preview, "plan_id": plan_id}
