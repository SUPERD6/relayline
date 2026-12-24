"""Go through a list of steps in a page, in a browser without a window (`ccx walk`, ccx/walk.py starts this file).

A program of its own, so that a page or a browser that hangs is ended with it: `python -P walk_drive.py JOB.json`. It
imports nothing of ccx. Playwright is optional; without it the answer says so. What it found is written to the job's
`out` after every step, so what was done before it was ended is kept.

The page reaches this computer only. Requests to any other host are stopped and named among the step's errors; the
browser is also given a proxy nobody listens on, which stops what the first rule does not see (a redirect, WebRTC)."""
from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

FIND_S = 5.0                 # how long a text may take to appear
SETTLE_S = 2.0               # how long a page may go on loading after a step
ERRORS, ERROR_CHARS = 8, 200          # kept per step
SIZE = {"width": 1280, "height": 800}
# <-loopback>: Chromium lets link-local addresses (169.254...) past a proxy by itself; only this computer may be
ARGS = ["--proxy-server=http://127.0.0.1:9", "--proxy-bypass-list=<-loopback>;localhost;*.localhost;127.0.0.0/8;[::1]",
        "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
        "--disable-background-networking", "--disable-component-update", "--no-first-run"]
CONTROLS = "input, button, select, textarea, a, summary"         # a <nav> may have a label as well
CLICKABLE = ("button", "link", "tab", "menuitem", "checkbox", "radio", "switch", "option")


def local(url: str) -> bool:
    """Whether a request stays on this computer (or inside the page)."""
    try:
        at = urlsplit(url)
        host = (at.hostname or "").rstrip(".")
    except ValueError:
        return False
    if at.scheme in ("data", "blob", "about"):
        return True
    if at.scheme not in ("http", "https", "ws", "wss"):
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def short(url: str, whole: bool = False) -> str:
    """An address without what follows `?`: that may hold a key. `whole`: not cut, for comparing."""
    try:
        at = urlsplit(url)
        return f"{at.scheme}://{at.hostname or ''}{f':{at.port}' if at.port else ''}{at.path}"[:None if whole else ERROR_CHARS]
    except ValueError:
        return "an address that cannot be read"


def _same(url: str) -> tuple:
    """What two ways to write one address have in common: the browser writes %E5 for a letter and leaves out port 80."""
    try:
        at = urlsplit(url)
        return at.scheme, at.hostname, at.port or {"http": 80, "https": 443}.get(at.scheme), unquote(at.path).rstrip("/")
    except ValueError:
        return (url,)


def _words(text: str):
    """These words, not a part of one: "Delete" is not in "Undelete"."""
    return re.compile(rf"(?<![A-Za-z0-9]){re.escape(text.strip())}(?![A-Za-z0-9])", re.I)


class Walk:
    def __init__(self, job: dict, context):
        self.job, self.context, self.errors = job, context, []
        self.page = self.before = None
        context.on("page", self._watch)              # also a window the page opens: the steps go on there
        context.route("**/*", self._guard)
        context.route_web_socket(lambda url: not local(url), self._no_socket)
        self.page = self.page or context.new_page()

    def _watch(self, page) -> None:
        self.page = page
        page.on("pageerror", lambda e: self._add(f"error in the page: {e}"))
        page.on("console", self._console)
        page.on("requestfailed", self._failed)
        page.on("response", self._answered)
        page.on("dialog", self._dialog)

    def _add(self, text: str) -> None:
        text = " ".join(str(text).split())[:ERROR_CHARS]
        if text not in self.errors and len(self.errors) < ERRORS:
            self.errors.append(text)

    def _stopped(self, url: str) -> None:
        self._add(f"stopped, not on this computer: {short(url)}")

    def _guard(self, route) -> None:
        if local(route.request.url):
            route.continue_()
        else:
            self._stopped(route.request.url)
            route.abort("blockedbyclient")

    def _no_socket(self, ws) -> None:
        self._stopped(ws.url)
        ws.close()

    def _console(self, msg) -> None:
        # a request that failed is told by the two below, with its address
        if msg.type == "error" and not msg.text.startswith("Failed to load resource"):
            self._add(f"error in the console: {msg.text}")

    def _failed(self, request) -> None:
        if not local(request.url):
            self._stopped(request.url)
        elif "ERR_ABORTED" not in (request.failure or ""):           # the page itself went somewhere else meanwhile
            self._add(f"request failed: {short(request.url)} ({request.failure})")

    def _answered(self, response) -> None:
        if response.status >= 400 and not response.url.endswith("/favicon.ico"):
            self._add(f"request answered {response.status}: {short(response.url)}")

    def _dialog(self, dialog) -> None:
        self._add(f"the page asked, and was told no: {dialog.message}")
        dialog.dismiss()

    def _settle(self) -> None:
        try:
            self.page.wait_for_timeout(250)
            self.page.wait_for_load_state("networkidle", timeout=SETTLE_S * 1000)
        except Exception:  # noqa: BLE001 - a page that never stops asking, or a window that closed itself
            pass
        # a window that is gone, or that was to open something elsewhere: back to the page it came from
        there = [x for x in self.context.pages if not x.is_closed() and x.url.startswith("http") and local(x.url)]
        if there and self.page not in there:
            self.page = there[-1]

    def _seen(self, shot: Path | None = None) -> dict:
        out = {"address": self.page.url}
        try:
            out["text"] = self.page.evaluate("() => document.body ? document.body.innerText : ''")
        except Exception:  # noqa: BLE001 - between two pages
            out["text"] = None
        try:
            png = self.page.screenshot(animations="disabled", caret="hide", timeout=10_000)
            out["picture"] = hashlib.sha256(png).hexdigest()
            if shot:
                shot.write_bytes(png)
        except Exception:  # noqa: BLE001 - a step without a picture is still a step
            out["picture"] = None
        return out

    def _now(self, ways):
        """(the first of these that can be seen, how many the same way found), or (None, 0)."""
        for way in ways:
            try:
                there = [x for x in way.all()[:50] if x.is_visible()]
            except Exception:  # noqa: BLE001 - the page changed while it was looked at
                there = []
            if there:
                return there[0], len(there)
        return None, 0

    def _find(self, ways):
        """The same, waiting up to FIND_S for one to come."""
        end = time.monotonic() + FIND_S
        while (got := self._now(ways))[0] is None and time.monotonic() < end:
            self.page.wait_for_timeout(100)
        return got

    def _click(self, text: str) -> tuple[str, str]:
        """The control of that name; else other text that reads just so (a page may make its buttons of anything); else a
        control with these words in its name. Never a text that only holds the words. The last two are said (`other`)."""
        p = self.page
        named = [*(p.get_by_role(r, name=text, exact=True) for r in CLICKABLE),
                 p.get_by_label(text, exact=True).and_(p.locator(CONTROLS))]
        at, n = self._find(named)                              # all the time there is: a longer name may be there earlier
        note = f"{n} places have this text, the first was clicked" if n > 1 else ""
        if at is None and (at := self._now([p.get_by_text(text, exact=True)])[0]) is not None:
            self.other, note = None, "it is text, no button or link"         # tried only when something came of it
        if at is None and (at := self._now([p.get_by_role(r, name=_words(text)) for r in CLICKABLE])[0]) is not None:
            note = self._another(at, "clicked")
        if at is None:
            return "no button, link or text of this name is on the page", ""
        at.hover(timeout=FIND_S * 1000)          # looked at with the pointer there: a button that only lights up did nothing
        self.page.wait_for_timeout(200)
        self.before = self._seen()
        at.click(timeout=FIND_S * 1000)
        return "", note

    def _another(self, at, did: str) -> str:
        self.other = True
        try:
            what = at.evaluate("e => e.innerText || (e.labels && e.labels[0] && e.labels[0].innerText) || "
                               "e.getAttribute('aria-label') || e.placeholder || e.value || ''")
        except Exception:  # noqa: BLE001 - it is there, and has no words of its own
            what = ""
        what = json.dumps(" ".join(str(what).split())[:60], ensure_ascii=False)
        return f"nothing is called just this: {what} was {did}"

    def _fill(self, name: str, text: str) -> tuple[str, str]:
        p = self.page
        fields = p.locator("input, select, textarea, [contenteditable]")

        def ways(name, **exact):
            return [x.and_(fields) for x in (p.get_by_label(name, **exact), p.get_by_placeholder(name, **exact),
                                             p.get_by_role("textbox", name=name, **exact))]
        at, note = self._find(ways(name, exact=True))[0], ""
        if at is None and (at := self._now(ways(_words(name)))[0]) is not None:
            note = self._another(at, "filled in")
        if at is None:
            return "no field with this name", ""
        if at.evaluate("e => e.tagName") == "SELECT":
            at.select_option(label=text, timeout=FIND_S * 1000)
        else:
            at.fill(text, timeout=FIND_S * 1000)
        return "", note

    def _open(self, where: str) -> tuple[str, str]:
        to = urljoin(self.job["url"], where)
        r = self.page.goto(to, timeout=20_000, wait_until="load")
        self._settle()                                         # a page may send you on by itself, to a login for example
        self.sent = _same(self.page.url) != _same(to)
        if not local(self.page.url):
            return "it went on to an address that is not on this computer", ""
        return (f"the page answered {r.status}" if r is not None and r.status >= 400 else "",
                f"it went on to {short(self.page.url)}" if self.sent else "")

    def _see(self, text: str) -> tuple[str, str]:
        at, _ = self._find([self.page.get_by_text(text)])
        return ("" if at is not None else "not to be seen"), ""

    def step(self, n: int, step: dict) -> dict:
        kind = next(k for k in ("open", "click", "fill", "see") if k in step)
        self.before, self.other, self.sent = self._seen() if kind == "fill" else None, False, False
        out = {"ok": False}
        try:
            wrong, note = (self._fill(step["fill"], step["with"]) if kind == "fill" else
                           getattr(self, f"_{kind}")(step[kind]))
        except Exception as e:  # noqa: BLE001 - what the browser says is the finding
            wrong, note = str(e).strip().splitlines()[0][:ERROR_CHARS] if str(e).strip() else type(e).__name__, ""
        self._settle()
        shot = Path(self.job["shots"]) / f"{n:02d}.png"
        after = self._seen(shot)
        out.update(ok=not wrong, **({"why": wrong} if wrong else {}), **({"note": note} if note else {}))
        if shot.exists():
            out["shot"] = shot.name
        if (before := self.before) is not None and not wrong:
            out["changed"] = [k for k in ("address", "text", "picture")
                              if None not in (before[k], after[k]) and before[k] != after[k]]
        if self.other or self.other is None and not out.get("changed"):
            out["other"] = True
        if self.sent:
            out["sent_on"] = True
        out["at"] = short(after["address"], whole=True)
        if self.errors:
            out["errors"], self.errors = self.errors, []
        return out


def _browser(pw, job: dict):
    """(the browser, ""), or (None, why): the one named, else Chrome, Edge, or Playwright's own Chromium."""
    said = ""
    ways = [{"executable_path": job["browser"]}] if job.get("browser") else [{"channel": "chrome"}, {"channel": "msedge"}, {}]
    for way in ways:
        try:
            return pw.chromium.launch(headless=True, args=ARGS, **way), ""
        except Exception as e:  # noqa: BLE001 - not there: the next one
            said = (str(e).strip().splitlines() or [type(e).__name__])[0][:ERROR_CHARS]
    return None, said


def main(job_file: str) -> int:
    job = json.loads(Path(job_file).read_text(encoding="utf-8"))
    out, done = Path(job["out"]), {"steps": []}

    def write() -> None:
        tmp = out.with_suffix(".tmp")
        tmp.write_bytes(json.dumps(done, ensure_ascii=False).encode("utf-8", "replace"))      # a page may cut an emoji in two
        tmp.replace(out)
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        done["cannot"] = "not_installed"
        write()
        return 0
    if job.get("probe"):
        write()
        return 0
    with sync_playwright() as pw:
        browser, why = _browser(pw, job)
        if browser is None:
            done.update(cannot="no_browser", said=why)
            write()
            return 0
        done["browser"] = browser.version
        walk = Walk(job, browser.new_context(viewport=SIZE, accept_downloads=False, service_workers="block"))
        for n, step in enumerate(job["steps"], 1):
            done["steps"].append(walk.step(n, step))
            write()
            if not done["steps"][-1]["ok"]:
                break
        browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
