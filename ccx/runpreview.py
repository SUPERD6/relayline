"""The change shown for a run and the undo proposed for it, shared by the API and the page.

The preview checks the proposed paths against the same recorded change the person can inspect. It never applies
the undo, recovers interrupted file swaps or decides who may request or confirm it."""
from __future__ import annotations

import json
import os
import posixpath
import re
import threading
from pathlib import Path, PureWindowsPath

from . import beside, keptgit, ledger
from .config import Paths
from .outlived import outlived
from .runners import git_exe, real_objects
from .viewdata import JUDGE_FILES_MAX, UNDO_LIST_MAX, check_view, clip, resolved
from .workspace import HalfMoved, UndoRecordError, _names_of


class RunUnreadable(FileNotFoundError):
    """The run's record is there but cannot be read (#1566): answered like a missing one, but not called missing."""


def no_record(f: Path) -> FileNotFoundError:
    rid = f.parent.name
    try:
        f.stat()                         # not `exists`: since Python 3.14 that says no for a closed folder too
        there = True
    except (FileNotFoundError, NotADirectoryError):
        there = False
    except OSError:                      # a folder closed to this user: nothing says that it is not there
        there = True
    return RunUnreadable(ledger.cannot_read(rid)) if there else FileNotFoundError(f"no ccx run {rid!r}")


JUDGE_DIFF_MAX = 60_000       # bytes of diff the card gets; beyond, it says "truncated"
JUDGE_TEXT_MAX = 2000         # the agent's own verification text
JUDGE_EXCLUDE_MAX = 200       # pre-existing untracked files left out of the diff by name
GIT_TIMEOUT_S = 20
_OID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def _read_json(f: Path):
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _git_read(repo: str, args: list[str], cap: int) -> tuple[bytes, bool, bool]:
    """(output, truncated, ok) of one read-only git command in `repo`: at most `cap` bytes are kept, then git is
    stopped. No pager, no prompt, no optional locks (git diff takes no lock on the index then), no window."""
    import subprocess
    from .winproc import CREATE_NO_WINDOW
    env = real_objects({**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat",
                        "PAGER": "cat"})
    flags = {"creationflags": CREATE_NO_WINDOW} if os.name == "nt" else {}
    try:
        proc = subprocess.Popen([git_exe(repo), "-C", repo, "-c", "core.quotepath=off", "--no-pager", *args],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env=env, **flags)
    except OSError:
        return b"", False, False
    timer = threading.Timer(GIT_TIMEOUT_S, proc.kill)
    timer.start()
    try:
        data = proc.stdout.read(cap + 1)
        truncated = len(data) > cap
        if truncated:
            proc.kill()
        proc.stdout.close()
        rc = proc.wait(GIT_TIMEOUT_S)
    except Exception:  # noqa: BLE001 — a hung or odd git gives the card a note, not a 500
        proc.kill()
        return b"", False, False
    finally:
        timer.cancel()
    return data[:cap], truncated, truncated or rc == 0


def _said_path(f: str, cwd: str | None, repo: str) -> list[str]:
    """The spellings a file name the sub-agent reported may have in git's terms (relative to the repo top, forward
    slashes): as given, and with the run's subfolder in front when it ran in one. A string operation only: the name
    is never opened or resolved (an absolute name like //host/share/x would make Windows reach that host), only the
    repo and cwd, which ccx itself wrote, are resolved. A name outside the repo comes back as given."""
    s = str(f).strip().replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    if s.startswith("//"):                            # UNC or network name: never ours, never touched
        return [s]
    top = resolved(repo).as_posix().rstrip("/")
    fold = (lambda x: x.casefold()) if os.name == "nt" else (lambda x: x)
    if PureWindowsPath(s).drive or s.startswith("/"):
        norm = posixpath.normpath(s)
        if fold(norm).startswith(fold(top) + "/"):
            return [norm[len(top) + 1:]]
        return [s]
    out = [posixpath.normpath(s)]
    if cwd:
        sub = resolved(cwd).as_posix().rstrip("/")
        if fold(sub).startswith(fold(top) + "/"):
            out.insert(0, posixpath.normpath(f"{sub[len(top) + 1:]}/{s}"))
    return out


def judge(p: Paths, run_id: str, *, diff_max=JUDGE_DIFF_MAX) -> dict:
    """The decision card's evidence for one run, read only from that run's own records under <hub>/ccx/runs/<id>:
    what the agent says (summary, verification, the files it names), what ccx ran (the check, its exit and last
    output), and the change itself, from ccx's own snapshots: undo.json's base (the tree before the run, a chain's
    first one for a fix round) to end.json's full tree (new files included) or else undo.json's `after` tree (tracked
    files; new untracked files by name only). Never a diff against the live working tree; only `git diff` of two
    object ids, which changes nothing. Old runs without snapshots get a note and the page keeps today's view."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", run_id or ""):
        raise ValueError("bad run id")
    runs = p.runs.resolve()
    run_dir = (p.runs / run_id).resolve()
    if run_dir.parent != runs:
        raise ValueError("bad run id")
    rec, _ = ledger.look_record(run_dir / "run.json", ledger.SHOW_WAIT)
    if rec is None:
        raise no_record(run_dir / "run.json")
    res = rec.get("result") or {}
    said = [str(x) for x in (res.get("files_changed") or []) if str(x).strip()][:JUDGE_FILES_MAX]
    out = {"run_id": run_id,
           "says": {"summary": clip(res.get("summary") or rec.get("error"), JUDGE_TEXT_MAX),
                    "verification": clip(res.get("verification"), JUDGE_TEXT_MAX), "files": said},
           "ran": check_view(rec.get("check")),
           "changed": None, "diff": None, "truncated": False, "mismatch": None, "untracked_before": [],
           "note": None, "chain_from": None, "source": None}
    if rec.get("state") == "running":
        out["note"] = "j_running"
        return out
    snap = _read_json(run_dir / "undo.json")
    if not isinstance(snap, dict) or not snap.get("base"):
        out["note"] = "j_read_only" if rec.get("mode") == "read" else "j_no_snapshot"
        return out
    end = _read_json(run_dir / "end.json")
    after = snap.get("after") if isinstance(snap.get("after"), dict) else {}
    base = str(snap.get("base") or "")
    if isinstance(end, dict) and _OID.fullmatch(str(end.get("tree") or "")):
        end_tree, out["source"] = str(end["tree"]), "end"
    elif _OID.fullmatch(str(after.get("tree") or "")):
        end_tree, out["source"] = str(after["tree"]), "after"
    else:
        out["note"] = "j_no_end"
        return out
    repo = str(snap.get("repo") or "")
    if not _OID.fullmatch(base) or not repo or not Path(repo).is_dir():
        out["note"] = "j_repo_gone"
        return out
    out["chain_from"] = snap.get("chain_from")
    # only the lists the card uses (`after`'s only without end.json); a missing or null one is empty (#964, #978)
    used = [snap.get("untracked"), after.get("untracked") if out["source"] == "after" else None]
    lists = [_names_of([] if v is None else v) for v in used]
    if None in lists:
        out["note"] = "j_bad_record"
        return out
    before_untracked, now_untracked = lists
    with keptgit.kept(snap, index=False):
        raw, _, ok = _git_read(repo, ["diff", "--name-status", "-z", "--no-renames", base, end_tree], 1_000_000)
    if not ok:
        out["note"] = "j_repo_gone"
        return out
    bits = raw.decode("utf-8", errors="replace").split("\0")
    changed, was_untracked = [], []
    for st, path in zip(bits[0::2], bits[1::2]):
        if not st:
            continue
        if out["source"] == "end" and st == "A" and path in before_untracked:
            was_untracked.append(path)                # there before the run, untracked: can't tell if it changed
            continue
        changed.append({"path": path, "status": st[:1]})
    if out["source"] == "after":                       # new untracked files: names only (contents not snapshotted)
        changed += [{"path": x, "status": "?"} for x in sorted(now_untracked - before_untracked)]
        # that tree has not the text of a file that grew too large to be copied (untracked.changed_commit)
        changed += [{"path": x, "status": "M"} for x in sorted(set(after.get("big") or ()) - {c["path"] for c in changed})]
        was_untracked += sorted(now_untracked & before_untracked)  # untracked before and after: can't tell
        if now_untracked - before_untracked:
            out["note"] = "j_untracked_names"
    out["changed"] = changed[:JUDGE_FILES_MAX]
    out["untracked_before"] = sorted(was_untracked)[:JUDGE_FILES_MAX]
    spec = []
    if was_untracked and out["source"] == "end":     # the `after` tree holds no untracked file: nothing to exclude
        if len(was_untracked) <= JUDGE_EXCLUDE_MAX:
            spec = ["--", ".", *[f":(exclude,literal){x}" for x in was_untracked]]
        else:
            out["note"] = "j_untracked_many"
    from .changed import RAW, key_file_notes, key_files_of, left_out
    with keptgit.kept(snap, index=False):
        listed, more, ok = _git_read(repo, ["diff", "-z", *RAW, "-M", base, end_tree], 16_000_000)
        keys = key_files_of(listed, snap)              # the page hands this diff to a reviewer too: they are only named there
        diff, cut, ok = (b"", False, False) if more or not ok else _git_read(repo, [
            "diff", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", "--no-relative", "--submodule=short", base, end_tree,
            *(spec or ["--", "."] if keys else spec), *left_out(keys)], diff_max)
    if ok:
        keys = [pair for pair in keys if not {n for n in pair if n} <= {*was_untracked}]
        out["diff"], out["truncated"] = key_file_notes(keys) + diff.decode("utf-8", errors="replace"), cut
    else:
        out["note"] = out["note"] or "j_repo_gone"
    fold = (lambda s: s.casefold()) if os.name == "nt" else (lambda s: s)
    real = {fold(c["path"]): c["path"] for c in changed}
    skip = {fold(x) for x in was_untracked}
    named, extra = set(), []
    for f in said:                                     # a name counts if any of its spellings is a real change
        keys = [fold(x) for x in _said_path(f, rec.get("cwd"), repo)]
        hit = [k for k in keys if k in real or k in skip]
        named.update(hit[:1])
        if not hit:
            extra.append(f)
    missing = [v for k, v in real.items() if k not in named]
    if extra or missing:
        out["mismatch"] = {"said_not_changed": extra[:JUDGE_FILES_MAX], "changed_not_said": missing[:JUDGE_FILES_MAX]}
    return out


def record_unreadable(run_id: str) -> str:
    # neutral: the card reads a list `ccx undo` may not need, so the terminal either says why or just undoes
    return f'ccx cannot read this run\'s undo record: use "ccx undo {run_id}" in a terminal to check it or undo there'


UNDO_SAYS = ("cannot_undo", "not_checked", "only_its_copy", "still_in_project_note", "joined_note", "staged_lost_note")      # whole lines of the confirm box


def undo_preview(p: Paths, run_id: str, *, full=False, read_change=judge) -> dict:
    """What the page's "Undo this run" would do now, from `ccx undo <id>`'s own dry run, for the confirm box.
    LookupError (said on the page) when the page must not offer it: the run or a link going on from it is running,
    it was undone already, git cannot list the files, or the undo would also put back files this run did not leave
    changed (a later commit, the person's own edits elsewhere, other runs' work: `ccx undo` restores everything
    that differs from the run's base). Those go to the terminal, where the dry run lists them first. Checked when
    the button is prepared and again just before it runs."""
    from .landed import proposed_undo, said_whole
    from .workspace import chain_running
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", run_id or ""):
        raise LookupError("bad run id")
    run_dir = p.runs / run_id
    patience = ledger.Patience()
    rec, why = ledger.look_record(run_dir / "run.json", patience=patience)
    if rec is None:
        raise LookupError(f"no ccx run {run_id}" if why == ledger.MISSING else
                          f"{ledger.cannot_read(run_id)}: reload in a moment, or `ccx undo {run_id}` in a terminal")
    if rec.get("state") == "running":
        raise LookupError("this run is running again: undo it after it has finished")
    if said := outlived({**rec, "run_id": run_id}):
        raise LookupError(f"{said}: undo it after that has ended")
    if (run_dir / "undone.json").exists():
        raise LookupError("this run was undone already: reload")
    if two := beside.undo_in_terminal(p, run_id):
        raise LookupError(two)
    busy, unread = chain_running(p, run_id, patience) or (None, None)
    if unread:
        raise LookupError(f"{ledger.cannot_read(unread)}, so nobody can tell whether a run works on these files now: "
                          f"try again in a moment, or `ccx undo {run_id}` in a terminal says more")
    if busy:
        raise LookupError(f"run {busy} goes on from this one and is running, or its agent still is: undo after it has finished")
    try:
        dry = proposed_undo(p, run_id)
    except UndoRecordError as e:                # the reason and the ways out are long: the terminal shows them
        raise LookupError(record_unreadable(run_id)) from e
    except HalfMoved as e:
        raise LookupError(str(e)) from e
    except (OSError, ValueError, KeyError) as e:
        raise LookupError(f"ccx undo could not read this run's snapshot: {e}") from e
    if dry.get("git_error"):
        raise LookupError(dry["git_error"])
    if dry.get("in_project"):
        raise LookupError(f"{dry['in_project']}. `ccx undo {run_id}` in a terminal has it all")
    if dry.get("nothing_to_undo"):
        raise LookupError(dry["nothing_to_undo"])
    if dry.get("changed_since"):
        raise LookupError(dry["apply_blocked"])
    if dry.get("also_undone"):                # #890: the page would undo more than the run it shows
        raise LookupError(f"undo would also undo run(s) {', '.join(dry['also_undone'])}, which went on from this one. "
                          f"`ccx undo {run_id}` in a terminal lists everything first")
    if hidden := dry.get("hidden_from_git"):  # the confirm box has no place to say what stays: terminal
        raise LookupError(f"undo would leave files as the run left them, because git was told to take them for unchanged "
                          f"({', '.join(hidden[:5])}{f' and {len(hidden) - 5} more' if len(hidden) > 5 else ''}). "
                          f"`ccx undo {run_id}` in a terminal lists everything first")
    dry = said_whole(dry)
    only_index = [x for x in dry.get("unstage") or [] if x not in dry["move_aside"] and x not in (dry.get("aliases") or {})]
    if only_index:                            # #896: index-only changes still require a terminal
        raise LookupError(f"undo would also take files out of the git index that it neither puts back nor moves "
                          f"({', '.join(only_index[:5])}). `ccx undo {run_id}` in a terminal lists everything first")
    if dry.get("apply_blocked"):
        raise LookupError(dry["apply_blocked"])
    card = read_change(p, run_id)
    if card.get("note") == "j_bad_record":
        raise LookupError(record_unreadable(run_id))
    own = card.get("changed")
    if own is None:
        raise LookupError(f"ccx has no record of the tree this run left, so the page cannot check what undo would "
                          f"touch: `ccx undo {run_id}` in a terminal lists it first")
    fold = (lambda s: s.casefold()) if os.name == "nt" else (lambda s: s)
    unseen = [n for k in ("line_ends", "untracked", "joined") for n in dry.get(k) or []]     # the run's too, but git shows no change of it in these
    mine = {fold(x) for x in (*(c["path"] for c in own), *unseen)}
    touched = [*dry["restore"], *dry["move_aside"]]      # real names already (git -z), not C-quoted (#1034)
    extra = [x for x in touched if fold(x) not in mine]
    if extra:
        more = f" and {len(extra) - 5} more" if len(extra) > 5 else ""
        raise LookupError(f"undo would also put back files this run did not leave changed ({', '.join(extra[:5])}"
                          f"{more}): a later commit, your own edits or another run's work. `ccx undo {run_id}` in a "
                          "terminal lists everything first; undo there if that is what you want")
    if full:  # A protected preview must show and bind every path, including those after the classic page's limit.
        return dry
    return {"restore": list(dry["restore"])[:UNDO_LIST_MAX],
            "move_aside": list(dry["move_aside"])[:UNDO_LIST_MAX],
            "chain_from": dry.get("chain_from"), **{k: dry[k] for k in UNDO_SAYS if k in dry}}
