"""#1358 PR 4: the Windows Hello person check (route B of the grant design), ccx/hello.py.

Every case runs a fake powershell (tests/fakes/fake_powershell.py). Nothing here shows a real Windows Hello prompt,
registers a credential or installs anything. Three cases start the real Windows PowerShell, on Windows only, and do
not prompt: one compiles the fixed C#, gets the WinRT activation factory and checks the IID, two put a made-up answer in the
place of RequestVerificationForWindowAsync. When it is asked, and what its answer means: tests/test_personcheck_1358.py."""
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
from ccx.grants import DIALOG_BYTES, VERIFIED, Guard, Kind, Refused

REPO = Path(__file__).resolve().parents[1]
FAKE = REPO / "tests" / "fakes" / "fake_powershell.py"
REAL_POWERSHELL_OK = {"test_fixed_script_compiles_on_windows", "test_the_real_script_takes_no_late_answer",
                      "test_the_real_script_does_not_ask_behind_another_window"}


@pytest.fixture(autouse=True)
def no_real_powershell(request, monkeypatch):
    """A regression that drops the fake argv must fail here, not show a real Windows Hello prompt."""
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

def test_the_word_is_the_one_a_grant_takes():
    assert hello.VERIFIED == VERIFIED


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


def test_the_scripts_own_timeout_is_told_from_an_error(ps):
    ps.answer("TimedOut")
    assert verifier(ps)("x") == "error:timeout"
    ps.answer("Verified", how="exit1")
    assert verifier(ps)("x") == "error:exit1"


def test_the_window_says_how_long_a_yes_counts(ps):
    assert verifier(ps)("x" * hello.MAX_SUMMARY) == VERIFIED
    (call,) = ps.calls()
    message = call["request"]["message"]
    assert len(message) == 512 and "1 分钟内有效，过时点取消" in message and "valid for 1 minute" in message
    assert hello.ANSWER_S == 60 < call["request"]["wait_s"], "PowerShell's own start does not shorten that minute much"
    assert f"{hello.ANSWER_S} * Stopwatch.Frequency" in hello.SCRIPT
    assert DIALOG_BYTES <= 2 * hello.MAX_SUMMARY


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
    assert c1["request"]["message"] == nasty + hello.NOTE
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
    """The script gives up shortly before Python kills it, so it can still say that nobody answered."""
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
    assert call["request"]["message"] == rows[0]["summary"] + hello.NOTE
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


def test_a_yes_after_the_time_is_up_approves_nothing(ps, tmp_path):
    """The window may stay open after ccx has given up. What is typed into it then reaches nobody."""
    ps.answer("Verified", how="sleep", sleep=3)
    g = guard(tmp_path)
    gid = draft(g)
    with pytest.raises(Refused) as e:
        g.approve(gid, verifier(ps, timeout=1.0))
    assert e.value.code == "not_verified"
    time.sleep(3)                                          # the yes would have come by now
    ps.answer("Verified", how="ok")
    for again, why in ((lambda: g.approve(gid, verifier(ps)), "wrong_state"), (lambda: g.consume(gid), "not_approved")):
        with pytest.raises(Refused) as e:
            again()
        assert e.value.code == why
    rows = [json.loads(x) for x in (tmp_path / "grants.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [x["state"] for x in rows] == ["drafted", "verifying", "refused"] and rows[-1]["answer"] == "error:timeout"


# ---- the real PowerShell, compile mode (activation factory and IID, no prompt) ----

@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell only")
def test_fixed_script_compiles_on_windows():
    out = hello.run_script("compile", "", timeout=120)
    assert out == "Compiled", out


def answers_by_itself(monkeypatch, counts_s, after_s, broker="no-such-program"):
    fake = """
class Later : IAsyncOperation<UserConsentVerificationResult> {
    readonly Stopwatch since = Stopwatch.StartNew();
    public AsyncStatus Status {
        get { return since.Elapsed.TotalSeconds >= AFTER ? AsyncStatus.Completed : AsyncStatus.Started; }
    }
    public UserConsentVerificationResult GetResults() { return UserConsentVerificationResult.Verified; }
    public AsyncOperationCompletedHandler<UserConsentVerificationResult> Completed { get; set; }
    public Exception ErrorCode { get { return null; } }
    public uint Id { get { return 1; } }
    public void Cancel() { }
    public void Close() { }
}
""".replace("AFTER", str(after_s))
    script = hello.SCRIPT
    for old, new in (("factory.RequestVerificationForWindowAsync(owner.Handle, message, ref iid, out operation);",
                      "operation = new Later();"),
                     (f"{hello.ANSWER_S} * Stopwatch.Frequency", f"{counts_s} * Stopwatch.Frequency"),
                     ("CredentialUIBroker", broker),
                     ("public static class Hello {", fake + "public static class Hello {")):
        assert script.count(old) == 1
        script = script.replace(old, new)
    monkeypatch.setattr(hello, "SCRIPT", script)


@pytest.mark.skipif(sys.platform != "win32" or not os.environ.get("CI"), reason="it opens a window, if an unseen one")
@pytest.mark.parametrize("counts_s, after_s, word", [(30, 0.5, VERIFIED), (1, 6, "error:timeout"), (0, 0, "error:timeout")])
def test_the_real_script_takes_no_late_answer(monkeypatch, counts_s, after_s, word):
    """The fixed script with a made-up answer in the place of the person's: `Verified`, after so many seconds. The last
    case: the answer is there when the script looks, but the time was up before (the computer slept)."""
    answers_by_itself(monkeypatch, counts_s, after_s)
    assert hello.HelloVerifier(timeout=120)("x") == word


@pytest.mark.skipif(sys.platform != "win32" or not os.environ.get("CI"), reason="it opens a window")
@pytest.mark.parametrize("shown, word", [(True, "hello:AnotherIsOpen"), (False, VERIFIED)])
def test_the_real_script_does_not_ask_behind_another_window(monkeypatch, shown, word):
    """A Python program stands in for the one that shows Windows' own window: only a window that can be seen counts."""
    body = f"import tkinter; r = tkinter.Tk(); {'' if shown else 'r.withdraw(); '}r.update(); print('up', flush=True); " \
           "r.after(120000, r.destroy); r.mainloop()"
    p = subprocess.Popen([sys.executable, "-c", body], stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().strip() == "up"
        answers_by_itself(monkeypatch, 30, 0.5, Path(sys.executable).stem)
        assert hello.HelloVerifier(timeout=120)("x") == word
    finally:
        p.kill()
        p.wait()
