"""What ccx needs to know about one agent CLI (proposal I1/I2). Every adapter answers the same questions; what a
tool can't do is a False / None here, never an error somewhere else."""
from __future__ import annotations

import importlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..config import loads_deep_safe


def ends_with(*kinds: str) -> Callable:
    """`Adapter.ended` of a CLI whose last line has one of these as its `type` (or `event`)."""
    def ended(stdout: str) -> bool:
        try:
            ev = loads_deep_safe(stdout.rstrip().rsplit("\n", 1)[-1])
        except ValueError:
            return False
        return isinstance(ev, dict) and (ev.get("type") or ev.get("event")) in kinds
    return ended


def _load(ref: str | None):
    """What an adapter names as "module:NAME", imported when it is asked for."""
    if not ref:
        return None
    mod, name = ref.split(":")
    return getattr(importlib.import_module(mod), name)


@dataclass(frozen=True)
class Adapter:
    name: str
    vendor: str                       # who makes the model: "another vendor" means a different value here (I3)
    support: str                      # official = tested on a real machine every release; community = fakes only
    tested_version: str               # CLI version the flags below were checked against
    build: Callable                   # (model, effort, perm, cwd, prompt, run_dir, resume_id, lean) -> Invocation
    parse: Callable                   # (stdout, stderr, rc, last_message_file) -> Outcome
    login_argv: tuple | None          # `<cli> <these>` says whether it is logged in; None = ccx can't tell
    home: Callable[[], Path] | None   # the tool's own config folder
    session_files: str                # where its conversations live (for usage, handoff, archive)
    context_file: str                # the instruction file it loads by itself (memory points it at the hub)
    start_hook: str | None            # how ccx shows memory at session start; None = carry memory in the brief
    permissions: str                  # how read-only / write is given. That a protection was asked for is not that it
                                      # worked: a new one is recorded as "on" only on evidence from that very run,
                                      # and as "not confirmed" with the reason otherwise. `read_guard` does so
                                      # (claude_start.settle_read_guard); the other `read_*` fields say what was asked for
    can_lead: bool                    # start hook + memory wiring: can sit in the lead's chair
    can_work: bool                    # runs a headless sub-task and returns the JSON result
    can_resume: bool                  # continues a session by id
    builtin_subagents: bool           # has its own sub-agents (Agent tool, multi_agent)
    quota_readable: bool              # its subscription windows can be read
    live_cost: bool                   # ccx can see its built-in sub-agents' spend while a run is going
    turn_hook: bool                   # a per-turn hook exists (the H10 context hint)
    pay_per_token: bool = False       # billed in real money per token (an API key, no subscription quota):
                                      # never picked by a quota fallback or as a reviewer on its own
    run_env: Callable | None = None   # (mode) -> extra environment for one run, e.g. read-only via a variable
    locate: Callable | None = None    # () -> path of the CLI when it is installed but not on PATH (a desktop app's own)
    model_args: Callable | None = None  # (args) -> every model value hand-written in an argument list (#1081);
                                        # build with modelargs.finder; None = ccx does not read this CLI's spellings
    add_pictures: Callable | None = None  # (Invocation) puts its `pictures` beside the task, last of all before the start
                                      # (ccx/pictures.py); None = ccx cannot give it any, and says so
    takeover: str | None = None       # "module:NAME" of its takeover Reader (ccx/takeover.py, #1201): how ccx finds
                                      # its sessions for a folder and where the last turn stands, so the next lead
                                      # (another tool) is told it stopped mid-task; None = skipped quietly
    handoff: str | None = None        # "module:NAME" of an object with find(root, exclude, session) and read(path) for
                                      # `ccx handoff --from-transcript` alone (#1220), for a tool whose `sessions` (usage
                                      # included) are not read; None = `sessions` does it, or the tool is not read
    start_notice: str | None = None   # a session-start hook that shows only the takeover notice and handoffs (#610):
                                      # "injectSteps" = Antigravity's JSON; None = none (a lead uses `start_hook`)
    command: str = ""                  # the program's name when it is not `name` (PATH lookup, messages)
    needs_tier_model: bool = False    # ccx ships no model for it: picked on its own only once the tiers table
                                      # gives it one (agents.has_model); naming it still tries it
    over_acp: bool = False            # may be named in [acp] agents (ccx/agents/acp.py)
    used_model: Callable | None = None  # (stdout) -> the model it says it ran on, or None (ccx/actual_model.py)
    account_model: bool = False       # named without a model, it runs on the one the person's account uses
                                      # (agents.own_model): the adapter leaves the model out for ACCOUNT_MODEL
    long_wait: dict | None = None     # what its entry for the MCP job tools needs so that one call may wait 11 minutes
                                      # ({} = nothing); None = not known: ccx_show waits 50 seconds at most
    mcp: str | None = None            # "module:NAME" of its mcp_entries.Client: how `ccx mcp` connects this tool to the
                                      # MCP job tools through its own commands; None = by hand (docs/mcp-jobs.md)
    # #1199: what the core used to spell out per tool name. Every one has a default, so an adapter that leaves them
    # out still loads; an empty one means ccx skips that item for this tool (said next to each).
    repo_files: tuple = ()            # files and folders of a repository, from its top folder, that this tool loads by
                                      # itself and that can start programs (ccx/repofiles.py); () = none known
    repo_files_always: bool = False  # they can also undo the permissions ccx starts it with: asked before a write run too
    repo_files_off: bool = False      # ccx starts its read runs without them; False = there ccx asks a person first
    second_folder: bool = False       # ccx can let it write in one more repository (`ccx run --also`, ccx/alongside.py)
    label: str = ""                   # the name people read ("" = name); its first word where a short one fits
    services: tuple = ()              # addresses its model is reached at, asked whether anybody is there when an attempt
                                      # lost its connection (ccx/netlook.py)
    login_files: tuple = ()           # files under home() whose presence means logged in (stat only, never read);
                                      # () = the login state is Unknown unless login_env or doctor says otherwise
    login_env: tuple = ()             # read only when login_files is (): a variable set here means logged in
    login_how: tuple = ()             # how a person logs in: (command,) or (command, what to do inside it);
                                      # () = hints name the program alone
    install_how: tuple = ()           # how a person installs it, word for word from its maker's page: (command on Linux
                                      # and macOS, command in Windows PowerShell, that page). ccx shows it and never
                                      # runs it; () = ccx knows no command
    lead_env: tuple = ()              # variables it sets for the commands it runs: ccx then takes it as who typed
                                      # them, also one that cannot lead (checked from the end of agents.NAMES); () = never
    session_env: tuple = ()           # the variable(s) holding its current conversation id; () = none read
    rated_as: str = ""                # the agent name its models are rated under in the price table (the routing priors'
                                      # rungs) when that is not `name` (#885: dsh's are under the DeepSeek provider's);
                                      # "" = under `name`. Only the lookup for a model swap reads
                                      # it: what learns, picks and prices an agent stays under its own name
    context: str | None = None        # "module:NAME" of its context_share.Reader: what its open session is about, for
                                      # the other tools (`ccx run --context`, `ccx peek`, the per-turn line);
                                      # None = `ccx peek` says it is not supported, the hook leaves it out
    model_aliases: tuple = ()         # ((alias, prefix), ...): `--model alias` runs a model whose reported name
                                      # starts with prefix (#917: a pinned alias is not marked as another model);
                                      # prefix "": the alias switches model by phase, so it cannot be checked
    sessions: str | None = None       # "module:NAME" of its sessions.Sessions (#1199 step 4): how ccx finds and reads
                                      # its own conversations and their usage (handoff, usage, stats); None = ccx says
                                      # it cannot read them yet, and counts nothing for it
    quota_source: str = ""            # where its quota readings come from, for `ccx agents --now` (a word of
                                      # strings.json, avail_src_<this>); "" = ccx reads none (quota_readable is False)
    usage_live: str = ""              # #1616: where the usage of its finished requests can be read while it works:
                                      # "session" = its session file (recover.partial_usage), "stream" = `parse` counts
                                      # it in the output so far; "" = only at its end (--max-usd then cannot stop it)
    home_env: str = ""                # the variable that names the folder it keeps its sessions in (recover.home_of): where
                                      # ccx looks while a run with a folder of its own works; "" = the usual one
    ended: Callable | None = None     # #1616: (its output so far) -> has it done its work and is only slow to go: the
                                      # cap then no longer stops it (`ends_with` for one whose last line tells)
    turns_after_result: bool = False  # #1616: it can print a result and go on for another turn: one stopped in that
                                      # turn has used more than the result says
    ask_quota: Callable | None = None  # (argv, env) -> its quota as its own program gives it, without a model: a list
                                      # of {"window", "used", "resets_at", "window_minutes"[, "group"]} with every
                                      # window there is; raises ValueError / OSError. None = no such command
    quota_group: Callable | None = None  # (model) -> the "group" of ask_quota whose windows it uses; None = one quota
    model_limit: Callable | None = None  # (what quota.stop_evidence kept of a quota stop) -> the word in the names of the
                                      # models it was for ("opus") when only those are used up (#1665), else None
    ask_models: Callable | None = None  # (argv, env) -> the models its own program lists for this account, no model
                                      # asked: a list, or {name: False for one it can run but does not show}
    paid_overflow: Callable | None = None  # () -> is its "go on for money once the plan is used up" switch on, from its
                                      # own settings: True, False or None (cannot tell). Without it the readings may
                                      # say so (`paid` on a row, ccx/overflow.py)
    paid_where: str = ""              # where the person sees that switch
    mcp_servers: Callable | None = None  # () -> {name: settings} of the MCP servers it has for every project, read from
                                      # its own file; {} = none, or the file cannot be read
    mcp_remove: tuple = ()            # `<cli> <these> <name>` takes one of them out (`ccx uninstall`, #2109)
    asks_since: tuple = ()            # first version login_argv, ask_quota and ask_models may be run on: an older or
                                      # unreadable version is not asked (agents.can_ask); () = every version
    stand_in: str | None = None       # "module:NAME" of its standin.StandIn: how a self-check after an update
                                      # (ccx/selfcheck.py) runs it against a pretend service; None = it is not checked
    lead_events: str | None = None    # older form of `sessions` (a "module:function" reading its lead usage): still
                                      # accepted so an adapter written for it loads, but ccx reads `sessions` only

    def display(self) -> str:
        return self.label or self.name

    def short_name(self) -> str:
        return self.display().split()[0]

    def login_hint(self, style: str = "doctor") -> str:
        """How to log in, for a hint: doctor writes "`claude`, then /login", setup "claude  (then /login)"."""
        cmd, *then = self.login_how or (self.command or self.name,)
        if style == "setup":
            return cmd + (f"  (then {then[0]})" if then else "")
        return f"`{cmd}`" + (f", then {then[0]}" if then else "")

    def capabilities(self) -> dict:
        return {k: getattr(self, k) for k in ("can_lead", "can_work", "can_resume", "builtin_subagents",
                                              "quota_readable", "live_cost", "turn_hook", "pay_per_token")}
