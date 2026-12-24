"""Is it the person who agrees? The one way in to Windows Hello (ccx/hello.py) for the terminal (`check`, called by
ccx/onlyperson.py) and for the dashboard (`status` and `verifier`). Off unless the person sets `hello_verifier = true` under
[security]. When it is on, no answer is no yes: a machine that cannot ask refuses too.

By hand: `python -m ccx.personcheck check` never asks for anything, `try` asks once and allows nothing."""
from __future__ import annotations

import argparse
import json
import platform
import sys
import threading
import time

from . import hello, printed
from .config import load_config, paths

FRESH_S = 30                # how long `status` goes by what Windows said: a page asks at every click
# what onlyperson.WORDS names, as the dialog says it
SAYS = {"merge": ("放进项目的分支", "land work in the project's branch"),
        "cap": ("改能花多少", "change what may be spent"),
        "write": ("改 AI 能在项目里做什么", "change what AIs may do in a project"),
        "settings": ("改 ccx 的设置", "change ccx's settings"),
        "delete": ("清走文件或记录", "clear files or records away"),
        "publish": ("发到 GitHub", "put something of yours on GitHub")}
_seen: dict = {}
_asking = threading.Lock()


def _on() -> bool:
    """ValueError or OSError: the settings do not say it in a way ccx can read, and they do name it."""
    try:
        p = paths()
    except (OSError, ValueError):       # no hub to be found, so no switch: `ccx init --force` repairs that
        return False
    try:
        security = load_config(p).get("security")
    except (OSError, ValueError):
        if any(f.exists() and b"hello_verifier" in f.read_bytes() for f in (p.user_tiers, p.settings)):
            raise
        return False
    value = security.get("hello_verifier", False) if isinstance(security, dict) else False
    if type(value) is not bool:
        raise ValueError("security.hello_verifier must be true or false")
    return value


def _too_old(system: str | None = None, build: int | None = None) -> str:
    """Why this machine cannot have it, whatever is set up on it. "" when it can."""
    if (system or platform.system()) != "Windows":
        return "not_windows"
    return "old_windows" if (sys.getwindowsversion().build if build is None else build) < hello.MIN_BUILD else ""


def status(*, system: str | None = None, build: int | None = None) -> dict:
    """Can the person be asked here? Never asks them."""
    if why := _too_old(system, build):
        return {"available": False, "why": why}
    try:
        if not _on():
            return {"available": False, "why": "off"}
    except (OSError, ValueError):
        return {"available": False, "why": "setting"}
    with _asking:
        if time.monotonic() - _seen.get("at", -FRESH_S) >= FRESH_S:
            _seen.update(word=hello.run_script("check", "", timeout=20), at=time.monotonic())
        word = _seen["word"]
    return {"available": True, "why": None} if word == "Available" else {"available": False, "why": word}


def verifier() -> hello.HelloVerifier | None:
    """What ccx/ui_grants.py shows a grant's summary with."""
    return hello.HelloVerifier() if status()["available"] else None


def check(what: str, line: str, folder: str) -> tuple[str, str]:
    """(answer, why) for the command `line` typed in `folder`, which would do `what` (a word of onlyperson.WORDS). The
    answer: "off" (not switched on), "ok" (the person agreed), "no" (they did not), "unavailable" (nobody could be asked, or
    nobody answered). Only "off" and "ok" may go on."""
    try:
        if not _on():
            return "off", ""
    except (OSError, ValueError) as e:
        return "unavailable", f"ccx cannot read whether it is switched on: {e}"
    if why := _too_old():
        return "unavailable", why
    place = folder if len(folder) <= 100 else "…" + folder[-99:]
    text = " · ".join(["ccx: " + " / ".join(SAYS.get(what, (what,))), printed.one_line(line, 280),
                       printed.one_line(place, 100)])
    print("ccx: note: Windows now asks whether it is you. Its window may be behind this one. / "
          "Windows 正在核对是不是你本人，窗口可能被挡在后面。", file=sys.stderr, flush=True)
    word = hello.HelloVerifier()(text)
    if word == hello.VERIFIED:
        return "ok", ""
    return "no" if word in ("hello:Canceled", "hello:RetriesExhausted") else "unavailable", word


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ccx.personcheck", description="Windows Hello, tried by hand")
    ap.add_argument("mode", choices=("check", "try"), help="check: can it ask here; try: ask once, which allows nothing")
    mode = ap.parse_args(argv).mode
    why = _too_old() or hello.run_script("check", "")
    ok = why == "Available"
    if mode == "check":
        try:
            on = _on()
        except (OSError, ValueError) as e:
            on = str(e)
        print(json.dumps({"switch": on, "available": ok, "why": why}, ensure_ascii=False))
        return 0 if ok else 1
    said = hello.HelloVerifier()("ccx: 试一次，不会批准任何事 / a try, this allows nothing") if ok else why
    print(said)
    return 0 if said == hello.VERIFIED else 1


if __name__ == "__main__":
    sys.exit(main())
