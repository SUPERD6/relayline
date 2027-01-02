"""What waits for the person and is no run, piece or message of its own, so that no list showed it: a job an AI asked for
over MCP that needs their yes, a command only they may give that a sub-agent typed, a repository or an AI tool ccx stopped
until they have looked, a question ccx put on a GitHub issue, a work queue with something in it that ccx did not write
(`ccx q confirm`). One list, read by `ccx now` (through the workbench's index), the web pages and the line a session starts
with; what a finished run or a piece asks is told by needsyou.py and workbench.py, and a message to the person by board.py.

Reads only: no git, no other program, no network. The words come from AIs, repositories and issues: what leaves here has no
line breaks, terminal codes or half characters, so a terminal, a page and a session's start can show it."""
from __future__ import annotations

import contextlib
from itertools import chain
from pathlib import Path

from . import firstchange, holds, intake, onlyperson, outside, printed, putoff, queue, queuecopy, remotemain, runroot, viewdata
from .gitpaths import _group
from .hookbudget import check
from .safely import mtime

AGAIN = "then tell {who} to send the job again"
ODD = (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, OverflowError)


def asks(p, project: Path | None = None, scratch=(), counted=()) -> tuple[list[dict], int]:
    """(what waits, newest first; how many records of it could not be read).
    Each: kind (job | big | held | issue | queue), id, title, why, `do` (what the person does, in words), `need` (which of the page's
    sentences says that: ask_<need>), cmd (the exact line to type, or None), look_at, of (a hold's kind: git, or the AI
    whose settings changed), url, who (the AI that asked), against (what speaks
    against saying yes, or None), at, path, root (the project it is about, a Path; None: not known, so it
    is told everywhere), test (that is a temporary folder). `project`: only what is about its repository. `counted`:
    files the caller could not open and has counted already."""
    out, bad = [], 0
    home, here = _group(project.resolve()) if project else None, set()
    if project:                                              # also a hold on a repository around it
        here = {h["file"] for h in holds.held_all(project)}
    for of in (_jobs, _big, _held, _issues, lambda p: _queues(p, project, home, counted)):
        try:
            found, unread = of(p)
        except ODD:
            found, unread = [], 1
        bad += unread
        for make in found:
            check()
            try:
                x, path, file = make()
                if "\0" in str(path):                       # no folder has such a name; Windows' Python 3.13 does not object
                    raise ValueError("not a folder")
                if home and path and file not in here and not _about(Path(path), home):
                    continue
                x["root"] = runroot.project_root(path) if path else None
                x["path"] = holds.plain(str(path)) if path else None             # to show; `root` is the one to compare
                x["test"] = bool(path) and viewdata.is_scratch(path, scratch)
            except ODD:
                bad += 1
            else:
                out.append(x)
    return sorted(out, key=lambda x: -(x["at"] or 0)), bad


def told(x: dict, stopped) -> bool:
    """Is this a stop that one of the runs `stopped` (ids: needsyou.git_stop) is about? The two are one thing to do, and a
    list that shows and counts that run does not tell it again."""
    return x["kind"] == "held" and x["of"] == "git" and x["id"] in stopped


def _about(path: Path, home: Path) -> bool:
    """A project may be a folder inside the repository, a hold one of its worktrees."""
    return any(_group(x) == home for x in (path, *path.parents))


def _row(kind: str, rid: str, title: str, why: str, do: str, need: str, at=None, **more) -> dict:
    from .transcript import redact_agreed, redact_words
    title, why = (printed.one_line(redact_words(str(x or ""), commits=True), 300) for x in (title, why))    # before the cut
    against = printed.one_line(redact_agreed(str(more.get("against") or "")), 900)                          # a check's line, say
    row = {"id": rid, "title": title, "why": why, "do": do, "cmd": None,
           "look_at": None, "of": None, "url": None, "who": None, **more, "against": against or None}
    return {"kind": kind, "need": need, "at": at, **{k: v and holds.plain(v) for k, v in row.items()}}


def _jobs(p):
    rows, bad = putoff.waiting(p)
    return [lambda r=r: _job(r) for r in rows], bad


def _job(r):
    why, do, who = str(r.get("why") or ""), str(r.get("only_the_person") or ""), r["who"]
    cmd = do.removeprefix("run: ") if do.startswith("run: ") else None
    if why.startswith("held: ") and not any(holds.held(x, k) for x in (r["project"], r.get("folder")) if x for k in ("git", firstchange.KIND)):
        need, why, do = "job_again", "ccx had stopped in this repository; that is settled", f"tell {who} to send the job again"
    else:
        if why.startswith("held: "):                         # the hold is a row of its own, with what to type
            need, why, do = "job_held", "ccx starts nothing in this repository until you have looked", "settle what `ccx held` lists"
        else:
            need = ("job_level" if cmd else "job_other" if not r.get("rules") else
                    "job_rules" if do.startswith("add --rules-ok") else "job_other")
            do = f"if you have not yet, {do}"
        do = f"{do}, {AGAIN.format(who=who)}"
    return _row("job", r["id"], r["title"], why, do, need, r["at"], cmd=cmd, who=who), r["project"], None


def _big(p):
    rows, bad = onlyperson.waiting(p)
    return [lambda r=r: _only(r) for r in rows], bad


def _only(r):
    cmd, leave = r["line"], f"if not, leave it: it is gone from this list after {onlyperson.DAYS} days"
    do = f"if you agree, type `{cmd}` in a terminal; {leave}" if cmd else (
        f"if you agree, do it yourself in {holds.plain(r['folder'])}: it cannot be shown as one line that is safe to copy; {leave}")
    return (_row("big", r["id"], r["said"], f"only you may {onlyperson.WORDS[r['what']]}", do,
                 f"big_{r['what']}" if cmd else "big_other", r["at"], cmd=cmd, who=r["who"] or None,
                 against=r.get("against")), r["folder"], None)


def _held(p):
    return [lambda h=h: _hold(h) for h in holds.holds() if not firstchange.old(h)], 0


def _hold(h):
    cmd = holds.to_type(h)
    names = f" ({holds.listed(h['names'])})" if h["names"] else ""
    look = holds.plain(h["look_at"])
    if h["kind"] == firstchange.KIND and cmd:
        return (_row("held", h["file"].stem[:16], f"an AI wants to change files in {holds.plain(Path(h['cwd']).name)}, for the first time there",
                     h["why"], f"if you agree, type `{cmd}` in a terminal; it is asked once for a project. If not, leave it: it is gone "
                     f"from this list after {firstchange.DAYS} days", "held_first", mtime(h["file"]), of=h["kind"], cmd=cmd, look_at=look),
                h["cwd"], h["file"])
    if h["kind"] == remotemain.KIND and cmd:
        return (_row("held", h["file"].stem[:16], f"commits were pushed from here to {holds.listed(h['names'])} while an AI worked", h["why"],
                     f"look at them in {look}; when you know of them, type `{cmd}` in a terminal", "held_main", mtime(h["file"]),
                     of=h["kind"], cmd=cmd, look_at=look), h["cwd"], h["file"])
    if h["kind"] == outside.KIND and cmd:
        return (_row("held", h.get("run_id") or h["file"].stem[:16], f"while an AI worked, this changed and ccx has no note of a command for it: {holds.listed(h['names'])}",
                     h["why"], f"look at {look}, put back what you do not want; when you know of it, type `{cmd}` in a terminal", "held_outside",
                     mtime(h["file"]), of=h["kind"], cmd=cmd, look_at=look), h["cwd"], h["file"])
    do = f"look at {look}, put right what is not wanted, then " + (f"type `{cmd}` in a terminal" if cmd else "start ccx again")
    return (_row("held", h.get("run_id") or h["file"].stem[:16], h["why"] + names, h["why"], do, "held" if cmd else "held_unwritten",
                 mtime(h["file"]), of=h["kind"], cmd=cmd, look_at=look), h["cwd"], h["file"])


def _issues(p):
    return [lambda k=k, e=e: _issue(k, e) for k, e in intake.load(p)["issues"].items()
            if not isinstance(e, dict) or e.get("status") == "waiting"], 0


def _issue(key, e):
    url = str(e.get("url") or "")
    return (_row("issue", key, str(e.get("question") or e.get("title") or ""), str(e.get("title") or ""),
                 f"answer in the issue {url or key}; `ccx intake pull` brings it back", "issue",
                 url=url if url.startswith("https://") else None), None, None)


def _queues(p, project, home, counted=()):
    """`home`: only the queues of that repository are read."""
    rows, shut, seen = [], set(), set()
    mine = [(here := project.resolve(), queuecopy.file_for(p, here))] if project else []
    for root, f in chain(mine, queuecopy.with_a_queue(p)):
        check()
        if root is None:
            shut.add(f)
        if root is None or root in seen:
            continue
        seen.add(root)
        try:
            if (not home or _about(root, home)) and _has_its_own(root) and (waits := _worth_a_look(root)):
                rows.append(lambda root=root, waits=waits: _queue(p, root, waits))
        except ODD:                                          # held by another program, or damaged
            shut.add(f)
            with contextlib.suppress(*ODD):
                if queue.journal(root, p) in counted:        # the page read the project's own file
                    shut.discard(f)
    return rows, len(shut.difference(counted))


def _has_its_own(root: Path) -> bool:
    """False in a linked worktree where `ccx q` goes by the queue of the main checkout (project.find_root)."""
    main = _group(root)
    return main == root or not (main / ".ccx" / "context.md").is_file() or (root / ".ccx" / "context.md").is_file()


def _worth_a_look(root: Path) -> list[dict]:
    """A deleted queue file waits for nobody: the queue goes on, and the next change puts the file back."""
    return [w for w in queue.to_confirm(root, wait=0) if w["what"] != "deleted"] if root.is_dir() else []


def _queue(p, root: Path, waits: list[dict]):
    at = str(root)
    cmd = f"ccx q confirm --cwd {named}" if (named := printed.folder(at, "")) else None
    if moved := waits[0]["what"] == "moved":
        title, why = f"is the queue of {waits[0]['says']['was']} the one of this folder?", "nothing goes on in it until you say so"
    else:
        title = ", ".join(f"{w['id']} {w['title'] or ''}".strip() for w in waits)
        why = "ccx did not write this, so it does nothing until you take it over"
    do = f"type `{cmd}` in a terminal: it shows what there is and changes nothing yet" if cmd else (
        f"type `ccx q confirm` in {holds.plain(at)}: it shows what there is and changes nothing yet")
    return (_row("queue", queuecopy.file_for(p, root).stem[:12], title, why, do,
                 "queue_other" if not cmd else "queue_moved" if moved else "queue_lines",
                 queuecopy.changed(root), cmd=cmd), root, None)
