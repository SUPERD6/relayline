"""Opt-in relay capture and explicit continuation commands."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

from ..config import load_config, relay_enabled
from .. import quota_signals, relay, relay_state as state
from .common import _out


def command(a) -> int:
    if a.relay_cmd == "capture" and a.hook and (os.environ.get("CCX_ROLE") == "subagent"
            or os.environ.get("CCX_DEPTH", "0") not in ("", "0")):
        return 0
    cfg = load_config()
    if a.relay_cmd == "capture" and a.hook and not relay_enabled(cfg):
        return 0  # stale installed hooks are silent when disabled
    relay.require_enabled(cfg)
    if a.relay_cmd == "capture":
        raw = getattr(sys.stdin, "buffer", None)
        event = (json.loads(raw.read().decode("utf-8-sig") if raw is not None else sys.stdin.read())
                 if a.hook else {})
        evidence = quota_signals.identify(event) if a.hook else {"kind": "unknown", "source": "manual"}
        if a.hook and evidence["kind"] not in ("quota", "rate_limit_unconfirmed"):
            return 0
        requested_cwd = Path(event.get("cwd") or a.cwd).resolve()
        git_timeout = 2 if a.hook else a.git_timeout_seconds
        relay.validate_git_timeout(git_timeout)
        no_git_root = no_git_timeout = False
        try:
            cwd = state.root(requested_cwd, timeout=git_timeout)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            if not a.hook and not isinstance(exc, subprocess.TimeoutExpired):
                raise
            no_git_root = True
            no_git_timeout = isinstance(exc, subprocess.TimeoutExpired)
            cwd = requested_cwd  # capture a minimal Unknown snapshot before emitting the notice
        session = str(event.get("session_id") or a.session_id or "Unknown")
        if not a.hook:  # a manual re-capture keeps the unconfirmed-rate-limit guard of the session's latest packet
            evidence = state.inherit_unconfirmed(cwd, session, evidence)
        context_file = state.context_path(cwd, session)
        context = json.loads(context_file.read_text(encoding="utf-8")) if context_file.exists() else {}
        for name in ("goal", "progress", "next_step"):
            if getattr(a, name) is not None:
                context[name] = getattr(a, name)
        if getattr(a, "check", None) is not None:
            context["check"] = relay.make_check(a.check, "capture-flag")
        if not a.hook and session != "Unknown":
            state.atomic_json(context_file, context)
        # A hook's packet and notification are written together under the folder lock; the ignore warning is looked
        # up first (a Git call that must not run inside it). Hooks only put the warning in the notice (nobody reads
        # their stderr, so no "once" marker is used up).
        pre_warning = None if (no_git_root or not a.hook) else state.ignore_warning(cwd, mark=False)
        shown = {}

        def publish(path, packet, until=None):
            notice = state.notice(packet)
            if no_git_root:  # continue/hint look for packets at the Git root, so say where this one is
                notice["packet_path"] = str(path)
                notice.pop("continue_command", None)  # cannot work from here: load_packet looks under the Git root
                zh = packet["quota_signal"].get("kind") == "rate_limit_unconfirmed"  # same language as the base message
                if no_git_timeout:
                    notice["message"] += (f" Git 根目录查询超时，包在 {path}；用 --git-timeout-seconds 重试手动 capture。" if zh else
                                          f" Git root lookup timed out; packet at {path}; retry a manual capture with --git-timeout-seconds.")
                else:
                    notice["message"] += (f" 此目录不是 Git 仓库，包在 {path}；continue 需在 Git 仓库里执行。" if zh else
                                          f" This directory is not a Git repository; packet at {path}; continue must run inside a Git repository.")
            warning = pre_warning if a.hook else (None if no_git_root else state.ignore_warning(cwd, mark=True))
            if warning:
                notice["warning"] = warning
            state.atomic_json(path.with_suffix(".notification.json"), notice, until)
            shown.update(path=path, notice=notice, warning=warning)

        path, packet = state.capture(cwd, a.source, session, evidence, context,
                                     command_timeout=git_timeout, total_timeout=6 if a.hook else 4 * git_timeout,
                                     merge_window=state.MERGE_WINDOW_SECONDS if a.hook else None,
                                     after=publish if a.hook else None)
        if not a.hook:
            publish(path, packet)
        path, notice, warning = shown["path"], shown["notice"], shown["warning"]
        if warning and not a.hook:  # after the durable notice, so a closed stderr cannot lose it
            try:
                print("ccx relay: " + warning, file=sys.stderr)
            except (OSError, UnicodeError):
                pass
        if a.hook:
            # Documented exception to ignored StopFailure output. Durable notice is authoritative.
            print(json.dumps({"terminalSequence": "\a", "relay": notice}, ensure_ascii=True))
        else:
            _out({"path": str(path), **notice})
        return 0
    relay.validate_git_timeout(a.git_timeout_seconds)
    try:
        cwd = state.root(Path(a.cwd).resolve(), timeout=a.git_timeout_seconds)
    except subprocess.TimeoutExpired:
        raise ValueError("Git root lookup timed out; inspect git status and retry with --git-timeout-seconds 60") from None
    out = relay.continue_packet(cwd, a.packet, a.to, a.budget_seconds,
                                a.old_stopped, a.launch, a.force_unconfirmed, a.git_timeout_seconds,
                                a.check, a.check_timeout_seconds, a.use_packet_check)
    _out(out)
    if out.get("verification") in ("fail", "broken", "unconfirmed"):
        return 2        # the user's own check did not pass, or nothing shows that its tests did (only when --check was given)
    return 0 if out["state"] == "prepared" or (out["state"] == "exited" and out["exit_code"] == 0) else 2


def register(sub) -> None:
    hlp = "not recommended (use `ccx run --carry-on` instead): experimental opt-in quota handoff, no transparent takeover"
    ap = sub.add_parser("relay", help=hlp, description=hlp)
    actions = ap.add_subparsers(dest="relay_cmd", required=True)
    capture = actions.add_parser("capture", help="capture workspace metadata; no private transcript is read")
    capture.add_argument("--hook", action="store_true", help="read Claude StopFailure JSON on stdin")
    capture.add_argument("--cwd", default=".")
    capture.add_argument("--source", choices=state.RELAY_TOOLS, default="claude",
                         help="the tool that stopped (the relay hands over between these two; no other tool is supported)")
    capture.add_argument("--session-id", help="save context for this source session's later hook")
    for key in ("goal", "progress", "next-step"):
        capture.add_argument("--" + key)
    capture.add_argument("--check", help="acceptance command ccx runs after the new lead stops (recorded in the packet)")
    cont = actions.add_parser("continue", help="prepare another vendor's new lead; --launch starts it")
    cont.add_argument("packet", help="packet id from capture")
    cont.add_argument("--cwd", default=".")
    cont.add_argument("--to", required=True, choices=state.RELAY_TOOLS,
                      help="the new lead (the relay can start these two; no other tool is supported)")
    cont.add_argument("--budget-seconds", required=True, type=float, help="hard wall-time budget; not a dollar cap")
    cont.add_argument("--old-stopped", action="store_true", help="attest old session and native auto-resume are stopped")
    cont.add_argument("--launch", action="store_true", help="explicitly start supervised codex exec / claude -p")
    cont.add_argument("--force-unconfirmed", action="store_true",
                      help="explicitly allow launch for an unconfirmed rate-limit packet")
    cont.add_argument("--check", help="acceptance command ccx runs in the workspace after the new lead stops; "
                      "overrides the packet's own (default: none, verification stays not-run)")
    cont.add_argument("--use-packet-check", action="store_true",
                      help="also run the check stored in the packet (it sits in the workspace, so only on your say-so)")
    cont.add_argument("--check-timeout-seconds", type=float, default=900, help="timeout of --check (default 900)")
    for parser in (capture, cont):
        parser.add_argument("--git-timeout-seconds", type=float, default=30,
                            help="per-Git-command timeout for manual capture/continue (default 30); hooks keep 2 seconds")
    for parser in (ap, capture, cont):
        parser.set_defaults(fn=command)
