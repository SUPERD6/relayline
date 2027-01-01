"""Small answers that never raise, for what may be damaged or gone: a record's field, a file's time. Standard library only and
nothing of ccx, so that every module can use them."""
from __future__ import annotations

import json
import os
from pathlib import Path


def as_dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def as_list(value) -> list:
    return value if isinstance(value, list) else []


def as_number(value) -> float:
    return value if isinstance(value, (int, float)) else 0


def dict_in(path: Path) -> dict:
    """What the JSON file holds; nothing when it is gone, damaged or holds something else."""
    try:
        return as_dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}


def mtime(path: Path) -> float | None:
    """When the file was last written; None when it cannot be asked."""
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def delete(path: Path) -> None:
    """Delete the file, if it can be."""
    try:
        path.unlink()
    except OSError:
        pass


def one_path(path: Path | str) -> str:
    """The same text for every way to write one file or folder."""
    return os.path.normcase(os.path.realpath(path))
