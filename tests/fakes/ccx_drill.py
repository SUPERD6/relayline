"""Test-only ccx entry point for the recovery drills: `ccx`, dying like a killed process at a chosen point.

CCX_DRILL_DIE = "module:function:before|after": the first call of that function ends this process with os._exit, so
no `finally`, atexit hook or except clause runs, as after `taskkill /F` or `kill -9`. "after": the call is made first.
A sub-agent already started keeps running, as it would. Only this process reads the variable: it is taken out of the
environment before ccx starts anything.

CCX_DRILL_HOLD = "module:function|gate": the first call of that function writes `<gate>.held` and waits for the file
<gate> before it goes on, so a test can act while this ccx is exactly there."""
import importlib
import os
import runpy
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DIED = 9      # the exit code, so a test can tell the planned death from any other failure


def _hold(spec: str) -> None:
    point, gate = spec.split("|", 1)
    module, name = point.split(":")
    mod = importlib.import_module(module)
    real = getattr(mod, name)
    held = []

    def hold(*args, **kwargs):
        if not held:
            held.append(True)
            open(gate + ".held", "w").close()
            end = time.monotonic() + 30          # a test that fails must not leave this process behind
            while not os.path.exists(gate) and time.monotonic() < end:
                time.sleep(0.02)
        return real(*args, **kwargs)

    setattr(mod, name, hold)


def _arm(point: str) -> None:
    module, name, when = point.split(":")
    mod = importlib.import_module(module)
    real = getattr(mod, name)

    def die(*args, **kwargs):
        if when == "after":
            real(*args, **kwargs)
        sys.stdout.flush()
        os._exit(DIED)

    setattr(mod, name, die)


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    import ccx  # noqa: F401 — the normal Windows window-hiding policy first, as `python ccx.py` applies it

    die_at, hold_at = os.environ.pop("CCX_DRILL_DIE", ""), os.environ.pop("CCX_DRILL_HOLD", "")
    if die_at:
        _arm(die_at)
    if hold_at:
        _hold(hold_at)
    runpy.run_path(str(ROOT / "ccx.py"), run_name="__main__")
