"""#1499: controlled cross-client handoff directed wake and receipt state machine (off by default).

Strict four-state lifecycle for each handoff:
  delivered -> read -> accepted | blocked

Key invariants:
1. Showing or reading a handoff moves state at most to `read`, never `accepted`; late reads never downgrade
   `accepted` or `blocked`.
2. Auto-wake is OFF by default (`[handoff] auto_wake = false`, strict bool), never starts a background daemon,
   only notifies the explicitly targeted client/session via project-scoped pending hook notices (never broadcasts
   `--to any`, never wakes the sender's own active session), and degrades visibly (`visible_pending`) when the
   target has no wake/hook support or wake fails.
3. Duplicate delivery of the same `handoff_id` with identical sender, target, content, and target_session is
   idempotent (no duplicate file, no downgrade, no re-wake); conflicting redelivery raises ValueError.
4. Receipts explicitly carry `transfer_lead: false`, never overwrite `.ccx/handoff.md`, never trigger wake
   (even if auto-wake or `--wake` is set), and cannot themselves be acknowledged (no receipt-of-receipt loops).
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import re
from pathlib import Path
from typing import Callable

from . import agents, guardrails, handoff_items, memory, oslock, project, relay_state, wake, workspace
from .board import MARK
from .config import Paths

STATES = ("delivered", "read", "accepted", "blocked")
ACK_STATES = ("read", "accepted", "blocked")
HANDOFF_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")
RECEIPT_MARKER_RE = re.compile(
    r"<!--\s*ccx:receipt\s+ref=(\S+)\s+state=(\S+)\s+transfer_lead=false\s*-->"
)
STORE_NAME = "handoff.receipts.json"
LOCK_NAME = "handoff.receipts.lock"
KEEP_ITEMS = 500
_LOCK_WAIT_SEC = 3.0
HOOK_LOCK_WAIT_SEC = 0.2    # session start: skip marking `read` sooner than run past the hook limit (#1502)


def auto_wake_enabled(cfg: dict | None) -> bool:
    """Auto-wake is strictly opt-in and defaults to False (non-bool strings like 'false' never enable it)."""
    val = ((cfg or {}).get("handoff") or {}).get("auto_wake", False)
    return val is True


def validate_handoff_id(handoff_id: str) -> str:
    hid = (handoff_id or "").strip()
    if not hid or ".." in hid or not HANDOFF_ID_RE.fullmatch(hid):
        raise ValueError(
            f"invalid handoff_id {handoff_id!r}: use 1-120 ASCII letters, digits, '.', '_' or '-' (no '..')"
        )
    return hid


def _content_sha(text: str) -> str:
    return hashlib.sha256((text or "").strip().encode("utf-8")).hexdigest()


def _project_wake_key(root: Path, handoff_id: str) -> str:
    """Scope pending wake filenames by project path so two repos in one hub never overwrite each other."""
    proj_hash = hashlib.sha256(str(workspace.canonical(root)).encode("utf-8")).hexdigest()[:10]
    return f"handoff-{proj_hash}-{handoff_id}"


def _store_path(root: Path) -> Path:
    return root / ".ccx" / STORE_NAME


def _lock_path(root: Path) -> Path:
    return root / ".ccx" / LOCK_NAME


def _ensure_safe_paths(root: Path, *, include_handoffs_dir: bool = False) -> tuple[Path, Path]:
    store = _store_path(root)
    lock = _lock_path(root)
    if not guardrails._path_stays_inside(store, root) or not guardrails._path_stays_inside(lock, root):
        raise ValueError("unsafe symlink or reparse point under .ccx/ for handoff receipt store")
    if include_handoffs_dir:
        hdir = root / ".ccx" / "handoffs"
        if not guardrails._path_stays_inside(hdir, root):
            raise ValueError("unsafe symlink or reparse point at .ccx/handoffs")
    return store, lock


def _safe_existing_file(root: Path, rel: str) -> tuple[str, bool]:
    """Resolve a stored relative path strictly inside `root`; never return an escaping or symlinked path."""
    if not rel or not isinstance(rel, str):
        return "", True
    candidate = root / rel
    if not guardrails._path_stays_inside(candidate, root):
        raise ValueError(f"unsafe stored handoff path {rel!r} escapes project root")
    return str(candidate), not candidate.is_file()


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


def _save_store(root: Path, data: dict) -> None:
    store, _ = _ensure_safe_paths(root)
    items = data.get("items") or {}
    if len(items) > KEEP_ITEMS:
        # Keep unacknowledged handoffs (delivered/read) ahead of old receipts or completed handoffs.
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
    relay_state.atomic_json(store, {"v": 1, "items": items})


def _supports_wake(target: str) -> bool:
    return target in agents.NAMES and bool(agents.get(target).start_hook)


def _wake_line(handoff_id: str, sender: str, rel_file: str) -> str:
    return (
        f"{MARK}: handoff {handoff_id} from {sender} is waiting] "
        f"read `{rel_file}` and confirm with `ccx handoff --ack {handoff_id} --state accepted|blocked` "
        "(this is ccx's directed handoff notice, not the person)"
    )


def _try_wake(
    p: Paths,
    root: Path,
    cfg: dict | None,
    *,
    handoff_id: str,
    sender: str,
    target: str,
    rel_file: str,
    kind: str,
    wake_opt: bool,
    target_session: str | None,
    caller_session: str | None = None,
    wake_fn: Callable[..., None] | None = None,
) -> dict:
    base = {
        "target": target,
        "target_session": target_session,
        "fallback": "visible_pending",
    }
    if kind == "receipt":
        return {
            **base,
            "attempted": False,
            "ok": False,
            "via": "blocked_receipt_loop",
            "reason": "receipts never trigger wake",
        }
    if not (wake_opt or auto_wake_enabled(cfg)):
        return {**base, "attempted": False, "ok": False, "via": "off"}
    if target == "any":
        return {
            **base,
            "attempted": False,
            "ok": False,
            "via": "skipped_broadcast",
            "reason": "directed wake refuses broadcast target 'any'",
        }
    if sender == target and (target_session is None or (caller_session and target_session == caller_session)):
        return {
            **base,
            "attempted": False,
            "ok": False,
            "via": "skipped_self_wake",
            "reason": "directed wake refuses waking the sender's own session (pass a distinct --target-session)",
        }
    if not _supports_wake(target):
        return {
            **base,
            "attempted": True,
            "ok": False,
            "via": "unsupported",
            "reason": f"{target} has no ccx session/turn hook wake support",
        }
    line = _wake_line(handoff_id, sender, rel_file)
    wake_key = _project_wake_key(root, handoff_id)
    try:
        if wake_fn is not None:
            wake_fn(p, wake_key, target, target_session, str(root), line)
        else:
            wake._pending(p, wake_key, target, target_session, str(root), line)
        return {**base, "attempted": True, "ok": True, "via": "hook"}
    except Exception as exc:  # noqa: BLE001 — wake failure must never hide or drop the handoff
        return {
            **base,
            "attempted": True,
            "ok": False,
            "via": "failed",
            "reason": f"{type(exc).__name__}: {str(exc)[:180]}",
        }


def deliver(
    root: Path,
    p: Paths,
    cfg: dict | None,
    *,
    by: str,
    to: str,
    text: str,
    handoff_id: str | None = None,
    wake_opt: bool = False,
    target_session: str | None = None,
    caller_session: str | None = None,
    wake_fn: Callable[..., None] | None = None,
) -> dict:
    """Deliver a handoff with idempotent deduplication, initial `delivered` state, and opt-in directed wake."""
    root = workspace.canonical(root)
    explicit_id = validate_handoff_id(handoff_id) if handoff_id is not None else None
    sess = (target_session or "").strip() or None
    csha = _content_sha(text)
    if not (root / ".ccx").exists():
        project.init(root)
    _ensure_safe_paths(root, include_handoffs_dir=True)

    with _locked(root):
        store = _load_store(root, strict=True)
        items = store["items"]
        if explicit_id is not None and explicit_id in items:
            existing = items[explicit_id]
            if existing.get("from") != by or existing.get("to") != to:
                raise ValueError(
                    f"handoff_id {explicit_id!r} already belongs to "
                    f"{existing.get('from')} -> {existing.get('to')}; refusing conflicting redelivery"
                )
            prev_sha = existing.get("content_sha")
            if prev_sha is not None and prev_sha != csha:
                raise ValueError(
                    f"handoff_id {explicit_id!r} already exists with different content; refusing conflicting redelivery"
                )
            if existing.get("target_session") != sess:
                raise ValueError(
                    f"handoff_id {explicit_id!r} already exists with different target_session "
                    f"({existing.get('target_session')!r} != {sess!r}); refusing conflicting redelivery"
                )
            abs_existing, missing = _safe_existing_file(root, existing.get("file") or "")
            out = {
                "handoff": abs_existing,
                "latest": abs_existing,
                "chars": int(existing.get("chars") or 0),
                "to": to,
                "handoff_id": explicit_id,
                "duplicate": True,
                "receipt_state": existing.get("state", "delivered"),
                "transfer_lead": False,
                "wake": {
                    "attempted": False,
                    "ok": True,
                    "via": "duplicate_skipped",
                    "target": to,
                    "target_session": existing.get("target_session"),
                    "fallback": "visible_pending",
                },
            }
            if missing:
                out["file_missing"] = True
            return out

        out = project.handoff(root, by, to, text)
        hpath = Path(out["handoff"])
        rel = hpath.relative_to(root).as_posix()
        hid = explicit_id or hpath.stem
        now = relay_state.utc_now()
        is_receipt_doc = bool(RECEIPT_MARKER_RE.search(text or ""))
        kind = "receipt" if is_receipt_doc else "handoff"

        # Persist initial `delivered` record BEFORE attempting wake so a store-save failure
        # can never leave an untracked wake notice behind.
        pending_wake = {"attempted": False, "ok": False, "via": "off", "target": to,
                        "target_session": sess, "fallback": "visible_pending"}
        items[hid] = {
            "handoff_id": hid,
            "file": rel,
            "filename": hpath.name,
            "chars": int(out.get("chars") or 0),
            "content_sha": csha,
            "from": by,
            "to": to,
            "kind": kind,
            "state": "delivered",
            "accepted": False,
            "transfer_lead": False,
            "target_session": sess,
            "delivered_at": now,
            "updated_at": now,
            "step": "",
            "reason": "",
            "note": "",
            "wake": pending_wake,
            "receipts": [],
            "history": [{"ts": now, "state": "delivered", "by": by}],
        }
        _save_store(root, store)

        wake_info = _try_wake(
            p,
            root,
            cfg,
            handoff_id=hid,
            sender=by,
            target=to,
            rel_file=rel,
            kind=kind,
            wake_opt=wake_opt,
            target_session=sess,
            caller_session=caller_session,
            wake_fn=wake_fn,
        )
        items[hid]["wake"] = wake_info
        _save_store(root, store)
        return {
            **out,
            "handoff_id": hid,
            "duplicate": False,
            "receipt_state": "delivered",
            "transfer_lead": False,
            "wake": wake_info,
        }


def mark_read_by_filenames(root: Path, reader: str, filenames: list[str], *, wait: float = _LOCK_WAIT_SEC) -> None:
    """Best-effort hook from `pending_handoff(..., advance=True)`: moves `delivered` -> `read`, never `accepted`."""
    if not filenames or not reader:
        return
    try:
        root = workspace.canonical(root)
        if not _store_path(root).exists():
            return
        wanted = set(filenames)
        with _locked(root, wait):
            store = _load_store(root, strict=False)
            items = store["items"]
            changed = False
            now = relay_state.utc_now()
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


def _adopt_from_history(root: Path, hid: str) -> dict | None:
    """Allow acknowledging a pre-existing `.ccx/handoffs/<hid>.md` that predates `handoff.receipts.json`."""
    hpath = root / ".ccx" / "handoffs" / f"{hid}.md"
    if not guardrails._path_stays_inside(hpath, root) or not hpath.is_file():
        return None
    try:
        doc = hpath.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    m = project._HEAD.match(doc)
    if not m:
        return None
    kind = "receipt" if RECEIPT_MARKER_RE.search(doc) else "handoff"
    now = relay_state.utc_now()
    return {
        "handoff_id": hid,
        "file": hpath.relative_to(root).as_posix(),
        "filename": hpath.name,
        "chars": len(doc),
        "from": m.group(1),
        "to": m.group(2),
        "kind": kind,
        "state": "delivered",
        "accepted": False,
        "transfer_lead": False,
        "target_session": None,
        "delivered_at": now,
        "header_ts": m.group(3),
        "updated_at": now,
        "step": "",
        "reason": "",
        "note": "",
        "wake": {"attempted": False, "ok": False, "via": "off", "fallback": "visible_pending"},
        "receipts": [],
        "history": [{"ts": now, "state": "delivered", "by": m.group(1)}],
    }


def _format_receipt_body(
    *,
    ref_id: str,
    by: str,
    to: str,
    state: str,
    step: str,
    reason: str,
    note: str,
) -> str:
    lines = [
        f"<!-- ccx:receipt ref={ref_id} state={state} transfer_lead=false -->",
        f"## Handoff Receipt ({state})",
        "",
        f"- ref_handoff_id: `{ref_id}`",
        f"- from: `{by}` -> `{to}`",
        f"- state: `{state}`",
        "- transfer_lead: false (receipt only; lead authority is NOT transferred)",
    ]
    if step:
        lines.append(f"- step: {step}")
    if reason:
        lines.append(f"- reason: {reason}")
    if note:
        lines.append(f"- note: {note}")
    return "\n".join(lines)


def _write_receipt_file(root: Path, *, by: str, to: str, body: str, ref_id: str, state: str) -> tuple[Path, int]:
    """Write a receipt markdown under `.ccx/handoffs/` WITHOUT overwriting `.ccx/handoff.md`."""
    _ensure_safe_paths(root, include_handoffs_dir=True)
    hist = root / ".ccx" / "handoffs"
    hist.mkdir(parents=True, exist_ok=True)
    ts = project._own_second(hist, f"-{by}-to-{to}")
    doc = f"<!-- ccx:handoff from={by} to={to} ts={ts} -->\n# Handoff Receipt {by} -> {to} ({ts})\n\n{body}\n"
    stem = f"{ts.replace(':', '')}-{by}-to-{to}"
    own = hist / f"{stem}.md"
    n = 1
    while own.exists():
        n += 1
        own = hist / f"{stem}-{n}.md"
    own.write_text(doc, encoding="utf-8", newline="")
    handoff_items.save(hist, own.name, doc)
    rel = own.relative_to(root).as_posix()
    pp = project.ProjectPaths(root)
    if pp.memory_index.exists():
        memory.add(
            pp,
            memory.defang(f"Handoff receipt {by} -> {to} ({state}, ref={ref_id}, transfer_lead=false; full: {rel})"),
            by,
            "handoff_receipt",
        )
    return own, len(doc)


def acknowledge(
    root: Path,
    p: Paths,
    cfg: dict | None,
    *,
    handoff_id: str,
    by: str,
    state: str,
    step: str = "",
    reason: str = "",
    note: str = "",
    write_receipt: bool = False,
    wake_opt: bool = False,
) -> dict:
    """Record explicit `read`, `accepted`, or `blocked` confirmation for `handoff_id`."""
    root = workspace.canonical(root)
    hid = validate_handoff_id(handoff_id)
    if state not in ACK_STATES:
        raise ValueError(f"invalid ack state {state!r}: choose one of {', '.join(ACK_STATES)}")
    step_s = (step or "").strip()
    reason_s = (reason or "").strip()
    note_s = (note or "").strip()
    if state == "blocked" and not (reason_s or note_s):
        raise ValueError("--state blocked requires --reason or --note explaining what is blocked")
    if not (root / ".ccx").exists():
        raise ValueError(f"unknown handoff_id {hid!r}: no .ccx project layer in {root}")

    # Receipts NEVER trigger wake, regardless of config or --wake flag.
    wake_info = _try_wake(
        p,
        root,
        cfg,
        handoff_id=hid,
        sender=by,
        target="",
        rel_file="",
        kind="receipt",
        wake_opt=wake_opt,
        target_session=None,
    )

    with _locked(root):
        store = _load_store(root, strict=True)
        items = store["items"]
        entry = items.get(hid)
        if entry is None:
            entry = _adopt_from_history(root, hid)
            if entry is None:
                raise ValueError(f"unknown handoff_id {hid!r}: not found in {STORE_NAME} or .ccx/handoffs/")
            items[hid] = entry

        if entry.get("kind") == "receipt":
            raise ValueError(f"cannot acknowledge receipt {hid!r}: receipts do not accept follow-up acks")
        rel_target = entry.get("file") or ""
        if rel_target:
            target_file = root / rel_target
            if guardrails._path_stays_inside(target_file, root) and target_file.is_file():
                try:
                    if RECEIPT_MARKER_RE.search(target_file.read_text(encoding="utf-8", errors="replace")):
                        raise ValueError(f"cannot acknowledge receipt {hid!r}: receipts do not accept follow-up acks")
                except OSError:
                    pass

        expected_to = entry.get("to")
        if expected_to == "any":
            if by == entry.get("from"):
                raise ValueError(f"sender {by!r} cannot acknowledge its own broadcast handoff {hid!r}")
        elif expected_to and by != expected_to:
            raise ValueError(f"handoff {hid!r} is addressed to {expected_to!r}, not {by!r}")

        cur_state = entry.get("state", "delivered")
        # Never downgrade `accepted` or `blocked` back to `read`.
        if state == "read" and cur_state in ("accepted", "blocked"):
            return {
                "handoff_id": hid,
                "kind": "receipt",
                "state": cur_state,
                "accepted": cur_state == "accepted",
                "step": entry.get("step", ""),
                "reason": entry.get("reason", ""),
                "note": entry.get("note", ""),
                "transfer_lead": False,
                "duplicate": False,
                "downgrade_ignored": True,
                "wake": wake_info,
            }

        # Idempotent duplicate ack check — still allows backfilling `--write-receipt` if no receipt was written yet.
        prev_receipts = entry.get("receipts") or []
        matching_receipts = [r for r in prev_receipts if isinstance(r, dict) and r.get("state") == state]
        same_payload = (
            cur_state == state
            and entry.get("step", "") == step_s
            and entry.get("reason", "") == reason_s
            and entry.get("note", "") == note_s
            and entry.get("acked_by") == by
        )
        if same_payload and (not write_receipt or bool(matching_receipts)):
            last_rec = matching_receipts[-1] if matching_receipts else (prev_receipts[-1] if prev_receipts else None)
            out = {
                "handoff_id": hid,
                "kind": "receipt",
                "state": cur_state,
                "accepted": cur_state == "accepted",
                "step": step_s,
                "reason": reason_s,
                "note": note_s,
                "transfer_lead": False,
                "duplicate": True,
                "downgrade_ignored": False,
                "wake": wake_info,
            }
            if last_rec and isinstance(last_rec.get("file"), str):
                r_abs, r_missing = _safe_existing_file(root, last_rec["file"])
                out["receipt_file"] = r_abs
                out["receipt_handoff_id"] = last_rec.get("receipt_handoff_id")
                if r_missing:
                    out["receipt_file_missing"] = True
            return out

        now = relay_state.utc_now()
        if not same_payload:
            entry["state"] = state
            entry["accepted"] = state == "accepted"
            entry["acked_by"] = by
            entry["step"] = step_s
            entry["reason"] = reason_s
            entry["note"] = note_s
            entry["updated_at"] = now
            entry.setdefault("history", []).append({
                "ts": now,
                "state": state,
                "by": by,
                **({"step": step_s} if step_s else {}),
                **({"reason": reason_s} if reason_s else {}),
            })

        receipt_file = None
        receipt_hid = None
        if write_receipt:
            recipient = entry.get("from") or "any"
            body = _format_receipt_body(
                ref_id=hid,
                by=by,
                to=recipient,
                state=state,
                step=step_s,
                reason=reason_s,
                note=note_s,
            )
            rpath, rchars = _write_receipt_file(root, by=by, to=recipient, body=body, ref_id=hid, state=state)
            r_rel = rpath.relative_to(root).as_posix()
            receipt_file = str(rpath)
            receipt_hid = rpath.stem
            entry.setdefault("receipts", []).append({
                "receipt_handoff_id": receipt_hid,
                "file": r_rel,
                "state": state,
                "ts": now,
                "transfer_lead": False,
            })
            # Register the receipt itself so any follow-up `--ack <receipt_hid>` is strictly refused.
            items[receipt_hid] = {
                "handoff_id": receipt_hid,
                "file": r_rel,
                "filename": rpath.name,
                "chars": rchars,
                "from": by,
                "to": recipient,
                "kind": "receipt",
                "ref_handoff_id": hid,
                "state": state,
                "accepted": False,
                "transfer_lead": False,
                "delivered_at": now,
                "updated_at": now,
                "wake": wake_info,
                "history": [{"ts": now, "state": state, "by": by}],
            }

        _save_store(root, store)
        out = {
            "handoff_id": hid,
            "kind": "receipt",
            "state": state,
            "accepted": state == "accepted",
            "step": step_s,
            "reason": reason_s,
            "note": note_s,
            "transfer_lead": False,
            "duplicate": False,
            "downgrade_ignored": False,
            "wake": wake_info,
        }
        if receipt_file:
            out["receipt_file"] = receipt_file
            out["receipt_handoff_id"] = receipt_hid
        return out


def status(root: Path, *, handoff_id: str | None = None, limit: int = 20) -> dict:
    """Read-only view of handoff delivery/read/accepted/blocked receipt state."""
    root = workspace.canonical(root)
    store = _load_store(root, strict=True)
    items = store["items"]
    if handoff_id is not None:
        hid = validate_handoff_id(handoff_id)
        return {"handoff_id": hid, "item": items.get(hid)}
    ordered = sorted(
        items.values(),
        key=lambda row: str((row or {}).get("updated_at") or (row or {}).get("delivered_at") or ""),
    )
    return {"total": len(ordered), "items": ordered[-max(1, limit):]}
