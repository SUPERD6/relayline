"""Which git repository ccx's own git calls read. As a rule the one the folder is in; for a folder that is not in git, the
one in the hub where ccx keeps its copies (ccx/folders.py), as long as `kept` holds."""
from __future__ import annotations

import contextlib
import os
import subprocess
from contextvars import ContextVar
from pathlib import Path

from .osproc import exe_path

_ENV: ContextVar[dict[str, str] | None] = ContextVar("ccx_kept_git", default=None)


def env() -> dict[str, str]:
    """What a git call's environment gets on top; nothing as a rule."""
    return _ENV.get() or {}


def env_for(git_dir: Path, top: Path) -> dict[str, str]:
    """The person's own git settings are left out: a filter or line ends of theirs would change what is copied."""
    return {"GIT_DIR": str(git_dir), "GIT_WORK_TREE": str(top), "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": str(git_dir / "no-config")}


@contextlib.contextmanager
def reading(with_env: dict[str, str]):
    was = _ENV.set(with_env)
    try:
        yield
    finally:
        _ENV.reset(was)


def kept(snap: object):
    """While this holds, ccx's git calls see the folder of `snap` (an undo.json) through the copy that run started from.
    Nothing changes for a run in a git project."""
    store = snap.get("store") if isinstance(snap, dict) else None
    if not store:
        return contextlib.nullcontext()
    its = env_for(Path(store), Path(snap["repo"]))
    if Path(store, "HEAD").is_file() and not Path(store, "index").is_file():      # removed when the run ended
        with contextlib.suppress(OSError):           # git says itself what it misses, to the caller
            subprocess.run([exe_path("git"), "read-tree", "HEAD"], cwd=snap["repo"], env={**os.environ, **its},
                           capture_output=True, stdin=subprocess.DEVNULL)
    return reading(its)
