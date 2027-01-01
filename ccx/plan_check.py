"""A check written into a plan or handed back by a sub-agent, and what ccx runs for it.

A `--check CMD` typed on the command line (`ccx run`, `ccx q add`, `ccx q accept`, `ccx batch` has none) runs as
given: the person wrote it. A check that comes from a file or from an agent's answer is data:

  * the `check` of a task in `ccx q add --plan` or `ccx batch` (a plan file, usually written by the lead agent),
  * a check a sub-agent writes into the pieces of a SPLIT is not even kept: each part takes its parent's check and
    where that came from (ccx/queue.py::add_split), so it runs exactly as the parent's would,
  * a queue piece's own check, when `ccx q run` runs the piece and when `ccx q accept` runs it on the merged tree.
    Only a check given with `ccx q add --check` runs as typed: the item says so (`check_from` = "flag") and ccx
    notes it in its own state, outside the project (mark_typed); the queue file is in the project, where a
    sub-agent can write, so the item's word alone is not taken. An item from before this version has no
    `check_from` at all and is treated as from a plan (its reason says so),
  * the check a resumed or restarted run takes from the record of the run before it, and the check a cut-off
    `ccx q accept` was running: the record says where the check came from (`check_origin`: "flag" or "plan", with
    the plan's own words in `check_spec`), and a plan's check is resolved again (from_record); a record from before
    this version says neither, so its command runs only when listed.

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
`ccx batch --merge` (experimental) the pieces share one run, so a piece's changed_only sees every piece's files.
Renames count as two paths (the old one and the new one). git is started by the absolute path ccx found on PATH
(CCX_CHECK_GIT, set by the check runner), never by a bare name that Windows would look for in the project folder
first, with the settings in _quiet_env (fsmonitor, hooks, the repository's filters, submodules and lazy fetch
switched off; changes inside a submodule's own folder are not counted, a new submodule commit is). A piece
`ccx q accept` finds already in the branch has no changed_only verdict: there is nothing to compare,
so its check is not run and the row says so. The sub-agent is shown what such a check looks at (describe), not the
command line ccx runs for it."""
from __future__ import annotations

import base64
import fnmatch
import hashlib
import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath, PureWindowsPath

KEYS = ("run", "file_exists", "file_contains", "changed_only")
FLAG = "flag"                 # a queue item's `check_from` when its check was typed as `ccx q add --check`
PLAN = "plan"                 # a check from a plan file, a split, or an item that cannot show it was typed
SETTING = "check.plan_commands"
_FROM_PLAN = "was written into a plan or by an agent"
_FIX_PLAN = f"list it with `ccx config set {SETTING} ...` or give it yourself as --check"
_FROM_OLD_ITEM = ("is on a queue item added before this version of ccx, which did not note whether a check was typed "
                  "with --check, so ccx can't tell it came from you")
_FIX_OLD_ITEM = f"add the piece again with `ccx q add --check`, or list the command with `ccx config set {SETTING} ...`"
_FROM_OLD_RECORD = ("is in the record of a run made before this version of ccx, which did not note whether the check "
                    "was typed with --check, so ccx can't tell it came from you")
_FIX_OLD_RECORD = f"give it yourself as --check, or list it with `ccx config set {SETTING} ...`"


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


def resolve(raw, cfg: dict, came: str = _FROM_PLAN, fix: str = _FIX_PLAN) -> tuple[str | None, str | None]:
    """(the command ccx runs for a check from a plan or an agent, why nothing runs); (None, None) for no check.
    `came` and `fix` word the reason for a command that is not listed."""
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
    if "changed_only" in spec:
        old = _old_git()
        if old:
            return None, f"{old}, so nothing was run for this check"
    parts = [command(spec)] if spec else []
    if "run" in raw:
        run = raw["run"]
        if not isinstance(run, str) or not run.strip():
            return None, "the check's `run` is not a command, so nothing was run for it"
        if run.strip() not in listed(cfg):
            return None, (f"the command {run.strip()!r} {came} and is not in {SETTING}, so it was not run (such a "
                          f"check runs only a listed command, or looks at files: file_exists, file_contains, "
                          f"changed_only); {fix}")
        parts.append(run.strip())
    return " && ".join(parts), None


def _typed_note(p, root, item_id: str, cmd: str) -> Path:
    key = "\0".join((os.path.normcase(str(Path(root).resolve())), str(item_id), cmd))
    return Path(p.state) / "typed-checks" / hashlib.sha256(key.encode("utf-8")).hexdigest()


def mark_typed(p, root, item_id: str, cmd: str) -> None:
    """Note, in ccx's own state (outside the project), that item `item_id` of the queue at `root` was given `cmd` as
    `ccx q add --check` (or is a part of a split of such an item)."""
    f = _typed_note(p, root, item_id, cmd)
    f.parent.mkdir(parents=True, exist_ok=True)
    from . import ownwrites                                  # in here: this file is also started by itself
    ownwrites.about(f, b"")
    f.write_text("", encoding="utf-8")


def is_typed(p, root, item_id: str, cmd: str) -> bool:
    return _typed_note(p, root, item_id, cmd).is_file()


def for_item(it: dict, cfg: dict, p, root) -> tuple[str | None, str | None, str]:
    """resolve() for a queue item, and where its check counts as coming from (FLAG or PLAN): a check typed as
    `ccx q add --check` runs as given when ccx noted it so (mark_typed); the item's own `check_from` is not enough."""
    check = it.get("check")
    src = it.get("check_from")
    if src == FLAG and isinstance(check, str) and check.strip() and is_typed(p, root, it.get("id"), check):
        return check, None, FLAG
    if src is None and check not in (None, ""):
        cmd, why = resolve(check, cfg, _FROM_OLD_ITEM, _FIX_OLD_ITEM)
    else:
        cmd, why = resolve(check, cfg)
    if why and src == FLAG:
        why = (f"the item says its check was typed with `ccx q add --check`, but ccx has no note of that in its own "
               f"state (the queue file is in the project, where a sub-agent can write), so it was taken as from a "
               f"plan: {why}")
    return cmd, why, PLAN


def from_record(rec: dict, cfg: dict) -> tuple[str | None, str | None]:
    """The check a resumed or restarted run takes from the record of the run before it (or a cut-off accept's): a
    typed one as it was, a plan's resolved again from its own words, and one from a record that does not say where it
    came from (before this version) runs only when listed."""
    origin, cmd = rec.get("check_origin"), rec.get("check_cmd")
    if origin == FLAG:
        return cmd or None, None
    if origin == PLAN:
        return resolve(rec.get("check_spec"), cfg)
    if rec.get("check_not_run") and not cmd:
        return None, rec["check_not_run"]
    if not cmd:
        return None, None
    return resolve(cmd, cfg, _FROM_OLD_RECORD, _FIX_OLD_RECORD)


def take_from_record(req, rec: dict, cfg: dict) -> None:
    """Set `req`'s check from the record of the run before it (from_record), with where it came from."""
    req.check, req.check_not_run = from_record(rec, cfg)
    if rec.get("check_origin") != FLAG and (req.check or req.check_not_run):
        req.check_origin = PLAN
        req.check_spec = rec.get("check_spec") if rec.get("check_origin") else rec.get("check_cmd")
    else:                                   # typed (or none): as typed, with no plan words left from before
        req.check_origin, req.check_spec = FLAG, None


def scoped(raw) -> bool:
    """A check that compares the files changed (changed_only): it needs a start to compare with."""
    return isinstance(raw, dict) and "changed_only" in raw


def describe(raw) -> str:
    """What a check from a plan looks at, in words, for the sub-agent's prompt (not the command ccx runs for it)."""
    if isinstance(raw, str):
        return raw.strip()
    if not isinstance(raw, dict):
        return str(raw)
    if set(raw) == {"run"} and isinstance(raw["run"], str):
        return raw["run"].strip()                  # a listed command alone: the command, as typed in the plan
    parts: list[str] = []
    fe = raw.get("file_exists")
    parts += [f"{x} exists" for x in ([fe] if isinstance(fe, str) else fe if isinstance(fe, list) else [])]
    fc = raw.get("file_contains")
    for x in [fc] if isinstance(fc, dict) else fc if isinstance(fc, list) else []:
        if isinstance(x, dict):
            parts.append(f"{x.get('path')} contains {x.get('text')!r}")
    co = raw.get("changed_only")
    if co:
        pats = [co] if isinstance(co, str) else co
        parts.append("every changed file matches " + ", ".join(map(str, pats)))
    if isinstance(raw.get("run"), str):
        parts.append(f"`{raw['run'].strip()}` passes")
    return "; ".join(parts)


def described(req) -> bool:
    """A plan's check with file checks in it: the sub-agent is told it as a condition (describe), not a command."""
    spec = getattr(req, "check_spec", None)
    return bool(req.check) and getattr(req, "check_origin", FLAG) == PLAN and isinstance(spec, dict) and any(
        k in spec for k in KEYS if k != "run")


def shown(req) -> str | None:
    """The check as the sub-agent is told it: a plan's in words (describe), a typed one as typed."""
    if req.check and getattr(req, "check_origin", FLAG) == PLAN and getattr(req, "check_spec", None) is not None:
        return describe(req.check_spec)
    return req.check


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


MIN_GIT = (2, 31)            # GIT_CONFIG_COUNT / _KEY_n / _VALUE_n: older git ignores them all (changes/797.md)
_VERSIONS: dict[str, tuple[int, int] | None] = {}


def _version_of(text: str) -> tuple[int, int] | None:
    import re
    m = re.match(r"\s*git version (\d+)\.(\d+)", text or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def _too_old(v: tuple[int, int] | None) -> str | None:
    if v is None:
        return "changed_only: git's version could not be read (it needs git 2.31 or newer)"
    if v < MIN_GIT:
        return (f"changed_only: git older than 2.31 (found {v[0]}.{v[1]}), which ignores the settings that keep git "
                "from starting programs the repository's config names")
    return None


def _old_git() -> str | None:
    """Why a changed_only check cannot run with the git on PATH (ccx's side, before anything runs), or None."""
    from .runners import exe_path
    try:
        exe = exe_path("git")
    except OSError:
        return "changed_only: git was not found"
    if exe not in _VERSIONS:
        try:
            r = subprocess.run([exe, "version"], capture_output=True, stdin=subprocess.DEVNULL, timeout=30)
            _VERSIONS[exe] = _version_of(r.stdout.decode("utf-8", "replace")) if r.returncode == 0 else None
        except (OSError, subprocess.SubprocessError):
            _VERSIONS[exe] = None
    return _too_old(_VERSIONS[exe])


def env_for(log_dir: Path | None, env: dict, cmd: str = "") -> dict:
    """For a command that runs the file checks (command() above; any other check's environment is left as it is): the
    check runner's environment with CCX_CHECK_GIT (git's absolute path on Windows, found on PATH and never in the
    current folder: runners.exe_path) and CCX_CHECK_START (the run's undo.json), when there is one and no base is
    set."""
    if str(Path(__file__).resolve()) not in str(cmd or ""):
        return env
    if not env.get("CCX_CHECK_GIT"):
        from .runners import exe_path
        try:
            env = {**env, "CCX_CHECK_GIT": exe_path("git")}
        except OSError:
            pass                       # no git: a changed_only check says git could not compare
    if log_dir is None or env.get("CCX_CHECK_BASE") or env.get("CCX_CHECK_START"):
        return env
    undo = Path(log_dir) / "undo.json"
    return {**env, "CCX_CHECK_START": str(undo)} if undo.is_file() else env


# ---- below: what the check process itself runs (standard library only; nothing from ccx is imported) ----

def _run_git(args: list[str], env: dict | None = None) -> tuple[int, str]:
    exe = os.environ.get("CCX_CHECK_GIT") or ""
    if os.name == "nt" and not (os.path.isabs(exe) and os.path.isfile(exe)):
        return 127, ""          # a bare `git` would be looked for in the project folder first
    try:
        r = subprocess.run([exe or "git", *args], capture_output=True, stdin=subprocess.DEVNULL, env=env)
    except FileNotFoundError:
        return 127, ""          # not there (on Linux and macOS: not on PATH)
    except OSError:
        return 126, ""          # there, but it could not be started
    return r.returncode, r.stdout.decode("utf-8", "replace")


def _filter_names() -> list[str]:
    """The filter drivers git starts a program for that the repository's own config (local or worktree, includes
    counted) sets. RuntimeError when git cannot list them (every git from 2.31 has --show-scope)."""
    rc, text = _run_git(["config", "--show-scope", "--get-regexp", r"^filter\."])
    if rc not in (0, 1):                     # 1: no filter at all
        raise RuntimeError("git could not list its filter settings")
    names: list[str] = []
    for line in text.splitlines() if rc == 0 else []:
        scope, key = line.partition("\t")[::2]
        key = key.split(" ", 1)[0]
        name = key[len("filter."):key.rfind(".")] if key.startswith("filter.") else ""
        if name and scope in ("local", "worktree") and name not in names:
            names.append(name)
    return names


def _quiet_env(env: dict, no_hooks: str) -> dict:
    """The environment git runs in for the file checks. Its settings go as GIT_CONFIG_COUNT / GIT_CONFIG_KEY_n /
    GIT_CONFIG_VALUE_n, which git reads after the repository's config (the same way as ccx/readguard.py
    git_guard_env), never as `-c` (a filter name may hold "="); GIT_CONFIG_PARAMETERS, which would outrank them, is
    left out. What is switched off:

      * core.fsmonitor=false (a program the config names, started while git lists files),
      * core.hooksPath = an empty folder, so post-index-change and any other hook does not run (measured: a
        post-index-change hook ran without it); GIT_OPTIONAL_LOCKS=0 is set too, as readguard sets it (not
        measured on its own here),
      * filter.<name>.clean / .smudge / .process emptied and .required=false for each filter in _filter_names,
      * diff.submodule=short, and the diff itself takes --ignore-submodules=dirty, --no-ext-diff and --no-textconv
        (no process in a submodule, no external diff, no textconv),
      * GIT_NO_LAZY_FETCH=1 and GIT_ALLOW_PROTOCOL=none: a partial clone does not fetch a missing object (which would
        run remote.<name>.uploadpack, core.sshCommand, core.gitProxy).

    Not covered: a sub-agent that can write `.git` can still change what git reads there in ways not listed here
    (objects, refs, other settings), so changed_only may then be wrong, as any check run in a tree the agent
    controls may be. A filter in the repository's config is emptied even when it is git-lfs (`git lfs install
    --local`): an LFS file whose times changed may then count as changed, so changed_only is stricter there."""
    out = {k: v for k, v in env.items() if k.upper() != "GIT_CONFIG_PARAMETERS"}
    pairs = [("core.fsmonitor", "false"), ("core.hooksPath", no_hooks), ("diff.submodule", "short")]
    for name in _filter_names():
        pairs += [(f"filter.{name}.{k}", "") for k in ("clean", "smudge", "process")]
        pairs.append((f"filter.{name}.required", "false"))
    try:
        have = max(0, int(str(out.get("GIT_CONFIG_COUNT", "0")).strip() or 0))
    except ValueError:
        have = 0
    out.update({"GIT_CONFIG_COUNT": str(have + len(pairs)), "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_LAZY_FETCH": "1",
                "GIT_ALLOW_PROTOCOL": "none"})
    for n, (key, value) in enumerate(pairs, start=have):
        out[f"GIT_CONFIG_KEY_{n}"], out[f"GIT_CONFIG_VALUE_{n}"] = key, value
    return out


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
    """The files changed since the start, relative to here (None and why when git cannot say). git older than 2.31
    ignores the settings _quiet_env gives (GIT_CONFIG_*): then nothing else is asked of it. ccx's side says so before
    the check runs (resolve: not verified); here, in the check itself, the check fails."""
    rc, text = _run_git(["version"])
    if rc == 127:
        return None, "git was not found (ccx gives its path as CCX_CHECK_GIT)"
    old = _too_old(_version_of(text) if rc == 0 else None)
    if old:
        return None, old.removeprefix("changed_only: ")
    try:
        with tempfile.TemporaryDirectory(prefix="ccx-no-hooks-") as d:
            return _changed_with(_quiet_env(dict(os.environ), Path(d).as_posix()))
    except RuntimeError as e:
        return None, str(e)
    except OSError as e:
        return None, f"no temporary folder for an empty hooks folder ({e})"


def _changed_with(env: dict) -> tuple[list[str] | None, str]:
    base, before = _start()
    rc, prefix = _run_git(["rev-parse", "--show-prefix"], env)
    if rc == 127:
        return None, "git was not found (ccx gives its path as CCX_CHECK_GIT)"
    if rc == 126:
        return None, "git could not be started"
    if rc != 0:
        return None, "not in a git repository"
    prefix = prefix.strip()
    rc, diff = _run_git(["-c", "core.quotepath=off", "diff", "--name-only", "--no-renames", "--no-ext-diff",
                         "--no-textconv", "--ignore-submodules=dirty", "--relative", "-z", base, "--", ".",
                         ":(exclude).ccx"], env)
    if rc != 0:
        return None, f"git could not compare with {base}"
    rc, new = _run_git(["-c", "core.quotepath=off", "ls-files", "-z", "--others", "--exclude-standard", "--", ".",
                        ":(exclude).ccx"], env)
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
