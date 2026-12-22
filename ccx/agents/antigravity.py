"""Antigravity CLI (Google, `agy`). EXPERIMENTAL (issue #613).

Two ways to drive it, chosen by [acp] agents in tiers.toml: over ACP (`agy acp`, ccx/agents/acp.py; the shipped
setting) or on its own headless flags (the rest of this text; take "antigravity" out of that list). Both were run on
Linux with the real binary 1.6.2 against a local stand-in for the model on 2026-12-22 (no account, nothing spent):
docs/acp.md has what was seen. With an account, on Windows, only read runs on the headless flags so far (1.6.0, 1.6.1).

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
stream-json input; the text of the permission notice on stderr and of a quota error; whether a resumed
conversation's usage counts earlier processes too. Token buckets are read from the pages' examples: input_tokens
excludes cache_read_tokens (a later turn has 278 input, 30214 cache read) and output_tokens includes
thinking_tokens (total = input + output).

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
from pathlib import Path

from ..config import RESULT_SCHEMA, loads_deep_safe
from ..runners import Invocation, Outcome, _json_from_text, bin_argv, classify, usage_dict, which
from . import acp
from .base import Adapter
from .modelargs import finder

EFFORTS = ("low", "medium", "high", "xhigh", "max")
# `auto` is not offered without the terminal sandbox or the account's roll-out: then edits in the folder still go
# without asking and commands do not (they are refused), which is less than auto gives, never more
ACP = acp.Spec(args=("acp",), modes={"auto": ("auto", "accept-edits")}, login="agy login",
               error_marks=("\u26a0 agent executor error",))


def locate_agy() -> str | None:
    """Where the official installer puts `agy`, for when it is not on PATH (runners.find_bin looks there first, by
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


def _usage(u: dict) -> tuple[int, int, int]:
    def n(key: str) -> int:
        v = u.get(key)
        return v if isinstance(v, int) else 0
    return n("input_tokens"), n("cache_read_tokens"), n("output_tokens")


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
            if isinstance(s.get("usage"), dict):
                steps = [a + b for a, b in zip(steps, _usage(s["usage"]))]
        elif kind == "result" and isinstance(ev.get("result"), dict):
            result = ev["result"]
        elif kind is None and "status" in ev and "conversation_id" in ev:
            result = ev                     # the single-object envelope (--output-format json, e.g. an early error)
    result = result or {}
    out.session_id = result.get("conversation_id") or out.session_id
    usage = result.get("usage")
    fresh, cached, made = _usage(usage) if isinstance(usage, dict) else steps   # killed: what the steps reported
    out.usage = usage_dict(fresh=fresh, cached=cached, out=made)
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
    return out


def antigravity_home() -> Path:
    return Path.home() / ".gemini" / "antigravity-cli"


# Model arguments (#1081, security.allowed_models): `--model <slug>` / `--model=<slug>`; the pages list no short form
MODEL_ARGS = finder(long=("--model",))

ADAPTER = Adapter(
    name="antigravity", vendor="google", support="community", tested_version="1.5.31",
    build=antigravity_invocation, parse=parse_antigravity,
    # antigravity.google/docs/install ("Authenticate", read 2026-12-16): `agy login` signs in through the browser
    # (`--no-browser` prints a URL instead); `agy login --status` is said to exit 0 if signed in, 1 otherwise. Not
    # run here, and the pages do not say what it prints nor since which version it exists (`agy login` itself:
    # 1.5.28 in the changelog). So ccx does not run it by itself yet: an older agy could take it for a plain
    # `agy login` and open a browser, and a non-zero exit would be recorded as "not logged in" and steer routing.
    # login_argv stays None (the login state shows Unknown) until the real-machine check (#613) confirms it.
    # Credentials live in the OS keyring, so there is no login file (login_files=()), and an API key needs
    # modelProvider in settings.json too, so a variable alone proves nothing (login_env=()).
    login_argv=None, login_how=("agy login",),
    home=antigravity_home,
    session_files="not read by ccx yet (experimental adapter, #612)",
    context_file="AGENTS.md", start_hook=None,
    permissions="experimental; --mode plan --sandbox | --mode auto (config [permissions.antigravity]); over ACP every "
                "request the mode leaves open is refused",
    can_lead=False, can_work=True, can_resume=True, builtin_subagents=True, quota_readable=False,
    live_cost=False, turn_hook=False, locate=locate_agy, model_args=MODEL_ARGS,
    command="agy", needs_tier_model=True, account_model=True, over_acp=True,
    used_model=acp.model_of,                # its own flags report none
    model_aliases=(("default", ""),),       # the account's own model: nothing to compare with
    label="Antigravity CLI (agy)",          # cannot lead: no lead_env / session_env; sessions are #612
)
