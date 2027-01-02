"""Claude Code (Anthropic). checked against Claude Code 2.1.309 --help (2026-10-22/23):
  claude -p --output-format stream-json --verbose --model M --effort E --json-schema S --resume <id>;
  the first event (system/init) has session_id, the final type=result event has usage, total_cost_usd,
  structured_output."""
from __future__ import annotations

import base64
import json
import os
import re
from pathlib import Path

from ..config import RESULT_SCHEMA, claude_home
from ..logfile import log_lines
from ..cliparts import AUTH_HINTS, Invocation, Outcome, _json_from_text, classify, login_refused, match_hint, counts, usage_dict
from . import bin_argv
from .base import Adapter
from .modelargs import finder

def claude_schema() -> dict:
    """The result schema with only status and summary required. Claude Code rejects a structured output that misses a
    required key and the model sends it again: in rounds 4-5, 10 of 181 Claude runs re-sent it 51 times in all, mostly
    for `open_questions` (haiku dropped it four times running). ccx reads the other keys with defaults; Codex keeps the
    strict schema, which its --output-schema needs."""
    s = json.loads(RESULT_SCHEMA.read_text(encoding="utf-8"))
    s["required"] = [k for k in s.get("required", []) if k in ("status", "summary")]
    return s


def extra_settings() -> dict:
    """Opt-in settings every Claude sub-agent gets on top of ccx's own: CCX_CLAUDE_SETTINGS names a JSON file (or
    is a JSON object). An evaluation uses it to switch off hooks and auto-memory and to deny reads of the person's
    real homes; unset (the default) it adds nothing. A file that cannot be read is an error, not a silent no-op:
    the caller asked for isolation and must not get a run without it."""
    raw = os.environ.get("CCX_CLAUDE_SETTINGS", "").strip()
    if not raw:
        return {}
    text = raw if raw.startswith("{") else Path(raw).expanduser().read_text(encoding="utf-8")
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("CCX_CLAUDE_SETTINGS must hold a JSON object")
    return data


# [subagent] clean: no user settings layer (~/.claude/settings.json, its hooks, `language`, `env`)
CLEAN_SETTING_SOURCES = "project,local"
ALL_SETTING_SOURCES = "user,project,local"
# #719: the layers a task repo supplies. Measured with claude 2.1.316 -p (Windows, 2026-11-30): a never-trusted repo's
# .claude/settings.json hooks (SessionStart, PreToolUse) and `env` (BASH_ENV) ran, and an untracked
# .claude/settings.local.json `permissions.allow` rule applied; `--setting-sources user` stopped all three
REPO_SETTING_SOURCES = ("project", "local")


def without_repo_sources(sources: str) -> str:
    """The --setting-sources value with the repo's own layers taken out ("" = load no settings file at all; claude
    2.1.316 accepts it and still applies --settings)."""
    return ",".join(s.strip() for s in (sources or ALL_SETTING_SOURCES).split(",")
                    if s.strip() and s.strip() not in REPO_SETTING_SOURCES)


def passed_setting_sources(argv: list[str]) -> str | None:
    """The --setting-sources value argv already passes (`--setting-sources X` or `--setting-sources=X`), else None."""
    for i, a in enumerate(argv):
        if a == "--setting-sources":
            return argv[i + 1] if i + 1 < len(argv) else ""
        if a.startswith("--setting-sources="):
            return a.split("=", 1)[1]
    return None


# A command line ends at 32767 characters on Windows (CreateProcess; Python raises `[WinError 206]`). A unit that
# denies hundreds of folders makes the --settings JSON longer than that (#585, round-2 eval B: 39 of 39 starts failed).
# Past this size the JSON goes to a file in the run's folder and `--settings` gets its path (claude 2.1.316 --help:
# "--settings <file-or-json>  Path to a settings JSON file or a JSON string").
SETTINGS_INLINE_MAX = 6000
SETTINGS_FILE_NAME = "claude-settings.json"


def _fits_shim_line(argv: list[str], i: int, encoded: str) -> bool:
    """False when `encoded` at argv[i] would push a command line that goes through a .cmd shim past cmd.exe's limit
    (about 8100 characters, #728); the settings then go to a file. Always True when claude is started directly."""
    from ..semantic_cli import CMD_LINE_MAX, cmd_line_len, through_shim
    if not through_shim(argv):
        return True
    return cmd_line_len([*argv[:i], encoded, *argv[i + 1:]]) <= CMD_LINE_MAX


def put_settings(inv: Invocation, data: dict) -> None:
    """Set the value after `--settings` in inv.argv: inline JSON when short (or there is nowhere to write a file),
    else the path of a file written next to the run's other files."""
    i = inv.argv.index("--settings") + 1
    encoded = json.dumps(data)
    if len(encoded) <= SETTINGS_INLINE_MAX and _fits_shim_line(inv.argv, i, encoded) or inv.spill_dir is None:
        inv.argv[i], inv.settings_file = encoded, None
        if inv.spill_dir is not None:
            (inv.spill_dir / SETTINGS_FILE_NAME).unlink(missing_ok=True)      # an earlier attempt's, now unused
        return
    inv.spill_dir.mkdir(parents=True, exist_ok=True)
    path = (inv.spill_dir / SETTINGS_FILE_NAME).resolve()     # absolute: claude runs in another folder (cwd)
    # Inline JSON could not be changed once claude had started; a file can. The sub-agent must not read or rewrite
    # its own deny list (#588 review): the file denies itself, in the forms Claude Code matches.
    s = str(path).replace("\\", "/")
    pat = ("//" + s[0].lower() + s[2:]) if s[1:3] == ":/" else s
    own = [f"Read({pat})", f"Edit({pat})", f"Write({pat})", f"Bash(*{SETTINGS_FILE_NAME}*)"]
    perms = data.setdefault("permissions", {})
    perms["deny"] = list(dict.fromkeys([*(perms.get("deny") or []), *own]))
    encoded = json.dumps(data)
    path.write_text(encoded, encoding="utf-8", newline="")
    inv.argv[i], inv.settings_file = str(path), path


def claude_invocation(*, model: str, effort: str, perm: list[str], cwd: Path, prompt: str,
                      run_dir: Path, resume_id: str | None = None, lean: bool = False,
                      cache_ttl: str | None = None, clean: bool = False, read_guard: bool = False,
                      read_guard_allow: tuple[str, ...] = (), read_guard_seen: Path | None = None,
                      repo_settings: bool = True, stay_in: tuple[Path, ...] | None = None, more_hooks: dict | None = None) -> Invocation:
    """more_hooks: a `hooks` block to add to the settings (ccx/mainguard.py).
    stay_in: [claude_subagent] stay_in_folder is on (ccx/stayin.py); the folders that count as inside besides cwd.
    cache_ttl: "5m" or "1h" sets Claude Code's `promptCacheTtl` for this run's main conversation (only ccx's
    one-shot reviewer, when `[review] cache_ttl` is set; None = Claude Code's own choice). Checked 2026-10-26 against
    code.claude.com/docs/en/prompt-caching ("Choose the TTL yourself": `promptCacheTtl` takes 5m or 1h, applies to
    -p runs, needs Claude Code v2.1.242+; local version 2.1.309)."""
    schema = json.dumps(claude_schema())
    # stream-json (+ --verbose, required with -p): the session id arrives in the first event, so a crash
    # mid-run still leaves a resumable session on record
    argv = [*bin_argv("claude"), "-p", "--output-format", "stream-json", "--verbose", "--model", model,
            "--effort", effort, "--json-schema", schema, *perm]
    if lean and "--strict-mcp-config" not in argv:
        argv += ["--strict-mcp-config"]
    # opt-in (an evaluation's clean room): no skills or slash commands and no MCP servers, whatever the effort
    no_skills = os.environ.get("CCX_CLAUDE_NO_SKILLS") == "1"
    # clean ([subagent] clean = true, experimental, off until measured): no skills or slash commands for a normal run
    # too; MCP stays as the run asked (--mcp / [claude_subagent] mcp, claude_slim_flags decides --strict-mcp-config)
    if (lean or no_skills or clean) and "--disable-slash-commands" not in argv:
        argv += ["--disable-slash-commands"]
    if no_skills and "--strict-mcp-config" not in argv:
        argv += ["--strict-mcp-config"]
    sources = CLEAN_SETTING_SOURCES if clean else os.environ.get("CCX_CLAUDE_SETTING_SOURCES", "").strip()
    own_sources = passed_setting_sources(argv) is not None
    if not repo_settings and not own_sources:
        # read mode (#719): no .claude/settings.json / settings.local.json from the task repo (hooks, env, allow
        # rules); the user layer stays unless clean / CCX_CLAUDE_SETTING_SOURCES left it out. The repo's CLAUDE.md
        # is not loaded either (measured): the sub-agent can still Read it. The value may be "" (clean + read): it
        # goes as its own argv item, never through a shell, on every start path (subprocess list argv); claude
        # 2.1.316 accepted it in the live check (no repo hook ran)
        argv += ["--setting-sources", without_repo_sources(sources)]
    elif sources and not own_sources:
        # opt-in (an evaluation's clean room): which settings layers load, e.g. "project,local" leaves out the
        # user's ~/.claude/settings.json and its hooks (claude 2.1.309 --help: --setting-sources user,project,local)
        argv += ["--setting-sources", sources]
    for folder in stay_in or ():
        argv += ["--add-dir", str(folder)]
    if "--settings" not in argv:
        # ultracode (standing dynamic workflows) is session-scoped, set by the desktop app or --settings; a
        # sub-run must not inherit it or opt in through the keyword in a brief (checked against 2.1.309)
        settings = {**extra_settings(), "ultracode": False, "workflowKeywordTriggerEnabled": False}
        if cache_ttl in ("5m", "1h"):
            settings["promptCacheTtl"] = cache_ttl
        if stay_in is not None:
            own = settings.get("permissions")
            settings["permissions"] = {**(own if isinstance(own, dict) else {}), "blockWritesOutsideWorkingDirectories": True}
        if read_guard:
            # read mode (#706): a PreToolUse hook checks each Bash command on its parsed arguments (ccx/readguard.py)
            # --settings sits above project and local settings, so a repo's `disableAllHooks: true` cannot switch
            # the guard off; managed settings still can (Claude Code settings docs, "Settings precedence")
            from ..readguard import hook_settings
            more_hooks = hook_settings(read_guard_allow, read_guard_seen)
        if more_hooks:
            hooks = dict(settings.get("hooks") or {})
            for event, entries in more_hooks.items():
                hooks[event] = [*(hooks.get(event) or []), *entries]
            settings["hooks"] = hooks
        if read_guard:
            settings["disableAllHooks"] = False
        argv += ["--settings", ""]
        spill = settings
    else:
        spill = None
    if resume_id:
        argv += ["--resume", resume_id]
    inv = Invocation(argv, prompt, cwd, None, spill_dir=run_dir)
    if spill is not None:
        put_settings(inv, spill)
    return inv


def add_pictures(inv: Invocation) -> None:
    """The task as one stream-json message, with the pictures in it: `-p` has no option for them. Seen with Claude Code 2.1.358
    and a stand-in for its service (2026-12-31), also with --resume and --json-schema."""
    kinds = {".jpg": "jpeg"}
    content = [{"type": "text", "text": inv.stdin}]
    for f in inv.pictures:
        content.append({"type": "image", "source": {"type": "base64", "media_type": f"image/{kinds.get(f.suffix, f.suffix[1:])}",
                                                    "data": base64.b64encode(f.read_bytes()).decode("ascii")}})
    inv.argv += ["--input-format", "stream-json"]
    inv.stdin = json.dumps({"type": "user", "message": {"role": "user", "content": content}}) + "\n"


def claude_ended(stdout: str) -> bool:
    """Its `result` came, no turn after it (a background command that ends starts one) and no sub-agent of its own still
    at work. Lines that only report (a task's notice, a rate limit) may follow."""
    for line in reversed(log_lines(stdout)):
        try:
            ev = json.loads(line)
        except (ValueError, RecursionError):
            continue
        kind = ev.get("type") if isinstance(ev, dict) else None
        if kind in ("assistant", "user", "stream_event") or kind == "system" and ev.get("subtype") == "init":
            return False
        if kind == "result":
            n = ev.get("subagent_stats") if isinstance(ev.get("subagent_stats"), dict) else {}
            killed = n.get("killed") if isinstance(n.get("killed"), dict) else {}
            over = [n.get("completed"), n.get("failed"), *killed.values()]
            spawned = n.get("spawned")
            return not isinstance(spawned, int) or spawned <= sum(x for x in over if isinstance(x, int))
    return False


def said_usage(u: object) -> tuple[list[int], bool]:
    """(`usage_dict`'s five numbers from one `usage` of Claude's, whether they are all there is: `cliparts.counts`)."""
    parts = u.get("cache_creation") if isinstance(u, dict) else None         # of what is written, where that is said
    flat = {k: v for k, v in u.items() if k != "cache_creation"} if parts and u.get("cache_creation_input_tokens") is not None else u
    (fresh, write, cached, out), whole = counts(flat, "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens",
                                                "output_tokens")
    (hour, _), known = counts(parts, "ephemeral_1h_input_tokens", "ephemeral_5m_input_tokens")       # one kept for an hour costs more
    return [fresh, write, hour, cached, out], whole and known


def parse_claude(stdout: str, stderr: str, rc: int, _last: Path | None = None) -> Outcome:
    out = Outcome(ok=False)
    data = None
    s = stdout.strip()
    events = []
    refused, refused_until, ends, until = None, None, {}, None      # the window it was refused for; when each ends
    refused_login = False
    for line in log_lines(s):                # cut at \n only: an answer with U+2028 in it is one line (#1026)
        line = line.strip()
        if line.startswith("{"):
            try:
                events.append(json.loads(line))
            except (ValueError, RecursionError):    # RecursionError: a line nested too deeply (#1148)
                continue
    if not events and s:
        try:
            whole = json.loads(s)
        except (ValueError, RecursionError):
            whole = None
        if isinstance(whole, dict):     # a list / number / null is not an event (#1099)
            events = [whole]
    for ev in events:
        if ev.get("session_id") and not out.session_id:
            out.session_id = ev["session_id"]
        if ev.get("type") == "rate_limit_event":
            info = ev.get("rate_limit_info") or ev
            if not isinstance(info, dict):      # a string / list there says nothing; read the event itself (#1109)
                info = ev
            at, name = info.get("resetsAt") or info.get("resets_at"), str(info.get("rateLimitType"))
            if str(info.get("status", "")).lower() in ("rejected", "exceeded", "blocked"):
                out.kind = "quota"
                if refused is None or _MODEL_WINDOW.fullmatch(refused) or not _MODEL_WINDOW.fullmatch(name):
                    refused, refused_until = name, at       # one model's own limit does not hide the whole tool's (#1665)
            if at:
                until = ends[name] = at
    results = [e for e in events if e.get("type") == "result" or "structured_output" in e]
    data = results[-1] if results else (events[-1] if events else None)
    if isinstance(data, dict):
        out.session_id = data.get("session_id")
        u, mu = data.get("usage"), data.get("modelUsage")
        (fresh, write, w1h, cached, outp), whole = said_usage(u)
        if mu:
            # `usage` is the last request of the main conversation only; `modelUsage` is the whole session, its
            # own sub-agents (Agent tool) included (checked 2026-10-24, Claude Code 2.1.309: usage 11.6k cache
            # writes, modelUsage 19.9k with one sub-agent; total_cost_usd matches modelUsage). On a resumed session
            # both are the session's running totals; delegate subtracts the earlier part (claude_growth, #817)
            each = [counts(v, "inputTokens", "cacheCreationInputTokens", "cacheReadInputTokens", "outputTokens")
                    for v in (mu.values() if isinstance(mu, dict) else [mu])]
            all_in, all_write, all_cached, all_out = (sum(n) for n in zip(*(x[0] for x in each)))
            whole = whole and all(x[1] for x in each)
            if all_in + all_write + all_cached >= fresh + write + cached:
                out.cumulative_from = usage_dict(fresh=fresh, write=write, write_1h=w1h, cached=cached, out=outp)
                extra_w = max(0, all_write - write)
                fresh, cached, outp = all_in, all_cached, all_out
                w1h += extra_w if w1h == write else 0       # Claude Code writes the 1-hour cache throughout
                write += extra_w
        out.usage, out.usage_short = usage_dict(fresh=fresh, write=write, write_1h=w1h, cached=cached, out=outp), not whole
        usd, answer = data.get("total_cost_usd"), data.get("structured_output")
        out.cost_usd = usd if type(usd) in (int, float) else None
        if isinstance(data.get("permission_denials"), list):    # tool calls the allow-list refused in this run
            out.permission_denials = len(data["permission_denials"])
        out.result = answer if answer and isinstance(answer, dict) else (
            isinstance(answer, str) and _json_from_text(answer) or _json_from_text(str(data.get("result", ""))))
        out.raw_text = str(data.get("result", ""))
        if data.get("is_error"):
            # errors[] carries the real cause, e.g. "No conversation found with session ID: ..." on a resume
            # (hub run 20261024-213453-6292 showed only error_during_execution)
            errs = data.get("errors") or []
            errs = "; ".join(str(e) for e in (errs if isinstance(errs, list) else [errs]) if e)
            out.error = "; ".join(x for x in (out.raw_text or data.get("subtype"), errs) if x) or None
            refused_login = login_refused(out.raw_text) or login_refused(errs)
    joined = stderr + " " + (out.error or "")
    out.auth_problem = match_hint(joined, AUTH_HINTS) is not None and out.result is None
    out.ok = rc == 0 and out.result is not None and not (isinstance(data, dict) and data.get("is_error"))
    if not out.ok and not out.error:
        out.error = stderr.strip()[-800:] or f"exit code {rc}"
    if not out.ok and out.kind == "ok":
        out.kind = classify(joined)
    if out.ok:
        out.kind = "ok"
    if out.kind == "quota":     # #1677: an answer names its window's end too, and nobody has to wait for that one
        out.retry_after = (refused_until or ends.get(refused)) if refused is not None else until
    if refused_login:
        out.logged_out()
    return out


def claude_growth(usage: dict, cost, prior: dict | None,
                  last: dict | None = None) -> tuple[dict, float | None] | None:
    """A resumed Claude session reports its whole-session totals (`modelUsage`, `total_cost_usd`; #817): this
    attempt's own part is those minus what the session had counted when it started (`reqstats.session_total`).
    Returns (usage, cost_usd) of the attempt, or None to keep the numbers as reported: no earlier total, a field that
    is missing / negative / not a number, or any field smaller than the earlier total (not the same session's
    running count). Never clamps to zero: a doubtful difference is left alone, so an error can only make a number
    too high, not too low. Two more guards: `last` is `Outcome.cumulative_from`, the last request's own usage, set only
    when `usage` really is the session's `modelUsage` totals (without it `usage` may be one round alone, and
    subtracting the session's total from that gives too little); and the reported total must be at least the earlier
    total plus that last request, field by field."""
    if not prior or not usage or not last or not isinstance(prior.get("usage"), dict):
        return None
    keys = ("input_tokens", "cache_write_tokens", "cached_input_tokens", "output_tokens")
    try:
        d = {k: int(usage[k]) - int(prior["usage"][k]) for k in keys}
        for k, v in list(usage.items()) + list(prior["usage"].items()):
            if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                return None
        w = int(usage["cache_write_tokens"])
        if int(usage.get("cache_write_1h_tokens", 0) or 0) >= w:       # all writes 1-hour (parse_claude's reading)
            d["cache_write_1h_tokens"] = d["cache_write_tokens"]
        else:
            d["cache_write_1h_tokens"] = min(int(usage.get("cache_write_1h_tokens", 0) or 0), d["cache_write_tokens"])
        if min(d.values()) < 0:
            return None
        for k in keys:                       # the session's total has to hold the earlier total and the last request
            if int(usage[k]) < int(prior["usage"][k]) + int(last[k]):
                return None
        new_cost = None
        if cost is not None:
            if isinstance(cost, bool) or not isinstance(cost, (int, float)):
                return None
            p_cost = prior.get("cost_usd")
            if isinstance(p_cost, bool) or not isinstance(p_cost, (int, float)) or cost < p_cost:
                return None
            new_cost = round(cost - p_cost, 10)
    except (KeyError, TypeError, ValueError):
        return None
    return usage_dict(fresh=d["input_tokens"], write=d["cache_write_tokens"], write_1h=d["cache_write_1h_tokens"],
                      cached=d["cached_input_tokens"], out=d["output_tokens"]), new_cost


# One model's own limit, the others still run: "You've hit your Opus limit" (code.claude.com/docs/en/errors) and the window
# types seven_day_opus / seven_day_sonnet of the SDK's rate_limit_event (both read 2026-12-23, never seen on a real run)
_MODEL_LIMIT = re.compile(r"\b(?:hit|reached) your (opus|sonnet|haiku|fable) limit\b", re.I)
_MODEL_WINDOW = re.compile(r"seven_day_(opus|sonnet|haiku|fable)")


def model_limit(stop: dict) -> str | None:
    """The model family a quota stop was for, None when it was for all of them (adapter `model_limit`)."""
    event = stop.get("event")
    said = (_MODEL_WINDOW.fullmatch(str(event.get("rateLimitType"))) if isinstance(event, dict) else
            _MODEL_LIMIT.search(str(stop.get("text") or "")))
    return said.group(1).lower() if said else None


# Paid use past the plan ("extra usage", claude.ai Settings > Usage) in a rate_limit_event. The values are those of
# SDKRateLimitInfo in the Agent SDK's types (0.3.353, read 2026-12-24); of these only "rejected" with "org_level_disabled"
# was seen on a real run (tests/data/real_signals). Refused for another reason than "off" says nothing for sure, and
# without money left it goes on as soon as there is some.
_PAID_OFF = {"overage_not_provisioned", "org_level_disabled", "org_service_level_disabled", "seat_tier_level_disabled",
             "member_level_disabled", "seat_tier_zero_credit_limit", "group_zero_credit_limit", "member_zero_credit_limit"}


def paid_overflow(info: dict) -> bool | None:
    """Would it go on for money once the plan is used up? None: the event does not say."""
    status, why = info.get("overageStatus"), info.get("overageDisabledReason")
    if (any(info.get(k) is True for k in ("isUsingOverage", "overageInUse", "overageEnabled"))
            or status in ("allowed", "allowed_warning") or why == "out_of_credits"):
        return True
    return False if info.get("overageEnabled") is False or status == "rejected" and isinstance(why, str) and why in _PAID_OFF else None


# Model arguments (#1081, security.allowed_models): `--model <model>` and `--fallback-model <model>` (a comma-separated
# list to try in order), each also as --flag=value. Checked 2026-12-12 against claude 2.1.316 `claude --help`; there is
# no short flag for the model. `--settings <file-or-json>` takes a file or an inline JSON string (same --help): a model
# set there is not read, nor one in --agents JSON or in an environment variable.
MODEL_ARGS = finder(long=("--model",), listy=("--fallback-model",))

def mcp_file() -> Path:
    """What `claude mcp add-json` writes to (claude 2.1, seen 2026-12-26): next to its folder, or in it when CLAUDE_CONFIG_DIR
    names one; an old version's place is still used where it exists."""
    home = claude_home()
    old = home / ".config.json"
    return old if old.exists() else (home if os.environ.get("CLAUDE_CONFIG_DIR") else Path.home()) / ".claude.json"


def mcp_servers() -> dict:
    """The MCP servers of `claude mcp add-json -s user`."""
    try:
        got = json.loads(mcp_file().read_text(encoding="utf-8")).get("mcpServers")
    except (OSError, ValueError, AttributeError):
        return {}
    return got if isinstance(got, dict) else {}


ADAPTER = Adapter(
    name="claude", vendor="anthropic", support="official", tested_version="2.1.309",
    build=claude_invocation, parse=parse_claude, add_pictures=add_pictures,
    login_argv=("auth", "status"), home=claude_home,
    mcp_servers=mcp_servers, mcp_remove=("mcp", "remove", "-s", "user"),
    session_files="<CLAUDE_CONFIG_DIR>/projects/<folder slug>/<session>.jsonl; its own sub-agents in "
                  "<session>/subagents/agent-*.jsonl",
    context="ccx.context_share:CLAUDE",
    takeover="ccx.agents.takeover_claude:READER",
    sessions="ccx.agents.sessions_claude:SESSIONS",
    context_file="CLAUDE.md", start_hook="settings.json hooks SessionStart (+ UserPromptSubmit for `ccx lead --hint`)",
    permissions="--permission-mode / --allowedTools (config [permissions.claude])",
    can_lead=True, can_work=True, can_resume=True, builtin_subagents=True, quota_readable=True, quota_source="claude_runs",
    live_cost=True, usage_live="session", home_env="CLAUDE_CONFIG_DIR", ended=claude_ended, turns_after_result=True,
    turn_hook=True,          # its sub-agents' spend: <session>/subagents/*.jsonl, live (F12)
    model_args=MODEL_ARGS, model_limit=model_limit, stand_in="ccx.agents.standin_claude:TOOL",
    paid_where="claude.ai, Settings > Usage",
    repo_files=(".claude/settings.json", ".claude/settings.local.json", ".mcp.json"), repo_files_off=True, second_folder=True,
    services=("https://api.anthropic.com",),
    mcp="ccx.agents.mcp_entries:CLAUDE",
    label="Claude Code", long_wait={},           # its own limit: 30 minutes without an answer (docs, 2026-12-23)
    login_files=(".credentials.json",), login_how=("claude", "/login"),
    install_how=("curl -fsSL https://claude.ai/install.sh | bash", "irm https://claude.ai/install.ps1 | iex",
                 "https://code.claude.com/docs/en/setup"),        # read 2026-12-31
    lead_env=("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"),     # set for the commands its Bash tool runs
    session_env=("CLAUDE_CODE_SESSION_ID",),
    # `claude --help` (2.1.316, 2026-12-16): "an alias for the latest model (e.g. 'fable', 'opus', or 'sonnet')";
    # haiku is the alias ccx's own tiers give T1; opusplan (one model to plan, another to work) cannot be checked
    model_aliases=(("fable", "claude-fable-"), ("opus", "claude-opus-"), ("sonnet", "claude-sonnet-"),
                   ("haiku", "claude-haiku-"), ("opusplan", "")),
)
