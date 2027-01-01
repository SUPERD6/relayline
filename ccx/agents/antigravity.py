"""Antigravity CLI (Google, `agy`). EXPERIMENTAL (issue #613).

Two ways to drive it, chosen by [acp] agents in tiers.toml: on its own headless flags (the shipped setting; the rest
of this text) or over ACP (`agy acp`, ccx/agents/acp.py; with "antigravity" in that list). Both were run on
Linux with the real binary 1.6.2 against a local stand-in for the model on 2026-12-22 (no account, nothing spent):
docs/acp.md has what was seen. With an account, on Windows, only the headless flags so
far: read runs (1.6.0, 1.6.1), then small write jobs (2026-12-23).

The questions at the end of this file (login, quota, models) were seen from a real, signed-in 1.6.2.

The headless way was written from the official pages. Checked on 2026-12-16 against
antigravity.google/docs/{cli/headless, cli/reference, cli/modes, permissions, install, getting-started, changelog}
(latest CLI in the changelog: 1.5.31, 2026-12-15):

  agy --input-format stream-json --output-format stream-json --json-schema <file> --model <slug> [--effort E]
      --mode plan --sandbox | --mode auto   [--conversation <id>]
  stdin: one line {"event":"user","message":{"content": ...}}; the process exits when stdin is closed.
  stdout: {"event":"init","conversation_id":...} / {"event":"step_update","step_update":{...,"usage"}} /
  {"event":"result","result":{conversation_id, status, response, error?, structured_output?, usage{input_tokens,
  output_tokens, thinking_tokens, cache_read_tokens, total_tokens}}}. status is SUCCESS or one of ERROR, CANCELED,
  INTERRUPTED, INVALID, WAITING, RUNNING.

Why stdin and not `-p <prompt>`: `-p` takes the prompt only as an argument (1.1.1 stopped reading stdin with it),
and a brief does not fit a Windows command line. stream-json input is 1.1.15+, `--json-schema` 1.1.8+, `--mode`
honoured headless 1.1.12+, an unknown `--conversation` id fails instead of silently starting a new one 1.5.20+
(1.5.31 is what this file assumes).

Not verified (the pages do not say; #613): that --json-schema, --mode and --conversation behave the same with
stream-json input; the text of the permission notice on stderr and of a quota error. Token buckets are read from the
pages' examples: input_tokens excludes cache_read_tokens (a later turn has 278 input, 30214 cache read) and
output_tokens includes thinking_tokens (total = input + output).

Seen (1.6.2, Windows, #1691): the `result` of a resumed conversation counts it from its start, earlier processes
included; the `step_update` counts are this process's own, and in a first process they add up to its `result`.

Permissions (config [permissions.antigravity]): `--mode` is always passed, because without it the CLI follows the
person's settings.json (since 1.5.7 that means auto). A tool call that needs approval is soft-denied headless:
the run goes on and exits 0, so ccx's own result check (--check, "no_changes"), not the exit code, says whether a
write happened. read = plan + --sandbox: plan is NOT a read-only guarantee (the page says it adds a /plan prefix,
and the person's allow rules or "always-proceed" still apply). write = auto, not accept-edits (which denies every
command, tests included) and not --dangerously-skip-permissions (approves everything). auto needs the terminal
sandbox and a personal account (Windows: 11 24H2+, CLI 1.4.4+); without it the CLI warns on stderr and runs in
default mode, where writes may be denied. auto also approves edits in other version-controlled repositories
outside the task's folder (1.5.14+): set write to ["--mode", "accept-edits"] to keep edits inside it.

Model: no slug is built in (they change often). Named without one, agy runs on the account's own model; pass --model,
or add [tiers.*] antigravity = {...} rows in your own tiers.toml with slugs from `agy models`. A slug that ends in
-low .. -max carries its effort: --effort is then not passed, and so it is not passed either for an effort the CLI
does not know ("default")."""
from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path

from ..config import RESULT_SCHEMA, loads_deep_safe
from ..cliparts import ASK_TIMEOUT, Invocation, Outcome, _json_from_text, classify, login_refused, converse, counts, usage_dict
from ..osproc import which
from . import acp
from . import bin_argv
from .base import Adapter, ends_with
from .modelargs import finder

EFFORTS = ("low", "medium", "high", "xhigh", "max")
# `auto` is not offered without the terminal sandbox or the account's roll-out: then edits in the folder still go
# without asking and commands do not (they are refused), which is less than auto gives, never more
ACP = acp.Spec(args=("acp",), modes={"auto": ("auto", "accept-edits")}, login="agy login",
               error_marks=("\u26a0 agent executor error",))


def locate_agy() -> str | None:
    """Where the official installer puts `agy`, for when it is not on PATH (agents.find_bin looks there first, by
    the adapter's `command`; an `antigravity` command may be the IDE's launcher and is never used)."""
    if which("agy") or os.environ.get("CCX_NO_LOCATE"):
        return None
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        cand = Path(local) / "agy" / "bin" / "agy.exe" if local else None
    else:
        cand = Path.home() / ".local" / "bin" / "agy"
    return str(cand) if cand and cand.is_absolute() and cand.is_file() and os.access(cand, os.X_OK) else None


def antigravity_invocation(*, model: str, effort: str, perm: list[str], cwd: Path, prompt: str,
                           run_dir: Path, resume_id: str | None = None, lean: bool = False) -> Invocation:
    if acp.enabled("antigravity"):
        return acp.invocation("antigravity", ACP, model=model, effort=effort, perm=perm, cwd=cwd, prompt=prompt,
                              run_dir=run_dir, resume_id=resume_id)
    # the schema goes into the prompt too: whether --json-schema holds with stream-json input is not verified
    body = prompt + "\n\nYour final message must be only the JSON result object. JSON schema:\n" \
        + RESULT_SCHEMA.read_text(encoding="utf-8")
    argv = [*bin_argv("antigravity"), "--input-format", "stream-json", "--output-format", "stream-json",
            "--json-schema", str(RESULT_SCHEMA)]
    if model != acp.ACCOUNT_MODEL:       # left out: agy uses the account's own
        argv += ["--model", model]
    if effort in EFFORTS and model.rsplit("-", 1)[-1] not in EFFORTS:
        argv += ["--effort", effort]
    argv += perm
    if resume_id:
        argv += ["--conversation", resume_id]
    line = json.dumps({"event": "user", "message": {"content": body}})
    return Invocation(argv, line + "\n", cwd, None, spill_dir=run_dir)


_COUNTS = ("input_tokens", "cache_read_tokens", "output_tokens")


def parse_antigravity(stdout: str, stderr: str, rc: int, _last: Path | None = None) -> Outcome:
    if acp.is_acp(stdout):
        return acp.parse(ACP, stdout, stderr, rc)
    out = Outcome(ok=False)
    result, text, steps = None, [], [0, 0, 0]
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = loads_deep_safe(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        kind = ev.get("event")
        if kind == "init":
            out.session_id = ev.get("conversation_id") or out.session_id
        elif kind == "step_update" and isinstance(ev.get("step_update"), dict):
            s = ev["step_update"]
            out.session_id = s.get("conversation_id") or out.session_id
            if s.get("step_type") == "agent_response" and isinstance(s.get("text_delta"), str):
                text.append(s["text_delta"])
            step, whole = counts(s.get("usage"), *_COUNTS)
            steps, out.usage_short = [a + b for a, b in zip(steps, step)], out.usage_short or not whole
        elif kind == "result" and isinstance(ev.get("result"), dict):
            result = ev["result"]
        elif kind is None and "status" in ev and "conversation_id" in ev:
            result = ev                     # the single-object envelope (--output-format json, e.g. an early error)
    result = result or {}
    out.session_id = result.get("conversation_id") or out.session_id
    total, whole = counts(result.get("usage"), *_COUNTS)
    out.usage_short = out.usage_short or not whole
    fresh, cached, made = total if any(total) else steps    # killed, or an error that gives no total: the steps' sum
    out.usage = usage_dict(fresh=fresh, cached=cached, out=made)
    # the result's counts are the conversation's: delegate takes these when it resumed
    out.own_usage = usage_dict(fresh=steps[0], cached=steps[1], out=steps[2])
    response = result.get("response")
    out.raw_text = response if isinstance(response, str) and response else "".join(text)
    structured = result.get("structured_output")
    # only the final answer can be the result: the streamed text_delta pieces (raw_text's fallback) may hold JSON
    # from a message in the middle of the run
    out.result = structured if isinstance(structured, dict) else \
        _json_from_text(response if isinstance(response, str) else "")
    status = result.get("status")
    out.ok = rc == 0 and status == "SUCCESS" and out.result is not None
    denied = result.get("denied_actions")            # seen with 1.6.2: [{"action": "command", "display_name": "Bash"}]
    if isinstance(denied, list):
        out.permission_denials = len(denied)
    if not out.ok:
        error = str(result.get("error") or "")
        if not error and status == "SUCCESS" and out.result is None and out.permission_denials:
            # a refusal ends the turn: "SUCCESS", no answer (seen with 1.6.1 and 1.6.2); the status is not a verdict
            names = dict.fromkeys(str(d.get("action")) if isinstance(d, dict) else str(d) for d in denied)
            error = f"no result: ended after a request that was refused: {', '.join(names)}"[:600]
        noted = [x.strip() for x in stderr.splitlines() if "AGY_ERROR" in x]
        out.error = (error or (noted[-1] if noted else "") or stderr.strip()[-800:]
                     or (f"status {status}" if status else f"exit code {rc}"))
        out.kind = classify(str(result.get("error") or "") or " ".join(noted))
        # stderr also carries progress and permission notices: read it only when the CLI did not report success
        if out.kind == "error" and status != "SUCCESS":
            out.kind = classify(stderr)
        said = (error + " " + ("" if status == "SUCCESS" else stderr)).lower()
        if "authentication required" in said:   # the headless page's wording; no classify() hint matches it
            out.kind = "auth"
        out.auth_problem = out.kind == "auth"
        if login_refused(error) or not stdout.strip() and any(map(login_refused, stderr.splitlines())):
            out.logged_out()
    return out


def antigravity_home() -> Path:
    return Path(os.environ.get("CCX_AGY_HOME") or Path.home() / ".gemini") / "antigravity-cli"


# ---------------------------------------------------------------- its own answers, without a model
# Seen with a real, logged-in agy 1.6.2 on Windows (2026-12-22): `agy usage --output-format json` (2.6 s, token usage
# all 0) and `agy models` (2 s, `slug<TAB>name` a line; it has no JSON form). Both came with 1.6.1.
WINDOW_MINUTES = {"weekly": 10080, "5h": 300}


def ask_quota(argv: list[str], env: dict) -> list[dict]:
    """One quota for Gemini models and one for the others, each with a weekly and a 5-hour window."""
    try:
        got = loads_deep_safe("\n".join(converse([*argv, "usage", "--output-format", "json"], [], lambda line: False,
                                                  env=env, timeout=ASK_TIMEOUT)))
        groups = got["command"]["data"]["groups"]
        out = []
        for group in groups:
            rows = []
            for b in group["buckets"]:
                name, _, _ = b["id"].rpartition("-")
                left, reset = b.get("remaining_fraction"), b.get("reset_time")      # no reset_time while it is full
                if type(left) not in (int, float):
                    rows = []              # a share it does not give is not a full one: say nothing about this group
                    break
                rows.append({"window": b["id"], "group": name, "used": round(1 - left, 4),
                             "resets_at": datetime.fromisoformat(reset).timestamp() if reset else None,
                             "window_minutes": WINDOW_MINUTES.get(b.get("window"))})
            out += rows
        return out
    except (KeyError, TypeError, AttributeError, ValueError) as e:
        raise ValueError("no quota in the answer of `agy usage`") from e


def paid_overflow() -> bool | None:
    """`useG1Credits` in the CLI's settings.json ("Use AI Credits"): with it on, the account's AI credits pay for
    requests once the plan's quota is used up, without an error. Off by default, and the CLI saves only what differs
    from its default (antigravity.google/docs/cli/settings and /credits, read 2026-12-24; the app has a switch of its
    own). Only this one key is looked at. None: no such file, or not readable."""
    try:
        got = loads_deep_safe((antigravity_home() / "settings.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    on = got.get("useG1Credits", False) if isinstance(got, dict) else None
    return on if type(on) is bool else None


def quota_group(model: str) -> str:
    return "gemini" if model.startswith("gemini") else "3p"


def ask_models(argv: list[str], env: dict) -> list[str]:
    lines = converse([*argv, "models"], [], lambda line: False, env=env, timeout=ASK_TIMEOUT)
    out = [slug for slug, tab, _ in (line.partition("\t") for line in lines) if tab and re.fullmatch(r"[\w.:/-]{1,80}", slug)]
    if not out:
        raise ValueError("no models in the answer of `agy models`")
    return out


# Model arguments (#1081, security.allowed_models): `--model <slug>` / `--model=<slug>`; the pages list no short form
MODEL_ARGS = finder(long=("--model",))

ADAPTER = Adapter(
    name="antigravity", vendor="google", support="community", tested_version="1.5.31",
    build=antigravity_invocation, parse=parse_antigravity,
    # antigravity.google/docs/install ("Authenticate", read 2026-12-16): `agy login` signs in through the browser
    # (`--no-browser` prints a URL instead); `agy login --status` exits 0 if signed in, 1 otherwise. Run for real
    # on 1.6.2 (2026-12-22): exit 0 and "Signed in as <email> (Google OAuth)."; available.login_answer takes the
    # address out. The pages do not say since which version it exists, and an older agy could take it for a plain
    # `agy login` and open a browser: asks_since keeps ccx from running it there (the login state shows Unknown).
    # Credentials live in the OS keyring, so there is no login file (login_files=()), and an API key needs
    # modelProvider in settings.json too, so a variable alone proves nothing (login_env=()).
    login_argv=("login", "--status"), asks_since=(1, 6, 1), login_how=("agy login",),
    install_how=("curl -fsSL https://antigravity.google/cli/install.sh | bash",
                 "irm https://antigravity.google/cli/install.ps1 | iex",
                 "https://antigravity.google/docs/getting-started"),  # read 2026-12-31
    home=antigravity_home,
    session_files="brain/<id>/.system_generated/logs/transcript.jsonl: read for takeover and handoff only (#1220); usage not read (#612)",
    takeover="ccx.agents.agy_transcript:READER", handoff="ccx.agents.agy_transcript:HANDOFF",
    start_notice="injectSteps",             # its SessionStart hook (#610): only with hooks.antigravity_start = true, then `ccx sync --apply`
    context_file="AGENTS.md", start_hook=None,
    permissions="experimental; --mode plan --sandbox | --mode auto (config [permissions.antigravity]); over ACP every "
                "request the mode leaves open is refused",
    can_lead=False, can_work=True, can_resume=True, builtin_subagents=True, quota_readable=False,
    ask_quota=ask_quota, quota_group=quota_group, ask_models=ask_models,     # for `ccx agents --now`; --to auto reads no quota here
    paid_overflow=paid_overflow, paid_where='/settings in agy, "Use AI Credits"',
    live_cost=False, usage_live="stream", ended=ends_with("result", "acp.result"),
    turn_hook=False, locate=locate_agy, model_args=MODEL_ARGS,
    command="agy", needs_tier_model=True, account_model=True, over_acp=True,
    used_model=acp.model_of,                # its own flags report none
    model_aliases=(("default", ""),),       # the account's own model: nothing to compare with
    # each of the three folders is read, from the task's folder up to the repository's top, whether or not it is a
    # trusted workspace and over ACP too; no option or setting turns it off (1.6.2 with a stand-in model, 2026-12-22)
    repo_files=tuple(f"{d}/{n}" for d in (".agents", ".agent", "_agents")
                     for n in ("hooks.json", "mcp_config.json", "plugins")),
    mcp="ccx.agents.mcp_entries:ANTIGRAVITY",
    long_wait={"timeoutSeconds": 660},      # 180 without it (docs, 2026-12-23)
    services=("https://cloudcode-pa.googleapis.com",),
    label="Antigravity CLI (agy)",          # usage reading is #612
    # set for every command its agent runs, in its sandbox and out of it (1.6.7 on Linux with a stand-in model, 2027-01-01; not
    # on its pages). Either one is enough. It still cannot lead (can_lead): ccx only knows who typed the command
    lead_env=("ANTIGRAVITY_AGENT", "ANTIGRAVITY_CONVERSATION_ID"), session_env=("ANTIGRAVITY_CONVERSATION_ID",),
)
