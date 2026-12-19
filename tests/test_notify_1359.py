"""Synthetic records only. No desktop calls, accounts or real agent processes."""
import json
import os
import subprocess
import sys
import time
from collections import Counter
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
    assert Counter(out) == Counter(["Work finished", "Decision needed", "Check failed", "Quota low"])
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
        assert "-Command" not in argv and "-File" in argv
        ps = workspace.canonical(argv[argv.index("-File") + 1])
        assert ps == workspace.canonical(Path(desktop.__file__).with_name("notify.ps1"))
        assert 'silent="true"' in ps.read_text(encoding="utf-8")
    elif platform == "darwin":
        assert "display notification" in argv[2] and "sound name" not in argv[2]
    else:
        assert argv[0] == "notify-send" and "--hint=boolean:suppress-sound:true" in argv


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell child")
def test_powershell_child_runs_only_a_fake_script(tmp_path, monkeypatch):
    from ccx import notify_desktop as desktop
    folder = tmp_path / "fake desktop"
    folder.mkdir()
    fake = folder / "notify.ps1"
    fake.write_text('param([string]$Line)\nif ($Line -ne "Work finished") { exit 9 }\n', encoding="utf-8")
    monkeypatch.setattr(desktop, "__file__", str(folder / "notify_desktop.py"))
    run = desktop._run

    def fake_only(argv):
        assert workspace.canonical(argv[argv.index("-File") + 1]) == workspace.canonical(fake)
        return run(argv)

    monkeypatch.setattr(desktop, "_run", fake_only)
    assert desktop.send("Work finished")
