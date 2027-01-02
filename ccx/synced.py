"""What `ccx sync --apply`, `ccx skills install` and `ccx skills antigravity` put into the tools and the hub, so that `ccx uninstall` takes back that and nothing else (#2109).

<hub>/ccx/sync-made.json: {"links": {link: what it pointed at}, "folders": {a folder made for such a link: "1"},
"mcp": {"claude"|"codex": {name: fingerprint}}, "parts": {fingerprint of a block, a hook or a server of `ccx mcp add`
that ccx wrote into a tool's file: "1"}}. A server's settings are kept as a fingerprint only, they may hold a token.
Something that looks different now is the person's."""
from __future__ import annotations

import contextlib
import glob
import hashlib
import json
import os
import re
import shutil
import sys
import time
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
            **{k: got[k] if isinstance(got.get(k), dict) else {} for k in ("folders", "parts")}}, why


def note(p: Paths, *where: str, value: str | None) -> None:
    """Note one thing made (`value`), or that it is gone again (None). A file that cannot be read stays as it is. The
    sync goes on without the note: `ccx uninstall` then names the thing and leaves it."""
    _note(p, {where: value}, f"{where[-1]} is")


def _note(p: Paths, things: dict[tuple, str | None], what: str) -> None:
    try:
        with hold(p.state / "sync-made.lock", 10, "the note of what a sync made"):
            got, why = record(p)
            if why:
                raise OSError(why)
            for where, value in things.items():
                at = got
                for key in where[:-1]:
                    at = at.setdefault(key, {})
                if value is None:
                    at.pop(where[-1], None)
                else:
                    at[where[-1]] = value
            atomic_json(p.state / NAME, got)
    except (OSError, Busy) as e:
        print(f"ccx: {what} not noted in {p.state / NAME}: {e}", file=sys.stderr)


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
        if b"\r\n" in now and b"\n" in was and b"\r\n" not in was:
            continue                                  # the person's since: ccx keeps line ends, and a tool writes the short ones
        if _says(path, was) == _says(path, now):
            return was
    return None


def copies(path: Path) -> list[Path]:
    """The day's copies ccx left beside a file of an AI tool, by exactly the name it gives them."""
    return [x for x in sorted(path.parent.glob(glob.escape(path.name) + ".ccx-backup-*"))
            if re.fullmatch(r"[0-9]{8}(-[0-9]{6})?", x.name[len(path.name) + len(".ccx-backup-"):]) and x.is_file() and not x.is_symlink()]


def note_parts(p: Paths, *parts) -> None:
    """Note what ccx writes into the tools' files word for word now, before it does: in an old copy, only that is ccx's own."""
    known = record(p)[0]["parts"]
    if new := {("parts", m): "1" for m in map(mark, parts) if m not in known}:
        _note(p, new, "what ccx writes into the files of your AI tools (an uninstall then leaves the old copies of them) is")


def keep(path: Path, was: bytes) -> Path | None:
    """Make a copy of `path`, which holds `was`, unless the day's copy is the same: -> the one made."""
    at, now = path.with_name(path.name + ".ccx-backup-" + time.strftime("%Y%m%d")), time.time()
    while os.path.lexists(at):
        with contextlib.suppress(OSError):                     # one that cannot be read is another one
            if at.read_bytes() == was:
                return None
        at, now = path.with_name(path.name + time.strftime(".ccx-backup-%Y%m%d-%H%M%S", time.localtime(now))), now + 1
    try:
        shutil.copy2(path, at)
    except OSError:
        with contextlib.suppress(OSError):                     # half of one: a full disk
            at.unlink()
        raise
    return at


def spare(path: Path, without: Callable[[bytes], bytes], made: dict) -> tuple[list[Path], bool]:
    """After ccx's parts were taken out of `path`: (the copies with nothing in them but ccx's own parts and what the file says
    still, whether the file is empty, with no copy of one from before ccx). `without(raw)`: `raw` but for the parts ccx noted;
    `made`: its notes (record)."""
    now, there = path.read_bytes(), copies(path)
    left = {}
    for x in there:
        with contextlib.suppress(OSError):                     # one that cannot be read stays
            left[x] = (raw := x.read_bytes()), without(raw)
    gone = [x for x, (raw, rest) in left.items() if raw == now or _holds(path, now, rest, made)]
    from_before = len(gone) < len(there) or any(_says(path, rest) == _says(path, raw) for raw, rest in left.values())
    return gone, not path.is_symlink() and _says(path, now) in ("", "{}") and not from_before


def _holds(path: Path, now: bytes, was: bytes, made: dict) -> bool:
    """Is all that `was` says, but for servers ccx added, in `now` still? Every line, in its order; in JSON and TOML every value
    in its place, and every line of TOML that may have a comment."""
    new, old = (x.decode("utf-8", "surrogateescape").replace("\r\n", "\n") for x in (now, was))
    if path.suffix == ".json":
        try:
            return _within(_hooked(as_data(old or "{}")), _hooked(as_data(new or "{}")))
        except ValueError:
            return False
    if path.suffix == ".toml":
        try:
            values = _hooked(tomllib.loads(old))
            if isinstance(servers := values.get("mcp_servers"), dict):
                own = [n for n, x in servers.items()
                       if mark(["mcp", x]) in made["parts"] or any(tool.get(n) == mark(x) for tool in made["mcp"].values())]
                values["mcp_servers"] = {n: x for n, x in servers.items() if n not in own}
                if own and not values["mcp_servers"]:
                    del values["mcp_servers"]
            if not _within(values, _hooked(tomllib.loads(new))):
                return False
        except ValueError:
            return False
    lines = iter([x.rstrip() for x in new.split("\n")])
    return all(x.rstrip() in lines for x in old.split("\n") if x.strip() and (path.suffix != ".toml" or "#" in x))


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
