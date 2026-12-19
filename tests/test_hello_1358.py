"""#1358 PR 4: the Windows Hello person check (route B of the grant design), ccx/hello.py.

Every case runs a fake powershell (tests/fakes/fake_powershell.py). Nothing here shows a real Windows Hello prompt,
registers a credential or installs anything. Two cases start the real Windows PowerShell, on Windows only, and
neither prompts: the compile case (compiles the fixed C#, gets the WinRT activation factory and checks the IID,
never calls RequestVerificationForWindowAsync) and the `python -m ccx.hello check` entry point (availability
only, in a child process the fixture below cannot reach)."""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ccx import hello
from ccx.grants import VERIFIED, Guard, Kind, Refused

REPO = Path(__file__).resolve().parents[1]
FAKE = REPO / "tests" / "fakes" / "fake_powershell.py"
ON = {"security": {"hello_verifier": True}}
REAL_POWERSHELL_OK = {"test_fixed_script_compiles_on_windows"}


@pytest.fixture(autouse=True)
def no_real_powershell(request, monkeypatch):
    """A regression that drops the fake argv must fail here, not show a real Windows Hello prompt. It covers this
    process only: the entry-point case runs `check` (no prompt) in a child process."""
    if request.node.originalname in REAL_POWERSHELL_OK:
        return

    def refuse():
        raise OSError("tests never start the real PowerShell")
    monkeypatch.setattr(hello, "powershell_path", refuse)


@pytest.fixture
def ps(tmp_path, monkeypatch):
    log = tmp_path / "ps.log"
    monkeypatch.setenv("FAKE_PS_LOG", str(log))
    for k in ("FAKE_PS_HOW", "FAKE_PS_ANSWER", "FAKE_PS_SLEEP"):
        monkeypatch.delenv(k, raising=False)

    class P:
        argv = [sys.executable, str(FAKE)]

        def calls(self):
            if not log.exists():
                return []
            return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

        def answer(self, word=None, how=None, sleep=None):
            if word is not None:
                monkeypatch.setenv("FAKE_PS_ANSWER", word)
            if how is not None:
                monkeypatch.setenv("FAKE_PS_HOW", how)
            if sleep is not None:
                monkeypatch.setenv("FAKE_PS_SLEEP", str(sleep))
    return P()


def verifier(ps, **kw):
    return hello.HelloVerifier(argv=ps.argv, **kw)


# ---- the answer must be exactly Verified ----

def test_name_is_fixed():
    assert hello.NAME == "hello:uvc"
    assert hello.HelloVerifier.name == "hello:uvc"


def test_verified_is_the_only_pass(ps):
    assert verifier(ps)("合并 relayline 第 7 块") == VERIFIED
    (call,) = ps.calls()
    assert call["request"]["mode"] == "verify"


@pytest.mark.parametrize("word", ["Canceled", "DeviceNotPresent", "NotConfiguredForUser", "DisabledByPolicy",
                                  "DeviceBusy", "RetriesExhausted", "", "verified", "VERIFIED", "Verified.",
                                  "Verified2", "Verified extra"])
def test_other_answers_fail(ps, word):
    ps.answer(word)
    out = verifier(ps)("x")
    assert out != VERIFIED and isinstance(out, str) and out


@pytest.mark.parametrize("how", ["exit1", "extra_line", "garbage", "twice", "wrong_nonce"])
def test_odd_output_fails_even_with_verified(ps, how):
    ps.answer("Verified", how=how)
    assert verifier(ps)("x") != VERIFIED


def test_timeout_fails_and_does_not_wait(ps):
    ps.answer("Verified", how="sleep", sleep=30)
    t = time.monotonic()
    out = verifier(ps, timeout=1.0)("x")
    assert out != VERIFIED and "timeout" in out
    assert time.monotonic() - t < 15


def test_missing_powershell_fails_without_raising(tmp_path):
    v = hello.HelloVerifier(argv=[str(tmp_path / "no-such-powershell.exe")])
    out = v("x")
    assert out != VERIFIED and isinstance(out, str)


def test_each_call_gets_a_fresh_nonce(ps):
    v = verifier(ps)
    v("a"), v("b")
    n1, n2 = (c["request"]["nonce"] for c in ps.calls())
    assert n1 != n2 and len(n1) >= 16


# ---- script and data stay apart ----

def test_summary_goes_through_stdin_not_argv(ps):
    nasty = '合并 "x"; Remove-Item -Recurse C:\\ $(calc) `whoami` \' & | <>'
    v = verifier(ps)
    assert v(nasty) == VERIFIED
    v("别的一句话")
    c1, c2 = ps.calls()
    assert c1["request"]["message"] == nasty
    assert c1["argv"] == c2["argv"], "the script must be fixed: same argv for any summary"
    joined = " ".join(c1["argv"])
    for piece in ("Remove-Item", "calc", "whoami", "合并"):
        assert piece not in joined
    assert c1["stdin"].strip().isascii()


def test_argv_carries_the_fixed_script(ps):
    verifier(ps)("x")
    (call,) = ps.calls()
    argv = call["argv"]
    for flag in ("-NoProfile", "-NonInteractive"):
        assert flag in argv
    i = argv.index("-EncodedCommand")
    assert base64.b64decode(argv[i + 1]).decode("utf-16-le") == hello.SCRIPT


def test_too_long_summary_fails_without_starting(ps):
    out = verifier(ps)("长" * (hello.MAX_SUMMARY + 1))
    assert out != VERIFIED
    assert ps.calls() == []


def test_empty_or_non_text_summary_fails_without_starting(ps):
    v = verifier(ps)
    assert v("") != VERIFIED
    assert v(None) != VERIFIED  # type: ignore[arg-type]
    assert ps.calls() == []


@pytest.mark.parametrize("bad", ["合并\n第 7 块", "a\rb", "a\x00b", "a\x1bb", "合并 \u202e7 块", "a\u2066b\u2069",
                                 "a\u200bb", "a\u2028b", "a\u2029b", "a\ufeffb"])
def test_hidden_or_control_characters_fail_without_starting(ps, bad):
    """What the dialog shows must be what the grant says: line breaks, NUL, bidi overrides and zero-width
    characters could hide or reorder part of the summary."""
    assert verifier(ps)(bad) != VERIFIED
    assert ps.calls() == []


def test_script_gets_a_deadline_before_python_gives_up(ps):
    """The script cancels the prompt itself shortly before Python kills it, so no dialog is left open."""
    verifier(ps, timeout=60.0)("x")
    (call,) = ps.calls()
    wait = call["request"]["wait_s"]
    assert isinstance(wait, (int, float)) and 0 < wait < 60.0


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan")])
def test_unusable_timeout_fails_without_starting(ps, monkeypatch, timeout):
    """Count the starts themselves: a child killed at once leaves no log, so an empty log proves nothing here."""
    starts = []
    monkeypatch.setattr(hello.subprocess, "run", lambda *a, **kw: starts.append(a))
    assert hello.run_script("verify", "x", argv=ps.argv, timeout=timeout) == "error:timeout"
    assert starts == []


def test_default_powershell_is_the_absolute_system_one(monkeypatch, tmp_path):
    monkeypatch.undo()  # the real function, not the autouse refusal; it only builds a path
    monkeypatch.setenv("SystemRoot", str(tmp_path / "Win"))
    p = Path(hello.powershell_path())
    assert p.is_absolute()
    assert p == tmp_path / "Win" / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"


# ---- availability: off by default, Windows 11 only ----

def test_switch_is_off_by_default_in_the_shipped_config():
    import tomllib
    cfg = tomllib.loads((REPO / "config" / "tiers.toml").read_text(encoding="utf-8"))
    assert cfg["security"]["hello_verifier"] is False


@pytest.mark.parametrize("cfg", [{}, {"security": {}}, {"security": {"hello_verifier": False}},
                                 {"security": {"hello_verifier": "true"}}, {"security": {"hello_verifier": 1}}])
def test_off_unless_exactly_true(ps, cfg):
    ok, why = hello.availability(cfg, argv=ps.argv, platform="win32", build=26300)
    assert (ok, why) == (False, "off")
    assert hello.verifier_for(cfg, argv=ps.argv, platform="win32", build=26300) is None
    assert ps.calls() == []


@pytest.mark.parametrize("platform", ["linux", "darwin", "cygwin"])
def test_not_windows(ps, platform):
    assert hello.availability(ON, argv=ps.argv, platform=platform, build=26300) == (False, "not_windows")
    assert ps.calls() == []


def test_windows_10_is_too_old(ps):
    assert hello.availability(ON, argv=ps.argv, platform="win32", build=19045) == (False, "old_windows")
    assert hello.availability(ON, argv=ps.argv, platform="win32", build=hello.MIN_BUILD - 1)[0] is False
    assert ps.calls() == []


def test_available_when_the_system_says_so(ps):
    ps.answer("Available")
    assert hello.availability(ON, argv=ps.argv, platform="win32", build=hello.MIN_BUILD) == (True, "available")
    (call,) = ps.calls()
    assert call["request"]["mode"] == "check"
    v = hello.verifier_for(ON, argv=ps.argv, platform="win32", build=26300)
    assert isinstance(v, hello.HelloVerifier)


@pytest.mark.parametrize("word", ["DeviceNotPresent", "NotConfiguredForUser", "DisabledByPolicy", "DeviceBusy",
                                  "available", ""])
def test_unavailable_answers(ps, word):
    ps.answer(word)
    ok, why = hello.availability(ON, argv=ps.argv, platform="win32", build=26300)
    assert ok is False and why != "available"
    assert hello.verifier_for(ON, argv=ps.argv, platform="win32", build=26300) is None


@pytest.mark.parametrize("how", ["exit1", "garbage", "wrong_nonce", "extra_line"])
def test_odd_check_output_is_unavailable(ps, how):
    ps.answer("Available", how=how)
    assert hello.availability(ON, argv=ps.argv, platform="win32", build=26300)[0] is False


def test_check_never_asks_for_verification(ps):
    ps.answer("Available")
    hello.availability(ON, argv=ps.argv, platform="win32", build=26300)
    assert all(c["request"]["mode"] == "check" for c in ps.calls())


# ---- with the guard ----

def guard(tmp_path):
    kinds = {"merge": Kind(read_target=lambda op: {"head": "abc"}, execute=lambda payload: {"ok": True})}
    return Guard(tmp_path / "grants.jsonl", kinds)


def draft(g):
    return g.draft(kind="merge", project="/repo/demo", executor="codex:run-7",
                   payload={"argv": ["ccx", "q", "accept", "7"]}, strength="verified")["id"]


def test_guard_records_the_hello_name_and_shows_the_summary(ps, tmp_path):
    g = guard(tmp_path)
    gid = draft(g)
    assert g.approve(gid, verifier(ps))["state"] == "approved"
    rows = [json.loads(x) for x in (tmp_path / "grants.jsonl").read_text(encoding="utf-8").splitlines()]
    assert rows[-1]["source"] == "hello:uvc"
    (call,) = ps.calls()
    assert call["request"]["message"] == rows[0]["summary"]
    assert g.consume(gid)["state"] == "done"


def test_guard_refuses_for_good_on_cancel(ps, tmp_path):
    ps.answer("Canceled")
    g = guard(tmp_path)
    gid = draft(g)
    with pytest.raises(Refused) as e:
        g.approve(gid, verifier(ps))
    assert e.value.code == "not_verified"
    with pytest.raises(Refused):
        g.consume(gid)


# ---- the real PowerShell, compile mode (activation factory and IID, no prompt) ----

@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell only")
def test_fixed_script_compiles_on_windows():
    out = hello.run_script("compile", "", timeout=120)
    assert out == "Compiled", out


# ---- the manual entry point for the person's own test ----

def test_module_check_entry_point_reports_switch_and_system(tmp_path):
    """`python -m ccx.hello check` never prompts: it prints the switch (off in a fresh hub) and the system answer."""
    env = {**os.environ, "CCX_HUB": str(tmp_path / "hub")}
    r = subprocess.run([sys.executable, "-m", "ccx.hello", "check"], cwd=REPO, env=env, capture_output=True,
                       text=True, encoding="utf-8", timeout=120)
    assert r.returncode in (0, 1), r.stderr
    out = json.loads(r.stdout)
    assert out["switch"] is False
    assert isinstance(out["available"], bool) and isinstance(out["why"], str)
    if sys.platform != "win32":
        assert (out["available"], out["why"]) == (False, "not_windows")
