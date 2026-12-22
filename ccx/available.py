"""Which AI on this computer can take work now: the answer behind `ccx agents --now`, written so that the MCP tools
and the code that picks who takes over a broken-off run can ask here too (`rows`, `pick`).

Each row (`rows`) says: installed and which version, logged in, the models ccx would use, the quota, and `usable`,
every fact with its source and the time it was read. What could not be found out is `unknown`, never "has quota".

  usable  no       it cannot run: not installed, logged out, no model configured, or a quota window used up
          unknown  something needed is not known: the login, or the quota (no reading, or a window whose reading
                   is older than quota.auto_refresh_min)
          yes      installed, logged in, and a fresh reading with quota left (or it is billed per token)
  tight   a window is above quota.avoid_above or on course to run out: still usable, but `pick` takes it last

Only what is already on this machine is read. `ask=True` also starts the tool's own `--version` and login-status
commands when the last answer is missing, out of date or contradicted (no model, no tokens). A quota request to a
model is made only with `refresh`. ccx never reads or keeps a credential: login files are looked for, not opened."""
from __future__ import annotations

import json
import re
import time
from itertools import groupby
from pathlib import Path

from . import agents, quota
from .lang import say

LAST_RUN_DAYS = 7          # how long "a run worked" says the login is good, when nothing newer says otherwise
WINDOWS = {300: "five_hour", 10080: "seven_day"}       # Codex calls its windows primary / secondary
LOGIN_SOURCE = {"doctor": "official_cli", "file existence": "login_file", "provider environment": "env"}
WHY_MAX = 80


# ---------------------------------------------------------------- asking the tool itself (doctor does it too)
def login_line(out: str) -> str:
    """The line of `<cli> login status` that says the state ("Not logged in" / "Logged in using ..."), not an
    unrelated first line: codex-cli 0.164 can print a PATH-alias warning first (2026-10-29 walkthrough, CODEX_HOME
    under a temp folder). Falls back to the first line."""
    lines = [x.strip() for x in (out or "").splitlines() if x.strip()]
    for x in lines:
        if "logged in" in x.lower() or "logged out" in x.lower():
            return x
    return lines[0] if lines else ""


def login_answer(rc: int, out: str) -> tuple[bool | None, str]:
    """(logged in, what the tool said) from its login-status command. None: a timeout, a launch error or words ccx
    does not know are not a negative answer."""
    if rc == -1:
        return None, out[:90]
    try:                                   # claude auth status prints JSON
        js = json.loads(out)
        if isinstance(js, dict) and "loggedIn" in js:
            return bool(js["loggedIn"]), (js.get("authMethod") or "") if js["loggedIn"] else "not logged in"
    except ValueError:
        pass
    line = login_line(out)
    low = line.lower()
    if rc == 0 and "not" not in low:
        return True, line[:90]
    if rc != 0 or "not logged" in low or "logged out" in low:
        return False, line[:90]
    return None, line[:90]


def ask_cli(agent: str, run) -> dict:
    """Ask one installed tool for its version and login with its own commands: no model, no tokens. `run(argv)` ->
    (exit code, output), -1 when it did not start or timed out. Saves nothing (`remember` does), so several tools
    can be asked at once."""
    from .runners import bin_argv
    argv = bin_argv(agent)
    rc, out = run([*argv, "--version"])
    got = {"rc": rc, "version": out.splitlines()[0] if out else "", "logged_in": None, "said": ""}
    login = agents.get(agent).login_argv
    if login:
        got["logged_in"], got["said"] = login_answer(*run([*argv, *login]))
    return got


def remember(p, agent: str, got: dict) -> None:
    """Keep the version and the yes/no of the login, never what the tool printed."""
    number = version_number(got["version"]) if got["rc"] == 0 else None
    if number:
        agents.cache_version(p, agent, number, _binary(agent))
    if got["logged_in"] is not None:
        agents.cache_login(p, agent, got["logged_in"])


def version_number(text: str) -> str | None:
    m = re.search(r"\d+\.\d+[\w.+-]*", text or "")
    return m.group(0) if m else None


def _binary(agent: str) -> list:
    """The installed program as found now: another path, time or size means the saved version may be wrong."""
    from .runners import find_bin
    found = str(find_bin(agent))
    try:
        st = Path(found).stat()
        return [found, st.st_mtime, st.st_size]
    except OSError:
        return [found]


def _run(argv):
    from .doctor import _run as run
    return run(argv, timeout=10)


# ---------------------------------------------------------------- what ccx already has on record
def _last_runs(p) -> dict[str, dict]:
    """agent -> {"ok": time of its last run that worked, "auth": time of its last run refused for its login,
    "models": models that have worked here}, from the ledger."""
    from . import ledger
    from .rungs import split_rung
    out: dict[str, dict] = {}
    try:
        rows_ = ledger.rows(p)
    except OSError:
        return out
    for r in rows_:
        if r.get("type") or not isinstance(r.get("rungs"), list) or not r["rungs"] or not quota._unix_seconds(r.get("ts")):
            continue
        try:
            agent, model, _ = split_rung(r["rungs"][-1])       # the last one tried: the row's ok / kind are its
        except ValueError:
            continue
        got = out.setdefault(agent, {"ok": 0, "auth": 0, "models": set()})
        if r.get("ok"):
            got["ok"] = max(got["ok"], r["ts"])
            got["models"].add(model)
        elif r.get("kind") == "auth":
            got["auth"] = max(got["auth"], r["ts"])
    return out


def _login(state: dict, ran: dict, now: float, max_age: float) -> dict:
    """The newest evidence wins: the tool's own answer, a login file (or key), or how the last run went. A refused run
    means logged out for `max_age` minutes, then unknown: the person may have logged in since where ccx cannot see it."""
    logged, source, at = state["logged_in"], LOGIN_SOURCE[state["source"]], state["ts"]
    # a login file is evidence from when it was written; the tool's answer from when it was asked. A key in the
    # environment has no time of its own: only a refusal says more than its being there
    since = {"official_cli": at, "login_file": state.get("login_file_at") or 0}.get(source, 0)
    if ran["auth"] > max(since, ran["ok"]):
        logged, source, at = (False if now - ran["auth"] <= max_age * 60 else None), "last_run", ran["auth"]
    elif logged is not True and ran["ok"] > since and now - ran["ok"] < LAST_RUN_DAYS * 86400:
        logged, source, at = True, "last_run", ran["ok"]
    if logged is None:
        return {"state": "unknown", "source": None, "at": None}
    return {"state": "yes" if logged else "no", "source": source, "at": round(at)}


def _models(cfg: dict, agent: str, limited: bool = True) -> list[str]:
    """The models ccx would use for it, strongest first: from the settings, minus what security.allowed_models
    leaves out. Nobody asked the vendor whether the account may use them."""
    from . import allowlist
    pv = (cfg.get("providers") or {}).get(agent)
    if pv is not None:
        names = pv.get("models") or []
    elif not agents.has_model(agent, cfg):
        names = []
    else:
        tiers = cfg.get("tiers") or {}
        names = [((tiers.get(t) or {}).get(agent) or {}).get("model") for t in ("T4", "T3", "T2", "T1")]
    allowed = allowlist.predicate(cfg) if limited else None
    return [m for m in dict.fromkeys(names) if m and (allowed is None or allowed(agent, m))]


def _quota(p, agent: str) -> tuple[list[dict], dict]:
    """(the rows to show, {the row's window name: what quota.windows says about it})."""
    source = agents.get(agent).quota_source if agent in agents.quota_readers() else ""
    wins = quota.windows(quota._readings(p, agent)) if source else {}
    named: dict = {}
    for name, w in wins.items():
        name = WINDOWS.get(w["minutes"]) or quota.window_name(name)
        old = named.get(name)
        # two of one length: after a change of plan the old one's last reading stays around. The newer reading holds;
        # of two read together, the fuller one
        if old is None or (w["at"], w["used"] or 0) > (old["at"], old["used"] or 0):
            named[name] = w
    return [{"window": name, "used": w["used"], "resets_at": w["resets_at"], "source": source, "at": round(w["at"])}
            for name, w in named.items()], named


def _stopped(p, agent: str, since: float, now: float) -> dict | None:
    """The last quota stop of this agent when nothing newer (a reading, a run that worked) has replaced it and its
    window has not reset: {"reset": epoch or None}."""
    row = next((r for r in reversed(quota.recent_stops(p, 50)) if isinstance(r, dict) and r.get("agent") == agent), None)
    if not row or not quota._unix_seconds(row.get("ts")) or row["ts"] <= since:
        return None
    reset = row.get("retry_after")
    if quota._unix_seconds(reset) and reset:
        return {"reset": reset} if reset > now else None
    return {"reset": None} if now - row["ts"] < 3600 else None


def _clock(ts) -> str:
    try:
        return time.strftime("%m-%d %H:%M", time.localtime(ts))
    except (OSError, OverflowError, ValueError, TypeError):
        return "?"


def _row(p, cfg: dict, agent: str, state: dict, ran: dict, words) -> dict:
    now = time.time()
    pv = (cfg.get("providers") or {}).get(agent)
    cli = pv.get("agent", "claude") if pv is not None else agent
    ad = agents.get(cli) if cli in agents.NAMES else None
    row = {"agent": agent, "installed": {"ok": state["installed"], "version": None, "at": None},
           "login": {"state": "unknown", "source": None, "at": None},
           "models": {"list": [], "source": "config", "verified": False}, "quota": [], "usable": "no", "why": ""}

    def end(usable: str, key: str, **params) -> dict:
        row["usable"], row["why"] = usable, words(key, **params)[:WHY_MAX]
        return row
    if not state["installed"]:
        return end("no", "avail_why_missing")
    saved = agents.cached_version(p, cli, _binary(cli))
    if saved:
        row["installed"].update(version=saved["version"], at=round(saved["at"]))
    row["login"] = _login(state, ran, now, _max_age(cfg))
    models = row["models"]["list"] = _models(cfg, agent)
    row["models"]["verified"] = bool(models) and set(models) <= ran["models"]
    row["quota"], wins = _quota(p, agent)
    known = {name: w for name, w in wins.items() if w["used"] is not None}
    limit = float((cfg.get("quota") or {}).get("avoid_above", 0.8))
    if any(quota.is_tight(w, limit) for w in known.values()):
        row["tight"] = True

    def window(name, w, **more) -> dict:
        label = words(f"avail_{name}") if name in WINDOWS.values() else words("avail_window", name=name or "?")
        return {"window": label, "used": f"{w['used']:.0%}", "at": _clock(w["at"]),
                "reset": _clock(w["resets_at"]) if w["resets_at"] else "?", **more}
    if row["login"]["state"] == "no":
        return end("no", "avail_why_login", cmd=ad.login_hint() if ad else cli)
    newest = max((w["at"] for w in wins.values()), default=0)
    old = {name: w for name, w in known.items() if now - w["at"] > _max_age(cfg) * 60}
    # used up holds until the reset, however old the reading is: use never goes down before it
    spent = [(n, w) for n, w in known.items() if w["used"] >= 1 and (w["resets_at"] or n not in old)]
    if spent:
        return end("no", "avail_why_spent", **window(*max(spent, key=lambda x: x[1]["resets_at"] or 0)))
    stop = _stopped(p, agent, max(newest, ran["ok"]), now)
    if stop:
        return end("no", "avail_why_stopped" if stop["reset"] else "avail_why_stopped_now", reset=_clock(stop["reset"]))
    if not models:          # last of what stops it: with a model it could take work (plan._who_can_now)
        row["no_model"] = True
        return end("no", "avail_why_not_allowed" if _models(cfg, agent, limited=False) else "avail_why_model")
    if row["login"]["state"] == "unknown":
        return end("unknown", "avail_why_login_unknown")
    if pv is not None or (ad and ad.pay_per_token):
        return end("yes", "avail_why_paid")
    if not known:
        return end("unknown", "avail_why_reset" if wins else "avail_why_noquota")
    name, w = max((old or known).items(), key=lambda x: (quota.is_tight(x[1], limit), x[1]["used"]))
    if old:
        return end("unknown", "avail_why_stale", **window(name, w))
    # "on course to run out" is the reason only when the share used is not already over the line
    return end("yes", "avail_why_pace" if quota.is_tight(w, limit) and w["used"] <= limit else "avail_why_used",
               **window(name, w))


def _max_age(cfg: dict) -> float:
    """Minutes a quota reading counts as current: quota.auto_refresh_min (60 when that is switched off)."""
    try:
        v = float((cfg.get("quota") or {}).get("auto_refresh_min", 60) or 60)
    except (TypeError, ValueError):
        v = 60
    return v if v > 0 else 60


@quota.reading_scope()
def survey(p, cfg: dict, names=None, *, ask: bool = False, refresh: bool | str = False, exclude=()) -> dict:
    """{"agents": rows, "refreshed": {agent: "ok" or what went wrong}}. `names`: default every tool ccx knows, plus
    the pay-per-token providers whose key is set. ask: see the top of the file. refresh=True sends the quota request
    where there is no reading, or a window's is too old or from before its reset; "stale" only where `ccx run` would
    (quota.maybe_refresh: an existing reading that is too old, with its cool-down). A tool that is missing, logged out
    or in `exclude` is never asked for its quota."""
    from .commands.common import provider_agents
    names = list(dict.fromkeys(names if names is not None else (*agents.NAMES, *provider_agents(cfg))))
    none = {"ok": 0, "auth": 0, "models": set()}
    ran = _last_runs(p)
    max_age = _max_age(cfg)
    states = agents.readiness(p, cfg, names, max_age_min=max_age)
    if ask:
        due = [a for a in names if a in agents.NAMES and states[a]["installed"] and _should_ask(p, a, states[a], ran.get(a, none))]
        if due:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=len(due)) as ex:
                answers = list(ex.map(lambda a: ask_cli(a, _run), due))
            for a, got in zip(due, answers):       # one after the other: they share one file
                remember(p, a, got)
            states = agents.readiness(p, cfg, names, max_age_min=max_age)
    refreshed = {}
    if refresh:
        now = time.time()
        can = [a for a in quota.refresh_order() if a in names and a not in exclude and states[a]["installed"]
               and _login(states[a], ran.get(a, none), now, max_age)["state"] != "no"]
        if refresh != "stale":
            def current(a) -> bool:            # quota.refresh's own line: every window known and read lately
                wins = _quota(p, a)[1].values()
                return bool(wins) and all(w["used"] is not None and now - w["at"] <= max_age * 60 for w in wins)
            can = [a for a in can if not current(a)]
        got = (quota.maybe_refresh(p, cfg, can) if refresh == "stale" else quota.refresh(p, can)) if can else {}
        refreshed = {a: str(r.get("error") or r.get("skipped") or "ok")[:160] for a, r in got.items()}
    lang = (cfg.get("ui") or {}).get("lang")
    lang = lang if lang in ("zh", "en") else "en"
    out = [_row(p, cfg, a, states[a], ran.get(a, none), lambda key, **kw: say(key, lang=lang, **kw)) for a in names]
    return {"agents": out, "refreshed": refreshed}


def _should_ask(p, agent: str, state: dict, ran: dict) -> bool:
    """No version on record for this program, no current answer about the login, or a run refused since."""
    if agents.cached_version(p, agent, _binary(agent)) is None:
        return True
    return bool(agents.get(agent).login_argv) and (state["source"] != "doctor" or ran["auth"] > state["ts"])


def rows(p, cfg: dict, names=None, **how) -> list[dict]:
    """One row per tool (survey's "agents")."""
    return survey(p, cfg, names, **how)["agents"]


def by_preference(rows_: list[dict]) -> list[list[dict]]:
    """The rows of the tools that can take work, best first, in groups: quota left, not known, tight; inside a group
    official tools, then the one with most quota left. Whoever also weighs price or models does so inside a group, so
    that a cheap one with little quota left never goes before one with room."""
    def group(r):
        return bool(r.get("tight")), r["usable"] != "yes"

    def order(r):
        return (*group(r), agents.get(r["agent"]).support != "official",
                max((q["used"] for q in r["quota"] if q["used"] is not None), default=1), agents.NAMES.index(r["agent"]))
    return [list(g) for _, g in groupby(sorted((r for r in rows_ if r["usable"] != "no"), key=order), key=group)]


def pick(p, cfg: dict, exclude=(), *, rows_: list[dict] | None = None, fresh: bool = False) -> dict:
    """{"agent": name or None, "usable": "yes" / "unknown" / "no", "why": one line}: who should take work now, for the
    caller that needs someone (a take-over). "unknown" = not known to be usable, worth a try.
    Quota left first, then unknown, then tight; then official tools, then the one with most quota left. Never one
    billed per token, nor one in `exclude`. It does not weigh the task: `ccx route` does.
    fresh=True: work is about to be handed out, so a reading that is too old is refreshed first, as `ccx run` does."""
    if rows_ is None:
        rows_ = rows(p, cfg, refresh="stale" if fresh else False, exclude=exclude)
    can, cannot = [], []
    for r in rows_:
        name = r["agent"]
        if name in exclude or name not in agents.NAMES:
            continue
        ad = agents.get(name)
        if ad.pay_per_token or not ad.can_work or not r["installed"]["ok"]:
            continue
        (cannot if r["usable"] == "no" else can).append(r)
    if not can:
        lang = (cfg.get("ui") or {}).get("lang")
        none = say("avail_pick_none", lang=lang if lang in ("zh", "en") else "en")
        return {"agent": None, "usable": "no", "why": "; ".join([none, *(f"{r['agent']}: {r['why']}" for r in cannot)])[:240]}
    best = by_preference(can)[0][0]
    return {"agent": best["agent"], "usable": best["usable"], "why": best["why"]}


def text(got: dict, choice: dict, lang: str = "en") -> str:
    """`survey` and `pick` for a person or an AI to read: a line per installed tool, the missing ones in one."""
    def w(key, **kw):
        return say(key, lang=lang, **kw)
    out, absent = [], []
    for r in got["agents"]:
        if not r["installed"]["ok"]:
            absent.append(r["agent"])
            continue
        login = w(f"avail_login_{r['login']['state']}")
        if r["login"]["source"]:
            login += f" ({w('avail_src_' + r['login']['source'])}, {_clock(r['login']['at'])})"
        parts = [f"{r['agent']} {r['installed']['version'] or w('avail_version_unknown')}",
                 w(f"avail_{r['usable']}") + (f" ({w('avail_tight')})" if r.get("tight") else "") + f": {r['why']}", login]
        if r["quota"]:
            parts.append(", ".join(f"{q['window']} " + (f"{q['used']:.0%}" if q["used"] is not None else "?")
                                   for q in r["quota"])
                         + f" ({w('avail_src_' + r['quota'][0]['source'])}, {_clock(max(q['at'] for q in r['quota']))})")
        if r["models"]["list"]:
            parts.append(", ".join(r["models"]["list"]))
        out.append(" · ".join(parts))
    if absent:
        out.append(w("avail_absent", names=", ".join(absent)))
    if got["refreshed"]:
        out.append(w("avail_refreshed", names=", ".join(f"{a} ({how})" for a, how in got["refreshed"].items())))
    out.append(w("avail_pick" if choice["usable"] == "yes" else "avail_pick_try", agent=choice["agent"], why=choice["why"]) if choice["agent"] else choice["why"])
    return "\n".join(out)
