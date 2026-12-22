"""Lead-side usage: what the orchestrating agent itself spent, read from each tool's own session logs.

Sub-agent usage is exact (ccx records it per run). The lead's usage is not visible to ccx, so it is read
from the transcripts both tools already keep:

  Claude Code  <CLAUDE_CONFIG_DIR or ~/.claude>/projects/*/<session>.jsonl
               lines type=assistant: message.id, message.model, message.usage (Anthropic buckets),
               timestamp, sessionId. One message may span several lines -> de-duplicated by message.id.
  Codex        <CODEX_HOME or ~/.codex>/sessions/YYYY/MM/DD/rollout-*.jsonl, and archived_sessions/ (#961; codex_rollouts)
               session_meta (payload.id), turn_context (payload.model),
               event_msg payload.type=token_count: info.last_token_usage (per request; cached is a subset
               of input), rate_limits.primary/secondary.used_percent (quota windows).
               Format checked against codex-cli docs/source, not yet against a live file: verify (v0.3).

Sessions that ccx itself started as sub-agents are excluded (their usage is already in the ledger).
"""
from __future__ import annotations

import os
import time
from datetime import datetime
from pathlib import Path

from .config import claude_home, codex_home, load_config, loads_deep_safe
from .runners import usage_dict


def _ts(s: str | None) -> float | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except (ValueError, AttributeError):         # not a time, or not even text
        return None


def _scan_path(d: Path) -> str:
    r"""Windows: a folder near the 260-character limit is listed with the \\?\ prefix (scandir adds "\*" to it,
    and Path.rglob raised WinError 3 on such a folder that plainly exists); elsewhere the path as it is."""
    s = str(d)
    if os.name != "nt" or s.startswith("\\\\") or len(s) < 240:
        return s
    return "\\\\?\\" + os.path.abspath(s)


def walk(root: Path, pattern: str, skipped: list | None = None, compressed: list | None = None):
    """Files under root whose name matches pattern, like root.rglob(pattern), but a folder that cannot be listed —
    removed while walking (a temporary scratchpad's sessions), or too long a path — is skipped and noted in
    `skipped` as (folder, reason) instead of ending the whole walk with FileNotFoundError.
    `compressed` collects (name, mtime, path) of `<match>.zst` files, which are not yielded (codex_events can have
    them decoded, #904), also one that sits next to its plain file: codex_rollouts picks between the two."""
    import fnmatch
    root = Path(root)
    stack = [root]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(_scan_path(d)) as it:
                entries = list(it)
        except OSError as e:
            if skipped is not None and d != root:
                skipped.append((d, "files gone" if isinstance(e, FileNotFoundError) else
                                f"files unreadable ({type(e).__name__})"))
            continue
        subdirs = []
        for e in entries:
            try:
                is_dir = e.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if is_dir:
                subdirs.append(Path(e.path))
            elif fnmatch.fnmatch(e.name, pattern):
                yield Path(_scan_path(Path(e.path)))   # a short folder can still hold a file past the limit
            elif compressed is not None and e.name.endswith(".zst") and fnmatch.fnmatch(e.name[:-4], pattern):
                try:
                    compressed.append((e.name, e.stat().st_mtime,    # Windows: from the listing, no extra call
                                       Path(_scan_path(Path(e.path)))))
                except OSError:
                    pass
        stack.extend(reversed(subdirs))   # folders in listing order, as rglob gave them (callers keep the last)


CODEX_DIRS = ("sessions", "archived_sessions")    # Codex moves a session it archives to the second (#961)
SAME_TIME_S = 2.0    # times this close count as the same (Codex keeps the time when it compresses; FAT keeps 2 s)


def codex_rollouts(home: Path, pattern: str = "rollout-*.jsonl", skipped: list | None = None,
                   compressed: list | None = None, archived: bool = True) -> list[Path]:
    """The one place that finds Codex session files (#904, #961): the plain files matching `pattern` under
    <home>/sessions and, with `archived`, <home>/archived_sessions; the compressed ones go to `compressed` as `walk`
    puts them. One file per session name, sessions/ before archived_sessions/; with `compressed`, of a plain and a
    compressed copy the one changed last (the plain one at the same time, within SAME_TIME_S; when the plain one's time cannot be read,
    the compressed one, which is then read or counted as not read). Without `compressed`, the plain copy as before.
    Only lists the folders and looks at times: nothing is opened or decoded here."""
    plain: dict[str, Path] = {}
    packed: dict[str, tuple] = {}
    for d in CODEX_DIRS if archived else CODEX_DIRS[:1]:
        found: list = []
        for f in walk(Path(home) / d, pattern, skipped, found if compressed is not None else None):
            plain.setdefault(f.name, f)
        for n, m, p in found:
            packed.setdefault(n[:-4], (n, m, p))
    for name, (n, m, p) in packed.items():
        if name in plain:
            try:
                if m <= plain[name].stat().st_mtime + SAME_TIME_S:
                    continue                    # the plain copy is as new: it is read
            except OSError:
                pass
            del plain[name]
        compressed.append((n, m, p))
    return list(plain.values())


def unread_note(n: int) -> str:
    """#904/#961: what a usage number means when `n` Codex session files could not be read."""
    return (f"{n} Codex session file(s) could not be read in full (compressed with no zstd decoder here, damaged, or "
            "too slow), so the Codex numbers leave their usage out and are low") if n else ""


def _recent(files, since: float, skipped: list | None = None):
    """Files changed since `since`; one that cannot be read is noted in `skipped` (see walk)."""
    for f in files:
        try:
            if f.stat().st_mtime >= since:
                yield f
        except OSError as e:
            if skipped is not None:
                skipped.append((f, "files gone" if isinstance(e, FileNotFoundError) else
                                f"files unreadable ({type(e).__name__})"))
            continue


def _in_window(found: list, since: float, exclude: set[str] = frozenset()) -> list[tuple[str, Path]]:
    """(name, path) of the compressed files `walk` collected that a reader of `since` wants: changed since then
    (Codex keeps the file's time when it compresses) and not a ccx sub-run's (id: the name's end)."""
    return [(n, p) for n, m, p in found if m >= since and n.partition(".jsonl")[0][-36:] not in exclude]


def _unread(found: list, since: float, exclude: set[str] = frozenset()) -> list[str]:
    """Names of the compressed session files a reader of `since` would have read (see _in_window), for a reader
    that does not decode them. A count of files, not of missing usage: unopened, a file does not show its parent, so
    a session that a ccx sub-run spawned itself is counted although its usage is already with that run."""
    return [n for n, _ in _in_window(found, since, exclude)]


def _helper_parent(f: Path) -> str | None:
    """The main session a built-in helper's file belongs to: projects/<folder>/<session>/subagents/agent-*.jsonl,
    and a workflow's agents one level deeper, <session>/subagents/workflows/wf_*/agent-*.jsonl."""
    for d in f.parents:
        if d.name == "subagents":
            return d.parent.name
        if d.name == "projects":
            break
    return None


def _lines_holding(data: bytes, marks: tuple):
    """The lines of a session file's bytes that can hold one of `marks` (ASCII), cut as
    `read_text().splitlines()` cuts them, without decoding the rest (#844). A newline byte is never part of a longer
    UTF-8 character, so a piece decoded alone reads as it did in the whole file; a piece splitlines cuts further (a
    raw U+2028) may give back lines without a mark."""
    for raw in data.split(b"\n"):
        for mark in marks:
            if mark in raw:
                yield from raw.decode("utf-8", errors="replace").splitlines()
                break


def _claude_entries(data: bytes):
    """The assistant lines of one Claude session file's bytes, parsed, one at a time."""
    for line in _lines_holding(data, (b'"usage"',)):
        if '"assistant"' not in line or '"usage"' not in line:
            continue
        try:
            e = loads_deep_safe(line)
        except ValueError:
            continue
        if e.get("type") == "assistant":
            yield e


# Everything _claude_file reads of an assistant line, of its message and of that message's usage. A shared read keeps
# no more than this: a field read there and not named here would be missing from a trial's numbers.
_KEPT_LINE = ("sessionId", "isSidechain", "timestamp", "uuid", "requestedModel", "message")
_KEPT_MESSAGE = ("id", "model", "usage")
_KEPT_USAGE = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens",
               "cache_creation")
_KEPT_CACHE = ("ephemeral_1h_input_tokens",)


def _kept(d, keys: tuple):
    """`d` with only `keys`. What is not a table, or would be left empty (an empty one reads differently: a usage
    with nothing in it is no turn), stays as it is."""
    if not isinstance(d, dict):
        return d
    return {k: d[k] for k in keys if k in d} or d


def _slim(e: dict) -> dict:
    """An assistant line cut to what counts, to be held while other files are read (#844): the message text and
    the rest of the line are dropped."""
    e = _kept(e, _KEPT_LINE)
    if "message" in e:
        m = e["message"] = _kept(e["message"], _KEPT_MESSAGE)
        if isinstance(m, dict) and "usage" in m:
            u = m["usage"] = _kept(m["usage"], _KEPT_USAGE)
            if isinstance(u, dict) and "cache_creation" in u:
                u["cache_creation"] = _kept(u["cache_creation"], _KEPT_CACHE)
    return e


def _claude_file(f: Path, since: float, exclude: set[str], msgs: dict[str, dict],
                 skipped: list | None = None, memo: dict | None = None) -> None:
    """`memo` (#844): what counts of each file, kept for a caller that looks at the same files several times."""
    try:
        entries = None if memo is None else memo.get(("claude", f))
        if entries is None:
            entries = _claude_entries(f.read_bytes())       # read here, parsed as the loop below asks
            if memo is not None:
                entries = memo["claude", f] = [_slim(e) for e in entries]
    except OSError as e:
        if skipped is not None:
            skipped.append((f, "files gone" if isinstance(e, FileNotFoundError) else
                            f"files unreadable ({type(e).__name__})"))
        return
    parent = _helper_parent(f)
    for e in entries:
        sid = e.get("sessionId") or f.stem
        if sid in exclude:          # a ccx sub-run (incl. its own built-in helpers): already in the ledger
            continue
        builtin = bool(e.get("isSidechain")) or parent is not None
        m = e.get("message") or {}
        u = m.get("usage") or {}
        t = _ts(e.get("timestamp"))
        if not u or t is None or t < since:
            continue
        cc = u.get("cache_creation") or {}
        key = m.get("id") or e.get("uuid")
        msgs[key] = {"ts": t, "agent": "claude", "role": "builtin" if builtin else "lead",
                     "session": f.stem if builtin else sid,
                     **({"parent": parent} if builtin and parent else {}),
                     **({"workflow": f.parent.name} if parent and f.parent.name.startswith("wf_") else {}),
                     "model": m.get("model") or e.get("requestedModel") or "?",
                     "usage": usage_dict(fresh=u.get("input_tokens", 0) or 0,
                                         write=u.get("cache_creation_input_tokens", 0) or 0,
                                         write_1h=cc.get("ephemeral_1h_input_tokens", 0) or 0,
                                         cached=u.get("cache_read_input_tokens", 0) or 0,
                                         out=u.get("output_tokens", 0) or 0)}


def claude_events(since: float, exclude: set[str], home: Path | None = None,
                  skipped: list | None = None, memo: dict | None = None) -> list[dict]:
    """Every Claude turn since `since`; folders that cannot be listed are noted in `skipped` (see walk)."""
    root = (home or claude_home()) / "projects"
    if not root.exists():
        return []
    msgs: dict[str, dict] = {}
    # main sessions: projects/<folder>/<session>.jsonl; Claude Code's own (built-in) sub-agents:
    # projects/<folder>/<session>/subagents/agent-*.jsonl with isSidechain = true, and a workflow's
    # agents under <session>/subagents/workflows/wf_*/
    for f in _recent(walk(root, "*.jsonl", skipped), since, skipped):
        _claude_file(f, since, exclude, msgs, skipped, memo)
    return list(msgs.values())


def claude_session_events(session: str, home: Path | None = None) -> list[dict]:
    """One Claude conversation and everything it ran itself (built-in helpers, workflow agents), read from only
    that conversation's files."""
    root = (home or claude_home()) / "projects"
    msgs: dict[str, dict] = {}
    for f in session_files(session, home):
        _claude_file(f, 0.0, set(), msgs)
    return list(msgs.values())


def session_files(session: str, home: Path | None = None, skipped: list | None = None) -> list[Path]:
    """A Claude conversation's own file and its helpers' and workflow agents' files, in whichever project folder;
    a folder that cannot be listed is noted in `skipped` (see walk)."""
    root = (home or claude_home()) / "projects"
    out: list[Path] = []
    try:
        with os.scandir(_scan_path(root)) as it:
            entries = list(it)
    except OSError:
        return out
    folders = []
    for e in entries:
        try:
            if e.is_dir():                 # follows a symlinked project folder, as glob("*/...") did
                folders.append(Path(e.path))
        except OSError as err:             # one bad entry does not hide the others
            if skipped is not None:
                skipped.append((Path(e.path), "files gone" if isinstance(err, FileNotFoundError) else
                                f"files unreadable ({type(err).__name__})"))
    for d in folders:
        f = d / f"{session}.jsonl"
        if os.path.isfile(_scan_path(f)):
            out.append(Path(_scan_path(f)))       # opens past the Windows path limit too
        sub = d / session / "subagents"
        if os.path.isdir(_scan_path(sub)):
            out += walk(sub, "*.jsonl", skipped)
    return out


def codex_parent(meta: dict) -> str | None:
    """The thread that spawned this Codex session as a sub-agent (multi_agent), else None."""
    src = meta.get("source")
    if isinstance(src, dict):
        return ((src.get("subagent") or {}).get("thread_spawn") or {}).get("parent_thread_id")
    return None


def codex_children(parent: str, since: float, home: Path | None = None) -> dict[str, dict]:
    """Running usage totals of the sessions `parent` spawned with its own multi_agent tool:
    {child_id: {"input", "cached", "output"}}. Their tokens are not in the parent's reported usage. One started with the
    parent's history has the parent's earlier lines copied into its file, older than its own start: they are only the
    baseline its own usage grows from, as in RolloutFolder (#1644). Unlike there, a counter below that baseline
    began at zero again and is counted in full."""
    keys = {"input": "input_tokens", "cached": "cached_input_tokens", "output": "output_tokens"}
    out = {}
    for f in _recent(codex_rollouts(home or codex_home()), since):
        try:
            with f.open(encoding="utf-8", errors="replace") as fh:
                first = loads_deep_safe(fh.readline() or "{}")
                if codex_parent(first.get("payload") or {}) != parent:
                    continue
                meta = first.get("payload") or {}
                child, start, tot, base = meta.get("id") or f.stem, _ts(meta.get("timestamp")), None, {}
                start = _ts(first.get("timestamp")) if start is None else start
                for line in fh:
                    if '"token_count"' not in line:
                        continue
                    try:
                        row = loads_deep_safe(line)
                        new = ((row.get("payload") or {}).get("info") or {}).get("total_token_usage")
                        if not new:
                            continue
                        new, at = {k: int(new.get(x, 0) or 0) for k, x in keys.items()}, _ts(row.get("timestamp"))
                    except (ValueError, TypeError, AttributeError, OverflowError):
                        continue            # one damaged or too deeply nested line: the file's other lines still count (#1156)
                    if start is not None and at is not None and at < start:
                        base = new                          # the parent's
                        continue
                    if any(new[k] < base.get(k, 0) for k in new):
                        base = {}                           # it counts from zero again: all of it is its own
                    tot = {k: n - base.get(k, 0) for k, n in new.items()}
        except (OSError, ValueError):
            continue
        if tot:
            out[child] = tot
    return out


class RolloutFolder:
    """One Codex session file, fed line by line (plain and compressed files alike): `events` as (ts, session,
    parent, model, fresh, cached, out) and `quota` as (ts, window, window_minutes, used_percent, resets_at).
    Nothing is filtered by excluded sessions; usage is not filtered by time either, quota samples only when
    `quota_since` is given (the plain files' reader, which never looks at older ones).

    Usage = growth of total_token_usage within the file. Summing last_token_usage double counts: Codex repeats
    token_count lines (e.g. rate-limit refreshes), and resumed/forked sessions copy earlier history into the new
    file — those copied lines are older than the file's own session_meta and only set the baseline."""

    def __init__(self, sid: str, quota_since: float | None = None):
        self.sid, self.model, self.quota_since = sid, "?", quota_since
        self.start = self.prev = self.last_seen = self.parent = None
        self.seen_meta = False
        self.events: list[tuple] = []
        self.quota: list[tuple] = []

    def feed(self, line: str) -> None:
        try:
            e = loads_deep_safe(line)
        except ValueError:
            return
        pl = e.get("payload") or {}
        typ = e.get("type")
        t = _ts(e.get("timestamp"))
        if typ == "session_meta":
            start = _ts(pl.get("timestamp"))
            if start is None:
                start = t
            if self.start is not None and start is not None and start < self.start:
                return                        # copied metadata belongs to the inherited history (#1407)
            self.seen_meta = True
            self.sid = pl.get("id") or self.sid
            self.start = start
            self.parent = codex_parent(pl)
        elif typ == "turn_context":
            self.model = pl.get("model") or self.model
        elif typ == "event_msg" and pl.get("type") == "token_count":
            info = pl.get("info") or {}
            tot = info.get("total_token_usage")
            rl = pl.get("rate_limits") or {}
            if t is not None and (self.quota_since is None or t >= self.quota_since):
                for win in ("primary", "secondary"):
                    w = rl.get(win) or {}
                    if w.get("used_percent") is not None:
                        self.quota.append((t, win, w.get("window_minutes"), w.get("used_percent"),
                                           w.get("resets_at")))
            keys = ("input_tokens", "cached_input_tokens", "output_tokens")
            if not tot:                       # older logs: per-request numbers only; skip exact repeats
                last = info.get("last_token_usage") or {}
                if not last:
                    return
                lt = tuple(int(last.get(k, 0) or 0) for k in keys)
                tot = ({k: (self.prev or {}).get(k, 0) + v for k, v in zip(keys, lt)} if lt != self.last_seen
                       else self.prev)
                self.last_seen = lt
                if tot is None:
                    return
            cur = {k: int(tot.get(k, 0) or 0) for k in keys}
            base, self.prev = self.prev, cur
            if self.start is not None and t is not None and t < self.start:
                return                        # inherited history: baseline only
            d = {k: cur[k] - (base or {}).get(k, 0) for k in cur}
            if any(v < 0 for v in d.values()) or not any(d.values()) or t is None:
                return                        # repeat line, or counter reset: nothing new
            self.events.append((t, self.sid, self.parent, self.model,
                                max(0, d["input_tokens"] - d["cached_input_tokens"]), d["cached_input_tokens"],
                                d["output_tokens"]))


def _add_folded(out: list, quota: list, events: list, samples: list, since: float, exclude: set[str]) -> None:
    """A folded file's rows from `since` on, as events and quota samples, without excluded sessions' usage."""
    for t, sid, parent, model, fresh, cached, output in events:
        if t < since or sid in exclude or parent in exclude:
            continue                          # a ccx sub-session's own children are counted with its run
        out.append({"ts": t, "agent": "codex", "role": "builtin" if parent else "lead", "session": sid,
                    **({"parent": parent} if parent else {}),
                    "model": model,
                    "usage": usage_dict(fresh=fresh, cached=cached, out=output)})
    for t, win, minutes, used, resets in samples:
        if t >= since:
            quota.append({"ts": t, "agent": "codex", "window": win, "window_minutes": minutes,
                          "used_percent": used, "resets_at": resets})


def _codex_fold(f: Path, quota_since: float) -> tuple[list, list]:
    """One plain rollout file through RolloutFolder -> (its usage rows, its quota samples from `quota_since` on)."""
    folder = RolloutFolder(f.stem, quota_since)
    for line in _lines_holding(f.read_bytes(), (b'"token_count"', b'"turn_context"', b'"session_meta"')):
        folder.feed(line)
    return folder.events, folder.quota


def codex_events(since: float, exclude: set[str], home: Path | None = None,
                 skipped: list | None = None, unread: list | None = None,
                 compressed: bool = False, memo: dict | None = None) -> tuple[list[dict], list[dict]]:
    """-> (usage events, quota samples); folders that cannot be listed are noted in `skipped` (see walk), and
    compressed session files left out of both in `unread`.

    `compressed` (#904, experimental): also decode the rollout-*.jsonl.zst files in the window, when this machine has
    a decoder; a file not read in full is then still in `unread`, and in `skipped`. Off by default: only commands a
    person waits for ask for it (ccx report, stats --summary, the lead list, trial report), never hooks.

    `memo` (#844): a dict the caller keeps over several calls so each plain file is read and parsed once. Such a call
    gives usage only: no quota samples from the plain files (they depend on `since`)."""
    home = home or codex_home()
    root = home / "sessions"
    if not any((home / d).exists() for d in CODEX_DIRS):
        return [], []
    out, quota = [], []
    if compressed:
        from . import rolloutcache
        compressed = rolloutcache.available()
    found = [] if compressed or unread is not None else None
    for f in _recent(codex_rollouts(home, "rollout-*.jsonl", skipped, found), since, skipped):
        try:
            if memo is None:
                events, samples = _codex_fold(f, since)
            else:
                if ("codex", f) not in memo:
                    memo["codex", f] = _codex_fold(f, float("inf"))      # no sample is that late: usage only
                events, samples = memo["codex", f]
        except OSError:
            continue
        _add_folded(out, quota, events, samples, since, exclude)
    if not compressed:
        if unread is not None:
            unread += _unread(found, since, exclude)
        return out, quota
    from .config import paths
    files = [p for _, p in _in_window(found, since, exclude)]
    for f, rec in rolloutcache.read(root, files, paths().state / "codex-zst-usage"):
        _add_folded(out, quota, rec["events"], rec["quota"], since, exclude)
        if rec["status"] != "ok":
            if unread is not None:
                unread.append(f.name)
            # a Node too old leaves things as they are without a decoder; once anything compressed was read, a file
            # left out makes the numbers partial (a later batch's Node can fail where the first one worked)
            if skipped is not None and (rec["why"] != "no_decoder" or rolloutcache.anything_read()):
                skipped.append((f, "compressed session file not read in full"))
    return out, quota


def has_codex_session(session: str, compressed: bool = False, home: Path | None = None) -> bool:
    """Whether a session file of this id is there; with `compressed`, a .zst one counts unless every one of them was
    left unread for want of a usable decoder (one that is damaged or timed out still counts, as before)."""
    if compressed:
        from . import rolloutcache
        compressed = rolloutcache.available()
    found: list | None = [] if compressed else None
    root = (home or codex_home()) / "sessions"
    if codex_rollouts(root.parent, f"rollout-*{session}.jsonl", None, found):
        return True
    if not found:
        return False
    if rolloutcache.decoded() and rolloutcache.decoder_usable():
        return True
    # Only compressed ones: a Node too old for them says so only when asked to read one.
    from .config import paths
    recs = [r for _, r in rolloutcache.read(root, [p for _, _, p in found], paths().state / "codex-zst-usage")]
    return any(r["why"] != "no_decoder" for r in recs)     # all "no decoder": not read, so not there


def codex_threads(hours: float = 48, limit: int = 15, home: Path | None = None,
                  unread: list | None = None) -> list[dict]:
    """Recent Codex conversations started by a person (desktop app, TUI), newest first, read from the session
    files. `codex agents` would list live ones, but it is an interactive browser (codex-cli 0.164)."""
    root = (home or codex_home()) / "sessions"
    rows = []
    # `unread` counts compressed files by name: headless codex_exec runs, which the list leaves out, are in it
    since, found = time.time() - hours * 3600, None if unread is None else []
    for f in _recent(codex_rollouts(root.parent, compressed=found, archived=False), since):   # a person's live ones
        try:
            with f.open(encoding="utf-8", errors="replace") as fh:
                meta = (loads_deep_safe(fh.readline()) or {}).get("payload") or {}
        except (OSError, ValueError):
            continue
        if meta.get("originator") == "codex_exec":          # headless runs, e.g. ccx's own sub-agents
            continue
        rows.append({"thread": meta.get("id") or f.stem[-36:], "cwd": meta.get("cwd"),
                     "app": meta.get("originator"), "last_active": time.strftime(
                         "%Y-%m-%d %H:%M", time.localtime(f.stat().st_mtime)), "_m": f.stat().st_mtime})
    if unread is not None:
        unread += _unread(found, since)
    rows.sort(key=lambda r: r["_m"], reverse=True)
    return [{k: v for k, v in r.items() if k != "_m"} for r in rows[:limit]]


BUSY_AFTER_USER_S = 90


def thread_activity(thread: str, home: Path | None = None, now: float | None = None) -> dict:
    """Is a person working in this Codex conversation right now? Busy while a turn runs (task_started without
    task_complete after it) or for 90 s after the person's last message. Read from the session file's tail."""
    now = now or time.time()
    root = (home or codex_home()) / "sessions"
    files = sorted(walk(root, f"*{thread}*.jsonl"), key=lambda f: f.stat().st_mtime)
    if not files:
        return {"busy": False, "why": "no session file found"}
    f = files[-1]
    try:
        with f.open("rb") as fh:
            fh.seek(max(0, f.stat().st_size - 400_000))
            lines = fh.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return {"busy": False, "why": "unreadable"}
    started = completed = user = None
    for line in lines:
        if '"event_msg"' not in line:
            continue
        try:
            e = loads_deep_safe(line)
        except ValueError:
            continue
        typ, t = (e.get("payload") or {}).get("type"), _ts(e.get("timestamp"))
        if t is None:
            continue
        if typ == "task_started":
            started = t
        elif typ == "task_complete":
            completed = t
        elif typ == "user_message":
            user = t
    if started and (not completed or completed < started):
        return {"busy": True, "why": "a turn is running"}
    if user and now - user < BUSY_AFTER_USER_S:
        return {"busy": True, "why": f"you wrote {int(now - user)} s ago"}
    return {"busy": False, "why": "idle"}


def lead_events(since: float, exclude: set[str], cfg: dict | None = None,
                unread: list | None = None, compressed: bool = False,
                failed: list | None = None) -> tuple[list[dict], list[dict]]:
    """Every reading tool's lead turns since `since`. A tool whose reader fails is left out and named in `failed`
    as (tool, why), so one broken reader does not take the whole report down (#1199 step 4)."""
    from .metering import billing_config, quota_units
    cfg = load_config() if cfg is None else cfg
    billing_config(cfg)
    from . import sessions
    events, quota = [], []
    for agent in sessions.readable():       # every tool whose adapter reads its own conversations (#1199 step 4)
        try:
            evs, q = sessions.events(agent, since, exclude, unread=unread, compressed=compressed)
        except Exception as e:  # noqa: BLE001 — a reader is the tool's own code: its failure is said, not raised
            why = f"{type(e).__name__}: {e}"[:200]
            if failed is not None:
                failed.append((agent, why))
            else:                   # a caller that keeps no list (ccx context, scripts): said on stderr, never silent
                import sys
                print(f"ccx: {agent} lead usage could not be read ({why}); it is left out", file=sys.stderr)
            continue
        events += evs
        quota += q
    for e in events:
        e["quota_units"] = quota_units(cfg, e["agent"], e["model"], e["usage"])
    return events, quota


def window_usage(agent: str, start: float, end: float | None, exclude: set[str], session: str | None = None) -> dict:
    """Sum of one agent's lead usage between two timestamps (used for A/B self-run samples); only that lead
    conversation when `session` is known."""
    end = end or time.time()
    from . import sessions
    evs = sessions.events(agent, start, exclude)[0]      # a tool whose sessions are not read: none (#1199 step 4)
    tot = usage_dict()
    from .metering import billing_config, quota_units
    cfg = load_config()
    billing = billing_config(cfg)
    units = 0.0
    models: dict[str, int] = {}
    for e in evs:
        if start <= e["ts"] <= end and (not session or session in (e.get("session"), e.get("parent"))):
            for k, v in e["usage"].items():
                tot[k] += v
            models[e["model"]] = models.get(e["model"], 0) + 1
            units += quota_units(cfg, agent, e["model"], e["usage"])
    return {"usage": tot, "model": max(models, key=models.get) if models else None, "messages": sum(models.values()),
            "quota_units": round(units, 6), "billing": {"mode": billing["mode"]}}
