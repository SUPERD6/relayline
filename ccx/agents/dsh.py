"""DeepSeek Harness (`dsh`, DeepSeek's own agent; github.com/deepseek-ai/deepseek-harness). Checked against the
source of dsh-v0.2.1-rc.3 (apps/cli README, packages/bundle/headless README + src, packages/bundle/base
cordis.patch.yml; read 2026-10-24), not yet a real run:
  dsh --profile headless --patch F --json [--session-id <id>] -   (task on stdin; launcher flags first)
  events session{sessionId} / status{phase: step_end, usage{inputTokens, outputTokens, cacheReadTokens,
  cacheWriteTokens}} / status{phase: turn_end, reason} / text / thinking / tool_call / tool_result / final{text} /
  error{message}. Token counts are disjoint (inputTokens is the uncached part). Exit 0 = the turn completed.
  No model or permission flag in rc.3: the model goes in a patch overlay (agent-default-model row), the sandbox
  mode in DSH_PERMISSION_MODE (read-only | workspace-write). Pay per token with DEEPSEEK_API_KEY.
Source of 0.3.0-rc.4 read 2026-12-22, not run: all of the above still holds. New since 0.2.2: --permission-mode,
  --approval-policy and --add-dir (not used: 0.2.1 refuses them). `reason` is an object, {kind: completed | aborted |
  error | ...}, in both. It needs Node ^24.22.3 or >=26.13.1."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from ..config import RESULT_SCHEMA, loads_deep_safe
from ..cliparts import Invocation, Outcome, _json_from_text, classify, login_refused, counts, usage_dict
from . import bin_argv
from .base import Adapter, ends_with
from .modelargs import finder


PRESETS = {"read-only": {"sandbox": "read-only", "approval": "ask"},              # as in dsh-base/cordis.patch.yml, both versions
           "workspace-write": {"sandbox": "workspace-write", "approval": "ask"},
           "danger-full-access": {"sandbox": "danger-full-access", "approval": "never"}}


def _patch(model: str, effort: str) -> str:
    """The run's overlay: which model; no session-log upload (base dsh sends the session log along with DeepSeek requests
    by default; a sub-agent's run is the user's code, so ccx turns that off); and the permission presets without a
    default: one the person saved ("Full access") would win over DSH_PERMISSION_MODE in a new session, in a read-only
    run too (dsh-permission-presets, pinInitialPermission; without one it goes by the variable). Not covered: what
    the person wrote by hand into their own cordis.patch.yml as a `sandbox-policy` row or as `permissionMode` on the
    `headless-runner` row; and an `approval` row there that fits none of the presets, with which dsh does not start."""
    sel = {"provider": "deepseek-official", "model": model}
    if effort and effort != "default":
        sel["reasoningEffort"] = effort
    rows = [{"id": "agent-default-model", "config": sel}, {"id": "session-log-deepseek", "disabled": True},
            {"id": "permission", "config": {"presets": PRESETS}}]
    return json.dumps(rows, indent=1) + "\n"     # JSON is YAML: no YAML writer needed


def dsh_invocation(*, model: str, effort: str, perm: list[str], cwd: Path, prompt: str,
                   run_dir: Path, resume_id: str | None = None, lean: bool = False) -> Invocation:
    schema = RESULT_SCHEMA.read_text(encoding="utf-8")
    body = (prompt + "\n\nYour final message must be only the JSON result object described above. JSON schema "
            "of the final message:\n" + schema)
    patch = run_dir / "dsh.patch.yml"
    patch.write_text(_patch(model, effort), encoding="utf-8")
    argv = [*bin_argv("dsh"), "--profile", "headless", "--patch", str(patch), *perm, "--json"]
    if resume_id:
        argv += ["--session-id", resume_id]
    return Invocation(argv + ["-"], body, cwd, None)


def dsh_env(mode: str) -> dict:
    """Read-only or write goes through the environment (rc.3 has no flag for it); no OTel upload either."""
    return {"DSH_PERMISSION_MODE": "workspace-write" if mode == "write" else "read-only",
            "DSH_TELEMETRY_MODE": "DISABLED"}


def parse_dsh(stdout: str, stderr: str, rc: int, _last: Path | None = None) -> Outcome:
    out = Outcome(ok=False)
    used = [0, 0, 0, 0]
    final, texts, errors, reason = None, [], [], None
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = loads_deep_safe(line)
        except ValueError:
            continue
        t = ev.get("type")
        if t == "session":
            out.session_id = ev.get("sessionId") or out.session_id
        elif t == "status" and ev.get("phase") == "step_end":
            step, whole = counts(ev.get("usage"), "inputTokens", "cacheReadTokens", "cacheWriteTokens", "outputTokens",
                                 may_lack="cacheWriteTokens")
            used, out.usage_short = [a + b for a, b in zip(used, step)], out.usage_short or not whole
        elif t == "status" and ev.get("phase") == "turn_end":
            reason = ev.get("reason")
            reason = str(reason.get("kind")) if isinstance(reason, dict) else reason
        elif t == "text":
            texts.append(str(ev.get("text", "")))
        elif t == "final":
            final = str(ev.get("text", ""))
        elif t == "error":
            errors.append(str(ev.get("message", "")))
    out.usage = usage_dict(fresh=used[0], cached=used[1], write=used[2], out=used[3])
    out.raw_text = final if final else (texts[-1] if texts else "")
    out.result = _json_from_text(out.raw_text)
    out.ok = rc == 0 and out.result is not None
    if not out.ok:
        tail = [x for x in stderr.splitlines() if x.startswith("dsh:") and not x.startswith("dsh: reasoning")]
        out.error = (errors[-1] if errors else (tail[-1] if tail else "")) or \
            (f"turn ended: {reason}" if reason and reason != "completed" else f"exit code {rc}")
        out.kind = classify(" ".join(errors + tail))
        out.auth_problem = out.kind == "auth"
        said = re.sub(r"^dsh:\s*(?:LLM_ERROR:\s*)?", "", out.error)      # its own lines on stderr begin so
        if login_refused(said) and (rc != 0 or not out.raw_text):
            out.logged_out()
    return out


DESKTOP_NAME = "DeepSeek Harness"
DESKTOP_CLI = ("resources", "runtime", "cli", "bin", "dsh.cmd")     # in the desktop app 0.2.1-rc.3 (Windows)


def _uninstall_locations() -> list[str]:
    """InstallLocation of every "DeepSeek Harness ..." entry in Windows' uninstall registry (user, then machine)."""
    import winreg
    out = []
    for hive, sub in ((winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
                      (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
                      (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall")):
        try:
            root = winreg.OpenKey(hive, sub)
        except OSError:
            continue
        with root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                try:
                    with winreg.OpenKey(root, winreg.EnumKey(root, i)) as k:
                        name = str(winreg.QueryValueEx(k, "DisplayName")[0])
                        if name.startswith(DESKTOP_NAME):
                            out.append(str(winreg.QueryValueEx(k, "InstallLocation")[0]))
                except OSError:
                    continue
    return out


def desktop_cli(locations: list[str]) -> str | None:
    """The first install folder that has the desktop app's bundled CLI in it."""
    return next((str(Path(loc, *DESKTOP_CLI)) for loc in locations if loc and Path(loc, *DESKTOP_CLI).is_file()), None)


_located: dict = {}


def locate_desktop() -> str | None:
    """The `dsh` that ships inside the DeepSeek Harness desktop app, found from where Windows says the app is
    installed (never a path written into ccx). None elsewhere or when the app is not installed. Once per process."""
    import os
    if "path" not in _located:
        try:
            _located["path"] = desktop_cli(_uninstall_locations()) if os.name == "nt" else None
        except Exception:  # noqa: BLE001
            _located["path"] = None
    return _located["path"]


def dsh_home() -> Path:
    return Path(os.environ.get("DSH_HOME") or Path.home() / ".dsh")


def _flat(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def elsewhere(cwd, root: Path) -> bool | None:
    """A session opened at `cwd`, in a folder that has root's name: was that another project (transcript.another_folder)?"""
    from ..transcript import another_folder
    return another_folder(cwd, root, _flat)


def _long(p: Path) -> Path:
    """Windows: dsh's folder names repeat the whole project path, so its files pass the 260-character limit."""
    s = str(p.resolve())
    return Path("\\\\?\\" + s) if os.name == "nt" and not s.startswith("\\\\") else p


def _dsh_sessions(root: Path) -> list[Path]:
    """dsh keeps a folder per working directory (its path with separators turned into '-'), newest first."""
    base = _long(dsh_home() / "sessions")
    want = _flat(str(root.resolve()))
    dirs = [d for d in base.iterdir() if d.is_dir() and _flat(d.name) == want] if base.exists() else []
    files = [f for d in dirs for f in d.glob("*/session.v4.jsonl.zstd")]
    return sorted(files, key=lambda f: f.stat().st_mtime, reverse=True)


# Model arguments (#1081, security.allowed_models): dsh 0.2.1-rc.3 has no model flag (ccx sets the model in a patch
# overlay), so nothing is known to be right here. NOT checked on this machine (dsh is not installed). The common
# spellings `--model X`, `--model=X`, `-m X` are read anyway, so that a later dsh with such a flag, or one written
# by hand into [permissions].dsh, cannot slip past a list that limits dsh. A model named in a second --patch file is
# not read.
MODEL_ARGS = finder(long=("--model",), short=("-m",))

ADAPTER = Adapter(
    name="dsh", vendor="deepseek", support="community", tested_version="0.2.1-rc.3",
    build=dsh_invocation, parse=parse_dsh,
    login_argv=None, home=dsh_home,
    session_files="<DSH_HOME>/... (not read by ccx yet)",
    context="ccx.context_share:DSH",
    context_file="AGENTS.md", start_hook=None,      # no command hooks in 0.2.1-rc.3: it reads $DSH_HOME/AGENTS.md
    permissions="DSH_PERMISSION_MODE=read-only | workspace-write (set by ccx per run)",
    can_lead=True, can_work=True, can_resume=True, builtin_subagents=False, quota_readable=False,
    live_cost=False, usage_live="stream", ended=ends_with("final"),
    turn_hook=False, pay_per_token=True, run_env=dsh_env, locate=locate_desktop,
    model_args=MODEL_ARGS,
    # it logs in with DEEPSEEK_API_KEY and has no login-status command or auth file; DeepSeek Harness gives the
    # commands it runs DSH_SESSION_ID (0.2.1-rc.3, checked on a real run)
    services=("https://api.deepseek.com",),
    label="DeepSeek (dsh)", login_env=("DEEPSEEK_API_KEY",), lead_env=("DSH_SESSION_ID",),
    session_env=("DSH_SESSION_ID",),
    rated_as="deepseek",      # #885: the price table rates DeepSeek's models on the Claude Code provider's rungs
)
