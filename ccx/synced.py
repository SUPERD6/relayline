"""What `ccx sync --apply` and `ccx skills install` put into the tools and the hub, so that `ccx uninstall` takes back that and nothing else (#2109).

<hub>/ccx/sync-made.json: {"links": {link: what it pointed at}, "mcp": {"claude"|"codex": {name: fingerprint}}}. A server's
settings are kept as a fingerprint only, they may hold a token. Something that looks different now is the person's."""
from __future__ import annotations

import glob
import hashlib
import json
import sys
from pathlib import Path

from .config import Paths
from .jsonfile import atomic_json, read_json
from .oslock import Busy, hold

NAME = "sync-made.json"


def record(p: Paths) -> tuple[dict, str]:
    """(what is noted, "") | ({}, why the file cannot be read)."""
    got, why = read_json(p.state / NAME)
    got = got or {}
    mcp = got.get("mcp") if isinstance(got.get("mcp"), dict) else {}
    return {"links": got["links"] if isinstance(got.get("links"), dict) else {},
            "mcp": {t: v for t, v in mcp.items() if isinstance(v, dict)}}, why


def note(p: Paths, *where: str, value: str | None) -> None:
    """Note one thing made (`value`), or that it is gone again (None). A file that cannot be read stays as it is. The
    sync goes on without the note: `ccx uninstall` then names the thing and leaves it."""
    try:
        with hold(p.state / "sync-made.lock", 10, "the note of what a sync made"):
            got, why = record(p)
            if why:
                raise OSError(why)
            at = got
            for key in where[:-1]:
                at = at.setdefault(key, {})
            if value is None:
                at.pop(where[-1], None)
            else:
                at[where[-1]] = value
            atomic_json(p.state / NAME, got)
    except (OSError, Busy) as e:
        print(f"ccx: {where[-1]} is not noted in {p.state / NAME}: {e}", file=sys.stderr)


def mark(server) -> str:
    return hashlib.sha256(json.dumps(server, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]


def before(path: Path) -> bytes | None:
    """The bytes `path` had before ccx wrote to it, when all it says now is what they said: from one of the day's copies
    `ccx sync` leaves beside it. None when nothing says the same, or it has those bytes already."""
    now = path.read_bytes()
    for copy in sorted(path.parent.glob(glob.escape(path.name) + ".ccx-backup-*"), reverse=True):
        was = copy.read_bytes()
        if was == now:
            return None
        if _says(path, was) == _says(path, now):
            return was
    return None


def _says(path: Path, raw: bytes):
    text = raw.decode("utf-8", "surrogateescape").replace("\r\n", "\n").strip()
    if path.suffix == ".json":
        try:
            said = json.loads(text or "{}")
            if isinstance(said, dict) and isinstance(hooks := said.get("hooks"), dict):       # an empty list of hooks, or none of them, says nothing
                hooks = {k: v for k, v in hooks.items() if v != []}
                said = {**{k: v for k, v in said.items() if k != "hooks"}, **({"hooks": hooks} if hooks else {})}
            return json.dumps(said, sort_keys=True)
        except ValueError:
            pass
    return text
