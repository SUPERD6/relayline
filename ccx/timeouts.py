"""Additive timeout evidence and an opt-in, up-front deadline reminder."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from .config import loads_deep_safe
from .runners import git_exe

MESSAGE_CHARS = 4000
FILES = 30                  # names in a receipt that the agent itself did not give


def deadline_prompt(prompt: str, cfg: dict, seconds: int) -> str:
    """No runtime injection: each attempt receives its own configured time limit."""
    if (cfg.get("defaults") or {}).get("timeout_reminder") is not True:
        return prompt
    return (prompt + f"\n[ccx time limit] This attempt has a time limit of {seconds / 60:g} minutes "
            f"({seconds} seconds). As the limit approaches, write a partial result first, including "
            "changes, checks already run, and the next step, before continuing work.\n")


def last_assistant_message(agent: str, stdout: str) -> str | None:
    """Only assistant text from JSON events; tool output, errors and reasoning are excluded."""
    last, gemini_text = None, ""
    for line in stdout.splitlines():
        try:
            ev = loads_deep_safe(line)
        except (ValueError, TypeError):
            continue
        if not isinstance(ev, dict):
            continue
        kind, text = ev.get("type"), None
        if agent == "codex" and kind == "item.completed":
            item = ev.get("item") or {}
            if isinstance(item, dict) and item.get("type") in ("agent_message", "assistant_message"):
                text = item.get("text")
        elif agent == "claude" and kind == "assistant":
            msg = ev.get("message") or {}
            if isinstance(msg, dict):
                content = msg.get("content") or []
                if isinstance(content, str):
                    text = content
                elif isinstance(content, list):
                    text = "".join(b.get("text", "") for b in content if isinstance(b, dict)
                                   and b.get("type") == "text" and isinstance(b.get("text"), str))
        elif agent == "gemini" and kind == "message" and ev.get("role") == "assistant":
            content = ev.get("content")
            if isinstance(content, str):
                gemini_text = gemini_text + content if ev.get("delta") is True else content
                text = gemini_text
        elif agent == "gemini" and kind == "message":
            gemini_text = ""
        elif agent == "dsh" and kind in ("text", "final"):
            text = ev.get("text")
        if isinstance(text, str) and text.strip():
            last = text
    return last


def changed_paths(snap: dict, *how: str) -> list[str]:
    """Only ask Git for paths since the snapshot; never open untracked file contents."""
    from .runners import real_objects, without_launcher_vars
    from .gitpaths import _unquote, z_names

    def git(*args: str) -> list[str]:
        # bytes, not text mode: text mode turns a CR inside a name into LF, and then the name no longer matches
        # the one the snapshot recorded (#1018, like #1007)
        result = subprocess.run([git_exe(snap["repo"]), "-c", "core.quotepath=off", *args], cwd=Path(snap["repo"]),
                                capture_output=True, stdin=subprocess.DEVNULL, timeout=30,
                                env=real_objects(without_launcher_vars(os.environ)))
        result.check_returncode()
        return [name for name in z_names(result.stdout) if not name.startswith(".ccx/")]

    names = git("diff", "--name-only", "-z", *how, snap["base"], "--", ".", ":(exclude).ccx")
    before = {_unquote(name) for name in snap.get("untracked") or []}
    names += [name for name in git("ls-files", "--others", "--exclude-standard", "--full-name", "-z")
              if name not in before]
    return sorted(set(names))


def since(snap: dict) -> list[str]:
    """What is not as it was when this snapshot was taken, files git does not track included; of one renamed, both names."""
    from .untracked import untracked_changed
    return sorted({*changed_paths(snap, "--no-renames"), *untracked_changed(snap)})


def uncommitted(repo: str) -> list[str]:
    return changed_paths({"repo": repo, "base": "HEAD"}, "--no-renames")


def before_takeover(snap: dict | None) -> list[str] | None:
    """What changed since an earlier run began (`snap`) and was not committed since: its work, left in the folder, and
    what it took away. None when git cannot tell."""
    try:
        if not snap:
            return None
        begun = {**snap, "base": snap.get("head") or snap["base"]}
        done = set(changed_paths(begun, "--no-renames", "HEAD")) - set(uncommitted(str(snap["repo"])))
        return [f for f in since(snap) if f not in done]
    except Exception:  # noqa: BLE001 — a missing git or an odd old record keeps nothing from starting
        return None


def not_said(record: dict, snap: dict | None, prev: dict | None = None) -> list[str]:
    """What git sees changed since the snapshot and the agent did not name, when its own list cannot be the whole one: it
    gave none (its program died), or another agent or session worked under this snapshot before it. Kept beside the
    agent's list, not in it: `ccx undo` says which files the agent did not name. A time-out has `timeout_context`."""
    said = (record.get("result") or {}).get("files_changed")
    said = said if isinstance(said, list) else None
    tries = {(a.get("agent"), a.get("session_id")) for a in record.get("attempts") or []
             if a.get("contributed") is not False}
    goes_on = bool(snap and snap.get("chain_from") and (prev or {}).get("files_by_git"))
    if not snap or record.get("kind") == "timeout" or said is not None and len(tries) < 2 and not goes_on:
        return []

    def key(folder: str, name: str) -> str:
        """Only the folder is looked at: a link is a file of its own, and a name from an agent (`//host/x`) is not opened."""
        real = os.path.realpath(folder)
        full, given = (os.path.normcase(os.path.normpath(x)) for x in (os.path.join(real, name), folder))
        return os.path.normcase(real) + full[len(given):] if full.startswith(given + os.sep) else full
    try:
        top = str(snap["repo"])
        names = {key(top, f): f for f in since(snap)}
        for x in map(str, said or []):                      # as seen from its folder, else from the top
            here = key(str(record.get("cwd") or top), x)
            names.pop(here if here in names else key(top, x), None)
        return list(names.values())
    except Exception:  # noqa: BLE001 — a missing git never fails the run
        return []


def timeout_context(agent: str, stdout: str, snap: dict | None) -> dict:
    """Collect paths without diff bodies for either workspace layout.

    None means Unknown (no Git snapshot / assistant event), not an empty successful result.
    """
    files = None
    if snap:
        try:
            files = changed_paths(snap)
        except Exception:  # noqa: BLE001 — recovery evidence must not change the outcome
            pass
    message = last_assistant_message(agent, stdout)
    return {"files_changed": files,
            "last_assistant_message": message[-MESSAGE_CHARS:] if message is not None else None,
            "last_assistant_message_truncated": bool(message and len(message) > MESSAGE_CHARS)}
