"""What the alarm starts (ccx/alarm.py): go on with the work whose time has come, then set the next alarm or none. Windows
starts it without a window; it is no command to type. A run goes on through an ordinary `ccx resume`, a queue through
`ccx q run`, with nobody there to say yes: the caps, permissions and approvals of that moment hold, and what needs a person is
refused."""
from __future__ import annotations

import contextlib
import os
import sys
import time
from pathlib import Path

LOOK_S = 60.0           # what is due, and whether it is plugged in, while something is at work
AGAIN_S = 1800.0        # on battery, no network, somebody at work in the folder: looked at again then
NET_S = 300.0           # after waking up or starting, the network needs a moment
TEXT = ("Go on with this task: you were stopped in the middle of it ({why}). See first what is already done, and do not do "
        "it twice.")
WHY = {"quota": "a usage limit", "restart": "the computer went down"}


def _start(p, one: dict):
    """`ccx resume` as `--bg` starts it, so the conversation that gave the work hears of the end (wake.after_bg). (id of the
    new run, its process), or None: it is not to start any more."""
    import json

    from ccx import lead, ledger, standby, unattended
    from ccx.commands.common import detach
    from ccx.config import hub_env, load_config
    cfg = load_config(p)                                    # as it is now, after the wait for the network
    rec, rid = one["rec"], ledger.new_run_id(p)
    before = rec["went_on"].get("n") if isinstance(rec.get("went_on"), dict) else 0
    came = {"at": time.time(), "why": one["why"], "n": (before or 0) + 1}
    if _never(p, cfg, rec) or not standby.starts(p, cfg, one, rid):
        return None
    argv = ["resume", rec["run_id"], TEXT.format(why=WHY[one["why"]])] + (["--from", rec["caller"]] if rec.get("caller") else [])
    env = {"CCX_RUN_ID": rid, "CCX_LEAD_VIEW": "full", **hub_env(p), unattended.WENT_ON: json.dumps(came),
           lead.BEHIND: "ccx", "CCX_UNHEARD": "1"}
    try:
        proc = detach(argv, p.runs / rid / "bg.log", env)
    except Exception:
        standby.not_started(p, rec["run_id"])
        raise
    ledger.note_background(p.runs / rid, rec.get("cwd"), ledger.hidden_on_list({**rec, "dismissed": None}), getattr(proc, "pid", None))
    return rid, proc


def _start_list(p, one: dict):
    """The same for the queue of a folder: its `ccx q run`, as `--bg` starts it."""
    from ccx import listwake
    from ccx.commands import list_on
    return list_on.start(p, one["root"], *got) if (got := listwake.starts(p, one)) else None


def _not_now(p, cfg: dict, tool: str, cwd: Path, second: str | None = None) -> str | None:
    """Why it waits a little longer. The network, which may take minutes, comes first: the rest holds right before it starts.
    `tool`: whose service is looked for; for one that is not named, or a module that is off now, another's."""
    from ccx import awake, backup, diskroom, folderhold, netlook
    from ccx.agents import NAMES
    tool = tool if tool in NAMES else NAMES[0]
    from ccx.config import no_hub
    from ccx.delegate import require_space
    if why := no_hub(p):
        return why
    end = time.monotonic() + NET_S
    while awake.on_mains() and netlook.offline(tool, os.environ):
        if time.monotonic() > end:
            return "no network"
        time.sleep(5)
    try:
        require_space(cfg, p, cwd)
    except diskroom.DiskFull:
        return "too little room on a disk"
    return ("on battery" if not awake.on_mains() else f"there is no {cwd.anchor}" if not cwd.exists() else
            "ccx's data is being put back" if backup.under_way(p) else
            "somebody is at work there" if folderhold.at_work(p, cwd) or second and folderhold.at_work(p, Path(second)) else None)


def _never(p, cfg: dict, rec: dict) -> str | None:
    from ccx.autonomy import plain_l0
    from ccx.beside import second
    return "its project asks before each piece of work (level L0)" if any(plain_l0(p, cfg, x) for x in (rec["cwd"], second(rec)) if x) else None


def go(p) -> None:
    from ccx import beside, folderhold, ledger, listwake, snapshots, standby, waitlist
    from ccx.available import why_not_paid
    from ccx.commands.list_on import left_alone
    from ccx.config import load_config
    from ccx.stop import dispatch_mark
    broke: list[str] = []

    @contextlib.contextmanager
    def failed(rid: str):
        """What goes wrong with one does not hold up the others."""
        try:
            yield
        except Exception:  # noqa: BLE001 — kept in a file, as in `main`
            _keep(p)
            broke.append(rid)
    snapshots.sweep(p)
    waits: set[str] = set()                  # runs not to be started again now
    seconds: dict = {}                       # run id -> the working tree of its second folder
    works, later, looked = {}, [], 0.0       # run id or queue folder -> (its working tree, the id of the run that goes on
                                             # with it or the log, process)
    while True:
        for rid, (_, new, proc) in list(works.items()):
            if proc.poll() is None:
                continue
            del works[rid]
            looked = 0.0
            if rid in waitlist.listed(p):                   # taken over by the new run otherwise, as its first act
                with failed(rid):
                    rec = ledger.load_run(p, rid)
                    if why_not_paid(p, load_config(p), rec.get("agent") or rec["to"], rec.get("model")):
                        standby.not_started(p, rid)         # its quota was read anew by then: it waits
                        waits.add(rid)
                if rid in waits or rid in broke:
                    waits.add(rid)
                    continue
                waitlist.tell(p, rid, f"ccx tried and was refused: see ccx show {new}")
                standby.settle(p, [rid])
            elif listwake.refused(p, rid):
                standby.stumbled(p, time.time() + AGAIN_S, [rid])
        if not looked or time.monotonic() - looked >= LOOK_S:
            looked, cfg = time.monotonic(), load_config(p)
            if not standby.on(p, cfg) or dispatch_mark(p).exists():
                waitlist.clear(p, why="it was switched off")
                return
            if not standby.runs_on(p, cfg):
                waitlist.clear(p, why="it was switched off", runs_only=True)
            go_now, never = standby.due(p, cfg, failed)
            lists = listwake.due(p, cfg, failed, works, time.time() + AGAIN_S, left_alone)
            later = []
            for one in go_now + lists:
                rec, rid = one.get("rec"), one["key"]
                if rid in works:
                    continue
                with failed(rid):
                    cwd = Path(rec["cwd"]) if rec else one["root"]
                    here = folderhold.tree(cwd)
                    both = [here, *([folderhold.tree(Path(two))] if (two := beside.second(rec)) else [])]
                    if rec and (no := _never(p, cfg, rec)):
                        never[rid] = no
                    elif (len(works) >= int(cfg["defaults"].get("max_parallel", 3))
                          or any(folderhold.shared(x, y) for x in both for k, (tree, *_) in works.items() for y in (tree, *seconds.get(k, ())))
                          or _not_now(p, cfg, rec.get("agent") or rec["to"] if rec else one["to"], cwd, beside.second(rec))
                          or rid in waits or rec and why_not_paid(p, cfg, rec.get("agent") or rec["to"], rec.get("model"))):
                        later.append(one)
                    elif started := _start(p, one) if rec else _start_list(p, one):
                        works[rid], seconds[rid] = (here, *started), both[1:]
                    else:
                        looked = 0.0                        # `due` says why not
            if broke:
                standby.stumbled(p, time.time() + AGAIN_S, broke)
                broke.clear()
            for rid, why in never.items():
                if why:
                    waitlist.tell(p, rid, why)
            if never:
                standby.settle(p, never)
        if not works and looked:
            standby.settle(p, later=later, again=time.time() + AGAIN_S)
            return
        if works:
            time.sleep(1)


def _keep(p) -> None:
    """Nobody sees an error here."""
    import traceback
    (p.state / "go-on-error.txt").write_text(traceback.format_exc(), encoding="utf-8")


def main(hub: str) -> int:
    import threading

    from ccx import awake, oslock, overflow
    from ccx.config import Paths, hub_env
    p = Paths(Path(hub))
    if not p.state.is_dir():                                # ccx's folder was moved or deleted: the entry goes too
        from ccx import alarm
        alarm.drop(p.hub)
        return 0
    os.environ.update(hub_env(p))
    try:
        with oslock.hold(p.state / "go-on-work.lock", 0.0, "going on by itself"):
            over = threading.Event()        # a computer that was woken goes back to sleep within minutes otherwise
            threading.Thread(target=awake.keep, args=(over,), daemon=True).start()
            try:
                os.environ[overflow.ALONE] = "1"            # also for what it starts
                go(p)
            except Exception:  # noqa: BLE001 — looked at again later
                from ccx import standby
                _keep(p)
                standby.stumbled(p, time.time() + AGAIN_S)
            finally:
                over.set()
                del os.environ[overflow.ALONE]
    except oslock.Busy:
        pass                                                # the one at work sets the next alarm
    return 0


if __name__ == "__main__":
    sys.path[0] = str(Path(__file__).resolve().parents[2])
    if (_exe := Path(sys.executable).with_name("python.exe")).is_file():
        sys.executable = str(_exe)                          # what this starts has its output in a file, and no window
    os.chdir(Path(__file__).anchor)                         # not in the way of a folder somebody wants to move
    os.environ["CCX_HUB"] = sys.argv[1]                     # before the first import: the modules of that hub count, too
    if sys.argv[2:] != ["named"]:                           # by a person, with CCX_HUB, where the work was started
        os.environ["CCX_HUB_FROM"] = f"file:{sys.argv[1]}"
    import ccx  # noqa: F401 — no window for what it starts
    sys.exit(main(sys.argv[1]))
