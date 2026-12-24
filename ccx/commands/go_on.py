"""What the alarm starts (ccx/alarm.py): go on with the work whose time has come, then set the next alarm or none. Windows
starts it without a window; it is no command to type. Each piece goes on through an ordinary `ccx resume`, with nobody
there to say yes: the caps, permissions and approvals of that moment hold, and what needs a person is refused."""
from __future__ import annotations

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
    """`ccx resume` as `--bg` starts it, so the conversation that gave the work hears of the end."""
    import json

    from ccx import ledger, standby
    from ccx.commands.common import detach
    rec, rid = one["rec"], ledger.new_run_id(p)
    before = rec["went_on"].get("n") if isinstance(rec.get("went_on"), dict) else 0
    came = {"at": time.time(), "why": one["why"], "n": (before or 0) + 1}
    standby.starts(p, one)
    argv = ["resume", rec["run_id"], TEXT.format(why=WHY[one["why"]])] + (["--from", rec["caller"]] if rec.get("caller") else [])
    return rid, detach(argv, p.runs / rid / "bg.log", {"CCX_RUN_ID": rid, "CCX_LEAD_VIEW": "full", "CCX_HUB": str(p.hub),
                                                       standby.WENT_ON: json.dumps(came)})


def _not_now(p, rec: dict) -> str | None:
    """Why it waits a little longer."""
    from ccx import folderhold, netlook
    if folderhold.at_work(p, Path(rec["cwd"])):
        return "somebody is at work there"
    end = time.monotonic() + NET_S
    while netlook.offline(rec.get("agent") or rec["to"], os.environ):
        if time.monotonic() > end:
            return "no network"
        time.sleep(5)
    return None


def _never(p, cfg: dict, rec: dict) -> str | None:
    from ccx.commands.delegation import plain_l0
    return "its project asks before each piece of work (level L0)" if plain_l0(p, cfg, rec["cwd"]) else None


def go(p) -> None:
    from ccx import awake, recover, standby
    from ccx.config import load_config
    from ccx.stop import dispatch_mark
    recover.sweep(p)
    works, later, looked = {}, [], 0.0       # run id -> (its folder, the id of the run that goes on with it, process)
    while True:
        for rid, (_, new, proc) in list(works.items()):
            if proc.poll() is None:
                continue
            del works[rid]
            looked = 0.0
            if rid in standby.listed(p):                    # taken over by the new run otherwise, as its first act
                standby.tell(p, rid, f"ccx tried and was refused: see ccx show {new}")
                standby.settle(p, [rid])
        if not looked or time.monotonic() - looked >= LOOK_S:
            looked, cfg = time.monotonic(), load_config(p)
            if not standby.on(p, cfg) or dispatch_mark(p).exists():
                standby.clear(p)
                return
            go_now, never = standby.due(p)
            mains, later = awake.on_mains(), []
            for one in go_now:
                rec, rid = one["rec"], one["rec"]["run_id"]
                if rid in works:
                    continue
                if no := _never(p, cfg, rec):
                    never[rid] = no
                elif (not mains or len(works) >= int(cfg["defaults"].get("max_parallel", 3))
                      or os.path.normcase(rec["cwd"]) in {folder for folder, *_ in works.values()} or _not_now(p, rec)):
                    later.append(one)
                else:
                    works[rid] = os.path.normcase(rec["cwd"]), *_start(p, one)
            for rid, why in never.items():
                if why:
                    standby.tell(p, rid, why)
            if never:
                standby.settle(p, never)
        if not works:
            standby.settle(p, later=later, again=time.time() + AGAIN_S)
            return
        time.sleep(1)


def main(hub: str) -> int:
    from ccx import oslock
    from ccx.config import Paths
    p = Paths(Path(hub))
    if not p.state.is_dir():                                # ccx's folder was moved or deleted: the entry goes too
        from ccx import alarm
        alarm.drop(p.hub)
        return 0
    os.environ["CCX_HUB"] = str(p.hub)
    try:
        with oslock.hold(p.state / "go-on-work.lock", 0.0, "going on by itself"):
            try:
                go(p)
            except Exception:  # noqa: BLE001 — nobody sees it here: kept in a file, and looked at again later
                import traceback

                from ccx import standby
                (p.state / "go-on-error.txt").write_text(traceback.format_exc(), encoding="utf-8")
                waiting = [{"rec": {"run_id": rid}, "cut": e.get("cut")} for rid, e in standby.listed(p).items()
                           if e.get("at")]
                standby.settle(p, later=waiting, again=time.time() + AGAIN_S)
    except oslock.Busy:
        pass                                                # the one at work sets the next alarm
    return 0


if __name__ == "__main__":
    sys.path[0] = str(Path(__file__).resolve().parents[2])
    if (_exe := Path(sys.executable).with_name("python.exe")).is_file():
        sys.executable = str(_exe)                          # what this starts has its output in a file, and no window
    os.chdir(Path(__file__).anchor)                         # not in the way of a folder somebody wants to move
    import ccx  # noqa: F401 — no window for what it starts
    sys.exit(main(sys.argv[1]))
