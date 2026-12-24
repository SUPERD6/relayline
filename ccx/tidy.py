"""Old files of a project put away in packs, and given back (docs/tidy.md). Nothing here deletes the only copy of
anything: a pack is read back whole before an original goes (ccx/packs.py), and what may go is decided by the caller
(ccx/guardrails.py)."""
from __future__ import annotations

import re
import time
from pathlib import Path

from . import gitpaths, jsonfile, ledger, oslock, packs, tailread
from .runners import ccx_alive

RAW_PACK = "raw-output.zip"                 # in the run's own folder
_RAW = re.compile(r"(?:events|stderr)\.\d{1,6}\.log")       # not bg.log: that it is there means something (mcp_jobs)
RAW_MIN_BYTES = 64 * 1024                   # below this a pack saves nothing worth a step to bring it back
RAW_MIN_QUIET_DAYS = 2.0                    # over the size limit too: a run just done is still looked at
RESTORED_DAYS = 30.0                        # what was brought back is left alone this long
_RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")


def folder(root: Path) -> Path:
    return root / ".ccx" / "archives"


def _ready(root: Path) -> Path:
    """The archives folder, for the person only and never in git: a pack may hold what a handoff or a report says."""
    d = folder(root)
    if not gitpaths._path_stays_inside(d, root):
        raise OSError("unsafe_symlink_or_reparse")
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    ignore = d / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8", newline="")
    return d


def _lock(d: Path):
    return oslock.hold(d / "tidy.os.lock", 0.0, "tidying this project")


def put_away(root: Path, names: list[str], about: dict) -> dict:
    """`names` (under `root`) into one new pack. {"pack": path or None, "bytes", "removed": [names], "kept": [{name, why}]}.
    Raises OSError / ValueError / oslock.Busy with nothing removed when no good pack could be written."""
    odd = [n for n in names if not packs.packable(n)]
    good = [n for n in names if packs.packable(n)]
    out: dict = {"pack": None, "bytes": 0, "removed": [], "kept": [{"name": n, "why": "odd_name"} for n in odd]}
    if not good:
        return out
    d = _ready(root)
    with _lock(d):
        ready = []
        for n in good:
            if why := _unready(root, n):
                out["kept"].append({"name": n, "why": why})
            else:
                ready.append(n)
        if not ready:
            return out
        packs.sweep(d)
        made = packs.pack(root, ready, d / f"tidy-{time.strftime('%Y%m%d-%H%M%S')}.zip", about=about)
        gone = _drop(root, made)
    return {**out, **gone, "kept": out["kept"] + gone["kept"]}


def _unready(root: Path, name: str) -> str | None:
    """Why this one stays: one file that cannot be read must not keep all others from being put away."""
    f = root / name
    if not f.is_file():
        return "gone"                           # another run may have put it away while we looked
    if not gitpaths._path_stays_inside(f, root):
        return "unsafe"
    try:
        with f.open("rb") as fh:
            fh.read(1)
    except OSError:
        return "in_use"
    return None


def _drop(root: Path, made: dict) -> dict:
    """Remove what is in the pack just made. When every original is still there, the pack goes again: one that could not
    be removed would else leave another copy each time."""
    pack = Path(made["pack"])
    gone = packs.drop_packed(root, pack)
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
                      if _RAW.fullmatch(f.name) and not gitpaths._is_link_or_reparse(f) and f.is_file())
    except OSError:
        return []


def raw_state(run_dir: Path, rec: dict) -> dict | None:
    """{"run_id", "bytes", "quiet_since"} of a run that is over and has raw output worth a pack; None for any other."""
    state = rec.get("state")
    if not isinstance(state, str) or not state or state == "running" or (state == "abandoned" and ccx_alive(rec)):
        return None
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


def put_run_away(runs: Path, run_id: str) -> dict:
    """The raw output of one run into a pack in its own folder. The run's record is read again first."""
    d = runs / run_id
    out: dict = {"run_id": run_id, "pack": None, "bytes": 0, "removed": [], "kept": []}
    if not gitpaths._path_stays_inside(d, runs):
        return out
    with oslock.hold(d / "tidy.os.lock", 0.0, f"the output of {run_id}"):
        rec = ledger.read_record(d / "run.json")
        if not isinstance(rec, dict) or raw_state(d, rec) is None:
            return out
        packs.sweep(d)
        if (old := d / RAW_PACK).is_file():         # brought back before: what is still the same is in there already
            try:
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
                      if re.fullmatch(rf"{stem}(-\d+)?\.zip", f.name) and not gitpaths._is_link_or_reparse(f))
    except OSError:
        return []


def away(run_dir: Path) -> dict | None:
    """For a page that shows what a run's tools printed: it was put away, and the command that brings it back."""
    if raw_files(run_dir) or not _raw_packs(run_dir):
        return None
    return {"bring_back": f"ccx project prune --restore {run_dir.name}"}


# ------------------------------------------------------------------ bringing back
def packs_of(root: Path) -> list[dict]:
    """The packs of a project, newest first: name, bytes, when, what for, how many files. One that cannot be read says so."""
    out = []
    d = folder(root)
    if not gitpaths._path_stays_inside(d, root) or not d.is_dir():
        return out
    for f in sorted(d.glob("tidy-*.zip"), reverse=True):
        try:
            row = {"name": f.name, "bytes": f.stat().st_size}
            made = packs.listing(f)
            row.update(made_at=made["made_at"], about=made.get("about") or {}, files=len(made["files"]))
        except (OSError, packs.BadPack, KeyError) as e:
            row = {"name": f.name, "error": str(e)}
        out.append(row)
    return out


def _restored_file(root: Path) -> Path:
    return folder(root) / "restored.json"


def _recent(root: Path, now: float) -> dict[str, float]:
    try:
        got = tailread.read_json(_restored_file(root))
    except (OSError, ValueError):
        return {}
    return {n: ts for n, ts in got.items() if ledger._is_finite_num(ts) and now - ts < RESTORED_DAYS * 86400.0}


def restored(root: Path) -> set[str]:
    """Names (under `root`) brought back in the last 30 days: not put away again at once."""
    return set(_recent(root, time.time()))


def bring_back(root: Path, runs: Path, what: str) -> dict:
    """Give the files of a pack back: `what` is a pack's name (`ccx project prune` lists them) or a run id. The pack
    stays, and no file that is there is written over."""
    name = what if what.endswith(".zip") else what + ".zip"
    f = folder(root) / name
    if re.fullmatch(r"tidy-[0-9-]+\.zip", name) and gitpaths._path_stays_inside(f, root) and f.is_file():
        with _lock(_ready(root)):
            got = packs.restore(f, root)
            now = time.time()
            jsonfile.atomic_json(_restored_file(root), {**_recent(root, now), **dict.fromkeys(
                (*got["restored"], *got["there"]), now)})
        return {"pack": str(f), **got}
    d = runs / what
    if _RUN_ID.fullmatch(what) and gitpaths._path_stays_inside(d, runs) and (found := _raw_packs(d)):
        out: dict = {"pack": [str(x) for x in found], "restored": [], "there": [], "kept": []}
        with oslock.hold(d / "tidy.os.lock", 0.0, f"the output of {what}"):
            for x in found:                         # dated now: it is left alone for as long as fresh output is
                got = packs.restore(x, d, keep_times=False)
                for k in ("restored", "there", "kept"):
                    out[k] += got[k]
        return out
    names = [p["name"] for p in packs_of(root)]
    raise ValueError(f"no pack {what!r} here" + (f"; there are: {', '.join(names[:10])}" if names else
                     f"; this project has none in {folder(root)}") + "; for a run's output give its run id")
