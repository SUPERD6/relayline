"""Driving an agent CLI over ACP (Agent Client Protocol) instead of its own headless flags: one way for every CLI that
speaks it. An adapter names its CLI's ACP start in a `Spec` and calls `invocation` / `parse`; the conversation itself is
ccx/agents/acp_client.py, a separate small program, so runners.execute starts, times and stops it like any other CLI.

Replaceable on purpose: this file and acp_client.py are the only ones that know the protocol. Nothing above ccx/agents
may depend on it; what an adapter hands up is the same Invocation and Outcome either way, and
tests/test_adapter_contract.py asks the same questions of both ways.

Which agents go this way: [acp] agents in tiers.toml. Taking a name out puts it back on its own flags."""
from __future__ import annotations

import glob
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from ..config import RESULT_SCHEMA, load_config, loads_deep_safe
from ..cliparts import Invocation, Outcome, _json_from_text, classify, login_refused, usage_dict
from ..modules import PERMISSIONS, PROJECT, split_mode

CLIENT = Path(__file__).with_name("acp_client.py")
ACCOUNT_MODEL = "default"            # the "model" of a run that leaves the choice to the account (agents.account_model)
from . import bin_argv


@dataclass(frozen=True)
class Spec:
    args: tuple = ("acp",)           # what starts the CLI's ACP server; PERMISSIONS in it = where `rest` goes
    modes: dict = field(default_factory=dict)   # a mode of [permissions] -> the ACP modes to try, in order
    login: str = ""                  # how a person signs in, for the "not signed in" message
    usage_log: dict | None = None    # where the CLI writes down what it used, when it does not say it (acp_client.UsageLog)
    settings: dict = field(default_factory=dict)     # session settings that must stand so before the task is sent
    error_marks: tuple = ()          # how a last message starts that is the CLI's own error and not an answer
    module: bool = False             # only declared modules may supply a plain answer on a clean exit


def checked(names) -> list[str]:
    """The value of [acp] agents, or ValueError: a name that would change nothing is not kept quiet about."""
    from . import all_adapters
    able = [a.name for a in all_adapters() if a.over_acp]
    if not isinstance(names, list) or any(n not in able for n in names):
        raise ValueError(f"[acp] agents must be a list of agents ccx can drive over ACP ({', '.join(able)}) or empty, "
                         f"not {names!r}")
    return names


def enabled(agent: str, cfg: dict | None = None) -> bool:
    return agent in checked(((cfg if cfg is not None else load_config()).get("acp") or {}).get("agents", []))


def invocation(agent: str, spec: Spec, *, model: str, effort: str, perm: list[str], cwd: Path, prompt: str,
               run_dir: Path, resume_id: str | None = None) -> Invocation:
    """`perm` is the same [permissions.<agent>] list the CLI's own flags use: `--mode X` becomes the session's mode,
    everything else (e.g. --sandbox) goes to the server's command line."""
    from . import get
    mode, rest = split_mode(perm)
    rest = [w.replace(PROJECT, glob.escape(Path(cwd).resolve().as_posix())) for w in rest]
    argv = [sys.executable, "-I", str(CLIENT)]
    if spec.module:
        argv += ["--module", agent]
    if resume_id:
        argv += ["--session", resume_id]
    if model and model != ACCOUNT_MODEL:
        argv += ["--model", model]
    if effort and effort != "default":
        argv += ["--effort", effort]
    for m in spec.modes.get(mode, (mode,)) if mode else ():
        argv += ["--mode", m]
    for name, value in spec.settings.items():
        argv += ["--setting", f"{name}={value}"]
    if get(agent).ask_quota:
        argv += ["--quota", agent]
    if spec.usage_log:
        argv += ["--usage-log", json.dumps(spec.usage_log)]
    start = spec.args if PERMISSIONS in spec.args else (*spec.args, PERMISSIONS)
    at = start.index(PERMISSIONS)
    argv += ["--", *bin_argv(agent), *start[:at], *rest, *start[at + 1:]]
    body = prompt + "\n\nYour final message must be only the JSON result object. JSON schema:\n" \
        + RESULT_SCHEMA.read_text(encoding="utf-8")
    return Invocation(argv, body, cwd, None, spill_dir=run_dir)


def is_acp(stdout: str) -> bool:
    return stdout.lstrip().startswith('{"type": "acp.')


def events(stdout: str):
    for line in stdout.splitlines():
        if line.startswith('{"type": "acp.'):
            try:
                yield loads_deep_safe(line)
            except ValueError:
                continue


def model_of(stdout: str) -> str | None:
    """The model the session said it used (ccx/actual_model.py)."""
    found = [e["model"] for e in events(stdout) if isinstance(e.get("model"), str)]
    return found[-1] if found else None


def _module_report(result: dict) -> bool:
    """A status and an answer, and nothing of a wrong type. What is missing or added does not make the answer useless."""
    strings = ("summary", "verification", "next_step")
    lists = ("files_changed", "commands_run", "open_questions")
    return (result.get("status") in ("done", "partial", "blocked", "failed")
            and "summary" in result and all(isinstance(result.get(k, ""), str) for k in strings)
            and all(isinstance(v := result.get(k, []), list) and all(isinstance(x, str) for x in v) for k in lists))


def _plain_answer(answer: str) -> bool:
    """Leave damaged structured reports and possible CLI diagnostics on the error path."""
    s = answer.strip()
    # A merged summary starts with the requested [id] line. Other leading brackets may be a JSON array.
    if s.startswith("[") and not re.match(
            r"\[(?! *\])[\w.#/ :-]{1,80}\][ \t]+(?:done|partial|failed)(?::[ \t]*\S|[ \t]*\r?$)", s, re.M):
        return False
    return bool(s and not s.startswith(('"', "```")) and "{" not in s and "}" not in s
                and s not in ("null", "true", "false") and classify(s) == "error" and not login_refused(s)
                and not re.search(r"(?im)^(?:[\w.]*(?:error|exception)|fatal|panic|traceback|failed|timeout|timed out)\b", s))


def parse(spec: Spec, stdout: str, stderr: str, rc: int) -> Outcome:
    out, end, text, usage, asked, worked = Outcome(ok=False), None, [], {}, False, False
    refused: list[dict] = []
    refused_login = False
    for e in events(stdout):
        kind = e["type"]
        out.session_id = e.get("session_id") or out.session_id
        if kind == "acp.text":
            text.append(e.get("text") or "")
        elif kind == "acp.denied":
            refused.append(e)
        elif kind == "acp.session":            # the last thing before the task is sent
            asked = True
        elif kind == "acp.tool":
            worked = True
        elif kind == "acp.usage":
            usage = e
        elif kind == "acp.result":
            end, usage = e, e.get("usage") or usage
    out.usage = usage_dict(fresh=usage.get("input", 0), write=usage.get("cache_write", 0),
                           cached=usage.get("cached", 0), out=usage.get("output", 0))
    if asked and not any(out.usage.values()):
        out.usage = {}                    # it had the task and never said: not known, which is not nothing spent
        out.usage_unsaid = worked         # also when its quota or its login runs out then (learn.cost_unknown takes that for 0)
    out.permission_denials = len(refused)
    if end is None:
        # killed, or gone without a word: never a result, whatever its last text looked like
        tail = stderr.strip()[-600:]
        out.raw_text = "".join(text)
        out.error, out.kind = f"the run ended before it was finished (exit code {rc})" + (f": {tail}" if tail else ""), "error"
        return out
    answer = end.get("text") or ""
    out.raw_text = answer or "".join(text)
    stop, error = end.get("stop_reason"), end.get("error")
    # a model error (quota, key) arrives as the last message of a turn that "ended" normally; it may hold JSON of its own
    failed = answer.lstrip().startswith(spec.error_marks) if spec.error_marks else False
    if not error and not failed:
        out.result = _json_from_text(answer)
        if spec.module and rc == 0 and stop == "end_turn":
            if out.result is not None:           # null says what a missing field says
                out.result = {k: v for k, v in out.result.items() if v is not None}
            if out.result is not None and not _module_report(out.result):
                out.result, out.kind, out.error = None, "error", "the last message is a JSON object without a usable status and summary, or with a field of the wrong type"
                return out
            if (out.result is None and not refused and not end.get("denied") and not end.get("kind")
                    and _plain_answer(answer)):
                # partial lets the normal check and retry path run, but cannot certify a REVIEW: pass.
                out.plain_reply = True
                out.result = {"status": "partial", "summary": answer, "files_changed": [], "commands_run": [],
                              "verification": "not-run (unverified plain reply: expected a JSON result object)",
                              "open_questions": [], "next_step": ""}
    out.ok = rc == 0 and stop == "end_turn" and out.result is not None
    if out.ok:
        return out
    out.kind = "error"
    if error:
        out.error, out.kind, out.retry_after = error, end.get("kind") or "error", end.get("resets_at")
        refused_login = out.kind == "auth"          # the protocol's own code for it
        if out.kind == "rpc":
            out.kind = classify(error)
        elif out.kind == "gone":
            said = stderr.strip()[-600:]
            out.kind = "auth" if "authentication required" in said.lower() else classify(said)
            refused_login = not out.session_id and any(map(login_refused, said.splitlines()))
            out.error += f": {said}" if said else ""
            if not out.session_id:
                out.error += " (is this version too old for ACP? docs/acp.md)"
        elif stderr.strip():
            out.error += ": " + stderr.strip()[-600:]
    elif failed:
        out.error, out.kind = answer.strip()[:600], classify(answer)
    elif stop != "end_turn" and not (stop == "cancelled" and refused and out.result is None):
        out.error = f"the agent stopped early: {stop}"
    elif refused and out.result is None:
        what = "; ".join(dict.fromkeys(f"{r.get('tool')} ({r.get('title')})" for r in refused))
        out.error = f"no result: ended after a request ccx did not allow: {what}"[:600]
    elif out.result is None:
        out.error = ("the last message is not the JSON result: " + answer.strip()[-500:]) if answer.strip() else \
            "no result: the agent ended its turn without a final message"
    else:
        out.error = f"exit code {rc}"
    if out.kind == "auth" and spec.login:
        out.error += f" (sign in with `{spec.login}`)"
    out.auth_problem = out.kind == "auth"
    if refused_login:
        out.logged_out()
    return out
