"""Archive sub-agent sessions so they don't clutter Claude's / Codex's session history.

  Codex   official command: `codex archive <thread>` (and `codex unarchive`), reversible.
  Claude  no archive command: the session transcript (<claude home>/projects/<folder>/<id>.jsonl) is moved to
          <claude home>/ccx-archive/<folder>/ — nothing is deleted, `ccx archive --restore <run>` moves it back.
  dsh     no archive command (0.2.1-rc.3): the session id is added to the desktop app's archived list
          (<DSH_HOME>/storages/workspace.json, global.archivedSessionIds) and taken out again on restore.
  Gemini  no archive command yet: left alone (reported).

One-shot runs (`ccx ask`, `ccx selftest`) are never saved in the first place (--ephemeral /
--no-session-persistence). `sessions.archive` decides when the others go (the user's request, 2026-10-25):
  after_run (default)  as soon as a run's result is final: done and checked (its --check passed, or it checked
                       itself), or judged by `ccx verify`. Anything that may still be continued stays: a quota,
                       timeout, stop, kill, blocked or failed check; named seats; discussions and reviews. A session
                       archived this way is put back by itself when it is continued (`ccx resume`, the next task in
                       the auto-continue window): codex unarchive / the transcript moved back.
  hours                only `sessions.auto_archive_hours` after the run, at session start (the old behaviour)
  off                  never by itself
At session start, finished runs older than `sessions.auto_archive_hours` (default 2, 0 = off) are archived in both
after_run and hours modes; `ccx archive` does it on demand.
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import tempfile
import time
from contextlib import suppress
from pathlib import Path

from . import ledger
from .config import Paths, claude_home, load_config
from .memory import loads_line, log_lines, read_log_text
from .runners import bin_argv, exe_path, group_flags, kill_tree
from .sessionguard import guarded, running_sessions

COMMAND_TIMEOUT_S = 30
AUTO_TRIES = 3                # failed attempts per run before the session-start clean-up leaves it alone
DSH_LIST = "dsh-list"         # the session's location in the archive journal
NO_DSH_WORKSPACE = "not applicable: no desktop workspace file (the desktop app was never opened here)"


def _log(p: Paths) -> Path:
    return p.state / "archived.jsonl"


def _entries(p: Paths) -> list[dict]:
    f = _log(p)
    if not f.exists():
        return []
    out = []
    for line in log_lines(read_log_text(f)):      # a bad byte spoils only its own line (#1017)
        try:
            out.append(loads_line(line))
        except json.JSONDecodeError:
            continue
    return out


class _ArchiveState:
    """Replay the journal in append order. A session can belong to several runs, but has only one location."""

    def __init__(self, p: Paths):
        self.runs = {}
        self.sessions = {}
        self.restoring = {}      # sessions involved in an unfinished restore, including ones already put back
        self.attempted = set()
        self.legacy_failures = {}
        self.unsure = set()      # Codex sessions whose unarchive failed: it also fails when already brought back by hand
        for e in _entries(p):
            if not isinstance(e, dict) or not isinstance(e.get("run_id"), str):
                continue
            rid = e["run_id"]
            sessions = e.get("sessions") or []  # old run-only markers are still complete
            if not isinstance(sessions, list) or not all(
                    isinstance(s, list) and len(s) == 3 and isinstance(s[0], str) and isinstance(s[1], str)
                    and (s[2] is None or isinstance(s[2], str)) for s in sessions):
                continue
            previous = self.runs.pop(rid, {})
            target = e.get("restore_session")
            if e.get("restored") or e.get("restore_failed") or target:
                # A full restore names only the run. A partial one lists just the sessions still archived.
                remaining = {(agent, sid) for agent, sid, _ in sessions}
                for agent, sid, _ in previous.get("sessions", []):
                    if target and target != [agent, sid]:
                        continue  # a continuation tried only this one session
                    if (agent, sid) not in remaining:
                        self.sessions.pop((agent, sid), None)
                        self.unsure.discard((agent, sid))
                    elif agent == "codex":
                        self.unsure.add((agent, sid))
                if e.get("restored"):
                    self.restoring.pop(rid, None)
                    if previous.get("archive_failed"):  # restoring the successes didn't settle these failures
                        self.runs[rid] = {**previous, "sessions": []}
                    continue
                self.restoring.setdefault(rid, set()).update((a, s) for a, s, _ in previous.get("sessions", []))
            else:
                self.restoring.pop(rid, None)
                for agent, sid, original in sessions:
                    # Reassigning a dict key alone would leave it at its first archive, not its latest.
                    self.sessions.pop((agent, sid), None)
                    self.sessions[agent, sid] = (rid, original)
                    self.unsure.discard((agent, sid))
                recorded = {(agent, sid) for agent, sid, _ in sessions}
                self.attempted.update(recorded)
                self._remember_failures(e)
                # A retry can omit previously archived sessions (even all of them in old logs).
                # Only a restore releases them. Keep the association without clearing archive_failed.
                sessions = sessions + [s for s in self.active(previous) if (s[0], s[1]) not in recorded]
            self.runs[rid] = {**e, "sessions": sessions}

    def active(self, entry: dict) -> list:
        """Resolve paths from the latest archive, including archives made by another run."""
        return [[agent, sid, self.sessions[agent, sid][1]] for agent, sid, _ in entry.get("sessions", [])
                if (agent, sid) in self.sessions]

    def _remember_failures(self, entry: dict) -> None:
        failures = entry.get("archive_failed")
        if not isinstance(failures, list):
            return
        agents = entry.get("failed_agents")
        for sid in failures:
            if not isinstance(sid, str):
                continue
            agent = agents.get(sid) if isinstance(agents, dict) else None
            if isinstance(agent, str) and agent:
                self.attempted.add((agent, sid))
            else:
                self.legacy_failures.setdefault(sid, set()).add(entry["run_id"])

    def tried(self, p: Paths, key: tuple[str, str]) -> bool:
        """A missing workspace is normal only before this session has used it in any run."""
        if key in self.attempted:
            return True
        # Old failures record only the id. Check just the matching runs and keep
        # the retry if the record can no longer tell us which tool failed.
        agent, sid = key
        for rid in self.legacy_failures.get(sid, ()):
            try:
                run = ledger.load_run(p, rid)
            except (OSError, ValueError, RecursionError):
                return True
            owners = [a.get("agent") or run.get("to") for a in ledger.attempts_of(run)
                      if a.get("session_id") == sid]
            if not owners or agent in owners or not all(isinstance(owner, str) and owner for owner in owners):
                return True
        return False

    def unlisted_dsh(self) -> set[tuple[str, str]]:
        """Check the desktop list once per batch. Keep restore associations even when it is missing."""
        keys = {key for key, (_, original) in self.sessions.items() if original == DSH_LIST}
        if not keys:
            return set()
        f, pend = _dsh_files()
        try:
            _, _, ids = _dsh_workspace(f)
            pending = _dsh_pending(pend) or {}
        except (OSError, ValueError, RecursionError):
            return keys
        listed = (set(ids) | set(pending.get("add", []))) - set(pending.get("remove", []))
        return {key for key in keys if key[1] not in listed}


def _record(p: Paths, entry: dict) -> None:
    _log(p).parent.mkdir(parents=True, exist_ok=True)
    with _log(p).open("a", encoding="utf-8") as f:
        f.write(json.dumps({**entry, "ts": time.time()}) + "\n")


def archived_ids(p: Paths, after_run: bool = True) -> set[str]:
    """Runs whose sessions are archived now. after_run=False leaves out those archived by `after_run` (they come
    back by themselves when continued, so they still count as continuable)."""
    state = _ArchiveState(p)
    available = {key for key, (_, original) in state.sessions.items() if not _transcript_problem(key[0], original)}
    available.difference_update(state.unlisted_dsh())
    return {rid for rid, e in state.runs.items()
            if not e.get("archive_failed") and (after_run or e.get("why") != "after_run")
            and all((agent, sid) in available for agent, sid, _ in e["sessions"])}


def finished_runs(p: Paths, older_than_h: float = 0) -> list[str]:
    done = archived_ids(p)
    cutoff = time.time() - older_than_h * 3600
    return [r["run_id"] for r in ledger.rows(p)
            if not r.get("type") and r["run_id"] not in done
            and (not r.get("ephemeral") or str(r.get("label") or "").startswith("discuss:"))  # those keep a session
            and not str(r.get("label") or "").startswith("seat:")     # named seats keep their session
            and (r.get("ts") or 0) <= cutoff and (r.get("sessions") or r.get("session_id"))]


def _sessions(p: Paths, run_id: str) -> list[tuple[str, str]]:
    rec = ledger.load_run(p, run_id)
    seen, out = set(), []
    for a in rec.get("attempts", []):
        sid = a.get("session_id")
        if sid and sid not in seen:
            seen.add(sid)
            out.append((a.get("agent") or rec["to"], sid))
    return out


def _claude_transcript(sid: str) -> Path | None:
    from .transcript import claude_session_file
    return claude_session_file(sid, claude_home())


def _archive_path(original: Path) -> Path:
    return claude_home() / "ccx-archive" / original.parent.name / original.name


def _transcript_problem(agent: str, original: str | None) -> str:
    """An archive can be shared only while it is readable and the live path is absent."""
    if agent == "claude":
        if not original:
            return "no recorded transcript path"
        live = Path(original)
        saved = _archive_path(live)
        try:
            if not stat.S_ISREG(saved.lstat().st_mode):
                return f"no regular transcript at {saved}. Put the archive back and retry --apply"
            with saved.open("rb", buffering=0) as f:
                f.read(1)
        except FileNotFoundError:
            return f"no transcript at {saved}. Put the archive back and retry --apply"
        except (OSError, ValueError) as e:
            return f"cannot check {saved}: {e}"
        try:
            live.lstat()  # even an identical file can still be in use
        except FileNotFoundError:
            return ""
        except (OSError, ValueError) as e:
            return f"cannot check {live}: {e}"
        return f"left {live} and {saved} untouched. Check both, move the live file aside and retry --apply"
    return ""


def _run(argv: list[str]) -> tuple[int, str]:
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                            errors="replace", stdin=subprocess.DEVNULL, **group_flags())
    try:
        stdout, stderr = proc.communicate(timeout=COMMAND_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        # Kill the tree while the .cmd wrapper is still alive. Never call
        # communicate again: even a failed tree kill must not leave the worker
        # waiting on an inherited pipe. Timeout output is discarded.
        try:
            kill_tree(proc.pid)
        finally:
            proc.kill()
            proc.wait(timeout=COMMAND_TIMEOUT_S)
        return -1, f"archive command timed out after {COMMAND_TIMEOUT_S}s"
    else:
        proc.stdout.close()
        proc.stderr.close()
        return proc.returncode, (stdout or stderr).strip()[-300:]


def dsh_desktop_open() -> bool:
    """Is the DeepSeek Harness desktop app running? (CCX_DSH_DESKTOP=open|closed overrides, for tests.)"""
    forced = os.environ.get("CCX_DSH_DESKTOP")
    if forced in ("open", "closed"):
        return forced == "open"
    try:
        if os.name == "nt":
            r = subprocess.run([exe_path("tasklist"), "/FI", "IMAGENAME eq DeepSeek Harness.exe", "/NH"], capture_output=True,
                               text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=20)
            return "deepseek harness" in r.stdout.lower()
        r = subprocess.run(["pgrep", "-f", "DeepSeek Harness"], capture_output=True, stdin=subprocess.DEVNULL,
                           timeout=20)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False                       # can't tell: write it (at worst the app writes its own copy back)


def _dsh_files() -> tuple[Path, Path]:
    from .agents.dsh import dsh_home
    f = dsh_home() / "storages" / "workspace.json"
    return f, f.with_name(f.name + ".ccx-pending.json")


def _dsh_pending(pend: Path) -> dict | None:
    try:
        q = json.loads(pend.read_text(encoding="utf-8"))
        if not isinstance(q, dict) or not any(k in q for k in ("add", "remove")):
            raise ValueError("expected an archive queue")
        for key in ("add", "remove"):
            ids = q.get(key, [])
            if not isinstance(ids, list) or not all(isinstance(sid, str) for sid in ids):
                raise ValueError(f"expected a list of session ids for {key}")
        return q
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError) as e:
        raise ValueError(f"could not read {pend}: {e} (left as it is: fix or move it, then try again)") from e


def dsh_mark(sid: str, archived: bool) -> tuple[bool, str]:
    """DeepSeek Harness has no archive command (0.2.1-rc.3). Its desktop app keeps the archived list in
    <DSH_HOME>/storages/workspace.json, global.archivedSessionIds (what its own archiveSession / unarchiveSession
    change). Add or remove only this one session id: the file is backed up first (workspace.json.ccx-backup) and
    replaced atomically; nothing else in it is touched.
    While the desktop app is open it keeps that list in memory and writes it back on its next change, dropping
    what ccx wrote (checked 2026-10-25). So then the change is queued next to the file (workspace.json.ccx-pending.json,
    shared by every hub) and written by the first ccx call that finds the app closed (dsh_flush)."""
    f, pend = _dsh_files()
    try:
        f.stat()
    except FileNotFoundError:
        return False, NO_DSH_WORKSPACE
    except OSError as e:
        return False, f"could not read {f}: {e}"
    desktop_open = dsh_desktop_open()
    try:
        q = _dsh_pending(pend)
    except ValueError as e:
        return False, str(e)
    if desktop_open:
        from .relay_state import atomic_json
        if q is None:
            q = {"add": [], "remove": []}
        keep, drop = ("add", "remove") if archived else ("remove", "add")
        q[drop] = [x for x in q.get(drop, []) if x != sid]
        q[keep] = [*[x for x in q.get(keep, []) if x != sid], sid]
        try:
            atomic_json(pend, q)
        except OSError as e:
            return False, f"could not queue it in {pend}: {e}"
        # closing its window is not enough: it stays in the tray, still running (seen 2026-10-25)
        return True, ("queued: the desktop app is running; written once it is quit (closing its window leaves it "
                      "in the tray: quit it there)")
    if q is not None:                      # anything still queued from when it was open goes in first
        ok, msg = _apply_pending(pend, q)
        if not ok:
            return False, msg
    return _dsh_write({sid} if archived else set(), set() if archived else {sid})


def dsh_flush() -> str:
    """Write what was queued while the desktop app was open, if it is closed now. Returns what happened."""
    _, pend = _dsh_files()
    try:
        pend.stat()  # Skip the desktop process check when there is no queue. Read only after that check.
    except FileNotFoundError:
        return ""
    except OSError as e:
        return f"could not read {pend}: {e} (left as it is: fix or move it, then try again)"
    if dsh_desktop_open():
        return ""
    try:
        q = _dsh_pending(pend)
    except ValueError as e:
        return str(e)
    if q is None:
        return ""
    return _apply_pending(pend, q)[1]


def _apply_pending(pend: Path, q: dict) -> tuple[bool, str]:
    ok, msg = _dsh_write(set(q.get("add", [])), set(q.get("remove", [])))
    if ok:
        pend.unlink(missing_ok=True)
    return ok, msg


def _dsh_workspace(f: Path) -> tuple[str, dict, list[str]]:
    raw = f.read_text(encoding="utf-8")
    data = json.loads(raw)
    settings = data.get("global") if isinstance(data, dict) else None
    ids = settings.get("archivedSessionIds") if isinstance(settings, dict) else None
    if not isinstance(ids, list) or not all(isinstance(sid, str) for sid in ids):
        raise ValueError("expected a list of session ids in global.archivedSessionIds (another dsh version?)")
    return raw, data, ids


def _dsh_write(add: set[str], remove: set[str]) -> tuple[bool, str]:
    from .ledger import replace
    f, _ = _dsh_files()
    try:
        raw, data, ids = _dsh_workspace(f)
    except (OSError, ValueError, RecursionError) as e:
        return False, f"could not read {f}: {e}"
    new = [x for x in ids if x not in remove] + sorted(x for x in add if x not in ids and x not in remove)
    if new == ids:
        return True, "already so"
    ids[:] = new
    try:
        f.with_name(f.name + ".ccx-backup").write_text(raw, encoding="utf-8")
        tmp = f.with_name(f.name + f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")   # as dsh writes it
        replace(tmp, f)
    except OSError as e:
        return False, f"could not write {f}: {e}"
    return True, "ok"


def _codex(verb: str, sid: str) -> tuple[bool, str]:
    try:
        rc, msg = _run([*bin_argv("codex"), verb, sid])
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    return rc == 0, msg or f"exit {rc}"


def _transcript_stamp(path: Path) -> tuple[int, int, int, int]:
    """Detect a replacement or edit during a copy or comparison, independently of matching bytes."""
    st = path.lstat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def _publish_new(private: Path, dst: Path) -> None:
    """Publish a private sibling without replacing a file created in the meantime."""
    if os.name == "nt":
        os.rename(private, dst)  # unlike POSIX rename, this fails if dst exists
    else:
        os.link(private, dst)
        with suppress(OSError):
            private.unlink()


def _copy_transcript(src: Path, dst: Path) -> tuple[int, int, int, int]:
    """Publish a complete copy on the destination volume without replacing another file."""
    with tempfile.NamedTemporaryFile(dir=dst.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        shutil.copy2(src, tmp)
        published = _transcript_stamp(tmp)
        _publish_new(tmp, dst)
        return published
    except OSError:
        with suppress(OSError):  # a locked fragment has a private name, never a session's .jsonl
            tmp.unlink()
        raise


def _same_transcript(src: Path, dst: Path) -> bool:
    """A previous copy may have stopped halfway. Neither timestamps nor equal sizes prove it finished."""
    with src.open("rb") as saved, dst.open("rb") as live:
        while chunk := saved.read(64 * 1024):
            if live.read(len(chunk)) != chunk:
                return False
        return not live.read(1)


def _retain_transcript(src: Path) -> Path:
    """Reserve a private sibling that a later archive of this session will never replace."""
    with tempfile.NamedTemporaryFile(dir=src.parent, prefix=src.name + ".", suffix=".bak", delete=False) as f:
        backup = Path(f.name)
    try:
        os.replace(src, backup)
    except OSError:
        with suppress(OSError):
            backup.unlink()  # empty reservation
        raise
    return backup


def _move_transcript(src: Path, dst: Path, *, restore: bool) -> tuple[bool, str]:
    """Archive and restore both refuse conflicting files, even if one appears during the move."""
    retry = "--restore" if restore else "--apply"
    moved = f"moved back to {dst}" if restore else f"move {src} -> {dst}"
    conflict = f"failed: conflict at {dst}, not overwritten. Move it aside and retry {retry}"
    try:
        if not src.is_file() or src.is_symlink():
            return False, f"failed: no regular transcript at {src}"
        source = _transcript_stamp(src)
        existing = dst.is_file()
        linked = False
        if existing:
            target = _transcript_stamp(dst)
            linked = src.samefile(dst)  # a previous link succeeded but removing the source failed
            if dst.is_symlink() or (not linked and not _same_transcript(src, dst)):
                return False, conflict
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            try:
                if os.name == "nt":
                    os.rename(src, dst)
                    return True, moved
                # POSIX rename can overwrite dst. A link publishes the same inode exclusively,
                # so a writer with the file already open keeps appending to the archived file.
                os.link(src, dst)
            except FileExistsError:
                raise
            except OSError:
                target = _copy_transcript(src, dst)
            else:
                linked = True

        def unchanged(path: Path) -> bool:
            if linked:  # appends are safe while both names still identify the original file
                return _transcript_stamp(path)[:2] == source[:2] == _transcript_stamp(dst)[:2]
            return source == _transcript_stamp(path) and target == _transcript_stamp(dst)

        if not unchanged(src):
            return False, f"failed: transcript changed during move. Check {src} and {dst}, then retry {retry}"
        # Move the source aside until we know neither file changed during the rename.
        backup = _retain_transcript(src)
        try:
            if not unchanged(backup):
                raise OSError("transcript changed during move")
            if not linked and not restore:  # a copy cannot receive late writes to the original
                return True, f"{moved}. Kept the original at {backup} for later writes"
            if not linked and existing:  # an already live transcript can keep changing
                return True, f"already at {dst}, not overwritten. Kept the archive at {backup}"
            backup.unlink()  # an ordinary copy needs no lasting backup
        except OSError as e:
            try:
                _publish_new(backup, src)
            except OSError as rollback:
                return False, (f"failed: {e}. Could not put {backup} back at {src}: {rollback}. "
                               f"Check both files and put the backup back before retrying {retry}")
            return False, f"failed: {e}. Source kept at {src}. Check {dst} and retry {retry}"
    except FileExistsError:
        return False, conflict
    except OSError as e:
        return False, f"failed: {e}"
    return True, moved


@guarded
def archive(p: Paths, run_ids: list[str], apply: bool = False, why: str = "", *, startup: bool = False) -> dict:
    rows, failed, archived = [], [], 0
    state = _ArchiveState(p)
    retry = state.unsure | state.unlisted_dsh()
    # An older run can share a session just restored by another run. Leave both alone until
    # the partial restore finishes, even if a missing archive makes the run look eligible.
    protected = set()
    if startup:
        for rid, keys in state.restoring.items():
            if state.active(state.runs[rid]):
                protected.update(keys)
    # Keep the original path for restore even when a retry skips a successful move.
    handled = {key: (rid, True, original) for key, (rid, original) in state.sessions.items() if key not in retry}
    busy = running_sessions(p)
    for run_id in dict.fromkeys(run_ids):
        try:
            sessions = _sessions(p, run_id)
        except FileNotFoundError:
            continue
        if not protected.isdisjoint(sessions):
            continue
        if any(sid in busy for _, sid in sessions):
            rows.extend({"run_id": run_id, "agent": agent, "session": sid,
                         "action": "session is running: left alone"} for agent, sid in sessions)
            continue
        previous = state.runs.get(run_id, {})
        done, errors = [], {}
        for agent, sid in sessions:
            ok, original = False, None
            if (agent, sid) in handled:       # auto-continued runs share a session: archive it once
                first, ok, original = handled[(agent, sid)]
                action = "already archived" if first == run_id else f"same session as {first}: handled there"
                if ok and (problem := _transcript_problem(agent, original)):
                    ok = False
                    action = ("failed: " if apply else "") + problem
                elif apply and not ok:
                    action += " (failed)"
            elif agent == "codex":
                action = f"codex archive {sid}"
                if apply:
                    ok, msg = _codex("archive", sid)
                    action += " -> ok" if ok else f" -> failed: {msg}"
            elif agent == "dsh":
                action = f"dsh desktop: add {sid} to archivedSessionIds"
                original = DSH_LIST
                if apply:
                    ok, msg = dsh_mark(sid, archived=True)
                    if msg == NO_DSH_WORKSPACE:
                        if not state.tried(p, (agent, sid)):
                            rows.append({"run_id": run_id, "agent": agent, "session": sid, "action": msg})
                            continue
                        msg = "workspace.json is missing. Retry --apply when it is available"
                    action += (" -> " + ("ok" if msg in ("ok", "already so") else msg)) if ok else f" -> failed: {msg}"
            elif agent == "claude":
                src = _claude_transcript(sid)
                if not src:
                    action = ("failed: " if apply else "") + "no transcript (not saved)"
                else:
                    dst = _archive_path(src)
                    action = f"move {src} -> {dst}"
                    original = str(src)
                    if apply:
                        ok, action = _move_transcript(src, dst, restore=False)
            else:
                rows.append({"run_id": run_id, "agent": agent, "session": sid,
                             "action": f"{agent}: no archive command, left alone"})
                continue
            handled.setdefault((agent, sid), (run_id, ok, original))
            row = {"run_id": run_id, "agent": agent, "session": sid, "action": action}
            rows.append(row)
            if apply and ok:
                done.append([agent, sid, original])
            elif apply:
                errors[sid] = agent
                failed.append(row)
        if apply:                                # also with nothing to archive: the run is settled, not listed again
            entry = {"run_id": run_id, "sessions": done}
            if why:
                entry["why"] = why
            if errors:
                # Keep the old id list for readers and record the tool for retries from other runs.
                entry.update(archive_failed=list(errors), failed_agents=errors,
                             tries=previous.get("tries", 0) + int(startup))
            elif (previous and not previous.get("archive_failed") and state.active(previous) == done
                  and retry.isdisjoint(sessions)  # record a fresh confirmation for all runs sharing it
                  and previous.get("why", "") == why):
                continue                     # explicit retry of a run already archived the same way
            else:
                archived += bool(done)
            _record(p, entry)
    return {"applied": apply, "runs": len(run_ids), "sessions": rows, "failed": failed, "archived": archived,
            "note": "" if apply else "dry run: add --apply"}


@guarded
def restore(p: Paths, run_id: str) -> dict:
    return _restore(p, _ArchiveState(p), run_id)


def _restore(p: Paths, state: _ArchiveState, run_id: str, only: tuple[str, str] | None = None) -> dict:
    last = state.runs.get(run_id, {})
    sessions = state.active(last)
    if not sessions:
        raise FileNotFoundError(f"run {run_id} is not archived")
    out, failed, remaining = [], [], []
    for agent, sid, original in sessions:
        if only and (agent, sid) != only:
            remaining.append([agent, sid, original])
            continue
        if agent == "codex":
            ok, msg = _codex("unarchive", sid)
            action = "codex unarchive -> " + ("ok" if ok else f"failed: {msg}")
        elif agent == "dsh":
            ok, msg = dsh_mark(sid, archived=False)
            if msg == NO_DSH_WORKSPACE:
                msg = "workspace.json is missing. Retry --restore when it is available"
            action = ("dsh desktop: removed from archivedSessionIds" if ok and msg in ("ok", "already so")
                      else f"dsh desktop: {msg}")
        elif agent == "claude" and original:
            dst = Path(original)
            src = _archive_path(dst)
            ok, action = _move_transcript(src, dst, restore=True)
        else:
            ok, action = False, f"{agent}: cannot restore this session"
        (out if ok else failed).append({"session": sid, "action": action})
        if not ok:
            remaining.append([agent, sid, original])
    if remaining:
        entry = {**last, "sessions": remaining, "restore_failed": bool(failed)}
        if only:
            entry["restore_session"] = list(only)
        else:
            entry.pop("restore_session", None)
        _record(p, entry)
    else:
        _record(p, {"run_id": run_id, "restored": True})
    return {"run_id": run_id, "restored": out, "failed": failed}


@guarded
def auto(p: Paths) -> int:
    """Quiet housekeeping at session start: archive finished runs older than sessions.auto_archive_hours."""
    try:
        dsh_flush()                        # what was queued while the dsh desktop app was open
    except Exception:  # noqa: BLE001 — never break session start
        pass
    hours = float((load_config(p).get("sessions") or {}).get("auto_archive_hours", 2) or 0)
    if hours <= 0 or mode(p) == "off":
        return 0
    current = _ArchiveState(p).runs
    # a session that is gone for good would fail at every session start: after a few tries only `ccx archive` retries
    ids = [rid for rid in finished_runs(p, older_than_h=hours) if current.get(rid, {}).get("tries", 0) < AUTO_TRIES]
    return archive(p, ids, apply=True, startup=True)["archived"] if ids else 0


KEEP_LABELS = ("discuss:", "review:", "seat:", "quota-probe", "selftest")   # their own lifetimes: left as they are


def mode(p: Paths) -> str:
    """sessions.archive: after_run (default) | hours | off."""
    return str((load_config(p).get("sessions") or {}).get("archive", "after_run") or "after_run")


def is_final(record: dict) -> bool:
    """Nothing more will be done in this run's session: judged by the lead, or done and checked."""
    v = record.get("verdict") or {}
    if v and not v.get("soft"):
        return True
    from .assessment import check_status, positive_self_report, review_status
    from .coverage import reviewed_ok
    if (record.get("state") != "finished" or not record.get("ok")
            or not (record.get("kind") == "ok" or (record.get("kind") == "ok_self_checked" and reviewed_ok(record)))):
        return False                       # quota, timeout, stop, kill, blocked, failed check, review issues ...
    res = record.get("result") or {}
    if (not isinstance(res, dict) or res.get("status") != "done"
            or review_status(record) not in ("passed", "missing", "skipped", "not-independent")
            or record.get("stop_requested") or record.get("max_usd")):
        return False
    check = record.get("check")
    if check is not None:
        return check_status(record) in ("passed", "self_checked", "weak")
    return positive_self_report(res.get("verification"))


@guarded
def after_run(p: Paths, record: dict) -> dict | None:
    """sessions.archive = after_run: archive a run's session the moment its result is final. Best effort."""
    if os.environ.get("CCX_NO_AUTO_ARCHIVE") == "1" or mode(p) != "after_run":
        return None
    if record.get("ephemeral") or str(record.get("label") or "").startswith(KEEP_LABELS) or not is_final(record):
        return None
    if record["run_id"] in archived_ids(p) or not record.get("session_id"):
        return None
    result = archive(p, [record["run_id"]], apply=True, why="after_run")
    return result if result["archived"] else None


@guarded
def bring_back(p: Paths, session: str | None, agent: str | None = None) -> dict | None:
    """Before a run continues `session`: if it is archived, put it back (codex unarchive / move the transcript)."""
    if not session:
        return None
    state = _ArchiveState(p)
    # A later failed restore of another run does not own this session. Use its latest archive.
    for key, (run_id, _) in reversed(state.sessions.items()):
        if key[1] == session and (not agent or key[0] == agent):
            return _restore(p, state, run_id, only=key)
    return None
