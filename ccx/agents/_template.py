"""Template for a new agent CLI (I1/I8). Nothing in the core changes; the steps:
  1. copy this file to `ccx/agents/<name>.py`;
  2. add <name> at the END of DELEGATE_AGENTS in ccx/config.py (the one list; agents.NAMES is it): at the end, the
     order others() breaks ties by and the order the lead is recognised in stay as they are;
  3. add a <name> column to [tiers.T1] .. [tiers.T4] in config/tiers.toml (no T1: never asked to review on its own),
     and [permissions.<name>];
  4. optional: rungs in skills/task-routing/data/priors.toml (without them, picking a model by difficulty cannot
     price it; --to, --tier and [roles] still work);
  5. copy tests/fakes/fake_template.py to tests/fakes/fake_<name>.py;
  6. with no other change to ccx, run tests/test_vendor_literals.py, tests/test_vendor_combos.py,
     tests/test_vendor_install.py and tests/test_third_vendor.py (which walks this template through the whole path:
     work and usage, review, `ccx agents`, roles); CONTRIBUTING.md, "Adding an adapter", says the rest.

Before writing a line, read the CLI's own `--help` and docs and note here what you checked and its version, e.g.
  checked against `mytool --help` of mytool 1.4.0 (2026-10-25), not yet a real run:
  mytool run --json --model M [--resume <id>]   (task on stdin); events session{id} / usage{...} / final{text}
A new adapter starts as support="community": ccx tested it with a stand-in only. It becomes "official" after the
release check (H15) runs real read, write and resume tasks on the version in tested_version; `ccx doctor` warns when
the installed major.minor differs from it.

This file is not registered (its name starts with "_"); tests/test_agent_template.py runs it against the fake so the
template itself keeps working."""
from __future__ import annotations

from pathlib import Path

from ..config import RESULT_SCHEMA, loads_deep_safe
from ..cliparts import Invocation, Outcome, _json_from_text, classify, login_refused, usage_dict
from . import bin_argv
from .base import Adapter

NAME = "example"            # the command name, also the agent name in `--to` and in tiers.toml


def invocation(*, model: str, effort: str, perm: list[str], cwd: Path, prompt: str,
               run_dir: Path, resume_id: str | None = None, lean: bool = False) -> Invocation:
    """argv + stdin for one headless run. A CLI without a JSON-schema flag gets the schema in the prompt."""
    schema = RESULT_SCHEMA.read_text(encoding="utf-8")
    body = prompt + "\n\nYour final message must be only the JSON result object. JSON schema:\n" + schema
    argv = [*bin_argv(NAME), "run", "--json", "--model", model, *perm]
    if resume_id:
        argv += ["--resume", resume_id]
    return Invocation(argv, body, cwd, None)       # last arg: a file the CLI writes its last message to, if any


def parse(stdout: str, stderr: str, rc: int, _last: Path | None = None) -> Outcome:
    """Read the CLI's event stream: session id, token usage, the final text (which holds the JSON result)."""
    out = Outcome(ok=False)
    text, errors, usage = [], [], {}
    for line in stdout.splitlines():
        try:
            ev = loads_deep_safe(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):        # valid JSON but not an event (#1099)
            continue
        t = ev.get("type")
        if t == "session":
            out.session_id = ev.get("id") or out.session_id
        elif t == "usage":
            usage = ev
        elif t == "final":
            text.append(str(ev.get("text", "")))
        elif t == "error":
            errors.append(str(ev.get("message", "")))
    out.usage = usage_dict(fresh=usage.get("input", 0) or 0, cached=usage.get("cached", 0) or 0,
                           out=usage.get("output", 0) or 0)
    out.raw_text = "".join(text)
    out.result = _json_from_text(out.raw_text)
    out.ok = rc == 0 and out.result is not None
    if not out.ok:
        out.error = (errors[-1] if errors else stderr.strip()[-800:]) or f"exit code {rc}"
        out.kind = classify(" ".join(errors) + " " + stderr)     # quota / auth / ... drive fallback
        out.auth_problem = out.kind == "auth"
        if errors and login_refused(errors[-1]) and (rc != 0 or not out.raw_text):      # its own error only, never stderr's log lines
            out.logged_out()
    return out


ADAPTER = Adapter(
    name=NAME, vendor="example-vendor", support="community", tested_version="1.4.0",
    build=invocation, parse=parse,
    login_argv=None,                      # e.g. ("auth", "status") if the CLI can say whether it is logged in
    home=lambda: Path.home() / f".{NAME}",
    session_files="not read by ccx yet",
    context_file="AGENTS.md", start_hook=None,
    permissions="read-only / write flags (config [permissions.example])",
    can_lead=False, can_work=True, can_resume=True, builtin_subagents=False, quota_readable=False,
    # with quota_readable=True also quota_source="<word>": `ccx agents --now` says where the reading came from
    # (strings.json, avail_src_<word>) and shows no quota without it. A CLI that prints its own quota or models without
    # a model: ask_quota=, ask_models= (see antigravity.py), and asks_since=(1, 2) when older versions lack them
    live_cost=False, turn_hook=False,          # usage_live="stream" and ended once `parse` counts usage from
                                               # unfinished output
    sessions=None,                        # "ccx.agents.sessions_<name>:SESSIONS" (a ccx.sessions.Sessions) once ccx
                                          # can find and read its conversations and usage; None: said to be unread
    takeover=None,                        # "ccx.agents.takeover_<name>:READER" once ccx can read its sessions: a
                                          # takeover.Reader with find / read / parent_env (see ccx/takeover.py and
                                          # ccx/agents/takeover_codex.py); the shared flow then covers it unchanged
    context=None,                         # "ccx.agents.context_<name>:READER" (a ccx.context_share.Reader) once ccx can
                                          # read what its open session is about; `events` alone will do when sessions=
                                          # is filled in; None: `ccx peek` says it is not supported
    handoff=None,                         # "ccx.agents.<module>:NAME" with find / read for `ccx handoff
                                          # --from-transcript` alone, when `sessions` (usage too) is not there yet
    start_notice=None,                    # "injectSteps": a start hook that shows only the takeover notice (Antigravity)
    command="",                           # the program's name when it is not NAME ("" = NAME)
    needs_tier_model=False,               # True: no model shipped; picked on its own only with a tiers.toml row
    # #1199: what the core reads instead of spelling out tool names; empty = ccx skips that item for this tool
    repo_files=(),                        # files and folders of a repository it loads by itself and that can start
                                          # programs (hooks, MCP servers); find out before the first real use, see
                                          # CONTRIBUTING.md
    repo_files_always=False,              # True: the same files can undo the permissions of a run; asked before a write run too
    repo_files_off=False,                 # True: `invocation` leaves them out of read runs; False: ccx asks a person
    second_folder=False,                  # True: ccx can let it write in one more repository (`ccx run --also`); how is
                                          # written for each tool (ccx/alongside.py `let_in`, codex.reach_args)
    services=(),                          # where its model is reached, e.g. ("https://api.example.com",)
    label="",                             # the name people read ("" = NAME), e.g. "Example CLI"
    login_files=(),                       # files under home() that exist once logged in (never read); () = the
                                          # login state shows as Unknown (unless login_env or doctor says more)
    login_env=(),                         # only with login_files=(): variables whose being set means logged in
    login_how=(),                         # how to log in, e.g. ("example login",) or ("example", "/login");
                                          # () = hints name the program alone
    lead_env=(),                          # variables it sets for the commands it runs; () = never taken as the lead
    session_env=(),                       # the variable holding its conversation id; () = none read
    rated_as="",                          # the agent name its models are rated under in the price table, when that is
                                          # not NAME (e.g. a harness that runs a provider's models); "" = under NAME
)
