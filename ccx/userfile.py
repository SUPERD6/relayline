"""A file the person named on the command line: read as text whatever editor wrote it, and one sentence when there is no such
file."""
from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path


def read_user_text(path, option="", or_text=False) -> str:
    """Text from a file the person wrote by hand. Only a BOM at the very start is dropped (Windows PowerShell 5.1
    adds one with `Set-Content -Encoding utf8` and `Out-File -Encoding utf8`); everything else is read as before.
    `option` and `or_text`: see user_file."""
    with user_file(path, option, or_text):
        return Path(path).read_text(encoding="utf-8-sig")


@contextmanager
def user_file(path, option="", or_text=False):
    """While a file the person named with `option` is read: when it is no file, one sentence. The usual slip is text
    where the path belongs, as in `ccx run --brief "do it"` (argparse takes --brief for --brief-file).
    `or_text`: the command also takes the text itself, without the option."""
    try:
        yield
    except OSError as e:                        # not found, or no file name at all: too long, a character Windows refuses
        folder = os.path.isdir(path)            # reading one is a PermissionError on Windows
        if isinstance(e, PermissionError) and not folder:
            raise                               # it is there: cli.main has its own words for that
        name = " ".join(str(path).split())
        name = name if len(name) <= 60 else name[:60] + "..."
        why = "it is a folder" if folder else e.strerror or type(e).__name__
        raise ValueError(f"cannot read a file named {name!r} ({why}). {option or 'This option'} takes the path of a file, "
                         "not the text itself" + (f"; to give the text, write it in quotes without {option}" if or_text else "")
                         ) from e
