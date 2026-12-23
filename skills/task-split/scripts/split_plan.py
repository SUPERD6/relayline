#!/usr/bin/env python3
"""task-split: how big should each piece be, and is this split any good — with numbers.

Standalone: Python 3.11+ standard library only.

Model (citations in ../references/method.md):
  p(t)    = 1 / (1 + (t / h50) ** beta)          METR: success falls logistically in log task length
  cost(n) = n * (o + t) * attempts(p)             o = per-piece overhead (brief, startup, review, handoff)
  checkable pieces: retry a failed piece (<= 3 tries)  -> success compounds mildly
  NOT checkable:    one shot each                      -> P(all) = p(t) ** n  (errors compound!)
  pick n that minimises expected cost per successful task, with every piece at p >= target.
  plan check: DAG waves, critical path, Brent bound T_w <= W/w + S, file clashes, size flags.

Usage:
  split_plan.py size  --minutes 240 [--rung codex:gpt-6.1-sol:medium] [--overhead delegated|self|<min>]
                      [--not-checkable] [--lanes 3]
  split_plan.py check plan.json [--lanes 3] [--table en|zh]   # --table: the split table the person sees
  split_plan.py template            # prints an example plan.json
  split_plan.py record --rung R --minutes 30 --ok 1   # calibrate the horizon from a verified outcome
  split_plan.py show
"""
from __future__ import annotations

import argparse
import errno
import json
import math
import sys
from pathlib import Path

try:
    import tomllib
except ImportError:  # pragma: no cover
    sys.exit("task-split needs Python 3.11+")

import os
import time

HERE = Path(__file__).resolve().parent
CFG = tomllib.loads((HERE.parent / "data" / "horizons.toml").read_text(encoding="utf-8"))
MAX_TRIES = 3
LEARN_RATE = 0.3        # online logistic update of ln(h50): d logL / d ln h50 = beta * (y - p)


def state_path() -> Path:
    """Learned horizons, shared by every agent that uses this skill folder (same rules as task-routing)."""
    if os.environ.get("TASK_SPLIT_HOME"):
        return Path(os.environ["TASK_SPLIT_HOME"]).expanduser() / "state.json"
    if os.environ.get("CCX_HUB"):
        return Path(os.environ["CCX_HUB"]).expanduser() / "ccx" / "split-state.json"
    skills_dir, hub = HERE.parent.parent, HERE.parent.parent.parent
    if (skills_dir.name == "skills" and not (hub / "ccx" / "__init__.py").exists()
            and any((hub / m).exists() for m in ("AGENTS.md", "memory", "mcp"))):
        return hub / "ccx" / "split-state.json"
    return Path.home() / ".task-split" / "state.json"


def _fault(s) -> str:
    """What makes a parsed state file unusable here, "" when nothing does. Fields not known here are left alone."""
    if not isinstance(s, dict):
        return "not a JSON object"
    for field in ("ln_h50", "n"):
        if not isinstance(s.get(field, {}), dict):
            return f"{field} is not a table"
    # ln(minutes): 50 is far past any real horizon and still safe to take exp() of; NaN fails the comparison too
    if any(type(v) not in (int, float) or not abs(v) <= 50 for v in s.get("ln_h50", {}).values()):
        return "a time in ln_h50 is not a usable number"
    if any(type(v) is not int or v < 0 for v in s.get("n", {}).values()):
        return "a count in n is not a whole number"
    return ""


def _read_state(f: Path) -> tuple[dict | None, str]:
    """(state, "") when the file is sound, (None, "") when there is none, (None, why) when it is damaged. One that
    cannot be read raises, so nothing is written over it."""
    why, seen = "", 0
    for i in range(6):
        if i:
            time.sleep(0.05)
        try:
            s = json.loads(f.read_text(encoding="utf-8"))
            if not (why := _fault(s)):
                return s, ""
        except FileNotFoundError:
            return None, ""
        except PermissionError:       # Windows, while another process replaces it
            if i == 5:
                raise
            continue
        except (ValueError, RecursionError) as e:      # not JSON, not UTF-8, nested too deep
            why = type(e).__name__
        seen += 1
        if seen == 2:                 # looked at twice: it may have been read while something was writing it
            break
    return None, why


def load_state() -> dict:
    """What was learned so far. A missing file is empty, a damaged one too (record() keeps it, #1684)."""
    return _read_state(state_path())[0] or {"ln_h50": {}, "n": {}}


def _keep_bad(f: Path, why: str) -> None:
    """Move the state file found damaged (`why`) to `<name>.bad-<time>` and say so. The same as task_routing._keep_bad
    and ccx/tailread.py, which this standalone script cannot import. Not looked at again: whatever is there now was not
    what the new state was worked out from, so it is kept too."""
    if not f.exists():
        return
    name, n = f"{f.name}.bad-{time.strftime('%Y%m%dT%H%M%S')}", 1
    kept = f.with_name(name)
    while kept.exists():
        n += 1
        kept = f.with_name(f"{name}-{n}")
    os.replace(f, kept)
    print(f"task-split: {f.name} was damaged ({why}); kept as {kept.name}, a new one was started", file=sys.stderr)


class LockBusy(RuntimeError):
    """Another process held the state lock for the whole wait; nothing was written."""


class _Lock:
    """An OS lock on byte 0 of `<state file>.os.lock`, the same file taken the same way as ccx (learn.state_lock) and
    task_routing._Lock (#1526): the system lets go of it when its holder dies, so it is never deleted or taken away.
    LockBusy after `wait` seconds; a file system that refuses locks is said on stderr and the block runs without."""
    HELD = {e for e in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK, getattr(errno, "EDEADLK", None),
                        getattr(errno, "EDEADLOCK", None)) if e is not None}

    def __init__(self, target: Path, wait: float = 10.0):
        self.path = target.with_name(target.name + ".os.lock")
        self.wait = wait
        self.f = None

    @staticmethod
    def _step(f, unlock: bool = False) -> None:
        f.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK if unlock else msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_UN if unlock else fcntl.LOCK_EX | fcntl.LOCK_NB)

    def __enter__(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            f = open(self.path, "a+b")
        except OSError as e:
            print(f"task-split: no lock at {self.path} ({type(e).__name__}); going on without it", file=sys.stderr)
            return self
        end = time.monotonic() + self.wait
        while True:
            try:
                self._step(f)
                break
            except OSError as e:
                if e.errno not in self.HELD:
                    f.close()
                    print(f"task-split: this file system refuses locks ({type(e).__name__}); going on without one",
                          file=sys.stderr)
                    return self
                if time.monotonic() >= end:
                    f.close()
                    raise LockBusy(f"the learned state {self.path.name} is busy: another process held it for "
                                   f"{self.wait:g}s; nothing was written, try again") from None
                time.sleep(0.02)
        try:                    # a byte to lock, written only once the lock is held (#1503)
            f.seek(0, os.SEEK_END)
            if f.tell() == 0:
                f.write(b"0")
                f.flush()
        except OSError:
            pass
        self.f = f
        return self

    def __exit__(self, *exc):
        f, self.f = self.f, None
        if f is None:
            return
        try:
            self._step(f, unlock=True)
        except OSError:
            pass                # closing the file lets go of it as well
        finally:
            f.close()


STATE = load_state()


def p_success(minutes: float, h50: float, beta: float = CFG["beta"]) -> float:
    if minutes <= 0:
        return 1.0
    return 1.0 / (1.0 + (minutes / h50) ** beta)


def horizon(rung: str, strict: bool = True) -> float | None:
    """Learned h50 if outcomes were recorded for this rung, else the dated prior. strict=False: None for a rung
    with neither (a model the person pinned, or a newer one ccx route picked), instead of exiting."""
    if rung in STATE.get("ln_h50", {}):
        return math.exp(STATE["ln_h50"][rung])
    try:
        return float(CFG["h50_minutes"][rung])
    except KeyError:
        if not strict:
            return None
        raise SystemExit(f"unknown rung {rung!r}; known: {', '.join(CFG['h50_minutes'])}")


def record(rung: str, minutes: float, ok: bool) -> dict:
    """One verified piece outcome -> nudge this rung's horizon (fit p(t) to reality)."""
    global STATE
    f = state_path()
    found, bad = _read_state(f)         # re-read: the other agent may have recorded (the caller holds the state lock)
    STATE = found or {"ln_h50": {}, "n": {}}
    h = horizon(rung)
    p = p_success(minutes, h)
    ln_h = math.log(h) + LEARN_RATE * CFG["beta"] * ((1.0 if ok else 0.0) - p)
    STATE.setdefault("ln_h50", {})[rung] = ln_h
    STATE.setdefault("n", {})[rung] = STATE.get("n", {}).get(rung, 0) + 1
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f"{f.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(STATE, indent=1), encoding="utf-8")
        for i in range(6):            # Windows does not replace a file while someone reads it: wait up to 0.5 s
            try:
                if bad:
                    _keep_bad(f, bad)
                    bad = ""            # kept: a retry of the replace must not move the next file
                os.replace(tmp, f)
                break
            except PermissionError:
                if i == 5:
                    raise
                time.sleep(0.1)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
    return {"rung": rung, "predicted_p": round(p, 3), "outcome": ok, "h50_minutes_now": round(math.exp(ln_h), 1),
            "n": STATE["n"][rung]}


def max_minutes_for(p_target: float, h50: float, beta: float = CFG["beta"]) -> float:
    """Inverse of p_success: longest piece that still succeeds with probability p_target."""
    return h50 * ((1 - p_target) / p_target) ** (1 / beta)


def overhead(value: str) -> float:
    if value in CFG["overhead_minutes"]:
        return float(CFG["overhead_minutes"][value])
    return float(value)


def evaluate(total: float, n: int, h50: float, o: float, checkable: bool) -> dict:
    t = total / n
    p = p_success(t, h50)
    if checkable:
        p_piece = 1 - (1 - p) ** MAX_TRIES                 # verified retries
        tries = (1 - (1 - p) ** MAX_TRIES) / p             # expected attempts, capped
        p_all = p_piece ** n
        cost = n * (o + t) * tries
    else:
        p_all = p ** n                                      # no check -> no retry, errors compound
        cost = n * (o + t)
    return {"pieces": n, "piece_minutes": round(t, 1), "p_piece": round(p, 3), "p_task": round(p_all, 3),
            "cost_minutes": round(cost, 1), "cost_per_success": round(cost / max(p_all, 1e-9), 1)}


def size(total: float, rung: str, o: float, checkable: bool, lanes: int) -> dict:
    if total <= 0:
        raise SystemExit("--minutes must be > 0")
    h50 = horizon(rung)
    g = CFG["guards"]
    rows = [evaluate(total, n, h50, o, checkable) for n in range(1, 41)]
    rows = [r for r in rows if r["piece_minutes"] >= min(g["min_piece_minutes"], total)]
    ok = [r for r in rows if r["p_piece"] >= g["target_p"]] if checkable else rows
    best = min(ok or rows, key=lambda r: r["cost_per_success"])
    best["wall_minutes_if_independent"] = round(math.ceil(best["pieces"] / lanes) * (best["piece_minutes"] + o), 1)
    advice = []
    if not checkable:
        advice.append("pieces are not checkable: every extra cut multiplies failure risk — add a test/check "
                      "per piece before splitting finer")
    if best["pieces"] > g["max_children"]:
        advice.append(f"{best['pieces']} pieces > {g['max_children']}: split hierarchically — first 3-5 "
                      "milestones, then split each milestone only if it fails (as-needed)")
    if best["pieces"] == 1:
        advice.append("do it in one piece: splitting would cost more in overhead than it saves")
    return {"rung": rung, "h50_minutes": round(h50, 1),
            "h50_source": f"learned from {STATE['n'][rung]} outcomes" if rung in STATE.get("n", {}) else "prior (dated guess)", "max_piece_minutes_at_target": round(max_minutes_for(g["target_p"], h50), 1),
            "overhead_minutes": o, "checkable": checkable, "best": best, "advice": advice,
            "table": [r for r in rows if r["pieces"] <= 12]}


# ------------------------------------------------------------------ plan check
def waves(pieces: dict[str, dict]) -> list[list[str]]:
    indeg = {k: 0 for k in pieces}
    for k, v in pieces.items():
        for d in v.get("depends_on", []):
            if d not in pieces:
                raise SystemExit(f"piece {k!r} depends on unknown piece {d!r}")
            indeg[k] += 1
    out, ready, seen = [], sorted(k for k, d in indeg.items() if d == 0), 0
    while ready:
        out.append(ready)
        seen += len(ready)
        nxt = []
        for k in ready:
            for j, v in pieces.items():
                if k in v.get("depends_on", []):
                    indeg[j] -= 1
                    if indeg[j] == 0:
                        nxt.append(j)
        ready = sorted(nxt)
    if seen != len(pieces):
        raise SystemExit("dependency cycle in plan: " + ", ".join(k for k, d in indeg.items() if d > 0))
    return out


def critical_path(pieces: dict[str, dict], order: list[list[str]], o: float) -> tuple[float, list[str]]:
    finish, prev = {}, {}
    for wave in order:
        for k in wave:
            deps = pieces[k].get("depends_on", [])
            start = max((finish[d] for d in deps), default=0.0)
            prev[k] = max(deps, key=lambda d: finish[d]) if deps else None
            finish[k] = start + pieces[k]["minutes"] + o
    end = max(finish, key=finish.get)
    path, cur = [], end
    while cur:
        path.append(cur)
        cur = prev[cur]
    return finish[end], list(reversed(path))


def _pinned(p: dict) -> str | None:
    """agent:model:effort when a piece names all three (a pin the person gave), else None."""
    parts = [p.get(k) for k in ("to", "model", "effort")]
    return ":".join(str(x) for x in parts) if all(parts) else None


def check(plan: dict, lanes: int, strict: bool = True) -> dict:
    """strict=False (the split table): a rung with no prior gets p None ("unknown") instead of exiting."""
    g = CFG["guards"]
    if not plan.get("pieces"):
        raise SystemExit("plan has no pieces")
    for p in plan["pieces"]:
        if "id" not in p or "minutes" not in p:
            raise SystemExit(f"every piece needs 'id' and 'minutes' (estimated human-minutes): {p}")
    default_rung = plan.get("rung", "codex:gpt-6.1-sol:medium")
    o = overhead(plan.get("overhead", "delegated"))
    pieces = {p["id"]: p for p in plan["pieces"]}
    order = waves(pieces)
    report, p_all, cost = [], 1.0, 0.0
    for p in plan["pieces"]:
        rung = p.get("rung", default_rung) if strict else (p.get("rung") or _pinned(p) or default_rung)
        h50 = horizon(rung, strict)
        ps = p_success(p["minutes"], h50) if h50 is not None else None
        checkable = p.get("checkable", True)
        flags = []
        cap = max_minutes_for(g["target_p"], h50) if h50 is not None else math.inf
        if p["minutes"] > cap:
            flags.append(f"too big for {rung}: {p['minutes']} min > {cap:.0f} min (80% horizon) — split it, "
                         "or route it to a stronger rung")
        if p["minutes"] < g["min_piece_minutes"]:
            flags.append(f"tiny ({p['minutes']} min < {g['min_piece_minutes']}): overhead-dominated — merge "
                         "with a neighbour")
        if not checkable:
            flags.append("no check: failure here goes unnoticed and propagates — define a test/criterion")
        if len(p.get("depends_on", [])) > 3:
            flags.append("depends on >3 pieces: high handoff load — consider merging with its inputs")
        if ps is None:                     # no prior for this rung: its odds stay unknown, so does the task's
            pe = None
            cost += o + p["minutes"]
        elif checkable:
            pe = 1 - (1 - ps) ** MAX_TRIES
            cost += (o + p["minutes"]) * (pe / ps)
        else:
            pe = ps
            cost += o + p["minutes"]
        p_all = None if p_all is None or pe is None else p_all * pe
        report.append({"id": p["id"], "minutes": p["minutes"], "rung": rung,
                       "p": round(ps, 3) if ps is not None else None, "flags": flags})
    clashes = []
    for wave in order:
        for i, a in enumerate(wave):
            for b in wave[i + 1:]:
                shared = set(pieces[a].get("files", [])) & set(pieces[b].get("files", []))
                if shared:
                    clashes.append({"pieces": [a, b], "files": sorted(shared),
                                    "fix": "they run in parallel and edit the same files: make one depend on "
                                           "the other, merge them, or isolate each in its own worktree"})
    work = sum(p["minutes"] + o for p in plan["pieces"])
    span, path = critical_path(pieces, order, o)
    return {"title": plan.get("title"), "pieces": len(pieces), "waves": order,
            "total_work_minutes": round(work, 1), "critical_path_minutes": round(span, 1), "critical_path": path,
            "wall_minutes_with_lanes": round(max(span, work / lanes), 1),
            "wall_minutes_upper_bound": round(work / lanes + span, 1),
            "parallel_speedup": round(work / max(span, work / lanes), 2),
            "p_task": round(p_all, 3) if p_all is not None else None, "expected_cost_minutes": round(cost, 1),
            "cost_per_success_minutes": round(cost / max(p_all, 1e-9), 1) if p_all is not None else None,
            "pieces_report": report, "file_clashes": clashes,
            "checkpoint_init": "checkpoint.py init --title " + json.dumps(plan.get("title", "task")) + " "
                               + " ".join("--step " + json.dumps(p.get("title", p["id"])) for wave in order
                                          for p in (pieces[k] for k in wave))}


# ------------------------------------------------------------------ split table (what the person sees)
WORDS = {
    "en": {"head": ("Wave", "Piece", "What", "Who (picked by)", "Waits on", "Files", "Done when", "Est. cost"),
           "auto": "routed when it starts", "none": "—", "nocheck": "no check", "unknown": "unknown",
           "by": {"person": "you", "route": "route", "role": "your saved preference", "self": "me"},
           "at_once": "At most {n} at once (lanes {lanes}; widest wave without a shared file: {w}).",
           "total": "Total est. cost: {usd}.", "total_part": "Total est. cost: at least {usd}, the rest unknown.",
           "clash": "{a} and {b} both edit {files}: they run one after the other, never side by side.",
           "nocheck_line": "No check (done is judged by reading): {ids}.",
           "path": "Critical path: {path} (about {m} min of work)."},
    "zh": {"head": ("批", "块", "做什么", "谁做（谁定的）", "等谁", "改哪些文件", "怎么算做完", "预计费用"),
           "auto": "开跑时路由选", "none": "—", "nocheck": "没有检查", "unknown": "未知",
           "by": {"person": "你", "route": "路由", "role": "你记下的偏好", "self": "我"},
           "at_once": "同一时间最多 {n} 块（并行上限 {lanes}；不共用文件的最宽一批：{w}）。",
           "total": "预计总费用：{usd}。", "total_part": "预计总费用：至少 {usd}，其余未知。",
           "clash": "{a} 和 {b} 都改 {files}：先后跑，不同时跑。",
           "nocheck_line": "没有检查（做完靠读结果判断）：{ids}。",
           "path": "关键路径：{path}（约 {m} 分钟的工作量）。"},
}


def _who(p: dict, w: dict) -> str:
    """agent:model:effort as far as the plan names it; `rung` (from ccx route or a pin) wins; else routed later."""
    who = p.get("rung") or ":".join(str(p[k]) for k in ("to", "model", "effort") if p.get(k))   # `codex` alone too
    who = who or w["auto"]
    by = w["by"].get(str(p.get("by") or ""), p.get("by"))
    return f"{who} ({by})" if by else who


def _widest(pieces: dict[str, dict], order: list[list[str]]) -> int:
    """Largest number of pieces of one wave that share no file (greedy, in the wave's order)."""
    best = 0
    for wave in order:
        taken: list[set] = []
        for k in wave:
            fs = set(pieces[k].get("files", []))
            if not any(fs & t for t in taken):
                taken.append(fs)
        best = max(best, len(taken))
    return best


def table(plan: dict, lanes: int, lang: str = "en") -> str:
    """The split table as Markdown: wave, piece, what, who (and who picked it), waits on, files, done when, est.
    cost; under it how many run at once, which pieces share a file, which have no check. Rungs without a prior do
    not stop it (their odds are just unknown)."""
    w = WORDS["zh" if lang == "zh" else "en"]
    res = check(plan, lanes, strict=False)
    pieces = {p["id"]: p for p in plan["pieces"]}
    wave_of = {k: i + 1 for i, wave in enumerate(res["waves"]) for k in wave}

    def cell(x) -> str:
        """One table cell: `|` escaped (GFM shows `\\|` as `|`, in code spans too), line breaks as spaces."""
        return " ".join(str(x).replace("|", "\\|").splitlines())

    def code(x: str) -> str:
        """A code span that survives backticks inside it."""
        return f"`` {x} ``" if "`" in x else f"`{x}`"

    rows = ["| " + " | ".join(w["head"]) + " |", "|" + "---|" * len(w["head"])]
    known, unknown = 0.0, 0
    for wave in res["waves"]:
        for k in wave:
            p = pieces[k]
            usd = p.get("usd")
            if isinstance(usd, (int, float)) and not isinstance(usd, bool) and math.isfinite(usd):
                known += float(usd)
                usd_s = f"${float(usd):.2f}"
            else:
                unknown += 1
                usd_s = w["unknown"]
            done = p.get("check") or w["nocheck"]
            rows.append("| " + " | ".join(cell(x) for x in (
                wave_of[k], k, p.get("title") or p.get("brief") or k, _who(p, w),
                ", ".join(p.get("depends_on", [])) or w["none"], ", ".join(p.get("files", [])) or w["none"],
                code(" ".join(str(done).splitlines())) if p.get("check") else done, usd_s)) + " |")
    lines = rows + [""]
    n = max(1, min(lanes, _widest(pieces, res["waves"])))
    lines.append(w["at_once"].format(n=n, lanes=lanes, w=_widest(pieces, res["waves"])))
    if unknown:
        lines.append(w["total_part"].format(usd=f"${known:.2f}"))
    else:
        lines.append(w["total"].format(usd=f"${known:.2f}"))
    for c in res["file_clashes"]:
        lines.append(w["clash"].format(a=c["pieces"][0], b=c["pieces"][1], files=", ".join(c["files"])))
    nocheck = [k for wave in res["waves"] for k in wave if not pieces[k].get("check")]
    if nocheck:
        lines.append(w["nocheck_line"].format(ids=", ".join(nocheck)))
    lines.append(w["path"].format(path=" -> ".join(res["critical_path"]), m=res["critical_path_minutes"]))
    return "\n".join(lines)


TEMPLATE = {
    "title": "Add caching layer to data loader",
    "rung": "codex:gpt-6.1-sol:medium",
    "overhead": "delegated",
    "pieces": [
        {"id": "api", "title": "Define cache interface + tests", "minutes": 30, "files": ["cache/api.py"],
         "checkable": True, "check": "pytest -q tests/test_cache_api.py"},
        {"id": "disk", "title": "Disk backend", "minutes": 45, "depends_on": ["api"], "files": ["cache/disk.py"],
         "check": "pytest -q tests/test_cache_disk.py"},
        {"id": "mem", "title": "Memory backend", "minutes": 30, "depends_on": ["api"], "files": ["cache/mem.py"],
         "check": "pytest -q tests/test_cache_mem.py"},
        {"id": "wire", "title": "Wire into loader", "minutes": 40, "depends_on": ["disk", "mem"],
         "files": ["loader.py"], "rung": "claude:sonnet:high", "check": "pytest -q tests/test_loader.py"},
        {"id": "docs", "title": "Docs", "minutes": 15, "depends_on": ["wire"], "files": ["README.md"],
         "checkable": False},
    ],
}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="split_plan")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("size")
    s.add_argument("--minutes", type=float, required=True, help="whole task, in human-minutes")
    s.add_argument("--rung", default="codex:gpt-6.1-sol:medium")
    s.add_argument("--overhead", default="delegated")
    s.add_argument("--not-checkable", action="store_true")
    s.add_argument("--lanes", type=int, default=3)
    c = sub.add_parser("check")
    c.add_argument("plan")
    c.add_argument("--lanes", type=int, default=3)
    c.add_argument("--table", nargs="?", const="en", choices=("en", "zh"), default=None,
                   help="print the split table (Markdown) instead of JSON; zh = Chinese headings")
    sub.add_parser("template")
    r = sub.add_parser("record", help="record a verified piece outcome to calibrate the horizon")
    r.add_argument("--rung", required=True)
    r.add_argument("--minutes", type=float, required=True)
    r.add_argument("--ok", type=int, choices=[0, 1], required=True)
    sub.add_parser("show")
    a = ap.parse_args(argv)
    for st in (sys.stdout, sys.stderr):
        try:
            st.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    if a.cmd in ("show", "size", "check") and (why := _read_state(state_path())[1]):
        print(f"task-split: {state_path().name} is damaged ({why}); it is left as it is, the numbers below are the "
              f"defaults", file=sys.stderr)
    if a.cmd == "template":
        print(json.dumps(TEMPLATE, indent=2))
    elif a.cmd == "record":
        try:        # locked here, not in record(): ccx calls record() already holding this lock (learn.state_lock)
            with _Lock(state_path()):
                out = record(a.rung, a.minutes, bool(a.ok))
            print(json.dumps(out))
        except LockBusy as e:
            print(json.dumps({"ok": False, "error": str(e)}))
            return 3
    elif a.cmd == "show":
        print(json.dumps({"state_file": str(state_path()),
                          "h50_minutes": {k: round(math.exp(v), 1) for k, v in STATE.get("ln_h50", {}).items()},
                          "n": STATE.get("n", {})}, indent=2))
    elif a.cmd == "size":
        print(json.dumps(size(a.minutes, a.rung, overhead(a.overhead), not a.not_checkable, a.lanes), indent=2))
    else:
        plan = json.loads(Path(a.plan).read_text(encoding="utf-8"))
        if a.table:
            print(table(plan, a.lanes, a.table))
        else:
            print(json.dumps(check(plan, a.lanes), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
