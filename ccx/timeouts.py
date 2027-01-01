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
    from .gitpaths import unquoted
    names = _names(snap, "diff", "--name-only", "-z", *how, snap["base"], "--", ".", ":(exclude).ccx")
    before = {unquoted(name) for name in snap.get("untracked") or []}
    names += [name for name in _names(snap, "ls-files", "--others", "--exclude-standard", "--full-name", "-z")
              if name not in before]
    return sorted(set(names))


def _names(snap: dict, *args: str) -> list[str]:
    # bytes, not text mode: text mode turns a CR inside a name into LF, and then the name no longer matches
    # the one the snapshot recorded (#1018, like #1007)
    from .runners import real_objects, without_launcher_vars
    from .gitpaths import z_names
    result = subprocess.run([git_exe(snap["repo"]), "-c", "core.quotepath=off", *args], cwd=Path(snap["repo"]),
                            capture_output=True, stdin=subprocess.DEVNULL, timeout=30,
                            env=real_objects(without_launcher_vars(os.environ)))
    result.check_returncode()
    return [name for name in z_names(result.stdout) if not name.startswith(".ccx/")]


def changed_by(snap: dict | None) -> set[str] | None:
    """What a run (or the chain its snapshot is of) had changed when it ended and nobody committed as it left it; None
    when its end was not written down, as when its ccx was killed."""
    try:
        names = _changed(snap)
        return names - _committed(snap, snap["after"]["tree"], snap.get("end_blobs") or {}) if names else names
    except Exception:  # noqa: BLE001 — a missing git, a tree git cleaned up, an odd old record
        return None


def _changed(snap: dict) -> set[str]:
    from .gitpaths import unquoted
    from .workspace import git_base
    end = snap["after"]
    names = {*_names(snap, "diff", "--name-only", "-z", "--no-renames", git_base(snap), end["tree"], "--")}
    was, now = ({unquoted(n) for n in x} for x in (snap["untracked"], end["untracked"]))
    marks, last = snap.get("untracked_marks"), snap.get("end_marks")
    same = {unquoted(n) for n, mark in marks.items() if mark is not None and last.get(n) == mark} \
        if isinstance(marks, dict) and isinstance(last, dict) else set()
    return names | was - same | now - was


def _committed(snap: dict, tree: str, blobs: dict[str, str]) -> set[str]:
    """Of the files that commits changed since the snapshot was taken: those that are in HEAD as in this tree or, of the
    ones git did not track then, with the text they had (`blobs`, untracked.blobs)."""
    repo, was = str(snap["repo"]), snap.get("head") or snap["base"]
    head, how = _head(repo), ("diff", "--name-only", "-z", "--no-renames")
    done = {*_names(snap, *how, _empty(repo) if was == "HEAD" else was, head, "--")}
    other = done & {*_names(snap, *how, head, tree, "--")} if done else set()
    if known := sorted(other & blobs.keys()):
        now = _ask(repo, "cat-file", "--batch-check=%(objectname)", said="".join(f"{head}:{n}\n" for n in known)).stdout
        other -= {n for n, is_now in zip(known, now.decode("utf-8", "replace").split("\n")) if is_now == blobs[n]}
    return done - other


def since(snap: dict) -> list[str]:
    """What is not as it was when this snapshot was taken, files git does not track included; of one renamed, both names."""
    from .untracked import untracked_changed
    from .workspace import git_base
    return sorted({*changed_paths({**snap, "base": git_base(snap)}, "--no-renames"), *untracked_changed(snap)})


def _head(repo: str) -> str:
    """HEAD, or the empty tree in a repository without a commit."""
    return "HEAD" if _ask(repo, "rev-parse", "-q", "--verify", "HEAD^{commit}").returncode == 0 else _empty(repo)


def _empty(repo: str) -> str:
    result = _ask(repo, "hash-object", "-t", "tree", "--stdin")
    result.check_returncode()
    return result.stdout.decode("ascii").strip()


def _ask(repo: str, *args: str, said: str = "") -> subprocess.CompletedProcess:
    from .runners import real_objects, without_launcher_vars
    return subprocess.run([git_exe(repo), *args], cwd=repo, capture_output=True, input=said.encode(), timeout=30,
                          env=real_objects(without_launcher_vars(os.environ)))


def uncommitted(repo: str) -> list[str]:
    return changed_paths({"repo": repo, "base": _head(repo)}, "--no-renames")


def _done_with(snap: dict) -> set[str]:
    """What commits changed since a run began and is now as committed."""
    repo, was = str(snap["repo"]), snap.get("head") or snap["base"]
    begun = {**snap, "base": _empty(repo) if was == "HEAD" else was}        # HEAD: there was no commit then
    return set(changed_paths(begun, "--no-renames", _head(repo))) - set(uncommitted(repo))


def before_takeover(snap: dict | None) -> list[str] | None:
    """What changed since an earlier run began (`snap`) and was not committed since: its work, left in the folder, and
    what it took away. None when git cannot tell."""
    try:
        if not snap:
            return None
        done = _done_with(snap)
        return [f for f in since(snap) if f not in done]
    except Exception:  # noqa: BLE001 — a missing git or an odd old record keeps nothing from starting
        return None


def left_by(top: str, snap: dict | None, theirs: set[str] | None) -> tuple[set[str], bool]:
    """(what an earlier run left in the folder, git could not tell since when). `theirs`: the files it can have changed;
    None when that is not known: then all that changed since it began, or all that is not committed now. Raises when git
    cannot tell even that."""
    if theirs is not None and not theirs:
        return set(), False
    names = before_takeover(snap)
    unknown = names is None
    return {f for f in (uncommitted(top) if unknown else names) if theirs is None or f in theirs}, unknown


def committed_by_ccx(snap: dict | None) -> set[str]:
    """What a run in a copy, or its chain, had changed that still differs since it began because ccx itself committed it, once
    that run or one after it had ended (lanes.commit_block). Nobody has looked at it by that: a commit of a person's in between
    is their word for what is in it, this is none. Raises when git cannot tell."""
    from .workspace import git_base
    if not snap:
        return set()
    # one that was cut off has no `after`: then all that is in ccx's first commit since it began
    repo, base, end = str(snap["repo"]), git_base(snap), (snap.get("after") or {}).get("head")
    began = end or (snap.get("began") if snap.get("chain_from") else "") or snap["head"]
    rows = _ask(repo, "log", "--reverse", "--format=%H %ae", f"{began.partition(' ')[0]}..HEAD")
    rows.check_returncode()
    made = next((x.split(" ")[0] for x in rows.stdout.decode("utf-8", "replace").splitlines() if x.endswith(" ccx@localhost")), None)
    if not made:
        return set()

    def between(a, b):
        return {*_names(snap, "diff", "--name-only", "-z", "--no-renames", a, b, "--")}
    its = between(base, made)
    if end:
        try:
            its = _changed(snap) - between(end, f"{made}^")
        except Exception:  # noqa: BLE001 — a tree git cleaned up, an odd old record: then as of one that was cut off
            pass
    return its & between(base, "HEAD")


def left_as_found(top: str, first: dict | None, own: dict | None, found: dict) -> tuple[set[str], bool]:
    """As `left_by`, of what one that took over (`own`: its snapshot) had written down as there before it: `found`
    (assessment.files_before), several runs' work, the first of which began with `first`. Without what was committed since
    as it then was, or put back."""
    from .gitpaths import unquoted
    from .workspace import git_base
    if found.get("more"):
        return left_by(top, first, None)
    names, done = set(found["files"]), set()
    try:
        done |= _done_with(own)
        done |= _committed(own, git_base(own), {})
        done |= _committed(own, own["after"]["tree"], own.get("end_blobs") or {})
    except Exception:  # noqa: BLE001 — a missing git, a run that was cut off, an odd old record
        pass
    names -= done
    still, unknown = left_by(top, first, names)
    try:                                            # still as it found them, or it went on with them itself
        its, gone = changed_by(own), {n for n in map(unquoted, own["untracked"]) if not os.path.lexists(Path(top) / n)}
        kept = names if its is None else names - {*since(own)} - gone | names & its
    except Exception:  # noqa: BLE001 — as above
        kept = names
    return still | kept, unknown


def told(left: list[tuple[str, set[str], bool]]) -> dict | None:
    """{"run", "files", "more": how many are left out} for a run that is compared with what it finds here: what earlier
    ones, (id, *left_by) oldest first, left in the folder, and the first of them that left some of it."""
    left = [x for x in left if x[1]]
    files = sorted(set().union(*(names for _, names, _ in left)))
    more = {"more": len(files) - FILES} if len(files) > FILES else {}
    unknown = {"unknown_since": True} if any(x[2] for x in left) else {}
    return {"run": left[0][0], "files": files[:FILES], **more, **unknown} if files else None


def left_here(top: str, ran: list[tuple[str, dict | None]]) -> dict | None:
    """As `told`, by the first of these earlier runs, (id, snapshot) oldest first: all that changed since it began (when
    git cannot tell that, all that is not committed now) and since the last one did, and what each in between changed
    itself: somebody may have changed before it what it undid."""
    left = []
    for i, (rid, snap) in enumerate(ran):
        names, unknown = left_by(top, snap, changed_by(snap) if 0 < i < len(ran) - 1 else None)
        if not (i and unknown):
            left.append((rid, names, unknown))
    found = told(left)
    return found and {**found, "run": ran[0][0]}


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
    try:
        return _unnamed(snap, str(record.get("cwd") or snap["repo"]), said or [])[0]
    except Exception:  # noqa: BLE001 — a missing git never fails the run
        return []


def left_unsaid(p, record: dict, snap: dict | None) -> list[str]:
    """What git sees changed that the agent's own, finished list leaves out, nor do the lists of the runs it goes on from: those
    changes are in the same diffstat. `not_said` is for a list that cannot be the whole one. Not what a tool makes again by
    itself (`__pycache__/`). Who wrote such a file is not known: the check, or somebody else in the same folder, can have."""
    from .folders import LEFT_OUT
    from .review import _norm, _unclaimed, own_words
    if not snap or record.get("kind") == "timeout" or record.get("files_by_git"):
        return []
    try:
        said, alone, listed = own_words(p, record)
        if not (alone and listed):
            return []
        files, idle = _unnamed(snap, str(record.get("cwd") or snap["repo"]), sorted(said))
        files = [f for f in files if not any(f"/{made}" in f"/{f}" for made in LEFT_OUT)]
        return _unclaimed(files, {_norm(x) for x in idle})     # a name given from another folder
    except Exception:  # noqa: BLE001 — a missing git never fails the run
        return []


def _unnamed(snap: dict, cwd: str, said: list) -> tuple[list[str], list[str]]:
    """(the files changed since the snapshot that `said` does not name, the names in `said` that are none of them)."""
    def key(folder: str, name: str) -> str:
        """Only the folder is looked at: a link is a file of its own, and a name from an agent (`//host/x`) is not opened."""
        real = os.path.realpath(folder)
        full, given = (os.path.normcase(os.path.normpath(x)) for x in (os.path.join(real, name), folder))
        return os.path.normcase(real) + full[len(given):] if full.startswith(given + os.sep) else full
    top, idle = str(snap["repo"]), []
    names, seen = {key(top, f): f for f in since(snap)}, set()
    for x in map(str, said):                            # as seen from its folder, else from the top
        here = key(cwd, x)
        at = here if here in names else key(top, x)
        if at in names:
            seen.add(at)
        else:
            idle.append(x)
    return [f for k, f in names.items() if k not in seen], idle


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
