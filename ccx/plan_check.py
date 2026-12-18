"""A check written into a plan or handed back by a sub-agent, and what ccx runs for it.

A `--check CMD` typed on the command line (`ccx run`, `ccx q add`, `ccx q accept`, `ccx batch` has none) runs as
given: the person wrote it. A check that comes from a file or from an agent's answer is data:

  * the `check` of a task in `ccx q add --plan` or `ccx batch` (a plan file, usually written by the lead agent),
  * a check a sub-agent writes into the pieces of a SPLIT is not even kept: each part takes its parent's check and
    where that came from (ccx/queue.py::add_split), so it runs exactly as the parent's would,
  * a queue piece's own check, when `ccx q run` runs the piece and when `ccx q accept` runs it on the merged tree
    (only a check given with `ccx q add --check` is marked as typed: `check_from` = "flag").

Such a check runs a command only when `check.plan_commands` (the person's config; default [] = none) lists that very
command (compared after trimming spaces, nothing else). Otherwise it may only look at files:

    "check": "pytest -q"                          a command: runs only when listed
    "check": {"run": "pytest -q"}                 the same
    "check": {"file_exists": "docs/x.md"}         a path, or a list of them
    "check": {"file_contains": {"path": "docs/x.md", "text": "## Usage"}}       or a list of those
    "check": {"changed_only": ["src/*", "tests/*"]}  every file changed since the run started matches a pattern

Keys can be combined; all must hold. Paths are relative to the folder the check runs in and may not leave it.
Patterns are matched (fnmatch, case-sensitive, `*` also crosses `/`) against the changed files' paths relative to
that folder; a file that was already untracked when the run started is not counted. Anything else (a command that
is not listed, an unknown key, a path outside) is not run: the piece then has no ccx check, which reads as not
verified (assessment check "missing"), and the run record's `check_not_run` says why.

The file checks run as a small process of their own (this file, run by the same Python with -I, standard library
only), so they go through the ordinary check runner: the same record, log, retry, baseline and `ccx stop` as any
check. Where the changes start from: CCX_CHECK_BASE (a commit; `ccx q accept` sets the tip before the merge), else
the run's undo snapshot (CCX_CHECK_START, the path of its undo.json, which the check runner sets), else HEAD. In
`ccx batch --merge` (experimental) the pieces share one run, so a piece's changed_only sees every piece's files."""
from __future__ import annotations

import base64
import fnmatch
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath

KEYS = ("run", "file_exists", "file_contains", "changed_only")
FLAG = "flag"                 # a queue item's `check_from` when its check was typed as `ccx q add --check`
SETTING = "check.plan_commands"


def listed(cfg: dict) -> list[str]:
    """The commands a check from a plan or an agent may run (check.plan_commands), trimmed."""
    raw = (cfg.get("check") or {}).get("plan_commands", [])
    if not isinstance(raw, list) or not all(isinstance(x, str) for x in raw):
        raise ValueError(f"{SETTING} must be a list of commands")
    return [x.strip() for x in raw if x.strip()]


def _strings(value, key: str) -> list[str]:
    items = [value] if isinstance(value, str) else value
    if not isinstance(items, list) or not items or not all(isinstance(x, str) and x.strip() for x in items):
        raise ValueError(f"{key} must be a path or a list of paths")
    return items


def _inside(rel: str, key: str) -> str:
    """`rel` as a forward-slash path that stays in the folder; ValueError for anything that could leave it."""
    if PurePosixPath(rel).is_absolute() or PureWindowsPath(rel).is_absolute() or PureWindowsPath(rel).drive \
            or rel.startswith(("/", "\\")):
        raise ValueError(f"{key}: {rel!r} is outside the folder the check runs in (an absolute path)")
    parts = [x for x in rel.replace("\\", "/").split("/") if x not in ("", ".")]
    if ".." in parts or not parts:
        raise ValueError(f"{key}: {rel!r} is outside the folder the check runs in")
    return "/".join(parts)


def _spec(raw: dict) -> dict:
    """The file checks of `raw`, checked for shape; ValueError says what is wrong."""
    spec: dict = {}
    if "file_exists" in raw:
        spec["file_exists"] = [_inside(x, "file_exists") for x in _strings(raw["file_exists"], "file_exists")]
    if "file_contains" in raw:
        items = raw["file_contains"]
        items = [items] if isinstance(items, dict) else items
        if not isinstance(items, list) or not items:
            raise ValueError("file_contains must be {\"path\": ..., \"text\": ...} or a list of those")
        spec["file_contains"] = []
        for x in items:
            if not (isinstance(x, dict) and isinstance(x.get("path"), str) and isinstance(x.get("text"), str)
                    and x["text"] and set(x) <= {"path", "text"}):
                raise ValueError("file_contains must be {\"path\": ..., \"text\": ...} or a list of those")
            spec["file_contains"].append({"path": _inside(x["path"], "file_contains"), "text": x["text"]})
    if "changed_only" in raw:
        spec["changed_only"] = _strings(raw["changed_only"], "changed_only")
    return spec


def resolve(raw, cfg: dict) -> tuple[str | None, str | None]:
    """(the command ccx runs for a check from a plan or an agent, why nothing runs); (None, None) for no check."""
    if raw is None or raw == "" or raw == {}:
        return None, None
    if isinstance(raw, str):
        raw = {"run": raw}
    if not isinstance(raw, dict):
        return None, (f"the check is neither a command nor an object with {', '.join(KEYS)}, so nothing was run "
                      "for it")
    unknown = [k for k in raw if k not in KEYS]
    if unknown:
        return None, (f"the check has {', '.join(map(repr, unknown))}, which is not a kind of check ccx knows "
                      f"({', '.join(KEYS)}), so nothing was run for it")
    try:
        spec = _spec(raw)
    except ValueError as e:
        return None, f"{e}, so nothing was run for this check"
    parts = [command(spec)] if spec else []
    if "run" in raw:
        run = raw["run"]
        if not isinstance(run, str) or not run.strip():
            return None, "the check's `run` is not a command, so nothing was run for it"
        if run.strip() not in listed(cfg):
            return None, (f"the command {run.strip()!r} was written into a plan or by an agent and is not in "
                          f"{SETTING}, so it was not run (such a check runs only a listed command, or looks at "
                          f"files: file_exists, file_contains, changed_only); list it with `ccx config set "
                          f"{SETTING} ...` or give it yourself as --check")
        parts.append(run.strip())
    return " && ".join(parts), None


def for_item(it: dict, cfg: dict) -> tuple[str | None, str | None]:
    """resolve() for a queue item: a check typed as `ccx q add --check` runs as given."""
    check = it.get("check")
    if it.get("check_from") == FLAG and isinstance(check, str):
        return check, None
    return resolve(check, cfg)


def warnings(tasks: list, cfg: dict, label) -> list[str]:
    """One line per task of a plan whose check will not run as written (said when the plan is added)."""
    out = []
    for n, t in enumerate(tasks):
        if isinstance(t, dict) and t.get("check") not in (None, ""):
            _, why = resolve(t["check"], cfg)
            if why:
                out.append(f"{label(n, t)}: {why}")
    return out


def command(spec: dict) -> str:
    """The command that runs the file checks in `spec`: this file, by this Python, isolated (-I: neither the
    script's folder nor the current one is on its import path). The spec travels as URL-safe base64, which no shell
    reads anything into."""
    data = base64.urlsafe_b64encode(json.dumps(spec, sort_keys=True).encode("utf-8")).decode("ascii").rstrip("=")
    exe, here = sys.executable, str(Path(__file__).resolve())
    if os.name == "nt":
        return f'"{exe}" -I "{here}" {data}'
    return shlex.join([exe, "-I", here, data])


def env_for(log_dir: Path | None, env: dict) -> dict:
    """The check runner's environment with CCX_CHECK_START (the run's undo.json), when there is one and no base is set."""
    if log_dir is None or env.get("CCX_CHECK_BASE") or env.get("CCX_CHECK_START"):
        return env
    undo = Path(log_dir) / "undo.json"
    return {**env, "CCX_CHECK_START": str(undo)} if undo.is_file() else env


# ---- below: what the check process itself runs (standard library only; nothing from ccx is imported) ----

def _git(*args: str) -> tuple[int, str]:
    r = subprocess.run(["git", *args], capture_output=True, stdin=subprocess.DEVNULL)
    return r.returncode, r.stdout.decode("utf-8", "replace")


def _start() -> tuple[str, set[str]]:
    """(what the changes are counted from, the untracked files at the start, relative to the repository's top)."""
    if os.environ.get("CCX_CHECK_BASE"):
        return os.environ["CCX_CHECK_BASE"], set()
    try:
        snap = json.loads(Path(os.environ["CCX_CHECK_START"]).read_text(encoding="utf-8"))
    except (KeyError, OSError, ValueError):
        return "HEAD", set()
    base = snap.get("base") or "HEAD"
    if base == "HEAD" and snap.get("head") == "HEAD" and snap.get("start_tree"):   # no commit at the start
        base = snap["start_tree"]
    return str(base), {x for x in snap.get("untracked") or [] if isinstance(x, str)}


def _changed() -> tuple[list[str] | None, str]:
    """The files changed since the start, relative to here (None and why when git cannot say)."""
    base, before = _start()
    rc, prefix = _git("rev-parse", "--show-prefix")
    if rc != 0:
        return None, "not in a git repository"
    prefix = prefix.strip()
    rc, diff = _git("-c", "core.quotepath=off", "diff", "--name-only", "--relative", "-z", base, "--", ".",
                    ":(exclude).ccx")
    if rc != 0:
        return None, f"git could not compare with {base}"
    rc, new = _git("-c", "core.quotepath=off", "ls-files", "-z", "--others", "--exclude-standard", "--", ".",
                   ":(exclude).ccx")
    if rc != 0:
        return None, "git could not list the new files"
    old = {x[len(prefix):] for x in before if x.startswith(prefix)}
    names = {x for x in diff.split("\0") if x} | {x for x in new.split("\0") if x and x not in old}
    return sorted(names), ""


def _main(argv: list[str]) -> int:
    data = argv[1]
    spec = json.loads(base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8"))
    here = Path.cwd().resolve()
    bad: list[str] = []

    def at(rel: str) -> Path | None:
        f = (here / rel).resolve()
        return f if f == here or f.is_relative_to(here) else None

    for rel in spec.get("file_exists", []):
        f = at(rel)
        if f is None:
            bad.append(f"{rel}: outside the folder the check runs in")
        elif not f.exists():
            bad.append(f"{rel}: missing")
        else:
            print(f"ok: {rel} exists")
    for x in spec.get("file_contains", []):
        f = at(x["path"])
        if f is None:
            bad.append(f"{x['path']}: outside the folder the check runs in")
        elif not f.is_file():
            bad.append(f"{x['path']}: missing")
        elif x["text"] not in f.read_text(encoding="utf-8", errors="replace"):
            bad.append(f"{x['path']}: does not contain {x['text']!r}")
        else:
            print(f"ok: {x['path']} contains {x['text']!r}")
    if "changed_only" in spec:
        names, why = _changed()
        pats = spec["changed_only"]
        if names is None:
            bad.append(f"changed_only: {why}, so the changed files are not known")
        else:
            out = [n for n in names if not any(fnmatch.fnmatchcase(n, p) for p in pats)]
            if out:
                bad.append(f"changed_only {pats}: changed outside: {', '.join(out[:20])}"
                           + (f" (and {len(out) - 20} more)" if len(out) > 20 else ""))
            else:
                print(f"ok: {len(names)} changed file(s), all in {pats}")
    for line in bad:
        print(f"FAILED: {line}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv))
