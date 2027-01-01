"""Which AI on this computer can take work now: the answer behind `ccx agents --now`, written so that the MCP tools
and the code that picks who takes over a broken-off run can ask here too (`rows`, `pick`).

Each row (`rows`) says: installed and which version, logged in, the models ccx would use, the quota, and `usable`,
every fact with its source and the time it was read. What could not be found out is `unknown`, never "has quota".

  usable  no       it cannot run: not installed, logged out, no model configured, or a quota window used up
          unknown  something needed is not known: the login, or the quota (no reading, or a window whose reading
                   is older than quota.auto_refresh_min)
          yes      installed, logged in, and a fresh reading with quota left, or, without one, it answered within
                   quota.auto_refresh_min: `why` then says that nobody knows how much is left (or billed per token)
  by_name no model is configured, but named it runs on the account's own (Antigravity); `pick` never takes it
  no_model  True: with a model it could take work
  set_model on a row without one, also with `by_name`: how to choose it. {"file": where to, "tiers": those without
          one (None for a provider, whose models are in its own table), "some": other tiers have one, "limited":
          security.allowed_models limits it, "example": one from its own list, or None}
  log_in  its login is known to be refused or missing, or was refused in its last run (`login`: unknown, last_run): what
          the person does about it
  models_stopped  those of `models` that are at a limit of their own, while the others still run (#1665)
  used_up True: `usable` is "no" because of the quota, whatever else is missing
  stopped a job was turned away because of the quota since the last reading: True, it is used up; False, nobody knows
          how much is left. Missing otherwise
  old     on a row of `quota`: read longer ago than quota.auto_refresh_min
  paid_overflow  does it go on for real money once the plan is used up (ccx/overflow.py)? {"on", "source": "read",
          "person" or "assumed", "at", "agreed", "until"}. On and not agreed: a window over quota.avoid_above counts
          as used up. Only on tools with a plan
  tight   a window is above quota.avoid_above or on course to run out: still usable, but `pick` takes it last

Only what is already on this machine is read. `ask=True` also starts the tool's own `--version` and login-status
commands when the last answer is missing, out of date or contradicted (no model, no tokens), and, unless
quota.auto_refresh_min is 0, its own quota command (once a day also its list of models) when that is the only place
its quota can be read and the last answer is too old. With `refresh` a tool that
can say its quota and models itself is asked (an adapter's `ask_quota`, `ask_models`: no model either; the answers are
kept in <hub>/ccx/agents-asked.jsonl), and only one that cannot, or did not answer, gets a tiny request to a model.
ccx never reads or keeps a credential: login files are looked for, not opened."""
from __future__ import annotations

import json
import os
import re
import time
from functools import partial
from itertools import groupby
from pathlib import Path

from . import agents, overflow, quota, quotaprobe
from .lang import say

LAST_RUN_DAYS = 7          # how long "a run worked" says the login is good, when nothing newer says otherwise
GROUPS = ("gemini", "3p")                              # quotas with a name in strings.json; another shows as it is
WINDOWS = {300: "five_hour", 10080: "seven_day"}       # Codex calls its windows primary / secondary
LOGIN_SOURCE = {"doctor": "official_cli", "file existence": "login_file", "provider environment": "env"}
WHY_MAX = 120
MODELS_SHOWN = 5
NO_ANSWER = ("auth", "capacity", "error", "model", "quota", "timeout")      # a run that ended so says no more that it works
MODEL_NAME = re.compile(r"[A-Za-z0-9_.:/@+\[\]-]{1,80}")      # another program says it, and it goes into a lead's prompt
MODELS_AGE_S = 86400       # a tool's own list of models is asked for again after a day, or when its version changes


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


def _refusal(e: Exception) -> str:
    """What a tool said instead of an answer, as one short line without its account or control characters."""
    said = "".join(c for c in " ".join(str(e).split()) if c.isprintable())
    return no_account(said)[:120] or type(e).__name__


def no_account(text: str) -> str:
    """Some tools name the account they are logged in with: its address is never shown and never kept."""
    return re.sub(r"[^\s<>()\"]+@[^\s<>()\"]+", "<account>", text)


def login_answer(rc: int, out: str) -> tuple[bool | None, str]:
    """(logged in, what the tool said) from its login-status command. Exit code 1 is the tools' own "no". None: a
    timeout, a launch error, another exit code or words ccx does not know are not a negative answer."""
    if rc == -1:
        return None, no_account(out)[:90]
    try:                                   # claude auth status prints JSON
        js = json.loads(out)
        if isinstance(js, dict) and "loggedIn" in js:
            return bool(js["loggedIn"]), (js.get("authMethod") or "") if js["loggedIn"] else "not logged in"
    except ValueError:
        pass
    line = no_account(login_line(out))
    low = line.lower()
    if rc == 0 and "not" not in low:
        return True, line[:90]
    if rc == 1 or "not logged" in low or "logged out" in low:
        return False, line[:90]
    return None, line[:90]


def ask_cli(agent: str, run) -> dict:
    """Ask one installed tool for its version and login with its own commands: no model, no tokens. `run(argv)` ->
    (exit code, output), -1 when it did not start or timed out. Saves nothing (`remember` does), so several tools
    can be asked at once."""
    from .agents import bin_argv
    from .childenv import for_questions
    argv, env = bin_argv(agent), for_questions(agent)
    if env is not None:                 # only then: `run` may be a caller's own that takes nothing else
        run = partial(run, env=env)
    rc, out = run([*argv, "--version"])
    got = {"rc": rc, "version": out.splitlines()[0] if out else "", "logged_in": None, "said": ""}
    login = agents.get(agent).login_argv
    if login and agents.can_ask(agent, got["version"]):
        got["logged_in"], got["said"] = login_answer(*run([*argv, *login]))
    return got


def remember(p, agent: str, got: dict) -> None:
    """Keep the version and the yes/no of the login, never what the tool printed."""
    number = version_number(got["version"]) if got["rc"] == 0 else None
    if number:
        agents.cache_version(p, agent, number, _binary(agent))
    if got["logged_in"] is not None:
        agents.cache_login(p, agent, got["logged_in"])


# ---------------------------------------------------------------- asking the tool for its quota and models
def _asked_file(p) -> Path:
    return p.state / "agents-asked.jsonl"


def _asked(p, agent: str, days: float = 8) -> dict:
    """What the tool itself said when it was asked: {"quota": its readings, "at": when they were last asked for,
    "models": {"ts", "version", "models"} or None, "no_models": the answer {"ts", "version", ...} when it last failed to say them, or None}."""
    out = {"quota": [], "at": 0, "models": None, "no_models": None}
    if agent not in agents.NAMES or not (agents.get(agent).ask_quota or agents.get(agent).ask_models):
        return out
    for r in _asked_rows(p, agent):
        if r["ts"] < time.time() - days * 86400:
            continue
        if isinstance(r.get("models"), list):
            out["models"] = r
        elif "no_models" in r:
            out["no_models"] = r
        elif isinstance(r.get("quota"), list):
            out["at"] = r["ts"]
            out["quota"] += [{**w, "ts": r["ts"], "agent": agent} for w in r["quota"] if isinstance(w, dict)]
    return out


def _asked_rows(p, agent: str) -> list[dict]:
    """The kept answers of one tool, oldest first."""
    try:
        lines = _asked_file(p).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            r = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(r, dict) and r.get("agent") == agent and quota._unix_seconds(r.get("ts")):
            out.append(r)
    return out


def _ask_official(p, cfg: dict, agent: str, want: set) -> dict:
    """{"quota": [...]} and / or {"models": [...], "version"}, or {"error"}; `want` says which. No model is asked."""
    from . import childenv
    from .agents import bin_argv
    ad, env = agents.get(agent), childenv.subscription_env(os.environ, scrub=childenv.scrub_on(cfg), cfg=cfg)
    got: dict = {}
    if "models" in want:
        try:
            names = ad.ask_models(bin_argv(agent), env)
            got["models"] = [m for m in names if MODEL_NAME.fullmatch(m)]
            got["hidden"] = [m for m in got["models"] if isinstance(names, dict) and not names[m]]
            if not got["models"]:
                raise ValueError("no models in its answer")
        except (OSError, ValueError) as e:     # the list kept before stays
            got["no_models"] = _refusal(e)
    if "quota" in want:
        try:
            rows_ = ad.ask_quota(bin_argv(agent), env)
            if not rows_ or not all(quota.valid_reading({**w, "ts": 0}) for w in rows_):
                raise ValueError("no quota ccx can read in its answer")
            got["quota"] = rows_
        except (OSError, ValueError) as e:
            got.update(quota=[], error=_refusal(e))
    return got


def _refresh_official(p, cfg: dict, names: list[str], stale_only: bool, max_age: float) -> tuple[dict, set]:
    """Ask each of `names` that can say it for its quota (and, once a day, its models). -> ({agent: "ok" or error},
    who answered: also when the answer could not be kept, so that no model is asked for it again).
    stale_only: only where the quota on record is missing or older than `max_age` minutes, and not asked for since."""
    now, due = time.time(), {}
    for a in names:
        ad = agents.get(a)
        version = (agents.cached_version(p, a, _binary(a)) or {}).get("version")
        if not agents.can_ask(a, version):
            continue
        had, want = _asked(p, a), set()
        if ad.ask_quota and not (stale_only and (_current(p, a, max_age) or now - had["at"] <= max_age * 60)):
            want.add("quota")
        # asked for again after a day, also when it failed to say them, or when the version changes. A tool whose quota is
        # also on this computer is asked in the way of a run: not for its models as well
        said = [r for r in (had["models"], had["no_models"]) if r and r.get("version") == version]
        if ad.ask_models and (not stale_only or want and not ad.quota_source) and not any(
                now - r["ts"] <= MODELS_AGE_S for r in said):
            want.add("models")
        if want:
            due[a] = (want, version)
    answers, lost = _ask_all(p, cfg, due)
    asked = {a: got for a, got in answers.items() if "quota" in got}
    return {a: got.get("error") or lost or "ok" for a, got in asked.items()}, {a for a, got in asked.items() if got["quota"]}


def _ask_all(p, cfg: dict, due: dict) -> tuple[dict, str | None]:
    """Ask each of `due` {agent: (what, its version)} and keep the answers. -> (answers, why they could not be kept)."""
    from concurrent.futures import ThreadPoolExecutor
    if not due:
        return {}, None
    with ThreadPoolExecutor(max_workers=len(due)) as ex:
        answers = dict(zip(due, ex.map(lambda a: _ask_official(p, cfg, a, due[a][0]), due)))
    kept = []
    for a, got in answers.items():
        head = {"ts": time.time(), "agent": a}
        if got.get("models"):
            kept.append({**head, "models": got["models"], "version": due[a][1],
                         **({"hidden": got["hidden"]} if got["hidden"] else {})})
        elif "no_models" in got:           # so that it is not asked again at every call
            kept.append({**head, "no_models": got["no_models"], "version": due[a][1]})
        if "quota" in got:                 # an empty one too: when it was asked for, so that it is not asked at every call
            kept.append({**head, "quota": got["quota"]})
    try:
        p.state.mkdir(parents=True, exist_ok=True)
        with open(_asked_file(p), "a", encoding="utf-8") as fh:
            fh.write("".join(json.dumps(r) + "\n" for r in kept))
    except OSError as e:                   # the rows come from this file
        return answers, f"its answer could not be kept: {type(e).__name__}"
    return answers, None


def ask_models(p, cfg: dict) -> dict[str, str]:
    """Ask every installed tool that can say it which models the account has (`ccx models --check`); no model is asked.
    -> {agent: "ok" or why not}. A tool is asked only with a login ccx knows of: asked while logged out it might start one."""
    names = [a for a in agents.NAMES if agents.get(a).ask_models]
    ran, max_age = _last_runs(p), _max_age(cfg)
    states = _states(p, cfg, names, ran, True)
    out, due = {}, {}
    for a in names:
        version = (agents.cached_version(p, a, _binary(a)) or {}).get("version")
        if not states[a]["installed"]:
            out[a] = "not asked: not installed"
        elif not agents.can_ask(a, version):
            out[a] = f"not asked: version {version or 'unknown'} may not have the command"
        elif _login(states[a], ran.get(a, _no_runs()), time.time(), max_age)["state"] != "yes":
            out[a] = "not asked: not known to be logged in"
        else:
            due[a] = ({"models"}, version)
    answers, lost = _ask_all(p, cfg, due)
    return {**out, **{a: f"no list: {got['no_models']}" if "no_models" in got else lost or "ok" for a, got in answers.items()}}


def offered(p, agent: str) -> dict[str, float | None] | None:
    """{model: when it first showed up in the tool's own list, None = it was in the first list ccx kept}, for the models
    in the newest list, without those it hides. None: the tool was never asked."""
    lists = [r for r in _asked_rows(p, agent) if isinstance(r.get("models"), list)]
    if not lists:
        return None
    first: dict = {}
    for i, r in enumerate(lists):
        for m in r["models"]:
            if isinstance(m, str) and m not in (r.get("hidden") or ()):       # shown from then on: that is when it is new
                first.setdefault(m, r["ts"] if i else None)
    hidden = lists[-1].get("hidden") or ()
    return {m: first[m] for m in lists[-1]["models"] if isinstance(m, str) and m not in hidden}


def _current(p, agent: str, max_age: float) -> bool:
    """Every window on record is known and was read within `max_age` minutes (quotaprobe.refresh's own line)."""
    wins = _quota(p, agent)[1].values()
    return bool(wins) and all(w["used"] is not None and time.time() - w["at"] <= max_age * 60 for w in wins)


def version_number(text: str) -> str | None:
    m = re.search(r"\d+\.\d+[\w.+-]*", text or "")
    return m.group(0) if m else None


_binary = agents.program


def _run(argv, env=None):
    from .osproc import ask_text
    return ask_text(argv, timeout=10, env=env)


# ---------------------------------------------------------------- what ccx already has on record
def _last_runs(p) -> dict[str, dict]:
    """agent -> {"ok": when its last run that worked ended, "failed": when the service last did not serve it, "auth": when
    it last refused it for its login, "spent": (when it last said in the tool's own conversations that the quota is
    used up, the window it named), "unsure": when it refused there in words that may mean that, "models": {model
    that has worked here: when it last did}}, from the ledger and, for "ok", "failed" and "auth", those conversations too."""
    from . import ledger, sessions
    from .rungs import split_rung
    out: dict[str, dict] = {}
    now = time.time()
    try:
        rows_ = ledger.rows(p)
    except OSError:
        rows_ = []
    for r in rows_:
        if r.get("type") or not isinstance(r.get("rungs"), list) or not r["rungs"] or not quota._unix_seconds(r.get("ts")):
            continue
        try:
            agent, model, _ = split_rung(r["rungs"][-1])       # the last one tried: the row's ok / kind are its
        except ValueError:
            continue
        took = r.get("seconds")            # `ts` is when the run began
        at = max(r["ts"], min(now, r["ts"] + took)) if quota._unix_seconds(took) else r["ts"]
        got = out.setdefault(agent, _no_runs())
        if r.get("ok"):
            got["ok"] = max(got["ok"], at)
            got["models"][model] = max(got["models"].get(model, 0), at)
        elif r.get("kind") in NO_ANSWER:
            got["failed"] = max(got["failed"], at)
            if r["kind"] == "auth":
                got["auth"] = max(got["auth"], at)
        # another tool took over from these; the row says neither why nor when, so the end of the run counts
        for other in {str(x).split(":")[0] for x in r["rungs"]} & set(agents.NAMES) - {agent}:
            got = out.setdefault(other, _no_runs())
            got["failed"] = max(got["failed"], at)
        for other, then in r["login_refused"].items() if isinstance(r.get("login_refused"), dict) else ():
            if ledger.is_finite_num(then) and 0 < then <= now:
                got = out.setdefault(other, _no_runs())
                got["auth"] = max(got["auth"], then)
    for agent in sessions.readable():      # used without ccx: by the person, or as the lead
        try:
            said = sessions.last_answer(agent, now - LAST_RUN_DAYS * 86400)
        except OSError:
            continue
        for word, (at, window) in said.items():
            if at <= time.time():
                got = out.setdefault(agent, _no_runs())
                got[word] = max(got[word], (at, window) if word == "spent" else at)
    return out


def _no_runs() -> dict:
    return {"ok": 0, "failed": 0, "auth": 0, "spent": (0, ""), "unsure": 0, "models": {}}


def _login(state: dict, ran: dict, now: float, max_age: float) -> dict:
    """The newest evidence wins: the tool's own answer, a login file (or key), or how the last run went. A refused run
    means logged out for `max_age` minutes, then unknown: the person may have logged in since where ccx cannot see it."""
    logged, source, at = state["logged_in"], LOGIN_SOURCE[state["source"]], state["ts"]
    # a login file is evidence from when it was written; the tool's answer from when it was asked. A key in the
    # environment has no time of its own: only a refusal says more than its being there
    since = {"official_cli": at, "login_file": state.get("login_file_at") or 0}.get(source, 0)
    if ran["auth"] > max(since, ran["ok"], state.get("said_yes_at") or 0):
        logged, source, at = (False if now - ran["auth"] <= max_age * 60 else None), "last_run", ran["auth"]
    elif (logged is not True or source != "official_cli") and ran["ok"] > since and now - ran["ok"] < LAST_RUN_DAYS * 86400:
        logged, source, at = True, "last_run", ran["ok"]
    if logged is None:
        return {"state": "unknown", **({"source": source, "at": round(at)} if source == "last_run" else {"source": None, "at": None})}
    return {"state": "yes" if logged else "no", "source": source, "at": round(at)}


def _models(cfg: dict, agent: str, limited: bool = True, every: bool = True) -> list[str]:
    """The models ccx would use for it, strongest first: from the settings, minus what security.allowed_models
    leaves out. Nobody asked the vendor whether the account may use them. every=False: also when a tier has none."""
    from . import allowlist
    pv = (cfg.get("providers") or {}).get(agent)
    if pv is not None:
        names = pv.get("models") or []
    elif every and not agents.has_model(agent, cfg):
        names = []
    else:
        tiers = cfg.get("tiers") or {}
        names = [((tiers.get(t) or {}).get(agent) or {}).get("model") for t in ("T4", "T3", "T2", "T1")]
    allowed = allowlist.predicate(cfg) if limited else None
    return [m for m in dict.fromkeys(names) if m and (allowed is None or allowed(agent, m))]


def _quota(p, agent: str) -> tuple[list[dict], dict]:
    """(the rows to show, {(group, the row's window name): what quota.windows says about it}). The group is None but for
    a tool with more than one quota."""
    source = agents.get(agent).quota_source if agent in agents.quota_readers() else ""
    asked = _asked(p, agent)
    told = [r for r in asked["quota"] if quota.valid_reading(r)]
    last = max((r["ts"] for r in told), default=0)
    wins = quota.windows((quota._readings(p, agent) if source else []) + told)
    group = {r["window"]: r.get("group") for r in told}
    named: dict = {}
    for name, w in wins.items():
        if w["at"] < last:                 # the tool names every window there is: one it left out is gone
            continue
        key = (group.get(name), WINDOWS.get(w["minutes"]) or quota.window_name(name))
        old = named.get(key)
        # two of one length: after a change of plan the old one's last reading stays around. The newer reading holds;
        # of two read together, the fuller one
        if old is None or (w["at"], w["used"] or 0) > (old["at"], old["used"] or 0):
            named[key] = w
    return [{"window": name, "used": w["used"], "resets_at": w["resets_at"],
             "source": "official_cli" if w["at"] == last else source, "at": round(w["at"]), **({"group": g} if g else {})}
            for (g, name), w in named.items()], named


def _stopped(p, agent: str, since: float, now: float, own: tuple[float, str], wins: dict, hold: float) -> dict | None:
    """The last quota stop of this agent, in a ccx run or (`own`: when, and the window named) in the person's own
    conversation, when nothing newer (a reading, a run that worked) has replaced it and its window has not reset:
    {"reset": epoch or None, "model": the one the run was stopped on, None when not known}. One without a known reset
    holds for `hold` seconds."""
    at, window = own
    # the reading before it says when the window it names resets
    ends = next((w["resets_at"] for (_, name), w in wins.items() if name == window and (w["resets_at"] or 0) > at), None)
    most = min(hold, 5 * 3600) if window == "five_hour" else hold
    seen = {"reset": ends, "model": None} if at > since and (ends > now if ends else now - at < most) else None
    row = next((r for r in reversed(quota.recent_stops(p, 50)) if isinstance(r, dict) and r.get("agent") == agent and not _only(agent, r)), None)
    if not row or not quota._unix_seconds(row.get("ts")) or row["ts"] <= since:
        return seen
    reset = row.get("retry_after")
    if quota._unix_seconds(reset) and reset:
        if seen and (seen["reset"] or 0) > reset:          # two windows are used up: the longer one holds
            return seen
        return {"reset": reset, "model": row.get("model")} if reset > now else (
            seen if at > reset or window == "seven_day" and not ends else None)
    return {"reset": None, "model": row.get("model")} if now - row["ts"] < hold else seen


def _model_stops(p, agent: str, worked: dict, now: float, hold: float) -> dict[str, float | None]:
    """{the word in the names of the models a limit of their own stopped ("opus"): when it resets, None = not known}, while
    the tool's other models still run (#1665). It ends with its reset, or when one of these models worked since (`worked`: model ->
    when); a reading of the tool's own windows says nothing about it. One without a known reset holds for `hold` seconds."""
    out: dict = {}
    for row in quota.recent_stops(p, 50):
        if not (word := _only(agent, row)):
            continue
        if any(word in m and at > row["ts"] for m, at in worked.items()):
            continue
        # known from its words alone, the time beside it is another window's
        reset = row.get("retry_after") if row.get("by") == "rate_limit_event" else None
        if quota._unix_seconds(reset) and reset:
            if reset > now:
                out[word] = reset          # the newest one says when
            else:
                out.pop(word, None)
        elif now - row["ts"] < hold:
            out.setdefault(word, None)     # a reset known from before still holds
    return out


def _only(agent: str, row) -> str | None:
    """The word of `_model_stops` for one kept quota stop; None for a stop of the whole tool or of another one."""
    if not isinstance(row, dict) or row.get("agent") != agent or not quota._unix_seconds(row.get("ts")):
        return None
    of = agents.get(agent).model_limit if agent in agents.NAMES else None
    return of(row) if of else None


def by_model(p, cfg: dict, agent: str) -> bool:
    """Can one of its models be used up while another still runs: it has several quotas, or one model is at its own limit now."""
    if agent not in agents.NAMES:
        return False
    ad = agents.get(agent)
    return bool(ad.quota_group or ad.model_limit and _model_stops(p, agent, {}, time.time(), _hold(cfg)))


def _hold(cfg: dict) -> float:
    """How long a stop without a known reset counts, in seconds: at least as long as a reading does, one from before the
    stop must not come back as quota left."""
    return max(3600, _max_age(cfg) * 60)


def _clock(ts) -> str:
    try:
        return time.strftime("%m-%d %H:%M", time.localtime(ts))
    except (OSError, OverflowError, ValueError, TypeError):
        return "?"


def _row(p, cfg: dict, agent: str, state: dict, ran: dict, words) -> dict:
    from . import allowlist
    now, allowed = time.time(), allowlist.predicate(cfg)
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
        return end("no", "avail_why_wrong_bin" if agents.wrong_bin(cli) else "avail_why_missing", set=f"CCX_{cli.upper()}_BIN")
    saved = agents.cached_version(p, cli, _binary(cli))
    if saved:
        row["installed"].update(version=saved["version"], at=round(saved["at"]))
    row["login"] = _login(state, ran, now, _max_age(cfg))
    if row["login"]["state"] == "no" or row["login"]["state"] == "unknown" and row["login"]["source"]:
        keys = [f"[providers.{agent}]"] if pv is not None else ad.login_env if ad else ()
        row["log_in"] = words("avail_why_key", keys=" / ".join(keys)) if keys else words("avail_why_login", cmd=ad.login_hint() if ad else cli)
    if state.get("broken"):
        return end("no", "avail_why_broken_" + state["broken"], agent=cli)
    models = row["models"]["list"] = _models(cfg, agent)
    # it can still be named: then it runs on the account's own model, and which that is nobody knows beforehand
    by_name = agent in agents.NAMES and not agents.has_any_model(agent, cfg) and agents.own_model(agent)
    offered = _asked(p, agent)["models"]
    row["models"]["verified"] = bool(models) and set(models) <= {*ran["models"], *(offered["models"] if offered else ())}
    if offered:                            # when that list was read
        row["models"]["at"] = round(offered["ts"])
    if offered and not models and not _models(cfg, agent, limited=False):       # nothing chosen yet: what it shows
        row["models"] = {"list": [m for m in offered["models"] if m not in (offered.get("hidden") or ())
                                  and (allowed is None or allowed(agent, m))],
                         "source": "official_cli", "verified": True, "at": round(offered["ts"])}
    row["quota"], wins = _quota(p, agent)
    for q in row["quota"]:
        if now - q["at"] > _max_age(cfg) * 60:
            q["old"] = True
    # its own model may be on either quota; and one filled tier is enough for a takeover
    mine = set(GROUPS) if by_name and ad.quota_group else _groups(agent, models or _models(cfg, agent, every=False))
    if mine:                               # only the quotas its configured models use count
        wins = {key: w for key, w in wins.items() if key[0] in mine}
    mine = mine or {None}
    known = {name: w for name, w in wins.items() if w["used"] is not None}
    limit = quota.avoid_above(cfg)
    paid = paid_state(p, cfg, agent)
    if paid:
        row["paid_overflow"] = {k: v for k, v in paid.items() if v is not None}
    if any(quota.is_tight(w, limit) for w in known.values()):
        row["tight"] = True

    def line(usable: str, name, w) -> dict:
        row["usable"] = usable
        row["why"] = _quota_line({**w, "group": name[0], "window": name[1], "old": name in old}, words)[:WHY_MAX]
        return row
    if pv is not None or (ad and ad.pay_per_token):
        from . import daymoney
        try:
            daymoney.limits(cfg, agent)
        except ValueError as e:
            row.update(usable="no", why=str(e)[:WHY_MAX])
            return row
    if row["login"]["state"] == "no":
        row.update(usable="no", why=row["log_in"][:WHY_MAX])
        return row

    def set_model() -> dict:
        tiers = None if pv is not None else [t for t, spec in (cfg.get("tiers") or {}).items() if spec.get("delegate")
                                           is not False and not (spec.get(agent) or {}).get("model")]
        return {"file": str(p.user_tiers), "tiers": tiers, "some": pv is None and agents.has_any_model(agent, cfg),
                "limited": allowed is not None and not allowed(agent, "<model>"), "example": next(iter(row["models"]["list"]), None)}

    def used_up(usable: str) -> dict:
        row["used_up"] = usable == "no"
        name, w = max(spent, key=lambda x: x[1]["resets_at"] or 0)
        if w["used"] < 1:                  # not used up: more would cost money
            return end(usable, "avail_why_paid_on" if paid["source"] != "assumed" else "avail_why_paid_unknown",
                       **_window(name, w, words))
        return end(usable, "avail_why_spent", **_window(name, w, words)) if w["resets_at"] else line(usable, name, w)
    if by_name:
        row["set_model"] = set_model()
        if allowed is not None and not allowed(agent, by_name["model"]):
            return end("no", "avail_why_own_not_allowed", agent=agent)
        row["by_name"] = True
    newest = max((w["at"] for w in wins.values()), default=0)
    old = {name: w for name, w in known.items() if now - w["at"] > _max_age(cfg) * 60}
    # used up holds until the reset, however old the reading is: use never goes down before it
    spent = [(n, w) for n, w in known.items() if w["used"] >= 1 and (w["resets_at"] or n not in old)
             or paid and overflow.held(paid) and _nearly_gone(cfg, w)]
    if paid and paid["on"] and paid["agreed"]:         # it goes on past the plan, and the person said it may
        spent = []
    # one of several quotas used up: the models of the others still run (and `tight` puts it last)
    out_of = {n[0] for n, _ in spent}
    if spent and mine - out_of and by_name:        # nobody knows which of them its model is on
        return used_up("unknown")
    if spent and mine - out_of:
        known, old, wins = ({n: w for n, w in part.items() if n[0] not in out_of} for part in (known, old, wins))
    elif spent:
        return used_up("no")
    since, hold = max(newest, ran["ok"]), _hold(cfg)
    stop = _stopped(p, agent, since, now, ran["spent"], wins, hold)
    if stop:                               # stopped on a model by name: the account's own may be on the other quota
        row["used_up"] = not by_name or stop["model"] == by_name["model"]
        row["stopped"] = row["used_up"]
        return end("no" if row["used_up"] else "unknown", "avail_why_stopped" if stop["reset"] else "avail_why_stopped_now",
                   reset=_clock(stop["reset"]))
    if limits := _model_stops(p, agent, ran["models"], now, hold):       # #1665: some of its models only
        off = [m for m in models if any(word in m for word in limits)]
        if off and len(off) == len(models):
            until = min((at for word, at in limits.items() if at and any(word in m for m in models)), default=0)     # the first one back
            row["used_up"] = row["stopped"] = True
            return end("no", "avail_why_stopped" if until else "avail_why_stopped_now", reset=_clock(until))
        if off:
            row["models_stopped"] = off
    if not models and not by_name:         # last of what stops it: with a model it could take work (plan._who_can_now)
        row["no_model"] = True
        if _models(cfg, agent, limited=False):
            return end("no", "avail_why_not_allowed")
        row["set_model"] = set_model()
        # an account's own model does for a tier without one, but only when it is named
        own = row["set_model"]["some"] and agents.own_model(agent)
        named = own and (allowed is None or allowed(agent, own["model"]))
        return end("no", "avail_why_some_models" if named else "avail_why_model")
    if ran["unsure"] > since and now - ran["unsure"] < hold:               # neither used up nor what an older reading says
        row["stopped"] = False
        return end("unknown", "avail_why_noquota")
    if row["login"]["state"] == "unknown":
        return end("unknown", "avail_why_refused", do=row["log_in"]) if "log_in" in row else end("unknown", "avail_why_login_unknown")
    if offered and models and not set(models) & {*offered["models"], *ran["models"]}:
        return end("unknown", "avail_why_not_offered")
    if pv is not None or (ad and ad.pay_per_token):
        return end("yes", "avail_why_paid")
    # no current reading, but it answered just now: it can be used, and how much is left stays open. Not for a tool with
    # several quotas: which of them the answer came from is not on record
    worked = mine == {None} and ran["ok"] > ran["failed"] and now - ran["ok"] <= _max_age(cfg) * 60
    if worked and (old or not known):
        return end("yes", "avail_why_worked", at=_clock(ran["ok"]))
    for g in sorted(mine - out_of, key=str):       # a quota nobody could read is not quota left, whatever another has
        if not any(n[0] == g for n in known):
            what = "avail_why_reset" if any(n[0] == g for n in wins) else "avail_why_noquota"
            return end("unknown", what + "_of" if g else what, group=_group_label(g, words))
    name, w = max((old or known).items(), key=lambda x: (quota.is_tight(x[1], limit), x[1]["used"]))
    if old:
        return line("unknown", name, w)
    if by_name:
        line("yes", name, w)
        return end("yes", "avail_why_own", quota=row["why"])
    return end("yes", "avail_why_pace", **_window(name, w, words)) if _too_fast(w, limit) else line("yes", name, w)


def _nearly_gone(cfg: dict, w: dict) -> bool:
    """Over quota.avoid_above, and still so: use only goes up until the reset, but without a reset time an old reading
    says nothing."""
    return (w["used"] > quota.avoid_above(cfg) or w["used"] >= 1) and bool(w["resets_at"] or time.time() - w["at"] <= _max_age(cfg) * 60)


def paid_state(p, cfg: dict, agent: str) -> dict | None:
    """overflow.state of a tool on a plan, from the readings on this machine; None for any other."""
    if not overflow.subscription(cfg, agent):
        return None
    kept = quota._readings(p, agent) if agents.get(agent).quota_source else []
    return overflow.state(cfg, agent, kept + [r for r in _asked(p, agent)["quota"] if quota.valid_reading(r)])


@quota.reading_scope()
def over_plan(p, cfg: dict, agent: str, model: str | None = None) -> tuple[dict, tuple, dict] | None:
    """(paid_state, the window's key, the window) when the tool goes on for money past its plan, or may, and little of the
    quota this model uses is left (without a model: of every quota it has; the account's own model may be on any of
    them, so one is enough); None: nothing says so."""
    paid = paid_state(p, cfg, agent)
    if not paid or not paid["on"]:
        return None
    own = model is not None and model == (agents.own_model(agent) or {}).get("model")
    wins, mine = _quota(p, agent)[1], _groups(agent, [model]) if model and not own else set()
    over = {key: w for key, w in wins.items() if w["used"] is not None and _nearly_gone(cfg, w)
            and (not mine or key[0] in mine)}
    if not over or not mine and not own and {key[0] for key in wins} - {key[0] for key in over}:
        return None
    key = max(over, key=lambda k: over[k]["resets_at"] or 0)
    return paid, key, over[key]


@quota.reading_scope()
def paid_hold(p, cfg: dict, agent: str, model: str | None = None) -> tuple[dict, tuple, dict] | None:
    """over_plan of a tool that gets no new work for it, since the person did not agree; None: nothing against it. A tool
    that only says its quota itself is asked when the last answer is too old (no model is)."""
    paid = paid_state(p, cfg, agent)
    if not paid or not overflow.held(paid):
        return None
    if not agents.get(agent).quota_source and not _current(p, agent, _max_age(cfg)):
        if _may_ask(cfg):
            survey(p, cfg, [agent], ask=True)
    return over_plan(p, cfg, agent, model)


def paid_why(held: tuple[dict, tuple, dict]) -> str:
    """paid_hold in a few words."""
    paid, key, w = held
    return (f"{_window_label(*key, _words({}))} quota has {_left(w['used'])} left, and "
            + ("ccx cannot tell whether it goes on for money once the plan is used up, so that counts as on"
               if paid["source"] == "assumed" else "it goes on for money once the plan is used up"))


@quota.reading_scope()
def why_not_paid(p, cfg: dict, agent: str, model: str | None = None) -> str:
    """Why this tool gets no new work unless the person agrees: little of its plan is left and it would go on for money.
    "" = nothing against it. Every start goes through it: plan._within_budget for the ones of `ccx run`,
    delegate._past_plan for every further attempt of a run."""
    if not (held := paid_hold(p, cfg, agent, model)):
        return ""
    paid, _, w = held
    if paid["agreed"]:
        return (f"{agent}: not started, because it could cost real money ({paid_why(held)}) and nobody is there: ccx goes on by "
                f"itself after the reset ({_clock(w['resets_at']) if w['resets_at'] else 'time not known'}), or start it yourself")
    day = time.strftime("%Y-%m-%d", time.localtime(max(w["resets_at"] or 0, time.time())))
    other = pick(p, cfg, exclude=(agent,))["agent"]
    return (f"{agent}: not started, because it could cost real money: {paid_why(held)} ({agents.get(agent).paid_where}). "
            + (f"Give the work to {other}, or wait" if other else "Wait")
            + f" for the reset ({_clock(w['resets_at']) if w['resets_at'] else 'time not known'}). Only the person may "
            f"agree to go on: {overflow.command(cfg, agent, day)} (a yes until that day)"
            + ("" if paid["source"] == "read" else
               f"; if they looked and it is off: {overflow.command(cfg, agent, 'off')}"))


def paid_note(p, cfg: dict, attempts: list[dict]) -> str | None:
    """For the receipt: a run ended on a tool that has little of its plan left and goes on for money, or may."""
    out, cost = [], False
    for agent, model in dict.fromkeys((a.get("agent"), a.get("model")) for a in attempts if a.get("agent") in agents.NAMES):
        quota.read_again(p, agent)
        paid = paid_state(p, cfg, agent)
        if paid and paid["on"] and not agents.get(agent).quota_source and _may_ask(cfg):
            _refresh_official(p, cfg, [agent], False, _max_age(cfg))         # what it said before the run is no answer
        got = over_plan(p, cfg, agent, model)
        if got and (got[2]["used"] >= 1 or not paid["agreed"]):
            out.append(f"{agent}: {paid_why(got)}")
            cost = cost or got[2]["used"] >= 1
    return "; ".join([*out, *(["this run may have cost real money"] if cost else [])]) or None


def _too_fast(w: dict, limit: float) -> bool:
    """"On course to run out" is the reason only when the share used is not already over the line."""
    return quota.is_tight(w, limit) and w["used"] <= limit


def _window(key: tuple, w: dict, words) -> dict:
    return {"window": _window_label(*key, words), "left": _left(w["used"]), "at": _clock(w["at"]),
            "reset": _clock(w["resets_at"]) if w["resets_at"] else "?"}


def why_tight(p, cfg: dict, agent: str, model: str) -> str:
    """The quota window that makes this tool `tight` for this model, in the words `why` has for one (`why` itself can be
    about something else, such as a login nobody knows of)."""
    limit, mine, words = quota.avoid_above(cfg), _groups(agent, [model]), _words(cfg)
    wins = [(key, w) for key, w in _quota(p, agent)[1].items()
            if w["used"] is not None and (not mine or key[0] in mine) and quota.is_tight(w, limit)]
    key, w = max(wins, key=lambda x: x[1]["used"])
    return (words("avail_why_pace", **_window(key, w, words)) if _too_fast(w, limit) else
            _quota_line({**w, "group": key[0], "window": key[1]}, words))


def _words(cfg: dict):
    lang = (cfg.get("ui") or {}).get("lang")
    return lambda key, **kw: say(key, lang=lang if lang in ("zh", "en") else "en", **kw)


def _left(used: float) -> str:
    left = max(0.0, 1 - used)
    return "<1%" if 0 < left < 0.01 else f"{left:.0%}"


def _groups(agent: str, models: list[str]) -> set:
    """The quotas these models use, for a tool with more than one; else empty."""
    of = agents.get(agent).quota_group if agent in agents.NAMES else None
    return {of(m) for m in models} if of else set()


def _group_label(group, words) -> str:
    return (words(f"avail_group_{group}") if group in GROUPS else str(group or "")) + (" " if group else "")


def _window_label(group, name, words) -> str:
    label = words(f"avail_{name}") if name in WINDOWS.values() else words("avail_window", name=name or "?")
    return _group_label(group, words) + label


def _max_age(cfg: dict) -> float:
    """Minutes a quota reading counts as current: quota.auto_refresh_min (60 when that is switched off)."""
    return _auto_minutes(cfg) or 60


def _auto_minutes(cfg: dict) -> float:
    """quota.auto_refresh_min; 0 = no automatic refresh."""
    try:
        return max(0, float((cfg.get("quota") or {}).get("auto_refresh_min", 60) or 0))
    except (TypeError, ValueError):
        return 60


def _may_ask(cfg: dict) -> bool:
    """May ccx ask a tool for its quota by itself?"""
    return bool(_auto_minutes(cfg)) and os.environ.get("CCX_NO_QUOTA_PROBE") != "1"


def _states(p, cfg: dict, names: list, ran: dict, ask: bool) -> dict:
    """agents.readiness of each; `ask`: after asking those whose version or login is not on record for its own answer."""
    states = agents.readiness(p, cfg, names, max_age_min=_max_age(cfg))
    due = [a for a in names if a in agents.NAMES and states[a]["installed"]
           and _should_ask(p, a, states[a], ran.get(a, _no_runs()))] if ask else []
    if not due:
        return states
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=len(due)) as ex:
        answers = list(ex.map(lambda a: ask_cli(a, _run), due))
    for a, got in zip(due, answers):       # one after the other: they share one file
        remember(p, a, got)
    return agents.readiness(p, cfg, names, max_age_min=_max_age(cfg))


@quota.reading_scope()
def survey(p, cfg: dict, names=None, *, ask: bool = False, refresh: bool | str = False, exclude=(), probe: bool = True) -> dict:
    """{"agents": rows, "refreshed": {agent: "ok" or what went wrong}, "requests": who got a request to a model}.
    `names`: default every tool ccx knows, plus the pay-per-token providers whose key is set. ask: see the top of the
    file. refresh=True asks every tool that can say its quota itself; one that cannot (or failed) gets the quota request
    where there is no reading, or a window's is too old or from before its reset. "stale" asks only where the reading is
    missing or too old, and sends a request only where `ccx run` would (quotaprobe.maybe_refresh: an existing reading that is
    too old, with its cool-down; nothing when that is switched off). A tool that is missing, logged out or in `exclude`
    is never asked for its quota. probe=False: only the tools' own commands, never a request to a model."""
    from .pickable import provider_agents
    names = list(dict.fromkeys(names if names is not None else (*agents.NAMES, *provider_agents(cfg))))
    none = _no_runs()
    ran = _last_runs(p)
    max_age = _max_age(cfg)
    states = _states(p, cfg, names, ran, ask)
    refreshed, answered, requests = {}, set(), []

    def say_it(which) -> list[str]:        # with a login ccx knows of: a tool asked while logged out might start one
        return [a for a in names if a in agents.NAMES and a not in exclude and states[a]["installed"]
                and which(agents.get(a)) and _login(states[a], ran.get(a, none), time.time(), max_age)["state"] == "yes"]
    automatic = _may_ask(cfg)
    if ask and not refresh and automatic:  # nothing on this machine says this tool's quota but the tool
        refreshed, _ = _refresh_official(p, cfg, say_it(lambda ad: ad.ask_quota and not ad.quota_source), True, max_age)
    if refresh:
        now = time.time()
        can = [a for a in quota.refresh_order() if a in names and a not in exclude and states[a]["installed"]
               and _login(states[a], ran.get(a, none), now, max_age)["state"] != "no"]
        if refresh != "stale" or automatic:
            can_say = say_it(lambda ad: ad.ask_quota or ad.ask_models)
            refreshed, answered = _refresh_official(p, cfg, can_say, refresh == "stale", max_age)
        can = [a for a in can if probe and a not in answered and not _current(p, a, max_age)]
        got = (quotaprobe.maybe_refresh(p, cfg, can) if refresh == "stale" else quotaprobe.refresh(p, can)) if can else {}
        requests = [a for a, r in got.items() if r.get("source") == "probe" and not r.get("skipped")]
        refreshed.update({a: str(r.get("error") or r.get("skipped") or "ok")[:160] for a, r in got.items()})
    out = [_row(p, cfg, a, states[a], ran.get(a, none), _words(cfg)) for a in names]
    return {"agents": out, "refreshed": refreshed, "requests": requests}


def _should_ask(p, agent: str, state: dict, ran: dict) -> bool:
    """No version on record for this program, no current answer about the login, a run refused since, or the answer
    was "logged out": the person may just have logged in."""
    if agents.cached_version(p, agent, _binary(agent)) is None:
        return True
    if not agents.can_ask(agent, agents.cached_version(p, agent, _binary(agent))["version"]):
        return False
    return bool(agents.get(agent).login_argv) and (
        state["source"] != "doctor" or state["logged_in"] is not True or ran["auth"] > state["ts"])


def rows(p, cfg: dict, names=None, **how) -> list[dict]:
    """One row per tool (survey's "agents")."""
    return survey(p, cfg, names, **how)["agents"]


def row_for(p, cfg: dict, agent: str, model: str) -> dict:
    """Its row for this one model: judged by the quota that model uses, not by all those its tiers use."""
    cfg = {**cfg, "tiers": {"T1": {agent: {"model": model}}}}
    if (pv := (cfg.get("providers") or {}).get(agent)) is not None:            # its models are listed there, or nowhere
        cfg["providers"] = {**cfg["providers"], agent: {**pv, "models": [model]}}
    return rows(p, cfg, [agent])[0]


def counted(r: dict) -> list[dict]:
    """The quota windows of a row that its models use; all of them for a tool with one quota, or when nobody knows its model."""
    mine = _groups(r["agent"], r["models"]["list"])
    return [q for q in r["quota"] if not mine or q.get("group") in mine]


def percent_left(used: float) -> int:
    """0 only when it is used up: a little is not nothing."""
    return 0 if used >= 1 else max(1, round(100 * (1 - used)))


def left(r: dict) -> int | None:
    """What is left for the models a row's tool uses, in percent, by its tightest window. None: not known, as `usable` and `why`
    say it. With several quotas one that is used up does not count while the models of another still run."""
    if "stopped" in r:                                     # a job was turned away since the last reading
        return 0 if r["stopped"] else None
    by_name = r.get("by_name") and agents.get(r["agent"]).quota_group          # its own model may be on any of them
    now, of = time.time(), {g: [] for g in (GROUPS if by_name else _groups(r["agent"], r["models"]["list"]))}
    for q in r["quota"] if by_name else counted(r):
        of.setdefault(q.get("group"), []).append(q)

    def least(windows: list[dict]) -> int | None:
        known = [q for q in windows if q["used"] is not None and (q["resets_at"] or now) >= now]
        if any(q["used"] >= 1 and (q["resets_at"] or not q.get("old")) for q in known):    # holds until the reset, however old
            return 0
        return None if any(q.get("old") for q in known) else min((percent_left(q["used"]) for q in known), default=None)
    each = [least(windows) for windows in of.values()]
    unsure = by_name or not r["models"]["list"]            # nobody knows which of them counts
    if not any(each) and None not in each and each:
        return 0
    some = each if unsure else [x for x in each if x != 0]
    return min(some) if some and None not in some and 0 not in some else None


def by_preference(rows_: list[dict], cfg: dict) -> list[list[dict]]:
    """The rows of the tools that can take work, best first, in groups: quota left and read lately, worked just now,
    not known, tight; inside a group official tools, then the one with most quota left. Whoever also weighs price or
    models does so inside a group, so that a cheap one with little quota left never goes before one with room."""
    now, max_age = time.time(), _max_age(cfg) * 60

    def group(r) -> tuple:
        current = bool(counted(r)) and all(q["used"] is not None and now - q["at"] <= max_age for q in counted(r))
        return bool(r.get("tight")), r["usable"] != "yes", not current

    def order(r) -> tuple:
        return (*group(r), agents.get(r["agent"]).support != "official",
                max((q["used"] for q in counted(r) if q["used"] is not None), default=1), agents.NAMES.index(r["agent"]))
    return [list(g) for _, g in groupby(sorted((r for r in rows_ if r["usable"] != "no"), key=order), key=group)]


def pick(p, cfg: dict, exclude=(), *, rows_: list[dict] | None = None, fresh: bool = False) -> dict:
    """{"agent": name or None, "usable": "yes" / "unknown" / "no", "why": one line}: who should take work now, for the
    caller that needs someone (a take-over). "unknown" = not known to be usable, worth a try.
    Known quota left first, then one that just answered, then unknown, then tight; then official tools, then the one with
    most quota left. Never one billed per token, nor one with no model in the settings (`by_name`), nor one in `exclude`. It does not weigh the task: `ccx route` does.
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
        (cannot if r["usable"] == "no" or r.get("by_name") else can).append(r)
    if not can:
        none = _words(cfg)("avail_pick_none")
        return {"agent": None, "usable": "no", "why": "; ".join([none, *(f"{r['agent']}: {r['why']}" for r in cannot)])[:240]}
    best = by_preference(can, cfg)[0][0]
    return {"agent": best["agent"], "usable": best["usable"], "why": best["why"]}


def _quota_line(q: dict, words) -> str:
    """One window as a person reads it: what is left (never a bare share, which could be either) and when it resets."""
    label = _window_label(q.get("group"), q["window"], words)
    if q["used"] is None:
        return words("avail_quota_reset", window=label)
    said = words("avail_why_used" if q["resets_at"] else "avail_quota_left", window=label, left=_left(q["used"]),
                 reset=_clock(q["resets_at"]))
    return said + (words("avail_old", at=_clock(q["at"])) if q.get("old") else "")


def _said(q: dict, why: str, words) -> bool:
    """The reason names this window already."""
    if q["used"] is None:
        return False
    label = _window_label(q.get("group"), q["window"], words)
    return words("avail_quota_left", window=label, left=_left(q["used"])) in why or (
        q["used"] >= 1 and words("avail_why_spent", window=label, reset=_clock(q["resets_at"])) in why)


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
        state = f"avail_{r['usable']}"
        if r.get("set_model") and not r.get("by_name"):
            state = "avail_some_models" if r["set_model"]["some"] else "avail_no_model"
        parts = [f"{r['agent']} {r['installed']['version'] or w('avail_version_unknown')}",
                 w(state) + (f" ({w('avail_tight')})" if r.get("tight") else "") + f": {r['why']}", login]
        if r["quota"]:
            source = f"{w('avail_src_' + r['quota'][0]['source'])}, {_clock(max(q['at'] for q in r['quota']))}"
            lines = [_quota_line(q, w) for q in r["quota"] if not _said(q, r["why"], w)]
            parts.append("; ".join(lines) + f" ({source})" if lines else w("avail_quota_from", source=source))
        models = r["models"]["list"]
        if models:                         # a tool's own list can be long: the rows (--json) have it
            parts.append(", ".join(models) if len(models) <= MODELS_SHOWN else w("avail_models", n=len(models)))
        if paid := r.get("paid_overflow"):
            key = ("avail_paid_unknown" if paid["source"] == "assumed" and not paid["agreed"] else "avail_paid_off"
                   if not paid["on"] else "avail_paid_agreed" if paid["agreed"] else "avail_paid_on")
            parts.append(w(key, until=f" ({paid['until']})" if paid.get("until") else ""))
        if r.get("models_stopped"):
            parts.append(w("avail_models_stopped", names=", ".join(r["models_stopped"])))
        out.append(" · ".join(parts))
    if absent:
        out.append(w("avail_absent", names=", ".join(absent)))
        for name in (a for a in absent if a in agents.NAMES):
            how = agents.how_to_get(name)       # an optional tool is no gap to fill; one named wrongly is a mistake
            if how["wrong"]:
                out.append(w("avail_wrong_bin", agent=name, **how))
            elif agents.get(name).support == "official" and how["command"] and not how["hidden"]:
                out.append(w("avail_get_ps" if how["powershell"] else "avail_get", agent=name, **how))
    for r in got["agents"]:
        no = r.get("set_model")
        if no and not (r.get("by_name") and r["usable"] == "no"):         # out of quota: a model would not help
            keys = ["avail_own_model"] if r.get("by_name") else []
            keys += ["avail_set_provider_model"] if no["tiers"] is None else ["avail_set_model"]
            keys += ["avail_set_tiers"] if no["tiers"] else []
            keys += ["avail_model_example"] if no["example"] else ["avail_model_ask"]
            keys += ["avail_model_limited"] if no["limited"] and not no["example"] else []
            out.append("".join(w(key, agent=r["agent"], file=no["file"], model=no["example"] or "<model>",
                                 tiers=", ".join(f"[tiers.{t}]" for t in no["tiers"] or ()))
                               for key in keys))
    if got["refreshed"]:
        out.append(w("avail_refreshed", names=", ".join(f"{a} ({how})" for a, how in got["refreshed"].items())))
    if got["requests"]:
        out.append(w("avail_requests", names=", ".join(got["requests"])))
    out.append(w("avail_pick" if choice["usable"] == "yes" else "avail_pick_try", agent=choice["agent"], why=choice["why"]) if choice["agent"] else choice["why"])
    return "\n".join(out)
