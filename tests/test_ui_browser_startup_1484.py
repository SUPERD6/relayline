"""Test the local browser startup handshake using a fake process and no network (#1484)."""
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

import test_ui_runs as ui_runs


@pytest.mark.parametrize("early", [PermissionError("sharing violation"), FileNotFoundError(), "", "42", "0\n", "65536\n"])
def test_browser_startup_waits_for_a_complete_port(tmp_path, monkeypatch, early):
    active = tmp_path / "DevToolsActivePort"
    active.touch()
    clock = mock.Mock(monotonic=mock.Mock(side_effect=[0, 1, 2, 61]))
    monkeypatch.setattr(ui_runs, "time", clock)
    proc = mock.Mock()
    proc.poll.return_value = None
    opened = mock.Mock(side_effect=EOFError("stop at the first request"))
    monkeypatch.setattr(ui_runs, "build_opener", lambda *_: SimpleNamespace(open=opened))
    with mock.patch.object(subprocess, "Popen", return_value=proc), \
            mock.patch.object(Path, "read_text", side_effect=[early, "43210\n/devtools/browser/example"]):
        with pytest.raises(EOFError, match="stop at the first request"):
            ui_runs.HeadlessBrowser("fake", tmp_path)
    assert opened.call_count == 1 and opened.call_args.args[0].host == "127.0.0.1:43210"
    proc.terminate.assert_called_once()


@pytest.mark.parametrize("asked_at, timeout", [(12, 48), (59, 5)])
def test_the_first_request_gets_the_time_left_of_the_startup(tmp_path, monkeypatch, asked_at, timeout):
    # A cold browser writes its port first and answers later: a limit of 5 s of its own ran out in CI (#1758).
    monkeypatch.setattr(ui_runs, "time", mock.Mock(monotonic=mock.Mock(side_effect=[0, 1, asked_at])))
    proc = mock.Mock()
    proc.poll.return_value = None
    opened = mock.Mock(side_effect=EOFError("stop at the first request"))
    monkeypatch.setattr(ui_runs, "build_opener", lambda *_: SimpleNamespace(open=opened))
    with mock.patch.object(subprocess, "Popen", return_value=proc), \
            mock.patch.object(Path, "read_text", return_value="43210\n/devtools/browser/example"):
        with pytest.raises(EOFError, match="stop at the first request"):
            ui_runs.HeadlessBrowser("fake", tmp_path)
    assert opened.call_args.kwargs["timeout"] == timeout


@pytest.mark.parametrize("exit_code", [None, 7])
def test_browser_startup_stops_at_the_original_deadline_or_exit(tmp_path, monkeypatch, exit_code):
    active = tmp_path / "DevToolsActivePort"
    active.touch()
    clock = mock.Mock(monotonic=mock.Mock(side_effect=[0, 1, 61]))
    monkeypatch.setattr(ui_runs, "time", clock)
    proc = mock.Mock()
    proc.poll.return_value = exit_code
    with mock.patch.object(subprocess, "Popen", return_value=proc), \
            mock.patch.object(Path, "read_text", side_effect=PermissionError("sharing violation")), \
            mock.patch.object(ui_runs.HeadlessBrowser, "err_tail", return_value="fixture log"):
        with pytest.raises(AssertionError, match=rf"exit code {exit_code}.*fixture log"):
            ui_runs.HeadlessBrowser("fake", tmp_path)
    assert clock.sleep.call_count == int(exit_code is None)
    proc.terminate.assert_called_once()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable for a real startup")
def test_browser_connects_to_the_port_published_in_its_own_profile(tmp_path):
    profile = tmp_path / "profile"
    browser = ui_runs.HeadlessBrowser(os.environ["CCX_UI_BROWSER"], profile)
    try:
        first = (profile / "DevToolsActivePort").read_text(encoding="utf-8").splitlines()[0]
        assert browser.sock.getpeername() == ("127.0.0.1", int(first))
        assert browser.evaluate("location.href") == "about:blank"
    finally:
        browser.close()
