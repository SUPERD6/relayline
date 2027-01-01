"""Is it the person who agrees? The one way in to Windows Hello (ccx/hello.py) for the terminal (`check`, called by
ccx/onlyperson.py) and for the dashboard (`status` and `verifier`). Off unless the person sets `hello_verifier = true` under
[security]. When it is on, no answer is no yes: a machine that cannot ask refuses too."""
from __future__ import annotations

import contextlib
import json
import os
import platform
import re
import secrets
import sys
import threading
import time

from . import hello, printed
from .config import hub_unknown, load_config, paths, user_config_file
from .lead import a_person
from .tailread import write_json

FRESH_S = 30                # how long `status` goes by what Windows said: a page asks at every click
HANDED_S = 120              # a slow machine starts the detached half of a command in less
# what onlyperson.WORDS names, as the dialog says it
SAYS = {"merge": ("把活放进受保护的分支", "land work in a protected branch"),       # asked only for `--into-protected`
        "cap": ("改最多能花多少", "change what may be spent"),
        "write": ("改 AI 能在项目里做什么", "change what AIs may do in a project"),
        "settings": ("改 ccx 的设置", "change ccx's settings"),
        "delete": ("清走文件或记录", "clear files or records away"),
        "publish": ("把东西发到 GitHub", "put something of yours on GitHub")}
LATER = "单子以后自己接着做时也照这个上限 / also when the list goes on by itself later"
_seen: dict = {}
_asking = threading.Lock()
_passed: list = []          # the command lines this process let through, where, and whether the person agreed to them


def _on(repair: bool = False) -> bool:
    """ValueError or OSError: the settings do not say it in a way ccx can read, and they do name it, or their hub cannot be
    found. `repair`: `ccx init --force` puts the latter right, and may."""
    try:
        p, why = paths(), hub_unknown()
    except (OSError, ValueError) as e:
        p, why = None, f"{user_config_file()} cannot be read: {e}"
    if why:
        if repair:
            return False
        raise ValueError(why)
    try:
        security = load_config(p).get("security")
    except (OSError, ValueError) as e:
        # not UTF-8 (UTF-16 from `>` in Windows PowerShell): what it says cannot be looked up
        if isinstance(e, UnicodeDecodeError) or any(
                f.exists() and b"hello_verifier" in f.read_bytes().replace(b"\0", b"") for f in (p.user_tiers, p.settings)):
            raise ValueError(f"{p.user_tiers} or {p.settings.name} beside it cannot be read: {e}") from e
        return False
    if not isinstance(security, dict):
        raise ValueError("[security] must be a table")
    value = security.get("hello_verifier", False)
    if type(value) is not bool:
        raise ValueError("security.hello_verifier must be true or false")
    return value


def asks() -> bool:
    """Does the person have to agree in the window? Also where the switch cannot be read: `check` refuses then."""
    try:
        return _on()
    except (OSError, ValueError):
        return True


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


def _same(x: str) -> str:
    return os.path.normcase(os.path.normpath(x))


def _word(x: str) -> str:
    """One word of a command line, so that nothing in it can pass for a space, a quote or another part of the text. A
    backslash is one backslash, as in a Windows path, but where it would read as part of an escape."""
    out = printed.in_a_window(x)
    if out == x and re.fullmatch(r"[A-Za-z0-9_./:=+@%,~\\-]+", x):
        return x
    return '"' + re.sub(r'\\(?="|\Z)', r"\\u005c", out).replace('"', '\\"') + '"'


def _place(folder: str) -> str:
    """The end of a long path says more than its beginning."""
    cut = 0
    while len(_word(folder[cut:])) > 110:
        cut += 1
    return ("…" if cut else "") + _word(folder[cut:])


def check(what: str, argv: list[str], folder: str, later: bool = False, says: str = "") -> tuple[str, str]:
    """(answer, why) for the command line `ccx *argv` typed in `folder`, which would do `what` (a word of onlyperson.WORDS).
    The answer: "off" (not switched on), "ok" (the person agreed), "no" (they did not), "unavailable" (nobody could be asked,
    or nobody answered). Only "off" and "ok" may go on. `later`: a list may go on by itself with this line.
    `says`: what it comes to, where the line does not show it."""
    try:
        if not _on(repair=what == "settings"):
            return "off", ""
    except (OSError, ValueError) as e:
        return "unavailable", f"ccx cannot read whether it is switched on: {e}"
    if os.environ.get("CCX_WENT_ON"):                       # ccx's alarm started it (unattended.py)
        return "unavailable", "ccx started this by itself, so nobody is there to be asked"
    if why := _too_old():
        return "unavailable", why
    zh, en = SAYS.get(what, (what, what))
    cwd = [y for x, y in zip(argv, argv[1:]) if x == "--cwd"] + [x[6:] for x in argv if x.startswith("--cwd=")]
    named = len(cwd) == 1 and _same(cwd[0]) == _same(folder)            # the command says it already
    text = " · ".join([f"同意 ccx {zh}吗？ / Let ccx {en}?", " ".join(["ccx", *map(_word, argv)]),
                       *([printed.in_a_window(says)] if says else []),
                       *([] if named else [_place(folder)]), *([LATER] if later else [])])
    if len(text) > hello.MAX_SUMMARY:                       # never a part of it: the rest may be what matters
        return "unavailable", "the command is too long for the window: give it fewer words at a time"
    print("ccx: note: asking Windows whether it is you, which takes some seconds. If its window comes up it may be behind this "
          "one; if none does, the reason follows here. / 正在请 Windows 核对是不是你本人，要等几秒。窗口弹出来时可能被挡在后面；"
          "没有弹的话，这里会接着说明原因。", file=sys.stderr, flush=True)
    word = hello.HelloVerifier()(text)
    if word == hello.VERIFIED:
        return "ok", ""
    return "no" if word in ("hello:Canceled", "hello:RetriesExhausted") else "unavailable", _said(word)


def _said(word: str) -> str:
    """What Windows answered, and what to do where the word alone does not say it."""
    return word + {
        "error:timeout":
            ": no yes within a minute. If the window is still open it does nothing any more: press Cancel in it "
            "(一分钟内没人同意；窗口要是还开着，已经不管用了，点它的「取消」)",
        "hello:AnotherIsOpen":
            ": a window in which Windows asks for a PIN, fingerprint or face is open already, from an earlier time or "
            "another program, and would hide a new one, so ccx did not ask. Press Cancel in it, then do this again. It may "
            "be behind others or on another desktop; if there is none to be found, sign out of Windows and in again "
            "(已经有一个 Windows 核对本人的窗口开着，新的会被它挡住，所以没有弹：先点它的「取消」，再来一次；"
            "它可能在别的窗口后面或别的桌面上，实在找不到就注销 Windows 再登录)",
    }.get(word, "")


def _line(argv: list[str]) -> list[str]:
    return [x for x in argv if x != "--bg"]                 # as commands/common.py `detach` types it again


def passed(argv: list[str], folder: str, agreed: bool, **more) -> None:
    """This process lets the line through. `agreed`: the person was asked and said yes, not only that nobody had to be."""
    _passed.append({"line": _line(argv), "folder": folder, "agreed": agreed, **more})


KEPT = "kept"               # no yes: it only holds the other half to the caps that are there


def hand_on(p, argv: list[str]) -> str:
    """For the detached half of a command, which is the same line again: a word that says, once, that it was let through here.
    "1": it was not, or that could not be written down; then the other half is looked at as any command. KEPT: what was typed
    raised nothing when it was looked at here."""
    said = [x for x in _passed if x["line"] == _line(argv)]
    if not said:
        return "1"
    if said[-1].get("no_lift"):
        return KEPT
    word = secrets.token_hex(16)
    for old in _handed(p, word).parent.glob("*.passed"):    # left behind by one that never started
        with contextlib.suppress(OSError):
            if time.time() - old.stat().st_mtime > HANDED_S:
                old.unlink()
    try:
        write_json(_handed(p, word), {**said[-1], "at": time.time()})
    except OSError:
        return "1"
    return word


def again(p, argv: list[str], folder: str) -> str:
    """The same for a list that ccx starts once more by itself. listwake.py has looked: there is nothing left to ask."""
    passed(argv, folder, True, by_itself=True)
    return hand_on(p, argv)


def handed_on(p, argv: list[str], folder: str, var: str = "CCX_QUEUE_BG") -> dict | None:
    """What `passed` was told of this very line in this folder a moment ago, in the process that started this one."""
    word = os.environ.get(var, "")
    if not p or not re.fullmatch("[0-9a-f]{32}", word):
        return None
    try:
        row = json.loads(_handed(p, word).read_text(encoding="utf-8"))
        _handed(p, word).unlink()                           # before the yes: what cannot be used up is none
        same = row["line"] == _line(argv) and row["folder"] == folder and 0 <= time.time() - row["at"] < HANDED_S
        return row if same and type(row["agreed"]) is bool else None
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None


def _handed(p, word: str):
    return p.state / "only-person" / f"{word}.passed"


def by_hand(mode: str) -> int:
    """`ccx doctor --person-check MODE`: "check" never asks for anything, "try" asks once and allows nothing."""
    if mode == "try" and not a_person():
        raise ValueError("only a person at a terminal can try it: ask them to type `ccx doctor --person-check try`")
    try:
        on = _on()
    except (OSError, ValueError) as e:
        on = f"cannot be read: {e}"
    why = _too_old() or hello.run_script("check", "")
    ok = why == "Available"
    out = {"switch": on, "available": ok, "why": why}
    if mode == "try" and ok:
        said = hello.HelloVerifier()("ccx: 试一次，不会批准任何事 / a try, this allows nothing")
        ok = said == hello.VERIFIED
        out["answer"] = _said(said)
    print(json.dumps(out, ensure_ascii=False))
    return 0 if ok else 1
