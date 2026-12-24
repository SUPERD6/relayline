"""What waits for the person and is no run, piece or message of its own, so that no list showed it: a job an AI asked for
over MCP that needs their yes, a command only they may give that a sub-agent typed, a repository or an AI tool ccx stopped
until they have looked, a question ccx put on a GitHub issue. One list, read by `ccx now` (through the workbench's index),
both web pages and the line a session starts with; what a finished run or a piece asks is told by needsyou.py and
workbench.py, and a message to the person by board.py.

Reads only: no git, no other program, no network. The words come from AIs, repositories and issues: what leaves here has no
line breaks, terminal codes or half characters, so a terminal, a page and a session's start can show it."""
from __future__ import annotations

from pathlib import Path

from . import holds, intake, onlyperson, printed, putoff, runroot, viewdata
from .gitpaths import _group
from .hookbudget import check

AGAIN = "then tell {who} to send the job again"
ODD = (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, OverflowError)


def asks(p, project: Path | None = None, scratch=()) -> tuple[list[dict], int]:
    """(what waits, newest first; how many records of it could not be read).
    Each: kind (job | big | held | issue), id, title, why, `do` (what the person does, in words), `need` (which of the page's
    sentences says that: ask_<need>), cmd (the exact line to type, or None), look_at, of (a hold's kind: git, or the AI
    whose settings changed), url, who (the AI that asked), at, path, root (the project it is about, a Path; None: not known, so it
    is told everywhere), test (that is a temporary folder). `project`: only what is about its repository."""
    out, bad = [], 0
    home, here = _group(project.resolve()) if project else None, set()
    if project:                                              # also a hold on a repository around it
        here = {h["file"] for h in holds.held_all(project)}
    for of in (_jobs, _big, _held, _issues):
        try:
            found, unread = of(p)
        except ODD:
            found, unread = [], 1
        bad += unread
        for make in found:
            check()
            try:
                x, path, file = make()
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
    row = {"id": rid, "title": printed.one_line(title, 300), "why": printed.one_line(why, 300), "do": do, "cmd": None,
           "look_at": None, "of": None, "url": None, "who": None, **more}
    return {"kind": kind, "need": need, "at": at, **{k: v and holds.plain(v) for k, v in row.items()}}


def _jobs(p):
    rows, bad = putoff.waiting(p)
    return [lambda r=r: _job(r) for r in rows], bad


def _job(r):
    why, do, who = str(r.get("why") or ""), str(r.get("only_the_person") or ""), r["who"]
    cmd = do.removeprefix("run: ") if do.startswith("run: ") else None
    if why.startswith("held: ") and not any(holds.held(x, "git") for x in (r["project"], r.get("folder")) if x):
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
        f"if you agree, do it yourself in {holds.plain(r['folder'])}: it holds characters that no one line keeps in every terminal; {leave}")
    return (_row("big", r["id"], r["said"], f"only you may {onlyperson.WORDS[r['what']]}", do,
                 f"big_{r['what']}" if cmd else "big_other", r["at"], cmd=cmd, who=r["who"] or None), r["folder"], None)


def _held(p):
    return [lambda h=h: _hold(h) for h in holds.holds()], 0


def _hold(h):
    cmd = holds.to_type(h)
    names = f" ({holds.listed(h['names'])})" if h["names"] else ""
    look = holds.plain(h["look_at"])
    do = f"look at {look}, put right what is not wanted, then " + (f"type `{cmd}` in a terminal" if cmd else "start ccx again")
    return (_row("held", h.get("run_id") or h["file"].stem[:16], h["why"] + names, h["why"], do, "held" if cmd else "held_unwritten",
                 _time(h["file"]), of=h["kind"], cmd=cmd, look_at=look), h["cwd"], h["file"])


def _issues(p):
    return [lambda k=k, e=e: _issue(k, e) for k, e in intake.load(p)["issues"].items()
            if not isinstance(e, dict) or e.get("status") == "waiting"], 0


def _issue(key, e):
    url = str(e.get("url") or "")
    return (_row("issue", key, str(e.get("question") or e.get("title") or ""), str(e.get("title") or ""),
                 f"answer in the issue {url or key}; `ccx intake pull` brings it back", "issue",
                 url=url if url.startswith("https://") else None), None, None)


def _time(f: Path) -> float | None:
    try:
        return f.stat().st_mtime
    except OSError:                                          # held in memory only
        return None
