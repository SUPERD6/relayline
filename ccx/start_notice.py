"""The session-start hook of a tool that cannot lead (#610): Antigravity's SessionStart, experimental.

It shows only what lets the work go on: the takeover notice (another tool's, or this tool's own earlier conversation,
stopped mid-task here), a handoff written to this tool or to `any`, and one line (not the handoff itself) when a handoff
to another tool is still unread (#1519). With nothing to take over it prints nothing at all, so a start costs no
tokens. Antigravity's hook input (https://antigravity.google/docs/hooks, read 2026-12-22)
gives `conversationId`, `cwd` and `workspacePaths` but no `source`, so a new conversation is told from a resumed one by
the ids this hook has seen: a conversation seen before counts as resumed and is told nothing. Its output is
`{"injectSteps": [{"systemMessage": {"systemMessage": TEXT}}]}`; the injected text stays in the conversation, so it is
given once. Any failure prints nothing and exits 0: Antigravity carries on either way (fail-open).
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

SEEN_MAX = 2000                     # conversation ids kept
SEEN_DAYS = 60


def _seen_file(p) -> Path:
    return p.state / "start-notice-seen.json"


def _seen(p) -> dict:
    try:
        d = json.loads(_seen_file(p).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _remember(p, me: str, cid: str) -> None:
    from .takeover import _locked
    try:
        with _locked(p):                                # two windows opening at once keep both ids
            _write_seen(p, me, cid)
    except OSError:
        pass


def _write_seen(p, me: str, cid: str) -> None:
    now = time.time()
    d = {k: v for k, v in _seen(p).items() if isinstance(v, (int, float)) and now - v < SEEN_DAYS * 86400}
    d[f"{me}:{cid}"] = now
    d = dict(sorted(d.items(), key=lambda kv: kv[1])[-SEEN_MAX:])
    f = _seen_file(p)
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f"{f.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(d), encoding="utf-8")
        os.replace(tmp, f)
    except OSError:
        pass


def _path(x) -> str:
    """A folder from the hook input: a plain path, or a `file:` URI (the form Antigravity's own index keeps)."""
    x = x if isinstance(x, str) else ""
    if x.startswith("file:"):
        from urllib.parse import unquote, urlparse
        u = urlparse(x)
        x = unquote(u.path)
        if u.netloc and u.netloc != "localhost":
            return f"//{unquote(u.netloc)}{x}"                   # file://server/share: a UNC path
        if os.name == "nt" and len(x) > 2 and x[0] == "/" and x[2] == ":":
            x = x[1:]                                   # /C:/work -> C:/work
    return x


def hook_input(d: dict) -> dict:
    """The tool's hook JSON (read by `takeover._hook_input`) in the shape the shared flow reads."""
    d = d if isinstance(d, dict) else {}
    cwd = _path(d.get("cwd")) or next((_path(x) for x in d.get("workspacePaths") or [] if _path(x)), "")
    return {"session_id": str(d.get("conversationId") or ""), "cwd": str(cwd or ""),
            "hook_event_name": str(d.get("hookEventName") or "SessionStart")}


def text(p, me: str, data: dict, peek: bool = False) -> str:
    """What the hook shows, or ''. Unless `peek`, marks it shown and the conversation seen, only once the output is
    saved for a hook cut off at its time limit (as on the lead's path, #1509)."""
    from . import hookbudget, project, takeover
    cid = data.get("session_id") or ""
    if not cid:
        return ""                                       # no id: a manual run, or not this tool's hook
    if f"{me}:{cid}" in _seen(p):
        return ""                                       # a resumed conversation already has what it was told
    hook = {"source": "startup", "session_id": cid}
    cwd = Path(data.get("cwd") or os.getcwd())
    parts = []
    root = project.find_root(cwd)
    for_me = False
    others: list = []
    if root and project.pending_handoffs(root, me):
        parts.append(project.pending_handoff(root, me, advance=not peek, defer=True, own=lambda: True))
        for_me = True
    elif root and (others := project.unread_for_others(root, me)):
        parts.append(project._others_line(root, others))  # one line; the addressee still gets it whole
    late = takeover.pending_line(me, cwd, p, skip=for_me, hook=hook)   # #1741: printed if the hook is cut off in
    # the step; nothing is marked then, so what it holds is said again at the next start (repeated, never lost)
    hookbudget.checkpoint(render(me, "\n\n".join(x for x in [*parts, late] if x).strip()))
    parts.append(takeover.start_line(me, cwd, p, skip=for_me, hook=hook))
    out = "\n\n".join(x for x in parts if x).strip()

    def shown():
        if out:
            takeover.commit(p)
            if for_me:
                project.commit_handoff()
            elif others:
                project._run_commits([lambda: project._mark_seen(root, me, others)])  # once for me, as on the lead's path
        _remember(p, me, cid)
    hookbudget.checkpoint(render(me, out), None if peek else shown)
    return out


def render(me: str, body: str) -> str:
    """The hook's stdout for `me`'s `start_notice` format: '' with nothing to say."""
    from . import agents
    if not body:
        return ""
    if agents.get(me).start_notice == "injectSteps":
        return json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": body}}]}, ensure_ascii=False)
    return body
