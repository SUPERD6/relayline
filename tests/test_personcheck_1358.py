"""When Windows Hello is asked and what its answer means (ccx/personcheck.py, called by ccx/onlyperson.py and the dashboard).
A fake powershell answers (tests/fakes/fake_powershell.py); no case shows a real prompt."""
import json
import os
import sys
import time
from pathlib import Path

import pytest

from ccx import cli, grants, hello, onlyperson, personcheck, queue, setup, ui_grants
from ccx.config import load_config, paths, user_config_file

FAKE = Path(__file__).resolve().parent / "fakes" / "fake_powershell.py"


@pytest.fixture(autouse=True)
def ps(tmp_path, monkeypatch):
    """Windows 11 with the fake powershell."""
    log = tmp_path / "ps.log"
    monkeypatch.setenv("FAKE_PS_LOG", str(log))
    monkeypatch.setattr(personcheck, "_seen", {})
    monkeypatch.setattr(personcheck, "_passed", [])
    monkeypatch.setattr(personcheck, "_too_old", lambda *a: "")
    real = hello.run_script
    monkeypatch.setattr(hello, "run_script", lambda mode, message, argv=None, timeout=60.0: real(
        mode, message, argv=[sys.executable, str(FAKE)], timeout=timeout))

    def calls():
        return [json.loads(x)["request"] for x in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
    return calls


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "my example"
    root.mkdir()
    monkeypatch.chdir(root)
    return root.resolve()


def switch(value="true"):
    f = paths().user_tiers
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(f"[security]\nhello_verifier = {value}\n", encoding="utf-8")


def typed(capsys, *argv):
    capsys.readouterr()
    code = cli.main(list(argv))
    return code, json.loads(capsys.readouterr().out)


def test_off_as_shipped_and_then_nothing_is_asked(project, ps, capsys):
    assert load_config(paths())["security"]["hello_verifier"] is False
    assert personcheck.check("cap", ["q", "budget", "5"], str(project)) == ("off", "")
    assert personcheck.status() == {"available": False, "why": "off"} and personcheck.verifier() is None
    assert typed(capsys, "config", "set", "run.max_usd", "5")[0] == 0
    assert ps() == []


@pytest.mark.parametrize("word, answer", [
    ("Verified", "ok"), ("Canceled", "no"), ("RetriesExhausted", "no"), ("DeviceNotPresent", "unavailable"),
    ("NotConfiguredForUser", "unavailable"), ("DisabledByPolicy", "unavailable"), ("DeviceBusy", "unavailable"),
    ("verified", "unavailable"), ("", "unavailable")])
def test_only_verified_goes_on(project, ps, monkeypatch, capsys, word, answer):
    switch()
    monkeypatch.setenv("FAKE_PS_ANSWER", word)
    ran = []
    argv = ["config", "set", "run.max_usd", "5"]
    code = onlyperson.through(cli.parse(argv), argv, lambda a: ran.append(1) or 0)
    assert personcheck.check("cap", ["x"], "y")[0] == answer
    assert (code, ran) == ((0, [1]) if answer == "ok" else (2, []))
    if answer != "ok":
        out = json.loads(capsys.readouterr().out)
        assert out["ok"] is False and out["refused"] == "person check" and out["answer"] == answer
        assert "nothing was done" in out["why"] and str(paths().user_tiers) in out["next"]


@pytest.mark.parametrize("how", ["exit1", "garbage", "wrong_nonce", "extra_line"])
def test_an_odd_reply_is_no_yes(ps, monkeypatch, how):
    switch()
    monkeypatch.setenv("FAKE_PS_HOW", how)
    assert personcheck.check("merge", ["x"], "y")[0] == "unavailable"


def test_a_machine_that_cannot_ask_refuses(project, ps, monkeypatch, capsys):
    switch()
    monkeypatch.setattr(personcheck, "_too_old", lambda *a: "not_windows")
    before = load_config(paths())["run"]["max_usd"]
    code, out = typed(capsys, "config", "set", "run.max_usd", "5")
    assert code == 2 and out["answer"] == "unavailable" and "not_windows" in out["why"]
    assert load_config(paths())["run"]["max_usd"] == before and ps() == []


@pytest.mark.parametrize("text", ['[security]\nhello_verifier = "true"\n', "[security]\nhello_verifier = 1\n",
                                  "[security]\nhello_verifier = true\n[broken\n",
                                  "[[security]]\nhello_verifier = true\n",
                                  "[security]\nhello_verifier = true\n".encode("utf-16"),
                                  b"[run]\n" + "[security]\nhello_verifier = true\n".encode("utf-16-le")])
def test_a_switch_nobody_can_read_is_not_off(ps, text):
    switch()
    paths().user_tiers.write_bytes(text if isinstance(text, bytes) else text.encode())
    answer, why = personcheck.check("cap", ["x"], "y")
    assert answer == "unavailable" and ("tiers.toml" in why or "must be" in why)
    assert personcheck.status() == {"available": False, "why": "setting"} and ps() == []


def test_settings_that_do_not_name_it_and_cannot_be_read_are_off(ps):
    switch()
    paths().user_tiers.write_text("[broken\n", encoding="utf-8")
    assert personcheck.check("settings", ["init", "--force"], "y") == ("off", "")


def test_the_window_says_what_and_where(project, ps, capsys):
    switch()
    assert typed(capsys, "config", "set", "run.max_usd", "5")[0] == 0
    (asked,) = ps()
    assert asked["mode"] == "verify"
    for x in ("同意 ccx 改最多能花多少吗？", "Let ccx change what may be spent?", "ccx config set run.max_usd 5", project.name):
        assert x in asked["message"]


def test_a_folder_is_named_once_and_a_backslash_is_one(project, ps):
    switch()
    here = str(project)
    for argv in (["q", "budget", "50", "--cwd", here], ["q", "budget", "50", f"--cwd={here}/"], ["q", "budget", "50"],
                 ["q", "budget", "50", "--cwd", "elsewhere"], ["q", "--cwd", "elsewhere", "budget", "50", "--cwd", here]):
        assert personcheck.check("cap", argv, here)[0] == "ok"
    assert [x["message"].count(project.name) for x in ps()] == [1, 1, 1, 1, 2]              # two are typed: say which counts
    seen = [personcheck._word(x) for x in (
        r"D:\work\users", r"D:\my work\a", r"D:\my work" + "\\", r"a\u00b7b", "a·b", 'a b\\" c', 'a b" c', "a\nb", r"a\nb")]
    assert seen == [r"D:\work\users", r'"D:\my work\a"', r'"D:\my work\u005c"', r'"a\u005cu00b7b"', r'"a\u00b7b"',
                    r'"a b\u005c\" c"', r'"a b\" c"', r'"a\u000ab"', r"a\nb"]


def test_nobody_answers_in_time(project, ps, monkeypatch, capsys):
    """Whatever is typed into the window later: the command is over, and it did nothing."""
    switch()
    monkeypatch.setenv("FAKE_PS_ANSWER", "TimedOut")
    before = load_config(paths())["run"]["max_usd"]
    code, out = typed(capsys, "config", "set", "run.max_usd", "5")
    assert code == 2 and out["answer"] == "unavailable" and "error:timeout" in out["why"] and "press Cancel" in out["why"]
    assert load_config(paths())["run"]["max_usd"] == before


def test_another_such_window_is_open(project, ps, monkeypatch, capsys):
    switch()
    monkeypatch.setenv("FAKE_PS_ANSWER", "AnotherIsOpen")
    before = load_config(paths())["run"]["max_usd"]
    code, out = typed(capsys, "config", "set", "run.max_usd", "5")
    assert code == 2 and out["answer"] == "unavailable" and "Press Cancel in it" in out["why"] and "取消" in out["why"]
    assert load_config(paths())["run"]["max_usd"] == before


def test_the_window_never_shows_a_part_of_the_command(ps):
    switch()
    for argv in (["q", "budget", "0" * 500 + "9"], ["q", "accept", "q1", "--check", "x " * 260, "--into-protected"]):
        answer, why = personcheck.check("cap", argv, "y")
        assert answer == "unavailable" and "too long" in why
    assert ps() == []


def test_no_word_of_a_command_passes_for_another_part_of_the_text(ps):
    assert set(personcheck.SAYS) == set(onlyperson.WORDS)
    switch()
    for what in personcheck.SAYS:
        argv = ["q", "accept", "活1", "--check", 'a" · D:/work --x\nb']
        assert personcheck.check(what, argv, "D:/" + "很长" * 400 + "/a · b")[0] == "ok"
    for x in ps():
        assert x["message"].count(" · ") == 3 and '"活1" --check "a\\" \\u00b7 D:/work --x\\u000ab"' in x["message"]


@pytest.mark.parametrize("odd", ["\u200b", "\u202e", "\u3164", "\u05d0", "\uff02", "\u00a0", "\u2028"])
def test_a_character_that_shows_as_another_or_not_at_all_is_written_out(ps, odd):
    switch()
    assert personcheck.check("merge", ["q", "accept", f"a{odd}b"], f"D:/{odd}")[0] == "ok"
    assert ps()[0]["message"].endswith(
        f'ccx q accept "a\\u{ord(odd):04x}b" · "D:/\\u{ord(odd):04x}"' + hello.NOTE)


def test_where_the_hub_is_cannot_be_read(ps, monkeypatch):
    def gone():
        raise ValueError("not UTF-8")
    monkeypatch.setattr(personcheck, "paths", gone)
    answer, why = personcheck.check("cap", ["q", "budget", "5"], "y")
    assert answer == "unavailable" and str(user_config_file()) in why
    assert personcheck.check("settings", ["init", "--force"], "y") == ("off", "")
    assert personcheck.status()["why"] == "setting" and ps() == []


def test_everyday_commands_do_not_ask(project, ps, capsys):
    """What a leading AI does all day, the first limit of a queue, a lower one, and a setting that lets nothing through."""
    switch()
    queue.add(project, "one", "do it")
    for line in ("q budget 5", "q budget 4", "config set ui.lang zh", "q ls"):
        assert cli.main(line.split()) == 0, line
    assert ps() == []
    assert typed(capsys, "q", "budget", "50")[0] == 0 and len(ps()) == 1


def test_who_reviews_is_told_and_not_asked(project, ps, monkeypatch, capsys):
    switch()
    monkeypatch.setenv("CLAUDECODE", "1")
    assert typed(capsys, "roles", "set", "review", "claude:auto")[0] == 0
    assert ps() == [] and [x["line"] for x in onlyperson.to_tell(paths())] == ["ccx roles set review claude:auto"]


@pytest.mark.parametrize("word,left", [("Verified", ["claude=off"]), ("Canceled", [])])
def test_what_setup_asks_at_the_end_asks_windows_too(project, ps, monkeypatch, capsys, word, left):
    switch()
    monkeypatch.setenv("FAKE_PS_ANSWER", word)
    monkeypatch.setattr(setup, "_paid_unseen", lambda agents: (load_config(paths()), agents))
    monkeypatch.setattr("builtins.input", lambda q: "off")
    setup.ask_paid(setup.Wizard(False, True), ["claude"])
    assert len(ps()) == 1 and "ccx config set quota.paid_overflow claude=off" in ps()[0]["message"]
    assert (load_config(paths()).get("quota") or {}).get("paid_overflow") == left


def test_a_sub_agent_is_refused_before_anything_is_shown(project, ps, monkeypatch, capsys):
    switch()
    monkeypatch.setenv("CCX_DEPTH", "1")
    code, out = typed(capsys, "config", "set", "run.max_usd", "5")
    assert code == 2 and out["refused"] == "only the person" and ps() == []


def test_a_no_keeps_what_waits_for_the_person(project, ps, monkeypatch, capsys):
    monkeypatch.setenv("CCX_DEPTH", "1")
    typed(capsys, "config", "set", "run.max_usd", "5")
    monkeypatch.delenv("CCX_DEPTH")
    switch()
    monkeypatch.setenv("FAKE_PS_ANSWER", "Canceled")
    typed(capsys, "config", "set", "run.max_usd", "5")
    assert len(onlyperson.waiting(paths())[0]) == 1
    monkeypatch.setenv("FAKE_PS_ANSWER", "Verified")
    typed(capsys, "config", "set", "run.max_usd", "5")
    assert onlyperson.waiting(paths())[0] == []


# ---- the dashboard ----

def test_the_page_asks_windows_once_for_many_clicks(ps, monkeypatch):
    switch()
    monkeypatch.setenv("FAKE_PS_ANSWER", "Available")
    assert [personcheck.status() for _ in range(3)] == [{"available": True, "why": None}] * 3
    assert isinstance(personcheck.verifier(), hello.HelloVerifier)
    assert [x["mode"] for x in ps()] == ["check"]
    monkeypatch.setattr(personcheck, "FRESH_S", 0)
    monkeypatch.setenv("FAKE_PS_ANSWER", "DeviceNotPresent")
    assert personcheck.status() == {"available": False, "why": "DeviceNotPresent"} and personcheck.verifier() is None
    switch("false")
    assert personcheck.status()["why"] == "off"


@pytest.mark.parametrize("word", ["Verified", "Canceled"])
def test_a_grant_is_approved_by_that_window_and_no_other_way(ps, monkeypatch, word):
    switch()
    monkeypatch.setattr(personcheck, "_seen", {"word": "Available", "at": float("inf")})
    monkeypatch.setenv("FAKE_PS_ANSWER", word)
    guard = grants.Guard(paths().state / "grants.jsonl", {"merge": grants.Kind(
        read_target=lambda op: {"head": "abc"}, execute=lambda payload: {"ok": True})})
    monkeypatch.setattr(ui_grants.grant_actions, "guard", lambda p: guard)
    gid = guard.draft(kind="merge", project="/repo/demo", executor="ccx", payload={"argv": ["ccx"]},
                      strength="verified")["id"]
    if word == "Verified":
        ui_grants.Prompts().approve(paths(), gid)
        assert guard.consume(gid)["state"] == "done"
    else:
        with pytest.raises(grants.Refused):
            ui_grants.Prompts().approve(paths(), gid)
        with pytest.raises(grants.Refused):
            guard.consume(gid)
    assert [x["mode"] for x in ps()] == ["verify"]


# ---- by hand ----

def test_by_hand_check_never_asks_and_try_asks_once(ps, monkeypatch, capsys):
    monkeypatch.setenv("FAKE_PS_ANSWER", "Available")
    code, out = typed(capsys, "doctor", "--person-check", "check")
    assert (code, out) == (0, {"switch": False, "available": True, "why": "Available"})
    code, out = typed(capsys, "doctor", "--person-check", "try")
    assert code == 3 and "only a person" in out["error"]
    monkeypatch.setattr(personcheck, "a_person", lambda: True)
    code, out = typed(capsys, "doctor", "--person-check", "try")
    assert (code, out["answer"]) == (1, "hello:Available")  # "Available" is no yes to the question
    assert [x["mode"] for x in ps()] == ["check", "check", "verify"]
    monkeypatch.setattr(personcheck, "_too_old", lambda *a: "old_windows")
    code, out = typed(capsys, "doctor", "--person-check", "try")
    assert code == 1 and "answer" not in out and len(ps()) == 3


@pytest.mark.parametrize("on", [False, True])
@pytest.mark.parametrize("sub", ["run", "resume"])
def test_a_raised_cap_gets_through_both_commands_that_start_a_queue(project, ps, monkeypatch, sub, on):
    queue.add(project, "one", "one")
    queue.update(project, "q1", max_usd=2)
    if on:
        switch()
    monkeypatch.setenv("FAKE_PS_ANSWER", "Verified")
    monkeypatch.setattr(onlyperson, "an_ai", lambda: "")    # these tests may be run by an AI
    argv = ["q", sub, "--max-usd", "50"]
    assert onlyperson.through(cli.parse(argv), argv, lambda a: 7) == 7 and len(ps()) == on


# ---- the detached half of `ccx q run --bg` ----

def test_a_word_for_a_list_that_goes_on_by_itself_is_no_yes_of_its_own(project, ps, monkeypatch):
    switch()
    queue.add(project, "one", "one")
    for cap in (2, 90):                                     # raised, or not
        queue.update(project, "q1", max_usd=cap)
        argv, seen = ["q", "run", "--max-usd", "50"], []
        monkeypatch.setenv("CCX_QUEUE_BG", personcheck.again(paths(), argv, str(project)))
        assert onlyperson.through(cli.parse(argv), argv, lambda a: seen.append(getattr(a, "person_agreed", False)) or 0) == 0
        assert (seen, ps()) == ([False], [])
        assert not [*(paths().state / "only-person").glob("*.passed")]


@pytest.mark.parametrize("operation", ["run", "resume"])
@pytest.mark.parametrize("flags", [["--b"], ["--bg"], ["--b", "--bg", "--b"]])
def test_a_background_queue_launches_one_foreground_child(project, ps, monkeypatch, capsys, operation, flags):
    from unittest.mock import patch
    from ccx.commands import common
    queue.add(project, "one", "one")
    queue.update(project, "q1", max_usd=2)
    switch()
    child = ["q", "--cwd", str(project), operation, "--max-usd", "50", "--onc"]
    line = [*child, *flags]
    # Capture the real detach arguments, never start the background process.
    detach, seen = common.detach, []
    def capture(*args, **kwargs):
        with patch("ccx.config.ccx_argv", return_value=["ccx"]), patch("subprocess.Popen") as launch:
            detach(*args, **kwargs)
        launch.assert_called_once()
        seen.append((launch.call_args.args[0][1:], launch.call_args.kwargs["env"]["CCX_QUEUE_BG"]))
    monkeypatch.setattr(common, "detach", capture)
    monkeypatch.setattr(sys, "argv", ["ccx", *line])
    assert typed(capsys, *line)[1]["state"] == "started"
    (args, word), = seen
    assert not cli.parse(args).bg and args == child
    monkeypatch.setenv("CCX_QUEUE_BG", word)
    assert personcheck.handed_on(paths(), args, str(project))
    assert not personcheck.handed_on(paths(), args, str(project))
    assert len(ps()) == 1


@pytest.mark.parametrize("cmd", ["run", "resume"])
@pytest.mark.parametrize("prefix", [["--", "q"], ["q", "--"]])
def test_a_separator_before_the_command_cannot_hide_a_background_flag(cmd, prefix, capsys):
    # Older argparse versions reject this syntax. Any accepted line must still
    # give detach the full option, not another background command.
    try:
        args = cli.parse([*prefix, cmd, "--b"])
    except SystemExit as exc:
        assert exc.code == 2 and "usage:" in capsys.readouterr().err
    else:
        assert args.bg and args._queue_line == [*prefix, cmd, "--bg"]


def test_the_detached_half_of_a_batch_asks_no_second_time(project, ps, monkeypatch, capsys):
    queue.add(project, "one", "one")
    queue.update(project, "q1", max_usd=2)
    switch()
    line = ["q", "run", "--max-usd", "50", "--bg"]
    child, ran = line[:-1], []
    seen = []
    monkeypatch.setattr("ccx.commands.common.detach", lambda args, log, env: seen.append((args, env["CCX_QUEUE_BG"])))
    monkeypatch.setattr(sys, "argv", ["ccx", *line])
    assert typed(capsys, *line)[1]["state"] == "started"
    (args, word), = seen
    assert args == line and len(ps()) == 1

    def half(argv, with_word):
        monkeypatch.setenv("CCX_QUEUE_BG", with_word)
        return onlyperson.through(cli.parse(argv), argv, lambda a: ran.append(argv) or 0)
    monkeypatch.setenv("FAKE_PS_ANSWER", "Canceled")
    assert half(["q", "run", "--max-usd", "90"], "1") == 2 and len(ps()) == 2       # the variable alone says nothing
    assert half(child, "0" * 32) == 2 and half(child, "../x") == 2 and len(ps()) == 4
    kept = personcheck._handed(paths(), word).read_text(encoding="utf-8")
    monkeypatch.setenv("CCX_QUEUE_BG", word)                                        # the person was shown another folder
    assert not personcheck.handed_on(paths(), child, str(project / "other"))
    personcheck._handed(paths(), word).write_text(kept, encoding="utf-8")
    assert half(child, word) == 0 and ran == [child] and len(ps()) == 4
    assert half(child, word) == 2 and len(ps()) == 5                                # once
    now, here = time.time(), str(project)
    for change in ({"line": child, "folder": here, "at": 0, "agreed": True},
                   {"line": ["q", "run"], "folder": here, "at": now, "agreed": True}, [], {"line": child, "at": now, "agreed": True},
                   {"line": child, "folder": here, "at": now, "agreed": False}, {"line": child, "folder": here, "at": now}):
        personcheck._handed(paths(), word).write_text(json.dumps(change), encoding="utf-8")
        assert half(child, word) == 2


@pytest.mark.parametrize("before", [True, False])
def test_the_detached_half_takes_over_what_the_window_said(project, ps, monkeypatch, before):
    """A yes to the list that comes after the window changes nothing in that."""
    from ccx import nod
    queue.add(project, "one", "one")
    queue.update(project, "q1", max_usd=2)
    paths().user_tiers.parent.mkdir(parents=True, exist_ok=True)
    paths().user_tiers.write_text("[security]\nhello_verifier = true\n[run]\ngo_on = true\n", encoding="utf-8")
    if before:
        nod.give(project)
    said = []
    argv = ["q", "run", "--max-usd", "50", "--bg"]
    onlyperson.through(cli.parse(argv), argv, lambda a: 0)
    assert (personcheck.LATER in ps()[0]["message"]) is before
    monkeypatch.setenv("CCX_QUEUE_BG", personcheck.hand_on(paths(), argv))
    if not before:
        nod.give(project)
    onlyperson.through(cli.parse(argv[:-1]), argv[:-1], lambda a: said.append((a.person_agreed, a.agreed_later)) or 0)
    assert (said, len(ps())) == ([(True, before)], 1)


def test_a_word_that_was_never_used_is_cleared_away(project, ps):
    switch()
    old = personcheck._handed(paths(), "0" * 32)
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_text("{}", encoding="utf-8")
    os.utime(old, (1, 1))
    personcheck.passed(["q", "run", "--bg"], str(project), True)
    words = [personcheck.hand_on(paths(), ["q", "run", "--bg"]) for _ in range(2)]
    assert {f.stem for f in old.parent.glob("*.passed")} == set(words)


def test_nobody_was_asked_and_nothing_is_handed_on(project, ps):
    assert personcheck.hand_on(paths(), ["q", "run", "--bg"]) == "1"
    assert not (paths().state / "only-person").exists()
