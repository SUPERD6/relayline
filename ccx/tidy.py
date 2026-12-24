"""Old files of a project put away in packs, and given back (docs/tidy.md). Nothing here deletes the only copy of
anything: a pack is read back whole before an original goes (ccx/packs.py), and what may go is decided by the caller
(ccx/guardrails.py)."""
from __future__ import annotations

import json
import os
import re
import socket
import time
from pathlib import Path
from typing import Callable

from . import gitpaths, jsonfile, ledger, oslock, packs, project, tailread
from .runners import ccx_alive

RAW_PACK = "raw-output.zip"                 # in the run's own folder
_PACK = re.compile(r"tidy-[0-9-]{1,40}\.zip")
_RAW = re.compile(r"(?:events|stderr)\.\d{1,6}\.log")       # not bg.log: that it is there means something (mcp_jobs)
_OVER = ("finished", "stopped", "interrupted", "abandoned")     # any other, and a new one: left alone
RAW_MIN_BYTES = 64 * 1024                   # below this a pack saves nothing worth a step to bring it back
RAW_MIN_QUIET_DAYS = 2.0                    # over the size limit too: a run just done is still looked at
AUTO_EVERY_S = 86400.0
RESTORED_DAYS = 30.0                        # what was brought back is left alone this long
_OURS = re.compile(r"\.ccx/(?:handoffs/[^/]+|reports/.+)")    # nothing else goes into a pack or comes out of one
_RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")


def folder(root: Path) -> Path:
    return root / ".ccx" / "archives"


def _ready(root: Path) -> Path:
    """The archives folder, for the person only and never in git: a pack may hold what a handoff or a report says."""
    d = folder(root)
    if not gitpaths.path_stays_inside(d, root):
        raise OSError("unsafe_symlink_or_reparse")
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    ignore = d / ".gitignore"
    if gitpaths.is_link_or_reparse(ignore):
        raise OSError("unsafe_symlink_or_reparse")
    said = ignore.read_text(encoding="utf-8", errors="replace") if ignore.exists() else ""
    if said.splitlines()[-1:] != ["*"]:         # last, so that no line after it takes a pack back in
        ignore.write_text(said + ("\n" if said and not said.endswith("\n") else "") + "*\n", encoding="utf-8", newline="")
    return d


def _lock(d: Path):
    return oslock.hold(d / "tidy.os.lock", 0.0, "tidying this project")


def put_away(root: Path, names: list[str], about: dict, still: Callable[[], set[str]] | None = None) -> dict:
    """`names` (under `root`) into one new pack. `still`: asked once the pack is ready, which of them may go; what
    changed its state meanwhile (a handoff answered `blocked`) stays. {"pack": path or None, "bytes", "removed": [names],
    "kept": [{name, why}]}. Raises OSError / ValueError / oslock.Busy with nothing removed when no good pack could be
    written."""
    out: dict = {"pack": None, "bytes": 0, "removed": [], "kept": []}
    good: dict[str, str] = {}                   # one name in capitals only: a pack that Windows could not unpack
    for n in names:
        why = "odd_name" if not (packs.packable(n) and _OURS.match(n)) else "same_name" if n.casefold() in good else None
        if why:
            out["kept"].append({"name": n, "why": why})
        else:
            good[n.casefold()] = n
    if not good:
        return out
    d = _ready(root)
    with _lock(d):
        ready: list[str] = []
        stay: set[str] = set()                  # handoffs whose items cannot go now: those stay together
        for n in good.values():
            why = "items_in_use" if n in stay else _unready(root, n)
            if why:
                if n.endswith(".items.json"):
                    stay.add(n.removesuffix(".items.json") + ".md")
                out["kept"].append({"name": n, "why": why})
            else:
                ready.append(n)
        if not ready:
            return out
        _sweep(root, ready)
        made = packs.pack(root, ready, d / f"tidy-{time.strftime('%Y%m%d-%H%M%S')}.zip", about=about)
        gone = _drop(root, made, still)
    return {**out, **gone, "kept": out["kept"] + gone["kept"]}


def _unready(root: Path, name: str) -> str | None:
    """Why this one stays: one file that cannot be read must not keep all others from being put away."""
    f = root / name
    if not f.is_file():
        return "gone"                           # another run may have put it away while we looked
    if not gitpaths.path_stays_inside(f, root):
        return "unsafe"
    try:
        with f.open("rb") as fh:
            fh.read(1)
    except OSError:
        return "in_use"
    return None


def _sweep(root: Path, names: list[str]) -> None:
    """What a run cut off left half written, beside the packs and where files were being brought back."""
    for d in {folder(root), *((root / n).parent for n in names)}:
        if gitpaths.path_stays_inside(d, root):
            packs.sweep(d)


def _drop(root: Path, made: dict, still: Callable[[], set[str]] | None = None) -> dict:
    """Remove what is in the pack just made. When every original is still there, the pack goes again: one that could not
    be removed would else leave another copy each time."""
    pack, names = Path(made["pack"]), {r["name"] for r in made["files"]}
    may: set[str] | None = None

    def only(name: str) -> bool:
        nonlocal may
        if may is None:                         # asked once, when the pack has been read and the first is about to go
            may = still() if still else names
        items = name.removesuffix(".md") + ".items.json"
        return name in may and not (name.endswith(".md") and items in names and os.path.lexists(root / items))
    gone = packs.drop_packed(root, pack, only)
    for k in gone["kept"]:
        if k["why"] == "changed" and may and k["name"] in may and k["name"].endswith(".md") \
                and os.path.lexists(root / (k["name"].removesuffix(".md") + ".items.json")):
            k["why"] = "items_in_use"
    out = {"pack": made["pack"], "bytes": made["bytes"], "removed": gone["removed"], "kept": gone["kept"]}
    if not gone["removed"] and not any(k["why"] == "gone" for k in gone["kept"]):
        try:
            pack.unlink()
            out.update(pack=None, bytes=0)
        except OSError:
            pass
    return out


# ------------------------------------------------------------------ what a run's tools printed
def raw_files(run_dir: Path) -> list[Path]:
    try:
        return sorted(f for f in run_dir.iterdir()
                      if _RAW.fullmatch(f.name) and not gitpaths.is_link_or_reparse(f) and f.is_file())
    except OSError:
        return []


def raw_state(run_dir: Path, rec: dict) -> dict | None:
    """{"run_id", "bytes", "quiet_since"} of a run that is over and has raw output worth a pack; None for any other."""
    if rec.get("state") not in _OVER:
        return None
    if rec["state"] == "abandoned" and (rec.get("host") not in (None, socket.gethostname()) or ccx_alive(rec)):
        return None                             # closed by `ccx stop --abandon`: it may still be writing
    try:
        stats = [f.stat() for f in raw_files(run_dir)]
    except OSError:
        return None
    size = sum(s.st_size for s in stats)
    if size < RAW_MIN_BYTES:
        return None
    return {"run_id": run_dir.name, "bytes": size, "quiet_since": max(s.st_mtime for s in stats)}


def old_output(rows: list[dict], *, keep_days: float, max_bytes: int, now_ts: float) -> list[dict]:
    """Which of these (`raw_state`) to put away, oldest first: quiet for `keep_days`; then, while all that is left is more
    than `max_bytes`, the next oldest that has been quiet for two days."""
    left, out = sum(r["bytes"] for r in rows), []
    for r in sorted(rows, key=lambda r: r["quiet_since"]):
        quiet = (now_ts - r["quiet_since"]) / 86400.0
        if quiet >= keep_days or (left > max_bytes and quiet >= RAW_MIN_QUIET_DAYS):
            out.append({**r, "why": "old" if quiet >= keep_days else "over_size"})
            left -= r["bytes"]
    return out


def put_run_away(runs: Path, row: dict) -> dict:
    """The raw output of one run (a row of `old_output`) into a pack in its own folder. Its record and its files are
    looked at again first: nothing happens when either is not as it was."""
    run_id = row["run_id"]
    d = runs / run_id
    out: dict = {"run_id": run_id, "pack": None, "bytes": 0, "removed": [], "kept": []}
    if not gitpaths.path_stays_inside(d, runs):
        return out
    with oslock.hold(d / "tidy.os.lock", 0.0, f"the output of {run_id}"):
        rec = ledger.read_record(d / "run.json")
        now = raw_state(d, rec) if isinstance(rec, dict) else None
        if now is None or any(now[k] != row[k] for k in now):
            return out
        packs.sweep(d)
        if (old := d / RAW_PACK).is_file():         # brought back before: what is still the same is in there already
            try:
                _checked(packs.listing(old), _RAW)
                out["removed"] += packs.drop_packed(d, old)["removed"]
                out.update(pack=str(old), bytes=old.stat().st_size)
            except packs.BadPack:
                pass
        if names := [f.name for f in raw_files(d)]:
            made = packs.pack(d, names, d / RAW_PACK, about={"kind": "run-output", "run_id": run_id})
            gone = _drop(d, made)
            out.update({**gone, "removed": out["removed"] + gone["removed"]} if gone["pack"] else {"kept": gone["kept"]})
    return out


def _raw_packs(run_dir: Path) -> list[Path]:
    stem = RAW_PACK.removesuffix(".zip")
    try:
        return sorted(f for f in run_dir.glob(f"{stem}*.zip")
                      if re.fullmatch(rf"{stem}(-\d+)?\.zip", f.name) and not gitpaths.is_link_or_reparse(f))
    except OSError:
        return []


def away(run_dir: Path) -> dict | None:
    """For a page that shows what a run's tools printed: some of it was put away, and the command that brings it back."""
    here = {f.name for f in raw_files(run_dir)}
    for pack in _raw_packs(run_dir):
        try:
            missing = any(r["name"] not in here for r in _checked(packs.listing(pack), _RAW)["files"])
        except (OSError, packs.BadPack):
            missing = not here
        if missing:
            return {"bring_back": f"ccx project prune --restore {run_dir.name}"}
    return None


def _checked(made: dict, ours: re.Pattern) -> dict:
    """A pack may come with someone else's repository: one that would write anything but what ccx packs is refused."""
    if odd := [r["name"] for r in made["files"] if not ours.fullmatch(r["name"])]:
        raise packs.BadPack(f"it holds {odd[0]!r}, which ccx never packs")
    return made


# ------------------------------------------------------------------ bringing back
def made_order(f: Path) -> tuple[int, str, int]:
    """Sorts packs by when they were made. Two of one second are `tidy-<date>-<time>` and `...-2`, which their names alone
    do not sort."""
    parts = f.stem.split("-")
    return f.stat().st_mtime_ns, "-".join(parts[:3]), int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 1


def packs_of(root: Path, limit: int) -> dict:
    """{"packs": the newest `limit` of a project (name, bytes, when, how many files), "packs_total"}. One that cannot be
    read says so."""
    out: list[dict] = []
    d = folder(root)
    found = sorted((f for f in d.glob("tidy-*.zip") if _PACK.fullmatch(f.name)), key=made_order, reverse=True) \
        if gitpaths.path_stays_inside(d, root) and d.is_dir() else []
    for f in found[:limit]:
        try:
            made = _checked(packs.listing(f), _OURS)
            out.append({"name": f.name, "bytes": f.stat().st_size, "made_at": made.get("made_at"),
                        "files": len(made["files"])})
        except (OSError, packs.BadPack) as e:
            out.append({"name": f.name, "error": str(e)})
    return {"packs": out, "packs_total": len(found)}


def _auto_file(root: Path) -> Path:
    return folder(root) / "auto.json"


def auto_last(root: Path) -> dict | None:
    """What the last run by itself did, or None."""
    try:
        return tailread.read_json(_auto_file(root)) or None
    except (OSError, ValueError):
        return None


def auto_due(root: Path) -> bool:
    at = (auto_last(root) or {}).get("at")
    return not (ledger._is_finite_num(at) and 0 <= time.time() - at < AUTO_EVERY_S)     # (a date to come is a wrong one)


def auto_lock(root: Path):
    return oslock.hold(_ready(root) / "auto.os.lock", 0.0, "tidying this project by itself")


def note_auto(root: Path, what: dict) -> dict:
    _ready(root)
    # a file name that is no UTF-8 may stand in an error: shown with a `?`, so that the note can be written
    out = json.loads(json.dumps({"at": time.time(), **what}, ensure_ascii=False).encode("utf-8", "replace"))
    jsonfile.atomic_json(_auto_file(root), out)
    return out


def _restored_file(root: Path) -> Path:
    return folder(root) / "restored.json"


def _recent(root: Path, now: float) -> dict[str, float]:
    got = tailread.read_json(_restored_file(root))
    return {n: ts for n, ts in got.items() if ledger._is_finite_num(ts) and now - ts < RESTORED_DAYS * 86400.0}


def restored(root: Path) -> set[str]:
    """Names (under `root`) brought back in the last 30 days: not put away again at once."""
    try:
        return set(_recent(root, time.time()))
    except (OSError, ValueError):
        return set()


def restored_unknown(root: Path) -> str:
    """Why it is not known what was brought back in the last 30 days, "" when it is. What a list names came back before
    the list was written, so a damaged one that is older says nothing any more."""
    try:
        bad = [f for f in tailread.damaged(_restored_file(root)) if time.time() - f.stat().st_mtime < RESTORED_DAYS * 86400.0]
    except OSError as e:                        # it may be a good one: nothing to remove
        return (f"the list of what was brought back lately cannot be read ({e}), so that cannot be left alone: nothing is put "
                "away by itself until it can be read")
    return "" if not bad else (
        f"the list of what was brought back lately was damaged ({', '.join(map(str, bad))}), so that cannot be left alone. "
        "Nothing is put away by itself until that is 30 days ago. Once you remove what is named here it goes on, and may put "
        "away again what you brought back")


def bring_back(root: Path | None, runs: Path, what: str) -> dict:
    """Give the files of a pack back: `what` is a pack's name (`ccx project prune` lists them) or a run id, which needs
    no project. The pack stays, and no file that is there is written over."""
    name = what if what.endswith(".zip") else what + ".zip"
    if root and _PACK.fullmatch(name):
        f = folder(root) / name
        if gitpaths.path_stays_inside(f, root) and f.is_file():
            return _bring_pack_back(root, f)
    d = runs / what
    if _RUN_ID.fullmatch(what) and gitpaths.path_stays_inside(d, runs) and (found := _raw_packs(d)):
        return _bring_output_back(d, found)
    if not root:
        raise ValueError(f"no output of a run {what!r} was put away, and no project here: for a pack of a project run "
                         "this in its folder, or add --cwd")
    names = [p["name"] for p in packs_of(root, 10)["packs"]]
    raise ValueError(f"no pack {what!r} here" + (f"; there are: {', '.join(names)}" if names else
                     f"; this project has none in {folder(root)}") + "; for a run's output give its run id")


def _bring_pack_back(root: Path, f: Path) -> dict:
    with _lock(_ready(root)):
        made = _checked(packs.check(f), _OURS)
        names = [r["name"] for r in made["files"]]
        _sweep(root, names)
        now = time.time()
        before = _recent(root, now)             # raises when it cannot be read: writing it anew would lose the rest
        # Only what is not there now: a mark for another file of that name would hide it from its reader.
        coming = {Path(n).name for n in names if n.startswith(".ccx/handoffs/") and not os.path.lexists(root / n)}
        shown = (made.get("about") or {}).get("shown") if isinstance(made.get("about"), dict) else None
        marks = {who: hit for who, had in (shown.items() if isinstance(shown, dict) else ())
                 if isinstance(had, list) and (hit := [n for n in had if isinstance(n, str) and n in coming])}
        # First, and all of them: were it written after, one cut off here would leave files that look old and not named.
        tailread.save_json(_restored_file(root), {**before, **dict.fromkeys(names, now)}, tries=30)
        with project.shown_before(root, marks):
            got = packs.restore(f, root)
    return {"pack": str(f), **got}


def _bring_output_back(d: Path, found: list[Path]) -> dict:
    out: dict = {"pack": [], "restored": [], "there": [], "kept": [], "errors": []}
    with oslock.hold(d / "tidy.os.lock", 0.0, f"the output of {d.name}"):
        packs.sweep(d)
        for x in found:                         # dated now: it is left alone for as long as fresh output is
            try:
                _checked(packs.listing(x), _RAW)
                got = packs.restore(x, d, keep_times=False)
            except (OSError, packs.BadPack) as e:           # another pack may hold the same, or the rest
                out["errors"].append({"name": x.name, "error": str(e)})
                continue
            out["pack"].append(str(x))
            for k in ("restored", "there", "kept"):
                out[k] += got[k]
    if not out["pack"]:
        raise packs.BadPack("; ".join(e["error"] for e in out["errors"]))
    return out
