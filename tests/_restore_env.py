"""Restore a test's environment for Python and the processes it starts (#2182)."""
import os


def restore_env(saved):
    for name in os.environ.keys() - saved.keys():
        del os.environ[name]
    for name, value in saved.items():
        if os.environ.get(name) != value:
            os.environ[name] = value
        if os.name == "nt" and value == "":
            # Windows putenv(name, "") deletes the native variable, even though os.environ
            # keeps it. A patch.dict may already have done this before we see the same "".
            import ctypes
            if not ctypes.windll.kernel32.SetEnvironmentVariableW(name, ""):
                raise ctypes.WinError()
