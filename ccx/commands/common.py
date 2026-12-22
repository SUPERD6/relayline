"""Helpers shared by the command modules (output, caller/lead detection, routing resolution)."""
from __future__ import annotations

import json
import os
import random
import re
import sys
import time
import uuid

from pathlib import Path

from .. import learn, ledger, quota, router, tiermodels
from ..agents import auto_routed, reads_lead
from ..config import DELEGATE_AGENTS
from ..runners import find_bin, same_process


def _out(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def lead_out(res: dict, cfg: dict | None = None) -> None:
    """A run's result as the lead is handed it: one JSON line when nothing needs its eyes, else the whole result
    (ccx/leadview.py; `output.lead full` restores the whole one always)."""
    from .. import leadview
    if cfg is None:
        from ..config import load_config, paths
        cfg = load_config(paths())
    obj, one = leadview.render(res, cfg)
    print(leadview.dumps(leadview.with_headline(obj), one))


def human_tail(lines: list[str], stream=None) -> None:
    """A few plain lines after the JSON, only when stdout is a terminal: a person reads them. Leads and scripts read
    stdout through a pipe and get the JSON byte for byte as before."""
    stream = stream or sys.stdout
    try:
        tty = stream.isatty()
    except (AttributeError, ValueError, OSError):
        tty = False
    if tty and lines:
        print("\n" + "\n".join(lines), file=stream)


def hook_text(text: str, as_: str | None) -> str:
    """What a session hook prints. Codex (0.164) reads hook output that starts with '[' or '{' as JSON, and when it
    isn't, the hook counts as failed and nothing reaches the conversation (H7: every ccx line starts with '[ccx').
    A plain first line keeps it text."""
    if as_ == "codex" and text.lstrip()[:1] in ("[", "{"):
        return "From ccx (shared memory and delegated work):\n" + text
    return text


def _provider_lead(cli: str, env, cfg: dict | None = None) -> str | None:
    """The [providers] entry this Claude Code / Codex lead is pointed at, so a DeepSeek model behind Claude Code
    counts as DeepSeek. Claude Code: its ANTHROPIC_BASE_URL equals the provider's ("$NAME" read from `env`). Codex:
    config.toml's top-level model_provider is one a provider selects (`-c model_provider=...` given on Codex's own
    command line is not visible to the commands it runs; set CCX_LEAD then)."""
    from ..config import codex_home, load_config, provider_has_url
    want = ""
    if cli == "claude":
        want = (env.get("ANTHROPIC_BASE_URL") or "").rstrip("/")
        if not want or "api.anthropic.com" in want:
            return None
    elif cli == "codex":
        import tomllib
        try:
            want = str(tomllib.loads((codex_home() / "config.toml").read_text(encoding="utf-8"))
                       .get("model_provider") or "")
        except (OSError, ValueError):
            return None
        if not want or want == "openai":
            return None
    try:
        provs = (cfg or load_config()).get("providers") or {}
    except Exception:  # noqa: BLE001
        return None
    for name, pv in provs.items():
        if (pv.get("agent") or "claude") != cli:
            continue
        if cli == "claude" and provider_has_url(pv, want, env):
            return name
        if cli == "codex" and f'model_provider="{want}"' in [str(x) for x in pv.get("args") or []]:
            return name
    return None


# What Codex sets for the commands it runs: its adapter's lead_env (kept under this name for its takeover reader)
from ..agents.codex import RUN_VARS as CODEX_RUN_VARS  # noqa: E402


def _leads_innermost_first() -> list:
    """The adapters that say which variables they set for the commands they run (lead_env), the last added first:
    a tool started from another tool's terminal is the innermost one (dsh before Claude Code before Codex, #1199)."""
    from ..agents import all_adapters
    return [ad for ad in reversed(all_adapters()) if ad.lead_env]


def lead_identity(env=None, cfg: dict | None = None) -> str:
    """Who is running this command, from the environment: a lead tool (claude, codex, dsh: any adapter with
    lead_env), the provider behind one (deepseek through Claude Code, deepseek-codex through Codex), or "user" at a
    plain terminal. CCX_LEAD names it outright."""
    env = os.environ if env is None else env
    if env.get("CCX_LEAD"):
        return env["CCX_LEAD"]
    for ad in _leads_innermost_first():
        if any(env.get(k) for k in ad.lead_env):
            return _provider_lead(ad.name, env, cfg) or ad.name
    return "user"


def detach(args: list[str], log: Path, env: dict):
    """Start `ccx <args>` detached (hidden console), its output into `log`: `ccx run --bg`, `ccx discuss --bg`.
    Returns the Popen, for a caller that waits on it in the same call (`ccx run --bg --wait N`)."""
    import subprocess
    from ..config import ccx_argv
    from ..winproc import BACKGROUND as kw   # hidden console: its git/codex/claude calls pop no windows
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "w", encoding="utf-8") as lf:
        return subprocess.Popen([*ccx_argv(), *[x for x in args if x != "--bg"]], stdout=lf,
                                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env={**os.environ, **env},
                                cwd=os.getcwd(), **kw)


def _caller(explicit: str | None) -> str:
    return explicit or lead_identity()


def read_user_text(path) -> str:
    """Text from a file the person wrote by hand. Only a BOM at the very start is dropped (Windows PowerShell 5.1
    adds one with `Set-Content -Encoding utf8` and `Out-File -Encoding utf8`); everything else is read as before."""
    return Path(path).read_text(encoding="utf-8-sig")


def _brief(args) -> str:
    if getattr(args, "brief_file", None):
        if hasattr(args, "_grant_files"):
            return args._grant_files["brief_file"]
        return read_user_text(args.brief_file)
    if args.brief and args.brief != ["-"]:
        return " ".join(args.brief)
    if not sys.stdin.isatty():
        return sys.stdin.read()
    raise SystemExit("give the task as text, --brief-file FILE, or on stdin")


def _target(to: str, caller: str, pool: list[str] | None = None) -> str:
    """The agent `--to auto` starts from before quota and readiness have their say: the first of `pool` (default:
    auto_pool()) made by another vendor than the caller, else the first of the pool. With Codex and Claude Code both
    installed: codex, or claude when the caller is codex (#1199 keeps that)."""
    if to != "auto":
        return to
    from ..agents import same_vendor
    pool = auto_pool()[0] if pool is None else pool
    other = [ag for ag in pool if not same_vendor(ag, caller)]
    return (other or pool or ["codex"])[0]


def auto_installed(cfg: dict) -> tuple[list[str], list[str]]:
    """The installed agents `--to auto` may pick by itself, in two groups: (the installed ones of
    agents.auto_routed(), the other installed ones that can work on a subscription and have a model). auto_pool picks
    from the first, else the second; `ccx doctor` asks the same question (one of them non-empty = ccx can take
    work here), so the two never disagree (#1199)."""
    from ..agents import NAMES, auto_routed, get
    routed = list(auto_routed())
    have = auto_agents(cfg, installed_agents())
    pool = [ag for ag in routed if ag in have]
    rest = [ag for ag in have if ag not in routed and ag in NAMES
            and get(ag).can_work and not get(ag).pay_per_token]
    return pool, rest


def auto_pool(cfg: dict | None = None) -> tuple[list[str], str | None]:
    """Who `--to auto` may pick by itself on this machine, and a line for the person when an installed agent is
    left out or used in place of the usual ones (#1199). The installed agents of agents.auto_routed() (they can work
    and ccx reads their quota); when none of those is installed, the installed agents that can work on a
    subscription. Never one that ships no model while the tiers table gives it none (agents.has_model): it is neither
    picked nor suggested. Nothing installed at all: auto_routed() as it was, so the error names the usual CLI."""
    from ..agents import auto_routed
    if cfg is None:
        from ..config import load_config, paths
        cfg = load_config(paths())
    routed = list(auto_routed())
    pool, rest = auto_installed(cfg)
    if pool:
        if not rest or len(pool) == len(routed):
            return pool, None
        alt, one = rest[0], len(pool) == 1
        return pool, (f"--to auto picks {pool[0] if one else 'among ' + ', '.join(pool)}: ccx reads "
                      f"{'its' if one else 'their'} quota, not {alt}'s. To use {alt}, name it: --to {alt}; or keep "
                      f"it for building: ccx roles set build {alt}:auto, then ccx run --role build")
    if rest:
        return rest, (f"only {', '.join(rest)} installed: --to auto uses it, though ccx cannot read its quota "
                      "(quota does not steer the pick)")
    return routed, None


def _tier(tier: str, text: str, files: int) -> tuple[str, dict | None]:
    if tier != "auto":
        return tier, None
    r = router.classify(text, files)
    return r.tier, r.as_dict()


def _guessed_difficulty(p, cfg: dict, spec: dict, agents: list[str]) -> float | None:
    """routing.guess_difficulty (experimental, off): a difficulty for a run nobody gave one, so that what was learned
    picks its model too: the middle of the [cold_start] band of the tier the words of the task give. None: as without
    the setting (it is off, a tier was named, the task is too small to hand over, or a model
    [tiers] gives one of `agents` is not rated: ranking the others only would shut that one out)."""
    from ..plan import difficulty_of_tier, tier_models
    from ..small_tasks import enabled
    if (not enabled(cfg, "guess_difficulty") or spec.get("tier", "auto") != "auto" or spec.get("_sizing_only")):
        return None
    tier, _ = _tier("auto", spec.get("brief", ""), int(spec.get("files") or 0))
    named = {x for x in tier_models(cfg) if x[0] in agents}
    if (tier == "T0" and not spec.get("force") or {agent for agent, _ in named} != set(agents)
            or not learn.all_rated(p, named)):
        return None
    return difficulty_of_tier(cfg, "T1" if tier == "T0" else tier)


def _agent_of_model(model: str, cfg: dict | None = None) -> str | None:
    """Whose model a bare name is: the [tiers] column that has it, else a guess from how the name starts."""
    named = tiermodels.agent_of(cfg or {}, model)
    if named:
        return named
    m = model.lower()
    if m.startswith(("gpt", "o3", "o4", "codex")):
        return "codex"
    if m.startswith(("claude", "haiku", "sonnet", "opus")):
        return "claude"
    if m.startswith(("gemini", "flash", "pro")) or m in ("flash-lite", "auto"):
        return "gemini"
    return None


def lead_session_id(caller: str | None = None) -> str | None:
    """The conversation the lead is in right now (its adapter's session_env, set by Claude Code / Codex / dsh for
    the commands they run). The caller's own variable wins: a Codex started from inside Claude Code also inherits
    Claude's. Then the others, the innermost first, as lead_identity checks them."""
    from ..agents import NAMES, all_adapters, get
    own = get(caller).session_env if caller in NAMES else ()
    rest = tuple(k for ad in reversed(all_adapters()) for k in ad.session_env if k not in own)
    for k in ("CCX_LEAD_SESSION", *own, *rest):
        if os.environ.get(k):
            return os.environ[k]
    return None


CONTINUE_WINDOW_SEC = 3600      # the prompt cache lives 1 h: older sessions would be re-read at full price


CONTINUE_MAX_DEPTH = 5          # after 5 tasks in one sub-session, start fresh (its context keeps growing)


def _session_keeps_mode(agent: str) -> bool:
    """The agent's read-only / write is set when its session starts (dsh: an environment variable) and a resumed
    session keeps it: seen on a real dsh 0.2.1-rc.3 run, where a write task continued in a read-only session could
    not edit (2026-10-25). Claude and Codex take their permission flags on every call."""
    from ..agents import NAMES, get
    return agent in NAMES and get(agent).run_env is not None


def find_continuable(p, lead: str | None, cwd: Path, to: str, mode: str | None = None) -> str | None:
    """Same lead conversation + same folder + same agent + recent + ended cleanly -> its session can take the
    next task, so the sub-agent keeps what it already read instead of re-reading the repo. Not across read/write
    for an agent whose session keeps the permission it started with."""
    if not lead:
        return None
    from ..archive import archived_ids
    gone = archived_ids(p, after_run=False)     # archived right after its run: it comes back when continued
    here = str(cwd.resolve())
    for r in reversed(ledger.rows(p)):
        if r.get("type") or r.get("lead_session") != lead:
            continue
        if time.time() - (r.get("ts") or 0) > CONTINUE_WINDOW_SEC:
            return None
        if r.get("cwd") != here or r.get("to") != to or r.get("ephemeral"):
            continue
        # env: a session whose sub-agent could not start a process here is not continued (the next task would meet
        # the same wall in it); the new run starts fresh, and a resume of that run needs --env-fixed
        if r.get("kind") in ("quota", "capacity", "auth", "timeout", "user_stopped", "interrupted", "env") or not r.get("session_id")                 or r["run_id"] in gone:
            return None
        if int(r.get("continue_depth") or 0) + 1 >= CONTINUE_MAX_DEPTH:
            return None
        if mode and r.get("mode") and r["mode"] != mode and _session_keeps_mode(to):
            return None
        return r["run_id"]
    return None


CLAIM_MAX_AGE_SEC = 1800    # a claim is read only this long: guards against a reused pid being "alive" for ever
CLAIM_LOCK_TIMEOUT_SEC = 5


def _claim_file(p, session_id: str) -> Path:
    return p.state / "session-claims" / (re.sub(r"[^\w.-]", "_", session_id)[:120] or "_")


def _record_of_pid(p, pid: int, scan: int = 300) -> bool:
    """Has a run of this ccx process written its ccx_pid into run.json yet (delegate.on_start)? From then on
    delegate._busy() sees the session while the run works, and the claim is no longer read."""
    try:
        dirs = sorted((d for d in p.runs.iterdir() if d.is_dir()), reverse=True)[:scan]
    except OSError:
        return False
    for d in dirs:
        try:
            rec = ledger.read_record(d / "run.json") or {}
            # #1045: a leftover record whose number the claimant took over later is not this process's record
            if rec.get("ccx_pid") == pid and same_process(pid, rec.get("ccx_start")):
                return True
        except (OSError, ValueError):
            continue
    return False


def foreign_claim(p, session_id: str) -> int | None:
    """The pid of another live ccx process whose claim on this session still counts (see claim_session), else None.
    Reads only: no lock, nothing written, and a missing or broken claim counts as none."""
    from ..runners import pid_alive
    try:
        c = json.loads(_claim_file(p, session_id).read_text(encoding="utf-8"))
        other, ts = int(c["pid"]), float(c["ts"])
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return None                                     # none, or broken: as none
    # a pid no process can have is broken too: pid_alive raises on a huge one, and POSIX kill(-1, 0) says "alive"
    if (0 < other < 2 ** 31 and other != os.getpid() and time.time() - ts < CLAIM_MAX_AGE_SEC and pid_alive(other)
            and not _record_of_pid(p, other)):
        return other
    return None


def claim_session(p, run_id: str) -> str | None:
    """#839: the session an automatic continue picked must not be in use. Under archive.lock (the one lock the run
    start-up already takes): a run alive in that session (delegate._busy), or the claim of another live ccx process
    whose run has not written its ccx_pid yet (its set-up can take long: archive restore, git snapshot), means busy.
    The answer is the reason as text and the caller starts a new session. Otherwise this process claims it
    (state/session-claims/<session>: pid + time) and None comes back. A claim that is broken, owned by a dead pid, taken
    over by a run record or older than CLAIM_MAX_AGE_SEC counts as none. If the lock cannot be taken or anything else
    goes wrong, the answer is also a reason (cannot tell whether it is in use: new session), never a failed run. Not
    for `ccx resume` or --seat: a person's explicit choice of a session keeps failing when it is busy. Those two only
    read the claim (foreign_claim, through delegate.refuse_if_busy, #855) and write none; every run that continues a
    session holds it while it prepares and runs (sessionguard.hold_session, #1216), and that hold counts here too."""
    try:
        prev = ledger.load_run(p, run_id)
        sid = prev.get("session_id")
        from ..delegate import _busy
        from ..sessionguard import lock
        with lock(p, timeout=CLAIM_LOCK_TIMEOUT_SEC):
            busy = _busy(p, prev)
            if busy:
                return f"it is in use: run {busy} is working in it"
            if not sid:
                return None
            other = foreign_claim(p, sid)
            if other:
                return f"it is in use: process {other} has taken it for another run that is still starting"
            from ..sessionguard import held_elsewhere
            if held_elsewhere(p, sid):           # #1216: a `ccx resume` (or --seat) of it is preparing or running
                return "it is in use: another ccx process holds it for a run it is starting or running"
            f = _claim_file(p, sid)
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps({"pid": os.getpid(), "ts": time.time()}), encoding="utf-8")
            import atexit
            atexit.register(release_claim, p, sid)      # the run ended or failed: this process lets go
    except Exception as e:  # noqa: BLE001 — no lock or an odd state: a new session, never a failed run
        return f"cannot tell whether it is in use, ccx could not take the session lock or read its state ({type(e).__name__}: {e})"
    return None


def release_claim(p, session_id: str) -> None:
    """Remove this process's own claim on the session (never another process's), under the lock; when the lock is not
    free within a second or anything fails, leave it (an old claim is ignored by the next reader)."""
    try:
        from ..sessionguard import lock
        with lock(p, timeout=1):
            f = _claim_file(p, session_id)
            if int(json.loads(f.read_text(encoding="utf-8")).get("pid", -1)) == os.getpid():
                f.unlink()
    except Exception:  # noqa: BLE001
        pass


SEAT_WINDOW_SEC = 7 * 86400    # a named seat keeps its session a week (re-reading after the cache expires is
SEAT_MAX_DEPTH = 30             # still cheaper than starting over); after 30 tasks it starts fresh


def find_seat(p, seat: str, cwd: Path, to: str) -> str | None:
    """The last run of a named seat ("reviewer") in this folder on this agent: its session takes the next task."""
    from ..archive import archived_ids
    gone = archived_ids(p)
    here = str(cwd.resolve())
    for r in reversed(ledger.rows(p)):
        if r.get("type") or r.get("label") != f"seat:{seat}" or r.get("cwd") != here or r.get("to") != to:
            continue
        if time.time() - (r.get("ts") or 0) > SEAT_WINDOW_SEC or r["run_id"] in gone or not r.get("session_id"):
            return None
        if r.get("kind") in ("quota", "capacity", "auth", "timeout", "user_stopped", "interrupted", "env") or                 int(r.get("continue_depth") or 0) + 1 >= SEAT_MAX_DEPTH:
            return None
        return r["run_id"]
    return None


def installed_agents() -> list[str]:
    """Routing only considers agents whose CLI is actually on this machine (auto-discovery)."""
    return [a for a in DELEGATE_AGENTS if find_bin(a)]


def auto_agents(cfg: dict, found: list[str], tier: str | None = None) -> list[str]:
    """Those of the installed agents ccx may pick on its own (agents.has_model): for one tier, or for any."""
    from ..agents import has_model
    return [a for a in found if has_model(a, cfg, tier)]


def parse_quota(items: list[str] | None) -> dict:
    """["claude=0.4", "codex=85"] -> {"claude": 0.4, "codex": 0.85} (a fraction or a percentage)."""
    out = {}
    for q in items or []:
        ag, _, v = q.partition("=")
        out[ag.strip()] = float(v) if float(v) <= 1 else float(v) / 100
    return out


def provider_agents(cfg: dict) -> list[str]:
    """Provider agents (e.g. deepseek) whose key is set and whose CLI is installed."""
    out = []
    for name, pv in (cfg.get("providers") or {}).items():
        keys = [str(v)[1:] for v in (pv.get("env") or {}).values() if str(v).startswith("$")]
        if find_bin(pv.get("agent", "claude")) and all(os.environ.get(k) for k in keys):
            out.append(name)
    return out


def cash_ready(p, cfg: dict, quota: dict) -> list[str]:
    """Pay-per-token agents that may take work now: key set and under today's cap. Whether they win is the total
    cost's call (their money against the subscriptions' quota at its shadow price), not a quota threshold."""
    try:
        cash = learn.module(p, "routing").load_priors().get("cash") or {}
    except Exception:  # noqa: BLE001
        return []
    out = []
    for ag in provider_agents(cfg):
        cap = (cfg["providers"][ag] or {}).get("daily_usd")
        if ag in cash.get("agents", []) and (cap is None or ledger.spent_today(p, ag) < float(cap)):
            out.append(ag)
    return out


def _maybe_probe_claude(p, cfg: dict, agents: list[str], given: dict) -> None:
    """Legacy helper name; both subscriptions share the age gate, keeping the old Claude opt-outs."""
    from .. import quota
    quota.maybe_refresh(p, cfg, agents, given)


def default_effort(cfg: dict, agent: str, fallback: str) -> str:
    """The effort to give `agent` when none was asked for. A tool that takes no effort setting says so in the tier
    table with effort "default" in every tier (Gemini CLI today); it gets "default" (nothing passed), any other
    gets `fallback` (#1199 step 4: read from the table, not from the tool's name). The one place that decides it."""
    from .install import tier_spec_safe
    specs = [tier_spec_safe(cfg, t, agent) for t in ("T1", "T2", "T3", "T4")]
    specs = [s for s in specs if s]
    return "default" if specs and all(s.get("effort") == "default" for s in specs) else fallback


@quota.reading_scope()
def resolve(spec: dict, caller: str, p, cfg: dict) -> tuple[dict | None, dict]:
    """One task spec (CLI flags or a batch entry) -> (Request kwargs, routing info).
    kwargs is None when the answer is "don't delegate" (do it yourself / split first).

    Order: explicit --model/--effort  >  rubric (task-routing, learns from outcomes)  >  --tier  >
    keyword heuristic (fallback when no rubric is given)."""
    to = spec.get("to") or "auto"
    from ..plan import auto_quota_agents, quota_candidates
    pool, pool_note = auto_pool(cfg) if to == "auto" else (None, None)
    refresh_agents = ([spec["provider"]] if spec.get("provider") else quota.refresh_order() if to == "auto"
                      else [to])
    _maybe_probe_claude(p, cfg, refresh_agents, spec.get("quota") or {})
    # the model pick: --tradeoff, else defaults.tradeoff, as before. A tier the person picked in their settings
    # (`ccx config set policy.picked <tier>`) is the whole-workflow tier when the lead names none (who does it, the
    # size band), but it does not change the models: the delegated part picks them like save (DECISIONS, tiers)
    tradeoff = spec.get("tradeoff") or cfg["defaults"].get("tradeoff", "save")
    policy_tier = spec.get("tradeoff") or picked_tier(cfg) or tradeoff
    route = {"tradeoff": tradeoff}
    if pool_note:
        route["auto_note"] = pool_note
    from ..self_first import decision
    gate = None if spec.get("_self_first_advisory") else decision(p, cfg, spec, caller)
    if gate is not None:
        route["self_first"] = gate
        if gate["applied"]:
            route["advice"] = "do-it-yourself: " + gate["why"]
            return None, route
    if spec.get("no_ab"):                     # kept in the ledger: ledger.is_eval leaves such runs out
        route["no_ab"] = True
    if spec.get("minutes"):
        route["minutes"] = float(spec["minutes"])
    rubric = {k: spec[k] for k in learn.RUBRIC_KEYS[1:] if spec.get(k)}
    given_files = int(spec.get("files") or 0)      # the lead's own estimate (sizing a tier), before any guess below
    if spec.get("brief") and (rubric or spec.get("minutes")):
        from ..signals import measure        # what the brief and the folder show, the same for everyone
        obj = measure(spec["brief"], Path(spec.get("cwd") or os.getcwd()))
        if obj:
            route["objective"] = obj
            if not spec.get("files"):
                spec = {**spec, "files": obj["suggests"]["files"]}
            if rubric and "coupling" not in rubric:
                rubric["coupling"] = obj["suggests"]["coupling"]
    if spec.get("b") is not None:
        route["b"] = float(spec["b"])
    elif rubric or spec.get("minutes"):
        b_rub = None
        if rubric:
            rubric["files"] = int(spec.get("files") or 1)
            b_rub = learn.difficulty(p, rubric)
            route["rubric"] = rubric
        d = learn.combine_difficulty(p, b_rub, spec.get("minutes"), caller)
        route["b"], route["difficulty"] = d["b"], d["parts"]
    if "b" in route:
        tp = tier_policy(p, cfg, {**spec, "files": given_files}, policy_tier)
        if tp:
            route["policy"] = tp

    if spec.get("provider"):
        pv = (cfg.get("providers") or {}).get(spec["provider"])
        if not pv:
            raise ValueError(f"unknown provider {spec['provider']!r}")
        model = spec.get("model") or (pv.get("models") or [None])[-1]
        if not model:
            raise ValueError(f"provider {spec['provider']} needs --model")
        route["source"] = f"provider:{spec['provider']}"
        return {"to": spec["provider"], "model": model, "effort": spec.get("effort") or "low",
                "tier": "auto", "route": route, "provider": spec["provider"]}, route
    if spec.get("model"):
        agent = to if to != "auto" else (_agent_of_model(spec["model"], cfg) or _target("auto", caller, pool))
        route["source"] = "explicit"
        return {"to": agent, "model": spec["model"], "effort": spec.get("effort") or default_effort(cfg, agent, "medium"),
                "tier": "auto", "route": route}, route
    agents = None
    named_tier = None
    guessed = _guessed_difficulty(p, cfg, spec, pool if to == "auto" else [to]) if "b" not in route else None
    if guessed is not None:
        route.update(b=guessed, b_from="keywords")
        # it ranks the tools the words choose among (none paid per token), once ccx learned something about them. Until
        # then, or with nothing task-routing can start, the words pick as ever; the outcome is learned from all the same
        agents = list(pool) if to == "auto" else [to]
        if spec.get("_by_words") or not learn.has_history(p, agents, learn.task_kind(spec.get("mode"), spec.get("kind"))):
            agents = None
    elif "b" in route and spec.get("tier", "auto") == "auto":
        agents = ((auto_agents(cfg, installed_agents()) or list(auto_routed()))
                  + cash_ready(p, cfg, spec.get("quota") or {}) if to == "auto" else [to])
        if to == "auto":
            # none of the agents ccx reads quota for is installed: the installed ones that can work on a
            # subscription (auto_pool; never a pay-per-token one the cash rule did not authorise)
            agents = auto_quota_agents(cfg, agents) or list(pool)
            if not learn.rated(p, agents):
                # e.g. only antigravity, given a model in tiers.toml: task-routing has no price rows for it, so
                # the difficulty cannot rank it; pick by tier as without --b rather than fail (#1199)
                route["unrated"] = (f"task-routing has no price rows for {', '.join(agents)}: --to auto picks "
                                    "by tier instead of by difficulty")
                agents = None
        elif not learn.rated(p, agents):
            # a named agent with no price rows (antigravity; dsh, rated under another name): task-routing cannot rank
            # it, so it runs on the tier the difficulty maps to, with the model tiers.toml gives it there (#1235)
            named_tier, route["unrated"] = _named_unrated_tier(cfg, to, learn.task_kind(spec.get("mode"),
                                                               spec.get("kind")), route["b"])
            agents = None
    if agents is not None:
        ranked = quota_candidates(p, cfg, agents, spec.get("quota"))
        route["quota_routing"] = ranked
        if ranked.get("message"):
            route["quota_note"] = ranked["message"]
        if ranked["all_tight"]:
            route["advice"] = ranked["message"]
            if to == "auto" and not spec.get("force"):
                return None, route
        eligible = ranked["eligible"] if to == "auto" and ranked["eligible"] else agents
        from ..allowlist import predicate
        # #1059: ccx picks among the models the list allows, not one it then refuses. #1314: not when the pick only
        # sizes the effort for a model the person's role already fixed; the list is checked for that model when it runs
        allow = None if spec.get("_sizing_only") else predicate(cfg)
        if guessed is not None:
            from ..plan import in_tiers         # among the models [tiers] names: the person's own choice of models holds
            allow = in_tiers(cfg, allow)
        pick_args = (p, route["b"], eligible, tradeoff)
        pick_kw = dict(max_escalations=int(cfg["defaults"].get("max_escalations", 1)), mode=spec.get("mode"),
                       kind=spec.get("kind"), quota=spec.get("quota"), risk=spec.get("risk"))
        try:
            pk = learn.pick(*pick_args, **pick_kw, allow=allow)
        except Exception as e:  # noqa: BLE001 — a broken skill copy too: a run nobody gave a difficulty needs none
            if guessed is not None:
                return resolve({**spec, "_by_words": True}, caller, p, cfg)
            if allow is None or not isinstance(e, ValueError):
                raise
            learn.pick(*pick_args, **pick_kw)       # without the list too: the error is not the list's, say it as it is
            from ..allowlist import ModelNotAllowed     # a refusal, as it was when ccx picked first and the run said no
            raise ModelNotAllowed("not delegated, not started: none of the models task-routing can rank for "
                                  f"{', '.join(eligible)} is in security.allowed_models; name a listed one with "
                                  "--model, or add one to the list")
        route["kind"] = learn.task_kind(spec.get("mode"), spec.get("kind"))
        from ..plan import cold_start
        cold = None if guessed is not None else cold_start(       # #426: experimental, off unless switched on
            p, cfg, spec, route, pk, eligible, max_esc=int(cfg["defaults"].get("max_escalations", 1)))
        if cold:
            pk = {**pk, **{k: cold[k] for k in ("rung", "agent", "model", "effort", "ladder")}}
        route.update(source="task-routing", rung=pk["rung"], ladder=pk["ladder"], p=pk["p"],
                     chain_p=pk["chain_p"], expected_usd=pk.get("expected_usd"))
        if cold:
            for key in ("p", "chain_p", "expected_usd"):          # task-routing's odds were for another rung
                route.pop(key, None)
        if pk.get("stale"):
            route["stale"] = pk["stale"]
        if pk.get("advice") and not spec.get("force") and spec.get("person_to") \
                and pk["advice"].startswith("do-it-yourself"):
            route["cheaper_self"] = PERSON_TO_NOTE
        elif pk.get("advice") and not spec.get("force") and guessed is None:      # a guess sends no work back
            route["advice"] = pk["advice"]
            return None, route
        from .. import trial
        rate = float(os.environ.get("CCX_AB_RATE") or cfg["defaults"].get("ab_self_rate", 0) or 0)
        # only the run of a proposal the person's picked tier pre-authorised skips the random A/B self-run and the
        # trial (the tier decided who does it). A plain --tradeoff (project-manager passes --tradeoff save) is a
        # model pick and keeps A/B and the H11 trial exactly as before
        explicit = bool(spec.get("tier_preauth")) or guessed is not None        # nor does it make a sample of it
        tr = (trial.active(p) if reads_lead(caller) and not spec.get("force") and not spec.get("no_ab")
              and not explicit else None)
        if tr:                                # H11: a formal comparison is running: balanced halves
            route.update(trial=tr["id"], bucket=trial.bucket(route["kind"], route["b"]))
            self_run = trial.assign(p, tr, route["kind"], route["b"]) == "self"
        else:
            self_run = (rate > 0 and reads_lead(caller) and not spec.get("force") and not spec.get("no_ab")
                        and not explicit and random.random() < rate)
        if self_run:
            route["ab"] = _ab_open(p, caller, route["b"], pk["rung"], spec.get("brief", ""),
                                   size=ab_size_signals(route, spec),
                                   **({"trial": tr["id"], "bucket": route["bucket"], "kind": route["kind"],
                                       "lead_session": lead_session_id(caller)} if tr else {}))
            why = (f"the {tr['id']} comparison puts about {tr['rate']:.0%} of tasks on your side" if tr else
                   f"randomly chosen ~{rate:.0%} of tasks")
            route["advice"] = (f"ab-sample: do this one yourself ({why}, to measure what delegating saves), then "
                               f"run `ccx ab done {route['ab']} --ok 1|0`. Opt out: --no-ab")
            return None, route
        return {"to": pk["agent"], "model": pk["model"], "effort": pk["effort"], "tier": "auto",
                "route": route}, route
    if named_tier:
        tier, why = named_tier, None
    else:
        tier, why = _tier(spec.get("tier", "auto"), spec.get("brief", ""), int(spec.get("files") or 0))
    route.update(source="tier" if named_tier or spec.get("tier", "auto") != "auto" else "keywords", tier=tier)
    if why:
        route["why"] = why
    if tier == "T0" and not spec.get("force"):
        if spec.get("person_to"):
            route["cheaper_self"] = PERSON_TO_NOTE
        else:
            route["advice"] = "do-it-yourself: delegating costs more than the task"
            return None, route
    if tier == "T0":
        tier = "T1"
    target = _target(to, caller, pool)
    from ..allowlist import predicate
    allow = predicate(cfg)
    candidates = [ag for ag in pool or () if cfg["tiers"].get(tier, {}).get(ag)]     # only used with --to auto
    if allow is not None:      # #1059: --to auto takes an agent whose tier model the list allows, if there is one
        candidates = [ag for ag in candidates if allow(ag, cfg["tiers"][tier][ag].get("model"))]
    ranked = quota_candidates(p, cfg, candidates if to == "auto" else [target], spec.get("quota"))
    route["quota_routing"] = ranked
    if ranked.get("why"):
        if isinstance(route.get("why"), dict):
            route["why"]["readiness"] = ranked["why"]
        else:
            route["why"] = {"readiness": ranked["why"]}
    if ranked.get("message"):
        route["quota_note"] = ranked["message"]
    if to == "auto" and ranked["all_tight"] and not spec.get("force"):
        route["advice"] = ranked["message"]
        return None, route
    if to == "auto" and ranked["eligible"] and (target in ranked["tight"] or
            (target in ranked.get("unready", {}) and target not in ranked["eligible"])
            or (allow is not None and target not in candidates)):
        target = ranked["eligible"][0]
    return {"to": target, "tier": tier, "route": route}, route


def _named_unrated_tier(cfg: dict, agent: str, kind: str, b: float) -> tuple[str | None, str]:
    """#1235: `--to <agent> --b N` for an agent task-routing has no price rows for. -> (tier, the line route.unrated
    carries). The tier is the one the [cold_start] bands map `b` to; when tiers.toml gives the agent no model there
    (or security.allowed_models does not list it) the nearest tier that has a listed one, a higher one first. None
    (the tier then comes from the words of the task, as without --b) when there is no [cold_start] table or the agent
    has no model in any tier: the run then says what to add (the hint of `plan.first_plan`). When every model it has
    is left out by security.allowed_models: ModelNotAllowed, as for the agents task-routing ranks (#1059)."""
    from ..agents import model_hint
    from ..allowlist import ModelNotAllowed, predicate
    from ..plan import COLD_START_TIERS, tier_for_difficulty
    base = (f"task-routing has no price rows for {agent}: --to {agent} runs on the tier its difficulty b={b:g} maps "
            "to ([cold_start] bands) instead of being ranked")
    want = tier_for_difficulty(cfg, kind, b)
    if want is None:
        return None, (f"task-routing has no price rows for {agent} and there is no [cold_start] table to map "
                      f"difficulty b={b:g} to a tier: --to {agent} picks a tier by the words of the task")
    configured = {t: (cfg.get("tiers", {}).get(t) or {}).get(agent) for t in COLD_START_TIERS}
    configured = {t: s["model"] for t, s in configured.items() if isinstance(s, dict) and s.get("model")}
    if not configured:
        return None, (f"task-routing has no price rows for {agent}, and tiers.toml gives it no model in any tier, so there "
                      f"is no tier to run it on{model_hint(agent)}")
    allow = predicate(cfg)
    usable = {t: m for t, m in configured.items() if allow is None or allow(agent, m)}
    if not usable:
        raise ModelNotAllowed(f"not delegated, not started: none of the models tiers.toml gives {agent} "
                              f"({', '.join(dict.fromkeys(configured.values()))}) is in security.allowed_models; "
                              "name a listed one with --model, or add one to the list")
    at = COLD_START_TIERS.index(want)
    tier = min(usable, key=lambda t: (abs(COLD_START_TIERS.index(t) - at), -COLD_START_TIERS.index(t)))
    if tier == want:
        return tier, f"{base}: {tier}"
    why = ("security.allowed_models does not list it" if want in configured else "tiers.toml gives it no model there")
    return tier, f"{base}: {want}, but {why}, so the nearest tier with a usable model, {tier}"


PERSON_TO_NOTE = ("small enough that doing it yourself would be cheaper; delegated anyway because you named --to "
                  "(a lead's call without --force is still refused)")


def person_named_to(caller: str, to: str | None, force: bool = False) -> bool:
    """Did a person at a plain terminal (no lead tool detected, or --from user) name the sub-agent themselves? Then a
    too-small task is still delegated, with one line saying it would be cheaper to do it yourself: the README's first
    command was refused as do-it-yourself in the 2026-10-29 new-user walkthrough. A lead's call keeps the refusal (the
    agent-delegate skill relies on it)."""
    return caller == "user" and bool(to) and to != "auto" and not force


def tier_policy(p, cfg: dict, spec: dict, tradeoff) -> dict | None:
    """The whole-workflow tier for this task (task-routing tier_plan, [policy.*] in config): who does it (self |
    ccx2 | direct), its size band, and whether the person picked the tier (explicit: this is the tier set in the
    person's settings, `policy.picked`; a --tradeoff the lead passes is only a model pick and authorises nothing).
    A bad [policy] entry does not stop routing: it comes back as {"error": ...} (no mode), and an explicit tier then
    falls back to offer-first; `ccx doctor` shows the same error."""
    picked = picked_tier(cfg)
    explicit = bool(picked) and str(tradeoff) == picked
    try:
        tp = learn.tier_plan(p, tradeoff, spec.get("brief", ""), spec.get("minutes"), int(spec.get("files") or 0),
                             int(spec.get("lead_ctx") or 0), cfg.get("policy"))
    except Exception as e:  # noqa: BLE001 — a bad [policy] entry must not stop routing
        return {"error": f"tier plan failed ({type(e).__name__}: {e}); check config [policy.*]",
                "tier": str(tradeoff), "explicit": explicit}
    if tp:
        tp["explicit"] = explicit
    return tp


def picked_tier(cfg: dict) -> str:
    """The tier the person picked for all work (`ccx config set policy.picked balanced`; "" = none, shipped)."""
    v = str(((cfg.get("policy") or {}).get("picked")) or "").strip().lower()
    return v if v in ("save", "balanced", "fast", "cheapest") else ""


SIZE_SIGNALS = ("estimate_files", "estimate_minutes", "band", "coupling", "clarity")   # the keys, in one place


def ab_size_signals(route: dict, spec: dict) -> dict:
    """#433: the size signals a delegated run's ledger row carries (estimate_files, estimate_minutes, band, coupling,
    clarity: the tier plan's and the rubric's values, as plan/ledger record them), for an A/B self-run sample, so the
    two arms can be compared on them. Only what was given or measured; nothing is guessed."""
    tp = route.get("policy") or {}
    sig = tp.get("signals") or {}
    rub = route.get("rubric") or {}
    # minutes: the tier plan's; the lead's own --minutes only when there is no plan (an older task-routing skill
    # copy returns none, a bad [policy] returns an error entry), so a given estimate is not lost
    out = dict(zip(SIZE_SIGNALS, (sig.get("files") or None,
                                  sig.get("minutes") or route.get("minutes") or spec.get("minutes") or None,
                                  tp.get("band"), rub.get("coupling"), rub.get("clarity"))))
    return {k: v for k, v in out.items() if v is not None}


def _ab_open(p, caller: str, b: float, rung: str, brief: str, size: dict | None = None, **extra) -> str:
    ab_id = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    d = p.state / "ab"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{ab_id}.json").write_text(json.dumps({"id": ab_id, "caller": caller, "b": b, "would_route": rung,
                                                 "brief_chars": len(brief), "ts": time.time(), **(size or {}), **extra}),
                                     encoding="utf-8")
    return ab_id


def apply_mode(spec: dict) -> dict:
    """Fill spec["mode"] from the task text when no --mode was given (ccx/modes.py); keep how it was decided."""
    from ..modes import resolve_mode
    m = resolve_mode(spec.get("mode"), spec.get("brief", ""))
    spec.update(mode=m["mode"], mode_source=m["source"], mode_why=m["why"])
    return m


def _spec_from_args(a, text: str) -> dict:
    return {"no_ab": getattr(a, "no_ab", False), "to": a.to, "brief": text, "tier": a.tier, "files": a.files, "model": a.model,
            "effort": a.effort, "b": a.b, "coupling": a.coupling, "clarity": a.clarity, "risk": a.risk,
            "novelty": a.novelty, "minutes": a.minutes, "tradeoff": a.tradeoff, "force": a.force,
            "provider": getattr(a, "provider", None), "mode": getattr(a, "mode", None),
            "quota": parse_quota(getattr(a, "quota", None)), "kind": getattr(a, "kind", None),
            "parallel": getattr(a, "parallel", False),
            "independent_parts": getattr(a, "independent_parts", False),
            "_user_force": getattr(a, "_user_force", False),
            "cwd": getattr(a, "cwd", None)}


def _routing_args(ap, into) -> None:
    """The routing rubric options in `into` (the "advanced" help group of run and route); --tradeoff stays with the
    parser's main options."""
    g = into
    g.add_argument("--files", type=int, default=0, help="files touched")
    g.add_argument("--independent-parts", action="store_true",
                   help="task has independent parts that can run concurrently (self_first eligibility; "
                        "does not ask the sub-agent to start its own sub-agents)")
    g.add_argument("--coupling", choices=["one", "cross", "system"])
    g.add_argument("--clarity", choices=["spec", "goal", "unknown"])
    g.add_argument("--risk", choices=["low", "visible", "critical"])
    g.add_argument("--novelty", choices=["pattern", "new"])
    g.add_argument("--b", type=float, help="difficulty 0-10 directly instead of the rubric")
    g.add_argument("--kind", choices=["code", "read", "research", "write"],
                   help="kind of work: decides which public benchmarks count (default: read-only -> read, else code)")
    ap.add_argument("--tradeoff", choices=["save", "balanced", "fast", "cheapest"],
                    help="tier: save | balanced | fast | cheapest (task-routing). Picks the models; `ccx propose` "
                         "also shows who would do the task (self, ccx, or ccx unchecked for cheapest). Passing it "
                         "authorises nothing. Default models: config defaults.tradeoff (shipped: save); default tier "
                         "plan: the tier the person picked (`ccx config set policy.picked`, which pre-authorises "
                         "what it delegates and does not change the models), else that default")
