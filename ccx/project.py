"""Project layer: <repo>/.ccx/ shared by every agent that works in this project.

    context.md      project snapshot ("1"): goal, decisions, state, conventions
    journal.jsonl   project increments ("+2"): who added what, one line each
    cursors.json    how far each agent has read the project journal
    inbox/          files/emails/pages the user gave either agent (git-ignored)
    tasks/          task-checkpoint state (git-ignored)

Same incremental rules as personal memory: an agent's session start shows only what the
OTHER agent added since its last look, so the project is never re-read from scratch.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import time
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from functools import partial
from itertools import groupby
from pathlib import Path

from . import memory, oslock, tailread
from .handoff_files import HANDOFF_BULLET, HANDOFF_KEEP, SAY_FIRST, _HEAD, _order, _seen, is_first_heading
from .osproc import git_exe

CONTEXT_TEMPLATE = """# 项目上下文 / Project context

两边子任务开局都会先读这里；保持简短。/ Every sub-agent reads this first; keep it short.

## 目标 / Goal
- 

## 已定的决定 / Decisions
- 

## 当前状态 / Status
- 

## 约定 / Conventions
- 
"""
IGNORES = [".ccx/inbox/", ".ccx/tasks/", ".ccx/cursors.json", ".ccx/cursors.json.*", ".ccx/*.lock", ".ccx/runs/",
           ".ccx/handoff.seen.json", ".ccx/handoff.seen.json.*", ".ccx/undo/", ".ccx/handoff.shown.json", ".ccx/handoff.receipts.json",
           ".ccx/handoffs/*.items.json", ".ccx/archives/"]


@dataclass(frozen=True)
class ProjectPaths:
    """Duck-typed like config.Paths so ccx.memory's journal/cursor logic works unchanged."""
    root: Path

    @property
    def memory(self) -> Path:
        return self.root / ".ccx"

    @property
    def state(self) -> Path:
        return self.root / ".ccx"

    @property
    def memory_index(self) -> Path:
        return self.root / ".ccx" / "context.md"

    @property
    def snapshot_external(self) -> bool:
        return True                      # context.md is the project's own file; never templated over

    @property
    def inbox(self) -> Path:
        return self.root / ".ccx" / "inbox"


@dataclass(frozen=True)
class GitDirs:
    """What git said about a folder: the shared git dir (main checkout's `.git` in a worktree) and this working
    tree's top; None where git gave no answer (not a repo, inside `.git` itself). `error`: git could not be run or
    did not answer in time (OSError, TimeoutExpired), kept so a caller that used to see it still records it."""
    cwd: Path
    common: Path | None
    top: Path | None
    error: BaseException | None = None
    own: Path | None = None               # this working tree's git dir: another than `common` only in a linked worktree


def _rev_parse(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([git_exe(cwd), "rev-parse", *args], cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=20)


def git_dirs(start: Path | None = None) -> GitDirs:
    """One git process for both answers the session start needs (#1678): find_root wants the common dir, the relay
    hint the top, the task-checkpoint lines either. Inside `.git` git prints the common dir and then fails on
    `--show-toplevel`; that line still counts, as it did when it was asked alone. Any other answer that is not three
    absolute paths (git before 2.31 does not know --path-format and prints it back, and gives the common dir
    relative) is asked again the old way, one question at a time."""
    cwd = (start or Path.cwd()).resolve()
    try:
        r = _rev_parse(cwd, "--path-format=absolute", "--git-common-dir", "--git-dir", "--show-toplevel")
        lines = [x.strip() for x in r.stdout.splitlines() if x.strip()]
        absolute = [Path(x).is_absolute() for x in lines]
        if r.returncode == 0 and len(lines) == 3 and all(absolute):
            return GitDirs(cwd, Path(lines[0]), Path(lines[2]), own=Path(lines[1]))
        if r.returncode != 0 and len(lines) == 2 and all(absolute):
            return GitDirs(cwd, Path(lines[0]), None, own=Path(lines[1]))          # inside `.git`
        if r.returncode != 0 and not lines:
            return GitDirs(cwd, None, None)                    # not a repository
        c = _rev_parse(cwd, "--git-common-dir")                # an older git: the old questions
        o = _rev_parse(cwd, "--git-dir")
        t = _rev_parse(cwd, "--show-toplevel")
        common, own = ((cwd / x.stdout.strip()).resolve() if x.returncode == 0 and x.stdout.strip() else None
                       for x in (c, o))
        top = Path(t.stdout.strip()) if t.returncode == 0 and t.stdout.strip() else None
        return GitDirs(cwd, common, top, own=own)
    except (OSError, subprocess.TimeoutExpired) as e:
        return GitDirs(cwd, None, None, e)


def find_root(start: Path | None = None, *, git: GitDirs | None = None) -> Path | None:
    """Nearest folder with .ccx/context.md, stopping at the repo top (main worktree for worktrees): a repository that
    lies inside another project's folder is not that project (#1425). `git`: the answer of an earlier `git_dirs` for
    the same folder, so no second git process runs."""
    cwd = (start or (git.cwd if git else None) or Path.cwd()).resolve()
    dirs = git if git is not None and git.cwd == cwd else git_dirs(cwd)
    for d in (cwd, *cwd.parents):
        if (d / ".ccx" / "context.md").exists():
            return d
        if (d / ".git").exists() or (d == dirs.common and d.name != ".git"):   # a checkout's top, or a bare repository
            break
    # Only a linked worktree looks at its main checkout. The folder beside a git dir that lies elsewhere
    # (git init --separate-git-dir) is not the project.
    if dirs.common and dirs.own != dirs.common and (dirs.common.parent / ".ccx" / "context.md").exists():
        return dirs.common.parent
    return None


# where each is kept in .ccx/; `ccx project compact` moves the journal's lines to the archive
KEPT = {"queue": ("queue/queue.jsonl",), "message board": ("board.jsonl",),
        "memory": ("journal.jsonl", "journal.archive.jsonl"),
        "handoffs": ("handoffs/*.md", "handoff.md")}


def left_outside(start: Path, what: str) -> Path | None:
    """The project around this repository, when that one has something of `what` (KEPT) and this repository has nothing
    of it yet: before #1425 ccx used the outer one here, unless this repository had a .ccx/context.md. Looks at files
    alone, no git process; a bare repository and one with its git dir elsewhere are left out."""
    def has(d: Path) -> bool:
        return any(f.is_file() and f.stat().st_size for pattern in KEPT[what] for f in (d / ".ccx").glob(pattern))
    try:
        folders = [start.resolve(), *start.resolve().parents]
        top = next((i for i, d in enumerate(folders) if (d / ".git").exists()), None)
        # `.git` is a file in a linked worktree and in a submodule: those never used the outer one
        if top is None or not (folders[top] / ".git").is_dir() or any(has(d) for d in folders[:top + 1]):
            return None
        for d in folders[top + 1:]:
            if (d / ".ccx" / "context.md").exists():
                return d if has(d) else None
            if (d / ".git").exists():
                return None
    except OSError:
        pass
    return None


def _git_ignores(root: Path, pattern: str) -> bool:
    """True if git already ignores what the pattern covers (e.g. the whole `.ccx/` is ignored)."""
    probe = pattern.replace("*", "x") + ("x" if pattern.endswith("/") else "")
    try:
        r = subprocess.run([git_exe(root), "check-ignore", "-q", probe], cwd=root, capture_output=True,
                           stdin=subprocess.DEVNULL, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0


def init(root: Path) -> dict:
    pp = ProjectPaths(root)
    pp.memory.mkdir(parents=True, exist_ok=True)
    pp.inbox.mkdir(exist_ok=True)
    created = []
    if not pp.memory_index.exists():
        pp.memory_index.write_text(CONTEXT_TEMPLATE, encoding="utf-8")
        created.append(str(pp.memory_index))
    (pp.memory / "journal.jsonl").touch(exist_ok=True)
    gi = root / ".gitignore"
    txt = gi.read_text(encoding="utf-8") if gi.exists() else ""
    missing = [x for x in IGNORES if x not in txt and not _git_ignores(root, x)]
    if missing:
        with open(gi, "a", encoding="utf-8") as f:
            f.write(("" if not txt or txt.endswith("\n") else "\n") + "\n".join(missing) + "\n")
    return {"project": str(root), "created": created, "gitignore_added": missing}


def _slug(name: str) -> str:
    stem = re.sub(r"[^\w.\-]+", "-", name, flags=re.U).strip("-")
    return stem[:80] or "item"


def _new_file(folder: Path, name: str) -> Path:
    """An empty file of that name that was not there before, `-2`, `-3` ... before its ending when the name is taken: also when
    two ccx ask at the same moment, only one of them gets a name."""
    first = folder / name
    for n in range(1, 10_000):
        f = first if n == 1 else first.with_name(f"{first.stem}-{n}{first.suffix}")
        with suppress(FileExistsError):
            f.open("xb").close()
            return f
    raise FileExistsError(f"{first}: too many files of that name")


def inbox_add(root: Path, src: Path | None, note: str, by: str, text: str | None = None,
              name: str | None = None) -> dict:
    """Keep the original in inbox/, put ONE line about it in the journal (that line is all the other
    agent reads at session start; it opens the file only if it needs the details)."""
    pp = ProjectPaths(root)
    pp.inbox.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d")
    dst = _new_file(pp.inbox, f"{stamp}-{_slug(name or src.name)}" if src is not None else f"{stamp}-{_slug(name or 'note')}.md")
    try:
        if src is not None:
            shutil.copy2(src, dst)
        else:
            dst.write_text(text or "", encoding="utf-8")
    except BaseException:
        with suppress(OSError):
            dst.unlink()            # nothing was kept in it
        raise
    rel = dst.relative_to(root).as_posix()
    try:
        entry = memory.add(pp, memory.defang(f"{note} (original: {rel})"), by=by, topic="inbox")
    except memory.Busy as e:        # #1526: the file is kept; a second run would keep a second copy, so say it here
        entry = {"seq": None, "not_written": str(e),
                 "next": f"the file is kept; to have the other agent's start mention it: ccx mem add --project "
                         f"\"... (original: {rel})\""}
    return {"saved": rel, "journal": entry}


def delta_text(root: Path, me: str, advance: bool = True, in_a_turn: bool = False, later: list | None = None,
               *, budget: int | None = None, used: int = 0) -> str:
    """`in_a_turn`: said to a conversation that is already open, which no session start shows a handoff to it.
    `later`: as in `memory.delta`."""
    marks = [] if budget is not None else later
    new = memory.delta(ProjectPaths(root), me, advance=advance, later=marks)
    if not new:
        return ""
    new.sort(key=lambda e: e["seq"])
    lines = [f"[ccx project {root.name}: new since your last session]"]
    to_me = re.compile(rf"Handoff (\S+) -> (?:{re.escape(me)}|any): .*\(full text: (\S+)\)$", re.S)
    if in_a_turn and (got := [m for e in new if e["topic"] == "handoff" and (m := to_me.match(e["text"]))]):
        lines.append(f"A handoff to you from {got[-1][1]} waits in {got[-1][2]}. Only if the person wants you to go on with that "
                     "work: read it first, and say in one line how far it got and what is next.")
    used += sum(len(s) + 1 for s in lines[1:])  # like the board, count the content after the heading
    i = 0
    for seq, group in groupby(new, key=lambda e: e["seq"]):
        batch = list(group)  # A single cursor cannot stop between two notes sharing a number.
        rows = [f"- #{seq} ({e['by']}, {memory.defang(memory.topic_line(e['topic']))}): {e['text']}" for e in batch]
        if budget is not None and used + len("\n".join(rows)) > budget:
            path = (root / ".ccx" / "journal.jsonl").resolve().as_posix()
            if i == 0:
                # A busy board must not starve the journal. The reader may be in a different worktree.
                size = max(32, min(160, (budget - used - len(path)) // len(batch) - 28))
                rows = [f"- #{seq}: {e['text'][:size]} …" for e in batch]
                rows[-1] += f" (full: {path})"
            else:
                lines.append(f"… {len(new) - i} more unread project notes next turn (from #{seq} in {path})")
                if marks:
                    marks = [partial(marks[0], new[i - 1]["seq"])]
                break
        lines.extend(rows)
        used += sum(len(row) + 1 for row in rows)
        i += len(batch)
    if budget is not None and marks:
        if later is None:
            marks[0]()
        else:
            later.extend(marks)
    return "\n".join(lines)


# ------------------------------------------------------------------ handoff (switch lead: Claude -> Codex or back)
HANDOFF_TEMPLATE = """## Done
- 
## Decisions (and why)
- 
## In progress / where it stopped
- 
## Next
- 
## Key files
- 
## Open questions
- 
"""


def _own_second(hist: Path, pair: str) -> str:
    """The time a new handoff is named after. Names are the order (_order), and within one second they only order
    handoffs of the same pair (-2, -3 ...): when another pair already has one in this second, wait for the next (about a
    second; given up after that, so a clock that stands still cannot hold a handoff back) (#1264)."""
    for _ in range(30):
        ts = time.strftime("%Y-%m-%dT%H:%M:%S")
        stamp = ts.replace(":", "")
        if all(f.name.startswith(stamp + pair) for f in hist.glob(f"{stamp}-*.md")):
            break
        time.sleep(0.05)
    return ts


def handoff(root: Path, by: str, to: str, text: str) -> dict:
    """Write a baton for the next lead. Each handoff gets its own file in .ccx/handoffs/, so parallel sessions can't
    overwrite each other's; handoff.md is only the latest, and only while it is ccx's own unedited copy: a
    hand-written or edited .ccx/handoff.md is never overwritten (`latest_skipped`). The other side's session start
    lists every one it has not seen yet."""
    pp = ProjectPaths(root)
    if not pp.memory_index.exists():
        init(root)
    hist = root / ".ccx" / "handoffs"
    hist.mkdir(parents=True, exist_ok=True)
    _adopt_legacy_latest(root, hist)
    ts = _own_second(hist, f"-{by}-to-{to}")
    body = text.strip() or HANDOFF_TEMPLATE
    doc = f"<!-- ccx:handoff from={by} to={to} ts={ts} -->\n# Handoff {by} -> {to} ({ts})\n\n{body}\n"
    stem = f"{ts.replace(':', '')}-{by}-to-{to}"
    own = hist / f"{stem}.md"
    n = 1
    while own.exists():                       # two handoffs in the same second (parallel sessions)
        n += 1
        own = hist / f"{stem}-{n}.md"
    own.write_text(doc, encoding="utf-8")
    from . import handoff_items
    handoff_items.save(hist, own.name, doc)       # the numbered requirements, for the comparison with the next one
    f = root / ".ccx" / "handoff.md"
    latest_skipped = None
    if f.exists():
        current = f.read_text(encoding="utf-8", errors="replace")
        match = _HEAD.match(current)
        copied_from_history = False
        if match:
            copied_from_history = any(p.read_text(encoding="utf-8", errors="replace") == current
                                      for p in hist.glob("*.md") if not p.stem.endswith(_EDITED))
        if not copied_from_history:
            latest_skipped = "hand-written .ccx/handoff.md kept"
    if latest_skipped is None:
        f.write_text(doc, encoding="utf-8")
    rel = own.relative_to(root).as_posix()
    first = next((l.strip("-# ").strip() for l in body.splitlines() if l.strip("-# ").strip()), "")
    journal_skipped = None
    try:
        memory.add(pp, memory.defang(f"Handoff {by} -> {to}: {first[:160]} (full text: {rel})"), by, "handoff")
    except memory.Busy as e:        # #1526: the handoff is saved and its start still lists it; only the journal line
        journal_skipped = str(e)    # is missing. An error here would make the caller write a second handoff
    result = {"handoff": str(own), "latest": str(f if latest_skipped is None else own), "chars": len(doc), "to": to}
    if journal_skipped is not None:
        result["journal_skipped"] = journal_skipped
    if latest_skipped is not None:
        result["latest_skipped"] = latest_skipped
    return result


def _adopt_legacy_latest(root: Path, hist: Path) -> None:
    """A .ccx/handoff.md that ccx wrote before handoffs/ existed has no copy there, so the "unedited ccx copy"
    test would call it hand-written and never update it again. While handoffs/ is still empty and handoff.md
    starts with ccx's header, copy it there once, byte for byte, so the session start still finds it. If it was
    changed after ccx wrote it (modified more than a few seconds after its header's time), the copy is named
    `...-edited.md`, which never counts as ccx's copy: the edited handoff.md is kept, as any hand-written one.
    Otherwise the copy counts as ccx's and handoff.md is updated. Whoever was already shown it as handoff.md stays
    marked as having seen it, or as having been told of it in one line (when that record cannot be read now: shown
    once more)."""
    f = root / ".ccx" / "handoff.md"
    if not f.exists() or any(hist.glob("*.md")):
        return
    raw = f.read_bytes()
    m = _HEAD.match(raw.decode("utf-8", errors="replace"))
    if not m:
        return
    name = f"{m.group(3).replace(':', '')}-{m.group(1)}-to-{m.group(2)}"
    if _edited_since(f, m.group(3)):
        name += _EDITED
    dest = hist / (re.sub(r"[^\w.-]", "-", name) + ".md")
    dest.write_bytes(raw)
    try:
        with _seen_lock(root):
            seen = _seen(root)         # one that cannot be read now changes nothing, so it is not written over
            changed = False
            said = seen.get("said")    # who was told of it in one line (`handoff_line`), per tool
            for names in (*seen.values(), *(said.values() if isinstance(said, dict) else ())):
                if isinstance(names, list) and f.name in names and dest.name not in names:
                    names.append(dest.name)
                    changed = True
            if changed:
                _write_seen(root, seen)
    except (OSError, oslock.Busy):     # held by another program, or its lock is busy
        pass      # the copy may be listed once more; failing here would stop the handoff being written


_EDITED = "-edited"
_WRITE_SLACK = 5.0     # seconds between the header's timestamp and ccx's own write of the file


def _edited_since(f: Path, ts: str) -> bool:
    """Whether a ccx handoff file was modified after ccx wrote it. ccx writes it within a second of the header's
    local timestamp; an unreadable timestamp counts as edited (the safe side: the file is kept, not replaced)."""
    try:
        written = time.mktime(time.strptime(ts, "%Y-%m-%dT%H:%M:%S"))
    except (ValueError, OverflowError):
        return True
    return f.stat().st_mtime - written > _WRITE_SLACK


def _for_me(m: re.Match | None, me: str) -> bool:
    # to me (even from my own kind: a fresh conversation, J4), or to anyone but me
    return bool(m) and m.group(2) in (me, "any") and not (m.group(1) == me and m.group(2) == "any")


def _read_doc(f: Path) -> str:
    """A handoff file's text; '' for one that cannot be read (noted): it must not hide the others."""
    try:
        return f.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        from . import hooktimeout
        hooktimeout.note(e, "handoff read")
        return ""


def pending_handoffs(root: Path, me: str) -> list[tuple[Path, re.Match, str]]:
    """Handoffs addressed to me (or to any) that I have not been shown yet, oldest first."""
    d = root / ".ccx"
    files = sorted((d / "handoffs").glob("*.md"), key=_order) if (d / "handoffs").exists() else []
    if not files and (d / "handoff.md").exists():
        files = [d / "handoff.md"]               # written before handoffs/ existed
    seen = _seen(root).get(me)
    out = []
    for f in files:
        doc = _read_doc(f)
        m = _HEAD.match(doc)
        if not _for_me(m, me):
            continue
        if isinstance(seen, str) and m.group(3) <= seen:    # old format: the last timestamp shown
            continue
        if isinstance(seen, list) and f.name in seen:
            continue
        out.append((f, m, doc[m.end():].strip()))
    return out


def unread_for_others(root: Path, me: str, *, own=True) -> list[tuple[Path, re.Match, str]]:
    """Handoffs addressed to another agent (not to me, not to any) that it has not been shown yet, and I have not
    either, oldest first: whoever takes the work over sees them, not only the agent named (#1519). Mine count too
    when `own` (a new conversation: it does not remember what an earlier one wrote); the start hook passes a callable
    that says False on resume and compact, asked only when one of mine is there. Left out: mine that the addressee has since answered with a handoff to me (I have its reply;
    it still gets mine itself)."""
    d = root / ".ccx"
    if not (d / "handoffs").is_dir():
        return []
    seen = _seen(root)
    mine = seen.get(me)
    heads = []
    for f in sorted((d / "handoffs").glob("*.md"), key=_order):
        doc = _read_doc(f)
        if m := _HEAD.match(doc):
            heads.append((f, m, doc))
    last_by: dict[str, str] = {}
    for _, m, _doc in heads:
        if m.group(2) == me:
            last_by[m.group(1)] = max(last_by.get(m.group(1), ""), m.group(3))
    out = []
    for f, m, doc in heads:
        by, to, ts = m.group(1), m.group(2), m.group(3)
        if to in (me, "any") or (by == me and (last_by.get(to, "") > ts or not _own(own))):
            continue
        if _seen_in(seen.get(to), f.name, ts) or (isinstance(mine, list) and f.name in mine):
            continue                     # (an old-format mark of mine covers handoffs to me only)
        out.append((f, m, doc[m.end():].strip()))
    return out


def _own(own) -> bool:
    if callable(own):
        try:
            return bool(own())
        except Exception:  # noqa: BLE001 — unknown: treat as a new conversation
            return True
    return bool(own)


def _seen_in(val, name: str, ts: str) -> bool:
    if isinstance(val, list):
        return name in val
    return isinstance(val, str) and ts <= val        # old format: the last timestamp shown


def _seen_lock(root: Path):
    """Held over every read-change-write of handoff.seen.json: several sessions start at once."""
    return oslock.hold(root / ".ccx" / "handoff.seen.json.os.lock", 10.0, "the handoffs-shown list")


_handoff_commit = None      # what `commit_handoff` still has to mark as shown (#1502)
handoff_for_me = False      # the last `pending_handoff` had one to me (not only ones to others): #1201's notice yields


def pending_handoff(root: Path, me: str, advance: bool = True, *, max_older: int | None = None,
                    defer: bool = False, own=True, line_for_others: bool = False) -> str:
    """Every handoff to me (or to any) not shown yet, each once per agent: the newest whole or summarised, older
    ones (parallel sessions) one line each with their file (bounded to keep start-up context constant).

    `defer` (the session-start hook): nothing is marked as shown here; `commit_handoff()` does it once the text is
    in the hook's saved output. A hook cut off at its time limit before that leaves the handoff unseen, so the next
    start shows it again instead of never (#1502). `line_for_others`: with none to me, those to others are one line too."""
    global _handoff_commit
    _handoff_commit = None
    todo = pending_handoffs(root, me)
    global handoff_for_me
    handoff_for_me = bool(todo)
    others = unread_for_others(root, me, own=own)
    if not todo and not others:
        return ""
    later: list = []
    if todo:
        shown = _build_handoff(root, me, todo, advance, max_older, later)
        if others:
            shown += "\n\n" + _others_line(root, me, others)
    else:
        shown = _others_line(root, me, others) if line_for_others else _build_others(root, me, others, max_older)
    if advance:         # those to others once for me too: the addressee still gets them. All at once: one wait, if any
        counted = [f.name for f, _, _ in _split_older(todo, max_older)[0]]
        later.insert(0, lambda: _mark_seen(root, me, [*todo, *others], counted))
        if defer:
            _handoff_commit = later
        else:
            _run_commits(later)
    return shown


def _work(handoffs: list, me: str) -> tuple | None:
    """The newest of them that hands me work: not one of mine to another tool, nor a receipt (a file in the same place)."""
    return next((h for h in reversed(handoffs) if (h[1].group(1) != me or h[1].group(2) == me)
                 and not h[2].startswith("# Handoff Receipt ")), None)


work_in = _work             # ccx/went_on.py asks it too


def _ask(root: Path, handoffs: list, me: str) -> str:
    """What goes after the heading of the newest one; the work may be in an older one."""
    if not (work := _work(handoffs, me)):
        return ""
    this = "this work" if work is handoffs[-1] else f"the work in {work[0].relative_to(root).as_posix()}"
    return " " + SAY_FIRST.replace("this work", this)


def handoff_line(root: Path, me: str, advance: bool = True) -> str:
    """The slim session start (`lead.slim_context`): one line on the handoffs to me (or to any) not shown yet, said
    once for each. They stay unread (`ccx mem delta --full` still shows them whole), so a stopped session is told as
    well (`handoff_for_me` stays off). Marked as `pending_handoff` does with `defer`."""
    global _handoff_commit, handoff_for_me
    said = _said(_seen(root), me)
    todo = [x for x in pending_handoffs(root, me) if x[0].name not in said]
    handoff_for_me = False
    _handoff_commit = [lambda: _mark_said(root, me, todo)] if advance and todo else None
    if not todo:
        return ""
    work = _work(todo, me)
    f, m, text = work or todo[-1]
    more = f" ({len(todo) - 1} {'older too' if m is todo[-1][1] else 'more'}, in .ccx/handoffs/)" if len(todo) > 1 else ""
    about = _first_line(text).rstrip(".")
    first = ", and say first in one line how far it got and what is next" if work else ""
    return (f"[ccx: a handoff to you from {m.group(1)} waits in {f.relative_to(root).as_posix()}{more}"
            f"{': ' + about if about else ''}. Read it before you go on with that work{first}]")


def _said(seen: dict, me: str) -> list:
    return _names_under(seen, "said", me)


def _names_under(seen: dict, key: str, me: str) -> list:
    by = seen.get(key)
    names = by.get(me) if isinstance(by, dict) else None
    return [n for n in names if isinstance(n, str)] if isinstance(names, list) else []


_NO_TOOL = ("counted", "said")      # keys of handoff.seen.json that are no tool's name


def shown_to(seen: dict, name: str, ts: str) -> list[str]:
    """Which tools were shown this handoff, for a file that is about to leave the folder: the list forgets those gone."""
    return [me for me, val in seen.items() if me not in _NO_TOOL and _seen_in(val, name, ts)]


@contextmanager
def shown_before(root: Path, marks: dict[str, list[str]]):
    """A with-block that brings handoffs back into the folder: {tool: names it was shown} is noted first, so that no
    session start takes an old one for new. No start changes the list meanwhile."""
    with _seen_lock(root):
        seen = _seen(root, strict=True)
        for me, names in marks.items():
            old = seen.get(me)
            if me not in _NO_TOOL and (old is None or isinstance(old, list)):       # (old format: all up to a time)
                seen[me] = sorted({*(n for n in old or [] if isinstance(n, str)), *names}, key=lambda n: _order(Path(n)))
        if marks:
            _write_seen(root, seen)
        yield


def _write_seen(root: Path, seen: dict) -> None:
    """Under `_seen_lock`. A file another program holds open is given up on soon (this runs at a session start), and
    what was shown is shown again; a damaged one is kept beside the new one."""
    tailread.save_json(root / ".ccx" / "handoff.seen.json", seen, tries=3)


def _mark_said(root: Path, me: str, todo: list) -> None:
    with _seen_lock(root):
        _add_said(root, me, todo)


def _add_said(root: Path, me: str, todo: list) -> None:
    seen, hdir = _seen(root, strict=True), root / ".ccx" / "handoffs"
    names = dict.fromkeys((*_said(seen, me), *(f.name for f, _, _ in todo)))
    said = seen["said"] if isinstance(seen.get("said"), dict) else {}
    seen["said"] = {**said, me: [n for n in names if (hdir / n).exists() or (hdir.parent / n).exists()]}
    _write_seen(root, seen)


def commit_handoff() -> None:
    """Mark what `pending_handoff(..., defer=True)` or `handoff_line` built last as shown. Never raises."""
    global _handoff_commit
    later, _handoff_commit = _handoff_commit, None
    _run_commits(later or [])


def _run_commits(later: list) -> None:
    for step in later:
        try:
            step()
        except Exception as e:  # noqa: BLE001 — marking as shown is best effort; never break session start
            from . import hooktimeout
            hooktimeout.note(e, "handoff mark shown")      # one line in hook-errors.jsonl (#971)


def _split_older(todo: list, max_older: int | None) -> tuple[list, list]:
    """The handoffs before the newest: (those only counted in the start-up text, those given a line in it)."""
    limit = HANDOFF_OLDER_MAX if max_older is None else max(0, max_older)
    at = max(0, len(todo) - 1 - limit)
    return todo[:at], todo[at:-1]


def _mark_seen(root: Path, me: str, todo: list, counted=()) -> None:
    with _seen_lock(root):
        _add_seen(root, me, todo, counted)


def counted_only(seen: dict, me: str) -> list:
    """Names `me` was told the number of and nothing else: not shown again, but nobody read them either (#1869)."""
    return _names_under(seen, "counted", me)


def uncount(root: Path, me: str, name: str) -> None:
    """`me` says it has read this one after all."""
    with _seen_lock(root):
        seen = _seen(root, strict=True)
        if name in (told := counted_only(seen, me)):
            seen["counted"] = {**seen["counted"], me: [n for n in told if n != name]}
            _write_seen(root, seen)


def _add_seen(root: Path, me: str, todo: list, counted=()) -> None:
    seen = _seen(root, strict=True)
    old = seen.get(me)
    names = [n for n in old if isinstance(n, str)] if isinstance(old, list) else []
    if isinstance(old, str):                 # convert: everything to me up to that timestamp was shown
        for f in (root / ".ccx" / "handoffs").glob("*.md"):
            m = _HEAD.match(_read_doc(f))
            if m and m.group(3) <= old and m.group(2) in (me, "any"):   # (it never covered ones to others, #1519)
                names.append(f.name)
    hdir = root / ".ccx" / "handoffs"      # forget only files that are gone, never one that still exists
    keep = {n for n in (*names, *(f.name for f, _, _ in todo)) if (hdir / n).exists() or (hdir.parent / n).exists()}
    seen[me] = sorted(keep, key=lambda n: _order(Path(n)))
    if had := dict.fromkeys((*counted_only(seen, me), *counted)):
        rest = seen["counted"] if isinstance(seen.get("counted"), dict) else {}
        seen["counted"] = {**rest, me: [n for n in had if n in keep]}
    _write_seen(root, seen)


def _others_line(root: Path, me: str, others: list) -> str:
    """One line on handoffs to other agents they have not read, under the ones to me."""
    work = _work(others, me)
    f, m, text = work or others[-1]
    to = sorted({m2.group(2) for _, m2, _ in others})
    first = " To go on with that work, read it, and say first in one line how far it got and what is next." if work else ""
    return (f"[ccx: {len(others)} handoff(s) to {', '.join(to)} not shown to them at a session start yet; "
            f"{'the newest' if m is others[-1][1] else 'one'}, from {m.group(1)}: {_first_line(text)} "
            f"({f.relative_to(root).as_posix()}).{first}]")


def _build_others(root: Path, me: str, others: list, max_older: int | None) -> str:
    """No handoff to me, but some to another agent it has not read: whoever takes over sees the newest (#1519)."""
    f, m, text = others[-1]
    rel = f.relative_to(root).as_posix()
    head = (f"[ccx handoff from {m.group(1)} to {m.group(2)}, not shown to {m.group(2)} at a session start yet: "
            f"if you are taking this work over, it is for you] ({m.group(3)}, {rel}){_ask(root, others, me)}\n")
    body = text if len(text) <= HANDOFF_WHOLE else \
        _handoff_summary(text) + f"\n\n(summary; the full handoff is in {rel})"
    if len(others) == 1:
        return head + body
    older_limit = HANDOFF_OLDER_MAX if max_older is None else max(0, max_older)
    older_all = others[:-1]
    older_shown = older_all[-older_limit:] if older_limit else []
    lines = [f"- {m2.group(3)} from {m2.group(1)} to {m2.group(2)}: {_first_line(t)} ({f2.relative_to(root).as_posix()})"
             for f2, m2, t in older_shown]
    if omitted := len(older_all) - len(older_shown):
        lines.append(f"- ... and {omitted} earlier one(s) in .ccx/handoffs/")
    return (head + body + "\n\n[older handoffs to other agents, not shown to them at a session start yet]\n" + "\n".join(lines))


def _build_handoff(root: Path, me: str, todo: list, advance: bool, max_older: int | None, later: list) -> str:
    """The start-up text for `todo`; its receipts go into `later` (when `advance`), not run here."""
    f, m, text = todo[-1]
    rel = f.relative_to(root).as_posix()
    head = f"[ccx handoff to you from {m.group(1)}] ({m.group(3)}, {rel}){_ask(root, todo, me)}\n"
    body = text if len(text) <= HANDOFF_WHOLE else \
        _handoff_summary(text) + f"\n\n(summary; the full handoff is in {rel})"
    shown_todo = [todo[-1]]
    if len(todo) == 1:
        shown = head + body
    else:
        omitted, older_shown = _split_older(todo, max_older)
        shown_todo = [*older_shown, todo[-1]]
        others = [f"- {m2.group(3)} from {m2.group(1)}: {_first_line(t)} ({f2.relative_to(root).as_posix()})"
                  for f2, m2, t in older_shown]
        if omitted:
            others.append(
                f"- ... and {len(omitted)} earlier unseen handoff(s) omitted from start-up text "
                "(not listed again at the next start; they stay in .ccx/handoffs/, `ccx project prune` leaves all but receipts)"
            )
        shown = (f"[ccx: {len(todo)} handoffs to you not seen yet (parallel sessions); the newest first, then the "
                 f"others — read the one that belongs to your task]\n" + head + body
                 + "\n\n[older handoffs not seen yet]\n" + "\n".join(others))
    extra = _not_in_text(root, me, shown_todo, shown, advance, later)
    if advance:
        from . import handoff_receipt_store
        names = [f.name for f, _, _ in shown_todo]
        # a short wait only: past it the receipt stays `delivered` (#1502); the hook's 2 s are for showing it
        later.append(lambda: handoff_receipt_store.mark_read_by_filenames(
            root, me, names, wait=handoff_receipt_store.HOOK_LOCK_WAIT_SEC))
    return shown + ("\n\n" + extra if extra else "")


def _not_in_text(root: Path, me: str, todo: list, shown: str, advance: bool, later: list | None = None) -> str:
    """Two extra paragraphs, both empty (not a character added) when there is nothing to say: decisions the
    previous handoff had and this one does not mention, and items of the handoffs just shown that are not in the
    text just built (cut for length, or an older one shown as one line). Never breaks session start."""
    try:
        from . import handoff_items as hi
        rows, entries, dropped = [], [], []
        newest = {f.name for f, _, _ in todo[-hi.START_LOOKBACK:]}    # the session start has a 2 s budget
        for f, _, _ in todo:
            full = f.read_text(encoding="utf-8", errors="replace")
            its = hi.load(f.parent, f.name, full)["items"]
            if f.parent.name == "handoffs" and f.name in newest:
                prev = hi.previous(f.parent, f.name)
                if prev is not None:
                    gone = hi.dropped(prev.read_text(encoding="utf-8", errors="replace"), full)
                    if gone:
                        dropped.append((prev.relative_to(root).as_posix(), gone))
            if not its:
                continue
            miss = hi.missing(its, shown)
            rows.append((f.name, len(its), miss, hi._sha(full)))
            entries.append((f.relative_to(root).as_posix(), len(its), miss))
        if advance and rows:
            if later is None:
                hi.record(root, me, rows)
            else:
                later.append(lambda: hi.record(root, me, rows))
        return "\n\n".join(x for x in (hi.dropped_note(dropped), hi.note(entries)) if x)
    except Exception:  # noqa: BLE001 — the check is extra; the handoff itself is already built
        return ""


def _first_line(text: str) -> str:
    """What a handoff is about, in one line: its first line of text that is not a heading or ccx's own note."""
    for line in text.splitlines():
        t = line.strip("-* _").strip()
        if t and not t.startswith("#") and not t.lower().startswith(("auto-assembled", "handoff ")):
            return t[:120]
    return ""


HANDOFF_WHOLE = 2000      # shorter handoffs are shown whole at session start
HANDOFF_OLDER_MAX = 5     # cap older unseen handoff one-liners at session start (#1500)
# decisions and constraints: their own budget (about 750 tokens), apart from `limit`; cut per item, with a note
HANDOFF_FIRST_CAP = 3000


def handoff_entries(lines: list[str]) -> list[str]:
    """The entries of a section: a top-level list item with the lines under it, or a paragraph (text between
    blank lines) that is not a list. This is the unit the summary cuts by, never in the middle of one."""
    out: list[str] = []
    fresh = True                                    # the next text line starts a new entry (after a blank line)
    for line in lines:
        if not line.strip():
            fresh = True
            continue
        top = HANDOFF_BULLET.match(line) and not line.startswith((" ", "\t"))
        if top or fresh or not out:
            out.append(line)
        else:
            out[-1] += "\n" + line
        fresh = False
    return [e.rstrip() for e in out]


def _handoff_summary(text: str, limit: int = 2500) -> str:
    title, keep, cur, skip_item = "", [], None, False
    for line in text.splitlines():
        if line.startswith("# ") and not title:
            title = line
        elif line.startswith("## "):
            low = line.lower()
            cur = line if any(k in low for k in HANDOFF_KEEP) or is_first_heading(line) else None
            if cur:
                keep.append(["", cur])
            skip_item = False
        elif cur:
            if line.lstrip().startswith(("- [x]", "- [X]")):
                skip_item = True
                continue
            if skip_item and line.startswith(("  ", "\t")) and not line.lstrip().startswith("- "):
                continue                                  # continuation lines of a finished item
            skip_item = False
            keep[-1].append(line)
    if not keep:
        return text[:limit]
    is_first = [is_first_heading(s[1]) for s in keep]
    first = [s for s, f in zip(keep, is_first) if f]
    if not first:                                # nothing to put first: the output is exactly what it always was
        out = "\n".join([title, *("\n".join(sec).rstrip() for sec in keep)]).strip()
        return out if len(out) <= limit else out[:limit] + "\n…"
    rest = [s for s, f in zip(keep, is_first) if not f]
    # two separate budgets: the other sections get `limit` exactly as before, the decisions their own
    first_out, hidden, partial = _first_part(first)
    parts, notes = ([title] if title else []) + [first_out], []
    if hidden:
        notes.append(f"{hidden} more decision/constraint item(s) not shown")
    if partial:
        notes.append(f"{partial} decision/constraint item(s) shown only in part")
    if rest:
        rest_out = "\n".join([title, *("\n".join(sec).rstrip() for sec in rest)]).strip()
        if len(rest_out) > limit:
            rest_out = rest_out[:limit] + "\n…"
            lines_shown = set(rest_out.splitlines())
            gone = [s[1].lstrip("# ").strip() for s in rest if s[1] not in lines_shown]
            notes.append("other sections were cut" + (f" (not shown: {', '.join(gone)})" if gone else ""))
        parts.append(rest_out[len(title):].lstrip("\n") if title and rest_out.startswith(title) else rest_out)
    out = "\n".join(p for p in parts if p).strip()
    return out + (f"\n\n[{'; '.join(notes)}: read the full handoff]" if notes else "")


def _first_part(first: list) -> tuple[str, int, int]:
    """The decision / constraint sections within HANDOFF_FIRST_CAP characters, cut per entry: every section gets an
    equal share first (its first entry always shows, cut short if it alone is longer than the share), then what is
    left goes to whichever section has more. Returns the text, the entries left out and the ones cut short."""
    secs = [handoff_entries(s[2:]) for s in first]
    share = HANDOFF_FIRST_CAP // len(first)
    taken, partial = [0] * len(secs), set()
    used = [0] * len(secs)
    for i, ents in enumerate(secs):                       # round 1: each section's own share
        while taken[i] < len(ents):
            n = len(ents[taken[i]]) + 1
            if used[i] + n > share and taken[i]:
                break
            if n > share:                                 # one entry longer than the whole share
                partial.add((i, taken[i]))
                n = share
            used[i] += n
            taken[i] += 1
    spare = HANDOFF_FIRST_CAP - sum(used)
    for i, ents in enumerate(secs):                       # round 2: leftovers, in file order
        while taken[i] < len(ents) and len(ents[taken[i]]) + 1 <= spare:
            spare -= len(ents[taken[i]]) + 1
            taken[i] += 1
    out = []
    for i, (sec, ents) in enumerate(zip(first, secs)):
        body = [ents[k][:share].rstrip() + " …" if (i, k) in partial else ents[k] for k in range(taken[i])]
        out.append("\n".join([sec[1], *body]))
    return "\n".join(out).strip(), sum(len(e) - t for e, t in zip(secs, taken)), len(partial)


