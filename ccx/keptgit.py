"""Which git repository ccx's own git calls read. As a rule the one the folder is in; for a folder that is not in git, the
one in the hub where ccx keeps its copies (ccx/folders.py), as long as `kept` holds."""
from __future__ import annotations

import contextlib
import os
import subprocess
from collections.abc import Mapping
from contextvars import ContextVar
from pathlib import Path

from .osproc import git_exe

BIG_BYTES = 20 << 20         # files over this are named, never copied
# what git takes from a git command or a hook that ccx was started by: it is about another repository
_INHERITED = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY", "GIT_PREFIX",
              "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT")
_ENV: ContextVar[dict[str, str] | None] = ContextVar("ccx_kept_git", default=None)


class NoCopyLeft(ValueError):
    """The copy a run started from cannot be read."""


def active() -> bool:
    return bool(_ENV.get())


def env_of(env: Mapping[str, str]) -> dict[str, str]:
    """The environment of a git call: as it is, as a rule."""
    if not (its := _ENV.get()):
        return dict(env)
    return {**{k: v for k, v in env.items() if k not in _INHERITED or v != os.environ.get(k)}, **its}


def env_for(git_dir: Path, top: Path) -> dict[str, str]:
    """The person's own git settings are left out: a filter, line ends or ignored names of theirs would change what is
    copied."""
    none = str(git_dir / "no-config")
    return {"GIT_DIR": str(git_dir), "GIT_WORK_TREE": str(top), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": none,
            "XDG_CONFIG_HOME": none}


@contextlib.contextmanager
def reading(its: dict[str, str]):
    was = _ENV.set(its)
    try:
        yield
    finally:
        _ENV.reset(was)


def kept(snap: object, index: bool = True):
    """While this holds, ccx's git calls see the folder of `snap` (an undo.json) through the copy that run started from.
    Nothing changes for a run in a git project. `index`: they ask about the files on disk too. Raises NoCopyLeft."""
    store = snap.get("store") if isinstance(snap, dict) else None
    if not store:
        return contextlib.nullcontext()
    its = env_for(Path(store), Path(snap["repo"]))
    if index:
        _with_index(Path(store), its)
    return reading(its)


def _with_index(store: Path, its: dict[str, str]) -> None:
    """The index is removed when the run ends, and made again here. Without one git takes every file for deleted."""
    if not os.path.isdir(its["GIT_WORK_TREE"]):
        raise NoCopyLeft(f"nothing was changed: the folder {its['GIT_WORK_TREE']} is not there any more (文件夹不在了，没有撤)")
    if (store / "index").is_file():
        return
    git = git_exe(its["GIT_WORK_TREE"])          # before the try: a folder that waits for a person is no unreadable copy
    part = store / f"index-{os.getpid()}-{os.urandom(4).hex()}"
    try:
        with reading(its):
            env = {**env_of(os.environ), "GIT_INDEX_FILE": str(part)}
        for args in (["read-tree", "HEAD"], ["update-index", "-q", "--refresh"]):       # the second: read each file once
            r = subprocess.run([git, *args], cwd=its["GIT_WORK_TREE"], env=env, capture_output=True,
                               stdin=subprocess.DEVNULL)
            if args[0] == "read-tree" and r.returncode:
                raise OSError(" ".join(r.stderr.decode("utf-8", "replace").split())[-200:] or "git read-tree failed")
        os.replace(part, store / "index")
    except OSError as e:
        raise NoCopyLeft(f"nothing was changed: the copy of the folder from before this run cannot be read ({e}). It "
                         f"was kept in {store} (副本读不出来，没有撤，什么都没动)") from e
    finally:
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)
