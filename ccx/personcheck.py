"""PR 4 adds the Windows Hello verifier. Until then every person-check effect point
falls back to copy-only, including on supported Windows builds.
"""
import platform
import sys


def status(*, system: str | None = None, build: int | None = None) -> dict:
    if system is None:
        system = platform.system()
    if system != "Windows":
        return {"available": False, "why": "not_windows"}
    if build is None:
        build = sys.getwindowsversion().build
    return {"available": False, "why": "old_windows" if build < 22000 else "not_built"}


def verifier() -> None:
    return None
