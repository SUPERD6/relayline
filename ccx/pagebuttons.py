"""The ccx commands a button of the page may run: which only record something, which start an agent, and which need a check
that it is the person. Nothing here runs one."""
from __future__ import annotations

from . import printed
from .viewdata import _at, _q

# K6: the ccx commands a button may run from the page (`run: true`); anything else is shown to copy. Each spends
# (starts a sub-agent: runs in the background) or only records something (runs at once, waits for its answer).
# `undo` puts back the files of one write run (from ccx's own snapshot; new files are moved aside, never deleted)
# and starts nothing; `q accept` merges finished worktree pieces and runs their checks, so it runs in the
# background like a spending one, but it starts no agent (a demo hub may run it: it only touches demo data).
RUNS = {("verify",): "record", ("stop",): "record", ("q", "done"): "record", ("q", "budget"): "record",
        ("handoff",): "record",       # U7: the switch-lead panel; writes a note in the project, starts nothing
        ("undo",): "record", ("q", "accept"): "long",
        ("resume",): "spend", ("run",): "spend", ("q", "resume"): "spend",
        ("q", "run"): "spend"}        # q run --retry ID: a piece that was stopped, which q resume leaves alone

PERSON_KINDS: dict[tuple, str | None] = {
    ("verify",): "verify", ("q", "done"): "accept", ("q", "accept"): "merge", ("undo",): "undo",
    ("resume",): "spend", ("run",): "spend", ("q", "resume"): "spend", ("q", "run"): "spend",
    ("stop",): None, ("handoff",): None, ("q", "budget"): None,
}

FILLS = ("{reason}", "{note}", "{usd}")          # filled in by the page's form, checked by the server (fill())


def _button_key(argv: list[str]) -> tuple[str, ...]:
    """The command words used for both the button allowlist and person checks."""
    if not argv or argv[0] != "ccx":
        return ()
    words = [x for x in argv[1:] if not x.startswith("-")]
    # Only a person at the CLI may lift a pause. argparse accepts abbreviated long options too.
    if words[:1] == ["stop"] and any(arg in ("--l", "--li", "--lif", "--lift") for arg in argv):
        return ()
    if argv[1:3] == ["q", "--cwd"]:                  # ccx q --cwd ROOT resume | run
        words = ["q", *argv[4:5]]
    return tuple(words[:2] if words[:1] == ["q"] else words[:1])


def _op(argv: list[str]) -> str | None:
    """'record' | 'long' | 'spend' for a ccx command a button may run, else None (shown to copy only)."""
    return RUNS.get(_button_key(argv))


def person_kind(argv: list[str]) -> str | None:
    """The verified grant kind for a button, independent of the current dashboard mode."""
    key = _button_key(argv)
    if key == ("run",):
        for i, arg in enumerate(argv):
            if arg == "--":
                break
            if arg == "--mode=write" or (arg == "--mode" and argv[i + 1:i + 2] == ["write"]):
                return "write_mode"
    # New runnable commands require verification until explicitly classified.
    return PERSON_KINDS.get(key, "spend") if key in RUNS else None


def _btn(label: str, cmd, style: str = "", prose: bool = False) -> dict:
    """A button. cmd is an argv list (a ccx command: maybe runnable from the page) or a string (copy only). prose:
    the string is a message for the person to give the lead, not a command (the page labels it so)."""
    if isinstance(cmd, str):
        out = {"label": label, "cmd": cmd, "style": style, "run": False}
        if prose:
            out["prose"] = True
        return out
    op = _op(cmd)
    out = {"label": label, "cmd": " ".join(x if x in FILLS else _at(x) if before == "--cwd" else _q(x) for before, x in zip(["", *cmd], cmd)), "argv": cmd, "style": style,
           "run": op is not None, "spends": op == "spend", "person": person_kind(cmd)}
    if op == "long":
        out["bg"] = True                             # runs in the background, spends nothing (q accept)
    return out


def _diff_cmd(rec: dict) -> str:
    files = (rec.get("result") or {}).get("files_changed") or []
    cwd = rec.get("cwd") or "."
    words = [str(x) for x in (cwd, *files[:8])]                        # names must stay exact, or none is written
    exact = all(printed.one_word(x) == x and "\\\\" not in x for x in words) and "".join(words).count("%") < 2
    return f"git -C {_q(cwd)} diff -- " + " ".join(_q(f) for f in files[:8]) if files and exact else \
        f"ccx show {rec['run_id']} --full"
