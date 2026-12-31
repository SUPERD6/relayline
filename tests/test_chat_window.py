"""The chat page as a window of its own, the icon that opens it (ccx/chatdesk_window.py), and the address a browser is started with."""
import http.client
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from ccx import chatdesk_window, cli, ui
from ccx.config import paths
from test_ui_runs import HeadlessBrowser


@pytest.mark.skipif(os.name == "nt", reason="the stand-in browser is a shell script")
def test_the_address_is_all_the_browser_is_given(tmp_path, monkeypatch):
    fake, told = tmp_path / "browser", tmp_path / "told"
    fake.write_text(f'#!/bin/sh\necho "$@" > "{told}"\n')
    fake.chmod(0o755)
    monkeypatch.setattr(chatdesk_window, "browser", lambda: str(fake))
    assert chatdesk_window.open_window("http://127.0.0.1:1/#k=x")
    for _ in range(100):
        if told.exists() and told.read_text():
            break
        time.sleep(.05)
    assert told.read_text() == "--app=http://127.0.0.1:1/#k=x\n"


def test_without_such_a_browser_it_is_a_tab(monkeypatch):
    monkeypatch.setattr(chatdesk_window, "browser", lambda: None)
    assert chatdesk_window.open_window("http://127.0.0.1:1/") is False


@pytest.mark.skipif(sys.platform != "win32", reason="a Windows shortcut")
def test_the_icon_runs_this_copy_of_ccx_without_a_terminal(tmp_path):
    folder = tmp_path / "桌面 it's $HOME"
    folder.mkdir()
    made = chatdesk_window.make_icon(folder)
    assert made == chatdesk_window.make_icon(folder) and [p.name for p in folder.iterdir()] == ["relayline.lnk"]
    inside = made.read_bytes()
    for part in ("ui --chat --window", "chat.ico", "pythonw.exe"):
        assert part.encode("utf-16-le") in inside or part.encode() in inside, part


def test_opened_from_the_icon_there_is_nowhere_to_print(tmp_path):
    hub = tmp_path / "hub"
    p = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdout = sys.stderr = None; from ccx import cli; cli.main(['ui', '--chat', '--no-open'])"],
                         cwd=Path(chatdesk_window.__file__).parents[1], env={**os.environ, "CCX_HUB": str(hub)})
    log = hub / "ccx" / "ui-window.log"
    try:
        for _ in range(1200):                                   # macOS may take long to look up the name of 127.0.0.1
            if p.poll() is not None or log.exists() and "stops on its own" in log.read_text(encoding="utf-8"):
                break
            time.sleep(.05)
        said = log.read_text(encoding="utf-8")
        assert p.poll() is None and "http://127.0.0.1:" in said and "stops on its own" in said
        assert "#" not in said                                  # the address alone, as it stays in a file
    finally:
        p.kill()
        p.wait()


def test_the_browser_is_given_an_address_that_works_once(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setenv("CCX_HUB", str(tmp_path / "hub"))
    monkeypatch.setattr(chatdesk_window, "open_window", lambda url: bool(opened.append(url)))     # it did not start: a tab
    monkeypatch.setattr(ui, "open_browser", opened.append)
    keys = []
    monkeypatch.setattr(ui.UI, "serve", lambda self: keys.append(self.token) or self.httpd.server_close() or "stopped")
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    code = cli.main(["ui", "--chat", "--window"])
    sys.stderr.close()
    said = (tmp_path / "hub" / "ccx" / "ui-window.log").read_text(encoding="utf-8")
    assert code == 0 and len(opened) == 2 and all("/?once=" in x and keys[0] not in x for x in opened) and "#" not in said and "ccx ui in a terminal" in said


@pytest.fixture
def page(request, tmp_path, monkeypatch):
    monkeypatch.setenv("CCX_HUB", str(tmp_path / "hub"))
    srv = ui.UI(paths(), None, 7, **request.param)
    threading.Thread(target=srv.httpd.serve_forever, daemon=True).start()
    yield srv
    srv.httpd.shutdown()
    srv.httpd.server_close()


KINDS = pytest.mark.parametrize("page", [{}, {"workbench": True}, {"chat": True}], ids=["overview", "workbench", "chat"], indirect=True)


@KINDS
def test_that_address_leads_to_the_page_the_first_time_only(page):
    def ask(address, how="GET", host=None):
        c = http.client.HTTPConnection("127.0.0.1", page.port, timeout=30)
        c.request(how, "/?" + urlsplit(address).query, headers={"Host": host or f"127.0.0.1:{page.port}"})
        r = c.getresponse()
        return r.status, r.getheader("Location"), r.read().decode()
    one, other = page.once(), page.once()
    assert one != other and page.token not in one + other
    assert ask(one, "HEAD")[0] == 405 and ask(one, host="example.org")[0] == 403           # neither is the browser: it still works
    assert ask(one) == (303, page.url, "")
    status, where, said = ask(one)
    assert (status, where) == (410, None) and "ccx ui" in said and page.token not in said
    assert ask(f"http://127.0.0.1:{page.port}/?once=")[0] == 410 and ask(other)[:2] == (303, page.url)
    later = page.once()
    page.beat()                                             # a page is open: nobody waits for that one any more
    assert ask(later)[0] == 410


@KINDS
@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_a_browser_that_opens_it_has_the_page(page, tmp_path):
    b = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "browser")
    try:
        b.call("Page.navigate", {"url": page.once()})
        b.wait_for(f"Object.values(sessionStorage).includes('{page.token}') && !location.href.includes('{page.token}')")
        b.evaluate("window.before = 1")
        b.evaluate("location.reload()")                      # and keeps it
        b.wait_for("!window.before && document.readyState === 'complete' && location.search === '' && !document.body.innerText.includes('opened already')")
        assert page.token in b.evaluate("Object.values(sessionStorage).join(' ')")
    finally:
        b.close()


@pytest.mark.skipif(sys.platform == "win32", reason="there it is made")
def test_elsewhere_it_says_what_an_icon_would_run(capsys):
    assert cli.main(["ui", "--chat", "--icon"]) == 1
    said = capsys.readouterr().err
    assert "only on Windows" in said and "ui --chat --window" in said


def test_they_go_with_the_chat_page_only(capsys):
    for flag in ("--window", "--icon"):
        for other in (["--overview"], ["--workbench"], ["--demo"], ["--changes"], ["--export", "x.html"]):
            assert cli.main(["ui", flag, *other]) == 2 and "go with the chat page" in capsys.readouterr().err
