"""One page per day of real use (`ccx report --daily`), read from the ledger and the run records only.

How many delegations, to whom, how many right / failed / unverified, spend, wall clock, quota events (a limit hit, a
relay to the other agent) and the problems the person marked by hand. Read-only: no CLI is called, nothing goes over
the network, the lead's own session logs are not read. Every number carries its numerator and denominator.
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import ledger
from .config import Paths
from .ways import INTERNAL      # review:, discuss:, way:, probes, handoff-from-transcript: ccx's own, not the person's work
from .workspace import worktree_repo


def parse_tz(spec: str | None) -> timezone | None:
    """None = this machine's local time; else `UTC`, `+08:00`, `-5`, `+0530`."""
    if not spec or spec.lower() == "local":
        return None
    if spec.upper() in ("UTC", "Z"):
        return timezone.utc
    m = re.fullmatch(r"([+-])(\d{1,2})(?::?(\d{2}))?", spec.strip())
    if not m or int(m.group(2)) > 14 or int(m.group(3) or 0) > 59:
        raise ValueError(f"--tz must be local, UTC or an offset like +08:00 (got {spec!r})")
    delta = timedelta(hours=int(m.group(2)), minutes=int(m.group(3) or 0))
    return timezone(delta if m.group(1) == "+" else -delta)


def _valid_ts(ts) -> bool:
    return isinstance(ts, (int, float)) and not isinstance(ts, bool) and 0 < ts < 4e9


def _day_of(ts: float, tz: timezone | None) -> str:
    return datetime.fromtimestamp(ts, tz).strftime("%Y-%m-%d")


def resolve_day(day: str | None, tz: timezone | None, now: float | None = None) -> str:
    now = time.time() if now is None else now
    today = datetime.fromtimestamp(now, tz)
    if not day or day == "today":
        return today.strftime("%Y-%m-%d")
    if day == "yesterday":
        return (today - timedelta(days=1)).strftime("%Y-%m-%d")
    try:
        return datetime.strptime(day, "%Y-%m-%d").strftime("%Y-%m-%d")      # 2026-1-5 -> 2026-01-05
    except ValueError:
        raise ValueError(f"the day must be YYYY-MM-DD, today or yesterday (got {day!r})") from None


def _project(row: dict) -> str:
    cwd = row.get("cwd") or ""
    try:                 # a `--worktree` run's cwd is inside <repo>/.ccx/worktrees/<run>: count it with its repo
        cwd = str(worktree_repo(cwd) or cwd)
    except (OSError, ValueError):
        pass
    parts = [x for x in re.split(r"[\\/]+", cwd) if x]
    return parts[-1] if parts else "(unknown)"


def _frac(n: int, d: int) -> str:
    return f"{n}/{d} ({n / d:.0%})" if d else f"{n}/0"


def _usd(v: float) -> str:
    return f"${v:.2f}" if v >= 0.01 or v == 0 else f"${v:.4f}"


def _known(rows: list[dict]) -> int:
    """How many of these runs have a cost that is all known."""
    return sum(r.get("ae_usd") is not None and not ledger.row_cost_unknown(r) for r in rows)


def _known_usd(v: float, known: int, n: int) -> str:
    """The sum of `n` runs of which `known` have a cost: what is missing is said, never a $0 for it (#1564)."""
    return _usd(v) if known >= n else f"{_usd(v)} + 未知" if v else "未知"


def _secs(s: float) -> str:
    s = int(round(s))
    return f"{s // 3600}h{s % 3600 // 60:02d}m" if s >= 3600 else f"{s // 60}m{s % 60:02d}s"


def _outcome(row: dict, verdicts: dict[str, dict]) -> str:
    """right / failed / unverified. A person's or the lead's verdict (not a probable one) wins; with none, a run that
    did not finish `done` is failed by its own result, and a finished one is unverified (a probable verdict is
    counted separately, never as right)."""
    v = verdicts.get(row.get("run_id") or "")
    if v is not None:
        return "right" if v.get("ok") else "failed"
    if row.get("status") == "running" or row.get("state") == "running":
        return "running"                        # not finished: neither right nor wrong yet
    if not row.get("ok") or row.get("status") != "done":
        return "failed"
    return "unverified"


def _quota_events(p: Paths, row: dict) -> tuple[bool, bool, bool]:
    """(record readable, hit a limit, relayed to the other agent). The slim ledger row does not keep these."""
    try:
        rec = ledger.load_run(p, row["run_id"])
    except (FileNotFoundError, KeyError, TypeError, ValueError, OSError):
        return False, False, False
    if not isinstance(rec, dict):
        return False, False, False
    atts = [a for a in rec.get("attempts") or [] if isinstance(a, dict)] if isinstance(rec.get("attempts"), list) else []
    moved = rec.get("quota_fallback")
    if isinstance(moved, dict) and (atts or rec.get("hands_before")) and not any(a.get("agent") == moved.get("from") for a in atts):
        moved = None                                    # of the run it goes on from, which counts it (takeover_run.take_along)
    return True, bool(rec.get("quota_stop") or moved or any(a.get("kind") == "quota" for a in atts)), bool(moved)


def build(p: Paths, day: str | None = None, tz: timezone | None = None, include_evals: bool = False,
          now: float | None = None, quota_events: bool = False, quota_workspaces=(), quota_split: str | None = None,
          real_use: bool = False) -> dict:
    day = resolve_day(day, tz, now)
    all_rows = ledger.rows(p)
    by_id = ledger.runs_by_id(all_rows)
    hard: dict[str, dict] = {}
    soft: dict[str, dict] = {}
    for r in all_rows:                      # time order: the last verdict wins; a hard one beats a probable one
        if r.get("type") != "verify" or not r.get("run_id"):
            continue
        (soft if r.get("soft") else hard)[r["run_id"]] = r
    runs, evals, reviews, internal = [], 0, [], 0
    for r in all_rows:
        if r.get("type") or not _valid_ts(r.get("ts")) or _day_of(r["ts"], tz) != day:
            continue
        label = str(r.get("label") or "")
        if not include_evals and ledger.is_eval(r):
            evals += 1
        elif label.startswith("review:"):
            reviews.append(r)
        elif r.get("ephemeral") or label.startswith(INTERNAL):       # `ccx ask`, discuss:, way:, handoff, probes
            internal += 1
        else:
            runs.append(r)
    out = {"day": day, "tz": "local" if tz is None else str(tz), "ledger_rows": len(all_rows),
           "evals_excluded": evals, "internal_excluded": internal, "reviews": len(reviews),
           "review_cost": {"ae_usd": sum(r.get("ae_usd") or 0 for r in reviews), "ae_known": _known(reviews), "seconds": sum(r.get("seconds") or 0 for r in reviews)}}

    def group(rs: list[dict]) -> dict:
        n = len(rs)
        oc = [_outcome(r, hard) for r in rs]
        g = {"runs": n, "right": oc.count("right"), "failed": oc.count("failed"),
             "unverified": oc.count("unverified"), "running": oc.count("running"),
             "failed_by_verdict": sum(1 for r, o in zip(rs, oc) if o == "failed" and r.get("run_id") in hard),
             "probable_right": sum(1 for r, o in zip(rs, oc) if o == "unverified"
                                   and (soft.get(r.get("run_id")) or {}).get("ok")),
             "probable_wrong": sum(1 for r, o in zip(rs, oc) if o == "unverified"
                                   and (soft.get(r.get("run_id")) or {}).get("ok") is False),
             "seconds": sum(r.get("seconds") or 0 for r in rs),
             "ae_usd": sum(r.get("ae_usd") or 0 for r in rs),
             "ae_known": _known(rs),
             "cost_usd": sum(r.get("cost_usd") or 0 for r in rs),
             "cost_known": sum(r.get("cost_usd") is not None for r in rs),
             "quota_units": sum(ledger.row_quota(r) for r in rs),
             "escalated": sum((r.get("attempts") or 1) > 1 for r in rs)}
        return g

    out["total"] = group(runs)
    out["by_project"] = {k: group([r for r in runs if _project(r) == k]) for k in sorted({_project(r) for r in runs})}
    out["by_agent"] = {k: group([r for r in runs if (r.get("to") or "?") == k]) for k in sorted({r.get("to") or "?" for r in runs})}
    planned = [r for r in runs if r.get("planned_first_rung")]      # written by newer ccx only
    out["planned_first"] = {"with_field": len(planned), "kept": sum((r.get("rungs") or [None])[0] == r["planned_first_rung"] for r in planned)}
    seen = [_quota_events(p, r) for r in runs]
    out["quota"] = {"readable": sum(s[0] for s in seen), "runs": len(runs), "hit": sum(s[1] for s in seen),
                    "relayed": sum(s[2] for s in seen)}
    flagged = []
    gone: set[str] = set()                  # dismissed and not judged again since (as ledger._mark_dismissed)
    for r in all_rows:
        if r.get("type") == "dismiss" and r.get("run_id"):
            gone.add(r["run_id"])
        elif r.get("type") == "verify" and not r.get("soft"):
            gone.discard(r.get("run_id"))
    for r in all_rows:                      # hand-marked on this day (by the time of the mark, not of the run)
        if not (_valid_ts(r.get("ts")) and _day_of(r["ts"], tz) == day and r.get("run_id")):
            continue
        run_row = by_id.get(r["run_id"]) or {}
        base = {"run_id": r["run_id"], "project": _project(run_row), "to": run_row.get("to")}
        if r.get("type") == "verify" and not r.get("soft") and not r.get("ok"):
            if include_evals or not ledger.is_eval(r, by_id):       # an evaluation script's own verdicts are not yours
                flagged.append({**base, "what": "marked wrong", "why": r.get("reason") or ""})
        elif r.get("type") == "dismiss" and r["run_id"] in gone:   # judged again later: no longer "counts neither way"
            flagged.append({**base, "what": "dismissed", "why": r.get("note") or ""})
    out["flagged"] = flagged
    if real_use:                # opt-in (#541): receipts, re-judgements and the running count of comparable runs
        out["real_use"] = _real_use(all_rows, runs, hard, day, tz)
    if quota_events:            # opt-in: decision 3 of the eval-rule decisions (#411); the default page is unchanged
        from . import daily_quota
        out["quota_events"] = daily_quota.build(p, day, tz, time.time() if now is None else now,
                                                quota_workspaces, quota_split, include_evals)
    return out


COMPARABLE_TARGET = 20          # #541: the bar is a number of comparable real delegations, not a number of days


def _real_use(all_rows: list[dict], runs: list[dict], hard: dict[str, dict], day: str, tz: timezone | None) -> dict:
    """The #541 extras for one day, from ledger rows only. `receipts`: `relay_check` rows written that day (the
    check ccx ran after a relay continue). `rejudged`: runs of the day whose hard verdicts flipped (right then wrong
    or the other way), counted by every verdict on record. `comparable`: real-use runs up to the end of that day
    (not evaluation, review or internal, not still running), and how many of those carry a hard verdict."""
    checks = [r for r in all_rows if r.get("type") == "relay_check" and _valid_ts(r.get("ts")) and _day_of(r["ts"], tz) == day]
    receipts = {k: sum(r.get("verification") == k for r in checks) for k in ("pass", "fail", "broken", "unconfirmed")}
    receipts["other"] = len(checks) - sum(receipts.values())
    receipts["total"] = len(checks)
    seq: dict[str, list[bool]] = {}
    for r in all_rows:
        if (r.get("type") == "verify" and not r.get("soft") and r.get("run_id")
                and _valid_ts(r.get("ts")) and _day_of(r["ts"], tz) <= day):      # as of the end of that day
            seq.setdefault(r["run_id"], []).append(bool(r.get("ok")))
    ids = {x.get("run_id") for x in runs}
    flips = {rid: sum(a != b for a, b in zip(v, v[1:])) for rid, v in seq.items() if rid in ids}
    cum = judged = 0
    for r in all_rows:
        if r.get("type") or not _valid_ts(r.get("ts")) or _day_of(r["ts"], tz) > day:
            continue
        label = str(r.get("label") or "")
        if ledger.is_eval(r) or label.startswith("review:") or r.get("ephemeral") or label.startswith(INTERNAL):
            continue
        if r.get("status") == "running" or r.get("state") == "running":
            continue
        cum += 1
        judged += r.get("run_id") in seq
    return {"receipts": receipts, "rejudged_runs": sum(1 for n in flips.values() if n), "rejudged_flips": sum(flips.values()),
            "comparable": cum, "comparable_judged": judged, "target": COMPARABLE_TARGET}


def _row(name: str, g: dict) -> str:
    n = g["runs"]
    return (f"| {name} | {n} | {_frac(g['right'], n)} | {_frac(g['failed'], n)} | {_frac(g['unverified'], n)} "
            f"| {_known_usd(g['ae_usd'], g['ae_known'], n)} ({g['ae_known']}/{n}) | {_secs(g['seconds'])} |")


def render(d: dict) -> str:
    t = d["total"]
    n = t["runs"]
    head = "| | 派活 | 做对 | 失败 | 未验证 | 花费 API 等价 (有记录/次数) | 墙钟 |\n|---|---|---|---|---|---|---|"
    L = [f"# relayline 每日使用记录 {d['day']}", "",
         f"时区 {d['tz']}。来源：账本 {d['ledger_rows']} 行和各运行的 run.json；只读，没调用任何 CLI，没读组长自己的会话日志。",
         f"当天排除评测/忽略的运行 {d['evals_excluded']} 个，内部运行（ask、discuss、way、交接、探测）{d['internal_excluded']} 个，ccx 自己起的审查运行 {d['reviews']} 个"
         f"（审查花费 {_known_usd(d['review_cost']['ae_usd'], d['review_cost']['ae_known'], d['reviews'])}、{_secs(d['review_cost']['seconds'])}，不计入下面的派活数）。", "",
         "## 总览", ""]
    if not n:
        L += ["当天没有派活记录（0/0）。", ""]
    else:
        L += [f"- 派活 {n} 次；升档/重试过的 {_frac(t['escalated'], n)}",
              f"- 做对 {_frac(t['right'], n)}（有人或组长的判定）；失败 {_frac(t['failed'], n)}"
              f"（其中人判失败 {t['failed_by_verdict']}，其余是运行本身没做完）；未验证 {_frac(t['unverified'], n)}"
              f"（其中 ccx 自动判“大概率对” {t['probable_right']}、“大概率错” {t['probable_wrong']}，自动判定不算做对）",
              f"- 花费：API 等价 {_known_usd(t['ae_usd'], t['ae_known'], n)}（{t['ae_known']}/{n} 次有记录）；实付 {_known_usd(t['cost_usd'], t['cost_known'], n)}"
              f"（{t['cost_known']}/{n} 次有记录）；额度单位 {t['quota_units']:.0f}",
              f"- 墙钟：{_secs(t['seconds'])}（各次相加；并行的运行会重叠，不等于实际用掉的时间）"]
        if t["running"]:
            L.append(f"- 还在运行 {_frac(t['running'], n)}：不算失败，也不在做对/失败/未验证里，所以三项加起来比派活数少")
        pf = d["planned_first"]
        if pf["with_field"]:
            L.append(f"- 实际首档与计划首档一致：{_frac(pf['kept'], pf['with_field'])}（只统计账本里有 planned_first_rung 的运行）")
        L.append("")
        for title, key in (("按项目（目录名）", "by_project"), ("按执行者", "by_agent")):
            L += [f"## {title}", "", head.replace("| |", "| 名称 |", 1)] + [_row(k, g) for k, g in d[key].items()] + [""]
    q = d["quota"]
    L += ["## 额度事件", ""]
    if q["readable"] < q["runs"]:
        L.append(f"- run.json 读不到：{q['runs'] - q['readable']}/{q['runs']} 次，这些次数的额度事件未知，没算成 0")
    L += [f"- 碰到限流/额度上限：{_frac(q['hit'], q['readable'])}（分母是 run.json 读得到的运行）",
          f"- 因此接力给另一家：{_frac(q['relayed'], q['readable'])}", ""]
    L += ["## 手动标的问题（按标记当天算）", ""]
    if not d["flagged"]:
        L += ["当天没有人工标错或忽略（0 条）。", ""]
    else:
        L += ["| 运行 | 项目 | 执行者 | 标记 | 原因 |", "|---|---|---|---|---|"]
        L += [f"| {f['run_id']} | {f['project']} | {f['to'] or '?'} | {f['what']} | {(f['why'] or '-').replace('|', '/')} |"
              for f in d["flagged"]]
        L.append("")
    if "real_use" in d:
        ru, rc, n = d["real_use"], d["real_use"]["receipts"], d["total"]["runs"]
        L += ["## 真实使用补充（--real-use）", "",
              f"- 接力回执（接力结束后 ccx 自己跑的 --check，按回执当天算）：共 {rc['total']} 次；通过 {rc['pass']}、失败 {rc['fail']}、"
              f"没法测 {rc['broken']}" + (f"、没核实 {rc['unconfirmed']}" if rc["unconfirmed"] else "") + (f"、其他 {rc['other']}" if rc["other"] else "") + "。接上没有的逐条判定见 `--quota-events`",
              f"- 改判：当天的 {n} 次派活里，判定来回改过的 {ru['rejudged_runs']} 次（共改 {ru['rejudged_flips']} 回；只算人或组长的判定）",
              f"- 累计可比的真实派活（截至当天，已排除评测、审查、内部运行和还在跑的）：{ru['comparable']}/{ru['target']}"
              f"，其中带人判定的 {ru['comparable_judged']}。验收按这个数，不按天数", ""]
    if "quota_events" in d:
        from . import daily_quota
        L += daily_quota.render(d["quota_events"])
    L += ["## 口径", "",
          "- 一天按所选时区的日历日，用运行的时间戳；判定晚于当天才落下的，仍记在运行当天，所以过去日期的页面会随后续判定变化。",
          "- 做对/失败只认人或组长的判定（`ccx verify`）；没有判定的，运行没做完算失败，做完算未验证。",
          "- 项目取运行目录的最后一级名字，不含完整路径。", ""]
    return "\n".join(L)


def write(p: Paths, day: str | None = None, out: Path | None = None, tz: timezone | None = None,
          include_evals: bool = False, now: float | None = None, quota_events: bool = False,
          quota_workspaces=(), quota_split: str | None = None, real_use: bool = False) -> dict:
    d = build(p, day, tz, include_evals, now, quota_events, quota_workspaces, quota_split, real_use)
    md = render(d)
    path = out or p.state / "daily" / f"{d['day']}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(md)
    t = d["total"]
    res = {"daily": str(path), "day": d["day"], "runs": t["runs"], "right": t["right"], "failed": t["failed"],
           "unverified": t["unverified"], "markdown": md}
    if "real_use" in d:
        res["real_use"] = d["real_use"]
    if "quota_events" in d:
        res["quota_events"] = d["quota_events"]
    return res
