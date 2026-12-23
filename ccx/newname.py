"""Give a file a name on macOS and Linux only when nothing has that name yet: a plain rename there replaces what is at
the new name without a word. (On Windows `os.rename` refuses by itself.)"""
from __future__ import annotations

import errno
import os
import sys
from pathlib import Path


def rename_new(src: Path, dst: Path) -> None:
    """One atomic move. FileExistsError when dst is there; ENOSYS, EINVAL or the like where the system cannot do it."""
    old, new = os.fsencode(src), os.fsencode(dst)
    try:
        import ctypes

        if sys.platform == "linux":
            # AT_FDCWD for both paths, RENAME_NOREPLACE
            rc = ctypes.CDLL(None, use_errno=True).renameat2(-100, old, -100, new, 1)
        elif sys.platform == "darwin":
            rc = ctypes.CDLL(None, use_errno=True).renamex_np(old, new, 4)  # RENAME_EXCL
        else:
            raise OSError(errno.ENOSYS, "exclusive rename unavailable")
    except (ImportError, AttributeError) as e:
        raise OSError(errno.ENOSYS, "exclusive rename unavailable") from e
    if rc != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(dst))
