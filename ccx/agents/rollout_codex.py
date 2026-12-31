"""What one Codex session file says about usage and quota, folded line by line. ccx/usage.py reads the plain files with it,
ccx/rolloutcache.py the compressed ones; the words of the lines are in codex_log.py."""
from __future__ import annotations

from datetime import datetime

from ..config import loads_deep_safe
from . import codex_log


def _ts(s: str | None) -> float | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except (ValueError, AttributeError, OverflowError, OSError):         # not a time, not even text, or a year no clock here counts from
        return None


def codex_headless(meta: dict) -> bool:
    """A `codex exec` run (ccx's own sub-agents among them), not a person's session. The header says
    `originator: codex_exec`, unless the run was started from inside the Codex desktop app: it inherits the app's
    originator ("Codex Desktop") and only `source: exec` tells it apart (#1537)."""
    return meta.get("originator") == "codex_exec" or meta.get("source") == "exec"


def codex_parent(meta: dict) -> str | None:
    """The thread that spawned this Codex session as a sub-agent (multi_agent), else None. Codex's own reviews and
    compactions say only the kind (`"subagent": "review"`), not whose they are."""
    at = meta.get("source")
    for key in ("subagent", "thread_spawn", "parent_thread_id"):
        at = at.get(key) if isinstance(at, dict) else None
    return at if isinstance(at, str) else None


def codex_spawned(meta: dict) -> bool:
    """A session Codex opened itself (a sub-agent, its own review), not one a person talks in; `codex_parent` says
    whose it is, where the header does."""
    source = meta.get("source")
    return isinstance(source, dict) and bool(source.get("subagent"))


class RolloutFolder:
    """One Codex session file, fed line by line (plain and compressed files alike): `events` as (ts, session,
    parent, model, fresh, cached, out) and `quota` as (ts, window, window_minutes, used_percent, resets_at).
    Nothing is filtered by excluded sessions; usage is not filtered by time either, quota samples only when
    `quota_since` is given (the plain files' reader, which never looks at older ones).

    Usage = growth of the session's running total within the file. Summing the last requests double counts: Codex
    repeats these lines (e.g. rate-limit refreshes), and resumed/forked sessions copy earlier history into the new
    file — those copied lines are older than the file's own session_meta and only set the baseline. A session whose first
    own total is below that baseline counts from zero. Codex writes each request before the total that has it in (its
    source, 0.153, 0.164 and main of 2026-12-26: core/src/session/turn.rs), and a turn that was cut short leaves requests
    without one: those count by themselves, each at its own time (`_settle`).

    One file can hold a second session (#2327): what comes after its header is that session's. `parts` keeps them apart,
    as {(session, parent): (`own`, `gaps`)}; `sid`, `parent`, `own` and `gaps` are the last one's.

    `gaps`: usage that is there but could not be read (#1564), as [time of the first such line, of the last, of the
    running total that made up for it or None]; from -inf to inf for a line without a time. `in_gap` says for
    which windows `events` are not what was used."""

    def __init__(self, sid: str, quota_since: float | None = None):
        self.model, self.quota_since = "?", quota_since
        self.start = self.prev = self.last_seen = None
        self.seen_meta = False
        self.events: list[tuple] = []
        self.quota: list[tuple] = []
        self.parts: dict[tuple, tuple[dict, list[list]]] = {}
        self._turn_to(sid, None)
        self.gap: list | None = None      # the one since the last running total
        self.copied = False               # the last running total was the inherited history's
        self.ends: list[dict] = []        # the running totals that sessions before this one in the file ended at,
        self.unsure = False               # ... and whether this one goes on from one of them is not known yet
        self.asked: list[tuple] = []      # (time, model, usage) of its requests since its last running total
        self.lost_base = False            # ... in the inherited history, or the session's before: where this session's own usage starts is unknown

    def _turn_to(self, sid: str, parent: str | None) -> None:
        self.own, self.gaps = self.parts.setdefault((sid, parent), ({"input": 0, "cached": 0, "output": 0}, []))
        self.sid, self.parent = sid, parent

    def _next_session(self) -> None:
        """Another session's header: what was asked for before it is the earlier one's, whatever total comes next."""
        end = self.prev or dict.fromkeys(self.own, 0)
        self.ends += [end, {k: n + sum(used[k] for _, _, used in self.asked) for k, n in end.items()}]
        self.close()
        self.unsure, self.copied = True, False
        self.lost_base |= self.gap is not None
        self.gap, self.last_seen, self.model = None, None, "?"

    def _began_at(self, cur: dict, last: dict | None, whole: bool) -> dict:
        """What the running total was when this session began, from its first own one: the counter goes on from where a
        session before it ended, with or without the requests that were cut short there, or began again at zero. Its own
        requests say it when all could be read (`whole`), else what the total was before the last request; without that, or
        when it fits none, the largest end it can have grown from."""
        if cur in self.ends:
            return cur                        # written again: nothing new
        if self.asked and whole:
            return {k: n - sum(used[k] for _, _, used in self.asked) for k, n in cur.items()}
        before = {k: n - last[k] for k, n in cur.items()} if last else cur
        if last and (before in self.ends or not any(before.values())):
            return before
        return max((end for end in self.ends if all(before[k] >= n for k, n in end.items())), key=lambda x: sum(x.values()), default={})

    def lost(self) -> list[tuple[str, str | None, list]]:
        """(session, parent, gaps) of each session in the file that has usage which could not be read."""
        return [(sid, parent, gaps) for (sid, parent), (_, gaps) in self.parts.items() if gaps]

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
            sid, parent = pl.get("id") or self.sid, codex_parent(pl)
            who = sid, self.parent if parent is None and sid == self.sid else parent      # its header again, without it
            if not self.seen_meta:                # what is before the first header is that session's too
                self.parts = {who: (self.own, self.gaps)}
            elif who != (self.sid, self.parent):
                self._next_session()
            self._turn_to(*who)
            self.seen_meta, self.start = True, start
        elif (model := codex_log.turn_model(e)) is not None:
            self.model = model or "?"
        elif (used := codex_log.request(e)) is not None:
            if self.start is None or t is None or t >= self.start:
                if used:
                    self.asked.append((t, self.model, used))
                else:
                    self._unread(t)
        elif typ == "event_msg" and (count := codex_log.token_count(pl)):
            cur, last = count
            if t is not None and (self.quota_since is None or t >= self.quota_since):
                from ..metering import is_finite_num as known
                for win, used, minutes, resets in codex_log.rate_windows(pl) or ():
                    if known(used):                        # a percent in another form is not one (quota.py counts it)
                        self.quota.append((t, win, minutes if known(minutes) else None, used, resets if known(resets) else None))
            inherited = self.start is not None and t is not None and t < self.start
            if cur == {} or (cur is None and last == {}):
                self._unread(t)
                self.lost_base |= inherited
                return
            if cur is not None:
                again = cur == self.prev or cur in self.ends
                whole = self.gap is None
                if not whole and not (again and self.unsure and not inherited):      # an earlier session's says nothing of this one's
                    self.gap[2] = t             # a total without a time makes up for nothing: its growth is dropped
                    self.gap = None
                if self.lost_base and not inherited and (last != cur or again):       # the growth since the last total is not all this session's
                    self.gaps.append([float("-inf"), float("inf"), None] if t is None else [t, t, None])
                    base = cur
                    self.unsure = False
                elif self.lost_base and not inherited:     # the first request itself is the total: nothing was before it
                    base, self.unsure = {}, False
                else:
                    self.unsure = self.unsure and not inherited
                    base = self._began_at(cur, last, whole) if self.unsure else self.prev
                self.lost_base = False
            else:                             # older logs: per-request numbers only; skip exact repeats
                if last is None or last == self.last_seen:
                    return
                self.last_seen, base = last, self.prev
                cur = {k: (base or {}).get(k, 0) + v for k, v in last.items()}
            if self.copied and not inherited and base and (any(cur[k] < base.get(k, 0) for k in cur) or last == cur != base):
                base = {}                 # it began at zero, not where the copied history ended
            d = {k: cur[k] - (base or {}).get(k, 0) for k in cur}
            self.prev, self.copied = cur, inherited or self.copied and not any(d.values())      # written again: still that
            self.unsure = self.unsure and not any(d.values())
            if inherited:
                return                        # inherited history: baseline only
            if any(d.values()):               # else a repeated line: nothing new
                self._settle(t, d)

    def _unread(self, t: float | None) -> None:
        if self.gap is None:
            self.gap = [float("inf"), float("-inf"), None]
            self.gaps.append(self.gap)
        self.gap[:2] = [float("-inf"), float("inf")] if t is None else [min(self.gap[0], t), max(self.gap[1], t)]

    def _settle(self, t: float | None, d: dict) -> None:
        """Count the growth `d` of the running total and the requests before it, once: the requests as they are, what
        else the total grew by at its own time. Requests that come to more than the growth are not all in it (or the
        counter went back): they count by themselves."""
        rest = {k: n - sum(used[k] for _, _, used in self.asked) for k, n in d.items()}
        for at, model, used in [*self.asked, *([(t, self.model, rest)] if min(rest.values()) >= 0 else [])]:
            for k in self.own:
                self.own[k] += used[k]
            if at is not None and any(used.values()):
                self.events.append((at, self.sid, self.parent, model, max(0, used["input"] - used["cached"]),
                                    used["cached"], used["output"]))
        self.asked = []

    def close(self) -> "RolloutFolder":
        """Once the whole file was fed: the requests after the last running total."""
        if self.asked:
            self._settle(None, {"input": -1, "cached": 0, "output": 0})
        return self


def in_gap(gaps: list, start: float, end: float = float("inf")) -> bool:
    """Whether what was used between the two times is not known (RolloutFolder.gaps): a gap that falls in the window
    and is not made up for in it, or one that began before the window and is made up for inside it (the growth is dated
    then, and part of it was used earlier)."""
    return any(first <= end and last >= start and (made_up is None or made_up > end)
               or first < start and made_up is not None and start <= made_up <= end for first, last, made_up in gaps)
