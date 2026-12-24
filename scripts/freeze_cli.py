"""Add what a release brings to the list of commands and options that may not go quietly.

    python scripts/freeze_cli.py            # say what is new since the last time
    python scripts/freeze_cli.py --apply    # add it to tests/data/cli_surface.json

Run it when releasing, after the version is raised (tests/test_cli_surface.py fails until then): until a command or
option is out, it may still change its name. Nothing on the list is changed or taken off here. A removed command stays on
it too: tests/data/cli_deprecated.toml says when that was agreed.
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIST = ROOT / "tests" / "data" / "cli_surface.json"
GOING = ROOT / "tests" / "data" / "cli_deprecated.toml"


def added(frozen: dict, now: dict, skip: list[str]) -> tuple[dict, list[str]]:
    """The list with what it lacks, and the names of that. `now` as tests/test_cli_surface.py's `_surface` gives it."""
    out, new = dict(frozen), []
    for path, v in now.items():
        old = out.get(path)
        if old is None:
            if path not in skip:
                new.append(path)
                out[path] = {"options": sorted(v["options"]), "positionals": v["positionals"],
                             "actions": dict(sorted(v["actions"].items()))}
            continue
        fresh = [o for o in sorted(v["options"]) if o not in old["options"] and f"{path} {o}".strip() not in skip]
        if fresh or len(v["positionals"]) > len(old["positionals"]):
            new += [f"{path} {o}".strip() for o in [*fresh, *v["positionals"][len(old["positionals"]):]]]
            out[path] = {"options": sorted([*old["options"], *fresh]),
                         "positionals": [*old["positionals"], *v["positionals"][len(old["positionals"]):]],
                         "actions": dict(sorted((old["actions"] | {o: v["actions"][o] for o in fresh}).items()))}
    return dict(sorted(out.items())), new


def text(surface: dict) -> str:
    return "{\n" + ",\n".join(f"{json.dumps(k)}: {json.dumps(v)}" for k, v in surface.items()) + "\n}\n"


def stamped(going: str, version: str) -> str:
    return re.sub(r'^frozen_for = ".*"$', f'frozen_for = "{version}"', going, flags=re.M)


def main(argv: list[str]) -> int:
    sys.path.insert(0, str(ROOT))
    spec = importlib.util.spec_from_file_location("test_cli_surface", ROOT / "tests" / "test_cli_surface.py")
    t = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(t)
    out, new = added(t.FROZEN, t._surface(), t.EARLIER)
    print("\n".join(new) or "nothing new")
    if "--apply" in argv:
        LIST.write_text(text(out), encoding="utf-8", newline="\n")
        GOING.write_text(stamped(GOING.read_text(encoding="utf-8"), t.ccx.__version__), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
