"""The person's own PRIVATE GitHub repository, through the `gh` CLI: shared by the board's fallback (ccx/board.py),
the task intake (ccx/intake.py) and `ccx report --publish` (ccx/publish.py). Every write goes only to a repository that
`gh repo view` says is PRIVATE."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from .runners import git_exe


def gh(args: list[str], timeout: int = 30, body: str | None = None) -> subprocess.CompletedProcess:
    """`body`: what `--body-file -` in `args` reads. Never an argument: a gh behind a .cmd shim would not get it whole."""
    from .agents import bin_argv
    from .semantic_cli import launch_argv
    given = {"stdin": subprocess.DEVNULL} if body is None else {"input": body.encode("utf-8")}     # bytes: line breaks as they are
    r = subprocess.run(launch_argv([*bin_argv("gh"), *args]), capture_output=True, timeout=timeout, **given)
    out, err = (x.decode("utf-8", "replace").replace("\r\n", "\n") for x in (r.stdout, r.stderr))
    return subprocess.CompletedProcess(r.args, r.returncode, out, err)


def failed(what: str, r: subprocess.CompletedProcess) -> RuntimeError:
    return RuntimeError(f"{what} failed: {(r.stderr or r.stdout).strip()[-300:]}")


def own_remotes(root: Path) -> set[str]:
    """owner/repo of every remote of the project itself: a private channel must never go there."""
    try:
        r = subprocess.run([git_exe(root), "remote", "-v"], cwd=root, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", stdin=subprocess.DEVNULL, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return set()
    out = set()
    for m in re.finditer(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?\s", r.stdout + "\n"):
        out.add(m.group(1).lower())
    return out


def check_private(repo: str, setting: str, what: str, root: Path | None = None, at: str = "") -> None:
    """ValueError unless `repo` is owner/repo, not one of `root`'s own remotes, and PRIVATE on GitHub: on the site `at`
    (`github.com/`), else on the one `gh` asks by itself."""
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo or ""):
        raise ValueError(f"{setting} must be owner/repo, got {repo!r}")
    if root is not None and repo.lower() in own_remotes(root):
        raise ValueError(f"{repo} is this project's own repository; {what} goes to a separate private one")
    r = gh(["repo", "view", at + repo, "--json", "visibility", "-q", ".visibility"])
    if r.returncode != 0:
        raise failed(f"gh repo view {repo}", r)
    if r.stdout.strip().upper() != "PRIVATE":
        raise ValueError(f"{repo} is {r.stdout.strip() or 'not private'}; {what} only uses a PRIVATE repository")


def login() -> str:
    """The GitHub account gh is signed in as (`gh api user`)."""
    r = gh(["api", "user", "-q", ".login"])
    if r.returncode != 0 or not r.stdout.strip():
        raise failed("gh api user", r)
    return r.stdout.strip()


def comment(repo: str, number: int, body: str) -> None:
    r = gh(["issue", "comment", str(number), "-R", repo, "--body-file", "-"], body=body)
    if r.returncode != 0:
        raise failed("gh issue comment", r)
