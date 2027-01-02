"""Archive sub-agent sessions so they don't clutter Claude's / Codex's session history.

  Codex   official command: `codex archive <thread>` (and `codex unarchive`), reversible.
  Claude  no archive command: the session transcript (<claude home>/projects/<folder>/<id>.jsonl) is moved to
          <claude home>/ccx-archive/<folder>/ — nothing is deleted, `ccx archive --restore <run>` moves it back.
  dsh     no archive command (0.2.1-rc.3): the session id is added to the desktop app's archived list
          (<DSH_HOME>/storages/workspace.json, global.archivedSessionIds) and taken out again on restore.
  Gemini  no archive command yet: left alone (reported).

One-shot runs (`ccx ask`, `ccx selftest`) are not saved in the first place (--ephemeral /
--no-session-persistence), except where a cap needs the session file (livecap.needs_session; the record says `session_kept`). `sessions.archive` decides when the others go (the user's request, 2026-10-25):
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

import errno
import glob
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
from contextlib import ExitStack, suppress
from pathlib import Path
from typing import NamedTuple

from . import ledger, sessionguard
from .config import Paths, claude_home, load_config
from .memory import append_separator, loads_line, log_lines, read_log_text
from .newname import rename_new as _posix_rename_new
from .agents import bin_argv
from .gitpaths import is_link_or_reparse
from .runners import exe_path, group_flags, kill_tree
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
        self.files = {}          # (tool, session) -> the _Saved file first confirmed, until restored
        self.restoring = {}      # failed session -> sessions in the same restore request
        self.pending_batches = {}  # failed session -> runs with a pending full restore
        self.attempted = set()
        self.legacy_failures = {}
        self.unsure = set()      # Codex sessions whose unarchive failed: it also fails when already brought back by hand
        self.problems = {}       # a failed file check applies to this whole batch
        for e in _entries(p):
            if isinstance(e, dict) and "observed_file_ids" in e:
                self._remember_files(e.get("observed_file_ids"), e.get("file_marks"))
                continue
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
            if e.get("restored") or "restore_failed" in e or target:
                # A successful retry may leave a later archive in place (restore_failed=False).
                active = self.active(previous)
                requested = ({(a, s) for a, s, _ in active if target == [a, s]} if target else
                             self.requested(rid, active))
                remaining = {(agent, sid) for agent, sid, _ in sessions}
                for key in requested - remaining:
                    self.sessions.pop(key, None)
                    self.files.pop(key, None)
                    self.unsure.discard(key)
                    self._settle(key)  # a retry through any run settles this session
                if e.get("restore_failed"):
                    for key in requested & remaining:
                        # Keep earlier successes in a failed batch protected through narrower retries.
                        self.restoring.setdefault(key, set()).update(requested)
                        if not target:
                            self.pending_batches.setdefault(key, set()).add(rid)
                        if key[0] == "codex":
                            self.unsure.add(key)
                if e.get("restored"):
                    if previous.get("archive_failed") or previous.get("archive_deferred"):
                        self.runs[rid] = {**previous, "sessions": []}
                    continue
            else:
                for agent, sid, original in sessions:
                    # Reassigning a dict key alone would leave it at its first archive, not its latest.
                    self.sessions.pop((agent, sid), None)
                    self.sessions[agent, sid] = (rid, original)
                    self.unsure.discard((agent, sid))
                    # Another run may simply reuse this archive. Only an actual archive settles a retry.
                    if isinstance(e.get("reconfirmed"), list) and [agent, sid] in e["reconfirmed"]:
                        self._settle((agent, sid))
                recorded = {(agent, sid) for agent, sid, _ in sessions}
                self.attempted.update(recorded)
                self._remember_failures(e)
                # A retry can omit previously archived sessions (even all of them in old logs).
                # Only a restore releases them. Keep the association without clearing archive_failed.
                sessions = sessions + [s for s in self.active(previous) if (s[0], s[1]) not in recorded]
            # Failed reuse and restore attempts can be the first observation in an older journal.
            self._remember_files(e.get("file_ids"), e.get("file_marks"))
            self.runs[rid] = {**e, "sessions": sessions}

        self.recorded_files = dict(self.files)

    def _remember_files(self, identities, marks) -> None:
        """Keep the first file seen. A later row can only add the mark an older version did not write for it."""
        noted = {tuple(m[:2]): (m[2], m[3]) for m in marks if isinstance(m, list) and len(m) == 4
                 and all(isinstance(x, str) for x in (*m[:2], m[3])) and type(m[2]) is int and m[2] > 0
                 } if isinstance(marks, list) else {}
        if isinstance(identities, list):
            for row in identities:
                if (isinstance(row, list) and len(row) == 4 and all(isinstance(x, str) for x in row[:2])
                        and all(type(x) is int for x in row[2:]) and row[3] and tuple(row[:2]) in self.sessions):
                    key = tuple(row[:2])
                    first = self.files.get(key)
                    if first is None or (not first.digest and first.ino == row[3]):
                        self.files[key] = _Saved(*row[2:], *noted.get(key, ()))

    def file_rows(self, keys) -> dict:
        """The journal fields for these sessions. Marks are apart, so an older ccx still reads the ids."""
        known = [(key, self.files[key]) for key in keys if key in self.files]
        marks = [[*key, f.size, f.digest] for key, f in known if f.digest]
        return {**({"file_ids": [[*key, f.dev, f.ino] for key, f in known]} if known else {}),
                **({"file_marks": marks} if marks else {})}

    def pin_observed(self, p: Paths) -> None:
        """An already archived session can gain a file ID or mark without changing the owner or the retry state."""
        new = {key for key, saved in self.files.items() if self.recorded_files.get(key) != saved}
        owners = {}
        for key in sorted(new):
            owner, _ = self.sessions[key]
            owners.setdefault(owner, []).append(key)
        for rid, observed in owners.items():
            # Old readers require run_id and restore the last session list. Repeat the owner's
            # current list for them. New readers apply only the file IDs, without moving ownership.
            previous = self.runs[rid]
            rows = self.file_rows(observed)
            _record(p, {"run_id": rid, "sessions": self.active(previous), "why": previous.get("why", ""),
                        "observed_file_ids": rows.pop("file_ids"), **rows})
        self.recorded_files.update((key, self.files[key]) for key in new)

    def problem(self, key, original) -> str:
        if key not in self.problems:
            issue = _transcript_problem(*key, original, self.files)
            if issue:
                self.problems[key] = issue
        return self.problems.get(key, "")

    def _settle(self, key: tuple[str, str]) -> None:
        self.restoring.pop(key, None)
        self.pending_batches.pop(key, None)

    def requested(self, run_id: str, sessions: list) -> set[tuple[str, str]]:
        """Finish the original request before including sessions archived by a later retry."""
        active = {(a, s) for a, s, _ in sessions}
        return {key for key in active if run_id in self.pending_batches.get(key, ())} or active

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

    def tried(self, p: Paths, key: tuple[str, str], patience: ledger.Patience) -> bool:
        """A missing workspace is normal only before this session has used it in any run."""
        if key in self.attempted:
            return True
        # Old failures record only the id. Check just the matching runs and keep
        # the retry if the record can no longer tell us which tool failed.
        agent, sid = key
        for rid in self.legacy_failures.get(sid, ()):
            try:
                run = ledger.read_record(p.runs / rid / "run.json", patience=patience)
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
    """One row, whole or not at all: on an error (a full disk) what was written of it is cut off again."""
    log = _log(p)
    log.parent.mkdir(parents=True, exist_ok=True)
    row = (append_separator(log) + json.dumps({**entry, "ts": time.time()}) + "\n").encode("utf-8")
    size = log.stat().st_size if log.exists() else 0
    try:
        with log.open("ab") as f:
            f.write(row)
    except OSError:
        with suppress(OSError):                 # left torn, the next row still starts on its own line
            if log.stat().st_size > size:
                os.truncate(log, size)
        raise


def _not_recorded(p: Paths, e: OSError) -> str:
    return f"the archive record {_log(p)} could not be written ({e})"


def archived_ids(p: Paths, after_run: bool = True) -> set[str]:
    """Runs whose sessions are archived now. after_run=False leaves out those archived by `after_run` (they come
    back by themselves when continued, so they still count as continuable)."""
    return _archived_ids(_ArchiveState(p), after_run)


def _archived_ids(state, after_run=True):
    available = {key for key, (_, original) in state.sessions.items() if not state.problem(key, original)}
    available.difference_update(state.unlisted_dsh())
    return {rid for rid, e in state.runs.items()
            if not e.get("archive_failed") and not e.get("archive_deferred")
            and (after_run or e.get("why") != "after_run")
            and all((agent, sid) in available for agent, sid, _ in e["sessions"])}


NO_TRANSCRIPT = "no transcript (not saved)"


def finished_runs(p: Paths, older_than_h: float = 0, done=None) -> list[str]:
    done = archived_ids(p) if done is None else done
    cutoff = time.time() - older_than_h * 3600
    return [r["run_id"] for r in ledger.rows(p)
            if not r.get("type") and r["run_id"] not in done
            and (not r.get("ephemeral") or str(r.get("label") or "").startswith("discuss:")
                 or r.get("session_kept"))                                # those keep a session
            and not str(r.get("label") or "").startswith("seat:")     # named seats keep their session
            and (r.get("ts") or 0) <= cutoff and (r.get("sessions") or r.get("session_id"))]


class Unreadable(Exception):
    """A run's record is there and cannot be read: which sessions it used is not known."""


def _sessions(p: Paths, run_id: str, patience: ledger.Patience | None = None) -> list[tuple[str, str]]:
    """The sessions of a run's attempts. FileNotFoundError: no such run; Unreadable: its record cannot be read."""
    rec, why = ledger.look_record(p.runs / run_id / "run.json", patience=patience)
    if why == ledger.MISSING:
        raise FileNotFoundError(run_id)
    if why:
        raise Unreadable(ledger.cannot_read(run_id))
    seen, out = set(), []
    for a in ledger.attempts_of(rec):
        sid = a.get("session_id")
        if sid and isinstance(sid, str) and sid not in seen:
            seen.add(sid)
            out.append((next((x for x in (a.get("agent"), rec.get("to")) if x and isinstance(x, str)), None), sid))
    return out


def _claude_transcript(sid: str) -> Path | None:
    from .transcript import claude_session_file
    return claude_session_file(sid, claude_home())


def shelf() -> Path:
    """Where the conversations of Claude Code go that ccx takes out of its list."""
    return claude_home() / "ccx-archive"


def _archive_path(original: Path) -> Path:
    return shelf() / original.parent.name / original.name


def shelved() -> list[Path] | None:
    """Every file and link on the shelf; None when not all of it can be looked at."""
    def fail(e: OSError):
        raise e
    try:
        return [x for at, folders, files in os.walk(shelf(), onerror=fail) for name in (*files, *folders)
                if (x := Path(at, name)) and (name in files or is_link_or_reparse(x))]
    except FileNotFoundError:
        return []
    except OSError:
        return None


def kept_originals() -> list[Path]:
    """What `_retain_transcript` put beside a conversation (eight digits are a date, so a person's)."""
    return sorted(f for top in (shelf(), claude_home() / "projects") for f in top.glob("*/*.jsonl.*.bak")
                  if re.search(r"\.jsonl\.(?![0-9]{8}\.)[a-z0-9_]{8}\.bak\Z", f.name))


def _left_archived(sid: str) -> list[Path]:
    """The original paths of this session's files in ccx-archive. For a session the journal does not know: an archive
    that was cut off, or could not be recorded, after the move (#1473). The folder there names the project folder."""
    return [claude_home() / "projects" / f.parent.name / f.name
            for f in sorted(shelf().glob(f"*/{glob.escape(sid)}.jsonl"))]


def _several(sid: str, left: list[Path]) -> str:
    return (f"failed: {sid} is not in the archive record and has {len(left)} files: "
            f"{', '.join(str(_archive_path(x)) for x in left)}. Keep the right one there, move the others elsewhere and "
            "retry")


def _is_back(key: tuple[str, str], original: str | None, files: dict) -> bool:
    """Is a session the journal calls archived at its own path again, with nothing left in the archive? So after a
    restore that could not be recorded (#1473)."""
    agent, _ = key
    if not (agent == "claude" and original):
        return False
    live, known = Path(original), files.get(key)
    try:
        if os.path.lexists(_archive_path(live)):
            return False
        stamp = _transcript_stamp(live)
        return known is None or _is_saved(live, stamp, known)
    except (OSError, ValueError):
        return False


def _transcript_problem(agent: str, sid: str, original: str | None, files: dict) -> str:
    """An archive can be shared only while it is readable and the live path is absent."""
    if agent == "claude":
        if not original:
            return "no recorded transcript path"
        live = Path(original)
        saved = _archive_path(live)
        try:
            # Older journals only recorded the name. Pin the observed file before opening it.
            stamp = _saved_stamp(saved, files, (agent, sid))
            _check_move(live, saved, stamp)
        except FileNotFoundError:
            return f"no transcript at {saved}. Put the archive back and retry --apply"
        except (OSError, ValueError) as e:
            return f"cannot check {saved}: {e}"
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


def dsh_left() -> tuple[Path | None, Path | None]:
    """(the copy of the desktop app's file from before ccx's last change, the changes that wait until the app is closed)."""
    f, pend = _dsh_files()
    copy = f.with_name(f.name + ".ccx-backup")
    return copy if os.path.lexists(copy) else None, pend if os.path.lexists(pend) else None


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
        from .jsonfile import atomic_json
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
    from .semantic_cli import launch_argv
    try:
        rc, msg = _run(launch_argv([*bin_argv("codex"), verb, sid]))
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return False, str(e)
    return rc == 0, msg or f"exit {rc}"


_Stamp = tuple[int, int, int, int]


def _transcript_stamp(path: Path) -> _Stamp:
    """Detect a replacement or edit during a copy or comparison, independently of matching bytes."""
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode):
        raise OSError(f"no regular transcript at {path}")
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


class _Saved(NamedTuple):
    """What the journal keeps to recognise an archived transcript. The file id alone does not outlive a copy, a restored
    backup or another disk, so the size and a digest of the content at that time are kept with it. The device number
    is written for older versions only: a remount or another Python version can change it for the same file."""
    dev: int
    ino: int
    size: int = 0
    digest: str = ""          # empty: noted by a version without marks, or the file could not be read


MARK_BYTES = 64 * 1024        # read at each end: a clean-up at session start may have to check every archive


def _digest(path: Path, stamp: _Stamp, size: int) -> str:
    """Of the first `size` bytes, which later appends to a transcript leave as they were."""
    with path.open("rb") as f:
        if os.fstat(f.fileno()).st_ino != stamp[1]:
            raise OSError(f"{path} changed while it was read")
        head = f.read(min(size, MARK_BYTES))
        f.seek(max(0, size - MARK_BYTES))
        return hashlib.sha256(head + f.read(min(size, MARK_BYTES))).hexdigest()


def _saved_as(path: Path, stamp: _Stamp) -> _Saved:
    if stamp[2]:
        with suppress(OSError):
            return _Saved(*stamp[:3], _digest(path, stamp, stamp[2]))
    return _Saved(*stamp[:2])


def _is_saved(path: Path, stamp: _Stamp, known: _Saved) -> bool:
    if known.digest:              # a file cut off or overwritten in place keeps its id: the content decides
        return stamp[2] >= known.size and _digest(path, stamp, known.size) == known.digest
    return stamp[1] == known.ino


def _saved_stamp(path: Path, files: dict, key: tuple) -> _Stamp:
    """The archive as it is now, once it is known to be the archived transcript or, if none was noted, noted as it."""
    stamp, known = _transcript_stamp(path), files.get(key)
    if known is None or (stamp[1] == known.ino and not known.digest):
        now = _saved_as(path, stamp)
        if stamp[1] and (known is None or now.digest):
            files[key] = now
        return stamp
    if not _is_saved(path, stamp, known):
        raise OSError(f"archive file changed at {path}. Keep it, put the archived file back and retry. If this is the "
                      "right transcript and nothing is at its original path, copy it there and use --restore")
    return stamp


def _publish_new(src: Path, dst: Path) -> bool:
    """Create dst exclusively. True means it is a hard link and src still needs retiring."""
    if os.name == "nt":
        os.rename(src, dst)  # unlike POSIX rename, this fails if dst exists
        return False
    try:
        _posix_rename_new(src, dst)  # one atomic move, no second name to retire
        return False
    except FileExistsError:
        raise
    except OSError as e:
        if e.errno == errno.EXDEV:
            raise  # a hard link cannot cross volumes either
    os.link(src, dst)
    return True


def _copy_transcript(src: Path, dst: Path, source: _Stamp) -> _Stamp:
    """Publish a complete copy on the destination volume without replacing another file."""
    with tempfile.NamedTemporaryFile(dir=dst.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        shutil.copy2(src, tmp)
        published = _transcript_stamp(tmp)
        if (source[2] != published[2] or not _same_transcript(src, tmp)
                or source != _transcript_stamp(src) or published != _transcript_stamp(tmp)):
            raise OSError("incomplete copy or transcript changed during copy")
        if _publish_new(tmp, dst):
            tmp.unlink()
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
        reservation = os.fstat(f.fileno())
    try:
        os.replace(src, backup)
    except OSError as e:
        # A failed call need not mean the move never took effect. Remove only our empty reservation.
        removed = False
        with suppress(OSError):
            current = backup.lstat()
            if reservation.st_ino and current.st_size == 0 and os.path.samestat(current, reservation):
                backup.unlink()
                removed = True
        if not removed:
            raise OSError(f"{e}. Inspect {backup} and put the original back if {src} is missing") from e
        raise
    return backup


def _put_back_transcript(backup: Path, src: Path) -> str:
    """Undo a failed move without replacing a newly created source."""
    try:
        linked = _publish_new(backup, src)
    except OSError as e:
        return (f"Could not put {backup} back at {src}: {e}. "
                "Check both files and put the original back before retrying.")
    if linked:
        return f"Source back at {src}. Kept the original at {backup}."
    return f"Source back at {src}."


def _check_move(src: Path, dst: Path, expected: _Stamp) -> None:
    """A rename can succeed even though the receiving directory denies read access."""
    if _transcript_stamp(dst)[:2] != expected[:2]:
        raise OSError("destination changed during move")
    with dst.open("rb", buffering=0) as f:
        current = os.fstat(f.fileno())
        if (current.st_dev, current.st_ino) != expected[:2]:
            raise OSError("destination changed during move")
        f.read(1)
    try:
        src.lstat()  # even an identical file can still be in use
    except FileNotFoundError:
        # An open handle can still read the old file after its name has gone or changed.
        if _transcript_stamp(dst)[:2] != expected[:2]:
            raise OSError("destination changed during move")
        return
    raise OSError(f"a file exists at {src}. Check it and {dst} before retrying")


def _recover_move(original: Path, src: Path, source: _Stamp) -> str:
    """Keep late appends but never put an unrelated replacement back at the source."""
    try:
        if not source[1] or _transcript_stamp(original)[:2] != source[:2]:
            raise OSError("cannot verify the moved file")
    except OSError as e:
        return (f"Could not put {original} back at {src}: {e}. "
                "Check both files and put the original back before retrying.")
    return _put_back_transcript(original, src)


def _move_transcript(src: Path, dst: Path, *, restore: bool, files: dict, key: tuple) -> tuple[bool, str]:
    """Archive and restore both refuse conflicting files, even if one appears during the move."""
    def confirmed(stamp: _Stamp, action: str) -> tuple[bool, str]:
        if not restore and stamp[1]:
            files[key] = _saved_as(dst, stamp)
        return True, action

    retry = "--restore" if restore else "--apply"
    moved = f"moved back to {dst}" if restore else f"move {src} -> {dst}"
    conflict = f"failed: conflict at {dst}, not overwritten. Move it aside and retry {retry}"
    try:
        # A restore notes the file even if the live path blocks it.
        try:
            source = _saved_stamp(src, files, key) if restore else _transcript_stamp(src)
        except OSError:
            # Not known as the archived file, but the same bytes are at the live path: nothing is left to decide.
            if not (restore and dst.is_file()):
                raise
            if not os.path.lexists(src):
                return False, (f"failed: nothing at {src}, and {dst} is not the file ccx archived. It was left as it is. "
                               f"If it is the right transcript, copy it to {src} and retry {retry}")
            if not _same_transcript(src, dst):        # the live one may be newer: never copy over it
                return False, (f"failed: {src} is not the file ccx archived, and {dst} is a different one that may be "
                               "newer. Both were left as they are. Compare them, keep a copy of the other one elsewhere, "
                               f"put the right one at both paths and retry {retry}")
            source = _transcript_stamp(src)
        existing = dst.is_file()
        if existing:
            target = _transcript_stamp(dst)
            # A previous link may have succeeded but removing the source failed.
            linked = bool(source[1]) and source[:2] == target[:2]
            if not linked and not _same_transcript(src, dst):
                return False, conflict
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            try:
                linked = _publish_new(src, dst)
            except FileExistsError:
                raise
            except OSError:
                linked = False
                target = _copy_transcript(src, dst, source)
            else:
                if not linked:
                    try:
                        _check_move(src, dst, source)
                    except OSError as e:
                        recovery = _recover_move(dst, src, source)
                        return False, f"failed: {e}. {recovery} Check {dst} and retry {retry}"
                    return confirmed(source, moved)

        def unchanged(path: Path) -> bool:
            if linked:  # appends are safe while both names still identify the original file
                return _transcript_stamp(path)[:2] == source[:2] == _transcript_stamp(dst)[:2]
            return source == _transcript_stamp(path) and target == _transcript_stamp(dst)

        if not unchanged(src):
            return False, f"failed: transcript changed during move. Check {src} and {dst}, then retry {retry}"
        # Move the source aside until we know neither file changed during the rename.
        backup = _retain_transcript(src)
        try:
            _check_move(src, dst, source if linked else target)
            if not unchanged(backup):
                raise OSError("transcript changed during move")
            # A different process can replace dst after any check. A fallback link can then be
            # the last name of the original, just as a copied file can still have an open writer.
            action = f"already at {dst}, not overwritten" if restore and existing else moved
            return confirmed(source if linked else target,
                             f"{action}. Kept the original at {backup}. Check it for later writes")
        except OSError as e:
            recovery = _recover_move(backup, src, source)
            return False, f"failed: {e}. {recovery} Check {dst} and retry {retry}"
    except FileExistsError:
        return False, conflict
    except ValueError:
        # A path in an old journal can be invalid for the host. Keep the other sessions' results.
        return False, f"failed: invalid transcript path. Check the archive record before retrying {retry}"
    except OSError as e:
        return False, f"failed: {e}. Check {src} and {dst}, then retry {retry}"


@guarded
def archive(p: Paths, run_ids: list[str] | None, apply: bool = False, why: str = "", *,
            startup: bool = False, older_than_h: float = 0) -> dict:
    rows, failed, archived = [], [], 0
    state = _ArchiveState(p)
    named = run_ids is not None and why != "after_run"
    # Select and apply under the same guard. A fresh replay would forget a failed precheck.
    if run_ids is None or why == "after_run":
        done_ids = _archived_ids(state)
        if apply:
            state.pin_observed(p)
        if run_ids is None:
            run_ids = finished_runs(p, older_than_h, done_ids)
            if startup:
                run_ids = [rid for rid in run_ids if state.runs.get(rid, {}).get("tries", 0) < AUTO_TRIES]
        else:
            run_ids = [rid for rid in run_ids if rid not in done_ids]
    if not run_ids:
        return {"applied": apply, "runs": 0, "sessions": [], "failed": [], "archived": 0,
                "note": "" if apply else "dry run: add --apply"}
    retry = state.unsure | state.unlisted_dsh() | {key for key, (_, original) in state.sessions.items()
                                                   if _is_back(key, original, state.files)}
    # Do not undo any part of a pending restore through another run sharing its sessions.
    protected = set().union(*state.restoring.values()) if startup else set()
    # Keep the original path for restore even when a retry skips a successful move.
    handled = {key: (rid, True, original) for key, (rid, original) in state.sessions.items() if key not in retry}
    patience = ledger.Patience()          # one for all: the archive lock is held meanwhile, and a resume waits for it
    known = {}                            # one run's own end: only who else works in its sessions counts
    if why == "after_run":
        with suppress(FileNotFoundError, Unreadable):
            known = {rid: _sessions(p, rid, patience) for rid in run_ids}
    busy, unread, quiet = running_sessions(p, patience, {sid for used in known.values() for _, sid in used})
    stopped = ""
    for run_id in dict.fromkeys(run_ids):
        try:
            sessions = known[run_id] if run_id in known else _sessions(p, run_id, patience)
        except FileNotFoundError:
            continue
        except Unreadable as e:
            rows.append({"run_id": run_id, "agent": None, "session": None, "action": f"{e}: left alone"})
            if named and apply:
                failed.append(rows[-1])          # asked for by name and not done
            continue
        deferred = [list(key) for key in sessions if key in protected]
        if deferred:
            sessions = [key for key in sessions if key not in protected]
            if not sessions:
                continue
        if any(sid in busy for _, sid in sessions):
            rows.extend({"run_id": run_id, "agent": agent, "session": sid,
                         "action": "session is running: left alone"} for agent, sid in sessions)
            continue
        if unread:                               # #1634: that run may be working in one of these; next time
            rows.extend({"run_id": run_id, "agent": agent, "session": sid,
                         "action": "; ".join(map(ledger.cannot_read, unread)) + ", so whether this session is in use is not known: "
                                   "left alone"} for agent, sid in sessions)
            continue
        previous = state.runs.get(run_id, {})
        done, errors, reconfirmed, moved = [], {}, [], []
        for agent, sid in sessions:
            ok, original, fresh = False, None, True
            if (agent, sid) in handled:       # auto-continued runs share a session: archive it once
                fresh = False
                first, ok, original = handled[(agent, sid)]
                action = "already archived" if first == run_id else f"same session as {first}: handled there"
                if ok and (problem := state.problem((agent, sid), original)):
                    ok = False
                    handled[agent, sid] = first, False, original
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
                    fresh = msg != "already so"
                    if msg == NO_DSH_WORKSPACE:
                        if not state.tried(p, (agent, sid), patience):
                            rows.append({"run_id": run_id, "agent": agent, "session": sid, "action": msg})
                            continue
                        msg = "workspace.json is missing. Retry --apply when it is available"
                    action += (" -> " + ("ok" if msg in ("ok", "already so") else msg)) if ok else f" -> failed: {msg}"
            elif agent == "claude":
                src = _claude_transcript(sid)
                left = [] if src else _left_archived(sid)
                if len(left) > 1:
                    action = _several(sid, left)
                elif left:                    # moved earlier, and that was not recorded: what is missing is the record
                    original = str(left[0])
                    problem = _transcript_problem(agent, sid, original, state.files)
                    ok = apply and not problem
                    action = (("failed: " if apply else "") + problem if problem else
                              f"already at {_archive_path(left[0])}, not recorded until now")
                elif not src:
                    action = ("failed: " if apply else "") + NO_TRANSCRIPT
                else:
                    dst = _archive_path(src)
                    action = f"move {src} -> {dst}"
                    original = str(src)
                    if apply:
                        ok, action = _move_transcript(src, dst, restore=False, files=state.files,
                                                      key=(agent, sid))
            else:
                rows.append({"run_id": run_id, "agent": agent, "session": sid,
                             "action": f"{agent}: no archive command, left alone"})
                continue
            if ok and (agent, sid) not in handled and (agent, sid) in state.restoring:
                reconfirmed.append([agent, sid])
            handled.setdefault((agent, sid), (run_id, ok, original))
            row = {"run_id": run_id, "agent": agent, "session": sid, "action": action}
            rows.append(row)
            if apply and ok:
                done.append([agent, sid, original])
                if fresh:
                    moved.append((row, original))
                    state.problems.pop((agent, sid), None)    # it was looked at before this move
            elif apply:
                errors[sid] = agent
                failed.append(row)
        if apply:                                # also with nothing to archive: the run is settled, not listed again
            entry = {"run_id": run_id, "sessions": done}
            if why:
                entry["why"] = why
            entry.update(state.file_rows(sessions))
            if reconfirmed:
                entry["reconfirmed"] = reconfirmed
            if deferred:
                entry["archive_deferred"] = deferred  # does not consume a startup retry
            if errors:
                # Keep the old id list for readers and record the tool for retries from other runs.
                entry.update(archive_failed=list(errors), failed_agents=errors,
                             tries=previous.get("tries", 0) + int(startup))
            elif (previous and not previous.get("archive_failed")
                  and previous.get("archive_deferred", []) == deferred
                  and [s for s in state.active(previous) if (s[0], s[1]) not in protected] == done
                  and retry.isdisjoint(sessions)  # record a fresh confirmation for all runs sharing it
                  and previous.get("why", "") == why):
                state.pin_observed(p)
                continue                     # explicit retry of a run already archived the same way
            try:
                _record(p, entry)
            except OSError as e:
                # An unrecorded session could not be found again. Later runs would only fail the same way.
                stopped = _not_recorded(p, e)
                failed += _undo_moves(run_id, moved, rows, state, stopped)
                break
            archived += bool(done and not errors and not deferred)
            state.recorded_files.update((key, state.files[key]) for key in sessions if key in state.files)
    return {"applied": apply, "runs": len(run_ids), "sessions": rows, "failed": failed, "archived": archived,
            **({"unreadable_runs": unread + quiet} if unread or quiet else {}),
            "note": f"stopped: {stopped}" if stopped else "" if apply else "dry run: add --apply"}


def _undo_moves(run_id: str, moved: list, rows: list, state: _ArchiveState, why: str) -> list[dict]:
    """The run's archive could not be recorded: put what it just moved back. Returns its failed rows."""
    if not moved:
        rows.append({"run_id": run_id, "agent": None, "session": None, "action": f"failed: {why}. Retry --apply"})
        return rows[-1:]
    for row, original in moved:
        ok, action = _unarchive(row["agent"], row["session"], original, state.files)
        row["action"] = f"failed: {why}. " + (f"Not archived ({action}). Retry --apply" if ok else
                                              f"It could not be put back either ({action})")
    return [row for row, _ in moved]


@guarded
def restore(p: Paths, run_id: str) -> dict:
    state = _ArchiveState(p)
    out = _restore(p, state, run_id) if state.active(state.runs.get(run_id, {})) else None
    try:
        sessions = _sessions(p, run_id)
    except (FileNotFoundError, Unreadable):
        sessions = []
    lost = [r for agent, sid in sessions if (r := _restore_unrecorded(state, run_id, agent, sid))]
    if not out and not lost:
        raise FileNotFoundError(f"run {run_id} is not archived")
    out = out or {"run_id": run_id, "restored": [], "failed": []}
    for r in lost:
        out["restored"] += r["restored"]
        out["failed"] += r["failed"]
    return out


def _restore_unrecorded(state: _ArchiveState, run_id: str | None, agent: str, sid: str) -> dict | None:
    """Put back a Claude session that is in ccx-archive although the journal does not know it. The journal needs no
    row for that: it never called the session archived."""
    left = _left_archived(sid) if agent == "claude" and (agent, sid) not in state.sessions else []
    if not left or _claude_transcript(sid):
        return None
    ok, action = (False, _several(sid, left)) if len(left) > 1 else _unarchive(agent, sid, str(left[0]), {})
    row = [{"session": sid, "action": action}]
    return {"run_id": run_id, "restored": row if ok else [], "failed": [] if ok else row}


def _unarchive(agent: str, sid: str, original: str | None, files: dict) -> tuple[bool, str]:
    if agent == "codex":
        ok, msg = _codex("unarchive", sid)
        return ok, "codex unarchive -> " + ("ok" if ok else f"failed: {msg}")
    if agent == "dsh":
        ok, msg = dsh_mark(sid, archived=False)
        if msg == NO_DSH_WORKSPACE:
            msg = "workspace.json is missing. Retry --restore when it is available"
        return ok, ("dsh desktop: removed from archivedSessionIds" if ok and msg in ("ok", "already so")
                    else f"dsh desktop: {msg}")
    if agent == "claude" and original:
        dst = Path(original)
        if _is_back((agent, sid), original, files):
            return True, f"already at {dst}"
        return _move_transcript(_archive_path(dst), dst, restore=True, files=files, key=(agent, sid))
    return False, f"{agent}: cannot restore this session"


def _restore(p: Paths, state: _ArchiveState, run_id: str, only: tuple[str, str] | None = None) -> dict:
    last = state.runs.get(run_id, {})
    sessions = state.active(last)
    if not sessions:
        raise FileNotFoundError(f"run {run_id} is not archived")
    out, failed, remaining = [], [], []
    requested = {only} if only else state.requested(run_id, sessions)
    for agent, sid, original in sessions:
        if (agent, sid) not in requested:
            remaining.append([agent, sid, original])
            continue
        ok, action = _unarchive(agent, sid, original, state.files)
        (out if ok else failed).append({"session": sid, "action": action})
        if not ok:
            remaining.append([agent, sid, original])
    if remaining:
        entry = {**last, "sessions": remaining, "restore_failed": bool(failed)}
        for name in ("file_ids", "file_marks"):
            entry.pop(name, None)
        entry.update(state.file_rows([(a, sid) for a, sid, _ in remaining]))
        if only:
            entry["restore_session"] = list(only)
        else:
            entry.pop("restore_session", None)
    else:
        entry = {"run_id": run_id, "restored": True}
    try:
        _record(p, entry)
    except OSError as e:          # what came back stays; a retry finds it at its own path and records that
        failed.append({"session": None, "action": f"failed: {_not_recorded(p, e)}, so ccx still counts this run as "
                                                  "archived. Retry --restore"})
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
    # Stop retrying permanently missing sessions after AUTO_TRIES attempts.
    return archive(p, None, apply=True, startup=True, older_than_h=hours)["archived"]


KEEP_LABELS = ("discuss:", "review:", "seat:", "quota-probe", "selftest")   # their own lifetimes: left as they are


def mode(p: Paths) -> str:
    """sessions.archive: after_run (default) | hours | off."""
    return str((load_config(p).get("sessions") or {}).get("archive", "after_run") or "after_run")


def is_final(record: dict) -> bool:
    """Nothing more will be done in this run's session: judged by the lead, or done and checked."""
    from .assessment import check_status, given_up, positive_self_report, review_status
    if review_status(record) == "owed" and not given_up(record):
        return False                       # the fix of what a later review finds goes on in this session
    v = record.get("verdict") or {}
    if v and not v.get("soft"):
        return True
    from .coverage import reviewed_ok
    if (record.get("state") != "finished" or not record.get("ok")
            or not (record.get("kind") == "ok" or (record.get("kind") == "ok_self_checked" and reviewed_ok(record)))):
        return False                       # quota, timeout, stop, kill, blocked, failed check, review issues ...
    res = record.get("result") or {}
    if (not isinstance(res, dict) or res.get("status") != "done"
            or review_status(record) not in ("passed", "missing", "skipped", "not-independent", "part")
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
    if not record.get("session_id"):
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
    return _restore_unrecorded(state, None, agent or "claude", session)


def start_resumed(p, record, publish):
    """Serialize resume startup when possible; a busy archive must not fail work."""
    if not record.get("session_id"):
        publish()
        return
    with ExitStack() as scope:
        try:
            scope.enter_context(sessionguard.lock(p))
        except TimeoutError:
            record["archive_restore_lock_timeout"] = True
            # Fall back to the original unsynchronized, best-effort restore.
            # Nested bring_back/restore guards must not wait for the same lock
            # again. Restore the thread-local state even when publish fails.
            held = getattr(sessionguard._held, "paths", set())
            sessionguard._held.paths = held | {p.state.resolve()}
            scope.callback(setattr, sessionguard._held, "paths", held)
        if record.get("session_id"):
            try:
                bring_back(p, record["session_id"], agent=record.get("agent") or record.get("to"))
            except Exception:  # preserve the resume's existing best-effort restoration
                pass
        publish()
