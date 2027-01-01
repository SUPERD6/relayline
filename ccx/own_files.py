"""ccx's own settings and approval files, compared before and after an acceptance command. That command runs the code
a sub-agent just wrote, with the person's rights. ccx cannot keep it from writing to them; it can see that they
changed."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path

from .config import Paths, user_config_file
from .holds import FOLDERS
from .runroot import queue_piece

TYPED, LOOKED, TESTS, STOPPED = "typed-checks", "looked", "project-tests", "dispatch-stopped.json"          # TESTS: testcmd.NAME
MAY_CHANGE = "may-change"                 # firstchange._yes: the projects that AIs may change files in
QUEUES = "queues"                       # queuecopy.folder: the queue lines ccx wrote
FIELDS = ("own_files_changed", "own_files_longer")


def fixed(p: Paths) -> list[Path]:
    """Files only a person's own command writes: where the hub is, its settings, and what each project allows."""
    return [user_config_file(), p.settings, p.user_tiers, p.state / "layout.toml", p.state / "autonomy.json",
            p.state / "walk.json", p.state / "modules.json"]


def growing(p: Paths) -> list[Path]:
    """Files ccx itself appends to at any time, from any window: what was there stays as it was."""
    return [p.state / "grants.jsonl"]


def _read(f: Path) -> bytes | str:
    """What is in it, or why it cannot be read."""
    for i in range(10):
        try:
            return f.read_bytes()
        except OSError as e:
            if not (os.name == "nt" and isinstance(e, PermissionError)) or i == 9:
                return type(e).__name__
        time.sleep(0.05)                                    # Windows: somebody writes it for a moment
    return ""


def _digest(data: bytes | str) -> str:
    return hashlib.sha256(data).hexdigest() if isinstance(data, bytes) else data


def _hold(data: bytes | str) -> str:
    """The same thing found again writes the same hold, with another time and number."""
    try:
        return json.dumps({k: v for k, v in json.loads(data).items() if k not in ("at", "nr")}, sort_keys=True)
    except (ValueError, TypeError, AttributeError, RecursionError):
        return _digest(data)


def _whole(x: bytes | str) -> bytes | str:
    """Up to the last end of line: another window may be in the middle of adding one."""
    return x[:x.rfind(b"\n") + 1] if isinstance(x, bytes) else x


def _queues(p: Paths) -> dict[Path, tuple[object, bytes | str]]:
    """The queue records: (whose each is, its lines without the first one, which ccx changes when a folder moves)."""
    out = {}
    for f in (p.state / QUEUES).glob("*.jsonl"):
        if re.fullmatch("[0-9a-f]{64}", f.stem):
            head, _, lines = x.partition(b"\n") if isinstance(x := _whole(_read(f)), bytes) else (b"", b"", x)
            try:
                whose = [json.loads(head).get(k) for k in ("root", "node")]
            except (ValueError, AttributeError, RecursionError):
                whose = None
            out[f] = whose, lines
    return out


def _lost(was: dict, now: dict) -> list[Path]:
    """The queue records of which a line that was there is gone or another one. ccx itself adds lines, and gives a file
    another name or first line when a folder moved; then its lines are looked for in the others. Only a queue that the person
    begins anew loses what it had."""
    def there(f: Path, whose, lines) -> bool:
        if f in now and now[f][0] == whose:
            return isinstance(now[f][1], bytes) and now[f][1].startswith(lines)
        return any(isinstance(x, bytes) and x.startswith(lines) for g, (_, x) in now.items() if was.get(g) != now[g])
    return [f for f, (whose, lines) in was.items() if isinstance(lines, bytes) and not there(f, whose, lines)]


def files_in(d: Path) -> dict[str, Path]:
    """The files in and below `d`, without the ones ccx is just writing."""
    return {os.path.relpath(os.path.join(at, n), d): Path(at, n)
            for at, _, names in os.walk(d) for n in names if not n.endswith(".tmp")}


def _holds(p: Paths) -> dict[Path, str]:
    return {f: _hold(_read(f)) for x in FOLDERS for f in files_in(p.state / x).values()}


def look(p: Paths) -> dict:
    lists = {f: _read(f) for f in growing(p)}
    folders = [p.state / x for x in (*FOLDERS, TYPED, LOOKED, MAY_CHANGE, TESTS, QUEUES)]
    return {"fixed": {f: _digest(_read(f)) for f in fixed(p)},
            "growing": {f: _whole(x) for f, x in lists.items()}, "queues": _queues(p),
            "begun": _digest(_read(p.state / QUEUES / "begun.json")),
            "tests": {n: _digest(_read(f)) for n, f in files_in(p.state / TESTS).items()}, "holds": _holds(p), "stopped": (p.state / STOPPED).exists(),
            **{x: set(files_in(p.state / x)) for x in (TYPED, LOOKED, MAY_CHANGE)},
            # a link in place of one of them, with the same in it
            "real": {f: os.path.realpath(f) for f in (*fixed(p), *lists, *folders)}}


def approved(lines: bytes) -> bool:
    for line in lines.splitlines():
        try:
            if json.loads(line).get("state") == "approved":
                return True
        except (ValueError, AttributeError, RecursionError):
            return True                                     # not a line of ccx's
    return False


def compare(p: Paths, before: dict) -> tuple[list[str], list[str]]:
    """(what is no longer as it was, which lists of approvals got longer). The second is what a lead that approves
    something meanwhile does as well, so it is only said; the first a person hardly ever does during a check."""
    now = look(p)
    changed = [f for f, was in before["real"].items() if now["real"][f] != was]
    changed += [f for f, was in before["fixed"].items() if now["fixed"][f] != was]
    longer = []
    for f, was in before["growing"].items():
        new, had = now["growing"][f], b"" if was == "FileNotFoundError" else was
        if new == was:
            continue
        if not (isinstance(new, bytes) and isinstance(had, bytes) and new.startswith(had)):
            changed.append(f)
        elif approved(new[len(had):]):
            longer.append(f.name)
    # a hold that appears is ccx's own; one that is gone, or is about something else now, lets work go on
    changed += [f for f, was in before["holds"].items() if now["holds"].get(f) != was]
    if lost := _lost(before["queues"], now["queues"]):        # once more: another window may have been giving one its name
        changed += [f for f in _lost(before["queues"], _queues(p)) if f in lost]
    if before["begun"] not in ("FileNotFoundError", now["begun"]):
        changed.append(p.state / QUEUES / "begun.json")
    if before["stopped"] and not now["stopped"]:
        changed.append(p.state / STOPPED)
    if before[TYPED] - now[TYPED]:
        changed.append(p.state / TYPED)
    longer += [x for x in (TYPED, LOOKED, MAY_CHANGE) if now[x] - before[x]]
    if before["tests"] != now["tests"]:          # a click for another job, at the page, while this one is tested
        longer.append(TESTS)
    return list(dict.fromkeys(map(str, changed))), longer


def said(changed: list[str], then: str = ", then run only the check again") -> str:
    return (f"ccx's own files changed while the check ran ({', '.join(changed)}), by the check or by somebody else "
            "at that moment: this result does not count, which says nothing about the work; look at them, put back "
            f"what you did not change yourself{then}")


def said_longer(names: list[str]) -> str:
    return (f"own_files: approvals were added or changed while the check ran ({', '.join(names)}): if neither you, your lead nor "
            "a queue that split a piece gave one just then, look at them in ccx's hub before you go on")


def spoil(check: dict, changed: list[str]) -> None:
    """Make `check` a result that does not count, and say why."""
    check.update(own_files_changed=changed, passed=False, status="check_broken",
                 broken=said(changed) if check.get("cmd") else said(changed, "; then look over the change"))
    if check.get("exit") == 0:
        check.pop("login_hint", None)                       # it says "this check passed"


def kept(check: dict) -> dict:
    return {k: check[k] for k in FIELDS if check.get(k)}


def of_run(rec: dict) -> dict:
    """What the checks of a run saw. `own_files_longer` is of all of them (check_baseline.Checks)."""
    c = rec.get("check") or {}
    return kept({**c, "own_files_longer": rec.get("own_files_longer") or c.get("own_files_longer")})


def accept_with(rec: dict) -> list[str]:
    """The commands that take the run's work once its check passed. A queue's piece waits for the queue's own word; two
    commands: they are good only in the project's folder, which is not known here."""
    if not (piece := queue_piece(rec)):
        return [f"ccx verify {rec['run_id']} --ok 1"]
    where, i = piece
    return [f"ccx q{where} done {i} --ok 1"] if where else [f"ccx q done {i} --ok 1", f"ccx q accept {i}"]


def then(rec: dict) -> str:
    """How to go on: the work of the run `rec` need not be done again."""
    c, ok = rec["check"], accept_with(rec)
    again = f"`{c['cmd']}` in the run's folder, and when it passes" if c.get("cmd") else "when it is right"
    return (f"{c.get('broken') or said(c['own_files_changed'])}: {again} " + " and ".join(f"`{x}`" for x in ok)
            + (", both in the project's folder" if ok[1:] else ""))


def note(out: dict, seen: dict) -> None:
    """Put what a check (or a run's record) saw on a receipt or a row that has no check of its own to show it in."""
    out.update(kept(seen))
    words = [f(seen[k]) for k, f in zip(FIELDS, (said, said_longer)) if seen.get(k)]
    if words:
        out["needs_lead"] = "; ".join([*([out["needs_lead"]] if out.get("needs_lead") else []), *words])
