"""Synthetic records only. No desktop calls, accounts or real agent processes."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ccx import board, config, decisions, ledger, queue, workspace


def test_cli_disabled_and_listed(tmp_path):
    script = workspace.canonical(Path(__file__).parents[1] / "ccx.py")
    assert not workspace.canonical(tmp_path).is_relative_to(script.parent)

    def cli(*args):
        return subprocess.run([sys.executable, str(script), *args], cwd=tmp_path, capture_output=True,
                              encoding="utf-8", timeout=15)

    help_all = cli("-h", "--all")
    assert help_all.returncode == 0 and "notify" in help_all.stdout
    off = cli("notify")
    assert off.returncode != 0 and "enabled = true" in off.stdout and "tiers.toml" in off.stdout
    p = config.paths()
    assert not (p.state / "notify").exists()
    p.state.mkdir(exist_ok=True)
    p.user_tiers.write_text("[notify]\nenabled = true\n", encoding="utf-8")
    # Empty isolated hub, baseline only. No desktop check or notification.
    first = cli("notify", "--once")
    assert first.returncode == 0, first.stderr
    assert len(list((p.state / "notify").glob("*/state.json"))) == 1
    assert not list((p.state / "notify").glob("*/owner.json"))


PRIVATE = "private text; ccx run do-something"


def test_live_command_in_another_process_with_fake_desktop(tmp_path):
    # Run the actual entry point. The first sleep appends a hook; the second simulates Ctrl+C.
    script = workspace.canonical(Path(__file__).parents[1] / "ccx.py")
    p = config.paths()
    p.state.mkdir(exist_ok=True)
    p.user_tiers.write_text("[notify]\nenabled = true\n", encoding="utf-8")
    launcher = tmp_path / "fake_desktop.py"
    launcher.write_text('''import runpy, sys
from pathlib import Path
from types import SimpleNamespace
sys.argv.pop(0)
sys.path.insert(0, str(Path(sys.argv[0]).parent))
from ccx import config, notify, notify_desktop
def sleep(seconds):
    hook = config.paths().state / "notify-hooks.jsonl"
    if hook.exists():
        raise KeyboardInterrupt
    hook.write_text('{"who":"codex","event":"Stop","session":"anon","t":123}\\n', encoding="utf-8")
notify.time = SimpleNamespace(time=notify.time.time, sleep=sleep)
notify_desktop.full_screen = lambda programs: False
notify_desktop.send = print
runpy.run_path(sys.argv[0], run_name="__main__")
''', encoding="utf-8", newline="")
    child = subprocess.run([sys.executable, str(launcher), str(script), "notify"], cwd=tmp_path,
                           capture_output=True, encoding="utf-8", timeout=20)
    assert child.returncode == 0 and child.stdout.splitlines() == ["Work finished"], child.stderr
    assert not list((p.state / "notify").glob("*/owner.json"))


def run_record(p, root, rid, **fields):
    folder = p.runs / rid
    folder.mkdir(parents=True)
    ledger.write_record(folder, {"run_id": rid, "cwd": str(root), "label": PRIVATE,
                                 "state": "finished", "ts": time.time(), "ok": True, "kind": "ok",
                                 "result": {"status": "done", "summary": PRIVATE}, **fields})


@pytest.fixture
def watch(tmp_path, monkeypatch):
    from ccx import notify
    p = config.paths()
    monkeypatch.setenv("CODEX_SQLITE_HOME", str(tmp_path / "sqlite"))
    monkeypatch.delenv("CHECKPOINT_ROOT", raising=False)
    p.state.mkdir(parents=True, exist_ok=True)
    root = workspace.canonical(tmp_path / "project")
    (root / ".git").mkdir(parents=True)
    out = []
    watcher = notify.Watcher(p, config.notify_settings(config.load_config(p)), out.append)
    watcher.poll(False, 0)
    return watcher, root, out


def test_four_kinds_once_across_restart_and_no_body(watch):
    from ccx import notify
    w, root, out = watch
    run_record(w.p, root, "ok")
    run_record(w.p, root, "failed", ok=False, kind="check_failed", check={"exit": 1, "output": PRIVATE})
    board.post(root, "codex", "all", "@person " + PRIVATE, "thread")
    (root / ".ccx" / "inbox").mkdir(exist_ok=True)
    (root / ".ccx" / "inbox" / "note.md").write_text(PRIVATE, encoding="utf-8")
    quota = w.p.state / "quota.jsonl"
    row = {"agent": "claude", "window": "five_hour", "used": .95, "ts": time.time(),
           "resets_at": int(time.time()) + 900}
    quota.write_text(json.dumps(row) + "\n", encoding="utf-8")
    before = {f: f.read_bytes() for f in (root / ".ccx").rglob("*") if f.is_file()}
    fresh = notify.Watcher(w.p, w.settings, out.append)
    fresh.poll(False, 1)
    fresh.poll(False, 2)
    quota.write_text(json.dumps(dict(row, used=.98)) + "\n", encoding="utf-8")
    notify.Watcher(w.p, w.settings, out.append).poll(False, 3)
    # Four at once is a burst: one line of counts, each kind once, nothing again after a restart.
    assert out == ["Work finished (1), Decision needed (1), Check failed (1), Quota low (1)"]
    assert before == {f: f.read_bytes() for f in (root / ".ccx").rglob("*") if f.is_file()}
    assert PRIVATE not in fresh.state_file.read_text(encoding="utf-8")


@pytest.mark.parametrize("still_full,now", [(False, 12), (True, 310)])
def test_hold_until_exit_or_deadline_even_across_restart(watch, still_full, now):
    from ccx import notify
    w, root, out = watch
    run_record(w.p, root, "a")
    w.poll(True, 10)
    queue.add(root, PRIVATE, PRIVATE)
    decisions.hold(root, "q1", PRIVATE, None)
    w.poll(True, 11)
    assert not out
    again = notify.Watcher(w.p, w.settings, out.append)
    again.poll(still_full, now)
    again.poll(False, 400)
    assert out == ["Work finished (1), Decision needed (1)"]
    assert queue.open_question(queue.load(root)["items"]["q1"])


def test_hooks_ignore_body_malformed_partial_and_duplicate_lines(watch):
    w, _, out = watch
    path = w.p.state / "notify-hooks.jsonl"
    ask = {"event": "PermissionRequest", "who": "claude", "session": PRIVATE, "t": 11, "body": PRIVATE}
    finish = dict(ask, who="codex", event="Stop", t=13)
    path.write_text("[]\n{bad\n" + json.dumps(ask) + "\n" + json.dumps(ask) + "\n"
                    + json.dumps(dict(ask, event="Notification", kind="permission_prompt", t=12)) + "\n"
                    + json.dumps(finish), encoding="utf-8")
    w.poll(False, 14)
    assert out == ["Decision needed"]
    with path.open("a", encoding="utf-8") as f:
        f.write("\n")
    w.poll(False, 15)
    w.poll(False, 16)
    assert out == ["Decision needed", "Work finished"]
    assert PRIVATE not in w.state_file.read_text(encoding="utf-8")


def test_owner_lock_and_foreground_settings(watch, monkeypatch):
    from ccx import notify, notify_desktop
    w, root, out = watch
    w.p.user_tiers.write_text('[notify]\nenabled = true\nhold_programs = ["Example"]\n', encoding="utf-8")
    run_record(w.p, root, "new")
    owner = w.state_file.with_name("owner.json")

    def foreground(programs):
        assert programs == {"example"}
        record = json.loads(owner.read_text(encoding="utf-8"))
        assert record["ccx_pid"] == os.getpid() and "ccx_start" in record
        with pytest.raises(RuntimeError, match="already running"):
            notify.run(w.p, once=True)
        return False

    monkeypatch.setattr(notify_desktop, "full_screen", foreground)
    monkeypatch.setattr(notify_desktop, "send", out.append)
    assert notify.run(w.p, once=True) == 0
    assert not owner.exists() and out == ["Work finished"]


def test_definite_refusal_retries_without_replaying_success(watch):
    from ccx import notify
    w, root, out = watch
    run_record(w.p, root, "one")
    w.poll(False, 1)
    run_record(w.p, root, "two")
    w.send = lambda _: False
    with pytest.raises(RuntimeError, match="retry"):
        w.poll(False, 2)
    notify.Watcher(w.p, w.settings, out.append).poll(False, 3)
    assert out == ["Work finished", "Work finished"]


def ps_text(argv):
    return Path(argv[argv.index("-File") + 1]).read_text(encoding="utf-8")


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_silent_desktop_argv_only(platform, monkeypatch):
    from ccx import notify_desktop as desktop
    calls = []

    def fake(argv, **kwargs):
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(desktop.sys, "platform", platform)
    monkeypatch.setattr(desktop.subprocess, "run", fake)
    monkeypatch.setattr(desktop, "exe_path", lambda name: name)
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    assert desktop.send("Work finished")
    (argv, kwargs), = calls
    assert isinstance(argv, list) and argv[-1] == "Work finished" and not kwargs.get("shell")
    if platform == "win32":
        assert kwargs["creationflags"] == 0x08000000 and "Hidden" in argv
        # The Start-menu ID Windows registers for Windows PowerShell; an unregistered one is dropped silently.
        assert argv[argv.index("-AppId") + 1] == desktop.WINDOWS_APP_ID
        assert desktop.WINDOWS_APP_ID == ("{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}"
                                          "\\WindowsPowerShell\\v1.0\\powershell.exe")
        assert "Microsoft.Windows.PowerShell" not in ps_text(argv)
        assert "-Command" not in argv and "-File" in argv
        ps = workspace.canonical(argv[argv.index("-File") + 1])
        assert ps == workspace.canonical(Path(desktop.__file__).with_name("notify.ps1"))
        assert 'silent="true"' in ps_text(argv) and "CreateToastNotifier($AppId)" in ps_text(argv)
    elif platform == "darwin":
        assert "display notification" in argv[2] and "sound name" not in argv[2]
    else:
        assert argv[0] == "notify-send" and "--hint=boolean:suppress-sound:true" in argv


@pytest.mark.serial   # a real PowerShell start against the 8 s limit of notify_desktop._run
@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell child")
def test_powershell_child_runs_only_a_fake_script(tmp_path, monkeypatch):
    from ccx import notify_desktop as desktop
    folder = tmp_path / "fake desktop"
    folder.mkdir()
    fake = folder / "notify.ps1"
    fake.write_text('param([string]$AppId, [string]$Line)\n'
                    f'if ($AppId -ne \'{desktop.WINDOWS_APP_ID}\') {{ exit 8 }}\n'
                    'if ($Line -ne "Work finished") { exit 9 }\n', encoding="utf-8")
    monkeypatch.setattr(desktop, "__file__", str(folder / "notify_desktop.py"))
    run = desktop._run

    def fake_only(argv):
        assert workspace.canonical(argv[argv.index("-File") + 1]) == workspace.canonical(fake)
        return run(argv)

    monkeypatch.setattr(desktop, "_run", fake_only)
    assert desktop.send("Work finished")


def test_first_scan_replays_nothing_then_reports_only_the_new_event(tmp_path, monkeypatch):
    from ccx import notify
    p = config.paths()
    monkeypatch.setenv("CODEX_SQLITE_HOME", str(tmp_path / "sqlite"))
    p.state.mkdir(parents=True, exist_ok=True)
    root = workspace.canonical(tmp_path / "project")
    (root / ".git").mkdir(parents=True)
    run_record(p, root, "old-1")
    run_record(p, root, "old-2", ok=False, kind="check_failed", check={"exit": 1})
    board.post(root, "codex", "all", "@person " + PRIVATE, "thread")
    out = []
    w = notify.Watcher(p, config.notify_settings(config.load_config(p)), out.append)
    assert w.first
    w.poll(False, 1)
    w.poll(False, 2)
    assert out == []
    run_record(p, root, "new")
    w.poll(False, 3)
    assert out == ["Work finished"]


@pytest.mark.parametrize("content", [b"{bad", b"\xff\xfe\x00 not utf-8", b"[]", b'{"seen": 3, "pending": {}}',
                                     b'{"seen": {}, "pending": {"k": "nope"}, "since": null}'])
def test_damaged_state_is_kept_aside_and_rebaselined(watch, capsys, content):
    from ccx import notify
    w, root, out = watch
    run_record(w.p, root, "before")
    w.state_file.write_bytes(content)
    fresh = notify.Watcher(w.p, w.settings, out.append)
    kept = list(w.state_file.parent.glob("state.json.broken-*"))
    assert len(kept) == 1 and kept[0].read_bytes() == content
    assert str(workspace.canonical(kept[0])) in capsys.readouterr().err
    fresh.poll(False, 1)
    assert out == []                                  # baseline again, nothing replayed
    run_record(w.p, root, "after")
    fresh.poll(False, 2)
    assert out == ["Work finished"]



def test_damaged_state_held_open_says_so_and_stops(watch, capsys, monkeypatch):
    from ccx import ledger, notify
    w, root, out = watch
    w.state_file.write_bytes(b"{not json")

    def held(src, dst):
        raise PermissionError("in use")

    monkeypatch.setattr(ledger, "replace", held)
    with pytest.raises(SystemExit) as stop:
        notify.Watcher(w.p, w.settings, out.append)
    assert stop.value.code == 3
    assert "another program holds it open" in capsys.readouterr().err
    assert w.state_file.read_bytes() == b"{not json"       # left as it was


def test_failure_hint_quotes_the_script_path(monkeypatch, tmp_path):
    from ccx import notify_desktop
    monkeypatch.setattr(notify_desktop.sys, "platform", "win32")
    monkeypatch.setattr(notify_desktop, "_script", lambda: tmp_path / "O'Brien" / "notify.ps1")
    hint = notify_desktop.failure_hint()
    assert "O''Brien" in hint and "on PATH" in hint and "System32" not in hint

def _enable(p):
    p.user_tiers.write_text("[notify]\nenabled = true\n", encoding="utf-8")


def _fake_clock(monkeypatch, stop_after):
    from types import SimpleNamespace
    from ccx import notify
    delays = []

    def sleep(seconds):
        delays.append(seconds)
        if len(delays) >= stop_after:
            raise KeyboardInterrupt

    monkeypatch.setattr(notify, "time", SimpleNamespace(time=time.time, sleep=sleep))
    return delays


def test_loop_backs_off_on_refusal_and_explains_once(watch, monkeypatch, capsys):
    from ccx import notify, notify_desktop
    w, root, out = watch
    _enable(w.p)
    run_record(w.p, root, "new")
    answers = iter([False, False, False, True])

    def send(line):
        ok = next(answers)
        if ok:
            out.append(line)
        return ok

    monkeypatch.setattr(notify_desktop, "full_screen", lambda programs: False)
    monkeypatch.setattr(notify_desktop, "send", send)
    delays = _fake_clock(monkeypatch, 5)
    assert notify.run(w.p) == 0
    assert delays == [10, 20, 40, 5, 5] and out == ["Work finished"]
    err = capsys.readouterr().err
    assert err.count("Possible causes") == 1 and err.count("kept for retry") == 3
    if sys.platform == "win32":
        assert "execution policy" in err and "Unblock-File" in err and "powershell.exe" in err


def test_backoff_has_a_ceiling(watch, monkeypatch):
    from ccx import notify, notify_desktop
    w, root, _ = watch
    _enable(w.p)
    run_record(w.p, root, "new")
    monkeypatch.setattr(notify_desktop, "full_screen", lambda programs: False)
    monkeypatch.setattr(notify_desktop, "send", lambda line: False)
    delays = _fake_clock(monkeypatch, 12)
    assert notify.run(w.p) == 0
    assert max(delays) == notify.MAX_BACKOFF and delays[-1] == notify.MAX_BACKOFF


def test_loop_survives_os_error_but_once_raises(watch, monkeypatch, capsys):
    from ccx import notify
    w, _, _ = watch
    _enable(w.p)
    calls = []

    def poll(self, *args):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("disk went away")

    monkeypatch.setattr(notify.Watcher, "poll", poll)
    with pytest.raises(OSError, match="disk went away"):
        notify.run(w.p, once=True)
    calls.clear()
    delays = _fake_clock(monkeypatch, 2)
    assert notify.run(w.p) == 0
    assert len(calls) == 2 and delays == [10, 5]
    assert "disk went away" in capsys.readouterr().err


def test_hook_time_accepts_finite_float_only(watch):
    w, _, out = watch
    path = w.p.state / "notify-hooks.jsonl"
    base = {"event": "Stop", "who": "codex", "session": "anon"}
    rows = [dict(base, t=12.5), dict(base, session="b", t=True), dict(base, session="c", t="12"),
            dict(base, session="d", t=float("nan")), dict(base, session="e", t=float("inf"))]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    w.poll(False, 14)
    assert out == ["Work finished"]


def test_more_than_two_at_once_become_one_count_line(watch):
    w, root, out = watch
    run_record(w.p, root, "a")
    run_record(w.p, root, "b")
    w.poll(False, 1)
    assert out == ["Work finished", "Work finished"]
    for rid in ("c", "d", "e"):
        run_record(w.p, root, rid)
    w.poll(False, 2)
    assert out[2:] == ["Work finished (3)"]


def test_seen_drops_entries_gone_for_a_week_but_keeps_live_ones(watch):
    from ccx import notify
    w, root, out = watch
    run_record(w.p, root, "live")
    w.poll(False, 1)
    assert out == ["Work finished"]
    w.seen["gone"] = 1
    week = notify.WINDOW_DAYS * 86400
    w.poll(False, 2 + week)
    saved = json.loads(w.state_file.read_text(encoding="utf-8"))["seen"]
    assert "gone" not in saved and len(saved) == 1
    notify.Watcher(w.p, w.settings, out.append).poll(False, 3 + week)
    assert out == ["Work finished"]


def test_full_screen_treats_ctypes_argument_error_as_not_full(monkeypatch):
    import ctypes
    from ccx import notify_desktop as desktop

    def broken(programs):
        raise ctypes.ArgumentError("bad handle")

    monkeypatch.setattr(desktop.sys, "platform", "win32")
    monkeypatch.setattr(desktop, "_windows", broken)
    assert desktop.full_screen({"example"}) is False


@pytest.mark.skipif(sys.platform != "win32", reason="Windows notification state")
def test_full_screen_smoke_on_windows():
    from ccx import notify_desktop as desktop
    assert isinstance(desktop.full_screen(set()), bool)  # notification state only: no window is read
