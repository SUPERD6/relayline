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
    except (ValueError, AttributeError):         # not a time, or not even text
        return None


def codex_headless(meta: dict) -> bool:
    """A `codex exec` run (ccx's own sub-agents among them), not a person's session. The header says
    `originator: codex_exec`, unless the run was started from inside the Codex desktop app: it inherits the app's
    originator ("Codex Desktop") and only `source: exec` tells it apart (#1537)."""
    return meta.get("originator") == "codex_exec" or meta.get("source") == "exec"


def codex_parent(meta: dict) -> str | None:
    """The thread that spawned this Codex session as a sub-agent (multi_agent), else None."""
    src = meta.get("source")
    if isinstance(src, dict):
        return ((src.get("subagent") or {}).get("thread_spawn") or {}).get("parent_thread_id")
    return None


class RolloutFolder:
    """One Codex session file, fed line by line (plain and compressed files alike): `events` as (ts, session,
    parent, model, fresh, cached, out) and `quota` as (ts, window, window_minutes, used_percent, resets_at).
    Nothing is filtered by excluded sessions; usage is not filtered by time either, quota samples only when
    `quota_since` is given (the plain files' reader, which never looks at older ones).

    Usage = growth of the session's running total within the file. Summing the last requests double counts: Codex
    repeats these lines (e.g. rate-limit refreshes), and resumed/forked sessions copy earlier history into the new
    file — those copied lines are older than the file's own session_meta and only set the baseline. A session whose first
    own total is below that baseline counts from zero. A turn that was cut short has its requests in the file, but no
    running total after them: `close`, once the whole file was fed, adds what the requests come to on top of the totals.

    `gaps`: usage that is there but could not be read (#1564), as [time of the first such line, of the last, of the
    running total that made up for it or None]; from -inf to inf for a line without a time. `in_gap` says for
    which windows `events` are not what was used."""

    def __init__(self, sid: str, quota_since: float | None = None):
        self.sid, self.model, self.quota_since = sid, "?", quota_since
        self.start = self.prev = self.last_seen = self.parent = None
        self.seen_meta = False
        self.events: list[tuple] = []
        self.quota: list[tuple] = []
        self.gaps: list[list] = []
        self.gap: list | None = None      # the one since the last running total
        self.copied = False               # the last running total was the inherited history's
        # what this session itself used: by its running totals (then by all, see `close`), by its requests one by one
        self.own, self.asked = ({"input": 0, "cached": 0, "output": 0} for _ in range(2))
        self.asked_at = None
        self.lost_base = False            # ... in the inherited history: where this session's own usage starts is unknown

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
        elif (model := codex_log.turn_model(e)) is not None:
            self.model = model or "?"
        elif used := codex_log.request(e):
            if self.start is None or t is None or t >= self.start:
                self.asked = {k: n + used[k] for k, n in self.asked.items()}
                self.asked_at = t
        elif typ == "event_msg" and (count := codex_log.token_count(pl)):
            cur, last = count
            if t is not None and (self.quota_since is None or t >= self.quota_since):
                from ..metering import is_finite_num as known
                for win, used, minutes, resets in codex_log.rate_windows(pl) or ():
                    if known(used):                        # a percent in another form is not one (quota.py counts it)
                        self.quota.append((t, win, minutes if known(minutes) else None, used, resets if known(resets) else None))
            inherited = self.start is not None and t is not None and t < self.start
            if cur == {} or (cur is None and last == {}):
                if self.gap is None:
                    self.gap = [float("inf"), float("-inf"), None]
                    self.gaps.append(self.gap)
                self.gap[:2] = [float("-inf"), float("inf")] if t is None else [min(self.gap[0], t), max(self.gap[1], t)]
                self.lost_base |= inherited
                return
            if cur is not None:
                if self.gap is not None:
                    self.gap[2] = t             # a total without a time makes up for nothing: its growth is dropped
                    self.gap = None
                if self.lost_base and not inherited:       # the growth since the last total is not all this session's
                    self.gaps.append([float("-inf"), float("inf"), None] if t is None else [t, t, None])
                    base = cur
                else:
                    base = self.prev
                self.lost_base = False
            else:                             # older logs: per-request numbers only; skip exact repeats
                if last is None or last == self.last_seen:
                    return
                self.last_seen, base = last, self.prev
                cur = {k: (base or {}).get(k, 0) + v for k, v in last.items()}
            if self.copied and not inherited and base and any(cur[k] < base.get(k, 0) for k in cur):
                base = {}                 # it began at zero, not where the copied history ended
            self.prev, self.copied = cur, inherited
            if inherited:
                return                        # inherited history: baseline only
            d = {k: cur[k] - (base or {}).get(k, 0) for k in cur}
            if any(v < 0 for v in d.values()) or not any(d.values()):
                return                        # repeat line, or counter reset: nothing new
            self._used(t, d)

    def _used(self, t: float | None, d: dict) -> None:
        self.own = {k: n + d[k] for k, n in self.own.items()}
        if t is not None:
            self.events.append((t, self.sid, self.parent, self.model, max(0, d["input"] - d["cached"]), d["cached"],
                                d["output"]))

    def close(self) -> "RolloutFolder":
        """Once the whole file was fed (see above). Each request is in one of the two counts or in both, so the larger
        one holds, never their sum."""
        if self.asked["input"] + self.asked["output"] > self.own["input"] + self.own["output"]:
            self._used(self.asked_at, {k: max(0, n - self.own[k]) for k, n in self.asked.items()})
        return self


def in_gap(gaps: list, start: float, end: float = float("inf")) -> bool:
    """Whether what was used between the two times is not known (RolloutFolder.gaps): a gap that falls in the window
    and is not made up for in it, or one that began before the window and is made up for inside it (the growth is dated
    then, and part of it was used earlier)."""
    return any(first <= end and last >= start and (made_up is None or made_up > end)
               or first < start and made_up is not None and start <= made_up <= end for first, last, made_up in gaps)
