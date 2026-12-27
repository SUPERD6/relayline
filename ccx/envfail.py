"""When a run failed because of the machine, not the task: a process that could not be started, a full disk, a sandbox
prompt that was cancelled (kind `env`). How it is told from the CLI's own output, and what the person is told to fix."""
from __future__ import annotations

import re

from . import gitconfig
from .cliparts import CANNOT_READ
from .prompts import is_policy_line


# Environment failures: the agent CLI could not start a process on this machine. Seen on Windows (2026-10-29
# new-user walkthrough, codex-cli 0.164): "orchestrator_helper_launch_canceled: ShellExecuteExW failed to launch setup
# helper: 1223" (1223 = the operation was cancelled, e.g. a UAC prompt), and CreateProcessWithLogonW error 267 (the
# folder name is invalid). Matched only on an attempt that already failed (blocked / failed / an error), and only in
# the CLI's own stderr / error, never in the sub-agent's summary: a task *about* CreateProcess that a cheap model
# fails must still climb. Only the launcher's own markers count; a generic "CreateProcess ... failed" (one command
# the model picked that could not start, say a missing `rg`) is the model's problem and still climbs.
# A full disk is the one plain error among them: every other rung would meet it too.
DISK_FULL = ("no space left on device", "disk quota exceeded", "disc quota exceeded",      # ENOSPC, EDQUOT (macOS: Disc)
             "[winerror 112]", "not enough space on the disk")            # Windows, as Python and as Rust print it
OFFLINE = "no network on this computer"      # ccx looked itself (ccx/netlook.py): no tool's service could be reached
ENV_MARKERS = ("shellexecuteexw", "createprocesswithlogonw", "orchestrator_helper_launch",
               "failed to launch setup helper",
               *DISK_FULL,
               "ccx launch failed",      # runners.execute: the agent's own process could not be started (#585: WinError 206)
               "ccx launch refused",     # runners.execute: a .cmd shim would hand cmd.exe text it re-interprets (#713, `!` #729) or a line past its length limit (#728)
               CANNOT_READ.lower())      # a newer release says it in another form: another model of the same CLI, too


def env_failure(status: str | None, ok: bool, kind: str | None, *texts: str | None) -> str | None:
    """The line of the CLI's own output (stderr, its error) that shows a failed attempt was the machine's doing (see
    ENV_MARKERS), else None. A successful attempt that merely mentions such words is never one."""
    if not ((not ok and kind == "error") or status in ("blocked", "failed")):
        return None
    for text in texts:
        for line in (text or "").splitlines():
            # "exec_command failed: CreateProcess { ... `cmd` rejected: blocked by policy }" (or "... `rg x` rejected:
            # policy forbids commands starting with `rg`") is the sandbox's policy saying no, not a process that could
            # not start. "Rejected(" alone is no such refusal (2026-10-31 eval pg1, codex-cli 0.164.0: the launcher's
            # own failure comes wrapped the same way, 'CreateProcess { message: "Rejected(\"Failed to create unified
            # exec process: orchestrator_helper_launch_canceled: ShellExecuteExW failed to launch setup helper:
            # 1223\")" }'; skipping every "Rejected" let 13 units climb and be resumed)
            if is_policy_line(line) or _POLICY_SHAPE.search(line):
                continue
            # the refused command's own text is the model's words (`rg CreateProcessWithLogonW src`): never a marker
            hit = _ENV_RE.search(_QUOTED_CMD.sub("``", line))
            if hit:
                # a long router line (timestamp, CreateProcess wrapper) would lose its error code at 240 characters:
                # keep from just before the launcher's own words, so "... setup helper: 1223" survives. Located on
                # the line itself (case-insensitive regex), not on a lower-cased copy whose length may differ
                found = _ENV_RE.search(line.strip())
                line = line.strip()
                start = max(0, found.start() - 60) if found and len(line) > 240 else 0
                return line[start:start + 240]
    return None


_ENV_RE = re.compile("|".join(re.escape(m) for m in ENV_MARKERS), re.IGNORECASE)
_QUOTED_CMD = re.compile(r"`[^`\n]*`")
_POLICY_SHAPE = re.compile(r"`\s*rejected:\s", re.IGNORECASE)    # "`<command>` rejected: <the policy's reason>"
# 1223 = Windows' ERROR_CANCELLED; named only as the launcher's code ("... setup helper: 1223", "ShellExecuteExW
# failed: 1223": after a colon, on a line with a launcher marker), never a date, run id or timestamp holding it
_UAC_CODE = re.compile(r":\s*1223(?![\w.])")


def disk_full(err: str | None) -> bool:
    return any(m in (err or "").lower() for m in DISK_FULL)


def env_cause(err: str | None, agent: str | None = "codex") -> str:
    """The receipt's name for a known environment failure ("" when ccx knows no name for it): a full disk, or Codex's
    sandbox setup helper cancelled (orchestrator_helper_launch_canceled / "setup helper: 1223", Windows' "the operation
    was cancelled by the user"), i.e. its elevation (UAC) prompt was cancelled. Those are Codex's own launcher words,
    so other agents get no such name (the hint, needs_lead and `ccx ui` agree on this)."""
    err = err or ""
    if disk_full(err):
        return "the disk, or this user's disk quota, is full"
    if err.startswith(OFFLINE):
        return "this computer has no network: no AI tool's service could be reached"
    if err.startswith(CANNOT_READ):
        return "ccx does not know the form in which this version of the tool answers"
    if agent != "codex" or not ("launch_canceled" in err.lower() or (_UAC_CODE.search(err) and _ENV_RE.search(err))):
        return ""
    return "sub-agent environment problem: sandbox authorization was cancelled (Windows error 1223)"


def env_hint(record: dict) -> str:
    agent, rid = record.get("to") or "the agent", record["run_id"]
    if record.get("git_held") and record.get("ephemeral"):          # one shot, as `ccx ask`
        return (f"first a person {gitconfig.way_out(record)}; after that ask again: a one-shot run is not "
                "resumed" + ("; what it answered is in the summary" if record.get("attempts") else ""))
    if record.get("git_held") and not record.get("attempts") and not record.get("review_of"):   # #1681: nothing ran yet
        return (f"no sub-agent was started and nothing was changed; first a person {gitconfig.way_out(record)}; after "
                f"that `ccx resume {rid}{' --env-fixed' if gitconfig.not_kept(record) else ''}` starts it, with what "
                "this run was asked")
    if record.get("git_held"):
        return ("the sub-agent's own answer is in the summary, its work is where it left it and nothing checked it; "
                f"first a person {gitconfig.way_out(record)}; after that "
                f"`ccx resume {rid}{' --env-fixed' if gitconfig.not_kept(record) else ''}` goes on and checks it, or "
                f"`ccx verify {rid} --ok 1|0` says what came of it")
    if record.get("disk_full"):                 # #1876: found by ccx itself, not said by the sub-agent
        ran, one_shot = record.get("attempts"), record.get("ephemeral")
        said = "its own answer is in the summary" if record.get("result") else "its answer never came"
        files = "" if record.get("mode") != "write" else ", the files it wrote are where it left them"
        unchecked = ("ccx's check and review of it are not complete" if record.get("check") or record.get("review") else
                     "nothing checked it")
        return ((f"the disk was full when the sub-agent ended: {said}{files}, and {unchecked}"
                 if ran else "the disk was full, and no sub-agent was started") +
                ". Free space where this folder, the hub and the temp folder are; after that " +
                ("ask again: a one-shot run is not resumed" if one_shot else
                 f"`ccx resume {rid} --env-fixed` " + (
                     f"goes on and checks it, or `ccx verify {rid} --ok 1|0` says what came of it" if ran else
                     "starts it, with what this run was asked")))
    if record.get("offline"):                   # as above
        return ("the connection was lost and ccx could reach no AI tool's service, so it did not go on with another one: "
                "they would fail the same way" + (". The files it wrote are where it left them" if
                                                  record.get("mode") == "write" else "") +
                ". Once the network is back, " + ("ask again: a one-shot run is not resumed" if record.get("ephemeral") else
                                                  f"`ccx resume {rid} --env-fixed` goes on"))
    why = record.get("env_error") or "a process could not be started"
    if why.startswith(CANNOT_READ):
        return (f"{agent} ran and ended, but {why}. What it did is where it left it, not checked or "
                "reviewed. Another model would meet the same, so ccx did not go on. Update ccx (or go back to the "
                f"{agent} version that worked); after that " + ("ask again: a one-shot run is not resumed" if
                                                                record.get("ephemeral") else f"`ccx resume {rid} --env-fixed`"))
    cause = env_cause(record.get("env_error"), agent)
    if disk_full(why):
        fix = "free space (or raise the quota) where this folder, the hub and the temp folder are"
    elif cause:
        fix = ("the current (elevated) Windows sandbox mode needs one UAC approval: run `codex` once yourself in this "
               "folder and allow the prompt, or switch Codex to `[windows] sandbox = \"unelevated\"`; keep CODEX_HOME "
               "outside a temp folder")
    elif "ccx launch refused" in why and "command line is too long" in why:
        var = f"CCX_{agent.upper()}_BIN"
        fix = (f"ccx did not start `{agent}` because it is only reachable through a `.cmd` shim and the command line "
               f"is over what cmd.exe allows (about 8100 characters), nothing ran: set `{var}` to the native "
               "executable (.exe), or shorten the arguments")
    elif "ccx launch refused" in why:
        var = f"CCX_{agent.upper()}_BIN"
        fix = (f"ccx did not start `{agent}` because it is only reachable through a `.cmd` shim and an argument holds a "
               f"character cmd.exe would re-interpret, nothing ran: set `{var}` to the native executable (.exe)")
    elif "ccx launch failed" in why:
        fix = (f"ccx could not start the `{agent}` process at all (see the error, e.g. Windows `[WinError 206]` = a "
               "command line over 32767 characters): fix that, nothing ran")
    elif agent == "codex":
        fix = ("run `codex` once yourself in this folder and let it finish setting up its Windows sandbox (error 1223 "
               "means its permission prompt was cancelled; 267, a working folder it cannot use), and keep CODEX_HOME "
               "outside a temp folder")
    else:
        fix = f"check that `{agent}` can run shell commands in this folder on its own"
    return ((cause[0].upper() + cause[1:] + ". " if cause else "") +
            f"{agent} {'could not write' if disk_full(why) else 'could not start a process'} on this machine ({why}): an environment problem, not the task, so "
            f"ccx did not move up to a pricier model, retry or resume. Tell the person; once they fixed it: "
            f"{fix}; then `ccx resume {rid} --env-fixed`")


def env_refusal(prev: dict) -> dict | None:
    """`ccx resume` of a run that stopped on an environment failure (kind env), without --env-fixed: what it prints
    instead of paying for another attempt that meets the same wall (2026-10-31 eval pg1: the lead resumed twice on
    "the shell failure may be transient. Retry."). The same for one, of any kind, whose hold could be written nowhere
    (#1656; `holds.free` refuses the others that are held). None for any other run."""
    unkept = gitconfig.not_kept(prev)
    if not unkept and (prev.get("kind") != "env" or prev.get("git_held")):
        return None
    rid = prev["run_id"]
    cause = ("ccx could not write down that git is held there until a person has looked" if unkept else
             env_cause(prev.get("env_error"), prev.get("to")) or "the sub-agent could not start a process here")
    return {"run_id": rid, "ok": False, "kind": "env", "resumed": False, "env_error": prev.get("env_error"),
            "needs_lead": f"env: {cause}; not resumed (nothing was spent): tell the person, and once they fixed "
                          f"it, `ccx resume {rid} --env-fixed`",
            "hint": env_hint(prev),
            "recap": f"ccx resume {rid}: refused, its run stopped on "
                     f"{'a changed git config' if unkept else 'an environment problem'} (kind {prev.get('kind')}); "
                     f"next: tell the person, after their fix `ccx resume {rid} --env-fixed`"}
