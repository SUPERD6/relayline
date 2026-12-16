"""ccx way — do a piece of work the way its risk calls for (H8), with builders ordered by their record (H9)."""
from __future__ import annotations

from pathlib import Path

from .. import ways
from ..config import load_config, paths
from .common import _caller, _out, human_tail, read_user_text


def _candidates(cfg: dict, caller: str, wanted: str | None) -> list[str]:
    from .. import agents
    if wanted:
        return [w.strip() for w in wanted.split(",") if w.strip()]
    found = agents.installed()
    inst = [a for a in found if agents.has_model(a, cfg)]
    if found and not inst:
        raise ValueError("no installed agent has a model to pick from"
                         + "".join(f"; {a}{agents.model_hint(a)}" for a in found))
    # another vendor than the lead first: the lead already has its own view of the work
    return [a for a in inst if not agents.same_vendor(a, caller, cfg)] + \
        [a for a in inst if agents.same_vendor(a, caller, cfg)]


def cost_lines(out: dict) -> list[str]:
    """The plain line a person at a terminal reads about money (#924): only when the whole task cost more than `usd`
    says, that is when the result carries `cost_chain`."""
    chain = out.get("cost_chain")
    if not chain:
        return []
    total, n = chain.get("ae_usd"), chain.get("missing_cost_n")
    unknown = f"{n or 'some'} attempt(s) with no known cost"
    if total is None:
        words = f"unknown ({unknown})"
    else:
        words = f"at least ${total:.6f} ({unknown})" if n else f"${total:.6f}"
    usd = out.get("usd") or 0
    steps = f"${usd:.6f}"
    if out.get("missing_cost_n"):              # some steps have no price: `usd` is a floor, or nothing is known
        steps = f"at least {steps}" if usd else "unknown"
    return [f"Whole task: {words}; `usd` ({steps}) counts only the steps above, not their reviews or the round before "
            "a review fix."]


def cmd_way(a) -> int:
    p = paths()
    if a.stats:
        _out({"by_kind": ways.track(p, a.days, include_evals=a.include_evals), "min_judged": ways.MIN_JUDGED,
              "evals": "included" if a.include_evals else "left out (--include-evals to count them)",
              "note": "rates over judged pieces only; below min_judged a rate does not steer anything"})
        return 0
    brief = " ".join(a.brief).strip()
    if a.brief_file:
        brief = read_user_text(a.brief_file).strip()
    if not brief:
        raise ValueError("give the task: ccx way \"...\" (or --brief-file)")
    from ..learn import task_kind
    cfg = load_config(p)
    if not a.dry_run:
        from .delegation import _refused_off  # routing.mode=off (P0-9): nothing is delegated without --force
        if _refused_off(p, cfg, a, "ccx way"):
            return 0
    caller = _caller(a.caller)
    kind = task_kind("write", a.kind)
    choice = ways.choose(a.risk, kind, ways.track(p), _candidates(cfg, caller, a.with_), cfg)
    if a.dry_run:
        _out({**choice, "kind": kind, "next": "two_versions: ask the person, then run with --yes" if choice["needs_yes"]
              else "run the same command without --dry-run"})
        return 0
    # [review] max_diff_chars as the review of a plain `ccx run` reads it (review.py), 12000 when unset. A value that
    # is not a whole number falls back to 12000 and says so in out["note"], instead of refusing to run (#934)
    raw = (cfg.get("review") or {}).get("max_diff_chars", 12000)
    try:
        max_diff, note = int(raw), None
    except (TypeError, ValueError):
        max_diff = 12000
        note = f"[review] max_diff_chars is {raw!r}, not a whole number: used 12000"
    out = ways.run(p, brief, choice, cwd=Path(a.cwd).resolve() if a.cwd else Path.cwd().resolve(), check=a.check,
                   caller=caller, risk=a.risk, kind=kind, yes=a.yes, label=a.label or "", max_diff=max_diff)
    if note:
        out["note"] = note
    _out(out)
    human_tail(cost_lines(out))
    return 0 if out.get("state") == "done" else 1


def register(sub) -> None:
    w = sub.add_parser("way", help="do a piece of work the way its risk calls for: low = one agent (+ review when "
                       "worth it), visible = one plans / another builds / the planner accepts (not recommended: see "
                       "--risk), critical = two "
                       "versions compared (needs --yes); builders ordered by first-time-right rate per kind")
    # `ccx way -h`, as for run: the options most calls use first, the rest under "advanced"
    adv = w.add_argument_group("advanced (who and how it is recorded; --days and --include-evals go with --stats; "
                               "most calls need none)")
    w.add_argument("brief", nargs="*")
    w.add_argument("--brief-file")
    w.add_argument("--risk", choices=["low", "visible", "critical"], default="low",
                   help="default low. visible is not recommended: in one small comparison, measured on clearly "
                        "specified medium tasks only, it spent about 39x what one cheap model did, with no "
                        "significant gain in correctness; use `ccx run --review on`")
    adv.add_argument("--kind", choices=["code", "read", "research", "write"])
    adv.add_argument("--with", dest="with_", metavar="A,B[,C]", help="who may take part, preferred first")
    w.add_argument("--check", help="acceptance command, run by the builder and again by ccx")
    w.add_argument("--cwd")
    adv.add_argument("--from", dest="caller")
    w.add_argument("--yes", action="store_true", help="the person agreed to two_versions (about twice the cost)")
    w.add_argument("--dry-run", action="store_true", help="which way and who, without running")
    adv.add_argument("--force", action="store_true", help="delegate even with routing.mode off")
    adv.add_argument("--label", help="label of the build runs (eval-... keeps them out of H9 and probable verdicts)")
    w.add_argument("--stats", action="store_true", help="first-time-right and rework rates per kind and agent (H9)")
    adv.add_argument("--days", type=float, default=90)
    adv.add_argument("--include-evals", action="store_true", help="with --stats: also count evaluation runs (label "
                     "eval-..., --no-ab, ccx's own probes), left out by default")
    w.set_defaults(fn=cmd_way)
