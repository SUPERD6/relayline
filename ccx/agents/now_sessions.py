"""Local main sessions for ccx now. Keep only identity, file mtime and an edit-call flag.

The handoff/context readers build lists of messages and file names. Here we only
inspect record structure and the first user turn's delegation marker, one line
at a time. No cursor, transcript summary, external decoder or hook error log.
"""
from __future__ import annotations

import hashlib
import os
import re
import stat
from itertools import pairwise
from pathlib import Path

from .. import takeover, transcript, usage
from ..config import codex_home
from . import leads

RECENT_SECONDS = 24 * 3600


def _open(path):
    if path.suffix not in (".zst", ".zstd"):
        return path.open("rb")
    from .. import zstdlines
    zstd = zstdlines._py_zstd() if os.environ.get("CCX_ZSTD_DECODER") != "none" else None
    if not zstd:
        raise ValueError("no in-process decoder")
    return zstd.open(path, "rb")


def _lines(f):
    try:
        yield from enumerate(f, 1)
    except EOFError:
        # A zstd writer may still be appending its last frame. Keep the complete lines.
        return


def _records(f, *markers):
    for number, line in f:
        if line.isspace() or (markers and not any(m in line for m in markers)):
            continue
        event = takeover.parse_line(line)
        if not isinstance(event, dict):
            if not line.endswith(b"\n"):
                break  # the writer may still be appending this record
            raise ValueError("unreadable session record")
        yield number, event


def _here(cwd, folders):
    return isinstance(cwd, str) and Path(cwd).is_absolute() and Path(cwd).resolve() in folders


def _codex_files(folders):
    # No limit on start date: resumed sessions stay under their original date.
    skipped, packed = [], []
    yield from usage.codex_rollouts(codex_home(), skipped=skipped, compressed=packed, archived=False)
    for _, _, path in packed:
        yield path
    if skipped:
        raise OSError("incomplete rollout listing")


def _codex(path, f, folders, excluded):
    _, header = next(_records(f))
    meta = header["payload"]
    if header["type"] != "session_meta" or not _here(meta["cwd"], folders):
        return
    sid = meta.get("id") or meta.get("session_id")
    if sid in excluded or meta.get("originator") == "codex_exec" or usage.codex_parent(meta):
        return
    for _, event in _records(f, b'"apply_patch"', b'"FileChange"'):
        payload = event.get("payload") or {}
        if (event.get("type") == "response_item" and payload.get("type") in ("function_call", "custom_tool_call")
                and payload.get("name") == "apply_patch"):
            return sid, True
        if payload.get("type") == "item_completed" and (payload.get("item") or {}).get("type") == "FileChange":
            return sid, True
    return sid, False


def _claude_files(folders):
    for folder in folders:
        for directory in transcript.claude_project_dirs(folder):
            for path in directory.iterdir():
                if path.suffix == ".jsonl":  # subagents are one or more levels deeper
                    yield path


def _claude_user(content):
    """Lead handoffs can also start with a Task heading. Only the ccx marker excludes a turn."""
    from . import takeover_claude
    text = transcript._user_text(takeover_claude._text(content))
    if text:
        return "delegated" if "[ccx sub-task" in text else "main"


def _claude(path, f, folders, excluded):
    from ..context_share import _EDIT_TOOLS
    if path.stem in excluded:
        return
    # The project slug is lossy. Check the first cwd, even in a matching bucket.
    located = main = edit = conversation = False
    for _, event in _records(f, b'"cwd"', b'"user"', b'"assistant"'):
        if not located and event.get("cwd"):
            if not _here(event["cwd"], folders):
                return
            located = True
        if event.get("isSidechain") or event.get("isMeta") or event.get("isCompactSummary"):
            continue
        if event.get("type") not in ("user", "assistant"):
            continue
        conversation = True
        content = (event.get("message") or {}).get("content")
        if not main and event.get("type") == "user":
            kind = _claude_user(content)
            if kind == "delegated":
                return
            main = kind == "main"
        if event.get("type") == "assistant" and isinstance(content, list):
            edit |= any(isinstance(c, dict) and c.get("type") == "tool_use" and
                        c.get("name") in _EDIT_TOOLS for c in content)
        if located and main and edit:
            break
    if located and conversation:
        return path.stem, edit


def _dsh_files(folders):
    from .. import context_share
    for folder in folders:
        yield from context_share._dsh_sessions(folder)


def _dsh(path, f, folders, excluded):
    from ..context_share import _EDIT_TOOLS
    _, header = next(_records(f))
    sid = header.get("id") or path.parent.name
    if (header["type"] != "session" or not _here(header["cwd"], folders)
            or sid in excluded or path.parent.name in excluded):
        return
    edit = False
    for number, event in _records(f, b'"user/message"', b'"tool/call"'):
        data = event.get("data") or {}
        if number <= 12 and event["type"] == "user/message" and any(
                isinstance(c, dict) and "[ccx sub-task" in c.get("text", "") for c in data.get("content", [])):
            return
        if event["type"] == "tool/call" and data.get("name") in _EDIT_TOOLS:
            edit = True
    return sid, edit


READERS = {"codex": (_codex_files, _codex), "claude": (_claude_files, _claude), "dsh": (_dsh_files, _dsh)}


def _read_one(path, read, folders, excluded, now):
    info = path.lstat()
    # The card's clock predates the workbench scan. Sessions can be written during it.
    if not stat.S_ISREG(info.st_mode) or info.st_mtime < now - RECENT_SECONDS:
        return
    with _open(path) as f:
        result = read(path, _lines(f), folders, excluded)
    if result:
        sid, edit = result
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", sid):
            raise ValueError("invalid session id")
        return sid, info.st_mtime, edit


def _short_ids(found):
    """A prefix must differ from both neighbours in the same tool's sorted ID list."""
    widths = dict.fromkeys(found, 8)
    for a, b in pairwise(sorted(found)):
        if a[0] == b[0]:
            width = len(os.path.commonprefix((a[1], b[1]))) + 1
            widths[a] = max(widths[a], width)
            widths[b] = max(widths[b], width)
    labels = {(worker, sid): sid[:width] for (worker, sid), width in widths.items()}
    # UUIDs differing only at the end need all 32 digits. Drop their separators
    # unless another session already uses that compact label.
    used = {(worker, label) for (worker, _), label in labels.items()}
    for (worker, sid), label in labels.items():
        if re.fullmatch(r"[\da-fA-F]{8}(?:-[\da-fA-F]{4}){3}-[\da-fA-F]{12}", label):
            compact = label.replace("-", "")
            if (worker, compact) not in used:
                labels[worker, sid] = compact
    return labels


def collect(cwd: Path, root: Path, now: float, excluded: set[str], *, exclude_session: tuple[str, str] | None = None,
            session_keys: dict[tuple[str, str], str] | None = None):
    folders = takeover.scope(cwd)
    if not folders:
        return [], []
    # A .ccx project may start below the nearest .git, or outside Git.
    # Never widen the scope to a different checkout grouped by the workbench.
    # A one-element scope can mean cwd *is* the checkout root.
    outside_git = len(folders) == 1 and not (folders[0] / ".git").exists()
    if folders[0].is_relative_to(root) and (outside_git or root.is_relative_to(folders[-1])):
        folders = list(dict.fromkeys((folders[0], root)))
    found, incomplete = {}, set()
    for worker in leads():
        try:
            files, read = READERS[worker]
            # Exclude the hook reader by full id before computing unique display prefixes.
            skip = excluded | {exclude_session[1]} if exclude_session and worker == exclude_session[0] else excluded
            for path in files(folders):
                try:
                    if result := _read_one(path, read, folders, skip, now):
                        sid, at, edit = result
                        old = found.get((worker, sid))
                        if not old or old[0] < at:
                            found[worker, sid] = at, edit
                except Exception:  # One unreadable session must not hide its neighbours or leak an exception's text.
                    incomplete.add(worker)
        except Exception:  # Missing reader or failed discovery. The other tools can still report.
            incomplete.add(worker)

    labels = _short_ids(found)
    rows = []
    for (worker, sid), (at, edit) in found.items():
        short = labels[worker, sid]
        if session_keys is not None:
            # Keep hook bookkeeping outside the public rows, even when the hook requests the card.
            session_keys[worker, short] = hashlib.sha256(f"{worker}:{sid}".encode()).hexdigest()
        rows.append({"source": "session", "group": "active", "worker": worker, "session_id": short,
                     "status": "not linked", "title": f"{worker} session", "at": at, "facts": {"edit_call": edit},
                     "run_id": None, "queue_id": None, "next": None})
    return rows, sorted(incomplete)
