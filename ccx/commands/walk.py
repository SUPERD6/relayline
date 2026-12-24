"""`ccx walk`: how this project's page is started, for going through its steps after a run (ccx/walk.py)."""
from __future__ import annotations

from pathlib import Path

from .. import ledger, walk
from ..config import paths
from .common import _out
from .held import _a_person


EXAMPLE = '--start "npm run dev -- --port {port}" --url "http://localhost:{port}/"'


def cmd_walk(a) -> int:
    p, folder = paths(), Path(a.dir or ".").resolve()
    if a.what == "show":
        if not a.dir:
            raise ValueError("ccx walk show RUN")
        rec = ledger.load_run(p, a.dir)
        if not (w := rec.get("walk")):
            raise ValueError(f"run {rec['run_id']}: ccx did not go through a page (`ccx walk` says whether it is set up)")
        shots = p.runs / rec["run_id"] / "walk"
        _out({"run_id": rec["run_id"], "state": w["state"], **({"why": w["why"]} if w.get("why") else {}),
              "steps": walk.rows(w), **({"not_tried": w["not_touched"]} if w.get("not_touched") else {}),
              "pictures": [str(shots / s["shot"]) for s in w.get("steps") or [] if s.get("shot")]})
        return 0
    if a.what in ("set", "off"):
        if not folder.is_dir():
            raise ValueError(f"no such folder: {folder}")
        if not _a_person():
            raise ValueError(f"only a person at a terminal can say how the page is started: ask them to type `ccx walk {a.what}`")
        if a.what == "off":
            _out({"project": str(walk.home(folder)), "was_on": walk.forget(p, folder)})
            return 0
        if not a.start or not a.url:
            raise ValueError(f"ccx walk set {EXAMPLE}")
        _out({"project": str(walk.home(folder)), **walk.set_for(p, folder, a.start, a.url),
              "next": "write runs here that change a page are gone through before the review"})
        return 0
    _out({"project": str(walk.home(folder)), "on": bool(now := walk.set_up(p, folder)), **(now or {}),
          **({} if now else {"next": f"a person types: ccx walk set {EXAMPLE}"})})
    return 0


def register(sub) -> None:
    w = sub.add_parser("walk", help="experimental: go through a changed page's steps before the review, with screenshots")
    w.add_argument("what", nargs="?", choices=("set", "off", "show"),
                   help="set: how the page is started; off: no longer; show RUN: what came of it (none: is it on here)")
    w.add_argument("dir", nargs="?", help="the project's folder (default: this one); with show: the run")
    w.add_argument("--start", help="the command that starts the page and goes on running; {port}: a free port ccx picks")
    w.add_argument("--url", help="its address on this computer, for example http://localhost:5173/ or http://localhost:{port}/")
    w.set_defaults(fn=cmd_walk)
