"""How a Claude sub-agent is started: the flags that make its start small, what a read run is denied, and whether this
Claude Code version is one the read guard and `--setting-sources` were measured on. Used by a run (ccx/delegate.py)."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

from ..config import loads_deep_safe
from ..logfile import log_lines
from ..osproc import ask


def claude_slim_flags(cfg: dict, mode: str, mcp: bool | None = None, agent_tool: bool = False,
                      no_skills: bool = False) -> list[str]:
    """Shrink a headless Claude start: fewer tool definitions, no MCP tool schemas unless wanted, and a
    system prompt that doesn't change per folder (so the prompt cache is reused across runs and projects).
    `agent_tool`: a write run may use Claude's own sub-agents (F12; their spend is read while it runs).
    `no_skills`: ccx does not add `Skill`, whatever the switch says (a lean rung, [subagent] clean, a provider's
    --bare, --no-subagents: a skill may start a sub-agent, `context: fork`, without the Agent tool)."""
    c = cfg.get("claude_subagent") or {}
    out = []
    tools = c.get("tools_read" if mode == "read" else "tools_write")
    if tools and agent_tool and mode != "read" and "Agent" not in tools.split(","):
        tools += ",Agent"
    # Without `Skill` in --tools Claude Code tells the model of no skill at all (2.1.358). Not in --allowed-tools as well: a
    # plain skill loads without it, and one that gives itself tools or hooks (its front matter) is then refused. A read run
    # keeps its list: the project's skills are left out of it on purpose (read_ignore_repo_settings).
    named = [t.strip() for t in (tools or "").split(",")]
    if tools and mode != "read" and c.get("skills", True) and not no_skills and "Skill" not in named:
        tools += ",Skill"
    if tools:
        out += ["--tools", tools]
    if c.get("exclude_dynamic", True):
        out.append("--exclude-dynamic-system-prompt-sections")
    if not (c.get("mcp", False) if mcp is None else mcp):
        out.append("--strict-mcp-config")
    if not c.get("skills", True):
        out.append("--disable-slash-commands")
    return out


_CLAUDE_VERSIONS: dict[tuple[str, ...], str] = {}


def _claude_version() -> str:
    """`claude --version` for the binary this run would start, cached per binary (agents.cli_version caches per
    agent name, which goes stale when CCX_CLAUDE_BIN changes within one process)."""
    from . import bin_argv
    from ..childenv import for_questions
    try:
        argv = tuple(bin_argv("claude"))
    except FileNotFoundError:
        return ""
    if argv not in _CLAUDE_VERSIONS:
        try:
            r = ask([*argv, "--version"], env=for_questions("claude"))
            _CLAUDE_VERSIONS[argv] = (r.stdout.strip().splitlines() or [""])[0] if r.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            _CLAUDE_VERSIONS[argv] = ""
    return _CLAUDE_VERSIONS[argv]


READ_DENIED_TOOLS = ("Write", "Edit", "NotebookEdit", "PowerShell")   # tools that can write files (#734); PowerShell is a shell (#777)


_DISALLOWED_FLAGS = ("--disallowed-tools", "--disallowedTools")   # the CLI's two spellings (claude --help)


def _flag_at(perm: list[str], names: tuple[str, ...]) -> tuple[int, str, bool] | None:
    """Where perm sets one of the flags `names`: (index of the value or of the `--flag=value` item, flag, joined)."""
    for i, a in enumerate(perm):
        for n in names:
            if a == n and i + 1 < len(perm):
                return i + 1, n, False
            if a.startswith(n + "="):
                return i, n, True
    return None


def add_disallowed(perm: list[str], tools: tuple[str, ...]) -> None:
    """Add tools to the one `--disallowed-tools` value in perm (also written `--disallowedTools`, or `--flag=value`),
    or add the flag; tools already listed are not repeated. Never a second flag: how the CLI treats a repeated flag is
    unverified (#650)."""
    _add_tools(perm, _DISALLOWED_FLAGS, tools)


def _add_tools(perm: list[str], flags: tuple[str, ...], tools: tuple[str, ...]) -> None:
    hit = _flag_at(perm, flags)
    if hit is None:
        perm += [flags[0], " ".join(tools)]
        return
    i, flag, joined = hit
    value = perm[i][len(flag) + 1:] if joined else perm[i]
    have = set(re.split(r"[\s,]+", value))     # entries may hold spaces inside (...): only whole names are compared
    value = " ".join([value, *(t for t in tools if t not in have)]).strip()
    perm[i] = f"{flag}={value}" if joined else value


def no_shell(perm: list[str], run_dir: Path, cwd: Path) -> None:
    """Take the shell from a read run that goes through a provider: its `--bare` start runs no hook, so nothing looks at
    a command before it runs (read_guard_state). `Bash` on the deny list also outranks an allow rule in the person's own
    settings. `--bare` has no Grep or Glob either, so ccx's own search takes their place (ccx/readsearch.py)."""
    from .. import readsearch
    if hit := _flag_at(perm, ("--tools",)):
        i, flag, joined = hit
        value = perm[i][len(flag) + 1:] if joined else perm[i]
        value = ",".join(t for t in re.split(r"[\s,]+", value) if t and t != "Bash")
        perm[i] = f"{flag}={value}" if joined else value
    add_disallowed(perm, ("Bash",))
    _add_tools(perm, ("--allowed-tools", "--allowedTools"), tuple(readsearch.names()))
    perm.append(f"--mcp-config={readsearch.write_config(run_dir, cwd)}")


def named_write_tools(perm: list[str]) -> list[str]:
    """The file-writing tools (READ_DENIED_TOOLS) that perm itself names in `--tools` or `--allowed-tools`
    (`--allowedTools`, `--flag=value` too), which a read run is about to lose to the deny (#734)."""
    found: list[str] = []
    for flags in (("--tools",), ("--allowed-tools", "--allowedTools")):
        hit = _flag_at(perm, flags)
        if hit is None:
            continue
        i, flag, joined = hit
        value = perm[i][len(flag) + 1:] if joined else perm[i]
        for item in re.split(r"[\s,]+", value):
            name = item.split("(", 1)[0]
            if name in READ_DENIED_TOOLS and name not in found:
                found.append(name)
    return found


def deny_write_tools(perm: list[str], record: dict) -> None:
    """#734: permissions.allow from every settings layer merges (your ~/.claude/settings.json too); deny outranks allow at
    any level, so the file-writing tools stay refused however `tools_read` or an allow rule is set. One flag with one
    value (a repeated flag is unverified, #650). A tool the person named is said, once."""
    named = named_write_tools(perm)
    add_disallowed(perm, READ_DENIED_TOOLS)
    record["read_deny_write_tools"] = ("on" if not named else
                                       f"on: denied although you named {', '.join(named)} (tools_read or the permissions)")
    if named and record.get("read_deny_write_tools_warned") != named:
        record["read_deny_write_tools_warned"] = named
        print(f"ccx: warning: read mode refuses {', '.join(named)}, which your tools_read or permissions name; "
              "set [claude_subagent] read_deny_write_tools = false to let a read run use them "
              "(see docs/threat-model.md)", file=sys.stderr, flush=True)


def read_guard_state(cfg: dict, perm: list[str]) -> str:
    """Whether a read-mode Claude run is started with ccx's PreToolUse guard (ccx/readguard.py, #706), and if not, why.
    "on" here is what ccx asks for; run.json's `read_guard` says it only once the check was called in the run
    (settle_read_guard). The `--disallowed-tools` deny list stays either way."""
    if not (cfg.get("claude_subagent") or {}).get("read_guard", True):
        return "off: [claude_subagent] read_guard = false"
    return hooks_state(perm)


def hooks_state(perm: list[str]) -> str:
    """Whether the hooks ccx gives a Claude run are run at all, "on" or why not."""
    if "--settings" in perm:
        return "off: the permissions pass their own --settings"
    if "--bare" in perm:
        return "off: --bare skips hooks (provider run)"
    try:
        from .claude import extra_settings
        if extra_settings().get("disableAllHooks"):
            return "off: CCX_CLAUDE_SETTINGS sets disableAllHooks"
    except (OSError, ValueError):
        pass                                   # claude_invocation reports a bad CCX_CLAUDE_SETTINGS itself
    # an older Claude Code may not know `onFailure` / exec-form `args`, and a -p run drops settings it cannot
    # validate without a word: below the version the docs name, or when it cannot be read, the guard counts as off
    from ..readguard import MIN_CLAUDE_VERSION, parse_version
    got = parse_version(_claude_version())
    want = ".".join(map(str, MIN_CLAUDE_VERSION))
    if got is None:
        return f"off: Claude Code version unknown (needs {want}+)"
    if got < MIN_CLAUDE_VERSION:
        return f"off: Claude Code {'.'.join(map(str, got))} is older than {want}"
    return "on"


def ask_main_guard(perm: list[str], record: dict, hooks: dict) -> dict:
    """The invocation's keyword for a run that may change files: `hooks` (outside.guard) refuses the plain git commands that would move
    a main branch of the project. `main_guard` in the record: "on" or why not."""
    record["main_guard"] = state = hooks_state(perm) if hooks else "off: no git repository"
    return {"more_hooks": hooks} if state == "on" else {}


def ask_read_guard(cfg: dict, perm: list[str], record: dict, run_dir: Path, check: str | None,
                   shell_off: bool) -> dict:
    """The invocation's keywords for the guard of this attempt; none when it does not get one. Recorded as asked for."""
    state = read_guard_state(cfg, perm)
    if state == "on":
        before = _whole_run(record, "on")           # "on" is only said after the look at this attempt too
        record["read_guard"] = "not confirmed: ccx looks when the agent has ended" if before == "on" else before
        return {"read_guard": True,
                "read_guard_seen": (run_dir / f"read-guard.{len(record['attempts'])}.seen").absolute(),
                **({"read_guard_allow": (check,)} if check else {})}      # the acceptance command, allowed exactly as given
    if not shell_off and record.get("read_guard_warned") != state:
        record["read_guard_warned"] = state
        print(f"ccx: warning: read-mode guard is {state}; only the deny list stops git --output, "
              "and a Bash(*)-style allow in your settings lets shell writes through (see docs/threat-model.md)", file=sys.stderr, flush=True)
    record["read_guard"] = _whole_run(record, f"{state}; not needed, the run has no shell" if shell_off else state)
    return {}


def _whole_run(record: dict, now: str) -> str:
    """What `read_guard` says of the run when this attempt by itself gives `now`: the weakest answer of all its attempts.
    One with nothing to check (no shell, no Bash call) takes nothing from what another showed."""
    if missed := record.get("read_guard_unchecked"):
        return f"not confirmed: {not_checked(missed)}"
    off = record.get("read_guard_warned")
    if off:
        return off if off == now else f"{off} (in another attempt of this run)"
    return record.get("read_guard_partly") or ("on" if record.get("read_guard_checked") else now)


def shell_calls(stdout: str) -> tuple[int, int]:
    """How many Bash calls a stream-json output shows, by the agent or a sub-agent of its own: (asked for, answered)."""
    asked, answered = set(), set()
    for line in log_lines(stdout):
        if "tool_use" not in line:                  # `tool_use` or the `tool_use_id` of an answer
            continue
        try:
            ev = loads_deep_safe(line)
        except ValueError:
            continue
        msg = ev.get("message") if isinstance(ev, dict) else None
        parts = msg.get("content") if isinstance(msg, dict) else None
        for x in parts if isinstance(parts, list) else ():
            if not isinstance(x, dict):
                continue
            if x.get("type") == "tool_use" and x.get("name") == "Bash":
                asked.add(str(x.get("id")))
            elif x.get("type") == "tool_result":
                answered.add(str(x.get("tool_use_id")))
    return len(asked), len(asked & answered)


def settle_read_guard(record: dict, asked: dict, stdout: str) -> None:
    """After an attempt started with `asked` (ask_read_guard): "on" only when the check was called in this run. That it
    was passed to Claude Code is no proof that Claude Code ran it."""
    seen = asked.get("read_guard_seen")
    if seen is None:
        return
    try:
        checked = seen.stat().st_size
    except OSError:
        checked = 0
    calls, answered = shell_calls(stdout)
    if checked:
        record["read_guard_checked"] = record.get("read_guard_checked", 0) + checked
        if checked < answered:              # a call Claude Code turned down itself may never have got to the check
            record["read_guard_partly"] = f"not confirmed: {answered} Bash calls were answered, the check was called {checked} times"
    elif calls:
        record["read_guard_unchecked"] = record.get("read_guard_unchecked", 0) + calls
        print(f"ccx: warning: {not_checked(calls)} (see docs/threat-model.md)", file=sys.stderr, flush=True)
    record["read_guard"] = _whole_run(record, "not confirmed: no Bash call was seen, and the check was not called")


def not_checked(n: int) -> str:
    return (f"{n} shell command{'s were' if n != 1 else ' was'} asked for in a read-only run, and nothing shows that "
            f"ccx's check looked at {'them' if n != 1 else 'it'}")


MIN_SETTING_SOURCES_VERSION = (2, 1, 316)   # the only version `--setting-sources user` was measured on (#719, #731)

# Claude Code changelog (anthropics/claude-code CHANGELOG.md, read 2026-12-01, newest then 2.1.333): 2.1.314 "Fixed a
# settings file excluded with `--setting-sources` still supplying some settings, such as auto mode rules and saved
# permission consents"; 2.1.211 fixed nested `.claude/rules/*.md` loading although project settings were excluded.
# So below 2.1.314 the changelog records known defects; 2.1.314 and 2.1.315 have those fixes but were not measured.
CHANGELOG_FIXED_VERSION = (2, 1, 314)


def setting_sources_check() -> tuple[bool, str]:
    """(verified, note) for the `--setting-sources user` start of a read run: True only on a release measured on
    (2.1.316 or newer). A pre-release number such as `2.1.316-beta` counts as below the release of that number.
    ccx passes the flag either way (nothing is refused); run.json records `read_repo_settings_verified` and the note."""
    from ..readguard import parse_version
    text = _claude_version()
    got = parse_version(text)
    want = ".".join(map(str, MIN_SETTING_SOURCES_VERSION))
    if got is None:
        return False, f"Claude Code version unknown (measured on {want}+)"
    shown = ".".join(map(str, got))
    if re.search(r"\d+\.\d+\.\d+-[0-9A-Za-z]", text):
        return False, f"Claude Code {shown} is a pre-release, below the {want} release that was measured"
    if got < CHANGELOG_FIXED_VERSION:
        return False, (f"Claude Code {shown} is older than {'.'.join(map(str, CHANGELOG_FIXED_VERSION))}: its changelog "
                       f"records known defects in --setting-sources (measured on {want}+)")
    if got < MIN_SETTING_SOURCES_VERSION:
        return False, f"Claude Code {shown} was not measured (measured on {want}+)"
    return True, ""


def repo_settings_state(cfg: dict, perm: list[str]) -> str:
    """Whether a read-mode Claude run leaves out the task repo's own .claude/settings.json and settings.local.json
    (#719), and if not, why. Recorded in run.json as `read_repo_settings`."""
    if not (cfg.get("claude_subagent") or {}).get("read_ignore_repo_settings", True):
        return "loaded: [claude_subagent] read_ignore_repo_settings = false"
    from .claude import REPO_SETTING_SOURCES, passed_setting_sources
    own = passed_setting_sources(perm)
    if own is not None:
        # the person chose the layers: ccx leaves them alone, and warns only when they include the repo's own
        layers = {s.strip() for s in own.split(",")}
        repo = "loads the repo's settings" if layers & set(REPO_SETTING_SOURCES) else "leaves the repo's settings out"
        return f"not managed: the permissions pass their own --setting-sources ({repo})"
    return "ignored"
