"""One piece of work to hand to an agent, as every way in describes it (the command line, the queue, the page, MCP, a review)
and as ccx/delegate.py runs it. Data only."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Request:
    to: str                   # codex | claude
    brief: str
    tier: str = "T2"
    mode: str = "write"       # write (default: sub-agents may edit) | read
    cwd: Path = Path.cwd()
    caller: str = "unknown"
    resume_run: str | None = None   # earlier ccx run id to continue
    worktree: bool = False
    worktree_base: str | None = None   # head | upstream; None = [worktree] base (default head)
    from_branch: str | None = field(default=None, kw_only=True)  # explicit local or remote-tracking worktree base
    branch_name: str | None = field(default=None, kw_only=True)  # what the worktree's branch starts with, instead of ccx/
    branch_preview: dict | None = field(default=None, kw_only=True)  # ref and commit used for file preflight
    escalate: bool | int | None = None
    label: str = ""
    model: str | None = None        # explicit model/effort (from task-routing or --model/--effort);
    effort: str | None = None       # when set, the escalation path comes from the routing ladder
    route: dict | None = None       # {b, rung, ladder, minutes, rubric, ...} — what learning needs
    fallback: bool = True           # on quota/rate limit, go on with the other agents
    start_elsewhere: bool = False   # the tool it names has next to nothing left of its plan: begin on another, as after a quota stop
    own_folder: bool = False        # ccx made cwd for this run and throws it away: no project of the person's (firstchange.free). No flag sets it
    no_copy: bool = False           # start in a folder without git although nothing can be undone then (ccx/folders.py)
    stays: str = ""                 # why fallback is off when an earlier run decided it (takeover_run.inherit)
    model_named: bool = False       # the model was named, now or for the run this one goes on from (plan._model_named)
    task: str | None = None         # task-checkpoint task id ...
    step: int | None = None         # ... and step this run belongs to
    provider: str | None = None     # e.g. deepseek: same agent CLI, another model API
    mcp: bool | str | None = None   # load MCP tools (Claude: their schemas; Codex: ~/.codex servers), or who asked; default from config
    continued: bool = False         # resume_run is a finished earlier task: reuse its session for a NEW task
    handover: bool = False          # resume_run is the leg before this one: the same job, a conversation of its own (handover.py)
    side_message: bool = False      # resume_run's session answers a board message: not a follow-up of its task
    fork_lead: str | None = None    # Claude lead session id: the sub-agent starts as a fork of it (same tool only)
    ephemeral: bool = False         # one-shot (ask/selftest): nothing saved to the tools' session history
    keep_session: bool = False      # ephemeral for ccx, but the tool keeps its session (a discuss turn resumed once)
    check: str | None = None        # acceptance command: the sub-agent runs it, then ccx runs it again
    check_not_run: str | None = None   # why a check from a plan or an agent was not run (ccx/plan_check.py)
    job_limits: dict | None = None  # what was said of the whole job at the page: who takes no part, who reviews (joblimits.py)
    check_origin: str = "flag"      # where `check` came from: "flag" (typed) or "plan" (a plan, a split: plan_check)
    check_spec: object = None       # a plan's check in its own words (resolved again on resume; shown to the agent)
    mode_source: str = "explicit"   # explicit | inferred | default (ccx/modes.py)
    mode_why: str = ""
    allow_subagents: bool = True    # the sub-agent may use its own sub-agents (one level, counted, capped: F9)
    subagents: str = "auto"         # auto | off | N: how many of its own at once (F10; auto = the tool's default)
    budget_usd: float | None = None # this piece's spending cap for its own sub-agents (F11; else [subagents] max_usd)
    parallel: bool | None = None    # say "use sub-agents for the independent parts" (F14; only when True, i.e. --parallel)
    lead_session: str | None = None # the lead conversation this run belongs to (for auto-continue)
    review: str | None = "auto"     # independent review by another vendor's cheap model: auto | on | off (F1);
                                    # None (a resume not given one): the resumed run's own setting
    reviewer: str | None = None     # who reviews, agent[:model[:effort]] (--reviewer); None: ccx picks (review.reviewers)
    reviewer_kept: bool = False     # named for an earlier run of this work: when it cannot be asked, the review says so
    risk: str | None = None         # low | visible | critical (from the routing rubric): visible+ is reviewed
    review_round: int = 0           # 1 = this run fixes what a review found
    prior_issues: list[str] | None = None   # a fix round: the review issues it was handed ([review] fix_rereview)
    share_context: str | None = None  # auto | on | off: the lead's recent work, from its session file (context_share)
    namecheck: str | None = None    # warn | fail | off: static undefined-name check (None = [defaults] namecheck)
    run_id: str | None = None       # the id to use (`ccx q run` names it up front so `q ls` can show it)
    progress: bool = False          # a foreground `ccx run`/`resume`: one stderr line every ~30 s while it waits
    finish_note: str | None = None  # `ccx batch --merge`: the merged run's own Finish text (ccx/merge.py FINISH)
    merge_of: str | None = None     # a follow-up / spun-off run of a merged run (`ccx batch --merge`): that run's id
    max_usd: float | None = None    # P0-15 --max-usd: cap on the whole job (attempts, reviews, whatever goes on with it: jobcost.py)
    usual_cap: bool = False         # max_usd is what the caller gives every job (an MCP connection), not this one: daymoney.py
    chain_usd: float = 0.0          # what the job cost before this run (a fix round: its first run + review)
    max_tokens: int | None = None   # #1616 --max-tokens: the same cap counted in tokens (livecap.tokens)
    chain_tokens: int = 0           # as chain_usd, in tokens
    chain_cache_reads: int = 0      # how many of those were cache reads (for the receipt)
    chain_unknown: int = 0          # #1060: attempts of those earlier runs whose cost is unknown (learn.cost_unknown)
    caps_given: tuple[str, ...] = ()    # of max_usd, max_tokens: said by whoever gave the job (0 too), not from the settings
    caps_named: tuple[str, ...] = ()    # those of them this very command named; the others are kept from the run before
    chain_unread: int = 0           # #1769: those (and reviews) whose tokens are not all in chain_tokens
    git_config_before: dict | None = field(default=None, repr=False)     # #1656: before the first run (gitconfig.State)
    walk_setup: dict | None = field(default=None, repr=False)     # #1903: how the first run found `ccx walk` set ({}: not; "cannot": why)
    user_task: str | None = None    # original task, before role/project wrapping; explicit callers may supply it
    user_words_file: str | None = None  # explicit original wording; otherwise opt-in Claude transcript
    brief_warnings: list[dict[str, str]] | None = None  # additive, advisory dispatch diagnostics
    given: dict | None = None       # what the person named (to/model/effort/tier/provider): rung reasons only (#379)
    explicit_session: bool = False  # `ccx resume` / --seat: the person named this session, so a claim on it refuses (#855)
    resume_overrides: tuple[str, ...] | None = None   # ccx resume: which limits it named (unattended.NAMED). None: another command
    limits_kept: tuple[str, ...] = ()       # set by unattended.keep_limits: which of them it took over from the job before
    not_agent: tuple[int, ...] = ()  # #1213 `ccx resume --not-agent PID` (repeatable): the person looked, not the sub-agent
    rungs_not_installed: list | None = None   # #1658: set by first_plan: rungs of its own it passed over
    not_read_only: str | None = None          # set by first_plan: why later rungs were left out of read-only work
    allowlist_note: dict | None = None  # #1059: set by first_plan only when security.allowed_models limits an agent
    pinned: bool = False            # #917: ccx changes neither the agent, the model nor the effort, it stops instead
    pipeline: dict | None = None    # #917: {id, stage} of the `ccx way --preset` stage this run is; kept on a resume
    queue_run: str | None = None    # runner that owns this piece, independent of its task or session
    asks_person: bool = False       # the brief says that ccx asks the person (nod.ASK_HINT): a question ends the run
    enough: Callable | None = None  # of a queue's piece (nod.enough): asked with the record before another AI goes on after one failed
    caps_agreed: bool = False       # the person's one-time yes (--grant) named the caps typed with it
    before_start: Callable | None = None  # after all admission checks, before reserving a run folder
    user_words_text: str | None = None  # the exact file contents checked for this dispatch
    restart_task: str | None = None  # task_so_far as checked for a granted resume without a session, or --after
    whole_task: str | None = None       # what a review goes by when `brief` is not all of it (delegate.asked_here)
    reviewed_by: tuple[str, ...] = ()   # a fix round: who reviewed the run it fixes (takeover_run.reviewers)
    fix_writer: str | None = None       # #1687 ... and who wrote it last (it may have climbed away from `to`)
    session_of: str | None = None       # a follow-up: the agent whose session it goes on in
    only_there: str = ""                # ... and why no other agent can go on with it
    reviewer_rungs: list[str] | None = None     # #1687: the rungs first_plan left out of a fix round for that
    also: Path | None = None        # a second folder to change (--also), said only when a job is given out; then as looked at (alongside.of)
    also_git: dict | None = field(default=None, repr=False)     # git_config_before of that one
    images: tuple[str, ...] = ()    # pictures named with it (--image), as paths ...
    pictures: list | None = field(default=None, repr=False)      # ... and all the job has, read (pictures.py): of the run before too
    private: bool = False           # add nothing of the person's own (see delegate._asked_by): a review of such a run
    legacy_max_usd: float | None = None  # before caps_given: still a ceiling, never permission to override a tighter default
