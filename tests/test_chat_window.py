"""The chat page as a window of its own and the icon that opens it (ccx/chatdesk_window.py). No real browser is opened."""
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ccx import chatdesk_window, cli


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
        for _ in range(400):
            if p.poll() is not None or log.exists() and "http://127.0.0.1:" in log.read_text(encoding="utf-8"):
                break
            time.sleep(.05)
        assert p.poll() is None and "http://127.0.0.1:" in log.read_text(encoding="utf-8")
    finally:
        p.kill()
        p.wait()


@pytest.mark.skipif(sys.platform == "win32", reason="there it is made")
def test_elsewhere_it_says_what_an_icon_would_run(capsys):
    assert cli.main(["ui", "--chat", "--icon"]) == 1
    said = capsys.readouterr().err
    assert "only on Windows" in said and "ui --chat --window" in said


def test_they_go_with_the_chat_page_only(capsys):
    for flag in ("--window", "--icon"):
        assert cli.main(["ui", flag]) == 2 and "go with --chat" in capsys.readouterr().err
