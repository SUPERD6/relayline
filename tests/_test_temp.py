"""Keep scratch projects out of an enclosing checkout or ccx project (#2172)."""
import os
import tempfile
from pathlib import Path


def in_project(folder):
    # Git's discovery ceiling alone cannot stop project.find_root's own walk up to context.md.
    root = Path(folder).resolve()
    return any((d / ".git").exists() or (d / ".ccx" / "context.md").exists() or (d / ".ccx" / "queue").is_dir()
               for d in (root, *root.parents))


def isolate_temp():
    if not in_project(tempfile.gettempdir()):
        return
    # Try the platform default without a temp override. Python caches the answer, child processes do not.
    keys = ("TMPDIR", "TEMP", "TMP")
    for key in keys:
        os.environ.pop(key, None)
    tempfile.tempdir = None
    folder = tempfile.gettempdir()
    if in_project(folder):
        raise RuntimeError(f"Test temp folder {folder} is inside a project. Set TMPDIR outside any checkout or ccx project.")
    os.environ.update(dict.fromkeys(keys, folder))
