"""What `ccx sync --apply` and `ccx skills install` put into the tools and the hub, so that `ccx uninstall` takes back that and nothing else (#2109).

<hub>/ccx/sync-made.json: {"links": {link: what it pointed at}, "mcp": {"claude"|"codex": {name: fingerprint}},
"parts": {fingerprint of a block or a hook ccx wrote into a tool's file: "1"}}. A server's settings are kept as a fingerprint only, they
may hold a token. Something that looks different now is the person's."""
from __future__ import annotations

import glob
import hashlib
import json
import re
import sys
import tomllib
from collections.abc import Callable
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
            "mcp": {t: v for t, v in mcp.items() if isinstance(v, dict)},
            "parts": got["parts"] if isinstance(got.get("parts"), dict) else {}}, why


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


def copies(path: Path) -> list[Path]:
    """The day's copies ccx left beside a file of an AI tool, by exactly the name it gives them."""
    return [x for x in sorted(path.parent.glob(glob.escape(path.name) + ".ccx-backup-*"))
            if re.fullmatch(r"[0-9]{8}", x.name[len(path.name) + len(".ccx-backup-"):]) and x.is_file() and not x.is_symlink()]


def note_parts(p: Paths, *parts) -> None:
    """Note what ccx writes into the tools' files word for word now, before it does: in an old copy, only that is ccx's own."""
    for m in dict.fromkeys(map(mark, parts)):
        if m not in record(p)[0]["parts"]:
            note(p, "parts", m, value="1")


def spare(path: Path, without: Callable[[bytes], bytes]) -> tuple[list[Path], bool]:
    """After ccx's parts were taken out of `path`: (the copies with nothing in them but ccx's own parts and what the file says
    still, whether the file is empty, with no copy of one from before ccx). `without(raw)`: `raw` but for the parts ccx noted."""
    now, there = path.read_bytes(), copies(path)
    left = {x: (raw, without(raw)) for x in there for raw in [x.read_bytes()]}
    gone = [x for x, (_raw, rest) in left.items() if _holds(path, now, rest)]
    from_before = len(gone) < len(left) or any(_says(path, rest) == _says(path, raw) for raw, rest in left.values())
    return gone, not path.is_symlink() and _says(path, now) in ("", "{}") and not from_before


def _holds(path: Path, now: bytes, was: bytes) -> bool:
    """Is all that `was` says in `now` still? Every line, in its order, comments too; in JSON and TOML every value in its place."""
    if path.suffix in (".json", ".toml"):
        try:
            read = as_data if path.suffix == ".json" else tomllib.loads
            new, old = (_hooked(read(x.decode("utf-8").replace("\r\n", "\n") or ("{}" if path.suffix == ".json" else ""))) for x in (now, was))
        except ValueError:
            return False
        if not _within(old, new) or path.suffix == ".json":
            return _within(old, new)
    lines = iter([x.rstrip() for x in now.decode("utf-8", "surrogateescape").splitlines()])
    return all(x.rstrip() in lines for x in was.decode("utf-8", "surrogateescape").splitlines() if x.strip())


def as_data(text: str):
    """JSON, or ValueError: also where a name is there twice, for only one of the two would be seen."""
    def once(pairs):
        if len(data := dict(pairs)) < len(pairs):
            raise ValueError("a name is there twice")
        return data
    return json.loads(text, object_pairs_hook=once)


def _within(old, new) -> bool:
    if isinstance(old, dict) and isinstance(new, dict):
        return all(k in new and _within(v, new[k]) for k, v in old.items())
    if isinstance(old, list) and isinstance(new, list):
        rest = iter(new)
        return all(any(_within(x, y) and _within(y, x) for y in rest) for x in old)
    return type(old) is type(new) and old == new


def _hooked(data):
    """Without the events of `hooks` that hold nothing: an empty one goes with ccx's own last hook."""
    if isinstance(data, dict) and isinstance(hooks := data.get("hooks"), dict):
        left = {event: groups for event, groups in hooks.items() if groups != []}
        return {**{k: v for k, v in data.items() if k != "hooks"}, **({"hooks": left} if left else {})}
    return data


def _says(path: Path, raw: bytes):
    text = raw.decode("utf-8", "surrogateescape").replace("\r\n", "\n").strip()
    if path.suffix == ".json":
        try:
            return json.dumps(_hooked(json.loads(text or "{}")), sort_keys=True)
        except ValueError:
            return text
    return text
