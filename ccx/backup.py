"""ccx's own data in one pack before another version of ccx writes to it, and the way back (docs/backup.md).

pip replaces ccx without asking it, so the pack is made by the first command of the new version, before that command
does anything. A pack is a plain ccx pack (ccx/packs.py) in `<hub>/ccx/backups/`; nothing in there is ever removed by
ccx. The same pack carries the data to another computer."""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path

from . import __version__, gitpaths, oslock
from .config import Paths, load_config
from .jsonfile import atomic_json
from .logfile import log_lines, read_log_text, write_log_text

KIND = "ccx-data"
# below <hub>/ccx: what a person set, decided or would miss. Runs, queues at work, locks, readings and caches are not
# here (tests/test_backup.py has the other list: a new name must be put in one of the two). Nor is what a person said yes
# to: an old pack must not bring back a yes that was taken back, and another computer is another yes
FILES = ("ledger.jsonl", "settings.toml", "tiers.toml", "layout.toml", "version.json", "ability.json",
         "ability-overrides.toml", "models.json", "intake.json", "improvements.jsonl", "archived.jsonl",
         "trials.jsonl", "mem-suggestions.json", "cursors.json", "routing-state.json", "split-state.json")
FOLDERS = ("ways", "ab", "proposals", "daily")
BIG = 20 << 20                  # one file, and all skills together: the command that packs is waited for
AGAIN_S = 3600.0                # a pack that failed is tried again then, not at every command
# `SOME_TOKEN = "value"`, not the name of a variable that has it ("$TOKEN", "MY_TOKEN")
_NAMED_KEY = re.compile(r"""(?:key|token|secret|passw(?:or)?d|credential|authorization)[\w-]*["']?\s*[:=]\s*"""
                        r"""["'](?!\$|(?-i:[A-Z][A-Z0-9_]*)["'])[^"'\s]{8,}""", re.I)


def _state(p: Paths) -> Path:
    return p.state / "backup.json"


def _had(p: Paths) -> dict:
    """{"seen": [versions], "last", "pack", "left_out", "failed"}; damaged: as if nothing was noted, so one pack more."""
    try:
        got = json.loads(_state(p).read_text(encoding="utf-8"))
        return got if isinstance(got, dict) and isinstance(got.get("seen", []), list) else {}
    except (FileNotFoundError, ValueError):
        return {}


def folder(p: Paths) -> Path:
    return p.state / "backups"


def this_version() -> str:
    """The installed ccx: its number and, put there by pip, when: `main` has one number for weeks. A checkout is its
    number alone, or every pull of somebody working on ccx would make a pack."""
    root = Path(__file__).resolve().parents[1]
    try:
        info = root / f"relayline-{__version__}.dist-info"
        return f"{__version__}+{int(info.stat().st_mtime)}"
    except OSError:
        return __version__


def before_upgrade(p: Paths) -> str | None:
    """Called before any command does its work. What to tell the person, or None. Never raises: a pack that cannot be
    made stops nobody, as long as the format of the data stays (install._migrate_hub makes its own before it changes)."""
    now = this_version()
    try:
        if not p.state.is_dir() or now in (had := _had(p)).get("seen", ()) or os.environ.get("CCX_DEPTH", "0") != "0":
            return None
        if (failed := had.get("failed")) and failed.get("version") == now and 0 <= time.time() - failed["at"] < AGAIN_S:
            return None
        if (load_config(p).get("backup") or {}).get("before_upgrade") is not True:
            return None
    except (OSError, ValueError, TypeError, KeyError):
        return None                                     # a damaged setting is said by the command itself
    try:
        fresh(p)
    except Exception as e:  # noqa: BLE001
        return f"ccx could not back up its data before this version's first use, and goes on: {e}"
    return None


def _used(p: Paths) -> bool:
    """A hub somebody worked with, not one that was only just created."""
    return p.ledger.exists() or (p.memory / "journal.jsonl").exists()


def fresh(p: Paths) -> str | None:
    """The pack from before this version's first use, made now if there is none; None: there was nothing to pack."""
    now = this_version()
    with oslock.hold(p.state / "backup.lock", 60.0, "the backup of ccx's data"):
        had = _had(p)
        if now in had.get("seen", ()):
            return had.get("pack")
        try:
            made = make(p, "upgrade", since=had.get("last"), to=now) if _used(p) else None
        except Exception as e:
            _note(p, {**had, "failed": {"version": now, "at": time.time(), "why": str(e)[:300]}})
            raise
        had.pop("failed", None)
        _note(p, {**had, "seen": [*had.get("seen", ()), now], "last": now, "pack": made and made["pack"],
                  "left_out": made["about"]["left_out"] if made else []})
        return made and made["pack"]


def _note(p: Paths, state: dict) -> None:
    try:
        atomic_json(_state(p), state)
    except OSError:
        pass                                            # tried again at the next command


def _names(p: Paths) -> tuple[list[str], list[dict]]:
    """(names below the hub that go into a pack, [{name, why}] of what does not)."""
    from . import packs                                 # here and below: every command imports this module
    out: list[dict] = []
    found = [p.state / x for x in FILES] + [p.mcp_registry]
    if not p.snapshot_external:                         # else it is the person's own file, not ccx's
        found.append(p.memory_index)
    for top in (*(p.state / x for x in FOLDERS), p.memory):
        found += _below(p, top, out)
    skills = _below(p, p.skills, out)
    if sum(_size(f) for f in skills) > BIG:
        out.append({"name": _name(p, p.skills), "why": "big"})
    else:
        found += skills
    names = {}
    for f in dict.fromkeys(found):
        name = _name(p, f)
        if not os.path.lexists(f):
            continue
        why = ("link" if gitpaths.is_link_or_reparse(f) else "outside" if not packs.packable(name) or not f.is_file()
               else "big" if f.name != "ledger.jsonl" and _size(f) > BIG else "key" if _has_key(f) else None)
        if why:
            out.append({"name": name, "why": why})
        else:
            names.setdefault(name.casefold(), name)
    return sorted(names.values()), out


def _name(p: Paths, f: Path) -> str:
    return Path(os.path.relpath(f, p.hub)).as_posix()


def _size(f: Path) -> int:
    try:
        return f.stat().st_size
    except OSError:
        return 0


def _below(p: Paths, top: Path, out: list[dict]) -> list[Path]:
    """The files under `top`; a folder that is a link, as ccx's own skills are, only by name."""
    if gitpaths.is_link_or_reparse(top):
        out.append({"name": _name(p, top), "why": "link"})
        return []
    found = []
    for at, folders, names in os.walk(top):
        for d in list(folders):
            if gitpaths.is_link_or_reparse(Path(at, d)):
                out.append({"name": _name(p, Path(at, d)), "why": "link"})
                folders.remove(d)
            elif d in (".git", "__pycache__", "node_modules"):
                folders.remove(d)
        found += [Path(at, n) for n in names if not n.endswith((".tmp", ".lock"))]
    return found


def _has_key(f: Path) -> bool:
    """Something in it looks like a key or a password. A note or a row is told by the look of the key alone, a settings
    file also by the name before it."""
    from .transcript import KEYS
    try:
        text = f.read_bytes().decode("utf-8", "replace")
    except OSError:
        return False                                    # `pack` says why it cannot be read
    return bool(KEYS.search(text) or f.suffix in (".toml", ".json") and _NAMED_KEY.search(text))


def make(p: Paths, why: str, **about) -> dict | None:
    """One pack of ccx's data now. None: there is nothing yet. Raises when it could not be made whole."""
    from . import packs
    names, out = _names(p)
    if not names:
        return None
    into = folder(p)
    into.mkdir(parents=True, exist_ok=True)
    if not (ignore := into / ".gitignore").exists():
        ignore.write_text("*\n", encoding="utf-8")      # a hub kept in git does not carry its backups along
    packs.sweep(into)
    return packs.pack(p.hub, names, into / f"ccx-{time.strftime('%Y%m%d-%H%M%S')}-{why}.zip",
                      about={"kind": KIND, "why": why, "ccx": __version__, "left_out": out, **about})


def allowed(name: str) -> bool:
    """May a pack put this file into a hub? Of ccx's own folder only what `make` takes from it."""
    from . import packs
    top, _, rest = name.partition("/")
    return packs.packable(name) and (top.casefold() != "ccx" or rest in FILES or rest.partition("/")[0] in FOLDERS)


def look(path: Path) -> dict:
    """A pack of ccx's data, read whole and compared. ValueError: it is something else, or holds what does not belong."""
    from . import packs
    made = packs.check(path)
    if (made.get("about") or {}).get("kind") != KIND:
        raise ValueError(f"{path.name} is a pack of ccx, but not of its data")
    if bad := [r["name"] for r in made["files"] if not allowed(r["name"])]:
        raise ValueError(f"{path.name} holds files that do not belong into ccx's data: {', '.join(bad[:5])}")
    return made


def at_work(p: Paths) -> list[str]:
    """The runs at work: what they write would be lost with the data they write it to."""
    from . import ledger
    out = []
    for d in p.runs.iterdir() if p.runs.is_dir() else ():
        try:
            if ledger.load_run(p, d.name).get("state") == "running":
                out.append(d.name)
        except (OSError, ValueError):
            continue
    return sorted(out)


def restore(p: Paths, path: Path) -> dict:
    """Put each file of a pack in the place of the one that is there; a file the pack does not have stays. All that is
    there goes into a pack of its own first, and what is replaced aside, never away; rows the ledger got since come back
    into it. When it cannot, it raises, and everything is as it was."""
    from . import packs
    made = look(path)
    if busy := at_work(p):
        raise RuntimeError(f"work is running ({', '.join(busy[:3])}): wait for it or `ccx stop --all`, then try again")
    p.state.mkdir(parents=True, exist_ok=True)
    with oslock.hold(p.state / "backup.lock", 60.0, "the backup of ccx's data"), \
            oslock.hold(p.state / "ledger.lock", 10.0, "the ledger"):
        before = make(p, "before-restore")
        stamp = time.strftime("%Y%m%d-%H%M%S")
        aside, comes = folder(p) / f"replaced-{stamp}", folder(p) / f"incoming-{stamp}"
        try:
            got = packs.restore(path, comes)
            if got["kept"]:
                raise OSError("; ".join(f"{k['name']}: {k.get('error') or k['why']}" for k in got["kept"][:3]))
            rows = _later_rows(p.ledger, comes / "ccx" / "ledger.jsonl")
            old = [n for n in got["restored"] if os.path.lexists(p.hub / n)]
            notes = [n for n in old if n.startswith("memory/") and (p.hub / n).read_bytes() != (comes / n).read_bytes()]
            _swap(p.hub, [(n, p.hub, aside) for n in old] + [(n, comes, p.hub) for n in got["restored"]])
        finally:
            shutil.rmtree(comes, ignore_errors=True)            # copies out of the pack; what was there is in `aside`
    return {"restored": len(got["restored"]), "from": str(path), "made_at": made["made_at"], "ledger_rows_kept": rows,
            "before": before and before["pack"], "aside": str(aside) if old else None,
            "notes_changed": notes,
            "fill_in": made["about"].get("left_out") or []}


def _swap(hub: Path, moves: list[tuple[str, Path, Path]]) -> None:
    """Every move (name, from, to), or none."""
    done = []
    try:
        for n, at, to in moves:
            if not gitpaths.path_stays_inside(hub / n, hub):
                raise OSError(f"{n} is a link, or in a folder that is one")
            (to / n).parent.mkdir(parents=True, exist_ok=True)
            os.rename(at / n, to / n)
            done.append((n, at, to))
    except BaseException:
        for n, at, to in reversed(done):
            os.replace(to / n, at / n)
        raise


def _later_rows(now: Path, comes: Path) -> int:
    """Put the rows only the ledger of `now` has into the one that takes its place: what was spent stays counted."""
    if not now.exists() or not comes.exists():
        return 0
    was = log_lines(read_log_text(comes))
    have = set(was)
    more = [x for x in log_lines(read_log_text(now)) if x.strip() and x not in have]
    if more:
        write_log_text(comes, "\n".join([*was, *more]) + "\n")
    return len(more)


def status(p: Paths) -> tuple[str, str] | None:
    """The row of `ccx doctor`, or None: no backup yet and none was due."""
    had = _had(p)
    found = sorted(folder(p).glob("ccx-*.zip")) if folder(p).is_dir() else []
    if failed := had.get("failed"):
        return "WARN", f"the backup before {failed['version']} could not be made: {failed['why']}"
    if not found:
        return None
    size = sum(_size(f) for f in found) / (1 << 20)
    keys = [x["name"] for x in had.get("left_out", ()) if x["why"] == "key"]
    return "ok", (f"{len(found)} backup(s), {size:.1f} MB, newest {found[-1].name}; ccx never deletes them"
                  + (f"; not in it, because of a key: {', '.join(keys)}" if keys else ""))
