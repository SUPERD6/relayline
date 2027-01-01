"""Gemini CLI (Google). checked against the bundled source of Gemini CLI 0.65.0 (packages/cli
nonInteractiveCli), not yet a logged-in run:
  gemini -p P -o stream-json -m M --approval-mode plan|auto_edit --skip-trust --session-id <uuid> | --resume <uuid>
  (prompt on stdin, -p appended); events init{session_id} / message{role,content,delta} / result{status,
  stats{input_tokens,cached,output_tokens}} / error. No schema flag, no effort flag."""
from __future__ import annotations

from pathlib import Path

from ..config import RESULT_SCHEMA, loads_deep_safe
from ..cliparts import Invocation, Outcome, _json_from_text, classify, login_refused, counts, usage_dict
from . import bin_argv
from .base import Adapter
from .modelargs import finder

GEMINI_P = "Do the task given above. Your final message must be only the JSON result object described there."


def gemini_invocation(*, model: str, effort: str, perm: list[str], cwd: Path, prompt: str,
                      run_dir: Path, resume_id: str | None = None, lean: bool = False) -> Invocation:
    import uuid
    schema = RESULT_SCHEMA.read_text(encoding="utf-8")
    body = prompt + "\n\nJSON schema of the final message:\n" + schema
    argv = [*bin_argv("gemini"), "-p", GEMINI_P, "-o", "stream-json", "-m", model, "--skip-trust", *perm]
    if resume_id:
        argv += ["--resume", resume_id]
    else:
        argv += ["--session-id", str(uuid.uuid4())]   # known before start: resumable even if it dies at once
    return Invocation(argv, body, cwd, None)


def parse_gemini(stdout: str, stderr: str, rc: int, _last: Path | None = None) -> Outcome:
    out = Outcome(ok=False)
    text, errors, status, stats = [], [], None, {}
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = loads_deep_safe(line)
        except ValueError:
            continue
        t = ev.get("type")
        if t == "init":
            out.session_id = ev.get("session_id") or out.session_id
        elif t == "message" and ev.get("role") == "assistant":
            text.append(str(ev.get("content", "")))
        elif t == "error":
            errors.append(str(ev.get("message", "")))
        elif t == "result":
            status, stats = ev.get("status"), ev.get("stats") or {}
            if ev.get("error"):
                errors.append(str(ev["error"].get("message", "") if isinstance(ev["error"], dict) else ev["error"]))
    (prompt_tok, cached, made, _), whole = counts(stats, "input_tokens", "cached", "output_tokens", "input")
    out.usage, out.usage_short = usage_dict(fresh=max(0, prompt_tok - cached), cached=cached, out=made), not whole
    out.raw_text = "".join(text)
    out.result = _json_from_text(out.raw_text)
    out.ok = rc == 0 and status != "error" and out.result is not None
    if not out.ok:
        out.error = (errors[-1] if errors else stderr.strip()[-800:]) or f"exit code {rc}"
        out.kind = classify(" ".join(errors) + " " + stderr)
        out.auth_problem = out.kind == "auth"
        if errors and login_refused(errors[-1]) and (rc != 0 or not out.raw_text):
            out.logged_out()
    return out


def gemini_home() -> Path:
    return Path.home() / ".gemini"


# Model arguments (#1081, security.allowed_models): `-m <model>` / `--model <model>` (also -mX, --model=X). NOT
# checked on this machine (gemini is not installed): the spelling is the one this adapter already passes, from the
# Gemini CLI 0.65.0 source read earlier.
MODEL_ARGS = finder(long=("--model",), short=("-m",))

ADAPTER = Adapter(
    name="gemini", vendor="google", support="community", tested_version="0.65.0",
    build=gemini_invocation, parse=parse_gemini,
    login_argv=None, home=gemini_home,
    session_files="not read by ccx yet",
    context_file="GEMINI.md", start_hook=None,
    permissions="--approval-mode plan | auto_edit (config [permissions.gemini])",
    can_lead=False, can_work=True, can_resume=True, builtin_subagents=False, quota_readable=False,
    live_cost=False, turn_hook=False, model_args=MODEL_ARGS,
    # its OAuth sign-in leaves oauth_creds.json in ~/.gemini (presence only); whether GEMINI_API_KEY counts as a
    # login waits for the login-variables change (#1199 PR 5). Whether it sets a variable for the commands it runs
    # was not checked: it cannot lead, so lead_env stays empty.
    # from its documentation (hooks and mcpServers in the workspace settings, extensions; folder trust is off by
    # default), not run: asked about like Antigravity's
    repo_files=(".gemini/settings.json", ".gemini/extensions"),
    services=("https://cloudcode-pa.googleapis.com",),
    label="Gemini CLI", login_files=("oauth_creds.json",), login_how=("gemini", "sign in"),
    install_how=("npm install -g @google/gemini-cli", "npm install -g @google/gemini-cli",
                 "https://github.com/google-gemini/gemini-cli"),  # its README, read 2026-12-31
)
