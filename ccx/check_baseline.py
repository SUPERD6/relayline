"""Experimental acceptance-check comparison against a clean dispatch-time Git tree."""
from __future__ import annotations

import os
import json
import re
import shutil
import stat
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path
from . import own_files, testcmd, worktree_files
from .printed import CODES
from .runners import git_exe, real_objects

LOG_BYTES = 256 * 1024                 # per stream, per check
KEY_ROOM = 12_000                       # read past what is kept, for a key that the cut would go through
BASELINE_FAILED = "check_baseline_failed"


def failed_cases(output: str, code: int) -> list[str] | None:
    """Only complete pytest short summaries identify cases; other formats remain Unknown.

    Requiring the summary's counts avoids treating a partial / interrupted list as complete.
    An equal exit code alone never proves equal failures. Names that hold what looks like a key are Unknown too: they are
    not kept as they are, and without it two of them may look like one.
    """
    if code == 0:
        return []
    if code != 1:
        return None
    output = CODES.sub("", output)
    cases = []
    counts = None
    for line in output.splitlines():
        match = re.match(r"^(FAILED|ERROR) (.+)$", line)
        if match and "::" in match[2]:
            text, depth, end = match[2], 0, len(match[2])
            for i, char in enumerate(text):
                if depth == 0 and text[i:i + 3] == " - ":
                    end = i
                    break
                if char == "[":
                    depth += 1
                elif char == "]":
                    depth -= 1
                    if depth < 0:
                        return None
            if depth:
                return None
            cases.append(text[:end].replace("\\", "/"))
        # pytest's terminal totals (including -q), not assertion messages in the traceback.
        if re.match(r"^[= ]*\d+ (?:failed|passed|error|skipped|xfailed|xpassed|deselected)", line):
            found = re.findall(r"(\d+) (failed|errors?)\b", line)
            if found:
                counts = sum(int(n) for n, _ in found)
    if not counts or not counts == len(cases) == len(set(cases)) or counts > 1000:
        return None
    from .transcript import without_keys
    return sorted(cases) if all(without_keys(x) == x for x in cases) else None


def save_logs(out: dict, stdout: str, stderr: str, directory: Path, name: str) -> None:
    """Add bounded log paths without changing the old exit/passed/tail fields. What looks like a key is not kept."""
    from .transcript import without_keys
    for stream, value in (("stdout", stdout), ("stderr", stderr)):
        data = value.encode("utf-8", errors="replace")
        target = directory / f"{name}.{stream}.log"
        kept = without_keys(data[:LOG_BYTES + KEY_ROOM].decode("utf-8", errors="ignore")).encode("utf-8")
        target.write_bytes(kept[:LOG_BYTES].decode("utf-8", errors="ignore").encode("utf-8"))
        out[f"{stream}_path"] = str(target)
        out[f"{stream}_truncated"] = len(data) > LOG_BYTES


def _git(root: Path, *args: str) -> str:
    # Read as bytes and decode here: text mode would turn a CR inside a `-z` name into LF (#1018, like #1007), so
    # only the other commands get the newline translation text mode did. Only a separate `-z` argument counts as
    # the `-z` kind (not `--null`, not a short option bundled as `-zs`).
    result = subprocess.run([git_exe(root), *args], cwd=root, capture_output=True, stdin=subprocess.DEVNULL,
                            timeout=60, env=real_objects({**os.environ, "GIT_OPTIONAL_LOCKS": "0"}))
    if result.returncode:
        raise OSError(f"git {next(a for a in args if a != '-c' and '=' not in a)} failed (exit {result.returncode})")
    out = result.stdout.decode("utf-8", "replace")
    if "-z" in args:
        return out
    return out.replace("\r\n", "\n").replace("\r", "\n").strip()


def _options(root: Path) -> dict[str, str]:
    options = {}
    for key in ("core.autocrlf", "core.eol", "core.symlinks"):
        try:
            options[key] = _git(root, "config", "--get", key)
        except OSError:
            pass                         # absent: Git uses its usual default
    return options


def capture(cwd: Path, directory: Path | None = None) -> dict:
    """Pin before the worker starts. Dirty / non-Git trees are deliberately not approximated by HEAD."""
    try:
        root = Path(_git(cwd, "rev-parse", "--show-toplevel")).resolve()
        head = _git(root, "rev-parse", "HEAD")
        if _git(root, "status", "--porcelain", "--untracked-files=normal"):
            return {"status": "Unknown", "reason": "dispatch tree is not clean"}
        if any(line.startswith(("160000 ", "120000 ")) for line in _git(root, "ls-files", "--stage").splitlines()):
            return {"status": "Unknown", "reason": "submodules or symlinks are not reproduced"}
        out = {"status": "ready", "repo": str(root), "head": head,
               "relative_cwd": cwd.resolve().relative_to(root).as_posix(), "git_options": _options(root),
               "include": worktree_files.listed(root)}
        if directory is not None:
            # A clean Git tree may contain LF *or* CRLF bytes for the same normalized blob. Preserve
            # actual dispatch bytes rather than hoping a fresh checkout has the same line endings.
            archive = directory / "check-baseline-start.zip"
            with zipfile.ZipFile(archive, "w", strict_timestamps=False) as saved:
                for name in filter(None, _git(root, "ls-files", "-z").split("\0")):
                    source = root / name
                    if source.is_symlink():
                        raise OSError("dispatch tree contains a symbolic link")
                    saved.write(source, name)
            if _git(root, "status", "--porcelain", "--untracked-files=normal") or _git(root, "rev-parse", "HEAD") != head:
                return {"status": "Unknown", "reason": "dispatch tree changed during capture"}
            out["archive"] = str(archive.resolve())
        return out
    except (OSError, ValueError, subprocess.TimeoutExpired, zipfile.BadZipFile):
        return {"status": "Unknown", "reason": "clean Git dispatch tree unavailable"}


def pinned(cwd: Path, tree: str) -> dict:
    """What `capture` gives, for a Git tree object: a commit of it that no branch holds, on top of HEAD."""
    root = Path(_git(cwd, "rev-parse", "--show-toplevel")).resolve()
    if any(line.startswith(("160000 ", "120000 ")) for line in _git(root, "ls-tree", "-r", tree).splitlines()):
        return {"status": "Unknown", "reason": "submodules or symlinks are not reproduced"}
    try:
        parent = ["-p", _git(root, "rev-parse", "-q", "--verify", "HEAD")]
    except OSError:
        parent = []                          # no commit yet
    head = _git(root, "-c", "user.name=ccx", "-c", "user.email=ccx@localhost", "commit-tree", tree, *parent,
                "-m", "ccx: a copy to run a check in")
    return {"status": "ready", "repo": str(root), "head": head, "git_options": _options(root),
            "relative_cwd": cwd.resolve().relative_to(root).as_posix()}


def differing(start: dict, base: str) -> dict[str, bool]:
    """{file: does `base` have it} for the files that differ between the commit or tree `base` and `start`'s commit."""
    out = _git(Path(start["repo"]), "diff-tree", "-r", "-z", "--no-renames", "--name-status", base, start["head"]).split("\0")
    return {name: how != "A" for how, name in zip(out[::2], out[1::2])}


def show_file(cwd: Path, commit: str, name: str) -> str | None:
    """The text of a file of the repository as `commit` has it. None when it has none, OSError when Git cannot tell."""
    listed = _git(cwd, "ls-tree", "--full-tree", commit, "--", name)
    if listed and not listed.startswith("100"):
        raise OSError("it is a link or a folder")
    return None if not listed else _git(cwd, "show", f"{commit}:{name}")


def _put_back(tree: Path, base: str, files: dict[str, bool]) -> None:
    for compiled in list(tree.rglob("__pycache__")):          # else the folder of a new package stays, and imports
        remove_tree(compiled)
    for name in (n for n, had in files.items() if not had):
        (tree / name).unlink(missing_ok=True)
        folder = (tree / name).parent
        while folder != tree and not any(folder.iterdir()):          # Git has no empty folders
            folder.rmdir()
            folder = folder.parent
    old = [n for n, had in files.items() if had]
    for i in range(0, len(old), 100):                     # so many names fit into one command everywhere
        _git(tree, "--literal-pathspecs", "checkout", base, "--", *old[i:i + 100])


def remove_tree(path: Path) -> None:
    def writable(func, name, exc):
        if not os.path.islink(name):         # what it leads to is somebody else's
            os.chmod(name, stat.S_IRWXU)
        func(name)
    shutil.rmtree(path, onerror=writable)


# Run inside the actual check interpreter, including editable-install import finders.
# Missing evidence (non-Python checks, -I/-S, abrupt exit) deliberately stays Unknown.
_IMPORT_PROBE = '''import atexit, json, os, sys
def _ccx_import_origins():
    paths = set()
    for module in list(sys.modules.values()):
        filename = getattr(module, '__file__', None)
        # CPython 3.13 clears __main__.__file__ before atexit, but retains
        # the file loader used to execute it (Python/pythonrun.c).
        if not filename and module is sys.modules.get('__main__'):
            filename = getattr(getattr(module, '__loader__', None), 'path', None)
        if filename:
            paths.add(os.path.realpath(filename))
        for directory in getattr(module, '__path__', ()):
            paths.add(os.path.realpath(directory))
    target = os.environ['CCX_BASELINE_IMPORTS'] + '.' + str(os.getpid()) + '.json'
    with open(target, 'w', encoding='utf-8') as saved:
        json.dump(sorted(paths), saved)
atexit.register(_ccx_import_origins)
'''


def _baseline_environment(sources: list[Path], cwd: Path, probe: Path, evidence: Path) -> dict:
    env = dict(os.environ)
    kept = []
    for entry in env.get("PYTHONPATH", "").split(os.pathsep):
        if not entry:
            continue
        path = Path(entry)
        resolved = (path if path.is_absolute() else cwd / path).resolve()
        if not any(resolved.is_relative_to(source.resolve()) for source in sources):
            kept.append(entry)
    env["PYTHONPATH"] = os.pathsep.join([str(probe), *kept])
    env["CCX_BASELINE_IMPORTS"] = str(evidence)
    return env


class NotBeside(OSError):
    """The copies of two repositories cannot lie as these do. Its text says why."""


def _side_by_side(top: Path, repo: str, other: str) -> tuple[Path, Path]:
    """Where the copies of two repositories go, so that a path from one to the other (../client) is the same as between them."""
    try:
        common = Path(os.path.commonpath([repo, other]))
    except ValueError:                       # two drives
        raise NotBeside("the two repositories are on different drives, so their copies cannot lie side by side") from None
    ways = [Path(x).relative_to(common) for x in (repo, other)]
    if sum(len(way.parts) for way in ways) > 6:
        raise NotBeside("the two repositories are too far apart for copies that lie side by side")
    for way in ways:
        (top / way).parent.mkdir(parents=True, exist_ok=True)
    return top / ways[0], top / ways[1]


def _clone(start: dict, tree: Path, hooks: Path) -> None:
    _git(hooks.parent, "-c", f"core.hooksPath={hooks}", "clone", "--shared", "--no-checkout", "--", start["repo"], str(tree))
    _git(tree, "config", "core.hooksPath", str(hooks))
    for key, value in start["git_options"].items():
        _git(tree, "config", key, value)


_FULL = re.compile(r'''"((?:[A-Za-z]:)?[\\/][^"]*)"|'((?:[A-Za-z]:)?[\\/][^']*)'|(?<![\w.:~$}%)\\/-])((?:[A-Za-z]:)?[\\/][^\s"';|&<>()]*)''')


def below(name: str, top: Path) -> str | None:
    """A full path as `top` names it, however its folder is spelled: by a link, by a short name of Windows. None when it is not in there."""
    if name.replace("\\", "/").startswith("//"):           # another machine: not asked
        return None
    path = Path(name)
    if not path.root:                                      # \\d and C:/x are no full path but on Windows
        return None
    for real in (lambda: path.parent.resolve() / path.name, path.resolve):       # a link in the folder by its own name, a link to it by where it goes
        try:
            return real().relative_to(top.resolve()).as_posix()
        except (OSError, ValueError, RuntimeError):
            continue
    return None


_HOME = re.compile(r'''(?<![^\s"'=(;&|])~(?=[\\/\s"';&|)]|$)|\$\{HOME\}|\$HOME\b|\$env:USERPROFILE\b|%USERPROFILE%''', re.I)


def at_home(cmd: str) -> str:
    """The command with the person's own folder written out."""
    try:
        return _HOME.sub(lambda _: Path.home().as_posix(), cmd)
    except RuntimeError:                                   # nobody knows where it is
        return cmd


def names_folder(cmd: str, repo: str) -> bool:
    """Does the command name this folder, or what is in it, by a full path?"""
    cmd = at_home(cmd)
    return (repo.replace("\\", "/").casefold() in cmd.replace("\\", "/").casefold()
            or any(below(next(filter(None, m.groups())), Path(repo)) for m in _FULL.finditer(cmd)))


def run_baseline(start: dict, cmd: str, run_dir: Path, timeout: int, runner, name: str = "check.baseline",
                 stop_file: Path | None = None, put_back: tuple[str, dict[str, bool]] | None = None,
                 beside: tuple[dict, tuple[str, dict[str, bool]] | None] | None = None, texts: dict[str, str] | None = None) -> dict:
    """An independent local clone: no source worktree registration, index, branch or checkout is changed.
    `put_back`: (a commit or tree, files as `differing` gives them) that are to be there as that one has them.
    `texts`: what these files hold there.
    `beside`: (what `pinned` gives, its own `put_back`) of a second repository, whose copy lies beside this one as it does itself.
    `start["include"]`: the list of what it gets besides (the second one has its own), `start["not_there"]`: what its folder has not got of that."""
    began = time.monotonic()
    out = {"status": "Unknown", "reason": start.get("reason", "baseline unavailable")}
    temporary, check = None, {}
    try:
        if start.get("status") != "ready":
            return out
        if stop_file is not None and stop_file.exists():     # #828: no clone for a command that would not be run
            out["reason"] = "stopped by ccx stop: not run"
            return out
        # Absolute references into the source would test the modified tree instead of the clone.
        if any(names_folder(cmd, x["repo"]) for x in (start, *(beside or ())[:1])):
            out["reason"] = "command references the source tree by absolute path"
            return out
        temporary = Path(tempfile.mkdtemp(prefix="baseline-tree-", dir=run_dir)).resolve()
        if temporary.parent != run_dir.resolve():
            raise OSError("baseline temporary directory escaped run directory")
        tree = temporary / "tree"
        hooks = temporary / "empty-hooks"
        hooks.mkdir()
        if beside:
            tree, other = _side_by_side(tree, start["repo"], beside[0]["repo"])
            _clone(beside[0], other, hooks)
            _git(other, "checkout", "--detach", beside[0]["head"])
            if beside[1]:
                _put_back(other, *beside[1])
        _clone(start, tree, hooks)
        if start.get("archive"):
            # Populate HEAD/index without running Git smudge filters or checkout hooks. In particular,
            # an LFS filter must not download data merely to reconstruct bytes already in the snapshot.
            _git(tree, "update-ref", "--no-deref", "HEAD", start["head"])
            _git(tree, "read-tree", start["head"])
            with zipfile.ZipFile(start["archive"]) as saved:
                for entry in saved.infolist():
                    target = tree / entry.filename
                    if not target.resolve().is_relative_to(tree.resolve()):
                        raise OSError("snapshot entry escaped baseline checkout")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(saved.read(entry))
                    if os.name != "nt":
                        target.chmod((entry.external_attr >> 16) & 0o777)
        else:
            _git(tree, "checkout", "--detach", start["head"])
        if put_back:
            _put_back(tree, *put_back)
        for path, text in (texts or {}).items():
            (tree / path).write_text(text, encoding="utf-8", newline="")
        source = Path(start["repo"])
        copies = [(source, tree, start), *([(Path(beside[0]["repo"]), other, beside[0])] if beside else [])]
        brought = []
        for at, copy, one in copies:             # as a new worktree gets it
            if names := one["include"] if "include" in one else worktree_files.listed(at):
                include = temporary / f"include-{len(brought)}"
                include.write_text(names, encoding="utf-8", newline="")
                brought.append((at, copy, worktree_files.bring(at, copy, include=include)))
        probe = temporary / "import-probe"
        probe.mkdir()
        (probe / "sitecustomize.py").write_text(_IMPORT_PROBE, encoding="utf-8", newline="")
        evidence = temporary / "import-origins"
        env = _baseline_environment([at for at, *_ in copies], tree / start["relative_cwd"], probe, evidence)
        check = runner(cmd, tree / start["relative_cwd"], timeout, log_dir=run_dir, log_name=name, env=env,
                       **({} if stop_file is None else {"stop_file": stop_file}))
        out = {"status": "Pass" if check["passed"] else "Fail", "head": start["head"], "check": check}
        origins = sorted({origin for path in temporary.glob("import-origins.*.json")
                          for origin in json.loads(path.read_text(encoding="utf-8"))})
        # through a link of the copy: installed dependencies, not the code whose change is asked about
        linked = [((at / name).resolve(), copy / name) for at, copy, got in brought for name in got.get("linked", [])]
        for real, seen in linked:
            origins = [str(seen / Path(p).relative_to(real)) if Path(p).is_relative_to(real) else p for p in origins]
        out["import_origins"] = origins
        if beside:                               # for check_reach alone: not in a record
            out["copied"] = [str(at / name) for at, _, got in brought for name in got.get("copied", [])]
        if check.get("stopped"):             # #828: no verdict is not a failing baseline
            out.update(status="Unknown", reason="stopped by ccx stop: no verdict")
        elif not check["passed"] and (not origins or any(
                Path(p).is_relative_to(source.resolve()) for p in origins)):       # the probe wrote them resolved
            out.update(status="Unknown", reason="baseline import origins unavailable or reference source tree")
        elif not check["passed"] and (missing := next(filter(None, (worktree_files.left_out(x[2]) for x in brought)), start.get("not_there"))):
            out.update(status="Unknown", reason=missing)             # it may fail for want of that
    except (OSError, ValueError, subprocess.TimeoutExpired, zipfile.BadZipFile) as e:
        out = {"status": "Unknown", "reason": str(e) if isinstance(e, NotBeside) else "baseline checkout or command could not run",
               **({"check": check} if own_files.kept(check) else {})}
    finally:
        if temporary is not None and temporary.parent == run_dir.resolve():
            try:
                remove_tree(temporary)
            except OSError:
                out.update(status="Unknown", reason="baseline cleanup failed", cleanup_path=str(temporary))
        out["seconds"] = round(time.monotonic() - began, 3)  # checkout, check and cleanup included
    return out


def only_baseline(check: dict) -> bool:
    return check.get("baseline_comparison") == "baseline_only"


def sensitivity(check: dict, baseline: dict) -> dict:
    """Compare complete pytest failure sets, falling back to an overall fail-to-pass transition.

    A disappeared failure is evidence only within this same command's parsed case lists;
    it does not establish that the command covers every requirement or uses independent tests.
    """
    out = {"sensitivity": "unknown"}
    before_check = baseline.get("check") or {}
    if ("passed" not in check or check.get("broken") or before_check.get("broken") or check.get("exit") == -1
            or before_check.get("exit") == -1 or baseline.get("status") not in ("Pass", "Fail")):
        return out
    before, after = before_check.get("failed_cases"), check.get("failed_cases")
    if before is not None and after is not None:
        out["fixed_cases"] = sorted(set(before) - set(after))
        if out["fixed_cases"]:
            out["sensitivity"] = "sensitive"
        elif set(before) == set(after):
            out["sensitivity"] = "insensitive"
    if baseline["status"] == "Pass":
        out["sensitivity"] = "insensitive" if check.get("passed") else "unknown"
    elif check.get("passed") and before_check.get("exit", 1) == 1:
        # Real run_check records always include exit. Preserve older summary-only callers.
        out["sensitivity"] = "sensitive"
    if out["sensitivity"] == "insensitive":
        why = ("the check already passed before the change" if baseline["status"] == "Pass" else
               "the same failing cases occur before and after the change")
        out["sensitivity_hint"] = why + "; it did not verify the new requirement; add a test for the new requirement"
    return out


class Checks:
    """One baseline per distinct command; each actual attempt retains its own check and log paths."""
    def __init__(self, cfg: dict, cwd: Path, run_dir: Path, record: dict, runner, enabled: bool, *,
                 start: dict | None = None, mark_attempt: bool = True, stop_file: Path | None = None,
                 snapshot=None, reach=None, beside=None, script=None):
        self.cwd, self.run_dir, self.record, self.runner = cwd, run_dir, record, runner
        self.snapshot, self.tree = snapshot, None   # #1054: snapshot(cwd) as the latest check left it
        self.timeout = int(cfg["defaults"].get("check_timeout_sec", 900))
        self.sensitivity = (cfg.get("check") or {}).get("sensitivity", "off")
        self.reach = reach if self.sensitivity == "reach" else None      # check_reach.before
        self.beside = beside                 # alongside.Second.before_check
        self.script = script                 # check_script.before: did the run change what the check runs
        self.include = worktree_files.listed(cwd) if script else None
        if self.sensitivity == "reach":      # it asks another question than the comparison with the dispatch tree below
            self.sensitivity = "off"
        self.on_fail = (cfg.get("check") or {}).get("baseline") == "on_fail"
        self.defer_review = self.on_fail or self.sensitivity == "escalate"
        if "also" in record:                 # the copy would be of the first one alone, and fail or pass for that
            start = {"status": "Unknown", "reason": "the job has a second repository, and the baseline is of the first one alone"}
        self.start = ((start if start is not None else capture(cwd, run_dir))
                      if enabled and (self.on_fail or self.sensitivity != "off") else None)
        if self.sensitivity != "off":
            record.update(check_sensitivity="unknown", check_sensitivity_mode=self.sensitivity)
        self.mark_attempt = mark_attempt
        self.stop_file = stop_file       # #828: `ccx stop` ends a running check and its baseline run
        self.baselines = {b["cmd"]: b for b in record.get("check_baselines", [])}
        if self.start is not None:
            record["check_baseline_start"] = self.start
        if self.reach or "also" in record:
            record.setdefault("check_include", worktree_files.listed(cwd))

    def run_there(self, cmd: str, start: dict, name: str, **kwargs) -> dict:
        """`run_baseline` for this run: what the command did to ccx's own files counts here too."""
        if there := kwargs.get("beside"):
            kwargs["beside"] = ({**there[0], "include": self.record["also"].get("check_include")}, there[1])
        out = run_baseline({**start, "include": self.record.get("check_include", self.include)}, cmd, self.run_dir, self.timeout, self._as_agreed, name, self.stop_file, **kwargs)
        self._added(out.get("check") or {})
        return out

    def _added(self, check: dict) -> None:
        """Approvals that came in during any check of this run: the receipt shows only the last check."""
        if check.get("own_files_longer"):
            self.record["own_files_longer"] = sorted({*check["own_files_longer"],
                                                      *(self.record.get("own_files_longer") or [])})

    def _as_agreed(self, cmd: str, cwd: Path, *args, **kwargs) -> dict:
        """The runner for a tree from before the work or without it, where an earlier round may have left other scripts."""
        return testcmd.refused(self.record, cmd, Path(cwd), place=False) or self.runner(cmd, cwd, *args, **kwargs)

    def __call__(self, cmd: str, **kwargs) -> dict:
        checks = self.record.setdefault("checks", [])
        if not_run := testcmd.refused(self.record, cmd, self.cwd):
            checks.append(not_run)
            return not_run
        look = self.reach() if self.reach else None        # before the check writes anything
        look_beside = self.beside(self) if self.beside else None
        look_script = self.script(cmd) if self.script else None
        if self.stop_file is not None:
            kwargs["stop_file"] = self.stop_file
        check = self.runner(cmd, self.cwd, self.timeout, log_dir=self.run_dir,
                            log_name=f"check.{len(checks) + 1}", **kwargs)
        for k in ("git_config_changed", "git_held"):
            if check.get(k):                 # from run_check itself, where no run compares
                self.record[k] = sorted({*check[k], *(self.record.get(k) or [])})
        self._added(check)
        if self.record.get("git_held"):      # #1656: the check changed git's settings: no git here from now on
            checks.append(check)
            return check
        if self.snapshot is not None:        # at once: a baseline run, the review and the closing all come after
            self.tree = self.snapshot(self.cwd)
        checks.append(check)
        # With baseline mode off, delegate retains its original failure-only timing field.
        if self.start is not None and self.mark_attempt and self.record.get("attempts"):
            self.record["attempts"][-1]["check_seconds"] = check.get("seconds")
        if self.sensitivity != "off":
            check.update(sensitivity="unknown", sensitivity_seconds=0)
            self.record["check_sensitivity"] = "unknown"
        if look and check.get("passed") is True:
            look(check)
        if look_beside and check.get("passed") is True and not self.record.get("git_held"):
            look_beside(check)
        if look_script and check.get("passed") is True and not check.get("broken") and not self.record.get("git_held"):
            look_script(check)
        if (self.start is None or check.get("broken") or check.get("stopped")
                or (check["passed"] and self.sensitivity == "off")):
            return check
        extra_seconds = 0
        if cmd not in self.baselines:
            name = "check.baseline" + (f".{len(self.baselines) + 1}" if self.baselines else "")
            start = self.start
            # what this check too had to do without; one that passed did not want for it
            if not check["passed"] and (missing := worktree_files.left_out(self.record.get("worktree_files"))):
                start = {**start, "not_there": missing}
            if was := self.record.get("prepared"):
                start = {**start, "not_there": f"`{was['cmd']}` did not run in the clean copy it was tried in"}
            baseline = {"cmd": cmd, **run_baseline(start, cmd, self.run_dir, self.timeout, self._as_agreed, name,
                                                   self.stop_file)}
            self.baselines[cmd] = baseline
            self.record.setdefault("check_baseline", baseline)
            self.record["check_baselines"] = list(self.baselines.values())
            self.record["check_baseline_seconds"] = round(sum(b["seconds"] for b in self.baselines.values()), 3)
            extra_seconds = baseline["seconds"]
            seen = baseline.get("check") or {}      # it runs the project's code too: what it did to ccx's files counts
            self._added(seen)
            if seen.get("own_files_changed"):
                own_files.spoil(check, seen["own_files_changed"])
                return check
        baseline = self.baselines[cmd]
        if self.sensitivity != "off":
            evidence = baseline
            # The older failure comparison accepts a passing baseline without Python import evidence.
            # Sensitivity must not call a pass from the modified source tree a clean-baseline pass.
            if baseline.get("status") == "Pass" and (not baseline.get("import_origins") or any(
                    Path(p).resolve().is_relative_to(Path(self.start["repo"]).resolve())
                    for p in baseline["import_origins"])):
                evidence = {"status": "Unknown"}
            check.update(sensitivity(check, evidence), sensitivity_seconds=extra_seconds)
            self.record["check_sensitivity"] = check["sensitivity"]
        # Sensitivity alone reports evidence; only the existing baseline mode changes failed-check policy.
        if check["passed"] or not self.on_fail:
            return check
        check["baseline_comparison"] = "Unknown"
        if baseline["status"] == "Pass":
            check["baseline_comparison"] = "baseline_passed"
        elif baseline["status"] == "Fail":
            before, after = baseline["check"].get("failed_cases"), check.get("failed_cases")
            if before is not None and after is not None:
                check["new_failures"] = sorted(set(after) - set(before))
                check["baseline_comparison"] = "new_failures" if check["new_failures"] else "baseline_only"
                if check["new_failures"]:
                    # The original output stays in tail/logs. Retry prompts receive only new case names.
                    check["retry_tail"] = "New failing cases:\n" + "\n".join(check["new_failures"])
                elif self.mark_attempt and self.record.get("attempts"):
                    self.record["attempts"][-1]["kind"] = BASELINE_FAILED
        return check


def log_fields(check: dict) -> dict:
    return {k: check[k] for k in ("stdout_path", "stderr_path", "stdout_truncated", "stderr_truncated",
                                "baseline_comparison", "new_failures", "sensitivity", "fixed_cases",
                                "sensitivity_seconds", "sensitivity_hint", "reached", "reached_why", "reached_beside", "reached_beside_why", "tests_beside",
                                "program_from_task_dir", "programs_passed_over", "none_ran", "unconfirmed", "weak", "note", "login_hint", "script_changed",
                                "own_files_changed", "own_files_longer") if k in check}
