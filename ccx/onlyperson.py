"""What only the person decides: landing work in the project's own branch, raising what may be spent, letting ccx change a
project's files, and clearing files or records away.

A sub-agent ccx started can type any ccx command. The ones in TABLE are not done for it: what it asked for is kept in
`<hub>/ccx/only-person/<id>.json`, and ccx/waiting.py shows it to the person with the line to type if they agree. A leading
AI at the person's own terminal cannot be told from the person for certain, so it is not stopped: what it did is written to
`done.jsonl` there, and the next session's start tells the person (`to_tell`). None of this holds a program that sets out
to pass ccx by (docs/threat-model.md).

"yes" is a word said for the person or for the lead who judges the work: it is not kept, and only a sub-agent that is
known to be one is refused, since a lead says it all day."""
from __future__ import annotations

import contextlib
import json
import os
import re
import time
from pathlib import Path

from . import printed
from .tailread import write_json

FOLDER = "only-person"
DAYS = 3                    # an answer that did not come in this time is a no, as for a job put off (putoff.DAYS)
MOST = 50                   # requests kept: an AI that asks without end does not fill the list
WORDS = {"merge": "land work in the project's branch", "cap": "change what may be spent",
         "write": "change what AIs may do in a project", "settings": "change ccx's settings",
         "delete": "clear files or records away"}
CAPS = ("run.", "billing.")
RIGHTS = ("autonomy.", "security.")


def _setting(a) -> str:
    return "cap" if a.key.startswith(CAPS) else "write" if a.key.startswith(RIGHTS) else "settings"


def _yes(*flags):
    return lambda a: any(getattr(a, x, None) for x in flags) and "yes"


# command, subcommand (None: it has none) -> (what it would do: one of WORDS or "yes", or None when these arguments do
# nothing of the kind; is it one that the person is told of when a leading AI does it). tests/test_onlyperson.py names
# every other command.
TABLE = {
    ("autonomy", "merge"): (lambda a: a.apply and "merge", False),          # never into a protected branch (automerge.py)
    ("autonomy", "set"): (lambda a: "write", True),
    ("q", "accept"): (lambda a: not a.dry_run and "merge", lambda a: a.into_protected),
    ("q", "budget"): (lambda a: not a.lower_only and "cap", lambda a: _raises(a)),
    ("config", "set"): (_setting, lambda a: _setting(a) != "settings"),
    ("setup", None): (lambda a: "settings", False),
    ("project", "prune"): (lambda a: a.apply and "delete", False),          # these four keep a copy or can be undone
    ("archive", None): (lambda a: a.apply and "delete", False),
    ("repair", None): (lambda a: a.apply and "delete", False),
    ("uninstall", None): (lambda a: a.apply and "delete", False),
    **{x: (_yes("approved", "autonomy", "proposal", "rules_ok"), False) for x in (("run", None), ("q", "run"), ("q", "resume"))},
    ("q", "add"): (_yes("check"), False),                   # a check typed there runs as given, one from a plan does not
    ("q", "done"): (lambda a: "yes", False),
    ("q", "decide"): (lambda a: "yes", False),
    ("verify", None): (lambda a: (a.ok or a.dismiss or a.sample and not a.list) and "yes", False),     # --ok 0 says no
    ("held", None): (_yes("ok"), False),
}


def _raises(a) -> bool:
    """Does `ccx q budget` lift a limit that is there? Setting the first one, or a lower one, does not."""
    from . import queue, queuerules
    try:
        now = queue.current_budget(queuerules._root(a))
    except (OSError, ValueError):
        return True                                         # what is there cannot be read: rather say it once too often
    return now is not None and not a.usd <= now


def asked(a) -> tuple[str, bool] | None:
    """(which of WORDS, or "yes", this command line would do, is it one to tell the person of), or None: anyone may do it."""
    sub = getattr(a, f"{a.cmd}_cmd", None)
    does, tell = TABLE.get((a.cmd, sub)) or (lambda a: None, False)
    what = does(a)
    return (what, bool(tell(a) if callable(tell) else tell)) if what else None


def through(a, argv: list[str], run) -> int:
    """`run(a)`, unless this command is the person's and a sub-agent typed it: then it is kept for them and not done."""
    said = asked(a)
    if not said:
        return run(a)
    from . import nested                                    # not for every command (#1686)
    from .config import paths
    from .lead import a_person, lead_identity
    what, tell = said
    if what == "yes":
        if why := nested.inside_job(paths(), sure=True):
            print(json.dumps({"ok": False, "refused": "only the person", "why": "only the person, or the AI that leads "
                              f"for them, may say yes to work or judge it, and {why}", "next": "do not try another way: "
                              "say in your result what they should decide, and why"}, ensure_ascii=False, indent=2))
            return 2
        return run(a)
    p, row = paths(), _request(a, argv, what)
    why = nested.inside_job(p)
    if why and not (why.startswith("ccx cannot tell") and a_person()):
        kept = _keep(p, row, why)
        print(json.dumps({
            "ok": False, "refused": "only the person", "why": f"only the person may {WORDS[what]}, and {why}",
            "kept_for_the_person": kept,
            "next": "do not try another way: go on without it, and " + (
                "say in your result that this waits for the person; `ccx now` shows it to them" if kept else
                "say in your result what you asked for and why: ccx could not write it down")}, ensure_ascii=False, indent=2))
        return 2
    code = run(a)
    if not code:
        with contextlib.suppress(OSError):                  # what waited for the person's own hand is done now
            _file(p, row["id"]).unlink(missing_ok=True)
        if tell and (who := lead_identity()) != "user":
            _note(p, row, who)
    return code


def _request(a, argv: list[str], what: str) -> dict:
    """What was typed, as the person is shown it: `line` can be typed as it stands in bash, cmd and PowerShell, or is None."""
    from hashlib import sha256
    try:
        folder = Path(getattr(a, "cwd", None) or os.getcwd()).resolve()
    except OSError:                                         # the folder it was typed in is gone
        folder = Path(".")
    words, rest = [], iter(argv)
    for x in rest:
        if hasattr(a, "cwd") and x.partition("=")[0] == "--cwd":
            if x == "--cwd":
                next(rest, None)
            continue
        words.append(x)
    parts = [x if re.fullmatch(r"--?[a-z][a-z-]*(=[A-Za-z0-9._:/-]+)?", x) else printed.word(x) for x in words]
    if hasattr(a, "cwd"):                                   # the person's terminal is somewhere else
        at = str(folder)
        at += "\\" * (len(at) - len(at.rstrip("\\")))         # one before the closing quote would take it along
        parts += ["--cwd", f'"{at}"' if printed.inside_quotes(at) == at else None]
    line = None if None in parts else " ".join(["ccx", *parts])
    short = " ".join(["ccx", *(x if re.fullmatch(r"[A-Za-z0-9._:/=-]{1,60}", x) else "…" for x in words)])
    said = " ".join(["ccx", *words])
    return {"id": sha256(f"{said}\n{folder}".encode("utf-8", "replace")).hexdigest()[:12], "what": what,
            "line": line, "said": printed.one_line(said, 300), "short": printed.one_line(short, 200),
            "folder": str(folder), "at": time.time()}


def _file(p, rid: str) -> Path:
    return p.state / FOLDER / f"{rid}.json"


def _keep(p, row: dict, why: str) -> bool:
    """False: it could not be written, or too many wait already."""
    there = list((p.state / FOLDER).glob("*.json"))         # before reading: one that comes in meanwhile is not old
    have = waiting(p)[0]
    for f in there:
        if f.stem not in {x["id"] for x in have}:
            with contextlib.suppress(OSError):
                f.unlink()
    if len(have) >= MOST and row["id"] not in {x["id"] for x in have}:
        return False
    run = os.environ.get("CCX_PARENT_RUN") or next(iter(re.findall(r"ccx job ([\w-]+)", why)), "")
    agent = None
    if printed._is_run_id(run):
        from . import ledger
        with contextlib.suppress(OSError, ValueError, RecursionError, AttributeError):
            rec = ledger.read_record(p.runs / run / "run.json")
            agent = rec.get("agent") or rec.get("to")
    write_json(_file(p, row["id"]), {**row, "run": run, "who": agent if isinstance(agent, str) else ""})
    return _file(p, row["id"]).is_file()


def waiting(p) -> tuple[list[dict], int]:
    """(what sub-agents asked for that waits for the person, how many files could not be read). Reads only."""
    out, bad = [], 0
    for f in sorted((p.state / FOLDER).glob("*.json")):
        try:
            row = json.loads(f.read_text(encoding="utf-8"))
            if not (row["what"] in WORDS and row["id"] == f.stem and isinstance(row["line"], str | None)
                    and all(isinstance(row[k], str) for k in ("said", "folder", "who", "run"))):
                raise ValueError("not a request")
            if time.time() - row["at"] < DAYS * 86400:
                out.append(row)
        except FileNotFoundError:
            continue
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            bad += 1
    return out, bad


def _note(p, row: dict, who: str) -> None:
    with contextlib.suppress(OSError):
        f = p.state / FOLDER / "done.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)
        with f.open("a", encoding="utf-8", newline="") as out:
            out.write(json.dumps({"at": row["at"], "what": row["what"], "who": who, "line": row["short"]}) + "\n")


def to_tell(p) -> list[dict]:
    """What leading AIs did in the person's place that no session's start has told yet (`told`), oldest first."""
    try:
        lines = (p.state / FOLDER / "done.jsonl").read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return []
    try:
        since = float(json.loads((p.state / FOLDER / "told").read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        since = 0.0
    out = []
    for x in lines[-MOST:]:
        with contextlib.suppress(ValueError, KeyError, TypeError):
            row = json.loads(x)
            if row["at"] > since and isinstance(row["line"], str) and isinstance(row["who"], str):
                out.append(row)
    return out


def told(p, rows: list[dict]) -> None:
    write_json(p.state / FOLDER / "told", max(x["at"] for x in rows))
