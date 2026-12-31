"""What a session start says so that work begun elsewhere goes on (`carry_on`, for every tool), and the
session-start hook of a tool that cannot lead (#610): Antigravity's SessionStart, experimental.

The latter shows only what lets the work go on: the takeover notice (another tool's, or this tool's own earlier conversation,
stopped mid-task here), a handoff written to this tool or to `any`, and one line (not the handoff itself) when a handoff
to another tool is still unread (#1519). With nothing to take over it prints nothing at all, so a start costs no
tokens. Antigravity's hook input (https://antigravity.google/docs/hooks, read 2026-12-22)
gives `conversationId`, `cwd` and `workspacePaths` but no `source`, so a new conversation is told from a resumed one by
the ids this hook has seen: a conversation seen before counts as resumed and is told only of a handoff written to it
since and of what another tool did here after its last turn (`_back`). Its output is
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


def has_run(p, me: str) -> bool:
    """Whether this hook ran at the start of a conversation of `me` on this machine in the last SEEN_DAYS."""
    since = time.time() - SEEN_DAYS * 86400
    return any(k.startswith(f"{me}:") and isinstance(v, (int, float)) and v > since for k, v in _seen(p).items())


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
        from .jsonfile import atomic_json
        atomic_json(f, d, time.monotonic(), cache=True)          # in a hook: one try, no waiting for a reader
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
            "transcript_path": str(d.get("transcriptPath") or ""), "hook_event_name": str(d.get("hookEventName") or "SessionStart")}


PARTS = ("handoffs", "another conversation's stop")       # what `text` says, in order (hookbudget.plan)
BACK_PARTS = ("handoffs", "since its last turn")          # the same for a conversation seen before


def carry_on(p, me: str, cwd: Path, parts: list, save, *, root, handoff, hook, relay=None,
             then=None, then_saved=None, peek: bool = False) -> None:
    """Add to `parts`, in this order: the handoffs to `me` (`handoff(root, me, advance)`: whole, or a line), `then()`
    (`then_saved()` marks what it said as seen),
    the relay packet that waits (`relay()`), and the takeover notice, which a handoff shown whole or a packet covers.
    `save(parts, on_saved)` keeps what is there as the output of a hook that is cut off; a thing is marked as shown
    only then. `hook()`: the hook's input. `root()`: the project's folder or None, asked after the first save, since it
    may run git."""
    from . import hooktimeout, project, takeover
    from .hookbudget import part
    for_me, packet, given = False, "", hook()
    late = takeover.pending_line(me, cwd, p, hook=given)

    def keep(on_saved=None) -> None:
        """Until the notice is there, a start that is cut off says it did not finish (#1741), in every step; nothing of
        the notice is marked then, so what it holds is told at the next start (repeated, never lost)."""
        save([*parts, "" if for_me or packet else late], on_saved)
    keep()
    part("handoffs")
    if at := root():
        try:
            parts.append(handoff(at, me, not peek))
            for_me = project.handoff_for_me
        except Exception as e:  # noqa: BLE001 — what follows is still said
            hooktimeout.note(e, "handoffs at the start")
            parts.append("[ccx: the handoffs in .ccx/handoffs/ could not be read this time; if the person says continue, "
                         "look there first]")
            keep()
        else:
            keep(project.commit_handoff)                    # #1509: marked shown once it is saved output
    if then:
        part("project notes")
        parts.append(then())
        keep(then_saved)
    part("relay packet")
    packet = relay() if relay else ""
    parts.append(packet)
    keep()
    part("another conversation's stop")
    parts.append(takeover.start_line(me, cwd, p, skip=bool(for_me or packet), hook=given))
    save(parts)
    if not peek:
        takeover.commit(p)                                  # only once the notice is in the saved output


def text(p, me: str, data: dict, peek: bool = False) -> str:
    """What the hook shows, or ''. Unless `peek`, marks it shown and the conversation seen, only once the output is
    saved for a hook cut off at its time limit (as on the lead's path, #1509)."""
    from . import hookbudget, project
    cid = data.get("session_id") or ""
    if not cid:
        return ""                                       # no id: a manual run, or not this tool's hook
    cwd = Path(data.get("cwd") or os.getcwd())
    if f"{me}:{cid}" in _seen(p):
        return _back(p, me, {**data, "cwd": str(cwd)}, peek)
    parts: list = []

    def save(now, on_saved=None) -> None:
        hookbudget.checkpoint(render(me, "\n\n".join(x for x in now if x).strip()), on_saved)
    carry_on(p, me, cwd, parts, save, root=lambda: project.find_root(cwd), peek=peek,
             hook=lambda: {"source": "startup", "session_id": cid},
             handoff=lambda root, who, mark: project.pending_handoff(root, who, advance=mark, defer=True,
                                                                     line_for_others=True))
    save(parts, None if peek else lambda: _remember(p, me, cid))
    return "\n\n".join(x for x in parts if x).strip()


def _back(p, me: str, data: dict, peek: bool) -> str:
    """For a conversation seen before (#1829), which has what it was told then: a handoff written to `me` since, and what
    another tool did here after its last turn."""
    from . import hookbudget, hooktimeout, project, went_on
    parts: list = []
    hookbudget.plan(*BACK_PARTS)

    def save(on_saved=None) -> None:
        hookbudget.checkpoint(render(me, "\n\n".join(x for x in parts if x)), None if peek else on_saved)
    hookbudget.part("handoffs")
    project.handoff_for_me = False
    try:
        if root := project.find_root(Path(data["cwd"])):
            parts.append(project.pending_handoff(root, me, advance=not peek, defer=True, own=False, line_for_others=True))
            save(project.commit_handoff)
    except Exception as e:  # noqa: BLE001 — one that cannot be read must not hide what follows
        hooktimeout.note(e, "handoffs")
        project.handoff_for_me = False
    hookbudget.part("since its last turn")
    back = went_on.look(me, data, p, waiting=not project.handoff_for_me, each_turn=False, peek=peek)
    parts.append(back.text)
    if back.text:
        save(back.mark)
    elif not peek:
        back.mark()
    return "\n\n".join(x for x in parts if x)


def render(me: str, body: str) -> str:
    """The hook's stdout for `me`'s `start_notice` format: '' with nothing to say."""
    from . import agents
    if not body:
        return ""
    if agents.get(me).start_notice == "injectSteps":
        return json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": body}}]}, ensure_ascii=False)
    return body
