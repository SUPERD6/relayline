"""Bridge from ccx to the three standalone skills (task-routing, task-split, task-checkpoint).

The skills stay usable on their own (plain scripts, no ccx import). ccx loads them by path and:
  * asks task-routing which rung (agent:model:effort) to start on, and what to escalate to;
  * records every verified attempt back into task-routing (ability + cost) and task-split (horizon),
    so the estimates calibrate themselves from real runs instead of being tuned by hand;
  * writes the sub-agent's session id into a task-checkpoint step the moment it is known.

Learned state lives in the hub (CCX_HUB/ccx/routing-state.json, split-state.json), shared by both agents.
"""
from __future__ import annotations

import contextlib
import importlib.util
import inspect
import math
import os
import sys
import threading
import time
import traceback
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

from . import holds, oslock, readscope, tailread
from .config import Paths, data_dir, hub_env
from .ledger import Patience, read_record
from .metering import REFUSED_ON_THE_SPOT, _no_price, cost_unknown, used_tokens_unpriced  # noqa: F401 — moved there, old names kept (#1589)
from .agents import cli_version
from .runners import AsksFirst, git_exe
from .rungs import split_rung

REPO_SKILLS = data_dir("skills")
SCRIPTS = {
    "routing": ("task-routing", "task_routing.py"),
    "split": ("task-split", "split_plan.py"),
    "checkpoint": ("task-checkpoint", "checkpoint.py"),
}


def _skill_file(p: Paths | None, name: str) -> Path:
    folder, script = SCRIPTS[name]
    # prefer the copy the user actually has installed in the hub (that is what both agents run)
    for base in ([p.skills] if p else []) + [REPO_SKILLS]:
        f = base / folder / "scripts" / script
        if f.exists():
            return f
    raise FileNotFoundError(f"skill script {folder}/scripts/{script} not found")


@lru_cache(maxsize=None)
def _load(path: str, p: Paths):
    if not os.environ.get("CCX_HUB"):
        os.environ.update(hub_env(p))          # learned state goes to the hub, not the skill folder
    spec = importlib.util.spec_from_file_location(f"ccx_skill_{Path(path).stem}", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    if hasattr(mod, "subprocess"):
        mod.subprocess = AsksFirst()         # #1656
    return mod


def module(p: Paths, name: str):
    # A report call prices tens of thousands of requests: where the skill script is (a layout read plus a few stat
    # calls) is looked up once per call (readscope: in memory, that call only; outside one, every time as before, so
    # a long-running process never keeps an old location).
    return readscope.held(("skill-module", str(p.hub), name), lambda: _load(str(_skill_file(p, name)), p))


# #1526: the learned state files (routing, split) are written by ccx and by the task-routing script's own `record`:
# one OS lock per file, `<state file>.os.lock`, the name the script's _Lock uses too (an older copy of the script makes
# and deletes `<state file>.lock` after 10 s, and must not delete this one). ccx takes it here, not through the
# installed script copy, so an older copy in the hub still meets the same rule. Busy after `timeout` (a hook: far less).
Busy = oslock.Busy


def state_lock(target: Path, timeout: float = 10.0):
    return oslock.hold(target.with_name(target.name + ".os.lock"), timeout, f"the learned state {target.name}")


# ------------------------------------------------------------------ routing
RUBRIC_KEYS = ("files", "coupling", "clarity", "risk", "novelty")


def difficulty(p: Paths, rubric: dict) -> int:
    with _asking(p):
        tr = module(p, "routing")
        points = getattr(tr, "POINTS", {})
    said = [rubric.get(k, d) for k, d in (("coupling", "one"), ("clarity", "spec"), ("risk", "low"), ("novelty", "pattern"))]
    for k, v in zip(("coupling", "clarity", "risk", "novelty"), said):    # a batch file's own value: no broken skill
        if k in points and v not in points[k]:
            raise ValueError(f"{k} is one of {', '.join(points[k])}, not {v!r}")
    return _call(tr.difficulty, int(rubric.get("files", 1)), *said)[0]


def combine_difficulty(p: Paths, b_rubric, minutes, lead: str | None) -> dict:
    """b from the rubric and/or human minutes plus the lead's learned bias (older skill copy: rubric only)."""
    with _asking(p):
        tr = module(p, "routing")
        knows = hasattr(tr, "combine_difficulty")
        bias = tr.lead_bias(tr.load_state(), lead) if knows else 0.0
    if not knows:
        if b_rubric is None:
            raise ValueError("this task-routing copy needs the rubric (no --minutes support)")
        return {"b": float(b_rubric), "parts": {"rubric": float(b_rubric)}}
    return _call(tr.combine_difficulty, b_rubric, minutes, bias)[0]


def model_tradeoff(tradeoff):
    """The whole-workflow tier "cheapest" picks models like save (an older skill copy knows no "cheapest")."""
    return "save" if tradeoff == "cheapest" else tradeoff


def tier_plan(p: Paths, tradeoff, brief: str = "", minutes: float | None = None, files: int = 0,
              lead_ctx: int = 0, policy: dict | None = None) -> dict | None:
    """task-routing's whole-workflow tier for one task (self | ccx2 | direct); None with an older skill copy."""
    tr = module(p, "routing")
    if not hasattr(tr, "tier_plan"):
        return None
    return tr.tier_plan(tradeoff, brief, minutes, files, lead_ctx, policy)


RELINK = "`ccx skills install --replace --apply` links ccx's own copy"


class SkillError(RuntimeError):
    """An error inside the installed skill script (#1565). A RuntimeError, so a command line prints it as its error
    (cli.main); the first error is its __cause__."""


@contextmanager
def _asking(p: Paths | None) -> Iterator[None]:
    """Around a question to task-routing that no error answers: whatever is raised comes out as a SkillError that names the
    script (#1757)."""
    script = "task-routing"
    try:
        script = _skill_file(p, "routing")
        yield
    except (SkillError, Busy):       # Busy (#1526): the learned state is held by another process, no broken script
        raise
    except Exception as e:
        at = traceback.extract_tb(e.__traceback__)[-1]
        relink = "" if isinstance(e, OSError) else f"; {RELINK}"
        raise SkillError(f"the installed skill script {script} cannot be used: {type(e).__name__}: {e} "
                         f"(at {Path(at.filename).name}:{at.lineno}){relink}") from e


def _say(e: SkillError, failed=None) -> None:
    """What broke goes to `failed`, the caller that notes it; without one, to stderr."""
    if failed:
        failed(e)
    else:
        print(f"ccx: {e}", file=sys.stderr)


def _skill_path(fn) -> str:
    code = getattr(inspect.unwrap(fn), "__code__", None)
    return code.co_filename if code else repr(fn)


# What the shipped script does when nothing is said (its defaults; a mode other than "read" changes nothing in it).
_NOT_SAID = {"kind": "code", "risk": "low", "mode": "write", "lead_ctx": 0, "needs": (), "verifiable": True}


def _call(fn, *args, **kw) -> tuple:
    """Call a skill function with those of `kw` its signature takes -> (result, names left out). An older installed
    copy takes fewer; no error is read as a sign of that, so the function is called once and its own error comes out
    (#1565). One without a readable signature gets everything. None, {} or a default (_NOT_SAID) says nothing, so leaving
    it out is not named. A ValueError is an answer (no rung is left), any other error a broken copy (#1757)."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        params = None
    if params is None or any(x.kind is x.VAR_KEYWORD for x in params.values()):
        params = kw
    left_out = [k for k, v in kw.items() if k not in params and v not in (None, {}, _NOT_SAID.get(k))]
    try:
        return fn(*args, **{k: v for k, v in kw.items() if k in params}), left_out
    except ValueError:
        raise
    except Exception as e:
        at = traceback.extract_tb(e.__traceback__)[-1]
        raise SkillError(f"the installed skill script {_skill_path(fn)} failed in {getattr(fn, '__name__', fn)}(): "
                         f"{type(e).__name__}: {e} (at {Path(at.filename).name}:{at.lineno}); {RELINK}") from e


def _not_considered(fn, left_out: list[str]) -> dict:
    """The key an answer carries when an older copy could not take something; {} when nothing was left out. Not part of
    `advice`: that text means "do not delegate this" to the callers."""
    if not left_out:
        return {}
    return {"not_considered": f"{getattr(fn, '__name__', fn)} did not consider: {', '.join(left_out)} (the installed "
                              f"skill copy {_skill_path(fn)} is older and does not take them; {RELINK})"}


def not_routine(p: Paths, agent: str, model: str, effort: str, failed=None) -> str:
    """The effort for a review or for work at risk critical: `effort`, or the model's weakest one, no weaker, that
    priors.toml does not mark `routine` (a low effort whose ability is only guessed) when it is. Where the installed
    table cannot be read (`failed`: see _say) or does not have that effort (an older copy), ccx's own table says (#1759)."""
    rows = []
    for at in (p, None):                         # the installed one, ccx's own
        try:
            with _asking(at):
                own = _skill_file(None, "routing")
                if not at and _skill_file(p, "routing").samefile(own):
                    break
                tr = module(p, "routing") if at else _load(str(own), p)
                rows = [r for r in _table(tr)["rungs"] if (r["agent"], r["model"]) == (agent, model)]
                if any(r["effort"] == effort for r in rows):
                    break
        except SkillError as e:
            _say(e, failed)
    marked = max((r["theta"] for r in rows if r["effort"] == effort and r.get("routine")), default=None)
    if marked is None:
        return effort
    # a model that replaced two old ones (`ccx models use`) has the rungs of both: never down to the weaker one's
    return min((r for r in rows if not r.get("routine") and r["theta"] >= marked), key=lambda r: r["theta"],
               default={"effort": effort})["effort"]


def _table(tr) -> dict:
    """The price table. One without rungs, or with a rung that lacks what every reader needs, raises here, as one that
    cannot be parsed does: not later, in the middle of the work (#1757)."""
    pri = tr.load_priors()
    for r in pri["rungs"]:
        r["agent"], r["model"], r["effort"], r["theta"] + 0.0
    pri["prices"].keys()
    return pri


def _own_prices(p: Paths) -> Callable[[str, str], dict | None]:
    """(agent, model) -> the price a person wrote for it: prices."<model>" in [providers.<agent>], or in
    [pay_per_token.<agent>]. Not three usable numbers (input, cached, output): none."""
    from .config import load_config
    cfg = readscope.held(("config", str(p.hub), str(p.settings), str(p.user_tiers)), lambda: load_config(p))

    def own(agent: str, model: str) -> dict | None:
        entry = (cfg.get("providers") or {}).get(agent) or (cfg.get("pay_per_token") or {}).get(agent)
        table = (entry or {}).get("prices")
        row = table.get(model) if isinstance(table, dict) else None
        whole = isinstance(row, dict) and all(
            type(row.get(k)) in (int, float) and 0 <= row[k] < math.inf for k in ("input", "cached", "output"))
        return row if whole else None
    return own


def _priors(p: Paths, tr) -> dict:
    """The price table, with the price a person wrote ([providers.<name>] prices) for a model `ccx models use` put in use:
    it comes before the published one, and a model with one is no longer estimated."""
    pri = _table(tr)
    put_in_use = pri.get("agent_prices")
    if not put_in_use:
        return pri
    own = _own_prices(p)
    for agent, models in put_in_use.items():
        for model in models:
            if row := own(agent, model):
                key = models[model] = f"{agent}:{model}"
                pri["prices"][key] = row
                for r in pri["rungs"]:
                    if (r["agent"], r["model"]) == (agent, model):
                        r.pop("price_assumed", None)
                        r["price"] = key
    return pri


def _listed(pri: dict, allow, keep: str | None = None, careful: bool = False) -> dict:
    """The price rows routing may choose from. `allow` (security.allowed_models, #1059): a function (agent, model) ->
    bool; only the rungs it accepts stay, so a pick and its ladder never name a model the list does not allow (not a
    pick that is then refused). `keep`: a rung that stays whatever the list says (the lead's own, which ccx does not
    start). `careful`: without the rungs marked `routine`. None = no list: `pri` itself, but for that."""
    if careful:
        pri = {**pri, "rungs": [r for r in pri["rungs"] if not r.get("routine")
                                or f"{r['agent']}:{r['model']}:{r['effort']}" == keep]}
    if allow is None:
        return pri
    return {**pri, "rungs": [r for r in pri["rungs"]
                             if allow(r["agent"], r["model"]) or f"{r['agent']}:{r['model']}:{r['effort']}" == keep]}


def pick(p: Paths, b: float, agents: list[str], tradeoff: str, verifiable: bool = True,
         max_escalations: int = 1, mode: str | None = None, kind: str | None = None, quota: dict | None = None,
         risk: str | None = None, allow=None) -> dict:
    """-> {rung, agent, model, effort, ladder:[rung...], p, advice, b}, and `not_considered` (a sentence) when an older
    installed skill copy could not take everything. With `allow`, raises ValueError when no allowed rung is left for
    `agents`. At risk critical never a `routine` rung (see `not_routine`)."""
    with _asking(p):
        tr = module(p, "routing")
        pri, st = _priors(p, tr), tr.load_state()
    pri = _listed(pri, allow, careful=risk == "critical")
    res, left_out = _call(tr.route, b, pri, st, agents, tradeoff=model_tradeoff(tradeoff), verifiable=verifiable,
                          max_escalations=max_escalations, mode=mode, kind=kind or task_kind(mode),
                          quota=known_quota(quota, p), risk=risk or "low")
    x = res["pick"]
    agent, model, effort = split_rung(x["rung"])
    return {"rung": x["rung"], "agent": agent, "model": model, "effort": effort,
            "ladder": x.get("escalates_to", []), "p": round(x["p"], 3),
            "chain_p": round(x.get("chain_success", x["p"]), 3), "advice": res.get("advice"),
            "stale": res.get("stale"), "b": b, "tradeoff": tradeoff,
            "expected_usd": None if x.get("expected_usd") is None else round(x["expected_usd"], 4),
            **_not_considered(tr.route, left_out)}


def known_quota(given: dict | None = None, p: Paths | None = None) -> dict:
    """Projected share of each subscription's tightest window by its reset (ccx/quota.py): what the caller gave,
    else read from the logs (Codex) and kept readings (Claude)."""
    from . import quota
    from .config import paths
    try:
        return quota.pressure(p or paths(), given)["quota"]
    except Exception:  # noqa: BLE001 — never break routing over a reading
        return dict(given or {})


def task_kind(mode: str | None, kind: str | None = None) -> str:
    """The kind of work decides which benchmarks count (task-routing merge): given, else read-only -> read."""
    return kind or ("read" if mode == "read" else "code")


def self_vs_delegate(p: Paths, b: float, lead: str, best_rung: str, ctx_tokens: int, remaining_turns: int,
                     tradeoff: str = "balanced", lead_ctx: int = 0) -> dict:
    """Section 4.4 of the plan: what doing it yourself costs (context you'd carry for the rest of the session)
    vs delegating (brief + sub cost + read-back/review). Uses the routing skill's estimates."""
    with _asking(p):
        tr = module(p, "routing")
        pri, st = _priors(p, tr), tr.load_state()
    agent = best_rung.split(":", 1)[0]
    tradeoff = model_tradeoff(tradeoff)
    res, no_route = _call(tr.route, b, pri, st, [agent], tradeoff=tradeoff)
    best = next((x for x in res["rows"] if x["rung"] == best_rung), res["pick"])
    out, left_out = _call(tr.self_vs_delegate, b, pri, st, lead, best, ctx_tokens, remaining_turns,
                          lead_ctx=lead_ctx)
    more = _not_considered(tr.self_vs_delegate, no_route + left_out)
    return {**out, **more} if more else out


def three_way(p: Paths, b: float, lead: str, delegate_agents: list[str], ctx_tokens: int, remaining_turns: int,
              tradeoff: str = "balanced", needs: tuple = (), quota: dict | None = None,
              kind: str = "code", risk: str = "low", lead_ctx: int = 0, allow=None) -> dict | None:
    """Self / the lead's built-in sub-agent / ccx (task-routing's three_way). Codex's quota is read from its own
    session logs unless given; Claude Code's logs carry no quota %, so it comes only from --quota."""
    with _asking(p):
        tr = module(p, "routing")
        if not hasattr(tr, "three_way"):
            return None                                  # an older installed skill copy
        table, st = _priors(p, tr), tr.load_state()
    q = known_quota(quota, p)
    tradeoff = model_tradeoff(tradeoff)
    pri = _listed(table, allow, lead, risk == "critical")
    out, left_out = _call(tr.three_way, b, pri, st, lead, delegate_agents, ctx_tokens, remaining_turns,
                          tradeoff=tradeoff, needs=tuple(needs), quota=q, kind=kind, risk=risk,
                          lead_ctx=lead_ctx)
    out.update(_not_considered(tr.three_way, left_out))
    if allow is not None and out.get("recommend") == "delegate":
        agent, model, _ = split_rung(out["rung"])
        if not allow(agent, model):      # the lead's own rung was kept for the comparison: not a rung ccx may start
            out.update(recommend="self", why="doing it yourself: the cheapest delegation would use "
                       f"{agent}:{model}, which is not in security.allowed_models")
    if risk == "critical" and out.get("recommend") == "delegate":        # the lead's own rung may be a guessed low one
        agent, model, effort = split_rung(out["rung"])
        out["rung"] = f"{agent}:{model}:{not_routine(p, agent, model, effort)}"
    out["quota"] = q
    out["how"] = _how(out, b)
    return out


def _how(choice: dict, b: float) -> str:
    """What the lead does next for the recommended way (ccx cannot start a built-in sub-agent itself)."""
    rung = choice.get("rung", "")
    if choice.get("recommend") == "self":
        return "do it yourself"
    if choice.get("recommend") == "builtin":
        agent, model, _ = split_rung(rung)
        tool = (f"your Agent tool with model {model}" if agent.startswith("claude")
                else "your multi_agent tool (one sub-agent; it runs on your own model)")
        return (f"use {tool} and give it the brief; check its result, then: "
                f"ccx verify --builtin {rung} --b {b:g} --ok 1|0 --agent-id <its id>")
    agent, model, effort = split_rung(rung)
    return f'ccx run --to {agent} --model {model} --effort {effort} --brief-file FILE  (then ccx verify <run_id> --ok 1|0)'


def refresh_benchmarks_later(p: Paths) -> bool:
    """At session start: if the public benchmark cache is a week old, refresh it in a detached process (a few
    seconds of downloads; the session never waits for it). Returns whether one was started."""
    import subprocess
    import sys
    try:
        tr = module(p, "routing")
        if not hasattr(tr, "bench") or not tr.bench().is_stale(tr.bench_path()):
            return False
        script = _skill_file(p, "routing")
    except Exception:  # noqa: BLE001 — older skill copy or no skill: nothing to do
        return False
    from .winproc import BACKGROUND as flags      # hidden console: no window for it or its children
    subprocess.Popen([sys.executable, str(script), "refresh", "--if-stale"], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, **flags)
    return True


def escalates_to(p: Paths, agent: str) -> str | None:
    """The agent whose stronger rungs follow this agent's own ladder ([escalate_to] in the priors)."""
    try:
        return (module(p, "routing").load_priors().get("escalate_to") or {}).get(agent)
    except Exception:  # noqa: BLE001
        return None


def rated(p: Paths, agents: list[str]) -> list[str]:
    """Those of `agents` task-routing has rungs (price rows) for; pick() raises when it is given none of them."""
    try:
        have = {r["agent"] for r in module(p, "routing").load_priors().get("rungs") or ()}
    except Exception:  # noqa: BLE001
        return list(agents)                       # unknown: leave it to pick(), as before
    return [a for a in agents if a in have]


def ladder_after(p: Paths, rung: str, n: int) -> list[str]:
    """Next n stronger rungs of the same agent (escalation path for an explicit --model/--effort), then of the
    agent it escalates to. SkillError when the installed skill breaks."""
    with _asking(p):
        return _ladder_after(module(p, "routing"), rung, n)


def _ladder_after(tr, rung: str, n: int) -> list[str]:
    pri, st = _table(tr), tr.load_state()
    agent = rung.split(":", 1)[0]
    th = lambda r: r["theta"] + st["offsets"].get(tr.rung_key(r), 0.0)   # noqa: E731
    start_model = rung.split(":")[1] if rung.count(":") >= 2 else ""
    held = lambda r: bool(r.get("unmeasured")) and r["model"] != start_model and not (  # noqa: E731
        st.get("counts") or {}).get(tr.rung_key(r))                  # #1313: no outcome yet, not an escalation step
    rows = sorted((r for r in pri["rungs"] if r["agent"] == agent and not held(r)
                   and not (r.get("replaced_by") and r["model"] != start_model)), key=th)
    nxt = (pri.get("escalate_to") or {}).get(agent)
    if nxt and rows:
        rows += sorted((r for r in pri["rungs"] if r["agent"] == nxt and th(r) > th(rows[-1]) and not held(r)
                        and not r.get("replaced_by")), key=th)
    keys = [tr.rung_key(r) for r in rows]
    if rung not in keys:
        return []
    if rows[keys.index(rung)].get("unmeasured"):      # a guess, a few outcomes or not: no word on which other model is
        rows = [r for r in rows if r["model"] == start_model]      # stronger; the named one keeps the work, at more effort
        keys = [tr.rung_key(r) for r in rows]
    i = keys.index(rung)
    out, top = [], th(rows[i])
    # strictly stronger steps only; on equal strength the start's own model comes first
    for r in sorted(rows[i + 1:], key=lambda r: (th(r), r["model"] != start_model)):
        if len(out) >= n:
            break
        if th(r) > top:
            out.append(tr.rung_key(r))
            top = th(r)
    return out


def _with_cli(fn, *args, cli: str):
    """Pass the CLI version to a skill function; an older installed skill copy doesn't take it (its marks then end by
    age only)."""
    return _call(fn, *args, cli=cli)[0]


def mark_unavailable(p: Paths, agent: str, model: str) -> None:
    with _asking(p):
        tr = module(p, "routing")
        with state_lock(tr.state_path()):
            st = tr.load_state()
            _with_cli(tr.mark_unavailable, st, agent, model, cli=cli_version(agent))
            tr.save_state(st)


def _off(p: Paths, tr, st: dict, agent: str, model: str, failed=None, **cli) -> bool:
    """The skill's `unavailable`. When it breaks (#1565) nobody knows whether a mark still counts, so every mark does:
    a model this account was seen not to have is not started on a guess. `failed`: see _say."""
    try:
        with _asking(p):
            return _call(tr.unavailable, st, agent, model, **cli)[0]
    except SkillError as e:
        _say(e, failed)
        return f"{agent}:{model}" in (st.get("unavailable") or {})


def is_unavailable(p: Paths, agent: str, model: str, failed=None) -> bool:
    """A mark made under another CLI version is dropped here, so routing stops skipping the model too. `failed`: see
    _say."""
    try:
        with _asking(p):
            tr = module(p, "routing")
            st = tr.load_state()
    except SkillError as e:
        _say(e, failed)
        return False
    try:
        key = f"{agent}:{model}"
        # Only the original check opts in. Wrappers may need the version, and
        # missing checks or invalid state must still go through _off's diagnostics.
        marks = st.get("unavailable", {}) if isinstance(st, dict) else None
        check = getattr(tr, "_unavailable_from_marks", None)
        skip_probe = (check is not None and check is getattr(tr, "unavailable", None)
                      and isinstance(marks, dict) and key not in marks)
        cli = "" if skip_probe else cli_version(agent)
        off = _off(p, tr, st, agent, model, failed, cli=cli)
        if key in (st.get("unavailable") or {}) and not off:
            with state_lock(tr.state_path()):
                st = tr.load_state()
                st["unavailable"].pop(key, None)
                tr.save_state(st)
            return False
        return off
    except Busy as e:       # #1526: the mark is from another CLI version, so it no longer counts either way
        print(f"ccx: an old 'unavailable' mark for {agent}:{model} not dropped yet ({e})", file=sys.stderr)
        return False
    except Exception:  # noqa: BLE001
        return False


def rated_as(agent: str) -> str:
    """The agent name `agent`'s models are rated under in the price table: the adapter's `rated_as` (#885: dsh's are
    the DeepSeek provider's), else its own name."""
    from . import agents
    try:
        return (agents.get(agent).rated_as if agent in agents.NAMES else "") or agent
    except Exception:  # noqa: BLE001 — a lookup for a message or a swap; never the reason a run stops
        return agent


def _rated_rungs(pri: dict, agent: str) -> list[dict]:
    """The price table's rungs that rate this agent's models, slowest first: its own, and only when it has none, the
    ones under its `rated_as` name (#885). What the table says about the ability of the agent itself is its own
    rungs only: the lookup for a model swap is all this serves."""
    own = [r for r in pri["rungs"] if r["agent"] == agent]
    if not own:                       # as shipped: a replacement (`ccx models use`) was chosen for that agent, not for this
        own = [{k: v for k, v in r.items() if k != "replaced_by"} for r in pri["rungs"]
               if r["agent"] == rated_as(agent) and not r.get("guess_of")]
    return sorted(own, key=lambda r: r["theta"])


def substitute(p: Paths, agent: str, model: str, effort: str, allow=None, failed=None) -> tuple[str, str] | None:
    """Cheapest rung of the same agent, at least as able as agent:model:effort, on a model this account can use.
    None for a model the price table has no rung for: its ability is unknown, so no rung is "at least as able" (#841).
    An agent the table rates under another name (`rated_as`, dsh: #885) is looked up there; which models this account
    can use is still its own (`unavailable` is keyed by `agent`).
    `allow` (security.allowed_models, #1059): a function model -> bool; a model it refuses is not a candidate, and the
    order of the others is as it was. None = every model may be. `failed`: see _say. No swap without the price table;
    without the learned state (which other models are missing) there still is one: this model does not run at all."""
    st: dict = {}
    try:
        with _asking(p):
            tr = module(p, "routing")
            pri = _table(tr)
    except SkillError as e:
        _say(e, failed)
        return None
    try:
        with _asking(p):
            st = tr.load_state()
    except SkillError as e:
        _say(e, failed)
    rows = _rated_rungs(pri, agent)
    base = next((r["theta"] for r in rows if r["model"] == model and r["effort"] == effort),
                next((r["theta"] for r in rows if r["model"] == model), None))
    if base is None:
        return None
    def fresh(r):                                   # #1313: an unmeasured rung with no outcome is a last resort
        return not (r.get("unmeasured") and not (st.get("counts") or {}).get(tr.rung_key(r)))

    def there(m):
        return not _off(p, tr, st, agent, m, failed) and (allow is None or allow(m))

    def usable(r):                                  # a replaced model only where the one that runs instead cannot
        new = r.get("replaced_by")
        return r["model"] != model and there(r["model"]) and (new in (None, model) or not there(new))

    for r in rows:
        if usable(r) and r["theta"] >= base and fresh(r):
            return r["model"], r["effort"]
    for r in reversed(rows):                       # nothing as able: the best one left
        if usable(r) and fresh(r):
            return r["model"], r["effort"]
    for r in rows:                                 # only unmeasured ones are left: the lowest effort that is as able
        if usable(r) and r["theta"] >= base:
            return r["model"], r["effort"]
    for r in reversed(rows):
        if usable(r):
            return r["model"], r["effort"]
    return None


EFFORT_RANK = {"none": 0, "low": 1, "medium": 2, "high": 3, "xhigh": 4, "max": 5, "ultra": 6}


def _ability(rows: list[dict], model: str, effort: str) -> float | None:
    """How able `rows` rate the model at that effort; None for a model they do not have. An effort between two rated ones
    is placed between them; one above or below all of them counts as the nearest."""
    # a full name counts as the family the table rates ("claude-opus-5-5" -> opus), as price_usd reads it
    # a replacement's name (`ccx models use`) is no such family
    names = sorted({r["model"] for r in rows if r["model"] == model or r["model"] in model and not r.get("guess_of")}, key=len)
    if not names:
        return None
    rated = sorted((EFFORT_RANK.get(r["effort"], 0), r["theta"]) for r in rows if r["model"] == names[-1])
    need = EFFORT_RANK.get(effort)
    below = [x for x in rated if need is None or x[0] <= need] or rated[:1]
    above = [x for x in rated if need is not None and x[0] >= need] or below[-1:]
    (r0, t0), (r1, t1) = below[-1], above[0]
    return t0 if r1 <= r0 else t0 + (t1 - t0) * (need - r0) / (r1 - r0)


def stronger(p: Paths, agent: str, model: str | None, effort: str | None, rung: str | None, *, or_equal: bool = False) -> bool:
    """Is agent:model:effort above `rung` in the price table, a job that climbed (or_equal: or level with it)? False when
    it does not say."""
    try:
        tr = module(p, "routing")
        pri, (ag, m, e) = _table(tr), split_rung(rung or "")
        got, was = _ability(_rated_rungs(pri, agent), model or "", effort or ""), _ability(_rated_rungs(pri, ag), m, e)
    except Exception:  # noqa: BLE001 — no rung, no routing skill or a broken copy
        return False
    return got is not None and was is not None and (got > was or or_equal and got == was)


def as_able(p: Paths, agent: str, model: str, effort: str, to: str, allow=None,
            failed=None) -> list[tuple[str, str]] | None:
    """The rungs of `to` in the price table that are at least as able as agent:model:effort and think at least as hard,
    the least able first: who may go on with a job without being weaker. None = the table does not rate one of the two
    agents' models, so they cannot be compared. `allow`: a function model -> bool (security.allowed_models).
    `failed`: see _say."""
    try:
        with _asking(p):
            tr = module(p, "routing")
            pri, st = _table(tr), tr.load_state()
            rows, mine = _rated_rungs(pri, to), _rated_rungs(pri, agent)
    except SkillError as e:                         # nothing is rated
        _say(e, failed)
        return None
    base, need = _ability(mine, model, effort), EFFORT_RANK.get(effort)
    if not rows or base is None:
        return None

    def fresh(r):                                   # #1313: an unmeasured rung with no outcome is a last resort
        return not (r.get("unmeasured") and not (st.get("counts") or {}).get(tr.rung_key(r)))

    def there(m):
        return not _off(p, tr, st, to, m, failed) and (allow is None or allow(m))
    good = [r for r in rows if r["theta"] >= base and EFFORT_RANK.get(r["effort"], 9) >= (need or 0) and there(r["model"])
            and not (r.get("replaced_by") and there(r["replaced_by"]))]      # what `ccx models use` put in its place runs
    return [(r["model"], r["effort"]) for r in sorted(good, key=lambda r: not fresh(r))]


def unrated_refusal(p: Paths, agent: str, model: str, cli_error: str | None = None, *,
                    pinned: bool = False, ask: bool = False) -> str | None:
    """What to say when this account can't use a model `substitute` knows no ability for, ending with the CLI's own
    words (cut to 400 characters). None when it is rated, and when nothing can be claimed about it: the price table
    can't be read, or rates no model under this agent's own name (dsh: its models are rated as `deepseek`, see
    `rated_as`; the swap looks there, this refusal still does not, #885: it would put a sentence on dsh's default
    top tier, `deepseek-v4-pro`, which the table does not rate, and that waits for the maintainer's yes).
    `pinned` (#917): nothing was looked for, whatever the table says, because the run keeps its model; said so, and
    `--model` is not offered (the pinned choice is changed where it was made)."""
    if pinned and ask:      # #1329: an ask has no stage or role to change
        return (f"{agent}:{model} is not available on this account. `--no-fallback` pins the ask, so ccx did not swap "
                "in another model; rerun with another `--model`, or without `--no-fallback` to let ccx swap"
                + (f". CLI said: {cli_error[:400]}" if cli_error else ""))
    if pinned:
        return (f"{agent}:{model} is not available on this account. The run is pinned to it, so ccx did not swap in "
                "another model; change the model where the pinned choice was made (for a preset: the stage's `use`, "
                "or `ccx roles set <stage> <agent>:<model>:<effort>`; for a named reviewer: `--reviewer`)"
                + (f". CLI said: {cli_error[:400]}" if cli_error else ""))
    try:
        tr = module(p, "routing")
        pri, st = _table(tr), tr.load_state()
        rated = sorted((r for r in pri["rungs"] if r["agent"] == agent), key=lambda r: r["theta"])
        if not rated or model in [r["model"] for r in rated]:
            return None
        known = [m for m in dict.fromkeys(r["model"] for r in rated if not r.get("replaced_by"))
                 if not tr.unavailable(st, agent, m)]
    except Exception:  # noqa: BLE001
        return None
    return (f"{agent}:{model} is not available on this account and has no rating in ccx's price table, so ccx did not "
            f"swap in another model. Pick one with --model, or fix the tier's model in tiers.toml"
            + (f"; {agent} models ccx rates: {', '.join(known)}" if known else "")
            + (f". CLI said: {cli_error[:400]}" if cli_error else ""))


def _is_price(row) -> bool:
    """Has it the numbers `price_usd` counts with? The multipliers may be left out. Not nan or inf: they would go into
    the run's record (#1777). Nor one below 0: work would lower what was spent, and no cap would hold."""
    need, may = ("input", "cached", "output"), ("cache_write_5m_mult", "cache_write_1h_mult", "long_prompt_tokens",
                                                "long_prompt_mult")
    return (isinstance(row, dict) and all(k in row for k in need)
            and all(isinstance(row.get(k, 1), (int, float)) and 0 <= row.get(k, 1) < math.inf for k in need + may))


def price_usd(p: Paths, agent: str, model: str, usage: dict, ts: float | None = None,
              requests: list[dict] | None = None, estimate: bool = False) -> float | None:
    """API-equivalent USD for one attempt from the routing price table (None if the model is unknown); `ts` (when
    it ran) applies an off-peak discount where the priors have one. `estimate`: a model `ccx models use` put in use
    whose price is not known counts at the one's it replaced, for a cap that has to hold meanwhile.

    `requests` (optional) is the usage of each request the attempt's own conversation made. A price entry with
    `long_prompt_tokens` / `long_prompt_mult` (Haiku 5.5: a request whose prompt is over 100k tokens pays 5x on every
    line) gets that surcharge on the requests known to be that long; `usage` stays the whole attempt (its
    sub-agents' requests included, which are not itemised and so priced at the base rate). Without `requests`, or for
    an entry with no such tier, the result is exactly the flat price (#759)."""
    try:
        tr = module(p, "routing")
        # a report call reads the price table once (readscope: in memory, that call only); only read below
        pri = readscope.held(("priors", str(getattr(tr, "PRIORS", ""))), lambda: _priors(p, tr))
        mult = tr.price_mult(pri, agent, ts) if hasattr(tr, "price_mult") else 1.0
        named = {**(pri.get("model_prices") or {}), **((pri.get("agent_prices") or {}).get(agent) or {})}
    except Exception:  # noqa: BLE001
        return None
    # price_assumed: a replacement (`ccx models use`) with an estimate for the pick; "agent_prices" says what is known
    rs = [r for r in pri["rungs"] if r["agent"] == agent]
    r = next((r for r in rs if r["model"] == model and (estimate or not r.get("price_assumed"))), None)
    if not r and (model or "") not in named:
        r = next((r for r in rs if r["model"] in (model or "")            # "claude-opus-5-5" -> opus; a replacement's
                  and not r.get("guess_of")), None)                       # name is no such family: NEW-pro is another
    key = r.get("price") if r else named.get(model or "")
    pr = pri["prices"].get(key) if isinstance(key, str) else None
    if not pr:                       # a provider can carry its own prices: [providers.<name>] prices."<model>"
        pr = _own_prices(p)(agent, model or "")
    if not _is_price(pr):           # unknown, not a crash after the work is done (#1757). Bad `usage` still raises: the
        return None                 # ledger's repair leaves such a record out by it

    def flat(u: dict) -> float:
        w = u.get("cache_write_tokens", 0) or 0
        w1h = min(w, u.get("cache_write_1h_tokens", 0) or 0)
        m5, m1h = pr.get("cache_write_5m_mult", 1.25), pr.get("cache_write_1h_mult", 2.0)
        return ((u.get("input_tokens", 0) or 0) * pr["input"]
                + ((w - w1h) * m5 + w1h * m1h) * pr["input"]
                + (u.get("cached_input_tokens", 0) or 0) * pr["cached"]
                + (u.get("output_tokens", 0) or 0) * pr["output"])

    total = flat(usage)
    limit, factor = pr.get("long_prompt_tokens"), pr.get("long_prompt_mult")
    if requests and limit and factor:
        for u in requests:
            prompt = ((u.get("input_tokens", 0) or 0) + (u.get("cache_write_tokens", 0) or 0)
                      + (u.get("cached_input_tokens", 0) or 0))
            if prompt > limit:
                total += flat(u) * (float(factor) - 1.0)
    usd = mult * total / 1e6
    return usd if math.isfinite(usd) else None       # an off-peak `mult` of nan, say (#1777)


def note_kind(state: dict, rung: str, kind: str | None) -> None:
    """Which kind of work a just-recorded outcome was (#437). Adds only: `kind_counts` {kind: {rung: n}} next to the
    skill's `counts`, and `kind` on the last outcome. No kind -> nothing written, so the run stays "unknown kind"."""
    if not kind:
        return
    state.setdefault("kind_since", time.time())          # #440: from here on runs are in kind_counts (backfill skips them)
    by = state.setdefault("kind_counts", {}).setdefault(str(kind), {})
    by[rung] = int(by.get(rung, 0) or 0) + 1
    outs = state.get("outcomes") or []
    if outs and outs[-1].get("rung") == rung:
        outs[-1]["kind"] = str(kind)


def kind_history(state: dict, agents: list[str], kind: str | None) -> dict | None:
    """Learned runs of the candidate vendors, split by kind of work (#437): `kind` (this kind), `other` (other kinds)
    and `unknown` (counted by the skill but with no recorded kind: state written before #437, or a run recorded
    without one). None when the kind itself is not known: the caller then judges per vendor, as before."""
    if not kind:
        return None

    def mine(rung) -> bool:
        return str(rung).split(":", 1)[0] in agents

    def n(v) -> int:
        try:
            return max(0, int(v or 0))
        except (TypeError, ValueError):
            return 0
    by_kind = state.get("kind_counts") if isinstance(state.get("kind_counts"), dict) else {}
    same = other = unknown = 0
    per_rung: dict[str, int] = {}
    for k, rungs in by_kind.items():
        if not isinstance(rungs, dict):
            continue
        for rung, c in rungs.items():
            if mine(rung):
                per_rung[rung] = per_rung.get(rung, 0) + n(c)
                if k == kind:
                    same += n(c)
                else:
                    other += n(c)
    for rung, c in (state.get("counts") or {}).items():
        if mine(rung):
            unknown += max(0, n(c) - per_rung.get(rung, 0))
    return {"kind": same, "other": other, "unknown": unknown}


# attempt failures that say nothing about the model's ability: record_outcomes skips them, and so does the backfill
NOT_ABILITY = ("quota", "capacity", "auth", "timeout", "model", "policy", "needs_write", "split", "over_budget",
               "max_usd", "user_stopped", "killed", "interrupted", "refused",      # refused: the settings stopped it
               "mcp")       # it named an MCP server the attempt went without: ccx went on once with them on


# when kind recording shipped (#437, the commit time, not when a person installed it: runs between the two are
# skipped, which only leaves them "unknown kind"). Runs the backfill cannot tell apart by a `kind_noted` mark are judged
# by time: learned within GRACE_S before this moment or later counts as already in kind_counts
KIND_RECORDING_SINCE = 1794975944.0
GRACE_S = 3600.0


def _num(v) -> int:
    try:
        return max(0, int(v or 0))
    except (TypeError, ValueError):
        return 0


def _learned_at(rec: dict) -> float | None:
    """Latest moment this run could have been learned from: its start plus attempt time, or its verdict. None when
    the record has no usable start time: the caller then skips it (when in doubt, unknown kind)."""
    try:
        ts = float(rec["ts"])
        t = ts + sum(float(a.get("seconds") or 0) for a in rec["attempts"] if isinstance(a, dict))
        v = rec.get("verdict")
        if isinstance(v, dict):
            t = max(t, float(v.get("ts") or 0))
        return t
    except (TypeError, ValueError, KeyError):
        return None


def backfill_kinds(p: Paths) -> dict:
    """One-off (#440, `ccx doctor --backfill-kinds`): rebuild `kind_counts` for runs learned before #437 from the run
    records (`runs/*/run.json`, read only). Adds only: `counts` and everything else in the state stay as they are.
    A learned run (`learned` set, route.b set) puts each of its ability-counting attempts under its kind: route.kind,
    else the kind of the run's mode (read/code); a record with neither (mode missing stays unknown, unlike
    record_outcomes), or an attempt without a rung, stays "unknown kind". Runs learned once kinds were recorded are
    skipped: they are in kind_counts already (the run record says `kind_noted`; without that mark, learned
    within an hour of `kind_since` / the date #437 shipped or later, or no usable start time, when the state holds any
    kind_counts), so nothing counts twice. Never more per rung than the skill counted. Done once (`kind_backfill` marks it).
    Run records are read before the state lock is taken (others wait at most 10 s for it); inside it only load,
    count and save."""
    tr = module(p, "routing")

    def settled(st):
        """The answer that needs no run record: the state is damaged, or it was done before."""
        if tailread.damage(tr.state_path()):
            return {"done": False, "already": False, "added": 0, "skipped": 0, "runs": 0, "bad_state": True}
        if st.get("kind_backfill"):
            return {"done": False, "already": True, **st["kind_backfill"]}
        return None
    if said := settled(tr.load_state()):       # first: a locked record does not matter to one that is done
        return said
    records, patience, unread = [], Patience(), []
    for f in sorted(p.runs.glob("*/run.json")):
        try:
            rec = read_record(f, patience=patience)
        except (FileNotFoundError, ValueError):       # ValueError: damaged, it will not be readable later either
            continue
        except OSError:
            unread.append(f.parent.name)
            continue
        if isinstance(rec, dict) and isinstance(rec.get("route"), dict) and isinstance(rec.get("attempts"), list):
            records.append(rec)
    if unread:                            # it is done once: these runs would be left out for good (#1566)
        return {"done": False, "already": False, "added": 0, "skipped": 0, "runs": 0, "unreadable_runs": unread}
    with state_lock(tr.state_path()):   # #1526
        st = tr.load_state()                 # the defaults when the file is damaged
        if said := settled(st):
            return said
        counts = st.get("counts") if isinstance(st.get("counts"), dict) else {}
        counted = {k: _num(v) for k, v in counts.items()}
        have: dict[str, int] = {}
        kc = st.get("kind_counts") if isinstance(st.get("kind_counts"), dict) else {}
        for rungs in kc.values():
            for rung, c in (rungs.items() if isinstance(rungs, dict) else ()):
                have[rung] = have.get(rung, 0) + _num(c)
        since = st.get("kind_since")
        cutoff = (min(float(since), KIND_RECORDING_SINCE) if isinstance(since, (int, float))
                  else KIND_RECORDING_SINCE) if (kc or since) else None
        added = skipped = runs = 0
        for rec in records:
            route = rec["route"]
            if not rec.get("learned") or route.get("b") is None:
                continue
            if rec.get("kind_noted"):
                continue                  # recorded under its kind when it was learned
            if cutoff is not None:
                at = _learned_at(rec)
                if at is None or at + GRACE_S >= cutoff:
                    continue              # maybe learned after kinds were recorded: in kind_counts already
            kind = route.get("kind") or (task_kind(rec.get("mode")) if rec.get("mode") else None)
            hit = False
            for a in rec["attempts"]:
                if not isinstance(a, dict) or a.get("kind") in NOT_ABILITY:
                    continue
                if not kind or not all(a.get(x) for x in ("agent", "model", "effort")):
                    skipped += 1
                    continue
                rung = f"{a['agent']}:{a['model']}:{a['effort']}"
                if have.get(rung, 0) >= counted.get(rung, 0):
                    skipped += 1
                    continue
                by = st.setdefault("kind_counts", {}).setdefault(str(kind), {})
                by[rung] = _num(by.get(rung)) + 1
                have[rung] = have.get(rung, 0) + 1
                added += 1
                hit = True
            runs += hit
        if not counted:
            return {"done": False, "already": False, "added": 0, "skipped": skipped, "runs": 0}
        st["kind_backfill"] = {"added": added, "skipped": skipped, "runs": runs, "ts": time.time()}
        tr.save_state(st)
    return {"done": True, "already": False, **st["kind_backfill"]}


_split_said: set[str] = set()


def _split_unusable(f: Path, e: BaseException) -> None:
    """One line per process and file: `ccx verify --sweep` and a batch record many runs."""
    if str(f) not in _split_said:
        _split_said.add(str(f))
        text = (f"note: the task-split skill ({f}) or its split-state.json could not be used "
                f"({type(e).__name__}: {e}); its split estimate was not updated")
        print(text.encode("utf-8", "backslashreplace").decode("utf-8"), file=sys.stderr)


def record_outcomes(p: Paths, record: dict, final_ok: bool, wait: float = 10.0) -> list[dict]:
    """Feed every attempt of a run back into the skills. Failed earlier attempts count as failures of
    their rung; the last attempt counts as `final_ok`. Needs a difficulty b (from the rubric). `wait`: how long each
    state lock is waited for before Busy."""
    route = record.get("route") or {}
    b = route.get("b")
    out = []
    if b is None:
        return out
    if all(a.get("kind") in NOT_ABILITY for a in record.get("attempts", [])):
        return out                        # nothing to learn: nothing is asked
    with _asking(p):                      # a damaged price table or script (#1777): said as one, not as a KeyError
        tr = module(p, "routing")
        pri = _priors(p, tr)
        where = tr.state_path()
    sp, sp_state, skill = None, None, None
    if route.get("minutes"):
        try:
            skill = _skill_file(p, "split")
        except FileNotFoundError:
            pass
        try:
            sp = module(p, "split") if skill else None
            sp_state = sp and Path(sp.state_path())
        except (Exception, SystemExit) as e:  # noqa: BLE001 — optional here: what routing learns does not need it (#1614)
            _split_unusable(skill, e)
            sp = None
    atts = record.get("attempts", [])
    # #437: task-routing picks carry route.kind (--kind, else read mode -> read, else code). A pick fixed with
    # --tier / --model / --provider has none, so its kind comes from the run's mode the same way; --kind is not
    # kept on those records. Without this the run would count as "unknown kind", i.e. history for every kind
    kind = route.get("kind") or task_kind(record.get("mode"))
    # #1526: both state locks first (routing, then split: no other code takes them the other way round), so a busy
    # lock (Busy) stops this before anything is learned and the caller can try the whole run again, never half of it
    with contextlib.ExitStack() as held:
        held.enter_context(state_lock(where, wait))
        if sp is not None:
            held.enter_context(state_lock(sp_state, wait))     # batch runs record from several threads
        # #1565: one state for the whole run, saved once: a skill that fails on a later attempt (SkillError) has taught
        # nothing yet, so learning the run again later counts no attempt twice
        with _asking(p):
            st, rows = tr.load_state(), []
        for i, a in enumerate(atts):
            if a.get("kind") in NOT_ABILITY:
                continue                      # not the model's fault: says nothing about ability
            rung = f"{a['agent']}:{a['model']}:{a['effort']}"
            ok = final_ok if i == len(atts) - 1 else False
            # not a floor either (#1564): a model whose usage was only partly read would look cheaper than it is
            cost = a["cost_usd"] if a.get("cost_usd") is not None else None if cost_unknown(a) else a.get("ae_usd")
            with _asking(p):
                r, left_out = _call(tr.record, rung, float(b), ok, pri, st, cost_usd=cost, seconds=a.get("seconds"))
                note_kind(st, rung, kind)                # #437: kind of work, for the per-kind cold-start check
                rows.append((rung, ok, {**r, **_not_considered(tr.record, left_out)}))
        with _asking(p):
            first_p = next((r["predicted_p"] for _, _, r in rows if r.get("predicted_p") is not None), None)
            if first_p is not None and record.get("caller") and hasattr(tr, "record_bias"):
                # the lead's estimate vs what happened: learns whether this lead tends to under- or over-estimate
                secs = sum(a.get("seconds") or 0 for a in atts)
                tr.record_bias(st, record["caller"], final_ok, float(first_p), route.get("rubric"),
                               route.get("minutes"), secs)
            tr.save_state(st)
        if kind:
            record["kind_noted"] = True                  # #440: the backfill must not count this run again
        for rung, ok, r in rows:
            out.append(r)
            try:
                if sp is not None:
                    out.append({"split": sp.record(rung, float(route["minutes"]), ok)})
            except SystemExit:
                pass                          # rung without a horizon prior: skip
            except Exception as e:  # noqa: BLE001 — e.g. an older copy in the hub without `record` (#1614)
                _split_unusable(skill, e)
                sp = None
    return out


def record_builtin(p: Paths, rung: str, b: float, ok: bool, cost: float | None) -> dict:
    """Feed the verdict on the lead's own built-in sub-agent back into routing (verdicts.verify_builtin)."""
    with _asking(p):
        tr = module(p, "routing")
        with state_lock(tr.state_path()):                # #1526: Busy after 10 s, before anything is written
            pri, st = _table(tr), tr.load_state()
            if hasattr(tr, "builtin_rungs"):             # built-in rungs are not in the priors file itself
                pri = {**pri, "rungs": pri["rungs"] + tr.builtin_rungs(pri, rung.replace("-builtin", "", 1))}
            learned, left_out = _call(tr.record, rung, float(b), ok, pri, st, cost_usd=cost)
            tr.save_state(st)
    return {**learned, **_not_considered(tr.record, left_out)}


# ------------------------------------------------------------------ checkpoint
_ONE_ROOT = threading.Lock()


def checkpoint(p: Paths, cwd: Path, *args: str) -> None:
    """Best effort: run a task-checkpoint command in the project at cwd. Runs of several projects may do so at the same time
    in one ccx (`ccx batch`), so the project is handed over, not put into the environment; an older copy of the script in
    the hub knows only that, and is asked by one after another."""
    cp = module(p, "checkpoint")

    def root() -> str:                      # the one the person named, if any
        return os.environ.get("CHECKPOINT_ROOT") or str(cp_root(cwd))
    try:
        if "root" in inspect.signature(cp.main).parameters:
            cp.main(list(args), root=root(), folder=str(cwd))
            return
        with _ONE_ROOT:                     # nor is it read while another one's stands there
            said = os.environ.get("CHECKPOINT_ROOT")
            try:
                os.environ["CHECKPOINT_ROOT"] = root()
                cp.main(list(args))
            finally:
                if said is None:
                    os.environ.pop("CHECKPOINT_ROOT", None)
                else:
                    os.environ["CHECKPOINT_ROOT"] = said
    except SystemExit as e:
        if type(e).__name__ == "Busy":
            print(f"ccx: not noted in the checkpoint: {e}", file=sys.stderr, flush=True)


def root_of(cwd: Path) -> Path:
    """The project this folder is in, else where its tasks are kept, for the price of one git process (#1379)."""
    from . import project
    git = project.git_dirs(cwd)
    return project.find_root(cwd, git=git) or cp_root(cwd, said=git)


def cp_root(cwd: Path, *, said=None) -> Path:
    """Where the task-checkpoint skill keeps this folder's tasks: the same answer as root() in its checkpoint.py, but
    the linked worktrees of a bare repository share the folder beside that one (their message board is there).
    `said`: what `project.git_dirs` got for this same folder; git is asked here when it could not be run there."""
    import subprocess

    def shared(common: Path, own: Path) -> bool:    # not the worktree of a submodule, whose folder is in `.git`
        return own != common and ".git" not in common.parts
    if holds.held(cwd, "git"):                      # #1656: found without starting git
        if not (dirs := holds.repo_dirs(cwd)):
            return Path(cwd)
        top, common, own = dirs
        return common.parent if common.name == ".git" or shared(common, own) else top
    if said is not None and said.error is None:
        if said.common is None:
            return Path(cwd)
        alone = said.top is None or said.common.name == ".git" or shared(said.common, said.own or Path())
        return said.common.parent if alone else said.top

    def git(*args: str) -> str:
        r = subprocess.run([git_exe(cwd), "rev-parse", *args], cwd=cwd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
        # git before 2.31 prints the unknown --path-format back and answers relative to cwd
        out = r.stdout.strip().splitlines() if r.returncode == 0 else []
        return os.path.abspath(Path(cwd) / out[-1]) if out else ""
    common = git("--path-format=absolute", "--git-common-dir")
    if common and Path(common).name == ".git":
        return Path(common).parent
    top = git("--show-toplevel") if common else ""      # a submodule, or a git dir that lies elsewhere
    if common and (not top or shared(Path(common), Path(git("--path-format=absolute", "--git-dir")))):
        return Path(common).parent
    return Path(top) if top else cwd
