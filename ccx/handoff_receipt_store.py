"""The file with the state of every directed handoff (delivered, read, accepted, blocked) of a project, and the one step a
session start takes by itself: delivered becomes read. What may change a state otherwise is ccx/handoff_receipt.py."""
from __future__ import annotations

import contextlib
import json
from pathlib import Path

from . import gitpaths, jsonfile, oslock

STORE_NAME = "handoff.receipts.json"
LOCK_NAME = "handoff.receipts.lock"
KEEP_ITEMS = 500
_LOCK_WAIT_SEC = 3.0
HOOK_LOCK_WAIT_SEC = 0.2    # session start: skip marking `read` sooner than run past the hook limit (#1502)


def _store_path(root: Path) -> Path:
    return root / ".ccx" / STORE_NAME


def _lock_path(root: Path) -> Path:
    return root / ".ccx" / LOCK_NAME


def _ensure_safe_paths(root: Path, *, include_handoffs_dir: bool = False) -> tuple[Path, Path]:
    store = _store_path(root)
    lock = _lock_path(root)
    if not gitpaths.path_stays_inside(store, root) or not gitpaths.path_stays_inside(lock, root):
        raise ValueError("unsafe symlink or reparse point under .ccx/ for handoff receipt store")
    if include_handoffs_dir:
        hdir = root / ".ccx" / "handoffs"
        if not gitpaths.path_stays_inside(hdir, root):
            raise ValueError("unsafe symlink or reparse point at .ccx/handoffs")
    return store, lock


@contextlib.contextmanager
def _locked(root: Path, wait: float = _LOCK_WAIT_SEC):
    _, lock_file = _ensure_safe_paths(root)
    fh = None
    try:
        fh = oslock.take(
            lock_file,
            wait,
            lambda: ValueError("handoff receipt store is busy; retry"),
        )
    except oslock.Unlockable:
        fh = None
    try:
        yield
    finally:
        if fh is not None:
            oslock.let_go(fh)


def _load_store(root: Path, *, strict: bool) -> dict:
    store, _ = _ensure_safe_paths(root)
    if not store.exists():
        return {"v": 1, "items": {}}
    try:
        raw = json.loads(store.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        if strict:
            raise ValueError(f"cannot read {STORE_NAME}: {exc}") from None
        return {"v": 1, "items": {}}
    if not isinstance(raw, dict) or not isinstance(raw.get("items"), dict):
        if strict:
            raise ValueError(f"corrupt {STORE_NAME}: expected JSON object with 'items' dict")
        return {"v": 1, "items": {}}
    clean: dict[str, dict] = {}
    for k, v in raw["items"].items():
        if not isinstance(k, str) or not isinstance(v, dict):
            if strict:
                raise ValueError(f"corrupt {STORE_NAME}: item {k!r} must be a JSON object")
            continue
        clean[k] = v
    return {"v": 1, "items": clean}


def by_filename(root: Path) -> dict[str, list[dict]]:
    """{handoff file name: its entries}: one, or two where an older ccx was given the file's name for a handoff that has
    an id of its own (`--handoff-id`). ValueError when the file is there and cannot be read whole."""
    out: dict[str, list[dict]] = {}
    for hid, e in _load_store(root, strict=True)["items"].items():
        if isinstance(e.get("filename"), str):
            out.setdefault(e["filename"], []).append({**e, "handoff_id": hid})
    return out


def owed(entry: dict) -> str | None:
    """Why a handoff still waits for its reader's word, whatever was shown: `blocked`, or an answer was asked for (a
    session named, or a wake notice, which asks for one) and none came. None: it does not."""
    if entry.get("kind") != "handoff" or entry.get("state") == "accepted":
        return None
    if entry.get("state") == "blocked":
        return "blocked"
    wake = entry.get("wake") if isinstance(entry.get("wake"), dict) else {}
    asked = entry.get("target_session") or wake.get("via") in ("hook", "failed")
    return "not_acknowledged" if asked and not entry.get("acked_by") else None


def _still_owed(root: Path, entry) -> bool:
    if not isinstance(entry, dict) or not owed(entry):
        return False
    name = entry.get("filename")
    return isinstance(name, str) and (root / ".ccx" / "handoffs" / name).is_file()


def _save_store(root: Path, data: dict) -> None:
    store, _ = _ensure_safe_paths(root)
    items = data.get("items") or {}
    if len(items) > KEEP_ITEMS:
        # One that waits for its reader's word is never dropped while its file is there: nothing else says so, and
        # `project prune` would archive it. Then unacknowledged handoffs (delivered/read) go ahead of old receipts or
        # completed handoffs.
        waiting = {k: v for k, v in items.items() if _still_owed(root, v)}
        active = {
            k: v for k, v in items.items()
            if isinstance(v, dict) and v.get("kind") == "handoff" and v.get("state") in ("delivered", "read")
        }
        rest = [(k, v) for k, v in items.items() if k not in active]
        rest.sort(key=lambda kv: str((kv[1] or {}).get("updated_at") or (kv[1] or {}).get("delivered_at") or ""))
        room = max(0, KEEP_ITEMS - len(active))
        if room == 0:
            ordered_active = sorted(
                active.items(),
                key=lambda kv: str((kv[1] or {}).get("updated_at") or (kv[1] or {}).get("delivered_at") or ""),
            )
            items = dict(ordered_active[-KEEP_ITEMS:])
        else:
            items = {**dict(rest[-room:]), **active}
        items = {**items, **waiting}
    jsonfile.atomic_json(store, {"v": 1, "items": items})


def mark_read_by_filenames(root: Path, reader: str, filenames: list[str], *, wait: float = _LOCK_WAIT_SEC) -> None:
    """Best-effort hook from `pending_handoff(..., advance=True)`: moves `delivered` -> `read`, never `accepted`."""
    if not filenames or not reader:
        return
    try:
        root = gitpaths.canonical(root)
        if not _store_path(root).exists():
            return
        wanted = set(filenames)
        with _locked(root, wait):
            store = _load_store(root, strict=False)
            items = store["items"]
            changed = False
            now = jsonfile.utc_now()
            for entry in items.values():
                if not isinstance(entry, dict):
                    continue
                if entry.get("kind") != "handoff":
                    continue
                if entry.get("filename") not in wanted:
                    continue
                if entry.get("from") == reader:
                    continue
                if entry.get("to") not in (reader, "any"):
                    continue
                # Strictly `delivered` -> `read`; never downgrade `accepted` or `blocked`.
                if entry.get("state") != "delivered":
                    continue
                entry["state"] = "read"
                entry["accepted"] = False
                entry["updated_at"] = now
                entry.setdefault("history", []).append({"ts": now, "state": "read", "by": reader, "via": "session_start"})
                changed = True
            if changed:
                _save_store(root, store)
    except Exception as e:  # noqa: BLE001 — receipt tracking must never break session start
        from . import hooktimeout
        hooktimeout.note(e, "handoff receipt read")     # a busy lock too: the receipt stays `delivered` (#1509)


load = _load_store          # ccx/went_on.py reads it too
