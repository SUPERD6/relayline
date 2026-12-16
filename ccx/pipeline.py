"""`ccx way --preset NAME` (experimental, effect Unknown; #917): a fixed pipeline [plan] -> build -> [review] ->
[docs], each stage pinned to one agent:model:effort.

This module reads [presets], settles who does each stage and checks, at no cost, that it could start. It runs no
stage: running comes in a later change, which takes the `Lineup` returned here (`ok` true, one `Seat` per stage) and
starts exactly those seats. Nothing here swaps a vendor or a model for another one on its own: a choice that cannot be
used is a problem, unless the person wrote a list of choices (or left the stage to the default "another vendor"), and
then what was passed over is said."""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from statistics import median

from . import agents, allowlist, ledger, roles
from .config import Paths, provider_env, provider_of

KINDS = ("plan", "build", "review", "docs")          # the only shape: each at most once, in this order, build always
MODES = {"plan": "read", "build": "write", "review": "read", "docs": "write"}      # by the kind, not configurable
TIERS = {"plan": "T3", "build": "T2", "review": "T2", "docs": "T1"}               # where "model = auto" looks
STAGE_FIELDS = ("kind", "use", "note", "paths")
MIN_PAST_RUNS = 5

COST_WARNING = ("This is the expensive way. In the one comparison there is (2026-10-25, ccx 0.4.0, clearly specified "
                "medium tasks), a three-step split spent 38.7x what one cheap model did alone and got 14/14 right "
                "against 12/14, a difference that is not significant. Your models, stages and task differ: what this "
                "would cost is unknown.")


@dataclass(frozen=True)
class Stage:
    """One entry of a preset as written."""
    kind: str
    use: tuple[dict, ...] = ()                 # parsed agent/model/effort choices, in order; () = not written
    note: str = ""
    paths: tuple[str, ...] | None = None       # docs only; None = the default list (checked by the docs stage)


@dataclass(frozen=True)
class Seat:
    """Who does one stage. With `problem` set the stage cannot start, and agent / model / effort may be empty."""
    kind: str
    mode: str                                  # read | write
    tier: str
    source: str                                # where the choice came from, for the person
    agent: str = ""
    model: str = ""
    effort: str = ""
    note: str = ""
    paths: tuple[str, ...] | None = None
    skipped: tuple[str, ...] = ()              # earlier choices passed over, with why
    problem: str = ""

    @property
    def rung(self) -> str:
        return f"{self.agent}:{self.model}:{self.effort}" if self.agent else ""


@dataclass(frozen=True)
class Lineup:
    preset: str
    cwd: Path
    lead: str
    seats: tuple[Seat, ...]
    problems: tuple[str, ...]                  # why the pipeline cannot start; empty = it can
    notes: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.problems


# ------------------------------------------------------------------ [presets]

def load(cfg: dict, name: str) -> tuple[Stage, ...]:
    """The stages of one preset; ValueError names the stage and the field that is wrong. Only this preset is read, so a
    mistake in another one does not get in the way."""
    presets = cfg.get("presets")
    if not isinstance(presets, dict):
        raise ValueError("[presets] must be a table")
    if name not in presets:
        raise ValueError(f"unknown preset {name!r}; configured: {', '.join(sorted(presets)) or 'none'}")
    body, where = presets[name], f"preset {name!r}"
    if not isinstance(body, dict):
        raise ValueError(f"{where} must be a table: [presets.{name}]")
    extra = sorted(set(body) - {"stages"})
    if extra:
        raise ValueError(f"{where}: unknown field {extra[0]!r}; a preset has only `stages`")
    rows = body.get("stages")
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"{where}, field stages: a non-empty list of stages, e.g. [{{ kind = \"build\" }}]")
    stages = tuple(_stage(cfg, row, f"{where}, stage {i}") for i, row in enumerate(rows, 1))
    kinds = [s.kind for s in stages]
    for kind in KINDS:
        if kinds.count(kind) > 1:
            raise ValueError(f"{where}: more than one {kind} stage; each kind comes at most once")
    if "build" not in kinds:
        raise ValueError(f"{where}: no build stage; every preset has one")
    if kinds != sorted(kinds, key=KINDS.index):
        raise ValueError(f"{where}: the stages are in the order {', '.join(kinds)}; the only order is "
                         f"{', '.join(KINDS)}")
    return stages


def _stage(cfg: dict, row, at: str) -> Stage:
    if not isinstance(row, dict):
        raise ValueError(f"{at}: must be a table such as {{ kind = \"build\" }}")
    kind = row.get("kind")
    if not isinstance(kind, str) or kind not in KINDS:
        raise ValueError(f"{at}, field kind: {kind!r} is not supported yet; one of {', '.join(KINDS)}")
    at = f"{at} ({kind})"
    extra = sorted(set(row) - set(STAGE_FIELDS))
    if extra:
        raise ValueError(f"{at}: unknown field {extra[0]!r}; a stage has {', '.join(STAGE_FIELDS)}")
    use: tuple[dict, ...] = ()
    if "use" in row:
        items = [row["use"]] if isinstance(row["use"], str) else row["use"]
        if not isinstance(items, list) or not items or not all(isinstance(x, str) and x for x in items):
            raise ValueError(f"{at}, field use: a text agent:model:effort, or a non-empty list of them")
        try:
            use = tuple(roles.parse(x, cfg) for x in items)
        except ValueError as e:
            raise ValueError(f"{at}, field use: {e}") from e
    note = row.get("note", "")
    if not isinstance(note, str):
        raise ValueError(f"{at}, field note: must be a text")
    paths = None
    if "paths" in row:
        if kind != "docs":
            raise ValueError(f"{at}, field paths: only a docs stage has it")
        value = row["paths"]
        if not isinstance(value, list) or not value or not all(isinstance(x, str) and x.strip() for x in value):
            raise ValueError(f"{at}, field paths: a non-empty list of file patterns")
        paths = tuple(value)
    return Stage(kind, use, note, paths)


# ------------------------------------------------------------------ who does each stage

def _default(cfg: dict, tier: str, agent: str) -> tuple[str | None, str | None]:
    """(model, effort) this stage's tier gives that agent. A provider has no column in [tiers]: its own first model,
    with the effort of the CLI it runs on."""
    row = ((cfg.get("tiers") or {}).get(tier) or {})
    spec = row.get(agent)
    if isinstance(spec, dict):
        return spec.get("model"), spec.get("effort")
    pv = provider_of(cfg, agent)
    if not pv:
        return None, None
    models = pv.get("models") or []
    cli = row.get(pv.get("agent", "claude"))
    return (models[0] if models else None), (cli.get("effort") if isinstance(cli, dict) else None)


class _Settle:
    """One resolve() call: what was already asked about each agent, and the notes collected on the way."""

    def __init__(self, p: Paths, cfg: dict, lead: str):
        self.p, self.cfg, self.lead = p, cfg, lead
        self.lead_known = lead in agents.NAMES or bool(provider_of(cfg, lead))
        self.build_agent = ""
        self.states: dict[str, dict] = {}
        self.notes: list[str] = []

    def state(self, agent: str) -> dict:
        if agent not in self.states:
            self.states[agent] = agents.readiness(self.p, self.cfg, [agent])[agent]
        return self.states[agent]

    def unusable(self, agent: str, model: str) -> str:
        """Why agent:model could not start now ("" = nothing says so). Costs nothing: no CLI is started."""
        from .plan import _within_budget
        pv = provider_of(self.cfg, agent)
        cli = pv.get("agent", "claude") if pv else agent
        if cli not in agents.NAMES or not agents.get(cli).can_work:
            return f"{agent} cannot run a sub-task"
        state = self.state(agent)
        if not state["installed"]:
            return f"{agent} is not installed"
        if state["logged_in"] is False and agents.require_ready(self.cfg):
            return f"{agent} is not logged in"
        try:
            if pv:
                provider_env(self.cfg, agent)
            _within_budget(self.p, self.cfg, [{"agent": agent, "model": model}])
        except ValueError as e:
            return str(e)
        return ""

    def names(self, kind: str, agent: str) -> tuple[list[str], str, str]:
        """(candidates in order, what they are, why there are none) for the agent part of one choice."""
        if agent not in ("auto", "other"):
            return [agent], "", ""
        # "auto" = this layer did not say: build goes to another vendor than the lead, the rest to the lead's own.
        # "other" = another vendor than this pipeline's build (than the lead, on the build stage itself).
        base_is_lead = agent == "auto" or kind == "build"
        base = self.lead if base_is_lead else self.build_agent
        if base_is_lead and not self.lead_known:
            return [], "", (f"who leads is not known ({self.lead!r}): add --from claude (or codex, dsh, ...), or write "
                            "an agent in the stage")
        if not base:
            return [], "", "`other` means another vendor than the build stage, which was not settled"
        if agent == "auto" and kind != "build":
            return [self.lead], "the lead's own agent", ""
        what = f"another vendor than {'the lead' if base_is_lead else 'the build stage'} ({base})"
        names = agents.others(base, self.cfg, only_installed=False)
        return names, what, "" if names else f"there is no agent of another vendor than {base}"

    def seat(self, stage: Stage, row: dict | None) -> Seat:
        from .commands.common import _agent_of_model
        kind, tier = stage.kind, TIERS[stage.kind]
        if stage.use:
            choices, source = stage.use, "preset"
        elif row:
            choices, source = (row,), f"role {kind} ({row['source']})"
        else:
            choices, source = ({"agent": "auto", "model": "auto", "effort": "auto"},), "default"
        seat = Seat(kind, MODES[kind], tier, source, note=stage.note, paths=stage.paths)
        skipped: list[str] = []
        for choice in choices:
            names, what, none_why = self.names(kind, choice["agent"])
            if source == "default" and what:
                seat = replace(seat, source=f"default: {what}")          # said also when no one there can start
            if not names:
                skipped.append(none_why)
                continue
            for agent in names:
                model, effort = _default(self.cfg, tier, agent)
                model = choice["model"] if choice["model"] != "auto" else model
                effort = choice["effort"] if choice["effort"] != "auto" else effort
                if not model or not effort:
                    skipped.append(f"{agent}: tier {tier} configures no {'model' if not model else 'effort'} for it; "
                                   "write agent:model:effort")
                    continue
                owner = _agent_of_model(model, self.cfg)
                if owner and owner != agent:
                    skipped.append(f"{agent}:{model}: {model} is a {owner} model")
                    continue
                why = self.unusable(agent, model)
                if why:
                    skipped.append(why)
                    continue
                return replace(seat, agent=agent, model=model, effort=effort, skipped=tuple(skipped),
                               problem=self.not_allowed(agent, model, effort, kind))
        problem = "; ".join(skipped)
        if source == "default" and kind == "build":         # it wanted another vendor than the lead: how to go on
            problem += (". Fix: set `use` on this stage in a preset of your own, or "
                        "`ccx roles set build <agent>:<model>:<effort>`")
        return replace(seat, skipped=tuple(skipped), problem=problem)

    def not_allowed(self, agent: str, model: str, effort: str, kind: str) -> str:
        """security.allowed_models (#1059) for the seat that was picked. Said here rather than skipped over: a list of
        choices covers what is missing, not what the settings forbid."""
        v = allowlist.verdict(self.cfg, agent, model)
        if not v["allowed"]:
            return (f"{agent}:{model} is not in security.allowed_models ({agent} allows: "
                    f"{', '.join(v['allowed_models'])}). Fix: name a listed model (the stage's `use`, or `ccx roles set "
                    f"{kind} {agent}:<model>:{effort}`), or add it to the list")
        pv = provider_of(self.cfg, agent)
        cli = pv.get("agent", "claude") if pv else agent
        perm = ((self.cfg.get("permissions") or {}).get(cli) or {}).get(MODES[kind]) or []
        extra = [str(x) for x in (pv or {}).get("args") or []]
        hand = allowlist.handwritten(self.cfg, agent, [(f"[permissions].{cli}.{MODES[kind]}", list(perm)),
                                                       (f"[providers].{agent}.args", extra)],
                                     agents.get(cli).model_args)
        return "" if hand["allowed"] else hand["why"]


def _is_git(cwd: Path) -> bool:
    from .workspace import _git
    return cwd.is_dir() and _git(cwd, "rev-parse", "--show-toplevel")[0] == 0


def _roles(p: Paths, cwd: Path, cfg: dict) -> dict[str, dict]:
    try:
        return {r["name"]: r for r in roles.table(p, cwd, cfg)["roles"]}
    except (ValueError, OSError) as e:
        raise ValueError(f"{e}\n[roles] could not be read, and a stage without `use` needs it. It may be a role this "
                         "preset does not use: fix it, or give every stage a `use`.") from e


def resolve(p: Paths, cfg: dict, name: str, *, cwd: Path, caller: str) -> Lineup:
    """Who would do each stage of preset `name` in `cwd`, led by `caller`, and why it cannot start if it cannot.

    Each stage: its `use`, else the [roles] entry with the stage's name, else build = another vendor than the lead and
    the rest = the lead's own agent. Of a list (or "another vendor") the first that could start now is taken.
    ValueError: the preset, [roles] or security.allowed_models cannot be read."""
    stages = load(cfg, name)
    allowlist.load(cfg)                     # a list that cannot be read stops here, not as "no limit"
    problems = []
    if not _is_git(cwd):
        problems.append(f"{cwd} is not a git repository: a preset needs one, to see what changed and to undo it")
    table = _roles(p, cwd, cfg) if cwd.is_dir() and any(not s.use for s in stages) else {}
    settle = _Settle(p, cfg, caller)
    seats: dict[str, Seat] = {}
    for stage in sorted(stages, key=lambda s: s.kind != "build"):        # build first: `other` is measured from it
        row = None if stage.use else table.get(stage.kind)
        seats[stage.kind] = settle.seat(stage, row)
        if stage.kind == "build":
            settle.build_agent = seats["build"].agent
        if row:
            unused = sorted(row["defaults"]) + (["a brief template"] if row["template"] else [])
            if unused:
                settle.notes.append(f"{stage.kind}: role {stage.kind} also sets {', '.join(unused)}; a preset does not "
                                    "use them")
    ordered = tuple(seats[s.kind] for s in stages)
    notes = settle.notes
    for i, s in enumerate(ordered, 1):
        if s.problem:
            problems.append(f"stage {i} ({s.kind}): {s.problem}")
        elif s.skipped:
            notes.append(f"{s.kind}: {'; '.join(s.skipped)}; using {s.rung}")
    for agent in dict.fromkeys(s.agent for s in ordered if s.agent):
        if settle.state(agent)["logged_in"] is None:
            notes.append(f"{agent}: no login evidence found (a keychain or environment login may exist)")
        elif settle.state(agent)["logged_in"] is False and not agents.require_ready(cfg):
            notes.append(f"{agent}: reported as not logged in (routing.require_ready is off, so not refused)")
    if any("gemini" in " ".join((s.agent, s.problem, *s.skipped)) for s in ordered):      # named anywhere above
        notes.append("Gemini is experimental: never run on a real machine")
    return Lineup(name, cwd, caller, ordered, tuple(problems), tuple(notes))


# ------------------------------------------------------------------ what it has cost before

def past_costs(p: Paths, seats: tuple[Seat, ...]) -> dict[str, str]:
    """Per stage, the median API-equivalent $ of past runs of the same model and the same read/write kind in this
    ledger, from MIN_PAST_RUNS up; "unknown" below that. Evaluation runs are not counted."""
    found: dict[tuple[str, str], list[float]] = {}
    for row in ledger.rows(p):
        rungs = row.get("rungs")
        usd = row.get("ae_usd")
        if row.get("type") or ledger.is_eval(row) or not isinstance(rungs, list) or not rungs:
            continue
        if not isinstance(rungs[-1], str) or not isinstance(usd, (int, float)) or ledger._bad_num(usd):
            continue
        found.setdefault((rungs[-1].rsplit(":", 1)[0], str(row.get("mode"))), []).append(float(usd))
    out = {}
    for s in seats:
        if not s.agent:
            continue
        vals = found.get((f"{s.agent}:{s.model}", s.mode), [])
        out[s.kind] = (f"median ${median(vals):.4f} of {len(vals)} {s.mode} runs" if len(vals) >= MIN_PAST_RUNS
                       else f"unknown (fewer than {MIN_PAST_RUNS} recorded {s.mode} runs)")
    return out


def describe(p: Paths, lineup: Lineup) -> dict:
    """The preview `ccx way --preset NAME --dry-run` prints."""
    costs = past_costs(p, lineup.seats)
    stages = []
    for s in lineup.seats:
        row = {"stage": s.kind, "who": s.rung or None, "mode": s.mode, "from": s.source}
        if s.note:
            row["note"] = s.note
        if s.paths:
            row["paths"] = list(s.paths)
        if s.problem:
            row["problem"] = s.problem
        if s.kind in costs:
            row["past_cost"] = costs[s.kind]
        stages.append(row)
    return {"preset": lineup.preset, "experimental": True, "can_start": lineup.ok, "cwd": str(lineup.cwd),
            "lead": lineup.lead, "stages": stages, "problems": list(lineup.problems), "notes": list(lineup.notes),
            "cost_warning": COST_WARNING}
