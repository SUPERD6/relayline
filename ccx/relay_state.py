"""Small, atomic workspace-local handoff packets. Never read a CLI's private transcript."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
import uuid
from datetime import datetime, timezone
from .runners import exe_path


def utc_now() -> str:
    """UTC ISO 8601 in a fixed form, `YYYY-MM-DDTHH:MM:SSZ`, for event times in packets and continue records."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def git(cwd: Path, *args: str, timeout: float = 2) -> str:
    # Bytes, decoded here: text mode would turn a CR inside a `-z` name into LF (#1018, like #1007), so only the
    # other commands get the newline translation text mode did. Only a separate `-z` argument counts as the `-z`
    # kind (not `--null`, not a short option bundled as `-zs`).
    r = subprocess.run([exe_path("git"), *args], cwd=cwd, capture_output=True, stdin=subprocess.DEVNULL, timeout=timeout)
    if r.returncode:
        raise ValueError("relay requires a Git workspace: " + _text(r.stderr).strip())
    return r.stdout.decode("utf-8", "replace") if "-z" in args else _text(r.stdout)


def _text(raw: bytes) -> str:
    return raw.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")


def root(cwd: Path, *, timeout: float = 2) -> Path:
    return Path(git(cwd, "rev-parse", "--show-toplevel", timeout=timeout).strip()).resolve()


def snapshot(cwd: Path, *, command_timeout: float = 2, total_timeout: float = 6) -> dict:
    # Hooks use one short deadline; manual operations explicitly pass longer bounds. Never persist source hunks.
    deadline = time.monotonic() + total_timeout
    out = {"head": "Unknown", "uncommitted": [], "diffstat": "", "staged_diffstat": ""}
    commands = (("head", ("rev-parse", "HEAD")),
                ("uncommitted", ("status", "--porcelain=v1", "-z", "--untracked-files=all")),
                ("diffstat", ("diff", "--no-ext-diff", "--no-textconv", "--stat")),
                ("staged_diffstat", ("diff", "--cached", "--no-ext-diff", "--no-textconv", "--stat")))
    for key, args in commands:
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired("git", total_timeout)
            value = git(cwd, *args, timeout=min(command_timeout, remaining))
            if key == "uncommitted":
                rows, names = [], []
                entries = iter(value.split("\0"))
                for entry in entries:
                    if not entry:
                        continue
                    rows.append(entry)
                    names.append(entry[3:])
                    if "R" in entry[:2] or "C" in entry[:2]:
                        names.append(next(entries, ""))
                out[key] = [row[:512] for row in rows[:200]]
                if len(rows) > 200 or any(len(row) > 512 for row in rows):
                    out["truncated"] = True
                out["content_fingerprint"] = fingerprint(cwd, names, deadline)
            else:
                out[key] = value.strip()[:4096]
                if len(value.strip()) > 4096:
                    out["truncated"] = True
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            out["snapshot_status"] = "Unknown"
            out["snapshot_reason"] = (f"Git {args[0]} timed out after {exc.timeout:g} seconds"
                                      if isinstance(exc, subprocess.TimeoutExpired) else
                                      f"Git {args[0]} failed: {type(exc).__name__}")
            out["retry_hint"] = "Retry manual capture/continue with --git-timeout-seconds 60; inspect git status first."
            break
    # The branch (#1133) comes last and on its own: a failed or starved lookup only leaves the key out ("unknown"),
    # it never turns a good snapshot into Unknown, and it only uses time that is left, so it cannot squeeze the others.
    if "snapshot_status" not in out:
        try:
            remaining = deadline - time.monotonic()
            if remaining > 0:
                name = git(cwd, "branch", "--show-current", timeout=min(command_timeout, remaining)).strip()
                out["branch"] = name[:BRANCH_MAX] if name else DETACHED
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return out


# `git branch --show-current` prints nothing on a detached HEAD. A branch name cannot contain a space, so this marker
# can never be a real branch name.
DETACHED = "(detached HEAD)"
BRANCH_MAX = 512


def packet_branch(git_part) -> str | None:
    """The branch a snapshot or a packet's `git` object recorded; None when it recorded none (a packet from before
    #1133, a failed lookup) or the value is not a non-empty string. The file sits in the workspace, so it is data:
    cut to BRANCH_MAX here, and callers put it into text only through json.dumps."""
    value = git_part.get("branch") if isinstance(git_part, dict) else None
    return value[:BRANCH_MAX] if isinstance(value, str) and value else None


def without_branch(snap: dict) -> dict:
    """A snapshot as it was before #1133, for the whole-snapshot comparisons: the branch has its own report, and an old
    packet (no `branch` key) must not look changed only because a new snapshot has one."""
    return {k: v for k, v in snap.items() if k != "branch"}


def link_target(path: Path) -> str | None:
    """The link's own target string (symlink or Windows junction), or None for anything else.

    Only the link is read, the target is never opened. `os.readlink` raises OSError for a regular file or
    directory and reads a junction as well as a symlink on Windows (3.8+), so `os.path.isjunction` (3.12+)
    is not needed and 3.11 has no special case (#704).
    """
    try:
        return str(os.readlink(path))
    except (OSError, ValueError):
        return None


def fingerprint(cwd: Path, names: list[str], deadline: float) -> str:
    """Hash dirty file bytes without persisting them; bound work and never follow outside symlinks."""
    digest, total, read_count = hashlib.sha256(), 0, 0
    private = {".ccx", ".codex", ".claude"}
    base = cwd.resolve()
    for name in sorted(set(names)):
        if not name or time.monotonic() >= deadline:
            return "Unknown"
        path = cwd / name
        resolved = path.resolve()
        outside = not resolved.is_relative_to(base)
        in_private = bool(private.intersection(part.casefold() for part in Path(name).parts)
                          or (not outside
                              and private.intersection(part.casefold() for part in resolved.relative_to(base).parts)))
        name_bytes = name.encode("utf-8", errors="replace")
        # Skipped entries (#647): private paths, outside symlinks and files past the 200th are never opened.
        # Private paths (tool state, e.g. journals the child's own ccx calls rewrite) hash the name only; the
        # others also hash lstat size and mtime_ns, so editing them still moves the fingerprint.
        if in_private or outside or read_count >= 200:
            digest.update(b"\0S\0" + name_bytes + b"\0")
            if not in_private:
                try:
                    info = os.lstat(path)
                    digest.update(f"{info.st_size}:{info.st_mtime_ns}".encode())
                    # A link's own target string (#702): read from the link, the target is never opened. On
                    # Windows a re-pointed link can keep the same lstat size (0) and mtime tick.
                    # Not gated on is_symlink(): it is False for a Windows junction (#704), readlink reads both.
                    target = link_target(path)
                    if target is not None:
                        digest.update(b"\0L\0" + target.encode("utf-8", errors="replace"))
                except OSError:
                    digest.update(b"missing")
            continue
        read_count += 1
        digest.update(b"\0F\0" + name_bytes + b"\0")
        try:
            if path.is_symlink():
                digest.update(os.readlink(path).encode("utf-8", errors="replace"))
            elif path.is_file():
                if total + path.stat().st_size > 8 * 1024 * 1024:
                    return "Unknown"
                with path.open("rb") as stream:
                    while chunk := stream.read(65536):
                        total += len(chunk)
                        if total > 8 * 1024 * 1024 or time.monotonic() >= deadline:
                            return "Unknown"
                        digest.update(chunk)
            elif path.exists():
                # A Windows directory junction: is_symlink() and is_file() are both False but it exists (#723).
                # Hash its own target string like a symlink and never walk into it; anything else stays Unknown.
                target = link_target(path)
                if target is None:
                    return "Unknown"
                digest.update(target.encode("utf-8", errors="replace"))
            else:
                digest.update(b"missing")
        except OSError:
            return "Unknown"
    return digest.hexdigest()


def storage(cwd: Path) -> Path:
    folder = cwd / ".ccx" / "relay"
    folder.mkdir(parents=True, exist_ok=True)
    # A local ignore rule protects packets even in repositories that do not ignore .ccx.
    ignore = folder / ".gitignore"
    previous = ignore.read_text(encoding="utf-8") if ignore.exists() else ""
    if not previous.endswith("*\n"):
        ignore.write_text(previous + ("\n" if previous and not previous.endswith("\n") else "") + "*\n",
                          encoding="utf-8", newline="")
    return folder


def ignore_warning(cwd: Path, *, mark: bool = True) -> str | None:
    """A one-time warning when the Git repository at `cwd` does not ignore `.ccx` (#681).

    Read-only: it never edits .gitignore or .git/info/exclude. Packets are already kept out of Git by
    `.ccx/relay/.gitignore`, but the rest of `.ccx` (memory, runs, handoff) is not. Returns None when `.ccx`
    is ignored, outside a Git repository, on any Git error, or when the warning was already shown here.
    `mark=False` (hooks, whose stderr nobody reads) does not use up the "once" marker."""
    try:
        folder = cwd / ".ccx" / "relay"
        marker = folder / ".ignore-warned"
        if marker.exists():
            return None
        r = subprocess.run([exe_path("git"), "check-ignore", "-q", ".ccx"], cwd=cwd, capture_output=True,
                           stdin=subprocess.DEVNULL, timeout=2)
        if r.returncode != 1:        # 0 = ignored; 128/other = not a repo or Git trouble: stay quiet
            return None
        if mark:
            marker.write_text("shown once" + chr(10), encoding="utf-8", newline="")
    except (OSError, subprocess.SubprocessError):
        return None
    return ("`.ccx/` is not ignored by Git, so its files could be committed by accident and also take up slots in the "
            "packet's uncommitted-file list (relay packets themselves are already protected by "
            "`.ccx/relay/.gitignore`). Add a line `.ccx/` to the project's .gitignore, or add it to the file that "
            "`git rev-parse --git-path info/exclude` points to. "
            "`.ccx/` 没被 Git 忽略，里面的文件可能被误提交，也会占用交接包里未提交文件列表的名额"
            "（交接包本身已由 `.ccx/relay/.gitignore` 保护）；请在项目的 .gitignore 里加一行 `.ccx/`，"
            "或把它加到 `git rev-parse --git-path info/exclude` 指向的文件里。手动 capture 时此提示只出现一次。")


def context_path(cwd: Path, session: str) -> Path:
    return storage(cwd) / ("context-" + hashlib.sha256(session.encode()).hexdigest() + ".json")


def inherit_unconfirmed(cwd: Path, session: str, evidence: dict) -> dict:
    """Manual capture of a session whose newest packet is an unconfirmed rate limit keeps that evidence."""
    if session == "Unknown":
        return evidence
    found = []
    for file in storage(cwd).glob("*.json"):
        if file.name.startswith("context-") or file.name.endswith(".notification.json"):
            continue
        try:
            packet = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(packet, dict) and packet.get("source_session") == session[:512]:
            found.append(packet)
    if not found:
        return evidence
    latest = max(str(p.get("captured_at")) for p in found)
    # captured_at has one-second resolution: within the newest second the unconfirmed packet wins (fail safe).
    group = [p for p in found if str(p.get("captured_at")) == latest]
    for packet in group:
        signal = packet.get("quota_signal")
        if isinstance(signal, dict) and signal.get("kind") == "rate_limit_unconfirmed":
            # The guard lasts until a newer confirmed quota packet exists or continue gets --force-unconfirmed.
            return {**signal, "inherited_from": str(packet.get("id"))}
    return evidence


MERGE_WINDOW_SECONDS = 1800     # a hook firing again for the same session within this long updates its packet (#825)
_LOCK_WAIT, _LOCK_STALE = 2.0, 30.0
_REAL_QUOTA = ("quota", "rate_limit_unconfirmed")


@contextlib.contextmanager
def _folder_lock(folder: Path):
    """Yields True while this process holds `<folder>/.capture.lock` (created exclusively), False when it could not get
    it within a short wait: the caller then writes a packet of its own, so a stuck lock can only cost a duplicate,
    never a lost packet or a slow hook. A lock older than _LOCK_STALE seconds is a dead hook's and is taken over."""
    lock = folder / ".capture.lock"
    deadline, fd = time.monotonic() + _LOCK_WAIT, None
    while fd is None:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > _LOCK_STALE:
                    lock.unlink()
                    continue
            except OSError:
                pass
            if time.monotonic() >= deadline:
                break
            time.sleep(0.02)
        except OSError:
            break
    try:
        yield fd is not None
    finally:
        if fd is not None:
            os.close(fd)
            try:
                lock.unlink()
            except OSError:
                pass


def _epoch(stamp) -> float | None:
    try:
        return datetime.strptime(str(stamp), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def _used_by_relay(folder: Path, packet_id: str) -> bool:
    """A `continue --launch` claimed this packet (`.launch-lock`) or left a run record (`.continue-*.json`)."""
    return (folder / (packet_id + ".launch-lock")).exists() or any(folder.glob(packet_id + ".continue-*"))


def _confirmed(packet: dict) -> bool:
    signal = packet.get("quota_signal")
    return isinstance(signal, dict) and (signal.get("kind") == "quota" or signal.get("usage_confirmed") is True)


def _find_mergeable(folder: Path, new: dict, window: float) -> tuple[Path, dict] | None:
    """The same session's newest packet from this tool when it is recent enough, a real limit signal, not used by
    `continue`, and taken at the same HEAD (or at an unknown one). None otherwise: then a new packet is written."""
    now, best = time.time(), None
    for file in folder.glob("*.json"):
        if file.name.startswith("context-") or file.name.endswith(".notification.json") or ".continue-" in file.name:
            continue
        try:
            if now - file.stat().st_mtime > window + 60:      # cheap cut before reading the file
                continue
            old = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (not isinstance(old, dict) or old.get("source_session") != new["source_session"]
                or old.get("source") != new["source"] or old.get("id") != file.stem):
            continue
        when = _epoch(old.get("captured_at"))
        if when is not None and (best is None or when > best[0]):
            best = (when, file, old)
    if best is None:
        return None
    when, file, old = best
    signal = old.get("quota_signal")
    head_old = old.get("git", {}).get("head") if isinstance(old.get("git"), dict) else None
    head_new = new["git"].get("head")
    if (now - when > window or not isinstance(signal, dict) or signal.get("kind") not in _REAL_QUOTA
            or _used_by_relay(folder, old["id"])
            or (head_old not in (None, "Unknown") and head_new != "Unknown" and head_old != head_new)):
        return None
    return file, old


def _merge(old: dict, new: dict) -> dict:
    """`old` updated with what `new` knows. Nothing the old packet had gets replaced by something worse: a field the
    new capture has no content for ("Unknown") keeps the old text, a confirmed quota stop is never lowered to an
    unconfirmed rate limit, and a failed Git snapshot does not replace a good one."""
    out = dict(old)
    for key in ("goal", "progress", "next_step"):
        if new.get(key) not in (None, "Unknown"):
            out[key] = new[key]
    if new.get("check") is not None:
        out["check"] = new["check"]
    if _confirmed(new) and not _confirmed(old):
        out["quota_signal"], out["state"] = new["quota_signal"], new["state"]
        out["continue_command"] = new["continue_command"].replace(new["id"], old["id"])
    if not _confirmed(old) or _confirmed(new):
        out["captured_at"] = new["captured_at"]
    if not new["git"].get("snapshot_status") or isinstance(old.get("git"), dict) and old["git"].get("snapshot_status"):
        out["git"] = new["git"]
    out["first_captured_at"] = old.get("first_captured_at", old.get("captured_at"))
    out["repeats"] = (old["repeats"] if isinstance(old.get("repeats"), int) else 1) + 1
    return out


def capture(cwd: Path, source: str, session: str, evidence: dict, context: dict, *,
            command_timeout: float = 2, total_timeout: float = 6,
            merge_window: float | None = None) -> tuple[Path, dict]:
    """Write a packet. With `merge_window` (hooks), a same-session packet from the last `merge_window` seconds is
    updated instead (#825): see _find_mergeable and _merge; its `repeats` counts the captures folded into it."""
    folder = storage(cwd)
    packet = {"schema_version": 1, "id": uuid.uuid4().hex,
              "captured_at": utc_now(), "workspace": str(cwd), "source": source,
              "source_session": session[:512], "goal": str(context.get("goal") or "Unknown")[:4096],
              "progress": str(context.get("progress") or "Unknown")[:4096],
              "next_step": str(context.get("next_step") or "Unknown")[:4096],
              "quota_signal": evidence, "git": snapshot(cwd, command_timeout=command_timeout, total_timeout=total_timeout),
              "old_writer_stopped": "Unknown",
              "verification": "not-run"}
    packet["continue_command"] = ("ccx relay continue " + packet["id"] + " --to " +
                                  ("codex" if source == "claude" else "claude") +
                                  " --budget-seconds <seconds>" +
                                  ("" if evidence.get("kind") == "rate_limit_unconfirmed" else " --old-stopped"))
    packet["state"] = ("quota_stopped" if evidence.get("kind") == "quota" else
                       "rate_limit_unconfirmed" if evidence.get("kind") == "rate_limit_unconfirmed" else "captured")
    if context.get("check") is not None:     # only carried over, never made up here (relay.trusted_check judges it)
        packet["check"] = context["check"]
    path = folder / (packet["id"] + ".json")
    if merge_window and session != "Unknown":
        # The Git snapshot above is slow and stays outside the lock; the lock only covers look-up and write, so two
        # hooks firing together find each other's packet instead of each writing one.
        with _folder_lock(folder) as held:
            if held:
                found = _find_mergeable(folder, packet, merge_window)
                if found is not None:
                    path, packet = found[0], _merge(found[1], packet)
                atomic_json(path, packet)
                return path, packet
    atomic_json(path, packet)
    return path, packet


def notice(packet: dict) -> dict:
    unconfirmed = packet["quota_signal"].get("kind") == "rate_limit_unconfirmed"
    return {"packet": packet["id"], "state": packet["state"],
            "message": ("可能只是限速，可以等一下或手动接续。启动接续需显式 --force-unconfirmed。"
                        if unconfirmed else "Quota relay captured; stop the old session before continuing."),
            "continue_command": packet["continue_command"]}


def load_packet(cwd: Path, packet_id: str) -> tuple[Path, dict]:
    if len(packet_id) != 32 or any(c not in "0123456789abcdef" for c in packet_id):
        raise ValueError("relay packet must be its 32-character id")
    path = cwd / ".ccx" / "relay" / (packet_id + ".json")
    packet = json.loads(path.read_text(encoding="utf-8"))
    if Path(packet["workspace"]).resolve() != cwd:
        raise ValueError("relay packet belongs to another workspace")
    return path, packet
