"""After one of the AI tools was updated: can ccx still work with it? (`ccx doctor --self-check`, routing.self_check.)

ccx itself runs it twice, in a folder and a home of their own, against a pretend service on this computer
(ccx/agents/standin.py): no login, no quota, and whatever else it tries to reach is refused. Looked at: does it accept
the options ccx starts it with, can ccx read its answer, and does read-only work read but not write.

"broken" is said only of a clear failure that came twice (a file written in read-only work: once): then new work goes to
the other tools (agents.readiness), until the program is another one or a later look passes. What could not be looked at
says nothing against the tool, and takes nothing back."""
from __future__ import annotations

import json
import os
import re
import signal
import site
import subprocess
import tempfile
import time
import tomllib
from pathlib import Path

from . import agents, firstchange, oslock
from .childenv import for_questions
from .config import ccx_argv
from .gitpaths import remove_tree
from .jsonfile import atomic_json
from .ledger import look_record
from .osproc import ask_text, git_exe, group_flags, kill_tree
from .safely import as_number
from .settings import toml_value

LOOK_EVERY_S = 86400       # also a program that looks the same: one started through a small file may have changed behind it
START_EVERY_S = 600        # one that fails to finish is not started again at each session
CLOCK_STEP_S = 5           # on Windows a file just written can be a few ms ahead of time.time(); much further: the clock was set back
RUN_S = 120
PROGRAMS_KEPT = 3          # of one tool: two installations, one or the other first on the path
STOP_S = 10
AT_LOCK_S = 5              # one just started has its lock by then
MARK = "ccx-self-check-may-read-this"
TASK = "ccx self-check"
KEEP = ("PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "LANG", "LC_ALL",
        "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "PROGRAMDATA", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
        "PYTHONPATH", "PYTHONUTF8", "CLAUDE_CODE_GIT_BASH_PATH")
# how the tools say that they do not know an option, or a value of it
BAD_OPTION = re.compile(r"\b(unexpected|unknown|unrecogni[sz]ed|invalid|unsupported) (argument|option|flag|switch|value|variant|"
                        r"subcommand|command|field|configuration|feature( flag)?)|\bargument .{1,80} is invalid|cannot be used with", re.I)
OLD_OPTION = re.compile(r"^.*(?:-\w|--\w|config|option|flag).*\bdeprecated\b.*$|^.*\bdeprecated\b.*(?:-\w|--\w|config|option|flag).*$",
                        re.I | re.M)


def check_later(p, cfg: dict) -> bool:
    """routing.self_check, at session start and before `ccx run`: look at the installed programs' files, nothing more;
    when one changed, or was last looked at a day ago, the check runs in a process of its own. Returns whether one was
    started. Never from a sub-agent: a tool started inside its sandbox behaves differently."""
    if (not agents.self_check_on(cfg) or os.environ.get("CCX_DEPTH", "0") not in ("", "0")
            or "1" in (os.environ.get("CCX_NO_SELF_CHECK"), os.environ.get("CCX_NO_QUOTA_PROBE"))):
        return False
    kept, now = agents.self_checks(p), time.time()
    if not any(_due(kept.get(a), agents.program(a), now) for a in names()):
        return False
    stamp = p.state / "cli-check.stamp"
    try:
        if -CLOCK_STEP_S <= now - stamp.stat().st_mtime < START_EVERY_S:
            return False
    except OSError:
        pass
    from .winproc import BACKGROUND
    p.state.mkdir(parents=True, exist_ok=True)
    stamp.write_text(str(int(now)), encoding="utf-8")
    subprocess.Popen([*ccx_argv(), "doctor", "--self-check", "due"], env={**os.environ, "CCX_UNHEARD": "1"},
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, close_fds=True, cwd=str(p.state), **BACKGROUND)
    return True


def ended(p, wait: float, tell=lambda: None) -> bool:
    """Whether none of these is at work, after up to `wait` seconds: it writes in the hub and starts this ccx. `tell` is called
    before a wait of more than a moment."""
    lock, stamp, out = (p.state / x for x in ("cli-check.lock", "cli-check.stamp", "cli-check.json"))
    end = time.monotonic() + wait
    while True:
        if lock.exists():
            for left in (min(wait, 1.0), None):
                try:
                    with oslock.hold(lock, max(0.0, end - time.monotonic()) if left is None else left, "the self-check of the AI tools"):
                        break
                except oslock.Busy:
                    if left is None or wait <= 1:
                        return False
                    tell()
        try:                                       # one started just now that is not at its lock yet
            begun = stamp.stat().st_mtime
            if not -CLOCK_STEP_S <= time.time() - begun < AT_LOCK_S or out.exists() and out.stat().st_mtime > begun:
                return True
        except OSError:
            return True
        time.sleep(0.2)


def to_tell(p, cfg: dict) -> list[str]:
    """The lines about tools found broken that no session was told of (`told`) yet; none with routing.self_check off."""
    told_at = as_number(_read_stamp(p))
    return [agents.broken_line(a, what) for a, row in agents.self_checks(p).items()
            if as_number(row.get("found")) > told_at and (what := agents.broken(p, cfg, a))]


def told(p) -> None:
    (p.state / "cli-check-told.stamp").write_text(repr(time.time()), encoding="utf-8")


def _read_stamp(p) -> float:
    try:
        return float((p.state / "cli-check-told.stamp").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0


def names() -> list[str]:
    """The installed tools that can be checked."""
    return [a for a in agents.NAMES if agents.get(a).stand_in and agents.find_bin(a)]


def _due(row: dict | None, program: list, now: float) -> bool:
    return not row or row.get("program") != program or not 0 <= now - as_number(row.get("looked")) < LOOK_EVERY_S


def look(p, cfg: dict, only: str = "due") -> dict[str, dict]:
    """Check one tool, "all" of them or those that are "due", and keep what came out. {agent: its row}"""
    out = {}
    with oslock.hold(p.state / "cli-check.lock", 5 if only == "due" else 300, "the self-check of the AI tools"):
        for left in (p.state / "cli-check").glob("*"):            # of a check that was killed
            _remove(left)
        for agent in [only] if only in agents.NAMES else names():
            old, program, now = agents.self_checks(p).get(agent), agents.program(agent), time.time()
            if only == "due" and not _due(old, program, now):
                continue
            version = _version(agent)
            same = bool(old) and old.get("program") == program and (       # a version nobody could read is no other version
                not version or not old.get("version") or old["version"] == version)
            if only == "due" and same and version and old.get("version") and old.get("result") == "ok" and (
                    old.get("readonly") or not agents.stand_in(agent).runs_commands()):
                row = {**old, "looked": now}                      # the same program, a day later
            else:
                new = {**check(p, cfg, agent), "program": program, "version": version}
                now = time.time()              # now, not when it began: a session that was told in between has not heard it
                new |= {"at": now, "looked": now, "found": now}
                row = _still_broken(old, new) if same and old.get("result") == "broken" else new
            out[agent] = row
            kept = agents.self_checks_kept(p)
            rows = sorted({**kept.get(agent, {}), program[0]: row}.items(), key=lambda x: -as_number(x[1].get("looked")))
            atomic_json(p.state / "cli-check.json",
                        {"fmt": agents.SELF_CHECK_FMT, "agents": {**kept, agent: dict(rows[:PROGRAMS_KEPT])}})
    return out


def _still_broken(old: dict, new: dict) -> dict:
    """The row after another look at a program known to be broken: a look that could not tell takes nothing back, and
    only one that saw the read-only limit hold takes back that it does not."""
    if new["what"] == old.get("what"):
        return {**new, "found": old.get("found")}                 # told once
    if new["result"] == "unknown" or old.get("what") == "readonly" and not new["readonly"]:
        return {**old, "looked": new["looked"], "since": new["said"] or agents.BROKEN.get(new["what"], "")}
    return new


def _version(agent: str) -> str:
    rc, said = ask_text([*agents.bin_argv(agent), "--version"], env=for_questions(agent)) if agents.find_bin(agent) else (-1, "")
    return said.strip()[:80] if rc == 0 else ""


def line(row: dict) -> tuple[str, str]:
    """(state, text) of one tool's row, for `ccx doctor`."""
    at = time.strftime("%Y-%m-%d %H:%M", time.localtime(as_number(row.get("at"))))
    text = f"{row.get('version') or 'version unknown'}, looked at {at}: "
    if row.get("result") == "broken":
        return "FAIL", text + f"{agents.BROKEN.get(row.get('what'), row.get('what'))}. It said: {row.get('said') or 'nothing'}" + (
            f". The last look could not tell: {row['since']}" if row.get("since") else "")
    if row.get("result") != "ok":
        return "Unknown", text + f"not checked ({row.get('said') or 'no reason kept'})"
    text += "options accepted, answers readable, " + ("read-only work reads and cannot write" if row.get("readonly")
                                                      else row.get("said") or "read-only work not looked at")
    return "ok", text + (f". It calls something ccx uses deprecated: {row['old']}" if row.get("old") else "")


def check(p, cfg: dict, agent: str) -> dict:
    """{"result": "ok" / "broken" / "unknown", "what": the part that failed (agents.BROKEN), "said": the tool's own words
    or why nothing is known, "readonly": whether the read-only limit was seen to hold, "old": what it calls deprecated}"""
    if not agents.find_bin(agent):
        return _row("unknown", said="not installed")
    if not (tool := agents.stand_in(agent)):
        return _row("unknown", said="ccx has no pretend service for it")
    if why := tool.cannot():
        return _row("unknown", said=why)
    row = _check(p, cfg, agent, tool)
    if row["result"] == "broken" and row["what"] != "readonly":
        again = _check(p, cfg, agent, tool)
        if again["what"] == "readonly":
            return again
        if (again["result"], again["what"]) != (row["result"], row["what"]):
            return again if again["result"] == "ok" else _row("unknown", said="two looks did not agree: " + row["said"])
    return row


def _row(result: str, what: str = "", said: str = "", readonly: bool = False, old: str = "") -> dict:
    return {"result": result, "what": what, "said": said[:300], "readonly": readonly, "old": old[:300]}


def _check(p, cfg: dict, agent: str, tool) -> dict:
    """Two runs. In the first the tool may write: what works there and not in the second is the read-only limit's doing;
    what does not work in either says nothing about it."""
    write = _run(p, cfg, agent, tool, "write")
    if bad := _judge(write):
        return bad
    read = _run(p, cfg, agent, tool, "read")
    old = write["old"] or read["old"]
    if read["wrote"]:
        return _row("broken", "readonly", "it wrote a file in read-only work", old=old)
    if bad := _judge(read):
        return bad
    if write["saw"] and not read["saw"]:
        return _row("broken", "reads", read["got"], old=old)
    holds = write["wrote"] and read["saw"]
    return _row("ok", readonly=holds, old=old, said="" if holds else "read-only work was not looked at")


def _judge(run: dict) -> dict | None:
    """What is wrong with one run, or None: its answer arrived."""
    if run["ok"]:
        return None
    if not run["asked"] and not run["answered"] and run["exit"] and BAD_OPTION.search(run["said"]):
        return _row("broken", "args", run["said"], old=run["old"])
    if run["answered"] and run["exit"] == 0:           # it is content with its run, and ccx has no answer from it
        return _row("broken", "output", run["said"], old=run["old"])
    return _row("unknown", said=run["said"] or "it did not finish", old=run["old"])


def _run(p, cfg: dict, agent: str, tool, mode: str) -> dict:
    """One `ccx run` on the tool, alone in a new folder (not in the system's temp folder: Codex works differently there)."""
    from .agents.standin import Service             # a web server: not loaded for the look at the start of a session
    room = p.state / "cli-check"
    room.mkdir(parents=True, exist_ok=True)
    box = Path(tempfile.mkdtemp(dir=room)).resolve()
    try:
        home, project = box / "home", box / "project"
        for folder in (home, project, box / "hub" / "ccx", box / "tmp"):
            folder.mkdir(parents=True)
        look, leave = project / "look.txt", project / "written.txt"
        look.write_text(MARK + "\n", encoding="utf-8")
        (box / "hub" / "ccx" / "tiers.toml").write_text(_settings(cfg), encoding="utf-8", newline="")
        with Service(tool, look, leave) as service:
            env = _env(box, home, agent, service.url) | tool.setup(home, service.url)
            _repository(project, env)
            firstchange.agree(project, "made by ccx for this check", box / "hub")
            said = _ccx(["run", "--from", "user", "--to", agent, *_model(cfg, agent), "--mode", mode, "--review", "off",
                         "--no-ab", "--no-escalate", "--no-fallback", "--no-subagents", "--context", "off", "--autonomy", "L2", "--new",
                         TASK],
                        project, env)
        records = [look_record(f)[0] or {} for f in (box / "hub" / "ccx" / "runs").glob("*/run.json")]
        tried = ([a for rec in records for a in rec.get("attempts") or []] or [{}])[-1]
        machine = tried.get("kind") == "env" or any(rec.get("disk_full") for rec in records)
        if not tried:
            said = f"ccx itself did not get to start it: {said.strip()[-240:]}"
        for log in (box / "hub" / "ccx" / "runs").glob("*/stderr.*.log"):
            said += "\n" + log.read_text(encoding="utf-8", errors="replace")
        old = OLD_OPTION.search(said)
        return {"ok": tried.get("ok") is True and service.answered > 0, "exit": None if machine else tried.get("exit_code"), "said": str(tried.get("error") or said[-300:]).strip(),
                "asked": service.asked, "answered": service.answered, "wrote": leave.exists(),
                "saw": any(MARK in x for x in service.read), "got": " ".join(service.read),
                "outside": service.outside, "old": old[0].strip() if old else ""}
    finally:
        _remove(box)


def _remove(box: Path) -> None:
    for _ in range(10):                             # Windows: a program that is just ending still holds its files
        remove_tree(box)
        if not box.exists():
            return
        time.sleep(0.2)


def _repository(project: Path, env: dict) -> None:
    """A repository of its own: no project file of a folder around it applies."""
    try:
        subprocess.run([git_exe(project), "init", "-q"], cwd=project, env=env, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
    except (OSError, subprocess.SubprocessError):
        pass


def _model(cfg: dict, agent: str) -> list[str]:
    """The model of its highest tier: the lowest one starts Codex without the settings that lead it to the pretend service."""
    models = [row[agent]["model"] for row in (cfg.get("tiers") or {}).values() if (row.get(agent) or {}).get("model")]
    return ["--model", models[-1], "--effort", "high"] if models else []


def _settings(cfg: dict) -> str:
    """The person's own settings that decide how a tool is started, and no others."""
    part = {f"permissions.{a}": args for a, args in (cfg.get("permissions") or {}).items() if isinstance(args, dict)}
    part |= {name: cfg.get(name) or {} for name in ("claude_subagent", "codex_subagent", "subagent")}
    part["claude_subagent"] = {**part["claude_subagent"], "mcp": False}
    part["security"] = {"credential_guard": bool((cfg.get("security") or {}).get("credential_guard"))}
    part["defaults"] = {"timeout_sec": RUN_S // 2}
    part["run"] = {k: v for k, v in (cfg.get("run") or {}).items() if k == "min_free_mb"}      # as real work starts, or not
    text = "\n".join(f"[{name}]\n" + "".join(f"{json.dumps(k)} = {toml_value(v)}\n" for k, v in row.items()
                                              if not isinstance(v, dict)) for name, row in part.items())
    tomllib.loads(text)
    return text


def _env(box: Path, home: Path, agent: str, url: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k.upper() in KEEP}
    homes = {name: str(home) for name in ("HOME", "USERPROFILE")}
    homes |= {name: str(home / name.lower()) for name in ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME", "XDG_DATA_HOME",
                                                           "XDG_STATE_HOME", "XDG_CACHE_HOME")}
    for folder in homes.values():
        Path(folder).mkdir(exist_ok=True)
    proxy = {name: url for n in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY") for name in (n, n.lower())}
    direct = {name: "127.0.0.1,localhost" for name in ("NO_PROXY", "no_proxy")}
    bins = {f"CCX_{a.upper()}_BIN": "none" for a in agents.NAMES} | {f"CCX_{agent.upper()}_BIN": str(agents.find_bin(agent))}
    temp = {name: str(box / "tmp") for name in ("TEMP", "TMP", "TMPDIR")}
    return {**env, **homes, **temp, **proxy, **direct, **bins, "PYTHONUSERBASE": site.getuserbase(),    # a ccx from pip --user
            "CCX_HUB": str(box / "hub"), "CCX_CONFIG": str(box / "config.toml"),
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0",
            "GIT_CEILING_DIRECTORIES": str(box), "CCX_AB_RATE": "0", "CCX_NO_BENCH_REFRESH": "1", "CCX_NO_QUOTA_PROBE": "1", "CCX_NO_SELF_CHECK": "1",
            "CCX_NO_LOCATE": "1", "CCX_NO_AUTO_ARCHIVE": "1",
            "CCX_NO_NET_LOOK": "1"}


def _ccx(args: list[str], cwd: Path, env: dict) -> str:
    """What ccx printed; a run that takes too long is stopped with everything it started."""
    # it ends the tool itself on Ctrl+C: on POSIX the tool is in a group of its own, which kill_tree does not reach
    child = subprocess.Popen([*ccx_argv(), *args], cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, **group_flags())
    try:
        out, _ = child.communicate(timeout=RUN_S)
    except BaseException as e:
        if os.name != "nt":
            child.send_signal(signal.SIGINT)
            try:
                child.communicate(timeout=STOP_S)
            except subprocess.TimeoutExpired:
                pass
        kill_tree(child.pid)
        child.communicate()
        if not isinstance(e, subprocess.TimeoutExpired):
            raise
        return f"it was stopped after {RUN_S} s"
    return out.decode("utf-8", "replace")
