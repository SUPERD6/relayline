"""Codex CLI (OpenAI). checked against codex-cli 0.164.0 --help (2026-10-22/23):
  codex exec --json -m M -c model_reasoning_effort=".." --output-schema F -o F [-]
  codex exec resume <id> ... (no -s/-C, so sandbox goes through -c)"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
import time
import tomllib
from pathlib import Path

from ..config import RESULT_SCHEMA, loads_deep_safe, codex_home
from ..cliparts import (ASK_TIMEOUT, AUTH_HINTS, DENIED_TEXT, DISK_FULL, LAUNCH_MARKERS,
                        Invocation, Outcome, _json_from_text, classify, login_refused,
                        converse, decode_output, match_hint, usage_dict)
from . import bin_argv, cli_version, codex_log
from .base import Adapter, ends_with
from .modelargs import finder

# Settings a lean start (--ignore-user-config) must still carry over from the user's config.toml.
# windows.sandbox: without the user's "elevated" sandbox, codex-cli 0.164 rejects every shell command
# in read-only mode ("blocked by policy"; tested 2026-10-23).
CODEX_KEEP = (("windows", "sandbox"),)

# Informational aliases; arbitrary --model names remain accepted. Checked 2026-11-01 against
# https://developers.openai.com/api/docs/models/gpt-6.1-terra; codex-cli 0.164.0 --help accepts -m MODEL.
KNOWN_MODELS = ("gpt-6-luna", "gpt-6.1-sol", "gpt-6.1-terra", "gpt-6-astra")


# What CCX_CODEX_ISOLATE=1 turns off besides the user's config.toml (belt and braces: config.toml is not loaded).
# plugins / remote_plugin / apps (codex-cli 0.164.0 `codex features list`: stable, on by default): with the plugin
# features on, a start syncs the account's remote curated plugins (gmail, google-drive, github, ...) into CODEX_HOME
# and offers them to the run; apps are the account's ChatGPT connectors. Not part of ccx's defaults: only this opt-in.
MEMORIES_OFF = ("-c", "features.memories=false", "-c", "memories.use_memories=false",
                "-c", "memories.generate_memories=false")
ISOLATE_SETTINGS = (*MEMORIES_OFF,
                    "-c", "features.plugins=false", "-c", "features.remote_plugin=false", "-c", "features.apps=false")

# [subagent] codex_lean_tools (experimental, off until measured): tools a write piece does not need. Each key checked
# on codex-cli 0.164.0 (2026-10-30): `codex features list` has image_generation and goals (stable, on) and apps /
# plugins (stable, on); `web_search` is a config key (`-c web_search="bogus"` fails to load, "disabled" loads).
# apps / plugins only on OpenAI's own server: a provider run already turns them off (delegate.py).
LEAN_TOOLS = ("-c", 'web_search="disabled"', "--disable", "image_generation", "--disable", "goals")
LEAN_TOOLS_NATIVE = ("--disable", "apps", "--disable", "plugins")


def _codex_kept_settings() -> list[str]:
    try:
        cfg = tomllib.loads((codex_home() / "config.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return []
    out = []
    for table, key in CODEX_KEEP:
        value = (cfg.get(table) or {}).get(key)
        if isinstance(value, str):
            out += ["-c", f'{table}.{key}="{value}"']
    return out


def _project_folders(cwd: Path) -> list[str]:
    """The folders whose trust Codex may look up for a run in `cwd`: every one from it up to the highest with a `.git`
    (one between that the person trusted counts by itself: measured, 0.179.0), and for a linked worktree the main one.
    As given and resolved; on Windows in lower case too, as Codex keeps them there (from its source, not run on
    Windows: ASCII letters only)."""
    here = Path(cwd).resolve()
    up = [here, *here.parents]
    tops = [d for d in up if os.path.lexists(d / ".git")]
    out = [Path(cwd), here, *(up[:up.index(tops[-1]) + 1] if tops else [])]
    for top in tops:
        try:
            to = Path((top / ".git").read_text(encoding="utf-8").partition("gitdir:")[2].strip())
            if to.parent.name == "worktrees":
                out.append((top / to).resolve().parents[2])
        except (OSError, ValueError, IndexError):
            pass                          # an ordinary `.git` folder
    names = [str(f) for f in out]
    if os.name == "nt":
        names += [n.lower() for n in names] + [re.sub("[A-Z]", lambda m: m[0].lower(), n) for n in names]
    return list(dict.fromkeys(names))


# #1880: codex-cli 0.177.3 offers its sub-agent tools (collaboration: spawn_agent ...; list_agent_models; the
# <multi_agent_role> message) whatever --disable multi_agent / multi_agent_v2 say: the model's catalog entry turns
# them on ("multi_agent_version": "v2"). A catalog without that key and the two --disable flags leave none
# (stand-in model, 2026-12-24); the key's absence and "none" behaved alike.
SUBAGENT_CATALOG_KEYS = ("multi_agent_version", "multi_agent_reasoning_effort")
SUBAGENT_CATALOG_FILE = "model_catalog-{}.json"    # named by its content: one file per catalog, not per run


def no_subagent_catalog(model: str, folder: Path, why: list | None = None) -> list[str]:
    """`-c model_catalog_json=<file>` for a run that must not start agents of its own: the catalog Codex keeps in
    CODEX_HOME/models_cache.json, every entry without SUBAGENT_CATALOG_KEYS, in `folder` under a name made from that
    content (written when missing: ~600 KB, so not one per run; a changed cache makes a new name, and files of
    earlier catalogs older than a day go). The cache is read anew for every attempt: only one the installed Codex
    wrote itself (its client_version is that Codex's version, asked each time) is used, so the file is in the shape
    that Codex reads. [] (the run is only told) when the versions differ or are unknown, the cache cannot be read
    or has another shape, it does not list `model` (a provider's model: its own catalog is not replaced), or the
    home is a relative path (the child would read it from another folder); `why` then gets the reason."""
    def no(reason: str) -> list[str]:
        if why is not None:
            why.append(reason)
        return []

    home = codex_home()
    if not home.is_absolute():
        return no("CODEX_HOME is a relative path")
    try:
        cache = json.loads((home / "models_cache.json").read_text(encoding="utf-8-sig"))
        installed = re.search(r"\d+\.\d+\.\d+", getattr(cli_version, "__wrapped__", cli_version)("codex"))
        if not installed:
            return no("the installed Codex's version is unknown")
        if not cache.get("client_version"):
            return no("models_cache.json has no client_version")
        if str(cache["client_version"]) != installed.group():
            return no(f"models_cache.json was written by Codex {cache['client_version']}, "
                      f"not the installed {installed.group()}")
        models = cache["models"]
        if not isinstance(models, list):
            return no("models_cache.json has another shape")
        if not any(isinstance(m, dict) and m.get("slug") == model for m in models):
            return no(f"{model} is not in models_cache.json")
        out = [{k: v for k, v in m.items() if k not in SUBAGENT_CATALOG_KEYS} for m in models if isinstance(m, dict)]
        text = json.dumps({"models": out}, ensure_ascii=False, sort_keys=True)
        f = folder / SUBAGENT_CATALOG_FILE.format(hashlib.sha256(text.encode("utf-8")).hexdigest()[:16])
    except FileNotFoundError:
        return no("no models_cache.json")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        return no(f"models_cache.json could not be used ({type(e).__name__})")
    try:
        if f.is_file():
            os.utime(f)                     # its time is when it was last used: the clean-up keeps what is in use
        else:
            _write_catalog(folder, f, text)
    except OSError as e:
        return no(f"the catalog file in {folder} could not be written ({type(e).__name__})")
    return ["-c", f"model_catalog_json={json.dumps(str(f.resolve()))}"]


def _write_catalog(folder: Path, f: Path, text: str) -> None:
    """Writes `f` whole: runs at once (other processes, or threads of one `ccx batch`) each write a temp file of their
    own and swap it in; one that loses the swap uses the file the other wrote. Then drops other catalogs not used for
    a day (each use touches its file), and temp files a killed run left."""
    folder.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=f.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as h:
            h.write(text)
        try:
            os.replace(tmp, f)
        except OSError:
            if not f.is_file():             # Windows refuses a swap onto a file still open; theirs is the same text
                raise
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass                            # swapped in, or left for the clean-up below
    old = time.time() - 86_400
    pattern = SUBAGENT_CATALOG_FILE.format("*")
    for g in [*folder.glob(pattern), *folder.glob(pattern + ".*.tmp")]:
        try:
            if g != f and g.stat().st_mtime < old:
                g.unlink()
        except OSError:
            pass


def has_repo_settings(cwd: Path) -> bool:
    """A `.codex` in `cwd`, in a folder above it up to the repository's top, or in the main worktree."""
    return any(os.path.lexists(os.path.join(d, ".codex")) for d in _project_folders(cwd))


def without_repo_settings(cwd: Path, perm: list[str]) -> list[str]:
    """Arguments that start Codex as in a folder nobody has trusted: the repository's own `.codex/` (config, MCP
    servers, hooks, command rules) is not loaded, whatever ~/.codex/config.toml says of this folder. Reading, git and
    python in the sandbox work as before; the repository's AGENTS.md is no longer loaded by itself. Measured on codex-cli 0.179.0 with a stand-in model, 2026-12-22: an inline
    table is taken, `-c projects."<path>".trust_level=...` is not; and in an untrusted folder every command is refused
    unless approval_policy is given."""
    # a JSON string is a TOML basic string
    table = ", ".join(f'{json.dumps(f, ensure_ascii=False)} = {{ trust_level = "untrusted" }}'
                      for f in _project_folders(cwd))
    policy = [] if any("approval_policy" in str(a) for a in perm) else ["-c", 'approval_policy="never"']
    return ["-c", f"projects={{ {table} }}", *policy]


def reach_args(reach: str) -> list[str]:
    """Arguments for [codex_subagent] write_reach (config.py). They outrank config.toml, where the person may have opened
    the network or other folders for their own sessions; `approval_policy`, because Codex can be set to let an AI reviewer
    allow a command outside the sandbox. In front of what [permissions.codex] says, so that a line there still counts.
    Checked with codex-cli 0.180.0 and a stand-in model, exec and exec resume, 2026-12-24."""
    if reach == "config":
        return []
    return ["-c", 'approval_policy="never"', "-c", "sandbox_workspace_write.writable_roots=[]",
            "-c", f"sandbox_workspace_write.network_access={'true' if reach == 'network' else 'false'}"]


_OPENS = re.compile(r"sandbox|approv|permissions|profile|^--(add-dir|full-auto|yolo)|^-[sp]")


def own_write_args(cfg: dict, provider: list[str] = ()) -> str:
    """Where somebody wrote arguments of their own that come after `reach_args` and can open more: "[permissions.codex]
    write", or the `args` of the provider that runs."""
    own = ((cfg.get("permissions") or {}).get("codex") or {}).get("write")
    if own is not None and own != ["-c", 'sandbox_mode="workspace-write"']:
        return "[permissions.codex] write"
    return "the provider's args" if any(_OPENS.search(x) for x in provider) else ""


def write_reach(reach: str, cfg: dict, provider: list[str], record: dict) -> list[str]:
    """`reach_args` for one attempt of a run; the record says what it got, and the person is told once what is left out."""
    own = own_write_args(cfg, provider)
    if "codex_write_reach" not in record and not own and (line := reach_note(reach)):
        print(f"ccx: note: {line}", file=sys.stderr, flush=True)
    record["codex_write_reach"] = f"{reach}, then {own}" if own else reach
    return reach_args(reach)


def reach_note(reach: str) -> str:
    """For somebody whose config.toml opens more than a write run gets: what is left out, and the setting for it."""
    try:
        cfg = tomllib.loads((codex_home() / "config.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    ws = cfg.get("sandbox_workspace_write")
    ws = ws if isinstance(ws, dict) else {}
    out = [*(["the network"] if ws.get("network_access") is True and reach == "project" else []),
           *(["other folders"] if ws.get("writable_roots") and reach != "config" else [])]
    if not out:
        return ""
    ask = "`ccx config set codex_subagent.write_reach "
    return (f"your Codex config.toml opens {' and '.join(out)}; a Codex sub-agent that ccx starts does not get that. "
            + (f"For a task that installs or downloads something: {ask}network` (project files and network). " * (
                reach == "project")) + f"For all that config.toml opens: {ask}config` "
            "(not with security.credential_guard on: it never uses these settings)")


def user_mcp_servers() -> list[str]:
    """The MCP servers ~/.codex/config.toml starts (an `enabled = false` one is left out). Only these: `-c
    mcp_servers.<name>.enabled=false` for a server no loaded config defines stops Codex with "invalid transport"
    (codex-cli 0.177.3 with a stand-in model, 2026-12-24), and a repository's own .codex/config.toml is loaded only in
    a folder the person trusted, which ccx does not decide."""
    home = codex_home()
    if not home.is_absolute():               # read from another folder by the child: not the same file (childenv too)
        return []
    try:
        cfg = tomllib.loads((home / "config.toml").read_text(encoding="utf-8-sig"))
    except (OSError, tomllib.TOMLDecodeError):
        return []
    servers = cfg.get("mcp_servers")
    # a plain name only: how Codex splits a quoted dotted -c key is not checked (a `projects."<path>"` one is refused,
    # see without_repo_settings), and a wrong split would name an undefined server: such a server stays on
    return [n for n, v in servers.items() if isinstance(v, dict) and v.get("enabled", True) is not False
            and re.fullmatch(r"[A-Za-z0-9_-]+", n)] if isinstance(servers, dict) else []


def mcp_off_args(names: list[str]) -> list[str]:
    out = []
    for n in names:
        out += ["-c", f"mcp_servers.{n}.enabled=false"]
    return out


def mcp_off_note(names: list[str]) -> str:
    return ("[ccx note: tools] This run starts without the MCP servers of the machine's Codex settings ("
            + ", ".join(names) + "). If the task cannot be done well without one of them (looking up papers, "
            "reverse engineering a program, driving a browser or the desktop, reading this machine's processes), "
            "do not make up for it some other way: say so in open_questions, naming the server: ccx then goes on once "
            "with the servers on (the lead can also run it again with --mcp).\n\n")


def launch_kw(mcp: bool | None, cfg: dict, extra: dict, switches: dict, record: dict) -> dict:
    """codex_invocation's keywords for this attempt: memories off ([subagent] codex_memories = false, every Codex
    rung), and the person's MCP servers off ([codex_subagent] mcp = false and no --mcp, the run has not gone on with
    them: record's mcp_retry). The servers are named from the CODEX_HOME ccx sees, so only when the child reads that
    same one (no provider env table of its own, no home of its own without CODEX_HOME): else an override names a
    server the child's config lacks and Codex does not start. With them on after a sub-agent asked: mcp_retry `started`."""
    kw = {} if switches["codex_memories"] else {"memories": False}
    same_home = not extra.get("CODEX_HOME") and (
        bool(os.environ.get("CODEX_HOME")) or not (switches["clean"] or os.environ.get("CCX_AGENT_HOME")))
    if same_home and "mcp_retry" not in record and not (
            mcp if mcp is not None else (cfg.get("codex_subagent") or {}).get("mcp", False) is True):
        kw["mcp"] = False
    elif same_home and "mcp_retry" in record:
        record["mcp_retry"]["started"] = True
    return kw


def mcp_asked_for(off, result) -> list[str]:
    """The servers of `off` (an attempt's mcp_off) that the sub-agent names in its open_questions, as a whole word
    (a name is letters, digits, _ and -: user_mcp_servers), in the order of `off`."""
    qs = result.get("open_questions") if isinstance(result, dict) else None
    text = "\n".join(map(str, qs)) if isinstance(qs, list) else str(qs or "")
    return [n for n in (off or []) if text and re.search(rf"(?<![A-Za-z0-9_-]){re.escape(n)}(?![A-Za-z0-9_-])", text, re.I)]


def codex_invocation(*, model: str, effort: str, perm: list[str], cwd: Path, prompt: str,
                     run_dir: Path, resume_id: str | None = None, lean: bool = False,
                     memories: bool = True, repo_settings: bool = True, mcp: bool = True,
                     images: tuple[Path, ...] = ()) -> Invocation:
    """memories=False ([subagent] codex_memories = false): Codex memories off with the same three settings the
    evaluation's clean room uses (MEMORIES_OFF), and nothing else: --ignore-user-config would also drop the person's
    provider and sandbox settings.
    repo_settings=False (a read run): see without_repo_settings.
    mcp=False ([codex_subagent] mcp = false and no --mcp): the MCP servers of ~/.codex/config.toml are turned off
    for this run and the prompt says which; nothing changes when the user config is not loaded (lean, isolate)."""
    # For image turns take the final agent message from the filtered JSON stream. No second, unfiltered copy.
    last = None if images else run_dir / "last_message.json"
    # codex-cli 0.177.3 exec / exec resume --help. Follow the variable-length exec option with a flag, never stdin.
    common = [arg for path in images for arg in ("--image", str(path))]
    common += ["--json", "-m", model, "-c", f'model_reasoning_effort="{effort}"', *perm,
               "--skip-git-repo-check", "--output-schema", str(RESULT_SCHEMA)]
    if last:
        common += ["-o", str(last)]
    if not repo_settings:
        common += without_repo_settings(cwd, perm)
    isolate = os.environ.get("CCX_CODEX_ISOLATE") == "1"
    if lean or isolate:
        common += ["--ignore-user-config", *_codex_kept_settings()]
    if isolate:
        # opt-in (an evaluation's clean room): no execpolicy .rules files and no Codex memories, whatever the
        # effort (codex-cli 0.164.0 exec --help: --ignore-rules, -c key=value; also on `exec resume`)
        common += ["--ignore-rules", *ISOLATE_SETTINGS]
    elif not memories:
        common += list(MEMORIES_OFF)
    # perm can carry --ignore-user-config of its own ([permissions] / [providers] args): those servers are not loaded
    off = [] if mcp or lean or isolate or "--ignore-user-config" in perm else user_mcp_servers()
    common += mcp_off_args(off)
    # EXEC_NOTE on every system, fresh exec and resume alike; the tools line once, the session keeps it
    prompt = EXEC_NOTE + (mcp_off_note(off) if off and not resume_id else "") + prompt
    if resume_id:
        argv = [*bin_argv("codex"), "exec", "resume", resume_id, *common, "-"]
    else:
        argv = [*bin_argv("codex"), "exec", *common, "-C", str(cwd), "-"]
        if os.name == "nt":
            prompt = WINDOWS_SHELL + prompt
    return Invocation(argv, prompt, cwd, last, spill_dir=run_dir if images else None, mcp_off=off or None)


# Codex's exec_command returns {output, exit_code?, session_id?}; a command still running when the yield ends
# (Windows: at most 30 s) has no exit_code and is continued with write_stdin({session_id, chars:""}) (tool names and
# fields checked in codex-cli 0.164.0 rollouts, 2026-10-28). Round 5: 85% of exec_command calls printed only
# r.output, so 31 pytest runs in 21/161 sessions lost the id and 21 of 26 identical re-runs followed such a loss;
# where the id was printed, 171/173 continued correctly with write_stdin.
EXEC_NOTE = ("[ccx note: commands] When you run a command with exec_command, print the whole result "
             "(text(JSON.stringify(r))) or at least its exit_code and session_id, not only r.output. No exit_code "
             "means the command is still running: continue it with write_stdin({session_id, chars: ''}) and do not "
             "start the same command again.\n\n")

# Codex runs its commands in Windows PowerShell 5.1 (checked on codex-cli 0.164). Round 5: `Get-Content` without
# -Encoding read a UTF-8 file as the ANSI code page, its Chinese turned to mojibake, the patch context never matched,
# a bash heredoc then failed in PowerShell, and the run gave up after 42 s. Round 5 again: about 10 of 92 `python -c`
# calls hit SyntaxError (PowerShell 5.1 strips inner double quotes), 6-9 pytest calls with a `*` got "not found",
# rg with a double-quoted pattern failed 9 times, `&&` once; here-strings failed more often still.
WINDOWS_SHELL = ("[ccx note: Windows] Your shell is Windows PowerShell 5.1. Files are UTF-8: read them with "
                 "`Get-Content -Encoding UTF8 <file>` (plain Get-Content shows non-ASCII text garbled although the file "
                 "is fine) or with Python. Chain commands with `;` (`&&` does not work here). PowerShell does not expand "
                 "`*` for python or pytest: name the files. Python with quotes, non-ASCII text or several statements "
                 "goes into a temporary .py file that you run; not `python -c`, heredocs (<<'EOF') or here-strings. "
                 "Put rg patterns in single quotes.\n\n")


IMAGE_REFUSED = "Codex rejected or ignored an --image input. Check native image support and the selected files."
_IMAGE = re.compile(r"--image\b|\b(?:images?|input attachments?|(?<!\.)png)\b")
_DERIVED_IMAGE = re.compile(r"\b(?:images?\s+)?(?:cache|thumbnails?|previews?|metadata)\b"
                            r"(?:\s+(?:for|of|from)\b.*)?")
_FILE_SEP = r"(?:\s*[:=]\s*|\s+)"
_INPUT_ACTION = re.compile(
    r"\b(?:attach(?:ing|ments?)?|decod(?:e|ing)|(?:load|open|read|send|upload)(?:ing)?)"
    rf"{_FILE_SEP}(?:(?:the|an?|local|input)\s+)*(?P<label>file{_FILE_SEP})?")
# Mark a whole selected name before parsing. NUL cannot occur in a file path.
_SELECTED = "\0"
_SELECTED_FILE = re.compile(
    rf"(?:{_FILE_SEP})?(?:(?:warning|error){_FILE_SEP})?"
    rf"""(?:(?:the|an?|local|input|file|attachment){_FILE_SEP})*['"`(]?{_SELECTED}""")
_PNG_NAME = re.compile(r"""(?:"[^"]+\.png"|'[^']+\.png'|\S+\.png\b(?!\.\S|[/\\-]))""")
_BARE_FILE = re.compile(r"""(?!['"])(?:[a-z]:[/\\])?[^:"]*?\.([\w-]+)(?=\s|[:!?)]|\.?$)""")
_REJECTION = re.compile(
    # Tie a disabled feature or a text-only continuation to its object.
    # "Image output disabled" and "without image generation" are unrelated.
    r"(?:\b(?:image\s+(?:inputs?|support)|input\s+images?)|--image)\s+(?:(?:is|are|was|were)\s+)?disabled\b|"
    r"\b(?:proceed(?:ing)?|continu(?:e|ing))\s+without\s+(?:the\s+)?(?:input\s+)?images?(?=\s*$|[.!?:])|"
    r"\b(?:unsupported|invalid|unrecognized|unexpected|ignored?|ignoring|skip(?:ped|ping)?|discarded|dropped|"
    r"reject(?:ed|ing)?|refus(?:ed?|ing)|unreadable|missing|failed|failure|unable|cannot|can't|couldn't|(?:can|could)\s+not|"
    r"(?:not|doesn't) (?:be )?(?:found|available|"
    r"supported|allowed|accept(?:ed)?|included|attached|sent|provided|loaded|read|processed|support|open|load|attach|"
    r"decoded?|received?|uploaded|opened)|"
    r"no such file|permission denied|too large|too big|exceeds? the size limit|"
    r"no image support|omitted|discarding)\b", re.I)


def image_names(argv: list[str], cwd: Path) -> re.Pattern[str] | None:
    """Spellings of this launch's attachments, with the most specific first."""
    names = set()
    for flag, arg in zip(argv, argv[1:]):
        if flag == "--image":
            path = Path(arg)
            names.update((path.name, str(path), path.as_posix()))
            if path.is_relative_to(cwd):
                relative = path.relative_to(cwd)
                names.update((str(relative), relative.as_posix()))
    if not names:
        return None
    paths = "|".join(map(re.escape, sorted(names, key=len, reverse=True)))
    # A basename must stand on its own, not be the suffix of another path.
    return re.compile(rf"""(?<![^\s'"`(\[=:])(?:\.[/\\])?(?:{paths})(?=$|[\s'"`)\]:,;!?]|\.(?:\s|$))""", re.I)


def image_event(line: str, expected: dict | None = None, names: re.Pattern[str] | None = None) -> str:
    """Rebuild only the JSONL fields used by ccx, before a live callback, parsing or logging.

    Physical wraps and malformed lines have no safe boundary for a payload. A final message has
    two levels of JSON escaping: remove data only after decoding both, preserving status and IDs.
    """
    from ..images import reply_text, without_data

    try:
        event = loads_deep_safe(line)
    except ValueError:
        # An older CLI can reject the flag before it starts emitting JSON.
        if image_diagnostic(line, names).strip() != IMAGE_REFUSED:
            return ""
        event = {"type": "error", "message": IMAGE_REFUSED}
    if not isinstance(event, dict):
        return ""
    kind = event.get("type")
    item = event.get("item")
    if kind == "item.completed" and isinstance(item, dict) and item.get("type") in ("error", "warning"):
        event, kind = item, item["type"]
    out = {"type": kind}
    if kind == "thread.started":
        sid = event.get("thread_id")
        if not isinstance(sid, str) or without_data(sid) != sid:
            return ""
        out["thread_id"] = sid
    elif kind == codex_log.TURN_DONE:
        used = codex_log.turn_usage(event)
        if used:
            out["usage"] = {"input_tokens": used["input"], "cached_input_tokens": used["cached"],
                            "output_tokens": used["output"]}
    elif kind in ("error", "warning", codex_log.TURN_FAILED):
        # Never copy diagnostic text. Even a short, prefixed message can be a middle or last chunk.
        error = event.get("error")
        fields = [obj.get(key) for obj in (event, error) if isinstance(obj, dict)
                  for key in ("message", "code", "detail")]
        if isinstance(error, str):
            fields.append(error)
        parts = [s for s in fields if isinstance(s, str) and s]
        # A code or detail must not change the end of "Proceeding without images".
        # Also classify the whole diagnostic when the fields split a sentence.
        if len(parts) > 1 and any(image_diagnostic(s, names).strip() == IMAGE_REFUSED for s in parts):
            safe = IMAGE_REFUSED
        else:
            safe = image_diagnostic(" ".join(parts), names).strip()
        if kind == "warning" and safe != IMAGE_REFUSED:
            return ""
        out = {"type": codex_log.TURN_FAILED if kind == codex_log.TURN_FAILED else "error",
               "message": safe or "Codex error"}
    elif kind == "item.completed" and isinstance(item, dict):
        what = item.get("type")
        if what in ("agent_message", "assistant_message"):
            text = item.get("text")
            result = _json_from_text(text) if isinstance(text, str) else None
            if not result:
                return ""
            kept = {}
            for key in ("task_id", "dispatch_id"):
                if key in result:
                    # Only null/empty/absent can be missing. Keep contradictions as an invalid, non-null
                    # value for the common receipt check, without logging arbitrary echoed objects or strings.
                    value = result[key]
                    valid = isinstance(value, str) and (expected is None or value == expected.get(key))
                    kept[key] = value if value in (None, "") or valid and without_data(value) == value else False
            if isinstance(status := result.get("status"), str):
                kept["status"] = status if status in ("done", "partial", "blocked", "failed") else "failed"
            kept.update(reply_text(result))
            if not kept:
                return ""
            out["item"] = {"type": what, "text": json.dumps(kept)}
        elif what == "command_execution":
            # Keep permission-denial evidence, without keeping arbitrary tool output.
            output = str(item.get("aggregated_output") or "").lower()
            refused = next((x for x in DENIED_TEXT if x in output), "")
            code = item.get("exit_code")
            out["item"] = {"type": what, "exit_code": code if type(code) is int else None, "aggregated_output": refused}
        else:
            return ""
    elif kind != "turn.started":
        return ""
    return json.dumps(out) + "\n"


def _png_input(clause: str) -> bool:
    """Only the action's own file counts. An unquoted file label may introduce a path with spaces."""
    for action in _INPUT_ACTION.finditer(clause):
        if _PNG_NAME.match(clause, action.end()):
            return True
        # Stop at the first complete filename. "notes.txt about shot.png" is not the attachment.
        if action["label"] and (name := _BARE_FILE.match(clause, action.end())) and name[1] == "png":
            return True
    return False


def _selected_input(clause: str) -> bool:
    """A selected path is the subject or direct object, not just mentioned nearby."""
    if _SELECTED not in clause:
        return False
    return bool(_SELECTED_FILE.match(clause) or any(
        _SELECTED_FILE.match(clause, match.end())
        for pattern in (_REJECTION, _INPUT_ACTION) for match in pattern.finditer(clause)))


def image_diagnostic(line: str, names: re.Pattern[str] | None = None) -> str:
    """stderr is unframed. Keep only recognized diagnostic categories, never arbitrary lines or continuations."""
    from ..images import without_data
    if names:
        # Recognize the actual path before splitting clauses or guessing extensions.
        # Keep the surrounding words: "metadata for X" and "notes.txt about X"
        # are not failures to upload X. No diagnostic text is returned verbatim.
        line = names.sub(_SELECTED, line.replace(_SELECTED, " "))
    line = without_data(line)
    lower = line.lower().replace("_", " ")
    if "blocked by policy" in lower and "exec command" in lower:
        return "blocked by policy\n"
    # A failure updating a thumbnail cache and a successful input can be reported on the same line.
    for clause in re.split(r"[,;\n]+|[.!?]\s+", line.lower().replace("[image omitted]", "")):
        # Keep the failure and its object together. In "X attached but preview
        # failed", the failure belongs to the preview, not the selected path X.
        for target in _DERIVED_IMAGE.split(clause):
            subject = target.replace("_", " ")
            if _REJECTION.search(subject) or "blocked by policy" in subject:
                if _IMAGE.search(subject) or (_selected_input(target) if names else _png_input(target)):
                    return IMAGE_REFUSED + "\n"
    if "blocked by policy" in lower:
        return "blocked by policy\n"
    lower = line.lower()
    for marker in (*LAUNCH_MARKERS, *DISK_FULL):
        if marker in lower:
            return marker + (": 1223\n" if ": 1223" in lower else "\n")
    category = classify(line)
    if category == "quota":
        from ..quota_signals import parse_reset_time
        at = parse_reset_time(line)
        try:
            when = time.strftime(", try again at %b %d, %Y %I:%M %p", time.localtime(at)) if at else ""
        except (ValueError, OSError, OverflowError):
            when = ""
        return "usage limit reached" + when + "\n"
    return {"auth": "not logged in\n", "model": "unsupported model\n"}.get(category, "")


def parse_codex(stdout: str, stderr: str, rc: int, last_file: Path | None) -> Outcome:
    out = Outcome(ok=False)
    turns = []                       # what each finished turn used; {} for one whose usage cannot be read
    last_agent_msg, errors = "", []
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = loads_deep_safe(line)
        except ValueError:
            continue
        t = ev.get("type", "")
        if t == "thread.started":
            out.session_id = ev.get("thread_id")
        elif (used := codex_log.turn_usage(ev)) is not None:
            turns.append(used)
        elif t == "item.completed":
            item = ev.get("item") or {}
            if isinstance(item, dict) and item.get("type") in ("agent_message", "assistant_message"):
                last_agent_msg = item.get("text") or last_agent_msg
        elif t in (codex_log.TURN_FAILED, "error"):
            err = ev.get("error")
            msg = ev.get("message") or (err.get("message") if isinstance(err, dict) else err) or json.dumps(ev)
            errors.append(str(msg))
    if {} not in turns:              # else out.usage stays {}: unknown, not the part that could be read (#1564)
        tot = {k: sum(u[k] for u in turns) for k in ("input", "cached", "output")}
        out.usage = usage_dict(fresh=tot["input"] - tot["cached"], cached=tot["cached"], out=tot["output"])
    if last_file is None and (IMAGE_REFUSED in errors or IMAGE_REFUSED in stderr.splitlines()):
        # A successful text answer (even with exit code zero) cannot satisfy an explicitly refused image.
        out.kind, out.error = "image_refused", IMAGE_REFUSED
        if not turns:
            out.usage = {}
        return out
    text = ""
    if last_file and last_file.exists():
        text = decode_output(last_file.read_bytes()).strip()     # UTF-8, else the locale's code page (#335)
    text = text or last_agent_msg
    out.raw_text = text
    out.result = _json_from_text(text)
    joined = " ".join(errors[-3:] + [stderr[-500:]])
    out.auth_problem = match_hint(joined, AUTH_HINTS) is not None and out.result is None
    out.ok = rc == 0 and out.result is not None
    if out.ok and not turns:
        out.usage = {}               # it answered, so it used something, but no finished turn says how much
    if not out.ok:
        out.error = (errors[-1] if errors else stderr.strip()[-800:]) or f"exit code {rc}"
        out.kind = classify(" ".join(errors) + " " + stderr)
        if out.kind == "quota":
            from ..quota_signals import parse_reset_time     # #1190: None for any wording it does not know
            for msg in (*reversed(errors), stderr[-500:]):    # newest first; only errors that are themselves quota
                if classify(msg) == "quota":
                    out.retry_after = parse_reset_time(msg)
                    if out.retry_after:
                        break
    if errors and login_refused(errors[-1]) and (rc != 0 or not text):      # else it answered after that error
        out.logged_out()
    return out


# ---- accounting for sub-runs (from delegate.py)
# `codex exec resume` reports the session's running total when a turn completes, not the turn's own usage
# (codex-cli 0.164, checked against the rollout's last_token_usage 2026-10-23). Count only the growth.
def _codex_total(u: dict) -> dict:
    return {"input": u.get("input_tokens", 0) + u.get("cached_input_tokens", 0),
            "cached": u.get("cached_input_tokens", 0), "output": u.get("output_tokens", 0)}


def _codex_growth(total: dict, before: dict) -> dict:
    d = {k: max(0, total[k] - before.get(k, 0)) for k in total}
    return usage_dict(fresh=max(0, d["input"] - d["cached"]), cached=d["cached"], out=d["output"])


def _add_children(usage: dict, session: str, since: float, kids: dict, unread: list | None = None, home: Path | None = None) -> dict:
    """Add what the session's own multi_agent children used since `since`: their tokens are not in its
    turn.completed. `kids` keeps each child's counted total, so a resumed session counts only the growth. Children
    whose usage cannot be read (#1564) go to `unread`: the sum is then only a known lower bound."""
    from ..usage import codex_children
    try:
        found = codex_children(session, since - 5, home, unread=unread)
    except Exception:  # noqa: BLE001 — accounting must never break a run
        if unread is not None:
            unread.append(session)
        return usage
    out = dict(usage)
    for child, tot in found.items():
        g = _codex_growth(tot, kids.get(child, {}))
        for k in ("input_tokens", "cached_input_tokens", "output_tokens"):
            out[k] = out.get(k, 0) + g.get(k, 0)
        kids[child] = tot
    return out


def _session_total(a: dict, previous: dict | None = None) -> dict | None:
    """The CLI records a session total even for a provider alias or a lost agent name (#1482).
    Only old ordinary Codex attempts stored it as usage. Recovered usage is per attempt."""
    total = a.get("codex_total")
    if not total:
        usage = a.get("usage")
        if a.get("recovered") or a.get("agent") != "codex" or not isinstance(usage, dict) or not usage:
            return None
        if not all(_valid_count(usage.get(k, 0)) for k in ("input_tokens", "cached_input_tokens", "output_tokens")):
            return None
        total = _codex_total(usage)
    return _checked_total(total, previous)


def _valid_count(value: object) -> bool:
    return type(value) in (int, float) and 0 <= value <= sys.float_info.max


def _checked_total(total: object, previous: dict | None = None) -> dict | None:
    """Use one cumulative reading in recovery, repair and resume, or none of it."""
    if not isinstance(total, dict) or "input" not in total:
        return None
    counts = {key: total.get(key, 0) for key in ("input", "cached", "output")}
    if not all(_valid_count(v) for v in counts.values()):
        return None
    # A stale or partial snapshot must not make the next turn pay twice for the same tokens.
    if previous and any(counts[key] < previous.get(key, 0) for key in counts):
        return None
    # Each input is either cached or fresh. The cached part cannot grow faster than their sum.
    if previous and counts["cached"] - previous.get("cached", 0) > counts["input"] - previous.get("input", 0):
        return None
    return counts if counts["cached"] <= counts["input"] else None


def _codex_seen(prev: dict | None) -> dict:
    """Running totals of the Codex sessions an earlier run used."""
    seen = {}
    for a in (prev or {}).get("attempts", []):
        if isinstance(a, dict) and isinstance(sid := a.get("session_id"), str) and sid:
            if (total := _session_total(a, seen.get(sid))) is not None:
                seen[sid] = total
    return seen


# Model arguments (#1081, security.allowed_models): `-m <model>` / `--model <model>` (also -mX, --model=X) and the
# override `-c model=<model>` / `--config model=<model>` (also --config=model=X, -cmodel=X); only the key `model`
# itself (not model_provider, model_reasoning_effort or agents.default_subagent_model). Checked 2026-12-12 against
# codex-cli 0.177.3 `codex --help`, `codex exec --help` and `codex exec resume --help` (all list -m, --model and
# -c, --config). A model set by a profile (-p) or in config.toml is not read.
MODEL_ARGS = finder(long=("--model",), short=("-m",), config=("-c", "--config"), key="model")

# What Codex sets for the commands it runs (codex-cli 0.164, checked on a real run 2026-10-25: also
# CODEX_VERSION and CODEX_APPLY_PATCH_PRESERVE_LINE_ENDINGS). Not any CODEX_*: people set CODEX_HOME,
# CODEX_SQLITE_HOME or the installer's CODEX_INSTALL_DIR for good, and then a plain terminal looked like Codex.
RUN_VARS = ("CODEX_THREAD_ID", "CODEX_SESSION_ID", "CODEX_TOOL_CALL_ID", "CODEX_CI", "CODEX_SANDBOX",
            "CODEX_SANDBOX_NETWORK_DISABLED")

def _app_server(argv: list[str], env: dict, method: str, params: dict | None = None) -> dict:
    """The "result" of one question to `codex app-server`, the program's own JSON interface (one object a line, no
    "jsonrpc" field). No model is asked. ValueError with what it says when it refuses."""
    def answer(line: str) -> dict | None:
        try:
            got = loads_deep_safe(line)
        except ValueError:
            return None
        return got if isinstance(got, dict) and got.get("id") == 2 else None
    lines = converse([*argv, "app-server"], [
        {"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "ccx", "title": "ccx", "version": "1"}}},
        {"method": "initialized"}, {"id": 2, "method": method, **({"params": params} if params is not None else {})}],
        answer, env=env, timeout=ASK_TIMEOUT)
    got = (answer(lines[-1]) if lines else None) or {}
    if isinstance(got.get("error"), dict):
        raise ValueError(str(got["error"].get("message") or "error"))
    return got["result"] if isinstance(got.get("result"), dict) else {}


def ask_quota(argv: list[str], env: dict) -> list[dict]:
    """account/rateLimits/read asks the service for the quota. Seen with codex-cli 0.177.3 (logged in, about 4 s) and
    0.179.0 (logged out: an error). The answer's plan and account id are not kept."""
    limits = _app_server(argv, env, "account/rateLimits/read").get("rateLimits")
    if not isinstance(limits, dict):
        raise ValueError("no quota in its answer")
    out, paid = [], codex_log.paid_overflow(limits)
    for name in ("primary", "secondary"):
        w = limits.get(name)
        if w is None:
            continue
        if not isinstance(w, dict) or type(w.get("usedPercent")) not in (int, float):
            raise ValueError("a quota window it does not give the use of")
        out.append({"window": name, "used": w["usedPercent"] / 100, "resets_at": w.get("resetsAt"),
                    "window_minutes": w.get("windowDurationMins"), **({} if paid is None else {"paid": paid})})
    return out


def ask_models(argv: list[str], env: dict) -> dict[str, bool]:
    """model/list, {name: whether its model picker shows it}. Shape from openai/codex, app-server-protocol
    (ModelListResponse, read 2026-12-22); not run against a real account yet."""
    out: dict = {}
    cursor = None
    for _ in range(5):                     # pages: one is the rule
        got = _app_server(argv, env, "model/list", {"limit": 200, "includeHidden": True, **({"cursor": cursor} if cursor else {})})
        for m in got["data"] if isinstance(got.get("data"), list) else ():
            if isinstance(m, dict) and isinstance(m.get("model"), str):
                out[m["model"]] = not m.get("hidden")
        cursor = got.get("nextCursor")
        if not cursor:
            break
    return out


def mcp_servers() -> dict:
    try:
        got = tomllib.loads((codex_home() / "config.toml").read_text(encoding="utf-8")).get("mcp_servers")
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


ADAPTER = Adapter(
    name="codex", vendor="openai", support="official", tested_version="0.164.0",
    build=codex_invocation, parse=parse_codex,
    login_argv=("login", "status"), home=codex_home,
    mcp_servers=mcp_servers, mcp_remove=("mcp", "remove"),      # ends with 0 for a name it does not have (0.180.0)
    session_files="<CODEX_HOME>/sessions/YYYY/MM/DD/rollout-*.jsonl (session_meta has cwd and, for its own "
                  "sub-agents, the parent thread)",
    context="ccx.context_share:CODEX",
    takeover="ccx.agents.takeover_codex:READER",
    sessions="ccx.agents.sessions_codex:SESSIONS",
    context_file="AGENTS.md", start_hook="config.toml [hooks] SessionStart (trust once in /hooks)",
    permissions='-c sandbox_mode="read-only" | --sandbox workspace-write (config [permissions.codex])',
    can_lead=True, can_work=True, can_resume=True, builtin_subagents=True, quota_readable=True, quota_source="codex_sessions",
    ask_quota=ask_quota, ask_models=ask_models, paid_where="chatgpt.com/codex/settings/usage",
    live_cost=True, usage_live="session", home_env="CODEX_HOME", ended=ends_with(codex_log.TURN_DONE, codex_log.TURN_FAILED),
    turn_hook=False, model_args=MODEL_ARGS, stand_in="ccx.agents.standin_codex:TOOL",
    repo_files=(".codex/config.toml", ".codex/hooks.json", ".codex/rules"), repo_files_off=True,
    services=("https://chatgpt.com", "https://api.openai.com"),
    label="Codex", long_wait={"tool_timeout_sec": 660},        # 60 without it (docs, 2026-12-22)
    login_files=("auth.json",), login_how=("codex login",),
    lead_env=RUN_VARS, session_env=("CODEX_THREAD_ID", "CODEX_SESSION_ID"),
)
