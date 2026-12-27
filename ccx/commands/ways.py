"""ccx way — do a piece of work the way its risk calls for (H8), with builders ordered by their record (H9)."""
from __future__ import annotations

from pathlib import Path

from .. import jobcost, onlyperson, ways
from ..check_shell import refuse_unless_every_line_runs
from ..config import load_config, paths, require_hub
from ..delegate import depth_guard
from ..request import Request
from .common import _caller, answer_out as _out, auto_agents, human_tail, read_user_text


CAP_FROM = "--max-usd on ccx way"          # kept in the pipeline's record, for `ccx resume` to say where its cap came from


def _candidates(cfg: dict, caller: str, wanted: str | None) -> list[str]:
    from .. import agents
    if wanted:
        return [w.strip() for w in wanted.split(",") if w.strip()]
    found = agents.installed()
    inst = auto_agents(cfg, found)
    if found and not inst:
        raise ValueError("no installed agent that ccx may pick by itself" + "".join(
            f"; {a} is billed per token, so name it: --with {a}" if agents.get(a).pay_per_token else
            f"; {a} was never tried with an account, so name it: --with {a}" if agents.not_proven(a) else
            f"; {a} has no model yet{agents.model_hint(a)}" for a in found))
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


def _max_diff(cfg: dict) -> tuple[int, str | None]:
    """[review] max_diff_chars as the review of a plain `ccx run` reads it (review.py), 12000 when unset. A value that
    is not a whole number falls back to 12000 and says so, instead of refusing to run (#934)."""
    raw = (cfg.get("review") or {}).get("max_diff_chars", 12000)
    try:
        return int(raw), None
    except (TypeError, ValueError):
        return 12000, f"[review] max_diff_chars is {raw!r}, not a whole number: used 12000"


def _preset(a, p) -> int:
    """`ccx way --preset NAME` (experimental, #917): the lineup first, then with --yes the stages one after another."""
    import sys
    from .. import pipeline
    from ..learn import task_kind
    # --risk keeps its "low" default (what `-h` shows), so "was it given" is read from the options typed
    clash = [flag for flag, given in (("--risk", "--risk" in getattr(a, "_explicit", set()) or a.risk != "low"),
                                      ("--with", a.with_ is not None)) if given]
    if clash:
        raise ValueError(f"{' and '.join(clash)} can't go with --preset: the preset says who does each stage")
    if a.stats:
        raise ValueError("--stats can't go with --preset: --stats only reads past runs; run one or the other")
    brief = " ".join(a.brief).strip()
    if a.brief_file:
        brief = read_user_text(a.brief_file, "--brief-file", or_text=True).strip()
    if not brief:
        raise ValueError("give the task: ccx way --preset NAME --brief-file FILE, or one line in quotes")
    cfg = load_config(p)
    from .delegation import _refused_off, max_usd
    given = getattr(a, "max_usd", None) is not None
    if not a.dry_run:
        # routing.mode=off, as for every other way; with --force it would announce a delegation to stderr, and that
        # line is for `ccx run`, not for a preset
        if not a.force and _refused_off(p, cfg, a, "ccx way"):
            return 0
    try:
        # --max-usd, else [run] max_usd: the whole pipeline's cap; a bad one fails before anything starts
        cap = max_usd(a, cfg)
    except ValueError:
        if given or not a.dry_run:
            raise
        cap = None                            # a dry run never looked at [run] max_usd, and still does not
    cap_from = (CAP_FROM if given else "[run] max_usd") if cap else ""
    cap_words = f"cap ${cap:g} for the whole pipeline, from {cap_from}" if cap else ""
    lineup = pipeline.resolve(p, cfg, a.preset, cwd=Path(a.cwd).resolve() if a.cwd else Path.cwd().resolve(),
                              caller=_caller(a.caller))
    out = pipeline.describe(p, lineup, cfg)
    if not a.check:
        out["notes"].append(pipeline.NO_CHECK)
    if cap:                                    # what the person's yes would cover, and where it comes from
        out["max_usd"], out["max_usd_from"] = cap, cap_from
    if a.dry_run:
        out["next"] = ("run it: the same command with --yes, after the person agreed to the cost" if lineup.ok
                       else "fix the problems above; nothing can start as it is")
        if cap and lineup.ok:
            out["next"] += f" ({cap_words})"
        _out(out)
        return 0 if lineup.ok else 1
    why = ("fix the problems above" if not lineup.ok else
           "it needs the person's yes to the cost: ask, then run the same command with --yes"
           + (f" ({cap_words})" if cap else "") if not a.yes else "")
    if why:
        _out({**out, "ran": False, **({"needs_yes": True} if lineup.ok else {}), "next": f"nothing ran, $0: {why}"})
        return 1
    max_diff, note = _max_diff(cfg)
    depth_guard(cfg, p)
    if over := jobcost.over_usual(p, Request(to="", brief="", max_usd=cap, caps_named=("max_usd",) if given else ())):
        onlyperson.raised_cap(p, " ".join(["ccx way", *over]), " ".join(over))
    onlyperson.first_change(lineup.cwd)
    print("\n".join([f"ccx way --preset {a.preset} (experimental), starting in {lineup.cwd}:"] +
                    [f"  {s['stage']:<7} {s['who']:<32} from {s['from']}"
                     + ("  [pays per token]" if s.get("pays_per_token") else "")
                     + (f"  may change only: {', '.join(s['paths'])}" if s["stage"] == "docs" else "")
                     for s in out["stages"]] +
                    ([f"  {cap_words}"] if cap else []) +
                    [f"  note: {n}" for n in out["notes"]]), file=sys.stderr, flush=True)
    res = pipeline.run(p, cfg, lineup, brief, check=a.check, label=a.label or "", kind=task_kind("write", a.kind),
                       max_usd=cap, max_diff=max_diff, max_usd_from=cap_from)
    res["lineup"] = {k: out[k] for k in ("stages", "notes", "lead")}
    if note:
        res["note"] = note
    _out(res)
    human_tail(pipeline.receipt_lines(res))
    return 0 if res.get("state") == "done" else 1


def cmd_way(a) -> int:
    if not a.stats:
        require_hub()
    p = paths()
    refuse_unless_every_line_runs(getattr(a, "check", None))      # before the person is asked for anything
    if getattr(a, "preset", None) is not None:
        return _preset(a, p)
    if getattr(a, "max_usd", None) is not None:
        raise ValueError("--max-usd goes only with --preset: it caps a whole pipeline, and a plain `ccx way` has none "
                         "(for one run the cap is `ccx run --max-usd`)")
    if a.stats:
        unread = []                                # their records are there but cannot be read: not in the rates
        _out({"by_kind": ways.track(p, a.days, include_evals=a.include_evals, unread=unread),
              **({"unreadable": unread} if unread else {}), "min_judged": ways.MIN_JUDGED,
              "evals": "included" if a.include_evals else "left out (--include-evals to count them)",
              "note": "rates over judged pieces only; below min_judged a rate does not steer anything"})
        return 0
    brief = " ".join(a.brief).strip()
    if a.brief_file:
        brief = read_user_text(a.brief_file, "--brief-file", or_text=True).strip()
    if not brief:
        raise ValueError("give the task: ccx way --brief-file FILE, or one line in quotes")
    from ..learn import task_kind
    cfg = load_config(p)
    if not a.dry_run:
        from .delegation import _refused_off  # routing.mode=off (P0-9): nothing is delegated without --force
        if _refused_off(p, cfg, a, "ccx way"):
            return 0
    caller = _caller(a.caller)
    kind = task_kind("write", a.kind)
    choice = ways.choose(a.risk, kind, ways.track(p), _candidates(cfg, caller, a.with_), cfg)
    ways.check_listed(p, cfg, choice, Path(a.cwd).resolve() if a.cwd else Path.cwd().resolve(), caller)   # #1059
    if a.dry_run:
        _out({**choice, "kind": kind, "next": "two_versions: ask the person, then run with --yes" if choice["needs_yes"]
              else "run the same command without --dry-run"})
        return 0
    if a.yes or not choice["needs_yes"]:
        depth_guard(cfg, p)
        onlyperson.first_change(a.cwd or Path.cwd())
    max_diff, note = _max_diff(cfg)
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
    w.add_argument("--preset", metavar="NAME", help="experimental, effect Unknown: a fixed pipeline from [presets] "
                   "(built in: code = plan, build, review; full = also docs) instead of --risk / --with; each stage "
                   "keeps its agent, model and effort and a stage that does not pass stops it. Needs --yes; --dry-run "
                   "shows who does each stage. A docs stage runs after the review passed and may change only "
                   "*.md, *.rst, *.adoc (or its `paths`). Its cap is --max-usd, else [run] max_usd. "
                   "`ccx stop w-<id>` stops it, `ccx resume w-<id>` goes on")
    w.add_argument("--max-usd", type=float, metavar="USD", help="with --preset (experimental): the cap of the whole "
                   "pipeline in API-equivalent dollars, what every stage and its reviews cost together; kept with it, "
                   "so `ccx resume w-<id>` goes on under it (default [run] max_usd, 0 = no limit)")
    adv.add_argument("--kind", choices=["code", "read", "research", "write"])
    adv.add_argument("--with", dest="with_", metavar="A,B[,C]", help="who may take part, preferred first")
    w.add_argument("--check", help="acceptance command, run by the builder and again by ccx")
    w.add_argument("--cwd")
    adv.add_argument("--from", dest="caller")
    w.add_argument("--yes", action="store_true", help="the person agreed to the cost: two_versions (about twice), or "
                   "with --preset the whole pipeline")
    w.add_argument("--dry-run", action="store_true", help="which way and who, without running")
    adv.add_argument("--force", action="store_true", help="delegate even with routing.mode off")
    adv.add_argument("--label", help="label of the build runs (eval-... keeps them out of H9 and probable verdicts)")
    w.add_argument("--stats", action="store_true", help="first-time-right and rework rates per kind and agent (H9)")
    adv.add_argument("--days", type=float, default=90)
    adv.add_argument("--include-evals", action="store_true", help="with --stats: also count evaluation runs (label "
                     "eval-..., --no-ab, ccx's own probes), left out by default")
    w.set_defaults(fn=cmd_way)
